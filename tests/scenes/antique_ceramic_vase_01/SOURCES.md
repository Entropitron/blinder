# Antique Ceramic Vase 01

Source: https://polyhaven.com/a/antique_ceramic_vase_01

License: CC0. Poly Haven publishes this model as CC0.

Files:

- `antique_ceramic_vase_01_1k.usdc` from https://dl.polyhaven.org/file/ph-assets/Models/usd/1k/antique_ceramic_vase_01/antique_ceramic_vase_01_1k.usdc
- `textures/` sidecars named by that USDC, downloaded from the Poly Haven files API (`https://api.polyhaven.com/files/antique_ceramic_vase_01`) at 1K:
  - `antique_ceramic_vase_01_diff_1k.jpg`
  - `antique_ceramic_vase_01_metal_1k.exr`
  - `antique_ceramic_vase_01_rough_1k.exr`
  - `antique_ceramic_vase_01_nor_gl_1k.exr`

The crate already stores those paths as `./textures/<filename>`. Placing the sidecars in `textures/` next to the USDC is what makes them resolve. The asset paths inside the crate were not rewritten.
