#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Demo artifact paths fall back when /opt/cursor is not writable.

    python3 tests/blinder/demo_artifact_test.py
"""

from __future__ import annotations

import os
import stat
import tempfile

from demo_artifact import demo_path


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="blinder_demo_artifact_") as tmp:
        locked = os.path.join(tmp, "locked")
        os.mkdir(locked)
        os.chmod(locked, stat.S_IRUSR | stat.S_IXUSR)
        try:
            blocked = os.path.join(locked, "artifacts")
            fallback = os.path.join(tmp, "fallback")
            chosen = demo_path("tribble.png", [blocked, fallback])
            if os.path.dirname(chosen) != fallback:
                raise SystemExit(f"unwritable parent did not fall back: {chosen}")
            if not os.path.isdir(fallback):
                raise SystemExit(f"fallback directory was not created: {fallback}")

            preferred = os.path.join(tmp, "preferred")
            os.mkdir(preferred)
            chosen = demo_path("tribble.png", [preferred, fallback])
            if chosen != os.path.join(preferred, "tribble.png"):
                raise SystemExit(f"writable preferred directory was skipped: {chosen}")
        finally:
            os.chmod(locked, stat.S_IRWXU)

    default = demo_path("probe.txt")
    parent = os.path.dirname(default)
    probe = os.path.join(parent, f".suite-probe-{os.getpid()}")
    with open(probe, "wb") as handle:
        handle.write(b"ok")
    os.remove(probe)
    print(f"[PASS] demo_artifact {default}")


if __name__ == "__main__":
    main()
