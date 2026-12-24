"""Offline tests for umcnet_rf with synthetic Terrarium tiles."""
import base64, math, os, shutil, struct, tempfile, unittest, zlib
import umcnet_rf as RF

LAT, LON = 53.7, -1.6
KM_LAT = 1 / 111.195
KM_LON = KM_LAT / math.cos(math.radians(LAT))

def chunk(kind, body):
    return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))

def png(rows, ch=3, filters=(0,), depth=8, colour=None, lace=0, w=None):
    """Encode rows of raw pixel bytes, cycling through the given filter types."""
    w = w or len(rows[0]) // ch; prev = bytes(len(rows[0])); out = bytearray()
    for y, row in enumerate(rows):
        f = filters[y % len(filters)]; out.append(f)
        for x, v in enumerate(row):
            a = row[x - ch] if x >= ch else 0; b = prev[x]; c = prev[x - ch] if x >= ch else 0
            p = a + b - c; pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
            paeth = a if pa <= pb and pa <= pc else b if pb <= pc else c
            out.append((v - (0, a, b, (a + b) // 2, paeth)[f]) & 255)
        prev = row
    head = struct.pack(">IIBBBBB", w, len(rows), depth, colour if colour is not None else (2 if ch == 3 else 6), 0, 0, lace)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", head) + chunk(b"IDAT", zlib.compress(bytes(out), 1)) + chunk(b"IEND", b"")

class Land:
    """A fetch function that draws tiles from elevation(lat, lon); rows and columns may be given separately for speed."""
    def __init__(self, elevation=None, by_lon=None):
        self.elevation = elevation; self.by_lon = by_lon; self.calls = 0; self.cache = {}

    def __call__(self, url):
        self.calls += 1
        z, x, y = [int(v) for v in url[:-4].split("/")[-3:]]; n = 256 << z
        lons = [(x * 256 + i + 0.5) / n * 360 - 180 for i in range(256)]
        def enc(e): v = int(round(e)) + 32768; return bytes((v >> 8, v & 255, 0))
        if self.by_lon:
            row = b"".join(enc(self.by_lon(l)) for l in lons)
            return self.cache.setdefault((z, x), png([row] * 256))
        rows = []
        for j in range(256):
            lat = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * (y * 256 + j + 0.5) / n))))
            rows.append(b"".join(enc(self.elevation(lat, l)) for l in lons))
        return png(rows)

def flat(height=50):
    return Land(by_lon=lambda lon: height)

def ridge(east_km, height=200, half_km=0.15, base=50):
    centre = LON + east_km * KM_LON
    return Land(by_lon=lambda lon: height if abs(lon - centre) < half_km * KM_LON else base)

def pt(east=0.0, north=0.0, h=10):
    return {"lat": LAT + north * KM_LAT, "lon": LON + east * KM_LON, "h": h}

def broken(url):
    raise OSError("no network")

class Base(unittest.TestCase):
    def terrain(self, fetch, **kw):
        d = tempfile.mkdtemp(); self.addCleanup(shutil.rmtree, d, True)
        return RF.Terrain(d, fetch=fetch, **kw)

class PngTests(Base):
    def rows(self, ch):
        return [bytes((x * 7 + y * 13 + x * y) % 256 for x in range(16 * ch)) for y in range(10)]

    def test_every_filter_rgb_and_rgba(self):
        for ch in (3, 4):
            for filters in ((0,), (1,), (2,), (3,), (4,), (4, 3, 2, 1, 0)):
                w, h, got_ch, px = RF.decode_png(png(self.rows(ch), ch, filters))
                self.assertEqual((w, h, got_ch), (16, 10, ch))
                self.assertEqual(px, b"".join(self.rows(ch)), (ch, filters))

    def test_rejects(self):
        good = png(self.rows(3))
        bad = [b"GIF89a", good[:-20], png(self.rows(3), depth=16), png(self.rows(3), colour=0), png(self.rows(3), lace=1),
               png(self.rows(3), w=1000), png(self.rows(3), w=8), good[:40] + bytes([good[40] ^ 1]) + good[41:]]
        for data in bad:
            with self.assertRaises(ValueError): RF.decode_png(data)

    def test_oversized_data_is_refused(self):
        head = struct.pack(">IIBBBBB", 4, 4, 8, 2, 0, 0, 0)
        bomb = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", head) + chunk(b"IDAT", zlib.compress(bytes(10_000_000))) + chunk(b"IEND", b"")
        with self.assertRaises(ValueError): RF.decode_png(bomb)

    def test_terrarium_values_and_sea_clamp(self):
        def tile(r, g, b): return RF._tile_from_png(png([bytes((r, g, b)) * 256] * 256))[1000]
        self.assertEqual(tile(128, 0, 0), 0)
        self.assertEqual(tile(128, 100, 128), 100)
        self.assertEqual(tile(131, 232, 0), 1000)
        self.assertEqual(tile(127, 0, 0), 0)

class TerrainTests(Base):
    def test_elev_bilinear(self):
        t = self.terrain(Land(by_lon=lambda lon: max(0, (lon - LON) * 10000)))
        self.assertAlmostEqual(t.elev(LAT, LON + 0.02, 12), 200, delta=2)

    def test_disk_cache_serves_second_instance(self):
        t = self.terrain(flat(77)); self.assertEqual(t.elev(LAT, LON, 10), 77)
        again = RF.Terrain(t.dir, fetch=broken)
        self.assertEqual(again.elev(LAT, LON, 10), 77)

    def test_damaged_cache_is_refetched(self):
        t = self.terrain(flat(77)); t.tile(10, 1, 1)
        with open(t._path((10, 1, 1)), "wb") as f: f.write(b"junk")
        self.assertEqual(RF.Terrain(t.dir, fetch=flat(33)).tile(10, 1, 1)[0], 33)

    def test_memory_and_disk_limits(self):
        t = self.terrain(flat(), mem_tiles=2, disk_mb=0.001)
        for x in range(12): t.tile(10, x, 1)
        self.assertEqual(len(t._mem), 2)
        files = os.listdir(t.dir)
        self.assertLessEqual(sum(os.path.getsize(os.path.join(t.dir, f)) for f in files), 1000)
        self.assertNotIn("10_0_1.hgt", files)
        self.assertFalse([f for f in files if f.endswith(".tmp")])

    def test_missing_tile_fails_everywhere(self):
        t = self.terrain(broken)
        with self.assertRaises(RF.TerrainError): t.elev(LAT, LON, 10)
        for res in (RF.link(t, pt(), pt(5)), RF.coverage(t, pt(), radius_km=5),
                    RF.sites(t, [[LAT, LON], [LAT + 0.05, LON + 0.05]])):
            self.assertFalse(res["ok"]); self.assertIn("terrain tile", res["error"])
        self.assertFalse(RF.link(self.terrain(lambda u: b"<html>"), pt(), pt(5))["ok"])

    def test_default_fetch_refuses_other_hosts(self):
        for url in ("http://s3.amazonaws.com/x", "https://example.org/x", "file:///etc/passwd"):
            with self.assertRaises(ValueError): RF._fetch_url(url)
        with self.assertRaises(OSError):
            RF._SameHost().redirect_request(None, None, 302, "", {}, "https://example.org/x")

class PhysicsTests(unittest.TestCase):
    def test_fspl(self):
        self.assertAlmostEqual(RF.fspl_db(1, 869), 91.23, delta=0.05)
        self.assertAlmostEqual(RF.fspl_db(10, 869) - RF.fspl_db(1, 869), 20, places=6)

    def test_knife_edge(self):
        self.assertAlmostEqual(RF.knife_db(0), 6.0, delta=0.05)
        self.assertEqual(RF.knife_db(-1), 0)
        self.assertAlmostEqual(RF.knife_db(2.4), 20.5, delta=0.3)        # asymptote 13 + 20 log v

    def test_sensitivity(self):
        self.assertAlmostEqual(RF.sensitivity_dbm(8, 62.5, 6), -130.04, delta=0.02)
        self.assertAlmostEqual(RF.sensitivity_dbm(12, 125, 6), -137.03, delta=0.02)

class LinkTests(Base):
    def test_flat_short_link(self):
        r = RF.link(self.terrain(flat()), pt(), pt(1))
        self.assertTrue(r["ok"]); self.assertEqual(r["verdict"], "good")
        self.assertAlmostEqual(r["km"], 1, delta=0.01); self.assertAlmostEqual(r["bearing"], 90, delta=0.5)
        self.assertAlmostEqual(r["back_bearing"], 270, delta=0.5)
        self.assertEqual(r["diff_db"], 0); self.assertAlmostEqual(r["rx_dbm"], 22 + 4 - 2 - 91.23, delta=0.2)
        self.assertAlmostEqual(r["margin_db"], r["rx_dbm"] - r["sens_dbm"], delta=0.2)
        self.assertLessEqual(len(r["profile"]), 200)

    def test_ridge_single_edge_matches_hand_figure(self):
        # 140 m above a level 10 km path at mid point, plus 1.47 m of earth bulge
        r = RF.link(self.terrain(ridge(5, half_km=0.03)), pt(), pt(10))
        lam = 299.792458 / 869.431
        v = (140 + 5000 * 5000 / (2 * 4 / 3 * 6371008.8)) * math.sqrt(2 * 10000 / (lam * 5000 * 5000))
        self.assertAlmostEqual(r["diff_db"], RF.knife_db(v), delta=1.5)
        self.assertLess(r["clear_pct"], 0); self.assertAlmostEqual(r["worst_km"], 5, delta=0.1)
        self.assertLessEqual(len(r["profile"]), 200)
        self.assertGreater(max(p[1] - p[2] for p in r["profile"]), 130)

    def test_verdicts(self):
        t = self.terrain(ridge(5))
        self.assertEqual(RF.link(t, pt(), pt(10), {"tx_dbm": 0})["verdict"], "obstructed")
        self.assertEqual(RF.link(self.terrain(flat()), pt(h=200), pt(150, h=200), {"tx_dbm": -20, "sf": 7})["verdict"], "out of range")
        base = RF.link(t, pt(), pt(10))["margin_db"]
        self.assertEqual(RF.link(t, pt(), pt(10), {"tx_dbm": 22 - base + 3})["verdict"], "marginal")

    def test_long_link(self):
        r = RF.link(self.terrain(flat()), pt(), pt(190))
        self.assertTrue(r["ok"]); self.assertLessEqual(len(r["profile"]), 200)

    def test_bad_input(self):
        t = self.terrain(flat())
        for a, b, o in ((None, pt(1), None), (pt(), {"lat": 1}, None), (pt(), dict(pt(1), h=True), None),
                        (pt(), dict(pt(1), lat=float("nan")), None), (pt(), dict(pt(1), h=0.1), None), (pt(), pt(), None),
                        (pt(), pt(250), None), (pt(), pt(1), {"sf": 13}), (pt(), pt(1), []), (dict(pt(), lon="1"), pt(1), None),
                        (dict(pt(), lat=10 ** 400), pt(1), None)):
            r = RF.link(t, a, b, o); self.assertFalse(r["ok"], (a, b, o)); self.assertTrue(r["error"])

    def test_check_opts(self):
        o, err = RF.check_opts(None)
        self.assertIsNone(err); self.assertEqual((o["freq_mhz"], o["sf"], o["tx_dbm"]), (869.431, 8, 22))
        self.assertEqual(RF.check_opts(o), (o, None))
        for bad in ({"sf": 8.5}, {"sf": True}, {"freq_mhz": 50}, {"k": float("inf")}, {"bw_khz": "62"}, "x"):
            self.assertIsNone(RF.check_opts(bad)[0], bad)

class CoverageTests(Base):
    def grid(self, r):
        data = base64.b64decode(r["cells"]); self.assertEqual(len(data), r["w"] * r["h"])
        return [data[j * r["w"]:(j + 1) * r["w"]] for j in range(r["h"])]

    def test_flat_disc(self):
        r = RF.coverage(self.terrain(flat()), pt(), radius_km=5)
        g = self.grid(r); (s, w), (n, e) = r["bounds"]
        self.assertLessEqual(max(r["w"], r["h"]), 160)
        self.assertEqual(g[0][0], 0); self.assertGreater(g[r["h"] // 2][r["w"] // 2], 100)
        self.assertTrue(s < LAT < n and w < LON < e)
        self.assertAlmostEqual(r["stats"]["pct"], 100, delta=1)
        self.assertAlmostEqual(r["stats"]["area_km2"], math.pi * 25, delta=1)

    def test_ridge_to_the_east_shadows_the_east(self):
        r = RF.coverage(self.terrain(ridge(3)), pt(), radius_km=10)
        g = self.grid(r); mid = g[r["h"] // 2]; w = r["w"]
        east, west = mid[int(w * 0.8)], mid[int(w * 0.2)]
        self.assertGreater(west - east, 20)
        north, south = g[int(r["h"] * 0.2)][w // 2], g[int(r["h"] * 0.8)][w // 2]
        self.assertAlmostEqual(north, west, delta=3); self.assertAlmostEqual(south, west, delta=3)

    def test_row_zero_is_north(self):
        centre = LAT + 3 * KM_LAT
        t = self.terrain(Land(elevation=lambda lat, lon: 200 if abs(lat - centre) < 0.15 * KM_LAT else 50))
        r = RF.coverage(t, pt(), radius_km=8); g = self.grid(r); c = r["w"] // 2
        self.assertGreater(g[int(r["h"] * 0.85)][c] - g[int(r["h"] * 0.15)][c], 20)

    def test_agrees_with_link(self):
        t = self.terrain(ridge(3))
        r = RF.coverage(t, pt(), radius_km=10); g = self.grid(r); (s, w), (n, e) = r["bounds"]
        for frac in (0.2, 0.8):
            i = int(r["w"] * frac); j = r["h"] // 2
            lon = w + (i + 0.5) / r["w"] * (e - w)
            one = RF.link(t, pt(), {"lat": LAT, "lon": lon, "h": 2})
            self.assertAlmostEqual(g[j][i] - 100, one["margin_db"], delta=5)          # coarser tiles than link uses

    def test_bad_input(self):
        t = self.terrain(flat())
        for kw in ({"radius_km": 0}, {"radius_km": 61}, {"radius_km": True}, {"rx_h": 0}, {"opts": {"sf": 1}}):
            self.assertFalse(RF.coverage(t, pt(), **kw)["ok"], kw)
        self.assertFalse(RF.coverage(t, {"lat": 99, "lon": 0})["ok"])

def hills(lat, lon):
    x, y = (lon - LON) / KM_LON, (lat - LAT) / KM_LAT
    peak = lambda cx, cy, a: a * math.exp(-((x - cx) ** 2 + (y - cy) ** 2) / 0.8)
    return 50 + peak(3, 3, 200) + peak(-4, -2, 80)

class SiteTests(Base):
    def box(self, km=6):
        return [[LAT - km * KM_LAT, LON - km * KM_LON], [LAT + km * KM_LAT, LON + km * KM_LON]]

    def test_finds_the_high_hill_and_links(self):
        t = self.terrain(Land(elevation=hills))
        r = RF.sites(t, self.box(), existing=[dict(pt(8, 8), name="GB3X")], want=3)
        self.assertTrue(r["ok"]); self.assertEqual(len(r["sites"]), 3)
        best = r["sites"][0]
        self.assertAlmostEqual(best["lat"], LAT + 3 * KM_LAT, delta=0.5 * KM_LAT)
        self.assertAlmostEqual(best["lon"], LON + 3 * KM_LON, delta=0.5 * KM_LON)
        self.assertEqual(best["links"][0]["name"], "GB3X"); self.assertIn("GB3X", best["why"])
        self.assertEqual([s["score"] for s in r["sites"]], sorted([s["score"] for s in r["sites"]], reverse=True))

    def test_sites_stay_inside_polygon(self):
        t = self.terrain(Land(elevation=hills))
        tri = [[LAT - 5 * KM_LAT, LON - 6 * KM_LON], [LAT - 5 * KM_LAT, LON + 2 * KM_LON], [LAT + 2 * KM_LAT, LON - 6 * KM_LON]]
        r = RF.sites(t, tri, want=4)
        self.assertTrue(r["ok"]); self.assertTrue(r["sites"])
        for s in r["sites"]:
            self.assertTrue(RF._inside(s["lat"], s["lon"], [tuple(p) for p in tri])); self.assertEqual(s["links"], [])

    def test_bad_input(self):
        t = self.terrain(flat())
        line = [[LAT, LON], [LAT, LON + 0.1], [LAT, LON + 0.2]]
        for area in (None, [], [[1, 2]], line, self.box(40), self.box(80), [[LAT, LON]] * 51, [[LAT, "x"], [1, 2]]):
            self.assertFalse(RF.sites(t, area)["ok"], area)
        self.assertFalse(RF.sites(t, self.box(), want=0)["ok"])
        self.assertFalse(RF.sites(t, self.box(), want=True)["ok"])
        for ex in ("x", [{}], [dict(pt(), name=5)]):
            self.assertFalse(RF.sites(t, self.box(), existing=ex)["ok"], ex)

if __name__ == "__main__":
    unittest.main()
