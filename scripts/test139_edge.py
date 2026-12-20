#!/usr/bin/env python3
"""Actions 环境实测 EdgeOne 中转上传 139 速度（1/20/50MB，串行）。"""
import sys, os, json, time, urllib.request, tempfile
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
acct=os.environ['CF_ACCOUNT_ID']; tok=os.environ['CF_API_TOKEN']; dbid=os.environ['CF_D1_ID']
req=urllib.request.Request(f'https://api.cloudflare.com/client/v4/accounts/{acct}/d1/database/{dbid}/query',
    data=json.dumps({'sql':"SELECT key,value FROM settings WHERE key IN ('mobile139_auth','mobile139_remote_root')",'params':[]}).encode(),
    headers={'Authorization':f'Bearer {tok}','Content-Type':'application/json'},method='POST')
with urllib.request.urlopen(req,timeout=60) as r: rows=json.load(r)['result'][0]['results']
cfg={}
for x in rows:
    v=x['value']
    try: v=json.loads(v)
    except: pass
    cfg[x['key']]=v

import sync
sync.SETTINGS={'cloud_upload_relay':True,'worker_url':'https://15.icefire000.qzz.io',
               'relay_provider':'edgeone','admin_password':'admin123','network_proxy':''}
cloud=sync.Cloud139(cfg['mobile139_auth'])
print(f'[edge139] phone={cloud.phone} relay=edgeone serial',flush=True)
test_dir=cfg.get('mobile139_remote_root','BiliSync')+'/_edge139_'+time.strftime('%H%M%S')
did=cloud.ensure_dir(test_dir)
print(f'[edge139] dir={test_dir}',flush=True)
results=[]
for mb in [1,20,50]:
    tmp=tempfile.mktemp(suffix='.bin')
    with open(tmp,'wb') as f: f.write(os.urandom(mb*1024*1024))
    t0=time.time()
    try:
        fid=cloud.upload(did,tmp)
        dt=time.time()-t0
        results.append((mb,round(dt,1),round(mb*1024/dt),'OK'))
        print(f'[edge139] {mb}MB OK {dt:.1f}s ({mb*1024/dt:.0f}KB/s)',flush=True)
        cloud.remove([fid])
    except Exception as e:
        results.append((mb,round(time.time()-t0,1),0,f'FAIL {str(e)[:80]}'))
        print(f'[edge139] {mb}MB FAIL: {e}',flush=True)
    finally:
        try: os.unlink(tmp)
        except: pass
try: cloud.cleanup_empty_dirs(test_dir)
except: pass
print('[edge139] RESULTS: '+json.dumps(results,ensure_ascii=False),flush=True)
