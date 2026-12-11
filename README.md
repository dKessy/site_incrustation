# Incrustation

Site web pour s'amuser à **s'incruster dans des vidéos ou des dessins animés** :

1. **Atelier** : vous envoyez un extrait vidéo. Le site détoure les personnages, les efface et
   reconstruit le décor comme s'il n'y avait personne.
2. **Studio live** : vous choisissez ce décor, activez votre webcam, et vous apparaissez dedans
   en temps réel, détouré par IA (sans fond vert) ou avec un fond vert. Vous pouvez vous déplacer,
   vous redimensionner, ajuster la lumière, et enregistrer le résultat.
3. **Admin** : vous créez des accès pour vos amis. Le mot de passe est généré aléatoirement et
   affiché une seule fois ; vous pouvez le réinitialiser, bloquer ou supprimer un accès.

> Usage privé uniquement : les extraits de films et dessins animés restent soumis au droit d'auteur.

## Démarrer sur votre PC

Le traitement des vidéos demande de la puissance : le plus simple est de faire tourner le site sur
votre ordinateur.

### Option A — avec Docker (recommandé)

1. Installez [Docker Desktop](https://www.docker.com/products/docker-desktop/).
2. Dans le dossier du projet :

```bash
docker compose up --build
```

3. Ouvrez <http://localhost:8000>.

Sans fichier `.env`, le site est **ouvert sans mot de passe** (pratique en local).

### Option B — avec Python

Prérequis : Python 3.12 ou plus récent et [ffmpeg](https://ffmpeg.org/download.html) installé
(sous Windows : `winget install ffmpeg`).

```bash
python -m venv .venv
```

```bash
# Windows : .venv\Scripts\activate    —    Mac/Linux :
source .venv/bin/activate
```

```bash
pip install -r requirements.txt
```

```bash
uvicorn app.main:app --port 8000
```

Au premier traitement, le modèle de détourage est téléchargé automatiquement (170 Mo environ).

## Activer les comptes (mots de passe)

Copiez `.env.exemple` en `.env` et définissez un mot de passe admin :

```
ADMIN_PASSWORD=un-mot-de-passe-long-et-secret
```

Relancez le site. Connectez-vous avec l'identifiant **admin** et ce mot de passe, puis allez dans
**Admin** pour créer les accès de vos amis. Les mots de passe sont stockés hachés (scrypt), jamais
en clair, et les essais de connexion sont limités (8 échecs en 15 minutes par adresse).

## Mettre le site en ligne

- Il faut un serveur avec **au moins 4 Go de RAM** (8 Go conseillés) : les offres gratuites de
  Render ou Railway sont trop petites pour le traitement vidéo.
- Le plus simple : un petit VPS (Hetzner, OVH, Scaleway…) avec Docker, puis :
  1. `git clone` du dépôt sur le serveur ;
  2. créer le `.env` avec `ADMIN_PASSWORD` et `HTTPS_ONLY=1` ;
  3. `docker compose up -d --build` ;
  4. mettre un **HTTPS** devant (par exemple [Caddy](https://caddyserver.com/) :
     `votre-domaine.fr { reverse_proxy localhost:8000 }`).
- **Le HTTPS est obligatoire** pour le Studio : les navigateurs refusent l'accès à la webcam
  sur un site en http (sauf sur `localhost`).
- Alternative sans serveur : laissez le site sur votre PC et partagez-le avec
  [Cloudflare Tunnel](https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/)
  (gratuit, fournit le HTTPS).

## Conseils pour de bons résultats

**Atelier (effacer les personnages)**

| Réglage | Quand l'utiliser |
| --- | --- |
| Type « Vraie vidéo » | Personnes filmées (modèle spécialisé humains). |
| Type « Dessin animé » | Personnages dessinés, anime (plus lent : environ 1 s par image). |
| Type « Autre » | Animaux, objets. |
| Caméra fixe | Plan sans mouvement de caméra : le décor est reconstruit à partir des moments où chaque zone est visible. Résultat le plus propre. |
| Caméra qui bouge | Panoramiques : le décor caché est récupéré dans les images voisines alignées. |
| Marge | À augmenter si des contours ou des ombres des personnages restent visibles. |

Limites : une zone cachée pendant **tout** l'extrait (personnage qui ne bouge pas) doit être
inventée par inpainting, ce qui peut laisser une tache floue. Préférez des extraits où les
personnages se déplacent. La durée est limitée à 60 s par extrait (`MAX_DUREE`).

**Studio live**

- Mode IA : marche sans fond vert, mieux avec une pièce bien éclairée et un fond uni.
- Mode fond vert : cliquez sur « Détecter » pour prendre la couleur du fond dans les coins de
  l'image, puis ajustez la tolérance.
- Glissez votre silhouette avec la souris, molette pour la taille. Ajustez luminosité, contraste
  et teinte pour vous fondre dans la scène ; « Style dessin animé » simplifie vos couleurs.
- Enregistrement : fichier vidéo téléchargé directement depuis le navigateur (le son du décor
  est inclus ; le micro en option, avec un casque pour éviter l'écho).

## Configuration (`.env`)

| Variable | Défaut | Rôle |
| --- | --- | --- |
| `ADMIN_PASSWORD` | vide | Active les comptes. Vide = site ouvert sans connexion. |
| `HTTPS_ONLY` | `0` | `1` quand le site est servi en https (cookie sécurisé). |
| `MAX_UPLOAD_MB` | `500` | Taille maximale d'une vidéo envoyée. |
| `MAX_DUREE` | `60` | Durée maximale traitée par extrait (secondes). |
| `TRAVAUX_SIMULTANES` | `1` | Nombre de vidéos traitées en même temps. |
| `SECRET_KEY` | auto | Clé des cookies de session (générée et gardée dans `data/` sinon). |
| `DATA_DIR` | `./data` | Dossier des vidéos, comptes et modèles. |

## Organisation du code

```
app/
  main.py         serveur FastAPI : comptes, envoi des vidéos, file de traitement
  traitement.py   détourage (rembg) + reconstruction du fond (OpenCV) + encodage (ffmpeg)
  static/
    index.html, atelier.js     page Atelier
    studio.html, studio.js     Studio live (webcam + MediaPipe dans le navigateur)
    admin.html                 gestion des accès
    connexion.html, commun.js, style.css
```
