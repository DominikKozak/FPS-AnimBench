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
    echo "[verifier] Prefilter rejected submission; reward.json=0.0 written, skipping X-Ray & VLM."
    exit 0
fi

# Stage 2: Clean baked GLB export + BVH telemetry + Red X-Ray renders
python3 "${TESTS_DIR}/xray_render.py" \
    --blend "${CANDIDATE_BLEND}" \
    --manifest "${TESTS_DIR}/scene_manifest.json" \
    --out-dir "${OUT_DIR}" \
    --samples "${XRAY_SAMPLES:-16}"

# Stage 3: Structured VLM Judge (API keys exist strictly in verifier runtime env)
VLM_ARGS=(
    --telemetry "${OUT_DIR}/telemetry.json"
    --contact-sheet "${OUT_DIR}/xray_contact_sheet.png"
    --rubric "${TESTS_DIR}/task_rubric.json"
    --out-dir "${OUT_DIR}"
)
if [[ -d "${REFERENCE_DIR}" ]]; then
    VLM_ARGS+=(--reference-dir "${REFERENCE_DIR}")
fi
if [[ "${VLM_DRY_RUN:-0}" == "1" || "${VLM_DRY_RUN:-0}" == "true" ]]; then
    VLM_ARGS+=(--dry-run)
fi

python3 "${TESTS_DIR}/vlm_judge.py" "${VLM_ARGS[@]}"
