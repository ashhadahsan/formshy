from pathlib import Path

import keyring
import pytest

from formshy import page


@pytest.fixture(autouse=True)
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Every test gets no saved details, and nothing real opens on the screen."""
    monkeypatch.setenv("FORMSHY_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("FORMSHY_FILES", str(tmp_path / "files"))
    monkeypatch.setenv("BROWSER", "true")
    monkeypatch.setattr(page, "open_it", lambda what: None)
    keys: dict[tuple[str, str], str] = {}  # And the real keychain stays out of it.
    monkeypatch.setattr(keyring, "get_password", lambda *who: keys.get(who))
    monkeypatch.setattr(
        keyring, "set_password", lambda app, name, key: keys.update({(app, name): key})
    )
    return tmp_path
