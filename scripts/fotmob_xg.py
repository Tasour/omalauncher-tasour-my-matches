#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""xG après-match via FotMob.

Source indépendante de Football-Data, qui couvre les championnats mais ni les
coupes ni les matchs européens, et qui n'est mise à jour que deux fois par
semaine. FotMob donne le xG (et le xGOT) de chaque équipe dès la fin du match,
toutes compétitions confondues.

Usage:
  fotmob_xg.py sync [--force]   met à jour ~/.cache/fotmob-xg.json
  fotmob_xg.py get <espn-id>    JSON d'un match (résolution à la demande)
  fotmob_xg.py list             JSON de tous les matchs en cache

Le cache est un seul fichier :
  ~/.cache/fotmob-xg.json
Les listes brutes par date et les détails par match sont mis en cache dans
  ~/.cache/fotmob-matches/YYYYMMDD.json
  ~/.cache/fotmob-matches/details/<id>.json

Le xG de FotMob est son propre modèle. On ne l'additionne jamais à celui de
Football-Data : chaque match porte sa provenance (`xgSource`).
"""
import datetime as dt
import difflib
import json
import os
import re
import sys
import tempfile
import time
import unicodedata
import urllib.request
from pathlib import Path

HOME = Path.home()
CACHE = HOME / ".cache"
OUT = CACHE / "fotmob-xg.json"
MATCHES = CACHE / "fotmob-matches"
DETAILS = MATCHES / "details"
PRED = CACHE / "prematch-predictions.json"
GAMES = CACHE / "espn-games.json"
EXTRA = CACHE / "espn-extra.json"
REQUEST = CACHE / "apres-match-request.json"

BASE = "https://www.fotmob.com/api/data"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120 Safari/537.36")
TIMEOUT = 12
KICKOFF_TOLERANCE = 3 * 3600
MIN_SCORE = 1.55
MIN_MARGIN = 0.30
NEGATIVE_RETRY_RECENT = 30 * 60
NEGATIVE_RETRY_OLD = 6 * 3600

ALIASES = {
    "c palace": ["crystal palace"],
    "palace": ["crystal palace"],
    "psg": ["paris saint germain", "paris sg", "paris"],
    "lyon": ["olympique lyonnais", "olympique lyon", "ol"],
    "marseille": ["olympique marseille", "olympique de marseille", "om"],
    "lille": ["losc", "lille osc"],
    "monaco": ["as monaco"],
    "rennes": ["stade rennais"],
    "strasbourg": ["rc strasbourg"],
    "saint etienne": ["st etienne", "asse"],
    "turkiye": ["turkey"],
    "as roma": ["roma"],
    "inter": ["internazionale", "inter milan"],
    "milan": ["ac milan"],
    "bayern": ["bayern munich", "bayern munchen", "fc bayern"],
    "dortmund": ["borussia dortmund", "bvb"],
    "gladbach": ["borussia monchengladbach", "m gladbach"],
    "frankfurt": ["eintracht frankfurt", "eintracht"],
    "leverkusen": ["bayer leverkusen"],
    "leipzig": ["rb leipzig", "rasenballsport leipzig"],
    "man utd": ["manchester united", "man united"],
    "man city": ["manchester city"],
    "newcastle": ["newcastle united", "newcastle utd"],
    "spurs": ["tottenham", "tottenham hotspur"],
    "wolves": ["wolverhampton", "wolverhampton wanderers"],
    "brighton": ["brighton and hove albion", "brighton hove albion"],
    "nottm forest": ["nottingham forest", "nott m forest"],
    "sheffield utd": ["sheffield united"],
    "west ham": ["west ham united"],
    "atletico": ["atletico madrid", "atletico de madrid"],
    "athletic": ["athletic bilbao", "athletic club"],
    "sociedad": ["real sociedad"],
    "betis": ["real betis"],
    "celta": ["celta vigo"],
    "sp gijon": ["sporting gijon", "sporting de gijon"],
    "le havre": ["le havre ac", "havre"],
}


_BUDGET = {"deadline": None}


def set_budget(seconds=10.0):
    """Borne le temps total passé sur le réseau dans un même processus.

    Les commandes du widget (`list`, `calibrate`) appellent `ensure` pour
    plusieurs matchs ; au-delà du budget on se contente du cache.
    """
    _BUDGET["deadline"] = time.time() + float(seconds)


def _over_budget():
    deadline = _BUDGET["deadline"]
    return deadline is not None and time.time() > deadline


def _load(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def _dump(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix="." + path.name + ".", suffix=".tmp", dir=str(path.parent))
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


def _fetch(url):
    req = urllib.request.Request(url, headers={
        "User-Agent": UA,
        "Accept": "application/json, text/plain, */*",
        "Referer": "https://www.fotmob.com/",
    })
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
        return json.load(r)


def _fold(s):
    s = unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode()
    s = s.lower()
    s = re.sub(r"[^a-z0-9 ]", " ", s)
    s = re.sub(r"\b(fc|cf|ac|afc|sc|club|football|the|de|of)\b", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _variants(name):
    n = _fold(name)
    out = {n} if n else set()
    for alias, names in ALIASES.items():
        folded = {_fold(x) for x in names}
        if n == alias or n in folded:
            out.add(alias)
            out.update(folded)
    return out


def team_score(a, b):
    va, vb = _variants(a), _variants(b)
    best = 0.0
    for x in va:
        for y in vb:
            if not x or not y:
                continue
            if x == y:
                s = 1.0
            else:
                ratio = difflib.SequenceMatcher(None, x, y).ratio()
                tx, ty = set(x.split()), set(y.split())
                union = len(tx | ty)
                jac = len(tx & ty) / union if union else 0.0
                sub = 1.0 if (tx and ty and (tx <= ty or ty <= tx)) else 0.0
                s = max(ratio, jac * 0.9, sub * 0.85)
            best = max(best, s)
    return best


def _utc_date(ts):
    return dt.datetime.fromtimestamp(float(ts), dt.timezone.utc).date()


def _matches_ttl(day):
    age = (dt.datetime.now(dt.timezone.utc).date() - day).days
    if age <= 0:
        return 30 * 60
    if age <= 2:
        return 3 * 3600
    if age <= 14:
        return 12 * 3600
    return 30 * 86400


def _matches_for(day, force=False):
    path = MATCHES / (day.strftime("%Y%m%d") + ".json")
    try:
        fresh = (dt.datetime.now().timestamp() - path.stat().st_mtime) < _matches_ttl(day)
    except Exception:
        fresh = False
    if not force and fresh:
        data = _load(path, None)
        if isinstance(data, dict):
            return data
    try:
        data = _fetch(BASE + "/matches?date=" + day.strftime("%Y%m%d"))
    except Exception:
        return _load(path, {}) or {}
    if isinstance(data, dict):
        _dump(path, data)
        return data
    return {}


def _detail(fm_id, force=False):
    path = DETAILS / (str(fm_id) + ".json")
    try:
        fresh = (dt.datetime.now().timestamp() - path.stat().st_mtime) < 6 * 3600
    except Exception:
        fresh = False
    if not force and fresh:
        data = _load(path, None)
        if isinstance(data, dict):
            return data
    try:
        data = _fetch(BASE + "/matchDetails?matchId=" + str(fm_id))
    except Exception:
        return _load(path, {}) or {}
    if isinstance(data, dict):
        _dump(path, data)
        return data
    return {}


def extract_xg(detail):
    out = {}
    groups = (((detail.get("content") or {}).get("stats") or {})
              .get("Periods") or {}).get("All", {}).get("stats") or []
    for grp in groups:
        for s in grp.get("stats") or []:
            key = s.get("key")
            raw = s.get("rawStats") or []
            if len(raw) < 2 or not raw[0] or not raw[1]:
                continue
            if key == "expected_goals":
                h, a = raw[0].get("value"), raw[1].get("value")
                if h is not None and a is not None:
                    out.setdefault("xgH", float(h))
                    out.setdefault("xgA", float(a))
            elif key in ("expected_goals_on_target", "expected_goals_on_target_variant"):
                h, a = raw[0].get("value"), raw[1].get("value")
                if h is not None and a is not None:
                    out.setdefault("xgotH", float(h))
                    out.setdefault("xgotA", float(a))
    return out


def _snap_names(snap):
    home = snap.get("home") or {}
    away = snap.get("away") or {}
    return (home.get("name") or home.get("abbr") or "",
            away.get("name") or away.get("abbr") or "")


def resolve(snap, force=False):
    at = float(snap.get("at") or 0)
    if not at:
        return None
    day = _utc_date(at)
    hname, aname = _snap_names(snap)
    candidates = []
    for dd in (day - dt.timedelta(days=1), day, day + dt.timedelta(days=1)):
        data = _matches_for(dd, force=force)
        for lg in data.get("leagues") or []:
            for m in lg.get("matches") or []:
                if not (m.get("status") or {}).get("finished"):
                    continue
                ts = m.get("timeTS")
                if not ts:
                    continue
                gap = abs(float(ts) / 1000.0 - at)
                if gap > KICKOFF_TOLERANCE:
                    continue
                hs = team_score(hname, (m.get("home") or {}).get("name") or "")
                as_ = team_score(aname, (m.get("away") or {}).get("name") or "")
                candidates.append((hs + as_, -gap, m, lg))
    if not candidates:
        return None
    candidates.sort(key=lambda c: (c[0], c[1]), reverse=True)
    best = candidates[0]
    if best[0] < MIN_SCORE:
        return None
    if len(candidates) > 1 and best[0] - candidates[1][0] < MIN_MARGIN:
        return None
    return best[2], best[3]


def _entry_from_match(snap, m, lg):
    at = float(snap.get("at") or 0)
    fm_id = m.get("id")
    detail = _detail(fm_id)
    xg = extract_xg(detail)
    home = m.get("home") or {}
    away = m.get("away") or {}
    return {
        "id": snap.get("id"),
        "fmId": fm_id,
        "league": lg.get("name") or lg.get("ccode") or "",
        "date": _utc_date(at).isoformat(),
        "at": int(at),
        "home": home.get("name"),
        "away": away.get("name"),
        "scoreH": home.get("score"),
        "scoreA": away.get("score"),
        "xgH": xg.get("xgH"),
        "xgA": xg.get("xgA"),
        "xgotH": xg.get("xgotH"),
        "xgotA": xg.get("xgotA"),
        "source": "fotmob",
        "state": "post" if (m.get("status") or {}).get("finished") else "live",
        "fetchedAt": int(dt.datetime.now(dt.timezone.utc).timestamp()),
    }


def _cache():
    data = _load(OUT, None)
    if not isinstance(data, dict):
        data = {}
    if not isinstance(data.get("matches"), dict):
        data["matches"] = {}
    return data


def _negative_retry(snap):
    at = float(snap.get("at") or 0)
    age = dt.datetime.now(dt.timezone.utc).timestamp() - at
    return NEGATIVE_RETRY_RECENT if age < 86400 else NEGATIVE_RETRY_OLD


def ensure(snap, force=False, fetch=True):
    """Renvoie l'entrée xG d'un match, en la calculant si besoin.

    Ne lève jamais : une panne réseau laisse simplement le xG absent.
    """
    if not isinstance(snap, dict) or not snap.get("id"):
        return None
    data = _cache()
    key = str(snap["id"])
    cached = data["matches"].get(key)
    if cached and not force:
        if cached.get("xgH") is not None and cached.get("xgA") is not None:
            return cached
        tried = int(cached.get("triedAt") or 0)
        if tried and (dt.datetime.now(dt.timezone.utc).timestamp() - tried) < _negative_retry(snap):
            return cached
    if not fetch or _over_budget():
        return cached
    try:
        found = resolve(snap, force=force)
    except Exception:
        found = None
    if not found:
        entry = cached or {"id": key, "source": "fotmob", "state": "missing"}
        entry["triedAt"] = int(dt.datetime.now(dt.timezone.utc).timestamp())
        data["matches"][key] = entry
        data["updated"] = entry["triedAt"]
        _dump(OUT, data)
        return entry
    m, lg = found
    entry = _entry_from_match(snap, m, lg)
    data["matches"][key] = entry
    data["updated"] = entry["fetchedAt"]
    _dump(OUT, data)
    return entry


def _snapshots():
    """Matchs utiles au xG après-match : pronostics enregistrés + match demandé.

    On ne parcourt pas tout l'historique ESPN : chaque détail FotMob coûte une
    requête, et le xG n'est affiché que pour les matchs prédits ou ouverts dans
    l'après-match.
    """
    snaps = {}
    db = _load(PRED, {})
    if isinstance(db, dict):
        for v in db.values():
            if isinstance(v, dict) and v.get("id"):
                snaps[str(v["id"])] = v
    req = _load(REQUEST, None)
    if isinstance(req, dict) and req.get("id"):
        snaps.setdefault(str(req["id"]), req)
    now = dt.datetime.now(dt.timezone.utc).timestamp()
    return {k: v for k, v in snaps.items() if float(v.get("at") or 0) <= now + 6 * 3600}


def sync(force=False):
    ok = 0
    found = 0
    for key, snap in _snapshots().items():
        entry = ensure(snap, force=force, fetch=True)
        ok += 1
        if entry and entry.get("xgH") is not None and entry.get("xgA") is not None:
            found += 1
    data = _cache()
    data["updated"] = int(dt.datetime.now(dt.timezone.utc).timestamp())
    data["source"] = "fotmob"
    _dump(OUT, data)
    return {"matches": ok, "xg": found, "cached": len(data["matches"])}


def main(argv):
    cmd = argv[1] if len(argv) > 1 else "sync"
    force = "--force" in argv
    if cmd == "sync":
        print(json.dumps(sync(force=force), ensure_ascii=False))
        return 0
    if cmd == "get":
        if len(argv) < 3:
            return 2
        key = argv[2]
        data = _cache()
        entry = data["matches"].get(key)
        if entry is None:
            db = _load(PRED, {})
            snap = db.get(key) if isinstance(db, dict) else None
            if snap is None:
                req = _load(REQUEST, None)
                snap = req if isinstance(req, dict) and req.get("id") == key else None
            if snap is not None:
                entry = ensure(snap, force=force)
        print(json.dumps(entry, ensure_ascii=False))
        return 0
    if cmd == "list":
        print(json.dumps(_cache(), ensure_ascii=False))
        return 0
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
