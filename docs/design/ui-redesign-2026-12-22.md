# Refonte UI — 20-my-matches.owl — 2026-12-22

## Périmètre

Refonte complète de l’interface et de la navigation de `20-my-matches.owl` uniquement.
Les sources, scripts, données, `prematch.owl`, ainsi que les contenus métier avant/après-match
et laboratoire sont conservés. Les tests statiques de hiérarchie explicitement liés à l’ancien
ordre peuvent être adaptés sans retirer les autres garde-fous.

## Preuves et décisions

| Constat | Preuve | Décision | Critère d’acceptation |
|---|---|---|---|
| Navigation éclatée, boutons trop petits | Onglets `MINE/RIV/TOP5/EUROPE` minces ; `plein écran / labo / réglages` à 38 dp ; pas de shell commun | Header partagé + dock à 4 destinations : `Matchs`, `Classements`, `Labo`, `Réglages` | 4 destinations accessibles en 1 tap ; actions header/dock ≥ 48 dp |
| Passé avant avenir | `pastTake` rendu avant `upTile` | `À venir` avant `Résultats récents`, ces derniers repliés par défaut | Résultats repliés au chargement ; premier match à venir après le hero |
| Hero dupliqué | Hero dans `MatchBanners` puis première ligne de `upTile` | Un seul hero, exclu des listes adjacentes | Aucun match affiché deux fois dans `Matchs` |
| Tap racine dangereux | `onTap` racine met `detailMode="pre"` sans sélection ni cache | Le tap racine ouvre l’écran principal ; seules les lignes ouvrent une fiche avec sélection explicite | Aucune fiche sans match sélectionné |
| Bandeau 7 jours inutilisé | `cal` calculé ligne 255, jamais rendu | Bandeau 7 jours cliquable, filtre de journée | 7 jours visibles, sélection/désélection, état vide explicite |
| Fonctions inaccessibles | États lus sans contrôle utilisateur (`spoiler`, `hcMode`, `cbMode`, `quietOn`, `digestOn`, `weeklyOn`, `prewarmOn`, `lowData`, `teamColors`, `showOdds`, `showForm`, `rivalsCsv`, `muteTeams`, etc.) | Centre `Réglages` par sections | Chaque état utilisateur a un contrôle ou une justification interne |
| Chrome dupliqué en écran | Titre système, ligne de statut et contenu tuile répétés | Header unique ; en écran il ne répète pas le titre système | Une seule ligne de statut et fraîcheur |
| Classements enterrés | `StandingsSection` au bas de toutes les listes | Destination `Classements` dédiée | Un tap depuis toute vue principale |
| Accessibilité et thème | Cibles < 48 dp, textes < 12 sp, hex résiduels | 48 dp, 12 sp minimum, tokens de thème, information jamais par couleur seule | 100 % actions principales ≥ 48 dp ; contrôle visuel |
| Performance | Sources et paging déjà optimisés | Pas de nouvelle source/fréquence ; classements hors vue principale ; sections de réglages rendues séparément | Aucune régression des tests performance et fonctionnels |

## Références amont

- `docs/design/user-simulation-100.md` : CU05, CU21, CU23, CU24, HF08, HF10, AT10, AT12, AT19, DN09.
- `docs/audits/prematch-2026-10-31.md` : tendances au-dessus de la ligne de flottaison, une seule occurrence par métrique, textes ≥ 12 sp, actions ≥ 48 dp, états vides explicites.
- `docs/audits/performance-2026-10-31.md` : pas de lecture supplémentaire, paging conservé, tick principal ≤ 1/min hors live.
- `docs/design/improvements-2026-10-28.md` et `features-proposals.md` : continuité des fonctions existantes.

## Architecture cible

```text
mes matchs
├─ Matchs
│  ├─ bandeau 7 jours
│  ├─ filtre équipes (si > 1 équipe)
│  ├─ modes MINE/RIV/TOP5/EUROPE
│  ├─ hero unique
│  ├─ live hors hero
│  ├─ à venir
│  └─ résultats récents repliés
├─ Classements
├─ Labo
└─ Réglages
```

- En tuile : `Matchs` et `Classements` restent dans la tuile ; `Labo` et `Réglages` ouvrent l’écran plein.
- En écran : le dock reste visible sur les destinations principales ; il disparaît dans une fiche.
- `Labo` et `Réglages` sont actifs dans le dock lorsqu’ils sont ouverts.
- Les fiches avant/après-match ont un header avec retour 48 dp vers la destination précédente.

## Réglages

- **Équipes** : modifier mes équipes, rivaux explicites, clubs muets, alertes par club.
- **Matchs** : compact, jour de match, aujourd’hui seulement, cotes, forme, rappel T−, anti-spoiler, basse data.
- **Affichage** : haut contraste, daltonien, couleurs par équipe, taille d’affichage.
- **Alertes** : pause 24 h, heures calmes, résumé quotidien, résumé hebdo, préchargement, réarmer les rappels.
- **Données** : import config JSON validé, export archive/config, effacer les caches avec confirmation, diagnostic, état des sources.
- **À propos** : version, source ESPN, non-affiliation, confidentialité.

## Risques et compromis

- Le bandeau 7 jours, le filtre équipes et les modes consomment de la hauteur : le filtre équipe est masqué avec une seule équipe et défile horizontalement au-delà.
- L’exposition des réglages augmente le nombre de nœuds : seule la section active est rendue.
- Les couleurs historiques des graphiques métier ne sont changées que si un token équivalent existe et après contrôle visuel.
- Les assertions statiques d’ordre ancien sont mises à jour pour vérifier le nouvel ordre, sans affaiblir les autres contrôles.
