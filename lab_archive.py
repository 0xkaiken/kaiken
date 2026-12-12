"""Save and check private, offline copies of Carrier Lab result collections."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import stat
import tempfile
from pathlib import Path

from lab_evidence import SOURCES, decode_object, inspect_run

FORMAT = "kaiken-lab-archive-v1"
SHA256 = re.compile(r"[0-9a-f]{64}")


class ArchiveError(Exception):
    """A transfer that cannot be verified must not be published."""


def _stat(path, *, directory=False):
    info = path.lstat()
    linked = getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    expected = stat.S_ISDIR if directory else stat.S_ISREG
    if linked or not expected(info.st_mode):
        raise ArchiveError("Expected ordinary directories and evidence files, not links or special files.")
    return info


def _inventory(root):
    """Record membership and file identities across the entire operation."""
    _stat(root, directory=True)
    inventory = {}
    for path in sorted(root.iterdir(), key=lambda p: p.name):
        if stat.S_ISREG(path.lstat().st_mode):
            if path.name in SOURCES:
                raise ArchiveError("Expected a collection, not a single run. Select the parent directory.")
            continue
        _stat(path, directory=True)
        entries = inventory[path.name] = {}
        for name in SOURCES:
            try:
                info = _stat(path / name)
            except FileNotFoundError:
                continue
            entries[name] = (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
    return inventory


def _copy(source, inventory, dest):
    dest.mkdir(mode=0o700)
    hashes = {}
    for folder, names in inventory.items():
        (dest / folder).mkdir(mode=0o700)
        hashes[folder] = {}
        for name in names:
            digest = hashlib.sha256()
            with (source / folder / name).open("rb") as src, (dest / folder / name).open("xb") as dst:
                while block := src.read(1024 * 1024):
                    digest.update(block)
                    dst.write(block)
            hashes[folder][name] = digest.hexdigest()
    return hashes


def _audit(root):
    inventory = _inventory(root)
    hashes = {}
    evidence = {"consistent": 0, "partial": 0, "conflict": 0}
    attention = []
    for folder, names in inventory.items():
        receipt = inspect_run(root / folder).evidence
        issues = [item["code"] for item in receipt["issues"]]
        if receipt["sha256"].keys() != names.keys() or "files_changed_during_read" in issues:
            raise ArchiveError("Could not read stable evidence. Stop any writers and retry.")
        hashes[folder] = receipt["sha256"]
        state = receipt["state"]
        evidence[state] += 1
        if state != "consistent":
            attention.append({"folder": folder, "state": state, "issues": issues})
    if _inventory(root) != inventory:
        raise ArchiveError("The collection changed during verification. Retry after writers stop.")
    return hashes, {
        "runs": len(hashes), "files": sum(map(len, hashes.values())),
        "evidence": evidence, "attention": attention,
    }


def _new_destination(source, dest):
    if os.path.lexists(dest):
        raise ArchiveError("Destination already exists. Choose a new directory.")
    if dest.resolve().is_relative_to(source.resolve()):
        raise ArchiveError("Choose a destination outside the source collection.")


def _read_index(archive):
    _stat(archive, directory=True)
    path = archive / "index.json"
    _stat(path)
    raw = path.read_bytes()
    try:
        index = decode_object(raw)
    except (ValueError, RecursionError) as exc:
        raise ArchiveError("Cannot read the archive index as unambiguous JSON.") from exc
    if index.get("format") != FORMAT or set(index) != {"format", "runs"}:
        raise ArchiveError("Unsupported archive index format.")
    runs = index["runs"]
    if not isinstance(runs, dict) or not any(runs.values()):
        raise ArchiveError("Expected a nonempty archive index.")
    for folder, entries in runs.items():
        if (not folder or folder in (".", "..") or "/" in folder or "\\" in folder
                or not isinstance(entries, dict) or entries.keys() - set(SOURCES)
                or any(not isinstance(v, str) or not SHA256.fullmatch(v) for v in entries.values())):
            raise ArchiveError("Invalid directory, evidence name or SHA-256 in archive index.")
    return runs, hashlib.sha256(raw).hexdigest()


def _differences(expected, actual):
    # Index entries are comparison keys, never filesystem paths.
    for folder in sorted(expected.keys() | actual.keys()):
        if folder not in actual:
            yield {"folder": folder, "change": "missing_run"}
        elif folder not in expected:
            yield {"folder": folder, "change": "extra_run"}
        else:
            before, after = expected[folder], actual[folder]
            for name in SOURCES:
                if before.get(name) == after.get(name):
                    continue
                change = "changed_file"
                if name not in after:
                    change = "missing_file"
                elif name not in before:
                    change = "extra_file"
                yield {"folder": folder, "file": name, "change": change}


def _check(root, expected, digest):
    actual, report = _audit(root)
    differences = list(_differences(expected, actual))
    return {
        "status": "mismatch" if differences else "verified", "index_sha256": digest,
        "differences": differences, "expected_runs": len(expected), **report,
    }


def _transfer(origin, dest, *, index=None):
    restore = index is not None
    _new_destination(origin, dest)
    source = origin / "runs" if restore else origin
    inventory = _inventory(source)
    if not restore and not any(inventory.values()):
        raise ArchiveError("No Lab evidence found in the immediate child folders.")
    # Stage on the destination filesystem so a failed copy never looks finished.
    with tempfile.TemporaryDirectory(dir=dest.parent, prefix=".lab-transfer-") as temp:
        stage = Path(temp) / "result"
        target = stage if restore else stage / "runs"
        if not restore:
            stage.mkdir(mode=0o700)
        hashes = _copy(source, inventory, target)
        if restore:
            expected, digest = index
        else:
            payload = {"format": FORMAT, "runs": hashes}
            raw = (json.dumps(payload, sort_keys=True, indent=2) + "\n").encode("utf-8")
            (stage / "index.json").write_bytes(raw)
            expected, digest = _read_index(stage)
            if expected != hashes:
                raise ArchiveError("The saved index differs from the source.")
        report = _check(target, expected, digest)
        if report["status"] != "verified":
            return report
        if hashes != expected or _inventory(source) != inventory:
            raise ArchiveError("The source changed. Retry after writers stop.")
        if restore and _read_index(origin) != index:
            raise ArchiveError("The archive index changed during restoration.")
        _new_destination(origin, dest)
        stage.rename(dest)
    return report


def _run(args):
    if args.command == "save":
        return _transfer(args.runs, args.archive)
    index = _read_index(args.archive)
    if args.pin is not None and args.pin != index[1]:
        return {"status": "pin_mismatch", "index_sha256": index[1]}
    if args.command == "restore":
        return _transfer(args.archive, args.runs, index=index)
    report = _check(args.runs or args.archive / "runs", *index)
    report["checked"] = "external_runs" if args.runs is not None else "archive"
    if _read_index(args.archive) != index:
        raise ArchiveError("The archive index changed during verification.")
    return report


def _render(report):
    if report["status"] == "pin_mismatch":
        print("Index SHA-256 differs from the trusted pin. No runs checked or copied.")
        return
    if report.get("checked") == "external_runs":
        print("Checked the supplied collection against the index, not the archive contents.")
    if report["status"] == "verified":
        title = {"save": "Archive saved and verified", "verify": "Copy verified",
                 "restore": "Restored and verified"}[report["action"]]
    else:
        title = f"Copy mismatch (expected {report['expected_runs']} folders)"
        if report["action"] != "verify":
            print("Transfer cancelled. No destination created.")
    print(f"{title}: {report['runs']} run folders, {report['files']} evidence files")
    counts = report["evidence"]
    print(f"Run evidence: {counts['consistent']} consistent, {counts['partial']} partial, "
          f"{counts['conflict']} conflicting")
    for item in report["attention"]:
        print(f"  {json.dumps(item['folder'])}: {item['state']} ({', '.join(item['issues'])})")
    for item in report["differences"]:
        target = json.dumps(item["folder"])
        if "file" in item:
            target += "/" + item["file"]
        print(f"  {item['change']}: {target}")
    if report["differences"]:
        print("Keep the original and check the listed differences before relying on this copy.")
    print("Index SHA-256:", report["index_sha256"])
    if report["action"] == "save":
        print("Keep this pin separately. The archive contains private, unencrypted run data.")


def _pin(value):
    if not SHA256.fullmatch(value.lower()):
        raise argparse.ArgumentTypeError("expected the 64 hexadecimal digits from save")
    return value.lower()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, epilog=(
        "Exit: 0 verified copy (even with incomplete runs), 2 usage or file error, 3 mismatch."))
    commands = parser.add_subparsers(dest="command", required=True)
    create = commands.add_parser("save", help="copy evidence to a new private archive")
    create.add_argument("runs", type=Path)
    create.add_argument("archive", type=Path)
    check = commands.add_parser("verify", help="compare an archive or another collection to its index")
    check.add_argument("archive", type=Path)
    check.add_argument("--runs", type=Path, help="check this copy instead of the archived runs")
    restore = commands.add_parser("restore", help="restore verified evidence to a new collection directory")
    restore.add_argument("archive", type=Path)
    restore.add_argument("runs", type=Path)
    for command in (check, restore):
        command.add_argument("--pin", type=_pin, help="expected index SHA-256 from a trusted location")
    for command in (create, check, restore):
        command.add_argument("--json", action="store_true", help="print a local report including folder names")
    args = parser.parse_args(argv)
    try:
        report = {"action": args.command, **_run(args)}
    except (ArchiveError, OSError) as exc:
        message = (str(exc) if isinstance(exc, ArchiveError) else
                   f"Transfer failed ({type(exc).__name__}). Check paths, permissions and free space.")
        if not args.json:
            parser.error(message)
        print(json.dumps({"action": args.command, "status": "error", "message": message}))
        return 2
    if args.json:
        print(json.dumps(report, sort_keys=True, indent=2))
    else:
        _render(report)
    return 0 if report["status"] == "verified" else 3


if __name__ == "__main__":
    raise SystemExit(main())
