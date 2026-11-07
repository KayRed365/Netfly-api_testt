'use strict';

const express = require('express');
const dns = require('dns').promises;
const net = require('net');
const crypto = require('crypto');

// ───────────────────────── Config ─────────────────────────
const API_KEY = process.env.API_KEY || '';
// Si défini : les URLs /live/proxy doivent être signées (anti "proxy ouvert").
const PROXY_SECRET = process.env.PROXY_SECRET || '';
// Proxy HTTP(S) situé EN FRANCE (ex: http://user:pass@ip:port) pour les CDN géobloqués.
const FR_PROXY = process.env.FR_PROXY || '';
// Domaines qui passent par FR_PROXY ("*" = tout). Par défaut : CDN Canal+.
const FR_PROXY_HOSTS = (process.env.FR_PROXY_HOSTS || 'canalplus-cdn.net')
    .split(',').map(s => s.trim().toLowerCase()).filter(Boolean);

const PLAYLISTS = {
    paratv: 'https://raw.githubusercontent.com/Paradise-91/ParaTV/main/playlists/paratv/main/paratv.m3u',
    samsung_fr: 'https://raw.githubusercontent.com/Paradise-91/ParaTV/main/playlists/samsungtvplus/main/samsungtvplus.m3u',
};

const PLAYLIST_REFRESH_INTERVAL = 60 * 60 * 1000;
const VERIFY_INTERVAL = 15 * 60 * 1000;
const VERIFY_CONCURRENCY = 25;
const VERIFY_TIMEOUT = 8000;
const FETCH_TIMEOUT = 20000;
const MANIFEST_CACHE_TTL = 2 * 1000;        // un live change toutes les ~6 s : 10 s = playlist périmée
const SEGMENT_CACHE_TTL = 60 * 1000;
const CACHE_MAX_BYTES = 64 * 1024 * 1024;   // plafond mémoire (free tier = 512 Mo)
const CACHE_MAX_ITEM = 8 * 1024 * 1024;
const RATE_LIMIT_MAX = 600;                 // req / minute / IP (un live = ~30-60 req/min)
const MAX_REDIRECTS = 5;

const DEFAULT_UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36';

// Seuls ces en-têtes peuvent être propagés (évite l'injection d'en-têtes arbitraires)
const HEADER_MAP = {
    'http-user-agent': 'User-Agent',
    'http-referrer': 'Referer',
    'http-referer': 'Referer',
    'http-origin': 'Origin',
    'http-cookie': 'Cookie',
};

// ───────────────────── Taxonomie : genres & qualité ─────────────────────
const normText = s => (s || '').normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase();

// Les playlists ne fournissent que des pays/groupes : le genre est DÉDUIT du nom de la chaîne
// (règles ci-dessous, premier match gagnant). Ce n'est donc pas parfait : ajuste CAT_RULES si besoin.
const CAT_LABELS = {
    general: 'Généraliste', news: 'Actualités', sport: 'Sport', kids: 'Enfants', anime: 'Anime', movies: 'Films', series: 'Séries',
    music: 'Musique', radio: 'Radio', docs: 'Docs & enquêtes', life: 'Cuisine & auto', fun: 'Divertissement',
    ambient: 'Ambiance', adult: 'Adulte (+18)', other: 'Autres',
};
const CAT_RULES = [
    ['adult',   /\b(adult|adulte|xxx|porn|porno|playboy|hustler|brazzers|erotic|erotica|erotique|erotik|sexy|sex|naughty|penthouse|dorcel|redlight)\b|18\+|\+18/],
    ['general', /^(tf1|france [2-5]|m6|arte|w9|tmc|tfx|6ter|nrj ?12|c8|cstar|t18|novo ?19|cherie 25|rmc story|rmc decouverte|france o|tf1 plus)$/],
    ['anime',   /\b(anime|animes|manga|naruto|aniverse|one piece|dragon ball|crunchyroll|beyblade|yu-?gi-?oh|inazuma|pokemon|bleach|toku|sailor moon|hunter x hunter|jojo)\b/],
    ['kids',    /\b(kids?|kidz|enfants?|jeunesse|junior|cartoons?|toons?|disney|nick|nickelodeon|gulli|tiji|boomerang|baby|bebe|pocoyo|peppa|maya l.?abeille|rabbids|barney|blippi|moonbug|bob l.?eponge|spongebob|paw patrol|pat.?patrouille|tortues ninja|masha|teletubbies|caillou|pingu|lapins cretins|mr\.? bean|charlotte aux fraises|h2o|monstres et creatures|supertoons|wasabi|totally spies|icarly|cocomelon)\b/],
    ['news',    /\b(news|info|infos|actualites?|journal|bfm|cnews|c news|lci|euronews|france 24|bloomberg|reuters|al jazeera|cnn|cnbc|sky news|i24|public senat|lcp|weather|meteo|newsmax|newsy|business|economie|bourse|parlementaire)\b/],
    ['sport',   /\b(sports?|foot|football|soccer|tennis|golf|rugby|basket|nba|nfl|nhl|mlb|ufc|mma|boxing|boxe|wwe|racing|moto|motor|f1|formula|cyclisme|velo|equidia|equitation|cheval|trot|galop|bein|eurosport|dazn|fifa|olympi\w*|l.?equipe|barca|psg|fight|surf|ski|billard|region \d+|racing \d+)\b/],
    ['fun',     /\b(catfish|les anges|reality|realite|hot ones|dhar mann|mrbeast|smosh|try guys)\b/],
    ['radio',   /\b(radio|france inter|sud radio|fun radio|skyrock)\b/],
    ['music',   /\b(music|musique|vevo|mtv|hits?|pop|rock|hip-?hop|rap|r&b|jazz|metal|k-?pop|kpop|clubbing|dance|nrj|karaoke|concerts?|rolling stones|stones)\b/],
    ['ambient', /\b(vibes|fireplace|cozy|relax\w*|lofi|ambient|ambiance|chill)\b/],
    ['series',  /\b(series?|serien|novelas?|telenovelas?|sitcoms?|soap|k.?drama|plus belle la vie|un si grand soleil|un village francais|alerte a malibu|alerte cobra|rookie blue|degrassi|les filles d a cote|les riches pleurent|jodha|passion novelas|sci-?fi|zee one|zee tv)\b/],
    ['movies',  /\b(films?|filme|kino|cinema|cine|movies?|western|thriller|horror|horreur|polar|box office|action|comedies?|comedy|drames?|drama|romance|romantiques?|rakuten|trailers?|allocine|fantastique|classics?|moviesphere|brefcinema|nanar|bollywood)\b/],
    ['docs',    /\b(docs?|documentaires?|documentary|nature|animaux|discovery|natgeo|national geographic|bbc earth|history|histoire|science|space|cosmos|crime|crimes|enquetes?|faits divers|mayday|investigation|mystere|voyages?|travel|echappees|invitation au voyage|cap terre|destination|secrets|reportages?|accuse|homicide|intocrime|incroyables fortunes|alerte secours|au coeur du danger|epicurieux|jamy|dormir chez vous|ushuaia|ice pilots|wicked tuna)\b/],
    ['life',    /\b(cuisine|cook|cooking|chefs?|recettes?|gourmet|food|750g|saveurs|maison|deco|jardin|mecanic|auto|drive|top gear|bons plans)\b/],
    ['fun',     /\b(jeux|games?|quiz|millions|motus|z.?amours|reality|realite|les anges|catfish|arthur|juste pour rire|humour|variete|show|familles en scene|y.?a que la verite|dhar mann|brut|house of creators|comedians?)\b/],
];

// Genre fourni par la source : la playlist Samsung met un tag devant le nom, ex. "[Kids] 72. LooLoo Kids", "[Dokus & Wissen] …"
// (dans la langue du pays). Plus fiable que le nom seul → prioritaire, avec les règles de nom en secours.
const TAG_RULES = [
    ['anime',   /anime|manga/],
    ['kids',    /\b(kids?|kinder|enfants?|jeunesse|junior|ninos|bambini|criancas)\b/],
    ['news',    /news|nachrichten|actualit|informations?|noticias|notizie|\binfo\b/],
    ['sport',   /sport|fussball|fu\u00dfball|football|soccer|futbol|calcio|motor|outdoors/],
    ['movies',  /\b(films?|filme|movies?|cine\w*|kino|sci-?fi|horror|western)\b/],
    ['series',  /\b(series?|serien|novelas?|telenovelas?|drama)\b/],
    ['docs',    /doku|\bdocs?\b|documentar|nature|history|science|wissen|crime|krimi|histoire|decouverte|wissenschaft/],
    ['music',   /music|musik|musique|musica|concert|karaoke/],
    ['ambient', /ambient|ambiance|relax|chill/],
    ['life',    /food|cuisine|cook|home|garden|lifestyle|travel|voyage|auto\b|wohnen|reise/],
    ['fun',     /entertainment|comedy|reality|game ?shows?|divertissement|unterhaltung|pop culture|humor|\bshows?\b/],
    ['radio',   /radio/],
];
function categoryFromTag(tag, name) {
    const t = normText(tag);
    if (!t) return null;
    for (const [id, re] of TAG_RULES) {
        if (!re.test(t)) continue;
        // "Musik & Ambient" mélange musique et ambiances : on tranche avec le nom
        if (id === 'music' && /vibes|fireplace|cozy|relax|lofi|ambient|storm|rain|ocean|island|fall|winter/.test(normText(name))) return 'ambient';
        return id;
    }
    return null;
}

function categorize(name, group, genreTag) {
    const g = (group || '').toLowerCase();
    const n = normText(name).replace(/^\d+\.\s*/, '');
    if (CAT_RULES[0][1].test(n)) return 'adult';
    const fromTag = categoryFromTag(genreTag, name);
    if (fromTag) return fromTag;
    if (g === 'radio') return 'radio';
    if (g === 'equidia' || g === 'lequipe.fr') return 'sport';
    for (const [id, re] of CAT_RULES) if (re.test(n)) return id;
    return 'other';
}

// Qualité d'après la hauteur (px). Ordre croissant pour les filtres "minQuality".
const QUALITY_RANK = { unknown: 0, ld: 1, sd: 2, hd: 3, fhd: 4, '4k': 5 };
function qualityOf(height) {
    if (!height) return 'unknown';
    if (height >= 2000) return '4k';
    if (height >= 1000) return 'fhd';   // 1080p
    if (height >= 700) return 'hd';     // 720p
    if (height >= 460) return 'sd';     // 480p / 576p
    return 'ld';
}

// Hauteur annoncée dans le nom de la playlist, ex. "[1080p-canalplus.com]" ou "[4K]"
function heightFromTag(tag) {
    if (!tag) return null;
    const m = tag.match(/(\d{3,4})\s*[pi]\b/i);
    if (m) return parseInt(m[1], 10);
    if (/\b(4k|uhd)\b/i.test(tag)) return 2160;
    if (/\bfhd\b/i.test(tag)) return 1080;
    if (/\bhd\b/i.test(tag)) return 720;
    if (/\bsd\b/i.test(tag)) return 480;
    return null;
}

// Lit les #EXT-X-STREAM-INF d'un manifeste maître → meilleure variante (résolution, fps, débit, codecs)
function parseVariants(text) {
    const variants = [];
    for (const line of text.split(/\r?\n/)) {
        if (!line.startsWith('#EXT-X-STREAM-INF:')) continue;
        const attrs = {};
        for (const m of line.slice(18).matchAll(/([A-Z0-9-]+)=("[^"]*"|[^,]*)/g)) attrs[m[1]] = m[2].replace(/^"|"$/g, '');
        const res = (attrs.RESOLUTION || '').match(/^(\d+)x(\d+)$/);
        variants.push({
            width: res ? +res[1] : null,
            height: res ? +res[2] : null,
            fps: attrs['FRAME-RATE'] ? Math.round(parseFloat(attrs['FRAME-RATE']) * 100) / 100 : null,
            bandwidth: parseInt(attrs.BANDWIDTH || attrs['AVERAGE-BANDWIDTH'] || '0', 10) || null,
            codecs: attrs.CODECS || null,
        });
    }
    if (!variants.length) return null;
    variants.sort((a, b) => (b.height || 0) - (a.height || 0) || (b.bandwidth || 0) - (a.bandwidth || 0));
    const seen = new Set();
    const levels = [];
    for (const v of variants) {
        const k = `${v.height}|${v.bandwidth}`;
        if (seen.has(k)) continue;
        seen.add(k);
        levels.push({ width: v.width, height: v.height, fps: v.fps, bandwidth: v.bandwidth, codecs: v.codecs });
        if (levels.length >= 12) break;
    }
    return { ...variants[0], variants: variants.length, levels };
}

// Quand le manifeste n'annonce pas RESOLUTION : estimation grossière d'après le débit
function estimateHeight(bw) {
    if (!bw) return null;
    if (bw >= 6e6) return 1080;
    if (bw >= 2.8e6) return 720;
    if (bw >= 1e6) return 480;
    return 360;
}

function emptyMedia(tagHeight) {
    return { width: null, height: tagHeight || null, fps: null, bandwidth: null, codecs: null, variants: 0, levels: [], source: tagHeight ? 'name' : null };
}

// ───────────────────── Pays ─────────────────────
let regionFr = null, regionEn = null;
try { regionFr = new Intl.DisplayNames(['fr'], { type: 'region' }); regionEn = new Intl.DisplayNames(['en'], { type: 'region' }); } catch {}
const COUNTRY_BY_NAME = new Map();
if (regionEn) {
    const A = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ';
    for (const a of A) for (const b of A) {
        const code = a + b;
        for (const dn of [regionEn, regionFr]) {
            // premier code gagnant : "France" → FR (et non FX, ancien code « France métropolitaine »)
            try { const n = dn.of(code); if (n && n !== code && !COUNTRY_BY_NAME.has(normText(n))) COUNTRY_BY_NAME.set(normText(n), code); } catch {}
        }
    }
}
for (const [k, v] of Object.entries({ usa: 'US', 'united states of america': 'US', uk: 'GB', 'great britain': 'GB', 'czech republic': 'CZ', turkiye: 'TR', 'south korea': 'KR', uae: 'AE' })) COUNTRY_BY_NAME.set(k, v);

function countryName(code) {
    if (!code) return null;
    try { return (regionFr && regionFr.of(code)) || code; } catch { return code; }
}

// 1) tvg-country de la playlist (code ISO) → 2) nom de pays dans group-title (Samsung) → 3) ParaTV = contenu français (supposé)
function resolveCountry(attrs, source) {
    const raw = (attrs['tvg-country'] || '').trim();
    if (raw) {
        const first = raw.split(/[;,|/\s]+/)[0];
        if (/^[A-Za-z]{2}$/.test(first)) { const c = first.toUpperCase(); return { code: c === 'UK' ? 'GB' : c, src: 'playlist' }; }
        const byName = COUNTRY_BY_NAME.get(normText(raw));
        if (byName) return { code: byName, src: 'playlist' };
    }
    const g = COUNTRY_BY_NAME.get(normText(attrs['group-title'] || ''));
    if (g) return { code: g, src: 'group' };
    if (source === 'paratv') return { code: 'FR', src: 'assumed' };
    return { code: null, src: null };
}

// ───────────────────── État global ─────────────────────
let ALL_CHANNELS = [];
let PLAYLIST_LAST_REFRESH = 0;
let VERIFY_LAST_RUN = 0;
let VERIFY_IN_PROGRESS = false;
let LOADING = false;

const proxyCache = new Map();
let cacheBytes = 0;
const inflight = new Map();
const rateLimitMap = new Map();

// ───────────────────── Utilitaires ─────────────────────
const b64u = s => Buffer.from(s).toString('base64url');
const unb64u = s => Buffer.from(s, 'base64url').toString('utf-8');

function shortUrl(u) {
    // Ne jamais logger les tokens CDN complets
    try { const x = new URL(u); return x.host + '/…/' + x.pathname.split('/').pop(); } catch { return String(u).slice(0, 60); }
}

function clientIp(req) {
    // Derrière le proxy Render, req.ip = IP du proxy sans "trust proxy" → tout le monde partageait le même quota
    const xff = (req.get('x-forwarded-for') || '').split(',')[0].trim();
    return xff || req.ip || 'unknown';
}

function sanitizeHeaders(h) {
    const out = {};
    if (!h || typeof h !== 'object') return out;
    const allowed = new Set(Object.values(HEADER_MAP));
    for (const [k, v] of Object.entries(h)) {
        if (!allowed.has(k) || typeof v !== 'string') continue;
        if (v.length > 2000 || /[\r\n]/.test(v)) continue;
        out[k] = v;
    }
    return out;
}

function buildHeaders(custom = {}) {
    // Comme un lecteur natif (VLC/ExoPlayer) : PAS d'Origin/Referer inventés.
    // (L'ancienne version envoyait Origin/Referer = le CDN lui-même, ce que certains CDN refusent.)
    return { 'User-Agent': DEFAULT_UA, 'Accept': '*/*', ...sanitizeHeaders(custom) };
}

function sign(absUrl, h) {
    return crypto.createHmac('sha256', PROXY_SECRET).update(absUrl + '|' + (h || '')).digest('base64url').slice(0, 24);
}

function buildProxyUrl(absUrl, headers, opts = {}) {
    let q = `url=b64_${b64u(absUrl)}`;
    let h = '';
    if (headers && Object.keys(headers).length) { h = b64u(JSON.stringify(headers)); q += `&h=${h}`; }
    if (PROXY_SECRET) q += `&sig=${sign(absUrl, h)}`;
    // Plafond de qualité appliqué par le proxy sur le manifeste maître (retire les variantes trop lourdes)
    if (opts.maxHeight) q += `&mh=${opts.maxHeight}`;
    if (opts.maxBandwidth) q += `&mb=${opts.maxBandwidth}`;
    return `/live/proxy?${q}`;
}

async function discard(res) { try { await res.body?.cancel(); } catch {} }

async function readLimited(res, max = 65536) {
    if (!res.body) return '';
    const reader = res.body.getReader();
    const chunks = [];
    let n = 0;
    while (n < max) {
        const { done, value } = await reader.read();
        if (done) break;
        chunks.push(value);
        n += value.length;
    }
    try { await reader.cancel(); } catch {}
    return Buffer.concat(chunks).toString('utf-8');
}

// ───────────────────── Auth & Rate Limit ─────────────────────
function authAdmin(req, res, next) {
    if (!API_KEY) return next();
    if (req.get('x-api-key') === API_KEY || req.query.key === API_KEY) return next();
    return res.status(401).json({ success: false, error: 'clé API admin requise' });
}

function rateLimiter(req, res, next) {
    const ip = clientIp(req);
    const now = Date.now();
    const reqs = (rateLimitMap.get(ip) || []).filter(t => now - t < 60000);
    if (reqs.length >= RATE_LIMIT_MAX) {
        return res.status(429).json({ success: false, error: 'Trop de requêtes, veuillez patienter.' });
    }
    reqs.push(now);
    rateLimitMap.set(ip, reqs);
    next();
}

// ───────────────────── Parseur M3U ─────────────────────
// IMPORTANT : dans les playlists ParaTV, les lignes #EXTVLCOPT sont placées AVANT le #EXTINF de leur chaîne
// (ordre : EXTVLCOPT → EXTINF → URL). L'ancien découpage par "#EXTINF" les rattachait à la chaîne PRÉCÉDENTE.
// Ce parseur ligne par ligne gère les deux ordres (avant EXTINF, ou entre EXTINF et URL).
function parseM3U(content, sourceName) {
    const channels = [];
    const usedIds = new Set();
    let pending = {};   // options lues avant un EXTINF
    let cur = null;     // chaîne en cours (EXTINF lu, URL pas encore lue)

    for (const raw of content.split(/\r?\n/)) {
        const line = raw.trim();
        if (!line) continue;

        if (line.startsWith('#EXTVLCOPT:')) {
            const m = line.match(/^#EXTVLCOPT:([^=]+)=(.*)$/i);
            if (m) {
                const key = HEADER_MAP[m[1].trim().toLowerCase()];
                if (key) (cur ? cur.headers : pending)[key] = m[2].trim();
            }
            continue;
        }

        if (line.startsWith('#EXTINF')) {
            const attrs = {};
            for (const m of line.matchAll(/([\w-]+)="([^"]*)"/g)) attrs[m[1]] = m[2];
            const rest = line.replace(/[\w-]+="[^"]*"/g, '');
            const rawName = rest.slice(rest.indexOf(',') + 1);
            const tags = [...rawName.matchAll(/\[([^\]]*)\]/g)].map(m => m[1]);
            const qualTag = tags.find(t => heightFromTag(t)) || '';      // ex. "1080p-canalplus.com"
            const genreTag = tags.find(t => !heightFromTag(t)) || '';    // ex. "Kids", "Dokus & Wissen"
            const name = rawName.replace(/\[[^\]]*\]/g, '').trim();
            cur = { attrs, name, qualTag, genreTag, headers: { ...pending } };
            pending = {};
            continue;
        }

        if (line.startsWith('#')) continue;

        if (cur && /^https?:\/\//i.test(line)) {
            if (cur.name) {
                let id = `${cur.attrs['tvg-chno'] || ''}_${cur.name}`.replace(/[^a-zA-Z0-9_]/g, '_').toLowerCase();
                if (usedIds.has(id)) { let i = 2; while (usedIds.has(`${id}_${i}`)) i++; id = `${id}_${i}`; }
                usedIds.add(id);
                const ctry = resolveCountry(cur.attrs, sourceName);
                channels.push({
                    id, name: cur.name,
                    group: cur.attrs['group-title'] || 'Other',
                    logo: cur.attrs['tvg-logo'] || null,
                    country: cur.attrs['tvg-country'] || null,
                    chno: cur.attrs['tvg-chno'] || null,
                    url: line,
                    customHeaders: sanitizeHeaders(cur.headers),
                    source: sourceName,
                    tvgId: cur.attrs['tvg-id'] || null,
                    tvgName: cur.attrs['tvg-name'] || null,
                    language: cur.attrs['tvg-language'] || null,
                    genreTag: cur.genreTag || null,
                    attrs: cur.attrs,
                    countryCode: ctry.code, countrySource: ctry.src,
                    category: categorize(cur.name, cur.attrs['group-title'], cur.genreTag),
                    media: emptyMedia(heightFromTag(cur.qualTag)),
                    isAlive: null, reason: null, lastCheck: null, lastAlive: null,
                });
            }
            cur = null;
        }
    }
    return channels;
}

// ───────────────────── Chargement des playlists ─────────────────────
async function loadPlaylists() {
    if (LOADING) return;
    LOADING = true;
    console.log('[Live] Rechargement des playlists...');
    try {
        const all = [];
        for (const [name, url] of Object.entries(PLAYLISTS)) {
            try {
                const r = await fetch(url, { signal: AbortSignal.timeout(30000) });
                if (!r.ok) { console.error(`[Live] ${name} HTTP ${r.status}`); continue; }
                all.push(...parseM3U(await r.text(), name));
            } catch (err) {
                console.error(`[Live] ${name} erreur: ${err.message}`);
            }
        }
        if (all.length === 0) { console.error('[Live] Aucune chaîne chargée, on garde la liste précédente.'); return; }

        const prev = new Map(ALL_CHANNELS.map(c => [c.id, c]));
        for (const c of all) {
            const p = prev.get(c.id);
            if (p) {
                c.isAlive = p.isAlive; c.reason = p.reason; c.lastCheck = p.lastCheck; c.lastAlive = p.lastAlive;
                if (p.media && p.media.source === 'manifest') c.media = p.media;
            }
        }
        ALL_CHANNELS = all;
        PLAYLIST_LAST_REFRESH = Date.now();
        console.log(`[Live] Total : ${ALL_CHANNELS.length} chaînes chargées.`);
    } finally {
        LOADING = false;
    }
}

// ───────────────────── Réseau : SSRF + redirections + sortie FR ─────────────────────
function isPrivateIP(ip) {
    const v4mapped = ip.toLowerCase().match(/^::ffff:(\d+\.\d+\.\d+\.\d+)$/);
    if (v4mapped) ip = v4mapped[1];
    if (net.isIPv4(ip)) {
        const [a, b] = ip.split('.').map(Number);
        return a === 0 || a === 10 || a === 127 || a >= 224 ||
            (a === 100 && b >= 64 && b <= 127) ||
            (a === 169 && b === 254) ||
            (a === 172 && b >= 16 && b <= 31) ||
            (a === 192 && b === 168) ||
            (a === 198 && (b === 18 || b === 19));
    }
    if (net.isIPv6(ip)) {
        const l = ip.toLowerCase();
        return l === '::1' || l === '::' || l.startsWith('fc') || l.startsWith('fd') || /^fe[89ab]/.test(l);
    }
    return true;
}

async function assertPublicUrl(url) {
    const u = new URL(url);
    if (u.protocol !== 'http:' && u.protocol !== 'https:') throw new Error('Protocole interdit');
    const host = u.hostname.replace(/^\[|\]$/g, '');
    const addrs = net.isIP(host) ? [{ address: host }] : await dns.lookup(host, { all: true });
    for (const a of addrs) if (isPrivateIP(a.address)) throw new Error(`Adresse IP privée interdite : ${a.address}`);
}

let proxyAgent = null;
let undici = null;
if (FR_PROXY) {
    try {
        undici = require('undici');
        proxyAgent = new undici.ProxyAgent(FR_PROXY);
        console.log('[Live] Sortie via proxy FR activée pour :', FR_PROXY_HOSTS.join(', '));
    } catch (e) {
        console.error('[Live] FR_PROXY défini mais "undici" est introuvable → npm i undici');
    }
}

function useProxyFor(host) {
    if (!proxyAgent) return false;
    host = host.toLowerCase();
    return FR_PROXY_HOSTS.includes('*') || FR_PROXY_HOSTS.some(h => host === h || host.endsWith('.' + h));
}

function doFetch(url, init = {}) {
    if (useProxyFor(new URL(url).hostname)) return undici.fetch(url, { ...init, dispatcher: proxyAgent });
    return fetch(url, init);
}

// Suit les redirections À LA MAIN (chaque saut est revalidé anti-SSRF) et renvoie l'URL FINALE.
// L'URL finale sert de base pour résoudre les chemins relatifs du manifeste
// (ex. jmp2.uk/stvp-XXXX redirige vers un autre domaine : avec l'ancienne version, tous les segments pointaient au mauvais endroit).
async function safeFetch(url, init = {}) {
    let current = url;
    for (let i = 0; i <= MAX_REDIRECTS; i++) {
        await assertPublicUrl(current);
        const res = await doFetch(current, { ...init, redirect: 'manual' });
        const loc = res.status >= 300 && res.status < 400 ? res.headers.get('location') : null;
        if (loc) { await discard(res); current = new URL(loc, current).href; continue; }
        return { res, finalUrl: current };
    }
    throw new Error('Trop de redirections');
}

// ───────────────────── Cache ─────────────────────
function cacheDel(key) {
    const e = proxyCache.get(key);
    if (e) { cacheBytes -= e.size; proxyCache.delete(key); }
}

function cacheGet(key) {
    const e = proxyCache.get(key);
    if (!e) return null;
    if (Date.now() - e.at > e.ttl) { cacheDel(key); return null; }
    return e.data;
}

function cacheSet(key, data, ttl) {
    const size = data.body.length;
    if (size > CACHE_MAX_ITEM) return;
    cacheDel(key);
    proxyCache.set(key, { at: Date.now(), ttl, size, data });
    cacheBytes += size;
    while (cacheBytes > CACHE_MAX_BYTES && proxyCache.size) cacheDel(proxyCache.keys().next().value);
}

// ───────────────────── Réécriture des manifestes ─────────────────────
// Retire d'un manifeste maître les variantes au-dessus de maxHeight / maxBandwidth (garde au moins la plus légère)
function filterMasterVariants(text, { maxHeight, maxBandwidth } = {}) {
    if (!maxHeight && !maxBandwidth) return text;
    const lines = text.split(/\r?\n/);
    const entries = [];
    for (let i = 0; i < lines.length; i++) {
        if (!lines[i].startsWith('#EXT-X-STREAM-INF:')) continue;
        let j = i + 1;
        while (j < lines.length && (!lines[j].trim() || lines[j].startsWith('#'))) j++;
        const res = lines[i].match(/RESOLUTION=(\d+)x(\d+)/);
        const bw = lines[i].match(/[:,]BANDWIDTH=(\d+)/);
        entries.push({ i, j, h: res ? +res[2] : null, bw: bw ? +bw[1] : null });
    }
    if (entries.length < 2) return text;
    const ok = e => (!maxHeight || e.h === null || e.h <= maxHeight) && (!maxBandwidth || e.bw === null || e.bw <= maxBandwidth);
    let keep = entries.filter(ok);
    if (!keep.length) keep = [entries.reduce((a, b) => ((a.bw || a.h || 0) <= (b.bw || b.h || 0) ? a : b))];
    const drop = new Set();
    for (const e of entries) if (!keep.includes(e)) { drop.add(e.i); drop.add(e.j); }
    return lines.filter((_, idx) => !drop.has(idx)).join('\n');
}

function rewriteManifest(text, baseUrl, headers, opts = {}) {
    text = filterMasterVariants(text, opts);
    const toProxy = ref => buildProxyUrl(new URL(ref, baseUrl).href, headers);
    return text.split(/\r?\n/).map(line => {
        const t = line.trim();
        if (!t) return line;
        if (t.startsWith('#')) {
            return line.replace(/URI="([^"]+)"/g, (m, inner) => inner.startsWith('data:') ? m : `URI="${toProxy(inner)}"`);
        }
        return toProxy(t);
    }).join('\n');
}

async function proxyFetch(url, customHeaders = {}, opts = {}) {
    const key = url + '|' + JSON.stringify(customHeaders) + '|' + JSON.stringify(opts);
    const hit = cacheGet(key);
    if (hit) return hit;
    if (inflight.has(key)) return inflight.get(key);

    const job = (async () => {
        const { res, finalUrl } = await safeFetch(url, {
            headers: buildHeaders(customHeaders),
            signal: AbortSignal.timeout(FETCH_TIMEOUT),
        });
        if (!res.ok) {
            await discard(res);
            const err = new Error(`CDN a refusé : HTTP ${res.status}`);
            err.upstreamStatus = res.status;
            throw err;
        }

        const contentType = res.headers.get('content-type') || '';
        const buffer = Buffer.from(await res.arrayBuffer());
        const looksM3U8 = /mpegurl/i.test(contentType) || /\.m3u8(\?|$)/i.test(finalUrl) || buffer.subarray(0, 7).toString() === '#EXTM3U';

        let result, ttl;
        if (looksM3U8) {
            const text = rewriteManifest(buffer.toString('utf-8'), finalUrl, customHeaders, opts);
            result = { body: Buffer.from(text, 'utf-8'), contentType: 'application/vnd.apple.mpegurl' };
            ttl = MANIFEST_CACHE_TTL;
        } else {
            result = { body: buffer, contentType: contentType || 'video/mp2t' };
            ttl = SEGMENT_CACHE_TTL;
        }
        cacheSet(key, result, ttl);
        return result;
    })();

    inflight.set(key, job);
    try { return await job; } finally { inflight.delete(key); }
}

// ───────────────────── Vérification (en profondeur) ─────────────────────
// Ne teste plus seulement le manifeste maître (hébergé sur GitHub → toujours "vivant"),
// mais aussi la 1re playlist enfant sur le CDN : c'est là que le géoblocage Canal+ renvoie 403.
async function probeChannel(ch) {
    const sig = () => AbortSignal.timeout(VERIFY_TIMEOUT);
    const first = await safeFetch(ch.url, { headers: buildHeaders(ch.customHeaders), signal: sig() });
    if (!first.res.ok) { await discard(first.res); return { ok: false, step: 'manifest', status: first.res.status }; }

    const head = await readLimited(first.res);
    if (!head.startsWith('#EXTM3U')) return { ok: true, step: 'manifest', status: first.res.status };

    const media = parseVariants(head);   // résolution / fps / débit (si manifeste maître), même si le CDN est géobloqué
    const sub = head.split(/\r?\n/).map(l => l.trim()).find(l => l && !l.startsWith('#'));
    if (!sub) return { ok: true, step: 'manifest', status: first.res.status, media };

    const subUrl = new URL(sub, first.finalUrl).href;
    const second = await safeFetch(subUrl, { headers: buildHeaders(ch.customHeaders), signal: sig() });
    const status = second.res.status;
    const ok = second.res.ok;
    await discard(second.res);
    return { ok, step: 'variant', status, host: new URL(subUrl).host, media };
}

async function verifyChannel(ch) {
    try {
        const p = await probeChannel(ch);
        if (p.media && (p.media.height || p.media.fps || p.media.bandwidth)) {
            ch.media = { ...p.media, source: 'manifest' };
            if (!ch.media.height && ch.media.bandwidth) { ch.media.height = estimateHeight(ch.media.bandwidth); ch.media.source = 'estimate'; }
        }
        ch.isAlive = p.ok;
        ch.reason = p.ok ? null : `${p.step}:HTTP ${p.status}${p.status === 403 || p.status === 451 ? ' (géoblocage probable)' : ''}`;
    } catch (err) {
        ch.isAlive = false;
        ch.reason = err.message;
    }
    ch.lastCheck = Date.now();
    if (ch.isAlive) ch.lastAlive = Date.now();
}

async function verifyAllChannels() {
    if (VERIFY_IN_PROGRESS || ALL_CHANNELS.length === 0) return;
    VERIFY_IN_PROGRESS = true;
    const start = Date.now();
    const list = ALL_CHANNELS.slice();
    let alive = 0;
    try {
        for (let i = 0; i < list.length; i += VERIFY_CONCURRENCY) {
            await Promise.all(list.slice(i, i + VERIFY_CONCURRENCY).map(verifyChannel));
        }
        alive = list.filter(c => c.isAlive).length;
    } finally {
        VERIFY_IN_PROGRESS = false;
        VERIFY_LAST_RUN = Date.now();
        console.log(`[Live] Vérif terminée : ${alive}/${list.length} vivantes en ${((Date.now() - start) / 1000).toFixed(1)}s`);
    }
}

async function egressInfo(viaProxy) {
    try {
        const url = 'https://ipwho.is/';
        const r = viaProxy && proxyAgent
            ? await undici.fetch(url, { dispatcher: proxyAgent, signal: AbortSignal.timeout(8000) })
            : await fetch(url, { signal: AbortSignal.timeout(8000) });
        const j = await r.json();
        return { ip: j.ip, country: j.country_code, city: j.city, org: j.connection && j.connection.org };
    } catch (e) { return { error: e.message }; }
}

// Nettoyage périodique
setInterval(() => {
    const now = Date.now();
    for (const [k, e] of proxyCache) if (now - e.at > e.ttl) cacheDel(k);
    for (const [ip, reqs] of rateLimitMap) {
        const fresh = reqs.filter(t => now - t < 60000);
        if (fresh.length) rateLimitMap.set(ip, fresh); else rateLimitMap.delete(ip);
    }
}, 30000).unref();

// ───────────────────── ROUTES HTTP ─────────────────────
const router = express.Router();

router.use((req, res, next) => {
    res.setHeader('Access-Control-Allow-Origin', '*');
    res.setHeader('Access-Control-Allow-Methods', 'GET, POST, OPTIONS');
    res.setHeader('Access-Control-Allow-Headers', 'X-API-Key, Content-Type, Range');
    res.setHeader('Access-Control-Expose-Headers', 'X-Upstream-Status');
    if (req.method === 'OPTIONS') return res.sendStatus(200);
    next();
});

// ───────── Filtrage / tri / facettes ─────────
const parseList = v => String(v || '').split(',').map(x => x.trim().toLowerCase()).filter(Boolean);

function chQuality(c) { return qualityOf(c.media && c.media.height); }

function publicChannel(c) {
    const m = c.media || {};
    return {
        id: c.id, name: c.name, group: c.group, logo: c.logo, country: c.country, chno: c.chno, source: c.source,
        countryCode: c.countryCode || null, countryName: countryName(c.countryCode), countrySource: c.countrySource || null,
        language: c.language || null, tvgId: c.tvgId || null, tvgName: c.tvgName || null, genreTag: c.genreTag || null,
        category: c.category, categoryLabel: CAT_LABELS[c.category] || CAT_LABELS.other,
        quality: chQuality(c),
        resolution: m.width && m.height ? `${m.width}x${m.height}` : null,
        width: m.width || null, height: m.height || null, fps: m.fps || null,
        bandwidth: m.bandwidth || null, codecs: m.codecs || null, variants: m.variants || 0,
        mediaSource: m.source || null,          // "manifest" = mesuré, "name" = lu dans le nom, null = inconnu
        isAlive: c.isAlive, reason: c.reason, lastCheck: c.lastCheck,
    };
}

// `skip` : dimensions ignorées (sert à calculer les facettes sans filtrer sur leur propre dimension)
function filterChannels(qs, skip = []) {
    const sk = new Set(skip);
    const terms = normText(qs.q || '').split(/\s+/).filter(Boolean);
    const cats = parseList(qs.category);
    const quals = parseList(qs.quality);
    const minRank = QUALITY_RANK[String(qs.minQuality || '').toLowerCase()];
    const minH = parseInt(qs.minHeight, 10) || 0;
    const minFps = parseFloat(qs.minFps) || 0;
    const group = qs.group ? String(qs.group).toLowerCase() : '';
    // pays : codes ISO ou noms (FR, fr, France, Canada…), plusieurs possibles séparés par des virgules
    const countries = parseList(qs.country).map(v => (v.length === 2 ? v.toUpperCase() : (COUNTRY_BY_NAME.get(normText(v)) || v.toUpperCase())));
    const sources = parseList(qs.source);
    const status = String(qs.status || (qs.includeDead === '1' ? 'all' : 'default')).toLowerCase();
    const adult = String(qs.adult || '0').toLowerCase();    // 0 (défaut : masqué) | 1 (inclus) | only

    return ALL_CHANNELS.filter(c => {
        if (adult === 'only') { if (c.category !== 'adult') return false; }
        else if (adult !== '1' && c.category === 'adult') return false;

        if (!sk.has('status')) {
            if (status === 'alive' && c.isAlive !== true) return false;
            if (status === 'dead' && c.isAlive !== false) return false;
            if (status === 'unknown' && c.isAlive !== null) return false;
            if (status === 'default' && c.isAlive === false) return false;
        }
        if (terms.length && !sk.has('q')) {
            const hay = normText([c.name, c.group, c.id, c.countryName || countryName(c.countryCode), c.genreTag, c.tvgId].join(' '));
            if (!terms.every(t => hay.includes(t))) return false;
        }
        if (cats.length && !sk.has('category') && !cats.includes(c.category)) return false;
        if (group && !sk.has('group') && c.group.toLowerCase() !== group) return false;
        if (countries.length && !sk.has('country') && !countries.includes(c.countryCode)) return false;
        if (sources.length && !sk.has('source') && !sources.includes(c.source.toLowerCase())) return false;

        if (!sk.has('quality')) {
            const q = chQuality(c);
            if (quals.length && !quals.includes(q)) return false;
            if (minRank !== undefined && QUALITY_RANK[q] < minRank) return false;
            if (minH && (!c.media || !c.media.height || c.media.height < minH)) return false;
        }
        if (minFps && !sk.has('fps') && (!c.media || !c.media.fps || c.media.fps < minFps)) return false;
        return true;
    });
}

function sortChannels(list, sort, order) {
    const num = c => parseInt(c.chno, 10) || 99999;
    const keys = {
        num: c => num(c),
        name: c => normText(c.name),
        country: c => normText(countryName(c.countryCode) || 'zzz'),
        quality: c => (c.media && c.media.height) || -1,
        fps: c => (c.media && c.media.fps) || -1,
        status: c => (c.isAlive === true ? 0 : c.isAlive === null ? 1 : 2),
    };
    const key = keys[sort] || keys.num;
    const defaultDesc = sort === 'quality' || sort === 'fps';
    const dir = (order === 'desc' ? -1 : order === 'asc' ? 1 : (defaultDesc ? -1 : 1));
    return list.sort((a, b) => {
        const ka = key(a), kb = key(b);
        if (ka < kb) return -1 * dir;
        if (ka > kb) return 1 * dir;
        return num(a) - num(b) || a.name.localeCompare(b.name);
    });
}

function facet(list, keyFn, labelFn) {
    const m = new Map();
    for (const c of list) { const k = keyFn(c); m.set(k, (m.get(k) || 0) + 1); }
    return [...m.entries()].map(([id, count]) => ({ id, ...(labelFn ? { label: labelFn(id) } : {}), count }))
        .sort((a, b) => b.count - a.count || String(a.id).localeCompare(String(b.id)));
}

router.get('/channels', rateLimiter, (req, res) => {
    const matched = filterChannels(req.query);
    sortChannels(matched, String(req.query.sort || 'num').toLowerCase(), String(req.query.order || '').toLowerCase());

    const limit = Math.min(Math.max(parseInt(req.query.limit, 10) || 0, 0), 5000);   // 0 = tout
    const offset = Math.max(parseInt(req.query.offset, 10) || 0, 0);
    const page = limit ? matched.slice(offset, offset + limit) : matched.slice(offset);

    res.json({
        success: true, total: matched.length, totalAll: ALL_CHANNELS.length,
        returned: page.length, offset, limit: limit || null,
        verifyInProgress: VERIFY_IN_PROGRESS,
        channels: page.map(c => pickFields(publicChannel(c), req.query.fields)),
    });
});

// ?fields=id,name,logo → réponse allégée
function pickFields(obj, fields) {
    const list = parseList(fields);
    if (!list.length) return obj;
    const keys = Object.keys(obj);
    const out = {};
    for (const k of keys) if (list.includes(k.toLowerCase())) out[k] = obj[k];
    return out;
}

// Fiche complète d'une chaîne (tous les attributs de la playlist + niveaux de qualité)
router.get('/channels/:id', rateLimiter, (req, res) => {
    const ch = ALL_CHANNELS.find(c => c.id === req.params.id);
    if (!ch) return res.status(404).json({ success: false, error: 'chaîne introuvable' });
    res.json({
        success: true,
        channel: {
            ...publicChannel(ch),
            levels: (ch.media && ch.media.levels) || [],
            attrs: ch.attrs || {},
            requiresHeaders: Object.keys(ch.customHeaders || {}),
            directPlayable: !['Referer', 'Origin', 'Cookie'].some(k => ch.customHeaders[k]),
            lastAlive: ch.lastAlive,
        },
    });
});

// Logo de la chaîne relayé par le serveur (évite hotlink / contenu mixte), mis en cache 24 h par le navigateur
router.get('/logo/:id', rateLimiter, async (req, res) => {
    const ch = ALL_CHANNELS.find(c => c.id === req.params.id);
    if (!ch || !ch.logo) return res.status(404).json({ success: false, error: 'logo introuvable' });
    try {
        const r = await proxyFetch(ch.logo, {});
        if (!/^image\//i.test(r.contentType)) return res.status(415).json({ success: false, error: 'ce n\'est pas une image' });
        res.setHeader('Content-Type', r.contentType);
        res.setHeader('Cache-Control', 'public, max-age=86400');
        res.send(r.body);
    } catch (err) {
        res.status(502).json({ success: false, error: err.message, upstreamStatus: err.upstreamStatus || null });
    }
});

// Compteurs par genre / qualité / source / groupe / fps pour construire des filtres (respecte les autres filtres de la requête)
router.get('/facets', rateLimiter, (req, res) => {
    res.json({
        success: true,
        total: filterChannels(req.query).length,
        categories: facet(filterChannels(req.query, ['category']), c => c.category, id => CAT_LABELS[id]),
        qualities: facet(filterChannels(req.query, ['quality']), chQuality)
            .sort((a, b) => QUALITY_RANK[b.id] - QUALITY_RANK[a.id]),
        countries: facet(filterChannels(req.query, ['country']), c => c.countryCode || null, id => countryName(id)),
        sources: facet(filterChannels(req.query, ['source']), c => c.source),
        groups: facet(filterChannels(req.query, ['group']), c => c.group),
        fps: facet(filterChannels(req.query, ['fps']), c => (c.media && c.media.fps) || null)
            .sort((a, b) => (b.id || 0) - (a.id || 0)),
    });
});

// Définitions fixes (genres, niveaux de qualité, valeurs acceptées) — utile pour construire une interface
router.get('/taxonomy', rateLimiter, (req, res) => {
    res.json({
        success: true,
        categories: Object.entries(CAT_LABELS).map(([id, label]) => ({ id, label, hiddenByDefault: id === 'adult' })),
        qualities: [
            { id: '4k', minHeight: 2000 }, { id: 'fhd', minHeight: 1000 }, { id: 'hd', minHeight: 700 },
            { id: 'sd', minHeight: 460 }, { id: 'ld', minHeight: 1 }, { id: 'unknown', minHeight: null },
        ],
        sort: ['num', 'name', 'quality', 'fps', 'status'],
        status: ['default', 'alive', 'dead', 'unknown', 'all'],
        adult: ['0', '1', 'only'],
    });
});

// Liste des pays disponibles (code ISO, nom français, nombre de chaînes) ; respecte les filtres de la requête
router.get('/countries', rateLimiter, (req, res) => {
    const list = facet(filterChannels(req.query, ['country']), c => c.countryCode || null, id => countryName(id));
    list.sort((a, b) => String(a.label || 'zzz').localeCompare(String(b.label || 'zzz'), 'fr'));
    res.json({ success: true, countries: list.map(x => ({ code: x.id, name: x.label || null, count: x.count })) });
});

router.get('/groups', rateLimiter, (req, res) => {
    const groups = {};
    for (const c of filterChannels(req.query)) groups[c.group] = (groups[c.group] || 0) + 1;
    res.json({ success: true, groups });
});

router.get('/stream/:id', rateLimiter, (req, res) => {
    const ch = ALL_CHANNELS.find(c => c.id === req.params.id);
    if (!ch) return res.status(404).json({ success: false, error: 'chaîne introuvable' });
    // ?force=1 permet de tester une chaîne marquée hors ligne (debug)
    if (ch.isAlive === false && req.query.force !== '1') {
        return res.status(410).json({ success: false, error: 'chaîne hors ligne', reason: ch.reason });
    }
    const maxH = parseInt(req.query.maxHeight, 10) || 0, maxB = parseInt(req.query.maxBandwidth, 10) || 0;
    res.json({
        success: true, id: ch.id, name: ch.name, group: ch.group, logo: ch.logo,
        category: ch.category, quality: chQuality(ch),
        countryCode: ch.countryCode || null, countryName: countryName(ch.countryCode),
        resolution: ch.media && ch.media.width && ch.media.height ? `${ch.media.width}x${ch.media.height}` : null,
        fps: (ch.media && ch.media.fps) || null,
        levels: (ch.media && ch.media.levels) || [],
        maxHeight: maxH || null, maxBandwidth: maxB || null,
        // Avec maxHeight / maxBandwidth, le proxy retire du manifeste les variantes plus lourdes (utile selon l'appareil et la connexion)
        streamUrl: buildProxyUrl(ch.url, ch.customHeaders, { maxHeight: maxH, maxBandwidth: maxB }),
        // URL d'origine : lisible directement par le navigateur (IP du client) si aucun en-tête spécial n'est requis
        // (le User-Agent seul n'empêche pas : le navigateur envoie déjà un UA de navigateur)
        directUrl: ['Referer', 'Origin', 'Cookie'].some(k => ch.customHeaders[k]) ? null : ch.url,
        // vrai si la dernière vérification serveur a reçu un 403/451 du CDN (géoblocage probable)
        geoHint: !!(ch.reason && /403|451/.test(ch.reason)),
    });
});

router.get('/proxy', rateLimiter, async (req, res) => {
    let target = req.query.url;
    if (!target || typeof target !== 'string') return res.status(400).send('url requis');

    if (target.startsWith('b64_')) {
        try { target = unb64u(target.slice(4)); } catch { return res.status(400).send('URL base64 invalide'); }
    }

    let customHeaders = {};
    const hParam = typeof req.query.h === 'string' ? req.query.h : '';
    if (hParam) {
        try { customHeaders = sanitizeHeaders(JSON.parse(unb64u(hParam))); }
        catch (e) { console.warn('[Proxy] Erreur décodage en-têtes:', e.message); }
    }

    if (PROXY_SECRET) {
        const given = typeof req.query.sig === 'string' ? req.query.sig : '';
        const expected = sign(target, hParam);
        const ok = given.length === expected.length && crypto.timingSafeEqual(Buffer.from(given), Buffer.from(expected));
        if (!ok) return res.status(403).send('signature invalide');
    }

    try {
        const opts = {};
        const mh = parseInt(req.query.mh, 10), mb = parseInt(req.query.mb, 10);
        if (mh > 0) opts.maxHeight = mh;
        if (mb > 0) opts.maxBandwidth = mb;
        const result = await proxyFetch(target, customHeaders, opts);
        res.setHeader('Content-Type', result.contentType);
        res.setHeader('Cache-Control', result.contentType.includes('mpegurl') ? 'no-cache' : 'public, max-age=30');
        res.send(result.body);
    } catch (err) {
        const status = err.upstreamStatus || 0;
        console.error(`[Proxy Error] ${shortUrl(target)} : ${err.message}`);
        if (status) res.setHeader('X-Upstream-Status', String(status));
        res.status(502).json({
            success: false, error: err.message, upstreamStatus: status || null,
            hint: (status === 403 || status === 451)
                ? 'Le CDN refuse cette IP (géoblocage probable). Voir /live/diag et la variable FR_PROXY.'
                : undefined,
        });
    }
});

// ───────────────────── Routes Admin ─────────────────────
router.get('/stats', authAdmin, (req, res) => {
    const total = ALL_CHANNELS.length;
    const alive = ALL_CHANNELS.filter(c => c.isAlive === true).length;
    const dead = ALL_CHANNELS.filter(c => c.isAlive === false).length;
    const bySource = {}, byGroup = {}, byCategory = {}, byQuality = {}, byCountry = {};
    for (const c of ALL_CHANNELS) {
        bySource[c.source] = (bySource[c.source] || 0) + 1;
        byGroup[c.group] = (byGroup[c.group] || 0) + 1;
        byCategory[c.category] = (byCategory[c.category] || 0) + 1;
        byCountry[c.countryCode || '?'] = (byCountry[c.countryCode || '?'] || 0) + 1;
        const q = chQuality(c);
        byQuality[q] = (byQuality[q] || 0) + 1;
    }
    res.json({
        success: true, total, alive, dead, bySource, byGroup, byCategory, byQuality, byCountry,
        verifyInProgress: VERIFY_IN_PROGRESS, proxyCacheSize: proxyCache.size, proxyCacheMB: +(cacheBytes / 1048576).toFixed(1),
        frProxy: !!proxyAgent, lastRefresh: PLAYLIST_LAST_REFRESH, lastVerify: VERIFY_LAST_RUN,
    });
});

// Diagnostic : pays de sortie du serveur + test d'une chaîne (manifeste → 1re playlist enfant)
// Ex : /live/diag/14_14__c_news?key=XXX
router.get(['/diag', '/diag/:id'], authAdmin, async (req, res) => {
    const out = { egressDirect: await egressInfo(false) };
    if (proxyAgent) out.egressViaFrProxy = await egressInfo(true);
    if (req.params.id) {
        const ch = ALL_CHANNELS.find(c => c.id === req.params.id);
        if (!ch) return res.status(404).json({ success: false, error: 'chaîne introuvable' });
        try { out.probe = await probeChannel(ch); } catch (e) { out.probe = { ok: false, error: e.message }; }
        out.customHeaders = ch.customHeaders;
        out.usesFrProxy = (() => { try { return useProxyFor(new URL(out.probe.host ? 'https://' + out.probe.host : ch.url).hostname); } catch { return false; } })();
    }
    res.json({ success: true, ...out });
});

router.post('/refresh', authAdmin, async (req, res) => {
    await loadPlaylists();
    verifyAllChannels().catch(console.error);
    res.json({ success: true, total: ALL_CHANNELS.length });
});

router.post('/verify', authAdmin, (req, res) => {
    verifyAllChannels().catch(console.error);
    res.json({ success: true, message: 'vérification lancée' });
});

// ───────────────────── Init ─────────────────────
async function initCache() {
    console.log('[Live] Initialisation...');
    await loadPlaylists().catch(console.error);
    verifyAllChannels().catch(console.error);

    setInterval(() => { loadPlaylists().then(() => verifyAllChannels()).catch(console.error); }, PLAYLIST_REFRESH_INTERVAL).unref();
    setInterval(() => { verifyAllChannels().catch(console.error); }, VERIFY_INTERVAL).unref();

    console.log('[Live] Module prêt');
}

module.exports = router;
module.exports.initCache = initCache;
module.exports._test = { filterMasterVariants, categoryFromTag, resolveCountry, countryName, parseM3U, rewriteManifest, isPrivateIP, buildProxyUrl, categorize, qualityOf, heightFromTag, parseVariants, filterChannels, sortChannels, publicChannel, setChannels: l => { ALL_CHANNELS = l; } };
