"""Harbor Mistral Vibe agent for task containers without internet.

Uploads a copy of ``mistral-vibe`` built beforehand (it lives under /opt/vibe) from
``VIBE_BUNDLE`` (or ``~/.fps_bench/vibe-home/vibe.tgz``). The key comes from
``MISTRAL_API_KEY`` in the environment of the harbor process.

Images are switched on for models that can see, so they can check their previews
like the other agents; web search is off, like for every other agent.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import override

from harbor.agents.installed.vibe import Vibe
from harbor.environments.base import BaseEnvironment
from harbor.models.agent.context import AgentContext

BLIND = ("zai-glm",)  # models without image input
# Web search and the account's connectors run on Mistral's servers, past the container's network block.
SETTINGS = 'enable_connectors = false\nenable_mcp = false\nenable_model_catalog = false\ndisabled_tools = ["web_search", "web_fetch", "open_url"]\n'


def bundle() -> Path:
    raw = os.environ.get("VIBE_BUNDLE")
    return Path(raw).expanduser() if raw else Path.home() / ".fps_bench" / "vibe-home" / "vibe.tgz"


class VibeOffline(Vibe):
    """Vibe installed from a local archive instead of the internet."""

    @staticmethod
    @override
    def name() -> str:
        return "vibe-offline"

    @override
    async def install(self, environment: BaseEnvironment) -> None:
        await environment.upload_file(str(bundle()), "/tmp/vibe.tgz")
        await self.exec_as_root(environment, command="tar xzf /tmp/vibe.tgz -C / --no-same-owner && chmod -R a+rX /opt/vibe && rm -f /tmp/vibe.tgz")
        await self.exec_as_agent(
            environment,
            command='mkdir -p "$HOME/.local/bin" && ln -sf /opt/vibe/bin/vibe "$HOME/.local/bin/vibe" && "$HOME/.local/bin/vibe" --version',
        )

    @override
    def _build_config_toml(self) -> str:
        sees = "false" if self._model_id.startswith(BLIND) else "true"
        text = super()._build_config_toml()
        extra = f"supports_images = {sees}\nmax_context_length = 1048576\n"
        assert text.count("[[models]]\n") == 1
        text = text.replace("[[models]]\n", "[[models]]\n" + extra)
        return SETTINGS + text

    @override
    def populate_context_post_run(self, context: AgentContext) -> None:
        super().populate_context_post_run(context)
        # Vibe 3 keeps sessions in a format Harbor does not read yet: take the running totals from its journal.
        root = self.logs_dir / "vibe-home" / "logs" / "session" / "unified"
        total = [0, 0, 0]
        for session in root.glob("*/"):
            best = [0, 0, 0]
            for file in session.glob("**/*.json*"):
                for found in re.findall(r'"tokenUsage":\s*(\{[^{}]*\})', file.read_text(encoding="utf-8", errors="replace")):
                    use = json.loads(found)
                    best = max(best, [use.get(k) or 0 for k in ("inputTokens", "cachedInputTokens", "outputTokens")])
            total = [a + b for a, b in zip(total, best)]
        if any(total):
            context.n_input_tokens, context.n_cache_tokens, context.n_output_tokens = total
