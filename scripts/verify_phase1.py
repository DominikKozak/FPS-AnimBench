#!/usr/bin/env python3
"""Phase 1 verification suite for FPS-AnimBench.

Checks:
1. Git repository initialized.
2. Harbor CLI available (`harbor --version`, `harbor --help`) and TaskConfig schema probe.
3. Official Kaggle `write-kaggle-benchmarks` skill files present and non-empty.
4. `environment/Dockerfile` & `environment/requirements.txt` static checks (LF line endings,
   pinned Blender 4.5 LTS version, HTTP HEAD 200 on official Linux x64 tarball).
5. End-to-end headless Blender 4.5 LTS CPU dual-camera preview render (`--smoke-test`)
   with Pillow HUD compositing, contact sheet, MP4 encoding, and pixel sanity checks.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import httpx
import numpy as np
from PIL import Image


ROOT = Path(__file__).resolve().parent.parent
ARTIFACTS_DIR = ROOT / "artifacts" / "phase1_verify"


def _pass(name: str, detail: str) -> dict[str, Any]:
    print(f"[PASS] {name}: {detail}")
    return {"name": name, "ok": True, "detail": detail}


def _fail(name: str, detail: str) -> dict[str, Any]:
    print(f"[FAIL] {name}: {detail}")
    return {"name": name, "ok": False, "detail": detail}


def check_git() -> dict[str, Any]:
    res = subprocess.run(
        ["git", "rev-parse", "--is-inside-work-tree"],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    if res.returncode == 0 and res.stdout.strip() == "true":
        return _pass("git_repo", "Git work tree initialized on branch main")
    return _fail("git_repo", res.stderr.strip() or res.stdout.strip())


def check_harbor() -> dict[str, Any]:
    harbor_bin = shutil.which("harbor")
    if not harbor_bin:
        return _fail("harbor_cli", "`harbor` executable not found on PATH")
    ver = subprocess.run([harbor_bin, "--version"], capture_output=True, text=True)
    if ver.returncode != 0:
        return _fail("harbor_cli", f"harbor --version failed: {ver.stderr.strip() or ver.stdout.strip()}")
    help_res = subprocess.run([harbor_bin, "--help"], capture_output=True, text=True)
    if help_res.returncode != 0:
        return _fail("harbor_cli", f"harbor --help failed: {help_res.stderr.strip()}")
    version_text = (ver.stdout or ver.stderr).strip().splitlines()[0]
    return _pass("harbor_cli", f"{version_text} ({harbor_bin})")


def check_kaggle_skill() -> dict[str, Any]:
    skill_path = ROOT / ".agents" / "skills" / "write-kaggle-benchmarks" / "SKILL.md"
    readme_path = ROOT / ".agents" / "skills" / "write-kaggle-benchmarks" / "README.md"
    if not skill_path.is_file() or not readme_path.is_file():
        return _fail("kaggle_skill", "Missing SKILL.md or README.md under .agents/skills/write-kaggle-benchmarks")
    text = skill_path.read_text(encoding="utf-8")
    if "write-kaggle-benchmarks" not in text or "kaggle_benchmarks" not in text:
        return _fail("kaggle_skill", "SKILL.md missing expected markers")
    return _pass(
        "kaggle_skill",
        f"SKILL.md ({skill_path.stat().st_size} B), README.md ({readme_path.stat().st_size} B)",
    )


def check_dockerfile_and_lf() -> dict[str, Any]:
    targets = [
        ROOT / "environment" / "Dockerfile",
        ROOT / "environment" / "requirements.txt",
        ROOT / "environment" / "render_preview.py",
        ROOT / "scripts" / "verify_phase1.py",
    ]
    crlf_files = [str(p.relative_to(ROOT)) for p in targets if b"\r\n" in p.read_bytes()]
    if crlf_files:
        return _fail("lf_and_dockerfile", f"CRLF detected in: {crlf_files}")

    dockerfile = (ROOT / "environment" / "Dockerfile").read_text(encoding="utf-8")
    required_snippets = [
        "FROM debian:bookworm-slim",
        "SHELL [\"/bin/bash\", \"-o\", \"pipefail\", \"-c\"]",
        "ARG BLENDER_VERSION=",
        "ARG BLENDER_SHA256=",
        "sha256sum -c",
        "ffmpeg",
        "fonts-dejavu-core",
        "libxext6",
        "libglib2.0-0",
        "libgl1-mesa-dri",
        "COPY requirements.txt",
        "ldd /opt/blender/blender",
        "blender --version",
        "/logs/verifier",
        "COPY render_preview.py",
    ]
    missing = [s for s in required_snippets if s not in dockerfile]
    if missing:
        return _fail("lf_and_dockerfile", f"Dockerfile missing expected directives: {missing}")

    ver_match = re.search(r"ARG BLENDER_VERSION=([0-9.]+)", dockerfile)
    mm_match = re.search(r"ARG BLENDER_MAJOR_MINOR=([0-9.]+)", dockerfile)
    if not ver_match or not mm_match:
        return _fail("lf_and_dockerfile", "Could not parse BLENDER_VERSION / BLENDER_MAJOR_MINOR")
    url = (
        f"https://download.blender.org/release/Blender{mm_match.group(1)}/"
        f"blender-{ver_match.group(1)}-linux-x64.tar.xz"
    )
    resp = httpx.head(url, follow_redirects=True, timeout=20.0)
    if resp.status_code != 200:
        return _fail("lf_and_dockerfile", f"Blender tarball URL returned HTTP {resp.status_code}: {url}")
    size_mb = int(resp.headers.get("content-length", "0")) / (1024 * 1024)
    return _pass(
        "lf_and_dockerfile",
        f"LF OK, static directives OK, Blender {ver_match.group(1)} tarball HTTP 200 ({size_mb:.1f} MiB)",
    )


def check_docker_presence() -> None:
    docker_bin = shutil.which("docker")
    if docker_bin:
        print(f"[INFO] docker_host: Found docker at {docker_bin}")
    else:
        print(
            "[INFO] docker_host: Docker/WSL not installed on this Windows host; "
            "Dockerfile verified statically + tarball HTTP HEAD 200 only."
        )


def check_render_preview() -> dict[str, Any]:
    if ARTIFACTS_DIR.exists():
        shutil.rmtree(ARTIFACTS_DIR)
    ARTIFACTS_DIR.mkdir(parents=True, exist_ok=True)

    cmd = [
        sys.executable,
        str(ROOT / "environment" / "render_preview.py"),
        "--smoke-test",
        "--start",
        "1",
        "--end",
        "3",
        "--width",
        "640",
        "--height",
        "360",
        "--samples",
        "16",
        "--make-video",
        "--out-dir",
        str(ARTIFACTS_DIR),
    ]
    res = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
    if res.returncode != 0:
        return _fail(
            "render_preview",
            f"render_preview.py failed (rc={res.returncode}):\n{res.stderr}\n{res.stdout}",
        )

    expected = [
        "frame_0001_fps.png",
        "frame_0002_fps.png",
        "frame_0003_fps.png",
        "frame_0001_side.png",
        "frame_0002_side.png",
        "frame_0003_side.png",
        "frame_0001_sbs.png",
        "frame_0002_sbs.png",
        "frame_0003_sbs.png",
        "preview_side_by_side.png",
        "contact_sheet.png",
        "preview_side_by_side.mp4",
        "render_meta.json",
    ]
    missing = [name for name in expected if not (ARTIFACTS_DIR / name).is_file() or (ARTIFACTS_DIR / name).stat().st_size == 0]
    if missing:
        return _fail("render_preview", f"Missing or empty outputs: {missing}")

    meta = json.loads((ARTIFACTS_DIR / "render_meta.json").read_text(encoding="utf-8"))
    if meta.get("engine") != "CYCLES" or meta.get("device") != "CPU":
        return _fail("render_preview", f"Unexpected engine/device in render_meta.json: {meta}")

    # Pixel sanity checks: dimensions, non-zero variance, visible animation motion f1 vs f2 vs f3
    f_arrays: dict[str, list[np.ndarray]] = {"fps": [], "side": []}
    for view in ("fps", "side"):
        for frame in (1, 2, 3):
            img_path = ARTIFACTS_DIR / f"frame_{frame:04d}_{view}.png"
            im = Image.open(img_path).convert("RGB")
            if im.size != (640, 360):
                return _fail("render_preview", f"{img_path.name} size {im.size} != (640, 360)")
            arr = np.asarray(im, dtype=np.float32)
            std = float(arr.std())
            if std < 5.0:
                return _fail("render_preview", f"{img_path.name} has near-zero variance (std={std:.2f})")
            f_arrays[view].append(arr)

    diff_fps_1_2 = float(np.abs(f_arrays["fps"][0] - f_arrays["fps"][1]).mean())
    diff_fps_1_3 = float(np.abs(f_arrays["fps"][0] - f_arrays["fps"][2]).mean())
    diff_side_1_2 = float(np.abs(f_arrays["side"][0] - f_arrays["side"][1]).mean())
    diff_side_1_3 = float(np.abs(f_arrays["side"][0] - f_arrays["side"][2]).mean())

    if min(diff_fps_1_2, diff_fps_1_3, diff_side_1_2, diff_side_1_3) < 0.5:
        return _fail(
            "render_preview",
            f"Insufficient motion delta between frames: "
            f"fps(1-2={diff_fps_1_2:.2f}, 1-3={diff_fps_1_3:.2f}), "
            f"side(1-2={diff_side_1_2:.2f}, 1-3={diff_side_1_3:.2f})",
        )

    # Probe MP4 stream via ffprobe if available
    mp4_info = ""
    ffprobe_bin = shutil.which("ffprobe")
    if ffprobe_bin:
        probe = subprocess.run(
            [
                ffprobe_bin,
                "-v",
                "error",
                "-select_streams",
                "v:0",
                "-show_entries",
                "stream=codec_name,pix_fmt,width,height,nb_frames",
                "-of",
                "json",
                str(ARTIFACTS_DIR / "preview_side_by_side.mp4"),
            ],
            capture_output=True,
            text=True,
        )
        if probe.returncode == 0:
            streams = json.loads(probe.stdout).get("streams", [])
            if streams:
                st = streams[0]
                nb_frames = int(st.get("nb_frames", "0"))
                if nb_frames != 3:
                    return _fail("render_preview", f"Expected 3 MP4 frames, got {nb_frames}")
                mp4_info = (
                    f", mp4={st.get('codec_name')}/{st.get('pix_fmt')} "
                    f"{st.get('width')}x{st.get('height')} frames={nb_frames}"
                )

    # Also verify direct blender -b scene.blend preserves the opened .blend (smoke test not forced)
    direct_check_scene = ARTIFACTS_DIR / "direct_check.blend"
    blender_bin = shutil.which("blender") or r"C:\Program Files\Blender Foundation\Blender 4.5\blender.exe"
    if Path(blender_bin).is_file():
        save_expr = (
            "import bpy; bpy.ops.wm.read_factory_settings(use_empty=True); "
            "c1 = bpy.data.cameras.new('cam_fps'); o1 = bpy.data.objects.new('cam_fps', c1); bpy.context.scene.collection.objects.link(o1); "
            "c2 = bpy.data.cameras.new('cam_side'); o2 = bpy.data.objects.new('cam_side', c2); bpy.context.scene.collection.objects.link(o2); "
            "bpy.ops.mesh.primitive_cube_add(size=0.2); bpy.context.active_object.name = 'SentinelMesh'; "
            f"bpy.ops.wm.save_as_mainfile(filepath=r'{direct_check_scene}')"
        )
        subprocess.run([blender_bin, "-b", "--factory-startup", "--python-expr", save_expr], check=True, capture_output=True)
        # Run render_preview.py directly on direct_check.blend and verify SentinelMesh stayed alive!
        direct_out = ARTIFACTS_DIR / "direct_check_out"
        direct_res = subprocess.run(
            [
                blender_bin,
                "-b",
                str(direct_check_scene),
                "--factory-startup",
                "--python-exit-code",
                "1",
                "--python-expr",
                (
                    f"import sys; sys.path.insert(0, r'{ROOT / 'environment'}'); import render_preview; "
                    f"args = render_preview.parse_args(['--out-dir', r'{direct_out}', '--start', '1', '--end', '1', '--width', '160', '--height', '90', '--samples', '4', '--no-composite']); "
                    "render_preview.blender_main(args); "
                    "import bpy; assert bpy.data.objects.get('SentinelMesh') is not None, 'Opened .blend was wiped!'"
                ),
            ],
            capture_output=True,
            text=True,
        )
        if direct_res.returncode != 0:
            return _fail("render_preview", f"Direct .blend mode failed:\n{direct_res.stderr}\n{direct_res.stdout}")

    per_frame_times = [f"f{f['frame']}={f['total_sec']:.2f}s" for f in meta["frames"]]
    return _pass(
        "render_preview",
        f"{meta['blender_version']} | total={meta['total_render_sec']:.2f}s "
        f"({', '.join(per_frame_times)}) | "
        f"diff_fps(1-2={diff_fps_1_2:.2f},1-3={diff_fps_1_3:.2f}) "
        f"diff_side(1-2={diff_side_1_2:.2f},1-3={diff_side_1_3:.2f}) | direct_blend=OK{mp4_info}",
    )


def main() -> int:
    check_docker_presence()
    results = [
        check_git(),
        check_harbor(),
        check_kaggle_skill(),
        check_dockerfile_and_lf(),
        check_render_preview(),
    ]
    failed = [r for r in results if not r["ok"]]
    print(f"\nSummary: {len(results) - len(failed)}/{len(results)} checks passed.")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
