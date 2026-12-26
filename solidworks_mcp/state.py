"""Per-user state folder of the server (leases, jobs, pre-design output) and safe file replacement. Pure Python."""
import os
import time
from pathlib import Path


def state_dir(*parts):
    """~/.solidworks_mcp (on Windows under %USERPROFILE%); SOLIDWORKS_MCP_HOME overrides.

    Not under AppData: Windows gives the Microsoft Store build of Claude Desktop a private copy of that folder, so
    other server processes, SolidWorks and Explorer would not see the files written there.
    """
    path = Path(os.environ.get("SOLIDWORKS_MCP_HOME") or Path.home() / ".solidworks_mcp", *parts)
    path.mkdir(parents=True, exist_ok=True)
    return path


def replace_file(temp, target, patience=2.0):
    """os.replace that waits a moment: on Windows it is refused while a sync client, a virus scanner or another
    process has one of the files open. The temporary file does not stay behind when it fails."""
    end = time.monotonic() + patience
    while True:
        try:
            return os.replace(temp, target)
        except PermissionError:
            if time.monotonic() > end:
                try:
                    os.unlink(temp)
                except OSError:
                    pass
                raise
            time.sleep(0.02)
