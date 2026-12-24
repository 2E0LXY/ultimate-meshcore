"""UMC Net automations and notifications: scheduled and automatic channel messages, and alerts by Telegram and e-mail.

Automatic messages use shared, licence-exempt airtime, so every rule is off unless switched on, a master switch covers them all,
and the hourly limits below cannot be raised by a rule. The host passes in the send and context callables and calls tick() once a second.
context() returns {"automations": {"enabled": bool}, "own_senders": [names we send as], "nodes": int, "repeaters": int}.
Python standard library only."""
import base64, collections, datetime, email.utils, json, math, random, re, smtplib, ssl, threading, time
import urllib.error, urllib.parse, urllib.request, zoneinfo
from email.message import EmailMessage

MAX_RULES, LOG_ROWS, TEXT_BYTES, TEMPLATE_CHARS = 20, 1000, 130, 200
GRACE, FRESH, ECHO = 600, 120, 600                 # missed-run grace, oldest message answered, own-text memory (seconds)
REPLY_CAP, AUTO_CAP = 10, 12                       # per hour: replies, and all automatic messages
CAPPED = "not sent: the hourly limit for automatic messages was reached"
REPLY_VARS = frozenset(("sender", "hops", "snr", "rssi", "repeater"))
VARS = REPLY_VARS | {"time", "date", "channel", "nodes", "repeaters"}
VAR_RX = re.compile(r"\{([A-Za-z_]+)\}")
CTRL_RX = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029\u202a-\u202e\u2066-\u2069\u200b-\u200f\ufeff\ud800-\udfff]")

def _london():
    """The UK time zone (ZoneInfo keeps its own cache)."""
    return zoneinfo.ZoneInfo("Europe/London")

def _clean(s):
    """One line with no control, direction-override or surrogate characters."""
    return CTRL_RX.sub(" ", str(s)).strip()

def cut_bytes(s, n=TEXT_BYTES):
    """s cut to at most n UTF-8 bytes on a character boundary."""
    return s.encode("utf-8", "ignore")[:n].decode("utf-8", "ignore")

def _number(v):
    """A short printable number, or '?' when there is none."""
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not -1e6 < v < 1e6: return "?"
    return ("%.2f" % v).rstrip("0").rstrip(".")

def render(template, values):
    """(text, was_cut). One pass, so a substituted value is never expanded again."""
    full = _clean(VAR_RX.sub(lambda m: _clean(values.get(m.group(1), "?")) if m.group(1) in VARS else m.group(0), template))
    out = cut_bytes(full).strip()
    return out, out != full

def looks_like(template, text):
    """Could `text` have been produced by this reply template? Linear wildcard match, so no template can stall it."""
    parts = [p.casefold() for p in VAR_RX.split(template)[::2]]
    if len("".join(parts).replace(" ", "")) < 3: return False          # too little fixed text to recognise
    t = text.casefold().strip()
    parts[0] = parts[0].lstrip(); parts[-1] = parts[-1].rstrip()
    if len(parts) == 1: return t == parts[0]
    if not t.startswith(parts[0]): return False
    i = len(parts[0]); cut = len(text.encode("utf-8", "ignore")) > TEXT_BYTES - 4     # a full-length message may have lost its tail
    for p in parts[1:-1]:
        j = t.find(p, i)
        if j < 0: return cut
        i = j + len(p)
    return cut or (t.endswith(parts[-1]) and len(t) - len(parts[-1]) >= i)

# ---------------------------------------------------------------- rule validation
def _text(v, what, lo, hi):
    """A stripped one-line string of lo to hi characters, or ValueError."""
    if not isinstance(v, str) or CTRL_RX.search(v) or not lo <= len(v.strip()) <= hi:
        raise ValueError("%s must be %d to %d characters on one line" % (what, lo, hi))
    return v.strip()

def _whole(v, what, lo, hi):
    """An integer (not bool) in range, or ValueError."""
    if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi: raise ValueError("%s must be a whole number from %d to %d" % (what, lo, hi))
    return v

def _flag(v, what):
    """A real boolean, or ValueError."""
    if not isinstance(v, bool): raise ValueError("%s must be true or false" % what)
    return v

def _template(v, kind):
    """A message template using only the variables this kind of rule can fill."""
    s = _text(v, "the message", 1, TEMPLATE_CHARS)
    for name in VAR_RX.findall(s):
        if name not in VARS: raise ValueError("unknown variable {%s}" % name)
        if kind == "schedule" and name in REPLY_VARS: raise ValueError("{%s} can only be used in a reply" % name)
    if set("{}") & set(VAR_RX.sub("", s)): raise ValueError("a { or } that is not part of a variable")
    return s

def _strings(v, what, hi, length):
    """A list of 1 to hi distinct short strings."""
    if not isinstance(v, list) or not 1 <= len(v) <= hi: raise ValueError("give 1 to %d %s" % (hi, what))
    out = []
    for x in v:
        x = _text(x, "each of the " + what, 1, length)
        if x not in out: out.append(x)
    return out

def _check_rule(rule):
    """(kind, enabled or None, spec) from an untrusted rule dict, or ValueError."""
    if not isinstance(rule, dict): raise ValueError("the rule is not valid")
    kind = rule.get("kind")
    if kind not in ("schedule", "reply"): raise ValueError("the kind is 'schedule' or 'reply'")
    enabled = None if rule.get("enabled") is None else _flag(rule["enabled"], "enabled")
    spec = {"name": _text(rule.get("name"), "the name", 1, 40), "text": _template(rule.get("text"), kind)}
    if kind == "schedule":
        spec["chan"] = _text(rule.get("chan"), "the channel", 1, 64)
        spec["region"] = _text(rule.get("region", ""), "the region", 0, 40).lstrip("#")
        every, at = rule.get("every_minutes"), rule.get("at")
        if (every is None) == (at is None or at == ""): raise ValueError("choose either an interval or a time of day")
        if every is not None: spec["every_minutes"] = _whole(every, "the interval in minutes", 30, 10080)
        else:
            if not isinstance(at, str) or not re.fullmatch(r"([01][0-9]|2[0-3]):[0-5][0-9]", at): raise ValueError("the time is HH:MM")
            days = rule.get("days")
            if not isinstance(days, list) or not 1 <= len(days) <= 7: raise ValueError("choose at least one day")
            spec["at"] = at; spec["days"] = sorted({_whole(d, "a day", 0, 6) for d in days})
    else:
        spec["chans"] = _strings(rule.get("chans"), "channel names", 10, 64)
        spec["triggers"] = _strings(rule.get("triggers"), "trigger words", 10, 20)
        if any(len(t.split()) != 1 for t in spec["triggers"]): raise ValueError("a trigger is a single word")
        spec["prefix"] = _flag(rule.get("prefix", False), "prefix")
        spec["cooldown_s"] = _whole(rule.get("cooldown_s", 300), "the cooldown in seconds", 60, 86400)
        spec["max_per_hour"] = _whole(rule.get("max_per_hour", 6), "the number per hour", 1, 20)
    return kind, enabled, spec

# ---------------------------------------------------------------- automations
class Automations:
    """Scheduled and reply rules. `lock` must be an RLock; it is never held while send or context runs."""
    def __init__(self, db, lock, send, context, clock=time.time, rand=random.random):
        self.db, self.lock, self.send, self.context, self.clock, self.rand = db, lock, send, context, clock, rand
        self.queue = []                                   # replies waiting for their delay
        self.auto_times, self.reply_times = collections.deque(), collections.deque()
        self.rule_times = collections.defaultdict(collections.deque)
        self.cool = {}                                    # (rule id, sender) -> when the cooldown ends
        self.sent = {}                                    # casefolded text -> when we sent it
        self.seen = {}                                    # message id -> when

    def init(self):
        """Create the tables and reload the limits, so that a restart does not reset them."""
        with self.lock:
            self.db.execute("CREATE TABLE IF NOT EXISTS auto_rules(id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT, enabled INTEGER, spec TEXT, created INTEGER, who TEXT, last_fire INTEGER, fires INTEGER DEFAULT 0, last_error TEXT DEFAULT '')")
            self.db.execute("CREATE TABLE IF NOT EXISTS auto_log(ts INTEGER, rule INTEGER, chan TEXT, text TEXT, ok INTEGER, error TEXT)")
            self.db.commit()
            now = self.clock()
            kinds = dict(self.db.execute("SELECT id, kind FROM auto_rules").fetchall())
            for q in (self.auto_times, self.reply_times, self.rule_times, self.sent): q.clear()
            for ts, rid, text, error in self.db.execute("SELECT ts, rule, text, error FROM auto_log WHERE ts>? ORDER BY ts", (now - max(3600, ECHO),)).fetchall():
                if error == CAPPED: continue
                if ts > now - ECHO: self.sent[str(text).casefold()] = ts
                if ts <= now - 3600: continue
                self.auto_times.append(ts)
                if kinds.get(rid) != "schedule": self.reply_times.append(ts); self.rule_times[rid].append(ts)

    def _ctx(self):
        """The host's context as a dict; anything odd counts as switched off."""
        try: c = self.context()
        except Exception: return {}
        return c if isinstance(c, dict) else {}

    @staticmethod
    def _on(ctx):
        """The master switch: only a real True counts."""
        a = ctx.get("automations")
        return isinstance(a, dict) and a.get("enabled") is True

    def _rows(self):
        """Every rule with its decoded spec (call with the lock held)."""
        out = []
        for r in self.db.execute("SELECT id, kind, enabled, spec, created, who, last_fire, fires, last_error FROM auto_rules ORDER BY id").fetchall():
            try: spec = json.loads(r[3])
            except ValueError: continue
            out.append({"id": r[0], "kind": r[1], "enabled": bool(r[2]), "spec": spec, "created": r[4], "who": r[5], "last_fire": r[6], "fires": r[7] or 0, "last_error": r[8] or ""})
        return out

    def list(self):
        """Every rule as a flat dict: its fields plus id, kind, enabled, created, who, last_fire, fires, last_error."""
        with self.lock: rows = self._rows()
        return [dict({k: v for k, v in r.pop("spec").items() if k not in ("anchor", "done")}, **r) for r in rows]

    def save(self, who, rule):
        """Create a rule, or update the one with rule['id']. {"ok", "id"} or {"ok": False, "error"}."""
        try:
            kind, enabled, spec = _check_rule(rule)
            rid = rule.get("id")
            if rid is not None: _whole(rid, "the id", 1, 2 ** 62)
        except ValueError as e:
            return {"ok": False, "error": str(e)}
        now = int(self.clock())
        with self.lock:
            rows = self._rows()
            old = next((r for r in rows if r["id"] == rid), None)
            if rid is not None and not old: return {"ok": False, "error": "that rule no longer exists"}
            if not old and len(rows) >= MAX_RULES: return {"ok": False, "error": "at most %d rules" % MAX_RULES}
            if enabled is None: enabled = old["enabled"] if old else False
            spec["anchor"] = now
            if old and old["kind"] == kind:
                was = old["spec"]
                same = old["enabled"] == enabled and all(was.get(k) == spec.get(k) for k in ("every_minutes", "at", "days"))
                if same: spec["anchor"] = was.get("anchor", now)
                if was.get("done") is not None and (same or ("at" in spec and "at" in was)): spec["done"] = was["done"]     # never twice in a day
            args = (kind, int(enabled), json.dumps(spec), str(who)[:64])
            if old: self.db.execute("UPDATE auto_rules SET kind=?, enabled=?, spec=?, who=?, last_error='' WHERE id=?", args + (rid,))
            else: rid = self.db.execute("INSERT INTO auto_rules(kind, enabled, spec, who, created) VALUES(?,?,?,?,?)", args + (now,)).lastrowid
            self.db.commit()
            self.queue = [q for q in self.queue if q["rule"] != rid]
        return {"ok": True, "id": rid}

    def remove(self, id):
        """Delete a rule and anything it has queued. {"ok"} or {"ok": False, "error"}."""
        if isinstance(id, bool) or not isinstance(id, int) or not 0 < id < 2 ** 62: return {"ok": False, "error": "that rule does not exist"}
        with self.lock:
            n = self.db.execute("DELETE FROM auto_rules WHERE id=?", (id,)).rowcount
            self.db.commit()
            self.queue = [q for q in self.queue if q["rule"] != id]
        return {"ok": True} if n else {"ok": False, "error": "that rule does not exist"}

    def _values(self, ctx, now, chan, m):
        """Template values for a message m (empty for a schedule)."""
        t = datetime.datetime.fromtimestamp(now, _london())
        v = {"time": t.strftime("%H:%M"), "date": t.strftime("%d/%m/%Y"), "channel": chan}
        for k in ("nodes", "repeaters"): v[k] = _number(ctx.get(k))
        for k in ("hops", "snr", "rssi"): v[k] = _number(m.get(k))
        for k in ("sender", "repeater"): v[k] = m[k][:64] if isinstance(m.get(k), str) and _clean(m[k]) else "?"
        return v

    def preview(self, rule):
        """Render a rule's message with sample values. {"ok", "text", "bytes", "cut"} or {"ok": False, "error"}."""
        try:
            if not isinstance(rule, dict): raise ValueError("the rule is not valid")
            template = _template(rule.get("text"), "schedule" if rule.get("kind") == "schedule" else "reply")
        except ValueError as e:
            return {"ok": False, "error": str(e)}
        chans = rule.get("chans")
        chan = chans[0] if isinstance(chans, list) and chans else rule.get("chan")
        sample = {"sender": "Alice", "hops": 2, "snr": 7.5, "rssi": -92, "repeater": "Sample repeater"}
        text, cut = render(template, self._values(self._ctx(), self.clock(), chan if isinstance(chan, str) and chan else "Public", sample))
        return {"ok": True, "text": text, "bytes": len(text.encode("utf-8")), "cut": cut}

    def log(self, limit=100):
        """Newest first: {"ts", "rule", "chan", "text", "ok", "error"}."""
        if isinstance(limit, bool) or not isinstance(limit, int): limit = 100
        with self.lock:
            rows = self.db.execute("SELECT ts, rule, chan, text, ok, error FROM auto_log ORDER BY rowid DESC LIMIT ?", (max(1, min(limit, LOG_ROWS)),)).fetchall()
        return [{"ts": r[0], "rule": r[1], "chan": r[2], "text": r[3], "ok": bool(r[4]), "error": r[5]} for r in rows]

    def _record(self, now, rid, chan, text, error):
        """Log one attempt and note it on the rule."""
        with self.lock:
            self.db.execute("INSERT INTO auto_log(ts, rule, chan, text, ok, error) VALUES(?,?,?,?,?,?)", (int(now), rid, chan, text, int(not error), error))
            self.db.execute("DELETE FROM auto_log WHERE rowid <= (SELECT MAX(rowid) FROM auto_log) - ?", (LOG_ROWS,))
            if error == CAPPED: self.db.execute("UPDATE auto_rules SET last_error=? WHERE id=?", (error, rid))
            else: self.db.execute("UPDATE auto_rules SET last_fire=?, fires=fires+?, last_error=? WHERE id=?", (int(now), int(not error), error, rid))
            self.db.commit()

    def _room(self, now, q, cap):
        """Drop times older than an hour; is there room for one more?"""
        while q and now - q[0] >= 3600: q.popleft()
        return len(q) < cap

    def _forget(self, now):
        """Keep the in-memory tables small."""
        for d, age in ((self.sent, ECHO), (self.seen, 3600)):
            for k in [k for k, t in d.items() if now - t >= age]: del d[k]
        for k in [k for k, until in self.cool.items() if until <= now]: del self.cool[k]

    def on_message(self, m):
        """Queue a reply to a received channel message if a rule asks for one. Never sends by itself; never raises."""
        try: self._on_message(m)
        except Exception as e: self._complain("on_message", e)

    @staticmethod
    def _complain(where, e):
        """A fault here must not stop the host's threads; leave a trace for its journal."""
        print("automations: %s failed: %s" % (where, type(e).__name__), flush=True)

    def _on_message(self, m):
        """The checks behind on_message."""
        if not isinstance(m, dict) or m.get("dir") != "rx": return
        now = self.clock(); ts, mid = m.get("ts"), m.get("id")
        if isinstance(ts, bool) or not isinstance(ts, (int, float)) or not abs(now - ts) <= FRESH: return
        if isinstance(mid, bool) or not isinstance(mid, (int, str)): return
        chan, sender, text, region = m.get("chan"), m.get("sender"), m.get("text"), m.get("region") or ""
        if not all(isinstance(x, str) for x in (chan, sender, text, region)): return
        sender, text = _clean(sender)[:64], text.strip()
        if not sender or not text or len(text) > 400: return
        ctx = self._ctx()
        if not self._on(ctx): return
        own = ctx.get("own_senders")
        if not isinstance(own, (list, tuple, set)): return        # without our own names a loop cannot be ruled out
        if sender.casefold() in {_clean(s).casefold() for s in own}: return
        folded, first = text.casefold(), text.split()[0].casefold()
        with self.lock:
            self._forget(now)
            if mid in self.seen: return
            self.seen[mid] = now
            if folded in self.sent: return
            rules = [r for r in self._rows() if r["kind"] == "reply"]
            if any(looks_like(r["spec"]["text"], text) for r in rules): return
            for r in rules:
                s = r["spec"]
                words = {t.casefold() for t in s["triggers"]}
                if not r["enabled"] or chan not in s["chans"] or not (folded in words or (s["prefix"] and first in words)): continue
                rid, key = r["id"], (r["id"], sender.casefold())
                if key in self.cool: return
                if not (self._room(now, self.rule_times[rid], s["max_per_hour"]) and self._room(now, self.reply_times, REPLY_CAP) and self._room(now, self.auto_times, AUTO_CAP)): return
                out, _ = render(s["text"], self._values(ctx, now, chan, dict(m, sender=sender)))
                if not out: return
                self.cool[key] = now + s["cooldown_s"]
                for q in (self.rule_times[rid], self.reply_times, self.auto_times): q.append(now)     # reserved now, so a burst cannot overshoot
                self.queue.append({"due": now + 2 + 3 * self.rand(), "rule": rid, "who": "auto:" + s["name"], "chan": chan, "region": region, "text": out})
                return                                            # one message, one reply

    def tick(self, now=None):
        """Send whatever is due. Call once a second; never raises."""
        try: self._tick(self.clock() if now is None else now)
        except Exception as e: self._complain("tick", e)

    def _slot(self, rule, now):
        """The marker of a scheduled run that is due now and not yet done, else None."""
        s = rule["spec"]; done = s.get("done"); anchor = s.get("anchor", rule["created"])
        if "every_minutes" in s:
            step = s["every_minutes"] * 60; k = math.floor((now - anchor) / step); at = anchor + k * step
            return at if k >= 1 and now - at <= GRACE and (done is None or done < at) else None
        hour, minute = int(s["at"][:2]), int(s["at"][3:])
        today = datetime.datetime.fromtimestamp(now, _london()).date()
        for day in (today, today - datetime.timedelta(days=1)):                  # yesterday: a late-evening run seen just after midnight
            # fold=0: a repeated time runs at its first occurrence, a time skipped by the clocks going forward runs an hour later
            at = datetime.datetime(day.year, day.month, day.day, hour, minute, tzinfo=_london()).timestamp()
            if day.weekday() in s["days"] and at >= anchor and 0 <= now - at <= GRACE and (done is None or done < day.isoformat()): return day.isoformat()
        return None

    def _tick(self, now):
        """Claim what is due under the lock, then send with the lock released."""
        ctx = self._ctx(); on = self._on(ctx); work = []; capped = []
        with self.lock:
            rows = {r["id"]: r for r in self._rows()}
            if not on: self.queue = []
            for r in rows.values():
                if r["kind"] != "schedule" or not r["enabled"]: continue
                slot = self._slot(r, now)
                if slot is None: continue
                s = r["spec"]; s["done"] = slot                            # marked before sending: a fault can lose a run but not repeat it
                self.db.execute("UPDATE auto_rules SET spec=? WHERE id=?", (json.dumps(s), r["id"])); self.db.commit()
                if not on: continue
                out, _ = render(s["text"], self._values(ctx, now, s["chan"], {}))
                item = {"rule": r["id"], "who": "auto:" + s["name"], "chan": s["chan"], "region": s["region"], "text": out}
                if not out: continue
                if not self._room(now, self.auto_times, AUTO_CAP): capped.append(item); continue
                self.auto_times.append(now); work.append(item)
            for q in [q for q in self.queue if q["due"] <= now]:
                self.queue.remove(q)
                r = rows.get(q["rule"])
                if r and r["enabled"] and now - q["due"] <= FRESH: work.append(q)
        for item in capped: self._record(now, item["rule"], item["chan"], item["text"], CAPPED)
        for item in work:
            if not self._on(self._ctx()): break                             # switched off while an earlier one was being sent
            with self.lock: self.sent[item["text"].casefold()] = now
            try:
                res = self.send(item["who"], item["chan"], item["region"], item["text"])
                error = "" if isinstance(res, dict) and res.get("ok") is True else str((res.get("error") if isinstance(res, dict) else "") or "sending failed")[:200]
            except Exception as e:
                error = ("sending failed: %s" % e)[:200]
            self._record(now, item["rule"], item["chan"], item["text"], error)

# ---------------------------------------------------------------- notifications
TOKEN_RX = re.compile(r"[0-9]{5,20}:[A-Za-z0-9_-]{30,60}")
CHAT_RX = re.compile(r"-?[0-9]{1,20}|@[A-Za-z][A-Za-z0-9_]{3,31}")
ADDR_RX = re.compile(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]{1,64}@[A-Za-z0-9-]{1,63}(\.[A-Za-z0-9-]{1,63})*")
HOST_RX = re.compile(r"[A-Za-z0-9.:-]{1,253}")
SECRETS = {"telegram": "token", "email": "password"}

def _section(cfg, name):
    """One section of the settings as a dict (missing counts as empty), or ValueError."""
    s = cfg.get(name) if isinstance(cfg, dict) else None
    if not isinstance(cfg, dict) or not (s is None or isinstance(s, dict)): raise ValueError("the notification settings are not valid")
    return s or {}

def _field(s, key, what, hi=256, rx=None):
    """An optional one-line string (blank allowed) that matches rx when given."""
    v = s.get(key, "")
    if v is None: v = ""
    if not isinstance(v, str) or len(v) > hi or CTRL_RX.search(v) or (v and rx and not rx.fullmatch(v)): raise ValueError("%s is not valid" % what)
    return v

def _telegram(cfg):
    """The checked Telegram section."""
    s = _section(cfg, "telegram")
    chat = s.get("chat_id", "")
    if isinstance(chat, int) and not isinstance(chat, bool): s = dict(s, chat_id=str(chat))
    out = {"enabled": _flag(s.get("enabled", False), "telegram enabled"), "token": _field(s, "token", "the bot token", 90, TOKEN_RX), "chat_id": _field(s, "chat_id", "the chat id", 40, CHAT_RX)}
    if out["enabled"] and not (out["token"] and out["chat_id"]): raise ValueError("Telegram needs a bot token and a chat id")
    return out

def _email(cfg):
    """The checked e-mail section."""
    s = _section(cfg, "email")
    security = s.get("security", "starttls")
    if security not in ("starttls", "tls"): raise ValueError("e-mail security is 'starttls' or 'tls'")
    to = s.get("to") or []
    if not isinstance(to, list) or len(to) > 5 or not all(isinstance(a, str) and len(a) <= 254 and ADDR_RX.fullmatch(a) for a in to): raise ValueError("give up to 5 valid recipient addresses")
    out = {"enabled": _flag(s.get("enabled", False), "e-mail enabled"), "host": _field(s, "host", "the mail server", 253, HOST_RX),
           "port": _whole(s.get("port", 465 if security == "tls" else 587), "the port", 1, 65535), "security": security,
           "user": _field(s, "user", "the user name", 254), "password": _field(s, "password", "the password", 256), "from": _field(s, "from", "the sender address", 254, ADDR_RX), "to": list(to)}
    if out["enabled"]:
        if not (out["host"] and out["from"] and out["to"]): raise ValueError("e-mail needs a server, a sender address and a recipient")
        if out["user"] and not out["password"]: raise ValueError("enter the password (it must be typed again when the server or user name changes)")
    return out

def check_notify(cfg):
    """(clean settings, None) or (None, error). Run it on the result of merge_notify, so that kept secrets are present."""
    try: return {"telegram": _telegram(cfg), "email": _email(cfg)}, None
    except ValueError as e: return None, str(e)

def redact_notify(cfg):
    """The settings safe to show: secrets blanked, with token_set and password_set."""
    out = {}
    for name, key in SECRETS.items():
        s = cfg.get(name) if isinstance(cfg, dict) else None
        s = dict(s) if isinstance(s, dict) else {}
        s[key + "_set"] = bool(s.get(key)); s[key] = ""
        out[name] = s
    return out

def merge_notify(old, new):
    """`new` over `old`; a blank secret keeps the stored one, except that a mail password never follows a new server or user name."""
    if not isinstance(new, dict): return new
    out = dict(new)
    for name, key in SECRETS.items():
        o = old.get(name) if isinstance(old, dict) else None
        o = o if isinstance(o, dict) else {}
        n = new.get(name)
        if n is None: out[name] = dict(o); continue
        if not isinstance(n, dict): continue                      # left for check_notify to refuse
        m = dict(o, **n)
        if n.get(key) in (None, ""):
            moved = name == "email" and any(str(m.get(k) or "").lower() != str(o.get(k) or "").lower() for k in ("host", "user"))
            m[key] = "" if moved else o.get(key, "")
        out[name] = m
    return out

def _scrub(message, *secrets):
    """An error string with every form of the secrets removed."""
    out = str(message)
    for s in secrets:
        if not s: continue
        if len(s) < 4 and s in out: return "sending failed"
        for form in (s, urllib.parse.quote(s, safe=""), base64.b64encode(s.encode("utf-8", "ignore")).decode()):
            out = out.replace(form, "[hidden]")
    return _clean(out)[:200]

def _body(text, n):
    """Message body: line breaks kept, other control characters removed."""
    return "\n".join(CTRL_RX.sub(" ", line) for line in str(text).replace("\r\n", "\n").replace("\r", "\n").split("\n"))[:n]

def _post(url, data, headers, timeout):
    """(status, body) of an HTTPS POST."""
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data=data, headers=headers), timeout=timeout) as r: return r.status, r.read(4096)
    except urllib.error.HTTPError as e:
        return e.code, e.read(4096)

def send_telegram(cfg, title, text, http=None):
    """Send by Telegram. None, or an error string. http(url, data, headers, timeout) -> (status, body) replaces the network."""
    token = ""
    try:
        c = _telegram(cfg); token = c["token"]
        if not (token and c["chat_id"]): return "Telegram is not set up"
        data = json.dumps({"chat_id": c["chat_id"], "text": _body("%s\n%s" % (_clean(title)[:120], text), 4000)}).encode()
        status, reply = (http or _post)("https://api.telegram.org/bot%s/sendMessage" % token, data, {"Content-Type": "application/json"}, 10)
        try: r = json.loads(reply)
        except (ValueError, TypeError): r = None
        if status == 200 and isinstance(r, dict) and r.get("ok") is True: return None
        why = r.get("description") if isinstance(r, dict) else ""
        return _scrub("Telegram refused the message (%s) %s" % (status, why or ""), token, token.partition(":")[2])
    except Exception as e:
        return _scrub("could not send by Telegram: %s" % e, token, token.partition(":")[2])

def send_email(cfg, title, text, smtp=None):
    """Send by e-mail over verified TLS. None, or an error string. `smtp` replaces the smtplib module."""
    c = {}
    try:
        c = _email(cfg)
        if not (c["host"] and c["from"] and c["to"]) or (c["user"] and not c["password"]): return "e-mail is not set up"
        msg = EmailMessage()
        msg["Subject"] = _clean(title)[:120]; msg["From"] = c["from"]; msg["To"] = ", ".join(c["to"])
        msg["Date"] = email.utils.formatdate(); msg["Message-ID"] = email.utils.make_msgid(domain=c["from"].rpartition("@")[2])
        msg.set_content(_body(text, 4000))
        lib = smtp or smtplib; ctx = ssl.create_default_context()
        server = lib.SMTP_SSL(c["host"], c["port"], timeout=10, context=ctx) if c["security"] == "tls" else lib.SMTP(c["host"], c["port"], timeout=10)
        try:
            if c["security"] == "starttls": server.starttls(context=ctx)       # raises if the server has none: never plain text
            if c["user"]: server.login(c["user"], c["password"])
            server.send_message(msg)
        finally:
            try: server.quit()
            except Exception: pass
        return None
    except Exception as e:
        pw, user = c.get("password", ""), c.get("user", "")
        auth = base64.b64encode(("\0%s\0%s" % (user, pw)).encode("utf-8", "ignore")).decode() if pw else ""
        return _scrub("could not send the e-mail: %s" % e, auth, pw)

class Deliver:
    """Send one alert to every enabled channel, without repeats and within an hourly limit. Blocks: call it off the main loop."""
    def __init__(self, rate_per_hour=30, clock=time.time, http=None, smtp=None):
        self.rate, self.clock, self.http, self.smtp = rate_per_hour, clock, http, smtp
        self.lock = threading.Lock(); self.times = collections.deque(); self.recent = {}

    def send(self, cfg, title, text, level="warn"):
        """{"telegram": None|error, "email": None|error}; None also for a channel that is not enabled. `level` does not change delivery."""
        out = {"telegram": None, "email": None}
        on = [n for n in out if isinstance(cfg, dict) and isinstance(cfg.get(n), dict) and cfg[n].get("enabled") is True]
        if not on: return out
        now = self.clock(); key = (str(title), str(text))
        with self.lock:
            for k in [k for k, t in self.recent.items() if now - t >= 300]: del self.recent[k]
            while self.times and now - self.times[0] >= 3600: self.times.popleft()
            why = "not sent: the same alert went in the last 5 minutes" if key in self.recent else "not sent: the hourly alert limit was reached" if len(self.times) >= self.rate else None
            if why: return dict(out, **{n: why for n in on})
            self.recent[key] = now; self.times.append(now)
        if "telegram" in on: out["telegram"] = send_telegram(cfg, title, text, self.http)
        if "email" in on: out["email"] = send_email(cfg, title, text, self.smtp)
        return out
