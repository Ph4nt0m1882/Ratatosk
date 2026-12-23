# Open Agent Package Specification (`AGENT.md` v1.0)

- **Version:** `1.0.0`
- **Status:** Draft Standard
- **License:** Apache-2.0 / CC-BY-4.0
- **Companion Standards:** Agent Skills (`SKILL.md`), Model Context Protocol (`MCP`)

---

## 1. Motivation & Design Philosophy

Existing single-file subagent definitions conflate two distinct audiences—the **Orchestrator** deciding *when and how* to delegate work, and the **Subagent** executing that work—while exposing entire MCP tool catalogs and unguarded evaluation criteria inside one prompt.

The **Open Agent Package (`AGENT.md`)** format defines a portable, directory-based container for autonomous subagents built around five principles:

1. **Strict Caller / Callee Context Separation:** `AGENT.md` is a contract read **exclusively by the Orchestrator** via progressive disclosure. It is never injected into the subagent's prompt. Conversely, `SYSTEM.md` defines the subagent's lean internal system prompt.
2. **Token Economy & Least-Privilege Tools:** Subagents replace bloated global system prompts by default (`system_prompt_mode: replace`) and project surgical subsets of MCP servers via `tools/*.json` (`include_tools`), eliminating unused tool schemas and preventing out-of-scope tool hallucinations.
3. **Zero-Symlink Host Hydration (`*.placeholder.*`):** Portable packages bind to a host user's private MCP credentials, coding conventions, or skills at runtime through plain `*.placeholder.*` files that survive Git, ZIP archives, Linux, macOS, and Windows.
4. **Parameterized Text & File Inputs:** Orchestrators pass typed scalar inputs (`{{input_name}}`) and runtime file overrides (including task-specific verification scripts) into an isolated ephemeral run snapshot without mutating the package.
5. **Anti-Cheat Blind Objective Gate (`OBJECTIVE.md` + `objective.<ext>`):** Packages separate visible acceptance criteria (`OBJECTIVE.md`) from sealed executable verifiers (`objective.py`, `objective.sh`, …) that the subagent can trigger for structured pass/fail feedback (`{"passed": bool, "reason": "..."}`) **without ever being able to read or list the verifier's source code**.

---

## 2. Package Directory Layout

An Agent Package is a POSIX directory (or `.zip` / `.tar.gz` archive) named after the agent's canonical kebab-case slug:

```text
<agent-name>/
├── AGENT.md                     # [REQUIRED] Orchestrator-only contract (YAML frontmatter + Markdown)
├── models.yaml                  # [OPTIONAL] Per-task model requirements & recommendations
├── SYSTEM.md                    # [OPTIONAL] Subagent internal system prompt (replaces host prompt by default)
├── OBJECTIVE.md                 # [REQUIRED A/B] Visible acceptance rubric read by the subagent
├── objective.<py|sh|js|...>     # [REQUIRED A/B] Sealed blind verifier (unreadable by the subagent)
├── tools/                       # [OPTIONAL] Scoped MCP projections (*.json) & host bindings (*.placeholder.json)
├── rules/                       # [OPTIONAL] Subagent-scoped rules (*.md) & host bindings (*.placeholder.md)
├── skills/                      # [OPTIONAL] Embedded SKILL.md subfolders & host bindings (*.placeholder.*)
├── scripts/                     # [OPTIONAL] Helper scripts executable by the subagent inside its workspace
└── ...                          # [OPTIONAL] Arbitrary companion files, templates, schemas, or fixtures
```

> **Mandatory Objective Rule:** Every valid package MUST include **at least one** of `OBJECTIVE.md` (visible textual rubric) or `objective.<ext>` (sealed executable verifier). Packages MAY include **both** (e.g., `OBJECTIVE.md` specifies the required report format while `objective.py` runs hidden verification checks).

---

## 3. `AGENT.md` — Orchestrator Contract

`AGENT.md` is never visible to the subagent. Runtimes expose only `name`, `description`, and `execution.mode` in the orchestrator's always-on catalog (Level 0 discovery), loading the full `AGENT.md` on demand when the orchestrator prepares an invocation (Level 1 planning).

### 3.1 YAML Frontmatter Schema

```yaml
---
spec_version: "1.0"
name: server-health-auditor
version: "1.0.0"
description: "Audits an HTTP/OpenAI-compatible endpoint and produces a validated latency & health Markdown report."
system_prompt_mode: replace        # "replace" (default, recommended for token economy) | "append"
builtin_tools: []                  # Explicit allowlist of host built-in tools (empty by default)
execution:
  mode: async                      # "sync" (default) | "async"
  max_rounds: 8                    # Max LLM tool-calling turns inside the subagent
  max_objective_attempts: 3        # Max failed verification attempts before aborting
  timeout_seconds: 180
inputs:
  target_url:
    type: string                   # "string" | "number" | "boolean" | "json" | "file"
    required: true
    description: "Base URL of the server to audit."
  max_p95_ms:
    type: number
    required: false
    default: 400
  custom_verifier:
    type: file
    required: false
    target_path: objective.py      # Optional runtime file override (remains sealed if targeting objective.<ext>)
    description: "Optional stricter verification script supplied by the orchestrator."
outputs:
  report_markdown:
    type: string
    required: true
    description: "Final validated Markdown health report."
  healthy:
    type: boolean
    required: true
    description: "Overall health verdict."
---

# Invocation Procedure
Provide `target_url` pointing to a reachable HTTP(S) service. Ensure network access is permitted by policy.

# Monitoring & Completion
Runs asynchronously (`mode: async`). Poll run status until `completed` or `failed`; completion guarantees `objective.py` validated the generated report.
```

---

## 4. `models.yaml` — Task Model Selection

`models.yaml` declares model constraints per capability task (`text-generation` / `text`, `text-to-image` / `image`, `embeddings`, etc.) using **exact provider model identifiers**.

Both `tasks:` mapping notation and list-of-tasks notation are valid:

```yaml
tasks:
  text:
    default: gemma-4-31b-it
    needed:
      - gemma-4-31b-it
      - gemma-4-26b-a4b-it
      - gemini-4-carbon
      - gemini-4-neon
    recommended:
      - gemma-4-31b-it
      - gemini-4-neon
  image:
    default: gemini-3.1-flash-image-preview
    needed:
      - gemini-3.1-flash-image-preview
      - imagen-4.0-generate-001
```

```yaml
# Equivalent list-of-tasks notation (with optional <provider>/<model_id> qualification)
- text:
  - default: gemma-4-31b-it
  - needed:
    - gemma-4-31b-it
    - gemini-4-neon
    - openai/gpt-4.1-mini
  - recommended:
    - gemma-4-31b-it
    - gemini-4-neon
```

### 4.1 Exact Provider Model Identifiers & Resolution Cascade
Every identifier in `needed`, `recommended`, and `default` **MUST** be an exact model ID as exposed by the upstream provider (for example `gemma-4-31b-it`, `gemini-4-neon`, `gpt-4.1-mini`, `claude-sonnet-4-20250514`), optionally qualified with `<provider>/<model_id>` (`google/gemma-4-31b-it`, `openai/gpt-4.1-mini`). Runtimes **MUST NOT** perform fuzzy substring matching, family-prefix guessing (e.g., `"gemma"`), wildcard globbing, or human display-name matching.

1. **Eligibility (`needed`):** Filter connected live models supporting the task. If `needed` is present and non-empty, only live models whose exact provider ID appears in `needed` are eligible (failing fast before token spend if none match). If `needed` is omitted, all live models for that task are eligible.
2. **User Preference Intersection:** Among eligible models matching `recommended` (or all eligible models when `recommended` is omitted), select the highest-priority exact model ID from the host user's `model.yaml` preference list.
3. **Package Recommendation Fallback:** Otherwise select the first available live model matching `recommended` in declared order, then `default`, then the highest-ranked eligible model.

---

## 5. `SYSTEM.md` — Lean Subagent System Prompt

- Optional Markdown file providing the subagent's internal instructions. (Legacy alias `sys_prompt.md` is normalized to `SYSTEM.md` on import.)
- When `SYSTEM.md` is present, `system_prompt_mode` defaults to **`replace`**, discarding the host application's general conversational prompt, persona, and chat history to minimize input tokens and focus attention.
- `system_prompt_mode: append` is supported for edge cases requiring host identity inheritance, but **discouraged** by specification guidelines.
- When `SYSTEM.md` is omitted, the subagent inherits the host application's base system prompt.

---

## 6. `tools/*.json` — Scoped MCP Projections

Each `.json` file in `tools/` grants access to an MCP server while restricting exposed tools to the minimum required:

```json
{
  "url": "https://mlflow.example.com/mcp",
  "transport": "http",
  "include_tools": ["list_experiments", "search_runs"],
  "exclude_tools": [],
  "arg_overrides": {
    "list_experiments": { "view_type": "ACTIVE_ONLY" }
  }
}
```

- **Context Pruning:** Only tools matching `include_tools` (and not in `exclude_tools`) are serialized into the subagent's LLM tool declarations.
- **Execution Enforcement:** Any hallucinated call to a non-whitelisted tool on that MCP server MUST be rejected by the runtime before reaching the MCP transport, and `arg_overrides` MUST overwrite matching LLM-supplied arguments.

---

## 7. Universal Host Hydration (`*.placeholder.*`)

To share agents across users and organizations without embedding secrets or user-specific conventions, any file in `tools/`, `rules/`, or `skills/` may use the `.placeholder.` infix:

| Package Placeholder File | Host Resolution Behavior |
| :--- | :--- |
| `tools/<slug>.placeholder.json` | Resolves the host user's configured MCP server `<slug>`. If the placeholder file is empty (`{}`), all tools of `<slug>` are exposed. If it contains `include_tools` / `exclude_tools` / `arg_overrides`, those restrictions are applied on top of the host user's MCP connection! |
| `rules/<slug>.placeholder.md` | Injects the host user's active rule `<slug>` (personal override first, then global). |
| `skills/<slug>.placeholder.md` | Mounts the host user's active skill bundle `<slug>` (`SKILL.md` + companion files) under `skills/<slug>/`. |

If a placeholder cannot be resolved and does not specify `"optional": true`, invocation fails fast with a descriptive missing-dependency error.

---

## 8. Runtime `inputs` Hydration (Text & Files)

At invocation time, runtimes materialize an **ephemeral copy** of the package:

1. **Scalar Inputs (`string`, `number`, `boolean`, `json`):**
   - Interpolate `{{input_name}}` and `{{inputs.input_name}}` across text files (`SYSTEM.md`, `OBJECTIVE.md`, `rules/*.md`, `skills/**/*.md`, companion text templates).
   - Escape interpolated values safely inside `tools/*.json` strings.
   - Export `AGENT_INPUT_<UPPERCASE_NAME>` environment variables to subagent script executions.
2. **File Inputs (`type: file`):**
   - Write the orchestrator-supplied file bytes to `target_path` inside the ephemeral package, creating or overwriting existing files (including `objective.<ext>`, `OBJECTIVE.md`, or target source files).
   - Overwriting `AGENT.md` or traversing outside the ephemeral root (`..`) MUST be rejected.

---

## 9. Sealed Objective Gate (`OBJECTIVE.md` & `objective.<ext>`)

### 9.1 Isolation Guarantees for `objective.<ext>`
When an executable verifier (`objective.py`, `objective.sh`, `objective.js`, …) is present (whether packaged or supplied via runtime `inputs`):
- The file MUST be stored **outside** the subagent's readable workspace directory.
- Subagent file-listing, file-reading, and shell/script tools MUST NOT list, read, or access `objective.<ext>`.

### 9.2 Verification Protocol (`stdin` → `stdout`)
When the subagent invokes `verify_objective` or submits its final output via `submit_agent_output`, the runtime executes `objective.<ext>` in a subprocess with `cwd` set to the subagent's ephemeral workspace and writes a UTF-8 JSON payload to `stdin`:

```json
{
  "agent": "server-health-auditor",
  "inputs": { "target_url": "http://localhost:8000", "max_p95_ms": 400 },
  "output": { "report_markdown": "# Health Report...", "healthy": true },
  "workspace_dir": "/tmp/ratatosk_agent_run_.../workspace"
}
```

`objective.<ext>` MUST write a UTF-8 JSON verdict to `stdout` matching either:
- A bare JSON boolean: `true` or `false`
- Or a structured verdict object:
  ```json
  {
    "passed": false,
    "reason": "Report is missing the ## Latency P95 section.",
    "score": 0.5
  }
  ```

### 9.3 Anti-Leak Error Handling
- Only `passed` (boolean) and `reason` (sanitized string) are returned to the subagent.
- Raw `stderr` (such as Python assertion tracebacks containing lines of `objective.py`) MUST NEVER be echoed to the subagent; it is captured solely for host/orchestrator diagnostics.
- A run transitions to `completed` **only** when `passed == true` (up to `execution.max_objective_attempts`).
