# Blinder

## v2.0.0

Relocatable headless builds for Linux x64 and macOS arm64. This is a major
release: the product version jumps from `1.6.2` to `2.0.0`. The v1.6.2 tag
and its archives stay where they are.

### CAD / Parametric B-Rep Solid Modeling (`nanocct` / OpenCASCADE 8.0.2)

- Bundle `nanocct` 8.0.2.2 (OpenCASCADE 8.0.2) as the solid modeling kernel (#403).
- Store millimeter B-Rep solids and tessellate them per face (#404).
- Author millimeter planar sketches with holes, offsets, and SVG profiles (#405).
- Build millimeter solid features from sketches and stored solids (#406).
- Run B-Rep solid booleans and edge finishing, including fillets and chamfers (#407).
- Generate mechanical and horological solid parts (#408).
- Mate assemblies on datums and check B-Rep clearance and collision (#409).
- Import and export stored solids as STEP (#410).
- Prove the stack with a watch movement benchmark (#411).
- Snapshot solids and references across checkpoints (#426).

### Weft v6.2 Native Retopo & Mesh Pipeline

- Add the Weft v6.2 native build and ONNX runtime (#400).
- Make Weft v6.2 ONNX the default `blinder_retopo` backend (#401).
- Add an optional DINOv2 tier to `blinder_retopo` (#402).
- Build `game_lod` and custom `lods` chains from `blinder_retopo` (#439).
- Repair meshes with `auto`, `cad_import`, `game_ready`, and `print_ready` presets, plus `remove_internal`, `close_shell`, `recenter`, `triangulate`, and `quadify` (#437).
- Compare meshes in `world` space and align with `bbox`, `icp`, or a 4x4 matrix (#437).
- Sculpt with `radial`, `tiled`, and `combo` symmetry, plus `mirror_copy` and `break_symmetry` (#434).
- Replace the bundled Utah Teapot with the Houdini 100K pure-quad mesh (#414).

### Character, GNM Body v4, Groom, Cloth & Motion

- Add an in-process GNM head, a stubbed prediction provider, camera-projected skin, facial shaders, blendshape retarget, a hybrid jaw, creature landmarks, OpenXR lip-sync, and a face-to-body armature stitch (#325–#332).
- Load GNM Body v4, sample the skeleton, and apply swing-twist math (#412).
- Build GNM Body v4 characters with an 88-bone rig and MCP tools (#413).
- Hook an external ActionMeshV2 provider (#415).
- Convert grooms into hair cards and fur shells, groom coats with anatomic flow, simulate guides, add melanin and dual-lobe hair shaders, bake strand variation and hair-card maps, and project undercoat color onto parted skin (#351–#357).
- Sew parametric garments onto a body, add trims and wrinkle maps, and fit garments to a rig with poke-through push-out (#364–#366).
- Simulate XPBD cloth with pins, wind, and collision; add rips, scorch, wet cling, and looping wind; replace the cloth drape ray drop with the XPBD solver (#363, #367, #430).
- Rig and bake soft-body game characters, export game modes, and add squishy prop presets with drop baking (#391–#393).
- Retarget BVH and Mixamo clips, bake procedural walk/idle/gesture clips, polish skin weights, bake spring bones, stitch compressed clip packs, generate text motion, ingest video pose tracks, compile choreography, follow 3D paths, and ground feet on terrain (#334–#343).

### Materials, Lookdev, Video & FX

- Expand the material libraries: 32 metal/architectural/natural presets, glass/gem/subsurface/thin-film, micro-weave fabric, toon/gouache/halftone/ink/dither, ORM packing, ceramic, molten/emissive, creature coats, wood and metal finishes, liquids, tech composites, botanical and food, layering, material-from-image, machined product design, minerals, paper and packaging, tile and trim sheets, environmental aging, sci-fi physical media, and organic specialty presets (#349–#350, #358–#362, #373–#387).
- Promote builders to Cycles procedural graphs, wire geometric displacement and standalone volume materials, replace stylized UV ramps with analytic NPR graphs, and overhaul `material_ball` lookdev (#394–#399).
- Add shader-ball lookdev QA, color management, bloom, AOV passes, scene animation, camera paths, depth of field, and motion blur (#388, #417, #419).
- Read lookdev OpenEXR AOVs without the stripped OpenEXR Python wheel (#438).
- Render and edit native FFmpeg movies, mix and mux audio, and stitch multi-clip edits (#416, #418).
- Fracture meshes and bake VAT packs, generate VFX flipbooks, bake particle bursts, loop water surfaces, and add atmosphere and energy FX (#344–#348).
- Hook an external image and texture generator, then harden cleanup, downloads, and GPU lease sharing (#422, #424).

### MCP 2.0, Scene IR v1.1, Visual QA & Delivery Profiles

- Advertise 244 MCP tools. Limit discovery with `--profile`, reject out-of-profile calls with `--strict-profile`, and compact schemas with `--compact` / `--compact-schemas` (#420).
- Serve Streamable HTTP with `--transport http`, `Mcp-Session-Id`, Bearer auth, SSE progress, and Origin checks (#431).
- Return `structuredContent`, emit `notifications/progress` and `cancelled`, and list 7 MCP prompts (#423).
- Persist lookdev, camera optics, and CAD solids in Scene IR v1.1 (#428).
- Diff scenes with `blinder_diff_scene` and score perceptual QA with `blinder_visual_qa` (#432).
- Render `turntable` and `heatmap` contact sheets (#434).
- Sample sweeps with `random`, `lhs`, and `sobol` designs (#426).
- Verify delivery with five opt-in profiles: `realitykit`, `webgl`, `unreal`, `unity`, and `print3d`, on MCP and on `blinder -c validate` / `report` via `--delivery-profile` (#421, #433, #435).
- Document Blinder 2.0 MCP, Scene IR v1.1, and starter templates (#436).

### Headless Engine Cleanup & CI/Packaging

- Delete grease pencil modifiers, line art, conversion, and leftover editors; delete particle simulation, dynamic paint, motion tracking, and the node editor, while keeping loadable DNA (#368–#372, #390).
- Split production tools into a domain `ops_registry/` and share material map helpers in `material_common.py` (#425, #427).
- Add smoke and fast tiers plus JSON reporting to `run_suite.py` (#429).
- Expand relocatable clean-host verification to 73 suites, covering CAD/STEP, Weft ONNX, FFmpeg, MCP profiles and HTTP, delivery profiles, Scene IR v1.1, visual QA, XPBD cloth, and lookdev AOVs (#438).

### Quickstart

```bash
# Unpack the Linux tarball. The macOS archive uses the same layout when it is attached.
tar -xzf blinder-2.0.0-linux-x64.tar.gz
cd blinder-2.0.0-linux-x64
./blinder --version

# Print ready-to-paste MCP configs for Cursor, Claude Code, Claude Desktop, and Codex CLI
./print-mcp-config.sh
```

### Checksums

Verify downloads against `SHA256SUMS.txt` (`sha256sum -c SHA256SUMS.txt` or `shasum -a 256 -c SHA256SUMS.txt`).
