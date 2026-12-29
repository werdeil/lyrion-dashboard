[English](README.md) | [Français](README.fr.md) — retour au [README principal](../README.fr.md)

# Plugin Lyrion

Le dashboard sous forme de plugin pour [Lyrion Music Server](https://github.com/LMS-Community/slimserver) 8.5 ou plus récent : la même page, servie par Lyrion lui-même sur `http://votre-serveur:9000/dashboard/`. Ni conteneur, ni volume à monter, ni adresse de serveur à renseigner.

## Installation

1. Dans Lyrion, sous *Paramètres → Plugins → Répertoires supplémentaires*, ajoutez `https://raw.githubusercontent.com/werdeil/lyrion-dashboard/master/repo.xml`.
2. Installez **Lyrion Dashboard** depuis la liste des plugins et redémarrez Lyrion.
3. Ouvrez le dashboard depuis le menu Extras, ou sur `http://votre-serveur:9000/dashboard/`.

Les mises à jour arrivent ensuite avec celles des plugins de Lyrion. Si le serveur n'a pas accès à GitHub, décompressez le `LyrionDashboard-X.Y.Z.zip` d'une [release](https://github.com/werdeil/lyrion-dashboard/releases) dans un dossier `LyrionDashboard` placé dans le dossier des plugins manuels de Lyrion, puis redémarrez Lyrion : `cache/Plugins/` dans le répertoire de données avec Docker et piCorePlayer, `/usr/share/squeezeboxserver/Plugins/` sur Debian et Raspberry Pi OS. Pas dans `InstalledPlugins/`, d'où Lyrion efface ce qu'il n'a pas installé lui-même.

## Réglages

Dans les réglages de Lyrion, sur la page du plugin :

- **Compteurs d'écoute** — automatique (Alternative Play Count s'il est installé), ou les compteurs de Lyrion.
- **Paroles web** — LRCLIB et NetEase Cloud Music, dans l'ordre de votre choix, un seul des deux, ou aucune recherche web.
- **Tolérance de durée** — l'écart accepté, en secondes, entre la durée du morceau joué et celle des paroles trouvées sur le web, avant de les considérer comme celles d'un autre enregistrement.
- **Délai d'attente de LRCLIB** et **durée d'affichage d'un morceau en pause**.

Les journaux vont dans celui de Lyrion, sous `plugin.lyriondashboard`.

## Différences avec la version Docker

- Les paroles viennent de la bibliothèque, de LRCLIB et de NetEase ; Genius n'est pas inclus.
- Il n'y a pas de serveur `/files/`.
- La page n'est disponible que si Lyrion tourne, et partage son mot de passe s'il en a un.

## Migrer depuis Docker

Il n'y a rien à exporter : le dashboard ne fait que lire les données de Lyrion, le plugin affiche donc les mêmes chiffres dès le départ. Les deux peuvent tourner côte à côte le temps de comparer.

1. Installez le plugin et ouvrez-le.
2. Reportez ce que votre `docker-compose.yml` modifiait :

| Variable Docker | Dans le plugin |
|---|---|
| `LYRION_HOST`, `LYRION_DATA_DIR`, `DB_DIR`, `DB_PERSIST_DIR` | Inutiles |
| `PLAY_COUNTS_SOURCE` | Réglage **Compteurs d'écoute** |
| `LYRICS_PROVIDERS` | Réglage **Paroles web** |
| `LYRICS_VERIFY_DURATION_TOLERANCE` | Réglage **Tolérance de durée** |
| `LRCLIB_TIMEOUT`, `PAUSE_TIMEOUT` | Réglages du même nom |
| `TZ` | Le fuseau horaire de Lyrion |
| `LOG_LEVEL` | Les réglages de journaux de Lyrion, `plugin.lyriondashboard` |
| `CUSTOM_DATA_DIR` | Pas d'équivalent |
| `MUSIXMATCH_TOKEN` | N'est plus utilisé, Musixmatch n'est plus pris en charge |

3. Faites pointer vos favoris et widgets sur la nouvelle adresse : `http://votre-serveur:1111/stats.json` devient `http://votre-serveur:9000/dashboard/stats.json`.
4. Arrêtez le conteneur avec `docker compose down`.

L'application Android, à partir de la version 1.0.0, passe d'elle-même au plugin quand le conteneur ne répond plus, si les deux tournaient sur la même machine. Le navigateur retient le lecteur choisi et les paroles masquées pour chaque adresse : ces deux choix repartent donc de zéro.

Genius et `/files/` n'ont pas d'équivalent dans le plugin, et la [version Docker est dépréciée](../docs/docker.fr.md) : elle reçoit des corrections, mais plus de nouvelles fonctions.

## Statistiques d'une grande bibliothèque

Les statistiques de la bibliothèque sont calculées par petites tranches, pour que Lyrion continue de servir les lecteurs. Sur une grande bibliothèque, les premiers chiffres peuvent mettre quelques secondes à apparaître après un redémarrage.

Développer le plugin : [DEVELOPMENT.md](DEVELOPMENT.md) (en anglais).
