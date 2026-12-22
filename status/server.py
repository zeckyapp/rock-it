"""Rock it status page and pairing.

A small web server for the Umbrel app: it shows how far the Zcash node
(Zakura) is, whether the wallet server (Zaino) accepts wallets, and how to
connect Zecky Lock it and other wallets. Python standard library only.

It only reads from the node: one fixed set of RPC calls, a TCP check on the
wallet port and the free space on the data drive. No request data is passed
on to the node. Of the node's peers it reads only their software name, never
their addresses.

Two kinds of callers:

- The page, behind the Umbrel login (`/`, `/api/...`). It shows the status,
  the pairing code and the paired iPhones, and can remove an iPhone.
- The Rock it iPhone app (`/phone/...`), only over HTTPS on its own port
  (8139). It pairs once with the short code shown on the page (or in its QR)
  and gets its own key. After that it reads the status with that key. Without
  a key it gets nothing.

The HTTPS certificate is the Rock's own, made on first start. The QR carries
its SHA-256 fingerprint, and the iPhone app trusts that certificate and no
other, so nobody on the network can read along or pose as the Rock.

Keys are stored only as SHA-256 hashes. A pairing code lives in memory, is
valid for ten minutes, works once and dies after five wrong tries.
"""

import base64
import hashlib
import hmac
import json
import os
import secrets
import socket
import ssl
import subprocess
import sys
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ZAKURA_RPC = os.environ.get("ZAKURA_RPC", "http://zakura:8232")
# The wallet server on Rock it's own network: Zaino (ZAINO_ADDR, what the
# Umbrel app sets) or, for a later move, WALLET_ADDR.
WALLET_ADDR = os.environ.get("WALLET_ADDR") or os.environ.get("ZAINO_ADDR", "zaino:8137")
WALLET_PORT = int(os.environ.get("WALLET_PORT", "8137"))
# The wallet server's name and version, for the page (set in the compose file).
WALLET_SERVER_NAME = os.environ.get("WALLET_SERVER_NAME", "")
DATA_DIR = os.environ.get("DATA_DIR", "/chain")
PAIR_DIR = os.environ.get("PAIR_DIR", "/data")
LISTEN_PORT = int(os.environ.get("PORT", "8080"))
TLS_PORT = int(os.environ.get("TLS_PORT", "8139"))
APP_VERSION = os.environ.get("APP_VERSION", "")
# Whether other Zcash nodes can connect in on 8233. The Umbrel app does not
# publish that port, so the node only connects out.
NODE_INBOUND = os.environ.get("NODE_INBOUND", "false").lower() == "true"
# Who may use the page on 8080: only Umbrel itself (its login proxy and the
# widget), which connects from the host's own address on each Docker network.
# Other apps share that network and get 403. Unset: only this container.
PAGE_CLIENTS = frozenset(
    a.strip() for a in os.environ.get("PAGE_CLIENTS", "127.0.0.1").split(",") if a.strip()
)

HERE = os.path.dirname(os.path.abspath(__file__))
# The page's own fonts (Inter and Newsreader, SIL Open Font License), so it
# loads nothing from the internet.
FONTS = frozenset(
    f"/fonts/{name}.woff2"
    for name in ("inter-400", "inter-500", "inter-600", "newsreader-300", "newsreader-400")
)
CACHE_SECONDS = 5

CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"  # no 0/O, 1/I/L
CODE_LENGTH = 8
CODE_SECONDS = 10 * 60
# Wrong tries: five per sender (address) in ten minutes, and twenty in all
# before the code dies, so one device on the network cannot block pairing by
# sending wrong codes. Each wrong try also waits a moment before the answer.
CODE_TRIES = 20
SENDER_TRIES = 5
SENDER_WINDOW = 10 * 60
WRONG_DELAY = float(os.environ.get("WRONG_DELAY", "1"))
MAX_DEVICES = 10
MAX_NAME = 40
MAX_BODY = 2048
SEEN_EVERY = 60
# Connections at once, so nobody on the network can tie the server up by
# opening thousands of them. Normal use (the page, both widgets, ten paired
# iPhones) stays far below. The page port only sees Umbrel itself, so it has
# no per-address limit.
MAX_CONNECTIONS = 32
MAX_PHONE_PER_ADDRESS = 8
# A phone request must be done within this many seconds in all, so slow
# clients cannot keep the phone port's places busy.
PHONE_DEADLINE = 20

# Other wallets (Zodl, Vizor, ...): an optional Tailscale node in its own
# container, driven through its local API socket. Unset: not available.
TS_SOCKET = os.environ.get("TS_SOCKET", "")
TS_DIR = os.environ.get("TS_DIR", "")
TS_HOSTNAME = "rockit"
WALLET_HTTPS_PORT = 9067
# Where the Tailscale node passes the Rock it app's port on to: this server's
# own encrypted phone port. Empty: worked out from this container's address.
PHONE_FORWARD = os.environ.get("PHONE_FORWARD", "")
TS_MAX_REPLY = 1 << 20

# The block where this Zakura release stops (it refuses to run past it). Set in
# the compose file with each node update; 0 means unknown.
ZAKURA_STOP_HEIGHT = int(os.environ.get("ZAKURA_STOP_HEIGHT", "0") or 0)
# Only for testing the stop messages on a real Rock: a stop height that wins
# over the node's own. Never set in the released compose file.
TEST_STOP_HEIGHT = int(os.environ.get("ROCKIT_TEST_STOP_HEIGHT", "0") or 0)
BLOCK_SECONDS = 25  # Mainnet block spacing since NU7 (ZIP 259)
BLOCKS_SHOWN = 16
NETWORK_CACHE_SECONDS = 10
STARTED = time.time()
# How far the wallet server is, to see whether it keeps up with the node, on
# Rock it's own network only. ZAINO_RPC: Zaino's JSON-RPC (getblockcount), what
# the Umbrel app uses. WALLET_STATUS: Zingod's /status, kept for a later move.
# Neither set: not checked.
ZAINO_RPC = os.environ.get("ZAINO_RPC", "")
WALLET_STATUS = os.environ.get("WALLET_STATUS", "")
PAUSED_LAG = 3  # blocks behind the node
PAUSED_AFTER = 120  # seconds behind before the page says so
# A network upgrade counts as recent for this many blocks (about 30 days at
# 25 s). If the wallet server stops in that time, the page names the upgrade.
UPGRADE_RECENT_BLOCKS = 30 * 86400 // 25
UPGRADE_DOWN_AFTER = 600  # seconds the wallet server is down before saying so
UPDATE_WARN_DAYS = 14
STOP_NOTICE_BLOCKS = 48 * 3600 // BLOCK_SECONDS  # 48 hours: 6,912 blocks

_lock = threading.Lock()
_cache = {"at": 0.0, "value": None}


# --- The node -------------------------------------------------------------


def rpc(method, params=None, timeout=4):
    body = json.dumps(
        {"jsonrpc": "2.0", "id": "rockit", "method": method, "params": params or []}
    ).encode()
    req = urllib.request.Request(
        ZAKURA_RPC, data=body, headers={"Content-Type": "application/json"}
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.load(resp)
    if data.get("error"):
        raise RuntimeError(str(data["error"]))
    return data.get("result")


def port_open(addr, timeout=2):
    host, _, port = addr.rpartition(":")
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            return True
    except OSError:
        return False


def disk():
    try:
        st = os.statvfs(DATA_DIR)
    except OSError:
        return None
    return {"free": st.f_bavail * st.f_frsize, "total": st.f_blocks * st.f_frsize}


def node():
    try:
        info = rpc("getblockchaininfo")
    except Exception:  # noqa: BLE001 - any failure means "not reachable yet"
        return {"reachable": False}
    height = int(info.get("blocks") or 0)
    estimated = 0
    for key in ("estimatedheight", "estimatedHeight", "headers"):
        try:
            estimated = max(estimated, int(info.get(key) or 0))
        except (TypeError, ValueError):
            pass
    estimated = max(estimated, height)
    progress = height / estimated if estimated else 0.0
    vp = info.get("verificationprogress")
    if isinstance(vp, (int, float)) and 0 < vp <= 1 and not info.get("estimatedheight"):
        progress = float(vp)
    peers = None
    try:
        peers = len(rpc("getpeerinfo") or [])
    except Exception:  # noqa: BLE001
        pass
    return {
        "reachable": True,
        "chain": info.get("chain"),
        "height": height,
        "estimatedHeight": estimated,
        "progress": min(progress, 1.0),
        "peers": peers,
        "pools": pools(info.get("valuePools")),
        "upgrade": latest_upgrade(info.get("upgrades"), height),
    }


def latest_upgrade(upgrades, height):
    """{'name', 'height'} of the newest network upgrade the node reports as
    active at `height`, from getblockchaininfo's upgrades. Never guessed: an
    upgrade the node does not report is not shown."""
    if not isinstance(upgrades, dict):
        return None
    best = None
    for u in upgrades.values():
        try:
            at = int(u["activationheight"])
            name = str(u["name"])[:24]
        except (KeyError, TypeError, ValueError):
            continue
        if u.get("status") != "active" or at > height:
            continue
        if best is None or at > best["height"]:
            best = {"name": name, "height": at}
    return best


# The shielded pools. Transparent is public, and the lockbox holds the
# development fund's reserve, not people's money. A pool not listed here
# (a future upgrade) is not counted as shielded until it is added.
SHIELDED_POOLS = ("sprout", "sapling", "orchard", "ironwood")


def pools(value_pools):
    """Shielded and total ZEC (in zatoshi) from getblockchaininfo's valuePools."""
    if not isinstance(value_pools, list):
        return None
    shielded = total = 0
    by_pool = {}
    for p in value_pools:
        try:
            zat = int(p["chainValueZat"])
        except (KeyError, TypeError, ValueError):
            return None
        total += zat
        if p.get("id") in SHIELDED_POOLS:
            shielded += zat
            by_pool[p["id"]] = by_pool.get(p["id"], 0) + zat
    if total <= 0:
        return None
    return {"shieldedZat": shielded, "totalZat": total, "byPool": by_pool}


# --- When this Zakura release stops ------------------------------------------
#
# Zakura stops itself at a set block. It reports that block through its
# getdeprecationinfo call; ZAKURA_STOP_HEIGHT is only the fallback. The last
# height and stop are remembered on disk, so after the node has stopped the
# page can still say why, also when the status page itself restarts.

_stop = {"at": 0.0, "value": None}
STOP_CACHE_SECONDS = 600


def stop_height():
    """{'height', 'time', 'source'} for this Zakura release, or None."""
    now = time.time()
    if _stop["value"] is not None and now - _stop["at"] < STOP_CACHE_SECONDS:
        return _stop["value"]
    if TEST_STOP_HEIGHT > 0:
        value = {"height": TEST_STOP_HEIGHT, "time": 0, "source": "test"}
        _stop.update(at=now, value=value)
        return value
    value = None
    try:
        eos = (rpc("getdeprecationinfo") or {}).get("end_of_service") or {}
        height = int(eos["block_height"])
        if height > 0:
            value = {"height": height, "time": int(eos.get("estimated_time") or 0), "source": "node"}
    except Exception:  # noqa: BLE001 - older node or not reachable
        value = None
    if value is None and ZAKURA_STOP_HEIGHT:
        value = {"height": ZAKURA_STOP_HEIGHT, "time": 0, "source": "setting"}
    if value is not None:
        _stop.update(at=now, value=value)
    return value


def node_update(height, stop, now=None):
    """When the next node update is due, for a node at `height`."""
    if not stop or not height:
        return None
    now = time.time() if now is None else now
    left = stop["height"] - height
    # When the stop block itself is expected. The node's own estimated_time
    # keeps a safety margin, so it can be a day earlier: "by" is the safe date.
    around = int(now + max(0, left) * BLOCK_SECONDS)
    by = stop["time"] if stop.get("time") else around
    return {
        "stopHeight": stop["height"],
        "blocksLeft": left,
        "by": by,
        "around": around,
        "warn": left <= 0 or by - now <= UPDATE_WARN_DAYS * 86400,
        "soon": left <= STOP_NOTICE_BLOCKS,
    }


class LastSeen:
    """The last height and stop height, kept in a small file."""

    def __init__(self, folder):
        self.path = os.path.join(folder, "node.json")
        self.value = None
        self.saved_at = 0.0
        try:
            with open(self.path, encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data.get("height"), int) and isinstance(data.get("stop"), int):
                self.value = {"height": data["height"], "stop": data["stop"]}
        except (OSError, ValueError, AttributeError):
            pass

    def note(self, height, stop):
        value = {"height": int(height), "stop": int(stop)}
        if value == self.value:
            return
        self.value = value
        now = time.time()
        if now - self.saved_at < 60 and value["height"] < value["stop"] - 10:
            return
        self.saved_at = now
        try:
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(value, f)
            os.replace(tmp, self.path)
        except OSError:
            pass

    def stopped(self):
        """True when the node was at (or just before) its stop height."""
        v = self.value
        return bool(v) and v["stop"] > 0 and v["height"] >= v["stop"] - 2


last_seen = None  # set in main()


# --- The wallet server keeping up -------------------------------------------

_paused = {"since": None}


def zaino_height():
    """Zaino's own latest block from its JSON-RPC, or None when unknown."""
    if not ZAINO_RPC:
        return None
    body = json.dumps({"jsonrpc": "2.0", "id": "rockit", "method": "getblockcount", "params": []}).encode()
    req = urllib.request.Request(ZAINO_RPC, data=body, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=3) as resp:
            data = json.loads(resp.read(1 << 16))
        return int(data["result"])
    except Exception:  # noqa: BLE001 - not answering is "unknown", not "paused"
        return None


def wallet_server():
    """How far the wallet server is: {"height", "state"}, or None when unknown.
    Zingod reports its state ("syncing" while it catches up); Zaino only its
    latest block."""
    if not WALLET_STATUS:
        height = zaino_height()
        return None if height is None else {"height": height, "state": "serving"}
    try:
        with urllib.request.urlopen(WALLET_STATUS, timeout=3) as resp:
            data = json.loads(resp.read(1 << 16))
        served = (data.get("chain") or {}).get("served")
        return {
            "height": None if served is None else int(served),
            "state": str(data.get("state") or ""),
        }
    except Exception:  # noqa: BLE001 - not answering is "unknown", not "paused"
        return None


def catching_up(node_height, ws):
    """Zingod still reading the chain (its first sync, or after a long stop):
    it serves wallets, but further back than PAUSED_LAG blocks. Shown at once,
    with how far it is, instead of "Wallets paused"."""
    if not ws or ws["state"] not in ("provisioning", "syncing"):
        return None
    height = ws["height"] or 0
    if node_height - height <= PAUSED_LAG:
        return None
    return {"height": height, "target": node_height, "progress": round(height / node_height, 4)}


_down = {"since": None}


def recent_upgrade(n):
    """The node's newest upgrade if it activated in the last ~30 days."""
    u = n.get("upgrade")
    if not u or not n.get("height"):
        return None
    return u if 0 <= n["height"] - u["height"] <= UPGRADE_RECENT_BLOCKS else None


def wallets_down_after_upgrade(n, wallets_open, now):
    """True once the wallet server has been closed for UPGRADE_DOWN_AFTER
    seconds while the node is in sync past a recent upgrade."""
    if wallets_open or recent_upgrade(n) is None:
        _down["since"] = None
        return False
    if _down["since"] is None:
        _down["since"] = now
    return now - _down["since"] >= UPGRADE_DOWN_AFTER


def wallets_paused(node_height, wallet_height, now):
    """True once the wallet server has been more than PAUSED_LAG blocks behind the node
    for PAUSED_AFTER seconds."""
    if wallet_height is None or node_height - wallet_height <= PAUSED_LAG:
        _paused["since"] = None
        return False
    if _paused["since"] is None:
        _paused["since"] = now
    return now - _paused["since"] >= PAUSED_AFTER


def privacy():
    if NODE_INBOUND:
        return {"mode": "supporter", "inbound": True}
    return {"mode": "private", "inbound": False}


def status():
    with _lock:
        now = time.time()
        if _cache["value"] is not None and now - _cache["at"] < CACHE_SECONDS:
            return _cache["value"]
        n = node()
        wallets = port_open(WALLET_ADDR)
        stop = stop_height() if n["reachable"] else None
        update = node_update(n.get("height"), stop, now) if n["reachable"] else None
        if stop and last_seen is not None and n.get("height"):
            last_seen.note(n["height"], stop["height"])
        wallet_height = None
        catch_up = None
        if not n["reachable"]:
            phase = "update" if last_seen is not None and last_seen.stopped() else "starting"
        elif update and update["blocksLeft"] <= 0:
            phase = "update"
        elif n["progress"] < 0.999:
            phase = "syncing"
        elif not wallets:
            phase = "paused" if wallets_down_after_upgrade(n, False, now) else "opening"
        else:
            wallets_down_after_upgrade(n, True, now)
            ws = wallet_server()
            wallet_height = ws["height"] if ws else None
            catch_up = catching_up(n["height"], ws)
            lagging = wallets_paused(n["height"], wallet_height, now)
            phase = "paused" if catch_up or lagging else "ready"
        upgrade = recent_upgrade(n) if n["reachable"] else None
        paused_for = (
            upgrade["name"]
            if phase == "paused" and not catch_up and upgrade and (wallet_height is None or wallet_height < n["height"])
            else None
        )
        if phase == "update" and update is None and last_seen is not None and last_seen.value:
            update = {
                "stopHeight": last_seen.value["stop"],
                "blocksLeft": 0,
                "by": int(now),
                "around": int(now),
                "warn": True,
                "soon": True,
            }
        value = {
            "phase": phase,
            "node": n,
            "update": update,
            "walletServer": {
                "open": wallets,
                "port": WALLET_PORT,
                "height": wallet_height,
                "pausedFor": paused_for,
                "catchingUp": catch_up,
                "software": WALLET_SERVER_NAME or None,
            },
            "disk": disk(),
            "privacy": privacy(),
            "version": APP_VERSION,
        }
        _cache.update(at=now, value=value)
        return value


# --- What the node sees of the network --------------------------------------
#
# For the page's cards: the latest blocks and how many of their transactions
# were shielded, the software the node's peers run, and when this Zakura
# release stops. Peer addresses are dropped as soon as the reply arrives.

_net_lock = threading.Lock()
_net_cache = {"at": 0.0, "value": None}
_blocks = {}  # height -> summary, only the last BLOCKS_SHOWN are kept


def _zat(value):
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _actions(bundle):
    if isinstance(bundle, dict) and isinstance(bundle.get("actions"), list):
        return bundle["actions"]
    return []


def tx_kind(tx):
    """How a transaction from getblock (verbosity 2) counts on the page.

    coinbase:    the miner's reward, left out of the counts
    shielded:    fully shielded (nothing transparent in or out), or moving
                 transparent ZEC into a shielded pool
    transparent: everything else, including moving ZEC out of a shielded pool
    """
    vin = tx.get("vin") or []
    if any(isinstance(i, dict) and "coinbase" in i for i in vin):
        return "coinbase"
    orchard, ironwood = tx.get("orchard"), tx.get("ironwood")
    has_shielded = bool(
        tx.get("vShieldedSpend")
        or tx.get("vShieldedOutput")
        or tx.get("vjoinsplit")
        or _actions(orchard)
        or _actions(ironwood)
    )
    if not has_shielded:
        return "transparent"
    transparent_in, transparent_out = bool(vin), bool(tx.get("vout"))
    if not transparent_in and not transparent_out:
        return "shielded"
    if transparent_in:
        # A pool's value balance is what leaves it, so a negative sum is ZEC
        # going into the shielded pools.
        out_of_pools = _zat(tx.get("valueBalanceZat"))
        for bundle in (orchard, ironwood):
            if isinstance(bundle, dict):
                out_of_pools += _zat(bundle.get("valueBalanceZat"))
        if out_of_pools < 0:
            return "shielded"
    return "transparent"


def block_summary(height):
    block = rpc("getblock", [str(height), 2], timeout=10) or {}
    kinds = [tx_kind(t) for t in block.get("tx") or [] if isinstance(t, dict)]
    counted = [k for k in kinds if k != "coinbase"]
    return {
        "height": height,
        "time": _zat(block.get("time")),
        "tx": len(counted),
        "shielded": counted.count("shielded"),
    }


def recent_blocks(tip):
    """The last BLOCKS_SHOWN blocks up to tip, oldest first. Each block is
    fetched once; a block that cannot be read now is left out."""
    wanted = range(max(1, tip - BLOCKS_SHOWN + 1), tip + 1)
    for height in wanted:
        if height not in _blocks:
            try:
                _blocks[height] = block_summary(height)
            except Exception:  # noqa: BLE001 - try again next time
                pass
    for height in list(_blocks):
        if height not in wanted:
            del _blocks[height]
    return [_blocks[h] for h in wanted if h in _blocks]


SOFTWARE_NAMES = {"MagicBean": "zcashd"}


def software(subver, parts=2):
    """'/Zakura:1.8.9/' -> 'Zakura 1.8' (peers, grouped by release line), or
    'Zakura 1.8.9' with parts=3 (your own node). Only letters, digits and
    dots, short."""
    first = str(subver or "").strip("/").split("/")[0]
    name, _, version = first.partition(":")
    name = "".join(c for c in name if c.isalnum())[:16]
    name = SOFTWARE_NAMES.get(name, name) or "Unknown"
    version = ".".join(version.split("(")[0].split(".")[:parts])
    version = "".join(c for c in version if c.isdigit() or c == ".")[:8]
    return f"{name} {version}".strip()


def peer_software(peers, top=3):
    """Peers counted by software: the most common ones, the rest as Other."""
    counts = {}
    for p in peers or []:
        if isinstance(p, dict):
            name = software(p.get("subver"))
            counts[name] = counts.get(name, 0) + 1
    ranked = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
    listed = [{"name": n, "count": c} for n, c in ranked[:top]]
    rest = sum(c for _, c in ranked[top:])
    if rest:
        listed.append({"name": "Other", "count": rest})
    return listed


def network():
    with _net_lock:
        now = time.time()
        if _net_cache["value"] is not None and now - _net_cache["at"] < NETWORK_CACHE_SECONDS:
            return _net_cache["value"]
        s = status()
        n = s["node"]
        value = {"since": int(STARTED), "node": None, "peers": [], "blocks": [], "update": None}
        if n.get("reachable"):
            try:
                info = rpc("getinfo") or {}
                value["node"] = software(info.get("subversion"), parts=3)
            except Exception:  # noqa: BLE001
                pass
            try:
                value["peers"] = peer_software(rpc("getpeerinfo"))
            except Exception:  # noqa: BLE001
                pass
            if s["phase"] in ("ready", "opening"):
                value["blocks"] = recent_blocks(n["height"])
            value["update"] = node_update(n.get("height"), stop_height(), now)
        _net_cache.update(at=now, value=value)
        return value


def widget():
    """The sync widget on the Umbrel home screen."""
    s = status()
    n = s["node"]
    if s["phase"] == "starting":
        text, label, progress = "Starting", "The node is starting", 0
    elif s["phase"] == "syncing":
        text = f"{n['progress'] * 100:.1f}%"
        label = f"Syncing · block {n['height']:,} of {n['estimatedHeight']:,}"
        progress = n["progress"]
    elif s["phase"] == "opening":
        text, label, progress = "Almost ready", "Opening the wallet port", 1
    elif s["phase"] == "update":
        text, label, progress = "Paused", "Waiting for the Zakura update", 1
    elif s["phase"] == "paused" and s["walletServer"].get("catchingUp"):
        c = s["walletServer"]["catchingUp"]
        text = f"{c['progress'] * 100:.1f}%"
        label = f"Wallet server catching up · block {c['height']:,} of {c['target']:,}"
        progress = c["progress"]
    elif s["phase"] == "paused" and s["walletServer"].get("pausedFor"):
        text = "Wallets paused"
        label = f"The wallet server is waiting for its {s['walletServer']['pausedFor']} update"
        progress = 1
    elif s["phase"] == "paused":
        text, label, progress = "Wallets paused", "The wallet server stopped following the node", 1
    else:
        text, label, progress = "Synced", f"Block {n['height']:,} · checked by you", 1
    return {
        "type": "text-with-progress",
        "refresh": "30s",
        "link": "",
        "title": "Zcash node",
        "text": text,
        "progressLabel": label,
        "progress": round(progress, 4),
    }


def widget_stats():
    """The four-tile widget: what the node does for privacy and the network."""
    s = status()
    n = s["node"]
    p = n.get("pools") if n.get("reachable") else None
    if p:
        share = p["shieldedZat"] * 100 / p["totalZat"]
        shielded = (f"{share:.0f}%", "of ZEC")
    else:
        shielded = ("–", "of ZEC")
    peers = n.get("peers") if n.get("reachable") else None
    inbound = s["privacy"]["inbound"]
    return {
        "type": "four-stats",
        "refresh": "30s",
        "link": "",
        "items": [
            {"title": "Shielded", "text": shielded[0], "subtext": shielded[1]},
            {"title": "Network", "text": "–" if peers is None else f"{peers:,}", "subtext": "peers"},
            {
                "title": "Wallets",
                "text": (
                    "Catching up" if s["walletServer"].get("catchingUp")
                    else "Paused" if s["phase"] == "paused"
                    else "Ready" if s["walletServer"]["open"]
                    else "Not ready"
                ),
                "subtext": "",
            },
            {
                "title": "Mode",
                "text": "Supporter" if inbound else "Private",
                "subtext": "node",
            },
        ],
    }


# --- Other wallets (Tailscale) --------------------------------------------
#
# Off by default. Turning it on logs the Rock's own Tailscale node in to the
# owner's tailnet and serves HTTPS on WALLET_HTTPS_PORT in front of Zingod, so
# wallets that need a trusted certificate (Zodl, Vizor) can connect. Tailscale
# runs as the same user as this server, which its local API needs for changes.


class TailscaleError(Exception):
    pass


def ts_call(method, path, body=None, timeout=5):
    """One request to tailscaled's local API. Returns the decoded JSON or None."""
    if not TS_SOCKET:
        raise TailscaleError("not configured")
    data = b"" if body is None else json.dumps(body).encode()
    head = (
        f"{method} {path} HTTP/1.0\r\n"
        "Host: local-tailscaled.sock\r\n"
        "Sec-Tailscale: localapi\r\n"
        "Content-Type: application/json\r\n"
        f"Content-Length: {len(data)}\r\n\r\n"
    ).encode()
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        s.connect(TS_SOCKET)
        s.sendall(head + data)
        raw = s.makefile("rb").read(TS_MAX_REPLY)
    except OSError as e:
        raise TailscaleError(str(e)) from None
    finally:
        s.close()
    top, _, payload = raw.partition(b"\r\n\r\n")
    try:
        code = int(top.split(b" ", 2)[1])
    except (IndexError, ValueError):
        raise TailscaleError("bad reply") from None
    if code >= 300:
        raise TailscaleError(f"{path}: {code}")
    if not payload.strip():
        return None
    try:
        return json.loads(payload)
    except ValueError:
        raise TailscaleError("bad reply") from None


def phone_forward():
    """This server's encrypted phone port, as the Tailscale node reaches it."""
    if PHONE_FORWARD:
        return PHONE_FORWARD
    try:
        ip = socket.gethostbyname(socket.gethostname())
    except OSError:
        ip = "127.0.0.1"
    return f"{ip}:{TLS_PORT}"


def serve_config(name):
    """Two ports, nothing else.

    9067: HTTPS with Tailscale's trusted certificate, passed on to Zingod, for
          any wallet (Zodl, Vizor, Lock it, Flip it).
    TLS_PORT (8139): passed through untouched to the Rock it app's own
          encrypted port, so the app still trusts only the Rock's fingerprint.
    """
    return {
        "TCP": {
            str(WALLET_HTTPS_PORT): {"HTTPS": True},
            str(TLS_PORT): {"TCPForward": phone_forward()},
        },
        "Web": {
            f"{name}:{WALLET_HTTPS_PORT}": {
                "Handlers": {"/": {"Proxy": f"http://{WALLET_ADDR}"}}
            }
        },
    }


def ensure_serve(name):
    wanted = serve_config(name)
    current = ts_call("GET", "/localapi/v0/serve-config") or {}
    if {k: current.get(k) for k in ("TCP", "Web")} != wanted or current.get("AllowFunnel"):
        ts_call("POST", "/localapi/v0/serve-config", wanted)


def other_wallets():
    """The option's state for the page.

    off:         not logged in (the default)
    login:       a login was started; `link` is Tailscale's login page
    approve:     logged in, waiting for the owner to approve the device
    nohttps:     logged in, but HTTPS certificates are off in the tailnet
    on:          serving; `address` is what to enter in the wallet
    unavailable: Tailscale cannot be reached
    """
    if not TS_SOCKET:
        return {"state": "unavailable"}
    try:
        st = ts_call("GET", "/localapi/v0/status?peers=false") or {}
        backend = st.get("BackendState")
        if backend == "Running":
            name = str((st.get("Self") or {}).get("DNSName") or "").rstrip(".")
            if not name or name not in (st.get("CertDomains") or []):
                return {"state": "nohttps", "name": name}
            ensure_serve(name)
            return {
                "state": "on",
                "name": name,
                "address": f"https://{name}:{WALLET_HTTPS_PORT}",
            }
        if backend == "NeedsMachineAuth":
            return {"state": "approve"}
        link = str(st.get("AuthURL") or "")
        if backend in ("NeedsLogin", "Starting") and link.startswith("https://"):
            return {"state": "login", "link": link}
        return {"state": "off"}
    except TailscaleError:
        return {"state": "unavailable"}


def phone_status():
    """The status for a paired iPhone, plus the one address for all wallets
    when Other wallets is on (left out when it is not)."""
    value = dict(status())
    w = other_wallets()
    if w.get("state") == "on":
        value["otherWallets"] = {"name": w["name"], "address": w["address"]}
    return value


def other_wallets_on():
    if not TS_SOCKET:
        return other_wallets()
    try:
        ts_call(
            "PATCH",
            "/localapi/v0/prefs",
            {
                "Hostname": TS_HOSTNAME,
                "HostnameSet": True,
                "WantRunning": True,
                "WantRunningSet": True,
            },
        )
        st = ts_call("GET", "/localapi/v0/status?peers=false") or {}
        if st.get("BackendState") != "Running":
            ts_call("POST", "/localapi/v0/login-interactive")
            # The login link arrives from Tailscale's servers a moment later.
            for _ in range(20):
                state = other_wallets()
                if state["state"] != "off":
                    return state
                time.sleep(0.25)
    except TailscaleError:
        return {"state": "unavailable"}
    return other_wallets()


def other_wallets_off():
    if not TS_SOCKET:
        return other_wallets()
    try:
        ts_call("POST", "/localapi/v0/serve-config", {})
        ts_call("POST", "/localapi/v0/logout")
    except TailscaleError:
        return {"state": "unavailable"}
    return other_wallets()


# --- Pairing --------------------------------------------------------------


def clean_code(text):
    """'abcd-efgh' -> 'ABCDEFGH'. Ignores spaces, dashes and anything that is
    not a plain letter or digit."""
    return "".join(c for c in str(text).upper() if c.isascii() and c.isalnum())[:32]


def clean_name(text):
    name = "".join(c for c in str(text) if c.isprintable()).strip()[:MAX_NAME]
    return name or "iPhone"


def key_hash(key):
    return hashlib.sha256(key.encode()).hexdigest()


class Pairing:
    """Paired iPhones (on disk) and the current pairing code (in memory)."""

    def __init__(self, folder, clock=time.time):
        self.path = os.path.join(folder, "devices.json")
        self.clock = clock
        self.lock = threading.Lock()
        self.code = None  # {"value", "expires", "tries"}
        self.senders = {}  # address -> [wrong tries, first wrong try]
        # A devices file that cannot be read is kept as it is, never written
        # over: pairing stops until someone looks at it.
        self.damaged = False
        self.devices = self._load()

    # Storage

    def _load(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                data = json.load(f)
        except FileNotFoundError:
            return []
        except (OSError, ValueError):
            return self._damaged()
        devices = data.get("devices") if isinstance(data, dict) else None
        if not isinstance(devices, list):
            return self._damaged()
        return [
            d
            for d in devices
            if isinstance(d, dict)
            and isinstance(d.get("id"), str)
            and isinstance(d.get("hash"), str)
        ]

    def _damaged(self):
        self.damaged = True
        print(f"rockit: {self.path} cannot be read; it is kept as it is and pairing is off",
              file=sys.stderr, flush=True)
        return []

    def _save(self):
        if self.damaged:
            return
        tmp = self.path + ".tmp"
        try:
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump({"devices": self.devices}, f)
            os.replace(tmp, self.path)
        except OSError:
            # Kept in memory until the app restarts.
            pass

    # The code on the page

    def current_code(self, fresh=False):
        """The code the page shows; a new one when it expired or was used."""
        with self.lock:
            now = self.clock()
            if fresh or self.code is None or self.code["expires"] <= now:
                value = "".join(
                    secrets.choice(CODE_ALPHABET) for _ in range(CODE_LENGTH)
                )
                self.code = {"value": value, "expires": now + CODE_SECONDS, "tries": 0}
            return {"code": self.code["value"], "expires": int(self.code["expires"])}

    # The phone

    def pair(self, code, name, sender=""):
        """Returns (http status, body)."""
        with self.lock:
            now = self.clock()
            if self.damaged:
                return 503, {"error": "devices"}
            tries = self.senders.get(sender)
            if tries and now - tries[1] > SENDER_WINDOW:
                tries = None
                self.senders.pop(sender, None)
            if tries and tries[0] >= SENDER_TRIES:
                return 429, {"error": "tries"}
            current = self.code
            if current is None or current["expires"] <= now:
                return 403, {"error": "expired"}
            if len(self.devices) >= MAX_DEVICES:
                return 409, {"error": "full"}
            if not hmac.compare_digest(clean_code(code), current["value"]):
                if tries is None:
                    tries = self.senders[sender] = [0, now]
                tries[0] += 1
                current["tries"] += 1
                if current["tries"] >= CODE_TRIES:
                    self.code = None
                if tries[0] >= SENDER_TRIES or self.code is None:
                    return 429, {"error": "tries"}
                return 403, {"error": "code"}
            self.code = None  # one use
            self.senders.clear()
            key = secrets.token_urlsafe(32)
            device = {
                "id": secrets.token_hex(8),
                "name": clean_name(name),
                "hash": key_hash(key),
                "added": int(now),
                "seen": int(now),
            }
            self.devices.append(device)
            self._save()
            return 200, {"id": device["id"], "key": key}

    def check(self, header):
        """The device for an 'Authorization: Bearer <key>' header, or None."""
        if not header or not header.startswith("Bearer "):
            return None
        wanted = key_hash(header[len("Bearer "):].strip())
        with self.lock:
            for d in self.devices:
                if hmac.compare_digest(d["hash"], wanted):
                    now = int(self.clock())
                    if now - int(d.get("seen") or 0) >= SEEN_EVERY:
                        d["seen"] = now
                        self._save()
                    return d
        return None

    # The page

    def listing(self):
        with self.lock:
            return [
                {
                    "id": d["id"],
                    "name": d.get("name") or "iPhone",
                    "added": d.get("added"),
                    "seen": d.get("seen"),
                }
                for d in self.devices
            ]

    def remove(self, device_id):
        with self.lock:
            before = len(self.devices)
            self.devices = [d for d in self.devices if d["id"] != device_id]
            if len(self.devices) == before:
                return False
            self._save()
            return True


# --- HTTPS ----------------------------------------------------------------


def b64url(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def fingerprint(cert_pem):
    """SHA-256 of the certificate (DER), base64url: what the QR carries."""
    return b64url(hashlib.sha256(ssl.PEM_cert_to_DER_cert(cert_pem)).digest())


def ensure_cert(folder):
    """The Rock's own certificate (EC P-256, ten years), made on first start.

    Returns (cert path, key path, fingerprint), or None when it cannot be
    made; the iPhone app then cannot connect, but the page still works.
    """
    tls = os.path.join(folder, "tls")
    cert = os.path.join(tls, "cert.pem")
    key = os.path.join(tls, "key.pem")
    if not (os.path.exists(cert) and os.path.exists(key)):
        old = os.umask(0o077)
        try:
            os.makedirs(tls, mode=0o700, exist_ok=True)
            subprocess.run(
                [
                    "openssl", "req", "-x509", "-newkey", "ec",
                    "-pkeyopt", "ec_paramgen_curve:prime256v1",
                    "-nodes", "-days", "3650", "-subj", "/CN=Zecky Rock it",
                    "-keyout", key, "-out", cert,
                ],
                check=True,
                capture_output=True,
                timeout=60,
            )
        except (OSError, subprocess.SubprocessError):
            return None
        finally:
            os.umask(old)
    try:
        with open(cert, encoding="ascii") as f:
            return cert, key, fingerprint(f.read())
    except (OSError, ValueError):
        return None


def tls_info():
    return {"port": TLS_PORT, "pin": TLS[2]} if TLS else None


pairing = None  # set in main()
TLS = None  # (cert, key, fingerprint), set in main()


# --- HTTP -----------------------------------------------------------------


def page_csp(html_path):
    """The page's Content-Security-Policy: its own files only, and its one
    inline script by hash, so nothing injected into the page can run."""
    hashes = []
    try:
        with open(html_path, encoding="utf-8") as f:
            html = f.read()
        start = 0
        while True:
            i = html.find("<script>", start)
            if i < 0:
                break
            j = html.find("</script>", i)
            body = html[i + len("<script>"):j]
            hashes.append("'sha256-" + base64.b64encode(hashlib.sha256(body.encode()).digest()).decode() + "'")
            start = j
    except OSError:
        pass
    return "; ".join([
        "default-src 'none'",
        "script-src 'self' " + " ".join(hashes),
        "style-src 'self' 'unsafe-inline'",
        "img-src 'self' data:",
        "font-src 'self'",
        "connect-src 'self'",
        "base-uri 'none'",
        "form-action 'none'",
        "frame-ancestors 'none'",
    ])


PAGE_CSP = page_csp(os.path.join(HERE, "index.html"))


class Handler(BaseHTTPRequestHandler):
    """The page and its API, behind the Umbrel login (plain HTTP on 8080).

    Only Umbrel itself may connect here (PAGE_CLIENTS), so other apps on the
    Umbrel cannot go around the login.
    """

    server_version = "RockIt"
    sys_version = ""
    secure = False
    timeout = 30  # seconds a connection may sit idle

    def send(self, code, body, ctype, cache=False):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "max-age=86400" if cache else "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        if ctype.startswith("text/html"):
            self.send_header("Content-Security-Policy", PAGE_CSP)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def send_json(self, value, code=200):
        self.send(code, json.dumps(value).encode(), "application/json")

    def read_json(self):
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return None
        if length <= 0 or length > MAX_BODY:
            return None
        try:
            value = json.loads(self.rfile.read(length))
        except ValueError:
            return None
        return value if isinstance(value, dict) else None

    def path_only(self):
        return self.path.split("?", 1)[0]

    def page_refused(self):
        if self.secure or self.client_address[0] in PAGE_CLIENTS:
            return False
        self.send_json({"error": "forbidden"}, 403)
        return True

    def do_GET(self):  # noqa: N802 - http.server naming
        if self.page_refused():
            return
        path = self.path_only()
        if path.startswith("/phone/"):
            self.phone_get(path)
        elif self.secure:
            self.send(404, b"Not found", "text/plain")
        elif path in ("/", "/index.html"):
            self.file("index.html", "text/html; charset=utf-8")
        elif path == "/icon.svg":
            self.file("icon.svg", "image/svg+xml")
        elif path == "/qr.js":
            self.file("qr.js", "text/javascript; charset=utf-8")
        elif path == "/planet.js":
            self.file("planet.js", "text/javascript; charset=utf-8")
        elif path in FONTS:
            self.file(path[1:], "font/woff2", cache=True)
        elif path == "/api/status":
            self.send_json(status())
        elif path == "/api/network":
            self.send_json(network())
        elif path == "/api/widget":
            self.send_json(widget())
        elif path == "/api/widget/stats":
            self.send_json(widget_stats())
        elif path == "/api/wallets":
            self.send_json(other_wallets())
        elif path == "/api/pairing":
            self.send_json(
                {
                    **pairing.current_code(),
                    "devices": pairing.listing(),
                    "tls": tls_info(),
                }
            )
        else:
            self.send(404, b"Not found", "text/plain")

    do_HEAD = do_GET

    def do_POST(self):  # noqa: N802
        if self.page_refused():
            return
        path = self.path_only()
        body = self.read_json()
        if body is None:
            self.send_json({"error": "body"}, 400)
            return
        if path.startswith("/phone/"):
            self.phone_post(path, body)
            return
        if self.secure:
            self.send_json({"error": "not found"}, 404)
            return
        # The page's own actions. The custom header cannot be sent by another
        # site without a CORS preflight, which this server never allows.
        if self.headers.get("X-Rock-It") != "1":
            self.send_json({"error": "forbidden"}, 403)
        elif path == "/api/pairing/new":
            self.send_json(
                {
                    **pairing.current_code(fresh=True),
                    "devices": pairing.listing(),
                    "tls": tls_info(),
                }
            )
        elif path == "/api/devices/remove":
            removed = pairing.remove(str(body.get("id", "")))
            self.send_json({"removed": removed, "devices": pairing.listing()})
        elif path == "/api/wallets/on":
            self.send_json(other_wallets_on())
        elif path == "/api/wallets/off":
            self.send_json(other_wallets_off())
        else:
            self.send_json({"error": "not found"}, 404)

    # The iPhone app: HTTPS only, so the code and the key never travel in the
    # clear. Over plain HTTP it is told where to go instead.

    def plain_refused(self):
        if self.secure:
            return False
        self.send_json({"error": "tls", "tls": tls_info()}, 426)
        return True

    def phone_get(self, path):
        if self.plain_refused():
            return
        if path == "/phone/hello":
            self.send_json({"rockit": True, "version": APP_VERSION})
        elif path == "/phone/status":
            if pairing.check(self.headers.get("Authorization")) is None:
                self.send_json({"error": "unpaired"}, 401)
            else:
                self.send_json(phone_status())
        else:
            self.send_json({"error": "not found"}, 404)

    def phone_post(self, path, body):
        if self.plain_refused():
            return
        if path == "/phone/pair":
            code, value = pairing.pair(
                body.get("code", ""), body.get("name", ""), self.client_address[0]
            )
            if code in (403, 429) and value.get("error") in ("code", "tries"):
                time.sleep(WRONG_DELAY)
            self.send_json(value, code)
        else:
            self.send_json({"error": "not found"}, 404)

    def file(self, name, ctype, cache=False):
        with open(os.path.join(HERE, name), "rb") as f:
            self.send(200, f.read(), ctype, cache)

    def log_message(self, fmt, *args):
        pass  # keep the logs quiet; nothing here is worth keeping


class PhoneHandler(Handler):
    """Only /phone/*, over HTTPS on its own port (published to the network)."""

    secure = True


class LimitedServer(ThreadingHTTPServer):
    """A threading server that takes at most `total` connections at once, and
    at most `per_address` from one address. Over the limit, a new connection
    is closed straight away and the server carries on."""

    def __init__(self, address, handler, total=MAX_CONNECTIONS, per_address=None, deadline=None):
        self.total = total
        self.per_address = per_address
        self.deadline = deadline
        self.active = 0
        self.by_address = {}
        self.limit_lock = threading.Lock()
        super().__init__(address, handler)

    def admit(self, ip):
        with self.limit_lock:
            if self.active >= self.total:
                return False
            if self.per_address and self.by_address.get(ip, 0) >= self.per_address:
                return False
            self.active += 1
            self.by_address[ip] = self.by_address.get(ip, 0) + 1
            return True

    def release(self, ip):
        with self.limit_lock:
            self.active -= 1
            left = self.by_address.get(ip, 1) - 1
            if left > 0:
                self.by_address[ip] = left
            else:
                self.by_address.pop(ip, None)

    def process_request(self, request, client_address):
        if not self.admit(client_address[0]):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except Exception:  # noqa: BLE001 - the thread did not start
            self.release(client_address[0])
            self.shutdown_request(request)

    def process_request_thread(self, request, client_address):
        timer = None
        if self.deadline:
            # Past the deadline the connection is cut, whatever the client does.
            timer = threading.Timer(self.deadline, _cut, (request,))
            timer.daemon = True
            timer.start()
        try:
            super().process_request_thread(request, client_address)
        finally:
            if timer is not None:
                timer.cancel()
            self.release(client_address[0])


def _cut(sock):
    try:
        sock.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass


def tls_server(cert, key, port):
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    # Every iPhone that runs the Rock it app speaks TLS 1.3.
    context.minimum_version = ssl.TLSVersion.TLSv1_3
    context.load_cert_chain(cert, key)
    httpd = LimitedServer(
        ("0.0.0.0", port), PhoneHandler, per_address=MAX_PHONE_PER_ADDRESS,
        deadline=PHONE_DEADLINE,
    )
    # A refused handshake (an old TLS version, a port scan) is not worth a
    # stack trace in the logs.
    httpd.handle_error = lambda request, client_address: None
    # The handshake happens on the first read, in the request's own thread,
    # so a slow client cannot hold up the others.
    httpd.socket = context.wrap_socket(
        httpd.socket, server_side=True, do_handshake_on_connect=False
    )
    return httpd


# The user the server runs as. It starts as root only to give the data folder
# to this user (Docker makes a missing folder owned by root), then drops to it.
RUN_AS = int(os.environ.get("RUN_AS", "1000"))


def own_and_drop(*folders, uid=RUN_AS):
    if os.geteuid() != 0:
        return
    try:
        for folder in folders:
            os.makedirs(folder, exist_ok=True)
            for root, dirs, files in os.walk(folder):
                for name in [root] + [os.path.join(root, n) for n in dirs + files]:
                    os.lchown(name, uid, uid)
    except OSError:
        pass  # the server still starts; pairing then lives in memory
    os.setgroups([])
    os.setgid(uid)
    os.setuid(uid)
    if os.geteuid() == 0:
        raise SystemExit("could not drop root")


def main():
    global pairing, TLS, last_seen
    # TS_DIR holds only Tailscale's control socket (its state stays in its own
    # container); it runs as the same user, so it gets that folder too.
    own_and_drop(PAIR_DIR, *([TS_DIR] if TS_DIR else []))
    pairing = Pairing(PAIR_DIR)
    last_seen = LastSeen(PAIR_DIR)
    TLS = ensure_cert(PAIR_DIR)
    if TLS:
        phone = tls_server(TLS[0], TLS[1], TLS_PORT)
        threading.Thread(target=phone.serve_forever, daemon=True).start()
    LimitedServer(("0.0.0.0", LISTEN_PORT), Handler).serve_forever()


if __name__ == "__main__":
    main()
