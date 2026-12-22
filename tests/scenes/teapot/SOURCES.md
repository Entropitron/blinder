# Teapot

Source: https://github.com/usd-wg/assets/tree/main/full_assets/Teapot

License: CC0 / public domain. The upstream `README.md` in this directory is kept, including its License section.

Vendored from the root `Teapot.usd` layer and the files it composes:

- `Teapot.usd`, `Teapot_Payload.usd`, `Teapot_Materials.usd`, `Teapot_Geometry.usd`
- `geo/UtahTeapot.usd`, `geo/FancyTeapot.usd`
- `textures/tea_set_01_diff_2k.jpg`, `textures/tea_set_01_arm_2k.jpg` (referenced by the PorcelainFlowers material)
- `cards/Utah/` and `cards/Fancy/` (card textures named by the root layer)

`DrawModes.usd`, screenshots, and thumbnails are not referenced by the root layer and are not included.

The upstream root selects the Utah model variant, whose default shading variant is CeramicLimeGreen and does not use the texture maps. These copies set `modelVariant` to `Fancy` on `Teapot.usd`, `Teapot_Geometry.usd`, and `Teapot_Materials.usd` so opening the root resolves the PorcelainFlowers material and those two textures. Utah geometry and its card textures remain in the tree.

`geo/UtahTeapot.usd` is no longer the upstream low-resolution Utah mesh. It is a Houdini 22.0.508 pure-quad Utah Teapot built from parametric patches and delivered on 2026-12-21. The source archive SHA-256 is `4698eb9cd787007005a3532221008b103a963e51b364efa50a4d4d302cc3d296`. The authored mesh is `utah_teapot_100k_houdini_zup.usda` (SHA-256 `7ef5be11af8b12f2bec40cc4bd04b08a7bccdb0e53d0055111df735237985e40`): 99,825 quads, 0 triangles, 0 n-gons, 100,156 vertices, three shells (body and handle 63,525, lid 24,200, spout 12,100), face-varying `st` UVs in 33 islands with 0% overlap, and smooth outward normals.

The committed file keeps the `/UtahTeapot/Geometry` prim path, Y-up axis, metres, and the previous teapot size and orientation: bottom at Y = 0, spout toward +Z, handle toward -Z. The Houdini mesh is Z-up with the spout on +X, so it is rotated by the cyclic map `(x, y, z) -> (y, z, x)` and uniformly scaled so the lid height stays `0.22956148`. The file is written as a USD crate. One coincident lid-pole vertex is duplicated so the 220 collapsed finial quads keep unique corner indices; Blinder then imports 99,825 quads and the `st` UVs. The Utah `extentsHint` on `Teapot.usd` matches the converted bounds.
