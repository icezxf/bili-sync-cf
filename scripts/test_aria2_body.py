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
UA='Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
base=['curl','-s','-D','-','-o','/tmp/body.bin','--max-time','60','-H','User-Agent: '+UA,
      '-H','Referer: https://www.bilibili.com/video/'+BV]
r1=subprocess.run(base+[url],capture_output=True,text=True)
print('[body] status line:', (r1.stdout or '').splitlines()[:5])
try: body=open('/tmp/body.bin','rb').read()[:400]; print('[body] body:', body[:400])
except Exception as e: print('no body', e)
# yt-dlp native 仍可下？用 --downloader default + --max-filesize 2M 测试
r2=subprocess.run(['yt-dlp','--no-warnings','--no-playlist','-f',fmt,'--max-filesize','2M','-o','/tmp/yv/%(title)s.%(ext)s']+(['--cookies',str(cf)] if cf else [])+[f'https://www.bilibili.com/video/{BV}'],capture_output=True,text=True,timeout=180)
print('[body] yt-dlp max2M rc=',r2.returncode, (r2.stderr or '')[-200:].replace('\n',' '))
