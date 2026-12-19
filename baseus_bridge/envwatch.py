"""Restart the bridge when its account file changes.

The account lives in the bridge's env file, which Docker reads only at start.
This watcher exits the process when the file changes, so the restart policy
brings it back with the new account. Set BASEUS_ENV_WATCH to the mounted file.
"""
from __future__ import annotations

import os
import threading
import time
from pathlib import Path


def start_env_watcher(path: str, *, log=print, interval: float = 2.0) -> None:
    if not path:
        return
    file = Path(path)

    def current():
        try:
            return file.read_bytes()
        except OSError:
            return None

    first = current()
    if first is None:
        log(f"[envwatch] {file} is not readable - watching disabled")
        return

    def watch() -> None:
        while True:
            time.sleep(interval)
            now = current()
            if now is not None and now != first:
                log("[envwatch] account file changed - exiting so the container "
                    "restarts with it")
                os._exit(0)

    threading.Thread(target=watch, name="envwatch", daemon=True).start()
    log(f"[envwatch] watching {file}")
