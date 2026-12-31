#!/usr/bin/env python3
"""核心同步：从视频源下载视频+元数据 -> 上传移动云盘 -> 删本地 -> 记录映射。
视频源统一用 yt-dlp 处理（B站/YouTube/抖音/TikTok 都支持），元数据用 --write-info-json。
"""
import json, os, subprocess, shutil, hashlib, base64, urllib.request, urllib.parse, time, random, string, sys
try:
    import requests
except Exception:
    requests = None
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))  # 保证 danmaku.py 可导入

# 让 yt-dlp --downloader aria2c 命中 scripts/bin/aria2c（并发 Range 下载 shim）
_SHIM_DIR = Path(__file__).resolve().parent / 'bin'
if (_SHIM_DIR / 'aria2c').exists():
    os.environ['PATH'] = str(_SHIM_DIR) + os.pathsep + os.environ.get('PATH', '')

WORKDIR = Path('/tmp/bili-sync-work')
WORKDIR.mkdir(exist_ok=True)


def _parse(v):
    try:
        return json.loads(v)
    except Exception:
        return v


SETTINGS = {r['key']: _parse(r['value']) for r in json.load(open('settings.json'))}
SOURCES = json.load(open('sources.json'))

LOG_LINES = []
_DELETED_THIS_RUN = {}  # 本轮 scan_source_deleted 已删除的 bvid，按 source_id 隔离防止多源并发误排除
_SYNC_WRITE_FAILURES = [0]  # D1 写回失败计数，供 report 判定任务成败
_SYNC_ITEMS_COLS_READY = False
_AUTO_SUBSCRIBE_COL_READY = False

class _BiliRateLimiter:
    """对齐原版 BiliClient RateLimiter：默认每 250ms 最多 4 次请求（config/item.rs:203）。
    线程安全，供所有 _bili_http_get 调用共享，避免并发源/元数据枚举瞬间打爆 B站触发 412。
    """
    def __init__(self, limit, duration_ms):
        self.limit = max(1, int(limit))
        self.duration = max(1, int(duration_ms)) / 1000.0
        self._ts = []
        self._lock = __import__('threading').Lock()

    def acquire(self):
        while True:
            with self._lock:
                now = time.monotonic()
                self._ts = [t for t in self._ts if now - t < self.duration]
                if len(self._ts) < self.limit:
                    self._ts.append(now)
                    return
                wait = self.duration - (now - self._ts[0])
            time.sleep(max(0.001, wait))


def _make_bili_limiter():
    try:
        rl = str(SETTINGS.get('rate_limit') or '').strip()
        rd = str(SETTINGS.get('rate_duration') or '').strip()
        if rl.isdigit() and rd.isdigit() and int(rl) > 0 and int(rd) > 0:
            return _BiliRateLimiter(int(rl), int(rd))
    except Exception:
        pass
    return _BiliRateLimiter(4, 250)  # 原版默认


_BILI_LIMITER = _make_bili_limiter()


def log(msg):
    line = str(msg)
    LOG_LINES.append(line)
    print(f'[sync] {line}', flush=True)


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


def _note_upload_bytes(nbytes):
    """记录已上传字节；只有持续 <20KB/s 超过 20 分钟（真卡死）才标记 slow_abort。
    50~90KB/s 属于慢但可用，允许继续传完，避免误伤正常上传。"""
    try:
        if Cloud139._up_t0 is None:
            Cloud139._up_t0 = time.time()
        Cloud139._up_bytes += int(nbytes or 0)
        _el = time.time() - Cloud139._up_t0
        if _el >= 1200 and Cloud139._up_bytes >= 4 * 1024 * 1024:
            if Cloud139._up_bytes / _el < 20 * 1024:
                if not Cloud139._slow_abort:
                    log(f'上传几乎停滞({Cloud139._up_bytes / _el / 1024:.0f}KB/s)，放弃剩余分片等下轮')
                Cloud139._slow_abort = True
    except Exception:
        pass


def _relay_url(base, kind, **params):
    """构造中转 URL。CF Worker 用 /api/cloud/relay-*，EdgeOne 用 /relay139?api= 或 ?url=。"""
    import urllib.parse as _up
    base = str(base or '').strip().rstrip('/')
    provider = str(SETTINGS.get('relay_provider') or 'cf').lower()
    if provider == 'edgeone':
        # EdgeOne: /relay139?url=<预签名>&token=  (PUT) 或 ?api=<path>&token= (POST)
        target = '/relay139'
        if kind == 'api' and 'path' in params:
            params = dict(params)
            params['api'] = params.pop('path')
    else:
        target = '/api/cloud/relay-put' if kind == 'put' else '/api/cloud/relay-api'
    q = '&'.join(f'{k}={_up.quote(str(v), safe="")}' for k, v in params.items())
    return base + target + ('?' + q if q else '')


class Cloud139:
    _relay_only = False  # 本进程内一旦直连不可用就只用 Worker 中转，避免每片等 300s 超时
    _slow_abort = False  # 仅当上传几乎停滞(<20KB/s持续20分钟)才放弃剩余分片
    _up_bytes = 0
    _up_t0 = None

    def __init__(self, auth, proxy=None):
        self.auth = auth.replace('Basic ', '').strip()
        self.phone = base64.b64decode(self.auth).decode().split(':')[1]
        # 不使用任何代理（139 全部走 CF Worker 中转）
        self.proxies = None
        self.sess = None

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
        # 139 API 优先走 CF Worker 中转（CF 网络直连139，不走 socks5）
        _relay = str(SETTINGS.get('worker_url') or '').strip().rstrip('/')
        _pwd = str(SETTINGS.get('admin_password') or 'admin123').strip()
        if _relay and SETTINGS.get('cloud_upload_relay', True):
            try:
                import urllib.parse as _up
                _target = _relay_url(_relay, 'api', path=path, token=_pwd)
                rr = requests.post(_target, data=raw.encode(), headers=headers, timeout=90)
                rr.raise_for_status()
                res = rr.json()
                return res.get('data') if str(res.get('code')) == '0000' else self._check_code(path, res)
            except Exception as _re:
                log(f'139 API中转失败({path}), 回退直连: {_re}')
        if self.sess is not None:
            r = self.sess.post(BASE + path, data=raw.encode(), headers=headers, proxies=self.proxies, timeout=90)
            r.raise_for_status()
            res = r.json()
        else:
            req = urllib.request.Request(BASE + path, data=raw.encode(), headers=headers, method='POST')
            with urllib.request.urlopen(req, timeout=60) as r:
                res = json.loads(r.read().decode())
        return self._check_code(path, res)
    @staticmethod
    def _check_code(path, res):
        if str(res.get('code')) != '0000':
            raise RuntimeError(f'{path}: {res.get("code")} {res.get("desc")}')
        return res.get('data')

    def direct_url(self, file_id):
        d = self.call('/file/getDownloadUrl', {'fileId': str(file_id)}, '/')
        return (d or {}).get('cdnUrl') or (d or {}).get('url') or (d or {}).get('downloadUrl') or ''

    def download_file(self, file_id, dest_path, timeout=300):
        url = self.direct_url(file_id)
        if not url:
            raise RuntimeError(f'无下载直链 {file_id}')
        dest = Path(dest_path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        last = None
        for _attempt in range(1, 4):
            try:
                if requests is not None:
                    with requests.get(url, stream=True, proxies=self.proxies, timeout=timeout) as r:
                        r.raise_for_status()
                        with open(dest, 'wb') as f:
                            for _chunk in r.iter_content(1024 * 1024):
                                if _chunk:
                                    f.write(_chunk)
                    return dest
                with urllib.request.urlopen(url, timeout=timeout) as r, open(dest, 'wb') as f:
                    shutil.copyfileobj(r, f)
                return dest
            except Exception as e:
                last = e
                time.sleep(3)
                try:
                    dest.unlink()
                except Exception:
                    pass
        raise RuntimeError(f'下载失败 {file_id}: {last}')

    def list_dir(self, parent='/'):
        # 139 list 分页：单页100，按 cursor 翻完，避免目录>100项时 ensure_dir 找不到已有目录而重复创建
        items = []
        cursor = ''
        for _pg in range(50):  # 最多5000项，防止异常无限翻页
            d = self.call('/file/list', {'parentFileId': parent, 'pageInfo': {'pageCursor': cursor, 'pageSize': 100},
                                         'orderBy': 'updated_at', 'orderDirection': 'DESC'}, parent)
            if not d:
                break
            items.extend(d.get('items', []) or [])
            if not d.get('hasMore'):
                break
            cursor = d.get('nextCursor') or d.get('pageCursor') or ''
            if not cursor:
                break
        return items

    def ensure_dir(self, path):
        # 139 的 /file/create 无幂等：并发创建同名目录会自动加时间戳后缀(auto_rename)，
        # 导致文件分散到两个目录、D1 映射路径错配。类级共享锁 + 共享别名表保证跨源并发也互斥。
        import threading as _th_e
        cls = type(self)
        if not hasattr(cls, '_dir_lock'):
            cls._dir_lock = _th_e.Lock()
            cls._dir_alias = {}
        with cls._dir_lock:
            parent = '/'
            cur = ''
            for part in [p for p in path.split('/') if p.strip()]:
                cur = (cur + '/' + part).strip('/')
                items = self.list_dir(parent)
                hit = [x for x in items if x.get('name') == part and x.get('type') == 'folder']
                if hit:
                    parent = hit[0]['fileId']
                else:
                    res = self.call('/file/create', {'parentFileId': parent, 'name': part, 'type': 'folder'}, parent)
                    fid = res.get('fileId')
                    # 核查实际创建的目录名：若被139自动改名，记录别名供 real_path 使用
                    try:
                        after = self.list_dir(parent)
                        created = [x for x in after if x.get('fileId') == fid]
                        if created and created[0].get('name') != part:
                            actual = created[0]['name']
                            self._dir_alias[cur] = actual
                            log(f'139目录自动改名: {cur} -> {actual}（请检查是否有并发创建）')
                    except Exception:
                        pass
                    parent = fid
            return parent

    def real_path(self, path):
        """把期望路径按 139 auto_rename 的别名还原为真实路径。"""
        alias = getattr(type(self), '_dir_alias', {})
        p = str(path or '').strip('/')
        if p in alias:
            return p.rsplit('/', 1)[0] + '/' + alias[p] if '/' in p else alias[p]
        # 逐段替换
        parts = p.split('/')
        for i in range(1, len(parts) + 1):
            sub = '/'.join(parts[:i])
            if sub in alias:
                parts[i - 1] = alias[sub]
                for j in range(i, len(parts)):
                    sub2 = '/'.join(parts[:j + 1])
                    if sub2 in alias:
                        parts[j] = alias[sub2]
        return '/'.join(parts)

    def upload(self, dir_id, file_path):
        """上传文件：5MB 分片（对齐 bili-sync-up 分片协议；分片更小适配慢网络），
        并发 4 线程上传分片、单片失败重试，整体失败重建会话重试3次。"""
        import concurrent.futures
        import mmap as _mmap
        name = Path(file_path).name
        size = Path(file_path).stat().st_size
        # 流式计算 SHA256（避免大文件全量入内存）
        _h = hashlib.sha256()
        with open(file_path, 'rb') as _fh:
            for _chunk in iter(lambda: _fh.read(4 * 1024 * 1024), b''):
                _h.update(_chunk)
        digest = _h.hexdigest()
        # 用 mmap 按需读取分片（1GB+ 文件不会 OOM）
        _data_fh = open(file_path, 'rb')
        data = _mmap.mmap(_data_fh.fileno(), 0, access=_mmap.ACCESS_READ)
        # 5MB 分片：之前实测适配 Actions 慢网络（commit be4f948）
        # 大文件超过 100 片时自动增大分片，避免单片过多
        part_size = 5 * 1024 * 1024
        if size > part_size * 100:
            part_size = (size + 99) // 100
        parts = []
        off = 0
        while True:
            ps = min(part_size, size - off)
            parts.append({'partNumber': len(parts) + 1, 'partSize': ps, 'parallelHashCtx': {'partOffset': off}})
            off += ps
            if off >= size:
                break
        if not parts:
            parts = [{'partNumber': 1, 'partSize': 0, 'parallelHashCtx': {'partOffset': 0}}]

        # 复用 HTTP 连接：所有分片传给同一个 Worker，keep-alive 省去每片 TLS 握手
        _session = requests.Session() if requests is not None else None

        def put_part(url, chunk, idx, timeout=None):
            if requests is None:
                raise RuntimeError('requests 未安装')
            if timeout is None:
                # 按 20KB/s 最慢链路估算，最低 300s，封顶 900s
                timeout = min(900, max(300, int(len(chunk) / 1024 / 20)))
            _relay = str(SETTINGS.get('worker_url') or '').strip().rstrip('/')
            _pwd = str(SETTINGS.get('admin_password') or 'admin123').strip()
            # 单片内部重试 3 次（只重传这一片，不重建整个 upload 会话）
            # 直连优先(实测 5-6MB/s)，失败才回退 CF 中转兜底。
            # 一旦直连超时，本进程后续分片直接走中转，避免每片都白等 300s 超时。
            last = None
            _first_direct = not Cloud139._relay_only
            for _patt in range(1, 4):
                if not Cloud139._relay_only:
                    try:
                        r = _session.put(url, data=chunk, headers={
                            'Content-Type': 'application/octet-stream', 'Content-Length': str(len(chunk))},
                            timeout=timeout)
                        if r.status_code // 100 == 2:
                            _note_upload_bytes(len(chunk))
                            return
                        last = RuntimeError(f'直连 PUT 失败 {r.status_code} {r.text[:100]}')
                        if r.status_code == 403:
                            Cloud139._relay_only = True
                    except Exception as _e:
                        last = _e
                        Cloud139._relay_only = True
                # 直连失败 → 回退 Worker 中转
                if _relay:
                    try:
                        # CF Worker relay-put 要求 mode=139 才放行非 cmecloud 的预签名URL；
                        # 缺此参数会 400 'target host not allowed' 导致中转兜底失效。
                        _put_params = {'url': url, 'token': _pwd}
                        if str(SETTINGS.get('relay_provider') or 'cf').lower() != 'edgeone':
                            _put_params['mode'] = '139'
                        _target = _relay_url(_relay, 'put', **_put_params)
                        r = _session.put(_target, data=chunk, headers={'Content-Type': 'application/octet-stream'}, timeout=timeout)
                        _rj = r.json()
                        if r.status_code // 100 == 2 and _rj.get('success'):
                            _note_upload_bytes(len(chunk))
                            if _first_direct:
                                log(f'直连失败，本次转录改走中转(片{idx+1}): {str(last)[:60]}')
                            return
                    except Exception as _re:
                        pass
                if _patt < 3:
                    time.sleep(2 * _patt)
            raise last or RuntimeError(f'PUT 失败(片{idx+1})')

        last_err = None
        _max_attempts = 2 if size > 500 * 1024 * 1024 else 3  # 超大文件减少重建会话轮数
        for attempt in range(1, _max_attempts + 1):
            try:
                if Cloud139._slow_abort:
                    raise RuntimeError('上传几乎停滞(<20KB/s持续20分钟)，跳过剩余分片等待下轮')
                created = self.call('/file/create', {
                    'parentFileId': dir_id, 'name': name, 'type': 'file', 'contentHash': digest,
                    'contentHashAlgorithm': 'SHA256', 'contentType': 'application/octet-stream',
                    'size': size, 'fileRenameMode': 'auto_rename',
                    'partInfos': parts[:100],
                }, dir_id)
                if created.get('rapidUpload'):
                    try: data.close(); _data_fh.close()
                    except Exception: pass
                    try:
                        if _session: _session.close()
                    except Exception: pass
                    return created['fileId']
                upload_id = created.get('uploadId') or ''
                part_infos = created.get('partInfos') or []
                if not part_infos:
                    if created.get('fileId'):
                        print(f'[sync] 云盘已存在同文件，跳过: {name}', flush=True)
                        try: data.close(); _data_fh.close()
                        except Exception: pass
                        try:
                            if _session: _session.close()
                        except Exception: pass
                        return created['fileId']
                    raise RuntimeError(f'无 partInfos/uploadUrl: {name}')
                print(f'[sync] 上传中: {name} ({size/1048576:.1f}MB, {len(part_infos)}片, 第{attempt}次)', flush=True)
                t0 = time.time()
                # 分片并发上传（默认4，可通过 upload_concurrent_parts 调整）
                # 默认串行（上次成功运行即串行）；并发为可选优化，遇到问题可保持默认
                try:
                    _upc = 1  # 139 分片必须顺序上传，并发会 InvalidPartOrder
                except Exception:
                    _upc = 1
                from concurrent.futures import ThreadPoolExecutor as _UPE
                def _do_part(i_pi):
                    i, pi = i_pi
                    if Cloud139._slow_abort:
                        raise RuntimeError('上传几乎停滞，跳过剩余分片')
                    url = pi.get('uploadUrl') or ''
                    if not url:
                        raise RuntimeError(f'分片 {i+1} 无 uploadUrl: {name}')
                    part = parts[i] if i < len(parts) else parts[-1]
                    po = part['parallelHashCtx']['partOffset']
                    chunk = data[po:po + part['partSize']]
                    pt0 = time.time()
                    put_part(url, chunk, i)
                    pdt = max(0.001, time.time() - pt0)
                    print(f'[sync] 片{i+1}/{len(part_infos)} ok {len(chunk)/1048576:.1f}MB {pdt:.1f}s ({len(chunk)/1024/pdt:.0f}KB/s)', flush=True)
                    return i
                with _UPE(max_workers=_upc) as _ex:
                    list(_ex.map(_do_part, enumerate(part_infos)))
                dt = time.time() - t0
                print(f'[sync] {name} {len(part_infos)}片全部上传完成 {dt:.1f}s ({size/1024/max(dt,0.001):.0f}KB/s)', flush=True)
                try:
                    log(f'云盘上传完成: {name} {size/1048576:.1f}MB 耗时{dt:.1f}s ({size/1024/max(dt,0.001):.0f}KB/s) 分片并发{_upc}')
                except Exception:
                    pass
                self.call('/file/complete', {'fileId': created['fileId'], 'uploadId': upload_id,
                                             'contentHash': digest, 'contentHashAlgorithm': 'SHA256', 'size': size}, dir_id)
                try: data.close(); _data_fh.close()
                except Exception: pass
                try:
                    if _session: _session.close()
                except Exception: pass
                return created['fileId']
            except Exception as e:
                last_err = e
                print(f'[sync] 上传失败(第{attempt}次): {name} - {e}', flush=True)
                time.sleep(3)
        try: data.close(); _data_fh.close()
        except Exception: pass
        try:
            if _session: _session.close()
        except Exception: pass
        raise last_err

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


def _cloud_dir_id(cloud, path, cache=None):
    """解析云盘目录路径 -> fileId（逐级 list_dir，可传 cache 复用同层结果）。"""
    parts = [x for x in str(path or '').split('/') if x.strip()]
    parent = '/'
    for part in parts:
        key = (parent, part)
        if cache is not None and key in cache:
            parent = cache[key]
        else:
            found = None
            try:
                for x in cloud.list_dir(parent):
                    if x.get('name') == part and x.get('type') == 'folder':
                        found = x.get('fileId')
                        break
            except Exception:
                found = None
            if cache is not None:
                cache[key] = found
            parent = found
        if not parent:
            return None
    return parent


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
    'youtube': 'YouTube', 'douyin': '抖音', 'tiktok': 'TikTok', 'manga': 'B站漫画', 'pugv': 'B站课程',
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


def load_archive_from_d1(src_id):
    """从 D1 读取该源已同步的视频，生成 yt-dlp archive 文件（行格式: extractor id）。"""
    rows = d1_exec('SELECT item_key,title FROM synced_items WHERE source_id=?', (src_id,)).get('result', [{}])[0].get('results', [])
    p = WORKDIR / f'archive_{src_id}.txt'
    lines = []
    for r in rows:
        key = (r.get('item_key') or '').strip()
        if key:
            lines.append(key.split('\t')[0].strip())  # 兼容旧格式 key\ttitle
    p.write_text('\n'.join(lines) + ('\n' if lines else ''), encoding='utf-8')
    return p


_JOB_ID_CACHE = {'done': False, 'id': None}
_DOWNLOAD_TASKS_TABLE_READY = False


def _current_job_id():
    if _JOB_ID_CACHE.get('id') is not None:
        return _JOB_ID_CACHE.get('id')
    # 不永久缓存 None：首次调用可能因job_start与sync的竞态拿不到running job，
    # 之后应重试，否则 job_id=NULL 导致所有任务UPDATE落空。
    try:
        rows = (d1_exec("SELECT id FROM sync_jobs WHERE status='running' ORDER BY id DESC LIMIT 1").get('result') or [{}])[0].get('results') or []
        if rows:
            _JOB_ID_CACHE['id'] = rows[0].get('id')
    except Exception:
        pass
    return _JOB_ID_CACHE.get('id')


def record_download_tasks(src, archive_titles, archive_path, failed_vids):
    """把本轮下载的视频逐条写入 download_tasks（供队列页查看成功/失败）。"""
    global _DOWNLOAD_TASKS_TABLE_READY
    if not archive_titles:
        return
    if not _DOWNLOAD_TASKS_TABLE_READY:
        try:
            d1_exec("CREATE TABLE IF NOT EXISTS download_tasks (id INTEGER PRIMARY KEY AUTOINCREMENT, job_id INTEGER, source_id INTEGER, source_name TEXT, bvid TEXT, title TEXT, status TEXT, error TEXT, created_at TEXT, updated_at TEXT)")
            _DOWNLOAD_TASKS_TABLE_READY = True
        except Exception:
            pass
    saved_ids = set()
    try:
        if Path(archive_path).exists():
            for ln in Path(archive_path).read_text(encoding='utf-8').splitlines():
                toks = ln.strip().split()
                if toks:
                    saved_ids.add(toks[-1])
    except Exception:
        pass
    job_id = _current_job_id()
    now_s = time.strftime('%Y-%m-%d %H:%M:%S')
    for vid, title in archive_titles.items():
        failed = vid in failed_vids
        if not failed and vid not in saved_ids:
            continue
        try:
            d1_exec(
                'INSERT INTO download_tasks(job_id,source_id,source_name,bvid,title,status,error,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?)',
                (job_id, src.get('id'), src.get('name') or '', str(vid), str(title or ''),
                 'failed' if failed else 'success', '上传失败' if failed else '', now_s, now_s))
        except Exception as e:
            log(f'记录下载任务失败 {vid}: {e}')
            break


_PENDING_FILES_TABLE_READY = False


def _queue_failed_file(fpath, target_dir, fname, video_key, src):
    """把最终失败的附属文件内容写入 pending_file_uploads（base64），供下次直接重传。"""
    global _PENDING_FILES_TABLE_READY
    try:
        data = Path(fpath).read_bytes()
    except Exception:
        return False
    b64 = base64.b64encode(data).decode()
    if not _PENDING_FILES_TABLE_READY:
        try:
            d1_exec("CREATE TABLE IF NOT EXISTS pending_file_uploads (id INTEGER PRIMARY KEY AUTOINCREMENT, source_id INTEGER, remote_path TEXT, file_name TEXT, video_key TEXT, content_b64 TEXT, size INTEGER, created_at TEXT)")
            d1_exec("CREATE TABLE IF NOT EXISTS pending_file_chunks (id INTEGER PRIMARY KEY AUTOINCREMENT, upload_key TEXT NOT NULL, chunk_index INTEGER NOT NULL, content_b64 TEXT NOT NULL, created_at TEXT)")
            _PENDING_FILES_TABLE_READY = True
        except Exception:
            return False
    content_val = b64
    upload_key = None
    if len(b64) > 700000:
        import uuid as _uuid
        upload_key = _uuid.uuid4().hex
        _chunks = [b64[i:i + 500000] for i in range(0, len(b64), 500000)]
        _ok = True
        _now = time.strftime('%Y-%m-%d %H:%M:%S')
        for _ci, _ch in enumerate(_chunks):
            try:
                d1_exec('INSERT INTO pending_file_chunks(upload_key,chunk_index,content_b64,created_at) VALUES(?,?,?,?)',
                        (upload_key, _ci, _ch, _now))
            except Exception as _ce:
                log(f'大文件分块入队失败 {fname} 块{_ci}: {_ce}')
                _ok = False
                try:
                    d1_exec('DELETE FROM pending_file_chunks WHERE upload_key=?', (upload_key,))
                except Exception:
                    pass
                break
        if not _ok:
            return False
        content_val = 'CHUNKED:' + upload_key
    try:
        d1_exec('INSERT INTO pending_file_uploads(source_id,remote_path,file_name,video_key,content_b64,size,created_at) VALUES(?,?,?,?,?,?,?)',
                (src.get('id'), target_dir, fname, video_key, content_val, len(data), time.strftime('%Y-%m-%d %H:%M:%S')))
        return True
    except Exception as e:
        log(f'写入待上传文件队列失败 {fname}: {e}')
        if upload_key:
            try:
                d1_exec('DELETE FROM pending_file_chunks WHERE upload_key=?', (upload_key,))
            except Exception:
                pass
        return False


def process_pending_file_uploads(cloud):
    """重传上次失败的附属文件（不重下视频）。"""
    try:
        d1_exec("CREATE TABLE IF NOT EXISTS pending_file_uploads (id INTEGER PRIMARY KEY AUTOINCREMENT, source_id INTEGER, remote_path TEXT, file_name TEXT, video_key TEXT, content_b64 TEXT, size INTEGER, created_at TEXT)")
        d1_exec("CREATE TABLE IF NOT EXISTS pending_file_chunks (id INTEGER PRIMARY KEY AUTOINCREMENT, upload_key TEXT NOT NULL, chunk_index INTEGER NOT NULL, content_b64 TEXT NOT NULL, created_at TEXT)")
        rows = (d1_exec('SELECT * FROM pending_file_uploads ORDER BY id').get('result') or [{}])[0].get('results') or []
    except Exception as e:
        log(f'读取待上传文件队列失败: {e}')
        return 0
    if not rows:
        return 0
    tmpdir = WORKDIR / 'pending_files_reupload'
    tmpdir.mkdir(parents=True, exist_ok=True)
    total = 0
    for r in rows:
        try:
            sid = r.get('source_id')
            if sid is not None:
                chk = (d1_exec('SELECT id FROM sources WHERE id=?', (sid,)).get('result') or [{}])[0].get('results') or []
                if not chk:
                    d1_exec('DELETE FROM pending_file_uploads WHERE id=?', (r.get('id'),))
                    continue
            target = str(r.get('remote_path') or '').strip()
            fname = str(r.get('file_name') or '').strip()
            if not target or not fname:
                d1_exec('DELETE FROM pending_file_uploads WHERE id=?', (r.get('id'),))
                continue
            # 新鲜度校验：若本轮已成功上传同名文件(cloud_files 的 created_at 比 pending 新)，
            # 说明云盘上已是新内容，丢弃旧的 pending 内容，避免用上轮旧文件覆盖。
            try:
                _fresh = (d1_exec('SELECT created_at FROM cloud_files WHERE remote_path=? AND file_name=? ORDER BY created_at DESC LIMIT 1',
                                  (target, fname)).get('result') or [{}])[0].get('results') or []
                if _fresh and str(_fresh[0].get('created_at') or '') > str(r.get('created_at') or ''):
                    d1_exec('DELETE FROM pending_file_uploads WHERE id=?', (r.get('id'),))
                    continue
            except Exception:
                pass
            _b64field = str(r.get('content_b64') or '')
            _chunk_key = None
            if _b64field.startswith('CHUNKED:'):
                _chunk_key = _b64field[8:]
                _crows = (d1_exec('SELECT chunk_index,content_b64 FROM pending_file_chunks WHERE upload_key=? ORDER BY chunk_index', (_chunk_key,)).get('result') or [{}])[0].get('results') or []
                _b64field = ''.join(str(_c.get('content_b64') or '') for _c in _crows)
            data = base64.b64decode(_b64field)
            tmp = tmpdir / fname
            tmp.write_bytes(data)
            try:
                oldmaps = (d1_exec('SELECT id,remote_file_id FROM cloud_files WHERE remote_path=? AND file_name=? AND (video_key IS NULL OR video_key=?)',
                                    (target, fname, r.get('video_key'))).get('result') or [{}])[0].get('results') or []
                for om in oldmaps:
                    if om.get('remote_file_id'):
                        try:
                            cloud.remove([str(om.get('remote_file_id'))])
                        except Exception:
                            pass
                    try:
                        d1_exec('DELETE FROM cloud_files WHERE id=?', (om.get('id'),))
                    except Exception:
                        pass
            except Exception:
                pass
            did = cloud.ensure_dir(target)
            fid = cloud.upload(did, str(tmp))
            d1_exec('INSERT OR REPLACE INTO cloud_files(local_path,remote_path,remote_file_id,file_name,size,created_at,video_key,source_id) VALUES(?,?,?,?,?,?,?,?)',
                    (str(tmp), cloud.real_path(target), fid, fname, len(data), time.strftime('%Y-%m-%d %H:%M:%S'), r.get('video_key'), sid))
            try:
                d1_exec('UPDATE danmaku_refresh SET remote_file_id=? WHERE item_key=?', (fid, target + '/' + fname))
            except Exception:
                pass
            d1_exec('DELETE FROM pending_file_uploads WHERE id=?', (r.get('id'),))
            if _chunk_key:
                try:
                    d1_exec('DELETE FROM pending_file_chunks WHERE upload_key=?', (_chunk_key,))
                except Exception:
                    pass
            total += 1
            log(f'待上传文件重传成功: {target}/{fname}')
        except Exception as e:
            log(f'待上传文件重传失败 {r.get("remote_path")}/{r.get("file_name")}: {e}')
        finally:
            try:
                if (tmpdir / str(r.get('file_name') or '')).exists():
                    (tmpdir / str(r.get('file_name') or '')).unlink()
            except Exception:
                pass
    return total


_D1_INDEXES_READY = False

def _ensure_d1_indexes():
    """一次性补关键索引（兼容旧D1库）：消除 cloud_files/download_tasks 的全表扫描。"""
    global _D1_INDEXES_READY
    if _D1_INDEXES_READY:
        return
    _D1_INDEXES_READY = True
    _ddls = [
        "CREATE INDEX IF NOT EXISTS idx_files_path_name ON cloud_files(remote_path,file_name)",
        "CREATE INDEX IF NOT EXISTS idx_files_video_key ON cloud_files(video_key)",
        "CREATE INDEX IF NOT EXISTS idx_tasks_job_src_bvid ON download_tasks(job_id,source_id,bvid)",
        "CREATE INDEX IF NOT EXISTS idx_danmaku_source ON danmaku_refresh(source_id)",
    ]
    for _sql in _ddls:
        try:
            d1_exec(_sql)
        except Exception:
            pass


_PROGRESS_LAST = {'text': None, 'cur': None, 'tot': None}

def _set_job_progress(text=None, current=None, total=None):
    try:
        jid = _current_job_id()
        if not jid:
            return
        if text is None:
            text = ''
        # 相同进度不重复写 D1（省每轮多次 UPDATE 同一行）
        _cur = int(current or 0) if current is not None else None
        _tot = int(total or 0) if total is not None else None
        if (text, _cur, _tot) == (_PROGRESS_LAST['text'], _PROGRESS_LAST['cur'], _PROGRESS_LAST['tot']):
            return
        _PROGRESS_LAST['text'], _PROGRESS_LAST['cur'], _PROGRESS_LAST['tot'] = text, _cur, _tot
        if current is None and total is None:
            d1_exec('UPDATE sync_jobs SET progress_text=? WHERE id=?', (str(text), jid))
        else:
            d1_exec('UPDATE sync_jobs SET progress_text=?, progress_current=?, progress_total=? WHERE id=?',
                    (str(text), int(current or 0), int(total or 0), jid))
    except Exception:
        pass


def create_pending_download_tasks(src, archive_titles, archive_path):
    """为即将上传的新视频创建 pending 下载任务，返回 bvid 集合。"""
    global _DOWNLOAD_TASKS_TABLE_READY
    if not archive_titles:
        return set()
    if not _DOWNLOAD_TASKS_TABLE_READY:
        try:
            d1_exec("CREATE TABLE IF NOT EXISTS download_tasks (id INTEGER PRIMARY KEY AUTOINCREMENT, job_id INTEGER, source_id INTEGER, source_name TEXT, bvid TEXT, title TEXT, status TEXT, error TEXT, created_at TEXT, updated_at TEXT)")
            _DOWNLOAD_TASKS_TABLE_READY = True
        except Exception:
            return set()
    saved_ids = set()
    try:
        if Path(archive_path).exists():
            for ln in Path(archive_path).read_text(encoding='utf-8').splitlines():
                toks = ln.strip().split()
                if toks:
                    saved_ids.add(toks[-1])
    except Exception:
        pass
    job_id = _current_job_id()
    now_s = time.strftime('%Y-%m-%d %H:%M:%S')
    vids = set()
    # 批量 INSERT：每任务9个参数，每批10条
    _tbatch = []
    for vid, title in archive_titles.items():
        if vid not in saved_ids:
            continue
        # 直接写 running：省去每视频一次 mark_task_running UPDATE，且取消逻辑仍可读 running 状态
        _tbatch.append((job_id, src.get('id'), src.get('name') or '', str(vid), str(title or ''),
                        'running', '', now_s, now_s))
        vids.add(vid)
    for _i in range(0, len(_tbatch), 10):
        _chunk = _tbatch[_i:_i + 10]
        try:
            vals = ','.join(['(?,?,?,?,?,?,?,?,?)'] * len(_chunk))
            params = [x for row in _chunk for x in row]
            d1_exec('INSERT INTO download_tasks(job_id,source_id,source_name,bvid,title,status,error,created_at,updated_at) VALUES ' + vals, params)
        except Exception as e:
            log(f'批量创建下载任务失败: {e}')
    return vids


def mark_task_running(src, bvid):
    # 已在 create_pending_download_tasks 直接写 running，无需再写一次（省 D1 行写入）
    return


def task_status_for(src, bvid):
    try:
        _job = _current_job_id()
        rows = (d1_exec('SELECT status FROM download_tasks WHERE job_id=? AND source_id=? AND bvid=? ORDER BY id DESC LIMIT 1',
                        (_job, src.get('id'), str(bvid))).get('result') or [{}])[0].get('results') or []
        return str(rows[0].get('status') or '') if rows else ''
    except Exception:
        return ''


def finish_download_tasks(src, vids, failed_vids, cancelled_vids):
    if not vids:
        return
    _job = _current_job_id()
    now_s = time.strftime('%Y-%m-%d %H:%M:%S')
    # failed/cancelled 里的 key 可能带 _pN（来自info.json id），vids 是纯BV，需归一化
    import re as _re_fin
    def _nz(v):
        m = _re_fin.match(r'^(BV[0-9A-Za-z]{10})_p\d+$', str(v or ''))
        return m.group(1) if m else str(v or '')
    _failed_n = {_nz(x) for x in (failed_vids or [])}
    _cancel_n = {_nz(x) for x in (cancelled_vids or [])}
    ok_vids = [str(v) for v in vids if v not in _cancel_n and v not in _failed_n]
    bad_vids = [str(v) for v in vids if v not in _cancel_n and v in _failed_n]
    # 批量 UPDATE：每批50个bvid，行数不变但HTTP请求从 V 次降到 1~2 次
    def _batch_update(group, status, errmsg):
        for _i in range(0, len(group), 50):
            _chunk = group[_i:_i + 50]
            ph = ','.join(['?'] * len(_chunk))
            sql = (f"UPDATE download_tasks SET status=?, error=?, updated_at=? "
                   f"WHERE job_id=? AND source_id=? AND bvid IN ({ph}) AND status!='cancelled'")
            try:
                d1_exec(sql, (status, errmsg, now_s, _job, src.get('id'), *_chunk))
            except Exception:
                pass
    _batch_update(ok_vids, 'success', '')
    _batch_update(bad_vids, 'failed', '上传失败')


def save_archive_to_d1(src_id, archive_path, titles=None, metas=None, exclude_ids=None):
    """把 yt-dlp archive 文件里的增删记录写回 D1（item_key = 'extractor id' 行）。
    同时写入视频元数据（title/cover/upload_date/duration/upper_name/size），供面板显示。"""
    if not Path(archive_path).exists():
        return 0
    # 兼容旧表：缺列则补（一次性，失败忽略）
    global _SYNC_ITEMS_COLS_READY
    if not _SYNC_ITEMS_COLS_READY:
        for _col, _ddl in (('upper_name', 'TEXT'), ('size', 'INTEGER DEFAULT 0')):
            try:
                d1_exec(f'ALTER TABLE synced_items ADD COLUMN {_col} {_ddl}')
            except Exception:
                pass
        _SYNC_ITEMS_COLS_READY = True
    titles = titles or {}
    metas = metas or {}
    n = 0
    now_str = time.strftime('%Y-%m-%d %H:%M:%S')
    # 批量 UPSERT：原来每视频 INSERT+UPDATE 两条写，合并成一条 ON CONFLICT DO UPDATE。
    # D1 单查询绑定参数上限100，每视频9个参数 → 每批10条。
    batch = []
    _write_failed = [0]
    def _flush():
        if not batch:
            return
        vals = ','.join(['(?,?,?,?,?,?,?,?,?,?,?)'] * len(batch))
        params = []
        for row in batch:
            params.extend(row)
        sql = ('INSERT INTO synced_items(source_id,item_key,title,status,cover,upload_date,duration,created_at,updated_at,upper_name,size) VALUES ' + vals +
               ' ON CONFLICT(source_id,item_key) DO UPDATE SET title=excluded.title,cover=excluded.cover,'
               'upload_date=excluded.upload_date,duration=excluded.duration,updated_at=excluded.updated_at,'
               'upper_name=excluded.upper_name,size=excluded.size '
               "WHERE synced_items.status!='deleted'")
        try:
            d1_exec(sql, params)
        except Exception as e:
            _write_failed[0] += len(batch)
            log(f'写回 synced_items 失败({len(batch)}条): {str(e)[:100]}')
    import re as _re_sav
    def _norm_sv(v):
        m = _re_sav.match(r'^(BV[0-9A-Za-z]{10})_p\d+$', str(v or ''))
        return m.group(1) if m else str(v or '')
    _excl_norm = {_norm_sv(x) for x in (exclude_ids or [])}
    _excl_norm |= _DELETED_THIS_RUN.get(src_id, set())  # 只排除本源已下架删除的视频
    for line in Path(archive_path).read_text(encoding='utf-8').splitlines():
        key = line.strip()
        if not key:
            continue
        vid = key.split()[-1]
        if _excl_norm and _norm_sv(vid) in _excl_norm:
            continue
        meta = metas.get(vid) or metas.get(_norm_sv(vid)) or {}
        title = meta.get('title') or titles.get(vid, '')
        cover = meta.get('cover') or ''
        upload_date = meta.get('upload_date') or ''
        try:
            duration = int(meta.get('duration') or 0)
        except Exception:
            duration = 0
        batch.append((src_id, key, title, 'synced', cover, upload_date, duration, now_str, now_str,
                      meta.get('upper_name') or '', meta.get('size') or 0))
        n += 1
        if len(batch) >= 10:
            _flush(); batch = []
    _flush()
    _SYNC_WRITE_FAILURES[0] += _write_failed[0]
    return n


def fix_single_page_names(out, src=None):
    """单P视频的 yt-dlp 命名会得到 PNA.<title>（playlist_index=NA），
    对齐 bili-sync-up：单P应该用 page_name 模板重命名（含 time_format 日期格式）。
    注意：合集/番剧有独立命名规则(collection_unified_name/bangumi_name)，不能用page_name覆盖。"""
    _st = str((src or {}).get('type') or '')
    if _st in ('collection', 'bangumi'):
        return
    import re
    tpl = (SETTINGS.get('page_name') or '{{pubtime}}-{{bvid}}').strip()
    time_fmt = SETTINGS.get('time_format') or '%Y%m%d%H%M%S'
    for jf in list(out.rglob('*.info.json')):
        try:
            info = json.loads(jf.read_text(encoding='utf-8'))
        except Exception:
            continue
        if info.get('playlist_index') not in (None, '', 'NA'):
            continue
        def repl(m):
            raw = m.group(1).strip()
            parts = raw.split('|', 1)
            base = parts[0].strip()
            fmt = parts[1].strip() if len(parts) > 1 and parts[1].strip() else None
            if base in ('pubtime', 'fav_time'):
                f = fmt or time_fmt
                ts = info.get('timestamp')
                if base == 'pubtime' and ts and ('%H' in f or '%M' in f or '%S' in f):
                    try:
                        import datetime as _d
                        return _d.datetime.utcfromtimestamp(float(ts) + 28800).strftime(f)
                    except Exception:
                        pass
                raw_date = str(info.get('upload_date') or '')
                try:
                    import datetime as _d
                    return _d.datetime.strptime(raw_date, '%Y%m%d').strftime(f)
                except Exception:
                    return raw_date
            val = {
                'upper_name': info.get('uploader') or info.get('channel') or '',
                'title': info.get('title') or '',
                'show_title': info.get('title') or '',
                'bvid': info.get('id') or '',
            }.get(base, '')
            return str(val)
        new_base = re.sub(r'\{\{([^}]+)\}\}', repl, tpl).replace('/', '_').replace('\\', '_').strip()
        old_base = jf.name[:-len('.info.json')]
        if not new_base or new_base == old_base:
            continue
        d = jf.parent
        for f in list(d.iterdir()):
            if f.name == old_base or f.name.startswith(old_base + '.'):
                suffix = f.name[len(old_base):]
                try:
                    f.rename(f.with_name(new_base + suffix))
                except Exception:
                    pass


def normalize_subtitle_sidecars(out):
    """对齐 bili-sync-up subtitle_sidecar_path：
    B站 AI 字幕轨 lan=ai-zh 等非BCP-47标记，yt-dlp 生成 xxx.ai-zh.srt，
    媒体库(Jellyfin/Emby)会当成未知语言轨。归一为 xxx.zh-CN.ai.srt：
    语言标签合法，且 .ai 后缀与人工轨 xxx.zh-CN.srt 区分不覆盖。"""
    import re as _re_sub
    _alias = {'ai-zh': 'zh-CN', 'ai-zh-cn': 'zh-CN', 'ai-zh-hant': 'zh-TW',
              'ai-en': 'en', 'ai-ja': 'ja', 'ai-ko': 'ko', 'ai-es': 'es', 'ai-fr': 'fr'}
    for f in list(out.rglob('*')):
        if not f.is_file():
            continue
        m = _re_sub.match(r'^(.*?)\.(ai-[A-Za-z0-9_-]+)\.(srt|vtt)$', f.name)
        if not m:
            continue
        base, lang, ext = m.group(1), m.group(2).lower(), m.group(3)
        tag = _alias.get(lang)
        if not tag:
            # 通用：ai-xx -> xx（去掉ai-前缀），非法字符替换为-
            tag = _re_sub.sub(r'[^a-z0-9-]', '-', lang[3:]).strip('-') or 'und'
        dst = f.with_name(f'{base}.{tag}.ai.{ext}')
        if dst != f and not dst.exists():
            try:
                f.rename(dst)
            except Exception:
                pass


def strict_clean_filenames(out):
    """filename_strict_cleaning：去掉 emoji/颜文字变体选择符/零宽字符等特殊字符。"""
    if not SETTINGS.get('filename_strict_cleaning', True):
        return
    import re as _re

    def clean(name):
        res = []
        for ch in name:
            o = ord(ch)
            if (0x1F000 <= o <= 0x1FAFF or 0x2600 <= o <= 0x27BF or 0x2B00 <= o <= 0x2BFF
                    or 0xFE00 <= o <= 0xFE0F or o in (0x200B, 0x200C, 0x200D, 0x2060, 0xFEFF)
                    or 0xE0020 <= o <= 0xE007F):
                continue
            res.append(ch)
        t = _re.sub(r' {2,}', ' ', ''.join(res)).strip(' .')
        return t or 'unnamed'

    # 按目录分组处理：同一 info.json 的所有关联文件(媒体/nfo/ass/封面)必须一起改名，
    # 否则视频改了名而 info.json 没改 → 后续 fix_*/generate_nfo 找不到 base，产物失联。
    from collections import defaultdict
    by_dir = defaultdict(list)
    for p in [x for x in out.rglob('*') if x.is_file()]:
        by_dir[p.parent].append(p)
    for d, files in by_dir.items():
        # 以 info.json 的 base 为单位分组
        bases = {}
        for p in files:
            if p.name.endswith('.info.json'):
                bases[p.name[:-len('.info.json')]] = None
        # 计算每个 base 清洗后的新名，冲突加后缀
        used = set()
        base_map = {}
        for old_base in sorted(bases, key=len, reverse=True):
            nb = clean(old_base)
            cand = nb; i = 1
            while cand in used:
                cand = f'{nb}_{i}'; i += 1
            used.add(cand)
            base_map[old_base] = cand
        # 无 info.json 的游离文件（封面等）单独处理
        for p in files:
            old_base = p.name[:-len('.info.json')] if p.name.endswith('.info.json') else None
            if old_base in base_map:
                new_base = base_map[old_base]
                suffix = p.name[len(old_base):]  # .mp4 / .nfo / .info.json / -fanart.jpg ...
                dst = d / (new_base + suffix)
                if dst != p and not dst.exists():
                    try: p.rename(dst)
                    except Exception: pass
            elif not p.name.endswith('.info.json'):
                nn = clean(p.name)
                if nn != p.name:
                    dst = p.with_name(nn)
                    i = 1
                    while dst.exists() and dst != p:
                        stem = nn.rsplit('.', 1)[0] if '.' in nn else nn
                        ext = ('.' + nn.rsplit('.', 1)[1]) if '.' in nn else ''
                        dst = p.with_name(f'{stem}_{i}{ext}'); i += 1
                    try: p.rename(dst)
                    except Exception: pass


def _rename_prefix_files(d, old_base, new_base):
    for f in list(d.iterdir()):
        if f.is_file() and (f.name == old_base or f.name.startswith(old_base + '.') or f.name.startswith(old_base + '-')):
            suffix = f.name[len(old_base):]
            dst = d / (new_base + suffix)
            if dst != f and not dst.exists():
                try:
                    f.rename(dst)
                except Exception:
                    pass


def fix_collection_episode_numbers(out, src):
    """对齐原版 get_collection_video_episode_numbers：合集视频按API顺序编号 E01..，
    修正 yt-dlp 单视频URL导致的 episode_number 缺失(全落成E01)问题。"""
    if src.get('type') != 'collection':
        return
    url = normalize_source_url(src)
    try:
        enum = _bili_enum_via_api(src, url)
    except Exception:
        enum = None
    if not enum:
        return
    # bvid -> 集号(1-based，API顺序)
    ep_map = {str(v): i for i, (_k, v) in enumerate(enum, 1)}
    import re as _re_ep
    renamed = 0
    for jf in list(out.rglob('*.info.json')):
        try:
            info = json.loads(jf.read_text(encoding='utf-8'))
        except Exception:
            continue
        bvid = str(info.get('id') or '')
        bvid = _re_ep.sub(r'_p\d+$', '', bvid)
        ep = ep_map.get(bvid)
        if not ep:
            continue
        old_base = jf.name[:-len('.info.json')]
        # 只处理 SxxEyy 开头的合集统一命名
        mm = _re_ep.match(r'^(S\d+E)(\d+)(.*)$', old_base)
        if not mm:
            continue
        want_pad = 2
        new_ep = ('%0' + str(want_pad) + 'd') % ep
        if mm.group(2) == new_ep:
            continue
        new_base = mm.group(1) + new_ep + mm.group(3)
        _rename_prefix_files(jf.parent, old_base, new_base)
        renamed += 1
    if renamed:
        log(f'合集集号回填: 修正 {renamed} 个视频的 E 编号')


def fix_multi_page_names(out, src):
    """合集统一模板中的 {{#if is_multi_page}}P{{pid_pad}}{{/if}}：yt-dlp 无法求值，
    下载后按 id 的 _pN 后缀补 Pxx 段。"""
    if src.get('type') != 'collection':
        return
    cu = str(SETTINGS.get('collection_unified_name') or '')
    if '{{#if is_multi_page}}' not in cu:
        return
    import re
    for jf in list(out.rglob('*.info.json')):
        try:
            info = json.loads(jf.read_text(encoding='utf-8'))
        except Exception:
            continue
        m = re.search(r'_p(\d+)$', str(info.get('id') or ''))
        if not m:
            continue
        pg = int(m.group(1))
        old_base = jf.name[:-len('.info.json')]
        mm = re.match(r'^(S\d+E\d+)(.*)$', old_base)
        if not mm:
            continue
        new_base = mm.group(1) + ('P%02d' % pg) + mm.group(2)
        if new_base != old_base:
            _rename_prefix_files(jf.parent, old_base, new_base)


_SEASON_MAP_LOCAL = {}


def _alloc_submission_season(key, up_mid, base_path):
    """为投稿的合集/多P分配稳定季号（D1 submission_season_mapping）。"""
    now_s = time.strftime('%Y-%m-%d %H:%M:%S')
    try:
        d1_exec("CREATE TABLE IF NOT EXISTS submission_season_mapping (collection_key TEXT PRIMARY KEY, up_mid TEXT, base_path TEXT, season_id INTEGER, updated_at TEXT)")
        rows = (d1_exec('SELECT season_id FROM submission_season_mapping WHERE collection_key=?', (key,)).get('result') or [{}])[0].get('results') or []
        if rows and rows[0].get('season_id'):
            return int(rows[0]['season_id'])
        mrow = (d1_exec('SELECT COALESCE(MAX(season_id),0) AS m FROM submission_season_mapping WHERE up_mid=? AND base_path=?', (up_mid, base_path)).get('result') or [{}])[0].get('results') or []
        nxt = int((mrow[0].get('m') if mrow else 0) or 0) + 1
        d1_exec('INSERT OR REPLACE INTO submission_season_mapping(collection_key,up_mid,base_path,season_id,updated_at) VALUES(?,?,?,?,?)', (key, up_mid, base_path, nxt, now_s))
        return max(1, nxt)
    except Exception:
        if key not in _SEASON_MAP_LOCAL:
            _SEASON_MAP_LOCAL[key] = len(_SEASON_MAP_LOCAL) + 1
        return _SEASON_MAP_LOCAL[key]


def _submission_multipage_season(src, info):
    """投稿多P在 up_seasonal 下分配季号（每个多P一个季）。"""
    import re as _re_s
    up_mid = str(info.get('uploader_id') or src.get('source_id') or '')
    bvid = _re_s.sub(r'_p\d+$', '', str(info.get('id') or ''))
    base_path = str(src.get('cloud_dir') or src.get('name') or src.get('id') or '')
    return _alloc_submission_season(f'submission_multipage_{up_mid}_{bvid}', up_mid, base_path)


def fix_submission_collection_layout(out, src):
    """投稿源 up_seasonal：UGC 合集视频/标题含合集的全单P → UP合集/Season + SxxEyy 命名。"""
    if src.get('type') != 'submission' or src.get('flat_folder'):
        return
    if str(SETTINGS.get('collection_folder_mode') or '') != 'up_seasonal':
        return
    import re as _re_c
    for jf in list(out.rglob('*.info.json')):
        try:
            info = json.loads(jf.read_text(encoding='utf-8'))
        except Exception:
            continue
        try:
            _enrich_bili_info(info)
        except Exception:
            pass
        vid = str(info.get('id') or '')
        if _re_c.search(r'_p\d+$', vid):
            continue
        ug = info.get('ugc_season') if isinstance(info.get('ugc_season'), dict) else {}
        title = str(info.get('title') or '')
        if not ug.get('id'):
            continue
        up_mid = str(info.get('uploader_id') or src.get('source_id') or '')
        base_path = str(src.get('cloud_dir') or src.get('name') or src.get('id') or '')
        key = f'submission_collection_{up_mid}_{ug.get("id")}'
        ep = int(info.get('ugc_season_episode') or 1)
        season = _alloc_submission_season(key, up_mid, base_path)
        up = str(info.get('uploader') or '').strip() or ('UP_' + up_mid)
        safe_up = _re_c.sub(r'[\\/:*?"<>|]', '_', up) or ('UP_' + up_mid)
        coll = safe_up if safe_up.endswith('合集') else (safe_up + '合集')
        target = out / safe_up / coll / ('Season %02d' % season)
        vname = _re_c.sub(r'[\\/:*?"<>|]', '_', title).strip() or 'video'
        base_name = 'S%02dE%03d - %s' % (season, max(1, ep), vname)
        old_base = jf.name[:-len('.info.json')]
        target.mkdir(parents=True, exist_ok=True)
        for f in list(jf.parent.iterdir()):
            if f.is_file() and (f.name == old_base or f.name.startswith(old_base + '.') or f.name.startswith(old_base + '-')):
                suffix = f.name[len(old_base):]
                dst = target / (base_name + suffix)
                if not dst.exists():
                    try:
                        f.rename(dst)
                    except Exception:
                        pass


def fix_multi_page_season_layout(out, src):
    """多P投稿/收藏启用 multi_page_use_season_structure：把该视频的分P文件移入 Season 目录。"""
    if src.get('type') == 'bangumi' or src.get('flat_folder'):
        return
    _up_seasonal = (str(SETTINGS.get('collection_folder_mode') or '') == 'up_seasonal'
                    and src.get('type') == 'submission')
    if not SETTINGS.get('multi_page_use_season_structure', True) and not _up_seasonal:
        return
    import re
    groups = {}
    for jf in list(out.rglob('*.info.json')):
        try:
            info = json.loads(jf.read_text(encoding='utf-8'))
        except Exception:
            continue
        vid = str(info.get('id') or '')
        m = re.match(r'^(BV[0-9A-Za-z]{10})_p(\d+)$', vid)
        if not m:
            continue
        groups.setdefault(m.group(1), []).append(jf)
    for vid, jfs in groups.items():
        if len(jfs) < 2:
            continue
        for d in {j.parent for j in jfs}:
            bases = [j.name[:-len('.info.json')] for j in jfs if j.parent == d]
            if _up_seasonal:
                try:
                    _j0 = jfs[0]
                    _info0 = json.loads(_j0.read_text(encoding='utf-8'))
                    _enrich_bili_info(_info0)
                except Exception:
                    continue
                _ugc = _info0.get('ugc_season') if isinstance(_info0.get('ugc_season'), dict) else {}
                if _ugc.get('id'):
                    _umid = str(_info0.get('uploader_id') or src.get('source_id') or '')
                    _bp = str(src.get('cloud_dir') or src.get('name') or src.get('id') or '')
                    _season = _alloc_submission_season(f'submission_collection_{_umid}_{_ugc.get("id")}', _umid, _bp)
                    _ugc_offset = _ugc_page_offset(_info0)
                else:
                    _season = _submission_multipage_season(src, _info0)
                    _ugc_offset = 0
                _up = str(_info0.get('uploader') or '').strip() or ('UP_' + str(_info0.get('uploader_id') or ''))
                _safe_up = __import__('re').sub(r'[\\/:*?"<>|]', '_', _up)
                _coll = _safe_up if _safe_up.endswith('合集') else (_safe_up + '合集')
                _root = out
                target = _root / _safe_up / _coll / ('Season %02d' % _season)
                # 解析多P标题：title 形如 "视频名 p01 分P名"
                _title = str(_info0.get('title') or '')
                _m = __import__('re').match(r'^(.*?) p(\d{2})(?: (.*))?$', _title)
                _vname = _m.group(1).strip() if _m else _title
                _pname = (_m.group(3) or '').strip() if _m else ''
                _vname = __import__('re').sub(r'[\\/:*?"<>|]', '_', _vname) or 'video'
                target.mkdir(parents=True, exist_ok=True)
                for jf in jfs:
                    if jf.parent != d:
                        continue
                    try:
                        _info = json.loads(jf.read_text(encoding='utf-8'))
                    except Exception:
                        continue
                    _pm = __import__('re').search(r'_p(\d+)$', str(_info.get('id') or ''))
                    _ep = (int(_pm.group(1)) if _pm else 1) + _ugc_offset
                    _ti = str(_info.get('title') or '')
                    _mi = __import__('re').match(r'^(.*?) p\d{2}(?: (.*))?$', _ti)
                    _page = ((_mi.group(2) or '').strip() if _mi else '')
                    _ivname = ((_mi.group(1) or '').strip() if _mi else '') or _vname
                    _page = __import__('re').sub(r'[\\/:*?"<>|]', '_', _page)
                    _ivname = __import__('re').sub(r'[\\/:*?"<>|]', '_', _ivname) or 'video'
                    _base_name = 'S%02dE%03d - %s' % (_season, max(1, _ep), _ivname)
                    if _page and _page != _ivname:
                        _base_name += ' - ' + _page
                    _old_base = jf.name[:-len('.info.json')]
                    for f in list(d.iterdir()):
                        if f.is_file() and (f.name == _old_base or f.name.startswith(_old_base + '.') or f.name.startswith(_old_base + '-')):
                            _suffix = f.name[len(_old_base):]
                            _dst = target / (_base_name + _suffix)
                            if not _dst.exists():
                                try:
                                    f.rename(_dst)
                                except Exception:
                                    pass
                continue
            fs = str(SETTINGS.get('folder_structure') or 'Season {{season_pad}}')
            fs = (fs.replace('{{season_pad}}', '01').replace('{{season}}', '1')
                  .replace('{{year}}', '').strip('/') or 'Season 01')
            target = d / fs
            target.mkdir(parents=True, exist_ok=True)
            for base in bases:
                for f in list(d.iterdir()):
                    if f.is_file() and (f.name == base or f.name.startswith(base + '.') or f.name.startswith(base + '-')):
                        dst = target / f.name
                        if not dst.exists():
                            try:
                                f.rename(dst)
                            except Exception:
                                pass


def drop_playlist_metadata(out):
    """yt-dlp 下载合集/播放列表后会额外写 playlist 级元数据（S01E00 - 合集·xxx.info.json，
    _type=playlist，id 为 mid_sid），它不是视频：若不过滤会被当成视频生成 NFO/封面并上传云盘。
    """
    dropped = 0
    for jf in list(out.rglob('*.info.json')):
        try:
            info = json.loads(jf.read_text(encoding='utf-8'))
        except Exception:
            continue
        if str(info.get('_type') or '') != 'playlist':
            continue
        base = jf.name[:-len('.info.json')]
        for f in list(jf.parent.iterdir()):
            if f.is_file() and (f.name == base or f.name.startswith(base + '.') or f.name.startswith(base + '-')):
                try:
                    f.unlink()
                except Exception:
                    pass
        dropped += 1
    if dropped:
        log(f'清理playlist级元数据 {dropped} 个(非视频条目)')
    return dropped


def skip_bangumi_preview_files(out, src):
    """skip_bangumi_preview: 删除番剧预告集文件并从 archive 移除。"""
    if src.get('type') != 'bangumi':
        return 0
    if not bool(SETTINGS.get('skip_bangumi_preview', True)):
        return 0
    removed_ids = set()
    removed = 0
    for jf in list(out.rglob('*.info.json')):
        try:
            info = json.loads(jf.read_text(encoding='utf-8'))
        except Exception:
            continue
        try:
            _enrich_bangumi_info(info)
        except Exception:
            pass
        if not (info.get('is_preview') or int(info.get('section_type') or 0) == 1):
            continue
        base = jf.name[:-len('.info.json')]
        vid = str(info.get('id') or '')
        for f in list(jf.parent.iterdir()):
            if f.is_file() and (f.name == base or f.name.startswith(base + '.') or f.name.startswith(base + '-')):
                try:
                    f.unlink()
                except Exception:
                    pass
        if vid:
            # archive 记录的是主BVID(不带_pN)，多P必须剥离才能匹配上
            import re as _re_ba
            _bm = _re_ba.match(r'^(BV[0-9A-Za-z]{10})_p\d+$', vid)
            removed_ids.add(_bm.group(1) if _bm else vid)
        removed += 1
    if removed_ids:
        arc = WORKDIR / f'archive_{src["id"]}.txt'
        if arc.exists():
            try:
                lines = []
                for ln in arc.read_text(encoding='utf-8').splitlines():
                    toks = ln.strip().split()
                    if toks and toks[-1] in removed_ids:
                        continue
                    lines.append(ln)
                arc.write_text('\n'.join(lines) + ('\n' if lines else ''), encoding='utf-8')
            except Exception:
                pass
    if removed:
        log(f'跳过番剧预告 {removed} 个（skip_bangumi_preview）')
    return removed


def filter_charge_videos(out, src):
    """download_charge_videos=false 时，下载后兜底移除充电专享视频（非前置可枚举场景）。"""
    if src.get('type') not in ('submission', 'favorite', 'watch_later', 'collection', 'bangumi'):
        return 0
    if src.get('download_charge_videos'):
        return 0
    if src.get('type') == 'bangumi' or src.get('type') == 'manga':
        # 番剧/漫画充电逻辑不同：yt-dlp info 已带 is_upower_exclusive；走前置过滤
        pass
    removed_ids = set()
    removed = 0
    for jf in list(out.rglob('*.info.json')):
        try:
            info = json.loads(jf.read_text(encoding='utf-8'))
        except Exception:
            continue
        try:
            _enrich_bili_info(info)
        except Exception:
            pass
        if not info.get('is_charge_video'):
            continue
        base = jf.name[:-len('.info.json')]
        vid = str(info.get('id') or '')
        for f in list(jf.parent.iterdir()):
            if f.is_file() and (f.name == base or f.name.startswith(base + '.') or f.name.startswith(base + '-')):
                try:
                    f.unlink()
                except Exception:
                    pass
        if vid:
            import re as _re_cv
            _cm = _re_cv.match(r'^(BV[0-9A-Za-z]{10})_p\d+$', vid)
            removed_ids.add(_cm.group(1) if _cm else vid)
        removed += 1
    if removed_ids:
        arc = WORKDIR / f'archive_{src["id"]}.txt'
        if arc.exists():
            try:
                lines = []
                for ln in arc.read_text(encoding='utf-8').splitlines():
                    toks = ln.strip().split()
                    if toks and toks[-1] in removed_ids:
                        continue
                    lines.append(ln)
                arc.write_text('\n'.join(lines) + ('\n' if lines else ''), encoding='utf-8')
            except Exception:
                pass
    if removed:
        log(f'跳过充电专享视频 {removed} 个（download_charge_videos=false）')
    return removed


def upload_upper_assets(cloud, uploaders):
    """上传 UP主缓存：upper_face/<首字母>/<UP名>/person.nfo + folder.jpg。"""
    if not uploaders:
        return 0
    import re as _re_u
    import html as _html_u
    root = _upper_root_rel()
    if not root:
        return 0
    tmpdir = WORKDIR / 'upper_assets'
    tmpdir.mkdir(parents=True, exist_ok=True)
    n = 0
    for mid, meta in uploaders.items():
        name = str(meta.get('name') or '').strip()
        if not name:
            continue
        safe = _re_u.sub(r'[\\/:*?"<>|]', '_', name).strip() or ('UP_' + str(mid))
        bucket = (safe[0].lower() if safe else '_')
        target = f'{root}/{bucket}/{safe}'
        pub = str(meta.get('pubtime') or '')
        esc_name = _html_u.escape(name, quote=False)
        person = ('<?xml version="1.0" encoding="utf-8" standalone="yes"?>\n'
                  '<person>\n  <plot/>\n  <outline/>\n  <lockdata>false</lockdata>\n'
                  + (f'  <dateadded>{pub}</dateadded>\n' if pub else '')
                  + f'  <title>{esc_name}</title>\n  <sorttitle>{esc_name}</sorttitle>\n'
                  + f'  <uniqueid type="bilibili_uid" default="true">{mid}</uniqueid>\n</person>\n')
        files = []
        f1 = tmpdir / 'person.nfo'
        f1.write_text(person, encoding='utf-8')
        files.append(('person.nfo', f1))
        face = str(meta.get('face') or '')
        if face.startswith('http'):
            try:
                r = _bili_http_get(face, timeout=30)
                data = getattr(r, 'content', b'') or b''
                if data:
                    f2 = tmpdir / 'folder.jpg'
                    f2.write_bytes(data)
                    files.append(('folder.jpg', f2))
            except Exception:
                pass
        try:
            did = cloud.ensure_dir(target)
            for fname, fp in files:
                try:
                    oldmaps = (d1_exec('SELECT id,remote_file_id FROM cloud_files WHERE remote_path=? AND file_name=? AND video_key IS NULL', (target, fname)).get('result') or [{}])[0].get('results') or []
                    for om in oldmaps:
                        if om.get('remote_file_id'):
                            try:
                                cloud.remove([str(om.get('remote_file_id'))])
                            except Exception:
                                pass
                        try:
                            d1_exec('DELETE FROM cloud_files WHERE id=?', (om.get('id'),))
                        except Exception:
                            pass
                except Exception:
                    pass
                fid = cloud.upload(did, str(fp))
                d1_exec('INSERT OR REPLACE INTO cloud_files(local_path,remote_path,remote_file_id,file_name,size,created_at,video_key,source_id) VALUES(?,?,?,?,?,?,?,?)',
                        (str(fp), cloud.real_path(target), fid, fname, fp.stat().st_size, time.strftime('%Y-%m-%d %H:%M:%S'), None, None))
                n += 1
        except Exception as e:
            log(f'上传UP主缓存失败 {name}: {e}')
        finally:
            for _, fp in files:
                try:
                    fp.unlink()
                except Exception:
                    pass
    return n


def _clean_intermediate_sidecars(local_dir, keep_info=False):
    """删除 yt-dlp 中间产物，只保留原版也有的最终文件。
    - info.json/description：已用于生成 NFO，上传前删除
    - danmaku.xml：yt-dlp 弹幕插件产物，原版用 .ass 字幕，删除
    保留：mp4/mkv 等媒体、.nfo、.ass、.srt、poster/folder/thumb/fanart 图片
    """
    removed = 0
    for f in list(local_dir.rglob('*')):
        if not f.is_file():
            continue
        name = f.name.lower()
        if name.endswith('.info.json') and not keep_info:
            try:
                f.unlink(); removed += 1
            except Exception:
                pass
        elif name.endswith('.description'):
            try:
                f.unlink(); removed += 1
            except Exception:
                pass
        elif name.endswith('.danmaku.xml') or name.endswith('.cmt.xml'):
            try:
                f.unlink(); removed += 1
            except Exception:
                pass
    if removed:
        log(f'清理yt-dlp中间产物 {removed} 个(info.json/description/danmaku.xml)')
    return removed


def generate_nfo_and_covers(local_dir, src=None):
    """下载后处理：把 yt-dlp 产物对齐 bili-sync-up 的附属文件结构。
    - info.json -> NFO（普通视频 movie.nfo；合集/番剧 tvshow.nfo+season.nfo+episode.nfo）
    - 封面图 -> poster.jpg（每个视频目录）
    - 目录级 folder.jpg（取第一个封面）
    """
    import nfo as _nfo
    src = src or {}
    cfg = SETTINGS
    infos = []
    for jf in list(local_dir.rglob('*.info.json')):
        try:
            info = json.loads(jf.read_text(encoding='utf-8'))
        except Exception:
            continue
        infos.append((jf, info))
    # B站元数据富化 + UP主头像（写入 info.json 与 NFO actor thumb）
    for _jf, _info in infos:
        try:
            _before = json.dumps(_info, sort_keys=True, ensure_ascii=False)
            _enrich_bili_info(_info)
            _changed = json.dumps(_info, sort_keys=True, ensure_ascii=False) != _before
            if _changed:
                _jf.write_text(json.dumps(_info, ensure_ascii=False), encoding='utf-8')
        except Exception:
            pass
    for _jf, _info in infos:
        try:
            if not (_info.get('uploader_face') or _info.get('uploader_thumb')):
                _face = _get_uploader_face(_info)
                if _face:
                    _info['uploader_face'] = _face
                    try:
                        _jf.write_text(json.dumps(_info, ensure_ascii=False), encoding='utf-8')
                    except Exception:
                        pass
        except Exception:
            pass
    try:
        _enrich_favorite_time(src, infos)
    except Exception:
        pass
    # 合集元数据（原版来自 seasons_series_list 接口，与视频元数据分开）
    _cm = _fetch_collection_meta(src) if str(src.get('type') or '') == 'collection' else {}
    # 剧集结构判定对齐原版：由视频自身上下文决定，普通视频列表(含稍后再看)用 movie.nfo
    series = _nfo.should_use_series(src, infos, SETTINGS)
    if SETTINGS.get('nfo_enabled', True):
        if series and infos:
            # 合集/番剧：写剧集级 NFO + 每集 episode.nfo
            try:
                _nfo.write_series_nfos(local_dir, src, infos, cfg, col_meta=_cm)
            except Exception as e:
                warn_msg = f'分季NFO生成失败: {e}'
                log(warn_msg)
                # 回退到普通 movie.nfo
                for jf, info in infos:
                    Path(str(jf).replace('.info.json', '.nfo')).write_text(_nfo.movie_nfo(info, cfg), encoding='utf-8')
        else:
            # 普通视频：movie.nfo
            for jf, info in infos:
                Path(str(jf).replace('.info.json', '.nfo')).write_text(_nfo.movie_nfo(info, cfg), encoding='utf-8')
    # 封面图处理：-thumb.jpg / -fanart.jpg / poster.jpg(2:3) / folder.jpg
    def _write_jpg(src, dst, scale=None):
        try:
            # 已存在的目标必须是非空文件，否则视为坏文件重新生成
            if dst.exists():
                if dst.stat().st_size > 0:
                    return True
                try:
                    dst.unlink()
                except Exception:
                    pass
            if not src.exists() or src.stat().st_size == 0:
                return False
            ff = _resolve_ffmpeg(True)
            if ff:
                # 用 ASCII 临时路径避免中文/特殊字符导致 ffmpeg "Option not found"
                import tempfile as _tf
                with _tf.NamedTemporaryFile(suffix='.jpg', delete=False) as _tmpin:
                    _in_path = _tmpin.name
                with _tf.NamedTemporaryFile(suffix='.jpg', delete=False) as _tmpout:
                    _out_path = _tmpout.name
                try:
                    shutil.copyfile(src, _in_path)
                    _cmd = [ff, '-y', '-loglevel', 'error', '-i', _in_path]
                    if scale:
                        _cmd += ['-vf', 'scale=' + scale]
                    _cmd += ['-q:v', '3', _out_path]
                    r = subprocess.run(_cmd, capture_output=True, timeout=90)
                    if r.returncode == 0 and os.path.exists(_out_path) and os.path.getsize(_out_path) > 0:
                        shutil.copyfile(_out_path, dst)
                        return True
                    if r.returncode != 0:
                        log(f'封面转换失败 {src.name}: {(r.stderr or b"")[-120:].decode("utf-8", "ignore")}')
                except Exception:
                    pass
                finally:
                    for _p in (_in_path, _out_path):
                        try: os.unlink(_p)
                        except Exception: pass
            # 兜底：源本身就是 jpg 时直接复制
            if src.suffix.lower() in ('.jpg', '.jpeg'):
                dst.write_bytes(src.read_bytes())
                return dst.stat().st_size > 0
        except Exception:
            pass
        return False
    for _jf, _info in infos:
        _base = _jf.name[:-len('.info.json')]
        _imgs = [f for f in _jf.parent.glob(_base + '.*') if f.suffix.lower() in ('.jpg', '.jpeg', '.png', '.webp')]
        if not _imgs:
            continue
        _src = _imgs[0]
        # 原版 workflow.rs:8106-8130 + 8919：每集下载视频横版封面(video.cover)为
        # <base>-thumb.jpg，再复制为 <base>-fanart.jpg，poster.jpg 从 fanart 压成 2:3 竖版
        _write_jpg(_src, _jf.parent / (_base + '-thumb.jpg'))
        _write_jpg(_src, _jf.parent / (_base + '-fanart.jpg'))
        # 竖版 poster.jpg：原版把横版 fanart 直接压缩成 2:3(宽=高*2/3, 保持高度)
        _fanart = _jf.parent / (_base + '-fanart.jpg')
        if _fanart.exists():
            # scale=trunc(ih*2/3):ih 对齐原版(width=height*2/3)
            _write_jpg(_fanart, _jf.parent / 'poster.jpg', 'trunc(ih*2/3):ih')
        # 原版 folder.jpg 只放系列根/UP根，不在每集的 Season 目录里生成
        # 清理重复的原图（fanart 已生成即可，thumb 可能跳过）
        if (_jf.parent / (_base + '-fanart.jpg')).exists():
            for _c in _imgs:
                try:
                    _c.unlink()
                except Exception:
                    pass
        # Emby 首选与视频同名的 <base>.jpg 作为单集封面（清理原图后写，避免被误删）
        _write_jpg(_src, _jf.parent / (_base + '.jpg'))
    # 兜底：其他封面图 -> poster/folder（仅合集/番剧）
    if series:
        for c in list(local_dir.rglob('*')):
            if not c.is_file() or c.suffix.lower() not in ('.jpg', '.png', '.webp'):
                continue
            if c.name.lower() in ('poster.jpg', 'folder.jpg', 'fanart.jpg') or c.name.lower().endswith(('-thumb.jpg', '-fanart.jpg')):
                continue
            _write_jpg(c, c.with_name('poster.jpg'), '400:600')
            _write_jpg(c, c.with_name('folder.jpg'))
    # 合集/番剧：tvshow.nfo 所在根目录补 poster/folder + SeasonXX 素材
    if series:
        _col_img = None
        _col_thumb = None
        if _cm:
            _cd = WORKDIR / 'collection_assets' / str(src.get('id') or '0')
            _cd.mkdir(parents=True, exist_ok=True)
            def _dl_col(url, fn):
                if not url:
                    return None
                p = _cd / fn
                try:
                    if not p.exists() or p.stat().st_size == 0:
                        p.write_bytes(_bili_http_get(url, timeout=30).content)
                    return p if p.stat().st_size > 0 else None
                except Exception:
                    return None
            _col_img = _dl_col(_cm.get('cover'), 'cover.jpg')
            _col_thumb = _dl_col(_cm.get('horizontal_cover'), 'horizontal.jpg')
        for _tn in local_dir.rglob('tvshow.nfo'):
            _root = _tn.parent
            _ps = [p for p in _root.rglob('poster.jpg') if p.parent != _root]
            if _cm and _col_img:
                _write_jpg(_col_img, _root / 'poster.jpg', '400:600')
                _write_jpg(_col_img, _root / 'folder.jpg')
            elif _ps:
                _write_jpg(_ps[0], _root / 'poster.jpg')
                _write_jpg(_ps[0], _root / 'folder.jpg')
            # 原版 workflow.rs:6620：系列根补 Emby 常用背景图别名 fanart.jpg / landscape.jpg
            for _alias in ('fanart.jpg', 'landscape.jpg'):
                if not (_root / _alias).exists():
                    _baseimg = (_root / 'folder.jpg') if (_root / 'folder.jpg').exists() else (_root / 'poster.jpg')
                    if _baseimg.exists():
                        _write_jpg(_baseimg, _root / _alias)
            _seasons = {}
            for _jf, _info in infos:
                try:
                    if _root == _jf.parent or _root in _jf.parents:
                        _sn = int(_info.get('season_number') or 1)
                        _seasons.setdefault(_sn, []).append((_jf, _info))
                except Exception:
                    pass
            # 原版：SeasonXX-* 季封面只在启用季结构(存在Season子目录)时生成；平铺模式不生成
            _has_season_dir = any(__import__('re').search(r'Season\s*\d+', str(_jf.parent)) for _jf, _ in infos)
            if _has_season_dir:
                for _sn, _items in _seasons.items():
                    try:
                        _f0, _ = _items[0]
                        _b0 = _f0.name[:-len('.info.json')]
                        _fallback = _f0.parent / (_b0 + '-fanart.jpg')
                        if not _fallback.exists():
                            _fallback = _f0.parent / (_b0 + '-thumb.jpg')
                        # 原版：thumb 用横版封面，fanart/poster 用合集竖版封面
                        _thumb_src = _col_thumb or _col_img or _fallback
                        _fanart_src = _col_img or _fallback
                        if _thumb_src and _thumb_src.exists():
                            _write_jpg(_thumb_src, _root / ('Season%02d-thumb.jpg' % _sn))
                        if _fanart_src and _fanart_src.exists():
                            _write_jpg(_fanart_src, _root / ('Season%02d-fanart.jpg' % _sn))
                            _write_jpg(_fanart_src, _root / ('Season%02d-poster.jpg' % _sn), '400:600')
                    except Exception:
                        pass

def scan_source_deleted(src, cloud, remote_root, platform, stats):
    """扫描源侧已删除视频：yt-dlp 列出源当前视频ID，与 synced_items 对比，
    删除源里已不存在但云盘还留着的视频（对齐 bili-sync-up 的 scan_deleted_videos）。"""
    # 对齐 bili-sync-up workflow_sync_delete.rs:77-90：
    # 剧集型源(番剧/课程/漫画)受增量水位与缓存影响，无法保证"没见到==源里已删除"，
    # 必须排除以防误删整目录。只保留可全量枚举且按完整列表比对的源。
    if src.get('type') not in ('watch_later', 'collection', 'favorite', 'submission', 'youtube', 'douyin', 'tiktok'):
        return
    url = normalize_source_url(src)
    if not url:
        return
    current_ids = set()
    _api_enum = None
    if platform == 'B站':
        try:
            _api_enum = _bili_enum_via_api(src, url)
        except Exception:
            _api_enum = None
    if _api_enum is not None:
        for _k, _v in _api_enum:
            if _v:
                current_ids.add(_v)
        if not current_ids:
            log(f'源 {src["name"]} 枚举为空，跳过删除扫描')
            return
    else:
        # 构造 yt-dlp 命令（带凭证）：用 --print id 快速枚举（--dump-single-json 要 60s）
        cmd = ['yt-dlp', '--flat-playlist', '--print', '%(id)s', '--no-warnings']
        cred = src_credential(src, platform)
        cf = None
        if cred:
            cf = write_cookie_file(cred, platform)
            if cf:
                cmd += ['--cookies', str(cf)]
        elif platform == 'B站':
            _ck = bili_cookie_str()
            cf = write_cookie_file(_ck, 'bili') if _ck else None
            if cf:
                cmd += ['--cookies', str(cf)]
        # 不使用代理（直连）
        cmd.append(url)
        try:
            r = subprocess.run(cmd, check=True, timeout=600, capture_output=True, text=True)
            for _line in (r.stdout or '').splitlines():
                _v = _line.strip()
                if _v and _v != 'NA':
                    current_ids.add(_v)
            if not current_ids:
                log(f'源 {src["name"]} 枚举为空，跳过删除扫描')
                return
        except Exception as e:
            log(f'源 {src["name"]} 枚举失败，跳过删除扫描: {e}')
            return
    # 查该源已同步的视频
    rows = d1_exec('SELECT id,item_key,title FROM synced_items WHERE source_id=?', (src['id'],)).get('result', [{}])[0].get('results', [])
    import re as _re_del
    def _norm_bv(v):
        m = _re_del.match(r'^(BV[0-9A-Za-z]{10})_p\d+$', str(v or ''))
        return m.group(1) if m else str(v or '')
    to_delete = [(r['id'], r.get('item_key'), r.get('title')) for r in rows
                 if r.get('item_key') and _norm_bv(r['item_key'].split()[-1]) not in current_ids]
    if not to_delete:
        return
    # 云盘目录：用统一 helper（合集源单层目录）
    sub_dir = _source_rel_dir(src, platform)
    rel_dir = '/'.join([p for p in [remote_root, sub_dir] if p])
    # 整目录删：一个视频一个目录，删整目录（含 folder/poster 等所有文件）
    deleted = 0
    try:
        all_maps = (d1_exec("SELECT id,remote_file_id,remote_path,file_name,video_key FROM cloud_files WHERE remote_path=? OR remote_path LIKE ?", (rel_dir, rel_dir + '/%')).get('result') or [{}])[0].get('results') or []
    except Exception:
        all_maps = []
    _del_cf_ids = []
    _del_dm_keys = []
    _del_sync_ids = []
    _del_dirs = set()
    _del_files = set()
    for row_id, key, title in to_delete:
        _vid = (key or '').split()[-1] if key else ''
        # 按 video_key 反查该视频占用的目录；旧记录(无video_key)回退按标题匹配文件名定位目录
        video_dirs = {str(m.get('remote_path')) for m in all_maps if m.get('video_key') and m.get('video_key') == _vid and m.get('remote_path')}
        if not video_dirs and title:
            video_dirs = {str(m.get('remote_path')) for m in all_maps if title in str(m.get('file_name') or '') and m.get('remote_path')}
        if video_dirs:
            to_remove = [m for m in all_maps if str(m.get('remote_path')) in video_dirs]
            fids = [str(m.get('remote_file_id')) for m in to_remove if m.get('remote_file_id')]
            for m in to_remove:
                _del_cf_ids.append(m.get('id'))
                _del_dm_keys.append(str(m.get('remote_path') or '') + '/' + str(m.get('file_name') or ''))
            _del_dirs |= video_dirs
            deleted += len(fids)
            log(f'删除源侧已下架视频(整目录): {title} -> {len(video_dirs)}个目录/{len(fids)}个文件')
        _del_sync_ids.append(row_id)
        # 记录被删 bvid：save_archive 重放旧archive时必须排除，否则下架视频被写回(resurrect)
        try:
            _DELETED_THIS_RUN.setdefault(src.get('id'), set()).add(_norm_bv(str(key or '').split()[-1]))
        except Exception:
            pass
    # 整目录删：解析目录 fileId，用 batchTrash 删整个目录（递归，连 D1 未登记的文件一起删）
    # 目录级删除前提：目录里没有属于别的视频的文件（避免共享目录/扁平目录误删）
    _to_del_vids = set()
    for _row_id, _key, _title in to_delete:
        _vv = (_key or '').split()[-1] if _key else ''
        if _vv:
            _to_del_vids.add(_vv)
    _safe_dirs = set()
    _file_dirs = set()
    for _d in _del_dirs:
        _has_other = any(str(m.get('remote_path') or '') == _d and m.get('video_key')
                         and m.get('video_key') not in _to_del_vids for m in all_maps)
        if _has_other:
            _file_dirs.add(_d)
        else:
            _safe_dirs.add(_d)
    _dir_ids = []
    _lcache = {}
    for _d in sorted(_safe_dirs, key=len):
        try:
            _did = _cloud_dir_id(cloud, _d, _lcache)
        except Exception:
            _did = None
        if _did:
            _dir_ids.append(_did)
        else:
            _file_dirs.add(_d)
    if _dir_ids:
        try:
            cloud.remove(_dir_ids)
        except Exception as e:
            log(f'整目录删除失败(回退逐文件): {e}')
            _file_dirs |= _safe_dirs
    _fallback_fids = [str(m.get('remote_file_id')) for m in all_maps if str(m.get('remote_path')) in _file_dirs and m.get('remote_file_id')]
    if _fallback_fids:
        try:
            cloud.remove(_fallback_fids)
        except Exception as e:
            log(f'逐文件删除失败: {e}')
    # 批量 D1 删除（避免逐行 HTTP 往返）
    try:
        if _del_cf_ids:
            _ph = ','.join('?' * len(_del_cf_ids))
            d1_exec(f'DELETE FROM cloud_files WHERE id IN ({_ph})', tuple(_del_cf_ids))
        if _del_dm_keys:
            _ph = ','.join('?' * len(_del_dm_keys))
            d1_exec(f'DELETE FROM danmaku_refresh WHERE item_key IN ({_ph})', tuple(_del_dm_keys))
        if _del_sync_ids:
            _ph = ','.join('?' * len(_del_sync_ids))
            d1_exec(f'DELETE FROM synced_items WHERE id IN ({_ph})', tuple(_del_sync_ids))
    except Exception as e:
        log(f'批量删除 D1 记录失败: {e}')
    for d in sorted(_del_dirs, key=lambda x: len(x), reverse=True):
        try:
            cloud.cleanup_empty_dirs(d)
        except Exception:
            pass
    if deleted:
        log(f'源 {src["name"]} 扫描已删除：删除 {deleted} 个云盘文件')
        stats['deleted'] += deleted

def write_cookie_file(content, name):
    """把 Cookie 内容写成 Netscape 格式临时文件（yt-dlp --cookies 用）。"""
    if not content:
        return None
    p = WORKDIR / f'cookies_{name}.txt'
    text = content.strip()
    if not text.startswith('# Netscape HTTP Cookie File'):
        # 是原始 Cookie 字符串（k=v; k2=v2），合成简化 Netscape 文件
        lines = ['# Netscape HTTP Cookie File', '# This is a generated file!']
        domain = {'bili': '.bilibili.com', 'youtube': '.youtube.com', 'douyin': '.douyin.com', 'tiktok': '.tiktok.com'}.get(name, '.bilibili.com')
        for pair in text.split(';'):
            pair = pair.strip()
            if '=' in pair:
                k, v = pair.split('=', 1)
                lines.append(f'{domain}\tTRUE\t/\tFALSE\t0\t{k.strip()}\t{v.strip()}')
        text = '\n'.join(lines) + '\n'
    p.write_text(text, encoding='utf-8')
    return p

_GOT_BUVID = [False]


def _ensure_buvid():
    """对齐原版完整 Cookie：缺 buvid3/buvid4 时调 finger/spi 自动获取并写入 SETTINGS（每进程一次）。
    yt-dlp 访问 www.bilibili.com/video/BVxxx 网页端点缺 buvid3 极易触发 412。
    """
    if _GOT_BUVID[0]:
        return
    _GOT_BUVID[0] = True
    if SETTINGS.get('buvid3') and SETTINGS.get('buvid4'):
        return
    try:
        r = _bili_http_get('https://api.bilibili.com/x/frontend/finger/spi', timeout=15)
        d = (r.json().get('data') or {})
        b3, b4 = str(d.get('b_3') or ''), str(d.get('b_4') or '')
        if b3 and not SETTINGS.get('buvid3'):
            SETTINGS['buvid3'] = b3
            try:
                d1_exec("INSERT INTO settings(key,value,updated_at) VALUES('buvid3',?,?) "
                        "ON CONFLICT(key) DO UPDATE SET value=excluded.value,updated_at=excluded.updated_at",
                        (json.dumps(b3), time.strftime('%Y-%m-%d %H:%M:%S')))
            except Exception:
                pass
        if b4 and not SETTINGS.get('buvid4'):
            SETTINGS['buvid4'] = b4
            try:
                d1_exec("INSERT INTO settings(key,value,updated_at) VALUES('buvid4',?,?) "
                        "ON CONFLICT(key) DO UPDATE SET value=excluded.value,updated_at=excluded.updated_at",
                        (json.dumps(b4), time.strftime('%Y-%m-%d %H:%M:%S')))
            except Exception:
                pass
        if b3 or b4:
            log('已自动补全 B站 buvid3/buvid4（防 412 风控）')
    except Exception as e:
        log(f'自动获取 buvid 失败: {str(e)[:80]}')


def bili_cookie_str():
    """组装 B 站完整 Cookie（SESSDATA 等 + 自动补全 buvid3/4），供 yt-dlp 使用。"""
    _ensure_buvid()
    parts = []
    for key, name in [('sessdata','SESSDATA'), ('bili_jct','bili_jct'), ('buvid3','buvid3'),
                      ('buvid4','buvid4'), ('dedeuserid','DedeUserID'),
                      ('dedeuserid_ck_md5','DedeUserID__ckMd5'), ('ac_time_value','ac_time_value')]:
        v = SETTINGS.get(key)
        if v:
            parts.append(f'{name}={v}')
    return '; '.join(parts)

_WBI_KEY_CACHE = {}
_CHARGE_CACHE = {}


def _bili_http_get(url, timeout=20):
    """用当前 Cookie/代理请求 B站 API；全局令牌桶限流（对齐原版 4 req/250ms）+ 412 退避重试。"""
    if requests is None:
        raise RuntimeError('requests 未安装')
    hd = {
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Safari/537.36',
        'Referer': 'https://www.bilibili.com/',
    }
    ck = bili_cookie_str()
    if ck:
        hd['Cookie'] = ck
    last = None
    for _att in range(1, 4):
        _BILI_LIMITER.acquire()
        try:
            r = requests.get(url, headers=hd, timeout=timeout)
            if r.status_code == 412:
                last = RuntimeError('B站 412 风控')
                time.sleep(3 * _att)
                continue
            return r
        except Exception as _e:
            last = _e
            time.sleep(2 * _att)
    raise last or RuntimeError('B站请求失败')


def _wbi_signed_url(path, params):
    from urllib.parse import urlencode, quote
    if 'key' not in _WBI_KEY_CACHE:
        j = _bili_http_get('https://api.bilibili.com/x/web-interface/nav').json()
        wi = (j.get('data') or {}).get('wbi_img') or {}
        raw = (wi.get('img_url', '').rsplit('/', 1)[-1].split('.')[0]
               + wi.get('sub_url', '').rsplit('/', 1)[-1].split('.')[0])
        tab = [46, 47, 18, 2, 53, 8, 23, 32, 15, 50, 10, 31, 58, 3, 45, 35, 27, 43, 5, 49, 33, 9, 42, 19,
               29, 28, 14, 39, 12, 38, 41, 13, 37, 48, 7, 16, 24, 55, 40, 61, 26, 17, 0, 1, 60, 51, 30, 4,
               22, 25, 54, 21, 56, 59, 6, 63, 57, 62, 11, 36, 20, 34, 44, 52]
        _WBI_KEY_CACHE['key'] = ''.join(raw[i] for i in tab if i < len(raw))[:32]
    p = {k: v for k, v in params.items() if v is not None and v != ''}
    p['wts'] = int(time.time())
    q = urlencode(sorted(p.items()), quote_via=quote)
    w_rid = md5(q + _WBI_KEY_CACHE['key'])
    return f'https://api.bilibili.com{path}?{q}&w_rid={w_rid}'


def _bili_enum_via_api(src, url):
    """对齐 bili-sync-up 的 B站枚举：
    - 收藏夹: /x/v3/fav/resource/list?platform=web&order=mtime&type=0&tid=0（跳过 type 21 收藏的合集 / 24 番剧）
    - 系列合集(series): /x/series/archives?only_normal=true&sort=desc（WBI 签名）
    返回 [(key, bvid)]；不适用或失败返回 None（由调用方回退 yt-dlp）。"""
    if not SETTINGS.get('bili_api_enum', True):
        return None
    t = src.get('type')
    if t not in ('favorite', 'collection'):
        return None
    _ct_ba = str(src.get('collection_type') or 'season').strip().lower()
    import re as _re_ba
    try:
        out = []
        if t == 'favorite':
            raw = str(src.get('source_id') or '')
            m = (_re_ba.search(r'media_id=(\d+)', url or '') or _re_ba.search(r'[?&]fid=(\d+)', url or '')
                 or _re_ba.search(r'/ml(\d+)', url or '') or _re_ba.search(r'(\d+)', raw))
            if not m:
                return None
            fid = m.group(1)
            for pn in range(1, 201):
                j = _bili_http_get(f'https://api.bilibili.com/x/v3/fav/resource/list?media_id={fid}&pn={pn}&ps=20&order=mtime&type=0&tid=0&platform=web').json()
                if j.get('code') not in (0, None):
                    raise RuntimeError(f"fav code {j.get('code')} {j.get('message')}")
                data = j.get('data') or {}
                medias = data.get('medias') or []
                if not medias:
                    break
                for x in medias:
                    try:
                        mt = int(x.get('type') or 0)
                    except Exception:
                        mt = 0
                    if mt in (21, 24):
                        continue
                    bv = str(x.get('bvid') or '')
                    if bv:
                        out.append(('BiliBili', bv))
                if not data.get('has_more'):
                    break
            return out
        m = _re_ba.search(r'space\.bilibili\.com/(\d+)/lists/(\d+)', url or '')
        if not m:
            return None
        mid, sid = m.group(1), m.group(2)
        for pn in range(1, 201):
            if _ct_ba == 'series':
                j = _bili_http_get(_wbi_signed_url('/x/series/archives', {
                    'mid': mid, 'series_id': sid, 'only_normal': 'true', 'sort': 'asc', 'pn': pn, 'ps': 30,
                })).json()
                if j.get('code') not in (0, None):
                    raise RuntimeError(f"series code {j.get('code')} {j.get('message')}")
                data = j.get('data') or {}
                arr = data.get('archives') or []
                pg = data.get('page') or {}
                size = int(pg.get('size') or 30)
            else:
                j = _bili_http_get(_wbi_signed_url('/x/polymer/web-space/seasons_archives_list', {
                    'mid': mid, 'season_id': sid, 'page_num': pn, 'page_size': 30,
                })).json()
                if j.get('code') not in (0, None):
                    raise RuntimeError(f"season code {j.get('code')} {j.get('message')}")
                data = j.get('data') or {}
                arr = data.get('archives') or []
                pg = data.get('page') or {}
                size = int(pg.get('page_size') or 30)
            if not arr:
                break
            for x in arr:
                bv = str(x.get('bvid') or '')
                if bv:
                    if _ct_ba != 'series':
                        # 记录 pubdate 供 SeasonHeadTailOldestFirst 判定
                        try:
                            _pd = int(x.get('pubdate') or x.get('ctime') or 0)
                        except Exception:
                            _pd = 0
                        out.append(('BiliBili', bv, _pd))
                    else:
                        out.append(('BiliBili', bv))
            try:
                total = int(pg.get('total') or 0)
            except Exception:
                total = 0
            if total and pn * size >= total:
                break
            if len(arr) < size:
                break
        # 原版 SeasonHeadTailOldestFirst：首条比末条新则反转，保证 E01=最旧
        if _ct_ba != 'series':
            try:
                if len(out) >= 2 and out[0][2] > out[-1][2]:
                    out.reverse()
            except Exception:
                pass
            out = [(k, v) for k, v, _pd in out]
        return out
    except Exception as e:
        log(f'B站API枚举报错(回退yt-dlp): {e}')
        return None


def fetch_dynamic_videos(mid, limit=100):
    """通过 B站动态 API 枚举 UP主投稿视频 BVID（use_dynamic_api）。"""
    out = []
    seen = set()
    offset = ''
    for _page in range(8):
        j = _bili_http_get(_wbi_signed_url('/x/polymer/web-dynamic/v1/feed/space',
                                            {'host_mid': str(mid), 'offset': offset, 'type': 'video'})).json()
        data = j.get('data') or {}
        for it in (data.get('items') or []):
            bvid = ((((it.get('modules') or {}).get('module_dynamic') or {}).get('major') or {})
                    .get('archive') or {}).get('bvid')
            if bvid and bvid not in seen:
                seen.add(bvid)
                out.append(bvid)
        if len(out) >= limit:
            break
        offset = data.get('offset') or ''
        if not data.get('has_more') or not offset:
            break
        time.sleep(0.4)
    return out[:limit]


def _is_charge_video(bvid):
    """检查 B站视频是否为充电专享（is_upower_exclusive）。失败按非充电处理。"""
    if bvid in _CHARGE_CACHE:
        return _CHARGE_CACHE[bvid]
    v = False
    try:
        j = _bili_http_get('https://api.bilibili.com/x/web-interface/view?bvid=' + bvid).json()
        d = j.get('data') or {}
        v = bool(d.get('is_upower_exclusive') or d.get('is_upower_play'))
    except Exception:
        v = False
    _CHARGE_CACHE[bvid] = v
    return v


_UPLOADER_FACE_CACHE = {}


def _get_uploader_face(info):
    """获取 UP主头像地址（B站 card API），带缓存；失败返回空。"""
    face = info.get('uploader_face') or info.get('uploader_thumb') or ''
    if face:
        return face
    mid = str(info.get('uploader_id') or '')
    if not mid.isdigit():
        m = __import__('re').search(r'space\.bilibili\.com/(\d+)', str(info.get('uploader_url') or ''))
        if m:
            mid = m.group(1)
    if not mid.isdigit():
        return ''
    if mid in _UPLOADER_FACE_CACHE:
        return _UPLOADER_FACE_CACHE[mid]
    face = ''
    try:
        j = _bili_http_get('https://api.bilibili.com/x/web-interface/card?mid=' + mid).json()
        face = ((j.get('data') or {}).get('card') or {}).get('face') or ''
    except Exception:
        face = ''
    _UPLOADER_FACE_CACHE[mid] = face
    return face


_BILI_VIEW_CACHE = {}


_BILI_SIGN_CACHE = {}


_COLLECTION_META_CACHE = {}


def _fetch_collection_meta(src):
    """对齐原版 workflow.rs:107 fetch_collection_cover_url + client.rs:933 get_user_collections：
    调 /x/polymer/web-space/seasons_series_list?mid=<mid>&page_num=1&page_size=30&web_location=333.1387，
    按 meta.season_id / meta.series_id 匹配，返回
    {name, cover, horizontal_cover, square_cover, description, total, ptime, link, mid, sid, type}。
    失败返回 {}（由调用方回退首视频信息）。
    """
    import re as _re_cm
    src = src or {}
    if str(src.get('type') or '') != 'collection':
        return {}
    sid_raw = str(src.get('source_id') or '')
    m = _re_cm.search(r'space\.bilibili\.com/(\d+)/lists/(\d+)', sid_raw) or _re_cm.match(r'^(\d+):(\d+)$', sid_raw)
    if m:
        mid, sid = m.group(1), m.group(2)
    else:
        mid, sid = '', _re_cm.search(r'(\d+)$', sid_raw).group(1) if _re_cm.search(r'(\d+)$', sid_raw) else ''
    if not sid:
        return {}
    key = (mid, sid)
    if key in _COLLECTION_META_CACHE:
        return _COLLECTION_META_CACHE[key]
    meta = {'mid': mid, 'sid': sid, 'type': str(src.get('collection_type') or 'season')}
    try:
        if mid:
            # 原版 client.rs:895 降级：page_size 30 可能 -400，依次 20/10
            for ps in (30, 20, 10):
                found = None
                for page in range(1, 6):
                    u = _wbi_signed_url('/x/polymer/web-space/seasons_series_list', {
                        'mid': mid, 'page_num': page, 'page_size': ps, 'web_location': '333.1387',
                    })
                    try:
                        j = _bili_http_get(u, timeout=20).json()
                    except Exception:
                        break
                    if j.get('code') != 0:
                        break
                    d = j.get('data') or {}
                    il = d.get('items_lists') or {}
                    for grp, ctype in ((il.get('seasons_list') or [], 'season'), (il.get('series_list') or [], 'series')):
                        for it in grp:
                            mm = it.get('meta') or {}
                            if str(mm.get('season_id') or '') == sid or str(mm.get('series_id') or '') == sid:
                                found = (mm, it, ctype)
                                break
                        if found:
                            break
                    if found:
                        break
                    if not (il.get('seasons_list') or il.get('series_list')):
                        break
                if found:
                    mm, it, ctype = found
                    meta['name'] = str(mm.get('name') or '').strip()
                    meta['description'] = str(mm.get('description') or '').strip()
                    meta['total'] = int(mm.get('total') or 0)
                    meta['ptime'] = int(mm.get('ptime') or 0)
                    meta['type'] = ctype
                    # 原版优先级：根级 cover > meta.cover > meta.square_cover > meta.horizontal_cover
                    meta['cover'] = str(it.get('cover') or mm.get('cover') or mm.get('square_cover') or mm.get('horizontal_cover') or '').strip()
                    meta['horizontal_cover'] = str(mm.get('horizontal_cover') or it.get('horizontal_cover') or '').strip()
                    meta['square_cover'] = str(mm.get('square_cover') or '').strip()
                    break
    except Exception as e:
        log(f'合集元数据获取失败({src.get("name")}): {str(e)[:100]}')
    meta['link'] = (f'https://space.bilibili.com/{mid}/lists/{sid}?type={meta["type"]}'
                    if mid else f'https://space.bilibili.com/lists/{sid}?type={meta["type"]}')
    _COLLECTION_META_CACHE[key] = meta
    return meta


def _get_uploader_sign(mid):
    mid = str(mid or '').strip()
    if not mid:
        return ''
    if mid in _BILI_SIGN_CACHE:
        return _BILI_SIGN_CACHE[mid]
    sign = ''
    try:
        j = _bili_http_get('https://api.bilibili.com/x/web-interface/card?mid=' + mid, timeout=20).json()
        d = (j.get('data') or {}).get('card') or {}
        sign = str(d.get('sign') or '').strip()
    except Exception:
        sign = ''
    _BILI_SIGN_CACHE[mid] = sign
    return sign


def _enrich_bili_info(info):
    """用 B站 view/tag API 补全 yt-dlp info 缺的元数据（失败忽略）。"""
    import re as _re_ei
    bvid = str(info.get('id') or '')
    # 多P id 是 BVxxx_pN，view API 只认纯BV，必须剥离
    _m = _re_ei.match(r'^(BV[0-9A-Za-z]{10})_p\d+$', bvid)
    if _m:
        bvid = _m.group(1)
    d = {}
    if bvid.startswith('BV'):
        if bvid in _BILI_VIEW_CACHE:
            d = _BILI_VIEW_CACHE[bvid]
        else:
            try:
                j = _bili_http_get('https://api.bilibili.com/x/web-interface/view?bvid=' + bvid).json()
                d = j.get('data') or {}
            except Exception:
                d = {}
            _BILI_VIEW_CACHE[bvid] = d
    if d:
        owner = d.get('owner') or {}
        if not info.get('uploader_face') and owner.get('face'):
            info['uploader_face'] = owner['face']
        if not info.get('uploader_id') and owner.get('mid'):
            info['uploader_id'] = owner['mid']
        if not info.get('uploader') and owner.get('name'):
            info['uploader'] = owner['name']
        if not info.get('uploader_sign') and owner.get('mid'):
            _sg = _get_uploader_sign(owner.get('mid'))
            if _sg:
                info['uploader_sign'] = _sg
        if not info.get('categories') and d.get('tname'):
            info['categories'] = [d.get('tname')]
        if not info.get('tagline') and d.get('dynamic'):
            info['tagline'] = d.get('dynamic')
        if not info.get('ugc_season') and isinstance(d.get('ugc_season'), dict) and d['ugc_season'].get('id'):
            _ug = d['ugc_season']
            _eps_order = []
            try:
                for _sec in (_ug.get('sections') or []):
                    for _ep in (_sec.get('episodes') or []):
                        _eb = str(_ep.get('bvid') or '')
                        if _eb:
                            _eps_order.append(_eb)
                info['ugc_season'] = {'id': _ug.get('id'), 'title': _ug.get('title') or '', 'episodes': _eps_order}
                for _i, _eb in enumerate(_eps_order, 1):
                    if _eb == bvid:
                        info['ugc_season_episode'] = _i
                        break
            except Exception:
                info['ugc_season'] = {'id': _ug.get('id'), 'title': _ug.get('title') or ''}
            if not info.get('series') and _ug.get('title'):
                info['series'] = _ug.get('title')
        if d.get('title') and not info.get('title'):
            info['title'] = d.get('title')
        if d.get('pic') and not info.get('thumbnail'):
            info['thumbnail'] = d.get('pic')
        if d.get('pubdate') not in (None, ''):
            try:
                _pd = int(d.get('pubdate'))
                if not info.get('timestamp'):
                    info['timestamp'] = _pd
                if not info.get('upload_date'):
                    info['upload_date'] = time.strftime('%Y%m%d', time.gmtime(_pd + 28800))
            except Exception:
                pass
        if d.get('duration') not in (None, '') and not info.get('duration'):
            info['duration'] = d.get('duration')
        if d.get('staff') and not info.get('staff'):
            info['staff'] = d.get('staff')
        if d.get('desc') and (not info.get('description') or str(info.get('description')).strip() in ('-', '—', '无')):
            info['description'] = d.get('desc')
        if d.get('is_upower_exclusive') or d.get('is_upower_play'):
            info['is_charge_video'] = True
        stat = d.get('stat') or {}
        for key, src in (('view_count', 'view'), ('like_count', 'like'), ('coin_count', 'coin'),
                         ('favorite_count', 'favorite'), ('repost_count', 'share'),
                         ('comment_count', 'reply'), ('danmaku_count', 'danmaku')):
            if info.get(key) in (None, '', 0) and stat.get(src) is not None:
                info[key] = stat[src]
        # 标签（/x/tag/archive/tags）
        if not info.get('tags'):
            try:
                time.sleep(0.2)
                tj = _bili_http_get('https://api.bilibili.com/x/tag/archive/tags?bvid=' + bvid).json()
                tl = []
                for x in (tj.get('data') or []):
                    if isinstance(x, dict):
                        nm = x.get('tag_name') or x.get('name')
                        if nm:
                            tl.append(str(nm))
                    elif isinstance(x, str):
                        tl.append(x)
                if tl:
                    info['tags'] = tl
            except Exception:
                pass
    try:
        _enrich_bangumi_info(info)
    except Exception:
        pass
    return info


_FAV_TIME_CACHE = {}


def _fetch_fav_time_map(src):
    """收藏夹/稍后再看：bvid -> fav_time(epoch)。返回 dict，失败空。"""
    import re as _re_f
    t = src.get('type')
    raw = str(src.get('source_id') or '')
    key = f'{t}:{raw}'
    if key in _FAV_TIME_CACHE:
        return _FAV_TIME_CACHE[key]
    out = {}
    try:
        if t == 'favorite':
            m = (_re_f.search(r'media_id=(\d+)', raw) or _re_f.search(r'[?&]fid=(\d+)', raw)
                 or _re_f.search(r'/ml(\d+)', raw) or _re_f.search(r'^(\d+)$', raw))
            if not m:
                _FAV_TIME_CACHE[key] = out
                return out
            mid = m.group(1)
            for pn in range(1, 51):
                j = _bili_http_get(f'https://api.bilibili.com/x/v3/fav/resource/list?media_id={mid}&pn={pn}&ps=20&platform=web&order=mtime').json()
                data = j.get('data') or {}
                medias = data.get('medias') or []
                for _m in medias:
                    bv = str(_m.get('bvid') or '')
                    ft = _m.get('fav_time')
                    if bv and ft:
                        out[bv] = int(ft)
                try:
                    has_more = bool(data.get('has_more'))
                except Exception:
                    has_more = len(medias) >= 20
                if not medias or not has_more or len(medias) < 20:
                    break
        elif t == 'watch_later':
            j = _bili_http_get('https://api.bilibili.com/x/v2/history/toview?pn=1&ps=100').json()
            for _m in ((j.get('data') or {}).get('list') or []):
                bv = str(_m.get('bvid') or '')
                at = _m.get('add_at') or _m.get('fav_time')
                if bv and at:
                    out[bv] = int(at)
    except Exception:
        pass
    _FAV_TIME_CACHE[key] = out
    return out


def _enrich_favorite_time(src, infos):
    if src.get('type') not in ('favorite', 'watch_later'):
        return
    if str(SETTINGS.get('nfo_time_type') or 'favtime') != 'favtime':
        return
    mp = _fetch_fav_time_map(src)
    if not mp:
        return
    for jf, info in infos:
        bv = str(info.get('id') or '')
        ts = mp.get(bv)
        if not ts:
            continue
        try:
            info['fav_time'] = time.strftime('%Y%m%d', time.gmtime(int(ts) + 28800))
            info['fav_time_full'] = time.strftime('%Y-%m-%d %H:%M:%S', time.gmtime(int(ts) + 28800))
            try:
                jf.write_text(json.dumps(info, ensure_ascii=False), encoding='utf-8')
            except Exception:
                pass
        except Exception:
            pass


_BANGUMI_SEASON_CACHE = {}
_BANGUMI_PREVIEW_CACHE = {}


def _enrich_bangumi_info(info):
    """番剧 info 补充 season API 的评分/竖版封面/staff/系列标题。"""
    sid = str(info.get('season_id') or '').strip()
    if not sid:
        return
    d = _BANGUMI_SEASON_CACHE.get(sid)
    if d is None:
        try:
            j = _bili_http_get('https://api.bilibili.com/pgc/view/web/season?season_id=' + sid).json()
            d = j.get('result') or j.get('data') or {}
        except Exception:
            d = {}
        _BANGUMI_SEASON_CACHE[sid] = d
    if not d:
        return
    try:
        pids = set()
        def _scan_eps(lst, _pids=pids):
            if not isinstance(lst, list):
                return
            for ep in lst:
                if not isinstance(ep, dict):
                    continue
                try:
                    if int(ep.get('section_type') or 0) == 1 and ep.get('id') is not None:
                        _pids.add(str(ep.get('id')))
                except Exception:
                    pass
                for k in ('episodes', 'section'):
                    if isinstance(ep.get(k), list):
                        _scan_eps(ep.get(k))
        _scan_eps(d.get('episodes'))
        for sec in (d.get('section') or []):
            if isinstance(sec, dict):
                try:
                    if int(sec.get('section_type') or 0) == 1:
                        for ep in (sec.get('episodes') or []):
                            if isinstance(ep, dict) and ep.get('id') is not None:
                                pids.add(str(ep.get('id')))
                except Exception:
                    pass
                _scan_eps(sec.get('episodes'))
        ms = d.get('main_section')
        if isinstance(ms, dict):
            try:
                if int(ms.get('section_type') or 0) == 1:
                    for ep in (ms.get('episodes') or []):
                        if isinstance(ep, dict) and ep.get('id') is not None:
                            pids.add(str(ep.get('id')))
            except Exception:
                pass
            _scan_eps(ms.get('episodes'))
        if pids:
            _BANGUMI_PREVIEW_CACHE[str(sid)] = pids
            if str(info.get('id') or '') in pids:
                info['is_preview'] = True
    except Exception:
        pass
    try:
        rt = d.get('rating') or {}
        if rt.get('score') not in (None, '', 0) and not info.get('rating_score'):
            info['rating_score'] = rt.get('score')
            if rt.get('count'):
                info['rating_count'] = rt.get('count')
        if d.get('cover') and not info.get('portrait_cover'):
            info['portrait_cover'] = d.get('cover')
        if d.get('title') and not info.get('series'):
            info['series'] = d.get('title')
        if d.get('staff') and not info.get('staff'):
            st = d.get('staff')
            if isinstance(st, dict):
                st = [st]
            if isinstance(st, list) and st:
                info['staff'] = st
    except Exception:
        pass


_PAGELIST_CACHE = {}


def _bili_pagelist_count(bvid):
    bvid = str(bvid or '')
    if not bvid:
        return 1
    if bvid in _PAGELIST_CACHE:
        return _PAGELIST_CACHE[bvid]
    n = 1
    try:
        j = _bili_http_get('https://api.bilibili.com/x/player/pagelist?bvid=' + bvid).json()
        data = j.get('data') or []
        if isinstance(data, list) and data:
            n = len(data)
    except Exception:
        n = 1
    _PAGELIST_CACHE[bvid] = n
    return n


def _ugc_page_offset(info):
    """UGC合集内多P视频的页级集号偏移 = 合集内前面所有视频的分页数之和。"""
    import re as _re_p
    ug = info.get('ugc_season') if isinstance(info.get('ugc_season'), dict) else {}
    eps = ug.get('episodes') or []
    cur = _re_p.sub(r'_p\d+$', '', str(info.get('id') or ''))
    try:
        idx = eps.index(cur)
    except Exception:
        idx = 0
    return sum(_bili_pagelist_count(str(b)) for b in eps[:idx])


def src_credential(src, platform):
    """取该源专用凭证，没有则用全局设置。"""
    prop = src.get('property') or {}
    if isinstance(prop, str):
        try:
            prop = json.loads(prop)
        except Exception:
            prop = {}
    return (prop.get('credential') or '').strip()

def template_to_ytdlp(tpl):
    """把 bili-sync-up 的 {{变量}} 模板转成 yt-dlp 的 %(字段)s 输出模板。
    支持 {{pubtime|%Y-%m-%d}} 日期格式（未指定时用 time_format 设置）。"""
    if not tpl:
        return '%(title)s.%(ext)s'
    mapping = {
        'upper_name': '%(uploader)s',
        'title': '%(title)s',
        'show_title': '%(series,title)s',
        'series_title': '%(series,title)s',
        'bvid': '%(id)s',
        'pid': '%(playlist_index|1)d',
        'pid_pad': '%(playlist_index|1)02d',
        'ptitle': '%(title)s',
        'long_title': '%(title)s',
        'season': '%(season_number|1)d',
        'season_pad': '%(season_number|1)02d',
        'episode': '%(episode_number,playlist_index|1)d',
        'episode_pad': '%(episode_number,playlist_index|1)02d',
        'upper_mid': '%(channel_id)s',
        'studio': '%(uploader)s',
        'actors': '%(uploader)s',
        'category': '%(categories,0|)s',
        'resolution': '%(resolution|)s',
        'ep_id': '%(id)s',
        'season_id': '%(season_id|)s',
        'year': '%(upload_date>%Y)s',
    }
    import re
    # yt-dlp 输出模板不支持条件块：默认按不满足处理（如 is_multi_page）
    tpl = re.sub(r'\{\{#if [^}]+\}\}.*?\{\{/if\}\}', '', tpl, flags=re.S)
    def repl(m):
        raw = m.group(1).strip()
        parts = raw.split('|', 1)
        base = parts[0].strip()
        fmt = parts[1].strip() if len(parts) > 1 and parts[1].strip() else None
        if base in ('pubtime', 'fav_time'):
            f = fmt or (SETTINGS.get('time_format') or '%Y%m%d%H%M%S')
            if base == 'pubtime' and ('%H' in f or '%M' in f or '%S' in f):
                # 原版 pubtime 用B站API的秒级pubdate(北京时间)；upload_date只有日期精度会补000000。
                # yt-dlp timestamp 是Unix秒，+28800 转北京时间。
                return f'%(timestamp+28800>{f})s'
            return f'%(upload_date>{f})s'
        return mapping.get(base, '')
    t = re.sub(r'\{\{([^}]+)\}\}', repl, tpl)
    t = t.replace('//', '/').strip('/')
    return t + '.%(ext)s'

def quality_to_format(src=None):
    """把 bili-sync-up 风格的质量设置转成 yt-dlp format 选择器。
    源级 filter_option（JSON）可覆盖全局设置（max_quality/min_quality/codecs/no_hdr...）。"""
    fo = {}
    if src:
        raw = src.get('filter_option')
        if isinstance(raw, str) and raw.strip():
            try:
                fo = json.loads(raw)
            except Exception:
                fo = {}
        elif isinstance(raw, dict):
            fo = raw
        if not isinstance(fo, dict):
            fo = {}

    def _pick(*names, default=None):
        for n in names:
            if n in fo and fo.get(n) is not None and fo.get(n) != '':
                return fo[n]
        for n in names:
            v = SETTINGS.get(n)
            if v is not None and v != '':
                return v
        return default

    manual = str(_pick('ytdlp_format', default='')).strip()
    if manual:
        return manual
    def _norm_q(v):
        st = str(v or '').strip().lower().replace('quality', '')
        return {'dolby': '4k', 'hdr': '4k', '1080p60': '1080p', '1080pplus': '1080p',
                'airepair': '1080p', 'hi-res': 'hires'}.get(st, st)
    vmax = _norm_q(_pick('video_max_quality', 'max_quality', default='8k'))
    vmin = _norm_q(_pick('video_min_quality', 'min_quality', default='360p'))
    amax = _norm_q(_pick('audio_max_quality', default='hires'))
    amin = _norm_q(_pick('audio_min_quality', default='64k'))
    codec = _pick('codec_priority', 'codecs', default='avc_hev_av1')
    # 高度映射
    hmax = {'8k': 4320, '4k': 2160, '1080p': 1080, '720p': 720, '480p': 480, '360p': 360}.get(str(vmax).lower(), 1080)
    hmin = {'360p': 360, '480p': 480, '720p': 720, '1080p': 1080, '4k': 2160}.get(str(vmin).lower(), 360)
    # 编解码器优先级（支持字符串 "avc_hev_av1" 或数组 ["AVC","HEV","AV1"]）
    def _codec_tokens(v):
        if isinstance(v, (list, tuple)):
            raw = [str(x).lower() for x in v]
        else:
            raw = str(v).lower().replace(',', '_').split('_')
        alias = {'avc': 'avc', 'avc1': 'avc', 'hev': 'hev', 'hevc': 'hev', 'h265': 'hev', 'av1': 'av01', 'av01': 'av01'}
        out = []
        for tok in raw:
            m = alias.get(tok)
            if m and m not in out:
                out.append(m)
        return out or ['avc', 'hev', 'av01']
    codec_order = _codec_tokens(codec)
    no_dolby_video = bool(_pick('no_dolby_video', default=False))
    no_dolby_audio = bool(_pick('no_dolby_audio', default=False))
    no_hdr = bool(_pick('no_hdr', default=False))
    no_hires = bool(_pick('no_hires', default=False))
    # 视频选择器：按高度范围 + 编码优先级（yt-dlp 过滤器需分开写 [a][b]）
    # 禁用HDR/杜比时，所有候选（含最终兜底）都必须带约束，否则会回退到HDR/杜比版本。
    _vdr = ''
    if no_hdr or no_dolby_video:
        _vdr = '[dynamic_range=SDR]'  # SDR 同时排除了 HDR 与 Dolby Vision
    vparts = []
    for c in codec_order:
        base = f'bestvideo[height>={hmin}][height<={hmax}][vcodec^={c}]'
        vparts.append(base + _vdr if _vdr else base)
    vparts.append(f'bestvideo[height>={hmin}][height<={hmax}]' + _vdr if _vdr else f'bestvideo[height>={hmin}][height<={hmax}]')
    vparts.append('bestvideo' + _vdr if _vdr else 'bestvideo')
    vsel = '/'.join(vparts)
    # 音频选择器
    aparts = []
    abmin = {'64k': 64, '128k': 128, '192k': 192, '320k': 320}.get(str(amin), 64)
    _no_da = '[acodec!=ec-3][acodec!=ac-3]' if no_dolby_audio else ''
    if not no_hires:
        aparts.append('bestaudio[acodec=flac]' + _no_da)
        aparts.append('bestaudio[acodec^=mp4a]' + _no_da)
    abitrate = {'hires': 0, '320k': 320, '192k': 192, '128k': 128, '64k': 64}.get(str(amax), 0)
    if abitrate:
        aparts.append(f'bestaudio[abr<={abitrate}][abr>={abmin}]' + _no_da)
    aparts.append(f'bestaudio[abr>={abmin}]' + _no_da)
    aparts.append('bestaudio' + _no_da)
    aparts = list(dict.fromkeys(aparts))
    # 关键：yt-dlp 中 + 优先级高于 /。"v1/v2+audio" 会让 v1 变成纯视频(无音轨)→没声音。
    # 正确做法：每个视频候选都 + 一个音频组。yt-dlp 支持方括号字段里的列表，
    # 这里用 bestaudio 单选择器作主音频（原版也是先定视频质量再配最佳音频），
    # 并保留音频格式偏好作为音频侧的回退顺序。
    # 构造：v1+bestaudio/v2+bestaudio/.../v1+audioPref/v2+audioPref/.../best
    _ap_main = 'bestaudio' + _no_da
    combos = []
    # 按视频优先级分组：每个视频候选内部先试音频偏好(flac/mp4a/码率约束)，
    # 最后才是 bestaudio 兜底。这样音频质量配置生效，且每个组合都保证 视频+音频。
    for vp in vparts:
        for ap in aparts:
            if ap != _ap_main:
                combos.append(f'{vp}+{ap}')
        combos.append(f'{vp}+{_ap_main}')
    combos.append('best')
    seen = set(); out = []
    for c in combos:
        if c not in seen:
            seen.add(c); out.append(c)
    return '/'.join(out)

def download_subtitles_api(info, out_base, src=None):
    """对齐 bili-sync-up：用 B站 WBI API 下载字幕，生成 SRT sidecar。
    返回 (生成文件列表, pending_ai)。out_base 是不带扩展名的媒体基础路径(Path)。
    """
    import subtitle as _sub
    created = []
    bvid = str(info.get('id') or '')
    import re as _re_sa
    _m = _re_sa.match(r'^(BV[0-9A-Za-z]{10})_p(\d+)$', bvid)
    if _m:
        bvid = _m.group(1)
    if not bvid.startswith('BV'):
        return created, False
    # 1) 拿 aid/cid：优先 info.json，否则 view API
    aid = info.get('aid') or info.get('__aid')
    cid = info.get('cid')
    if not aid or not cid:
        try:
            vj = _bili_http_get(f'https://api.bilibili.com/x/web-interface/view?bvid={bvid}', timeout=20).json()
            vd = vj.get('data') or {}
            aid = aid or vd.get('aid')
            pages = vd.get('pages') or []
            if not cid and pages:
                # 多P：取信息里的分P序号
                try:
                    pidx = int(_m.group(2)) if _m else int(info.get('playlist_index') or 1)
                except Exception:
                    pidx = 1
                cid = pages[min(max(pidx, 1), len(pages)) - 1].get('cid')
        except Exception:
            pass
    if not cid:
        return created, False
    # 2) WBI 字幕列表 API
    try:
        params = {'cid': str(cid), 'aid': str(aid or '')}
        if bvid.startswith('BV'):
            params['bvid'] = bvid
        url = _wbi_signed_url('/x/player/wbi/v2', params)
        j = _bili_http_get(url, timeout=30).json()
        if j.get('code') != 0:
            return created, False
        d = j.get('data') or {}
    except Exception:
        return created, False
    login_required = bool(d.get('need_login_subtitle'))
    sub_data = d.get('subtitle')
    if not sub_data:
        return created, (login_required and bool((src or {}).get('download_ai_subtitle')))
    raw = sub_data.get('subtitles') or []
    if not isinstance(raw, list):
        return created, False
    # 3) 选轨
    dl_ai = bool((src or {}).get('download_ai_subtitle', SETTINGS.get('download_ai_subtitle', True)))
    ai_lang = str((src or {}).get('ai_subtitle_language') or SETTINGS.get('ai_subtitle_language') or 'zh-CN')
    selected = _sub.select_subtitles(raw, download_ai=dl_ai, ai_language=ai_lang)
    pending_ai = login_required and dl_ai and not any(x[2] for x in selected)
    # 4) 下载每轨 body + 生成 SRT
    def _http_text(u):
        return _bili_http_get(u, timeout=30).text
    bodies = []
    for lan, url, is_ai in selected:
        body = _sub.fetch_subtitle_json(_http_text, url)
        if body is None:
            continue
        cues = _sub.body_to_cues(body)
        if not cues:
            continue
        bodies.append((lan, is_ai, cues))
    # 5) 双语合并（配置 primary+secondary）
    pair = _sub.parse_bilingual_pair(ai_lang)
    if pair and len(bodies) >= 2:
        pri, sec = pair
        def pick(lang):
            for _lan, _is_ai, _cues in bodies:
                if _sub.language_matches(_lan, lang):
                    return _cues
            return None
        pc, sc = pick(pri), pick(sec)
        if pc and sc:
            merged = _sub.merge_bilingual(pc, sc, sec)
            if merged:
                from pathlib import Path as _P
                bipath = _P(str(out_base)).with_suffix('.zh-CN.bilingual.srt')
                try:
                    bipath.write_text(merged, encoding='utf-8')
                    created.append(bipath)
                except Exception:
                    pass
    # 6) 单轨写盘
    for lan, is_ai, cues in bodies:
        try:
            sp = _sub.sidecar_path(out_base, lan, is_ai)
            sp.write_text(_sub.render_srt(cues), encoding='utf-8')
            created.append(sp)
        except Exception:
            pass
    return created, pending_ai


def normalize_source_url(src):
    """把源配置规范化为 yt-dlp 可识别的 URL（支持纯 mid / media_id / ss号 等输入）。"""
    url = (src.get('source_id') or '').strip()
    t = src.get('type')
    if t == 'watch_later' and not url:
        return 'https://www.bilibili.com/watchlater/'
    if not url:
        return url
    if url.startswith('http://') or url.startswith('https://'):
        import re as _re2
        if t == 'collection' and 'space.bilibili.com' in url and '/lists/' in url:
            _ct2 = str(src.get('collection_type') or 'season').strip().lower()
            if _ct2 not in ('season', 'series'):
                _ct2 = 'season'
            if _re2.search(r'([?&])type=[^&]*', url):
                url = _re2.sub(r'([?&])type=[^&]*', r'\1type=' + _ct2, url)
            elif _ct2 != 'season':
                url = url + ('&' if '?' in url else '?') + 'type=' + _ct2
        return url
    import re as _re
    if t == 'submission':
        m = _re.match(r'^(\d+)$', url)
        if m:
            return f'https://space.bilibili.com/{m.group(1)}/video'
    if t == 'favorite':
        m = _re.match(r'^(\d+)$', url)
        if m:
            return f'https://www.bilibili.com/medialist/detail/ml{m.group(1)}'
    if t == 'bangumi':
        m = _re.match(r'^ss(\d+)$', url, _re.I)
        if m:
            return f'https://www.bilibili.com/bangumi/play/ss{m.group(1)}'
        m = _re.match(r'^ep(\d+)$', url, _re.I)
        if m:
            return f'https://www.bilibili.com/bangumi/play/ep{m.group(1)}'
        m = _re.match(r'^md(\d+)$', url, _re.I)
        if m:
            return f'https://www.bilibili.com/bangumi/media/md{m.group(1)}'
        m = _re.match(r'^(\d+)$', url)
        if m:
            return f'https://www.bilibili.com/bangumi/play/ss{m.group(1)}'
    if t == 'manga':
        m = _re.search(r'mc(\d+)', url, _re.I) or _re.match(r'^(\d+)$', url)
        if m:
            return f'https://manga.bilibili.com/detail/mc{m.group(1)}'
        return url
    if t == 'pugv':
        m = (_re.search(r'[?&]season_id=(\d+)', url) or _re.search(r'/cheese/play/ss(\d+)', url)
             or _re.search(r'/cheese/(\d+)', url) or _re.match(r'^ss(\d+)$', url, _re.I)
             or _re.match(r'^(\d+)$', url))
        if m:
            return f'https://www.bilibili.com/cheese/play/ss{m.group(1)}'
        return url
    if t == 'collection':
        _ct = str(src.get('collection_type') or 'season').strip().lower()
        if _ct not in ('season', 'series'):
            _ct = 'season'
        m = _re.match(r'^(\d+)[:,](\d+)$', url)
        if m:
            return f'https://space.bilibili.com/{m.group(1)}/lists/{m.group(2)}?type={_ct}'
        if 'space.bilibili.com' in url and '/lists/' in url:
            if _re.search(r'([?&])type=[^&]*', url):
                url = _re.sub(r'([?&])type=[^&]*', lambda mm: mm.group(1) + 'type=' + _ct, url)
            elif _ct != 'season':
                url = url + ('&' if '?' in url else '?') + 'type=' + _ct
        return url
    return url


def _bangumi_preview_exclude_items(url):
    """返回需要从 yt-dlp 番剧播放列表排除的 1-based 索引列表（预告 section_type=1）。
    依赖 B站 API；失败返回 []，不影响正常下载。"""
    import re as _re_b
    m = _re_b.search(r'/ss(\d+)', str(url or ''))
    if not m:
        return []
    sid = m.group(1)
    try:
        # yt-dlp 枚举顺序来源：pgc/web/season/section main_section.episodes
        j = _bili_http_get(f'https://api.bilibili.com/pgc/web/season/section?season_id={sid}').json()
        eps = (((j.get('result') or {}).get('main_section') or {}).get('episodes') or [])
        if not eps:
            return []
        v = _bili_http_get(f'https://api.bilibili.com/pgc/view/web/season?season_id={sid}').json()
        d = v.get('result') or v.get('data') or {}
        pids = set()
        def _scan(lst):
            if not isinstance(lst, list):
                return
            for ep in lst:
                if not isinstance(ep, dict):
                    continue
                try:
                    if int(ep.get('section_type') or 0) == 1 and ep.get('id') is not None:
                        pids.add(str(ep.get('id')))
                except Exception:
                    pass
                for k in ('episodes', 'section'):
                    if isinstance(ep.get(k), list):
                        _scan(ep.get(k))
        _scan(d.get('episodes'))
        for sec in (d.get('section') or []):
            if isinstance(sec, dict):
                _scan(sec.get('episodes'))
        ms = d.get('main_section')
        if isinstance(ms, dict):
            _scan(ms.get('episodes'))
        if not pids:
            return []
        return [i + 1 for i, ep in enumerate(eps) if isinstance(ep, dict) and str(ep.get('id')) in pids]
    except Exception:
        return []


def _compress_index_ranges(idxs, total):
    keep = [i for i in range(1, total + 1) if i not in set(idxs)]
    if not keep:
        return ''
    parts = []
    start = prev = keep[0]
    for x in keep[1:]:
        if x == prev + 1:
            prev = x
            continue
        parts.append(f'{start}-{prev}' if start != prev else str(start))
        start = prev = x
    parts.append(f'{start}-{prev}' if start != prev else str(start))
    return ','.join(parts)


def _image_post_note(src, platform):
    if platform in ('抖音', 'TikTok'):
        if src.get('generate_image_post_video'):
            log(f'{platform}图文作品：generate_image_post_video 已开启，yt-dlp 将下载图集；幻灯片合成需外部工具')
        else:
            log(f'{platform}图文作品：generate_image_post_video 关闭，仅保留图集原图')


def _parse_selected_videos(src):
    """返回 (是否启用选择模式, BVID列表)。对齐原版 get_selected_videos：
    JSON 数组 [] 也算启用（表示不选历史、只追新）；None/空串表示未启用（全量）。"""
    sel_v = (src or {}).get('selected_videos')
    if sel_v is None:
        return (False, [])
    if isinstance(sel_v, list):
        return (True, [str(x).strip() for x in sel_v if str(x).strip()])
    if isinstance(sel_v, str):
        t = sel_v.strip()
        if not t:
            return (False, [])
        try:
            v = json.loads(t)
            if isinstance(v, list):
                return (True, [str(x).strip() for x in v if str(x).strip()])
        except Exception:
            return (True, [x.strip() for x in t.replace('\n', ',').split(',') if x.strip()])
        return (True, [])
    return (False, [])


def _is_new_since_source_created(src, pub_ts):
    """对齐原版 utils/model.rs:456：视频发布时间 > 源创建时间 = 新投稿，自动放行。"""
    if pub_ts in (None, ''):
        return False
    try:
        pub_ts = float(pub_ts)
    except Exception:
        return False
    ca = str((src or {}).get('created_at') or '').strip()
    if not ca:
        return False
    try:
        if 'T' in ca:
            import datetime as _dt
            created = _dt.datetime.fromisoformat(ca.replace('Z', '+00:00')).timestamp()
        else:
            import datetime as _dt
            created = _dt.datetime.strptime(ca[:19], '%Y-%m-%d %H:%M:%S').replace(tzinfo=_dt.timezone(_dt.timedelta(hours=8))).timestamp()
        return pub_ts > created
    except Exception:
        return False


def _selected_videos_allowed(src, bvid, pub_ts=None):
    """对齐原版选择性下载：未启用选择模式→全放行；启用→新视频自动放行，历史按列表。"""
    enabled, sel = _parse_selected_videos(src)
    if not enabled:
        return True
    if _is_new_since_source_created(src, pub_ts):
        return True
    return str(bvid) in sel


def ytdlp_cmd(src, out, platform, fmt, large_active=False):
    """构造 yt-dlp 命令，带凭证/增量/参数。"""
    url = normalize_source_url(src)
    prop = src.get('property') or {}
    if isinstance(prop, str):
        try:
            prop = json.loads(prop)
        except Exception:
            prop = {}
    # 是否处理整个播放列表
    is_list = src.get('type') in ('submission', 'favorite', 'watch_later', 'collection', 'youtube', 'bangumi', 'pugv', 'manga')
    # 增量：从 D1 加载已同步 ID 生成 archive 文件
    archive = load_archive_from_d1(src['id'])
    # 命名模板对齐 bili-sync-up：文件夹=video_name，文件名=page_name
    video_tpl = (SETTINGS.get('video_name') or '{{upper_name}}').strip()
    page_tpl = (SETTINGS.get('page_name') or '{{pubtime}}-{{bvid}}').strip()
    _stype = src.get('type')
    if _stype == 'bangumi':
        page_tpl = (SETTINGS.get('bangumi_name') or 'S{{season_pad}}E{{pid_pad}}').strip()
        _fs = (SETTINGS.get('folder_structure') or 'Season {{season_pad}}').strip()
        _bf = (SETTINGS.get('bangumi_folder_name') or '{{title}}').strip()
        _sel = src.get('selected_seasons')
        _has_sel = False
        if _sel:
            if isinstance(_sel, list):
                _has_sel = len(_sel) > 0
            elif isinstance(_sel, str) and _sel.strip() not in ('', '[]'):
                _has_sel = True
        if SETTINGS.get('bangumi_use_season_structure', True):
            video_tpl = '{{show_title}}/' + _fs
        elif src.get('download_all_seasons') or _has_sel:
            video_tpl = _bf + '/' + _fs
        else:
            video_tpl = _bf
    elif _stype == 'collection':
        _mode = str(SETTINGS.get('collection_folder_mode') or 'unified').strip().lower()
        _cname = __import__('re').sub(r'[\\/:*?"<>|]', '_', str(src.get('name') or '合集')).replace('%', '%%').strip() or '合集'
        _cu = (SETTINGS.get('collection_unified_name') or 'S01E{{episode_pad}}{{#if is_multi_page}}P{{pid_pad}}{{/if}} - {{title}}').strip()
        # 对齐原版 workflow.rs:5056-5065：合集源不走全局 up_seasonal 归并，
        # 只有源级 collection_aggregate_enabled 才启用同UP聚合；否则保持独立合集目录。
        if src.get('collection_aggregate_enabled'):
            video_tpl = '{{upper_name}}/{{upper_name}}合集'
            page_tpl = _cu
        elif _mode in ('unified', 'up_seasonal'):
            video_tpl = _cname
            page_tpl = _cu
        elif is_list:
            page_tpl = (SETTINGS.get('multi_page_name') or 'P{{pid_pad}}.{{ptitle}}').strip()
        # 对齐原版 workflow.rs：合集源 collection_use_season_structure=true 时放入 Season NN 子目录
        if SETTINGS.get('collection_use_season_structure', True) and not src.get('flat_folder'):
            _fs = str(SETTINGS.get('folder_structure') or 'Season {{season_pad}}').strip()
            _fs = (_fs.replace('{{season_pad}}', '01').replace('{{season}}', '1')
                   .replace('{{year}}', '').strip('/') or 'Season 01')
            if _fs and not video_tpl.endswith('/' + _fs):
                video_tpl = video_tpl + '/' + _fs
    elif is_list and _stype != 'watch_later':
        page_tpl = (SETTINGS.get('multi_page_name') or 'P{{pid_pad}}.{{ptitle}}').strip()
    if src.get('flat_folder'):
        video_tpl = ''
    out_tpl = template_to_ytdlp(f'{video_tpl}/{page_tpl}')
    cmd = ['yt-dlp', '--no-warnings', '--no-playlist' if not is_list else '--yes-playlist',
           '-f', fmt,
           '--download-archive', str(archive),
           '-o', str(out / out_tpl)]
    # 原版 collection 恒全量拉取(collection.rs:53-57)：合集顺序不严格，
    # --break-on-existing 遇到已存在文件会提前停，漏掉排在后面的新视频。
    if SETTINGS.get('enable_incremental_fetch', True) and is_list and _stype != 'collection':
        cmd += ['--break-on-existing']
    if is_list and platform == 'B站':
        try:
            _scan_batch = int(SETTINGS.get('submission_scan_batch_size') or 0)
        except Exception:
            _scan_batch = 0
        if _scan_batch > 0:
            cmd += ['--max-downloads', str(_scan_batch)]
    # 风控/限速/并发/批量设置（对齐 bili-sync-up 配置）
    _ffp = _resolve_ffmpeg(False)
    if _ffp:
        cmd += ['--ffmpeg-location', _ffp]
    _frag_added = False
    if SETTINGS.get('parallel_download_enabled'):
        try:
            _thr = int(SETTINGS.get('parallel_download_threads') or 4)
            if _thr > 1:
                cmd += ['--concurrent-fragments', str(_thr)]
                _frag_added = True
        except Exception:
            pass
    if not _frag_added:
        _cp = 0
        try:
            _cp = int(SETTINGS.get('concurrent_page') or 2)
            if large_active:
                _cp = max(_cp, int(SETTINGS.get('large_source_concurrent_page') or 1))
        except Exception:
            pass
        if _cp > 1:
            cmd += ['--concurrent-fragments', str(_cp)]
    try:
        _brd = float(SETTINGS.get('base_request_delay') or 200) / 1000.0
        if _brd > 0:
            _sleep_mult = 1.0
            if SETTINGS.get('enable_dynamic_api_delay', True):
                _sleep_mult *= max(1.0, float(SETTINGS.get('dynamic_api_delay_multiplier') or 1.5))
            if SETTINGS.get('enable_progressive_delay', True):
                _sleep_mult *= max(1.0, float(SETTINGS.get('max_delay_multiplier') or 4))
            _brd *= _sleep_mult
        # bili-sync-up 的 rate_limit/rate_duration: 每 rate_duration 毫秒最多 rate_limit 次请求
        _rl_raw = str(SETTINGS.get('rate_limit') or '4').strip()
        _rd_raw = str(SETTINGS.get('rate_duration') or '250').strip()
        _rate_interval = 0.0
        if _rl_raw.isdigit() and _rd_raw.isdigit() and int(_rl_raw) > 0 and int(_rd_raw) > 0:
            _rate_interval = (int(_rd_raw) / 1000.0) / int(_rl_raw)
        elif _rl_raw:
            cmd += ['--limit-rate', _rl_raw]
        if large_active:
            try:
                _pl = int(SETTINGS.get('large_source_playurl_limit') or 1)
                _pd = int(SETTINGS.get('large_source_playurl_duration_ms') or 1000)
                if _pl > 0 and _pd > 0:
                    _rate_interval = max(_rate_interval, (_pd / 1000.0) / _pl)
            except Exception:
                pass
        _sleep_total = max(_brd, _rate_interval)
        if _sleep_total > 0:
            cmd += ['--sleep-requests', str(_sleep_total)]
    except Exception:
        pass
    if src.get('type') == 'youtube':
        try:
            _gmc = int(SETTINGS.get('parallel_download_googlevideo_max_connections') or 16)
            if _gmc > 1 and not SETTINGS.get('parallel_download_enabled'):
                cmd += ['--concurrent-fragments', str(_gmc)]
        except Exception:
            pass
    if large_active and SETTINGS.get('enable_large_source_download_limit', True) and is_list:
        try:
            _lcap = int(SETTINGS.get('large_source_max_videos_per_round') or 0)
            if _lcap > 0:
                cmd += ['--max-downloads', str(_lcap)]
            _lpages = int(SETTINGS.get('large_source_max_pages_per_round') or 2000)
            if _lpages > 0:
                cmd += ['--playlist-end', str(_lpages * 20)]
        except Exception:
            pass
    if SETTINGS.get('enable_batch_processing', False):
        try:
            _bs = int(SETTINGS.get('batch_size') or 5)
            if _bs > 0:
                cmd += ['--max-downloads', str(_bs)]
            _bdelay = float(SETTINGS.get('batch_delay_seconds') or 2)
            if _bdelay > 0:
                cmd += ['--sleep-interval', str(_bdelay)]
        except Exception:
            pass
    if SETTINGS.get('parallel_download_use_aria2', False):
        if shutil.which('aria2c'):
            cmd += ['--downloader', 'aria2c',
                    '--downloader-args',
                    'aria2c:--min-split-size=1M --max-connection-per-server=16 --split=16 --console-log-level=warn']
        else:
            log('Aria2 已启用但未找到 aria2c，回退 yt-dlp 内置下载器')
    # 下载选项（对齐 bili-sync-up 的源级开关，B站/外源通用）
    sub_lang = (src.get('subtitle_language') or '').strip()
    if src.get('download_ai_subtitle') and not sub_lang:
        sub_lang = (src.get('ai_subtitle_language') or '').strip() or 'zh-CN'
        if 'ai-zh' not in sub_lang:
            sub_lang = 'ai-zh,' + sub_lang
    # B站字幕改由 API 精确处理（AI/人工/双语/命名），yt-dlp 不再下载B站字幕；
    # 其它平台(YouTube等)仍走 yt-dlp 字幕。
    _bili_platform = platform == 'B站' and src.get('type') in (
        'submission', 'favorite', 'watch_later', 'collection', 'bangumi', 'pugv', 'manga')
    if (src.get('download_subtitle', 1) or src.get('download_ai_subtitle')) and not _bili_platform:
        cmd += ['--write-subs', '--write-auto-subs']
        if sub_lang:
            cmd += ['--sub-langs', sub_lang]
    if src.get('split_chapters_after_download'):
        cmd += ['--split-chapters']
    if src.get('download_danmaku', 1):
        cmd += ['--write-comments']
    if src.get('audio_only'):
        if src.get('audio_only_m4a_only'):
            # 仅M4A：只选 m4a 音轨，强制转码输出 .m4a（原版 audio_only 恒输出 m4a）
            afmt = 'bestaudio[ext=m4a]/bestaudio[acodec^=mp4a]'
            cmd += ['-f', afmt, '--extract-audio', '--audio-format', 'm4a', '--write-info-json']
        else:
            # 仅音频：纯音轨，不要 best 兜底（best会选DASH混合流浪费流量）
            afmt = 'bestaudio'
            cmd += ['-f', afmt, '--extract-audio', '--write-info-json']
        # info.json 是 archive/下载任务/NFO 的数据源，audio_only 也必须写
    else:
        # yt-dlp 没有 --write-nfo；用 info.json + description，下载后由 generate_nfo 生成 NFO
        cmd += ['--write-thumbnail', '--write-info-json', '--write-description']
    # 过滤条件合并成一个 --match-filter（多个会被覆盖）
    filters = []
    mn = src.get('min_duration') or 0
    mx = src.get('max_duration') or 0
    if mn:
        filters.append(f'duration>={mn}')
    if mx:
        filters.append(f'duration<={mx}')
    kf = (src.get('keyword_filters') or '').strip()
    kws = [k.strip() for k in kf.split(',') if k.strip()]
    if kws:
        filters.append('title?=~(?i)(' + '|'.join(kws) + ')')
    bl = (src.get('blacklist_keywords') or '').strip()
    blws = [k.strip() for k in bl.split(',') if k.strip()]
    if blws:
        filters += [f'title!?=~(?i){k}' for k in blws]
    wl = (src.get('whitelist_keywords') or '').strip()
    wlws = [k.strip() for k in wl.split(',') if k.strip()]
    if wlws:
        filters.append('title?=~(?i)(' + '|'.join(wlws) + ')')
    pa = (src.get('published_after') or '').strip()
    pb = (src.get('published_before') or '').strip()
    if pa:
        filters.append(f'upload_date>={pa.replace("-", "")}')
    if pb:
        filters.append(f'upload_date<={pb.replace("-", "")}')
    # 源级选择投稿视频：不在这里用 --match-filter 硬过滤（会连新投稿一起滤掉），
    # 改为下载后按 _selected_videos_allowed(src, bvid, timestamp) 判定，对齐原版 utils/model.rs。
    if filters:
        cmd += ['--match-filter', ' & '.join(filters)]
    # 凭证
    cred = src_credential(src, platform)
    cookie_file = None
    if cred:
        cookie_file = write_cookie_file(cred, platform)
        if cookie_file:
            cmd += ['--cookies', str(cookie_file)]
    elif platform == 'B站':
        _ck = bili_cookie_str()
        if _ck:
            cookie_file = write_cookie_file(_ck, 'bili')
            if cookie_file:
                cmd += ['--cookies', str(cookie_file)]
    elif platform == 'YouTube':
        yc = SETTINGS.get('youtube_cookies')
        if yc:
            cookie_file = write_cookie_file(yc, 'youtube')
            if cookie_file:
                cmd += ['--cookies', str(cookie_file)]
    elif platform == '抖音':
        dc = SETTINGS.get('douyin_cookie')
        if dc:
            cookie_file = write_cookie_file(dc, 'douyin')
            if cookie_file:
                cmd += ['--cookies', str(cookie_file)]
    elif platform == 'TikTok':
        tc = SETTINGS.get('tiktok_cookie')
        if tc:
            cookie_file = write_cookie_file(tc, 'tiktok')
            if cookie_file:
                cmd += ['--cookies', str(cookie_file)]
    # 代理（YouTube 可用独立代理）
    # 不使用代理（直连）
    # 额外参数
    extra = (prop.get('ytdlp_args') or SETTINGS.get('ytdlp_args') or '').strip()
    if extra:
        cmd += extra.split()
    urls = [url]
    _sel_prev_raw = src.get('selected_seasons')
    _has_sel_prev = False
    if _sel_prev_raw:
        if isinstance(_sel_prev_raw, list):
            _has_sel_prev = len(_sel_prev_raw) > 0
        elif isinstance(_sel_prev_raw, str):
            _has_sel_prev = _sel_prev_raw.strip() not in ('', '[]')
    if (src.get('type') == 'bangumi' and SETTINGS.get('skip_bangumi_preview', True)
            and not src.get('download_all_seasons') and not _has_sel_prev
            and len(urls) == 1 and '/ss' in str(url or '')):
        try:
            _prev_idx = _bangumi_preview_exclude_items(url)
            if _prev_idx:
                _total = 1
                _m_ss = __import__('re').search(r'/ss(\d+)', str(url or ''))
                if _m_ss:
                    _jsec = _bili_http_get(f'https://api.bilibili.com/pgc/web/season/section?season_id={_m_ss.group(1)}').json()
                    _total = len((((_jsec.get('result') or {}).get('main_section') or {}).get('episodes') or []))
                if _total and _total > 0:
                    _items = _compress_index_ranges(_prev_idx, _total)
                    if _items:
                        cmd += ['--playlist-items', _items]
                        log(f'番剧预告跳过(下载前): 排除索引 {_prev_idx}')
        except Exception as _e_prev:
            log(f'番剧预告索引计算失败(下载后仍会过滤): {_e_prev}')
    if src.get('type') == 'bangumi':
        import re as _re
        sel = []
        raw_sel = src.get('selected_seasons')
        if isinstance(raw_sel, list):
            sel = [str(x) for x in raw_sel if str(x).strip()]
        elif isinstance(raw_sel, str) and raw_sel.strip():
            try:
                vv = json.loads(raw_sel)
                sel = [str(x) for x in vv if str(x).strip()] if isinstance(vv, list) else []
            except Exception:
                sel = [x.strip() for x in raw_sel.replace('\n', ',').split(',') if x.strip()]
        if src.get('download_all_seasons') and not sel:
            try:
                _m = _re.search(r'(?:ss|season_id=)(\d+)', url)
                if _m and requests is not None:
                    _ck = bili_cookie_str()
                    _hd = {'User-Agent': 'Mozilla/5.0', 'Referer': 'https://www.bilibili.com/'}
                    if _ck:
                        _hd['Cookie'] = _ck
                    _r = requests.get(f'https://api.bilibili.com/pgc/view/web/season?season_id={_m.group(1)}', headers=_hd, timeout=20)
                    _j = _r.json()
                    _d = _j.get('result') or _j.get('data') or {}
                    _ss = _d.get('seasons') or []
                    sel = [str(x.get('season_id')) for x in _ss if x.get('season_id')]
                    if not sel and _d.get('season_id'):
                        sel = [str(_d.get('season_id'))]
            except Exception as e:
                log(f'获取番剧季度失败，回退当前季度: {e}')
        if sel:
            urls = []
            for x in sel:
                mm = _re.search(r'(\d+)', str(x))
                if mm:
                    urls.append(f'https://www.bilibili.com/bangumi/play/ss{mm.group(1)}')
            if not urls:
                urls = [url]
    if len(urls) == 1:
        cmd.append(urls[0])
    else:
        cmd.extend(urls)
    return cmd

def _collect_ds_content(value):
    out = []
    if isinstance(value, list):
        for x in value:
            out.append(_collect_ds_content(x))
    elif isinstance(value, dict):
        if isinstance(value.get('content'), str):
            out.append(value['content'])
        if 'v' in value:
            out.append(_collect_ds_content(value['v']))
    return ''.join(out)


def _ai_history_table():
    try:
        d1_exec("""CREATE TABLE IF NOT EXISTS ai_rename_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source_id INTEGER, role TEXT, content TEXT, created_at TEXT
        )""")
    except Exception:
        pass


def _ai_history_get(source_id, limit=6):
    try:
        rows = (d1_exec('SELECT role,content FROM ai_rename_history WHERE source_id=? ORDER BY id DESC LIMIT ?',
                        (source_id, int(limit))).get('result') or [{}])[0].get('results') or []
        return list(reversed(rows))
    except Exception:
        return []


def _ai_history_add(source_id, role, content):
    try:
        d1_exec('INSERT INTO ai_rename_history(source_id,role,content,created_at) VALUES(?,?,?,?)',
                (source_id, role, str(content)[:2000], time.strftime('%Y-%m-%d %H:%M:%S')))
    except Exception:
        pass


def _deepseek_web_chat(token, prompt, timeout=60):
    """DeepSeek Web 对话（会话 + PoW + SSE），对齐 bili-sync-up deepseek_web.rs。"""
    import base64 as _b64, uuid as _uuid, datetime as _d
    if requests is None:
        raise RuntimeError('requests 未安装')
    if not token:
        raise RuntimeError('未配置 DeepSeek Web Token（ai_token）')
    base = 'https://chat.deepseek.com'
    hdr = {
        'Accept': '*/*', 'Accept-Encoding': 'identity', 'Content-Type': 'application/json',
        'Origin': base, 'Referer': base + '/',
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36',
        'x-app-version': '2.0.0', 'x-client-locale': 'zh_CN', 'x-client-platform': 'web',
        'x-client-version': '2.0.0', 'x-client-timezone-offset': '28800',
        'Authorization': f'Bearer {token}',
    }
    r = requests.post(base + '/api/v0/chat_session/create', json={}, headers=hdr, timeout=timeout)
    if r.status_code // 100 != 2:
        raise RuntimeError(f'创建会话失败: HTTP {r.status_code} {r.text[:200]}')
    j = r.json()
    data = j.get('data') or {}
    bd = data.get('biz_data') or data
    sid = ((bd.get('chat_session') or {}).get('id') if isinstance(bd, dict) else None) or (bd.get('id') if isinstance(bd, dict) else None)
    if not sid:
        raise RuntimeError('创建会话失败: 无 session id')
    r = requests.post(base + '/api/v0/chat/create_pow_challenge',
                      json={'target_path': '/api/v0/chat/completion'}, headers=hdr, timeout=timeout)
    if r.status_code // 100 != 2:
        raise RuntimeError(f'获取POW失败: HTTP {r.status_code} {r.text[:200]}')
    j = r.json()
    ch = ((j.get('data') or {}).get('biz_data') or {}).get('challenge') or {}
    if not ch.get('challenge'):
        raise RuntimeError(f'POW挑战无数据: {str(j)[:200]}')
    try:
        from Crypto.Hash import keccak
    except Exception:
        raise RuntimeError('deepseek_web 需要 pycryptodome 库（Keccak-256）')
    prefix = f"{ch.get('salt')}_{ch.get('expire_at')}_"
    difficulty = int(ch.get('difficulty') or 1)
    target = (2 ** 64 - 1) // max(1, difficulty)
    answer = None
    for nonce in range(0, 3_000_000):
        k = keccak.new(digest_bits=256)
        k.update((prefix + str(nonce)).encode())
        if int.from_bytes(k.digest()[:8], 'big') < target:
            answer = nonce
            break
    if answer is None:
        raise RuntimeError('POW 求解失败')
    pow_resp = {'algorithm': ch.get('algorithm'), 'challenge': ch.get('challenge'),
                'salt': ch.get('salt'), 'answer': answer, 'signature': ch.get('signature'),
                'target_path': ch.get('target_path')}
    pow_hdr = _b64.b64encode(json.dumps(pow_resp, separators=(',', ':')).encode()).decode()
    hdr2 = dict(hdr)
    hdr2['x-ds-pow-response'] = pow_hdr
    cid = _d.datetime.now().strftime('%Y%m%d') + '-' + _uuid.uuid4().hex[:16]
    payload = {'chat_session_id': sid, 'parent_message_id': None, 'prompt': prompt,
               'ref_file_ids': [], 'thinking_enabled': False, 'search_enabled': False,
               'client_stream_id': cid}
    r = requests.post(base + '/api/v0/chat/completion', json=payload, headers=hdr2, timeout=timeout)
    if r.status_code // 100 != 2:
        raise RuntimeError(f'聊天请求失败: HTTP {r.status_code} {r.text[:200]}')
    body = r.text
    if body.strip().startswith('{') and 'data:' not in body:
        try:
            jj = json.loads(body)
            if jj.get('code') not in (0, None):
                raise RuntimeError(f'DeepSeek API错误: code={jj.get("code")} msg={jj.get("msg")}')
        except RuntimeError:
            raise
        except Exception:
            pass
    full = ''
    event = None
    for line in body.splitlines():
        if line.startswith('event:'):
            event = line[6:].strip()
            continue
        if not line.startswith('data:'):
            continue
        ds = line[5:].strip()
        if not ds:
            continue
        if event == 'hint':
            try:
                hd = json.loads(ds)
                if hd.get('type') == 'error':
                    raise RuntimeError('DeepSeek hint: ' + str(hd.get('content', ''))[:200])
            except RuntimeError:
                raise
            except Exception:
                pass
            event = None
            continue
        event = None
        try:
            d = json.loads(ds)
        except Exception:
            continue
        v = d.get('v')
        p = d.get('p')
        o = d.get('o')
        if isinstance(v, dict):
            resp = v.get('response')
            if isinstance(resp, dict) and isinstance(resp.get('fragments'), list):
                cont = ''.join(str(fr.get('content') or '') for fr in resp['fragments'] if isinstance(fr, dict))
                if cont and (not full or cont.startswith(full)):
                    full = cont
        if p == 'response' and o == 'BATCH' and isinstance(v, list):
            for item in v:
                if isinstance(item, dict) and item.get('p') == 'fragments':
                    full += _collect_ds_content(item.get('v'))
        elif isinstance(p, str) and 'fragments' in p and 'content' in p and o == 'APPEND' and isinstance(v, str):
            full += v
        elif p == 'response/content' and (o in (None, '', 'APPEND')) and isinstance(v, str):
            full += v
    if not full:
        raise RuntimeError('DeepSeek Web 响应为空')
    return full


def ai_rename_videos(src, out):
    """按 AI 重命名设置调用 OpenAI 兼容接口或 DeepSeek Web 给视频改名。
    对齐 bili-sync-up：按批(每批10)一次请求返回 JSON 数组，条数不符降级逐条。"""
    if not SETTINGS.get('ai_rename_enabled') or not src.get('ai_rename'):
        return
    if requests is None:
        return
    _st = src.get('type')
    if _st == 'collection' and not src.get('ai_rename_enable_collection'):
        return
    if _st == 'bangumi' and not src.get('ai_rename_enable_bangumi'):
        return
    _ai_history_table()
    _sid = src.get('id')
    _hist = _ai_history_get(_sid)
    provider = (SETTINGS.get('ai_provider') or 'deepseek').strip()
    api_key = (SETTINGS.get('ai_api_key') or '').strip()
    web_token = (SETTINGS.get('ai_token') or '').strip()
    if provider == 'deepseek_web':
        if not web_token:
            log('AI重命名跳过: 未配置 DeepSeek Web Token')
            return
    elif not api_key:
        log('AI重命名跳过: 未配置 API Key')
        return
    base_url = (SETTINGS.get('ai_base_url') or 'https://api.deepseek.com/v1').rstrip('/')
    model = (SETTINGS.get('ai_model') or 'deepseek-chat').strip()
    try:
        timeout = float(SETTINGS.get('ai_timeout') or 30)
    except Exception:
        timeout = 60
    if src.get('audio_only'):
        prompt_cfg = (src.get('ai_rename_audio_prompt') or '').strip() or (src.get('ai_rename_prompt') or '').strip() or (SETTINGS.get('ai_audio_prompt') or '').strip() or (SETTINGS.get('ai_video_prompt') or '').strip()
    else:
        prompt_cfg = (src.get('ai_rename_video_prompt') or '').strip() or (src.get('ai_rename_prompt') or '').strip() or (SETTINGS.get('ai_video_prompt') or '').strip()
    import re
    from collections import Counter as _Counter

    def _context_of(jf, info):
        title = info.get('title') or ''
        uploader = info.get('uploader') or info.get('channel') or ''
        desc = (info.get('description') or '')[:800]
        bvid = str(info.get('id') or '')
        _mp = re.match(r'^(BV[0-9A-Za-z]{10})_p(\d+)$', bvid)
        if _mp:
            bvid = _mp.group(1)
        dur = int(info.get('duration') or 0)
        dur_txt = f'{dur // 60}分{dur % 60}秒' if dur else ''
        pub = str(info.get('upload_date') or '')
        width, height = info.get('width') or 0, info.get('height') or 0
        res = f'{width}x{height}' if width and height else ''
        pidx = info.get('playlist_index')
        pg = info.get('page_count') or info.get('n_entries')
        is_multi = bool(_mp) or (isinstance(pg, int) and pg > 1)
        lines = [f'标题：{title}', f'UP主：{uploader}', f'简介：{desc}']
        if bvid.startswith('BV'): lines.append(f'BV号：{bvid}')
        if dur_txt: lines.append(f'时长：{dur_txt}')
        if pub: lines.append(f'发布日期：{pub}')
        if res: lines.append(f'清晰度：{res}')
        if is_multi:
            lines.append(f'类型：多P')
            if pidx: lines.append(f'当前分P：{pidx}')
        return '\n'.join(lines)

    def _apply(jf, info, new_base):
        """应用一个新名到文件组（一次成功改名）。"""
        clean = re.sub(r'[\\/:*?"<>|\r\n]+', '_', str(new_base)).strip().strip('.')[:150]
        old_base = jf.name[:-len('.info.json')]
        if not clean or clean == old_base:
            return False
        info['title'] = clean
        try:
            for f in list(jf.parent.iterdir()):
                if f.name == old_base or f.name.startswith(old_base + '.'):
                    try:
                        f.rename(f.with_name(clean + f.name[len(old_base):]))
                    except Exception:
                        pass
            (jf.parent / (clean + '.info.json')).write_text(json.dumps(info, ensure_ascii=False), encoding='utf-8')
            _rpd = src.get('ai_rename_rename_parent_dir')
            _rpd_on = SETTINGS.get('ai_rename_parent_dir') if _rpd is None else bool(_rpd)
            if _rpd_on and jf.parent != out:
                try:
                    _np = jf.parent.with_name(clean)
                    if not _np.exists():
                        jf.parent.rename(_np)
                except Exception:
                    pass
            _ai_history_add(_sid, 'user', '为文件生成命名')
            _ai_history_add(_sid, 'assistant', clean)
            log(f'AI重命名: {old_base[:30]} -> {clean[:40]}')
            return True
        except Exception as e:
            log(f'AI重命名文件失败: {e}')
            return False

    def _parse_names(content):
        names = []
        try:
            v = json.loads(content)
            if isinstance(v, list) and v:
                names = [str(x) for x in v]
            elif isinstance(v, str):
                names = [v]
        except Exception:
            m = re.search(r'\[.*?\]', content, re.S)
            if m:
                try:
                    v = json.loads(m.group(0))
                    if isinstance(v, list) and v:
                        names = [str(x) for x in v]
                except Exception:
                    pass
            if not names and content.strip():
                names = [x.strip() for x in content.strip().splitlines() if x.strip()]
        return names

    def _call_api(user, want_n):
        """一次请求返回 want_n 个名字。返回 list[str] 或 None。"""
        content = ''
        if provider == 'deepseek_web':
            content = _deepseek_web_chat(web_token, user, timeout=timeout)
        else:
            _msgs = [{'role': 'system', 'content': '你是文件命名助手。为输入的每个视频生成一个新文件名（不带扩展名），严格按输入顺序返回 JSON 字符串数组，数量必须与输入一致，只返回数组不要解释。'}]
            for h in _hist:
                if h.get('role') in ('user', 'assistant'):
                    _msgs.append({'role': h['role'], 'content': h.get('content') or ''})
            _msgs.append({'role': 'user', 'content': user})
            body = {'model': model, 'messages': _msgs, 'temperature': 0.1, 'max_tokens': min(300 * want_n, 4096)}
            _last_err = ''
            for _att in range(3):
                try:
                    r = requests.post(base_url + '/chat/completions', json=body,
                                      headers={'Authorization': f'Bearer {api_key}', 'Content-Type': 'application/json'},
                                      timeout=timeout)
                    if r.status_code // 100 == 2:
                        content = (((r.json() or {}).get('choices') or [{}])[0].get('message') or {}).get('content') or ''
                        if content:
                            break
                        _last_err = '返回内容为空'
                    else:
                        _last_err = f'HTTP {r.status_code} {r.text[:80]}'
                        if r.status_code in (400, 401, 403, 404):
                            break
                except Exception as _re:
                    _last_err = str(_re)[:80]
                if _att < 2:
                    time.sleep(1.5 * (_att + 1))
            if not content:
                log(f'AI重命名失败(重试3次): {_last_err}')
                return None
        return _parse_names(content)

    # 收集待处理项
    _jfs = list(out.rglob('*.info.json'))
    _allow_multi = bool(src.get('ai_rename_enable_multi_page'))
    _dir_n = _Counter(str(p.parent) for p in _jfs)
    items = []
    for jf in _jfs:
        if not _allow_multi and _dir_n.get(str(jf.parent), 0) > 1:
            continue
        try:
            info = json.loads(jf.read_text(encoding='utf-8'))
        except Exception:
            continue
        items.append((jf, info))
    if not items:
        return
    # 按批(每批10)批量改名
    _BATCH = 10
    for _bi in range(0, len(items), _BATCH):
        chunk = items[_bi:_bi + _BATCH]
        contexts = [_context_of(jf, info) for jf, info in chunk]
        numbered = '\n\n'.join(f'【第{i}个】\n{c}' for i, c in enumerate(contexts, 1))
        user = (prompt_cfg + '\n\n' if prompt_cfg else '') + numbered + (
            f'\n\n请按输入顺序为这 {len(chunk)} 个视频各生成一个新文件名（不带扩展名），'
            f'严格返回 JSON 字符串数组，数量必须正好 {len(chunk)} 个，一一对应，只返回数组不要解释。'
            '\n注意：多P保留分P序号（如 P01），番剧/合集保留 S01E01 格式。')
        names = _call_api(user, len(chunk))
        if names and len(names) == len(chunk):
            for (jf, info), nm in zip(chunk, names):
                _apply(jf, info, nm)
        else:
            # 返回条数不符/失败 → 降级逐条（对齐原版失败降级语义）
            log(f'AI批量返回条数不符(期望{len(chunk)}，实得{len(names) if names else 0})，降级逐条')
            for jf, info in chunk:
                one = _call_api((prompt_cfg + '\n\n' if prompt_cfg else '') + _context_of(jf, info) +
                                '\n\n请生成一个新文件名（不带扩展名），只返回 JSON 字符串数组 ["新标题"]。', 1)
                if one:
                    _apply(jf, info, one[0])
# ==================== 推送通知（对齐 bili-sync-up） ====================
import datetime as _dt


def _webhook_response_ok(status, body):
    """webhook 响应判定（对齐 bili-sync-up：非2xx但响应体表示成功也算成功）。"""
    try:
        if 200 <= int(status) < 300:
            return True
    except Exception:
        pass
    body = str(body or '').strip()
    if not body:
        return False
    if body.lower() in ('ok', 'success'):
        return True
    try:
        j = json.loads(body)
    except Exception:
        return False
    if not isinstance(j, dict):
        return False
    if j.get('success') is True or j.get('ok') is True:
        return True
    for k in ('code', 'errcode', 'status', 'status_code', 'errno'):
        if k in j:
            v = j.get(k)
            if isinstance(v, (int, float)) and int(v) in (0, 200):
                return True
            if isinstance(v, str) and v.strip().lower() in ('0', '200', 'ok', 'success'):
                return True
    for k in ('message', 'msg', 'errmsg'):
        v = j.get(k)
        if isinstance(v, str):
            vl = v.lower()
            if 'success' in vl or 'ok' in vl or '成功' in v:
                return True
    return False


def _truncate_utf8_bytes(text, limit, suffix='\n\n...内容过长，已截断'):
    """按 UTF-8 字节数截断（不切坏多字节字符），超长时加后缀。"""
    try:
        b = text.encode('utf-8')
    except Exception:
        return text
    if len(b) <= limit:
        return text
    sb = suffix.encode('utf-8')
    cut = b[:max(0, limit - len(sb))]
    while cut and (cut[-1] & 0xC0) == 0x80:
        cut = cut[:-1]
    return cut.decode('utf-8', 'ignore') + suffix


def _notify_post(url, *, json_body=None, data=None, headers=None, timeout=None, accept=None):
    if requests is None:
        raise RuntimeError('requests 未安装')
    try:
        _to = float(timeout or SETTINGS.get('notification_timeout') or 10)
    except Exception:
        _to = 10.0
    try:
        _retries = max(1, int(SETTINGS.get('notification_retry_count') or 3))
    except Exception:
        _retries = 3
    last = None
    for k in range(_retries):
        try:
            proxies = None
            r = requests.post(url, json=json_body, data=data, headers=headers or {}, timeout=_to, proxies=proxies)
            if r.status_code // 100 == 2 or (accept is not None and accept(r)):
                return r
            last = RuntimeError(f'HTTP {r.status_code} {r.text[:150]}')
            # 4xx(非429) 重试也没用，直接失败，省掉重试等待
            if 400 <= r.status_code < 500 and r.status_code != 429:
                break
        except Exception as e:
            last = e
        if k + 1 < _retries:
            time.sleep(2 * (k + 1))
    raise last


def send_error_notification(error_type, error_message, context=None):
    """对齐 bili-sync-up 的 send_error：错误类型/错误信息/发生时间/上下文。"""
    try:
        _ts = time.strftime('%Y-%m-%d %H:%M:%S')
        _content = ('程序运行时发生错误，请及时检查。\n\n'
                    f'**错误类型**: {error_type}\n'
                    f'**错误信息**: {error_message}\n'
                    f'**发生时间**: {_ts}')
        if context:
            _content += f'\n\n**上下文**: {context}'
        send_notification(f'Bili Sync 错误提醒 - {error_type}', _content, 'error')
    except Exception:
        pass


def send_notification(title, content, event='cloud_changes'):
    """按设置里的 notify_channel 发送通知；渠道/载荷对齐 bili-sync-up。"""
    if requests is None:
        return
    channel = str(SETTINGS.get('notify_channel') or SETTINGS.get('active_channel') or 'none').strip()
    if channel in ('', 'none'):
        return
    try:
        if channel == 'serverchan':
            key = (SETTINGS.get('serverchan_key') or '').strip()
            if not key:
                log('通知: Server酱未配置 SendKey'); return
            r = _notify_post(f'https://sctapi.ftqq.com/{key}.send', json_body={'title': title, 'desp': content})
            log('通知: Server酱发送成功' if r.status_code // 100 == 2 else '通知: Server酱失败')
        elif channel == 'serverchan3':
            uid = str(SETTINGS.get('serverchan3_uid') or '').strip()
            sk = (SETTINGS.get('serverchan3_sendkey') or '').strip()
            if not uid or not sk:
                log('通知: Server酱3未配置 UID/SendKey'); return
            r = _notify_post(f'https://{uid}.push.ft07.com/send/{sk}.send', json_body={'title': title, 'desp': content})
            log('通知: Server酱3发送成功' if r.status_code // 100 == 2 else '通知: Server酱3失败')
        elif channel == 'wecom':
            url = (SETTINGS.get('wecom_webhook') or SETTINGS.get('wecom_webhook_url') or '').strip()
            if not url:
                log('通知: 企业微信未配置 Webhook'); return
            mention_all = bool(SETTINGS.get('wecom_mention_all'))
            ml = SETTINGS.get('wecom_mentioned_list') or ''
            if isinstance(ml, str):
                ml = [x.strip() for x in ml.split(',') if x.strip()]
            elif not isinstance(ml, list):
                ml = []
            body = {}
            msgtype = (SETTINGS.get('wecom_msgtype') or 'markdown').strip()
            if msgtype == 'text':
                _txt = _truncate_utf8_bytes(f'{title}\n\n{content}', 2048)
                body = {'msgtype': 'text', 'text': {'content': _txt,
                        'mentioned_list': ['@all'] if mention_all else ml}}
            else:
                _md = _truncate_utf8_bytes(f'# {title}\n\n{content}', 4096)
                body = {'msgtype': 'markdown', 'markdown': {'content': _md}}
                if mention_all:
                    body['markdown']['content'] += '\n<@all>'
            r = _notify_post(url, json_body=body)
            try:
                j = r.json()
                ok = j.get('errcode') == 0
            except Exception:
                ok = r.status_code // 100 == 2
            log('通知: 企业微信发送成功' if ok else '通知: 企业微信失败')
        elif channel == 'webhook':
            url = (SETTINGS.get('webhook_url') or '').strip()
            if not url:
                log('通知: Webhook 未配置 URL'); return
            headers = {'Content-Type': 'application/json'}
            bearer = (SETTINGS.get('webhook_bearer') or SETTINGS.get('webhook_bearer_token') or '').strip()
            if bearer:
                headers['Authorization'] = f'Bearer {bearer}'
            ch = SETTINGS.get('webhook_custom_headers') or ''
            if isinstance(ch, str) and ch.strip():
                _parsed_json = False
                try:
                    _jch = json.loads(ch)
                    if isinstance(_jch, dict):
                        for _k, _v in _jch.items():
                            if _k and _v is not None:
                                headers[str(_k).strip()] = str(_v).strip()
                        _parsed_json = True
                except Exception:
                    _parsed_json = False
                if not _parsed_json:
                    for line in ch.splitlines():
                        if ':' in line:
                            k, v = line.split(':', 1)
                            headers[k.strip()] = v.strip()
            sent_at = _dt.datetime.now().astimezone().isoformat(timespec='seconds')
            payload = {'source': 'bili-sync', 'title': title, 'content': content,
                       'channel': 'webhook', 'event': event, 'sent_at': sent_at}
            syn = SETTINGS.get('webhook_synology_chat_template') or ''
            cust = SETTINGS.get('webhook_body') or SETTINGS.get('webhook_custom_body') or ''
            wf = str(SETTINGS.get('webhook_format') or 'auto').strip().lower()
            if wf in ('', 'auto'):
                if '/api/v1/message/opensend' in url.lower():
                    wf = 'opensend'
                elif isinstance(syn, str) and syn.strip():
                    wf = 'synology_chat'
                elif isinstance(cust, str) and cust.strip():
                    wf = 'custom'
                else:
                    wf = 'generic'
            _accept = lambda _r: _webhook_response_ok(_r.status_code, _r.text)
            if wf == 'opensend' and bearer:
                headers['apikey'] = bearer
            if wf == 'opensend':
                r = _notify_post(url, json_body={'title': title, 'content': content,
                                                 'imageUrl': None, 'proxy': False}, headers=headers, accept=_accept)
            elif wf == 'custom':
                if not (isinstance(cust, str) and cust.strip()):
                    log('通知: Webhook custom 格式但未配置自定义 Body'); return
                import urllib.parse as _up
                # 对齐 bili-sync-up：6个payload变量 + x_json/x_urlencoded + JSON内标量插值
                _vars = {
                    'source': payload['source'], 'title': title, 'content': content,
                    'channel': 'webhook', 'event': event, 'sent_at': sent_at,
                }
                def _render(tpl):
                    out = tpl
                    for _k, _v in _vars.items():
                        out = out.replace('{{' + _k + '}}', str(_v))
                    out = out.replace('{{x_json}}', json.dumps(payload, ensure_ascii=False))
                    out = out.replace('{{x_urlencoded}}', _up.quote(str(content), safe=''))
                    return out
                # JSON 模板：逐标量插值保持结构；否则纯文本替换
                _trimmed = cust.strip()
                if _trimmed.startswith('{') or _trimmed.startswith('['):
                    try:
                        _jo = json.loads(_trimmed)
                        def _deep(o):
                            if isinstance(o, str): return _render(o)
                            if isinstance(o, list): return [_deep(x) for x in o]
                            if isinstance(o, dict): return {k: _deep(v) for k, v in o.items()}
                            return o
                        body = json.dumps(_deep(_jo), ensure_ascii=False)
                    except Exception:
                        body = _render(cust)
                else:
                    body = _render(cust)
                r = _notify_post(url, data=body.encode('utf-8'), headers=headers, accept=_accept)
            elif wf == 'synology_chat':
                import urllib.parse as _up
                txt = (syn if isinstance(syn, str) and syn.strip() else (title + '\n\n' + content))
                txt = txt.replace('{{title}}', title).replace('{{content}}', content).replace('{{event}}', event)
                txt = txt.replace('{{source}}', payload['source']).replace('{{channel}}', 'webhook').replace('{{sent_at}}', sent_at)
                # Synology Chat 纯文本化：去 Markdown 标记
                txt = re.sub(r'\*\*([^*]+)\*\*', r'\1', txt)
                txt = re.sub(r'\[([^\]]+)\]\(([^)]+)\)', r'\1 (\2)', txt)
                syn_payload = json.dumps({'text': txt, 'username': 'bili-sync'}, ensure_ascii=False)
                form = _up.urlencode({'payload': syn_payload}).encode('utf-8')
                headers2 = dict(headers)
                headers2['Content-Type'] = 'application/x-www-form-urlencoded'
                r = _notify_post(url, data=form, headers=headers2, accept=_accept)
            else:
                r = _notify_post(url, json_body=payload, headers=headers, accept=_accept)
            log('通知: Webhook 发送成功')
        elif channel == 'wecom_test' or channel == 'none':
            pass
    except Exception as e:
        log(f'通知发送失败({channel}): {e}')


def _format_scan_notification(stats, duration_sec, source_count, new_videos):
    lines = [
        '📊 **扫描摘要**',
        f'- 扫描视频源: {source_count}个',
        f'- 新增视频: {new_videos}个',
        f'- 扫描耗时: {max(0.0, duration_sec)/60.0:.1f}分钟',
    ]
    if new_videos > 0:
        lines.append('')
        lines.append('📹 **新增视频详情**')
        for v in (stats.get('video_titles') or [])[:30]:
            lines.append(f'- {v}')
        if len(stats.get('video_titles') or []) > 30:
            lines.append(f'...还有 {len(stats["video_titles"]) - 30} 个')
    return 'Bili Sync 扫描完成', '\n'.join(lines)


def _format_cloud_changes_notification(stats):
    lines = []
    up = stats.get('uploaded', 0)
    de = stats.get('deleted', 0)
    if up:
        lines.append(f'- 上传文件: {up} 个')
    if de:
        lines.append(f'- 删除云盘文件: {de} 个')
    if stats.get('videos'):
        lines.append('- 涉及视频源: ' + '、'.join(stats['videos'][:10]))
    if stats.get('video_titles'):
        lines.append('')
        lines.append('📹 视频:')
        for v in stats['video_titles'][:20]:
            lines.append(f'- {v}')
    return '☁️ 移动云盘变化', '\n'.join(lines)


def ensure_danmaku_refresh_table():
    try:
        d1_exec("""CREATE TABLE IF NOT EXISTS danmaku_refresh (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            item_key TEXT NOT NULL UNIQUE,
            bvid TEXT, page INTEGER, title TEXT, upload_date TEXT, source_id INTEGER,
            remote_path TEXT, file_name TEXT, remote_file_id TEXT,
            last_update INTEGER, frozen_done INTEGER DEFAULT 0, updated_at TEXT
        )""")
        # 兼容旧表：缺列则补
        try:
            d1_exec('ALTER TABLE danmaku_refresh ADD COLUMN frozen_done INTEGER DEFAULT 0')
        except Exception:
            pass
    except Exception as e:
        log(f'创建 danmaku_refresh 表失败: {e}')


def refresh_danmaku_due(cloud):
    """按 danmaku_update_* 设置，为已同步的 B站视频定期更新云盘上的弹幕 ASS。"""
    if not SETTINGS.get('danmaku_update_enabled'):
        return
    if not cloud:
        return
    try:
        rows = (d1_exec('SELECT * FROM danmaku_refresh').get('result') or [{}])[0].get('results') or []
    except Exception as e:
        log(f'读取弹幕更新表失败: {e}')
        return
    if not rows:
        return
    now = int(time.time())
    try:
        fresh_days = float(SETTINGS.get('danmaku_update_fresh_days') or 3)
        fresh_hours = float(SETTINGS.get('danmaku_update_fresh_interval_hours') or 6)
        mature_days = float(SETTINGS.get('danmaku_update_mature_days') or 30)
        mature_days_i = float(SETTINGS.get('danmaku_update_mature_interval_days') or 3)
        cold_days = float(SETTINGS.get('danmaku_update_cold_days') or 180)
        cold_days_i = float(SETTINGS.get('danmaku_update_cold_interval_days') or 30)
    except Exception:
        return
    import datetime as _d
    due = {}
    for r in rows:
        try:
            ud = str(r.get('upload_date') or '')
            dt = _d.datetime.strptime(ud, '%Y%m%d')
        except Exception:
            continue
        age = (now - dt.timestamp()) / 86400.0
        if age <= fresh_days:
            interval = fresh_hours * 3600
        elif age <= mature_days:
            interval = mature_days_i * 86400
        elif age <= cold_days:
            interval = cold_days_i * 86400
        else:
            # 原版 Frozen：超龄后做最后一次同步并永久冻结，不再无限刷新
            if int(r.get('frozen_done') or 0):
                continue
            interval = 0  # 立即触发最后一次
            r['_do_freeze'] = True  # 临时标记：本次同步成功后写入 frozen_done
        last = int(r.get('last_update') or 0)
        if interval and now - last < interval:
            continue
        bvid = r.get('bvid') or ''
        if not str(bvid).startswith('BV'):
            continue
        due.setdefault(bvid, []).append(r)
    if not due:
        return
    import danmaku as _dm
    tmpdir = WORKDIR / 'dm_refresh'
    tmpdir.mkdir(exist_ok=True)
    for bvid, rows_ in due.items():
        title = rows_[0].get('title') or bvid
        try:
            res = _dm.download_danmaku_for_video(bvid, title, cfg=SETTINGS)
        except Exception as e:
            log(f'弹幕更新失败 {bvid}: {e}')
            continue
        for r in rows_:
            page = int(r.get('page') or 1)
            data = res.get(page)
            # 0条弹幕不写空ASS（对齐初始下载逻辑）
            if not data or int(data.get('count') or 0) <= 0 or not str(data.get('ass') or '').strip():
                continue
            try:
                fn = r.get('file_name') or 'danmaku.ass'
                tmp = tmpdir / fn
                tmp.write_text(data['ass'], encoding='utf-8')
                old_fid = r.get('remote_file_id') or ''
                if old_fid:
                    try:
                        cloud.remove([old_fid])
                    except Exception:
                        pass
                dir_id = cloud.ensure_dir(r.get('remote_path') or '')
                fid = cloud.upload(dir_id, str(tmp))
                try:
                    tmp.unlink()
                except Exception:
                    pass
                tsnow = time.strftime('%Y-%m-%d %H:%M:%S')
                _fdone = 1 if r.get('_do_freeze') else int(r.get('frozen_done') or 0)
                d1_exec('UPDATE danmaku_refresh SET remote_file_id=?, last_update=?, frozen_done=?, updated_at=? WHERE id=?',
                        (fid, now, _fdone, tsnow, r.get('id')))
                if old_fid:
                    d1_exec('UPDATE cloud_files SET remote_file_id=?, size=?, created_at=? WHERE remote_file_id=?',
                            (fid, len(data['ass'].encode('utf-8')), tsnow, old_fid))
                log(f'弹幕更新: {title[:24]} P{page} {data.get("count", 0)}条')
            except Exception as e:
                log(f'弹幕更新上传失败 {bvid} P{page}: {e}')


def _parallel_download(cmd, archive_path, platform, conc, timeout, src=None, entries_override=None):
    """按 concurrent_video 并发下载播放列表里的多个视频（B站/YouTube）。
    返回 True 表示已在本函数内完成/枚举成功；False 回退普通单进程 yt-dlp。
    src 用于充电视频过滤；entries_override 用于动态API枚举的条目。"""
    import re as _re
    from concurrent.futures import ThreadPoolExecutor as _TPE
    url = cmd[-1]
    base = cmd[:-1]
    _dl_t0 = time.time()
    pair_opts = {'-f', '--download-archive', '-o', '--max-downloads', '--playlist-end', '--concurrent-fragments',
                 '--sub-langs', '--limit-rate', '--sleep-requests', '--downloader', '--downloader-args',
                 '--ffmpeg-location', '--audio-format'}
    flag_drop = {'--write-thumbnail', '--write-info-json', '--write-description', '--write-comments',
                 '--write-subs', '--write-auto-subs', '--break-on-existing'}
    # 注意：--extract-audio 与 --audio-format 不能丢，audio_only 源走并行时也必须抽音
    enum = []
    i = 0
    while i < len(base):
        t = base[i]
        if t in pair_opts:
            i += 2
            continue
        if t in flag_drop:
            i += 1
            continue
        if t == '--yes-playlist':
            enum.append('--flat-playlist')
            i += 1
            continue
        enum.append(t)
        i += 1
    entries = []
    seen = set()
    if entries_override:
        for key, vid in entries_override:
            if not vid or vid in seen:
                continue
            seen.add(vid)
            entries.append((key, vid))
        log(f'并发下载: 使用预定条目 {len(entries)}（动态API/定向）')
    else:
        _api_e = None
        if platform == 'B站' and src is not None:
            try:
                _api_e = _bili_enum_via_api(src, url)
            except Exception:
                _api_e = None
        if _api_e is not None:
            for key, vid in _api_e:
                if not vid or vid in seen:
                    continue
                seen.add(vid)
                entries.append((key, vid))
            log(f'并发下载: B站API枚举 {len(entries)} 条')
            if not entries:
                # API 枚举成功但为空 = 该源确实没有可同步视频（如收藏夹被B站过滤）
                # 不应回退 yt-dlp：yt-dlp 对收藏夹里的合集条目(非BV)会 KeyError('bvid') 崩溃
                log('并发下载: 枚举无条目，本源无可同步视频，正常结束')
                return (True, 0)
        else:
            enum += ['--print', '%(extractor_key)s\t%(id)s', url]
            log('并发下载: 枚举播放列表...')
            try:
                r = subprocess.run(enum, capture_output=True, text=True, timeout=min(timeout, 900))
            except Exception as e:
                log(f'枚举失败，回退普通下载: {e}')
                return (False, 0)
            if r.returncode != 0:
                log(f'枚举失败(exit {r.returncode})，回退普通下载: {(r.stderr or "")[-200:]}')
                return (False, 0)
            for line in (r.stdout or '').splitlines():
                parts = line.strip().split('\t')
                if len(parts) != 2 or not parts[1] or parts[0] in ('', 'NA'):
                    continue
                if parts[1] in seen:
                    continue
                seen.add(parts[1])
                entries.append((parts[0], parts[1]))
            if not entries:
                log('并发下载: 枚举无条目，回退普通下载')
                return (False, 0)
        if platform == 'B站' and not all(_re.match(r'^BV[0-9A-Za-z]{10}$', vid) for _, vid in entries):
            log('并发下载: 检测到合集/分P条目，回退普通下载')
            return (False, 0)
    # 选择性下载（对齐原版 utils/model.rs）：历史视频按 selected_videos 过滤，
    # 发布时间 > 源 created_at 的新投稿自动放行（selected_videos=[] 即「只追新」）
    if platform == 'B站' and src is not None:
        _sel_on, _sel_list = _parse_selected_videos(src)
        if _sel_on:
            _kept = []
            _skipped = 0
            for key, vid in entries:
                _pub_ts = None
                try:
                    _vj = _bili_http_get('https://api.bilibili.com/x/web-interface/view?bvid=' + str(vid), timeout=20).json()
                    _pub_ts = (_vj.get('data') or {}).get('pubdate')
                except Exception:
                    pass
                if _selected_videos_allowed(src, vid, _pub_ts):
                    _kept.append((key, vid))
                else:
                    _skipped += 1
            entries = _kept
            log(f'选择性下载: 保留 {len(entries)} 条，跳过历史 {_skipped} 条')
    # 充电专享视频过滤（download_charge_videos=false 时跳过）
    if platform == 'B站' and src is not None and not src.get('download_charge_videos'):
        kept = []
        skipped = 0
        for key, vid in entries:
            if _re.match(r'^BV[0-9A-Za-z]{10}$', vid) and _is_charge_video(vid):
                skipped += 1
                continue
            kept.append((key, vid))
        if skipped:
            log(f'跳过充电专享视频 {skipped} 个（download_charge_videos=false）')
        entries = kept
    archived = set()
    try:
        for line in Path(archive_path).read_text(encoding='utf-8').splitlines():
            toks = line.split()
            if len(toks) >= 2:
                archived.add(toks[-1])
    except Exception:
        pass
    todo = [(k, vid) for k, vid in entries if vid not in archived]
    _max_dl = None
    for _i, _t in enumerate(base):
        if _t == '--max-downloads' and _i + 1 < len(base):
            try:
                _max_dl = int(base[_i + 1])
            except Exception:
                _max_dl = None
    if _max_dl is not None and _max_dl > 0:
        todo = todo[:_max_dl]
    log(f'并发下载: 枚举 {len(entries)}，待下载 {len(todo)}，并发 {conc}')
    if not todo:
        return (True, 0)
    worker_base = []
    i = 0
    while i < len(base):
        t = base[i]
        if t in ('--download-archive', '--max-downloads', '--playlist-end'):
            i += 2
            continue
        if t == '--break-on-existing':
            i += 1
            continue
        worker_base.append(t)
        i += 1

    def _one(idx_item):
        idx, (key, vid) = idx_item
        if platform == 'B站':
            u = f'https://www.bilibili.com/video/{vid}'
        else:
            u = f'https://www.youtube.com/watch?v={vid}'
        part_arch = archive_path + f'.part{idx}'
        try:
            if Path(part_arch).exists():
                Path(part_arch).unlink()
        except Exception:
            pass
        wcmd = worker_base + ['--download-archive', part_arch, u]
        # 原版 retry_failed_videos_once + 子任务重试：并行单视频失败重试2次(共3次)，
        # 指数退避；识别风控错误后放慢重试。
        _tries = 3
        _err = ''
        for _att in range(1, _tries + 1):
            try:
                rr = subprocess.run(wcmd, capture_output=True, text=True, timeout=timeout)
                if rr.returncode == 0:
                    return (idx, key, vid, 0, part_arch, '')
                _err = (rr.stderr or '')[-300:]
            except Exception as e:
                _err = str(e)
            if _att < _tries:
                _risk = any(k in str(_err) for k in ('412', '风控', 'risk', '429', 'Too Many Requests', '-403', '-509'))
                _wait = (30 if _risk else 3) * _att
                time.sleep(min(_wait, 60))
        return (idx, key, vid, 1, part_arch, _err)

    ok = 0
    with _TPE(max_workers=max(1, conc)) as ex:
        for idx, key, vid, rc, part_arch, err in ex.map(_one, enumerate(todo)):
            if rc == 0:
                ok += 1
                try:
                    extra = Path(part_arch).read_text(encoding='utf-8') if Path(part_arch).exists() else ''
                    if extra:
                        with open(archive_path, 'a', encoding='utf-8') as f:
                            f.write(extra if extra.endswith('\n') else extra + '\n')
                except Exception as e:
                    log(f'合并 archive 失败 {vid}: {e}')
            else:
                log(f'并发下载失败 {vid}: exit {rc} {err[-150:]}')
            try:
                if Path(part_arch).exists():
                    Path(part_arch).unlink()
            except Exception:
                pass
    log(f'并发下载完成: 成功 {ok}/{len(todo)} 耗时{time.time()-_dl_t0:.1f}s')
    return (True, len(todo) - ok)


def process_pending_danmaku(cloud):
    """处理面板「刷新弹幕」请求：按 danmaku_refresh 记录重新抓弹幕并替换云盘 ASS。"""
    try:
        d1_exec("CREATE TABLE IF NOT EXISTS pending_danmaku_refresh (id INTEGER PRIMARY KEY AUTOINCREMENT, bvid TEXT, title TEXT, created_at TEXT)")
        reqs = (d1_exec('SELECT * FROM pending_danmaku_refresh ORDER BY id').get('result') or [{}])[0].get('results') or []
    except Exception as e:
        log(f'读取弹幕刷新请求失败: {e}')
        return
    if not reqs:
        return
    import danmaku as _dm
    tmpdir = WORKDIR / 'dm_refresh'
    tmpdir.mkdir(exist_ok=True)
    for r in reqs:
        bvid = (r.get('bvid') or '').strip()
        title = r.get('title') or bvid
        try:
            drows = (d1_exec('SELECT * FROM danmaku_refresh WHERE bvid=?', (bvid,)).get('result') or [{}])[0].get('results') or []
            if not drows:
                # 旧记录兜底：按标题找云盘里的 .ass 文件（仅支持单P）
                maps = (d1_exec("SELECT id,remote_file_id,remote_path,file_name FROM cloud_files WHERE file_name LIKE '%.ass' AND (instr(local_path,?)>0 OR instr(file_name,?)>0)", (title, title)).get('result') or [{}])[0].get('results') or []
                if not maps:
                    log(f'刷新弹幕跳过: {title[:24]} 无历史弹幕记录（需同步过的视频）')
                    d1_exec('DELETE FROM pending_danmaku_refresh WHERE id=?', (r.get('id'),))
                    continue
                res = _dm.download_danmaku_for_video(bvid, title, cfg=SETTINGS)
                data = res.get(1)
                if not data:
                    log(f'刷新弹幕跳过: {title[:24]} 无弹幕数据')
                    d1_exec('DELETE FROM pending_danmaku_refresh WHERE id=?', (r.get('id'),))
                    continue
                for m in maps:
                    fn = m.get('file_name') or 'danmaku.ass'
                    tmp = tmpdir / fn
                    tmp.write_text(data['ass'], encoding='utf-8')
                    oldf = m.get('remote_file_id') or ''
                    if oldf:
                        try:
                            cloud.remove([oldf])
                        except Exception:
                            pass
                    did = cloud.ensure_dir(m.get('remote_path') or '')
                    fid = cloud.upload(did, str(tmp))
                    try:
                        tmp.unlink()
                    except Exception:
                        pass
                    now2 = time.strftime('%Y-%m-%d %H:%M:%S')
                    d1_exec('UPDATE cloud_files SET remote_file_id=?, size=?, created_at=? WHERE id=?',
                            (fid, len(data['ass'].encode('utf-8')), now2, m.get('id')))
                d1_exec('DELETE FROM pending_danmaku_refresh WHERE id=?', (r.get('id'),))
                log(f'弹幕刷新完成(旧记录回退): {title[:24]} {data.get("count", 0)}条')
                continue
            res = _dm.download_danmaku_for_video(bvid, title, cfg=SETTINGS)
            for dr in drows:
                page = int(dr.get('page') or 1)
                data = res.get(page)
                if not data or int(data.get('count') or 0) <= 0 or not str(data.get('ass') or '').strip():
                    continue
                fn = dr.get('file_name') or 'danmaku.ass'
                tmp = tmpdir / fn
                tmp.write_text(data['ass'], encoding='utf-8')
                old = dr.get('remote_file_id') or ''
                if old:
                    try:
                        cloud.remove([old])
                    except Exception:
                        pass
                did = cloud.ensure_dir(dr.get('remote_path') or '')
                fid = cloud.upload(did, str(tmp))
                try:
                    tmp.unlink()
                except Exception:
                    pass
                now = time.strftime('%Y-%m-%d %H:%M:%S')
                d1_exec('UPDATE danmaku_refresh SET remote_file_id=?, last_update=?, updated_at=? WHERE id=?',
                        (fid, int(time.time()), now, dr.get('id')))
                if old:
                    d1_exec('UPDATE cloud_files SET remote_file_id=?, size=?, created_at=? WHERE remote_file_id=?',
                            (fid, len(data['ass'].encode('utf-8')), now, old))
            d1_exec('DELETE FROM pending_danmaku_refresh WHERE id=?', (r.get('id'),))
            log(f'弹幕刷新完成: {title[:24]}')
        except Exception as e:
            log(f'弹幕刷新失败 {bvid}: {e}')


def _all_source_rel_dirs():
    """当前所有源的云盘相对目录集合（用于删除源时避免误删共享目录）。"""
    try:
        rows = (d1_exec("SELECT id,name,type,cloud_dir FROM sources").get('result') or [{}])[0].get('results') or []
    except Exception:
        rows = []
    rr = str(SETTINGS.get('mobile139_remote_root') or '').strip()
    out = []
    for s in rows:
        sub = _source_rel_dir(s, platform_of(s))
        out.append('/'.join([p for p in [rr, sub] if p]))
    return out



def _source_rel_overlaps(rel):
    """返回与 rel 重叠的其他源（同目录 / 嵌套）及其 synced_items 数量。"""
    try:
        rows = (d1_exec("SELECT s.id,s.name,s.type,s.cloud_dir,(SELECT COUNT(*) FROM synced_items i WHERE i.source_id=s.id) AS vids FROM sources s").get('result') or [{}])[0].get('results') or []
    except Exception:
        rows = []
    rr = str(SETTINGS.get('mobile139_remote_root') or '').strip()
    out = []
    for s0 in rows:
        sub = (s0.get('cloud_dir') or '').strip() or f"{platform_of(s0)}/{s0.get('name') or ''}"
        orel = '/'.join([p for p in [rr, sub] if p])
        if not orel:
            continue
        if orel == rel or orel.startswith(rel + '/') or rel.startswith(orel + '/'):
            out.append({'id': s0.get('id'), 'rel': orel, 'vids': int(s0.get('vids') or 0)})
    return out

def _paused_platforms():
    raw = SETTINGS.get('paused_scan_platforms') or []
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except Exception:
            raw = [x.strip() for x in raw.replace('，', ',').split(',') if x.strip()]
    if not isinstance(raw, list):
        raw = []
    alias = {'bilibili': 'B站', 'b站': 'B站', 'youtube': 'YouTube', 'douyin': '抖音', 'tiktok': 'TikTok'}
    out = set()
    for x in raw:
        s0 = str(x).strip()
        if s0:
            out.add(alias.get(s0.lower(), s0))
    return out


def _upper_root_rel():
    """UP主缓存云端目录：remote_root + upper_path（默认 upper_face）。"""
    rr = str(SETTINGS.get('mobile139_remote_root') or '').strip()
    raw = str(SETTINGS.get('upper_path') or '').strip().replace('\\', '/')
    if not raw:
        up = 'upper_face'
    elif raw.startswith('/') or (raw.split('/')[0] and ':' in raw.split('/')[0]):
        up = raw.rstrip('/').split('/')[-1] or 'upper_face'
    else:
        up = '/'.join([x for x in raw.split('/') if x and x not in ('.', '..')]) or 'upper_face'
    return '/'.join([x for x in [rr, up] if x])


def _resolve_ffmpeg(exe=False):
    """解析 ffmpeg 路径：配置可能是目录或可执行文件。
    - exe=True：返回可执行文件路径（封面转换 subprocess 用）
    - exe=False：返回给 yt-dlp --ffmpeg-location 的值（目录或文件均可）
    """
    raw = str(SETTINGS.get('ffmpeg_path') or '').strip()
    if not raw:
        return shutil.which('ffmpeg') if exe else ''
    if Path(raw).is_dir():
        cand = Path(raw) / ('ffmpeg.exe' if os.name == 'nt' else 'ffmpeg')
        return str(cand) if cand.exists() else (shutil.which('ffmpeg') if exe else raw)
    if exe:
        return raw
    return raw


def _migrate_auto_source_path(cloud, srow, remote_root):
    """把无 cloud_dir 的自动订阅源迁到快捷路径模板目录（合集进 合集/<名>/Season 01）。"""
    typ = str(srow.get('type') or '')
    nm = str(srow.get('name') or '')
    if typ not in ('collection', 'favorite') or not nm:
        return 0
    desired = _render_quick_path(typ, nm)
    if not desired:
        return 0
    rr = str(remote_root or '').strip('/')
    platform = platform_of(srow)
    old_root = '/'.join([p for p in [rr, platform, nm] if p])
    tmp_src = dict(srow)
    tmp_src['cloud_dir'] = desired
    new_base = _source_rel_dir(tmp_src, platform)
    if typ == 'collection':
        new_root = '/'.join([p for p in [rr, new_base, nm] if p])
        _fs = str(SETTINGS.get('folder_structure') or 'Season {{season_pad}}').strip()
        _fs = (_fs.replace('{{season_pad}}', '01').replace('{{season}}', '1').replace('{{year}}', '').strip('/') or 'Season 01')
        season_dir = '/'.join([new_root, _fs])
    else:
        new_root = '/'.join([p for p in [rr, new_base] if p])
        season_dir = ''
    try:
        maps = (d1_exec('SELECT id,remote_file_id,remote_path,file_name FROM cloud_files WHERE remote_path=? OR remote_path LIKE ?',
                        (old_root, old_root + '/%')).get('result') or [{}])[0].get('results') or []
    except Exception:
        maps = []
    moved = 0
    failed = 0
    for m in maps:
        rp = str(m.get('remote_path') or '')
        suffix = rp[len(old_root):] if rp.startswith(old_root) else ''
        fname = str(m.get('file_name') or '')
        if typ == 'collection':
            import re as _re_mv
            if _re_mv.match(r'^S\d+E\d+', fname) or fname.lower() == 'season.nfo':
                target = season_dir
            else:
                target = new_root
        else:
            target = new_root + suffix
        if not target or target == rp:
            continue
        fid = str(m.get('remote_file_id') or '')
        _md = WORKDIR / 'auto_mig_tmp' / str(m.get('id'))
        tmp = _md / fname
        try:
            _md.mkdir(parents=True, exist_ok=True)
            if fid:
                cloud.download_file(fid, str(tmp))
            did = cloud.ensure_dir(target)
            real_target = cloud.real_path(target)
            new_fid = cloud.upload(did, str(tmp))
            d1_exec('UPDATE cloud_files SET remote_path=?, remote_file_id=? WHERE id=?', (real_target, new_fid, m.get('id')))
            try:
                d1_exec('UPDATE danmaku_refresh SET item_key=?, remote_path=?, remote_file_id=? WHERE item_key=?',
                        (real_target + '/' + fname, real_target, new_fid, rp + '/' + fname))
            except Exception:
                pass
            try:
                if fid:
                    cloud.remove([fid])
            except Exception:
                pass
            moved += 1
        except Exception as e:
            failed += 1
            log(f'自动订阅路径迁移失败 {rp}/{fname}: {str(e)[:100]}')
        finally:
            try:
                if tmp.exists():
                    tmp.unlink()
            except Exception:
                pass
    if failed:
        log(f'自动订阅路径迁移未完成(失败 {failed} 个)，保留 cloud_dir 下轮重试: {nm}')
        return moved
    try:
        d1_exec('UPDATE sources SET cloud_dir=?, updated_at=? WHERE id=?',
                (desired, time.strftime('%Y-%m-%d %H:%M:%S'), srow['id']))
    except Exception:
        pass
    log(f'自动订阅路径迁移: {nm} -> {desired}, 迁移 {moved} 个文件')
    return moved


def sync_subscribed_sources(cloud, remote_root):
    """对齐用户需求：自动同步B站订阅的合集/收藏夹。
    每次同步枚举 /x/v3/fav/folder/collected/list：
    - 新订阅的合集(type=21)/收藏夹(type=11) → 自动加源(auto_subscribe=1, scan_deleted_videos=1)
    - 已取消订阅且由本功能管理的源 → 入队删除源+清云盘
    安全护栏：API失败/空列表/无凭证时不做任何删除，只处理 auto_subscribe=1 的源。
    """
    if not SETTINGS.get('auto_subscribe_enabled'):
        return
    # 1) 枚举订阅的合集/收藏夹（分页）
    subs = []
    try:
        nav = _bili_http_get('https://api.bilibili.com/x/web-interface/nav', timeout=20).json()
        uid = str((nav.get('data') or {}).get('mid') or '')
        if not uid:
            log('订阅自动同步：未获取到UID，跳过'); return
        for pn in range(1, 21):
            j = _bili_http_get(
                f'https://api.bilibili.com/x/v3/fav/folder/collected/list?up_mid={uid}&pn={pn}&ps=20&platform=web',
                timeout=20).json()
            if j.get('code') != 0:
                raise RuntimeError(f'订阅API code={j.get("code")}')
            items = (j.get('data') or {}).get('list') or []
            if not items:
                break
            for it in items:
                tp = int(it.get('type') or 0)
                if tp not in (11, 21):
                    continue
                subs.append({
                    'key': f'{"favorite" if tp == 11 else "collection"}:{it.get("id")}',
                    'type': 'favorite' if tp == 11 else 'collection',
                    'sid': str(it.get('id') or ''),
                    'name': str(it.get('title') or '').strip(),
                    'up_mid': str((it.get('upper') or {}).get('mid') or ''),
                    'up_name': str((it.get('upper') or {}).get('name') or ''),
                })
            if len(items) < 20:
                break
    except Exception as e:
        log(f'订阅自动同步：枚举失败，跳过本轮（不删除任何源）: {str(e)[:100]}')
        return
    # 自己的收藏夹（“我的收藏”同样自动同步）
    try:
        jc = _bili_http_get(f'https://api.bilibili.com/x/v3/fav/folder/created/list-all?up_mid={uid}', timeout=20).json()
        if jc.get('code') == 0:
            for it in ((jc.get('data') or {}).get('list') or []):
                fid = str(it.get('id') or it.get('fid') or '')
                if not fid:
                    continue
                subs.append({
                    'key': f'favorite:{fid}', 'type': 'favorite', 'sid': fid,
                    'name': str(it.get('title') or '').strip(), 'up_mid': '', 'up_name': '',
                })
    except Exception as e:
        log(f'订阅自动同步：枚举我的收藏夹失败，跳过该部分: {str(e)[:80]}')
    if not subs:
        log('订阅自动同步：订阅列表为空，跳过本轮（不删除任何源）')
        return
    # 兼容旧表：确保 auto_subscribe 列存在
    global _AUTO_SUBSCRIBE_COL_READY
    if not _AUTO_SUBSCRIBE_COL_READY:
        try:
            d1_exec('ALTER TABLE sources ADD COLUMN auto_subscribe INTEGER NOT NULL DEFAULT 0')
        except Exception:
            pass
        _AUTO_SUBSCRIBE_COL_READY = True
    # 稍后再看是固定单源(无ID)，纳入自动订阅管理；与订阅合集/收藏夹一起走接管/新增逻辑
    subs.append({
        'key': 'watch_later:', 'type': 'watch_later', 'sid': '',
        'name': '稍后再看', 'up_mid': '', 'up_name': '',
    })
    # 2) 读取当前 auto_subscribe=1 的源
    try:
        rows = (d1_exec('SELECT id,type,source_id,name,cloud_dir FROM sources WHERE auto_subscribe=1').get('result') or [{}])[0].get('results') or []
    except Exception as e:
        log(f'订阅自动同步：读取源失败，跳过: {str(e)[:80]}')
        return
    import re as _re_subsrc
    def _norm_key(t, sid):
        sid = str(sid or '')
        if t == 'collection':
            m = _re_subsrc.search(r'(\d+)$', sid)
            return 'collection:' + (m.group(1) if m else sid)
        return f'{t}:{sid}'
    existing = {_norm_key(r.get('type'), r.get('source_id')): r for r in rows}
    want = {s['key']: s for s in subs}
    now_s = time.strftime('%Y-%m-%d %H:%M:%S')
    # 已有自动源若 cloud_dir 为空：按快捷路径模板补齐并迁移已有云盘文件（单调一次）
    for _r in rows:
        try:
            if str(_r.get('cloud_dir') or '').strip():
                continue
            if _r.get('type') not in ('collection', 'favorite'):
                continue
            _migrate_auto_source_path(cloud, _r, remote_root)
        except Exception as _e:
            log(f'自动订阅路径迁移异常 {_r.get("name")}: {str(_e)[:100]}')
    # 3) 新增订阅源；若已有同类型同ID的手动源则直接接管(标记auto_subscribe=1)，避免重复
    try:
        all_rows = (d1_exec('SELECT id,type,source_id FROM sources').get('result') or [{}])[0].get('results') or []
    except Exception:
        all_rows = []
    all_by_key = {_norm_key(r.get('type'), r.get('source_id')): r for r in all_rows}
    added = 0
    for key, s in want.items():
        if key in existing:
            continue
        if key in all_by_key:
            try:
                d1_exec('UPDATE sources SET auto_subscribe=1, scan_deleted_videos=1, updated_at=? WHERE id=?',
                        (now_s, all_by_key[key]['id']))
                log(f'订阅自动同步：接管已有源 {s["name"]} (id={all_by_key[key]["id"]})')
            except Exception:
                pass
            continue
        if not s['name'] or (not s['sid'] and s['type'] != 'watch_later'):
            continue
        # watch_later 是固定单源，无 source_id
        if s['type'] == 'watch_later':
            source_id = ''
        else:
            source_id = s['sid'] if s['type'] == 'favorite' else (f"{s['up_mid']}:{s['sid']}" if s['up_mid'] else s['sid'])
        try:
            d1_exec(
                'INSERT INTO sources(type,name,enabled,source_id,cloud_dir,property,scan_deleted_videos,'
                'scan_deleted_once,download_subtitle,download_danmaku,download_charge_videos,auto_subscribe,created_at,updated_at) '
                'VALUES(?,?,1,?,?,?,?,?,?,?,?,?,?,?)',
                (s['type'], s['name'], source_id, _render_quick_path(s['type'], s['name']), '{}', 1, 0, 1, 1, 1, 1, now_s, now_s))
            added += 1
            log(f'订阅自动同步：新增源 {s["type"]} {s["name"]} ({source_id})')
        except Exception as e:
            log(f'订阅自动同步：新增源失败 {s["name"]}: {str(e)[:80]}')
    # 4) 删除已取消订阅的自动源（只处理 auto_subscribe=1）
    # 安全护栏：B站订阅接口偶发分页/字段波动，单轮只删 1 个；超过 1 个一律不删并告警，
    # 避免一次 API 抖动把多个合集及云盘文件全清掉。
    to_remove = [r for key, r in existing.items() if key not in want]
    if len(to_remove) > 1:
        log(f'订阅自动同步：检测到 {len(to_remove)} 个源可能取消订阅（{", ".join(str(r.get("name")) for r in to_remove)}），超过单轮删除上限 1，全部跳过以防误删')
        to_remove = []
    removed = 0
    for r in to_remove:
        try:
            rid = r['id']
            sub_dir = _source_rel_dir(r, platform_of(r))
            # 合集实际文件在 <base>/<合集名>/Season 01 下：删除 rel 精确到合集目录
            if r.get('type') == 'collection' and r.get('name'):
                sub_dir = sub_dir + '/' + str(r.get('name'))
            rel_dir = '/'.join([p for p in [remote_root, sub_dir] if p])
            d1_exec('INSERT INTO pending_source_deletions(source_id,name,type,rel_dir,created_at) VALUES(?,?,?,?,?)',
                    (rid, r.get('name') or '', r.get('type') or '', rel_dir, now_s))
            # 同步清理该源的视频删除队列
            try:
                vrows = (d1_exec('SELECT item_key,title FROM synced_items WHERE source_id=?', (rid,)).get('result') or [{}])[0].get('results') or []
                for vr in vrows:
                    vk = str(vr.get('item_key') or '').split()[-1]
                    if vk:
                        d1_exec('INSERT INTO pending_deletions(video_key,title,created_at) VALUES(?,?,?)', (vk, vr.get('title') or '', now_s))
            except Exception:
                pass
            d1_exec('DELETE FROM danmaku_refresh WHERE source_id=?', (rid,))
            d1_exec('DELETE FROM download_tasks WHERE source_id=?', (rid,))
            d1_exec('DELETE FROM synced_items WHERE source_id=?', (rid,))
            d1_exec('DELETE FROM sources WHERE id=?', (rid,))
            removed += 1
            log(f'订阅自动同步：取消订阅，删除源 {r.get("name")} ({rel_dir})')
        except Exception as e:
            log(f'订阅自动同步：删除源失败 {r.get("name")}: {str(e)[:80]}')
    if added or removed:
        log(f'订阅自动同步完成：新增 {added}，删除 {removed}')


_QUICK_PATH_DEFAULTS = {
    'favorite': 'B站/收藏夹/{{name}}',
    'collection': 'B站/合集/{{name}}',
    'submission': 'B站',
    'bangumi': 'B站/番剧/{{name}}',
}


def _render_quick_path(stype, name):
    """按快捷订阅路径模板（与前端 quickPathFor 同默认值）渲染 cloud_dir。"""
    import re as _re_qp
    key = str(stype or '') + '_quick_path'
    tpl = SETTINGS.get(key)
    if tpl is None or not str(tpl).strip():
        tpl = _QUICK_PATH_DEFAULTS.get(stype, '')
    tpl = str(tpl or '').strip()
    if not tpl:
        return ''
    nm = _re_qp.sub(r'[\\/:*?"<>|]', '_', str(name or '')).strip()
    out = tpl.replace('{{name}}', nm).replace('{{upper_name}}', '').replace('//', '/').strip('/')
    return out


def _source_rel_dir(src, platform):
    """源的云盘目录前缀：优先 cloud_dir；否则按平台/类型自动分（合集/收藏夹/番剧分类层）。"""
    custom = str((src or {}).get('cloud_dir') or '').strip().strip('/')
    st = (src or {}).get('type')
    nm = str((src or {}).get('name') or '').strip()
    if custom:
        # 合集统一模板还会再加一次合集名：cloud_dir 已以合集名结尾时去重，避免 合集名/合集名
        if st == 'collection' and nm:
            if custom == nm:
                custom = ''
            elif custom.endswith('/' + nm):
                custom = custom[:-len(nm) - 1].strip('/')
        if custom:
            return custom
    if st == 'collection':
        return f'{platform}/合集'
    if st == 'favorite':
        return f'{platform}/收藏夹/{nm}'
    return f'{platform}/{nm}'


def _protected_source_rel_dirs():
    """所有存在源的云盘目录（含已禁用） + 待迁移的旧/新目录，返回降序列表；查询失败返回 None。"""
    try:
        resp = d1_exec("SELECT id,name,type,cloud_dir FROM sources")
        if not isinstance(resp, dict) or 'result' not in resp:
            return None
        rows = (resp.get('result') or [{}])[0].get('results') or []
    except Exception:
        return None
    rr = str(SETTINGS.get('mobile139_remote_root') or '').strip()
    dirs = set()
    for s in rows:
        sub = _source_rel_dir(s, platform_of(s))
        rel = '/'.join([p for p in [rr, sub] if p])
        if rel:
            dirs.add(rel)
    try:
        mresp = d1_exec('SELECT old_rel_dir,new_rel_dir FROM pending_source_moves')
        if isinstance(mresp, dict) and 'result' in mresp:
            for m in ((mresp.get('result') or [{}])[0].get('results') or []):
                for k in ('old_rel_dir', 'new_rel_dir'):
                    v = (m.get(k) or '').strip()
                    if v:
                        dirs.add(v)
    except Exception:
        pass
    return sorted(dirs, key=len, reverse=True)


def _regen_existing_nfos(cloud):
    """根据 D1 cloud_files + B站 API 重新生成云盘上已有 .nfo（修正旧版内容/日期/重复字段问题）。
    不重下媒体，只更新 .nfo 文件。"""
    import nfo as _nfo
    import re as _re_n
    cfg = SETTINGS
    try:
        srcs = (d1_exec("SELECT * FROM sources WHERE enabled=1").get('result') or [{}])[0].get('results') or []
    except Exception as e:
        log(f'NFO重建: 读取源失败 {e}')
        return 0
    total = 0
    for src in srcs:
        sid = src.get('id')
        stype = str(src.get('type') or '')
        try:
            rows = (d1_exec("SELECT id,remote_file_id,remote_path,file_name,video_key FROM cloud_files WHERE source_id=? AND lower(file_name) LIKE '%.nfo'", (sid,)).get('result') or [{}])[0].get('results') or []
        except Exception:
            rows = []
        if not rows:
            continue
        try:
            vrows = (d1_exec('SELECT item_key,title FROM synced_items WHERE source_id=?', (sid,)).get('result') or [{}])[0].get('results') or []
        except Exception:
            vrows = []
        infos = {}
        order = []
        for vr in vrows:
            key = str(vr.get('item_key') or '').split()[-1]
            bv = _re_n.sub(r'_p\d+$', '', key)
            if not bv or bv in infos:
                continue
            info = {'id': bv}
            try:
                _enrich_bili_info(info)
            except Exception:
                pass
            if not info.get('title'):
                info['title'] = str(vr.get('title') or '')
            infos[bv] = info
            order.append(bv)
        if not infos:
            continue
        # 收藏时间（favorite/watch_later）
        if stype in ('favorite', 'watch_later') and str(cfg.get('nfo_time_type') or 'favtime') == 'favtime':
            try:
                mp = _fetch_fav_time_map(src)
                for bv, info in infos.items():
                    ts = mp.get(bv)
                    if ts:
                        info['fav_time'] = time.strftime('%Y%m%d', time.gmtime(int(ts) + 28800))
                        info['fav_time_full'] = time.strftime('%Y-%m-%d %H:%M:%S', time.gmtime(int(ts) + 28800))
            except Exception:
                pass
        first = infos.get(order[0]) if order else {}
        _src_cnt = 0
        _cm = _fetch_collection_meta(src) if stype == 'collection' else {}
        show_name = _cm.get('name') or str(src.get('name') or '')
        uploader = _nfo._clean(first.get('uploader') or '')
        face = first.get('uploader_face') or ''
        uid = str(first.get('uploader_id') or '')
        poster = _cm.get('cover') or first.get('thumbnail') or ''
        _col_uid = _cm.get('link') or str(first.get('id') or '')
        _col_total = _cm.get('total') or len(infos)
        for r in rows:
            fname = str(r.get('file_name') or '')
            low = fname.lower()
            vk = str(r.get('video_key') or '')
            bv = _re_n.sub(r'_p\d+$', '', vk)
            content = None
            try:
                if low == 'tvshow.nfo':
                    content = _nfo.tvshow_nfo(show_name, uploader, first.get('uploader_sign') or '',
                                              _nfo._aired_dt(first, cfg), poster, poster, cfg, face, uid,
                                              total_seasons=1, total_episodes=_col_total,
                                              bvid=str(first.get('id') or ''))
                elif low == 'season.nfo':
                    content = _nfo.season_nfo(show_name, 1, first.get('description') or '',
                                              _nfo._aired_dt(first, cfg), cfg, total_episodes=_col_total,
                                              bvid=_col_uid, uploader=uploader,
                                              uploader_face=face, uploader_id=uid,
                                              poster_url=poster, fanart_url=poster, genres=_nfo._genres(first, cfg), suppress_season_label=True)
                else:
                    info = infos.get(bv)
                    if not info:
                        continue
                    mm = _re_n.match(r'^S(\d+)E(\d+)', fname)
                    if mm:
                        content = _nfo.episode_nfo(info, int(mm.group(1)), int(mm.group(2)), cfg)
                    else:
                        content = _nfo.movie_nfo(info, cfg)
            except Exception as e:
                log(f'NFO重建生成失败 {fname}: {str(e)[:100]}')
                continue
            if not content:
                continue
            rdir = str(r.get('remote_path') or '').strip()
            old_fid = str(r.get('remote_file_id') or '')
            _rp = WORKDIR / 'nfo_regen' / f"{sid}_{r.get('id')}"
            tmp = _rp / fname
            try:
                _rp.mkdir(parents=True, exist_ok=True)
                tmp.write_text(content, encoding='utf-8')
                try:
                    if old_fid:
                        cloud.remove([old_fid])
                except Exception:
                    pass
                did = cloud.ensure_dir(rdir)
                real_dir = cloud.real_path(rdir)
                new_fid = cloud.upload(did, str(tmp))
                d1_exec('UPDATE cloud_files SET remote_file_id=?, size=?, remote_path=? WHERE id=?',
                        (new_fid, tmp.stat().st_size, real_dir, r.get('id')))
                total += 1
                _src_cnt += 1
            except Exception as e:
                log(f'NFO重建上传失败 {fname}: {str(e)[:100]}')
            finally:
                try:
                    if tmp.exists():
                        tmp.unlink()
                except Exception:
                    pass
        if _src_cnt:
            log(f'NFO重建: 已更新 {src.get("name")} 的 {_src_cnt} 个 nfo')
    if total:
        log(f'NFO重建完成: 共更新 {total} 个 nfo')
    return total


def _api_info_for_bvid(bvid, page=1):
    """用 api.bilibili.com（非网页）构造 yt-dlp 可直接 --load-info-json 的 info.json。
    返回 (info_dict, list_of_page_bvids)；用于 B站网页 412 风控时降级下载。
    """
    import datetime as _dt
    vj = _bili_http_get('https://api.bilibili.com/x/web-interface/view?bvid=' + bvid, timeout=20).json()
    v = vj.get('data') or {}
    aid, cid = v.get('aid'), v.get('cid')
    if not aid or not cid:
        raise RuntimeError('view API 无 aid/cid')
    pages = v.get('pages') or []
    if page > 1 and pages:
        cid = pages[page - 1].get('cid') or cid
    pj = _bili_http_get(_wbi_signed_url('/x/player/playurl', {
        'aid': str(aid), 'cid': str(cid), 'bvid': bvid, 'qn': '80', 'fnval': '16', 'fourk': '1',
    }), timeout=20).json()
    dash = ((pj.get('data') or {}).get('dash') or {})
    owner = v.get('owner') or {}
    pubdate = int(v.get('pubdate') or 0)
    hd = {'Referer': 'https://www.bilibili.com/',
          'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120 Safari/537.36'}
    formats = []
    for i, f in enumerate(dash.get('video') or []):
        vc = str(f.get('codecs') or '').split('.')[0]
        formats.append({
            'format_id': f'v{i}', 'format': f"{f.get('height')}p {vc}",
            'url': f['baseUrl'], 'vcodec': vc or 'avc1', 'acodec': 'none',
            'width': f.get('width'), 'height': f.get('height'),
            'ext': 'm4s', 'protocol': 'http', 'http_headers': hd,
            'filesize': f.get('size'), 'tbr': round(float(f.get('bandwidth') or 0) / 1000, 1),
        })
    for i, f in enumerate(dash.get('audio') or []):
        ac = str(f.get('codecs') or '').split('.')[0]
        formats.append({
            'format_id': f'a{i}', 'format': f'audio {ac}',
            'url': f['baseUrl'], 'vcodec': 'none', 'acodec': ac or 'mp4a',
            'ext': 'm4s', 'protocol': 'http', 'http_headers': hd,
            'filesize': f.get('size'), 'tbr': round(float(f.get('bandwidth') or 0) / 1000, 1),
        })
    if not formats:
        raise RuntimeError('playurl 无 DASH 流')
    vid = f'{bvid}_p{page}' if len(pages) > 1 else bvid
    info = {
        'id': vid, 'extractor': 'bilibili', 'extractor_key': 'BiliBili',
        'title': v.get('title') or bvid, 'webpage_url': f'https://www.bilibili.com/video/{bvid}',
        'ext': 'mp4', 'formats': formats,
        'uploader': owner.get('name') or '', 'uploader_id': str(owner.get('mid') or ''),
        'timestamp': pubdate,
        'upload_date': _dt.datetime.utcfromtimestamp(pubdate + 28800).strftime('%Y%m%d') if pubdate else '',
        'description': v.get('desc') or '', 'thumbnail': v.get('pic') or '',
        'duration': v.get('duration') or 0,
        'view_count': (v.get('stat') or {}).get('view'),
        'like_count': (v.get('stat') or {}).get('like'),
        'categories': [v.get('tname')] if v.get('tname') else [],
        'tags': [], 'playlist': (v.get('title') or bvid), 'playlist_index': page,
    }
    return info, [f'{bvid}_p{i}' for i in range(1, len(pages) + 1)] if len(pages) > 1 else [bvid]


def _download_bili_via_api(src, out, platform, fmt, archive, log_fn=None):
    """B站网页 412 风控时的降级下载：全走 api.bilibili.com 枚举 + playurl，
    用 --load-info-json 让 yt-dlp 仅下载/合并媒体，不访问 www.bilibili.com 网页。
    返回 (成功数, 失败数)。
    """
    import re as _re_da
    url = normalize_source_url(src)
    try:
        enum = _bili_enum_via_api(src, url)
    except Exception:
        enum = None
    if not enum:
        return (0, 1)
    archived = set()
    try:
        for ln in Path(archive).read_text(encoding='utf-8').splitlines():
            toks = ln.split()
            if len(toks) >= 2:
                archived.add(toks[-1])
    except Exception:
        pass
    _vtpl = (SETTINGS.get('video_name') or '{{upper_name}}/{{title}}').strip()
    _ptpl = (SETTINGS.get('page_name') or '{{upper_name}}-{{title}}-{{pubtime|%Y%m%d}}').strip()
    if str(src.get('type') or '') == 'collection':
        _vtpl = (SETTINGS.get('collection_unified_name') or 'S01E{{episode_pad}} - {{title}}').strip()
        _ptpl = ''
        _vtpl = _vtpl.replace('{{#if is_multi_page}}P{{pid_pad}}{{/if}}', '')
    ok = 0
    fail = 0
    for idx, (_k, bvid) in enumerate(enum, 1):
        if not _re_da.match(r'^BV[0-9A-Za-z]{10}$', str(bvid)):
            continue
        if bvid in archived:
            continue
        try:
            info, _ = _api_info_for_bvid(bvid, 1)
            _itpl = _vtpl if str(src.get('type') or '') == 'collection' else (_vtpl + '/' + _ptpl)
            if str(src.get('type') or '') == 'collection':
                _itpl = _itpl.replace('{{episode_pad}}', '%02d' % idx).replace('{{episode}}', str(idx))
            _out_tpl = template_to_ytdlp(_itpl)
            # 把 CDN URL 重写走 CF Worker 中转（worker 出口不被 B站 412/403 风控）
            _wbase = str(SETTINGS.get('worker_url') or '').strip().rstrip('/')
            _wtoken = str(SETTINGS.get('admin_password') or 'admin123').strip()
            if _wbase and str(SETTINGS.get('relay_provider') or 'cf').lower() != 'edgeone':
                import urllib.parse as _up_q
                for _f in info.get('formats') or []:
                    _u = str(_f.get('url') or '')
                    if _u.startswith('http'):
                        _f['url'] = _wbase + '/api/bili/relay?token=' + _up_q.quote(_wtoken, safe='') + '&url=' + _up_q.quote(_u, safe='')
            _ifile = WORKDIR / f'api_info_{bvid}.json'
            _ifile.write_text(json.dumps(info, ensure_ascii=False), encoding='utf-8')
            cmd = ['yt-dlp', '--no-warnings', '--load-info-json', str(_ifile), '-f', fmt,
                   '-o', str(out / _out_tpl)]
            if SETTINGS.get('ffmpeg_path'):
                cmd += ['--ffmpeg-location', str(SETTINGS['ffmpeg_path'])]
            else:
                _ffp = _resolve_ffmpeg(False)
                if _ffp:
                    cmd += ['--ffmpeg-location', _ffp]
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=int(SETTINGS.get('timeout') or 900))
            if r.returncode != 0:
                fail += 1
                log(f'API降级下载失败 {bvid}: {(r.stderr or "")[-180:]}')
            else:
                ok += 1
                with open(archive, 'a', encoding='utf-8') as f:
                    f.write(f'BiliBili {bvid}\n')
            try:
                _ifile.unlink()
            except Exception:
                pass
        except Exception as e:
            fail += 1
            log(f'API降级下载异常 {bvid}: {str(e)[:120]}')
    return (ok, fail)


def _regen_missing_episode_assets(cloud):
    """一次性补齐 S01E01/S01E02 这类只有 mp4、缺 nfo/ass/fanart 的附属文件。
    从 D1 synced_items + B站 view API 取元数据，不重下视频。"""
    import re as _re_me
    import nfo as _nfo
    import danmaku as _dm
    cfg = SETTINGS
    try:
        srcs = (d1_exec("SELECT * FROM sources WHERE enabled=1").get('result') or [{}])[0].get('results') or []
    except Exception:
        return 0
    cnt = 0
    for src in srcs:
        sid = src.get('id')
        stype = str(src.get('type') or '')
        if stype not in ('collection', 'bangumi'):
            continue
        try:
            files = (d1_exec("SELECT id,remote_path,file_name,remote_file_id,video_key,size FROM cloud_files WHERE source_id=?", (sid,)).get('result') or [{}])[0].get('results') or []
        except Exception:
            files = []
        try:
            vrows = (d1_exec("SELECT item_key,title FROM synced_items WHERE source_id=?", (sid,)).get('result') or [{}])[0].get('results') or []
        except Exception:
            vrows = []
        vmap = {}
        for vr in vrows:
            bv = _re_me.sub(r'_p\d+$', '', str(vr.get('item_key') or '').split()[-1])
            if bv:
                vmap[bv] = str(vr.get('title') or '')
        by_vid = {}
        for f in files:
            bv = str(f.get('video_key') or '')
            if bv:
                by_vid.setdefault(bv, []).append(f)
        for bv, flist in by_vid.items():
            names = {str(f.get('file_name') or '') for f in flist}
            has_mp4 = any(n.lower().endswith(('.mp4', '.mkv', '.flv', '.webm')) for n in names)
            if not has_mp4:
                continue
            if any(n.lower().endswith('.nfo') for n in names) and any(n.lower().endswith('.ass') for n in names) and any('-fanart.jpg' in n.lower() for n in names):
                continue
            info = {'id': bv}
            try:
                _enrich_bili_info(info)
            except Exception:
                pass
            if not info.get('title'):
                info['title'] = vmap.get(bv, '')
            ep_f = next((f for f in flist if str(f.get('file_name') or '').lower().endswith(('.mp4', '.mkv', '.flv', '.webm'))), None)
            if not ep_f:
                continue
            rp = str(ep_f.get('remote_path') or '')
            base = str(ep_f.get('file_name') or '').rsplit('.', 1)[0]
            mm = _re_me.match(r'^S(\d+)E(\d+)', base)
            season = int(mm.group(1)) if mm else 1
            ep = int(mm.group(2)) if mm else 1
            _cd = WORKDIR / 'ep_assets_regen' / str(sid) / bv
            _cd.mkdir(parents=True, exist_ok=True)
            def _upload_fn(fn, content=None, srcp=None):
                nonlocal cnt
                tmp = _cd / fn
                try:
                    if content is not None:
                        tmp.write_text(content, encoding='utf-8')
                    elif srcp and srcp.exists():
                        shutil.copyfile(srcp, tmp)
                    else:
                        return
                    did = cloud.ensure_dir(rp)
                    fid = cloud.upload(did, str(tmp))
                    old = (d1_exec("SELECT id,remote_file_id FROM cloud_files WHERE remote_path=? AND file_name=?", (rp, fn)).get('result') or [{}])[0].get('results') or []
                    for r in old:
                        if r.get('remote_file_id'):
                            try: cloud.remove([str(r['remote_file_id'])])
                            except Exception: pass
                        d1_exec('DELETE FROM cloud_files WHERE id=?', (r.get('id'),))
                    d1_exec('INSERT OR REPLACE INTO cloud_files(local_path,remote_path,remote_file_id,file_name,size,created_at,video_key,source_id) VALUES(?,?,?,?,?,?,?,?)',
                            (str(tmp), cloud.real_path(rp), fid, fn, tmp.stat().st_size,
                             time.strftime('%Y-%m-%d %H:%M:%S'), bv, sid))
                    cnt += 1
                except Exception as e:
                    log(f'补齐附属文件失败 {fn}: {str(e)[:100]}')
                finally:
                    try:
                        if tmp.exists(): tmp.unlink()
                    except Exception: pass
            if not any(n.lower().endswith('.nfo') for n in names):
                _upload_fn(base + '.nfo', content=_nfo.episode_nfo(info, season, ep, cfg))
            try:
                pages = _dm.download_danmaku_for_video(bv, info.get('title') or vmap.get(bv, ''), cfg=cfg)
                data = (pages or {}).get(1)
                if data and int(data.get('count') or 0) > 0 and str(data.get('ass') or '').strip():
                    if not any(n.lower().endswith('.ass') for n in names):
                        _upload_fn(base + '.zh-CN.default.ass', content=data['ass'])
            except Exception:
                pass
            thumb = info.get('thumbnail') or ''
            if thumb and not any('-fanart.jpg' in n.lower() for n in names):
                _cd2 = WORKDIR / 'ep_assets_regen' / str(sid) / (bv + '_img')
                _cd2.mkdir(parents=True, exist_ok=True)
                p = _cd2 / 'img.jpg'
                try:
                    p.write_bytes(_bili_http_get(thumb, timeout=30).content)
                    _upload_fn(base + '-fanart.jpg', srcp=p)
                except Exception:
                    pass
    if cnt:
        log(f'补齐缺失分集附属文件完成: 共 {cnt} 个')
    return cnt


def _regen_collection_assets(cloud):
    """按 _fetch_collection_meta 重新生成合集根目录的季级图片（原版 5 张图），
    覆盖旧的用视频封面凑合的 Season01-* / folder.jpg / poster.jpg。"""
    import re as _re_ca
    try:
        srcs = (d1_exec("SELECT * FROM sources WHERE type='collection' AND enabled=1").get('result') or [{}])[0].get('results') or []
    except Exception:
        return 0
    cnt = 0
    for src in srcs:
        cm = _fetch_collection_meta(src)
        if not cm.get('cover'):
            continue
        rr = str(SETTINGS.get('mobile139_remote_root') or '').strip('/')
        platform = platform_of(src)
        sub = _source_rel_dir(src, platform)
        nm = str(src.get('name') or '')
        base = '/'.join([x for x in [rr, sub, nm] if x])
        _fs = str(SETTINGS.get('folder_structure') or 'Season {{season_pad}}').strip()
        _fs = (_fs.replace('{{season_pad}}', '01').replace('{{season}}', '1').replace('{{year}}', '').strip('/') or 'Season 01')
        _cd = WORKDIR / 'collection_assets' / str(src.get('id') or '0')
        _cd.mkdir(parents=True, exist_ok=True)
        def _dl(url, fn):
            if not url:
                return None
            p = _cd / fn
            try:
                p.write_bytes(_bili_http_get(url, timeout=30).content)
                return p if p.stat().st_size > 0 else None
            except Exception:
                return None
        cover = _dl(cm.get('cover'), 'cover.jpg')
        horiz = _dl(cm.get('horizontal_cover'), 'horizontal.jpg')
        if not cover:
            continue
        def _conv(srcp, dst_path, scale=None):
            nonlocal cnt
            if not srcp or not srcp.exists():
                return
            fname = dst_path.rsplit('/', 1)[-1]
            _odir = _cd / 'out'
            _odir.mkdir(parents=True, exist_ok=True)
            tmp = _odir / fname
            try:
                ff = _resolve_ffmpeg(True)
                if ff:
                    cmd = [ff, '-y', '-loglevel', 'error', '-i', str(srcp)]
                    if scale:
                        cmd += ['-vf', 'scale=' + scale]
                    cmd += ['-q:v', '3', str(tmp)]
                    r = subprocess.run(cmd, capture_output=True, timeout=90)
                    if r.returncode != 0 or not tmp.exists() or tmp.stat().st_size == 0:
                        shutil.copyfile(srcp, tmp)
                else:
                    shutil.copyfile(srcp, tmp)
                did = cloud.ensure_dir(dst_path.rsplit('/', 1)[0])
                fid = cloud.upload(did, str(tmp))
                fname = dst_path.rsplit('/', 1)[-1]
                old = (d1_exec("SELECT id,remote_file_id FROM cloud_files WHERE remote_path=? AND file_name=?",
                               (dst_path.rsplit('/', 1)[0], fname)).get('result') or [{}])[0].get('results') or []
                for r in old:
                    if r.get('remote_file_id'):
                        try: cloud.remove([str(r['remote_file_id'])])
                        except Exception: pass
                    d1_exec('DELETE FROM cloud_files WHERE id=?', (r.get('id'),))
                d1_exec('INSERT OR REPLACE INTO cloud_files(local_path,remote_path,remote_file_id,file_name,size,created_at,video_key,source_id) VALUES(?,?,?,?,?,?,?,?)',
                        (str(tmp), dst_path.rsplit('/', 1)[0], fid, fname, tmp.stat().st_size,
                         time.strftime('%Y-%m-%d %H:%M:%S'), None, src.get('id')))
                cnt += 1
            except Exception as e:
                log(f'合集季级封面重建失败 {dst_path}: {str(e)[:100]}')
            finally:
                try:
                    if tmp.exists(): tmp.unlink()
                except Exception: pass
        _conv(horiz or cover, base + '/Season01-thumb.jpg')
        _conv(cover, base + '/Season01-fanart.jpg')
        _conv(cover, base + '/Season01-poster.jpg', '400:600')
        _conv(cover, base + '/folder.jpg', '400:600')
        _conv(cover, base + '/poster.jpg', '400:600')
    if cnt:
        log(f'合集季级封面重建完成: 共 {cnt} 张')
    return cnt


def _clean_playlist_meta_uploads(cloud):
    """清理历史 bug 上传的 playlist 级元数据垃圾（yt-dlp 把合集 playlist 写成 S01E00 条目）。
    这些不是视频（集号从1开始，E00 永不合法），删除云盘文件与 D1 映射。"""
    try:
        rows = (d1_exec("SELECT id,remote_file_id,remote_path,file_name FROM cloud_files WHERE file_name LIKE 'S%E00 - %'").get('result') or [{}])[0].get('results') or []
    except Exception:
        rows = []
    if not rows:
        return 0
    fids = [str(r.get('remote_file_id')) for r in rows if r.get('remote_file_id')]
    try:
        if fids:
            cloud.remove(fids)
            time.sleep(1.5)
    except Exception as e:
        log(f'删除playlist元数据垃圾失败: {e}')
    dirs = set()
    for r in rows:
        try:
            d1_exec('DELETE FROM cloud_files WHERE id=?', (r.get('id'),))
        except Exception:
            pass
        if r.get('remote_path'):
            dirs.add(str(r.get('remote_path')))
    for d in sorted(dirs, key=lambda x: len(str(x)), reverse=True):
        try:
            cloud.cleanup_empty_dirs(d)
        except Exception:
            pass
    log(f'清理playlist级元数据垃圾 {len(rows)} 个(S01E00)')
    return len(rows)


def _clean_zero_byte_cloud_files(cloud):
    """删除云盘上0字节的坏封面文件（历史 bug 产物），让媒体库不再读取到空图。"""
    try:
        rows = (d1_exec("SELECT id,remote_file_id,remote_path,file_name FROM cloud_files WHERE size=0 AND (file_name LIKE '%.jpg' OR file_name LIKE '%.png' OR file_name LIKE '%.webp')").get('result') or [{}])[0].get('results') or []
    except Exception:
        rows = []
    if not rows:
        return 0
    fids = [str(r.get('remote_file_id')) for r in rows if r.get('remote_file_id')]
    dirs = set()
    try:
        if fids:
            cloud.remove(fids)
            time.sleep(1.5)
    except Exception as e:
        log(f'删除0字节封面失败: {e}')
    for r in rows:
        try:
            d1_exec('DELETE FROM cloud_files WHERE id=?', (r.get('id'),))
        except Exception:
            pass
        if r.get('remote_path'):
            dirs.add(str(r.get('remote_path')))
    for d in sorted(dirs, key=lambda x: len(str(x)), reverse=True):
        try:
            cloud.cleanup_empty_dirs(d)
        except Exception:
            pass
    log(f'清理0字节坏封面 {len(rows)} 个')
    return len(rows)


def _clean_wrong_series_metadata(cloud):
    """清理历史 series 判定错误产生的元数据：单视频目录里的 season.nfo/tvshow.nfo。
    真正的季级 NFO 应位于季/合集根目录；单视频目录只应有 movie.nfo(xxx.nfo)。
    """
    try:
        rows = (d1_exec("SELECT id,remote_file_id,remote_path,file_name,source_id FROM cloud_files WHERE file_name IN ('season.nfo','tvshow.nfo')").get('result') or [{}])[0].get('results') or []
    except Exception:
        return 0
    if not rows:
        return 0
    # 判断哪些源是真正的剧集源（bangumi/collection），其余源的 tvshow/season NFO 都是错误产物
    try:
        _series_srcs = {int(x['id']) for x in ((d1_exec("SELECT id FROM sources WHERE type IN ('bangumi','collection')").get('result') or [{}])[0].get('results') or [])}
    except Exception:
        _series_srcs = set()
    # 每个 remote_path 下是否有视频文件（mp4/mkv/flv/webm/m4a）
    media_suffix = ('.mp4', '.mkv', '.flv', '.webm', '.m4a', '.ts')
    removed = 0
    for r in rows:
        rp = str(r.get('remote_path') or '')
        if not rp:
            continue
        # 真正的季目录名含 Season\d+，跳过
        import re as _sre
        if _sre.search(r'Season\s*\d+', rp, _sre.I):
            continue
        # 属于剧集源的保留
        sid = r.get('source_id')
        if sid is not None and int(sid) in _series_srcs:
            continue
        try:
            siblings = (d1_exec("SELECT file_name FROM cloud_files WHERE remote_path=?", (rp,)).get('result') or [{}])[0].get('results') or []
        except Exception:
            siblings = []
        has_media = any(str(x.get('file_name') or '').lower().endswith(media_suffix) for x in siblings)
        # 单视频目录（含媒体文件）里的 season/tvshow NFO 是错误产物；
        # 或源根目录（如测试-1080p/bb）的剧集 NFO：非剧集源一律清
        if has_media or sid is None or sid not in _series_srcs:
            fid = r.get('remote_file_id')
            try:
                if fid:
                    cloud.remove([str(fid)])
                    time.sleep(1)
            except Exception:
                pass
            try:
                d1_exec('DELETE FROM cloud_files WHERE id=?', (r.get('id'),))
            except Exception:
                pass
            log(f'清理错误的季级NFO: {rp}/{r.get("file_name")}')
            removed += 1
    return removed


def _clean_legacy_intermediate_cloud_files(cloud):
    """清理云盘上历史上传的 yt-dlp 中间产物（info.json/description/danmaku.xml），对齐原版只保留最终文件。"""
    try:
        rows = (d1_exec("SELECT id,remote_file_id,remote_path,file_name FROM cloud_files WHERE lower(file_name) LIKE '%.info.json' OR lower(file_name) LIKE '%.description' OR lower(file_name) LIKE '%.danmaku.xml' OR lower(file_name) LIKE '%.cmt.xml'").get('result') or [{}])[0].get('results') or []
    except Exception:
        return 0
    if not rows:
        return 0
    fids = [str(r.get('remote_file_id')) for r in rows if r.get('remote_file_id')]
    try:
        if fids:
            cloud.remove(fids)
            time.sleep(1.5)
    except Exception as e:
        log(f'清理历史中间产物失败: {e}')
    for r in rows:
        try:
            d1_exec('DELETE FROM cloud_files WHERE id=?', (r.get('id'),))
        except Exception:
            pass
    log(f'清理历史中间产物云盘文件 {len(rows)} 个(info.json/description/danmaku.xml)')
    return len(rows)


def _clean_empty_video_dirs(cloud):
    """清理视频子目录里残留的孤立封面（视频已删但 folder/poster 还在）。
    判断：源根目录下的子目录，若其中没有任何 video_key 文件，则整目录残留删除。
    保护：源根目录本身的 poster/folder/tvshow 不删；真正的 Season 目录不删。
    """
    import re as _sre
    try:
        rows = (d1_exec("SELECT id,remote_file_id,remote_path,file_name,video_key FROM cloud_files").get('result') or [{}])[0].get('results') or []
    except Exception:
        return 0
    # 源根目录集合（保护）：必须包含合集的实际目录（base + /合集名），
    # 否则会把合集根目录（只有 tvshow/poster/folder，媒体在 Season 子目录）误判空壳并整目录递归删除。
    protected_roots = set(_protected_source_rel_dirs() or [])
    try:
        _src_rows = (d1_exec("SELECT id,name,type,cloud_dir FROM sources").get('result') or [{}])[0].get('results') or []
    except Exception:
        _src_rows = []
    for _s in _src_rows:
        if str(_s.get('type') or '') != 'collection':
            continue
        _nm = str(_s.get('name') or '').strip()
        if not _nm:
            continue
        _b = _source_rel_dir(_s, platform_of(_s))
        _rr = str(SETTINGS.get('mobile139_remote_root') or '').strip()
        protected_roots.add('/'.join([x for x in [_rr, _b, _nm] if x]))
    # 按目录分组
    by_dir = {}
    for r in rows:
        rp = str(r.get('remote_path') or '')
        if rp:
            by_dir.setdefault(rp, []).append(r)
    removed = 0
    for rp, files in by_dir.items():
        # 跳过源根目录本身
        if any(rp == p for p in protected_roots):
            continue
        # 跳过真正的 Season 目录
        if _sre.search(r'Season\s*\d+', rp, _sre.I):
            continue
        # 必须是某个源根目录的子目录
        if not any(rp.startswith(p + '/') for p in protected_roots):
            continue
        # 有子目录/其他目录下文件的父目录不能整目录删（避免递归误删 Season 内容）
        if any(_p != rp and str(_p).startswith(rp + '/') for _p in by_dir):
            continue
        # 若该目录没有任何 video_key 文件 → 全是残留封面，整目录删
        has_video = any(f.get('video_key') for f in files)
        if has_video:
            continue
        fids = [str(f.get('remote_file_id')) for f in files if f.get('remote_file_id')]
        # 整目录删：解析目录 fileId 直接删目录（连未登记的文件一起删）
        _dir_fid = None
        try:
            _chain = cloud.resolve_dir_chain(rp)
            if _chain and _chain[-1][0] == rp.rsplit('/', 1)[-1]:
                _dir_fid = _chain[-1][1]
        except Exception:
            _dir_fid = None
        try:
            if _dir_fid:
                cloud.remove([_dir_fid])
            elif fids:
                cloud.remove(fids)
                time.sleep(1)
        except Exception:
            pass
        for f in files:
            try:
                d1_exec('DELETE FROM cloud_files WHERE id=?', (f.get('id'),))
            except Exception:
                pass
        try:
            cloud.cleanup_empty_dirs(rp)
        except Exception:
            pass
        log(f'清理空壳视频目录残留 {len(files)} 个文件: {rp}')
        removed += len(files)
    return removed


def _clean_legacy_extra_covers(cloud):
    """清理历史错误产生的多余封面：
    - 普通视频目录里的 xxx-poster.jpg（原版只在 Season 结构生成 -poster）
    - 源根目录里误生成的 Season01-thumb/poster/fanart.jpg（series 判定错误时期）
    """
    try:
        rows = (d1_exec("SELECT id,remote_file_id,remote_path,file_name FROM cloud_files WHERE lower(file_name) IN ('poster.jpg','folder.jpg') OR lower(file_name) LIKE '%-poster.jpg' OR lower(file_name) LIKE 'season%thumb.jpg' OR lower(file_name) LIKE 'season%poster.jpg' OR lower(file_name) LIKE 'season%fanart.jpg'").get('result') or [{}])[0].get('results') or []
    except Exception:
        return 0
    if not rows:
        return 0
    import re as _sre
    try:
        _legacy_roots = _protected_source_rel_dirs() or []
    except Exception:
        _legacy_roots = []
    try:
        _tv_roots = {str(x.get('remote_path') or '') for x in ((d1_exec("SELECT remote_path FROM cloud_files WHERE lower(file_name)='tvshow.nfo'").get('result') or [{}])[0].get('results') or []) if x.get('remote_path')}
    except Exception:
        _tv_roots = set()
    to_remove = []
    for r in rows:
        name = str(r.get('file_name') or '').lower()
        rp = str(r.get('remote_path') or '')
        # poster.jpg/folder.jpg：源根目录里的属于旧结构残留，删；视频/合集/季目录里的是合法封面，保留
        if name in ('poster.jpg', 'folder.jpg'):
            _is_src_root = any(str(rp).strip('/') == str(p).strip('/') for p in _legacy_roots)
            if not _is_src_root:
                continue
        # SeasonXX 图：合集根（tvshow.nfo 所在系列根）与 Season 目录里的合法，保留；
        # 只删源根/其它误生成位置的 SeasonXX 图
        if name.startswith('season') and (name.endswith('-thumb.jpg') or name.endswith('-poster.jpg') or name.endswith('-fanart.jpg')):
            if rp in _tv_roots:
                continue  # 系列根，SeasonXX 封面合法
            if _sre.search(r'Season\s*\d+', rp, _sre.I):
                continue  # 真正的季目录，保留
        to_remove.append(r)
    if not to_remove:
        return 0
    fids = [str(r.get('remote_file_id')) for r in to_remove if r.get('remote_file_id')]
    try:
        if fids:
            cloud.remove(fids)
            time.sleep(1.5)
    except Exception as e:
        log(f'清理多余封面失败: {e}')
    for r in to_remove:
        try:
            d1_exec('DELETE FROM cloud_files WHERE id=?', (r.get('id'),))
        except Exception:
            pass
    log(f'清理历史多余封面 {len(to_remove)} 个(-poster/源根目录误生成的SeasonXX图)')
    return len(to_remove)


def process_orphan_cloud_files(cloud):
    """以当前视频源为准清理云盘：remote_root 下不属于任何源（含其祖先链）的顶层目录整目录删除。
    比逐文件判断更快更彻底；同时同步清理 cloud_files 映射与 danmaku_refresh。
    """
    protected = _protected_source_rel_dirs()  # 源目录 + 待迁移目录（降序）
    if protected is None:
        log('孤立云盘清理跳过：无法读取源列表')
        return 0
    rr = str(SETTINGS.get('mobile139_remote_root') or '').strip().strip('/')
    try:
        root_id = cloud.ensure_dir(rr) if rr else '/'
    except Exception as e:
        log(f'孤立云盘清理跳过：无法定位云盘根目录 {e}')
        return 0

    def _is_protected(rel):
        rel = str(rel or '').strip('/')
        if not rel:
            return True
        for p in protected:
            pl = str(p or '').strip('/')
            if not pl:
                continue
            # rel 是 p 本身、p 的后代、或 p 的祖先（祖先需保留，否则会删掉含源目录的父目录）
            if rel == pl or rel.startswith(pl + '/') or pl.startswith(rel + '/'):
                return True
        return False

    try:
        top_items = cloud.list_dir(root_id)
    except Exception as e:
        log(f'孤立云盘清理跳过：列目录失败 {e}')
        return 0

    to_delete = []
    for it in top_items:
        if str(it.get('type') or '').lower() != 'folder':
            # 根目录下的游离文件（非任何源）也视为孤立
            rel = str(it.get('name') or '')
            if not _is_protected(rel):
                to_delete.append((str(it.get('fileId') or ''), rel))
            continue
        name = str(it.get('name') or '')
        rel = (rr + '/' + name) if rr else name
        if not _is_protected(rel):
            to_delete.append((str(it.get('fileId') or ''), rel))

    if not to_delete:
        return 0
    total = 0
    removed_dirs = []
    for fid, rel in to_delete:
        if not fid:
            continue
        try:
            cloud.remove([fid])
            time.sleep(1.5)
            removed_dirs.append(rel)
            total += 1
        except Exception as e:
            log(f'孤立目录删除失败 {rel}: {e}')

    # 同步清理映射：凡是在已删目录（或其子路径）下的记录都删
    if removed_dirs:
        try:
            rows = (d1_exec('SELECT id,remote_path,file_name FROM cloud_files').get('result') or [{}])[0].get('results') or []
        except Exception:
            rows = []
        for m in rows:
            rp = str(m.get('remote_path') or '')
            if any(rp == d or rp.startswith(d + '/') for d in removed_dirs):
                try:
                    d1_exec('DELETE FROM cloud_files WHERE id=?', (m.get('id'),))
                    d1_exec('DELETE FROM danmaku_refresh WHERE item_key=?', (rp + '/' + str(m.get('file_name') or ''),))
                except Exception:
                    pass
    if total:
        log(f'清理孤立云盘目录 {total} 个（不属于任何当前源，整目录删除）')
    return total

def process_pending_source_moves(cloud):
    """处理源 cloud_dir/源名变化：分批迁移旧云盘文件到新目录。返回迁移文件数。"""
    try:
        d1_exec("CREATE TABLE IF NOT EXISTS pending_source_moves (id INTEGER PRIMARY KEY AUTOINCREMENT, source_id INTEGER, name TEXT, old_rel_dir TEXT, new_rel_dir TEXT, created_at TEXT, updated_at TEXT)")
        rows = (d1_exec('SELECT * FROM pending_source_moves ORDER BY id').get('result') or [{}])[0].get('results') or []
    except Exception as e:
        log(f'读取源迁移请求失败: {e}')
        return 0
    total = 0
    MAX_FILES = 50
    MAX_BYTES = 300 * 1024 * 1024
    for r in rows:
        old = (r.get('old_rel_dir') or '').strip()
        new = (r.get('new_rel_dir') or '').strip()
        if not old or not new or old == new:
            d1_exec('DELETE FROM pending_source_moves WHERE id=?', (r.get('id'),))
            continue
        try:
            maps = (d1_exec('SELECT id,remote_file_id,remote_path,file_name,video_key,size FROM cloud_files WHERE remote_path=? OR remote_path LIKE ? ORDER BY size ASC LIMIT ?', (old, old + '/%', MAX_FILES)).get('result') or [{}])[0].get('results') or []
            if not maps:
                try:
                    cloud.cleanup_empty_dirs(old)
                except Exception:
                    pass
                d1_exec('DELETE FROM pending_source_moves WHERE id=?', (r.get('id'),))
                log(f"源目录迁移完成(无文件): {r.get('name') or old} -> {new}")
                continue
            moved = 0
            moved_bytes = 0
            for m in maps:
                try:
                    sz = int(m.get('size') or 0)
                except Exception:
                    sz = 0
                if moved > 0 and (moved >= MAX_FILES or moved_bytes + sz > MAX_BYTES):
                    break
                fid = str(m.get('remote_file_id') or '')
                if not fid:
                    continue
                old_path = str(m.get('remote_path') or '')
                suffix = old_path[len(old):] if old_path.startswith(old) else ''
                new_path = new + suffix
                _mvm = WORKDIR / 'move_tmp' / str(m.get('id'))
                tmp = _mvm / str(m.get('file_name') or 'file')
                try:
                    try:
                        _mvm.mkdir(parents=True, exist_ok=True)
                    except Exception:
                        pass
                    cloud.download_file(fid, str(tmp))
                    did = cloud.ensure_dir(new_path)
                    _real_new = cloud.real_path(new_path)
                    new_fid = cloud.upload(did, str(tmp))
                    now_s = time.strftime('%Y-%m-%d %H:%M:%S')
                    d1_exec('UPDATE cloud_files SET remote_path=?, remote_file_id=?, size=?, created_at=? WHERE id=?',
                            (_real_new, new_fid, sz, now_s, m.get('id')))
                    try:
                        d1_exec('UPDATE danmaku_refresh SET item_key=?, remote_path=?, remote_file_id=? WHERE item_key=?',
                                (_real_new + '/' + str(m.get('file_name') or ''), _real_new, new_fid,
                                 old_path + '/' + str(m.get('file_name') or '')))
                    except Exception:
                        pass
                    try:
                        cloud.remove([fid])
                    except Exception as e:
                        log(f"迁移后删除旧文件失败 {old_path}/{m.get('file_name')}: {e}")
                    moved += 1
                    moved_bytes += sz
                    total += 1
                except Exception as e:
                    _es = str(e)
                    # 04000010 = 云盘文件已不存在（可能早已被删）→ 删掉 D1 映射，让迁移继续，避免每轮死循环重试
                    if '04000010' in _es:
                        try:
                            d1_exec('DELETE FROM cloud_files WHERE id=?', (m.get('id'),))
                        except Exception:
                            pass
                        try:
                            d1_exec('DELETE FROM danmaku_refresh WHERE item_key=?', (old_path + '/' + str(m.get('file_name') or ''),))
                        except Exception:
                            pass
                        log(f"迁移: 云盘文件已不存在, 移除映射 {old_path}/{m.get('file_name')}")
                        total += 1
                        continue
                    log(f"迁移文件失败 {old_path}/{m.get('file_name')}: {e}")
                finally:
                    try:
                        if tmp.exists():
                            tmp.unlink()
                    except Exception:
                        pass
            try:
                rem = (d1_exec('SELECT COUNT(*) AS c FROM cloud_files WHERE remote_path=? OR remote_path LIKE ?', (old, old + '/%')).get('result') or [{}])[0].get('results') or []
                remaining = int((rem[0].get('c') if rem else 0) or 0)
            except Exception:
                remaining = 1
            if remaining == 0:
                try:
                    cloud.cleanup_empty_dirs(old)
                except Exception:
                    pass
                d1_exec('DELETE FROM pending_source_moves WHERE id=?', (r.get('id'),))
                log(f"源目录迁移完成: {r.get('name') or old} -> {new} (本轮迁移 {moved})")
            else:
                d1_exec('UPDATE pending_source_moves SET updated_at=? WHERE id=?', (time.strftime('%Y-%m-%d %H:%M:%S'), r.get('id')))
                log(f"源目录迁移进行中: {r.get('name') or old} -> {new} (本轮迁移 {moved}, 剩余 {remaining})")
        except Exception as e:
            log(f"源目录迁移失败 {old} -> {new}: {e}")
    return total


def process_pending_source_deletions(cloud):
    """处理面板「删除视频源」：删除源目录下全部云盘文件（含 NFO/封面），清理空目录。"""
    try:
        d1_exec("CREATE TABLE IF NOT EXISTS pending_source_deletions (id INTEGER PRIMARY KEY AUTOINCREMENT, source_id INTEGER, name TEXT, type TEXT, rel_dir TEXT, created_at TEXT)")
        rows = (d1_exec('SELECT * FROM pending_source_deletions ORDER BY id').get('result') or [{}])[0].get('results') or []
    except Exception as e:
        log(f'读取源删除请求失败: {e}')
        return 0
    total = 0
    for r in rows:
        rel = (r.get('rel_dir') or '').strip()
        try:
            maps = []
            _nested_others = []
            _shared_active = False
            if rel:
                _ov = _source_rel_overlaps(rel)
                if any(rel.startswith(o['rel'] + '/') for o in _ov):
                    log(f'源删除清理跳过整目录(本源在其它源目录内): {r.get("name") or rel} {rel}；单视频删除队列仍会处理')
                    d1_exec('DELETE FROM pending_source_deletions WHERE id=?', (r.get('id'),))
                    continue
                _exact = [o for o in _ov if o['rel'] == rel]
                _shared_active = bool(_exact and any(o.get('vids', 0) > 0 for o in _ov))
                if _shared_active:
                    sid = str(r.get('source_id') or '')
                    # 回填历史无归属记录：优先 local_path 中的 /src_{id}/，否则归属给仍在该目录有视频的源
                    try:
                        _owner = max(_ov, key=lambda o: (int(o.get('vids') or 0), int(o.get('id') or 0))).get('id')
                    except Exception:
                        _owner = None
                    try:
                        _null_rows = (d1_exec('SELECT id,local_path FROM cloud_files WHERE (remote_path=? OR remote_path LIKE ?) AND source_id IS NULL',
                                              (rel, rel + '/%')).get('result') or [{}])[0].get('results') or []
                        for _nr in _null_rows:
                            _m = __import__('re').search(r'/src_(\d+)/', str(_nr.get('local_path') or ''))
                            _val = int(_m.group(1)) if _m else (_owner if _owner is not None else None)
                            if _val is not None:
                                d1_exec('UPDATE cloud_files SET source_id=? WHERE id=?', (_val, _nr.get('id')))
                    except Exception:
                        pass
                    owned = []
                    if sid:
                        try:
                            owned = (d1_exec('SELECT id,remote_file_id,remote_path,file_name FROM cloud_files WHERE (remote_path=? OR remote_path LIKE ?) AND source_id=?',
                                             (rel, rel + '/%', int(sid) if str(sid).isdigit() else sid)).get('result') or [{}])[0].get('results') or []
                        except Exception:
                            owned = []
                    if not owned:
                        log(f'源删除清理保留共享目录源级文件(共享的其他源仍有视频，本源无可归属文件): {r.get("name") or rel} {rel}；单视频删除队列仍会处理')
                        d1_exec('DELETE FROM pending_source_deletions WHERE id=?', (r.get('id'),))
                        continue
                    maps = owned
                    log(f'源删除清理共享目录：按上传来源仅删除本源文件 {len(maps)} 个，保留其他源文件')
                else:
                    _nested_others = [] if _exact else [o['rel'] for o in _ov if o['rel'].startswith(rel + '/')]
                    maps = (d1_exec('SELECT id,remote_file_id,remote_path,file_name FROM cloud_files WHERE remote_path=? OR remote_path LIKE ?', (rel, rel + '/%')).get('result') or [{}])[0].get('results') or []
                    if _nested_others:
                        maps = [m for m in maps if not any((str(m.get('remote_path') or '') == p or str(m.get('remote_path') or '').startswith(p + '/')) for p in _nested_others)]
                        log(f'源删除清理：保留嵌套的其他源目录 {_nested_others[:3]}，删除本源其它文件 {len(maps)} 个')
            fids = [m.get('remote_file_id') for m in maps if m.get('remote_file_id')]
            # 没有共享/嵌套子源、且 rel 下所有文件都在待删清单里 → 直接整目录删
            _can_dir_del = False
            if rel and not _shared_active and not _nested_others:
                try:
                    _cc = (d1_exec('SELECT COUNT(*) AS c FROM cloud_files WHERE remote_path=? OR remote_path LIKE ?', (rel, rel + '/%')).get('result') or [{}])[0].get('results') or []
                    _cnt_all = int((_cc[0] or {}).get('c') or 0) if _cc else 0
                    _can_dir_del = (_cnt_all > 0 and _cnt_all <= len(maps))
                except Exception:
                    _can_dir_del = False
            _did = None
            if _can_dir_del:
                try:
                    _did = _cloud_dir_id(cloud, rel)
                except Exception:
                    _did = None
            if _did:
                try:
                    cloud.remove([_did])
                except Exception:
                    _did = None
            if not _did and fids:
                cloud.remove(fids)
                time.sleep(1.5)
            _dirs = set()
            for m in maps:
                if m.get('remote_path'):
                    _dirs.add(str(m.get('remote_path')))
            # 批量删 D1 记录
            _cf_ids = [m.get('id') for m in maps if m.get('id')]
            _dm_keys = [str(m.get('remote_path') or '') + '/' + str(m.get('file_name') or '') for m in maps]
            try:
                if _cf_ids:
                    d1_exec('DELETE FROM cloud_files WHERE id IN (%s)' % ','.join('?' * len(_cf_ids)), tuple(_cf_ids))
                if _dm_keys:
                    d1_exec('DELETE FROM danmaku_refresh WHERE item_key IN (%s)' % ','.join('?' * len(_dm_keys)), tuple(_dm_keys))
            except Exception:
                pass
            if rel:
                _dirs.add(rel)
            for _d in sorted(_dirs, key=lambda x: len(str(x)), reverse=True):
                try:
                    cloud.cleanup_empty_dirs(_d)
                except Exception as e:
                    log(f'清理源目录空目录失败 {_d}: {e}')
            d1_exec('DELETE FROM pending_source_deletions WHERE id=?', (r.get('id'),))
            total += len(fids)
            log(f"源删除清理: {r.get('name') or rel} 删除云盘文件 {len(fids)} 个, 目录 {rel}")
        except Exception as e:
            log(f"源删除清理失败 {r.get('name') or rel}: {e}")
    return total


def process_pending_deletions(cloud):
    """处理面板「删除视频」请求：按 video_key（回退 title）删除云盘文件与映射。"""
    try:
        d1_exec("CREATE TABLE IF NOT EXISTS pending_deletions (id INTEGER PRIMARY KEY AUTOINCREMENT, video_key TEXT, title TEXT, created_at TEXT)")
        rows = (d1_exec('SELECT * FROM pending_deletions ORDER BY id').get('result') or [{}])[0].get('results') or []
    except Exception as e:
        log(f'读取删除请求失败: {e}')
        return 0
    total = 0
    for r in rows:
        vk = (r.get('video_key') or '').strip()
        title = (r.get('title') or '').strip()
        try:
            maps = []
            if vk:
                maps = (d1_exec('SELECT id,remote_file_id,remote_path,file_name,video_key FROM cloud_files WHERE video_key=?', (vk,)).get('result') or [{}])[0].get('results') or []
            if not maps and title:
                maps = (d1_exec('SELECT id,remote_file_id,remote_path,file_name,video_key FROM cloud_files WHERE video_key IS NULL AND (instr(local_path,?)>0 OR instr(file_name,?)>0)', (title, title)).get('result') or [{}])[0].get('results') or []
            fids = [m['remote_file_id'] for m in maps if m.get('remote_file_id')]
            dirs = {m.get('remote_path') for m in maps if m.get('remote_path')}
            # 整目录删（目录里没有别的视频时），否则逐文件
            _safe_dirs = set()
            _file_dirs = set()
            for _d in [x for x in dirs if x]:
                if not vk:
                    _file_dirs.add(_d)
                    continue
                try:
                    _oc = (d1_exec('SELECT COUNT(*) AS c FROM cloud_files WHERE remote_path=? AND video_key IS NOT NULL AND video_key<>?', (_d, vk)).get('result') or [{}])[0].get('results') or []
                    _n_other = int((_oc[0] or {}).get('c') or 0) if _oc else 1
                except Exception:
                    _n_other = 1
                if _n_other > 0:
                    _file_dirs.add(_d)
                else:
                    _safe_dirs.add(_d)
            _dir_ids = []
            _lcache = {}
            for _d in sorted(_safe_dirs, key=len):
                try:
                    _did = _cloud_dir_id(cloud, _d, _lcache)
                except Exception:
                    _did = None
                if _did:
                    _dir_ids.append(_did)
                else:
                    _file_dirs.add(_d)
            if _dir_ids:
                try:
                    cloud.remove(_dir_ids)
                except Exception:
                    _file_dirs |= _safe_dirs
            _fallback = [str(m.get('remote_file_id')) for m in maps if str(m.get('remote_path')) in _file_dirs and m.get('remote_file_id')]
            if _fallback:
                cloud.remove(_fallback)
            # 批量删 D1 记录
            _cf_ids = [m.get('id') for m in maps if m.get('id')]
            _dm_keys = [str(m.get('remote_path') or '') + '/' + str(m.get('file_name') or '') for m in maps]
            try:
                if _cf_ids:
                    d1_exec('DELETE FROM cloud_files WHERE id IN (%s)' % ','.join('?' * len(_cf_ids)), tuple(_cf_ids))
                if _dm_keys:
                    d1_exec('DELETE FROM danmaku_refresh WHERE item_key IN (%s)' % ','.join('?' * len(_dm_keys)), tuple(_dm_keys))
            except Exception:
                pass
            for d in sorted([x for x in dirs if x], key=lambda x: len(str(x)), reverse=True):
                try:
                    cloud.cleanup_empty_dirs(d)
                except Exception:
                    pass
            d1_exec('DELETE FROM pending_deletions WHERE id=?', (r.get('id'),))
            total += len(fids)
            log(f'面板删除请求已处理: {title or vk} 删除云盘 {len(fids)} 个文件')
        except Exception as e:
            log(f'面板删除请求处理失败 {title or vk}: {e}')
    return total


def main():
    auth = SETTINGS.get('mobile139_auth')
    enabled = SETTINGS.get('mobile139_enabled')
    remote_root = SETTINGS.get('mobile139_remote_root') or ''
    if not enabled or not auth:
        log('云盘未启用或未配置凭据，跳过')
        return
    cloud = Cloud139(auth)
    try:
        _ensure_buvid()
    except Exception:
        pass
    _set_job_progress('准备同步')
    _ensure_d1_indexes()
    ensure_danmaku_refresh_table()
    stats = {'uploaded': 0, 'deleted': 0, 'failed': 0, 'videos': [], 'video_titles': []}
    # 启动清理放到后台线程，与源处理(下载/上传)并行；结束前再汇总数
    _su_state = {'uploaded': 0, 'deleted': 0}

    def _bg_startup_cleanups():
        _su_u = 0
        _su_d = 0
        try:
            _su_d += process_pending_source_deletions(cloud) or 0
        except Exception as _e:
            log(f'处理源删除请求失败: {_e}')
        try:
            _su_d += process_pending_deletions(cloud) or 0
        except Exception as _e:
            log(f'处理面板删除请求失败: {_e}')
        try:
            _mm = process_pending_source_moves(cloud) or 0
            if _mm:
                _su_u += _mm
                _su_d += _mm
        except Exception as _e:
            log(f'处理源目录迁移失败: {_e}')
        _su_state['uploaded'] = _su_u
        _su_state['deleted'] = _su_d

    def _run_auto_cleanups():
        # 自动清理必须在所有源上传完成后执行：这些清理会扫全盘删“疑似残留”，
        # 与上传并发时会把刚上传的季级NFO/封面误判为残留删除（2026-12-22 实测事故）。
        _jobs = [
            ('清理孤立云盘文件', lambda: process_orphan_cloud_files(cloud), 'deleted'),
            ('清理0字节云盘文件', lambda: _clean_zero_byte_cloud_files(cloud), 'deleted'),
            ('清理错误季级NFO', lambda: _clean_wrong_series_metadata(cloud), 'deleted'),
            ('清理空壳视频目录', lambda: _clean_empty_video_dirs(cloud), 'deleted'),
            ('清理历史中间产物', lambda: _clean_legacy_intermediate_cloud_files(cloud), 'deleted'),
            ('清理playlist元数据垃圾', lambda: _clean_playlist_meta_uploads(cloud), 'deleted'),
            ('清理多余封面', lambda: _clean_legacy_extra_covers(cloud), 'deleted'),
            ('重传待上传文件', lambda: process_pending_file_uploads(cloud), 'uploaded'),
        ]
        for _nm, _fn, _kd in _jobs:
            try:
                _n = _fn() or 0
            except Exception as _e:
                log(f'{_nm}失败: {_e}')
                _n = 0
            if _kd == 'uploaded':
                stats['uploaded'] += _n
            else:
                stats['deleted'] += _n
        try:
            process_pending_danmaku(cloud)
        except Exception as _e:
            log(f'处理弹幕刷新请求失败: {_e}')

    # 用户主动的删除/迁移请求必须同步处理完再开始源同步：
    # 后台并发会在源上传同名文件时整目录删除，抹掉刚上传的内容（2026-12-22 审计）。
    # 订阅自动同步先于启动清理：取消订阅写入的删除队列能在本轮 _bg_startup_cleanups 中立即执行
    try:
        sync_subscribed_sources(cloud, remote_root)
        _rows = (d1_exec('SELECT * FROM sources WHERE enabled=1').get('result') or [{}])[0].get('results') or []
        SOURCES[:] = _rows  # 刷新源快照，使新增订阅源立即进入本轮同步
    except Exception as _e:
        log(f'订阅自动同步异常: {str(_e)[:120]}')
    _bg_startup_cleanups()
    if str(SETTINGS.get('episode_assets_regen_requested') or '').strip().lower() in ('1', 'true', 'yes'):
        try:
            _regen_missing_episode_assets(cloud)
        except Exception as _e:
            log(f'分集附属文件补齐异常: {str(_e)[:120]}')
        try:
            d1_exec("UPDATE settings SET value='false' WHERE key='episode_assets_regen_requested'")
        except Exception:
            pass
    if str(SETTINGS.get('collection_assets_regen_requested') or '').strip().lower() in ('1', 'true', 'yes'):
        try:
            _regen_collection_assets(cloud)
        except Exception as _e:
            log(f'合集季级封面重建异常: {str(_e)[:120]}')
        try:
            d1_exec("UPDATE settings SET value='false' WHERE key='collection_assets_regen_requested'")
        except Exception:
            pass
    if str(SETTINGS.get('nfo_regen_requested') or '').strip().lower() in ('1', 'true', 'yes'):
        try:
            _regen_existing_nfos(cloud)
        except Exception as _e:
            log(f'NFO重建异常: {str(_e)[:120]}')
        try:
            d1_exec("UPDATE settings SET value='false' WHERE key='nfo_regen_requested'")
        except Exception:
            pass

    _start_t = time.time()
    _new_videos = 0
    _first_source = True
    import threading as _threading
    from concurrent.futures import ThreadPoolExecutor as _TPE

    def _process_src(src, cloud_obj, lstats):
        url = normalize_source_url(src)
        log(f"处理源: {src['name']} ({url})")
        new_videos = 0
        platform = platform_of(src)
        # 扫描源侧已删除（对齐 bili-sync-up 的 scan_deleted_videos）——后台线程与下载并行
        _scan_thread = None
        if src.get('scan_deleted_videos') or src.get('scan_deleted_once'):
            import threading as _thr_sc

            def _bg_scan_del():
                try:
                    scan_source_deleted(src, cloud_obj, remote_root, platform, stats)
                    # once 标志必须在扫描真正完成后才清除（对齐原版 workflow.rs:2301/2314-2360）：
                    # 若枚举/删除中途失败，保留 once 让下一轮重试，而不是本轮开始就丢掉。
                    if src.get('scan_deleted_once'):
                        d1_exec('UPDATE sources SET scan_deleted_once=0 WHERE id=?', (src['id'],))
                except Exception as _e:
                    log(f'扫描下架失败 {src.get("name")}: {_e}（保留 scan_deleted_once 下轮重试）')

            _scan_thread = _thr_sc.Thread(target=_bg_scan_del, daemon=True)
            _scan_thread.start()
        _stg = str(SETTINGS.get('download_staging_dir') or '').strip()
        if _stg:
            out = Path(_stg) / f"src_{src['id']}"
        else:
            out = WORKDIR / f"src_{src['id']}"
        out.mkdir(parents=True, exist_ok=True)
        _a_holder = {}
        try:
            fmt = quality_to_format(src)
            log(f'质量格式: {fmt[:80]}')
            _large_active = False
            if SETTINGS.get('enable_large_source_download_limit', True):
                try:
                    _cnt_rows = (d1_exec('SELECT COUNT(*) AS c FROM synced_items WHERE source_id=?', (src.get('id'),)).get('result') or [{}])[0].get('results') or []
                    _cnt_synced = int((_cnt_rows[0] or {}).get('c') or 0) if _cnt_rows else 0
                    _large_active = _cnt_synced >= int(SETTINGS.get('large_source_download_threshold') or 1000)
                    if not _large_active:
                        _pth = int(SETTINGS.get('large_source_download_page_threshold') or 1000)
                        if _pth > 0 and (_cnt_synced + 19) // 20 >= _pth:
                            _large_active = True
                except Exception:
                    _large_active = True
            if SETTINGS.get('parallel_download_use_aria2') and SETTINGS.get('enable_aria2_health_check'):
                if not shutil.which('aria2c'):
                    log('Aria2 健康检查失败：未找到 aria2c')
                    if SETTINGS.get('enable_aria2_auto_restart'):
                        try:
                            subprocess.run(['sudo', 'apt-get', 'install', '-y', '-qq', 'aria2'], timeout=120, capture_output=True)
                            log('Aria2 自动恢复完成' if shutil.which('aria2c') else 'Aria2 自动恢复失败')
                        except Exception as _e:
                            log(f'Aria2 自动恢复失败: {_e}')
                try:
                    import threading as _th
                    _aic = max(5.0, float(SETTINGS.get('aria2_health_check_interval') or 300))
                    _a_stop = _th.Event()
                    _a_holder['stop'] = _a_stop
                    def _aria2_loop(_ev=_a_stop, _iv=_aic):
                        while not _ev.wait(_iv):
                            if not shutil.which('aria2c'):
                                log('Aria2 健康检查：运行中未找到 aria2c')
                                if SETTINGS.get('enable_aria2_auto_restart'):
                                    try:
                                        subprocess.run(['sudo', 'apt-get', 'install', '-y', '-qq', 'aria2'], timeout=120, capture_output=True)
                                        log('Aria2 自动恢复完成' if shutil.which('aria2c') else 'Aria2 自动恢复失败')
                                    except Exception as _e:
                                        log(f'Aria2 自动恢复失败: {_e}')
                    _th.Thread(target=_aria2_loop, daemon=True).start()
                except Exception:
                    pass
            # 动态API枚举投稿视频（use_dynamic_api）
            _dyn_bvids = []
            if platform == 'B站' and src.get('type') == 'submission' and src.get('use_dynamic_api'):
                try:
                    import re as _re_d
                    _m_d = _re_d.search(r'(\d+)', str(src.get('source_id') or ''))
                    if _m_d:
                        _dyn_bvids = fetch_dynamic_videos(_m_d.group(1), limit=100)
                        log(f'动态API: 获取到 {len(_dyn_bvids)} 个投稿视频')
                        if not _dyn_bvids:
                            log('动态API无结果，回退空间投稿扫描')
                except Exception as _e_d:
                    log(f'动态API获取失败，回退空间投稿扫描: {_e_d}')
            _dyn_entries = [('BiliBili', _b) for _b in _dyn_bvids] if _dyn_bvids else None
            cmd = ytdlp_cmd(src, out, platform, fmt, large_active=_large_active)
            log(f"yt-dlp: {' '.join(cmd[:6])}... ({len(cmd)} args)")
            _attempts = 3 if (SETTINGS.get('enable_auto_backoff', True) or SETTINGS.get('risk_control_enabled', False)) else 1
            try:
                _base = float(SETTINGS.get('auto_backoff_base_seconds') or 10)
                _mult = float(SETTINGS.get('max_delay_multiplier') or 4)
                _abmax = float(SETTINGS.get('auto_backoff_max_multiplier') or 5)
            except Exception:
                _base, _mult, _abmax = 10.0, 4.0, 5.0
            _r = None
            _inc_stop = False
            _used_parallel = False
            try:
                _cv = int(SETTINGS.get('concurrent_video') or 3)
                if _large_active:
                    # 对齐原版 LargeSourceDownloadPolicy：大源降低并发到1（风控），
                    # 原为 max 会反向抬高，失去保护。
                    _cv = min(_cv, int(SETTINGS.get('large_source_concurrent_video') or 1))
            except Exception:
                _cv = 0
            _parallel = False
            if (_cv > 1 and platform in ('B站', 'YouTube')
                    and src.get('type') in ('submission', 'favorite', 'watch_later', 'youtube', 'douyin')):
                _parallel = True
            # 需要过滤充电专享视频时也走显式条目路径（download_charge_videos=false）
            if (platform == 'B站' and not src.get('download_charge_videos')
                    and src.get('type') in ('submission', 'favorite', 'watch_later', 'collection')):
                _parallel = True
            if _dyn_entries:
                _parallel = True
            if _parallel:
                _used_parallel, _pv_fail = _parallel_download(
                    cmd, str(WORKDIR / f'archive_{src["id"]}.txt'), platform, max(1, _cv),
                    int(SETTINGS.get('timeout') or 1800), src=src, entries_override=_dyn_entries)
                if _pv_fail:
                    lstats['failed'] += _pv_fail
            if _used_parallel:
                import types as _types
                _r = _types.SimpleNamespace(returncode=0, stderr='', stdout='')
                _attempts = 0
            for _att in range(1, _attempts + 1):
                _r = subprocess.run(cmd, timeout=int(SETTINGS.get('timeout') or 1800), capture_output=True, text=True)
                if _r.returncode == 0:
                    break
                _stderr_low = (_r.stderr or '').lower()
                _all_low = ((_r.stderr or '') + (_r.stdout or '')).lower()
                if SETTINGS.get('enable_incremental_fetch', True) and ('stopping due to --break-on-existing' in _all_low
                        or ('already' in _all_low and 'archive' in _all_low and '--break-on-existing' in _all_low)):
                    log('增量抓取遇到已归档视频，停止扫描')
                    _inc_stop = True
                    break
                _risk_hit = any(k in _stderr_low for k in ('风控', 'risk', '412', '429', 'captcha', 'precondition failed'))
                if _risk_hit and SETTINGS.get('risk_control_enabled'):
                    if SETTINGS.get('auto_solve_api_key'):
                        try:
                            _asr = int(SETTINGS.get('auto_solve_max_retries') or 0)
                            _ast = int(SETTINGS.get('auto_solve_timeout') or 0)
                        except Exception:
                            _asr, _ast = 0, 0
                        log(f'检测到风控；auto_solve 打码在 Actions 不可用（配置重试 {_asr} 次/超时 {_ast}s），跳过自动验证')
                    try:
                        _wt = min(float(SETTINGS.get('risk_control_timeout') or 30), 600.0)
                    except Exception:
                        _wt = 30.0
                    log(f'检测到风控/限流，等待 {_wt:.0f}s 后重试')
                    try:
                        send_notification('Bili Sync 风控提醒', f'源 {src["name"]} 触发风控/限流，已等待 {_wt:.0f}s 后重试', 'risk_control')
                    except Exception:
                        pass
                    time.sleep(_wt)
                if _att < _attempts:
                    _wait = min(_base * (2 ** (_att - 1)), _base * max(1.0, min(_mult, _abmax)))
                    log(f'yt-dlp 失败(第{_att}次)，{_wait:.0f}s 后重试')
                    time.sleep(_wait)
            if _r.returncode != 0 and not _inc_stop:
                if SETTINGS.get('incremental_fallback_to_full', True) and '--break-on-existing' in cmd:
                    log('增量抓取失败，回退全量扫描')
                    _cmd_full = [x for x in cmd if x != '--break-on-existing']
                    _r = subprocess.run(_cmd_full, timeout=int(SETTINGS.get('timeout') or 1800), capture_output=True, text=True)
                    if _r.returncode == 0:
                        _inc_stop = False
                if _r.returncode != 0 and not _inc_stop:
                    _err = (_r.stderr or '')[-3000:]
                    _out = (_r.stdout or '')[-500:]
                    log('yt-dlp 失败: ' + (_err or _out))
                    if platform == 'B站' and '412' in (_err or _out):
                        log('检测到 B站网页 412 风控，切换 API 降级下载（不访问 www.bilibili.com 网页）')
                        _ok, _fl = _download_bili_via_api(src, out, platform, fmt, load_archive_from_d1(src['id']))
                        log(f'API 降级下载完成: 成功 {_ok}, 失败 {_fl}（B站对当前出口 IP 风控，下轮自动重试）')
                        return _ok
                    raise RuntimeError('yt-dlp exit %d' % _r.returncode)
            # 先剔除 yt-dlp 的 playlist 级元数据（非视频，避免被当视频生成/上传）
            try:
                drop_playlist_metadata(out)
            except Exception:
                pass
            # 下载的文件列表（--download-archive 已跳过已下的）
            downloaded = [f for f in out.rglob('*') if f.is_file()]
            if not downloaded:
                log(f'源 {src["name"]} 无新视频（或已全部同步）')
                return new_videos
            # 记录本轮下载视频的 id->标题（供 archive 写回 D1 用，上传后本地文件会删除）
            archive_titles = {}
            video_metas = {}
            for _jf in out.rglob('*.info.json'):
                try:
                    _info = json.loads(_jf.read_text(encoding='utf-8'))
                    if _info.get('id'):
                        _vid = str(_info['id'])
                        archive_titles[_vid] = _info.get('title') or ''
                        if _vid not in video_metas:
                            # 文件大小：info.json 通常无 file_size，从同base媒体文件取实际大小
                            _size = int(_info.get('file_size') or 0)
                            if not _size:
                                _base = _jf.name[:-len('.info.json')]
                                for _mf in _jf.parent.iterdir():
                                    if _mf.is_file() and (_mf.name == _base or _mf.name.startswith(_base + '.')) and _mf.suffix.lower() in ('.mp4', '.mkv', '.flv', '.webm', '.m4a', '.mp3', '.flac', '.aac', '.ogg', '.opus', '.wav', '.ts'):
                                        _size = _mf.stat().st_size
                                        break
                            video_metas[_vid] = {
                                'title': _info.get('title') or '',
                                'cover': _info.get('thumbnail') or '',
                                'upload_date': str(_info.get('upload_date') or ''),
                                'duration': int(_info.get('duration') or 0),
                                'upper_name': _info.get('uploader') or _info.get('channel') or '',
                                'size': _size,
                            }
                        lstats['video_titles'].append(_info.get('title') or _vid)
                except Exception:
                    pass
            new_videos += len(archive_titles)
            # 跳过番剧预告（skip_bangumi_preview）
            try:
                _rm_prev = skip_bangumi_preview_files(out, src)
                _rm_charge = filter_charge_videos(out, src)
                if _rm_prev or _rm_charge:
                    new_videos = max(0, new_videos - _rm_prev - _rm_charge)
            except Exception as _e:
                log(f'跳过番剧预告/充电视频失败: {_e}')
            # 文件名严格清理（filename_strict_cleaning）
            strict_clean_filenames(out)
            # 单P命名对齐 page_name 模板（yt-dlp 单P会得到 PNA.xxx）
            fix_single_page_names(out, src)
            # 多P合集统一模板补 Pxx；多P Season 目录结构
            try:
                fix_collection_episode_numbers(out, src)
                fix_multi_page_names(out, src)
                fix_multi_page_season_layout(out, src)
                fix_submission_collection_layout(out, src)
            except Exception as _e:
                log(f'多P命名/目录后处理失败: {_e}')
            # AI重命名（源级 ai_rename + 全局 ai_rename_enabled）
            ai_rename_videos(src, out)
            # 字幕轨语言标签归一（ai-zh -> zh-CN.ai，媒体库可识别）
            normalize_subtitle_sidecars(out)
            # 媒体完整性校验：物理删除异常小的媒体文件（合并失败残留的半成品），
            # 必须在后台上传线程启动前做，否则两处 rglob 都会把半成品当正常文件上传。
            _MEDIA_CHECK = {'.mp4', '.mkv', '.flv', '.webm', '.m4a', '.mp3', '.flac', '.aac', '.ogg', '.opus', '.wav', '.ts'}
            for _bad in [f for f in out.rglob('*') if f.is_file() and f.suffix.lower() in _MEDIA_CHECK and f.stat().st_size < 10240]:
                log(f'媒体文件异常小({_bad.stat().st_size}B)，跳过上传: {_bad.name}')
                try:
                    _bad.unlink()
                except Exception:
                    pass
            # 提前算云盘目录（供后台上传用；后面还会再算一次，值相同）
            sub_dir = _source_rel_dir(src, platform)
            rel_dir = '/'.join([p for p in [remote_root, sub_dir] if p])
            # 后台线程：媒体文件立刻上传，与 NFO/封面/弹幕生成并行（上传 42s ∥ 后处理 24s）
            # 上传前先等下架扫描完成：扫描删除会整目录删云盘文件，
            # 若与后台上传并行会抹掉刚上传的新文件（2026-12-22 审计）。
            if _scan_thread is not None:
                try:
                    _scan_thread.join()
                except Exception:
                    pass
            _bg_media_thread = None
            # 仅非剧集源启用（剧集源的目录封面判断依赖媒体文件存在）
            _bg_series = True
            try:
                import nfo as _nfo_mod
                _bg_infos = []
                for _jf0 in out.rglob('*.info.json'):
                    try:
                        _bg_infos.append((_jf0, json.loads(_jf0.read_text(encoding='utf-8'))))
                    except Exception:
                        pass
                _bg_series = _nfo_mod.should_use_series(src, _bg_infos, SETTINGS)
            except Exception:
                _bg_series = True
            if SETTINGS.get('pipeline_upload_media', True) and not _bg_series:
                import threading as _thr_bg

                def _bg_upload_media():
                    _ME = {'.mp4', '.mkv', '.flv', '.webm', '.m4a', '.mp3', '.flac', '.aac', '.ogg'}
                    try:
                        _n2v = {}
                        for _jf in out.rglob('*.info.json'):
                            try:
                                _inf = json.loads(_jf.read_text(encoding='utf-8'))
                            except Exception:
                                continue
                            if _inf.get('id'):
                                _n2v[_jf.name[:-len('.info.json')]] = str(_inf['id'])
                        _mf = [f for f in out.rglob('*') if f.is_file() and f.suffix.lower() in _ME]
                        for _f in _mf:
                            _vk = None
                            _vkl = -1
                            for _b, _v in _n2v.items():
                                if (_f.name == _b or _f.name.startswith(_b + '.') or _f.name.startswith(_b + '-')) and len(_b) > _vkl:
                                    _vk = _v
                                    _vkl = len(_b)
                            if _vk is None:
                                continue
                            try:
                                _rp = _f.relative_to(out)
                                _rd = '' if _rp.parent.as_posix() in ('', '.') else _rp.parent.as_posix()
                                _td = rel_dir if not _rd else f'{rel_dir}/{_rd}'
                                # 覆盖旧同名文件，避免 auto_rename 产生重复
                                try:
                                    _old = (d1_exec('SELECT id,remote_file_id FROM cloud_files WHERE remote_path=? AND file_name=? AND (video_key IS NULL OR video_key=?)',
                                                    (_td, _f.name, _vk)).get('result') or [{}])[0].get('results') or []
                                    for _om in _old:
                                        if _om.get('remote_file_id'):
                                            try:
                                                cloud_obj.remove([str(_om['remote_file_id'])])
                                            except Exception:
                                                pass
                                        try:
                                            d1_exec('DELETE FROM cloud_files WHERE id=?', (_om.get('id'),))
                                        except Exception:
                                            pass
                                except Exception:
                                    pass
                                _did = cloud_obj.ensure_dir(_td)
                                _fid = cloud_obj.upload(_did, str(_f))
                                _fsize = _f.stat().st_size
                            except Exception as _ue:
                                log(f'后台上传失败(留给后续重试): {_f.name} - {str(_ue)[:120]}')
                                continue
                            try:
                                d1_exec('INSERT OR REPLACE INTO cloud_files(local_path,remote_path,remote_file_id,file_name,size,created_at,video_key,source_id) VALUES(?,?,?,?,?,?,?,?)',
                                        (str(_f), cloud_obj.real_path(_td), _fid, _f.name, _fsize, time.strftime('%Y-%m-%d %H:%M:%S'), _vk, src.get('id')))
                            except Exception:
                                pass
                            lstats['uploaded'] += 1
                            try:
                                _f.unlink()
                            except Exception:
                                pass
                    except Exception as _e:
                        log(f'后台上传异常: {_e}')

                _bg_media_thread = _thr_bg.Thread(target=_bg_upload_media, daemon=True)
                _bg_media_thread.start()
            # 生成 NFO + 规范封面命名（对齐 bili-sync-up 的附属文件）
            generate_nfo_and_covers(out, src)
            # 下载B站弹幕并转ASS（依赖 info.json，必须在清理中间产物之前）
            # 下载B站弹幕并转ASS（对齐 bili-sync-up 的 danmaku 功能）
            if platform == 'B站' and src.get('download_danmaku', 1):
                try:
                    import danmaku as _dm
                    for jf in out.rglob('*.info.json'):
                        try:
                            info = json.loads(jf.read_text(encoding='utf-8'))
                        except Exception:
                            continue
                        raw_id = str(info.get('id') or '')
                        # 多P info.json 的 id 形如 BVxxx_pN：剥离 _pN 得到纯BVID
                        import re as _re_dm
                        _mp = _re_dm.match(r'^(BV[0-9A-Za-z]{10})_p(\d+)$', raw_id)
                        bvid = _mp.group(1) if _mp else raw_id
                        if not bvid.startswith('BV'):
                            continue
                        title = info.get('title') or bvid
                        res = _dm.download_danmaku_for_video(bvid, title, cfg=SETTINGS)
                        # 每个 info.json 对应一个P：只写当前P的ASS，不能把res里所有P写到同一路径互相覆盖。
                        try:
                            cur_page = int(_mp.group(2)) if _mp else int(info.get('playlist_index') or 1)
                        except Exception:
                            cur_page = 1
                        data = res.get(cur_page) or (res.get(1) if len(res) == 1 else None)
                        if data:
                            log(f'弹幕: {title[:20]} P{cur_page} {data["count"]}条')
                            # 0条弹幕不写空ASS文件（对齐原版，避免媒体库识别为坏字幕）
                            if int(data.get('count') or 0) > 0 and str(data.get('ass') or '').strip():
                                ass_path = jf.with_name(jf.name.replace('.info.json', '.zh-CN.default.ass'))
                                ass_path.write_text(data['ass'], encoding='utf-8')
                except Exception as e:
                    log(f'弹幕下载失败: {e}')
            # B站字幕：对齐 bili-sync-up 用 WBI API 下载(AI/人工/双语/命名)
            if platform == 'B站' and (src.get('download_subtitle', 1) or src.get('download_ai_subtitle')):
                try:
                    for jf in out.rglob('*.info.json'):
                        try:
                            info = json.loads(jf.read_text(encoding='utf-8'))
                        except Exception:
                            continue
                        if src.get('audio_only'):
                            continue  # 原版 audio_only 不生成字幕
                        out_base = jf.with_name(jf.name[:-len('.info.json')])
                        created, pending = download_subtitles_api(info, out_base, src)
                        for _sf in created:
                            log(f'字幕: {_sf.name}')
                        if pending:
                            log(f'字幕 AI 轨需登录（need_login_subtitle）: {info.get("title", "")[:20]}')
                except Exception as e:
                    log(f'字幕下载失败: {e}')
            # 等后台上传线程结束（避免与后续清理/重试冲突）
            if _bg_media_thread is not None:
                try:
                    _bg_media_thread.join()
                except Exception:
                    pass
            # 云盘目录：优先用源单独设置的 cloud_dir，否则按平台/源名自动分（4平台分开）
            sub_dir = _source_rel_dir(src, platform)
            rel_dir = '/'.join([p for p in [remote_root, sub_dir] if p])
            # 记录弹幕 ASS 元数据（供 danmaku_update 定期刷新）
            ass_meta = {}
            for _jf in out.rglob('*.info.json'):
                try:
                    _inf = json.loads(_jf.read_text(encoding='utf-8'))
                except Exception:
                    continue
                _ass = _jf.with_name(_jf.name.replace('.info.json', '.zh-CN.default.ass'))
                if _ass.exists() and _inf.get('id'):
                    try:
                        _pg = int(_inf.get('playlist_index') or 1)
                    except Exception:
                        _pg = 1
                    import re as _re_bvid
                    _rid = str(_inf.get('id') or '')
                    _bm = _re_bvid.match(r'^(BV[0-9A-Za-z]{10})_p(\d+)$', _rid)
                    _pure_bv = _bm.group(1) if _bm else _rid
                    ass_meta[_ass.relative_to(out).as_posix()] = {
                        'bvid': _pure_bv, 'page': _pg, 'title': _inf.get('title') or '',
                        'upload_date': _inf.get('upload_date') or ''}
            _ass_rows = []
            _name_to_vid = {}
            _dir_vids = {}
            for _jf2 in out.rglob('*.info.json'):
                try:
                    _inf2 = json.loads(_jf2.read_text(encoding='utf-8'))
                except Exception:
                    continue
                if _inf2.get('id'):
                    _vid2 = str(_inf2['id'])
                    _name_to_vid[_jf2.name[:-len('.info.json')]] = _vid2
                    _dir_vids.setdefault(str(_jf2.parent), set()).add(_vid2)
            # 等后台扫描下架完成（上传前同步一次）
            if _scan_thread is not None:
                try:
                    _scan_thread.join()
                except Exception:
                    pass
            # 所有 info.json 读取完毕，清理 yt-dlp 中间产物（对齐原版只上传最终文件）
            _clean_intermediate_sidecars(out)
            downloaded = [f for f in out.rglob('*') if f.is_file()]  # 重新收集最终文件（异常媒体已在前面物理删除）
            try:
                _set_job_progress(f'上传: {src.get("name") or ""}')
            except Exception:
                pass
            # 上传该源所有文件（视频 + 元数据 sidecar），保留相对目录层级（对齐 bili-sync-up），传完即删
            # 视频优先上传；单文件失败进入重试列表（收尾再试 2 轮）；最终失败的视频不写 archive
            _MEDIA_EXT = {'.mp4', '.mkv', '.flv', '.webm', '.m4a', '.mp3', '.flac', '.aac', '.ogg', '.opus', '.wav', '.ts'}
            dir_cache = {}
            _failed_vids = set()
            _cancelled_vids = set()
            _task_vids = set()
            _task_started = set()
            _retry_uploads = []
            try:
                _task_vids = create_pending_download_tasks(src, archive_titles, WORKDIR / f'archive_{src["id"]}.txt')
            except Exception as _e:
                log(f'创建下载任务失败: {_e}')

            import threading as _thr_up
            _up_lock = _thr_up.Lock()
            _dir_lock = _thr_up.Lock()

            def _after_upload(f, relp, fid, target_dir, _vk):
                with _up_lock:
                    try:
                        d1_exec('INSERT OR REPLACE INTO cloud_files(local_path,remote_path,remote_file_id,file_name,size,created_at,video_key,source_id) VALUES(?,?,?,?,?,?,?,?)',
                                (str(f), cloud_obj.real_path(target_dir), fid, f.name, f.stat().st_size, time.strftime('%Y-%m-%d %H:%M:%S'), _vk, src.get('id')))
                    except Exception:
                        pass
                    if relp.as_posix() in ass_meta:
                        _ass_rows.append((ass_meta[relp.as_posix()], target_dir, f.name, fid))
                    lstats['uploaded'] += 1
                    try:
                        f.unlink()  # 传完即删，本地不留存
                    except Exception:
                        pass

            _upload_files = sorted(
                [f for f in out.rglob('*') if f.is_file()],
                key=lambda _p: (0 if _p.suffix.lower() in _MEDIA_EXT else 1, str(_p)))
            def _upload_one(f):
                if not f.is_file():
                    return
                relp = f.relative_to(out)
                _is_media = f.suffix.lower() in _MEDIA_EXT
                _vk = None
                _vk_len = -1
                for _b, _vid in _name_to_vid.items():
                    if (f.name == _b or f.name.startswith(_b + '.') or f.name.startswith(_b + '-')) and len(_b) > _vk_len:
                        _vk = _vid
                        _vk_len = len(_b)
                if _vk is None:
                    _generic = (f.name in ('tvshow.nfo', 'season.nfo', 'poster.jpg', 'folder.jpg', 'fanart.jpg', 'landscape.jpg')
                                or bool(__import__('re').match(r'Season\d+[-_]', f.name)))
                    if not _generic:
                        _dv = _dir_vids.get(str(f.parent))
                        if _dv and len(_dv) == 1:
                            _vk = next(iter(_dv))
                if _vk and _vk in _task_vids:
                    with _up_lock:
                        # 每次都查D1实时状态：用户取消后必须立即生效，不能缓存旧状态
                        _st = task_status_for(src, _vk)
                        _need_start = False
                        if _st != 'cancelled' and _vk not in _task_started:
                            _need_start = True
                            _task_started.add(_vk)
                        if _st == 'cancelled':
                            _cancelled_vids.add(_vk)
                    if _st == 'cancelled':
                        log(f'下载任务已取消，跳过上传: {relp}')
                        return
                    if _need_start:
                        mark_task_running(src, _vk)
                if (not _is_media) and _vk:
                    with _up_lock:
                        _media_failed = _vk in _failed_vids
                    if _media_failed:
                        log(f'视频上传失败，附属文件延后重试: {relp}')
                        with _up_lock:
                            _retry_uploads.append((f, relp, None, _vk, _is_media, 'media failed'))
                        return
                rparent = '' if relp.parent.as_posix() in ('', '.') else relp.parent.as_posix()
                target_dir = rel_dir if not rparent else f'{rel_dir}/{rparent}'
                fid = None
                last_err = None
                # 覆盖旧同名文件，避免 auto_rename 产生重复（支持失败后重试覆盖）
                try:
                    with _up_lock:
                        if _vk:
                            _oldmaps = (d1_exec('SELECT id,remote_file_id FROM cloud_files WHERE remote_path=? AND file_name=? AND (video_key IS NULL OR video_key=?)', (target_dir, f.name, _vk)).get('result') or [{}])[0].get('results') or []
                        else:
                            _oldmaps = (d1_exec('SELECT id,remote_file_id FROM cloud_files WHERE remote_path=? AND file_name=? AND video_key IS NULL', (target_dir, f.name)).get('result') or [{}])[0].get('results') or []
                    _old_fids = [str(_om['remote_file_id']) for _om in _oldmaps if _om.get('remote_file_id')]
                    _old_ids = [_om.get('id') for _om in _oldmaps if _om.get('id')]
                    if _old_fids:
                        try:
                            cloud_obj.remove(_old_fids)
                        except Exception:
                            pass
                    if _old_ids:
                        try:
                            _ph = ','.join(['?'] * len(_old_ids))
                            d1_exec(f'DELETE FROM cloud_files WHERE id IN ({_ph})', tuple(_old_ids))
                        except Exception:
                            pass
                except Exception:
                    pass
                for _try in range(1, 3):
                    try:
                        with _dir_lock:
                            dir_id = dir_cache.get(target_dir)
                        if not dir_id:
                            dir_id = cloud_obj.ensure_dir(target_dir)
                            with _dir_lock:
                                dir_cache[target_dir] = dir_id
                        fid = cloud_obj.upload(dir_id, str(f))
                        break
                    except Exception as _ue:
                        last_err = _ue
                        if _try < 2:
                            time.sleep(5)
                if not fid:
                    log(f'上传失败(进入重试): {relp} - {last_err}')
                    with _up_lock:
                        if _is_media and _vk:
                            _failed_vids.add(_vk)
                        _retry_uploads.append((f, relp, target_dir, _vk, _is_media, str(last_err)))
                    return
                _after_upload(f, relp, fid, target_dir, _vk)


            # 并发上传：媒体文件先并发传完，再并发传附属文件（不同文件=不同 upload 会话，互不影响）
            try:
                _up_conc = max(1, min(8, int(SETTINGS.get('upload_concurrent_files') or 2)))
            except Exception:
                _up_conc = 2
            _media_up = [f for f in _upload_files if f.suffix.lower() in _MEDIA_EXT]
            _other_up = [f for f in _upload_files if f.suffix.lower() not in _MEDIA_EXT]
            if _up_conc > 1 and len(_upload_files) > 1:
                from concurrent.futures import ThreadPoolExecutor as _UPTPE
                with _UPTPE(max_workers=_up_conc) as _ex:
                    list(_ex.map(_upload_one, _media_up))
                with _UPTPE(max_workers=_up_conc) as _ex:
                    list(_ex.map(_upload_one, _other_up))
            else:
                for _uf in _upload_files:
                    _upload_one(_uf)

            # 收尾重试：再做 2 轮（媒体先重试；媒体成功后其附属文件才能上传）
            for _round in range(2):
                if not _retry_uploads:
                    break
                time.sleep(5 * (_round + 1))
                _still = []
                for (f, relp, target_dir, _vk, _is_media, _last) in _retry_uploads:
                    if not f.exists():
                        continue
                    if (not _is_media) and _vk and _vk in _failed_vids:
                        _still.append((f, relp, target_dir, _vk, _is_media, 'media failed'))
                        continue
                    if not target_dir:
                        rparent = '' if relp.parent.as_posix() in ('', '.') else relp.parent.as_posix()
                        target_dir = rel_dir if not rparent else f'{rel_dir}/{rparent}'
                    try:
                        if target_dir not in dir_cache:
                            dir_cache[target_dir] = cloud_obj.ensure_dir(target_dir)
                        dir_id = dir_cache[target_dir]
                        fid = cloud_obj.upload(dir_id, str(f))
                    except Exception as _ue:
                        _still.append((f, relp, target_dir, _vk, _is_media, str(_ue)))
                        continue
                    _after_upload(f, relp, fid, target_dir, _vk)
                    if _is_media and _vk:
                        _failed_vids.discard(_vk)
                _retry_uploads = _still
            for (_f, _relp, _td, _vk, _im, _last) in _retry_uploads:
                if _im or (_vk and _vk in _failed_vids):
                    log(f'上传最终失败: {_relp} - {_last}')
                    lstats['failed'] += 1
                    if _vk:
                        _failed_vids.add(_vk)
                    continue
                _target_dir = _td
                if not _target_dir:
                    try:
                        _rparent = '' if _relp.parent.as_posix() in ('', '.') else _relp.parent.as_posix()
                        _target_dir = rel_dir if not _rparent else f'{rel_dir}/{_rparent}'
                    except Exception:
                        _target_dir = rel_dir
                _queued = False
                try:
                    _queued = _queue_failed_file(_f, _target_dir, _f.name, _vk, src)
                except Exception as _e:
                    log(f'待上传文件入队失败: {_e}')
                if _queued:
                    log(f'附属文件入队待下次重传: {_relp}')
                    try:
                        _f.unlink()
                    except Exception:
                        pass
                else:
                    log(f'上传最终失败(无法入队): {_relp} - {_last}')
                    lstats['failed'] += 1
                    if _vk:
                        _failed_vids.add(_vk)
            if _retry_uploads:
                try:
                    _retry_uploads = []
                except Exception:
                    pass
            try:
                finish_download_tasks(src, _task_vids, _failed_vids, _cancelled_vids)
            except Exception as _e:
                log(f'更新下载任务状态失败: {_e}')
            for _m, _td, _fn, _fid in _ass_rows:
                try:
                    _key = _td + '/' + _fn
                    _now = int(time.time())
                    d1_exec('INSERT INTO danmaku_refresh(item_key,bvid,page,title,upload_date,source_id,remote_path,file_name,remote_file_id,last_update,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(item_key) DO UPDATE SET remote_file_id=excluded.remote_file_id,last_update=excluded.last_update,title=excluded.title,updated_at=excluded.updated_at',
                            (_key, _m['bvid'], _m['page'], _m['title'], _m['upload_date'], src.get('id'), _td, _fn, _fid, _now, time.strftime('%Y-%m-%d %H:%M:%S')))
                except Exception as _e:
                    log(f'记录弹幕刷新信息失败: {_e}')
            # 清理视频源本地目录里的空文件夹
            for d in sorted([p for p in out.rglob('*') if p.is_dir()], key=lambda p: len(p.parts), reverse=True):
                try:
                    d.rmdir()
                except OSError:
                    pass
            # 清理云盘上该源目录下的空目录（继承 bili-sync-up 逻辑）
            cloud_obj.cleanup_empty_dirs(rel_dir)
            # 把本轮下载的 ID 持久化到 D1（增量去重跨 runner 有效）
            save_archive_to_d1(src['id'], WORKDIR / f'archive_{src["id"]}.txt', archive_titles, video_metas, exclude_ids=(set(_failed_vids) | set(_cancelled_vids)))
            lstats['videos'].append(f'{platform}/{src["name"]}')
            try:
                _set_job_progress(f'完成: {src.get("name") or ""}')
            except Exception:
                pass
        except Exception as e:
            log(f'源 {src["name"]} 处理失败: {e}')
            lstats['failed'] += 1
            try:
                send_error_notification('源处理失败', str(e)[:500], f'源: {src.get("name")}')
            except Exception:
                pass
        finally:
            if _scan_thread is not None:
                try:
                    _scan_thread.join()
                except Exception:
                    pass
            try:
                if _a_holder.get('stop'):
                    _a_holder['stop'].set()
            except Exception:
                pass
            shutil.rmtree(out, ignore_errors=True)
        return new_videos

    _paused = _paused_platforms()
    _src_list = [s for s in SOURCES if (s.get('source_id') or s.get('type') == 'watch_later')]
    if _paused:
        _before_n = len(_src_list)
        _src_list = [s for s in _src_list if platform_of(s) not in _paused]
        if len(_src_list) < _before_n:
            log(f'暂停扫描平台: {sorted(_paused)}，跳过 {_before_n - len(_src_list)} 个源')
    _set_job_progress('同步源', 0, len(_src_list))
    _conc = 1
    try:
        _conc = max(1, int(SETTINGS.get('concurrent_sources') or 1))
    except Exception:
        _conc = 1
    if _conc > 1 and len(_src_list) > 1:
        log(f'并发处理源: {len(_src_list)} 个, 并发数 {_conc}')
        with _TPE(max_workers=min(_conc, len(_src_list))) as _ex:
            _futs = []
            for _idx, _src in enumerate(_src_list, 1):
                try:
                    _set_job_progress(f'同步源: {_src.get("name") or ""}', _idx, len(_src_list))
                except Exception:
                    pass
                _ls = {'uploaded': 0, 'deleted': 0, 'failed': 0, 'videos': [], 'video_titles': []}
                _cl = Cloud139(auth)
                _futs.append((_ex.submit(_process_src, _src, _cl, _ls), _ls))
            for _fu, _ls in _futs:
                try:
                    _new_videos += _fu.result()
                except Exception as _e:
                    log(f'源处理异常: {_e}')
                    _ls['failed'] += 1
                for _k in ('uploaded', 'deleted', 'failed'):
                    stats[_k] += _ls.get(_k, 0)
                stats['videos'].extend(_ls.get('videos', []))
                stats['video_titles'].extend(_ls.get('video_titles', []))
    else:
        _first_source = True
        for _idx, _src in enumerate(_src_list, 1):
            try:
                _set_job_progress(f'同步源: {_src.get("name") or ""}', _idx, len(_src_list))
            except Exception:
                pass
            if not _first_source:
                try:
                    _sdelay = float(SETTINGS.get('source_delay_seconds', 2) or 0)
                    if _sdelay > 0:
                        time.sleep(_sdelay)
                except Exception:
                    pass
                try:
                    _dk = 'submission_source_delay' if _src.get('type') == 'submission' else 'source_delay'
                    _delay = min(float(SETTINGS.get(_dk) or SETTINGS.get(_dk + '_seconds') or (5 if _dk == 'submission_source_delay' else 2)), 600.0)
                    if _src.get('type') == 'submission':
                        try:
                            _cnt = (d1_exec('SELECT COUNT(*) AS c FROM synced_items WHERE source_id=?', (_src.get('id'),)).get('result') or [{}])[0].get('results') or []
                            _cnt = int((_cnt[0] or {}).get('c') or 0) if _cnt else 0
                            _thr = int(SETTINGS.get('large_submission_threshold') or 100)
                            if _cnt >= _thr:
                                _delay *= max(1.0, float(SETTINGS.get('large_submission_delay_multiplier') or 2))
                        except Exception:
                            pass
                    _delay = min(_delay, 600.0)
                except Exception:
                    _delay = 0.0
                if _delay > 0:
                    time.sleep(_delay)
            _first_source = False
            _ls = {'uploaded': 0, 'deleted': 0, 'failed': 0, 'videos': [], 'video_titles': []}
            try:
                _new_videos += _process_src(_src, cloud, _ls)
            except Exception as _e:
                log(f'源处理异常: {_e}')
                _ls['failed'] += 1
                try:
                    send_error_notification('源处理异常', str(_e)[:500], f'源: {_src.get("name")}')
                except Exception:
                    pass
            for _k in ('uploaded', 'deleted', 'failed'):
                stats[_k] += _ls.get(_k, 0)
            stats['videos'].extend(_ls.get('videos', []))
            stats['video_titles'].extend(_ls.get('video_titles', []))

    stats['uploaded'] += _su_state.get('uploaded', 0)
    stats['deleted'] += _su_state.get('deleted', 0)
    _run_auto_cleanups()
    try:
        refresh_danmaku_due(cloud)
    except Exception as _e:
        log(f'弹幕更新调度失败: {_e}')
    # D1 写回失败必须反映为任务失败，否则 report 判 success 但账本缺失导致下轮重复下载
    if _SYNC_WRITE_FAILURES[0]:
        log(f'D1 写回失败 {_SYNC_WRITE_FAILURES[0]} 条，本轮标记为失败以确保重试')
        stats['failed'] += _SYNC_WRITE_FAILURES[0]
    stats['logs'] = LOG_LINES
    json.dump(stats, open('sync_result.json', 'w'), ensure_ascii=False)
    log(f'完成: {stats}')

    # ===== 推送通知：扫描完成（按开关+阈值）与云盘变化汇总（有变化就发）=====
    try:
        if (SETTINGS.get('notify_channel_enabled') or SETTINGS.get('enable_scan_notifications')) and (SETTINGS.get('notify_channel') or SETTINGS.get('active_channel') or 'none') != 'none':
            threshold = int(SETTINGS.get('notify_min_videos') or SETTINGS.get('notification_min_videos') or 1)
            if _new_videos >= threshold:
                title, content = _format_scan_notification(stats, time.time() - _start_t, len(SOURCES), _new_videos)
                send_notification(title, content, 'scan_completion')
        if stats.get('uploaded', 0) > 0 or stats.get('deleted', 0) > 0:
            title, content = _format_cloud_changes_notification(stats)
            send_notification(title, content, 'cloud_changes')
    except Exception as e:
        log(f'通知处理失败: {e}')


if __name__ == '__main__':
    try:
        main()
    except Exception as _fatal:
        import traceback as _tb
        _msg = f'{type(_fatal).__name__}: {_fatal}'
        print(f'[sync] 致命错误: {_msg}', flush=True)
        try:
            print(_tb.format_exc(), flush=True)
        except Exception:
            pass
        # 崩溃时也写 result，让 report.py 能把真实错误和已收集日志回写前端
        try:
            LOG_LINES.append(f'致命错误: {_msg}')
            json.dump({'uploaded': 0, 'failed': 1, 'error': _msg[:500],
                       'logs': LOG_LINES[-200:]},
                      open('sync_result.json', 'w'), ensure_ascii=False)
        except Exception:
            pass
        raise
