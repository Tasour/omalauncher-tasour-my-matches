#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""10 itérations de critique/amélioration des 10 synthèses avant-match."""
import importlib.util
import json
import os
import re
import sys

BASE = os.path.dirname(os.path.abspath(__file__))
WIDGETS = os.path.dirname(BASE)
SPEC = importlib.util.spec_from_file_location("ps", os.path.join(WIDGETS, "prematch-synthesis.py"))
ps = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(ps)

EXPERTS = ["facts", "xg", "tactics", "context", "odds", "model", "fan", "narrative", "french", "clarity"]
ORDER = ["facts", "xg", "tactics", "context", "odds", "model", "fan", "narrative"]

ACCENT_ERRORS = [
    "se leve", "se levera", "cree", "concede", "qualite", "scenario", "resume", "volatilite",
    "controle", "difference", "decor", "defense", "periode", "cumule", "eleve", "recentes",
    "recente", "recents", "recent", "plie", "premier role", "meme", "tres", "deja", "apres",
    "cles", "competition", "probabilites", "modele", "synthese", "donnees", "fidelite", "francais",
]
ANGLICISMS = [" match-up ", " game ", " coach "]
BETTING = ["pari", "mise", "conseil de pari", "cote à jouer"]
JARGON = ["xG", "xGA", "PPDA", "xGD", "xPts", "BTTS", "matrice", "vecteur", "couverture", "volatilité"]

def load(path, default):
    try:
        return json.load(open(path, encoding="utf-8"))
    except Exception:
        return default

def words(text):
    return re.findall(r"[\wÀ-ÿ'’-]+", text or "")

def wc(text):
    return len(words(text))

def sentences(text):
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+", (text or "").strip()) if s.strip()]

def paras(text):
    return [p.strip() for p in re.split(r"\n\s*\n", (text or "").strip()) if p.strip()]

def has_any(text, words):
    low = (text or "").lower()
    return any(w.lower() in low for w in words)

def count_any(text, words):
    low = (text or "").lower()
    return sum(1 for w in words if w.lower() in low)

def clamp(x, lo=0, hi=10):
    return max(lo, min(hi, x))

def score_facts(t, c, comb):
    s = 0
    if "%" in t: s += 2
    if has_any(t, ["points", "forme"]): s += 2
    if has_any(t, ["xG", "xGA", "occasions"]): s += 2
    if has_any(t, ["repos", "classement", "stade"]): s += 2
    if has_any(t, ["confrontation", "historique", "h2h"]): s += 2
    return clamp(s)

def score_xg(t, c, comb):
    return clamp(2 * count_any(t, ["xG", "xGA", "tirs", "qualité", "finition"]))

def score_tactics(t, c, comb):
    groups = ["pressing", "presse", "bloc", "transition", "coups de pied arrêtés", "territoire", "contrôle", "plan de jeu"]
    return clamp(10 * count_any(t, groups) / 5.0)

def score_context(t, c, comb):
    groups = ["stade", "spectateurs", "confrontation", "historique", "repos", "classement", "blessure", "calendrier"]
    return clamp(10 * count_any(t, groups) / 5.0)

def score_odds(t, c, comb):
    s = 0
    if has_any(t, ["marché", "cotes"]): s += 2
    if has_any(t, ["modèle", "probabilités"]): s += 2
    if "%" in t: s += 2
    if has_any(t, ["probabilité", "pas une certitude", "fourchette"]): s += 2
    if not has_any(t, BETTING): s += 2
    return clamp(s)

def score_model(t, c, comb):
    groups = ["confiance", "volatilité", "couverture", "probabilité", "incertitude", "fourchette", "limites"]
    return clamp(10 * count_any(t, groups) / 5.0)

def score_fan(t, c, comb):
    groups = ["enjeu", "regarder", "stade", "salle", "classement", "série", "tournant", "pression", "supporter"]
    return clamp(10 * count_any(t, groups) / 5.0)

def score_narrative(t, c, comb):
    ss = sentences(t)
    if not ss:
        return 0
    first = ss[0].lower()
    s = 0
    if any(k in first for k in ["rideau", "film", "histoire", "question", "commence"]) or len(first.split()) < 26:
        s += 3
    if has_any(t, ["mais", "pourtant", "paradoxe", "reste", "tension"]): s += 3
    if "?" in t: s += 2
    if len(paras(t)) >= 5: s += 2
    return clamp(s)

def score_french(t, c, comb):
    low = (t or "").lower()
    errs = sum(1 for w in ACCENT_ERRORS if w in low)
    ang = sum(1 for w in ANGLICISMS if w in (" " + low + " "))
    return clamp(10 - 1.5 * errs - 2 * ang)

def score_clarity(t, c, comb):
    ss = sentences(t)
    if not ss:
        return 0
    avg = sum(len(s.split()) for s in ss) / len(ss)
    j = count_any(t, JARGON)
    s = 10 - max(0, avg - 22) * 0.35 - j * 0.35
    if len(paras(t)) >= 5: s += 0.5
    return clamp(s)

SCORERS = {
    "facts": score_facts, "xg": score_xg, "tactics": score_tactics, "context": score_context,
    "odds": score_odds, "model": score_model, "fan": score_fan, "narrative": score_narrative,
    "french": score_french, "clarity": score_clarity,
}

def frm(x, d=2):
    try:
        return ps.frm(x, d)
    except Exception:
        return "?"

def team_style(t):
    st = (t or {}).get("style")
    if not st:
        return None
    pp = ps.num(st.get("ppda5"), 0)
    sh = ps.num(st.get("share5"), 0)
    if pp <= 12:
        p = "presse haut"
    elif pp >= 17:
        p = "défend bas"
    else:
        p = "presse à mi-hauteur"
    if sh >= 55:
        ter = "garde le territoire"
    elif sh <= 45:
        ter = "subit le territoire"
    else:
        ter = "équilibre le territoire"
    return "%s (PPDA %s, territoire %s %%)" % (p, frm(pp, 1), frm(sh, 0))

def section_facts(c, comb):
    H, A = c["H"], c["A"]
    h, a = c["hname"], c["aname"]
    return ("Les faits posent le décor : %s arrive avec %s points sur ses cinq derniers matchs (%s), %s avec %s (%s). "
            "Le modèle donne %s %d %%, le nul %d %%, %s %d %% ; le score le plus probable est %s.") % (
        h, ps.form_points(H.get("form")), H.get("form") or "?",
        a, ps.form_points(A.get("form")), A.get("form") or "?",
        h, round(comb["final"]["h"] * 100), round(comb["final"]["d"] * 100), a, round(comb["final"]["a"] * 100),
        comb["model"].get("best"))

def section_xg(c, comb):
    H, A = c["H"], c["A"]
    h, a = c["hname"], c["aname"]
    return ("Derrière le score, il y a les occasions : %s crée %s xG et concède %s xGA ; %s crée %s xG et concède %s xGA. "
            "Le volume de tirs, la qualité (%s contre %s xG/tir) et la finition (%s contre %s buts vs xG) disent si le volume se transforme.") % (
        h, frm(H.get("xg5")), frm(H.get("xga5")), a, frm(A.get("xg5")), frm(A.get("xga5")),
        frm(H.get("xps"), 3), frm(A.get("xps"), 3), frm(H.get("fin"), 2), frm(A.get("fin"), 2))

def section_tactics(c, comb):
    H, A = c["H"], c["A"]
    h, a = c["hname"], c["aname"]
    hs, as_ = team_style(H), team_style(A)
    hs = (h + " " + hs) if hs else (h + " devra imposer son bloc")
    as_ = (a + " " + as_) if as_ else (a + " devra imposer son bloc")
    sh = comb["shapes"]
    return ("Le plan de jeu compte autant que la forme : %s ; %s. "
            "Les shapes dessinent %d/100 d'ouverture, %d/100 de fermeture, %d/100 de transitions et %d/100 de coups de pied arrêtés.") % (
        hs, as_, sh["open"], sh["closed"], sh["transition"], sh["setpiece"])

def section_context(c, comb):
    h, a = c["hname"], c["aname"]
    info = c.get("info") or {}
    venue = info.get("venue") or "stade non communiqué"
    att = info.get("attendance")
    att_txt = ("%s spectateurs" % att) if att else "affluence non communiquée (spectateurs inconnus)"
    hh = c.get("h2h")
    if hh:
        h2h = ("Les confrontations directes : %d matchs, %d victoires %s, %d nuls, %d victoires %s, %s buts par match." % (
            hh["n"], hh["hw"], h, hh["d"], hh["aw"], a, frm(hh["avg"], 1)))
    else:
        h2h = "Pas d'historique direct disponible."
    hs, as_ = c.get("hstand"), c.get("astand")
    stand = ""
    if hs and as_:
        stand = (" Au classement, %s est %s avec %s points, %s est %s avec %s points." % (
            h, hs.get("rank", "?"), hs.get("pts", "?"), a, as_.get("rank", "?"), as_.get("pts", "?")))
    rest = ""
    if c.get("hrest") is not None and c.get("arest") is not None:
        rest = " Le repos donne %s jours à %s et %s à %s." % (round(c["hrest"]), h, round(c["arest"]), a)
    return ("Le contexte : %s, %s.%s%s%s" % (venue, att_txt, rest, h2h, stand))

def section_odds(c, comb):
    h, a = c["hname"], c["aname"]
    m, mo = comb.get("market"), comb.get("model")
    if not m or not mo:
        return ""
    mh, md, ma = [round(m[k] * 100) for k in ("h", "d", "a")]
    oh, od, oa = [round(mo[k] * 100) for k in ("h", "d", "a")]
    diffs = {"h": oh - mh, "d": od - md, "a": oa - ma}
    side = max(diffs, key=lambda k: abs(diffs[k]))
    side_txt = {"h": h, "d": "le nul", "a": a}[side]
    return ("Le marché et le modèle ne disent pas la même chose : le marché voit %s %d %%, le nul %d %%, %s %d %% ; "
            "le modèle voit %s %d %%, le nul %d %%, %s %d %%. L'écart de %d points sur %s est le point de tension. "
            "Ce sont des probabilités, pas des certitudes.") % (
        h, mh, md, a, ma, h, oh, od, a, oa, abs(diffs[side]), side_txt)

def section_model(c, comb):
    return ("La matrice assume ses limites : confiance %d %%, couverture %d %%, volatilité %d/100. "
            "Une volatilité haute signifie que le premier but peut changer le récit ; une couverture basse invite "
            "à lire les probabilités comme des fourchettes, pas comme des promesses.") % (
        round(comb["confidence"] * 100), round(comb["coverage"] * 100), comb["volatility"])

def section_fan(c, comb):
    h, a = c["hname"], c["aname"]
    story = (comb.get("storylines") or ["une série qui se cherche"])[0]
    return ("Pourquoi regarder ? Parce que %s et %s jouent plus qu'un score : %s. "
            "Le stade, le classement et la série en cours donnent à ce match une odeur de tournant.") % (h, a, story)

def section_narrative(c, comb):
    tension = (comb.get("tensions") or ["le jeu et le résultat ne racontent pas la même histoire"])[0]
    return ("Le paradoxe est là : %s. Le premier but ne changera pas seulement le score ; il changera le genre du match.") % tension

SECTIONS = {
    "facts": section_facts, "xg": section_xg, "tactics": section_tactics, "context": section_context,
    "odds": section_odds, "model": section_model, "fan": section_fan, "narrative": section_narrative,
}

def polish_french(text):
    t = ps.polish_text(text)
    for a, b in [
        ("se leve", "se lève"), ("se levera", "se lèvera"), ("cree", "crée"), ("concede", "concède"),
        ("qualite", "qualité"), ("scenario", "scénario"), ("volatilite", "volatilité"),
        ("controle", "contrôle"), ("difference", "différence"), ("decor", "décor"), ("defense", "défense"),
        ("periode", "période"), ("meme", "même"), ("tres", "très"), ("deja", "déjà"), ("apres", "après"),
        ("cles", "clés"), ("competition", "compétition"), ("probabilites", "probabilités"),
        ("modele", "modèle"), ("synthese", "synthèse"), ("donnees", "données"),
    ]:
        t = t.replace(a, b)
    return t

def polish_clarity(text):
    # Explique le jargon une fois, puis garde les sigles.
    t = text.replace("matrice", "modèle")
    t = t.replace("couverture", "couverture des données")
    t = t.replace("xG/tir", "occasions attendues par tir (xG/tir)")
    out_paras = []
    for p in paras(t):
        out = []
        for s in sentences(p):
            n = len(s.split())
            if n > 30 and "; " in s:
                parts = [x.strip() for x in s.split("; ") if x.strip()]
                out.extend([x if x.endswith((".", "!", "?")) else x + "." for x in parts])
            elif n > 28 and ", " in s:
                cut = s.find(", ")
                a = s[:cut].strip()
                b = s[cut + 2:].strip()
                out.append(a + ".")
                out.append(b[0].upper() + b[1:] if b else b)
            else:
                out.append(s)
        out_paras.append(" ".join(out))
    return "\n\n".join(out_paras)

def compose(initial, c, comb, enabled):
    text = initial
    for k in ORDER:
        if k not in enabled:
            continue
        try:
            if SCORERS[k](text, c, comb) >= 8.5:
                continue
            sec = SECTIONS[k](c, comb)
            if not sec:
                continue
            ps_ = paras(text)
            if len(ps_) > 1:
                text = "\n\n".join(ps_[:-1] + [sec] + [ps_[-1]])
            else:
                text = text + "\n\n" + sec
        except Exception:
            pass
    if "french" in enabled:
        text = polish_french(text)
    if "clarity" in enabled:
        text = polish_clarity(text)
    text = ps.trim_text(text, 820)
    return ps.polish_text(text)

def main():
    initial = load(os.path.join(BASE, "texts", "initial.json"), {})
    ids = list(initial.keys())
    if not ids:
        print("no initial texts")
        return 1
    ctx = ps.load_ctx()
    ctxs = {}
    for mid in ids:
        c = ps.build_context(mid, ctx)
        if not c:
            print("no context", mid)
            continue
        vecs = ps.vector_matrix(c)
        ctxs[mid] = (c, ps.combine(c, vecs))
    texts = {mid: initial[mid]["text"] for mid in ids}
    history = []
    enabled = set()
    # baseline scores
    base_scores = {}
    for mid in ids:
        c, comb = ctxs[mid]
        base_scores[mid] = {e: round(SCORERS[e](texts[mid], c, comb), 2) for e in EXPERTS}
    history.append({"iteration": 0, "enabled": [], "scores": base_scores,
                    "avg": round(sum(sum(v.values()) for v in base_scores.values()) / (len(ids) * len(EXPERTS)), 2)})
    for it, expert in enumerate(EXPERTS, 1):
        enabled.add(expert)
        iter_texts = {}
        for mid in ids:
            c, comb = ctxs[mid]
            iter_texts[mid] = compose(initial[mid]["text"], c, comb, enabled)
        scores = {mid: {e: round(SCORERS[e](iter_texts[mid], ctxs[mid][0], ctxs[mid][1]), 2) for e in EXPERTS} for mid in ids}
        avg = round(sum(sum(v.values()) for v in scores.values()) / (len(ids) * len(EXPERTS)), 2)
        history.append({"iteration": it, "expert": expert, "enabled": sorted(enabled), "scores": scores, "avg": avg})
        texts = iter_texts
        print("iteration %d · %s · avg %.2f" % (it, expert, avg), flush=True)
    os.makedirs(os.path.join(BASE, "iterations"), exist_ok=True)
    for h in history:
        json.dump(h, open(os.path.join(BASE, "iterations", "iteration_%02d.json" % h["iteration"]), "w"), ensure_ascii=False, indent=1)
    final = {mid: {"id": mid, "teams": initial[mid].get("teams"), "text": texts[mid], "words": wc(texts[mid])} for mid in ids}
    json.dump(final, open(os.path.join(BASE, "texts", "final.json"), "w"), ensure_ascii=False, indent=1)
    json.dump(history, open(os.path.join(BASE, "scorecard.json"), "w"), ensure_ascii=False, indent=1)
    print("saved final texts and scorecard")
    return 0

if __name__ == "__main__":
    sys.exit(main())
