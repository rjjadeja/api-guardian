# Evaluation of the detectors

This file is written by `python -m app.evaluation.run --profile report`. Do not edit the figures by hand.

The production detectors, engine, incident correlation and outlier model run against rollups in memory with a clock that is moved minute by minute. For each seed the platform first learns from 14 days of synthetic history. Then each of the 13 scenarios runs with 30 minutes of normal traffic before and after it, at a random time of the week. The method is fixed in section 19 of [the low level design](architecture/lld.md#19-evaluation-method).

- Date: 2026-12-25
- Seeds: 5000 to 5029. The thresholds were chosen with the seeds 1000 to 1019, which are not part of these figures.
- SHA-256 of `detection/defaults.py`: `d1988c75d369dca30a2820f18030b38790f0eb15dcc818c7c68de8868fbcf2c5`
- Simulator version: 1.0.0

## Results

One episode of a detection is one unit. Intervals are 95 percent Wilson intervals. Time to detection is measured from the start of the label to the evaluation, including 20 seconds of grace.

| Detector | TP | FP | FN | Precision (95 % interval) | Recall (95 % interval) | Median time to detection | 90th percentile |
|---|---|---|---|---|---|---|---|
| `TRAFFIC_SPIKE` | 30 | 9 | 0 | 76.9 % (61.7 to 87.4) | 100.0 % (88.6 to 100.0) | 5.3 min | 6.3 min |
| `TRAFFIC_DROP` | 27 | 1 | 3 | 96.4 % (82.3 to 99.4) | 90.0 % (74.4 to 96.5) | 5.3 min | 6.3 min |
| `ERROR_SPIKE` | 141 | 56 | 9 | 71.6 % (64.9 to 77.4) | 94.0 % (89.0 to 96.8) | 1.3 min | 4.3 min |
| `LATENCY_DRIFT` | 98 | 51 | 22 | 65.8 % (57.8 to 72.9) | 81.7 % (73.8 to 87.6) | 2.3 min | 3.0 min |
| `AUTH_FAILURE_BURST` | 90 | 0 | 0 | 100.0 % (95.9 to 100.0) | 100.0 % (95.9 to 100.0) | 1.3 min | 1.3 min |
| `DESTRUCTIVE_BURST` | 30 | 0 | 0 | 100.0 % (88.6 to 100.0) | 100.0 % (88.6 to 100.0) | 1.3 min | 1.3 min |
| `CROSS_TENANT_ACCESS` | 30 | 0 | 0 | 100.0 % (88.6 to 100.0) | 100.0 % (88.6 to 100.0) | 2.3 min | 4.3 min |
| `ENUMERATION` | 30 | 0 | 0 | 100.0 % (88.6 to 100.0) | 100.0 % (88.6 to 100.0) | 1.3 min | 2.3 min |
| `UNAUTHENTICATED_SUCCESS` | 30 | 0 | 0 | 100.0 % (88.6 to 100.0) | 100.0 % (88.6 to 100.0) | 1.3 min | 2.4 min |
| `NEW_ENDPOINT` | 30 | 0 | 0 | 100.0 % (88.6 to 100.0) | 100.0 % (88.6 to 100.0) | 2.3 min | 3.3 min |
| `QUIET_ENDPOINT` | 30 | 0 | 0 | 100.0 % (88.6 to 100.0) | 100.0 % (88.6 to 100.0) | 1.3 min | 2.3 min |
| `BEHAVIOURAL_OUTLIER` | 26 | 11 | 4 | 70.3 % (54.2 to 82.5) | 86.7 % (70.3 to 94.7) | 5.3 min | 10.8 min |
| **All** | 592 | 128 | 38 | 82.2 % (79.3 to 84.8) | 94.0 % (91.8 to 95.6) | 1.8 min | 5.3 min |

| Other figures | Result |
|---|---|
| Runs | 390 runs over 30 seeds |
| False positives per service day in `normal` | 1.09 (34 in 31.3 days) |
| of these with severity `MEDIUM` or higher | 0.26 (8 in 31.3 days) |
| `slow_dependency_outage` names the right first endpoint | 73.3 % (55.6 to 85.8) |
| `HIGH` or `CRITICAL` detections in `marketing_spike` (must be 0) | 0 |

Results per scenario, over all detectors:

| Scenario | TP | FP | FN |
|---|---|---|---|
| `marketing_spike` | 30 | 2 | 0 |
| `credential_stuffing` | 90 | 1 | 0 |
| `bulk_deletion` | 30 | 3 | 0 |
| `cross_tenant_walk` | 30 | 5 | 0 |
| `id_enumeration` | 30 | 6 | 0 |
| `slow_dependency_outage` | 212 | 12 | 28 |
| `bad_deploy_5xx` | 27 | 3 | 3 |
| `exposed_endpoint` | 30 | 3 | 0 |
| `traffic_loss` | 27 | 3 | 3 |
| `shadow_endpoint` | 30 | 1 | 0 |
| `dormant_endpoint` | 30 | 3 | 0 |
| `odd_client_mix` | 26 | 52 | 4 |
| `normal` | 0 | 34 | 0 |

Where the false positives come from:

| Detector | Scenario | Severity | Count |
|---|---|---|---|
| `ERROR_SPIKE` | `odd_client_mix` | LOW | 49 |
| `LATENCY_DRIFT` | `normal` | LOW | 19 |
| `LATENCY_DRIFT` | `normal` | MEDIUM | 6 |
| `LATENCY_DRIFT` | `slow_dependency_outage` | LOW | 6 |
| `TRAFFIC_SPIKE` | `id_enumeration` | LOW | 6 |
| `BEHAVIOURAL_OUTLIER` | `slow_dependency_outage` | LOW | 5 |
| `ERROR_SPIKE` | `normal` | LOW | 4 |
| `LATENCY_DRIFT` | `cross_tenant_walk` | LOW | 4 |
| `LATENCY_DRIFT` | `dormant_endpoint` | LOW | 3 |
| `BEHAVIOURAL_OUTLIER` | `normal` | LOW | 2 |
| `LATENCY_DRIFT` | `bulk_deletion` | LOW | 2 |
| `LATENCY_DRIFT` | `odd_client_mix` | LOW | 2 |
| `TRAFFIC_SPIKE` | `exposed_endpoint` | LOW | 2 |
| `BEHAVIOURAL_OUTLIER` | `bad_deploy_5xx` | LOW | 1 |
| `BEHAVIOURAL_OUTLIER` | `marketing_spike` | LOW | 1 |
| `BEHAVIOURAL_OUTLIER` | `normal` | MEDIUM | 1 |
| `BEHAVIOURAL_OUTLIER` | `traffic_loss` | LOW | 1 |
| `ERROR_SPIKE` | `bad_deploy_5xx` | LOW | 1 |
| `ERROR_SPIKE` | `marketing_spike` | MEDIUM | 1 |
| `ERROR_SPIKE` | `normal` | MEDIUM | 1 |
| `LATENCY_DRIFT` | `bad_deploy_5xx` | LOW | 1 |
| `LATENCY_DRIFT` | `bulk_deletion` | MEDIUM | 1 |
| `LATENCY_DRIFT` | `credential_stuffing` | LOW | 1 |
| `LATENCY_DRIFT` | `cross_tenant_walk` | MEDIUM | 1 |
| `LATENCY_DRIFT` | `exposed_endpoint` | LOW | 1 |
| `LATENCY_DRIFT` | `odd_client_mix` | MEDIUM | 1 |
| `LATENCY_DRIFT` | `shadow_endpoint` | LOW | 1 |
| `LATENCY_DRIFT` | `slow_dependency_outage` | MEDIUM | 1 |
| `LATENCY_DRIFT` | `traffic_loss` | LOW | 1 |
| `TRAFFIC_DROP` | `traffic_loss` | MEDIUM | 1 |
| `TRAFFIC_SPIKE` | `normal` | LOW | 1 |

## Weak points

- `TRAFFIC_SPIKE`: precision 76.9 %
- `ERROR_SPIKE`: precision 71.6 %
- `LATENCY_DRIFT`: precision 65.8 %
- `LATENCY_DRIFT`: recall 81.7 %
- `BEHAVIOURAL_OUTLIER`: precision 70.3 %
- `BEHAVIOURAL_OUTLIER`: recall 86.7 %

## Limits of these figures

- The traffic is synthetic, and the same team wrote the generator and the detectors. Results on real traffic will differ, and will probably be worse.
- Separate seeds protect against tuning to the published runs. They do not protect against a simulator that is easier than reality.
- Each run contains one scenario. Overlapping problems are not measured.
- The confidence intervals describe the variation between runs of this simulator, nothing else.

## Report runs

A change of a threshold, a detector or a scenario because of a report uses up its seeds. The next report then takes the next block of 30.

| Date | Seeds | Defaults | Simulator | Precision | Recall | Note |
|---|---|---|---|---|---|---|
<!-- runs -->
| 2026-12-25 | 5000 to 5029 | `d1988c75d369` | 1.0.0 | 82.2 % (79.3 to 84.8) | 94.0 % (91.8 to 95.6) | first report |
<!-- /runs -->

## Limits for continuous integration

The job `python -m app.evaluation.run --profile ci` uses the seeds 9000 to 9004 and fails when a detector falls below these values. They are five percentage points below the results of the commit that wrote them.

<!-- gate -->
```json
{
  "TRAFFIC_SPIKE": {
    "precision": 0.664,
    "recall": 0.95
  },
  "TRAFFIC_DROP": {
    "precision": 0.95,
    "recall": 0.75
  },
  "ERROR_SPIKE": {
    "precision": 0.607,
    "recall": 0.87
  },
  "LATENCY_DRIFT": {
    "precision": 0.646,
    "recall": 0.75
  },
  "AUTH_FAILURE_BURST": {
    "precision": 0.95,
    "recall": 0.95
  },
  "DESTRUCTIVE_BURST": {
    "precision": 0.95,
    "recall": 0.95
  },
  "CROSS_TENANT_ACCESS": {
    "precision": 0.95,
    "recall": 0.95
  },
  "ENUMERATION": {
    "precision": 0.95,
    "recall": 0.95
  },
  "UNAUTHENTICATED_SUCCESS": {
    "precision": 0.95,
    "recall": 0.95
  },
  "NEW_ENDPOINT": {
    "precision": 0.95,
    "recall": 0.95
  },
  "QUIET_ENDPOINT": {
    "precision": 0.95,
    "recall": 0.95
  },
  "BEHAVIOURAL_OUTLIER": {
    "precision": 0.664,
    "recall": 0.95
  }
}
```
<!-- /gate -->
