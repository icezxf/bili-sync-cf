#!/usr/bin/env python3
"""重复测量：单连接 vs 4线程 Range（记录status/bytes）。"""
import sys, os, subprocess, time
from concurrent.futures import ThreadPoolExecutor
import requests
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sync

BV = 'BV1ZDjd6YErZ'
fmt = sync.quality_to_format({})
ck = sync.bili_cookie_str()
cf = sync.write_cookie_file(ck, 'bili') if ck else None
cmd = ['yt-dlp', '--no-warnings', '--no-playlist', '-f', fmt, '-g']
if cf: cmd += ['--cookies', str(cf)]
cmd += [f'https://www.bilibili.com/video/{BV}']
r = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
urls = (r.stdout or '').strip().splitlines()
url = urls[0]
UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/155.0.0.0 Safari/537.36'
H = {'User-Agent': UA, 'Referer': f'https://www.bilibili.com/video/{BV}',
     'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8',
     'Accept-Language': 'en-us,en;q=0.5', 'Sec-Fetch-Mode': 'navigate'}

def dl_range(start, end):
    t0 = time.time()
    rr = requests.get(url, headers=dict(H, **{'Range': f'bytes={start}-{end}'}), timeout=300, stream=True)
    n = 0
    for chunk in rr.iter_content(1024 * 1024):
        n += len(chunk)
    rr.close()
    return rr.status_code, n, time.time() - t0

for round_i in range(2):
    # 单连接：一次 Range 40MB
    st, n, dt = dl_range(0, 40 * 1024 * 1024 - 1)
    print(f'[range] round{round_i} single-40MB: status={st} {n/1048576:.1f}MB {dt:.1f}s {n/1024/dt:.0f}KB/s', flush=True)
    # 4 线程：各 10MB
    t0 = time.time()
    with ThreadPoolExecutor(max_workers=4) as ex:
        res = list(ex.map(lambda i: dl_range(i*10*1048576, (i+1)*10*1048576-1), range(4)))
    dt = time.time() - t0
    total = sum(x[1] for x in res)
    print(f'[range] round{round_i} 4-thread-40MB: {dt:.1f}s total={total/1048576:.1f}MB {total/1024/dt:.0f}KB/s stats={[(c,round(nn/1048576,1)) for c,nn,d in res]}', flush=True)
