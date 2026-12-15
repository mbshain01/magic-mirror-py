"""Command line helpers.

python -m mirror serve                 run the dashboard (used by the systemd unit)
python -m mirror apply-rotation        apply the saved display rotation (used by the kiosk launcher)
python -m mirror reset                 delete settings and cached data from the shell
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from .app import default_data_dir
from .display import apply_rotation
from .secrets import SecretsStore
from .settings import SettingsStore


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="mirror")
    parser.add_argument("--data-dir", default=str(default_data_dir()))
    sub = parser.add_subparsers(dest="cmd", required=True)
    serve = sub.add_parser("serve")
    serve.add_argument("--host", default=os.environ.get("MIRROR_HOST", "0.0.0.0"))
    serve.add_argument("--port", type=int, default=int(os.environ.get("MIRROR_PORT", "8080")))
    sub.add_parser("apply-rotation")
    sub.add_parser("reset")
    args = parser.parse_args(argv)

    data_dir = Path(args.data_dir)
    store = SettingsStore(data_dir / "settings.json")
    secrets_store = SecretsStore(data_dir / "secrets.json")

    if args.cmd == "serve":
        import uvicorn

        os.environ["MIRROR_DATA_DIR"] = str(data_dir)
        # The factory form builds the app after MIRROR_DATA_DIR is set. Importing
        # mirror.app would build the module-level app first, with the wrong directory.
        uvicorn.run("mirror.app:create_app", factory=True, host=args.host, port=args.port, log_level="info")
        return 0
    if args.cmd == "apply-rotation":
        result = apply_rotation(store.load().rotation)
        print(result)
        return 0 if result.get("applied") else 1
    if args.cmd == "reset":
        store.reset()
        secrets_store.reset()
        cache_dir = data_dir / "cache"
        if cache_dir.exists():
            for p in cache_dir.glob("*.json"):
                p.unlink()
        print("Settings, secrets, and cache cleared. The next start shows first-run setup.")
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main())
