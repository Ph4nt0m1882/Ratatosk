---
name: agent-builder
version: "1.0.0"
description: "Design and package lean, token-minimal Open Agent Packages (AGENT.md v1.0) with scoped MCP projections, host placeholders, and sealed anti-cheat objective verifiers."
---

# Authoring an Open Agent Package (`AGENT.md` v1.0)

Use this skill whenever the user asks to create, structure, refactor, or export a reusable subagent package.

## Core Golden Rules (Token Economy & Simplicity First)

1. **Minimize Tokens ruthlessly:**
   - Always keep `SYSTEM.md` concise and focused strictly on the subagent's single job.
   - **Always prefer `system_prompt_mode: replace` (the default).** Do **not** use `system_prompt_mode: append` unless inheriting the host app's full conversational identity is strictly unavoidable—the primary goal of a subagent is to strip unnecessary context and save input tokens.
2. **Never Leak Audiences:**
   - Put invocation preconditions, input/output schemas, and monitoring instructions in **`AGENT.md`** (read **only** by the orchestrator).
   - Put internal execution instructions in **`SYSTEM.md`** (read **only** by the subagent).
3. **Surgical Tool Scoping (`tools/*.json`):**
   - Never expose an entire 40-tool MCP server when the subagent only needs 1 or 2 tools.
   - Always declare `"include_tools": ["exact_tool_name"]` and use `"arg_overrides"` to lock fixed parameters.
4. **Use `*.placeholder.*` for Portability:**
   - Never hardcode user-specific secrets, private server URLs, or personal style guides inside a shareable package:
     - `tools/<server>.placeholder.json` (empty `{}` for full host MCP, or `{"include_tools": [...]}` to hydrate the user's MCP credentials while still amputating tools!)
     - `rules/<rule>.placeholder.md` (hydrates the calling user's convention rule)
     - `skills/<skill>.placeholder.md` (mounts the calling user's skill bundle)
5. **Anti-Cheat Objective Gate (`OBJECTIVE.md` + `objective.<ext>`):**
   - Every package **must** include `OBJECTIVE.md` (visible rubric) and/or an executable `objective.py` / `objective.sh` (sealed blind verifier).
   - Executable `objective.<ext>` scripts cannot be read or listed by the subagent. They read `{agent, inputs, output, workspace_dir}` JSON from `stdin` and **must** print a JSON boolean (`true`/`false`) or `{"passed": bool, "reason": "..."}` to `stdout`.
   - Write helpful but **non-leaking** `"reason"` hints when `passed` is `false` (never print secret expected answers in `"reason"`).

## Reference Package Skeleton

```text
<agent-name>/
├── AGENT.md
├── models.yaml
├── SYSTEM.md
├── OBJECTIVE.md
├── objective.py
├── tools/
│   └── mlflow.placeholder.json
├── rules/
│   └── style.placeholder.md
├── skills/
└── scripts/
```

### Minimal `AGENT.md` Template

```markdown
---
spec_version: "1.0"
name: example-auditor
version: "1.0.0"
description: "One-line trigger description for the orchestrator."
system_prompt_mode: replace
execution:
  mode: sync          # Use "async" for background file repair or long server monitoring
  max_rounds: 6
  max_objective_attempts: 3
  timeout_seconds: 120
inputs:
  target_url:
    type: string
    required: true
    description: "Endpoint URL injected via {{target_url}}."
outputs:
  report_markdown:
    type: string
    required: true
---

# Invocation Procedure
Pass `target_url`. Optional file overrides may replace `objective.py` for custom validation.

# Monitoring & Completion
In `async` mode, monitor via `manage_agent_run(action="status", run_id=...)` until `status == "completed"`.
```

### Minimal `models.yaml` Template

Always list **exact model identifiers** coming from the AI provider (optionally prefixed with `<provider>/` such as `openai/gpt-4.1-mini`) — never family nicknames or display names:

```yaml
tasks:
  text:
    default: gemma-4-31b-it
    needed:
      - gemma-4-31b-it
      - gemini-4-carbon
      - gemini-4-neon
    recommended:
      - gemma-4-31b-it
      - gemini-4-neon
```

### Minimal `objective.py` Template

```python
import json
import sys

payload = json.load(sys.stdin)
output = payload.get("output") or {}
report = str(output.get("report_markdown") or "")

if "## Summary" not in report:
    print(json.dumps({"passed": False, "reason": "Missing '## Summary' section in report_markdown."}))
else:
    print(json.dumps({"passed": True, "reason": "Report validated."}))
```
