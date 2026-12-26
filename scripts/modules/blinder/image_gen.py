# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Call a host-configured image or texture generator and optionally attach the result.

The generator is an HTTP endpoint or a local CLI. Nothing is contacted at
import time. An unconfigured, timed-out, or failed backend returns a
structured diagnostic instead of raising through MCP startup.
"""

from __future__ import annotations

import atexit
import importlib.util
import os
import shutil
import tempfile
from contextlib import nullcontext
from pathlib import Path
from typing import Any

_TRUE_FLAGS = frozenset({"1", "true", "yes", "on"})
_FALSE_FLAGS = frozenset({"0", "false", "no", "off"})


def _adapter_path() -> Path | None:
    override = os.environ.get("BLINDER_IMAGE_GEN_ADAPTER", "").strip()
    candidates = []
    if override:
        candidates.append(Path(override))
    here = Path(__file__).resolve()
    candidates.append(here.parents[2] / "blinder_agent_kit" / "providers" / "image_gen.py")
    candidates.append(here.parents[3] / "agent-kit" / "providers" / "image_gen.py")
    for path in candidates:
        if path.is_file():
            return path
    return None


def _load_adapter():
    path = _adapter_path()
    if path is None:
        return None
    spec = importlib.util.spec_from_file_location("blinder_image_gen_adapter", path)
    if spec is None or spec.loader is None:
        return None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _cleanup_work(path: str) -> None:
    shutil.rmtree(path, ignore_errors=True)


def _gpu_lease_requested(settings: dict[str, str]) -> bool:
    """CLI backends take the GPU lease unless BLINDER_IMAGE_GEN_GPU_LEASE opts out."""
    raw = os.environ.get("BLINDER_IMAGE_GEN_GPU_LEASE")
    if isinstance(raw, str) and raw.strip():
        flag = raw.strip().lower()
        if flag in _TRUE_FLAGS:
            return True
        if flag in _FALSE_FLAGS:
            return False
    command = (settings.get("command") or "").strip()
    url = (settings.get("url") or "").strip()
    return bool(command) and not url


def _gpu_lease_context(enabled: bool):
    if not enabled:
        return nullcontext()
    from .providers import gpu_lease

    return gpu_lease()


def _diagnostic(code: str, message: str, **details: Any) -> dict[str, Any]:
    payload = {"ok": False, "code": code, "error": message, "configured": code != "UNCONFIGURED"}
    payload.update(details)
    if code == "UNCONFIGURED":
        payload["configured"] = False
        payload["hint"] = (
            "Set BLINDER_IMAGE_GEN_URL or BLINDER_IMAGE_GEN_CMD, or pass url or command."
        )
    return payload


def _attach_scene(
    image_path: str,
    *,
    load_image: bool,
    image_name: str | None,
    material: str | None,
    object_name: str | None,
) -> dict[str, Any]:
    import blinder

    attached: dict[str, Any] = {}
    image = None
    if load_image or material or object_name or image_name:
        image = blinder.data.images.load(image_path, check_existing=False)
        if image_name:
            image.name = image_name
        if image.packed_file is None:
            image.pack()
        attached["image"] = image.name
        attached["image_size"] = [int(image.size[0]), int(image.size[1])]
    material_name = material
    if object_name and not material_name:
        material_name = f"{object_name}_basecolor"
    if material_name:
        from .api import create_pbr_material

        mat = create_pbr_material(material_name, base_color_image=image_path, replace=True)
        attached["material"] = mat.name
        if object_name:
            obj = blinder.data.objects.get(object_name)
            if obj is None:
                raise ValueError(f"object {object_name!r} is not in the scene")
            if getattr(obj.data, "materials", None) is None:
                raise ValueError(f"object {object_name!r} cannot receive a material")
            if obj.data.materials:
                obj.data.materials[0] = mat
            else:
                obj.data.materials.append(mat)
            attached["object"] = obj.name
    return attached


def generate(
    prompt: str,
    *,
    negative_prompt: str | None = None,
    width: int | None = None,
    height: int | None = None,
    seed: int | None = None,
    tileable: bool = False,
    reference_image: str | None = None,
    output_path: str | None = None,
    url: str | None = None,
    command: str | None = None,
    generator_timeout_s: float | None = None,
    load_image: bool = False,
    image_name: str | None = None,
    material: str | None = None,
    object: str | None = None,
) -> dict[str, Any]:
    """Generate one image and optionally load it into the current scene."""
    adapter = _load_adapter()
    if adapter is None:
        return _diagnostic(
            "UNCONFIGURED",
            "Image generator adapter is not installed. Expected providers/image_gen.py.",
        )
    try:
        settings = adapter.settings_from(url=url, command=command, timeout_s=generator_timeout_s)
        request = adapter.normalize_request(
            prompt=prompt,
            negative_prompt=negative_prompt,
            width=width,
            height=height,
            seed=seed,
            tileable=tileable,
            reference_image=reference_image,
        )
    except adapter.ImageGenError as exc:
        if exc.code == "INVALID_PARAM":
            raise ValueError(exc.message) from exc
        return exc.as_dict()
    except (TypeError, ValueError) as exc:
        raise ValueError(str(exc)) from exc

    problem = adapter.install_error(settings)
    if problem:
        code = "UNCONFIGURED" if problem.startswith("Image generator is not configured") else "CONFIG"
        return _diagnostic(code, problem)

    work = Path(tempfile.mkdtemp(prefix="blinder_image_gen_"))
    keep_work = False
    leased = _gpu_lease_requested(settings)
    try:
        try:
            with _gpu_lease_context(leased):
                image, metadata = adapter.generate_bytes(settings, request, work)
                if output_path:
                    written = adapter.write_image(Path(output_path), image)
                else:
                    suffix = ".png" if adapter.image_kind(image) == "png" else ".jpg"
                    written = adapter.write_image(work / f"generated{suffix}", image)
                    keep_work = True
                    atexit.register(_cleanup_work, str(work))
                    for leftover in work.iterdir():
                        if leftover.name.startswith("generated"):
                            continue
                        if leftover.is_file() or leftover.is_symlink():
                            leftover.unlink(missing_ok=True)
                        elif leftover.is_dir():
                            shutil.rmtree(leftover, ignore_errors=True)
        except adapter.ImageGenError as exc:
            payload = exc.as_dict()
            payload["configured"] = True
            payload["gpu_lease"] = leased
            return payload

        result: dict[str, Any] = {
            "ok": True,
            "configured": True,
            "path": written,
            "format": adapter.image_kind(image),
            "width": request["width"],
            "height": request["height"],
            "tileable": request["tileable"],
            "bytes": len(image),
            "backend": metadata.get("backend"),
            "gpu_lease": leased,
        }
        if request["seed"] is not None:
            result["seed"] = request["seed"]
        if metadata.get("endpoint"):
            result["endpoint"] = metadata["endpoint"]
        wants_scene = bool(load_image or image_name or material or object)
        if wants_scene:
            try:
                result["scene"] = _attach_scene(
                    written,
                    load_image=True,
                    image_name=image_name,
                    material=material,
                    object_name=object,
                )
            except (ValueError, TypeError, RuntimeError, OSError) as exc:
                keep_work = True
                result["ok"] = False
                result["code"] = "SCENE_ATTACH_FAILED"
                result["error"] = str(exc)
                result["path"] = written
        return result
    finally:
        if not keep_work:
            _cleanup_work(str(work))
