# Test report

Figures from GitHub Actions, 25 December 2026. Every push runs all of these again, and the run shows the current numbers.

| Suite | Tests | Result |
|---|---|---|
| Backend: unit, integration with PostgreSQL and Redis, demo | 396 | All pass |
| Simulator | 51 | All pass |
| Python SDK | 114 | All pass |
| Node.js SDK | 58 | All pass |
| Dashboard, components and logic | 53 | All pass |
| Browser, whole application | 4 | All pass |

Backend coverage: **97% of lines**. The pipeline also runs all detectors on simulated traffic and fails when one becomes less accurate, see the [evaluation](../evaluation.md).

## What must never go wrong

| Situation | Where |
|---|---|
| The same batch twice, or twenty senders at once, counts every event once | `test_exactly_once.py` |
| A worker that is killed in the middle of a batch loses and repeats nothing | `test_exactly_once.py` |
| One workspace cannot see anything of another, also not over the live stream | `test_services.py`, `test_stream.py` |
| An application that uses an SDK is not slowed down or changed when API Guardian is away, slow or broken | `test_host_unaffected.py`, `host.test.js` |
| Bodies, tokens, query strings and raw identifiers never leave the application | `test_privacy.py`, `privacy.test.js` |
| A report never cites evidence or numbers that do not exist | `test_reports.py`, `test_model_reports.py` |

## Other areas

| Area | Where |
|---|---|
| Limits of the ingestion: size, compression bombs, wrong events, unknown and revoked keys | `test_ingestion.py` |
| Each detector around its threshold | `test_detectors.py` |
| Incidents: joining, first endpoint in trouble, closing, late events | `test_incidents.py`, `test_detections.py` |
| False positives raise the threshold, the change can be undone and it ends by itself | `test_detections.py` |
| The evaluation and the application calculate the same figures | `test_parity.py` |
| Retention, daily partitions and the limit of the storage | `test_maintenance.py` |
| Sign in, roles, stolen refresh tokens, limits | `test_accounts.py` |
| Every scenario of the demo raises the detection it announces | `test_demo.py` |
| Answers match `openapi.yaml` | the shared test client |
| Both SDKs create the same hashes | `sdk/test-vectors` |

## In the browser

Playwright drives the containers of `docker compose`:

1. A new workspace creates a service and a key, and receives its first event.
2. A bulk deletion is flagged and marked as a false positive.
3. An outage becomes an incident with a timeline and a report.
4. The demo shows endpoints and recommended limits.

## On the live site

Checked on 25 December 2026:

| Scenario | Result |
|---|---|
| Bulk deletion | Flagged as critical 92 seconds after it began, with an incident. Marking it as a false positive closed the incident and raised the threshold from 10 to 12.5 |
| Slow dependency and outage | All eight expected findings were flagged and joined one incident. It named the endpoint where the scenario begins. The language model wrote the report, and the checks accepted it |
| Real traffic of [Track Relay](https://github.com/rjjadeja/track-relay) through the Node.js SDK | Arrived within seconds as a second service of the demo |
| 30 wrong logins at once, each with a different made up client address | At most 10 were answered, the rest refused |

## Known gaps

- All figures about accuracy come from simulated traffic.
- Browser tests run in Chromium only.
- There is no load test. The free server has a tenth of a processor, so its speed says little about the application.
- The language model is replaced by a stub in the automatic tests. Its real answers were only checked by hand.
