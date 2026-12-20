"""Harbor Antigravity CLI agent authenticated via a local Google AI Pro OAuth home.

Runs the pre-downloaded Linux ``agy`` binary and uploads only the minimal OAuth
and onboarding state from ``AGY_OAUTH_HOME`` (or ``~/.fps_bench/agy-home``).
Never forwards or relies on ``GEMINI_API_KEY`` / ``GOOGLE_API_KEY`` / ADC.
"""

from __future__ import annotations

import os
import shlex
from pathlib import Path
from typing import Any, override

from pydantic import Field

from harbor.agents.agent_auth_resolution import ResolvedModelConnection
from harbor.agents.installed.antigravity_cli import (
    AntigravityCli,
    AntigravityCliOptions,
)
from harbor.agents.installed.base import with_prompt_template
from harbor.environments.base import BaseEnvironment
from harbor.models.agent.context import AgentContext

_FORBIDDEN_AUTH_ENV = (
    "GEMINI_API_KEY",
    "GOOGLE_API_KEY",
    "GOOGLE_GEMINI_BASE_URL",
    "AGY_ADC_AUTH",
    "AGY_LLM_GATEWAY_URL",
    "AGY_LLM_GATEWAY_API_KEY",
    "GOOGLE_APPLICATION_CREDENTIALS",
)

_UNSET_AUTH_ENV = (
    "GEMINI_API_KEY",
    "GOOGLE_API_KEY",
    "AGY_ADC_AUTH",
    "GOOGLE_GEMINI_BASE_URL",
)

_ENV_UNSET_PREFIX = "env " + " ".join(f"-u {name}" for name in _UNSET_AUTH_ENV)

_OAUTH_STAGE_DIR = "/tmp/.agy-oauth-stage"


class AntigravityOAuthOptions(AntigravityCliOptions):
    agy_home: str | None = Field(
        default=None,
        description=(
            "Host directory with Linux agy binary and OAuth state "
            "(default: AGY_OAUTH_HOME or ~/.fps_bench/agy-home)."
        ),
    )


class AntigravityOAuthCli(AntigravityCli):
    """Subclass of AntigravityCli that authenticates via local OAuth state."""

    options_model = AntigravityOAuthOptions
    options: AntigravityOAuthOptions

    _MODEL_LIST_TIMEOUT_SEC = 30

    _OAUTH_REQUIRED_FILES = (
        ".gemini/antigravity-cli/antigravity-oauth-token-unified",
    )
    _OAUTH_OPTIONAL_FILES = (
        ".gemini/antigravity-cli/antigravity-oauth-token-unified-session",
        ".gemini/antigravity-cli/installation_id",
        ".gemini/antigravity-cli/jetski_state.pbtxt",
        ".gemini/antigravity-cli/cache/onboarding.json",
        ".gemini/antigravity-cli/cache/default_project_id.txt",
        ".gemini/config/config.json",
        ".gemini/config/projects/default-cli-project.json",
    )
    _SECRET_FILES = frozenset(
        {
            ".gemini/antigravity-cli/antigravity-oauth-token-unified",
            ".gemini/antigravity-cli/antigravity-oauth-token-unified-session",
        }
    )

    @staticmethod
    @override
    def name() -> str:
        return "antigravity-cli-oauth"

    @classmethod
    def _resolve_agy_home(
        cls,
        *,
        kwargs: dict[str, Any] | None = None,
        env: dict[str, str] | None = None,
    ) -> Path:
        raw = None
        if kwargs:
            raw = kwargs.get("agy_home")
        if not raw and env:
            raw = env.get("AGY_OAUTH_HOME")
        if not raw:
            raw = os.environ.get("AGY_OAUTH_HOME")
        if raw:
            return Path(str(raw)).expanduser()
        return Path.home() / ".fps_bench" / "agy-home"

    def _agy_home(self) -> Path:
        raw = self.options.agy_home or self._get_env("AGY_OAUTH_HOME")
        if raw:
            return Path(str(raw)).expanduser()
        return Path.home() / ".fps_bench" / "agy-home"

    @override
    def _use_adc_auth(self) -> bool:
        return False

    @staticmethod
    @override
    def _parse_model_name_for_connection(
        model_name: str, *, skip_model_parsing: bool = False
    ) -> tuple[str | None, str]:
        if not skip_model_parsing and "/" in model_name:
            prefix, rest = model_name.split("/", 1)
            if prefix in {"google", "gemini"} and rest:
                return ("google", rest)
        elif not skip_model_parsing and "/" not in model_name:
            return ("google", model_name)
        return AntigravityCli._parse_model_name_for_connection(
            model_name, skip_model_parsing=skip_model_parsing
        )

    @classmethod
    @override
    def resolve_model_connection_config(
        cls, model_name, resolve_env, **connection_kwargs
    ) -> ResolvedModelConnection:
        skip_model_parsing = bool(connection_kwargs.get("skip_model_parsing", False))
        provider: str | None = None
        model_id: str | None = None
        if model_name:
            provider, model_id = cls._parse_model_name_for_connection(
                model_name, skip_model_parsing=skip_model_parsing
            )
        return ResolvedModelConnection(
            provider=provider or "google",
            model_id=model_id,
            api_key=None,
            inferred_base_url=None,
            resolved_base_url=None,
            candidate_base_url=None,
            can_configure_base_url=False,
        )

    @classmethod
    @override
    def check_model_credentials(cls, connection, *, kwargs, env, explicit_env=None):
        agy_home = cls._resolve_agy_home(kwargs=kwargs, env=env)
        if not agy_home.is_dir():
            raise FileNotFoundError(
                f"Antigravity OAuth home directory does not exist: {agy_home}"
            )
        for rel in cls._OAUTH_REQUIRED_FILES:
            token_path = agy_home / rel
            if not token_path.is_file():
                raise FileNotFoundError(
                    f"Missing required Antigravity OAuth file: {token_path}"
                )
            if token_path.stat().st_size == 0:
                raise ValueError(
                    f"Required Antigravity OAuth file is empty: {token_path}"
                )
        if not kwargs.get("skip_install"):
            binary_raw = kwargs.get("binary_path")
            binary_path = (
                Path(str(binary_raw)).expanduser()
                if binary_raw
                else agy_home / ".local" / "bin" / "agy"
            )
            if not binary_path.is_file():
                raise FileNotFoundError(
                    f"Missing Linux agy binary: {binary_path}"
                )

    @override
    def _sanitize_auth_extra_env(self) -> None:
        for key in _FORBIDDEN_AUTH_ENV:
            self._extra_env.pop(key, None)

    @property
    @override
    def extra_env(self) -> dict[str, str]:
        env = dict(super().extra_env)
        for key in _FORBIDDEN_AUTH_ENV:
            env.pop(key, None)
        env["AGY_CLI_DISABLE_AUTO_UPDATE"] = "true"
        return env

    @override
    async def install(self, environment: BaseEnvironment) -> None:
        # Never call super().install(): it runs ensure_system_dependencies(("ca_certificates",)),
        # which invokes apt-get update unconditionally and fails in no-network containers.
        binary_path = (
            Path(self.options.binary_path).expanduser()
            if self.options.binary_path
            else self._agy_home() / ".local" / "bin" / "agy"
        )
        if not binary_path.is_file():
            raise FileNotFoundError(f"Missing Linux agy binary: {binary_path}")

        await environment.upload_file(str(binary_path), "/tmp/agy-custom")
        try:
            await self.exec_as_root(environment, command="chmod 755 /tmp/agy-custom")
            await self.exec_as_agent(
                environment,
                command=(
                    'mkdir -p "$HOME/.local/bin" && '
                    'rm -f "$HOME/.local/bin/agy" && '
                    'cp /tmp/agy-custom "$HOME/.local/bin/agy" && '
                    'chmod 755 "$HOME/.local/bin/agy"'
                ),
            )
        finally:
            await self.exec_as_root(environment, command="rm -f /tmp/agy-custom")

        result = await self.exec_as_agent(
            environment,
            command="$HOME/.local/bin/agy --version",
            env={"AGY_CLI_DISABLE_AUTO_UPDATE": "true"},
        )
        if self._version and self.parse_version(result.stdout or "") != self._version:
            raise RuntimeError(
                f"Expected Antigravity CLI {self._version}, got {result.stdout!r}"
            )

    @override
    async def configure(self, environment: BaseEnvironment) -> None:
        agy_home = self._agy_home()
        uploads: list[tuple[str, Path]] = []

        for rel in self._OAUTH_REQUIRED_FILES:
            src = agy_home / rel
            if not src.is_file() or src.stat().st_size == 0:
                raise FileNotFoundError(
                    f"Missing or empty required Antigravity OAuth file: {src}"
                )
            uploads.append((rel, src))

        for rel in self._OAUTH_OPTIONAL_FILES:
            src = agy_home / rel
            if src.is_file():
                uploads.append((rel, src))

        await self.exec_as_root(
            environment,
            command=(
                f"rm -rf {_OAUTH_STAGE_DIR} && "
                f"mkdir -p {_OAUTH_STAGE_DIR}/.gemini/antigravity-cli/cache "
                f"{_OAUTH_STAGE_DIR}/.gemini/config/projects"
            ),
        )
        try:
            for rel, src in uploads:
                await environment.upload_file(str(src), f"{_OAUTH_STAGE_DIR}/{rel}")

            if environment.default_user is not None:
                owner = shlex.quote(str(environment.default_user))
                await self.exec_as_root(
                    environment,
                    command=f"chown -R {owner} {_OAUTH_STAGE_DIR}",
                )

            copy_cmds = [
                'mkdir -p "$HOME/.gemini/antigravity-cli/cache" "$HOME/.gemini/config/projects"',
            ]
            for rel, _src in uploads:
                staged = shlex.quote(f"{_OAUTH_STAGE_DIR}/{rel}")
                dest = f'"$HOME/{rel}"'
                copy_cmds.append(f"cp -- {staged} {dest}")
                if rel in self._SECRET_FILES:
                    copy_cmds.append(f"chmod 600 {dest}")

            await self.exec_as_agent(
                environment,
                command=" && ".join(copy_cmds),
            )
        finally:
            await self.exec_as_root(
                environment,
                command=f"rm -rf {_OAUTH_STAGE_DIR}",
            )

    @override
    def _build_settings_config(
        self, model: str | None = None, register_model: bool = True
    ) -> dict[str, Any]:
        config: dict[str, Any] = {}

        if self.mcp_servers:
            servers = {}
            for server in self.mcp_servers:
                if server.transport == "stdio":
                    servers[server.name] = {
                        "command": server.command,
                        "args": server.args,
                    }
                elif server.transport == "streamable-http":
                    servers[server.name] = {"httpUrl": server.url}
                else:  # sse
                    servers[server.name] = {"url": server.url}
            config["mcpServers"] = servers

        if model and register_model:
            config["customModelsConfig"] = {
                "customModels": {model: {"modelName": model}}
            }

        # Never set modelProvider: omitting it selects OAuth.
        config["allowNonWorkspaceAccess"] = True
        config["trustedWorkspaces"] = ["/workspace"]
        config["experimental"] = {"skills": True}
        return config

    @with_prompt_template
    @override
    async def run(
        self,
        instruction: str,
        environment: BaseEnvironment,
        context: AgentContext,
    ) -> None:
        escaped_instruction = shlex.quote(instruction)

        if not self.model_name:
            raise ValueError("Model name is required")
        _provider, model = self._parse_model_name(self.model_name)

        env: dict[str, str] = {
            "GEMINI_CLI_TRUST_WORKSPACE": "true",
            "AGY_CLI_DISABLE_AUTO_UPDATE": "true",
        }
        env.update(self._forwarded_cli_env())
        for key in _FORBIDDEN_AUTH_ENV:
            env.pop(key, None)

        skills_command = self._build_register_skills_command()
        if skills_command:
            await self.exec_as_agent(environment, command=skills_command)

        await self.exec_as_agent(
            environment,
            command=self._build_settings_command(
                model, register_model=False, activate_mcp=False
            ),
        )

        # Default to False under OAuth so built-in slugs do not hit the
        # custom-model request path if model discovery fails or times out.
        register_model = False
        if model:
            try:
                listing = await self.exec_as_agent(
                    environment,
                    command=f"{_ENV_UNSET_PREFIX} $HOME/.local/bin/agy models </dev/null",
                    env=env,
                    timeout_sec=self._MODEL_LIST_TIMEOUT_SEC,
                )
                known = self._parse_known_models(listing.stdout or "")
                if known:
                    register_model = not self._model_is_known(model, known)
            except Exception:
                self.logger.debug("agy models listing failed; keeping register_model=False")

        await self.exec_as_agent(
            environment,
            command=self._build_settings_command(model, register_model=register_model),
        )

        cli_flags = self.build_cli_flags()
        extra_flags = (cli_flags + " ") if cli_flags else ""
        model_flag = f"--model {shlex.quote(model)} " if model else ""
        effort_flag = (
            f"--effort {shlex.quote(self.options.reasoning_effort)} "
            if self.options.reasoning_effort
            else ""
        )

        marker_created = False
        try:
            await self.exec_as_agent(environment, command=f"touch {self._RUN_MARKER}")
            marker_created = True
        except Exception:
            self.logger.debug("run marker creation failed; collecting unscoped")

        try:
            await self.exec_as_agent(
                environment,
                command=(
                    f"{_ENV_UNSET_PREFIX} "
                    f"$HOME/.local/bin/agy --dangerously-skip-permissions "
                    f"--print-timeout {self._PRINT_TIMEOUT} "
                    f"--output-format stream-json "
                    f'--add-dir "$PWD" '
                    f"{model_flag}{effort_flag}{extra_flags}--prompt={escaped_instruction} "
                    f"2>/logs/agent/{self._STDERR_LOG_FILENAME} </dev/null "
                    f"| tee /logs/agent/{self._STREAM_LOG_FILENAME}; "
                    f"rc=$?; if [ $rc -ne 0 ]; then "
                    f"tail -c {self._STDERR_REPLAY_BYTES} "
                    f"/logs/agent/{self._STDERR_LOG_FILENAME} >&2; fi; "
                    f"exit $rc"
                ),
                env=env,
            )
        finally:
            try:
                await self.exec_as_agent(
                    environment,
                    command=self._build_collect_trajectory_command(
                        scoped=marker_created
                    ),
                )
            except Exception:
                pass
