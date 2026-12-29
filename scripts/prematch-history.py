#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Calibration avant-match sur TOUS les matchs, pas seulement les pronostics.

Le modèle avant-match reconstruit, pour chaque match terminé de Football-Data :
  xG5/xGA5 roulants (uniquement les matchs précédents, aucune fuite),
  total et supériorité implicites des cotes de clôture,
  puis lambda = 0.70 * marché + 0.30 * xG (la formule du direct).
Il en tire le biais xG, l'erreur moyenne et la température optimale sur des
centaines de matchs, au lieu des quelques pronostics enregistrés.

Usage:
  prematch-history.py sync      écrit ~/.cache/prematch-history.json
  prematch-history.py show      affiche le résumé

Lit ~/.cache/fd/<saison>-<division>.csv (Football-Data) et ne fait aucun appel
réseau si les fichiers existent. Le xG de Football-Data n'existe que depuis la
saison 2026/27 : les saisons sans xG sont ignorées pour le biais, mais peuvent
servir aux résultats.
"""
import csv
import datetime as dt
import glob
import hashlib
import json
import math
import os
import sys
from collections import defaultdict, deque
from pathlib import Path

HOME = Path.home()
FD_DIR = HOME / ".cache" / "fd"
OUT = HOME / ".cache" / "prematch-history.json"
CLAMP = 0.35
HALF_LIFE = 75.0
WINDOW = 5
MIN_PRIOR = 3


def load(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def num(x):
    try:
        v = float(str(x).strip())
        return v if v == v else None
    except Exception:
        return None


def pois(lam, k):
    return math.exp(-lam) * lam ** k / math.factorial(k)


def score_probs(lh, la, n=8):
    cells = [(i, j, pois(lh, i) * pois(la, j)) for i in range(n) for j in range(n)]
    tot = sum(c[2] for c in cells) or 1.0
    hw = sum(c[2] for c in cells if c[0] > c[1]) / tot
    dr = sum(c[2] for c in cells if c[0] == c[1]) / tot
    aw = sum(c[2] for c in cells if c[0] < c[1]) / tot
    return {"h": hw, "d": dr, "a": aw}


def brier3(p, res):
    one = {"H": (1, 0, 0), "D": (0, 1, 0), "A": (0, 0, 1)}[res]
    return (p["h"] - one[0]) ** 2 + (p["d"] - one[1]) ** 2 + (p["a"] - one[2]) ** 2


def total_from_pover(p):
    """Total de buts lambda tel que P(>=3) = p (Poisson)."""
    if p is None:
        return None
    p = min(max(p, 0.02), 0.98)
    lo, hi = 0.2, 6.5
    for _ in range(60):
        mid = (lo + hi) / 2
        val = 1 - math.exp(-mid) * (1 + mid + mid * mid / 2)
        if val < p:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def no_vig(h, d, a):
    if not h or not d or not a:
        return None
    s = 1 / h + 1 / d + 1 / a
    return (1 / h / s, 1 / d / s, 1 / a / s)


def pick(row, *keys):
    for k in keys:
        v = num(row.get(k))
        if v is not None:
            return v
    return None


def has_xg(header):
    return "HxG" in header and "AxG" in header


def load_samples():
    samples = []
    for path in sorted(glob.glob(str(FD_DIR / "*.csv"))):
        try:
            with open(path, encoding="utf-8-sig") as fh:
                reader = csv.DictReader(fh)
                if not reader.fieldnames:
                    continue
                rows = list(reader)
        except Exception:
            continue
        league = os.path.basename(path).split("-", 1)[-1][:-4]
        parsed = []
        for r in rows:
            try:
                day = dt.datetime.strptime(r.get("Date", ""), "%d/%m/%Y").date()
            except Exception:
                continue
            parsed.append((day, r))
        parsed.sort(key=lambda x: x[0])
        hist = defaultdict(lambda: deque(maxlen=WINDOW))
        last_day = {}
        for day, r in parsed:
            h = r.get("HomeTeam") or ""
            a = r.get("AwayTeam") or ""
            hg = num(r.get("FTHG"))
            ag = num(r.get("FTAG"))
            xh = num(r.get("HxG"))
            xa = num(r.get("AxG"))
            if hg is None or ag is None:
                continue
            hh, aa = hist[h], hist[a]

            def avg(dq, key):
                vals = [x[key] for x in dq if x[key] is not None]
                return sum(vals) / len(vals) if len(vals) >= MIN_PRIOR else None

            def make_side(prev, xgf, xga, gf, ga, pts, sh, sot):
                return {"xg": xgf, "xga": xga, "gf": gf, "ga": ga,
                        "pts": pts, "sh": sh, "sot": sot}

            hpts = 3 if hg > ag else 1 if hg == ag else 0
            apts = 3 if ag > hg else 1 if ag == hg else 0
            hsh = num(r.get("HS")); ash = num(r.get("AS"))
            hsot = num(r.get("HST")); asot = num(r.get("AST"))

            hxg, hxga = avg(hh, "xg"), avg(hh, "xga")
            axg, axga = avg(aa, "xg"), avg(aa, "xga")
            xg_lh = (hxg + axga) / 2 if hxg is not None and axga is not None else None
            xg_la = (axg + hxga) / 2 if axg is not None and hxga is not None else None

            oh = pick(r, "B365CH", "B365H", "PSCH", "AvgH")
            od = pick(r, "B365CD", "B365D", "PSCD", "AvgD")
            oa = pick(r, "B365CA", "B365A", "PSCA", "AvgA")
            ov = pick(r, "B365C>2.5", "B365>2.5", "Avg>2.5")
            un = pick(r, "B365C<2.5", "B365<2.5", "Avg<2.5")
            p_over = (1 / ov) / (1 / ov + 1 / un) if ov and un else None
            t_market = total_from_pover(p_over)
            ah = num(r.get("AHh"))
            nv = no_vig(oh, od, oa)
            s_market = (-ah) if ah is not None else (2.2 * (nv[0] - nv[2]) / 100 if nv else None)
            if t_market is None or s_market is None:
                continue
            m_lh = max((t_market + s_market) / 2, 0.2)
            m_la = max((t_market - s_market) / 2, 0.2)
            has_xg5 = xg_lh is not None and xg_la is not None
            if has_xg5:
                c_lh = 0.70 * m_lh + 0.30 * xg_lh
                c_la = 0.70 * m_la + 0.30 * xg_la
            else:
                c_lh, c_la = m_lh, m_la
            res = "H" if hg > ag else "A" if hg < ag else "D"

            rest_h = (day - last_day[h]).days if h in last_day else None
            rest_a = (day - last_day[a]).days if a in last_day else None
            samples.append({
                "d": day, "lg": league, "h": h, "a": a,
                "mLh": m_lh, "mLa": m_la, "xgLh": xg_lh, "xgLa": xg_la,
                "lh": c_lh, "la": c_la, "xgH": xh, "xgA": xa,
                "res": res, "hasXg5": has_xg5,
                "pH": nv[0] if nv else None, "pD": nv[1] if nv else None, "pA": nv[2] if nv else None,
                "tMarket": t_market, "sMarket": s_market,
                "gh5": avg(hh, "gf"), "ga5": avg(hh, "ga"),
                "agh5": avg(aa, "gf"), "aga5": avg(aa, "ga"),
                "pts5h": avg(hh, "pts"), "pts5a": avg(aa, "pts"),
                "sh5h": avg(hh, "sh"), "sh5a": avg(aa, "sh"),
                "sot5h": avg(hh, "sot"), "sot5a": avg(aa, "sot"),
                "restH": rest_h, "restA": rest_a,
                "oH": oh, "oD": od, "oA": oa,
                "avgH": pick(r, "AvgCH", "AvgH"), "avgD": pick(r, "AvgCD", "AvgD"), "avgA": pick(r, "AvgCA", "AvgA"),
                "maxH": pick(r, "MaxCH", "MaxH"), "maxD": pick(r, "MaxCD", "MaxD"), "maxA": pick(r, "MaxCA", "MaxA"),
                "openH": pick(r, "B365H"), "openD": pick(r, "B365D"), "openA": pick(r, "B365A"),
            })
            hh.append(make_side(hh, xh, xa, hg, ag, hpts, hsh, hsot))
            aa.append(make_side(aa, xa, xh, ag, hg, apts, ash, asot))
            last_day[h] = day
            last_day[a] = day
    return samples



def _poisson_probs_np(lh, la, kmax=12):
    import numpy as np
    lh, la = max(lh, 0.05), max(la, 0.05)
    k = np.arange(kmax)
    fact = np.array([math.factorial(int(i)) for i in k], dtype=float)
    ph = np.exp(-lh) * lh ** k / fact
    pa = np.exp(-la) * la ** k / fact
    m = np.outer(ph, pa)
    m /= m.sum()
    return np.array([np.tril(m, -1).sum(), np.trace(m), np.triu(m, 1).sum()])


def _solve_market_lambda(target, lh0=1.35, la0=1.15, iters=120):
    lh, la = lh0, la0
    lr = 0.6
    for _ in range(iters):
        p = _poisson_probs_np(lh, la)
        err = p - target
        eps = 1e-4
        gh = (_poisson_probs_np(lh + eps, la) - p) / eps
        ga = (_poisson_probs_np(lh, la + eps) - p) / eps
        lh -= lr * (2 * err @ gh)
        la -= lr * (2 * err @ ga)
        lh = min(max(lh, 0.15), 5.0)
        la = min(max(la, 0.15), 5.0)
    return lh, la


def fit_market_lambda(samples):
    """Régression marché -> lambda implicite (Dixon-Coles inversé).

    Les cotes 1X2 sont projetées sur une grille de Poisson ; les coefficients
    quadratiques permettent au widget de retrouver ces lambda sans solveur.
    """
    try:
        import numpy as np
    except Exception:
        return None
    X, Y = [], []
    for s in samples:
        if s.get("pH") is None or s.get("pD") is None or s.get("pA") is None:
            continue
        target = np.array([s["pH"], s["pD"], s["pA"]], dtype=float)
        target /= target.sum()
        lam_h, lam_a = _solve_market_lambda(target)
        u = target[0] - target[2]
        v = target[1] - 0.5 * (target[0] + target[2])
        X.append([1.0, u, v, u * u, u * v, v * v])
        Y.append([lam_h, lam_a])
    if len(X) < 50:
        return None
    X, Y = np.array(X), np.array(Y)
    coef = np.linalg.lstsq(X, Y, rcond=None)[0]
    pred = X @ coef
    # reconstruction Brier des 1/N/2
    total = 0.0
    for s, (lh, la) in zip([x for x in samples if x.get("pH") is not None], pred):
        p = _poisson_probs_np(lh, la)
        one = np.zeros(3)
        if s["res"] == "H":
            one[0] = 1
        elif s["res"] == "D":
            one[1] = 1
        else:
            one[2] = 1
        total += float(np.sum((p - one) ** 2))
    return {
        "coefH": [round(float(c), 6) for c in coef[:, 0]],
        "coefA": [round(float(c), 6) for c in coef[:, 1]],
        "n": len(X),
        "rmse": round(float(np.sqrt(np.mean((pred - Y) ** 2))), 5),
        "brier": round(total / len(X), 5),
        "note": "lambda implicite des cotes 1X2 no-vig, projection Poisson ; "
                "u = pH - pA, v = pD - 0.5(pH + pA) ; le widget reconstruit "
                "lambda = poly(u, v) sans logarithme.",
    }

def fit(samples):
    if not samples:
        return None
    ref = max(s["d"].toordinal() for s in samples)

    def weight(s):
        return 0.5 ** (((ref - s["d"].toordinal()) / HALF_LIFE))

    xg = [s for s in samples if s["hasXg5"]]
    wsum = sum(weight(s) for s in xg)
    bias_h = bias_a = mae_h = mae_a = 0.0
    for s in xg:
        w = weight(s)
        eh = s["xgH"] - s["lh"]
        ea = s["xgA"] - s["la"]
        bias_h += w * eh
        bias_a += w * ea
        mae_h += w * abs(eh)
        mae_a += w * abs(ea)
    if wsum > 0:
        bias_h /= wsum
        bias_a /= wsum
        mae_h /= wsum
        mae_a /= wsum
    adj_h = max(-CLAMP, min(CLAMP, bias_h * wsum / (wsum + 10))) if len(xg) >= 3 else 0.0
    adj_a = max(-CLAMP, min(CLAMP, bias_a * wsum / (wsum + 10))) if len(xg) >= 3 else 0.0

    def evaluate(temp, blend, subset, use_adj=True):
        total = wt = 0.0
        for s in subset:
            if blend < 0.999 and not s["hasXg5"]:
                lh, la = s["mLh"], s["mLa"]
            else:
                lh = blend * s["mLh"] + (1 - blend) * (s["xgLh"] if s["xgLh"] is not None else s["mLh"])
                la = blend * s["mLa"] + (1 - blend) * (s["xgLa"] if s["xgLa"] is not None else s["mLa"])
            lh = max(lh + (adj_h if use_adj else 0.0), 0.2)
            la = max(la + (adj_a if use_adj else 0.0), 0.2)
            p = score_probs(lh, la)
            h, d, a = p["h"], p["d"], p["a"]
            if abs(temp - 1.0) > 0.001:
                h, d, a = h ** (1 / temp), d ** (1 / temp), a ** (1 / temp)
                z = h + d + a
                p = {"h": h / z, "d": d / z, "a": a / z}
            w = weight(s)
            total += w * brier3(p, s["res"])
            wt += w
        return total / wt if wt else None

    best = None
    for i in range(25):
        temp = 0.60 + 0.05 * i
        score = evaluate(temp, 0.70, samples)
        if score is not None and (best is None or score < best[0]):
            best = (score, temp)
    temp_best = best[1] if best else 1.0
    brier_model = evaluate(temp_best, 0.70, samples)
    brier_raw = evaluate(1.0, 0.70, samples)
    brier_market = evaluate(1.0, 1.0, samples, use_adj=False)

    blend_best = None
    for i in range(21):
        blend = 0.0 + 0.05 * i
        score = evaluate(temp_best, blend, samples)
        if score is not None and (blend_best is None or score < blend_best[0]):
            blend_best = (score, blend)
    blend_suggested = blend_best[1] if blend_best else 0.70

    hits = 0
    for s in samples:
        p = score_probs(max(s["lh"] + adj_h, 0.2), max(s["la"] + adj_a, 0.2))
        pick = max((("H", p["h"]), ("D", p["d"]), ("A", p["a"])), key=lambda x: x[1])[0]
        if pick == s["res"]:
            hits += 1
    by_league = {}
    for s in samples:
        b = by_league.setdefault(s["lg"], {"n": 0, "xgN": 0})
        b["n"] += 1
        if s["hasXg5"]:
            b["xgN"] += 1
    return {
        "n": len(samples),
        "xgN": len(xg),
        "updated": int(dt.datetime.now(dt.timezone.utc).timestamp()),
        "model": {
            "biasH": round(bias_h, 3), "biasA": round(bias_a, 3),
            "maeH": round(mae_h, 3), "maeA": round(mae_a, 3),
            "brier": None if brier_model is None else round(brier_model, 4),
            "brierRaw": None if brier_raw is None else round(brier_raw, 4),
            "brierMarket": None if brier_market is None else round(brier_market, 4),
            "hit": round(hits / len(samples), 4) if samples else None,
        },
        "prob": {
            "temp": round(temp_best, 3),
            "blendSuggested": round(blend_suggested, 3),
        },
        "adj": {"h": round(adj_h, 3), "a": round(adj_a, 3)},
        "byLeague": by_league,
        "note": "Reconstruit sur tous les matchs Football-Data avec xG (saison en cours). "
                "xG5 roulant avant le match, cotes de clôture, formule 70/30 du direct. "
                "Aucune fuite : le match n'entre dans xG5 qu'après son résultat.",
    }


def _input_sig():
    h = hashlib.sha256()
    for path in sorted(glob.glob(str(FD_DIR / "*.csv"))):
        try:
            st = os.stat(path)
            h.update(f"{os.path.basename(path)}|{st.st_size}|{int(st.st_mtime)}|".encode())
        except OSError:
            pass
    return h.hexdigest()


def cmd_sync(_argv):
    sig = _input_sig()
    old = load(OUT, None)
    if isinstance(old, dict) and old.get("inputSig") == sig and old.get("n") is not None:
        print(json.dumps({k: old.get(k) for k in ("n", "xgN", "adj", "prob", "model")}, ensure_ascii=False))
        return 0
    samples = load_samples()
    result = fit(samples)
    if result is None:
        result = {"n": 0, "xgN": 0, "updated": int(dt.datetime.now(dt.timezone.utc).timestamp())}
    ml = fit_market_lambda(samples)
    if ml is not None:
        result["marketLambda"] = ml
    result["inputSig"] = sig
    tmp = str(OUT) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, OUT)
    print(json.dumps({k: result.get(k) for k in ("n", "xgN", "adj", "prob", "model")}, ensure_ascii=False))
    return 0


def cmd_show(_argv):
    try:
        with open(OUT, encoding="utf-8") as f:
            print(f.read())
    except Exception:
        print("{}")
    return 0


def main(argv):
    cmd = argv[1] if len(argv) > 1 else "sync"
    if cmd == "sync":
        return cmd_sync(argv[2:])
    if cmd == "show":
        return cmd_show(argv[2:])
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
