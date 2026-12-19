# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Sample identity and expression codes from a local Dense+ReLU ``.npz`` decoder.

The gender and ethnicity labels are the four-group categories stored in the
published identity decoder. They are model inputs, not a description of a person.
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
