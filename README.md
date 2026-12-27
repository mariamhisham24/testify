# Testify

**What happens if a customer clicks "Place order" twice?**

Testify checks how websites handle unexpected user behavior in a real Chromium browser. When it finds a possible bug, it replays the steps in two fresh browser contexts. Only issues that reproduce both times earn the **Verified 2/2** label.

[Watch the English video (60 seconds, 1080p)](https://github.com/mariamhisham24/testify/raw/refs/heads/main/docs/media/testify-en.mp4) - [Open Testify (closed beta)](https://trytestify.vercel.app) - [Benchmark results](#measured-results) - [Run locally](#run-locally)

[![Watch Testify explore unexpected user behavior, including double clicks and network interruptions](docs/media/testify-preview.jpg)](https://github.com/mariamhisham24/testify/raw/refs/heads/main/docs/media/testify-en.mp4)

## What a scan tells you

1. **What broke?** Each verified finding includes steps to reproduce it, evidence, a reference and a suggested fix.
2. **What ran?** Check the pages reached and the actions the selected mode allowed. If a login screen or a blocked request limits coverage, Testify withholds scores.
3. **Which requirements did the site meet?** Optionally upload a product requirements document (PRD) before scanning. The report links each result to the original wording.

Read the report online or export a PDF in English or Arabic with right-to-left layout. JSON and issue exports are also available.

## Choose a testing mode

Only scan sites you own or have permission to test.

| Action | Safe Live | Full Chaos |
| --- | --- | --- |
| Public websites | Available after sign-in | Requires domain verification |
| Navigate and type into fields | Yes | Yes |
| Submit forms and test duplicate submissions | Skipped | Allowed |
| Exercise checkout controls | Skipped | Allowed |
| Bounded load test | Unavailable | Optional |
| Real payments | Never | Never |
| Request cap | 500 | 2,000 |

On a site without forms or checkout, both modes may find the same issues. The table describes what each mode permits. The report shows which checks actually ran.

## How it works

### Browser checks

Five deterministic Playwright scripts simulate common user behaviors. The selected mode controls which actions can run.

| Persona | What it tries |
| --- | --- |
| Double Clicker | Submits forms and clicks primary actions twice, looking for duplicate orders, duplicate records, and missing idempotency |
| Input Fuzzer | Enters boundary and invalid values (negative quantities, empty required fields, oversized text) and checks validation |
| Impatient Navigator | Clicks through navigation quickly and repeatedly, looking for corrupted state and broken flows |
| RTL Breaker | Switches the page to a right-to-left Arabic layout and checks for overflow, overlap, and direction bugs |
| Flaky Network | Drops and throttles the network mid-action and checks for stuck loading states and lost work |

A static UX auditor (duplicate calls to action, dead controls, missing
labels, contrast and accessibility issues) and a set of security
checks (security headers, cookie flags, exposed secrets in page code,
and similar) run alongside the personas.

### From a requirement to a test result

For example, a PRD might say **"A double-click on Place order must not create two orders."**

| Result | What happened in this example |
| --- | --- |
| Fail | A duplicate order appeared in both verification runs. |
| Pass | The duplicate submission check ran and found no verified duplicate. |
| Not tested | Safe Live skipped checkout, or the scanner could not reach the order button. |

Testify extracts acceptance criteria with structured output validated by Pydantic. It uses Groq when configured and a deterministic extractor otherwise. The report identifies the method used. A pass covers only the checks that ran.

### Advanced RAG citations

Every finding is matched to guidance from a curated knowledge base
(WCAG, Nielsen usability heuristics, RTL layout rules, and fix
patterns) stored in PostgreSQL with pgvector. Retrieval is hybrid:
vector candidates are reranked with BM25-style keyword scoring over a
rewritten, synonym-expanded query (Arabic and English terms bridge to
each other), so exact terms such as `HttpOnly` or `frame-ancestors`
are not lost to embedding similarity. Each citation carries its
retrieval provenance. You can also upload your own documents. They are
indexed per account and cited with clear source labels.

### Device and text-size checks

Testify checks the root page at widths of 360, 768 and 1280 pixels and at 200% text size. It identifies the element causing overflow or clipping and groups repeated findings.

### Load test

On ownership-verified domains (or the local demo), Testify ramps
virtual users against the target and reports where it breaks: the
concurrency level at which errors cross the failure threshold, with
latency percentiles. The test aborts early once errors pass a safety
ceiling, to protect the target.

## Architecture

| Layer | Technology |
| --- | --- |
| Frontend | Next.js, React, TypeScript, Tailwind CSS, English/Arabic with RTL, light and dark themes |
| Backend | FastAPI (Python), SQLAlchemy, Alembic migrations |
| Browser automation | Playwright (Chromium) |
| Database | PostgreSQL with pgvector (Neon in the hosted setup) |
| Retrieval | fastembed embeddings, hybrid vector + BM25 reranking, query rewriting |
| LLM (optional) | Groq, for structured-output criteria extraction and unverified vision suggestions |
| Email | Brevo (confirmation and password-reset mail) |
| Demo target | Express "Broken Store" with seeded bugs (`demo-store/`) |

The browser only talks to the Next.js origin. `/api/*` is rewritten
server-side to the FastAPI backend, so the backend URL is never
shipped to clients. Scans run as in-process jobs in the backend (see
Limitations).

## Measured results

All numbers below come from the seeded benchmark and fixture matrix in
this repository (`backend/benchmark/`, `backend/fixtures/`,
`backend/rag_eval/`), run against the local Broken Store demo and
local fixture sites. Results describe these fixtures only.

| Measurement | Result |
| --- | --- |
| Seeded-bug recall | 24/24 |
| Recall including load test | 25/25 (breaking point: 10 virtual users) |
| Precision vs. seeded bugs | 24/26 |
| Precision including labelled genuine findings | 26/26 |
| Unverified findings in final report | 0 |
| Clean fixture (false-positive control) | 0 false positives, Health 100/100, Clarity 100/100 |
| Advanced RAG, hybrid + rewrite + rerank (60 chunks, 15 labelled queries) | hit@3 1.0, MRR 0.9667 |
| Advanced RAG, vector-only baseline | hit@3 0.9333, MRR 0.7778 |
| Stored artifacts per scan | about 13 KB |

The two findings beyond the seeded set were labelled genuine after
manual review, which is why precision is reported both ways. Blocked,
login-gated, Arabic, single-page-app, and slow fixtures are reported
with limited coverage rather than a clean score.

## Run locally

Prerequisites: Python 3.12, Node.js 22, and a PostgreSQL database
with the pgvector extension (a free Neon database works). Three
processes, three terminals: demo store on port 3001, backend on 8000,
frontend on 3000.

### 1. Demo store (seeded target)

```bash
cd demo-store
npm install
npm start          # http://localhost:3001
```

### 2. Backend

```bash
cd backend
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
playwright install chromium
```

In `backend/.env.local`, set `DATABASE_URL` to your PostgreSQL connection string and `JWT_SECRET` to a long random value. Keep this file private. Add these local demo settings:

```bash
ENVIRONMENT=demo
ALLOW_LOCAL_TARGETS=true
```

`ENVIRONMENT=demo` with `ALLOW_LOCAL_TARGETS=true` is what permits
scanning the local demo store. Production mode refuses both local
targets and development secrets. Optional settings: `GROQ_API_KEY`
(enables LLM criteria extraction and vision suggestions),
`BREVO_API_KEY` and `EMAIL_FROM` (real confirmation/reset email).
Without them, mail is captured to a local outbox and not delivered.
Set `FRONTEND_URL` to the origin used in email links.

Then migrate and run:

```bash
alembic upgrade head
uvicorn app.main:app --host 127.0.0.1 --port 8000
```

### 3. Frontend

```bash
cd frontend
npm install
npm run dev        # http://localhost:3000
```

Open http://localhost:3000, register, and start a scan against
`http://localhost:3001` in Safe Live mode. Leave load testing off for this first scan.
 `npm run build` and `npm run start`
(port 3000) run the production build. `npm run lint` lints.

### Tests and benchmarks

```bash
cd backend
pip install -r requirements.txt -r requirements-dev.txt
python -m pytest tests -q
python -m benchmark.run_benchmark   # demo store must be running on :3001
python -m fixtures.run_matrix       # fixture sites, incl. the clean control
python -m rag_eval.run_eval         # retrieval evaluation
```

## Safety and ethics

- Full Chaos actions and load tests run only on domains with proven
  ownership, or on the built-in local demo.
- Safe Live never submits forms or changes state on third-party sites.
- Private, loopback, and internal addresses are blocked server-side,
  including through redirects (SSRF protection). The single local
  exception is the demo store, enabled only by explicit server
  configuration and refused in production.
- Request budgets, concurrency caps, and early load-test abort limit
  the load any scan can place on a target.
- Real payments and destructive actions are prohibited.
- Only scan sites you own or have permission to test.

## Limitations

- The personas are deterministic scripts, not LLM agents. They are
  reproducible by design, but they only explore the paths they were
  written to explore.
- Groq vision suggestions are unverified: they are shown separately,
  clearly labelled, and never affect scores or the verified findings.
- Scan jobs run in-process in a single backend instance. A restart
  fails interrupted scans (with credit refund) instead of resuming
  them.
- Full Chaos and load testing require an ownership-verified domain.
  Unverified sites can only be scanned in Safe Live mode.
- Requirement-coverage "pass" means the mapped check ran and found
  nothing verified - it is evidence about the checks that ran, not a
  guarantee that the requirement holds everywhere.

## License

MIT. Copyright (c) 2026 Mariam Hisham. See [LICENSE](LICENSE).
