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
            body = ''
            try:
                body = getattr(e, 'read', lambda: b'')().decode('utf-8', 'replace')
            except Exception:
                pass
            if '7500' in body or 'daily row write limit' in body:
                print('D1 免费额度已用尽（每日写入上限），请等待 UTC 午夜重置或升级套餐；本次同步跳过。', flush=True)
                raise
            if body:
                print('d1 error body:', body[:300], flush=True)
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

# 2) schedule 触发且无排队任务：按 interval / 自适应间隔判断是否到期
kv = {}
try:
    kv = {r['key']: parse(r['value']) for r in rows(d1("SELECT key,value FROM settings WHERE key IN ('interval','last_sync_at','submission_adaptive_scan','submission_adaptive_max_hours','adaptive_next_interval')"))}
except Exception:
    kv = {}
try:
    interval = int(float(kv.get('interval') or 1200))
except Exception:
    interval = 1200
try:
    last = float(kv.get('last_sync_at') or 0)
except Exception:
    last = 0.0
try:
    adaptive = bool(kv.get('submission_adaptive_scan'))
except Exception:
    adaptive = False
try:
    adaptive_max_hours = float(kv.get('submission_adaptive_max_hours') or 24)
except Exception:
    adaptive_max_hours = 24.0
try:
    adaptive_next = int(float(kv.get('adaptive_next_interval') or 0))
except Exception:
    adaptive_next = 0
if adaptive and adaptive_next > 0:
    effective_interval = max(interval, min(int(adaptive_max_hours * 3600), adaptive_next))
else:
    effective_interval = interval
if not pending and EVENT == 'schedule':
    if last and time.time() - last < effective_interval:
        print(f'未到同步间隔（interval={effective_interval}s，距上次 {int(time.time() - last)}s），跳过本轮')
        write_out(True)
        raise SystemExit(0)

# 2.5) 自适应扫描：根据上一轮是否有新增视频，调整下一轮间隔
if adaptive and not pending:
    try:
        new_count = 1
        if last and last > 0:
            prev_str = time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(last))
            crow = rows(d1("SELECT COUNT(*) AS c FROM synced_items WHERE created_at >= ?", (prev_str,)))
            new_count = int(crow[0].get('c') or 0) if crow else 0
        cur = adaptive_next if adaptive_next > 0 else interval
        cap = max(interval, int(adaptive_max_hours * 3600))
        nxt = interval if new_count > 0 else max(interval, min(cap, cur * 2))
        d1("INSERT INTO settings(key,value,updated_at) VALUES('adaptive_next_interval',?,?) "
           "ON CONFLICT(key) DO UPDATE SET value=excluded.value,updated_at=excluded.updated_at",
           (json.dumps(str(int(nxt))), NOW))
        print(f'自适应扫描：上一轮新增 {new_count}，下一轮间隔 {nxt}s（上限 {cap}s）')
    except Exception as e:
        print(f'自适应扫描计算失败: {e}')

# 3) 开始任务
if pending:
    jid = pending[0]['id']
    d1("UPDATE sync_jobs SET status='running', started_at=? WHERE id=?", (NOW, jid))
    print(f'started pending job {jid}')
else:
    old = time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(time.time() - 3 * 3600))
    d1("UPDATE sync_jobs SET status='failed', finished_at=?, error=COALESCE(error,'任务超时/未回写') "
       "WHERE status='running' AND started_at < ?", (NOW, old))
    try:
        d1("UPDATE download_tasks SET status='failed', error='任务超时/未回写', updated_at=? "
           "WHERE status IN ('pending','running') AND job_id IN (SELECT id FROM sync_jobs WHERE status='failed')", (NOW,))
    except Exception:
        pass
    d1("INSERT INTO sync_jobs(status,trigger,started_at) VALUES('running',?,?)", (TRIGGER, NOW))
    print(f'created job trigger={TRIGGER}')

# 3.5) 初始化任务进度
try:
    jrows = rows(d1("SELECT id FROM sync_jobs WHERE status='running' ORDER BY id DESC LIMIT 1"))
    jid2 = jrows[0]['id'] if jrows else None
    if jid2 is not None:
        sc = rows(d1("SELECT COUNT(*) AS c FROM sources WHERE enabled=1"))
        cnt = int((sc[0].get('c') if sc else 0) or 0)
        d1("UPDATE sync_jobs SET progress_text=?,progress_current=0,progress_total=? WHERE id=?", ('准备执行', cnt, jid2))
except Exception as e:
    print(f'初始化任务进度失败: {e}')

# 4) 记录本轮开始时间（供下次 interval 判断）
d1("INSERT INTO settings(key,value,updated_at) VALUES('last_sync_at',?,?) "
   "ON CONFLICT(key) DO UPDATE SET value=excluded.value,updated_at=excluded.updated_at",
   (json.dumps(str(int(time.time()))), NOW))
write_out(False)
