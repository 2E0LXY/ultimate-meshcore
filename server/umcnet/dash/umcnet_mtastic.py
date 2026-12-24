"""UMC Net Meshtastic: show a Meshtastic network beside the MeshCore one and, if asked, copy channel messages across.

The two radio systems cannot hear each other, so this reads a Meshtastic MQTT broker (ServiceEnvelope protobufs under
<root>/2/e/<channel>/<gateway>). Only broadcast channel traffic is kept; direct messages are dropped unread. Nothing connects
or transmits until the administrator switches it on. Python standard library only: the protobuf wire format and AES-CTR live
here. Field numbers are those of the published Meshtastic protocol."""
import base64, collections, hashlib, json, math, os, re, struct, threading

import umcnet_msgs as MSG

# ---------------------------------------------------------------- protobuf wire format
PB_MAX, PB_FIELDS = 4096, 256
TEXT, POSITION, NODEINFO, ROUTING, TELEMETRY, TRACEROUTE, NEIGHBORINFO = 1, 3, 4, 5, 67, 70, 71
PORTS = {TEXT: "text", POSITION: "position", NODEINFO: "nodeinfo", ROUTING: "routing", TELEMETRY: "telemetry", TRACEROUTE: "traceroute", NEIGHBORINFO: "neighborinfo"}
BROADCAST = 0xFFFFFFFF

def _uvarint(b, i):
    """(value, next index), or None when truncated or longer than 64 bits."""
    v = 0
    for shift in range(0, 70, 7):
        if i >= len(b): return None
        c = b[i]; i += 1; v |= (c & 127) << shift
        if not c & 128: return (v, i) if v < 1 << 64 else None
    return None

def pb_parse(buf):
    """{field number: (wire type, value)}, the last occurrence winning; None for anything malformed or oversized.
    Wire type 0 gives an int, 2 gives bytes, 1 and 5 give the 8 or 4 raw bytes."""
    if not isinstance(buf, (bytes, bytearray)) or len(buf) > PB_MAX: return None
    buf = bytes(buf); out, i, count = {}, 0, 0
    while i < len(buf):
        r = _uvarint(buf, i)
        if r is None: return None
        key, i = r; field, wt = key >> 3, key & 7; count += 1
        if not 0 < field < 1 << 29 or count > PB_FIELDS: return None
        if wt == 0:
            r = _uvarint(buf, i)
            if r is None: return None
            val, i = r
        else:
            if wt == 2:
                r = _uvarint(buf, i)
                if r is None: return None
                n, i = r
            elif wt in (1, 5): n = 8 if wt == 1 else 4
            else: return None
            if n > len(buf) - i: return None
            val = buf[i:i + n]; i += n
        out[field] = (wt, val)
    return out

def _get(m, field, wt, default=None):
    v = m.get(field)
    return v[1] if v and v[0] == wt else default

def pb_uint(m, f, default=None): return _get(m, f, 0, default)
def pb_bytes(m, f, default=None): return _get(m, f, 2, default)
def pb_fixed32(m, f, default=None):
    v = _get(m, f, 5); return default if v is None else struct.unpack("<I", v)[0]
def pb_fixed64(m, f, default=None):
    v = _get(m, f, 1); return default if v is None else struct.unpack("<Q", v)[0]
def pb_sfixed32(m, f, default=None):
    v = _get(m, f, 5); return default if v is None else struct.unpack("<i", v)[0]
def pb_float(m, f, default=None):
    """A finite float, else the default."""
    v = _get(m, f, 5)
    if v is None: return default
    x = struct.unpack("<f", v)[0]
    return x if math.isfinite(x) else default
def pb_int32(m, f, default=None):
    """int32 travels as a sign-extended varint."""
    v = _get(m, f, 0)
    if v is None: return default
    v &= 0xFFFFFFFF
    return v - (1 << 32) if v & 0x80000000 else v

def zigzag(n): return (n << 1) ^ (n >> 63)
def unzigzag(v): return (v >> 1) ^ -(v & 1)

def _varint(v):
    v &= (1 << 64) - 1; out = bytearray()
    while v > 127: out.append(v & 127 | 128); v >>= 7
    out.append(v); return bytes(out)

def w_varint(f, v): return _varint(f << 3) + _varint(v)
def w_bytes(f, b): return _varint(f << 3 | 2) + _varint(len(b)) + b
def w_fixed32(f, v): return _varint(f << 3 | 5) + struct.pack("<I", v & 0xFFFFFFFF)
def w_fixed64(f, v): return _varint(f << 3 | 1) + struct.pack("<Q", v & (1 << 64) - 1)
def w_sfixed32(f, v): return _varint(f << 3 | 5) + struct.pack("<i", v)
def w_float(f, v): return _varint(f << 3 | 5) + struct.pack("<f", v)

# ---------------------------------------------------------------- AES-CTR (FIPS 197, SP 800-38A), table driven, 128 or 256 bit
_S = bytes(MSG._SBOX)
def _tables():
    t0 = []
    for s in _S:
        d = MSG._xt(s); t0.append(d << 24 | s << 16 | s << 8 | d ^ s)
    rot = lambda t: [(x >> 8 | x << 24) & 0xFFFFFFFF for x in t]
    t1 = rot(t0); t2 = rot(t1)
    return t0, t1, t2, rot(t2)
_T0, _T1, _T2, _T3 = _tables()

class AesCtr:
    """One key, its round keys expanded once. Only encryption is needed: counter mode uses it both ways."""
    def __init__(self, key):
        if len(key) not in (16, 32): raise ValueError("an AES key is 16 or 32 bytes")
        nk = len(key) // 4; self.nr = nk + 6; w = list(struct.unpack(">%dI" % nk, key)); rc = 1
        sub = lambda x: _S[x >> 24] << 24 | _S[x >> 16 & 255] << 16 | _S[x >> 8 & 255] << 8 | _S[x & 255]
        for i in range(nk, 4 * (self.nr + 1)):
            t = w[i - 1]
            if i % nk == 0: t = sub((t << 8 | t >> 24) & 0xFFFFFFFF) ^ rc << 24; rc = MSG._xt(rc)
            elif nk == 8 and i % nk == 4: t = sub(t)
            w.append(w[i - nk] ^ t)
        self.rk = w

    def encrypt_block(self, block):
        rk = self.rk; T0, T1, T2, T3, S = _T0, _T1, _T2, _T3, _S
        a, b, c, d = struct.unpack(">4I", block)
        a ^= rk[0]; b ^= rk[1]; c ^= rk[2]; d ^= rk[3]
        for k in range(4, 4 * self.nr, 4):
            a, b, c, d = (T0[a >> 24] ^ T1[b >> 16 & 255] ^ T2[c >> 8 & 255] ^ T3[d & 255] ^ rk[k],
                          T0[b >> 24] ^ T1[c >> 16 & 255] ^ T2[d >> 8 & 255] ^ T3[a & 255] ^ rk[k + 1],
                          T0[c >> 24] ^ T1[d >> 16 & 255] ^ T2[a >> 8 & 255] ^ T3[b & 255] ^ rk[k + 2],
                          T0[d >> 24] ^ T1[a >> 16 & 255] ^ T2[b >> 8 & 255] ^ T3[c & 255] ^ rk[k + 3])
        k = 4 * self.nr
        f = lambda p, q, r, s, key: (S[p >> 24] << 24 | S[q >> 16 & 255] << 16 | S[r >> 8 & 255] << 8 | S[s & 255]) ^ key
        return struct.pack(">4I", f(a, b, c, d, rk[k]), f(b, c, d, a, rk[k + 1]), f(c, d, a, b, rk[k + 2]), f(d, a, b, c, rk[k + 3]))

    def crypt(self, counter, data):
        """Encrypt or decrypt: the 16 byte counter block counts up as one big-endian number."""
        if not data: return b""
        n = int.from_bytes(counter, "big"); stream = b"".join(self.encrypt_block(((n + i) % (1 << 128)).to_bytes(16, "big")) for i in range((len(data) + 15) // 16))
        return (int.from_bytes(data, "big") ^ int.from_bytes(stream[:len(data)], "big")).to_bytes(len(data), "big")

def nonce(packet_id, from_node): return struct.pack("<QI4x", packet_id, from_node)

DEFAULT_KEY = bytes.fromhex("d4f1bb3a20290759f0bcffabcf4e6901")

def _psk_bytes(psk):
    """The bytes of a base64 channel key (0, 1, 16 or 32 of them), or None."""
    if not isinstance(psk, str) or len(psk) > 64: return None
    try: raw = base64.b64decode(psk, validate=True)
    except ValueError: return None
    return raw if len(raw) in (0, 1, 16, 32) else None

def expand_psk(psk):
    """The AES key for a channel: b"" means no encryption, None means not a valid key."""
    raw = _psk_bytes(psk)
    if raw is None or len(raw) != 1: return raw
    return b"" if raw[0] == 0 else DEFAULT_KEY[:-1] + bytes([(DEFAULT_KEY[-1] + raw[0] - 1) & 255])

def _private(psk):
    raw = _psk_bytes(psk)
    return raw is not None and len(raw) >= 16

def channel_hash(name, key):
    h = 0
    for b in name.encode("utf-8") + key: h ^= b
    return h

# ---------------------------------------------------------------- settings
DIRS = ("both", "to_mc", "to_mt")
_HOST = re.compile(r"^(?:[A-Za-z0-9](?:[A-Za-z0-9.-]{0,251}[A-Za-z0-9.])?|[0-9A-Fa-f:]{2,39})\Z")
_ROOT = re.compile(r"^[A-Za-z0-9_-]+(?:/[A-Za-z0-9_-]+)*\Z")

def _plain(v, lo, hi):
    return isinstance(v, str) and lo <= len(v) <= hi and all(ch.isprintable() for ch in v)

def _int(v, lo, hi):
    return isinstance(v, int) and not isinstance(v, bool) and lo <= v <= hi

def _name_ok(v):
    """A channel name goes into a topic, so no separators, wildcards or spaces; the protocol allows 11 bytes."""
    return _plain(v, 1, 11) and len(v.encode("utf-8")) <= 11 and not any(ch in "/+#" or ch.isspace() for ch in v) and v != "PKI"

def _public_server(host):
    h = str(host).lower().rstrip(".")
    return h == "meshtastic.org" or h.endswith(".meshtastic.org")

def check_config(cfg):
    """(clean settings with every key, None) or (None, error text)."""
    bad = lambda t: (None, t)
    if not isinstance(cfg, dict): return bad("Meshtastic settings must be an object")
    out = {"enabled": cfg.get("enabled", False), "host": cfg.get("host", ""), "port": cfg.get("port", 1883), "tls": cfg.get("tls", False),
           "user": cfg.get("user", ""), "password": cfg.get("password", ""), "root": cfg.get("root", "msh/EU_868")}
    for k in ("enabled", "tls"):
        if not isinstance(out[k], bool): return bad("%s must be true or false" % k)
    if not isinstance(out["host"], str): return bad("the broker address must be text")
    out["host"] = out["host"].strip()
    if out["host"] and not _HOST.match(out["host"]): return bad("the broker address is a host name or IP address, without spaces or a port")
    if not _int(out["port"], 1, 65535): return bad("the port is a whole number from 1 to 65535")
    if not _plain(out["user"], 0, 64): return bad("the user name is up to 64 characters")
    if not _plain(out["password"], 0, 128): return bad("the password is up to 128 characters")
    root = out["root"].strip().rstrip("/") if isinstance(out["root"], str) else ""
    if len(root) > 64 or not _ROOT.match(root): return bad("the topic root is letters, digits, _ and - separated by /, for example msh/EU_868")
    out["root"] = root
    chans = cfg.get("channels", [])
    if not isinstance(chans, list) or len(chans) > 8: return bad("up to 8 channels")
    out["channels"] = []; names = set()
    for c in chans:
        if not isinstance(c, dict) or not _name_ok(c.get("name")): return bad("a channel name is 1 to 11 characters without spaces, /, + or #")
        psk = c.get("psk", "AQ==")
        if _psk_bytes(psk) is None: return bad("the key of channel %s must be base64 of 1, 16 or 32 bytes" % c["name"])
        if c["name"] in names: return bad("channel %s is listed twice" % c["name"])
        names.add(c["name"])
        # "no encryption" is kept in its visible form: the page shows an empty key as absent, which would mean the default key
        out["channels"].append({"name": c["name"], "psk": psk or "AA=="})
    b = cfg.get("bridge", {})
    if not isinstance(b, dict): return bad("bridge must be an object")
    br = {"enabled": b.get("enabled", False), "pairs": [], "node_id": b.get("node_id", 0), "gateway_confirmed": b.get("gateway_confirmed", False)}
    for k in ("enabled", "gateway_confirmed"):
        if not isinstance(br[k], bool): return bad("bridge %s must be true or false" % k)
    if not _int(br["node_id"], 0, BROADCAST - 1): return bad("the node number is a whole number below 4294967295")
    pairs = b.get("pairs", [])
    if not isinstance(pairs, list) or len(pairs) > 4: return bad("up to 4 bridge pairs")
    seen = set()
    for p in pairs:
        if not isinstance(p, dict) or not _name_ok(p.get("mt")) or not _plain(p.get("mc"), 0, 40) or p.get("dir", "both") not in DIRS:
            return bad("each bridge pair needs a Meshtastic channel, a MeshCore channel and a direction")
        if (p["mt"], p["mc"]) in seen: return bad("the same bridge pair is listed twice")
        seen.add((p["mt"], p["mc"])); br["pairs"].append({"mt": p["mt"], "mc": p["mc"], "dir": p.get("dir", "both")})
    out["bridge"] = br
    if out["enabled"] and not out["host"]: return bad("enter the broker address")
    if out["enabled"] and not out["channels"]: return bad("add at least one channel")
    if br["enabled"]:
        if not br["pairs"]: return bad("choose the channels to bridge")
        for p in br["pairs"]:
            if p["mt"] not in names: return bad("bridge channel %s is not in the channel list" % p["mt"])
            if not p["mc"]: return bad("choose the MeshCore channel to bridge")
        if any(p["dir"] != "to_mc" for p in br["pairs"]):
            if _public_server(out["host"]): return bad("sending to Meshtastic is not allowed through the public meshtastic.org broker")
            if not br["node_id"] or not br["gateway_confirmed"]: return bad("sending to Meshtastic needs a node number and the gateway confirmation")
    return out, None

def redact_config(cfg):
    """A copy for the browser: no password and no private channel key."""
    out = json.loads(json.dumps(cfg)) if isinstance(cfg, dict) else {}
    out["password_set"] = bool(out.get("password")); out["password"] = ""
    for c in out.get("channels") or []:
        raw = _psk_bytes(c.get("psk"))
        if raw is None or len(raw) > 1: c["psk"] = ""; c["psk_set"] = True
    return out

def merge_config(old, new):
    """What the page posted laid over the stored settings, keeping secrets it was never given. check_config validates the result."""
    if not isinstance(new, dict): return new
    old = old if isinstance(old, dict) else {}
    out = dict(old); out.update(new)
    if isinstance(old.get("bridge"), dict) and isinstance(new.get("bridge"), dict): out["bridge"] = dict(old["bridge"], **new["bridge"])
    if new.get("password") in (None, ""):
        same = out.get("host") == old.get("host") and out.get("port") == old.get("port")          # never hand a password to another server
        out["password"] = old.get("password", "") if same else ""
    out.pop("password_set", None)
    stored = {c["name"]: c["psk"] for c in old.get("channels") or [] if _private(c.get("psk"))}
    if isinstance(out.get("channels"), list):
        chans = []
        for c in out["channels"]:
            if isinstance(c, dict):
                c = {k: v for k, v in c.items() if k != "psk_set"}
                if isinstance(c.get("name"), str) and c["name"] in stored and c.get("psk") in (None, "", "AQ=="): c["psk"] = stored[c["name"]]
            chans.append(c)
        out["channels"] = chans
    return out

def topics(cfg): return ["%s/2/e/%s/#" % (cfg["root"], c["name"]) for c in cfg.get("channels", [])]

# ---------------------------------------------------------------- reading packets
def _clean(s, limit):
    """Text from the air: controls and direction overrides become spaces."""
    s = s.decode("utf-8", "replace") if isinstance(s, (bytes, bytearray)) else str(s or "")
    return "".join(ch if ch.isprintable() or ch == "\u200d" else " " for ch in s[:limit * 2]).strip()[:limit]

def decode_envelope(payload):
    """ServiceEnvelope -> dict with the MeshPacket's fields, or None."""
    env = pb_parse(payload)
    if env is None: return None
    mp = pb_parse(pb_bytes(env, 1))
    if mp is None: return None
    return {"channel_id": pb_bytes(env, 2, b"").decode("utf-8", "replace"), "gateway": _clean(pb_bytes(env, 3, b""), 16),
            "from": pb_fixed32(mp, 1, 0), "to": pb_fixed32(mp, 2, 0), "channel": pb_uint(mp, 3, 0), "decoded": pb_bytes(mp, 4), "encrypted": pb_bytes(mp, 5),
            "id": pb_fixed32(mp, 6, 0), "rx_time": pb_fixed32(mp, 7, 0), "rx_snr": pb_float(mp, 8), "rx_rssi": pb_int32(mp, 12),
            "hop_limit": pb_uint(mp, 9, 0), "hop_start": pb_uint(mp, 15, 0), "pki": bool(pb_uint(mp, 17, 0))}

def decode_data(buf):
    """Data -> dict, or None when it is not one (a wrong key gives noise)."""
    m = pb_parse(buf)
    if m is None or not pb_uint(m, 1): return None
    return {"portnum": pb_uint(m, 1), "payload": pb_bytes(m, 2, b""), "reply_id": pb_fixed32(m, 7, 0), "emoji": pb_fixed32(m, 8, 0), "bitfield": pb_uint(m, 9)}

_HW = {1: "TLORA_V2", 3: "TLORA_V2_1_1P6", 4: "TBEAM", 7: "T_ECHO", 9: "RAK4631", 10: "HELTEC_V2_1", 12: "LILYGO_TBEAM_S3_CORE", 16: "TLORA_T3_S3", 18: "NANO_G2_ULTRA", 25: "STATION_G1",
       31: "STATION_G2", 37: "PORTDUINO", 39: "DIY_V1", 43: "HELTEC_V3", 44: "HELTEC_WSL_V3", 47: "RPI_PICO", 48: "HELTEC_WIRELESS_TRACKER", 49: "HELTEC_WIRELESS_PAPER", 50: "T_DECK",
       51: "T_WATCH_S3", 69: "HELTEC_MESH_NODE_T114", 70: "SENSECAP_INDICATOR", 71: "TRACKER_T1000_E", 79: "RPI_PICO2", 81: "SEEED_XIAO_S3", 95: "SEEED_SOLAR_NODE", 99: "SEEED_WIO_TRACKER_L1",
       102: "T_DECK_PRO", 103: "T_LORA_PAGER", 110: "HELTEC_V4"}
_ROLES = ("CLIENT", "CLIENT_MUTE", "ROUTER", "ROUTER_CLIENT", "REPEATER", "TRACKER", "SENSOR", "TAK", "CLIENT_HIDDEN", "LOST_AND_FOUND", "TAK_TRACKER", "ROUTER_LATE", "CLIENT_BASE")

def _within(v, lo, hi): return v if v is not None and lo <= v <= hi else None

def node_fields(port, payload):
    """The mt_nodes columns a NODEINFO, POSITION or TELEMETRY payload gives; {} when unusable."""
    m = pb_parse(payload)
    if m is None: return {}
    out = {}
    if port == NODEINFO:
        hw, role = pb_uint(m, 5, 0), pb_uint(m, 7, 0)
        out = {"long": _clean(pb_bytes(m, 2, b""), 40) or None, "short": _clean(pb_bytes(m, 3, b""), 8) or None,
               "hw": _HW.get(hw, str(hw)) if 0 < hw < 10000 else None, "role": _ROLES[role] if role < len(_ROLES) else str(role)[:6]}
    elif port == POSITION:
        lat, lon = pb_sfixed32(m, 1), pb_sfixed32(m, 2)
        if lat is not None and lon is not None and (lat or lon) and abs(lat) <= 900000000 and abs(lon) <= 1800000000:
            out = {"lat": lat / 1e7, "lon": lon / 1e7, "alt": _within(pb_int32(m, 3), -1000, 100000)}
    elif port == TELEMETRY:
        d, e = pb_parse(pb_bytes(m, 2)), pb_parse(pb_bytes(m, 3))
        if d is not None:
            out.update(battery=_within(pb_uint(d, 1), 0, 101), voltage=_within(pb_float(d, 2), 0, 100), chan_util=_within(pb_float(d, 3), 0, 100), air_util=_within(pb_float(d, 4), 0, 100))
        if e is not None:
            out.update(temp=_within(pb_float(e, 1), -100, 150), humidity=_within(pb_float(e, 2), 0, 100), pressure=_within(pb_float(e, 3), 100, 1200))
    return {k: v for k, v in out.items() if v is not None}

NODE_COLS = ("num", "id", "long", "short", "hw", "role", "lat", "lon", "alt", "battery", "voltage", "chan_util", "air_util", "temp", "humidity", "pressure", "last", "snr", "hops", "via")
MSG_COLS = ("id", "ts", "chan", "from", "to", "text", "hops", "snr", "gateway")

class Mtastic:
    """What has been heard on the Meshtastic broker, kept in the dashboard's database."""
    MAX_NODES, MAX_MSGS, KEEP, PER_MINUTE, PRUNE_EVERY, SEEN_MAX = 5000, 20000, 30 * 86400, 1200, 50, 20000

    def __init__(self, db, lock, clock):
        self.db, self.lock, self.clock = db, lock, clock
        self.chans, self.root = {}, None
        self.seen = collections.OrderedDict()                       # (from, packet id) -> when: copies from other gateways
        self.window = [0.0, 0]; self.added = 0; self.pruned = 0.0
        self.count = dict.fromkeys(("packets", "skipped", "duplicate", "bad", "undecrypted", "direct", "opted_out"), 0)
        self.types = collections.Counter()

    def init(self):
        with self.lock:
            self.db.execute('CREATE TABLE IF NOT EXISTS mt_nodes(num INTEGER PRIMARY KEY, id TEXT, long TEXT, short TEXT, hw TEXT, role TEXT, lat REAL, lon REAL, alt INTEGER, battery INTEGER,'
                            ' voltage REAL, chan_util REAL, air_util REAL, temp REAL, humidity REAL, pressure REAL, last INTEGER, snr REAL, hops INTEGER, via TEXT)')
            self.db.execute('CREATE TABLE IF NOT EXISTS mt_msgs(id INTEGER PRIMARY KEY AUTOINCREMENT, ts INTEGER, chan TEXT, "from" INTEGER, "to" INTEGER, text TEXT, hops INTEGER, snr REAL, gateway TEXT,'
                            ' pid INTEGER, UNIQUE("from", pid))')
            self.db.execute("CREATE INDEX IF NOT EXISTS mt_nodes_last ON mt_nodes(last)")
            self.db.execute("CREATE INDEX IF NOT EXISTS mt_msgs_ts ON mt_msgs(ts)")
            self.prune(self.clock())

    def configure(self, cfg):
        """Take the channel keys and topic root of clean settings."""
        chans = {}
        for c in cfg.get("channels", []):
            key = expand_psk(c.get("psk"))
            if key is not None: chans[c["name"]] = (AesCtr(key) if key else None, channel_hash(c["name"], key), _private(c.get("psk")))
        with self.lock: self.chans, self.root = chans, cfg.get("root")

    def prune(self, now):
        """Apply the age and size limits."""
        with self.lock:
            self.db.execute("DELETE FROM mt_msgs WHERE ts<?", (int(now - self.KEEP),))
            self.db.execute("DELETE FROM mt_nodes WHERE last<?", (int(now - self.KEEP),))
            self.db.execute("DELETE FROM mt_msgs WHERE id IN (SELECT id FROM mt_msgs ORDER BY id DESC LIMIT -1 OFFSET ?)", (self.MAX_MSGS,))
            self.db.execute("DELETE FROM mt_nodes WHERE num IN (SELECT num FROM mt_nodes ORDER BY last DESC LIMIT -1 OFFSET ?)", (self.MAX_NODES,))
            self.added = 0; self.pruned = now

    def _bump(self, key):
        with self.lock: self.count[key] += 1

    def on_publish(self, topic, payload, retained=False, now=None):
        """One message from the broker. An event dict for a channel text not seen before, else None."""
        now = self.clock() if now is None else now
        with self.lock: chans, root = self.chans, self.root
        if not root or not isinstance(topic, str) or not topic.startswith(root + "/2/e/"): return None
        with self.lock:                                             # before any decoding: a flood must cost little
            if not 0 <= now - self.window[0] < 60: self.window = [now, 0]
            if self.window[1] >= self.PER_MINUTE: self.count["skipped"] += 1; return None
            self.window[1] += 1; self.count["packets"] += 1
        p = decode_envelope(payload)
        if p is None or not p["id"] or not 0 < p["from"] < BROADCAST: self._bump("bad"); return None
        name = p["channel_id"] or topic[len(root) + 5:].split("/")[0]
        if p["pki"] or name == "PKI": self._bump("direct"); return None
        if name not in chans: self._bump("undecrypted"); return None
        key = (p["from"], p["id"])
        with self.lock:
            if now - self.seen.get(key, -1e18) < 3600: self.count["duplicate"] += 1; return None
        if p["to"] != BROADCAST: self._bump("direct"); return None
        cipher, chash, private = chans[name]; clear = False
        if p["encrypted"] is not None:
            if p["channel"] != chash or len(p["encrypted"]) > 512: self._bump("undecrypted"); return None
            data = decode_data(cipher.crypt(nonce(p["id"], p["from"]), p["encrypted"]) if cipher else p["encrypted"])
            clear = cipher is None
        else: data = decode_data(p["decoded"]); clear = True
        if data is None: self._bump("undecrypted"); return None
        hops = p["hop_start"] - p["hop_limit"] if 0 < p["hop_start"] <= 7 and p["hop_limit"] <= p["hop_start"] else None
        snr = p["rx_snr"] if p["rx_snr"] is not None and -50 <= p["rx_snr"] <= 50 else None
        with self.lock:
            if key in self.seen and now - self.seen[key] < 3600: self.count["duplicate"] += 1; return None
            self.seen[key] = now; self.seen.move_to_end(key)
            while len(self.seen) > self.SEEN_MAX: self.seen.popitem(last=False)
            port = data["portnum"]; self.types[PORTS.get(port, "other")] += 1
            fields = node_fields(port, data["payload"]) if port in (NODEINFO, POSITION, TELEMETRY) else {}
            self._node(p["from"], fields, now, snr, hops, p["gateway"])
            ev = self._text(p, data, name, now, hops, snr) if port == TEXT else None
            if self.added >= self.PRUNE_EVERY or now - self.pruned > 600: self.prune(now)
        if ev is None or retained: return None
        ev["clear"] = clear and private                             # unencrypted on a private channel: anyone could have written it
        return ev

    def _node(self, num, fields, now, snr, hops, gateway):
        if not self.db.execute("SELECT 1 FROM mt_nodes WHERE num=?", (num,)).fetchone():
            self.db.execute("INSERT INTO mt_nodes(num,id,last) VALUES(?,?,?)", (num, "!%08x" % num, int(now))); self.added += 1
        vals = dict(fields, last=int(now), via=gateway)
        if hops is not None: vals["hops"] = hops; vals["snr"] = snr if hops == 0 else None          # a relayed packet's SNR is the relay's
        self.db.execute("UPDATE mt_nodes SET %s WHERE num=?" % ",".join('"%s"=?' % k for k in vals), list(vals.values()) + [num])

    def _text(self, p, data, chan, now, hops, snr):
        """Store a broadcast text, unless its sender said it must not go to MQTT."""
        if data["bitfield"] is not None and not data["bitfield"] & 1: self.count["opted_out"] += 1; return None
        text = data["payload"].decode("utf-8", "replace").replace("\x00", "")[:512].strip()
        if not text: return None
        rx = p["rx_time"]; ts = int(rx) if rx and abs(now - rx) <= 600 else int(now)
        cur = self.db.execute('INSERT OR IGNORE INTO mt_msgs(ts,chan,"from","to",text,hops,snr,gateway,pid) VALUES(?,?,?,?,?,?,?,?,?)', (ts, chan, p["from"], p["to"], text, hops, snr, p["gateway"], p["id"]))
        if not cur.rowcount: self.count["duplicate"] += 1; return None
        self.added += 1
        n = self.db.execute("SELECT short, long FROM mt_nodes WHERE num=?", (p["from"],)).fetchone() or (None, None)
        return {"chan": chan, "from": p["from"], "to": p["to"], "id": p["id"], "text": text, "ts": ts, "hops": hops, "snr": snr, "gateway": p["gateway"],
                "short": n[0], "long": n[1], "reply_id": data["reply_id"], "emoji": bool(data["emoji"])}

    def nodes(self, limit=1000):
        """Nodes heard in the kept period, the latest first."""
        limit = limit if _int(limit, 0, self.MAX_NODES) else self.MAX_NODES
        with self.lock: rows = self.db.execute("SELECT %s FROM mt_nodes WHERE last>=? ORDER BY last DESC, num LIMIT ?" % ",".join('"%s"' % c for c in NODE_COLS), (int(self.clock() - self.KEEP), limit)).fetchall()
        return [dict(zip(NODE_COLS, r)) for r in rows]

    def messages(self, chan=None, limit=100, before=None):
        """Channel texts, newest first; before is the id of the oldest one already held."""
        limit = limit if _int(limit, 0, 1000) else 100
        where, args = ["ts>=?"], [int(self.clock() - self.KEEP)]
        if isinstance(chan, str) and chan: where.append("chan=?"); args.append(chan[:40])
        if _int(before, 1, 2 ** 62): where.append("id<?"); args.append(before)
        with self.lock: rows = self.db.execute("SELECT %s FROM mt_msgs WHERE %s ORDER BY id DESC LIMIT ?" % (",".join('"%s"' % c for c in MSG_COLS), " AND ".join(where)), args + [limit]).fetchall()
        return [dict(zip(MSG_COLS, r)) for r in rows]

    def stats(self):
        with self.lock:
            out = dict(self.count, types=dict(self.types))
            out["nodes"] = self.db.execute("SELECT COUNT(*) FROM mt_nodes").fetchone()[0]
            out["messages"] = self.db.execute("SELECT COUNT(*) FROM mt_msgs").fetchone()[0]
        return out

# ---------------------------------------------------------------- the bridge
MARK = re.compile(r"\[(?:MT|MC) [^\]]{0,40}\]", re.I)

def cut(text, limit):
    """At most limit bytes of UTF-8, never part of a character."""
    return text.encode("utf-8")[:limit].decode("utf-8", "ignore")

def build_text_envelope(root, channel, psk, node_id, text, packet_id=None, hop_limit=3):
    """(topic, ServiceEnvelope bytes) that a gateway with downlink on will transmit, or None for unusable input."""
    key = expand_psk(psk)
    if key is None or not _name_ok(channel) or not isinstance(root, str) or not _ROOT.match(root) or not _int(node_id, 1, BROADCAST - 1) or not isinstance(text, str) or not text: return None
    if packet_id is None: packet_id = int.from_bytes(os.urandom(4), "little") or 1
    if not _int(packet_id, 1, BROADCAST) or not _int(hop_limit, 0, 7): return None
    data = w_varint(1, TEXT) + w_bytes(2, cut(text, 200).encode("utf-8")) + w_varint(9, 1)         # bitfield: OK to MQTT
    if key: data = AesCtr(key).crypt(nonce(packet_id, node_id), data)
    packet = (w_fixed32(1, node_id) + w_fixed32(2, BROADCAST) + w_varint(3, channel_hash(channel, key)) + w_bytes(5, data)
              + w_fixed32(6, packet_id) + w_varint(9, hop_limit) + w_varint(15, hop_limit))
    gateway = "!%08x" % node_id
    return "%s/2/e/%s/%s" % (root, channel, gateway), w_bytes(1, packet) + w_bytes(2, channel.encode("utf-8")) + w_bytes(3, gateway.encode())

class Bridge:
    """Copies new channel texts between the two networks, with guards against loops and floods."""
    PER_HOUR = {"to_mc": 10, "to_mt": 30}
    LIVE, REMEMBER = 120, 600

    def __init__(self, cfg, send_mc, publish_mt, clock):
        self.send_mc, self.publish_mt, self.clock = send_mc, publish_mt, clock
        b = cfg.get("bridge") or {}
        self.on = b.get("enabled") is True
        self.pairs = list(b.get("pairs") or [])
        self.node_id = b.get("node_id") or 0
        self.may_send = bool(self.node_id) and b.get("gateway_confirmed") is True and not _public_server(cfg.get("host", ""))
        self.root = cfg.get("root")
        self.keys = {c["name"]: c.get("psk") for c in cfg.get("channels", [])}
        self.lock = threading.Lock()
        self.sent = {"to_mc": collections.deque(), "to_mt": collections.deque()}
        self.hashes = {}

    @staticmethod
    def _hash(text): return hashlib.sha256(" ".join(text.split()).casefold().encode("utf-8", "replace")).digest()

    def _usable(self, text, ts, now):
        """The text on one line, or None when it must not be bridged."""
        if not isinstance(text, str) or isinstance(ts, bool) or not isinstance(ts, (int, float)) or not -600 <= now - ts < self.LIVE: return None
        text = " ".join(_clean(text, 512).split())
        if not text or MARK.search(text): return None
        with self.lock:
            if now - self.hashes.get(self._hash(text), -1e18) < self.REMEMBER: return None
        return text

    def _reserve(self, way, texts, now):
        """Take a place under the hourly cap and remember the texts, before sending: the sender may call back at once."""
        with self.lock:
            q = self.sent[way]
            while q and now - q[0] >= 3600: q.popleft()
            if len(q) >= self.PER_HOUR[way]: return False
            q.append(now)
            for h in [h for h, t in self.hashes.items() if now - t >= self.REMEMBER]: del self.hashes[h]
            for t in texts: self.hashes[self._hash(t)] = now
        return True

    def from_mt(self, event):
        """A new Meshtastic channel text (from on_publish). Returns how many copies went to MeshCore."""
        if not self.on or not isinstance(event, dict) or event.get("emoji") or event.get("clear") or event.get("to", BROADCAST) != BROADCAST: return 0
        num = event.get("from")
        if not _int(num, 1, BROADCAST - 1) or num == self.node_id: return 0
        now = self.clock(); text = self._usable(event.get("text"), event.get("ts"), now)
        targets = [p["mc"] for p in self.pairs if p["mt"] == event.get("chan") and p["dir"] in ("both", "to_mc")]
        if text is None or not targets: return 0
        who = " ".join(_clean(event.get("short"), 8).replace("]", "").split()) or "%04x" % (num & 0xFFFF)
        out = cut("[MT %s] %s" % (who, text), 130).rstrip(); done = 0
        for chan in targets:
            if not self._reserve("to_mc", (text, out), now): break
            done += 1 if (self.send_mc(chan, out) or {}).get("ok") else 0
        return done

    def from_mc(self, msg):
        """A new MeshCore channel message. Returns how many copies went to Meshtastic."""
        if not self.on or not self.may_send or not isinstance(msg, dict): return 0
        now = self.clock(); text = self._usable(msg.get("text"), msg.get("ts"), now)
        targets = [p["mt"] for p in self.pairs if p["mc"] == msg.get("chan") and p["dir"] in ("both", "to_mt")]
        if text is None or not targets: return 0
        who = " ".join(_clean(msg.get("sender"), 24).replace("]", "").split()) or "?"
        out = cut("[MC %s] %s" % (who, text), 200).rstrip(); done = 0
        for chan in targets:
            env = build_text_envelope(self.root, chan, self.keys.get(chan), self.node_id, out)
            if env is None: continue
            if not self._reserve("to_mt", (text, out), now): break
            done += 1 if (self.publish_mt(*env) or {}).get("ok") else 0
        return done
