#!/usr/bin/env python3
"""对比同一视频用 aria2 多连接 vs yt-dlp 默认下载器的速度。"""
import sys, os, json, time, subprocess, shutil
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sync

BV = 'BV1ZDjd6YErZ'

def run(label, use_aria2):
    outdir = f'/tmp/dltest_{label}'
    shutil.rmtree(outdir, ignore_errors=True)
    os.makedirs(outdir, exist_ok=True)
    fmt = sync.quality_to_format({})
    cmd = ['yt-dlp', '--no-warnings', '--no-playlist', '-f', fmt,
           '-o', outdir + '/%(title)s.%(ext)s']
    _ck = sync.bili_cookie_str()
    if _ck:
        cf = sync.write_cookie_file(_ck, 'bili')
        if cf:
            cmd += ['--cookies', str(cf)]
    if use_aria2:
        if not shutil.which('aria2c'):
            return None, 'aria2c missing'
        cmd += ['--downloader', 'aria2c', '--downloader-args',
                'aria2c:--min-split-size=1M --max-connection-per-server=16 --split=16 --console-log-level=warn']
    cmd += [f'https://www.bilibili.com/video/{BV}']
    t0 = time.time()
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=1500)
    dt = time.time() - t0
    size = 0
    for f in os.listdir(outdir):
        p = os.path.join(outdir, f)
        if os.path.isfile(p) and f.endswith(('.mp4', '.mkv', '.webm')):
            size = os.path.getsize(p)
    print(f'[dl] {label}: rc={r.returncode} {dt:.1f}s size={size/1024/1024:.1f}MB '
          + (f'{size/1024/dt:.0f}KB/s' if size and dt else ''), flush=True)
    if r.returncode != 0:
        print('[dl] err:', (r.stderr or '')[-300:], flush=True)
    return dt, size

for label, use_aria2 in [('default', False), ('aria2', True)]:
    try:
        run(label, use_aria2)
    except Exception as e:
        print(f'[dl] {label} FAIL: {str(e)[:200]}', flush=True)
