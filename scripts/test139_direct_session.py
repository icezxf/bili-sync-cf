#!/usr/bin/env python3
"""Actions 直连 139 测试：对比 连接复用(Session) vs 每次新建连接。"""
import sys, os, json, time, urllib.request, tempfile, hashlib, requests, urllib.parse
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
sync.SETTINGS={'cloud_upload_relay':False}  # 强制直连，不走 relay
c=sync.Cloud139(cfg['mobile139_auth'])
test_dir=c.ensure_dir(cfg.get('mobile139_remote_root','BiliSync')+'/_direct_'+time.strftime('%H%M%S'))
print(f'[direct] dir={test_dir}',flush=True)

DATA_MB=20
def upload_once(name, use_session):
    data=os.urandom(DATA_MB*1024*1024)
    digest=hashlib.sha256(data).hexdigest()
    parts=[{'partNumber':1,'partSize':len(data),'parallelHashCtx':{'partOffset':0}}]
    created=c.call('/file/create',{'parentFileId':test_dir,'name':name,'type':'file','contentHash':digest,'contentHashAlgorithm':'SHA256','contentType':'application/octet-stream','size':len(data),'fileRenameMode':'auto_rename','partInfos':parts},test_dir)
    if created.get('rapidUpload'): return -1
    fid=created['fileId']; url=created['partInfos'][0]['uploadUrl']
    sess=requests.Session() if use_session else requests
    t0=time.time()
    r=sess.put(url,data=data,headers={'Content-Type':'application/octet-stream','Content-Length':str(len(data))},timeout=600)
    dt=time.time()-t0
    if not r.status_code//100==2: raise RuntimeError(f'PUT {r.status_code}')
    c.call('/file/complete',{'fileId':fid,'uploadId':created.get('uploadId',''),'contentHash':digest,'contentHashAlgorithm':'SHA256','size':len(data)},test_dir)
    c.remove([fid])
    if use_session: sess.close()
    return dt

results=[]
for label, sess in [('no-session',False),('session',True)]:
    try:
        dt=upload_once(f'direct_{label}.bin', sess)
        speed=DATA_MB*1024/dt if dt>0 else 0
        results.append((label,round(dt,1),round(speed)))
        print(f'[direct] {label}: {dt:.1f}s, {speed:.0f}KB/s',flush=True)
    except Exception as e:
        print(f'[direct] {label} FAIL: {str(e)[:120]}',flush=True)
c.cleanup_empty_dirs(test_dir)
print('[direct] RESULTS: '+json.dumps(results),flush=True)
