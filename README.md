# API Guardian

[![CI](https://github.com/rjjadeja/api-guardian/actions/workflows/ci.yml/badge.svg)](https://github.com/rjjadeja/api-guardian/actions/workflows/ci.yml)

API Guardian watches the traffic of your API and flags what looks wrong for review: outages, abuse and forgotten endpoints. It reads request metadata only, never the content.

**Live:** [api-guardian-pr0g.onrender.com](https://api-guardian-pr0g.onrender.com) · **API docs:** [openapi.yaml](docs/api/openapi.yaml)

**Demo login:** press "Open the demo" on the sign in page, or use `demo@example.com` with the password `demo-api-guardian`. Then open the simulator and run a scenario. The service "Track Relay API" shows real traffic of [another project](https://github.com/rjjadeja/track-relay) that uses the Node.js SDK.

> The API runs on a free plan and sleeps when nobody uses it. The first visit can take a minute or two, and the page tells you while the server wakes up. All other traffic in the demo is simulated.

![Health of a service with traffic, errors and latency](docs/screenshots/health.png)

## The problem

Monitoring usually says that a server is busy or that something returned an error. It rarely says that one client is reading other customers' invoices one by one, that a script is deleting records at three in the morning, or that an endpoint everybody forgot is suddenly in use. And when something does break, somebody has to work out from ten dashboards where it began.

## The solution

A small middleware reports the outline of each request: route, status, duration and a hashed client. API Guardian learns what is usual for each service and hour, and flags what is not. Related findings join one incident with a timeline that names the first endpoint in trouble, and a report explains what happened with a reference to the evidence behind every sentence.

Nothing is called an attack. Findings are **flagged for review**, with the observed value, the usual value and the reason. If you mark one as a false positive, that detector becomes less sensitive for the service, within fixed limits.

## Features

- **Twelve detectors**, listed [below](#detectors), from traffic, errors and latency to reading across customers.
- **Incidents.** Related findings in one timeline, with the endpoint that degraded first.
- **Investigation reports.** Written by a language model or a template. Every statement cites its evidence.
- **Live dashboard.** Traffic, errors, latency and a health score, updated as events arrive.
- **Endpoint inventory.** Every route that was seen, with its traffic and whether it answers without credentials.
- **Rate limit recommendations.** Limits worked out from real use of each endpoint, with the reasoning.
- **Feedback.** False positives raise the threshold, and the change can be undone.
- **SDKs for Python and Node.js.** No runtime dependencies, and no effect on your API when API Guardian is down.
- **Simulator.** Thirteen scenarios on a demo service, from a normal day to an outage.

## Screenshots

All taken from the running application with simulated traffic.

| | |
|---|---|
| ![Incident with timeline and report](docs/screenshots/incident.png) **Incident.** Timeline, first endpoint in trouble, and the report | ![Detections](docs/screenshots/detections.png) **Detections.** What was flagged, how unusual it was, and its review state |
| ![Endpoint inventory](docs/screenshots/endpoints.png) **Endpoint inventory.** Every route that was seen in traffic | ![Rate limit recommendations](docs/screenshots/recommendations.png) **Rate limits.** Suggested limits with the reasoning |
| ![Simulator](docs/screenshots/simulator.png) **Simulator.** Replay a situation and watch what gets flagged | ![Setup](docs/screenshots/setup.png) **Setup.** Connect a service with a few lines |

## Architecture

```mermaid
flowchart LR
    HOST[Your API with the SDK] -->|batched metadata| ING[Ingestion API]
    SIMU[Simulator] --> ING
    ING --> RQ[(Redis queue)]
    RQ --> W1[Worker: store events]
    W1 --> DB[(PostgreSQL: events and minute rollups)]
    BEAT[Scheduler] --> W2[Worker: rollups]
    BEAT --> W3[Worker: detectors]
    W2 --> DB
    W3 --> DB
    W3 --> INC[Incident correlation]
    INC --> DB
    W3 --> RS[(Redis streams)]
    RS --> API[Application API]
    API -->|Server Sent Events| UI[React dashboard]
    API --> DB
    API --> REP[Report writer]
    REP --> LLM[Language model]
    REP --> TMPL[Template]
```

More detail: [high level design](docs/architecture/hld.md), [low level design](docs/architecture/lld.md), [database schema](docs/architecture/schema.md), [API contract](docs/api/openapi.yaml) and the [decision records](docs/adr).

## Technology

| Choice | Reason |
|---|---|
| Python, FastAPI | Async ingestion, and the same language as the detection code |
| Celery with Redis | Requests only queue a batch. Storing and analysing happen in the background |
| PostgreSQL | Daily partitions make old events cheap to delete. Unique batch ids make repeated deliveries harmless |
| NumPy, scikit-learn | Robust baselines, and an Isolation Forest for clients that behave unlike the others |
| Server Sent Events | One way live updates that work through ordinary proxies |
| React, TanStack Query | A typed client generated from the API contract |
| Render and Neon | Free hosting for a small service and its database |

## The AI feature

When an incident is written up, a language model receives numbered pieces of evidence: detections, times and figures, with aliases instead of client names. It returns statements, and each must cite the evidence it rests on. The server checks the format, every reference and every number, and rejects an answer that does not match.

- **Configuration.** `LLM_PROVIDER` is `gemini`, `groq` or `ollama`, with `LLM_API_KEY` and an optional `LLM_MODEL`.
- **Fallback.** Without a key, or when an answer fails the checks twice, a template writes the same kind of report from the same evidence. The report says how it was written.
- **Limits of the check.** It covers references and numbers, not the quality of the reasoning. That is why causes are called likely.

Detection itself never depends on a language model.

## Run it locally

You need Docker. No settings are required.

```bash
git clone https://github.com/rjjadeja/api-guardian.git
cd api-guardian
docker compose up --build
```

Then open <http://localhost:5183>. The API is on port 8083, PostgreSQL on 5443 and Redis on 6383. The first start writes two weeks of simulated history, which takes a few minutes.

[`.env.example`](.env.example) explains every variable. These matter most:

| Variable | Meaning |
|---|---|
| `DATABASE_URL`, `REDIS_URL` | Addresses of PostgreSQL and Redis |
| `JWT_SECRET`, `APP_ENCRYPTION_KEY` | At least 32 characters each |
| `DEMO_MODE`, `DEMO_PASSWORD` | Creates the demo workspace. Its password is public |
| `LLM_PROVIDER`, `LLM_API_KEY` | Optional, for the wording of reports |

## Tests

| Suite | Tests |
|---|---|
| Backend: unit, integration on real PostgreSQL and Redis, demo | 396 |
| Simulator | 51 |
| Python SDK | 114 |
| Node.js SDK | 58 |
| Dashboard | 53 |
| Browser, whole application | 4 |

All pass in GitHub Actions. Backend coverage is 97%. The pipeline also runs the detectors on simulated traffic and fails when one becomes less accurate.

```bash
cd backend && pip install -e ../simulator -e ".[dev]" && pytest --cov   # needs PostgreSQL and Redis
cd frontend && npm ci && npm test
cd e2e && npm ci && npx playwright install chromium && npm test         # needs docker compose up
```

The [test report](docs/testing/report.md) lists what is covered and what is not.

## Deployment

A push to `main` runs all checks. When they pass, the same commit is deployed to Render and the live site is checked. The [deployment guide](docs/deployment.md) has every step for your own installation.

## Connect your API

The SDKs are not on PyPI or npm. Install them from this repository. Create a key on the setup page, then:

**FastAPI** ([sample app](sdk/python/examples/fastapi_app/main.py))

```bash
pip install "git+https://github.com/rjjadeja/api-guardian.git#subdirectory=sdk/python"
```

```python
from apiguardian import GuardianMiddleware

app.add_middleware(
    GuardianMiddleware,
    client_id=lambda request: getattr(request.state, "user_id", None),
)
```

**Express and NestJS** ([sample app](sdk/node/examples/express-app/server.js))

```bash
npm install https://github.com/rjjadeja/api-guardian/releases/download/node-v1.0.0/api-guardian-node-1.0.0.tgz
```

```js
const { guardian } = require('@api-guardian/node');

app.use(guardian({ clientId: (req) => req.user?.id }));
```

Set `API_GUARDIAN_KEY` and `API_GUARDIAN_URL`, and start your application.

**What leaves your application:** time, method, route template, status, duration, response size, IP address, hashed client and owner ids, and a hash of the last path parameter. **What never does:** bodies, header values, query strings, tokens, raw paths and raw identifiers. The tests plant marked values in all of these places and search the exact bytes that are sent. More in the documentation of the [Python](sdk/python/README.md) and [Node.js](sdk/node/README.md) SDK.

## Detectors

Each detector was measured on 30 fresh runs of all thirteen simulated scenarios, with random seeds that were never used while building it. The detectors were not changed afterwards.

| Detector | What it flags | Precision | Recall | Median time to detection |
|---|---|---|---|---|
| Traffic spike | More requests than usual for the hour | 76.9% | 100% | 5.3 min |
| Traffic drop | Fewer requests than usual | 96.4% | 90.0% | 5.3 min |
| Error spike | More errors on an endpoint than usual | 71.6% | 94.0% | 1.3 min |
| Latency drift | An endpoint answers slower than usual | 65.8% | 81.7% | 2.3 min |
| Failed sign in burst | Many failed sign ins from one client | 100% | 100% | 1.3 min |
| Destructive burst | One client deletes far more than usual | 100% | 100% | 1.3 min |
| Cross tenant access | One client reads the records of many owners | 100% | 100% | 2.3 min |
| Identifier enumeration | One client walks through record numbers | 100% | 100% | 1.3 min |
| Unauthenticated success | A protected endpoint answers without credentials | 100% | 100% | 1.3 min |
| New endpoint | A route that was never seen before | 100% | 100% | 2.3 min |
| Reawakened endpoint | A forgotten route is in use again | 100% | 100% | 1.3 min |
| Behavioural outlier | One client behaves unlike the others | 70.3% | 86.7% | 5.3 min |
| **All together** | | **82.2%** | **94.0%** | **1.8 min** |

On a normal service there was about **one false alarm a day** (1.09), and one of medium severity or higher every four days. In an outage that spreads, the incident named the right first endpoint in 73% of the runs.

**These figures come from simulated traffic.** They show that the detectors do what they are meant to do, not how they would perform on your API. The perfect scores belong to patterns that the simulator produces very clearly. The [evaluation](docs/evaluation.md) has the method, confidence intervals and the source of every false positive.

## Roadmap

- Notifications by email and chat
- Compare the detectors on recorded traffic of a real API
- Better error detection for services with very little traffic
- Publish the SDKs to PyPI and npm

## Licence

[MIT](LICENSE)
