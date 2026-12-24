#!/usr/bin/env python3
"""把同步结果直接回写 D1（不经过 Worker API）。"""
import json, os, urllib.request, urllib.error, time
import concurrent.futures as _cf

_outcome = os.environ.get('SYNC_OUTCOME', 'success')
# sync 步骤被取消/失败时强制 failed，但保留 sync_result.json 的真实日志/错误供前端排障
if _outcome not in ('success', ''):
    try:
        _partial = json.load(open('sync_result.json')) if os.path.exists('sync_result.json') else {}
    except Exception:
        _partial = {}
    _err = str(_partial.get('error') or '') or f'sync步骤{_outcome}'
    result = {
        'uploaded': _partial.get('uploaded', 0),
        'failed': _partial.get('failed', 1) or 1,
        'error': _err,
        'message': '同步未完成',
        'logs': _partial.get('logs', []),  # 保留崩溃前已写的日志
    }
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
        except urllib.error.HTTPError as e:
            print(f'retry {i+1}:', str(e)[:60])
            if 400 <= e.code < 500:
                return None  # 4xx 是参数/语法问题，重试无意义
            time.sleep(5)
        except Exception as e:
            print(f'retry {i+1}:', str(e)[:60]); time.sleep(5)
    return None


# 并行：查本轮任务 + settings（settings 供工作流结束通知用，不依赖任务）
with _cf.ThreadPoolExecutor(max_workers=2) as _ex:
    _f_jid = _ex.submit(d1, "SELECT id FROM sync_jobs WHERE status IN ('pending','running') ORDER BY id DESC LIMIT 1", [])
    _f_set = _ex.submit(d1, "SELECT key,value FROM settings", [])
    r = _f_jid.result()
    _set_rows = _f_set.result()
jid = None
try:
    jid = r['result'][0]['results'][0]['id']
except Exception:
    jid = None

# 并行：更新任务状态 / 失败未完成任务 / 批量写日志
# 精简日志：只保留排障有用的行（失败/错误/风控/汇总/完成），避免每轮70条info全入库烧D1额度
_all_logs = result.get('logs') or []
_KW = ('失败', '错误', 'ERROR', '异常', '跳过', '风控', '完成:', '无新视频', '枚举无条目', '处理源')
_logs = []
for _ln in _all_logs:
    _s = str(_ln)
    if any(_k in _s for _k in _KW) or len(_logs) < 3:  # 保留前3条做上下文
        _logs.append(_s)
    if len(_logs) >= 40:  # 硬上限
        break
_now = time.strftime('%Y-%m-%d %H:%M:%S')
# 清理7天前的旧日志：仅超1500行时才清理，避免每轮全表扫+DELETE
try:
    _lc = d1("SELECT COUNT(*) c FROM sync_logs", [])
    _ln = int(((_lc or {}).get('result') or [{}])[0].get('results') or [{}])[0].get('c') or 0
    if _ln > 1500:
        d1("DELETE FROM sync_logs WHERE created_at < datetime('now', '-7 days')", [])
except Exception:
    pass
# download_tasks 保留最近1000条：仅超过1500条时批量清理，避免每轮都产生V行DELETE写
try:
    _cnt = d1("SELECT COUNT(*) c FROM download_tasks", [])
    _c = int(((_cnt or {}).get('result') or [{}])[0].get('results') or [{}])[0].get('c') or 0
    if _c > 1500:
        d1("DELETE FROM download_tasks WHERE id NOT IN (SELECT id FROM download_tasks ORDER BY id DESC LIMIT 1000)", [])
except Exception:
    pass
with _cf.ThreadPoolExecutor(max_workers=3) as _ex:
    _futs = []
    if jid is not None:
        _futs.append(_ex.submit(d1, "UPDATE sync_jobs SET status=?,finished_at=?,summary=?,error=? WHERE id=?",
                                [status, _now, json.dumps(result, ensure_ascii=False), None, jid]))
        _futs.append(_ex.submit(d1, "UPDATE download_tasks SET status='failed', error='未完成/任务结束', updated_at=? WHERE job_id=? AND status IN ('pending','running')",
                                [_now, jid]))
    if _logs:
        # D1 单条查询最多 100 个绑定参数 → 每批 20 条(80 参数)
        for _i in range(0, len(_logs), 20):
            _batch = _logs[_i:_i + 20]
            _vals = ','.join(['(?,?,?,?)'] * len(_batch))
            _params = []
            for line in _batch:
                _params.extend(['info', jid, str(line)[:2000], _now])
            _futs.append(_ex.submit(d1, f"INSERT INTO sync_logs(level,job_id,message,created_at) VALUES {_vals}", _params))
    for _f in _futs:
        try:
            _f.result()
        except Exception:
            pass
print('report done, logs:', len(_logs))

# ===== 失败时发送错误通知；成功时不再推送 =====
# 对齐原版：正常结束不推送，云盘有变化时由 sync 阶段的 cloud_changes 通知推送，
# 扫描完成通知由 enable_scan_notifications 开关+阈值控制。
try:
    import sys as _sys
    _sys.path.insert(0, 'scripts')
    import sync as _sync
    _rows = (_set_rows or {}).get('result', [{}])[0].get('results', [])
    _sync.SETTINGS = {x['key']: _sync._parse(x['value']) for x in _rows}
    if status == 'failed':
        _lines = [
            f"任务ID: {jid if jid is not None else '-'}",
            f"上传: {result.get('uploaded', 0)}",
            f"删除: {result.get('deleted', 0)}",
            f"失败: {result.get('failed', 0)}",
            f"日志: {len(result.get('logs') or [])} 行",
        ]
        if result.get('error'):
            _lines.append(f"错误: {str(result.get('error'))[:300]}")
        _sync.send_notification('❌ 同步失败 (Bili Sync CF)', '\n'.join(_lines), 'error')
except Exception as _e:
    print('workflow end notification failed:', _e)
