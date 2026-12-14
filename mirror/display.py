"""Apply the display rotation and read local hints.

The rotation is applied with ``wlr-randr`` on the labwc/Wayland kiosk session.
The kiosk launcher and the setup page both call ``apply_rotation``. On a
machine without wlr-randr (a developer laptop, this test VM) it reports that
the rotation was saved but not applied.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

TRANSFORMS = {0: "normal", 90: "90", 180: "180", 270: "270"}


def _env() -> dict[str, str]:
    env = dict(os.environ)
    env.setdefault("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")
    env.setdefault("WAYLAND_DISPLAY", "wayland-0")
    return env


def list_outputs() -> list[str]:
    if not shutil.which("wlr-randr"):
        return []
    try:
        out = subprocess.run(["wlr-randr", "--json"], capture_output=True, text=True, timeout=5, env=_env())
        if out.returncode == 0 and out.stdout.strip():
            data = json.loads(out.stdout)
            return [o["name"] for o in data if o.get("enabled", True)]
        out = subprocess.run(["wlr-randr"], capture_output=True, text=True, timeout=5, env=_env())
        names = []
        for line in out.stdout.splitlines():
            if line and not line[0].isspace():
                names.append(line.split()[0])
        return names
    except (OSError, subprocess.SubprocessError, ValueError):
        return []


def apply_rotation(rotation: int, output: str | None = None) -> dict[str, Any]:
    if rotation not in TRANSFORMS:
        return {"applied": False, "reason": "rotation must be 0, 90, 180, or 270"}
    if not shutil.which("wlr-randr"):
        return {"applied": False, "reason": "wlr-randr not found; rotation saved and applied at next kiosk start"}
    outputs = [output] if output else list_outputs()
    if not outputs:
        return {"applied": False, "reason": "no display output found"}
    applied = []
    errors = []
    for name in outputs:
        try:
            res = subprocess.run(
                ["wlr-randr", "--output", name, "--transform", TRANSFORMS[rotation]],
                capture_output=True, text=True, timeout=5, env=_env(),
            )
            if res.returncode == 0:
                applied.append(name)
            else:
                errors.append(f"{name}: {res.stderr.strip() or res.stdout.strip()}")
        except (OSError, subprocess.SubprocessError) as exc:
            errors.append(f"{name}: {exc}")
    return {"applied": bool(applied), "outputs": applied, "errors": errors}


def local_hints() -> dict[str, str]:
    """The Pi's timezone and locale, used only as a hint on the setup page."""
    tz = ""
    try:
        tz = Path("/etc/timezone").read_text(encoding="utf-8").strip()
    except OSError:
        pass
    if not tz:
        try:
            link = os.readlink("/etc/localtime")
            if "zoneinfo/" in link:
                tz = link.split("zoneinfo/", 1)[1]
        except OSError:
            pass
    locale = os.environ.get("LC_ALL") or os.environ.get("LANG") or ""
    return {"timezone": tz, "locale": locale}
