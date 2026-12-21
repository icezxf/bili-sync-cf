#!/usr/bin/env python3
import sys, os, subprocess
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sync
BV='BV1ZDjd6YErZ'
fmt=sync.quality_to_format({})
_ck=sync.bili_cookie_str()
cf=sync.write_cookie_file(_ck,'bili') if _ck else None
cmd=['yt-dlp','--no-warnings','--no-playlist','-f',fmt,'-g']
if cf: cmd += ['--cookies', str(cf)]
cmd += [f'https://www.bilibili.com/video/{BV}']
r=subprocess.run(cmd,capture_output=True,text=True,timeout=300)
url=(r.stdout or '').strip().splitlines()[0]
UA='Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
# 1) curl probe
c=subprocess.run(['curl','-s','-o','/dev/null','-w','%{http_code} %{size_download} %{speed_download}',
  '-H','User-Agent: '+UA,'-H','Referer: https://www.bilibili.com/video/'+BV,'--max-time','120',url],capture_output=True,text=True)
print('[probe] curl:', c.stdout.strip(), flush=True)
# 2) aria2 minimal
a=subprocess.run(['aria2c','--console-log-level=error','--file-allocation=none','-d','/tmp/av4','-o','t.m4s',
  '--header','User-Agent: '+UA,'--header','Referer: https://www.bilibili.com/video/'+BV,
  '--timeout=20','--max-tries=1',url],capture_output=True,text=True,timeout=120)
print('[probe] aria2 minimal rc=',a.returncode, (a.stderr or '')[-150:], flush=True)
