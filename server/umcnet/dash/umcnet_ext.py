"""UMC Net dashboard 2.44: joins the planning, automation, notification, insight and Meshtastic modules to the dashboard.

umcnet_dash.py calls attach(globals()) once and then only the hooks below, so the dashboard keeps working if a feature here is
switched off. The settings of these features hold secrets (bot token, mail and broker passwords), so they live in their own file
(ext.json, mode 600) and never pass through the overview the page polls. Everything that transmits or sends anything out is off
until the administrator switches it on.
"""
import json, os, re, sys, threading, time
import umcnet_auto as AUTO
import umcnet_insight as INS
import umcnet_mtastic as MT
import umcnet_rf as RF

G = {}                       # the dashboard's globals: read at call time, so a changed setting or a test's stand-in is seen
S = {"auto": None, "mt": None, "bridge": None, "terrain": None, "deliver": None, "conn": None, "mt_status": {}}
LOCK = threading.RLock()
RF_SLOT = threading.BoundedSemaphore(1)          # one terrain calculation at a time: it is all processor work
WATCH_DEFAULT = {"fav_silent": True, "fav_silent_hours": 12, "battery": True, "congestion": True, "congestion_pct": 25, "mentions": []}
DEFAULT = {"automations": {"enabled": False}, "watch": WATCH_DEFAULT, "notify": {}, "meshtastic": {}}
CONF = json.loads(json.dumps(DEFAULT))
ALIAS_RX = re.compile(r"^[^\x00-\x1f\x7f-\x9f\u200b-\u200f\u2028-\u202e\u2066-\u2069\ufeff]{1,40}$")
WATCH_COOLDOWN = 12 * 3600

def path(): return os.path.join(G["CFG"]["data"], "ext.json")

def attach(g):
    G.clear(); G.update({"_": g}); G["CFG"] = g["CFG"]

def d(name): return G["_"][name]

# ---------------------------------------------------------------- settings
def load():
    try: raw = json.load(open(path()))
    except Exception: raw = {}
    new = json.loads(json.dumps(DEFAULT))
    if isinstance(raw, dict):
        for k in new:
            if isinstance(raw.get(k), dict): new[k].update(raw[k])
    clean, err = AUTO.check_notify(new["notify"]); new["notify"] = clean if not err else AUTO.check_notify({})[0]
    clean, err = MT.check_config(new["meshtastic"]); new["meshtastic"] = clean if not err else MT.check_config({})[0]
    w, err = check_watch(new["watch"]); new["watch"] = w if not err else dict(WATCH_DEFAULT)
    new["automations"] = {"enabled": new["automations"].get("enabled") is True}
    with LOCK: CONF.clear(); CONF.update(new)

def save():
    tmp = path() + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f: json.dump(CONF, f, indent=1, sort_keys=True)
    os.replace(tmp, path())

def check_watch(v):
    if not isinstance(v, dict): return None, "watch must be an object"
    out = json.loads(json.dumps(WATCH_DEFAULT))
    for k in ("fav_silent", "battery", "congestion"):
        if k in v:
            if not isinstance(v[k], bool): return None, "%s must be true or false" % k
            out[k] = v[k]
    for k, lo, hi in (("fav_silent_hours", 1, 720), ("congestion_pct", 5, 100)):
        if k in v:
            n = None if isinstance(v[k], bool) else d("finite_int")(v[k])
            if n is None or not lo <= n <= hi: return None, "%s must be a whole number from %d to %d" % (k, lo, hi)
            out[k] = n
    m = v.get("mentions", [])
    if not isinstance(m, list) or len(m) > 10 or not all(isinstance(x, str) and 2 <= len(x.strip()) <= 30 for x in m): return None, "mentions: up to 10 words of 2 to 30 characters"
    out["mentions"] = [x.strip() for x in m]
    return out, None

def view():
    """The settings as the administrator's page sees them: no stored secret ever goes back to a browser."""
    with LOCK: return {"automations": dict(CONF["automations"]), "watch": json.loads(json.dumps(CONF["watch"])), "notify": AUTO.redact_notify(CONF["notify"]), "meshtastic": MT.redact_config(CONF["meshtastic"])}

def update(patch):
    """Validate every part first, then apply all or nothing. Returns an error text or None."""
    if not isinstance(patch, dict): return "not a settings object"
    with LOCK:
        new = json.loads(json.dumps(CONF)); mt_changed = False
        if "automations" in patch:
            a = patch["automations"]
            if not isinstance(a, dict) or not isinstance(a.get("enabled"), bool): return "automations.enabled must be true or false"
            new["automations"] = {"enabled": a["enabled"]}
        if "watch" in patch:
            w, err = check_watch(patch["watch"])
            if err: return err
            new["watch"] = w
        for key, merge, check in (("notify", AUTO.merge_notify, AUTO.check_notify), ("meshtastic", MT.merge_config, MT.check_config)):
            if key not in patch: continue
            if not isinstance(patch[key], dict): return "%s must be an object" % key
            merged = merge(CONF[key], patch[key])
            if isinstance(merged, tuple):
                if merged[1]: return merged[1]
                merged = merged[0]
            clean, err = check(merged)
            if err: return err
            if key == "meshtastic": mt_changed = clean != CONF[key]
            new[key] = clean
        CONF.clear(); CONF.update(new); save()
    if mt_changed: mt_restart()
    return None

# ---------------------------------------------------------------- start and the once-a-second loop
def init():
    """Tables, settings and helpers. Called after the dashboard has opened its database."""
    db, lock = d("DB"), d("LOCK")
    with lock: db.execute("CREATE TABLE IF NOT EXISTS node_prefs(key TEXT PRIMARY KEY, alias TEXT NOT NULL DEFAULT '', fav INTEGER NOT NULL DEFAULT 0, ts INTEGER)")
    load()
    S["terrain"] = RF.Terrain(os.path.join(G["CFG"]["data"], "terrain"))
    S["deliver"] = AUTO.Deliver()
    S["auto"] = AUTO.Automations(db, lock, auto_send, auto_context); S["auto"].init()
    S["mt"] = MT.Mtastic(db, lock, time.time)
    if hasattr(S["mt"], "init"): S["mt"].init()

def start():
    threading.Thread(target=loop, daemon=True, name="ext").start()
    mt_restart()

def loop():
    last_watch = 0
    while True:
        time.sleep(1)
        try: S["auto"].tick()
        except Exception as e: sys.stderr.write("automations: %s\n" % e)
        if time.time() - last_watch > 300:
            last_watch = time.time()
            try: watch_alerts()
            except Exception as e: sys.stderr.write("watch: %s\n" % e)

def auto_send(who, chan, region, text): return d("send_message")(who, chan, region, text)

def auto_context():
    now = time.time(); conf = d("CONF")
    with d("LOCK"):
        nodes = sum(1 for n in d("NODES").values() if now - n["last"] < 86400)
        reps = sum(1 for x in d("DEV").values() if x["last"] and now - x["last"] < conf["stale_minutes"] * 60)
    own = {conf["messages"]["sender"]} | {u.get("sender") for u in conf["web_users"].values() if u.get("sender")}
    with LOCK: a = dict(CONF["automations"])
    return {"automations": a, "own_senders": sorted(own), "nodes": nodes, "repeaters": reps}

def on_message(m):
    """A channel message was heard for the first time. Never raises: it runs inside the packet handler."""
    try: S["auto"] and S["auto"].on_message(m)
    except Exception as e: sys.stderr.write("automations: %s\n" % e)
    try: S["bridge"] and S["bridge"].from_mc(m)
    except Exception as e: sys.stderr.write("bridge: %s\n" % e)
    try:
        words = CONF["watch"]["mentions"]; text = str(m.get("text") or "")
        hit = next((w for w in words if re.search(r"(?<!\w)%s(?!\w)" % re.escape(w), text, re.I)), None)
        if hit and time.time() - (m.get("ts") or 0) < 600 and once("mention:%s:%s" % (m.get("sender"), hit.lower()), 300):
            d("send_alert")("%s was mentioned" % hit, "%s in %s: %s" % (m.get("sender") or "someone", m.get("chan"), text[:200]), "ok", "mention")
    except Exception as e: sys.stderr.write("mention: %s\n" % e)

ONCE = {}
def once(key, gap, now=None):
    """True at most once per gap seconds for one key."""
    now = now or time.time()
    with LOCK:
        if now - ONCE.get(key, 0) < gap: return False
        if len(ONCE) > 2000:
            for k in [k for k, t in ONCE.items() if now - t > 86400]: del ONCE[k]
            if len(ONCE) > 2000: ONCE.clear()
        ONCE[key] = now; return True

def deliver(title, text, level):
    """Telegram and e-mail copies of an alert, off the caller's thread."""
    with LOCK: cfg = json.loads(json.dumps(CONF["notify"]))
    if not S["deliver"] or not any(isinstance(c, dict) and c.get("enabled") for c in cfg.values()): return
    def go():
        for ch, err in (S["deliver"].send(cfg, title, text, level) or {}).items():
            if err: d("event")("warn", "could not send an alert by %s: %s" % (ch, err))
    threading.Thread(target=go, daemon=True).start()

# ---------------------------------------------------------------- favourites, names of our own, and what is watched
def prefs():
    with d("LOCK"): return {k: {"alias": a, "fav": bool(f)} for k, a, f in d("DB").execute("SELECT key, alias, fav FROM node_prefs").fetchall()}

def pref_set(who, key, body):
    key = str(key or "").upper()
    if not re.match(r"^[0-9A-F]{64}$", key): return {"ok": False, "error": "id is the node's 64 character key"}
    if key not in d("NODES") and key not in d("DEV"): return {"ok": False, "error": "that node has not been heard"}
    cur = prefs().get(key, {"alias": "", "fav": False}); alias, fav = body.get("alias", cur["alias"]), body.get("fav", cur["fav"])
    if not isinstance(fav, bool): return {"ok": False, "error": "fav must be true or false"}
    if not isinstance(alias, str): return {"ok": False, "error": "the name must be text"}
    alias = alias.strip()
    if alias and not ALIAS_RX.match(alias): return {"ok": False, "error": "a name is 1 to 40 characters"}
    with d("LOCK"):
        if alias or fav: d("DB").execute("INSERT INTO node_prefs(key,alias,fav,ts) VALUES(?,?,?,?) ON CONFLICT(key) DO UPDATE SET alias=excluded.alias, fav=excluded.fav, ts=excluded.ts", (key, alias, int(fav), int(time.time())))
        else: d("DB").execute("DELETE FROM node_prefs WHERE key=?", (key,))
    d("audit")(who, "node name and favourite", key[:12], "%s%s" % (alias or "no name", ", favourite" if fav else ""))
    return {"ok": True, "id": key, "alias": alias, "fav": fav}

def node_name(key, pf=None):
    p = (pf if pf is not None else prefs()).get(key) or {}
    return p.get("alias") or (d("DEV").get(key) or {}).get("name") or (d("NODES").get(key) or {}).get("name") or key[:8]

def watch_alerts(now=None):
    """Favourites gone quiet, low batteries, a congested channel. One alert when it starts, one when it is over."""
    now = now or time.time(); w = CONF["watch"]; pf = prefs(); conf = d("CONF"); states = []
    if now - d("START") < 900: return                       # after a restart nothing has been heard yet: that is not silence
    if w["fav_silent"]:
        for k, p in pf.items():
            last = max((d("NODES").get(k) or {}).get("last") or 0, (d("DEV").get(k) or {}).get("last") or 0)
            if p["fav"] and last: states.append(("fav:" + k, now - last > w["fav_silent_hours"] * 3600, now - last < 3600, "%s has not been heard" % node_name(k, pf), "last heard %.0f hours ago" % ((now - last) / 3600), "%s is heard again" % node_name(k, pf)))
    with d("LOCK"): devs = [dict(x) for x in d("DEV").values() if x.get("last") and now - x["last"] < conf["stale_minutes"] * 60]
    if w["battery"]:
        for x in devs:
            mv = d("finite_num")((x.get("stats") or {}).get("battery_mv"))
            if mv and mv > 1000: states.append(("lowbat:" + x["id"], mv < conf["battery_low_mv"], mv > conf["battery_low_mv"] + 100, "Low battery on %s" % node_name(x["id"], pf), "%.2f V" % (mv / 1000), "Battery recovered on %s" % node_name(x["id"], pf)))
    if w["congestion"]:
        for r in d("airtime_view")(1, now).get("devices", []):
            pct = sum(p[1] + p[2] for p in r["points"]) / max(1, len(r["points"]))
            states.append(("busy:" + r["id"], pct > w["congestion_pct"], pct < w["congestion_pct"] * 0.8, "The channel is congested at %s" % node_name(r["id"], pf), "%.0f%% of the last hour was in use" % pct, "The channel is clear again at %s" % node_name(r["id"], pf)))
    for key, bad, good, title, text, back in states:
        cur = d("alert_get")("ext:" + key); active = bool(cur and cur[0] == "active")
        if bad and not active and (not cur or now - cur[1] > WATCH_COOLDOWN): d("alert_put")("ext:" + key, "active", int(now)); d("send_alert")(title, text, "warn", "watch")
        elif active and good: d("alert_put")("ext:" + key, "clear", int(now)); d("send_alert")(back, text, "ok", "watch")

# ---------------------------------------------------------------- network insight
def insight():
    now = time.time(); net = d("network_view")(d("CONF")["map_hours"]); pf = prefs()
    nodes = {n["key"]: {"name": node_name(n["key"], pf), "kind": n["type"], "ours": bool(n["info"])} for n in net["nodes"]}
    links = {}
    for l in net["confirmed"]:
        a, b = resolve(l["a"], nodes), resolve(l["b"], nodes)
        if a and b and a != b: links[tuple(sorted((a, b)))] = {"a": a, "b": b, "snr": l["snr"], "n": 1, "last": l["last"], "confirmed": True}
    for l in net["links"]:
        k = tuple(sorted((l["recv"], l["node"])))
        if l["hops"] == 0 and k[0] != k[1] and k[0] in nodes and k[1] in nodes and k not in links: links[k] = {"a": k[0], "b": k[1], "snr": l["snr"], "n": l["n"], "last": l["last"], "confirmed": True}
    top = INS.topology(nodes, list(links.values()))
    neigh = {}
    for a, b in links: neigh[a] = neigh.get(a, 0) + 1; neigh[b] = neigh.get(b, 0) + 1
    air = {r["id"]: r for r in d("airtime_view")(24, now).get("devices", [])}; reps = []
    with d("LOCK"): devs = [dict(x) for x in d("DEV").values()]
    for x in sorted(devs, key=lambda x: (x.get("name") or x["id"]).lower()):
        st = x.get("stats") or {}; a = air.get(x["id"]); fresh = bool(x.get("last")) and now - x["last"] < d("CONF")["stale_minutes"] * 60
        with d("LOCK"): sig = [v[1] for v in d("SIGNAL").get(x["id"], ()) if now - v[0] < 86400 and v[1] is not None]
        num = lambda k: d("finite_num")(st.get(k)); mv = num("battery_mv")
        h = INS.health({"online": fresh and x.get("status") != "offline", "silent_min": (now - x["last"]) / 60 if x.get("last") else None, "battery_mv": mv if mv and mv > 1000 else None, "mains": None if mv and mv > 1000 else True,
                        "duty_tx_pct": a["tx_avg"] if a else None, "noise_floor": num("noise_floor"), "snr_median": d("_median")(sig) if sig else None, "skew_s": x.get("skew"), "reboots_7d": reboots(x["id"], now),
                        "neighbours": neigh.get(x["id"]), "errors": None, "queue_len": num("queue_len")})
        c = INS.congestion([(p[0], p[1] + p[2]) for p in a["points"]]) if a else None
        reps.append({"id": x["id"], "name": node_name(x["id"], pf), "health": h, "congestion": c, "neighbours": neigh.get(x["id"], 0), "tx_avg": a["tx_avg"] if a else None, "battery_mv": mv, "noise_floor": num("noise_floor"), "firmware": x.get("fw", ""), "radio": x.get("radio", ""), "uptime": num("uptime_secs")})
    big = [[nodes[i]["name"] for i in part[:30] if i in nodes] for part in top["parts"][:10]]
    return {"now": now, "nodes": len(nodes), "links": len(links), "parts": [{"n": len(p), "names": b} for p, b in zip(top["parts"], big)], "single_points": top["single_points"][:20], "bridges": [dict(b, a_name=node_name(b["a"], pf), b_name=node_name(b["b"], pf)) for b in top["bridges"][:30]],
            "isolated": len(top["isolated"]), "load": top["load"][:12], "repeaters": reps}

def resolve(k, nodes):
    """A confirmed link may name a neighbour by the start of its key: use it only when exactly one known node fits."""
    k = str(k or "").upper()
    if k in nodes: return k
    hit = [n for n in nodes if n.startswith(k)] if len(k) >= 4 else []
    return hit[0] if len(hit) == 1 else None

def reboots(did, now):
    """Restarts in 7 days, from the changes of boot id in the airtime history; None when there is no history."""
    with d("LOCK"): rows = d("DB").execute("SELECT boot FROM airtime WHERE did=? AND ts>=? AND boot IS NOT NULL AND boot<>'' ORDER BY ts", (did, int(now) - 7 * 86400)).fetchall()
    return sum(1 for a, b in zip(rows, rows[1:]) if a != b) if rows else None

def timeline(key, days=7):
    """When a node was heard, hour by hour, as stretches of presence."""
    now = int(time.time()); since = now - days * 86400; d("traffic_flush")()
    with d("LOCK"): rows = d("DB").execute("SELECT DISTINCT h FROM traffic WHERE node=? AND h>=? ORDER BY h", (key, since)).fetchall()
    return dict(INS.timeline([r[0] + 1800 for r in rows], since, now, 2 * 3600), since=since, now=now) if rows else {"segments": [], "since": since, "now": now}

def report_pdf():
    v = insight(); now = int(v["now"]); cut = now - 7 * 86400; d("traffic_flush")()
    with d("LOCK"):
        traffic = d("DB").execute("SELECT h, SUM(n) FROM traffic WHERE h>=? GROUP BY h ORDER BY h", (cut,)).fetchall()
        msgs = d("DB").execute("SELECT COUNT(*) FROM messages WHERE seen>=?", (cut,)).fetchone()[0]
    checks = d("link_checks")(48)
    weak = [{"a": x["heard"], "b": x["hears"], "snr": x["snr"], "why": "heard one way only"} for x in checks["one_way"]] + [{"a": "others", "b": x["name"], "snr": x["hears_best"], "why": "hears %.0f dB worse than it is heard" % x["gap"]} for x in checks["deaf"]]
    data = {"title": d("CONF")["title"], "host": G["CFG"]["host"], "generated": now, "period_days": 7, "summary": [["Nodes heard", v["nodes"]], ["Direct links", v["links"]], ["Separate groups", len(v["parts"])], ["Packets in 7 days", sum(n for _, n in traffic)], ["Channel messages in 7 days", msgs]],
            "repeaters": [{"name": r["name"], "score": r["health"]["score"], "grade": r["health"]["grade"], "why": ", ".join(x["text"] for x in r["health"]["reasons"]) or "nothing against it", "neighbours": r["neighbours"], "transmit %": r["tx_avg"], "firmware": r["firmware"]} for r in v["repeaters"]],
            "single_points": [{"node": x["name"], "cuts off": x["cuts_off"], "who": ", ".join(x["names"])} for x in v["single_points"]], "weak_links": weak[:30], "traffic": traffic,
            "notes": ["A single point is a node whose loss would cut others off, judged only from direct radio links the repeaters reported.", "Scores leave out readings a repeater does not send."]}
    return INS.mesh_report(data)

def diagnostics_zip():
    o = d("overview")(); keep = {k: o.get(k) for k in ("version", "now", "started", "mqtt", "sys", "system", "count", "rates", "types", "heard_by", "latency", "ev_hour", "diagnostics", "backup")}
    devs = [{k: x.get(k) for k in ("id", "name", "model", "fw", "radio", "client", "status", "stats", "skew", "n_rx", "n_tx", "pm", "age", "types", "settings_error")} for x in o["devices"]]
    with d("LOCK"): tables = {t: d("DB").execute('SELECT COUNT(*) FROM "%s"' % t).fetchone()[0] for (t,) in d("DB").execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    return INS.diagnostic_zip({"overview.json": keep, "repeaters.json": devs, "settings.json": d("conf_redacted")(False), "features.json": view(), "tables.json": tables, "events.json": [{k: e.get(k) for k in ("t", "kind", "text")} for e in o["events"]], "broker-log.json": o["log"]})

# ---------------------------------------------------------------- planning
def rf_run(op, body):
    """One planning calculation. Returns (result, request) with the request cleaned, so a report shows what was really used."""
    opts, err = RF.check_opts(body.get("opts") or {})
    if err: return {"ok": False, "error": err}, None
    if not RF_SLOT.acquire(timeout=1): return {"ok": False, "error": "another calculation is running: try again in a few seconds"}, None
    try:
        t = S["terrain"]; t0 = time.time()
        if op == "link": r = RF.link(t, body.get("a"), body.get("b"), opts)
        elif op == "coverage": r = RF.coverage(t, body.get("site"), opts, body.get("radius_km", 15), body.get("rx_h", 2))
        else: r = RF.sites(t, body.get("area"), opts, existing_sites(), 5)
        r["secs"] = round(time.time() - t0, 1)
        return r, opts
    finally: RF_SLOT.release()

def existing_sites():
    out = []
    for n in d("network_view")(d("CONF")["map_hours"])["nodes"]:
        if n["type"] == 2 and n["lat"] is not None and n.get("info"): out.append({"name": n["name"], "lat": n["lat"], "lon": n["lon"], "h": 8})
    return out[:20]

def rf_pdf(op, body, r, opts):
    lab = lambda p: "%s (%.5f, %.5f), %.0f m above ground" % (str((p or {}).get("name") or "Point")[:40], p["lat"], p["lon"], p["h"])
    if op == "link": return INS.rf_report("link", {"a": lab(body["a"]), "b": lab(body["b"]), "opts": opts, "result": r})
    if op == "coverage": return INS.rf_report("coverage", {"site": lab(body["site"]), "opts": opts, "stats": r["stats"], "assumptions": r["assumptions"]})
    return INS.rf_report("sites", {"opts": opts, "rows": [{"lat": x["lat"], "lon": x["lon"], "ground m": x["ground_m"], "area km2": x["area_km2"], "score": x["score"], "why": x["why"]} for x in r["sites"]]})

# ---------------------------------------------------------------- Meshtastic
def mt_restart():
    """Close the present connection, if any, and open one for the settings as they are now."""
    with LOCK:
        cfg = json.loads(json.dumps(CONF["meshtastic"])); old = S["conn"]; S["conn"] = None; S["bridge"] = None
        S["mt_status"] = {"state": "off"}
        if old: old.stop()
        if not cfg.get("enabled"): return
        if hasattr(S["mt"], "configure"): S["mt"].configure(cfg)
        c = d("MqttConn")(cfg.get("user") or "", None, MT.topics(cfg), mt_publish, S["mt_status"], addr=(cfg["host"], cfg["port"]), tls=cfg["tls"], password=cfg.get("password") or "", tag="umcnet-mt-%s" % os.urandom(4).hex())
        S["conn"] = c
        if (cfg.get("bridge") or {}).get("enabled"): S["bridge"] = MT.Bridge(cfg, bridge_to_mc, bridge_to_mt, time.time)
    threading.Thread(target=c.run, daemon=True, name="meshtastic").start()

def mt_publish(topic, payload, retained=False):
    try:
        ev = S["mt"].on_publish(topic, payload, retained, time.time())
        if ev and S["bridge"]: S["bridge"].from_mt(ev)
    except Exception as e: sys.stderr.write("meshtastic: %s\n" % e)

def bridge_to_mc(chan, text):
    r = d("send_message")("meshtastic bridge", chan, "", text)
    return r

def bridge_to_mt(topic, payload):
    c = S["conn"]
    if not c or not c.up: return {"ok": False, "error": "not connected to the Meshtastic broker"}
    c.publish(topic, payload); return {"ok": True}

def mt_view(chan="", before=0):
    with LOCK: st = dict(S["mt_status"]); names = [c["name"] for c in CONF["meshtastic"].get("channels", [])]
    return {"status": st, "channels": names, "bridge": bool(S["bridge"]), "stats": S["mt"].stats(), "nodes": S["mt"].nodes(1000), "messages": S["mt"].messages(chan or None, 100, before or None)}

# ---------------------------------------------------------------- the web API
ANY_POSTS = ("/api/rf/link", "/api/rf/coverage", "/api/rf/sites")          # they only calculate: every login may use them

def post(h, p, body, who, role):
    """Handles a POST under this module's paths. True when it was ours."""
    J = lambda r, code=200: (h.send(code, json.dumps(r)), True)[1]
    if p in ANY_POSTS:
        op = p.rsplit("/", 1)[1]; r, opts = rf_run(op, body)
        if body.get("pdf") is True and r.get("ok"): return attachment(h, rf_pdf(op, body, r, opts), "application/pdf", "umc-%s.pdf" % op)
        return J(r)
    if not p.startswith("/api/ext/"): return False
    if role != "admin": return J({"ok": False, "error": "only the administrator can do that"}, 403)
    if p == "/api/ext/config":
        err = update(body.get("config")); d("audit")(who, "settings changed", "features", ",".join(k for k in (body.get("config") or {}) if isinstance(k, str))[:100] if isinstance(body.get("config"), dict) else "", not err)
        return J({"ok": not err, "error": err, "config": view()})
    if p == "/api/ext/node": return J(pref_set(who, body.get("id"), body))
    if p == "/api/ext/rule/save":
        r = S["auto"].save(who, body.get("rule"))
        d("audit")(who, "automation saved", str((body.get("rule") or {}).get("name", ""))[:40] if isinstance(body.get("rule"), dict) else "", r.get("error") or "ok", not r.get("error")); return J(r)
    if p == "/api/ext/rule/remove":
        r = S["auto"].remove(body.get("id"))
        d("audit")(who, "automation removed", str(body.get("id"))[:20], "", bool(r.get("ok"))); return J(r)
    if p == "/api/ext/rule/preview":
        return J(S["auto"].preview(body.get("rule")))
    if p == "/api/ext/notify/test":
        with LOCK: cfg = json.loads(json.dumps(CONF["notify"]))
        r = AUTO.Deliver().send(cfg, "Test from the UMC Net dashboard", "If you can read this, alerts reach you here.", "ok") or {}
        bad = {k: v for k, v in r.items() if v}; on = [k for k, c in cfg.items() if isinstance(c, dict) and c.get("enabled")]
        return J({"ok": bool(on) and not bad, "error": "; ".join("%s: %s" % x for x in bad.items()) if bad else "" if on else "switch on Telegram or e-mail and save first"})
    return J({"ok": False, "error": "not found"}, 404)

def attachment(h, data, ctype, name):
    h.send_response(200)
    for k, v in (("Content-Type", ctype), ("Content-Disposition", 'attachment; filename="%s"' % name), ("Cache-Control", "no-store"), ("X-Content-Type-Options", "nosniff"), ("Content-Length", str(len(data)))): h.send_header(k, v)
    h.end_headers(); h.wfile.write(data); return True

def get(h, p, q, role):
    """Handles a GET under this module's paths. True when it was ours."""
    if not p.startswith("/api/ext/"): return False
    J = lambda r, code=200: (h.send(code, json.dumps(r, default=str)), True)[1]
    day = time.strftime("%Y%m%d", time.gmtime())
    if p == "/api/ext/insight": return J(d("cached_view")("insight", insight, 60))
    if p == "/api/ext/prefs": return J(prefs())
    if p == "/api/ext/timeline":
        key = q.get("id", [""])[0].upper()
        return J(timeline(key, d("qnum")(q, "days", 7, 1, 30, True))) if re.match(r"^[0-9A-F]{64}$", key) else J({"error": "bad id"}, 400)
    if p == "/api/ext/meshtastic": return J(mt_view(q.get("chan", [""])[0][:40], d("qnum")(q, "before", 0, 0, 2 ** 53, True)))
    if p == "/api/ext/report.pdf": return attachment(h, report_pdf(), "application/pdf", "umc-mesh-report-%s.pdf" % day)
    if role != "admin": return J({"ok": False, "error": "only the administrator can see that"}, 403)
    if p == "/api/ext/config": return J(view())
    if p == "/api/ext/rules": return J({"enabled": CONF["automations"]["enabled"], "rules": S["auto"].list(), "log": S["auto"].log(50)})
    if p == "/api/ext/diagnostics.zip": return attachment(h, diagnostics_zip(), "application/zip", "umc-diagnostics-%s.zip" % day)
    if p == "/api/ext/backup": return backup_stream(h)
    if p in ("/api/ext/traffic.csv", "/api/ext/nodes.csv", "/api/ext/packets.csv", "/api/ext/messages.csv"): return attachment(h, csv_of(p.rsplit("/", 1)[1][:-4]), "text/csv; charset=utf-8", "umc-%s-%s.csv" % (p.rsplit("/", 1)[1][:-4], day))
    return J({"error": "not found"}, 404)

def csv_of(what):
    iso = lambda t: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t)) if t else ""
    pf = prefs()
    if what == "nodes":
        rows = [(k, node_name(k, pf), d("NODE_KIND").get(n["type"], "node"), n["lat"], n["lon"], iso(n.get("first")), iso(n["last"]), n["adverts"], "yes" if pf.get(k, {}).get("fav") else "") for k, n in list(d("NODES").items())]
        out = INS.safe_csv(("key", "name", "type", "lat", "lon", "first_heard_utc", "last_heard_utc", "adverts", "favourite"), rows)
    elif what == "packets":
        with d("LOCK"): pk = [dict(p) for p in d("PKTS")]
        keys = ("dname", "dir", "type", "flood", "hops", "len", "rssi", "snr"); out = INS.safe_csv(("time_utc",) + keys, [(iso(p.get("t")),) + tuple(p.get(k) for k in keys) for p in pk])
    elif what == "messages":
        with d("LOCK"): rows = d("DB").execute("SELECT ts,chan,region,sender,text,dir,hops,snr,rssi FROM messages ORDER BY id DESC LIMIT 20000").fetchall()
        out = INS.safe_csv(("time_utc", "channel", "region", "sender", "text", "direction", "hops", "snr", "rssi"), [(iso(r[0]),) + r[1:] for r in rows])
    else:
        d("traffic_flush")()
        with d("LOCK"): rows = d("DB").execute("SELECT h,node,rx,ptype,hops,n FROM traffic WHERE h>=? ORDER BY h DESC LIMIT 50000", (int(time.time()) - 30 * 86400,)).fetchall()
        out = INS.safe_csv(("hour_utc", "node", "node_key", "heard_by", "type", "hops", "packets"), [(iso(h), node_name(n, pf), n, node_name(r, pf), t, hp, c) for h, n, r, t, hp, c in rows])
    return out if isinstance(out, bytes) else out.encode("utf-8")

def backup_stream(h):
    """The newest nightly copy of the database, sent in pieces so a large one does not sit in memory."""
    folder = d("backup_dir")()
    try: names = sorted(n for n in os.listdir(folder) if d("BACKUP_RX").match(n))
    except OSError: names = []
    if not names: h.send(404, '{"error":"no backup has been made yet"}'); return True
    with open(os.path.join(folder, names[-1]), "rb") as f:
        h.send_response(200)
        for k, v in (("Content-Type", "application/vnd.sqlite3"), ("Content-Disposition", 'attachment; filename="%s"' % names[-1]), ("Cache-Control", "no-store"), ("Content-Length", str(os.fstat(f.fileno()).st_size))): h.send_header(k, v)
        h.end_headers()
        while True:
            b = f.read(262144)
            if not b: break
            h.wfile.write(b)
    return True
