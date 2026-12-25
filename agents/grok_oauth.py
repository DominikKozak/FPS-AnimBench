"""Harbor Grok Build agent signed in with an X subscription instead of an API key.

Uploads a pre-downloaded Linux ``grok`` binary and the sign-in file from
``GROK_OAUTH_HOME`` (or ``~/.fps_bench/grok-home``):

    bin/grok         the binary, https://x.ai/cli/grok-<version>-linux-x86_64
    home/auth.json   written by ``grok login --device-auth`` with GROK_HOME=<...>/home

Never forwards ``XAI_API_KEY``, so a run cannot be billed per token.
"""

from __future__ import annotations

import os
import shlex
from pathlib import Path
from typing import override

from harbor.agents.installed.base import with_prompt_template
from harbor.agents.installed.grok_build import GrokBuild
from harbor.environments.base import BaseEnvironment
from harbor.models.agent.context import AgentContext
from harbor.models.trial.paths import EnvironmentPaths

_STAGE = "/tmp/.grok-stage"
_UNSET = "unset XAI_API_KEY GROK_DEPLOYMENT_KEY OPENAI_API_KEY ANTHROPIC_API_KEY"


def grok_home() -> Path:
    raw = os.environ.get("GROK_OAUTH_HOME")
    return Path(raw).expanduser() if raw else Path.home() / ".fps_bench" / "grok-home"


class GrokOAuth(GrokBuild):
    """GrokBuild that uses the subscription sign-in."""

    @staticmethod
    @override
    def name() -> str:
        return "grok-build-oauth"

    @classmethod
    @override
    def check_model_credentials(cls, connection, *, kwargs, env, explicit_env=None):
        for path in (grok_home() / "bin" / "grok", grok_home() / "home" / "auth.json"):
            if not path.is_file() or path.stat().st_size == 0:
                raise FileNotFoundError(f"Missing Grok file: {path}")

    @override
    async def install(self, environment: BaseEnvironment) -> None:
        # The container has no internet, so nothing is downloaded or installed with apt.
        await environment.upload_file(str(grok_home() / "bin" / "grok"), "/tmp/grok-custom")
        try:
            await self.exec_as_root(environment, command="chmod 755 /tmp/grok-custom")
            await self.exec_as_agent(
                environment,
                command='mkdir -p "$HOME/.grok/bin" && cp /tmp/grok-custom "$HOME/.grok/bin/grok" && "$HOME/.grok/bin/grok" --version',
            )
        finally:
            await self.exec_as_root(environment, command="rm -f /tmp/grok-custom")

    @override
    async def configure(self, environment: BaseEnvironment) -> None:
        await super().configure(environment)
        await self.exec_as_root(environment, command=f"rm -rf {_STAGE} && mkdir -p {_STAGE}")
        try:
            await environment.upload_file(str(grok_home() / "home" / "auth.json"), f"{_STAGE}/auth.json")
            if environment.default_user is not None:
                await self.exec_as_root(environment, command=f"chown -R {shlex.quote(str(environment.default_user))} {_STAGE}")
            await self.exec_as_agent(
                environment,
                command=f'mkdir -p "$HOME/.grok" && cp {_STAGE}/auth.json "$HOME/.grok/auth.json" && chmod 600 "$HOME/.grok/auth.json"',
            )
        finally:
            await self.exec_as_root(environment, command=f"rm -rf {_STAGE}")

    @with_prompt_template
    @override
    async def run(self, instruction: str, environment: BaseEnvironment, context: AgentContext) -> None:
        logs = EnvironmentPaths.agent_dir
        env = {
            "GROK_DISABLE_AUTOUPDATER": "1",
            "GROK_LOG_FILE": (logs / self._CLI_LOG_FILENAME).as_posix(),
            "RUST_LOG": "warn",
        }
        await self.exec_as_agent(environment, command=self._build_write_config_command())
        try:
            await self.exec_as_agent(environment, command=f"{_UNSET}\n{self._build_run_script(shlex.quote(instruction))}", env=env)
        finally:
            # Only the session is copied out, never the sign-in file.
            try:
                target = (logs / "sessions").as_posix()
                await self.exec_as_agent(
                    environment,
                    command=f'if [ -d "$HOME/.grok/sessions" ]; then rm -rf {target}; cp -R "$HOME/.grok/sessions" {target}; fi',
                )
            except Exception:
                self.logger.debug("Failed to copy grok session files", exc_info=True)
