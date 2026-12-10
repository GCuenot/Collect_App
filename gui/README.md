# Interface graphique

Une fenêtre, trois écrans : **préparation** (participant, protocole, capteurs),
**acquisition** (état des capteurs, courbes et images en direct, protocole,
marqueurs, journal) et **bilan** (résumé, ouverture du dossier, export).

```
pip install -r requirements.txt
python -m gui --demo     # données inventées : ni matériel, ni code d'acquisition
python -m gui            # avec le code d'acquisition actuel (collector.py + acq/)
```

Les réglages (pseudonyme, ports, fichiers) sont mémorisés d'une ouverture à l'autre.

## Raccourcis pendant l'acquisition

| Touche | Action |
| --- | --- |
| S | marqueur de synchronisation, au moment du geste |
| E | événement ponctuel (menu des événements du protocole, ou « Autre… ») |
| B / F | début / fin d'un segment libre (nom choisi dans la liste) |
| N | étape suivante du protocole |
| Ctrl+Z | annule le dernier marqueur (sans l'effacer du fichier) |

## Indépendance vis-à-vis du code d'acquisition

```
gui/
  contract.py           le contrat : ce que l'interface attend d'un code d'acquisition
  window.py, pages.py,  l'interface ; ne connaissent QUE contract.py
  widgets.py, theme.py
  demo_backend.py       un backend de démonstration, autonome
  collectapp_backend.py l'adaptateur vers collector.py + acq/ (seul fichier qui les importe)
```

Le test `test_gui_independent_of_acquisition_code` vérifie qu'aucun autre fichier
de `gui/` n'importe `collector` ou `acq`.

**Pour brancher le code du groupe synchronisation**, il suffit d'écrire une classe
qui hérite de `contract.Backend` (une douzaine de méthodes, toutes décrites dans
`contract.py`), sur le modèle de `collectapp_backend.py`, puis de la choisir dans
`gui/__main__.py`. Le formulaire des capteurs, les vues en direct et les états
sont construits à partir de ce que le backend décrit (`device_specs`, `view_specs`) :
l'interface n'a pas à être modifiée.

Les règles du contrat :
- aucune méthode ne bloque plus de quelques millisecondes (l'interface les appelle 4 à 20 fois par seconde) ;
- le backend n'importe pas Qt ;
- une erreur de réglage remonte en `ValueError` avec un message lisible par l'opérateur.

## Ce qui reste à faire

- Valider l'affichage avec les vrais capteurs (le rendu a été vérifié en simulation et avec des capteurs absents).
- Les courbes du bracelet affichent les valeurs brutes : à convertir en g et en °/s quand la pleine échelle sera connue.
- Pas encore de relecture d'une session enregistrée.
