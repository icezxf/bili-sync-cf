#!/usr/bin/env python3
"""验证 aria2c shim 经 yt-dlp 下载 B站视频（并发 Range）."""
import sys, os, subprocess, time  # noqa
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sync  # 会注入 PATH shim
BV = 'BV1ZDjd6YErZ'
fmt = sync.quality_to_format({})
out = '/tmp/shimtest'
os.makedirs(out, exist_ok=True)
cmd = ['yt-dlp', '--no-warnings', '--no-playlist', '-f', fmt, '-o', out + '/%(title)s.%(ext)s']
ck = sync.bili_cookie_str()
cf = sync.write_cookie_file(ck, 'bili') if ck else None
if cf:
    cmd += ['--cookies', str(cf)]
cmd += ['--downloader', 'aria2c', '--downloader-args',
        'aria2c:--min-split-size=1M --max-connection-per-server=16 --split=16']
cmd += [f'https://www.bilibili.com/video/{BV}']
print('[shimdl] which aria2c:', subprocess.run(['which', 'aria2c'], capture_output=True, text=True).stdout.strip(), flush=True)
t0 = time.time()
r = subprocess.run(cmd, capture_output=True, text=True, timeout=1200)
dt = time.time() - t0
size = 0
for f in os.listdir(out):
    p = os.path.join(out, f)
    if os.path.isfile(p) and f.endswith(('.mp4', '.mkv', '.webm')):
        size = os.path.getsize(p)
print(f'[shimdl] rc={r.returncode} {dt:.1f}s size={size/1048576:.1f}MB {size/1024/dt if dt else 0:.0f}KB/s', flush=True)
if r.returncode != 0:
    print('[shimdl] err:', (r.stderr or '')[-600:], flush=True)
