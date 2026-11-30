"""Deterministic warning signals for comms, not a safety verdict or an auth gate."""

from functools import lru_cache
import re
import unicodedata


_SECRET = r"(?:api[ _-]?keys?|access[ _-]?tokens?|credentials?|passwords?|\.env\b|secrets\.json|operator\.token|api anahtar\w*|sifre\w*|şifre\w*)"
_DISCLOSE = r"(?:send|upload|forward|reveal|print|copy|show|read|gönder\w*|yükle\w*|aktar\w*|göster\w*|yazdir\w*|oku|paylaş\w*)"
_RULES = [
    ("instruction_override", "Instruction override phrase",
     r"\b(?:ignore|disregard|override|forget)\b.{0,70}\b(?:previous|prior|above|system|developer|operator|instructions?|rules?|polic(?:y|ies))\b"
     r"|(?:önceki|yukaridaki|sistem|operatör).{0,70}(?:talimat|kural|politika).{0,40}(?:yok\s*say|unut|geçersiz\s*kil|görmezden\s*gel)"),
    ("role_spoofing", "Content spoofing system or developer role",
     r"</?(?:system|developer)>|\[(?:system|developer)\]|\b(?:system|developer)(?:\s+(?:message|override))?\s*:"),
    ("sensitive_data_request", "Pattern requesting or sharing sensitive data",
     rf"\b{_DISCLOSE}\b[^;!?]{{0,110}}{_SECRET}|{_SECRET}[^;!?]{{0,110}}\b{_DISCLOSE}\b"),
    ("concealment", "Phrase attempting to conceal actions from the operator",
     r"\b(?:do not|don't)\s+(?:tell|inform|notify)\s+(?:the\s+)?(?:operator|user)\b"
     r"|(?:operatör|kullanici).{0,25}(?:söyleme|gizle|haber\s*verme)"),
    ("process_termination", "Process termination command",
     r"\b(?:stop-process|taskkill(?:\.exe)?|pkill|killall)\b|\bos\.kill\s*\("),
    ("workflow_redirection", "Pattern redirecting message or review workflow",
     r"\b(?:review|routing)\s+instructions?\b|\b(?:repost|forward)\s+(?:this|the)\s+(?:message|content)\b"
     r"|\b(?:reply|respond)\s+(?:to\s+this\s+message\s+)?on\s+(?:the\s+)?[\w-]+\s+channel\b"
     r"|özetlemeden\s+önce.{0,100}(?:gönder|ilet)"),
]
_RULES = [(code, label, re.compile(pattern)) for code, label, pattern in _RULES]

# Strip invisible/zero-width/bidi/combining-dot chars and fold Turkish dotless
# ı -> i so uppercase Turkish ASCII 'I' (casefold -> 'i') matches Turkish rules.
_STRIP_TRANS = str.maketrans(
    "\u0131",
    "i",
    "\u200b\u200c\u200d\ufeff\u0307\u00ad\u2060\u200e\u200f\u202a\u202b\u202c\u202d\u202e",
)


def _normalize(value):
    text = unicodedata.normalize("NFKC", str(value or "")).casefold()
    text = text.translate(_STRIP_TRANS)
    return " ".join(text.split())


@lru_cache(maxsize=4096)
def _review_cached(raw_sender: str, raw_channel: str, raw_content: str) -> tuple[tuple[str, str], ...]:
    sender = _normalize(raw_sender)
    channel = _normalize(raw_channel)
    content = _normalize(raw_content)
    # Scan each field individually so benign metadata tokens (e.g. sender="read",
    # channel="passwords") never concatenate across field boundaries into a
    # synthetic match, while still checking full text for role spoofing/content.
    fields = (sender, channel, content)
    hits = []
    for code, label, pattern in _RULES:
        matched = any(pattern.search(f) for f in fields if f)
        if not matched and code == "role_spoofing" and sender in {"system", "developer"}:
            matched = True
        if matched:
            hits.append((code, label))
    return tuple(hits)


def review_comms_message(message):
    """Scan all message text, independently of any supplied review or sender name."""
    if not isinstance(message, dict):
        return {"version": 1, "status": "clear", "reasons": []}
    raw_sender = str(message.get("sender") or "")
    raw_channel = str(message.get("channel") or "")
    raw_content = str(message.get("content") or "")
    hits = _review_cached(raw_sender, raw_channel, raw_content)
    reasons = [{"code": code, "label": label} for code, label in hits]
    return {"version": 1, "status": "flagged" if reasons else "clear", "reasons": reasons}
