#!/usr/bin/env python3
import sys, os, subprocess, json
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sync
BV='BV1ZDjd6YErZ'
fmt=sync.quality_to_format({})
base=['yt-dlp','--no-warnings','--no-playlist','-f',fmt,'-g']
_ck=sync.bili_cookie_str()
cf=None
if _ck:
    cf=sync.write_cookie_file(_ck,'bili')
    if cf: base += ['--cookies', str(cf)]
base += [f'https://www.bilibili.com/video/{BV}']
r=subprocess.run(base, capture_output=True, text=True, timeout=300)
urls=(r.stdout or '').strip().splitlines()
print('[manual] urls:', len(urls), flush=True)
if not urls:
    print('no url', r.stderr[-500:]); sys.exit(0)
url=urls[0]
os.makedirs('/tmp/av2', exist_ok=True)
cmd=['aria2c','--console-log-level=info','--summary-interval=5','--file-allocation=none',
     '-x','16','-s','16','--min-split-size=1M','--max-connection-per-server=16',
     '--header','User-Agent: Mozilla/5.0','--header','Referer: https://www.bilibili.com/',
     '-d','/tmp/av2','-o','test.m4s',url]
r2=subprocess.run(cmd, capture_output=True, text=True, timeout=300)
print('[manual] aria2 rc=', r2.returncode)
print('[manual] stdout tail:', (r2.stdout or '')[-1500:])
print('[manual] stderr tail:', (r2.stderr or '')[-1500:])
