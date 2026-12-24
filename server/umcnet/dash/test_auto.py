"""Offline tests for umcnet_auto."""
import base64, calendar, json, sqlite3, ssl, threading, unittest
import umcnet_auto as A

def utc(y, mo, d, h, mi=0, s=0):
    """Epoch seconds from UTC fields."""
    return calendar.timegm((y, mo, d, h, mi, s))

T0 = utc(2026, 1, 5, 12)                      # a Monday, GMT
TOKEN = "123456789:" + "Ab_-" * 9
PASSWORD = "hunter2-Secret!"
DBS = []

def tearDownModule():
    """Close the in-memory databases."""
    for db in DBS: db.close()

class Bot:
    """An Automations instance with a fake radio and clock."""
    def __init__(self, name="UMC-DASH", db=None, now=T0):
        self.now, self.name, self.on, self.sent, self.result = now, name, True, [], {"ok": True}
        self.db = db or sqlite3.connect(":memory:", check_same_thread=False)
        if not db: DBS.append(self.db)
        self.lock = threading.RLock()
        self.a = A.Automations(self.db, self.lock, self.send, self.context, clock=lambda: self.now, rand=lambda: 0.5)
        self.a.init(); self.n = 0

    def free(self):
        """True when another thread could take the lock."""
        got = []
        def go():
            ok = self.lock.acquire(timeout=0.2); got.append(ok)
            if ok: self.lock.release()
        t = threading.Thread(target=go); t.start(); t.join()
        return got[0]

    def send(self, who, chan, region, text):
        assert self.free(), "lock held in send"
        self.sent.append((who, chan, region, text, self.now))
        if isinstance(self.result, Exception): raise self.result
        return self.result

    def context(self):
        assert self.free(), "lock held in context"
        return {"automations": {"enabled": self.on}, "own_senders": [self.name], "nodes": 42, "repeaters": 3}

    def msg(self, text="ping", sender="Bob", **kw):
        self.n += 1
        m = {"id": self.n, "chan": "Public", "region": "", "sender": sender, "text": text, "hops": 2, "snr": 7.25, "rssi": -90, "repeater": "Hill", "ts": self.now, "dir": "rx"}
        m.update(kw); self.a.on_message(m); return m

    def run(self, seconds, step=1):
        for _ in range(int(seconds // step)):
            self.now += step; self.a.tick(self.now)

def reply(**kw):
    r = {"kind": "reply", "enabled": True, "name": "Ping", "chans": ["Public"], "triggers": ["ping", "!ping"], "text": "pong {sender} {hops} hops", "cooldown_s": 60, "max_per_hour": 20}
    r.update(kw); return r

def sched(**kw):
    r = {"kind": "schedule", "enabled": True, "name": "Net", "chan": "Public", "region": "", "text": "net at {time} {date}", "at": "12:30", "days": [0, 1, 2, 3, 4, 5, 6]}
    r.update(kw)
    if "every_minutes" in kw: del r["at"], r["days"]
    return r

class Rules(unittest.TestCase):
    def test_off_by_default_and_validation(self):
        b = Bot()
        r = reply(); del r["enabled"]
        self.assertTrue(b.a.save("x", r)["ok"])
        self.assertFalse(b.a.list()[0]["enabled"])
        b.msg(); b.run(10); self.assertEqual(b.sent, [])
        bad = [None, [], reply(kind="x"), reply(name=""), reply(name="n" * 41), reply(text="{nope}"), reply(text="a { b"), reply(text="a\nb"),
               reply(cooldown_s=59), reply(cooldown_s=True), reply(max_per_hour=21), reply(max_per_hour=0), reply(chans=[]), reply(chans="Public"),
               reply(triggers=["two words"]), reply(triggers=["a"] * 11), reply(prefix="yes"), reply(enabled=1), reply(id=999), reply(id=True),
               sched(every_minutes=29), sched(every_minutes=10081), sched(every_minutes=float("nan")), sched(at="24:00"), sched(at="9:00"),
               sched(days=[]), sched(days=[7]), sched(days=[True]), dict(sched(), every_minutes=60), sched(text="hi {sender}")]
        for r in bad:
            res = b.a.save("x", r)
            self.assertFalse(res["ok"], r); self.assertTrue(res["error"])
        self.assertEqual(len(b.a.list()), 1)

    def test_limit_of_twenty_update_remove(self):
        b = Bot()
        ids = [b.a.save("x", reply())["id"] for _ in range(20)]
        self.assertFalse(b.a.save("x", reply())["ok"])
        self.assertTrue(b.a.save("x", reply(id=ids[0], name="New"))["ok"])
        self.assertEqual(b.a.list()[0]["name"], "New")
        self.assertTrue(b.a.remove(ids[0])["ok"])
        self.assertFalse(b.a.remove(ids[0])["ok"]); self.assertFalse(b.a.remove("1")["ok"])

    def test_preview_and_multibyte_cut(self):
        b = Bot()
        p = b.a.preview(reply(text="{sender} {hops} {snr} {rssi} {repeater} {channel} {nodes} {repeaters} {time}"))
        self.assertEqual(p["text"], "Alice 2 7.5 -92 Sample repeater Public 42 3 12:00")
        p = b.a.preview(reply(text="€" * 60))                    # 3 bytes each: 43 fit in 130
        self.assertEqual((p["text"], p["bytes"], p["cut"]), ("€" * 43, 129, True))
        p = b.a.preview(reply(text="a" + "é" * 80))
        self.assertEqual(p["bytes"], 129)
        self.assertEqual(A.cut_bytes("ab\U0001F600", 5), "ab")
        self.assertFalse(b.a.preview({"text": "{x}"})["ok"]); self.assertFalse(b.a.preview(None)["ok"])

class Replies(unittest.TestCase):
    def setUp(self):
        self.b = Bot(); self.b.a.save("op", reply())

    def test_delay_match_and_filters(self):
        b = self.b
        b.msg("  PING "); self.assertEqual(b.sent, [])
        b.run(3); self.assertEqual(b.sent, [])                    # delay is 3.5 s with rand 0.5
        b.run(1); self.assertEqual(b.sent[0][:4], ("auto:Ping", "Public", "", "pong Bob 2 hops"))
        for kw in ({"dir": "tx"}, {"ts": b.now - 121}, {"chan": "Other"}, {"ts": None}, {"id": None}):
            b.msg(sender="C%s" % list(kw)[0], **kw)
        b.msg("ping please", sender="Dan"); b.msg("pinging", sender="Eve"); b.msg(sender="umc-dash")
        b.a.on_message(None); b.a.on_message({"dir": "rx"})
        b.run(10); self.assertEqual(len(b.sent), 1)

    def test_prefix_and_region(self):
        b = Bot(); b.a.save("op", reply(prefix=True))
        b.msg("!Ping anyone there", region="yorks"); b.run(5)
        self.assertEqual(b.sent[0][2], "yorks")

    def test_injection_through_sender_name(self):
        b = self.b
        b.msg(sender="{time}"); b.run(5)
        b.msg(sender="a\r\n{nodes}\x00"); b.run(5)
        self.assertEqual(b.sent[0][3], "pong {time} 2 hops")
        self.assertEqual(b.sent[1][3], "pong a  {nodes} 2 hops")

    def test_duplicates_and_cooldown(self):
        b = self.b
        m = b.msg(); b.a.on_message(m); b.run(5); b.a.on_message(m)
        b.msg(); b.run(5); self.assertEqual(len(b.sent), 1)
        b.now += 60; b.msg(); b.run(5); self.assertEqual(len(b.sent), 2)

    def test_caps(self):
        b = Bot(); b.a.save("op", reply(max_per_hour=2))
        for i in range(5): b.msg(sender="s%d" % i)
        b.run(10); self.assertEqual(len(b.sent), 2)
        b = self.b
        for i in range(15): b.msg(sender="s%d" % i)
        b.run(10); self.assertEqual(len(b.sent), 10)              # overall reply cap
        for i in range(4): b.a.save("op", sched(name="s%d" % i, every_minutes=30))
        b.run(1800); self.assertEqual(len(b.sent), 12)            # 12 automatic an hour in all
        self.assertEqual(sorted(e["error"] for e in b.a.log(4)), ["", "", A.CAPPED, A.CAPPED])
        again = Bot(db=b.db, now=b.now)                           # a restart keeps the count
        again.msg(sender="new"); again.run(10); self.assertEqual(again.sent, [])
        again.now += 3600; again.msg(sender="new"); again.run(10); self.assertEqual([x[3] for x in again.sent if x[0] == "auto:Ping"], ["pong new 2 hops"])

    def test_master_switch(self):
        b = self.b; b.a.save("op", sched(every_minutes=30))
        b.msg(); b.on = False; b.run(1); b.on = True; b.run(10)
        self.assertEqual(b.sent, [])                              # queued item dropped
        b.on = False; b.msg(sender="Z"); b.run(1800); self.assertEqual(b.sent, [])
        b.on = True; b.run(60); self.assertEqual(b.sent, [])      # the run that fell while off is not sent late
        b.on = "true"; b.msg(sender="Y"); b.run(10); self.assertEqual(b.sent, [])

    def test_removed_or_disabled_before_sending(self):
        b = self.b
        b.msg(); b.a.remove(1); b.run(10); self.assertEqual(b.sent, [])

    def test_failure_recorded(self):
        b = self.b
        b.result = {"ok": False, "error": "no repeater is online to send it"}; b.msg(); b.run(5)
        self.assertEqual(b.a.log(1)[0]["error"], "no repeater is online to send it")
        self.assertEqual((b.a.list()[0]["last_error"], b.a.list()[0]["fires"]), ("no repeater is online to send it", 0))
        b.result = OSError("boom"); b.msg(sender="C"); b.run(5)
        self.assertEqual((b.a.log(1)[0]["ok"], b.a.log(1)[0]["error"]), (False, "sending failed: boom"))
        b.result = {"ok": True}; b.msg(sender="D"); b.run(5)
        self.assertEqual((b.a.list()[0]["last_error"], b.a.list()[0]["fires"]), ("", 1))

    def test_log_is_pruned(self):
        b = self.b
        for i in range(1005): b.a._record(b.now, 1, "Public", "t%d" % i, "")
        self.assertEqual(b.db.execute("SELECT COUNT(*) FROM auto_log").fetchone()[0], 1000)
        self.assertEqual(b.a.log(1)[0]["text"], "t1004")

class Loops(unittest.TestCase):
    def exchange(self, one, two, first):
        """Feed each bot what the other sends; return the number of transmissions."""
        a, b = Bot("BotA"), Bot("BotB")
        a.a.save("op", one); b.a.save("op", two)
        a.msg(first, sender="human"); seen = {a: 0, b: 0}
        for _ in range(7200):
            for x, y in ((a, b), (b, a)):
                x.now += 1; x.a.tick()
                for s in x.sent[seen[x]:]: y.msg(s[3], sender=x.name)
                seen[x] = len(x.sent)
        return len(a.sent) + len(b.sent)

    def test_same_template_is_not_answered(self):
        r = reply(prefix=True, text="ping received {sender}")
        self.assertEqual(self.exchange(r, r, "ping"), 1)

    def test_bots_that_trigger_each_other_are_capped(self):
        n = self.exchange(reply(triggers=["ping"], text="pong"), reply(triggers=["pong"], text="ping"), "ping")
        self.assertEqual(n, 3)                                    # then the per-sender cooldown ends it
        x = reply(triggers=["ping"], prefix=True, text="marco {time}"); y = reply(triggers=["marco"], prefix=True, text="ping {time}")
        self.assertLessEqual(self.exchange(x, y, "ping"), 2 * 2 * A.REPLY_CAP)

    def test_own_recent_text_ignored(self):
        b = Bot(); b.a.save("op", reply(text="ok", triggers=["ok"]))
        b.msg("ok", sender="P"); b.run(5); b.msg("OK", sender="Q"); b.run(5)
        self.assertEqual(len(b.sent), 1)
        b.now += 600; b.msg("ok", sender="Q"); b.run(5); self.assertEqual(len(b.sent), 2)

    def test_looks_like(self):
        self.assertTrue(A.looks_like("pong {sender} {hops} hops", "Pong Zed 4 hops"))
        self.assertFalse(A.looks_like("pong {sender}", "ping"))
        self.assertFalse(A.looks_like("{sender}", "ping"))
        self.assertFalse(A.looks_like("abc" + " {sender}" * 20 + " xyz", "abc" + " " * 120 + "q"))

class Schedules(unittest.TestCase):
    def times(self, b):
        return [s[4] for s in b.sent]

    def test_interval_and_missed_run(self):
        b = Bot(); b.a.save("op", sched(every_minutes=30))
        b.run(1799); self.assertEqual(b.sent, [])
        b.run(1801); self.assertEqual(self.times(b), [T0 + 1800, T0 + 3600])
        later = Bot(db=b.db, now=T0 + 3 * 3600 + 601)             # down over several runs, back more than 10 minutes after one
        later.run(60); self.assertEqual(later.sent, [])
        later.run(1200); self.assertEqual(self.times(later), [T0 + 7 * 1800])

    def test_daily_time_grace_and_weekday(self):
        b = Bot(); b.a.save("op", sched())
        late = Bot(db=b.db, now=utc(2026, 1, 5, 12, 41)); late.run(60); self.assertEqual(late.sent, [])
        ok = Bot(db=b.db, now=utc(2026, 1, 6, 12, 35)); ok.run(600)
        self.assertEqual(len(ok.sent), 1); self.assertEqual(ok.sent[0][3], "net at 12:35 06/01/2026")
        ok.a.save("op", sched(id=1, at="12:50")); ok.run(1800); self.assertEqual(len(ok.sent), 1)      # not twice in a day
        b = Bot(); b.a.save("op", sched(days=[1])); b.run(3600, 30); self.assertEqual(b.sent, [])

    def test_saved_just_after_the_time(self):
        b = Bot(now=utc(2026, 1, 5, 12, 33)); b.a.save("op", sched()); b.run(600); self.assertEqual(b.sent, [])

    def test_across_midnight(self):
        b = Bot(); b.a.save("op", sched(at="23:55", days=[0]))
        r = Bot(db=b.db, now=utc(2026, 1, 6, 0, 2)); r.run(30); self.assertEqual(len(r.sent), 1)

    def test_spring_forward(self):
        # 29 March 2026: 01:00 GMT becomes 02:00 BST, so 01:30 does not exist
        b = Bot(now=utc(2026, 3, 28, 12)); b.a.save("op", sched(at="01:30"))
        b.run(2 * 86400, 30)
        self.assertEqual(self.times(b), [utc(2026, 3, 29, 1, 30), utc(2026, 3, 30, 0, 30)])

    def test_autumn_back(self):
        # 25 October 2026: 02:00 BST becomes 01:00 GMT, so 01:30 happens twice
        b = Bot(now=utc(2026, 10, 24, 12)); b.a.save("op", sched(at="01:30"))
        b.run(2 * 86400, 30)
        self.assertEqual(self.times(b), [utc(2026, 10, 25, 0, 30), utc(2026, 10, 26, 1, 30)])

def notify():
    return {"telegram": {"enabled": True, "token": TOKEN, "chat_id": "-100123"},
            "email": {"enabled": True, "host": "mail.example.org", "port": 587, "security": "starttls", "user": "umc", "password": PASSWORD, "from": "umc@example.org", "to": ["op@example.org"]}}

class FakeSmtp:
    """Stands in for the smtplib module."""
    def __init__(self, fail=None):
        self.calls, self.fail = [], fail
    def SMTP(self, host, port, timeout):
        self.calls.append(("SMTP", host, port)); return self
    def SMTP_SSL(self, host, port, timeout, context):
        self.calls.append(("SMTP_SSL", host, port, context)); return self
    def starttls(self, context):
        self.calls.append(("starttls", context))
    def login(self, user, password):
        self.calls.append(("login", user))
        if self.fail: raise self.fail
    def send_message(self, msg):
        self.calls.append(("send", msg))
    def quit(self):
        pass

class Notify(unittest.TestCase):
    def test_check(self):
        clean, err = A.check_notify(notify())
        self.assertIsNone(err); self.assertEqual(clean["telegram"]["chat_id"], "-100123")
        self.assertIsNone(A.check_notify({})[1])
        for sec, key, val in (("telegram", "token", TOKEN + "\n"), ("telegram", "token", "1:abc"), ("telegram", "chat_id", "1; x"), ("telegram", "chat_id", True),
                              ("email", "security", "none"), ("email", "port", True), ("email", "port", 70000), ("email", "host", "a b"),
                              ("email", "from", "a@b.org\r\nBcc: x@y.org"), ("email", "to", []), ("email", "to", ["a@b.org"] * 6),
                              ("email", "to", ["a@b.org,c@d.org"]), ("email", "user", "a\r\nb"), ("email", "password", ""), ("email", "enabled", "yes")):
            c = notify(); c[sec][key] = val
            self.assertIsNone(A.check_notify(c)[0], (key, val))
        self.assertIsNotNone(A.check_notify("x")[1]); self.assertIsNotNone(A.check_notify({"email": 5})[1])

    def test_redact_and_merge(self):
        old = notify()
        r = A.redact_notify(old)
        self.assertNotIn(TOKEN, json.dumps(r)); self.assertNotIn(PASSWORD, json.dumps(r))
        self.assertTrue(r["telegram"]["token_set"] and r["email"]["password_set"])
        self.assertEqual(old["email"]["password"], PASSWORD)
        m = A.merge_notify(old, r)
        self.assertEqual((m["telegram"]["token"], m["email"]["password"]), (TOKEN, PASSWORD))
        for key, val in (("host", "evil.example.net"), ("user", "other")):
            new = A.redact_notify(old); new["email"][key] = val
            m = A.merge_notify(old, new)
            self.assertEqual(m["email"]["password"], "")
            self.assertIn("password", A.check_notify(m)[1])
        partial = A.merge_notify(old, {"email": {"host": "evil.example.net"}})
        self.assertEqual((partial["email"]["password"], partial["telegram"]["token"]), ("", TOKEN))

    def test_telegram(self):
        seen = []
        def http(url, data, headers, timeout):
            seen.append((url, json.loads(data), timeout)); return 200, b'{"ok":true}'
        self.assertIsNone(A.send_telegram(notify(), "Hi\r\nthere", "<b>body</b>", http))
        url, body, timeout = seen[0]
        self.assertEqual(url, "https://api.telegram.org/bot%s/sendMessage" % TOKEN)
        self.assertEqual((body["text"], timeout), ("Hi  there\n<b>body</b>", 10)); self.assertNotIn("parse_mode", body)
        def boom(url, *a): raise OSError("cannot reach " + url)
        err = A.send_telegram(notify(), "t", "x", boom)
        self.assertNotIn(TOKEN, err); self.assertNotIn(TOKEN.partition(":")[2], err)
        err = A.send_telegram(notify(), "t", "x", lambda *a: (401, json.dumps({"ok": False, "description": "bad " + TOKEN}).encode()))
        self.assertIn("401", err); self.assertNotIn(TOKEN, err)

    def test_email(self):
        s = FakeSmtp()
        self.assertIsNone(A.send_email(notify(), "Alert\r\nBcc: x@y.org", "line one\nline two", s))
        self.assertEqual([c[0] for c in s.calls], ["SMTP", "starttls", "login", "send"])
        ctx = s.calls[1][1]
        self.assertTrue(ctx.check_hostname); self.assertEqual(ctx.verify_mode, ssl.CERT_REQUIRED)
        msg = s.calls[3][1]
        self.assertIsNone(msg["Bcc"]); self.assertEqual(msg["Subject"], "Alert  Bcc: x@y.org")
        c = notify(); c["email"].update(security="tls", port=465)
        s = FakeSmtp(); self.assertIsNone(A.send_email(c, "t", "x", s)); self.assertEqual(s.calls[0][0], "SMTP_SSL")
        leak = base64.b64encode(("\0umc\0" + PASSWORD).encode()).decode()
        err = A.send_email(notify(), "t", "x", FakeSmtp(OSError("535 %s %s %s" % (PASSWORD, leak, base64.b64encode(PASSWORD.encode()).decode()))))
        for secret in (PASSWORD, leak, base64.b64encode(PASSWORD.encode()).decode()): self.assertNotIn(secret, err)
        c = notify(); c["email"]["security"] = "none"
        s = FakeSmtp(); self.assertTrue(A.send_email(c, "t", "x", s)); self.assertEqual(s.calls, [])

    def test_deliver(self):
        now = [T0]; got = []
        def http(*a):
            got.append(1); return 200, b'{"ok":true}'
        d = A.Deliver(rate_per_hour=2, clock=lambda: now[0], http=http, smtp=FakeSmtp(OSError("down")))
        r = d.send(notify(), "a", "b", "warn")
        self.assertIsNone(r["telegram"]); self.assertIn("down", r["email"])
        self.assertIn("5 minutes", d.send(notify(), "a", "b", "warn")["telegram"])
        now[0] += 300; self.assertIsNone(d.send(notify(), "a", "b", "warn")["telegram"])
        self.assertIn("limit", d.send(notify(), "c", "d", "bad")["telegram"])
        self.assertEqual(len(got), 2)
        self.assertEqual(d.send({}, "e", "f", "ok"), {"telegram": None, "email": None})

if __name__ == "__main__":
    unittest.main()
