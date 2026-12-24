"""What the window starts: Formshy itself, with everything it needs packed in."""

import os
import sys

if sys.platform == "linux":
    # The packing points Linux at our own copies of system files. Leave that in, and it
    # breaks the person's own programs when we start them.
    before = os.environ.pop("LD_LIBRARY_PATH_ORIG", "")
    os.environ["LD_LIBRARY_PATH"] = before
    ours = os.environ.get("APPDIR") or "nowhere"
    for name, value in list(os.environ.items()):
        parts = [part for part in value.split(":") if ours not in part]
        if not value or len(parts) < len(value.split(":")):
            os.environ[name] = ":".join(parts)
            if not os.environ[name]:
                del os.environ[name]

from formshy.app import main  # noqa: E402

main()
