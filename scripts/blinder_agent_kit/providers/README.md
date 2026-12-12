<!-- SPDX-License-Identifier: GPL-3.0-or-later -->

# Provider protocol v1

Use any language or runtime. Blinder starts an executable selected by the host,
with a new working directory per job. It does not give providers a live scene.
The process inherits the host environment and filesystem access; it is not
sandboxed. Keep the registry and cache private. Configure any remote endpoint,
credentials and permission to transmit input files outside the recipe.

Set `BLINDER_PROVIDERS=/work/providers.json` on the MCP server. Replace the
paths with absolute paths on the host. This example needs only Python 3:

```json
{
  "version": 1,
  "cache_dir": "/work/provider-cache",
  "providers": {
    "local": {
      "command": ["/usr/bin/python3", "/repo/scripts/blinder_agent_kit/providers/finish.py"],
      "version": "1.0",
      "tasks": ["finish"],
      "outputs": ["scene_ir"],
      "deterministic": true,
      "timeout_s": 60,
      "parameters": {
        "type": "object",
        "required": ["material", "color"],
        "additionalProperties": false,
        "properties": {
          "material": {"type": "string"},
          "color": {
            "type": "array", "minItems": 3, "maxItems": 3,
            "items": {"type": "number", "minimum": 0, "maximum": 1}
          }
        }
      }
    }
  }
}
```

Call `blinder_providers`, then `blinder_submit_job`:

```json
{
  "provider": "local", "task": "finish",
  "parameters": {"material": "Enamel", "color": [0.01, 0.08, 0.5]},
  "inputs": ["/repo/tests/blinder/fixtures/task_lamp.blinder.json"]
}
```

Pass the returned `job_id` to `blinder_job_status` or `blinder_cancel_job`.
States are `queued`, `running`, `completed`, `cancelled` and `failed`.
On completion, join `directory` and each `result.artifacts[].path`. To use
this example, pass the resulting recipe path to `blinder_load_scene`. Use
absolute resource paths in generated recipes or copy dependencies alongside.

## Implementing a provider

1. Read `request.json`. It contains `version: 1`, `provider`,
   `provider_version`, `task`, `parameters` and `inputs`, an array of
   `{path, sha256}` objects. Inputs are absolute paths, not copies. Do not
   modify them. Parameter validation uses the [Scene IR validator's
   subset](../../modules/blinder/scene_ir_schema.py) of JSON Schema; enforce
   task-specific constraints inside the provider as well.
2. Optionally write `progress.json` with `{"fraction":0.5}`. Write outputs
   under the working directory. Return relative, unique paths to regular
   files, including every companion file needed by an asset. Do not use the
   names `request.json`, `result.json`, `provenance.json` or `.digest`; the
   host owns those files.
3. Write `result.json` and exit zero. A minimal response is
   `{"version":1,"artifacts":[{"type":"scene_ir","path":"variant.blinder.json"}]}`.
   Types must appear in `outputs`; adapters can supply additional JSON such
   as confidence or units. Avoid personal identifiers. Exit nonzero to fail.
   The host discards stdout and stderr.
4. The host records file sizes and hashes. It checks inputs again before
   committing the results, and writes `provenance.json` with the SHA-256 of
   the executable and of each absolute file path in the command. Completed
   jobs can be opened by ID after restart. Point `cache_dir` at a moved or
   copied cache and the same IDs resolve; the ID does not include the cache
   path. A changed executable or script makes that ID stale instead of
   reusing the accepted artifact. In-flight work does not resume. The cache
   is host-managed; evict unused job directories when idle.

Only set `deterministic` when the provider is repeatable. The cache key
includes registry settings, parameters, absolute paths, input hashes and the
local executable and script hashes. Bump the provider version when weights
or a remote backend change and that code is not a file in the command.
Declare indirect inputs explicitly. `hardware` and `cost` are optional
descriptive fields, not enforced resource limits.

## Offline fixtures

`finish.py` recolors one material on a Scene IR input. `mesh.py` and
`motion.py` do not read that input and do not call each other. `mesh.py`
writes a cylinder from `sides`, `radius` and `height` (`mesh` task).
`motion.py` writes linear keyframes on a pivot from `samples`, `degrees`
and `axis` (`X`, `Y` or `Z`, `motion` task). Register each with its own
command and parameter schema. The same parameters and script bytes produce
the same job ID on an empty cache directory.

To replay a recording without the original backend, register another provider
with the same task and output types. Set its command to
`["/usr/bin/python3","/repo/scripts/blinder_agent_kit/providers/replay.py","/work/provider-cache/JOB_ID"]`
(Python 3.11+). The [replay adapter](replay.py) checks the task, parameters,
ordered input hashes and recorded output hashes before returning the files.
The [MCP test](../../../tests/blinder/providers_test.py) exercises this swap,
failure, cancellation, restart from a moved cache, repeatable mesh and motion
generation, rejection of a damaged cached artifact, and stale results after
the executable or script bytes change.
