#!/usr/bin/env python3
"""测试 B站 dash 各 CDN 域名(Actions 视角)的下载速度。"""
import json, time, sys, urllib.parse
import requests

s = json.load(open('settings.json'))
S = {}
for r in s:
    try:
        S[r['key']] = json.loads(r['value'])
    except Exception:
        S[r['key']] = r['value']

UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36'
ck = '; '.join(f'{k}={S.get(v, "")}' for k, v in [('SESSDATA','sessdata'),('bili_jct','bili_jct'),('buvid3','buvid3'),('DedeUserID','dedeuserid')] if S.get(v))
H = {'User-Agent': UA, 'Referer': 'https://www.bilibili.com/', 'Cookie': ck}
BV = 'BV1ZDjd6YErZ'

try:
    v = requests.get(f'https://api.bilibili.com/x/web-interface/view?bvid={BV}', headers=H, timeout=20).json()['data']
    cid = v['cid']
    q = urllib.parse.urlencode({'bvid': BV, 'cid': cid, 'qn': 80, 'fnval': 4048, 'fourk': 1})
    pu = requests.get('https://api.bilibili.com/x/player/playurl?' + q, headers=H, timeout=20).json()
    dash = (pu.get('data') or {}).get('dash') or {}
    vs = [x for x in (dash.get('video') or []) if int(x.get('height') or 0) >= 1080 and str(x.get('codecs') or '').startswith('avc')]
    if not vs:
        vs = dash.get('video') or []
    fmt = sorted(vs, key=lambda x: int(x.get('height') or 0))[-1]
    urls = [fmt.get('baseUrl')] + list(fmt.get('backupUrl') or [])
    seen = set(); cands = []
    for u in urls:
        if not u: continue
        h = urllib.parse.urlparse(u).hostname
        if h not in seen:
            seen.add(h); cands.append((h, u))
    print('[cdn] height', fmt.get('height'), 'codecs', fmt.get('codecs'), 'hosts', [h for h,_ in cands], flush=True)
    for h, u in cands:
        t0 = time.time(); n = 0; st = 0
        try:
            r = requests.get(u, headers=dict(H, **{'Range': 'bytes=0-4194303'}), timeout=60, stream=True)
            st = r.status_code
            for ch in r.iter_content(1 << 20):
                n += len(ch)
            r.close()
        except Exception as e:
            print(f'[cdn] {h}: FAIL {str(e)[:120]}', flush=True); continue
        dt = time.time() - t0
        print(f'[cdn] {h}: status={st} {n/1048576:.1f}MB {dt:.1f}s {n/1024/dt:.0f}KB/s', flush=True)
except Exception as e:
    print('[cdn] test failed:', str(e)[:300], flush=True)
