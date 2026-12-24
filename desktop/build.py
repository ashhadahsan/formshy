"""Make formshy.mcpb, which people double-click to add Formshy to the Claude app.

uv run python desktop/build.py [folder]
"""

import asyncio
import json
import shutil
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path

from formshy.server import mcp

ROOT = Path(__file__).parent.parent
PACKER = "@anthropic-ai/mcpb@2.1.2"


def manifest() -> dict[str, object]:
    about = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))["project"]
    tools = asyncio.run(mcp.list_tools())
    run = ["run", "--directory", "${__dirname}", "--frozen", "--no-dev", "formshy"]
    return {
        "manifest_version": "0.4",
        "name": about["name"],
        "display_name": "Formshy",
        "version": about["version"],
        "description": about["description"],
        "author": {"name": "ashhadahsan", "url": "https://github.com/ashhadahsan"},
        "repository": {"type": "git", "url": about["urls"]["Repository"]},
        "icon": "icon.png",
        "server": {
            "type": "uv",
            "entry_point": "src/formshy/server.py",
            "mcp_config": {"command": "uv", "args": run},
        },
        "tools": [
            {
                "name": tool.name,
                "description": (tool.description or "").partition("\n")[0],
            }
            for tool in tools
        ],
        "keywords": ["pdf", "forms", "privacy", "signature"],
        "license": about["license"],
        "compatibility": {
            "platforms": ["darwin", "linux", "win32"],
            "runtimes": {"python": about["requires-python"]},
        },
    }


def main() -> None:
    out = Path(sys.argv[1] if sys.argv[1:] else ".").absolute() / "formshy.mcpb"
    with tempfile.TemporaryDirectory() as made:
        # Only what's in git, so nothing private on this computer comes along.
        keep = ["src", "pyproject.toml", "uv.lock", "README.md", "LICENSE"]
        for line in subprocess.check_output(  # noqa: S603
            ["git", "ls-files", *keep],  # noqa: S607
            cwd=ROOT,
            text=True,
        ).splitlines():
            copy = Path(made) / line
            copy.parent.mkdir(parents=True, exist_ok=True)
            copy.write_bytes((ROOT / line).read_bytes())
        Path(made, "icon.png").write_bytes((ROOT / "desktop/icon.png").read_bytes())
        Path(made, "manifest.json").write_text(
            json.dumps(manifest(), indent=2), "utf-8"
        )
        subprocess.run(  # noqa: S603
            [shutil.which("npx") or "npx", "--yes", PACKER, "pack", made, str(out)],  # noqa: S607
            check=True,
        )


if __name__ == "__main__":
    main()
