#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Package a portable Blinder install directory into a self-contained relocatable release tarball.

Handles Linux (`linux-x64` / `linux-arm64`) and macOS (`macos-arm64`) as
first-class relocatable targets:
  1. Stages the portable `ninja install` tree (`blinder`, `resources/`, `license/`).
  2. Bundles an embedded Python 3.x standard library + `numpy` under `<bundle>/resources/python/`
     so Blinder automatically sets `PYTHONHOME` to the bundle with zero host Python requirement.
  3. Recursively bundles non-system shared libraries into `<bundle>/lib/` and rewrites
     `$ORIGIN` (Linux via `patchelf`) or `@rpath` / `@executable_path` + ad-hoc codesign
     (macOS via `install_name_tool` + `codesign`) so `./blinder` runs with zero
     `LD_LIBRARY_PATH` / `DYLD_LIBRARY_PATH`.
     Optional Developer ID signing and notarization run only when
     `BLINDER_MACOS_SIGN_IDENTITY` (and notary credentials) are set. The default
     remains ad-hoc signed / not Developer ID signed. Linux packaging never
     requires those variables.
  4. Adds `INSTALL.md`, `print-mcp-config.sh`, and (when present) `agent-kit/SKILL.md`
     plus starter `.blinder.json` templates, and bundles `scripts/blinder_client/`
     as `<staging>/sdk/blinder_client/` for one-step Cursor / Claude / Codex setup.
  5. Optionally strips local symbols (`--strip-binaries`) and prunes GUI-only
     datafiles, presets, and add-ons that headless Blinder never loads
     (`--prune-gui-scripts`, on by default). `addons_core/bl_pkg` is removed only
     when startup scripts do not import it.
  6. Self-verifies the staged bundle inside a clean stripped environment (`env -i`) before
     emitting `<name>.tar.gz`, `<name>.tar.gz.sha256`, and an optional `--report-json`
     size breakdown.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

# Core OS / ABI-locked Linux shared libraries that MUST come from the host OS.
_LINUX_SYSTEM_LIB_PREFIXES = (
    "linux-vdso.so",
    "ld-linux",
    "libc.so",
    "libm.so",
    "libmvec.so",
    "libdl.so",
    "librt.so",
    "libpthread.so",
    "libresolv.so",
    "libutil.so",
    "libanl.so",
    "libnsl.so",
    "libnss_",
    "libcrypt.so",
    "libgcc_s.so",
    "libstdc++.so",
    "libGL.so",
    "libGLX.so",
    "libGLdispatch.so",
    "libEGL.so",
    "libOpenGL.so",
    "libGLU.so",
    "libglapi.so",
    # MaterialXRenderGlsl/Hw (1.39) links OpenGL::GL + X11::Xt. OpenSubdiv's
    # osdGPU library links the X extension set below. libosdGPU itself stays:
    # blinder, libusd_ms.so, and the pxr modules NEEDED it
    # (GLSLPatchShaderSource), so dropping it from the link line fails.
    # These come from the host
    # driver/display stack (Blinder's release checker treats them as external).
    # Ubuntu's libgl-dev does not install libopengl0, so headless CI often has
    # no libOpenGL.so.0 / libXt.so.6 even when the rest of the build succeeded.
    "libICE.so",
    "libSM.so",
    "libXt.so",
    "libX11",
    "libXxf86vm.so",
    "libXi.so",
    "libXrandr.so",
    "libXcursor.so",
    "libXinerama.so",
    "libXmu.so",
    "libxcb",
    "libXau.so",
    "libXdmcp.so",
    "libXext.so",
    "libXfixes.so",
    "libXrender.so",
    "libxkbcommon.so",
    "libdrm.so",
    "libgbm.so",
    "libwayland-",
    "libuuid.so",
    "libze_loader.so",
    "libbsd.so",
    # GPU driver / ICD runtimes. Optional device plugins (OIDN CUDA/HIP/SYCL,
    # Embree SYCL, HIPRT) DT_NEED these, but they are supplied by the host
    # driver and are dlopen'd only when that device is used. Copying them into
    # the bundle would pin a driver that does not match the user's GPU, and
    # headless CI images do not have them installed (ldd reports "not found").
    "libcuda.so",
    "libnvidia-ml.so",
    "libnvidia-ptxjitcompiler.so",
    "libnvidia-nvvm.so",
    "libnvcuvid.so",
    "libnvidia-encode.so",
    "libcudadebugger.so",
    "libamdhip64.so",
    "libhiprtc.so",
    "libamd_comgr.so",
    "libhsa-runtime64.so",
    "libhsakmt.so",
    "librocprofiler-register.so",
    "libdrm_amdgpu.so",
    "libdrm_radeon.so",
    "librocm_smi64.so",
    "libOpenCL.so",
    "libze_intel_gpu.so",
    "libigdgmm.so",
)

# Device plugins that OIDN / Embree / HIPRT dlopen. A missing dependency here
# disables that GPU device; it must not abort packaging of the CPU build.
_OPTIONAL_GPU_PLUGIN_PREFIXES = (
    "libOpenImageDenoise_device_cuda",
    "libOpenImageDenoise_device_hip",
    "libOpenImageDenoise_device_sycl",
    "libembree4_sycl",
    "libembree_rthwif",
    "libsycl",
    "libur_",
    "libpi_",
    "libhiprt",
)

# Headless Blinder never reads these GUI-only payloads. Paths are relative to
# the resource directory (for example `resources/datafiles/icons`).
# `datafiles/assets/nodes` is the geometry-node essentials bundle. The agent
# shades with mesh data, not OBJECT_OT_shade_smooth_by_angle, and does not add
# empty hair. The CJK face is a fallback for CJK code points; Latin text uses
# Inter.woff2. `datafiles/studiolights` stays in the bundle: lookdev HDRIs,
# matcaps, and studio lights are loaded from world/, matcap/, and studio/.
_GUI_PRUNE_REL_PATHS = (
    "datafiles/icons",
    "datafiles/locale",
    "datafiles/assets/brushes",
    "datafiles/assets/nodes",
    "datafiles/fonts/Noto Sans CJK Regular.woff2",
    "scripts/presets/interface_theme",
    "scripts/presets/keyconfig",
    "scripts/addons_core/ui_translate",
    "scripts/addons_core/pose_library",
    "scripts/addons_core/viewport_vr_preview",
    "scripts/addons_core/copy_global_transform",
)
_OPENEXR_MAGIC = b"\x76\x2f\x31\x01"
_GIT_LFS_POINTER_PREFIX = b"version https://git-lfs.github.com/spec/v1"
# Same names the packaging workflows require after a relocatable bundle is built.
_STUDIOLIGHT_WORLD_HDRIS = (
    "city",
    "courtyard",
    "forest",
    "interior",
    "night",
    "studio",
    "sunrise",
    "sunset",
)
_STUDIOLIGHT_STUDIO_LIGHTS = ("basic", "outdoor", "paint", "rim", "studio")
_BL_PKG_REL_PATH = "scripts/addons_core/bl_pkg"
_VERSION_DIR_RE = re.compile(r"^resources$")
# Relocatable release slugs. linux-arm64 is a first-class packaging target
# even when a given CI runner is x86_64 and cannot emit that tarball.
SUPPORTED_PLATFORM_SLUGS = ("linux-x64", "linux-arm64", "macos-arm64")
_MACHO_MAGICS = (
    b"\xfe\xed\xfa\xce",
    b"\xfe\xed\xfa\xcf",
    b"\xce\xfa\xed\xfe",
    b"\xcf\xfa\xed\xfe",
    b"\xca\xfe\xba\xbe",
    b"\xbe\xba\xfe\xca",
)
_STARTUP_IMPORT_RE_CACHE: dict[str, re.Pattern[str]] = {}
_STARTUP_STDERR_PROBLEM_RE = re.compile(
    r"(traceback|modulenotfounderror|importerror|\berror\b|\bwarning\b|was not found|internal error)",
    re.IGNORECASE,
)

_PYTHON_PRUNE_DIRS = frozenset(
    {
        "__pycache__",
        "test",
        "tests",
        "idlelib",
        "tkinter",
        "turtledemo",
        "ensurepip",
        "lib2to3",
        "pydoc_data",
        "venv",
    }
)
# Site-packages the agent does not import. numpy, MaterialX, zstandard, and
# the pxr core stay. Keep certifi: bpy_interface.cc sets SSL_CERT_FILE to
# site-packages/certifi/cacert.pem, and provider subprocesses inherit it.
# Drop the rest of the requests stack (requests, urllib3, idna, charset_normalizer).
_UNUSED_SITE_NAMES = frozenset(
    {
        "Cython",
        "cython.py",
        "pyximport",
        "pip",
        "setuptools",
        "pkg_resources",
        "_distutils_hack",
        "distutils-precedence.pth",
        "docutils",
        "requests",
        "urllib3",
        "idna",
        "charset_normalizer",
        "PyOpenColorIO",
        "OpenImageIO",
    }
)
_UNUSED_SITE_PREFIXES = (
    "pip-",
    "setuptools-",
    "Cython-",
    "docutils-",
    "requests-",
    "urllib3-",
    "idna-",
    "charset_normalizer-",
    "OpenEXR",
)


def _run(cmd: list[str], *, env: dict[str, str] | None = None, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, env=env, text=True, capture_output=True, check=check)


def _detect_platform_slug() -> str:
    sys_name = platform.system().lower()
    arch = platform.machine().lower()
    if arch in ("x86_64", "amd64"):
        arch_slug = "x64"
    elif arch in ("aarch64", "arm64"):
        arch_slug = "arm64"
    else:
        arch_slug = arch
    if sys_name == "darwin":
        return f"macos-{arch_slug}"
    return f"{sys_name}-{arch_slug}"


def normalize_platform_slug(slug: str) -> str:
    """Return a supported relocatable platform slug or raise ``ValueError``."""
    value = slug.strip().lower()
    aliases = {
        "linux-x86_64": "linux-x64",
        "linux-amd64": "linux-x64",
        "linux-aarch64": "linux-arm64",
        "macos-aarch64": "macos-arm64",
        "darwin-arm64": "macos-arm64",
        "darwin-aarch64": "macos-arm64",
    }
    value = aliases.get(value, value)
    if value not in SUPPORTED_PLATFORM_SLUGS:
        supported = ", ".join(SUPPORTED_PLATFORM_SLUGS)
        raise ValueError(f"unsupported platform slug {slug!r}; expected one of {supported}")
    return value


def _detect_blinder_version(blinder_bin: Path, extra_lib_dirs: list[Path]) -> tuple[str, str]:
    env = os.environ.copy()
    if extra_lib_dirs and platform.system() == "Linux":
        prev = env.get("LD_LIBRARY_PATH", "")
        env["LD_LIBRARY_PATH"] = ":".join([str(p) for p in extra_lib_dirs] + ([prev] if prev else []))
    proc = _run([str(blinder_bin), "--version"], env=env)
    m = re.search(r"Blinder\s+(\d+\.\d+\.\d+)", proc.stdout)
    if not m:
        raise RuntimeError(f"Could not parse Blinder version from --version output:\n{proc.stdout}")
    full_ver = m.group(1)
    major_minor = ".".join(full_ver.split(".")[:2])
    return full_ver, major_minor


def _ignore_junk(_src: str, names: list[str]) -> set[str]:
    return {n for n in names if n == "__pycache__" or n.endswith((".pyc", ".pyo"))}


def _drop_static_libpython(py_root: Path) -> int:
    """Remove static ``libpython3*.a`` archives from the embedded prefix.

    The precompiled prefix ships ``lib/libpython3.13.a`` (about 84 MiB) and a
    second copy under ``lib/python3.13/config-*/``. Blinder and the
    ``python3.13`` executable are already linked; the dynamic loader never
    opens a static archive. Shared libraries (``libpython3*.so*`` /
    ``libpython3*.dylib``) stay.
    """
    lib_dir = py_root / "lib"
    if not lib_dir.is_dir():
        return 0
    removed = 0
    for archive in sorted(lib_dir.rglob("libpython3*.a")):
        if not archive.is_file():
            continue
        size = archive.stat().st_size
        archive.unlink()
        removed += size
        print(f"      Dropped static library {archive.relative_to(py_root)} ({size} bytes)")
    if removed:
        print(f"      Dropped {removed} bytes of static libpython")
    return removed


def _bundle_python(
    bundle_dir: Path,
    resource_dir: str,
    python_bin: str,
) -> Path:
    """Ensure `<bundle>/<resource_dir>/python/` holds Python stdlib + lib-dynload + numpy.

    The portable install directory is ``resources``, not the Blinder version
    (``5.3``). A preinstalled embedded interpreter there already includes numpy.
    """
    py_root = bundle_dir / resource_dir / "python"
    existing_py_libs = list((py_root / "lib").glob("python3.*")) if (py_root / "lib").is_dir() else []
    if existing_py_libs and (existing_py_libs[0] / "os.py").is_file():
        print(f"      Using pre-installed embedded Python at {existing_py_libs[0]}")
        _drop_static_libpython(py_root)
        prune_unused_python(py_root)
        sitecustomize = existing_py_libs[0] / "sitecustomize.py"
        # The native install's site hook sets relocatable MaterialX paths for
        # OpenUSD. A second hook in the stdlib would shadow that module.
        if not sitecustomize.exists() and not (existing_py_libs[0] / "site-packages/sitecustomize.py").is_file():
            sitecustomize.write_text(
                "import os, site\n"
                "_sp = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'site-packages')\n"
                "if os.path.isdir(_sp):\n"
                "    site.addsitedir(_sp)\n",
                encoding="utf-8",
            )
        return py_root

    try:
        probe = _run(
            [
                python_bin,
                "-c",
                (
                    "import json, os, sys, sysconfig, numpy\n"
                    "info = {\n"
                    "  'ver': f'{sys.version_info.major}.{sys.version_info.minor}',\n"
                    "  'stdlib': sysconfig.get_path('stdlib'),\n"
                    "  'platstdlib': sysconfig.get_path('platstdlib'),\n"
                    "  'numpy_dir': os.path.dirname(numpy.__file__),\n"
                    "  'numpy_parent': os.path.dirname(os.path.dirname(numpy.__file__)),\n"
                    "}\n"
                    "try:\n"
                    "  import certifi\n"
                    "  info['certifi_dir'] = os.path.dirname(certifi.__file__)\n"
                    "except Exception:\n"
                    "  info['certifi_dir'] = None\n"
                    "print(json.dumps(info))\n"
                ),
            ]
        )
    except subprocess.CalledProcessError as exc:
        detail = (exc.stderr or exc.stdout or "").strip()
        raise RuntimeError(
            f"{python_bin} could not import numpy for {py_root}. "
            "The portable install should already contain resources/python.\n"
            f"{detail}"
        ) from exc
    import json

    info = json.loads(probe.stdout.strip())
    py_ver = info["ver"]
    stdlib_src = Path(info["stdlib"])
    platstdlib_src = Path(info["platstdlib"])
    numpy_src = Path(info["numpy_dir"])

    py_root = bundle_dir / resource_dir / "python"
    py_lib_dst = py_root / "lib" / f"python{py_ver}"
    if py_lib_dst.exists():
        shutil.rmtree(py_lib_dst)
    py_lib_dst.mkdir(parents=True, exist_ok=True)

    def ignore_stdlib(src: str, names: list[str]) -> set[str]:
        rel = Path(src).relative_to(stdlib_src) if Path(src).is_relative_to(stdlib_src) else Path(".")
        ignored = {n for n in names if n == "__pycache__" or n.endswith((".pyc", ".pyo"))}
        if rel == Path("."):
            ignored |= {n for n in names if n in _PYTHON_PRUNE_DIRS or n.startswith("config-")}
            ignored |= {n for n in names if n in ("site-packages", "dist-packages")}
        return ignored

    shutil.copytree(stdlib_src, py_lib_dst, symlinks=False, dirs_exist_ok=True, ignore=ignore_stdlib)

    # Copy lib-dynload if platstdlib differs from stdlib.
    dynload_src = platstdlib_src / "lib-dynload"
    dynload_dst = py_lib_dst / "lib-dynload"
    if dynload_src.is_dir() and not dynload_dst.exists():
        shutil.copytree(dynload_src, dynload_dst, symlinks=False, ignore=_ignore_junk)

    # Copy numpy (and any numpy.libs wheel auditwheel directory if present) into site-packages.
    site_dst = py_lib_dst / "site-packages"
    site_dst.mkdir(parents=True, exist_ok=True)
    shutil.copytree(
        numpy_src,
        site_dst / "numpy",
        symlinks=False,
        ignore=lambda s, ns: {
            n
            for n in ns
            if n in ("__pycache__", "tests", "testing") or n.endswith((".pyc", ".pyo", ".a"))
        },
    )
    numpy_parent = Path(info["numpy_parent"])
    for extra_dir in numpy_parent.glob("numpy*.libs"):
        if extra_dir.is_dir():
            shutil.copytree(extra_dir, site_dst / extra_dir.name, symlinks=False, ignore=_ignore_junk)

    # Debian/Ubuntu Python's site.py searches `dist-packages` instead of `site-packages`.
    # Adding a minimal `sitecustomize.py` guarantees `site-packages` is registered on all platforms.
    sitecustomize = py_lib_dst / "sitecustomize.py"
    sitecustomize.write_text(
        "import os, site\n"
        "_sp = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'site-packages')\n"
        "if os.path.isdir(_sp):\n"
        "    site.addsitedir(_sp)\n",
        encoding="utf-8",
    )

    _drop_static_libpython(py_root)
    prune_unused_python(py_root)

    return py_root


def _remove_path(path: Path) -> int:
    if path.is_symlink():
        size = path.lstat().st_size
        path.unlink()
        return size
    if not path.exists():
        return 0
    size = _dir_size_bytes(path)
    if path.is_file():
        path.unlink()
    else:
        shutil.rmtree(path)
    return size


def prune_unused_python(py_root: Path) -> int:
    """Drop Python payload the headless agent does not import.

    Returns the number of bytes removed. Bytecode caches and the top-level
    stdlib prune dirs (including ensurepip) go first. Site-packages then lose
    the unused installers, PyOpenColorIO, the OpenImageIO and OpenEXR Python
    modules. Keep ``certifi`` (``cacert.pem`` is ``SSL_CERT_FILE``). Preserve
    the OpenUSD schema bindings: plugins and utilities load them transitively
    (for example, UsdUtils imports UsdUI).
    """
    removed = 0
    lib_root = py_root / "lib"
    if not lib_root.is_dir():
        return 0
    for stdlib in lib_root.glob("python3.*"):
        if not stdlib.is_dir():
            continue
        for dirpath, dirnames, filenames in os.walk(stdlib, topdown=True):
            current = Path(dirpath)
            drop_dirs = []
            for name in dirnames:
                if name == "__pycache__" or (current == stdlib and name in _PYTHON_PRUNE_DIRS):
                    drop_dirs.append(name)
            for name in drop_dirs:
                removed += _remove_path(current / name)
                dirnames.remove(name)
            for name in filenames:
                if name.endswith((".pyc", ".pyo")):
                    removed += _remove_path(current / name)
        site = stdlib / "site-packages"
        if not site.is_dir():
            continue
        for child in list(site.iterdir()):
            if child.name in _UNUSED_SITE_NAMES or child.name.startswith(_UNUSED_SITE_PREFIXES):
                removed += _remove_path(child)
    if removed:
        print(f"      Dropped {removed} bytes of unused Python payload")
    return removed


def _is_linux_system_lib(soname: str) -> bool:
    return any(soname.startswith(prefix) for prefix in _LINUX_SYSTEM_LIB_PREFIXES)


def _is_host_driver_lib(dep: str) -> bool:
    """True when `dep` is a host OS or GPU-driver library on Linux or macOS."""
    base = Path(dep).name
    for prefix in _LINUX_SYSTEM_LIB_PREFIXES:
        if base.startswith(prefix):
            return True
        if prefix.endswith(".so"):
            dylib_prefix = prefix[: -len(".so")] + ".dylib"
            if base.startswith(dylib_prefix):
                return True
    return False


def _is_optional_gpu_plugin(binary: Path) -> bool:
    name = binary.name
    return any(name.startswith(prefix) for prefix in _OPTIONAL_GPU_PLUGIN_PREFIXES)


# Host sonames already reported as missing, so packaging logs one line each.
_SKIPPED_HOST_LIBS: set[str] = set()


def _note_skipped_host_lib(soname: str, binary: Path) -> None:
    if soname in _SKIPPED_HOST_LIBS:
        return
    _SKIPPED_HOST_LIBS.add(soname)
    print(
        f"      Host library {soname} is not installed "
        f"(required by {binary.name}); leaving it unresolved (not bundled)"
    )


def _colocated_dependency(binary: Path, soname: str) -> Path | None:
    """Return a DT_NEEDED file that already sits next to `binary`.

    MaterialX's PyMaterialX modules link each other by filename
    (`PyMaterialXRender.cpython-313-x86_64-linux-gnu.so` and the rest of that
    directory). Harvest rewrites their RPATH to the shared-library folder, so
    `ldd` reports the sibling as "not found" even though the install tree
    already contains it. Only absolute owners are considered, so unit tests
    that pass relative fake paths cannot accidentally match the cwd.
    """
    if not binary.is_absolute():
        return None
    candidate = binary.parent / soname
    if candidate.is_file():
        return candidate
    return None


def _parse_ldd_output(stdout: str, binary: Path) -> list[tuple[str, Path]]:
    """Parse `ldd` stdout into (soname, resolved path) pairs.

    Host GL/X11/GPU-driver libraries and any unresolved dependency of an
    optional GPU device plugin are skipped. ldd reports those as "not found"
    on headless images (Ubuntu libgl-dev does not install libopengl0, and the
    NVIDIA/ROCm drivers are absent). A dependency that already lives in the
    same directory as `binary` is kept (it is part of the install tree, not a
    missing host library). Every other unresolved library is an error.
    """
    results: list[tuple[str, Path]] = []
    optional_owner = _is_optional_gpu_plugin(binary)
    for line in stdout.splitlines():
        line = line.strip()
        if "=>" not in line:
            continue
        left, right = line.split("=>", 1)
        soname = left.strip()
        right = right.strip()
        if right.startswith("not found"):
            colocated = _colocated_dependency(binary, soname)
            if colocated is not None:
                results.append((soname, colocated))
                continue
            if _is_linux_system_lib(soname) or optional_owner:
                _note_skipped_host_lib(soname, binary)
                continue
            raise RuntimeError(f"Unresolved shared library {soname!r} required by {binary}")
        path_str = right.split("(", 1)[0].strip()
        if path_str and os.path.isfile(path_str):
            results.append((soname, Path(path_str)))
    return results


def _parse_ldd(binary: Path, env: dict[str, str]) -> list[tuple[str, Path]]:
    proc = _run(["ldd", str(binary)], env=env, check=False)
    return _parse_ldd_output(proc.stdout, binary)


def _rel_origin_rpath(binary: Path, lib_dir: Path) -> str:
    rel = os.path.relpath(lib_dir, binary.parent)
    if rel == ".":
        return "$ORIGIN"
    return f"$ORIGIN/{rel}"


def _merge_linux_rpath(cur_rpath: str, target_rpath: str) -> str:
    """Keep relative rpaths, prepend `<bundle>/lib`, and include `$ORIGIN`.

    `$ORIGIN` is required so co-located Python extension modules (MaterialX
    PyMaterialX*.so siblings, and any pxr module that DT_NEEDs a neighbor)
    resolve under `env -i` with an empty `LD_LIBRARY_PATH`. Absolute rpaths
    are dropped because they point at the build machine.
    """
    parts = [p for p in cur_rpath.split(":") if p and not p.startswith("/")]
    if target_rpath not in parts:
        parts.insert(0, target_rpath)
    if "$ORIGIN" not in parts:
        insert_at = 1 if parts and parts[0] == target_rpath else 0
        parts.insert(insert_at, "$ORIGIN")
    return ":".join(parts)


def _ensure_writable(path: Path) -> None:
    mode = path.stat().st_mode
    if not (mode & stat.S_IWUSR):
        os.chmod(path, mode | stat.S_IWUSR)


def _dir_size_bytes(path: Path) -> int:
    total = 0
    if path.is_file() or path.is_symlink():
        return path.lstat().st_size
    for dirpath, _dirnames, filenames in os.walk(path):
        for fn in filenames:
            p = Path(dirpath) / fn
            try:
                total += p.lstat().st_size
            except OSError:
                pass
    return total


# OpenUSD uses PXR_MTLX_STDLIB_SEARCH_PATHS from the native site hook.
# MaterialX's Python helpers also look for libraries beside the bindings.
_DUPLICATE_MATERIALX_REL = "lib/usd/usdMtlx/resources/libraries"


def prune_duplicate_materialx(bundle_dir: Path, resource_dir: str) -> int:
    """Share one relocatable library tree between USD and the Python bindings."""
    kept = bundle_dir / "lib" / "materialx" / "libraries"
    if not (kept / "stdlib/stdlib_defs.mtlx").is_file():
        raise RuntimeError(
            f"refusing to package without the MaterialX stdlib that sitecustomize opens: {kept}"
        )
    removed = _remove_path(bundle_dir / _DUPLICATE_MATERIALX_REL)
    python_root = bundle_dir / resource_dir / "python"
    for module in python_root.glob("lib/python*/site-packages/MaterialX"):
        target = module / "libraries"
        removed += _remove_path(target)
        target.symlink_to(os.path.relpath(kept, module), target_is_directory=True)
    return removed


def _assert_studiolight_exrs_materialized(bundle_dir: Path, resource_dir: str) -> None:
    """Refuse a missing studiolights tree, Git LFS pointers, or non-OpenEXR payloads."""
    lights = bundle_dir / resource_dir / "datafiles" / "studiolights"
    if not lights.is_dir():
        raise RuntimeError(
            f"refusing to package without {lights}: lookdev HDRIs, matcaps, and studio lights are required"
        )
    required = [
        lights / "world" / "license.txt",
        lights / "matcap" / "license.txt",
        *(lights / "world" / f"{name}.exr" for name in _STUDIOLIGHT_WORLD_HDRIS),
        *(lights / "studio" / f"{name}.sl" for name in _STUDIOLIGHT_STUDIO_LIGHTS),
    ]
    missing = [path for path in required if not path.is_file()]
    matcap_dir = lights / "matcap"
    matcaps = sorted(matcap_dir.glob("*.exr")) if matcap_dir.is_dir() else []
    if not matcaps:
        missing.append(matcap_dir / "*.exr")
    if missing:
        raise RuntimeError(
            "refusing to package without required studiolights: "
            + ", ".join(str(path) for path in missing)
        )
    for path in sorted(lights.rglob("*.exr")):
        header = path.read_bytes()[:64]
        if header.startswith(_GIT_LFS_POINTER_PREFIX) or not header.startswith(_OPENEXR_MAGIC):
            raise RuntimeError(
                f"{path} is not a materialized OpenEXR file. "
                "Run `git lfs pull` to materialize Git LFS payloads before packaging."
            )


def _slim_headless_bundle(bundle_dir: Path, resource_dir: str) -> float:
    """Remove GUI-only datafiles (brushes, node assets, icons, the CJK font)."""
    _assert_studiolight_exrs_materialized(bundle_dir, resource_dir)
    prune_relpaths = [
        Path(resource_dir) / rel
        for rel in _GUI_PRUNE_REL_PATHS
        if rel.startswith("datafiles/")
    ]
    saved_bytes = 0
    for rel in prune_relpaths:
        target = bundle_dir / rel
        if target.exists():
            saved_bytes += _dir_size_bytes(target)
            if target.is_dir():
                shutil.rmtree(target)
            else:
                target.unlink()
    return saved_bytes / (1024 * 1024)


def _is_elf_shared_lib(path: Path) -> bool:
    name = path.name
    return name.endswith(".so") or ".so." in name


def _bundle_linux_libs(bundle_dir: Path, blinder_bin: Path, extra_lib_dirs: list[Path]) -> int:
    if shutil.which("patchelf") is None:
        raise RuntimeError("'patchelf' is required on Linux to rewrite RPATH for relocatable bundles")

    lib_dir = bundle_dir / "lib"
    lib_dir.mkdir(parents=True, exist_ok=True)
    lib_dir_real = lib_dir.resolve()

    ldd_env = os.environ.copy()
    search_dirs: list[str] = [str(lib_dir_real)]
    for p in extra_lib_dirs:
        if p.is_dir():
            search_dirs.append(str(p))
            for sub in sorted(p.glob("*/lib")):
                if sub.is_dir():
                    search_dirs.append(str(sub))
    if ldd_env.get("LD_LIBRARY_PATH"):
        search_dirs.append(ldd_env["LD_LIBRARY_PATH"])
    ldd_env["LD_LIBRARY_PATH"] = ":".join(search_dirs)

    # Seed scan queue with blinder binary + pre-installed lib/*.so* + all compiled Python/addon extensions.
    queue: list[Path] = [blinder_bin]
    for p in lib_dir.iterdir():
        if p.is_file() and not p.is_symlink() and _is_elf_shared_lib(p):
            queue.append(p)
    for ext in bundle_dir.rglob("*.so"):
        if ext.is_file() and not ext.is_symlink():
            queue.append(ext)

    scanned: set[Path] = set()
    bundled_sonames: dict[str, Path] = {}

    bundle_real = bundle_dir.resolve()
    while queue:
        cur = queue.pop(0)
        real_cur = cur.resolve()
        if real_cur in scanned:
            continue
        scanned.add(real_cur)

        for soname, resolved_path in _parse_ldd(real_cur, ldd_env):
            if _is_linux_system_lib(soname):
                continue
            real_dep = resolved_path.resolve()
            if real_dep.is_relative_to(bundle_real):
                queue.append(real_dep)
                continue
            dst = lib_dir / soname
            if soname not in bundled_sonames and not dst.exists():
                shutil.copy2(real_dep, dst)
                os.chmod(dst, 0o755)
                bundled_sonames[soname] = dst
                queue.append(dst)

    # Patch RPATH on main binary, all real libs in `<bundle>/lib`, and extension modules.
    _ensure_writable(blinder_bin)
    _run(["patchelf", "--set-rpath", "$ORIGIN/lib", str(blinder_bin)])

    total_libs = 0
    for dst in sorted(lib_dir.iterdir()):
        if not dst.is_file() or dst.is_symlink() or not _is_elf_shared_lib(dst):
            continue
        _ensure_writable(dst)
        _run(["patchelf", "--set-rpath", "$ORIGIN", str(dst)])
        total_libs += 1

    for ext in bundle_dir.rglob("*.so"):
        if not ext.is_file() or ext.is_symlink():
            continue
        if ext.resolve().parent == lib_dir_real:
            continue
        cur_rpath = _run(["patchelf", "--print-rpath", str(ext)], check=False).stdout.strip()
        target_rpath = _rel_origin_rpath(ext, lib_dir)
        merged = _merge_linux_rpath(cur_rpath, target_rpath)
        _ensure_writable(ext)
        _run(["patchelf", "--set-rpath", merged, str(ext)])

    return total_libs


_MACOS_OTOOL_ARCH_HEADER = re.compile(r".+\s+\(architecture\s+([^)]+)\):$")


def _select_macos_arch_lines(stdout: str, arch: str | None = None) -> list[str]:
    """Return the otool body lines for one Mach-O slice.

    Universal binaries print a `<path> (architecture <arch>):` header before
    each slice. Single-arch `otool -D` / `-L` / `-l` print only `<path>:` and
    keep the historical `lines[1:]` body.
    """
    lines = stdout.splitlines()
    sections: list[tuple[str, list[str]]] = []
    current_arch: str | None = None
    current_body: list[str] = []
    saw_arch_header = False
    for line in lines:
        match = _MACOS_OTOOL_ARCH_HEADER.match(line.rstrip())
        if match:
            if saw_arch_header and current_arch is not None:
                sections.append((current_arch, current_body))
            saw_arch_header = True
            current_arch = match.group(1)
            current_body = []
            continue
        if saw_arch_header:
            current_body.append(line)
    if saw_arch_header:
        if current_arch is not None:
            sections.append((current_arch, current_body))
        wanted = arch or platform.machine()
        for name, body in sections:
            if name == wanted:
                return body
        return sections[0][1] if sections else []
    return lines[1:]


def _macos_otool_id(binary: Path, arch: str | None = None) -> str | None:
    proc = _run(["otool", "-D", str(binary)], check=False)
    for line in _select_macos_arch_lines(proc.stdout, arch):
        stripped = line.strip()
        if stripped:
            return stripped
    return None


def _macos_otool_deps(binary: Path, arch: str | None = None) -> list[str]:
    own_id = _macos_otool_id(binary, arch=arch)
    proc = _run(["otool", "-L", str(binary)])
    deps: list[str] = []
    skipped_self = False
    for line in _select_macos_arch_lines(proc.stdout, arch):
        dep = line.strip().split(" (", 1)[0].strip()
        if not dep:
            continue
        # `otool -L` on a dylib/shared module prints its own LC_ID_DYLIB as the first entry.
        if not skipped_self and own_id and dep == own_id:
            skipped_self = True
            continue
        deps.append(dep)
    return deps


def _macos_otool_rpaths(binary: Path, arch: str | None = None) -> list[str]:
    proc = _run(["otool", "-l", str(binary)])
    rpaths: list[str] = []
    lines = _select_macos_arch_lines(proc.stdout, arch)
    for i, line in enumerate(lines):
        if "cmd LC_RPATH" in line:
            for j in range(i + 1, min(i + 6, len(lines))):
                m = re.match(r"\s*path\s+(.+?)\s+\(offset", lines[j])
                if m:
                    rpaths.append(m.group(1))
                    break
    return rpaths


def _macos_ensure_writable(path: Path) -> None:
    mode = path.stat().st_mode
    if not (mode & stat.S_IWUSR):
        os.chmod(path, mode | stat.S_IWUSR)


def _build_macos_lib_index(roots: list[Path]) -> dict[str, Path]:
    index: dict[str, Path] = {}
    for root in roots:
        if not root.is_dir():
            continue
        for dirpath, _dirnames, filenames in os.walk(root):
            for fn in filenames:
                if fn in index:
                    continue
                if fn.endswith((".dylib", ".so")) or ".dylib." in fn:
                    p = Path(dirpath) / fn
                    if p.is_file():
                        index[fn] = p
    return index


def _resolve_macos_dep(
    dep: str,
    owner: Path,
    blinder_bin: Path,
    rpaths: list[str],
    extra_lib_dirs: list[Path],
    lib_index: dict[str, Path],
) -> Path | None:
    if dep.startswith(("/System/Library/", "/usr/lib/")):
        return None
    if os.path.isabs(dep) and os.path.isfile(dep):
        return Path(dep)

    candidates: list[Path] = []
    if dep.startswith("@loader_path/"):
        candidates.append(owner.parent / dep[len("@loader_path/") :])
    elif dep.startswith("@executable_path/"):
        candidates.append(blinder_bin.parent / dep[len("@executable_path/") :])
    elif dep.startswith("@rpath/"):
        rel = dep[len("@rpath/") :]
        for rp in rpaths:
            if rp.startswith("@loader_path"):
                base = owner.parent / rp[len("@loader_path") :].lstrip("/")
            elif rp.startswith("@executable_path"):
                base = blinder_bin.parent / rp[len("@executable_path") :].lstrip("/")
            else:
                base = Path(rp)
            candidates.append(base / rel)
        candidates.append(owner.parent / rel)
        candidates.append(blinder_bin.parent / "lib" / rel)
        for d in extra_lib_dirs:
            candidates.append(d / rel)
            candidates.append(d / Path(rel).name)

    base_name = Path(dep).name
    candidates.append(owner.parent / base_name)
    candidates.append(blinder_bin.parent / "lib" / base_name)
    if base_name in lib_index:
        candidates.append(lib_index[base_name])

    for c in candidates:
        if c.is_file():
            return c
    # Same host driver / optional-plugin rule as Linux ldd: a missing NVIDIA,
    # ROCm, or OpenCL dylib must not fail the relocatable macOS bundle.
    if _is_host_driver_lib(dep) or _is_optional_gpu_plugin(owner):
        _note_skipped_host_lib(Path(dep).name, owner)
        return None
    # numba.np.ufunc.parallel imports omppool inside try/except ImportError and
    # falls back to the workqueue threading layer when libomp is absent.
    if (
        owner.name.startswith("omppool")
        and "numba/np/ufunc" in owner.as_posix()
        and Path(dep).name.startswith("libomp")
        and Path(dep).name.endswith(".dylib")
    ):
        _note_skipped_host_lib(Path(dep).name, owner)
        return None
    raise RuntimeError(f"Unresolved macOS dylib {dep!r} required by {owner}")


def _bundle_macos_libs(
    bundle_dir: Path,
    blinder_bin: Path,
    extra_lib_dirs: list[Path],
    *,
    strip_binaries: bool = False,
    strip_stats: dict[str, object] | None = None,
) -> int:
    lib_dir = bundle_dir / "lib"
    lib_dir.mkdir(parents=True, exist_ok=True)

    search_roots = [bundle_dir, *extra_lib_dirs, Path("/opt/homebrew/lib"), Path("/opt/homebrew/opt")]
    lib_index = _build_macos_lib_index(search_roots)

    queue: list[Path] = [blinder_bin]
    for pattern in ("*.so", "*.dylib"):
        for ext in bundle_dir.rglob(pattern):
            if ext.is_file() and not ext.is_symlink():
                queue.append(ext)

    scanned: set[Path] = set()
    bundled: dict[str, Path] = {}
    rewrites: list[tuple[Path, str, str]] = []
    rpath_users: set[Path] = {blinder_bin.resolve()}
    bundle_real = bundle_dir.resolve()
    lib_dir_real = lib_dir.resolve()

    while queue:
        cur = queue.pop(0)
        real_cur = cur.resolve()
        if real_cur in scanned:
            continue
        scanned.add(real_cur)

        rpaths = _macos_otool_rpaths(real_cur)
        for dep in _macos_otool_deps(real_cur):
            if dep.startswith(("/System/Library/", "/usr/lib/")):
                continue
            resolved = _resolve_macos_dep(dep, real_cur, blinder_bin, rpaths, extra_lib_dirs, lib_index)
            if resolved is None:
                continue
            real_dep = resolved.resolve()
            if real_dep == real_cur:
                continue
            if dep.startswith("@rpath/"):
                rpath_users.add(real_cur)
            if real_dep.is_relative_to(bundle_real):
                # If a bundled lib lives directly inside `<bundle>/lib`, keep it there;
                # normalize any absolute/non-@rpath reference to `@rpath/<name>`.
                if real_dep.parent == lib_dir_real:
                    dep_name = resolved.name
                    if dep != f"@rpath/{dep_name}":
                        rewrites.append((real_cur, dep, f"@rpath/{dep_name}"))
                        rpath_users.add(real_cur)
                queue.append(real_dep)
                continue
            dep_name = Path(dep).name
            dst = lib_dir / dep_name
            if dep_name not in bundled and not dst.exists():
                shutil.copy2(real_dep, dst)
                os.chmod(dst, 0o755)
                bundled[dep_name] = dst
                lib_index[dep_name] = dst
                queue.append(dst)
            rewrites.append((real_cur, dep, f"@rpath/{dep_name}"))
            rpath_users.add(real_cur)

    modified: set[Path] = set()

    def _strip_abs_rpaths(target: Path) -> None:
        for rp in _macos_otool_rpaths(target):
            if rp.startswith("/"):
                _macos_ensure_writable(target)
                _run(["install_name_tool", "-delete_rpath", rp, str(target)], check=False)
                modified.add(target)

    # Normalize install IDs and rpaths on all real dylibs in `<bundle>/lib`.
    for dst in sorted(lib_dir.iterdir()):
        if not dst.is_file() or dst.is_symlink():
            continue
        real_dst = dst.resolve()
        _strip_abs_rpaths(real_dst)
        cur_id = _macos_otool_id(real_dst)
        desired_id = f"@rpath/{dst.name}"
        if cur_id != desired_id:
            _macos_ensure_writable(real_dst)
            _run(["install_name_tool", "-id", desired_id, str(real_dst)])
            modified.add(real_dst)
        if "@loader_path" not in _macos_otool_rpaths(real_dst):
            _macos_ensure_writable(real_dst)
            _run(["install_name_tool", "-add_rpath", "@loader_path", str(real_dst)], check=False)
            modified.add(real_dst)

    blinder_real = blinder_bin.resolve()
    _strip_abs_rpaths(blinder_real)
    if "@executable_path/lib" not in _macos_otool_rpaths(blinder_real):
        _macos_ensure_writable(blinder_real)
        _run(["install_name_tool", "-add_rpath", "@executable_path/lib", str(blinder_real)], check=False)
        modified.add(blinder_real)

    for target, old_dep, new_dep in rewrites:
        if old_dep != new_dep:
            _macos_ensure_writable(target)
            _run(["install_name_tool", "-change", old_dep, new_dep, str(target)])
            modified.add(target)

    for target in sorted(rpath_users):
        if target == blinder_real or target.parent == lib_dir_real:
            continue
        _strip_abs_rpaths(target)
        rel = os.path.relpath(lib_dir_real, target.parent)
        rp = f"@loader_path/{rel}" if rel != "." else "@loader_path"
        if rp not in _macos_otool_rpaths(target):
            _macos_ensure_writable(target)
            _run(["install_name_tool", "-add_rpath", rp, str(target)], check=False)
            modified.add(target)

    # Strip local symbols before ad-hoc codesign. `strip -x` invalidates an
    # existing signature, so every stripped file is added to the codesign set.
    # Non-strippable binaries are ignored.
    if strip_binaries:
        strip_macos_binaries(bundle_dir, blinder_bin, modified, strip_stats)

    # Ad-hoc codesign all modified Mach-O binaries so Apple Silicon AMFI allows execution.
    for path in sorted(modified):
        if path.is_file() and not path.is_symlink():
            _macos_ensure_writable(path)
            _run(["codesign", "--force", "--sign", "-", str(path)])

    total_lib_files = sum(1 for p in lib_dir.iterdir() if p.is_file() and not p.is_symlink())
    return total_lib_files


def _resolve_agent_kit_dir(explicit: str | None) -> Path | None:
    """Locate the Blinder Agent Kit directory to bundle, if one is available.

    An explicit ``--agent-kit-dir`` must exist. Otherwise the kit is auto-detected
    next to the repository root as ``scripts/blinder_agent_kit``.
    """
    if explicit is not None and str(explicit).strip():
        path = Path(explicit).expanduser().resolve()
        if not path.is_dir():
            raise FileNotFoundError(f"Agent kit directory not found: {path}")
        return path
    auto = Path(__file__).resolve().parents[2] / "scripts" / "blinder_agent_kit"
    if auto.is_dir():
        return auto
    return None


def _resolve_client_sdk_dir() -> Path | None:
    """Locate the zero-dependency ``blinder_client`` package, if the repo has one.

    Auto-detected next to the agent kit as ``<repo>/scripts/blinder_client``.
    """
    auto = Path(__file__).resolve().parents[2] / "scripts" / "blinder_client"
    if (auto / "__init__.py").is_file() and (auto / "blinder_client.py").is_file():
        return auto
    return None


def _bundle_client_sdk(bundle_dir: Path, sdk_dir: Path | None) -> bool:
    """Copy the external Python client into ``<staging>/sdk/blinder_client``."""
    if sdk_dir is None:
        return False
    dest_root = bundle_dir / "sdk"
    dest = dest_root / "blinder_client"
    if dest.exists():
        shutil.rmtree(dest)
    dest_root.mkdir(parents=True, exist_ok=True)
    shutil.copytree(sdk_dir, dest, symlinks=False, ignore=_ignore_junk)
    if not (dest / "blinder_client.py").is_file():
        raise FileNotFoundError(f"Client SDK at {sdk_dir} is missing blinder_client.py")
    return True


def _bundle_agent_kit(bundle_dir: Path, kit_dir: Path | None) -> bool:
    """Copy the agent kit into ``<staging>/agent-kit`` (SKILL.md + templates)."""
    if kit_dir is None:
        return False
    dest = bundle_dir / "agent-kit"
    if dest.exists():
        shutil.rmtree(dest)
    shutil.copytree(kit_dir, dest, symlinks=False, ignore=_ignore_junk)
    if not (dest / "SKILL.md").is_file():
        raise FileNotFoundError(f"Agent kit at {kit_dir} is missing SKILL.md")
    return True


def _agent_kit_install_section(included: bool) -> str:
    if not included:
        return ""
    return """
## 4. Blinder Agent Kit

This bundle includes `agent-kit/SKILL.md` for Cursor, Claude Code, and Codex.
Point the agent at that file after connecting with the compact `--no-python`
config in section 2. The guide covers typed discovery, optional trusted Python,
Scene IR revisions, reference measurements and their uncertainty, surface
production, host-configured providers, verified local delivery, and world path
budgets. It does not freeze a tool catalog: compact mode reads each operation
schema from `blinder_discover`.

Starter scenes live in `agent-kit/templates/`:

- `studio_prop.blinder.json` — ceramic and brushed-metal studio trophy lamp (`game_realtime`)
- `architectural_room.blinder.json` — sunlit gallery alcove (`web_gltf`)
- `hard_surface_console.blinder.json` — beveled sci-fi control console (`game_realtime`)
- `cad_bracket_lookdev.blinder.json` — Scene IR v1.1 CAD bracket with studio lookdev (`game_realtime`)
- `product_turntable_v1_1.blinder.json` — Scene IR v1.1 hero product with lookdev and DOF (`game_realtime`)

Load a template with `blinder_load_scene` (discover its arguments first).
Offline provider examples and the provider protocol are in `agent-kit/providers/`.
"""


def _client_sdk_install_section(included: bool, section_no: int) -> str:
    if not included:
        return ""
    return f"""
## {section_no}. Python Client SDK (`sdk/blinder_client`)

This bundle includes a zero-dependency Python client for `blinder -c serve`.
It does not import `blinder`. Point `PYTHONPATH` at the `sdk` directory (or copy
`sdk/blinder_client` onto your path):

```python
import sys
sys.path.insert(0, "sdk")
from blinder_client import BlinderClient

with BlinderClient("./blinder", transport="stdio", timeout=120, default_timeout=30) as client:
    print(client.ping())
    print(client.info()["blinder_version"])
```

`transport="unix"` launches a Unix-socket worker. `BlinderClient.connect_socket(path)`
attaches to one that is already running. Worker failures raise `BlinderClientError`
(`code`, `message`, `data`, `reports`).
"""


def _write_bundle_docs(
    bundle_dir: Path,
    version: str,
    plat_slug: str,
    *,
    include_agent_kit: bool = False,
    include_client_sdk: bool = False,
) -> None:
    mcp_args = [
        "-c",
        "mcp",
        "--compact",
        "--no-python",
        "--default-timeout",
        "60",
        "--max-objects",
        "5000",
    ]
    trusted_python = (
        "For a trusted agent, remove `--no-python` to allow arbitrary Python in the same process as the scene. "
        "In compact mode call `blinder_run_python` directly, not through `blinder_invoke`. "
        "Python can change files and the scene; an exception does not undo those edits. "
        "This is not a sandbox: use a dedicated workspace and trusted providers. "
        "BLINDER_NO_PYTHON set to 1, true, yes, or on disables Python even when the flag is omitted."
    )
    args_json = json.dumps(mcp_args)
    claude_flags = " ".join(mcp_args)
    placeholder = "/ABS/PATH/TO/blinder"
    install_md = f"""# Blinder {version} ({plat_slug}) — Quickstart

This relocatable headless **Blinder** build includes its own Python and
application libraries. No `LD_LIBRARY_PATH` or system Python is required.
On minimal Ubuntu systems install the host graphics runtimes first:
`sudo apt-get install libgl1 libegl1 libx11-6`. No display server is needed.
For the optional MaterialX `PyMaterialXRenderGlsl` binding on Ubuntu 24.04,
also install `libopengl0 libxt6t64`. GLSL source generation does not require
the renderer binding.

## 1. Verify Installation

```bash
./blinder --version
```

## 2. Connect to an AI Agent via MCP (`blinder -c mcp`)

Run `./print-mcp-config.sh` from this folder to print ready-to-paste MCP configs
with your exact absolute path, or copy one of the snippets below (replacing
`/ABS/PATH/TO/blinder` with the path to this folder's `blinder` binary).

The suggested server is compact and does not expose arbitrary Python.
`blinder_discover` returns operation names, keyword matches, or the typed
`inputSchema` for an exact name. `blinder_invoke` takes `operation` and
`arguments`. Omit `--compact` to advertise the full catalog directly.
`--default-timeout 60` limits each request to 60 seconds and `--max-objects 5000`
is a soft object budget. The server default for both is `0`, which disables that limit.

### Cursor (`.cursor/mcp.json`) / Claude Desktop (`claude_desktop_config.json`)

```json
{{
  "mcpServers": {{
    "blinder": {{
      "command": "{placeholder}",
      "args": {args_json}
    }}
  }}
}}
```

### Claude Code

```bash
claude mcp add blinder -- {placeholder} {claude_flags}
```

### Codex CLI (`~/.codex/config.toml`)

```toml
[mcp_servers.blinder]
command = "{placeholder}"
args = {args_json}
```

{trusted_python}

`--profile <name>` limits `tools/list` to `full`, `core`, `cad`, `character`,
`lookdev`, `game`, `video`, or a comma-separated union. `--strict-profile`
rejects `tools/call` outside that profile. `--compact-schemas` shortens listed
schemas.

Streamable HTTP mode:

```bash
./blinder -c mcp --transport http --host 127.0.0.1 --port 8765 --auth-token "$TOKEN"
```

POST JSON-RPC to `/mcp`. After `initialize`, send `Mcp-Session-Id`. When a
token is set, send `Authorization: Bearer`. `--profile` and `--compact` work
on HTTP the same way as stdio.

## 3. Run Headless Scripts or Persistent Worker

```bash
# One-shot procedural Python script
./blinder --python-expr "import blinder; c = blinder.create_cube('Box'); blinder.export_gltf('box.glb', targets=[c])"

# Persistent JSON-RPC 2.0 worker
./blinder -c serve --default-timeout 60 --max-objects 5000

# One-shot scene build, QA, render, and inspect (add --json for a single stdout JSON object)
./blinder -c build scene.blinder.json -o out.glb --profile gltf_glb --json
./blinder -c validate out.glb --preset web_gltf --strict --json
./blinder -c render out.glb -o preview.png --resolution 256x256 --json
./blinder -c inspect out.glb --spatial --json
./blinder -c report out.glb -o review.html --resolution 256x256 --json
```
""" + _agent_kit_install_section(include_agent_kit) + _client_sdk_install_section(
        include_client_sdk, 5 if include_agent_kit else 4
    )
    (bundle_dir / "INSTALL.md").write_text(install_md, encoding="utf-8")

    helper_sh = f"""#!/usr/bin/env sh
set -eu
DIR="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
BIN="$DIR/blinder"

cat <<EOF
=== Cursor (.cursor/mcp.json) / Claude Desktop ===
{{
  "mcpServers": {{
    "blinder": {{
      "command": "$BIN",
      "args": {args_json}
    }}
  }}
}}

=== Claude Code ===
claude mcp add blinder -- "$BIN" {claude_flags}

=== Codex CLI (~/.codex/config.toml) ===
[mcp_servers.blinder]
command = "$BIN"
args = {args_json}
EOF
cat <<'NOTE'

{trusted_python}

--profile <name> limits tools/list to full, core, cad, character, lookdev, game, video, or a comma-separated union. --strict-profile rejects tools/call outside that profile. --compact-schemas shortens listed schemas.

Streamable HTTP:
  ./blinder -c mcp --transport http --host 127.0.0.1 --port 8765 --auth-token "$TOKEN"
POST JSON-RPC to /mcp. After initialize, send Mcp-Session-Id. When a token is set, send Authorization: Bearer. --profile and --compact work on HTTP the same way as stdio.
NOTE
"""
    helper_path = bundle_dir / "print-mcp-config.sh"
    helper_path.write_text(helper_sh, encoding="utf-8")
    helper_path.chmod(helper_path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def _fmt_bytes(num_bytes: int) -> str:
    value = float(num_bytes)
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if value < 1024.0 or unit == "TiB":
            if unit == "B":
                return f"{int(value)} {unit}"
            return f"{value:.1f} {unit}"
        value /= 1024.0
    return f"{num_bytes} B"


def _version_dirs(bundle_dir: Path) -> list[Path]:
    if not bundle_dir.is_dir():
        return []
    return sorted(path for path in bundle_dir.iterdir() if path.is_dir() and _VERSION_DIR_RE.match(path.name))


def _resource_dir_name(bundle_dir: Path) -> str:
    """Name of the single portable resource directory (``resources``)."""
    roots = _version_dirs(bundle_dir)
    if len(roots) != 1:
        names = [path.name for path in roots]
        raise RuntimeError(f"expected one resources directory under {bundle_dir}, found {names}")
    return roots[0].name


def _tree_bytes(path: Path) -> int:
    if path.is_symlink():
        return 0
    if path.is_file():
        try:
            return path.stat().st_size
        except OSError:
            return 0
    total = 0
    for dirpath, _dirnames, filenames in os.walk(path, followlinks=False):
        for name in filenames:
            file_path = Path(dirpath) / name
            if file_path.is_symlink():
                continue
            try:
                total += file_path.stat().st_size
            except OSError:
                continue
    return total


def _startup_import_pattern(module_name: str) -> re.Pattern[str]:
    cached = _STARTUP_IMPORT_RE_CACHE.get(module_name)
    if cached is None:
        cached = re.compile(
            rf"^\s*(?:import\s+{re.escape(module_name)}\b|from\s+{re.escape(module_name)}(?:\s|\.))",
            re.MULTILINE,
        )
        _STARTUP_IMPORT_RE_CACHE[module_name] = cached
    return cached


def startup_imports_module(version_root: Path, module_name: str) -> bool:
    """Return True when a `scripts/startup` file imports `module_name`.

    Comments are ignored, so a prose mention of the module does not count.
    `scripts/modules` lazy imports (for example `addon_utils` loading `bl_pkg`
    only while refreshing extension manifests) are not startup imports. Agent
    builds skip enabling `bl_pkg` entirely.
    """
    startup = version_root / "scripts" / "startup"
    if not startup.is_dir():
        return False
    pattern = _startup_import_pattern(module_name)
    for py_file in startup.rglob("*.py"):
        if not py_file.is_file() or py_file.is_symlink():
            continue
        try:
            text = py_file.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        code = re.sub(r"(?m)#.*$", "", text)
        if pattern.search(code):
            return True
    return False


def gui_prune_relative_paths(version_root: Path) -> list[str]:
    """Relative paths under `version_root` that headless packaging may delete."""
    paths = list(_GUI_PRUNE_REL_PATHS)
    if startup_imports_module(version_root, "bl_pkg"):
        return paths
    paths.append(_BL_PKG_REL_PATH)
    return paths


def prune_gui_payload(bundle_dir: Path) -> tuple[list[str], int]:
    """Delete GUI-only payload. Returns `(relative_paths, bytes_removed)`."""
    pruned_paths: list[str] = []
    pruned_bytes = 0
    for version_root in _version_dirs(bundle_dir):
        for rel in gui_prune_relative_paths(version_root):
            target = version_root / rel
            if not target.exists() and not target.is_symlink():
                continue
            removed = _tree_bytes(target)
            if target.is_symlink() or target.is_file():
                target.unlink()
            else:
                shutil.rmtree(target)
            rel_out = f"{version_root.name}/{rel}"
            pruned_paths.append(rel_out)
            pruned_bytes += removed
    return pruned_paths, pruned_bytes


def _is_elf(path: Path) -> bool:
    try:
        with path.open("rb") as handle:
            return handle.read(4) == b"\x7fELF"
    except OSError:
        return False


def _rel_to_bundle(bundle_dir: Path, path: Path) -> str:
    try:
        return path.resolve().relative_to(bundle_dir.resolve()).as_posix()
    except ValueError:
        return path.name


def _try_strip(path: Path, flags: list[str]) -> tuple[bool, int]:
    """Run `strip` on one file. Failures leave packaging going and save nothing.

    A missing `strip` binary, a non-writable file, or a non-strippable payload
    returns `(False, 0)` instead of aborting the package.
    """
    if shutil.which("strip") is None or not path.is_file() or path.is_symlink():
        return False, 0
    try:
        _macos_ensure_writable(path)
        before = path.stat().st_size
    except OSError:
        return False, 0
    try:
        proc = _run(["strip", *flags, str(path)], check=False)
    except OSError:
        return False, 0
    if proc.returncode != 0:
        return False, 0
    try:
        after = path.stat().st_size
    except OSError:
        return True, 0
    return True, max(0, before - after)


def _iter_shared_libraries(bundle_dir: Path) -> list[Path]:
    found: list[Path] = []
    seen: set[tuple[int, int]] = set()
    for path in bundle_dir.rglob("*"):
        if not path.is_file() or path.is_symlink():
            continue
        name = path.name
        if not (name.endswith(".so") or ".so." in name or name.endswith(".dylib")):
            continue
        try:
            stat_result = path.stat()
        except OSError:
            continue
        key = (stat_result.st_dev, stat_result.st_ino)
        if key in seen:
            continue
        seen.add(key)
        found.append(path)
    return found


def strip_linux_bundle(
    bundle_dir: Path,
    blinder_bin: Path,
    strip_stats: dict[str, object],
    *,
    announce: bool = True,
) -> None:
    """`strip --strip-unneeded` shared ELF objects and the main executable.

    The executable falls back to `strip --strip-debug` when `--strip-unneeded`
    is refused. Missing `strip` or a non-strippable file is skipped.
    """
    files = strip_stats.setdefault("stripped_files", [])
    if not isinstance(files, list):
        raise TypeError("strip_stats['stripped_files'] must be a list")
    if shutil.which("strip") is None:
        strip_stats["strip_available"] = False
        if announce:
            print("      strip not found; skipping --strip-binaries")
        return
    strip_stats["strip_available"] = True
    saved_total = 0
    stripped = 0
    if blinder_bin.is_file() and not blinder_bin.is_symlink() and _is_elf(blinder_bin):
        ok, saved = _try_strip(blinder_bin, ["--strip-unneeded"])
        if not ok:
            ok, saved = _try_strip(blinder_bin, ["--strip-debug"])
        if ok:
            files.append(_rel_to_bundle(bundle_dir, blinder_bin))
            saved_total += saved
            stripped += 1
    for lib in _iter_shared_libraries(bundle_dir):
        if lib.resolve() == blinder_bin.resolve():
            continue
        if not _is_elf(lib):
            continue
        ok, saved = _try_strip(lib, ["--strip-unneeded"])
        if not ok:
            continue
        files.append(_rel_to_bundle(bundle_dir, lib))
        saved_total += saved
        stripped += 1
    previous = strip_stats.get("stripped_bytes_saved", 0)
    strip_stats["stripped_bytes_saved"] = int(previous) + saved_total
    if announce:
        print(f"      Stripped {stripped} ELF files, saved {_fmt_bytes(saved_total)}")


def strip_macos_binaries(
    bundle_dir: Path,
    blinder_bin: Path,
    pending_codesign: set[Path],
    strip_stats: dict[str, object] | None = None,
) -> None:
    """`strip -x` Mach-O binaries before the caller ad-hoc codesigns them."""
    if shutil.which("strip") is None:
        print("      strip not found; skipping --strip-binaries")
        if strip_stats is not None:
            strip_stats["strip_available"] = False
        return
    if strip_stats is not None:
        strip_stats["strip_available"] = True
    candidates: list[Path] = []
    if blinder_bin.is_file() and not blinder_bin.is_symlink():
        candidates.append(blinder_bin)
    candidates.extend(_iter_shared_libraries(bundle_dir))
    lib_dir = bundle_dir / "lib"
    if lib_dir.is_dir():
        for entry in lib_dir.iterdir():
            if entry.is_file() and not entry.is_symlink():
                candidates.append(entry)
    seen: set[tuple[int, int]] = set()
    files: list[str] = []
    if strip_stats is not None:
        current = strip_stats.setdefault("stripped_files", [])
        if isinstance(current, list):
            files = current
    saved_total = 0
    stripped = 0
    for path in candidates:
        try:
            stat_result = path.stat()
        except OSError:
            continue
        key = (stat_result.st_dev, stat_result.st_ino)
        if key in seen:
            continue
        seen.add(key)
        ok, saved = _try_strip(path, ["-x"])
        if not ok:
            continue
        pending_codesign.add(path.resolve())
        if strip_stats is not None:
            files.append(_rel_to_bundle(bundle_dir, path))
        saved_total += saved
        stripped += 1
    if strip_stats is not None:
        previous = strip_stats.get("stripped_bytes_saved", 0)
        strip_stats["stripped_bytes_saved"] = int(previous) + saved_total
    print(f"      Stripped {stripped} Mach-O files (-x), saved {_fmt_bytes(saved_total)}")


def directory_breakdown(bundle_dir: Path, total_bytes: int) -> tuple[list[dict[str, object]], list[dict[str, object]]]:
    """Depth-1 and depth-2 sizes plus the 20 largest files, paths relative to the bundle."""
    dir_sizes: dict[str, int] = {}
    files: list[tuple[str, int]] = []
    if bundle_dir.is_dir():
        for dirpath, _dirnames, filenames in os.walk(bundle_dir, followlinks=False):
            current = Path(dirpath)
            for name in filenames:
                file_path = current / name
                if file_path.is_symlink():
                    continue
                try:
                    size = file_path.stat().st_size
                except OSError:
                    continue
                rel_file = file_path.relative_to(bundle_dir).as_posix()
                files.append((rel_file, size))
                parts = Path(rel_file).parts
                # Root entries (the `blinder` executable) and real directories only.
                # A file that lives directly in a directory must not show up as its own directory.
                dir_sizes[parts[0]] = dir_sizes.get(parts[0], 0) + size
                if len(parts) >= 3:
                    child = f"{parts[0]}/{parts[1]}"
                    dir_sizes[child] = dir_sizes.get(child, 0) + size
    top_directories = [
        {
            "path": path,
            "bytes": size,
            "pct": round((100.0 * size / total_bytes), 2) if total_bytes else 0.0,
        }
        for path, size in sorted(dir_sizes.items(), key=lambda item: (-item[1], item[0]))
    ]
    largest_files = [
        {"path": path, "bytes": size}
        for path, size in sorted(files, key=lambda item: (-item[1], item[0]))[:20]
    ]
    return top_directories, largest_files


def build_size_report(
    bundle_dir: Path,
    *,
    tarball_bytes: int,
    pruned_paths: list[str],
    pruned_bytes: int,
    stripped_files: list[str],
    stripped_bytes_saved: int,
) -> dict[str, object]:
    total = _tree_bytes(bundle_dir)
    top_directories, largest_files = directory_breakdown(bundle_dir, total)
    if tarball_bytes > 0:
        ratio = round(total / tarball_bytes, 6)
    else:
        ratio = 0.0
    return {
        "total_uncompressed_bytes": total,
        "tarball_bytes": tarball_bytes,
        "compression_ratio": ratio,
        "pruned_paths": list(pruned_paths),
        "pruned_bytes": pruned_bytes,
        "stripped_files": list(stripped_files),
        "stripped_bytes_saved": stripped_bytes_saved,
        "top_directories": top_directories,
        "largest_files": largest_files,
    }


def _format_table(headers: tuple[str, ...], rows: list[tuple[str, ...]], *, right_align_from: int = 1) -> list[str]:
    widths = [len(header) for header in headers]
    for row in rows:
        for index, cell in enumerate(row):
            widths[index] = max(widths[index], len(cell))

    def emit(row: tuple[str, ...]) -> str:
        cells: list[str] = []
        for index, cell in enumerate(row):
            if index >= right_align_from:
                cells.append(cell.rjust(widths[index]))
            else:
                cells.append(cell.ljust(widths[index]))
        return "  ".join(cells)

    rule = "  ".join("-" * width for width in widths)
    return [emit(headers), rule, *[emit(row) for row in rows], rule]


def format_size_report(report: dict[str, object]) -> str:
    """Concise stdout table for a `build_size_report` payload."""
    total = int(report["total_uncompressed_bytes"])
    tarball = int(report["tarball_bytes"])
    ratio = float(report["compression_ratio"])
    pruned_paths = [str(path) for path in list(report["pruned_paths"])]
    stripped_files = list(report["stripped_files"])
    lines = [
        "Package size report",
        f"  uncompressed   {_fmt_bytes(total):>12}  ({total} bytes)",
        f"  tarball        {_fmt_bytes(tarball):>12}  ({tarball} bytes)",
        f"  compression    {ratio:>11.2f}x  (uncompressed / tarball)",
        f"  pruned         {_fmt_bytes(int(report['pruned_bytes'])):>12}  ({len(pruned_paths)} paths)",
        f"  strip saved    {_fmt_bytes(int(report['stripped_bytes_saved'])):>12}  ({len(stripped_files)} files)",
        "",
        "Top directories",
    ]
    top_directories = list(report["top_directories"])
    shown_dirs = top_directories[:15]
    dir_rows = [
        (str(entry["path"]), str(int(entry["bytes"])), f"{float(entry['pct']):.2f}%")
        for entry in shown_dirs
    ]
    lines.extend(_format_table(("path", "bytes", "pct"), dir_rows))
    if len(top_directories) > len(shown_dirs):
        lines.append(f"… {len(top_directories) - len(shown_dirs)} more directories in the JSON report")
    lines.extend(["", "Largest files"])
    file_rows = [(str(entry["path"]), str(int(entry["bytes"]))) for entry in list(report["largest_files"])]
    lines.extend(_format_table(("path", "bytes"), file_rows))
    if pruned_paths:
        lines.append("")
        lines.append("Pruned paths")
        for path in pruned_paths:
            lines.append(f"  {path}")
    return "\n".join(lines)


def _startup_stderr_problems(stderr: str) -> list[str]:
    problems: list[str] = []
    for line in stderr.splitlines():
        stripped = line.strip()
        if stripped and _STARTUP_STDERR_PROBLEM_RE.search(stripped):
            problems.append(stripped)
    return problems


def _self_verify_bundle(bundle_dir: Path, blinder_bin: Path) -> None:
    """Verify the bundle launches cleanly in a stripped environment with zero LD_LIBRARY_PATH."""
    clean_env = {
        "PATH": "/usr/bin:/bin",
        "HOME": "/tmp",
        # Verification imports the bundled stdlib. Without this, CPython writes
        # __pycache__ back into the tree that packaging just emptied.
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    if os.environ.get("BLINDER_DISABLE_GPU"):
        clean_env["BLINDER_DISABLE_GPU"] = os.environ["BLINDER_DISABLE_GPU"]
    ver_proc = _run([str(blinder_bin), "--version"], env=clean_env, check=False)
    ver_problems = _startup_stderr_problems(ver_proc.stderr)
    if ver_proc.returncode != 0 or "Blinder" not in ver_proc.stdout or ver_problems:
        raise RuntimeError(
            f"Unexpected --version result (rc={ver_proc.returncode}) in clean env:\n"
            f"STDOUT:\n{ver_proc.stdout}\nSTDERR:\n{ver_proc.stderr}"
        )

    check_code = (
        "import json, os, sys, blinder, numpy, ssl, sqlite3, bz2, lzma, blinder.mcp; "
        "from pxr import Usd, UsdGeom, UsdLux, UsdPhysics, UsdShade, UsdSkel, UsdUtils, UsdValidation; "
        "assert callable(UsdUtils.ComputeAllDependencies); "
        "registry = UsdValidation.ValidationRegistry(); "
        "assert 'usdGeomValidators:StageMetadataChecker' in "
        "{m.name for m in registry.GetAllValidatorMetadata() if not m.isSuite}; "
        "norm = float(numpy.linalg.norm([3.0, 4.0])); "
        "assert abs(norm - 5.0) < 1e-6; "
        "c = blinder.create_cube('VerifyBox'); "
        "bo = blinder.app.build_options; "
        "caps = blinder.probe_render_devices()['capabilities']; "
        "profs = blinder.list_export_profiles(); "
        "print('VERIFY_JSON:' + json.dumps({"
        "'prefix': os.path.realpath(sys.prefix), "
        "'numpy': os.path.realpath(numpy.__file__), "
        "'cube': c.name, "
        "'blinder_tools': len(blinder.mcp.MCP_TOOLS), "
        "'usd': bool(bo.usd), "
        "'opensubdiv': bool(getattr(bo, 'opensubdiv', False)), "
        "'embree': bool(caps.get('embree', False)), "
        "'oidn': bool(caps.get('openimagedenoise', False)), "
        "'draco': bool(profs['gltf_draco']['available'])"
        "}))"
    )
    py_proc = _run([str(blinder_bin), "--python-expr", check_code], env=clean_env, check=False)
    marker = "VERIFY_JSON:"
    parsed = None
    for line in py_proc.stdout.splitlines():
        if line.startswith(marker):
            import json

            parsed = json.loads(line[len(marker) :])
            break
    py_problems = _startup_stderr_problems(py_proc.stderr)
    if py_proc.returncode != 0 or parsed is None or py_problems:
        raise RuntimeError(
            f"Bundle Python self-verify failed (rc={py_proc.returncode}):\n"
            f"STDOUT:\n{py_proc.stdout}\nSTDERR:\n{py_proc.stderr}"
        )

    bundle_real = str(bundle_dir.resolve())
    if not parsed["prefix"].startswith(bundle_real):
        raise RuntimeError(f"Expected bundled sys.prefix under {bundle_real}, got {parsed['prefix']}")
    if not parsed["numpy"].startswith(bundle_real):
        raise RuntimeError(f"Expected bundled numpy under {bundle_real}, got {parsed['numpy']}")
    print(
        f"[OK] Clean-env self-verify passed (zero LD_LIBRARY_PATH): "
        f"prefix={parsed['prefix']}, numpy=OK, cube={parsed['cube']}, mcp_tools={parsed['blinder_tools']}, "
        f"usd={parsed['usd']}, draco={parsed['draco']}, embree={parsed['embree']}, "
        f"oidn={parsed['oidn']}, opensubdiv={parsed['opensubdiv']}"
    )


def macos_developer_id_identity() -> str:
    """Developer ID identity from the environment, or empty when signing is off."""
    return os.environ.get("BLINDER_MACOS_SIGN_IDENTITY", "").strip()


def macos_notary_credentials() -> dict[str, str] | None:
    """Return notarytool credentials when a complete set is present.

    Accepted sets:
      * ``BLINDER_MACOS_NOTARY_PROFILE`` (keychain profile name)
      * ``BLINDER_MACOS_NOTARY_APPLE_ID``, ``BLINDER_MACOS_NOTARY_TEAM_ID``,
        ``BLINDER_MACOS_NOTARY_PASSWORD``
      * ``BLINDER_MACOS_NOTARY_KEY``, ``BLINDER_MACOS_NOTARY_KEY_ID``,
        ``BLINDER_MACOS_NOTARY_ISSUER``
    Incomplete sets return ``None`` so packaging stays unsigned-by-notary
    unless the caller asked for Developer ID signing *and* supplied creds.
    """
    profile = os.environ.get("BLINDER_MACOS_NOTARY_PROFILE", "").strip()
    if profile:
        return {"mode": "profile", "profile": profile}
    apple_id = os.environ.get("BLINDER_MACOS_NOTARY_APPLE_ID", "").strip()
    team_id = os.environ.get("BLINDER_MACOS_NOTARY_TEAM_ID", "").strip()
    password = os.environ.get("BLINDER_MACOS_NOTARY_PASSWORD", "").strip()
    if apple_id and team_id and password:
        return {
            "mode": "apple-id",
            "apple_id": apple_id,
            "team_id": team_id,
            "password": password,
        }
    key = os.environ.get("BLINDER_MACOS_NOTARY_KEY", "").strip()
    key_id = os.environ.get("BLINDER_MACOS_NOTARY_KEY_ID", "").strip()
    issuer = os.environ.get("BLINDER_MACOS_NOTARY_ISSUER", "").strip()
    if key and key_id and issuer:
        return {"mode": "api-key", "key": key, "key_id": key_id, "issuer": issuer}
    return None


def _is_macho(path: Path) -> bool:
    try:
        with path.open("rb") as handle:
            magic = handle.read(4)
    except OSError:
        return False
    return magic in _MACHO_MAGICS


def _iter_macos_macho(bundle_dir: Path, blinder_bin: Path) -> list[Path]:
    found: list[Path] = []
    seen: set[tuple[int, int]] = set()
    candidates = [blinder_bin, *_iter_shared_libraries(bundle_dir)]
    lib_dir = bundle_dir / "lib"
    if lib_dir.is_dir():
        candidates.extend(path for path in lib_dir.iterdir() if path.is_file() and not path.is_symlink())
    for path in candidates:
        if not path.is_file() or path.is_symlink() or not _is_macho(path):
            continue
        try:
            stat_result = path.stat()
        except OSError:
            continue
        key = (stat_result.st_dev, stat_result.st_ino)
        if key in seen:
            continue
        seen.add(key)
        found.append(path)
    return found


def developer_id_sign_macos_bundle(bundle_dir: Path, blinder_bin: Path, identity: str) -> int:
    """Replace ad-hoc signatures with a Developer ID identity.

    Nested Mach-O files are signed first so the outer executable seal stays
    valid. Hardened runtime is enabled because notarization requires it.
    """
    if not identity:
        raise ValueError("Developer ID identity is empty")
    signed = 0
    files = _iter_macos_macho(bundle_dir, blinder_bin)
    files.sort(key=lambda path: (path.resolve() == blinder_bin.resolve(), str(path)))
    for path in files:
        _macos_ensure_writable(path)
        _run(
            [
                "codesign",
                "--force",
                "--options",
                "runtime",
                "--timestamp",
                "--sign",
                identity,
                str(path),
            ]
        )
        signed += 1
    if blinder_bin.is_file():
        _run(["codesign", "--verify", "--strict", str(blinder_bin)])
    return signed


def notarize_macos_bundle(bundle_dir: Path, credentials: dict[str, str]) -> None:
    """Submit a zip of the signed bundle to Apple notarytool and wait."""
    if shutil.which("xcrun") is None:
        raise RuntimeError("xcrun is required to notarize a macOS bundle")
    with tempfile.TemporaryDirectory() as tmp:
        archive = Path(tmp) / f"{bundle_dir.name}.zip"
        shutil.make_archive(str(archive.with_suffix("")), "zip", root_dir=bundle_dir.parent, base_dir=bundle_dir.name)
        cmd = ["xcrun", "notarytool", "submit", str(archive), "--wait"]
        mode = credentials.get("mode")
        if mode == "profile":
            cmd.extend(["--keychain-profile", credentials["profile"]])
        elif mode == "apple-id":
            cmd.extend(
                [
                    "--apple-id",
                    credentials["apple_id"],
                    "--team-id",
                    credentials["team_id"],
                    "--password",
                    credentials["password"],
                ]
            )
        elif mode == "api-key":
            cmd.extend(
                [
                    "--key",
                    credentials["key"],
                    "--key-id",
                    credentials["key_id"],
                    "--issuer",
                    credentials["issuer"],
                ]
            )
        else:
            raise RuntimeError(f"unsupported notary credential mode {mode!r}")
        _run(cmd)


def maybe_sign_and_notarize_macos(bundle_dir: Path, blinder_bin: Path) -> dict[str, object]:
    """Optional Developer ID signing. No-op unless the identity env var is set.

    Linux hosts never call this. Missing notary credentials skip notarization
    after a successful Developer ID sign and print that skip.
    """
    report: dict[str, object] = {
        "developer_id_signed": False,
        "notarized": False,
        "identity": "",
    }
    identity = macos_developer_id_identity()
    if not identity:
        print("      macOS Developer ID signing skipped (BLINDER_MACOS_SIGN_IDENTITY unset)")
        return report
    if platform.system() != "Darwin":
        raise RuntimeError("BLINDER_MACOS_SIGN_IDENTITY is set, but this host is not macOS")
    print(f"      Developer ID signing with identity {identity!r}")
    signed = developer_id_sign_macos_bundle(bundle_dir, blinder_bin, identity)
    report["developer_id_signed"] = True
    report["identity"] = identity
    report["signed_files"] = signed
    print(f"      Signed {signed} Mach-O files with Developer ID")
    credentials = macos_notary_credentials()
    if credentials is None:
        print("      Notarization skipped (notary credentials unset)")
        return report
    print("      Submitting notarization with xcrun notarytool")
    notarize_macos_bundle(bundle_dir, credentials)
    report["notarized"] = True
    print("      Notarization succeeded")
    return report


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser(description="Package a relocatable Blinder release tarball.")
    parser.add_argument("--install-dir", required=True, help="Path to portable ninja install directory.")
    parser.add_argument("--output-dir", required=True, help="Directory to write tarball and checksum.")
    parser.add_argument("--version", default="", help="Override release version slug (default: from blinder --version).")
    parser.add_argument(
        "--platform",
        default="",
        help="Override platform slug (linux-x64, linux-arm64, macos-arm64).",
    )
    parser.add_argument("--python-bin", default=sys.executable, help="Python executable used to build Blinder.")
    parser.add_argument(
        "--extra-lib-dir",
        action="append",
        default=[],
        help="Extra shared library search directory (repeatable, e.g. /opt/blinder-deps/lib).",
    )
    parser.add_argument("--keep-stage", action="store_true", help="Keep unpacked staged bundle directory.")
    parser.add_argument(
        "--no-slim",
        action="store_true",
        help="Keep GUI-only datafiles (sculpt brush .blends, UI icons).",
    )
    parser.add_argument(
        "--strip-binaries",
        action="store_true",
        help=(
            "Strip local symbols when the `strip` tool is available. "
            "Linux: `strip --strip-unneeded` on ELF shared libraries and the main executable "
            "(executable falls back to `strip --strip-debug`). "
            "macOS: `strip -x` before ad-hoc codesign. Non-strippable binaries are skipped."
        ),
    )
    parser.add_argument(
        "--prune-gui-scripts",
        dest="prune_gui_scripts",
        action="store_true",
        default=True,
        help="Remove GUI-only datafiles, presets, and add-ons that headless Blinder does not load (default).",
    )
    parser.add_argument(
        "--no-prune-gui-scripts",
        dest="prune_gui_scripts",
        action="store_false",
        help="Keep GUI-only datafiles, presets, and add-ons in the release bundle.",
    )
    parser.add_argument(
        "--report-json",
        default="",
        help="Write a JSON size breakdown (uncompressed bytes, tarball, prune/strip savings, largest paths).",
    )
    parser.add_argument(
        "--agent-kit-dir",
        default=None,
        help=(
            "Directory containing SKILL.md and templates/ to bundle as <staging>/agent-kit/. "
            "Default: auto-detect <repo>/scripts/blinder_agent_kit when that directory exists."
        ),
    )
    args = parser.parse_args()

    install_dir = Path(args.install_dir).resolve()
    out_dir = Path(args.output_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    extra_lib_dirs = [Path(p).resolve() for p in args.extra_lib_dir]

    src_bin = install_dir / "blinder"
    if not src_bin.is_file():
        raise FileNotFoundError(f"Blinder binary not found at {src_bin}")

    detected_ver, _major_minor = _detect_blinder_version(src_bin, extra_lib_dirs)
    version = args.version.strip() or detected_ver
    plat_slug = normalize_platform_slug(args.platform.strip() or _detect_platform_slug())
    bundle_name = f"blinder-{version}-{plat_slug}"
    bundle_dir = out_dir / bundle_name

    if bundle_dir.exists():
        shutil.rmtree(bundle_dir)

    print(f"[1/6] Staging {install_dir} -> {bundle_dir}")
    shutil.copytree(install_dir, bundle_dir, symlinks=True, ignore=_ignore_junk)
    blinder_bin = bundle_dir / "blinder"
    resource_dir = _resource_dir_name(bundle_dir)
    _assert_studiolight_exrs_materialized(bundle_dir, resource_dir)
    if not args.no_slim:
        saved_mb = _slim_headless_bundle(bundle_dir, resource_dir)
        print(f"      Pruned {saved_mb:.1f} MiB of GUI-only datafiles (brushes, node assets, icons)")

    print(f"[2/6] Bundling embedded Python runtime + numpy under {resource_dir}/python")
    _bundle_python(bundle_dir, resource_dir, args.python_bin)
    if not args.no_slim:
        dropped_mtlx = prune_duplicate_materialx(bundle_dir, resource_dir)
        print(f"      Dropped {dropped_mtlx} bytes of duplicate MaterialX stdlib copies")

    strip_stats: dict[str, object] = {"stripped_files": [], "stripped_bytes_saved": 0}
    print(f"[3/6] Bundling non-system shared libraries and rewriting rpaths ({plat_slug})")
    if platform.system() == "Linux":
        lib_count = _bundle_linux_libs(bundle_dir, blinder_bin, extra_lib_dirs)
    elif platform.system() == "Darwin":
        lib_count = _bundle_macos_libs(
            bundle_dir,
            blinder_bin,
            extra_lib_dirs,
            strip_binaries=args.strip_binaries,
            strip_stats=strip_stats,
        )
    else:
        raise RuntimeError(f"Unsupported packaging OS: {platform.system()}")
    print(f"      Bundled {lib_count} shared libraries into {bundle_dir / 'lib'}")

    pruned_paths: list[str] = []
    pruned_bytes = 0
    print("[4/6] Stripping binaries and pruning headless-unused GUI payload")
    if args.strip_binaries and platform.system() == "Linux":
        # patchelf has already rewritten RPATH. Strip after that, and before self-verify.
        strip_linux_bundle(bundle_dir, blinder_bin, strip_stats)
    elif args.strip_binaries and platform.system() == "Darwin":
        if strip_stats.get("strip_available") is False:
            print("      macOS binary strip skipped (strip not found); ad-hoc codesign still ran")
        else:
            print("      macOS strip -x already ran before ad-hoc codesign")
    else:
        print("      Binary strip skipped (pass --strip-binaries to enable)")

    if args.prune_gui_scripts:
        for version_root in _version_dirs(bundle_dir):
            if startup_imports_module(version_root, "bl_pkg"):
                print(f"      Keeping {version_root.name}/{_BL_PKG_REL_PATH} (imported by startup scripts)")
            else:
                print(f"      Startup scripts do not import bl_pkg; pruning {version_root.name}/{_BL_PKG_REL_PATH}")
        pruned_paths, pruned_bytes = prune_gui_payload(bundle_dir)
        print(f"      Pruned {len(pruned_paths)} paths, {_fmt_bytes(pruned_bytes)}")
    else:
        print("      GUI prune skipped (--no-prune-gui-scripts)")

    agent_kit_dir = _resolve_agent_kit_dir(args.agent_kit_dir)
    include_agent_kit = _bundle_agent_kit(bundle_dir, agent_kit_dir)
    if include_agent_kit:
        print(f"      Bundled agent kit from {agent_kit_dir} -> {bundle_dir / 'agent-kit'}")
    else:
        print("      No agent kit directory found; skipping agent-kit/")

    client_sdk_dir = _resolve_client_sdk_dir()
    include_client_sdk = _bundle_client_sdk(bundle_dir, client_sdk_dir)
    if include_client_sdk:
        print(f"      Bundled Python client SDK from {client_sdk_dir} -> {bundle_dir / 'sdk' / 'blinder_client'}")
    else:
        print("      No blinder_client SDK found; skipping sdk/blinder_client/")

    _write_bundle_docs(
        bundle_dir,
        version,
        plat_slug,
        include_agent_kit=include_agent_kit,
        include_client_sdk=include_client_sdk,
    )

    if platform.system() == "Darwin":
        maybe_sign_and_notarize_macos(bundle_dir, blinder_bin)
    elif macos_developer_id_identity():
        print("      Ignoring BLINDER_MACOS_SIGN_IDENTITY on a non-macOS host")

    print("[5/6] Running clean-environment self-verification")
    _self_verify_bundle(bundle_dir, blinder_bin)
    # Self-verify imports the bundled modules. Drop any bytecode it recreated
    # before the tarball is written.
    prune_unused_python(bundle_dir / resource_dir / "python")

    tarball = out_dir / f"{bundle_name}.tar.gz"
    print(f"[6/6] Archiving {tarball}")
    with tarfile.open(tarball, "w:gz", compresslevel=6) as tf:
        tf.add(bundle_dir, arcname=bundle_name)

    digest = _sha256_file(tarball)
    sha_file = out_dir / f"{bundle_name}.tar.gz.sha256"
    sha_file.write_text(f"{digest}  {tarball.name}\n", encoding="utf-8")

    stripped_files = strip_stats.get("stripped_files", [])
    stripped_saved = strip_stats.get("stripped_bytes_saved", 0)
    report = build_size_report(
        bundle_dir,
        tarball_bytes=tarball.stat().st_size,
        pruned_paths=pruned_paths,
        pruned_bytes=pruned_bytes,
        stripped_files=list(stripped_files) if isinstance(stripped_files, list) else [],
        stripped_bytes_saved=int(stripped_saved) if isinstance(stripped_saved, int) else 0,
    )
    print(format_size_report(report))
    if args.report_json:
        report_path = Path(args.report_json).expanduser().resolve()
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        print(f"[REPORT] {report_path}")

    size_mb = tarball.stat().st_size / (1024 * 1024)
    print(f"[DONE] {tarball} ({size_mb:.1f} MiB) sha256={digest}")

    if not args.keep_stage:
        shutil.rmtree(bundle_dir)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
