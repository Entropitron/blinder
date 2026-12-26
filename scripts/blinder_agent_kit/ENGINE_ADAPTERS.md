# First-party engine adapters

These helpers load a delivered GLB or USDZ and read Blinder runtime IDs and
events when `extras.blinder_runtime` or the `.runtime.json` sidecar is present.
They do not author scenes.

## Unreal

Run `unreal_import.py` from the Unreal Editor Python console after enabling
the Python Editor Script Plugin and Interchange:

```python
import unreal_import
unreal_import.import_delivery("/path/to/asset.glb", "/Game/Blinder")
```

The helper imports the file, then prints scene and node runtime IDs from the
sidecar or glTF extras.

## Unity

Copy `unity/BlinderGltfLoader.cs` into an Editor or runtime assembly that
already references a glTF importer such as UnityGLTF or glTFast. Call
`BlinderGltfLoader.ReadRuntime(json)` on the imported glTF JSON.

## Three.js and Babylon.js

```javascript
import { loadBlinderGlb } from './three_loader.mjs';
const asset = await loadBlinderGlb('/asset.glb');
```

```javascript
import { loadBlinderGlb } from './babylon_loader.mjs';
const asset = await loadBlinderGlb(scene, '/asset.glb');
```

Both loaders return `{ scene, runtime }` where `runtime` is the
`blinder_runtime` block when the file carries one.
