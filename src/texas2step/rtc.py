"""Server side of the UDP probe: a WebRTC data-channel echo.

Browsers cannot send raw UDP, but a WebRTC data channel opened with
``ordered: false, maxRetransmits: 0`` is delivered over SCTP/DTLS/UDP without
retransmission, so a packet the network drops stays dropped. The client sends
numbered probes on the ``probe`` channel; we echo each one and keep receive/transmit
counters, and which of the numbers arrived, so the client can tell exactly which probes it
lost on the way here and which on the way back, by asking on the reliable ``control``
channel. Echoes are unchanged unless the client asks for stamps: then each carries the
time it arrived here and how many probes had, so the client can time each direction.

By default the OS picks the UDP ports. Given a port range, every host socket of an
answered session is bound inside it instead, so a firewall can allow exactly that range.
"""

from __future__ import annotations

import asyncio
import contextlib
import contextvars
import errno
import ipaddress
import json
import logging
import random
import re
import secrets
import socket
import struct
import time
from dataclasses import dataclass, field
from typing import Any

log = logging.getLogger(__name__)

try:
    from aioice import Candidate, Connection
    from aioice.candidate import candidate_foundation, candidate_priority
    from aioice.ice import StunProtocol, server_reflexive_candidate
    from aiortc import (
        RTCConfiguration,
        RTCIceServer,
        RTCPeerConnection,
        RTCSessionDescription,
        rtcicetransport,
    )

    AVAILABLE = True
except ImportError:  # pragma: no cover - exercised only on installs without aiortc
    AVAILABLE = False


class RtcUnavailable(RuntimeError):
    pass


class RtcBusy(RuntimeError):
    pass


# The port range for ICE connections created while answering an offer (None: any port).
_PORT_RANGE: contextvars.ContextVar[tuple[int, int] | None] = contextvars.ContextVar(
    "rtc_port_range", default=None
)
_RCVBUF = 256 * 1024  # the receive buffer aioice gives its own sockets
# With stamps on, an echo carries the server's clock when the probe arrived (ms) and the
# probes received so far, this one included, after the client's u32 sequence and f64 time.
STAMP = struct.Struct("<dI")
STAMP_AT = 12
SEQ = struct.Struct("<I")  # the client's sequence number, at the start of each probe
# Which probes arrived, by sequence number: a session keeps the last SEEN_KEPT numbers up to
# the highest, about five minutes of a Video call (which a client asks about every second
# or so), and an answer lists at most SEEN_RUNS runs of missing ones.
SEEN_KEPT = 1 << 17
SEEN_RUNS = 1000
HELD_KEPT = 4096  # the latest probes held back, not echoed, at a traffic limit
# Monitor's profiles. Path probes are small and uncounted, as they always were. Voice and
# video sessions count toward a traffic limit; past it a session is held to path probes.
PROFILES = ("path", "voice", "video")
PATH_BYTES = 64
VOICE_BYTES = 300  # the largest voice packet Monitor sends; its video packets are larger
LIMIT_CHECK = 5.0  # seconds between checks that a counted session is still within a limit
# A traffic limit counts what the network carries for voice and video sessions: each UDP
# datagram, both ways, with its IP and UDP headers. The datagrams hold the probes, their
# echoes and SCTP's acknowledgements, in DTLS. Clients send different numbers of them.
HEADERS = {4: 20 + 8, 6: 40 + 8}
# t2s's WebRTC library (pion/sctp 1.12.2) gives up each probe as soon as it sends it. So on
# each acknowledgement while probes are in flight, it tells this server to skip them, with
# a FORWARD-TSN, though they arrived. aiortc acknowledges each one, as RFC 3758 section
# 3.6 advises in case an acknowledgement was lost, and t2s answers with another. Over a
# round trip longer than the 20 ms between a call's packets, they did so 530 times a
# second. This server acknowledges such a stale FORWARD-TSN at most once each
# STALE_SACK_EVERY seconds. Each probe, and each FORWARD-TSN that skips one, still gets
# its own at once.
STALE_SACK_EVERY = 0.2
# A browser offers its own addresses as random "<uuid>.local" names. Resolving one takes a
# multicast DNS query on this server's network, in plain text, and finds nothing unless the
# browser is on that network: each such name held up the answer by aioice's 1-second wait.
# They are left out; the browser's connectivity checks reach this server either way, and
# it learns the browser's address from them (a peer-reflexive candidate).
MDNS_CANDIDATE = re.compile(
    r"^a=candidate:\S+ \d+ \S+ \d+ \S+\.local \d+ [^\r\n]*\r?\n", re.M | re.I
)
END_OF_CANDIDATES = re.compile(r"^a=end-of-candidates\r?\n", re.M)


def without_mdns(sdp: str) -> str:
    """The offer without the candidates a browser names by multicast DNS.

    An offer left with none loses its end-of-candidates too. Firefox sends one: aioice
    would take the empty list as final, drop the stream's only component, and answer
    with no candidates of its own, so no UDP session could open. Without it, aioice waits
    for the browser's checks, as with Chrome, which sends none.
    """
    sdp = MDNS_CANDIDATE.sub("", sdp)
    if not re.search(r"^a=candidate:", sdp, re.M):
        sdp = END_OF_CANDIDATES.sub("", sdp)
    return sdp


def _tsn_at_or_after(a: int, b: int) -> bool:
    """Whether SCTP sequence number ``a`` is ``b`` or later, as 32-bit numbers wrap."""
    return (a - b) % (1 << 32) < (1 << 31)


def quiet_stale_forward_tsn(sctp: Any) -> None:
    """Have an aiortc SCTP transport acknowledge a stale FORWARD-TSN at most once each
    STALE_SACK_EVERY seconds (see there). Leaves the transport as it was if aiortc
    changed."""
    receive = getattr(sctp, "_receive_forward_tsn_chunk", None)
    if receive is None or not hasattr(sctp, "_sack_needed"):
        log.debug("aiortc's SCTP has no FORWARD-TSN handler to wrap")
        return
    last = -STALE_SACK_EVERY

    async def receive_forward_tsn(chunk: Any) -> None:
        nonlocal last
        needed = sctp._sack_needed  # set already by data in the same packet
        received = getattr(sctp, "_last_received_tsn", None)
        stale = received is not None and _tsn_at_or_after(received, chunk.cumulative_tsn)
        await receive(chunk)
        if stale and not needed:
            now = time.monotonic()
            if now - last < STALE_SACK_EVERY:
                sctp._sack_needed = False
            else:
                last = now

    sctp._receive_forward_tsn_chunk = receive_forward_tsn


def _bind_in_range(address: str, ports: tuple[int, int]) -> socket.socket | None:
    """A UDP socket bound to ``address`` on a free port in ``ports``, or None.

    Ports are tried from a random offset so concurrent sessions, and the worker processes
    sharing the range, rarely contend. A port in use is skipped; any other error means
    this address cannot be bound at all.
    """
    low, high = ports
    span = high - low + 1
    offset = random.randrange(span)
    family = socket.AF_INET6 if ":" in address else socket.AF_INET
    try:
        sock = socket.socket(family, socket.SOCK_DGRAM)
    except OSError as exc:
        log.info("could not open a UDP socket for %s: %s", address, exc)
        return None
    try:
        for i in range(span):
            try:
                sock.bind((address, low + (offset + i) % span))
            except OSError as exc:
                if exc.errno != errno.EADDRINUSE:
                    raise
            else:
                return sock
        log.warning("UDP ports %d-%d are all in use on %s", low, high, address)
    except OSError as exc:
        log.info("could not bind %s in %d-%d: %s", address, low, high, exc)
    sock.close()
    return None


if AVAILABLE:

    class _PortRangeConnection(Connection):
        """An aioice ``Connection`` that can keep its host candidates in a port range.

        aioice binds every host socket to port 0, and aiortc has no option to change that.
        A connection created while ``_PORT_RANGE`` is set binds its host sockets here
        instead and leaves the STUN and TURN candidates to aioice. Without a range it
        behaves like its base class.

        Closing is aioice's own: from 0.12.1, which pyproject.toml requires, close() stops
        the checks under way before it closes their sockets, starts no more, and ends
        connect() even while it still waits for the browser's candidates. Before, a
        session closed during its checks left its worker checking every 20 ms for good.
        """

        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, **kwargs)
            self.port_range = _PORT_RANGE.get()

        async def get_component_candidates(
            self,
            component: int,
            addresses: list[str],
            timeout: int = 5,  # noqa: ASYNC109 - the signature aioice calls
        ) -> list[Candidate]:
            if self.port_range is None:
                return await super().get_component_candidates(component, addresses, timeout)

            loop = asyncio.get_running_loop()
            hosts: list[tuple[StunProtocol, Candidate]] = []
            for address in addresses:
                sock = _bind_in_range(address, self.port_range)
                if sock is None:
                    continue
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, _RCVBUF)
                _, protocol = await loop.create_datagram_endpoint(
                    lambda: StunProtocol(self), sock=sock
                )
                host, port = sock.getsockname()[:2]
                candidate = Candidate(
                    foundation=candidate_foundation("host", "udp", host),
                    component=component,
                    transport="udp",
                    priority=candidate_priority(component, "host"),
                    host=host,
                    port=port,
                    type="host",
                )
                protocol.local_candidate = candidate
                hosts.append((protocol, candidate))
            if addresses and not hosts:
                low, high = self.port_range
                raise RtcBusy(f"no free UDP port in {low}-{high}")
            self._protocols += [protocol for protocol, _ in hosts]
            candidates = [candidate for _, candidate in hosts]

            # With no addresses, aioice still gathers a relayed (TURN) candidate, whose
            # socket only talks to the TURN server. Server-reflexive (STUN) candidates are
            # learned through the host sockets, so they are gathered here.
            relay = super().get_component_candidates(component, [], timeout)
            stun = self.stun_server
            reflexive = [
                asyncio.wait_for(server_reflexive_candidate(protocol, stun), timeout)
                for protocol, candidate in hosts
                if stun and ipaddress.ip_address(candidate.host).version == 4
            ]
            relayed, *found = await asyncio.gather(relay, *reflexive, return_exceptions=True)
            if isinstance(relayed, list):
                candidates += relayed
            candidates += [result[0] for result in found if isinstance(result, tuple)]
            return candidates


class Seen:
    """Which of a session's probes arrived, by the client's sequence number.

    Numbers before the first that arrived are known too: none of them did, until the
    record has to forget its oldest, beyond SEEN_KEPT below the highest. ``held`` are
    those that arrived but weren't echoed: past a traffic limit, or a Video call's video
    while the host is busy.
    """

    def __init__(self) -> None:
        self.base = 0  # the sequence number of the first bit of ``bits``
        self.bits = bytearray()
        self.top = -1  # the highest that arrived
        self.since = 0  # known from here up: raised as the oldest are forgotten
        self.held: dict[int, None] = {}  # in the order held, the oldest let go first

    def add(self, seq: int) -> None:
        if seq < self.since:
            return
        if self.top < 0:
            self.base = seq - seq % 8
        if seq < self.base:  # before the first that arrived, overtaken by it
            grow = (self.base - seq + 7) // 8
            if len(self.bits) + grow > SEEN_KEPT // 8:
                return
            self.bits[:0] = bytes(grow)
            self.base -= grow * 8
        i = seq - self.base
        if i >= SEEN_KEPT:  # forget the oldest: half the record at a time
            drop = (i - SEEN_KEPT // 2) // 8
            del self.bits[:drop]
            self.base += drop * 8
            self.since = self.base
            i = seq - self.base
        if i // 8 >= len(self.bits):
            self.bits.extend(bytes(i // 8 + 1 - len(self.bits)))
        self.bits[i // 8] |= 1 << i % 8
        self.top = max(self.top, seq)

    def hold(self, seq: int) -> None:
        self.held[seq] = None
        if len(self.held) > HELD_KEPT:
            del self.held[next(iter(self.held))]

    def arrived(self, seq: int) -> bool:
        i = seq - self.base
        return 0 <= i < len(self.bits) * 8 and bool(self.bits[i // 8] >> i % 8 & 1)

    def answer(self, start: int) -> dict[str, Any]:
        """From ``start`` (or as far back as the record goes, ``from``) to the highest that
        arrived (``to``): the runs of numbers that never did, and those held back, each as
        [first, last]. With more than SEEN_RUNS runs missing, ``to`` stops before the first
        left out, and ``more`` says the client should ask again from after it."""
        start = max(start, self.since)
        missing: list[list[int]] = []
        to, more = self.top, False
        seq = start
        while seq <= self.top:
            i = seq - self.base
            if i >= 0 and i % 8 == 0 and seq + 7 <= self.top and self.bits[i // 8] == 0xFF:
                seq += 8  # eight in a row arrived
                continue
            if not self.arrived(seq):
                if missing and missing[-1][1] == seq - 1:
                    missing[-1][1] = seq
                elif len(missing) == SEEN_RUNS:
                    to, more = seq - 1, True
                    break
                else:
                    missing.append([seq, seq])
            seq += 1
        held: list[list[int]] = []
        for seq in sorted(s for s in self.held if start <= s <= to):
            if held and held[-1][1] == seq - 1:
                held[-1][1] = seq
            else:
                held.append([seq, seq])
        return {
            "op": "seen",
            "from": start,
            "to": to,
            "missing": missing,
            "held": held,
            "more": more,
        }


@dataclass
class Session:
    id: str
    pc: Any
    created: float = field(default_factory=time.monotonic)
    last_seen: float = field(default_factory=time.monotonic)
    rx: int = 0
    tx: int = 0
    rx_bytes: int = 0
    bytes_in: int = 0  # every probe's bytes each way, which "reset" leaves: for clients.py
    bytes_out: int = 0
    client: str | None = None  # the page's or CLI run's session (clients.py)
    stamp: bool = False
    whose: str | None = None  # the client's kind for a traffic limit (traffic.TrafficMeter.kind)
    ip: str | None = None  # with access codes, the client's address: a block set by hand ends it
    issued: int | None = None  # ...and when its pass was issued: ending passes ends it
    profile: str = "path"
    limited: bool = False  # held to path probes by a traffic limit
    voice_only: bool = False  # a Video call held to its Voice call while the host is busy
    control: Any = None  # the control channel, to tell the client of a limit reached
    seen: Seen = field(default_factory=Seen)  # which probes arrived, by sequence number
    ending: float | None = None  # when it was told session_max_runtime is up
    wire: tuple[int, int] = (0, 0)  # datagrams' bytes sent and received, as last counted

    def counters(self) -> dict[str, int]:
        return {"rx": self.rx, "tx": self.tx, "rx_bytes": self.rx_bytes}

    def datagrams(self) -> tuple[int, int] | None:
        """The bytes the session's UDP datagrams carried so far, sent and received, with
        their IP and UDP headers. None if aioice can't say."""
        # aioice counts each candidate pair's datagrams, and keeps the pairs after a close.
        # aiortc has no public way to its connection, as in addresses().
        try:
            pairs = self.pc.sctp.transport.transport._connection.get_statistics()
            sent = received = 0
            for pair in pairs:
                header = HEADERS[6 if ":" in pair.local_candidate.host else 4]
                sent += pair.bytes_sent + header * pair.packets_sent
                received += pair.bytes_received + header * pair.packets_received
        except Exception:
            return None
        return sent, received

    def addresses(self) -> dict[str, Any]:
        """Both ends of the UDP path ICE chose: the client as this server sees it (after
        any NAT), and this server's own address. Nulls until the path is up."""
        found: dict[str, Any] = {"ip": None, "port": None, "server_ip": None, "server_port": None}
        # aiortc has no public accessor for the selected pair; aioice keeps the nominated
        # pair per component. Guarded, so a change in either library gives nulls, not errors.
        try:
            pair = self.pc.sctp.transport.transport._connection._nominated.get(1)
            if pair is not None:
                found["ip"], found["port"] = pair.remote_addr
                found["server_ip"], found["server_port"] = pair.local_addr
        except Exception:
            pass
        return found


class RtcEcho:
    def __init__(
        self,
        ice_servers: list[str],
        max_sessions: int,
        timeout: float,
        enabled: bool = True,
        port_range: tuple[int, int] | None = None,
        voice: bool = True,
        video: bool = True,
        max_runtime: float = 0,
    ) -> None:
        self.enabled = enabled and AVAILABLE
        self.offered = {"path": True, "voice": voice, "video": video}  # monitor_voice, _video
        self.meter: Any = None  # a traffic.TrafficMeter, when the server has a traffic limit
        self.blocks: Any = None  # lockouts.HandBlocks: a block set by hand ends a session
        self.cpu: Any = None  # cpu.CpuMonitor: other work on the host may refuse Video calls
        self.probes = 0  # probes taken in since the worker started, for cpu.py
        self._replies: set[asyncio.Future[None]] = set()
        self.ice_servers = ice_servers
        self.max_sessions = max_sessions
        self.timeout = timeout
        self.max_runtime = max_runtime  # session_max_runtime; 0, none
        self.port_range = port_range
        self.sessions: dict[str, Session] = {}
        self._reaper: asyncio.Task[None] | None = None
        if self.enabled and port_range is not None:
            # aiortc builds its ICE connections from this module-level name. Outside
            # answer(), the subclass behaves like aioice's own.
            rtcicetransport.Connection = _PortRangeConnection  # ty: ignore[invalid-assignment]

    def start(self) -> None:
        if self.enabled and self._reaper is None:
            self._reaper = asyncio.create_task(self._reap())

    async def stop(self) -> None:
        if self._reaper:
            self._reaper.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._reaper
            self._reaper = None
        await asyncio.gather(*(self._close(s) for s in list(self.sessions.values())))

    def counted(self, session: Session) -> bool:
        """Whether a traffic limit counts this session's voice or video traffic."""
        return (
            self.meter is not None
            and session.whose is not None
            and self.meter.counted_for(session.whose)
        )

    def count(self, session: Session) -> None:
        """Give a traffic limit what the session's datagrams carried since the last call,
        if it counts the session's profile now. A path profile's bytes are passed over.
        Call it before the profile changes, and before the session closes."""
        if self.meter is None or (now := session.datagrams()) is None:
            return
        sent, received = (max(0, n - before) for n, before in zip(now, session.wire, strict=True))
        session.wire = now
        if (sent or received) and session.profile != "path" and self.counted(session):
            self.meter.add(session.whose, sent=sent, received=received)

    def past_limit(self) -> dict[str, Any] | None:
        """The site's notice while a traffic limit is reached, as a refused test gets it;
        None within it. Reads the limit's file: call it off the event loop."""
        meter = self.meter
        return meter.notice() if meter is not None and meter.refusal(*meter.periods()) else None

    async def choose(self, session: Session, name: Any) -> dict[str, Any]:
        """The reply to {"op": "profile", "name": …}: whether the session may run it."""
        if name not in PROFILES:
            return {
                "op": "profile",
                "ok": False,
                "reason": f"expected one of {', '.join(PROFILES)}",
            }
        if not self.offered[name]:
            return {"op": "profile", "ok": False, "reason": f"this server doesn't offer {name}"}
        counted = name != "path" and self.counted(session)
        if counted and (notice := await asyncio.to_thread(self.past_limit)):
            return {"op": "profile", "ok": False, "reason": "traffic limit", **notice}
        if name == "video" and self.cpu is not None and self.cpu.refusing():
            return {"op": "profile", "ok": False, "reason": "server busy", **self.cpu.notice()}
        self.count(session)
        session.profile = name
        session.limited = session.voice_only = False
        return {"op": "profile", "ok": True, "name": name}

    async def _reply(self, channel: Any, session: Session, name: Any) -> None:
        reply = await self.choose(session, name)
        with contextlib.suppress(Exception):
            channel.send(json.dumps(reply))

    async def answer(
        self,
        sdp: str,
        kind: str = "offer",
        whose: str | None = None,
        ip: str | None = None,
        issued: int | None = None,
        client: str | None = None,
    ) -> dict[str, str]:
        if not self.enabled:
            raise RtcUnavailable("WebRTC probing is disabled or aiortc is not installed")
        if len(self.sessions) >= self.max_sessions:
            raise RtcBusy("too many concurrent probe sessions")

        # An explicit (possibly empty) list: given None, aiortc falls back to a public
        # STUN server, which an internal deployment should not contact unasked.
        config = RTCConfiguration(iceServers=[RTCIceServer(urls=url) for url in self.ice_servers])
        pc = RTCPeerConnection(configuration=config)
        session = Session(
            id=secrets.token_urlsafe(8), pc=pc, whose=whose, ip=ip, issued=issued, client=client
        )
        self.sessions[session.id] = session

        @pc.on("datachannel")
        def on_datachannel(channel: Any) -> None:
            if channel.label == "probe":

                @channel.on("message")
                def on_probe(message: bytes | str) -> None:
                    now = time.monotonic()
                    self.probes += 1
                    session.rx += 1
                    session.rx_bytes += len(message)
                    session.bytes_in += len(message)
                    session.last_seen = now
                    numbered = isinstance(message, bytes) and len(message) >= SEQ.size
                    seq = SEQ.unpack_from(message)[0] if numbered else None
                    if seq is not None:
                        session.seen.add(seq)
                    if (session.limited and len(message) > PATH_BYTES) or (
                        session.voice_only and len(message) > VOICE_BYTES
                    ):
                        # Past a traffic limit only path probes are echoed, and while the
                        # host is busy a Video call's video isn't.
                        if seq is not None:
                            session.seen.hold(seq)
                        return
                    end = STAMP_AT + STAMP.size
                    if session.stamp and isinstance(message, bytes) and len(message) >= end:
                        stamp = STAMP.pack(now * 1000, session.rx & 0xFFFFFFFF)
                        message = message[:STAMP_AT] + stamp + message[end:]
                    channel.send(message)
                    session.tx += 1
                    session.bytes_out += len(message)

            elif channel.label == "control":
                session.control = channel

                @channel.on("message")
                def on_control(message: bytes | str) -> None:
                    session.last_seen = time.monotonic()
                    try:
                        request = json.loads(message)
                    except ValueError:
                        return
                    op = request.get("op")
                    if op == "stats":
                        channel.send(json.dumps({"op": "stats", **session.counters()}))
                    elif op == "addr":
                        channel.send(json.dumps({"op": "addr", **session.addresses()}))
                    elif op == "reset":
                        session.rx = session.tx = session.rx_bytes = 0
                        session.seen = Seen()
                        channel.send(json.dumps({"op": "reset"}))
                    elif op == "seen":
                        start = request.get("from")
                        ok = isinstance(start, int) and not isinstance(start, bool) and start >= 0
                        channel.send(json.dumps(session.seen.answer(start if ok else 0)))
                    elif op == "stamp":
                        session.stamp = True
                        channel.send(json.dumps({"op": "stamp"}))
                    elif op == "profile":
                        task = asyncio.ensure_future(
                            self._reply(channel, session, request.get("name"))
                        )
                        self._replies.add(task)
                        task.add_done_callback(self._replies.discard)

        @pc.on("connectionstatechange")
        async def on_state() -> None:
            if pc.connectionState in {"failed", "closed"}:
                await self._close(session)

        # The ICE connection is created by setRemoteDescription, in this task's context.
        token = _PORT_RANGE.set(self.port_range)
        try:
            await pc.setRemoteDescription(RTCSessionDescription(sdp=without_mdns(sdp), type=kind))
            await pc.setLocalDescription(await pc.createAnswer())
            if pc.sctp is not None:
                quiet_stale_forward_tsn(pc.sctp)
        except Exception:
            await self._close(session)
            raise
        finally:
            _PORT_RANGE.reset(token)
        return {"id": session.id, "sdp": pc.localDescription.sdp, "type": pc.localDescription.type}

    async def _close(self, session: Session) -> None:
        if self.sessions.pop(session.id, None) is not None:
            self.count(session)
            with contextlib.suppress(Exception):
                await session.pc.close()

    async def hold(self) -> None:
        """Past a traffic limit, hold the sessions it counts to path probes, and say why.
        While the host is busy with other work, hold Video calls to their Voice call."""
        if self.cpu is not None and self.cpu.refusing():
            for session in self.sessions.values():
                if session.profile == "video":
                    session.profile = "voice"
                    session.voice_only = True
                    # A page from before 2.12.0 knows no "to", and goes on with path probes.
                    reply = {"op": "limit", "to": "voice", **self.cpu.notice()}
                    with contextlib.suppress(Exception):
                        session.control.send(json.dumps(reply))
        counted = [s for s in self.sessions.values() if s.profile != "path" and self.counted(s)]
        if not counted or not (notice := await asyncio.to_thread(self.past_limit)):
            return
        for session in counted:
            self.count(session)
            session.profile = "path"
            session.limited = True
            with contextlib.suppress(Exception):
                session.control.send(json.dumps({"op": "limit", **notice}))

    async def _reap(self) -> None:
        while True:
            await asyncio.sleep(LIMIT_CHECK)
            for session in list(self.sessions.values()):
                self.count(session)
            await self.hold()
            now = time.monotonic()
            for session in list(self.sessions.values()):
                idle = now - session.last_seen
                if idle > self.timeout or (session.rx == 0 and now - session.created > 30):
                    log.debug("closing idle rtc session %s", session.id)
                    await self._close(session)
                elif session.ip and self.blocks is not None and await self.blocks.cover(session.ip):
                    log.debug("closing rtc session %s: %s is blocked", session.id, session.ip)
                    await self._close(session)
                elif (
                    session.issued is not None
                    and self.blocks is not None
                    and session.issued <= await self.blocks.ended()
                ):
                    log.debug("closing rtc session %s: its pass was ended", session.id)
                    await self._close(session)
                elif self.max_runtime and now - session.created > self.max_runtime:
                    await self._end(session, now)

    async def _end(self, session: Session, now: float) -> None:
        """At session_max_runtime: tell the client why, so it doesn't open another session
        in its place, then close it on the reaper's next round."""
        if session.ending is not None:
            log.debug("closing rtc session %s: session_max_runtime", session.id)
            await self._close(session)
            return
        session.ending = now
        reply = {"op": "ended", "reason": "runtime", "seconds": self.max_runtime}
        with contextlib.suppress(Exception):
            session.control.send(json.dumps(reply))
