"""Run by CI, not by pytest: saves made-up details with this system's own keychain."""

import os
import tempfile
from pathlib import Path

import keyring

from formshy import details

with tempfile.TemporaryDirectory() as home:
    os.environ["FORMSHY_HOME"] = home
    details.save({"passport_number": "X1234567"})
    assert b"X1234567" not in (Path(home) / "details.enc").read_bytes()
    assert details.load() == {"passport_number": "X1234567"}
    print("Works with", keyring.get_keyring())
