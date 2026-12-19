#!/usr/bin/env python3
"""把同步结果直接回写 D1（不经过 Worker API）。"""
import json, os, urllib.request, time

result = json.load(open('sync_result.json')) if os.path.exists('sync_result.json') else {'uploaded': 0, 'failed': 0, 'error': '', 'message': '本轮无启用的源或云盘未启用', 'logs': []}
status = 'failed' if result.get('failed') else 'success'
acct = os.environ['CF_ACCOUNT_ID']; token = os.environ['CF_API_TOKEN']; dbid = os.environ['CF_D1_ID']


def d1(sql, params):
    for i in range(8):
        try:
            req = urllib.request.Request(
                f'https://api.cloudflare.com/client/v4/accounts/{acct}/d1/database/{dbid}/query',
                data=json.dumps({'sql': sql, 'params': params}).encode(),
                headers={'Authorization': f'Bearer {token}', 'Content-Type': 'application/json'}, method='POST')
            with urllib.request.urlopen(req, timeout=60) as r:
                return json.load(r)
        except Exception as e:
            print(f'retry {i+1}:', str(e)[:60]); time.sleep(5)
    return None


# 找到本轮任务
jid = None
r = d1("SELECT id FROM sync_jobs WHERE status IN ('pending','running') ORDER BY id DESC LIMIT 1", [])
try:
    jid = r['result'][0]['results'][0]['id']
except Exception:
    jid = None

# 更新任务状态
if jid is not None:
    d1("UPDATE sync_jobs SET status=?,finished_at=?,summary=?,error=? WHERE id=?",
       [status, time.strftime('%Y-%m-%d %H:%M:%S'), json.dumps(result, ensure_ascii=False), None, jid])
    try:
        d1("UPDATE download_tasks SET status='failed', error='未完成/任务结束', updated_at=? WHERE job_id=? AND status IN ('pending','running')",
           [time.strftime('%Y-%m-%d %H:%M:%S'), jid])
    except Exception:
        pass

# 写日志（关联 job_id，供任务队列按任务查看）
for line in (result.get('logs') or []):
    d1("INSERT INTO sync_logs(level,job_id,message,created_at) VALUES(?,?,?,?)",
       ['info', jid, str(line)[:2000], time.strftime('%Y-%m-%d %H:%M:%S')])
print('report done, logs:', len(result.get('logs') or []))
