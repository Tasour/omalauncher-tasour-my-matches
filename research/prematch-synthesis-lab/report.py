#!/usr/bin/env python3
import json, os, html
BASE=os.path.dirname(os.path.abspath(__file__))
CSS=open(os.path.join(os.path.dirname(BASE),'apres-match-audit','assets','audit.css'),encoding='utf-8').read()
EXTRA=r"""
.stats-strip{display:grid;grid-template-columns:repeat(auto-fit,minmax(120px,1fr));gap:8px;margin-top:16px}
.stat{background:var(--panel);border:1px solid var(--line);border-radius:12px;padding:11px 12px}
.stat .k{font-family:var(--mono);font-size:10px;letter-spacing:.1em;text-transform:uppercase;color:var(--muted)}
.stat .v{font-family:var(--mono);font-size:22px;font-weight:700;color:var(--text);margin-top:2px}
.stat .s{font-family:var(--mono);font-size:10px;color:var(--faint);margin-top:2px}
.agents{display:grid;grid-template-columns:repeat(auto-fit,minmax(230px,1fr));gap:10px}
.agent{background:var(--panel);border:1px solid var(--line);border-radius:12px;padding:12px}
.agent .n{font-family:var(--mono);font-size:10px;color:var(--accent);letter-spacing:.1em;text-transform:uppercase}
.agent h3{font-family:var(--sans);font-size:15px;margin:3px 0}
.agent p{font-size:12.5px;color:var(--muted);margin:0}
.bar{height:8px;border-radius:4px;background:rgba(255,255,255,.07);overflow:hidden;margin-top:6px}
.bar span{display:block;height:100%;background:linear-gradient(90deg,var(--cyan),var(--green));border-radius:4px}
.iter td:last-child{font-family:var(--mono);font-weight:700;color:var(--green)}
.text-card{background:var(--panel);border:1px solid var(--line);border-radius:14px;padding:14px;margin-bottom:12px}
.text-card .head{display:flex;justify-content:space-between;gap:8px;align-items:baseline;flex-wrap:wrap}
.text-card h3{font-family:var(--mono);font-size:15px;margin:0}
.text-card .meta{font-family:var(--mono);font-size:10.5px;color:var(--muted)}
.text-card details{margin-top:8px}
.text-card summary{cursor:pointer;font-family:var(--mono);font-size:11px;color:var(--accent)}
.text-card .body{margin-top:10px;white-space:pre-wrap;font-size:13.5px;color:var(--text2);line-height:1.65}
.score-pill{font-family:var(--mono);font-size:11px;color:var(--green);border:1px solid rgba(61,220,132,.35);background:rgba(61,220,132,.10);padding:3px 7px;border-radius:999px}
"""
def esc(x): return html.escape(str(x),quote=False)
final=json.load(open(os.path.join(BASE,'texts','final.json'),encoding='utf-8'))
score=json.load(open(os.path.join(BASE,'scorecard.json'),encoding='utf-8'))
agents=json.load(open(os.path.join(BASE,'agents.json'),encoding='utf-8'))
# average per expert at final
final_scores=score[-1]['scores']
def avg_expert(e): return round(sum(v[e] for v in final_scores.values())/max(len(final_scores),1),2)
rows=[]
prev=score[0]['avg']
for h in score[1:]:
    d=round(h['avg']-prev,2); prev=h['avg']
    rows.append('<tr class="iter"><td>%d</td><td>%s</td><td>%s</td><td>%+.2f</td><td>%.2f</td></tr>'%(h['iteration'],esc(h.get('expert','')),esc(', '.join(h.get('enabled',[]))),d,h['avg']))
exp_rows=''.join('<tr><td>%s</td><td>%s</td><td>%.2f / 10</td><td><div class="bar"><span style="width:%.0f%%"></span></div></td></tr>'%(esc(a['title']),esc(a['focus']),avg_expert(a['slug']),avg_expert(a['slug'])*10) for a in agents)
agent_cards=''.join('<div class="agent"><div class="n">Expert %02d</div><h3>%s</h3><p>%s</p></div>'%(i+1,esc(a['title']),esc(a['focus'])) for i,a in enumerate(agents))
text_cards=[]
for mid,v in final.items():
    teams=v.get('teams') or [mid]
    text_cards.append('<div class="text-card"><div class="head"><h3>%s</h3><span class="meta">%d mots</span><span class="score-pill">%.2f / 10</span></div><details><summary>lire le texte final</summary><div class="body">%s</div></details></div>'%(esc(' – '.join(teams)),v.get('words',0),score[-1]['avg'],esc(v.get('text',''))))
words=[v.get('words',0) for v in final.values()]
html_out="""<!doctype html><html lang="fr" data-theme="dark"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>Laboratoire synthèses avant-match · 10×10×10</title><style>%s%s</style></head><body>
<a class="skip" href="#contenu">Aller au contenu</a>
<div class="wrap"><header class="hero"><div class="kicker">Laboratoire · 10 matchs · 10 experts · 10 itérations</div><h1>Synthèses avant-match, version laboratoire</h1><p class="lead">Dix matchs à venir, dix agents experts de domaines complémentaires, dix itérations de critique et d’amélioration. Le score final mesure la moyenne des dix grilles expertes sur les dix textes.</p><div class="stats-strip">
<div class="stat"><div class="k">Textes</div><div class="v">10</div><div class="s">matchs à venir</div></div>
<div class="stat"><div class="k">Experts</div><div class="v">10</div><div class="s">domaines complémentaires</div></div>
<div class="stat"><div class="k">Itérations</div><div class="v">10</div><div class="s">une amélioration par tour</div></div>
<div class="stat"><div class="k">Score final</div><div class="v">%.2f</div><div class="s">sur 10</div></div>
<div class="stat"><div class="k">Mots</div><div class="v">%d–%d</div><div class="s">par texte final</div></div>
</div></header></div>
<main class="wrap" id="contenu">
<section><div class="section-head"><span class="num">01</span><h2>Les dix experts</h2><p>Chaque agent note les dix textes sur une grille dédiée, puis l’itération suivante applique ses corrections.</p></div><div class="agents">%s</div></section>
<section><div class="section-head"><span class="num">02</span><h2>Progression</h2><p>Score moyen des dix textes sur les dix grilles, après chaque itération.</p></div><div class="table-wrap"><table><thead><tr><th>Tour</th><th>Expert ajouté</th><th>Dimensions actives</th><th>Delta</th><th>Score</th></tr></thead><tbody>%s</tbody></table></div></section>
<section><div class="section-head"><span class="num">03</span><h2>Score par expert</h2><p>Moyenne finale sur les dix textes.</p></div><div class="table-wrap"><table><thead><tr><th>Expert</th><th>Axe</th><th>Score</th><th></th></tr></thead><tbody>%s</tbody></table></div></section>
<section><div class="section-head"><span class="num">04</span><h2>Textes finaux</h2><p>Les dix synthèses après dix itérations. Chaque texte est dépliable.</p></div>%s</section>
<section><div class="section-head"><span class="num">05</span><h2>Fichiers</h2></div><div class="panel"><ul><li><a href="texts/initial.json">texts/initial.json</a> — textes de départ</li><li><a href="texts/final.json">texts/final.json</a> — textes finaux</li><li><a href="scorecard.json">scorecard.json</a> — scores des 10 itérations</li><li><a href="agents.json">agents.json</a> — grilles des 10 experts</li><li><a href="iterate.py">iterate.py</a> — moteur des itérations</li></ul></div></section>
</main><footer><div class="wrap"><span>Laboratoire synthèses · prematch</span><span>10×10×10 · score final %.2f/10</span></div></footer>
</body></html>"""%(CSS,EXTRA,score[-1]['avg'],min(words),max(words),agent_cards,''.join(rows),exp_rows,''.join(text_cards),score[-1]['avg'])
open(os.path.join(BASE,'report.html'),'w',encoding='utf-8').write(html_out)
print('wrote report.html',len(html_out))
