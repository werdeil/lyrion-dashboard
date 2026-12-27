[English](README.md) | [Français](README.fr.md) — retour au [README principal](../README.fr.md)

# Plugin Lyrion

Le dashboard sous forme de plugin pour [Lyrion Music Server](https://github.com/LMS-Community/slimserver) 9.2 ou plus récent : la même page, servie par Lyrion lui-même sur `http://votre-serveur:9000/dashboard/`. Ni conteneur, ni volume à monter, ni adresse de serveur à renseigner.

## Installation

1. Construisez l'archive avec `python plugin/build.py --zip`, depuis la racine du dépôt.
2. Décompressez-la dans un dossier `LyrionDashboard` placé dans `InstalledPlugins/Plugins/`, sous le répertoire de cache de Lyrion (`/var/lib/squeezeboxserver/cache` sur Debian et Raspberry Pi OS). Les fichiers doivent être lisibles par l'utilisateur qui fait tourner Lyrion.
3. Redémarrez Lyrion, puis ouvrez le dashboard depuis le menu Extras.

## Réglages

Dans les réglages de Lyrion, sur la page du plugin :

- **Compteurs d'écoute** — automatique (Alternative Play Count s'il est installé), ou les compteurs de Lyrion.
- **Paroles web** — LRCLIB et NetEase Cloud Music, dans l'ordre de votre choix, un seul des deux, ou aucune recherche web.
- **Délai d'attente de LRCLIB** et **durée d'affichage d'un morceau en pause**.

Les journaux vont dans celui de Lyrion, sous `plugin.lyriondashboard`.

## Différences avec la version Docker

- Les paroles viennent de la bibliothèque, de LRCLIB et de NetEase ; Musixmatch et Genius ne sont pas inclus.
- Il n'y a pas de serveur `/files/`.
- La page n'est disponible que si Lyrion tourne, et partage son mot de passe s'il en a un.
- L'application Android ne découvre pas le plugin : saisissez vous-même l'adresse `http://votre-serveur:9000/dashboard/`.

Les statistiques de la bibliothèque sont calculées par petites tranches, pour que Lyrion continue de servir les lecteurs. Sur une grande bibliothèque, les premiers chiffres peuvent mettre quelques secondes à apparaître après un redémarrage.

Développer le plugin : [DEVELOPMENT.md](DEVELOPMENT.md) (en anglais).
