# Demo cheat sheet

A one-page script for showing AegisScale live: commands, what to click,
what to point at, and what to say. Background is in
[ARCHITECTURE.md](../ARCHITECTURE.md); setup details are in the
[README](../README.md).

## Start, stop, check

Run everything from the repo root. The first start needs a `.env`
(`cp .env.example .env`, then change the secrets).

| Do | Command |
|---|---|
| **Start** (and wait until healthy) | `docker compose up -d --wait` |
| Start after changing code | `docker compose up -d --build --wait` |
| Start with Prometheus too | `docker compose --profile observability up -d --wait` |
| **Status** (all should say `healthy`) | `docker compose ps` |
| **Reset the demo** (replicas back to 2, anomalies restart now) | `docker compose restart daemon streamer` |
| Follow the scaling decisions | `docker compose logs -f daemon \| grep "Predictive alert"` |
| **Stop** (pause; containers kept) | `docker compose stop` |
| **Stop and remove** containers (data kept) | `docker compose down` |
| Stop Prometheus as well | `docker compose --profile observability down` |
| Wipe all data (fresh start) | `docker compose down -v` |

| Open | URL |
|---|---|
| Dashboard | http://localhost:8501 |
| API docs (click **Authorize**, paste `API_KEY` from `.env`) | http://localhost:8000/docs |
| Prometheus (observability profile) | http://localhost:9090 |

## Before the demo (2 minutes)

- [ ] `docker compose up -d --wait`, then `docker compose ps`: six services, all `healthy`.
- [ ] Dashboard open; sidebar shows alpha **0.30** and **Automated AI Scaling** on.
- [ ] A terminal at the repo root, with `set -a; source .env; set +a` already run.
- [ ] Optional: the latest green CI run open on GitHub, and ARCHITECTURE.md in another tab.

## The 30-second pitch

> "Most autoscalers react after a service is already overloaded. AegisScale
> forecasts each service's load 15 minutes ahead and scales out *before*
> the breach. It's an event-driven pipeline (Kafka API, a forecasting
> daemon, InfluxDB, a REST API and a live dashboard), and every decision
> is recorded as an auditable event. The cluster is simulated; everything
> else is real."

## The script (about 10 minutes)

**1. Trigger the anomalies on cue.**
`docker compose restart daemon streamer`. This resets every service to 2
replicas and restarts both anomaly schedules, so `order-api`'s flash sale
and `auth-service`'s memory leak start now. Within **about 15-20 seconds**:

- **View 1:** order-api's requests/second climb; the **dashed line** is
  the T+15 min forecast, pointing past the threshold.
- **View 2:** the order-api card **flashes yellow** and goes 🟩🟩 → 🟩🟩🟩🟩🟩.
- **View 3:** the event appears as 🟡 `PENDING_MOCK_SCALE_OUT`, then 🟢
  `EXECUTED_SUCCESSFULLY` about 2 s later.
- *Say:* "Every 5 seconds it fits a line to the last 60 seconds of each
  metric and projects 15 minutes ahead. It acts only if the fit's R² clears
  a confidence gate. Scale-out is +3 at once, then a 90-second cooldown,
  and scale-in is one replica every 3 quiet minutes: fast out, slow in,
  so it doesn't flap."

- *Why restart the daemon?* Replica counts live in its memory. On a stack
  that has run for a while, each flash sale adds 3 and quiet periods remove
  1, so `order-api` sits at the cap of 10. That's a known limitation, and
  worth saying (ARCHITECTURE.md §9).

**2. The memory leak (same moment).** In View 3, next to the scale-out,
`auth-service` shows 🔵 `ANOMALY_LOGGED`, with no replicas added; View 1's
RAM % tab shows its climb.

- *Say:* "More replicas of a leaking service just leak in parallel, so a
  memory breach raises an alert instead of scaling."

**3. Human in the loop.** Turn **Automated AI Scaling** off. The next
breach is logged as 🟠 `PENDING_MANUAL_APPROVAL` and nothing scales. Turn
it back on.

- Moving the **alpha** slider lowers or raises the confidence the model
  needs before it acts (alpha 0.30 ↔ gate 0.80).

**4. The API.** In the terminal:

```bash
curl -s -H "X-API-Key: $API_KEY" localhost:8000/api/v1/replicas
curl -s -H "X-API-Key: $API_KEY" "localhost:8000/api/v1/events?limit=3"
curl -s -X PATCH -H "X-API-Key: $API_KEY" -H "Content-Type: application/json" \
     -d '{"alpha": 0.6}' localhost:8000/api/v1/controls
curl -s -o /dev/null -w "%{http_code}\n" localhost:8000/api/v1/replicas   # 401 without a key
```

- Reload the dashboard: the slider now shows 0.6. *Say:* "The dashboard
  is just another API client. PATCH changes only the knob you send, so a
  stale browser tab can't undo someone else's change."
- Set alpha back to 0.30.

**5. Break things (the strongest part).**

| Do | Show | Say |
|---|---|---|
| `docker compose stop redpanda` | `docker compose ps` after **about 60 s**: **streamer unhealthy**, **daemon still healthy** | "Healthchecks test *progress*, not just 'is the process up'. The streamer can't publish, so it's unhealthy. The daemon's loop still runs; it just has nothing to read." |
| `docker compose start redpanda` | Both healthy again within seconds, with no manual steps | "Clients retry with backoff; compose restarts anything that gives up." |
| `docker compose stop api` | Dashboard panels say **can't reach the API**, with no crash | "The dashboard degrades visibly instead of showing empty charts." |
| `docker compose start api` | Panels refill on the next refresh | |

**6. Engineering (if there's time).** The green CI run: lint, types, 192
unit tests, and an end-to-end suite against the real stack on every PR.
Then ARCHITECTURE.md §9, *Known limitations and how it would scale*.

## Quick answers

| They ask | Answer in one breath |
|---|---|
| Why a linear model? | Cheap, explainable, works from a cold start with no training data. R² isn't a calibrated probability; the cooldown and slow scale-in absorb mistakes. ([ADR-0003](adr/0003-linear-forecast-model.md)) |
| How would it scale? | The topic is already keyed by service: partition it and run N daemons in one consumer group, each owning its services. No shared state. |
| What's fake? | Only the cluster and the actuation. A Kubernetes adapter (the `scale` subresource) would plug in behind the existing decision path. |
| How is it tested? | Pure functions for policy, fakes at the ports for orchestration, contract tests between dashboard and API, and an integration suite in CI. ([ADR-0009](adr/0009-testing-strategy.md)) |
| Security? | Secrets only in `.env` and fail-closed; hash-locked dependencies; digest-pinned images; non-root, read-only containers; localhost-only ports; API key on every data route. |
| What would you change next? | Per-client API keys with read/control scopes, real actuation, backtesting the model on recorded traffic, OpenTelemetry tracing. |

## Metrics to show in Prometheus

| Query | Shows |
|---|---|
| `aegis_daemon_scaling_events_total` | Decisions by service, action and status |
| `aegis_daemon_forecast_confidence` | R² per service and metric, live |
| `aegis_daemon_replicas` | Current replica count per service |
| `histogram_quantile(0.95, rate(aegis_daemon_prediction_tick_seconds_bucket[5m]))` | p95 time for one prediction tick |
| `rate(aegis_http_requests_total[1m])` | API traffic by route and status (the dashboard included) |

## After the demo

```bash
curl -s -X PATCH -H "X-API-Key: $API_KEY" -H "Content-Type: application/json" \
     -d '{"alpha": 0.30, "auto_scaling": true}' localhost:8000/api/v1/controls
docker compose stop        # or leave it running
```
