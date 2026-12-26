# Eido Deployment & Provisioning

> Last Updated: 2026-12-08
>
> Enclii-first. Every production mutation goes through the Enclii web/API/CLI;
> the raw Cloudflare/Porkbun calls in `ops/provision.sh` are one-time platform
> bootstrap. Secret **values** never live in git — only names.

## Current readiness (honest)

Two layers, very different states:

- **Deploy/provisioning wiring — executed 2026-07-10.** `enclii.yaml` registers
  the three services; `infra/k8s/production/` carries the deployed manifests
  (ArgoCD-reconciled); `ops/provision.sh` is the as-built provisioning record.
  The API and web **shells** go live with green CI on `main`.
- **Product — pre-alpha.** The local capture viewer has in-scene lighting, a
  retry path and mesh fallback. The [local reconstruction workflow](local-splat-capture.md)
  handles stills and video and selects the COLMAP component used by Splatfacto.
  The two smoke fixtures each registered all 11 views on CPU. CUDA training
  and hosted capture completion remain open. See [the deployment gaps](#gaps-blocking-a-working-product).

## Topology

| Surface | Serves | Backed by |
|---------|--------|-----------|
| `eido.cam` | Next.js gallery (`eido-web`, :3000) | Enclii → Cloudflare Tunnel |
| `api.eido.cam` | FastAPI (`eido-api`, :8000) | Enclii → Cloudflare Tunnel |
| `cdn.eido.cam` | Splat/mesh/thumbnail assets | Cloudflare **R2 custom domain** (`eido-cdn-production`) — *not* the API |
| — | Pipeline dispatch (`eido-orchestration`) | Redis-queue worker. Hosted GPU execution requires a worker adapter. |

DNS: `eido.cam` is registered at **Porkbun** and delegated to **Cloudflare**
nameservers (full edge + Tunnel), matching the rest of the ecosystem.

Dependencies: PostgreSQL (Enclii **addon** `eido-db` — own instance, eido is
*not* on the shared CNPG set), Redis (in-namespace `eido-redis`, transient
queue — see `infra/k8s/production/redis.yaml`), Cloudflare R2 (two buckets),
Janua (OIDC/JWKS), Selva (inference), Dhanam (entitlements), Vast.ai (GPU).

## Deployment model (GitOps)

CI builds the three images, **cosign-signs** them (keyless, GH Actions OIDC —
the `eido` namespace enforces `verify-image-signatures`), then pins all three
digests into the raw `infra/k8s/production/{api,web,orchestration}-deployment.yaml`
files in a single commit. The digests are not in a kustomization `images:`
block, because the Enclii onboarding gate and Kyverno's `require-image-digest`
both inspect raw manifests. ArgoCD (registered by `enclii onboard`) reconciles
that directory onto the cluster. CI holds **no cluster credentials**; there is
no `ENCLII_TOKEN`.

The digest-pin commit carries `[skip ci]` in its message, which breaks the
build→pin→build loop. There are no path filters, so **every merge to `main`
rebuilds and redeploys all three services**, docs-only merges included. CI
also builds and signs `eido-media-prep` and mirrors the pinned redis digest
to GHCR, but it does not pin either of them.

GitHub-hosted jobs run on `ubuntu-24.04` (#24), ahead of `ubuntu-latest`
moving to Ubuntu 26 on 2026-10-19.

## Web image and CSP posture

- **Image optimizer off (GHSA-2xp9-vwfh-vxw4, #23):** `images.unoptimized: true`,
  `remotePatterns` is exactly `https://cdn.eido.cam` on the default port, and
  `/_next/image` answers 404. `apps/web/tests/next-config.test.mjs` guards it
  in CI. To spot-check production:
  `curl -s -o /dev/null -w '%{http_code}\n' 'https://eido.cam/_next/image?url=%2Ficon.svg&w=64&q=75'`
  should print `404`.
- **Capture scene:** the local viewer lights its scene without a remote HDR.
  Confirm loading, fallback and retry behavior against the exact deployed image
  after releasing the viewer change. Keep the existing CSP.

## Provisioning (one-shot, as-built 2026-07-10)

`ops/provision.sh` documents the exact sequence against the real enclii CLI:

1. Cloudflare zone for `eido.cam` + Porkbun NS delegation (bootstrap, raw API).
2. `enclii projects create` + `enclii services-sync` (reads `enclii.yaml`).
3. Postgres **addon** (`enclii addon create eido-db --plan standard-1
   --project eido`; as-built namespace `project-0be6ce5e`) — credentials go
   into the secrets env file; the addon namespace is in
   `network-policies.yaml` egress. Redis is in-namespace (`redis.yaml`) — no
   Redis addon plans exist and the shared data-namespace Redis would couple
   eido to another product's password.
4. R2 buckets via the switchyard admin endpoint (`POST /v1/admin/provision/r2`);
   the `cdn.eido.cam` custom-domain attach and the R2 S3 token mint are
   dashboard steps (Enclii adapter gap, recorded).
5. `enclii onboard --repo madfam-org/eido --project eido
   --manifest-path infra/k8s/production --skip-postgres
   --secrets-file <secrets.env> --secret-name eido-secrets` — namespace,
   ArgoCD app, GHCR pull creds, `eido-secrets`.
6. `enclii domains add eido.cam --service eido-web --env production` and
   `api.eido.cam --service eido-api`.

Then merge to `main` with green CI (`test-api` + `test-web` gate the builds).

### Secret names (`eido-secrets`)

Keys are UPPERCASE env names consumed via `envFrom` (see
`infra/k8s/production/secrets-template.yaml`):

| Key | Service(s) | Notes |
|-----|-----------|-------|
| `DATABASE_URL` | api | Postgres DSN (`postgresql+asyncpg://…`, addon) |
| `REDIS_URL` | api, orchestration | Job queue (addon) |
| `S3_ACCESS_KEY_ID` / `S3_SECRET_ACCESS_KEY` | api, orchestration | R2 token (Object R/W, both buckets) |
| `S3_ENDPOINT` | api, orchestration | `https://<cf-account-id>.r2.cloudflarestorage.com` (account-specific) |
| `INTERNAL_API_TOKEN` | api, orchestration | Worker → API status callback; **identical on both** |
| `API_SECRET_KEY` | api | Reserved (not yet read by app code) |
| `VAST_API_KEY` | orchestration | GPU fleet |
| `JANUA_CLIENT_SECRET` | web | Deferred — register the `eido-web` OIDC client via Janua `POST /api/v1/oauth/clients/register` (X-Internal-API-Key) when the web login flow ships |

## Verify

```bash
curl https://api.eido.cam/health   # {"status":"healthy"}
curl https://eido.cam/api/health    # {"status":"healthy"}
# https://eido.cam                   → gallery
enclii logs eido-api -f
```

## Gaps blocking a working product

Provisioning brings up *shells*. Remaining product engineering:

1. **CUDA verification and hosted dispatch.** `services/gaussian-splatting`
   invokes Splatfacto and exports `point_cloud.ply` plus its dataparser
   transform. Verify both acquisition paths through SPZ on an authorized CUDA
   workstation. Hosted release still needs signed pipeline images and a GPU
   job adapter that can run them. The current worker expects Docker and a
   shared work directory. Preserve the private-media access boundary when
   adding hosted artifact delivery. [Local runbook](local-splat-capture.md)
2. ~~`.spz` compression~~ — **done 2026-07-10**: `services/spz-compress`
   (pure-numpy SPZ v2 encoder, reference-conformance tests) runs as pipeline
   stage 4; the worker reports `processing_compress` and `gaussian_count`.
3. ~~Real splat viewer / upload flow~~ — **done 2026-07-10 (MVP)**: the capture
   page decodes `.spz` in-browser (gzip + v2 layout) and renders the gaussian
   cloud as colored points, falls back to the reconstructed `.glb`; `/capture/new`
   uploads via ingest → pre-signed PUT → process. Full gaussian rasterization
   and web SSO are follow-ups. **Ops prerequisite:** a CORS policy on the
   `eido-cdn-production` bucket allowing GET from `https://eido.cam`.
4. **Auth on capture mutations + a Janua service token for handoffs** — the
   upload page pastes a Janua bearer token until the eido-web OIDC client is
   registered; the eido→sibling hand-offs need an M2M token. The capture page
   (`/capture/[id]`) sends that same pasted token (this tab's `sessionStorage`,
   `apps/web/src/lib/januaToken.ts`) when it loads a capture and its
   annotations and when it retries a hand-off.
   The API requires `iss` = `JANUA_ISSUER` (default `https://auth.madfam.io`)
   and `aud` in `JANUA_AUDIENCES` (default `janua.dev` only); the defaults
   are the production values, so the manifests set neither. A pasted Janua
   session token (`janua.dev`, no `client_id`) is accepted. Add an audience
   only if it is on Janua's reserved-audience registry
   (`reserved_oauth_boundaries.py`, platform admin only): `eido-api` is
   (since 2026-11-17; no client carried it then), so it can be added once
   eido's own client is registered with it. Administration is the `eido:admin`
   application role on a first-party session token only.
