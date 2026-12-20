"""Periodic production runner for the radio-tidal queue controller."""

from __future__ import annotations

import subprocess
import sys
import time

from app_config import load_config
from version import __version__


def get_interval() -> float:
    return load_config().queue_check_interval_seconds


def main() -> int:
    interval = get_interval()
    print(
        f"Radio→TIDAL v{__version__} | Runner gestartet | "
        f"CHECK_INTERVAL={interval:g}s | Modus=APPLY",
        flush=True,
    )

    while True:
        # Reload config every cycle so both the interval and the active player
        # can be changed without recreating the container.
        interval = get_interval()
        started = time.monotonic()
        result = subprocess.run([sys.executable, "queue_controller.py", "--apply"], check=False)
        if result.returncode != 0:
            print(
                f"queue_controller.py endete mit Exit-Code {result.returncode}; "
                "nächster Versuch folgt regulär.",
                file=sys.stderr,
                flush=True,
            )
        elapsed = time.monotonic() - started
        time.sleep(max(0.0, interval - elapsed))


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        print("radio-tidal Runner beendet.", flush=True)
        raise SystemExit(0)
