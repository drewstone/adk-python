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

"""Tests for TangleEnvironment."""

from dataclasses import fields
from pathlib import Path
from unittest import mock

from google.adk.integrations.tangle._tangle_environment import TangleEnvironment
import pytest
from tangle_sandbox import CreateSandboxOptions
from tangle_sandbox import ExecResult
from tangle_sandbox import NotFoundError
from tangle_sandbox import PartialFailureError
from tangle_sandbox import SandboxStatus
from tangle_sandbox import TimeoutError as TangleTimeoutError


def _make_sandbox(*, status: SandboxStatus = SandboxStatus.RUNNING):
  """Build a mock AsyncSandboxInstance with async method stubs."""
  sandbox = mock.MagicMock(name="AsyncSandboxInstance")
  sandbox.status = status
  sandbox.refresh = mock.AsyncMock()
  sandbox.resume = mock.AsyncMock()
  sandbox.wait_for = mock.AsyncMock()
  sandbox.delete = mock.AsyncMock()
  sandbox.exec = mock.AsyncMock()
  sandbox.write = mock.AsyncMock()
  sandbox.fs = mock.MagicMock()
  sandbox.fs.download = mock.AsyncMock()
  sandbox.fs.upload_data = mock.AsyncMock()
  return sandbox


@pytest.fixture(name="sandbox")
def _sandbox() -> mock.MagicMock:
  return _make_sandbox()


@pytest.fixture(name="client_patch")
def _client_patch(sandbox: mock.MagicMock):
  """Patch AsyncSandbox to return a mock client."""
  mock_client = mock.MagicMock(name="AsyncSandbox")
  mock_client.create = mock.AsyncMock(return_value=sandbox)
  mock_client.get = mock.AsyncMock(return_value=sandbox)
  mock_client.close = mock.AsyncMock()

  with mock.patch("tangle_sandbox.AsyncSandbox", autospec=True) as mock_class:
    mock_class.return_value = mock_client
    yield mock_class


async def test_initialize_creates_sandbox(client_patch, sandbox):
  env = TangleEnvironment(
      environment="universal",
      runtime="firecracker",
      timeout=120,
      env_vars={"A": "1"},
      max_spend_usd=0.5,
  )
  assert env.is_initialized is False
  await env.initialize()
  assert env.is_initialized is True

  client_patch.assert_called_once()
  client = client_patch.return_value
  client.create.assert_awaited_once()
  args, kwargs = client.create.call_args
  assert not kwargs
  options = args[0]
  option_names = {field.name for field in fields(CreateSandboxOptions)}
  if "agent" in option_names:
    assert options.agent is False
  else:
    assert options.bare is True
  assert options.environment == "universal"
  assert options.runtime == "firecracker"
  assert options.max_lifetime_seconds == 120
  assert options.env == {"A": "1"}
  assert options.max_spend_usd == 0.5


def test_invalid_runtime_raises():
  with pytest.raises(ValueError, match="runtime must be"):
    TangleEnvironment(runtime="kvm")


async def test_initialize_is_idempotent(client_patch, sandbox):
  env = TangleEnvironment()
  await env.initialize()
  await env.initialize()
  client_patch.return_value.create.assert_awaited_once()


async def test_close_deletes_sandbox_and_is_idempotent(client_patch, sandbox):
  env = TangleEnvironment()
  await env.initialize()
  await env.close()
  sandbox.delete.assert_awaited_once()
  client_patch.return_value.close.assert_awaited_once()
  assert env.is_initialized is False
  await env.close()
  sandbox.delete.assert_awaited_once()


async def test_working_dir_is_known_before_initialize():
  env = TangleEnvironment()
  assert env.working_dir == Path("/home/agent")


async def test_execute_before_initialize_raises():
  env = TangleEnvironment()
  with pytest.raises(RuntimeError):
    await env.execute("echo hi")


async def test_execute_success(client_patch, sandbox):
  sandbox.exec.return_value = ExecResult(exit_code=0, stdout="out", stderr="")
  env = TangleEnvironment(timeout=200)
  await env.initialize()

  result = await env.execute("echo out")

  assert result.exit_code == 0
  assert result.stdout == "out"
  assert result.stderr == ""
  assert result.timed_out is False
  sandbox.refresh.assert_awaited()
  args, _ = sandbox.exec.call_args
  assert args[0] == "echo out"
  options = args[1]
  assert options.cwd == "/home/agent"
  assert options.timeout_ms == 200000


async def test_execute_nonzero_exit_is_normal_result(client_patch, sandbox):
  sandbox.exec.return_value = ExecResult(
      exit_code=2, stdout="partial\nboom\n", stderr=""
  )
  env = TangleEnvironment()
  await env.initialize()

  result = await env.execute("false")

  assert result.exit_code == 2
  assert result.stdout == "partial\nboom\n"
  assert result.timed_out is False


async def test_execute_timeout(client_patch, sandbox):
  sandbox.exec.side_effect = TangleTimeoutError("too slow")
  env = TangleEnvironment()
  await env.initialize()

  result = await env.execute("sleep 999", timeout=1)

  assert result.timed_out is True
  assert result.exit_code == -1


async def test_read_file_returns_bytes(client_patch, sandbox):
  sandbox.fs.download.return_value = b"data"
  env = TangleEnvironment()
  await env.initialize()

  data = await env.read_file("notes.txt")

  assert data == b"data"
  sandbox.fs.download.assert_awaited_once_with("/home/agent/notes.txt")


async def test_read_file_absolute_path_passthrough(client_patch, sandbox):
  sandbox.fs.download.return_value = b"x"
  env = TangleEnvironment()
  await env.initialize()

  await env.read_file("/etc/hostname")

  sandbox.fs.download.assert_awaited_once_with("/etc/hostname")


async def test_read_file_missing_raises(client_patch, sandbox):
  sandbox.fs.download.side_effect = NotFoundError("nope")
  env = TangleEnvironment()
  await env.initialize()

  with pytest.raises(FileNotFoundError):
    await env.read_file("missing.txt")


async def test_write_text_resolves_relative_path(client_patch, sandbox):
  env = TangleEnvironment()
  await env.initialize()

  await env.write_file("sub/out.txt", "hello")

  sandbox.write.assert_awaited_once_with("/home/agent/sub/out.txt", "hello")
  sandbox.fs.upload_data.assert_not_awaited()


async def test_write_bytes_uses_upload_data(client_patch, sandbox):
  env = TangleEnvironment()
  await env.initialize()

  await env.write_file("blob.bin", b"\x00\x01")

  sandbox.fs.upload_data.assert_awaited_once_with(
      "/home/agent/blob.bin", b"\x00\x01"
  )
  sandbox.write.assert_not_awaited()


async def test_stopped_sandbox_is_resumed(client_patch, sandbox):
  sandbox.status = SandboxStatus.STOPPED
  sandbox.fs.download.return_value = b"kept"
  env = TangleEnvironment()
  await env.initialize()

  data = await env.read_file("notes.txt")

  assert data == b"kept"
  sandbox.resume.assert_awaited_once()
  sandbox.wait_for.assert_awaited_with(SandboxStatus.RUNNING)


async def test_missing_sandbox_is_recreated(sandbox):
  gone = _make_sandbox()
  gone.refresh.side_effect = NotFoundError("gone")
  fresh = _make_sandbox()
  fresh.fs.download.return_value = b"fresh"
  mock_client = mock.MagicMock(name="AsyncSandbox")
  mock_client.create = mock.AsyncMock(side_effect=[gone, fresh])
  mock_client.close = mock.AsyncMock()

  with mock.patch("tangle_sandbox.AsyncSandbox", autospec=True) as mock_class:
    mock_class.return_value = mock_client
    env = TangleEnvironment()
    await env.initialize()
    data = await env.read_file("a.txt")

  assert data == b"fresh"
  assert mock_client.create.await_count == 2


@pytest.mark.parametrize(
    "path",
    [
        "../../etc/passwd",
        "/home/agent/../../etc/passwd",
        "//home/agent/../../etc/passwd",
    ],
)
async def test_read_file_rejects_path_escape(client_patch, sandbox, path):
  """Model-supplied '..' paths cannot resolve outside the sandbox home."""
  env = TangleEnvironment()
  await env.initialize()

  with pytest.raises(ValueError, match="escapes working directory"):
    await env.read_file(path)

  sandbox.refresh.assert_not_awaited()
  sandbox.fs.download.assert_not_awaited()


async def test_read_file_normalizes_relative_path(client_patch, sandbox):
  sandbox.fs.download.return_value = b"x"
  env = TangleEnvironment()
  await env.initialize()

  await env.read_file("sub/../notes.txt")

  sandbox.fs.download.assert_awaited_once_with("/home/agent/notes.txt")


async def test_partial_create_deletes_named_sandbox(sandbox):
  mock_client = mock.MagicMock(name="AsyncSandbox")
  error = PartialFailureError("not ready")
  error.details["resource_id"] = "sbx_partial"
  mock_client.create = mock.AsyncMock(side_effect=error)
  mock_client.get = mock.AsyncMock(return_value=sandbox)
  mock_client.close = mock.AsyncMock()

  with mock.patch("tangle_sandbox.AsyncSandbox", autospec=True) as mock_class:
    mock_class.return_value = mock_client
    env = TangleEnvironment()
    with pytest.raises(PartialFailureError):
      await env.initialize()

  mock_client.get.assert_awaited_once_with("sbx_partial")
  sandbox.delete.assert_awaited_once()
  assert env.is_initialized is False
