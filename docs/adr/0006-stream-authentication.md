# ADR 0006: Read Server Sent Events with fetch and a bearer header

Status: accepted

## Context

The browser EventSource interface cannot send headers. A token in the URL ends up in proxy logs and history. Third party cookies are unreliable, because site and API are on different free domains.

## Decision

The dashboard reads the stream with fetch and sends the normal Authorization header. The server closes the stream when the access token expires, and the client reconnects with a new one and Last-Event-ID.

## Consequences

One authentication mechanism for the whole API, easy to test with curl. The client implements reconnecting and parsing itself, about a hundred lines or a small library.

## Alternatives considered

One time ticket in the query string: safe if short lived, but needs state and an extra request at every reconnect. Cookie: blocked across sites. WebSocket: two way transport that is not needed.
