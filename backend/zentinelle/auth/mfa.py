"""
Pure-Python RFC 6238 TOTP MFA and PBKDF2-hashed recovery codes.

Zero third-party dependencies: uses Python's standard library (hmac, hashlib,
struct, base64, secrets) and Django's password hashers for recovery codes.
"""
import base64
import hashlib
import hmac
import secrets
import struct
import time
from urllib.parse import quote

from django.contrib.auth.hashers import check_password, make_password
from django.utils import timezone


def generate_totp_secret(num_bytes: int = 20) -> str:
    """Generate a random base32-encoded TOTP secret (160-bit default)."""
    raw = secrets.token_bytes(num_bytes)
    return base64.b32encode(raw).decode('ascii').rstrip('=')


def _decode_base32_secret(secret: str) -> bytes:
    normalized = secret.strip().replace(' ', '').upper()
    pad_len = (-len(normalized)) % 8
    return base64.b32decode(normalized + ('=' * pad_len))


def totp_at(
    secret: str,
    timestamp: float = None,
    period: int = 30,
    digits: int = 6,
) -> str:
    """Compute the RFC 6238 TOTP code (HMAC-SHA1) for ``timestamp``."""
    ts = time.time() if timestamp is None else float(timestamp)
    counter = int(ts // period)
    return _hotp(secret, counter, digits=digits)


def _hotp(secret: str, counter: int, digits: int = 6) -> str:
    key = _decode_base32_secret(secret)
    msg = struct.pack('>Q', counter)
    digest = hmac.new(key, msg, hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    code_int = struct.unpack('>I', digest[offset:offset + 4])[0] & 0x7FFFFFFF
    return str(code_int % (10 ** digits)).zfill(digits)


def verify_totp(
    secret: str,
    code: str,
    last_used_step: int = None,
    window: int = 1,
    period: int = 30,
    digits: int = 6,
    timestamp: float = None,
) -> tuple[bool, int | None]:
    """Verify a TOTP code with ±``window`` step skew and replay protection.

    Returns ``(True, matched_step)`` on success or ``(False, None)`` on failure.
    """
    cleaned = str(code or '').strip().replace(' ', '')
    if not cleaned.isdigit() or len(cleaned) != digits:
        return False, None

    ts = time.time() if timestamp is None else float(timestamp)
    current_step = int(ts // period)

    for delta in range(-window, window + 1):
        step = current_step + delta
        if step < 0:
            continue
        expected = _hotp(secret, step, digits=digits)
        if hmac.compare_digest(expected, cleaned):
            if last_used_step is not None and step <= last_used_step:
                return False, None
            return True, step
    return False, None


def build_provisioning_uri(secret: str, username: str, issuer: str = 'Zentinelle') -> str:
    """Build an otpauth://totp/... URI for authenticator apps."""
    label = quote(f"{issuer}:{username}")
    issuer_q = quote(issuer)
    return f"otpauth://totp/{label}?secret={secret}&issuer={issuer_q}&algorithm=SHA1&digits=6&period=30"


def generate_recovery_codes(count: int = 8) -> tuple[list[str], list[str]]:
    """Generate plaintext recovery codes and their PBKDF2-SHA256 hashes."""
    plaintext = []
    hashed = []
    for _ in range(count):
        raw = secrets.token_hex(4).upper()
        code = f"{raw[:4]}-{raw[4:]}"
        plaintext.append(code)
        hashed.append(make_password(code))
    return plaintext, hashed


def verify_and_consume_recovery_code(device, code: str) -> bool:
    """Verify a recovery code against ``device.recovery_code_hashes`` and consume it."""
    cleaned = str(code or '').strip().upper()
    if not cleaned:
        return False
    hashes_list = list(device.recovery_code_hashes or [])
    for idx, stored_hash in enumerate(hashes_list):
        if check_password(cleaned, stored_hash):
            hashes_list.pop(idx)
            device.recovery_code_hashes = hashes_list
            device.last_used_at = timezone.now()
            device.save(update_fields=['recovery_code_hashes', 'last_used_at', 'updated_at'])
            return True
    return False
