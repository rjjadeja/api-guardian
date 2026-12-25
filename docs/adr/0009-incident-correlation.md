# ADR 0009: Group detections by service and a 15 minute window

Status: accepted

## Context

One fault raises many detections. Engineers need one story with a beginning.

## Decision

A service has at most one active incident. New detections join it; 15 minutes without activity close it. Only MEDIUM or higher opens an incident, and LOW detections of the previous 15 minutes are attached afterwards. The first degrading endpoint is found by walking back through minute data to the onset of each error or latency detection.

## Consequences

Simple, deterministic and enforced by a unique index. Two unrelated problems at the same time share an incident; the timeline keeps their subjects apart.

## Alternatives considered

Graph based correlation: needs dependency data the platform does not have. Separate incidents per detector family: splits an outage that shows latency first and errors later.
