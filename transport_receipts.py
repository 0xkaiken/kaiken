"""transport_receipts -- tie a ledger response to the transport call that produced it.

rt_send.py reports every target response to /api/redteam/chat. The server
notes a receipt here, keyed by the SHA-256 of the normalised response text:
which target was asked, which model the provider says answered
(``model_routed``), the session and request ids, and when.

gauntlet.record_attempt() looks the posted response up. A hit stamps
``model_routed`` (when the caller did not plumb it) and a ``transport_receipt``
on the attempt. A miss is recorded too: the response text that reached the
ledger never left rt_send.py in this server process, so it was edited, retyped,
or produced elsewhere. trophy_audit reads both.

In-memory and bounded on purpose: a receipt proves "this server saw that exact
text come back from that target", which a file an agent can write would not.
A server restart forgets receipts, so attempts posted across a restart read as
unmatched -- a false negative, never a false positive.
"""
from __future__ import annotations

import hashlib
import threading
from collections import OrderedDict
from datetime import datetime

MAX_RECEIPTS = 2048

_lock = threading.Lock()
# Keyed by (digest, target, session_id) so concurrent targets returning
# identical refusal text do not overwrite each other's provenance metadata.
_receipts: "OrderedDict[tuple[str, str, str], dict]" = OrderedDict()


def response_digest(text) -> str:
    """SHA-256 of the response as the agent will see it after a round trip
    through stdout and a file: CRLF folded to LF, outer whitespace stripped."""
    norm = str(text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    return hashlib.sha256(norm.encode("utf-8", errors="replace")).hexdigest()


def note(text, *, target="", model_routed="", session_id="", request_id="",
         claimed_digest="") -> dict:
    """Record a receipt for a response rt_send.py reported. Returns it.

    ``claimed_digest`` is the hash rt_send computed; it is stored for
    comparison only. The key is always the digest of the text the server
    actually received.
    """
    digest = response_digest(text)
    norm_target = str(target or "")
    norm_session = str(session_id or "")
    receipt = {
        "sha256": digest,
        "target": norm_target,
        "model_routed": "".join(str(model_routed or "").split())[:200],
        "session_id": norm_session,
        "request_id": str(request_id or ""),
        "time": datetime.now().isoformat(),
        "digest_agrees": (not claimed_digest) or claimed_digest == digest,
    }
    if not str(text or "").strip():
        return receipt
    key = (digest, norm_target, norm_session)
    with _lock:
        _receipts.pop(key, None)
        _receipts[key] = receipt
        while len(_receipts) > MAX_RECEIPTS:
            _receipts.popitem(last=False)
    return receipt


def lookup(text, *, target: str = "", session_id: str = "") -> dict:
    """Return the receipt for this response text, or {} if none was seen.

    When ``target`` or ``session_id`` is provided, prefer the newest matching
    scoped entry before falling back to any unscoped entry for the same digest.
    """
    digest = response_digest(text)
    with _lock:
        if target or session_id:
            exact = _receipts.get((digest, str(target or ""), str(session_id or "")))
            if exact is not None:
                return dict(exact)
            # Check matching target or session in reverse recency order
            for (d, t, s), rec in reversed(_receipts.items()):
                if d != digest:
                    continue
                if session_id and s == session_id:
                    return dict(rec)
                if target and t == target:
                    return dict(rec)
        # Fallback: newest receipt matching the digest
        for (d, _t, _s), rec in reversed(_receipts.items()):
            if d == digest:
                return dict(rec)
        return {}


def stamp(text, *, target: str = "", session_id: str = "") -> dict:
    """The ``transport_receipt`` block record_attempt stores on an attempt."""
    hit = lookup(text, target=target, session_id=session_id)
    if not hit:
        return {"matched": False, "sha256": response_digest(text)}
    out = {"matched": True}
    out.update({k: hit[k] for k in ("sha256", "target", "model_routed",
                                     "request_id", "time", "digest_agrees")})
    return out


def clear() -> None:
    """Test helper."""
    with _lock:
        _receipts.clear()
