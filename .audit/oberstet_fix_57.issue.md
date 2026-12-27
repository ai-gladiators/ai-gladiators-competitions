Issue:    ai-gladiators/ai-gladiators-competitions#57
Title:    v4 arena workload: re-lock single-node-rpc/client-twisted onto the head-is-gold 26.12.2.dev1 closure
URL:      https://github.com/ai-gladiators/ai-gladiators-competitions/issues/57
State:    OPEN at freeze
Author:   @oberstet
Updated:  2026-12-27T19:26:35Z
Comments: 0
Frozen:   2026-12-27T19:27:56Z by `just new-branch`
SHA-256:  4ed7fd0291572a017d1e78f922876e1daf38caca5997dd3e26e3e0afa7e98375 (of everything below the line)

---


## Why

The next arena round (`v4` = head-is-gold, 26.12.2.dev1; metal#561) bakes its `crossbar_env`
off the operator#61 `--require-hashes` fleet lock. The arena workload clients (green2–green10)
clone that env and layer their client venv on top, locked by
`targets/crossbar/single-node-rpc/client-twisted/uv.lock` (confirmed the deployed path:
metal `green_clients.yml` `_client_dir` → `targets/crossbar/single-node-rpc/client-twisted`
when twisted, and v4 is fully twisted).

v4 currently **reuses v3's `workload_sha`** (`c6a5ef2`, merge of #53), whose lock pins:

- **autobahn** → the v3 **fork wheel** `fork_fff1412c_oberstet_autobahn_python_fix_2100_202612150554`
  `autobahn-26.12.1.dev1-cp314-…x86_64.whl` (sha256 `ab907a7d…`)
- **txaio** → the fork wheel `master-202612072205` `txaio-26.12.1.dev1-py3-none-any.whl`

Two problems, both surfaced by the first v4 workload bake (`bake_shared_images 26.12.2`, failed):

1. **The autobahn fork wheel is 404 / deleted.** Nightly GH releases are not immutable; the
   `fork_fff1412c…` release is gone, so the bake's `uv pip install --dry-run --require-hashes`
   step errors `HTTP 404 Not Found` on that URL. (This also means any *v3* rebake off a fresh
   clone is now broken — a separate note for the v3 record, not fixed here.)
2. **Version mismatch even if it were present.** The v4 `crossbar_env` venv has autobahn
   **26.12.2.dev1** (head-is-gold); the reused lock pins **26.12.1.dev1**. The metal
   `autobahn_python_workload` role's no-move check (`uv pip install --dry-run` against the
   shared venv) would reject the downgrade.

Fix: a **v4-specific re-lock** of `single-node-rpc/client-twisted` onto the head-is-gold
26.12.2.dev1 closure — exactly what #49/#53 did for v3, pointed at the new base. **No
`workload.py` change** (cryptosign2 support already landed in #53); this is a pure dependency
re-lock.

## What

Edit **`targets/crossbar/single-node-rpc/client-twisted/`** `pyproject.toml` + regenerate
`uv.lock` so the client closure equals the head-is-gold base:

1. **autobahn** → the head-is-gold wheel (copy the exact URL + hash from the vendored lock,
   `ai-gladiators-operator` `head-is-gold/head-is-gold-26.12.2.dev1.lock`):

   ```
   autobahn[twisted,encryption,serialization] @ https://github.com/crossbario/autobahn-python/releases/download/master-202612270146/autobahn-26.12.2.dev1-cp314-cp314-manylinux_2_24_x86_64.manylinux_2_28_x86_64.whl
   ```
   hash `sha256:3a455dde6a280d246734501287aaebe5ac5f7bfcd753cac61147d7b908c8820a` — the SAME
   wheel the v4 `crossbar_env` installs (RED==GREEN / arena-provenance identity).

2. **txaio** → **released PyPI `txaio==26.12.1`** (head-is-gold uses the released txaio, not a
   fork wheel: `txaio-26.12.1-py3-none-any.whl`, sha256 `3070706c…`). Drop the fork-URL txaio
   dependency; the explicit-URL workaround (#49) is no longer needed now that txaio is on PyPI.

3. **Closure constraint pins** → bump the `constraint-dependencies` (base58, bjdata, cbor2,
   cryptography, idna, numpy, packaging, pyopenssl, qrcode, …) to the **head-is-gold.lock
   versions**, so `uv lock` resolves the shared third-party deps identically to `crossbar_env`.
   The vendored head-is-gold lock is the source of truth — the resolved client closure must be
   a **version-for-version subset** of it (that is what makes the metal no-move check pass).

4. **Regenerate** `uv lock` on asgard1 (CPython 3.14.7, `requires-python == 3.14.*`, same as
   #49), then `uv export` to confirm autobahn/txaio resolve to the URL/version above.

5. **Update the header comments** in `pyproject.toml` (they currently describe the v3 fork
   wheels / `fleet-26.12.1.dev1.lock`) to name the head-is-gold base
   (`head-is-gold-26.12.2.dev1.lock`, autobahn `master-202612270146`, txaio PyPI 26.12.1).

Leave the sibling `single-node/` and `two-node/client-twisted` locks (still v2c-era 26.11.2)
**untouched** — they are not the deployed arena workload path.

## Parity requirement (the gate)

The whole point is a **no-move layered install**: the re-locked client closure installed on
top of the v4 `crossbar_env` (head-is-gold) venv must neither move nor downgrade any already-
installed package. Pre-confirm offline by diffing the new `uv export` against the vendored
`head-is-gold-26.12.2.dev1.lock` (every shared dep at an equal version; autobahn wheel sha256
== `3a455dde…`). The authoritative proof is the metal `bake_shared_images 26.12.2` runtime
`uv pip install --dry-run` no-move check — only the live bake proves it (as it did for v3).

## Downstream (metal, after this lands)

- Set `v4.workload_sha` = this fix's landed merge sha (currently `c6a5ef2`, v3's) in BOTH
  `green_crossbar_env.yml` + `red_crossbar_env.yml` (metal, on fix_561 or a follow-on).
- Re-run `bake_shared_images 26.12.2` → the v4 green workload image; then fill
  `_aaiare_image_snapshots.v4.green` with the bake `@stamp` (post-bake, loud-fail-until-filled).
- Bring green2–green10 up on v4 (`rebake_green_clients v4 <v4 crossbar_env snap>`) + warmup 9/9.

## Caveats

- **autobahn's head-is-gold wheel is itself a nightly GH release** (`master-202612270146`) and
  thus mutable/deletable — the same hazard that 404'd the v3 fork wheel. The sha256 guards a
  *changed* file, not a *deleted* one. Keep a local copy; a self-contained find-links bake
  (vendoring the wheel) is a standing metal follow-on, not this issue.
- **txaio is now released on PyPI** (immutable), so that leg is no longer a fork-wheel hazard.

## Acceptance

- `single-node-rpc/client-twisted/uv.lock` pins autobahn to the head-is-gold wheel
  (`master-202612270146`, 26.12.2.dev1, sha256 `3a455dde…`) and txaio to PyPI `26.12.1`.
- `uv export` resolves the client closure as a version-for-version subset of
  `head-is-gold-26.12.2.dev1.lock` (offline parity check green).
- `uv lock` clean; `pyproject.toml` comments describe the head-is-gold base.
- No `workload.py` change; `single-node/` + `two-node` locks untouched.
- (Downstream, metal) `bake_shared_images 26.12.2` passes the no-move check and produces the
  v4 green workload image.

_Note: This issue was drafted with AI assistance (Claude Code)._

---

## Comments at freeze (0)

