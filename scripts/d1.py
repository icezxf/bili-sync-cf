#!/usr/bin/env python3
"""从 Cloudflare D1 读配置：python3 d1.py 'SELECT ...' -> JSON 数组"""
import json, os, sys, urllib.request

sql = sys.argv[1]
acct = os.environ['CF_ACCOUNT_ID']
token = os.environ['CF_API_TOKEN']
dbid = os.environ['CF_D1_ID']

req = urllib.request.Request(
    f'https://api.cloudflare.com/client/v4/accounts/{acct}/d1/database/{dbid}/query',
    data=json.dumps({'sql': sql, 'params': []}).encode(),
    headers={'Authorization': f'Bearer {token}', 'Content-Type': 'application/json'},
    method='POST',
)
with urllib.request.urlopen(req, timeout=60) as r:
    resp = json.load(r)
if not resp.get('success'):
    raise SystemExit(f'D1 query failed: {resp.get("errors")}')
results = resp['result'][0]['results'] if resp.get('result') else []
print(json.dumps(results, ensure_ascii=False))
