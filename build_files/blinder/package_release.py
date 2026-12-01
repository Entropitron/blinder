#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Package a portable Blinder install directory into a self-contained relocatable release tarball.

Handles both Linux (`linux-x64` / `linux-arm64`) and macOS (`macos-arm64`):
  1. Stages the portable `ninja install` tree (`blinder`, `5.3/`, `license/`).
  2. Bundles an embedded Python 3.x standard library + `numpy` under `<bundle>/<ver>/python/`
     so Blinder automatically sets `PYTHONHOME` to the bundle with zero host Python requirement.
  3. Recursively bundles non-system shared libraries into `<bundle>/lib/` and rewrites
     `$ORIGIN` (Linux via `patchelf`) or `@rpath` / `@executable_path` + ad-hoc codesign
     (macOS via `install_name_tool` + `codesign`) so `./blinder` runs with zero
     `LD_LIBRARY_PATH` / `DYLD_LIBRARY_PATH`.
  4. Adds `INSTALL.md`, `print-mcp-config.sh`, and (when present) `agent-kit/SKILL.md`
     plus starter `.blinder.json` templates, and bundles `scripts/blinder_client/`
     as `<staging>/sdk/blinder_client/` for one-step Cursor / Claude / Codex setup.
  5. Self-verifies the staged bundle inside a clean stripped environment (`env -i`) before
     emitting `<name>.tar.gz` and `<name>.tar.gz.sha256`.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import platform
import re
import shutil
import stat
import subprocess
import sys
import tarfile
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
    # osdGPU library links the X extension set below. These come from the host
    # driver/display stack (Blender's release checker treats them as external).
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


def _bundle_python(
    bundle_dir: Path,
    major_minor: str,
    python_bin: str,
) -> Path:
    """Ensure `<bundle>/<major_minor>/python/` holds Python stdlib + lib-dynload + numpy."""
    py_root = bundle_dir / major_minor / "python"
    existing_py_libs = list((py_root / "lib").glob("python3.*")) if (py_root / "lib").is_dir() else []
    if existing_py_libs and (existing_py_libs[0] / "os.py").is_file():
        print(f"      Using pre-installed embedded Python at {existing_py_libs[0]}")
        sitecustomize = existing_py_libs[0] / "sitecustomize.py"
        if not sitecustomize.exists():
            sitecustomize.write_text(
                "import os, site\n"
                "_sp = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'site-packages')\n"
                "if os.path.isdir(_sp):\n"
                "    site.addsitedir(_sp)\n",
                encoding="utf-8",
            )
        return py_root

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
    import json

    info = json.loads(probe.stdout.strip())
    py_ver = info["ver"]
    stdlib_src = Path(info["stdlib"])
    platstdlib_src = Path(info["platstdlib"])
    numpy_src = Path(info["numpy_dir"])

    py_root = bundle_dir / major_minor / "python"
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

    if info.get("certifi_dir"):
        cert_src = Path(info["certifi_dir"])
        if cert_src.is_dir():
            shutil.copytree(cert_src, site_dst / "certifi", symlinks=False, ignore=_ignore_junk)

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

    return py_root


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


def _slim_headless_bundle(bundle_dir: Path, major_minor: str) -> float:
    """Remove GUI-only datafiles (sculpt brush .blends, viewport matcaps, UI icons/locales)."""
    prune_relpaths = [
        Path(major_minor) / "datafiles" / "assets" / "brushes",
        Path(major_minor) / "datafiles" / "studiolights" / "matcap",
        Path(major_minor) / "datafiles" / "icons",
        Path(major_minor) / "datafiles" / "locale",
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


def _macos_otool_id(binary: Path) -> str | None:
    proc = _run(["otool", "-D", str(binary)], check=False)
    lines = [ln.strip() for ln in proc.stdout.splitlines() if ln.strip()]
    if len(lines) >= 2:
        return lines[1]
    return None


def _macos_otool_deps(binary: Path) -> list[str]:
    own_id = _macos_otool_id(binary)
    proc = _run(["otool", "-L", str(binary)])
    deps: list[str] = []
    skipped_self = False
    for line in proc.stdout.splitlines()[1:]:
        dep = line.strip().split(" (", 1)[0].strip()
        if not dep:
            continue
        # `otool -L` on a dylib/shared module prints its own LC_ID_DYLIB as the first entry.
        if not skipped_self and own_id and dep == own_id:
            skipped_self = True
            continue
        deps.append(dep)
    return deps


def _macos_otool_rpaths(binary: Path) -> list[str]:
    proc = _run(["otool", "-l", str(binary)])
    rpaths: list[str] = []
    lines = proc.stdout.splitlines()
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
    raise RuntimeError(f"Unresolved macOS dylib {dep!r} required by {owner}")


def _bundle_macos_libs(bundle_dir: Path, blinder_bin: Path, extra_lib_dirs: list[Path]) -> int:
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

This bundle includes `agent-kit/SKILL.md`, a drop-in skill for Cursor, Claude Code,
and Codex. It teaches Blinder's declarative `.blinder.json` Scene IR workflow
(compile, patch, PBR presets, spatial placement, render checks, USD compose, strict export).

Starter scenes live in `agent-kit/templates/`:

- `studio_prop.blinder.json` — ceramic and brushed-metal studio trophy lamp (`game_realtime`)
- `architectural_room.blinder.json` — sunlit gallery alcove (`web_gltf`)
- `hard_surface_console.blinder.json` — beveled sci-fi control console (`game_realtime`)

Point your agent at `agent-kit/SKILL.md`, then load a template:

```bash
./blinder --python-expr "import blinder; print(blinder.load_scene_ir('agent-kit/templates/studio_prop.blinder.json')['name'])"
```
"""


def _client_sdk_install_section(included: bool, section_no: int) -> str:
    if not included:
        return ""
    return f"""
## {section_no}. Python Client SDK (`sdk/blinder_client`)

This bundle includes a zero-dependency Python client for `blinder -c serve`.
It does not import `bpy`. Point `PYTHONPATH` at the `sdk` directory (or copy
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
    install_md = f"""# Blinder {version} ({plat_slug}) — Quickstart

This is a self-contained, relocatable headless **Blinder** build with bundled
Python and shared libraries (no `LD_LIBRARY_PATH` or system Python required).

## 1. Verify Installation

```bash
./blinder --version
```

## 2. Connect to an AI Agent via MCP (`blinder -c mcp`)

Run `./print-mcp-config.sh` from this folder to print ready-to-paste MCP configs
with your exact absolute path, or copy one of the snippets below (replacing
`/ABS/PATH/TO/blinder` with the path to this folder's `blinder` binary):

### Cursor (`.cursor/mcp.json`) / Claude Desktop (`claude_desktop_config.json`)

```json
{{
  "mcpServers": {{
    "blinder": {{
      "command": "/ABS/PATH/TO/blinder",
      "args": ["-c", "mcp", "--default-timeout", "60", "--max-objects", "5000"]
    }}
  }}
}}
```

### Claude Code

```bash
claude mcp add blinder -- /ABS/PATH/TO/blinder -c mcp --default-timeout 60 --max-objects 5000
```

### Codex CLI (`~/.codex/config.toml`)

```toml
[mcp_servers.blinder]
command = "/ABS/PATH/TO/blinder"
args = ["-c", "mcp", "--default-timeout", "60", "--max-objects", "5000"]
```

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
```
""" + _agent_kit_install_section(include_agent_kit) + _client_sdk_install_section(
        include_client_sdk, 5 if include_agent_kit else 4
    )
    (bundle_dir / "INSTALL.md").write_text(install_md, encoding="utf-8")

    helper_sh = """#!/usr/bin/env sh
set -eu
DIR="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
BIN="$DIR/blinder"

cat <<EOF
=== Cursor (.cursor/mcp.json) / Claude Desktop ===
{
  "mcpServers": {
    "blinder": {
      "command": "$BIN",
      "args": ["-c", "mcp", "--default-timeout", "60", "--max-objects", "5000"]
    }
  }
}

=== Claude Code ===
claude mcp add blinder -- "$BIN" -c mcp --default-timeout 60 --max-objects 5000

=== Codex CLI (~/.codex/config.toml) ===
[mcp_servers.blinder]
command = "$BIN"
args = ["-c", "mcp", "--default-timeout", "60", "--max-objects", "5000"]
EOF
"""
    helper_path = bundle_dir / "print-mcp-config.sh"
    helper_path.write_text(helper_sh, encoding="utf-8")
    helper_path.chmod(helper_path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def _self_verify_bundle(bundle_dir: Path, blinder_bin: Path) -> None:
    """Verify the bundle launches cleanly in a stripped environment with zero LD_LIBRARY_PATH."""
    clean_env = {
        "PATH": "/usr/bin:/bin",
        "HOME": "/tmp",
    }
    ver_proc = _run([str(blinder_bin), "--version"], env=clean_env, check=False)
    if ver_proc.returncode != 0 or "Blinder" not in ver_proc.stdout:
        raise RuntimeError(
            f"Unexpected --version result (rc={ver_proc.returncode}) in clean env:\n"
            f"STDOUT:\n{ver_proc.stdout}\nSTDERR:\n{ver_proc.stderr}"
        )

    check_code = (
        "import json, os, sys, bpy, numpy, ssl, sqlite3, bz2, lzma, blinder, blinder.mcp; "
        "norm = float(numpy.linalg.norm([3.0, 4.0])); "
        "assert abs(norm - 5.0) < 1e-6; "
        "c = blinder.create_cube('VerifyBox'); "
        "bo = bpy.app.build_options; "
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
    if py_proc.returncode != 0 or parsed is None:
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
    parser.add_argument("--platform", default="", help="Override platform slug (e.g. linux-x64, macos-arm64).")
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
        help="Keep GUI-only datafiles (sculpt brush .blends, viewport matcaps, UI icons).",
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

    detected_ver, major_minor = _detect_blinder_version(src_bin, extra_lib_dirs)
    version = args.version.strip() or detected_ver
    plat_slug = args.platform.strip() or _detect_platform_slug()
    bundle_name = f"blinder-{version}-{plat_slug}"
    bundle_dir = out_dir / bundle_name

    if bundle_dir.exists():
        shutil.rmtree(bundle_dir)

    print(f"[1/5] Staging {install_dir} -> {bundle_dir}")
    shutil.copytree(install_dir, bundle_dir, symlinks=True, ignore=_ignore_junk)
    blinder_bin = bundle_dir / "blinder"
    if not args.no_slim:
        saved_mb = _slim_headless_bundle(bundle_dir, major_minor)
        print(f"      Pruned {saved_mb:.1f} MiB of GUI-only datafiles (brushes, matcaps, icons)")

    print(f"[2/5] Bundling embedded Python runtime + numpy from {args.python_bin}")
    _bundle_python(bundle_dir, major_minor, args.python_bin)

    print(f"[3/5] Bundling non-system shared libraries and rewriting rpaths ({plat_slug})")
    if platform.system() == "Linux":
        lib_count = _bundle_linux_libs(bundle_dir, blinder_bin, extra_lib_dirs)
    elif platform.system() == "Darwin":
        lib_count = _bundle_macos_libs(bundle_dir, blinder_bin, extra_lib_dirs)
    else:
        raise RuntimeError(f"Unsupported packaging OS: {platform.system()}")
    print(f"      Bundled {lib_count} shared libraries into {bundle_dir / 'lib'}")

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

    print("[4/5] Running clean-environment self-verification")
    _self_verify_bundle(bundle_dir, blinder_bin)

    tarball = out_dir / f"{bundle_name}.tar.gz"
    print(f"[5/5] Archiving {tarball}")
    with tarfile.open(tarball, "w:gz", compresslevel=6) as tf:
        tf.add(bundle_dir, arcname=bundle_name)

    digest = _sha256_file(tarball)
    sha_file = out_dir / f"{bundle_name}.tar.gz.sha256"
    sha_file.write_text(f"{digest}  {tarball.name}\n", encoding="utf-8")

    size_mb = tarball.stat().st_size / (1024 * 1024)
    print(f"[DONE] {tarball} ({size_mb:.1f} MiB) sha256={digest}")

    if not args.keep_stage:
        shutil.rmtree(bundle_dir)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
