#!/usr/bin/env python3
import sys, os, subprocess
from urllib.parse import urlparse
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sync
BV='BV1ZDjd6YErZ'; fmt=sync.quality_to_format({})
_ck=sync.bili_cookie_str()
cf=sync.write_cookie_file(_ck,'bili') if _ck else None
cmd=['yt-dlp','--no-warnings','--no-playlist','-f',fmt,'-g']
if cf: cmd += ['--cookies', str(cf)]
cmd += [f'https://www.bilibili.com/video/{BV}']
r=subprocess.run(cmd,capture_output=True,text=True,timeout=300)
urls=(r.stdout or '').strip().splitlines()
print('[host] total urls:', len(urls), flush=True)
UA='Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36'
for i,u in enumerate(urls):
    host=urlparse(u).hostname
    c=subprocess.run(['curl','-s','-o','/dev/null','-w','%{http_code}','--max-time','30',
        '-H','User-Agent: '+UA,'-H','Referer: https://www.bilibili.com/video/'+BV,u],capture_output=True,text=True)
    print(f'[host] {i} {host} -> {c.stdout.strip()}', flush=True)
