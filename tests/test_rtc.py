"""The UDP probe's port range: server sockets stay inside it, sessions still connect, and
an exhausted range is refused rather than spilling onto other ports."""

from __future__ import annotations

import asyncio
import gc
import ipaddress
import json
import re
from collections.abc import AsyncIterator
from typing import Any

import pytest
from aioice import Candidate, stun
from aiortc import RTCConfiguration, RTCPeerConnection, RTCSessionDescription

from texas2step import rtc
from texas2step.app import create_app
from texas2step.config import Settings
from texas2step.rtc import RtcBusy, RtcEcho, without_mdns

# Below Linux's default ephemeral range (32768-60999), so no OS-chosen port lands here.
RANGE = (29100, 29199)
# The tests here bind and probe fixed UDP ports, 29100-29209. Under make test's workers they
# run one at a time (tests/conftest.py), so two tests never take the same port.
pytestmark = pytest.mark.xdist_group("rtc-ports")
CANDIDATE = re.compile(r"^a=candidate:\S+ \d+ udp \d+ \S+ (\d+) typ (\w+)", re.M)


def candidates(sdp: str) -> list[tuple[int, str]]:
    return [(int(port), kind) for port, kind in CANDIDATE.findall(sdp)]


def in_range(port: int, ports: tuple[int, int] = RANGE) -> bool:
    return ports[0] <= port <= ports[1]


@pytest.fixture
async def peers() -> AsyncIterator[list[RTCPeerConnection]]:
    made: list[RTCPeerConnection] = []
    yield made
    await asyncio.gather(*(pc.close() for pc in made))


async def offer(peers: list[RTCPeerConnection]) -> tuple[RTCPeerConnection, Any]:
    pc = RTCPeerConnection(RTCConfiguration(iceServers=[]))
    peers.append(pc)
    channel = pc.createDataChannel("probe", ordered=False, maxRetransmits=0)
    await pc.setLocalDescription(await pc.createOffer())
    return pc, channel


async def test_sessions_bind_inside_the_range_and_echo(peers):
    echo = RtcEcho([], max_sessions=4, timeout=60, port_range=RANGE)
    echo.start()
    try:
        pc, channel = await offer(peers)
        answer = await echo.answer(pc.localDescription.sdp)
        server = candidates(answer["sdp"])
        assert server and all(in_range(port) for port, _ in server)
        # Connections made outside answer(), like this client, keep OS-chosen ports.
        assert not any(in_range(port) for port, _ in candidates(pc.localDescription.sdp))

        opened = asyncio.Event()
        echoed: asyncio.Future[Any] = asyncio.get_running_loop().create_future()
        channel.on("open", opened.set)
        channel.on("message", lambda m: echoed.done() or echoed.set_result(m))
        await pc.setRemoteDescription(RTCSessionDescription(answer["sdp"], answer["type"]))
        await asyncio.wait_for(opened.wait(), 10)
        channel.send(b"probe-1")
        assert await asyncio.wait_for(echoed, 5) == b"probe-1"
    finally:
        await echo.stop()


async def test_control_channel_reports_both_ends_of_the_udp_path(peers):
    echo = RtcEcho([], max_sessions=4, timeout=60, port_range=RANGE)
    echo.start()
    try:
        pc = RTCPeerConnection(RTCConfiguration(iceServers=[]))
        peers.append(pc)
        pc.createDataChannel("probe", ordered=False, maxRetransmits=0)
        control = pc.createDataChannel("control")
        await pc.setLocalDescription(await pc.createOffer())
        answer = await echo.answer(pc.localDescription.sdp)

        opened = asyncio.Event()
        replies: asyncio.Queue[Any] = asyncio.Queue()
        control.on("open", opened.set)
        control.on("message", lambda m: replies.put_nowait(json.loads(m)))
        await pc.setRemoteDescription(RTCSessionDescription(answer["sdp"], answer["type"]))
        await asyncio.wait_for(opened.wait(), 10)
        control.send(json.dumps({"op": "addr"}))
        got = await asyncio.wait_for(replies.get(), 5)
        assert got["op"] == "addr"
        # The client end as the server sees it, and the server's own socket in the range.
        ipaddress.ip_address(got["ip"].split("%")[0])
        ipaddress.ip_address(got["server_ip"].split("%")[0])
        assert isinstance(got["port"], int) and in_range(got["server_port"])
    finally:
        await echo.stop()


async def test_stamps_on_request(peers):
    from texas2step.rtc import STAMP, STAMP_AT

    echo = RtcEcho([], max_sessions=4, timeout=60, port_range=RANGE)
    echo.start()
    try:
        pc = RTCPeerConnection(RTCConfiguration(iceServers=[]))
        peers.append(pc)
        probe = pc.createDataChannel("probe", ordered=False, maxRetransmits=0)
        control = pc.createDataChannel("control")
        await pc.setLocalDescription(await pc.createOffer())
        answer = await echo.answer(pc.localDescription.sdp)

        opened = asyncio.Event()
        replies: asyncio.Queue[Any] = asyncio.Queue()
        echoes: asyncio.Queue[bytes] = asyncio.Queue()
        control.on("open", opened.set)
        control.on("message", lambda m: replies.put_nowait(json.loads(m)))
        probe.on("message", echoes.put_nowait)
        await pc.setRemoteDescription(RTCSessionDescription(answer["sdp"], answer["type"]))
        await asyncio.wait_for(opened.wait(), 10)

        body = bytes(range(40))
        probe.send(body)  # unchanged until asked
        assert await asyncio.wait_for(echoes.get(), 5) == body
        control.send(json.dumps({"op": "stamp"}))
        assert await asyncio.wait_for(replies.get(), 5) == {"op": "stamp"}
        probe.send(body)
        stamped = await asyncio.wait_for(echoes.get(), 5)
        # The client's own header and padding stay; the server's clock and count go between.
        assert len(stamped) == len(body)
        assert stamped[:STAMP_AT] == body[:STAMP_AT]
        assert stamped[STAMP_AT + STAMP.size :] == body[STAMP_AT + STAMP.size :]
        at, count = STAMP.unpack_from(stamped, STAMP_AT)
        assert count == 2 and at > 0
        probe.send(b"short")  # too short to carry a stamp: echoed as it came
        assert await asyncio.wait_for(echoes.get(), 5) == b"short"
    finally:
        await echo.stop()


def test_seen_keeps_which_probes_arrived():
    from texas2step.rtc import SEEN_KEPT, Seen

    seen = Seen()
    for seq in (9, 10, 12, 3, 16, 17, 18, 19, 20, 21, 22, 23, 24, 30):
        seen.add(seq)  # 3 overtaken by 9, the first to arrive: kept all the same
    assert seen.answer(0) == {
        "op": "seen",
        "from": 0,
        "to": 30,
        "missing": [[0, 2], [4, 8], [11, 11], [13, 15], [25, 29]],
        "held": [],
        "more": False,
    }
    seen.hold(12)
    assert seen.answer(10) | {"op": "seen"} == {
        "op": "seen",
        "from": 10,
        "to": 30,
        "missing": [[11, 11], [13, 15], [25, 29]],
        "held": [[12, 12]],
        "more": False,
    }
    assert Seen().answer(0)["to"] == -1  # none yet: every probe sent went missing so far

    # Far enough ahead, the oldest are forgotten: an answer starts where the record does.
    far = Seen()
    for seq in range(0, SEEN_KEPT + 100, 2):
        far.add(seq)
    answer = far.answer(0)
    assert answer["from"] == far.since > 0 and far.top == SEEN_KEPT + 98
    assert len(far.bits) <= SEEN_KEPT // 8
    # Every other one missing: the answer lists SEEN_RUNS runs, and stops before the next.
    assert len(answer["missing"]) == rtc.SEEN_RUNS and answer["more"]
    assert answer["to"] == answer["missing"][-1][1] + 1


async def test_seen_on_request(peers):
    echo = RtcEcho([], max_sessions=4, timeout=60, port_range=RANGE)
    echo.start()
    try:
        pc = RTCPeerConnection(RTCConfiguration(iceServers=[]))
        peers.append(pc)
        probe = pc.createDataChannel("probe", ordered=False, maxRetransmits=0)
        control = pc.createDataChannel("control")
        await pc.setLocalDescription(await pc.createOffer())
        answer = await echo.answer(pc.localDescription.sdp)

        opened = asyncio.Event()
        replies: asyncio.Queue[Any] = asyncio.Queue()
        echoes: asyncio.Queue[bytes] = asyncio.Queue()
        control.on("open", opened.set)
        control.on("message", lambda m: replies.put_nowait(json.loads(m)))
        probe.on("message", echoes.put_nowait)
        await pc.setRemoteDescription(RTCSessionDescription(answer["sdp"], answer["type"]))
        await asyncio.wait_for(opened.wait(), 10)

        for seq in (0, 1, 3, 6):  # 2, 4 and 5 never sent: lost on the way there
            probe.send(seq.to_bytes(4, "little") + bytes(20))
            await asyncio.wait_for(echoes.get(), 5)
        control.send(json.dumps({"op": "seen", "from": 0}))
        got = await asyncio.wait_for(replies.get(), 5)
        assert got == {
            "op": "seen",
            "from": 0,
            "to": 6,
            "missing": [[2, 2], [4, 5]],
            "held": [],
            "more": False,
        }
        control.send(json.dumps({"op": "seen", "from": "x"}))  # not a number: from 0
        assert (await asyncio.wait_for(replies.get(), 5))["from"] == 0
        control.send(json.dumps({"op": "reset"}))
        await asyncio.wait_for(replies.get(), 5)
        control.send(json.dumps({"op": "seen", "from": 0}))
        assert (await asyncio.wait_for(replies.get(), 5))["to"] == -1
    finally:
        await echo.stop()


class FakeMeter:
    """A traffic limit that counts outsiders, and is reached when `past` is set."""

    def __init__(self) -> None:
        self.past = False
        self.added: list[tuple[str, int, int]] = []

    def counted_for(self, kind: str) -> bool:
        return kind == "outside"

    def periods(self) -> tuple[None, None]:
        return None, None

    def refusal(self, *_: Any) -> object | None:
        return object() if self.past else None

    def notice(self) -> dict[str, Any]:
        return {
            "detail": "Testing temporarily disabled.",
            "message": "Testing temporarily disabled.",
            "url": None,
        }

    def add(self, kind: str, sent: int = 0, received: int = 0) -> None:
        self.added.append((kind, sent, received))


async def test_profiles_count_toward_a_traffic_limit(peers):
    echo = RtcEcho([], max_sessions=4, timeout=60, port_range=RANGE, video=False)
    echo.meter = meter = FakeMeter()
    echo.start()
    try:
        pc = RTCPeerConnection(RTCConfiguration(iceServers=[]))
        peers.append(pc)
        probe = pc.createDataChannel("probe", ordered=False, maxRetransmits=0)
        control = pc.createDataChannel("control")
        await pc.setLocalDescription(await pc.createOffer())
        answer = await echo.answer(pc.localDescription.sdp, whose="outside")

        opened = asyncio.Event()
        replies: asyncio.Queue[Any] = asyncio.Queue()
        echoes: asyncio.Queue[bytes] = asyncio.Queue()
        control.on("open", opened.set)
        control.on("message", lambda m: replies.put_nowait(json.loads(m)))
        probe.on("message", echoes.put_nowait)
        await pc.setRemoteDescription(RTCSessionDescription(answer["sdp"], answer["type"]))
        await asyncio.wait_for(opened.wait(), 10)

        async def ask(name: str) -> dict[str, Any]:
            control.send(json.dumps({"op": "profile", "name": name}))
            return await asyncio.wait_for(replies.get(), 5)

        # Path probes, as before: echoed and not counted, nor is the DTLS handshake.
        session = echo.sessions[answer["id"]]
        probe.send(bytes(64))
        assert await asyncio.wait_for(echoes.get(), 5) == bytes(64)
        echo.count(session)
        assert meter.added == []
        # This server withholds video; voice is counted both ways, datagram by datagram.
        assert (await ask("video"))["ok"] is False
        assert await ask("voice") == {"op": "profile", "ok": True, "name": "voice"}
        probe.send(bytes(200))
        await asyncio.wait_for(echoes.get(), 5)
        echo.count(session)
        [(kind, sent, received)] = meter.added
        # Sent: the echo and an acknowledgement; received: the probe. Each datagram adds
        # SCTP, DTLS and 28 bytes of IPv4 and UDP headers.
        assert kind == "outside"
        assert 200 + 2 * 28 < sent < 1000
        assert 200 + 28 < received < 1000
        # Past the limit: the client is told, and only path probes come back, uncounted.
        meter.past = True
        await echo.hold()
        told = await asyncio.wait_for(replies.get(), 5)
        assert told["op"] == "limit" and told["message"] == "Testing temporarily disabled."
        counted = len(meter.added)
        probe.send(bytes(200))
        probe.send(bytes(64))
        assert await asyncio.wait_for(echoes.get(), 5) == bytes(64)
        assert echoes.empty()
        refused = await ask("voice")
        assert refused["ok"] is False and refused["reason"] == "traffic limit"
        echo.count(session)
        assert len(meter.added) == counted
    finally:
        await echo.stop()


def test_a_limit_counts_each_datagram_with_its_headers():
    from types import SimpleNamespace as NS

    from texas2step.rtc import Session

    def session(whose: str, *pairs: tuple[str, int, int, int, int]) -> Session:
        stats = [
            NS(
                local_candidate=NS(host=host),
                bytes_sent=bs,
                packets_sent=ps,
                bytes_received=br,
                packets_received=pr,
            )
            for host, bs, ps, br, pr in pairs
        ]
        connection = NS(get_statistics=lambda: stats)
        return Session(
            id=whose,
            pc=NS(sctp=NS(transport=NS(transport=NS(_connection=connection)))),
            whose=whose,
        )

    echo = RtcEcho([], max_sessions=1, timeout=60)
    echo.meter = meter = FakeMeter()
    # The handshake and path probes are passed over; a voice call's datagrams count, each
    # with 28 bytes of IPv4 and UDP headers, or 48 of IPv6 and UDP.
    s = session("outside", ("192.0.2.1", 3000, 6, 2000, 5))
    echo.count(s)
    assert meter.added == []
    s.profile = "voice"
    s.pc.sctp.transport.transport._connection.get_statistics = lambda: [
        NS(
            local_candidate=NS(host="192.0.2.1"),
            bytes_sent=3500,
            packets_sent=8,
            bytes_received=2250,
            packets_received=6,
        ),
        NS(
            local_candidate=NS(host="2001:db8::1"),
            bytes_sent=100,
            packets_sent=1,
            bytes_received=0,
            packets_received=0,
        ),
    ]
    echo.count(s)
    assert meter.added == [("outside", 500 + 2 * 28 + 100 + 48, 250 + 28)]
    echo.count(s)  # nothing new
    assert len(meter.added) == 1
    # A session the limit doesn't count, and one whose connection can't say, add nothing.
    inside = session("inside", ("192.0.2.1", 3000, 6, 2000, 5))
    inside.profile = "video"
    echo.count(inside)
    unknown = Session(id="u", pc=object(), whose="outside", profile="voice")
    echo.count(unknown)
    assert len(meter.added) == 1 and unknown.wire == (0, 0)


async def test_a_stale_forward_tsn_gets_one_acknowledgement_at_most():
    from aiortc.rtcsctptransport import ForwardTsnChunk, tsn_minus_one

    # t2s's pion tells the server to skip probes that already arrived, on every
    # acknowledgement. Answering each such FORWARD-TSN made the two ping-pong.
    echo = RtcEcho([], max_sessions=1, timeout=60)
    pc = RTCPeerConnection(RTCConfiguration(iceServers=[]))
    try:
        probe = pc.createDataChannel("probe", ordered=False, maxRetransmits=0)
        opened = asyncio.Event()
        echoes: asyncio.Queue[bytes] = asyncio.Queue()
        probe.on("open", opened.set)
        probe.on("message", echoes.put_nowait)
        await pc.setLocalDescription(await pc.createOffer())
        answer = await echo.answer(pc.localDescription.sdp)
        await pc.setRemoteDescription(RTCSessionDescription(answer["sdp"], answer["type"]))
        await asyncio.wait_for(opened.wait(), 10)
        probe.send(bytes(64))
        await asyncio.wait_for(echoes.get(), 5)
        await asyncio.sleep(rtc.STALE_SACK_EVERY + 0.1)
        server = echo.sessions[answer["id"]].pc.sctp.transport.transport._connection

        def sent() -> int:
            return sum(pair.packets_sent for pair in server.get_statistics())

        before = sent()
        assert pc.sctp is not None
        stale = ForwardTsnChunk()
        stale.cumulative_tsn = tsn_minus_one(pc.sctp._local_tsn)  # the probe, which arrived
        for _ in range(10):
            await pc.sctp._send_chunk(stale)
        await asyncio.sleep(0.1)
        assert sent() - before == 1
        # Later, one more gets its acknowledgement, in case the last one was lost.
        await asyncio.sleep(rtc.STALE_SACK_EVERY)
        await pc.sctp._send_chunk(stale)
        await asyncio.sleep(0.1)
        assert sent() - before == 2
    finally:
        await pc.close()
        await echo.stop()


async def test_profiles_a_server_withholds():
    from texas2step.rtc import Session

    # monitor_voice = false and monitor_video = false: path only.
    echo = RtcEcho([], max_sessions=1, timeout=60, voice=False, video=False)
    session = Session(id="x", pc=object())
    for name in ("voice", "video"):
        assert await echo.choose(session, name) == {
            "op": "profile",
            "ok": False,
            "reason": f"this server doesn't offer {name}",
        }
    assert await echo.choose(session, "path") == {"op": "profile", "ok": True, "name": "path"}
    # Voice without video.
    echo = RtcEcho([], max_sessions=1, timeout=60, video=False)
    assert (await echo.choose(session, "voice"))["ok"] is True
    assert (await echo.choose(session, "video"))["ok"] is False


def test_addresses_are_null_before_a_path_exists():
    from texas2step.rtc import Session

    assert Session(id="x", pc=object()).addresses() == {
        "ip": None,
        "port": None,
        "server_ip": None,
        "server_port": None,
    }


async def test_exhausted_range_is_refused(peers):
    echo = RtcEcho([], max_sessions=4, timeout=60, port_range=(29200, 29200))
    try:
        first, _ = await offer(peers)
        second, _ = await offer(peers)
        await echo.answer(first.localDescription.sdp)
        with pytest.raises(RtcBusy, match="29200-29200"):
            await echo.answer(second.localDescription.sdp)
        assert len(echo.sessions) == 1
    finally:
        await echo.stop()


class StunServer(asyncio.DatagramProtocol):
    """Answers binding requests with the sender's address, as a STUN server would."""

    def connection_made(self, transport: Any) -> None:
        self.transport = transport

    def datagram_received(self, data: bytes, addr: tuple[str, int]) -> None:
        request = stun.parse_message(data)
        response = stun.Message(stun.Method.BINDING, stun.Class.RESPONSE, request.transaction_id)
        response.attributes["XOR-MAPPED-ADDRESS"] = addr
        self.transport.sendto(bytes(response), addr)


async def test_stun_candidates_come_from_the_ranged_sockets(peers):
    loop = asyncio.get_running_loop()
    transport, _ = await loop.create_datagram_endpoint(StunServer, local_addr=("0.0.0.0", 0))
    stun_port = transport.get_extra_info("sockname")[1]
    echo = RtcEcho([f"stun:127.0.0.1:{stun_port}"], max_sessions=4, timeout=60, port_range=RANGE)
    try:
        pc, _ = await offer(peers)
        answer = await echo.answer(pc.localDescription.sdp)
        server = candidates(answer["sdp"])
        assert "srflx" in {kind for _, kind in server}
        assert all(in_range(port) for port, _ in server)
    finally:
        await echo.stop()
        transport.close()


async def test_a_connection_closed_during_its_checks_sends_nothing_more():
    # Before 0.12.1, aioice kept starting the checks still waiting after a close, and left
    # those under way to retry: each send then went to a closed socket, an error asyncio
    # raises into the check, logged once nothing holds the task. Closing ends connect()
    # too: nothing cancels it, as nothing does on a server. aioice's own Connection, as a
    # session without a port range uses.
    errors: list[dict[str, Any]] = []
    loop = asyncio.get_running_loop()
    loop.set_exception_handler(lambda _, context: errors.append(context))
    try:
        conn = rtc.Connection(ice_controlling=True, use_ipv6=False)
        await conn.gather_candidates()
        conn.remote_username, conn.remote_password = "peer", "password-nobody-checks"
        for port in range(29200, 29210):  # nothing listens there
            await conn.add_remote_candidate(
                Candidate(str(port), 1, "udp", 1, "127.0.0.1", port, "host")
            )
        await conn.add_remote_candidate(None)
        connecting = asyncio.create_task(conn.connect())
        await asyncio.sleep(0.05)  # a few checks under way, the rest waiting
        await conn.close()
        with pytest.raises(ConnectionError):
            await asyncio.wait_for(connecting, 1)
        await asyncio.sleep(1.2)  # past the first retransmissions
        del conn, connecting  # a task's error is logged once nothing holds the task
        gc.collect()
        assert errors == []
    finally:
        loop.set_exception_handler(None)


async def test_a_connection_closed_before_any_check_arrives_stops_connecting():
    # Chrome's offer names its addresses by mDNS, which the server leaves out, and never
    # says its candidates have ended; when its UDP never arrives there is nothing to
    # check. Before aioice 0.12.1, connect() then woke every 20 ms for as long as the
    # worker ran, the session long closed: idle workers at 40% of a core after a day of
    # such offers.
    conn = rtc.Connection(ice_controlling=False, use_ipv6=False)
    await conn.gather_candidates()
    conn.remote_username, conn.remote_password = "peer", "password-nobody-checks"
    connecting = asyncio.create_task(conn.connect())
    await asyncio.sleep(0.1)
    assert not connecting.done()  # waiting for the browser's checks, as it should
    await conn.close()
    with pytest.raises(ConnectionError):
        await asyncio.wait_for(connecting, 1)


async def test_a_session_closed_while_checking_leaves_nothing_running(peers, monkeypatch):
    # The reaper closes a session that never sent a probe after 30 s; a block, a failed
    # connection or the server's stop close it too. Without a port range, as by default,
    # aiortc keeps aioice's own Connection.
    monkeypatch.setattr(rtc.rtcicetransport, "Connection", rtc.Connection)
    echo = RtcEcho([], max_sessions=4, timeout=60)
    assert rtc.rtcicetransport.Connection is rtc.Connection
    pc, _ = await offer(peers)
    sdp = pc.localDescription.sdp
    lost = re.sub(r"^a=(candidate:.*|end-of-candidates)\r?\n", "", sdp, flags=re.M)
    answer = await echo.answer(lost)
    session = echo.sessions[answer["id"]]
    await asyncio.sleep(0.2)
    # With no remote candidate, aiortc 1.17 stays "new" while aioice connects; older
    # releases said "checking" at once.
    assert session.pc.iceConnectionState in {"new", "checking"}

    def connecting() -> int:
        def awaits(coro: Any) -> bool:
            while coro is not None:
                if getattr(coro, "__qualname__", "") == "Connection.connect":
                    return True
                coro = getattr(coro, "cr_await", None)
            return False

        return sum(awaits(task.get_coro()) for task in asyncio.all_tasks())

    assert connecting() == 1
    await echo._close(session)
    await asyncio.sleep(0.2)
    assert connecting() == 0
    await echo.stop()


def test_settings_reach_the_echo(tmp_path):
    settings = Settings(results_path=str(tmp_path / "r.db"), rtc_port_min=50000, rtc_port_max=50999)
    assert create_app(settings).state.rtc.port_range == (50000, 50999)
    assert create_app(settings).state.rtc.max_runtime == 0
    settings = Settings(results_path=str(tmp_path / "r.db"), session_max_runtime=3600)
    assert create_app(settings).state.rtc.max_runtime == 3600
    assert create_app(Settings(results_path=str(tmp_path / "r.db"))).state.rtc.port_range is None


def test_offers_lose_their_mdns_candidates_only():
    offer = (
        "v=0\r\n"
        "a=candidate:1 1 udp 2122260223 1750fd45-5a12-4c1b-ab08-0b86318abc2c.local 41398"
        " typ host generation 0\r\n"
        "a=candidate:2 1 UDP 2122194687 192.0.2.10 50000 typ host\r\n"
        "a=candidate:3 1 udp 1686052607 203.0.113.9 61000 typ srflx raddr 0.0.0.0 rport 0\r\n"
        "a=candidate:4 1 udp 2122129151 2E34B8D9-578C-401A-8A52-E29978BDB7F9.LOCAL 46985"
        " typ host\r\n"
        "a=end-of-candidates\r\n"
    )
    got = without_mdns(offer)
    assert ".local" not in got.lower()
    assert "192.0.2.10 50000" in got and "203.0.113.9 61000" in got
    assert got.endswith("a=end-of-candidates\r\n")


def test_an_offer_of_mdns_candidates_only_keeps_ice_open():
    # Firefox: host candidates by name only, and end-of-candidates. Left in, the empty list
    # made aioice answer with no candidates at all.
    offer = (
        "m=application 9 UDP/DTLS/SCTP webrtc-datachannel\r\n"
        "a=candidate:0 1 UDP 2122187007 1aa86bc4-5b66-435e-a15a-5e051c804bb9.local 52501"
        " typ host\r\n"
        "a=candidate:2 1 TCP 2105458943 1aa86bc4-5b66-435e-a15a-5e051c804bb9.local 9"
        " typ host tcptype active\r\n"
        "a=end-of-candidates\r\n"
        "a=setup:actpass\r\n"
    )
    got = without_mdns(offer)
    assert "a=candidate" not in got and "end-of-candidates" not in got
    assert got.endswith("a=setup:actpass\r\n")


async def test_an_offer_without_candidates_still_opens(peers):
    """Firefox's offer, once its .local names are out: no candidates, but end-of-candidates.
    The server answers with its own, learns the browser's address from its checks, and
    echoes."""
    echo = RtcEcho([], max_sessions=4, timeout=60, port_range=RANGE)
    echo.start()
    try:
        pc, channel = await offer(peers)
        lines = [x for x in pc.localDescription.sdp.splitlines() if not x.startswith("a=candidate")]
        at = next(
            i
            for i, x in enumerate(lines)
            if x.startswith("a=end-of-candidates") or x.startswith("a=setup")
        )
        lines = [x for x in lines if not x.startswith("a=end-of-candidates")]
        sdp = "\r\n".join([*lines[:at], "a=end-of-candidates", *lines[at:]]) + "\r\n"
        answer = await echo.answer(sdp)
        assert candidates(answer["sdp"])

        opened = asyncio.Event()
        echoed: asyncio.Future[Any] = asyncio.get_running_loop().create_future()
        channel.on("open", opened.set)
        channel.on("message", lambda m: echoed.done() or echoed.set_result(m))
        await pc.setRemoteDescription(RTCSessionDescription(answer["sdp"], answer["type"]))
        await asyncio.wait_for(opened.wait(), 10)
        channel.send(b"probe-1")
        assert await asyncio.wait_for(echoed, 5) == b"probe-1"
    finally:
        await echo.stop()


async def test_a_block_set_by_hand_ends_open_sessions(peers, monkeypatch):
    covered: set[str] = set()

    class Blocks:
        async def cover(self, ip: str) -> bool:
            return ip in covered

    monkeypatch.setattr(rtc, "LIMIT_CHECK", 0.05)  # the reaper's round, every few seconds
    echo = RtcEcho([], max_sessions=4, timeout=60, port_range=RANGE)
    echo.blocks = Blocks()
    echo.start()
    try:
        for ip in ("203.0.113.9", "198.51.100.8"):
            pc, _ = await offer(peers)
            await echo.answer(pc.localDescription.sdp, ip=ip)
        unwatched, _ = await offer(peers)  # no access codes: not watched
        await echo.answer(unwatched.localDescription.sdp)
        covered.add("203.0.113.9")
        for _ in range(100):
            if len(echo.sessions) == 2:
                break
            await asyncio.sleep(0.02)
        assert sorted(str(s.ip) for s in echo.sessions.values()) == ["198.51.100.8", "None"]
    finally:
        await echo.stop()


async def test_ending_passes_ends_the_sessions_opened_with_them(peers, monkeypatch):
    ended = 0.0

    class Ends:
        async def cover(self, ip: str) -> bool:
            return False

        async def ended(self) -> float:
            return ended

    monkeypatch.setattr(rtc, "LIMIT_CHECK", 0.05)
    echo = RtcEcho([], max_sessions=4, timeout=60, port_range=RANGE)
    echo.blocks = Ends()
    echo.start()
    try:
        for issued in (1_000_000, 1_000_200, None):  # None: inside, with no pass to end
            pc, _ = await offer(peers)
            await echo.answer(pc.localDescription.sdp, ip="203.0.113.9", issued=issued)
        ended = 1_000_100.0
        for _ in range(100):
            if len(echo.sessions) == 2:
                break
            await asyncio.sleep(0.02)
        assert sorted(str(s.issued) for s in echo.sessions.values()) == ["1000200", "None"]
    finally:
        await echo.stop()


async def test_a_session_ends_at_session_max_runtime_and_says_why(peers, monkeypatch):
    monkeypatch.setattr(rtc, "LIMIT_CHECK", 0.05)
    echo = RtcEcho([], max_sessions=4, timeout=60, port_range=RANGE, max_runtime=0.5)
    echo.start()
    try:
        pc = RTCPeerConnection(RTCConfiguration(iceServers=[]))
        peers.append(pc)
        pc.createDataChannel("probe", ordered=False, maxRetransmits=0)
        control = pc.createDataChannel("control")
        await pc.setLocalDescription(await pc.createOffer())
        answer = await echo.answer(pc.localDescription.sdp)
        notices: asyncio.Queue[Any] = asyncio.Queue()
        control.on("message", lambda m: notices.put_nowait(json.loads(m)))
        await pc.setRemoteDescription(RTCSessionDescription(answer["sdp"], answer["type"]))
        # Told why first, so the page stops rather than open another session...
        got = await asyncio.wait_for(notices.get(), 10)
        assert got == {"op": "ended", "reason": "runtime", "seconds": 0.5}
        # ...then closed on the reaper's next round.
        for _ in range(100):
            if not echo.sessions:
                break
            await asyncio.sleep(0.02)
        assert not echo.sessions
    finally:
        await echo.stop()
