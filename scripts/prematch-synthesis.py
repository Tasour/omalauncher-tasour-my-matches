#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Synthèse avant-match par matrice de vecteurs et modèle local qwen2.5-3b.

Usage:
  prematch-synthesis.py get [id]
  prematch-synthesis.py ensure [id] [--force]
  prematch-synthesis.py build [id]
  prematch-synthesis.py test [id]
"""
import datetime as dt
import fcntl
import hashlib
import json
import math
import os
import re
import subprocess
import sys
import time
import urllib.request

HOME = os.path.expanduser("~")
CACHE = os.path.join(HOME, ".cache")
WIDGETS = os.path.join(HOME, ".config", "omalauncher", "widgets")
FA = os.path.join(CACHE, "espn-fd-analysis.json")
FD = os.path.join(CACHE, "espn-fd.json")
GAMES = os.path.join(CACHE, "espn-games.json")
EXTRA = os.path.join(CACHE, "espn-extra.json")
HIST = os.path.join(CACHE, "espn-history.json")
TABLES = os.path.join(CACHE, "espn-standings.json")
PRED = os.path.join(CACHE, "prematch-predictions.json")
CAL = os.path.join(CACHE, "prematch-calibration.json")
MATCH = os.path.join(CACHE, "prematch-match.json")
ODDS = os.path.join(CACHE, "espn-odds", "current.json")
OUT = os.path.join(CACHE, "prematch-synthesis.json")
LOCK = os.path.join(CACHE, "prematch-synthesis.lock")

AI_HOME = os.path.join(HOME, ".local", "share", "owl-ai")
AI_BIN = os.path.join(AI_HOME, "llama-b12003", "llama-server")
AI_MODEL_3B = os.path.join(AI_HOME, "qwen2.5-3b-instruct-q3_k_m.gguf")
AI_MODEL_15B = os.path.join(AI_HOME, "qwen2.5-1.5b-instruct-q4_k_m.gguf")
AI_MODEL_L32 = os.path.join(AI_HOME, "Llama-3.2-1B-Instruct-Q5_K_M.gguf")
AI_MODEL_05B = os.path.join(AI_HOME, "qwen2.5-0.5b-instruct-q4_k_m.gguf")
AI_PORT = 8402
TARGET_WORDS = 500
MIN_WORDS = 430
MAX_WORDS = 580

SCENARIOS = [
    "h", "d", "a", "over", "under", "open", "closed",
    "ctrl_h", "ctrl_a", "press_h", "press_a", "transition", "setpiece",
    "fatigue_h", "fatigue_a", "fragile_h", "fragile_a", "volatile",
    "momentum_h", "momentum_a", "finish_h", "finish_a",
    "pressure_h", "pressure_a", "value_h", "value_a",
]

OUTCOME = ("h", "d", "a")
SHAPE_KEYS = [
    "open", "closed", "ctrl_h", "ctrl_a", "press_h", "press_a",
    "transition", "setpiece", "fatigue_h", "fatigue_a",
    "fragile_h", "fragile_a", "volatile", "momentum_h",
    "momentum_a", "finish_h", "finish_a", "pressure_h", "pressure_a",
]

TAGS = {
    "h": "avantage domicile",
    "a": "avantage extérieur",
    "d": "match serré",
    "over": "spectacle offensif",
    "under": "match fermé",
    "open": "jeu ouvert",
    "closed": "bloc fermé",
    "ctrl_h": "contrôle domicile",
    "ctrl_a": "contrôle extérieur",
    "press_h": "pressing domicile",
    "press_a": "pressing extérieur",
    "transition": "transitions",
    "setpiece": "coups de pied arrêtés",
    "fatigue_h": "fatigue domicile",
    "fatigue_a": "fatigue extérieur",
    "fragile_h": "fragilité domicile",
    "fragile_a": "fragilité extérieur",
    "volatile": "imprévisible",
    "momentum_h": "dynamique domicile",
    "momentum_a": "dynamique extérieur",
    "finish_h": "finition domicile",
    "finish_a": "finition extérieur",
    "pressure_h": "pression domicile",
    "pressure_a": "pression extérieur",
    "value_h": "valeur domicile",
    "value_a": "valeur extérieur",
}


def load(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def dump(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, path)


def num(v, default=0.0):
    try:
        if v is None or isinstance(v, bool):
            return default
        x = float(v)
        return x if math.isfinite(x) else default
    except Exception:
        return default


def mean(values, default=0.0):
    xs = [num(v) for v in values if v is not None]
    return sum(xs) / len(xs) if xs else default


def clamp(x, lo, hi):
    return max(lo, min(hi, x))


def fr2(x, d=2):
    return ("%." + str(d) + "f") % num(x)


def frm(x, d=2):
    return fr2(x, d).replace(".", ",")


def sg(x, d=2):
    x = num(x)
    return ("+" if x > 0 else "") + frm(x, d)


def fx(x, d=2):
    return "n/a" if x is None else frm(x, d)


def word_count(text):
    return len(re.findall(r"[\wÀ-ÿ'’-]+", text or "", re.UNICODE))


def norm3(h, d, a):
    h, d, a = num(h), num(d), num(a)
    s = h + d + a
    if s <= 0:
        return 1 / 3, 1 / 3, 1 / 3
    return h / s, d / s, a / s


def softmax(vals):
    m = max(vals)
    ex = [math.exp(v - m) for v in vals]
    s = sum(ex) or 1.0
    return [v / s for v in ex]


def pois(lam, k):
    return math.exp(-lam) * lam ** k / math.factorial(k)


def score_probs(lh, la, n=8):
    cells = [(i, j, pois(lh, i) * pois(la, j)) for i in range(n) for j in range(n)]
    tot = sum(c[2] for c in cells) or 1.0
    hw = sum(c[2] for c in cells if c[0] > c[1]) / tot
    dr = sum(c[2] for c in cells if c[0] == c[1]) / tot
    aw = sum(c[2] for c in cells if c[0] < c[1]) / tot
    over = sum(c[2] for c in cells if c[0] + c[1] >= 3) / tot
    btts = sum(c[2] for c in cells if c[0] > 0 and c[1] > 0) / tot
    best = max(cells, key=lambda c: c[2])
    return {
        "h": hw, "d": dr, "a": aw, "over": over, "btts": btts,
        "best": str(best[0]) + "-" + str(best[1]),
        "bestP": best[2] / tot, "lh": lh, "la": la,
    }


def market_probs(odds):
    if not isinstance(odds, dict):
        return None
    h, d, a = num(odds.get("h")), num(odds.get("d")), num(odds.get("a"))
    if h > 1 and d > 1 and a > 1:
        p = norm3(1 / h, 1 / d, 1 / a)
        return {"h": p[0], "d": p[1], "a": p[2]}
    return None


def market_total(odds):
    if not isinstance(odds, dict):
        return None
    ov, un = num(odds.get("tov")), num(odds.get("tuv"))
    if ov > 1 and un > 1:
        po = 1 / ov
        pu = 1 / un
        s = po + pu
        if s > 0:
            return po / s, pu / s
    return None


def form_points(form):
    return sum({"V": 3, "N": 1, "D": 0}.get(c, 0) for c in (form or ""))


def form_count(form):
    return (
        sum(1 for c in (form or "") if c == "V"),
        sum(1 for c in (form or "") if c == "N"),
        sum(1 for c in (form or "") if c == "D"),
    )


def roll_points(r):
    return {"V": 3, "N": 1, "D": 0}.get(r.get("r"), 0)


def rolls_of(team):
    return [r for r in (team.get("rolls") or []) if isinstance(r, dict)]


def recent_rolls(team, n):
    return rolls_of(team)[-n:]


def agg_rolls(rs):
    rs = [r for r in rs if isinstance(r, dict)]
    if not rs:
        return {"n": 0, "ppg": 0, "gf": 0, "ga": 0, "xg": 0, "xga": 0,
                "over": 0, "btts": 0, "cs": 0, "fts": 0}
    n = len(rs)
    return {
        "n": n,
        "ppg": sum(roll_points(r) for r in rs) / n,
        "gf": mean([r.get("gf") for r in rs]),
        "ga": mean([r.get("ga") for r in rs]),
        "xg": mean([r.get("xgm") for r in rs]),
        "xga": mean([r.get("xam") for r in rs]),
        "over": sum(1 for r in rs if num(r.get("gf")) + num(r.get("ga")) >= 3),
        "btts": sum(1 for r in rs if num(r.get("gf")) > 0 and num(r.get("ga")) > 0),
        "cs": sum(1 for r in rs if num(r.get("ga")) == 0),
        "fts": sum(1 for r in rs if num(r.get("gf")) == 0),
    }


def home_away(team):
    rs = rolls_of(team)
    home = agg_rolls([r for r in rs if r.get("home")])
    away = agg_rolls([r for r in rs if not r.get("home")])
    return home, away


def parse_date(s):
    try:
        return dt.datetime.strptime(str(s)[:10], "%Y-%m-%d").replace(tzinfo=dt.timezone.utc)
    except Exception:
        return None


def rest_days(team, match_at):
    rs = rolls_of(team)
    if not rs:
        return None
    d = parse_date(rs[-1].get("d"))
    if not d:
        return None
    return max(0.0, (num(match_at) - d.timestamp()) / 86400.0)


def team_data(fa, name):
    if not fa:
        return {}, None
    ab = (fa.get("by_name") or {}).get((name or "").lower())
    return (fa.get("teams") or {}).get(ab, {}) if ab else {}, ab


def standing_for(tables, league, abbr):
    for lg in tables or []:
        if lg.get("league") != league:
            continue
        for t in lg.get("teams") or []:
            if t.get("abbr") == abbr:
                return t
    return None


def all_matches(ctx):
    out = []
    seen = set()
    for g in ctx.get("games") or []:
        if isinstance(g, dict):
            gid = str(g.get("id") or "")
            if gid and gid in seen:
                continue
            if gid:
                seen.add(gid)
            out.append(g)
    for g in ctx.get("extra") or []:
        if isinstance(g, dict):
            gid = str(g.get("id") or "")
            if gid and gid in seen:
                continue
            if gid:
                seen.add(gid)
            out.append(g)
    hist = ctx.get("hist") or {}
    for lg in hist.values():
        if isinstance(lg, list):
            for g in lg:
                if not isinstance(g, dict):
                    continue
                gid = str(g.get("id") or "")
                if gid and gid in seen:
                    continue
                if gid:
                    seen.add(gid)
                out.append(g)
    return out


def find_match(ctx, match_id):
    candidates = []
    sel = ctx.get("match") or {}
    if sel:
        candidates.append(sel)
    candidates.extend(all_matches(ctx))
    if match_id:
        for g in candidates:
            if str(g.get("id") or "") == str(match_id):
                return g
    preds = ctx.get("pred") or {}
    if match_id and match_id in preds:
        p = preds[match_id]
        return {
            "id": match_id, "league": p.get("league"), "at": p.get("at"),
            "home": p.get("home"), "away": p.get("away"), "odds": p.get("market"),
        }
    if not match_id and sel:
        return sel
    return None


def h2h_summary(match, ctx, h_abbr, a_abbr, match_at):
    src = match.get("h2h") if isinstance(match, dict) else None
    if isinstance(src, dict) and all(k in src for k in ("n", "hw", "d", "aw")):
        n = max(1, num(src.get("n")))
        return {
            "n": n, "hw": num(src.get("hw")), "d": num(src.get("d")),
            "aw": num(src.get("aw")), "avg": num(src.get("avg")),
            "btts": num(src.get("btts")), "over": num(src.get("over")),
        }
    ms = []
    for g in all_matches(ctx):
        if (g.get("state") or "") != "post":
            continue
        h = (g.get("home") or {}).get("abbr")
        a = (g.get("away") or {}).get("abbr")
        if {h, a} == {h_abbr, a_abbr} and num(g.get("at")) < num(match_at):
            ms.append(g)
    ms.sort(key=lambda g: num(g.get("at")), reverse=True)
    ms = ms[:8]
    if not ms:
        return None
    hw = d = aw = over = btts = 0
    goals = []
    for g in ms:
        hs, as_ = num((g.get("home") or {}).get("score")), num((g.get("away") or {}).get("score"))
        if (g.get("home") or {}).get("abbr") != h_abbr:
            hs, as_ = as_, hs
        if hs > as_:
            hw += 1
        elif hs == as_:
            d += 1
        else:
            aw += 1
        goals.append(hs + as_)
        if hs + as_ >= 3:
            over += 1
        if hs > 0 and as_ > 0:
            btts += 1
    n = len(ms)
    return {
        "n": n, "hw": hw, "d": d, "aw": aw,
        "avg": mean(goals), "btts": btts / n, "over": over / n,
    }


def build_context(match_id, ctx):
    match = find_match(ctx, match_id)
    if not match:
        return None
    fa = ctx.get("fa") or {}
    hname = ((match.get("home") or {}).get("name") or (match.get("home") or {}).get("abbr") or "")
    aname = ((match.get("away") or {}).get("name") or (match.get("away") or {}).get("abbr") or "")
    H, hab = team_data(fa, hname)
    A, aab = team_data(fa, aname)
    if not H or not A:
        return None
    mid = str(match.get("id") or match_id or "")
    league = match.get("league") or H.get("lg") or ""
    at = num(match.get("at"))
    match_at = at or time.time()
    odds = match.get("odds") if isinstance(match.get("odds"), dict) else None
    pred = (ctx.get("pred") or {}).get(mid) or {}
    cal = ctx.get("cal") or {}
    hh = h2h_summary(match, ctx, hab, aab, match_at)
    hs = standing_for(ctx.get("tables"), league, hab)
    as_ = standing_for(ctx.get("tables"), league, aab)
    hhome, haway = home_away(H)
    ahome, aaway = home_away(A)
    hlast = recent_rolls(H, 10)
    alast = recent_rolls(A, 10)
    return {
        "id": mid, "match": match, "H": H, "A": A, "hab": hab, "aab": aab, "fa": fa,
        "proxy": bool(H.get("proxy") or A.get("proxy")),
        "hname": hname, "aname": aname, "league": league, "at": match_at,
        "odds": odds, "pred": pred, "cal": cal, "h2h": hh,
        "hstand": hs, "astand": as_,
        "hhome": hhome, "haway": haway, "ahome": ahome, "aaway": aaway,
        "hlast": hlast, "alast": alast,
        "hrest": rest_days(H, match_at), "arest": rest_days(A, match_at),
        "info": match.get("info") or {},
        "lineups": match.get("lineups"),
        "injuries": match.get("injuries"),
        "news": match.get("news"),
    }


def add(vecs, source, family, statement, evidence, deltas, conf=0.6, tags=None):
    clean = {}
    for k, v in (deltas or {}).items():
        if k in SCENARIOS and abs(num(v)) > 1e-9:
            clean[k] = num(v)
    if not clean:
        return
    strength = max(abs(v) for v in clean.values()) * clamp(conf, 0, 1)
    vecs.append({
        "source": source, "family": family, "statement": statement,
        "evidence": evidence, "deltas": clean,
        "confidence": round(clamp(conf, 0, 1), 2),
        "strength": round(strength, 3),
        "tags": tags or [],
    })


def vector_matrix(c):
    H, A = c["H"], c["A"]
    hn, an = c["hname"], c["aname"]
    proxy = bool(c.get("proxy"))
    vecs = []
    hpts, apts = form_points(H.get("form")), form_points(A.get("form"))
    hw, hd, hl = form_count(H.get("form"))
    aw, ad, al = form_count(A.get("form"))
    hgoals, agoals = num(H.get("goals5")), num(A.get("goals5"))
    hxgd, axgd = num(H.get("xgd5")), num(A.get("xgd5"))
    hgap, agap = num(H.get("gap5")), num(A.get("gap5"))
    htrend, atrend = num(H.get("trendXgd")), num(A.get("trendXgd"))

    add(vecs, "Tendances", "forme",
        "%s prend %d points sur ses 5 derniers matchs, %s %d." % (hn, hpts, an, apts),
        "%s : %dV-%dN-%dD · %s : %dV-%dN-%dD" % (hn, hw, hd, hl, an, aw, ad, al),
        {"momentum_h": (hpts - apts) / 15.0 * 0.9, "h": (hpts - apts) / 15.0 * 0.22,
         "a": -(hpts - apts) / 15.0 * 0.22},
        conf=0.72 if abs(hpts - apts) >= 3 else 0.5,
        tags=["momentum_h" if hpts > apts else "momentum_a" if apts > hpts else "d"])

    add(vecs, "Tendances", "forme",
        "Le differentiel de buts sur 5 matchs est de %s pour %s et %s pour %s." % (sg(H.get("gd5")), hn, sg(A.get("gd5")), an),
        ("differentiel 5 : %s · %s" if proxy else "xGD 5 : %s · %s") % (sg(hxgd), sg(axgd)),
        {"h": (hxgd - axgd) * 0.16, "a": -(hxgd - axgd) * 0.16,
         "momentum_h": max(0, htrend) * 0.35, "momentum_a": max(0, atrend) * 0.35},
        conf=0.6)

    hg = agg_rolls(c["hlast"][-5:])
    ag = agg_rolls(c["alast"][-5:])
    total_goals = hg["gf"] + ag["gf"]
    if total_goals >= 2.8:
        add(vecs, "Tendances", "forme",
            "Les deux attaques produisent %s buts par match en cumule recent." % frm(total_goals, 1),
            "BTTS %d/%d et %d/%d · +2,5 %d/%d et %d/%d" % (hg["btts"], max(1, hg["n"]), ag["btts"], max(1, ag["n"]), hg["over"], max(1, hg["n"]), ag["over"], max(1, ag["n"])),
            {"over": 0.34, "open": 0.30}, conf=0.58, tags=["over", "open"])
    elif total_goals <= 2.0:
        add(vecs, "Tendances", "forme",
            "Le rythme cumule des deux equipes reste bas (%s buts par match)." % frm(total_goals, 1),
            "clean sheets : %d et %d sur 5" % (hg["cs"], ag["cs"]),
            {"under": 0.3, "closed": 0.26}, conf=0.55, tags=["under", "closed"])

    if hg["cs"] + ag["cs"] >= 3:
        add(vecs, "Tendances", "forme",
            "Les deux equipes savent verrouiller : %d clean sheets sur les 5 derniers matchs cumules." % (hg["cs"] + ag["cs"]),
            "Buts encaisses sur 5 : %s et %s" % (frm(H.get("xga5")), frm(A.get("xga5"))),
            {"under": 0.24, "closed": 0.22}, conf=0.5, tags=["under", "closed"])

    hsplit, asplit = c["hhome"], c["aaway"]
    if hsplit["n"] >= 3 and asplit["n"] >= 3:
        sd = hsplit["ppg"] - asplit["ppg"]
        add(vecs, "Tendances", "forme",
            "%s est a %s pt/match a domicile, %s a %s pt/match a l'exterieur." % (hn, fr2(hsplit["ppg"], 2), an, fr2(asplit["ppg"], 2)),
            "Domicile %s : %s xG / %s xGA · Exterieur %s : %s xG / %s xGA" % (hn, frm(hsplit["xg"]), frm(hsplit["xga"]), an, frm(asplit["xg"]), frm(asplit["xga"])),
            {"h": sd * 0.16, "a": -sd * 0.16, "ctrl_h": max(0, sd) * 0.18, "fragile_a": max(0, sd) * 0.12},
            conf=0.5, tags=["ctrl_h" if sd > 0 else "fragile_a"])

    if (H.get("tone") == "good") != (A.get("tone") == "good"):
        good = H if H.get("tone") == "good" else A
        bad = A if H.get("tone") == "good" else H
        add(vecs, "Tendances", "forme",
            "Le signal de forme oppose %s (%s) a %s (%s)." % (good.get("name"), good.get("signal"), bad.get("name"), bad.get("signal")),
            "Phase en cours : %s / %s" % ((H.get("phaseNow") or {}).get("short"), (A.get("phaseNow") or {}).get("short")),
            {"h" if good is H else "a": 0.22, "momentum_h" if good is H else "momentum_a": 0.3,
             "fragile_h" if bad is H else "fragile_a": 0.2},
            conf=0.48)

    for side, t, other in (("h", H, A), ("a", A, H)):
        trend = num(t.get("trendXgd"))
        if abs(trend) >= 0.2:
            add(vecs, "Trajectoire", "trajectoire",
                ("La trajectoire de buts de %s %s (%s sur la periode)." if proxy else "La trajectoire xGD de %s %s (%s sur la periode).") % (t.get("name"), "monte" if trend > 0 else "decroche", sg(trend)),
                "Dernier croisement reel/attendu : %s" % ((t.get("lastCross") or {}).get("d", "aucun")),
                {("momentum_" + side): abs(trend) * 0.65, side: trend * 0.22},
                conf=0.58, tags=["momentum_" + side])
        gap = num(t.get("gap5"))
        if gap >= 0.16:
            add(vecs, "Trajectoire", "trajectoire",
                "%s vit au-dessus de son jeu : %s buts de plus que les xG sur la periode." % (t.get("name"), sg(gap)),
                "Points reels %s vs attendus %s sur 5" % (sg((t.get("deserved") or {}).get("ppm5")), sg((t.get("deserved") or {}).get("xppm5"))),
                {side: -0.22, ("fragile_" + side): 0.34, "volatile": 0.10},
                conf=0.6, tags=["fragile_" + side, "volatile"])
        elif gap <= -0.16:
            add(vecs, "Trajectoire", "trajectoire",
                "%s est en retard sur son jeu : %s buts de moins que les xG sur la periode." % (t.get("name"), sg(gap)),
                "Points reels %s vs attendus %s sur 5" % (sg((t.get("deserved") or {}).get("ppm5")), sg((t.get("deserved") or {}).get("xppm5"))),
                {side: 0.20, ("fragile_" + side): 0.12},
                conf=0.58, tags=["momentum_" + side])
        ph = t.get("phaseNow") or {}
        if ph.get("tone") == "good":
            add(vecs, "Trajectoire", "trajectoire",
                "La phase en cours de %s est positive (%s)." % (t.get("name"), ph.get("short")),
                ph.get("copy", ""), {("momentum_" + side): 0.22, side: 0.10}, conf=0.42)
        elif ph.get("tone") in ("warn", "bad"):
            add(vecs, "Trajectoire", "trajectoire",
                "La phase en cours de %s est fragile (%s)." % (t.get("name"), ph.get("short")),
                ph.get("copy", ""), {("fragile_" + side): 0.24, side: -0.10}, conf=0.42)

    hstyle, astyle = H.get("style"), A.get("style")
    if hstyle and astyle:
        hpp, app = num(hstyle.get("ppda5")), num(astyle.get("ppda5"))
        hsh, ash = num(hstyle.get("share5")), num(astyle.get("share5"))
        if hpp + 2 <= app:
            add(vecs, "Plan de jeu", "style",
                "%s presse nettement plus haut que %s (PPDA %s vs %s)." % (hn, an, frm(hpp, 1), frm(app, 1)),
                "Territoire : %s%% vs %s%%" % (frm(hsh, 0), frm(ash, 0)),
                {"press_h": 0.32, "transition": 0.24, "open": 0.16, "ctrl_h": 0.12 if hsh >= 55 else 0},
                conf=0.6, tags=["press_h", "transition"])
        if app + 2 <= hpp:
            add(vecs, "Plan de jeu", "style",
                "%s presse nettement plus haut que %s (PPDA %s vs %s)." % (an, hn, frm(app, 1), frm(hpp, 1)),
                "Territoire : %s%% vs %s%%" % (frm(ash, 0), frm(hsh, 0)),
                {"press_a": 0.32, "transition": 0.24, "open": 0.16, "ctrl_a": 0.12 if ash >= 55 else 0},
                conf=0.6, tags=["press_a", "transition"])
        if hsh >= 58:
            add(vecs, "Plan de jeu", "style",
                "%s confisque le ballon (%s%% de territoire)." % (hn, frm(hsh, 0)),
                "PPDA %s · part de territoire %s%%" % (frm(hpp, 1), frm(hsh, 0)),
                {"ctrl_h": 0.30, "closed": 0.10, "pressure_h": 0.12}, conf=0.55, tags=["ctrl_h"])
        if ash >= 58:
            add(vecs, "Plan de jeu", "style",
                "%s confisque le ballon (%s%% de territoire)." % (an, frm(ash, 0)),
                "PPDA %s · part de territoire %s%%" % (frm(app, 1), frm(ash, 0)),
                {"ctrl_a": 0.30, "closed": 0.10, "pressure_a": 0.12}, conf=0.55, tags=["ctrl_a"])
        if hpp >= 17 and app >= 17 and abs(hsh - ash) <= 6:
            add(vecs, "Plan de jeu", "style",
                "Deux equipes attentistes : le jeu peut se bloquer au milieu.",
                "PPDA %s / %s · territoire %s%% / %s%%" % (frm(hpp, 1), frm(app, 1), frm(hsh, 0), frm(ash, 0)),
                {"closed": 0.26, "under": 0.16}, conf=0.46, tags=["closed", "under"])

    hshots, ashots = num(H.get("shots5")), num(A.get("shots5"))
    hxps, axps = num(H.get("xps5")), num(A.get("xps5"))
    hfin5, afin5 = num(H.get("fin5")), num(A.get("fin5"))
    if hshots - ashots >= 2:
        add(vecs, "Profil de chances", "chances",
            "%s cree plus de volume que %s sur les 5 derniers (%s vs %s tirs/match)." % (hn, an, frm(hshots, 1), frm(ashots, 1)),
            "xG/tir : %s vs %s" % (frm(hxps, 3), frm(axps, 3)),
            {"pressure_h": 0.30, "h": 0.15, "over": 0.14}, conf=0.58, tags=["pressure_h"])
    if ashots - hshots >= 2:
        add(vecs, "Profil de chances", "chances",
            "%s cree plus de volume que %s sur les 5 derniers (%s vs %s tirs/match)." % (an, hn, frm(ashots, 1), frm(hshots, 1)),
            "xG/tir : %s vs %s" % (frm(axps, 3), frm(hxps, 3)),
            {"pressure_a": 0.30, "a": 0.15, "over": 0.14}, conf=0.58, tags=["pressure_a"])
    if hxps - axps >= 0.012:
        add(vecs, "Profil de chances", "chances",
            "%s a des occasions de meilleure qualite que %s (%s vs %s xG/tir)." % (hn, an, frm(hxps, 3), frm(axps, 3)),
            "Finition 5 : %s vs %s" % (sg(hfin5), sg(afin5)),
            {"finish_h": 0.32, "h": 0.16, "over": 0.12}, conf=0.58, tags=["finish_h"])
    if axps - hxps >= 0.012:
        add(vecs, "Profil de chances", "chances",
            "%s a des occasions de meilleure qualite que %s (%s vs %s xG/tir)." % (an, hn, frm(axps, 3), frm(hxps, 3)),
            "Finition 5 : %s vs %s" % (sg(afin5), sg(hfin5)),
            {"finish_a": 0.32, "a": 0.16, "over": 0.12}, conf=0.58, tags=["finish_a"])
    for side, t, fin5, fin in (("h", H, hfin5, num(H.get("fin"))), ("a", A, afin5, num(A.get("fin")))):
        if fin5 >= 1.0:
            add(vecs, "Profil de chances", "chances",
                "%s finit au-dessus de l'attendu sur les 5 derniers (%s buts vs xG)." % (t.get("name"), sg(fin5)),
                "Saison : %s" % sg(fin),
                {("finish_" + side): 0.26, side: 0.14, "over": 0.10}, conf=0.52, tags=["finish_" + side])
            if fin5 >= 2.2:
                add(vecs, "Profil de chances", "chances",
                    "La finition de %s est tres au-dessus de l'attendu : signal a confirmer." % t.get("name"),
                    "%s buts vs xG sur 5" % sg(fin5),
                    {("fragile_" + side): 0.20, "volatile": 0.10}, conf=0.4, tags=["fragile_" + side])
        elif fin5 <= -1.0:
            add(vecs, "Profil de chances", "chances",
                "%s gaspille sur les 5 derniers (%s buts vs xG)." % (t.get("name"), sg(fin5)),
                "Saison : %s" % sg(fin),
                {side: -0.16, "under": 0.12, ("fragile_" + side): 0.14}, conf=0.52, tags=["fragile_" + side])

    hx, ax = num(H.get("xg5")), num(A.get("xg5"))
    hxa, axa = num(H.get("xga5")), num(A.get("xga5"))
    xgw = "buts" if proxy else "xG"
    xgaw = "buts encaisses" if proxy else "xGA"
    if hx - axa >= 0.35:
        add(vecs, "Carte des attaques", "attaque",
            "%s cree %s %s quand %s concede %s : le croisement attaque/defense penche a domicile." % (hn, frm(hx), xgw, an, frm(axa)),
            "%s 5 : %s vs %s · %s 5 : %s vs %s" % (xgw, frm(hx), frm(ax), xgaw, frm(hxa), frm(axa)),
            {"h": 0.24, "over": 0.22, "pressure_h": 0.16}, conf=0.62, tags=["pressure_h", "over"])
    if ax - hxa >= 0.35:
        add(vecs, "Carte des attaques", "attaque",
            "%s cree %s %s quand %s concede %s : le croisement attaque/defense penche a l'exterieur." % (an, frm(ax), xgw, hn, frm(hxa)),
            "%s 5 : %s vs %s · %s 5 : %s vs %s" % (xgw, frm(ax), frm(hx), xgaw, frm(axa), frm(hxa)),
            {"a": 0.24, "over": 0.22, "pressure_a": 0.16}, conf=0.62, tags=["pressure_a", "over"])
    lh, la = (hx + axa) / 2.0, (ax + hxa) / 2.0
    if lh + la >= 2.85:
        add(vecs, "Carte des attaques", "attaque",
            "Les deux blocs promettent un total eleve (%s buts attendus)." % frm(lh + la, 2),
            "%s / %s pour %s · %s / %s pour %s" % (frm(hx), frm(axa), hn, frm(ax), frm(hxa), an),
            {"over": 0.28, "open": 0.22}, conf=0.6, tags=["over", "open"])
    elif lh + la <= 2.2:
        add(vecs, "Carte des attaques", "attaque",
            "Les deux blocs promettent un total bas (%s buts attendus)." % frm(lh + la, 2),
            "%s / %s pour %s · %s / %s pour %s" % (frm(hx), frm(axa), hn, frm(ax), frm(hxa), an),
            {"under": 0.28, "closed": 0.22}, conf=0.6, tags=["under", "closed"])

    for side, t in (("h", H), ("a", A)):
        axes = t.get("axes") or {}
        att, df = num(axes.get("att")), num(axes.get("def"))
        other = A if side == "h" else H
        oaxes = other.get("axes") or {}
        odef, oatt = num(oaxes.get("def")), num(oaxes.get("att"))
        if att - odef >= 15:
            add(vecs, "Radar", "radar",
                "L'attaque de %s a %d percentiles d'avance sur la defense de %s." % (t.get("name"), round(att - odef), other.get("name")),
                "Att %d vs Def %d" % (round(att), round(odef)),
                {side: 0.18, ("pressure_" + side): 0.16, "over": 0.12}, conf=0.56, tags=["pressure_" + side])
        if df >= 70 and oatt <= 40:
            add(vecs, "Radar", "radar",
                "La defense de %s (%d percentiles) face a une attaque faible de %s (%d)." % (t.get("name"), round(df), other.get("name"), round(oatt)),
                "Def %d vs Att %d" % (round(df), round(oatt)),
                {side: 0.14, "under": 0.16, ("ctrl_" + side): 0.14}, conf=0.54, tags=["under", "ctrl_" + side])
        if num(axes.get("fin")) >= 70 and num(t.get("fin")) <= -1.0:
            add(vecs, "Radar", "radar",
                "L'axe Fin de %s est haut mais la finition reelle est negative : alerte." % t.get("name"),
                "Fin %d · finition saison %s" % (round(num(axes.get("fin"))), sg(t.get("fin"))),
                {("fragile_" + side): 0.18}, conf=0.44, tags=["fragile_" + side])
        if num(axes.get("xpts")) >= 75:
            add(vecs, "Radar", "radar",
                "%s est dans le haut du championnat en points attendus (axe xPts %d)." % (t.get("name"), round(num(axes.get("xpts")))),
                "xPts %d" % round(num(axes.get("xpts"))),
                {side: 0.12, ("ctrl_" + side): 0.10}, conf=0.42)

    hsc = next((x for x in (c.get("fa", {}).get("scatter") or []) if x.get("a") == c["hab"]), None)
    asc = next((x for x in (c.get("fa", {}).get("scatter") or []) if x.get("a") == c["aab"]), None)
    if (not proxy) and hsc and asc:
        hxg_rank = sum(1 for x in (c.get("fa", {}).get("scatter") or []) if num(x.get("x")) > num(hsc.get("x")))
        axg_rank = sum(1 for x in (c.get("fa", {}).get("scatter") or []) if num(x.get("x")) > num(asc.get("x")))
        hxga_rank = sum(1 for x in (c.get("fa", {}).get("scatter") or []) if num(x.get("y")) < num(hsc.get("y")))
        axga_rank = sum(1 for x in (c.get("fa", {}).get("scatter") or []) if num(x.get("y")) < num(asc.get("y")))
        if hxg_rank <= 3 and axga_rank <= 3:
            add(vecs, "Carte des attaques", "attaque",
                "%s fait partie des meilleures attaques et %s des defenses les plus permissives du championnat." % (hn, an),
                "Rang xG : %d · rang xGA : %d" % (hxg_rank + 1, axga_rank + 1),
                {"h": 0.16, "over": 0.18, "pressure_h": 0.14}, conf=0.5)
        if axg_rank <= 3 and hxga_rank <= 3:
            add(vecs, "Carte des attaques", "attaque",
                "%s fait partie des meilleures attaques et %s des defenses les plus permissives du championnat." % (an, hn),
                "Rang xG : %d · rang xGA : %d" % (axg_rank + 1, hxga_rank + 1),
                {"a": 0.16, "over": 0.18, "pressure_a": 0.14}, conf=0.5)

    for side, t in (("h", H), ("a", A)):
        d = t.get("deserved") or {}
        gap = num(d.get("ppm")) - num(d.get("xppm"))
        gap5 = num(d.get("ppm5")) - num(d.get("xppm5"))
        if gap5 >= 0.15:
            add(vecs, "Table meritee", "merite",
                "%s surperforme sur les 5 derniers (%s pt/match de plus que son jeu)." % (t.get("name"), sg(gap5)),
                "Points 5 : %s vs attendus %s" % (sg(d.get("ppm5")), sg(d.get("xppm5"))),
                {("fragile_" + side): 0.30, side: -0.16, "volatile": 0.10}, conf=0.58, tags=["fragile_" + side])
        elif gap5 <= -0.15:
            add(vecs, "Table meritee", "merite",
                "%s merite mieux sur les 5 derniers (%s pt/match de retard sur son jeu)." % (t.get("name"), sg(gap5)),
                "Points 5 : %s vs attendus %s" % (sg(d.get("ppm5")), sg(d.get("xppm5"))),
                {side: 0.18, ("fragile_" + side): 0.08}, conf=0.58, tags=["momentum_" + side])
        if gap >= 0.2 and gap5 >= 0.1:
            add(vecs, "Table meritee", "merite",
                "La surperformance de %s n'est pas un accident isole : elle dure sur la saison." % t.get("name"),
                "Saison %s vs attendu %s · 5 derniers %s vs %s" % (sg(d.get("ppm")), sg(d.get("xppm")), sg(d.get("ppm5")), sg(d.get("xppm5"))),
                {("fragile_" + side): 0.16, "volatile": 0.08}, conf=0.44)

    for side, t in (("h", H), ("a", A)):
        rs = rolls_of(t)[-10:]
        if len(rs) < 5:
            continue
        dom = [r for r in rs if num(r.get("xgm")) >= num(r.get("xam")) + 0.35]
        suf = [r for r in rs if num(r.get("xam")) >= num(r.get("xgm")) + 0.35]
        openm = [r for r in rs if num(r.get("xgm")) > 1.6 and num(r.get("xam")) > 1.6]
        lowm = [r for r in rs if num(r.get("xgm")) < 1.3 and num(r.get("xam")) < 1.3]
        xgw2 = "buts" if proxy else "xG"
        xgaw2 = "buts encaisses" if proxy else "xGA"
        if len(dom) >= 4:
            add(vecs, "Constellation", "constellation",
                "%s domine les %s dans %d de ses 10 derniers matchs." % (t.get("name"), xgw2, len(dom)),
                "%s 5 : %s · %s 5 : %s" % (xgw2, frm(t.get("xg5")), xgaw2, frm(t.get("xga5"))),
                {("ctrl_" + side): 0.30, side: 0.16}, conf=0.58, tags=["ctrl_" + side])
        if len(suf) >= 4:
            add(vecs, "Constellation", "constellation",
                "%s subit les %s dans %d de ses 10 derniers matchs." % (t.get("name"), xgw2, len(suf)),
                "%s 5 : %s · %s 5 : %s" % (xgw2, frm(t.get("xg5")), xgaw2, frm(t.get("xga5"))),
                {("fragile_" + side): 0.28, side: -0.14}, conf=0.58, tags=["fragile_" + side])
        if len(openm) >= 3:
            add(vecs, "Constellation", "constellation",
                "%s a dispute %d matchs ouverts sur 10 (les deux equipes au-dessus de 1,6 %s)." % (t.get("name"), len(openm), xgw2),
                "%s 5 : %s · %s 5 : %s" % (xgw2, frm(t.get("xg5")), xgaw2, frm(t.get("xga5"))),
                {"over": 0.2, "open": 0.18}, conf=0.48, tags=["over", "open"])
        if len(lowm) >= 3:
            add(vecs, "Constellation", "constellation",
                "%s a dispute %d matchs fermes sur 10 (moins de 1,3 %s des deux cotes)." % (t.get("name"), len(lowm), xgw2),
                "%s 5 : %s · %s 5 : %s" % (xgw2, frm(t.get("xg5")), xgaw2, frm(t.get("xga5"))),
                {"under": 0.2, "closed": 0.18}, conf=0.48, tags=["under", "closed"])
        nd = [r for r in rs if num(r.get("xgm")) <= num(r.get("xam"))]
        if len(nd) >= 3:
            ppg = sum(roll_points(r) for r in nd) / len(nd)
            if ppg <= 0.8:
                add(vecs, "Constellation", "constellation",
                    "%s ne sait pas souffrir : %s pt/match quand elle ne domine pas les %s." % (t.get("name"), frm(ppg, 1), xgw2),
                    "%d matchs sans domination" % len(nd),
                    {("fragile_" + side): 0.22}, conf=0.5, tags=["fragile_" + side])

    players = (c.get("fa") or {}).get("players") or {}
    pmeta = (c.get("fa") or {}).get("playersMeta") or {}
    for side, abbr in (("h", c["hab"]), ("a", c["aab"])):
        ps = players.get(abbr) or []
        meta = pmeta.get(abbr) or {}
        if not ps:
            continue
        top = ps[0]
        gini = num(meta.get("gini"))
        if gini >= 0.45:
            add(vecs, "Createurs", "createurs",
                "%s depend fortement de %s (indice %.2f) : couper ce fil coupe une grande partie du jeu." % ((c["hname"] if side == "h" else c["aname"]), top.get("n"), gini),
                "%s xGC/90 · %s xGB/90 · %s minutes" % (frm(top.get("xgc")), frm(top.get("xgb")), top.get("mins")),
                {("fragile_" + side): 0.24}, conf=0.5, tags=["fragile_" + side])
            opp = c["A"] if side == "h" else c["H"]
            if opp.get("style") and num(opp.get("style", {}).get("ppda5")) <= 12:
                add(vecs, "Createurs", "createurs",
                    "%s presse haut et %s depend de %s : l'isoler est une cible." % (opp.get("name"), (c["hname"] if side == "h" else c["aname"]), top.get("n")),
                    "PPDA adverse %s" % frm(opp.get("style", {}).get("ppda5"), 1),
                    {("fragile_" + side): 0.16, ("press_" + ("a" if side == "h" else "h")): 0.12}, conf=0.46)
        if num(top.get("xgc")) >= 0.65 and num(top.get("xgb")) >= 0.35:
            add(vecs, "Createurs", "createurs",
                "%s est un tout-terrain offensif : il construit et finit les actions." % top.get("n"),
                "%s xGC/90 · %s xGB/90" % (frm(top.get("xgc")), frm(top.get("xgb"))),
                {side: 0.10, ("finish_" + side): 0.08}, conf=0.38)

    if c.get("h2h"):
        hh = c["h2h"]
        n = hh["n"]
        if n >= 3:
            diff = (hh["hw"] - hh["aw"]) / n
            add(vecs, "Historique", "h2h",
                "Les confrontations directes donnent %d victoires a %s, %d nuls, %d victoires a %s." % (hh["hw"], hn, hh["d"], hh["aw"], an),
                "%d matchs · %s buts par match" % (n, frm(hh["avg"], 2)),
                {"h": diff * 0.12, "a": -diff * 0.12}, conf=0.3, tags=["h" if diff > 0 else "a"])
            if hh["avg"] >= 2.8:
                add(vecs, "Historique", "h2h", "Les confrontations directes sont riches en buts (%s par match)." % frm(hh["avg"], 2),
                    "%d matchs" % n, {"over": 0.18, "open": 0.12}, conf=0.32, tags=["over"])
            elif hh["avg"] <= 2.1:
                add(vecs, "Historique", "h2h", "Les confrontations directes sont fermees (%s buts par match)." % frm(hh["avg"], 2),
                    "%d matchs" % n, {"under": 0.16, "closed": 0.12}, conf=0.32, tags=["under"])

    if c.get("hstand") and c.get("astand"):
        hs, as_ = c["hstand"], c["astand"]
        hr, ar = num(hs.get("rank")), num(as_.get("rank"))
        if hr and ar:
            if hr + 8 <= ar:
                add(vecs, "Classement", "classement",
                    "%s (%de) est nettement mieux classe que %s (%de)." % (hn, round(hr), an, round(ar)),
                    "%s pts vs %s pts" % (round(num(hs.get("pts"))), round(num(as_.get("pts")))),
                    {"h": 0.14, "ctrl_h": 0.12}, conf=0.4, tags=["h"])
            elif ar + 8 <= hr:
                add(vecs, "Classement", "classement",
                    "%s (%de) est nettement mieux classe que %s (%de)." % (an, round(ar), hn, round(hr)),
                    "%s pts vs %s pts" % (round(num(as_.get("pts"))), round(num(hs.get("pts")))),
                    {"a": 0.14, "ctrl_a": 0.12}, conf=0.4, tags=["a"])
        for side, st in (("h", hs), ("a", as_)):
            zone = st.get("zone")
            if zone == "red":
                add(vecs, "Classement", "classement",
                    "%s est en zone rouge : l'enjeu peut radicaliser le match." % (hn if side == "h" else an),
                    "Zone %s · %s pts" % (zone, round(num(st.get("pts")))),
                    {"volatile": 0.14, side: 0.06}, conf=0.3)

    odds = c.get("odds") or {}
    if odds:
        ho, ao = num(odds.get("ho")), num(odds.get("ao"))
        h, a = num(odds.get("h")), num(odds.get("a"))
        if ho > 1 and h > 1:
            mv = h - ho
            if mv <= -0.12:
                add(vecs, "Marche", "cotes", "La cote de %s s'est resserree : le marche a bouge vers le domicile." % hn,
                    "Cote %s -> %s" % (frm(ho), frm(h)), {"h": 0.12, "value_h": 0.08}, conf=0.36, tags=["h"])
            elif mv >= 0.12:
                add(vecs, "Marche", "cotes", "La cote de %s s'est allongee : le marche s'eloigne du domicile." % hn,
                    "Cote %s -> %s" % (frm(ho), frm(h)), {"a": 0.10}, conf=0.32, tags=["a"])
        if ao > 1 and a > 1:
            mv = a - ao
            if mv <= -0.12:
                add(vecs, "Marche", "cotes", "La cote de %s s'est resserree : le marche a bouge vers l'exterieur." % an,
                    "Cote %s -> %s" % (frm(ao), frm(a)), {"a": 0.12, "value_a": 0.08}, conf=0.36, tags=["a"])
            elif mv >= 0.12:
                add(vecs, "Marche", "cotes", "La cote de %s s'est allongee : le marche s'eloigne de l'exterieur." % an,
                    "Cote %s -> %s" % (frm(ao), frm(a)), {"h": 0.10}, conf=0.32, tags=["h"])
        mt = market_total(odds)
        if mt:
            op, up = mt
            if op >= 0.56:
                add(vecs, "Marche", "cotes",
                    "Le marche price un match ouvert : probabilite implicite de plus de 2,5 buts a %d%%." % round(op * 100),
                    "Ligne %s · over %s / under %s" % (frm(odds.get("tot"), 1), frm(odds.get("tov")), frm(odds.get("tuv"))),
                    {"over": 0.22, "open": 0.16}, conf=0.44, tags=["over", "open"])
            elif op <= 0.44:
                add(vecs, "Marche", "cotes",
                    "Le marche price un match ferme : probabilite implicite de plus de 2,5 buts a %d%%." % round(op * 100),
                    "Ligne %s · over %s / under %s" % (frm(odds.get("tot"), 1), frm(odds.get("tov")), frm(odds.get("tuv"))),
                    {"under": 0.22, "closed": 0.16}, conf=0.44, tags=["under", "closed"])

    for side, t in (("h", H), ("a", A)):
        cups = sum(1 for r in rolls_of(t)[-3:] if r.get("cup"))
        if cups >= 1:
            add(vecs, "Contexte", "contexte",
                "%s a joue %d match de coupe sur ses 3 derniers : rotation ou fatigue possible." % (t.get("name"), cups),
                "Derniers matchs : " + ", ".join(str(r.get("d")) for r in rolls_of(t)[-3:]),
                {("fatigue_" + side): 0.14}, conf=0.3, tags=["fatigue_" + side])

    hrest, arest = c.get("hrest"), c.get("arest")
    if hrest is not None and arest is not None and abs(hrest - arest) >= 2:
        fresher = "h" if hrest > arest else "a"
        add(vecs, "Contexte", "contexte",
            "%s a %s jours de repos de plus que %s." % (hn if fresher == "h" else an, round(abs(hrest - arest)), an if fresher == "h" else hn),
            "Repos : %s j vs %s j" % (round(hrest), round(arest)),
            {fresher: 0.10, ("fatigue_" + ("a" if fresher == "h" else "h")): 0.16},
            conf=0.32, tags=["fatigue_" + ("a" if fresher == "h" else "h")])

    add(vecs, "Contexte", "contexte",
        "Le match se joue a domicile pour %s : avantage de terrain classique." % hn,
        "Lieu : %s" % (c.get("info") or {}).get("venue", "non communique"),
        {"h": 0.08}, conf=0.22, tags=["h"])

    return vecs


def combine(c, vecs):
    proxy = bool(c.get("proxy"))
    p_model = score_probs(num(c.get("pred", {}).get("lh")) or (num(c["H"].get("xg5")) + num(c["A"].get("xga5"))) / 2.0,
                         num(c.get("pred", {}).get("la")) or (num(c["A"].get("xg5")) + num(c["H"].get("xga5"))) / 2.0)
    adj = (c.get("cal") or {}).get("adj") or {}
    if adj:
        p_model = score_probs(num(p_model["lh"]) + num(adj.get("h")), num(p_model["la"]) + num(adj.get("a")))
    temp = num((c.get("cal") or {}).get("prob", {}).get("temp"), 1.0) or 1.0
    if abs(temp - 1.0) > 0.01:
        h, d, a = norm3(p_model["h"] ** (1.0 / temp), p_model["d"] ** (1.0 / temp), p_model["a"] ** (1.0 / temp))
        p_model = dict(p_model, h=h, d=d, a=a)
    p_market = market_probs(c.get("odds")) or p_model
    base = {
        "h": 0.7 * p_model["h"] + 0.3 * p_market["h"],
        "d": 0.7 * p_model["d"] + 0.3 * p_market["d"],
        "a": 0.7 * p_model["a"] + 0.3 * p_market["a"],
    }
    base["h"], base["d"], base["a"] = norm3(base["h"], base["d"], base["a"])

    for side, name in (("h", c["hname"]), ("a", c["aname"])):
        gap = p_model[side] - p_market[side]
        if abs(gap) >= 0.07:
            add(vecs, "Modele buts" if proxy else "Modele xG", "modele",
                ("Le modele buts place %s a %d%%, soit %s points de plus que le marche." if proxy else "Le modele xG place %s a %d%%, soit %s points de plus que le marche.") % (name, round(p_model[side] * 100), ("+" if gap > 0 else "") + str(round(gap * 100))),
                "Modele %d%% vs marche %d%%" % (round(p_model[side] * 100), round(p_market[side] * 100)),
                {("value_" + side): abs(gap) * 1.2, side: gap * 0.8}, conf=0.4,
                tags=["value_" + side])
    gapd = p_model["d"] - p_market["d"]
    if abs(gapd) >= 0.06:
        add(vecs, "Modele buts" if proxy else "Modele xG", "modele",
            ("Le modele buts donne au nul %d%%, soit %s points d'ecart avec le marche." if proxy else "Le modele xG donne au nul %d%%, soit %s points d'ecart avec le marche.") % (round(p_model["d"] * 100), ("+" if gapd > 0 else "") + str(round(gapd * 100))),
            "Modele %d%% vs marche %d%%" % (round(p_model["d"] * 100), round(p_market["d"] * 100)),
            {"d": gapd * 0.9}, conf=0.38, tags=["d"])

    scores = {k: 0.0 for k in SCENARIOS}
    for v in vecs:
        for k, w in v["deltas"].items():
            scores[k] += num(w) * num(v["confidence"])

    tilt = {k: scores[k] for k in OUTCOME}
    m = max(abs(v) for v in tilt.values()) or 1.0
    tilt = {k: v / m for k, v in tilt.items()}
    logits = [math.log(max(base[k], 1e-6)) + 0.32 * tilt[k] for k in OUTCOME]
    ph, pd, pa = softmax(logits)
    final = {"h": ph, "d": pd, "a": pa}

    shapes = {}
    for k in SHAPE_KEYS:
        shapes[k] = round(100 * (1 + math.tanh(0.55 * scores[k])) / 2)
    shapes["volatile"] = round(clamp(shapes["volatile"] + 100 * (1 - max(final.values())) * 0.5, 0, 100))
    volatility = round(clamp(100 * (1 - max(final.values())) * 0.6 + shapes["volatile"] * 0.4, 0, 100))

    families = {v["family"] for v in vecs}
    coverage = len(families) / 12.0
    avg_conf = mean([v["confidence"] for v in vecs], 0.4)
    confidence = round(clamp(0.35 + 0.5 * coverage + 0.15 * avg_conf, 0, 1), 2)

    drivers = []
    for v in sorted(vecs, key=lambda x: -x["strength"]):
        if v["strength"] <= 0:
            continue
        drivers.append(v)
    tensions = []
    for a, b, label in (
        ("h", "a", "issue du match"), ("over", "under", "rythme"),
        ("open", "closed", "ouverture"), ("ctrl_h", "ctrl_a", "controle"),
        ("press_h", "press_a", "pressing"), ("momentum_h", "momentum_a", "dynamique"),
        ("finish_h", "finish_a", "finition"),
    ):
        if scores[a] >= 0.35 and scores[b] >= 0.35:
            tensions.append("%s : %s contre %s" % (label, TAGS.get(a, a), TAGS.get(b, b)))
    seen_tensions = set(tensions)
    for fam in families:
        fs = [v for v in vecs if v["family"] == fam and v["strength"] >= 0.08]
        h_side = any(v["deltas"].get("h", 0) > 0.1 or v["deltas"].get("ctrl_h", 0) > 0.1 or v["deltas"].get("pressure_h", 0) > 0.1 for v in fs)
        a_side = any(v["deltas"].get("a", 0) > 0.1 or v["deltas"].get("ctrl_a", 0) > 0.1 or v["deltas"].get("pressure_a", 0) > 0.1 for v in fs)
        open_side = any(v["deltas"].get("over", 0) > 0.1 or v["deltas"].get("open", 0) > 0.1 for v in fs)
        shut_side = any(v["deltas"].get("under", 0) > 0.1 or v["deltas"].get("closed", 0) > 0.1 for v in fs)
        if h_side and a_side:
            t = "%s : signaux contradictoires entre les deux camps" % fam
            if t not in seen_tensions:
                tensions.append(t)
                seen_tensions.add(t)
        if open_side and shut_side:
            t = "%s : le rythme du match est conteste (ouverture contre fermeture)" % fam
            if t not in seen_tensions:
                tensions.append(t)
                seen_tensions.add(t)
    tags = {}
    for v in vecs:
        for t in v.get("tags", []):
            tags[t] = tags.get(t, 0) + 1
    storylines = [TAGS[t] for t, _ in sorted(tags.items(), key=lambda kv: -kv[1])[:4] if t in TAGS]
    return {
        "model": p_model, "market": p_market, "base": base, "final": final,
        "scores": scores, "shapes": shapes, "volatility": volatility,
        "confidence": confidence, "drivers": drivers, "tensions": tensions,
        "storylines": storylines, "coverage": round(coverage, 2),
    }


def driver_scenario(v):
    d = v.get("deltas") or {}
    items = sorted(d.items(), key=lambda kv: -abs(kv[1]))
    if not items:
        return ""
    k, w = items[0]
    return TAGS.get(k, k) + (" +" if w > 0 else " -")


def team_lines(c, side, t):
    name = t.get("name") or (c["hname"] if side == "h" else c["aname"])
    d = t.get("deserved") or {}
    axes = t.get("axes") or {}
    st = c["hstand"] if side == "h" else c["astand"]
    proxy = bool(t.get("proxy"))
    if proxy:
        line = [
            "%s : %s · forme %s (%d pts sur 5)" % (name, t.get("form"), ("%dV-%dN-%dD" % form_count(t.get("form"))), form_points(t.get("form"))),
            "Buts marques / encaisses 5 : %s / %s · differentiel %s · buts %s" % (frm(t.get("xg5")), frm(t.get("xga5")), sg(t.get("xgd5")), frm(t.get("goals5"))),
        ]
        if num(t.get("shots")) > 0:
            line.append("Tirs/match : %s (saison) et %s (5 derniers) · cadrage %s%% · xG indisponible, lecture sur les buts et les tirs." % (
                frm(t.get("shots"), 1), frm(t.get("shots5"), 1), frm(t.get("sotPct"), 0)))
        else:
            line.append("xG et tirs indisponibles pour cette selection : lecture sur les buts et les resultats.")
    else:
        line = [
            "%s : %s · forme %s (%d pts sur 5)" % (name, t.get("form"), ("%dV-%dN-%dD" % form_count(t.get("form"))), form_points(t.get("form"))),
            "xG/xGA 5 : %s / %s · xGD %s · buts %s" % (frm(t.get("xg5")), frm(t.get("xga5")), sg(t.get("xgd5")), frm(t.get("goals5"))),
            "Tirs/match : %s (saison) et %s (5 derniers) · xG/tir : %s et %s" % (frm(t.get("shots"), 1), frm(t.get("shots5"), 1), frm(t.get("xps"), 3), frm(t.get("xps5"), 3)),
            "Finition : %s (saison) et %s (5 derniers) · precision %s%%" % (sg(t.get("fin")), sg(t.get("fin5")), frm(t.get("sotPct"), 1)),
            "Points merites : %s vs %s (saison) · %s vs %s (5 derniers)" % (sg(d.get("ppm")), sg(d.get("xppm")), sg(d.get("ppm5")), sg(d.get("xppm5"))),
            "Radar : Att %s · Def %s · Vol %s · Acc %s · Fin %s · xPts %s" % (axes.get("att"), axes.get("def"), axes.get("vol"), axes.get("acc"), axes.get("fin"), axes.get("xpts")),
        ]
    if st:
        line.append("Classement : %se · %s pts · %s buts · zone %s" % (st.get("rank"), st.get("pts"), sg(st.get("gd")), st.get("zone") or "aucune"))
    if t.get("style"):
        line.append("Style : PPDA %s · territoire %s%%" % (frm(t.get("style", {}).get("ppda5"), 1), frm(t.get("style", {}).get("share5"), 0)))
    else:
        line.append("Style : donnees Understat indisponibles")
    if side == "h":
        sp = c["hhome"]
        line.append("Domicile : %s pt/match · %s xG / %s xGA" % (frm(sp.get("ppg")), frm(sp.get("xg")), frm(sp.get("xga"))))
    else:
        sp = c["aaway"]
        line.append("Exterieur : %s pt/match · %s xG / %s xGA" % (frm(sp.get("ppg")), frm(sp.get("xg")), frm(sp.get("xga"))))
    return line


def team_compact(c, side, t):
    name = t.get("name") or (c["hname"] if side == "h" else c["aname"])
    d = t.get("deserved") or {}
    axes = t.get("axes") or {}
    st = c["hstand"] if side == "h" else c["astand"]
    if t.get("proxy"):
        bits = [
            "%s : forme %s (%d pts sur 5)" % (name, t.get("form"), form_points(t.get("form"))),
            "buts 5 : %s / %s" % (frm(t.get("xg5")), frm(t.get("xga5"))),
        ]
        if num(t.get("shots")) > 0:
            bits.append("tirs %s / %s · cadrage %s%% · xG indisponible" % (frm(t.get("shots"), 1), frm(t.get("shots5"), 1), frm(t.get("sotPct"), 0)))
        else:
            bits.append("xG et tirs indisponibles")
    else:
        bits = [
            "%s : forme %s (%d pts sur 5)" % (name, t.get("form"), form_points(t.get("form"))),
            "xG/xGA 5 : %s / %s" % (frm(t.get("xg5")), frm(t.get("xga5"))),
            "tirs %s / %s · xG/tir %s / %s" % (frm(t.get("shots"), 1), frm(t.get("shots5"), 1), frm(t.get("xps"), 3), frm(t.get("xps5"), 3)),
            "finition %s / %s" % (sg(t.get("fin")), sg(t.get("fin5"))),
            "merite %s/%s et %s/%s" % (sg(d.get("ppm")), sg(d.get("xppm")), sg(d.get("ppm5")), sg(d.get("xppm5"))),
            "radar Att %s Def %s Fin %s xPts %s" % (axes.get("att"), axes.get("def"), axes.get("fin"), axes.get("xpts")),
        ]
    if st:
        bits.append("classement %se (%s pts)" % (st.get("rank"), st.get("pts")))
    return " · ".join(bits)


def build_draft(c, vecs, comb):
    H, A = c["H"], c["A"]
    hn, an = c["hname"], c["aname"]
    drivers = comb["drivers"]
    families = lambda fs: [v for v in drivers if v["family"] in fs][:3]
    dyn = families(("forme", "trajectoire"))
    duel = families(("attaque", "chances", "radar", "style", "createurs"))
    risks = [v for v in drivers if any(k.startswith("fragile") for k in v["deltas"])][:3]
    lead = "Le dossier penche pour %s" % (hn if comb["final"]["h"] >= comb["final"]["a"] else an)
    outcome = max(comb["final"], key=comb["final"].get)
    parts = []
    lead_name = hn if comb["final"]["h"] >= comb["final"]["a"] else an
    trail_name = an if comb["final"]["h"] >= comb["final"]["a"] else hn
    lead_p = max(round(comb["final"]["h"] * 100), round(comb["final"]["a"] * 100))
    trail_p = min(round(comb["final"]["h"] * 100), round(comb["final"]["a"] * 100))
    parts.append("Le rideau se leve sur %s - %s. Pas une simple affiche : un film a deux visages, avec un favori qui n'a pas encore gagne la salle. Le dossier penche pour %s (%d%%), devant %s (%d%%), avec %d%% de nul. Le scenario le plus probable ? %s. Mais un film ne se resume jamais a sa derniere image." % (
        hn, an, lead_name, lead_p, trail_name, trail_p, round(comb["final"]["d"] * 100), comb["model"].get("best")))
    def act(ordinal, name, t):
        if t.get("proxy"):
            base = "%s : %s. %s points sur cinq matchs (%s). xG indisponible pour cette selection : on lit les buts. %s marque %s et encaisse %s par match sur la periode, pour un differentiel de %s." % (
                ordinal, name, form_points(t.get("form")), t.get("form"), name,
                frm(t.get("xg5")), frm(t.get("xga5")), sg(t.get("xgd5")))
            if num(t.get("shots")) > 0:
                base += " Elle tire %s fois par match sur la saison et %s sur les cinq derniers, avec %s%% de cadrage." % (
                    frm(t.get("shots"), 1), frm(t.get("shots5"), 1), frm(t.get("sotPct"), 0))
            return base
        return "%s : %s. %s points sur cinq matchs, une forme qui parle (%s). Sur le plan du jeu, %s cree %s xG et concede %s. Le volume est de %s tirs par match sur la saison, %s sur les cinq derniers. La qualite suit : %s puis %s xG par tir. La finition, elle, raconte une autre histoire : %s buts vs xG sur la saison, %s sur les cinq derniers." % (
            ordinal, name, form_points(t.get("form")), t.get("form"), name, frm(t.get("xg5")), frm(t.get("xga5")),
            frm(t.get("shots"), 1), frm(t.get("shots5"), 1), frm(t.get("xps"), 3), frm(t.get("xps5"), 3),
            sg(t.get("fin")), sg(t.get("fin5")))
    parts.append(act("Premier acte", hn, H))
    parts.append(act("Deuxieme acte", an, A))
    # Tactique / plan de jeu
    hstyle, astyle = H.get("style"), A.get("style")
    def style_txt(t):
        st = t or {}
        if not st:
            return None
        pp, sh = num(st.get("ppda5")), num(st.get("share5"))
        p = "presse haut" if pp <= 12 else "défend bas" if pp >= 17 else "presse à mi-hauteur"
        ter = "garde le territoire" if sh >= 55 else "subit le territoire" if sh <= 45 else "équilibre le territoire"
        return "%s (PPDA %s, territoire %s %%)" % (p, frm(pp, 1), frm(sh, 0))
    hs, as_ = style_txt(hstyle), style_txt(astyle)
    if hs or as_:
        parts.append("Le plan de jeu compte autant que la forme : %s %s ; %s %s. Les shapes dessinent %d/100 d'ouverture, %d/100 de fermeture, %d/100 de transitions et %d/100 de coups de pied arrêtés." % (
            hn, hs or "devra imposer son bloc", an, as_ or "devra imposer son bloc",
            comb["shapes"]["open"], comb["shapes"]["closed"], comb["shapes"]["transition"], comb["shapes"]["setpiece"]))
    if dyn or duel:
        parts.append("Les trajectoires se croisent. " + " ".join(v["statement"] for v in dyn[:2]) + " " + " ".join(v["statement"] for v in duel[:2]))
    if risks:
        parts.append("Les failles du scenario : " + " ".join(v["statement"] for v in risks[:2]) + (" " + " ".join(comb["tensions"][:2]) + "." if comb["tensions"] else ""))
    ctx_bits = []
    if c.get("hstand") and c.get("astand"):
        ctx_bits.append("%s est %se avec %s points, %s est %se avec %s points" % (
            hn, c["hstand"].get("rank"), c["hstand"].get("pts"), an, c["astand"].get("rank"), c["astand"].get("pts")))
    if c.get("hrest") is not None and c.get("arest") is not None:
        ctx_bits.append("le repos donne %s jours a %s et %s jours a %s" % (round(c["hrest"]), hn, round(c["arest"]), an))
    if c.get("h2h"):
        ctx_bits.append("les confrontations directes ont donne %d victoires a %s, %d nuls et %d victoires a %s" % (c["h2h"]["hw"], hn, c["h2h"]["d"], c["h2h"]["aw"], an))
    haxes, aaxes = H.get("axes") or {}, A.get("axes") or {}
    if ctx_bits or (haxes and aaxes):
        decoration = (" Le decor : " + "; ".join(ctx_bits) + ".") if ctx_bits else ""
        if haxes and aaxes:
            decoration += " Les radars dessinent deux profils : %s affiche %s en attaque et %s en defense, %s %s et %s." % (
                hn, haxes.get("att"), haxes.get("def"), an, aaxes.get("att"), aaxes.get("def"))
        parts.append(decoration.strip())
    m = comb.get("market") or {}
    mv = [num(m.get(k)) for k in ("h", "d", "a")]
    if any(v > 0 for v in mv):
        mh, md, ma = [round(v * 100) for v in mv]
        oh, od, oa = [round(num(comb["model"].get(k)) * 100) for k in ("h", "d", "a")]
        diffs = {"h": oh - mh, "d": od - md, "a": oa - ma}
        side = max(diffs, key=lambda k: abs(diffs[k]))
        side_txt = {"h": hn, "d": "le nul", "a": an}[side]
        if abs(diffs[side]) < 3:
            parts.append("Le marché et le modèle convergent : le marché voit %s %d%%, le nul %d%%, %s %d%% ; le modèle voit %s %d%%, le nul %d%%, %s %d%%. Ce sont des probabilités, pas des certitudes." % (
                hn, mh, md, an, ma, hn, oh, od, an, oa))
        else:
            parts.append("Le marché et le modèle ne disent pas la même chose : le marché voit %s %d%%, le nul %d%%, %s %d%% ; le modèle voit %s %d%%, le nul %d%%, %s %d%%. L'écart de %d points sur %s est le point de tension. Ce sont des probabilités, pas des certitudes." % (
                hn, mh, md, an, ma, hn, oh, od, an, oa, abs(diffs[side]), side_txt))
    parts.append("Le modèle assume ses limites : confiance %d%%, couverture %d%%, volatilité %d/100. Une volatilité haute signifie que le premier but peut changer le récit ; une couverture basse invite à lire les probabilités comme des fourchettes." % (
        round(comb["confidence"] * 100), round(comb["coverage"] * 100), comb["volatility"]))
    keys = []
    if comb["shapes"]["open"] >= 55:
        keys.append("le match a une pente offensive (%d/100)" % comb["shapes"]["open"])
    if comb["shapes"]["closed"] >= 55:
        keys.append("le bloc peut se refermer (%d/100 de fermeture)" % comb["shapes"]["closed"])
    if comb["shapes"]["ctrl_h"] >= 55:
        keys.append("%s peut confisquer le controle (%d/100)" % (hn, comb["shapes"]["ctrl_h"]))
    if comb["shapes"]["ctrl_a"] >= 55:
        keys.append("%s peut confisquer le controle (%d/100)" % (an, comb["shapes"]["ctrl_a"]))
    if comb["shapes"]["finish_h"] >= 55:
        keys.append("la finition de %s peut faire la difference (%d/100)" % (hn, comb["shapes"]["finish_h"]))
    if comb["shapes"]["finish_a"] >= 55:
        keys.append("la finition de %s peut faire la difference (%d/100)" % (an, comb["shapes"]["finish_a"]))
    if keys:
        parts.append("Les cles a surveiller : " + ", ".join(keys[:4]) + ".")
    parts.append("Et si le scenario basculait ? Si %s convertit ses occasions recentes, la salle peut exploser. Si %s impose son jeu, le film change de camp. La volatilite de %d/100 dit assez : rien n'est plie." % (
        hn, an, comb["volatility"]))
    parts.append("Le film a plusieurs fins possibles. Si %s impose son rythme, %s devra courir apres le ballon et le scenario peut basculer. Si %s trouve la faille en premier, la salle change de camp. Le premier but ne decide pas tout, mais il change la lumiere." % (
        hn, an, an))
    parts.append("Le dossier final penche pour %s a %d%%, avec une volatilite de %d/100. Le scenario le plus probable reste %s, mais le premier but peut changer le genre du match. Qui tiendra le premier role quand le rideau se levera ?" % (
        hn if outcome == "h" else an if outcome == "a" else "un nul", round(max(comb["final"].values()) * 100), comb["volatility"], comb["model"].get("best")))
    return polish_text("\n\n".join(parts))


def build_prompt(c, vecs, comb):
    H, A = c["H"], c["A"]
    hn, an = c["hname"], c["aname"]
    L = []
    L.append("MATCH : %s - %s" % (hn, an))
    when = dt.datetime.fromtimestamp(num(c["at"]), dt.timezone.utc).strftime("%d/%m/%Y %H:%M UTC") if c["at"] else "date inconnue"
    venue = (c.get("info") or {}).get("venue")
    L.append("Competition : %s · %s%s" % (c["league"], when, (" · stade : " + venue) if venue else ""))
    L.append("")
    L.append("SYNTHESE VECTORIELLE DEJA CALCULEE (ne recalcule rien, reprends ces conclusions) :")
    L.append("- Probabilites finales : %s %d%% · nul %d%% · %s %d%%" % (hn, round(comb["final"]["h"] * 100), round(comb["final"]["d"] * 100), an, round(comb["final"]["a"] * 100)))
    L.append("- Base marche : %s %d%% · nul %d%% · %s %d%%" % (hn, round(comb["market"]["h"] * 100), round(comb["market"]["d"] * 100), an, round(comb["market"]["a"] * 100)))
    L.append("- Modele %s : %s %d%% · nul %d%% · %s %d%% · score le plus probable %s" % ("buts" if c.get("proxy") else "xG", hn, round(comb["model"]["h"] * 100), round(comb["model"]["d"] * 100), an, round(comb["model"]["a"] * 100), comb["model"].get("best")))
    L.append("- Confiance de la matrice : %d%% · couverture des familles : %d%% · volatilite : %d/100" % (round(comb["confidence"] * 100), round(comb["coverage"] * 100), comb["volatility"]))
    L.append("- Scenarios : ouverture %d/100 · fermeture %d/100 · controle %s %d/100 · controle %s %d/100 · transitions %d/100 · coups de pied arretes %d/100 · dynamique %s %d/100 · dynamique %s %d/100 · finition %s %d/100 · finition %s %d/100" % (
        comb["shapes"]["open"], comb["shapes"]["closed"],
        hn, comb["shapes"]["ctrl_h"], an, comb["shapes"]["ctrl_a"],
        comb["shapes"]["transition"], comb["shapes"]["setpiece"],
        hn, comb["shapes"]["momentum_h"], an, comb["shapes"]["momentum_a"],
        hn, comb["shapes"]["finish_h"], an, comb["shapes"]["finish_a"]))
    L.append("")
    L.append("VECTEURS DOMINANTS (conclusions deja pretes, avec leur preuve) :")
    for v in comb["drivers"][:8]:
        L.append("- [%s] %s Preuve : %s → %s" % (v["source"], v["statement"], v["evidence"], driver_scenario(v)))
    if comb["tensions"]:
        L.append("")
        L.append("TENSIONS A RACONTER :")
        for t in comb["tensions"][:5]:
            L.append("- " + t)
    L.append("")
    L.append("DONNEES PAR EQUIPE :")
    L.append("- " + team_compact(c, "h", H))
    L.append("- " + team_compact(c, "a", A))
    L.append("")
    L.append("CONTEXTE :")
    if c.get("h2h"):
        hh = c["h2h"]
        L.append("- Confrontations : %d matchs · %d victoires %s · %d nuls · %d victoires %s · %s buts/match" % (hh["n"], hh["hw"], hn, hh["d"], hh["aw"], an, frm(hh["avg"])))
    else:
        L.append("- Confrontations : donnees indisponibles")
    L.append("- Repos : %s j pour %s · %s j pour %s" % (round(c["hrest"]) if c["hrest"] is not None else "?", hn, round(c["arest"]) if c["arest"] is not None else "?", an))
    if c.get("injuries"):
        L.append("- Blessures/suspensions : " + json.dumps(c["injuries"], ensure_ascii=False)[:500])
    if c.get("lineups"):
        L.append("- Compositions publiees : oui")
    if c.get("news"):
        heads = []
        for n in (c["news"] or [])[:4]:
            if isinstance(n, dict):
                heads.append(str(n.get("h") or n.get("title") or "")[:120])
        if heads:
            L.append("- Actus : " + " · ".join(heads))
    L.append("- Style de jeu : %s" % ("disponible" if H.get("style") and A.get("style") else "indisponible (Understat)"))
    L.append("- Createurs : %s" % ("disponibles" if (c.get("fa", {}).get("players") or {}) else "indisponibles (Understat)"))
    L.append("")
    L.append("BROUILLON FACTUEL A REECRIRE (garde tous les faits, change seulement le style) :")
    L.append(build_draft(c, vecs, comb))
    L.append("")
    L.append("CONSIGNE DE REECRITURE :")
    L.append("Reecris ce brouillon en 500 mots (480 a 520), en 6 ou 7 paragraphes, sans titres et sans listes.")
    L.append("Style : voix-off de bande-annonce de film sportif. Phrases courtes, rythme, images fortes, suspense, souffle epique, un peu de cinema noir. On doit avoir envie de regarder le match comme on a envie de voir un grand film.")
    L.append("Fidelite absolue : garde les chiffres, les tendances et les nuances du brouillon. Ne rajoute aucun fait, aucun score, aucune date, aucun lieu, aucun joueur. Ne transforme pas une probabilite en certitude. Ne raconte pas les matchs passes.")
    L.append("Interdits : aucun conseil de pari, aucune mise, aucune cote presentee comme un conseil. Ne parle pas de 'prompt', de 'modele' ou de 'matrice' dans le texte final. Ne cite pas de donnee absente du dossier. Ne dis pas 'derby' si le dossier ne le dit pas.")
    L.append("Respecte les dix axes experts : tactique, %s, contexte, marché, modèle, fan, narration, français, clarté, faits." % ("buts" if c.get("proxy") else "xG"))
    if c.get("proxy"):
        L.append("Pour cette sélection, xG et xGA sont indisponibles : ne les invente pas. Appuie-toi sur les buts, les tirs quand ils sont fournis, la forme, les résultats et le classement.")
    L.append("Distingue toujours le marché et le modèle, la confiance et la volatilité. Explique le jargon une fois. Fais des phrases courtes.")
    L.append("Commence directement par le texte final, sans introduction ni commentaire.")
    return "\n".join(L)


def fallback_text(c, vecs, comb):
    H, A = c["H"], c["A"]
    hn, an = c["hname"], c["aname"]
    drivers = [v for v in comb["drivers"][:6]]
    parts = []
    parts.append("Il y a des matchs qui se racontent avant meme le coup d'envoi. %s - %s n'est pas seulement une affiche : c'est un choc de trajectoires, un de ces moments ou le jeu, la forme et la finition se disputent le recit." % (hn, an))
    parts.append("%s arrive avec %s points sur ses 5 derniers matchs. %s en compte %s. La dynamique ne fait pas tout, mais elle pose le decor : %s." % (
        hn, form_points(H.get("form")), an, form_points(A.get("form")),
        comb["storylines"][0] if comb["storylines"] else "un match a lire sur la duree"))
    parts.append("Sur le plan du jeu, %s cree %s xG et concede %s. %s cree %s et concede %s. La carte des attaques dessine un rapport de force : %s." % (
        hn, frm(H.get("xg5")), frm(H.get("xga5")), an, frm(A.get("xg5")), frm(A.get("xga5")),
        "le cote qui trouve le premier espace peut imposer son tempo" if abs(num(H.get("xg5")) - num(A.get("xg5"))) < 0.3 else "un cote semble pouvoir prendre l'ascendant"))
    for v in drivers[:3]:
        parts.append("%s. %s" % (v["statement"], v["evidence"]))
    if comb["tensions"]:
        parts.append("Mais le recit n'est pas lineaire : %s. C'est la que le match devient un film." % "; ".join(comb["tensions"][:2]))
    parts.append("La matrice penche pour %s a %d%%, le nul a %d%%, %s a %d%%. Le scenario le plus probable est %s, mais la marge est assez fine pour que le premier but change le genre du match." % (
        hn, round(comb["final"]["h"] * 100), round(comb["final"]["d"] * 100), an, round(comb["final"]["a"] * 100), comb["model"].get("best")))
    parts.append("Reste une question : qui tiendra le premier role quand le rideau se levera ?")
    text = " ".join(parts)
    while word_count(text) < MIN_WORDS:
        text += " " + "Le detail qui fait la difference n'est pas encore ecrit, et c'est tout l'interet de la chose."
    return text


def looks_french(text):
    toks = re.findall(r"[a-zà-ÿ']+", (text or "").lower())
    if not toks:
        return False
    fr = {"le", "la", "les", "des", "du", "de", "un", "une", "et", "en", "dans", "pour", "sur", "avec", "par", "au", "aux", "est", "sont", "plus", "moins", "que", "qui", "son", "sa", "ses", "ce", "cette", "ces", "il", "elle", "on", "ne", "pas", "se", "ou", "comme", "mais"}
    return sum(1 for w in toks if w in fr) >= max(2, len(toks) // 12)


def proxy_text_fix(text):
    """Quand le xG n'existe pas, remplace les mentions xG par les buts."""
    t = text or ""
    t = re.sub(r"xG\s*/\s*tir", "ratio buts/tir", t, flags=re.I)
    t = re.sub(r"xG\s+par\s+tir", "ratio buts/tir", t, flags=re.I)
    t = re.sub(r"\bbuts par tir\b", "ratio buts/tir", t, flags=re.I)
    t = re.sub(r"\bxGOT\b", "buts", t, flags=re.I)
    t = re.sub(r"\bxGD\b", "différentiel de buts", t, flags=re.I)
    t = re.sub(r"\bxGA\b", "buts encaissés", t, flags=re.I)
    t = re.sub(r"\bxPts\b", "points attendus", t, flags=re.I)
    t = re.sub(r"\bxG\b(?!\s+indisponible)", "buts", t, flags=re.I)
    return t


def clean_text(text):
    text = (text or "").strip()
    text = re.sub(r"^```(?:[a-z]+)?\s*", "", text, flags=re.I)
    text = re.sub(r"\s*```$", "", text)
    text = re.sub(r"^\s*(?:voici|texte final|synthese|synthèse)\s*[:\-]\s*", "", text, flags=re.I)
    text = re.sub(r"^(?:MATCH|BROUILLON FACTUEL|BROUILLON|CONSIGNE|REECRIS|RÉÉCRIS)\b[^\n]*\n+", "", text, flags=re.I)
    text = text.replace("\u00a0", " ")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


FRENCH_FIXES = [
    ("se leve", "se lève"), ("se levera", "se lèvera"), ("Deuxieme", "Deuxième"),
    ("deuxieme", "deuxième"), ("derniere", "dernière"), ("dernier", "dernier"),
    ("gagne la salle", "gagné la salle"), ("encore gagne", "encore gagné"),
    ("cree", "crée"), ("concede", "concède"), ("qualite", "qualité"),
    ("scenario", "scénario"), ("resume", "résume"), ("volatilite", "volatilité"),
    ("controle", "contrôle"), ("difference", "différence"), ("decor", "décor"),
    ("defense", "défense"), ("periode", "période"), ("cumule", "cumulé"),
    ("eleve", "élevé"), ("recentes", "récentes"), ("recente", "récente"),
    ("recents", "récents"), ("recent", "récent"), ("plie", "plié"),
    ("premier role", "premier rôle"), ("meme", "même"), ("tres", "très"), ("decide", "décide"), ("lumiere", "lumière"),
    ("deja", "déjà"), ("apres", "après"), ("a deux visages", "à deux visages"),
    ("a sa derniere image", "à sa dernière image"), ("cles a surveiller", "clés à surveiller"),
    ("Les cles", "Les clés"), ("les cles", "les clés"), ("a surveiller", "à surveiller"),
    ("Competition", "Compétition"), ("Probabilites", "Probabilités"),
    ("Modele", "Modèle"), ("Synthese", "Synthèse"), ("Donnees", "Données"),
    ("Reecris", "Réécris"), ("Reecrire", "Réécrire"), ("Fidelite", "Fidélité"),
    ("Consigne", "Consigne"), ("francais", "français"),
    ("decroche", "décroche"), ("le marche", "le marché"), ("du marche", "du marché"),
    ("marche et", "marché et"), ("defaites", "défaites"), ("defensive", "défensive"),
    ("offensives", "offensives"), ("occasion", "occasion"),
]


def polish_text(text):
    out = text or ""
    for a, b in FRENCH_FIXES:
        out = out.replace(a, b)
    out = out.replace("a sa dernière image", "à sa dernière image")
    out = out.replace("jours a Brest", "jours à Brest")
    out = out.replace("jours a Olympique", "jours à Olympique")
    out = re.sub(r"\ba (\d+%)", r"à \1", out)
    out = re.sub(r"\ba (\d+) (points|jours|buts)", r"à \1 \2", out)
    # Clarté : coupe les phrases trop longues, sans toucher aux paragraphes.
    paras = [p.strip() for p in re.split(r"\n\s*\n", out) if p.strip()]
    fixed = []
    for p in paras:
        sents = [x.strip() for x in re.split(r"(?<=[.!?])\s+", p) if x.strip()]
        row = []
        for sent in sents:
            n = len(sent.split())
            if n > 34 and "; " in sent:
                bits = [x.strip() for x in sent.split("; ") if x.strip()]
                row.extend([x if x.endswith((".", "!", "?")) else x + "." for x in bits])
            elif n > 32 and ", " in sent:
                cut = sent.find(", ")
                a = sent[:cut].strip()
                b = sent[cut + 2:].strip()
                row.append(a + ".")
                if b:
                    row.append(b[0].upper() + b[1:])
            else:
                row.append(sent)
        fixed.append(" ".join(row))
    return "\n\n".join(fixed)


def bad_meta(text):
    low = (text or "").lower()
    markers = ["en tant que", "je ne peux", "voici le texte", "donnees fournies", "données fournies",
               "prompt", "modele de langage", "modèle de langage", "analyse vectorielle",
               "matrice vectorielle", "je vais ecrire", "je vais écrire", "brouillon",
               "reecris", "consigne", "fidelite absolue", "###", "####"]
    return any(m in low for m in markers)


def too_repetitive(text):
    sents = [s.strip() for s in re.split(r"(?<=[.!?])\s+", text or "") if word_count(s) >= 6]
    if len(sents) < 4:
        return False
    uniq = {re.sub(r"\W+", " ", s.lower()).strip() for s in sents}
    return len(uniq) / len(sents) < 0.72


def echoes_source(text, source):
    def bag(s):
        return {w.lower() for w in re.findall(r"[\wÀ-ÿ'’-]+", s or "", re.UNICODE) if len(w) > 3}
    a, b = bag(text), bag(source)
    if not a or not b:
        return False
    return len(a & b) / len(a) > 0.82


def ngrams(text, n=8):
    toks = [w.lower() for w in re.findall(r"[\wÀ-ÿ'’-]+", text or "", re.UNICODE)]
    return [tuple(toks[i:i + n]) for i in range(max(0, len(toks) - n + 1))]


def repeated_ngram(text, n=8):
    seen = set()
    for g in ngrams(text, n):
        if g in seen:
            return True
        seen.add(g)
    return False


def ngram_overlap(text, source, n=8):
    a = ngrams(text, n)
    if not a:
        return 0.0
    b = set(ngrams(source, n))
    return sum(1 for g in a if g in b) / len(a)


PROPER_STARTS = {"le", "la", "les", "un", "une", "des", "du", "ce", "cette", "ces",
                 "il", "elle", "on", "mais", "si", "et", "puis", "quand", "comme",
                 "pour", "dans", "sur", "avec", "sans", "au", "aux", "en", "par",
                 "premier", "deuxieme", "deuxième", "troisieme", "troisième",
                 "le", "la", "les", "l"}


def unknown_name(text, source):
    src = (source or "").lower()
    for m in re.finditer(r"\b[A-ZÀ-Ý][a-zà-ÿ'’-]+(?:\s+[A-ZÀ-Ý][a-zà-ÿ'’-]+)+\b", text or ""):
        phrase = m.group(0)
        first = phrase.split()[0].lower()
        if first in PROPER_STARTS:
            continue
        if phrase.lower() not in src:
            return phrase
    return None


def mem_available_mb():
    try:
        with open("/proc/meminfo", encoding="utf-8") as f:
            for line in f:
                if line.startswith("MemAvailable:"):
                    return num(line.split()[1]) / 1024.0
    except Exception:
        pass
    return 0.0


def choose_model():
    avail = mem_available_mb()
    if os.path.exists(AI_MODEL_3B) and avail >= 2500:
        return AI_MODEL_3B, "qwen2.5-3b", 8402, 2048
    if os.path.exists(AI_MODEL_15B) and avail >= 450:
        return AI_MODEL_15B, "qwen2.5-1.5b", 8404, 2048
    if os.path.exists(AI_MODEL_05B) and avail >= 380:
        return AI_MODEL_05B, "qwen2.5-0.5b", 8403, 2048
    return None, "", 0, 0


def ai_ready():
    model, _, _, _ = choose_model()
    return bool(model)


def ai_start(model, port, context):
    if not model:
        return None
    try:
        urllib.request.urlopen("http://127.0.0.1:%d/health" % port, timeout=1)
        return "shared"
    except Exception:
        pass
    try:
        proc = subprocess.Popen(
            [AI_BIN, "-m", model, "-c", str(context), "--host", "127.0.0.1",
             "--port", str(port), "-t", "4", "--no-webui"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    except OSError:
        return None
    for _ in range(300):
        try:
            urllib.request.urlopen("http://127.0.0.1:%d/health" % port, timeout=1)
            return proc
        except Exception:
            if proc.poll() is not None:
                return None
            time.sleep(0.4)
    try:
        proc.terminate()
    except OSError:
        pass
    return None


def ai_stop(proc):
    if not proc or proc == "shared":
        return
    try:
        proc.terminate()
        proc.wait(timeout=5)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


def ai_chat(port, system, user, max_tokens=1000):
    data = json.dumps({
        "messages": [{"role": "system", "content": system},
                     {"role": "user", "content": user}],
        "max_tokens": max_tokens, "temperature": 0.72, "top_p": 0.88,
    }).encode()
    req = urllib.request.Request("http://127.0.0.1:%d/v1/chat/completions" % port,
                                 data=data, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=600) as r:
        out = json.load(r)
    return out["choices"][0]["message"]["content"].strip()


def ai_chat_stream(port, system, user, max_tokens, on_delta):
    data = json.dumps({
        "messages": [{"role": "system", "content": system},
                     {"role": "user", "content": user}],
        "max_tokens": max_tokens, "temperature": 0.72, "top_p": 0.88,
        "stream": True,
    }).encode()
    req = urllib.request.Request("http://127.0.0.1:%d/v1/chat/completions" % port,
                                 data=data, headers={"Content-Type": "application/json"})
    full = []
    last = 0.0
    with urllib.request.urlopen(req, timeout=600) as r:
        for raw in r:
            line = raw.decode("utf-8", "replace").strip()
            if not line.startswith("data:"):
                continue
            payload = line[5:].strip()
            if payload == "[DONE]":
                break
            try:
                obj = json.loads(payload)
            except Exception:
                continue
            choices = obj.get("choices") or []
            if not choices:
                continue
            delta = choices[0].get("delta") or {}
            piece = delta.get("content") or ""
            if not piece:
                continue
            full.append(piece)
            if on_delta:
                now = time.time()
                if now - last > 0.35:
                    on_delta("".join(full))
                    last = now
    text = "".join(full).strip()
    if on_delta and text:
        on_delta(text)
    return text


def stream_draft(text, on_delta):
    if not on_delta:
        return
    words = (text or "").split()
    for i in range(0, len(words), 4):
        on_delta(" ".join(words[:i + 4]))
        time.sleep(0.025)


def trim_text(text, max_words=MAX_WORDS):
    text = (text or "").strip()
    if word_count(text) <= max_words:
        return text
    out_paras, n = [], 0
    for p in re.split(r"\n\s*\n", text):
        p = p.strip()
        if not p:
            continue
        kept = []
        for s in re.split(r"(?<=[.!?])\s+", p):
            w = word_count(s)
            if (out_paras or kept) and n + w > max_words:
                break
            kept.append(s)
            n += w
        if kept:
            out_paras.append(" ".join(kept))
        if n >= max_words:
            break
    return "\n\n".join(out_paras).strip()

def hybrid_text(ai_text, draft):
    ai_text = clean_text(ai_text)
    if word_count(ai_text) >= MIN_WORDS:
        return trim_text(ai_text)
    if word_count(ai_text) < 180:
        return trim_text(draft)
    low = ai_text.lower()
    parts = [ai_text]
    n = word_count(ai_text)
    paras = [p.strip() for p in re.split(r"\n\s*\n", draft) if p.strip()]
    for p in reversed(paras):
        key = " ".join(p.lower().split()[:7])
        if key and key in low:
            continue
        if n >= MIN_WORDS:
            break
        parts.append(p)
        n += word_count(p)
        low += "\n" + p.lower()
    return trim_text("\n\n".join(parts))


def rewrite_prompt(c, draft):
    xg_rule = "" if c.get("proxy") else "Rappel : xG = occasions creees, xGA = occasions concedees, ne confonds pas les deux. "
    proxy_rule = "xG et xGA sont indisponibles pour cette selection : ne les invente pas. Tu peux parler des buts et des tirs. " if c.get("proxy") else ""
    return ("MATCH : %s - %s\n\nBROUILLON FACTUEL :\n%s\n\n"
            "CONSIGNE : reecris ce brouillon en 500 mots (480 a 520), en 6 ou 7 paragraphes, "
            "sans titres et sans listes. Style : voix-off de bande-annonce de film sportif. "
            "Phrases courtes, rythme, images fortes, suspense, souffle epique, un peu de cinema noir. "
            "On doit avoir envie de regarder le match comme on a envie de voir un grand film. "
            "Fidelite absolue : garde tous les chiffres, les tendances et les nuances du brouillon. "
            "%s%s"
            "N'ajoute aucun fait, aucun score, aucune date, aucun lieu, aucun joueur, aucun entraineur, "
            "aucun dirigeant, aucun stade. Ne nomme personne qui ne soit pas dans le brouillon. "
            "Ne recopie pas le brouillon mot pour mot. Ne parle pas de 'brouillon', de 'consigne', "
            "de 'prompt', de 'modele' ou de 'matrice'. Ne commence pas par 'MATCH'. "
            "Commence directement par le texte final.") % (c["hname"], c["aname"], draft, xg_rule, proxy_rule)


def validate_para(out, src):
    out = polish_text(clean_text(out))
    if not out or not looks_french(out) or bad_meta(out):
        return None
    if unknown_name(out, src) is not None:
        return None
    def nums(s):
        return {x.replace(",", ".") for x in re.findall(r"\d+(?:[.,]\d+)?", s or "")}
    if not nums(out) <= nums(src):
        return None
    n = word_count(out)
    if n < 10 or n > 160:
        return None
    return out


def generate_ai(c, vecs, comb, on_delta=None, draft_only=False):
    draft = build_draft(c, vecs, comb)
    if draft_only:
        stream_draft(draft, on_delta)
        return trim_text(draft), "draft", "draft-only"
    model_path, model_name, port, context = choose_model()
    if not model_path:
        stream_draft(draft, on_delta)
        return trim_text(draft), "draft", "ai-missing"
    prompt = rewrite_prompt(c, draft)
    proc = ai_start(model_path, port, context)
    if not proc and model_name != "qwen2.5-0.5b":
        model_path, model_name, port, context = AI_MODEL_05B, "qwen2.5-0.5b", 8403, 2048
        proc = ai_start(model_path, port, context)
    if not proc:
        stream_draft(draft, on_delta)
        return trim_text(draft), "draft", "ai-offline"
    system = "Tu es un ecrivain de bande-annonce. Tu reecris en francais, sans listes, sans titres, sans meta-discours. Tu gardes les faits du paragraphe. Tu n'inventes aucun nom, aucun chiffre."
    paras = [p.strip() for p in re.split(r"\n\s*\n", draft) if p.strip()]
    out_paras = []
    rewritten = 0
    try:
        for idx, p in enumerate(paras):
            if idx == 0 or idx == len(paras) - 1:
                out_paras.append(p)
                if on_delta:
                    on_delta(polish_text("\n\n".join(out_paras)))
                continue
            q = ("Reecris ce paragraphe en 2 ou 3 phrases, dans le style d'une bande-annonce de film sportif. "
                 "Garde exactement les memes faits, les memes chiffres et les memes unites. "
                 "xG = occasions creees, xGA = occasions concedees, points = classement. "
                 "N'ajoute aucun nom, chiffre, date, lieu, classement, leader ou comparaison absente du paragraphe. "
                 "Ne recopie pas mot pour mot. Paragraphe :\n" + p)
            try:
                raw = ai_chat(port, system, q, 260)
            except Exception:
                raw = ""
            src = p + " " + c["hname"] + " " + c["aname"] + " Ligue 1 Ligue 2 Coupe de France Europa League"
            good = validate_para(raw, src)
            if good:
                out_paras.append(good)
                rewritten += 1
            else:
                out_paras.append(p)
            if on_delta:
                on_delta(polish_text("\n\n".join(out_paras)))
        text = trim_text(polish_text("\n\n".join(out_paras)))
        if rewritten == 0:
            return trim_text(draft), "draft", "ai-rejected"
        if word_count(text) < 380:
            return trim_text(draft), "draft", "ai-too-short"
        return text, "ai", model_name
    except Exception:
        pass
    finally:
        ai_stop(proc)
    return trim_text(draft), "draft", "ai-error"


def input_hash(c, vecs):
    payload = {
        "match": c["id"], "league": c["league"], "at": c["at"],
        "odds": c.get("odds"), "pred": {k: c.get("pred", {}).get(k) for k in ("lh", "la", "market", "blend", "temp")},
        "cal": {"adj": (c.get("cal") or {}).get("adj"), "prob": (c.get("cal") or {}).get("prob"), "updated": (c.get("cal") or {}).get("updated")},
        "H": {k: c["H"].get(k) for k in ("form", "xg5", "xga5", "gd5", "xgd5", "gap5", "goals5", "fin", "fin5", "shots", "shots5", "xps", "xps5", "trend", "trendXgd", "signal", "tone", "axes", "deserved")},
        "A": {k: c["A"].get(k) for k in ("form", "xg5", "xga5", "gd5", "xgd5", "gap5", "goals5", "fin", "fin5", "shots", "shots5", "xps", "xps5", "trend", "trendXgd", "signal", "tone", "axes", "deserved")},
        "stand": [c.get("hstand"), c.get("astand")],
        "h2h": c.get("h2h"),
        "vectors": [{k: v[k] for k in ("source", "statement", "deltas", "confidence")} for v in vecs],
    }
    return hashlib.sha1(json.dumps(payload, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def load_ctx():
    return {
        "fa": load(FA, {}), "fd": load(FD, {}), "games": load(GAMES, []),
        "extra": load(EXTRA, []), "hist": load(HIST, {}), "tables": load(TABLES, []),
        "pred": load(PRED, {}), "cal": load(CAL, {}), "match": load(MATCH, {}),
        "odds": load(ODDS, {}),
    }


def entry_for(cache, mid):
    return (cache or {}).get(str(mid)) if isinstance(cache, dict) else None


def cmd_get(argv):
    mid = argv[0] if argv else ""
    ctx = load_ctx()
    if not mid:
        mid = str((ctx.get("match") or {}).get("id") or "")
    cache = load(OUT, {})
    e = entry_for(cache, mid)
    if e:
        print(json.dumps(e, ensure_ascii=False))
    else:
        print(json.dumps({"match": mid, "status": "pending", "text": "", "words": 0}, ensure_ascii=False))
    return 0


def cmd_build(argv):
    mid = argv[0] if argv else ""
    ctx = load_ctx()
    c = build_context(mid, ctx)
    if not c:
        print(json.dumps({"error": "match introuvable", "match": mid}, ensure_ascii=False))
        return 1
    vecs = vector_matrix(c)
    comb = combine(c, vecs)
    print(json.dumps({"match": c["id"], "teams": [c["hname"], c["aname"]], "vectors": vecs, "combined": {k: comb[k] for k in ("final", "market", "model", "shapes", "volatility", "confidence", "coverage", "storylines", "tensions")}, "prompt": build_prompt(c, vecs, comb)}, ensure_ascii=False, indent=1))
    return 0


def cmd_ensure(argv):
    force = "--force" in argv
    draft_only = "--draft" in argv
    worker = "--worker" in argv
    no_lock = "--no-lock" in argv
    args = [a for a in argv if not a.startswith("--")]
    mid = args[0] if args else ""
    ctx = load_ctx()
    if not mid:
        mid = str((ctx.get("match") or {}).get("id") or "")
    c = build_context(mid, ctx)
    if not c:
        print(json.dumps({"match": mid, "status": "error", "error": "match introuvable"}, ensure_ascii=False))
        return 1
    vecs = vector_matrix(c)
    comb = combine(c, vecs)
    h = input_hash(c, vecs)
    cache = load(OUT, {})
    e = entry_for(cache, mid)
    upgrade = e is not None and e.get("source") == "draft" and force and not draft_only and ai_ready()
    if e and not force and not upgrade and e.get("hash") == h and e.get("text") and e.get("source") != "streaming":
        print(json.dumps(e, ensure_ascii=False))
        return 0
    if not worker:
        running = e is not None and e.get("status") == "running" and (time.time() - num(e.get("generated"))) < 900
        if running and not force:
            print(json.dumps({"match": mid, "status": "running"}, ensure_ascii=False))
            return 0
        os.makedirs(CACHE, exist_ok=True)
        cmd = [sys.executable, os.path.abspath(__file__), "ensure", mid]
        if force:
            cmd.append("--force")
        if draft_only:
            cmd.append("--draft")
        if no_lock:
            cmd.append("--no-lock")
        cmd.append("--worker")
        try:
            log = open(os.path.join(CACHE, "prematch-synthesis.log"), "a")
            subprocess.Popen(cmd, stdout=log, stderr=log, stdin=subprocess.DEVNULL,
                             start_new_session=True, close_fds=True)
        except OSError:
            pass
        print(json.dumps({"match": mid, "status": "running"}, ensure_ascii=False))
        return 0
    os.makedirs(CACHE, exist_ok=True)
    lock = None
    if not no_lock:
        lock = open(LOCK, "w")
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            lock.close()
            print(json.dumps({"match": mid, "status": "running"}, ensure_ascii=False))
            return 0
    try:
        cache = load(OUT, {})
        e = entry_for(cache, mid)
        upgrade = e is not None and e.get("source") == "draft" and force and not draft_only and ai_ready()
        if e and not force and not upgrade and e.get("hash") == h and e.get("text") and e.get("source") != "streaming":
            print(json.dumps(e, ensure_ascii=False))
            return 0
        keep_text = e.get("text", "") if e else ""
        keep_words = e.get("words", 0) if e else 0
        cache[str(mid)] = {"match": mid, "status": "running", "text": keep_text, "words": keep_words, "hash": h, "generated": int(time.time())}
        dump(OUT, cache)
        last_write = [0.0]
        def on_delta(partial):
            now_ts = time.time()
            if now_ts - last_write[0] < 0.35:
                return
            last_write[0] = now_ts
            shown = proxy_text_fix(partial) if c.get("proxy") else partial
            cache_now = load(OUT, {})
            e_now = entry_for(cache_now, mid) or {}
            e_now.update({"match": mid, "status": "running", "text": shown, "words": word_count(shown), "source": "streaming", "generated": int(time.time())})
            cache_now[str(mid)] = e_now
            dump(OUT, cache_now)
        if draft_only:
            text = trim_text(build_draft(c, vecs, comb))
            source, model = "draft", "draft-only"
        else:
            text, source, model = generate_ai(c, vecs, comb, on_delta)
        if c.get("proxy"):
            text = proxy_text_fix(text)
        entry = {
            "match": mid, "status": "ok", "title": "Le film du match",
            "text": text, "words": word_count(text), "source": source, "model": model,
            "hash": h, "generated": int(time.time()),
            "teams": [c["hname"], c["aname"]],
            "final": {"h": round(comb["final"]["h"] * 100), "d": round(comb["final"]["d"] * 100), "a": round(comb["final"]["a"] * 100)},
            "confidence": comb["confidence"], "volatility": comb["volatility"],
            "storylines": comb["storylines"], "tensions": comb["tensions"],
            "drivers": [{k: v[k] for k in ("source", "statement", "evidence", "confidence", "strength")} for v in comb["drivers"][:8]],
            "shapes": comb["shapes"],
        }
        cache = load(OUT, {})
        cache[str(mid)] = entry
        dump(OUT, cache)
        print(json.dumps(entry, ensure_ascii=False))
        return 0
    finally:
        if lock is not None:
            try:
                fcntl.flock(lock, fcntl.LOCK_UN)
            except Exception:
                pass
            lock.close()


def cmd_test(argv):
    mid = argv[0] if argv else ""
    ctx = load_ctx()
    c = build_context(mid, ctx)
    if not c:
        print("match introuvable")
        return 1
    vecs = vector_matrix(c)
    comb = combine(c, vecs)
    print("=== PROMPT ===\n")
    print(build_prompt(c, vecs, comb))
    print("\n=== GENERATION ===\n")
    text, source, model = generate_ai(c, vecs, comb)
    print(text)
    print("\n[%s · %s · %d mots]" % (source, model, word_count(text)))
    return 0


def main():
    if len(sys.argv) < 2:
        print(__doc__, file=sys.stderr)
        return 2
    cmd = sys.argv[1]
    argv = sys.argv[2:]
    if cmd == "get":
        return cmd_get(argv)
    if cmd == "ensure":
        return cmd_ensure(argv)
    if cmd == "build":
        return cmd_build(argv)
    if cmd == "test":
        return cmd_test(argv)
    print("commande inconnue: " + cmd, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
