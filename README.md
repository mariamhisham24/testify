# Testify

**Adversarial QA for your website: five automated personas try to break it, and every reported bug is reproduced twice before it reaches your report.**

Testify scans a website the way difficult users do — double-clicking
buttons, entering invalid input, navigating impatiently, switching to a
right-to-left layout, and losing the network mid-action. Findings are
only reported after they reproduce in two independent verification
runs, so the report contains confirmed bugs with reproduction steps,
evidence, a standards citation, and a suggested fix — not a list of
maybes. The interface and the PDF report are available in English and
Arabic (full RTL).

## The problem

Small product teams ship websites without a dedicated QA team. The
bugs that hurt most are rarely crashes on the happy path; they are
duplicate orders from a double click, forms that accept negative
quantities, layouts that break in Arabic RTL, controls that do nothing,
and pages that hang forever when the network drops. Manual testing
misses these because testers behave well. Automated scanners miss them
because they check markup, not behaviour. And AI-generated bug lists
are hard to trust, because nothing proves the bug actually happens.

Testify is built around that last point: a finding is not a finding
until it has been reproduced twice.

## What it does

- Runs five deterministic adversarial personas plus static UX and
  security checks against a target site in a real Chromium browser
  (Playwright).
- Verifies every candidate finding with a **Verified 2/2 replay**: the
  recorded steps are replayed in fresh browser contexts, and only
  findings that reproduce both times are reported. Everything else is
  discarded, and the discard count is shown.
- Reports honest coverage. If a site blocks the scanner, hides behind
  a login or a captcha, or could only be partially audited, the report
  says coverage was limited instead of presenting a clean score.
- Checks your own requirements: upload a PRD and Testify extracts its
  acceptance criteria and reports each one as pass, fail, or not
  tested, with evidence.
- Runs a bounded load test on domains you have proven you own, and
  reports the breaking point in concurrent virtual users.
- Produces a structured report (web view, PDF in English or Arabic,
  JSON and issue exports) with Health and Clarity scores, reproduction
  steps, annotated evidence, standards citations, and fix guidance.

## How it works

### Personas

Each persona is a deterministic Playwright script — the same page
produces the same behaviour on every run, which is what makes 2/2
verification meaningful. They are not LLM agents.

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

### Verified 2/2

Every candidate finding carries recorded reproduction steps. Before
anything is scored or shown, the verifier replays those steps twice in
fresh browser contexts. Findings that reproduce 2/2 are reported;
findings that do not are discarded and counted. In the current
benchmark this produced zero unverified findings in the final report.

### Modes and guardrails

- **Safe Live** — for any public site. Read-only behaviour: no form
  submissions, no state-changing requests, strict request budgets.
- **Full Chaos** — submit-class actions, active probes, and load
  testing. Available only for domains whose ownership you have proven
  (a verification file on the domain), or for the built-in local demo
  store.

Guardrails are enforced server-side, not by the UI: private and
loopback targets are blocked (SSRF protection), redirects cannot pull
a scan onto a different host or into local addresses, request counts
and concurrency are capped, and payment and destructive actions are
never clicked. A scan of a site you do not own cannot spend your
credits twice, and a scan that was fully blocked is refunded.

### Requirement coverage from your PRD

Upload a product requirements document and Testify turns it into a
test plan. Acceptance criteria are extracted with structured output
(a validated Pydantic schema; an LLM via Groq when configured, a
deterministic extractor otherwise — the report always labels which one
ran). Each criterion is mapped to the checks Testify actually
executes and reported as:

- **fail** — only when a Verified 2/2 finding matches the criterion;
- **pass** — only when the mapped check demonstrably ran on an audited
  page and produced no matching verified finding;
- **not tested** — everything else. Absence of evidence is never
  reported as a pass.

### Advanced RAG citations

Every finding is matched to guidance from a curated knowledge base
(WCAG, Nielsen usability heuristics, RTL layout rules, and fix
patterns) stored in PostgreSQL with pgvector. Retrieval is hybrid:
vector candidates are reranked with BM25-style keyword scoring over a
rewritten, synonym-expanded query (Arabic and English terms bridge to
each other), so exact terms such as `HttpOnly` or `frame-ancestors`
are not lost to embedding similarity. Each citation carries its
retrieval provenance. You can also upload your own documents; they are
indexed per account and cited with clear source labels.

Measured on 15 labelled queries over a 60-chunk corpus, the hybrid
pipeline reaches hit@3 of 1.0 and MRR of 0.9667, against a vector-only
baseline of hit@3 0.9333 and MRR 0.7778. The evaluation harness is in
`backend/rag_eval/`.

### Device and text-size checks

The root page is also audited across a small device matrix (360, 768,
and 1280 px widths) and at 200% text size. A layout that only breaks
on a small phone, or text that is cut off when enlarged, is reported
with the offending element named — differential checks, so a page
that already breaks at an audited size is reported once, not twice.

### Load test

On ownership-verified domains (or the local demo), Testify ramps
virtual users against the target and reports where it breaks: the
concurrency level at which errors cross the failure threshold, with
latency percentiles. The test aborts early once errors pass a safety
ceiling, to protect the target.

### Report

The scan page shows live progress, then Health and Clarity scores
with a deduction breakdown, coverage status, the load verdict, and
the verified findings. Each finding expands to reproduction steps,
evidence, the standards citation, and a suggested fix. Reports export
as a PDF (English or Arabic), JSON, and issue-ready formats. A scan
stores about 13 KB of artifacts; PDFs are generated on demand and
evidence images are compressed and deduplicated.

Accounts include email confirmation and password reset (sent via
Brevo), per-account scan history and credits, domain ownership
verification, and tenant isolation: your scans, documents, and PRDs
are never visible to another account.

## Architecture

| Layer | Technology |
| --- | --- |
| Frontend | Next.js, React, TypeScript, Tailwind CSS; English/Arabic with RTL, light and dark themes |
| Backend | FastAPI (Python), SQLAlchemy, Alembic migrations |
| Browser automation | Playwright (Chromium) |
| Database | PostgreSQL with pgvector (Neon in the hosted setup) |
| Retrieval | fastembed embeddings, hybrid vector + BM25 reranking, query rewriting |
| LLM (optional) | Groq, for structured-output criteria extraction and unverified vision suggestions |
| Email | Brevo (confirmation and password-reset mail) |
| Demo target | Express "Broken Store" with seeded bugs (`demo-store/`) |

The browser only talks to the Next.js origin; `/api/*` is rewritten
server-side to the FastAPI backend, so the backend URL is never
shipped to clients. Scans run as in-process jobs in the backend (see
Limitations).

## Measured results

All numbers below come from the seeded benchmark and fixture matrix in
this repository (`backend/benchmark/`, `backend/fixtures/`,
`backend/rag_eval/`), run against the local Broken Store demo and
local fixture sites. They are benchmark results, not customer results.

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

Create `backend/.env.local` (never commit it):

```bash
DATABASE_URL=postgresql://user:password@host/dbname
JWT_SECRET=replace-with-a-long-random-value
ENVIRONMENT=demo
ALLOW_LOCAL_TARGETS=true
```

`ENVIRONMENT=demo` with `ALLOW_LOCAL_TARGETS=true` is what permits
scanning the local demo store; production mode refuses both local
targets and development secrets. Optional settings: `GROQ_API_KEY`
(enables LLM criteria extraction and vision suggestions),
`BREVO_API_KEY` and `EMAIL_FROM` (real confirmation/reset email;
without them, mail is captured to a local outbox and not delivered),
and `FRONTEND_URL` (origin used in email links).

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
`http://localhost:3001` in Safe Live mode with the load test on.
Demo-store scans are free. `npm run build` and `npm run start`
(port 3000) run the production build; `npm run lint` lints.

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

Testify is a testing tool, and it is deliberately hard to misuse:

- Full Chaos actions and load tests run only on domains with proven
  ownership, or on the built-in local demo.
- Safe Live never submits forms or changes state on third-party sites.
- Private, loopback, and internal addresses are blocked server-side,
  including through redirects (SSRF protection). The single local
  exception is the demo store, enabled only by explicit server
  configuration and refused in production.
- Request budgets, concurrency caps, and early load-test abort limit
  the load any scan can place on a target.
- Payment and destructive controls are never activated.
- Only scan sites you own or have permission to test.

## Limitations

Honest limits of the current version:

- The personas are deterministic scripts, not LLM agents. They are
  reproducible by design, but they only explore the paths they were
  written to explore.
- Groq vision suggestions are unverified: they are shown separately,
  clearly labelled, and never affect scores or the verified findings.
- There is no public deployment yet; Testify currently runs locally
  and in a private beta setup.
- Scan jobs run in-process in a single backend instance. A restart
  fails interrupted scans (with credit refund) instead of resuming
  them; a real job queue is future work.
- Full Chaos and load testing require an ownership-verified domain;
  unverified sites can only be scanned in Safe Live mode.
- Requirement-coverage "pass" means the mapped check ran and found
  nothing verified — it is evidence about the checks that ran, not a
  guarantee that the requirement holds everywhere.

## License

MIT. Copyright (c) 2026 Mariam Hisham. See [LICENSE](LICENSE).
