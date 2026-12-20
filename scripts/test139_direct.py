#!/usr/bin/env python3
"""GitHub Actions 环境测试 139 直连上传速度：1MB/20MB/100MB，强制不走中转。"""
import sys, os, json, time, urllib.request, tempfile
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

# 从 D1 读凭据
acct = os.environ['CF_ACCOUNT_ID']; tok = os.environ['CF_API_TOKEN']; dbid = os.environ['CF_D1_ID']
req = urllib.request.Request(
    f'https://api.cloudflare.com/client/v4/accounts/{acct}/d1/database/{dbid}/query',
    data=json.dumps({'sql': "SELECT key,value FROM settings WHERE key IN ('mobile139_auth','mobile139_remote_root')", 'params': []}).encode(),
    headers={'Authorization': f'Bearer {tok}', 'Content-Type': 'application/json'}, method='POST')
with urllib.request.urlopen(req, timeout=60) as r:
    rows = json.load(r)['result'][0]['results']
cfg = {}
for x in rows:
    v = x['value']
    try: v = json.loads(v)
    except Exception: pass
    cfg[x['key']] = v
auth = cfg['mobile139_auth']; root = cfg.get('mobile139_remote_root', '')

import sync
sync.SETTINGS = {'cloud_upload_relay': False, 'network_proxy': '', 'worker_url': ''}  # 强制直连
cloud = sync.Cloud139(auth)
print(f'[test139] phone={cloud.phone} root={root} relay=OFF', flush=True)
test_dir = root + '/_test139_' + time.strftime('%H%M%S')
did = cloud.ensure_dir(test_dir)
print(f'[test139] test dir={test_dir} id={did}', flush=True)

results = []
for mb in [1, 20, 100]:
    tmp = tempfile.mktemp(suffix='.bin')
    with open(tmp, 'wb') as f:
        f.write(os.urandom(mb * 1024 * 1024))
    t0 = time.time()
    try:
        fid = cloud.upload(did, tmp)
        dt = time.time() - t0
        speed = mb * 1024 / dt
        results.append((mb, round(dt, 1), round(speed), 'OK'))
        print(f'[test139] {mb}MB OK {dt:.1f}s ({speed:.0f}KB/s)', flush=True)
        cloud.remove([fid])
    except Exception as e:
        dt = time.time() - t0
        results.append((mb, round(dt, 1), 0, f'FAIL {str(e)[:100]}'))
        print(f'[test139] {mb}MB FAIL after {dt:.1f}s: {e}', flush=True)
    finally:
        try: os.unlink(tmp)
        except Exception: pass

try:
    cloud.cleanup_empty_dirs(test_dir)
except Exception as e:
    print(f'[test139] cleanup err: {e}', flush=True)
print('[test139] RESULTS: ' + json.dumps(results, ensure_ascii=False), flush=True)
