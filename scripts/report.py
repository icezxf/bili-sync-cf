#!/usr/bin/env python3
"""把同步结果直接回写 D1（不经过 Worker API）。"""
import json, os, urllib.request, time

_outcome = os.environ.get('SYNC_OUTCOME', 'success')
# sync 步骤被取消/失败时，即使有旧 sync_result.json 也强制 failed
if _outcome not in ('success', ''):
    result = {'uploaded': 0, 'failed': 1, 'error': f'sync步骤{_outcome}', 'message': '同步未完成', 'logs': []}
    status = 'failed'
else:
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

# 写日志（关联 job_id，供任务队列按任务查看）——批量一条 INSERT，避免逐条 HTTP 往返
_logs = result.get('logs') or []
if _logs:
    _now = time.strftime('%Y-%m-%d %H:%M:%S')
    _vals = ','.join(['(?,?,?,?)'] * len(_logs))
    _params = []
    for line in _logs:
        _params.extend(['info', jid, str(line)[:2000], _now])
    d1(f"INSERT INTO sync_logs(level,job_id,message,created_at) VALUES {_vals}", _params)
print('report done, logs:', len(_logs))

# ===== 工作流结束通知（无论成功/失败/无任务，都发一次）=====
try:
    import sys as _sys
    _sys.path.insert(0, 'scripts')
    import sync as _sync
    _sync.SETTINGS = {r['key']: _sync._parse(r['value']) for r in (d1("SELECT key,value FROM settings", []) or {}).get('result', [{}])[0].get('results', [])}
    _ch = str(_sync.SETTINGS.get('notify_channel') or _sync.SETTINGS.get('active_channel') or 'none').strip()
    if _ch and _ch != 'none':
        _ok = status == 'success'
        _title = ('✅ 同步完成' if _ok else '❌ 同步失败') + ' (Bili Sync CF)'
        _lines = [
            f"状态: {status}",
            f"任务ID: {jid if jid is not None else '-'}",
            f"上传: {result.get('uploaded', 0)}",
            f"删除: {result.get('deleted', 0)}",
            f"失败: {result.get('failed', 0)}",
            f"日志: {len(result.get('logs') or [])} 行",
        ]
        if result.get('error'):
            _lines.append(f"错误: {str(result.get('error'))[:300]}")
        _sync.send_notification(_title, '\n'.join(_lines), 'workflow_end')
except Exception as _e:
    print('workflow end notification failed:', _e)
