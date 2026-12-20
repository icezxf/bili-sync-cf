#!/usr/bin/env python3
"""在 Actions 测试不同分片大小对上传总耗时的影响（同一份数据，不同 part_size）。"""
import sys, os, json, time, urllib.request, tempfile, hashlib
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
sync.SETTINGS={'cloud_upload_relay':True,'worker_url':'https://bili-sync-cf.2435817633.workers.dev',
               'relay_provider':'cf','admin_password':'admin123'}
c=sync.Cloud139(cfg['mobile139_auth'])
root=cfg.get('mobile139_remote_root','BiliSync')
test_dir=c.ensure_dir(root+'/_chunksize_'+time.strftime('%H%M%S'))
print(f'[chunk] dir={test_dir}',flush=True)

DATA_MB=60
# 每种分片用不同数据，避免139秒传导致测不出速度

def upload_with_part_size(name, part_mb):
    """手动实现上传，用指定分片大小"""
    import requests, urllib.parse, math
    data=os.urandom(DATA_MB*1024*1024)  # 每次不同数据
    digest=hashlib.sha256(data).hexdigest()
    part_size=part_mb*1024*1024
    parts=[]; off=0
    while off < len(data):
        ps=min(part_size, len(data)-off)
        parts.append({'partNumber':len(parts)+1,'partSize':ps,'parallelHashCtx':{'partOffset':off}})
        off+=ps
    relay='https://bili-sync-cf.2435817633.workers.dev'
    def call139(path, body, catalog='/'):
        raw=json.dumps(body,separators=(',',':'),ensure_ascii=False)
        # 复用 Cloud139.call 但走 relay（SETTINGS 已配）
        return c.call(path,body,catalog)
    created=call139('/file/create',{
        'parentFileId':test_dir,'name':name,'type':'file','contentHash':digest,
        'contentHashAlgorithm':'SHA256','contentType':'application/octet-stream',
        'size':len(data),'fileRenameMode':'auto_rename','partInfos':parts})
    if created.get('rapidUpload'): return -1,0
    fid=created['fileId']; uid=created.get('uploadId','')
    part_infos=created.get('partInfos',[])
    t0=time.time()
    for i,pi in enumerate(part_infos):
        url=pi.get('uploadUrl','')
        if not url: raise RuntimeError(f'no url part {i}')
        p=parts[i]; po=p['parallelHashCtx']['partOffset']; chunk=data[po:po+p['partSize']]
        # 走 relay PUT
        target=relay+'/api/cloud/relay-put?url='+urllib.parse.quote(url,safe='')+'&token=admin123'
        r=requests.put(target,data=chunk,headers={'Content-Type':'application/octet-stream'},timeout=300)
        if not (r.status_code//100==2 and r.json().get('success')):
            raise RuntimeError(f'PUT part {i} failed: {r.status_code} {r.text[:100]}')
    dt=time.time()-t0
    call139('/file/complete',{'fileId':fid,'uploadId':uid,'contentHash':digest,'contentHashAlgorithm':'SHA256','size':len(data)},test_dir)
    c.remove([fid])
    return dt, len(part_infos)

results=[]
for pm in [5, 20, 55]:
    name=f'test_{DATA_MB}MB_{pm}MBparts.bin'
    try:
        dt,nparts=upload_with_part_size(name,pm)
        speed=DATA_MB*1024/dt if dt>0 else 0
        results.append((pm,round(dt,1),nparts,round(speed)))
        print(f'[chunk] {pm}MB/片: {nparts}片, {dt:.1f}s, {speed:.0f}KB/s',flush=True)
    except Exception as e:
        print(f'[chunk] {pm}MB/片 FAIL: {str(e)[:120]}',flush=True)
c.cleanup_empty_dirs(test_dir)
print('[chunk] RESULTS: '+json.dumps(results),flush=True)
