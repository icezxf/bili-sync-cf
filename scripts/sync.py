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


def d1_exec(sql, params=()):
    """回写 D1"""
    acct = os.environ['CF_ACCOUNT_ID']; token = os.environ['CF_API_TOKEN']; dbid = os.environ['CF_D1_ID']
    req = urllib.request.Request(
        f'https://api.cloudflare.com/client/v4/accounts/{acct}/d1/database/{dbid}/query',
        data=json.dumps({'sql': sql, 'params': list(params)}).encode(),
        headers={'Authorization': f'Bearer {token}', 'Content-Type': 'application/json'}, method='POST')
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.load(r)


def main():
    auth = SETTINGS.get('mobile139_auth')
    enabled = SETTINGS.get('mobile139_enabled')
    remote_root = SETTINGS.get('mobile139_remote_root') or ''
    if not enabled or not auth:
        log('云盘未启用或未配置凭据，跳过'); return
    cloud = Cloud139(auth)
    stats = {'downloaded': 0, 'uploaded': 0, 'failed': 0, 'videos': []}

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
                   '--write-info-json', '--write-thumbnail', '-o', str(out / '%(title)s.%(ext)s'), url]
            subprocess.run(cmd, check=True, timeout=1800, capture_output=True)
            # 上传本源所有文件
            rel_dir = '/'.join([p for p in [remote_root, src['name']] if p])
            dir_id = cloud.ensure_dir(rel_dir)
            for f in sorted(out.rglob('*')):
                if f.is_file():
                    fid = cloud.upload(dir_id, str(f))
                    d1_exec('INSERT OR REPLACE INTO cloud_files(local_path,remote_path,remote_file_id,file_name,size,created_at) VALUES(?,?,?,?,?,?)',
                            (str(f), rel_dir, fid, f.name, f.stat().st_size, time.strftime('%Y-%m-%d %H:%M:%S')))
                    stats['uploaded'] += 1
                    f.unlink()  # 传完即删
            stats['videos'].append(src['name'])
        except Exception as e:
            log(f'源 {src["name"]} 处理失败: {e}')
            stats['failed'] += 1
        finally:
            shutil.rmtree(out, ignore_errors=True)

    json.dump(stats, open('sync_result.json', 'w'), ensure_ascii=False)
    log(f'完成: {stats}')


if __name__ == '__main__':
    main()
