from __future__ import annotations

import fcntl
import os
import socket
import threading
import time
from collections.abc import Iterator

import pytest
import uvicorn
from fastapi.testclient import TestClient

from texas2step.app import create_app
from texas2step.config import Location, Settings


@pytest.fixture
def settings(tmp_path) -> Settings:
    return Settings(
        server_id="t1",
        server_name="Test One",
        server_location="Testville",
        results_path=str(tmp_path / "results.db"),
        clients_file=str(tmp_path / "clients.db"),
        cpu_file=str(tmp_path / "cpu.db"),
        locations=[Location(id="peer", name="Peer", url="https://peer.example")],
    )


@pytest.fixture
def client(settings: Settings) -> Iterator[TestClient]:
    with TestClient(create_app(settings)) as c:
        yield c


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def free_port() -> int:
    return _free_port()


@pytest.fixture(scope="session")
def live_server(tmp_path_factory) -> Iterator[str]:
    """A real uvicorn server on loopback, for engine and WebRTC round trips. It binds port
    0 itself: a port probed and let go first could go to another xdist worker meanwhile."""
    db = tmp_path_factory.mktemp("db")
    settings = Settings(
        results_path=str(db / "r.db"),
        clients_file=str(db / "c.db"),
        cpu_file=str(db / "cpu.db"),
        allow_any_target=True,
    )
    server = uvicorn.Server(
        uvicorn.Config(create_app(settings), host="127.0.0.1", port=0, log_level="warning")
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not server.started:
        if time.monotonic() > deadline:
            raise RuntimeError("server did not start")
        time.sleep(0.05)
    yield f"http://127.0.0.1:{server.servers[0].sockets[0].getsockname()[1]}"
    server.should_exit = True
    thread.join(timeout=10)


@pytest.fixture(autouse=True)
def one_at_a_time(request: pytest.FixtureRequest, tmp_path_factory) -> Iterator[None]:
    """Under xdist, the tests of one xdist_group run one at a time: they share fixed ports
    (tests/test_rtc.py). --dist loadgroup should put a group on one worker, but pytest 9.2
    ignores the group that pytest-xdist 3.8 gives it, so a lock does the job. The lock covers
    the test and its function-scoped fixtures only."""
    mark = request.node.get_closest_marker("xdist_group")
    if mark is None or "PYTEST_XDIST_WORKER" not in os.environ:
        yield
        return
    name = mark.args[0] if mark.args else mark.kwargs["name"]
    # Each worker's basetemp is in the run's own, so all of the run's workers share the lock.
    path = tmp_path_factory.getbasetemp().parent / f"{name}.lock"
    with path.open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield
