# CLAUDE.md — Code Organization Rules (Python backend) — project template

Prescriptive rules for how the code in this repo is organized. New code and refactors must follow these rules. This file is a **template** copied into every new project; the rules are fixed, only the per-project values below may change. The sibling frontend template is `CLAUDE-frontend.md` (same architecture, React toolchain).

## Per-project values (fill at init, nothing else is negotiable)

- Python version: pinned in `.python-version` (uv) and `requires-python` in `pyproject.toml`; default is the current LTS-ish minor (e.g. 3.13).
- Locale set: default message locale is **en**; additional locales (e.g. `pl`) are added per project as gettext catalogues; `en` is the fallback.
- Data contracts: this service's OpenAPI schema is exported per release and consumed by frontend templates (`openapi-typescript` there); external upstream APIs get their client generated from their schema when one exists.
- Infrastructure defaults: database (Postgres unless decided otherwise), cache/queue (Redis), object storage (S3-compatible) — each behind a port, swap-per-project via config.
- Nothing else in this document is a per-project knob. Changing a rule here means changing the template for all projects.

## Toolchain & quality gates

- Python (pinned via uv), `uv` for dependency management (`uv.lock` committed; CI uses `uv sync --frozen`), `ruff` for lint **and** format (single tool, replaces flake8/black/isort), `mypy` in strict mode (+ `--strict`, no implicit `Any`, no untyped defs).
- Stack (fixed, do not mix alternatives): FastAPI (HTTP), pydantic v2 (contracts/settings), SQLAlchemy 2.0 async + Alembic (persistence, when a DB is used), httpx (outbound HTTP), structlog (logging), pytest + pytest-asyncio (tests), Testcontainers (integration deps), Docker (delivery).
- Auth: OAuth2/OIDC via an auth library behind the `AuthProvider` port (e.g. authlib/jose); JWTs verified, never trusted unsigned.
- Scripts (uv): `uv run ruff check` / `uv run ruff format --check` / `uv run mypy .` / `uv run pytest` — combined as `make check` (or `uv run task check`) = the single quality gate; `make test-integration` = Testcontainers tier; `uv run uvicorn` for dev.
- A task is done only when the quality gate is green. Write tests first, then implementation.
- No `Any` in signatures, no `# type: ignore` (use `# type: ignore[...]` with an error code and a reason, sparingly), no `ruff: noqa` / `# noqa` without a justification comment.
- Do not add a dependency without justifying it in the PR (bundle/image size, maintenance, license, alternatives considered).
- Lockfile is committed; CI uses `uv sync --frozen --no-dev` for the runtime image.

## Architecture: ports and adapters (hexagonal) + feature slices

- Domain and application logic (`features/`, `domain/`) communicates with external systems — database, cache/queue, outbound HTTP, auth provider, object storage, analytics, error tracking, feature flags, clock — **only** through interfaces defined in `ports/`.
- `ports/` contains `typing.Protocol` (or ABC) definitions and domain error types; zero infrastructure imports: it may import only `domain/`, `schemas/`, stdlib types, and pydantic.
- Implementations live in `adapters/`, one subpackage per concern (`db/`, `http/`, `auth/`, `storage/`, `analytics/`, `errors/`, `flags/`, `clock/`). SQLAlchemy sessions, httpx clients, Redis, boto3/S3, vendor SDKs are imported **only** there.
- Goal: swapping an implementation (different DB, cache vendor, auth provider, storage) = new adapter + a config value, with **zero changes in features or routers**. If a swap forces changes there, the port boundary is wrong — fix the port.
- `features/` are vertical slices (`features/<name>/` with its own router, service/use-case layer, DTO mapping, tests). A feature may import `shared/`, `ports/`, `domain/`, `schemas/` — **never another feature's internals**. Cross-feature needs go through the feature's public surface (`features/<name>/__init__.py` exports) or are lifted to `shared/`/`domain/`.
- Routers are thin: parse/validate request (pydantic), call one service function, map domain result to response model. No business logic, no SQL, no outbound calls in routers.
- The FastAPI `Depends` graph is the injection mechanism: adapters are instantiated once in the composition root and bound to `Depends` providers; features never construct adapters themselves.

## Dependency injection & composition root

- The **only** place where concrete implementations are chosen is `bootstrap.py` (composition root): `config → concrete adapters → Depends providers → FastAPI app factory`. `main.py`/`app factory` calls bootstrap; lifespan handlers start/stop adapter resources (DB engine, httpx client).
- Which adapter is used is selected by configuration (e.g. `storage.backend`, `auth.backend`, `cache.backend`), not by code branches scattered in features.
- Tests override the same providers with fakes (`app.dependency_overrides` or a test factory `create_test_app(overrides=...)`), never monkeypatch module globals for ports.
- Delivery layer (`app/`: routing, middleware, exception handlers, lifespan) is thin: routers mount feature routers; no business logic in `app/`.

## Data, transactions, and requests

- **Persistence** lives behind repository ports (or the service layer uses unit-of-work semantics); SQLAlchemy sessions never escape `adapters/db/` into features. ORM models are adapter-internal; features see domain objects or pydantic DTOs.
- Every mutation endpoint is idempotent where the domain allows it (idempotency keys for payments/imports); transactions are scoped per request (or per unit of work), never left open across awaits owned by the caller.
- Migrations are Alembic, generated against a real Postgres (Testcontainers tier), reviewed in PRs; no manual DDL in application code, no `create_all` in production paths.
- API paths, cache keys, queue names, and header names are defined in one place per domain (e.g. `features/orders/keys.py` or `domain/keys.py`), never as string literals scattered across routers and adapters.
- Every async endpoint has documented error responses (pydantic models in `responses=`); every list endpoint has pagination (limit/cursor), stable sort, and documented empty state.

## Schemas, errors, contracts

- Pydantic v2 models in `schemas/` are the single source of truth for data contracts (request/response bodies, settings, event payloads); domain types are derived or mapped explicitly — no raw dicts crossing layer boundaries. **Every** payload from outside the process (HTTP request, queue message, webhook, file upload) is validated at the boundary — services only ever see validated, typed data.
- Domain errors (`NotFoundError`, `UnauthorizedError`, `ValidationError`, `TransientError`, `ConflictError`) are raised by services; exception handlers in `app/` map them to HTTP status + error envelope. Adapters translate vendor/library exceptions (SQLAlchemy, httpx, SDK errors) into domain errors at the boundary. Retry logic keys off `TransientError` (exponential backoff + jitter in the adapter, not in features).
- The OpenAPI document generated by FastAPI is the published contract; breaking changes require a versioned route (`/v2/...`) or an explicit decision in the PR.

## Configuration

Two complementary layers — pick the right one for each value:

1. **Environment** — DSNs, backend selection, public keys. Validated at startup by a pydantic-`BaseSettings` class in `config.py` (the **only** place reading `os.environ`; `.env` loaded there); documented in `.env.example`. **Secrets never go in the repo or in client-visible config** — they live in the deploy secret store; the service reads them from the environment at runtime.
2. **Profiled app configuration** — non-secret, per-environment values (feature toggles, limits, timeouts, UI defaults sent to clients) as JSON profiles in `config/`: `default.json` (holds **every** key) + `<profile>.json` (only differing keys, deep-merged).

Mechanism (`config_loader.py`):

- Profile resolution: `APP_PROFILE` env > `default`.
- Precedence (low → high): `default` < `<profile>` < env overrides < mounted runtime config (e.g. `/app-config/config.json` for Kubernetes ConfigMap updates without rebuilding the image).
- Access: `config.get("section.key")` with a typed key map; the merged config is validated by a pydantic schema at startup.
- The loader is pure logic: no adapters, no FastAPI, no I/O beyond reading files. It sits next to `config.py`.
- Failures degrade, never crash silently: missing profile → warning + base config only; invalid config → fail fast at startup with a clear error (misconfiguration must be visible, not hidden).
- No hardcoded config values (URLs, timeouts, limits, feature flags) in features. Each profile is a named, committed artifact; keep secrets out of all of them.
- Unit tests of the loader must cover: profile resolution order, deep merge, env overrides, typed access, and fallbacks.

## Privacy, security & observability

- Never log sensitive content (user documents, PII, tokens). `print` is banned in production code (ruff rule); use structured logging (`structlog`) via the `Logger` port.
- PII (national ID, tax numbers, IBAN, e-mail, phone, names where applicable) is masked **before** anything reaches logs, analytics, or error trackers. Masking is a pure-logic module (`observability/masking.py`) applied as a structlog processor; vendor SDKs are adapters.
- Auth: tokens are verified, not decoded-and-trusted; long-lived credentials live in the secret store, never in the DB in plaintext; password/secret hashing uses a vetted library (argon2/bcrypt), never home-rolled.
- Input validation is schema-first (pydantic); user-provided URLs are validated (allow-list of schemes/hosts) before the service fetches them (SSRF guard on every outbound fetch adapter).
- Ship security headers via middleware (or the edge/CDN, documented in the repo); CORS is an explicit allow-list, never `*` with credentials. Rate limiting on public endpoints (adapter-backed: Redis or gateway).
- Dependencies are audited in CI (`uv pip audit` / GitHub dependency review, Dependabot/Renovate). SQL is parameterized by the ORM/driver — no string-built queries.
- Errors are reported with release version + environment + sanitized context; request IDs propagate through logs and error reports (correlation middleware).
- Build output is versioned (git SHA + app version embedded, e.g. `/healthz` reports them) so every bug report maps to an exact build.

## API design, i18n, performance

- REST semantics are honored: correct status codes (201/204/404/409/422...), consistent error envelope, cursor pagination for lists, `Idempotency-Key` where mutations repeat.
- All user-facing strings emitted by the service (emails, webhook bodies, error messages shown to users) go through i18n (gettext catalogue or a messages module) — no hardcoded copy in feature logic; default locale is `en` (also the fallback). Dates, numbers, currencies use `babel`/`Intl`-equivalents via formatting helpers. Time is always stored UTC; "now" comes from the `Clock` port, never `datetime.now()` inside feature logic.
- Performance budgets are treated as bugs when regressed: p95 latency per endpoint tracked via the metrics port; N+1 queries are caught by the Testcontainers tier (query counting) or review; heavy work (imports, exports, embeddings) goes to a queue, not the request path.
- Lists > N rows are paginated at the DB level (never fetch-all-then-slice); DB indexes are added with the migration that needs them.
- No premature optimization; add caching/memoization only with a measured reason (metrics/profiler).

## Testing

- Every port has an in-memory/fake implementation **and** a shared contract-test suite parameterized over all implementations (fake + real), e.g. one suite run against both the fake cache and the real Redis from Testcontainers.
- Layout:
  - `tests/unit/` — pure logic (validators, mappers, domain rules, config loader); no I/O, no containers.
  - `tests/contracts/` — port contract suites.
  - `tests/integration/` — feature flows with the real composition (bootstrap) + mocked outbound HTTP (`respx`/pytest-httpx) by default; Testcontainers tier where real dependencies are required (see below).
  - `tests/e2e/` — critical user journeys against the built app in Docker (HTTP-level: login, core flow, error states); runs in CI on every PR.
  - `tests/fixtures/` — small sample payloads + expected outputs; fixtures are validated against the same pydantic schemas.
- No testing of library internals; no `sleep`-based waiting (use event/wait strategies, fake clock via the `Clock` port).
- Outbound HTTP in tests is always mocked at the boundary; an unmocked outbound call fails the test (httpx transport guard).
- Coverage thresholds are enforced for `domain/`, `schemas/`, `observability/`, and config loading: 90% lines/statements (coverage.py, set in one place); feature logic is judged by behavior, not by percentage.
- Real third-party calls only in tests marked `live`, never in CI. Ephemeral containers from the Docker tier are the exception — they are self-hosted and disposable, not third-party dependencies.

### Integration tests with Testcontainers

- `tests/integration/` has two tiers:
  - **Mocked-only** (default, fast, no Docker): feature flows with the real composition and mocked network (respx) — this is the everyday tier.
  - **Docker tier** (Testcontainers): tests that need real dependencies (actual Postgres, Redis, S3-compatible storage) run in containers started for the test session; in CI they run as a separate job gated on the `docker` profile.
- Rule of thumb: use Testcontainers only when a fake cannot faithfully reproduce the behavior under test (real query planner/migrations, transaction semantics, vendor-specific behavior). If a fake suffices, the Docker tier must not grow.
- Containers are started once per test session (session-scoped fixtures, not per test), with healthcheck/wait strategies; every test gets a clean state (truncate/rollback in fixtures, or a fresh container per suite) — no state leaks between tests.
- Image versions are pinned in one place per dependency (e.g. `tests/containers.py` exports the image tags) — never as ad-hoc strings scattered across tests; Renovate/Dependabot bumps them.
- Teardown is automatic via Testcontainers (ryuk); no containers may survive a test run — CI fails if leftover containers are detected.
- The same container images back local development (`docker compose` file generated from/validated against the same tags), so "works in test" and "works locally" mean the same thing.

## Repository layout (target)

```
src/<package>/
├── main.py              # entry: uvicorn app factory; calls bootstrap
├── bootstrap.py         # composition root: config → adapters → Depends providers
├── config.py            # validated env (pydantic-settings), only place reading os.environ
├── config_loader.py     # profiled config (see Configuration section)
├── schemas/             # pydantic data contracts (request/response/settings)
├── domain/              # pure business logic, domain errors, key builders
├── ports/               # Protocol interfaces, zero infrastructure imports
├── adapters/            # implementations: db/, http/, auth/, storage/, analytics/, errors/, flags/, clock/ (only place for infra imports)
├── features/<name>/     # vertical slices: router.py, service.py, keys.py, tests/
├── shared/              # cross-cutting utils (no feature or adapter imports)
├── observability/       # masking, logging processors (pure logic)
├── app/                 # thin delivery layer: app factory, middleware, exception handlers
└── tests/               # unit/, contracts/, integration/, e2e/, fixtures/, containers.py
migrations/              # Alembic
config/                  # profiled config: default.json + <profile>.json (non-secret)
Dockerfile
docker-compose.yml       # local dev infra, validated against tests/containers.py tags
```

## CI/CD & release

- Conventional commits (`feat:`, `fix:`, `chore:`, `refactor:`, `test:`, `docs:`); branches are named `<type>/<short-slug>` (e.g. `feat/orders-list`, `fix/auth-redirect`). PRs are small and single-purpose; every PR states what changed, why, and how it was verified.
- Feature flags (through the `FeatureFlags` port) guard risky or incomplete features; flags have an owner and a removal date.
- Production has error tracking, release tagging, and a rollback path documented in `README`/runbook.

### Pipeline: GitHub Actions

Workflows live in `.github/workflows/`; one workflow per concern, all required checks are status checks on PRs (merge blocked unless all are green).

- **`ci.yml`** (trigger: every PR + push to `main`): setup uv (cache keyed on `uv.lock`) → `uv sync --frozen` → ruff format check → ruff check → mypy → unit/contract tests (coverage thresholds enforced) → build smoke (import the app factory). Fast feedback: lint/typecheck/tests run before the image build.
- **`security.yml`** (trigger: every PR + weekly schedule):
  - **gitleaks** on every PR: scans the diff and, on `main`, the full git history; any finding fails the job (pinned ruleset `.gitleaks.toml`, baseline allowlist only for reviewed false positives — never disabled globally).
  - **Dependency audit**: `uv pip audit` (or GitHub dependency review) at high severity+; Dependabot/Renovate open update PRs.
  - **Semgrep** (with Python rulesets, or CodeQL) for static analysis of `src/` — findings triaged in PR review, not silently ignored.
- **`integration.yml`** (trigger: every PR, gated on the `docker` profile): Postgres/Redis/S3-compatible services from Testcontainers on the runner; pinned images, clean-state guarantee, leftover-container check. Runs only when a PR touches code under test that requires real dependencies.
- **`e2e.yml`** (trigger: every PR): build the Docker image → run it with a test profile → HTTP-level journeys against the live service.
- **`release.yml`** (trigger: version tag `v*`): full `ci.yml` gate → build Docker image (below) → push to GHCR → export the OpenAPI schema as a release artifact (consumed by frontend templates) → GitHub Release with notes.

### Container image

- Multi-stage `Dockerfile`: uv builder stage (frozen install, byte-compile) → slim runtime stage (`python:*-slim`, non-root user) running uvicorn/gunicorn; no dev dependencies, no test code in the image.
- Image is tagged with **git SHA + app version** (matching the version embedded in the build), pushed to **GHCR**, scanned with **Trivy** (fail on high/critical OS + app vulnerabilities), then promoted staging → production **as the same artifact** — never rebuilt per environment.
- Runtime config is injected at deploy time (env + mounted config file); secrets live in the deploy secret store, never in the image or in `config/`.
- CI secrets (GHCR token, tracker token) are stored as GitHub Actions secrets; no credentials in workflow files or logs.
- Health: `/healthz` (liveness) and `/readyz` (readiness: DB/cache reachable) endpoints, wired in the composition root.

## Working style

- Work in phases: one phase = one session = one commit/PR. Do not exceed a phase's scope.
- Tests first, then implementation; definition of done is the quality gate passing (plus the e2e workflow when a user journey is touched).
- When a rule here conflicts with the task, stop and ask rather than silently breaking the rule.