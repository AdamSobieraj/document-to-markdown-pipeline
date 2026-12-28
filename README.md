# Document to Markdown Pipeline (`docmd`)

An ETL pipeline (CLI) that converts **PDF / DOCX / ODT / XLSX / PPTX / TXT** documents
into **Markdown + `_metadata.json`**, reading from **S3/MinIO** or a **local
directory** and writing output back to the same place. **DOCX/ODT** (Word) files
are first converted to **PDF** by **Gotenberg** (the `adapters/http` adapter) and
then processed through the standard PDF path.

Architecture: **hexagonal (ports & adapters)** per `CLAUDE.md` —
`bootstrap.py` is the only place where concrete adapters are chosen,
`features/` knows nothing about implementations.

---

## Layout (intended, per CLAUDE.md)

```
src/docmd/
├── main.py              # CLI (argparse) — console entrypoint `docmd`
├── bootstrap.py         # composition root: config → adapters → Converter (single place for implementation choice)
├── config.py            # the only module reading os.environ (pydantic-settings)
├── config_loader.py     # profiled config: default.yaml + <profile>.yaml + env overrides
├── ports/               # interfaces (ABC): DataSaver/Loader, Vision, OfficeToPdfConverter,
│                        #   SourceArtifactStore, ErrorReporter
├── adapters/
│   ├── local/           # local files (loader + saver + source_store)
│   ├── s3/              # boto3 (client, loader, saver + source_store)
│   ├── vision/          # OpenAI-compatible LLM client (PDF extraction)
│   ├── http/            # Gotenberg (office→PDF), retry/backoff
│   └── errors/          # ErrorReporter on structlog (default alerting backend)
├── domain/
│   ├── parsers/         # pdf/docx/xlsx/pptx/text + extension-based selector
│   ├── metadata.py      # BaseMetadata / FileMetadata / ChunkMetadata
│   ├── office_conversion.py   # docx/odt→PDF rules, `pdfconvert_` prefix
│   ├── preflight_checks.py
│   └── errors.py        # PipelineError + Transient/Permanent/NotFound/Unauthorized/...
├── features/convert/    # pipeline: load → (office→PDF) → preflight → parse → save; run_report
├── schemas/             # pydantic v2 contracts (run_report, processing_result, …)
├── shared/              # pure logic: exit_codes, graceful_stop (SIGTERM), retry
└── observability/       # structlog configuration (no print allowed in production code)

k8s/                     # Kubernetes manifests: docmd CronJob/Job + Gotenberg + (optional) Silo/S3
scripts/                 # helpers: check_s3.py, upload_to_s3.py
config/                  # default.yaml + profiles (*.yaml): retry, pipeline, conversion
tests/                   # unit/ + contracts/ + integration/ + fakes/
docker-compose.yml       # Silo (S3) + Gotenberg for local dev
```

---

## Quick start

Requirements: **Python ≥ 3.14**, **uv**.

```bash
uv sync --frozen                 # dependencies + project (editable) from uv.lock
cp .env.example .env             # fill in S3_* / LLM_*
uv run docmd --help              # pipeline CLI
```

### Running

```bash
# from a config/ profile ('default' by default)
uv run docmd

# local directory → local directory
uv run docmd --source-type local --dest-type local \
    --dir ./inputs/business --out-dir ./out

# S3 → S3 (buckets/prefixes from config or CLI)
uv run docmd --profile business_knowledge_base

# override the size limit + debug
uv run docmd --max-file-size-mb 200 --debug
```

Exit codes: `0` = OK (default "soft" mode: at least one success is enough), `1` = failure
(no successes at all, or with the `--strict` flag — any per-file error), `2` = configuration
error, `3` = interrupted (SIGTERM/SIGINT; safe to re-run).
Every file ends with a structured outcome (`success` / `error` / `empty` /
`skipped`) — the pipeline never emits `None` and never halts on a single file.
At the end of a run `docmd` emits a normalized `run_report` log line (statuses,
breakdown of errors by stage, duration) — ready to be collected by a log aggregator/alerting.

### Operational scripts

```bash
# does the bucket exist + what's inside
uv run python scripts/check_s3.py --bucket my-bucket --prefix general/

# upload a directory to S3 (directory structure as keys)
uv run python scripts/upload_to_s3.py --bucket my-bucket --dir ./inputs --create-bucket
```

### MinIO locally

```bash
docker compose up -d        # Silo (S3): API :9000, console :9001 (minioadmin/minioadmin)
                            # Gotenberg: :3000 (office→PDF)
# .env: S3_ENDPOINT=http://localhost:9000, S3_AKID=minioadmin, S3_SK=minioadmin,
#       GOTENBERG_BASE_URL=http://localhost:3000
```

---

## Configuration

Two layers (per CLAUDE.md):

1. **Environment** — secrets and DSNs. `config.py` (pydantic-settings) is the **only**
   module reading `os.environ`; `.env` locally only, in production secrets live in
   the secret store. See `.env.example`.
2. **Application profiles** — `config/default.yaml` (all keys) +
   `config/<profile>.yaml` (differences only, deep-merged). Selection: `--profile` > `APP_PROFILE` > `default`.
   Precedence (ascending): `default` < profile < `APP__SECTION__KEY` from env < CLI.

Profiles present in the repo: `business_knowledge_base.yaml` (on top of `default.yaml`).

Sections in `default.yaml` (non-secret keys):
- `chunking` — `allowed_extensions`, `max_file_size_mb` (pre-flight);
- `conversion` — `office_to_pdf`, `office_extensions` (docx/odt → PDF via Gotenberg);
- `pipeline` — `skip_existing` (idempotent re-runs), `cleanup_converted_pdf`,
  `concurrency` (parallel files; default `1` = sequential);
- `retry` — `max_attempts`, `base_delay_seconds`, `max_delay_seconds`, `jitter`
  (HTTP retries: Gotenberg + LLM).

---

## Production (Kubernetes)

Manifests in `k8s/` (details + apply order in `k8s/README.md`):

| File | Role |
|---|---|
| `00-namespace.yaml` | the `docmd` namespace |
| `10-identity.yaml` | ServiceAccount |
| `20-imagepullsecret.yaml` | access to the private image registry |
| `30-docmd-configmap.yaml` | non-secret configuration (profile, `retry`/`pipeline`/`conversion`) |
| `40-docmd-secret.yaml` | **secret values** (S3 keys, LLM key) — fill in at deploy time |
| `50-gotenberg.yaml` | Gotenberg (office→PDF) — Deployment + Service |
| `60-docmd-cronjob.yaml` | `docmd` as a **CronJob** (periodic runs) |
| `61-docmd-job.yaml` | `docmd` as a one-off **Job** (alternative) |
| `70-silo.yaml` | (optional) in-cluster S3 (Silo) |
| `80-networkpolicy.yaml` | network isolation |
| `90-gotenberg-hpa.yaml` | autoscaling for Gotenberg |

`docmd` is a **batch** workload (CronJob/Job), not a service: start → convert → exit
code → done. The schedule lives on the cluster side; there is no scheduler inside
the pipeline.

### Resilience

- outbound HTTP (Gotenberg + LLM) has retries with **exponential backoff + jitter**
  (config `retry:`); `max_attempts: 1` = no-retry behavior (single attempt);
- `TransientError` (timeout, 5xx, 429, connection errors) → retried;
  `PermanentError` (4xx) → fail fast, no wasted attempts.

### Idempotency and safe interruption

- `pipeline.skip_existing: true` — a re-run skips files that already have a complete
  output (markdown + metadata) → status `skipped`, exit 0;
- SIGTERM/SIGINT (e.g. a graceful pod stop in K8s) → the pipeline stops submitting
  new work, lets any in-flight file(s) finish, and exits with code `3`; re-running
  the job is safe.

### Throughput (concurrency)

- `pipeline.concurrency: N` — process up to `N` files at the same time on a bounded
  thread pool (default `1` = strictly sequential). The run is I/O-bound (LLM vision
  + Gotenberg), so `N > 1` speeds up batch runs while keeping per-file isolation,
  stable result ordering, and safe interruption. Size `N` to sit at or below the LLM
  provider's rate limit to avoid 429 storms (those are retried, but throttling is
  cheaper than retrying).

### Telemetry and alerting

- structured logging (structlog; JSON in production);
- at the end of every run a **`run_report`** line — totals (success/error/empty/skipped),
  breakdown of errors by stage, duration; a single source for dashboards and alerts;
- the **`ErrorReporter`** port + the `StructlogErrorReporter` adapter: every failed
  file is reported with context (`file_key`, `error`); delivery is best-effort —
  a broken reporting backend never interrupts a run (covered by contract tests).

### Distributed tracing (optional)

OpenTelemetry tracing is **opt-in** so the base image stays lean — it is off by
default and adds no runtime dependency unless you install the `observability`
extra. When enabled, each run emits a `docmd.run` span with one nested
`docmd.file` span per input file (correct parenting across the `concurrency`
thread pool), carrying only operational attributes — `file_key`, counts, and
status — **never** document content or PII.

- **Install the extra** (not required unless you enable tracing):
  `uv sync --extra observability` (or `pip install 'docmd[observability]'`).
- **Enable it** via the profiled config (`observability.tracing:`):

  ```yaml
  observability:
    tracing:
      enabled: true            # master switch (default false = no-op spans)
      service_name: docmd      # OTel "service.name" resource attribute
      endpoint: http://otel-collector:4318   # OTLP/HTTP endpoint (required to trace)
      sample_ratio: 1.0        # 0.0–1.0 fraction of runs traced
  ```

- The pipeline is wired through a small **`Tracer`/`Span` port**
  (`docmd.ports.tracing`), with a no-op default and the OTel adapter
  (`docmd.adapters.observability.otel_tracer`) selected in the composition root
  — swapping exporters/backends never touches feature code. If tracing is
  enabled but the extra is not installed, the run fails fast with an actionable
  message at startup rather than silently dropping spans.

---

## Language / libraries

- Python 3.14, uv (`uv.lock` committed; CI: `uv sync --frozen`)
- ruff (lint + format), mypy `--strict`, pytest + coverage (gate ≥ 60% for `docmd`)
- structlog (structured logging), pydantic v2, boto3, httpx
- **`langchain_core.documents.Document`** as the common document contract (a deviation
  from the template, documented below)

---

## Tests

```bash
make check          # format-check + lint + mypy + pytest (gate ≥ 60%)
make test           # tests only
make test-integration   # docker tier (Testcontainers) — requires docker
```

- `tests/unit/` — config loader, metadata, parsers, preflight, schemas (fake Vision)
- `tests/contracts/` — a shared contract suite for `DataSaverPort`/`DataLoaderPort`
  and `ErrorReporter`, run parametrized over all implementations
  (local, fake, structlog) — including the "reporter must never raise" guarantee
- `tests/integration/` — the full local→local pipeline (text/office/PDF with fake vision)

The network is mocked at the boundary (`respx` / fake `VisionClient`); tests never call
third parties.

---

## CI / CD

`.github/workflows/ci.yml` (PR + `main`):
- `test` — `uv lock --check`, `uv sync --frozen --extra dev`, ruff format/check,
  mypy, import smoke (`import docmd.main`), pytest
- `security` — gitleaks (full history), `pip-audit` (locked dependencies),
  Trivy fs (repo + uv.lock)
- `docker` — image build + Trivy image scan (HIGH/CRITICAL = fail)
- `sonarqube` — conditional, when the repo has `SONAR_HOST_URL` + `SONAR_TOKEN`

`.github/workflows/release.yml` (tag `v*`): build → push to GHCR (`vX.Y.Z` + `latest`,
label `org.opencontainers.image.revision=<sha>`) → SBOM (syft, CycloneDX) →
`cosign` signing (keyless, OIDC). Verification:

```bash
cosign verify --certificate-oidc-issuer https://token.actions.githubusercontent.com \
  ghcr.io/<owner>/document-to-markdown-pipeline:vX.Y.Z
```

Image: `ghcr.io/astral-sh/uv:python3.14-bookworm-slim`, user `app` (UID 1000),
byte-compiled, **no dev dependencies and no tests in the image** (`.dockerignore`).

---

## Deviations from the `CLAUDE.md` template (documented)

The CLAUDE.md template describes a FastAPI/Postgres/Redis service. This project is a
**CLI ETL** — the following rules are intentionally not applied:

- **No FastAPI/HTTP** — instead of `Depends`-based DI, `bootstrap.py` assembles the
  dependency graph manually (constructor injection), and `main.py` is a CLI (argparse)
  instead of `uvicorn`.
- **No Postgres/Redis/Alembic** — the pipeline does not need a persistent DB; metadata
  lives in JSON next to the Markdown.
- **Profiled configuration in YAML, not JSON** (`config/*.yaml`) — the existing files
  are YAML; switching to JSON would add zero functionality at the cost of a migration.
- **`langchain_core.documents.Document`** remains the common document contract —
  migrating to a home-grown pydantic type would be a large change with no benefit for
  integration with the downstream stages (Qdrant/LangGraph) in RAG-projects.
- **Legacy dependencies** (a2a-sdk, google-adk, qdrant, litellm, …) stay in
  `pyproject.toml` — they are not used directly by `docmd`, but they are used by
  neighboring RAG projects/stages; removing them would break builds there.
- **A single `ci.yml` workflow** (test + security + docker + sonarqube) instead of
  four files — all jobs are required and short; splitting would be cosmetic.
- **The Testcontainers tier** (`make test-integration`) exists as a target, but the
  current tests do not require a real MinIO/Postgres/Redis — the fakes cover the
  port contracts.
- **No i18n** — logs and messages are a mix of en/pl (internal CLI); there is no
  end user in a UI.
- **`scripts/`** (check_s3, upload_to_s3) are helpers, not part of `docmd` — ruff
  ignores T20 in `scripts/*`.

What is applied: hexagonal ports/adapters, `bootstrap.py` as the only composition
root, pydantic v2 at the boundary (schemas/), no `Any`/`print` in `docmd`, structlog,
fail-soft per file, `Co-Authored-By: Claude Code` in commits, uv + lockfile,
`uv sync --frozen` in CI, gitleaks/pip-audit/trivy, GHCR + SBOM + cosign, non-root
image, `make check` as the single quality gate.

---

## Security

- Secrets (S3 keys, LLM API key) **only** via `os.environ` (`.env` locally, the secret
  store in production) — never in the repo, in `config/`, or in logs.
- `structlog` — logs contain no document content and no tokens (only file name,
  bucket, size).
- `gitleaks` in CI over the full git history; `pip-audit` + `uv pip audit` over locked
  dependencies; `trivy` over the repo and the image.
- The image runs as `app` (UID 1000), not root.
