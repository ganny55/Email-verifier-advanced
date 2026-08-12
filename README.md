# Email Verifier — Bulk Email Verification & Person-Like Classification SaaS

## v2 changelog (deliverability-first upgrade)

- **SMTP verification is ON by default** (`SMTP_ENABLED=true`). It requires
  outbound TCP :25 — see [SMTP verification](#5-smtp-verification--the-outbound-25-caveat)
  for the caveat if your host blocks it.
- **New 4-tier classification**: `VALID / INVALID / RISKY / UNKNOWN`, stored
  as `verification_tier` on every record and still mapped onto the original
  3 exported files (`RISKY` + `UNKNOWN` both land in `UNCERTAIN_EMAILS.xlsx`,
  distinguishable via the new `verification_tier` and `risk_flags` columns).
- **`person_likelihood_score` is now purely supplementary** — it can no
  longer, by itself, prevent a deliverable address (e.g.
  `johnsmith123@gmail.com`) from reaching `VALID`. It still contributes a
  small (10%) share of `confidence_score` and is exported for reference.
- **Disposable / role / generic / test / catch-all are now RISKY signals**,
  not automatic `INVALID` — they describe a business risk about the address,
  not a claim that the mailbox doesn't exist. A confirmed SMTP rejection
  (mailbox doesn't exist) is what makes something `INVALID`.
- **SMTP responses are classified into 5 outcomes**: `SMTP_ACCEPTED`,
  `SMTP_REJECTED` (definitive), `SMTP_BLOCKED` (provider/network
  restriction — rate limit, IP reputation, policy — matched via
  `network.blocked_response_keywords` in `rules.yaml`), `SMTP_TEMPORARY_FAILURE`
  (incl. greylisting), and `SMTP_TIMEOUT`/`SMTP_UNCERTAIN`/`SMTP_UNAVAILABLE`.
  **`SMTP_BLOCKED` and anything inconclusive never produce a false `INVALID`.**
- **Retries with exponential backoff** per MX host
  (`network.smtp_max_retries`, `smtp_backoff_base_seconds`, `smtp_backoff_max_seconds`),
  falling back to the next MX host in priority order.
- **Per-domain concurrency + rate limiting** (`app/services/rate_limiter.py`)
  so one large domain in a batch can't be hammered and doesn't get you
  blocklisted.
- **Deduplication now preserves the original row mapping**: each unique
  normalized address is verified exactly once (so SMTP probing stays
  affordable on lists with heavy repetition), but every original input row
  — including every duplicate occurrence — gets its own row in the
  appropriate export file, reusing the canonical result. Nothing is
  silently dropped.
- **Benchmark module compares the 4-tier `verification_tier`** and reports
  precision/recall/F1 per tier plus overall false-positive rate,
  false-negative rate, and uncertain (`RISKY`+`UNKNOWN`) rate. New
  `scripts/compare_benchmarks.py` diffs an old-engine run against a
  new-engine run on the same labelled dataset.
- **Frontend** now shows all 4 tiers with distinct colors/badges and an
  always-visible legend explaining what each tier means.
- **Additive DB migration** (`app/database.py::_run_additive_migrations`)
  adds the new columns to an existing v1 SQLite/Postgres database
  automatically on startup — no manual migration needed for this release.


A multi-signal bulk email verification platform. Upload a CSV/XLSX of up to
100k+ addresses; the system classifies each into three honest buckets:

- **`PERSONAL_VALID_EMAILS.xlsx`** — high-confidence, person-like, deliverable
- **`INVALID_OR_UNUSABLE_EMAILS.xlsx`** — bad syntax, no MX, disposable, role-based, generic/test/placeholder, SMTP-rejected
- **`UNCERTAIN_EMAILS.xlsx`** — catch-all domains, SMTP timeouts/greylisting, ambiguous person-likelihood

**What this system does *not* claim:** it never asserts that an address
proves the identity of a real individual, and it never reports 100%
accuracy. `PERSON_LIKELIHOOD_SCORE` is a pattern-based estimate; an
`SMTP_ACCEPTED` response means the receiving server currently accepts mail
for that address, not that a human mailbox owner has been confirmed. See
[Important Limitations](#important-limitations).

---

## 1. Architecture

```
Upload (CSV/XLSX)
   │
   ▼
Column auto-detection ──▶ Normalization ──▶ Deduplication
   │
   ▼
┌─────────────────────────────────────────────────────────┐
│  Per-record pipeline (app/services/pipeline.py)          │
│  Syntax → DNS/MX → Disposable → Role → Generic/Test/     │
│  Placeholder → Person-likelihood → SMTP → Catch-all →    │
│  Provider → Multi-signal classifier                      │
└─────────────────────────────────────────────────────────┘
   │
   ▼
PostgreSQL (email_records, verification_jobs)
   │
   ▼
Excel export (3 files) ──▶ Download center
```

Jobs run in the background (thread pool by default; Celery+Redis as an
opt-in scaling path — see [Scaling to Celery](#scaling-to-celery)) so an
80k-row upload never blocks an HTTP request or freezes the browser.

### Project structure

```
email-verifier/
├── app/
│   ├── main.py              FastAPI app + static frontend mount
│   ├── config.py            Settings (.env) + rules.yaml loader
│   ├── database.py          SQLAlchemy engine/session
│   ├── api/routes.py        REST endpoints
│   ├── models/               VerificationJob, EmailRecord (SQLAlchemy)
│   ├── schemas/               Pydantic response models
│   ├── repositories/         DB access layer (job_repository)
│   ├── services/              Every engine: parser, normalize, syntax_engine,
│   │                          dns_engine, disposable_engine, role_engine,
│   │                          generic_engine, person_engine, smtp_engine,
│   │                          catchall_engine, provider_engine, classifier,
│   │                          exporter, pipeline, benchmark
│   ├── workers/                job_runner (thread backend), celery_app (optional)
│   └── rules/lists.py          Loads/caches the flat-file rule lists
├── data/                       disposable_domains/, role_prefixes/,
│                                generic_patterns/, provider_profiles/
├── config/rules.yaml            Central, hot-editable thresholds/weights
├── frontend/index.html          Upload → progress → download dashboard
├── tests/                       Unit tests per engine + classifier
├── scripts/                     cleanup_retention.py, run_benchmark.py
├── Dockerfile / docker-compose.yml
└── .env.example
```

Business logic lives entirely in `app/services/`; `app/api/routes.py`
only orchestrates HTTP concerns. No classification threshold is
hard-coded outside `config/rules.yaml`.

---

## 2. Installation (local development)

Requires Python 3.11+.

```bash
git clone <this-repo>
cd email-verifier
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

By default `DATABASE_URL` in `.env.example` points at a local SQLite file
(`results/app.db`) — no Postgres/Redis required to try it out.

```bash
uvicorn app.main:app --reload
```

Open `http://localhost:8000` for the dashboard, `http://localhost:8000/docs`
for the interactive OpenAPI docs.

---

## 3. Docker

```bash
cp .env.example .env
docker compose up --build
```

This starts `web` (FastAPI), `postgres`, and `redis`. The default
`JOB_BACKEND=thread` means jobs run inside the `web` container itself —
`redis`/`postgres` are still provisioned so you can flip to
`JOB_BACKEND=celery` without re-architecting anything.

To also run a Celery worker:

```bash
JOB_BACKEND=celery docker compose --profile celery up --build
```

---

## 4. Environment variables

See `.env.example` for the full, commented list. Key ones:

| Variable | Purpose |
|---|---|
| `DATABASE_URL` | SQLite for dev, Postgres for production |
| `JOB_BACKEND` | `thread` (default, zero extra services) or `celery` |
| `SMTP_ENABLED` | Off by default — see [SMTP verification](#5-smtp-verification--why-its-off-by-default) |
| `MAX_UPLOAD_MB` / `MAX_CONCURRENCY` | Upload and worker-pool limits |
| `UPLOADED_FILE_RETENTION_HOURS` / `RESULT_RETENTION_HOURS` | Privacy retention windows |

`config/rules.yaml` holds everything else — thresholds, score weights,
timeouts, and file paths for the rule lists. Edit it and restart the
process to pick up changes (or expose an admin endpoint that calls
`get_rules.cache_clear()` for hot-reload).

---

## 5. SMTP verification — the outbound :25 caveat

`SMTP_ENABLED=true` is the v2 default. The probe (`app/services/smtp_engine.py`)
connects to the domain's MX host on port 25, issues `HELO`/`MAIL FROM`/`RCPT TO`,
and disconnects — it never sends a `DATA` payload, so no message is ever
actually delivered.

**The catch:** outbound TCP :25 is blocked by default on most consumer
ISPs, most laptops/CI runners, and the default security posture of AWS,
GCP, and Azure. If it's blocked where this runs, every probe will time
out or get refused — and that's fine, by design: the classifier treats
`SMTP_TIMEOUT`/`SMTP_UNCERTAIN`/`SMTP_UNAVAILABLE` as **inconclusive**,
never as a rejection, so you get honest `UNKNOWN` results instead of
false `INVALID`s. To get real `VALID`/`RISKY`/`INVALID` answers from
SMTP, run this on infrastructure where outbound :25 is actually open —
typically a dedicated VPS from a provider that allows it (many do, for
a fee or after a support request), or add a third-party SMTP-verification
API as an additional signal source alongside this engine.

Even with :25 open, expect **`SMTP_BLOCKED`** results — receiving
servers (especially Gmail, Yahoo, Microsoft) rate-limit or reputation-block
unfamiliar probing IPs. `SMTP_BLOCKED` is intentionally a `RISKY` tier,
not `INVALID` — see the [v2 changelog](#v2-changelog-deliverability-first-upgrade).
Warming up a dedicated IP's reputation over time reduces how often this
happens.

Set `SMTP_ENABLED=false` to skip SMTP probing entirely (faster, cheaper,
but every address that isn't disqualified by syntax/MX/disposable/role/
generic caps out at `UNKNOWN` instead of `VALID`).

---

## 6. Interpreting results

Every record carries an explainable `reason` string — never an
unexplained status. Key columns:

- **`verification_tier`** (authoritative): `VALID` / `INVALID` / `RISKY` / `UNKNOWN`.
- **`status`** (aka `final_status`): the granular reason code, e.g.
  `VALID`, `SMTP_REJECTED`, `CATCH_ALL`, `PROVIDER_RESTRICTED`, `ROLE_BASED`.
- **`risk_flags`**: comma-separated list of every risk signal that fired
  on this address (e.g. `ROLE_BASED_ADDRESS,SMTP_PROVIDER_BLOCKED`) — a
  `RISKY` record can have more than one.
- **`person_likelihood_score`** (0–100): how much the local-part
  resembles a human name pattern vs. a role/generic/test pattern. This
  is a **supplementary metadata score only** — as of v2 it cannot, by
  itself, prevent a deliverable address from reaching `VALID`, and it
  contributes only a small weighted share of `confidence_score`
  (`scoring.confidence.person_weight` in `rules.yaml`, default 0.10).
- **`deliverability_score`** (0–100): the primary driver of
  classification — syntax + MX + SMTP + catch-all combined
  (`scoring.deliverability.weights` in `rules.yaml`).
- **`confidence_score`** (0–100): a weighted blend of deliverability
  (70% by default), person-likelihood (10%), and inverted risk (20%).
- **`risk_level`**: `NONE`/`LOW`/`MEDIUM`/`HIGH`, a continuous risk
  measure driven by every risk flag that fired.
- **`is_duplicate`**: `YES` if this row's address appeared earlier in
  the source file — its classification was computed once and reused,
  but the row itself is still present in the export.

### Classification logic (`app/services/classifier.py`)

```
INVALID  ← bad syntax, OR no MX / domain invalid, OR SMTP definitively
           rejected this specific mailbox (no blocked-keyword match)
RISKY    ← catch-all domain, disposable domain, role-based address,
           generic/test/placeholder address, SMTP blocked (provider/
           network restriction), or SMTP temporary failure/greylisting
VALID    ← valid syntax + MX found + SMTP conclusively accepted +
           confidence ≥ threshold + none of the RISKY conditions fired
UNKNOWN  ← everything else — SMTP unavailable/uncertain/timeout with no
           disqualifying signal. The safe default over guessing.
```

`RISKY` is checked before `VALID`, so a catch-all domain or a
provider-blocked SMTP response can never slip through to `VALID` even
if deliverability/confidence scores look good. The system never forces
an ambiguous record into the valid bucket, and it never lets a low
person-likelihood score alone push a genuinely deliverable address out
of it either.

---

## 7. API

Interactive docs at `/docs`. Core endpoints:

```
POST   /api/jobs                         upload a file, starts a job (or returns candidate
                                          columns if auto-detection is ambiguous)
POST   /api/jobs/{job_id}/start          start a job after manually choosing email_column
GET    /api/jobs/{job_id}                job status
GET    /api/jobs/{job_id}/progress       polling endpoint for live progress
GET    /api/jobs/{job_id}/results        summary + download URLs (only once COMPLETED)
GET    /api/jobs/{job_id}/download/personal
GET    /api/jobs/{job_id}/download/invalid
GET    /api/jobs/{job_id}/download/uncertain
POST   /api/jobs/{job_id}/cancel
```

---

## 8. Testing

```bash
pytest
```

Covers normalization, syntax, disposable/role/generic detection,
person-likelihood scoring, and the classifier's decision logic
(including that catch-all domains and low person-scores are never
silently promoted to `PERSONAL_VALID`). Add integration tests against a
running Postgres (upload → queue → process → export) and load tests
(10k/50k/80k synthetic rows) before treating this as launch-ready — the
shipped test suite is a solid unit-test foundation, not a full
production QA pass.

---

## 9. Benchmarking (do this before claiming any accuracy number)

```bash
python scripts/run_benchmark.py path/to/labelled_dataset.csv v2-smtp --out bench_v2.json
```

`labelled_dataset.csv` needs `email,expected_status` columns
(`VALID` / `INVALID` / `RISKY` / `UNKNOWN`, or a specific status like
`ROLE_BASED`/`DISPOSABLE`/`CATCH_ALL` — auto-mapped to its parent tier).
Outputs precision/recall/F1/accuracy per tier plus overall
false-positive rate, false-negative rate, and uncertain
(`RISKY`+`UNKNOWN`) rate. **Do not market a specific accuracy percentage
without running this against a real, representative labelled set** —
the scoring weights in `rules.yaml` are a reasonable starting point,
not a substitute for calibration against your own data.

### Comparing old vs. new engine on the same dataset

```bash
git stash                                             # revert to the previous engine version
python scripts/run_benchmark.py data.csv v1-baseline --out bench_v1.json
git stash pop                                          # bring back this engine
python scripts/run_benchmark.py data.csv v2-smtp     --out bench_v2.json
python scripts/compare_benchmarks.py bench_v1.json bench_v2.json
```

Prints the delta in accuracy, per-tier F1, false-positive rate,
false-negative rate, and uncertain rate — use this to justify (or catch
a regression in) any classification-engine change before shipping it.

---

## 10. Scaling to Celery

The default thread-pool backend (`JOB_BACKEND=thread`) is fine for
single-instance deployments up to roughly 100k emails per job. To
distribute processing across multiple worker machines:

1. Set `JOB_BACKEND=celery` and `REDIS_URL` in `.env`.
2. In `app/api/routes.py`, swap `submit_job(...)` for
   `run_job_task.delay(...)` from `app.workers.celery_app`.
3. Run `celery -A app.workers.celery_app worker --loglevel=info --concurrency=4`
   (or `docker compose --profile celery up`).

`run_job()` itself is unchanged — only the scheduling call changes — so
classification behavior is identical either way.

---

## 11. Security & privacy

- File type, size, and filename are validated on upload (`app/api/routes.py::_safe_filename`
  strips path components and disallowed characters — no path traversal).
- No secrets are hard-coded; everything sensitive comes from `.env` (see `.env.example`).
- `scripts/cleanup_retention.py` deletes uploaded source files and result
  exports past the configured retention window (`UPLOADED_FILE_RETENTION_HOURS`,
  `RESULT_RETENTION_HOURS`) — schedule it with cron or Celery beat.
- Logs avoid printing full email addresses in bulk; keep it that way when
  adding new log statements — log counts/IDs, not raw PII, wherever possible.
- This scaffold does not yet include authentication/rate-limiting
  middleware — it's structured to add them (FastAPI dependency injection
  on the router), but you must add real auth before exposing this
  publicly with untrusted uploaders.

---

## 12. Production deployment checklist

- [ ] Switch `DATABASE_URL` to Postgres and run behind a real WSGI/ASGI process manager
- [ ] Add authentication (API keys or OAuth) in front of `/api/*`
- [ ] Add rate limiting (e.g. slowapi/starlette-limiter) per API key/IP
- [ ] Put `SMTP_ENABLED=true` only on a host with outbound :25 unblocked, and warm up its IP reputation
- [ ] Point disposable-domain updates at a maintained external feed (`app/rules/lists.py::add_disposable_domain`)
- [ ] Run `scripts/run_benchmark.py` against a labelled dataset and record the real precision/recall before advertising accuracy
- [ ] Schedule `scripts/cleanup_retention.py`
- [ ] Configure structured log shipping and alerting on job failure rate

---

## 13. Troubleshooting

| Symptom | Likely cause |
|---|---|
| Every record is `UNKNOWN` | `SMTP_ENABLED=false`, or outbound TCP :25 is blocked on this host/network — see [SMTP verification](#5-smtp-verification--the-outbound-25-caveat). This is the expected, honest result when mailbox-level verification genuinely can't run; it does not mean the engine is broken |
| Lots of `RISKY` with `PROVIDER_RESTRICTED` | Your verifying IP is being rate-limited/reputation-blocked by receiving servers (common on new/shared IPs, especially against Gmail/Yahoo/Microsoft) — expected behavior, not a bug. Warm up a dedicated sending IP for better results over time |
| Job stuck at `QUEUED` | Auto-detected email column was ambiguous — call `/api/jobs/{job_id}/start` with an explicit `email_column` |
| `MX_NOT_FOUND` for a domain you know is valid | DNS timeout — increase `network.dns_timeout_seconds` in `rules.yaml`, or check outbound DNS is allowed from your host |
| Excel download 404s | Retention cleanup already removed it, or the job hasn't reached `COMPLETED` yet |
| Row counts in the export don't match the input file | They should match exactly (duplicates are included, not dropped) — if they don't, check `error_count` on the job for rows that hit an internal processing exception |

---

## Important limitations

- **Deliverability ≠ identity.** `PERSON_LIKE` and `PERSON_LIKELIHOOD_SCORE`
  estimate pattern resemblance to a human name — they never establish
  that a specific named individual owns the mailbox.
- **`SMTP_ACCEPTED` ≠ mailbox definitely exists.** Catch-all domains,
  greylisting, and provider-side filtering can all produce a `250`
  response for an address that doesn't actually route to anyone.
- **No accuracy claim without benchmark evidence.** Run
  `scripts/run_benchmark.py` against your own labelled data before
  quoting a number to anyone.
