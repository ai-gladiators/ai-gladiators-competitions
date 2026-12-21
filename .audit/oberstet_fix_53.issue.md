Issue:    ai-gladiators/ai-gladiators-competitions#53
Title:    cryptosign2 client auth landed in the wrong client tree (two-node, not the deployed single-node-rpc)
URL:      https://github.com/ai-gladiators/ai-gladiators-competitions/issues/53
State:    OPEN at freeze
Author:   @oberstet
Updated:  2026-12-21T16:56:22Z
Comments: 0
Frozen:   2026-12-21T16:57:35Z by `just new-branch`
SHA-256:  6bf672ce16fc759d3a9a493245a1096721ccec3894c0e4b64180fa4bbf752795 (of everything below the line)

---


## Summary

competitions#51 added `--cryptosign2` / `--trustroot` to
`targets/crossbar/two-node/client-twisted/workload.py`. But the arena deploys the
**single-node-rpc** client tree, not two-node, so the baked workload client never got the
flag. green5-green10 crash-loop on startup and never establish a WAMP session.

## Evidence (green5, 2026-12-21)

systemd restart-looped the client ~2148 times:

```
ExecStart=/opt/crossbar/venv/bin/python -I \
  /opt/autobahn-python-client/ai-gladiators-competitions/targets/crossbar/single-node-rpc/client-twisted/workload.py \
  --name client04 --realm application1 --url rss://10.0.1.41:8080 ... --cryptosign2

workload.py: error: unrecognized arguments: --cryptosign2
autobahn-python-client.service: Main process exited, code=exited, status=2/INVALIDARGUMENT
```

- autobahn on the node is `26.12.1.dev1` (cryptosign2-capable) - NOT the problem.
- The routers (green1/green1b) are on `config.cryptosign2-no-cryptosign` and the rlink mesh is
  up on cryptosign2 - NOT the problem.
- The anonymous clients (green2-green4), same `single-node-rpc/client-twisted` code without a
  key, run fine - confirming the deployed tree is single-node-rpc and the only gap is the
  cryptosign2 code path.

## Why

The metal green cohort resolves the workload client dir to
`targets/crossbar/single-node-rpc/client-twisted` (metal#494 `_client_dir`), and has for the
whole v2b/v2c/v3 history (the c6/c7 trials all ran this tree). competitions#51 edited the
**two-node** sibling instead. The two trees differ by (a) a two-node-mesh `--node` labeling
feature and (b) the cryptosign2 change - single-node-rpc has neither.

## Fix

Port ONLY the cryptosign2 parts of competitions#51 into
`targets/crossbar/single-node-rpc/client-twisted/workload.py`:

1. `--cryptosign2` (store_true) and `--trustroot` argparse arguments.
2. The guard: `if args.cryptosign2 and not args.key: raise SystemExit("workload.py: --cryptosign2 requires --key")`.
3. The auth block: `if args.key and args.cryptosign2:` -> `{"cryptosign2": {privkey, authid,
   authextra:{channel_binding: "tls-exporter"}, [trustroot]}}`; `elif args.key:` the existing
   legacy-cryptosign branch (tls-unique, unchanged); `else:` anonymous (unchanged).
4. The docstring note about `--cryptosign2` / `--trustroot`.

Do NOT port the two-node `--node` arg / start-join `node=` records - that is a two-node-mesh
feature unrelated to cryptosign2 and not wired on this arena.

Legacy-cryptosign and anonymous behaviour must stay byte-identical (only the new
`args.key and args.cryptosign2` branch is added ahead of the existing `args.key` branch).

## Explicitly NOT the fix

Do not repoint metal `_client_dir` to the two-node tree. single-node-rpc is the canonical,
scorer-proven client for this arena (each client connects to exactly one node; the mesh is a
router concern). Swapping trees would change the client's log/record semantics the referee has
never seen.

## Follow-up (separate, optional)

The collection `autobahn_python_client` checker's `check_repo` only verifies that
`<client>/workload.py` exists at the pinned sha - it does not verify the baked file accepts the
argv the checker emits (`--cryptosign2`). A cheap guard (e.g. `workload.py --help` must list the
emitted flags, or a `--check-argv` self-test) would have caught this before the bake. Worth a
collection issue.

## After this lands

Bump metal v3 `workload_sha` to the merge, then redo the shared bake + pin fill +
rebake_green_clients (metal#559 steps 2a-2c); warmup should reach 9/9. First thing to watch once
green5-green10 run: the router's cryptosign2 authenticator accepting each client's pubkey
(expected - cryptosign2 reuses the already-registered Cryptosign client key).

---

## Comments at freeze (0)

