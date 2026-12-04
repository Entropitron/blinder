<!--
SPDX-FileCopyrightText: 2026 Blinder Contributors
SPDX-License-Identifier: GPL-3.0-or-later
-->

# Security Policy

## Reporting a Vulnerability

Please do **not** open a public GitHub issue for security vulnerabilities.

Use GitHub's private vulnerability reporting on
[Entropitron/blinder](https://github.com/Entropitron/blinder/security/advisories/new)
to disclose security issues confidentially. Include reproduction steps, affected
versions or commits, and any suggested mitigation.

## Threat Model & Agent Execution Boundary

Blinder embeds a full Python runtime (`blinder`) and evaluates `.blend` files,
Python scripts, and procedural node/driver graphs.

- **Untrusted `.blend` files and Python scripts are arbitrary code execution
  boundaries.** Blinder agent builds disable online access and user config
  loading by default, but they are **not** a security sandbox.
- When running AI-generated or untrusted scripts/assets, isolate the `blinder`
  process with OS-level sandboxing (containers, seccomp/AppArmor, read-only
  mounts, network namespace isolation, CPU/memory/wall-clock limits).
- Do not run Blinder with elevated privileges or with ambient credentials in
  its environment.

## Supply-Chain & CI Controls

- GitHub Actions workflows run with read-only `GITHUB_TOKEN` permissions
  (`contents: read`), `persist-credentials: false`, and third-party actions
  pinned to full 40-character commit SHAs.
- External third-party source archives fetched in CI must be verified against
  pinned SHA-256 checksums before extraction.
- Never use `pull_request_target` with untrusted pull-request code.
