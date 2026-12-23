#!/usr/bin/env python3
"""NFO 生成：对齐 bili-sync-up 的 utils/nfo.rs。
普通视频 -> movie.nfo；合集/番剧 -> tvshow.nfo + season.nfo + episode.nfo。
数据来自 yt-dlp 的 info.json（扁平元数据），季/集结构从 playlist 信息推导。
"""
import json, html, re
from pathlib import Path


def _sanitize(s):
    s = str(s or '')
    return ''.join(ch for ch in s if ch in '\t\r\n' or (0x20 <= ord(ch) <= 0xD7FF) or (0xE000 <= ord(ch) <= 0xFFFD) or (0x10000 <= ord(ch) <= 0x10FFFF))


def _x(s):
    """XML 转义（过滤非法XML字符）"""
    return html.escape(_sanitize(s), quote=False)


def _clean(s):
    """去 HTML 标签"""
    return re.sub(r'<[^>]+>', '', str(s or ''))


def _cdata(s):
    return '<![CDATA[' + _sanitize(s).replace(']]>', ']]]]><![CDATA[>') + ']]>'


def _actor_name(uploader, cfg):
    nm = _clean(uploader).strip()
    if nm:
        return nm
    strat = str((cfg or {}).get('nfo_empty_upper_strategy') or 'skip').lower()
    if strat == 'placeholder':
        return _clean((cfg or {}).get('nfo_empty_upper_placeholder') or '官方内容')
    if strat == 'default':
        return _clean((cfg or {}).get('nfo_empty_upper_default_name') or '哔哩哔哩')
    return ''


def _staff_info(info):
    staff = info.get('staff') or []
    names = []
    director = ''
    try:
        for x in staff:
            if not isinstance(x, dict):
                continue
            nm = _clean(x.get('name') or '').strip()
            ti = _clean(x.get('title') or '').strip()
            if nm:
                names.append(nm)
            if nm and not director and any(k in ti for k in ('导演', '監督', '监督', '总导演')):
                director = nm
    except Exception:
        pass
    return info.get('credits') or ', '.join(names), info.get('director') or director


def _actor_block(info, uploader, cfg):
    """生成 actor 块：优先联合投稿 staff（role/order/profile），否则 UP主。"""
    if not (cfg or {}).get('nfo_include_actor_info', True):
        return []
    lines = []
    staff = info.get('staff') if isinstance(info, dict) else None
    if isinstance(staff, list) and staff:
        idx = 0
        for st in staff:
            if not isinstance(st, dict):
                continue
            nm = _clean(st.get('name') or '').strip()
            if not nm:
                continue
            idx += 1
            title = _clean(st.get('title') or st.get('role') or '参与者').strip() or '参与者'
            lines.append('  <actor>')
            lines.append(f'    <name>{_x(nm)}</name>')
            lines.append(f'    <role>{_x(title)}</role>')
            face = st.get('face') or ''
            if face:
                lines.append(f'    <thumb>{_x(face)}</thumb>')
            mid = str(st.get('mid') or '')
            if mid.isdigit() and int(mid) > 0:
                lines.append(f'    <profile>https://space.bilibili.com/{mid}</profile>')
            lines.append(f'    <order>{idx}</order>')
            lines.append('  </actor>')
        if lines:
            return lines
    aname = _actor_name(uploader, cfg)
    if not aname:
        return []
    lines.append('  <actor>')
    lines.append(f'    <name>{_x(aname)}</name>')
    lines.append('    <role>UP主</role>')
    face = info.get('uploader_face') or info.get('uploader_thumb') or '' if isinstance(info, dict) else ''
    if face:
        lines.append(f'    <thumb>{_x(face)}</thumb>')
    uid = str(info.get('uploader_id') or '') if isinstance(info, dict) else ''
    if uid.isdigit() and int(uid) > 0:
        lines.append(f'    <profile>https://space.bilibili.com/{uid}</profile>')
    lines.append('    <order>1</order>')
    lines.append('  </actor>')
    return lines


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
    _studio = uploader or _clean(cfg.get('nfo_default_studio') or '')
    uploaded = info.get('upload_date') or ''
    duration = int(info.get('duration') or 0)
    desc = _clean(info.get('description'))[:2000]
    bvid = info.get('id') or ''
    if str(cfg.get('nfo_time_type') or 'favtime') == 'favtime':
        uploaded = info.get('fav_time') or uploaded
    view = info.get('view_count') or info.get('like_count') or 0
    cats = list(info.get('categories') or []) + list(info.get('tags') or [])
    include_genre = bool(cfg.get('nfo_include_genre', True))
    include_bili = bool(cfg.get('nfo_include_bilibili_info', True))
    include_actor = bool(cfg.get('nfo_include_actor_info', True))
    thumb = info.get('thumbnail') or ''
    lines = [
        '<?xml version="1.0" encoding="utf-8" standalone="yes"?>',
        '<movie>',
        f'  <title>{_x(title)}</title>',
        f'  <originaltitle>{_x(orig)}</originaltitle>',
        f'  <sorttitle>{_x(title)}</sorttitle>',
        f'  <studio>{_x(_studio)}</studio>',
        f'  <year>{_x(str(uploaded)[:4])}</year>',
        f'  <premiered>{_date(uploaded)}</premiered>',
        f'  <aired>{_date(uploaded)}</aired>',
        f'  <dateadded>{_x(uploaded)} 00:00:00</dateadded>',
        f'  <originaltitle>{_x(title)}</originaltitle>',
        f'  <runtime>{duration // 60}</runtime>',
        f'  <plot>{_cdata(desc)}</plot>',
        '  <outline/>',
        '  <lockdata>true</lockdata>',
        f'  <dateadded>{_date(uploaded)}</dateadded>',
        f'  <uniqueid type="bilibili" default="true">{_x(bvid)}</uniqueid>',
    ]
    _tagline = _clean(info.get('tagline') or '').strip()
    if _tagline:
        lines.append(f'  <tagline>{_x(_tagline)}</tagline>')
    try:
        _rs = info.get('rating_score')
        if _rs not in (None, '', 0):
            lines.append(f'  <userrating>{_x(_rs)}</userrating>')
    except Exception:
        pass
    _set = _clean(info.get('series') or info.get('collection') or '').strip()
    if _set:
        lines.append('  <set>')
        lines.append(f'    <name>{_x(_set)}</name>')
        lines.append('  </set>')
    _credits, _director = _staff_info(info)
    if _credits:
        lines.append(f'  <credits>{_x(_credits)}</credits>')
    if _director:
        lines.append(f'  <director>{_x(_director)}</director>')
    _country = _clean(cfg.get('nfo_default_country') or '')
    if _country:
        lines.append(f'  <country>{_x(_country)}</country>')
    _mpaa = _clean(cfg.get('nfo_default_mpaa') or '')
    if _mpaa:
        lines.append(f'  <mpaa>{_x(_mpaa)}</mpaa>')
    if thumb:
        lines.append(f'  <thumb>{_x(thumb)}</thumb>')
        lines.append(f'  <fanart>{_x(thumb)}</fanart>')
    if include_bili:
        for label, key in (('播放量', 'view_count'), ('点赞数', 'like_count'), ('投币数', 'coin_count'),
                           ('评论数', 'comment_count'), ('弹幕数', 'danmaku_count'),
                           ('收藏数', 'favorite_count'), ('分享数', 'repost_count')):
            try:
                val = info.get(key)
                if val:
                    lines.append(f'  <tag>{label}: {int(val)}</tag>')
            except Exception:
                pass
    if include_genre:
        for c in list(dict.fromkeys([_clean(x) for x in cats if _clean(x)]))[:10]:
            lines.append(f'  <genre>{_x(c)}</genre>')
    lines.extend(_actor_block(info, uploader, cfg))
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
    if str(cfg.get('nfo_time_type') or 'favtime') == 'favtime':
        uploaded = info.get('fav_time') or uploaded
    thumb = info.get('thumbnail') or ''
    lines = [
        '<?xml version="1.0" encoding="utf-8" standalone="yes"?>',
        '<episodedetails>',
        f'  <title>{_x(title)}</title>',
        f'  <season>{season}</season>',
        f'  <episode>{episode}</episode>',
        f'  <showtitle>{_x(uploader)}</showtitle>',
        f'  <studio>{_x(uploader)}</studio>',
        f'  <aired>{_date(uploaded)}</aired>',
        f'  <dateadded>{_x(uploaded)} 00:00:00</dateadded>',
        f'  <originaltitle>{_x(title)}</originaltitle>',
        f'  <runtime>{duration // 60}</runtime>',
        f'  <plot>{_cdata(desc)}</plot>',
        '  <outline/>',
        '  <lockdata>true</lockdata>',
    ]
    # 原版 uniqueid：合法BV且多P(pN)时用 BVID-pN 连字符格式
    import re as _re_bv
    _m_bv = _re_bv.match(r'^(BV[0-9A-Za-z]{10})_p(\d+)$', bvid)
    _uid = (_m_bv.group(1) + '-p' + _m_bv.group(2)) if _m_bv else bvid
    lines.append(f'  <uniqueid type="bilibili" default="true">{_x(_uid)}</uniqueid>')
    # country / genre / mpaa(默认PG) 对齐原版
    _country = _clean(str(cfg.get('nfo_default_country') or '中国'))
    lines.append(f'  <country>{_x(_country)}</country>')
    if cfg.get('nfo_include_genre', True):
        for _g in (info.get('tags') or [])[:10]:
            if _g:
                lines.append(f'  <genre>{_x(_clean(str(_g)))}</genre>')
    _mpaa_default = _clean(cfg.get('nfo_default_mpaa') or '') or 'PG'
    lines.append(f'  <mpaa>{_x(_mpaa_default)}</mpaa>')
    if thumb:
        lines.append(f'  <thumb>{_x(thumb)}</thumb>')
    _tagline = _clean(info.get('tagline') or '').strip()
    if _tagline:
        lines.append(f'  <tagline>{_x(_tagline)}</tagline>')
    try:
        _rs = info.get('rating_score')
        if _rs not in (None, '', 0):
            lines.append(f'  <userrating>{_x(_rs)}</userrating>')
    except Exception:
        pass
    if cfg.get('nfo_include_bilibili_info', True):
        for _label, _key in (('播放量', 'view_count'), ('点赞数', 'like_count'), ('投币数', 'coin_count')):
            try:
                _v = info.get(_key)
                if _v not in (None, '', 0):
                    lines.append(f'  <tag>{_label}: {int(_v)}</tag>')
            except Exception:
                pass
    _credits, _director = _staff_info(info)
    if _credits:
        lines.append(f'  <credits>{_x(_credits)}</credits>')
    if _director:
        lines.append(f'  <director>{_x(_director)}</director>')
    lines.extend(_actor_block(info, uploader, cfg))
    lines.append('</episodedetails>')
    return '\n'.join(lines) + '\n'


def tvshow_nfo(show_name, uploader, intro, uploaded, poster_url='', fanart_url='', cfg=None, uploader_face='', uploader_id='', rating='', view_count='', like_count='', total_seasons=None, total_episodes=None, bvid='', season_id='', media_id=''):
    """剧集总信息 tvshow.nfo"""
    cfg = cfg or {}
    lines = [
        '<?xml version="1.0" encoding="utf-8" standalone="yes"?>',
        '<tvshow>',
        f'  <title>{_x(_clean(show_name))}</title>',
        f'  <originaltitle>{_x(_clean(show_name))}</originaltitle>',
        f'  <showtitle>{_x(_clean(show_name))}</showtitle>',
        f'  <studio>{_x(_clean(uploader) or _clean(cfg.get("nfo_default_studio") or ""))}</studio>',
        f'  <year>{_x(str(uploaded)[:4])}</year>',
        f'  <premiered>{_date(uploaded)}</premiered>',
        f'  <aired>{_date(uploaded)}</aired>',
        f'  <dateadded>{_x(uploaded)} 00:00:00</dateadded>',
        f'  <plot>{_cdata(_clean(intro))}</plot>',
        '  <outline/>',
        '  <lockdata>true</lockdata>',
        f'  <status>{_x(cfg.get("nfo_default_tvshow_status") or "Continuing")}</status>',
    ]
    if bvid:
        lines.append(f'  <uniqueid type="bilibili" default="true">{_x(bvid)}</uniqueid>')
    if season_id:
        lines.append(f'  <uniqueid type="bilibili_season">{_x(season_id)}</uniqueid>')
    if media_id:
        lines.append(f'  <uniqueid type="bilibili_media">{_x(media_id)}</uniqueid>')
    _country = _clean(cfg.get('nfo_default_country') or '') or '中国'
    if _country:
        lines.append(f'  <country>{_x(_country)}</country>')
    _mpaa = _clean(cfg.get('nfo_default_mpaa') or '')
    if _mpaa:
        lines.append(f'  <mpaa>{_x(_mpaa)}</mpaa>')
    if total_seasons not in (None, '', 0):
        lines.append(f'  <totalseasons>{_x(total_seasons)}</totalseasons>')
    if total_episodes not in (None, '', 0):
        lines.append(f'  <totalepisodes>{_x(total_episodes)}</totalepisodes>')
    if rating not in (None, '', 0):
        lines.append(f'  <userrating>{_x(rating)}</userrating>')
    if cfg.get('nfo_include_bilibili_info', True):
        for _label, _v in (('播放量', view_count), ('点赞数', like_count)):
            if _v not in (None, '', 0):
                try:
                    lines.append(f'  <tag>{_label}: {int(_v)}</tag>')
                except Exception:
                    pass
    if poster_url:
        lines.append(f'  <thumb aspect="poster">{_x(poster_url)}</thumb>')
    if fanart_url:
        lines.append(f'  <fanart><thumb>{_x(fanart_url)}</thumb></fanart>')
    lines.extend(_actor_block({'uploader_face': uploader_face, 'uploader_id': uploader_id}, uploader, cfg))
    lines.append('</tvshow>')
    return '\n'.join(lines) + '\n'


def season_nfo(show_name, season, intro, uploaded, cfg=None, rating='', total_episodes=None, bvid='', season_id='', media_id=''):
    """季信息 season.nfo"""
    lines = [
        '<?xml version="1.0" encoding="utf-8" standalone="yes"?>',
        '<season>',
        f'  <title>{_x(_clean(show_name))} 第{season}季</title>',
        f'  <seasonnumber>{season}</seasonnumber>',
        f'  <showtitle>{_x(_clean(show_name))}</showtitle>',
        f'  <year>{_x(str(uploaded)[:4])}</year>',
        f'  <premiered>{_date(uploaded)}</premiered>',
        f'  <aired>{_date(uploaded)}</aired>',
        f'  <dateadded>{_x(uploaded)} 00:00:00</dateadded>',
        f'  <plot>{_cdata(_clean(intro))}</plot>',
        '  <outline/>',
        '  <lockdata>true</lockdata>',
    ]
    if rating not in (None, '', 0):
        lines.append(f'  <userrating>{_x(rating)}</userrating>')
    if total_episodes not in (None, '', 0):
        lines.append(f'  <totalepisodes>{_x(total_episodes)}</totalepisodes>')
    _mpaa = _clean((cfg or {}).get('nfo_default_mpaa') or '')
    if _mpaa:
        lines.append(f'  <mpaa>{_x(_mpaa)}</mpaa>')
    lines.append('</season>')
    return '\n'.join(lines) + '\n'


def should_use_series(src, infos, cfg=None):
    """对齐原版：NFO 剧集结构由视频自身上下文决定，不由源级开关一刀切。
    只有真正的番剧/合集/多P季/UGC合集/已有 Season 目录才用 series。
    """
    cfg = cfg or {}
    src_type = (src or {}).get('type')
    # 1) 番剧源：一定是剧集
    if src_type == 'bangumi':
        return True
    # 2) 合集源：按合集分季设置
    if src_type == 'collection':
        # 原版：合集 = collection_use_season_structure || collection_aggregate_enabled
        # （合集源不跟随 up_seasonal；默认 collection_use_season_structure=true）
        _cus = cfg.get('collection_use_season_structure')
        if _cus is None:
            _cus = True
        return bool(_cus or (src or {}).get('collection_aggregate_enabled'))
    # 3) 视频自身上下文：多P / UGC合集 / 已有 Season 目录 / season_number>1
    has_mp = any('_p' in str((i or {}).get('id') or '') for _jf, i in infos)
    has_ugc = any(isinstance((i or {}).get('ugc_season'), dict) and (i or {}).get('ugc_season', {}).get('id') for _jf, i in infos)
    has_season_dir = any(__import__('re').search(r'Season\s*\d+', str(jf)) for jf, _ in infos)
    has_season_num = any(
        isinstance((i or {}).get('season_number'), int) and (i or {}).get('season_number', 1) > 1
        for _jf, i in infos
    )
    if has_season_dir or has_season_num:
        return True
    if has_mp:
        _mpss = cfg.get('multi_page_use_season_structure')
        if _mpss is None:
            _mpss = True  # 原版默认 true
        if _mpss:
            return True
    if has_ugc and str(cfg.get('collection_folder_mode') or '') == 'up_seasonal':
        return True
    # 普通视频列表（含稍后再看/投稿单P）：即使源勾选 season_structure，也不做剧集
    return False


def write_series_nfos(series_root, src, infos, cfg=None):
    """为合集/番剧源写 tvshow.nfo + season.nfo + 每集 episode.nfo。
    季/集优先取 yt-dlp 的 season_number/episode_number，并按 *_use_season_structure 判断结构。
    """
    cfg = cfg or {}
    src_type = src.get('type')
    use_season = should_use_series(src, infos, cfg)
    entries = []
    for jf, info in infos:
        season = None
        try:
            _sm = re.search(r'Season\s*(\d+)', str(jf.parent))
            if _sm:
                season = int(_sm.group(1))
        except Exception:
            season = None
        if season is None:
            try:
                season = int(info.get('season_number') or 1)
            except Exception:
                season = 1
        ep = None
        try:
            _em = re.search(r'S\d+E(\d+)', str(jf.name))
            if _em:
                ep = int(_em.group(1))
        except Exception:
            ep = None
        if ep is None:
            ep = info.get('episode_number')
        if ep in (None, ''):
            ep = info.get('playlist_index')
        try:
            ep = int(ep)
        except Exception:
            ep = 0
        entries.append([jf, info, season, ep])
    entries.sort(key=lambda t: (t[2], t[3] or 0))
    # 缺失集号按季内顺序补齐
    _seen = {}
    for t in entries:
        if not t[3]:
            _seen[t[2]] = _seen.get(t[2], 0) + 1
            t[3] = _seen[t[2]]
        else:
            _seen[t[2]] = max(_seen.get(t[2], 0), t[3])

    first = infos[0][1] if infos else {}
    show_name = first.get('series') or src.get('name') or '合集'
    uploader = first.get('uploader') or first.get('channel') or ''
    intro = first.get('description') or ''
    uploaded = first.get('upload_date') or ''
    poster = first.get('thumbnail') or ''
    fanart = ''

    if use_season and entries:
        try:
            import os as _os
            # 视频在 合集根/Season NN/ 时，tvshow.nfo 应在 合集根（parent.parent）；
            # 视频直接在 合集根/ 时（无Season子目录），tvshow.nfo 就在 合集根（parent）。
            _parents = []
            for e in entries:
                pp = e[0].parent
                if re.search(r'Season\s*\d+', str(pp)):
                    pp = pp.parent
                _parents.append(str(pp))
            show_root = Path(_os.path.commonpath(_parents))
        except Exception:
            show_root = series_root
    else:
        show_root = series_root
    seasons = {}
    for jf, info, season, ep in entries:
        seasons.setdefault(season, []).append((jf, info, ep))
    show_root.mkdir(parents=True, exist_ok=True)
    (show_root / 'tvshow.nfo').write_text(
        tvshow_nfo(show_name, uploader, intro, uploaded, poster, fanart, cfg, first.get('uploader_face') or '', str(first.get('uploader_id') or ''), first.get('rating_score') or '', first.get('view_count') or '', first.get('like_count') or '', total_seasons=len(seasons), total_episodes=len(entries), bvid=str(first.get('id') or ''), season_id=str(first.get('season_id') or ''), media_id=str(first.get('media_id') or '')), encoding='utf-8')
    for season, eps in sorted(seasons.items()):
        sdir = eps[0][0].parent if use_season else series_root
        sdir.mkdir(parents=True, exist_ok=True)
        _srate = ''
        for _jfs, _infs, _e in eps:
            if _infs.get('rating_score') not in (None, '', 0):
                _srate = _infs.get('rating_score')
                break
        # 原版：season.nfo 只在 Season 文件夹结构下生成；平铺模式只有 tvshow.nfo + 每集 nfo
        if use_season:
            (sdir / 'season.nfo').write_text(
                season_nfo(show_name, season, intro, uploaded, cfg, _srate, total_episodes=len(eps)), encoding='utf-8')
        for jf, info, ep in sorted(eps, key=lambda x: x[2]):
            ep_path = Path(str(jf).replace('.info.json', '.nfo'))
            ep_path.write_text(episode_nfo(info, season, ep, cfg), encoding='utf-8')
