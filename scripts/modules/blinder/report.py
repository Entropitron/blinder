# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Self-contained HTML visual QA and lookdev reports.

``generate_qa_report`` renders beauty, diagnostic, and turntable images into a
temporary directory, embeds them as ``data:`` URIs, and always deletes that
directory before returning. Object names and Scene IR text are HTML-escaped.
"""

from __future__ import annotations

import base64
import hashlib
import html
import json
import os
import shutil
import tempfile
from typing import Any

import blinder

_BEAUTY_VIEWS = ("front", "right", "back", "iso")
_DIAGNOSTIC_MODES = ("clay", "face_orientation", "uv_checker", "object_id")
_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_WORKDIR_PREFIX = "blinder_qa_report_"

_CSS = """
:root { color-scheme: dark; }
* { box-sizing: border-box; }
body {
  margin: 0;
  background: #0c0f14;
  color: #e8edf5;
  font: 15px/1.45 "Segoe UI", system-ui, sans-serif;
}
.wrap { max-width: 1120px; margin: 0 auto; padding: 28px 18px 56px; }
header.top {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px 20px;
  margin-bottom: 8px;
}
h1 { font-size: 28px; line-height: 1.2; margin: 0; letter-spacing: -0.02em; }
h2 { font-size: 18px; margin: 0 0 12px; }
.sub { color: #93a4bb; margin: 6px 0 0; }
.badge {
  display: inline-block;
  padding: 6px 14px;
  border-radius: 999px;
  font-weight: 700;
  letter-spacing: 0.06em;
  font-size: 13px;
}
.badge.pass { background: #123624; color: #8ef0b5; }
.badge.fail { background: #3a1418; color: #ffb4b8; }
.badge.mini { letter-spacing: 0.04em; padding: 2px 8px; font-size: 11px; }
section {
  background: #151b24;
  border: 1px solid #2a3344;
  border-radius: 14px;
  padding: 16px 18px 18px;
  margin: 14px 0;
}
.stats {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
  gap: 10px;
}
.stat { background: #0e141d; border-radius: 10px; padding: 10px 12px; }
.stat .k { color: #8ea0b8; font-size: 12px; }
.stat .v { font-size: 16px; margin-top: 4px; word-break: break-word; }
.grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
  gap: 12px;
}
figure { margin: 0; }
img {
  width: 100%;
  height: auto;
  display: block;
  background: #05070a;
  border-radius: 10px;
  border: 1px solid #2a3344;
}
figcaption { color: #9aabbf; font-size: 12px; margin-top: 6px; }
.hero img { max-height: 520px; object-fit: contain; background: #05070a; }
table { width: 100%; border-collapse: collapse; }
th, td {
  text-align: left;
  padding: 8px 10px;
  border-bottom: 1px solid #2a3342;
  vertical-align: top;
}
th { color: #9fb0c7; font-weight: 600; font-size: 12px; }
tr.error td { background: rgba(255, 90, 90, 0.06); }
tr.warning td { background: rgba(255, 190, 80, 0.05); }
.scroll { overflow-x: auto; }
.legend { list-style: none; padding: 0; margin: 10px 0 0; display: flex; flex-wrap: wrap; gap: 8px 14px; }
.legend li { display: flex; align-items: center; gap: 8px; }
.swatch {
  width: 14px;
  height: 14px;
  border-radius: 4px;
  border: 1px solid #d5deea;
  display: inline-block;
}
details { margin-top: 4px; }
summary { cursor: pointer; font-weight: 600; }
pre.json {
  white-space: pre-wrap;
  word-break: break-word;
  background: #0b1016;
  padding: 12px;
  border-radius: 8px;
  overflow: auto;
  max-height: 520px;
  color: #d5deea;
}
.muted { color: #93a4bb; }
footer { color: #7f90a6; font-size: 12px; margin-top: 18px; }
@media (max-width: 720px) {
  h1 { font-size: 22px; }
  .wrap { padding: 18px 12px 40px; }
}
"""


def _esc(value: Any) -> str:
    text = str(value)
    cleaned = "".join(ch if ch in "\n\r\t" or ord(ch) >= 32 else "\ufffd" for ch in text)
    return html.escape(cleaned, quote=True)


def _as_bool(value: Any, label: str) -> bool:
    if not isinstance(value, bool):
        raise TypeError(f"{label} must be a boolean")
    return value


def _as_int(value: Any, label: str, *, minimum: int, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum or value > maximum:
        raise ValueError(f"{label} must be an integer in [{minimum}, {maximum}]")
    return value


def _as_resolution(value: Any) -> tuple[int, int]:
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        raise ValueError("'resolution' must be (width, height)")
    width = _as_int(value[0], "resolution width", minimum=4, maximum=4096)
    height = _as_int(value[1], "resolution height", minimum=4, maximum=4096)
    return width, height


def _as_ground_z(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError("'ground_z' must be a finite number")
    number = float(value)
    if number != number or number in (float("inf"), float("-inf")):
        raise ValueError("'ground_z' must be a finite number")
    return number


def _png_data_uri(path: str) -> str:
    with open(path, "rb") as handle:
        raw = handle.read()
    if not raw.startswith(_PNG_SIGNATURE):
        raise RuntimeError(f"Expected a PNG image at {path}")
    encoded = base64.b64encode(raw).decode("ascii")
    return "data:image/png;base64," + encoded


def _figure(path: str, caption: str, *, hero: bool = False) -> tuple[str, int]:
    uri = _png_data_uri(path)
    css = "hero" if hero else ""
    markup = (
        f'<figure class="{css}">'
        f'<img alt="{_esc(caption)}" src="{uri}">'
        f"<figcaption>{_esc(caption)}</figcaption>"
        f"</figure>"
    )
    return markup, 1


def _fmt_dims(dims: Any) -> str:
    if not isinstance(dims, (list, tuple)) or len(dims) != 3:
        return "n/a"
    try:
        x, y, z = (float(v) for v in dims)
    except (TypeError, ValueError):
        return "n/a"
    return f"{x:.4g} × {y:.4g} × {z:.4g} m"


def _stat(label: str, value: Any) -> str:
    return f'<div class="stat"><div class="k">{_esc(label)}</div><div class="v">{_esc(value)}</div></div>'


def _badge(passed: bool) -> str:
    label = "PASS" if passed else "FAIL"
    kind = "pass" if passed else "fail"
    return f'<span class="badge {kind}">{label}</span>'


def _mesh_rows(meshes: list[dict[str, Any]]) -> str:
    if not meshes:
        return '<p class="muted">No mesh geometry reports.</p>'
    rows: list[str] = []
    for mesh in meshes:
        topo = mesh.get("topology") if isinstance(mesh.get("topology"), dict) else {}
        metrics = mesh.get("metrics") if isinstance(mesh.get("metrics"), dict) else {}
        uvs = mesh.get("uvs") if isinstance(mesh.get("uvs"), dict) else {}
        transform = mesh.get("transform") if isinstance(mesh.get("transform"), dict) else {}
        scale = transform.get("scale")
        scale_text = ", ".join(str(v) for v in scale) if isinstance(scale, (list, tuple)) else "n/a"
        rows.append(
            "<tr>"
            f"<td>{_esc(mesh.get('name', ''))}</td>"
            f"<td>{_esc(bool(topo.get('is_manifold')))}</td>"
            f"<td>{_esc(bool(topo.get('is_watertight')))}</td>"
            f"<td>{_esc(bool(metrics.get('inverted_normals_suspected')))}</td>"
            f"<td>{_esc(bool(uvs.get('has_uvs')))}</td>"
            f"<td>{_esc(scale_text)}</td>"
            "</tr>"
        )
    return (
        '<div class="scroll"><table><thead><tr>'
        "<th>Object</th><th>Manifold</th><th>Watertight</th>"
        "<th>Inverted normals</th><th>UVs</th><th>Scale</th>"
        "</tr></thead><tbody>"
        + "".join(rows)
        + "</tbody></table></div>"
    )


def _finding_rows(findings: list[dict[str, Any]]) -> str:
    if not findings:
        return '<p class="muted">No QA errors or warnings.</p>'
    rows: list[str] = []
    for finding in findings:
        severity = str(finding.get("severity") or "")
        css = severity if severity in ("error", "warning") else ""
        rows.append(
            f'<tr class="{css}">'
            f"<td>{_esc(severity)}</td>"
            f"<td>{_esc(finding.get('code', ''))}</td>"
            f"<td>{_esc(finding.get('object') or '')}</td>"
            f"<td>{_esc(finding.get('message', ''))}</td>"
            "</tr>"
        )
    return (
        '<div class="scroll"><table><thead><tr>'
        "<th>Severity</th><th>Code</th><th>Object</th><th>Message</th>"
        "</tr></thead><tbody>"
        + "".join(rows)
        + "</tbody></table></div>"
    )


def _spatial_markup(intersections: dict[str, Any], grounding: dict[str, Any]) -> str:
    pairs = intersections.get("intersections") if isinstance(intersections.get("intersections"), list) else []
    if pairs:
        body = []
        for pair in pairs:
            if not isinstance(pair, dict):
                continue
            body.append(
                "<tr>"
                f"<td>{_esc(pair.get('object_a', ''))}</td>"
                f"<td>{_esc(pair.get('object_b', ''))}</td>"
                f"<td>{_esc(pair.get('overlapping_triangle_pairs', ''))}</td>"
                f"<td>{_esc(pair.get('min_overlap_depth', ''))}</td>"
                "</tr>"
            )
        inter_html = (
            '<div class="scroll"><table><thead><tr>'
            "<th>Object A</th><th>Object B</th><th>Triangle pairs</th><th>Overlap depth</th>"
            "</tr></thead><tbody>"
            + "".join(body)
            + "</tbody></table></div>"
        )
    else:
        inter_html = '<p class="muted">No mesh intersections.</p>'

    objects = grounding.get("objects") if isinstance(grounding.get("objects"), list) else []
    if objects:
        body = []
        for entry in objects:
            if not isinstance(entry, dict):
                continue
            body.append(
                "<tr>"
                f"<td>{_esc(entry.get('object', ''))}</td>"
                f"<td>{_esc(entry.get('status', ''))}</td>"
                f"<td>{_esc(entry.get('gap_to_ground', ''))}</td>"
                f"<td>{_esc(entry.get('supported_by') or '')}</td>"
                "</tr>"
            )
        ground_html = (
            '<div class="scroll"><table><thead><tr>'
            "<th>Object</th><th>Status</th><th>Gap to ground</th><th>Supported by</th>"
            "</tr></thead><tbody>"
            + "".join(body)
            + "</tbody></table></div>"
        )
    else:
        ground_html = '<p class="muted">No grounding samples.</p>'

    summary = grounding.get("summary") if isinstance(grounding.get("summary"), dict) else {}
    summary_text = ", ".join(f"{key}={summary.get(key, 0)}" for key in ("grounded", "supported", "floating", "sinking"))
    return (
        f"<h3>Intersections ({_esc(intersections.get('intersection_count', 0))})</h3>"
        f"{inter_html}"
        f"<h3>Grounding</h3>"
        f'<p class="muted">{_esc(summary_text)}</p>'
        f"{ground_html}"
    )


def _legend_markup(legend: Any) -> str:
    if not isinstance(legend, list) or not legend:
        return '<p class="muted">No object-id legend.</p>'
    items: list[str] = []
    for entry in legend:
        if not isinstance(entry, dict):
            continue
        hex_code = str(entry.get("color_hex") or "")
        swatch = ""
        if len(hex_code) == 7 and hex_code[0] == "#" and all(ch in "0123456789ABCDEFabcdef" for ch in hex_code[1:]):
            swatch = f'<span class="swatch" style="background:{hex_code}"></span>'
        items.append(f"<li>{swatch}<span>{_esc(entry.get('object', ''))}</span> <span class=\"muted\">{_esc(hex_code)}</span></li>")
    if not items:
        return '<p class="muted">No object-id legend.</p>'
    return '<ul class="legend">' + "".join(items) + "</ul>"


def _build_html(
    *,
    title: str,
    preset: str,
    version: str,
    overall_passed: bool,
    qa_passed: bool,
    error_count: int,
    warning_count: int,
    object_count: int,
    mesh_count: int,
    vertex_count: int,
    triangle_count: int,
    material_count: int,
    dimensions: Any,
    intersection_count: int,
    all_grounded: bool,
    lighting_preset: str | None,
    beauty_sheet: str | None,
    beauty_views: list[dict[str, str]],
    diagnostics: list[dict[str, Any]],
    turntable_sheet: str | None,
    turntable_frames: list[str],
    findings: list[dict[str, Any]],
    meshes: list[dict[str, Any]],
    intersections: dict[str, Any],
    grounding: dict[str, Any],
    scene_document: dict[str, Any] | None,
) -> tuple[str, int, list[str]]:
    image_count = 0
    sections = ["status", "beauty", "qa", "spatial"]

    beauty_bits: list[str] = []
    if beauty_sheet:
        markup, count = _figure(beauty_sheet, "Beauty contact sheet (front, right, back, iso)", hero=True)
        beauty_bits.append(markup)
        image_count += count
    view_bits: list[str] = []
    for view in beauty_views:
        markup, count = _figure(view["path"], f"Beauty {view['name']}")
        view_bits.append(markup)
        image_count += count
    beauty_html = "".join(beauty_bits)
    if view_bits:
        beauty_html += '<div class="grid">' + "".join(view_bits) + "</div>"

    diagnostic_html = ""
    if diagnostics:
        sections.append("diagnostics")
        blocks: list[str] = []
        for item in diagnostics:
            markup, count = _figure(item["path"], f"Diagnostic {item['mode']}")
            image_count += count
            extra = _legend_markup(item.get("legend")) if item["mode"] == "object_id" else ""
            blocks.append(f'<div><h3>{_esc(item["mode"])}</h3>{markup}{extra}</div>')
        diagnostic_html = (
            '<section id="diagnostics"><h2>Diagnostic renders</h2>'
            '<div class="grid">' + "".join(blocks) + "</div></section>"
        )

    turntable_html = ""
    if turntable_sheet or turntable_frames:
        sections.append("turntable")
        bits: list[str] = []
        if turntable_sheet:
            markup, count = _figure(turntable_sheet, "Turntable strip", hero=True)
            bits.append(markup)
            image_count += count
        elif turntable_frames:
            frame_bits = []
            for index, path in enumerate(turntable_frames):
                markup, count = _figure(path, f"Turntable frame {index}")
                frame_bits.append(markup)
                image_count += count
            bits.append('<div class="grid">' + "".join(frame_bits) + "</div>")
        turntable_html = '<section id="turntable"><h2>Turntable</h2>' + "".join(bits) + "</section>"

    scene_html = ""
    if scene_document is not None:
        sections.append("scene_ir")
        payload = json.dumps(scene_document, indent=2, ensure_ascii=False, default=str)
        scene_html = (
            '<section id="scene_ir"><h2>Scene IR</h2>'
            "<details><summary>Full extracted .blinder.json Scene IR</summary>"
            f'<pre class="json">{_esc(payload)}</pre></details></section>'
        )

    lighting_text = lighting_preset if lighting_preset else "auto"
    status = (
        '<section id="status"><h2>Executive status</h2><div class="stats">'
        + _stat("Overall", "PASS" if overall_passed else "FAIL")
        + _stat("QA preset", preset)
        + _stat("QA", "PASS" if qa_passed else "FAIL")
        + _stat("Errors", error_count)
        + _stat("Warnings", warning_count)
        + _stat("Objects", object_count)
        + _stat("Meshes", mesh_count)
        + _stat("Vertices", vertex_count)
        + _stat("Triangles", triangle_count)
        + _stat("Materials", material_count)
        + _stat("World bounds", _fmt_dims(dimensions))
        + _stat("Intersections", intersection_count)
        + _stat("Grounding", "grounded or supported" if all_grounded else "floating or sinking")
        + _stat("Lighting", lighting_text)
        + _stat("Blinder", version)
        + "</div></section>"
    )

    # Keep the documented section order even though diagnostics/turntable are optional.
    ordered = [name for name in ("status", "beauty", "diagnostics", "turntable", "qa", "spatial", "scene_ir") if name in sections]

    document = (
        "<!DOCTYPE html>\n"
        '<html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f"<title>{_esc(title)}</title><style>{_CSS}</style></head><body><div class=\"wrap\">"
        '<header class="top"><div>'
        f"<h1>{_esc(title)}</h1>"
        f'<p class="sub">Blinder {_esc(version)} · preset {_esc(preset)}</p></div>'
        f"{_badge(overall_passed)}</header>"
        f"{status}"
        '<section id="beauty"><h2>Beauty multiview</h2>'
        f"{beauty_html}</section>"
        f"{diagnostic_html}"
        f"{turntable_html}"
        '<section id="qa"><h2>QA findings</h2>'
        f"{_finding_rows(findings)}"
        "<h3>Mesh geometry</h3>"
        f"{_mesh_rows(meshes)}</section>"
        '<section id="spatial"><h2>Spatial checks</h2>'
        f"{_spatial_markup(intersections, grounding)}</section>"
        f"{scene_html}"
        "<footer>Self-contained Blinder visual QA and lookdev report. Images are embedded; this file has no external dependencies.</footer>"
        "</div></body></html>\n"
    )
    return document, image_count, ordered


def generate_qa_report(
    output_html: str,
    *,
    title: str | None = None,
    targets: Any = None,
    qa_preset: str = "game_realtime",
    ground_z: float = 0.0,
    resolution: tuple[int, int] = (256, 256),
    samples: int = 8,
    include_turntable: bool = True,
    turntable_frames: int = 6,
    include_diagnostics: bool = True,
    include_scene_ir: bool = True,
    lighting_preset: str | None = None,
    create_dirs: bool = True,
) -> dict[str, Any]:
    """Write a self-contained HTML5 visual QA and lookdev report for the current scene.

    Beauty views (``front``, ``right``, ``back``, ``iso``), optional diagnostic
    renders (``clay``, ``face_orientation``, ``uv_checker``, ``object_id``), an
    optional turntable strip, QA findings, spatial checks, and the extracted
    Scene IR are embedded in one HTML file. PNGs are ``data:image/png;base64``
    URIs and every untrusted string is HTML-escaped. The temporary render
    directory is removed before returning.
    """
    from . import animation, api, lighting, qa, render, scene_ir, spatial

    if not isinstance(output_html, str) or not output_html.strip():
        raise ValueError("'output_html' must be a non-empty file path")
    if title is not None and not isinstance(title, str):
        raise TypeError("'title' must be a string or None")
    if not isinstance(qa_preset, str) or qa_preset not in qa.QA_PRESETS:
        raise ValueError(f"Unknown QA preset {qa_preset!r}. Expected one of {sorted(qa.QA_PRESETS)}")
    ground = _as_ground_z(ground_z)
    width, height = _as_resolution(resolution)
    sample_count = _as_int(samples, "samples", minimum=1, maximum=4096)
    frame_count = _as_int(turntable_frames, "turntable_frames", minimum=1, maximum=1024)
    do_turntable = _as_bool(include_turntable, "include_turntable")
    do_diagnostics = _as_bool(include_diagnostics, "include_diagnostics")
    do_scene_ir = _as_bool(include_scene_ir, "include_scene_ir")
    do_create_dirs = _as_bool(create_dirs, "create_dirs")
    if lighting_preset is not None:
        if not isinstance(lighting_preset, str) or lighting_preset not in lighting.LIGHTING_PRESETS:
            raise ValueError(
                f"Unknown lighting preset {lighting_preset!r}. Expected one of {sorted(lighting.LIGHTING_PRESETS)}"
            )

    scene = blinder.context.scene
    title_text = title.strip() if isinstance(title, str) and title.strip() else None
    if title_text is None:
        title_text = f"{scene.name} visual QA" if scene is not None and scene.name else "Blinder Visual QA Report"

    abs_output = os.path.abspath(output_html)
    if os.path.isdir(abs_output):
        raise ValueError(f"'output_html' must be a file path, not a directory: {abs_output}")

    work = tempfile.mkdtemp(prefix=_WORKDIR_PREFIX)
    try:
        if targets is None:
            objects = api.list_objects()
        else:
            objects = api._resolve_objects(targets)
            if not objects:
                raise ValueError("targets must not be empty; pass targets=None to report the whole scene")
        object_count = len(objects)

        qa_report = qa.validate_asset(targets=targets, preset=qa_preset, include_mesh_reports=True)
        intersections = spatial.check_intersections(targets=targets)
        grounding = spatial.check_grounding(targets=targets, ground_z=ground)
        summary = qa_report.get("summary") if isinstance(qa_report.get("summary"), dict) else {}
        findings = qa_report.get("findings") if isinstance(qa_report.get("findings"), list) else []
        meshes = qa_report.get("meshes") if isinstance(qa_report.get("meshes"), list) else []
        bounds = summary.get("bounds_world") if isinstance(summary.get("bounds_world"), dict) else None
        dimensions = None if bounds is None else bounds.get("dimensions")

        beauty_dir = os.path.join(work, "beauty")
        beauty = render.render_multiview(
            beauty_dir,
            targets=targets,
            views=_BEAUTY_VIEWS,
            resolution=(width, height),
            samples=sample_count,
            lighting_preset=lighting_preset,
            contact_sheet=True,
            contact_sheet_cols=4,
            prefix="beauty",
            mode="beauty",
            use_denoising=False,
        )
        beauty_views = []
        for view in beauty.get("views") or []:
            if isinstance(view, dict) and isinstance(view.get("filepath"), str) and isinstance(view.get("name"), str):
                beauty_views.append({"name": view["name"], "path": view["filepath"]})
        beauty_sheet = beauty.get("contact_sheet") if isinstance(beauty.get("contact_sheet"), str) else None

        diagnostics: list[dict[str, Any]] = []
        if do_diagnostics:
            diag_dir = os.path.join(work, "diagnostics")
            os.makedirs(diag_dir, exist_ok=True)
            for mode in _DIAGNOSTIC_MODES:
                rendered = render.render_view(
                    os.path.join(diag_dir, f"{mode}.png"),
                    targets=targets,
                    view="iso",
                    resolution=(width, height),
                    samples=sample_count,
                    mode=mode,
                    lighting_preset=None if mode == "object_id" else lighting_preset,
                    use_denoising=False,
                )
                view_info = rendered.get("view") if isinstance(rendered.get("view"), dict) else {}
                diagnostics.append(
                    {
                        "mode": mode,
                        "path": view_info.get("filepath") or os.path.join(diag_dir, f"{mode}.png"),
                        "legend": rendered.get("object_id_legend"),
                    }
                )

        turntable_sheet: str | None = None
        turntable_frame_paths: list[str] = []
        if do_turntable:
            turned = animation.render_turntable(
                os.path.join(work, "turntable"),
                targets=targets,
                frames=frame_count,
                resolution=(width, height),
                samples=sample_count,
                contact_sheet=True,
                sheet_columns=max(1, min(frame_count, 6)),
                lighting_preset=lighting_preset,
            )
            if isinstance(turned.get("contact_sheet"), str):
                turntable_sheet = turned["contact_sheet"]
            else:
                for frame in turned.get("frames") or []:
                    if isinstance(frame, dict) and isinstance(frame.get("filepath"), str):
                        turntable_frame_paths.append(frame["filepath"])

        scene_document = scene_ir.extract_scene_ir() if do_scene_ir else None
        version = str(blinder.app.version_string)
        qa_passed = bool(qa_report.get("passed"))
        error_count = int(summary.get("error_count") or 0)
        warning_count = int(summary.get("warning_count") or 0)
        has_intersections = bool(intersections.get("has_intersections"))
        all_grounded = bool(grounding.get("all_grounded_or_supported"))
        overall_passed = qa_passed and not has_intersections and all_grounded
        document, image_count, sections = _build_html(
            title=title_text,
            preset=qa_preset,
            version=version,
            overall_passed=overall_passed,
            qa_passed=qa_passed,
            error_count=error_count,
            warning_count=warning_count,
            object_count=object_count,
            mesh_count=int(summary.get("mesh_count") or 0),
            vertex_count=int(summary.get("total_vertices") or 0),
            triangle_count=int(summary.get("total_triangles") or 0),
            material_count=int(summary.get("material_count") or 0),
            dimensions=dimensions,
            intersection_count=int(intersections.get("intersection_count") or 0),
            all_grounded=all_grounded,
            lighting_preset=lighting_preset,
            beauty_sheet=beauty_sheet,
            beauty_views=beauty_views,
            diagnostics=diagnostics,
            turntable_sheet=turntable_sheet,
            turntable_frames=turntable_frame_paths,
            findings=findings,
            meshes=meshes,
            intersections=intersections,
            grounding=grounding,
            scene_document=scene_document,
        )

        parent = os.path.dirname(abs_output)
        if parent and not os.path.isdir(parent):
            if not do_create_dirs:
                raise FileNotFoundError(f"Output directory does not exist: {parent}")
            os.makedirs(parent, exist_ok=True)
        payload = document.encode("utf-8")
        with open(abs_output, "wb") as handle:
            handle.write(payload)
    finally:
        shutil.rmtree(work, ignore_errors=True)

    return {
        "filepath": abs_output,
        "bytes": len(payload),
        "sha256": hashlib.sha256(payload).hexdigest(),
        "qa_passed": qa_passed,
        "error_count": error_count,
        "warning_count": warning_count,
        "has_intersections": has_intersections,
        "all_grounded": all_grounded,
        "image_count": image_count,
        "sections": sections,
    }


__all__ = [
    "generate_qa_report",
]
