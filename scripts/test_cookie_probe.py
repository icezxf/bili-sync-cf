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
UA='Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36'
sec=[ 'sec-ch-ua: "Chromium";v="140", "Not=A?Brand";v="24", "Google Chrome";v="140"',
      'sec-ch-ua-mobile: ?0','sec-ch-ua-platform: "Windows"',
      'sec-fetch-dest: empty','sec-fetch-mode: cors','sec-fetch-site: cross-site',
      'Accept-Language: zh-CN,zh;q=0.9,en;q=0.8','Cache-Control: no-cache' ]
def curl(extra_headers, label):
    args=['curl','-s','-o','/dev/null','-w','%{http_code}']
    for h in extra_headers: args += ['-H',h]
    args += ['--max-time','40',url]
    c=subprocess.run(args,capture_output=True,text=True)
    print(f'[ck] {label}: {c.stdout.strip()}', flush=True)
base=['User-Agent: '+UA,'Referer: https://www.bilibili.com/video/'+BV]
curl(base, 'base')
curl(base+['Cookie: '+_ck], 'base+cookie')
curl(base+['Accept: */*']+sec, 'full')
curl(base+['Accept: */*']+sec+['Cookie: '+_ck], 'full+cookie')
# aria2 with cookie header
aargs=[]
for h in (base+['Accept: */*']+sec+['Cookie: '+_ck]): aargs += ['--header',h]
a=subprocess.run(['aria2c','--console-log-level=error','--file-allocation=none','-d','/tmp/av6','-o','t.m4s']+aargs+['--timeout=20','--max-tries=1',url],capture_output=True,text=True,timeout=120)
print('[ck] aria2 full+cookie rc=',a.returncode, flush=True)
