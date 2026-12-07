#!/usr/bin/env python3
"""Write a production .env from the local one, without printing any values.

    python3 deploy/make-prod-env.py /tmp/esl-release/prod.env

Prompts for fresh Upstox tokens (input hidden). Press Enter to keep the local value.
"""

from __future__ import annotations

import getpass
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DROP = {"TIMESFM_FIN_PYTHON", "TIMESFM_FIN_BACKEND", "TIMELINE_DB_PATH", "MTF_RSI_CACHE_DIR"}
SET = {"FORECAST_MODEL": "timesfm-2.5", "BACKEND_PORT": "9000"}
PROMPT = ("UPSTOX_ACCESS_TOKEN", "UPSTOX_ACCESS_TOKEN_1")


def main() -> None:
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    out = Path(sys.argv[1])
    values: dict[str, str] = {}
    for line in (ROOT / ".env").read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            values[key.strip()] = value.strip()
    for key in DROP:
        values.pop(key, None)
    values.update(SET)
    for key in PROMPT:
        fresh = getpass.getpass(f"{key} (Enter keeps the local value): ").strip()
        if fresh:
            values[key] = fresh
    if "UPSTOX_ACCESS_TOKEN_1" not in values:
        values["UPSTOX_KEYS"] = "1"
    out.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(out, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as handle:
        handle.writelines(f"{key}={value}\n" for key, value in values.items())
    print(f"Wrote {len(values)} keys to {out}: {', '.join(sorted(values))}")


if __name__ == "__main__":
    main()
