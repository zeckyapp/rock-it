# Findings: Rock it on a Raspberry Pi 5

Raspberry Pi 5, 8 GB, 2 TB SSD, umbrelOS. October 2026.

## Node: Zakura instead of Zebra

- Zakura 1.6.0 has an arm64 image (`zakuracore/zakura`) and runs on the Pi.
- Its archive snapshot (about 255 GB, block 3,514,799) downloaded in about
  six hours at 12 to 15 MB/s and unpacked to 262 GB in `state/v29`, which
  matches Zakura 1.6.0's database version. Zakura then caught up the last day
  of blocks in minutes. A full sync from scratch takes days.
- The pruned snapshot (11 GB) keeps only the last 10,000 blocks: too few for
  wallets that scan from an older birthday.
- Inside the container the data folder is `/home/zebra/.cache/zakura`, not
  `/home/zakura/...` as the website says.
- RPC is off by default. `ZAKURA_RPC__LISTEN_ADDR` turns it on;
  `ZAKURA_RPC__ENABLE_COOKIE_AUTH=false` serves the restricted method set
  without a password, which is enough for Zaino.
- Zaino 0.10.2 works with Zakura 1.6.0 over RPC (`backend = "rpc"`), although
  Zakura is not part of the tested Z3 stack (Zebra, Zaino, Zallet).

## Zaino on the Pi

- No arm64 image is published (only amd64), so it is built on the Pi.
- It needs `ca-certificates` in the image: its RPC client loads the system
  root certificates on start ("http error: builder error" without them).
- `grpc_settings.listen_address` must be an IP address, and a private one
  unless TLS is set up. Hence a fixed address on a Docker network with a set
  subnet.
- `storage.database.size = 384` (the default, in GB) cannot be mapped on the
  Pi ("Cannot allocate memory"). 200 works.
- Building its own index from Zakura runs at about 17 blocks per second: two
  to three days for the whole chain. Until it is done, the wallet port stays
  closed.
- With `ephemeral_finalised_state = true` it keeps no index and is ready in
  about a minute, reading everything from Zakura.

## Why the patches

Measured with Zakura on the same Pi:

| Call | While Zaino indexed | Idle |
| --- | --- | --- |
| `getblock` (verbosity 1) | 1.1 s | |
| `z_gettreestate` | 0.57 s | 0.0045 s |
| `getblockhash` | 0.47 s | 0.008 s |

The wallet asks for 1,128 Sapling subtree roots at start. Stock Zaino looks up
one block per root, which runs far past the wallet's 30-second limit. In
ephemeral mode even its "does this block exist" check downloads the full
block. See the patches in `zaino/patches/`.

Measured again in October 2026 on the same Pi, per subtree root (1,128 Sapling
roots):

| Call | Each | All roots |
| --- | --- | --- |
| `getblock` (verbosity 1, stock Zaino) | about 1.1 s | about 20 min |
| `z_gettreestate` at the end height | about 2.6 s | about 47 min |
| `getblockhash` at the end height | about 3 ms | 3.3 s |

Rock it's patch leaves the completing block hash empty, which wallets on the
ECC SDK do not use. Zaino has no `getblockhash` call yet; with one, the full
answer (hash included) is fast too. Reported upstream so it can be fixed for
everyone and the patches dropped: zingolabs/zaino#1665 (subtree roots, with
these measurements) and zingolabs/zaino#1673 (tree state by height).

## Wallets

- react-native-zcash 0.13.5 always connects with TLS. Lock it and Pocket patch
  it to skip TLS for private addresses only: the home network (10/8,
  172.16/12, 192.168/16), the phone itself (127/8) and Tailscale (100.64/10).
- iOS needs `NSLocalNetworkUsageDescription` before an app may reach the home
  network.
- Tailscale on the Pi (Umbrel app) and on the phone gives a working connection
  from anywhere, with no router changes.

## Umbrel: other apps

- Every Umbrel app joins the shared `umbrel_main_network` (10.21.0.0/16).
  Up to 0.3.4 Rock it sat there too, so any other app could read the pairing
  code, remove iPhones and call the node's RPC, which has no password.
  Checked from a throwaway container on that network.
- On this umbrelOS the login proxy is Umbrel's own process on the host, not
  an `app_proxy` container. It reaches the page from the host's address on
  the network (10.21.0.1).
- From 0.3.5 the node and Zaino are on Rock it's own network (10.137.42.0/24),
  and the status page answers only the host's addresses (`PAGE_CLIENTS`).
- The status container must be on exactly one network. Umbrel finds a
  widget's address with `docker inspect -f '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}'`,
  which glues all addresses together; with two networks the widget stayed
  empty ("ENOTFOUND status"). From 0.3.6 status is only on Rock it's own
  network, which the host (and so the login proxy and widget) still reaches.
- Apps on the host network (Tailscale) count as the host and are not shut
  out. They already have full access to the Umbrel.

## Zakura releases expire

- Every Zakura release stops itself at a set block height, with warnings
  about three days before. 1.6.0 stopped after block 3,536,467 (around
  1 November 2026); 1.7.0 runs to block 3,640,098 (around 4 December 2026)
  and follows NU7 at block 3,543,405. Rock it must ship each new Zakura well
  before the old one expires.
- 1.7.0 moves the state database from format v29 to v30 but reuses the
  existing data in place: no new sync.
- Zaino 0.10.2 does not know NU7. It does not skip it: its zebra-chain 12
  dependency has a placeholder for NU7's consensus branch id, so it cannot
  parse the first NU7 block (real id 0x77190ad9) and stops at the last block
  before NU7 (3,543,404), retrying forever with "invalid consensus branch id"
  (zingolabs/zaino#1731, reported for 0.10.1 and 0.10.2). Zakura keeps going;
  wallets through Rock it see no new blocks until Zaino is updated. NU7
  support is in zingolabs/zaino#1655 (not merged or released on 5 November
  2026). Funds are not at risk.
- Rock it 0.3.15 builds Zaino from that pull request (commit aaf8122a7, image
  0.10.2-nu7-rockit1) with both Rock it patches, which apply unchanged.
  Confirmed on 6 November 2026: after NU7 the node synced past block
  3,543,405 and Zecky Lock it kept syncing through Rock it. The build logs a
  "[TEST] received call" line per request; harmless. Move to the official
  release when it is out.

## What the node tells about the network (checked 25 October 2026)

- Zakura does not report its end-of-support (stop) height over RPC. It only
  starts a background check at launch and logs a warning near the end. Rock
  it has to carry the stop height for each pinned Zakura release itself.
- `getnetworksolps` works and gives the network hashrate in sol/s (about
  30 GS/s at the time).
- `getpeerinfo` gives `addr`, `inbound`, `pingtime`, `subver` and `version`
  per peer. The addresses must never leave the Rock; the rest can be shown as
  counts.
- In Private mode the node had about 150 outgoing peers and none incoming.
  Private means nobody can connect in and the node is not announced; the
  peers it connects out to do see the home IP.
- The protocol version does not tell whether a peer is ready for the next
  upgrade: Zakura 1.5.1 and 1.6.0 report 170190 like 1.7.0, but 1.6.0 stops
  before NU7. Readiness has to come from software and version (for NU7:
  Zebra 7 or newer, Zakura 1.7 or newer).
- Seen at the time: Zakura 1.x 60, Zebra 6.x 49, Zebra 7.x 40, other 1.
- Port 8233 (the Zcash peer port) is the web port of Linkwarden, an official
  Umbrel app. Publishing 8233 on the Umbrel would stop Rock it from starting
  next to it, so a Supporter mode needs another public port.

## Zakura 1.8.9: database format 31 (17 November 2026)

- 1.8.9 moves the state database to format 31.0.0 and reuses the existing data
  in place, but older releases cannot open it afterwards: going back from Rock
  it 0.3.19 to 0.3.18 would mean a full resync.
- The official image no longer verifies Sprout JoinSplit proofs (cargo feature
  `sprout` off). Mainnet checkpoints run to block 3,573,390, past NU7, so a new
  install still syncs from scratch, because Rock it keeps Zakura's default
  checkpoint sync. Never set `consensus.checkpoint_sync = false` with this
  image: Zakura then verifies every pre-NU7 Sprout proof itself, and without
  `sprout` it stalls at the first such block (seen on the Lock it Windows Go
  Max node with a source build of 1.8.8 on 17 November 2026).
- The stop height is unchanged from 1.8.5: block 3,643,309 (about 5 December
  2026).
- Checked again on 17 November 2026 before release: no Zakura release after
  1.8.9; the 1.8.9 tag on Docker Hub still points at the pinned digest, with an
  arm64 build for the Pi. From NU7 on, transactions must be version 5 or 6, so
  no block after NU7 can carry a Sprout JoinSplit. Format 31 reuses the data by
  moving the `v30` state folder to `v31`, so an older Zakura would start a new
  sync from zero. The RPC calls Zaino and the status page use, the environment
  settings Rock it sets, and the image's entrypoint are unchanged since 1.8.5;
  Mainnet still uses legacy TCP only.

## Zakura 1.9.0: database format 32 (29 November 2026)

- 1.9.0 (tag v1.9.0, commit 78aecf4b) upgrades the state database in place to
  format 32 on first start: finalized transaction bodies move out of RocksDB
  into append-only static files in the state folder, in the background. Older
  releases cannot open the upgraded database, so going back from Rock it 0.3.22
  to 0.3.21 means a full resync.
- At the peak of the move the chain folder grows by about 11 GB, because the
  new static files sit next to the old RocksDB data until RocksDB frees it. If
  the disk fills, the move stops until Zakura restarts.
- The stop height is block 3,660,343 (17,034 blocks after 1.8.9's 3,643,309).
  `getdeprecationinfo` still returns `end_of_service.block_height` and
  `estimated_time`, so the page reads it from the node; `ZAKURA_STOP_HEIGHT` is
  only the fallback.
- Image: Docker Hub `zakuracore/zakura:1.9.0`, index digest
  `sha256:b866f349…4d20e`, pushed 27 November 2026 by the same maintainer as
  1.8.9, with an arm64 build for the Pi. The only Docker change since 1.8.9 is
  an extra mount for the mempool in the Dockerfile; the entrypoint and the
  default config are unchanged.
- The settings Rock it sets still exist. Mainnet still uses legacy TCP only
  (P2P v2 stays off). Zaino talks to Zakura over JSON-RPC only, not as a
  read-only database secondary, so it needs no change.
- NU 7.1 is not in 1.9.0; another node update follows in December.

## Zakura 1.10.0: NU8, format 35, stop at 3,728,739 (14 December 2026)

- Tag v1.10.0 is commit 01625f5a6801 (13 December 2026, UTC-7). Image
  `zakuracore/zakura:1.10.0`, index digest `sha256:98426544…bd29b31`, pulled
  on the Pi (arm64). Official build, no `sprout` feature (fine with checkpoint
  sync); the Dockerfile is unchanged since 1.9.3.
- NU8 activates on Mainnet at block 3,685,000 (about 17 December, 03:15 UTC).
  The stop moves to 3,728,739 (about 29 December).
- Database format 35 (since 1.9.2), reached in place from format 32 on the
  first start; one way: 1.9.x up to 1.9.1 cannot open it afterwards. Backup of
  the format 32 data (271 GB) taken on the Pi on 13 December before the move.
- From NU8 the coinbase can be a v7 transaction. Rock it's Zaino (feat/nu7
  aaf8122 + two patches) cannot read v7, so it will likely stop serving new
  blocks at the first v7 block; the node keeps going. Wallets then stay at
  that height; funds are safe. Needs an NU8-ready Zaino.
- `getblockchaininfo` lists a seventh value pool, `fdldf`. The status page
  counts it in the total, not as shielded; Zaino reads value pools as a list.
- `reject_shielded_pools` stays off (not set; empty by default).

## Zakura 1.9.1: the stop moves to block 3,678,627 (8 December 2026)

- Tag v1.9.1 is commit b685f9be014e (7 December 2026), a patch release from
  the 1.9 maintenance branch. Image `zakuracore/zakura:1.9.1`, index digest
  `sha256:99e7b901…53c6`, pulled on the Pi (arm64).
- The stop moves from 3,660,343 to 3,678,627 (projected 15 December, 08:00
  Amsterdam). Database format stays 32.0.0: no format move, no resync. No NU8
  Mainnet height; network-upgrade code unchanged since 1.9.0.
- New `[mempool] reject_shielded_pools` setting, empty (off) by default. Rock
  it does not set it and must not: it would make the node refuse to relay
  shielded transactions.
- Other changes: the mempool checks the 4,000 sigop limit before scripts;
  mining-template code. The RPC calls Zaino and the status page use, the
  Dockerfile and the entrypoint are unchanged.

## Going back to the previous Zaino (21 November 2026)

> Outdated since NU8 (17 December 2026): a Zaino from before NU8 cannot follow
> the chain any more. Kept for the record only.

If a new Zaino build misbehaves (the page says "Wallets paused", or wallets
stop seeing new blocks while the node is in sync), go back to the last build
that worked:

1. In `zecky-rock-it/docker-compose.yml`, set the `zaino` image back to the
   last good tag and digest. Last good build:
   `ghcr.io/zeckyapp/zaino-rockit:0.10.2-nu7-rockit1@sha256:25ebdfc899a29bd5374622c79ac9a5cb09fd8e7892cf86de056dc1741aba6ae8`
   (NU7 support from zingolabs/zaino#1655 at commit `aaf8122a`, with patches
   0001 and 0002; in use since Rock it 0.3.15).
2. Raise the version in `zecky-rock-it/umbrel-app.yml` and say in the release
   notes that Zaino went back one build.
3. Push; owners update from the Umbrel App Store. Zaino keeps no index of its
   own (`ephemeral_finalised_state = true`), so nothing has to sync again.

Keep this digest up to date with every Zaino change.

## The external review of 21 November 2026

A review of commit 4cfe177 found nothing critical or high: no way to keys or
funds. Fixed in Rock it 0.3.21: wrong pairing tries now count per sender
(five in ten minutes, a short wait after each, twenty in all before the code
dies); codes with other characters than plain letters and digits are refused
instead of crashing; a damaged `devices.json` is kept and pairing stops,
instead of every iPhone being unpaired; a phone request must finish within 20
seconds; the status container only gets Tailscale's control socket, not its
state; the page reads the stop height from Zakura (`getdeprecationinfo`) and
warns two weeks ahead; "Node update needed" and "Wallets paused" states;
memory ceilings (Zakura 2 GB, Zaino 1 GB; measured in use on 21 November:
about 350 MB and 60 MB); status image only built after its tests pass, with
provenance and without moving `latest`; the old `compose.yml` removed;
`rockit-status.sh` finds the real containers; licence texts added.

Patch 0002 note from the review: a tree state asked for by height comes from
the node, not from Zaino's own view. With `ephemeral_finalised_state = true`
Zaino has no view of its own, so the two only differ while Zaino is behind;
the "Wallets paused" check covers that case.

Planned next: the `rockit://` link check in the iPhone app (only home
addresses and the owner's own tailnet, and a confirmation before an existing
pairing is replaced), cookie login on the node's RPC, filling in the block
hash in patch 0001 and offering it to ZingoLabs, provenance and no `latest`
for the Zaino image with its next build.

## NU8 and Zaino 0.12.0 (17 December 2026)

- NU8 activated at Mainnet block 3,685,000. Zakura 1.10.1 followed it; Zaino
  0.10.2 (feat/nu7) refused the new consensus branch (42e13092), so the page
  showed "Wallets paused for NU8" as planned. Funds were never at risk.
- Zaino 0.12.0 (umbriel-sys/zaino, tag zainod-0.12.0, commit daf93adb) knows
  NU8. With `validator.kind = "zcash_rpc"` and `indexes.set = "empty"` it
  reads NU8 blocks from Zakura and needs no index (the `zebra` kind reads
  Zebra's state format 30; Zakura 1.10.1 writes 35).
- Patches: 0001 (subtree roots) and 0002 (tree state by height) from 0.10.2
  are no longer needed; 0.12.0 asks the node for both directly.
- New problem: at start Zaino 0.12.0 seeds side-chain tips from
  `getchaintips` and stops if one is not served. Zakura listed three
  valid-fork tips (3,684,453, 3,685,214, 3,685,241) whose `getblock` answers
  -5 "block height not in best chain"; a Zakura restart did not clear them.
  New patch 0001 skips such a tip with a warning. Image
  zaino-rockit:0.12.0-rockit2.
- Test on the Pi 5 (17 Dec): serving within seconds, every component
  "Ready | Healthy", page "In sync" at 3,685,484 and "Wallets: Ready". Vizor
  synced past NU8 over Tailscale.
- Zingod 1.3.0 was tried first (16 Dec): its first index sync on a Pi is far
  too slow (about 260,000 blocks in 2.5 hours, and the test indexes landed on
  the SD card). Kept on branch zingod-release for later.
- Lock it iOS then said "wallet server is not answering" while Vizor synced.
  GetSubtreeRoots in 0.12.0 fetches each root's completing block in full
  without an index: Sapling timed out after 2 min 6 s with 61 of 1,129 roots.
  Patch 0002 (image 0.12.0-rockit3) sends the height and an empty hash:
  Sapling 1,129 roots in 1.0 s, Orchard 770 in 1.0 s, Ironwood 25 in 1.0 s.
  With 0.12.0-rockit3 in place on the Pi, Lock it iOS synced past NU8 over
  Tailscale (17 Dec 2026).
