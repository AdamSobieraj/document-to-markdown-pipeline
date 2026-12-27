# Document to Markdown Pipeline (`docmd`)

ETL pipeline (CLI) konwertujący dokumenty **PDF / DOCX / XLSX / PPTX / TXT** na
**Markdown + `_metadata.json`**, z wejściem z **S3/MinIO** lub **lokalnego
katalogu** i wyjściem w to samo miejsce.

Architektura: **hexagonalna (ports & adapters)** wg `CLAUDE.md` —
`bootstrap.py` jest jedynym miejscem wybieranym konkretnych adapterów,
`features/` nie zna implementacji.

---

## Layout (celowy, wg CLAUDE.md)

```
src/docmd/
├── main.py              # CLI (argparse) — entrypoint konsolowy `docmd`
├── bootstrap.py         # composition root: config → adaptery → Converter
├── config.py            # jedyny moduł czytający os.environ (pydantic-settings)
├── config_loader.py     # profiled config: default.yaml + <profil>.yaml + nadpisanie env
├── ports/               # Protocol'e: DataSaverPort, DataLoaderPort, VisionPort
├── adapters/
│   ├── local/           # pliki lokalne (loader + saver)
│   ├── s3/              # boto3 (client, loader, saver)
│   └── vision/          # klient LLM OpenAI-compatible (ekstrakcja PDF)
├── domain/
│   ├── parsers/         # pdf/docx/xlsx/pptx/text + selector po rozszerzeniu
│   ├── metadata.py      # BaseMetadata / FileMetadata / ChunkMetadata
│   ├── preflight_checks.py
│   └── errors.py        # NotFoundError / UnauthorizedError / TransientError / ...
├── features/convert/    # pipeline: load → preflight → parse → metadata → save
├── schemas/             # kontrakty pydantic v2
└── observability/       # konfiguracja structlog (zakaz print w kodzie produkcyjnym)

scripts/                 # pomocnicze: check_s3.py, upload_to_s3.py
config/                  # default.yaml + profile (*.yaml)
tests/                   # unit/ + contracts/ + integration/ + fakes/
docker-compose.yml       # MinIO dla lokalnego dev
```

---

## Szybki start

Wymagania: **Python ≥ 3.14**, **uv**.

```bash
uv sync --frozen                 # zależności + projekt (editable) z uv.lock
cp .env.example .env             # uzupełnić S3_* / LLM_*
uv run docmd --help              # CLI pipeline
```

### Uruchomienie

```bash
# z profilu config/ (domyślnie 'default')
uv run docmd

# lokalny katalog → lokalny katalog
uv run docmd --source-type local --dest-type local \
    --dir ./inputs/business --out-dir ./out

# S3 → S3 (buckety/prefixy z configu lub CLI)
uv run docmd --profile business_knowledge_base

# nadpisanie limitu + debug
uv run docmd --max-file-size-mb 200 --debug
```

Kody wyjścia: `0` sukces (zero błędów per-plik), `1` błędy pipeline, `2` błąd konfiguracji.
Każdy plik kończy się strukturalnym wynikiem (`success` / `error` / `empty`) —
pipeline nie wyrzuca `None` i nie zatrzymuje się na pojedynczym pliku.

### Skrypty operacyjne

```bash
# czy bucket istnieje + co ma w środku
uv run python scripts/check_s3.py --bucket my-bucket --prefix general/

# wgraj katalog do S3 (strukturę katalogów jako klucze)
uv run python scripts/upload_to_s3.py --bucket my-bucket --dir ./inputs --create-bucket
```

### MinIO lokalnie

```bash
docker compose up -d        # API :9000, konsola :9001 (minioadmin/minioadmin)
# .env: S3_ENDPOINT=http://localhost:9000, S3_AKID=minioadmin, S3_SK=minioadmin
```

---

## Konfiguracja

Dwie warstwy (wg CLAUDE.md):

1. **Środowisko** — sekrety i DSN-y. `config.py` (pydantic-settings) jest **jedynym**
   modułem czytającym `os.environ`; `.env` tylko lokalnie, w produkcji sekrety
   w secret store. Patrz `.env.example`.
2. **Profile aplikacji** — `config/default.yaml` (wszystkie klucze) +
   `config/<profil>.yaml` (tylko różnice, deep-merge). Wybór: `--profile` > `APP_PROFILE` > `default`.
   Priorytet (rosnąco): `default` < profil < `APP__SEKCJA__KLUCZ` z env < CLI.

Profile obecne w repo: `business_knowledge_base.yaml` (na `default.yaml`).

---

## Język programowania / biblioteki

- Python 3.14, uv (`uv.lock` commitowany; CI: `uv sync --frozen`)
- ruff (lint + format), mypy `--strict`, pytest + coverage (gate ≥ 60% dla `docmd`)
- structlog (logi strukturalne), pydantic v2, boto3, httpx
- **`langchain_core.documents.Document`** jako wspólny kontrakt dokumentu (odejście od
  szablonu, udokumentowane niżej)

---

## Testy

```bash
make check          # format-check + lint + mypy + pytest (gate ≥ 60%)
make test           # tylko testy
make test-integration   # tier docker (Testcontainers) — wymaga dockera
```

- `tests/unit/` — config loader, metadane, parsery, preflight, schematy (fake Vision)
- `tests/contracts/` — wspólna suita kontraktowa dla `DataSaverPort`/`DataLoaderPort`
  odpalana na **local** i na **fake** (parametryzowane)
- `tests/integration/` — pełny pipeline local→local (text/office/PDF z fałszywą wizją)

Sieć jest mockowana na granicy (`respx` / fake `VisionClient`); testy nie dzwonią do
trzecich stron.

---

## CI / CD

`.github/workflows/ci.yml` (PR + `main`):
- `test` — `uv lock --check`, `uv sync --frozen --extra dev`, ruff format/check,
  mypy, import smoke (`import docmd.main`), pytest
- `security` — gitleaks (pełna historia), `pip-audit` (zamknięte zależności),
  Trivy fs (repo + uv.lock)
- `docker` — build obrazu + Trivy image (HIGH/CRITICAL = fail)
- `sonarqube` — warunkowo, gdy repo ma `SONAR_HOST_URL` + `SONAR_TOKEN`

`.github/workflows/release.yml` (tag `v*`): build → push do GHCR (`vX.Y.Z` + `latest`,
label `org.opencontainers.image.revision=<sha>`) → SBOM (syft, CycloneDX) →
`cosign` signing (keyless, OIDC). Weryfikacja:

```bash
cosign verify --certificate-oidc-issuer https://token.actions.githubusercontent.com \
  ghcr.io/<owner>/document-to-markdown-pipeline:vX.Y.Z
```

Obraz: `ghcr.io/astral-sh/uv:python3.14-bookworm-slim`, użytkownik `app` (UID 1000),
byte-compile, **bez dev-dependencji i bez testów w obrazie** (`.dockerignore`).

---

## Odstąpienia od szablonu `CLAUDE.md` (udokumentowane)

Szablon CLAUDE.md opisuje serwis FastAPI/Postgres/Redis. Ten projekt jest **CLI ETL** —
następujące reguły są celowo nie stosowane:

- **Brak FastAPI/HTTP** — zamiast `Depends` DI w `bootstrap.py` składamy dependency
  graph ręcznie (constructor injection), a `main.py` jest CLI (argparse) zamiast
  `uvicorn`.
- **Brak Postgres/Redis/Alembic** — pipeline nie potrzebuje trwałego DB; metadane
  leżą w JSON obok Markdown.
- **Profilowa konfiguracja w YAML, nie JSON** (`config/*.yaml`) — istniejące pliki są
  YAML, zmiana na JSON dałaby zero funkcjonalności kosztem migracji.
- **`langchain_core.documents.Document`** pozostaje wspólnym kontraktem
  dokumentu — migracja do własnego pydantic typu byłaby duża i bez korzyści dla
  integracji z dalszymi etapami (Qdrant/LangGraph) w RAG-projects.
- **Zależności historyczne** (a2a-sdk, google-adk, qdrant, litellm, …) zostają w
  `pyproject.toml` — nie są używane w `docmd` bezpośrednio, ale są używane przez
  sąsiadujące projekty/etapy RAG; usunięcie je zbije build tam.
- **Jeden workflow `ci.yml`** (test + security + docker + sonarqube) zamiast
  czterech plików — wszystkie joby są wymagane i krótkie, podział byłby kosmetyczny.
- **Testcontainers tier** (`make test-integration`) istnieje jako cel, ale obecne
  testy nie wymagają realnego MinIO/Postgres/Redis — fake pokrywa kontrakt portów.
- **Brak i18n** — logi i komunikaty są en/pl mieszane (internal CLI); nie ma
  użytkownika końcowego w UI.
- **`scripts/`** (check_s3, upload_to_s3) są pomocnicze, nie są częścią
  `docmd` — ruff ignore T20 w `scripts/*`.

Co jest stosowane: hexagonal ports/adapters, `bootstrap.py` jako jedyny
composition root, pydantic v2 na granicy (schemas/), brak `Any`/`print` w
`docmd`, structlog, fail-soft per file, `Co-Authored-By: Claude Code` w commitach,
uv + lockfile, `uv sync --frozen` w CI, gitleaks/pip-audit/trivy, GHCR + SBOM +
cosign, non-root image, `make check` jako jedyna brama jakości.

---

## Bezpieczeństwo

- Sekrety (S3 keys, LLM API key) **tylko** przez `os.environ` (`.env` lokalnie,
  secret store w produkcji) — nigdy w repo, `config/` albo logach.
- `structlog` — logi nie zawierają treści dokumentów ani tokenów (tylko
  nazwa pliku, bucket, rozmiar).
- `gitleaks` w CI na pełnej historii git; `pip-audit` + `uv pip audit` na
  zamkniętych zależnościach; `trivy` na repo i obrazie.
- Obraz uruchamia się jako `app` (UID 1000), nie root.
