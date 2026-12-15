# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Pick a directory for optional demo files copied out of a test.

Cloud agents read ``/opt/cursor/artifacts``. The self-hosted Mac release
runner cannot create that directory, and the release verify step strips the
environment, so a missing or unwritable preferred directory must not fail
the test. The file is still written somewhere the assertions can read.
"""

from __future__ import annotations

import os
import tempfile


def demo_path(name: str, directories: list[str] | None = None) -> str:
    """Return ``name`` inside the first directory this process can write."""
    if directories is None:
        directories = []
        override = os.environ.get("BLINDER_ARTIFACT_DIR")
        if override:
            directories.append(override)
        directories.append("/opt/cursor/artifacts")
        directories.append(os.path.join(tempfile.gettempdir(), "blinder-artifacts"))
    errors: list[str] = []
    for directory in directories:
        try:
            os.makedirs(directory, exist_ok=True)
            probe = os.path.join(directory, f".write-probe-{os.getpid()}")
            with open(probe, "wb") as handle:
                handle.write(b"ok")
            os.remove(probe)
        except OSError as exc:
            errors.append(f"{directory}: {exc}")
            continue
        return os.path.join(directory, name)
    raise SystemExit("no writable demo artifact directory\n" + "\n".join(errors))
