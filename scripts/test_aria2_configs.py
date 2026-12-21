#!/usr/bin/env python3
import sys, os, subprocess, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sync
BV='BV1ZDjd6YErZ'
fmt=sync.quality_to_format({})
_ck=sync.bili_cookie_str()
cf=sync.write_cookie_file(_ck,'bili') if _ck else None
def get_url():
    cmd=['yt-dlp','--no-warnings','--no-playlist','-f',fmt,'-g']
    if cf: cmd += ['--cookies', str(cf)]
    cmd += [f'https://www.bilibili.com/video/{BV}']
    r=subprocess.run(cmd,capture_output=True,text=True,timeout=300)
    us=(r.stdout or '').strip().splitlines()
    return us[0] if us else None

UA='Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
configs=[
 ('x16', ['-x','16','-s','16','--min-split-size=1M','--max-connection-per-server=16']),
 ('x4', ['-x','4','-s','4','--min-split-size=1M']),
 ('x1', ['-x','1','-s','1']),
 ('x16_nohdr', ['-x','16','-s','16','--min-split-size=1M','--max-connection-per-server=16']),
]
for name,args in configs:
    url=get_url()
    if not url:
        print(f'[cfg] {name}: no url', flush=True); continue
    cmd=['aria2c','--console-log-level=error','--file-allocation=none','-d','/tmp/av3','-o',name+'.m4s']
    if name!='x16_nohdr':
        cmd += ['--header','User-Agent: '+UA,'--header','Referer: https://www.bilibili.com/video/'+BV]
    cmd += args+['--timeout=20','--max-tries=1',url]
    os.makedirs('/tmp/av3',exist_ok=True)
    t0=time.time()
    r=subprocess.run(cmd,capture_output=True,text=True,timeout=120)
    print(f'[cfg] {name}: rc={r.returncode} {time.time()-t0:.1f}s err={(r.stderr or "")[-200:]}'.replace('\n',' ')[:300], flush=True)
