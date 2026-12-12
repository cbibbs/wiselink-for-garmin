"""AES-256-GCM encryption of token bundles (ADR-0003)."""

from __future__ import annotations

import base64
import binascii
import secrets

from Cryptodome.Cipher import AES

from .errors import ConfigError, DecryptError

KEY_BYTES = 32
NONCE_BYTES = 12
_AAD_PREFIX = b"wiselink:v1:"


def generate_key() -> str:
    return base64.b64encode(secrets.token_bytes(KEY_BYTES)).decode("ascii")


def parse_key(encoded: str | None) -> bytes:
    if not encoded:
        raise ConfigError("WISELINK_ENCRYPTION_KEY is not set")
    try:
        key = base64.b64decode(encoded.strip(), validate=True)
    except (binascii.Error, ValueError) as e:
        raise ConfigError("WISELINK_ENCRYPTION_KEY must be base64") from e
    if len(key) != KEY_BYTES:
        raise ConfigError("WISELINK_ENCRYPTION_KEY must decode to 32 bytes")
    return key


def _aad(name: str) -> bytes:
    return _AAD_PREFIX + name.encode("utf-8")


def encrypt(key: bytes, name: str, plaintext: bytes) -> tuple[bytes, bytes]:
    """Return (nonce, ciphertext||tag). ``name`` is bound as associated data."""
    nonce = secrets.token_bytes(NONCE_BYTES)
    cipher = AES.new(key, AES.MODE_GCM, nonce=nonce)
    cipher.update(_aad(name))
    ct, tag = cipher.encrypt_and_digest(plaintext)
    return nonce, ct + tag


def decrypt(key: bytes, name: str, nonce: bytes, blob: bytes) -> bytes:
    if len(nonce) != NONCE_BYTES or len(blob) < 16:
        raise DecryptError("malformed ciphertext")
    cipher = AES.new(key, AES.MODE_GCM, nonce=nonce)
    cipher.update(_aad(name))
    try:
        return cipher.decrypt_and_verify(blob[:-16], blob[-16:])
    except ValueError as e:
        raise DecryptError("ciphertext failed authentication (wrong key or tampered row)") from e
