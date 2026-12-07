"""The browser's engine (web/src/engine) on the cases t2s is checked against too: what the
Python engine makes of them (tests/methodology-cases.json)."""

import json
import math
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
CASES = ROOT / "tests" / "methodology-cases.json"
ESBUILD = ROOT / "web" / "node_modules" / ".bin" / "esbuild"
NODE = shutil.which("node")

pytestmark = pytest.mark.skipif(
    not (NODE and ESBUILD.exists()), reason="needs Node and web/node_modules (make web)"
)

ENTRY = """
import { readFileSync } from "node:fs";
import { jitter, percentile, summarize, summarizeThroughput } from "ENGINE/stats.ts";
import { callQuality, place, rpm } from "ENGINE/quality.ts";

const cases = JSON.parse(readFileSync(process.argv[2], "utf8"));
const got = {
  percentile: cases.percentile.map((c) => percentile(c.values, c.q)),
  jitter: cases.jitter.map((c) => jitter(c.values)),
  summarize: cases.summarize.map((c) => summarize(c.samples, c.lost, c.keep_samples)),
  summarize_throughput: cases.summarize_throughput.map((c) =>
    summarizeThroughput(c.bins, c.bin_ms, c.seconds),
  ),
  place: cases.place.map((c) => place(c.packets, c.seen, c.upstream)),
  call_quality: cases.call_quality.map((c) => callQuality(c.loss)),
  rpm: cases.rpm.map((c) => rpm(c.samples)),
};
process.stdout.write(JSON.stringify(got));
"""


@pytest.fixture(scope="module")
def browser(tmp_path_factory) -> dict[str, list]:
    """What the browser's engine makes of each case."""
    tmp = tmp_path_factory.mktemp("web-engine")
    entry = tmp / "entry.mjs"
    entry.write_text(ENTRY.replace("ENGINE", (ROOT / "web" / "src" / "engine").as_posix()))
    bundle = tmp / "bundle.mjs"
    subprocess.run(
        [
            str(ESBUILD),
            str(entry),
            "--bundle",
            "--format=esm",
            "--platform=node",
            f"--outfile={bundle}",
        ],
        check=True,
        capture_output=True,
    )
    node = [NODE or "node", str(bundle), str(CASES)]
    out = subprocess.run(node, check=True, capture_output=True, text=True)
    return json.loads(out.stdout)


def differences(got, want, at: str = "") -> list[str]:
    """How got differs from want: the same keys, nulls and lists, figures within a part
    in a billion (as t2s's cases.Diff)."""
    if isinstance(want, dict):
        if not isinstance(got, dict):
            return [f"{at}: got {got!r}, want an object"]
        out = []
        for key in sorted(set(want) | set(got)):
            if key not in got:
                out.append(f"{at}.{key}: missing, want {want[key]!r}")
            elif key not in want:
                out.append(f"{at}.{key}: got {got[key]!r}, which the Python engine leaves out")
            else:
                out += differences(got[key], want[key], f"{at}.{key}")
        return out
    if isinstance(want, list):
        if not isinstance(got, list) or len(got) != len(want):
            return [f"{at}: got {got!r}, want {want!r}"]
        return [
            d
            for i, (g, w) in enumerate(zip(got, want, strict=True))
            for d in differences(g, w, f"{at}[{i}]")
        ]
    if isinstance(want, bool) or want is None or isinstance(want, str):
        return [] if got == want else [f"{at}: got {got!r}, want {want!r}"]
    if isinstance(got, bool) or not isinstance(got, int | float):
        return [f"{at}: got {got!r}, want {want!r}"]
    return (
        []
        if math.isclose(got, want, rel_tol=1e-9, abs_tol=1e-9)
        else [f"{at}: got {got}, want {want}"]
    )


@pytest.mark.parametrize(
    "kind",
    ["percentile", "jitter", "summarize", "summarize_throughput", "place", "call_quality", "rpm"],
)
def test_the_browser_engine_does_as_the_python_engine(browser, kind):
    cases = json.loads(CASES.read_text())[kind]
    found = [
        f"case {i}{d}"
        for i, (got, case) in enumerate(zip(browser[kind], cases, strict=True))
        for d in differences(got, case["want"])
    ]
    assert not found, "\n".join(found[:12])


PATH_ENTRY = """
import { udpPath } from "ENGINE/loss.ts";

const cases = JSON.parse(process.argv[2]);
const found = cases.map((rows) => udpPath(new Map(rows.map((row) => [row.id, row]))));
process.stdout.write(JSON.stringify(found));
"""


def test_the_udp_path_keeps_the_dtls_when_the_browser_hides_the_address(tmp_path):
    # Chromium hides a peer-reflexive candidate's address, as when the server answers
    # from an address it didn't announce. Diag still shows the DTLS version and cipher.
    transport = {
        "id": "T",
        "type": "transport",
        "selectedCandidatePairId": "P",
        "tlsVersion": "FEFC",
        "dtlsCipher": "TLS_AES_256_GCM_SHA384",
    }
    pair = {"id": "P", "type": "candidate-pair", "remoteCandidateId": "R", "localCandidateId": "L"}
    mine = {"id": "L", "type": "local-candidate", "candidateType": "host", "address": "192.0.2.7"}
    host = {"id": "R", "type": "remote-candidate", "candidateType": "host"}
    shown = {**host, "address": "198.51.100.4", "port": 443}
    hidden = {**host, "candidateType": "prflx", "address": "", "port": 29136}
    dtls = {"version": "DTLS 1.3", "cipher": "TLS_AES_256_GCM_SHA384"}
    cases = [
        [transport, pair, mine, shown],
        [transport, pair, mine, hidden],
        [{**transport, "tlsVersion": None, "dtlsCipher": None}, pair, mine, hidden],
        [],
    ]
    entry = tmp_path / "entry.mjs"
    entry.write_text(PATH_ENTRY.replace("ENGINE", (ROOT / "web" / "src" / "engine").as_posix()))
    bundle = tmp_path / "bundle.mjs"
    esbuild = [str(ESBUILD), str(entry), "--bundle", "--format=esm", "--platform=node"]
    # net.ts reads the page's address as it loads; Node has no document.
    esbuild.append('--banner:js=globalThis.document ??= { baseURI: "https://example.net/" };')
    subprocess.run([*esbuild, f"--outfile={bundle}"], check=True, capture_output=True)
    node = [NODE or "node", str(bundle), json.dumps(cases)]
    found = json.loads(subprocess.run(node, check=True, capture_output=True, text=True).stdout)
    assert found == [
        {
            "address": "198.51.100.4",
            "port": 443,
            "family": "IPv4",
            "local": "192.0.2.7",
            "dtls": dtls,
        },
        {"address": None, "port": 29136, "family": None, "local": "192.0.2.7", "dtls": dtls},
        None,
        None,
    ]
