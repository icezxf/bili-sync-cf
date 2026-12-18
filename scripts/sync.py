#!/usr/bin/env python3
"""核心同步：从视频源下载视频+元数据 -> 上传移动云盘 -> 删本地 -> 记录映射。
视频源统一用 yt-dlp 处理（B站/YouTube/抖音/TikTok 都支持），元数据用 --write-info-json。
"""
import json, os, subprocess, shutil, hashlib, base64, urllib.request, urllib.parse, time, random, string
from pathlib import Path

SETTINGS = {r['key']: _parse(r['value']) for r in json.load(open('settings.json'))}
SOURCES = json.load(open('sources.json'))
WORKDIR = Path('/tmp/bili-sync-work')
WORKDIR.mkdir(exist_ok=True)


def _parse(v):
    try:
        return json.loads(v)
    except Exception:
        return v


def log(msg):
    print(f'[sync] {msg}', flush=True)


# ===== 移动云盘客户端（移植自实测的 d139.mjs）=====
BASE = 'https://personal-kd-njs.yun.139.com/hcy'
UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0.0.0 Safari/537.36'


def md5(s):
    return hashlib.md5(s.encode()).hexdigest()


def go_escape(s):
    return urllib.parse.quote(s, safe="~()*!.'-_").replace('!', '%21').replace('*', '%2A').replace("'", '%27').replace('(', '%28').replace(')', '%29')


def rand(n):
    return ''.join(random.choices(string.ascii_letters + string.digits, k=n))


def sign(body, ts, rnd):
    chars = ''.join(sorted(go_escape(body)))
    b64 = base64.b64encode(chars.encode()).decode()
    return md5(md5(b64) + md5(f'{ts}:{rnd}')).upper()


class Cloud139:
    def __init__(self, auth):
        self.auth = auth.replace('Basic ', '').strip()
        self.phone = base64.b64decode(self.auth).decode().split(':')[1]

    def call(self, path, body, sign_catalog='/'):
        raw = json.dumps(body, separators=(',', ':'), ensure_ascii=False)
        ts = time.strftime('%Y-%m-%d %H:%M:%S', time.gmtime(time.time() + 8 * 3600))
        rnd = rand(16)
        sb = json.dumps({'catalogID': sign_catalog, 'sortDirection': 1, 'startNumber': 1, 'endNumber': 100,
                         'filterType': 0, 'catalogSortType': 0, 'contentSortType': 0,
                         'commonAccountInfo': {'account': self.phone, 'accountType': 1}}, separators=(',', ':'))
        headers = {
            'Accept': 'application/json, text/plain, */*',
            'Authorization': f'Basic {self.auth}',
            'CMS-DEVICE': 'default', 'Content-Type': 'application/json;charset=UTF-8',
            'Inner-Hcy-Router-Https': '1', 'Caller': 'web',
            'mcloud-channel': '1000101', 'mcloud-client': '10701', 'mcloud-route': '001',
            'mcloud-version': '7.14.0', 'mcloud-sign': f'{ts},{rnd},{sign(sb, ts, rnd)}',
            'Origin': 'https://yun.139.com', 'Referer': 'https://yun.139.com/w/', 'User-Agent': UA,
            'x-DeviceInfo': '||9|7.14.0|chrome|120.0.0.0|||windows 10||zh-CN|||',
            'x-huawei-channelSrc': '10000034', 'x-inner-ntwk': '2', 'x-m4c-caller': 'PC', 'x-m4c-src': '10002',
            'x-SvcType': '1', 'x-yun-api-version': 'v1', 'x-yun-app-channel': '10000034',
            'x-yun-channel-source': '10000034',
            'x-yun-client-info': '||9|7.14.0|chrome|120.0.0.0|||windows 10||zh-CN|||dW5kZWZpbmVk||',
            'x-yun-module-type': '100', 'x-yun-svc-type': '1',
        }
        req = urllib.request.Request(BASE + path, data=raw.encode(), headers=headers, method='POST')
        with urllib.request.urlopen(req, timeout=60) as r:
            res = json.loads(r.read().decode())
        if str(res.get('code')) != '0000':
            raise RuntimeError(f'{path}: {res.get("code")} {res.get("desc")}')
        return res.get('data')

    def list_dir(self, parent='/'):
        d = self.call('/file/list', {'parentFileId': parent, 'pageInfo': {'pageCursor': '', 'pageSize': 100},
                                     'orderBy': 'updated_at', 'orderDirection': 'DESC'}, parent)
        return d.get('items', []) if d else []

    def ensure_dir(self, path):
        parent = '/'
        for part in [p for p in path.split('/') if p.strip()]:
            hit = [x for x in self.list_dir(parent) if x.get('name') == part and x.get('type') == 'folder']
            if hit:
                parent = hit[0]['fileId']
            else:
                parent = self.call('/file/create', {'parentFileId': parent, 'name': part, 'type': 'folder'}, parent)['fileId']
        return parent

    def upload(self, dir_id, file_path):
        data = Path(file_path).read_bytes()
        name = Path(file_path).name
        digest = hashlib.sha256(data).hexdigest()
        created = self.call('/file/create', {
            'parentFileId': dir_id, 'name': name, 'type': 'file', 'contentHash': digest,
            'contentHashAlgorithm': 'SHA256', 'contentType': 'application/octet-stream',
            'size': len(data), 'fileRenameMode': 'auto_rename',
            'partInfos': [{'partNumber': 1, 'partSize': len(data), 'parallelHashCtx': {'partOffset': 0}}],
        }, dir_id)
        if created.get('rapidUpload'):
            return created['fileId']
        url = (created.get('partInfos') or [{}])[0].get('uploadUrl')
        if not url:
            raise RuntimeError(f'无 uploadUrl: {name}')
        req = urllib.request.Request(url, data=data, method='PUT', headers={'Content-Type': 'application/octet-stream'})
        with urllib.request.urlopen(req, timeout=180) as r:
            if r.status // 100 != 2:
                raise RuntimeError(f'PUT 失败 {r.status}: {name}')
        self.call('/file/complete', {'fileId': created['fileId'], 'uploadId': created['uploadId'],
                                     'contentHash': digest, 'contentHashAlgorithm': 'SHA256', 'size': len(data)}, dir_id)
        return created['fileId']

    def wait_task(self, task_id):
        """等异步任务完成（实测 139 删除是异步的，父目录会短暂假非空）"""
        if not task_id:
            return
        for _ in range(20):
            time.sleep(1.5)
            try:
                st = self.call('/task/get', {'taskId': task_id}, '/')
                s = str((st or {}).get('taskInfo', {}).get('status', (st or {}).get('status', ''))).lower()
                if s in ('succeed', 'success'):
                    return
                if s in ('fail', 'failed', 'error'):
                    return
            except Exception:
                pass

    def remove(self, ids):
        """批量删除（文件/目录通用，走回收站）"""
        if not ids:
            return
        d = self.call('/recyclebin/batchTrash', {'fileIds': ids}, '/')
        self.wait_task((d or {}).get('taskId') or (d or {}).get('taskInfo', {}).get('taskId'))

    def resolve_dir_chain(self, path):
        """路径 -> [(名称, fileId), ...] 逐级链"""
        chain = []
        parent = '/'
        for part in [p for p in path.split('/') if p.strip()]:
            hit = [x for x in self.list_dir(parent) if x.get('name') == part and x.get('type') == 'folder']
            if not hit:
                return chain
            parent = hit[0]['fileId']
            chain.append((part, parent))
        return chain

    def cleanup_empty_dirs(self, path):
        """自底向上删空目录。非空时复查3次（抗异步延迟），继承 bili-sync-up 实测逻辑。"""
        chain = self.resolve_dir_chain(path)
        for name, fid in reversed(chain):
            children = self.list_dir(fid)
            for _ in range(3):
                if not children:
                    break
                time.sleep(2)  # 139 异步任务延迟，等一下再查
                children = self.list_dir(fid)
            if children:
                break  # 确认非空，停止（父目录可能还有其它视频）
            self.remove([fid])
            time.sleep(1)
            log(f'清理云盘空目录: {name}')


def d1_exec(sql, params=()):
    """回写 D1"""
    acct = os.environ['CF_ACCOUNT_ID']; token = os.environ['CF_API_TOKEN']; dbid = os.environ['CF_D1_ID']
    req = urllib.request.Request(
        f'https://api.cloudflare.com/client/v4/accounts/{acct}/d1/database/{dbid}/query',
        data=json.dumps({'sql': sql, 'params': list(params)}).encode(),
        headers={'Authorization': f'Bearer {token}', 'Content-Type': 'application/json'}, method='POST')
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.load(r)


PLATFORM_DIRS = {
    'submission': 'B站', 'favorite': 'B站', 'watch_later': 'B站', 'collection': 'B站', 'bangumi': 'B站',
    'youtube': 'YouTube', 'douyin': '抖音', 'tiktok': 'TikTok',
}


def platform_of(src):
    """按源类型或 URL 判断平台目录名"""
    t = (src.get('type') or '').lower()
    if t in PLATFORM_DIRS:
        return PLATFORM_DIRS[t]
    url = (src.get('source_id') or '').lower()
    if 'youtube.com' in url or 'youtu.be' in url:
        return 'YouTube'
    if 'douyin.com' in url:
        return '抖音'
    if 'tiktok.com' in url:
        return 'TikTok'
    return 'B站'


def main():
    auth = SETTINGS.get('mobile139_auth')
    enabled = SETTINGS.get('mobile139_enabled')
    remote_root = SETTINGS.get('mobile139_remote_root') or ''
    if not enabled or not auth:
        log('云盘未启用或未配置凭据，跳过'); return
    cloud = Cloud139(auth)
    stats = {'uploaded': 0, 'deleted': 0, 'failed': 0, 'videos': []}

    # ===== 反向同步：云盘映射里本地文件已不存在的 -> 删云盘文件 + 清映射 =====
    maps = d1_exec('SELECT id,local_path,remote_path,remote_file_id FROM cloud_files').get('result', [{}])[0].get('results', [])
    stale_ids, stale_rows, stale_dirs = [], [], set()
    for m in maps:
        if not m.get('local_path') or Path(m['local_path']).exists():
            continue
        stale_ids.append(m['remote_file_id'])
        stale_rows.append(m['id'])
        stale_dirs.add(m['remote_path'])
    if stale_ids:
        try:
            cloud.remove(stale_ids)
            time.sleep(2)
            for mid in stale_rows:
                d1_exec('DELETE FROM cloud_files WHERE id=?', (mid,))
            for d in stale_dirs:
                cloud.cleanup_empty_dirs(d)
            stats['deleted'] = len(stale_ids)
            log(f'反向同步：删除 {len(stale_ids)} 个本地已不存在的云盘文件')
        except Exception as e:
            log(f'反向同步失败: {e}')

    for src in SOURCES:
        url = src.get('source_id') or ''
        if not url:
            continue
        log(f"处理源: {src['name']} ({url})")
        out = WORKDIR / f"src_{src['id']}"
        out.mkdir(exist_ok=True)
        try:
            # yt-dlp 下载视频 + info.json（B站/YouTube/抖音/TikTok 通用）
            cmd = ['yt-dlp', '--no-playlist', '-f', 'bestvideo[ext=mp4]+bestaudio[ext=m4a]/best[ext=mp4]/best',
                   '--write-info-json', '--write-thumbnail', '--write-subs', '--write-auto-subs',
                   '--write-nfo', '--convert-nfo-and-info-json', '-o', str(out / '%(title)s.%(ext)s'), url]
            subprocess.run(cmd, check=True, timeout=1800, capture_output=True)
            # 云盘目录：优先用源单独设置的 cloud_dir，否则按平台/源名自动分（4平台分开）
            platform = platform_of(src)
            custom_dir = (src.get('cloud_dir') or '').strip()
            sub_dir = custom_dir if custom_dir else f'{platform}/{src["name"]}'
            rel_dir = '/'.join([p for p in [remote_root, sub_dir] if p])
            dir_id = cloud.ensure_dir(rel_dir)
            # 上传该源所有文件（视频 + 元数据 sidecar），传完即删
            for f in sorted(out.rglob('*')):
                if f.is_file():
                    fid = cloud.upload(dir_id, str(f))
                    d1_exec('INSERT OR REPLACE INTO cloud_files(local_path,remote_path,remote_file_id,file_name,size,created_at) VALUES(?,?,?,?,?,?)',
                            (str(f), rel_dir, fid, f.name, f.stat().st_size, time.strftime('%Y-%m-%d %H:%M:%S')))
                    stats['uploaded'] += 1
                    f.unlink()  # 传完即删，本地不留存
            # 清理视频源本地目录里的空文件夹
            for d in sorted([p for p in out.rglob('*') if p.is_dir()], key=lambda p: len(p.parts), reverse=True):
                try:
                    d.rmdir()
                except OSError:
                    pass
            # 清理云盘上该源目录下的空目录（继承 bili-sync-up 逻辑）
            cloud.cleanup_empty_dirs(rel_dir)
            stats['videos'].append(f'{platform}/{src["name"]}')
        except Exception as e:
            log(f'源 {src["name"]} 处理失败: {e}')
            stats['failed'] += 1
        finally:
            shutil.rmtree(out, ignore_errors=True)

    json.dump(stats, open('sync_result.json', 'w'), ensure_ascii=False)
    log(f'完成: {stats}')


if __name__ == '__main__':
    main()
