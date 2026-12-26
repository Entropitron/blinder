#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""PR CI keeps the required Linux job and adds a fast tier. Does not launch Blinder."""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
AGENT = ROOT / ".github" / "workflows" / "blinder-agent.yml"


def main() -> int:
    text = AGENT.read_text(encoding="utf-8")
    assert "name: Linux x64 (blinder_agent_full)" in text
    assert "name: Linux x64 (fast)" in text
    assert "--tier fast" in text
    assert "run_suite.py --jobs 4 --include-all" in text
    assert "github.event_name == 'pull_request'" in text or 'github.event_name == "pull_request"' in text

    fast = text[text.index("  linux-x64-fast:") : text.index("  clean-host:")]
    assert "Linux x64 (fast)" in fast
    assert "pull_request" in fast
    assert "--tier fast" in fast
    assert "--include-all" not in fast

    full = text[text.index("  linux-x64-agent:") : text.index("  linux-x64-fast:")]
    assert "Linux x64 (blinder_agent_full)" in full
    assert "--include-all" in full

    # Cache-key hash expressions stay owned by the existing jobs.
    assert "blinder-install-linux-x64-full-v1-" in text
    print("ci_fast_tier_test: ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
