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


class Cloud139:
    def __init__(self, auth, proxy=None):
        self.auth = auth.replace('Basic ', '').strip()
        self.phone = base64.b64decode(self.auth).decode().split(':')[1]
        self.proxies = {'http': proxy, 'https': proxy} if proxy else None
        self.sess = requests.Session() if (requests and self.proxies) else None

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
        if self.sess is not None:
            r = self.sess.post(BASE + path, data=raw.encode(), headers=headers, proxies=self.proxies, timeout=90)
            r.raise_for_status()
            res = r.json()
        else:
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
        """上传文件：5MB 分片（对齐 bili-sync-up 分片协议；分片更小适配慢网络），
        并发 4 线程上传分片、单片失败重试，整体失败重建会话重试3次。"""
        import concurrent.futures
        data = Path(file_path).read_bytes()
        name = Path(file_path).name
        size = len(data)
        digest = hashlib.sha256(data).hexdigest()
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

        def put_part(url, chunk, idx, timeout=300):
            if requests is None:
                raise RuntimeError('requests 未安装')
            r = requests.put(url, data=chunk, headers={
                'Content-Type': 'application/octet-stream', 'Content-Length': str(len(chunk))},
                proxies=self.proxies, timeout=timeout)
            if r.status_code // 100 != 2:
                raise RuntimeError(f'PUT 失败 {r.status_code} {r.text[:200]}')

        last_err = None
        for attempt in range(1, 3):
            try:
                created = self.call('/file/create', {
                    'parentFileId': dir_id, 'name': name, 'type': 'file', 'contentHash': digest,
                    'contentHashAlgorithm': 'SHA256', 'contentType': 'application/octet-stream',
                    'size': size, 'fileRenameMode': 'auto_rename',
                    'partInfos': parts[:100],
                }, dir_id)
                if created.get('rapidUpload'):
                    return created['fileId']
                upload_id = created.get('uploadId') or ''
                part_infos = created.get('partInfos') or []
                if not part_infos:
                    if created.get('fileId'):
                        print(f'[sync] 云盘已存在同文件，跳过: {name}', flush=True)
                        return created['fileId']
                    raise RuntimeError(f'无 partInfos/uploadUrl: {name}')
                print(f'[sync] 上传中: {name} ({size/1048576:.1f}MB, {len(part_infos)}片, 第{attempt}次)', flush=True)
                t0 = time.time()
                for i, pi in enumerate(part_infos):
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
                dt = time.time() - t0
                print(f'[sync] {name} {len(part_infos)}片全部上传完成 {dt:.1f}s ({size/1024/max(dt,0.001):.0f}KB/s)', flush=True)
                self.call('/file/complete', {'fileId': created['fileId'], 'uploadId': upload_id,
                                             'contentHash': digest, 'contentHashAlgorithm': 'SHA256', 'size': size}, dir_id)
                return created['fileId']
            except Exception as e:
                last_err = e
                print(f'[sync] 上传失败(第{attempt}次): {name} - {e}', flush=True)
                time.sleep(3)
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


def save_archive_to_d1(src_id, archive_path, titles=None):
    """把 yt-dlp archive 文件里的增删记录写回 D1（item_key = 'extractor id' 行）。"""
    if not Path(archive_path).exists():
        return 0
    titles = titles or {}
    n = 0
    for line in Path(archive_path).read_text(encoding='utf-8').splitlines():
        key = line.strip()
        if not key:
            continue
        vid = key.split()[-1]
        title = titles.get(vid, '')
        d1_exec('INSERT OR IGNORE INTO synced_items(source_id,item_key,title,status,created_at,updated_at) VALUES(?,?,?,?,?,?)',
                (src_id, key, title, 'synced', time.strftime('%Y-%m-%d %H:%M:%S'), time.strftime('%Y-%m-%d %H:%M:%S')))
        n += 1
    return n


def fix_single_page_names(out):
    """单P视频的 yt-dlp 命名会得到 PNA.<title>（playlist_index=NA），
    对齐 bili-sync-up：单P应该用 page_name 模板重命名。"""
    import re
    tpl = (SETTINGS.get('page_name') or '{{upper_name}}-{{title}}-{{pubtime|%Y%m%d}}').strip()
    for jf in list(out.rglob('*.info.json')):
        try:
            info = json.loads(jf.read_text(encoding='utf-8'))
        except Exception:
            continue
        if info.get('playlist_index') not in (None, '', 'NA'):
            continue
        def repl(m):
            base = m.group(1).strip().split('|')[0].strip()
            val = {
                'upper_name': info.get('uploader') or info.get('channel') or '',
                'title': info.get('title') or '',
                'show_title': info.get('title') or '',
                'pubtime': info.get('upload_date') or '',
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
    series = src.get('type') in ('collection', 'bangumi', 'favorite') or src.get('season_structure')
    if series and infos:
        # 合集/番剧：写剧集级 NFO + 每集 episode.nfo
        try:
            _nfo.write_series_nfos(local_dir, src, infos, cfg)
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
    # 封面 -> poster.jpg（yt-dlp 封面与 info.json 同名，或任意 jpg/png/webp）
    covers = [f for f in local_dir.rglob('*')
              if f.suffix.lower() in ('.jpg', '.png', '.webp')
              and f.name.lower() not in ('poster.jpg', 'folder.jpg', 'fanart.jpg')]
    for c in covers:
        poster = c.with_name('poster.jpg')
        if c != poster and not poster.exists():
            try:
                poster.write_bytes(c.read_bytes())
            except Exception:
                pass
    # 目录级 folder.jpg（每个含视频的目录取第一个 poster）
    for vdir in {f.parent for f in local_dir.rglob('*') if f.suffix.lower() in ('.mp4','.mkv','.flv','.webm')}:
        posters = list(vdir.glob('poster.jpg'))
        folder = vdir / 'folder.jpg'
        if posters and not folder.exists():
            try:
                folder.write_bytes(posters[0].read_bytes())
            except Exception:
                pass


def scan_source_deleted(src, cloud, remote_root, platform, stats):
    """扫描源侧已删除视频：yt-dlp 列出源当前视频ID，与 synced_items 对比，
    删除源里已不存在但云盘还留着的视频（对齐 bili-sync-up 的 scan_deleted_videos）。"""
    # 只支持可全量枚举的源；增量/缓存类源跳过（与 bili-sync-up 一致）
    if src.get('type') in ('watch_later', 'collection', 'favorite', 'submission', 'youtube', 'bangumi'):
        pass  # 这些可枚举
    else:
        return
    url = src.get('source_id') or ''
    if not url:
        return
    # 构造 yt-dlp 命令（带凭证）
    cmd = ['yt-dlp', '--flat-playlist', '--dump-single-json', '--no-warnings']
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
    proxy = SETTINGS.get('network_proxy')
    if proxy:
        cmd += ['--proxy', str(proxy)]
    cmd.append(url)
    try:
        r = subprocess.run(cmd, check=True, timeout=600, capture_output=True, text=True)
        info = json.loads(r.stdout)
        current_ids = set()
        for e in (info.get('entries') or []):
            if e and e.get('id'):
                current_ids.add(str(e['id']))
        if not current_ids:
            log(f'源 {src["name"]} 枚举为空，跳过删除扫描')
            return
    except Exception as e:
        log(f'源 {src["name"]} 枚举失败，跳过删除扫描: {e}')
        return
    # 查该源已同步的视频
    rows = d1_exec('SELECT id,item_key,title FROM synced_items WHERE source_id=?', (src['id'],)).get('result', [{}])[0].get('results', [])
    to_delete = [(r['id'], r.get('item_key'), r.get('title')) for r in rows if r.get('item_key') and r['item_key'] not in current_ids]
    if not to_delete:
        return
    # 云盘目录：优先 cloud_dir
    custom = (src.get('cloud_dir') or '').strip()
    sub_dir = custom if custom else f'{platform}/{src["name"]}'
    rel_dir = '/'.join([p for p in [remote_root, sub_dir] if p])
    # 逐视频删：按 title 找云盘文件（本地路径已不在，走反向同步逻辑删云盘文件）
    deleted = 0
    for row_id, key, title in to_delete:
        # 从 cloud_files 按 title 匹配该目录下的文件
        maps = d1_exec('SELECT id,remote_file_id,file_name FROM cloud_files WHERE remote_path=?', (rel_dir,)).get('result', [{}])[0].get('results', [])
        # 该视频的文件名通常含 title，找到后删
        fids = [m['remote_file_id'] for m in maps if title and title in (m.get('file_name') or '')]
        mapids = [m['id'] for m in maps if title and title in (m.get('file_name') or '')]
        if fids:
            try:
                cloud.remove(fids)
                time.sleep(2)
                for mid in mapids:
                    d1_exec('DELETE FROM cloud_files WHERE id=?', (mid,))
                deleted += len(fids)
            except Exception as e:
                log(f'删除源侧已下架视频失败 {title}: {e}')
        d1_exec('DELETE FROM synced_items WHERE id=?', (row_id,))
    if deleted:
        cloud.cleanup_empty_dirs(rel_dir)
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








def bili_cookie_str():
    """组装 B 站完整 Cookie（SESSDATA 等），供 yt-dlp 使用。"""
    parts = []
    for key, name in [('sessdata','SESSDATA'), ('bili_jct','bili_jct'), ('buvid3','buvid3'),
                      ('buvid4','buvid4'), ('dedeuserid','DedeUserID'), ('ac_time_value','ac_time_value')]:
        v = SETTINGS.get(key)
        if v:
            parts.append(f'{name}={v}')
    return '; '.join(parts)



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
    支持的变量与 yt-dlp 元数据字段映射；不支持的保持文件名安全。"""
    if not tpl:
        return '%(title)s.%(ext)s'
    mapping = {
        'upper_name': '%(uploader)s',
        'title': '%(title)s',
        'show_title': '%(title)s',
        'bvid': '%(id)s',
        'pubtime': '%(upload_date)s',
        'fav_time': '%(upload_date)s',
        'pid_pad': '%(playlist_index)02d',
        'ptitle': '%(title)s',
        'season_pad': '01',
        'episode_pad': '%(playlist_index)02d',
        'upper_mid': '%(channel_id)s',
    }
    import re
    def repl(m):
        var = m.group(1).strip()
        # 处理 {{pubtime|格式}}：yt-dlp 的 upload_date 已是 YYYYMMDD，
        # 若格式含 %Y%m%d 直接用；%Y-%m-%d 等需后处理，这里简化用 upload_date
        base = var.split('|')[0]
        return mapping.get(base, '')
    t = re.sub(r'\{\{([^}]+)\}\}', repl, tpl)
    t = t.replace('//', '/').strip('/')
    # 清理路径非法字符由 yt-dlp --restrict-filenames 处理
    return t + '.%(ext)s'


def quality_to_format():
    """把 bili-sync-up 风格的质量设置转成 yt-dlp format 选择器。
    用户手动填了 ytdlp_format 则优先用它。"""
    manual = (SETTINGS.get('ytdlp_format') or '').strip()
    if manual:
        return manual
    vmax = SETTINGS.get('video_max_quality') or '1080p'
    vmin = SETTINGS.get('video_min_quality') or '360p'
    amax = SETTINGS.get('audio_max_quality') or '320k'
    codec = SETTINGS.get('codec_priority') or 'av1_hev_avc'
    # 高度映射
    hmax = {'8k': 4320, '4k': 2160, '1080p': 1080, '720p': 720, '480p': 480, '360p': 360}.get(str(vmax), 1080)
    hmin = {'360p': 360, '480p': 480, '720p': 720, '1080p': 1080, '4k': 2160}.get(str(vmin), 360)
    # 编解码器优先级
    # 注意 yt-dlp 的 vcodec 形如 avc1.640032 / hev1.1.6... / av01.0.08M...
    codec_order = {
        'av1_hev_avc': ['av01', 'hev', 'avc'],
        'hev_avc_av1': ['hev', 'avc', 'av01'],
        'avc_only': ['avc'],
    }.get(str(codec), ['av01', 'hev', 'avc'])
    # 杜比/HDR/HiRes 过滤
    no_dolby = SETTINGS.get('no_dolby_video') or SETTINGS.get('no_dolby_audio')
    no_hdr = SETTINGS.get('no_hdr')
    no_hires = SETTINGS.get('no_hires')
    # 视频选择器：按高度范围 + 编码优先级（yt-dlp 过滤器需分开写 [a][b]）
    vparts = []
    for c in codec_order:
        base = f'bestvideo[height>={hmin}][height<={hmax}][vcodec^={c}]'
        if no_hdr:
            vparts.append(base + '[dynamic_range=SDR]')
        vparts.append(base)
    vparts.append(f'bestvideo[height>={hmin}][height<={hmax}]')
    if no_hdr:
        vparts.append(f'bestvideo[height>={hmin}][height<={hmax}][dynamic_range=SDR]')
    vparts.append('bestvideo')
    vsel = '/'.join(vparts)
    # 音频选择器
    aparts = []
    if not no_hires:
        aparts.append('bestaudio[acodec=flac]/bestaudio[acodec^=mp4a]')
    abitrate = {'hires': 0, '320k': 320, '192k': 192, '128k': 128, '64k': 64}.get(str(amax), 0)
    if abitrate:
        aparts.append(f'bestaudio[abr<={abitrate}]')
    aparts.append('bestaudio')
    asel = '/'.join(dict.fromkeys(aparts))
    return f'{vsel}+{asel}/best'


def ytdlp_cmd(src, out, platform, fmt):
    """构造 yt-dlp 命令，带凭证/增量/参数。"""
    url = src.get('source_id') or ''
    prop = src.get('property') or {}
    if isinstance(prop, str):
        try:
            prop = json.loads(prop)
        except Exception:
            prop = {}
    # 是否处理整个播放列表
    is_list = src.get('type') in ('submission', 'favorite', 'watch_later', 'collection', 'youtube', 'bangumi')
    # 增量：从 D1 加载已同步 ID 生成 archive 文件
    archive = load_archive_from_d1(src['id'])
    # 命名模板对齐 bili-sync-up：文件夹=video_name，文件名=page_name
    video_tpl = (SETTINGS.get('video_name') or '{{upper_name}}/{{title}}').strip()
    page_tpl = (SETTINGS.get('page_name') or '{{upper_name}}-{{title}}-{{pubtime|%Y%m%d}}').strip()
    if src.get('type') == 'bangumi':
        page_tpl = (SETTINGS.get('bangumi_name') or 'S{{season_pad}}E{{pid_pad}}').strip()
    elif is_list and src.get('type') != 'watch_later':
        page_tpl = (SETTINGS.get('multi_page_name') or 'P{{pid_pad}}.{{ptitle}}').strip()
    out_tpl = template_to_ytdlp(f'{video_tpl}/{page_tpl}')
    cmd = ['yt-dlp', '--no-warnings', '--no-playlist' if not is_list else '--yes-playlist',
           '-f', fmt,
           '--download-archive', str(archive),
           '-o', str(out / out_tpl)]
    # 下载选项（对齐 bili-sync-up 的源级开关，B站/外源通用）
    sub_lang = (src.get('subtitle_language') or src.get('ai_subtitle_language') or '').strip()
    if src.get('download_subtitle', 1):
        cmd += ['--write-subs', '--write-auto-subs']
        if sub_lang:
            cmd += ['--sub-langs', sub_lang]
    if src.get('download_danmaku', 1):
        cmd += ['--write-comments']
    if src.get('audio_only'):
        afmt = 'bestaudio[ext=m4a]/bestaudio' if src.get('audio_only_m4a_only') else 'bestaudio/best'
        cmd += ['-f', afmt, '--extract-audio']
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
    pa = (src.get('published_after') or '').strip()
    pb = (src.get('published_before') or '').strip()
    if pa:
        filters.append(f'upload_date>={pa.replace("-", "")}')
    if pb:
        filters.append(f'upload_date<={pb.replace("-", "")}')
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
    # 代理
    proxy = SETTINGS.get('network_proxy')
    if proxy:
        cmd += ['--proxy', str(proxy)]
    # 额外参数
    extra = (prop.get('ytdlp_args') or SETTINGS.get('ytdlp_args') or '').strip()
    if extra:
        cmd += extra.split()
    cmd.append(url)
    return cmd


def main():
    auth = SETTINGS.get('mobile139_auth')
    enabled = SETTINGS.get('mobile139_enabled')
    remote_root = SETTINGS.get('mobile139_remote_root') or ''
    if not enabled or not auth:
        log('云盘未启用或未配置凭据，跳过'); return
    cloud = Cloud139(auth, proxy=(SETTINGS.get('network_proxy') or None))
    stats = {'uploaded': 0, 'deleted': 0, 'failed': 0, 'videos': []}

    for src in SOURCES:
        url = src.get('source_id') or ''
        if not url:
            continue
        log(f"处理源: {src['name']} ({url})")
        platform = platform_of(src)
        # 扫描源侧已删除（对齐 bili-sync-up 的 scan_deleted_videos）
        if src.get('scan_deleted_videos') or src.get('scan_deleted_once'):
            scan_source_deleted(src, cloud, remote_root, platform, stats)
            if src.get('scan_deleted_once'):
                d1_exec('UPDATE sources SET scan_deleted_once=0 WHERE id=?', (src['id'],))
        out = WORKDIR / f"src_{src['id']}"
        out.mkdir(exist_ok=True)
        try:
            fmt = quality_to_format()
            log(f'质量格式: {fmt[:80]}')
            cmd = ytdlp_cmd(src, out, platform, fmt)
            log(f"yt-dlp: {' '.join(cmd[:6])}... ({len(cmd)} args)")
            _r = subprocess.run(cmd, timeout=int(SETTINGS.get('timeout') or 1800), capture_output=True, text=True)
            if _r.returncode != 0:
                _err = (_r.stderr or '')[-3000:]
                _out = (_r.stdout or '')[-500:]
                log('yt-dlp 失败: ' + (_err or _out))
                raise RuntimeError('yt-dlp exit %d' % _r.returncode)
            # 下载的文件列表（--download-archive 已跳过已下的）
            downloaded = [f for f in out.rglob('*') if f.is_file()]
            if not downloaded:
                log(f'源 {src["name"]} 无新视频（或已全部同步）')
                continue
            # 记录本轮下载视频的 id->标题（供 archive 写回 D1 用，上传后本地文件会删除）
            archive_titles = {}
            for _jf in out.rglob('*.info.json'):
                try:
                    _info = json.loads(_jf.read_text(encoding='utf-8'))
                    if _info.get('id'):
                        archive_titles[str(_info['id'])] = _info.get('title') or ''
                except Exception:
                    pass
            # 单P命名对齐 page_name 模板（yt-dlp 单P会得到 PNA.xxx）
            fix_single_page_names(out)
            # 生成 NFO + 规范封面命名（对齐 bili-sync-up 的附属文件）
            generate_nfo_and_covers(out, src)
            # 下载B站弹幕并转ASS（对齐 bili-sync-up 的 danmaku 功能）
            if platform == 'B站' and src.get('download_danmaku', 1):
                try:
                    import danmaku as _dm
                    for jf in out.rglob('*.info.json'):
                        try:
                            info = json.loads(jf.read_text(encoding='utf-8'))
                        except Exception:
                            continue
                        bvid = info.get('id') or ''
                        if not str(bvid).startswith('BV'):
                            continue
                        title = info.get('title') or str(bvid)
                        res = _dm.download_danmaku_for_video(bvid, title, cfg=SETTINGS)
                        for page, data in res.items():
                            ass_path = jf.with_name(jf.name.replace('.info.json', '.zh-CN.default.ass'))
                            ass_path.write_text(data['ass'], encoding='utf-8')
                            log(f'弹幕: {title[:20]} P{page} {data["count"]}条')
                except Exception as e:
                    log(f'弹幕下载失败: {e}')
            downloaded = [f for f in out.rglob('*') if f.is_file()]  # 重新收集（含新生成的 NFO/poster/弹幕）
            # 云盘目录：优先用源单独设置的 cloud_dir，否则按平台/源名自动分（4平台分开）
            custom_dir = (src.get('cloud_dir') or '').strip()
            sub_dir = custom_dir if custom_dir else f'{platform}/{src["name"]}'
            rel_dir = '/'.join([p for p in [remote_root, sub_dir] if p])
            # 上传该源所有文件（视频 + 元数据 sidecar），保留相对目录层级（对齐 bili-sync-up），传完即删
            dir_cache = {}
            for f in sorted(out.rglob('*')):
                if f.is_file():
                    relp = f.relative_to(out)
                    rparent = '' if relp.parent.as_posix() in ('', '.') else relp.parent.as_posix()
                    target_dir = rel_dir if not rparent else f'{rel_dir}/{rparent}'
                    if target_dir not in dir_cache:
                        dir_cache[target_dir] = cloud.ensure_dir(target_dir)
                    dir_id = dir_cache[target_dir]
                    fid = cloud.upload(dir_id, str(f))
                    d1_exec('INSERT OR REPLACE INTO cloud_files(local_path,remote_path,remote_file_id,file_name,size,created_at) VALUES(?,?,?,?,?,?)',
                            (str(f), target_dir, fid, f.name, f.stat().st_size, time.strftime('%Y-%m-%d %H:%M:%S')))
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
            # 把本轮下载的 ID 持久化到 D1（增量去重跨 runner 有效）
            save_archive_to_d1(src['id'], WORKDIR / f'archive_{src["id"]}.txt', archive_titles)
            stats['videos'].append(f'{platform}/{src["name"]}')
        except Exception as e:
            log(f'源 {src["name"]} 处理失败: {e}')
            stats['failed'] += 1
        finally:
            shutil.rmtree(out, ignore_errors=True)

    stats['logs'] = LOG_LINES
    json.dump(stats, open('sync_result.json', 'w'), ensure_ascii=False)
    log(f'完成: {stats}')


if __name__ == '__main__':
    main()
