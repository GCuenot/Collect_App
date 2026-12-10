# Collect_App – acquisition caméra + radar + bracelet

> Nouveau ici ? Commencez par le [guide d'utilisation](GUIDE_UTILISATION.md) (avec captures d'écran). Interface graphique : `python -m gui` (voir [gui/README.md](gui/README.md)).

Version retravaillée du premier prototype (`collector.py` + `align_30hz.py`).
Elle garde ses bonnes idées (Python, un fil par capteur, une horloge commune,
un dossier par session, un mode simulation) et corrige ce qui pouvait fausser
les données ou bloquer l'étiquetage.

## Ce qui change par rapport au premier prototype

| Point | Premier prototype | Version 2 | Pourquoi |
| --- | --- | --- | --- |
| Horloge | `time.time()` (heure murale) | `time.perf_counter_ns()`, en secondes depuis le début de session (`t_s`) | L'heure murale peut être recalée par Windows en pleine session |
| Simulation | Bascule seule en simulation si un capteur manque, sans le noter | Simulation uniquement sur demande (`--simulate`), notée dans `meta.json` et à l'écran | Éviter qu'une session réelle contienne des données inventées sans qu'on le sache |
| Radar | Valeurs inventées (respiration, rythme cardiaque) à 30 Hz | Configuration par le port de commandes, lecture des trames de la démo TI (nuage de points), flux brut conservé | C'est ce que le radar envoie réellement avec la démo « out-of-box » |
| Bracelet | 7 flottants sans compteur ; valeurs par défaut si paquet illisible | Format v1 avec numéro de paquet et horloge du bracelet, paquets bruts gardés, pertes comptées | Détecter les pertes, recaler l'horloge du bracelet, ne jamais inventer de valeur |
| Marqueurs | Aucun | Protocole minuté (bornes automatiques) + commandes clavier (synchronisation, événements, annulation) | C'est la base de l'étiquetage |
| Caméra | Capture et encodage dans le même fil | Deux fils reliés par une file ; images perdues comptées ; vidéo toujours refermée | Une vidéo MP4 non refermée est illisible |
| Export | Tout rééchantillonné sur une grille 30 Hz, tolérance 50 ms | Étiquettes à la fréquence d'origine de chaque capteur + grille 30 Hz optionnelle à tolérance adaptée | Ne pas déformer l'inertiel destiné au modèle Nordic |
| Données personnelles | Identifiant libre | Identifiant pseudonymisé imposé, consentement noté | Exigence du cadre RGPD |

## Installation

```
python -m venv .venv
.venv\Scripts\activate          (Windows)   |   source .venv/bin/activate   (Linux, macOS)
pip install -r requirements.txt
```

Python 3.11 à 3.13.

## Lancer une session

**Sans matériel**, pour tester toute la chaîne :

```
python collector.py --simulate all --duration 60 --protocol protocole_exemple.json --consent-ok
```

**Trouver les ports du radar.** Les documents TI se contredisent sur le rôle
des deux ports COM (« enhanced » et « standard »). Cette commande envoie
`version` sur chaque port : celui qui répond en texte est le port de commandes.

```
python collector.py --list-ports
```

**Session réelle :**

```
python collector.py --subject-id P01 --consent-ok --protocol protocole_exemple.json ^
    --radar-cli COM3 --radar-data COM4 --radar-cfg config\profile_sans_range_profile.cfg ^
    --ble-name Bracelet54 --ble-uuid <uuid> --cam-index 0
```

Options utiles : `--disable radar` (sans radar), `--duration 300` (arrêt automatique),
`--silence-s 5` (alerte si un capteur n'envoie plus rien depuis N secondes),
`--ble-format legacy7f` (ancien format du bracelet).

**Pendant la session**, taper une commande puis Entrée :

| Commande | Effet |
| --- | --- |
| `s` | geste de synchronisation (au moment du geste) |
| `e desequilibre` | événement ponctuel |
| `b escaliers` / `f escaliers` | début / fin d'un segment libre |
| `n` | étape suivante du protocole |
| `u` | annule le dernier marqueur opérateur (sans l'effacer) |
| `st` | état des capteurs |
| `q` | arrêt propre |

## Fichiers d'une session

| Fichier | Contenu |
| --- | --- |
| `meta.json` | participant pseudonymisé, consentement, versions, état de chaque capteur, simulation ou non, pertes |
| `markers.csv` | tous les marqueurs (protocole, opérateur, session) |
| `camera.mp4`, `camera_timestamps.csv` | vidéo et horodatage de chaque image |
| `radar_raw.bin`, `radar_frames.csv`, `radar_points.csv`, `radar_cli.log` | flux brut, une ligne par trame, une ligne par point, échanges de configuration |
| `bracelet_raw.csv`, `bracelet_imu.csv`, `bracelet_events.csv` | paquets bruts, échantillons décodés, connexions et déconnexions |

Toutes les colonnes `t_s` sont sur la même horloge : secondes depuis le début de session.

## Étiqueter et exporter

```
python export_session.py dataset_projet\session_..._P01
```

Produit dans `export/` :
- `labels.json` : segments et événements tirés des marqueurs ;
- `bracelet_labeled.csv`, `radar_frames_labeled.csv`, `camera_frames_labeled.csv` : chaque capteur étiqueté à sa fréquence ;
- `bracelet_nordic.csv` : une classe par ligne, pour Nordic (format exact à confirmer avec Nordic Edge AI Lab) ;
- `labelstudio_bracelet.csv` : signal du bracelet en temps vidéo, pour tester la synchronisation dans Label Studio ;
- `aligned_30hz.csv` / `.parquet` : grille de fusion, avec l'écart en ms entre chaque case et l'échantillon retenu ;
- `export_summary.json` : fréquences mesurées, qualité de l'horloge du bracelet, avertissements.

Les annotations faites à la main (par exemple dans Label Studio) se placent dans
`annotations.json` dans le dossier de session ; elles l'emportent sur les marqueurs.
Format : `{"time_ref": "video", "segments": [{"start_s": 12.0, "end_s": 15.5, "movement": "escaliers"}], "events": [{"t_s": 20.1, "label": "desequilibre"}]}`.
`time_ref` vaut `video` (temps de Label Studio) ou `session`.

## Format des paquets du bracelet (proposition pour le binôme Nordic)

Format `v1`, petit-boutiste :

| Champ | Type | Rôle |
| --- | --- | --- |
| version | u8 | vaut 1 |
| n | u8 | nombre d'échantillons dans le paquet |
| seq | u16 | numéro de paquet, pour compter les pertes |
| t_dev_us | u32 | horloge du bracelet au 1er échantillon, en µs |
| dt_us | u16 | période d'échantillonnage en µs |
| n × (ax, ay, az, gx, gy, gz) | 6 × i16 | valeurs brutes du LSM6DSOX |
| n × ppg_ir | u32 | valeur brute du MAX30101 |

Soit 10 + 16 × n octets. Au-delà de 20 octets, il faut une MTU négociée supérieure
à 23 ; la valeur obtenue est notée dans `meta.json`. La fonction `encode_v1` de
`acq/bracelet.py` sert de référence. `t_dev_us` permet à `export_session.py`
d'enlever la gigue de réception Bluetooth (colonne `t_s_fit`) ; l'estimation de
la dérive demande des sessions de plusieurs minutes.

## Ce qui n'est pas encore vérifié sur le matériel

- **Bracelet** : le chemin Bluetooth réel n'a été testé qu'en simulation. Sous Windows, bleak exige un fil en mode MTA : il tourne ici dans son propre fil, à vérifier une fois l'interface PySide6 ajoutée.
- **Radar** : le décodage suit le document TI de la démo « out-of-box » (en-tête de 40 octets, TLV 1 pour les points, TLV 7 pour SNR et bruit). Il est testé sur de faux ports série et sur la carte IWR6843 AOP : une session de 2 minutes donne 29,75 trames/s, sans trame perdue ni illisible. Non vérifié : la précision des positions et vitesses (à comparer au Demo Visualizer). Le flux brut est conservé pour pouvoir redécoder.
- **Caméra** : l'horodatage est pris à la réception de l'image ; la latence de la caméra reste à mesurer avec le geste de synchronisation.

## Tests

```
python -m pytest -q
```

35 tests réussis, 2 ignorés (le test radar sur faux ports série hors Linux/macOS, le test de fenêtre sans PySide6) : décodage radar et bracelet, comptage des pertes, radar complet sur faux
ports série (Linux et macOS), marqueurs et annulations, priorité des étiquettes,
grille de fusion, recalage de l'horloge du bracelet, commandes clavier, protocole, radar sur faux port série,
caméra simulée, annotations, session simulée de bout en bout avec export.

## Pistes d'évolution (notées, non faites)

- **Étiquetage intégré (objectif du projet)** : l'application doit étiqueter elle-même, avec le plus d'outils pertinents, sans dépendre de Label Studio (qui ne lit pas le radar). Idées : relecture d'une session sur une ligne de temps commune (vidéo, radar, bracelet), création et modification de segments et d'événements, décalage des marqueurs posés en retard, marges de transition réglables.
- **Synchronisation automatique** : calculer le décalage entre capteurs à partir du geste de synchronisation (aujourd'hui seulement noté dans `markers.csv`, sans recalage).
- Marqueur posé en retard : option « il y a X secondes » et réglage des marges de transition entre étapes.
- Dossier d'enregistrement : le demander à chaque session au lieu d'une valeur par défaut mémorisée.
- Pseudonyme et consentement : exigés par l'application (cadre RGPD du premier prototype) mais sans objet pour un projet interne à l'école ; à assouplir.
- Boutons de confirmation Qt en anglais (Yes/No).
- Le test `tests/test_gui.py::test_window_runs_offscreen` efface les réglages enregistrés de l'interface.
- Étiquettes de Label Studio : convertir son export JSON vers `annotations.json` (aujourd'hui à écrire à la main).

## Architecture

![Architecture de Collect_App](docs/img/architecture.png)
