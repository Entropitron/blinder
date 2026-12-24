#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Synthetic GNM retarget checks. No weight archive is required.

    python3 tests/blinder/gnm_retarget_test.py
    python3 tests/blinder/gnm_retarget_test.py /path/to/blinder
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import types
from pathlib import Path

try:
    import numpy as np
except ModuleNotFoundError:
    np = None

ROOT = Path(__file__).resolve().parents[2]
MARKER = "BLINDER_GNM_RETARGET_JSON:"


def load_modules():
    modules = ROOT / "scripts" / "modules"
    sys.path.insert(0, str(modules))
    if "blinder" not in sys.modules:
        package = types.ModuleType("blinder")
        package.__path__ = [str(modules / "blinder")]
        package.__package__ = "blinder"
        sys.modules["blinder"] = package
    from blinder.gnm import correspondence, deform_transfer, landmarks

    return correspondence, deform_transfer, landmarks


def synthetic_head():
    """A small Z-up face with a mouth slit and a back plate of anchors."""
    xs = np.linspace(-0.08, 0.08, 9)
    zs = np.array([0.08, 0.05, 0.03, 0.012, -0.012, -0.03, -0.05, -0.08])
    verts = []
    index = {}
    for zi, z in enumerate(zs):
        for xi, x in enumerate(xs):
            index[(xi, zi, 0)] = len(verts)
            # Nose row sits forward so the hinge-to-nose axis points out of the face.
            y = -0.05 if zi == 1 and xi == 4 else -0.02
            verts.append([x, y, z])
    # Back plate, far enough to pin.
    for zi, z in enumerate((-0.06, 0.0, 0.06)):
        for xi, x in enumerate((-0.06, 0.0, 0.06)):
            index[(xi, zi, 1)] = len(verts)
            verts.append([x, 0.08, z])
    faces = []
    for zi in range(len(zs) - 1):
        for xi in range(len(xs) - 1):
            # Leave the mouth open, but keep the corners connected.
            if zi == 3 and xi not in (0, len(xs) - 2):
                continue
            a = index[(xi, zi, 0)]
            b = index[(xi + 1, zi, 0)]
            c = index[(xi + 1, zi + 1, 0)]
            d = index[(xi, zi + 1, 0)]
            faces.append((a, b, c, d))
    for zi in range(2):
        for xi in range(2):
            a = index[(xi, zi, 1)]
            b = index[(xi + 1, zi, 1)]
            c = index[(xi + 1, zi + 1, 1)]
            d = index[(xi, zi + 1, 1)]
            faces.append((a, d, c, b))
    # Join the back plate to the face so neck anchors pin the head.
    faces.append((index[(0, 0, 0)], index[(0, 0, 1)], index[(1, 0, 1)], index[(4, 0, 0)]))
    faces.append((index[(8, 0, 0)], index[(4, 0, 0)], index[(1, 0, 1)], index[(2, 0, 1)]))
    faces.append((index[(0, 7, 0)], index[(4, 7, 0)], index[(1, 2, 1)], index[(0, 2, 1)]))
    faces.append((index[(8, 7, 0)], index[(2, 2, 1)], index[(1, 2, 1)], index[(4, 7, 0)]))
    vertices = np.asarray(verts, dtype=np.float64)
    upper = [index[(xi, 3, 0)] for xi in range(len(xs))]
    lower = [index[(xi, 4, 0)] for xi in range(len(xs))]
    chin = [index[(xi, 7, 0)] for xi in range(len(xs))]
    landmarks = {
        "mouth_corner_right": index[(1, 3, 0)],
        "mouth_corner_left": index[(7, 3, 0)],
        "upper_lip_right": index[(3, 3, 0)],
        "upper_lip_mid": index[(4, 3, 0)],
        "upper_lip_left": index[(5, 3, 0)],
        "lower_lip_right": index[(3, 4, 0)],
        "lower_lip_mid": index[(4, 4, 0)],
        "lower_lip_left": index[(5, 4, 0)],
        "chin": index[(4, 7, 0)],
        "nose_tip": index[(4, 1, 0)],
        "right_eye_outer": index[(1, 0, 0)],
        "left_eye_outer": index[(7, 0, 0)],
        "jaw_hinge_right": index[(0, 2, 0)],
        "jaw_hinge_left": index[(8, 2, 0)],
    }
    posed = vertices.copy()
    for vid in lower + chin:
        posed[vid, 2] -= 0.04
    return {
        "vertices": vertices,
        "faces": faces,
        "landmarks": landmarks,
        "upper": upper,
        "lower": lower,
        "posed": posed,
        "masks": {"upper_lip": upper, "lower_lip": lower},
    }


def synthetic_mouth():
    """Open mouth with inner-lip, teeth, and tongue vertices behind the lips."""
    head = synthetic_head()
    verts = [row.tolist() for row in head["vertices"]]
    faces = [tuple(face) for face in head["faces"]]
    landmarks = dict(head["landmarks"])
    upper_inner = []
    lower_inner = []
    teeth = []
    tongue = []
    # Face sits at y=-0.02; cavity vertices sit inward at y=0.00.
    xs = (-0.04, 0.0, 0.04)
    for x in xs:
        upper_inner.append(len(verts))
        verts.append([x, 0.00, 0.008])
        teeth.append(len(verts))
        verts.append([x, 0.00, 0.006])
        lower_inner.append(len(verts))
        verts.append([x, 0.00, -0.008])
        teeth.append(len(verts))
        verts.append([x, 0.00, -0.006])
        tongue.append(len(verts))
        verts.append([x, 0.00, -0.004])
    # Tie each oral vertex to the matching lip so a transfer can carry it.
    for i, x in enumerate(xs):
        ui = upper_inner[i]
        li = lower_inner[i]
        # Nearest outer-lip vertices on the 9-wide grid: x=-0.04,0,0.04 -> xi 2,4,6.
        xi = (2, 4, 6)[i]
        # Recover lip ids from the original synthetic layout: 9 verts per of 8 rows.
        upper_lip = 3 * 9 + xi
        lower_lip = 4 * 9 + xi
        faces.append((upper_lip, ui, teeth[2 * i], upper_lip))
        faces.append((lower_lip, li, teeth[2 * i + 1], lower_lip))
        faces.append((ui, teeth[2 * i], tongue[i], li))
    vertices = np.asarray(verts, dtype=np.float64)
    posed = vertices.copy()
    posed[head["lower"], 2] -= 0.04
    posed[head["landmarks"]["chin"], 2] -= 0.04
    # A bad transfer pulls upper teeth and the upper inner lip through the seam.
    crossing = posed.copy()
    crossing[upper_inner, 2] = -0.02
    crossing[teeth[0::2], 2] = -0.018
    crossing[tongue, 2] = 0.02
    groups = {
        "upper_lip": np.asarray(head["upper"], dtype=np.int64),
        "lower_lip": np.asarray(head["lower"], dtype=np.int64),
        "upper_inner_lip": np.asarray(upper_inner, dtype=np.int64),
        "lower_inner_lip": np.asarray(lower_inner, dtype=np.int64),
        "inner_lip": np.asarray(upper_inner + lower_inner, dtype=np.int64),
        "teeth": np.asarray(teeth, dtype=np.int64),
        "tongue": np.asarray(tongue, dtype=np.int64),
    }
    return {
        "vertices": vertices,
        "faces": faces,
        "landmarks": landmarks,
        "upper": head["upper"],
        "lower": head["lower"],
        "posed": posed,
        "crossing": crossing,
        "masks": {"upper_lip": head["upper"], "lower_lip": head["lower"]},
        "groups": groups,
        "upper_inner": upper_inner,
        "lower_inner": lower_inner,
        "teeth": teeth,
        "tongue": tongue,
        "upper_teeth": teeth[0::2],
        "lower_teeth": teeth[1::2],
    }


def test_seam_match(correspondence, landmarks):
    head = synthetic_head()
    triangles = correspondence.triangulate(head["faces"])
    labels = landmarks.seam_labels(
        head["vertices"].shape[0],
        head["masks"],
        vertices=head["vertices"],
        landmarks=landmarks.landmark_positions(head["vertices"], head["landmarks"]),
    )
    classes = landmarks.triangle_classes(triangles, labels)
    # Shift the lower lip down so a seam-blind match could still prefer the other lip
    # only when centroids cross. Keep rest centroids close, then open the target mouth.
    target = head["vertices"].copy()
    target[head["lower"], 2] -= 0.03
    mapping = correspondence.match_triangles(
        target,
        triangles,
        head["vertices"],
        triangles,
        classes,
        classes,
    )
    crossed = 0
    for target_index, source_index in enumerate(mapping):
        if classes[target_index] == landmarks.SEAM_UPPER_LIP and classes[source_index] == landmarks.SEAM_LOWER_LIP:
            crossed += 1
        if classes[target_index] == landmarks.SEAM_LOWER_LIP and classes[source_index] == landmarks.SEAM_UPPER_LIP:
            crossed += 1
    assert crossed == 0, f"seam match crossed the mouth {crossed} times"
    assert np.any(classes == landmarks.SEAM_UPPER_LIP)
    assert np.any(classes == landmarks.SEAM_LOWER_LIP)


def test_self_transfer(correspondence, deform_transfer, landmarks):
    head = synthetic_head()
    scale = np.array([1.25, 1.1, 0.9])
    target = head["vertices"] * scale
    triangles = correspondence.triangulate(head["faces"])
    marks_s = landmarks.landmark_positions(head["vertices"], head["landmarks"])
    marks_t = landmarks.landmark_positions(target, head["landmarks"])
    labels = landmarks.seam_labels(head["vertices"].shape[0], head["masks"], vertices=head["vertices"], landmarks=marks_s)
    warped, aligned = correspondence.align_source(
        head["vertices"],
        marks_s,
        target,
        marks_t,
        source_labels=labels,
        target_labels=labels,
        source_triangles=triangles,
        iterations=4,
    )
    offset = warped - correspondence.apply_tps(aligned["warp"], head["vertices"])
    state = {
        "warp": aligned["warp"],
        "source_neutral": correspondence.apply_tps(aligned["warp"], head["vertices"]),
        "icp_offset": offset,
    }
    posed = correspondence.apply_warp(state, head["posed"])
    gradients = deform_transfer.deformation_gradients(warped, posed, triangles)
    classes = landmarks.triangle_classes(triangles, labels)
    mapping = correspondence.match_triangles(target, triangles, warped, triangles, classes, classes)
    anchors = deform_transfer._anchors(target, marks_t, triangles)
    system = deform_transfer.build_system(target, triangles, anchors)
    solved = deform_transfer.solve_pose(system, target, triangles, gradients[mapping])
    expected = head["posed"] * scale
    movable = np.ones(target.shape[0], dtype=bool)
    movable[anchors] = False
    error = np.linalg.norm(solved[movable] - expected[movable], axis=1)
    assert float(error.mean()) < 0.012, f"self-retarget mean error {error.mean()}"
    assert np.all(np.isfinite(solved))
    # Mouth stays ordered: upper lip remains above the lowered lower lip.
    assert float(solved[head["upper"], 2].mean()) > float(solved[head["lower"], 2].mean()) + 0.01


def test_oral_hygiene(correspondence, deform_transfer, landmarks):
    mouth = synthetic_mouth()
    marks = landmarks.landmark_positions(mouth["vertices"], mouth["landmarks"])
    triangles = correspondence.triangulate(mouth["faces"])
    labels = landmarks.seam_labels(
        mouth["vertices"].shape[0],
        mouth["masks"],
        vertices=mouth["vertices"],
        landmarks=marks,
    )
    warped, aligned = correspondence.align_source(
        mouth["vertices"],
        marks,
        mouth["vertices"],
        marks,
        source_labels=labels,
        target_labels=labels,
        source_triangles=triangles,
        iterations=2,
    )
    offset = warped - correspondence.apply_tps(aligned["warp"], mouth["vertices"])
    state = {
        "warp": aligned["warp"],
        "source_neutral": correspondence.apply_tps(aligned["warp"], mouth["vertices"]),
        "icp_offset": offset,
    }
    posed = correspondence.apply_warp(state, mouth["crossing"])
    gradients = deform_transfer.deformation_gradients(warped, posed, triangles)
    classes = landmarks.triangle_classes(triangles, labels)
    mapping = correspondence.match_triangles(
        mouth["vertices"], triangles, warped, triangles, classes, classes
    )
    anchors = deform_transfer._anchors(mouth["vertices"], marks, triangles)
    system = deform_transfer.build_system(mouth["vertices"], triangles, anchors)
    solved = deform_transfer.solve_pose(system, mouth["vertices"], triangles, gradients[mapping])
    origin, normal = deform_transfer.jaw_seam(marks)
    oral = deform_transfer.oral_vertex_indices(
        mouth["vertices"].shape[0], mouth["groups"], mouth["vertices"], marks
    )
    assert oral.size >= 9
    rest_side = (mouth["vertices"] - origin) @ normal
    solved_side = (solved - origin) @ normal
    crossed_before = 0
    for index in oral.tolist():
        if rest_side[index] > 0.0 and solved_side[index] < 0.0:
            crossed_before += 1
        if rest_side[index] < 0.0 and solved_side[index] > 0.0:
            crossed_before += 1
    # Force a crossing if the solver happened to keep every oral vertex on side.
    if crossed_before == 0:
        solved = mouth["crossing"].copy()
        solved_side = (solved - origin) @ normal
        crossed_before = int(
            np.count_nonzero((rest_side[oral] > 0.0) & (solved_side[oral] < 0.0))
            + np.count_nonzero((rest_side[oral] < 0.0) & (solved_side[oral] > 0.0))
        )
    assert crossed_before > 0, "the authored transfer must cross the jaw seam"
    pinned_before = solved[anchors].copy()
    corrected, count = deform_transfer.oral_hygiene(
        mouth["vertices"],
        {"jaw_drop": solved},
        marks,
        groups=mouth["groups"],
        anchors=anchors,
    )
    cleaned = corrected["jaw_drop"]
    assert count > 0, "hygiene must correct the oral vertices that crossed"
    cleaned_side = (cleaned - origin) @ normal
    for index in mouth["upper_inner"] + mouth["upper_teeth"]:
        assert cleaned_side[index] > 0.0, f"upper oral vertex {index} crossed the seam"
    for index in mouth["lower_inner"] + mouth["lower_teeth"] + mouth["tongue"]:
        assert cleaned_side[index] < 0.0, f"lower oral vertex {index} crossed the seam"
    assert np.allclose(cleaned[anchors], pinned_before)
    # Geometric fallback still finds cavity vertices when oral groups are absent.
    fallback = deform_transfer.oral_vertex_indices(
        mouth["vertices"].shape[0], {}, mouth["vertices"], marks
    )
    cavity = set(mouth["upper_inner"] + mouth["lower_inner"] + mouth["teeth"] + mouth["tongue"])
    assert cavity.issubset(set(fallback.tolist())), "lip-opening fallback missed oral vertices"


def _run_under_blinder(binary: str) -> None:
    tmp = tempfile.mkdtemp(prefix="blinder_gnm_retarget_host_")
    script_path = os.path.join(tmp, "script.py")
    test_path = str(Path(__file__).resolve())
    try:
        with open(script_path, "w", encoding="utf-8") as handle:
            handle.write(textwrap.dedent(f"""
                import runpy
                import sys
                sys.argv = [{test_path!r}, {binary!r}]
                runpy.run_path(sys.argv[0], run_name="__main__")
            """).lstrip("\n"))
        proc = subprocess.run([binary, "--python", script_path], capture_output=True, text=True, timeout=180)
        if proc.returncode != 0:
            raise AssertionError(
                f"Blender re-entry failed ({proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
            )
        if "gnm_retarget_test:" not in proc.stdout:
            raise AssertionError(f"Blender re-entry did not finish.\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_operation(binary: str) -> None:
    head = synthetic_head()
    scale = [1.2, 1.05, 0.9]
    payload = {
        "vertices": head["vertices"].tolist(),
        "faces": [list(face) for face in head["faces"]],
        "landmarks": head["landmarks"],
        "posed": head["posed"].tolist(),
        "masks": head["masks"],
        "scale": scale,
        "upper": head["upper"],
        "lower": head["lower"],
    }
    script = textwrap.dedent(
        f"""
        import json
        import blinder
        from blinder.gnm.deform_transfer import retarget

        data = json.loads({json.dumps(json.dumps(payload))})

        def make(name, verts, faces, posed):
            mesh = blinder.data.meshes.new(name + "Mesh")
            mesh.from_pydata(verts, [], faces)
            mesh.update()
            obj = blinder.data.objects.new(name, mesh)
            blinder.context.scene.collection.objects.link(obj)
            basis = obj.shape_key_add(name="Basis", from_mix=False)
            key = obj.shape_key_add(name="jaw_drop", from_mix=False)
            for index, co in enumerate(posed):
                key.data[index].co = co
            return obj

        source = make("RetargetSource", data["vertices"], data["faces"], data["posed"])
        target_verts = [[co[0] * data["scale"][0], co[1] * data["scale"][1], co[2] * data["scale"][2]] for co in data["vertices"]]
        target = make("RetargetTarget", target_verts, data["faces"], target_verts)
        report = retarget(
            target_object="RetargetTarget",
            landmarks=data["landmarks"],
            source_object="RetargetSource",
            source_landmarks=data["landmarks"],
            shapes=["jaw_drop"],
            seam_masks=data["masks"],
            jaw_bone=False,
            jaw_max_angle_deg=35.0,
        )
        keys = target.data.shape_keys.key_blocks
        basis = [list(item.co) for item in keys["Basis"].data]
        posed = [list(item.co) for item in keys["jaw_drop"].data]
        upper_z = sum(posed[i][2] for i in data["upper"]) / len(data["upper"])
        lower_z = sum(posed[i][2] for i in data["lower"]) / len(data["lower"])
        stored = target.get("blinder_gnm_retarget")
        print({MARKER!r} + json.dumps({{
            "report": report,
            "has_basis": "Basis" in keys,
            "has_jaw": "jaw_drop" in keys,
            "upper_z": upper_z,
            "lower_z": lower_z,
            "stored": stored,
            "finite": all(all(abs(c) < 10 for c in co) for co in posed),
        }}))
        """
    )
    with tempfile.TemporaryDirectory(prefix="blinder_gnm_retarget_") as tmp:
        script_path = Path(tmp) / "scene.py"
        script_path.write_text(script, encoding="utf-8")
        proc = subprocess.run(
            [binary, "--background", "--python", str(script_path)],
            capture_output=True,
            text=True,
            timeout=180,
        )
    if proc.returncode != 0 or MARKER not in proc.stdout:
        raise AssertionError(f"operation failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")
    line = next(item for item in proc.stdout.splitlines() if item.startswith(MARKER))
    result = json.loads(line[len(MARKER) :])
    assert result["report"]["ok"] is True
    assert result["has_basis"] and result["has_jaw"]
    assert result["finite"]
    assert result["upper_z"] > result["lower_z"] + 0.01
    assert "jaw_drop" in json.loads(result["stored"])["shapes"]


def main() -> int:
    binary = sys.argv[1] if len(sys.argv) > 1 else ""
    if np is None:
        if not binary:
            print("gnm_retarget_test needs NumPy, or a Blinder binary whose Python has it", file=sys.stderr)
            return 1
        _run_under_blinder(binary)
        return 0
    correspondence, deform_transfer, landmarks = load_modules()
    test_seam_match(correspondence, landmarks)
    test_self_transfer(correspondence, deform_transfer, landmarks)
    test_oral_hygiene(correspondence, deform_transfer, landmarks)
    test_auto_landmark_geometry()
    if binary:
        # The installed package is what the binary imports. Scene coverage runs there.
        try:
            import blinder
            inside = hasattr(blinder, "data")
        except ModuleNotFoundError:
            inside = False
        if inside:
            test_operation_in_process()
            test_dog_jaw_and_export()
            test_auto_landmarks_and_creature()
        else:
            test_operation(binary)
            test_dog_jaw_under_blinder(binary)
    print("gnm_retarget_test: seam, self-retarget, oral hygiene, and operation checks passed")
    return 0


def test_operation_in_process() -> None:
    import blinder
    from blinder.gnm.deform_transfer import retarget

    head = synthetic_head()
    scale = np.array([1.2, 1.05, 0.9])

    def make(name, verts, posed):
        mesh = blinder.data.meshes.new(name + "Mesh")
        mesh.from_pydata(verts.tolist(), [], [list(face) for face in head["faces"]])
        mesh.update()
        obj = blinder.data.objects.new(name, mesh)
        blinder.context.scene.collection.objects.link(obj)
        obj.shape_key_add(name="Basis", from_mix=False)
        key = obj.shape_key_add(name="jaw_drop", from_mix=False)
        for index, co in enumerate(posed):
            key.data[index].co = co
        return obj

    make("RetargetSource", head["vertices"], head["posed"])
    target = make("RetargetTarget", head["vertices"] * scale, head["vertices"] * scale)
    report = retarget(
        target_object="RetargetTarget",
        landmarks=head["landmarks"],
        source_object="RetargetSource",
        source_landmarks=head["landmarks"],
        shapes=["jaw_drop"],
        seam_masks=head["masks"],
    )
    assert report["ok"] is True
    keys = target.data.shape_keys.key_blocks
    posed = np.array([item.co[:] for item in keys["jaw_drop"].data], dtype=np.float64)
    assert np.all(np.isfinite(posed))
    assert float(posed[head["upper"], 2].mean()) > float(posed[head["lower"], 2].mean()) + 0.01
    stored = json.loads(target["blinder_gnm_retarget"])
    assert stored["shapes"] == ["jaw_drop"]


def dog_head():
    """Long-snout head with an open mouth. Snout points toward -Y."""
    verts = []
    index = {}
    ys = np.linspace(0.02, -0.28, 8)
    xs = np.array([-0.03, 0.0, 0.03])
    # Upper muzzle and lower jaw, separated by a mouth gap.
    for side, z in (("upper", 0.012), ("lower", -0.012)):
        for yi, y in enumerate(ys):
            for xi, x in enumerate(xs):
                index[(side, yi, xi)] = len(verts)
                verts.append([x, y, z - 0.01 * yi])
    # Hinge and back of head, kept off the muzzle.
    for name, point in (
        ("hinge_l", [0.04, 0.04, -0.01]),
        ("hinge_r", [-0.04, 0.04, -0.01]),
        ("back", [0.0, 0.08, 0.02]),
        ("eye_l", [0.035, -0.01, 0.055]),
        ("eye_r", [-0.035, -0.01, 0.055]),
        ("ear_l", [0.07, 0.03, 0.10]),
        ("ear_r", [-0.07, 0.03, 0.10]),
        ("tongue", [0.0, -0.08, 0.0]),
    ):
        index[name] = len(verts)
        verts.append(point)
    faces = []
    for side in ("upper", "lower"):
        for yi in range(len(ys) - 1):
            for xi in range(len(xs) - 1):
                a = index[(side, yi, xi)]
                b = index[(side, yi, xi + 1)]
                c = index[(side, yi + 1, xi + 1)]
                d = index[(side, yi + 1, xi)]
                faces.append((a, b, c, d))
    # Mouth corners stay connected; the rest of the slit stays open.
    faces.append((index[("upper", 0, 0)], index[("lower", 0, 0)], index[("lower", 0, 1)], index[("upper", 0, 1)]))
    faces.append((index[("upper", 0, 1)], index[("lower", 0, 1)], index[("lower", 0, 2)], index[("upper", 0, 2)]))
    vertices = np.asarray(verts, dtype=np.float64)
    upper = [index[("upper", yi, xi)] for yi in range(len(ys)) for xi in range(len(xs))]
    lower = [index[("lower", yi, xi)] for yi in range(len(ys)) for xi in range(len(xs))]
    hinge = 0.5 * (vertices[index["hinge_l"]] + vertices[index["hinge_r"]])
    tip_id = index[("lower", len(ys) - 1, 1)]
    posed = vertices.copy()
    axis = np.array([1.0, 0.0, 0.0])
    angle = np.deg2rad(22.0)
    for vid in lower:
        rel = posed[vid] - hinge
        posed[vid] = hinge + _rotate(rel, axis, angle)
    landmarks = {
        "jaw_hinge_left": index["hinge_l"],
        "jaw_hinge_right": index["hinge_r"],
        "chin": tip_id,
        "jaw_tip": tip_id,
        "nose_tip": index[("upper", len(ys) - 1, 1)],
        "upper_lip_mid": index[("upper", 4, 1)],
        "lower_lip_mid": index[("lower", 4, 1)],
        "upper_lip_left": index[("upper", 4, 2)],
        "upper_lip_right": index[("upper", 4, 0)],
        "lower_lip_left": index[("lower", 4, 2)],
        "lower_lip_right": index[("lower", 4, 0)],
        "mouth_corner_left": index[("upper", 0, 2)],
        "mouth_corner_right": index[("upper", 0, 0)],
    }
    return {
        "vertices": vertices,
        "faces": faces,
        "landmarks": landmarks,
        "posed": posed,
        "upper": upper,
        "lower": lower,
        "tip": tip_id,
        "hinge": hinge,
        "masks": {"upper_lip": upper, "lower_lip": lower},
    }


def _rotate(rel, axis, angle):
    axis = axis / np.linalg.norm(axis)
    return rel * np.cos(angle) + np.cross(axis, rel) * np.sin(angle) + axis * np.dot(rel, axis) * (1.0 - np.cos(angle))


def test_dog_jaw_under_blinder(binary: str) -> None:
    with tempfile.TemporaryDirectory(prefix="blinder_gnm_dog_") as tmp:
        script = Path(tmp) / "dog.py"
        script.write_text(
            "import runpy, sys\n"
            f"sys.argv = [{str(Path(__file__).resolve())!r}, {binary!r}]\n"
            "runpy.run_path(sys.argv[0], run_name='__main__')\n",
            encoding="utf-8",
        )
        proc = subprocess.run([binary, "--background", "--python", str(script)], capture_output=True, text=True, timeout=180)
    if proc.returncode != 0 or "gnm_retarget_test:" not in proc.stdout:
        raise AssertionError(f"dog jaw re-entry failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")


def test_auto_landmark_geometry() -> None:
    from blinder.gnm import autolandmark

    dog = dog_head()
    detected = autolandmark.detect(dog["vertices"], dog["faces"])
    marks = detected["landmarks"]
    assert marks["nose_tip"][1] < -0.2
    assert marks["ear_l"][0] > 0.04
    assert marks["ear_r"][0] < -0.04
    assert marks["left_eye_outer"][2] > 0.03
    upper = set(detected["seam_masks"]["upper_lip"])
    lower = set(detected["seam_masks"]["lower_lip"])
    assert upper and lower
    assert upper.isdisjoint(lower)
    assert set(dog["upper"]).issubset(upper | set(dog["lower"]) | set(range(len(dog["vertices"]))))
    # The open mouth must not put the lower muzzle into the upper-lip mask.
    assert set(dog["lower"]).isdisjoint(upper)


def test_auto_landmarks_and_creature() -> None:
    import blinder
    from blinder.gnm.builder import update_head
    from blinder.gnm.deform_transfer import retarget

    dog = dog_head()

    def make(name, posed):
        mesh = blinder.data.meshes.new(name + "Mesh")
        mesh.from_pydata(dog["vertices"].tolist(), [], [list(face) for face in dog["faces"]])
        mesh.update()
        obj = blinder.data.objects.new(name, mesh)
        blinder.context.scene.collection.objects.link(obj)
        obj.shape_key_add(name="Basis", from_mix=False)
        key = obj.shape_key_add(name="jaw_drop", from_mix=False)
        look = obj.shape_key_add(name="eyes_look_left_l", from_mix=False)
        tongue = obj.shape_key_add(name="tongue_out", from_mix=False)
        for i, co in enumerate(posed):
            key.data[i].co = co
            look.data[i].co = co
            tongue.data[i].co = co
        return obj

    make("CreatureSource", dog["posed"])
    target = make("CreatureTarget", dog["vertices"])
    report = retarget(
        target_object="CreatureTarget",
        landmarks="auto",
        source_object="CreatureSource",
        source_landmarks="auto",
        shapes=["jaw_drop", "eyes_look_left_l", "tongue_out"],
        jaw_bone=True,
        creature_bones=True,
    )
    assert report["ok"] is True
    assert report["landmarks_auto"] is True
    state = json.loads(target["blinder_gnm_retarget"])
    arm = blinder.data.objects[state["creature"]["armature"]]
    for bone in ("jaw", "eye_l", "eye_r", "ear_l", "ear_r", "tongue"):
        assert bone in arm.data.bones, bone
    assert arm.data.bones["eye_l"].head_local.x > 0.0
    assert arm.data.bones["ear_l"].head_local.z > arm.data.bones["eye_l"].head_local.z
    updated = update_head(
        name="CreatureTarget",
        expression={"jaw_drop": 0.4, "eyes_look_left_l": 1.0, "tongue_out": 1.0},
    )
    assert updated["creature_posed"] is True
    assert abs(arm.pose.bones["eye_l"].rotation_euler.z) > 0.1
    assert arm.pose.bones["tongue"].location.y < -0.01
    blinder.context.view_layer.update()
    import tempfile as tf

    with tf.TemporaryDirectory(prefix="blinder_gnm_creature_") as tmp:
        glb = str(Path(tmp) / "creature.glb")
        usd = str(Path(tmp) / "creature.usda")
        blinder.ops.export_scene.gltf(filepath=glb, export_format="GLB", export_morph=True, export_skins=True)
        blinder.ops.wm.usd_export(filepath=usd, export_shapekeys=True, export_armatures=True)
        glb_bytes = Path(glb).read_bytes()
        usd_text = Path(usd).read_text(encoding="utf-8", errors="replace")
    for token in (b"eye_l", b"ear_l", b"tongue", b"jaw"):
        assert token in glb_bytes
    for token in ("eye_l", "ear_l", "tongue", "jaw"):
        assert token in usd_text


def test_dog_jaw_and_export() -> None:
    import tempfile as tf

    import blinder
    from blinder.gnm.builder import update_head
    from blinder.gnm.deform_transfer import retarget

    dog = dog_head()

    def make(name, verts, posed):
        mesh = blinder.data.meshes.new(name + "Mesh")
        mesh.from_pydata(np.asarray(verts).tolist(), [], [list(face) for face in dog["faces"]])
        mesh.update()
        obj = blinder.data.objects.new(name, mesh)
        blinder.context.scene.collection.objects.link(obj)
        obj.shape_key_add(name="Basis", from_mix=False)
        key = obj.shape_key_add(name="jaw_drop", from_mix=False)
        for i, co in enumerate(posed):
            key.data[i].co = co
        return obj

    make("DogSource", dog["vertices"], dog["posed"])
    target = make("DogTarget", dog["vertices"], dog["vertices"])
    report = retarget(
        target_object="DogTarget",
        landmarks=dog["landmarks"],
        source_object="DogSource",
        source_landmarks=dog["landmarks"],
        shapes=["jaw_drop"],
        seam_masks=dog["masks"],
        jaw_bone=True,
        jaw_max_angle_deg=35.0,
    )
    assert report["ok"] is True
    jaw_group = target.vertex_groups["jaw"]
    for vid in dog["upper"]:
        try:
            weight = jaw_group.weight(vid)
        except RuntimeError:
            weight = 0.0
        assert weight == 0.0, f"upper muzzle vertex {vid} is skinned to jaw"
    keys = target.data.shape_keys.key_blocks
    for key in keys:
        coords = np.array([item.co[:] for item in key.data], dtype=np.float64)
        assert np.all(np.isfinite(coords))
        assert float(np.max(np.abs(coords))) < 2.0
    rest_tip = np.array(keys["Basis"].data[dog["tip"]].co[:], dtype=np.float64)
    rest_len = float(np.linalg.norm(rest_tip - dog["hinge"]))
    updated = update_head(name="DogTarget", expression={"jaw_drop": 0.5})
    assert updated["ok"] is True
    assert abs(keys["jaw_drop"].value - 0.5) < 1e-6
    blinder.context.view_layer.update()
    deps = blinder.context.evaluated_depsgraph_get()
    evaluated = target.evaluated_get(deps)
    shaped = evaluated.to_mesh()
    posed_tip = np.array(shaped.vertices[dog["tip"]].co[:], dtype=np.float64)
    evaluated.to_mesh_clear()
    posed_len = float(np.linalg.norm(posed_tip - dog["hinge"]))
    assert abs(posed_len - rest_len) < 0.02 * rest_len + 0.004, f"snout length {posed_len} vs rest {rest_len}"
    assert float(np.linalg.norm(posed_tip - rest_tip)) > 0.005
    arm_name = json.loads(target["blinder_gnm_retarget"])["jaw"]["armature"]
    arm = blinder.data.objects[arm_name]
    with tf.TemporaryDirectory(prefix="blinder_gnm_export_") as tmp:
        glb = str(Path(tmp) / "dog.glb")
        usd = str(Path(tmp) / "dog.usda")
        blinder.ops.export_scene.gltf(filepath=glb, export_format="GLB", use_selection=False, export_morph=True, export_skins=True)
        blinder.ops.wm.usd_export(filepath=usd, export_shapekeys=True, export_armatures=True)
        glb_bytes = Path(glb).read_bytes()
        usd_text = Path(usd).read_text(encoding="utf-8", errors="replace")
    assert b"jaw_drop" in glb_bytes
    assert b"jaw" in glb_bytes
    assert "jaw_drop" in usd_text
    assert "jaw" in usd_text
    _ = arm


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"gnm_retarget_test FAILED: {exc}", file=sys.stderr)
        raise
