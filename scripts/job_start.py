#!/usr/bin/env python3
"""开始一次同步任务：优先接管面板排队的 pending 任务，否则新建一条 running 记录。"""
import json, os, urllib.request, time

NOW = time.strftime('%Y-%m-%d %H:%M:%S')
EVENT = os.environ.get('EVENT_NAME', 'schedule')
TRIGGER = 'cron' if EVENT == 'schedule' else 'manual'
acct = os.environ['CF_ACCOUNT_ID']
token = os.environ['CF_API_TOKEN']
dbid = os.environ['CF_D1_ID']


def d1(sql, params=()):
    last = None
    for _ in range(8):
        try:
            req = urllib.request.Request(
                f'https://api.cloudflare.com/client/v4/accounts/{acct}/d1/database/{dbid}/query',
                data=json.dumps({'sql': sql, 'params': list(params)}).encode(),
                headers={'Authorization': f'Bearer {token}', 'Content-Type': 'application/json'}, method='POST')
            with urllib.request.urlopen(req, timeout=60) as r:
                resp = json.load(r)
            if not resp.get('success'):
                raise RuntimeError(str(resp.get('errors'))[:200])
            return resp.get('result') or [{}]
        except Exception as e:
            last = e
            time.sleep(3)
    raise last


def rows(resp):
    return (resp[0].get('results') if resp else []) or []


# 1) 接管面板排队的任务
pending = rows(d1("SELECT id FROM sync_jobs WHERE status='pending' ORDER BY id DESC LIMIT 1"))
if pending:
    jid = pending[0]['id']
    d1("UPDATE sync_jobs SET status='running', started_at=? WHERE id=?", (NOW, jid))
    print(f'started pending job {jid}')
else:
    # 2) 把超时未回写的旧 running 标为 failed（避免面板一直显示 running）
    old = time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(time.time() - 3 * 3600))
    d1("UPDATE sync_jobs SET status='failed', finished_at=?, error=COALESCE(error,'任务超时/未回写') "
       "WHERE status='running' AND started_at < ?", (NOW, old))
    # 3) 新建本轮任务
    d1("INSERT INTO sync_jobs(status,trigger,started_at) VALUES('running',?,?)", (TRIGGER, NOW))
    print(f'created job trigger={TRIGGER}')
