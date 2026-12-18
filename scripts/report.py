#!/usr/bin/env python3
"""把同步结果回写到 Worker（供前端展示状态）。"""
import json, os, urllib.request

url = os.environ.get('WORKER_URL', '').rstrip('/')
secret = os.environ.get('SYNC_API_SECRET', '')
result = json.load(open('sync_result.json')) if os.path.exists('sync_result.json') else {'uploaded': 0, 'failed': 0, 'error': '未生成结果'}
status = 'failed' if result.get('failed') else 'success'
body = json.dumps({'status': status, 'summary': result, 'error': None}).encode()
req = urllib.request.Request(
    f'{url}/api/sync/report', data=body, method='POST',
    headers={'Content-Type': 'application/json', 'X-Sync-Secret': secret})
try:
    with urllib.request.urlopen(req, timeout=30) as r:
        print('report:', r.status, r.read().decode()[:200])
except Exception as e:
    print('report failed:', e)
