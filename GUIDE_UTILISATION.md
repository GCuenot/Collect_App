# Guide d'utilisation – Collect_App

Ce guide explique à quoi sert l'application, comment mener une session
d'acquisition de bout en bout et comment récupérer les données. Il ne suppose
aucune connaissance du code. Les détails techniques
(format des paquets, fichiers produits) sont dans le [README](README.md).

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

Chaîne complète :

```
Branchement du matériel -> Session (collector.py) -> Export (export_session.py) -> Données étiquetées
```

## 2. Ce que fait l'application aujourd'hui, et ses limites

**Fonctionne et est testé :**
- enregistrement synchronisé des trois capteurs (testé en simulation, et radar seul sur la vraie carte) ;
- protocole minuté avec instructions et marqueurs automatiques ;
- marqueurs manuels au clavier ;
- export étiqueté par capteur, sortie pour Nordic, sortie pour Label Studio, grille de fusion à 30 Hz ;
- 30 tests automatiques réussis (1 ignoré sous Windows : il demande Linux ou macOS).

**Pas encore validé ou absent :**
- le Bluetooth du bracelet n'a été testé qu'en simulation ; le firmware du bracelet doit encore envoyer le format v1 ;
- la caméra réelle et sa latence ne sont pas mesurées ;
- pas d'interface graphique : tout se pilote en ligne de commande, sans aperçu en direct ;
- le format d'export Nordic est à confirmer avec Nordic Edge AI Lab.

## 3. Installation (une seule fois)

Prérequis : Windows, Python 3.11 à 3.13, matériel branché en USB.

```
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```

Vérification : `python -m pytest -q` doit afficher des tests réussis.

## 4. Essayer sans matériel

Pour voir toute la chaîne fonctionner (données **inventées**, notées comme telles dans `meta.json`) :

```
python collector.py --simulate all --duration 60 --protocol protocole_exemple.json --consent-ok
```

Puis exporter la session créée (voir section 7).

## 5. Mener une vraie session

### 5.1 Avant de commencer
1. Le participant a lu l'information et **donné son consentement** (hors application).
2. Choisir un identifiant **pseudonymisé** (`P01`, `P02`…). Jamais de nom réel : l'application refuse les identifiants invalides.
3. Brancher le radar, la caméra et allumer le bracelet.

### 5.2 Trouver les ports du radar (une fois par branchement)
```
python collector.py --list-ports
```
Le port qui répond en texte à la commande `version` est le **port de commandes** (`--radar-cli`) ; l'autre est le **port de données** (`--radar-data`). Sur la carte utilisée pendant les essais, le port « Enhanced » (COM3) est le port de commandes et le port « Standard » (COM4) le port de données ; les numéros peuvent changer d'un PC à l'autre. Si `--list-ports` affiche « non ouvert », un autre programme (par exemple le Demo Visualizer de TI) utilise le port : le fermer d'abord.

### 5.3 Lancer
Exemple avec le radar seul (celui déjà validé sur la carte) :
```
python collector.py --subject-id P01 --consent-ok --protocol protocole_exemple.json ^
    --radar-cli COM3 --radar-data COM4 --radar-cfg config\profile_sans_range_profile.cfg ^
    --disable bracelet,camera
```
Avec tous les capteurs, ajouter `--ble-name <nom> --ble-uuid <uuid> --cam-index 0` et ne pas utiliser `--disable`.

Options utiles : `--duration 300` (arrêt automatique après 300 s), `--simulate radar` (simule un seul capteur), `--silence-s 5` (délai avant l'alerte « aucune donnée »).

### 5.4 Pendant la session
L'écran affiche l'état des capteurs toutes les 10 s et l'étape du protocole en
cours. L'**opérateur** tape une commande puis Entrée :

| Commande | Effet |
| --- | --- |
| `s` | geste de synchronisation (au moment exact du geste) |
| `e desequilibre` | événement ponctuel |
| `b escaliers` puis `f escaliers` | début puis fin d'un mouvement libre |
| `m texte` | note libre |
| `n` | passer à l'étape suivante du protocole |
| `u` | annuler le dernier marqueur (il reste dans le fichier, marqué annulé) |
| `st` | état des capteurs |
| `q` | arrêt propre (à utiliser plutôt que fermer la fenêtre) |

Le **geste de synchronisation** (trois tapes franches du poignet sur la cuisse,
face aux capteurs) se fait au début et à la fin : il laisse une trace visible
sur tous les capteurs et permet de vérifier leur alignement.

Si un capteur tombe en erreur, un message s'affiche et la session continue sans lui. Si un capteur reste silencieux plus de 5 s, une alerte « aucune donnée » s'affiche une fois et une note est ajoutée à `markers.csv`.

### 5.5 Le protocole
`protocole_exemple.json` décrit les étapes : synchronisation, debout 20 s, marche 60 s,
course sur place 30 s, synchronisation finale. Pour un autre scénario, copier ce
fichier et modifier la liste `steps` (`label`, `duration_s`, `instruction`).
Une durée `null` signifie : attendre que l'opérateur tape `n`.

## 6. Où sont les données

Chaque session crée un dossier `dataset_projet\session_AAAAMMJJ_HHMMSS_<participant>\`
(heure UTC) contenant `meta.json` (carte d'identité de la session : participant,
consentement, capteurs, simulation ou non, pertes), `markers.csv` et les fichiers
de chaque capteur (liste dans le README).

**Ce dossier n'est jamais publié sur GitHub** (données personnelles, exclu par `.gitignore`).
Une session est exploitable seulement si `meta.json` indique `"complete": true`.

## 7. Étiqueter et exporter

```
python export_session.py dataset_projet\session_..._P01
```
Crée le sous-dossier `export/` avec : `labels.json` (segments et événements),
un CSV étiqueté par capteur, `bracelet_nordic.csv`, `labelstudio_bracelet.csv`,
`aligned_30hz.csv`/`.parquet` et `export_summary.json` (fréquences mesurées et avertissements : **à lire en premier**).

Options : `--grid-hz 0` (pas de grille de fusion), `--event-window 0.5` (demi-fenêtre en s autour d'un événement), `--nordic-exclude sync` (étiquettes retirées de l'export Nordic).

Corriger ou compléter à la main (par exemple depuis Label Studio) : écrire un
fichier `annotations.json` dans le dossier de session (format dans le README) ; il
l'emporte sur les marqueurs. Relancer ensuite l'export.

## 8. Problèmes courants

| Symptôme | Cause probable / action |
| --- | --- |
| « Aucun port série détecté » | câble USB ou pilote du radar ; rebrancher |
| `!!! radar : aucune donnée depuis 5 s` | ports radar inversés, câble ou carte éteinte : relancer `--list-ports` et vérifier `--radar-cli` / `--radar-data` |
| Le radar ne répond plus après une erreur `Exception` dans `radar_cli.log` | la carte a planté (commande de configuration invalide) : appuyer sur son bouton de réinitialisation ou la rebrancher |
| `--protocol : ...` ou « La session ... existe déjà » | protocole invalide (aucun dossier n'est créé) ou deux sessions du même participant dans la même seconde : corriger le fichier, ou attendre une seconde |
| Le radar renvoie très peu de points | configuration `.cfg` ou scène : se placer à 1–3 m et bouger ; comparer avec le visualiseur TI |
| Message `!!! <capteur> en erreur` | le capteur est coupé, la session continue sans lui ; `q` si indispensable |
| `complete` vaut `false` dans `meta.json` | session interrompue brutalement ; toujours terminer par `q` |
| Vidéo illisible | session non fermée proprement, même remède |
| Erreur sur `--subject-id` | lettres, chiffres, `_` ou `-` uniquement, pas de nom réel |

## 9. Glossaire

- **Session** : un enregistrement complet d'un participant.
- **Marqueur** : repère horodaté posé par le protocole ou l'opérateur.
- **Étiquette (label)** : nom du mouvement ou de l'événement à un instant donné.
- **Nuage de points** : points 3D détectés par le radar à chaque image.
- **IMU** : accéléromètre + gyroscope. **PPG** : mesure optique du pouls.
- **Pseudonymisation** : remplacer l'identité par un code (`P01`).
