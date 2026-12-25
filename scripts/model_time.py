#!/usr/bin/env python3
"""How long the model itself worked in a run: reasoning and writing, without the Blender work on the test computer.

    uv run python scripts/model_time.py "jobs/v02_*"

Each agent keeps different records, so each has its own reader. Every reader returns seconds, or None when the record is missing.
"""

from __future__ import annotations

import glob
import json
import re
import sys
from datetime import datetime
from pathlib import Path


def _lines(path: Path):
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(row, dict):
            yield row


def _time(raw: str) -> float:
    return datetime.fromisoformat(raw.replace("Z", "+00:00")).timestamp()


def claude(agent: Path) -> float | None:
    """Claude Code reports the time spent in model calls."""
    ms = [r["duration_api_ms"] for r in _lines(agent / "claude-code.txt") if r.get("type") == "result" and r.get("duration_api_ms")]
    return ms[-1] / 1000 if ms else None


def grok(agent: Path) -> float | None:
    """From asking the model to its first tool call, or to the end of the turn."""
    total, asked = 0.0, None
    files = sorted(agent.glob("sessions/*/*/events.jsonl"))
    for file in files:
        for row in _lines(file):
            kind = row.get("type")
            if row.get("phase") == "waiting_for_model" and asked is None:
                asked = _time(row["ts"])
            elif asked is not None and (row.get("phase") == "tool_execution" or kind in ("tool_started", "turn_ended")):
                total, asked = total + _time(row["ts"]) - asked, None
    return total if files else None


def gemini(agent: Path) -> float | None:
    """From the end of the last tool to the start of the next one."""
    file = agent / "antigravity-cli.trajectory.jsonl"
    if not file.is_file():
        return None
    total, free = 0.0, None
    for row in _lines(file):
        span = re.match(r"Created At: (\S+)\s+Completed At: (\S+)", row.get("content") or "")
        if span:
            start, end = _time(span[1]), _time(span[2])
            if free is not None:
                total += max(0.0, start - free)
            free = max(free or end, end)
        elif free is None and row.get("created_at"):
            free = _time(row["created_at"])
    return total


def _items(node):
    if isinstance(node, dict):
        if node.get("type") in ("message", "reasoning", "effect") and node.get("createdAt") and node.get("id"):
            yield node
        node = list(node.values())
    if isinstance(node, list):
        for value in node:
            yield from _items(value)


def vibe(agent: Path) -> float | None:
    """Vibe dates an answer when it is complete, and a tool ("effect") again when it ends: the model works from there to the next answer."""
    total, folders = 0.0, sorted(p for p in agent.glob("vibe-home/logs/session/unified/*") if p.is_dir())
    for folder in folders:
        made, done = {}, {}
        for file in [*folder.glob("chunks/*.json"), *folder.glob("journal/*.jsonl")]:
            for line in file.read_text(encoding="utf-8", errors="replace").splitlines():
                try:
                    items = list(_items(json.loads(line)))
                except json.JSONDecodeError:
                    continue
                for item in items:
                    made[item["id"]] = int(item["createdAt"]) / 1000
                    done[item["id"]] = max(done.get(item["id"], 0), int(item.get("updatedAt") or item["createdAt"]) / 1000)
        free = None
        for key in sorted(made, key=made.get):
            if free is not None:
                total += max(0.0, made[key] - free)
            free = max(free or 0.0, done[key])
    return total if folders else None


def model_seconds(trial: Path) -> float | None:
    agent = Path(trial) / "agent"
    for name, reader in (("claude-code.txt", claude), ("grok-build.txt", grok), ("antigravity-stream.jsonl", gemini), ("vibe-home", vibe)):
        if (agent / name).exists():
            return reader(agent)
    return None


def main() -> int:
    for trial in sorted(Path(p) for pattern in sys.argv[1:] for p in glob.glob(f"{pattern}/*__*")):
        phase = json.loads((trial / "result.json").read_text(encoding="utf-8")).get("agent_execution") if (trial / "result.json").is_file() else None
        seconds = model_seconds(trial)
        if phase and phase.get("finished_at") and seconds is not None:
            whole = _time(phase["finished_at"]) - _time(phase["started_at"])
            print(f"{trial.parent.name:28s} {trial.name.split('__')[0]:20s} model {seconds / 60:5.1f} min of {whole / 60:5.1f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
