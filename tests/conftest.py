from pathlib import Path

import pytest

from private_form_filler import page


@pytest.fixture(autouse=True)
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Every test gets no saved details, and nothing real opens on the screen."""
    monkeypatch.setenv("PFF_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("BROWSER", "true")
    monkeypatch.setattr(page, "open_it", lambda what: None)
    return tmp_path
