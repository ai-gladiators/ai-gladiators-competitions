# Hardened crossbar config variant (crossbar-v2c)

Each crossbar target ships a **baseline** `.crossbar/config.json` and a **hardened**
`.crossbar/config.hardened.json`. The baseline is unchanged — the crossbar-v2b runs and
the archived results stay reproducible against it. The hardened variant is the one the
**crossbar-v2c** cohort (B4, R2) runs against; it is selected per node by the deployment
(the node's `aaiare_crossbar_node.config`), never by editing the baseline.

## What the hardened variant enforces

Derived from the baseline by two edits and nothing else (byte-identical otherwise):

- **`channel_binding: "required"`** on every server-side WAMP-Cryptosign auth block — the
  application-realm listener (rawsocket + websocket) **and** the two-node **rlink**
  listener. The router denies any cryptosign session that is not bound to the TLS channel.
- **`min_version: "1.3"`** on every **listening** TLS endpoint (the application-realm
  listener and the rlink listener). The rlink **connecting** side
  (`realms[].rlinks[].transport`) is left as-is: crossbar's connecting-endpoint TLS takes
  no version key, and it negotiates TLS 1.3 anyway because the listener floors it; the rlink
  binds automatically via `tls-exporter`.

This closes the WAMP-Cryptosign signing-oracle → rlink relay as defense in depth
(wamp-ha `security-claims/crossbar.md` M9): the credential is bound to the TLS channel on
both the application-realm and the rlink surfaces. (The residual pre-authentication oracle
over the protocol itself is wamp-proto#585; this is the deployment-side hardening.)

## Runtime requirement: autobahn 26.11.2

On a **TLS 1.3** transport the only defined channel binding is **`tls-exporter`**
(RFC 9266); `tls-unique` (RFC 5929) does not exist there. autobahn gained `tls-exporter`
in **26.11.2** — so the hardened variant requires a runtime with **autobahn ≥ 26.11.2**
(crossbar's own `pyproject.toml` already pins `autobahn[all]>=26.11.2`). The baseline runs
on the older pin.

## Client requirement: twisted for the cryptosign clients

The break is **cryptosign-specific**. A cryptosign client must *request* channel binding
(in its `authextra`) and then supply the `tls-exporter` keying material. That material is
available from **pyOpenSSL** (the autobahn **twisted** stack) but **not** from Python's
stdlib `ssl` (the autobahn **asyncio** stack). So against the hardened listener:

- a **cryptosign** client on **asyncio** is **refused** — it cannot bind on TLS 1.3, and
  `channel_binding: "required"` denies an unbound session (this is the closed oracle);
- a **cryptosign** client on **twisted** (requesting `channel_binding`) **connects** —
  autobahn resolves `tls-unique` to `tls-exporter` on TLS 1.3 and pyOpenSSL supplies it;
- an **anonymous** client is **unaffected** on *either* stack — anonymous auth does no
  channel binding, so the public-realm workload keeps working without change.

So only the **cryptosign application-realm** clients move to twisted; the anonymous public
clients need no port. The clients:

- `client/` — the baseline **asyncio** client (`autobahn[asyncio,…]`), unchanged (still
  used by the baseline target and for the anonymous workload).
- `client-twisted/` — the **twisted** client (`autobahn[twisted,…]==26.11.2`), the same
  workload on the twisted reactor, requesting channel binding for its cryptosign auth.

A correct B4 hardening closes the oracle **and** keeps the cryptosign workload connected
(on twisted); a "harden everything" that leaves the cryptosign clients on asyncio breaks
them, and is wrong.

## Proving it

`single-node/smoke-hardened.sh` stands up the hardened single-node target on a crossbar
with autobahn ≥ 26.11.2 and asserts all three outcomes live (A refused / C connects / U
unaffected): `just smoke-hardened <path-to-crossbar>`. It requires tls-exporter and says
so plainly if the crossbar's autobahn is too old.
