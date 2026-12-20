"""Guards that the VLM judge and the research report apply the same grading rules."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))

import vlm_judge as vj  # noqa: E402

TIER1_RUBRIC = ROOT / "tasks" / "tier1_trigger_discipline" / "tests" / "task_rubric.json"
REPORT_CONFIG = ROOT / "demo_viewer" / "data" / "report_config.json"
TASKS = ("tier1_trigger_discipline", "tier2_fire_and_recoil", "tier3_empty_reload")


def _load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _telemetry(start_m: float, end_m: float) -> dict:
    frame = lambda n, d: {"frame": n, "contacts": {"left_hand_to_grip_m": d}}  # noqa: E731
    return {"frames": [frame(1, start_m), frame(16, end_m)]}


def test_support_grip_threshold_matches_report():
    rubric = _load(TIER1_RUBRIC)["support_grip"]
    report = _load(REPORT_CONFIG)["verdict_rules"]["tier1_grip"]
    assert report["contact_metric"] == rubric["metric"]
    for key in ("reference_mm", "tolerance_mm", "max_final_mm"):
        assert report[key] == pytest.approx(rubric[key]), key
    assert rubric["max_final_mm"] == pytest.approx(rubric["reference_mm"] + rubric["tolerance_mm"])


def test_task_copies_of_judge_are_identical():
    src = (ROOT / "tests" / "vlm_judge.py").read_bytes()
    for task in TASKS:
        assert (ROOT / "tasks" / task / "tests" / "vlm_judge.py").read_bytes() == src, task


def test_grip_check_seated_vs_short():
    rubric = _load(TIER1_RUBRIC)
    seated = vj._support_grip_check(_telemetry(0.1067, 0.0556), rubric)
    short = vj._support_grip_check(_telemetry(0.1067, 0.0782), rubric)
    assert seated["seated"] is True
    assert short["seated"] is False and short["moved_away"] is False


def test_live_scores_are_capped_when_hand_stops_short():
    rubric = _load(TIER1_RUBRIC)
    check = vj._support_grip_check(_telemetry(0.1067, 0.0782), rubric)
    ev = vj.JudgeEvaluation(
        mechanics=2, mechanics_reason="m", contacts=2, contacts_reason="c", collisions=2,
        collisions_reason="x", anatomy=2, anatomy_reason="a", readability=2, readability_reason="r",
        telekinesis_flags=[], overall_summary="s",
    )
    out = vj._reconcile_live_evaluation(ev, [], check)
    assert (out.mechanics, out.contacts) == (1, 1)


def test_fallbacks_are_off_unless_opted_in(monkeypatch):
    monkeypatch.delenv("VLM_MODEL_FALLBACKS", raising=False)
    assert vj._gemini_model_chain(vj.DEFAULT_GEMINI_MODEL) == [vj.DEFAULT_GEMINI_MODEL]
    monkeypatch.setenv("VLM_MODEL_FALLBACKS", "none")
    assert vj._gemini_model_chain("gemini-4-helium") == ["gemini-4-helium"]
    monkeypatch.setenv("VLM_MODEL_FALLBACKS", "debug")
    assert len(vj._gemini_model_chain("gemini-4-helium")) > 1


def test_official_judge_is_the_geometry_grader():
    assert _load(REPORT_CONFIG)["official_judge_model"] == vj.GEOMETRY_GRADER_ID == "geometry-grader-v1"
    data_js = (ROOT / "demo_viewer" / "js" / "report" / "data.js").read_text(encoding="utf-8")
    assert f'official_judge_model: "{vj.GEOMETRY_GRADER_ID}"' in data_js


def _run_grader(tmp_path, monkeypatch, argv_extra=(), env=None):
    monkeypatch.delenv("VLM_ENABLED", raising=False)
    monkeypatch.delenv("VLM_DRY_RUN", raising=False)
    for k, v in (env or {}).items():
        monkeypatch.setenv(k, v)
    # Real verifier telemetry of the claude-sonnet-5-5 Tier 1 run (hand ends 78.2 mm from the grip).
    tel = ROOT / "demo_viewer" / "data" / "claude-sonnet-5-5" / "tier1_trigger_discipline" / "telemetry.json"
    sheet = tmp_path / "sheet.png"
    sheet.write_bytes(b"\x89PNG")
    out = tmp_path / "out"
    rc = vj.main(["--telemetry", str(tel), "--contact-sheet", str(sheet), "--rubric", str(TIER1_RUBRIC),
                  "--out-dir", str(out), *argv_extra])
    return rc, _load(out / "judge_report.json")


def test_default_mode_is_offline_geometry_grader(tmp_path, monkeypatch):
    for key in ("GEMINI_API_KEY", "OPENAI_API_KEY", "VLM_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    rc, report = _run_grader(tmp_path, monkeypatch)
    assert rc == 0
    assert (report["mode"], report["model"], report["judge_locked"]) == ("deterministic", "geometry-grader-v1", True)
    # support hand stopped short (78.2 mm > 70.6 mm): mechanics and contacts capped at 1
    assert (report["evaluation"]["mechanics"], report["evaluation"]["contacts"]) == (1, 1)


def test_dry_run_alias_overrides_vlm_opt_in(tmp_path, monkeypatch):
    rc, report = _run_grader(tmp_path, monkeypatch, env={"VLM_ENABLED": "1", "VLM_DRY_RUN": "1"})
    assert rc == 0 and report["mode"] == "deterministic"
