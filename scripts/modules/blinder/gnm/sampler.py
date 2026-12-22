# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Sample identity and expression codes from a local Dense+ReLU ``.npz`` decoder.

The gender and ethnicity labels are the four-group categories stored in the
published identity decoder. They are model inputs, not a description of a person.

Body identity regions are read from ``identity_names``. The region rule follows
the Apache-2.0 Google GNM helper ``gnm/shape/gnm_utils.py``: names starting with
``skel_`` belong to ``skel``, and every other name belongs to the prefix before
its final underscore. Copyright 2026 Google LLC. Licensed under the Apache
License, Version 2.0.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np

GENDERS = {"female": 0, "male": 1}
ETHNICITIES = {
    "middle_eastern": 0,
    "asian": 1,
    "white": 2,
    "black": 3,
}
EXPRESSIONS = (
    "surprise",
    "disgust",
    "suck",
    "compress_face",
    "stretch_face",
    "happy",
    "squint",
    "platysma",
    "blow",
    "funneler",
    "smile_wide",
    "corners_down",
    "pucker",
    "wink_left",
    "wink_right",
    "mouth_left",
    "mouth_right",
    "lips_roll_in",
    "snarl",
    "tongue_center",
)


class Decoder:
    """One MLP whose weights live in a ``.npz`` archive."""

    def __init__(self, path: Path):
        with np.load(path, allow_pickle=False) as data:
            self.latent_dim = int(data["latent_dim"])
            self.condition_dim = int(data["condition_dim"])
            activations = data["activations"]
            layers: list[tuple[np.ndarray, np.ndarray, str]] = []
            expected = self.latent_dim + self.condition_dim
            for index, raw in enumerate(np.asarray(activations).reshape(-1)):
                activation = raw.decode("utf-8") if isinstance(raw, bytes) else str(raw)
                if activation not in ("relu", "linear"):
                    raise ValueError(f"{path.name} layer {index} activation {activation!r} is not supported")
                kernel = np.asarray(data[f"kernel_{index}"], dtype=np.float64)
                bias = np.asarray(data[f"bias_{index}"], dtype=np.float64)
                if kernel.shape != (expected, bias.shape[0]):
                    raise ValueError(f"{path.name} layer {index} kernel does not match the previous width")
                layers.append((kernel, bias, activation))
                expected = int(bias.shape[0])
        if self.latent_dim <= 0 or self.condition_dim <= 0 or not layers:
            raise ValueError(f"{path.name} decoder is empty")
        self.layers = layers

    def predict(self, latent: np.ndarray, condition: np.ndarray) -> np.ndarray:
        output = np.concatenate(
            [np.asarray(latent, dtype=np.float64), np.asarray(condition, dtype=np.float64)],
            axis=-1,
        )
        for kernel, bias, activation in self.layers:
            output = output @ kernel + bias
            if activation == "relu":
                output = np.maximum(output, 0.0)
        return output


def _one_hot(index: int, count: int) -> np.ndarray:
    vector = np.zeros((count,), dtype=np.float64)
    vector[index] = 1.0
    return vector


def _lookup(label: str, table: dict[str, int], kind: str) -> int:
    key = label.strip().lower().replace(" ", "_")
    if key not in table:
        raise ValueError(f"{kind} must be one of {sorted(table)}, got {label!r}")
    return table[key]


def sample_identity(path: Path, gender: str, ethnicity: str, seed: int) -> np.ndarray:
    """One identity vector. ``seed`` fixes the latent draw."""
    decoder = Decoder(path)
    if decoder.condition_dim != len(GENDERS) + len(ETHNICITIES):
        raise ValueError(
            f"{path.name} condition width {decoder.condition_dim} is not gender plus ethnicity"
        )
    condition = np.concatenate(
        [
            _one_hot(_lookup(gender, GENDERS, "gender"), len(GENDERS)),
            _one_hot(_lookup(ethnicity, ETHNICITIES, "ethnicity"), len(ETHNICITIES)),
        ]
    )
    latent = np.random.default_rng(seed).normal(size=(decoder.latent_dim,))
    return decoder.predict(latent, condition).reshape(-1)


def sample_expression(path: Path, name: str, seed: int) -> np.ndarray:
    """One expression vector for a named class."""
    decoder = Decoder(path)
    if decoder.condition_dim != len(EXPRESSIONS):
        raise ValueError(f"{path.name} condition width {decoder.condition_dim} is not {len(EXPRESSIONS)} expressions")
    table = {label: index for index, label in enumerate(EXPRESSIONS)}
    condition = _one_hot(_lookup(name, table, "expression_name"), len(EXPRESSIONS))
    latent = np.random.default_rng(seed).normal(size=(decoder.latent_dim,))
    return decoder.predict(latent, condition).reshape(-1)


RESIDUAL_REGIONS = ("body", "face", "teeth", "hand", "eyes")


def region_name_from_component_name(component_name: str) -> str:
    """Region of one identity component. ``skel_*`` maps to ``skel``."""
    if component_name.startswith("skel_"):
        return "skel"
    return "_".join(component_name.split("_")[:-1])


def region_to_component_indices(identity_names) -> dict[str, np.ndarray]:
    """Map each identity region to its component indices, from the names."""
    grouped: dict[str, list[int]] = {}
    for index, name in enumerate(identity_names):
        grouped.setdefault(region_name_from_component_name(str(name)), []).append(index)
    return {region: np.asarray(indices, dtype=np.int32) for region, indices in grouped.items()}


def sample_skeletal_proportions(z, mapping) -> np.ndarray:
    """Correlated per-bone scale deltas: ``z @ skeletal_pca_mapping``."""
    matrix = np.asarray(mapping, dtype=np.float64)
    if matrix.ndim != 2 or matrix.shape[0] != matrix.shape[1]:
        raise ValueError(f"skeletal_pca_mapping must be square, got {matrix.shape}")
    latent = np.asarray(z, dtype=np.float64).reshape(-1)
    if latent.shape != (matrix.shape[0],):
        raise ValueError(f"skeletal latent must have length {matrix.shape[0]}, got {latent.shape[0]}")
    if not np.all(np.isfinite(latent)) or not np.all(np.isfinite(matrix)):
        raise ValueError("skeletal latent and mapping must be finite")
    return latent @ matrix


def bone_scale_sigmas(mapping) -> np.ndarray:
    """Marginal 1σ per-bone scale, ``norm(skeletal_pca_mapping, axis=0)``."""
    matrix = np.asarray(mapping, dtype=np.float64)
    if matrix.ndim != 2 or matrix.shape[0] != matrix.shape[1]:
        raise ValueError(f"skeletal_pca_mapping must be square, got {matrix.shape}")
    return np.linalg.norm(matrix, axis=0)


def _skeletal_offset(identity_names, mapping, bone: str) -> tuple[int, int]:
    name = bone if str(bone).startswith("skel_") else f"skel_{bone}"
    names = [str(item) for item in identity_names]
    if name not in names:
        raise ValueError(f"unknown skeletal component {name!r}")
    index = names.index(name)
    skel = region_to_component_indices(names).get("skel")
    if skel is None:
        raise ValueError("identity names have no skel region")
    matches = np.flatnonzero(skel == index)
    if matches.size != 1:
        raise ValueError(f"{name} is not a skeletal component")
    offset = int(matches[0])
    matrix = np.asarray(mapping, dtype=np.float64)
    if matrix.shape != (skel.shape[0], skel.shape[0]):
        raise ValueError(
            f"skeletal_pca_mapping shape {matrix.shape} does not match {skel.shape[0]} skeletal components"
        )
    return index, offset


def edit_bone_scale(identity, identity_names, mapping, bone: str, value: float, *, units: str = "sigma") -> np.ndarray:
    """Set one ``skel_<joint>`` coefficient.

    ``units="sigma"`` writes ``value`` times that bone's marginal 1σ.
    ``units="delta"`` writes the raw axial length scale delta.
    """
    edited = np.asarray(identity, dtype=np.float64).reshape(-1).copy()
    if edited.shape != (len(tuple(identity_names)),):
        raise ValueError("identity must have one coefficient per identity name")
    index, offset = _skeletal_offset(identity_names, mapping, bone)
    if units == "sigma":
        edited[index] = float(value) * float(bone_scale_sigmas(mapping)[offset])
    elif units == "delta":
        edited[index] = float(value)
    else:
        raise ValueError("units must be sigma or delta")
    if not np.isfinite(edited[index]):
        raise ValueError("bone scale edit must be finite")
    return edited


def sample_body_identity(identity_names, mapping, seed: int, *, regions=RESIDUAL_REGIONS) -> np.ndarray:
    """One body identity: correlated ``skel_*`` scales plus independent residuals."""
    names = tuple(str(name) for name in identity_names)
    identity = np.zeros((len(names),), dtype=np.float64)
    indices = region_to_component_indices(names)
    rng = np.random.default_rng(seed)
    skel = indices.get("skel")
    if skel is not None and mapping is not None:
        identity[skel] = sample_skeletal_proportions(rng.standard_normal(skel.shape[0]), mapping)
    for region in regions:
        region_indices = indices.get(region)
        if region_indices is None:
            continue
        identity[region_indices] = rng.standard_normal(region_indices.shape[0])
    return identity
