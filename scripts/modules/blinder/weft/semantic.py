# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Optional DINOv2 semantic features for Weft v6.2.

``dino_tier="off"`` is the default. That path never imports PyTorch and feeds
the ONNX model the --no-dino zeros. Any other tier needs a separate PyTorch
environment, a Weft checkpoint with the 48-d projection, and cached DINOv2
weights. Those are not part of the base Blinder bundle.
"""

from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path

import numpy as np

DINO_TIERS = (
    "off",
    "dinov2-small",
    "dinov2-base",
    "dinov2-large",
    "dinov2-giant",
)
MODEL_TIERS = {
    "dinov2-small": ("facebook/dinov2-small", "dinov2_vits14", 384),
    "dinov2-base": ("facebook/dinov2-base", "dinov2_vitb14", 768),
    "dinov2-large": ("facebook/dinov2-large", "dinov2_vitl14", 1024),
    "dinov2-giant": ("facebook/dinov2-giant", "dinov2_vitg14", 1536),
}
SEM_DIM = 48
_PATCH = 14
_VIEW = 224
_PROVIDER = None


class SemanticError(RuntimeError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def set_provider(provider) -> None:
    """Install a test double. ``None`` restores the real extractor.

    The provider is ``(vertices, triangles, tier, checkpoint, cache_dir) -> dict``
    with ``sem_feats`` of shape ``(faces, 48)``. It is not used for ``dino_tier="off"``.
    """
    global _PROVIDER
    _PROVIDER = provider


def normalize_tier(tier: str | None) -> str:
    if tier is None:
        return "off"
    if not isinstance(tier, str) or tier not in DINO_TIERS:
        names = ", ".join(DINO_TIERS)
        raise SemanticError("INVALID_PARAM", f"dino_tier must be one of {names}.")
    return tier


def runtime_status() -> dict:
    """Capabilities for ``blinder_info``. Does not import PyTorch."""
    onnx = _onnx_available()
    torch_ok = torch_installed()
    checkpoint = checkpoint_file(None)
    tiers = ["off"]
    if torch_ok and checkpoint is not None and _extractor_installed():
        for name in MODEL_TIERS:
            if tier_weights_present(name, None):
                tiers.append(name)
    return {
        "onnx_available": onnx,
        "torch_available": torch_ok,
        "available_dino_tiers": tiers,
        "default_backend": "weft",
        "default_dino_tier": "off",
        "checkpoint_found": checkpoint is not None,
    }


def torch_installed() -> bool:
    """True when torch is importable, or sits in ``BLINDER_WEFT_TORCH_ENV``.

    ``find_spec`` does not execute the package, so a status probe does not put
    ``torch`` in ``sys.modules``.
    """
    if importlib.util.find_spec("torch") is not None:
        return True
    return any((site / "torch" / "__init__.py").is_file() for site in _torch_sites())


def validate(tier: str | None, checkpoint: str | None, cache_dir: str | None) -> str:
    """Reject a bad tier, or a tier whose optional runtime is not installed."""
    name = normalize_tier(tier)
    if name == "off" or _PROVIDER is not None:
        return name
    missing = _missing(name, checkpoint, cache_dir)
    if missing:
        raise SemanticError("DEPENDENCY_MISSING", install_message(name, missing))
    return name


def resolve(vertices, triangles, tier: str | None, checkpoint: str | None = None, cache_dir: str | None = None) -> dict:
    """Return semantic feeds for one triangle mesh.

    ``off`` returns no arrays. A requested tier returns ``sem_feats`` ``(F, 48)``,
    ``has_sem`` ones, and a prototype prior (zeros when the checkpoint has none).
    """
    name = validate(tier, checkpoint, cache_dir)
    faces = int(len(triangles))
    if name == "off":
        return {
            "tier": "off",
            "used": False,
            "sem_feats": None,
            "has_sem": None,
            "prototype_prior": None,
        }
    if _PROVIDER is not None:
        produced = _PROVIDER(vertices, triangles, name, checkpoint, cache_dir)
        return _pack_provider(produced, faces, name)
    return _extract(vertices, triangles, name, checkpoint, cache_dir)


def project_to_sem(raw, mean, components) -> np.ndarray:
    """Project per-face DINOv2 features to the 48-d ONNX input."""
    values = np.asarray(raw, dtype=np.float64)
    center = np.asarray(mean, dtype=np.float64).reshape(-1)
    matrix = np.asarray(components, dtype=np.float64)
    if matrix.ndim != 2:
        raise SemanticError("DEPENDENCY_MISSING", "sem_pca_components must be a 2-d matrix.")
    if matrix.shape[0] != SEM_DIM and matrix.shape[1] == SEM_DIM:
        matrix = matrix.T
    if values.ndim != 2 or center.shape != (values.shape[1],) or matrix.shape != (SEM_DIM, values.shape[1]):
        raise SemanticError(
            "DEPENDENCY_MISSING",
            "The Weft checkpoint PCA does not match this DINOv2 width. "
            f"features {tuple(values.shape)}, mean {tuple(center.shape)}, components {tuple(matrix.shape)}.",
        )
    return ((values - center) @ matrix.T).astype(np.float32)


def aggregate_patch_features(tokens, face_id, ndv, n_faces: int, patch: int = _PATCH) -> np.ndarray:
    """Average patch tokens onto triangles using the raster face ids."""
    hidden = np.asarray(tokens, dtype=np.float64)
    faces = np.asarray(face_id)
    weights = np.asarray(ndv, dtype=np.float64)
    if faces.ndim != 3:
        raise ValueError("face_id must have shape (views, height, width)")
    views, height, width = faces.shape
    grid_h, grid_w = height // patch, width // patch
    if grid_h < 1 or grid_w < 1 or hidden.shape[:2] != (views, grid_h * grid_w):
        raise ValueError(
            f"token grid {hidden.shape} does not match face id {(views, height, width)} at patch {patch}"
        )
    dim = int(hidden.shape[-1])
    hidden = hidden.reshape(views, grid_h, grid_w, dim)
    acc = np.zeros((n_faces, dim), dtype=np.float64)
    mass = np.zeros(n_faces, dtype=np.float64)
    for view in range(views):
        for gy in range(grid_h):
            for gx in range(grid_w):
                block_f = faces[view, gy * patch:(gy + 1) * patch, gx * patch:(gx + 1) * patch].ravel()
                block_w = weights[view, gy * patch:(gy + 1) * patch, gx * patch:(gx + 1) * patch].ravel()
                valid = block_f >= 0
                if not np.any(valid):
                    continue
                token = hidden[view, gy, gx]
                for face in np.unique(block_f[valid]):
                    mask = block_f == int(face)
                    covered = float(np.clip(block_w[mask], 0.0, None).sum())
                    if covered <= 0.0:
                        covered = float(mask.sum())
                    acc[int(face)] += token * covered
                    mass[int(face)] += covered
    seen = mass > 0.0
    if not np.any(seen):
        raise SemanticError("WEFT_FAILED", "DINOv2 raster views did not cover any triangle.")
    acc[seen] /= mass[seen, None]
    if not np.all(seen):
        acc[~seen] = acc[seen].mean(axis=0)
    return acc.astype(np.float32)


def install_message(tier: str, missing: list[str]) -> str:
    repo, _hub, _dim = MODEL_TIERS[tier]
    joined = ", ".join(missing)
    return (
        f"DINOv2 tier {tier!r} is not available ({joined}). "
        "The base Blinder bundle stays ONNX-only and does not include PyTorch. "
        "Install this tier into its own environment. Do not install torch into the Blinder prefix.\n"
        "  python3 -m venv \"$HOME/.blinder-weft-torch\"\n"
        "  \"$HOME/.blinder-weft-torch/bin/pip\" install torch --index-url https://download.pytorch.org/whl/cpu\n"
        "  \"$HOME/.blinder-weft-torch/bin/pip\" install transformers\n"
        f"  \"$HOME/.blinder-weft-torch/bin/python\" -c \"from transformers import AutoModel; "
        f"AutoModel.from_pretrained('{repo}')\"\n"
        "  export BLINDER_WEFT_TORCH_ENV=\"$HOME/.blinder-weft-torch\"\n"
        "  export BLINDER_WEFT_CHECKPOINT=/path/to/v6_2_best_model.pt\n"
        "  export BLINDER_WEFT_DINO_CACHE=\"$HOME/.cache/huggingface\"\n"
        "BLINDER_WEFT_TORCH_ENV may be the venv root or the site-packages directory that contains torch. "
        "Or pass weft_checkpoint and dino_cache_dir to blinder_retopo. "
        "The checkpoint must contain sem_pca_mean and sem_pca_components, "
        f"or tier_adapters[{tier!r}], so features project to 48 dimensions. "
        "A GPU is optional; CPU PyTorch is enough. "
        "dino_tier 'off' remains the default and does not import PyTorch."
    )


def checkpoint_file(explicit: str | None) -> Path | None:
    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit).expanduser())
    env = os.environ.get("BLINDER_WEFT_CHECKPOINT")
    if env:
        candidates.append(Path(env).expanduser())
    try:
        from .paths import model_path

        candidates.append(model_path().with_name("v6_2_best_model.pt"))
    except Exception:
        pass
    for path in candidates:
        if path.is_file():
            return path
    return None


def tier_weights_present(tier: str, cache_dir: str | None) -> bool:
    repo, _hub, _dim = MODEL_TIERS[tier]
    folder = "models--" + repo.replace("/", "--")
    roots = _cache_roots(cache_dir)
    if cache_dir:
        # An explicit cache is the only place that counts.
        return _folder_in(roots[:1], folder) or _hub_checkout(roots[:1])
    return _folder_in(roots, folder) or _hub_checkout(roots)


def _onnx_available() -> bool:
    try:
        from .paths import driver_path, model_path

        model_path()
        driver_path("ring_parameterizer")
        driver_path("qex_extract")
    except Exception:
        return False
    return importlib.util.find_spec("onnxruntime") is not None


def _torch_sites() -> list[Path]:
    env = os.environ.get("BLINDER_WEFT_TORCH_ENV")
    if not env:
        return []
    root = Path(env).expanduser()
    if not root.exists():
        return []
    if (root / "torch" / "__init__.py").is_file():
        return [root]
    found = [path for path in root.glob("lib/python*/site-packages") if path.is_dir()]
    return found


def _module_on_disk(name: str) -> bool:
    if importlib.util.find_spec(name) is not None:
        return True
    for site in _torch_sites():
        if (site / name / "__init__.py").is_file() or (site / f"{name}.py").is_file():
            return True
    return False


def _extractor_installed() -> bool:
    if _module_on_disk("transformers"):
        return True
    return _hub_checkout(_cache_roots(None))


def _cache_roots(cache_dir: str | None) -> list[Path]:
    roots: list[Path] = []
    if cache_dir:
        roots.append(Path(cache_dir).expanduser())
    env = os.environ.get("BLINDER_WEFT_DINO_CACHE")
    if env:
        roots.append(Path(env).expanduser())
    hf_home = os.environ.get("HF_HOME")
    if hf_home:
        roots.append(Path(hf_home).expanduser())
    roots.append(Path.home() / ".cache" / "huggingface")
    roots.append(Path.home() / ".cache" / "huggingface" / "hub")
    roots.append(Path.home() / ".cache" / "torch" / "hub")
    return roots


def _folder_in(roots: list[Path], folder: str) -> bool:
    for root in roots:
        if (root / folder).is_dir() or (root / "hub" / folder).is_dir():
            return True
    return False


def _hub_checkout(roots: list[Path]) -> bool:
    for root in roots:
        if (root / "facebookresearch_dinov2_main").is_dir():
            return True
        if root.name == "hub" and (root / "facebookresearch_dinov2_main").is_dir():
            return True
    return False


def _missing(tier: str, checkpoint: str | None, cache_dir: str | None) -> list[str]:
    missing = []
    if not torch_installed():
        missing.append("PyTorch (torch)")
    if not _extractor_installed():
        missing.append("DINOv2 extractor (transformers, or a torch.hub dinov2 checkout)")
    if checkpoint_file(checkpoint) is None:
        missing.append("Weft checkpoint v6_2_best_model.pt (weft_checkpoint or BLINDER_WEFT_CHECKPOINT)")
    if not tier_weights_present(tier, cache_dir):
        repo = MODEL_TIERS[tier][0]
        missing.append(f"cached DINOv2 weights for {repo}")
    return missing


def _pack_provider(produced, faces: int, tier: str) -> dict:
    if not isinstance(produced, dict) or "sem_feats" not in produced:
        raise SemanticError("WEFT_FAILED", "The semantic provider must return sem_feats.")
    sem = np.ascontiguousarray(produced["sem_feats"], dtype=np.float32)
    if sem.shape != (faces, SEM_DIM):
        raise SemanticError("WEFT_FAILED", f"sem_feats must have shape ({faces}, {SEM_DIM}).")
    if not np.isfinite(sem).all():
        raise SemanticError("WEFT_FAILED", "sem_feats must be finite.")
    prior = produced.get("prototype_prior")
    if prior is None:
        prior_arr = np.zeros(faces, dtype=np.float32)
    else:
        prior_arr = np.ascontiguousarray(prior, dtype=np.float32).reshape(-1)
        if prior_arr.shape != (faces,) or not np.isfinite(prior_arr).all():
            raise SemanticError("WEFT_FAILED", f"prototype_prior must have shape ({faces},).")
    return {
        "tier": tier,
        "used": True,
        "sem_feats": sem,
        "has_sem": np.ones((faces, 1), dtype=np.float32),
        "prototype_prior": prior_arr,
    }


def _activate_torch_env() -> None:
    for site in _torch_sites():
        text = str(site)
        if text not in sys.path:
            sys.path.insert(0, text)


def _as_numpy(value) -> np.ndarray | None:
    if value is None:
        return None
    if hasattr(value, "detach"):
        value = value.detach()
    if hasattr(value, "cpu"):
        value = value.cpu()
    array = np.asarray(value, dtype=np.float32)
    return array


def _lookup(blob, *names):
    if not isinstance(blob, dict):
        return None
    for name in names:
        if name in blob and blob[name] is not None:
            return blob[name]
    for nest in ("semantic", "sem", "extra", "config", "meta"):
        inner = blob.get(nest)
        found = _lookup(inner, *names)
        if found is not None:
            return found
    return None


def _load_checkpoint(path: Path) -> dict:
    _activate_torch_env()
    import torch

    try:
        blob = torch.load(path, map_location="cpu", weights_only=False)
    except TypeError:
        blob = torch.load(path, map_location="cpu")
    if hasattr(blob, "state_dict") and not isinstance(blob, dict):
        blob = {"state_dict": blob.state_dict()}
    if not isinstance(blob, dict):
        raise SemanticError(
            "DEPENDENCY_MISSING",
            f"Weft checkpoint {path} is not a dict, so sem_pca_mean and sem_pca_components cannot be read.",
        )
    return blob


def _projection_from_checkpoint(blob: dict, tier: str, width: int):
    adapters = _lookup(blob, "tier_adapters") or {}
    adapter = adapters.get(tier) if isinstance(adapters, dict) else None
    if adapter is not None:
        if isinstance(adapter, dict):
            weight = _as_numpy(adapter.get("weight"))
            bias = _as_numpy(adapter.get("bias"))
        else:
            weight = _as_numpy(getattr(adapter, "weight", None))
            bias = _as_numpy(getattr(adapter, "bias", None))
        if weight is None:
            raise SemanticError("DEPENDENCY_MISSING", f"tier_adapters[{tier!r}] has no weight.")
        return ("adapter", weight, bias)
    mean = _as_numpy(_lookup(blob, "sem_pca_mean", f"sem_pca_mean_{tier}"))
    components = _as_numpy(_lookup(blob, "sem_pca_components", f"sem_pca_components_{tier}"))
    if mean is None or components is None:
        raise SemanticError(
            "DEPENDENCY_MISSING",
            "The Weft checkpoint is missing sem_pca_mean and sem_pca_components "
            f"(or tier_adapters[{tier!r}]). Those tensors are not in the ONNX file.",
        )
    return ("pca", mean, components)


def _apply_projection(raw: np.ndarray, kind: str, left, right) -> np.ndarray:
    if kind == "pca":
        return project_to_sem(raw, left, right)
    weight = np.asarray(left, dtype=np.float64)
    if weight.shape[0] != SEM_DIM and weight.shape[1] == SEM_DIM:
        weight = weight.T
    if weight.shape != (SEM_DIM, raw.shape[1]):
        raise SemanticError(
            "DEPENDENCY_MISSING",
            f"tier adapter weight {tuple(weight.shape)} does not map {raw.shape[1]}-d features to {SEM_DIM}.",
        )
    projected = raw.astype(np.float64) @ weight.T
    if right is not None:
        bias = np.asarray(right, dtype=np.float64).reshape(-1)
        if bias.shape == (SEM_DIM,):
            projected = projected + bias
    return projected.astype(np.float32)


def _prototype_prior(sem: np.ndarray, blob: dict) -> np.ndarray:
    prototypes = _as_numpy(_lookup(blob, "dino_prototypes"))
    scales = _as_numpy(_lookup(blob, "dino_prototype_log_scale", "prototype_log_scale"))
    faces = sem.shape[0]
    if prototypes is None or scales is None:
        return np.zeros(faces, dtype=np.float32)
    prototypes = np.asarray(prototypes, dtype=np.float64)
    scales = np.asarray(scales, dtype=np.float64).reshape(-1)
    if prototypes.ndim != 2 or prototypes.shape[1] != SEM_DIM or scales.shape != (prototypes.shape[0],):
        return np.zeros(faces, dtype=np.float32)
    sem_n = sem.astype(np.float64)
    sem_n = sem_n / np.maximum(np.linalg.norm(sem_n, axis=1, keepdims=True), 1e-12)
    proto_n = prototypes / np.maximum(np.linalg.norm(prototypes, axis=1, keepdims=True), 1e-12)
    similarity = sem_n @ proto_n.T
    similarity = similarity - similarity.max(axis=1, keepdims=True)
    weights = np.exp(similarity)
    weights /= np.maximum(weights.sum(axis=1, keepdims=True), 1e-12)
    return (weights @ scales).astype(np.float32)


def _vertex_normals(vertices, triangles) -> np.ndarray:
    points = np.asarray(vertices, dtype=np.float64)
    tris = np.asarray(triangles, dtype=np.int64)
    face_n = np.cross(points[tris[:, 1]] - points[tris[:, 0]], points[tris[:, 2]] - points[tris[:, 0]])
    normals = np.zeros_like(points)
    for corner in range(3):
        np.add.at(normals, tris[:, corner], face_n)
    length = np.linalg.norm(normals, axis=1, keepdims=True)
    return (normals / np.maximum(length, 1e-12)).astype(np.float32)


def _views():
    dirs = np.array(
        [[1, 0, 0], [-1, 0, 0], [0, 1, 0], [0, -1, 0], [0, 0, 1], [0, 0, -1]],
        dtype=np.float32,
    )
    ups = np.array(
        [[0, 1, 0], [0, 1, 0], [0, 0, 1], [0, 0, 1], [0, 1, 0], [0, 1, 0]],
        dtype=np.float32,
    )
    return dirs, ups


def _run_dinov2(rgb: np.ndarray, tier: str, cache_dir: str | None):
    _activate_torch_env()
    import torch

    repo, hub_name, width = MODEL_TIERS[tier]
    images = torch.from_numpy(np.ascontiguousarray(rgb)).permute(0, 3, 1, 2).float() / 255.0
    mean = torch.tensor([0.485, 0.456, 0.406], dtype=images.dtype).view(1, 3, 1, 1)
    std = torch.tensor([0.229, 0.224, 0.225], dtype=images.dtype).view(1, 3, 1, 1)
    pixel_values = (images - mean) / std
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    pixel_values = pixel_values.to(device)
    cache = cache_dir or os.environ.get("BLINDER_WEFT_DINO_CACHE")
    model = None
    if _module_on_disk("transformers"):
        from transformers import AutoModel

        model = AutoModel.from_pretrained(repo, cache_dir=cache)
        model.eval()
        model.to(device)
        with torch.no_grad():
            output = model(pixel_values=pixel_values)
        hidden = output.last_hidden_state if hasattr(output, "last_hidden_state") else output[0]
        tokens = hidden[:, 1:, :].detach().float().cpu().numpy()
    else:
        model = torch.hub.load("facebookresearch/dinov2", hub_name)
        model.eval()
        model.to(device)
        with torch.no_grad():
            features = model.forward_features(pixel_values)
        tokens = features["x_norm_patchtokens"].detach().float().cpu().numpy()
    if tokens.shape[-1] != width:
        raise SemanticError(
            "WEFT_FAILED",
            f"DINOv2 {tier} returned width {tokens.shape[-1]}, expected {width}.",
        )
    return tokens


def _extract(vertices, triangles, tier: str, checkpoint: str | None, cache_dir: str | None) -> dict:
    from .mesh_features import normalize_vertices
    from .native import rasterize_views

    path = checkpoint_file(checkpoint)
    if path is None:
        raise SemanticError("DEPENDENCY_MISSING", install_message(tier, _missing(tier, checkpoint, cache_dir)))
    try:
        blob = _load_checkpoint(path)
    except SemanticError:
        raise
    except Exception as exc:
        raise SemanticError("DEPENDENCY_MISSING", f"Could not read Weft checkpoint {path} ({exc}).") from exc
    _repo, _hub, width = MODEL_TIERS[tier]
    kind, left, right = _projection_from_checkpoint(blob, tier, width)
    points, _center, _scale = normalize_vertices(np.asarray(vertices, dtype=np.float64))
    tris = np.asarray(triangles, dtype=np.int32)
    normals = _vertex_normals(points, tris)
    dirs, ups = _views()
    try:
        rgb, face_id, ndv = rasterize_views(points.astype(np.float32), normals, tris, dirs, ups, _VIEW, _VIEW)
    except Exception as exc:
        raise SemanticError("WEFT_FAILED", f"fast_raster failed while building DINOv2 views ({exc}).") from exc
    try:
        tokens = _run_dinov2(rgb, tier, cache_dir)
    except SemanticError:
        raise
    except Exception as exc:
        raise SemanticError(
            "DEPENDENCY_MISSING",
            install_message(tier, [f"DINOv2 model load failed ({exc})"]),
        ) from exc
    raw = aggregate_patch_features(tokens, face_id, ndv, int(len(tris)))
    sem = _apply_projection(raw, kind, left, right)
    prior = _prototype_prior(sem, blob)
    return _pack_provider(
        {"sem_feats": sem, "prototype_prior": prior},
        int(len(tris)),
        tier,
    )
