#!/usr/bin/env python3
"""测试 B站 CDN 是否支持 Range + 并发 Range 速度（模仿 yt-dlp 的 UA/请求头）。"""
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
print('[range] urls:', len(urls), flush=True)
url = urls[0]
# yt-dlp 同款 UA（Chrome 153-159 随机）
UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/155.0.0.0 Safari/537.36'
H = {'User-Agent': UA, 'Referer': f'https://www.bilibili.com/video/{BV}',
     'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8',
     'Accept-Language': 'en-us,en;q=0.5', 'Sec-Fetch-Mode': 'navigate'}

# 1) Range 探测
try:
    r1 = requests.get(url, headers=dict(H, **{'Range': 'bytes=0-1048575'}), timeout=60, stream=True)
    print('[range] range probe status:', r1.status_code, 'Content-Range:', r1.headers.get('Content-Range'),
          'len:', r1.headers.get('Content-Length'), flush=True)
    r1.close()
except Exception as e:
    print('[range] probe fail:', str(e)[:200], flush=True)

# 2) 4 线程并发 Range 下载 40MB (每片 10MB)
def fetch_range(i):
    start = i * 10 * 1024 * 1024
    end = start + 10 * 1024 * 1024 - 1
    t0 = time.time()
    rr = requests.get(url, headers=dict(H, **{'Range': f'bytes={start}-{end}'}), timeout=300, stream=True)
    n = 0
    for chunk in rr.iter_content(1024 * 1024):
        n += len(chunk)
    rr.close()
    return rr.status_code, n, time.time() - t0

t0 = time.time()
try:
    with ThreadPoolExecutor(max_workers=4) as ex:
        res = list(ex.map(fetch_range, range(4)))
    dt = time.time() - t0
    total = sum(x[1] for x in res)
    print(f'[range] 4-thread 40MB: {dt:.1f}s {total/1024/dt:.0f}KB/s results={[(c,round(n/1048576,1),round(d,1)) for c,n,d in res]}', flush=True)
except Exception as e:
    print('[range] 4-thread fail:', str(e)[:200], flush=True)

# 3) 单连接对照：读 40MB
try:
    t0 = time.time(); n = 0
    rr = requests.get(url, headers=H, timeout=300, stream=True)
    for chunk in rr.iter_content(1024 * 1024):
        n += len(chunk)
        if n >= 40 * 1024 * 1024:
            break
    rr.close()
    dt = time.time() - t0
    print(f'[range] single 40MB: {dt:.1f}s {n/1024/dt:.0f}KB/s', flush=True)
except Exception as e:
    print('[range] single fail:', str(e)[:200], flush=True)
