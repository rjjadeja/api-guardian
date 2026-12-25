# ADR 0005: Isolation Forest as a complement to explicit rules

Status: accepted

## Context

Some misuse is unusual only as a combination of features. Labelled real incidents do not exist.

## Decision

One Isolation Forest per service on eight features per client and 5 minute window, retrained every six hours without incident windows. Scores are normalised with training quantiles, two consecutive windows are required, and severity is at most MEDIUM. If an explicit rule fires for the same client, no separate outlier detection is raised.

## Consequences

Works without labels and in little memory. Features that never vary in training cannot raise the score, so single feature abuse stays the job of explicit rules. The normalised threshold has the same meaning for every service.

## Alternatives considered

Local Outlier Factor: must keep the training data for scoring. Autoencoder: heavy for 512 MB. The contamination parameter as threshold: forces a fixed share of alerts.
