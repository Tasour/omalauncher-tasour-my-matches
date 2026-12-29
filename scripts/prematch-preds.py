#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Prédictions avant-match : stockage, enrichissement et calibration.

Usage:
  prematch-preds.py save <id> [--force]   (snapshot JSON sur stdin)
  prematch-preds.py list                  (JSON array, enrichi avec le réel)
  prematch-preds.py get <id>
  prematch-preds.py calibrate             (écrit ~/.cache/prematch-calibration.json)

Le stockage est un seul fichier JSON : ~/.cache/prematch-predictions.json

La calibration combine deux bases :
  - les pronostics suivis (~/.cache/prematch-predictions.json) ;
  - tous les matchs Football-Data avec xG (~/.cache/prematch-history.json,
    construit par prematch-history.py). L'historique sert de prior robuste,
    les pronostics suivis le corrigent au fil de l'eau.
"""
import datetime as dt
import json
import math
import os
import sys
import tempfile
import time
import urllib.request
from collections import Counter

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)
try:
    import fotmob_xg as FOTMOB
except Exception:
    FOTMOB = None

HOME = os.path.expanduser("~")
PRED = os.path.join(HOME, ".cache", "prematch-predictions.json")
CAL = os.path.join(HOME, ".cache", "prematch-calibration.json")
HIST = os.path.join(HOME, ".cache", "prematch-history.json")
ESPN_HIST = os.path.join(HOME, ".cache", "espn-history.json")
GAMES = os.path.join(HOME, ".cache", "espn-games.json")
EXTRA = os.path.join(HOME, ".cache", "espn-extra.json")
FD = os.path.join(HOME, ".cache", "espn-fd-analysis.json")
NAT_LEAGUES = {"uefa.nations", "fifa.worldq.uefa", "fifa.friendly"}
STATS_DIR = os.path.join(HOME, ".cache", "apres-match-stats")
REQUEST = os.path.join(HOME, ".cache", "apres-match-request.json")

CLAMP = 0.35


def load(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def dump(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix="." + os.path.basename(path) + ".", suffix=".tmp",
                               dir=os.path.dirname(path) or ".")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, separators=(",", ":"))
        os.replace(tmp, path)
    finally:
        try:
            if os.path.exists(tmp):
                os.unlink(tmp)
        except OSError:
            pass

SUMMARY_TTL = 6 * 3600

def _summary_cache_ok(path):
    try:
        st = os.stat(path)
        if time.time() - st.st_mtime > SUMMARY_TTL:
            return None
        data = load(path, None)
        return data if isinstance(data, dict) and data else None
    except Exception:
        return None


def pois(lam, k):
    return math.exp(-lam) * (lam ** k) / math.factorial(k)


def score_probs(lh, la, n=8):
    cells = []
    for i in range(n):
        for j in range(n):
            cells.append((i, j, pois(lh, i) * pois(la, j)))
    tot = sum(c[2] for c in cells) or 1.0
    hw = sum(c[2] for c in cells if c[0] > c[1]) / tot
    dr = sum(c[2] for c in cells if c[0] == c[1]) / tot
    aw = sum(c[2] for c in cells if c[0] < c[1]) / tot
    over = sum(c[2] for c in cells if c[0] + c[1] >= 3) / tot
    btts = sum(c[2] for c in cells if c[0] > 0 and c[1] > 0) / tot
    best = max(cells, key=lambda c: c[2])
    return {
        "h": hw, "d": dr, "a": aw,
        "over": over, "btts": btts,
        "best": str(best[0]) + "-" + str(best[1]),
        "bestP": best[2] / tot,
    }


def norm3(h, d, a):
    s = (h or 0) + (d or 0) + (a or 0)
    if s <= 0:
        return 1 / 3, 1 / 3, 1 / 3
    return (h or 0) / s, (d or 0) / s, (a or 0) / s


def market_probs(m):
    if not m:
        return None
    try:
        return norm3(float(m.get("h")) / 100, float(m.get("d")) / 100, float(m.get("a")) / 100)
    except Exception:
        return None


def apply_calib(raw, temp=1.0, blend=1.0, market=None):
    h, d, a = norm3(raw["h"], raw["d"], raw["a"])
    temp = float(temp or 1.0)
    if temp > 0 and abs(temp - 1.0) > 0.001:
        h, d, a = norm3(h ** (1.0 / temp), d ** (1.0 / temp), a ** (1.0 / temp))
    mp = market_probs(market)
    if mp is not None and blend < 0.999:
        h = blend * h + (1 - blend) * mp[0]
        d = blend * d + (1 - blend) * mp[1]
        a = blend * a + (1 - blend) * mp[2]
        h, d, a = norm3(h, d, a)
    return {"h": h, "d": d, "a": a}


def brier3(p, result):
    one = {"H": (1, 0, 0), "D": (0, 1, 0), "A": (0, 0, 1)}[result]
    return (p["h"] - one[0]) ** 2 + (p["d"] - one[1]) ** 2 + (p["a"] - one[2]) ** 2


def history_games():
    h = load(ESPN_HIST, {})
    out = []
    if isinstance(h, dict):
        for v in h.values():
            if isinstance(v, list):
                out.extend(v)
    return out


def find_match(gid, games, extra, hist=None):
    for g in (games or []) + (extra or []) + (hist or []):
        if not isinstance(g, dict) or (g.get("id") or "") != gid:
            continue
        if (g.get("state") or "") != "post":
            continue
        det = (g.get("detail") or "").lower()
        if any(w in det for w in ("postpon", "cancel", "susp", "abandon")):
            continue
        return g
    return None


def find_roll(fd, abbr, date, opp, home):
    team = (fd or {}).get("teams", {}).get(abbr)
    if not team:
        return None
    best = None
    for r in team.get("rolls", []) or []:
        if (r.get("o") or "") != opp:
            continue
        if bool(r.get("home")) != bool(home):
            continue
        try:
            d = dt.date.fromisoformat(str(r.get("d")))
        except Exception:
            continue
        delta = abs((d - date).days)
        if delta <= 1 and (best is None or delta < best[0]):
            best = (delta, r)
    return best[1] if best else None


def actual_for(snap, games, extra, fd, hist=None):
    m = find_match(snap.get("id"), games, extra, hist)
    if m is None and (snap.get("state") or "") == "post":
        # Match ouvert depuis l'historique : il n'est pas forcément dans les
        # fenêtres games/extra, mais le snapshot porte déjà le score final.
        m = snap
    if m is None:
        return {"found": False}
    hs = int(m.get("home", {}).get("score") or 0)
    as_ = int(m.get("away", {}).get("score") or 0)
    try:
        at = dt.datetime.fromtimestamp(int(snap.get("at") or 0), dt.timezone.utc).date()
    except Exception:
        at = dt.date.today()
    home = snap.get("home") or {}
    away = snap.get("away") or {}
    ha = home.get("abbr") or ""
    aa = away.get("abbr") or ""
    is_nat = (snap.get("league") or "") in NAT_LEAGUES
    hr = None if is_nat else find_roll(fd, ha, at, aa, True)
    ar = None if is_nat else find_roll(fd, aa, at, ha, False)
    xgh = float(hr["xgm"]) if hr is not None and hr.get("xgm") is not None else None
    xga = float(ar["xgm"]) if ar is not None and ar.get("xgm") is not None else None
    xg_source = "football-data" if (xgh is not None and xga is not None) else None
    # Football-Data ne couvre ni les coupes ni les matchs européens, et publie
    # avec deux jours de retard. FotMob prend le relais pour le xG du match.
    if (xgh is None or xga is None) and FOTMOB is not None:
        try:
            fm = FOTMOB.ensure(snap)
        except Exception:
            fm = None
        if fm and fm.get("xgH") is not None and fm.get("xgA") is not None:
            xgh = float(fm["xgH"])
            xga = float(fm["xgA"])
            xg_source = "fotmob"
    result = "H" if hs > as_ else "A" if hs < as_ else "D"
    total = hs + as_
    return {
        "found": True, "gf": hs, "ga": as_, "result": result,
        "total": total, "over": total >= 3, "btts": hs > 0 and as_ > 0,
        "xgH": xgh, "xgA": xga, "xgSource": xg_source,
        "detail": m.get("detail") or "",
    }


def fetch_summary(league, rawid):
    safe = (str(league) + "-" + str(rawid)).replace("/", "_").replace(":", "-")
    path = os.path.join(STATS_DIR, safe + ".json")
    cached = _summary_cache_ok(path)
    if cached is not None:
        return cached
    stale = load(path, None)
    if not isinstance(stale, dict):
        stale = {}
    url = "https://site.api.espn.com/apis/site/v2/sports/soccer/" + str(league) + "/summary?event=" + str(rawid)
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "omalauncher-apres-match/1.0",
                                                  "Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=15) as r:
            d = json.load(r)
        if not isinstance(d, dict) or not d:
            raise ValueError("empty summary")
    except Exception:
        return stale
    dump(path, d)
    return d


def parse_summary(d):
    stats = {}
    for t in (d.get("boxscore") or {}).get("teams", []) or []:
        ab = (t.get("team") or {}).get("abbreviation") or ""
        st = {}
        for s in t.get("statistics", []) or []:
            name = s.get("name") or ""
            if not name:
                continue
            st[name] = s.get("displayValue") if s.get("displayValue") is not None else s.get("value")
        if ab:
            stats[ab] = st
    events = []
    for e in d.get("keyEvents", []) or []:
        typ = ((e.get("type") or {}).get("type") or "")
        if typ in ("kickoff", "goal", "own-goal", "penalty-goal", "yellow-card", "red-card",
                   "substitution", "end-regular-time", "end-extra-time", "penalty-shootout"):
            events.append({
                "t": ((e.get("clock") or {}).get("displayValue") or ""),
                "type": typ,
                "text": e.get("text") or "",
                "short": e.get("shortText") or "",
                "team": (e.get("team") or {}).get("displayName") or "",
                "scoring": bool(e.get("scoringPlay")),
            })
    lineups = []
    for r in d.get("rosters", []) or []:
        team = r.get("team") or {}
        starters = []
        for p in r.get("roster", []) or []:
            if p.get("starter"):
                a = p.get("athlete") or {}
                starters.append({"n": a.get("displayName") or a.get("shortName") or "", "j": p.get("jersey") or ""})
        lineups.append({
            "t": team.get("abbreviation") or "",
            "home": r.get("homeAway") == "home",
            "formation": r.get("formation") or "",
            "starters": starters[:11],
        })
    leaders = []
    for l in d.get("leaders", []) or []:
        team = l.get("team") or {}
        items = []
        for x in l.get("leaders", []) or []:
            a = x.get("athlete") or {}
            items.append({"n": a.get("displayName") or a.get("shortName") or "", "v": x.get("displayValue") or ""})
        if items:
            leaders.append({"t": team.get("abbreviation") or "", "name": l.get("name") or l.get("displayName") or "", "items": items[:3]})
    gi = d.get("gameInfo") or {}
    venue = gi.get("venue") or {}
    info = {
        "venue": venue.get("fullName"),
        "city": (venue.get("address") or {}).get("city"),
        "attendance": gi.get("attendance"),
        "referee": ((gi.get("referee") or {}).get("displayName") or (gi.get("referee") or {}).get("name")),
    }
    return {"stats": stats, "events": events, "lineups": lineups, "leaders": leaders, "info": info}


def enrich(snap, games, extra, fd, hist=None):
    out = dict(snap)
    no_pred = snap.get("noPrediction") is True or snap.get("lh") is None
    lh = float(snap.get("lh") or 1.35)
    la = float(snap.get("la") or 1.15)
    if no_pred:
        out["noPrediction"] = True
        out["h"] = None
        out["d"] = None
        out["a"] = None
    else:
        raw = score_probs(lh, la)
        cal = apply_calib(raw, snap.get("temp", 1.0), snap.get("blend", 1.0), snap.get("market"))
        out.update({
            "h": round(cal["h"], 4), "d": round(cal["d"], 4), "a": round(cal["a"], 4),
            "over": round(raw["over"], 4), "btts": round(raw["btts"], 4),
            "best": raw["best"], "bestP": round(raw["bestP"], 4),
            "rawH": round(raw["h"], 4), "rawD": round(raw["d"], 4), "rawA": round(raw["a"], 4),
        })
    actual = actual_for(snap, games, extra, fd, hist)
    out["actual"] = actual
    league = snap.get("league") or ""
    rawid = (snap.get("id") or "").split(":", 1)[-1]
    if actual.get("found") and league and rawid:
        parsed = parse_summary(fetch_summary(league, rawid))
        out.update(parsed)
    else:
        out.setdefault("stats", {})
        out.setdefault("events", [])
        out.setdefault("lineups", [])
        out.setdefault("leaders", [])
        out.setdefault("info", {})
    if actual.get("found") and not no_pred:
        p = {"h": out["h"], "d": out["d"], "a": out["a"]}
        res = actual["result"]
        b = brier3(p, res)
        hit = max((("H", p["h"]), ("D", p["d"]), ("A", p["a"])), key=lambda x: x[1])[0] == res
        mp = market_probs(snap.get("market"))
        mb = brier3({"h": mp[0], "d": mp[1], "a": mp[2]}, res) if mp else None
        out["eval"] = {
            "brier": round(b, 4),
            "marketBrier": None if mb is None else round(mb, 4),
            "hit": hit,
            "overHit": bool(out.get("over", 0) >= 0.5) == bool(actual.get("over")),
            "bttsHit": bool(out.get("btts", 0) >= 0.5) == bool(actual.get("btts")),
            "xErrH": None if actual.get("xgH") is None else round(actual["xgH"] - lh, 3),
            "xErrA": None if actual.get("xgA") is None else round(actual["xgA"] - la, 3),
        }
    return out


def cmd_save(argv):
    if not argv:
        return 1
    gid = argv[0]
    force = "--force" in argv
    try:
        snap = json.load(sys.stdin)
    except Exception:
        return 1
    if not isinstance(snap, dict):
        return 1
    snap["id"] = snap.get("id") or gid
    db = load(PRED, {})
    if not isinstance(db, dict):
        db = {}
    if snap["id"] in db and not force:
        return 0
    db[snap["id"]] = snap
    dump(PRED, db)
    return 0


def cmd_list(_argv):
    db = load(PRED, {})
    if not isinstance(db, dict):
        db = {}
    games = load(GAMES, [])
    extra = load(EXTRA, [])
    fd = load(FD, {})
    hist = history_games()
    if FOTMOB is not None:
        FOTMOB.set_budget(12)
    items = [enrich(v, games, extra, fd, hist) for v in db.values() if isinstance(v, dict)]
    req = load(REQUEST, None)
    if isinstance(req, dict) and req.get("id") and req.get("id") not in db:
        pseudo = {
            "id": req.get("id"), "league": req.get("league"), "at": req.get("at"),
            "home": req.get("home"), "away": req.get("away"), "state": req.get("state"),
            "ts": req.get("ts"), "noPrediction": True,
        }
        items.append(enrich(pseudo, games, extra, fd, hist))
    items.sort(key=lambda x: -(x.get("at") or 0))
    print(json.dumps(items, ensure_ascii=False))
    return 0


def cmd_get(argv):
    if not argv:
        return 1
    db = load(PRED, {})
    snap = db.get(argv[0]) if isinstance(db, dict) else None
    if snap is None:
        print("null")
        return 0
    games = load(GAMES, [])
    extra = load(EXTRA, [])
    fd = load(FD, {})
    hist = history_games()
    print(json.dumps(enrich(snap, games, extra, fd, hist), ensure_ascii=False))
    return 0


def clamp(x, lo, hi):
    return max(lo, min(hi, x))


def recency_weight(at, ref, half_life_days=75):
    if not at or not ref:
        return 1.0
    age = max(0.0, (ref - float(at)) / 86400.0)
    return 0.5 ** (age / half_life_days)


def cmd_calibrate(_argv):
    db = load(PRED, {})
    if not isinstance(db, dict):
        db = {}
    games = load(GAMES, [])
    extra = load(EXTRA, [])
    fd = load(FD, {})
    hist = history_games()
    if FOTMOB is not None:
        FOTMOB.set_budget(12)
    items = [enrich(v, games, extra, fd, hist) for v in db.values() if isinstance(v, dict)]
    items = [x for x in items if not x.get("noPrediction") and (x.get("actual") or {}).get("found")]
    items.sort(key=lambda x: (x.get("at") or 0))
    n = len(items)
    ref = max([float(x.get("at") or 0) for x in items], default=0)

    # --- xG : biais et MAE pondérés par la récence ---
    xg = [x for x in items if (x.get("actual") or {}).get("xgH") is not None and (x.get("actual") or {}).get("xgA") is not None]
    xg_sources = Counter((x.get("actual") or {}).get("xgSource") or "inconnu" for x in xg)
    wsum = 0.0
    bias_h = bias_a = mae_h = mae_a = 0.0
    for x in xg:
        w = recency_weight(x.get("at"), ref)
        eh = float(x["actual"]["xgH"]) - float(x.get("lh") or 0)
        ea = float(x["actual"]["xgA"]) - float(x.get("la") or 0)
        bias_h += w * eh
        bias_a += w * ea
        mae_h += w * abs(eh)
        mae_a += w * abs(ea)
        wsum += w
    if wsum > 0:
        bias_h /= wsum
        bias_a /= wsum
        mae_h /= wsum
        mae_a /= wsum
    # --- Calibration sur tous les matchs (historique Football-Data) ---
    # Le direct ne voit que les pronostics enregistrés. L'historique apporte
    # des centaines de matchs avec xG5 roulant et cotes de clôture, et sert de
    # prior robuste ; les pronostics suivis le corrigent au fil de l'eau.
    hist = load(HIST, {})
    if not isinstance(hist, dict) or int(hist.get("n") or 0) < 20:
        hist = {}
    hist_model = (hist.get("model") or {}) if hist else {}
    hist_prob = (hist.get("prob") or {}) if hist else {}
    hist_n = int(hist.get("n") or 0)
    hist_xg = int(hist.get("xgN") or 0)
    hist_w = min(hist_xg, 400)
    live_w = wsum
    if hist_w > 0:
        comb_bias_h = (bias_h * live_w + float(hist_model.get("biasH") or 0.0) * hist_w) / (live_w + hist_w)
        comb_bias_a = (bias_a * live_w + float(hist_model.get("biasA") or 0.0) * hist_w) / (live_w + hist_w)
        total_w = live_w + hist_w
        adj_h = clamp(comb_bias_h * total_w / (total_w + 10), -CLAMP, CLAMP) if (len(xg) + hist_xg) >= 3 else 0.0
        adj_a = clamp(comb_bias_a * total_w / (total_w + 10), -CLAMP, CLAMP) if (len(xg) + hist_xg) >= 3 else 0.0
    else:
        adj_h = clamp(bias_h * wsum / (wsum + 10), -CLAMP, CLAMP) if len(xg) >= 3 else 0.0
        adj_a = clamp(bias_a * wsum / (wsum + 10), -CLAMP, CLAMP) if len(xg) >= 3 else 0.0

    # --- Biais par équipe (diagnostic, non appliqué pour l'instant) ---
    team_acc = {}
    for x in xg:
        w = recency_weight(x.get("at"), ref)
        eh = float(x["actual"]["xgH"]) - float(x.get("lh") or 0)
        ea = float(x["actual"]["xgA"]) - float(x.get("la") or 0)
        ha = (x.get("home") or {}).get("abbr") or ""
        aa = (x.get("away") or {}).get("abbr") or ""
        for ab, bf, ba in ((ha, eh, ea), (aa, ea, eh)):
            if not ab:
                continue
            if ab not in team_acc:
                team_acc[ab] = {"n": 0, "wf": 0.0, "wa": 0.0, "w": 0.0}
            t = team_acc[ab]
            t["n"] += 1
            t["wf"] += w * bf
            t["wa"] += w * ba
            t["w"] += w
    teams = []
    for ab, t in team_acc.items():
        if t["w"] <= 0:
            continue
        teams.append({
            "abbr": ab, "n": t["n"],
            "biasFor": round(t["wf"] / t["w"], 3),
            "biasAgainst": round(t["wa"] / t["w"], 3),
        })
    teams.sort(key=lambda t: (-t["n"], t["abbr"]))

    # --- Probabilités : température + mélange avec le marché ---
    raw_items = []
    for x in items:
        raw = score_probs(float(x.get("lh") or 1.35), float(x.get("la") or 1.15))
        raw_items.append((x, raw, market_probs(x.get("market"))))
    best = None
    if n > 0:
        temps = [0.6 + 0.05 * i for i in range(25)]  # 0.60 .. 1.80
        blends = [0.0 + 0.05 * i for i in range(21)]  # 0.00 .. 1.00
        for t in temps:
            for b in blends:
                s = 0.0
                wm = 0.0
                for x, raw, mp in raw_items:
                    if b < 0.999 and mp is None:
                        continue
                    p = apply_calib(raw, t, b, x.get("market"))
                    w = recency_weight(x.get("at"), ref)
                    s += w * brier3(p, x["actual"]["result"])
                    wm += w
                if wm <= 0:
                    continue
                score = s / wm
                if best is None or score < best[0]:
                    best = (score, t, b)
    if best is None:
        temp_best, blend_best = 1.0, 1.0
    else:
        temp_best, blend_best = best[1], best[2]
    # Température : moyenne pondérée direct + historique, puis shrinkage.
    hist_n_w = min(hist_n, 400)
    hist_temp = float(hist_prob.get("temp") or 1.0)
    if hist_n_w > 0:
        comb_temp = (temp_best * n + hist_temp * hist_n_w) / (n + hist_n_w)
        comb_n = n + hist_n_w
        temp_final = 1.0 + (comb_temp - 1.0) * (comb_n / (comb_n + 10.0))
    else:
        shrink = n / (n + 10.0)
        temp_final = 1.0 + (temp_best - 1.0) * shrink
        if n < 3:
            temp_final = 1.0
    # La base avant-match mélange déjà cotes et xG (70/30) : on ne réapplique
    # pas un second mélange marché. On garde le blend appris comme diagnostic.
    blend_final = 1.0
    if hist:
        blend_suggested = float(hist_prob.get("blendSuggested") or 1.0)
    else:
        blend_suggested = 1.0 if n < 3 else blend_best

    # --- Brier du modèle calibré et du marché ---
    brier_cal = brier_raw = brier_mkt = 0.0
    wsum2 = wmkt = 0.0
    for x, raw, mp in raw_items:
        w = recency_weight(x.get("at"), ref)
        p = apply_calib(raw, temp_final, blend_final, x.get("market"))
        brier_cal += w * brier3(p, x["actual"]["result"])
        brier_raw += w * brier3(raw, x["actual"]["result"])
        wsum2 += w
        if mp is not None:
            brier_mkt += w * brier3({"h": mp[0], "d": mp[1], "a": mp[2]}, x["actual"]["result"])
            wmkt += w
    if wsum2 > 0:
        brier_cal /= wsum2
        brier_raw /= wsum2
    if wmkt > 0:
        brier_mkt /= wmkt
    skill = (1 - brier_cal / brier_mkt) if brier_mkt > 0 else None

    # --- Historique par match ---
    history = []
    for x in items:
        ev = x.get("eval") or {}
        history.append({
            "id": x.get("id"), "at": x.get("at"),
            "label": (x.get("home", {}).get("abbr") or "") + "-" + (x.get("away", {}).get("abbr") or ""),
            "predH": round(float(x.get("lh") or 0), 2), "predA": round(float(x.get("la") or 0), 2),
            "actH": x["actual"].get("xgH"), "actA": x["actual"].get("xgA"),
            "xgSource": x["actual"].get("xgSource"),
            "result": x["actual"]["result"],
            "brier": ev.get("brier"), "marketBrier": ev.get("marketBrier"),
            "xErrH": ev.get("xErrH"), "xErrA": ev.get("xErrA"),
            "hit": ev.get("hit"), "overHit": ev.get("overHit"), "bttsHit": ev.get("bttsHit"),
        })

    # --- Courbes roulantes (fenêtre 5) ---
    rolling = []
    for i in range(n):
        window = items[max(0, i - 4):i + 1]
        wb = [x["eval"]["brier"] for x in window if x.get("eval")]
        wm = [x["eval"].get("marketBrier") for x in window if x.get("eval") and x["eval"].get("marketBrier") is not None]
        wx = [x for x in window if x["eval"] and x["eval"].get("xErrH") is not None and x["eval"].get("xErrA") is not None]
        rolling.append({
            "i": i,
            "brier": round(sum(wb) / len(wb), 4) if wb else None,
            "marketBrier": round(sum(wm) / len(wm), 4) if wm else None,
            "mae": round(sum(abs(x["eval"]["xErrH"]) + abs(x["eval"]["xErrA"]) for x in wx) / (2 * len(wx)), 3) if wx else None,
            "biasH": round(sum(x["eval"]["xErrH"] for x in wx) / len(wx), 3) if wx else None,
            "biasA": round(sum(x["eval"]["xErrA"] for x in wx) / len(wx), 3) if wx else None,
        })

    # --- Diagramme de fiabilité (toutes les probabilités, 5 classes) ---
    bins = [{"lo": i * 20, "hi": (i + 1) * 20, "n": 0, "pred": 0.0, "obs": 0} for i in range(5)]
    for x in items:
        p = {"h": x.get("h", 0), "d": x.get("d", 0), "a": x.get("a", 0)}
        res = x["actual"]["result"]
        for key, cls in (("h", "H"), ("d", "D"), ("a", "A")):
            prob = float(p.get(key) or 0)
            idx = min(4, max(0, int(prob * 5)))
            b = bins[idx]
            b["n"] += 1
            b["pred"] += prob
            b["obs"] += 1 if res == cls else 0
    reliability = []
    for b in bins:
        if b["n"] == 0:
            continue
        reliability.append({
            "bin": str(b["lo"]) + "-" + str(b["hi"]) + "%",
            "n": b["n"],
            "pred": round(b["pred"] / b["n"], 3),
            "obs": round(b["obs"] / b["n"], 3),
        })

    # --- Succès bruts ---
    hits = sum(1 for x in items if x["eval"]["hit"]) / n if n else 0.0
    over_hits = sum(1 for x in items if x["eval"]["overHit"]) / n if n else 0.0
    btts_hits = sum(1 for x in items if x["eval"]["bttsHit"]) / n if n else 0.0
    market_hits = 0
    market_n = 0
    for x, raw, mp in raw_items:
        if mp is None:
            continue
        market_n += 1
        best_m = max((("H", mp[0]), ("D", mp[1]), ("A", mp[2])), key=lambda y: y[1])[0]
        if best_m == x["actual"]["result"]:
            market_hits += 1
    market_hit = market_hits / market_n if market_n else 0.0

    cal = {
        "n": n, "xgN": len(xg), "marketN": sum(1 for _, _, mp in raw_items if mp is not None),
        "nHist": hist_n, "xgNHist": hist_xg,
        "nTotal": n + hist_n, "xgNTotal": len(xg) + hist_xg,
        "xgSources": dict(xg_sources),
        "updated": int(dt.datetime.now(dt.timezone.utc).timestamp()),
        "model": {
            "biasH": round(bias_h, 3), "biasA": round(bias_a, 3),
            "maeH": round(mae_h, 3), "maeA": round(mae_a, 3),
            "brier": round(brier_cal, 4), "brierRaw": round(brier_raw, 4),
            "hit": round(hits, 4), "overHit": round(over_hits, 4), "bttsHit": round(btts_hits, 4),
        },
        "market": {
            "brier": round(brier_mkt, 4),
            "hit": round(market_hit, 4),
        },
        "prob": {
            "temp": round(temp_final, 3),
            "tempLive": round(temp_best, 3),
            "tempHist": round(hist_temp, 3) if hist else None,
            "histWeight": round(hist_n_w, 1),
            "blend": 1.0,
            "blendSuggested": round(blend_suggested, 3),
            "brierCal": round(brier_cal, 4),
            "skill": None if skill is None else round(skill, 4),
        },
        "adj": {"h": round(adj_h, 3), "a": round(adj_a, 3)},
        "marketLambda": (hist.get("marketLambda") if hist else None),
        "hist": ({
            "n": hist_n, "xgN": hist_xg,
            "model": hist_model, "prob": hist_prob,
            "updated": hist.get("updated"), "byLeague": hist.get("byLeague"),
        } if hist else None),
        "history": history,
        "rolling": rolling,
        "reliability": reliability,
        "teams": teams,
        "note": "Calibration sur tous les matchs Football-Data avec xG (historique) + les pronostics suivis. "
                "xG : biais pondéré par la récence, shrinkage. Source du xG : Football-Data, sinon FotMob. "
                "Probabilités : température + mélange modèle/marché. L'historique sert de prior robuste, "
                "les pronostics suivis le corrigent.",
    }
    dump(CAL, cal)
    print(json.dumps(cal, ensure_ascii=False))
    return 0


def main():
    if len(sys.argv) < 2:
        print(__doc__, file=sys.stderr)
        return 2
    cmd = sys.argv[1]
    if cmd == "save":
        return cmd_save(sys.argv[2:])
    if cmd == "list":
        return cmd_list(sys.argv[2:])
    if cmd == "get":
        return cmd_get(sys.argv[2:])
    if cmd == "calibrate":
        return cmd_calibrate(sys.argv[2:])
    print("commande inconnue: " + cmd, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
