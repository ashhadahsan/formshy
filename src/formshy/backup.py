"""Everything that's saved, in one file with a password, to move to another computer.

The usual key can't leave this computer's keychain, so the file has a key of its own,
made from the password.
"""

import base64
import json
import secrets
import unicodedata
import zlib
from dataclasses import asdict
from datetime import date
from pathlib import Path
from typing import Any

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
from pydantic import Base64Bytes, BaseModel, Field, ValidationError

from . import work
from .details import NAME, _load, _save, load, load_signature, save, save_signature
from .form import FormError, free

START = b"Formshy backup 1\n"
END = ".formshy"
SHORTEST = 10  # Letters in a password. Someone who has the file can keep guessing.


class _Form(BaseModel):
    answers: dict[str, Any]
    blank: Base64Bytes


class _Everything(BaseModel):
    details: dict[str, str]
    signature: Any = None
    forms: list[_Form] = Field(default_factory=list)


def _lock(password: str, salt: bytes) -> Fernet:
    # Slow and big on purpose: 128 MB for each guess.
    how = Scrypt(salt=salt, length=32, n=2**17, r=8, p=1)
    typed = unicodedata.normalize("NFC", password).encode()
    return Fernet(base64.urlsafe_b64encode(how.derive(typed)))


def make(password: str, folder: Path) -> Path:
    if len(password) < SHORTEST:
        raise FormError(f"Use a password of at least {SHORTEST} characters.")
    forms = [
        {
            "answers": asdict(item),
            "blank": base64.b64encode(item.blank.read_bytes()).decode(),
        }
        for item in work.every()
    ]
    every = {"details": load(), "signature": load_signature(), "forms": forms}
    salt = secrets.token_bytes(16)
    packed = zlib.compress(json.dumps(every).encode())
    out = free(folder, f"Formshy backup {date.today()}", END)
    out.touch(mode=0o600)
    out.write_bytes(START + salt + _lock(password, salt).encrypt(packed))
    return out


def put_back(data: bytes, password: str) -> str:
    """Add what's in a backup to what's here, and say what that was."""
    if not data.startswith(START):
        raise FormError("That file isn't a Formshy backup.")
    salt, locked = data[len(START) :][:16], data[len(START) + 16 :]
    try:
        packed = _lock(password, salt).decrypt(locked)
        every = _Everything.model_validate_json(zlib.decompress(packed))
        items = [(work.Work(**x.answers), x.blank) for x in every.forms]
    except InvalidToken:
        raise FormError("That password doesn't open this backup.") from None
    except (ValidationError, TypeError, zlib.error):
        raise FormError("This backup is from a version I can't read.") from None
    details = {k: v for k, v in every.details.items() if NAME.fullmatch(k)}
    here = load()
    # An empty detail means "leave it blank". That never replaces a real one.
    save({**here, **{k: v for k, v in details.items() if v or k not in here}})
    if every.signature and not load_signature():
        save_signature(every.signature)
    for item, blank in items:
        if not work.ID.fullmatch(item.id):
            continue
        name = f"forms/{item.id}.answers"
        old = _load(name) if item.blank.exists() else None
        if not old or old["changed"] < item.changed:
            item.blank.touch(mode=0o600)
            item.blank.write_bytes(blank)
            _save(name, asdict(item))
    count = sum(bool(value) for value in details.values())
    return (
        f"Your backup is back: {count} {'detail' if count == 1 else 'details'} and "
        f"{len(items)} {'form' if len(items) == 1 else 'forms'}."
    )
