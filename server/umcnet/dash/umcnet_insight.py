"""UMC Net insight: mesh topology, repeater health, airtime, presence, PDF reports, a scrubbed diagnostic zip and safe CSV.

Pure functions over plain data: the caller gathers it, nothing here reads files, the database or the network. Bad or missing
input is skipped, never raised. The PDF writer uses the built-in Helvetica fonts, so it embeds nothing.
Python standard library only."""
import io, ipaddress, json, math, re, time, zipfile, zlib
from collections import deque

def _num(v, lo=-1e15, hi=1e15):
    """v if it is a finite real number (not a bool) within the range, else None."""
    if isinstance(v, bool) or not isinstance(v, (int, float)): return None
    return v if lo <= v <= hi else None                                  # NaN fails both comparisons

def _list(v):
    """v as a list, or an empty one if it is not a list or tuple."""
    return list(v) if isinstance(v, (list, tuple)) else []

def _dict(v):
    """v if it is a dict, else an empty one."""
    return v if isinstance(v, dict) else {}

# ---------------------------------------------------------------- topology
LOAD_SOURCES = 200                                                       # betweenness is sampled above this many nodes
CUT_NAMES = 8

def _graph(nodes, links, include_inferred):
    """(sorted ids, neighbour index lists, {(i, j): best snr}) for the links that count, i < j."""
    ids = sorted((k for k in _dict(nodes) if isinstance(k, str)))
    at = {k: i for i, k in enumerate(ids)}
    edges = {}
    for l in _list(links):
        if not isinstance(l, dict) or not (l.get("confirmed") is True or include_inferred): continue
        a, b = l.get("a"), l.get("b")
        if not isinstance(a, str) or not isinstance(b, str) or a not in at or b not in at or a == b: continue
        e = (at[a], at[b]) if at[a] < at[b] else (at[b], at[a])
        snr, old = _num(l.get("snr"), -200, 200), edges.get(e)
        edges[e] = old if snr is None else snr if old is None else max(old, snr)
    adj = [[] for _ in ids]
    for i, j in sorted(edges): adj[i].append(j); adj[j].append(i)
    return ids, adj, edges

def _dfs(adj, root, tin, low, sub, order):
    """Iterative Tarjan walk of one component; returns {node: [children that its removal separates]} and the bridges."""
    cuts, bridges, base = {}, [], len(order)
    tin[root] = low[root] = base; order.append(root)
    stack = [(root, -1, iter(adj[root]))]
    while stack:
        v, parent, it = stack[-1]
        w = next(it, None)
        if w is None:
            stack.pop()
            if parent < 0: continue
            sub[parent] += sub[v]
            if low[v] < low[parent]: low[parent] = low[v]
            if low[v] >= tin[parent]: cuts.setdefault(parent, []).append(v)
            if low[v] > tin[parent]: bridges.append((parent, v))
        elif tin[w] < 0:
            tin[w] = low[w] = len(order); order.append(w)
            stack.append((w, v, iter(adj[w])))
        elif w != parent and tin[w] < low[v]:
            low[v] = tin[w]
    if len(cuts.get(root, ())) < 2: cuts.pop(root, None)               # a root only cuts if the walk left it twice
    return cuts, bridges

def _betweenness(adj):
    """Share (0-1) of the sampled shortest routes that pass through each node (Brandes, unweighted)."""
    n = len(adj)
    sources = range(n) if n <= LOAD_SOURCES else [i * n // LOAD_SOURCES for i in range(LOAD_SOURCES)]
    total, pairs = [0.0] * n, 0
    for s in sources:
        if not adj[s]: continue
        dist, sigma, delta, preds = [-1] * n, [0] * n, [0.0] * n, [None] * n
        dist[s], sigma[s], preds[s] = 0, 1, []
        seen, q = [], deque([s])
        while q:
            v = q.popleft(); seen.append(v)
            d = dist[v] + 1
            for w in adj[v]:
                if dist[w] < 0: dist[w] = d; preds[w] = [v]; sigma[w] = sigma[v]; q.append(w)
                elif dist[w] == d: preds[w].append(v); sigma[w] += sigma[v]
        pairs += len(seen) - 1
        for w in reversed(seen):
            c = (1.0 + delta[w]) / sigma[w]
            for v in preds[w]: delta[v] += sigma[v] * c
            if w != s: total[w] += delta[w]
    return [t / pairs if pairs else 0.0 for t in total]

def topology(nodes, links, include_inferred=False):
    """Parts, articulation points, bridges, isolated nodes, neighbour counts and relaying load of the mesh.

    Only confirmed links count unless include_inferred. "parts" holds groups of two or more; lone nodes are in "isolated".
    "cuts_off" is how many nodes lose the largest remaining group (for a bridge, the size of its smaller side)."""
    ids, adj, edges = _graph(nodes, links, include_inferred)
    n = len(ids)
    def name(i):
        v = _dict(nodes[ids[i]]).get("name")
        return v if isinstance(v, str) and v else ids[i]
    tin, low, sub, order = [-1] * n, [0] * n, [1] * n, []
    parts, singles, bridges, isolated = [], [], [], []
    for root in range(n):
        if tin[root] >= 0: continue
        if not adj[root]: tin[root] = len(order); order.append(root); isolated.append(ids[root]); continue
        base = len(order)
        cuts, br = _dfs(adj, root, tin, low, sub, order)
        size = len(order) - base
        parts.append(sorted(ids[i] for i in order[base:]))
        for v, kids in cuts.items():
            rest = size - 1 - sum(sub[c] for c in kids)                   # the side that stays with v's parent
            big = max(kids, key=lambda c: (sub[c], -c))
            keep = None if rest >= sub[big] else big
            lost = size - 1 - (rest if keep is None else sub[big])
            found = []
            for c in kids:
                if c != keep: found += order[tin[c]:tin[c] + min(sub[c], CUT_NAMES - len(found))]
            if keep is not None and len(found) < CUT_NAMES:               # the parent's side is a cut-off group too
                spans = sorted((tin[c], tin[c] + sub[c]) for c in kids)
                k, s = base, 0
                while k < base + size and len(found) < CUT_NAMES:
                    if s < len(spans) and k == spans[s][0]: k = spans[s][1]; s += 1; continue
                    if order[k] != v: found.append(order[k])
                    k += 1
            singles.append({"id": ids[v], "name": name(v), "cuts_off": lost, "names": sorted(name(i) for i in found)})
        for p, c in br:
            a, b = (p, c) if p < c else (c, p)
            bridges.append({"a": ids[a], "b": ids[b], "cuts_off": min(sub[c], size - sub[c]), "snr": edges[(a, b)]})
    parts.sort(key=lambda p: (-len(p), p[0]))
    singles.sort(key=lambda x: (-x["cuts_off"], x["id"]))
    bridges.sort(key=lambda x: (-x["cuts_off"], x["a"], x["b"]))
    load = [{"id": ids[i], "name": name(i), "share": round(s, 4)} for i, s in enumerate(_betweenness(adj)) if s > 0]
    load.sort(key=lambda x: (-x["share"], x["id"]))
    return {"parts": parts, "single_points": singles, "bridges": bridges, "isolated": isolated,
            "redundancy": {ids[i]: len(adj[i]) for i in range(n)}, "load": load}

# ---------------------------------------------------------------- repeater health
# field: (weight in "confidence", low limit, high limit of believable values, [(test, points lost, reason)], worst first)
# Only the first matching rule of a field counts. The score is 100 less the points lost.
HEALTH = {
    "online":      (15, None, None, [(lambda v: v is False, 80, "offline")]),
    "silent_min":  (15, 0, 1e9, [(lambda v: v > 1440, 50, "not heard for over a day"), (lambda v: v > 180, 25, "not heard for over 3 hours"), (lambda v: v > 60, 10, "not heard for over an hour")]),
    "battery_mv":  (15, 1000, 6000, [(lambda v: v < 3300, 40, "battery almost empty"), (lambda v: v < 3500, 25, "battery low"), (lambda v: v < 3700, 10, "battery below 3.7 V")]),
    "duty_tx_pct": (10, 0, 100, [(lambda v: v >= 10, 25, "transmit duty at or over 10 %"), (lambda v: v >= 5, 10, "transmit duty over 5 %")]),
    "noise_floor": (10, -160, -20, [(lambda v: v > -90, 20, "very high noise floor"), (lambda v: v > -100, 10, "high noise floor")]),
    "snr_median":  (10, -40, 40, [(lambda v: v < -10, 20, "very weak signals"), (lambda v: v < -5, 10, "weak signals")]),
    "skew_s":      (5, -1e10, 1e10, [(lambda v: abs(v) > 3600, 10, "clock wrong by over an hour"), (lambda v: abs(v) > 120, 5, "clock wrong by over 2 minutes")]),
    "reboots_7d":  (5,  0, 1e9, [(lambda v: v >= 10, 30, "restarted 10 or more times in 7 days"), (lambda v: v >= 3, 15, "restarted 3 or more times in 7 days"), (lambda v: v >= 1, 3, "restarted in the last 7 days")]),
    "neighbours":  (10, 0, 1e6, [(lambda v: v == 0, 25, "no neighbours"), (lambda v: v == 1, 10, "only one neighbour")]),
    "errors":      (3, 0, 1e12, [(lambda v: v >= 1000, 10, "many errors"), (lambda v: v >= 100, 5, "some errors")]),
    "queue_len":   (2, 0, 1e9, [(lambda v: v >= 20, 15, "send queue backed up"), (lambda v: v >= 5, 5, "send queue building")]),
}
HEALTH_GOOD, HEALTH_FAIR, HEALTH_MIN_CONFIDENCE, OFFLINE_CAP = 80, 50, 30, 20

def health(rep):
    """One repeater's score 0-100 with the reasons (points are negative). Missing data lowers confidence, not the score.

    Grade is "unknown" when too little is known to judge it and it is not known to be offline. mains=True ignores the battery."""
    rep = _dict(rep)
    score, known, total, reasons = 100, 0, 0, []
    for field, (weight, lo, hi, rules) in HEALTH.items():
        total += weight
        v = rep.get(field)
        if field == "online": v = v if isinstance(v, bool) else None
        else: v = _num(v, lo, hi)
        if field == "battery_mv" and rep.get("mains") is True: known += weight; continue
        if v is None: continue
        known += weight
        for test, points, text in rules:
            if test(v):
                score -= points; reasons.append({"text": text, "points": -points}); break
    offline = rep.get("online") is False
    score = max(0, min(score, OFFLINE_CAP if offline else 100))
    confidence = round(100 * known / total)
    if confidence < HEALTH_MIN_CONFIDENCE and not offline: grade = "unknown"
    else: grade = "good" if score >= HEALTH_GOOD else "fair" if score >= HEALTH_FAIR else "poor"
    reasons.sort(key=lambda r: r["points"])
    return {"score": score, "grade": grade, "confidence": confidence, "reasons": reasons}

# ---------------------------------------------------------------- airtime and presence
BUSY_AVG, CONGESTED_AVG, BUSY_PEAK = 10.0, 25.0, 40.0                    # percent of airtime

def congestion(samples):
    """Level, average, peak and busiest UTC hour (None without data) of [(ts, airtime percent)] samples."""
    total, count, peak, hours = 0.0, 0, 0.0, {}
    for s in _list(samples):
        if not isinstance(s, (list, tuple)) or len(s) != 2: continue
        ts, pct = _num(s[0], 0, 1e11), _num(s[1], 0, 100)
        if ts is None or pct is None: continue
        total += pct; count += 1; peak = max(peak, pct)
        h = hours.setdefault(int(ts // 3600) % 24, [0.0, 0]); h[0] += pct; h[1] += 1
    avg = total / count if count else 0.0
    level = "congested" if avg >= CONGESTED_AVG else "busy" if avg >= BUSY_AVG or peak >= BUSY_PEAK else "clear"
    busiest = max(sorted(hours), key=lambda h: hours[h][0] / hours[h][1]) if hours else None
    return {"level": level, "avg": round(avg, 2), "peak": round(float(peak), 2), "busiest_hour": busiest}

def timeline(events, since, now, gap):
    """Presence segments, uptime percent and longest silence (seconds) between since and now.

    Each time heard counts as present for the next `gap` seconds; overlapping spans join."""
    since, now, gap = _num(since), _num(now), _num(gap, 0)
    if since is None or now is None or gap is None or now <= since: return {"segments": [], "uptime_pct": 0.0, "longest_silence": 0}
    times = sorted(t for t in (_num(e) for e in _list(events)) if t is not None and t <= now)
    segs = []
    for t in times:
        a, b = max(t, since), min(t + gap, now)
        if t < since and t + gap <= since: continue
        if segs and a <= segs[-1][1]: segs[-1][1] = max(segs[-1][1], b)
        else: segs.append([a, b])
    marks = [since] + [t for t in times if t > since] + [now]
    silence = max(b - a for a, b in zip(marks, marks[1:]))
    up = 100.0 * sum(b - a for a, b in segs) / (now - since)
    return {"segments": segs, "uptime_pct": round(up, 1), "longest_silence": silence}

# ---------------------------------------------------------------- PDF
# Advance widths (1/1000 em) from the Adobe core-14 AFM files, for cp1252 codes 32-255; 0 marks an unused code.
_W_REG = [int(x) for x in (
    "278 278 355 556 556 889 667 191 333 333 389 584 278 333 278 278 556 556 556 556 556 556 556 556 556 556 278 278 584 584 584 556 "
    "1015 667 667 722 722 667 611 778 722 278 500 667 556 833 722 778 667 778 722 667 611 722 667 944 667 667 611 278 278 278 469 556 "
    "333 556 556 500 556 556 278 556 556 222 222 500 222 833 556 556 556 556 333 500 278 556 500 722 500 500 500 334 260 334 584 0 "
    "556 0 222 556 333 1000 556 556 333 1000 667 333 1000 0 611 0 0 222 222 333 333 350 556 1000 333 1000 500 333 944 0 500 667 "
    "278 333 556 556 556 556 260 556 333 737 370 556 584 333 737 333 400 584 333 333 333 556 537 278 333 333 365 556 834 834 834 611 "
    "667 667 667 667 667 667 1000 722 667 667 667 667 278 278 278 278 722 722 778 778 778 778 778 584 778 722 722 722 722 667 667 611 "
    "556 556 556 556 556 556 889 500 556 556 556 556 278 278 278 278 556 556 556 556 556 556 556 584 611 556 556 556 556 500 556 500").split()]
_W_BOLD = [int(x) for x in (
    "278 333 474 556 556 889 722 238 333 333 389 584 278 333 278 278 556 556 556 556 556 556 556 556 556 556 333 333 584 584 584 611 "
    "975 722 722 722 722 667 611 778 722 278 556 722 611 833 722 778 667 778 722 667 611 722 667 944 667 667 611 333 278 333 584 556 "
    "333 556 611 556 611 556 333 611 611 278 278 556 278 889 611 611 611 611 389 556 333 611 556 778 556 556 500 389 280 389 584 0 "
    "556 0 278 556 500 1000 556 556 333 1000 667 333 1000 0 611 0 0 278 278 500 500 350 556 1000 333 1000 556 333 944 0 500 667 "
    "278 333 556 556 556 556 280 556 333 737 370 556 584 333 737 333 400 584 333 333 333 611 556 278 333 333 365 556 834 834 834 611 "
    "722 722 722 722 722 722 1000 722 667 667 667 667 278 278 278 278 722 722 778 778 778 778 778 584 778 722 722 722 722 667 667 611 "
    "556 556 556 556 556 556 889 556 556 556 556 556 278 278 278 278 611 611 611 611 611 611 611 584 611 611 611 611 611 556 611 556").split()]
_UNUSED = {127, 129, 141, 143, 144, 157}
PAGE_W, PAGE_H, MARGIN = 595.28, 841.89, 48.0                             # A4 in points
MAX_PAGES, MAX_ROWS, MAX_TEXT, MAX_CELL_LINES = 200, 2000, 20000, 20

def _winansi(text):
    """text as cp1252 bytes; anything it cannot show becomes "?" and control characters become spaces."""
    b = str(text).encode("cp1252", "replace")
    return bytes(32 if c < 32 else 63 if c in _UNUSED else c for c in b)

def text_width(text, size=10, bold=False):
    """Width in points of one line of text."""
    w = _W_BOLD if bold else _W_REG
    return sum(w[c - 32] for c in _winansi(text)) * size / 1000.0

def wrap(text, width, size=10, bold=False):
    """text split into lines no wider than `width` points; over-long words are broken."""
    w, scale, out = _W_BOLD if bold else _W_REG, size / 1000.0, []
    space = w[0] * scale
    for para in str(text)[:MAX_TEXT].replace("\r\n", "\n").split("\n"):
        line, used = "", 0.0
        for word in para.split():
            ww = text_width(word, size, bold)
            if line and used + space + ww <= width: line += " " + word; used += space + ww; continue
            if line: out.append(line)
            if ww <= width: line, used = word, ww; continue
            line, used = "", 0.0
            for ch, c in zip(word, _winansi(word)):
                cw = w[c - 32] * scale
                if line and used + cw > width: out.append(line); line, used = "", 0.0
                line += ch; used += cw
        out.append(line)
    return out

def _pdf_str(text):
    """A PDF literal string in WinAnsi, with the delimiters escaped."""
    return b"(" + _winansi(text).replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)") + b")"

def _fmt(v):
    """A value as short readable text for a table cell."""
    if v is None: return "-"
    if isinstance(v, bool): return "yes" if v else "no"
    if isinstance(v, float):
        if not math.isfinite(v): return "-"
        return "%d" % v if v == int(v) and abs(v) < 1e15 else "%.6g" % v
    if isinstance(v, (list, tuple)): return ", ".join(_fmt(x) for x in v[:20])
    if isinstance(v, dict):
        if "text" in v: return _fmt(v["text"])
        return ", ".join("%s %s" % (k, _fmt(x)) for k, x in list(v.items())[:20])
    return str(v)[:500]

def _ticks(lo, hi, n=5):
    """Round tick values covering lo..hi."""
    if hi <= lo: lo, hi = lo - 1, hi + 1
    step = (hi - lo) / n
    mag = 10 ** math.floor(math.log10(step))
    step = next(m * mag for m in (1, 2, 5, 10) if m * mag >= step)
    first = math.floor(lo / step) * step
    return [round(first + i * step, 10) for i in range(int(math.ceil((hi - first) / step - 1e-9)) + 1)]

class Pdf:
    """A small A4 document: title, headings, paragraphs, tables, charts and page numbers."""
    def __init__(self, title="", compress=True):
        self.doc_title = str(title)[:200]; self.compress = compress
        self.pages = []; self.full = False
        self._new_page()

    def _new_page(self):
        """Start a page, unless the page limit is reached."""
        if len(self.pages) >= MAX_PAGES: self.full = True
        else: self.pages.append([])
        self.y = PAGE_H - MARGIN

    def _room(self, height):
        """Start a new page if `height` points will not fit on this one."""
        if self.y - height < MARGIN and self.y < PAGE_H - MARGIN: self._new_page()

    def _op(self, data):
        """Append a drawing operator to the current page."""
        if not self.full: self.pages[-1].append(data)

    def _text(self, x, y, text, size=10, bold=False):
        """One line of text with its baseline at (x, y)."""
        self._op(b"BT /F%d %.1f Tf %.2f %.2f Td %s Tj ET" % (2 if bold else 1, size, x, y, _pdf_str(text)))

    def _line(self, points, rgb=(0, 0, 0), width=0.6, dash=False):
        """A polyline through [(x, y)]."""
        if len(points) < 2: return
        path = b" ".join(b"%.2f %.2f %s" % (x, y, b"m" if i == 0 else b"l") for i, (x, y) in enumerate(points))
        self._op(b"q %.2f %.2f %.2f RG %.2f w %s %s S Q" % (*rgb, width, b"[3 3] 0 d" if dash else b"", path))

    def _fill(self, points, rgb):
        """A filled polygon."""
        path = b" ".join(b"%.2f %.2f %s" % (x, y, b"m" if i == 0 else b"l") for i, (x, y) in enumerate(points))
        self._op(b"q %.2f %.2f %.2f rg %s h f Q" % (*rgb, path))

    def _block(self, text, size, bold, gap, keep=0):
        """Wrapped text from the left margin; `keep` points must also fit below it on the same page."""
        lines = wrap(text, PAGE_W - 2 * MARGIN, size, bold)
        lead = size * 1.35
        self._room(min(len(lines), 3) * lead + keep)
        for line in lines:
            if self.full: return
            self._room(lead)
            self.y -= lead
            self._text(MARGIN, self.y, line, size, bold)
        self.y -= gap

    def title(self, text):
        """The document title."""
        self._block(text, 18, True, 8)

    def heading(self, text):
        """A section heading, kept with what follows."""
        self.y -= 6
        self._block(text, 13, True, 4, keep=50)

    def para(self, text):
        """A wrapped paragraph."""
        self._block(text, 10, False, 6)

    def table(self, header, rows, widths=None):
        """A table whose header row is repeated on every page it runs over. widths are relative."""
        header = [_fmt(h) for h in _list(header)][:12]
        if not header: return
        n, size, lead, pad = len(header), 8.5, 11.0, 3.0
        all_rows = _list(rows)
        body = []
        for r in all_rows[:MAX_ROWS]:
            cells = [_fmt(c) for c in _list(r)][:n]
            body.append(cells + [""] * (n - len(cells)))
        total = PAGE_W - 2 * MARGIN
        rel = [_num(w, 0.001, 1e6) for w in _list(widths)]
        if len(rel) != n or None in rel:                                    # size columns by their content, within limits
            rel = [max(30.0, min(200.0, max([text_width(header[i], size, True)] + [text_width(r[i], size) for r in body[:200]]))) + 2 * pad for i in range(n)]
        cols = [total * w / sum(rel) for w in rel]
        def layout(cells, bold):
            out = [wrap(c, max(8.0, cols[i] - 2 * pad), size, bold) for i, c in enumerate(cells)]
            return [c[:MAX_CELL_LINES - 1] + ["..."] if len(c) > MAX_CELL_LINES else c for c in out]
        head = layout(header, True)
        def draw(cells, bold):
            height = max(len(c) for c in cells) * lead + 2
            if bold: self._fill([(MARGIN, self.y), (MARGIN + total, self.y), (MARGIN + total, self.y - height), (MARGIN, self.y - height)], (0.9, 0.9, 0.9))
            x = MARGIN
            for i, c in enumerate(cells):
                for k, line in enumerate(c): self._text(x + pad, self.y - (k + 1) * lead + 2, line, size, bold)
                x += cols[i]
            self.y -= height
            self._line([(MARGIN, self.y), (MARGIN + total, self.y)], (0.75, 0.75, 0.75), 0.4)
        head_h = max(len(c) for c in head) * lead + 2
        first = layout(body[0], False) if body else None
        self._room(head_h + (max(len(c) for c in first) * lead + 2 if first else lead))
        draw(head, True)
        for r in body:
            if self.full: return
            cells = layout(r, False)
            if self.y - (max(len(c) for c in cells) * lead + 2) < MARGIN:
                self._new_page(); draw(head, True)
            draw(cells, False)
        self.y -= 8
        if len(all_rows) > MAX_ROWS: self.para("%d more rows not shown." % (len(all_rows) - MAX_ROWS))
        if not body: self.para("Nothing to show.")

    def _axes(self, xs, ys, height, x_label, y_label, x_fmt):
        """Frame, grid and labels for a chart; returns the two mapping functions."""
        self._room(height + 40)
        left, right, top = MARGIN + 40, PAGE_W - MARGIN - 8, self.y - 14
        bottom = top - height
        yt = _ticks(min(ys), max(ys)); y0, y1 = yt[0], yt[-1]
        x0, x1 = min(xs), max(xs)
        if x1 <= x0: x1 = x0 + 1
        fx = lambda v: left + (v - x0) / (x1 - x0) * (right - left)
        fy = lambda v: bottom + (v - y0) / (y1 - y0) * (top - bottom)
        for v in yt:
            self._line([(left, fy(v)), (right, fy(v))], (0.85, 0.85, 0.85), 0.4)
            s = "%.6g" % v
            self._text(left - 4 - text_width(s, 7.5), fy(v) - 2.5, s, 7.5)
        for i in range(5):
            v = x0 + (x1 - x0) * i / 4
            s = str(x_fmt(v))
            w = text_width(s, 7.5)
            self._text(max(MARGIN, min(fx(v) - w / 2, right - w)), bottom - 11, s, 7.5)
        self._line([(left, top), (left, bottom), (right, bottom)], (0.3, 0.3, 0.3), 0.6)
        if y_label: self._text(MARGIN, top + 6, y_label, 8)
        if x_label: self._text((left + right - text_width(x_label, 8)) / 2, bottom - 22, x_label, 8)
        self.y = bottom - 32
        return fx, fy

    def line_chart(self, points, x_label="", y_label="", height=150, x_fmt=None):
        """A line chart of [(x, y)]; x_fmt turns an x value into its axis label."""
        pts = []
        for p in _list(points):
            if isinstance(p, (list, tuple)) and len(p) == 2 and _num(p[0]) is not None and _num(p[1]) is not None: pts.append((p[0], p[1]))
        if len(pts) < 2: self.para("Not enough data for a chart."); return
        pts.sort()
        fx, fy = self._axes([p[0] for p in pts], [p[1] for p in pts] + [0], height, x_label, y_label, x_fmt or (lambda v: "%.6g" % round(v, 2)))
        self._line([(fx(x), fy(y)) for x, y in pts], (0.1, 0.35, 0.7), 1.0)

    def profile_chart(self, profile, height=200):
        """Radio path profile from [[km, ground_m, los_m, f1_radius_m]]: ground, line of sight, first Fresnel zone."""
        pts = []
        for p in _list(profile):
            if isinstance(p, (list, tuple)) and len(p) >= 4 and all(_num(v) is not None for v in p[:4]): pts.append(tuple(p[:4]))
        if len(pts) < 2: self.para("No path profile available."); return
        pts.sort()
        step = max(1, len(pts) // 500)
        pts = pts[:-1:step] + [pts[-1]]
        ys = [p[1] for p in pts] + [p[2] + p[3] for p in pts] + [p[2] - p[3] for p in pts]
        fx, fy = self._axes([p[0] for p in pts], ys, height, "Distance (km)", "Height (m)", lambda v: "%.3g" % v)
        base = fy(_ticks(min(ys), max(ys))[0])
        self._fill([(fx(pts[0][0]), base)] + [(fx(p[0]), fy(p[1])) for p in pts] + [(fx(pts[-1][0]), base)], (0.72, 0.62, 0.48))
        for sign in (1, -1): self._line([(fx(p[0]), fy(p[2] + sign * p[3])) for p in pts], (0.1, 0.55, 0.25), 0.8, dash=True)
        self._line([(fx(p[0]), fy(p[2])) for p in pts], (0.8, 0.1, 0.1), 1.0)
        self.para("Brown: ground. Red: line of sight. Green dashed: first Fresnel zone.")

    def render(self):
        """The finished document as bytes."""
        n = len(self.pages)
        objs = [b"<< /Type /Catalog /Pages 2 0 R >>",
                b"<< /Type /Pages /Count %d /Kids [%s] >>" % (n, b" ".join(b"%d 0 R" % (6 + 2 * i) for i in range(n))),
                b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
                b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>",
                b"<< /Title <FEFF%s> >>" % self.doc_title.encode("utf-16-be", "replace").hex().upper().encode()]
        for i, ops in enumerate(self.pages):
            label = "Page %d of %d" % (i + 1, n)
            foot = b"BT /F1 8 Tf %.2f %.2f Td %s Tj ET" % (PAGE_W - MARGIN - text_width(label, 8), MARGIN / 2, _pdf_str(label))
            data = b"\n".join(ops + [foot])
            flate = b""
            if self.compress: data = zlib.compress(data, 9); flate = b" /Filter /FlateDecode"
            objs.append(b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %.2f %.2f] /Resources << /Font << /F1 3 0 R /F2 4 0 R >> >> /Contents %d 0 R >>" % (PAGE_W, PAGE_H, 7 + 2 * i))
            objs.append(b"<< /Length %d%s >>\nstream\n%s\nendstream" % (len(data), flate, data))
        out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
        offsets = []
        for i, body in enumerate(objs, 1):
            offsets.append(len(out))
            out += b"%d 0 obj\n%s\nendobj\n" % (i, body)
        xref = len(out)
        out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
        out += b"".join(b"%010d 00000 n \n" % o for o in offsets)
        out += b"trailer\n<< /Size %d /Root 1 0 R /Info 5 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, xref)
        return bytes(out)

# ---------------------------------------------------------------- reports
_LABELS = {"a": "From", "b": "To", "snr": "SNR (dB)", "cuts_off": "Cuts off", "names": "Nodes cut off", "battery_mv": "Battery (mV)",
           "km": "Distance (km)", "bearing": "Bearing (deg)", "fspl_db": "Free-space loss (dB)", "diff_db": "Diffraction loss (dB)",
           "rx_dbm": "Received (dBm)", "sens_dbm": "Sensitivity (dBm)", "margin_db": "Margin (dB)", "clear_pct": "Fresnel clearance (%)",
           "worst_km": "Worst point (km)", "verdict": "Verdict", "why": "Reason", "n": "Packets"}

def _label(key):
    """A column or row name for a data key."""
    return _LABELS.get(key) or str(key).replace("_", " ").capitalize()

def _when(v, fmt="%Y-%m-%d %H:%M UTC"):
    """A timestamp as UTC text; anything else as it is."""
    t = _num(v, 0, 1e11)
    return time.strftime(fmt, time.gmtime(t)) if t is not None else _fmt(v)

def _dict_table(pdf, rows, empty="Nothing to show."):
    """A table of dicts (columns from their keys) or of plain lists."""
    rows = _list(rows)
    if not rows: pdf.para(empty); return
    keys = []
    for r in rows:
        for k in _dict(r):
            if k != "id" and k not in keys: keys.append(k)
    if keys:
        keys = keys[:8]
        pdf.table([_label(k) for k in keys], [[r.get(k) for k in keys] for r in rows if isinstance(r, dict)])
    else:
        lists = [_list(r) or [r] for r in rows]
        width = min(8, max(len(r) for r in lists))
        pdf.table(["Column %d" % (i + 1) for i in range(width)], lists)

def _pairs(pdf, value, empty="Nothing to show."):
    """A dict or [[key, value]] list as a two-column table; a list of strings as paragraphs."""
    if isinstance(value, dict): rows = [[_label(k), v] for k, v in value.items()]
    elif isinstance(value, (list, tuple)):
        rows = [list(x) for x in value if isinstance(x, (list, tuple)) and len(x) == 2]
        for x in value:
            if isinstance(x, str): pdf.para(x)
        if not rows:
            if not value: pdf.para(empty)
            return
    elif value is None or value == "": pdf.para(empty); return
    else: pdf.para(value); return
    if rows: pdf.table(["Item", "Value"], rows, [1, 2])
    else: pdf.para(empty)

def mesh_report(data):
    """The periodic mesh report as PDF bytes; every key of data is optional."""
    data = _dict(data)
    title = _fmt(data.get("title") or "Mesh report")
    pdf = Pdf(title)
    pdf.title(title)
    bits = []
    if data.get("host"): bits.append(_fmt(data["host"]))
    if data.get("generated") is not None: bits.append("generated " + _when(data["generated"]))
    if _num(data.get("period_days"), 0) is not None: bits.append("covering %s days" % _fmt(data["period_days"]))
    if bits: pdf.para(", ".join(bits))
    pdf.heading("Summary"); _pairs(pdf, data.get("summary"))
    pdf.heading("Repeaters"); _dict_table(pdf, data.get("repeaters"), "No repeaters.")
    pdf.heading("Single points of failure"); _dict_table(pdf, data.get("single_points"), "None found.")
    pdf.heading("Weak links"); _dict_table(pdf, data.get("weak_links"), "None found.")
    pdf.heading("Traffic")
    pdf.line_chart(data.get("traffic"), y_label="Packets", x_fmt=lambda v: _when(v, "%d/%m %H:%M"))
    notes = _list(data.get("notes"))
    if notes:
        pdf.heading("Notes")
        for note in notes: pdf.para(_fmt(note))
    return pdf.render()

def _end(v):
    """The name of one end of a link."""
    return _fmt(v.get("name") or v.get("id") or v) if isinstance(v, dict) else _fmt(v)

def rf_report(kind, data):
    """A radio planning report as PDF bytes; kind is "link", "coverage" or "sites"."""
    data = _dict(data)
    titles = {"link": "Radio link report", "coverage": "Coverage report", "sites": "Site comparison"}
    kind = kind if isinstance(kind, str) else ""
    title = titles.get(kind, "Radio report")
    pdf = Pdf(title)
    pdf.title(title)
    if kind == "link":
        result = _dict(data.get("result"))
        pdf.para("From %s to %s" % (_end(data.get("a")), _end(data.get("b"))))
        keys = ["verdict", "why", "km", "bearing", "fspl_db", "diff_db", "rx_dbm", "sens_dbm", "margin_db", "clear_pct", "worst_km"]
        pdf.table(["Item", "Value"], [[_label(k), result.get(k)] for k in keys], [1, 2])
        pdf.heading("Path profile"); pdf.profile_chart(result.get("profile"))
        ends = [(label, data.get(k)) for label, k in (("From", "a"), ("To", "b")) if isinstance(data.get(k), dict)]
        for label, end in ends:
            pdf.heading(label); _pairs(pdf, end)
    elif kind == "coverage":
        for label, key in (("Site", "site"), ("Settings", "opts"), ("Results", "stats"), ("Assumptions", "assumptions")):
            pdf.heading(label); _pairs(pdf, data.get(key), "Not given.")
    elif kind == "sites":
        _dict_table(pdf, data.get("rows"), "No sites to compare.")
    else:
        pdf.para("Unknown kind of report.")
    return pdf.render()

# ---------------------------------------------------------------- scrubbing and the diagnostic zip
GONE = "[removed]"
ZIP_CAP = 20 * 1024 * 1024
_SECRET_PART = ("password", "passwd", "passphrase", "secret", "token", "psk", "apikey", "credential", "cookie")
_SECRET_END = ("key", "keys", "pass", "pwd")
_PLACE_WORDS = {"lat", "lon", "lng", "latitude", "longitude", "position", "pos", "coords", "coordinates", "location", "gps", "locator", "grid"}
_WHO_WORDS = {"ip", "ips", "ipv4", "ipv6", "address", "addr", "addresses", "mac", "email", "mail", "chat", "user", "users", "username", "login", "auth", "authorization"}
_BODY_WORDS = {"text", "message", "messages", "msg", "body"}

def _key_class(key):
    """"body", "other" or None: whether a key name says its value must go."""
    words = [w.lower() for w in re.findall(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+\d*|\d+", str(key)[:200])]
    low = str(key)[:200].lower()
    if any(p in low for p in _SECRET_PART) or any(w.endswith(_SECRET_END) or w in _PLACE_WORDS or w in _WHO_WORDS for w in words): return "other"
    return "body" if any(w in _BODY_WORDS for w in words) else None

# "name = value" inside free text (logs, config files). These take the rest of the line, or one quoted string.
_LINE_NAMES = r"(?:password|passwd|passphrase|pwd|pass|psk|secret|token|key|credentials?|authorization|cookie|(?<![a-z])(?:text|message|msg|body))"
_WORD_NAMES = r"(?<![a-z])(?:lat|lon|lng|latitude|longitude|position|pos|gps|coords|location|chat_?id|user|username|login|email|address|addr|ip|mac)"
_VALUE_QUOTED = r'"(?:\\.|[^"\\\n])*"|\'(?:\\.|[^\'\\\n])*\''
_ASSIGN_LINE = re.compile(r"(?i)(%s[\"']?[ \t]*[:=][ \t]*)(?!\[removed\])(%s|[^\n]+)" % (_LINE_NAMES, _VALUE_QUOTED))
_ASSIGN_WORD = re.compile(r"(?i)(%s[\"']?[ \t]*[:=][ \t]*)(?!\[removed\])(%s|[^\s,;&}\]]+)" % (_WORD_NAMES, _VALUE_QUOTED))
_COMMAND = re.compile(r"(?i)(\b(?:password|set[ \t]+[\w.]{0,40}(?:password|key|psk|secret|pwd|lat|lon)[\w.]{0,40}|bearer)[ \t]+)(?!\[removed\])[^\n]+")
_BASIC = re.compile(r"(\b[Bb]asic[ \t]+)(?=[A-Za-z0-9+/]*[A-Z0-9])[A-Za-z0-9+/]{8,}={0,2}")
_PEM = re.compile(r"-----BEGIN [^-\n]{0,60}-----.*?(?:-----END [^-\n]{0,60}-----|\Z)", re.S)
_URL_USER = re.compile(r"(?i)(?<![a-z0-9+.-])([a-z][a-z0-9+.-]{0,30}://)[^\s\"'<>]*@")
_TELEGRAM = re.compile(r"(?<!\d)\d{5,12}:[A-Za-z0-9_-]{25,}")
_EMAIL = re.compile(r"(?<![\w.+-])[\w.+-]{1,64}@[\w-]{1,63}(?:\.[\w-]{1,63})+")
_MAC = re.compile(r"(?<![\w:-])(?:[0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}(?![\w:-])")
_IPV4 = re.compile(r"(?<!\d)(?<!\d\.)(?:\d{1,3}\.){3}\d{1,3}(?!\.?\d)")
_IPV6 = re.compile(r"(?<![0-9A-Za-z])[0-9A-Fa-f]{0,4}(?::[0-9A-Fa-f]{0,4}){2,8}(?:%\w+)?")
_HEX = re.compile(r"(?<![0-9A-Fa-f])([0-9A-Fa-f]{8})[0-9A-Fa-f]{24,}(?![0-9A-Fa-f])")
_B64 = re.compile(r"(?<![A-Za-z0-9+/_-])[A-Za-z0-9+/_-]{20,}={0,2}")
_COORDS = re.compile(r"(?<![\d.])(?:-?\d{1,3}\.\d{2,}[ \t]*[NSns]?[ \t]*[,;][ \t]*-?\d{1,3}\.\d{2,}|-?\d{1,3}\.\d{4,}[ \t]*[NSns]?[ \t/]+-?\d{1,3}\.\d{4,})(?:[ \t]*[EWew](?![A-Za-z]))?")
_APRS = re.compile(r"\d{4}\.\d{2}[NS].\d{5}\.\d{2}[EW]")
_LOCATOR = re.compile(r"(?<![A-Za-z0-9])[A-R]{2}\d{2}[A-Xa-x]{2}(?![A-Za-z0-9])")

def _ipv6(m):
    """Replace a candidate only if it really parses as an IPv6 address."""
    s = m.group(0)
    for cut in (s, s[:-1] if s.endswith(":") else s):
        try: ipaddress.IPv6Address(cut.split("%")[0])
        except ValueError: continue
        return "[ip]" + s[len(cut):]
    return s

def _b64(m):
    """Remove runs that look like a base64 key: padded, or mixing capitals, small letters and digits."""
    s = m.group(0)
    if (s.endswith("=") and len(s) >= 22) or (len(s) >= 22 and re.search("[A-Z]", s) and re.search("[a-z]", s) and re.search(r"\d", s)): return GONE
    return s

_CHUNK = 256 * 1024

def _chunks(s):
    """s in runs of whole lines of about _CHUNK characters; joining them with newlines gives s back."""
    at = 0
    while len(s) - at > _CHUNK:
        end = s.find("\n", at + _CHUNK)
        if end < 0: break
        yield s[at:end]
        at = end + 1
    yield s[at:]

def _scrub_text(s):
    """Remove secrets, addresses, places and message bodies from free text, a chunk at a time to bound memory."""
    s = _PEM.sub(GONE, s)                                                # first: a key block spans lines
    return "\n".join(_scrub_chunk(c) for c in _chunks(s))

def _scrub_chunk(s):
    """The pattern rules; none of them reaches across a line."""
    s = _URL_USER.sub(r"\1" + GONE + "@", s)
    s = _TELEGRAM.sub(GONE, s)
    s = _ASSIGN_LINE.sub(r"\1" + GONE, s)
    s = _ASSIGN_WORD.sub(r"\1" + GONE, s)
    s = _COMMAND.sub(r"\1" + GONE, s)
    s = _BASIC.sub(r"\1" + GONE, s)
    s = _EMAIL.sub("[email]", s)
    s = _MAC.sub("[mac]", s)
    s = _IPV4.sub("[ip]", s)
    s = _IPV6.sub(_ipv6, s)
    s = _HEX.sub(r"\1...", s)
    s = _B64.sub(_b64, s)
    s = _APRS.sub("[coordinates]", s)
    s = _COORDS.sub("[coordinates]", s)
    return _LOCATOR.sub("[locator]", s)

def _is_coords(v):
    """Whether a list looks like a [latitude, longitude] pair."""
    return (len(v) == 2 and all(isinstance(x, float) and math.isfinite(x) and abs(x * 100 - round(x * 100)) > 1e-7 for x in v)
            and abs(v[0]) <= 90 and abs(v[1]) <= 180)

def scrub(obj, dropped=None, depth=0):
    """A copy of obj fit to share: values removed by key name and by pattern inside strings. When in doubt it removes.

    dropped, if given, is a set that collects the names of the keys whose values were removed."""
    if obj is None or isinstance(obj, (bool, int)): return obj
    if isinstance(obj, float): return obj if math.isfinite(obj) else None
    if depth > 30: return GONE
    if isinstance(obj, dict):
        out = {}
        named = any(isinstance(obj.get(k), str) and _key_class(obj[k]) for k in ("name", "key", "setting", "k", "param"))
        for k, v in obj.items():
            kind = _key_class(k)
            if named and str(k).lower() in ("value", "v", "val"): kind = "other"
            nk = _scrub_text(str(k))
            while nk in out: nk += "_"
            if kind and v is not None and not (kind == "body" and isinstance(v, (bool, int))):      # a count of messages is not a message
                out[nk] = GONE
                if dropped is not None: dropped.add(nk)
            else:
                out[nk] = scrub(v, dropped, depth + 1)
        return out
    if isinstance(obj, (list, tuple, set, frozenset)):
        v = list(obj)
        if _is_coords(v): return GONE
        return [scrub(x, dropped, depth + 1) for x in v]
    if isinstance(obj, (bytes, bytearray)): obj = bytes(obj).decode("utf-8", "replace")
    s = str(obj)
    if s[:1] in "{[" and len(s) > 1:                                            # JSON held in a string: clean it by key too
        try: inner = json.loads(s)
        except (ValueError, RecursionError): pass
        else: return json.dumps(scrub(inner, dropped, depth + 1), ensure_ascii=False)
    if "-----BEGIN" not in s and ("\n{" in s or (s[:1] == "{" and "\n" in s)):     # JSON lines among log text
        return "\n".join(_scrub_lines(c, dropped, depth + 1) for c in _chunks(s))
    return _scrub_text(s)

def _scrub_lines(s, dropped, depth):
    """A run of log lines: those holding a JSON object are cleaned by key, the runs between them by pattern."""
    out, plain = [], []
    for line in s.split("\n"):
        if line[:1] != "{": plain.append(line); continue
        if plain: out.append(_scrub_chunk("\n".join(plain))); plain = []
        out.append(scrub(line, dropped, depth))
    if plain: out.append(_scrub_chunk("\n".join(plain)))
    return "\n".join(out)

def _safe_name(name, taken):
    """A harmless, unique file name inside the zip."""
    clean = re.sub(r"[^A-Za-z0-9._\[\]-]+", "_", _scrub_text(str(name)[:120])).strip("._") or "file"
    while clean.lower() in taken: clean = "_" + clean
    taken.add(clean.lower())
    return clean

def _tail(s, size):
    """The newest whole lines of s that fit in size bytes, so that no line loses the name that marks it as secret."""
    size = max(size, 0)
    b = s.encode("utf-8", "replace")
    if len(b) <= size: return s
    b = b[len(b) - size:]
    return b[b.find(b"\n") + 1:].decode("utf-8", "ignore") if b"\n" in b else ""

def diagnostic_zip(parts):
    """A zip (bytes) of {file name: str, bytes or JSON-able}, everything scrubbed, with a README of what was left out."""
    buf, left, taken, dropped, notes, names = io.BytesIO(), ZIP_CAP - 65536, {"readme.txt"}, set(), [], []
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for raw_name, value in _dict(parts).items():
            name = _safe_name(raw_name, taken)
            try:
                if isinstance(value, (bytes, bytearray)):
                    if b"\0" in value[:65536]: notes.append("%s: binary data, left out" % name); continue
                    value = bytes(value[-ZIP_CAP:]).decode("utf-8", "replace") if len(value) > ZIP_CAP else bytes(value).decode("utf-8", "replace")
                if isinstance(value, str):
                    cut = len(value) > left
                    text = scrub(_tail(value, left) if cut else value, dropped)
                    if len(text.encode("utf-8", "replace")) > left: cut, text = True, _tail(text, left)     # masking can lengthen text
                    if cut: notes.append("%s: only the last part kept (size limit)" % name)
                else:
                    text = json.dumps(scrub(value, dropped), indent=1, ensure_ascii=False, default=str)
                data = text.encode("utf-8", "replace")
            except (TypeError, ValueError, RecursionError):
                notes.append("%s: could not be read, left out" % name); continue
            if len(data) > left: notes.append("%s: too large, left out" % name); continue
            left -= len(data); names.append(name)
            z.writestr(name, data)
        readme = ["UMC Net diagnostic bundle", "",
                  "Removed or masked before packing: passwords, channel keys (PSK), other keys, tokens and secrets; user names in URLs",
                  "and settings; positions, coordinates and locators; message texts; IP and MAC addresses; e-mail addresses and chat ids.",
                  "Long hexadecimal values are cut to their first 8 characters.",
                  "The filter is automatic and cannot recognise everything: read the files before you send them on.", "",
                  "Files: " + (", ".join(names) or "none")]
        if dropped: readme += ["", "Fields whose values were removed: " + ", ".join(sorted(dropped)[:200])]
        if notes: readme += [""] + notes
        z.writestr("README.txt", "\r\n".join(readme) + "\r\n")
    return buf.getvalue()

# ---------------------------------------------------------------- CSV
_PLAIN_NUMBER = re.compile(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?\Z")

def _csv_cell(v):
    """One CSV field, quoted as RFC 4180 asks and never readable as a formula."""
    if v is None: return ""
    if isinstance(v, (int, float)) and not isinstance(v, bool): s = str(v)
    else:
        s = str(v)
        if s[:1] and s[0] in "=+-@\t\r\n" and not _PLAIN_NUMBER.match(s): s = "'" + s
    if any(c in s for c in ',"\r\n') or s != s.strip(): s = '"' + s.replace('"', '""') + '"'
    return s

def safe_csv(header, rows):
    """CSV text (CRLF) of a header and rows; spreadsheet formulas in text cells are neutralised."""
    lines = [_list(header)] + [_list(r) for r in _list(rows)]
    return "".join(",".join(_csv_cell(c) for c in line) + "\r\n" for line in lines)
