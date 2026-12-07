# Roadmap

What is being considered, and what each release has shipped. The ideas aren't scheduled
or promised: one goes into a release when it's needed, and moves to
[Done](#done), checked, under that release.

## Ideas

### Measurements

Tests that say how a connection will feel to the people using it, not only how fast it
is. Call quality, responsiveness, one stream and Monitor's call profiles came in
[2.1.0](#210-2026-10-24), rate limits in [2.10.0](#2100-2026-10-30), and Device-bound
results in [2.14.0](#2140-2026-10-31).

- [ ] **Where is the problem?** A guided comparison of a nearby or internal server with a
  distant one: if both are bad, it's the local network or Wi-Fi; if only the distant one
  is, it's the WAN or the ISP. It would build on the server picker and Monitor's
  two-server mode.
- [ ] **A path trace from the server.** For the service desk only: the server traces the
  path back to the caller's address with `tracepath`, which needs no privileges, and shows
  each hop and the largest packet the path carries. Rate-limited, and only toward the
  caller who asks.
- [ ] **The UDP ports call apps use.** A STUN responder on ports the operator chooses,
  such as Teams' 3478 to 3481, would show whether a network lets calls through on UDP or
  makes them fall back to TCP. It needs a listener and firewall rules for each port.
- [ ] **DNS lookup time.** Slow or overloaded resolvers make every new site slow. A browser
  only looks up a name it hasn't cached, so each test would need a fresh name under a
  wildcard DNS record. If that zone is signed with DNSSEC, a validating resolver may
  answer fresh names from the signed wildcard it already holds (RFC 8198), without asking
  the zone's DNS server, and the test would time only the trip to the resolver. Whether it
  can depends on how the zone is signed, so check that first.

### Test page

- [ ] **HTTP/1.1 on a server with one address.** Test options choose HTTP/1.1 or HTTP/3
  through the server's [names for each HTTP version](install.md#names-for-each-http-version),
  which need an address each, or a certificate each: browsers reuse an HTTP/2 connection
  for any name on the same address that the same certificate covers. A server with one
  address and one certificate could offer HTTP/1.1 on a second HTTPS port instead, such
  as 8443, in an nginx `server` block without `http2 on`, with a setting such as
  `http1_port` and a firewall rule like 443's.

### Monitoring and alerts

Figures for the tools a network team already watches, gathered without anyone running a
test. Today a script runs t2s or the API from cron and keeps the JSON itself.

- [ ] **Test figures for Prometheus.** `/api/v1/metrics` has the server's
  [CPU figures](cpu.md#over-the-api) since [2.12.0](#2120-2026-10-31), for Prometheus
  or Grafana Agent to collect. It could carry the latest saved results by server and client
  network too, measurements between servers, the sessions `texas2step clients` lists, and
  the traffic counted toward the [traffic limits](traffic.md). To decide: which figures
  become series, and keeping the client label to a network, a /24 or /48 as lockouts count
  them, so it doesn't grow a series for every address.
- [ ] **Servers measuring each other on a schedule.** Each server already measures another
  on request (`/api/v1/measure/*`, with a pass it issues itself). A setting such as
  `mesh_minutes` would have each server measure every server in `[[locations]]` on a timer
  and keep the results, and History would show a table of each pair's latency, loss and
  call score. A full test moves gigabytes, so the frequent runs would be latency and the
  UDP probe, with throughput less often, all counted toward the traffic limits. A new
  circuit's first test would become a baseline that keeps being checked.
- [ ] **Alerts.** When a scheduled measurement crosses a threshold, such as loss over 1 % or
  a call score below Good, the server would write a warning to the journal and run a
  program the operator names, as `access_lockout_hook` does for lockouts, with the path,
  the figure and the threshold. One alert when a path goes bad and one when it recovers,
  not one for each measurement. It builds on the schedule above.

### History

- [ ] **Filters and a CSV download.** History shows the latest 200 saved tests, newest
  first, and opens one by its Result ID; `/api/v1/results` pages back through them by time.
  Filters by date, server and client network, and a CSV download of what they show, would
  serve the desk's reports and spreadsheets. `/api/v1/results` could take the same filters,
  and `format=csv`.

### Security

- [ ] **Diag's UDP rows and the access code.** Each UDP row sets up its session through
  the page's own name, then keeps to one address family. A visitor inside
  `internal_networks` over IPv6 but outside over IPv4 sees the IPv4 UDP row answering
  while that family's HTTP and WebSocket rows say Restricted: the setup passed over IPv6,
  and UDP packets have no access check of their own. No one else gains by it, since only
  a browser the server already accepts can set up a session. Setting up each row through
  its family's own name, where the server has one, would check each family on its own, as
  the Test page and Monitor do. The cost: a family whose TCP path is broken couldn't set
  up its UDP row either.
- [ ] **The desk's tools by key, not only by address.** History, saved results, the
  current code, blocks, `/api/v1/measure/*`, `/api/v1/clients` and the API explorer go to
  any address in `internal_networks`. Behind a NAT address shared with people who aren't
  trusted, that is everyone behind it, and a desk member behind such an address gets none
  of them. A key would prove who is asking, from wherever. (Servers measuring each other
  need none: each issues itself a pass, see
  [Measuring between servers](access.md#measuring-between-servers).)
  [Support phrases](access.md#support-phrases) now cover a desk member's browser outside:
  History, saved results and the code, by a phrase for each person or one the desk
  shares, named in the journal at each use. Keys would still serve scripts and
  dashboards, and the desk's other tools: blocks, measurements, the clients, the CPU and
  the API explorer.
  - **Keys the desk issues:** `texas2step access apikey issue --name Wallboard --scope desk`
    prints one once, such as `t2s_<id>.<scope>.<issued>.<signature>`: when it was issued,
    not when it runs out, signed with a key derived from the shared access key, as requests
    between servers are, so every server with the access key takes it without a database.
    As with passes, how long a key lasts is decided when it is checked, by a setting such
    as `apikey_days`, so shortening it shortens the keys already given. Scopes: `test`
    (what a pass allows), `desk` (reading History, results, the code, the clients),
    `admin` (blocks, ending passes, measurements). The server that issues a key records its
    id and name, for `apikey list`; checking one needs no record.
  - **Ending them:** `texas2step access apikey end` refuses every key issued before now, on
    every server, as `access passes --end` does for passes: one no-earlier-than time, sent
    to the other servers, in place of a list of keys still within their lifetime.
    `apikey revoke <id>` for one that leaked, where the others should keep working. The
    journal names the key at each use of the desk's tools.
  - **Who carries one:** scripts, dashboards and the command line in an
    `Authorization: Bearer` header (`TEXAS2STEP_KEY`); a browser has it entered once, as
    the access code is, and sends it to its own server only, which needs no CORS preflight.
  - **What the desk's tools ask, a setting:** `desk_access = "network"` (as now), `"key"`,
    or `"both"`, where the address narrows who may try and the key proves who it is: the
    fit for mixed networks.
  - **To decide:** keys for the whole cluster (signed, their end time shared) or each
    server's own (stored, hashed); the lifetime's default; whether `test` keys replace
    standing phrases for automation; what the page shows a desk member without a key, and
    entering one on a phone; whether `"both"` becomes the default.

### Updates

[`texas2step update`](install.md#with-texas2step-update) could also:

- [ ] **Roll back when its check fails.** The install script checks that the new version
  answers, directly and through nginx, and stops with an error when it doesn't. It could
  then reinstall the previous version, which means keeping that version's package.
- [ ] **Leave new major versions to an operator.** The update timer installs any newer
  release whose plan changes only the package and the settings. A guard could hold back a
  new major version, such as 2.0.0, for a person to install.
- [ ] **Check signatures.** Downloads are checked against the SHA-256 digests GitHub
  publishes with each release, and `--from` against the digest built into the setup
  tool. Signing each release with a key the servers trust would also guard against a
  tampered mirror or release.

### Deployment

Ways to run a server beyond the Debian package on an Ubuntu host.

- [ ] **Let's Encrypt in the container.** The image takes a mounted certificate or makes
  a self-signed one. An ACME client in it could get and renew one for the server's name
  over `HTTP_PORT`, for servers the Internet can reach.
- [ ] **The container on a bridge network.** A setting naming the addresses the UDP test
  offers, as other WebRTC servers' "announced address", with a pinned port range
  published by `-p`, would let the image run behind Docker's NAT and on Docker Desktop.
  Visitors' IPv6 addresses would still need a bridge network with IPv6, so that Docker's
  proxy doesn't replace them.
- [ ] **cloud-init for LXC containers and virtual machines.** The package already runs
  unchanged in an Ubuntu 26.04 system container (Incus, LXD, Proxmox) or virtual machine.
  A cloud-init file in `deploy/` would install nginx, fetch the latest release, and run
  the setup tool and the install script it writes, so one file deploys a server on
  Proxmox, VMware, KVM or a cloud.
- [ ] **On Cisco switches and routers (IOx).** The container image, packaged for IOx app
  hosting on Catalyst 9300 and 9400 switches and Catalyst 8000 routers such as the 8500,
  which run it under LXC. It gets an address of its own on a VLAN, through the
  AppGigabitEthernet port on a switch or VirtualPortGroup0 on a router, so the UDP test
  works without NAT: a test endpoint in every branch with no server, for latency, loss,
  call quality, Monitor and Diag to the branch's own switch. Throughput is bounded by the
  app port and the CPU IOx allows, so measure it on a real device before saying what to
  expect. Catalyst 9000 switches need Cisco's USB 3.0 SSD and a DNA Advantage or Premier
  license for app hosting.
- [ ] **Ready-made images.** A script that builds an Incus image and a qcow2 or OVA virtual
  machine with texas2step installed, named at first boot through cloud-init.

### Command line

[t2s](t2s.md), the Go client for Linux, macOS and Windows, could also:

- [ ] **Packages for Alma, Rocky and RHEL.** t2s runs on them unchanged, since it is one
  static file. nfpm would build an .rpm (x86_64, aarch64) from the .deb's settings.
  `t2s update` would ask rpm who installed it, as it asks dpkg, and install a newer .rpm
  with dnf. To settle first:
  - signing the packages with a GPG key, as many RHEL sites require; one key could sign
    the .deb too;
  - sudo's PATH on RHEL 9 and earlier leaves out `/usr/local/bin`, so a copy there
    updates with `sudo /usr/local/bin/t2s update`;
  - SELinux labels on a t2s moved into place with `mv` rather than copied;
  - a test that installs the .rpm in Alma and Rocky containers.

  The server on RHEL would be a separate, larger job: its Python environment, nginx's
  layout, SELinux for nginx, and firewalld.
- [ ] **Be offered for download by each server**, for networks without GitHub. A server
  would serve t2s's release files from its own address, each platform's and the .debs,
  and answer as GitHub's releases API does, with each file's SHA-256, so
  `t2s update --url` could update from the server it tests. This hands t2s out to other
  computers. It isn't the server's own command line: the server's package still doesn't
  install t2s. To decide: whether the server's package carries the files, about 34 MB
  more in it and 91 MB installed, or `texas2step update` fetches them from the release
  into a folder of the server's, perhaps behind a setting. Until then the releases list
  them beside the package.
- [ ] **Be built by GitHub Actions**, with signed attestations of where each file was
  built, as the PyPI release is, so `gh attestation verify` can check a download.
- [ ] **Be signed and notarized for macOS.** The macOS files aren't signed with an Apple
  Developer ID, so one downloaded with a browser needs `xattr -d com.apple.quarantine`
  before macOS opens it. Signing and notarizing each release's with a Developer ID, from
  Apple's Developer Program, would end that; `rcodesign` does both from Linux or GitHub
  Actions, with no Mac.
- [ ] **Name who issued the server's certificate, in `t2s diag`.** A firewall that inspects
  TLS replaces the server's certificate with one from its own authority, which the
  organization's computers are set to trust, and its decrypting often slows transfers. A
  web page can't see the certificate; t2s can. `t2s diag` reports the TLS version and
  cipher today. It could also show the issuer, and whether the chain leads to a public
  authority, from a built-in copy of Mozilla's list, or only to one this computer was
  given: an inspecting firewall, or the organization's own PKI. To decide: whether the
  server should also publish a hash of its certificate, to tell those two apart, though a
  renewal can change it. (`t2s update --insecure` is for such firewalls today.)
- [ ] **Speak DTLS 1.3 on the UDP probe,** as the server and Chromium do, once its WebRTC
  library supports it. pion/dtls offers only 1.2 so far; its 1.3 is a work in progress.
  With 1.3 the handshake's certificates would travel encrypted.
- [ ] **One message less per probe in t2s's calls.** t2s's WebRTC library, pion/sctp
  1.12.2, gives up each packet as soon as it sends it when no resends are allowed. So on
  each acknowledgement that finds probes in flight, t2s sends a FORWARD-TSN, an SCTP
  message that tells the server to skip packets, though they arrived. Over a round trip
  longer than the 20 ms between a call's packets, that is about one for each probe, and a
  Voice call moves about 1.3 times what a browser's does. Since 2.19.2, the server no
  longer answers each one; before, the two traded them hundreds of times a second. The fix
  belongs in pion: give a packet up only when it would be sent again. pion/sctp
  [issue #505](https://github.com/pion/sctp/issues/505) reports it, and two open pull
  requests there fix it. Once a pion/sctp release has the fix, `make upgrade` brings it
  into t2s.
- [ ] **Wi-Fi details.** For walking a building with Monitor on a laptop: `t2s monitor`
  could show the signal strength, channel, band and access point beside its round trip and
  loss, so a loss spike shows with the signal it came with. A browser can't read these.
  Each platform has its own source: nl80211 on Linux, the WLAN API on Windows, and
  CoreWLAN on macOS, which shows the network's name and access point only to programs
  allowed Location Services.

- [ ] **MAC address on macOS and Windows for `texas2step run`.** The Python command line
  reports the MAC address of the NIC its connection leaves by on Linux, from iproute2's
  `ip` (see [This computer's address](methodology.md#this-computers-address)); t2s reports
  it on each platform, from the interface that holds the local address. The `psutil`
  library could do the same for the Python one: `psutil.net_if_addrs()` lists each
  interface's link-layer address.

### Themes

- [ ] **The themes in one file other projects can use.** Each theme is a block of CSS
  variables in `web/src/styles.css`. Light is the base, and the others restate only what
  they change: Dark sets 34 of the 48 variables, the five named themes 39, and none
  restates the status colours, the fonts or the urgent button. Each theme's own touches
  are rules on the page's parts: Federal's and Military's dark masthead, the lines under
  the header in Texas and Energy, America's frame, the backdrop patterns, Military's
  capitals. The packet grid's two green scales are in `charts/packets.ts`, and the theme
  names are listed in four places (`ui/theme.ts`, `config.py`, the inline script in
  `index.html` and `config_template.toml`).
  - **One source, in layers:** a JSON file with a version, the list of elements (each
    one's key, group, type and what it's for) and the values in three layers: a base
    every theme shares, the validated light or dark set (series colours, the packet
    scale, the default metal), then each theme's own changes. A value may name another
    element, `{accent-2}`, or that colour at an opacity, `{page@0.72}`.
  - **Flat output, no gaps:** the build works out every value and writes each theme
    complete, the same 90 elements in the same order, with `none`, `0px` or `transparent`
    where a theme draws nothing:
    - `themes.json`, with a JSON Schema that requires every element and allows no other;
    - `themes.css`, a `data-theme` block for each theme, and Light or Dark by the OS for
      Match system;
    - one CSS file for each theme;
    - a plain colour beside each gradient, for uses that can't draw one.
  - **Touches as elements:** each of these becomes an element:
    - the header's own colours, rule and line;
    - the current tab's background and underline;
    - the case of tabs and headings;
    - the backdrop's glows, pattern, mask and grain;
    - the frame's colours and widths.

    One set of rules then draws every theme, and no rule names a theme.
  - **texas2step built from it:** `web/build.mjs` writes the CSS variable blocks and the
    TypeScript list from the file. `config.py` and the inline script read the theme names
    from it, and a test checks that they agree. `styles.css` keeps the layout and
    components, and `charts/packets.ts` and `ui/link.ts` read the scale and the blend from
    variables. A browser check compares every computed value before and after, theme by
    theme.
  - **Published:** `themes.json`, its schema, `themes.css` and the files for each theme,
    on each release. Renaming or removing an element is a new major version of the file;
    adding one is a minor version.
  - **To decide:**
    - whether texas2step takes the file's element names (`--ink-secondary` for
      `--ink-2`, `--accent-1` for `--sun-1`) or the build maps them to the current ones;
    - how America's frame, which grows with texas2step's 1240px column, is written for
      other projects;
    - where the file is published: on the release only, or as a package too.

### Languages

- [ ] **Spanish.** The pages, the code screen and their messages in Spanish as well as
  English, chosen by the browser's language or a picker in the header, for service desks
  whose callers speak Spanish. Every label and message is written into the TypeScript and
  the server's page code today, so they would first move into one table per language. The
  operator's own text (`brand_notice`, `access_note`, the footer) stays as written, and the
  documentation stays in English. A large job, and each new label needs its translation
  from then on.
  - **How much:** about 650 English strings in `web/src`, most of them in `views/test.ts`,
    `help.ts`, `diag.ts`, `monitor.ts`, `api.ts` and `history.ts`. Many are sentences put
    together in code with English plurals (`session${n === 1 ? "" : "s"}`). Those become
    messages with placeholders and Spanish plural rules (`Intl.PluralRules`). The Help tab
    is the largest piece.
  - **What already helps:**
    - Results store keys, not words: a call rating is saved as `excellent` and shown as
      "Excellent". So results, the API and History stay as they are.
    - Bufferbloat grades and the units (Mbps, ms, 10s) read the same in Spanish.
    - Numbers and dates already use the browser's locale through `Intl`. They would
      follow the chosen language instead, since a Spanish browser gets "1.234,5" on the
      English page today.
  - **Step 1, the English table:** every string moves into a table, read through a
    `t("key", {n})` helper typed from that table. A key missing from the Spanish table
    then fails `tsc`, and a test checks that both tables have the same keys and
    placeholders. The pages look exactly as before, which screenshots confirm.
  - **Step 2, choosing a language:**
    - the browser's language first;
    - a picker in the header, which `header_language` hides as `header_theme` does;
    - a `default_language` setting;
    - the choice saved as `t2s.lang` and applied before first paint by the inline script,
      as the theme is;
    - `<html lang>` set to match.
  - **Step 3, the server's messages:** errors from the API that the page shows
    (`gate.ts`, `history.ts`) arrive as codes, and the page words them in the chosen
    language. The English defaults of `brand_tagline` and `access_note` are translated.
  - **Step 4, the Spanish table:** written, then checked by a fluent speaker who knows the
    technical terms (latencia, pérdida de paquetes, jitter, bufferbloat).
  - **Step 5, the layout:** Spanish runs about 15-30% longer. Every page is checked in both
    languages at 1366x768 and on a phone, with units still never wrapping.
  - **Theme labels** stay in English in the theme file (see [Themes](#themes)).
    texas2step's Spanish table names them by theme id.
  - **To decide:**
    - which Spanish: Latin American, perhaps Mexican, suits callers in Texas;
    - whether operators get Spanish versions of their own text (`[brand.es]`);
    - whether access-code words and support phrases get a Spanish list beside
      `words.txt`, since callers read them aloud to a desk;
    - whether the `texas2step` command, `t2s`, the man page and the API explorer stay in
      English, as the documentation does. The API explorer is Swagger UI, which comes in
      English only.

### Later, maybe

Worth considering, not urgent, and perhaps not needed.

- [ ] **Device-bound on Monitor.** Mark the stretches when the page ran late on Monitor's
  loss strip, as the Test page says when the device set a transfer's rate. A busy computer
  usually gives itself away first: the pointer lags, Outlook freezes, Teams stops
  responding. Symptoms like these point to the client, not the network, especially when
  no one else on the network reports them.

## Done

Newest first. Each release's notes have the details and its upgrade steps.

### [2.19.2](https://github.com/robert-patrick-texas/texas2step/releases/tag/v2.19.2) (2026-12-07)

- [x] **t2s's calls keep to their size over a long path.** Over a round trip longer than
  20 ms, t2s and the server traded FORWARD-TSN messages hundreds of times a second, so a
  t2s Voice call moved several times what a browser's does. The server now answers a
  stale one at most every 0.2 s.
- [x] **A traffic limit counts a call by the packets it really moves,** both ways, with
  their headers, for any client, not by a fixed figure for each probe.
- [x] **Diag's UDP row shows the DTLS version and cipher** even when the browser hides the
  server's address.
- [x] **An upgrade restarts texas2step once, not twice.** The install script's checks give
  up after 5 s on a server that never answers, so `texas2step update` doesn't hang there.
- [x] **Builds take only the files git tracks:** the Debian package, `make image` and
  `uv build` stop on any other file, and the documentation site follows symlinks without
  carrying a private file into it.

### [2.19.1](https://github.com/robert-patrick-texas/texas2step/releases/tag/v2.19.1) (2026-12-06)

- [x] **aiortc 1.17.2, and every part at its newest release,** with nothing held back.
  aiortc 1.17 reports the ICE state "new" while it connects, where 1.16 said "checking".
  texas2step never reads that state, so one test accepts either, rather than holding
  aiortc back.
- [x] **DTLS 1.3 for the UDP probe,** with any side that offers it, such as Chromium and
  `texas2step run`. aiortc takes it from the OpenSSL 4.1 in `cryptography` 51. The
  handshake's certificates now travel encrypted, keys are agreed with ML-KEM-768 and
  X25519 together, and each probe's datagram is 15 bytes smaller. t2s stays on DTLS 1.2,
  all that its WebRTC library, pion, speaks.
- [x] **Builds from source leave private files out:** the documentation site leaves out
  files git ignores, fails on a link to one, and stops when git is missing or refuses the
  repository. The Debian package takes only the files git tracks in `docs/`, and
  `.gitignore` covers `.claude/`.
- [x] **The package build stops when its cached Python was installed at another path,**
  instead of shipping that path in `_sysconfigdata`.

### [2.19.0](https://github.com/robert-patrick-texas/texas2step/releases/tag/v2.19.0) (2026-11-17)

- [x] **Its own Python:** the Debian package and the container image run Python 3.15 from
  `/opt/texas2step/python`, not Ubuntu's 3.14, and the package no longer depends on
  `python3`. Python's fixes, and those of the OpenSSL and SQLite in it, now come with
  texas2step's releases.
- [x] **Every component at its newest release:** `make outdated` lists what has a newer
  stable release (Python, the Python, npm and Go packages, uv's image, the workflows'
  actions, nfpm, and this machine's uv, Node and Go); `make upgrade` moves them all. A
  release that fails the tests is held back, with why, in `pyproject.toml`.
- [x] **aioice 0.12.1 required:** it ends a closed connection's checks and `connect()`
  itself, so texas2step's own fixes for that (2.4.1, 2.17.1) are gone. The subclass of
  aioice's connection is used only with a UDP port range, as before 2.17.1.

### [2.18.0](https://github.com/robert-patrick-texas/texas2step/releases/tag/v2.18.0) (2026-11-09)

- [x] **Support phrases:** a standing phrase with `scope = "support"` opens History, the
  saved results, `/r/<id>` and the day's code to a desk member outside
  `internal_networks`, one per person or one the desk shares
  (`texas2step access phrase add alice --support`). The rest of the desk's tools stay
  inside. Each use, and each request it opens, is in the journal by the phrase's name,
  and removing or changing the phrase ends its passes.
- [x] `access_support_words` and `access_support_letters`: how long a support phrase must
  be, 4 words and 20 letters or digits unless set, down to 2 and 12.
- [x] With access codes on, every server serves the History and `/r/<id>` pages to
  everyone, as it does `/`, so none shows whether it has a support phrase.

### [2.17.1](https://github.com/robert-patrick-texas/texas2step/releases/tag/v2.17.1) (2026-11-04)

- [x] **Idle workers stay idle:** a UDP session closed before its connection was made, as
  one from a network that blocks UDP is after 30 s, no longer leaves the server checking
  for it every 20 ms for as long as the worker runs. Each one had cost about 0.1 % of a
  core, out of sight of `texas2step clients` and `texas2step cpu`.

### [2.17.0](https://github.com/robert-patrick-texas/texas2step/releases/tag/v2.17.0) (2026-11-01)

- [x] **Tab completion and a man page for t2s, on Linux:** `t2s install` writes them under
  `/usr/local/share` for a t2s in `/usr/local/bin` or `/usr/bin`. The completion asks t2s
  itself what can come next, so it never needs changing; the man page comes from the same
  options as `--help`, and `t2s update` rewrites both.
- [x] **The t2s package for Debian and Ubuntu,** for amd64 and arm64, built with nfpm: t2s
  with its completion and man page. `sudo t2s update` installs the newer package, so apt's
  records stay true. The server's package doesn't install t2s: a server gets it as any
  computer does.
- [x] `t2s update --check` names `sudo`, with t2s's whole path, where t2s can't write to its
  own folder.

### [2.16.0](https://github.com/robert-patrick-texas/texas2step/releases/tag/v2.16.0) (2026-11-01)

- [x] **Loss each way, by packet:** the server keeps a record of which probes arrived, so
  every client places each lost one exactly, on the way to the server or back. The Test
  page gives each way's share with its count and lists the lost probes by number, Monitor
  marks each one on its chart and counts each way under Loss, in every profile, and t2s
  and `texas2step run` print them; t2s monitor's totals name them since Start.
- [x] **The packet ring fills with the latency pings:** on the Test page, as the 20 pings
  go out, then drains for the packet-loss test.

### [2.15.0](https://github.com/robert-patrick-texas/texas2step/releases/tag/v2.15.0) (2026-10-31)

- [x] **`--lines` for `t2s monitor` and `t2s diag`:** the lines and the table a pipe gets,
  on the terminal, where Ctrl-C still ends them with the totals.
- [x] **`texas2step access show --code-only`:** the current code alone, for scripts, or
  nothing and exit status 1 where it can't be sure of it.
- [x] **t2s monitor's ending:** piped, the last figures once, then why it stopped.

### [2.14.3](https://github.com/robert-patrick-texas/texas2step/releases/tag/v2.14.3) (2026-10-31)

- [x] **Fixes from a review of the whole code:** latency under load from the command line
  and `/api/v1/measure` after one late answer, the browser's call score when every call
  packet is lost (now checked against the same cases as the Python engine and t2s), one
  test per press of Start, the setup tool's checks before it runs anything, the visitor's
  address behind `$proxy_add_x_forwarded_for`, and late answers in Diag and the server
  picker.
- [x] **The clients agree:** latency probes wait 3 s everywhere, Monitor's jitter goes by
  the order probes were sent, t2s's Diag counts a lost attempt each second as the page
  does, and both send small probes once a traffic limit holds a call.
- [x] **A raised `access_pass_hours`** reaches passes already in browsers.

### [2.14.2](https://github.com/robert-patrick-texas/texas2step/releases/tag/v2.14.2) (2026-10-31)

- [x] **Plain words for the device's figures:** "server waited 98%", "browser busy/late",
  "page behind" and "long stalls" in All measurements and on the tiles, and the client's
  own rows named "Client local address" and "Client device".

### [2.14.1](https://github.com/robert-patrick-texas/texas2step/releases/tag/v2.14.1) (2026-10-31)

- [x] **A packet ring:** a metallic ring around the Test page's start button fills as the
  packet-loss test's probes go out, with a red notch for each one lost, in each theme's
  own metal.
- [x] **Diag's event log** fills the Events card on a laptop.

### [2.14.0](https://github.com/robert-patrick-texas/texas2step/releases/tag/v2.14.0) (2026-10-31)

- [x] **Device-bound results:** the Test page, `texas2step run` and t2s say when the
  device, not the network, set a transfer's rate. The server times how long the client
  held each download back, from the kernel's figures for its connection, and the page how
  late it ran; a bufferbloat grade the page's own lateness made is withheld
  ([When the device is the limit](methodology.md#when-the-device-is-the-limit)).

### [2.13.0](https://github.com/robert-patrick-texas/texas2step/releases/tag/v2.13.0) (2026-10-31)

- [x] **A container image:** texas2step and nginx in one image for Docker and Podman, on
  amd64 and arm64, at `ghcr.io/robert-patrick-texas/texas2step`, built and attested by
  GitHub Actions. It runs on the host's network or a macvlan network, with settings from
  `TEXAS2STEP_*` variables or `config.toml`, two volumes, and a mounted certificate or one
  it makes. A newer image updates it ([Container](container.md)).

### [2.12.0](https://github.com/robert-patrick-texas/texas2step/releases/tag/v2.12.0) (2026-10-31)

- [x] **Server CPU:** `texas2step cpu`, the journal, `/api/v1/cpu`, `/api/v1/metrics` for
  Prometheus and a Diag card show the server's CPU over 30 days beside its traffic, and
  what it spends with nothing to serve.
- [x] **A busy host:** `cpu_busy_percent` refuses new download and upload tests and
  Monitor's Video call while other work on the host is past it.
- [x] **CPU-bound results:** the Test page, `texas2step run` and t2s say when a worker's
  CPU, not the network, set a transfer's rate.

### [2.11.0](https://github.com/robert-patrick-texas/texas2step/releases/tag/v2.11.0) (2026-10-31)

- [x] **The HTTP version of a test:** where the server has names that serve only HTTP/1.1
  or offer HTTP/3, the ones Diag tests, Test options choose HTTP/1.1, where each stream is
  a connection of its own, or HTTP/3, over UDP, and the result says which the test went
  over.
- [x] **Deployment ideas:** a container image, cloud-init for LXC and virtual machines,
  Cisco IOx app hosting and ready-made images are on the roadmap.

### [2.10.0](https://github.com/robert-patrick-texas/texas2step/releases/tag/v2.10.0) (2026-10-30)

- [x] **Rate limit:** a transfer's rate that holds, then steps down and stays down, as a
  shaper, a policer or the end of a speed boost makes it, is marked on its tile, on the
  Throughput chart and in All measurements, with the rate before, when it fell and the
  rate after; `texas2step run` and t2s print it too. Test options gain a 30s duration,
  long enough to catch a boost a 10 s test ends inside.
- [x] **The blue star:** the tab icon is the white star on blue in every theme, and the
  header's star too in Light and Dark.
- [x] **At a glance:** a page on what texas2step does and where it helps, and the same on
  one printed page, US Letter or A4.

### [2.9.0](https://github.com/robert-patrick-texas/texas2step/releases/tag/v2.9.0) (2026-10-29)

- [x] **What the header and footer show:** `header_logo`, `header_size` and `header_theme`
  take the logo, the page size and the theme picker out of the header; `footer_line` the
  footer's bottom line; `brand_tagline` sets that line's last words, or none.
- [x] **The code screen alone:** `access_card_only` shows a visitor who needs the access
  code only the code box, under `brand_notice`, with no header or footer until the code
  is in.

### [2.8.0](https://github.com/robert-patrick-texas/texas2step/releases/tag/v2.8.0) (2026-10-27)

- [x] **t2s for macOS**, on Apple silicon and Intel, unsigned: `curl` downloads run as
  they are, and a browser's needs its quarantine mark taken off.
- [x] `texas2step run` leaves the server's version out where the server keeps it, rather
  than saying "vNone".

### [2.7.0](https://github.com/robert-patrick-texas/texas2step/releases/tag/v2.7.0) (2026-10-27)

- [x] `t2s monitor -4` and `-6` hold every server to one address family, so two servers
  compare over one; t2s's help shows one-letter options with one dash.

### [2.6.0](https://github.com/robert-patrick-texas/texas2step/releases/tag/v2.6.0) (2026-10-27)

- [x] **[t2s](t2s.md), a command-line client in one file** for Linux and Windows, amd64
  and arm64, with nothing to install: the tests of `texas2step run`, with its report and
  results; Monitor as a live panel and Diag as a live table, which tries each address
  family and HTTP version on the server's own name; and `t2s update`, which installs the
  newest from the release, checked against its SHA-256, only when asked. The release
  lists it beside the package. Its methodology is checked against the Python engine's,
  case by case.
- [x] A ping the server refuses, such as for want of the access code, ends a latency
  measurement with the server's answer instead of counting as lost.

### [2.5.0](https://github.com/robert-patrick-texas/texas2step/releases/tag/v2.5.0) (2026-10-27)

- [x] **Active clients**: `texas2step clients` lists each page and command-line run
  using the server, with its page, what it is doing and the bytes it moved, then those
  that ended in the last hour; `/api/v1/clients` for the desk, and a journal line for
  each start and end. Pages are told apart by a random id each page load keeps in
  memory, so two browsers behind one address are two sessions, without a cookie.
  `clients_max` caps the list, and the journal warns when it is full.
- [x] **Founding documents in downloads**: each download starts with the Declaration of
  Independence, the U.S. Constitution, the Texas Declaration of Independence, the
  Constitution of the Republic of Texas and the Texas Constitution, as text, then random
  bytes; `download_documents` turns them off. UDP probes carry random padding.
- [x] **Servers measure each other with a pass** issued with the access key they share,
  so a measuring server needn't be in the other's `internal_networks`.
- [x] Monitor and Diag keep the strictest time limit of their own site and each server
  they test, with its Runtime box.
- [x] History's line fits on one row; a weekly or monthly code's change shows its date.

### [2.4.5](https://github.com/robert-patrick-texas/texas2step/releases/tag/v2.4.5) (2026-10-26)

- [x] **A ? tab**: what the tool does, in a one-minute summary for anyone, then more on
  Test, Monitor and Diag. It never names the tool, so it reads right on a renamed site;
  `page_help` hides it.
- [x] **Time limits** for pages left open: `page_monitor_max_runtime` and
  `page_diag_max_runtime` stop Monitor and Diag a set time after each start, and
  `session_max_runtime` has each server end any UDP or WebSocket session that old. A
  stopped page keeps what it shows and starts again once reloaded; a small Runtime box
  counts the time against the page's limit.
- [x] Monitor gives a call's rate as the network carries it, with headers, encryption and
  a VPN's wrapping: about 160 kb/s for voice and 1.5 Mb/s for video, each way per server.
- [x] A finished test says **Saved as Result ID**, with the ID in a box that a click
  copies; History's access code too.
- [x] Durations in seconds read "10s", so the unit can't wrap onto the next line.

### [2.4.4](https://github.com/robert-patrick-texas/texas2step/releases/tag/v2.4.4) (2026-10-26)

- [x] **Download JSON** saves a result as `results-<time>.json`, on renamed sites too.

### [2.4.3](https://github.com/robert-patrick-texas/texas2step/releases/tag/v2.4.3) (2026-10-26)

- [x] With `brand_logo` set, the logo is the browser tab's icon, in the API explorer too.
- [x] The API explorer takes `brand_name`, in its title and heading.
- [x] The API tab's command-line examples keep the `texas2step` command, which they need
  to work, and install it from PyPI.

### [2.4.2](https://github.com/robert-patrick-texas/texas2step/releases/tag/v2.4.2) (2026-10-26)

- [x] The journal files each line at its level, so `journalctl -u texas2step -p warning`
  shows warnings, errors and failed requests.
- [x] History asks for the access code only where the server gives it, which logged a
  warning on servers with codes off.

### [2.4.1](https://github.com/robert-patrick-texas/texas2step/releases/tag/v2.4.1) (2026-10-26)

- [x] A UDP session closed while it connects stops its connection checks, which logged
  errors when the service stopped.

### [2.4.0](https://github.com/robert-patrick-texas/texas2step/releases/tag/v2.4.0) (2026-10-26)

- [x] **HTTP/3 (QUIC)** and the other HTTP versions in Diag: with a name for each, rows
  for HTTP/1.1, HTTP/2 and HTTP/3 in each address family, so a network that blocks QUIC
  on UDP 443 shows. Diag lists only what the server offers, and shows the UDP probe's
  DTLS version and cipher.
- [x] `texas2step update --proxy`, and `update_proxy` for the update timer;
  `-k/--insecure` for a proxy that inspects TLS.
- [x] The setup tool names the site's main name where several server blocks publish
  texas2step.

### [2.3.0](https://github.com/robert-patrick-texas/texas2step/releases/tag/v2.3.0) (2026-10-25)

- [x] Passes carry when they were issued: `access_pass_hours` applies to passes already
  given, and `texas2step access passes --end` ends every pass, on every server with
  lockouts shared.
- [x] `texas2step access shuffle` changes the codes at once, without a new key.
- [x] A visitor inside on one address family and outside on the other is asked for the
  code in a box over the page; Diag says which address is restricted.
- [x] The code screen's words are the organization's, with `access_note` under the box.
- [x] `texas2step-setup --port` for servers where another program needs 8080.
- [x] `monitor_voice` withholds Monitor's Voice call profile, as `monitor_video` does
  the Video call one.

### [2.2.4](https://github.com/robert-patrick-texas/texas2step/releases/tag/v2.2.4) (2026-10-25)

- [x] The desk's functions refuse requests made for pages on other sites; with
  `internal_networks` set, only those networks see the version.
- [x] API answers are kept in no browser cache.
- [x] A block set by hand ends the passes used from its network, sessions already open
  included.
- [x] No cookie: the pass stays in local storage and goes to the page's own server in a
  header; a Content-Security-Policy on the page and the API explorer.

### [2.2.3](https://github.com/robert-patrick-texas/texas2step/releases/tag/v2.2.3) (2026-10-24)

- [x] Spaces around any setting or typed value are ignored; a stray one in
  `internal_networks` no longer breaks every request.

### [2.2.2](https://github.com/robert-patrick-texas/texas2step/releases/tag/v2.2.2) (2026-10-24)

- [x] UDP works in Firefox: Monitor, Diag and the Test page's packet loss no longer fall
  back to TCP there.

### [2.2.1](https://github.com/robert-patrick-texas/texas2step/releases/tag/v2.2.1) (2026-10-24)

- [x] Monitor gets a server back after an outage: HTTPS checks, then a new session, or
  TCP until UDP returns; the outage counts as loss and is noted beside the chart.
- [x] UDP sessions open about a second sooner: browsers' `.local` candidates are left out
  of the offer, so no multicast DNS lookup holds up the answer.
- [x] [Security](security.md#on-the-wire): what travels encrypted, and what doesn't.

### [2.2.0](https://github.com/robert-patrick-texas/texas2step/releases/tag/v2.2.0) (2026-10-24)

- [x] Each page keeps what it shows across tabs; only the page on screen measures.
- [x] The screen stays on while Monitor or Diag is open and while a test runs, with a
  Keep screen on switch.
- [x] An organization's own footer: `brand_footer` and `[[brand_footer_links]]`.
- [x] Monitor's call tiles put their rating and "ago" under the score on narrow screens.
- [x] Releases publish to PyPI from GitHub, by trusted publishing.

### [2.1.1](https://github.com/robert-patrick-texas/texas2step/releases/tag/v2.1.1) (2026-10-24)

- [x] Monitor holds still at Stop, to show or take a screenshot of.
- [x] A call's scores sit on Monitor's loss-per-second strip, each over its 10 seconds.
- [x] History without the Local column; Diag's NAT and egress box shows this computer's
  address.

### [2.1.0](https://github.com/robert-patrick-texas/texas2step/releases/tag/v2.1.0) (2026-10-24)

- [x] Call quality each way: a MOS from the ITU-T E-model for what you hear and what the
  other end hears, adjusted for late packets, bursts and gaps a caller would hear
  ([Quality and user experience](experience.md)).
- [x] The UDP probe's stamps, for each direction's delay and losses, and 200-byte probes.
- [x] Responsiveness in round trips per minute, by the IETF draft's method: new
  connections and the loaded connection.
- [x] One stream's download beside the several streams' rate, and `default_one_stream`.
- [x] Monitor's Path, Voice call and Video call profiles, each 10 seconds of a call
  scored, counted toward a traffic limit.

### [2.0.0](https://github.com/robert-patrick-texas/texas2step/releases/tag/v2.0.0) (2026-10-23)

- [x] Servers that defend together: a lockout on one server is a block on every server
  in the picker at once, sent signed (HMAC-SHA-256, with a key derived from the shared
  access key) and taken only from `access_peer_networks`
  ([Servers that defend together](access.md#servers-that-defend-together)).
- [x] `texas2step access peers` checks that each server takes them; `access block` and
  `access lockouts --clear` reach every server.
- [x] `access_lockout_hook` runs a program on each lockout, block and clear.
- [x] Blocks by hand are at most a /16 or a /32.
- [x] [Security](security.md): the security controls in one place, and post-quantum key
  exchange (ML-KEM-768 with X25519) for nginx in the install guide.
- [x] On PyPI: `uv tool install texas2step` or `pipx install texas2step`.

### [1.9.0](https://github.com/robert-patrick-texas/texas2step/releases/tag/v1.9.0) (2026-10-23)

- [x] Traffic limits for servers whose traffic is billed: a daily and a monthly cap on
  what the tests move, counting what the server sends, receives or both, with
  `internal_networks` counted or not; past it, new tests get the site's message and an
  optional link elsewhere, and running ones finish ([Traffic limits](traffic.md)).
- [x] `texas2step traffic` and `traffic allow`; History's Traffic column.
- [x] Lockouts: three wrong codes in a row from a /24 or /48 lock it out until it stops
  trying for 30 minutes; `texas2step access lockouts` and `block`, and an API for
  `internal_networks` to carry blocks between servers.
- [x] Standing access phrases beside the day's code, for the service desk away from a PC
  (`texas2step access phrase`).
- [x] Hardening for servers on the Internet: a pass cookie for page loads, request
  bodies capped before they are read, the version hidden from outsiders, and no passes
  in nginx's access log.
- [x] `texas2step results clear` starts History over; [Clone a server](install.md#clone-a-server).

### [1.8.0](https://github.com/robert-patrick-texas/texas2step/releases/tag/v1.8.0) (2026-10-22)

- [x] Access codes for servers open to the Internet: the service desk reads callers a
  code that changes daily, weekly or monthly, from words every server works out from a
  shared key, or from the site's own list ([Access codes](access.md)).
- [x] `internal_networks`: no code there, and only they get History, the API tab, saved
  results, the API explorer and the server-side measurements.
- [x] Result IDs that read well over the phone, and History opens one as it is read out.
- [x] `texas2step access show`, `words` and `key`; `--code` for the command line's tests.
- [x] The Test page's link card follows the server picker.

### [1.7.0](https://github.com/robert-patrick-texas/texas2step/releases/tag/v1.7.0) (2026-10-22)

- [x] `update_url` can name a mirror in a directory on the server, such as
  `file:///opt/texas2step/mirror`, so the update timer updates a closed network
  unattended, with no web server
  ([From a mirror in a directory](install.md#without-access-to-github)).
- [x] `apt purge` also removes the dated backups of the settings, and with them
  `/etc/texas2step`.

### [1.6.0](https://github.com/robert-patrick-texas/texas2step/releases/tag/v1.6.0) (2026-10-22)

- [x] `texas2step update --from <directory>` updates a server without internet access
  from a release's `.deb` and setup tool, checked as a pair
  ([Without access to GitHub](install.md#without-access-to-github)).

### [1.5.0](https://github.com/robert-patrick-texas/texas2step/releases/tag/v1.5.0) (2026-10-22)

- [x] `texas2step run` reports this computer's own address on its connection and, on
  Linux, the MAC address of the NIC that connection leaves by. `--save` stores them, and
  `--no-local` leaves them out.
- [x] Results say where a MAC came from: `mac_source` is `nic` or `eui64`.
- [x] Measurements a server makes for `/api/v1/measure/full` leave out its own address
  and MAC.

### [1.4.0](https://github.com/robert-patrick-texas/texas2step/releases/tag/v1.4.0) (2026-10-22)

- [x] Diag shows this computer's own address and a NAT comparison where the browser
  reveals it, and a MAC address read from an EUI-64 IPv6 address.
- [x] Test runs save the local address and MAC, shown in History's Local column.
- [x] The Test page groups its boxes into Phases and Results, and a finished phase shows
  a check mark.
- [x] The America theme frames the window in navy and red, under a blue gradient header.
- [x] Phones in portrait: the All measurements table, the header, the packet-loss grid
  and History fit the screen.
- [x] The throughput chart's Upload label no longer overlaps Download's.
- [x] Diag's UDP sessions keep to their address family when a browser reveals its
  addresses.

### [1.3.1](https://github.com/robert-patrick-texas/texas2step/releases/tag/v1.3.1) (2026-10-21)

- [x] On a return visit, the header's server picker shows the remembered server, the one
  the tests use.

### [1.3.0](https://github.com/robert-patrick-texas/texas2step/releases/tag/v1.3.0) (2026-10-19)

- [x] `texas2step update` installs a newer release, each file checked against the SHA-256
  GitHub publishes with it.
- [x] Unattended updates with `texas2step-update.timer`, off until turned on.
- [x] `update_url`, for GitHub Enterprise or a mirror on a network without GitHub.
- [x] The install script reloads nginx when an upgrade changes the package's nginx files.
- [x] The setup tool's `--update` option.

### [1.2.0](https://github.com/robert-patrick-texas/texas2step/releases/tag/v1.2.0) (2026-10-19)

- [x] A quieter journal: start and stop, warnings, errors and failed requests.
- [x] `debug`, for every request and WebSocket and the UDP probe's WebRTC detail.
- [x] nginx's access log leaves out Diag's once-a-second request.

### [1.1.0](https://github.com/robert-patrick-texas/texas2step/releases/tag/v1.1.0) (2026-10-19)

- [x] `brand_credit`: the footer's project credit as a link, as text, or not at all.

### [1.0.0](https://github.com/robert-patrick-texas/texas2step/releases/tag/v1.0.0) (2026-10-19)

- [x] **Test**: download and upload over parallel streams, latency and jitter idle and
  under load with a bufferbloat grade, and UDP packet loss split into upstream and
  downstream.
- [x] **Monitor**: continuous UDP probing, to one server or to two at once.
- [x] **Diag**: HTTPS, WebSocket and UDP over IPv4 and IPv6, each tried once a second.
- [x] **History** of saved results, a REST **API** with an OpenAPI explorer, and a
  command-line client.
- [x] **IPv4 and IPv6**: with an IPv4-only and an IPv6-only hostname, tests held to one
  family.
- [x] **Themes and branding**: eight themes, your name, logo, organization, links and
  notice, and tabs that can be hidden.
- [x] **Setup tool and package**: `texas2step-setup` checks a server and writes an install
  script that installs, upgrades, merges settings, publishes through nginx and opens the
  UDP range.
