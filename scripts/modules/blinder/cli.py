# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""First-class one-shot CLI subcommands for Blinder (`build`, `validate`, `render`, `inspect`, `report`).

Each command is registered from ``scripts/startup/blinder_cli.py`` via
``blinder.utils.register_cli_command`` and is invoked as ``blinder -c <command>``.
Pass ``--json`` to emit one machine-readable JSON object on stdout. When
``--json`` is set, C/C++ Blinder logs are diverted away from fd 1 with
``blinder.server._isolate_stdio_protocol_stream`` so the JSON line stays intact.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import traceback
from typing import Any, TextIO

from .render_modes import mode_names

_ASSET_EXTS = {
    ".glb",
    ".gltf",
    ".usd",
    ".usda",
    ".usdc",
    ".usdz",
}
_USD_EXTS = {".usd", ".usda", ".usdc", ".usdz"}


def _is_scene_ir(path: str) -> bool:
    return path.lower().endswith(".blinder.json")


def _ext(path: str) -> str:
    return os.path.splitext(path)[1].lower()


def _parse_resolution(text: str) -> tuple[int, int]:
    raw = text.strip().lower().replace(" ", "")
    if "x" in raw:
        parts = raw.split("x")
    elif "," in raw:
        parts = raw.split(",")
    else:
        raise argparse.ArgumentTypeError("resolution must look like WxH (e.g. 256x256)")
    if len(parts) != 2 or not parts[0] or not parts[1]:
        raise argparse.ArgumentTypeError("resolution must look like WxH (e.g. 256x256)")
    try:
        width, height = int(parts[0]), int(parts[1])
    except ValueError as exc:
        raise argparse.ArgumentTypeError("resolution must look like WxH (e.g. 256x256)") from exc
    if width < 4 or height < 4 or width > 4096 or height > 4096:
        raise argparse.ArgumentTypeError("resolution width and height must be in [4, 4096]")
    return width, height


def _dumps(payload: dict[str, Any]) -> str:
    return json.dumps(payload, separators=(",", ":"), ensure_ascii=False, default=str)


def _emit(payload: dict[str, Any], *, json_mode: bool, proto: TextIO | None, human: str) -> None:
    if json_mode:
        stream = proto if proto is not None else sys.stdout
        stream.write(_dumps(payload) + "\n")
        stream.flush()
        return
    print(human)


def _error_payload(command: str, exc: BaseException) -> dict[str, Any]:
    return {
        "ok": False,
        "command": command,
        "exit_code": 2,
        "error": {
            "type": type(exc).__name__,
            "message": str(exc),
            "traceback": traceback.format_exc(),
        },
    }


def _open_json_stream(enabled: bool) -> TextIO | None:
    if not enabled:
        return None
    from .server import _isolate_stdio_protocol_stream

    return _isolate_stdio_protocol_stream()


def _require_file(path: str) -> str:
    abs_path = os.path.abspath(path)
    if not os.path.isfile(abs_path):
        raise FileNotFoundError(f"File not found: {abs_path}")
    return abs_path


def _load_scene_ir(path: str, *, run_exports: bool = False) -> dict[str, Any]:
    from . import scene_ir

    return scene_ir.load_scene_ir(path, clear=True, run_exports=run_exports)


def _import_external(path: str) -> dict[str, Any]:
    from . import api

    ext = _ext(path)
    if ext not in _ASSET_EXTS:
        raise ValueError(
            f"Unsupported asset extension {ext!r}. Expected a .blinder.json scene or one of {sorted(_ASSET_EXTS)}"
        )
    api.clear_scene()
    imported = api.import_asset(path)
    return {
        "filepath": os.path.abspath(path),
        "imported_count": len(imported),
        "imported_objects": [{"name": obj.name, "type": obj.type} for obj in imported],
    }


def _spatial_report(ground_z: float) -> dict[str, Any]:
    from . import spatial

    intersections = spatial.check_intersections()
    grounding = spatial.check_grounding(ground_z=ground_z)
    return {
        "intersections": intersections,
        "grounding": grounding,
        "ok": (not intersections.get("has_intersections")) and bool(grounding.get("all_grounded_or_supported")),
    }


def _qa_report(preset: str) -> dict[str, Any]:
    from . import qa

    if preset not in qa.QA_PRESETS:
        raise ValueError(f"Unknown QA preset {preset!r}. Expected one of {sorted(qa.QA_PRESETS)}")
    return qa.validate_asset(preset=preset)


_CANONICAL_DELIVERY_PROFILES = ("print3d", "realitykit", "unity", "unreal", "webgl")


def _delivery_profile_help() -> str:
    names = ", ".join(_CANONICAL_DELIVERY_PROFILES)
    return (
        f"Optional delivery profile ({names}). "
        "Aliases from delivery_profiles.py are accepted and stored as the canonical name."
    )


def _parse_delivery_profile(text: str) -> str:
    from .delivery_profiles import resolve_profile

    try:
        resolved = resolve_profile(text)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc
    if not resolved:
        raise argparse.ArgumentTypeError("delivery profile must be a non-empty string")
    return resolved


def _validate_asset_accepts_delivery_profile() -> bool:
    import inspect

    from . import qa

    try:
        return "delivery_profile" in inspect.signature(qa.validate_asset).parameters
    except (TypeError, ValueError):
        return False


def _profile_report_passed(report: dict[str, Any] | None) -> bool:
    if not isinstance(report, dict):
        return False
    if "ok" in report:
        return bool(report.get("ok"))
    if "passed" in report:
        return bool(report.get("passed"))
    return False


def _extract_qa_delivery_report(qa_report: dict[str, Any], profile: str) -> dict[str, Any] | None:
    for key in ("delivery_profile_report", "delivery_profile", profile):
        value = qa_report.get(key)
        if isinstance(value, dict) and ("ok" in value or "passed" in value or "errors" in value):
            return value
    return None


def _copy_delivery_sidecars(source: str, directory: str) -> str:
    import shutil

    src = os.path.abspath(source)
    dest = os.path.join(directory, os.path.basename(src))
    shutil.copy2(src, dest)
    if _ext(src) == ".gltf":
        parent = os.path.dirname(src)
        for name in os.listdir(parent):
            sibling = os.path.join(parent, name)
            if os.path.isfile(sibling) and os.path.abspath(sibling) != src:
                shutil.copy2(sibling, os.path.join(directory, name))
    return dest


def _export_loaded_scene_for_profile(profile: str, directory: str) -> str:
    from . import export as export_mod

    if profile == "realitykit":
        path = os.path.join(directory, "asset.usdz")
        export_mod.export_asset(path, profile="usd_arkit", qa_enabled=False, qa_strict=False)
        return path
    path = os.path.join(directory, "asset.glb")
    export_mod.export_asset(path, profile="gltf_glb", qa_enabled=False, qa_strict=False)
    return path


def _check_delivery_profile_file(path: str, profile: str) -> dict[str, Any]:
    import shutil
    import tempfile
    from pathlib import Path

    from .delivery_profiles import PROFILE_REALITYKIT, validate_profile_directory

    source = Path(path)
    if profile == PROFILE_REALITYKIT:
        from .realitykit_profile import validate_realitykit_usdz

        if source.suffix.lower() != ".usdz":
            return {
                "ok": False,
                "profile": profile,
                "filepath": str(source),
                "errors": [
                    {
                        "id": "asset",
                        "message": f"{source.name} is not a USDZ package",
                        "hint": "Pass a .usdz file for the RealityKit delivery profile.",
                        "path": source.name,
                    }
                ],
                "warnings": [],
                "files": [source.name],
            }
        return validate_realitykit_usdz(str(source))

    tmp = tempfile.mkdtemp(prefix="blinder_cli_delivery_")
    try:
        _copy_delivery_sidecars(str(source), tmp)
        return validate_profile_directory(tmp, profile)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _run_delivery_profile_check(path: str, profile: str, *, kind: str) -> dict[str, Any]:
    import shutil
    import tempfile

    if kind == "scene_ir":
        tmp = tempfile.mkdtemp(prefix="blinder_cli_delivery_scene_")
        try:
            exported = _export_loaded_scene_for_profile(profile, tmp)
            return _check_delivery_profile_file(exported, profile)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    return _check_delivery_profile_file(path, profile)


def _attach_delivery_profile(
    payload: dict[str, Any],
    human: str,
    *,
    profile: str | None,
    report: dict[str, Any] | None,
    passed: bool,
) -> tuple[dict[str, Any], str, bool]:
    if not profile:
        return payload, human, passed
    profile_passed = _profile_report_passed(report)
    passed = bool(passed) and profile_passed
    payload["delivery_profile"] = profile
    payload["delivery_profile_passed"] = profile_passed
    payload["delivery_profile_report"] = report
    payload["passed"] = passed
    human = f"{human} delivery_profile={profile} delivery_profile_passed={profile_passed}"
    return payload, human, passed


def _parse_rule(text: str) -> tuple[str, str | None]:
    if "=" not in text:
        raise argparse.ArgumentTypeError(f"rule must be KEY=SEVERITY, got {text!r}")
    key, _, raw = text.partition("=")
    key = key.strip()
    severity = raw.strip().lower()
    if not key:
        raise argparse.ArgumentTypeError("rule key is empty")
    if severity in {"none", "null"}:
        return key, None
    if severity not in {"error", "warning"}:
        raise argparse.ArgumentTypeError(f"severity must be error, warning, none, or null, got {raw!r}")
    return key, severity


def _read_scene_preset(path: str) -> str:
    with open(path, "r", encoding="utf-8") as handle:
        spec = json.load(handle)
    if not isinstance(spec, dict):
        raise ValueError("Scene IR file must contain a JSON object")
    preset = spec.get("qa_preset") or "web_gltf"
    if not isinstance(preset, str) or not preset.strip():
        return "web_gltf"
    return preset


class _CLIParser(argparse.ArgumentParser):
    """Argument parser that keeps ``--json`` stdout to a single object, including usage errors."""

    command_name: str = "blinder"
    json_mode: bool = False

    def error(self, message: str) -> None:
        if not self.json_mode:
            super().error(message)
        human = f"blinder {self.command_name}: error: {message}"
        try:
            self.print_usage(sys.stderr)
        except Exception:
            pass
        print(human, file=sys.stderr)
        payload = {
            "ok": False,
            "command": self.command_name,
            "exit_code": 2,
            "error": {"type": "ArgumentError", "message": str(message)},
        }
        proto = _open_json_stream(True)
        try:
            _emit(payload, json_mode=True, proto=proto, human=human)
        finally:
            try:
                proto.flush()
            except Exception:
                pass
        self.exit(2)


def _finish(command: str, argv: list[str], parser: argparse.ArgumentParser, runner) -> int:
    if isinstance(parser, _CLIParser):
        parser.command_name = command
        parser.json_mode = "--json" in argv
    args = parser.parse_args(list(argv))
    proto = _open_json_stream(bool(getattr(args, "json", False)))
    try:
        code, payload, human = runner(args)
    except Exception as exc:
        code = 2
        payload = _error_payload(command, exc)
        human = f"blinder {command}: error: {exc}"
        print(human, file=sys.stderr)
        try:
            sys.stderr.flush()
        except Exception:
            pass
    _emit(payload, json_mode=bool(args.json), proto=proto, human=human)
    if proto is not None:
        try:
            proto.flush()
        except Exception:
            pass
    return int(code)


def _build_build_parser() -> _CLIParser:
    parser = _CLIParser(
        prog="blinder -c build",
        description="Compile a .blinder.json scene, optionally export it, and run spatial + QA validation.",
    )
    parser.add_argument("scene", help="Path to a .blinder.json Scene IR file.")
    parser.add_argument("--output", "-o", default=None, help="Export the compiled scene to this path.")
    parser.add_argument(
        "--profile",
        default=None,
        help="Export profile used with --output (for example gltf_glb, usd_ascii). Inferred from the extension when omitted.",
    )
    parser.add_argument(
        "--run-exports",
        action="store_true",
        help="Also run export jobs declared inside the Scene IR.",
    )
    parser.add_argument(
        "--qa-preset",
        default=None,
        help="QA preset override. Defaults to the qa_preset stored in the scene file.",
    )
    parser.add_argument(
        "--no-qa-strict",
        action="store_true",
        help="Do not fail the process when QA reports errors (the report is still returned).",
    )
    parser.add_argument("--save-ir", default=None, help="Write the compiled scene back out as .blinder.json.")
    parser.add_argument("--json", action="store_true", help="Emit a single JSON object on stdout.")
    return parser


def _run_build(args: argparse.Namespace) -> tuple[int, dict[str, Any], str]:
    from . import export as export_mod
    from . import qa
    from . import scene_ir

    scene_path = _require_file(args.scene)
    if not _is_scene_ir(scene_path):
        raise ValueError(f"build expects a .blinder.json file, got {scene_path!r}")
    if args.profile and not args.output:
        raise ValueError("--profile requires --output")

    preset = args.qa_preset or _read_scene_preset(scene_path)
    if preset not in qa.QA_PRESETS:
        raise ValueError(f"Unknown QA preset {preset!r}. Expected one of {sorted(qa.QA_PRESETS)}")

    compiled = _load_scene_ir(scene_path, run_exports=bool(args.run_exports))
    spatial = _spatial_report(0.0)
    qa_report = _qa_report(preset)
    qa_strict = not bool(args.no_qa_strict)

    export_result: dict[str, Any] | None = None
    export_error: str | None = None
    if args.output:
        try:
            export_result = export_mod.export_asset(
                args.output,
                profile=args.profile,
                qa_enabled=True,
                qa_preset=preset,
                qa_strict=qa_strict,
            )
            if isinstance(export_result.get("qa"), dict):
                qa_report = export_result["qa"]
        except qa.AssetValidationError as exc:
            qa_report = exc.report
            export_error = str(exc)

    saved = None
    if args.save_ir:
        saved = scene_ir.save_scene_ir(args.save_ir)

    qa_passed = bool(qa_report.get("passed"))
    exit_code = 1 if (qa_strict and not qa_passed) else 0
    payload = {
        "ok": exit_code == 0,
        "command": "build",
        "exit_code": exit_code,
        "scene": scene_path,
        "qa_preset": preset,
        "qa_strict": qa_strict,
        "qa_passed": qa_passed,
        "spatial_ok": bool(spatial.get("ok")),
        "compiled": compiled,
        "spatial": spatial,
        "qa": qa_report,
        "export": export_result,
        "export_error": export_error,
        "saved_ir": saved,
    }
    export_path = export_result.get("filepath") if isinstance(export_result, dict) else None
    human = (
        f"blinder build: ok={payload['ok']} scene={compiled.get('name')} "
        f"objects={compiled.get('object_count')} qa_passed={qa_passed} "
        f"spatial_ok={payload['spatial_ok']} export={export_path or '-'}"
    )
    return exit_code, payload, human


def build_main(argv: list[str]) -> int:
    """Entry point for ``blinder -c build``."""
    parser = _build_build_parser()
    return _finish("build", argv, parser, _run_build)


def _build_validate_parser() -> _CLIParser:
    parser = _CLIParser(
        prog="blinder -c validate",
        description="QA-validate a .blinder.json scene or an external 3D asset.",
    )
    parser.add_argument("asset", help="Path to a .blinder.json scene or a 3D asset.")
    parser.add_argument("--preset", default="web_gltf", help="QA preset (default: web_gltf).")
    parser.add_argument(
        "--delivery-profile",
        default=None,
        type=_parse_delivery_profile,
        metavar="PROFILE",
        help=_delivery_profile_help(),
    )
    parser.add_argument(
        "--check-spatial",
        action="store_true",
        help="Also run intersection and grounding checks.",
    )
    parser.add_argument("--ground-z", type=float, default=0.0, help="Ground plane Z used with --check-spatial.")
    parser.add_argument("--max-triangles", type=int, default=None, help="Override the preset triangle budget.")
    parser.add_argument("--max-vertices", type=int, default=None, help="Override the preset vertex budget.")
    parser.add_argument(
        "--max-material-slots",
        type=int,
        default=None,
        help="Override the preset material-slot budget.",
    )
    parser.add_argument(
        "--rule",
        action="append",
        default=[],
        type=_parse_rule,
        metavar="KEY=SEVERITY",
        help="Repeatable QA rule override. SEVERITY is error, warning, none, or null.",
    )
    parser.add_argument(
        "--allow-exact-uv-stacks",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Treat coincident or mirrored UV stacks as intentional (default: on).",
    )
    parser.add_argument(
        "--cross-material-uv-overlaps",
        action="store_true",
        help="Count UV overlaps that exist only because separate materials reuse [0, 1].",
    )
    parser.add_argument(
        "--fail-on-warnings",
        action="store_true",
        help="Fail QA, and exit 1, when the report contains warnings.",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Exit 1 when QA fails or, with --check-spatial, when spatial checks fail.",
    )
    parser.add_argument("--json", action="store_true", help="Emit a single JSON object on stdout.")
    parser.add_argument(
        "--audit-gltf",
        action="store_true",
        help="Fail validation when a .glb or .gltf geometry audit reports errors.",
    )
    parser.add_argument(
        "--max-normal-tangent-dot",
        type=float,
        default=1e-4,
        help="Orthogonality limit |N·T| used by the glTF geometry audit (default: 1e-4).",
    )
    return parser


def _run_validate(args: argparse.Namespace) -> tuple[int, dict[str, Any], str]:
    path = _require_file(args.asset)
    if _is_scene_ir(path):
        loaded: dict[str, Any] = _load_scene_ir(path)
        kind = "scene_ir"
    else:
        loaded = _import_external(path)
        kind = "asset"
    from . import qa

    if args.preset not in qa.QA_PRESETS:
        raise ValueError(f"Unknown QA preset {args.preset!r}. Expected one of {sorted(qa.QA_PRESETS)}")
    qa_kwargs: dict[str, Any] = {
        "preset": args.preset,
        "fail_on_warnings": bool(args.fail_on_warnings),
        "allow_exact_uv_stacks": bool(args.allow_exact_uv_stacks),
        "cross_material_uv_overlaps": bool(args.cross_material_uv_overlaps),
    }
    if args.max_triangles is not None:
        qa_kwargs["max_triangles"] = args.max_triangles
    if args.max_vertices is not None:
        qa_kwargs["max_vertices"] = args.max_vertices
    if args.max_material_slots is not None:
        qa_kwargs["max_material_slots_per_mesh"] = args.max_material_slots
    if args.rule:
        qa_kwargs["rules"] = dict(args.rule)
    delivery_profile = getattr(args, "delivery_profile", None)
    if delivery_profile and _validate_asset_accepts_delivery_profile():
        qa_kwargs["delivery_profile"] = delivery_profile
    qa_report = qa.validate_asset(**qa_kwargs)
    spatial = _spatial_report(float(args.ground_z)) if args.check_spatial else None
    gltf_audit = None
    if _ext(path) in {".glb", ".gltf"}:
        from .gltf_audit import audit_gltf

        gltf_audit = audit_gltf(path, max_normal_tangent_dot=args.max_normal_tangent_dot)
    passed = bool(qa_report.get("passed"))
    if spatial is not None:
        passed = passed and bool(spatial.get("ok"))
    if gltf_audit is not None and args.audit_gltf:
        passed = passed and bool(gltf_audit.get("ok"))
    delivery_report = None
    if delivery_profile:
        delivery_report = _extract_qa_delivery_report(qa_report, delivery_profile)
        if delivery_report is None:
            delivery_report = _run_delivery_profile_check(path, delivery_profile, kind=kind)
        passed = passed and _profile_report_passed(delivery_report)
    exit_code = 1 if ((args.strict or args.fail_on_warnings) and not passed) else 0
    payload = {
        "ok": exit_code == 0,
        "command": "validate",
        "exit_code": exit_code,
        "scene": path,
        "kind": kind,
        "preset": args.preset,
        "passed": passed,
        "qa_passed": bool(qa_report.get("passed")),
        "spatial_ok": None if spatial is None else bool(spatial.get("ok")),
        "loaded": loaded,
        "qa": qa_report,
        "spatial": spatial,
    }
    if gltf_audit is not None:
        payload["gltf_audit"] = gltf_audit
    brief = qa.finding_brief(qa_report, limit=3)
    detail = f" {brief}" if brief else ""
    human = (
        f"blinder validate: passed={passed} preset={args.preset} kind={kind} "
        f"errors={qa_report.get('summary', {}).get('error_count')} path={path}{detail}"
    )
    payload, human, passed = _attach_delivery_profile(
        payload,
        human,
        profile=delivery_profile,
        report=delivery_report,
        passed=passed,
    )
    payload["ok"] = exit_code == 0
    payload["passed"] = passed
    return exit_code, payload, human


def validate_main(argv: list[str]) -> int:
    """Entry point for ``blinder -c validate``."""
    parser = _build_validate_parser()
    return _finish("validate", argv, parser, _run_validate)


def _build_render_parser() -> _CLIParser:
    parser = _CLIParser(
        prog="blinder -c render",
        description="Render a still, a multiview contact sheet, or a turntable from a scene or asset.",
    )
    parser.add_argument("asset", help="Path to a .blinder.json scene or a 3D asset.")
    parser.add_argument(
        "--output",
        "-o",
        default=None,
        help="Output PNG path (single view) or directory (multiview / turntable). Required unless --turntable.",
    )
    parser.add_argument("--view", default="iso", help="Named view for a single still (default: iso).")
    parser.add_argument("--views", default=None, help="Comma-separated views for a multiview render.")
    parser.add_argument("--turntable", action="store_true", help="Render an orbiting turntable instead of a still.")
    parser.add_argument("--frames", type=int, default=8, help="Turntable frame count (default: 8).")
    parser.add_argument(
        "--mode",
        default="beauty",
        choices=mode_names(),
        help="Diagnostic shading mode (default: beauty). "
        "attribute, attribute_range, and attribute_palette are MCP parameters. "
        "This command renders a still, a multiview, or a turntable, and does not expose those parameters.",
    )
    parser.add_argument(
        "--resolution",
        type=_parse_resolution,
        default=(256, 256),
        help="WxH resolution (default: 256x256).",
    )
    parser.add_argument("--samples", type=int, default=16, help="Cycles samples (default: 16).")
    parser.add_argument(
        "--contact-sheet",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Write a contact sheet for multiview and turntable renders (default: on).",
    )
    parser.add_argument("--json", action="store_true", help="Emit a single JSON object on stdout.")
    return parser


def _output_paths_from_render(kind: str, result: dict[str, Any]) -> tuple[list[str], str | None]:
    if kind == "view":
        view = result.get("view") if isinstance(result.get("view"), dict) else {}
        path = view.get("filepath")
        return ([path] if isinstance(path, str) else []), None
    if kind == "multiview":
        paths = []
        for view in result.get("views") or []:
            if isinstance(view, dict) and isinstance(view.get("filepath"), str):
                paths.append(view["filepath"])
        sheet = result.get("contact_sheet")
        return paths, sheet if isinstance(sheet, str) else None
    frames = []
    for frame in result.get("frames") or []:
        if isinstance(frame, dict) and isinstance(frame.get("filepath"), str):
            frames.append(frame["filepath"])
    sheet = result.get("contact_sheet")
    return frames, sheet if isinstance(sheet, str) else None


def _run_render(args: argparse.Namespace) -> tuple[int, dict[str, Any], str]:
    from . import animation
    from . import render as render_mod

    path = _require_file(args.asset)
    if args.samples < 1 or args.samples > 4096:
        raise ValueError("--samples must be an integer in [1, 4096]")
    if args.frames < 1:
        raise ValueError("--frames must be >= 1")
    if args.turntable and args.views:
        raise ValueError("Pass either --turntable or --views, not both")
    if not args.turntable and not args.output:
        raise ValueError("--output is required unless --turntable is set")

    if _is_scene_ir(path):
        _load_scene_ir(path)
        source_kind = "scene_ir"
    else:
        _import_external(path)
        source_kind = "asset"

    resolution = (int(args.resolution[0]), int(args.resolution[1]))
    contact_sheet = bool(args.contact_sheet)
    if args.turntable:
        output_dir = os.path.abspath(args.output or "blinder_turntable")
        result = animation.render_turntable(
            output_dir,
            frames=int(args.frames),
            resolution=resolution,
            samples=int(args.samples),
            mode=args.mode,
            contact_sheet=contact_sheet,
        )
        render_kind = "turntable"
    elif args.views:
        view_names = [part.strip() for part in str(args.views).split(",") if part.strip()]
        if not view_names:
            raise ValueError("--views must list at least one view name")
        output = os.path.abspath(args.output)
        output_dir = os.path.dirname(output) or "." if output.lower().endswith(".png") else output
        result = render_mod.render_multiview(
            output_dir,
            views=view_names,
            resolution=resolution,
            samples=int(args.samples),
            mode=args.mode,
            contact_sheet=contact_sheet,
        )
        render_kind = "multiview"
    else:
        output = os.path.abspath(args.output)
        if output.endswith(os.sep) or os.path.isdir(output):
            output = os.path.join(output, f"{args.view}.png")
        result = render_mod.render_view(
            output,
            view=args.view,
            resolution=resolution,
            samples=int(args.samples),
            mode=args.mode,
        )
        render_kind = "view"

    outputs, sheet = _output_paths_from_render(render_kind, result)
    payload = {
        "ok": True,
        "command": "render",
        "exit_code": 0,
        "scene": path,
        "source_kind": source_kind,
        "render_kind": render_kind,
        "mode": args.mode,
        "resolution": [resolution[0], resolution[1]],
        "samples": int(args.samples),
        "outputs": outputs,
        "contact_sheet": sheet,
        "result": result,
    }
    human = (
        f"blinder render: kind={render_kind} mode={args.mode} "
        f"outputs={len(outputs)} contact_sheet={sheet or '-'}"
    )
    return 0, payload, human


def render_main(argv: list[str]) -> int:
    """Entry point for ``blinder -c render``."""
    parser = _build_render_parser()
    return _finish("render", argv, parser, _run_render)


def _build_inspect_parser() -> _CLIParser:
    parser = _CLIParser(
        prog="blinder -c inspect",
        description="Inspect a .blinder.json scene, a USD stage, or an external 3D asset.",
    )
    parser.add_argument("file", help="Path to a .blinder.json scene, USD stage, or 3D asset.")
    parser.add_argument("--mesh", default=None, help="Inspect one mesh (Blinder object name, or USD prim name).")
    parser.add_argument("--spatial", action="store_true", help="Include intersection and grounding checks.")
    parser.add_argument(
        "--usd-stage",
        action="store_true",
        help="Inspect USD stages with pxr when available (falls back to import otherwise).",
    )
    parser.add_argument("--json", action="store_true", help="Emit a single JSON object on stdout.")
    return parser


def _inspect_usd(path: str, mesh_name: str | None) -> dict[str, Any]:
    from . import usd_tools

    stage = usd_tools.inspect_usd_stage(path)
    if mesh_name:
        matched = [
            prim
            for prim in stage.get("prims", [])
            if prim.get("name") == mesh_name or str(prim.get("path", "")).endswith("/" + mesh_name)
        ]
        stage = dict(stage)
        stage["mesh_filter"] = mesh_name
        stage["matched_prims"] = matched
    return stage


def _run_inspect(args: argparse.Namespace) -> tuple[int, dict[str, Any], str]:
    from . import inspect as inspect_mod
    from . import usd_tools

    path = _require_file(args.file)
    ext = _ext(path)
    kind: str
    usd_stage: dict[str, Any] | None = None
    loaded: dict[str, Any] | None = None
    scene_report: dict[str, Any] | None = None
    mesh_report: dict[str, Any] | None = None
    use_stage = ext in _USD_EXTS and (bool(args.usd_stage) or usd_tools.is_usd_python_available())

    if _is_scene_ir(path):
        loaded = _load_scene_ir(path)
        kind = "scene_ir"
    elif use_stage:
        try:
            usd_stage = _inspect_usd(path, args.mesh)
            kind = "usd_stage"
        except Exception:
            if args.usd_stage and not usd_tools.is_usd_python_available():
                loaded = _import_external(path)
                kind = "asset"
            elif args.usd_stage:
                raise
            else:
                loaded = _import_external(path)
                kind = "asset"
        else:
            # Grounding and intersections need the meshes in the live scene.
            if args.spatial:
                loaded = _import_external(path)
    else:
        loaded = _import_external(path)
        kind = "asset"

    if kind != "usd_stage":
        if args.mesh:
            mesh_report = inspect_mod.inspect_mesh_geometry(args.mesh)
        else:
            scene_report = inspect_mod.inspect_scene()
    elif loaded is not None and args.mesh:
        mesh_report = inspect_mod.inspect_mesh_geometry(args.mesh)

    spatial = _spatial_report(0.0) if args.spatial and loaded is not None else None
    if kind == "scene_ir" and isinstance(loaded, dict):
        summary = {
            "name": loaded.get("name"),
            "object_count": loaded.get("object_count"),
            "objects": loaded.get("objects_created"),
        }
    elif isinstance(loaded, dict):
        summary = {
            "imported_count": loaded.get("imported_count"),
            "objects": [item.get("name") for item in loaded.get("imported_objects", [])],
        }
    elif isinstance(usd_stage, dict):
        summary = {
            "prim_count": usd_stage.get("prim_count"),
            "mesh_count": usd_stage.get("mesh_count"),
            "default_prim": usd_stage.get("default_prim"),
        }
    else:
        summary = {}

    payload = {
        "ok": True,
        "command": "inspect",
        "exit_code": 0,
        "scene": path,
        "kind": kind,
        "summary": summary,
        "usd": usd_stage,
        "scene_report": scene_report,
        "mesh": mesh_report,
        "spatial": spatial,
    }
    count = summary.get("object_count", summary.get("imported_count", summary.get("prim_count")))
    human = f"blinder inspect: kind={kind} count={count} mesh={args.mesh or '-'} spatial={bool(spatial)} path={path}"
    return 0, payload, human


def inspect_main(argv: list[str]) -> int:
    """Entry point for ``blinder -c inspect``."""
    parser = _build_inspect_parser()
    return _finish("inspect", argv, parser, _run_inspect)


def _build_report_parser() -> _CLIParser:
    from .lighting import LIGHTING_PRESETS
    from .qa import QA_PRESETS

    parser = _CLIParser(
        prog="blinder -c report",
        description="Write a self-contained HTML visual QA and lookdev report for a scene or asset.",
    )
    parser.add_argument("asset", help="Path to a .blinder.json scene or a 3D asset (.glb, .gltf, .usd, .usda, .usdc, .usdz).")
    parser.add_argument("-o", "--output", required=True, help="Output HTML report path.")
    parser.add_argument("--title", default=None, help="Report title. Defaults to the scene name.")
    parser.add_argument(
        "--qa-preset",
        default="game_realtime",
        choices=sorted(QA_PRESETS),
        help="QA preset (default: game_realtime).",
    )
    parser.add_argument(
        "--delivery-profile",
        default=None,
        type=_parse_delivery_profile,
        metavar="PROFILE",
        help=_delivery_profile_help(),
    )
    parser.add_argument(
        "--resolution",
        type=_parse_resolution,
        default=(256, 256),
        help="WxH render resolution (default: 256x256).",
    )
    parser.add_argument("--samples", type=int, default=8, help="Cycles samples (default: 8).")
    parser.add_argument("--turntable-frames", type=int, default=6, help="Turntable frame count (default: 6).")
    parser.add_argument("--no-turntable", action="store_true", help="Skip the turntable strip.")
    parser.add_argument("--no-diagnostics", action="store_true", help="Skip clay, face, UV, and object-id renders.")
    parser.add_argument(
        "--lighting",
        default=None,
        choices=sorted(LIGHTING_PRESETS),
        help="Optional lighting preset applied to beauty and turntable renders.",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Exit 1 when QA fails or spatial checks find intersections, floating, or sinking.",
    )
    parser.add_argument("--json", action="store_true", help="Emit a single JSON object on stdout.")
    return parser


def _run_report(args: argparse.Namespace) -> tuple[int, dict[str, Any], str]:
    from .report import generate_qa_report

    path = _require_file(args.asset)
    if args.samples < 1 or args.samples > 4096:
        raise ValueError("--samples must be an integer in [1, 4096]")
    if args.turntable_frames < 1:
        raise ValueError("--turntable-frames must be >= 1")
    if not args.output:
        raise ValueError("--output is required")

    if _is_scene_ir(path):
        _load_scene_ir(path)
        source_kind = "scene_ir"
    else:
        _import_external(path)
        source_kind = "asset"

    report = generate_qa_report(
        args.output,
        title=args.title,
        qa_preset=args.qa_preset,
        resolution=(int(args.resolution[0]), int(args.resolution[1])),
        samples=int(args.samples),
        include_turntable=not bool(args.no_turntable),
        turntable_frames=int(args.turntable_frames),
        include_diagnostics=not bool(args.no_diagnostics),
        lighting_preset=args.lighting,
        create_dirs=True,
    )
    spatial_ok = (not bool(report.get("has_intersections"))) and bool(report.get("all_grounded"))
    passed = bool(report.get("qa_passed")) and spatial_ok
    delivery_profile = getattr(args, "delivery_profile", None)
    delivery_report = None
    if delivery_profile:
        delivery_report = _run_delivery_profile_check(path, delivery_profile, kind=source_kind)
        passed = passed and _profile_report_passed(delivery_report)
    exit_code = 1 if (args.strict and not passed) else 0
    payload = {
        "ok": exit_code == 0,
        "command": "report",
        "exit_code": exit_code,
        "scene": path,
        "source_kind": source_kind,
        "passed": passed,
        "strict": bool(args.strict),
        "report": report,
    }
    human = (
        f"blinder report: passed={passed} preset={args.qa_preset} "
        f"images={report.get('image_count')} bytes={report.get('bytes')} path={report.get('filepath')}"
    )
    payload, human, passed = _attach_delivery_profile(
        payload,
        human,
        profile=delivery_profile,
        report=delivery_report,
        passed=passed,
    )
    payload["ok"] = exit_code == 0
    payload["passed"] = passed
    return exit_code, payload, human


def report_main(argv: list[str]) -> int:
    """Entry point for ``blinder -c report``."""
    parser = _build_report_parser()
    return _finish("report", argv, parser, _run_report)
