#!/usr/bin/env python3
import sys, os, time, subprocess
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sync
BV='BV1ZDjd6YErZ'
fmt=sync.quality_to_format({})
cmd=['yt-dlp','-v','--no-playlist','-f',fmt,'-o','/tmp/av/%(title)s.%(ext)s']
_ck=sync.bili_cookie_str()
if _ck:
    cf=sync.write_cookie_file(_ck,'bili')
    if cf: cmd += ['--cookies', str(cf)]
cmd += ['--downloader','aria2c','--downloader-args','aria2c:--min-split-size=1M --max-connection-per-server=16 --split=16']
cmd += [f'https://www.bilibili.com/video/{BV}']
os.makedirs('/tmp/av', exist_ok=True)
r=subprocess.run(cmd, capture_output=True, text=True, timeout=300)
print('[verbose] rc=', r.returncode)
out=(r.stdout or '')+'\n'+(r.stderr or '')
# 打印含 aria2 的行和最后 2500 字符
lines=[l for l in out.splitlines() if 'aria2' in l.lower()]
print('\n'.join(lines[-40:]))
print('--- tail ---')
print(out[-2500:])
