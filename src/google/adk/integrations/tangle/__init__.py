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

"""Tangle sandbox integration.

This module provides a BaseEnvironment implementation backed by a Tangle
remote sandbox, offering a persistent remote workspace for file CRUD and
shell execution.

Requires the ``tangle`` extra: ``pip install google-adk[tangle]``.

Example:
  ```python
  from google.adk.integrations.tangle import TangleEnvironment

  env = TangleEnvironment(timeout=300)
  await env.initialize()
  result = await env.execute("python3 --version")
  await env.close()
  ```
"""

from ._tangle_environment import TangleEnvironment

__all__ = [
    "TangleEnvironment",
]
