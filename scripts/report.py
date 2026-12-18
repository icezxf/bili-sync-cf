#!/usr/bin/env python3
"""把同步结果直接回写 D1（不经过 Worker API）。"""
import json, os, urllib.request, time

result = json.load(open('sync_result.json')) if os.path.exists('sync_result.json') else {'uploaded': 0, 'failed': 0, 'error': '未生成结果'}
status = 'failed' if result.get('failed') else 'success'
acct = os.environ['CF_ACCOUNT_ID']; token = os.environ['CF_API_TOKEN']; dbid = os.environ['CF_D1_ID']
sql = "UPDATE sync_jobs SET status=?,finished_at=?,summary=?,error=? WHERE id=(SELECT id FROM sync_jobs WHERE status IN ('pending','running') ORDER BY id DESC LIMIT 1)"
params = [status, time.strftime('%Y-%m-%d %H:%M:%S'), json.dumps(result, ensure_ascii=False), None]

for i in range(8):
    try:
        req = urllib.request.Request(
            f'https://api.cloudflare.com/client/v4/accounts/{acct}/d1/database/{dbid}/query',
            data=json.dumps({'sql': sql, 'params': params}).encode(),
            headers={'Authorization': f'Bearer {token}', 'Content-Type': 'application/json'}, method='POST')
        with urllib.request.urlopen(req, timeout=60) as r:
            d = json.load(r)
        print('report:', d.get('success'))
        break
    except Exception as e:
        print(f'retry {i+1}:', str(e)[:60])
        time.sleep(5)
