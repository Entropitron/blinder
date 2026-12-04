# Blinder Python client

`blinder_client` is a zero-dependency client for a headless Blinder worker
(`blinder -c serve`). It uses only the Python standard library and does not
import `blinder`, so it can run in external scripts, agents, pytest, or a web backend.

Add the parent of this directory to `sys.path` (in a release bundle that parent
is `sdk/`):

```python
from blinder_client import BlinderClient

with BlinderClient("/path/to/blinder", transport="stdio", timeout=120, default_timeout=30) as client:
    print(client.ping())
    client.compile_scene({
        "schema_version": "1.0",
        "name": "Box",
        "materials": {"Mat": {"pbr": {"base_color": [0.2, 0.4, 0.9, 1.0]}}},
        "objects": [{
            "name": "Box",
            "kind": "cube",
            "params": {"size": 1.0},
            "location": [0.0, 0.0, 0.5],
            "uv_project": "smart",
            "material": "Mat",
        }],
    })
    client.export_asset("box.glb", profile="gltf_glb", qa_strict=True)
```

`transport="unix"` launches `blinder -c serve --socket ... --ready-file ...` and
waits until the worker is accepting connections. `BlinderClient.connect_socket(path)`
attaches to a worker that is already listening.

`call(method, params)` is the low-level JSON-RPC request. Convenience methods
cover the worker surface (`compile_scene`, `qa_validate`, `render_turntable`,
`usd_compose`, and the rest). Worker errors raise `BlinderClientError` with
`code`, `message`, `data`, and `reports`.
