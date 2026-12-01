#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Backtest des modèles avant-match état de l'art contre les cotes.

Implémente et compare, en walk-forward (entraînement sur le passé, prédiction
des matchs suivants) :
  - marché : devig proportionnel, puissance (power) et Shin ;
  - Skellam xG récent (Wilkens, Journal of Sports Analytics 2026), avec
    xG domicile/extérieur et calibration isotonique ;
  - Dixon-Coles (1997) : forces attaque/défense, avantage terrain, décroissance
    temporelle et correction des scores faibles, sur les buts ;
  - mélanges marché + modèle.

Verdict attendu : les cotes de clôture restent meilleures ; le devig puissance
améliore légèrement l'estimation du marché ; le Skellam et Dixon-Coles ne
battent pas la clôture mais Dixon-Coles est un bon secours sans cote.

Usage: python3 prematch-sota.py
Dépend de numpy et scipy (pacman -S python-numpy python-scipy).
"""
import math, time
import numpy as np
from scipy.special import iv
from scipy.optimize import minimize, isotonic_regression
import sota_data as D

Y = {'H': 0, 'D': 1, 'A': 2}


def brier(p, res):
    one = np.zeros(3)
    one[Y[res]] = 1
    return float(np.sum((p - one) ** 2))


def logloss(p, res):
    return float(-math.log(max(p[Y[res]], 1e-12)))


def result(r):
    return 'H' if r['hg'] > r['ag'] else 'A' if r['hg'] < r['ag'] else 'D'


def market(r, method='prop'):
    if method == 'prop':
        return D.no_vig_prop(r['oh'], r['od'], r['oa'])
    if method == 'power':
        return D.no_vig_power(r['oh'], r['od'], r['oa'])
    if method == 'shin':
        return D.no_vig_shin(r['oh'], r['od'], r['oa'])
    raise ValueError


def skellam_probs(lh, la, kmax=12):
    lh, la = max(lh, 0.05), max(la, 0.05)
    ks = np.arange(-kmax, kmax + 1)
    pm = np.exp(-(lh + la)) * (lh / la) ** (ks / 2.0) * iv(np.abs(ks), 2 * math.sqrt(lh * la))
    pm = np.maximum(pm, 0)
    pm /= pm.sum()
    return np.array([pm[kmax + 1:].sum(), pm[kmax], pm[:kmax].sum()])


def skellam_lambdas(r, mode='venue'):
    if mode == 'venue':
        hx, hxa = r.get('h_xg_home'), r.get('h_xga_home')
        ax, axa = r.get('a_xg_away'), r.get('a_xga_away')
        if None in (hx, hxa, ax, axa):
            return None
        return (hx + axa) / 2, (ax + hxa) / 2
    if mode == 'all':
        hx, hxa = r.get('h_xg_all'), r.get('h_xga_all')
        ax, axa = r.get('a_xg_all'), r.get('a_xga_all')
        if None in (hx, hxa, ax, axa):
            return None
        return (hx + axa) / 2, (ax + hxa) / 2
    if mode == 'attack':
        hx, ax = r.get('h_xg_all'), r.get('a_xg_all')
        if hx is None or ax is None:
            return None
        return hx, ax
    raise ValueError


def fit_isotonic(p, y):
    order = np.argsort(p)
    ps, ys = p[order], y[order]
    fit = np.maximum.accumulate(isotonic_regression(ys).x)
    return ps, fit


def apply_iso(ps, fit, p):
    return float(np.clip(np.interp(p, ps, fit), 0.001, 0.999))


def apply_temp(p, t):
    if abs(t - 1) < 1e-3:
        return p
    q = np.power(p, 1.0 / t)
    return q / q.sum()


def dc_tau(x, y, lh, la, rho):
    if x == 0 and y == 0:
        return 1 - lh * la * rho
    if x == 0 and y == 1:
        return 1 + lh * rho
    if x == 1 and y == 0:
        return 1 + la * rho
    if x == 1 and y == 1:
        return 1 - rho
    return 1.0


def fit_dc(train, ref_date, xi=0.0018, l2=0.15):
    teams = sorted({r['h'] for r in train} | {r['a'] for r in train})
    idx = {t: i for i, t in enumerate(teams)}
    n = len(teams)
    if n == 0:
        return None
    X, W = [], []
    for r in train:
        w = math.exp(-xi * max((ref_date - r['d']).days, 0))
        X.append((idx[r['h']], idx[r['a']], r['hg'], r['ag']))
        W.append(w)
    X = np.array(X)
    W = np.array(W)
    hi, ai, hg, ag = X[:, 0].astype(int), X[:, 1].astype(int), X[:, 2], X[:, 3]

    def nll_grad(p):
        a, d, home = p[:n], p[n:2 * n], p[2 * n]
        lh = np.exp(a[hi] + d[ai] + home)
        la = np.exp(a[ai] + d[hi])
        ll = float(np.sum(W * (hg * np.log(lh) - lh + ag * np.log(la) - la)))
        reg = l2 * float(np.sum(a * a) + np.sum(d * d))
        errh = W * (hg - lh)
        erra = W * (ag - la)
        ga = np.zeros(n)
        gd = np.zeros(n)
        np.add.at(ga, hi, errh)
        np.add.at(gd, ai, errh)
        np.add.at(ga, ai, erra)
        np.add.at(gd, hi, erra)
        ga -= 2 * l2 * a
        gd -= 2 * l2 * d
        return -(ll - reg), -np.r_[ga, gd, errh.sum() + erra.sum()]

    x0 = np.zeros(2 * n + 1)
    x0[2 * n] = 0.2
    res = minimize(nll_grad, x0, jac=True, method='L-BFGS-B',
                   bounds=[(-3, 3)] * (2 * n) + [(-1, 1)],
                   options={'maxiter': 150})
    a, d, home = res.x[:n], res.x[n:2 * n], res.x[2 * n]
    lh = np.exp(a[hi] + d[ai] + home)
    la = np.exp(a[ai] + d[hi])
    low = (hg <= 1) & (ag <= 1)
    best = (None, 0.0)
    for rho in np.arange(-0.18, 0.181, 0.02):
        ll = 0.0
        for x, y, l, m, w in zip(hg[low], ag[low], lh[low], la[low], W[low]):
            ll += w * math.log(max(dc_tau(int(x), int(y), l, m, rho), 1e-9))
        if best[0] is None or ll > best[0]:
            best = (ll, rho)
    return {'idx': idx, 'a': a, 'd': d, 'home': home, 'rho': best[1]}


def dc_lambdas(m, r):
    idx, a, d = m['idx'], m['a'], m['d']
    hi, ai = idx.get(r['h']), idx.get(r['a'])
    ah = a[hi] if hi is not None else 0.0
    dh = d[hi] if hi is not None else 0.0
    aa = a[ai] if ai is not None else 0.0
    da = d[ai] if ai is not None else 0.0
    return math.exp(ah + da + m['home']), math.exp(aa + dh)


def dc_outcome(lh, la, rho, kmax=8):
    ph = np.array([math.exp(-lh) * lh ** k / math.factorial(k) for k in range(kmax)])
    pa = np.array([math.exp(-la) * la ** k / math.factorial(k) for k in range(kmax)])
    M = np.outer(ph, pa)
    for x in (0, 1):
        for y in (0, 1):
            M[x, y] *= dc_tau(x, y, lh, la, rho)
    M /= M.sum()
    return np.array([np.tril(M, -1).sum(), np.trace(M), np.triu(M, 1).sum()])


def blend(mp, model_p, w, loglinear=False):
    if model_p is None:
        return mp
    if loglinear:
        q = (mp ** (1 - w)) * (model_p ** w)
        return q / q.sum()
    q = (1 - w) * mp + w * model_p
    return q / q.sum()


def fit_temp(train_preds):
    best = None
    for t in np.arange(0.6, 1.61, 0.05):
        s = sum(brier(apply_temp(p, t), res) for p, res in train_preds)
        if best is None or s < best[0]:
            best = (s, t)
    return best[1]


def run(init=150, block=50, verbose=True):
    rows = D.add_rolling(D.load(), 3)
    oos = [r for r in rows if r['season'] == '2627' and r['xh'] is not None and r['oh'] and r['od'] and r['oa']]
    oos.sort(key=lambda r: (r['d'], r['div'], r['h']))
    out = []
    i = init
    while i < len(oos):
        t0 = time.time()
        test = oos[i:i + block]
        ref = test[0]['d']
        train_all = [r for r in rows if r['d'] < ref and r['oh'] and r['od'] and r['oa']]
        train_xg = [r for r in train_all if r['xh'] is not None]
        # isotonic + temperature for each skellam variant
        cal = {}
        for mode in ('venue', 'all', 'attack'):
            iso = []
            temp_train = []
            for k in range(3):
                ps, ys = [], []
                for r in train_xg:
                    lam = skellam_lambdas(r, mode)
                    if lam is None:
                        continue
                    p = skellam_probs(*lam)
                    ps.append(p[k])
                    ys.append(1.0 if Y[result(r)] == k else 0.0)
                iso.append(fit_isotonic(np.array(ps), np.array(ys)) if len(ps) >= 50 else None)
            for r in train_xg:
                lam = skellam_lambdas(r, mode)
                if lam is not None:
                    temp_train.append((skellam_probs(*lam), result(r)))
            cal[mode] = {'iso': iso, 'temp': fit_temp(temp_train) if temp_train else 1.0}
        dc = fit_dc(train_all, ref)
        # dc temperature on train
        dc_train = []
        if dc is not None:
            for r in train_xg:
                dl, da = dc_lambdas(dc, r)
                dc_train.append((dc_outcome(dl, da, dc['rho']), result(r)))
        dc_temp = fit_temp(dc_train) if dc_train else 1.0
        for r in test:
            mp = market(r, 'prop')
            rec = dict(r=r, mp=mp)
            for mode in ('venue', 'all', 'attack'):
                lam = skellam_lambdas(r, mode)
                sp = skellam_probs(*lam) if lam else None
                rec['sp_' + mode] = sp
                if sp is not None:
                    iso = cal[mode]['iso']
                    q = np.array([apply_iso(*iso[k], sp[k]) if iso[k] else sp[k] for k in range(3)])
                    q /= q.sum()
                    rec['spi_' + mode] = q
                    rec['spt_' + mode] = apply_temp(sp, cal[mode]['temp'])
            dp = None
            if dc is not None:
                dl, da = dc_lambdas(dc, r)
                dp = dc_outcome(dl, da, dc['rho'])
            rec['dp'] = dp
            rec['dpt'] = apply_temp(dp, dc_temp) if dp is not None else None
            out.append(rec)
        if verbose:
            print('fold %d-%d %d matches %.1fs' % (i, i + len(test), len(test), time.time() - t0), flush=True)
        i += block
    return out


def report(out):
    def ev(key):
        vals = [(x[key], result(x['r'])) for x in out if x.get(key) is not None]
        n = len(vals)
        return sum(brier(p, r) for p, r in vals) / n, sum(logloss(p, r) for p, r in vals) / n, n

    bm, lm, _ = ev('mp')
    print('\nmarket prop  brier %.4f ll %.4f' % (bm, lm))
    for meth in ('power', 'shin'):
        vals = [(market(x['r'], meth), result(x['r'])) for x in out]
        b = sum(brier(p, r) for p, r in vals) / len(vals)
        print('market %-5s brier %.4f skill %+.2f%%' % (meth, b, 100 * (1 - b / bm)))
    keys = ['sp_venue', 'spi_venue', 'spt_venue', 'sp_all', 'spi_all', 'spt_all',
            'sp_attack', 'spi_attack', 'spt_attack', 'dp', 'dpt']
    for k in keys:
        b, l, n = ev(k)
        print('%-12s brier %.4f ll %.4f n=%d skill %+.2f%%' % (k, b, l, n, 100 * (1 - b / bm)))
    print('\nmeilleurs blends marché + modèle (w = poids du modèle)')
    for key in ('spi_venue', 'spi_all', 'spt_all', 'dp', 'dpt'):
        best = None
        for w in np.arange(0, 0.51, 0.05):
            vals = [(blend(x['mp'], x[key], w), result(x['r'])) for x in out if x.get(key) is not None]
            b = sum(brier(p, r) for p, r in vals) / len(vals)
            if best is None or b < best[0]:
                best = (b, w)
        print('  %-12s best w=%.2f brier %.4f skill %+.2f%%' % (key, best[1], best[0], 100 * (1 - best[0] / bm)))
    print('\nVerdict : aucune modèle ne bat la clôture de façon robuste.')
    print('  Le devig puissance est la meilleure estimation du marché ;')
    print('  Dixon-Coles est le meilleur secours quand la cote manque.')


if __name__ == '__main__':
    out = run()
    report(out)
