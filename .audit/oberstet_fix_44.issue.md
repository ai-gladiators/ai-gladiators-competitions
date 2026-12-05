Issue:    ai-gladiators/ai-gladiators-competitions#44
Title:    crossbar single-node-rpc: re-lock the v2c workload clients onto the v26.11.1 crossbar_env closure (the metal follow-on fix_39 deferred)
URL:      https://github.com/ai-gladiators/ai-gladiators-competitions/issues/44
State:    OPEN at freeze
Author:   @oberstet
Updated:  2026-12-05T02:23:54Z
Comments: 0
Frozen:   2026-12-05T02:24:43Z by `just new-branch`
SHA-256:  b2264149ce164ef13604419a6d93faea51eb4cc7bf7d0fe858bc45e48218dfb5 (of everything below the line)

---


## Problem

The hardened (crossbar-v2c) workload image refuses to bake: the anonymous
client's `uv.lock` still carries the **v2b closure**, which moves packages the
shared crossbar_env level (crossbar v26.11.1 / autobahn 26.11.2) already
approved. A workload may add packages, not move the ones the level below pins,
so the `autobahn_python_workload` bake guard refuses it.

This is the v2c counterpart of the v2b re-lock done in #39 (`8af6e54`: the client
locks re-resolved onto the v26.10.1 closure so they "install nothing, move
nothing"). It was never carried forward to the v26.11.1 round. Both v2c client
`pyproject.toml` files say so in their own comments:

- `targets/crossbar/single-node-rpc/client/pyproject.toml`
  (anon/asyncio → image qualifier `green`): still the v2b file —
  `autobahn[asyncio,…]==26.10.2`, and a `constraint-dependencies` block pinned to
  *"crossbar_env's concrete closure (crossbar v26.10.1 / autobahn 26.10.2) …
  Regenerate from the level's freeze when crossbar_env is bumped."* It was not
  regenerated.
- `targets/crossbar/single-node-rpc/client-twisted/pyproject.toml`
  (cryptosign/twisted → qualifier `green_cs`): `autobahn[twisted,…]==26.11.2` is
  correct, but it has **no** `constraint-dependencies` yet, and its comment
  flags exactly this: *"this lock is NOT yet constrained to a shared-level
  closure … once its freeze exists, add constraint-dependencies pinning this
  lock to that closure and regenerate, so the hardened workload image refuses a
  lock that moves any package of the shared level."*

The v2c crossbar_env freeze now exists (it bakes on heimdal1 from crossbar
v26.11.1, `oberstet/crossbar@95b338b1`), so that deferred follow-on is now due.

## Evidence

From the v2c bake (`just bake_shared_images 26.11.1`, metal#512), the bake guard
`AUTOBAHN_PYTHON_WORKLOAD | BAKE | Refuse a lock that moves the level below`
rejected the anon client. The image bakes autobahn 26.11.2; the lock pins
26.10.2. The packages the lock would move **down** from what the level below
approved (the authoritative v2c freeze, as the guard reported it):

| package          | level below (v2c) | the stale lock (v2b) |
|------------------|-------------------|----------------------|
| autobahn         | 26.11.2           | 26.10.2              |
| txaio            | 26.11.1           | 26.6.1               |
| attrs            | 26.1.0            | 25.4.0               |
| service-identity | 26.1.0            | 24.2.0               |
| cbor2            | 6.2.1             | 6.1.5                |
| cffi             | 2.1.1             | 2.0.0                |
| numpy            | 2.5.4             | 2.3.5                |
| msgpack          | 1.2.4             | 1.1.2                |
| ujson            | 6.1.0             | 5.11.0               |
| pynacl           | 1.6.2             | 1.6.1                |
| ecdsa            | 0.19.2            | 0.19.1               |
| idna             | 3.20              | 2.5                  |
| pyasn1           | 0.6.5            | 0.6.1                |
| pycparser        | 3.12              | 2.23                 |

(Confirmed at the source: `client/pyproject.toml` and `client/uv.lock` @
`0c7ded60` carry the v26.10.1 pins verbatim; `client-twisted/uv.lock`'s
top-level autobahn is already 26.11.2 but its transitive deps are unconstrained.)

## Fix

Re-lock **both** v2c client directories onto the v26.11.1 crossbar_env closure
— the single authoritative freeze is the baked level's venv
(`uv pip freeze` of `/opt/crossbar/venv` on the v2c crossbar_env image, or
equivalently crossbar `v26.11.1`'s own `uv.lock`), not a hand-typed list:

1. `targets/crossbar/single-node-rpc/client/pyproject.toml`
   - bump the top-level dep `autobahn[asyncio,encryption,serialization]==26.10.2`
     → `==26.11.2`
   - replace the whole `constraint-dependencies` block with the v26.11.1 freeze
   - refresh the comment to name crossbar v26.11.1 / autobahn 26.11.2
   - `uv lock` → regenerate `client/uv.lock`
2. `targets/crossbar/single-node-rpc/client-twisted/pyproject.toml`
   - add a `constraint-dependencies` block with the same v26.11.1 freeze
     (top-level autobahn already 26.11.2)
   - replace the "NOT yet constrained" NB comment with the now-constrained note
   - `uv lock` → regenerate `client-twisted/uv.lock`
3. `just check` must pass (it refuses a stale lock).

Each regenerated lock must install nothing and move nothing on crossbar_env's
shared venv — the same acceptance #39 held for v2b. Note the asyncio vs twisted
split is deliberate: the anon `client` stays asyncio, `client-twisted` is the
cryptosign variant (tls-exporter on TLS 1.3), per `targets/crossbar/HARDENING.md`.

## After landing (metal, not this repo)

Point the v2c workload at the re-locked commit:
`static/inventory/.../green_crossbar_env.yml` → `_aaiare_crossbar_rounds.v2c.workload_sha`
= the new competitions SHA (leave `node_sha: 0c7ded60` — `config.hardened.json`
is unaffected; this simply un-unifies node vs workload for v2c, as v2b already
is). Then re-run `just bake_shared_images 26.11.1` — both `green` and `green_cs`
levels bake.

## Acceptance

- `just check` passes with both regenerated locks.
- The v2c workload image bakes both qualifiers (`green`, `green_cs`): each lock
  installs nothing and moves nothing on the v26.11.1 crossbar_env venv.
- No package version in either lock differs from the baked crossbar_env closure.

## Depends on / refs

#39 (the v2b re-lock precedent), #41 (the v2c merge that carried
`config.hardened.json` + `client-twisted` but inherited the v2b anon lock),
`targets/crossbar/HARDENING.md`. Unblocks metal#512 (`bake_shared_images`
26.11.1 / v2c) and metal#494 (the v2c cohort).

*Drafted with AI assistance (Claude Code).*

---

## Comments at freeze (0)

