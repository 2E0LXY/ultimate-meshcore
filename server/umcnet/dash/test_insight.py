"""Tests for umcnet_insight. Offline and deterministic: python3 -m unittest test_insight"""
import csv, io, json, random, re, time, unittest, zipfile, zlib

import umcnet_insight as I

def mk(ids):
    return {i: {"name": "N-" + i, "kind": 2, "ours": False} for i in ids}

def ln(a, b, snr=5.0, confirmed=True):
    return {"a": a, "b": b, "snr": snr, "n": 1, "last": 0, "confirmed": confirmed}

def pieces(ids, edges):
    """Brute-force connected components."""
    left, out = set(ids), []
    while left:
        todo, seen = [left.pop()], set()
        while todo:
            v = todo.pop(); seen.add(v)
            for a, b in edges:
                for x, y in ((a, b), (b, a)):
                    if x == v and y in left: left.discard(y); todo.append(y)
        out.append(seen)
    return out

class Topology(unittest.TestCase):
    def test_known_graph(self):
        # triangle a-b-c, then c-d-e in a tail, f on its own
        t = I.topology(mk("abcdef"), [ln("a", "b"), ln("b", "c"), ln("c", "a"), ln("c", "d"), ln("d", "e", -3)])
        self.assertEqual(t["parts"], [list("abcde")])
        self.assertEqual(t["isolated"], ["f"])
        self.assertEqual([(x["id"], x["cuts_off"], x["names"]) for x in t["single_points"]], [("c", 2, ["N-d", "N-e"]), ("d", 1, ["N-e"])])
        self.assertEqual([(x["a"], x["b"], x["cuts_off"], x["snr"]) for x in t["bridges"]], [("c", "d", 2, 5.0), ("d", "e", 1, -3)])
        self.assertEqual(t["redundancy"], {"a": 2, "b": 2, "c": 3, "d": 2, "e": 1, "f": 0})

    def test_star_load_and_root_articulation(self):
        t = I.topology(mk("abcde"), [ln("a", x) for x in "bcde"])          # a is the walk's root
        self.assertEqual(t["single_points"][0]["cuts_off"], 3)
        self.assertEqual(t["load"], [{"id": "a", "name": "N-a", "share": 0.6}])

    def test_inferred_and_bad_links(self):
        links = [ln("a", "b", confirmed=False), ln("a", "a"), ln("a", "zz"), None, {"a": 1, "b": "a", "confirmed": True}, {"a": ["a"], "b": "b", "confirmed": True}]
        self.assertEqual(I.topology(mk("ab"), links)["isolated"], ["a", "b"])
        self.assertEqual(I.topology(mk("ab"), links, include_inferred=True)["parts"], [["a", "b"]])
        self.assertEqual(I.topology(None, None)["parts"], [])

    def test_duplicate_direction_keeps_best_snr(self):
        t = I.topology(mk("ab"), [ln("a", "b", -4), ln("b", "a", 2), ln("a", "b", None)])
        self.assertEqual((t["bridges"][0]["snr"], t["redundancy"]["a"]), (2, 1))

    def test_against_brute_force(self):
        rng = random.Random(2244)
        for _ in range(300):
            ids = ["n%02d" % i for i in range(rng.randint(2, 14))]
            edges = sorted({tuple(sorted(rng.sample(ids, 2))) for _ in range(rng.randint(1, 20))})
            t = I.topology(mk(ids), [ln(a, b) for a, b in edges])
            comps = pieces(ids, edges)
            aps, bridges = {}, {}
            for comp in comps:
                for v in comp:
                    split = pieces(comp - {v}, [e for e in edges if v not in e])
                    if len(split) > 1: aps[v] = len(comp) - 1 - max(map(len, split))
                for e in edges:
                    if e[0] not in comp: continue
                    split = pieces(comp, [x for x in edges if x != e])
                    if len(split) > 1: bridges[e] = min(map(len, split))
            self.assertEqual({x["id"]: x["cuts_off"] for x in t["single_points"]}, aps)
            self.assertEqual({(x["a"], x["b"]): x["cuts_off"] for x in t["bridges"]}, bridges)
            for x in t["single_points"]:                                     # names are really cut off
                comp = next(c for c in comps if x["id"] in c)
                split = sorted(pieces(comp - {x["id"]}, [e for e in edges if x["id"] not in e]), key=len)
                self.assertEqual(len(x["names"]), min(8, x["cuts_off"]))
                main = [s for s in split if len(s) == len(split[-1])]
                self.assertTrue(any(all(n[2:] not in s for n in x["names"]) for s in main))

    def test_long_chain_does_not_recurse(self):
        ids = ["n%04d" % i for i in range(5000)]
        t = I.topology(mk(ids), [ln(ids[i], ids[i + 1]) for i in range(4999)])
        self.assertEqual(len(t["bridges"]), 4999)
        self.assertEqual(t["single_points"][0]["cuts_off"], 2499)

    def test_large_mesh_is_quick(self):
        rng = random.Random(7)
        ids = ["n%04d" % i for i in range(1500)]
        links = [ln(ids[i], ids[rng.randrange(i)]) for i in range(1, 1500)]
        links += [ln(*rng.sample(ids, 2)) for _ in range(6000 - len(links))]
        start = time.monotonic()
        t = I.topology(mk(ids), links)
        self.assertLess(time.monotonic() - start, 5.0)
        self.assertEqual(len(t["redundancy"]), 1500)

class Health(unittest.TestCase):
    def test_all_good(self):
        h = I.health({"online": True, "silent_min": 2, "battery_mv": 4100, "mains": False, "duty_tx_pct": 1, "noise_floor": -112, "snr_median": 4,
                      "skew_s": 3, "reboots_7d": 0, "neighbours": 5, "errors": 0, "queue_len": 0})
        self.assertEqual(h, {"score": 100, "grade": "good", "confidence": 100, "reasons": []})

    def test_missing_lowers_confidence_only(self):
        h = I.health({"online": True, "silent_min": 1, "neighbours": 4})
        self.assertEqual((h["score"], h["grade"], h["confidence"]), (100, "good", 40))
        self.assertEqual(I.health({})["grade"], "unknown")
        self.assertEqual(I.health(None)["confidence"], 0)

    def test_offline_capped_and_penalties(self):
        h = I.health({"online": False})
        self.assertEqual((h["score"], h["grade"]), (20, "poor"))
        h = I.health({"online": True, "battery_mv": 3400, "duty_tx_pct": 12, "silent_min": 5})
        self.assertEqual((h["score"], h["grade"]), (50, "fair"))
        self.assertEqual(sum(r["points"] for r in h["reasons"]), -50)
        self.assertEqual(I.health({"online": True, "mains": True, "battery_mv": 3000, "silent_min": 1})["score"], 100)

    def test_rubbish_is_treated_as_missing(self):
        h = I.health({"online": "no", "battery_mv": True, "noise_floor": 0, "snr_median": float("nan"), "errors": -1, "queue_len": "9"})
        self.assertEqual((h["score"], h["confidence"]), (100, 0))

    def test_weights(self):
        self.assertEqual(sum(v[0] for v in I.HEALTH.values()), 100)

class Time(unittest.TestCase):
    def test_congestion(self):
        day = 1700000000 - 1700000000 % 86400
        c = I.congestion([(day + 3600 * 7, 30), (day + 3600 * 7 + 60, 40), (day + 3600 * 9, 5), ("x", 1), (day, 200), (day, True)])
        self.assertEqual(c, {"level": "congested", "avg": 25.0, "peak": 40.0, "busiest_hour": 7})
        self.assertEqual(I.congestion([(day, 12)])["level"], "busy")
        self.assertEqual(I.congestion([(day, 1)])["level"], "clear")
        self.assertEqual(I.congestion(None), {"level": "clear", "avg": 0.0, "peak": 0.0, "busiest_hour": None})

    def test_timeline(self):
        t = I.timeline([1010, 1015, 1060, 995, 500, 5000, None, True], 1000, 1100, 10)
        self.assertEqual(t["segments"], [[1000, 1005], [1010, 1025], [1060, 1070]])
        self.assertEqual(t["uptime_pct"], 30.0)
        self.assertEqual(t["longest_silence"], 45)
        self.assertEqual(I.timeline([], 0, 100, 10), {"segments": [], "uptime_pct": 0.0, "longest_silence": 100})
        self.assertEqual(I.timeline([1], 100, 100, 10)["segments"], [])

def check_pdf(case, data):
    """Every xref offset points at its object, stream lengths are right and the streams inflate. Returns the page texts."""
    case.assertTrue(data.startswith(b"%PDF-1.4"))
    case.assertTrue(data.endswith(b"%%EOF\n"))
    xref = int(data.rsplit(b"startxref\n", 1)[1].split()[0])
    case.assertEqual(data[xref:xref + 4], b"xref")
    lines = data[xref:].split(b"\n")
    count = int(lines[1].split()[1])
    for i in range(1, count):
        off = int(lines[2 + i][:10])
        case.assertTrue(data[off:].startswith(b"%d 0 obj" % i), i)
    pages = []
    for m in re.finditer(rb"<< /Length (\d+)( /Filter /FlateDecode)? >>\nstream\n", data):
        body = data[m.end():m.end() + int(m.group(1))]
        case.assertEqual(data[m.end() + len(body):][:10], b"\nendstream")
        pages.append(zlib.decompress(body) if m.group(2) else body)
    case.assertEqual(int(re.search(rb"/Count (\d+)", data).group(1)), len(pages))
    return pages

REPORT = {"title": "Mesh report (week) \\ \u00a3 \u2013 \u0416", "host": "example", "generated": 1700000000, "period_days": 7,
          "summary": [["Repeaters", 40], ["Messages", 1234]],
          "repeaters": [{"id": "x%d" % i, "name": "Repeater %d" % i, "score": 90, "grade": "good", "reasons": [{"text": "battery low", "points": -25}]} for i in range(120)],
          "single_points": [{"id": "a", "name": "Hill", "cuts_off": 3, "names": ["one", "two", "three"]}],
          "weak_links": [{"a": "Hill", "b": "Vale", "snr": -11.5}],
          "traffic": [(1700000000 + i * 3600, i % 24 * 3) for i in range(168)], "notes": ["All " * 200]}
LINK = {"a": {"name": "Hill"}, "b": "Vale", "result": {"km": 12.4, "bearing": 80, "margin_db": 14.2, "verdict": "good", "why": "clear path",
        "profile": [[i / 4, 100 + 60 * (1 - abs(i - 20) / 20), 200 - i, 12 * (i * (40 - i)) ** 0.5 / 20] for i in range(41)]}}

class PdfTests(unittest.TestCase):
    def test_widths(self):
        # values from Adobe's Helvetica and Helvetica-Bold AFM files
        self.assertEqual(len(I._W_REG), 224); self.assertEqual(len(I._W_BOLD), 224)
        for ch, reg, bold in (("A", 667, 722), ("i", 222, 278), ("W", 944, 944), ("@", 1015, 975), ("\u20ac", 556, 556), ("\u00df", 611, 611), ("\u00ff", 500, 556), ("\u2014", 1000, 1000)):
            self.assertEqual((I.text_width(ch, 1000), I.text_width(ch, 1000, True)), (reg, bold), ch)

    def test_wrap_fits(self):
        text = "The quick brown fox " * 30 + "W" * 200
        lines = I.wrap(text, 200, 10)
        self.assertTrue(all(I.text_width(x, 10) <= 200 + 1e-6 for x in lines))
        self.assertEqual("".join(lines).replace(" ", ""), text.replace(" ", ""))

    def test_mesh_report(self):
        pages = check_pdf(self, I.mesh_report(REPORT))
        self.assertGreaterEqual(len(pages), 3)
        self.assertEqual(sum(b"(Grade)" in p for p in pages), sum(b"(Repeater " in p for p in pages))     # header repeats
        self.assertIn(b"(Page 1 of %d)" % len(pages), pages[0])
        self.assertIn(b"(Mesh report \\(week\\) \\\\ \xa3 \x96 ?)", pages[0])

    def test_rf_reports_and_missing_keys(self):
        self.assertIn(b"first Fresnel zone", b"".join(check_pdf(self, I.rf_report("link", LINK))))
        check_pdf(self, I.rf_report("coverage", {"site": {"name": "Hill"}, "opts": {"height": 10}, "stats": [["km2", 40]], "assumptions": ["flat earth"]}))
        check_pdf(self, I.rf_report("sites", {"rows": [{"name": "A", "score": 1}, {"name": "B"}]}))
        for bad in (None, {}, {"result": {"profile": [[1], "x", None]}, "rows": 5, "site": 3, "summary": "x", "traffic": [(1, "a")], "repeaters": [1, [2, 3]], "period_days": "x", "generated": "today"}):
            check_pdf(self, I.mesh_report(bad))
            for kind in ("link", "coverage", "sites", "nope", None, []): check_pdf(self, I.rf_report(kind, bad))

    def test_page_limit_and_uncompressed(self):
        pdf = I.Pdf("big", compress=False)
        for _ in range(20000): pdf.para("line")
        self.assertEqual(len(check_pdf(self, pdf.render())), I.MAX_PAGES)

SECRETS = ["hunter2", "izOH6cXN6mrJ5e26oRXNcg", "192.168.1.50", "2001:db8::1", "fe80::a1b2:c3d4", "bob@example.org", "123456789:AAHfiqksKZ8abcdefghijklmnopqrstuv",
           "53.6812", "-1.4903", "0123456789abcdef0123456789abcdef", "meet me at noon", "s3cr3tpw", "AA:BB:CC:DD:EE:FF", "IO93GV", "5340.80N"]

LOG = """2026-12-24 12:34:56 connect mqtt://umc:s3cr3tpw@broker.example:1883 from 192.168.1.50:5000.
client [2001:db8::1]:8883 and fe80::a1b2:c3d4%eth0: mac AA:BB:CC:DD:EE:FF
password=hunter2 and more
channel psk: izOH6cXN6mrJ5e26oRXNcg==
raw izOH6cXN6mrJ5e26oRXNcg== seen
telegram https://api.telegram.org/bot123456789:AAHfiqksKZ8abcdefghijklmnopqrstuv/send
mail bob@example.org at 53.6812, -1.4903 grid IO93GV aprs 5340.80N/00129.40W
lat=53.6812 lon=-1.4903 pos 53.6812 -1.4903
key 0123456789abcdef0123456789abcdef
text: meet me at noon
> set guest.password hunter2
> password s3cr3tpw
Authorization: Basic czNjcjN0cHc6aHVudGVyMg==
{"chat_id": -100987654, "token": "hunter2", "level": "info"}
status ok, 3 repeaters online
"""

class Scrub(unittest.TestCase):
    def check(self, text):
        for s in SECRETS: self.assertNotIn(s, text)

    def test_log_lines(self):
        out = I.scrub(LOG)
        self.check(out)
        for keep in ("2026-12-24 12:34:56 connect", "broker.example:1883", "status ok, 3 repeaters online", '"level": "info"', "01234567"):
            self.assertIn(keep, out)
        self.assertNotIn("100987654", out)
        self.assertNotIn("czNjcjN0cHc6aHVudGVyMg", out)

    def test_chunked_text_loses_nothing(self):
        old = I._CHUNK
        whole = I.scrub(LOG * 5)
        I._CHUNK = 40
        try:
            self.assertEqual(I.scrub(LOG * 5), whole)
            plain = "one\ntwo password=hunter2\n\n" * 20
            self.assertEqual(I.scrub(plain), plain.replace("hunter2", I.GONE))
        finally:
            I._CHUNK = old

    def test_nested(self):
        obj = {"mqtt": {"Password": "hunter2", "mqttPass": "hunter2", "api_key": "x1", "privKey": "y1", "port": 1883, "host": "broker.example"},
               "nodes": [{"name": "Hill", "lat": 53.6812, "lon": -1.4903, "snr": 4.5, "remote_ip": "192.168.1.50", "chatId": 42, "n_messages": 7,
                          "messages": [{"text": "meet me at noon"}], "message": 3}],
               "setting": {"name": "guest.password", "value": "hunter2"},
               "192.168.1.50": "seen", "centre": [53.6812, -1.4903], "pair": [4.5, -90.0], "embedded": json.dumps({"psk": "hunter2", "ok": 1}),
               "blob": b"email bob@example.org", "nan": float("nan"), "t": ("2001:db8::1",)}
        dropped = set()
        out = I.scrub(obj, dropped)
        text = json.dumps(out)
        self.check(text)
        self.assertNotIn('"x1"', text); self.assertNotIn('"y1"', text); self.assertNotIn("42", text)
        self.assertEqual((out["mqtt"]["port"], out["mqtt"]["host"]), (1883, "broker.example"))
        node = out["nodes"][0]
        self.assertEqual((node["name"], node["snr"], node["n_messages"], node["message"], node["lat"]), ("Hill", 4.5, 7, 3, I.GONE))
        self.assertEqual(out["pair"], [4.5, -90.0])
        self.assertIsNone(out["nan"])
        self.assertIn("Password", dropped)
        self.assertEqual(obj["mqtt"]["Password"], "hunter2")              # the original is left alone

    def test_hostile_input_is_quick(self):
        start = time.monotonic()
        for s in ("a" * 200000, "a." * 100000, ":" * 100000, "1." * 100000, "http://" * 20000, "1" * 100000, "[" * 100000): I.scrub(s)
        deep = []
        for _ in range(100): deep = [deep]
        I.scrub(deep)
        self.assertLess(time.monotonic() - start, 10.0)

    def test_zip(self):
        data = I.diagnostic_zip({"dash.log": LOG, "config.json": {"password": "hunter2", "port": 80}, "raw.json": b'{"token": "hunter2"}',
                                 "core.bin": b"\0\1\2", "../../192.168.1.50.txt": "x", "README.txt": "mine"})
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            names = z.namelist()
            self.assertEqual(len(names), len(set(names)))
            for n in names:
                self.assertNotIn("/", n); self.assertNotIn("192.168", n)
                self.check(z.read(n).decode())
            readme = z.read("README.txt").decode()
        self.assertIn("core.bin: binary data, left out", readme)
        self.assertIn("password", readme)
        self.assertNotIn("core.bin", names)

    def test_zip_cap_keeps_whole_newest_lines(self):
        old = I.ZIP_CAP
        I.ZIP_CAP = 65536 + 1000
        try:
            data = I.diagnostic_zip({"a.log": "password=hunter2\n" * 200 + "the end\n", "b.json": {"x": "y " * 5000}})
        finally:
            I.ZIP_CAP = old
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            text = z.read("a.log").decode()
            self.assertTrue(text.endswith("the end\n")); self.assertNotIn("hunter2", text)
            self.assertLessEqual(len(text), 1000)
            self.assertIn("b.json: too large, left out", z.read("README.txt").decode())

class Csv(unittest.TestCase):
    def test_injection_and_quoting(self):
        out = I.safe_csv(["a", "b"], [["=1+1", "+cmd"], ["-2+3", "@x"], ["\tx", "\rx"], [-5, -2.5], ["-7.5", "+44"], ['say "hi", ok', None], [" pad ", True], 7])
        rows = list(csv.reader(io.StringIO(out, newline="")))
        self.assertEqual(rows, [["a", "b"], ["'=1+1", "'+cmd"], ["'-2+3", "'@x"], ["'\tx", "'\rx"], ["-5", "-2.5"], ["-7.5", "+44"], ['say "hi", ok', ""], [" pad ", "True"], []])
        self.assertTrue(out.endswith("\r\n"))
        self.assertEqual(I.safe_csv(None, None), "\r\n")

if __name__ == "__main__":
    unittest.main()
