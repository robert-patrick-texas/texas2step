"""The UDP probe's DTLS: the server's WebRTC answerer agrees on DTLS 1.3 with a client that
offers it, as Chromium and `texas2step run` do (docs/security.md, On the wire)."""

from __future__ import annotations

import asyncio

from aiortc import RTCConfiguration, RTCPeerConnection, RTCSessionDescription

from texas2step.rtc import RtcEcho


async def test_the_answerer_agrees_on_dtls_1_3():
    # No port range: the OS chooses the ports, so this runs beside the other tests.
    echo = RtcEcho([], max_sessions=1, timeout=60)
    pc = RTCPeerConnection(RTCConfiguration(iceServers=[]))
    try:
        channel = pc.createDataChannel("probe", ordered=False, maxRetransmits=0)
        opened = asyncio.Event()
        channel.on("open", opened.set)
        await pc.setLocalDescription(await pc.createOffer())
        answer = await echo.answer(pc.localDescription.sdp)
        await pc.setRemoteDescription(RTCSessionDescription(answer["sdp"], answer["type"]))
        await asyncio.wait_for(opened.wait(), 10)
        # Both ends: the client, and the server's side of the session.
        for end in (pc, echo.sessions[answer["id"]].pc):
            assert end.sctp is not None
            ssl = end.sctp.transport._ssl
            assert ssl is not None and ssl.get_protocol_version_name() == "DTLSv1.3"
    finally:
        await pc.close()
        await echo.stop()
