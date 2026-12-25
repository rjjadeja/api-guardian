# ADR 0012: Compute the enumeration signal inside the SDK

Status: accepted

## Context

Detecting a client that walks through identifiers needs information about identifiers, but raw paths and identifiers must not leave the customer's application.

## Decision

The SDK sends the route template, a keyed hash of the last path parameter, and a flag that says whether a numeric identifier was within 10 of the previous one for the same client and route. The comparison uses a small in-memory map. Client and owner identifiers are hashed by default with a salt that the customer can set.

## Consequences

Distinct resources and a sequential score can be computed without knowing any identifier. The default salt is derived from the full ingestion key, which the platform never stores, so a copy of the database is not enough to test guesses. The hash is still a pseudonym, not anonymous: someone who knows the salt or the key can test guesses. Replacing the key changes the pseudonyms unless a private salt is configured. The flag is less precise when a host runs many processes.

## Alternatives considered

Sending raw identifiers: breaks the privacy promise. Sending the numeric difference: reveals more than needed. Using only the share of 404 responses: misses enumeration of existing records.
