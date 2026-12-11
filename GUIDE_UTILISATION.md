# Guide d'utilisation – Collect_App

Ce guide explique à quoi sert l'application, comment mener une session
d'acquisition de bout en bout (par l'interface graphique ou en ligne de commande)
et comment récupérer les données étiquetées. Il ne suppose aucune connaissance du
code. Les détails techniques (format des paquets du bracelet, colonnes des fichiers)
sont dans le [README](README.md).

**Sur les images.** Les captures de l'interface graphique sont celles de la vraie
fenêtre, enregistrées avec des capteurs **simulés** (aucun capteur n'était branché).
Les images du terminal reproduisent le texte réellement affiché par l'application,
avec les commandes tapées en vert.

## Sommaire

1. [À quoi sert l'application](#1-à-quoi-sert-lapplication)
2. [Ce qui fonctionne et ses limites](#2-ce-qui-fonctionne-et-ses-limites)
3. [Installation](#3-installation-une-seule-fois)
4. [Interface graphique](#4-interface-graphique)
5. [Ligne de commande](#5-ligne-de-commande)
6. [Où sont les données](#6-où-sont-les-données)
7. [Étiqueter et exporter](#7-étiqueter-et-exporter)
8. [Problèmes courants](#8-problèmes-courants)
9. [Glossaire](#9-glossaire)

## 1. À quoi sert l'application

Collect_App enregistre **en même temps** trois capteurs pendant qu'un participant
bouge devant eux :

| Capteur | Ce qu'il mesure | Fichier principal |
| --- | --- | --- |
| Caméra | Vidéo du participant (sert de référence pour étiqueter) | `camera.mp4` |
| Radar TI IWR6843 (60 GHz) | Nuage de points : position et vitesse des objets en mouvement | `radar_points.csv` |
| Bracelet nRF54L15 (Bluetooth) | Accéléromètre, gyroscope et PPG (pouls) | `bracelet_imu.csv` |

Tous les capteurs partagent **une seule horloge** (colonne `t_s`, en secondes
depuis le début de la session) : on peut donc comparer ce qu'ils voient au même
instant. L'opérateur ajoute des **marqueurs** (début de marche, chute simulée, etc.)
qui servent ensuite à **étiqueter** les données pour entraîner un modèle.

```
Branchement du matériel -> Session (interface ou collector.py) -> Export -> Données étiquetées
```

![Architecture de Collect_App](docs/img/architecture.png)

## 2. Ce qui fonctionne et ses limites

**Fonctionne et est testé :**
- enregistrement synchronisé des trois capteurs (en simulation ; le radar aussi sur la vraie carte) ;
- protocole minuté avec instructions et marqueurs automatiques ;
- marqueurs manuels, au clavier ou par boutons ;
- alertes : capteur en erreur, capteur silencieux, protocole invalide ;
- export étiqueté par capteur, sortie pour Nordic, sortie pour Label Studio, grille de fusion à 30 Hz ;
- relecture d'une session et correction des étiquettes dans l'interface (section 4.4) ;
- 51 tests automatiques.

> **Important : l'application n'a jamais été testée avec une vraie caméra ni avec le vrai
> bracelet.** Seul le radar a été essayé sur le matériel réel. La caméra et le bracelet
> n'ont été utilisés qu'en simulation (données inventées) : leur comportement réel
> (connexion Bluetooth, latence de la caméra, pertes de paquets) est inconnu.

**Pas encore validé ou absent :**
- le Bluetooth du bracelet n'a été testé qu'en simulation ; le firmware du bracelet doit encore envoyer le format v1 ;
- la caméra réelle et sa latence ne sont pas mesurées ;
- l'écran de relecture (section 4.4) est récent : il n'a été essayé que sur des sessions simulées ;
- la synchronisation entre capteurs n'est pas automatique : le geste de synchronisation est enregistré mais pas encore exploité pour recaler ;
- l'interface graphique n'a été vérifiée qu'en simulation et avec des capteurs absents ;
- les courbes du bracelet affichent des valeurs brutes (pas encore en g ni en °/s) ;
- le format d'export Nordic est à confirmer avec Nordic Edge AI Lab.

## 3. Installation (une seule fois)

Prérequis : **Python 3.11 à 3.13** (3.12 recommandé) et le matériel branché en USB.
L'application a été développée et testée sous **Windows** uniquement ; macOS et Linux
n'ont pas été vérifiés (les commandes ci-dessous s'y adaptent : `source .venv/bin/activate`).

`python -m venv .venv` crée un dossier `.venv` (dans le dossier du projet) qui contient
une copie isolée de Python ; `activate` l'utilise pour la fenêtre de commandes en cours ;
`pip install` y installe alors les bibliothèques de `requirements.txt` sans toucher au
Python du système. Ce dossier n'est pas publié sur GitHub : chacun le crée chez soi.

```
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```

Vérification : `python -m pytest -q` doit se terminer par « passed ».

![Résultat des tests](docs/img/cli_01_tests.png)

## 4. Interface graphique

```
python -m gui            # avec les vrais capteurs (ou simulés, au choix dans l'écran de préparation)
python -m gui --demo     # données inventées : pour découvrir l'interface sans rien brancher
```

Une seule fenêtre, trois écrans qui se suivent : **préparation**, **acquisition**,
**bilan**, et un quatrième, la **relecture**, qu'on ouvre depuis le bilan ou depuis la préparation. Les réglages (pseudonyme, ports, fichiers, capteurs activés ou simulés)
sont mémorisés d'une ouverture à l'autre.

### 4.1 Écran de préparation

![Écran de préparation](docs/img/gui_01_preparation.png)

À gauche :
- **Participant** : identifiant de la session, case de consentement, dossier où seront créées les sessions.
- **Protocole** : fichier JSON des étapes. Dès qu'un protocole est choisi, la liste des étapes et la durée totale s'affichent ; la croix `✕` retire le protocole (marqueurs manuels seulement).

À droite, un bloc par capteur :
- **Activé** : le capteur est utilisé ou non ;
- **Simulé** : données inventées, notées comme telles dans la session ;
- les réglages propres au capteur (index de la caméra, avec un bouton **Aperçu** qui ouvre l'image en direct pour vérifier que c'est la bonne ; ports et fichier de configuration du radar, avec `↻` pour relancer la recherche des ports ; nom, adresse et UUID du bracelet).

Un capteur « simulé » masque ses réglages, puisqu'ils ne servent pas :

![Capteurs simulés](docs/img/gui_04_preparation_simulation.png)

Le bouton **Démarrer la session** vérifie les réglages, crée le dossier de la session
et passe à l'écran d'acquisition. Une erreur de réglage (protocole invalide, aucun
capteur actif…) s'affiche en rouge en bas du formulaire, sans rien créer.

### 4.2 Écran d'acquisition

![Écran d'acquisition](docs/img/gui_05_acquisition.png)

De haut en bas :

1. **Bandeau** : nom de la session, voyant « ENREGISTREMENT » qui clignote, durée écoulée, bouton **Arrêter**.
2. **Une carte par capteur** : état (simulé, actif, erreur), cadence mesurée en Hz et nombre de pertes.
3. **Vues en direct** : accélération et PPG du bracelet (environ 10 dernières secondes), image de la caméra, nuage de points du radar vu de dessus (bleu : s'approche, orange : s'éloigne, gris : immobile).
4. **Étape du protocole** : numéro, nom, consigne à donner au participant, temps restant, barre de progression et étape suivante. Une étape sans durée attend l'opérateur.
5. **Marqueurs** : les boutons posent les mêmes marqueurs que les commandes clavier (tableau ci-dessous).
6. **Journal** : tout ce qui se passe, daté (blanc : information, bleu : marqueur posé, jaune : avertissement, rouge : erreur).

| Bouton | Touche | Effet |
| --- | --- | --- |
| Synchronisation | `S` | geste de synchronisation, au moment exact du geste |
| Événement… | `E` | événement ponctuel : un menu propose ceux du protocole, ou « Autre… » |
| Étape suivante | `N` | termine l'étape en cours |
| Annuler | `Ctrl+Z` | annule le dernier marqueur (il reste dans le fichier, marqué annulé) |
| Début / Fin | `B` / `F` | début et fin d'un segment libre, nommé dans la zone de saisie (activité imprévue) |

![Menu des événements](docs/img/gui_06_menu_evenement.png)

**Capteur en erreur.** Si un capteur ne démarre pas ou tombe en panne, sa carte passe
en rouge avec la raison, le journal l'indique, et la session **continue sans lui**.
Ici, le radar est réglé en mode réel sans ports :

![Capteur en erreur](docs/img/gui_11_capteur_en_erreur.png)

**Arrêter.** Le bouton **Arrêter** demande une confirmation, puis ferme proprement
tous les fichiers. À utiliser plutôt que de fermer la fenêtre (fermer la fenêtre en
cours de session demande aussi confirmation).

![Confirmation d'arrêt](docs/img/gui_07_confirmer_arret.png)

### 4.3 Écran de bilan

![Écran de bilan](docs/img/gui_08_bilan.png)

Il résume la session : identifiant, durée, nombre de marqueurs, une carte par capteur
(mesures, pertes) et les **points d'attention** (données simulées, capteur en erreur,
pertes…). Quatre actions :

- **Ouvrir le dossier** de la session dans l'explorateur ;
- **Exporter et étiqueter** : produit le dossier `export/` (voir section 7) ; le résultat s'affiche dans la fenêtre, avertissements compris ;
- **Relire et étiqueter** : ouvre la session dans l'écran de relecture (section 4.4) ;
- **Nouvelle session** : retour à l'écran de préparation.

![Bilan après export](docs/img/gui_09_bilan_export.png)

Quand un capteur a échoué, le bilan le dit clairement :

![Bilan avec avertissements](docs/img/gui_12_bilan_avec_avertissements.png)

### 4.4 Écran de relecture : étiqueter et corriger

On y arrive par le bouton **Relire et étiqueter** du bilan, ou par celui de l'écran de préparation
pour rouvrir une session plus ancienne (le dossier de la session est demandé).

![Écran de relecture](docs/img/gui_13_relecture.png)

L'écran montre, calés sur **la même ligne de temps** : l'image de la vidéo, les points du radar
(vus de dessus, les 0,3 s qui précèdent le curseur), l'accélération et le PPG du bracelet, et en bas la
**ligne des étiquettes** : un bloc coloré par segment, un trait rouge par événement. Les mêmes couleurs sont rappelées en fond, derrière les courbes du bracelet. Le trait blanc est le
curseur : on le fait glisser, on clique sur une courbe, ou on utilise les flèches (±0,1 s, avec Maj ±1 s ; avec Ctrl, saut au début ou à la fin de segment, ou à l'événement, suivant ou précédent) ;
`Espace` lance ou arrête la lecture, le bouton **×1** change la vitesse (×0,25 à ×2). La molette zoome la
ligne de temps.

Les étiquettes de départ sont celles des marqueurs de la session (protocole et opérateur). On peut ensuite :

| Action | Comment |
| --- | --- |
| Choisir une classe | clic dans la liste **Classes** ou touches `1` à `9` ; **+ Nouvelle classe…** en ajoute une |
| Créer un segment | `I` au début, déplacer le curseur, `O` à la fin : le segment prend la classe choisie |
| Déplacer ou redimensionner | faire glisser un bloc ou son bord sur la ligne des étiquettes |
| Couper un segment en deux | curseur dans le segment, `S` |
| Changer la classe d'un segment | curseur dans le segment, choisir la classe, `R` |
| Ajouter un événement | `E` au curseur ; on le déplace ensuite en le faisant glisser (utile pour un marqueur posé en retard) |
| Supprimer | `Suppr` (segment sous le curseur), `Maj+Suppr` (événement le plus proche) |
| Annuler, rétablir | `Ctrl+Z`, `Ctrl+Y` |
| Enregistrer | bouton **Enregistrer** ou `Ctrl+S` |

La carte **Contrôles** signale les problèmes (segments qui se chevauchent, segments de moins de 0,3 s,
étiquettes en dehors de la session) et donne le temps étiqueté par classe, utile pour équilibrer le jeu de données. Le bouton **Exporter** enregistre puis lance l'export.

**Enregistrement.** Les étiquettes sont écrites dans `annotations.json`, dans le dossier de la session, avec
`"replace_markers": true` : à l'export, elles **remplacent** celles déduites de `markers.csv` (qui, lui, n'est
jamais modifié). Si un `annotations.json` existait déjà, il est copié en `annotations.json.bak` avant d'être
remplacé. Quand des segments se chevauchent, le plus récemment commencé l'emporte. À l'ouverture, les chevauchements
entre étapes du protocole, segments de l'opérateur et annotations existantes sont résolus selon leur priorité
habituelle (section 7), pour que l'export donne les mêmes étiquettes qu'avant la relecture.

## 5. Ligne de commande

Tout ce que fait l'interface se fait aussi avec `collector.py` (acquisition) et
`export_session.py` (export). La ligne de commande est utile pour automatiser, ou
quand l'interface n'est pas installée. Toutes les options :

![Aide de collector.py](docs/img/cli_13_aide.png)

### 5.1 Essayer sans matériel

```
python collector.py --simulate all --duration 60 --protocol protocole_exemple.json --consent-ok
```

Les données sont **inventées** et notées comme telles dans `meta.json`.

### 5.2 Avant une vraie session

1. Choisir un identifiant de participant (`P01`, `P02`… : lettres, chiffres, `_` ou `-`).
2. Brancher le radar et la caméra, allumer le bracelet.
3. Trouver les ports du radar :

```
python collector.py --list-ports
```

![Recherche des ports du radar](docs/img/cli_02_ports.png)

Le port qui répond en texte à la commande `version` est le **port de commandes**
(`--radar-cli`) ; l'autre est le **port de données** (`--radar-data`). Sur la carte
utilisée pendant les essais, le port « Enhanced » (COM3) est le port de commandes et
le port « Standard » (COM4) le port de données ; les numéros changent d'un PC à
l'autre. Si `--list-ports` affiche « non ouvert », un autre programme (par exemple
le Demo Visualizer de TI) utilise le port : le fermer d'abord.

### 5.3 Lancer une session

Radar seul (le seul capteur réel déjà validé) :

```
python collector.py --subject-id P01 --consent-ok --protocol protocole_exemple.json ^
    --radar-cli COM3 --radar-data COM4 --radar-cfg config\profile_sans_range_profile.cfg ^
    --disable bracelet,camera
```

Avec tous les capteurs, ajouter `--ble-name <nom> --ble-uuid <uuid> --cam-index 0` et retirer `--disable`.
Options utiles : `--duration 300` (arrêt automatique), `--simulate radar` (simule un seul capteur),
`--status-every 10` (fréquence de l'état affiché), `--silence-s 5` (délai avant l'alerte « aucune donnée »).

Au démarrage, l'application affiche le dossier de la session, avertit des flux simulés
ou du consentement manquant, annonce la première étape et rappelle les commandes :

![Démarrage d'une session](docs/img/cli_03_demarrage.png)

### 5.4 Pendant la session

L'état des capteurs s'affiche toutes les 10 s avec l'étape en cours. L'**opérateur**
tape une commande puis Entrée :

| Commande | Effet |
| --- | --- |
| `s` | geste de synchronisation (au moment exact du geste) |
| `e desequilibre` | événement ponctuel |
| `b escaliers` puis `f escaliers` | début puis fin d'un segment libre |
| `m texte` | note libre |
| `n` | étape suivante du protocole |
| `u` | annuler le dernier marqueur opérateur |
| `st` | état des capteurs |
| `q` | arrêt propre (plutôt que fermer la fenêtre) |
| `h` | aide |

Exemple réel : synchronisation, événement, segment libre, note, annulation, état, étape
suivante, arrêt. Un marqueur annulé n'est pas effacé : l'annulation est un nouveau marqueur.

![Commandes pendant une session](docs/img/cli_04_commandes.png)

Le **geste de synchronisation** (trois tapes franches du poignet sur la cuisse, face
aux capteurs) se fait au début et à la fin : il laisse une trace visible sur tous les
capteurs et permet de vérifier leur alignement.

### 5.5 Le protocole

`protocole_exemple.json` décrit les étapes (synchronisation, debout, marche, course sur
place, synchronisation finale). Pour un autre scénario, copier ce fichier et modifier
la liste `steps` : `label` (nom de l'étape), `duration_s` (durée, ou `null` pour
attendre l'opérateur), `instruction` (consigne affichée), `kind` (`segment`, `sync` ou `pause`).

![Protocole d'exemple](docs/img/cli_12_protocole.png)

### 5.6 Alertes et erreurs

- **Capteur silencieux.** Si un capteur en acquisition n'envoie plus rien pendant 5 s, une alerte s'affiche une fois et une note est ajoutée à `markers.csv`. Exemple avec les ports du radar inversés :

![Alerte capteur silencieux](docs/img/cli_05_silence.png)

- **Capteur en erreur, protocole ou identifiant invalides.** Le message dit quoi corriger. Un protocole ou un identifiant invalide arrête le lancement **sans créer de dossier**. Un capteur absent n'arrête pas la session :

![Messages d'erreur](docs/img/cli_06_erreurs.png)

## 6. Où sont les données

Chaque session crée un dossier `dataset_projet\session_AAAAMMJJ_HHMMSS_<participant>\`
(heure UTC) :

![Contenu d'un dossier de session](docs/img/cli_07_dossier.png)

| Fichier | Contenu |
| --- | --- |
| `meta.json` | carte d'identité de la session (voir ci-dessous) |
| `markers.csv` | tous les marqueurs : protocole, opérateur, session |
| `camera.mp4`, `camera_timestamps.csv` | vidéo et horodatage de chaque image |
| `radar_raw.bin`, `radar_frames.csv`, `radar_points.csv`, `radar_cli.log` | flux brut, une ligne par trame, une ligne par point, échanges de configuration |
| `bracelet_raw.csv`, `bracelet_imu.csv`, `bracelet_events.csv` | paquets bruts, échantillons décodés, connexions et déconnexions |
| `export/` | fichiers produits par l'export (section 7) |

Un capteur désactivé ou en erreur n'a pas de fichiers. **`meta.json`** indique le participant,
le consentement, l'état de chaque capteur, s'il était simulé, les pertes, et surtout
`"complete": true` quand la session s'est terminée proprement. **Une session n'est exploitable
que si `complete` vaut `true`.**

![meta.json](docs/img/cli_08_meta.png)

`markers.csv` : une ligne par marqueur, `t_s` sur la même horloge que les capteurs. Ici, le
`cancel` (marqueur 10) désigne le marqueur 7 grâce à `ref_id` :

![markers.csv](docs/img/cli_09_markers.png)

**Ce dossier n'est jamais publié sur GitHub** (données personnelles, exclu par `.gitignore`).

## 7. Étiqueter et exporter

Dans l'interface : bouton **Exporter et étiqueter** de l'écran de bilan. En ligne de commande :

```
python export_session.py dataset_projet\session_..._P01
```

![Export d'une session](docs/img/cli_10_export.png)

L'export écrit dans le sous-dossier `export/` :

| Fichier | Contenu |
| --- | --- |
| `labels.json` | segments et événements tirés des marqueurs |
| `bracelet_labeled.csv`, `radar_frames_labeled.csv`, `camera_frames_labeled.csv` | chaque capteur étiqueté à sa fréquence d'origine |
| `bracelet_nordic.csv` | une classe par ligne, pour Nordic (format à confirmer) |
| `labelstudio_bracelet.csv` | signal du bracelet en temps vidéo, pour Label Studio |
| `aligned_30hz.csv` / `.parquet` | grille de fusion à 30 Hz, avec l'écart en ms entre chaque case et l'échantillon retenu |
| `export_summary.json` | fréquences mesurées, qualité de l'horloge du bracelet, **avertissements : à lire en premier** |

![labels.json](docs/img/cli_11_labels.png)

Options : `--grid-hz 0` (pas de grille de fusion), `--event-window 0.5` (demi-fenêtre en
secondes étiquetée autour d'un événement), `--nordic-exclude sync` (étiquettes retirées de
l'export Nordic). Exporter deux fois la même session donne les mêmes fichiers.

**Priorité des étiquettes** (de la plus faible à la plus forte) : étapes du protocole,
segments libres de l'opérateur, annotations manuelles. Un segment libre ouvert et jamais
fermé est fermé à la fin de la session, avec un avertissement.

**Corriger ou compléter à la main** (par exemple depuis Label Studio) : écrire un fichier
`annotations.json` dans le dossier de session (l'écran de relecture, section 4.4, l'écrit pour vous), puis relancer l'export. Il l'emporte sur les marqueurs ; avec `"replace_markers": true`, il les remplace entièrement :

```json
{"time_ref": "video",
 "segments": [{"start_s": 12.0, "end_s": 15.5, "movement": "escaliers"}],
 "events":   [{"t_s": 20.1, "label": "desequilibre"}]}
```

`time_ref` vaut `video` (temps de Label Studio, compté depuis la première image) ou
`session` (temps de la session).

## 8. Problèmes courants

| Symptôme | Cause probable / action |
| --- | --- |
| « Aucun port série détecté » | câble USB ou pilote du radar ; rebrancher |
| `--list-ports` affiche « non ouvert » | un autre programme utilise le port (Demo Visualizer de TI) : le fermer |
| `!!! radar : aucune donnée depuis 5 s` | ports radar inversés, câble ou carte éteinte : relancer `--list-ports`, vérifier `--radar-cli` et `--radar-data` |
| Le radar ne répond plus, `Exception` dans `radar_cli.log` | la carte a planté (configuration invalide) : bouton de réinitialisation de la carte, ou la rebrancher |
| `--protocol : ...` | protocole invalide ; aucun dossier n'est créé : corriger le fichier |
| « La session ... existe déjà » | deux sessions du même participant dans la même seconde : attendre une seconde |
| Erreur sur `--subject-id` | lettres, chiffres, `_` ou `-` uniquement |
| Message `!!! <capteur> en erreur` | le capteur est coupé ou mal réglé ; la session continue sans lui ; `q` si indispensable |
| Le radar renvoie très peu de points | environ 3 points par trame ont été observés avec le profil fourni ; se placer à 1–3 m et bouger ; comparer avec le visualiseur TI |
| `complete` vaut `false` dans `meta.json` | session interrompue brutalement (toujours terminer par `q` ou le bouton Arrêter), ou capteur resté bloqué à l'arrêt (message « ne s'est pas arrêté à temps » : ses fichiers peuvent être incomplets) |
| Bracelet : « connexion au bracelet impossible (3 essais) » | aucune donnée reçue après 3 tentatives : UUID de la caractéristique faux, ou bracelet déjà connecté à un autre appareil (téléphone, nRF Connect) |
| `camera.mp4` illisible | session interrompue brutalement (la vidéo n'est pas refermée), même remède |
| `python -m gui` : « No module named PySide6 » | `pip install -r requirements.txt` dans le bon environnement Python (3.11 à 3.13) |

## 9. Glossaire

- **Session** : un enregistrement complet d'un participant.
- **Marqueur** : repère horodaté posé par le protocole ou l'opérateur.
- **Étiquette (label)** : nom du mouvement ou de l'événement à un instant donné.
- **Segment** : intervalle de temps portant une étiquette (début et fin).
- **Nuage de points** : points 3D détectés par le radar à chaque trame.
- **IMU** : accéléromètre + gyroscope. **PPG** : mesure optique du pouls.
- **Simulé** : données inventées par l'application, signalées comme telles partout.
