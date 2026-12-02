# Probe CORS / Referer

Runner GitHub = IP differente du serveur Onyx qui a extrait le jeton (teste aussi la liaison IP).

## Uqload vf (bound=False)

| Cible | Variante | Statut | Access-Control-Allow-Origin | Debut corps |
|---|---|---|---|---|
| playlist | aucun header | 200 | * | #EXTM3U #EXT-X-STREAM-INF:PROGRAM-ID=1,B |
| playlist | Origin PWA | 200 | * | #EXTM3U #EXT-X-STREAM-INF:PROGRAM-ID=1,B |
| playlist | Origin+Referer PWA | 200 | * | #EXTM3U #EXT-X-STREAM-INF:BANDWIDTH=5000 |
| playlist | Referer hebergeur | 200 | * | #EXTM3U #EXT-X-STREAM-INF:PROGRAM-ID=1,B |
| segment | aucun header | 200 | * | 64 octets lus |
| segment | Origin PWA | 200 | * | 64 octets lus |
| segment | Origin+Referer PWA | 200 | * | 64 octets lus |
| segment | Referer hebergeur | 200 | * | 64 octets lus |

## Vidzy VOSTFR (bound=False)

| Cible | Variante | Statut | Access-Control-Allow-Origin | Debut corps |
|---|---|---|---|---|
| playlist | aucun header | 200 | * | #EXTM3U #EXT-X-STREAM-INF:PROGRAM-ID=1,B |
| playlist | Origin PWA | 200 | https://netfly-pwa-temp-production.up.railway.app | #EXTM3U #EXT-X-STREAM-INF:PROGRAM-ID=1,B |
| playlist | Origin+Referer PWA | 403 | https://netfly-pwa-temp-production.up.railway.app |  |
| playlist | Referer hebergeur | 200 | https://vidzy.org | #EXTM3U #EXT-X-STREAM-INF:PROGRAM-ID=1,B |
| segment | aucun header | 200 | * | 64 octets lus |
| segment | Origin PWA | 200 | https://netfly-pwa-temp-production.up.railway.app | 64 octets lus |
| segment | Origin+Referer PWA | 403 | https://netfly-pwa-temp-production.up.railway.app | 0 octets lus |
| segment | Referer hebergeur | 200 | https://vidzy.org | 64 octets lus |

## Uqload VF (bound=False)

| Cible | Variante | Statut | Access-Control-Allow-Origin | Debut corps |
|---|---|---|---|---|
| playlist | aucun header | 200 | * | #EXTM3U #EXT-X-STREAM-INF:PROGRAM-ID=1,B |
| playlist | Origin PWA | 200 | * | #EXTM3U #EXT-X-STREAM-INF:PROGRAM-ID=1,B |
| playlist | Origin+Referer PWA | 200 | * | #EXTM3U #EXT-X-STREAM-INF:BANDWIDTH=5000 |
| playlist | Referer hebergeur | 200 | * | #EXTM3U #EXT-X-STREAM-INF:PROGRAM-ID=1,B |
| segment | aucun header | 200 | * | 64 octets lus |
| segment | Origin PWA | 200 | * | 64 octets lus |
| segment | Origin+Referer PWA | 200 | * | 64 octets lus |
| segment | Referer hebergeur | 200 | * | 64 octets lus |

