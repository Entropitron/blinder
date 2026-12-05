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
