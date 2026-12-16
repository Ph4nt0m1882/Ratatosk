# ![RATATOSK](.github/assets/RATATOSK.webp)

<p align="center">
  <strong>The universal and highly customizable orchestrator that unifies all AI models and combines their skills.</strong>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Python-3.12+-3776AB?style=for-the-badge&logo=python&logoColor=white" />
  <img src="https://img.shields.io/badge/uv-Package%20Manager-DE5FE9?style=for-the-badge&logo=astral&logoColor=white" />
  <img src="https://img.shields.io/badge/Flutter-Frontend-02569B?style=for-the-badge&logo=flutter&logoColor=white" />
  <img src="https://img.shields.io/badge/License-MIT-green?style=for-the-badge" />
</p>

---

## Why Ratatosk 🐿️

In Norse mythology, **Ratatosk** is the squirrel that runs along the world tree, Yggdrasil, carrying messages between all the realms.

Today, every AI has its own strengths and limitations:
- **Using Claude and need an image?** 👉 Anthropic does not provide a native image generation model, so Ratatosk delegates the request to Gemini or Flux in the background.
- **Want a video from a local server?** 👉 Ratatosk orchestrates the call to OpenAI Sora or Runway.
- **Need specialized models?** 👉 Integrate Gemini's computer vision and robotics, or run private local models via Ollama without modifying your client code.
<br/>
---

## Built for Everyone 🎯

Ratatosk is designed for everyone—from everyday users with zero technical background to families, teams, and experienced developers:

* **Family** : Simple and secure, with safety guardrails for children and code execution disabled.
* **Teams & Companies** : Shared knowledge bases (RAG), cost control, usage monitoring, and private models.
* **Power Users & Developers** : MCP tools, execution sandboxes, and unrestricted local models.
<br/>

---

## Two Ways to Run 🚀

| 🖥️ Local Mode | 🌐 Server Mode |
|:---|:---|
| **Runs locally on your computer** | **Deployed on a remote server or VPS** |
| **Best for:** Developers, creators, and individuals working on their own machine. | **Best for:** Families, teams, communities, and businesses. |
| The API runs on `localhost`. Instant setup, ultra-low latency, and zero network exposure. | Distributes a secure, simplified companion app to members via a built-in download portal with QR-code pairing. |
<br/>

---

## System Architecture 🏗️

```mermaid
flowchart TB
    subgraph CLIENTS["📱 1. Client Layer (Flutter)"]
        direction LR
        AdminApp["👑 Admin App<br/>(Dashboard, Config, Deploy)"]
        ChildApp["👶 Companion App<br/>(Streamlined, Zero-Config)"]
        External["💻 Third-Party Clients<br/>(CLI, VS Code, Curl)"]
    end

    subgraph GATEWAY["🚪 2. API Gateway & Portal (FastAPI)"]
        direction TB
        StandardAPI["Standard API (/v1/chat, /v1/models)"]
        RatatoskAPI["Ratatosk API (/pair, /modules, /status)"]
        WebPortal["Web Portal & App Downloads (Server Mode)"]
    end

    subgraph ENGINE["🐿️ 3. Ratatosk Core Engine"]
        direction TB
        AuthGuards["🔐 Profiles & Guardrails (Permissions, Filters, Quotas)"]
        Router["⚡ Intelligent Router (Cross-Delegation)"]
        
        subgraph SUBSYSTEMS["Subsystems (Pluggable)"]
            MCP["🔌 MCP Host (Tools)"]
            RAG["🧠 RAG Engine (Docs & Memory)"]
            Sandbox["📦 Secure Sandbox (Code Exec)"]
        end
    end

    subgraph PROVIDERS["🌐 4. AI Realms (Yggdrasil)"]
        direction LR
        Anthropic["Claude<br/>(Reasoning & Text)"]
        OpenAI["GPT / Sora<br/>(Text & Video)"]
        Gemini["Gemini / Imagen<br/>(Multimodal & Robotics)"]
        Local["Ollama / vLLM<br/>(Local & Offline)"]
    end

    CLIENTS <-->|"REST / SSE / WebSockets"| GATEWAY
    GATEWAY <--> ENGINE
    AuthGuards --> Router
    Router <--> SUBSYSTEMS
    Router <--> PROVIDERS
```

### Cross-Delegation in Action ⚡

How Ratatosk bridges capabilities between models behind the scenes:

```mermaid
sequenceDiagram
    autonumber
    actor User as 👤 User (Flutter)
    participant Core as 🐿️ Ratatosk Router
    participant Claude as 🧠 Claude (Anthropic)
    participant Gemini as 🎨 Gemini Imagen

    User->>Core: "Write a fable and generate an illustration for it"
    Note over Core: Detects Claude cannot generate images.<br/>Ratatosk dynamically injects the 'generate_image' tool.
    Core->>Claude: Sends prompt + 'generate_image' tool definition
    Claude-->>Core: Streams story text + Tool Call: generate_image(...)
    Core-->>User: Streams story text in real-time (SSE)
    Core->>Gemini: Request image: generate_image(...)
    Gemini-->>Core: Returns generated image
    Core-->>User: Delivers completed image
```

---

## Database Architecture 🗄️

Ratatosk centralizes its state, relational history, vector facets, and attachments in a unified database (SQLite locally, PostgreSQL + JSONB/pgvector on servers). The full source schema is maintained in [`schema.dbml`](schema.dbml):

<p align="center">
  <img src=".github/assets/schema.svg" alt="Ratatosk Database Schema" width="100%" />
</p>

### Key Design Principles:
1. **User Ownership (`USER`)**: Unifies local single-user mode (auto-seeded admin) and multi-user remote server deployments without schema alterations.
2. **Turn-by-Turn Model Selection & Working Memory (`MESSAGE.model` & `CONVERSATION.ai_notes`)**: The AI model is attached to the *message*, not the *conversation*, enabling seamless switching between models within the same thread, while `ai_notes` gives the AI a persistent per-conversation scratchpad to track context, decisions, or rolling summaries across models and turns.
3. **Deployment-Level Modular Prompting (`SYSTEM_PROMPT`)**: Independent configuration modules managed at the instance level. All active modules are compiled globally for the deployment, applying the unified system persona consistently across all users and conversations.
4. **User-Level Custom Instructions & Commands (`RULE` & `COMMAND`)**:
   - `RULE`: Personal guidelines and behaviors owned by each user, injected automatically or conditionally via `application_rules` (e.g., when analyzing images or writing code).
   - `COMMAND`: Explicit user-triggered action templates (e.g., `/summarize`, `/review`) injected on demand to enforce a specific task workflow.
5. **Unified Faceted User Profiling (`PERSONA`)**: Maintained via a single-pass conversation inspection engine (`inspect_conversation`) over messages newer than `CONVERSATION.analyzed_at`—updating `CONVERSATION.ai_notes` (and auto-title) alongside user `PERSONA` facets in one pass (triggered either asynchronously via the `idle_worker` FIFO queue across pending conversations, or on demand as a built-in tool strictly scoped to the active conversation):
   - **Core Facets (`is_core = true`)**: Compact transversal identity and communication-style lists (name, age, preferred tone) always injected into the prompt context.
   - **Semantic Facets (`is_core = false`)**: Topic-labeled item lists (`title` + `items`) whose `title` is vectorized (`embedding` + `embedding_model`) and retrieved selectively via semantic similarity only when relevant to the current prompt.
6. **Unified Attachments & Purge Policy (`ATTACHMENT`)**: Handles chat attachments and AI-generated media (images, videos, audio) with an optional `description` (for lightweight context in subsequent turns) and an `expires_at` retention policy for automated background cleanup.
7. **Shared & Private Knowledge Base (`DOCUMENT` & `DOCUMENT_CHUNK`)**: A single `DOCUMENT` entity linked to `USER` via a `0,n` — `0,1` relation: `0` user means a global deployment document shared with everyone, while `1` user means a private user document. Each document is split into vectorized `DOCUMENT_CHUNK`s for semantic retrieval.
8. **Decoupled MCP Servers & Tool Guardrails (`MCP_SERVER` & `HOOK`)**:
   - `MCP_SERVER`: Dynamic MCP server configurations (`stdio`, `sse`, `http`), linked in `0,1` to `USER` (supporting both instance-wide servers and personal user integrations).
   - `HOOK`: Intentionally decoupled from `MCP_SERVER` so manual guardrails (`tool_pattern`, `event`, `action` such as confirmation prompts or blocks, and `condition`) apply uniformly to both MCP tools and native built-in tools.
9. **Admin Access Control & Quotas (`ACCESS_POLICY`)**: Uses a VS Code-style 3-level sparse JSON cascade (`Defaults → ACCESS_POLICY.rules → USER.policy_overrides`) so administrators (family host or team admin) can assign reusable profiles (`0,1` — `0,n`) with per-user overrides covering model globs (`models.allowed`, `models.blocked`), extensible capabilities (`capabilities.generate_image`, `capabilities.execute_code`, `tools.use_mcp`, `tools.use_mcp_stdio`, etc.), and daily token/USD quotas without future schema migrations.
10. **Persistent Telemetry & Cost Tracking (`USAGE_LOG`)**: Tracks every model invocation (`chat`, `image_gen`, `embedding`, `persona_worker`) with `input_tokens`, `output_tokens`, and `estimated_cost`. Linked directly to `USER` rather than `MESSAGE` so usage history and budget enforcement remain intact even when a user deletes their conversations.

