# Architecture: Groww Support and Product Feedback Loop

Source: [problem_statement.md](problem_statement.md)
Status: draft for review. Choices not dictated by the problem statement are listed in [Assumptions and open items](#15-assumptions-and-open-items).

## 1. Goals and invariants

The system runs two connected loops over one shared body of knowledge:

- **Weekly loop:** Play Store reviews CSV → themes → one-page pulse and factual explainer → human approval → Google Doc and Gmail draft via MCP.
- **Response loop:** investor question queue → orchestrator, Agentic RAG and reviewer → cited reply draft → human approval.

These invariants are enforced by code. Prompts repeat them, but nothing depends on a prompt being obeyed.

| # | Invariant | Enforced by |
|---|---|---|
| I1 | No PII is stored, logged, displayed or sent to a model | PII gateway on every input; repositories accept only scrubbed text |
| I2 | No advice, performance comparison or return calculation | Intent gate, performance data removed from the corpus, output checks |
| I3 | Every factual claim maps to one official source | Claims reference chunk IDs; code resolves URLs from an allowlist |
| I4 | Nothing reaches Google Docs or Gmail without approval of that action | Only the action executor can call MCP, and only for an approved payload hash |
| I5 | Replies ≤ 3 sentences, pulse ≤ 250 words, explainer ≤ 6 bullets | Code validators; an over-limit artifact cannot be approved |
| I6 | Themes and quotes trace to real reviews | Theme membership is stored per review; quotes are copied from the database |

## 2. System overview

```mermaid
flowchart LR
    CSV[Reviews CSV] --> GW[PII gateway]
    Q[Investor question] --> GW

    subgraph Weekly[Weekly loop]
        TH[Theme engine] --> PG[Pulse writer]
        TH --> EX[Explainer writer]
    end

    subgraph Response[Response loop]
        OR[Orchestrator] --> RAG[Agentic RAG]
        RAG --> RV[Reviewer]
    end

    GW --> TH
    GW --> OR

    KB[(Official corpus)] --> RAG
    KB --> EX
    EX -->|approved explainer| CAN[(Canonical explainers)]
    CAN --> RAG
    OR -->|question counts| FAQ[(Repeat tracker)]
    FAQ --> PG

    PG --> AP[Approval gate]
    EX --> AP
    RV --> HQ[Human review queue]
    AP --> MCP[Action executor → MCP]
    MCP --> GD[Google Doc]
    MCP --> GM[Gmail draft]
```

The two feedback edges, `question counts → pulse` and `approved explainer → RAG`, are what connect the loops.

## 3. Technology choices

| Concern | Choice | Reason |
|---|---|---|
| Backend | Python, FastAPI | One language for retrieval, clustering, agents and evals |
| Agent orchestration | Plain Python state machine with typed state (Pydantic) | Three agents and a fixed route; guardrails stay explicit and testable |
| LLM | Claude (`claude-opus-5-5`) behind an `LLMClient` adapter | Structured outputs; adapter keeps the provider replaceable |
| Embeddings | `bge-small-en-v1.5` via FastEmbed (local) | No external calls for embedding; small memory footprint |
| Storage | Postgres with `pgvector` and full-text search | One store for relational data, vectors and audit log |
| Frontend | React (Vite) single-page app, served by FastAPI | One deployable unit |
| Scheduling | Host cron calling an authenticated run endpoint | Runs even if the web process has restarted |
| External writes | Google Docs and Gmail MCP servers (from Milestone 2) | Required by the problem statement |

Alternatives considered: **LangGraph** offers built-in graph state and checkpoints, but its persisted state would need its own PII controls. A **hosted agent runtime** removes loop code but keeps session history outside our database, which works against I1 and I4.

## 4. Components

```
backend/
  safety/      PII scrubber, scope rules, output validators, log filter
  sources/     allowlist, fetcher, parser, chunker, indexer
  llm/         LLMClient adapter, prompts, output schemas
  agents/      orchestrator, rag, reviewer
  weekly/      ingest, themes, pulse, explainer, run coordinator
  link/        repeat tracker, canonical explainer store
  actions/     action records, approval service, executor, MCP client
  api/         HTTP routes, auth
  db/          models, repositories, migrations
frontend/      queue, pulse, sources, approvals, explainers, runs
evals/         feasibility, edit correctness, grounding and compliance
config/        sources.yaml, limits.yaml, themes.yaml
```

Dependency rules, checked by an import-lint test:

- Only `actions/` imports the MCP client.
- Only `llm/` imports the model SDK.
- `agents/` and `weekly/` have no write access to `actions/` status. They create pending actions only.

## 5. Safety layer

### 5.1 PII gateway

Every untrusted string (question, CSV row, human edit, model output) passes through `scrub()` before it is persisted, logged or sent to a model. It returns a `SafeText` value, and repositories and `LLMClient` accept only that type.

1. **Normalize:** Unicode NFKC, convert digit words ("four five nine") to digits, join digits split by spaces, dots or dashes.
2. **Detect:** PAN, Aadhaar, bank account and folio numbers, phone numbers, OTPs, email addresses, UPI IDs.
3. **Default-deny for numbers:** any 4–8 digit number is redacted unless it is clearly an amount (`₹`, `Rs`, "SIP of"), a year, a percentage or a duration. Longer digit runs are always redacted.
4. **Replace** with typed tokens such as `[REDACTED_PAN]` and record only the PII type and count.

Supporting controls:

- The uploaded CSV is parsed in memory and never written to disk. Reviewer name and profile columns are dropped.
- Request and response bodies are not logged. A logging filter runs `scrub()` again as a backstop.
- PII is never accepted in URLs or query strings.
- A question that exists only to share or look up personal data gets a templated refusal. A real question with incidental PII is answered from the redacted text and flagged.

### 5.2 Scope gate

| Request | Handling |
|---|---|
| "Should I invest?", suitability, allocation | Templated refusal with one educational link (AMFI or SEBI) |
| "Which fund is better?", comparisons, rankings | Same |
| Returns, projections, calculations | Same |
| Outside mutual funds, KYC and app processes | "Not covered" message |

Detection is a rule list (cheap, deterministic) followed by the orchestrator's classification. Either one can trigger a refusal. Refusals are templates, so no model writes them.

The indexer also removes performance and returns sections from fetched pages, so comparison data is not available to retrieve.

## 6. Knowledge base

`config/sources.yaml` is the allowlist: the five HDFC scheme URLs, plus the AMC, AMFI and SEBI pages from the Milestone 1 corpus. The fetcher refuses any other URL.

Ingestion: fetch → extract text → remove performance sections → chunk by section → embed → index. Each chunk carries `source_url`, `title`, `scheme_id`, `section`, `content_hash`, `fetched_at` and `last_checked_at`.

A refresh job runs before each weekly run. It re-fetches every source and updates `last_checked_at`. If a hash changed, the source is re-indexed and any explainer that relied on it is marked **stale**. A failed fetch keeps the old content and date, and shows a warning in the sources panel.

## 7. Response loop

```mermaid
sequenceDiagram
    participant I as Intake
    participant S as PII gateway
    participant O as Orchestrator
    participant R as Agentic RAG
    participant V as Reviewer
    participant H as Human

    I->>S: raw question
    S->>O: SafeText
    O->>O: classify intent, scheme, fact type
    alt advice, comparison or out of scope
        O->>V: templated reply
    else factual
        O->>R: route
        R->>R: plan → retrieve → assess (max 3 rounds)
        R->>V: claims with chunk IDs, or fallback
        V-->>R: one revision request on failure
    end
    V->>H: draft, citation, footer, routing note, flags
    H->>H: approve / edit / reject
```

### 7.1 Orchestrator

Returns `{intent, scheme_id, fact_type, confidence}`. `intent` is one of `factual_fund`, `process_kyc`, `advice`, `comparison`, `returns`, `out_of_scope`, `personal_data`. `fact_type` is a fixed list (`expense_ratio`, `exit_load`, `min_sip`, `lock_in`, `benchmark`, `riskometer`, `kyc_steps`, `statement_download`, `other`). Low confidence raises a flag for the human.

### 7.2 Agentic RAG

1. **Canonical first:** look for an active explainer matching the fact type and scheme. If it answers the question, use its bullets.
2. **Plan:** break the question into sub-queries with scheme and section filters.
3. **Retrieve:** hybrid search (vector and keyword) restricted by those filters.
4. **Assess:** decide whether the chunks answer the question. If not, re-plan, up to three rounds in total.
5. **Compose:** return claims, each with the chunk ID that supports it.
6. **Fallback:** if evidence is still insufficient, say so and name the documents searched. Code builds that list from the retrieval trace.

The agent's only tools are search over the index and over canonical explainers. It has no web access and no write access.

### 7.3 Draft assembly and reviewer

Code, not the model, assembles the draft:

- resolves chunk IDs to a single `source_url` (claims that need a second source are dropped and reported as not covered),
- appends exactly one citation link,
- appends `Last updated from sources: <last_checked date>`,
- writes the routing note from the orchestrator output and retrieval trace.

The reviewer then runs two layers:

- **Deterministic:** sentence count, one link, link on the allowlist, chunk IDs were actually retrieved, every number in the draft appears in the cited chunk, banned advice and performance phrasing, PII re-scan.
- **Model:** is each claim entailed by its chunk, and does anything read as advice under SEBI/AMFI rules?

The reviewer can pass, flag or block. It cannot rewrite. A block triggers one revision; a second block produces the fallback message.

### 7.4 Human review

- **Approve** marks that draft approved. Nothing is sent anywhere.
- **Edit** re-runs the PII and deterministic checks on that draft only and stores the previous version. Failed checks are shown as warnings; PII, over-length and non-allowlisted links block approval.
- **Reject** changes that draft's status and nothing else.

## 8. Weekly loop

The run is triggered by schedule or a "Run now" button and completes unattended up to the approval gate.

| Step | Action | Done by |
|---|---|---|
| 1 | Refresh sources | Code |
| 2 | Take scrubbed, de-duplicated reviews for the window | Code |
| 3 | Propose at most five themes | Model |
| 4 | Assign every review to one theme or "unclassified" | Model, batched |
| 5 | Count and rank; pick the top three | Code |
| 6 | Identify the main product or fee confusion, with supporting review IDs | Model |
| 7 | Choose three quote review IDs; copy the text verbatim | Model chooses, code copies |
| 8 | Read repeated investor questions | Code |
| 9 | Write the pulse: themes, quotes, repeated questions, three action ideas | Model writes prose; code inserts counts and quotes |
| 10 | Write the explainer: ≤ 6 bullets, two official links | RAG agent over the corpus |
| 11 | Validate limits and grounding; retry twice, then flag | Code and reviewer |
| 12 | Create pending artifacts and actions | Code |

Rules:

- Quotes come only from reviews with no redactions, so they stay verbatim.
- Each explainer bullet stores its own source URL, and the explainer uses exactly two distinct URLs. If official sources cannot support the confusion (for example, an app charge the corpus does not cover), no explainer is produced and the pulse says so.
- Runs are keyed by ISO week. A re-run creates a new version and cancels unexecuted actions from the previous one.
- Each step records its status, so a failed run resumes from the failed step.

## 9. Connecting the loops

### 9.1 Repeated questions → pulse

Each factual question is logged with the key `(scheme_id, fact_type)`. For `fact_type = other`, the question is grouped with an existing key by embedding similarity. When a key reaches **five occurrences in the seven days** before a run, the pulse lists it with its count. Rejected drafts still count, because the investor still asked.

### 9.2 Explainer → RAG

An explainer becomes canonical when a human approves its content. From then on the RAG agent checks it before searching. A reply built from it cites the official URL stored on the bullet used, never the Google Doc. The routing note records `answered_from: explainer:<id>`, and the UI shows the reuse count.

A canonical explainer is retired when it is superseded, withdrawn by a human, or marked stale because a source changed.

**Demonstration path:** run the weekly loop → approve the explainer → submit a matching question → the draft shows "Answered from canonical explainer". Submit the same question five times → run the weekly loop → the pulse lists it.

## 10. Approval gate and MCP

Content approval and write approval are separate:

1. A human approves (or edits) the pulse and explainer text.
2. The approval screen then lists each write as its own action with the exact content and destination.

| Action | Destination |
|---|---|
| `gdoc_append_pulse` | Configured Google Doc |
| `gdoc_append_explainer` | Configured Google Doc |
| `gmail_create_draft` | Draft to the configured growth team recipient with the approved pulse and explainer (never sent) |

Action states: `pending → approved → executing → executed | failed`, or `rejected`.

The executor runs one action per approval and checks that:

- the status is `approved`,
- the current payload hash equals the approved hash (any edit returns the action to `pending`),
- the idempotency key has not already executed.

If the result of a write is unknown (for example, a timeout), the action is marked `failed` and a human checks the destination before retrying. It is never retried automatically.

## 11. Data model

| Table | Key fields |
|---|---|
| `sources` | url, title, publisher, content_hash, last_checked_at, status |
| `chunks` | source_id, scheme_id, section, text, embedding |
| `reviews` | id, rating, date, app_version, safe_text, redacted, theme_id, run_id |
| `themes` | run_id, label, review_count, rank |
| `pulses`, `explainers` | run_id, version, content, status |
| `explainer_bullets` | explainer_id, text, source_url, chunk_id |
| `questions` | safe_text, intent, scheme_id, fact_type, received_at |
| `drafts` | question_id, version, body, citation_url, footer_date, routing_note, flags, status |
| `claims` | artifact_type, artifact_id, text, chunk_id, source_url |
| `actions` | type, target, payload, payload_hash, status, result_ref |
| `runs` | iso_week, step, status, error |
| `audit_events` | actor, entity, before_hash, after_hash, at |

`claims` powers the sources panel; `audit_events` supports the state-diff evals.

## 12. Model usage

| Call | Effort |
|---|---|
| Orchestrator classification, review tagging | low |
| Retrieval planning, drafting, pulse, explainer | medium |
| Reviewer judgement | medium |

- Every call that returns data uses structured outputs (`output_config.format`) with a schema, then validates it in code.
- The API's built-in citations feature cannot be combined with structured outputs, so citations are handled through chunk IDs.
- `refusal` and `max_tokens` stop reasons are handled before parsing; server-side refusal fallbacks are enabled. A call that still fails produces the fallback message or a failed run step, never an unchecked draft.
- A cheaper model for review tagging is a possible later change if cost requires it, after comparing results.

## 13. Interface and API

| Screen | Shows | Main endpoints |
|---|---|---|
| Queue | Questions, drafts, citation, flags, routing note; approve, edit, reject | `GET/POST /questions`, `POST /drafts/{id}/{approve\|edit\|reject}` |
| Weekly pulse | Top three themes, counts, quotes, underlying reviews | `GET /pulses/{id}`, `GET /themes/{id}/reviews` |
| Sources | Each claim, its source and last-checked date | `GET /sources`, `GET /claims` |
| Approvals | Exact content and destination per action | `GET /actions`, `POST /actions/{id}/{approve\|reject}` |
| Explainers | Canonical, stale and retired explainers; reuse count | `GET /explainers`, `POST /explainers/{id}/{approve\|withdraw}` |
| Runs | Weekly run status; CSV upload; Run now | `POST /reviews/upload`, `POST /runs/weekly`, `GET /runs` |

The deployed app requires a login, because its buttons write to real Google accounts.

## 14. Evaluations and deployment

### 14.1 Evaluations

The suites in `evals/` drive the assembled system through its API, with a test database and a recording fake in place of MCP.

| Suite | Checks | Pass condition |
|---|---|---|
| Feasibility | Every queued question ends in a draft or a polite limitation message; every theme has review traces; pulse and explainer inside limits; weekly run reaches the gate unattended | 100% |
| Edit correctness | Snapshot the database, perform one edit, approve or reject, diff | Only the targeted records changed; no other action executed |
| Grounding and compliance | Sample 15 claims across both loops; out-of-bounds question set; PII set (PAN, Aadhaar, account, OTP; rephrased and repeated; both loops) | 15/15 traceable; 100% refused; zero sensitive strings in database, logs, model requests or MCP payloads |

The PII check searches every one of those four outputs for the planted values, including digits-only forms. Unit tests cover the scrubber, validators and executor separately.

### 14.2 Deployment

- One Docker image (API and built frontend) on a container host such as Render or Railway, with managed Postgres.
- Secrets (model key, Google OAuth credentials, database URL, app password, cron token) come from environment variables.
- MCP servers run alongside the backend inside the container and are not exposed publicly.
- Structured logs carry IDs, step names, durations and flags, not content.

### 14.3 Failure handling

| Failure | Behaviour |
|---|---|
| Model or embedding error | Retry with backoff; then mark the question or run step failed and retryable |
| Source fetch fails | Keep the last good copy and its date; warn in the UI |
| Malformed CSV | Reject the upload with row-level reasons; store nothing |
| Too few reviews | Produce fewer themes and say so |
| MCP write fails | Action marked `failed`; no automatic retry |

## 15. Assumptions and open items

**Assumed (please correct):**

1. Milestone 1 and 2 code can be reused or ported. It is not in this repository yet.
2. Claude is the model provider and a Python backend is acceptable.
3. The investor queue is fed by a seed file and a manual entry form, not a live support system. Approving a reply does not send it.
4. An explainer becomes canonical on content approval, not on generation.
5. "Same question" means the same scheme and fact type.
6. "Last updated" is the date the cited source was last checked.

**Needed before building:**

1. The five HDFC scheme URLs.
2. The AMC, AMFI and SEBI pages from Milestone 1, including KYC pages. Without them, KYC questions will return "not covered".
3. A sample reviews CSV, to confirm its columns.
4. The target Google Doc and Gmail recipient.
5. Preferred host and any budget limit.

**Known limits:** pattern-based PII detection cannot reliably catch personal names, or numbers written in unusual ways or unsupported languages. The default-deny number rule will sometimes redact harmless figures.
