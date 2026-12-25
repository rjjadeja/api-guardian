# ADR 0013: Verify model output against numbered evidence, with a template fallback

Status: accepted

## Context

A language model can invent facts. Free quotas are small and providers fail. Detection must not depend on it.

## Decision

The model sees only numbered evidence with aliases and must return JSON in which every statement cites evidence. The server checks the schema, the ids and every number. After one retry, or without a provider, a deterministic template report with the same structure is stored and labelled.

## Consequences

The interface can show the evidence beside each statement. Some good answers are rejected because of an unusual number format, which costs a retry or falls back to the template. Verification covers citations and numbers, not the quality of the reasoning, so causes are labelled as likely.

## Alternatives considered

Free text output: cannot be checked. Letting the model query the database: unbounded cost and new risks. Generating reports automatically for each incident: would exhaust the quota.
