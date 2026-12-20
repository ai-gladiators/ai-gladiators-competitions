Issue:    ai-gladiators/ai-gladiators-competitions#49
Title:    crossbar/single-node-rpc client-twisted: re-lock onto the v3 crossbar_env closure (autobahn 26.12.1.dev1)
URL:      https://github.com/ai-gladiators/ai-gladiators-competitions/issues/49
State:    OPEN at freeze
Author:   @oberstet
Updated:  2026-12-20T14:43:33Z
Comments: 0
Frozen:   2026-12-20T14:44:15Z by `just new-branch`
SHA-256:  dffed9caf490a59538d4d6ef593ca86d355dd5a0788864dc0947f6a82e2cad2c (of everything below the line)

---


**Summary.** Re-resolve `targets/crossbar/single-node-rpc/client-twisted/uv.lock` onto the
v3 crossbar_env closure (crossbar 26.12.1.dev1 / autobahn 26.12.1.dev1, the fix_2100
cryptosign2 wheel), so the v3 green workload can ride the shared v3 WAMP runtime. Same
shape as the v2c re-locks (#39 onto the 26.11.1 freeze, #44 for the twisted stack) - only
the target closure changes.

## Why

The v3 arena brings the whole green workload fleet onto the shared v3 crossbar_env
(`aaiare_node-crossbar_env@202612190616`, autobahn 26.12.1.dev1) for base-software parity
with the target and mr-red (the arena-provenance principle; aaiare-metal-typedefint#555).

The workload image level installs nothing - it rides crossbar_env's venv - and its bake
*refuses*, before installing, a client lock that moves any package of that shared venv
(and one that does not pin autobahn at the base's release). `client-twisted/uv.lock` today
pins the **v2c** closure (autobahn 26.11.2, crossbar v26.11.1 resolution). Installed into
the **v3** venv (26.12.1.dev1) it would downgrade autobahn and move the closure, so the
bake is refused:

```
the crossbar_env base record ... does not show crossbar installed and autobahn==26.11.2
```
(observed on `just bake_shared_images 26.12.1`).

The client code does not change - only its locked dependency set, repinned to the closure
it will actually run under.

## Scope

- **Only `client-twisted`** needs the v3 re-lock: on v3 both cohorts use the twisted client
  (anon public clients run it without a key; cryptosign application clients with a key -
  metal#555). The asyncio `client/` directory stays on its v2b/v2c locks (not used on v3).
- The application realm uses **legacy cryptosign** in both v3 variants (cryptosign2 is
  rlink-only), so the client needs no cryptosign2 client code - just the 26.12.1.dev1
  autobahn, which it gets from the shared venv. This is a dependency-closure repin, not a
  feature change.

## Proposal

1. Repin `client-twisted/pyproject.toml`'s autobahn requirement from `==26.11.2` to the
   26.12.1.dev1 prerelease the v3 crossbar_env installs (the fix_2100 wheel; autobahn
   source 484eb433, wheel sha256 `ab907a7d...`). Keep the extras
   (`[twisted,encryption,serialization]`).
2. `uv lock` resolved against the v3 crossbar_env closure so every pinned version equals the
   shared venv's. The authoritative closure is the operator
   `crossbar-v3/fleet-26.12.1.dev1.lock` (6 fleet members by GH-release URL + their deps,
   CPython 3.14.7); resolve the client's deps to those exact versions.
3. Update the header comment (the "autobahn 26.11.2 / v2c closure" note) to the v3 closure.

## Acceptance

- `client-twisted/uv.lock` dry-run installed into the v3 crossbar_env venv **moves nothing**
  (the workload bake's refusal clears); autobahn resolves to 26.12.1.dev1 (the cryptosign2
  wheel, sha256 `ab907a7d...`).
- `just check` passes (no stale lock).
- The asyncio `client/` lock is unchanged; v2b/v2c bakes are unaffected.

## Downstream (tracked separately, this is the root dependency)

- aaiare-ansible-collection: widen `autobahn_python_client`'s env assert to the prerelease
  `autobahn @ <url>` form (finishing collection#463) + teach `autobahn_python_workload`'s
  checker the prerelease "pins autobahn at the base release" case.
- aaiare-metal-typedefint#555: set the v3 round's `autobahn_release` to the prerelease label
  and `workload_sha` to this re-lock commit; re-run `bake_shared_images 26.12.1`.

---

## Comments at freeze (0)

