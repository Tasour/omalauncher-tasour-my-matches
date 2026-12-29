#!/usr/bin/env python3
"""Offline cache and failure tests for the Football-Data / xG scripts."""
import datetime as dt
import importlib.util
import json
import os
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = Path(os.environ.get("WIDGET_SCRIPTS", str(ROOT / "scripts")))
FAILED = []


def check(name, cond, detail=""):
    if cond:
        print(f"PASS {name}")
    else:
        print(f"FAIL {name}{': ' + detail if detail else ''}")
        FAILED.append(name)


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def no_temps(directory):
    return not list(Path(directory).rglob("*.tmp"))


class FakeResp:
    def __init__(self, body):
        self.body = body

    def read(self, n=-1):
        return self.body if n < 0 else self.body[:n]

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_fd_sync():
    script = SCRIPTS / "fd-sync.py"
    old_home = os.environ.get("HOME")
    old_urlopen = urllib.request.urlopen
    try:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            os.environ["HOME"] = tmp
            cache = home / ".cache"
            fd = cache / "fd"
            fd.mkdir(parents=True)
            now = dt.datetime.now()
            sy = now.year if now.month >= 8 else now.year - 1
            seasons = [f"{sy % 100:02d}{(sy + 1) % 100:02d}", f"{(sy - 1) % 100:02d}{sy % 100:02d}"]
            header = "Date,HomeTeam,AwayTeam,FTHG,FTAG,HxG,AxG,HS,HST,HC,HY,HR,AS,AST,AC,AY,AR\n"
            for season in seasons:
                for div in ("E0", "SP1", "D1", "I1", "F1", "F2"):
                    (fd / f"{season}-{div}.csv").write_text(header, encoding="utf-8")
            rows = (
                "01/01/2027,Lyon,Nice,2,1,1.8,0.9,10,5,4,2,0,8,4,3,1,0\n"
                "08/01/2027,Marseille,Lyon,1,1,1.1,1.2,9,3,5,3,0,11,4,4,2,0\n"
                "15/01/2027,Lyon,Lille,3,0,2.4,0.7,15,7,6,1,0,5,2,2,0,0\n"
            )
            (fd / f"{seasons[0]}-F1.csv").write_text(header + rows, encoding="utf-8")
            games = [
                {"league": "fra.1", "home": {"name": "Lyon", "abbr": "LYON"},
                 "away": {"name": "Nice", "abbr": "NIC"}},
                {"league": "fra.1", "home": {"name": "Marseille", "abbr": "OM"},
                 "away": {"name": "Lyon", "abbr": "LYON"}},
                {"league": "fra.1", "home": {"name": "Lyon", "abbr": "LYON"},
                 "away": {"name": "Lille", "abbr": "LIL"}},
            ]
            (cache / "espn-games.json").write_text(json.dumps(games), encoding="utf-8")

            def fail_url(*a, **k):
                raise AssertionError("network should not be called for fresh CSV cache")

            urllib.request.urlopen = fail_url
            mod = load_module("fd_sync_fresh", script)
            out = json.loads((cache / "espn-fd.json").read_text(encoding="utf-8"))
            check("fd-sync reads fresh CSV cache without network",
                  "LYON" in out["teams"] and out["teams"]["LYON"]["n"] == 3)
            check("fd-sync writes output atomically", no_temps(cache))

            # Stale CSV + invalid response: old CSV and output survive.
            csv_path = fd / f"{seasons[0]}-F1.csv"
            old_text = csv_path.read_text(encoding="utf-8")
            old_ts = time.time() - 3 * 86400
            os.utime(csv_path, (old_ts, old_ts))
            urllib.request.urlopen = lambda *a, **k: FakeResp(b"not,a,valid,csv\n")
            load_module("fd_sync_bad", script)
            check("fd-sync rejects invalid download and keeps stale CSV",
                  csv_path.read_text(encoding="utf-8") == old_text)
            out2 = json.loads((cache / "espn-fd.json").read_text(encoding="utf-8"))
            check("fd-sync stale CSV still feeds output", "LYON" in out2["teams"])
            check("fd-sync leaves no temp after failed download", no_temps(cache))

            # Stale CSV + valid response: atomically replaced and parsed.
            new_rows = rows.replace("2,1,1.8,0.9", "4,1,3.1,0.8")
            urllib.request.urlopen = lambda *a, **k: FakeResp((header + new_rows).encode())
            load_module("fd_sync_good", script)
            check("fd-sync atomically replaces stale CSV",
                  csv_path.read_text(encoding="utf-8") == header + new_rows and no_temps(cache))
            out3 = json.loads((cache / "espn-fd.json").read_text(encoding="utf-8"))
            check("fd-sync output reflects refreshed CSV",
                  out3["teams"]["LYON"]["xg5"] != out["teams"]["LYON"]["xg5"])
            _ = mod
    finally:
        urllib.request.urlopen = old_urlopen
        if old_home is not None:
            os.environ["HOME"] = old_home


def test_prematch_preds_summary():
    old_home = os.environ.get("HOME")
    old_urlopen = urllib.request.urlopen
    try:
        with tempfile.TemporaryDirectory() as tmp:
            os.environ["HOME"] = tmp
            mod = load_module("prematch_preds_test", SCRIPTS / "prematch-preds.py")
            calls = {"n": 0}
            sample = {"boxscore": {"teams": [
                {"team": {"abbreviation": "LYON"},
                 "statistics": [{"name": "totalShots", "displayValue": "7"}]}]}}

            def fail(*a, **k):
                calls["n"] += 1
                raise OSError("offline")

            urllib.request.urlopen = fail
            res = mod.fetch_summary("fra.1", "123")
            path = Path(mod.STATS_DIR) / "fra.1-123.json"
            check("summary failure returns empty and does not poison cache",
                  res == {} and not path.exists())
            check("summary failure leaves no temp", no_temps(Path(tmp) / ".cache"))

            def ok(*a, **k):
                calls["n"] += 1
                return FakeResp(json.dumps(sample).encode())

            urllib.request.urlopen = ok
            calls["n"] = 0
            res = mod.fetch_summary("fra.1", "123")
            check("summary success writes cache", res == sample and path.exists() and calls["n"] == 1)

            # Fresh cache short-circuits network.
            urllib.request.urlopen = fail
            calls["n"] = 0
            res = mod.fetch_summary("fra.1", "123")
            check("fresh summary cache avoids network", res == sample and calls["n"] == 0)

            # Stale cache + network failure: stale content returns, no rewrite.
            old = time.time() - 2 * 86400
            os.utime(path, (old, old))
            before = path.stat().st_mtime_ns
            urllib.request.urlopen = fail
            res = mod.fetch_summary("fra.1", "123")
            check("stale summary survives an offline refresh",
                  res == sample and path.stat().st_mtime_ns == before)
            check("summary cache writes leave no temp", no_temps(Path(tmp) / ".cache"))
    finally:
        urllib.request.urlopen = old_urlopen
        if old_home is not None:
            os.environ["HOME"] = old_home


def test_prematch_history_signature():
    script = SCRIPTS / "prematch-history.py"
    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp)
        fd = home / ".cache" / "fd"
        fd.mkdir(parents=True)
        csv = fd / "2627-F1.csv"
        csv.write_text("Date,HomeTeam,AwayTeam,FTHG,FTAG,HxG,AxG\n"
                       "01/01/2027,Lyon,Nice,2,1,1.8,0.9\n", encoding="utf-8")
        import subprocess
        env = dict(os.environ, HOME=tmp)
        r1 = subprocess.run([sys.executable, str(script), "sync"], env=env,
                            capture_output=True, text=True)
        out = home / ".cache" / "prematch-history.json"
        check("prematch-history sync writes signature",
              r1.returncode == 0 and out.exists() and "inputSig" in json.loads(out.read_text()))
        first = out.stat().st_mtime_ns
        time.sleep(0.02)
        r2 = subprocess.run([sys.executable, str(script), "sync"], env=env,
                            capture_output=True, text=True)
        check("prematch-history skips unchanged inputs",
              r2.returncode == 0 and out.stat().st_mtime_ns == first)
        time.sleep(0.02)
        csv.write_text(csv.read_text() + "08/01/2027,Lille,Lyon,0,2,0.5,1.9\n", encoding="utf-8")
        r3 = subprocess.run([sys.executable, str(script), "sync"], env=env,
                            capture_output=True, text=True)
        check("prematch-history recomputes after CSV change",
              r3.returncode == 0 and out.stat().st_mtime_ns != first)


def test_fotmob_cache():
    old_home = os.environ.get("HOME")
    try:
        with tempfile.TemporaryDirectory() as tmp:
            os.environ["HOME"] = tmp
            mod = load_module("fotmob_xg_test", SCRIPTS / "fotmob_xg.py")
            day = dt.date(2026, 1, 1)
            payload = {"leagues": [{"matches": [{"id": 1}]}]}

            mod._fetch = lambda url: payload
            got = mod._matches_for(day, force=True)
            check("fotmob day match cache writes payload", got == payload and no_temps(Path(tmp) / ".cache"))

            def fail(url):
                raise RuntimeError("offline")

            mod._fetch = fail
            got = mod._matches_for(day, force=True)
            check("fotmob day cache survives fetch failure", got == payload)

            mod._fetch = lambda url: {"xgH": 1.4}
            got = mod._detail(99, force=True)
            check("fotmob detail cache writes payload", got == {"xgH": 1.4})

            mod._fetch = fail
            got = mod._detail(99, force=True)
            check("fotmob detail cache survives fetch failure", got == {"xgH": 1.4})
            check("fotmob caches leave no temp", no_temps(Path(tmp) / ".cache"))
    finally:
        if old_home is not None:
            os.environ["HOME"] = old_home


def test_fd_analysis_static():
    text = (SCRIPTS / "fd-analysis.js").read_text(encoding="utf-8")
    check("fd-analysis hardens Understat curl",
          all(token in text for token in ("'--proto', '=https'", "'--max-redirs', '0'", "'--max-filesize'", "understat.com")))
    check("fd-analysis Understat cache is atomic",
          "fs.renameSync(usTmp, p)" in text and "usTmp" in text)
    check("fd-analysis national misses expire",
          "missingAt" in text and "6 * 3600" in text)


def main():
    test_fd_sync()
    test_prematch_preds_summary()
    test_prematch_history_signature()
    test_fotmob_cache()
    test_fd_analysis_static()
    if FAILED:
        print("FAILED: " + ", ".join(FAILED))
        return 1
    print("ALL XG CACHE TESTS PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
