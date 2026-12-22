"""Tests for the Rock it status server's pairing. Run: python3 -m unittest -v"""

import base64
import hashlib
import json
import os
import socket
import ssl
import time
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import server


# The real status(), before any test swaps it for a stub.
REAL_STATUS = server.status
REAL_WALLET_SERVER = server.wallet_server

class Clock:
    def __init__(self):
        self.now = 1_000_000.0

    def __call__(self):
        return self.now


class PairingTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.clock = Clock()
        self.p = server.Pairing(self.dir, clock=self.clock)

    def test_pair_once_with_the_code(self):
        code = self.p.current_code()["code"]
        status, body = self.p.pair(code[:4].lower() + "-" + code[4:], "Phone")
        self.assertEqual(status, 200)
        self.assertIsNotNone(self.p.check("Bearer " + body["key"]))
        # Used up.
        status, _ = self.p.pair(code, "Again")
        self.assertEqual(status, 403)

    def test_no_code_until_the_page_shows_one(self):
        self.assertEqual(self.p.pair("ABCDEFGH", "x")[0], 403)

    def test_code_expires(self):
        code = self.p.current_code()["code"]
        self.clock.now += server.CODE_SECONDS + 1
        self.assertEqual(self.p.pair(code, "x")[0], 403)

    def test_wrong_tries_count_per_sender(self):
        code = self.p.current_code()["code"]
        for _ in range(server.SENDER_TRIES - 1):
            self.assertEqual(self.p.pair("WRONGWRO", "x", "10.0.0.66")[0], 403)
        self.assertEqual(self.p.pair("WRONGWRO", "x", "10.0.0.66")[0], 429)
        # That sender is shut out, even with the right code...
        self.assertEqual(self.p.pair(code, "x", "10.0.0.66")[0], 429)
        # ...but the owner's phone can still pair.
        self.assertEqual(self.p.pair(code, "Phone", "10.0.0.5")[0], 200)

    def test_sender_lock_ends_after_the_window(self):
        for _ in range(server.SENDER_TRIES):
            self.p.pair("WRONGWRO", "x", "10.0.0.66")
        self.clock.now += server.SENDER_WINDOW + 1
        code = self.p.current_code()["code"]
        self.assertEqual(self.p.pair(code, "x", "10.0.0.66")[0], 200)

    def test_many_wrong_tries_in_all_kill_the_code(self):
        code = self.p.current_code()["code"]
        for i in range(server.CODE_TRIES):
            self.p.pair("WRONGWRO", "x", "10.0.1.%d" % i)
        self.assertEqual(self.p.pair(code, "x", "10.0.0.5")[0], 403)

    def test_odd_codes_are_refused_not_crashed(self):
        code = self.p.current_code()["code"]
        for odd in ("\u00c9\u00c9\u00c9\u00c9\u00c9\u00c9\u00c9\u00c9", "\u0663" * 8, "x" * 5000, None, 12345678):
            self.assertEqual(self.p.pair(odd, "x", "10.0.0.%d" % len(str(odd)))[0], 403)
        self.assertEqual(self.p.pair(code, "x", "10.0.0.5")[0], 200)

    def test_damaged_devices_file_is_kept(self):
        path = os.path.join(self.dir, "devices.json")
        with open(path, "w") as f:
            f.write("{not json")
        p = server.Pairing(self.dir, clock=self.clock)
        self.assertTrue(p.damaged)
        code = p.current_code()["code"]
        self.assertEqual(p.pair(code, "x", "10.0.0.5")[0], 503)
        with open(path) as f:
            self.assertEqual(f.read(), "{not json")

    def test_keys_are_stored_hashed_and_survive_restart(self):
        code = self.p.current_code()["code"]
        _, body = self.p.pair(code, "Phone")
        with open(os.path.join(self.dir, "devices.json")) as f:
            stored = f.read()
        self.assertNotIn(body["key"], stored)
        again = server.Pairing(self.dir, clock=self.clock)
        self.assertIsNotNone(again.check("Bearer " + body["key"]))

    def test_remove_device(self):
        code = self.p.current_code()["code"]
        _, body = self.p.pair(code, "Phone")
        self.assertTrue(self.p.remove(body["id"]))
        self.assertIsNone(self.p.check("Bearer " + body["key"]))
        self.assertFalse(self.p.remove(body["id"]))

    def test_bad_headers(self):
        for h in (None, "", "Basic abc", "Bearer ", "Bearer nope"):
            self.assertIsNone(self.p.check(h))

    def test_name_is_cleaned(self):
        code = self.p.current_code()["code"]
        _, body = self.p.pair(code, "  \x00" + "a" * 100)
        self.assertEqual(self.p.listing()[0]["name"], "a" * server.MAX_NAME)


POOLS = [
    {"id": "transparent", "chainValueZat": 1195785402182148},
    {"id": "sprout", "chainValueZat": 2230944195128},
    {"id": "sapling", "chainValueZat": 47446097337494},
    {"id": "orchard", "chainValueZat": 35032947967991},
    {"id": "lockbox", "chainValueZat": 7024462500000},
    {"id": "ironwood", "chainValueZat": 411605474871719},
]


class WidgetTest(unittest.TestCase):
    def setUp(self):
        self.saved = server.status

    def tearDown(self):
        server.status = self.saved

    def fake(self, phase, **node):
        n = {"reachable": phase != "starting", "height": 3521037,
             "estimatedHeight": 3521037, "progress": 1.0, "peers": 52,
             "pools": server.pools(POOLS)}
        n.update(node)
        server.status = lambda: {
            "phase": phase, "node": n,
            "walletServer": {"open": phase == "ready", "port": 8137},
            "privacy": {"mode": "private", "inbound": False},
        }

    def test_shielded_counts_only_shielded_pools(self):
        p = server.pools(POOLS)
        # sprout + sapling + orchard + ironwood; not transparent or lockbox.
        self.assertEqual(p["shieldedZat"], 496315464372332)
        self.assertEqual(p["totalZat"], sum(x["chainValueZat"] for x in POOLS))
        self.assertEqual(sorted(p["byPool"]), ["ironwood", "orchard", "sapling", "sprout"])
        self.assertEqual(sum(p["byPool"].values()), p["shieldedZat"])
        self.assertIsNone(server.pools(None))
        self.assertIsNone(server.pools([{"id": "sapling"}]))

    def test_sync_widget_texts(self):
        self.fake("ready")
        w = server.widget()
        self.assertEqual((w["title"], w["text"]), ("Zcash node", "Synced"))
        self.assertEqual(w["progressLabel"], "Block 3,521,037 · checked by you")
        self.fake("syncing", height=1480000, estimatedHeight=3520000, progress=0.42045)
        w = server.widget()
        self.assertEqual(w["text"], "42.0%")
        self.assertEqual(w["progressLabel"], "Syncing · block 1,480,000 of 3,520,000")

    def test_stats_widget(self):
        self.fake("ready")
        w = server.widget_stats()
        self.assertEqual(w["type"], "four-stats")
        tiles = {i["title"]: (i["text"], i["subtext"]) for i in w["items"]}
        self.assertEqual(tiles["Shielded"], ("29%", "of ZEC"))
        self.assertEqual(tiles["Network"], ("52", "peers"))
        self.assertEqual(tiles["Wallets"], ("Ready", ""))
        self.assertEqual(tiles["Mode"], ("Private", "node"))
        self.fake("starting")
        tiles = {i["title"]: i["text"] for i in server.widget_stats()["items"]}
        self.assertEqual((tiles["Shielded"], tiles["Network"], tiles["Wallets"]), ("–", "–", "Not ready"))


class NetworkTest(unittest.TestCase):
    """The page's cards: block counts, peer software and the update date."""

    def setUp(self):
        self.saved = (server.status, server.rpc, server.ZAKURA_STOP_HEIGHT)
        server._blocks.clear()
        server._net_cache.update(at=0.0, value=None)

    def tearDown(self):
        server.status, server.rpc, server.ZAKURA_STOP_HEIGHT = self.saved
        server._blocks.clear()
        server._net_cache.update(at=0.0, value=None)

    def test_what_counts_as_shielded(self):
        kind = server.tx_kind
        t_in = [{"txid": "aa", "vout": 0}]
        t_out = [{"valueZat": 5}]
        orchard = lambda bal: {"actions": [{}], "valueBalanceZat": bal}
        self.assertEqual(kind({"vin": [{"coinbase": "03"}], "vout": t_out}), "coinbase")
        # Fully shielded: nothing transparent in or out.
        self.assertEqual(kind({"vin": [], "vout": [], "orchard": orchard(10000)}), "shielded")
        self.assertEqual(kind({"vShieldedSpend": [{}], "vShieldedOutput": [{}], "valueBalanceZat": 10000}), "shielded")
        self.assertEqual(kind({"ironwood": orchard(10000)}), "shielded")
        # Transparent into a shielded pool (with change) counts.
        self.assertEqual(kind({"vin": t_in, "vout": t_out, "orchard": orchard(-500000)}), "shielded")
        self.assertEqual(kind({"vin": t_in, "vShieldedOutput": [{}], "valueBalanceZat": -500000}), "shielded")
        # Out of a shielded pool to a transparent address does not.
        self.assertEqual(kind({"vin": [], "vout": t_out, "orchard": orchard(500000)}), "transparent")
        # Plain transparent, and transparent with an empty Orchard bundle.
        self.assertEqual(kind({"vin": t_in, "vout": t_out}), "transparent")
        self.assertEqual(kind({"vin": t_in, "vout": t_out, "orchard": {"actions": [], "valueBalanceZat": 0}}), "transparent")
        # Odd values do not break it.
        self.assertEqual(kind({"vin": t_in, "orchard": {"actions": [{}], "valueBalanceZat": "x"}}), "transparent")

    def test_software_names_only(self):
        self.assertEqual(server.software("/Zakura:1.8.9/"), "Zakura 1.8")
        self.assertEqual(server.software("/Zakura:1.10.2/", parts=3), "Zakura 1.10.2")
        self.assertEqual(server.software("/MagicBean:6.2.0/"), "zcashd 6.2")
        self.assertEqual(server.software("/Zebra:2.5.0(rc1)/"), "Zebra 2.5")
        self.assertEqual(server.software(None), "Unknown")
        self.assertEqual(server.software("/<script>:1.0/"), "script 1.0")
        peers = [{"addr": "203.0.113.%d:8233" % i, "subver": s} for i, s in enumerate(
            ["/Zakura:1.8.9/"] * 5 + ["/Zebra:2.5.0/"] * 3 + ["/MagicBean:6.2.0/"] * 2 + ["/A:1/", "/B:1/"])]
        listed = server.peer_software(peers)
        self.assertEqual(listed, [
            {"name": "Zakura 1.8", "count": 5}, {"name": "Zebra 2.5", "count": 3},
            {"name": "zcashd 6.2", "count": 2}, {"name": "Other", "count": 2}])
        self.assertNotIn("203.0.113", json.dumps(listed))

    def test_network_card_data(self):
        calls = []

        def fake_rpc(method, params=None, timeout=4):
            calls.append((method, params))
            if method == "getinfo":
                return {"subversion": "/Zakura:1.8.9/"}
            if method == "getpeerinfo":
                return [{"addr": "198.51.100.7:8233", "subver": "/Zakura:1.8.9/"}]
            if method == "getblock":
                h = int(params[0])
                return {"time": h, "tx": [
                    {"vin": [{"coinbase": "03"}], "vout": [{}]},
                    {"orchard": {"actions": [{}], "valueBalanceZat": 1000}},
                    {"vin": [{"txid": "a"}], "vout": [{}]}]}
            raise AssertionError(method)

        server.rpc = fake_rpc
        server.ZAKURA_STOP_HEIGHT = 3_643_309
        server.status = lambda: {"phase": "ready", "node": {"reachable": True, "height": 3_584_029}}
        v = server.network()
        self.assertEqual(v["node"], "Zakura 1.8.9")
        self.assertEqual(v["peers"], [{"name": "Zakura 1.8", "count": 1}])
        self.assertNotIn("198.51.100", json.dumps(v))
        self.assertEqual([b["height"] for b in v["blocks"]], list(range(3_584_014, 3_584_030)))
        self.assertEqual((v["blocks"][-1]["tx"], v["blocks"][-1]["shielded"]), (2, 1))
        self.assertEqual(v["update"]["blocksLeft"], 3_643_309 - 3_584_029)
        # A new block: only that one is fetched; the oldest is dropped.
        server._net_cache.update(at=0.0, value=None)
        calls.clear()
        server.status = lambda: {"phase": "ready", "node": {"reachable": True, "height": 3_584_030}}
        v = server.network()
        self.assertEqual([c for c in calls if c[0] == "getblock"], [("getblock", ["3584030", 2])])
        self.assertEqual(v["blocks"][0]["height"], 3_584_015)
        self.assertEqual(len(server._blocks), server.BLOCKS_SHOWN)

    def test_no_blocks_while_syncing_and_nothing_when_down(self):
        server.rpc = lambda method, params=None, timeout=4: [] if method == "getpeerinfo" else {}
        server.status = lambda: {"phase": "syncing", "node": {"reachable": True, "height": 1_000}}
        self.assertEqual(server.network()["blocks"], [])
        server._net_cache.update(at=0.0, value=None)
        server.status = lambda: {"phase": "starting", "node": {"reachable": False}}
        v = server.network()
        self.assertEqual((v["node"], v["peers"], v["blocks"], v["update"]), (None, [], [], None))


class NodeStateTest(unittest.TestCase):
    """Stop height, 'Node update needed' and 'Wallets paused'."""

    def setUp(self):
        self.saved = (server.rpc, server.node, server.port_open, server.wallet_server,
                      server.ZAKURA_STOP_HEIGHT, server.last_seen, server.status)
        server.status = REAL_STATUS
        self.dir = tempfile.mkdtemp()
        server.last_seen = server.LastSeen(self.dir)
        server._stop.update(at=0.0, value=None)
        server._cache.update(at=0.0, value=None)
        server._paused["since"] = None
        server.port_open = lambda addr, timeout=2: True
        server.wallet_server = lambda: None

    def tearDown(self):
        (server.rpc, server.node, server.port_open, server.wallet_server,
         server.ZAKURA_STOP_HEIGHT, server.last_seen, server.status) = self.saved
        server._stop.update(at=0.0, value=None)
        server._cache.update(at=0.0, value=None)
        server._paused["since"] = None
        server._down["since"] = None

    def fresh(self):
        server._cache.update(at=0.0, value=None)
        return server.status()

    def synced(self, height):
        server.node = lambda: {"reachable": True, "height": height, "estimatedHeight": height,
                               "progress": 1.0, "peers": 20, "pools": None}

    def test_latest_upgrade_is_only_what_the_node_reports_as_active(self):
        ups = {
            "77190ad9": {"name": "NU7", "activationheight": 3_543_405, "status": "active"},
            "42e13092": {"name": "NU8", "activationheight": 3_685_000, "status": "pending"},
        }
        self.assertEqual(server.latest_upgrade(ups, 3_684_999), {"name": "NU7", "height": 3_543_405})
        ups["42e13092"]["status"] = "active"
        self.assertEqual(server.latest_upgrade(ups, 3_685_010), {"name": "NU8", "height": 3_685_000})
        self.assertIsNone(server.latest_upgrade(None, 3_685_010))
        self.assertIsNone(server.latest_upgrade({"x": {"name": "NU8"}}, 3_685_010))

    def nu8_node(self, height):
        server.node = lambda: {"reachable": True, "height": height, "estimatedHeight": height,
                               "progress": 1.0, "peers": 20, "pools": None,
                               "upgrade": {"name": "NU8", "height": 3_685_000}}
        server.rpc = lambda m, p=None, timeout=4: {"end_of_service": {"block_height": 3_728_739, "estimated_time": 0}}

    def test_wallet_server_stuck_after_nu8_names_the_upgrade(self):
        self.nu8_node(3_685_100)
        server.port_open = lambda addr, timeout=2: True
        server.wallet_server = lambda: {"height": 3_685_000, "state": "serving"}
        server._paused["since"] = time.time() - server.PAUSED_AFTER - 1
        s = self.fresh()
        self.assertEqual((s["phase"], s["walletServer"]["pausedFor"]), ("paused", "NU8"))
        self.assertEqual(server.widget()["progressLabel"], "The wallet server is waiting for its NU8 update")

    def test_wallet_server_down_after_nu8_waits_then_names_the_upgrade(self):
        self.nu8_node(3_685_100)
        server.port_open = lambda addr, timeout=2: False
        self.assertEqual(self.fresh()["phase"], "opening")
        server._down["since"] = time.time() - server.UPGRADE_DOWN_AFTER - 1
        s = self.fresh()
        self.assertEqual((s["phase"], s["walletServer"]["pausedFor"]), ("paused", "NU8"))

    def test_an_old_upgrade_keeps_the_usual_texts(self):
        server.node = lambda: {"reachable": True, "height": 3_685_100, "estimatedHeight": 3_685_100,
                               "progress": 1.0, "peers": 20, "pools": None,
                               "upgrade": {"name": "NU7", "height": 3_543_405}}
        server.rpc = lambda m, p=None, timeout=4: {"end_of_service": {"block_height": 3_728_739, "estimated_time": 0}}
        server.port_open = lambda addr, timeout=2: False
        server._down["since"] = time.time() - 10_000
        self.assertEqual(self.fresh()["phase"], "opening")
        server.port_open = lambda addr, timeout=2: True
        server.wallet_server = lambda: {"height": 3_685_000, "state": "serving"}
        server._paused["since"] = time.time() - server.PAUSED_AFTER - 1
        s = self.fresh()
        self.assertEqual((s["phase"], s["walletServer"]["pausedFor"]), ("paused", None))

    def test_zingod_catching_up_shows_how_far_at_once(self):
        self.nu8_node(3_685_100)
        server.wallet_server = lambda: {"height": 1_842_550, "state": "syncing"}
        s = self.fresh()
        self.assertEqual(s["phase"], "paused")
        self.assertIsNone(s["walletServer"]["pausedFor"])
        self.assertEqual(s["walletServer"]["catchingUp"],
                         {"height": 1_842_550, "target": 3_685_100, "progress": 0.5})
        w = server.widget()
        self.assertEqual((w["text"], w["progressLabel"]),
                         ("50.0%", "Wallet server catching up · block 1,842,550 of 3,685,100"))
        self.assertEqual(server.widget_stats()["items"][2]["text"], "Catching up")

    def test_zingod_starting_counts_as_catching_up_from_zero(self):
        self.synced(3_685_100)
        server.rpc = lambda m, p=None, timeout=4: {}
        server.wallet_server = lambda: {"height": None, "state": "provisioning"}
        s = self.fresh()
        self.assertEqual((s["phase"], s["walletServer"]["catchingUp"]["progress"]), ("paused", 0.0))

    def test_zingod_a_block_or_two_behind_is_ready(self):
        self.synced(3_685_100)
        server.rpc = lambda m, p=None, timeout=4: {}
        server.wallet_server = lambda: {"height": 3_685_099, "state": "syncing"}
        s = self.fresh()
        self.assertEqual((s["phase"], s["walletServer"]["catchingUp"]), ("ready", None))

    def test_wallet_server_reads_zingods_status(self):
        body = json.dumps({"state": "syncing", "detail": {"height": 10, "target": 20, "blocks_per_sec": 5},
                           "chain": {"network": "mainnet", "tip": {"height": 20, "hash": "00"}, "served": 10,
                                     "validators": {"trusted": 1, "answering": 1}, "alarms": []},
                           "build": {"version": "1.3.0"}}).encode()

        class H(server.BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):
                pass

        httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        saved = server.WALLET_STATUS
        try:
            server.WALLET_STATUS = f"http://127.0.0.1:{httpd.server_address[1]}/status"
            self.assertEqual(REAL_WALLET_SERVER(), {"height": 10, "state": "syncing"})
            server.WALLET_STATUS = ""
            self.assertIsNone(REAL_WALLET_SERVER())
            server.WALLET_STATUS = "http://127.0.0.1:1/status"
            self.assertIsNone(REAL_WALLET_SERVER())
        finally:
            server.WALLET_STATUS = saved
            httpd.shutdown()
            httpd.server_close()

    def test_wallet_server_falls_back_to_zainos_block_count(self):
        saved = (server.WALLET_STATUS, server.zaino_height)
        try:
            server.WALLET_STATUS = ""
            server.zaino_height = lambda: 3_687_252
            self.assertEqual(REAL_WALLET_SERVER(), {"height": 3_687_252, "state": "serving"})
            server.zaino_height = lambda: None
            self.assertIsNone(REAL_WALLET_SERVER())
        finally:
            server.WALLET_STATUS, server.zaino_height = saved

    def test_zaino_behind_the_node_pauses_without_catching_up(self):
        self.nu8_node(3_685_100)
        server.wallet_server = lambda: {"height": 3_685_000, "state": "serving"}
        server._paused["since"] = time.time() - server.PAUSED_AFTER - 1
        s = self.fresh()
        self.assertEqual((s["phase"], s["walletServer"]["catchingUp"]), ("paused", None))
        self.assertEqual(s["walletServer"]["pausedFor"], "NU8")

    def test_status_names_the_wallet_server(self):
        self.synced(3_687_000)
        server.rpc = lambda m, p=None, timeout=4: {}
        saved = server.WALLET_SERVER_NAME
        try:
            server.WALLET_SERVER_NAME = "Zaino 0.12.0"
            self.assertEqual(self.fresh()["walletServer"]["software"], "Zaino 0.12.0")
            server.WALLET_SERVER_NAME = ""
            self.assertIsNone(self.fresh()["walletServer"]["software"])
        finally:
            server.WALLET_SERVER_NAME = saved

    def test_stop_height_comes_from_the_node(self):
        server.rpc = lambda m, p=None, timeout=4: {"end_of_service": {"block_height": 3_700_000, "estimated_time": 1_800_000_000}}
        server.ZAKURA_STOP_HEIGHT = 3_643_309
        self.assertEqual(server.stop_height(), {"height": 3_700_000, "time": 1_800_000_000, "source": "node"})

    def test_stop_height_falls_back_to_the_setting(self):
        def fail(m, p=None, timeout=4):
            raise RuntimeError("Method not found")
        server.rpc = fail
        server.ZAKURA_STOP_HEIGHT = 3_643_309
        self.assertEqual(server.stop_height()["source"], "setting")

    def test_warning_two_weeks_before_the_stop(self):
        stop = {"height": 1_000_000, "time": 0}
        now = 1_000
        far = server.node_update(1_000_000 - 20 * 3456, stop, now)
        near = server.node_update(1_000_000 - 10 * 3456, stop, now)
        self.assertFalse(far["warn"])
        self.assertTrue(near["warn"])

    def test_short_break_notice_48_hours_before_the_stop(self):
        stop = {"height": 3_660_343, "time": 0}
        now = 1_000
        self.assertEqual(server.STOP_NOTICE_BLOCKS, 6_912)
        before = server.node_update(3_653_430, stop, now)
        at = server.node_update(3_653_431, stop, now)
        self.assertFalse(before["soon"])
        self.assertTrue(at["soon"])
        self.assertTrue(before["warn"])
        # Already past the notice block when the page starts: shown at once.
        self.assertTrue(server.node_update(3_659_000, stop, now)["soon"])

    def test_around_is_the_stop_block_not_the_nodes_safe_date(self):
        now = 1_000
        stop = {"height": 1_000_000, "time": now + 3_600}
        u = server.node_update(1_000_000 - 4 * 3456, stop, now)
        self.assertEqual(u["by"], now + 3_600)
        self.assertEqual(u["around"], now + 4 * 3456 * server.BLOCK_SECONDS)

    def test_test_stop_height_wins_over_the_node(self):
        server.rpc = lambda m, p=None, timeout=4: {"end_of_service": {"block_height": 3_660_343, "estimated_time": 0}}
        server.TEST_STOP_HEIGHT = 990
        try:
            self.assertEqual(server.stop_height(), {"height": 990, "time": 0, "source": "test"})
            self.synced(1_000)
            self.assertEqual(self.fresh()["phase"], "update")
        finally:
            server.TEST_STOP_HEIGHT = 0
            server._stop.update(at=0.0, value=None)
        self.assertEqual(server.stop_height()["height"], 3_660_343)

    def test_update_needed_at_the_stop_and_after_the_node_stops(self):
        server.rpc = lambda m, p=None, timeout=4: {"end_of_service": {"block_height": 1_000, "estimated_time": 0}}
        self.synced(990)
        self.assertEqual(self.fresh()["phase"], "ready")
        self.synced(1_000)
        s = self.fresh()
        self.assertEqual(s["phase"], "update")
        # Zakura stops itself: the node no longer answers.
        server.node = lambda: {"reachable": False}
        self.assertEqual(self.fresh()["phase"], "update")
        # Also after the status page restarts.
        server.last_seen = server.LastSeen(self.dir)
        s = self.fresh()
        self.assertEqual((s["phase"], s["update"]["stopHeight"]), ("update", 1_000))
        w = server.widget()
        self.assertEqual((w["text"], w["progressLabel"]), ("Paused", "Waiting for the Zakura update"))

    def test_a_node_that_is_just_starting_is_not_an_update(self):
        server.node = lambda: {"reachable": False}
        self.assertEqual(self.fresh()["phase"], "starting")

    def test_wallets_paused_only_after_a_while(self):
        server.rpc = lambda m, p=None, timeout=4: {}
        self.synced(2_000)
        server.wallet_server = lambda: {"height": 2_000, "state": "serving"}
        self.assertEqual(self.fresh()["phase"], "ready")
        server.wallet_server = lambda: {"height": 1_990, "state": "serving"}
        self.assertFalse(server.wallets_paused(2_000, 1_990, 100.0))
        self.assertFalse(server.wallets_paused(2_000, 1_990, 150.0))
        self.assertTrue(server.wallets_paused(2_000, 1_990, 100.0 + server.PAUSED_AFTER))
        # Caught up again.
        self.assertFalse(server.wallets_paused(2_001, 2_000, 400.0))
        # Not answering is unknown, not paused.
        self.assertFalse(server.wallets_paused(2_000, None, 500.0))


class LimitTest(unittest.TestCase):
    def test_per_address_and_total(self):
        httpd = server.LimitedServer(("127.0.0.1", 0), server.Handler, total=3, per_address=2)
        try:
            self.assertTrue(httpd.admit("192.168.1.20"))
            self.assertTrue(httpd.admit("192.168.1.20"))
            # A third from the same address is refused; another address gets in.
            self.assertFalse(httpd.admit("192.168.1.20"))
            self.assertTrue(httpd.admit("192.168.1.21"))
            # Now the total is full for everyone.
            self.assertFalse(httpd.admit("192.168.1.22"))
            httpd.release("192.168.1.20")
            self.assertTrue(httpd.admit("192.168.1.22"))
            self.assertEqual(httpd.by_address, {"192.168.1.20": 1, "192.168.1.21": 1, "192.168.1.22": 1})
        finally:
            httpd.server_close()

    def test_deadline_cuts_a_slow_client(self):
        httpd = server.LimitedServer(("127.0.0.1", 0), server.Handler, deadline=0.5)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        try:
            s = socket.create_connection(httpd.server_address)
            s.sendall(b"GET /api/status HTTP/1.1\r\nHost: x\r\n")  # never finishes
            s.settimeout(5)
            start = time.time()
            self.assertEqual(s.recv(100), b"")
            self.assertLess(time.time() - start, 3)
            for _ in range(50):
                if httpd.active == 0:
                    break
                time.sleep(0.05)
            self.assertEqual(httpd.active, 0)
        finally:
            httpd.shutdown()
            httpd.server_close()

    def test_full_server_closes_new_connections_and_recovers(self):
        saved = server.status
        self.addCleanup(setattr, server, "status", saved)
        server.status = lambda: {"phase": "starting", "node": {"reachable": False}}
        httpd = server.LimitedServer(("127.0.0.1", 0), server.Handler, total=3)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        port = httpd.server_address[1]
        try:
            # Three idle connections fill the server.
            idle = [socket.create_connection(("127.0.0.1", port)) for _ in range(3)]
            for _ in range(50):
                if httpd.active == 3:
                    break
                time.sleep(0.02)
            self.assertEqual(httpd.active, 3)
            # The next one is closed straight away.
            extra = socket.create_connection(("127.0.0.1", port))
            extra.settimeout(2)
            self.assertEqual(extra.recv(1), b"")
            extra.close()
            # Once they go, the server answers again.
            for s in idle:
                s.close()
            for _ in range(100):
                if httpd.active == 0:
                    break
                time.sleep(0.02)
            url = f"http://127.0.0.1:{port}/api/widget"
            with urllib.request.urlopen(url, timeout=2) as r:
                self.assertEqual(r.status, 200)
        finally:
            httpd.shutdown()
            httpd.server_close()

    def test_real_servers_are_limited(self):
        self.assertEqual(server.MAX_CONNECTIONS, 32)
        self.assertEqual(server.MAX_PHONE_PER_ADDRESS, 8)
        folder = tempfile.mkdtemp()
        tls = server.ensure_cert(folder)
        phone = server.tls_server(tls[0], tls[1], 0)
        try:
            self.assertIsInstance(phone, server.LimitedServer)
            self.assertEqual((phone.total, phone.per_address), (32, 8))
        finally:
            phone.server_close()


class FakeTailscale:
    """A stand-in for tailscaled's local API on a Unix socket."""

    def __init__(self):
        import socketserver
        from http.server import BaseHTTPRequestHandler

        self.backend = "NeedsLogin"
        self.auth_url = ""
        self.name = "rockit.tail1234.ts.net."
        self.certs = ["rockit.tail1234.ts.net"]
        self.serve = {}
        self.prefs = {}
        self.calls = []
        fake = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def reply(self, code, value=None):
                body = b"" if value is None else json.dumps(value).encode()
                self.send_response(code)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def body(self):
                n = int(self.headers.get("Content-Length") or 0)
                return json.loads(self.rfile.read(n)) if n else None

            def handle_one(self):
                path = self.path.split("?")[0]
                fake.calls.append((self.command, path))
                if self.headers.get("Sec-Tailscale") != "localapi":
                    return self.reply(403)
                if (self.command, path) == ("GET", "/localapi/v0/status"):
                    return self.reply(200, {
                        "BackendState": fake.backend, "AuthURL": fake.auth_url,
                        "Self": {"DNSName": fake.name}, "CertDomains": fake.certs})
                if (self.command, path) == ("GET", "/localapi/v0/serve-config"):
                    return self.reply(200, fake.serve)
                if (self.command, path) == ("POST", "/localapi/v0/serve-config"):
                    fake.serve = self.body() or {}
                    return self.reply(200)
                if (self.command, path) == ("PATCH", "/localapi/v0/prefs"):
                    fake.prefs.update(self.body() or {})
                    return self.reply(200, fake.prefs)
                if (self.command, path) == ("POST", "/localapi/v0/login-interactive"):
                    fake.auth_url = "https://login.tailscale.com/a/abc123"
                    return self.reply(204)
                if (self.command, path) == ("POST", "/localapi/v0/logout"):
                    fake.backend, fake.auth_url = "NeedsLogin", ""
                    return self.reply(204)
                return self.reply(404)

            do_GET = do_POST = do_PATCH = handle_one

            def address_string(self):
                return "local"

        self.path = os.path.join(tempfile.mkdtemp(), "tailscaled.sock")
        self.server = socketserver.ThreadingUnixStreamServer(self.path, H)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


class OtherWalletsTest(unittest.TestCase):
    def setUp(self):
        self.ts = FakeTailscale()
        self.addCleanup(self.ts.close)
        saved = (server.TS_SOCKET, server.WALLET_ADDR, server.PHONE_FORWARD, server.TLS_PORT)
        self.addCleanup(lambda: setattr(server, "TS_SOCKET", saved[0]))
        self.addCleanup(lambda: setattr(server, "WALLET_ADDR", saved[1]))
        self.addCleanup(lambda: setattr(server, "PHONE_FORWARD", saved[2]))
        self.addCleanup(lambda: setattr(server, "TLS_PORT", saved[3]))
        server.TS_SOCKET = self.ts.path
        server.WALLET_ADDR = "10.137.42.11:8137"
        server.PHONE_FORWARD = "10.137.42.5:8139"
        server.TLS_PORT = 8139

    def test_unavailable_without_tailscale(self):
        server.TS_SOCKET = ""
        self.assertEqual(server.other_wallets(), {"state": "unavailable"})
        server.TS_SOCKET = "/nonexistent/tailscaled.sock"
        self.assertEqual(server.other_wallets(), {"state": "unavailable"})
        self.assertEqual(server.other_wallets_on(), {"state": "unavailable"})

    def test_off_by_default(self):
        self.assertEqual(server.other_wallets(), {"state": "off"})
        self.assertEqual(self.ts.serve, {})

    def test_turn_on_names_the_node_and_shows_the_login(self):
        state = server.other_wallets_on()
        self.assertEqual(state, {"state": "login", "link": "https://login.tailscale.com/a/abc123"})
        self.assertEqual(self.ts.prefs["Hostname"], "rockit")
        self.assertTrue(self.ts.prefs["WantRunning"])
        self.assertIn(("POST", "/localapi/v0/login-interactive"), self.ts.calls)

    def test_only_https_login_links(self):
        self.ts.auth_url = "javascript:alert(1)"
        self.assertEqual(server.other_wallets(), {"state": "off"})

    def test_on_serves_only_the_wallet_port_and_the_phone_port(self):
        self.ts.backend = "Running"
        state = server.other_wallets()
        self.assertEqual(state["state"], "on")
        self.assertEqual(state["address"], "https://rockit.tail1234.ts.net:9067")
        self.assertEqual(self.ts.serve, {
            "TCP": {"9067": {"HTTPS": True},
                    "8139": {"TCPForward": "10.137.42.5:8139"}},
            "Web": {"rockit.tail1234.ts.net:9067": {
                "Handlers": {"/": {"Proxy": "http://10.137.42.11:8137"}}}},
        })
        # Already right: not written again.
        posts = self.ts.calls.count(("POST", "/localapi/v0/serve-config"))
        server.other_wallets()
        self.assertEqual(self.ts.calls.count(("POST", "/localapi/v0/serve-config")), posts)

    def test_rocks_already_on_get_the_phone_port(self):
        # Turned on with 0.3.8: only the wallet port was served.
        self.ts.backend = "Running"
        self.ts.serve = {
            "TCP": {"9067": {"HTTPS": True}},
            "Web": {"rockit.tail1234.ts.net:9067": {
                "Handlers": {"/": {"Proxy": "http://10.137.42.11:8137"}}}},
        }
        server.other_wallets()
        self.assertEqual(self.ts.serve["TCP"]["8139"], {"TCPForward": "10.137.42.5:8139"})

    def test_phone_port_forward_defaults_to_this_container(self):
        server.PHONE_FORWARD = ""
        host, port = server.phone_forward().rsplit(":", 1)
        self.assertEqual(port, "8139")
        self.assertTrue(host)

    def test_phone_status_has_the_address_only_when_on(self):
        saved = server.status
        self.addCleanup(setattr, server, "status", saved)
        server.status = lambda: {"phase": "ready", "node": {"reachable": True}}
        self.assertNotIn("otherWallets", server.phone_status())
        self.ts.backend = "Running"
        self.assertEqual(server.phone_status()["otherWallets"], {
            "name": "rockit.tail1234.ts.net",
            "address": "https://rockit.tail1234.ts.net:9067",
        })
        self.assertEqual(server.phone_status()["phase"], "ready")
        server.TS_SOCKET = ""
        self.assertNotIn("otherWallets", server.phone_status())

    def test_on_without_https_certificates(self):
        self.ts.backend, self.ts.certs = "Running", None
        self.assertEqual(server.other_wallets()["state"], "nohttps")
        self.assertEqual(self.ts.serve, {})

    def test_waiting_for_approval(self):
        self.ts.backend = "NeedsMachineAuth"
        self.assertEqual(server.other_wallets(), {"state": "approve"})

    def test_turn_off_stops_serving_and_logs_out(self):
        self.ts.backend = "Running"
        server.other_wallets()
        self.assertEqual(server.other_wallets_off(), {"state": "off"})
        self.assertEqual(self.ts.serve, {})
        self.assertIn(("POST", "/localapi/v0/logout"), self.ts.calls)

    def test_page_routes(self):
        httpd = server.LimitedServer(("127.0.0.1", 0), server.Handler)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        url = f"http://127.0.0.1:{httpd.server_address[1]}"

        def call(path, body=None, headers=None):
            data = None if body is None else json.dumps(body).encode()
            req = urllib.request.Request(url + path, data=data, headers=headers or {})
            if data is not None:
                req.add_header("Content-Type", "application/json")
            try:
                with urllib.request.urlopen(req, timeout=5) as r:
                    return r.status, json.load(r)
            except urllib.error.HTTPError as e:
                return e.code, json.load(e)

        self.assertEqual(call("/api/wallets"), (200, {"state": "off"}))
        # Turning on needs the page's own header.
        self.assertEqual(call("/api/wallets/on", {})[0], 403)
        self.assertEqual(self.ts.prefs, {})
        status, state = call("/api/wallets/on", {}, {"X-Rock-It": "1"})
        self.assertEqual((status, state["state"]), (200, "login"))
        # Other apps (not PAGE_CLIENTS) get nothing.
        saved = server.PAGE_CLIENTS
        server.PAGE_CLIENTS = frozenset({"10.137.42.1"})
        try:
            self.assertEqual(call("/api/wallets")[0], 403)
            self.assertEqual(call("/api/wallets/off", {}, {"X-Rock-It": "1"})[0], 403)
        finally:
            server.PAGE_CLIENTS = saved
        self.assertEqual(call("/api/wallets/off", {}, {"X-Rock-It": "1"}), (200, {"state": "off"}))


class HttpTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = tempfile.mkdtemp()
        server.pairing = server.Pairing(folder)
        server.TLS = server.ensure_cert(folder)
        assert server.TLS, "openssl could not make the certificate"
        server.status = lambda: {"phase": "starting", "node": {"reachable": False}}
        cls.page = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        cls.phone = server.tls_server(server.TLS[0], server.TLS[1], 0)
        cls.page_url = f"http://127.0.0.1:{cls.page.server_address[1]}"
        cls.phone_url = f"https://127.0.0.1:{cls.phone.server_address[1]}"
        for httpd in (cls.page, cls.phone):
            threading.Thread(target=httpd.serve_forever, daemon=True).start()
        # Like the iPhone app: trust this one certificate, by its fingerprint.
        cls.ctx = ssl.create_default_context()
        cls.ctx.check_hostname = False
        cls.ctx.verify_mode = ssl.CERT_NONE

    @classmethod
    def tearDownClass(cls):
        cls.page.shutdown()
        cls.phone.shutdown()

    def call(self, url, body=None, headers=None):
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(url, data=data, headers=headers or {})
        if data is not None:
            req.add_header("Content-Type", "application/json")
        ctx = self.ctx if url.startswith("https") else None
        try:
            with urllib.request.urlopen(req, context=ctx) as r:
                return r.status, json.load(r)
        except urllib.error.HTTPError as e:
            return e.code, json.load(e)

    def test_fingerprint_matches_what_is_served(self):
        host, port = self.phone.server_address[:2]
        pem = ssl.get_server_certificate((host, port))
        der = ssl.PEM_cert_to_DER_cert(pem)
        pin = base64.urlsafe_b64encode(hashlib.sha256(der).digest()).rstrip(b"=")
        self.assertEqual(pin.decode(), server.TLS[2])
        info = self.call(self.page_url + "/api/pairing")[1]["tls"]
        self.assertEqual(info["pin"], server.TLS[2])

    def test_phone_only_over_https(self):
        status, body = self.call(self.page_url + "/phone/pair", {"code": "x"})
        self.assertEqual(status, 426)
        self.assertEqual(body["tls"]["pin"], server.TLS[2])
        self.assertEqual(self.call(self.page_url + "/phone/status")[0], 426)
        # And the HTTPS port serves nothing but /phone/*.
        req = urllib.request.Request(self.phone_url + "/api/pairing")
        with self.assertRaises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(req, context=self.ctx)
        self.assertEqual(e.exception.code, 404)

    def test_phone_flow(self):
        self.assertEqual(self.call(self.phone_url + "/phone/hello")[1]["rockit"], True)
        self.assertEqual(self.call(self.phone_url + "/phone/status")[0], 401)
        code = self.call(self.page_url + "/api/pairing")[1]["code"]
        status, body = self.call(
            self.phone_url + "/phone/pair", {"code": code, "name": "Test"}
        )
        self.assertEqual(status, 200)
        auth = {"Authorization": "Bearer " + body["key"]}
        self.assertEqual(self.call(self.phone_url + "/phone/status", headers=auth)[0], 200)
        # The page action needs its header.
        self.assertEqual(
            self.call(self.page_url + "/api/devices/remove", {"id": body["id"]})[0], 403
        )
        status, res = self.call(
            self.page_url + "/api/devices/remove", {"id": body["id"]}, {"X-Rock-It": "1"}
        )
        self.assertTrue(res["removed"])
        self.assertEqual(self.call(self.phone_url + "/phone/status", headers=auth)[0], 401)

    def test_other_apps_get_nothing_from_the_page(self):
        # As on the Umbrel: only the host may use the page, and this test
        # client (127.0.0.1) plays another app.
        saved = server.PAGE_CLIENTS
        server.PAGE_CLIENTS = frozenset({"10.21.0.1"})
        try:
            for path in ("/", "/api/status", "/api/network", "/api/widget", "/api/pairing"):
                self.assertEqual(self.call(self.page_url + path)[0], 403, path)
            rock = {"X-Rock-It": "1"}
            for path in ("/api/pairing/new", "/api/devices/remove"):
                self.assertEqual(
                    self.call(self.page_url + path, {"id": "x"}, rock)[0], 403, path
                )
        finally:
            server.PAGE_CLIENTS = saved

    def test_static_files(self):
        for path, ctype in (("/planet.js", "text/javascript"), ("/fonts/inter-400.woff2", "font/woff2")):
            with urllib.request.urlopen(self.page_url + path) as r:
                self.assertEqual(r.status, 200)
                self.assertTrue(r.headers["Content-Type"].startswith(ctype))
        for path in ("/fonts/../server.py", "/fonts/OFL-Inter.txt", "/server.py"):
            with self.assertRaises(urllib.error.HTTPError) as e:
                urllib.request.urlopen(self.page_url + path)
            self.assertEqual(e.exception.code, 404, path)

    def test_network_route_and_not_over_https(self):
        status, body = self.call(self.page_url + "/api/network")
        self.assertEqual((status, body["blocks"], body["peers"]), (200, [], []))
        with self.assertRaises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(self.phone_url + "/api/network", context=self.ctx)
        self.assertEqual(e.exception.code, 404)

    def test_phone_port_is_not_limited_to_the_host(self):
        saved = server.PAGE_CLIENTS
        server.PAGE_CLIENTS = frozenset({"10.21.0.1"})
        try:
            self.assertEqual(self.call(self.phone_url + "/phone/hello")[0], 200)
        finally:
            server.PAGE_CLIENTS = saved

    def test_certificate_is_kept(self):
        folder = tempfile.mkdtemp()
        first = server.ensure_cert(folder)
        self.assertEqual(server.ensure_cert(folder)[2], first[2])
        mode = os.stat(first[1]).st_mode & 0o777
        self.assertEqual(mode & 0o077, 0)


if __name__ == "__main__":
    unittest.main()


class PageSecurityTest(unittest.TestCase):
    def test_page_csp_allows_exactly_the_inline_script(self):
        import base64, hashlib, re
        with open(os.path.join(server.HERE, "index.html"), encoding="utf-8") as f:
            html = f.read()
        scripts = re.findall(r"<script>(.*?)</script>", html, re.S)
        self.assertEqual(len(scripts), 1)
        want = "'sha256-" + base64.b64encode(hashlib.sha256(scripts[0].encode()).digest()).decode() + "'"
        self.assertIn(want, server.PAGE_CSP)
        self.assertIn("default-src 'none'", server.PAGE_CSP)
        self.assertIn("frame-ancestors 'none'", server.PAGE_CSP)
        self.assertNotIn("unsafe-eval", server.PAGE_CSP)

