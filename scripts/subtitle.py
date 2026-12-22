#!/usr/bin/env python3
"""B站字幕下载与 SRT 生成，1:1 移植自 bili-sync-up。

设计：不 import sync（避免循环依赖），由调用方注入依赖：
  - http_get_json(url) -> dict      带 Cookie 的 GET + JSON
  - http_get_text(url) -> str       带 Cookie 的 GET + 文本
  - wbi_signed_url(path, params)    WBI 签名 URL
  - cookie_str() -> str
"""
import re
import html
import math as _math


# ---------- 语言归一 ----------
def normalize_language(lang):
    """对齐 subtitle.rs normalize_language：trim/lower，剥离 ai- 前缀，别名归一。"""
    s = str(lang or '').strip().lower()
    if s.startswith('ai-'):
        s = s[3:]
    if s in ('zh', 'zh-cn', 'zh-hans', 'cmn-hans', 'zh cn'):
        return 'zh-cn'
    if s in ('en', 'en-us', 'en-gb'):
        return 'en'
    if s in ('ja', 'ja-jp', 'jp'):
        return 'ja'
    if s in ('ko', 'ko-kr', 'kr'):
        return 'ko'
    return s


def language_matches(actual, requested):
    return normalize_language(actual) == normalize_language(requested)


def subtitle_file_tag(language):
    """对齐 subtitle.rs subtitle_file_tag：归一后 zh-cn->zh-CN，其余清洗成BCP-47样式。"""
    norm = normalize_language(language)
    if norm == 'zh-cn':
        return 'zh-CN'
    cleaned = ''.join(c if (c.isascii() and (c.isalnum() or c == '-')) else '-' for c in norm)
    cleaned = cleaned.strip('-')
    return cleaned or 'und'


def is_ai_sub(lan, subtitle_url=''):
    """对齐 subtitle.rs is_ai_sub：lan 以 ai- 开头，或 URL 含 ai_subtitle。"""
    return str(lan or '').strip().lower().startswith('ai-') or 'ai_subtitle' in str(subtitle_url or '')


def parse_bilingual_pair(value):
    """对齐 utils/subtitle.rs parse_bilingual_language_pair：primary+secondary。"""
    s = str(value or '').strip()
    if '+' not in s:
        return None
    primary, secondary = s.split('+', 1)
    primary, secondary = primary.strip(), secondary.strip()
    if not primary or not secondary:
        return None
    return primary, secondary


# ---------- 字幕列表选择 ----------
def _normalized_url(url):
    s = str(url or '').strip()
    if s.startswith('//'):
        return 'https:' + s
    if s.lower().startswith(('http://', 'https://')):
        return s
    return None


def select_subtitles(subtitles_raw, download_ai=True, ai_language='zh-CN'):
    """对齐 SubTitlesInfo::into_downloadable_subtitles。

    subtitles_raw: [{lan, subtitle_url}, ...]（B站 data.subtitle.subtitles）
    返回: [(lan, url, is_ai), ...]，顺序=人工轨(接口序) + primary AI + secondary AI
    """
    selected = []
    seen = set()
    # 1) 所有人工轨（按接口顺序，去重键 manual:lang）
    for s in subtitles_raw:
        lan = s.get('lan') or ''
        url = _normalized_url(s.get('subtitle_url'))
        if not url:
            continue
        if is_ai_sub(lan, s.get('subtitle_url')):
            continue
        key = 'manual:' + normalize_language(lan)
        if key in seen:
            continue
        seen.add(key)
        selected.append((lan, url, False))
    # 2) AI 轨
    if download_ai:
        ai_tracks = []
        for s in subtitles_raw:
            lan = s.get('lan') or ''
            url = _normalized_url(s.get('subtitle_url'))
            if not url or not is_ai_sub(lan, s.get('subtitle_url')):
                continue
            ai_tracks.append((lan, url, s.get('subtitle_url')))
        requested = parse_bilingual_pair(ai_language)
        primary_lang = requested[0] if requested else (ai_language or 'zh-CN')

        def find_ai(lang):
            for lan, url, raw in ai_tracks:
                if language_matches(lan, lang):
                    return (lan, url, True)
            return None

        primary = find_ai(primary_lang) or find_ai('zh-CN')
        if primary:
            key = 'ai:' + normalize_language(primary[0])
            if key not in seen:
                seen.add(key)
                selected.append(primary)
        if requested:
            # 原版：secondary 归一语言 != primary 归一语言时才取 secondary 轨
            if normalize_language(requested[1]) != normalize_language(primary_lang):
                secondary = find_ai(requested[1])
                if secondary:
                    key = 'ai:' + normalize_language(secondary[0])
                    if key not in seen:
                        seen.add(key)
                        selected.append(secondary)
    return selected


# ---------- SRT 生成（json2srt） ----------
def _round_half_away(x):
    """Rust f64::round：half-away-from-zero。"""
    return int(_math.floor(x + 0.5)) if x >= 0 else int(_math.ceil(x - 0.5))


def _strip_inline_tags(text):
    """对齐 utils/subtitle.rs strip_inline_tags：只剥真正像标签的 <...>。"""
    out = []
    i = 0
    while i < len(text):
        if text[i] != '<':
            out.append(text[i]); i += 1; continue
        j = text.find('>', i + 1)
        if j < 0:
            out.append(text[i]); i += 1; continue
        body = text[i + 1:j]
        ok = (1 <= len(body) <= 128 and (body[0] == '/' or (body[0].isascii() and body[0].isalnum()))
              and '<' not in body
              and all((c.isascii() and (c.isalnum() or c in '/.:-_="\'#%,;')) for c in body))
        if ok:
            i = j + 1
        else:
            out.append(text[i]); i += 1
    return ''.join(out)


def _unescape_entities(text):
    """对齐 utils/subtitle.rs unescape_entities。"""
    named = {'amp': '&', 'lt': '<', 'gt': '>', 'quot': '"', 'apos': "'", '#39': "'", 'nbsp': '\u00a0'}

    def repl(m):
        ent = m.group(1)
        if ent in named:
            return named[ent]
        if ent.startswith('#x') or ent.startswith('#X'):
            try:
                return chr(int(ent[2:], 16))
            except Exception:
                return m.group(0)
        if ent.startswith('#'):
            try:
                return chr(int(ent[1:]))
            except Exception:
                return m.group(0)
        return m.group(0)

    return re.sub(r'&([^;]+);', repl, text)


def clean_cue_text(text):
    """对齐 utils/subtitle.rs clean_cue_text：剥标签→unescape→压空白→去重行。"""
    lines = []
    prev = None
    for raw_line in str(text or '').splitlines():
        line = _unescape_entities(_strip_inline_tags(raw_line))
        line = ' '.join(line.split())
        if not line or line == prev:
            continue
        prev = line
        lines.append(line)
    return '\n'.join(lines)


def body_to_cues(body):
    """对齐 SubTitleBody::to_cues。body 是字幕 JSON 的 body 数组。"""
    cues = []
    for item in body or []:
        try:
            start_ms = _round_half_away(float(item.get('from') or 0) * 1000.0)
            end_ms = _round_half_away(float(item.get('to') or 0) * 1000.0)
        except Exception:
            continue
        text = clean_cue_text(item.get('content'))
        if not text:
            continue
        end_ms = max(end_ms, start_ms)
        cues.append({'start_ms': start_ms, 'end_ms': end_ms, 'text': text})
    cues.sort(key=lambda c: c['start_ms'])  # Python sort 稳定
    return cues


def render_srt_timestamp(ms):
    """对齐 render_srt_timestamp：HH:MM:SS,mmm，小时可超2位。"""
    ms = max(0, int(ms))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f'{h:02d}:{m:02d}:{s:02d},{ms:03d}'


def render_srt(cues):
    """对齐 render_srt：1-based 序号。"""
    parts = []
    for i, c in enumerate(cues, 1):
        parts.append(f"{i}\n{render_srt_timestamp(c['start_ms'])} --> {render_srt_timestamp(c['end_ms'])}\n{c['text']}\n")
    return '\n'.join(parts)


# ---------- 双语合并 ----------
def _script_kind_of(ch):
    o = ord(ch)
    if 0x4E00 <= o <= 0x9FFF:
        return 'han'
    if 0x3040 <= o <= 0x30FF:
        return 'kana'
    if 0xAC00 <= o <= 0xD7AF:
        return 'hangul'
    if 0x0400 <= o <= 0x04FF:
        return 'cyrillic'
    if 0x0600 <= o <= 0x06FF:
        return 'arabic'
    if 0x0E00 <= o <= 0x0E7F:
        return 'thai'
    if ch.isascii() and ch.isalpha():
        return 'latin'
    return None


def _line_matches_language(line, lang):
    target = {'zh': 'han', 'zh-cn': 'han', 'ja': 'kana', 'ko': 'hangul', 'en': 'latin'}.get(normalize_language(lang))
    if not target:
        return False
    alnum = [c for c in line if c.isalnum()]
    if not alnum:
        return False
    cnt = sum(1 for c in alnum if _script_kind_of(c) == target)
    return cnt >= 2 and cnt * 2 >= len(alnum)


def _text_contains_language(text, lang):
    return any(_line_matches_language(line, lang) for line in str(text).splitlines())


def _overlap(a, b):
    return max(0, min(a['end_ms'], b['end_ms']) - max(a['start_ms'], b['start_ms']))


def merge_bilingual(primary_cues, secondary_cues, secondary_lang):
    """对齐 merge_bilingual_subtitles：secondary 在上，primary 在下。返回 SRT 文本或 None。"""
    if not primary_cues or not secondary_cues:
        return None
    # 已双语检测
    hits = sum(1 for c in primary_cues if _text_contains_language(c['text'], secondary_lang))
    if primary_cues and hits / len(primary_cues) >= 0.9:
        return None  # AlreadyBilingual，不重复生成
    merged = []
    for pc in primary_cues:
        best = None
        best_ov = 0
        for sc in secondary_cues:
            ov = _overlap(pc, sc)
            if ov > best_ov:
                best_ov, best = ov, sc
        text = pc['text']
        if best and best_ov > 0:
            ov_text = best['text']
            if ov_text and ov_text != text and not _text_contains_language(text, secondary_lang):
                text = ov_text + '\n' + text
        merged.append({'start_ms': pc['start_ms'], 'end_ms': pc['end_ms'], 'text': text})
    if not merged:
        return None
    return render_srt(merged)


def sidecar_path(base_path, language, is_ai):
    """对齐 subtitle_sidecar_path：base.with_extension('{tag}[.ai].srt')。"""
    from pathlib import Path
    tag = subtitle_file_tag(language)
    suffix = f'{tag}.ai' if (is_ai or str(language or '').strip().lower().startswith('ai-')) else tag
    p = Path(str(base_path))
    return p.with_suffix('.' + suffix + '.srt')


# ---------- 高层：获取并生成字幕 ----------
def fetch_subtitle_json(http_get_text, url):
    """下载单轨字幕 JSON，返回 body 数组；失败返回 None。"""
    try:
        import json as _json
        txt = http_get_text(url)
        data = _json.loads(txt)
        body = data.get('body')
        if not isinstance(body, list):
            return None
        return body
    except Exception:
        return None
