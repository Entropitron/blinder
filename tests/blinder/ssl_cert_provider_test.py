#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Provider subprocesses must inherit a usable SSL_CERT_FILE, or none.

Blinder's embedded Python sets SSL_CERT_FILE to the bundled certifi CA.
Packaging used to drop that file, so HuggingFace and Direct3D-V3 downloads
failed. A missing path must never be exported.

Usage:
    python3 tests/blinder/ssl_cert_provider_test.py /path/to/blinder
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
import tempfile
import time

from agent_e2e_test import McpClient

PROBE = '''\
import json
import os
from pathlib import Path

request = json.loads(Path("request.json").read_text(encoding="utf-8"))
if request.get("version") != 1 or request.get("task") != "probe":
    raise SystemExit("expected a version 1 probe request")
payload = {
    "SSL_CERT_FILE": os.environ.get("SSL_CERT_FILE"),
    "SSL_CERT_DIR": os.environ.get("SSL_CERT_DIR"),
    "REQUESTS_CA_BUNDLE": os.environ.get("REQUESTS_CA_BUNDLE"),
}
Path("ssl_env.json").write_text(json.dumps(payload), encoding="utf-8")
Path("result.json").write_text(json.dumps({
    "version": 1,
    "artifacts": [{"type": "scene_ir", "path": "ssl_env.json"}],
}), encoding="utf-8")
'''


def _usable_file(value: str | None) -> bool:
    return not value or Path(value).is_file()


def _probe(binary: str, registry: Path, *, cache_name: str) -> dict:
    config = json.loads(registry.read_text(encoding="utf-8"))
    config["cache_dir"] = str(registry.parent / cache_name)
    registry.write_text(json.dumps(config), encoding="utf-8")
    os.environ["BLINDER_PROVIDERS"] = str(registry)
    client = McpClient(binary, "--no-python")
    try:
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        job = client.tool("blinder_submit_job", {
            "provider": "ssl_probe",
            "task": "probe",
        })[0]["job_id"]
        deadline = time.monotonic() + 10
        data = None
        while time.monotonic() < deadline:
            data = client.tool("blinder_job_status", {"job_id": job})[0]
            if data["state"] not in ("running", "queued"):
                break
            time.sleep(0.02)
        else:
            raise AssertionError("SSL probe job never completed")
        assert data["state"] == "completed" and not data.get("cached"), data
        env_path = Path(data["directory"]) / data["result"]["artifacts"][0]["path"]
        return json.loads(env_path.read_text(encoding="utf-8"))
    finally:
        client.close()


def _assert_usable(env: dict, label: str) -> None:
    for key in ("SSL_CERT_FILE", "REQUESTS_CA_BUNDLE"):
        value = env.get(key)
        assert _usable_file(value), (
            f"{label}: {key}={value!r} is not a file; provider HTTPS will fail"
        )
    cert_dir = env.get("SSL_CERT_DIR")
    assert not cert_dir or Path(cert_dir).is_dir(), (
        f"{label}: SSL_CERT_DIR={cert_dir!r} is not a directory"
    )


def run(binary: str, root: Path) -> None:
    probe = root / "ssl_probe.py"
    probe.write_text(PROBE, encoding="utf-8")
    registry = root / "providers.json"
    registry.write_text(json.dumps({
        "version": 1,
        "cache_dir": str(root / "cache"),
        "providers": {
            "ssl_probe": {
                "version": "1.0",
                "tasks": ["probe"],
                "command": [sys.executable, str(probe)],
                "outputs": ["scene_ir"],
                "deterministic": True,
            },
        },
    }))

    os.environ.pop("SSL_CERT_FILE", None)
    os.environ.pop("SSL_CERT_DIR", None)
    os.environ.pop("REQUESTS_CA_BUNDLE", None)
    default_env = _probe(binary, registry, cache_name="cache-default")
    _assert_usable(default_env, "default")

    missing = root / "missing-ca.pem"
    os.environ["SSL_CERT_FILE"] = str(missing)
    dangling_env = _probe(binary, registry, cache_name="cache-dangling")
    _assert_usable(dangling_env, "dangling SSL_CERT_FILE")
    assert dangling_env.get("SSL_CERT_FILE") != str(missing), dangling_env

    print(
        "[PASS] ssl_cert_provider: "
        f"default SSL_CERT_FILE={default_env.get('SSL_CERT_FILE')!r} "
        f"after dangling override={dangling_env.get('SSL_CERT_FILE')!r}"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("binary")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        run(args.binary, Path(tmp))
