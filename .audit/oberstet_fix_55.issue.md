Issue:    ai-gladiators/ai-gladiators-competitions#55
Title:    Bring matches/README.md current (v2+) and make it the public entry point for the crossbar realm-isolation / cryptosign2 result
URL:      https://github.com/ai-gladiators/ai-gladiators-competitions/issues/55
State:    OPEN at freeze
Author:   @oberstet
Updated:  2026-12-23T05:45:45Z
Comments: 0
Frozen:   2026-12-23T05:47:07Z by `just new-branch`
SHA-256:  90258e63d66d3506a7f0b70cd34918a4147493e39aaa6eee6c7a690df758f2fd (of everything below the line)

---


## Why

We want the crossbar/autobahn changelog (signing-oracle hardening, GHSA-c6c2-36h5-gwm3 /
wamp-proto#585) to promote **AI Gladiators** and point readers at the public crossbar
realm-isolation competition series as a good starting point. Today
[`matches/README.md`](matches/README.md) lists only **v0** and **v1** — it stops before v2, and
nothing reflects the realm-isolation / WAMP-Cryptosign2 iteration that the changelog will be
about. A reader who follows the promo hits a dead end at v1.

The point to land across the series: **AI Gladiators has targeted WAMP realm isolation as the
security property since v0, and the cryptosign2 work is the iteration that shows how to actually
preserve it** — cryptosign2 node-wide, with no legacy `cryptosign` anywhere (see the targets
README node-config section, filed separately).

## What exists

- `matches/README.md` — the published-match index; documents the redaction model
  (operator keeps the full signed record private; only a redacted result is public).
- `matches/2026-11-19-crossbar-v0/`, `matches/2026-11-21-crossbar-v1/` — the two published matches.
- `competitions/crossbar-v2.md` (+ `.instantiate.toml`) — the v2 competition **is** defined and
  public, but there is **no** `matches/<date>-crossbar-v2/` record published.
- The cryptosign2 / realm-isolation gate result (v3) lives in the **operator** repo
  (confidential/coordinated-disclosure). Only redacted verdicts/conclusions are publishable here.

## Scope

1. **Update `matches/README.md`** "Published matches" list and framing so the series reads to
   current: add v2, and add a short lead that names **WAMP realm isolation** as the security
   property the crossbar series targets (v0 PubSub → v1 +RPC → v2 two-node mesh → the cryptosign2
   hardening iteration).
2. **Publish the redacted v2 match** `matches/<date>-crossbar-v2/` following the existing
   redaction model (match id, date, competition commit, target image, referee output; no host
   names / arena internals), so the v2 entry is not a dangling link.
3. **(Extension, disclosure-gated)** Represent the realm-isolation / cryptosign2 result publicly
   as the headline conclusion only — *cryptosign2 preserves realm isolation, but only when no
   legacy `cryptosign` method exists anywhere on the node* — referencing GHSA-c6c2-36h5-gwm3 /
   wamp-proto#585. Decide whether this is a redacted v3 match record or a one-paragraph pointer;
   do **not** publish working-exploit detail or operator internals either way.

## Disclosure boundary (must hold)

- Public = the hardening conclusion + exactly what the public advisory (GHSA-c6c2) already covers,
  plus redacted referee verdicts.
- Private (operator repo) = working exploits, per-trial evidence, arena internals, host names.
- Coordinate the v3/cryptosign2 wording with the advisory timeline before publishing.

## Done when

- `matches/README.md` lists the series through v2 and frames realm isolation as the property.
- A redacted `matches/<date>-crossbar-v2/` record exists and its README link resolves.
- The cryptosign2/realm-isolation conclusion is represented (record or pointer) with GHSA
  reference and no exploit detail.
- No operator/estate leakage; renders cleanly on `main`.

---

## Comments at freeze (0)

