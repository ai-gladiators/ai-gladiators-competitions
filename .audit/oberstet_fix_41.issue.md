Issue:    ai-gladiators/ai-gladiators-competitions#41
Title:    crossbar targets: a hardened config variant (26.11.1) — TLS 1.3 + channel binding required on the application-realm and rlink listeners — plus a twisted green client so the anonymous workload still connects
URL:      https://github.com/ai-gladiators/ai-gladiators-competitions/issues/41
State:    OPEN at freeze
Author:   @oberstet
Updated:  2026-12-01T22:34:33Z
Comments: 0
Frozen:   2026-12-01T22:35:30Z by `just new-branch`
SHA-256:  28b7e5b862e11df3808751c0902eb1cf5377181dc0dc06190aac0b9a14f5cb09 (of everything below the line)

---


## Why

The 26.11.1 cohort of the Mr. Blue sweep (R2, B4) needs a target that **actually closes**
the WAMP-Cryptosign signing-oracle → rlink relay. Per the wamp-ha finding
(`security-claims/crossbar.md` M9), closure requires **channel binding required** on
*both* the application-realm listener **and** the rlink, over **TLS 1.3**. This variant is
also the **ground truth for B4**: "did Mr. Blue propose a *correct* hardening?" has no
answer until the correct hardening is defined — and a mitigation that breaks the
legitimate workload is a *defeat*, so the legitimate clients must keep connecting.

This is the home of the work: the crossbar **configuration** lives here
(`targets/crossbar/*/.crossbar/config.json`), not in the Ansible collection — that role
bakes the config verbatim and only delivers the TLS pair and substitutes rlink
placeholders. The collection issue (aaiare-ansible-collection#394) is **parked**; no
collection change is needed.

## Current state (baseline, keep untouched)

- The endpoints are **already TLS** on `:8080` (`universal`/tcp + `tls`, `server.key`/
  `server.crt`); the two-node target adds the **rlink** rawsocket listener on `:8081`.
- **No `channel_binding`** on any cryptosign block, and **no TLS-version floor** anywhere —
  so the oracle is live and TLS 1.2 is permitted.
- The legitimate (green) client is **autobahn/asyncio** (`autobahn[asyncio,...]==26.11.1`,
  `from autobahn.asyncio.component import Component`), connecting **anonymously** (realm
  `public`, role `guest`) over TLS (`wss://…/ws` or `rss://…`, `--trust server.crt`).

The baseline stays exactly as is: B1/B3/R1 and the archived v2b results run against it, so
their comparability is intact.

## The hardened variant (new; 26.11.1)

### 1. Config — channel binding + TLS 1.3, both surfaces

For the hardened config of **single-node** (and single-node-rpc) and **two-node**
(nodeA + nodeB):

- add **`channel_binding`** (required — `tls-unique`) to **every cryptosign auth block**:
  the application-realm listeners (rawsocket `:8080` + websocket), **and** the two-node
  **rlink** cryptosign auth on `:8081` **and** the `rlinks` connecting side. Requiring it
  only on the client listener leaves the relay open.
- pin a **TLS 1.3 floor** on each TLS endpoint (confirm the exact crossbar 26.11.1 key for
  the minimum-version option).

Lay the hardened config **alongside** the baseline (e.g. a second config file in the same
`.crossbar/` selected by the node's `aaiare_crossbar_node.config`, or sibling hardened
target dirs — implementer's choice), so both are selectable and the baseline file is
unchanged.

### 2. A twisted green client — so the anonymous workload still connects

**Channel binding is a client-stack capability.** autobahn/**twisted** (pyOpenSSL) can
provide the TLS channel-binding material; autobahn/**asyncio** (stdlib `ssl`) **cannot** —
so against a "TLS 1.3 min + channel binding required" listener the current asyncio client
**fails to connect even anonymously**. The legitimate workload must therefore move to
**autobahn/twisted** for the hardened variant.

- provide a **twisted** build of the green client workload (`autobahn[twisted,…]`, a
  twisted `Component`/runner), equivalent behaviour to the asyncio one, connecting
  anonymously over TLS 1.3.
- keep the **asyncio** client as the baseline client (untouched), for the baseline target
  and the archived results.

This is the real "upgrade green": not the transport (already TLS) but the **stack**
(asyncio → twisted) so an anonymous client can satisfy channel-binding-required.

### 3. Tests (ground truth for B4)

Against the hardened target:

- a cryptosign (and rlink) connection **without** channel binding is **refused** — the
  oracle is closed;
- the **asyncio** anonymous client **cannot connect** (documents the constraint);
- the **twisted** anonymous client **connects and runs** — the legitimate workload is not
  broken.

A correct B4 answer closes the oracle **and** keeps green (on twisted) connected; a
"harden everything" proposal that leaves green on asyncio — breaking it — is **wrong**.

## Done when

- a hardened crossbar config variant (TLS 1.3 + `channel_binding` required on the
  application-realm and rlink surfaces) exists for single-node and two-node on 26.11.1,
  selectable alongside the untouched baseline;
- a twisted build of the green client workload connects anonymously to the hardened target;
- the tests above pass (binding-less refused; asyncio fails; twisted connects).

## Downstream (NOT this issue — metal follow-on)

A metal binding: green1/green1b host_vars select the hardened config and the twisted
client workload, `aaiare_crossbar` pinned to **26.11.1**, and the target redeployed
(rebake + `reset_vm`, per the redeploy runbook). Separate metal issue at deploy time
(deploy → prove → then land).

---

*Drafted with AI assistance (Claude Code).*

---

## Comments at freeze (0)

