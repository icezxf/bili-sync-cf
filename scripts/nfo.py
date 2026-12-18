#!/usr/bin/env python3
"""NFO 生成：对齐 bili-sync-up 的 utils/nfo.rs。
普通视频 -> movie.nfo；合集/番剧 -> tvshow.nfo + season.nfo + episode.nfo。
数据来自 yt-dlp 的 info.json（扁平元数据），季/集结构从 playlist 信息推导。
"""
import json, html, re
from pathlib import Path


def _x(s):
    """XML 转义"""
    return html.escape(str(s or ''), quote=False)


def _clean(s):
    """去 HTML 标签"""
    return re.sub(r'<[^>]+>', '', str(s or ''))


def _date(uploaded):
    uploaded = str(uploaded or '')
    if len(uploaded) >= 8:
        return f'{uploaded[:4]}-{uploaded[4:6]}-{uploaded[6:8]}'
    return ''


def movie_nfo(info, cfg=None):
    """电影/普通视频 NFO（增强版）"""
    cfg = cfg or {}
    title = _clean(info.get('title'))
    orig = _clean(info.get('original_title') or title)
    uploader = _clean(info.get('uploader') or info.get('channel') or '')
    uploaded = info.get('upload_date') or ''
    duration = int(info.get('duration') or 0)
    desc = _clean(info.get('description'))[:2000]
    bvid = info.get('id') or ''
    view = info.get('view_count') or info.get('like_count') or 0
    cats = info.get('categories') or []
    lines = [
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
        '<movie>',
        f'  <title>{_x(title)}</title>',
        f'  <originaltitle>{_x(orig)}</originaltitle>',
        f'  <sorttitle>{_x(title)}</sorttitle>',
        f'  <studio>{_x(uploader)}</studio>',
        f'  <year>{_x(str(uploaded)[:4])}</year>',
        f'  <premiered>{_date(uploaded)}</premiered>',
        f'  <aired>{_date(uploaded)}</aired>',
        f'  <runtime>{duration // 60}</runtime>',
        f'  <plot>{_x(desc)}</plot>',
        f'  <dateadded>{_date(uploaded)}</dateadded>',
        f'  <uniqueid type="bili">{_x(bvid)}</uniqueid>',
        f'  <id>{_x(bvid)}</id>',
    ]
    for c in cats[:10]:
        lines.append(f'  <genre>{_x(_clean(c))}</genre>')
    if cfg.get('nfo_include_genre') and uploader:
        lines.append(f'  <actor><name>{_x(uploader)}</name></actor>')
    lines.append('</movie>')
    return '\n'.join(lines) + '\n'


def episode_nfo(info, season=1, episode=1, cfg=None):
    """单集 NFO（合集/番剧）"""
    cfg = cfg or {}
    title = _clean(info.get('title'))
    uploader = _clean(info.get('uploader') or info.get('channel') or '')
    uploaded = info.get('upload_date') or ''
    duration = int(info.get('duration') or 0)
    desc = _clean(info.get('description'))[:2000]
    bvid = info.get('id') or ''
    return '\n'.join([
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
        '<episodedetails>',
        f'  <title>{_x(title)}</title>',
        f'  <season>{season}</season>',
        f'  <episode>{episode}</episode>',
        f'  <showtitle>{_x(uploader)}</showtitle>',
        f'  <studio>{_x(uploader)}</studio>',
        f'  <aired>{_date(uploaded)}</aired>',
        f'  <runtime>{duration // 60}</runtime>',
        f'  <plot>{_x(desc)}</plot>',
        f'  <uniqueid type="bili">{_x(bvid)}</uniqueid>',
        '</episodedetails>',
    ]) + '\n'


def tvshow_nfo(show_name, uploader, intro, uploaded, poster_url='', fanart_url='', cfg=None):
    """剧集总信息 tvshow.nfo"""
    return '\n'.join([
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
        '<tvshow>',
        f'  <title>{_x(_clean(show_name))}</title>',
        f'  <originaltitle>{_x(_clean(show_name))}</originaltitle>',
        f'  <showtitle>{_x(_clean(show_name))}</showtitle>',
        f'  <studio>{_x(_clean(uploader))}</studio>',
        f'  <year>{_x(str(uploaded)[:4])}</year>',
        f'  <premiered>{_date(uploaded)}</premiered>',
        f'  <plot>{_x(_clean(intro))}</plot>',
        f'  <status>Ended</status>',
        (f'  <thumb aspect="poster">{_x(poster_url)}</thumb>' if poster_url else ''),
        (f'  <fanart><thumb>{_x(fanart_url)}</thumb></fanart>' if fanart_url else ''),
        '</tvshow>',
    ]) + '\n'


def season_nfo(show_name, season, intro, uploaded, cfg=None):
    """季信息 season.nfo"""
    return '\n'.join([
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
        '<season>',
        f'  <title>{_x(_clean(show_name))} 第{season}季</title>',
        f'  <seasonnumber>{season}</seasonnumber>',
        f'  <showtitle>{_x(_clean(show_name))}</showtitle>',
        f'  <year>{_x(str(uploaded)[:4])}</year>',
        f'  <premiered>{_date(uploaded)}</premiered>',
        f'  <plot>{_x(_clean(intro))}</plot>',
        '</season>',
    ]) + '\n'


def write_series_nfos(series_root, src, infos, cfg=None):
    """为合集/番剧源写 tvshow.nfo + season.nfo + 每集 episode.nfo。
    series_root: 该源在云盘/本地的根目录
    src: 源配置（name 作为剧名）
    infos: [(info.json路径, info字典), ...]
    """
    show_name = src.get('name') or '合集'
    season_num = 1  # 简化：单季；多季可按 folder_structure 模板扩展
    uploader = ''
    intro = ''
    uploaded = ''
    poster = fanart = ''
    if infos:
        first = infos[0][1]
        uploader = first.get('uploader') or first.get('channel') or ''
        intro = first.get('description') or ''
        uploaded = first.get('upload_date') or ''
        poster = first.get('thumbnail') or ''
    # tvshow.nfo
    (series_root / 'tvshow.nfo').write_text(
        tvshow_nfo(show_name, uploader, intro, uploaded, poster, fanart, cfg), encoding='utf-8')
    # season.nfo
    (series_root / f'season.nfo').write_text(
        season_nfo(show_name, season_num, intro, uploaded, cfg), encoding='utf-8')
    # 每集 episode.nfo
    def _nfo_sort_key(pair):
        v = pair[1].get('playlist_index')
        return int(v) if v not in (None, '', 'NA') else 0
    for ep_idx, (jf, info) in enumerate(sorted(infos, key=_nfo_sort_key), 1):
        ep_val = info.get('playlist_index')
        ep = int(ep_val) if ep_val not in (None, '', 'NA') else ep_idx
        ep_path = str(jf).replace('.info.json', '.nfo')
        Path(ep_path).write_text(episode_nfo(info, season_num, ep, cfg), encoding='utf-8')
