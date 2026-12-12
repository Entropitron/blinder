#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Offline provider: replay a host-selected recording when the brief matches."""

import hashlib
import json
from pathlib import Path
import shutil
import sys

request = json.loads(Path("request.json").read_text(encoding="utf-8"))
recording = Path(sys.argv[1])
original = json.loads((recording / "request.json").read_text(encoding="utf-8"))
for field in ("version", "task", "parameters"):
    if original[field] != request[field]:
        raise ValueError(f"Recording does not match {field}")
if [f["sha256"] for f in original["inputs"]] != [f["sha256"] for f in request["inputs"]]:
    raise ValueError("Recording does not match input content")

result = json.loads((recording / "result.json").read_text(encoding="utf-8"))
for item in result["artifacts"]:
    path = Path(item["path"])
    if path.is_absolute() or ".." in path.parts or path.name in ("request.json", "result.json", ".digest", "provenance.json"):
        raise ValueError("Expected a relative artifact path")
    path.parent.mkdir(exist_ok=True, parents=True)
    shutil.copyfile(recording / path, path)
    with path.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != item["sha256"]:
            raise ValueError("Artifact does not match the recording")
Path("result.json").write_text(json.dumps(result), encoding="utf-8")
