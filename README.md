# Reddit Match Thread Recap

A private web app and CLI for turning Reddit Dota 2 match threads into Markdown recaps or in-app ESL clip research notes.

The web app wraps the existing `reddit_recap.py` behavior so the generated markdown stays close to the local script output.

## Features

- HTTP Basic Auth for the whole hosted app
- Paste a Reddit thread URL and generate markdown
- Shows title, subreddit, source URL, and sampled comment count
- Copy markdown to clipboard
- Download a safe `.md` filename based on the Reddit title
- Optional server-side OpenAI review, no database required

## Environment

Copy `.env.example` and fill in real values:

```bash
cp .env.example .env
```

Required:

```env
APP_USERNAME=
APP_PASSWORD=
FRONTEND_ORIGIN=
REDDIT_CLIENT_ID=
REDDIT_CLIENT_SECRET=
REDDIT_USER_AGENT=
```

Optional if your Reddit app setup needs script-user credentials:

```env
REDDIT_USERNAME=
REDDIT_PASSWORD=
```

Do not commit real `.env` files.

## Local Web App

Backend:

```bash
cd backend
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --reload
```

Frontend, in another terminal:

```bash
cd frontend
npm install
npm run dev
```

Open `http://localhost:5173`. API requests proxy to `http://127.0.0.1:8000`.

If the frontend is deployed separately from the backend, set this on the frontend service:

```env
VITE_API_URL=https://your-backend-service.up.railway.app
```

And set this on the backend service:

```env
FRONTEND_ORIGIN=https://your-frontend-service.up.railway.app
```

Leave `VITE_API_URL` unset for local dev with the Vite proxy or for a single-service FastAPI deploy.

For production-like local serving from FastAPI:

```bash
cd frontend
npm install
npm run build

cd ../backend
source .venv/bin/activate
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

Open `http://localhost:8000`. Basic Auth protects the built frontend and `/api/recap`.

## CLI Usage

The original CLI still works:

```bash
python backend/app/reddit_recap.py "https://www.reddit.com/r/DotA2/comments/abc123/match_thread_ti_finals/"
```

Fast mode:

```bash
python backend/app/reddit_recap.py "https://www.reddit.com/r/DotA2/comments/abc123/..." --mode fast
```

Custom sample budget:

```bash
python backend/app/reddit_recap.py "https://..." --max-comments 40 --top 15 --controversial 15 --new 10
```

Outputs are written to `./outputs/`.

## API

`POST /api/recap`

Request:

```json
{
  "url": "https://www.reddit.com/r/DotA2/comments/..."
}
```

Response:

```json
{
  "title": "Post title here",
  "subreddit": "DotA2",
  "url": "https://reddit.com/r/DotA2/comments/...",
  "comment_count": 60,
  "markdown": "# Reddit Recap...",
  "filename": "2026-05-30_blast-slam-vii-thread.md"
}
```

## Deployment

Railway can run this as a single Python web service:

1. Add the environment variables from `.env.example`.
2. Use a build command that installs Python and frontend dependencies, then builds Vue:

```bash
pip install -r backend/requirements.txt && cd frontend && npm install && npm run build
```

3. Use this start command:

```bash
cd backend && uvicorn app.main:app --host 0.0.0.0 --port $PORT
```

FastAPI serves both `/api/recap` and the built frontend from `frontend/dist`.

## Find clip leads

Add `OPENAI_API_KEY` to the root `.env` yourself. Create a project key at
https://platform.openai.com/api-keys and enable API billing at
https://platform.openai.com/settings/organization/billing/overview.
A ChatGPT subscription does not configure this app's API billing.
Never put secrets in `VITE_` variables. Optional `OPENAI_MODEL` defaults to
`gpt-6.1-terra`; `gpt-5.4-mini` is a cheaper alternative. The Markdown export
works without OpenAI credentials and retains its original compact sample.

Local commands from the repository root:

```bash
python3 -m venv .venv
.venv/bin/pip install -r backend/requirements.txt
.venv/bin/uvicorn backend.app.main:app --host 127.0.0.1 --port 8000
# Another terminal:
cd frontend
npm ci
npm run dev
```

Open http://localhost:5173 and use your existing `.env` app username/password
when prompted. Paste the thread and click **Find clip leads**. The response
starts a background job; the page polls authenticated status requests and shows
collection/analysis progress, elapsed time, completed-window progress, and a live character count. OpenAI text is streamed into the job and appears in the notes during each window (the page checks for updates every 1.5 seconds). There is no invented percentage for a model response: the bar measures finished windows. Before text starts, the page explains that OpenAI is processing and shows time since the last activity. Markdown notes include headings, quoted evidence,
UTC reaction anchors, uncertainty, and linked comment IDs. Copy research exports
Markdown with source links. Existing results remain visible during subsequent
requests. Reloading the tab resumes polling using a session-storage job ID.

Collection expands all available Reddit placeholders with PRAW's rate-limit
handling, includes nested replies, preserves complete bodies and parent IDs,
anonymizes authors, removes duplicate IDs, known bots and empty/deleted bodies,
and sorts chronologically. A deleted author alone does not discard surviving text.
The UI separately reports Reddit's total, unique retrieved comments, exclusions,
eligible comments, and comments sent to analysis. Reddit's reported total can
include unavailable comments. Coverage gaps are flagged, not disguised as full coverage.

Consecutive approximately 24,000-token windows include parents and 10 overlapping
reactions for context. There is no comment-count cap, score filter or body
truncation. Each input including instructions and context is checked against a
conservative 100,000-token ceiling; oversized inputs fail explicitly. Token counts
use `o200k_base` as an estimate; actual API usage is authoritative. First use of
tiktoken downloads its vocabulary. The configured model must support at least
116,000 tokens of context and a 16,000-token output budget, plus `low` reasoning
for GPT-5/6 models. Other model families omit that reasoning parameter.

Each window is a separate Responses request (`store=false`, no tools).
Research is ranked within windows, not globally synthesized: this preserves obscure
leads and avoids another paid reduction that could omit them. The same event can
appear across window boundaries. If generation is truncated, counts mean comments
sent, not proof every comment was fully considered. Truncation is clearly flagged.
Already-completed windows and any text streamed from an interrupted window remain available if a later request fails. A broken stream is never automatically restarted, avoiding duplicate charges. Usage and cost totals include only requests for which OpenAI returned final usage. Actual input
and output usage is summed. Displayed cost is a conservative standard-rate estimate
(no cache discounts) for the two documented models; unknown models show tokens only.
Timeouts are not automatically retried, since they may have incurred charges;
explicit rate-limit/transient server responses have bounded backoff retries.
Failed/timed-out requests may incur charges not included in returned usage.

### Cost assumptions

Official docs checked December 13, 2026:
- https://developers.openai.com/api/docs/models/gpt-6.1-terra
- https://developers.openai.com/api/docs/models/gpt-5.4-mini
- https://developers.openai.com/api/reference/resources/responses/methods/create

Terra standard pricing is $1 input / $5 output per million tokens. Mini is
$0.75 / $4.50. These are model-selection starting points; Dota lead quality still
needs a real paid review and human comparison.

Assume 100 input tokens per comment including metadata, 2,000 instructions/context
tokens and 2,000 output tokens per window, with 24,000 main input tokens/window:

| Comments | Windows | Input / output tokens | Terra estimate | Mini estimate |
| --- | --- | --- | --- | --- |
| 500 | 3 | 56,000 / 6,000 | $0.086 | $0.069 |
| 1,000 | 5 | 110,000 / 10,000 | $0.160 | $0.128 |
| 2,000 | 9 | 218,000 / 18,000 | $0.308 | $0.245 |

Long comments, parent context, reasoning tokens and more leads increase cost.
Actual output tokens include reasoning tokens. These are estimates, not caps.

### Railway before deployment

Keep existing `APP_USERNAME`, `APP_PASSWORD`, `REDDIT_CLIENT_ID`,
`REDDIT_CLIENT_SECRET`, and `REDDIT_USER_AGENT`. Add backend-only
`OPENAI_API_KEY`; optionally `OPENAI_MODEL=gpt-6.1-terra`.
`FRONTEND_ORIGIN` and frontend `VITE_API_URL` are needed only for split services.
Use the build/start commands above in Deployment with **one Uvicorn worker and
one replica**. Root `requirements.txt` also contains the review dependencies.
The repository does not contain a Railway service configuration to verify against
the dashboard, so verify its actual build/start commands before release.

Review creation and polling requests return quickly; long Reddit/OpenAI work
runs outside the HTTP request to avoid proxy request timeouts. This intentionally
simple in-process queue permits one active review, stores at most 20 jobs for
24 hours, and reuses completed results for 15 minutes by Reddit post ID (no paid
repeat click). It requires an always-running service; Railway sleep/restart/deploy
clears jobs and cached results. No durable queue or database is provided. A tab
reload resumes an existing job, but a backend restart cannot. Keep the tab open or
copy notes when finished. Large-thread collection can take minutes under Reddit
rate limits. Do not scale to multiple workers without shared job storage.

### Validation

```bash
cd backend
../.venv/bin/python -m unittest test_review -v
cd ../frontend
npm run build
```

Tests cover URL host validation, authentication, duplicate job suppression,
comment deduplication/filtering, retained long/low-score replies, complete
chronological chunk coverage, parent context, Responses request settings, usage,
partial failure, SSE parsing, live text callbacks, stream interruptions without duplicate retries, incomplete response usage, and the Markdown route. No tests make paid API calls.

Real Reddit test: the supplied DreamLeague December 13 thread returned 911 unique
readable comments against 915 reported, with a coverage gap flagged. Counts may
change. The original Markdown export also returned 55 sampled comments and a nonempty Markdown document. Paid end-to-end research also completed successfully: all 911 eligible comments were sent across three windows, with 62,615 input and 9,257 output tokens and an estimated standard-rate cost of $0.1089. The completed UI rendered source links and usage statistics. Reddit reports four additional comments that were unavailable to the collector.
