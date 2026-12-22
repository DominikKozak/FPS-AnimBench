#!/usr/bin/env bash
set -euo pipefail

TESTS_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CANDIDATE_BLEND="${CANDIDATE_BLEND:-/workspace/scene.blend}"
OUT_DIR="${VERIFIER_OUT_DIR:-/logs/verifier}"
REFERENCE_DIR="${REFERENCE_DIR:-/workspace/reference}"

mkdir -p "${OUT_DIR}"

# Stage 1: Deterministic anti-cheat pre-filter (dynamic frame range from task manifest)
if ! python3 "${TESTS_DIR}/prefilter.py" \
    --blend "${CANDIDATE_BLEND}" \
    --manifest "${TESTS_DIR}/scene_manifest.json" \
    --out-dir "${OUT_DIR}" \
    --write-fail-reward; then
    if [[ ! -s "${OUT_DIR}/reward.json" ]]; then
        echo "[verifier] Prefilter died without a verdict (infrastructure error, not a score)." >&2
        exit 1
    fi
    echo "[verifier] Prefilter rejected submission; reward.json=0.0 written, skipping X-Ray & grader."
    exit 0
fi

# Stage 2: Clean baked GLB export + BVH telemetry + Red X-Ray renders
python3 "${TESTS_DIR}/xray_render.py" \
    --blend "${CANDIDATE_BLEND}" \
    --manifest "${TESTS_DIR}/scene_manifest.json" \
    --out-dir "${OUT_DIR}" \
    --samples "${XRAY_SAMPLES:-16}"

# Stage 3: Official deterministic geometry-grader-v1 (offline, no API keys).
# Optional VLM layer only when VLM_ENABLED=1 (keys/network must be supplied per job).
VLM_ARGS=(
    --telemetry "${OUT_DIR}/telemetry.json"
    --contact-sheet "${OUT_DIR}/xray_contact_sheet.png"
    --rubric "${TESTS_DIR}/task_rubric.json"
    --out-dir "${OUT_DIR}"
)
if [[ -d "${REFERENCE_DIR}" ]]; then
    VLM_ARGS+=(--reference-dir "${REFERENCE_DIR}")
fi
if [[ "${VLM_ENABLED:-0}" == "1" || "${VLM_ENABLED:-0}" == "true" ]]; then
    VLM_ARGS+=(--vlm)
fi

python3 "${TESTS_DIR}/vlm_judge.py" "${VLM_ARGS[@]}"
