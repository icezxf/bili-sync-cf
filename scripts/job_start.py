#!/usr/bin/env python3
"""开始一次同步任务：schedule 触发先判断 interval；否则接管 pending 任务或新建 running 记录。"""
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


def parse(v):
    try:
        return json.loads(v)
    except Exception:
        return v


def write_out(skip):
    try:
        path = os.environ.get('GITHUB_OUTPUT')
        if path:
            with open(path, 'a', encoding='utf-8') as f:
                f.write(f'skip={1 if skip else 0}\n')
    except Exception:
        pass


# 1) 面板排队任务
pending = rows(d1("SELECT id FROM sync_jobs WHERE status='pending' ORDER BY id DESC LIMIT 1"))

# 2) schedule 触发且无排队任务：按 interval 判断是否到期
if not pending and EVENT == 'schedule':
    kv = {r['key']: parse(r['value']) for r in rows(d1("SELECT key,value FROM settings WHERE key IN ('interval','last_sync_at')"))}
    try:
        interval = int(float(kv.get('interval') or 21600))
        last = float(kv.get('last_sync_at') or 0)
    except Exception:
        interval, last = 21600, 0.0
    if last and time.time() - last < interval:
        print(f'未到同步间隔（interval={interval}s，距上次 {int(time.time() - last)}s），跳过本轮')
        write_out(True)
        raise SystemExit(0)

# 3) 开始任务
if pending:
    jid = pending[0]['id']
    d1("UPDATE sync_jobs SET status='running', started_at=? WHERE id=?", (NOW, jid))
    print(f'started pending job {jid}')
else:
    old = time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(time.time() - 3 * 3600))
    d1("UPDATE sync_jobs SET status='failed', finished_at=?, error=COALESCE(error,'任务超时/未回写') "
       "WHERE status='running' AND started_at < ?", (NOW, old))
    d1("INSERT INTO sync_jobs(status,trigger,started_at) VALUES('running',?,?)", (TRIGGER, NOW))
    print(f'created job trigger={TRIGGER}')

# 4) 记录本轮开始时间（供下次 interval 判断）
d1("INSERT INTO settings(key,value,updated_at) VALUES('last_sync_at',?,?) "
   "ON CONFLICT(key) DO UPDATE SET value=excluded.value,updated_at=excluded.updated_at",
   (json.dumps(str(int(time.time()))), NOW))
write_out(False)
