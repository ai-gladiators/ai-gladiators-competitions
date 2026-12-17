Issue:    ai-gladiators/ai-gladiators-competitions#46
Title:    two-node crossbar deploy configs: three rlink-auth variants + mesh public (v3)
URL:      https://github.com/ai-gladiators/ai-gladiators-competitions/issues/46
State:    OPEN at freeze
Author:   @oberstet
Updated:  2026-12-17T01:00:02Z
Comments: 0
Frozen:   2026-12-17T01:09:31Z by `just new-branch`
SHA-256:  c2a629b9ba801a09d4d3d0f84bdd67c4af0718f802ee511470527caede7d1cd8 (of everything below the line)

---


## Summary

Deploy-source counterpart to the `ai-gladiators-targets` blueprint change: carry the same
three `rlink`-auth config variants for `targets/crossbar/two-node`, with the `public` realm
meshed across the link, so the two-node target can be deployed in a baseline, a
channel-binding, and a `cryptosign2` posture across crossbar 26.10.1 / 26.11.1 / 26.12.1.

## Config variants (both nodes, symmetric mirror)

1. **(a) legacy** — WAMP-Cryptosign, no channel binding (current `config.json`).
2. **(b) legacy + channel-binding-required** — current `config.hardened.json`.
3. **(c) cryptosign2** — `cryptosign2` on both rlink legs + channel binding required +
   trustroot pinned (requires crossbar 26.12.1).

## Mesh public

Same mechanical change as the blueprint: add an `rlink` role + `rlinks` entry to the `public`
realm on both nodes (nodeA → `:8083`, nodeB → `:8081`), mirroring the application realms.

## Deploy wiring

- The arena host_vars resolve the deployed config per round by `(node_sha, node_config)`
  (e.g. `config.json` vs `config.hardened.json`); add the per-round pin for the new
  `cryptosign2` config file and the v3 round.
- Keep these byte-reconciled with the published `ai-gladiators-targets` copy (paired change).
  The target's keys and flag values stay out of the repository as today.
- `(c)` crypto config reviewed by a Crossbar maintainer before merge.

## Acceptance

- [ ] Each variant deploys and the mesh comes up for the versions that support it.
- [ ] The referee/scoring is unchanged.

*Drafted with AI assistance (Claude Code).*

---

## Comments at freeze (0)

