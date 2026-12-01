# Creative Copilot

A chat agent for a marketing team. It answers questions about two sources:

- **Stored ad data.** 36 synthetic ads in PKR. Every number is computed in SQL, never by the model.
- **Material the user uploads.** PDFs, text or markdown files, and video ads. Answers cite the page, section, line numbers or timestamps they came from.

The agent decides which source a question needs. Some questions need both, for example: "do the hooks of our top-CTR ads follow the brand guide?"

**Stack:** LangGraph, Gemini, Postgres with pgvector, FastAPI, React and Arize Phoenix.

---

## Run it

You need Docker and a Gemini API key. The free key from https://aistudio.google.com/apikey is enough.

```bash
cp .env.example .env              # then paste your key into GOOGLE_API_KEY=
docker compose up --build         # or: make up
```

| | |
|---|---|
| App | http://localhost:8000 |
| Traces (Phoenix) | http://localhost:6006 |
| Postgres | localhost:5544 (user / password / db: `copilot`) |

- **First build:** takes a few minutes, because it downloads the local embedding model into the image.
- **On startup:** the API applies the schema and seeds the ads.
- **Background worker:** runs as its own container.
- **Sample files:** upload `samples/kadam-brand-guide.pdf` and `samples/winter-walks-brief.md` from the Library panel on the right.

```bash
make eval     # 10-question evaluation against the running app (uploads the samples itself)
make test     # 22 unit + integration tests (fake LLM, real Postgres)
make logs     # API and worker logs
```

`.env` is gitignored. Only `.env.example`, which has no key, is in the repo.

---

## Architecture

```mermaid
flowchart LR
  UI["React UI<br/>(served by FastAPI)"] -- "SSE stream" --> API["FastAPI<br/>/api/conversations/{id}/messages"]
  UI -- "upload" --> API
  API -- "thread_id = conversation id" --> G

  subgraph G["LangGraph agent"]
    direction LR
    A["agent<br/>(Gemini + 4 tools)"] -- "tool calls" --> T["ToolNode"]
    T --> A
    A -- "no tool calls" --> F["finalize<br/>(citations, number check)"]
  end

  T -- "query_ads / aggregate_ads<br/>whitelisted SQL" --> ADS[("ads table")]
  T -- "search_uploads / read_document<br/>vector + full-text, RRF" --> CH[("chunks<br/>pgvector + tsvector")]
  G <-- "checkpoint after every node" --> CP[("LangGraph checkpoints")]

  API -- "insert row, status = queued" --> DOCS[("documents<br/>= job queue")]
  W["worker container"] -- "FOR UPDATE SKIP LOCKED" --> DOCS
  W -- "extract → chunk → embed (local)<br/>→ summarise (1 LLM call)" --> CH
  W -. "video: Gemini File API,<br/>timestamped segments" .-> CH

  API -. "spans: chat_turn (session.id)" .-> PH["Arize Phoenix"]
  W -. "spans: process_upload" .-> PH
```

Everything lives in one Postgres: ads, uploads and their chunks, the job queue, conversations, turns, and the LangGraph checkpoints.

### Answering a chat turn

1. **The question arrives.** `POST /api/conversations/{id}/messages` opens a `chat_turn` span tagged with the conversation id as `session.id`, then runs the graph with `thread_id = conversation id`.
2. **The agent node** sends the system prompt and the last 6 turns to Gemini, with four tools bound:
   - The system prompt is rebuilt each turn with today's date and a list of uploads with their summaries.
   - The model picks the tool or tools. It can call several at once, and the loop repeats up to 8 rounds.
   - **Ad data tools:** `query_ads` ranks individual ads; `aggregate_ads` gives grouped totals.
   - **Upload tools:** `search_uploads` does hybrid search; `read_document` reads a whole document in order.
3. **The finalize node** runs deterministic checks with no LLM call:
   - `[#c123]` passage tags become numbered citations `[1]`, and the answer gets a sources list.
   - Tags pointing at passages that were never retrieved are removed.
   - Every number in the answer that appears in no tool result is flagged as **unverified**.
4. **Streaming:** tokens and tool steps stream to the UI.
5. **Saving:** the turn is stored with its tokens, cost, latency and trace link. The UI shows that line under each answer.

### Processing an upload

1. **Validation:** `POST /api/uploads` checks the file type, size and that a PDF really is a PDF. It skips exact duplicates by sha256, saves the file and inserts a `queued` row. It returns at once.
2. **Claiming the job:** the worker claims the row with `FOR UPDATE SKIP LOCKED` and sends a heartbeat every 30 s. A row with a stale heartbeat is requeued, up to 3 attempts.
3. **Processing** happens in one `process_upload` trace with a span per stage:
   - **PDF:** PyMuPDF reads font size and bold to find headings, then groups text into blocks with page and section.
   - **Text/markdown:** blocks get line numbers and their heading.
   - **Video:** Gemini watches the file once and returns JSON: a summary, the opening hook, and segments with start/end seconds, speech, on-screen text and visuals.
   - **Chunking:** about 700 characters per chunk, never crossing a page or section, so each chunk has exactly one location to cite.
   - **Embedding:** bge-small runs locally on CPU, so embedding costs nothing and has no quota.
   - **Summary:** one LLM call; the summary goes into the system prompt.
4. **Status:** the UI polls the status (`queued → processing (stage) → ready / failed`) and shows the error message if processing fails.

---

## How each requirement is met

| Requirement | Where |
|---|---|
| LangGraph agent, many turns, survives a restart | [`agent/graph.py`](backend/app/agent/graph.py). The `AsyncPostgresSaver` checkpointer saves after every node. Proven by `test_agent_routes_to_tools_then_answers_and_state_survives_restart`, which rebuilds the pool, saver and graph mid-conversation. |
| Agent decides between data, uploads or both | Tool descriptions plus the system prompt in [`agent/prompts.py`](backend/app/agent/prompts.py). The model chooses; nothing is routed by keyword. |
| Uploads: PDF/text, background processing, status, cited locations | [`ingestion/`](backend/app/ingestion), [`retrieval/search.py`](backend/app/retrieval/search.py), [`agent/checks.py`](backend/app/agent/checks.py). Citations open the exact passage in the side panel. |
| ≥ 30 ads, numbers computed from the data | [`ads/seed.py`](backend/app/ads/seed.py) (36 ads, deterministic), [`ads/queries.py`](backend/app/ads/queries.py) (whitelisted metrics, ratio of sums). The **Ad data** page shows the raw table to check against. |
| Tracing with tokens, latency and cost, grouped by conversation; eval set + script | [`observability.py`](backend/app/observability.py), [`eval/`](backend/eval) |
| Minimal UI | [`frontend/src`](frontend/src): chat, Library (uploads with live status), Ad data, cost per turn and per conversation |
| One-command start, `.env.example`, no keys in the repo | `docker compose up --build` |

**Nice-to-haves:**

| Nice-to-have | Status |
|---|---|
| Streaming | ✅ SSE, including live tool steps |
| Cost in the UI | ✅ Per turn, per conversation and per upload |
| MCP server | ✅ [`mcp_server.py`](backend/app/mcp_server.py), the same four tools plus `list_uploads` |
| Eval in CI | ✅ [`.github/workflows/ci.yml`](.github/workflows/ci.yml): tests on every push; the eval runs when the repo has a `GOOGLE_API_KEY` secret |
| Video | ✅ Built (see limits) |
| Per-user isolation | ❌ |
| Deployed URL | ❌ |

### MCP

The agent's tools are also exposed as an MCP server, so another agent (Claude Desktop, Cursor) gets the same numbers and citations:

```bash
cd backend
uv run python -m app.mcp_server                 # stdio (Claude Desktop, Cursor)
uv run python -m app.mcp_server --http 8765     # streamable HTTP at http://localhost:8765/mcp
```

---

## Observability and evaluation

### Tracing

- **What gets traced:** OpenInference instrumentation records every graph node, LLM call (prompt, output, tokens, model) and tool call (arguments, result) to Phoenix.
- **Chat turns:** each turn has a root span `chat_turn` with `session.id = conversation id`, so Phoenix's **Sessions** tab groups the turns of one conversation. The root span also carries:
  - `cost.usd`, `latency_ms` and the token counts
  - which tools were called
  - the check results: unverified numbers and removed citations
- **Uploads:** each upload is one `process_upload` trace, with a span for each stage (extract → chunk → embed → summarise → store), plus its tokens and cost.
- **Trace links:** every answer and every upload in the UI links straight to its trace.
- **Phoenix down:** if Phoenix is unreachable, the app still works; the spans are dropped.

### Evaluation

- **The set:** [`eval/questions.yaml`](backend/eval/questions.yaml) holds 10 questions in 5 conversations, including follow-ups.
- **The script:** [`eval/run_eval.py`](backend/eval/run_eval.py) runs them through the real streaming API.
- **Grading is deterministic** (no LLM judge). The expected ads and values are computed with **plain SQL written separately from the app's query code**. Each answer is checked for:
  - the expected ads, with no extra ones
  - the expected values, within a rounding tolerance
  - required and forbidden phrases
  - a citation from the right file
  - no unverified numbers
- **Output:** results are written to `eval/results/latest.json`, with a trace link for every answer, so a failure can be opened in Phoenix.

| # | Question | Source |
|---|---|---|
| Q1 | What are the main rules in the brand guide I uploaded? | uploads |
| Q2 | Which five ads had the best ROAS last month? | data |
| Q3 | Across all our ads, do the hooks of the five with the highest CTR follow the brand guide? Point to the rules they break. | both |
| Q4 | Of those five, which had the lowest cost per purchase? *(follow-up)* | data |
| Q5 | What does the brand guide say about discounts? *(not in the guide: must say so)* | uploads |
| Q6 | What is the target ROAS in the Winter Walks brief, and which Winter Walks ads were below it? | both |
| Q7 | What was our total spend and overall ROAS for each campaign? | data |
| Q8 | Which calls to action does the brand guide approve, and which of our ads use a CTA that is not approved? | both |
| Q9 | How did video ads compare with image ads on CTR and ROAS? | data |
| Q10 | How much did we spend on TikTok ads? *(the data has no channel: must say so, with no number)* | data |

**Last runs:** 10/10 passed on two consecutive runs, about **$0.03–0.04 per full run**, with median latency of about 3.5 s per answer.

**What the eval caught** (each was fixed and is now covered):
- **Q3:** the model carried "last month" over from Q2. Fixed by making the default period all time.
- **Q3:** rules from an earlier turn were not cited again.
- **Q8:** the model scanned a list by eye and missed an ad. Fixed by adding CTA filters to the SQL tool.
- **Q8:** the model invented a CTA value. The tool now warns about unknown values.

---

## Cost

Prices: $0.30 per 1M input tokens and $2.50 per 1M output tokens for `gemini-3.5-flash-lite`, set in `.env`. On the free tier the real cost is $0; the figures below are what the same usage would cost on the paid tier.

| | Typical cost | Measured on |
|---|---|---|
| **Chat turn** | **≈ $0.003** (range $0.0008–$0.008) | 68 real turns: about 8.7k input and 260 output tokens on average, median latency 3.6 s. Most input tokens are the system prompt and tool results; turns that read a whole document or call several tools cost the most. |
| **Upload, PDF / text** | **≈ $0.001** | 3-page PDF: one summary call (about $0.0009). Embedding runs locally and costs $0. |
| **Upload, video (30–60 s)** | ≈ $0.01 (estimate) | One Gemini call over the video's frames and audio |
| **Full eval run (10 questions)** | ≈ $0.03–0.04 | |

How to read these figures:
- **Pricing source:** cost = tokens × the prices in `.env`. The prices are list prices as I found them; check them against Google's current pricing.
- **Fallback turns:** a turn answered by the fallback model is priced at the main model's rate.
- **Retries:** failed attempts that were retried are not counted.

---

## Decisions and trade-offs

- **The model never does arithmetic or writes SQL.**
  - The ad tools take a whitelisted metric, filters and a named period. The server builds parameterised SQL, resolves "last month" against its own clock, and computes ratios as sum ÷ sum.
  - Results are formatted once (ROAS 2 dp, CTR %, PKR), so the model copies strings instead of rounding.
  - Cost: less flexibility than text-to-SQL. A question the tools can't express is answered as "not tracked" rather than approximately. For a reporting assistant, a wrong number is worse than "I can't".
- **The number check and the citation check are deterministic** and run in `finalize`.
  - They are cheap, they have no false negatives on invented citations, and their results are visible in the UI and the trace.
  - Limit: they prove a cited passage was *retrieved*, not that it *supports* the sentence (see limits).
- **Hybrid retrieval** (pgvector cosine + Postgres full-text, merged with reciprocal rank fusion, k = 60).
  - Brand guides are rule lists, where exact words matter ("emoji", "CTA", "exclamation"). RRF needs no score calibration between the two lists.
  - The agent also sees the similarity score, so it can tell when the material doesn't cover a topic.
- **`read_document` as well as search.** "What are the main rules?" or "check every hook against every rule" needs the whole guide, and search would return only the top passages.
- **Small, location-pure chunks** (about 700 characters, never crossing a page or section). Every citation points to one exact place, at the cost of more chunks per document.
- **Local embeddings** (bge-small-en-v1.5, fastembed on CPU). Uploads use no API quota and send no data to an embedding API. The quality is enough for short marketing documents.
- **Postgres as the job queue** (`FOR UPDATE SKIP LOCKED`, heartbeat, stale recovery, 3 attempts). There's no Redis or Celery to run; jobs survive restarts and are visible with one `select`. Fine at this volume; a real queue would be the next step at scale.
- **One Postgres for everything**, including the LangGraph checkpoints. One service to back up and one place to query; the checkpointer comes from LangGraph itself.
- **Video is watched once at upload.** Gemini returns timestamped segments that become ordinary chunks, so video answers cite `0:04–0:09` the way PDFs cite pages, and chat turns never re-process the video.
  - Alternative considered: a Whisper transcript plus captioned frames. That's more moving parts, and it misses on-screen text, which is often the hook in an ad.
- **The history window is the last 6 turns**, always cut at a user message so a tool call is never separated from its result. The full history stays in the checkpoint; the window only bounds prompt size and cost.
- **Resilience to Gemini errors.** On a 503 or 429, the call is retried once and then sent to `FALLBACK_MODEL`, which has its own free-tier quota. Other errors fail at once. Failed attempts stay visible as errored spans.
- **Gemini by default, OpenAI as an option.** The free tier lets a reviewer run it at no cost. The provider is configuration (`LLM_PROVIDER`), not code.

## Assumptions

- **Ad data:**
  - One row per ad with **lifetime totals**. There is no daily breakdown, so periods such as "last month" filter by **launch date**.
  - There is no channel, platform, audience or region field. Questions about those are answered as "not tracked", with no number.
  - The data is synthetic, for a fictional footwear brand ("Kadam"). Some hooks deliberately break the sample brand guide, so the "both sources" questions have real answers.
  - Launch dates are generated relative to today (or `SEED_ANCHOR_DATE`), so "last month" always has data.
- **Dates:** "last month" means the previous calendar month in `APP_TIMEZONE` (Asia/Karachi).
- **Deployment:** single team, single tenant. Every user sees all uploads and conversations.
- **Uploads:** PDFs have a text layer. Uploads are brand guides, briefs and short video ads (tens of pages, under a minute), not books.

## Known limits

- **Citation check:** it proves the passage was retrieved in this conversation, not that the passage supports the sentence. A model can still attach a real tag to a wrong claim.
- **Unverified-number check:** it is a heuristic. It ignores ad ids, years, list numbering and counts of 10 or less, and a number that coincidentally appears in a tool result passes.
- **Video ingestion:** built and wired through the same pipeline, but not tested end to end with a real video ad in the final model configuration. The model's own timestamps are trusted.
- **Scans:** no OCR, so scanned PDFs are rejected with a clear message. .docx, slides and images are not supported.
- **No authentication and no per-user data isolation.**
- **One question at a time per conversation:** a second message while one is answering gets HTTP 409.
- **Turns older than the last 6** are stored but not sent to the model.
- **Free-tier Gemini** often returns 503 "high demand" or 429 rate limits. The fallback model covers most cases; when both fail, the user gets a readable message and the trace records it.
- **The eval is small** (10 questions) and uses string and number rules. It catches regressions on these questions but does not measure answer quality broadly.
- **Not deployed:** local Docker only.

## With another week

1. **Claim-level grounding:** check that each cited passage actually supports its sentence (an entailment model or a cheap LLM judge, shown in the UI and the trace). Do the same for numbers, matched to the specific tool row.
2. **A bigger eval:** 50+ questions, adversarial and ambiguous ones, video questions, and multi-turn reference resolution, tracked over time as Phoenix experiments with a pass-rate gate in CI.
3. **Auth and per-user/team isolation:** a `team_id` on uploads, conversations and turns, enforced in every query and in retrieval.
4. **A daily ad metrics table** (date × ad), so "spend last week" means spend that happened last week, plus channel and placement fields if the real data has them.
5. **Deploy:** managed Postgres, the API and worker on a small container host, Phoenix Cloud.
6. **Retrieval:** a reranker, OCR for scanned PDFs, and .docx and slides support.
7. **Memory:** summarise turns that fall out of the 6-turn window instead of dropping them.
8. **Cost:** cache the static part of the system prompt, and track prices per model so fallback turns are priced correctly.

---

## Repository layout

```
backend/app/
  agent/       graph.py (LangGraph), tools.py, prompts.py, checks.py (citations, number check)
  ads/         seed.py (36 synthetic ads), queries.py (whitelisted SQL metrics)
  ingestion/   pipeline.py, worker.py (Postgres job queue), extract.py, chunking.py, embeddings.py, video.py
  retrieval/   search.py (hybrid search + RRF)
  api/main.py  FastAPI: uploads, conversations, SSE streaming, serves the UI
  llm.py       model factory, retry + fallback, cost
  observability.py, mcp_server.py, schema.sql, config.py
backend/eval/  questions.yaml, run_eval.py
backend/tests/ 22 tests (fake LLM, real Postgres)
frontend/src/  React + TypeScript (Vite): Chat, Library (uploads), Ad data
samples/       kadam-brand-guide.pdf, winter-walks-brief.md, make_samples.py
```
