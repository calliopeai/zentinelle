"""Reversible deterministic per-session PII pseudonymization service (#582)."""
import hashlib
import hmac
import re

# Protected technical identifiers that must never be partially or wholly
# pseudonymized (standalone UUIDs and 40-character git commit SHAs).
_PROTECTED_PATTERNS = (
    re.compile(r'\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b'),
    re.compile(r'(?<![0-9a-fA-F])[0-9a-fA-F]{40}(?![0-9a-fA-F])'),
)

# Ordered from most specific to least specific to prevent overlapping captures.
_PII_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        'EMAIL',
        re.compile(r'\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b'),
    ),
    (
        'CARD',
        re.compile(
            r'(?<!\w)(?:'
            r'\d{4}[-\s]\d{4}[-\s]\d{4}[-\s]\d{1,7}'
            r'|\d{4}[-\s]\d{6}[-\s]\d{5}'
            r'|\d{13,19}'
            r')(?!\w)'
        ),
    ),
    (
        'SSN',
        re.compile(r'(?<![0-9A-Za-z-])\d{3}-\d{2}-\d{4}(?![0-9A-Za-z-])'),
    ),
    (
        'PHONE',
        re.compile(
            r'(?<!\w)(?:\+?1[-.\s]?)?(?:\(\d{3}\)[-.\s]?|\d{3}[-.\s])\d{3}[-.\s]\d{4}(?!\w)'
        ),
    ),
    (
        'IPV4',
        re.compile(
            r'(?<![0-9.])'
            r'(?:(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)\.){3}'
            r'(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)'
            r'(?![0-9]|\.[0-9])'
        ),
    ),
)


def _resolve_secret(secret: str) -> bytes:
    if secret:
        return secret.encode('utf-8')
    try:
        from django.conf import settings
        if settings.configured and getattr(settings, 'SECRET_KEY', ''):
            return str(settings.SECRET_KEY).encode('utf-8')
    except Exception:
        pass
    return b'zentinelle-pseudonymizer-default-key'


def _make_placeholder(pii_type: str, value: str, session_id: str, key: bytes) -> str:
    msg = f'{session_id}:{pii_type}:{value}'.encode('utf-8')
    digest = hmac.new(key, msg, hashlib.sha256).hexdigest()[:8]
    return f'<PII:{pii_type}:{digest}>'


def _overlaps(start: int, end: int, spans: list[tuple[int, int]]) -> bool:
    for s_start, s_end in spans:
        if start < s_end and end > s_start:
            return True
    return False


def pseudonymize(text: str, session_id: str, secret: str = '') -> tuple[str, dict[str, str]]:
    """Replace PII in ``text`` with deterministic per-session HMAC placeholders.

    Replaces emails, SSNs, US formatted phone numbers, credit card numbers,
    and IPv4 addresses while preserving standalone UUIDs and 40-char git SHAs.

    Returns ``(redacted_text, token_map)`` where ``token_map`` maps each
    placeholder ``<PII:TYPE:8hex>`` back to its original value.
    """
    if not text:
        return text, {}

    key = _resolve_secret(secret)

    protected_spans: list[tuple[int, int]] = []
    for pattern in _PROTECTED_PATTERNS:
        for match in pattern.finditer(text):
            protected_spans.append((match.start(), match.end()))

    accepted_spans: list[tuple[int, int]] = []
    replacements: list[tuple[int, int, str, str]] = []

    for pii_type, pattern in _PII_PATTERNS:
        for match in pattern.finditer(text):
            start, end = match.start(), match.end()
            if _overlaps(start, end, protected_spans) or _overlaps(start, end, accepted_spans):
                continue
            accepted_spans.append((start, end))
            replacements.append((start, end, pii_type, match.group(0)))

    if not replacements:
        return text, {}

    replacements.sort(key=lambda item: item[0])

    token_map: dict[str, str] = {}
    out_parts: list[str] = []
    cursor = 0
    for start, end, pii_type, original in replacements:
        out_parts.append(text[cursor:start])
        placeholder = _make_placeholder(pii_type, original, session_id, key)
        token_map[placeholder] = original
        out_parts.append(placeholder)
        cursor = end
    out_parts.append(text[cursor:])

    return ''.join(out_parts), token_map


def restore(text: str, token_map: dict[str, str]) -> str:
    """Restore ``<PII:TYPE:8hex>`` placeholders back to their original values."""
    if not text or not token_map:
        return text

    keys = sorted((str(k) for k in token_map.keys() if k), key=len, reverse=True)
    if not keys:
        return text

    pattern = re.compile('|'.join(re.escape(k) for k in keys))
    return pattern.sub(lambda match: str(token_map[match.group(0)]), text)
