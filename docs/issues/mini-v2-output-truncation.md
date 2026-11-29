# mini-SWE-agent v2 migration drops terminal-output truncation

**Environment:** CodeClash `f0694c6`, mini-SWE-agent `2.4.2`, Python `3.11.9`.

The v2 migration removed `agent.action_observation_template` from
`configs/mini/default.yaml` without supplying its replacement,
`model.observation_template`. `MiniSWEAgent.run()` constructs the model directly,
so mini-SWE-agent's CLI configuration is not loaded automatically. The model class
default inserts the full terminal output into the next API request.

## Reproduction

Run in a CodeClash checkout with its dependencies installed. No Docker or model API
call is required. This follows the model/agent construction used by `f0694c6`.

```python
import logging
import shlex
import sys
from pathlib import Path

import yaml
from codeclash.agents.minisweagent import ClashAgent
from minisweagent.environments.local import LocalEnvironment
from minisweagent.models import get_model

logger = logging.getLogger("output-probe")
logger.disabled = True
config = yaml.safe_load(Path("configs/mini/default.yaml").read_text())
model = get_model(config={"model_class": "openrouter", "model_name": "offline-probe"})
agent = ClashAgent(model, LocalEnvironment(), logger=logger, **config)
for size in (20_000, 9 * 1024 * 1024):
    command = shlex.join([sys.executable, "-c", f"print('X' * {size}, end='')"])
    agent.execute_actions({"role": "assistant", "content": "", "extra": {"actions": [
        {"command": command, "tool_call_id": "output-probe"}
    ]}})
    message = model._prepare_messages_for_api(agent.messages)[-1]
    print(size, message["content"].count("X"))
```

Actual output on the affected version:

```text
20000 20000
9437184 9437184
```

The same behavior was independently reproduced with the repository's LiteLLM PvP
and ladder configurations. Supplying mini-SWE-agent 2.4.2's own observation template
reduces the retained output to 10,000 characters. This demonstrates unbounded
terminal output in the prepared request, not a live provider rejection.

## Expected and suggested fix

Restore the previous 10,000-character policy at the v2 model configuration level:
retain the first and last 5,000 characters, report truncation, and preserve the full
raw output in trajectory records. Apply the default at model creation so existing
PvP and ladder configurations receive it; explicit model templates should still
win. Do not turn context or transport errors into successful submissions.

References: [v2 migration guide](https://mini-swe-agent.com/latest/advanced/v2_migration/#config-changes),
[mini-SWE-agent 2.4.2 configuration](https://github.com/SWE-agent/mini-swe-agent/blob/v2.4.2/src/minisweagent/config/mini.yaml),
[CodeClash v2 migration](https://github.com/CodeClash-ai/CodeClash/commit/d77984c).

Per-command clipping does not impose a total conversation-size limit.
