import csv, glob, os, datetime as dt, math
from collections import defaultdict, deque
import numpy as np

FD = os.path.expanduser('~/.cache/fd')


def num(x):
    try:
        v = float(str(x).strip())
        return v if v == v else None
    except Exception:
        return None


def pick(r, *keys):
    for k in keys:
        v = num(r.get(k))
        if v is not None:
            return v
    return None


def no_vig_prop(oh, od, oa):
    if not oh or not od or not oa:
        return None
    q = np.array([1 / oh, 1 / od, 1 / oa])
    return q / q.sum()


def no_vig_power(oh, od, oa):
    if not oh or not od or not oa:
        return None
    q = np.array([1 / oh, 1 / od, 1 / oa])
    lo, hi = 0.5, 3.0
    for _ in range(60):
        k = (lo + hi) / 2
        if (q ** k).sum() > 1:
            lo = k
        else:
            hi = k
    p = q ** ((lo + hi) / 2)
    return p / p.sum()


def no_vig_shin(oh, od, oa):
    if not oh or not od or not oa:
        return None
    q = np.array([1 / oh, 1 / od, 1 / oa])
    s = q.sum()

    def probs(z):
        return (np.sqrt(z * z + 4 * (1 - z) * q * q / s) - z) / (2 * (1 - z))

    lo, hi = 0.0, 0.4
    for _ in range(60):
        z = (lo + hi) / 2
        if probs(z).sum() > 1:
            lo = z
        else:
            hi = z
    p = probs((lo + hi) / 2)
    return p / p.sum()


def load():
    rows = []
    for path in sorted(glob.glob(FD + '/*.csv')):
        base = os.path.basename(path)
        season, div = base.split('-')[0], base.split('-')[1][:-4]
        with open(path, encoding='utf-8-sig') as fh:
            rd = csv.DictReader(fh)
            if not rd.fieldnames:
                continue
            hasxg = 'HxG' in rd.fieldnames
            for r in rd:
                try:
                    day = dt.datetime.strptime(r['Date'], '%d/%m/%Y').date()
                except Exception:
                    continue
                hg, ag = num(r.get('FTHG')), num(r.get('FTAG'))
                if hg is None or ag is None:
                    continue
                oh = pick(r, 'B365CH', 'B365H', 'AvgCH', 'AvgH')
                od = pick(r, 'B365CD', 'B365D', 'AvgCD', 'AvgD')
                oa = pick(r, 'B365CA', 'B365A', 'AvgCA', 'AvgA')
                ov = pick(r, 'B365C>2.5', 'B365>2.5', 'AvgC>2.5', 'Avg>2.5')
                un = pick(r, 'B365C<2.5', 'B365<2.5', 'AvgC<2.5', 'Avg<2.5')
                ah = num(r.get('AHh'))
                xh = num(r.get('HxG')) if hasxg else None
                xa = num(r.get('AxG')) if hasxg else None
                rows.append(dict(season=season, div=div, d=day, h=r.get('HomeTeam'), a=r.get('AwayTeam'),
                                 hg=hg, ag=ag, xh=xh, xa=xa, oh=oh, od=od, oa=oa, ov=ov, un=un, ah=ah))
    rows.sort(key=lambda x: (x['d'], x['div'], x['h']))
    return rows


def add_rolling(rows, n=3):
    hist = defaultdict(lambda: deque(maxlen=n))
    allh = defaultdict(lambda: deque(maxlen=n))
    for r in rows:
        h, a = r['h'], r['a']
        hh = hist[(r['div'], h, 'h')]
        aa = hist[(r['div'], a, 'a')]
        ho = allh[(r['div'], h)]
        ao = allh[(r['div'], a)]

        def avg(dq, i):
            return sum(x[i] for x in dq) / len(dq) if dq else None

        r['h_xg_home'] = avg(hh, 0)
        r['h_xga_home'] = avg(hh, 1)
        r['a_xg_away'] = avg(aa, 0)
        r['a_xga_away'] = avg(aa, 1)
        r['h_xg_all'] = avg(ho, 0)
        r['h_xga_all'] = avg(ho, 1)
        r['a_xg_all'] = avg(ao, 0)
        r['a_xga_all'] = avg(ao, 1)
        if r['xh'] is not None:
            hist[(r['div'], h, 'h')].append((r['xh'], r['xa']))
            hist[(r['div'], a, 'a')].append((r['xa'], r['xh']))
            allh[(r['div'], h)].append((r['xh'], r['xa']))
            allh[(r['div'], a)].append((r['xa'], r['xh']))
    return rows


if __name__ == '__main__':
    rows = add_rolling(load(), 3)
    print('matches', len(rows), 'with xg', sum(1 for r in rows if r['xh'] is not None))
