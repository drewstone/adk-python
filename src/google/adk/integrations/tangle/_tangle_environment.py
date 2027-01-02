# Copyright 2026 Google LLC
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Tangle sandbox code execution environment."""

from __future__ import annotations

import asyncio
import logging
import os
from pathlib import Path
from pathlib import PurePosixPath
from typing import TYPE_CHECKING

from typing_extensions import override

from ...environment._base_environment import BaseEnvironment
from ...environment._base_environment import ExecutionResult
from ...environment._base_environment import resolve_sandbox_path

if TYPE_CHECKING:
  from tangle_sandbox import AsyncSandbox
  from tangle_sandbox import AsyncSandboxInstance
  from tangle_sandbox import CreateSandboxOptions

  from ...agents.context import Context

logger = logging.getLogger("google_adk." + __name__)

_DEFAULT_TIMEOUT = 300
_SANDBOX_HOME = "/home/agent"
_TIMEOUT_EXIT_CODE = -1
_TIMEOUT_CODES = frozenset({"TIMEOUT", "PROCESS_TIMEOUT"})
_MISSING_FILE_CODES = frozenset({"NOT_FOUND"})
# Python box.exec waits at most 600 seconds. Longer or untimed commands use
# box.process.spawn instead.
_EXEC_MAX_SECONDS = 600


class TangleEnvironment(BaseEnvironment):
  """A persistent remote workspace backed by a Tangle sandbox.

  Provides file CRUD and shell execution inside an isolated remote sandbox.
  One sandbox is created on ``initialize()`` and deleted on ``close()``.

  The sandbox is created with ``agent=False`` so ADK remains the agent and
  Tangle supplies the machine. Commands and files use ``/home/agent``.

  Requires the ``tangle`` extra: ``pip install google-adk[tangle]``.
  """

  def __init__(
      self,
      *,
      environment: str | None = None,
      runtime: str | None = None,
      timeout: int = _DEFAULT_TIMEOUT,
      api_key: str | None = None,
      base_url: str | None = None,
      env_vars: dict[str, str] | None = None,
      max_spend_usd: float | None = None,
  ):
    """Create a Tangle environment.

    Args:
      environment: Catalog environment, template, or image reference passed to
        ``AsyncSandbox.create``. ``None`` uses the platform default.
      runtime: ``docker`` or ``firecracker``. ``None`` uses the platform
        default.
      timeout: Sandbox ``max_lifetime_seconds``. When the interval ends the
        sandbox stops and keeps its disk. Defaults to 300 seconds.
      api_key: Tangle API key. If ``None``, ``TANGLE_API_KEY`` is used.
      base_url: Sandbox API URL. If ``None``, the SDK default host is used.
      env_vars: Environment variables set inside the sandbox.
      max_spend_usd: Optional spend cap for the sandbox lifetime.

    Raises:
      ValueError: If ``runtime`` is set and is not ``docker`` or
        ``firecracker``.
    """
    if runtime is not None and runtime not in ("docker", "firecracker"):
      raise ValueError("runtime must be 'docker' or 'firecracker'")
    self._environment = environment
    self._runtime = runtime
    self._timeout = timeout
    self._api_key = api_key
    self._base_url = base_url
    self._env_vars = env_vars
    self._max_spend_usd = max_spend_usd
    self._sandbox: AsyncSandboxInstance | None = None
    self._client: AsyncSandbox | None = None

  @property
  @override
  def working_dir(self) -> Path:
    # Documented default directory for a sandbox created without git.
    return Path(_SANDBOX_HOME)

  @override
  async def initialize(self, *, ctx: Context | None = None) -> None:
    if self._sandbox is not None:
      return
    self._sandbox = await self._create_sandbox()
    self._is_initialized = True

  @override
  async def close(self) -> None:
    sandbox = self._sandbox
    client = self._client
    self._sandbox = None
    self._client = None
    self._is_initialized = False
    if sandbox is not None:
      await sandbox.delete()
    if client is not None:
      await client.close()

  @override
  async def execute(
      self,
      command: str,
      *,
      timeout: float | None = None,
      ctx: Context | None = None,
  ) -> ExecutionResult:
    if timeout is not None and timeout < 0:
      raise ValueError("timeout must be non-negative or None")

    sandbox = await self._ensure_sandbox()
    # Python exec cannot wait longer than 600 seconds. An omitted timeout
    # means no limit, so that path also uses a background process.
    if timeout is None or timeout > _EXEC_MAX_SECONDS:
      return await self._execute_with_process(sandbox, command, timeout)
    return await self._execute_with_exec(sandbox, command, timeout)

  @override
  async def read_file(
      self,
      path: str | os.PathLike[str],
      *,
      ctx: Context | None = None,
  ) -> bytes:
    from tangle_sandbox import NotFoundError
    from tangle_sandbox import SandboxError

    resolved = self._resolve_path(path)
    sandbox = await self._ensure_sandbox()
    try:
      content = await sandbox.fs.download(resolved)
    except NotFoundError as e:
      raise FileNotFoundError(resolved) from e
    except SandboxError as e:
      if e.code in _MISSING_FILE_CODES or e.status == 404:
        raise FileNotFoundError(resolved) from e
      raise
    if not isinstance(content, bytes):
      # download() returns bytes when local_path is omitted.
      raise TypeError("Tangle download did not return file bytes")
    return content

  @override
  async def write_file(
      self,
      path: str | os.PathLike[str],
      content: str | bytes,
      *,
      ctx: Context | None = None,
  ) -> None:
    resolved = self._resolve_path(path)
    sandbox = await self._ensure_sandbox()
    if isinstance(content, str):
      # Text write creates missing parent directories.
      await sandbox.write(resolved, content)
      return
    # Binary content uses the documented byte upload path.
    await sandbox.fs.upload_data(resolved, content)

  async def _execute_with_exec(
      self,
      sandbox: AsyncSandboxInstance,
      command: str,
      timeout: float,
  ) -> ExecutionResult:
    from tangle_sandbox import ExecOptions
    from tangle_sandbox import SandboxError
    from tangle_sandbox import TimeoutError as TangleTimeoutError

    timeout_ms = self._command_timeout_ms(timeout)
    try:
      result = await sandbox.exec(
          command,
          ExecOptions(cwd=_SANDBOX_HOME, timeout_ms=timeout_ms),
      )
    except TangleTimeoutError:
      return ExecutionResult(exit_code=_TIMEOUT_EXIT_CODE, timed_out=True)
    except SandboxError as e:
      if e.code in _TIMEOUT_CODES:
        return ExecutionResult(exit_code=_TIMEOUT_EXIT_CODE, timed_out=True)
      raise

    return ExecutionResult(
        exit_code=result.exit_code,
        stdout=result.stdout,
        # Python exec merges stderr into stdout, so stderr is empty.
        stderr=result.stderr,
    )

  async def _execute_with_process(
      self,
      sandbox: AsyncSandboxInstance,
      command: str,
      timeout: float | None,
  ) -> ExecutionResult:
    timeout_ms = None if timeout is None else self._command_timeout_ms(timeout)
    process = await sandbox.process.spawn(
        command,
        cwd=_SANDBOX_HOME,
        timeout_ms=timeout_ms,
    )
    stdout: list[str] = []
    stderr: list[str] = []

    async def collect() -> int:
      async for entry in process.logs():
        if entry.type == "stdout":
          stdout.append(entry.data)
        elif entry.type == "stderr":
          stderr.append(entry.data)
      return await process.wait()

    try:
      if timeout is None:
        exit_code = await collect()
      else:
        exit_code = await asyncio.wait_for(collect(), timeout=timeout)
    except TimeoutError:
      await process.kill("SIGKILL", tree=True)
      return ExecutionResult(
          exit_code=_TIMEOUT_EXIT_CODE,
          stdout="".join(stdout),
          stderr="".join(stderr),
          timed_out=True,
      )

    return ExecutionResult(
        exit_code=exit_code,
        stdout="".join(stdout),
        stderr="".join(stderr),
    )

  async def _create_sandbox(self) -> AsyncSandboxInstance:
    try:
      from tangle_sandbox import AsyncSandbox
      from tangle_sandbox import PartialFailureError
    except ImportError as e:
      raise ImportError(
          "The tangle-sandbox package is required to use TangleEnvironment."
          " Install it with `pip install google-adk[tangle]`."
      ) from e

    if self._client is None:
      self._client = AsyncSandbox(
          api_key=self._api_key,
          base_url=self._base_url,
      )

    try:
      return await self._client.create(self._create_options())
    except PartialFailureError as e:
      await self._delete_partial_sandbox(e)
      raise

  async def _delete_partial_sandbox(self, error: BaseException) -> None:
    resource_id = getattr(error, "resource_id", None)
    if not isinstance(resource_id, str) or self._client is None:
      return
    try:
      sandbox = await self._client.get(resource_id)
      if sandbox is not None:
        await sandbox.delete()
    except Exception:  # pylint: disable=broad-exception-caught
      logger.warning(
          "Failed to delete Tangle sandbox %s after a partial create",
          resource_id,
          exc_info=True,
      )

  async def _ensure_sandbox(self) -> AsyncSandboxInstance:
    from tangle_sandbox import NotFoundError
    from tangle_sandbox import SandboxStatus

    sandbox = self._sandbox
    if sandbox is None:
      raise RuntimeError("Sandbox is not started. Call initialize() first.")

    try:
      await sandbox.refresh()
    except NotFoundError:
      logger.warning(
          "Tangle sandbox is gone; creating a fresh sandbox. Workspace state"
          " (installed packages and files) has been lost."
      )
      self._sandbox = await self._create_sandbox()
      return self._sandbox

    status = sandbox.status
    if status == SandboxStatus.RUNNING:
      return sandbox
    if status == SandboxStatus.STOPPED:
      # Stop keeps the disk. Resume, then wait until commands are accepted.
      await sandbox.resume()
      await sandbox.wait_for(SandboxStatus.RUNNING)
      return sandbox
    if status in (
        SandboxStatus.PENDING,
        SandboxStatus.PROVISIONING,
    ):
      await sandbox.wait_for(SandboxStatus.RUNNING)
      return sandbox

    logger.warning(
        "Tangle sandbox is %s; creating a fresh sandbox. Workspace state"
        " (installed packages and files) has been lost.",
        status.value,
    )
    try:
      await sandbox.delete()
    except Exception:  # pylint: disable=broad-exception-caught
      logger.warning(
          "Failed to delete unusable Tangle sandbox before recreate",
          exc_info=True,
      )
    self._sandbox = await self._create_sandbox()
    return self._sandbox

  def _create_options(self) -> CreateSandboxOptions:
    """Build create options for a command-and-file sandbox.

    ``tangle-sandbox`` 0.2.1 uses ``agent=False`` for a machine with files
    and commands and no coding agent. ``CreateSandboxOptions`` has no
    ``privilege`` field.
    """
    from typing import cast

    from tangle_sandbox import CreateSandboxOptions
    from tangle_sandbox import SandboxRuntime

    runtime: SandboxRuntime | None = None
    if self._runtime is not None:
      runtime = cast(SandboxRuntime, self._runtime)  # validated in __init__

    return CreateSandboxOptions(
        agent=False,
        max_lifetime_seconds=self._timeout,
        environment=self._environment,
        runtime=runtime,
        env=self._env_vars,
        max_spend_usd=self._max_spend_usd,
    )

  def _command_timeout_ms(self, timeout: float) -> int:
    timeout_ms = int(timeout * 1000)
    if timeout_ms <= 0:
      raise ValueError("timeout must be greater than 0")
    return timeout_ms

  def _resolve_path(self, path: str | os.PathLike[str]) -> str:
    """Resolve a file path and keep it inside ``/home/agent``."""
    resolved = resolve_sandbox_path(path, workspace_root=_SANDBOX_HOME)
    resolved_path = PurePosixPath(resolved)
    home = PurePosixPath(_SANDBOX_HOME)
    if resolved_path != home and not resolved_path.is_relative_to(home):
      raise ValueError(f"Path escapes working directory: {path}")
    return resolved
