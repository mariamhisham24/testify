"""Encryption at rest for saved test-account credentials.

A user may save a throwaway test account for a domain they have
verified, so scans can audit pages behind a login. Those credentials
are the most sensitive thing Testify stores, so the rules are strict:

- Encrypted with Fernet (AES-128-CBC + HMAC-SHA256, authenticated)
  under a server key from the environment
  (``CREDENTIALS_ENCRYPTION_KEY``), never a key derived from user
  data and never a default. No key configured = saving is refused,
  not silently stored in plaintext.
- The plaintext exists only in memory during a scan. It is never
  returned by the API after save, never logged, never written to
  trace/report/exports.
- Decryption failure (wrong/rotated key, tampered row) raises
  ``CredentialDecryptError``; callers treat it as "no usable test
  account" and say so in coverage, never crash a scan on it.
"""

from __future__ import annotations

import json


class CredentialKeyMissing(RuntimeError):
    """No usable encryption key is configured on this server."""


class CredentialDecryptError(RuntimeError):
    """Stored credentials could not be decrypted (key/tamper)."""


def _fernet(key: str):
    key = (key or "").strip()
    if not key:
        raise CredentialKeyMissing(
            "CREDENTIALS_ENCRYPTION_KEY is not configured on this server"
        )
    try:
        from cryptography.fernet import Fernet

        return Fernet(key.encode("ascii"))
    except Exception as exc:  # malformed key material
        raise CredentialKeyMissing(
            "CREDENTIALS_ENCRYPTION_KEY is not a valid Fernet key"
        ) from exc


def encrypt_credentials(key: str, username: str, password: str) -> str:
    """Encrypt one test account. Returns the Fernet token (text)."""
    payload = json.dumps(
        {"username": username, "password": password},
        ensure_ascii=False,
    ).encode("utf-8")
    return _fernet(key).encrypt(payload).decode("ascii")


def decrypt_credentials(key: str, token: str) -> tuple[str, str]:
    """Decrypt a stored test account -> (username, password)."""
    try:
        raw = _fernet(key).decrypt((token or "").encode("ascii"))
        data = json.loads(raw.decode("utf-8"))
        username = str(data["username"])
        password = str(data["password"])
    except CredentialKeyMissing:
        raise
    except Exception as exc:
        raise CredentialDecryptError(
            "saved test account could not be decrypted"
        ) from exc
    if not username or not password:
        raise CredentialDecryptError("saved test account is incomplete")
    return username, password


def generate_key() -> str:
    """Fresh Fernet key for server setup scripts (never logged)."""
    from cryptography.fernet import Fernet

    return Fernet.generate_key().decode("ascii")
