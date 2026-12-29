#!/usr/bin/env python3
"""Static guards for the improvements derived from the 2026-10-28 audit.

These tests complement the behavioural fixtures in test-games.sh. They are
intentionally cheap and offline: each improvement must leave a trace that can
be checked without a phone or network.
"""
from pathlib import Path
import os
import re
import sys

ROOT = Path(__file__).resolve().parent.parent
WIDGET = ROOT / "widget" / "my-match.optimized.owl"
FAILED = []


def check(name, condition, detail=""):
    if condition:
        print(f"PASS {name}")
    else:
        print(f"FAIL {name}{': ' + detail if detail else ''}")
        FAILED.append(name)


def main():
    text = WIDGET.read_text(encoding="utf-8")
    py_path = ROOT / "scripts" / "football_import.py"
    py = py_path.read_text(encoding="utf-8")

    # I01 - every runtime fetch is HTTPS-only, bounded and non-redirecting.
    required = ('"--proto", "=https"', '"--max-redirs", "0"', '"--max-filesize"', '"--connect-timeout"')
    bad = [flag for flag in required if flag not in py]
    raw_curl_widget = [line for line in text.splitlines()
                       if "curl " in line and not line.lstrip().startswith("#")]
    check("I01 curl hardening", not bad and not raw_curl_widget,
          f"football_import manque {bad}; widget curl {len(raw_curl_widget)}")

    # I02 - measurement scripts take the host from OMA_BASE or a local file,
    # validate it, and never interpolate it into a shell command.
    private_ip = re.compile(r"\b(?:192\.168|10\.\d{1,3}|172\.(?:1[6-9]|2\d|3[01]))\.\d{1,3}\.\d{1,3}\b")
    suffixes = {".sh", ".owl", ".md", ".html", ".py", ".yml", ".yaml"}
    text_files = [path for path in ROOT.rglob("*")
                  if path.is_file() and path.suffix in suffixes and ".git" not in path.parts]
    ip_hits = [str(path.relative_to(ROOT)) for path in text_files
               if private_ip.search(path.read_text(encoding="utf-8", errors="ignore"))]
    check("I02 LAN IP removed", not ip_hits, ", ".join(ip_hits))

    host_scripts = [ROOT / "archive" / "scripts" / "fix-v59.sh"] + [
        ROOT / "scripts" / name for name in (
            "guest-ab-measure.sh", "guest-ab-wrapper.sh", "guest-update-widget.sh")]
    host_widgets = [ROOT / "archive" / "widget" / name for name in (
        "ab-measure.owl", "ab-wrapper.owl", "fix-v59.owl")]
    host_aware = host_scripts + host_widgets
    validation = "grep -Ex '^https?://[A-Za-z0-9._:-]+$'"
    check("I02 host override", len(host_aware) == 7,
          f"{len(host_aware)} fichier(s) OMA_BASE")
    check("I02 host validation",
          all(validation in path.read_text(encoding="utf-8") for path in host_aware))
    check("I02 no command injection",
          all('nohup sh -c \'curl -fsSL "$1/scripts/' in path.read_text(encoding="utf-8")
          for path in host_widgets))
    html = (ROOT / "scripts" / "guest-ab.html").read_text(encoding="utf-8")
    check("I02 guest command carries host", "OMA_BASE='${location.origin}'" in html)

    # I03 - French copy uses the accented word.
    check("I03 French typography", 'team:"équipe"' in text and 'team:"equipe"' not in text)

    # I04 - the standings visibility toggle survives a restart.
    check("I04 showTables persisted", bool(re.search(r"state showTables=(?:true|false)\s+persist", text)))

    # I05 - the tile list is bounded and never repeats the hero.
    check("I05 tile compact",
          "upTile=(compactMode||(matchdayMode&&matchday)?upShow.sortBy(g=>g.at).take(5):upShow.sortBy(g=>g.at).take(6)).filter(g=>(g.id??\"\")!=heroId)" in text
          and 'let rows=view=="MINE"?upTile' in text
          and "for g in rows.take(8) key g.id" in text)
    check("I05 hidden count shown", 'T.recent+" ("+count(pastA)+") "' in text)

    # I06 - a first launch without teams does not fetch every standings table.
    first_scope = 'return ["eng.1", "esp.1", "ger.1", "ita.1", "fra.1", "uefa.champions", "uefa.europa", "uefa.europa.conf"]'
    check("I06 standings first launch", first_scope in py and "def selected_tables(" in py)

    # I07 - source budgets cover the modelled worst case.
    check("I07 scheds timeout",
          "source scheds=cmd(" in text and 'every 24h json timeout 300s status' in text)
    check("I07 standings timeout",
          'source standings=cmd("bash -c ${sh(standingsScript)}")every 6h json timeout 300s status' in text)
    check("I07 teamsDb timeout",
          'source teamsDb=cmd("python3 ~/.config/omalauncher/widgets/football_import.py teams")every 168h json timeout 300s status' in text
          and '"--connect-timeout", "8"' in py and '"--max-filesize", str(max_bytes)' in py)

    check("I11 multi-league teams",
          'dict(r, leagues=[r["league"]])' in py and "merged[k] = dict(r, leagues=old_leagues)" in py
          and "on teamsDb first" in text and "t.leagues" in text
          and "(teamsDb.out??[]).filter(d=>d.key==" in text)

    # I11 - rivals and history follow the selected team's league, not a whitelist.
    check("I11 no rival whitelist", "rivLgs" not in text and '"fifa.friendly"' in text)
    def has(name, token):
        start = re.search(rf"^source {name}=", text, re.M)
        if not start:
            return False
        nxt = re.search(r"\n(?:source|let|state|on|at|every|when|screen|component)\b", text[start.end():])
        end = start.end() + (nxt.start() if nxt else len(text) - start.end())
        return token in text[start.start():end]
    check("I11 dynamic league lists",
          py.count("want_lg = [x for x in split_arg(args.want_lg) if x in ALL_LEAGUES]") >= 3
          and py.count("requested_leagues(want_lg,") >= 3
          and text.count("--want-lg") >= 4)
    check("I11 league tags",
          '"ned.1": "NED"' in py and '"uefa.europa": "EUR"' in py
          and '"tag": TAG_BY_LEAGUE.get(league' in py)
    check("I11 supported list",
          "let supportedLeagues=" in text and "ALL_LEAGUES = [" in py
          and "def requested_leagues(" in py
          and "supportedLeagues.any(x=>x==l)" in text)
    check("I11 rivals next excludes my teams",
          "!(g.squads??[]).any(s=>favAbbrs.any(a=>a==s))" in text)

    check("I11 selected team keeps all results",
          "let baseF=base" in text and "count(pastA)<=5?pastA" in text)

    # I12 - aggregate caches carry schema/version/TTL/expiry metadata.
    check("I12 cache metadata helpers",
          all(t in py for t in ("def write_meta(", "def touch_meta(", "def fresh_meta(",
                                "def output_cache_fresh(", "def load_output("))
          and py.count("write_output(") >= 7)
    check("I12 cache expiry",
          '"v": CACHE_VERSION, "at": now, "ttl": int(ttl), "exp": int(now + ttl)' in py
          and "meta.get(\"exp\")" in py and "fresh_meta(meta, ttl)" in py)
    check("I12 games and season caches",
          'write_output("espn-games.json", out, 604800, sig=sig)' in py
          and 'write_output("espn-season.json", out, 604800, sig=sig)' in py
          and 'write_output("espn-history.json", out, 2592000, sig=sig)' in py)

    # I13 - crests download to a private temp file under a per-file lock.
    check("I13 atomic crest downloads",
          "def fetch_logos(" in py and "with key_lock(lock_key)" in py
          and "os.replace(" in py and '".*.lock", ".*.tmp"' in py
          and "-o" not in py.split("def fetch_logos(", 1)[1].split("def clean_old_logos(", 1)[0])

    # I14 - bounded retries with jitter and a circuit breaker.
    check("I14 retry backoff",
          "attempts = max(0, int(retries)) + 1" in py
          and "for attempt in range(attempts)" in py
          and "def circuit_failure(" in py and "def circuit_success(" in py
          and "min(300, 15 * (2 ** (failures - 3)))" in py)
    check("I14 request jitter", "time.sleep(0.1 + random.random() * 0.2)" in py)

    # I15 - live polling only carries the heavy script while a match window is open.
    live_idx = text.find("let liveWin=")
    check("I15 conditional live source",
          live_idx > 0 and text.find("source now=clock", 0, live_idx) > 0
          and "let liveCmd=liveWin?" in text and "source liveM=cmd(liveCmd)" in text
          and "source liveIdx=file(" in text and "now-10800" in text
          and '"printf ' in text and '\\"items\\":[],\\"at\\":0' in text)

    # I16 - ESPN round numbers win over the estimate.
    check("I16 ESPN rounds preferred", 'let rdt=rd!=""?rd:' in text and 'get(rounds,g.id,"")' in text)
    # I17 - postponed/cancelled matches are kept and named.
    check("I17 match status wording",
          'postponed:"reporté"' in text and 'let special=contains(gdet' in text
          and 'g.at>slow-7200||contains(lower(g.detail' in text)
    check("I17 two-leg aggregate",
          'out["aggH"] = hm.get(hid)' in py and 'out["aggDone"]' in py
          and 'agg:"cumul "' in text)

    # I19 - tables are visible by default and the choice stays persisted.
    check("I19 tables toggle", "state showTables=true persist" in text and "showTables=!showTables" in text and "component StandingsSection" in text)
    # I20 - crest images carry an accessible name.
    check("I20 crest labels", text.count("label: name") >= 1 and 'component Crest(' in text and 'component BannerLogo(' in text)
    # I21 - live and zones carry text, not only colour.
    check("I21 live and zone text", "isLive?S.liveWord" in text and "tm.zone" in text)
    # I22 - readable typographic floor.
    check("I22 typographic floor", 'uiSize=="S"?12' in text and "fontSize:10;" not in text)
    # I23 - score and round widths follow the font size.
    check("I23 dynamic widths", 'width:max(18,len((hm.score' in text and 'width:max(30,fz*2)' in text)
    # I24 - the tile minimum fits the header and five teams.
    check("I24 tile minimum", "minSize:5x4" in text)
    # I25 - one membership scan; base derives from allMine.
    check("I25 single membership predicate",
          text.count("let allMine=") == 1
          and 'let baseRaw=team=="ALL"?allMine' in text
          and "let base=todayOnly?baseRaw.filter" in text)
    # I26 - stable list keys.
    check("I26 stable keys",
          "for t in myTeams key t.key{" in text
          and "key g.id" in text)
    # I31 - language follows the phone; display size stays persisted.
    check("I31 language and settings",
          'state lang=startsWith(lower(lang()),"fr")' in text and 'state uiSize="M"persist' in text)
    # I32/I33 - legal notice and measurement report exist.
    check("I32 license and data notice",
          (ROOT / "LICENSE").exists() and (ROOT / "docs" / "data-notice.md").exists())
    check("I33 measurement report", (ROOT / "docs" / "measurements" / "v5.10.0.md").exists())

    # PROD-04/PRIV-02: attribution and local-data controls in the settings UI.
    check("I32 about and privacy UI",
          "~/.cache/espn-" in text and "state clearAsk=false" in text)

    # I30 - a development extractor dumps every embedded script.
    dump = ROOT / "scripts" / "dump-widget-scripts.sh"
    dump_text = dump.read_text(encoding="utf-8") if dump.exists() else ""
    check("I30 script extractor",
          dump.exists() and os.access(dump, os.X_OK)
          and all(name in dump_text for name in ("scheds", "teamsDb", "histfull")))

    # N07 - the hero card shows the last head-to-head form.
    check("N07 head-to-head",
          "seasonseries" in py and '"h2h": h2h' in py
          and "heroH2H" in text and '"H2H · "' in text)

    check("match centre", "state showDetail=false" in text and "S.overview" in text and "heroH2HObj.info" in text and "S.statsT" in text and "S.inPrep" in text and "curMatch.lineups" in text and "S.newsTab" in text)

    check("H2H instant cache", "source h2hNow=file(" in text and "heroH2HObj" in text and "heroMatch.id?h2hNow" in text)

    check("prefetch source", "let prefetchScript=" in text and "source prefetch=" in text and "prefetchArg" in text)

    check("banner logos high-res",
          "BANNER_LOGOS = " in py and "width=160" in py
          and "w >= 160 and h >= 160" in py
          and 'shutil.copy2(src, target)' in py
          and "banner/${logo}" in text
          and "source bannerLogos" in text)

    # F16-F20: reliability, data and calendar.
    check("F16 prewarm", "state prewarmOn=false persist" in text and "at prewarmAt{" in text and "prewarmAt=now+86400" in text)
    check("F17 dedupe matches", "values(groupBy(allRaw" in text and "map(a=>first(a))" in text)
    check("F18 AET/PEN tag", "let extraTag=" in text and '"AET"' in text and 'text:extraTag==""?rdt2' in text)
    check("F19 calendar strip", "let cal=range(7)" in text and 'state daySel=""' in text)
    check("F20 last H2H result", "heroH2HLast" in text and "h2h.last" in text and '"last H2H:' in text)

    # F11-F15: sharing and personalisation.
    check("F11 copy match", "let heroShare=" in text)
    check("F12 copy teams", "configTxt=toJson(myTeams)" in text)
    check("F13 team accent", "hsl(hash(pmHAbbr) * 360" in text)
    check("F14 colour-blind", "state cbMode=false persist" in text and "cbMode" in text)
    check("F15 per-match reveal", "state revealed=[]persist" in text and "!revealed.any" in text and "revealed+[g.id]" in text)

    # F06-F10: display controls.
    check("F06 matchday mode", "state matchdayMode=false" in text and "matchdayMode&&matchday" in text
          and "T.matchday" in text and "onTap:matchdayMode=!matchdayMode" in text)
    check("F07 compact mode", "state compactMode=false" in text and "compactMode||(matchdayMode&&matchday)?upShow.sortBy(g=>g.at).take(5)" in text
          and "T.compact" in text and "onTap:compactMode=!compactMode" in text)
    check("F08 today filter", "state todayOnly=false" in text and "todayOnly?baseRaw.filter" in text and "S.todayOnly" in text)
    check("F09 show odds", "state showOdds=true persist" in text and "let oddsOn=showOdds" in text)
    check("F10 show form", "state showForm=true persist" in text and "if showForm{BannerForm" in text)

    # Pre-match page.
    check("Pre-match page", "component Section" in text and "AmSectionTitle" in text and "detailMode" in text)
    check("Pre-match opens from banner", 'detailMode="pre"' in text and "prematch-match.json" in text)
    check("Pre-match overview", "previewPPG" in text and "previewProjection" in text and "previewNext" in text)
    check("Pre-match comparison layout", "let hc=" in text and "let ac=" in text and "previewHomePoints5" in text and "previewAwayPoints5" in text)

    # Dedicated pre-match app.
    app_path = ROOT / "widget" / "prematch.owl"
    app_text = app_path.read_text(encoding="utf-8") if app_path.exists() else ""
    check("Pre-match app exists", 'app "Avant-match"' in app_text and "source selected" in app_text and 'file("~/.cache/prematch-match.json")' in app_text)
    check("Pre-match app data", "let h2h" in app_text and "let lineups" in app_text and "let news" in app_text)
    check("Pre-match handoff", "state handoff = null" in app_text
          and "handoff.id" in app_text
          and "handoff=g" in text)

    # Football-Data xG source: script, cached source and app rendering.
    fd_analysis_path = ROOT / "scripts" / "fd-analysis.js"
    installed_fd_analysis = Path.home() / ".config" / "omalauncher" / "widgets" / "fd-analysis.js"
    fd_analysis_text = fd_analysis_path.read_text(encoding="utf-8") if fd_analysis_path.exists() else ""
    live_fd_analysis_text = installed_fd_analysis.read_bytes() if installed_fd_analysis.exists() else b""
    check("FD xG source", (ROOT / "scripts" / "fd-sync.py").exists()
          and "fd-sync.py" in fd_analysis_text
          and 'source fd = file("~/.cache/espn-fd.json") json' in app_text
          and "fdxh.xg5" in app_text and "Football-Data.co.uk" in app_text)
    check("FD advanced graphs", fd_analysis_path.exists()
          and "fd-analysis.js" in app_text and "loadUnderstat" in fd_analysis_text
          and 'source fa = file("~/.cache/espn-fd-analysis.json") json' in app_text
          and "component Trajectory" in app_text and "component Radar" in app_text
          and "component AttackMap" in app_text and "anCur.lastCross" in app_text
          and "Understat" in app_text and "20 derniers matchs" in app_text)
    check("FD live script in sync",
          (not installed_fd_analysis.exists() or live_fd_analysis_text == fd_analysis_path.read_bytes())
          and "JSON.parse" in fd_analysis_text
          and "writeFileSync" in fd_analysis_text
          and fd_analysis_text.index("JSON.parse") < fd_analysis_text.index("writeFileSync"))
    # Pre-match page: related news and published line-ups only.
    check("Pre-match related news", "let heroNews=" in text and "S.newsTab" in text)
    check("Pre-match lineups wait", "let heroLineups=" in text and "S.inPrep" in text)

    # Pre-match page: key points and venue points.
    check("Pre-match insights", "previewInsights" in text and "LECTURE · EN CHIFFRES" in text)
    check("Pre-match venue points", "previewHeroHomePoints" in text and "previewHeroAwayPoints" in text)

    # Pre-match page: opponent difficulty and both-team clean sheets.
    check("Pre-match next difficulty", "previewNextAvg" in text)
    check("Pre-match both-team clean sheets", "previewHTeamClean" in text and "previewATeamBTTS" in text)

    # Pre-match page: markets, momentum and side-by-side form.
    check("Pre-match markets", "odds.tot" in text and "odds.sph" in text and "Total buts · " in text)
    check("Pre-match momentum", "component RollingChart" in text and "previewPoints" in text)
    check("Pre-match comparison", "previewHomeGF" in text and "previewAwayGF" in text and "previewHomePoints5" in text and "BTTS" in text)
    check("Europa matchday label", "eurPos<=8" in text and "eurPos>8?S.finals" not in text)

    # National cups: data, tags and stages.
    for cup in ("eng.fa", "eng.league_cup", "esp.copa_del_rey", "ger.dfb_pokal", "ita.coppa_italia"):
        check(f"National cup {cup}", f'"{cup}"' in text)
    check("National cup tags",
          '"eng.fa": "FA"' in py and '"esp.copa_del_rey": "CDR"' in py
          and '"ger.dfb_pokal": "DFB"' in py and '"ita.coppa_italia": "CI"' in py
          and '"fra.coupe_de_france": "CDF"' in py)
    check("National cup stages", '"qualifying-round":"Tour préliminaire"' in text and '"fourth-round":"4e tour"' in text)

    # Cup brackets: national cups and knockout fallback.
    check("CDF bracket data",
          '"fra.coupe_de_france": "CDF"' in py
          and '"stage": str((event.get("season") or {}).get("slug") or "")' in py
          and "let cupBracketGames=" in text)
    check("CDF bracket view", "let cupPreRounds=" in text and "let cupBracketGames=" in text)
    check("UCL bracket fallback", "knockAll=values(groupBy(flatten([knock.out??[],all.filter" in text and 'cupRoundIds.any(r=>r==(g.stage??""))' in text)
    check("Bracket collapsed by default", "state bracketOpen=false" in text)
    check("Cup bracket uses all matches", "source cupAll=file(" in text and "cupPool=values(groupBy" in text)
    check("CDF round labels", '"round-of-64":"32es de finale"' in text and '"round-of-32":"16es de finale"' in text)

    # Lot 8: data.
    check("DN25 archive export", "let archiveTxt=" in text)
    check("DN23 leaders", '"leaders": leaders' in py and 't: "Leaders"' in text and "heroH2HObj.leaders" in text)
    check("DN22 injuries", '"injuries": injuries' in py and "curMatch.injuries" in text)

    # Lot 9: travel / low data.
    check("AT20 travel pack", "let travelTxt=" in text)
    check("AT18 offline age", "let offlineTxt=" in text and "S.offline" in text and "fmtAgo(lastAt,now)" in text)
    check("AT22 low data", "state lowData=false persist" in text and "lowData?-1" in text)

    # Lot 10: finishing.
    check("HF23 banter", "let banterTxt=" in text)
    check("HF24 config import", "state importRaw" in text)
    check("AT25 retry per source", "let healthLine=" in text and "Button{text:S.retry;color:soft;onTap:refresh()}" in text)

    # Lot 7: personalisation.
    check("HF01 per-club mute", "state muteTeams=[] persist" in text and text.count("!muteTeams.any") >= 7)
    check("N15 explicit rivals", "state rivalsCsv=" in text and "let rivalsList=split" in text and "count(rivalsList)>0" in text)
    check("HF25 team colours", "state teamColors=true persist" in text and "teamColors?" in text)

    # Lot 6: match context.
    check("HF rest days", "let previewRest=" in text and '"repos ":"rest "' in text)
    check("DN08 home/away form", "let previewHeroHomeForm=" in text and "let previewHeroAwayForm=" in text and 'formHomeShort' in text)

    # Lot 5: casual/setup and pause.
    check("CU02 trust line", "S.trust" in text and "Données ESPN" in text)
    check("CU03 picker retry", "S.retry" in text and "Button{text:S.retry;color:soft;onTap:refresh()" in text)
    check("CU04 search hint", "S.searchHint" in text and "onTap:query=\"\"" in text)
    check("CU15 pause alerts", "state pauseUntil=0 persist" in text and text.count("now>pauseUntil") >= 6)

    # Lot 4: accessibility quick wins.
    check("AT03 high contrast", "state hcMode=false persist" in text and "hcMode?foreground" in text)
    check("AT12 relative dates", "let dayRel=" in text and "S.dayToday" in text and "S.dayTomorrow" in text)
    check("AT07 arrow labels", "component WeekStrip(){" in text
          and 'upper(T.today)' in text and 'c.num+(c.n>0?" · "+c.n:"")' in text
          and "onTap:{todayOnly=false;daySel=daySel==c.k?\"\":c.k;selJ=-1}" in text)
    check("AT10 tab targets", "Text{text:m.short;style:label;bold:view==m.id" in text)

    # Lot 3: richer live alerts from scoreboard details.
    check("HF02 goal scorer",
          "with_plays: bool = False" in py and 'out["plays"] = plays' in py
          and '"who": athletes[0].get("shortName")' in py
          and "g1.who" in text and 'notify("⚽ "' in text)
    check("HF03 HT/FT", 'S.half+" · "' in text and 'S.full+" · "' in text and "ht!=null&&!quietNow&&!spoiler" in text and "count(ft)>0&&!ftQuiet&&!spoiler" in text)
    check("HF04 red card", "S.redCard" in text and "redM" in text and "p.red" in text)

    # Standings and fixtures must be visible after the filter-era upgrades.
    check("standings/fixtures migration",
          "state uiSchema=0 persist" in text and "when uiSchema<3" in text
          and "showTables=false;todayOnly=false;daySel=\"\"" in text
          and "when uiSchema<4{uiSchema=4;showTables=true}" in text)
    check("standings full data fallback",
          'source standingsCache=file("~/.cache/espn-standings.json") json' in text
          and "let tables=count(standings.out??[])>0?(standings.out??[]):(standingsCache??[])" in text
          and "source pmTables" not in text)
    check("standings all screens",
          "StandingsSection{tablesList:shownTables;dedicated:true}" in text
          and text.count("StandingsSection { tablesList: pmTb == null ? [] : [pmTb]") == 2
          and 'openChapters=["post-match","post-classement"]' in text
          and 'Chapter { id: "post-classement"; n: "7"' in text)
    comp_start = text.index("component TableRow(tm,hl=false){")
    comp_end = text.index("component FormChip(l,px=15){")
    standings_ui = text[comp_start:comp_end]
    check("standings UI accessible",
          "component TableRow(tm,hl=false)" in text
          and 'component StandingsSection(tablesList,hlA="",hlB="",dedicated=false)' in text
          and "tm.zone" in standings_ui
          and "padding:[16,12]" in standings_ui
          and "padding:[15,11]" in standings_ui
          and "font:mono" in standings_ui
          and re.search(r"#[0-9a-fA-F]{3,8}", standings_ui) is None)
    check("tile mode chip",
          "compactMode||(matchdayMode&&matchday)" in text
          and "onTap:compactMode=!compactMode" in text
          and "onTap:matchdayMode=!matchdayMode" in text
          and "T.compact" in text and "T.matchday" in text)

    check("tile all upcoming",
          "upTile=(compactMode||(matchdayMode&&matchday)?upShow.sortBy(g=>g.at).take(5):upShow.sortBy(g=>g.at).take(6)).filter(g=>(g.id??\"\")!=heroId)" in text
          and "take(5).sortBy(g=>g.at)" in text
          and 'T.recent+" ("+count(pastA)+") "' in text
          and "tileRows" not in text)

    check("tile chronological",
          text.find("for g in rows.take(8) key g.id") != -1
          and text.find("for g in pastA.sortBy(g=>-g.at).take(5) key g.id") != -1
          and text.find("for g in rows.take(8) key g.id") < text.find("for g in pastA.sortBy(g=>-g.at).take(5) key g.id")
          and "state pastOpen=false" in text)

    check("fixtures block under hero",
          "MatchBanner{m:heroMatch" in text and "LiveGame{g:g;compact:true}" in text
          and text.find("MatchBanner{m:heroMatch") < text.find("LiveGame{g:g;compact:true}"))

    # Regression: a day/today filter must never silently hide every fixture.
    check("fixtures filter fallback",
          "state todayOnly=false\n" in text and 'state daySel=""' in text
          and "let filterOn=todayOnly||daySel!=\"\"" in text
          and ':(daySel!=""?baseRaw.filter' in text
          and text.count('{todayOnly=false;daySel=""}') >= 1
          and 'S.filter+" : "+filterLabel+" ✕"' in text)

    # Simulated user needs — Lot 1.
    check("DN05 full H2H list", "h2hAll" in text and "heroH2HObj.h2h" in text and "list??[]" in text)
    check("DN16 no-vig", "let noVig=" in text and "noVigTxt" in text)
    check("DN17 odds movement", "let moveH=" in text and "moveTxt" in text and "▼" in text)
    check("DN24 news ticker", "heroNews" in text and "S.newsTab" in text)

    check("CU18 plain status", 'fail:"Scores peut-être en retard"' in text and 'sourceErr:"Source indisponible"' in text)
    check("CU23 day filter", 'state daySel=""' in text and '==daySel)' in text)
    check("AT19 fiche freshness", "fmtAgo(curMatch.ts, pmNow)" in text and "S.overview" in text)
    check("HF08 tile live chip", "let liveBadge=" in text and '"● "+S.liveWord' in text and 'liveBadge!=""?liveBadge:headStatus' in text and "S.next+" not in text)

    # Ergonomics: settings is a dedicated view with sections and a compact header.
    check("ergonomic settings",
          "settingsOpen" in text and "statusTxt" in text and "réglages" in text)
    check("fiche link in hero", 'detailMode="pre"' in text and "prematch-match.json" in text and "S.overview" in text)

    # F01-F05: notification controls.
    check("F01 reminder lead", "state leadH=12 persist" in text and "leadH*3600" in text)
    check("F02 quiet hours", "state quietOn=false persist" in text and "quietNow=quietOn" in text and "!quietNow" in text)
    check("F03 daily digest", "state digestOn=false persist" in text and "at digestAt{" in text and "S.dailyTitle" in text and "digestAt=now+86400" in text)
    check("F04 weekly digest", "state weeklyOn=false persist" in text and "S.weekTitle" in text and '=="Mon"' in text)
    check("F05 reset reminders", "state nextDone=[]" in text and "state kickDone=[]" in text)

    # N01 - goal alerts compare the live source's previous and current scores.
    check("N01 goal flash",
          "on liveM{" in text and 'notify("⚽ "' in text
          and "int(g.home.score" in text and "!spoiler" in text and "allMine.any" in text)

    # N04 - spoiler-free mode hides current scores and result chips.
    check("N04 anti-spoiler",
          "state spoiler=false persist" in text and "let hide=spoiler&&" in text
          and 'text:hide?"–":' in text)

    # I08 - every heavy source exposes status and the UI shows source health.
    def source_block(name):
        start = re.search(rf"^source {name}=", text, re.M)
        if not start:
            return ""
        nxt = re.search(r"\n(?:source|let|state|on|at|every|when|screen|component)\b", text[start.end():])
        end = start.end() + (nxt.start() if nxt else len(text) - start.end())
        return text[start.start():end]

    status_names = ["seasonAll", "scheds", "standings", "teamsDb", "extra", "liveM", "knock", "nextup", "histfull"]
    missing_status = [name for name in status_names if " status" not in source_block(name)]
    check("I08 source status", not missing_status, ", ".join(missing_status))
    check("I08 health visible", all(token in text for token in ["let healthTxt", "let healthShort", "S.degraded", "healthLabel", "healthLine"]))
    check("I08 error branches", all(token in text for token in ["let gamesErr", "let extraErr", "let nextErr", "S.sourceErr"]))
    check("I08 readers use status.out",
          all(f"{name}.out" in text for name in status_names)
          and "(standings??[])" not in text and "(extra??[])" not in text)
    check("I08 partial failures",
          "let seasonAllErr" in text
          and "if count(rows)==0{" in text
          and "if gamesErr||extraErr||nextErr||histErr{" in text
          and 'let rows=view=="MINE"?upTile:view=="RIV"?rivalsTile:view=="TOP5"?topTile:euroList' in text)

    # I09 - the spinner no longer wakes the widget every second while idle.
    check("I09 conditional spinner tick", "every 1s" not in text and "at spinAt{if spinning{elapsed=elapsed+1;spinAt=spinAt+1}" in text)

    # I10 - one portable offline harness, plus a ready GitHub Actions template.
    ci = ROOT / "scripts" / "ci.sh"
    ci_text = ci.read_text(encoding="utf-8") if ci.exists() else ""
    check("I10 portable CI harness",
          ci.exists() and os.access(ci, os.X_OK) and ("./tests/run.sh" in ci_text or "./tests/run-all.sh" in ci_text))
    workflow = ROOT / ".github" / "workflows" / "ci.yml"
    template = ROOT / "docs" / "ci-workflow.yml"
    template_text = template.read_text(encoding="utf-8") if template.exists() else ""
    check("I10 GitHub Actions template",
          workflow.exists() and "pull_request" in workflow.read_text(encoding="utf-8") and "make test" in workflow.read_text(encoding="utf-8"))

    if FAILED:
        print(f"FAILED: {', '.join(FAILED)}")
        return 1
    print("ALL AUDIT IMPROVEMENT CHECKS PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
