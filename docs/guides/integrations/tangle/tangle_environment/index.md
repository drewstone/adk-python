# TangleEnvironment

TangleEnvironment provides a persistent remote workspace backed by a Tangle
sandbox. It lets an agent execute shell commands and manage files in an
isolated machine.

## Introduction

TangleEnvironment creates a dedicated remote sandbox for code execution and
file operations. Use it when an agent needs a Linux workspace that is separate
from the host, for example to run model-generated commands or keep files
across turns of one environment instance.

The environment is typically passed to an `EnvironmentToolset` or a
`SkillToolset`. Those tools turn agent requests into shell commands and file
operations. TangleEnvironment talks to the Tangle Sandbox API through the
`tangle-sandbox` Python SDK.

## Get started

The following example configures a TangleEnvironment and gives it to an agent
through an `EnvironmentToolset`.

```python
from google.adk import Agent
from google.adk.integrations.tangle import TangleEnvironment
from google.adk.tools.environment import EnvironmentToolset

environment = TangleEnvironment(timeout=600)

root_agent = Agent(
    name="data_analyst",
    description="An agent that analyzes data in a remote sandbox.",
    instruction=(
        "You have access to a remote Linux sandbox. Use it to download "
        "datasets, install necessary Python packages, and run analysis scripts."
    ),
    tools=[EnvironmentToolset(environment=environment)],
)
```

Set `TANGLE_API_KEY` before you run the agent. Create a key at
https://id.tangle.tools/app/keys.

## How it works

`initialize()` creates one sandbox with `agent=False`, so the sandbox is a
machine for commands and files and does not start a Tangle coding agent.
`create()` waits until the sandbox is running. `CreateSandboxOptions` in
`tangle-sandbox` 0.2.1 has no `privilege` field.

`execute()` uses `exec` when the caller passes a timeout of at most 600
seconds. Python `exec` waits at most that long. A longer timeout, or no
timeout, starts the command with `process.spawn` and waits for it to finish.
A non-zero exit code is returned in `ExecutionResult`. Python `exec` merges
standard error into standard output, so `stderr` is empty on that path. A
command timeout is reported with `timed_out=True`.

`read_file()` downloads bytes with `fs.download`. `write_file()` uses text
`write` for strings and `fs.upload_data` for bytes. File calls stay inside
`/home/agent`. A relative path, or an absolute path, that resolves outside
that directory raises `ValueError` before any I/O. `working_dir` returns
`/home/agent` before `initialize()`.

If the sandbox stops because its lifetime or idle timer ended, the next
operation resumes it and waits until it is running. The disk is kept across a
stop. If the sandbox is gone, the environment creates a new one. Files and
installed packages from the previous sandbox are then lost.

`close()` deletes the sandbox and closes the SDK client.

## Configuration options

| Option | Type | Default | Description |
| :--- | :--- | :--- | :--- |
| `environment` | `str \| None` | `None` | Catalog environment, template, or image reference. |
| `runtime` | `str \| None` | `None` | `docker` or `firecracker`. |
| `timeout` | `int` | `300` | Sandbox `max_lifetime_seconds`, and the default command timeout. |
| `api_key` | `str \| None` | `None` | Tangle API key. Falls back to `TANGLE_API_KEY`. |
| `base_url` | `str \| None` | `None` | Sandbox API URL. Falls back to the SDK default host. |
| `env_vars` | `dict[str, str] \| None` | `None` | Environment variables set inside the sandbox. |
| `max_spend_usd` | `float \| None` | `None` | Optional spend cap for the sandbox. |

`environment` selects the image or catalog environment used at create time.
When it is omitted, the platform default applies.

`runtime` chooses container or microVM isolation. Omit it to use the platform
default.

`timeout` is sent as `max_lifetime_seconds`. When that interval ends, Tangle
stops the sandbox and keeps the disk. Command timeouts are separate: pass
`timeout` to `execute()`.

`api_key` and `base_url` override the SDK defaults. The default host is
`https://sandbox.tangle.tools`.

## Limitations

TangleEnvironment requires `tangle-sandbox` 0.2.1 or later, installed with
`pip install google-adk[tangle]`.

The Python SDK `write` and `read` methods handle UTF-8 text. Binary reads use
`fs.download`. Binary writes use `fs.upload_data`. The SDK documents that
text `write` creates missing parent directories. It does not document the
same parent-directory behavior for `upload_data`.

TODO: Confirm whether `fs.upload_data` creates missing parent directories.
If it does not, binary writes to nested paths need an explicit `fs.mkdir`.

The Python SDK does not document a streaming download. `read_file_stream()`
uses the default implementation and yields the bytes from `read_file()`.

A command timeout raises in the SDK on the `exec` path. The environment maps
that error to `ExecutionResult(timed_out=True)`. Commands started with
`process.spawn` are killed when the caller timeout expires.

## Related samples

- [tangle_environment](../../../../../contributing/samples/environment_and_skills/tangle_environment/agent.py) - A data analysis agent that runs Python in a Tangle sandbox.
