#!/usr/bin/env python3
"""Shared ESPN importer for the My Matches widget.

One cache of raw REST responses is shared by every widget view.  Views are
derived locally (games, season, extra, bracket, upcoming, history, tables,
teams, schedules, live, odds) so the same scoreboard month is never downloaded
twice for different views or favourites.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import contextlib
import datetime as dt
import fcntl
import hashlib
import json
import os
import random
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import zlib
from pathlib import Path

HOME = Path(os.path.expanduser("~"))
CACHE = HOME / ".cache"
RAW = CACHE / "football-raw"
LOCKS = CACHE / ".locks"
LOGOS = CACHE / "espn-logos"
SOCCER_LOGOS = LOGOS / "soccer"
BANNER_LOGOS = LOGOS / "banner"
ODDS = CACHE / "espn-odds"
HEALTH_PATH = CACHE / "football-health.json"
CIRCUIT_PATH = CACHE / "football-circuit.json"
CACHE_VERSION = 1
MAX_BYTES = 2 * 1024 * 1024
HTTP_TIMEOUT = 25
SITE = "https://site.api.espn.com/apis/site/v2/sports/soccer"
CORE = "https://site.api.espn.com/apis/v2/sports/soccer"
CDN = "https://a.espncdn.com/combiner/i?img=/i/teamlogos"
NATIONAL_LEAGUES = {"uefa.nations", "fifa.worldq.uefa", "fifa.friendly"}
UEFA_CUPS = {"uefa.champions", "uefa.europa", "uefa.europa.conf"}
TOP_LEAGUES = {"eng.1", "esp.1", "ger.1", "ita.1", "uefa.champions", "uefa.europa", "uefa.europa.conf"}
RR_LEAGUES = {"fra.1", "fra.2", "fra.coupe_de_france", "eng.fa", "eng.league_cup",
              "esp.copa_del_rey", "ger.dfb_pokal", "ita.coppa_italia", "eng.1",
              "esp.1", "ger.1", "ita.1"} | UEFA_CUPS

TAG_BY_LEAGUE = {
    "fra.1": "L1", "fra.2": "L2", "fra.coupe_de_france": "CDF", "eng.fa": "FA",
    "eng.league_cup": "LC", "esp.copa_del_rey": "CDR", "ger.dfb_pokal": "DFB",
    "ita.coppa_italia": "CI", "ned.1": "NED", "por.1": "POR", "tur.1": "TUR",
    "bel.1": "BEL", "sco.1": "SCO", "gre.1": "GRE", "sui.1": "SUI",
    "aut.1": "AUT", "den.1": "DEN", "nor.1": "NOR", "swe.1": "SWE",
    "rou.1": "ROU", "cze.1": "CZE", "isr.1": "ISR", "cyp.1": "CYP",
    "uefa.europa": "EUR", "uefa.europa.conf": "CONF", "uefa.champions": "C1",
    "uefa.nations": "NAT", "fifa.worldq.uefa": "QCM", "fifa.friendly": "AMI",
    "eng.1": "ENG", "esp.1": "ESP", "ger.1": "GER", "ita.1": "ITA",
}

ALL_LEAGUES = [
    "fra.1", "fra.2", "fra.coupe_de_france", "eng.fa", "eng.league_cup",
    "esp.copa_del_rey", "ger.dfb_pokal", "ita.coppa_italia", "ned.1", "por.1",
    "tur.1", "bel.1", "sco.1", "gre.1", "sui.1", "aut.1", "den.1", "nor.1",
    "swe.1", "rou.1", "cze.1", "isr.1", "cyp.1", "eng.1", "esp.1", "ger.1",
    "ita.1", "uefa.champions", "uefa.europa", "uefa.europa.conf",
    "uefa.nations", "fifa.worldq.uefa", "fifa.friendly",
]
DEFAULT_CLUBS = (
    "fra.1 fra.2 fra.coupe_de_france eng.fa eng.league_cup esp.copa_del_rey "
    "ger.dfb_pokal ita.coppa_italia ned.1 por.1 tur.1 bel.1 sco.1 gre.1 sui.1 "
    "aut.1 den.1 nor.1 swe.1 rou.1 cze.1 isr.1 cyp.1 uefa.europa uefa.europa.conf "
    "eng.1 esp.1 ger.1 ita.1 uefa.champions"
).split()
DEFAULT_NATS = "uefa.nations fifa.worldq.uefa fifa.friendly".split()
EXTRA_BASE = [
    "fra.1", "fra.2", "uefa.europa", "uefa.europa.conf", "uefa.nations",
    "fifa.worldq.uefa", "fifa.friendly", "eng.1", "esp.1", "ger.1", "ita.1",
    "uefa.champions", "fra.coupe_de_france", "eng.fa", "eng.league_cup",
    "esp.copa_del_rey", "ger.dfb_pokal", "ita.coppa_italia",
]
HIST_BASE = [
    "fra.1", "fra.2", "fra.coupe_de_france", "eng.fa", "eng.league_cup",
    "esp.copa_del_rey", "ger.dfb_pokal", "ita.coppa_italia", "eng.1", "esp.1",
    "ger.1", "ita.1", "uefa.champions", "uefa.europa", "uefa.europa.conf",
]
TEAMS_LEAGUES = ALL_LEAGUES


class FetchError(RuntimeError):
    pass


def now_ts() -> int:
    return int(time.time())


def clean_league(value: str) -> str:
    return value if re.fullmatch(r"[a-z0-9._-]+", value or "") else ""


def split_arg(value: str | None) -> list[str]:
    if not value:
        return []
    return [x.strip() for x in value.split(",") if x.strip()]


def fresh_meta(meta: dict, ttl: int | float) -> bool:
    if not isinstance(meta, dict) or meta.get("v") != CACHE_VERSION:
        return False
    exp = meta.get("exp")
    if exp is None:
        return False
    return float(exp) > time.time()


def age_meta(meta: dict) -> float:
    try:
        return max(0.0, time.time() - float(meta.get("at") or 0))
    except Exception:
        return 1e12


@contextlib.contextmanager
def key_lock(key: str):
    LOCKS.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256(key.encode("utf-8", "replace")).hexdigest()[:2]
    path = LOCKS / f"{digest}.lock"
    fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)


def read_json(path: Path, default=None):
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return default


def write_bytes_atomic(path: Path, data: bytes):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".write-", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.replace(tmp, path)
    finally:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass


def write_json_atomic(path: Path, obj):
    write_bytes_atomic(path, json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


def meta_path(path: Path) -> Path:
    return path.with_name(path.name + ".meta")


def read_meta(path: Path) -> dict:
    data = read_json(meta_path(path), {})
    return data if isinstance(data, dict) else {}


def write_meta(path: Path, ttl: int | float, **extra):
    now = now_ts()
    meta = {"v": CACHE_VERSION, "at": now, "ttl": int(ttl), "exp": int(now + ttl)}
    meta.update({k: v for k, v in extra.items() if v is not None})
    write_json_atomic(meta_path(path), meta)


def touch_meta(path: Path, ttl: int | float, **extra):
    meta = read_meta(path)
    now = now_ts()
    meta.update({"v": CACHE_VERSION, "at": now, "ttl": int(ttl), "exp": int(now + ttl)})
    meta.update({k: v for k, v in extra.items() if v is not None})
    write_json_atomic(meta_path(path), meta)


def load_output(name: str, expected_type=None, sig: str | None = None):
    path = CACHE / name
    data = read_json(path)
    if data is None:
        return None
    if expected_type is not None and not isinstance(data, expected_type):
        return None
    meta = read_meta(path)
    if sig is not None and meta.get("sig") != sig:
        return None
    return data, meta


def write_output(name: str, obj, ttl: int, sig: str | None = None):
    path = CACHE / name
    write_json_atomic(path, obj)
    write_meta(path, ttl, sig=sig)
    return path


def record_health(source: str, *, ok: bool, fallback: bool = False, stale: bool = False,
                  error: str | None = None, essential: bool = True, detail: str | None = None):
    with key_lock("health"):
        data = read_json(HEALTH_PATH, {})
        if not isinstance(data, dict):
            data = {}
        old = data.get(source, {}) if isinstance(data.get(source), dict) else {}
        prev_ok = old.get("ok")
        rec = {
            "ok": bool(ok),
            "at": now_ts(),
            "fallback": bool(fallback),
            "stale": bool(stale),
            "essential": bool(essential),
            "error": (error or "")[:180] if not ok else None,
            "detail": detail,
            "transitions": int(old.get("transitions") or 0) + (1 if prev_ok is not None and prev_ok != bool(ok) else 0),
        }
        if fallback or stale:
            rec["lastFallbackAt"] = rec["at"]
        data[source] = rec
        write_json_atomic(HEALTH_PATH, data)


def _circuit_read():
    data = read_json(CIRCUIT_PATH, {})
    return data if isinstance(data, dict) else {}


def circuit_open(host: str) -> bool:
    rec = _circuit_read().get(host, {})
    if not isinstance(rec, dict):
        return False
    try:
        return float(rec.get("until") or 0) > time.time()
    except Exception:
        return False


def circuit_success(host: str):
    if host not in _circuit_read():
        return
    with key_lock("circuit"):
        data = _circuit_read()
        if host in data:
            data.pop(host, None)
            write_json_atomic(CIRCUIT_PATH, data)


def circuit_failure(host: str):
    with key_lock("circuit"):
        data = _circuit_read()
        rec = data.get(host, {}) if isinstance(data.get(host), dict) else {}
        failures = int(rec.get("failures") or 0) + 1
        new = {"failures": failures, "at": now_ts()}
        if failures >= 3:
            new["until"] = now_ts() + min(300, 15 * (2 ** (failures - 3)))
        data[host] = new
        write_json_atomic(CIRCUIT_PATH, data)


def parse_headers(raw: bytes) -> dict:
    text = raw.decode("latin-1", "ignore")
    out = {}
    for line in text.replace("\r\n", "\n").split("\n"):
        if ":" in line:
            k, v = line.split(":", 1)
            out[k.strip().lower()] = v.strip()
    return out


def curl_download(url: str, dest: Path, *, headers: dict | None = None, timeout: int = HTTP_TIMEOUT,
                  max_bytes: int = MAX_BYTES, return_headers: bool = False):
    dest.parent.mkdir(parents=True, exist_ok=True)
    body_fd, body_tmp = tempfile.mkstemp(prefix=".curl-", suffix=".tmp", dir="/tmp")
    os.close(body_fd)
    hdr_fd, hdr_tmp = tempfile.mkstemp(prefix=".hdr-", suffix=".tmp", dir="/tmp")
    os.close(hdr_fd)
    try:
        cmd = [
            "curl", "--proto", "=https", "--max-redirs", "0",
            "--max-filesize", str(max_bytes),
            "--connect-timeout", "8", "--max-time", str(timeout),
            "--compressed", "-fsS", "-D", hdr_tmp, "-o", body_tmp,
            "-w", "%{http_code}",
        ]
        for k, v in (headers or {}).items():
            if v:
                cmd += ["-H", f"{k}: {v}"]
        cmd.append(url)
        proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout + 5)
        status_text = proc.stdout.decode("ascii", "ignore").strip()
        status = int(status_text[-3:]) if status_text[-3:].isdigit() else (200 if proc.returncode == 0 else 0)
        body = b""
        try:
            if os.path.exists(body_tmp) and os.path.getsize(body_tmp) <= max_bytes:
                body = Path(body_tmp).read_bytes()
        except OSError:
            body = b""
        hdr = {}
        try:
            hdr = parse_headers(Path(hdr_tmp).read_bytes())
        except OSError:
            pass
        if proc.returncode != 0:
            raise FetchError((proc.stderr.decode("utf-8", "replace").strip() or f"curl exit {proc.returncode}")[:160])
        if status and status >= 400:
            raise FetchError(f"http {status}")
        if return_headers:
            return body, status, hdr
        return body
    except subprocess.TimeoutExpired:
        raise FetchError("timeout")
    finally:
        for p in (body_tmp, hdr_tmp):
            try:
                os.unlink(p)
            except FileNotFoundError:
                pass


def raw_json(path_key: str, url: str, *, ttl: int = 900, immutable: bool = False,
             validator=None, retries: int = 1, timeout: int = HTTP_TIMEOUT,
             allow_stale: bool = True, max_bytes: int = MAX_BYTES):
    """Fetch JSON with conditional HTTP, atomic cache and offline fallback.

    Returns (obj, info).
    """
    path = RAW / (path_key + ".json")
    meta = read_meta(path)
    cached = read_json(path)
    valid_cached = cached is not None and (validator(cached) if validator else True)
    if valid_cached:
        if immutable or fresh_meta(meta, ttl):
            return cached, {"cached": True, "remote": False, "stale": False, "failed": False}
    host = re.sub(r"^https?://([^/]+).*$", r"\1", url)
    if valid_cached and circuit_open(host):
        return cached, {"cached": True, "remote": False, "stale": True, "failed": True, "error": "circuit open"}

    headers = {}
    if valid_cached:
        if meta.get("etag"):
            headers["If-None-Match"] = meta["etag"]
        if meta.get("last_modified"):
            headers["If-Modified-Since"] = meta["last_modified"]

    last_error = None
    attempts = max(0, int(retries)) + 1
    for attempt in range(attempts):
        try:
            body, status, hdr = curl_download(url, path, headers=headers, timeout=timeout,
                                              max_bytes=max_bytes, return_headers=True)
            if status == 304 and valid_cached:
                circuit_success(host)
                touch_meta(path, ttl, etag=hdr.get("etag") or meta.get("etag"),
                           last_modified=hdr.get("last-modified") or meta.get("last_modified"))
                return cached, {"cached": True, "remote": True, "stale": False, "failed": False}
            if not body:
                raise FetchError("empty response")
            if len(body) > max_bytes:
                raise FetchError("response too large")
            obj = json.loads(body.decode("utf-8"))
            if validator and not validator(obj):
                raise FetchError("unexpected JSON shape")
            with key_lock(path_key):
                write_bytes_atomic(path, body)
                write_meta(path, ttl, etag=hdr.get("etag"), last_modified=hdr.get("last-modified"))
            circuit_success(host)
            return obj, {"cached": False, "remote": True, "stale": False, "failed": False}
        except (FetchError, ValueError, UnicodeDecodeError, OSError) as exc:
            last_error = str(exc)
            if attempt + 1 < attempts:
                time.sleep(0.1 + random.random() * 0.2)
    circuit_failure(host)
    if valid_cached and allow_stale:
        return cached, {"cached": True, "remote": True, "stale": True, "failed": True, "error": last_error}
    raise FetchError(last_error or "fetch failed")


def parse_iso(value: str) -> int | None:
    if not value:
        return None
    text = str(value).strip()
    try:
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}Z", text):
            d = dt.datetime.strptime(text, "%Y-%m-%dT%H:%MZ").replace(tzinfo=dt.timezone.utc)
        else:
            d = dt.datetime.fromisoformat(text.replace("Z", "+00:00"))
            if d.tzinfo is None:
                d = d.replace(tzinfo=dt.timezone.utc)
        return int(d.timestamp())
    except Exception:
        return None


def clean_logo_url(url: str, fallback_id: str = "", league: str = "", allow_fallback: bool = True) -> str:
    raw = re.sub(r".*/teamlogos/", "", str(url or ""), count=1)
    if re.fullmatch(r"(soccer|countries)/500/[a-z0-9]+\.png", raw):
        return raw.replace("/", "-")
    if league in NATIONAL_LEAGUES or not allow_fallback:
        return ""
    if re.fullmatch(r"[0-9]+", str(fallback_id or "")):
        return f"soccer-500-{fallback_id}.png"
    return ""


def team_obj(comp: dict) -> dict:
    team = comp.get("team") or {}
    abbr = str(team.get("abbreviation") or "")
    name = "Olympique Lyonnais" if abbr == "LYON" else str(
        team.get("shortDisplayName") or team.get("displayName") or team.get("name") or abbr)
    return {
        "abbr": abbr,
        "name": name,
        "score": comp.get("score"),
        "winner": bool(comp.get("winner", False)),
        "logo": clean_logo_url(team.get("logo") or "", team.get("id") or "", "", allow_fallback=False),
    }


def dec_odds(value):
    if value is None:
        return None
    try:
        text = str(value)
        if text.startswith("+"):
            text = text[1:]
        n = float(text)
        if n == 0:
            return None
        return round(1 + n / 100, 4) if n > 0 else round(1 + 100 / (0 - n), 4)
    except Exception:
        return None


def parse_odds(comp: dict):
    odds_list = [o for o in (comp.get("odds") or []) if isinstance(o, dict) and o.get("moneyline") is not None]
    if not odds_list:
        return None
    o = odds_list[0]

    def get(path, default=None):
        cur = o
        for part in path.split("."):
            if not isinstance(cur, dict):
                return default
            cur = cur.get(part)
            if cur is None:
                return default
        return cur

    home_ml = o.get("moneyline", {}).get("home", {}) if isinstance(o.get("moneyline"), dict) else {}
    draw_ml = o.get("moneyline", {}).get("draw", {}) if isinstance(o.get("moneyline"), dict) else {}
    away_ml = o.get("moneyline", {}).get("away", {}) if isinstance(o.get("moneyline"), dict) else {}

    def ml(side, legacy):
        close = side.get("close", {}).get("odds") if isinstance(side, dict) else None
        open_ = side.get("open", {}).get("odds") if isinstance(side, dict) else None
        return close if close is not None else (open_ if open_ is not None else legacy)

    h = ml(home_ml, o.get("homeTeamOdds", {}).get("moneyLine") if isinstance(o.get("homeTeamOdds"), dict) else None)
    d = ml(draw_ml, o.get("drawOdds", {}).get("moneyLine") if isinstance(o.get("drawOdds"), dict) else None)
    a = ml(away_ml, o.get("awayTeamOdds", {}).get("moneyLine") if isinstance(o.get("awayTeamOdds"), dict) else None)
    ho = home_ml.get("open", {}).get("odds") if isinstance(home_ml, dict) else None
    do = draw_ml.get("open", {}).get("odds") if isinstance(draw_ml, dict) else None
    ao = away_ml.get("open", {}).get("odds") if isinstance(away_ml, dict) else None
    total = o.get("total") if isinstance(o.get("total"), dict) else {}
    over = total.get("over", {}) if isinstance(total.get("over"), dict) else {}
    under = total.get("under", {}) if isinstance(total.get("under"), dict) else {}
    spread = o.get("pointSpread") if isinstance(o.get("pointSpread"), dict) else {}
    sh = spread.get("home", {}) if isinstance(spread.get("home"), dict) else {}
    sa = spread.get("away", {}) if isinstance(spread.get("away"), dict) else {}

    def line_num(value):
        if value is None:
            return None
        text = re.sub(r"^[ou]", "", str(value), flags=re.I).strip()
        try:
            return float(text)
        except Exception:
            return None

    return {
        "h": dec_odds(h), "d": dec_odds(d), "a": dec_odds(a),
        "ho": dec_odds(ho), "do": dec_odds(do), "ao": dec_odds(ao),
        "tot": line_num(over.get("close", {}).get("line") if isinstance(over.get("close"), dict) else None),
        "tov": dec_odds(over.get("close", {}).get("odds") if isinstance(over.get("close"), dict) else None),
        "tun": line_num(under.get("close", {}).get("line") if isinstance(under.get("close"), dict) else None),
        "tuv": dec_odds(under.get("close", {}).get("odds") if isinstance(under.get("close"), dict) else None),
        "sph": line_num(sh.get("close", {}).get("line") if isinstance(sh.get("close"), dict) else None),
        "sphv": dec_odds(sh.get("close", {}).get("odds") if isinstance(sh.get("close"), dict) else None),
        "spa": line_num(sa.get("close", {}).get("line") if isinstance(sa.get("close"), dict) else None),
        "spav": dec_odds(sa.get("close", {}).get("odds") if isinstance(sa.get("close"), dict) else None),
    }


def normalize_event(event: dict, league: str, *, with_odds: bool = False,
                    with_month: str | None = None, with_agg: bool = False,
                    with_plays: bool = False) -> dict | None:
    comps = event.get("competitions") or []
    if not comps:
        return None
    comp = comps[0] or {}
    status = ((comp.get("status") or {}).get("type") or {})
    competitors = comp.get("competitors") or []
    home_c = next((c for c in competitors if c.get("homeAway") == "home"), None)
    away_c = next((c for c in competitors if c.get("homeAway") == "away"), None)
    if home_c is None or away_c is None:
        return None
    at = parse_iso(event.get("date") or "")
    raw_id = str(event.get("id") or "")
    out = {
        "id": f"{league}:{raw_id}",
        "league": league,
        "tag": TAG_BY_LEAGUE.get(league, league),
        "stage": str((event.get("season") or {}).get("slug") or ""),
        "at": at,
        "state": str(status.get("state") or ""),
        "detail": str(status.get("shortDetail") or ""),
        "squads": [str((c.get("team") or {}).get("abbreviation") or "") for c in competitors],
        "tids": [str((c.get("team") or {}).get("id") or "") for c in competitors],
        "teams": [dict({"side": c.get("homeAway")}, **team_obj(c)) for c in competitors],
        "home": team_obj(home_c),
        "away": team_obj(away_c),
    }
    if with_month:
        out["month"] = with_month
    if with_odds:
        out["odds"] = parse_odds(comp)
    if with_agg:
        series = comp.get("series") if isinstance(comp.get("series"), dict) else {}
        series_comps = series.get("competitors") or []
        hm = {str(x.get("id")): x.get("aggregateScore") for x in series_comps if isinstance(x, dict)}
        hid = str((home_c.get("team") or {}).get("id") or "")
        aid = str((away_c.get("team") or {}).get("id") or "")
        out["aggH"] = hm.get(hid)
        out["aggA"] = hm.get(aid)
        out["aggDone"] = bool(series.get("completed", False))
    if with_plays:
        plays = []
        for d in (comp.get("details") or []):
            typ = d.get("type") if isinstance(d.get("type"), dict) else {}
            athletes = d.get("athletesInvolved") or []
            plays.append({
                "t": str(typ.get("text") or ""),
                "m": str(((d.get("clock") or {}).get("displayValue")) or ""),
                "team": str(d.get("team", {}).get("id") or "") if isinstance(d.get("team"), dict) else "",
                "goal": bool(d.get("scoringPlay", False)),
                "red": bool(d.get("redCard", False)),
                "yellow": bool(d.get("yellowCard", False)),
                "pen": bool(d.get("penaltyKick", False)),
                "own": bool(d.get("ownGoal", False)),
                "who": athletes[0].get("shortName") if len(athletes) > 0 and isinstance(athletes[0], dict) else None,
                "assist": athletes[1].get("shortName") if len(athletes) > 1 and isinstance(athletes[1], dict) else None,
            })
        out["plays"] = plays
    return out


def scoreboard_validator(data):
    return isinstance(data, dict) and ("events" in data or "leagues" in data)


def month_ttl(month: str) -> tuple[int, bool]:
    cur = dt.datetime.now(dt.timezone.utc).strftime("%Y%m")
    if month < cur:
        return 1000000000, True
    if month == cur:
        return 900, False
    return 86400, False


def fetch_scoreboard(lg: str, month: str, *, url_day: str | None = None, live: bool = False,
                     ttl_override: int | None = None, attempts: int = 1):
    day = url_day or month
    url = f"{SITE}/{lg}/scoreboard?dates={day}"
    if live:
        key = f"live/{lg}/{day}"
        ttl, immutable = (ttl_override or 60), False
    else:
        key = f"scoreboard/{lg}/{month}"
        ttl, immutable = month_ttl(month)
        if ttl_override is not None:
            ttl = ttl_override
    return raw_json(key, url, ttl=ttl, immutable=immutable, validator=scoreboard_validator,
                    retries=attempts)


def collect_months(pairs: list[tuple[str, str]], attempts: int = 1, live: bool = False):
    """Fetch (league, month) pairs concurrently. Returns events list and stats."""
    events = []
    remote_ok = 0
    remote_fail = 0
    cached = 0
    stale = 0
    served = 0
    errors = []

    def one(pair):
        lg, month = pair
        try:
            data, info = fetch_scoreboard(lg, month, attempts=attempts, live=live)
            return lg, month, (data.get("events") or []) if isinstance(data, dict) else [], info, None
        except Exception as exc:
            return lg, month, [], {"remote": True, "failed": True, "stale": False, "cached": False}, str(exc)

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        for lg, month, evs, info, err in pool.map(one, pairs):
            if err:
                remote_fail += 1
                errors.append(f"{lg}/{month}:{err}")
                continue
            served += 1
            if info.get("remote"):
                if info.get("failed"):
                    remote_fail += 1
                    if info.get("stale"):
                        stale += 1
                else:
                    remote_ok += 1
            if info.get("cached"):
                cached += 1
            for ev in evs:
                events.append((lg, month, ev))
    return events, {"remote_ok": remote_ok, "remote_fail": remote_fail, "cached": cached,
                    "stale": stale, "served": served, "errors": errors}


def month_keys_offsets(offsets: list[int]) -> list[str]:
    now = dt.datetime.now(dt.timezone.utc)
    months = set()
    for off in offsets:
        d = now + dt.timedelta(days=off)
        months.add(d.strftime("%Y%m"))
    return sorted(months)


def season_months(now: dt.datetime | None = None) -> tuple[str, str, list[str]]:
    now = now or dt.datetime.now(dt.timezone.utc)
    y, m = now.year, now.month
    start = y if m >= 8 else y - 1
    end = start + 1
    months = [f"{start}{mm:02d}" for mm in range(8, 13)] + [f"{end}{mm:02d}" for mm in range(1, 8)]
    return str(start), str(end), months


def favorite_filter(event_or_item: dict, want: list[str], want_id: list[str], want_not_id: list[str]) -> bool:
    squads = set(str(x) for x in (event_or_item.get("squads") or []))
    tids = set(str(x) for x in (event_or_item.get("tids") or []))
    if want_id and tids.intersection(want_id):
        return True
    if want_not_id and squads.intersection(want_not_id):
        return True
    if not want_id and not want_not_id:
        return bool(squads.intersection(want))
    return False


def scoreboard_selection(want_lg: list[str]):
    if not want_lg:
        return list(DEFAULT_CLUBS), list(DEFAULT_NATS)
    clubs = []
    for lg in want_lg:
        if lg in NATIONAL_LEAGUES:
            continue
        if lg in ALL_LEAGUES:
            clubs.append(lg)
    for lg in ["uefa.champions", "uefa.europa", "uefa.europa.conf"]:
        if lg not in clubs:
            clubs.append(lg)
    clubs = [x for x in clubs if x and x not in NATIONAL_LEAGUES]
    for src, extras in (("fra.1", ["fra.coupe_de_france"]), ("fra.2", ["fra.coupe_de_france"]),
                        ("eng.1", ["eng.fa", "eng.league_cup"]), ("esp.1", ["esp.copa_del_rey"]),
                        ("ger.1", ["ger.dfb_pokal"]), ("ita.1", ["ita.coppa_italia"])):
        if src in want_lg:
            for ex in extras:
                if ex not in clubs:
                    clubs.append(ex)
    nats = []
    if any(x in NATIONAL_LEAGUES for x in want_lg):
        nats = list(DEFAULT_NATS)
    return list(dict.fromkeys(clubs)), list(dict.fromkeys(nats))


def output_cache_fresh(name: str, expected_type, sig: str | None, min_ttl: int = 30) -> tuple | None:
    loaded = load_output(name, expected_type, sig)
    if not loaded:
        return None
    data, meta = loaded
    if fresh_meta(meta, min_ttl):
        return data, meta
    return None


def write_sig(name: str, sig: str):
    p = CACHE / name
    write_bytes_atomic(p, sig.encode("ascii"))


def download_logo_file(name: str, *, width: int = 48, dest: Path | None = None) -> bool:
    if not name or not re.fullmatch(r"[a-z0-9._-]+\.png", name):
        return False
    dest = dest or SOCCER_LOGOS
    dest.mkdir(parents=True, exist_ok=True)
    target = dest / name
    lock_key = f"logo:{dest.name}:{name}"
    with key_lock(lock_key):
        if target.is_file() and target.stat().st_size > 0:
            return True
        rel = name
        if rel.startswith("soccer-500-"):
            rel = "soccer/500/" + rel[len("soccer-500-"):]
        elif rel.startswith("countries-500-"):
            rel = "countries/500/" + rel[len("countries-500-"):]
        else:
            rel = rel.replace("-", "/", 1)
        url = f"{CDN}/{rel}&w={width}&h={width}"
        tmp = dest / f".{name}.{os.getpid()}.tmp"
        try:
            try:
                body = curl_download(url, tmp, timeout=20, max_bytes=MAX_BYTES)
                if body:
                    write_bytes_atomic(target, body)
                    return True
            except Exception:
                pass
            if dest == BANNER_LOGOS and (SOCCER_LOGOS / name).is_file():
                shutil.copy2(SOCCER_LOGOS / name, target)
                return True
            return False
        finally:
            try:
                tmp.unlink()
            except FileNotFoundError:
                pass


def fetch_logos(names: set[str], *, width: int = 48):
    names = sorted({n for n in names if n})
    if not names:
        return
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(lambda n: download_logo_file(n, width=width, dest=SOCCER_LOGOS), names))


def clean_old_logos():
    stale_cutoff = time.time() - 900
    for folder in (SOCCER_LOGOS, BANNER_LOGOS):
        if not folder.is_dir():
            continue
        for pattern in (".*.lock", ".*.tmp"):
            for path in folder.glob(pattern):
                try:
                    if path.lstat().st_mtime >= stale_cutoff:
                        continue
                    if path.is_dir():
                        path.rmdir()
                    else:
                        path.unlink()
                except OSError:
                    pass
    if not SOCCER_LOGOS.exists():
        return
    cutoff = time.time() - 30 * 86400
    for p in SOCCER_LOGOS.glob("*.png"):
        try:
            if p.stat().st_mtime < cutoff and p.name != "empty.png":
                p.unlink()
        except OSError:
            pass
    empty = LOGOS / "empty.png"
    if not empty.exists():
        LOGOS.mkdir(parents=True, exist_ok=True)
        empty.write_bytes(bytes.fromhex(
            "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
            "0000000d4944415478da6364f8cf500f000386018111c6d54b0000000049454e44ae426082"))


def png_dimensions(path: Path) -> tuple[int, int]:
    try:
        with open(path, "rb") as fh:
            data = fh.read(24)
        if len(data) >= 24 and data[:8] == b"\x89PNG\r\n\x1a\n":
            return struct.unpack(">II", data[16:24])
    except OSError:
        pass
    return 0, 0


def _png_chunk(kind: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xffffffff)


def parse_png_rgba(path: Path):
    try:
        raw_file = path.read_bytes()
    except OSError:
        return None
    if not raw_file.startswith(b"\x89PNG\r\n\x1a\n"):
        return None
    pos = 8
    width = height = depth = ctype = interlace = 0
    idat = bytearray()
    while pos + 8 <= len(raw_file):
        length, kind = struct.unpack(">I4s", raw_file[pos:pos + 8])
        pos += 8
        chunk = raw_file[pos:pos + length]
        pos += length + 4
        if len(chunk) != length:
            return None
        if kind == b"IHDR" and length >= 13:
            width, height, depth, ctype, _comp, _filt, interlace = struct.unpack(">IIBBBBB", chunk[:13])
        elif kind == b"IDAT":
            idat.extend(chunk)
        elif kind == b"IEND":
            break
    if not (width == height and 16 <= width <= 256 and depth == 8 and ctype == 6 and interlace == 0):
        return None
    try:
        scan = zlib.decompress(bytes(idat))
    except Exception:
        return None
    stride = width * 4
    if len(scan) != height * (stride + 1):
        return None
    out = bytearray()
    prev = bytearray(stride)
    for row in range(height):
        off = row * (stride + 1)
        filt = scan[off]
        line = bytearray(scan[off + 1:off + 1 + stride])
        if filt == 1:
            for i in range(4, stride):
                line[i] = (line[i] + line[i - 4]) & 255
        elif filt == 2:
            for i in range(stride):
                line[i] = (line[i] + prev[i]) & 255
        elif filt == 3:
            for i in range(stride):
                a = line[i - 4] if i >= 4 else 0
                line[i] = (line[i] + ((a + prev[i]) >> 1)) & 255
        elif filt == 4:
            for i in range(stride):
                a = line[i - 4] if i >= 4 else 0
                b = prev[i]
                c = prev[i - 4] if i >= 4 else 0
                p0 = a + b - c
                pa, pb, pc = abs(p0 - a), abs(p0 - b), abs(p0 - c)
                pr = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
                line[i] = (line[i] + pr) & 255
        elif filt != 0:
            return None
        out.extend(line)
        prev = line
    return width, height, bytes(out)


def collect_used_logos() -> set[str]:
    used: set[str] = set()

    def walk(obj):
        if isinstance(obj, dict):
            logo = obj.get("logo")
            if isinstance(logo, str) and logo.endswith(".png"):
                used.add(logo)
            for value in obj.values():
                walk(value)
        elif isinstance(obj, list):
            for value in obj:
                walk(value)

    for name in ("espn-games.json", "espn-extra-base.json", "espn-nextup.json", "espn-standings.json"):
        loaded = load_output(name, list, None)
        if loaded:
            walk(loaded[0])
    return used


def rebuild_sprite(force: bool = False) -> bool:
    used = collect_used_logos()
    countries = sorted(n for n in used if n.startswith("countries-500-"))
    if countries:
        stale_nat = False
        for name in countries:
            sw, sh = png_dimensions(SOCCER_LOGOS / name)
            bw, bh = png_dimensions(BANNER_LOGOS / name)
            if sw != 128 or sh != 128 or bw != 256 or bh != 256:
                stale_nat = True
                break
        if stale_nat:
            script = HOME / ".config/omalauncher/widgets/nat-crests.sh"
            if script.is_file() and shutil.which("magick"):
                try:
                    subprocess.run(["sh", str(script)], input="\n".join(countries).encode(), stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL, timeout=35, check=False)
                except Exception:
                    pass
    files = []
    for path in sorted(SOCCER_LOGOS.glob("*.png")):
        if not used or path.name not in used:
            continue
        try:
            st = path.stat()
        except OSError:
            continue
        files.append((path, st.st_size, st.st_mtime_ns))
    sig = hashlib.sha256("\n".join(f"{p.name} {size} {mtime}" for p, size, mtime in files).encode()).hexdigest()
    sig_path = SOCCER_LOGOS / ".sprite.sig"
    png_path = LOGOS / "sprite.png"
    json_path = LOGOS / "sprite.json"
    try:
        if not force and sig == sig_path.read_text() and png_path.stat().st_size > 0 and json_path.stat().st_size > 0:
            return True
    except OSError:
        pass
    cell = 44
    names = []
    tiles = []
    for path, _size, _mtime in files:
        parsed = parse_png_rgba(path)
        if not parsed:
            continue
        src, _h, rgba = parsed
        if src < cell:
            continue
        if src == cell:
            tile = rgba
        else:
            row_bytes = src * 4
            tile_buf = bytearray()
            for y in range(cell):
                sy = (y * src) // cell
                base = sy * row_bytes
                for x in range(cell):
                    sx = (x * src) // cell
                    tile_buf.extend(rgba[base + sx * 4:base + sx * 4 + 4])
            tile = bytes(tile_buf)
        names.append(path.name)
        tiles.append(tile)
    if not tiles:
        return False
    cols = 16
    rows = (len(tiles) + cols - 1) // cols
    width, height = cols * cell, rows * cell
    blank = b"\x00" * (cell * 4)
    raw = bytearray()
    for y in range(height):
        raw.append(0)
        gr, lr = divmod(y, cell)
        for gc in range(cols):
            idx = gr * cols + gc
            if idx < len(tiles):
                start = lr * cell * 4
                raw.extend(tiles[idx][start:start + cell * 4])
            else:
                raw.extend(blank)
    png = b"\x89PNG\r\n\x1a\n" + _png_chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
    png += _png_chunk(b"IDAT", zlib.compress(bytes(raw))) + _png_chunk(b"IEND", b"")
    index = {name: i for i, name in enumerate(names)}
    meta = json.dumps({"cell": cell, "cols": cols, "w": width, "h": height, "idx": index}, ensure_ascii=False, separators=(",", ":")).encode()
    try:
        write_bytes_atomic(png_path, png)
        write_bytes_atomic(json_path, meta)
    except Exception:
        return False
    try:
        write_bytes_atomic(sig_path, sig.encode("ascii"))
    except Exception:
        return False
    return True


def cmd_games(args):
    want = split_arg(args.want)
    want_id = split_arg(args.want_id)
    want_not = split_arg(args.want_not_id)
    want_lg = split_arg(args.want_lg)
    if not want and not want_id:
        print("[]")
        return 0
    sig = hashlib.sha256(("|".join([",".join(want), ",".join(want_id), ",".join(want_not), ",".join(want_lg)])).encode()).hexdigest()
    cached_out = output_cache_fresh("espn-games.json", list, sig)
    if cached_out:
        data, _ = cached_out
        record_health("games", ok=True, fallback=False, detail="cache")
        print(json.dumps(data, ensure_ascii=False, separators=(",", ":")))
        return 0
    clubs, nats = scoreboard_selection(want_lg)
    leagues = clubs + nats
    months = month_keys_offsets([-4, 0, 30, 60, 90])
    pairs = [(lg, m) for lg in leagues for m in months]
    raw_events, stats = collect_months(pairs)
    fresh = {}
    for lg, month, ev in raw_events:
        item = normalize_event(ev, lg, with_odds=True)
        if item and favorite_filter(item, want, want_id, want_not):
            fresh[item["id"]] = item
    fresh_list = sorted(fresh.values(), key=lambda x: (x.get("at") or 0, x["id"]))
    now = now_ts()
    if stats["served"] == 0:
        record_health("games", ok=False, error=";" .join(stats["errors"][:2]) or "no data")
        return 1
    old_loaded = load_output("espn-games.json", list, sig)
    old_list = old_loaded[0] if old_loaded else []
    merged = dict(fresh)
    for item in old_list:
        if not isinstance(item, dict) or not item.get("id"):
            continue
        at = item.get("at") or 0
        state = item.get("state")
        if at > now - 604800 and state != "in" and (state != "pre" or at > now - 10800):
            merged.setdefault(item["id"], item)
    out = sorted(merged.values(), key=lambda x: (x.get("at") or 0, x.get("id", "")))
    if not out:
        record_health("games", ok=False, error=";" .join(stats["errors"][:2]) or "no data")
        return 1
    fallback = bool(stats["remote_fail"] and not stats["remote_ok"])
    if stats["remote_fail"] and not stats["remote_ok"] and stats["stale"] and old_loaded and old_list:
        out = old_list
    else:
        write_output("espn-games.json", out, 604800, sig=sig)
        write_sig("espn-games.sig", sig)
    # live index
    idx = []
    seen = set()
    for g in out:
        state = g.get("state")
        at = g.get("at") or 0
        if state == "in" or (state == "pre" and now - 10800 <= at <= now + 10800):
            key = (g.get("league"), int(at // 86400))
            if key not in seen:
                seen.add(key)
                idx.append({"league": g.get("league"), "at": at, "state": state})
    write_json_atomic(CACHE / "espn-live-index.json", idx)
    fetch_logos({g.get("home", {}).get("logo", "") for g in out} | {g.get("away", {}).get("logo", "") for g in out})
    clean_old_logos()
    try:
        rebuild_sprite()
    except Exception:
        pass
    record_health("games", ok=True, fallback=fallback, stale=stats["stale"] > 0,
                  error=";" .join(stats["errors"][:2]) if stats["errors"] else None)
    print(json.dumps(out, ensure_ascii=False, separators=(",", ":")))
    return 0


def build_season(args):
    want = split_arg(args.want)
    want_id = split_arg(args.want_id)
    want_not = split_arg(args.want_not_id)
    want_lg = split_arg(args.want_lg)
    if not want and not want_id:
        return [], {"remote_ok": 0, "remote_fail": 0, "cached": 0, "stale": 0, "served": 0, "errors": []}
    sig = hashlib.sha256(("|".join([",".join(want_id), ",".join(want), ",".join(want_lg)])).encode()).hexdigest()
    cached_out = output_cache_fresh("espn-season.json", list, sig)
    if cached_out:
        return cached_out[0], {"cache_output": True, "remote_ok": 0}
    clubs, nats = scoreboard_selection(want_lg)
    start, end, months = season_months()
    cal_months = [f"{dt.datetime.now(dt.timezone.utc).year}{mm:02d}" for mm in range(1, 13)]
    pairs = []
    for lg in clubs + nats:
        ms = cal_months if lg in {"nor.1", "swe.1"} else months
        for m in ms:
            pairs.append((lg, m))
    raw_events, stats = collect_months(pairs)
    if stats["served"] == 0:
        raise FetchError(";".join(stats["errors"][:2]) or "no season data")
    fresh = {}
    keep = f"{start}08"
    cal_keep = f"{dt.datetime.now(dt.timezone.utc).year}01"
    now = now_ts()
    for lg, month, ev in raw_events:
        item = normalize_event(ev, lg, with_odds=True, with_month=month)
        if item and favorite_filter(item, want, want_id, want_not) and (month >= keep or (lg in {"nor.1", "swe.1"} and month >= cal_keep)):
            if item["state"] != "in":
                fresh[item["id"]] = item
    old_loaded = load_output("espn-season.json", list, sig)
    old_list = old_loaded[0] if old_loaded else []
    merged = dict(fresh)
    for item in old_list:
        if isinstance(item, dict) and item.get("id"):
            merged.setdefault(item["id"], item)
    out = sorted(merged.values(), key=lambda x: (x.get("at") or 0, x.get("id", "")))
    if not out:
        raise FetchError(";".join(stats["errors"][:2]) or "no season data")
    if stats.get("remote_fail") and not stats.get("remote_ok") and stats.get("stale") and old_loaded and old_list:
        out = old_list
    else:
        write_output("espn-season.json", out, 604800, sig=sig)
    fetch_logos({g.get("home", {}).get("logo", "") for g in out} | {g.get("away", {}).get("logo", "") for g in out})
    return out, stats


def cmd_season(args):
    try:
        out, stats = build_season(args)
    except FetchError as exc:
        record_health("seasonAll", ok=False, error=str(exc))
        return 1
    if stats.get("cache_output"):
        record_health("seasonAll", ok=True, detail="cache")
    else:
        record_health("seasonAll", ok=True, fallback=bool(stats.get("remote_fail")),
                      stale=bool(stats.get("stale")), error=";".join(stats.get("errors", [])[:2]) or None)
    print(json.dumps(out, ensure_ascii=False, separators=(",", ":")))
    return 0


def selected_tables(want_lg: list[str], want_id: list[str], want: list[str]) -> list[str]:
    tables_all = set(ALL_LEAGUES) - {"fra.coupe_de_france", "eng.fa", "eng.league_cup", "esp.copa_del_rey", "ger.dfb_pokal", "ita.coppa_italia"}
    if not want_lg:
        return ["eng.1", "esp.1", "ger.1", "ita.1", "fra.1", "uefa.champions", "uefa.europa", "uefa.europa.conf"]
    tables = ["eng.1", "esp.1", "ger.1", "ita.1", "fra.1", "uefa.champions", "uefa.europa", "uefa.europa.conf"]
    for l in want_lg:
        if l in tables_all and l not in tables:
            tables.append(l)
    return tables


def standing_group(lg: str, tag: str, group: dict, ends, want: list[str], want_id: list[str]):
    teams = []
    for entry in ((group.get("standings") or {}).get("entries") or []):
        stats = entry.get("stats")
        if stats is None:
            continue
        st = {}
        for s in stats:
            try:
                st[s.get("name")] = int(float(s.get("value", 0)))
            except Exception:
                pass
        team = entry.get("team") or {}
        abbr = str(team.get("abbreviation") or "")
        tid = str(team.get("id") or "")
        note = ((entry.get("note") or {}).get("description") or "")
        low = note.lower()
        if not low:
            zone = None
        elif "relegat" in low and "playoff" in low:
            zone = "orange"
        elif re.search(r"relegat|eliminat", low):
            zone = "red"
        elif re.search(r"champions league$|round of 16|qualifies for world cup$|qualifies for qfs|promotion$", low):
            zone = "green"
        else:
            zone = "blue"
        if "champions" in low and "qualifying" in low:
            zlabel = "prelim. C1"
        elif "champions" in low:
            zlabel = "C1"
        elif "round" in low and "16" in low:
            zlabel = "8es"
        elif "conference" in low:
            zlabel = "CONF"
        elif "europa" in low:
            zlabel = "C3"
        elif "qfs" in low:
            zlabel = "quarts"
        elif "promotion" in low and "playoff" in low:
            zlabel = "barr. montee"
        elif "promotion" in low:
            zlabel = "montee"
        elif "world" in low and "cup" in low and "playoff" in low:
            zlabel = "barr. CDM"
        elif "world" in low and "cup" in low:
            zlabel = "CDM"
        elif "knockout" in low:
            zlabel = "barrages"
        elif "relegation" in low and "playoff" in low:
            zlabel = "barr. releg."
        elif "relegation" in low:
            zlabel = "relegation"
        elif "eliminat" in low:
            zlabel = "elimine"
        else:
            zlabel = ""
        ours = None
        if (tid and tid in want_id) or (abbr and abbr in want):
            ours = abbr
        logo = ""
        raw_logo = re.sub(r".*/teamlogos/", "", str(team.get("logo") or ""), count=1)
        if re.fullmatch(r"(soccer|countries)/500/[a-z0-9]+\.png", raw_logo):
            logo = raw_logo.replace("/", "-")
        elif lg in NATIONAL_LEAGUES:
            logo = ""
        elif re.fullmatch(r"[0-9]+", tid):
            logo = f"soccer-500-{tid}.png"
        teams.append({
            "abbr": abbr,
            "name": "Olympique Lyonnais" if abbr == "LYON" else str(team.get("shortDisplayName") or team.get("displayName") or abbr),
            "logo": logo,
            "rank": st.get("rank"), "played": st.get("gamesPlayed"),
            "won": st.get("wins"), "drawn": st.get("ties"), "lost": st.get("losses"),
            "bp": st.get("pointsFor"), "bc": st.get("pointsAgainst"),
            "gd": st.get("pointDifferential"), "pts": st.get("points"),
            "ours": ours, "zone": zone, "zlabel": zlabel,
        })
    teams.sort(key=lambda x: (x.get("rank") if x.get("rank") is not None else 999, x.get("abbr") or ""))
    legend = []
    seen = set()
    for t in sorted(teams, key=lambda x: (x.get("rank") if x.get("rank") is not None else 999)):
        if t.get("zone") is not None:
            key = (t.get("zone"), t.get("zlabel"))
            if key not in seen:
                seen.add(key)
                legend.append({"c": t["zone"], "t": t["zlabel"]})
    return {"league": lg, "tag": tag, "group": str(group.get("name") or "").strip(),
            "ends": ends, "teams": teams,
            "squads": list(dict.fromkeys([t["ours"] for t in teams if t.get("ours")])),
            "legend": legend}


def build_standings(args):
    want = split_arg(args.want)
    want_id = split_arg(args.want_id)
    want_lg = split_arg(args.want_lg)
    tables_lgs = selected_tables(want_lg, want_id, want)
    sig = hashlib.sha256(("|".join(tables_lgs) + "|" + ",".join(want) + "|" + ",".join(want_id)).encode()).hexdigest()
    cached_out = output_cache_fresh("espn-standings.json", list, sig)
    if cached_out:
        return cached_out[0], {"cache_output": True, "remote_ok": 0, "remote_fail": 0, "stale": 0, "errors": []}
    groups = []
    errors = []
    remote_ok = 0
    remote_fail = 0
    stale = 0

    def one(lg):
        try:
            data, info = raw_json(f"standings/{lg}", f"{CORE}/{lg}/standings", ttl=21600,
                                  validator=lambda d: isinstance(d, dict) and isinstance(d.get("children"), list),
                                  retries=1)
            return lg, data, info, None
        except Exception as exc:
            return lg, None, {"remote": True, "failed": True, "stale": False}, str(exc)

    with concurrent.futures.ThreadPoolExecutor(max_workers=5) as pool:
        for lg, data, info, err in pool.map(one, tables_lgs):
            tag = TAG_BY_LEAGUE.get(lg, lg)
            if err or data is None:
                remote_fail += 1
                errors.append(f"{lg}:{err}")
                continue
            if info.get("failed"):
                remote_fail += 1
                stale += 1
            elif info.get("remote"):
                remote_ok += 1
            end_raw = str((data.get("season") or {}).get("endDate") or "none")
            try:
                ends = int(dt.datetime.fromisoformat(end_raw.replace("Z", "+00:00")).timestamp()) if end_raw not in ("", "none") else 9999999999
            except Exception:
                ends = 9999999999
            for group in data.get("children") or []:
                g = standing_group(lg, tag, group, ends, want, want_id)
                has_ours = any(t.get("ours") for t in g["teams"])
                if has_ours or lg in TOP_LEAGUES:
                    groups.append(g)
    if not groups and not remote_ok and not stale and len(errors) >= len(tables_lgs):
        raise FetchError(";".join(errors[:2]) or "no standings")
    old_loaded = load_output("espn-standings.json", list, sig)
    old_list = old_loaded[0] if old_loaded else []
    fresh_keys = {(g["league"], g["group"]): g for g in groups}
    merged = list(groups)
    for g in old_list:
        if isinstance(g, dict) and (g.get("league"), g.get("group")) not in fresh_keys:
            merged.append(g)
    if not merged:
        raise FetchError(";".join(errors[:2]) or "no standings")
    if not remote_ok and stale:
        out = old_list if old_loaded and old_list else merged
    else:
        out = merged
        write_output("espn-standings.json", out, 604800, sig=sig)
    fetch_logos({t.get("logo", "") for g in out for t in g.get("teams", [])})
    return out, {"cache_output": False, "remote_ok": remote_ok, "remote_fail": remote_fail,
                 "stale": stale, "errors": errors}


def cmd_standings(args):
    try:
        out, stats = build_standings(args)
    except FetchError as exc:
        record_health("standings", ok=False, error=str(exc))
        return 1
    if stats.get("cache_output"):
        record_health("standings", ok=True, detail="cache")
    else:
        record_health("standings", ok=True, fallback=bool(stats.get("remote_fail")),
                      stale=bool(stats.get("stale")), error=";".join(stats.get("errors", [])[:2]) or None)
    print(json.dumps(out, ensure_ascii=False, separators=(",", ":")))
    return 0


def cmd_teams(args):
    sig = "teams-v1"
    cached_out = output_cache_fresh("espn-teams.json", list, sig)
    if cached_out:
        record_health("teamsDb", ok=True, detail="cache")
        print(json.dumps(cached_out[0], ensure_ascii=False, separators=(",", ":")))
        return 0
    remote_ok = 0
    remote_fail = 0
    stale = 0
    errors = []
    rows = []

    def one(lg):
        try:
            data, info = raw_json(f"teams/{lg}", f"{SITE}/{lg}/teams", ttl=2592000,
                                  validator=lambda d: isinstance(d, dict) and isinstance(d.get("sports"), list),
                                  retries=1)
            return lg, data, info, None
        except Exception as exc:
            return lg, None, {"remote": True, "failed": True, "stale": False}, str(exc)

    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        for lg, data, info, err in pool.map(one, TEAMS_LEAGUES):
            if err or data is None:
                remote_fail += 1
                errors.append(f"{lg}:{err}")
                continue
            if info.get("failed"):
                remote_fail += 1
                stale += 1
            elif info.get("remote"):
                remote_ok += 1
            kind = "n" if lg in NATIONAL_LEAGUES else "c"
            tag = TAG_BY_LEAGUE.get(lg, lg)
            sports = data.get("sports") or []
            leagues = []
            if sports and isinstance(sports[0], dict):
                leagues = sports[0].get("leagues") or []
            teams = []
            if leagues and isinstance(leagues[0], dict):
                teams = leagues[0].get("teams") or []
            for wrapper in teams:
                t = wrapper.get("team") if isinstance(wrapper, dict) and isinstance(wrapper.get("team"), dict) else wrapper
                if not isinstance(t, dict):
                    continue
                abbr = re.sub(r"[,\r\n\t]", "", str(t.get("abbreviation") or ""))[:16]
                tid = re.sub(r"[^0-9]", "", str(t.get("id") or ""))[:16]
                if not abbr or t.get("displayName") is None:
                    continue
                logos = t.get("logos") or []
                href = ""
                if logos and isinstance(logos[0], dict):
                    href = str(logos[0].get("href") or "")
                raw_logo = re.sub(r".*/teamlogos/", "", href, count=1)
                logo = raw_logo.replace("/", "-") if re.fullmatch(r"(soccer|countries)/500/[a-z0-9.]+\.png", raw_logo) else ""
                rows.append({
                    "key": (abbr if abbr else tid) + ":" + kind,
                    "name": t.get("displayName"), "short": t.get("shortDisplayName") or t.get("displayName"),
                    "abbr": abbr, "display": t.get("displayName"), "logo": logo,
                    "league": lg, "tag": tag, "kind": kind, "tid": tid,
                })
    merged = {}
    for r in rows:
        k = r["key"]
        if k not in merged:
            merged[k] = dict(r, leagues=[r["league"]])
        else:
            if r["league"] not in merged[k]["leagues"]:
                merged[k]["leagues"].append(r["league"])
            def prio(item):
                lg = item.get("league")
                return 0 if lg == "fifa.friendly" else 1 if lg == "fifa.worldq.uefa" else 2 if lg in UEFA_CUPS else 3
            if prio(r) > prio(merged[k]):
                old_leagues = merged[k]["leagues"]
                merged[k] = dict(r, leagues=old_leagues)
    old_loaded = load_output("espn-teams.json", list, sig)
    old_list = old_loaded[0] if old_loaded else []
    combined = dict(merged)
    for item in old_list:
        if isinstance(item, dict) and item.get("key") and item["key"] not in combined:
            combined[item["key"]] = item
    out = list(combined.values())
    if not out:
        record_health("teamsDb", ok=False, error=";".join(errors[:2]) or "no teams")
        return 1
    if not remote_ok and stale > 0:
        out = old_list if old_loaded and old_list else out
    elif not rows and old_loaded and old_list:
        out = old_list
    else:
        write_output("espn-teams.json", out, 2592000, sig=sig)
    record_health("teamsDb", ok=True, fallback=remote_fail > 0, stale=stale > 0,
                  error=";".join(errors[:2]) if errors else None)
    print(json.dumps(out, ensure_ascii=False, separators=(",", ":")))
    return 0


def cmd_scheds(args):
    endpoints = [("fra.1", "167"), ("fra.2", "6994"), ("fra.coupe_de_france", "167"),
                 ("fra.coupe_de_france", "6994"), ("uefa.europa", "167"),
                 ("uefa.nations", "478"), ("fifa.worldq.uefa", "478")]
    rounds = {}
    anchors = {}
    remote_ok = 0
    errors = []

    def one(pair):
        lg, tid = pair
        try:
            data, info = raw_json(f"schedule/{lg}/{tid}", f"{SITE}/{lg}/teams/{tid}/schedule", ttl=86400,
                                  validator=lambda d: isinstance(d, dict) and isinstance(d.get("events"), list),
                                  retries=1)
            return lg, tid, data, info, None
        except Exception as exc:
            return lg, tid, None, {}, str(exc)

    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        for lg, tid, data, info, err in pool.map(one, endpoints):
            if err or data is None:
                errors.append(f"{lg}/{tid}:{err}")
                continue
            if info.get("remote") and not info.get("failed"):
                remote_ok += 1
            evs = sorted((data.get("events") or []), key=lambda e: e.get("date") or "")
            for i, ev in enumerate(evs):
                if lg == "fra.coupe_de_france":
                    value = ""
                elif lg == "uefa.europa" and i + 1 > 8:
                    value = "Finales"
                else:
                    value = f"J{i + 1}"
                if value:
                    rounds[f"{lg}:{ev.get('id')}"] = value
            if evs:
                anchors[lg] = {"jn": len(evs), "at": parse_iso(evs[-1].get("date") or "") or 0}
    if not rounds:
        record_health("scheds", ok=False, error=";".join(errors[:2]) or "no schedules")
        return 1
    out = {"rounds": rounds, "anchors": anchors}
    write_output("espn-scheds.json", out, 86400)
    record_health("scheds", ok=True, fallback=len(errors) > 0, error=";".join(errors[:2]) or None)
    print(json.dumps(out, ensure_ascii=False, separators=(",", ":")))
    return 0


def requested_leagues(want_lg: list[str], base: list[str], allowed: set[str] | None = None) -> list[str]:
    allowed = allowed or set(ALL_LEAGUES)
    out = list(base)
    for l in want_lg:
        if l in allowed and l not in out:
            out.append(l)
    return out


def cmd_extra(args):
    want_lg = [x for x in split_arg(args.want_lg) if x in ALL_LEAGUES]
    leagues = requested_leagues(want_lg, EXTRA_BASE)
    sig = hashlib.sha256(("|".join(leagues)).encode()).hexdigest()
    cached_out = output_cache_fresh("espn-extra.json", list, sig)
    if cached_out:
        record_health("extra", ok=True, detail="cache")
        print(json.dumps(cached_out[0], ensure_ascii=False, separators=(",", ":")))
        return 0
    months5 = month_keys_offsets([0, -30, -60, -90, -120])
    months2 = month_keys_offsets([0, -30])
    pairs = []
    for lg in leagues:
        for m in (months5 if lg in RR_LEAGUES else months2):
            pairs.append((lg, m))
    raw_events, stats = collect_months(pairs)
    if stats["served"] == 0:
        record_health("extra", ok=False, error=";".join(stats["errors"][:2]) or "no extra data")
        return 1
    base = {}
    for lg, month, ev in raw_events:
        item = normalize_event(ev, lg, with_month=month)
        if item and item.get("state") in ("post", "in"):
            base[item["id"]] = item
    by_league = {}
    for item in base.values():
        by_league.setdefault(item["league"], []).append(item)
    trimmed = []
    for lg, items in by_league.items():
        items.sort(key=lambda x: x.get("at") or 0, reverse=True)
        trimmed.extend(items[:30])
    base_list = sorted(trimmed, key=lambda x: (x.get("at") or 0, x.get("id", "")))
    if not base_list:
        old = load_output("espn-extra.json", list, sig)
        if old:
            record_health("extra", ok=True, fallback=True, stale=True, error="no fresh data")
            print(json.dumps(old[0], ensure_ascii=False, separators=(",", ":")))
            return 0
        record_health("extra", ok=False, error=";".join(stats["errors"][:2]) or "no extra data")
        return 1
    # Rounds: current matchday for league tables, from standings gamesPlayed mode.
    rounds = {}
    standings_needed = [lg for lg in RR_LEAGUES if any(x["league"] == lg for x in base_list)]
    for lg in standings_needed:
        try:
            data, _info = raw_json(f"standings/{lg}", f"{CORE}/{lg}/standings", ttl=21600,
                                   validator=lambda d: isinstance(d, dict) and isinstance(d.get("children"), list),
                                   retries=0)
            played = []
            for child in data.get("children") or []:
                for entry in ((child.get("standings") or {}).get("entries") or []):
                    for s in (entry.get("stats") or []):
                        if s.get("name") == "gamesPlayed":
                            try:
                                played.append(int(float(s.get("value") or 0)))
                            except Exception:
                                pass
            if played:
                counts = {}
                for v in played:
                    counts[v] = counts.get(v, 0) + 1
                nn = max(counts.items(), key=lambda kv: kv[1])[0]
                k = 9 if lg in {"fra.1", "fra.2", "ger.1"} else 18 if lg == "uefa.champions" else 10
                items = sorted([x for x in base_list if x["league"] == lg], key=lambda x: x.get("at") or 0)
                total = len(items)
                for i, x in enumerate(items):
                    rnd = nn - ((total - 1 - i) // k)
                    if rnd > 0:
                        rounds[x["id"]] = rnd
        except Exception:
            pass
    for x in base_list:
        x["round"] = rounds.get(x["id"])
    out = sorted(base_list, key=lambda x: x.get("at") or 0, reverse=True)
    old_loaded = load_output("espn-extra.json", list, sig)
    old_list = old_loaded[0] if old_loaded else []
    if stats["remote_fail"] and not stats["remote_ok"] and stats["stale"] and old_loaded and old_list:
        out = old_list
    else:
        write_json_atomic(CACHE / "espn-extra-base.json", out)
        write_meta(CACHE / "espn-extra-base.json", 2592000)
        write_output("espn-extra.json", out, 86400, sig=sig)
    fetch_logos({g.get("home", {}).get("logo", "") for g in out} | {g.get("away", {}).get("logo", "") for g in out})
    record_health("extra", ok=True, fallback=bool(stats["remote_fail"]), stale=stats["stale"] > 0,
                  error=";".join(stats["errors"][:2]) if stats["errors"] else None)
    print(json.dumps(out, ensure_ascii=False, separators=(",", ":")))
    return 0


def cmd_knock(args):
    sig = "knock-v1"
    cached_out = output_cache_fresh("espn-knock.json", list, sig)
    if cached_out:
        record_health("knock", ok=True, detail="cache")
        print(json.dumps(cached_out[0], ensure_ascii=False, separators=(",", ":")))
        return 0
    now = dt.datetime.now(dt.timezone.utc)
    start = now.year if now.month >= 8 else now.year - 1
    end = start + 1
    months = [f"{end}{m:02d}" for m in (2, 3, 4, 5)]
    pairs = [(lg, m) for lg in sorted(UEFA_CUPS) for m in months]
    raw_events, stats = collect_months(pairs)
    if stats["served"] == 0:
        record_health("knock", ok=False, error=";".join(stats["errors"][:2]) or "no knockout data")
        return 1
    keep = int(dt.datetime(start, 9, 1, tzinfo=dt.timezone.utc).timestamp())
    fresh = {}
    for lg, month, ev in raw_events:
        item = normalize_event(ev, lg, with_month=month, with_agg=True)
        if item and (item.get("at") or 0) >= keep:
            fresh[item["id"]] = item
    old_loaded = load_output("espn-knock.json", list, sig)
    old_list = old_loaded[0] if old_loaded else []
    merged = dict(fresh)
    for item in old_list:
        if isinstance(item, dict) and item.get("id") and (item.get("at") or 0) >= keep:
            merged.setdefault(item["id"], item)
    out = sorted(merged.values(), key=lambda x: (x.get("at") or 0, x.get("id", "")))
    if not out:
        write_output("espn-knock.json", [], 86400, sig=sig)
        record_health("knock", ok=True, detail="empty")
        print("[]")
        return 0
    if stats["remote_fail"] and not stats["remote_ok"] and stats["stale"] and old_loaded and old_list:
        out = old_list
    elif not fresh and old_loaded and old_list:
        out = old_list
    else:
        write_output("espn-knock.json", out, 604800, sig=sig)
    fetch_logos({g.get("home", {}).get("logo", "") for g in out} | {g.get("away", {}).get("logo", "") for g in out})
    record_health("knock", ok=True, fallback=bool(stats["remote_fail"]), stale=stats["stale"] > 0,
                  error=";".join(stats["errors"][:2]) if stats["errors"] else None)
    print(json.dumps(out, ensure_ascii=False, separators=(",", ":")))
    return 0


def cmd_nextup(args):
    want_lg = [x for x in split_arg(args.want_lg) if x in ALL_LEAGUES]
    leagues = requested_leagues(want_lg, EXTRA_BASE)
    sig = hashlib.sha256(("|".join(leagues)).encode()).hexdigest()
    cached_out = output_cache_fresh("espn-nextup.json", list, sig)
    if cached_out:
        record_health("nextup", ok=True, detail="cache")
        print(json.dumps(cached_out[0], ensure_ascii=False, separators=(",", ":")))
        return 0
    months = month_keys_offsets([0, 30, 60, 90])
    pairs = [(lg, m) for lg in leagues for m in months]
    raw_events, stats = collect_months(pairs)
    if stats["served"] == 0:
        record_health("nextup", ok=False, error=";".join(stats["errors"][:2]) or "no upcoming data")
        return 1
    by_league = {}
    for lg, month, ev in raw_events:
        item = normalize_event(ev, lg, with_month=month)
        if item and item.get("state") == "pre":
            by_league.setdefault(lg, {})[item["id"]] = item
    fresh = []
    for lg, items in by_league.items():
        vals = sorted(items.values(), key=lambda x: x.get("at") or 0)
        fresh.extend(vals[:18] if lg in UEFA_CUPS else vals[:8])
    now = now_ts()
    fresh.sort(key=lambda x: (x.get("at") or 0, x.get("id", "")))
    old_loaded = load_output("espn-nextup.json", list, sig)
    old_list = old_loaded[0] if old_loaded else []
    merged = {x["id"]: x for x in fresh}
    for item in old_list:
        if isinstance(item, dict) and item.get("id") and (item.get("at") or 0) > now - 86400:
            merged.setdefault(item["id"], item)
    out = sorted(merged.values(), key=lambda x: (x.get("at") or 0, x.get("id", "")))
    if not out and old_loaded and old_list:
        out = old_list
    elif not out:
        record_health("nextup", ok=False, error=";".join(stats["errors"][:2]) or "no upcoming data")
        return 1
    elif stats["remote_fail"] and not stats["remote_ok"] and stats["stale"] and old_loaded and old_list:
        out = old_list
    elif not fresh and old_loaded and old_list:
        out = old_list
    else:
        write_output("espn-nextup.json", out, 86400, sig=sig)
    fetch_logos({g.get("home", {}).get("logo", "") for g in out} | {g.get("away", {}).get("logo", "") for g in out})
    record_health("nextup", ok=True, fallback=bool(stats["remote_fail"]), stale=stats["stale"] > 0,
                  error=";".join(stats["errors"][:2]) if stats["errors"] else None)
    print(json.dumps(out, ensure_ascii=False, separators=(",", ":")))
    return 0


def _round_map_for_history(leagues: list[str], base: list[dict]):
    round_map = {}
    for lg in leagues:
        items = sorted([x for x in base if x.get("league") == lg], key=lambda x: x.get("at") or 0)
        if not items:
            continue
        if lg in UEFA_CUPS:
            phase = [x for x in items if (x.get("stage") or "league-phase") == "league-phase"]
            rnd = 0
            prev = 0
            for x in phase:
                t = x.get("at") or 0
                if rnd == 0:
                    rnd = 1
                elif t - prev > 345600:
                    rnd += 1
                prev = t
                if rnd > 0:
                    round_map[x["id"]] = rnd
            continue
        try:
            data, _info = raw_json(f"standings/{lg}", f"{CORE}/{lg}/standings", ttl=21600,
                                   validator=lambda d: isinstance(d, dict) and isinstance(d.get("children"), list),
                                   retries=0)
            played = []
            for child in data.get("children") or []:
                for entry in ((child.get("standings") or {}).get("entries") or []):
                    for s in (entry.get("stats") or []):
                        if s.get("name") == "gamesPlayed":
                            try:
                                played.append(int(float(s.get("value") or 0)))
                            except Exception:
                                pass
            if not played:
                continue
            counts = {}
            for v in played:
                counts[v] = counts.get(v, 0) + 1
            nn = max(counts.items(), key=lambda kv: kv[1])[0]
            k = 9 if lg in {"fra.1", "fra.2", "ger.1"} else 10
            past = sorted([x for x in items if x.get("state") != "pre"], key=lambda x: x.get("at") or 0)
            fut = sorted([x for x in items if x.get("state") == "pre"], key=lambda x: x.get("at") or 0)
            lp = len(past)
            for i, x in enumerate(past):
                r = nn - ((lp - 1 - i) // k)
                if r > 0:
                    round_map[x["id"]] = r
            for i, x in enumerate(fut):
                round_map[x["id"]] = nn + 1 + (i // k)
        except Exception:
            pass
    return round_map


def cmd_histfull(args):
    want_lg = [x for x in split_arg(args.want_lg) if x in ALL_LEAGUES]
    rr = requested_leagues(want_lg, HIST_BASE)
    sig = hashlib.sha256(("|".join(rr)).encode()).hexdigest()
    cached_out = output_cache_fresh("espn-history.json", dict, sig)
    if cached_out:
        record_health("histfull", ok=True, detail="cache")
        print(json.dumps(cached_out[0], ensure_ascii=False, separators=(",", ":")))
        return 0
    _s, _e, months = season_months()
    pairs = [(lg, m) for lg in rr for m in months]
    raw_events, stats = collect_months(pairs)
    if stats["served"] == 0:
        record_health("histfull", ok=False, error=";".join(stats["errors"][:2]) or "no history")
        return 1
    base = {}
    for lg, month, ev in raw_events:
        item = normalize_event(ev, lg, with_month=month)
        if item:
            base[item["id"]] = item
    base_list = [x for x in base.values() if (x.get("month") or "0") >= f"{season_months()[0]}08"]
    old_loaded = load_output("espn-history.json", dict, sig)
    old_map = old_loaded[0] if old_loaded else {}
    if not base_list:
        if old_loaded and old_map:
            record_health("histfull", ok=True, fallback=True, stale=True, error="no fresh history")
            print(json.dumps(old_map, ensure_ascii=False, separators=(",", ":")))
            return 0
        record_health("histfull", ok=False, error=";".join(stats["errors"][:2]) or "no history")
        return 1
    rmap = _round_map_for_history(rr, base_list)
    for x in base_list:
        x["round"] = rmap.get(x["id"])
    grouped = {}
    for x in base_list:
        grouped.setdefault(x["league"], []).append(x)
    for lg in grouped:
        grouped[lg].sort(key=lambda x: x.get("at") or 0, reverse=True)
    # keep old leagues/ids that fresh fetch did not cover
    if isinstance(old_map, dict):
        for lg, items in old_map.items():
            if not isinstance(items, list):
                continue
            have = {x.get("id") for x in grouped.get(lg, [])}
            merged = list(grouped.get(lg, []))
            for x in items:
                if isinstance(x, dict) and x.get("id") not in have:
                    merged.append(x)
            merged.sort(key=lambda x: x.get("at") or 0, reverse=True)
            grouped[lg] = merged
    out = {lg: grouped[lg] for lg in sorted(grouped) if grouped[lg]}
    if stats["remote_fail"] and not stats["remote_ok"] and stats["stale"] and old_loaded and old_map:
        out = old_map
    elif not base_list and old_loaded and old_map:
        out = old_map
    else:
        write_output("espn-history.json", out, 2592000, sig=sig)
    fetch_logos({g.get("home", {}).get("logo", "") for items in out.values() if isinstance(items, list) for g in items} |
                {g.get("away", {}).get("logo", "") for items in out.values() if isinstance(items, list) for g in items})
    record_health("histfull", ok=True, fallback=bool(stats["remote_fail"]), stale=stats["stale"] > 0,
                  error=";".join(stats["errors"][:2]) if stats["errors"] else None)
    print(json.dumps(out, ensure_ascii=False, separators=(",", ":")))
    return 0


def cmd_live(args):
    now = now_ts()
    want = split_arg(args.want)
    want_id = split_arg(args.want_id)
    want_not = split_arg(args.want_not_id)
    # Determine candidate league/day from the shared scores already fetched.
    sources = []
    for name in ("espn-games.json", "espn-extra-base.json", "espn-extra.json"):
        data = read_json(CACHE / name)
        if isinstance(data, list):
            sources.extend(data)
    candidates = []
    seen = set()
    for g in sources:
        if not isinstance(g, dict) or not g.get("league") or not g.get("at"):
            continue
        state = g.get("state")
        if state == "in" or (state == "pre" and now - 5400 <= (g.get("at") or 0) <= now + 120):
            if favorite_filter(g, want, want_id, want_not):
                day = dt.datetime.fromtimestamp(g["at"], tz=dt.timezone.utc).strftime("%Y%m%d")
                key = (g["league"], day)
                if key not in seen:
                    seen.add(key)
                    candidates.append(key)
    last = read_json(CACHE / "espn-live.json", None)
    if not candidates:
        if isinstance(last, dict) and last.get("items") and now - int(last.get("at") or 0) < 600:
            print(json.dumps(last, ensure_ascii=False, separators=(",", ":")))
            return 0
        out = {"at": now, "items": []}
        write_json_atomic(CACHE / "espn-live.json", out)
        record_health("liveM", ok=True, detail="idle")
        print(json.dumps(out, ensure_ascii=False, separators=(",", ":")))
        return 0
    items = []
    errors = []

    def one(pair):
        lg, day = pair
        try:
            data, _info = raw_json(f"live/{lg}/{day}", f"{SITE}/{lg}/scoreboard?dates={day}", ttl=60,
                                   validator=scoreboard_validator, retries=0, timeout=20)
            return lg, day, data.get("events") or [], None
        except Exception as exc:
            return lg, day, [], str(exc)

    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
        for lg, day, evs, err in pool.map(one, candidates):
            if err:
                errors.append(f"{lg}/{day}:{err}")
                continue
            for ev in evs:
                item = normalize_event(ev, lg, with_plays=True)
                if not item:
                    continue
                if not favorite_filter(item, want, want_id, want_not):
                    continue
                if item.get("state") in ("in", "post"):
                    items.append(item)
    dedup = {x["id"]: x for x in items}
    out_items = list(dedup.values())
    if not out_items and isinstance(last, dict) and last.get("items") and now - int(last.get("at") or 0) < 600:
        out = last
    else:
        out = {"at": now, "items": out_items}
        write_json_atomic(CACHE / "espn-live.json", out)
    record_health("liveM", ok=True, fallback=bool(errors), error=";".join(errors[:2]) if errors else None)
    print(json.dumps(out, ensure_ascii=False, separators=(",", ":")))
    return 0


def summary_validator(data):
    return isinstance(data, dict) and (data.get("header") is not None or data.get("events") is not None)


def extract_summary(data: dict, league: str, raw_id: str, ts: int, hid: str, habbr: str) -> dict:
    header = data.get("header") if isinstance(data.get("header"), dict) else {}
    comps = header.get("competitions") or []
    comp = comps[0] if comps and isinstance(comps[0], dict) else {}
    game_info = data.get("gameInfo") if isinstance(data.get("gameInfo"), dict) else {}
    venue = game_info.get("venue") if isinstance(game_info.get("venue"), dict) else {}
    addr = venue.get("address") if isinstance(venue.get("address"), dict) else {}
    referee = game_info.get("referee") if isinstance(game_info.get("referee"), dict) else {}
    stats = []
    box = data.get("boxscore") if isinstance(data.get("boxscore"), dict) else {}
    for tm in (box.get("teams") or []):
        if not isinstance(tm, dict):
            continue
        rows = []
        for s in (tm.get("statistics") or [])[:12]:
            if isinstance(s, dict):
                rows.append({"l": s.get("label") or s.get("name") or "",
                             "v": s.get("displayValue") if s.get("displayValue") is not None else str(s.get("value", ""))})
        stats.append({"team": (tm.get("team") or {}).get("abbreviation", ""), "st": rows})
    leaders = []
    for group in (data.get("leaders") or [])[:4]:
        if not isinstance(group, dict):
            continue
        leaders.append({
            "t": (group.get("team") or {}).get("abbreviation", ""),
            "n": group.get("name") or group.get("displayName") or "",
            "l": [{"n": (x.get("athlete") or {}).get("displayName") or (x.get("athlete") or {}).get("fullName") or "",
                   "v": x.get("displayValue") or "", "s": x.get("shortDisplayName") or ""}
                  for x in (group.get("leaders") or [])[:3] if isinstance(x, dict)],
        })
    injuries = []
    for inj in (data.get("injuries") or [])[:6]:
        if isinstance(inj, dict):
            injuries.append({"t": (inj.get("team") or {}).get("abbreviation", ""),
                             "n": (inj.get("athlete") or {}).get("displayName", ""),
                             "s": inj.get("status", ""), "d": inj.get("details", "")})
    events = []
    for c in (data.get("commentary") or []):
        if not isinstance(c, dict):
            continue
        typ = ((c.get("play") or {}).get("type") or {}).get("type") or ""
        if re.search(r"goal|card|substitution|penalty", typ):
            events.append({"m": (c.get("time") or {}).get("displayValue", ""), "x": c.get("text", "")})
            if len(events) >= 8:
                break
    lineups = []
    for roster in (data.get("rosters") or []):
        if not isinstance(roster, dict):
            continue
        players = []
        for p in (roster.get("roster") or []):
            if isinstance(p, dict) and p.get("starter") is True:
                players.append({"n": (p.get("athlete") or {}).get("displayName", ""), "j": p.get("jersey", "")})
                if len(players) >= 11:
                    break
        lineups.append({"t": (roster.get("team") or {}).get("abbreviation", ""),
                        "f": roster.get("formation", ""), "p": players})
    news = []
    nblock = data.get("news") if isinstance(data.get("news"), dict) else {}
    for a in (nblock.get("articles") or [])[:2]:
        if isinstance(a, dict):
            news.append({"h": a.get("headline", ""), "d": a.get("description", "")})
    h2h = None
    for ss in (data.get("seasonseries") or []):
        if isinstance(ss, dict) and ss.get("type") == "head-to-head":
            evs = ss.get("events") or []
            n = len(evs)
            w = l = 0
            listing = []
            for ev in evs:
                cs = ev.get("competitors") or []
                home_score = next((c.get("score") for c in cs if c.get("homeAway") == "home"), None)
                away_score = next((c.get("score") for c in cs if c.get("homeAway") == "away"), None)
                ours_won = any(bool(c.get("winner")) for c in cs if
                               str((c.get("team") or {}).get("id") or "") == hid or (c.get("team") or {}).get("abbreviation") == habbr)
                opp_won = any(bool(c.get("winner")) for c in cs if not (
                    str((c.get("team") or {}).get("id") or "") == hid or (c.get("team") or {}).get("abbreviation") == habbr))
                if ours_won:
                    w += 1
                elif opp_won:
                    l += 1
                listing.append({"d": str(ev.get("date") or "")[:10], "hs": home_score, "a": away_score, "w": ours_won})
            last = listing[0] if listing else None
            h2h = {"n": n, "w": w, "d": max(0, n - w - l), "l": l,
                   "last": None if last is None else {"hs": last["hs"], "as": last["a"], "won": last["w"]},
                   "list": listing[:5]}
            break
    summary_odds = data.get("odds") if isinstance(data.get("odds"), list) else comp.get("odds")
    return {
        "id": f"{league}:{raw_id}", "ts": ts,
        "date": comp.get("date"),
        "at": parse_iso(comp.get("date") or ""),
        "odds": parse_odds({"odds": summary_odds}),
        "hv": 1, "sv": 3,
        "state": (((comp.get("status") or {}).get("type") or {}).get("state")),
        "info": {
            "venue": venue.get("fullName"),
            "city": addr.get("city"),
            "attendance": game_info.get("attendance"),
            "referee": referee.get("displayName") or referee.get("name"),
        },
        "stats": stats, "leaders": leaders, "injuries": injuries,
        "events": events, "lineups": lineups, "news": news, "h2h": h2h,
    }


def get_odds_entry(league: str, raw_id: str, at: int, state: str, hid: str, habbr: str, *, force: bool = False):
    if state != "pre" or not league or not raw_id:
        return None
    ODDS.mkdir(parents=True, exist_ok=True)
    path = ODDS / f"{league}-{raw_id}.json"
    now = now_ts()
    ttl = 21600
    if at > 0:
        left = at - now
        if -7200 < left < 43200:
            ttl = 3600
    cached = read_json(path)
    if cached and isinstance(cached, dict) and not force:
        try:
            if now - int(cached.get("ts") or 0) < ttl and cached.get("hv") == 1 and cached.get("sv") == 3:
                return cached
        except Exception:
            pass
    url = f"{SITE}/{league}/summary?event={raw_id}"
    try:
        data, _info = raw_json(f"summary/{league}/{raw_id}", url, ttl=ttl, validator=summary_validator,
                               retries=0, timeout=20)
        out = extract_summary(data, league, raw_id, now, hid, habbr)
        write_json_atomic(path, out)
        write_json_atomic(ODDS / "current.json", out)
        return out
    except Exception:
        if cached and isinstance(cached, dict):
            write_json_atomic(ODDS / "current.json", cached)
            return cached
        return None


def cmd_odds(args):
    raw_id = args.id.split(":", 1)[-1] if args.id else ""
    out = get_odds_entry(args.league, raw_id, int(args.at or 0), args.state, args.tid or "", args.habbr or "")
    print(json.dumps(out, ensure_ascii=False, separators=(",", ":")))
    record_health("prefetch", ok=True, fallback=out is None, essential=False,
                  error=None if out is not None else "no odds")
    return 0


def cmd_prefetch(args):
    now = now_ts()
    items = args.items.split()
    fetched = 0
    for entry in items:
        parts = entry.split("|")
        if len(parts) < 4:
            continue
        lg, gid, at, habbr = parts[0], parts[1], int(parts[2] or 0), parts[3]
        raw_id = gid.split(":", 1)[-1]
        path = ODDS / f"{lg}-{raw_id}.json"
        cached = read_json(path)
        if isinstance(cached, dict):
            try:
                if now - int(cached.get("ts") or 0) < 21600 and cached.get("hv") == 1 and cached.get("sv") == 3:
                    continue
            except Exception:
                pass
        before = time.time()
        if get_odds_entry(lg, raw_id, at, "pre", "", habbr) is not None:
            fetched += 1
        if time.time() - before > 25:
            break
    record_health("prefetch", ok=True, essential=False, detail=f"fetched:{fetched}")
    print("ok")
    return 0


def png_dimensions(path: Path):
    try:
        data = path.read_bytes()
        if len(data) >= 24 and data[:8] == b"\x89PNG\r\n\x1a\n":
            w, h = struct.unpack(">II", data[16:24])
            return w, h
    except Exception:
        pass
    return 0, 0


def cmd_banner(args):
    names = [x for x in (args.logos or "").split() if x]
    BANNER_LOGOS.mkdir(parents=True, exist_ok=True)
    for name in names:
        target = BANNER_LOGOS / name
        w, h = png_dimensions(target)
        if w >= 160 and h >= 160:
            continue
        download_logo_file(name, width=160, dest=BANNER_LOGOS)
        if not target.exists() or target.stat().st_size == 0:
            src = SOCCER_LOGOS / name
            if src.is_file():
                shutil.copy2(src, target)
    cutoff = time.time() - 60 * 86400
    for p in BANNER_LOGOS.glob("*.png"):
        try:
            if p.stat().st_mtime < cutoff:
                p.unlink()
        except OSError:
            pass
    record_health("bannerLogos", ok=True, essential=False)
    print("ok")
    return 0


def cmd_health(args):
    data = read_json(HEALTH_PATH, {})
    print(json.dumps(data if isinstance(data, dict) else {}, ensure_ascii=False, separators=(",", ":")))
    return 0


def add_source_args(parser):
    parser.add_argument("--want", default="")
    parser.add_argument("--want-id", default="")
    parser.add_argument("--want-not-id", default="")
    parser.add_argument("--want-lg", default="")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)
    for name, fn in (("games", cmd_games), ("season", cmd_season), ("standings", cmd_standings),
                     ("teams", cmd_teams), ("scheds", cmd_scheds), ("extra", cmd_extra),
                     ("knock", cmd_knock), ("nextup", cmd_nextup), ("histfull", cmd_histfull),
                     ("live", cmd_live)):
        p = sub.add_parser(name)
        add_source_args(p)
        p.set_defaults(func=fn)
    p = sub.add_parser("odds")
    p.add_argument("--league", default="")
    p.add_argument("--id", default="")
    p.add_argument("--at", default="0")
    p.add_argument("--state", default="")
    p.add_argument("--tid", default="")
    p.add_argument("--habbr", default="")
    p.set_defaults(func=cmd_odds)
    p = sub.add_parser("prefetch")
    p.add_argument("--items", default="")
    p.set_defaults(func=cmd_prefetch)
    p = sub.add_parser("banner")
    p.add_argument("--logos", default="")
    p.set_defaults(func=cmd_banner)
    p = sub.add_parser("health")
    p.set_defaults(func=cmd_health)
    args = parser.parse_args(argv)
    return int(args.func(args) or 0)


if __name__ == "__main__":
    sys.exit(main())
