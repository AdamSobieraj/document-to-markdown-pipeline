# docmd — Kubernetes deployment

This directory contains the plain-YAML manifests to run **docmd** (the
document→Markdown batch pipeline) and its companion **Gotenberg**
(office `.docx/.odt` → PDF) service in a Kubernetes cluster.

docmd is a **one-shot CLI**, not a long-running server. That shape drives the
whole design:

| Workload   | K8s object                     | Why |
|------------|--------------------------------|-----|
| docmd      | **CronJob** (scheduled) / **Job** (on demand) | Runs a batch, exits. A Deployment has no meaning for a process that finishes on its own. |
| Gotenberg  | **Deployment + Service**       | A stateless HTTP service the Job calls for office→PDF. |
| S3 (Silo)  | **Deployment + Service + PVC** | *Optional.* Only if S3 is meant to be *in-cluster*. If S3 is external/managed, skip `70-*.yaml` and point `S3_ENDPOINT` at it. |

## Topology

```
                (in-cluster, optional)                 external (if you prefer)
   ┌─────────────────────────────────────────┐        ┌────────────────────────┐
   │              namespace: docmd           │        │   managed S3 endpoint  │
   │                                         │        └────────────────────────┘
   │  ┌──────────┐   S3 :9000  ┌──────────┐  │
   │  │  Silo    │◄────────────│   ┌────┐  │
   │  │ (S3)     │             │   │docmd│  │
   │  └──────────┘             │   │Job  ├── office→PDF ──► Gotenberg :3000
   │        ▲                  │   └────┘  │                ┌──────────┐
   │        │ markdown+json    │           │                │Gotenberg │
   └────────┼──────────────────┴─────┬─────┘                └──────────┘
            │                        │ vision call
            │                        ▼
            │                ┌──────────────┐
            └────────────────│ LLM endpoint │  (external or in-cluster; just a URL)
                             └──────────────┘
```

Data flow (already implemented in the code): docmd reads source files from S3,
parses them (office files are converted to PDF via Gotenberg first), and writes
`*.md` + `*_metadata.json` back to S3.

## Files

| File | Purpose |
|------|---------|
| `00-namespace.yaml` | Namespace + a `baseline` Pod-Security-Standard label. |
| `10-identity.yaml` | ServiceAccounts for docmd and Gotenberg. No Role/RoleBinding is required — secrets are injected via env, not the API. |
| `20-imagepullsecret.yaml` | **Placeholder** for the GHCR pull secret (create it from your real PAT; do not commit a real one). |
| `30-docmd-configmap.yaml` | Non-secret per-environment values (endpoints, bucket, profile, limits). |
| `40-docmd-secret.yaml` | **Placeholder** for secrets (S3 keys, LLM key, Gotenberg key). Populate from your deploy secret store. |
| `50-gotenberg.yaml` | Gotenberg Deployment + Service, with `/health` liveness/readiness probes. |
| `60-docmd-cronjob.yaml` | The scheduled batch (primary deliverable). |
| `61-docmd-job.yaml` | One-shot Job for on-demand runs (same pod template as the CronJob). |
| `70-silo.yaml` | **Optional** in-cluster S3: PVC + Silo Deployment + Service. |
| `80-networkpolicy.yaml` | Default-deny ingress + least-privilege allow rules. |
| `90-gotenberg-hpa.yaml` | HorizontalPodAutoscaler for Gotenberg (Faza 3 — apply when you scale the office→PDF load). |

## Values to fill in (search/replace)

These are the placeholders to replace with your site's real values before
applying. They are all intentionally non-secret where possible.

| Placeholder | Where | Replace with |
|-------------|-------|--------------|
| `OWNER` | image ref in `60/61/50` | Your GitHub org/user that owns the repo (GHCR host is `ghcr.io/OWNER/...`). |
| `document-to-markdown-pipeline` | image ref | The lowercased repo name (as built by `release.yml`). |
| `:v1.0.0` | image ref | A **specific release tag** produced by `release.yml`. Never `:latest`. |
| `docmd-incoming` / `docmd-markdown` | `30-docmd-configmap.yaml` | Your real source / destination bucket names. |
| `http://silo:9000` | `30-docmd-configmap.yaml` `S3_ENDPOINT` | In-cluster Silo service URL, or your external/managed S3 URL. |
| `https://llm.example/v1` + `LLM_MODEL` | `30-docmd-configmap.yaml` | Your OpenAI-compatible vision endpoint. |
| `APP__PIPELINE__CONCURRENCY` (default `1`) | `30-docmd-configmap.yaml` | Files processed at once. `>1` for faster I/O-bound batches; size to your LLM rate limit and the pod's memory limit. |
| `APP__OBSERVABILITY__TRACING__*` (disabled) | `30-docmd-configmap.yaml` | Turn distributed tracing on/off and set the OTLP endpoint (see below). |
| `0 */6 * * *` | `60-docmd-cronjob.yaml` `schedule` | Your desired cadence. |
| `docmd` | `00-namespace.yaml` | Namespace name (keep it consistent across all files if you rename). |

## Secrets — do not commit real values

`40-docmd-secret.yaml` is a **template**. In production the real keys come from
your deploy secret store (Vault / sealed-secrets / external-secrets / cluster
bootstrap), never from this file. The simplest local path:

```bash
# Create the secret from values you provide (not from the committed file):
kubectl -n docmd create secret generic docmd-secrets \
  --from-literal=S3_AKID="$S3_AKID" \
  --from-literal=S3_SK="$S3_SK" \
  --from-literal=LLM_API_KEY="$LLM_API_KEY" \
  --from-literal=GOTENBERG_API_KEY="$GOTENBERG_API_KEY"

# And the GHCR pull secret:
kubectl -n docmd create secret docker-registry ghcr-pull \
  --docker-server=ghcr.io \
  --docker-username="$GHCR_USERNAME" \
  --docker-password="$GHCR_PAT"
```

The image is already cosign-signed and SBOM-generated by `release.yml`; add a
`cosign verify --key ...` admission gate (Kyverno/OPA) if you want signature
enforcement in-cluster.

## Apply order

```bash
kubectl apply -f 00-namespace.yaml
kubectl apply -f 10-identity.yaml
kubectl apply -f 20-imagepullsecret.yaml   # after you create the real ghcr-pull secret
kubectl apply -f 30-docmd-configmap.yaml
kubectl apply -f 40-docmd-secret.yaml       # or create via `kubectl create secret` (preferred)
kubectl apply -f 50-gotenberg.yaml
kubectl apply -f 80-networkpolicy.yaml
# Only if S3 is in-cluster:
kubectl apply -f 70-silo.yaml
# Primary workload:
kubectl apply -f 60-docmd-cronjob.yaml
```

## Running on demand

```bash
# One-shot batch (does not disturb the schedule):
kubectl -n docmd apply -f 61-docmd-job.yaml

# Watch it:
kubectl -n docmd logs -f job/docmd -c docmd
kubectl -n docmd get pods
```

## Exit-code contract (built into the image)

| Code | Meaning | K8s behaviour |
|------|---------|---------------|
| `0` | OK (soft: any progress, or nothing failed) | Job succeeds. |
| `1` | Failed (`--strict`, or no progress with failures) | `backoffLimit` retries (covers transient S3/LLM/Gotenberg outages). |
| `2` | Configuration error | Retries are **useless** here (bad config); the Job still retries per `backoffLimit` then fails. Keep `backoffLimit` low if config mistakes are common. |
| `3` | Interrupted (SIGTERM: preemption, node drain, deadline) | Pod is being terminated; the next run resumes via `pipeline.skip_existing`. |

Because the pipeline installs SIGTERM/SIGINT handlers and checks a stop flag
between files, `terminationGracePeriodSeconds` (90s) gives the in-flight file
time to finish and the run to exit `3` cleanly instead of being SIGKILLed.
Enable `pipeline.skip_existing: true` (in the profile you run) so an
interrupted run resumes instead of re-doing finished files.

## Probes

- **Gotenberg**: HTTP `GET /health` on port 3000 (liveness + readiness).
- **docmd**: no probes — it is a batch process. Liveness is enforced by
  `activeDeadlineSeconds` (6h hard cap) and the graceful-stop contract above.
  This matches the code: docmd has no `/healthz` because it is not a server.

## Throughput (concurrency)

- `APP__PIPELINE__CONCURRENCY` (configmap) → `pipeline.concurrency`. Default
  `1` = strictly sequential (one file at a time, in order). The batch is
  I/O-bound (LLM vision + Gotenberg), so setting it `>1` processes up to that
  many files at once on a bounded thread pool — faster batches, while keeping
  per-file isolation, stable result ordering, and the graceful-stop contract.
- Size it at or below your LLM provider's rate limit (429s are retried, but
  throttling is cheaper than retrying).
- Each in-flight file holds a raw document in memory, so raise the pod's
  `memory` limit in `60/61` proportionally (the default `1Gi` is a safe
  starting point for `2–4`).

## Distributed tracing (optional)

OpenTelemetry tracing is **off by default** so the base image stays lean (no
SDK, smaller and faster to cold-start). Turning it on takes three things:

1. **An image built with the OpenTelemetry extra.** The default build is lean,
   so build (or have CI build) the tracing-capable variant:
   ```bash
   docker build --build-arg OBSERVABILITY_EXTRA="--extra observability" \
     --tag <your-image>:<tag> .
   ```
   Add the same `--build-arg` to the `docker build` step in `release.yml` if
   you want the published image to carry it.
2. **A reachable OTLP/HTTP endpoint** — an in-cluster collector or a managed
   backend.
3. **The configmap keys** in `30-docmd-configmap.yaml`:
   ```yaml
   APP__OBSERVABILITY__TRACING__ENABLED: "true"
   APP__OBSERVABILITY__TRACING__SERVICE_NAME: "docmd"
   APP__OBSERVABILITY__TRACING__ENDPOINT: "http://otel-collector:4318"
   APP__OBSERVABILITY__TRACING__SAMPLE_RATIO: "1.0"   # 0.0-1.0
   ```

Spans carry only operational data — one `docmd.run` span per batch with a
nested `docmd.file` span per input file, plus counts and status — **never**
document content or PII. If tracing is enabled but the image lacks the extra,
the run fails fast at startup with an actionable message (it does not silently
drop spans); if the endpoint is empty, tracing is skipped without failing the
run.

> Egress: if your OTLP endpoint is out-of-cluster, allow egress to it (typically
> OTLP/HTTP 4318) the same way you allow the external LLM endpoint — see
> `80-networkpolicy.yaml`.

## Notes / hardening

- The namespace uses the `baseline` PSS so the upstream Gotenberg image (which
  runs as root by default) is allowed. docmd enforces `runAsNonRoot`, drops all
  capabilities, and uses `readOnlyRootFilesystem` with `emptyDir` scratch for
  its writable paths. If you harden Gotenberg to run non-root, you can promote
  the namespace to `restricted`.
- NetworkPolicies default-deny ingress and allow only the specific peer→port
  edges the pipeline needs (docmd→Silo, docmd→Gotenberg, plus DNS). Adjust the
  LLM egress rule if your vision endpoint is in-cluster.
- This is deliberately plain YAML (no Helm/Kustomize) so it is portable and
  reviewable. If your cluster standard is Helm, these manifests map 1:1 onto
  template values.
