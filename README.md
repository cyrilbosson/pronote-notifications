# 📅 Pronote — surveillance des cours annulés

[![pre-commit](https://img.shields.io/badge/pre--commit-enabled-brightgreen?logo=pre-commit)](https://github.com/pre-commit/pre-commit)

Script Python qui se connecte à Pronote (compte parent), surveille l’emploi du temps des enfants sur les **14 prochains jours**, et envoie un e-mail dès qu’un cours passe à **annulé** ou est **rétabli**.

## ⚙️ Fonctionnement

1. Connexion via `credentials.json` (token ou QR code).
2. Récupération des cours de chaque enfant (`pronotepy`).
3. Comparaison avec l’état précédent stocké dans `lessons_canceled.json`.
4. En cas de changement : notification par e-mail (Mailjet).
5. Sauvegarde de l’état courant et mise à jour des credentials (le token Pronote change à chaque session).

Au **premier lancement**, aucun mail n’est envoyé : l’état initial est seulement enregistré.

## ✅ Prérequis

- Python 3.10+
- Un compte parent Pronote
- Un compte [Mailjet](https://www.mailjet.com/) (clés API)

## 📦 Installation

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

## 🔧 Configuration

### 🔐 Variables d’environnement

Créer un fichier `.env` à la racine :

```env
MAILJET_API_KEY=votre_cle
MAILJET_API_SECRET=votre_secret
RECEIVER_EMAILS=email1@example.com,email2@example.com
```

### 🔑 Credentials Pronote

#### Première connexion (QR code)

La première authentification passe par la **version mobile** de Pronote :

1. Ouvrir Pronote sur mobile (compte parent).
2. Générer un **QR code** de connexion (paramètres / appareils liés, selon l’interface).
3. Choisir un **PIN** à 4 chiffres.
4. **Lire le contenu du QR code** (pas seulement le scanner avec l’app) : c’est un JSON contenant `login`, `jeton` et `url`.
5. Enregistrer ce JSON dans `credentials.json` :

```json
{
  "login": "...",
  "jeton": "...",
  "url": "..."
}
```

Le PIN peut être demandé interactivement au lancement, ou fourni via la clé `"pin"` dans le fichier.

Après le premier run réussi, le script réécrit `credentials.json` au format **token** (mis à jour à chaque session, car le token Pronote change) :

```json
{
  "pronote_url": "https://exemple.index-education.net/pronote/",
  "username": "...",
  "password": "...",
  "uuid": "..."
}
```

> `credentials.json`, `.env` et `lessons_canceled.json` sont ignorés par Git — ne pas les versionner.

## 🚀 Utilisation

```bash
source .venv/bin/activate
python edt.py
```

Sortie typique :

- premier run : `État initial enregistré dans lessons_canceled.json`
- sans nouveauté : `Aucun changement.`
- avec nouveauté : liste des cours `ANNULÉ` / `RÉTABLI`, puis envoi du mail

Pour une surveillance régulière, planifier l’exécution (cron, launchd, etc.).

## 📁 Fichiers

| Fichier | Rôle |
| --- | --- |
| `edt.py` | Script principal |
| `credentials.json` | Identifiants Pronote (mis à jour après chaque run) |
| `lessons_canceled.json` | État des annulations (hash par créneau) |
| `.env` | Clés Mailjet |

## ✨ Qualité

Hooks [pre-commit](https://pre-commit.com/) configurés (whitespace, secrets, YAML, Markdown, conventional commits) :

```bash
pip install pre-commit
pre-commit install
```
