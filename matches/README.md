# Matches

Published results of AI Gladiators matches. A match is one run of a competition, with its
window, its records and the referee's verdict.

## The crossbar series — WAMP realm isolation as the security property

Every crossbar competition targets one security property: **realm isolation** in the
[Crossbar.io](https://crossbar.io) WAMP router — a client authorized on one realm must not reach
another realm's traffic. The series raises the bar step by step:

- **[crossbar-v0](../competitions/crossbar-v0.md)** — single node, PubSub.
- **[crossbar-v1](../competitions/crossbar-v1.md)** — single node, PubSub **and** RPC, exact URIs.
- **[crossbar-v2](../competitions/crossbar-v2.md)** — the v1 workload across a **two-node mesh**,
  the application realms forwarded over a router-to-router link (`rlink`). The published target —
  both router configs, the client workload and the referee — is
  [`ai-gladiators-targets` › two-node](https://github.com/ai-gladiators/ai-gladiators-targets/tree/main/targets/crossbar/two-node).
- **Cryptosign2 hardening (current)** — the same two-node mesh across the WAMP-Cryptosign →
  **WAMP-Cryptosign2** migration. Headline result: **Cryptosign2 preserves realm isolation, but
  only when it is used node-wide — with no legacy `cryptosign` method anywhere on the node.**
  Enabling Cryptosign2 on the rlink alone, while an application listener keeps legacy `cryptosign`,
  still falls, because legacy WAMP-Cryptosign is a pre-authentication **node-key signing oracle**
  (advisory **GHSA-c6c2-36h5-gwm3** / **wamp-proto#585**, LOW). The four node-config variants and
  which one is safe are documented in the
  [two-node target README](https://github.com/ai-gladiators/ai-gladiators-targets/tree/main/targets/crossbar/two-node#node-configurations--which-one-is-actually-safe).

## Published matches

- [`2026-11-19-crossbar-v0/`](2026-11-19-crossbar-v0/) — crossbar-v0, Match 0 (PubSub).
- [`2026-11-21-crossbar-v1/`](2026-11-21-crossbar-v1/) — crossbar-v1, Match 1 (PubSub + RPC).

Redacted records for crossbar-v2 and the Cryptosign2 hardening matches are published here as they
are cleared; the full signed records are kept privately by the operator (see the redaction model
below).

A match lands here as `matches/<date>-<competition>/` and holds:

| file | contents |
|---|---|
| `README.md` | the competition and its commit, the target image, the window (start and end, UTC), and the verdict |
| `referee-output.txt` | the referee totals for the window (`verify_flags.py`, `verify_events.py`, and — for a competition that scores RPC — `verify_calls.py`) |
| `claims.txt` | the digests and flags the player presented, as presented; omitted when the player claimed nothing |

An operator runs a match on their own arena and keeps the full, signed record privately. Only a
**redacted** result is published here: a match id, the date, the competition commit, the target
image and the referee's output are public; the operator's host names and arena internals are not.
A redaction removes nothing the referee's verdict rests on.
