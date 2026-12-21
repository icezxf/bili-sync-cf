#!/usr/bin/env python3
import os, subprocess, sys, time
import imageio_ffmpeg
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sync  # injects scripts/bin PATH (aria2c shim)

exe = imageio_ffmpeg.get_ffmpeg_exe()
print('[ffp] ffmpeg exe:', exe, flush=True)
BV = 'BV1ZDjd6YErZ'
fmt = sync.quality_to_format({})
out = '/tmp/ffpt'
os.makedirs(out, exist_ok=True)
ck = sync.bili_cookie_str()
cf = sync.write_cookie_file(ck, 'bili') if ck else None
cmd = ['yt-dlp', '--no-warnings', '--no-playlist', '-f', fmt, '-o', out + '/%(title)s.%(ext)s',
       '--ffmpeg-location', exe]
if cf:
    cmd += ['--cookies', str(cf)]
cmd += ['--downloader', 'aria2c', '--downloader-args', 'aria2c:--min-split-size=1M --max-connection-per-server=16 --split=16']
cmd += [f'https://www.bilibili.com/video/{BV}']
print('[ffp] which aria2c:', subprocess.run(['which','aria2c'], capture_output=True, text=True).stdout.strip(), flush=True)
t0 = time.time()
r = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
print(f'[ffp] yt-dlp rc={r.returncode} {time.time()-t0:.1f}s', flush=True)
if r.returncode != 0:
    print('[ffp] err:', (r.stderr or '')[-800:], flush=True)
for f in os.listdir(out):
    print('[ffp] file:', f, os.path.getsize(os.path.join(out, f)) // 1024 // 1024, 'MB', flush=True)
