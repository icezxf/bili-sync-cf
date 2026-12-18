#!/usr/bin/env python3
"""B站弹幕下载 + XML/protobuf 转 ASS。
移植自 bili-sync-up 的 bilibili/danmaku（seg.so protobuf + ass_writer）。
流程：BVID -> 通过 view API 拿 cid -> seg.so 拉 protobuf 弹幕 -> 解析 -> 写 ASS。
"""
import json, urllib.request, urllib.parse, time, re


def _http_get(url, referer='https://www.bilibili.com/', proxy=None):
    headers = {
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0.0.0 Safari/537.36',
        'Referer': referer, 'Accept': '*/*',
    }
    if proxy:
        import requests
        r = requests.get(url, headers=headers, proxies={'http': proxy, 'https': proxy}, timeout=30)
        r.raise_for_status()
        return r.content
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read()


def bvid_to_cids(bvid, proxy=None):
    """BVID -> [(cid, page, part_title, duration_ms), ...]"""
    url = f'https://api.bilibili.com/x/web-interface/view?bvid={urllib.parse.quote(bvid)}'
    data = json.loads(_http_get(url, proxy=proxy).decode('utf-8'))
    if data.get('code') != 0 or not data.get('data'):
        return []
    d = data['data']
    out = []
    for p in d.get('pages') or []:
        out.append({
            'cid': p.get('cid'), 'aid': d.get('aid'), 'page': p.get('page'),
            'part': p.get('part') or d.get('title') or '', 'duration': p.get('duration', 0) * 1000,
        })
    return out


# ===== protobuf 最小解析（DmSegMobileReply: field 1 repeated DanmakuElem）=====
def _read_varint(buf, i):
    val = 0; shift = 0
    while i < len(buf):
        b = buf[i]; i += 1
        val |= (b & 0x7f) << shift
        if not (b & 0x80):
            break
        shift += 7
    return val, i


def _parse_elem(buf):
    """解析一个 DanmakuElem 消息"""
    e = {}
    i = 0
    while i < len(buf):
        key, i = _read_varint(buf, i)
        field, wire = key >> 3, key & 7
        if wire == 0:  # varint
            v, i = _read_varint(buf, i)
            if field in (1,2,3,4,5,8,9,11,13): e[field] = v
        elif wire == 2:  # length-delimited
            ln, i = _read_varint(buf, i)
            raw = buf[i:i+ln]; i += ln
            if field in (6,7,10,12):
                try: e[field] = raw.decode('utf-8', 'replace')
                except Exception: e[field] = ''
        elif wire == 5:
            i += 4
        elif wire == 1:
            i += 8
        else:
            break
    return {
        'id': e.get(1, 0), 'progress': e.get(2, 0), 'mode': e.get(3, 1),
        'fontsize': e.get(4, 25), 'color': e.get(5, 0xffffff),
        'content': e.get(7, ''), 'ctime': e.get(8, 0), 'pool': e.get(11, 0),
    }


def parse_danmaku_protobuf(buf):
    """解析 DmSegMobileReply -> list of elem"""
    out = []
    i = 0
    while i < len(buf):
        key, i = _read_varint(buf, i)
        field, wire = key >> 3, key & 7
        if wire == 2:
            ln, i = _read_varint(buf, i)
            raw = buf[i:i+ln]; i += ln
            if field == 1:
                out.append(_parse_elem(raw))
        elif wire == 0:
            _, i = _read_varint(buf, i)
        elif wire == 5:
            i += 4
        elif wire == 1:
            i += 8
        else:
            break
    return out


def fetch_danmaku(cid, aid=0, segments=6, proxy=None):
    """拉所有分段的弹幕"""
    elems = []
    for seg in range(1, segments + 1):
        url = f'https://api.bilibili.com/x/v2/dm/web/seg.so?type=1&oid={cid}&pid={aid}&segment_index={seg}'
        try:
            raw = _http_get(url, proxy=proxy)
            if not raw:
                break
            got = parse_danmaku_protobuf(raw)
            if not got:
                break
            elems.extend(got)
        except Exception:
            break
    # 去重
    seen = set(); uniq = []
    for e in elems:
        if e['id'] in seen:
            continue
        seen.add(e['id']); uniq.append(e)
    return uniq


def _ass_time(ms):
    """毫秒 -> ASS 时间 H:MM:SS.cc"""
    ms = int(ms)
    if ms < 0: ms = 0
    h = ms // 3600000
    m = (ms % 3600000) // 60000
    s = (ms % 60000) // 1000
    cs = (ms % 1000) // 10
    return f'{h}:{m:02d}:{s:02d}.{cs:02d}'


def _ass_color(color):
    """B站 RGB -> ASS BGR (&HBBGGRR)"""
    r = (color >> 16) & 0xff
    g = (color >> 8) & 0xff
    b = color & 0xff
    return f'{b:02x}{g:02x}{r:02x}'


def elems_to_ass(elems, title, width=1920, height=1080, cfg=None):
    """弹幕元素 -> ASS 文本（对齐 bili-sync-up 的 ass_writer 结构）"""
    cfg = cfg or {}
    font = cfg.get('danmaku_font', 'SimHei')
    font_size = int(cfg.get('danmaku_font_size', 25) or 25)
    duration = float(cfg.get('danmaku_duration', 8) or 8)
    opacity = float(cfg.get('danmaku_opacity', 1) or 1)
    outline = int(cfg.get('danmaku_outline', 1) or 1)
    bold = -1 if cfg.get('danmaku_bold') else 0
    # 透明度 -> PrimaryColour alpha (ASS: 00=不透明, FF=透明)
    alpha = int((1 - opacity) * 255)
    primary = f'&H{alpha:02X}FFFFFF'
    style = 'danmaku'
    header = (
        '[Script Info]\n'
        '; Script generated by bili-sync-cf (danmu2ass compatible)\n'
        f'Title: {title}\n'
        'ScriptType: v4.00+\n'
        f'PlayResX: {width}\nPlayResY: {height}\n'
        'Aspect Ratio: {0}:{1}\n'.format(width, height) +
        'Collisions: Normal\nWrapStyle: 2\nScaledBorderAndShadow: yes\n\n\n'
        '[V4+ Styles]\n'
        'Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, '
        'Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, '
        'Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n'
        f'Style: {style},{font},{font_size},{primary},&H000000FF,&H00000000,&H00000000,'
        f'{bold},0,0,0,100,100,0,0,1,{outline},0,2,10,10,10,1\n\n'
        '[Events]\n'
        'Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n'
    )
    lines = []
    for e in elems:
        text = str(e.get('content', '')).replace('{', '\\{').replace('}', '\\}')
        text = text.replace('\n', '\\N')
        start = e.get('progress', 0) / 1000.0
        end = start + duration
        color = _ass_color(e.get('color', 0xffffff))
        mode = e.get('mode', 1)
        # mode 1/2/3 滚动, 4/5 底部, 6/7 顶部
        effect = ''
        if mode in (4, 5):
            effect = '\\an8'  # 顶部
        elif mode in (6, 7):
            effect = '\\an2'  # 底部
        lines.append(
            f'Dialogue: 2,{_ass_time(start*1000)},{_ass_time(end*1000)},{style},,0,0,0,,'
            f'{{{effect}\\c&H{color}&}}{text}\n'
        )
    return header + ''.join(lines)


def download_danmaku_for_video(bvid, title, cfg=None, aid=0):
    """给一个 B站视频下载弹幕并返回 ASS 文本。bvid 从 info.json 的 id 取。"""
    proxy = (cfg or {}).get('network_proxy') or None
    pages = bvid_to_cids(bvid, proxy=proxy)
    if not pages:
        return {}
    out = {}
    for p in pages:
        elems = fetch_danmaku(p['cid'], p['aid'] or aid, proxy=proxy)
        part_title = p['part'] or title
        ass = elems_to_ass(elems, part_title, cfg=cfg)
        out[p['page']] = {'ass': ass, 'count': len(elems), 'cid': p['cid']}
    return out


if __name__ == '__main__':
    import sys
    bvid = sys.argv[1] if len(sys.argv) > 1 else 'BV1GJ411x7h7'
    r = download_danmaku_for_video(bvid, 'test')
    for k, v in r.items():
        print(f'page {k}: {v["count"]} 条弹幕, ASS {len(v["ass"])} 字节')
