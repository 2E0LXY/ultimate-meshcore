"""Tests for the glue between the dashboard and the 2.44 modules, over the real HTTP handler. Run: python3 -m unittest -v test_ext"""
import http.client, importlib.util, io, json, os, sqlite3, struct, tempfile, threading, time, unittest, zipfile, zlib
from http.server import ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
os.environ["DASH_DATA"] = tempfile.mkdtemp()
_spec = importlib.util.spec_from_file_location("umcnet_dash_ext", os.path.join(HERE, "umcnet_dash.py")); dash = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(dash)
EXT = dash.EXT
A, B, C = "A1" * 32, "B2" * 32, "C3" * 32

def flat_tile(url, metres=100):
    v = metres + 32768; row = b"\0" + bytes([v >> 8, v & 255, 0]) * 256
    ch = lambda t, d: struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d))
    return b"\x89PNG\r\n\x1a\n" + ch(b"IHDR", struct.pack(">IIBBBBB", 256, 256, 8, 2, 0, 0, 0)) + ch(b"IDAT", zlib.compress(row * 256)) + ch(b"IEND", b"")

class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        EXT.attach(vars(dash)); dash.CFG["data"] = tempfile.mkdtemp(); dash.db_init(); dash.conf_load(); EXT.init(); EXT.S["terrain"].fetch = flat_tile
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), dash.H); cls.srv.daemon_threads = True; threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
    @classmethod
    def tearDownClass(cls): cls.srv.shutdown(); cls.srv.server_close()
    def setUp(self):
        now = time.time(); dash.CONF["web_users"] = {"olly": {"role": "owner", "devices": [A]}, "vera": {"role": "viewer"}}
        dash.NODES.clear(); dash.DEV.clear(); dash.LINKS.clear(); EXT.ONCE.clear(); dash.VIEW_CACHE.clear()
        for k, n in ((A, "Alpha"), (B, "Bravo"), (C, "=Charlie")): dash.NODES[k] = {"key": k, "name": n, "type": 2, "lat": 53.7, "lon": -1.5, "last": now, "first": now - 90, "adverts": 3}
        dash.device(A, "LBA").update(name="Alpha", last=now, status="online", stats={"battery_mv": 3300, "noise_floor": -115})
        with dash.LOCK:
            for t in ("links", "node_prefs", "alertstate", "auto_rules", "auto_log"): dash.DB.execute("DELETE FROM %s" % t)
            for a, b in ((A, B[:8]), (B, C)): dash.DB.execute("INSERT INTO links VALUES(?,?,?,?,?,NULL)", (a, b, now, now, 5.0))
    def call(self, method, path, body=None, who="admin", header=True):
        c = http.client.HTTPConnection("127.0.0.1", self.srv.server_address[1], timeout=60); h = {"X-UMC-User": who}
        if header: h["X-UMC-Dash"] = "1"
        c.request(method, path, json.dumps(body) if body is not None else None, h); r = c.getresponse(); data = r.read(); c.close()
        return r.status, (json.loads(data) if r.getheader("Content-Type", "").startswith("application/json") else data)

class Access(Base):
    def test_only_the_administrator_reaches_settings_rules_and_exports(self):
        for p in ("config", "rules", "diagnostics.zip", "backup", "nodes.csv", "messages.csv", "traffic.csv", "packets.csv"):
            for who in ("olly", "vera", "stranger"): self.assertEqual(403, self.call("GET", "/api/ext/" + p, who=who)[0], (p, who))
        for p in ("/api/ext/config", "/api/ext/node", "/api/ext/rule/save", "/api/ext/rule/remove", "/api/ext/rule/preview", "/api/ext/notify/test"):
            for who in ("olly", "vera"): self.assertEqual(403, self.call("POST", p, {}, who=who)[0], (p, who))
    def test_every_login_may_calculate_but_not_without_the_page_header(self):
        body = {"a": {"lat": 53.7, "lon": -1.5, "h": 20}, "b": {"lat": 53.7, "lon": -1.45, "h": 20}}
        s, r = self.call("POST", "/api/rf/link", body, who="vera"); self.assertEqual(200, s); self.assertTrue(r["ok"], r); self.assertEqual("good", r["verdict"])
        self.assertEqual(403, self.call("POST", "/api/rf/link", body, header=False)[0])
    def test_public_side_has_none_of_it(self):
        self.assertNotIn("ext", dash.public_overview()); self.assertEqual(404, self.call("GET", "/public/api/ext/config")[0])

class Settings(Base):
    def test_secrets_are_kept_but_never_sent_back(self):
        tok = "123456789:" + "x" * 35
        s, r = self.call("POST", "/api/ext/config", {"config": {"notify": {"telegram": {"enabled": True, "token": tok, "chat_id": "42"}}}}); self.assertTrue(r["ok"], r)
        for p in ("/api/ext/config", "/api/overview", "/api/export/config.json", "/api/ext/diagnostics.zip"):
            raw = self.call("GET", p)[1]; raw = raw if isinstance(raw, bytes) else json.dumps(raw).encode(); self.assertNotIn(tok.encode(), raw)
        self.assertIn(tok, open(EXT.path()).read()); self.assertEqual(0o600, os.stat(EXT.path()).st_mode & 0o777)
        EXT.load(); self.assertEqual(tok, EXT.CONF["notify"]["telegram"]["token"])
        self.call("POST", "/api/ext/config", {"config": {"notify": {}}})
    def test_a_bad_part_changes_nothing(self):
        before = json.dumps(EXT.CONF, sort_keys=True)
        for bad in ({"watch": {"congestion_pct": True}}, {"watch": {"mentions": "x"}}, {"automations": {"enabled": "yes"}}, {"automations": {"enabled": True}, "watch": []}, {"meshtastic": {"enabled": True, "host": "a b"}}, "x"):
            self.assertFalse(self.call("POST", "/api/ext/config", {"config": bad})[1]["ok"], bad)
        self.assertEqual(before, json.dumps(EXT.CONF, sort_keys=True))
    def test_a_damaged_file_falls_back_to_everything_off(self):
        open(EXT.path(), "w").write('{"automations":{"enabled":"yes"},"notify":{"telegram":7},"watch":[1],"meshtastic":{"enabled":1}}'); EXT.load()
        self.assertFalse(EXT.CONF["automations"]["enabled"]); self.assertFalse(EXT.CONF["meshtastic"]["enabled"]); os.remove(EXT.path()); EXT.load()

class Features(Base):
    def test_weak_points_resolve_a_shortened_neighbour_key(self):
        r = self.call("GET", "/api/ext/insight")[1]; self.assertEqual(["Bravo"], [x["name"] for x in r["single_points"]])
        h = r["repeaters"][0]["health"]; self.assertLess(h["score"], 100); self.assertIn("battery low", [x["text"] for x in h["reasons"]])
    def test_an_ambiguous_short_key_is_not_guessed(self):
        self.assertIsNone(EXT.resolve("A1", {A: 1})); self.assertIsNone(EXT.resolve("A1A1", {A: 1, "A1A1" + "0" * 60: 1})); self.assertEqual(A, EXT.resolve("a1a1", {A: 1}))
    def test_names_and_favourites(self):
        self.assertTrue(self.call("POST", "/api/ext/node", {"id": B, "alias": "The mast", "fav": True})[1]["ok"]); self.assertEqual({B: {"alias": "The mast", "fav": True}}, self.call("GET", "/api/ext/prefs", who="vera")[1])
        for bad in ({"id": "zz"}, {"id": "F" * 64, "fav": True}, {"id": B, "alias": "a\nb"}, {"id": B, "alias": "x" * 41}, {"id": B, "fav": 1}): self.assertFalse(self.call("POST", "/api/ext/node", bad)[1]["ok"], bad)
        self.assertTrue(self.call("POST", "/api/ext/node", {"id": B, "alias": "", "fav": False})[1]["ok"]); self.assertEqual({}, EXT.prefs())
    def test_downloads(self):
        self.assertTrue(self.call("GET", "/api/ext/report.pdf")[1].startswith(b"%PDF-"))
        self.assertIn(b"'=Charlie", self.call("GET", "/api/ext/nodes.csv")[1])
        for n in ("traffic", "packets", "messages"): self.assertEqual(200, self.call("GET", "/api/ext/%s.csv" % n)[0])
        z = zipfile.ZipFile(io.BytesIO(self.call("GET", "/api/ext/diagnostics.zip")[1])); self.assertIn("README.txt", z.namelist()); self.assertNotIn(A.encode(), b"".join(z.read(n) for n in z.namelist()))
        self.assertEqual(404, self.call("GET", "/api/ext/backup")[0]); dash.backup_run(); f = os.path.join(tempfile.mkdtemp(), "b.sqlite"); open(f, "wb").write(self.call("GET", "/api/ext/backup")[1])
        self.assertEqual("ok", sqlite3.connect(f).execute("PRAGMA integrity_check").fetchone()[0])
    def test_planning_and_its_pdfs(self):
        site = {"lat": 53.7, "lon": -1.5, "h": 15}; r = self.call("POST", "/api/rf/coverage", {"site": site, "radius_km": 5})[1]; self.assertTrue(r["ok"], r); self.assertGreater(r["stats"]["pct"], 95)
        self.assertTrue(self.call("POST", "/api/rf/coverage", {"site": site, "radius_km": 5, "pdf": True})[1].startswith(b"%PDF-"))
        area = [[53.68, -1.53], [53.68, -1.47], [53.72, -1.47], [53.72, -1.53]]; r = self.call("POST", "/api/rf/sites", {"area": area, "opts": {"h": 8}})[1]; self.assertTrue(r["ok"], r)
        self.assertTrue(self.call("POST", "/api/rf/sites", {"area": area, "pdf": True})[1].startswith(b"%PDF-"))
        for bad in ({}, {"site": 1}, {"site": site, "radius_km": "x"}, {"site": site, "opts": {"sf": 99}}, {"site": site, "opts": 3}): self.assertFalse(self.call("POST", "/api/rf/coverage", bad)[1]["ok"], bad)
    def test_one_calculation_at_a_time(self):
        EXT.RF_SLOT.acquire()
        try: self.assertIn("another", self.call("POST", "/api/rf/link", {})[1]["error"])
        finally: EXT.RF_SLOT.release()
    def test_timeline_and_meshtastic_views(self):
        self.assertEqual(200, self.call("GET", "/api/ext/timeline?id=" + A)[0]); self.assertEqual(400, self.call("GET", "/api/ext/timeline?id=x")[0])
        r = self.call("GET", "/api/ext/meshtastic")[1]; self.assertEqual("off", r["status"].get("state", "off")); self.assertFalse(r["bridge"])

class Automatic(Base):
    def setUp(self):
        super().setUp(); self.sent = []; self.old = dash.send_message; dash.send_message = lambda who, chan, region, text, **k: self.sent.append((chan, text)) or {"ok": True}; dash.VERSION
        self.rule = {"kind": "reply", "name": "ping", "enabled": True, "chans": ["#yorkshire"], "triggers": ["ping"], "text": "{sender} heard at {hops} hops"}
        self.assertTrue(self.call("POST", "/api/ext/rule/save", {"rule": self.rule})[1]["ok"])
    def tearDown(self): dash.send_message = self.old; EXT.update({"automations": {"enabled": False}})
    def msg(self, **k): return dict({"id": int(time.time() * 1e6), "ts": time.time(), "chan": "#yorkshire", "region": "", "sender": "Sam", "text": "ping", "dir": "rx", "hops": 2, "snr": 1.0, "rssi": -90, "repeater": "Alpha"}, **k)
    def test_nothing_goes_out_until_it_is_allowed(self):
        EXT.on_message(self.msg()); EXT.S["auto"].tick(time.time() + 10); self.assertEqual([], self.sent)
        EXT.update({"automations": {"enabled": True}}); EXT.on_message(self.msg()); EXT.S["auto"].tick(time.time() + 10); self.assertEqual([("#yorkshire", "Sam heard at 2 hops")], self.sent)
    def test_a_real_packet_reaches_the_rules_once(self):
        got = []; old = EXT.S["auto"].on_message; EXT.S["auto"].on_message = got.append
        try:
            ch = dash.MSG.Channel("#yorkshire"); raw = dash.MSG.build_group_text(ch, "Sam", "ping", int(time.time()))
            dash.note_message(A, raw, 5, -90, time.time()); dash.note_message(B, raw, 5, -90, time.time())
        finally: EXT.S["auto"].on_message = old
        self.assertEqual([("Sam", "ping", "rx")], [(m["sender"], m["text"], m["dir"]) for m in got])
    def test_a_mention_alerts_once(self):
        out = []; old = dash.send_alert; dash.send_alert = lambda *a: out.append(a); EXT.update({"watch": {"mentions": ["2E0LXY"]}})
        try:
            for t in ("hello 2e0lxy", "2E0LXY again", "X2E0LXYZ"): EXT.on_message(self.msg(text=t))
        finally: dash.send_alert = old; EXT.update({"watch": {}})
        self.assertEqual(1, len(out))
    def test_watch_alerts_once_and_recovers(self):
        out = []; old, st = dash.send_alert, dash.START; dash.send_alert = lambda *a: out.append(a[0]); dash.START = 0
        try:
            EXT.pref_set("admin", B, {"fav": True}); dash.NODES[B]["last"] = time.time() - 13 * 3600
            EXT.watch_alerts(); EXT.watch_alerts(); self.assertEqual(["Bravo has not been heard", "Low battery on Alpha"], out)
            dash.NODES[B]["last"] = time.time(); dash.DEV[A]["stats"]["battery_mv"] = 3900; EXT.watch_alerts(); self.assertEqual(["Bravo is heard again", "Battery recovered on Alpha"], out[2:])
        finally: dash.send_alert, dash.START = old, st

if __name__ == "__main__": unittest.main()
