import json, re, urllib.request, urllib.parse

PLAYER = 'https://netfly-player-production.up.railway.app'
PWA = 'https://netfly-pwa-temp-production.up.railway.app'
UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36'

def get(url, headers=None, n=2048):
    req = urllib.request.Request(url, headers={'User-Agent': UA, **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, dict(r.headers), r.read(n).decode('utf-8', 'replace')
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), ''
    except Exception as e:
        return 'ERR', {}, str(e)[:120]

refs = json.dumps([{'provider':'frembed','id':'157336','kind':'movie'},{'provider':'french-stream','id':'15971','kind':'movie'}])
_, _, body = get(f"{PLAYER}/api/catalog/sources?" + urllib.parse.urlencode({'refs':refs,'sa':1,'epi':1,'fresh':1}), n=200000)
srcs = json.loads(body).get('sources', [])
targets = [s for s in srcs if s.get('type') == 'hls' and s['hoster'] in ('Vidzy','Uqload')]

VARIANTS = [
  ('aucun header', {}),
  ('Origin PWA', {'Origin': PWA}),
  ('Origin+Referer PWA', {'Origin': PWA, 'Referer': PWA + '/'}),
  ('Referer hebergeur', None),
]

print('# Probe CORS / Referer\n')
print('Runner GitHub = IP differente du serveur Onyx qui a extrait le jeton (teste aussi la liaison IP).\n')
for s in targets:
    host_ref = re.match(r'https?://[^/]+/', s['host_url']).group(0)
    print(f"## {s['hoster']} {s['lang']} (bound={s.get('bound')})\n")
    print('| Cible | Variante | Statut | Access-Control-Allow-Origin | Debut corps |')
    print('|---|---|---|---|---|')
    seg_url = None
    for name, h in VARIANTS:
        hh = h if h is not None else {'Referer': host_ref, 'Origin': host_ref.rstrip('/')}
        st, hd, b = get(s['url'], hh)
        acao = {k.lower(): v for k, v in hd.items()}.get('access-control-allow-origin', '-')
        print(f"| playlist | {name} | {st} | {acao} | {b[:40].replace(chr(10),' ')!s} |")
        if st == 200 and not seg_url:
            lines = [l for l in b.splitlines() if l and not l.startswith('#')]
            if lines:
                sub = urllib.parse.urljoin(s['url'], lines[0])
                st2, _, b2 = get(sub, hh, n=50000)
                segs = [l for l in b2.splitlines() if l and not l.startswith('#')]
                seg_url = urllib.parse.urljoin(sub, segs[0]) if segs else sub
    if seg_url:
        for name, h in VARIANTS:
            hh = h if h is not None else {'Referer': host_ref, 'Origin': host_ref.rstrip('/')}
            st, hd, b = get(seg_url, hh, n=64)
            acao = {k.lower(): v for k, v in hd.items()}.get('access-control-allow-origin', '-')
            print(f"| segment | {name} | {st} | {acao} | {len(b)} octets lus |")
    print()
