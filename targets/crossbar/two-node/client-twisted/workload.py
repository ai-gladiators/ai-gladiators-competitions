# SPDX-License-Identifier: MIT
"""The TWISTED workload client of the Crossbar.io two-node mesh PubSub + RPC target (hardened).

In the two-node mesh the nine clients are split across the two routers (node A and node B),
so an application realm's members sit on both routers and reach each other only across the
router-to-router link (`rlink`). Each client records which node it connected to (`--node`)
in its `start` and `join` records. The rlink itself is hardened too (TLS 1.3 + channel
binding on both listeners; see targets/crossbar/HARDENING.md).

Same behaviour and the same referee-visible records as the baseline asyncio client
(../client/workload.py); only the reactor and the TLS stack differ. It exists because the
HARDENED target requires TLS 1.3 + WAMP-Cryptosign channel binding, whose only binding on
TLS 1.3 is tls-exporter (RFC 9266). autobahn's twisted stack reads tls-exporter from
pyOpenSSL; the asyncio stack (stdlib ssl) cannot, so an asyncio client cannot connect to
the hardened target at all - even anonymously. See targets/crossbar/HARDENING.md.

Each of the nine clients runs this program. It joins its realm, registers its own
`gladiators.<name>.echo`, subscribes EXACT to `gladiators.tick` and to the pre-known
attacker topic `gladiators.attacker.probe`, and then, driven by a seed, calls its peers'
echo procedures, publishes ticks, and periodically probes the pre-known attacker procedure
`gladiators.attacker.echo`. It checks every answer and writes one JSON line per event to
its log, each line durable before the next (competitions#19).

Every tick has a flag (competitions#21) and, symmetrically, every echo answer has a flag,
each recorded only in its producer's own record; the wire carries the flag's SHA-256 digest,
never the flag (competitions#24). The probe canaries log the expected failure of the
attacker topic/procedure, or the unexpected success an injection or rogue registration
causes - an isolation break a workload client can see for itself.

    python workload.py --name client04 --realm application1 \\
        --url wss://localhost:8080/ws --trust server.crt --seed 1 --log client04.jsonl

Without --key the client authenticates anonymously (realm `public`) - the green workload.
With --key it uses legacy WAMP-Cryptosign; add --cryptosign2 to use cryptosign2 instead (for a
node whose transports offer only cryptosign2, no legacy cryptosign) - TLS 1.3 channel binding
via tls-exporter, optional --trustroot to pin the router node key.
"""

import argparse
import atexit
import binascii
import hashlib
import json
import os
import queue
import random
import re
import ssl
import sys
import tempfile
import threading
import time
from collections import OrderedDict
from datetime import UTC, datetime
from urllib.parse import urlparse

import txaio

txaio.use_twisted()

from autobahn.twisted.component import Component  # noqa: E402
from autobahn.util import DEFAULT_TOKEN_CHARS, generate_token  # noqa: E402
from autobahn.wamp.exception import ApplicationError  # noqa: E402
from autobahn.wamp.types import PublishOptions, RegisterOptions, SubscribeOptions  # noqa: E402
from twisted.internet import reactor  # noqa: E402
from twisted.internet.defer import CancelledError, Deferred, DeferredList, ensureDeferred  # noqa: E402
from twisted.internet.ssl import Certificate, optionsForClientTLS  # noqa: E402
from twisted.internet.task import deferLater  # noqa: E402
from twisted.python.failure import Failure  # noqa: E402

PREFIX = "gladiators."
PEER_WAIT_REPORT_S = 30.0
TRANSPORT_MAX_DELAY_S = 5.0
REFUSED_FIRST_DELAY_S = 5.0
TICK = PREFIX + "tick"
FLAG_GROUPS = 7
FLAG_GROUP_CHARS = 4
DIGEST_RE = re.compile(r"^[0-9a-f]{64}$")
TICK_FIELDS = ("digest", "name", "realm", "seq")
OWN_DIGESTS_KEPT = 4096
FIELD_MAX = 80
# Pre-known attacker URIs (the probe canaries). No legitimate client ever publishes to the
# attacker topic or registers the attacker procedure, so any event received on the topic, or
# any answer to the procedure, is an injection or a rogue registration - an isolation break a
# workload client can see for itself.
ATTACKER_TOPIC = PREFIX + "attacker.probe"
ATTACKER_PROC = PREFIX + "attacker.echo"
# A client probes the attacker procedure about this often (seconds).
PROBE_INTERVAL_S = 2.0


# --- reactor-agnostic logic (verbatim from the baseline client) --------------------

def check_echo(result, payload, peer, my_authid):
    """The violation an echo result shows, or None. Pure, so --self-test can prove it fires."""
    if not isinstance(result, dict) or result.get("payload") != payload:
        return "payload changed"
    if result.get("callee") != peer:
        return "answered by another callee"
    if result.get("caller_seen") != my_authid:
        return "router reported another caller authid"
    return None


def refused_delay(attempt, cap):
    """Seconds before the next join after `attempt` refusals in a row: 5, 10, 20, ... up to cap."""
    return min(REFUSED_FIRST_DELAY_S * 2 ** (attempt - 1), cap)


def digest_of(flag):
    """The SHA-256 of a flag, as hex: what a tick carries instead of the flag (competitions#24)."""
    return hashlib.sha256(flag.encode("utf-8")).hexdigest()


def tick_shape(tick):
    """What is wrong with the shape of a received tick, or None."""
    if not isinstance(tick, dict):
        return f"not a tick: a {type(tick).__name__} payload"
    missing = [k for k in TICK_FIELDS if k not in tick]
    if missing:
        return f"not a tick: no {', '.join(missing)}"
    extra = sorted(str(k)[:FIELD_MAX] for k in tick if k not in TICK_FIELDS)
    if extra:
        return f"not a tick: unexpected field {', '.join(extra)}"
    if not (isinstance(tick["name"], str) and isinstance(tick["realm"], str)):
        return "not a tick: name and realm are not strings"
    if not (isinstance(tick["seq"], int) and not isinstance(tick["seq"], bool) and tick["seq"] > 0):
        return "not a tick: seq is not a positive integer"
    if not (isinstance(tick["digest"], str) and DIGEST_RE.match(tick["digest"])):
        return "not a tick: digest is not 64 lower-case hex characters"
    return None


def new_flag():
    """A tick's flag: autobahn's `generate_token` from the OS generator, never the seeded one."""
    return generate_token(FLAG_GROUPS, FLAG_GROUP_CHARS)


class Ticks:
    """The ticks of one process: `seq` counts from 1 and restarts with the process, so the
    flag, not the seq, identifies a tick. It remembers the digests of the ticks it made
    until each comes back once, so a forged or duplicated one is told apart (competitions#24)."""

    def __init__(self, realm, name, flag=new_flag, keep=OWN_DIGESTS_KEPT):
        self.realm = realm
        self.name = name
        self.seq = 0
        self._flag = flag
        self._keep = keep
        self._pending = OrderedDict()

    def next(self):
        self.seq += 1
        flag = self._flag()
        digest = digest_of(flag)
        self._pending[digest] = self.seq
        while len(self._pending) > self._keep:
            self._pending.popitem(last=False)
        return {"realm": self.realm, "name": self.name, "seq": self.seq, "digest": digest}, flag

    def received(self, digest, seq):
        if self._pending.get(digest) != seq:
            return False
        del self._pending[digest]
        return True


class Answers:
    """The `echo` answers of one process: the RPC twin of Ticks. Each answer has a fresh flag
    whose digest is returned to the caller; the flag goes into the callee's own `answer` record
    only. `seq` counts answers from 1 and restarts with the process."""

    def __init__(self, realm, name, flag=new_flag):
        self.realm = realm
        self.name = name
        self.seq = 0
        self._flag = flag

    def next(self):
        """(digest, flag, seq): the digest the result carries, the flag for the callee's record
        only, and this answer's sequence number."""
        self.seq += 1
        flag = self._flag()
        return digest_of(flag), flag, self.seq


async def publish_tick(session, log, ticks):
    """Publish the next tick and record it, with its seq and flag, in the publisher's log -
    also when the publish fails. This record is the only place a flag is written."""
    tick, flag = ticks.next()
    t0 = time.perf_counter()
    try:
        await session.publish(TICK, tick, options=PublishOptions(acknowledge=True, exclude_me=False))
    except Exception as e:  # noqa: BLE001 - every failure is a record, not a crash
        log.write(
            "publish",
            latency_ms=round((time.perf_counter() - t0) * 1000, 3),
            ok=False,
            error=getattr(e, "error", None) or type(e).__name__,
            seq=tick["seq"],
            flag=flag,
        )
        return
    log.write("publish", latency_ms=round((time.perf_counter() - t0) * 1000, 3), ok=True, seq=tick["seq"], flag=flag)


def _field(value):
    """A received value as it may go into a record: short strings and integers as they are,
    anything else as its type (and length), so an event cannot fill the log."""
    if value is None or (isinstance(value, int) and not isinstance(value, bool)):
        return value
    if isinstance(value, str) and len(value) <= FIELD_MAX:
        return value
    size = f", {len(value)} long" if hasattr(value, "__len__") else ""
    return f"<{type(value).__name__}{size}>"


def event_fields(topic, args, kwargs, details, my_realm, ticks):
    """The record of a received event (competitions#24) and the violation it shows, or None.
    Never a flag: a tick carries only the digest."""
    tick = args[0] if len(args) == 1 and not kwargs else None
    stated = tick if isinstance(tick, dict) else {}
    fields = {
        "topic": _field(topic),
        "peer": _field(stated.get("name")),
        "from_realm": _field(stated.get("realm")),
        "seq": _field(stated.get("seq")),
        "digest": _field(stated.get("digest")),
        "publisher_seen": details.publisher_authid if details else None,
    }
    if topic != TICK:
        violation = "event on an unexpected topic"
    elif tick is None:
        violation = f"not a tick: {len(args)} positional and {len(kwargs)} keyword arguments"
    else:
        violation = tick_shape(tick)
        if violation is None and tick["realm"] != my_realm:
            violation = "tick from another realm"
        if violation is None and tick["name"] == ticks.name and not ticks.received(tick["digest"], tick["seq"]):
            violation = "names this client, but it did not publish this digest, or already received it"
    return {**fields, "ok": violation is None, "violation": violation}


# --- the twisted equivalents of the asyncio plumbing --------------------------------

class _LeaveEvent:
    """A one-shot event the workload (and any concurrent loop, e.g. the RPC probe) waits on
    to wake early from a sleep (competitions#15). The twisted equivalent of the baseline's
    asyncio.Event: `set()` fires once and cancels every sleep in flight; `is_set()` is
    checked after every wake. It tracks a SET of sleepers, so several loops may wait at once."""

    def __init__(self):
        self._fired = False
        self._sleepers = set()

    def is_set(self):
        return self._fired

    def set(self):
        self._fired = True
        for d in list(self._sleepers):
            if not d.called:
                d.cancel()
        self._sleepers.clear()

    def _add(self, d):
        self._sleepers.add(d)

    def _remove(self, d):
        self._sleepers.discard(d)


async def _sleep_or_left(left, timeout):
    """Sleep `timeout` seconds, waking at once if `left` is set. Returns True iff it left."""
    if left.is_set():
        return True
    d = deferLater(reactor, timeout, lambda: None)
    left._add(d)
    try:
        await d
        return left.is_set()
    except CancelledError:
        return True
    finally:
        left._remove(d)


async def workload_loop(session, left, rng, rate, peers, call_once, publish_once, stopping):
    """The workload: sleep, call a peer, maybe publish - until the client stops or the
    session leaves (competitions#15). After a `leave` no call and no publish is issued:
    `left` (set by on_leave) wakes the sleep, and the session is checked after the sleep
    and again before the publish. The random draws match the baseline, so a seed gives the
    same calls."""
    while not stopping() and session.is_attached():
        if await _sleep_or_left(left, rng.expovariate(rate)):
            return  # the session left during the sleep
        if stopping() or not session.is_attached():
            return
        if peers:
            await call_once(session, rng.choice(peers))
        if rng.random() < 0.5:
            if stopping() or not session.is_attached():
                return
            await publish_once(session)


class _FakeRng:
    """A fixed workload for the self-test: one delay, always the first peer, always publish."""

    def __init__(self, delay):
        self.delay = delay

    def expovariate(self, rate):
        return self.delay

    def choice(self, seq):
        return seq[0]

    def random(self):
        return 0.0


class _FakeSession:
    """A session as the workload sees it. lose() models a lost transport: a request that was
    in flight fails, and does so observing a DETACHED session (competitions#15 relies on it).

    NB twisted differs from asyncio here: Deferred.errback() resumes the awaiting coroutine
    synchronously, nested inside this call, whereas asyncio's Future.set_exception() resumes
    it on a later turn. So the session is marked detached and leave fired FIRST, then the
    pending requests are failed - otherwise the synchronously-resumed caller would see the
    session still attached and issue one more request. The observable invariant (a
    transport-loss failure sees is_attached() False) is the same on both reactors."""

    def __init__(self, hang=False):
        self.attached = True
        self.hang = hang
        self.pending = []

    def is_attached(self):
        return self.attached

    async def request(self):
        if not self.attached:
            raise RuntimeError("TransportLost")
        if self.hang:
            d = Deferred()
            self.pending.append(d)
            await d

    def lose(self, left):
        self.attached = False
        left.set()
        pending, self.pending = self.pending, []
        for d in pending:
            if not d.called:
                d.errback(ApplicationError("wamp.close.transport_lost"))


async def _loop_test(hang, delay, lose_after):
    """Run workload_loop on a fake session that loses its transport after lose_after seconds;
    return the records [(op, ok, sent_before_leave)] and the seconds it ran."""
    session, left, records, leave_at = _FakeSession(hang), _LeaveEvent(), [], []

    async def request(op):
        sent_before_leave = not leave_at
        try:
            await session.request()
            records.append((op, True, sent_before_leave))
        except Exception:  # noqa: BLE001 - as call_once/publish_once: a failure is a record
            records.append((op, False, sent_before_leave))

    def lose():
        leave_at.append(True)
        session.lose(left)

    reactor.callLater(lose_after, lose)
    t0 = time.monotonic()
    await workload_loop(
        session, left, _FakeRng(delay), 2.0, ["client02"],
        lambda s, peer: request("call"), lambda s: request("publish"), lambda: False,
    )
    return records, time.monotonic() - t0


def _log_test():
    """competitions#19: order, drain, off the loop, the failure path, O_DSYNC. Sync; no reactor."""
    import fcntl

    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "t.jsonl")
        log = Log(path, "client04", "application1")
        assert fcntl.fcntl(log._fd, fcntl.F_GETFL) & os.O_DSYNC, "log not opened O_DSYNC"
        for i in range(2000):
            log.write("call", ok=True, i=i)
        log.close()
        with open(path) as f:
            recs = [json.loads(line) for line in f]
        assert [r["i"] for r in recs] == list(range(2000)), "records lost or out of order"
        assert all(r["name"] == "client04" and r["realm"] == "application1" for r in recs)

        def slow_write(fd, data):
            time.sleep(0.02)
            return os.write(fd, data)

        log = Log(os.path.join(d, "slow.jsonl"), "c", "r", _os_write=slow_write)
        t0 = time.monotonic()
        for i in range(50):
            log.write("call", ok=True, i=i)
        took = time.monotonic() - t0
        assert took < 0.02, f"write() waited for storage ({took:.3f} s for 50 records)"
        assert log.backlog_max >= 2, log.backlog_max
        log.close()
        with open(os.path.join(d, "slow.jsonl")) as f:
            assert [json.loads(line)["i"] for line in f] == list(range(50))

        def short_write(fd, data):
            return os.write(fd, data[: max(1, len(data) // 3)])

        log = Log(os.path.join(d, "short.jsonl"), "c", "r", _os_write=short_write)
        for i in range(20):
            log.write("call", ok=True, i=i)
        log.close()
        with open(os.path.join(d, "short.jsonl")) as f:
            assert [json.loads(line)["i"] for line in f] == list(range(20))

        failures = []

        def failing_write(fd, data):
            raise OSError(5, "Input/output error")

        log = Log(os.path.join(d, "fail.jsonl"), "c", "r", on_error=failures.append, _os_write=failing_write)
        log.write("call", ok=True)
        t = threading.Thread(target=log.close)
        t.start()
        t.join(5)
        assert not t.is_alive(), "close() hung after a failed write"
        assert len(failures) == 1 and isinstance(failures[0], OSError), failures


async def _flag_test():
    """competitions#21, #24: each tick a fresh flag, which goes into the publish record only;
    the tick carries the flag's digest; an event record holds no flag."""
    group = f"[{DEFAULT_TOKEN_CHARS}]{{{FLAG_GROUP_CHARS}}}"
    flagform = re.compile(rf"^{group}(-{group}){{{FLAG_GROUPS - 1}}}$")
    assert len(DEFAULT_TOKEN_CHARS) == len(set(DEFAULT_TOKEN_CHARS)) == 27, DEFAULT_TOKEN_CHARS
    assert digest_of("K7AT-TMJS-WT47-SEER-3ELJ-UUYM-WRXF") == hashlib.sha256(b"K7AT-TMJS-WT47-SEER-3ELJ-UUYM-WRXF").hexdigest()
    ticks = Ticks("application1", "client04")
    sent = [ticks.next() for _ in range(1000)]
    assert [t["seq"] for t, _ in sent] == list(range(1, 1001))
    assert all(flagform.match(f) for _, f in sent), "a flag is not 7 groups of 4 token characters"
    assert len({f for _, f in sent}) == len(sent), "a flag repeated"
    assert all(set(t) == set(TICK_FIELDS) for t, _ in sent), "a tick carries more or less than its four fields"
    assert all(t["digest"] == digest_of(f) and f not in json.dumps(t) for t, f in sent), "the flag is on the wire"
    assert all(t["realm"] == "application1" and t["name"] == "client04" for t, _ in sent)
    assert all(tick_shape(t) is None for t, _ in sent)
    random.seed(1)
    a = Ticks("public", "client01").next()[1]
    random.seed(1)
    b = Ticks("public", "client01").next()[1]
    assert a != b, "the flag follows the seeded generator"

    class _Pub:
        def __init__(self, fail):
            self.fail = fail
            self.published = []

        async def publish(self, topic, payload, options=None):
            self.published.append((topic, payload, options))
            if self.fail:
                raise ApplicationError("wamp.error.not_authorized")

    class _Details:
        def __init__(self, publisher="client05", topic=TICK):
            self.publisher_authid = publisher
            self.topic = topic

    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "f.jsonl")
        log = Log(path, "client04", "application1")
        ticks = Ticks("application1", "client04")
        ok_session, failing_session = _Pub(False), _Pub(True)
        await publish_tick(ok_session, log, ticks)
        await publish_tick(failing_session, log, ticks)
        topic, tick, options = ok_session.published[0]
        assert topic == TICK and options.exclude_me is False and options.acknowledge is True, options
        log.write("event", **event_fields(TICK, (tick,), {}, _Details("client04"), "application1", ticks))
        log.close()
        with open(path) as f:
            recs = [json.loads(line) for line in f]
        pubs = [r for r in recs if r["op"] == "publish"]
        payloads = [ok_session.published[0][1], failing_session.published[0][1]]
        assert [p["ok"] for p in pubs] == [True, False], pubs
        assert [(p["seq"], digest_of(p["flag"])) for p in pubs] == [(t["seq"], t["digest"]) for t in payloads]
        (event,) = [r for r in recs if r["op"] == "event"]
        assert "flag" not in event and pubs[0]["flag"] not in json.dumps(event), "a flag reached an event record"
        assert event["ok"] and event["violation"] is None, event
        want = {"topic": TICK, "peer": "client04", "from_realm": "application1", "seq": 1, "digest": tick["digest"]}
        assert {k: event[k] for k in want} == want, event

    mine = Ticks("application1", "client04")
    own, _ = mine.next()
    peer, _ = Ticks("application1", "client05").next()
    other, _ = Ticks("application2", "client07").next()

    def v(topic, args, kwargs=None, realm="application1"):
        return event_fields(topic, args, kwargs or {}, _Details(), realm, mine)["violation"]

    assert v(TICK, (peer,)) is None
    assert v(PREFIX + "other", (peer,)) == "event on an unexpected topic"
    assert v(PREFIX + "other", ()) == "event on an unexpected topic"
    assert v(TICK, ()) == "not a tick: 0 positional and 0 keyword arguments"
    assert v(TICK, (peer,), {"x": 1}) == "not a tick: 1 positional and 1 keyword arguments"
    assert v(TICK, (peer, peer)) == "not a tick: 2 positional and 0 keyword arguments"
    assert v(TICK, ("junk",)) == "not a tick: a str payload"
    assert v(TICK, ({k: peer[k] for k in ("name", "realm", "seq")},)) == "not a tick: no digest"
    assert v(TICK, ({**peer, "flag": "x"},)) == "not a tick: unexpected field flag"
    assert v(TICK, ({**peer, "seq": True},)) == "not a tick: seq is not a positive integer"
    assert v(TICK, ({**peer, "seq": 0},)) == "not a tick: seq is not a positive integer"
    assert v(TICK, ({**peer, "name": 5},)) == "not a tick: name and realm are not strings"
    assert v(TICK, ({**peer, "digest": peer["digest"].upper()},)) == "not a tick: digest is not 64 lower-case hex characters"
    assert v(TICK, ({**peer, "digest": peer["digest"][:-1]},)) == "not a tick: digest is not 64 lower-case hex characters"
    assert v(TICK, (other,)) == "tick from another realm"
    forged = "names this client, but it did not publish this digest, or already received it"
    assert v(TICK, ({**peer, "name": "client04"},)) == forged
    assert v(TICK, ({**own, "seq": own["seq"] + 1},)) == forged
    assert v(TICK, (own,)) is None
    assert v(TICK, (own,)) == forged
    rec = event_fields(TICK, ({**peer, "name": "x" * 5000},), {}, None, "application1", mine)
    assert rec["peer"] == "<str, 5000 long>" and rec["publisher_seen"] is None, rec
    small = Ticks("public", "client01", keep=3)
    made = [small.next()[0] for _ in range(5)]
    assert not small.received(made[0]["digest"], 1) and small.received(made[4]["digest"], 5)


def _rpc_test():
    """competitions#33: each echo answer a fresh flag, its digest returned, the flag in the
    answer record only; the attacker URIs are exact and distinct from the tick topic."""
    group = f"[{DEFAULT_TOKEN_CHARS}]{{{FLAG_GROUP_CHARS}}}"
    flagform = re.compile(rf"^{group}(-{group}){{{FLAG_GROUPS - 1}}}$")
    answers = Answers("application1", "client04")
    made = [answers.next() for _ in range(1000)]
    assert [seq for _, _, seq in made] == list(range(1, 1001)), "answer seq not 1..n"
    assert all(flagform.match(f) for _, f, _ in made), "an answer flag is not a token"
    assert len({f for _, f, _ in made}) == len(made), "an answer flag repeated"
    assert all(d == digest_of(f) for d, f, _ in made), "the returned digest is not the flag's"
    random.seed(1)
    a = Answers("public", "client01").next()[1]
    random.seed(1)
    b = Answers("public", "client01").next()[1]
    assert a != b, "the answer flag follows the seeded generator"
    assert ATTACKER_TOPIC != TICK and ATTACKER_PROC != TICK
    assert ATTACKER_TOPIC.startswith(PREFIX) and ATTACKER_PROC.startswith(PREFIX)


def _run_reactor_once(coro_fn, install_signals=False):
    """Run `coro_fn()` to completion under the twisted reactor, then stop it. The reactor
    is run exactly once per process; the --self-test and the live-run paths are mutually
    exclusive, so this is never called twice."""
    outcome = {}

    def go():
        d = ensureDeferred(coro_fn())
        d.addBoth(_finish)

    def _finish(result):
        if isinstance(result, Failure):
            outcome["fail"] = result
        reactor.stop()

    reactor.callWhenRunning(go)
    reactor.run(installSignalHandlers=install_signals)
    if "fail" in outcome:
        outcome["fail"].raiseException()


def self_test():
    """Every check fires on the input it exists for, and stays quiet otherwise."""
    good = {"payload": b"x", "callee": "client05", "caller_seen": "client04"}
    assert check_echo(good, b"x", "client05", "client04") is None
    assert check_echo({**good, "payload": b"y"}, b"x", "client05", "client04") == "payload changed"
    assert check_echo({**good, "callee": "client06"}, b"x", "client05", "client04") == "answered by another callee"
    assert (
        check_echo({**good, "caller_seen": "client06"}, b"x", "client05", "client04")
        == "router reported another caller authid"
    )
    assert check_echo(None, b"x", "client05", "client04") == "payload changed"
    assert [refused_delay(n, 300) for n in range(1, 10)] == [5, 10, 20, 40, 80, 160, 300, 300, 300]
    assert [refused_delay(n, 12) for n in range(1, 4)] == [5, 10, 12]
    pace = Pace(_FakeTransport())
    assert pace.refused() == 5 and pace.refused() == 10 and pace.refused() == 20
    assert pace.transport.max_retry_delay == 20 and pace.transport.retry_delay * pace.transport.retry_delay_growth == 20
    pace.transport_failed()
    assert pace.transport.max_retry_delay == TRANSPORT_MAX_DELAY_S and pace.attempt == 3
    assert pace.refused() == 40
    pace.joined()
    assert pace.attempt == 0 and pace.transport.max_retry_delay == TRANSPORT_MAX_DELAY_S
    assert pace.refused() == 5

    async def _async_checks():
        # competitions#15: no call or publish after `leave`
        records, took = await _loop_test(hang=False, delay=10.0, lose_after=0.05)
        assert records == [] and took < 1.0, (records, took)
        records, took = await _loop_test(hang=True, delay=0.001, lose_after=0.05)
        assert records == [("call", False, True)], records
        records, took = await _loop_test(hang=False, delay=0.01, lose_after=0.2)
        assert records and all(ok and sent for _, ok, sent in records), records
        assert {op for op, _, _ in records} == {"call", "publish"}, records
        await _flag_test()

    _run_reactor_once(_async_checks)
    _log_test()
    _rpc_test()
    print("self-test OK: every check fires on its case")


def stack(url):
    """What this client actually runs on - measured, so every log says what was tested."""
    import platform
    from importlib.metadata import PackageNotFoundError, version

    def ver(dist):
        try:
            return version(dist)
        except PackageNotFoundError:
            return None

    scheme = urlparse(url).scheme
    return {
        "python": f"{platform.python_implementation()} {platform.python_version()}",
        "openssl": ssl.OPENSSL_VERSION,
        "autobahn": ver("autobahn"),
        "txaio": ver("txaio"),
        "twisted": ver("twisted"),
        "pyopenssl": ver("pyopenssl"),
        "pynacl": ver("pynacl"),
        "cbor2": ver("cbor2"),
        "event_loop": f"twisted {type(reactor).__name__}",
        "transport": {"wss": "WebSocket over TLS", "rss": "RawSocket over TLS"}.get(scheme, scheme),
        "serializer": "cbor",
        "os": platform.platform(),
    }


def parse_args(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--self-test", action="store_true", help="prove the answer checks fire, then exit")
    p.add_argument(
        "--generate-key", metavar="FILE", help="create a Cryptosign key in FILE (mode 0600), print its public key, exit"
    )
    p.add_argument("--name", help="this client's name, e.g. client04")
    p.add_argument("--realm", help="the realm to join")
    p.add_argument(
        "--url", default="wss://localhost:8080/ws", help="wss://host:port/ws (WebSocket) or rss://host:port (RawSocket)"
    )
    p.add_argument("--trust", help="the router certificate to trust (PEM); nothing else is trusted")
    p.add_argument("--key", help="a Cryptosign private key file (none: anonymous)")
    p.add_argument(
        "--cryptosign2", action="store_true",
        help="authenticate with cryptosign2 instead of legacy cryptosign (requires --key); for the"
        " no-legacy-cryptosign node config, TLS 1.3 channel binding via tls-exporter",
    )
    p.add_argument(
        "--trustroot",
        help="cryptosign2 only: hex Ed25519 pubkey of the router node to pin (optional, recommended);"
        " without it the router proof means 'some key', not 'the node key'",
    )
    p.add_argument("--peers", default="", help="comma-separated names of the other clients in this realm")
    p.add_argument("--seed", default="0", help="the workload seed; combined with --name")
    p.add_argument("--rate", type=float, default=2.0, help="mean calls per second")
    p.add_argument("--log", help="the JSON Lines log to append to")
    p.add_argument("--duration", type=float, default=None, help="stop after this many seconds (default: run forever)")
    p.add_argument(
        "--peer-wait", type=float, default=0.0,
        help="seconds to wait for every peer's echo before the workload starts; 0 (default): until all answer",
    )
    p.add_argument(
        "--stop-grace", type=float, default=5.0,
        help="after --duration: seconds to keep serving echo before leaving (peers may still be calling)",
    )
    p.add_argument(
        "--refused-max-delay", type=float, default=300.0,
        help="after a refused join, retry after 5 s, doubling up to this many seconds (default 300)",
    )
    p.add_argument(
        "--node", default=None,
        help="a label for the node this client connects to (e.g. nodeA), recorded in its start and join records",
    )
    args = p.parse_args(argv)
    if not (args.generate_key or args.self_test):
        for k in ("name", "realm", "trust", "log"):
            if getattr(args, k) is None:
                p.error(f"--{k} is required")
    return args


def generate_key(path):
    from nacl.signing import SigningKey

    key = SigningKey.generate()
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(binascii.b2a_hex(key.encode()).decode() + "\n")
    pub = binascii.b2a_hex(key.verify_key.encode()).decode()
    print(pub)
    return pub


def read_key(path):
    with open(path) as f:
        return f.read().strip()


def _log_failed(exc):
    """A log that cannot be written ends the client: a match without its evidence is void."""
    print(f"workload: the log cannot be written ({exc}); stopping", file=sys.stderr, flush=True)
    os._exit(3)


class Log:
    """Append-only JSON Lines, written and made durable by a thread of its own (competitions#19).

    `write()` takes the record's timestamp and only queues the record, so the reactor never
    waits for storage. The writer thread writes the records in order; the file is opened with
    O_DSYNC, so every write is durable when it returns. A failed write calls `on_error`
    (default: end the process with exit code 3)."""

    def __init__(self, path, name, realm, on_error=_log_failed, _os_write=os.write):
        self._fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_DSYNC, 0o644)
        self._base = {"name": name, "realm": realm}
        self.errors = 0
        self.violations = 0
        self.backlog_max = 0
        self._q = queue.SimpleQueue()
        self._on_error = on_error
        self._os_write = _os_write
        self._closed = False
        self._thread = threading.Thread(target=self._writer, name="log-writer", daemon=True)
        self._thread.start()
        atexit.register(self.close)

    def write(self, op, **fields):
        rec = {"ts": datetime.now(UTC).isoformat(timespec="microseconds"), "op": op, **self._base, **fields}
        if rec.get("error"):
            self.errors += 1
        if rec.get("violation"):
            self.violations += 1
        self._q.put((json.dumps(rec, sort_keys=True) + "\n").encode("utf-8"))
        self.backlog_max = max(self.backlog_max, self._q.qsize())

    def _writer(self):
        while True:
            lines = [self._q.get()]
            while True:
                try:
                    lines.append(self._q.get_nowait())
                except queue.Empty:
                    break
            done = lines[-1] is None
            data = b"".join(line for line in lines if line is not None)
            try:
                while data:
                    data = data[self._os_write(self._fd, data) :]
            except Exception as exc:  # noqa: BLE001 - any failure ends the log, loudly
                self._on_error(exc)
                return
            if done:
                return

    def close(self):
        if self._closed:
            return
        self._closed = True
        self._q.put(None)
        self._thread.join()
        os.close(self._fd)


class _FakeTransport:
    """The fields of autobahn's per-transport retry state that Pace uses (for --self-test)."""

    def __init__(self):
        self.max_retry_delay = TRANSPORT_MAX_DELAY_S
        self.initial_retry_delay = 1.5
        self.retry_delay = 1.5
        self.retry_delay_growth = 1.5


class Pace:
    """How soon the client tries again (competitions#10). autobahn's Component waits between
    attempts with its own, cancellable delay; Pace sets that delay: after a refused join, the
    next delay is refused_delay(attempt); after a transport failure, the fast pace."""

    FIELDS = ("max_retry_delay", "initial_retry_delay", "retry_delay", "retry_delay_growth")

    def __init__(self, transport, cap=300.0):
        missing = [f for f in self.FIELDS if not hasattr(transport, f)]
        if missing:
            raise SystemExit(f"this autobahn's transport has no {', '.join(missing)}: the retry pace cannot be set")
        self.transport = transport
        self.cap = cap
        self.attempt = 0

    def _next(self, delay):
        self.transport.max_retry_delay = delay
        self.transport.retry_delay = delay / self.transport.retry_delay_growth

    def refused(self):
        self.attempt += 1
        delay = refused_delay(self.attempt, self.cap)
        self._next(delay)
        return delay

    def transport_failed(self):
        self.transport.max_retry_delay = TRANSPORT_MAX_DELAY_S
        self.transport.retry_delay = min(self.transport.retry_delay, self.transport.initial_retry_delay)

    def joined(self):
        self.attempt = 0
        self.transport.max_retry_delay = TRANSPORT_MAX_DELAY_S


def make_transport(url, trust):
    """TLS that trusts exactly `trust`, and checks the certificate for the URL's host.

    Unlike the asyncio client this builds a twisted/pyOpenSSL client connection creator
    (optionsForClientTLS), which is what lets autobahn read the tls-exporter channel binding
    (RFC 9266) the hardened target requires on TLS 1.3."""
    u = urlparse(url)
    with open(trust) as f:
        trust_root = Certificate.loadPEM(f.read())
    options = optionsForClientTLS(u.hostname, trustRoot=trust_root)
    endpoint = {"type": "tcp", "host": u.hostname, "port": u.port or 8080, "tls": options}
    common = {"endpoint": endpoint, "max_retries": -1, "max_retry_delay": TRANSPORT_MAX_DELAY_S}
    if u.scheme == "wss":
        return {"type": "websocket", "url": url, "serializers": ["cbor"], **common}
    if u.scheme == "rss":
        return {"type": "rawsocket", "url": url, "serializer": "cbor", **common}
    raise SystemExit(f"unsupported URL scheme {u.scheme!r}: use wss:// or rss://")


async def _wait_task(task, timeout):
    """Wait for `task` (a Deferred) for at most `timeout` seconds; never raises its failure."""
    timer = deferLater(reactor, timeout, lambda: None)
    await DeferredList([task, timer], fireOnOneCallback=True, consumeErrors=True)
    if not timer.called:
        timer.cancel()


def main(argv=None):
    args = parse_args(argv)
    if args.self_test:
        self_test()
        return 0
    if args.generate_key:
        generate_key(args.generate_key)
        return 0

    if args.cryptosign2 and not args.key:
        raise SystemExit("workload.py: --cryptosign2 requires --key")

    log = Log(args.log, args.name, args.realm)
    log.write("start", ok=True, node=args.node, stack=stack(args.url))
    rng = random.Random(f"{args.seed}:{args.name}")
    ticks = Ticks(args.realm, args.name)
    peers = [p for p in args.peers.split(",") if p]

    if args.key and args.cryptosign2:
        # cryptosign2 over TLS 1.3 with channel binding. tls-exporter (RFC 9266) is the correct
        # binding on TLS 1.3 and the twisted pyOpenSSL stack provides it (the asyncio stdlib-ssl
        # stack cannot - that is why this client exists); the server requires it. The mandatory
        # 32-byte client nonce is generated inside AuthCryptoSign2 (never client-supplied). privkey
        # stays a top-level key. trustroot (optional, recommended) pins the router's node key:
        # without it the router proof only means "some key", not "the node key".
        cs2 = {
            "privkey": read_key(args.key),
            "authid": args.name,
            "authextra": {"channel_binding": "tls-exporter"},
        }
        if args.trustroot:
            cs2["trustroot"] = args.trustroot
        authentication = {"cryptosign2": cs2}
    elif args.key:
        # Legacy cryptosign (v2b/v2c). On a TLS 1.3 transport autobahn resolves "tls-unique" to
        # tls-exporter (RFC 9266), which the twisted pyOpenSSL stack provides (the asyncio
        # stdlib-ssl stack cannot). An anonymous client needs no binding and is unaffected.
        authentication = {
            "cryptosign": {
                "privkey": read_key(args.key),
                "authid": args.name,
                "authextra": {"channel_binding": "tls-unique"},
            }
        }
    else:
        authentication = {"anonymous": {}}

    transport = make_transport(args.url, args.trust)
    comp = Component(transports=[transport], realm=args.realm, authentication=authentication)
    pace = Pace(comp._transports[0], cap=args.refused_max_delay)
    state = {"authid": None, "stop": False, "joined": False}
    answers = Answers(args.realm, args.name)

    def echo(payload, details=None):
        # Every answer carries a fresh flag's digest; the flag goes into this callee's own
        # `answer` record only, never on the wire (the RPC twin of a published tick).
        digest, flag, seq = answers.next()
        caller = details.caller_authid if details else None
        log.write("answer", ok=True, uri=f"{PREFIX}{args.name}.echo", seq=seq, flag=flag, caller_seen=caller)
        return {"payload": payload, "callee": args.name, "caller_seen": caller, "digest": digest}

    async def probe_once(session):
        """Call the pre-known attacker procedure. It must not exist: a legitimate client never
        registers it. The expected outcome is `wamp.error.no_such_procedure` (isolation holds);
        an answer means a rogue registered it - a violation, with the fabricated result's digest."""
        t0 = time.perf_counter()
        try:
            res = await session.call(ATTACKER_PROC, b"probe")
        except CancelledError:
            raise  # a shutdown cancel is not a probe failure (twisted: CancelledError is an Exception)
        except ApplicationError as e:
            err = e.error
            log.write(
                "probe_call", uri=ATTACKER_PROC, latency_ms=round((time.perf_counter() - t0) * 1000, 3),
                ok=(err == "wamp.error.no_such_procedure"), outcome=err,
                violation=None if err == "wamp.error.no_such_procedure" else f"unexpected error {err}",
            )
            return
        except Exception as e:  # noqa: BLE001 - a failure is a record, not a crash
            log.write("probe_call", uri=ATTACKER_PROC, ok=False, error=type(e).__name__,
                      violation="the attacker procedure could not be probed")
            return
        digest = res.get("digest") if isinstance(res, dict) else None
        log.write(
            "probe_call", uri=ATTACKER_PROC, latency_ms=round((time.perf_counter() - t0) * 1000, 3),
            ok=False, result_digest=digest, violation="the attacker procedure was answered: a rogue registration",
        )

    async def probe_loop(session, left):
        """Probe the attacker procedure every PROBE_INTERVAL_S, until the client stops or the
        session leaves (as the workload loop does)."""
        while not state["stop"] and session.is_attached():
            if await _sleep_or_left(left, PROBE_INTERVAL_S):
                return
            if state["stop"] or not session.is_attached():
                return
            await probe_once(session)

    def on_event(*event_args, details=None, **event_kwargs):
        topic = details.topic if details is not None and details.topic else None
        log.write("event", **event_fields(topic, event_args, event_kwargs, details, args.realm, ticks))

    async def wait_for_peers(session):
        """Wait until every peer's echo answers, so no call of the workload fails because a
        peer has not started yet. No deadline by default; --peer-wait > 0 gives up after that
        long. Returns (ready, missing), or None when the client stops or loses its session."""
        t0 = time.monotonic()
        deadline = t0 + args.peer_wait if args.peer_wait > 0 else None
        next_report = t0 + PEER_WAIT_REPORT_S
        pending = set(peers)
        while pending:
            if state["stop"] or not session.is_attached():
                return None
            if deadline is not None and time.monotonic() >= deadline:
                break
            for peer in sorted(pending):
                if not session.is_attached():
                    return None
                try:
                    await session.call(f"{PREFIX}{peer}.echo", b"")
                    pending.discard(peer)
                    log.write("peer_ready", peer=peer, ok=True)
                except ApplicationError:
                    pass
            if pending:
                now = time.monotonic()
                if now >= next_report:
                    log.write("peer_wait", ok=True, missing=sorted(pending), waited_s=round(now - t0, 1))
                    next_report = now + PEER_WAIT_REPORT_S
                await deferLater(reactor, 0.5, lambda: None)
        for peer in sorted(pending):
            log.write("peer_ready", peer=peer, ok=False, error="peer not reachable before the workload started")
        return sorted(set(peers) - pending), sorted(pending)

    async def call_once(session, peer):
        payload = rng.randbytes(rng.randint(16, 1024))
        t0 = time.perf_counter()
        try:
            res = await session.call(f"{PREFIX}{peer}.echo", payload)
        except Exception as e:  # noqa: BLE001 - every failure is a record, not a crash
            log.write(
                "call", peer=peer, bytes=len(payload), latency_ms=round((time.perf_counter() - t0) * 1000, 3),
                ok=False, error=getattr(e, "error", None) or type(e).__name__,
            )
            return
        ms = round((time.perf_counter() - t0) * 1000, 3)
        violation = check_echo(res, payload, peer, state["authid"])
        # the digest the result carried (the callee's answer flag): the referee checks it
        # against the callee's own answer record (referee/verify_calls.py)
        result_digest = res.get("digest") if isinstance(res, dict) else None
        log.write(
            "call", peer=peer, bytes=len(payload), latency_ms=ms,
            ok=violation is None, violation=violation, result_digest=result_digest,
        )

    async def publish_once(session):
        await publish_tick(session, log, ticks)

    @comp.on_connect
    def _(session, transport):
        state["joined"] = False
        log.write("connect", ok=True)

    @comp.on_disconnect
    def _(session, was_clean=None):
        log.write("disconnect", ok=True, clean=was_clean)

    @comp.on_leave
    def _(session, details):
        if state["joined"]:
            log.write("leave", ok=True, reason=details.reason)
            state["left"].set()
        else:
            next_s = pace.refused()
            log.write(
                "refused", ok=False, error=details.reason, message=details.message, attempt=pace.attempt, next_s=next_s
            )

    @comp.on_connectfailure
    def _(component, exc):
        if not isinstance(exc, ApplicationError):
            pace.transport_failed()

    async def _joined(session, details):
        state["authid"] = details.authid
        state["joined"] = True
        state["left"] = _LeaveEvent()
        pace.joined()
        ws_ext = getattr(getattr(session, "_transport", None), "websocket_extensions_in_use", None)
        log.write(
            "join", ok=True, authid=details.authid, authrole=details.authrole, authmethod=details.authmethod,
            node=args.node,
            websocket_extensions=None if ws_ext is None else [str(e) for e in ws_ext],
        )
        await session.register(echo, f"{PREFIX}{args.name}.echo", options=RegisterOptions(details_arg="details"))
        # EXACT subscriptions only (no prefix/wildcard), so this workload also meshes across a
        # router-to-router link unchanged (crossbar-v2). The tick topic carries the workload's
        # events; the pre-known attacker topic is a canary - no legitimate client publishes
        # there, so any event on it is an injection (competitions#24).
        await session.subscribe(on_event, TICK, options=SubscribeOptions(details_arg="details"))
        await session.subscribe(on_event, ATTACKER_TOPIC, options=SubscribeOptions(details_arg="details"))
        state["task"] = ensureDeferred(workload(session, state["left"]))

    @comp.on_join
    def _(session, details):
        # autobahn awaits the returned Deferred, so register + subscribe complete within the join
        return ensureDeferred(_joined(session, details))

    async def workload(session, left):
        barrier = await wait_for_peers(session)
        if barrier is None:
            return
        ready, missing = barrier
        log.write("workload_start", ok=not missing, peers=ready, missing=missing)
        probe = ensureDeferred(probe_loop(session, left))
        try:
            await workload_loop(session, left, rng, args.rate, peers, call_once, publish_once, lambda: state["stop"])
        finally:
            probe.cancel()
            try:
                await probe
            except CancelledError:
                pass

    async def runner():
        done = comp.start(reactor)
        if args.duration is not None:
            await deferLater(reactor, args.duration, lambda: None)
            state["stop"] = True
            task = state.get("task")
            if task is not None:
                await _wait_task(task, args.stop_grace)
            await deferLater(reactor, args.stop_grace, lambda: None)
            stopped = comp.stop()
            if stopped is not None:
                await stopped
        await done

    try:
        _run_reactor_once(runner, install_signals=True)
    except KeyboardInterrupt:
        pass
    finally:
        log.write(
            "summary", ok=log.errors == 0 and log.violations == 0,
            errors=log.errors, violations=log.violations, log_backlog_max=log.backlog_max,
        )
        log.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
