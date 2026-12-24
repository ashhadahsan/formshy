"""Builds the desktop app for the computer it runs on. Needs uv, Rust and Node.

uv run app/build.py          the app, and what people install it with
uv run app/build.py app      only the app (Mac)
"""

import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).parent
WORK = HERE / "target" / "engine"
PACKED = ["formshy", "fastmcp", "mcp", "keyring"]  # They look up their own versions.


def main() -> None:
    subprocess.run(  # noqa: S603
        [
            *("uv", "run", "--with", "pyinstaller==6.22.3", "pyinstaller"),
            *(
                "--noconfirm",
                "--name",
                "engine",
                "--distpath",
                str(HERE.parent / "dist"),
            ),
            *("--workpath", str(WORK), "--specpath", str(WORK), "--log-level", "WARN"),
            *("--collect-data", "formshy", "--collect-submodules", "keyring.backends"),
            *(part for name in PACKED for part in ("--copy-metadata", name)),
            str(HERE / "engine.py"),
        ],
        check=True,
    )
    # It says where this copy of the code is, with the name of whoever builds it.
    for path in (HERE.parent / "dist" / "engine").rglob("direct_url.json"):
        path.unlink()
    only = ["--bundles", *sys.argv[1:]] if sys.argv[1:] else []
    npx = "npx.cmd" if sys.platform == "win32" else "npx"
    tauri = [npx, "--yes", "@tauri-apps/cli@2.13.1", "build", *only]
    subprocess.run(tauri, cwd=HERE, check=True)  # noqa: S603


if __name__ == "__main__":
    main()
