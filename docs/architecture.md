# homelab-mcp — Architecture

A custom MCP server that exposes the homelab K3s cluster to LLM agents (primarily
LibreChat) as a controllable, observable surface: inspect health, read
logs/metrics, query each service's domain API, and perform a bounded, audited set
of write/operational actions — safely.

**Status:** design only. No implementation in this document.
**Builds on:** `~/Developer/python-mcp-template` (FastMCP, uv, ruff, mypy, pytest,
Dockerfile, Helm chart, LibreChat docs). All conventions below extend that template.

---

## Verified cluster facts (read from homelab-k8s, 2026-06-23)

Confirmed by reading the actual charts — these supersede the original assumptions.

- **K3s**, nginx-ingress (not Traefik — ignore template's Traefik comments).
  Pod net `10.42.0.0/16`, svc net `10.43.0.0/16`, trusted VLAN `10.2.1.0/24`.
- **All apps live in the `default` namespace; observability in `monitoring`.**
  LibreChat is in `default` too → MCP server goes in `default`, same as its only
  consumer. CI derives namespace from each chart's `values.yaml` `namespace` field.
- **GitOps deploy** = push to `main` → CI does `git diff HEAD~1 HEAD`, extracts
  changed `charts/<name>` dirs, `helm upgrade --install` (`--wait --atomic` for
  critical infra). This confirms the §5.4 fit: ship a thin `charts/homelab-mcp/`.
- **Pi-hole is v6** (`tag: 2026.02.0`; "v6 required for nebula-sync"), 4 replicas,
  nebula-sync every 5 min. DNS on LB `10.2.1.202:53`. Crucially there's a
  **dedicated admin `ClusterIP` Service targeting pihole-0 only** ("for making
  configuration changes") on port 80 — *that's the stable toggle target*;
  nebula-sync fans the change to the other 3. v6 API: `POST /api/auth` (app
  password → session SID), then `/api/dns/blocking`.
- **Alertmanager is DISABLED** (`alertmanager.enabled: false`). So there is no
  Alertmanager to query — active alerts must come from Prometheus's `ALERTS`
  metric instead (`defaultRules.create: true`, so alert rules exist). The Loki
  ruler references `monitoring-stack-kube-alertmanager:9093` but that target is
  down — dead reference. **Prometheus release name is `monitoring-stack`** →
  svc `monitoring-stack-kube-prometheus-prometheus.monitoring.svc:9090`.
- **Loki**: SingleBinary, `auth_enabled: false`, svc `loki.monitoring.svc:3100`,
  72h retention. No auth needed in-cluster.
- **Home Assistant**: hostNetwork on pi4-02, ClusterIP svc `home-assistant:8123`
  → in-cluster URL `http://home-assistant.default.svc.cluster.local:8123`.
  Already has **Authentik OIDC** configured (relevant to §3.6 runner-up).
- **Immich**: svc `immich.default.svc:2283`, API-key auth.
- **Backups**: 4 CronJobs in `default`, names = chart fullname
  (`restic-backup`, `immich-db-backup`, `home-assistant-backup`,
  `authentik-backup`). Plain CronJobs → `kubectl create job --from=cronjob/<name>`
  works. Confirms the `backups_trigger` design.
- **Secrets = Infisical operator, already live** (`infisical.enabled: true` across
  charts). CRD `secrets.infisical.com/v1alpha1 InfisicalSecret`, universalAuth,
  machine identity `infisical-machine-identity` in ns `infisical-secrets-operator`,
  project `homelab-nkcl`, env `prod`, per-app `secretsPath` (e.g. `/pihole`).
  See §3.4 for the exact CRD we mirror.
- **Existing NetworkPolicy is permissive east-west**: `default-deny-external` in
  `default` only restricts *ingress from outside the cluster* — it explicitly
  allows all in-namespace and all cross-namespace pods. So MCP needs *its own*
  tighter policy (§3.5); the cluster default won't constrain it.
- **LibreChat MCP wiring is a known TODO**: its `values.yaml` says *"Phase 2 (MCP
  server) adds an `mcpServers:` block here."* Secrets via Infisical `/librechat`
  → Secret `librechat-credentials-env`. We add the MCP token there.

### Remaining assumptions (still unverified — confirm before building)

1. **GitOps = source of truth; MCP never mutates desired state.** No `helm
   upgrade`, no `kubectl apply` of new specs. Only *runtime/operational* actions
   GitOps won't fight: rollout restart, transient scale, Job-from-CronJob, a
   service's own runtime toggle via its API. Single most important safety boundary.
2. **Pi-hole v6 app-password auth flow** (session SID) — assumed standard v6; the
   exact secret key name in Infisical `/pihole` (`WEBPASSWORD`) is confirmed but
   the v6 session lifecycle I'll verify against the running instance.
3. **HA long-lived token** exists or will be minted into Infisical
   `/home-assistant`; the **UPS entity id** for §4.5 is *not* in values — needs the
   running HA instance.
4. **Immich API key** present/mintable into Infisical `/immich`.
5. **UPS graceful shutdown is HA-orchestrated** and does *not* signal MCP directly
   (CLAUDE.md says HA-driven; mechanism unread — see `docs/runbooks/POWER_OUTAGE.md`).

---

## 1. Tool / Resource taxonomy

### Design rules

- **Resources = passive context** an agent can load without "doing" anything:
  current cluster health, Pi-hole stats snapshot, alert list. Cheap, read-only,
  idempotent, safe to auto-attach. URI-addressable (`k8s://...`, `pihole://...`).
- **Tools = actions or parameterized queries**: anything with arguments
  (log queries, PromQL), and *every* write. Tools carry the audit + guard
  machinery (§3).
- **Typed everything.** Every input and output is a Pydantic model (template
  convention — never raw dicts/strings). Schemas below are sketches; field types
  are illustrative.
- **Write tiering** (enforced in §3): `READ` (default), `WRITE_SOFT` (reversible,
  transient — restart, toggle, trigger job), `WRITE_HARD` (scale, disable
  blocking for long windows — extra confirmation). No `WRITE_DESTRUCTIVE` tier
  exists by design; deletes/applies are out of scope (that's GitOps).

### Naming

`<domain>_<verb>_<noun>`, snake_case, e.g. `k8s_get_pod_logs`,
`pihole_toggle_blocking`. Domain prefixes keep the LibreChat tool menu legible and
make per-domain enable/disable trivial.

---

### Domain: `k8s-core`

| Name | Kind | Tier | Signature (sketch) | Why an agent needs it |
|---|---|---|---|---|
| `k8s://cluster/health` | resource | READ | → `ClusterHealth` | One-glance node/pod/PVC rollup for "is the cluster ok?" |
| `k8s_list_nodes` | tool | READ | `() → list[NodeStatus]` | Per-node ready/pressure/alloc; spot a sick Pi |
| `k8s_list_pods` | tool | READ | `(namespace?, label_selector?, phase?) → list[PodSummary]` | Find crashlooping/pending pods |
| `k8s_describe_pod` | tool | READ | `(namespace, name) → PodDetail` | Conditions, container states, restart counts, last-termination reason |
| `k8s_get_pod_logs` | tool | READ | `(namespace, pod, container?, tail=200, since_seconds?, previous=False) → LogChunk` | Read logs directly (faster than Loki for a single pod) |
| `k8s_list_events` | tool | READ | `(namespace?, involved_object?, since_seconds=3600) → list[Event]` | Scheduling failures, OOMKills, image pull errors |
| `k8s_deployment_status` | tool | READ | `(namespace, name) → WorkloadStatus` | Desired/ready/updated replicas, rollout state |
| `k8s_restart_deployment` | tool | WRITE_SOFT | `(namespace, name, dry_run=True) → RolloutResult` | Recover a wedged service (patches `restartedAt` annotation — same as `kubectl rollout restart`; GitOps-safe) |
| `k8s_scale_deployment` | tool | WRITE_HARD | `(namespace, name, replicas, dry_run=True) → ScaleResult` | Transient relief (e.g. drop Pi-hole replicas under memory pressure). **Will drift from Git**; see §3 caveat |

**Why patch-not-helm for restart:** `kubectl rollout restart` sets a pod-template
annotation; the next GitOps sync re-renders the same Deployment and leaves the
annotation alone, so there's no fight. A `helm upgrade` from the MCP server, by
contrast, races CI and corrupts release history. Restart is the canonical
GitOps-safe recovery primitive.

`ClusterHealth` sketch:
```python
class NodeStatus(BaseModel):
    name: str
    ready: bool
    arch: Literal["arm64"]
    roles: list[str]
    cpu_pct: float | None          # from metrics-server if present
    mem_pct: float | None
    pressure: list[str]            # e.g. ["MemoryPressure"]

class ClusterHealth(BaseModel):
    nodes_ready: int
    nodes_total: int
    pods_running: int
    pods_failing: int              # CrashLoopBackOff / Error / Pending
    pvcs_unbound: int
    degraded: list[str]            # human-readable problem summaries
    sampled_at: datetime
```

**Files to finalize:** `k8s/rbac/` (existing SA conventions),
`charts/network-policies/` (what egress is already allowed),
`charts/kube-prometheus-stack/values.yaml` (is metrics-server/kubelet metrics on?).

---

### Domain: `observability`

| Name | Kind | Tier | Signature | Why |
|---|---|---|---|---|
| `prom_instant_query` | tool | READ | `(query: PromQL, time?) → PromResult` | Ad-hoc "what's mem usage on pi4-02 now" |
| `prom_range_query` | tool | READ | `(query: PromQL, start, end, step) → PromMatrix` | Trend over a window for triage |
| `loki_query` | tool | READ | `(logql: LogQL, start?, end?, limit=200, direction="backward") → LogChunk` | Cross-pod/structured log search (vs single-pod `k8s_get_pod_logs`) |
| `alerts://active` | resource | READ | → `list[Alert]` | Active alerts — **sourced from Prometheus `ALERTS{alertstate="firing"}` metric, not Alertmanager** (it's disabled). Best single "what's wrong" signal |
| `prom_targets_health` | tool | READ | `(state="down") → list[ScrapeTarget]` | Find broken exporters |
| `blackbox_probe_status` | tool | READ | `(target?) → list[ProbeResult]` | Service reachability from the blackbox-exporter's view |

**Curated PromQL/LogQL, not raw passthrough only.** Raw query tools are powerful
but agents waste tokens reconstructing PromQL. So ship a small set of
*named, parameterized* helpers on top (e.g. `prom_node_resources(node)`,
`prom_pod_restarts(namespace, since)`) that emit the right query internally and
return typed results. The raw tools remain for the long tail. (Implement named
helpers as thin wrappers — same client, fixed query template + Pydantic out.)

**Files to finalize:** `charts/kube-prometheus-stack/values.yaml`,
`charts/loki/values.yaml` (in-cluster service name/port, 72h retention noted),
`charts/prometheus-blackbox-exporter/`.

---

### Domain: `backups`

| Name | Kind | Tier | Signature | Why |
|---|---|---|---|---|
| `backups://status` | resource | READ | → `list[BackupJobStatus]` | Last run / success / age per backup CronJob — answers "are backups healthy?" |
| `backups_trigger` | tool | WRITE_SOFT | `(name: BackupName, dry_run=True) → JobRef` | On-demand backup before risky maintenance |

`backups_trigger` creates a `Job` from the named `CronJob`'s `jobTemplate`
(`kubectl create job --from=cronjob/...` equivalent via API). It does not touch
the schedule. `BackupName` is an **enum/allowlist** (`restic-backup`,
`immich-db-backup`, `home-assistant-backup`, `authentik-backup`) — agents can't
template arbitrary job names.

`BackupJobStatus` reads CronJob `.status.lastScheduleTime` /
`.status.lastSuccessfulTime` + the most recent Job's completion state.

**Files to finalize:** `charts/restic-backup/`, `charts/immich-db-backup/`,
`charts/home-assistant-backup/`, `charts/authentik-backup/` (exact CronJob names,
namespaces, whether `--from=cronjob` is viable or they need a different trigger).

---

### Domain: `pihole` (per-service, 4 replicas + nebula-sync)

| Name | Kind | Tier | Signature | Why |
|---|---|---|---|---|
| `pihole://stats` | resource | READ | → `PiholeStats` | Queries today, blocked %, top domains — passive dashboard context |
| `pihole_recent_queries` | tool | READ | `(count=50, client?) → list[PiholeQuery]` | "Why is X being blocked / who queried Y" |
| `pihole_toggle_blocking` | tool | WRITE_HARD | `(enable: bool, duration_seconds?, dry_run=True) → BlockingState` | Temporarily disable adblock to debug a site; **always time-bounded** (auto-re-enables) |

**Replica handling (RESOLVED):** v6, 4 replicas. The chart already exposes a
**dedicated admin `ClusterIP` Service targeting pihole-0** "for making
configuration changes" — that is the toggle target. Write to pihole-0;
**nebula-sync (every 5 min, `fullSync: true`) propagates to the other 3.** The
client uses the v6 API: `POST /api/auth` with the app password (`WEBPASSWORD` from
Infisical `/pihole`) → session SID, then `POST /api/dns/blocking {blocking, timer}`.
v6's native `timer` field enforces auto-re-enable server-side — use it.
`pihole_toggle_blocking` is WRITE_HARD because cluster-wide adblock affects every
user; `duration_seconds` is mandatory above a small cap so a forgotten "disable"
can't persist (belt-and-suspenders with v6's `timer`).

**Caveat:** nebula-sync propagation lags up to 5 min, so a toggle isn't instantly
cluster-wide. Surface this in the tool's return so the agent doesn't retry.

**Confirm before building:** exact admin Service name, and v6 session lifetime.

---

### Domain: `home-assistant`

| Name | Kind | Tier | Signature | Why |
|---|---|---|---|---|
| `ha://entities` | resource | READ | → `list[EntityState]` (filtered) | Snapshot of key entity states (UPS, power, climate) |
| `ha_get_state` | tool | READ | `(entity_id) → EntityState` | Specific sensor (e.g. UPS charge, load) |
| `ha_call_service` | tool | WRITE_HARD | `(domain, service, entity_id, data?, dry_run=True) → ServiceResult` | Bounded automation control — **heavily allowlisted** |

**HA is the highest-blast-radius integration** (it controls physical devices and
the UPS shutdown automation). `ha_call_service` ships **disabled by default** and,
when enabled, restricted by an explicit allowlist of `(domain.service, entity_id)`
pairs in config (§3). No `homeassistant.*` system services, no
`automation.trigger` on the shutdown automation, ever. Default to read-only HA in
MVP; only add curated, named write tools (e.g. `ha_set_light(entity, on)`) later
if you actually want them — safer than a generic `call_service`.

**Files to finalize:** `charts/home-assistant/values.yaml` + `sealed-secrets/`
(long-lived token, base URL; it's host-network on pi4-02 so the in-cluster address
differs from a normal Service).

---

### Domain: `immich`

| Name | Kind | Tier | Signature | Why |
|---|---|---|---|---|
| `immich://server-stats` | resource | READ | → `ImmichServerStats` | Photo/video counts, storage, version |
| `immich_job_status` | tool | READ | `() → list[ImmichJob]` | ML/thumbnail/backup queue depth — "why is immich busy" |
| `immich_jobs_resume` | tool | WRITE_SOFT | `(queue: ImmichQueue, action: Literal["pause","resume","empty"]=…, dry_run=True) → JobControlResult` | Pause ML on memory-constrained Pi during pressure; resume later |

`immich_jobs_resume` is genuinely useful on this hardware: ML jobs are the biggest
memory hog and pausing them is a clean degradation lever. WRITE_SOFT because it's
reversible and doesn't lose data (`empty` is the riskier action — consider
WRITE_HARD or omit).

**Files to finalize:** `charts/immich/values.yaml` + `sealed-secrets/` (API key,
server URL, which API version).

---

### Domain: `authentik` / `librechat` / `meilisearch` / `valkey` (later phases)

Read-only health/version + a few domain queries each, via the same client
pattern. Deferred to Phase 2 (§7). Authentik: recent auth events (security-useful)
but read-only — never user/group mutation from an LLM. LibreChat/Meili/Valkey:
mostly covered by k8s-core + observability; only add native-API tools if there's a
question those can't answer.

---

## 2. Integration layer

### 2.1 The Kubernetes backend: client library, not shelling

**Decision: use the official async Kubernetes Python client
(`kubernetes_asyncio`) via an in-cluster ServiceAccount.** Reject shelling out to
`kubectl`/`helm`.

Why:
- **Typed, structured, async.** Matches the template (async httpx + Pydantic).
  `kubernetes_asyncio` returns model objects we adapt into our own Pydantic
  schemas — no fragile text parsing of `kubectl` output.
- **No binaries in the image.** Shipping `kubectl`/`helm` bloats an ARM64 image
  and widens attack surface; a subprocess that can run arbitrary `kubectl` is a
  hard thing to constrain. The Python client's calls are individually
  RBAC-scoped and easy to allowlist in code.
- **Error handling.** API exceptions carry status codes; subprocess gives you a
  string and an exit code.
- **`helm` is deliberately excluded** (Assumption 3): the server does runtime ops,
  not releases. Restart = annotation patch; trigger backup = create Job from
  CronJob. Both are first-class API calls, no Helm needed.

**Runner-up:** shelling `kubectl` is faster to prototype and trivially mirrors the
`make` targets you already have (`make logs`, `make backup`). Real tradeoff:
prototyping speed vs. a constrainable, typed, binary-free surface. For a
long-lived in-cluster server exposed to an LLM, constraint wins decisively.

### 2.2 Domain services: extend the template's client pattern

Each service gets **one typed async client module** under `src/app/clients/`,
exactly mirroring `clients/homelab.py` (the copy-me unit): wrap `httpx`, build
`from_settings`, async context manager, return Pydantic models, never raw dicts.
Tools live in `src/app/tools/<svc>.py` exposing `register(mcp)`, wired in
`tools/__init__.py`. This *is* the template's documented "adding an integration"
flow — we don't invent a new one.

### 2.3 Pluggable abstraction — so new services drop in cleanly

Two small additions to the template make many integrations manageable without
over-engineering:

**(a) A `Backend` protocol + registry.** A lightweight `Protocol` every client
satisfies, plus a registry so config/health/lifecycle are uniform:

```python
class Backend(Protocol):
    name: str
    async def health(self) -> BackendHealth: ...   # used by graceful degradation
    async def aclose(self) -> None: ...

class BackendRegistry:
    def register(self, factory: Callable[[Settings], Backend]) -> None: ...
    def get(self, name: str) -> Backend: ...
    async def health_all(self) -> dict[str, BackendHealth]: ...
```

The k8s, Prometheus, Loki, and per-service clients all implement `Backend`.
Adding a service = write the client (implements `health`/`aclose`), register a
factory, add config fields, write tools. Same four steps the template already
documents — the protocol just standardizes health + cleanup so §4's degradation
and §5's self-observability work for every backend for free.

**(b) Shared resilient transport.** A factory that stamps every `httpx.AsyncClient`
(and the k8s client config) with the standard timeout, retry, and
circuit-breaker policy (§4) so each new client inherits resilience instead of
re-implementing it.

**Connection lifetime:** the template opens a client per tool call
(`async with ... from_settings(...)`). That's fine for cheap services but wasteful
for the k8s API and Prometheus under load. **Refinement:** hold long-lived,
pooled clients in app state (created at startup, closed on shutdown) for k8s/Prom/
Loki; keep per-call for rarely-used service APIs. Wire via FastMCP lifespan.

### 2.4 Per-backend connection summary

| Backend | Transport | Auth | Endpoint (verified) |
|---|---|---|---|
| K3s API | `kubernetes_asyncio` in-cluster config | ServiceAccount token (auto-mounted) | in-cluster |
| Prometheus | httpx | none in-cluster | `monitoring-stack-kube-prometheus-prometheus.monitoring.svc:9090` |
| Loki | httpx | none (`auth_enabled:false`) | `loki.monitoring.svc:3100` |
| ~~Alertmanager~~ | — | — | **disabled** → use Prom `ALERTS` metric instead |
| Pi-hole **v6** | httpx | app password → session SID | admin svc → pihole-0 :80 (toggle); LB `10.2.1.202` (DNS) |
| Home Assistant | httpx | long-lived bearer token | `home-assistant.default.svc:8123` (hostNet pi4-02) |
| Immich | httpx | API-key header | `immich.default.svc:2283` |
| Backups | k8s API | ServiceAccount (`create jobs`) | 4 CronJobs in `default` |

---

## 3. Security & safe operation

This is the load-bearing section: an LLM is in the loop, so guards live in
*code*, not just prompts.

### 3.1 Least-privilege RBAC

One ServiceAccount, one tightly-scoped `ClusterRole`/`Role` set, shipped as part
of *this* repo's Helm chart (not granted by hand). Scopes:

| Capability | Verbs | Resources | Scope |
|---|---|---|---|
| Inspect | `get,list,watch` | pods, nodes, deployments, statefulsets, daemonsets, events, pvc, cronjobs, jobs | cluster-read |
| Logs | `get` | pods/log | namespaces in allowlist |
| Restart | `patch` | deployments, statefulsets | allowlisted namespaces |
| Scale | `patch` | deployments/scale | allowlisted namespaces |
| Trigger backup | `create` | jobs | `default` (backups) |

Explicitly **denied** (never in any Role): `delete` on anything, `create`/`patch`
on secrets, `apply`/`create` of arbitrary workloads, `exec`, `portforward`,
anything in `kube-system` beyond read. RBAC is the hard floor; even a fully
jailbroken agent can't exceed it.

### 3.2 App-level tiering, allowlists, dry-run, confirmation

RBAC is coarse; the app layer is where per-tool policy lives.

- **Tiers** (§1): `READ` always on. `WRITE_SOFT` gated by `APP_ENABLE_WRITES`.
  `WRITE_HARD` gated by `APP_ENABLE_WRITES` **and** a per-tool allowlist.
- **`dry_run=True` default on every write tool.** A dry run validates args, checks
  the target exists, and returns "what would happen" without mutating. The agent
  must explicitly pass `dry_run=False` to act → forces a deliberate second step
  and gives a natural confirmation point in chat.
- **Allowlists in typed config**: namespaces, deployment names (or regexes),
  `BackupName` enum, HA `(service, entity)` pairs, Pi-hole max-disable duration.
  Anything off-list → refused before any backend call.
- **A decorator** (`@guarded(tier=..., allowlist=...)`) wraps write tools so the
  policy is declarative and uniformly enforced — not re-implemented per tool.
- **Idempotency / rate limits** on writes (e.g. no more than N restarts of the
  same deployment per window) to blunt a looping agent.

**Drift caveat for `k8s_scale_deployment`:** scaling drifts from Git and the next
sync may revert it (acceptable for *transient* relief, surprising otherwise). The
tool's output must say so explicitly, and it's WRITE_HARD. Consider omitting from
MVP.

### 3.3 Audit logging

Every tool call (read and write) emits a **structured audit event**: timestamp,
tool, tier, args (secrets redacted), dry-run flag, caller identity (from the
bearer token / future per-user identity), outcome, latency, backend errors.
Writes additionally log the pre/post state where cheap. Emitted as JSON to stdout
→ Alloy → Loki, and surfaced as a Prometheus counter
(`mcp_tool_calls_total{tool,tier,result}`). This makes "what did the agent do
last night" a Loki query.

### 3.4 Secrets (CRD pattern verified)

**Infisical operator → native Secret → env.** Mirror the exact `InfisicalSecret`
CRD the existing charts use (read from `charts/pihole/templates/infisical-secret.yaml`):

```yaml
apiVersion: secrets.infisical.com/v1alpha1
kind: InfisicalSecret
spec:
  hostAPI: http://infisical-infisical-standalone-infisical.default.svc.cluster.local:8080/api
  authentication:
    universalAuth:
      secretsScope: { projectSlug: homelab-nkcl, envSlug: prod, secretsPath: /homelab-mcp }
      credentialsRef:
        secretName: infisical-machine-identity
        secretNamespace: infisical-secrets-operator
  managedKubeSecretReferences:
    - secretName: homelab-mcp-secrets
      creationPolicy: "Owner"           # operator owns + GCs the Secret
      template:
        includeAllSecrets: false        # defense-in-depth: copy only named keys
        data:
          APP_AUTH_TOKEN: "{{ .APP_AUTH_TOKEN.Value }}"
          PIHOLE_TOKEN:   "{{ .PIHOLE_TOKEN.Value }}"
          HA_TOKEN:       "{{ .HA_TOKEN.Value }}"
          IMMICH_API_KEY: "{{ .IMMICH_API_KEY.Value }}"
```

Create a new Infisical folder **`/homelab-mcp`** (project `homelab-nkcl`, env
`prod`) holding the MCP bearer token + each per-service credential. The Deployment
loads `homelab-mcp-secrets` via `secretKeyRef`. `includeAllSecrets: false` +
explicit key copy matches the repo's existing defense-in-depth. The same
`APP_AUTH_TOKEN` value also goes in LibreChat's `/librechat` folder so its
`Authorization` header matches. **No secret ever passes through a tool arg/return;**
the audit logger redacts secret-shaped fields. Sealed-secrets stays as the
bootstrap-only fallback.

### 3.5 Network policy (existing default is permissive — MCP needs its own)

**Verified:** the cluster's `default-deny-external` only blocks *external* ingress;
it explicitly allows all in-namespace and all cross-namespace pods. So it will
**not** constrain the MCP server — this repo's chart must ship a dedicated
`NetworkPolicy`:
- **Ingress:** only from LibreChat pods (match its labels) on the MCP port.
  Nothing else reaches `/mcp`.
- **Egress:** only to the K3s API; `monitoring` ns (Prometheus :9090, Loki :3100);
  and the specific `default`-ns service endpoints enabled integrations need
  (pihole admin :80, `home-assistant` :8123, `immich` :2283). Default-deny rest.

**File to read to finalize labels:** `charts/librechat/` templates (LibreChat pod
labels for the ingress selector).

### 3.6 AuthN of the LibreChat→MCP channel

Reuse the template's **static bearer token** middleware (`auth.py`,
constant-time compare, `/health` allowlisted). It's sufficient because the channel
is in-cluster, single-consumer, and additionally fenced by NetworkPolicy. Token
delivered via Infisical; `APP_AUTH_TOKEN` on the server must equal LibreChat's
`Authorization` header (template's librechat.md flow).

**Runner-up:** OIDC via Authentik (you run it; HA already uses it for OIDC, so
the pattern is proven in your cluster). Real tradeoff: per-user identity + central
revocation vs. complexity. Defer to Phase 3 — it would let audit logs attribute
actions to *people*. Note this in open questions.

---

## 4. Resilience on constrained ARM64

The cluster is 2×Pi4 4GB + 2×Pi5 8GB. The MCP server must be a polite tenant.

### 4.1 Resource budget

- **Requests:** `cpu: 50m`, `memory: 96Mi`. **Limits:** `cpu: 500m`,
  `memory: 256Mi`. A FastMCP + httpx + k8s-client server idles well under 100Mi;
  the cap prevents it from competing with Immich ML or Pi-hole. Tune from real
  metrics (§5).
- **`priorityClass`: low.** The MCP server is *observability/ops convenience*, not
  a critical service. It should be among the first evicted under node pressure and
  during the UPS shutdown — losing it must never endanger Pi-hole/HA.
- **Single replica.** HA isn't worth the memory here; it restarts fast and holds
  no critical state.

### 4.2 Timeouts, retries, circuit breakers

- **Per-backend timeouts**, short and explicit (template already sets httpx 10s;
  tighten per backend — Prom range queries get more, single-pod logs get less).
- **Bounded retries** (1–2, jittered) only on idempotent reads; **never** auto-
  retry writes.
- **Circuit breaker per backend:** after N consecutive failures, open the circuit
  and fail fast with a typed "backend unavailable" result instead of hanging the
  agent. Half-open probe to recover. Lives in the shared transport (§2.3).

### 4.3 Caching expensive queries

- **In-process TTL cache** (small, e.g. `cachetools`/`aiocache` memory backend —
  *not* Valkey; avoid a network hop and a new dependency for a cache that can be
  cold-safe). Cache cluster health, node list, Prom/Loki results, service stats
  with short TTLs (5–30s). An agent often calls the same read several times while
  reasoning — caching cuts both latency and backend load on the Pis.
- **Cache is best-effort:** a miss or eviction just re-queries; never a
  correctness dependency. Bounded size to respect the memory limit.
- Writes **bypass and invalidate** relevant cache keys.

### 4.4 Graceful degradation when a node/service is down

- The `Backend.health()` protocol (§2.3) lets tools **degrade, not crash**: if
  Loki is down, `loki_query` returns a typed `degraded` result naming the outage
  rather than a stack trace, and `k8s://cluster/health` still reports everything
  it *can* reach.
- **Partial results are first-class:** a `ClusterHealth` with `degraded: [...]` is
  more useful to an agent than an exception. Every aggregate resource is built to
  tolerate sub-query failure.

### 4.5 UPS graceful-shutdown behavior

Assumption 7: HA orchestrates the shutdown; it likely doesn't signal MCP. So:

- **Handle `SIGTERM` cleanly:** FastMCP lifespan closes pooled clients, flushes
  audit logs, exits fast. Low `terminationGracePeriodSeconds` (e.g. 10s) — nothing
  to drain.
- **Low priorityClass** means MCP is evicted early, freeing memory for the
  graceful-shutdown sequence. Correct behavior is for MCP to *disappear quietly*.
- **Optional hardening (Phase 2+):** a read-only `power://status` resource backed
  by HA's UPS entity, and an internal "shutdown imminent" flag (derived from that
  UPS state) that makes write tools refuse — so an agent can't kick off a backup
  or restart mid-shutdown. This is the one place MCP *reads* HA to protect itself.
  Confirm the UPS entity id when we build it.

---

## 5. Project structure & deployment

### 5.1 Module layout (extends the template)

```
homelab-mcp/
  src/app/
    __init__.py
    __main__.py
    server.py              # build_server(): registers all domains (template)
    config.py              # Settings: per-backend URLs/tokens, enable flags,
                           #   allowlists (typed: list[str], enums, dicts)
    auth.py                # bearer middleware (template, unchanged)
    policy.py              # NEW: tiers, @guarded decorator, allowlist checks
    audit.py              # NEW: structured audit events → stdout + metrics
    cache.py              # NEW: TTL cache helpers
    transport.py         # NEW: resilient httpx/k8s client factory (timeout,
                           #   retry, circuit breaker)
    registry.py          # NEW: Backend protocol + BackendRegistry
    metrics.py           # NEW: Prometheus instrumentation
    clients/
      __init__.py
      k8s.py              # kubernetes_asyncio wrapper → Pydantic
      prometheus.py
      loki.py
      alertmanager.py
      pihole.py
      home_assistant.py
      immich.py
      backups.py          # CronJob/Job operations via k8s client
    tools/
      __init__.py         # register(): calls each domain's register()
      k8s_core.py
      observability.py
      backups.py
      pihole.py
      home_assistant.py
      immich.py
  tests/                   # mirrors template: client + tool tests per domain
  charts/app/              # extends template chart (below)
  docs/
    architecture.md        # this file
    adding-an-integration.md   # adapt template's, with the Backend protocol step
    librechat.md               # adapt template's wiring doc
  Dockerfile  pyproject.toml  uv.lock  Makefile  .env.example
```

Everything new is small and orthogonal — the per-domain `clients/` + `tools/`
split is unchanged from the template; `policy/audit/cache/transport/registry/
metrics` are cross-cutting modules the write/observability requirements demand.

### 5.2 Config & secrets strategy

- All knobs in `config.py` as typed `Settings` (template's `pydantic-settings`,
  `APP_` prefix). New fields: per-backend `*_base_url` / `*_token`, `enable_writes:
  bool`, per-domain `enable_*: bool`, allowlists (`restart_namespace_allowlist:
  list[str]`, `ha_service_allowlist: list[HAServiceRule]`,
  `pihole_max_disable_seconds: int`, `backup_allowlist: list[BackupName]`).
- Non-secret config → chart `values.yaml`. Secrets → Infisical → Secret → env
  (§3.4), via the template's `existingSecret` wiring.

### 5.3 Helm chart + RBAC manifests

Extend the template chart (`deployment, service, ingress, networkpolicy, pdb,
pvc, _helpers`). Additions:

- `serviceaccount.yaml`, `clusterrole.yaml` / `role.yaml`, `*binding.yaml` —
  the least-privilege RBAC of §3.1, **toggled by values** so writes/scale grants
  only exist when enabled (`rbac.allowRestart`, `rbac.allowScale`,
  `rbac.allowBackupTrigger`).
- `servicemonitor.yaml` — scrape the MCP metrics endpoint (gated on
  kube-prometheus-stack CRDs).
- `networkpolicy.yaml` — tighten the template's to the §3.5 ingress/egress.
- Values expose: image, resources (the §4.1 budget as defaults), `priorityClassName`,
  enable flags, allowlists, `existingSecret`.

### 5.4 GitOps fit

This server lives in its **own repo** (`homelab-mcp`) and ships as an OCI Helm
chart to GHCR (template already publishes on release). The `homelab-k8s` repo gets
a thin `charts/homelab-mcp/` that depends on the published chart with cluster-
specific values (allowlists, endpoints, `existingSecret` name) — so the
push-to-`main` deploy pipeline picks it up like every other chart
(CI: `git diff HEAD~1 HEAD` → changed `charts/*` dirs → `helm upgrade --install`;
namespace from `values.yaml` `namespace: default`). **The server deploys *via*
GitOps and refuses to *mutate* GitOps (remaining assumption 1).** That separation
is the whole safety story for write actions. The thin chart also carries the
`InfisicalSecret` CR (§3.4) so the MCP Secret materializes on deploy, and adds the
`mcpServers:` block to LibreChat's `librechat.yaml` (the chart already flags this
as the pending "Phase 2 MCP" step).

### 5.5 Observing the MCP server itself

- **Metrics:** `/metrics` Prometheus endpoint (separate from `/mcp`/`/health`,
  unauthenticated but NetworkPolicy-fenced). Series: `mcp_tool_calls_total{tool,
  tier,result}`, `mcp_tool_latency_seconds`, `mcp_backend_up{backend}`,
  `mcp_backend_errors_total`, `mcp_cache_hits_total`, circuit-breaker state.
  Scraped via `ServiceMonitor`.
- **Logs:** structured JSON to stdout → Alloy DaemonSet → Loki (free; you already
  run this). Audit events ride this path.
- **Traces (optional, Phase 3):** OTel spans per tool call → if you add a
  collector. Deferred — Loki + metrics cover the homelab need.
- A small **Grafana dashboard** (shipped as a ConfigMap) for tool usage, latency,
  backend health.

---

## 6. Testing strategy

Mirror the template (`make check` = ruff + mypy strict + pytest, coverage ≥85%).

- **Unit — mocked clients (the bulk).** `respx`-mock httpx for every service
  client (template already does this for `homelab`); assert request shape, auth
  header, Pydantic parsing, error mapping. For k8s, mock `kubernetes_asyncio`'s
  API objects (the client returns models we adapt — mock at the client boundary).
- **Tool tests via in-memory MCP session.** Drive each tool through FastMCP's
  in-memory client (template's `test_tools_example.py` pattern). Assert structured
  output, dry-run semantics, and that **writes refuse when disabled / off
  allowlist** — the guard logic is the highest-value thing to test.
- **Policy tests.** Table-driven tests over `@guarded`: tier gating, allowlist
  hits/misses, dry-run default, rate limits. Pure logic, no I/O.
- **Integration — mocked k8s API preferred over kind/k3d.** A real k3d cluster on
  ARM64 CI is heavy and flaky. Default: a fake k8s API layer (recorded responses /
  `respx` against the API server) covering the real call paths. Keep an *optional*
  k3d smoke test (behind a marker, run locally/nightly) for the RBAC manifests —
  that's the one thing mocks can't validate (does the ClusterRole actually permit
  the patch?). Worth a single end-to-end "restart works, delete is denied" test.
- **Contract tests for MCP schemas.** Snapshot each tool's input/output JSON
  schema and assert stability — so a Pydantic change that breaks the LibreChat tool
  contract fails CI. Also validate every tool has a description and typed return
  (lint-style test over the registry).
- **Audit/redaction test:** assert secrets never appear in audit output.

---

## 7. Phased roadmap

### Phase 0 — Skeleton (fork the template)
Repo from template, CI green, deploys an empty server reachable by LibreChat over
bearer auth + NetworkPolicy. Adds `registry.py`, `transport.py`, `metrics.py`,
`/metrics`. **Done when:** LibreChat lists zero tools but handshake + health +
metrics work in-cluster.

### Phase 1 — MVP: read-only health + logs (the core value)
`k8s-core` reads (`cluster/health`, list/describe pods, pod logs, events,
deployment status) + `observability` (`alerts://active`, Loki query, instant
PromQL). Audit logging from day one. **No writes, no RBAC beyond read.** This
alone makes "what's wrong with my cluster?" answerable in LibreChat and is ~80% of
the day-to-day value. **Deferred here:** everything with arguments beyond queries,
all service-native APIs.

### Phase 2 — Query depth: per-service read APIs
Pi-hole stats/queries, HA entity reads, Immich job status, `backups://status`,
named PromQL helpers, blackbox/target health. Establishes the per-service client
pattern + the `Backend` protocol across many backends. Add the `power://status`
UPS-awareness read. Still **read-only.** **Deferred:** Authentik/LibreChat/Meili/
Valkey native tools unless a real question demands them.

### Phase 3 — Guarded writes
Roll out the policy layer (`policy.py`, `@guarded`, dry-run, allowlists, rate
limits) and the WRITE tiers, **one tool at a time, lowest blast radius first:**
`k8s_restart_deployment` → `backups_trigger` → `immich_jobs_resume` →
`pihole_toggle_blocking` → (maybe) `k8s_scale_deployment`. Each ships with RBAC
grant toggled on in values, full audit, and tests proving it refuses when
disabled. **`ha_call_service` is last and opt-in**, ideally replaced by curated
named HA tools. **Deferred indefinitely unless wanted:** OIDC/per-user auth
(Authentik), OTel tracing, any delete/apply capability (out of scope by design).

**Why this order:** value-first (reads pay off immediately, zero risk), then
breadth, then carefully-gated mutation. Each phase is independently shippable via
GitOps and leaves the system safe if you stop.

---

## Component diagram

```
                          ┌──────────────────────────────────────────┐
   user ──chat──▶ LibreChat (MCP client, in-cluster)                  │
                          └───────────────┬──────────────────────────┘
                          Authorization: Bearer (==APP_AUTH_TOKEN)
                          NetworkPolicy: only LibreChat ▶ MCP :8000
                                          │ /mcp (streamable-http)
                          ┌───────────────▼──────────────────────────┐
                          │             homelab-mcp (FastMCP)         │
                          │  auth.py ─ bearer ┐                       │
                          │  /health /metrics │                       │
                          │  ┌────────────────▼───────────────────┐  │
                          │  │ tools/  (per-domain register())     │  │
                          │  │   k8s_core observability backups    │  │
                          │  │   pihole home_assistant immich      │  │
                          │  └───────┬───────────────┬─────────────┘  │
                          │  policy.py (tiers/allowlist/dry-run)       │
                          │  audit.py ─▶ stdout(JSON) ─▶ Alloy ─▶ Loki │
                          │  cache.py (TTL)   metrics.py ─▶ /metrics   │
                          │  registry.py (Backend protocol)            │
                          │  transport.py (timeout/retry/breaker)      │
                          │  ┌──────────────── clients/ ───────────┐  │
                          └──┤ k8s prometheus loki alertmanager     ├──┘
                             │ pihole home_assistant immich backups │
                             └──┬───┬────┬─────┬──────┬────────┬────┘
            in-cluster SA token │   │    │     │      │ token  │ api-key
                  RBAC (least-priv)│  │   │     │      │        │
       ┌──────────────────────────▼┐ │┌──▼───┐ │ ┌────▼────┐ ┌─▼──────┐
       │ K3s API                   │ ││Prom  │ │ │ Pi-hole │ │ Immich │
       │  get/list/watch (read)    │ ││ :9090│ │ │ v6 admin│ │  :2283 │
       │  patch deploy (restart)   │ ││ ALERTS│ │ svc→pi-0 │ └────────┘
       │  patch scale  (scale)     │ │ Loki    │ └─────────┘
       │  create job   (backup)    │ │ :3100   │  ┌──────────────────┐
       │  ✗ delete ✗ secrets ✗ exec│ │ noauth  └─▶│ Home Assistant   │
       └───────────────────────────┘ │            │ (host-net pi4-02)│
                                      │            └──────────────────┘
   Secrets: Infisical operator ─▶ k8s Secret ─▶ env (no plaintext in Git)
   GitOps: homelab-k8s push▶main ─▶ CI helm upgrade  (MCP deploys via it,
                                                       never mutates it)
```

---

## Open questions

**Resolved by reading homelab-k8s (no longer blocking):**
- ~~Pi-hole API version~~ → **v6**; toggle target = admin svc → pihole-0,
  nebula-sync fans out (≤5 min lag).
- ~~Prometheus/Loki service names + auth~~ → confirmed (table §2.4);
  **Alertmanager is disabled** → alerts via Prom `ALERTS` metric.
- ~~Backup triggering~~ → plain CronJobs in `default`; `create job --from=cronjob`
  works; names confirmed.
- ~~HA in-cluster URL~~ → `home-assistant.default.svc:8123`.
- ~~LibreChat MCP wiring~~ → namespace `default`, `mcpServers:` block is the
  chart's flagged pending step; token via Infisical `/librechat`.
- ~~Secret pattern~~ → `InfisicalSecret` CRD mirrored (§3.4).

**Still need answers from you / the running cluster:**
1. **metrics-server installed?** Drives whether `ClusterHealth` reports cpu/mem %
   (kubelet cAdvisor metrics *are* scraped, so Prometheus can supply mem either
   way — but `k8s_list_nodes` live cpu% wants metrics-server).
2. **HA long-lived token + UPS entity id** — not in values; need the running HA
   instance (token mint into Infisical `/home-assistant`; UPS entity for §4.5
   shutdown-awareness). Check `docs/runbooks/POWER_OUTAGE.md` for the shutdown flow.
3. **Pi-hole v6 session lifetime + exact admin Service name** — verify against the
   live instance before building `pihole_toggle_blocking`.
4. **Immich API key** — present or mint into Infisical `/immich`?
5. **Write appetite** — keep `k8s_scale_deployment` (drifts from Git) and any HA
   control at all, or stay read-only on those through Phase 2+?
6. **Identity** — static bearer token (recommended for now) vs. Authentik OIDC for
   per-user audit attribution (HA already uses Authentik OIDC, so it's proven).
7. **Confirm** shelling `kubectl`/`helm` is off the table (I recommend the typed
   `kubernetes_asyncio` client; the `make` targets stay for humans).

### Files still worth reading before implementation
- `homelab-k8s/docs/runbooks/POWER_OUTAGE.md` — UPS shutdown sequence (§4.5)
- `homelab-k8s/charts/librechat/templates/` — LibreChat pod labels (netpol selector)
- `homelab-k8s/charts/prometheus-blackbox-exporter/values.yaml` — probe targets
- `homelab-k8s/charts/infisical-secrets-operator/` — operator install/version
- `homelab-k8s/Makefile` — `make backup`/`make logs` semantics to mirror as tools
