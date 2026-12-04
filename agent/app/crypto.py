"""Encryption at rest for secrets stored in the DB (LLM API key). Key derived from APP_SECRET."""
import base64
import hashlib
import os

from cryptography.fernet import Fernet, InvalidToken


def _fernet() -> Fernet:
    key = hashlib.sha256(b"wagent-at-rest:" + os.environ["APP_SECRET"].encode()).digest()
    return Fernet(base64.urlsafe_b64encode(key))


def encrypt(text: str) -> str:
    return _fernet().encrypt(text.encode()).decode()


def decrypt(token: str) -> str:
    """Raises ValueError if APP_SECRET changed since the value was stored."""
    try:
        return _fernet().decrypt(token.encode()).decode()
    except InvalidToken as err:
        raise ValueError("stored secret cannot be decrypted (APP_SECRET changed?); enter it again") from err
