# Wireframes et états — refonte UI 2026-12-22

Référence : `ui-redesign-2026-12-22.md`. Dimensions de contrôle : tuile 360 × 630 dp,
écran 360 × 760 dp. Les blocs sont indicatifs ; le dock est fixe, le contenu défile.

## Tuile — Matchs

```text
┌────────────────────────────────┐
│ mes matchs       sam. 22   ↻  ⤢ │  header
│ 2 live · MAJ 16:04 · santé OK  │
├────────────────────────────────┤
│ sam  dim  lun  mar  mer  jeu  ven│  bandeau 7 jours, 48 dp
│ 22   23   24   25   26   27   28│
├────────────────────────────────┤
│ [Toutes] [PSG] [OM] [Lyon] …    │  filtre équipes, scroll H
├────────────────────────────────┤
│  MINE    RIV    TOP5   EUROPE   │  modes, 48 dp
│ ┌──────────────────────────────┐│
│ │ LIGUE 1 · 21:00              ││
│ │ PSG    —    OM       21:00   ││  hero unique
│ │ Parc des Princes · fiche →   ││
│ └──────────────────────────────┘│
│ ● LIVE 68'  Lyon 1–1 Nice   →   │  si live hors hero
│ À VENIR · 3 matchs              │
│  Marseille – Lens   dim. 17:00  │  lignes 48–52 dp
│  …                              │
│ ▸ Résultats récents (5)      +5 │  replié, 48 dp
├────────────────────────────────┤
│ Matchs  Classements  Labo  Régl.│  dock
└────────────────────────────────┘
```

Règles :

- une seule équipe sélectionnée : rangée de filtre masquée ;
- jour sélectionné : hero et listes filtrés ; aucun match : état vide explicite ;
- le hero est retiré des listes `À venir`, `Live` et `Résultats` ;
- résultats repliés par défaut, dépliables sur place.

## Écran — Matchs

```text
┌ système : mes matchs          ✕ ┐
│ sam. 22 déc. · MAJ 16:04     ↻  │
│ sam  dim  lun  mar  mer  jeu  ven│
│ 22   23   24   25   26   27   28│
│ [Toutes] [PSG] [OM] …           │
│  MINE    RIV    TOP5   EUROPE   │
│ [hero unique]                   │
│ [live hors hero]                │
│ À VENIR                         │
│ …                               │
│ ▸ Résultats récents             │
├────────────────────────────────┤
│ Matchs  Classements  Labo  Régl.│
└────────────────────────────────┘
```

## Écran — Classements

```text
┌ système : mes matchs          ✕ ┐
│ sam. 22 déc. · MAJ 16:04     ↻  │
│ [Ligue 1] [Premier League] …    │
│ ┌──────────────────────────────┐│
│ │ #  Équipe        J V N D +/- Pts│
│ │ 1  PSG          12 9 2 1 +18 29│
│ │    V N V V N                 ││
│ │ 2  OM           12 8 2 2 +12 26│
│ │ …                            ││
│ └──────────────────────────────┘│
│ Légende : V victoire, N nul, D défaite
├────────────────────────────────┤
│ Matchs  Classements  Labo  Régl.│
└────────────────────────────────┘
```

États : chargement, aucun classement, source indisponible. La forme est textuelle et
reste lisible sans couleur. Une seule table est rendue à la fois.

## Écran — Réglages

```text
┌ système : mes matchs          ✕ ┐
│ Réglages                     ↻  │
│ [Équipes][Matchs][Affichage]…   │
│ ┌──────────────────────────────┐│
│ │ Mes équipes          modifier││
│ │ Rivaux explicites   PSG, OM  ││
│ │ Alertes par club      [on]   ││
│ └──────────────────────────────┘│
├────────────────────────────────┤
│ Matchs  Classements  Labo  Régl.│
└────────────────────────────────┘
```

États : section active, import en cours, import invalide avec message, confirmation
d’effacement des caches, diagnostic copié, réglage modifié immédiatement.

## Écran — Labo

```text
┌ système : mes matchs          ✕ ┐
│ Labo                         ↻  │
│ [contenu laboratoire existant]  │
│ …                               │
├────────────────────────────────┤
│ Matchs  Classements  Labo  Régl.│
└────────────────────────────────┘
```

Le contenu métier du laboratoire n’est pas réécrit ; seuls le shell et la navigation
l’entourent.

## Fiche avant-match

```text
┌ système : mes matchs          ✕ ┐
│ ← Retour      PSG – OM       copier│
│ Avant-match · coup d’envoi 21:00   │
│ [scoreboard compact]               │
│ 1  Vue d’ensemble              ▾  │ 48 dp
│ 2  Chiffres et repères         ▸  │
│ 3  Analyses détaillées         ▸  │
│ 4  Infos pratiques             ▸  │
│ … contenu du chapitre ouvert       │
└────────────────────────────────────┘
```

## Fiche après-match

```text
┌ système : mes matchs          ✕ ┐
│ ← Retour      PSG 2–1 OM     copier│
│ Après-match · terminé              │
│ [scoreboard compact]               │
│ 1  Le film du match            ▸  │ 48 dp
│ 2  Mérite & efficacité         ▸  │
│ …                                  │
└────────────────────────────────────┘
```

## Matrice d’états à vérifier

| État | Attendu |
|---|---|
| MINE sans live | hero du jour, à venir, résultats repliés |
| Live hors hero | bandeau live avec score/minute, hors listes |
| Aucun match | état vide explicite, pas de hero vide |
| Jour filtré | hero et listes filtrés ; second tap enlève le filtre |
| Une seule équipe | filtre équipes masqué |
| Classement vide/erreur | message explicite, dock conservé |
| Réglages | une seule section rendue, libellés FR/EN, actions 48 dp |
| Import invalide | message d’erreur, configuration inchangée |
| Fiche pré/post | retour fonctionnel, pas de fuite de cache |
| Source en erreur | fraîcheur/état visible sans bloquer la navigation |
