# Tangle Environment Sample

## Overview

A small data analysis agent that uses the `TangleEnvironment` with the
`EnvironmentToolset` to download public datasets and analyze them inside a
[Tangle](https://tangle.tools) remote sandbox.

Instead of running on the local machine, all commands and file operations
execute in an isolated remote sandbox. Asked a question, the agent downloads a
public dataset, installs `pandas` on demand, writes a short analysis script,
runs it, and reports the result.

## Prerequisites

1. Install the `tangle` extra:

   ```bash
   pip install google-adk[tangle]
   ```

1. Set your Tangle API key (create one at https://id.tangle.tools/app/keys):

   ```bash
   export TANGLE_API_KEY="your-api-key"
   ```

## Sample Inputs

- `Download a public CSV of country populations and tell me which country has the largest population.`

  The agent downloads the dataset, installs `pandas`, and finds the maximum.

- `Now compare the top five countries.`

  A follow-up to the previous turn. Because the sandbox persists across the
  session, the agent reuses the already-downloaded CSV and the installed
  `pandas`.

## How To

```python
from google.adk.integrations.tangle import TangleEnvironment
from google.adk.tools.environment import EnvironmentToolset

EnvironmentToolset(
    environment=TangleEnvironment(timeout=300),
)
```

- `timeout` sets `max_lifetime_seconds` on the sandbox. When that interval
  ends, Tangle stops the sandbox and keeps its disk. The next operation
  resumes it.
