#!/usr/bin/env python3
import sys, os, subprocess
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sync
BV='BV1ZDjd6YErZ'; fmt=sync.quality_to_format({})
_ck=sync.bili_cookie_str()
cf=sync.write_cookie_file(_ck,'bili') if _ck else None
cmd=['yt-dlp','--no-warnings','--no-playlist','-f',fmt,'-g']
if cf: cmd += ['--cookies', str(cf)]
cmd += [f'https://www.bilibili.com/video/{BV}']
r=subprocess.run(cmd,capture_output=True,text=True,timeout=300)
url=(r.stdout or '').strip().splitlines()[0]
H=['User-Agent: Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
   'Accept: text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8',
   'Accept-Language: en-us,en;q=0.5','Sec-Fetch-Mode: navigate','Referer: https://www.bilibili.com/video/'+BV]
args=[]
for h in H: args += ['-H',h]
c=subprocess.run(['curl','-s','-o','/dev/null','-w','%{http_code} %{size_download}']+args+['--max-time','60',url],capture_output=True,text=True)
print('[hdrs] curl all headers:', c.stdout.strip(), flush=True)
aargs=[]
for h in H[1:]: aargs += ['--header',h]
a=subprocess.run(['aria2c','--console-log-level=error','--file-allocation=none','-d','/tmp/av5','-o','t.m4s']+aargs+['--timeout=20','--max-tries=1',url],capture_output=True,text=True,timeout=120)
print('[hdrs] aria2 all headers rc=',a.returncode,(a.stderr or '')[-200:].replace('\n',' '), flush=True)
