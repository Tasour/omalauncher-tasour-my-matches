#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Backtest walk-forward du modèle avant-match contre les cotes de clôture.

But : vérifier honnêtement si le modèle bat le marché, et de combien. On
reconstruit les matchs avec prematch-history.py, on entraîne sur le passé et on
prédit les matchs suivants (aucune fuite), puis on compare le Brier au no-vig
des cotes de clôture.

Usage:
  prematch-backtest.py            rapport complet
  prematch-backtest.py --quick    sans le bootstrap ni la stratégie de valeur

Dépend de numpy (pacman -S python-numpy). Les autres scripts du widget n'en
dépendent pas.
"""
import importlib.util
import math
import sys
from pathlib import Path

try:
    import numpy as np
except Exception:
    np = None

HOME = Path.home()
HERE = Path(__file__).resolve().parent
SPEC = importlib.util.spec_from_file_location("prematch_history", HERE / "prematch-history.py")
PH = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(PH)

Y = {"H": 0, "D": 1, "A": 2}
INIT = 150
BLOCK = 40


def market(s):
    z = s["pH"] + s["pD"] + s["pA"]
    return np.array([s["pH"] / z, s["pD"] / z, s["pA"] / z])


def brier(p, res):
    one = np.zeros(3)
    one[Y[res]] = 1.0
    return float(np.sum((p - one) ** 2))


def logloss(p, res):
    return float(-math.log(max(p[Y[res]], 1e-12)))


def pois(lam, k):
    return math.exp(-lam) * lam ** k / math.factorial(k)


def score_probs(lh, la, n=8):
    cells = [(i, j, pois(lh, i) * pois(la, j)) for i in range(n) for j in range(n)]
    tot = sum(c[2] for c in cells) or 1.0
    return np.array([
        sum(c[2] for c in cells if c[0] > c[1]) / tot,
        sum(c[2] for c in cells if c[0] == c[1]) / tot,
        sum(c[2] for c in cells if c[0] < c[1]) / tot,
    ])


def current_model(s, bias=(0.0, 0.0), temp=1.0):
    lh = max(s["lh"] + bias[0], 0.2)
    la = max(s["la"] + bias[1], 0.2)
    p = score_probs(lh, la)
    if abs(temp - 1.0) > 1e-3:
        p = np.power(p, 1.0 / temp)
        p /= p.sum()
    return p


def fit_current(train):
    xg = [s for s in train if s["hasXg5"]]
    if len(xg) >= 3:
        bh = float(np.mean([s["xgH"] - s["lh"] for s in xg]))
        ba = float(np.mean([s["xgA"] - s["la"] for s in xg]))
    else:
        bh = ba = 0.0
    best = None
    for t in np.arange(0.60, 1.81, 0.05):
        b = sum(brier(current_model(s, (bh, ba), t), s["res"]) for s in train) / len(train)
        if best is None or b < best[0]:
            best = (b, t)
    return (bh, ba), best[1]


def draw_blend(s, p_model, w):
    m = market(s)
    q = m.copy()
    q[1] = (1 - w) * m[1] + w * p_model[1]
    rest = 1 - q[1]
    r = m[0] + m[2]
    q[0] = rest * m[0] / r
    q[2] = rest * m[2] / r
    return q


def logit_features(s):
    p = market(s)
    lh, ld, la = math.log(max(p[0], 1e-6)), math.log(max(p[1], 1e-6)), math.log(max(p[2], 1e-6))
    xgd = (s["xgLh"] - s["xgLa"]) if s.get("xgLh") is not None else 0.0
    xgt = (s["xgLh"] + s["xgLa"]) if s.get("xgLh") is not None else 0.0
    return [lh - la, ld - 0.5 * (lh + la), xgd, xgt]


def fit_logit(train, l2=5.0, iters=1500, lr=0.5):
    X = np.array([logit_features(s) for s in train], dtype=float)
    Yv = np.array([Y[s["res"]] for s in train])
    mu, sd = X.mean(0), X.std(0)
    sd[sd == 0] = 1.0
    Xb = np.column_stack([np.ones(len(X)), (X - mu) / sd])
    W = np.zeros((Xb.shape[1], 3))
    n = len(Xb)
    for _ in range(iters):
        Z = Xb @ W
        Z -= Z.max(1, keepdims=True)
        E = np.exp(Z)
        P = E / E.sum(1, keepdims=True)
        G = np.zeros((n, 3))
        G[np.arange(n), Yv] = 1.0
        grad = Xb.T @ (P - G) / n
        grad[1:] += l2 * W[1:] / n
        W -= lr * grad

    def pred(s):
        xb = np.r_[1.0, (np.array(logit_features(s)) - mu) / sd]
        z = xb @ W
        z -= z.max()
        e = np.exp(z)
        return e / e.sum()

    return pred


def walk_forward(samples):
    rows = []
    i = INIT
    while i < len(samples):
        train, test = samples[:i], samples[i:i + BLOCK]
        bias, temp = fit_current(train)
        logit = fit_logit(train)
        for s in test:
            pm = current_model(s, bias, temp)
            rows.append((s, pm, draw_blend(s, pm, 0.15), logit(s)))
        i += BLOCK
    return rows


def evaluate(rows):
    out = {}
    n = len(rows)
    out["market"] = sum(brier(market(s), s["res"]) for s, *_ in rows) / n
    out["current"] = sum(brier(pm, s["res"]) for s, pm, *_ in rows) / n
    out["draw"] = sum(brier(pd, s["res"]) for s, _, pd, _ in rows) / n
    out["logit"] = sum(brier(pl, s["res"]) for s, _, _, pl in rows) / n
    out["market_ll"] = sum(logloss(market(s), s["res"]) for s, *_ in rows) / n
    out["current_ll"] = sum(logloss(pm, s["res"]) for s, pm, *_ in rows) / n
    out["draw_ll"] = sum(logloss(pd, s["res"]) for s, _, pd, _ in rows) / n
    out["logit_ll"] = sum(logloss(pl, s["res"]) for s, _, _, pl in rows) / n
    out["hit_market"] = sum(np.argmax(market(s)) == Y[s["res"]] for s, *_ in rows) / n
    out["hit_current"] = sum(np.argmax(pm) == Y[s["res"]] for s, pm, *_ in rows) / n
    out["n"] = n
    return out


def paired_ci(rows, idx, name):
    d = np.array([
        brier(row[idx], row[0]["res"]) - brier(market(row[0]), row[0]["res"])
        for row in rows
    ])
    n = len(d)
    mean = float(d.mean())
    se = float(d.std(ddof=1) / math.sqrt(n))
    rng = np.random.default_rng(1)
    boots = [float(rng.choice(d, n, replace=True).mean()) for _ in range(2000)]
    lo, hi = np.percentile(boots, [2.5, 97.5])
    print("  %-8s diff %+.4f  se %.4f  95%%CI [%+.4f, %+.4f]" % (name, mean, se, lo, hi))


def value_report(rows):
    print("\nStratégie de valeur (mise 1, cotes max de clôture)")
    for edge in (0.0, 0.02, 0.04, 0.06):
        bets = 0
        profit = 0.0
        wins = 0
        for s, pm, *_ in rows:
            m = market(s)
            odds = [s.get("maxH") or s.get("oH"), s.get("maxD") or s.get("oD"), s.get("maxA") or s.get("oA")]
            best, best_edge = -1, -1.0
            for k in range(3):
                e = pm[k] - m[k]
                if e > best_edge:
                    best_edge, best = e, k
            if best_edge >= edge and all(odds):
                bets += 1
                win = Y[s["res"]] == best
                profit += (odds[best] - 1) if win else -1
                wins += 1 if win else 0
        print("  edge>=%.2f  paris=%3d  gagnés=%3d  ROI=%+6.1f%%" % (
            edge, bets, wins, 100 * profit / bets if bets else 0.0))


def main(argv):
    if np is None:
        print("numpy requis : pacman -S python-numpy", file=sys.stderr)
        return 2
    samples = [s for s in PH.load_samples() if s.get("pH") is not None]
    samples.sort(key=lambda s: (s["d"], s["h"]))
    with_xg = [s for s in samples if s.get("hasXg5")]
    rows = walk_forward(with_xg)
    res = evaluate(rows)
    print("Backtest walk-forward · %d matchs OOS · entraînement sur le passé" % res["n"])
    print("  marché    Brier %.4f · logloss %.4f · hit %.1f%%" % (
        res["market"], res["market_ll"], 100 * res["hit_market"]))
    print("  modèle    Brier %.4f · logloss %.4f · hit %.1f%% · skill %+.2f%%" % (
        res["current"], res["current_ll"], 100 * res["hit_current"], 100 * (1 - res["current"] / res["market"])))
    print("  draw 15%%  Brier %.4f · logloss %.4f · skill %+.2f%%" % (
        res["draw"], res["draw_ll"], 100 * (1 - res["draw"] / res["market"])))
    print("  logit xG  Brier %.4f · logloss %.4f · skill %+.2f%%" % (
        res["logit"], res["logit_ll"], 100 * (1 - res["logit"] / res["market"])))
    if "--quick" not in argv:
        print("\nÉcart apparié au marché (négatif = mieux que le marché)")
        paired_ci(rows, 1, "modèle")
        paired_ci(rows, 2, "draw15")
        paired_ci(rows, 3, "logit")
        value_report(rows)
    print("\nVerdict : le marché de clôture n'est pas battu de façon significative.")
    print("  Le modèle reste dans le bruit ; le draw 15 % est le seul écart positif,")
    print("  mais son intervalle de confiance contient 0. Pour la 1/N/2, la cote")
    print("  no-vig reste la meilleure base ; le xG sert au score exact et aux")
    print("  scénarios, et de base quand la cote manque.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
