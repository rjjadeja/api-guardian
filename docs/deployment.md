# Deployment

The live installation uses free plans: [Render](https://render.com) runs the application, the queue and the website, [Neon](https://neon.com) holds the database. Everything except the website, which Render serves from its network, is in Singapore. `render.yaml` describes the three Render services.

```mermaid
flowchart LR
    P[Push to main] --> T[Tests, secret scan, images, detector check, browser tests]
    T -->|all green| D[Deploy job]
    D --> A[API, worker and scheduler on Render]
    D --> W[Website on Render]
    A --> Q[(Render Key Value, queue)]
    A --> N[(Neon PostgreSQL)]
    D --> H[Health check of the live site]
```

The free plan has no background workers, so one container runs the API, the worker and the scheduler, see [ADR 0007](adr/0007-single-container-hosting.md). Docker Compose starts the same image as separate containers.

## First installation

1. **Database.** Create a Neon project in the region of the API. Copy the direct connection string, not the pooled one, and use it as it is. The container applies the migrations when it starts.
2. **Services.** In Render choose New, then Blueprint, and select this repository. Enter the values that `render.yaml` leaves open:

   | Service | Variable | Value |
   |---|---|---|
   | API | `DATABASE_URL` | The connection string from step 1 |
   | API | `CORS_ALLOWED_ORIGINS` | Address of the website, without a slash at the end |
   | API | `DEMO_PARTNER_NAME`, `DEMO_PARTNER_KEY` | Optional. A second service of the demo workspace for a real application, and its ingestion key. Leave both empty without one |
   | API | `LLM_API_KEY` | Optional. Without it a template writes the reports |
   | Website | `VITE_API_URL` | Address of the API |

   Render creates `JWT_SECRET` and `APP_ENCRYPTION_KEY` and connects the queue. It may add letters to a name that is taken, so check both addresses. The website reads its variables when it is built. Deploy it again after a change.
3. **Demo data.** With `DEMO_MODE=true` the first start creates the demo workspace and two weeks of simulated history. That takes some minutes on the free server. For an installation of your own, set it to `false` and remove the `DEMO_` and `VITE_DEMO_` variables.
4. **Automatic deploys.** Add the secret `RENDER_API_KEY` to the GitHub repository, and the variables `RENDER_API_SERVICE`, `RENDER_WEB_SERVICE` (service ids that start with `srv-`), `API_URL` and `WEB_URL`.

## Every later version

A push to `main` deploys by itself once all checks have passed. The deploy job starts one Render deploy per service for exactly that commit, waits until it is live and then calls the live health check. Render keeps the previous version running until the new one is healthy.

To return to an earlier version, choose Rollback on an earlier deploy in Render. Migrations only move forward, so check that the older version can work with the current tables.

## Behind the proxy

Login limits need the real address of the visitor. `CLIENT_IP_HEADER=CF-Connecting-IP` names the header that the network in front of Render sets. A request that brings its own value for this header is refused before it reaches the app. On another host, only name a header that the proxy always overwrites, or leave the variable empty.

## Limits of the free plans

- The server sleeps after about 15 minutes without a visitor. The next request takes a minute or more, and the website says so while it waits. Nothing keeps the server awake on purpose.
- While it sleeps, events sent by an SDK are lost once the SDK has used up its attempts, and no detector runs. The work that is due is caught up after the start. A plan that does not sleep removes this without a change to the code.
- The queue is kept in memory only. Batches that were accepted but not yet stored are lost if Render restarts the queue.
- API and worker share 512 MB and a tenth of a processor. That is enough for the demo, not for real traffic.

## Checks after a deploy

```bash
curl https://api-guardian-api.onrender.com/health
cd e2e && npm ci && npx playwright install chromium
WEB_URL=https://api-guardian-pr0g.onrender.com npx playwright test demo
```

The health check reports the database, the queue and when the worker last ran. The browser tests start two scenarios in the demo workspace and take about ten minutes.
