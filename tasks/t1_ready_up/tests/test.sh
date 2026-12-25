#!/usr/bin/env bash
set -euo pipefail

TESTS_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CANDIDATE_BLEND="${CANDIDATE_BLEND:-/workspace/scene.blend}"
OUT_DIR="${VERIFIER_OUT_DIR:-/logs/verifier}"
mkdir -p "${OUT_DIR}"

# 1. Integrity: only the animation may have changed
if ! python3 "${TESTS_DIR}/prefilter.py" \
    --blend "${CANDIDATE_BLEND}" \
    --manifest "${TESTS_DIR}/scene_manifest.json" \
    --out-dir "${OUT_DIR}" \
    --write-fail-reward; then
    if [[ ! -s "${OUT_DIR}/reward.json" ]]; then
        echo "[verifier] Prefilter died without a verdict (infrastructure error, not a score)." >&2
        exit 1
    fi
    echo "[verifier] Prefilter rejected the file; reward 0."
    exit 0
fi

# 2. Measure every frame, export the animation, render the X-ray
python3 "${TESTS_DIR}/xray_render.py" \
    --blend "${CANDIDATE_BLEND}" \
    --manifest "${TESTS_DIR}/scene_manifest.json" \
    --out-dir "${OUT_DIR}" \
    --samples "${XRAY_SAMPLES:-8}"

# 3. Score
python3 "${TESTS_DIR}/grade.py" \
    --telemetry "${OUT_DIR}/telemetry.json" \
    --rubric "${TESTS_DIR}/task_rubric.json" \
    --out-dir "${OUT_DIR}"
