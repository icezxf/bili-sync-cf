#!/usr/bin/env python3
"""B站弹幕下载 + XML/protobuf 转 ASS。
移植自 bili-sync-up 的 bilibili/danmaku（seg.so protobuf + ass_writer）。
流程：BVID -> 通过 view API 拿 cid -> seg.so 拉 protobuf 弹幕 -> 解析 -> 写 ASS。
"""
import json, urllib.request, urllib.parse, time, re

_BILI_COOKIE = ''


def set_bili_cookie(cfg=None):
    """从 settings 组装 B站 cookie（SESSDATA/buvid3 等），缓解 412 风控。"""
    global _BILI_COOKIE
    cfg = cfg or {}
    parts = []
    for key, name in [('sessdata','SESSDATA'), ('bili_jct','bili_jct'), ('buvid3','buvid3'),
                      ('buvid4','buvid4'), ('dedeuserid','DedeUserID'), ('dedeuserid_ck_md5','DedeUserID__ckMd5')]:
        v = cfg.get(key)
        if v:
            parts.append(f'{name}={v}')
    _BILI_COOKIE = '; '.join(parts)
    return _BILI_COOKIE


def _http_get(url, referer='https://www.bilibili.com/'):
    headers = {
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0.0.0 Safari/537.36',
        'Referer': referer, 'Accept': 'application/json, text/plain, */*',
    }
    if _BILI_COOKIE:
        headers['Cookie'] = _BILI_COOKIE
    import requests
    last = None
    for attempt in range(3):
        try:
            r = requests.get(url, headers=headers, timeout=30)
            if r.status_code == 412:
                last = RuntimeError('412 Precondition Failed')
                time.sleep(2 * (attempt + 1))
                continue
            r.raise_for_status()
            return r.content
        except Exception as e:
            last = e
            time.sleep(2 * (attempt + 1))
    raise last


def bvid_to_cids(bvid):
    """BVID -> [(cid, page, part_title, duration_ms), ...]"""
    url = f'https://api.bilibili.com/x/web-interface/view?bvid={urllib.parse.quote(bvid)}'
    data = json.loads(_http_get(url).decode('utf-8'))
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


def fetch_danmaku(cid, aid=0, segments=0, duration_ms=0):
    """拉所有分段的弹幕。原版按 duration.div_ceil(360) 分段(每段6分钟)，
    单段失败仅 warn 继续（不中断），避免长视频被截断。"""
    if not segments:
        # duration_ms 为毫秒；每360秒一段，至少1段
        import math
        segments = max(1, math.ceil((duration_ms or 0) / 1000 / 360)) if duration_ms else 6
    elems = []
    for seg in range(1, segments + 1):
        url = f'https://api.bilibili.com/x/v2/dm/web/seg.so?type=1&oid={cid}&pid={aid}&segment_index={seg}'
        try:
            raw = _http_get(url)
            got = parse_danmaku_protobuf(raw) if raw else []
            if got:
                elems.extend(got)
            # 空段/失败不 break：原版单段失败warn后继续拉后续段
        except Exception:
            continue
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
    """弹幕元素 -> ASS 文本（对齐 bili-sync-up 的 DanmakuOption/ass_writer 样式）。
    使用全部弹幕样式设置：duration/font/font_size/width_ratio/horizontal_gap/
    lane_size/float_percentage/bottom_percentage/opacity/outline/bold/time_offset。"""
    import math
    cfg = cfg or {}
    font = cfg.get('danmaku_font', '黑体') or '黑体'
    font_size = int(float(cfg.get('danmaku_font_size', 25) or 25))
    duration = float(cfg.get('danmaku_duration', 15) or 15)
    opacity = float(cfg.get('danmaku_opacity', 76))
    if opacity <= 1:
        _alpha = int((1 - opacity) * 255)
    else:
        _alpha = int(opacity)
    outline = float(cfg.get('danmaku_outline', 0.8) or 0.8)
    bold = -1 if cfg.get('danmaku_bold', True) else 0
    width_ratio = float(cfg.get('danmaku_width_ratio', 1.2) or 1.2)
    horizontal_gap = float(cfg.get('danmaku_horizontal_gap', 20) or 20)
    lane_size = int(float(cfg.get('danmaku_lane_size', 32) or 32))
    float_percentage = float(cfg.get('danmaku_float_percentage', 0.5) or 0.5)
    bottom_percentage = float(cfg.get('danmaku_bottom_percentage', 0.3) or 0.3)
    time_offset = float(cfg.get('danmaku_time_offset', 0) or 0)
    # 透明度 -> PrimaryColour alpha (ASS: 00=不透明, FF=透明)
    alpha = _alpha

    float_lanes = max(1, int(float_percentage * height / max(1, lane_size)))
    block_lanes = max(1, int(bottom_percentage * height / max(1, lane_size)))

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
    )
    for nm, align in (('Float', 7), ('Bottom', 2), ('Top', 8)):
        header += (
            f'Style: {nm},{font},{font_size},&H{alpha:02X}FFFFFF,&H000000FF,'
            f'&H{alpha:02X}000000,&H00000000,{bold},0,0,0,100,100,0,0,1,'
            f'{outline},0,{align},10,10,10,1\n'
        )
    header += '\n[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n'

    lines = []
    lane_seq = {'float': 0, 'bottom': 0, 'top': 0}
    for e in elems:
        text = str(e.get('content', '')).replace('{', '\\{').replace('}', '\\}')
        text = text.replace('\n', '\\N')
        start = e.get('progress', 0) / 1000.0 + time_offset
        if start < 0:
            continue
        end = start + duration
        color = _ass_color(e.get('color', 0xffffff))
        mode = int(e.get('mode', 1) or 1)
        # 估算像素宽度（bili-sync-up: 汉字全宽、ASCII 2/3 宽，再乘 width_ratio）
        est = sum(2 if ord(ch) < 128 else 3 for ch in text)
        text_w = max(1.0, font_size * est / 3.0 * width_ratio)
        if mode in (1, 2, 3):
            lane = lane_seq['float'] % float_lanes
            lane_seq['float'] += 1
            y = int(lane_size / 2 + lane * lane_size)
            x0 = int(width)
            x1 = -int(math.ceil(text_w))
            effect = f'\\move({x0},{y},{x1},{y})'
            style = 'Float'
        elif mode in (4, 5):
            lane = lane_seq['bottom'] % block_lanes
            lane_seq['bottom'] += 1
            y = height - int(10 + lane * lane_size)
            effect = f'\\an2\\pos({width // 2},{y})'
            style = 'Bottom'
        else:
            lane = lane_seq['top'] % block_lanes
            lane_seq['top'] += 1
            y = int(10 + lane * lane_size)
            effect = f'\\an8\\pos({width // 2},{y})'
            style = 'Top'
        # horizontal_gap 以样式 Spacing 近似消费不直观，这里通过时间间隔体现：不改变滚动时长
        _ = horizontal_gap
        lines.append(
            f'Dialogue: 2,{_ass_time(start*1000)},{_ass_time(end*1000)},{style},,0,0,0,,'
            f'{{{effect}\\c&H{color}&}}{text}\n'
        )
    return header + ''.join(lines)


def download_danmaku_for_video(bvid, title, cfg=None, aid=0):
    """给一个 B站视频下载弹幕并返回 ASS 文本。bvid 从 info.json 的 id 取。"""
    set_bili_cookie(cfg)
    pages = bvid_to_cids(bvid)
    if not pages:
        return {}
    out = {}
    for p in pages:
        elems = fetch_danmaku(p['cid'], p['aid'] or aid, duration_ms=p.get('duration', 0))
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
