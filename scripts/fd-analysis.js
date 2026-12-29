#!/usr/bin/env node
'use strict';

const fs = require('fs');
const os = require('os');
const path = require('path');
const { execFileSync } = require('child_process');

const home = os.homedir();
const fdPath = path.join(home, '.cache', 'espn-fd.json');
const outPath = path.join(home, '.cache', 'espn-fd-analysis.json');
const syncPath = path.join(home, '.config', 'omalauncher', 'widgets', 'fd-sync.py');

const readJson = p => {
  try { return JSON.parse(fs.readFileSync(p, 'utf8')); } catch (_) { return null; }
};
const espnHistory = readJson(path.join(home, '.cache', 'espn-history.json')) || {};
const espnExtra = readJson(path.join(home, '.cache', 'espn-extra.json')) || [];
const espnGames = readJson(path.join(home, '.cache', 'espn-games.json')) || [];
const espnTeams = readJson(path.join(home, '.cache', 'espn-teams.json')) || [];
const espnByLeague = {};
for (const [lg, games] of Object.entries(espnHistory)) {
  if (Array.isArray(games)) espnByLeague[lg] = games.slice();
}
for (const g of [...(Array.isArray(espnExtra) ? espnExtra : []), ...(Array.isArray(espnGames) ? espnGames : [])]) {
  if (!g || !g.league) continue;
  if (!espnByLeague[g.league]) espnByLeague[g.league] = [];
  espnByLeague[g.league].push(g);
}
function espnOpponent(games, abbr, dateStr) {
  const day = Date.parse(dateStr + 'T12:00:00Z') / 1000;
  if (!Number.isFinite(day)) return null;
  let best = null;
  let bestGap = Infinity;
  for (const g of games) {
    if (!g || !g.at) continue;
    const home = g.home && g.home.abbr === abbr;
    const away = g.away && g.away.abbr === abbr;
    if (!home && !away) continue;
    const gap = Math.abs(Number(g.at) - day);
    if (gap <= 172800 && gap < bestGap) { best = g; bestGap = gap; }
  }
  if (!best) return null;
  const home = best.home && best.home.abbr === abbr;
  const opp = home ? best.away : best.home;
  if (!opp) return null;
  return { name: opp.name || '', abbr: opp.abbr || '', logo: opp.logo || '', home };
}
const round = (v, d = 2) => {
  const f = 10 ** d;
  return Math.round((Number(v) || 0) * f) / f;
};
const sum = (xs, f) => xs.reduce((a, x) => a + (Number(f(x)) || 0), 0);
const mean = (xs, f) => xs.length ? sum(xs, f) / xs.length : 0;
const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));
const poisson = (lambda, k) => Math.exp(-lambda) * lambda ** k / (() => {
  let r = 1;
  for (let i = 2; i <= k; i++) r *= i;
  return r;
})();
const xpts = (h, a) => {
  let hw = 0, dw = 0;
  for (let i = 0; i <= 8; i++) {
    for (let j = 0; j <= 8; j++) {
      const p = poisson(h, i) * poisson(a, j);
      if (i > j) hw += p;
      else if (i === j) dw += p;
    }
  }
  return 3 * hw + dw;
};
const percentile = (values, value) => {
  const xs = values.filter(Number.isFinite).sort((a, b) => a - b);
  if (!xs.length) return 50;
  const below = xs.filter(x => x < value).length;
  const equal = xs.filter(x => x === value).length;
  return Math.round(100 * (below + equal / 2) / xs.length);
};
const result = m => m.gf > m.ga ? 'V' : m.gf < m.ga ? 'D' : 'N';

const US_LEAGUES = { 'eng.1': 'EPL', 'esp.1': 'La_liga', 'ger.1': 'Bundesliga', 'ita.1': 'Serie_A', 'fra.1': 'Ligue_1' };
const CUP_LEAGUES = {
  'uefa.champions': 'C1',
  'uefa.europa': 'C3',
  'uefa.europa.conf': 'C4',
  'eng.fa': 'FA',
  'eng.league_cup': 'EFL',
  'esp.copa_del_rey': 'Copa',
  'fra.coupe_de_france': 'CdF',
  'ger.dfb_pokal': 'DFB',
  'ita.coppa_italia': 'Coppa'
};
const US_ALIASES = {
  'borussia m gladbach': 'BMG',
  'rasenballsport leipzig': 'RBL',
  'parma calcio 1913': 'PAR'
};
const US_CACHE = path.join(home, '.cache', 'understat');
const foldTeam = s => String(s || '')
  .normalize('NFD').replace(/[\u0300-\u036f]/g, '')
  .toLowerCase().replace(/[^a-z0-9 ]/g, ' ')
  .replace(/\s+/g, ' ').trim();

const ABBR_ALIASES = {
  LED: 'LEE', MCI: 'MNC', MUN: 'MAN', NOT: 'NFO',
  WER: 'SVW', SPA: 'STP', HEI: 'HDH', MAI: 'M05',
  HAM: 'HSV', STU: 'VFB', COL: 'KOE', AUG: 'FCA'
};
const logoByLeagueAbbr = new Map();
const logoByAbbr = new Map();
const logoByName = new Map();
const addLogoTeam = (t, lg) => {
  if (!t) return;
  const abbr = String(t.abbr || '').toUpperCase();
  const logo = t.logo || '';
  if (!logo) return;
  if (lg && abbr && !logoByLeagueAbbr.has(lg + '|' + abbr)) logoByLeagueAbbr.set(lg + '|' + abbr, logo);
  if (abbr && !logoByAbbr.has(abbr)) logoByAbbr.set(abbr, logo);
  const name = foldTeam(t.name || t.short || t.display || '');
  if (name && !logoByName.has(name)) logoByName.set(name, logo);
};
for (const [lg, games] of Object.entries(espnHistory)) {
  for (const g of (Array.isArray(games) ? games : [])) { addLogoTeam(g.home, lg); addLogoTeam(g.away, lg); }
}
for (const g of [...(Array.isArray(espnExtra) ? espnExtra : []), ...(Array.isArray(espnGames) ? espnGames : [])]) {
  addLogoTeam(g.home, g.league); addLogoTeam(g.away, g.league);
}
for (const x of (Array.isArray(espnTeams) ? espnTeams : [])) {
  const lgs = x.leagues || (x.league ? [x.league] : []);
  for (const lg of lgs) addLogoTeam(x, lg);
}
function logoForOpp(lg, abbr, name) {
  const a = String(abbr || '').toUpperCase();
  const alias = ABBR_ALIASES[a] || a;
  if (lg && alias) {
    const l = logoByLeagueAbbr.get(lg + '|' + alias);
    if (l) return l;
  }
  const n = foldTeam(name || '');
  if (n && logoByName.has(n)) return logoByName.get(n);
  if (alias && logoByAbbr.has(alias)) return logoByAbbr.get(alias);
  return '';
}

function fetchUnderstat(league, year) {
  const p = path.join(US_CACHE, `${league}-${year}.json`);
  let cached = readJson(p);
  try {
    if (cached && Date.now() / 1000 - fs.statSync(p).mtimeMs / 1000 < 12 * 3600) return cached;
  } catch (_) {}
  try {
    fs.mkdirSync(US_CACHE, { recursive: true });
    const txt = execFileSync('curl', [
      '--proto', '=https', '--max-redirs', '0', '--max-filesize', '25165824',
      '-fsSL', '--compressed', '--connect-timeout', '5', '--max-time', '30',
      '-A', 'Mozilla/5.0',
      '-H', 'X-Requested-With: XMLHttpRequest',
      '-H', `Referer: https://understat.com/league/${league}/${year}`,
      `https://understat.com/getLeagueData/${league}/${year}`
    ], { encoding: 'utf8', maxBuffer: 26 * 1024 * 1024, timeout: 40000 });
    let parsed;
    try { parsed = JSON.parse(txt); } catch (_) { return cached; }
    if (!parsed || typeof parsed !== 'object') return cached;
    const usTmp = `${p}.${process.pid}.tmp`;
    try {
      fs.writeFileSync(usTmp, txt);
      fs.renameSync(usTmp, p);
    } catch (_) {
      try { fs.unlinkSync(usTmp); } catch (_) {}
    }
    return parsed;
  } catch (_) {
    return cached;
  }
}

function loadUnderstat(raw) {
  const start = parseInt(String(raw.season || '').slice(0, 4), 10) ||
    (new Date().getMonth() >= 7 ? new Date().getFullYear() : new Date().getFullYear() - 1);
  const index = new Map();
  for (const [name, t] of Object.entries(raw.by_name || {})) {
    if (t && t.abbr) index.set(foldTeam(name), t.abbr);
  }
  for (const t of Object.values(raw.teams || {})) {
    if (!t || !t.abbr) continue;
    index.set(foldTeam(t.name), t.abbr);
    index.set(foldTeam(t.abbr), t.abbr);
  }
  for (const [name, abbr] of Object.entries(US_ALIASES)) index.set(foldTeam(name), abbr);
  const series = {};
  for (const [lg, usLg] of Object.entries(US_LEAGUES)) {
    for (const year of [start, start - 1]) {
      const data = fetchUnderstat(usLg, year);
      if (!data || !data.teams) continue;
      const oppByKey = new Map();
      for (const fx of (data.dates || [])) {
        const fd = String(fx.datetime || '').slice(0, 10);
        const home = fx.h || {};
        const away = fx.a || {};
        if (!fd || !home.title || !away.title) continue;
        oppByKey.set(fd + '|' + home.title, { opp: away.title, opp_abbr: away.short_title || '', home: true });
        oppByKey.set(fd + '|' + away.title, { opp: home.title, opp_abbr: home.short_title || '', home: false });
      }
      for (const ut of Object.values(data.teams)) {
        const abbr = index.get(foldTeam(ut.title));
        if (!abbr || !raw.teams[abbr]) continue;
        for (const h of (ut.history || [])) {
          const d = String(h.date || '').slice(0, 10);
          if (!d) continue;
          const fx = oppByKey.get(d + '|' + ut.title) || {};
          const game = {
            d,
            gf: Number(h.scored) || 0,
            ga: Number(h.missed) || 0,
            xg: Number(h.xG) || 0,
            xga: Number(h.xGA) || 0,
            home: fx.home != null ? fx.home : h.h_a === 'h',
            opp: fx.opp || '',
            opp_abbr: fx.opp_abbr || '',
            r: h.result === 'w' ? 'V' : h.result === 'l' ? 'D' : 'N',
            season: year,
            ppda: h.ppda && Number(h.ppda.def) > 0 ? (Number(h.ppda.att) || 0) / (Number(h.ppda.def) || 1) : null,
            deep: Number(h.deep) || 0,
            deepAllowed: Number(h.deep_allowed) || 0,
            xpts: Number(h.xpts) || 0,
            pts: Number(h.pts) || 0
          };
          if (!series[abbr]) series[abbr] = new Map();
          series[abbr].set(d, game);
        }
      }
    }
  }
  const out = {};
  for (const [abbr, games] of Object.entries(series)) {
    out[abbr] = Array.from(games.values()).sort((a, b) => a.d.localeCompare(b.d));
  }
  return out;
}

function loadUnderstatPlayers(raw) {
  const start = parseInt(String(raw.season || '').slice(0, 4), 10) ||
    (new Date().getMonth() >= 7 ? new Date().getFullYear() : new Date().getFullYear() - 1);
  const index = new Map();
  for (const [name, t] of Object.entries(raw.by_name || {})) {
    if (t && t.abbr) index.set(foldTeam(name), t.abbr);
  }
  for (const t of Object.values(raw.teams || {})) {
    if (!t || !t.abbr) continue;
    index.set(foldTeam(t.name), t.abbr);
    index.set(foldTeam(t.abbr), t.abbr);
  }
  for (const [name, abbr] of Object.entries(US_ALIASES)) index.set(foldTeam(name), abbr);
  const out = {};
  for (const [lg, usLg] of Object.entries(US_LEAGUES)) {
    const data = fetchUnderstat(usLg, start);
    if (!data || !Array.isArray(data.players)) continue;
    for (const p of data.players) {
      const mins = Number(p.time) || 0;
      if (mins < 300) continue;
      let abbr = null;
      for (const name of String(p.team_title || '').split(',')) {
        const a = index.get(foldTeam(name));
        if (a && raw.teams[a]) { abbr = a; break; }
      }
      if (!abbr) continue;
      const xgc = (Number(p.xGChain) || 0) / (mins / 90);
      const xgb = (Number(p.xGBuildup) || 0) / (mins / 90);
      if (!out[abbr]) out[abbr] = [];
      out[abbr].push({
        n: p.player_name || '',
        mins: Math.round(mins),
        xgc: round(xgc, 2),
        xgb: round(xgb, 2),
        g: Number(p.goals) || 0,
        xg: round(Number(p.xG) || 0, 2),
        a: Number(p.assists) || 0,
        xa: round(Number(p.xA) || 0, 2),
        sh: Number(p.shots) || 0,
        kp: Number(p.key_passes) || 0,
        pos: p.position || ''
      });
    }
  }
  for (const abbr of Object.keys(out)) out[abbr].sort((a, b) => b.xgc - a.xgc);
  return out;
}
function gini(values) {
  const xs = values.filter(Number.isFinite).sort((a, b) => a - b);
  const n = xs.length;
  const s = sum(xs, x => x);
  if (!n || !s) return 0;
  return round((2 * xs.reduce((acc, x, i) => acc + (i + 1) * x, 0)) / (n * s) - (n + 1) / n, 2);
}
function crossings(points, key) {
  const out = [];
  let prev = null;
  points.forEach((p, i) => {
    if (i < 4) return;
    const v = key(p);
    if (prev != null && Math.abs(v) > 0.03 && Math.abs(prev) > 0.03 && Math.sign(v) !== Math.sign(prev)) {
      out.push({ i, d: p.d, dir: v > prev ? 'up' : 'down' });
    }
    prev = v;
  });
  return out;
}

function signalFor(m) {
  if (m.xgd5 <= -0.45 && m.gd5 < m.xgd5 - 0.15) return { label: 'Alerte crise', tone: 'bad' };
  if (m.xgd5 <= -0.35) return { label: 'Tendance négative', tone: 'warn' };
  if (m.gd5 < m.xgd5 - 0.30) return { label: 'Sous-performance', tone: 'warn' };
  if (m.gd5 > m.xgd5 + 0.30) return { label: 'Surperformance', tone: 'good' };
  if (m.xgd5 >= 0.35 && m.gd5 >= 0) return { label: 'Solide', tone: 'good' };
  return { label: 'Stable', tone: 'neutral' };
}

const PHASE_SHORT = {
  'Alerte crise': 'Crise',
  'Tendance négative': 'Jeu faible',
  'Sous-performance': 'Sous-perf.',
  'Surperformance': 'Surperf.',
  'Solide': 'Solide',
  'Stable': 'Neutre'
};
const PHASE_COPY = {
  'Alerte crise': "Résultats mauvais et jeu faible : c'est la période la plus inquiétante.",
  'Tendance négative': "L'équipe concède plus d'occasions qu'elle n'en crée ; les résultats peuvent suivre.",
  'Sous-performance': "Les résultats sont en retard sur le jeu produit : l'équipe mérite mieux.",
  'Surperformance': "Les résultats sont meilleurs que le jeu produit : attention à la confirmation.",
  'Solide': "L'équipe domine et les résultats suivent : période solide.",
  'Stable': "Résultats et jeu restent équilibrés, sans tendance forte."
};
const PHASE_SHORT_COPY = {
  'Alerte crise': "période la plus inquiétante",
  'Tendance négative': "le jeu se dégrade",
  'Sous-performance': "résultats en retard sur le jeu",
  'Surperformance': "résultats au-dessus du jeu",
  'Solide': "jeu et résultats au top",
  'Stable': "équilibré"
};

function buildPhases(rolls) {
  const runs = [];
  rolls.forEach((p, i) => {
    const sig = signalFor({ xgd5: p.xd, gd5: p.gd });
    const last = runs[runs.length - 1];
    if (last && last.label === sig.label) {
      last.to = p.d;
      last.end = i;
      last.n += 1;
    } else {
      runs.push({
        label: sig.label,
        short: PHASE_SHORT[sig.label] || sig.label,
        tone: sig.tone,
        from: p.d,
        to: p.d,
        start: i,
        end: i,
        n: 1
      });
    }
  });
  const merged = [];
  for (let i = 0; i < runs.length; i++) {
    const r = runs[i];
    const prev = merged[merged.length - 1];
    const isLast = i === runs.length - 1;
    if (r.n === 1 && !isLast && prev) {
      prev.to = r.to;
      prev.end = r.end;
      prev.n += r.n;
    } else {
      merged.push({ ...r });
    }
  }
  const final = [];
  for (const r of merged) {
    const prev = final[final.length - 1];
    if (prev && prev.label === r.label) {
      prev.to = r.to;
      prev.end = r.end;
      prev.n += r.n;
    } else {
      final.push({ ...r });
    }
  }
  return final.map(r => ({ ...r, copy: PHASE_COPY[r.label] || '', shortCopy: PHASE_SHORT_COPY[r.label] || '' }));
}

let raw = readJson(fdPath);
const hasSeries = raw && raw.teams && Object.values(raw.teams).some(t => t && Array.isArray(t.series) && t.series.length);
const fresh = hasSeries && (Date.now() / 1000 - (Number(raw.updated) || 0) < 12 * 3600);
if (!fresh) {
  try {
    execFileSync('python3', [syncPath], { stdio: 'ignore', timeout: 90000 });
  } catch (_) {}
  raw = readJson(fdPath) || raw;
}
if (!raw || !raw.teams) process.exit(0);

const seasonStartYear = parseInt(String(raw.season || '').slice(0, 4), 10) ||
  (new Date().getMonth() >= 7 ? new Date().getFullYear() : new Date().getFullYear() - 1);
const seasonStart = `${seasonStartYear}-07-01`;

const NAT_LEAGUES = ['uefa.nations', 'fifa.worldq.uefa', 'fifa.friendly'];
const fotmobCache = readJson(path.join(home, '.cache', 'fotmob-xg.json')) || {};
const fotmobMatches = fotmobCache.matches || {};
const NAT_SHOTS_PATH = path.join(home, '.cache', 'espn-nat-shots.json');
let natShots = readJson(NAT_SHOTS_PATH) || {};
if (!natShots || typeof natShots !== 'object' || !natShots.matches || typeof natShots.matches !== 'object') natShots = { matches: {} };
function fetchNationalShots() {
  const match = readJson(path.join(home, '.cache', 'prematch-match.json')) || {};
  const preds = readJson(path.join(home, '.cache', 'prematch-predictions.json')) || {};
  const focus = new Set();
  const addSnap = s => {
    if (!s || !NAT_LEAGUES.includes(s.league)) return;
    if (s.home && s.home.abbr) focus.add(s.home.abbr);
    if (s.away && s.away.abbr) focus.add(s.away.abbr);
  };
  addSnap(match);
  for (const v of Object.values(preds || {})) addSnap(v);
  if (!focus.size) return;
  const candidates = [];
  for (const lg of NAT_LEAGUES) {
    for (const g of (espnByLeague[lg] || [])) {
      if (!g || g.state !== 'post' || !g.at || !g.id) continue;
      if (!((g.home && focus.has(g.home.abbr)) || (g.away && focus.has(g.away.abbr)))) continue;
      const prev = natShots.matches[g.id];
      if (prev && !prev.missing) continue;
      if (prev && prev.missing && Date.now() / 1000 - Number(prev.missingAt || 0) < 6 * 3600) continue;
      candidates.push(g);
    }
  }
  candidates.sort((a, b) => Number(b.at) - Number(a.at));
  const started = Date.now();
  let fetched = 0;
  for (const g of candidates) {
    if (fetched >= 24 || Date.now() - started > 45000) break;
    const [lg, raw] = String(g.id).split(':');
    if (!lg || !raw) continue;
    const url = `https://site.api.espn.com/apis/site/v2/sports/soccer/${lg}/summary?event=${raw}`;
    let txt = '';
    try {
      txt = execFileSync('curl', ['--proto', '=https', '--max-redirs', '0', '--max-filesize', '2097152', '--connect-timeout', '5', '-fsSL', '--compressed', '--max-time', '8', url], { encoding: 'utf8', maxBuffer: 4 * 1024 * 1024, timeout: 10000 });
    } catch (_) {
      natShots.matches[g.id] = { missing: true, missingAt: Math.floor(Date.now() / 1000) };
      fetched++;
      continue;
    }
    let d = null;
    try { d = JSON.parse(txt); } catch (_) { d = null; }
    const entry = {};
    for (const t of ((d && d.boxscore && d.boxscore.teams) || [])) {
      const ab = (t.team && t.team.abbreviation) || '';
      if (!ab) continue;
      const st = {};
      for (const s of (t.statistics || [])) st[s.name] = s.displayValue;
      const sh = Number(st.totalShots);
      const sot = Number(st.shotsOnTarget);
      entry[ab] = { sh: Number.isFinite(sh) ? sh : null, sot: Number.isFinite(sot) ? sot : null };
    }
    natShots.matches[g.id] = entry;
    fetched++;
  }
  if (fetched) {
    natShots.updated = Math.floor(Date.now() / 1000);
    try {
      fs.writeFileSync(NAT_SHOTS_PATH + '.tmp', JSON.stringify(natShots));
      fs.renameSync(NAT_SHOTS_PATH + '.tmp', NAT_SHOTS_PATH);
    } catch (_) {}
  }
}
function buildNationalTeams() {
  const byAbbr = new Map();
  for (const lg of NAT_LEAGUES) {
    for (const g of (espnByLeague[lg] || [])) {
      if (!g || !g.at) continue;
      const date = new Date(Number(g.at) * 1000).toISOString().slice(0, 10);
      const fm = fotmobMatches[g.id] || {};
      const fmH = Number(fm.xgH);
      const fmA = Number(fm.xgA);
      const xgHome = Number.isFinite(fmH) ? fmH : null;
      const xgAway = Number.isFinite(fmA) ? fmA : null;
      for (const side of ['home', 'away']) {
        const t = g[side];
        const o = g[side === 'home' ? 'away' : 'home'];
        if (!t || !t.abbr) continue;
        let team = byAbbr.get(t.abbr);
        if (!team) { team = { abbr: t.abbr, name: t.name || t.abbr, names: new Set(), lg, series: new Map(), proxy: false }; byAbbr.set(t.abbr, team); }
        if (t.name) { team.name = t.name; team.names.add(t.name); }
        if (g.state !== 'post') continue;
        const isHome = side === 'home';
        const gf = Number(t.score) || 0;
        const ga = Number(o && o.score) || 0;
        const xg = isHome ? xgHome : xgAway;
        const xga = isHome ? xgAway : xgHome;
        if (xg == null || xga == null) team.proxy = true;
        const key = g.id || (date + '|' + t.abbr);
        const ns = natShots.matches[g.id] || {};
        const tsh = ns[t.abbr] || ns[String(t.abbr || '').toUpperCase()] || {};
        const sh = Number(tsh.sh);
        const sot = Number(tsh.sot);
        team.series.set(key, {
          d: date, gf, ga,
          xg: xg == null ? gf : xg,
          xga: xga == null ? ga : xga,
          home: isHome,
          opp: o ? (o.name || '') : '',
          opp_abbr: o ? (o.abbr || '') : '',
          r: gf > ga ? 'V' : gf < ga ? 'D' : 'N',
          season: Number(date.slice(0, 4)),
          sh: Number.isFinite(sh) ? sh : null,
          sot: Number.isFinite(sot) ? sot : null,
          cards: 0
        });
      }
    }
  }
  return [...byAbbr.values()]
    .filter(t => [...t.series.values()].filter(m => m.d >= seasonStart).length >= 3)
    .map(t => ({
      abbr: t.abbr,
      key: 'NAT:' + t.abbr,
      name: t.name,
      names: [...t.names],
      lg: t.lg,
      nat: true,
      proxy: t.proxy,
      src: t.proxy ? 'ESPN' : 'FotMob + ESPN',
      series: [...t.series.values()].sort((a, b) => a.d.localeCompare(b.d))
    }));
}
const understat = loadUnderstat(raw);
const teams = Object.values(raw.teams).filter(t => t && t.abbr && Array.isArray(t.series) && t.series.length);
for (const t of teams) {
  t.key = t.abbr;
  const us = understat[t.abbr];
  if (us && us.length) {
    const fdByDate = new Map(t.series.map(m => [m.d, m]));
    t.series = us.map(m => {
      const f = fdByDate.get(m.d) || {};
      return { ...m, opp: f.opp || m.opp || '', opp_abbr: f.opp_abbr || m.opp_abbr || '', sh: f.sh || 0, sot: f.sot || 0, cards: f.cards || 0 };
    });
    t.src = 'Understat';
  } else {
    t.src = 'Football-Data';
  }
}
fetchNationalShots();
for (const t of buildNationalTeams()) teams.push(t);
const metrics = {};
for (const t of teams) {
  const s = t.series.slice().filter(m => String(m.d) >= seasonStart).sort((a, b) => String(a.d).localeCompare(String(b.d)));
  const g = s.slice(-5);
  const gSh = g.filter(x => x.sh != null);
  const sSh = s.filter(x => x.sh != null);
  const sh = gSh.length ? mean(gSh, x => x.sh) : 0;
  const sot = gSh.length ? mean(gSh, x => x.sot) : 0;
  metrics[t.key] = {
    xg5: mean(g, x => x.xg),
    xga5: mean(g, x => x.xga),
    gd5: mean(g, x => x.gf - x.ga),
    xgd5: mean(g, x => x.xg) - mean(g, x => x.xga),
    xpts5: mean(g, x => xpts(x.xg, x.xga)),
    goals5: mean(g, x => x.gf),
    fin5: sum(g, x => x.gf - x.xg),
    sh5: sh,
    sot5: sot,
    xps5: sum(gSh, x => x.sh) ? sum(gSh, x => x.xg) / sum(gSh, x => x.sh) : 0,
    shSeason: sSh.length ? mean(sSh, x => x.sh) : 0,
    xpsSeason: sum(sSh, x => x.sh) ? sum(sSh, x => x.xg) / sum(sSh, x => x.sh) : 0,
    finSeason: sum(s, x => x.gf - x.xg),
    sotPct: sh ? 100 * sot / sh : 0,
    cards5: mean(g, x => x.cards),
    xgPerShot: sh ? mean(gSh, x => x.xg) / sh : 0,
    form: g.slice().reverse().map(result).join(''),
    games5: g.length,
    n: s.length
  };
}

const out = {
  updated: Math.floor(Date.now() / 1000),
  season: raw.season || null,
  teams: {},
  by_name: {},
  scatter: [],
  style: [],
  deserved: [],
  chances: [],
  players: {},
  playersMeta: {},
  meta: {}
};

const understatPlayers = loadUnderstatPlayers(raw);
out.players = understatPlayers;
out.playersMeta = {};
for (const [abbr, ps] of Object.entries(understatPlayers)) {
  out.playersMeta[abbr] = { gini: gini(ps.map(p => p.xgc)), n: ps.length };
}

for (const t of teams) {
  const s = t.series.slice().filter(m => String(m.d) >= seasonStart).sort((a, b) => String(a.d).localeCompare(String(b.d)));
  const m = metrics[t.key];
  const g = s.slice(-5);
  const prev = s.slice(-10, -5);
  const prevXgd = prev.length >= 3 ? mean(prev, x => x.xg) - mean(prev, x => x.xga) : null;
  const trend = prevXgd == null ? null : m.xgd5 - prevXgd;

  const lgGames = t.nat ? NAT_LEAGUES.flatMap(lg => espnByLeague[lg] || []) : (espnByLeague[t.lg] || []);
  const cupMatches = [];
  for (const [cupLg, cupTag] of Object.entries(t.nat ? {} : CUP_LEAGUES)) {
    for (const game of (espnByLeague[cupLg] || [])) {
      if (!game || game.state !== 'post' || !game.at) continue;
      const isHome = game.home && game.home.abbr === t.abbr;
      const isAway = game.away && game.away.abbr === t.abbr;
      if (!isHome && !isAway) continue;
      const d = new Date(Number(game.at) * 1000).toISOString().slice(0, 10);
      const gf = Number(isHome ? game.home.score : game.away.score) || 0;
      const ga = Number(isHome ? game.away.score : game.home.score) || 0;
      const opp = isHome ? game.away : game.home;
      cupMatches.push({
        d, gf, ga, xg: null, xga: null,
        home: isHome,
        opp: opp ? (opp.name || '') : '',
        opp_abbr: opp ? (opp.abbr || '') : '',
        logo: opp ? (opp.logo || '') : '',
        r: gf > ga ? 'V' : gf < ga ? 'D' : 'N',
        cup: true, comp: cupTag, compLg: cupLg
      });
    }
  }
  const allMap = new Map();
  for (const match of s) {
    allMap.set(match.d + '|' + (match.opp_abbr || match.opp || ''), { ...match, cup: false, comp: '' });
  }
  for (const match of cupMatches) {
    const key = match.d + '|' + (match.opp_abbr || match.opp || '');
    if (!allMap.has(key)) allMap.set(key, match);
  }
  const allSeries = Array.from(allMap.values()).filter(m => String(m.d) >= seasonStart).sort((a, b) => String(a.d).localeCompare(String(b.d)));
  const start = Math.max(0, allSeries.length - 20);
  const rolls = allSeries.slice(start).map((match, index) => {
    const gi = start + index;
    const w = allSeries.slice(Math.max(0, gi - 4), gi + 1);
    const xw = allSeries.slice(0, gi + 1).filter(x => x.xg != null).slice(-5);
    const eo = match.cup ? null : espnOpponent(lgGames, t.abbr, match.d);
    const oppAbbr = match.cup ? (match.opp_abbr || '') : (eo ? eo.abbr : (match.opp_abbr || ''));
    const oppName = match.cup ? (match.opp || '') : (eo ? eo.name : (match.opp || ''));
    return {
      d: match.d,
      o: oppAbbr || match.opp || '',
      on: oppName,
      logo: match.cup ? (match.logo || '') : (eo && eo.logo ? eo.logo : logoForOpp(t.lg, oppAbbr, oppName)),
      home: match.cup ? match.home === true : (eo ? eo.home : (match.home === true)),
      r: match.cup ? match.r : result(match),
      gf: Number(match.gf) || 0,
      ga: Number(match.ga) || 0,
      xgm: match.xg == null ? null : round(match.xg),
      xam: match.xga == null ? null : round(match.xga),
      cup: match.cup === true,
      comp: match.cup ? (match.comp || '') : '',
      gd: round(mean(w, x => x.gf - x.ga)),
      xd: xw.length ? round(mean(xw, x => x.xg) - mean(xw, x => x.xga)) : 0,
      xg: xw.length ? round(mean(xw, x => x.xg)) : 0,
      xa: xw.length ? round(mean(xw, x => x.xga)) : 0
    };
  });
  const gapCrosses = crossings(rolls, p => p.gd - p.xd);
  const zeroCrosses = crossings(rolls, p => p.xd);
  const lastCross = gapCrosses.length ? gapCrosses[gapCrosses.length - 1] : null;
  const lastZeroCross = zeroCrosses.length ? zeroCrosses[zeroCrosses.length - 1] : null;
  const back = rolls.length > 5 ? rolls[rolls.length - 6] : rolls[0];
  const lastRoll = rolls.length ? rolls[rolls.length - 1] : null;
  const trendXgd = lastRoll && back ? lastRoll.xd - back.xd : null;
  const trendGd = lastRoll && back ? lastRoll.gd - back.gd : null;
  const signal = lastRoll ? signalFor({ xgd5: lastRoll.xd, gd5: lastRoll.gd }) : signalFor(m);
  const phases = buildPhases(rolls);
  const phaseNow = phases.length ? phases[phases.length - 1] : null;
  const cupN = rolls.filter(p => p.cup).length;
  const gd5All = lastRoll ? lastRoll.gd : round(m.gd5);
  const xgd5League = lastRoll ? lastRoll.xd : round(m.xgd5);
  const gap5All = lastRoll ? round(lastRoll.gd - lastRoll.xd) : round(m.gd5 - m.xgd5);

  const usGames = s.filter(x => x.ppda != null);
  const seasonYear = usGames.length ? Math.max(...usGames.map(x => Number(x.season) || 0)) : 0;
  const seasonGames = usGames.filter(x => (Number(x.season) || 0) === seasonYear);
  let style = null;
  if (seasonGames.length >= 3) {
    const last5 = seasonGames.slice(-5);
    const shareOf = x => (x.deep + x.deepAllowed) > 0 ? 100 * x.deep / (x.deep + x.deepAllowed) : 50;
    style = {
      ppda: round(mean(seasonGames, x => x.ppda), 1),
      share: round(mean(seasonGames, shareOf), 0),
      xgd: round(mean(seasonGames, x => x.xg - x.xga), 2),
      ppda5: round(mean(last5, x => x.ppda), 1),
      share5: round(mean(last5, shareOf), 0),
      xgd5: round(mean(last5, x => x.xg - x.xga), 2),
      games: seasonGames.length,
      games5: last5.length
    };
    out.style.push({ a: t.abbr, n: t.name, l: t.lg, ...style });
  }
  let deserved = null;
  if (s.length >= 3) {
    const last5 = s.slice(-5);
    deserved = {
      xppm: round(mean(s, x => xpts(x.xg, x.xga)), 2),
      ppm: round(mean(s, x => x.gf > x.ga ? 3 : x.gf === x.ga ? 1 : 0), 2),
      xppm5: round(mean(last5, x => xpts(x.xg, x.xga)), 2),
      ppm5: round(mean(last5, x => x.gf > x.ga ? 3 : x.gf === x.ga ? 1 : 0), 2),
      games: s.length,
      games5: last5.length
    };
    out.deserved.push({ a: t.abbr, n: t.name, l: t.lg, ...deserved });
  }

  const peers = teams.filter(p => p.lg === t.lg && metrics[p.key] && metrics[p.key].n >= 3);
  const refs = peers.length >= 5 ? peers : teams;
  const values = key => refs.map(p => metrics[p.key][key]);

  out.teams[t.key] = {
    abbr: t.abbr,
    name: t.name,
    lg: t.lg,
    nat: t.nat === true,
    proxy: t.proxy === true,
    n: m.n,
    xg5: round(m.xg5),
    xga5: round(m.xga5),
    gd5: round(gd5All),
    xgd5: round(xgd5League),
    gap5: round(gap5All),
    xpts5: round(m.xpts5),
    goals5: round(m.goals5),
    fin5: round(m.fin5),
    sh5: round(m.sh5),
    sot5: round(m.sot5),
    shots: round(m.shSeason, 1),
    xps: round(m.xpsSeason, 3),
    fin: round(m.finSeason, 2),
    shots5: round(m.sh5, 1),
    xps5: round(m.xps5, 3),
    sotPct: round(m.sotPct, 1),
    cards5: round(m.cards5),
    xgPerShot: round(m.xgPerShot, 3),
    form: m.form,
    trend: trend == null ? null : round(trend),
    trendXgd: trendXgd == null ? null : round(trendXgd),
    trendGd: trendGd == null ? null : round(trendGd),
    seriesN: rolls.length,
    cupN,
    src: t.src + (cupN > 0 ? ' + ESPN' : ''),
    signal: signal.label,
    tone: signal.tone,
    style,
    deserved,
    crossings: gapCrosses,
    lastCross,
    zeroCrossings: zeroCrosses,
    lastZeroCross,
    rolls,
    phases,
    phaseNow,
    axes: {
      att: percentile(values('xg5'), m.xg5),
      def: 100 - percentile(values('xga5'), m.xga5),
      vol: percentile(values('sh5'), m.sh5),
      acc: percentile(values('sotPct'), m.sotPct),
      fin: percentile(values('fin5'), m.fin5),
      xpts: percentile(values('xpts5'), m.xpts5)
    }
  };

  out.chances.push({
    a: t.abbr,
    n: t.name,
    l: t.lg,
    sh: round(m.shSeason, 1),
    xps: round(m.xpsSeason, 3),
    fin: round(m.finSeason, 2),
    sh5: round(m.sh5, 1),
    xps5: round(m.xps5, 3),
    fin5: round(m.fin5, 2)
  });
  out.scatter.push({
    a: t.abbr,
    n: t.name,
    l: t.lg,
    x: round(m.xg5),
    y: round(m.xga5)
  });
}

const xgMax = Math.max(1, ...out.scatter.map(p => p.x));
const xgaMax = Math.max(1, ...out.scatter.map(p => p.y));
out.meta = {
  xgMax: round(xgMax + 0.15),
  xgaMax: round(xgaMax + 0.15),
  teams: out.scatter.length
};

const NAT_ALIASES = {
  'turkiye': ['turkey'],
  'czechia': ['czech republic'],
  'bosnia herzegovina': ['bosnia and herzegovina'],
  'republic of ireland': ['ireland', 'rep ireland'],
  'korea republic': ['south korea', 'korea'],
  'united states': ['usa', 'us'],
  'cote d ivoire': ['ivory coast'],
  'congo dr': ['dr congo', 'democratic republic of congo'],
  'north macedonia': ['macedonia'],
  'cape verde': ['cabo verde'],
  'china pr': ['china'],
  'ir iran': ['iran'],
  'korea dpr': ['north korea'],
};
for (const [name, t] of Object.entries(raw.by_name || {})) {
  if (t && t.abbr && out.teams[t.abbr]) out.by_name[name] = t.abbr;
}
for (const t of teams) {
  if (!t.nat) continue;
  const keys = new Set();
  for (const nm of (t.names && t.names.length ? t.names : [t.name])) {
    keys.add(String(nm).toLowerCase());
    const f = foldTeam(nm);
    keys.add(f);
    for (const [canon, alist] of Object.entries(NAT_ALIASES)) {
      if (f === canon || alist.includes(f)) {
        keys.add(canon);
        for (const a of alist) keys.add(a);
      }
    }
  }
  for (const n of keys) if (n) out.by_name[n] = t.key;
}

const tmp = outPath + '.tmp';
fs.writeFileSync(tmp, JSON.stringify(out));
fs.renameSync(tmp, outPath);
console.log(JSON.stringify({ teams: out.scatter.length, season: out.season }));
