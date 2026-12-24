"""LoRa radio planning from terrain: point-to-point links, coverage maps and repeater site suggestions.

ONLY TERRAIN IS MODELLED. There are no buildings, trees, other clutter, interference or antenna patterns, so results are
optimistic: treat a good answer as "worth trying" rather than as a promise. Heights come from the public Terrarium elevation
tiles (whole metres, sea and ground below sea level read as 0). Loss is free space plus ITU-R P.526 knife edge diffraction,
over an earth of k times its real radius. Public calls: check_opts, link, coverage, sites; each returns a dict with "ok", and
bad input or missing terrain gives {"ok": False, "error": ...}, never a flat earth. Python standard library only."""
import array, base64, math, os, struct, sys, tempfile, threading, time, urllib.error, urllib.parse, urllib.request, zlib
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor, as_completed
from operator import mul, sub

TILE_URL = "https://s3.amazonaws.com/elevation-tiles-prod/terrarium/%d/%d/%d.png"
TILE_HOST = "s3.amazonaws.com"
_FETCH_CAP, _FETCH_SECS, _THREADS, _MAX_TILES = 1 << 20, 10, 6, 220
_PIXELS = 256 * 256
EARTH_M = 6371008.8
SNR_FLOOR = {7: -7.5, 8: -10.0, 9: -12.5, 10: -15.0, 11: -17.5, 12: -20.0}
MAX_LINK_KM, MAX_AREA_KM2, MAX_SPAN_KM = 200.0, 2500.0, 100.0
# name: (default, lowest, highest)
_OPTS = {"freq_mhz": (869.431, 100, 6000), "tx_dbm": (22, -20, 40), "gain_a": (2, -20, 30), "gain_b": (2, -20, 30),
         "loss_db": (1, 0, 40), "sf": (8, 7, 12), "bw_khz": (62.5, 7.8, 500), "noise_figure": (6, 0, 20),
         "k": (4 / 3, 0.5, 5), "h": (10, 0.5, 200)}

class TerrainError(Exception):
    """A tile could not be fetched or decoded."""

# ---------------------------------------------------------------- PNG and tiles
def decode_png(data, max_side=256):
    """(width, height, channels, bytes) for an 8-bit RGB or RGBA non-interlaced PNG; ValueError for anything else."""
    if data[:8] != b"\x89PNG\r\n\x1a\n": raise ValueError("not a PNG")
    i, head, idat, ended = 8, None, [], False
    while i + 12 <= len(data) and not ended:
        n = int.from_bytes(data[i:i + 4], "big"); kind = data[i + 4:i + 8]; body = data[i + 8:i + 8 + n]
        if i + 12 + n > len(data) or zlib.crc32(kind + body) != int.from_bytes(data[i + 8 + n:i + 12 + n], "big"):
            raise ValueError("damaged PNG chunk")
        if kind == b"IHDR":
            if head or n != 13: raise ValueError("bad PNG header")
            head = struct.unpack(">IIBBBBB", body)
        elif kind == b"IDAT": idat.append(body)
        elif kind == b"IEND": ended = True
        i += 12 + n
    if not head or not idat or not ended: raise ValueError("incomplete PNG")
    w, h, depth, colour, comp, filt, lace = head
    if depth != 8 or colour not in (2, 6) or comp or filt or lace: raise ValueError("unsupported PNG type")
    if not (0 < w <= max_side and 0 < h <= max_side): raise ValueError("PNG is too large")
    ch = 3 if colour == 2 else 4; stride = w * ch; want = h * (stride + 1)
    z = zlib.decompressobj()
    try: raw = z.decompress(b"".join(idat), want + 1)
    except zlib.error: raise ValueError("bad PNG data") from None
    if len(raw) != want or not z.eof: raise ValueError("PNG data is the wrong size")
    return w, h, ch, _unfilter(raw, h, stride, ch)

def _unfilter(raw, h, stride, ch):
    """Undo the five PNG row filters."""
    out = bytearray(); prev = bytes(stride)
    low = int.from_bytes(b"\x7f" * stride, "little"); top = int.from_bytes(b"\x80" * stride, "little")
    for y in range(h):
        o = y * (stride + 1); f = raw[o]; line = bytearray(raw[o + 1:o + 1 + stride])
        if f == 1:
            for c in range(ch):
                acc = 0; part = line[c::ch]
                for x, v in enumerate(part):
                    acc = (acc + v) & 255; part[x] = acc
                line[c::ch] = part
        elif f == 2:
            # bytewise add without carry between bytes, done on the whole row as one integer
            a = int.from_bytes(line, "little"); b = int.from_bytes(prev, "little")
            line = bytearray((((a & low) + (b & low)) ^ ((a ^ b) & top)).to_bytes(stride, "little"))
        elif f == 3:
            for x in range(ch): line[x] = (line[x] + (prev[x] >> 1)) & 255
            for x in range(ch, stride): line[x] = (line[x] + ((line[x - ch] + prev[x]) >> 1)) & 255
        elif f == 4:
            for x in range(ch): line[x] = (line[x] + prev[x]) & 255
            for x in range(ch, stride):
                a = line[x - ch]; b = prev[x]; c = prev[x - ch]
                pa = b - c; pb = a - c; pc = pa + pb
                if pa < 0: pa = -pa
                if pb < 0: pb = -pb
                if pc < 0: pc = -pc
                line[x] = (line[x] + (a if pa <= pb and pa <= pc else b if pb <= pc else c)) & 255
        elif f:
            raise ValueError("unknown PNG filter")
        out += line; prev = line
    return bytes(out)

def _tile_from_png(data):
    """Terrarium PNG to array('h') of whole metres, never below 0."""
    w, h, ch, px = decode_png(data)
    if w != 256 or h != 256: raise ValueError("a tile is 256 by 256")
    red = px[0::ch]; buf = bytearray(2 * _PIXELS)
    buf[0::2] = red.translate(bytes(v ^ 0x80 for v in range(256)))          # minus 32768 is the top bit flipped
    buf[1::2] = px[1::ch]
    a = array.array("h"); a.frombytes(bytes(buf))
    if sys.byteorder == "little": a.byteswap()
    if min(red) < 128: a = array.array("h", [v if v > 0 else 0 for v in a])
    return a

class _SameHost(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        """Follow a redirect only if it stays on the tile host over HTTPS."""
        u = urllib.parse.urlsplit(newurl)
        if u.scheme != "https" or u.netloc != TILE_HOST: raise urllib.error.URLError("redirect refused")
        return super().redirect_request(req, fp, code, msg, headers, newurl)

def _fetch_url(url):
    """Default fetch: the tile host only, 10 s, 1 MB."""
    u = urllib.parse.urlsplit(url)
    if u.scheme != "https" or u.netloc != TILE_HOST: raise ValueError("not the tile host")
    end = time.monotonic() + _FETCH_SECS; got = bytearray()
    with urllib.request.build_opener(_SameHost).open(url, timeout=_FETCH_SECS) as r:
        while True:
            part = r.read1(65536)
            if not part: return bytes(got)
            got += part
            if len(got) > _FETCH_CAP: raise ValueError("tile is too large")
            if time.monotonic() > end: raise ValueError("tile took too long")

class Terrain:
    """Elevation tiles with a memory LRU and a pruned disk cache; safe to share between threads."""
    def __init__(self, cache_dir, fetch=None, mem_tiles=64, disk_mb=200):
        self.fetch = fetch or _fetch_url; self.mem_tiles = max(1, mem_tiles); self.disk_bytes = int(disk_mb * 1e6)
        self._mem = OrderedDict(); self._lock = threading.Lock(); self._disk_lock = threading.Lock(); self._used = None
        self.dir = cache_dir
        try: os.makedirs(cache_dir, exist_ok=True)
        except (OSError, TypeError): self.dir = None          # the disk cache is only a convenience

    def tile(self, z, x, y):
        """Decoded tile (z, x, y): memory, then disk, then fetch. Raises TerrainError."""
        key = (z, x, y)
        with self._lock:
            a = self._mem.get(key)
            if a is not None:
                self._mem.move_to_end(key); return a
        a = self._disk_read(key)
        if a is None:
            try: a = _tile_from_png(self.fetch(TILE_URL % key))
            except Exception as e:          # an injected fetch may raise anything
                raise TerrainError("terrain tile %d/%d/%d is not available (%s)" % (z, x, y, type(e).__name__)) from None
            self._disk_write(key, a)
        with self._lock:
            self._mem[key] = a; self._mem.move_to_end(key)
            while len(self._mem) > self.mem_tiles: self._mem.popitem(last=False)
        return a

    def load(self, z, keys):
        """{(x, y): tile} for every key, fetched up to six at a time; x wraps round the world."""
        keys = set(keys)
        if len(keys) > _MAX_TILES: raise TerrainError("that area needs too much terrain")
        n = 1 << z; out = {}
        pool = ThreadPoolExecutor(max_workers=_THREADS)
        try:
            jobs = {pool.submit(self.tile, z, x % n, y): (x, y) for x, y in keys}
            for j in as_completed(jobs): out[jobs[j]] = j.result()
        finally:
            pool.shutdown(wait=True, cancel_futures=True)
        return out

    def elev(self, lat, lon, z):
        """Height in metres at a point, bilinear between pixel centres. Raises TerrainError."""
        return _Tiles(self, z, [(lat, lon)]).at(lat, lon)

    def _path(self, key):
        return os.path.join(self.dir, "%d_%d_%d.hgt" % key)

    def _disk_read(self, key):
        if not self.dir: return None
        try:
            with open(self._path(key), "rb") as f: data = f.read(_FETCH_CAP)
        except OSError: return None
        try:
            d = zlib.decompressobj(); raw = d.decompress(data, 2 * _PIXELS + 1)
            if len(raw) != 2 * _PIXELS or not d.eof: raise zlib.error
        except zlib.error: return None          # damaged: fetched again and overwritten
        a = array.array("h"); a.frombytes(raw); return a

    def _disk_write(self, key, a):
        """Atomic write, then drop the oldest files if the cache is over its size."""
        if not self.dir: return
        data = zlib.compress(a.tobytes(), 1); tmp = None
        try:
            fd, tmp = tempfile.mkstemp(dir=self.dir, suffix=".tmp")
            with os.fdopen(fd, "wb") as f: f.write(data)
            os.replace(tmp, self._path(key))
        except OSError:
            if tmp and os.path.exists(tmp): os.unlink(tmp)
            return
        with self._disk_lock:
            if self._used is not None: self._used += len(data)
            if self._used is None or self._used > self.disk_bytes: self._prune()

    def _prune(self):
        files = []
        try:
            with os.scandir(self.dir) as found:
                for e in found:
                    if e.name.endswith(".hgt"):
                        s = e.stat(); files.append((s.st_mtime_ns, e.name, s.st_size))
                    elif e.name.endswith(".tmp") and time.time() - e.stat().st_mtime > 3600:
                        os.unlink(e.path)          # left behind by a process that died mid write
        except OSError: return
        used = sum(f[2] for f in files)
        for _, name, size in sorted(files):
            if used <= self.disk_bytes: break
            try: os.unlink(os.path.join(self.dir, name))
            except OSError: continue
            used -= size
        self._used = used

# ---------------------------------------------------------------- sampling
def _pixel(lat, lon, z):
    """Position in the zoom level's global pixel grid (pixel centres are whole numbers)."""
    s = 256 << z; lat = max(-85.0, min(85.0, lat))
    return (lon + 180) / 360 * s - 0.5, (1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * s - 0.5

class _Tiles:
    """Sampler over only the tiles that the given points touch (for long thin paths)."""
    def __init__(self, terrain, z, points):
        self.z = z; keys = set()
        for lat, lon in points:
            x, y = _pixel(lat, lon, z); ix, iy = math.floor(x), math.floor(y)
            keys.update(((ix >> 8, iy >> 8), ((ix + 1) >> 8, iy >> 8), (ix >> 8, (iy + 1) >> 8), ((ix + 1) >> 8, (iy + 1) >> 8)))
        self.tiles = terrain.load(z, keys)

    def at(self, lat, lon):
        x, y = _pixel(lat, lon, self.z); ix, iy = math.floor(x), math.floor(y); fx, fy = x - ix, y - iy
        t = self.tiles
        def p(i, j): return t[(i >> 8, j >> 8)][(j & 255) * 256 + (i & 255)]
        a = p(ix, iy); b = p(ix + 1, iy); c = p(ix, iy + 1); d = p(ix + 1, iy + 1)
        return (a + (b - a) * fx) * (1 - fy) + (c + (d - c) * fx) * fy

class _Mosaic:
    """One array covering a lat/lon box: fast sampling for coverage."""
    def __init__(self, terrain, z, south, west, north, east):
        self.z = z
        x0, y0 = _pixel(north, west, z); x1, y1 = _pixel(south, east, z)
        tx0, ty0 = math.floor(x0 - 2) >> 8, math.floor(y0 - 2) >> 8
        tx1, ty1 = math.floor(x1 + 2) >> 8, math.floor(y1 + 2) >> 8
        if (tx1 - tx0 + 1) * (ty1 - ty0 + 1) > _MAX_TILES: raise TerrainError("that area needs too much terrain")
        tiles = terrain.load(z, [(x, y) for x in range(tx0, tx1 + 1) for y in range(ty0, ty1 + 1)])
        self.w = (tx1 - tx0 + 1) * 256; self.h = (ty1 - ty0 + 1) * 256; self.x0 = tx0 * 256; self.y0 = ty0 * 256
        self.data = array.array("h", bytes(2 * self.w * self.h))
        for (x, y), t in tiles.items():
            for r in range(256):
                o = ((y - ty0) * 256 + r) * self.w + (x - tx0) * 256
                self.data[o:o + 256] = t[r * 256:r * 256 + 256]

    def at(self, lat, lon):
        x, y = _pixel(lat, lon, self.z); x -= self.x0; y -= self.y0
        ix = max(0, min(self.w - 2, int(x))); iy = max(0, min(self.h - 2, int(y))); fx, fy = x - ix, y - iy
        d = self.data; o = iy * self.w + ix; a = d[o]; b = d[o + 1]; c = d[o + self.w]; e = d[o + self.w + 1]
        return (a + (b - a) * fx) * (1 - fy) + (c + (e - c) * fx) * fy

# ---------------------------------------------------------------- geometry and radio
def _dist_bearing(lat1, lon1, lat2, lon2):
    """Great circle distance (m) and initial bearing (degrees) from point 1 to point 2."""
    p1, p2 = math.radians(lat1), math.radians(lat2); dl = math.radians(lon2 - lon1)
    a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    b = math.atan2(math.sin(dl) * math.cos(p2), math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl))
    return 2 * EARTH_M * math.asin(min(1.0, math.sqrt(a))), math.degrees(b) % 360

def _destination(lat, lon, bearing, metres):
    """Point reached from (lat, lon); longitude is left unwrapped so that it stays continuous."""
    p = math.radians(lat); t = math.radians(bearing); d = metres / EARTH_M
    s = math.sin(p) * math.cos(d) + math.cos(p) * math.sin(d) * math.cos(t)
    p2 = math.asin(max(-1.0, min(1.0, s)))
    dl = math.atan2(math.sin(t) * math.sin(d) * math.cos(p), math.cos(d) - math.sin(p) * s)
    return math.degrees(p2), lon + math.degrees(dl)

def fspl_db(km, freq_mhz):
    """Free space path loss."""
    return 32.4478 + 20 * math.log10(freq_mhz) + 20 * math.log10(km)

def knife_db(v):
    """ITU-R P.526 single knife edge loss J(v)."""
    if v <= -0.78: return 0.0
    return 6.9 + 20 * math.log10(math.sqrt((v - 0.1) ** 2 + 1) + v - 0.1)

def sensitivity_dbm(sf, bw_khz, noise_figure):
    """Weakest signal LoRa can decode: thermal noise in the bandwidth, noise figure and the SF's SNR floor."""
    return -174 + 10 * math.log10(bw_khz * 1000) + noise_figure + SNR_FLOOR[sf]

def _wavelength(o):
    return 299.792458 / o["freq_mhz"]

def _budget(o):
    """Received dBm over a lossless path of no length: power and gains less the losses at both ends."""
    return o["tx_dbm"] + o["gain_a"] + o["gain_b"] - 2 * o["loss_db"]

def _deygout(z, d, lam):
    """Diffraction loss over a profile (heights with earth bulge removed, ends at antenna height), at most three edges."""
    def worst(i0, i1):
        best, at = -1e9, None
        za, zb, da, db = z[i0], z[i1], d[i0], d[i1]; span = db - da
        for i in range(i0 + 1, i1):
            d1 = d[i] - da; d2 = db - d[i]
            v = (z[i] - za - (zb - za) * d1 / span) * math.sqrt(2 * span / (lam * d1 * d2))
            if v > best: best, at = v, i
        return best, at
    v, i = worst(0, len(z) - 1)
    if i is None: return 0.0
    main = knife_db(v)
    if not main: return 0.0
    side = knife_db(worst(0, i)[0]) + knife_db(worst(i, len(z) - 1)[0])
    # side edges are faded in as the main edge starts to bite (P.526's cascade weighting), so flat ground is not counted thrice
    return main + (1 - math.exp(-main / 6)) * side

def _analyse(sampler, a, b, o, metres, bearing, points):
    """Profile and losses between two checked points."""
    n = points; lam = _wavelength(o); re = o["k"] * EARTH_M
    d = [metres * i / (n - 1) for i in range(n)]
    g = [sampler.at(*_destination(a["lat"], a["lon"], bearing, x)) for x in d]
    g[0] = sampler.at(a["lat"], a["lon"]); g[-1] = sampler.at(b["lat"], b["lon"])
    ground = [g[i] + d[i] * (metres - d[i]) / (2 * re) for i in range(n)]
    za, zb = g[0] + a["h"], g[-1] + b["h"]
    los = [za + (zb - za) * x / metres for x in d]
    f1 = [math.sqrt(lam * x * max(0.0, metres - x) / metres) for x in d]
    clear = [(los[i] - ground[i]) / f1[i] if f1[i] > 0 else math.inf for i in range(n)]
    worst = min(range(1, n - 1), key=clear.__getitem__)
    z = list(ground); z[0], z[-1] = za, zb
    return {"d": d, "ground": ground, "los": los, "f1": f1, "clear": clear, "worst": worst, "diff": _deygout(z, d, lam)}

def _points_for(metres):
    return max(33, min(512, int(metres / 30) + 1))

def _link_zoom(metres):
    return 12 if metres <= 20000 else 11 if metres <= 60000 else 10

def _thin(p, most=200):
    """Profile rows, keeping the tightest point of each slice so obstacles stay visible."""
    n = len(p["d"]); idx = range(n)
    if n > most:
        inner = n - 2; keep = most - 2
        idx = [0] + [min(range(1 + s * inner // keep, 1 + (s + 1) * inner // keep), key=p["clear"].__getitem__) for s in range(keep)] + [n - 1]
    return [[round(p["d"][i] / 1000, 3), round(p["ground"][i], 1), round(p["los"][i], 1), round(p["f1"][i], 1)] for i in idx]

def _verdict(margin, diff):
    if margin >= 10: return "good"
    if margin >= 0: return "marginal"
    return "obstructed" if margin + diff >= 0 else "out of range"

# ---------------------------------------------------------------- input checks
def _num(v, lo, hi):
    """v as a float if it is a finite number (not a bool) within lo..hi, else None."""
    if isinstance(v, bool) or not isinstance(v, (int, float)): return None
    if not lo <= v <= hi: return None          # also false for NaN
    return float(v)

def check_opts(d):
    """(opts with every key filled in, None), or (None, error). Unknown keys are ignored."""
    if d is None: d = {}
    if not isinstance(d, dict): return None, "options must be an object"
    out = {}
    for name, (default, lo, hi) in _OPTS.items():
        v = d.get(name, default)
        n = _num(v, lo, hi)
        if n is None or (name == "sf" and not isinstance(v, int)):
            return None, "%s must be %s from %g to %g" % (name, "a whole number" if name == "sf" else "a number", lo, hi)
        out[name] = int(n) if name == "sf" else n
    return out, None

def _point(p, what, default_h=None):
    """(checked {"lat", "lon", "h"}, None) or (None, error)."""
    if not isinstance(p, dict): return None, "%s must be an object" % what
    lat, lon = _num(p.get("lat"), -80, 80), _num(p.get("lon"), -180, 180)
    if lat is None or lon is None: return None, "%s needs a lat from -80 to 80 and a lon from -180 to 180" % what
    h = _num(p.get("h", default_h), 0.5, 200)
    if h is None: return None, "%s needs an antenna height h from 0.5 to 200 m" % what
    return {"lat": lat, "lon": lon, "h": h}, None

def _fail(error):
    return {"ok": False, "error": error}

# ---------------------------------------------------------------- link
def link(terrain, a, b, opts=None):
    """Radio path from a to b: losses, margin, Fresnel clearance, verdict and profile."""
    o, err = check_opts(opts)
    if err: return _fail(err)
    a, err = _point(a, "point a")
    if err: return _fail(err)
    b, err = _point(b, "point b")
    if err: return _fail(err)
    metres, bearing = _dist_bearing(a["lat"], a["lon"], b["lat"], b["lon"])
    if metres < 10: return _fail("the two points are less than 10 m apart")
    if metres > MAX_LINK_KM * 1000: return _fail("the two points are more than %g km apart" % MAX_LINK_KM)
    n = _points_for(metres)
    b = dict(b, lon=a["lon"] + (b["lon"] - a["lon"] + 180) % 360 - 180)
    try:
        route = [_destination(a["lat"], a["lon"], bearing, metres * i / (n - 1)) for i in range(n)]
        s = _Tiles(terrain, _link_zoom(metres), route + [(a["lat"], a["lon"]), (b["lat"], b["lon"])])
    except TerrainError as e:
        return _fail(str(e))
    p = _analyse(s, a, b, o, metres, bearing, n)
    km = metres / 1000; fspl = fspl_db(km, o["freq_mhz"]); rx = _budget(o) - fspl - p["diff"]
    sens = sensitivity_dbm(o["sf"], o["bw_khz"], o["noise_figure"]); margin = rx - sens
    w = p["worst"]; wkm = p["d"][w] / 1000; pct = p["clear"][w] * 100
    verdict = _verdict(margin, p["diff"])
    if verdict == "out of range":
        why = "Over %.1f km the signal would be %.0f dB short even with nothing in the way." % (km, -(margin + p["diff"]))
    elif verdict == "obstructed":
        why = "The ground near %.1f km gets in the way and costs %.0f dB, leaving the link %.0f dB short." % (wkm, p["diff"], -margin)
    elif pct >= 60:
        why = "The path is clear, with %s%.0f dB to spare." % ("only " if verdict == "marginal" else "", margin)
    elif pct < 0:
        why = "The ground blocks the direct line near %.1f km, but the signal bends over it and the model still leaves %.0f dB to spare." % (wkm, margin)
    else:
        why = "Terrain crowds the path near %.1f km, but the model still leaves %.0f dB to spare." % (wkm, margin)
    return {"ok": True, "km": round(km, 3), "bearing": round(bearing, 1),
            "back_bearing": round(_dist_bearing(b["lat"], b["lon"], a["lat"], a["lon"])[1], 1),
            "fspl_db": round(fspl, 1), "diff_db": round(p["diff"], 1), "rx_dbm": round(rx, 1), "sens_dbm": round(sens, 1),
            "margin_db": round(margin, 1), "clear_pct": round(pct, 1), "worst_km": round(wkm, 3), "verdict": verdict,
            "why": why, "profile": _thin(p)}

# ---------------------------------------------------------------- coverage
def _sweep(sampler, lat, lon, h, o, radius_m, rx_h, radials, steps):
    """(ground at the site, one list of margins per radial), margins at distances radius*(i+1)/steps.

    Each radial is read once and every point gets the same three edge method as link(): O(steps^2) per radial, with the
    searches run by map and max so that they cost little."""
    lam = _wavelength(o); two_re = 2 * o["k"] * EARTH_M; dr = radius_m / steps
    g0 = sampler.at(lat, lon); top = g0 + h
    base = _budget(o) - sensitivity_dbm(o["sf"], o["bw_khz"], o["noise_figure"])
    dist = [dr * (i + 1) for i in range(steps)]
    clear_margin = [base - fspl_db(x / 1000, o["freq_mhz"]) for x in dist]
    curve = [x * x / two_re for x in dist]
    p = math.radians(lat); sp, cp = math.sin(p), math.cos(p)
    trig = [(math.sin(x / EARTH_M), math.cos(x / EARTH_M)) for x in dist]
    at, asin, atan2, deg, exp = sampler.at, math.asin, math.atan2, math.degrees, math.exp
    # knife edge weights for a node c of a path span nodes long; the same for every radial
    weight = [None, None] + [[math.sqrt(2 * n / (lam * dr * c * (n - c))) for c in range(1, n)] for n in range(2, steps + 1)]
    off = list(range(steps + 1))

    def edges(zs, a, b, za, zb):
        """Knife edge parameter of every node between a and b, on the line from height za to height zb (C speed)."""
        n = b - a
        line = map(za.__add__, map(((zb - za) / n).__mul__, off[1:n]))
        return list(map(mul, map(sub, zs[a + 1:b], line), weight[n]))

    out = []
    for r in range(radials):
        t = math.radians(r * 360 / radials); st, ct = math.sin(t), math.cos(t)
        row = []; zs = [top]          # node 0 is the aerial, node n the ground n steps out, curvature removed
        near = {}                     # loss on the aerial's side of an edge does not depend on how far the receiver is
        for n in range(1, steps + 1):
            sd, cd = trig[n - 1]; sl = sp * cd + cp * sd * ct
            z = at(deg(asin(sl)), lon + deg(atan2(st * sd * cp, cd - sp * sl))) - curve[n - 1]
            zr = z + rx_h; loss = 0.0
            if n > 1:
                vs = edges(zs, 0, n, top, zr); best = max(vs); loss = knife_db(best)
                if loss:
                    e = vs.index(best) + 1
                    side = near.get(e)
                    if side is None: side = near[e] = knife_db(max(edges(zs, 0, e, top, zs[e]))) if e > 1 else 0.0
                    if n - e > 1: side += knife_db(max(edges(zs, e, n, zs[e], zr)))
                    loss += (1 - exp(-loss / 6)) * side
            row.append(clear_margin[n - 1] - loss)
            zs.append(z)
        out.append(row)
    return g0, out

def _served_km2(rows, radius_m, level):
    """Area of the polar cells whose margin reaches level."""
    steps = len(rows[0]); dr = radius_m / steps; dt = 2 * math.pi / len(rows)
    total = 0.0
    for row in rows:
        for i, m in enumerate(row):
            if m >= level:
                lo = dr * (i + 0.5) if i else 0.0
                hi = min(radius_m, dr * (i + 1.5))
                total += (hi * hi - lo * lo) / 2 * dt
    return total / 1e6

def _box(lat, lon, radius_m):
    """(south, west, north, east) of the disc."""
    d = radius_m / EARTH_M; dlat = math.degrees(d)
    dlon = math.degrees(math.asin(min(1.0, math.sin(d) / math.cos(math.radians(lat)))))
    return lat - dlat, lon - dlon, lat + dlat, lon + dlon

def _merc(lat):
    return math.asinh(math.tan(math.radians(lat)))

def coverage(terrain, site, opts=None, radius_km=20, rx_h=2):
    """Margin around a site as a grid for a Leaflet image overlay. opts gain_a is the site's aerial, gain_b the receiver's."""
    o, err = check_opts(opts)
    if err: return _fail(err)
    site, err = _point(site, "the site", default_h=o["h"])
    if err: return _fail(err)
    radius_km = _num(radius_km, 1, 60); rx_h = _num(rx_h, 0.5, 200)
    if radius_km is None: return _fail("radius_km must be a number from 1 to 60")
    if rx_h is None: return _fail("rx_h must be a number from 0.5 to 200")
    radius = radius_km * 1000; lat, lon = site["lat"], site["lon"]
    south, west, north, east = _box(lat, lon, radius)
    z = 12 if radius_km <= 8 else 11 if radius_km <= 30 else 10
    try: s = _Mosaic(terrain, z, south, west, north, east)
    except TerrainError as e: return _fail(str(e))
    pixel = 40075016 * math.cos(math.radians(lat)) / (256 << z)
    steps = max(40, min(200, int(radius / pixel)))
    g0, rows = _sweep(s, lat, lon, site["h"], o, radius, rx_h, 360, steps)

    w = 160; top, bottom = _merc(north), _merc(south); span = math.radians(east - west)
    h = max(1, round(w * (top - bottom) / span))
    if h > 160: w, h = max(1, round(160 * span / (top - bottom))), 160
    cells = bytearray(w * h); dr = radius / steps
    for j in range(h):
        clat = math.degrees(math.atan(math.sinh(top - (j + 0.5) / h * (top - bottom))))
        for i in range(w):
            d, brg = _dist_bearing(lat, lon, clat, west + (i + 0.5) / w * (east - west))
            if d > radius: continue
            step = max(0, min(steps - 1, int(d / dr + 0.5) - 1))
            cells[j * w + i] = max(0, min(255, round(rows[int(brg + 0.5) % 360][step] + 100)))
    area = _served_km2(rows, radius, 0)
    return {"ok": True, "bounds": [[south, west], [north, east]], "w": w, "h": h, "cells": base64.b64encode(cells).decode(),
            "stats": {"area_km2": round(area, 1), "area_10db_km2": round(_served_km2(rows, radius, 10), 1),
                      "pct": round(min(100.0, 100 * area / (math.pi * radius_km ** 2)), 1)},
            "assumptions": [
                "Terrain only: buildings and trees are not modelled, so real coverage will be smaller.",
                "Site aerial %g m above ground (%.0f m ground level), receiver %g m." % (site["h"], g0, rx_h),
                "%g MHz, %g dBm, aerial gains %g and %g dBi, %g dB loss at each end." % (o["freq_mhz"], o["tx_dbm"], o["gain_a"], o["gain_b"], o["loss_db"]),
                "SF%d, %g kHz, noise figure %g dB: sensitivity %.1f dBm." % (o["sf"], o["bw_khz"], o["noise_figure"], sensitivity_dbm(o["sf"], o["bw_khz"], o["noise_figure"])),
                "Earth radius factor %.2f; 360 bearings, %.0f m steps." % (o["k"], dr)]}

# ---------------------------------------------------------------- site finding
def _polygon(shape):
    """(list of (lat, lon), area km2, None) from a polygon of 3-50 points or [[south, west], [north, east]]."""
    bad = (None, 0, "the area must be 3 to 50 [lat, lon] points, or [[south, west], [north, east]]")
    if not isinstance(shape, (list, tuple)) or not 2 <= len(shape) <= 50: return bad
    pts = []
    for p in shape:
        if not isinstance(p, (list, tuple)) or len(p) != 2: return bad
        lat, lon = _num(p[0], -80, 80), _num(p[1], -180, 180)
        if lat is None or lon is None: return bad
        pts.append((lat, lon))
    if len(pts) == 2:
        (s, w), (n, e) = pts
        if not (s < n and w < e): return bad
        pts = [(s, w), (s, e), (n, e), (n, w)]
    lats = [p[0] for p in pts]; lons = [p[1] for p in pts]
    ky = math.radians(1) * EARTH_M / 1000; kx = ky * math.cos(math.radians((min(lats) + max(lats)) / 2))
    if (max(lats) - min(lats)) * ky > MAX_SPAN_KM or (max(lons) - min(lons)) * kx > MAX_SPAN_KM:
        return None, 0, "the area must be no more than %g km across" % MAX_SPAN_KM
    area = abs(sum(pts[i - 1][1] * pts[i][0] - pts[i][1] * pts[i - 1][0] for i in range(len(pts)))) / 2 * kx * ky
    if area > MAX_AREA_KM2: return None, 0, "the area is over %g km2" % MAX_AREA_KM2
    if area < 0.01: return None, 0, "the area is too small"
    return pts, area, None

def _inside(lat, lon, pts):
    """Even-odd rule."""
    hit = False
    for i in range(len(pts)):
        (y1, x1), (y2, x2) = pts[i - 1], pts[i]
        if (y1 > lat) != (y2 > lat) and lon < x1 + (lat - y1) / (y2 - y1) * (x2 - x1): hit = not hit
    return hit

def _candidates(s, pts, area, most):
    """Peaks inside the polygon, most prominent first and spaced apart: (lat, lon, ground, height above surroundings)."""
    lats = [p[0] for p in pts]; lons = [p[1] for p in pts]
    south, north, west, east = min(lats), max(lats), min(lons), max(lons)
    ky = math.radians(1) * EARTH_M; kx = ky * math.cos(math.radians((south + north) / 2))
    step = max(60.0, math.sqrt((north - south) * ky * (east - west) * kx) / 130)
    ny = max(3, min(300, int((north - south) * ky / step) + 1)); nx = max(3, min(300, int((east - west) * kx / step) + 1))
    grid = {}
    for j in range(ny):
        lat = south + (north - south) * j / (ny - 1)
        for i in range(nx):
            lon = west + (east - west) * i / (nx - 1)
            if _inside(lat, lon, pts) or j in (0, ny - 1) or i in (0, nx - 1): grid[(i, j)] = (s.at(lat, lon), lat, lon)
    grid = {k: v for k, v in grid.items() if _inside(v[1], v[2], pts)}
    peaks, rest = [], []
    for (i, j), (g, lat, lon) in grid.items():
        around = sum(s.at(lat + 1000 * math.cos(a * math.pi / 4) / ky, lon + 1000 * math.sin(a * math.pi / 4) / kx) for a in range(8)) / 8
        top = all(grid.get((i + di, j + dj), (g,))[0] <= g for di in (-1, 0, 1) for dj in (-1, 0, 1))
        (peaks if top else rest).append((lat, lon, g, g - around))
    # prominence alone would favour a knoll in a valley, so absolute height counts too
    order = lambda c: c[2] + 2 * c[3]
    peaks.sort(key=order, reverse=True); rest.sort(key=order, reverse=True)
    sep = max(300.0, min(5000.0, math.sqrt(area) * 1000 / 8))
    chosen = []
    for c in peaks + rest:          # ordinary ground fills the list only where there are too few peaks
        if len(chosen) >= most: break
        if all(math.hypot((c[0] - q[0]) * ky, (c[1] - q[1]) * kx) >= sep for q in chosen): chosen.append(c)
    return chosen

def sites(terrain, area, opts=None, existing=None, want=5):
    """Best repeater positions in an area. opts["h"] is the new aerial's height; existing: [{"name","lat","lon","h"}]."""
    o, err = check_opts(opts)
    if err: return _fail(err)
    pts, km2, err = _polygon(area)
    if err: return _fail(err)
    if isinstance(want, bool) or not isinstance(want, int) or not 1 <= want <= 20: return _fail("want must be a whole number from 1 to 20")
    if existing is None: existing = []
    if not isinstance(existing, (list, tuple)) or len(existing) > 500: return _fail("existing must be a list of up to 500 repeaters")
    others = []
    for n, e in enumerate(existing):
        p, err = _point(e, "existing repeater %d" % (n + 1), default_h=10)
        if err: return _fail(err)
        name = e.get("name", "repeater %d" % (n + 1))
        if not isinstance(name, str) or len(name) > 80: return _fail("a repeater name is text of up to 80 characters")
        others.append((name, p))
    lats = [p[0] for p in pts]; lons = [p[1] for p in pts]
    mid = ((min(lats) + max(lats)) / 2, (min(lons) + max(lons)) / 2)
    others.sort(key=lambda r: _dist_bearing(mid[0], mid[1], r[1]["lat"], r[1]["lon"])[0])
    others = [r for r in others if _dist_bearing(mid[0], mid[1], r[1]["lat"], r[1]["lon"])[0] <= MAX_LINK_KM * 1000][:20]
    reach = 10000.0
    south = _box(min(lats), min(lons), reach); north = _box(max(lats), max(lons), reach)
    try:
        s = _Mosaic(terrain, 11 if max(north[2] - south[0], north[3] - south[1]) < 0.8 else 10, south[0], south[1], north[2], north[3])
        cands = _candidates(s, pts, km2, max(20, want * 3))
        found = _score(terrain, s, cands, others, o, reach)
    except TerrainError as e:
        return _fail(str(e))
    found.sort(key=lambda r: r["score"], reverse=True)
    return {"ok": True, "sites": found[:want]}

def _score(terrain, s, cands, others, o, reach):
    """Score each candidate by coarse coverage, height above its surroundings and links to existing repeaters."""
    paths, routes = [], {10: [], 9: []}
    for c in cands:
        row = []
        for name, p in others:
            metres, bearing = _dist_bearing(c[0], c[1], p["lat"], p["lon"])
            if not 10 <= metres <= MAX_LINK_KM * 1000: continue
            z = 10 if metres <= 100000 else 9; n = max(33, min(256, int(metres / 100) + 1))
            routes[z] += [_destination(c[0], c[1], bearing, metres * i / (n - 1)) for i in range(n)] + [(p["lat"], p["lon"])]
            row.append((name, p, metres, bearing, z, n))
        paths.append(row)
    samplers = {z: _Tiles(terrain, z, r) for z, r in routes.items() if r}
    sens = sensitivity_dbm(o["sf"], o["bw_khz"], o["noise_figure"])
    out = []
    for c, row in zip(cands, paths):
        lat, lon, ground, prom = c
        rows = _sweep(s, lat, lon, o["h"], o, reach, 2.0, 36, 60)[1]
        area = _served_km2(rows, reach, 0)
        links = []
        for name, p, metres, bearing, z, n in row:
            diff = _analyse(samplers[z], {"lat": lat, "lon": lon, "h": o["h"]}, p, o, metres, bearing, n)["diff"]
            margin = _budget(o) - fspl_db(metres / 1000, o["freq_mhz"]) - diff - sens
            links.append({"name": name, "margin_db": round(margin, 1), "verdict": _verdict(margin, diff)})
        links.sort(key=lambda k: k["margin_db"], reverse=True)
        cover = min(1.0, area / (math.pi * (reach / 1000) ** 2)); height = max(0.0, min(1.0, prom / 100))
        if others:
            best = max(0.0, min(1.0, (links[0]["margin_db"] + 5) / 25)) if links else 0.0
            score = 60 * cover + 15 * height + 25 * best
        else:
            score = 80 * cover + 20 * height
        good = [k["name"] for k in links if k["margin_db"] >= 0]
        why = "%s its surroundings and serves about %.0f km2 within %.0f km" % (
            "Stands %.0f m above" % prom if prom >= 5 else "Is about level with" if prom > -5 else "Sits %.0f m below" % -prom, area, reach / 1000)
        if others: why += ("; links to %s%s." % (good[0], " and %d more" % (len(good) - 1) if len(good) > 1 else "") if good else "; no link to an existing repeater.")
        else: why += "."
        out.append({"lat": round(lat, 6), "lon": round(lon, 6), "ground_m": round(ground), "score": round(score, 1),
                    "area_km2": round(area, 1), "links": links, "why": why})
    return out
