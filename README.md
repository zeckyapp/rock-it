# Zecky Rock it

Your own Zcash node at home, for Zecky Lock it and Zecky Flip it.

Rock it runs two programs side by side:

- **Zakura**, a Zcash full node (a faster fork of the Zcash Foundation's
  Zebra). It keeps the chain.
- **Zaino** (first built by ZingoLabs, now at umbriel-sys/zaino), a
  light-wallet server. It answers the wallets' questions by asking Zakura; it
  keeps no index of its own.

```
Lock it / Flip it --8137-->  Zaino  --RPC 8232-->  Zakura  --8233-->  Zcash network
                             (rockitnet, a private Docker network)
```

The wallets keep their keys. Rock it holds no keys and no funds.

## Layout

| Path | What |
| --- | --- |
| `umbrel-app-store.yml`, `zecky-rock-it/` | The Umbrel app (a community app store) |
| `status/` | The status and connection page the Umbrel app opens to |
| `zaino/Dockerfile` | Builds Zaino 0.12.0 with the Rock it patches, for arm64 and amd64 |
| `zaino/patches/` | The Rock it changes to Zaino |
| `zaino/zainod.toml` | Zaino's settings in the image (Umbrel writes its own from `zecky-rock-it/zainod.toml.template`) |
| `scripts/rockit-status.sh` | Sync status and the Pi's health, run on the Umbrel |
| `docs/findings.md` | What was learned getting this to run on a Raspberry Pi 5 |
| `app/` | The Rock it iPhone app (see `app/README.md`) |

## Running it

Rock it runs as an Umbrel app (below). The pinned images and settings in
`zecky-rock-it/` are the only supported way to run it; the older stand-alone
`compose.yml` is gone. To check on it from the Umbrel's Terminal:

```
sudo sh scripts/rockit-status.sh
```

In Lock it or Flip it: Settings, Network, Add a server. Use the private
address the page shows (Settings, Private address), or at home the Umbrel's
address, for example `192.168.1.20:8137`.

## On Umbrel

This repository is also an Umbrel community app store. In umbrelOS: App
Store, the three dots, Community App Stores, add
`https://github.com/zeckyapp/rock-it`, then install Zecky Rock it.

The app runs Zakura, Zaino and a small status page (`status/`). The page shows
the sync, the address to enter in Zecky and a QR code to pair the Rock it
iPhone app, and adds a sync widget to the Umbrel home screen. Wallets connect
on port 8137 (plain gRPC, meant for your own home network; the private address
on 9067 is encrypted); the node's RPC stays inside Docker. The node's peer
port (8233) is not published, so nobody can connect in to it from the
internet; the nodes it connects to see your internet address, as with any
node.

Pairing: the page (behind the Umbrel login) shows a code that works once, for
ten minutes. One sender gets five wrong tries in ten minutes, each answered
after a short wait; after twenty wrong tries in all the code dies. The iPhone trades it at
`/phone/pair` for its own key, and `/phone/status` answers only with a paired
key. The iPhone app only talks to the Rock over HTTPS on port 8139, with a
certificate the Rock makes on first start. The QR carries its SHA-256
fingerprint, and from then on the app trusts nothing else. Scanning the QR is
the safe way to pair: a code typed by hand trusts the certificate it sees the
first time, so on a network you do not trust, use the QR. Port 8138 (the page) stays
behind the Umbrel login, and that HTTPS port answers nothing but `/phone/*`. Keys are stored as SHA-256
hashes in the app's data folder, and the page can remove any iPhone. Tests:
`cd status && python3 -m unittest`. Chain data lives in the app's data folder and is left out of Umbrel
backups. It needs about 300 GB, and a first sync takes days on a Pi.

Images: `ghcr.io/zeckyapp/zaino-rockit` and `ghcr.io/zeckyapp/rockit-status`,
built for arm64 and amd64 by the workflows in `.github/workflows/`, both with
build provenance attached. The status image is only built after its tests
pass. Every container has a memory ceiling and drops the rights it does not
need (`docker-compose.yml`).

## If the node stops

Zakura releases stop themselves at a set block (Zakura 1.10.1: block
3,728,739, around 29 December 2026), so every node runs a recent version. Rock it reads
that block from the node, the page counts down to it, and it warns two weeks
ahead. A new Rock it version with the next Zakura normally comes before then.

If no update comes in time, the page says "Node update needed". Your funds are
safe, but wallets that use your Rock see no new blocks. Until the update is
there, point your wallet at a public light-wallet server in its network
settings, and switch back afterwards. A public server sees which wallet asks
what, so only do this for the days you need it.

If the page says "Wallets paused", the node is fine but the wallet server
(Zaino) stopped following it. Restart Zecky Rock it in Umbrel first. If that
does not help, look for a Rock it update. (Going back to an older Zaino does not
work after a network upgrade it does not know.)

## Zaino

Until 0.3.26 Rock it ran Zaino 0.10.2 with two small patches, so wallets on
the ECC SDK (Lock it, Flip it, Zodl) could start quickly on a Pi without an
index: subtree roots straight from the node's list, and tree states by height
from the node. Zaino 0.12.0 (December 2026, with NU8) asks the node for both
directly, so those two are gone.

Rock it carries two patches. `zaino/patches/0001` (0.3.27): at start, Zaino
0.12.0 fetches every side-chain tip the node lists in `getchaintips` and
stops if one is not served. Zakura lists side tips its `getblock` does not
serve ("block height not in best chain"), so Zaino refused to start on
17 December 2026. The patch skips such a tip with a warning; a retained side
branch only helps follow a reorg, and wallets do not use it. Upstream
publishes an amd64 image only; the Zaino image workflow builds the exact
release commit with the patches for the Pi as well.

`zaino/patches/0002` (0.3.28): without an index, `GetSubtreeRoots` fetched
each root's completing block in full from the node. On the Pi the Sapling
stream timed out after 120 s with 61 of 1,129 roots, so wallets on the ECC
SDK (Lock it, Flip it, Zodl) could not start a sync. The patch sends each
root with its completing height and an empty hash, as Rock it did with Zaino
0.10.2: Sapling (1,129), Orchard (770) and Ironwood (25) now take about a
second each.

## Licences

Zaino is Apache-2.0 (Copyright ZingoLabs), see `LICENSES/Apache-2.0-Zaino.txt`.
Zakura is MIT or Apache-2.0. Everything else in this repository (the Umbrel app, the
status page and the Rock it iPhone app) is MIT, see `LICENSE`. The status page
also ships qrcode-generator by Kazuhiko Arase (MIT, `status/qr.js.LICENSE`)
and the Inter and Newsreader fonts (SIL Open Font License, `status/fonts/`).
