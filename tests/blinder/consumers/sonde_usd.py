#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Read the relocated Sonde package with embedded or independent OpenUSD."""

from pathlib import Path
import sys
import zipfile

from pxr import Usd


def check(package, originals, validate):
    stage = Usd.Stage.Open(str(package))
    assert stage and not stage.GetCompositionErrors()
    maps = {"base_color", "normal", "ao", "metallic", "roughness", "height"}
    expected = {f"{package}[textures/{name}.png]" for name in maps}
    resolved = [prim.GetAttribute("inputs:file").Get().resolvedPath
                for prim in stage.Traverse() if prim.HasAttribute("inputs:file")]
    assert sorted(resolved) == sorted(expected), resolved
    with zipfile.ZipFile(package) as archive:
        for name in maps:
            assert archive.read(f"textures/{name}.png") == (originals / f"{name}.png").read_bytes()
    if validate:
        from pxr import UsdUtils, UsdValidation

        layers, assets, missing = UsdUtils.ComputeAllDependencies(str(package))
        assert len(layers) == 1 and set(assets) == expected and not missing, (layers, assets, missing)
        registry = UsdValidation.ValidationRegistry()
        names = [v.name for v in registry.GetAllValidatorMetadata() if not v.isSuite]
        assert {"usdUtilsValidators:UsdzPackageValidator", "usdShadeValidators:NormalMapTextureValidator"} <= set(names)
        validators = registry.GetOrLoadValidatorsByName(names)
        assert len(validators) == len(names)
        issues = UsdValidation.ValidationContext(validators).Validate(stage)
        assert not issues, [item.GetErrorAsString() for item in issues]
        print("Independent OpenUSD", Usd.GetVersion(), len(validators), "validators; six packaged maps")


if __name__ == "__main__":
    check(Path(sys.argv[-2]), Path(sys.argv[-1]), "--validate" in sys.argv)
