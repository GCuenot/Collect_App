# Collect_App

**Acquisition synchronisée caméra + radar 60 GHz + bracelet inertiel, et étiquetage des données, pour constituer un jeu de données de mouvements humains.**

![Python](https://img.shields.io/badge/python-3.11%20à%203.13-blue) ![Plateforme](https://img.shields.io/badge/testé%20sous-Windows-lightgrey) ![Tests](https://img.shields.io/badge/tests-35%20réussis-brightgreen)

Collect_App enregistre en même temps trois capteurs pendant qu'une personne réalise des mouvements
(debout, marche, course, chute simulée…). Elle les place sur une horloge commune, guide l'opérateur
avec un protocole minuté et des marqueurs, puis exporte des fichiers étiquetés prêts pour
l'entraînement de modèles.

> **Pour utiliser l'application**, le [guide d'utilisation](GUIDE_UTILISATION.md) décrit chaque écran, avec des captures.
> Ce README s'adresse plutôt à qui veut comprendre, installer ou faire évoluer le projet.

## Sommaire

1. [Objectif](#objectif)
2. [Fonctionnalités](#fonctionnalités)
3. [Matériel](#matériel)
4. [Architecture](#architecture)
5. [Installation](#installation)
6. [Démarrage rapide](#démarrage-rapide)
7. [Données produites](#données-produites)
8. [Choix techniques](#choix-techniques)
9. [Format des paquets du bracelet](#format-des-paquets-du-bracelet)
10. [État de validation](#état-de-validation)
11. [Tests](#tests)
12. [Feuille de route](#feuille-de-route)
13. [Structure du dépôt](#structure-du-dépôt)
14. [Données personnelles](#données-personnelles)

## Objectif

Constituer un **jeu de données multimodal étiqueté** : pour chaque instant d'une session, savoir ce
que voient la caméra, le radar et le bracelet, et quel mouvement est en cours. Deux exigences
guident la conception :

- **des données fiables** : une seule horloge, aucune valeur inventée en silence, pertes comptées, flux bruts conservés pour pouvoir redécoder ;
- **un étiquetage fait dans l'application** : les marqueurs posés pendant l'acquisition donnent les étiquettes ; à terme, on doit pouvoir les relire et les corriger dans l'application, avec les trois capteurs visibles, y compris le radar, qu'un outil généraliste comme Label Studio ne sait pas afficher (voir la [feuille de route](#feuille-de-route)).

## Fonctionnalités

| Domaine | Ce que fait l'application |
| --- | --- |
| **Acquisition** | Un fil d'exécution par capteur, horloge commune (`t_s`), simulation de chaque capteur à la demande (toujours signalée), alertes si un capteur tombe en erreur ou n'envoie plus rien |
| **Protocole** | Étapes minutées décrites en JSON (consigne, durée, type), marqueurs de début et de fin posés automatiquement |
| **Marqueurs opérateur** | Synchronisation, événements ponctuels, segments libres, notes, annulation (tracée, jamais effacée) |
| **Interface graphique** | Préparation (participant, protocole, capteurs, aperçu de la caméra), acquisition en direct (courbes, image, nuage de points, protocole, journal), bilan et export |
| **Export** | Étiquettes appliquées à chaque capteur à sa fréquence d'origine, export pour Nordic Edge AI Lab, export pour Label Studio, grille de fusion à 30 Hz, rapport d'avertissements ; corrections manuelles possibles via `annotations.json` |
| **Ligne de commande** | Tout est aussi utilisable sans interface (`collector.py`, `export_session.py`) |

![Écran d'acquisition](docs/img/gui_05_acquisition.png)

## Matériel

| Capteur | Modèle | Liaison | Données |
| --- | --- | --- | --- |
| Caméra | Webcam USB (OpenCV) | USB | vidéo MP4 + horodatage de chaque image |
| Radar | TI IWR6843 AOP, démo « out-of-box » | 2 ports série (commandes 115 200 bauds, données 921 600 bauds) | nuage de points : x, y, z, vitesse radiale, SNR |
| Bracelet | nRF54L15 avec LSM6DSOX et MAX30101 | Bluetooth LE (bleak) | accéléromètre, gyroscope, PPG |

## Architecture

![Architecture de Collect_App](docs/img/architecture.png)

| Module | Rôle |
| --- | --- |
| `collector.py` | Session d'acquisition : dossier, capteurs, surveillance, `meta.json` ; point d'entrée en ligne de commande |
| `acq/common.py` | Horloge de session, écriture CSV, classe de base des capteurs |
| `acq/camera.py`, `acq/radar.py`, `acq/bracelet.py` | Un capteur chacun : lecture, décodage, simulation |
| `acq/markers.py` | Marqueurs, protocole, commandes clavier |
| `export_session.py` | Marqueurs et annotations → étiquettes ; fichiers d'export |
| `gui/` | Interface PySide6. Seul `gui/collectapp_backend.py` connaît le code d'acquisition, à travers le contrat de `gui/contract.py` (voir [gui/README.md](gui/README.md)) |

## Installation

Prérequis : **Python 3.11 à 3.13** (3.12 recommandé).

```
python -m venv .venv
.venv\Scripts\activate             # Windows
source .venv/bin/activate          # Linux, macOS
pip install -r requirements.txt
python -m pytest -q                # vérification
```

Dépendances principales : OpenCV, NumPy, pandas, pyarrow, bleak, pyserial, PySide6, pyqtgraph.

## Démarrage rapide

```
python -m gui --demo     # découvrir l'interface avec des données inventées, sans matériel
python -m gui            # interface avec les vrais capteurs (ou simulés, au choix)
```

En ligne de commande :

```
# toute la chaîne en simulation, 60 s
python collector.py --simulate all --duration 60 --protocol protocole_exemple.json --consent-ok

# repérer le port de commandes du radar (celui qui répond en texte à « version »)
python collector.py --list-ports

# session réelle, radar seul
python collector.py --subject-id P01 --consent-ok --protocol protocole_exemple.json ^
    --radar-cli COM3 --radar-data COM4 --radar-cfg config\profile_sans_range_profile.cfg ^
    --disable bracelet,camera

# étiquettes et fichiers d'export d'une session
python export_session.py dataset_projet\session_<date>_P01
```

Pendant une session en ligne de commande : `s` synchronisation, `e <nom>` événement, `b <nom>` / `f <nom>`
segment libre, `m <texte>` note, `n` étape suivante, `u` annuler, `st` état, `q` arrêt. Le détail des
options (`python collector.py -h`) et de l'interface est dans le [guide d'utilisation](GUIDE_UTILISATION.md).

## Données produites

Chaque session crée `dataset_projet/session_<AAAAMMJJ_HHMMSS>_<participant>/` (heure UTC). Toutes les colonnes
`t_s` sont exprimées en secondes depuis le début de la session, sur la même horloge.

| Fichier | Contenu |
| --- | --- |
| `meta.json` | participant, état et pertes de chaque capteur, simulation ou non, versions, protocole ; `complete: true` si la session s'est terminée proprement |
| `markers.csv` | marqueurs du protocole, de l'opérateur et de la session |
| `camera.mp4`, `camera_timestamps.csv` | vidéo et horodatage de chaque image |
| `radar_raw.bin`, `radar_frames.csv`, `radar_points.csv`, `radar_cli.log` | flux brut, une ligne par trame, une ligne par point, échanges de configuration |
| `bracelet_raw.csv`, `bracelet_imu.csv`, `bracelet_events.csv` | paquets bruts, échantillons décodés, connexions |

L'export écrit dans `export/` :

| Fichier | Contenu |
| --- | --- |
| `labels.json` | segments et événements retenus |
| `*_labeled.csv` | chaque capteur étiqueté à sa fréquence d'origine |
| `bracelet_nordic.csv` | inertiel du bracelet, une classe par ligne, pour Nordic Edge AI Lab (format à confirmer) |
| `labelstudio_bracelet.csv` | signal du bracelet en temps vidéo, pour Label Studio |
| `aligned_30hz.csv` / `.parquet` | grille de fusion à 30 Hz, avec l'écart en ms entre chaque case et l'échantillon retenu |
| `export_summary.json` | fréquences mesurées, qualité de l'horloge du bracelet, avertissements |

**Priorité des étiquettes**, de la plus faible à la plus forte : étapes du protocole, segments libres de
l'opérateur, annotations manuelles. Ces dernières se placent dans `annotations.json`, dans le dossier de
session, puis l'on relance l'export :

```json
{"time_ref": "session",
 "segments": [{"start_s": 12.0, "end_s": 15.5, "movement": "escaliers"}],
 "events":   [{"t_s": 20.1, "label": "desequilibre"}]}
```

`time_ref` vaut `session` (temps de la session) ou `video` (temps compté depuis la première image, comme dans Label Studio).

## Choix techniques

Collect_App remplace un premier prototype (`collector.py` + `align_30hz.py`). Elle en garde les bonnes idées
(Python, un fil par capteur, une horloge commune, un dossier par session, un mode simulation) et corrige ce
qui pouvait fausser les données ou bloquer l'étiquetage.

| Point | Premier prototype | Collect_App | Raison |
| --- | --- | --- | --- |
| Horloge | `time.time()` (heure murale) | `time.perf_counter_ns()`, secondes depuis le début de session | L'heure murale peut être recalée par le système en pleine session |
| Simulation | Bascule seule en simulation si un capteur manque, sans le noter | Uniquement sur demande, notée dans `meta.json` et à l'écran | Une session réelle ne doit jamais contenir de données inventées à l'insu de l'opérateur |
| Radar | Valeurs inventées à 30 Hz | Configuration par le port de commandes, décodage des trames TI, flux brut conservé | C'est ce que le radar envoie réellement |
| Bracelet | 7 flottants sans compteur, valeurs par défaut si paquet illisible | Format v1 avec numéro de paquet et horloge du bracelet ; paquets bruts gardés | Compter les pertes, recaler l'horloge, ne jamais inventer de valeur |
| Marqueurs | Aucun | Protocole minuté et marqueurs opérateur | Base de l'étiquetage |
| Caméra | Capture et encodage dans le même fil | Deux fils reliés par une file ; images perdues comptées ; vidéo toujours refermée | Une vidéo MP4 non refermée est illisible |
| Export | Tout rééchantillonné à 30 Hz, tolérance 50 ms | Étiquettes à la fréquence d'origine ; grille 30 Hz optionnelle à tolérance adaptée | Ne pas déformer l'inertiel destiné au modèle |

## Format des paquets du bracelet

Format `v1` proposé pour le firmware du bracelet, petit-boutiste, 10 + 16 × n octets :

| Champ | Type | Rôle |
| --- | --- | --- |
| version | u8 | vaut 1 |
| n | u8 | nombre d'échantillons dans le paquet |
| seq | u16 | numéro de paquet, pour compter les pertes |
| t_dev_us | u32 | horloge du bracelet au premier échantillon, en µs |
| dt_us | u16 | période d'échantillonnage, en µs |
| n × (ax, ay, az, gx, gy, gz) | 6 × i16 | valeurs brutes du LSM6DSOX |
| n × ppg_ir | u32 | valeur brute du MAX30101 |

Au-delà de 20 octets, il faut une MTU négociée supérieure à 23 ; la valeur obtenue est notée dans `meta.json`.
La fonction `encode_v1` de `acq/bracelet.py` sert de référence. `t_dev_us` permet à l'export de retirer la gigue
de réception Bluetooth (colonne `t_s_fit`) ; l'estimation de la dérive demande des sessions de plusieurs minutes.
L'ancien format (7 flottants) reste lisible avec `--ble-format legacy7f`.

## État de validation

| Élément | État |
| --- | --- |
| Chaîne complète en simulation (acquisition, marqueurs, export) | Vérifiée, tests automatiques |
| Radar IWR6843 AOP réel | Vérifié : session de 2 min à 29,75 trames/s, aucune trame perdue ni illisible ; erreur de configuration détectée (`Exception` de la carte) |
| Précision des positions et vitesses du radar | Non vérifiée (à comparer au Demo Visualizer de TI) |
| Session radar longue (30 min) | Non faite |
| Caméra réelle | Ouverture et aperçu vérifiés sur une webcam ; enregistrement réel et latence non mesurés |
| Bracelet en Bluetooth réel | Non testé (simulation uniquement) ; firmware au format v1 à faire |
| Interface graphique | Vérifiée en simulation, sans écran (tests automatiques et captures) |
| Plateformes | Développé et testé sous Windows ; macOS et Linux non vérifiés |

Limites connues :

- **bracelet mal réglé** : avec un UUID de caractéristique faux, l'application réessaie la connexion sans fin (état « reconnexion ») sans lever d'erreur ; le détail est dans `bracelet_events.csv` ;
- **Label Studio** : l'export suppose que la vidéo est lue à sa cadence réelle ; si la webcam capture moins vite que la cadence demandée, le temps vidéo de Label Studio se décale ;
- **arrêt brutal** : une session interrompue sans `q` ni bouton Arrêter garde ses CSV, mais `camera.mp4` est illisible et `complete` vaut `false` ;
- **durée de session** : `duration_s` inclut le temps de fermeture des fichiers après l'arrêt (quelques dixièmes de seconde à quelques secondes).

## Tests

```
python -m pytest -q
```

37 tests, sans matériel (35 réussis et 2 ignorés selon l'environnement) : décodage radar et bracelet, comptage
des pertes, radar complet sur faux ports série, marqueurs et annulations, protocole, commandes clavier, priorité
des étiquettes, grille de fusion, recalage de l'horloge du bracelet, caméra simulée, annotations, session simulée
de bout en bout avec export, interface graphique. Le test de la fenêtre est ignoré si PySide6 n'est pas installé ;
le test radar sur pseudo-terminal ne tourne que sous Linux et macOS.

> **Attention** : `tests/test_gui.py::test_window_runs_offscreen` efface puis remplace les réglages enregistrés
> de l'interface (pseudonyme, dossier, ports). Après l'avoir lancé, vérifier les réglages au prochain `python -m gui`.

## Feuille de route

- **Étiquetage intégré** : relecture d'une session sur une ligne de temps commune (vidéo, radar, bracelet), création et correction des segments et des événements, contrôles de cohérence. Un premier écran est en cours de développement et de test sur une branche séparée.
- **Synchronisation automatique** : détecter le geste de synchronisation sur chaque capteur et en déduire le décalage entre capteurs (aujourd'hui seulement noté dans `markers.csv`).
- **Fiabilité** : erreur explicite quand le bracelet ne peut pas se connecter, durée de session mesurée au moment de l'arrêt, réglages de l'interface protégés pendant les tests.
- **Export Label Studio** : convertir le temps vidéo via le numéro d'image.
- **Matériel** : validation du bracelet réel, session radar de 30 minutes, mesure de la latence de la caméra.

## Structure du dépôt

```
collector.py              acquisition (ligne de commande)
export_session.py         étiquettes et fichiers d'export
protocole_exemple.json    protocole d'exemple
acq/                      un module par capteur, marqueurs, briques communes
gui/                      interface graphique (PySide6, pyqtgraph)
config/                   configurations du radar TI
tests/                    tests automatiques (pytest)
docs/img/                 captures et schéma d'architecture
GUIDE_UTILISATION.md      guide d'utilisation illustré
```

## Données personnelles

Les sessions contiennent la vidéo et les signaux physiologiques de personnes réelles. Le dossier
`dataset_projet/` est exclu du dépôt (`.gitignore`) et ne doit jamais être publié. L'application impose un
identifiant pseudonymisé (`P01`, `P02`…) et note dans `meta.json` si le consentement a été confirmé.
