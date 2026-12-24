"""Tests for umcnet_mtastic: offline, deterministic. Protobuf bytes are built by hand; crypto is checked against FIPS 197 and SP 800-38A."""
import base64, random, sqlite3, threading, unittest

import umcnet_mtastic as MT

NOW = 1_800_000_000
PRIV = base64.b64encode(bytes(range(32))).decode()
PRIV16 = base64.b64encode(bytes(range(16))).decode()
H = bytes.fromhex

def cfg(**kw):
    c = {"enabled": True, "host": "broker.example", "channels": [{"name": "LongFast", "psk": "AQ=="}, {"name": "Priv", "psk": PRIV}]}
    c.update(kw); clean, err = MT.check_config(c)
    assert err is None, err
    return clean

def bridge_cfg(direction="both", **kw):
    return cfg(bridge={"enabled": True, "pairs": [{"mt": "LongFast", "mc": "Public", "dir": direction}], "node_id": 0x0A0B0C0D, "gateway_confirmed": True}, **kw)

def data(port=1, payload=b"hello", bitfield=None, extra=b""):
    return MT.w_varint(1, port) + MT.w_bytes(2, payload) + (MT.w_varint(9, bitfield) if bitfield is not None else b"") + extra

def env(body, frm=0x11223344, pid=7, to=0xFFFFFFFF, chan="LongFast", psk="AQ==", plain=False, rx_time=0, gw="!aabbccdd", hop=(3, 3), extra=b"", chash=None):
    key = MT.expand_psk(psk)
    mp = MT.w_fixed32(1, frm) + MT.w_fixed32(2, to) + MT.w_varint(3, MT.channel_hash(chan, key) if chash is None else chash)
    mp += MT.w_bytes(4, body) if plain else MT.w_bytes(5, MT.AesCtr(key).crypt(MT.nonce(pid, frm), body) if key else body)
    mp += MT.w_fixed32(6, pid) + (MT.w_fixed32(7, rx_time) if rx_time else b"") + MT.w_varint(9, hop[0]) + MT.w_varint(15, hop[1]) + extra
    return "msh/EU_868/2/e/%s/%s" % (chan, gw), MT.w_bytes(1, mp) + MT.w_bytes(2, chan.encode()) + MT.w_bytes(3, gw.encode())

def store(c=None):
    m = MT.Mtastic(sqlite3.connect(":memory:", isolation_level=None), threading.RLock(), lambda: NOW)
    m.init(); m.configure(c or cfg()); return m

def put(m, *a, retained=False, now=NOW, **kw):
    return m.on_publish(*env(*a, **kw), retained, now)


class Wire(unittest.TestCase):
    def test_known_encodings(self):
        self.assertEqual(H("089601"), MT.w_varint(1, 150))                                   # the protobuf documentation's example
        self.assertEqual(H("120774657374696e67"), MT.w_bytes(2, b"testing"))
        self.assertEqual([0, 1, 2, 3, 4294967294], [MT.zigzag(n) for n in (0, -1, 1, -2, 2147483647)])
        for n in (0, 5, -5, 2 ** 40, -2 ** 40): self.assertEqual(n, MT.unzigzag(MT.zigzag(n)))

    def test_field_types(self):
        m = MT.pb_parse(MT.w_fixed32(1, 9) + MT.w_fixed64(2, 2 ** 40) + MT.w_sfixed32(3, -515) + MT.w_float(4, -7.5) + MT.w_varint(5, -90) + MT.w_float(6, float("nan")))
        self.assertEqual((9, 2 ** 40, -515, -7.5, -90, None), (MT.pb_fixed32(m, 1), MT.pb_fixed64(m, 2), MT.pb_sfixed32(m, 3), MT.pb_float(m, 4), MT.pb_int32(m, 5), MT.pb_float(m, 6)))
        self.assertIsNone(MT.pb_bytes(m, 1))                                                 # wrong wire type reads as absent

    def test_garbage(self):
        for bad in (b"\x08", b"\x08" + b"\xff" * 10, b"\x12\x05ab", b"\x00\x01", b"\x0b", b"\x0d\x00", None, "text", b"\x08\x01" * 300, b"x" * 5000):
            self.assertIsNone(MT.pb_parse(bad), bad)

    def test_fuzz(self):
        r = random.Random(1234); m = store(); good = env(data())[1]
        for i in range(3000):
            if i % 2: b = bytes(r.getrandbits(8) for _ in range(r.randrange(0, 120)))
            else:
                b = bytearray(good)
                for _ in range(r.randrange(1, 6)): b[r.randrange(len(b))] = r.getrandbits(8)
                b = bytes(b[:r.randrange(1, len(b) + 1)])
            MT.pb_parse(b); MT.decode_data(b)
            m.on_publish("msh/EU_868/2/e/LongFast/!1", b, False, NOW + i)
            m.on_publish(*env(b, pid=i + 1, plain=True), False, NOW + i)
            for port in (3, 4, 67): MT.node_fields(port, b)
        m.nodes(), m.messages(), m.stats()


class Crypto(unittest.TestCase):
    PT = H("6bc1bee22e409f96e93d7e117393172aae2d8a571e03ac9c9eb76fac45af8e5130c81c46a35ce411e5fbc1191a0a52eff69f2445df4f9b17ad2b417be66c3710")
    CTR = H("f0f1f2f3f4f5f6f7f8f9fafbfcfdfeff")

    def test_fips197(self):
        pt = H("00112233445566778899aabbccddeeff")
        self.assertEqual(H("69c4e0d86a7b0430d8cdb78070b4c55a"), MT.AesCtr(bytes(range(16))).encrypt_block(pt))
        self.assertEqual(H("8ea2b7ca516745bfeafc49904b496089"), MT.AesCtr(bytes(range(32))).encrypt_block(pt))

    def test_sp800_38a_ctr(self):
        for key, ct in (("2b7e151628aed2a6abf7158809cf4f3c", "874d6191b620e3261bef6864990db6ce9806f66b7970fdff8617187bb9fffdff5ae4df3edbd5d35e5b4f09020db03eab1e031dda2fbe03d1792170a0f3009cee"),
                        ("603deb1015ca71be2b73aef0857d77811f352c073b6108d72d9810a30914dff4", "601ec313775789a5b7a7f504bbf3d228f443e3ca4d62b59aca84e990cacaf5c52b0930daa23de94ce87017ba2d84988ddfc9c58db67aada613c2dd08457941a6")):
            a = MT.AesCtr(H(key))
            self.assertEqual(H(ct), a.crypt(self.CTR, self.PT)); self.assertEqual(self.PT[:23], a.crypt(self.CTR, H(ct)[:23]))
        with self.assertRaises(ValueError): MT.AesCtr(bytes(24))

    def test_keys_hash_nonce(self):
        self.assertEqual(MT.DEFAULT_KEY, MT.expand_psk("AQ=="))
        self.assertEqual(MT.DEFAULT_KEY[:-1] + b"\x02", MT.expand_psk("Ag=="))
        self.assertEqual((b"", b""), (MT.expand_psk("AA=="), MT.expand_psk("")))
        self.assertEqual(bytes(range(32)), MT.expand_psk(PRIV))
        for bad in ("AQI=", "!!", None, 5): self.assertIsNone(MT.expand_psk(bad))
        self.assertEqual(8, MT.channel_hash("LongFast", MT.DEFAULT_KEY))                     # the value radios show for the default channel
        self.assertEqual(H("04030201000000000d0c0b0a00000000"), MT.nonce(0x01020304, 0x0A0B0C0D))


class Config(unittest.TestCase):
    def test_defaults(self):
        self.assertEqual({"enabled": False, "host": "", "port": 1883, "tls": False, "user": "", "password": "", "root": "msh/EU_868", "channels": [],
                          "bridge": {"enabled": False, "pairs": [], "node_id": 0, "gateway_confirmed": False}}, MT.check_config({})[0])

    def test_refusals(self):
        base = {"enabled": True, "host": "h.example", "channels": [{"name": "A"}]}
        pair = {"mt": "A", "mc": "Public", "dir": "both"}
        br = {"enabled": True, "pairs": [pair], "node_id": 5, "gateway_confirmed": True}
        self.assertIsNone(MT.check_config(dict(base, bridge=br))[1])
        for bad in ({"host": ""}, {"host": "a b"}, {"host": "h\nx"}, {"channels": []}, {"port": True}, {"port": 70000}, {"enabled": 1}, {"tls": "no"},
                    {"root": "msh/#"}, {"root": "msh/+/x"}, {"root": "/msh"}, {"root": 3}, {"channels": [{"name": "a/b"}]}, {"channels": [{"name": "A", "psk": "AQI="}]},
                    {"channels": [{"name": "c%d" % i} for i in range(9)]}, {"channels": [{"name": "A"}, {"name": "A"}]}, {"password": 1},
                    {"bridge": dict(br, node_id=0)}, {"bridge": dict(br, node_id=True)}, {"bridge": dict(br, gateway_confirmed=False)}, {"bridge": dict(br, pairs=[])},
                    {"bridge": dict(br, pairs=[dict(pair, mt="B")])}, {"bridge": dict(br, pairs=[dict(pair, dir="up")])}, {"bridge": dict(br, pairs=[pair] * 5)},
                    {"host": "mqtt.meshtastic.org", "bridge": br}, {"host": "MeshTastic.org.", "bridge": br}):
            clean, err = MT.check_config(dict(base, **bad))
            self.assertIsNone(clean, bad); self.assertTrue(err)
        self.assertIsNotNone(MT.check_config("x")[1])
        to_mc = dict(br, node_id=0, gateway_confirmed=False, pairs=[dict(pair, dir="to_mc")])
        self.assertIsNone(MT.check_config(dict(base, host="mqtt.meshtastic.org", bridge=to_mc))[1])

    def test_redact_and_merge(self):
        old = cfg(user="u", password="secret", channels=[{"name": "LongFast", "psk": "AQ=="}, {"name": "Priv", "psk": PRIV}, {"name": "Open", "psk": ""}])
        red = MT.redact_config(old)
        self.assertNotIn("secret", str(red)); self.assertNotIn(PRIV, str(red))
        self.assertTrue(red["password_set"]); self.assertEqual({"name": "Priv", "psk": "", "psk_set": True}, red["channels"][1])
        self.assertEqual(["AQ==", "AA=="], [red["channels"][0]["psk"], red["channels"][2]["psk"]])
        self.assertEqual("secret", old["password"])                                          # the stored copy is untouched
        for posted in ("AQ==", ""):
            new = dict(red, channels=[{"name": "Priv", "psk": posted}])
            clean = MT.check_config(MT.merge_config(old, new))[0]
            self.assertEqual((PRIV, "secret"), (clean["channels"][0]["psk"], clean["password"]))
        self.assertEqual(old, MT.check_config(MT.merge_config(old, red))[0])
        self.assertEqual(PRIV16, MT.merge_config(old, {"channels": [{"name": "Priv", "psk": PRIV16}]})["channels"][0]["psk"])
        for moved in ({"host": "evil.example"}, {"port": 8883}): self.assertEqual("", MT.merge_config(old, moved)["password"])
        self.assertEqual("new", MT.merge_config(old, {"host": "b.example", "password": "new"})["password"])
        self.assertIsNotNone(MT.check_config(MT.merge_config(old, {"channels": "x"}))[1])
        self.assertIsNotNone(MT.check_config(MT.merge_config(old, {"channels": [{"name": []}]}))[1])

    def test_topics(self):
        self.assertEqual(["msh/EU_868/2/e/LongFast/#", "msh/EU_868/2/e/Priv/#"], MT.topics(cfg()))


class Store(unittest.TestCase):
    def test_text_and_dedupe(self):
        m = store(); ev = put(m, data(), rx_time=NOW - 30, hop=(2, 3))
        self.assertEqual(("hello", "LongFast", 0x11223344, NOW - 30, 1), (ev["text"], ev["chan"], ev["from"], ev["ts"], ev["hops"]))
        self.assertIsNone(put(m, data(), gw="!00000002"))
        self.assertEqual(1, len(m.messages())); self.assertEqual(1, m.stats()["duplicate"])
        m.seen.clear(); self.assertIsNone(put(m, data()))                                    # the table still refuses it
        self.assertEqual(1, len(m.messages()))

    def test_private_channel_and_wrong_key(self):
        m = store(); self.assertEqual("s", put(m, data(payload=b"s"), chan="Priv", psk=PRIV)["text"])
        self.assertIsNone(put(m, data(), pid=8, chan="Priv", psk=PRIV16))
        self.assertIsNone(put(m, data(), pid=9, chan="Other"))
        self.assertIsNone(m.on_publish("other/2/e/LongFast/!1", env(data(), pid=10)[1], False, NOW))
        self.assertEqual(1, len(m.messages()))
        self.assertTrue(put(m, data(), pid=11, chan="Priv", psk=PRIV, plain=True)["clear"])
        self.assertFalse(put(m, data(), pid=12, plain=True)["clear"])

    def test_direct_never_kept(self):
        m = store()
        self.assertIsNone(put(m, data(), to=5)); self.assertIsNone(put(m, data(), pid=8, extra=MT.w_varint(17, 1)))
        self.assertEqual([], m.messages()); self.assertEqual([], m.nodes()); self.assertEqual(2, m.stats()["direct"])

    def test_opt_out_retained_clock(self):
        m = store()
        self.assertIsNone(put(m, data(bitfield=0))); self.assertIsNone(put(m, data(bitfield=2), pid=8)); self.assertEqual([], m.messages())
        self.assertIsNotNone(put(m, data(bitfield=1), pid=9))
        self.assertIsNone(put(m, data(), pid=10, retained=True)); self.assertEqual(2, len(m.messages()))
        for pid, rx in ((11, 0), (12, NOW - 5000), (13, NOW + 5000)): self.assertEqual(NOW, put(m, data(), pid=pid, rx_time=rx)["ts"])

    def test_node_details(self):
        m = store()
        user = MT.w_bytes(1, b"!11223344") + MT.w_bytes(2, b"Hill\x07 top") + MT.w_bytes(3, b"HILL") + MT.w_varint(5, 43) + MT.w_varint(7, 2)
        pos = MT.w_sfixed32(1, 536833000) + MT.w_sfixed32(2, -15000000) + MT.w_varint(3, 120)
        dev = MT.w_bytes(2, MT.w_varint(1, 88) + MT.w_float(2, 4.0) + MT.w_float(3, 12.5) + MT.w_float(4, 1.5))
        envm = MT.w_bytes(3, MT.w_float(1, 21.5) + MT.w_float(2, 40.0) + MT.w_float(3, 1013.0))
        for pid, (port, body) in enumerate(((4, user), (3, pos), (67, dev), (67, envm), (5, b""), (70, b""), (71, b"")), 1):
            put(m, data(port, body), pid=pid, hop=(3, 3), extra=MT.w_float(8, 6.25))
        n = m.nodes()[0]
        self.assertEqual(("!11223344", "Hill  top", "HILL", "HELTEC_V3", "ROUTER"), (n["id"], n["long"], n["short"], n["hw"], n["role"]))
        self.assertAlmostEqual(53.6833, n["lat"]); self.assertAlmostEqual(-1.5, n["lon"])
        self.assertEqual((120, 88, 4.0, 12.5, 1.5, 21.5, 40.0, 1013.0, 6.25, 0, "!aabbccdd"), tuple(n[k] for k in ("alt", "battery", "voltage", "chan_util", "air_util", "temp", "humidity", "pressure", "snr", "hops", "via")))
        self.assertEqual({"nodeinfo": 1, "position": 1, "telemetry": 2, "routing": 1, "traceroute": 1, "neighborinfo": 1}, m.stats()["types"])
        self.assertEqual({}, MT.node_fields(3, MT.w_sfixed32(1, 0) + MT.w_sfixed32(2, 0)))

    def test_caps(self):
        m = store(); m.MAX_NODES, m.MAX_MSGS, m.PRUNE_EVERY = 5, 3, 1
        for i in range(1, 11): put(m, data(payload=b"%d" % i), frm=i, pid=i, now=NOW - 20 + i)
        self.assertEqual([10, 9, 8, 7, 6], [n["num"] for n in m.nodes()]); self.assertEqual(["10", "9", "8"], [x["text"] for x in m.messages()])
        first = m.messages(limit=1)[0]
        self.assertEqual(["9"], [x["text"] for x in m.messages("LongFast", 1, first["id"])]); self.assertEqual([], m.messages("Priv"))
        m.prune(NOW + 31 * 86400); self.assertEqual((0, 0), (m.stats()["nodes"], m.stats()["messages"]))

    def test_ingest_cap(self):
        m = store(); m.PER_MINUTE = 3
        got = [put(m, data(), pid=i, now=NOW + 1) for i in range(1, 6)]
        self.assertEqual(3, sum(1 for x in got if x)); self.assertEqual(2, m.stats()["skipped"])
        self.assertIsNotNone(put(m, data(), pid=9, now=NOW + 62))


class Bridging(unittest.TestCase):
    def setUp(self):
        self.t = NOW; self.mc = []; self.mt = []
        self.b = self.make()

    def make(self, c=None):
        return MT.Bridge(c or bridge_cfg(), lambda ch, t: (self.mc.append((ch, t)), {"ok": True})[1], lambda tp, p: (self.mt.append((tp, p)), {"ok": True})[1], lambda: self.t)

    def ev(self, text="hi", **kw):
        return dict({"chan": "LongFast", "from": 0x11223344, "to": 0xFFFFFFFF, "text": text, "ts": self.t, "short": "HILL"}, **kw)

    def msg(self, text="yo", **kw):
        return dict({"chan": "Public", "sender": "Daz", "text": text, "ts": self.t, "dir": "rx"}, **kw)

    def test_both_ways(self):
        self.assertEqual(1, self.b.from_mt(self.ev("a\nb"))); self.assertEqual([("Public", "[MT HILL] a b")], self.mc)
        self.assertEqual(1, self.b.from_mc(self.msg()))
        topic, payload = self.mt[0]
        self.assertEqual("msh/EU_868/2/e/LongFast/!0a0b0c0d", topic)
        p = MT.decode_envelope(payload)
        self.assertEqual((0x0A0B0C0D, 0xFFFFFFFF, 8, "LongFast", "!0a0b0c0d", 3, 3), (p["from"], p["to"], p["channel"], p["channel_id"], p["gateway"], p["hop_limit"], p["hop_start"]))
        d = MT.decode_data(MT.AesCtr(MT.DEFAULT_KEY).crypt(MT.nonce(p["id"], p["from"]), p["encrypted"]))
        self.assertEqual((1, b"[MC Daz] yo", 1), (d["portnum"], d["payload"], d["bitfield"]))
        m = store(); self.assertEqual("[MC Daz] yo", m.on_publish(topic, payload, False, NOW)["text"])

    def test_cut_on_character(self):
        self.b.from_mt(self.ev("\u00e9" * 200)); self.b.from_mc(self.msg("\u20ac" * 200))
        out = self.mc[0][1].encode(); self.assertTrue(128 < len(out) <= 130); out.decode()
        p = MT.decode_envelope(self.mt[0][1])
        body = MT.decode_data(MT.AesCtr(MT.DEFAULT_KEY).crypt(MT.nonce(p["id"], p["from"]), p["encrypted"]))["payload"]
        self.assertTrue(197 < len(body) <= 200); body.decode()

    def test_refused(self):
        for e in (self.ev("[MC x] a"), self.ev("re [mt y] a"), self.ev(**{"from": 0x0A0B0C0D}), self.ev(to=5), self.ev(ts=NOW - 121), self.ev(ts=None),
                  self.ev(chan="Priv"), self.ev(emoji=True), self.ev(clear=True), self.ev(text="  "), None):
            self.assertEqual(0, self.b.from_mt(e), e)
        for m in (self.msg("[MT HILL] a"), self.msg(chan="Other"), self.msg(ts=NOW - 500), self.msg(text=None), None):
            self.assertEqual(0, self.b.from_mc(m), m)
        self.assertEqual(([], []), (self.mc, self.mt))

    def test_direction_and_gates(self):
        b = self.make(bridge_cfg("to_mc")); self.assertEqual((1, 0), (b.from_mt(self.ev()), b.from_mc(self.msg())))
        b = self.make(bridge_cfg("to_mt")); self.assertEqual((0, 1), (b.from_mt(self.ev("q")), b.from_mc(self.msg("r"))))
        c = bridge_cfg(); c["host"] = "mqtt.meshtastic.org"; self.assertEqual(0, self.make(c).from_mc(self.msg("s")))        # even if the check was bypassed
        c = bridge_cfg(); c["bridge"]["enabled"] = False; self.assertEqual(0, self.make(c).from_mt(self.ev("t")))

    def test_remembered_texts(self):
        self.assertEqual(1, self.b.from_mt(self.ev("same words")))
        self.assertEqual(0, self.b.from_mc(self.msg("Same  words")))                         # echoed back without our mark
        self.t += 601; self.assertEqual(1, self.b.from_mc(self.msg("same words")))

    def test_hourly_caps(self):
        self.assertEqual(10, sum(self.b.from_mt(self.ev("n%d" % i)) for i in range(20)))
        self.assertEqual(30, sum(self.b.from_mc(self.msg("m%d" % i)) for i in range(40)))
        self.t += 3600; self.assertEqual(1, self.b.from_mt(self.ev("later")))

    def test_two_bridges_do_not_loop(self):
        other = []
        def cross(chan, text):
            other.append(text); second.from_mc(self.msg(text, chan=chan)); return {"ok": True}
        def relay(topic, payload):
            other.append(topic)
            ev = store().on_publish(topic, payload, False, NOW)
            if ev: first.from_mt(ev); second.from_mt(ev)
            return {"ok": True}
        first = MT.Bridge(bridge_cfg(), cross, relay, lambda: NOW)
        c = bridge_cfg(); c["bridge"]["node_id"] = 99
        second = MT.Bridge(c, cross, relay, lambda: NOW)
        first.from_mt(self.ev("round"))
        self.assertEqual(["[MT HILL] round"], other)
        first.from_mc(self.msg("trip"))
        self.assertEqual(2, len(other))

    def test_failed_send_and_bad_envelope(self):
        b = MT.Bridge(bridge_cfg(), lambda *a: {"ok": False, "error": "x"}, lambda *a: None, lambda: NOW)
        self.assertEqual((0, 0), (b.from_mt(self.ev()), b.from_mc(self.msg())))
        for args in (("msh/#", "A", "AQ==", 1, "t"), ("msh", "A", "AQI=", 1, "t"), ("msh", "A", "AQ==", 0, "t"), ("msh", "A", "AQ==", 1, ""), ("msh", "a/b", "AQ==", 1, "t")):
            self.assertIsNone(MT.build_text_envelope(*args), args)

    def test_no_key_channel(self):
        topic, payload = MT.build_text_envelope("msh/EU_868", "Open", "AA==", 9, "plain")
        m = store(cfg(channels=[{"name": "Open", "psk": ""}]))
        self.assertEqual("plain", m.on_publish(topic, payload, False, NOW)["text"])


if __name__ == "__main__":
    unittest.main()
