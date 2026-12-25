/** 通过 B站 API 解析视频源名称（对齐 bili-sync-up 的添加源自动填充名称） */
import { directTlsRequest } from './socks_http';

async function biliApi(path: string, cookie = ''): Promise<any> {
  const hdrs: Record<string, string> = { Referer: 'https://www.bilibili.com/', Origin: 'https://www.bilibili.com' };
  if (cookie) hdrs['Cookie'] = cookie;
  const res = await directTlsRequest('api.bilibili.com', path, 'GET', hdrs, undefined, 15000);
  if (res.status !== 200) throw new Error(`B站接口 HTTP ${res.status}`);
  let j: any;
  try {
    j = JSON.parse(res.body);
  } catch {
    throw new Error('B站接口返回非JSON');
  }
  if (j.code !== 0) throw new Error(j.message || `B站接口错误 ${j.code}`);
  return j;
}

/** 根据类型 + ID/链接 解析源名称 */
export async function resolveSourceName(type: string, rawId: string, cookie = ''): Promise<string> {
  const id = (rawId || '').trim();
  if (type === 'watch_later') return '稍后再看';

  if (type === 'submission') {
    const m = /space\.bilibili\.com\/(\d+)/.exec(id) || /^(\d+)$/.exec(id);
    if (!m) throw new Error('请输入UP主 mid 或空间链接（space.bilibili.com/xxx）');
    const j = await biliApi(`/x/web-interface/card?mid=${m[1]}`, cookie);
    const name = j?.data?.card?.name;
    if (!name) throw new Error('未获取到UP主名称');
    return name;
  }

  if (type === 'favorite') {
    const m = /[?&](?:fid|media_id)=(\d+)/.exec(id) || /favlist\/(\d+)/.exec(id) || /^(\d+)$/.exec(id);
    if (!m) throw new Error('请输入收藏夹 media_id 或收藏夹链接');
    const j = await biliApi(`/x/v3/fav/folder/info?media_id=${m[1]}`, cookie);
    const title = j?.data?.title;
    if (!title) throw new Error('未获取到收藏夹名称');
    return title;
  }

  if (type === 'bangumi') {
    const m = /(?:ss|season_id=)(\d+)/i.exec(id) || /^(\d+)$/.exec(id);
    if (!m) throw new Error('请输入番剧 ss 号或番剧链接');
    const j = await biliApi(`/pgc/view/web/season?season_id=${m[1]}`, cookie);
    const title = j?.result?.title || j?.data?.title;
    if (!title) throw new Error('未获取到番剧名称');
    return title;
  }

  if (type === 'manga') {
    const m = /mc(\d+)/i.exec(id) || /^(\d+)$/.exec(id);
    if (!m) throw new Error('请输入 mc 号、漫画链接或数字 comic_id');
    throw new Error('漫画名称无法自动获取，请手动填写名称');
  }
  if (type === 'pugv') {
    const m = /ss(\d+)/i.exec(id) || /[?&]season_id=(\d+)/.exec(id) || /^(\d+)$/.exec(id);
    if (!m) throw new Error('请输入课程 season_id 或课程链接');
    throw new Error('课程名称无法自动获取，请手动填写名称');
  }
  if (type === 'collection') {
    // 合集链接通常含 mid 和 sid：space.bilibili.com/<mid>/channel/collectiondetail?sid=xxx
    const midM = /space\.bilibili\.com\/(\d+)/.exec(id) || /^(\d+)/.exec(id);
    const sidM = /[?&]sid=(\d+)/.exec(id) || /\/lists\/(\d+)/.exec(id) || /season_id=(\d+)/.exec(id);
    if (!midM || !sidM) throw new Error('合集请填带 mid 和 sid 的链接（如 space.bilibili.com/xxx/channel/collectiondetail?sid=xxx）');
    const j = await biliApi(`/x/polymer/web-space/seasons_series_list?mid=${midM[1]}&page_num=1&page_size=100`, cookie);
    const lists = j?.data?.items_lists?.seasons_list || j?.data?.items_lists?.series_list || [];
    const found = lists.find((s: any) => String(s?.meta?.season_id) === sidM[1] || String(s?.meta?.series_id) === sidM[1]);
    if (found?.meta?.name) return found.meta.name;
    throw new Error('未找到该合集，请手动填写名称');
  }

  if (type === 'youtube') {
    try {
      const res = await directTlsRequest('www.youtube.com', `/oembed?url=${encodeURIComponent(id)}&format=json`, 'GET', { Accept: 'application/json' }, undefined, 15000);
      const j = JSON.parse(res.body);
      if (j?.title) return j.title;
    } catch {
      /* ignore */
    }
    throw new Error('未能解析YouTube名称，请手动填写');
  }

  throw new Error('该类型不支持自动获取名称，请手动填写');
}

/** 获取 B站视频分P列表（详情页用） */
export async function getBiliVideoPages(bvid: string, cookie = ''): Promise<any> {
  const m = /BV[0-9A-Za-z]{10}/.exec(bvid || '');
  if (!m) throw new Error('无效的 BV 号');
  const j = await biliApi(`/x/web-interface/view?bvid=${m[0]}`, cookie);
  const d = j?.data || {};
  return {
    bvid: d.bvid || m[0],
    title: d.title || '',
    duration: d.duration || 0,
    desc: String(d.desc || '').slice(0, 300),
    pages: (d.pages || []).map((p: any) => ({ cid: p.cid, page: p.page, part: p.part || '', duration: p.duration || 0 })),
  };
}

// ===== WBI 签名（B站搜索接口） =====
const MIXIN_TAB = [46,47,18,2,53,8,23,32,15,50,10,31,58,3,45,35,27,43,5,49,33,9,42,19,29,28,14,39,12,38,41,13,37,48,7,16,24,55,40,61,26,17,0,1,60,51,30,4,22,25,54,21,56,59,6,63,57,62,11,36,20,34,44,52];
function md5Hex(input: string): string {
  const bytes = new TextEncoder().encode(input);
  const len = bytes.length;
  const withPad = new Uint8Array((((len + 8) >> 6) + 1) << 6);
  withPad.set(bytes);
  withPad[len] = 0x80;
  const dv = new DataView(withPad.buffer);
  const bitLen = len * 8;
  dv.setUint32(withPad.length - 8, bitLen >>> 0, true);
  dv.setUint32(withPad.length - 4, Math.floor(bitLen / 0x100000000), true);
  let a0 = 0x67452301, b0 = 0xefcdab89, c0 = 0x98badcfe, d0 = 0x10325476;
  const S = [7,12,17,22,7,12,17,22,7,12,17,22,7,12,17,22,5,9,14,20,5,9,14,20,5,9,14,20,5,9,14,20,4,11,16,23,4,11,16,23,4,11,16,23,4,11,16,23,6,10,15,21,6,10,15,21,6,10,15,21,6,10,15,21];
  const K: number[] = [];
  for (let i = 0; i < 64; i++) K.push(Math.floor(Math.abs(Math.sin(i + 1)) * 4294967296) >>> 0);
  const M = new Uint32Array(16);
  const rol = (x: number, n: number) => ((x << n) | (x >>> (32 - n))) >>> 0;
  for (let off = 0; off < withPad.length; off += 64) {
    for (let i = 0; i < 16; i++) M[i] = dv.getUint32(off + i * 4, true);
    let A = a0, B = b0, C = c0, D = d0;
    for (let i = 0; i < 64; i++) {
      let F: number, g: number;
      if (i < 16) { F = (B & C) | (~B & D); g = i; }
      else if (i < 32) { F = (D & B) | (~D & C); g = (5 * i + 1) % 16; }
      else if (i < 48) { F = B ^ C ^ D; g = (3 * i + 5) % 16; }
      else { F = C ^ (B | ~D); g = (7 * i) % 16; }
      const tmp = D; D = C; C = B;
      const F2 = (F + A + K[i] + M[g]) >>> 0;
      B = (B + rol(F2, S[i])) >>> 0;
      A = tmp;
    }
    a0 = (a0 + A) >>> 0; b0 = (b0 + B) >>> 0; c0 = (c0 + C) >>> 0; d0 = (d0 + D) >>> 0;
  }
  const out = new Uint8Array(16);
  const odv = new DataView(out.buffer);
  odv.setUint32(0, a0, true); odv.setUint32(4, b0, true); odv.setUint32(8, c0, true); odv.setUint32(12, d0, true);
  return Array.from(out).map(b => b.toString(16).padStart(2, '0')).join('');
}
function wbiKeysFromUrl(u: string): string { return (u || '').split('/').pop()!.split('.')[0] || ''; }
function encWbi(params: Record<string, string | number>, imgKey: string, subKey: string): string {
  const mixin = MIXIN_TAB.map(i => (imgKey + subKey)[i] || '').join('').slice(0, 32);
  const p: Record<string, string | number> = { ...params, wts: Math.floor(Date.now() / 1000) };
  const query = Object.keys(p).sort().map(k => encodeURIComponent(k) + '=' + encodeURIComponent(String(p[k]).replace(/[!'()*]/g, ''))).join('&');
  return query + '&w_rid=' + md5Hex(query + mixin);
}

/** B站搜索（分页）：对齐原版 bili-sync-up：旧接口 → WBI 接口 → all/v2 兜底 */
export async function searchBiliPage(type: string, keyword: string, cookie = '', page = 1, page_size = 20): Promise<{ list: any[]; total: number; numPages: number }> {
  const st = type === 'bangumi' ? 'media_bangumi' : type === 'video' ? 'video' : 'bili_user';
  let data: any = null;
  // 1) 旧接口（不带 WBI）
  try {
    const qs = new URLSearchParams({
      keyword, search_type: st, page: String(page), page_size: String(page_size),
      order: 'totalrank', duration: '0', tids: '0',
    }).toString();
    const j = await biliApi('/x/web-interface/search/type?' + qs, cookie);
    if (j && j.code === 0 && j.data && Array.isArray(j.data.result) && j.data.result.length) data = j.data;
  } catch {}
  // 2) WBI 签名接口
  if (!data) {
    try {
      const nav = await biliApi('/x/web-interface/nav', cookie);
      const imgKey = wbiKeysFromUrl(nav?.data?.wbi_img?.img_url || '');
      const subKey = wbiKeysFromUrl(nav?.data?.wbi_img?.sub_url || '');
      if (imgKey && subKey) {
        const qs = encWbi({
          category_id: '', search_type: st, ad_resource: '5646', __refresh__: 'true', _extra: '', context: '',
          page, page_size, order: '', pubtime_begin_s: '0', pubtime_end_s: '0', duration: '',
          from_source: '', from_spmid: '333.337', platform: 'pc', highlight: '1', single_column: '0',
          keyword, source_tag: '3', gaia_vtoken: '', order_sort: '0', user_type: '0', dynamic_offset: '0',
          web_location: '1430654',
        }, imgKey, subKey);
        const j = await biliApi('/x/web-interface/wbi/search/type?' + qs, cookie);
        if (j && j.code === 0 && j.data && Array.isArray(j.data.result) && j.data.result.length) data = j.data;
      }
    } catch {}
  }
  // 3) all/v2 兜底
  if (!data) {
    try {
      const j = await biliApi(`/x/web-interface/search/all/v2?keyword=${encodeURIComponent(keyword)}&page=${page}&page_size=${page_size}`, cookie);
      if (j && j.code === 0 && j.data) {
        const groups = Array.isArray(j.data.result) ? j.data.result : [];
        const arr: any[] = [];
        for (const g of groups) {
          if (!g || !Array.isArray(g.data)) continue;
          if (st === 'media_bangumi') {
            if (g.result_type === 'media_bangumi' || g.result_type === 'media_ft') arr.push(...g.data);
          } else if (g.result_type === st) arr.push(...g.data);
        }
        const pi = (j.data.pageinfo || {})[st] || {};
        data = { result: arr, numResults: pi.numResults || pi.total || 0, numPages: pi.pages || j.data.numPages || 0 };
      }
    } catch {}
  }
  const raw = (data && Array.isArray(data.result)) ? data.result : [];
  const total = Number((data && (data.numResults ?? data.num_results)) || 0);
  let numPages = Number((data && (data.numPages ?? data.num_pages)) || 0);
  if (!numPages) numPages = total > 0 ? Math.ceil(total / page_size) : 1;
  if (type === 'bangumi') {
    return {
      list: raw.map((x: any) => ({ kind: 'bangumi', ssid: x.season_id || x.media_id, name: String(x.title || '').replace(/<[^>]+>/g, ''), cover: x.cover || '', eps: x.ep_size || 0, desc: String(x.desc || '').slice(0, 120) })),
      total, numPages,
    };
  }
  if (type === 'video') {
    return {
      list: raw.map((x: any) => ({ kind: 'video', bvid: x.bvid, mid: x.mid, title: String(x.title || '').replace(/<[^>]+>/g, ''), author: x.author, cover: x.pic, play: x.play })),
      total, numPages,
    };
  }
  return {
    list: raw.map((x: any) => ({ kind: 'user', mid: x.mid, name: x.uname || '', face: x.upic || '', fans: x.fans || 0, videos: x.videos || 0, sign: String(x.usign || '').slice(0, 80) })),
    total, numPages,
  };
}

export async function searchBili(type: string, keyword: string, cookie = ''): Promise<any[]> {
  const r = await searchBiliPage(type, keyword, cookie, 1, 20);
  return r.list;
}

/** 获取 buvid3/buvid4（B站风控 Cookie） */
export async function getBuvid(): Promise<{ buvid3: string; buvid4: string }> {
  const j = await biliApi('/x/frontend/finger/spi');
  return { buvid3: j?.data?.b_3 || '', buvid4: j?.data?.b_4 || '' };
}

/** 调试用：查看 B站番剧搜索原始返回 */
export async function searchBiliRaw(type: string, keyword: string, cookie = ''): Promise<any> {
  const nav = await biliApi('/x/web-interface/nav', cookie);
  const imgKey = wbiKeysFromUrl(nav?.data?.wbi_img?.img_url || '');
  const subKey = wbiKeysFromUrl(nav?.data?.wbi_img?.sub_url || '');
  const st = type === 'bangumi' ? 'media_bangumi' : 'bili_user';
  const params: Record<string, string | number> = { search_type: st, keyword, page: 1, page_size: 20, platform: 'pc' };
  const qs = encWbi(params, imgKey, subKey);
  const j = await biliApi('/x/web-interface/search/type?' + qs, cookie);
  const j2 = await biliApi('/x/web-interface/search/all/v2?' + encWbi({ keyword, page: 1 }, imgKey, subKey), cookie);
  return {
    code: j?.code, message: j?.message, dataKeys: Object.keys(j?.data || {}),
    resultLen: Array.isArray(j?.data?.result) ? j.data.result.length : -1,
    allCode: j2?.code, allTypes: (j2?.data?.result || []).map((x: any) => x?.result_type),
    groups: (j2?.data?.result || []).map((x: any) => ({ t: x?.result_type, len: Array.isArray(x?.data) ? x.data.length : -1, keys: x && x.data && x.data[0] ? Object.keys(x.data[0]).slice(0, 8) : [] })),
    paged: !!nav?.data?.wbi_img,
  };
}

async function resolveUid(cookie: string, uid?: string): Promise<string> {
  if (uid) return String(uid);
  try { const nav = await biliApi('/x/web-interface/nav', cookie); return nav?.data?.mid ? String(nav.data.mid) : ''; } catch { return ''; }
}
/** 获取用户的收藏夹（创建 + 关注） */
export async function getUserFavorites(cookie: string, uid = ''): Promise<any[]> {
  uid = await resolveUid(cookie, uid);
  const out: any[] = []; const seen = new Set<string>();
  const push = (id: any, name: string, count: any, cover = '', upName = '', desc = '', ctime = 0) => {
    const k = String(id || ''); if (!k || seen.has(k)) return; seen.add(k);
    out.push({ kind: 'favorite', id: k, name: name || '', count: Number(count || 0), cover: cover || '', up_name: upName || '', desc: desc || '', ctime: Number(ctime || 0) });
  };
  if (!uid) return out;
  try {
    const j = await biliApi(`/x/v3/fav/folder/created/list-all?up_mid=${encodeURIComponent(uid)}`, cookie);
    for (const f of (j?.data?.list || [])) push(f.id || f.fid, f.title || '', f.media_count, f.cover || '', '我的收藏夹', f.intro || f.desc || '', f.ctime || 0);
  } catch {}
  try {
    const j = await biliApi(`/x/v3/fav/folder/collected/list?up_mid=${encodeURIComponent(uid)}&pn=1&ps=50&platform=web`, cookie);
    for (const f of (j?.data?.list || [])) {
      if (Number(f.type) === 11) push(f.id || f.fid, f.title || '', f.media_count, f.cover || '', f.upper?.name || '', f.intro || f.desc || '', f.ctime || 0);
    }
  } catch {}
  return out;
}
/** 获取用户的合集/系列（创建 + 关注）——对齐原版：
 *  seasons_series_list 带 web_location=333.1387，page_size 从 30 降级到 20/10（B站对 30 会返回 -400），
 *  并循环取完所有分页。 */
export async function getUserCollections(cookie: string, uid = ''): Promise<any[]> {
  uid = await resolveUid(cookie, uid);
  const out: any[] = []; const seen = new Set<string>();
  const push = (id: any, name: string, cover: string, count: any, upName: string, collType: string, midVal: string, desc = '', ctime = 0) => {
    const k = collType + ':' + String(id || ''); if (!k || seen.has(k)) return; seen.add(k);
    out.push({ kind: 'collection', id: String(id), mid: String(midVal || ''), name: name || '', cover: cover || '', count: Number(count || 0), up_name: upName || '', collType, desc: desc || '', ctime: Number(ctime || 0) });
  };
  if (!uid) return out;
  const fetchAll = async (pageSize: number): Promise<boolean> => {
    let got = false;
    for (let page = 1; page <= 20; page++) {
      let j: any;
      try {
        j = await biliApi(`/x/polymer/web-space/seasons_series_list?mid=${encodeURIComponent(uid)}&page_num=${page}&page_size=${pageSize}&web_location=333.1387`, cookie);
      } catch { return got; }
      if (j?.code !== 0) return got;
      const d = j?.data || {};
      const il = d?.items_lists || {};
      const sl = Array.isArray(il.seasons_list) ? il.seasons_list : [];
      const yl = Array.isArray(il.series_list) ? il.series_list : [];
      for (const s of sl) { const m = s.meta || s; push(m.season_id || m.id, m.name || m.title || '', m.cover || m.square_cover || '', m.total || m.media_count, '', 'season', uid); got = true; }
      for (const s of yl) { const m = s.meta || s; push(m.series_id || m.id, m.name || m.title || '', m.cover || m.square_cover || '', m.total || m.media_count, '', 'series', uid); got = true; }
      const pg = d.page || {};
      const total = Number(pg.total || 0);
      if (!sl.length && !yl.length) break;
      if (total && page * pageSize >= total) break;
    }
    return got;
  };
  // 原版：30 失败降级 20 再降级 10
  let ok = await fetchAll(30);
  if (!ok) ok = await fetchAll(20);
  if (!ok) await fetchAll(10);
  // 收藏/订阅的合集（type=21）
  try {
    const j = await biliApi(`/x/v3/fav/folder/collected/list?up_mid=${encodeURIComponent(uid)}&pn=1&ps=50&platform=web`, cookie);
    for (const f of (j?.data?.list || [])) {
      if (Number(f.type) === 21) {
        const upMid = String(f.upper?.mid || '');
        push(f.id, f.title || '', f.cover || '', f.media_count, f.upper?.name || '', 'season', upMid);
      }
    }
  } catch {}
  return out.filter((x: any) => x.mid);
}

/** 获取 UP主 投稿视频列表（空间搜索，WBI 签名 + 旧接口兜底）—— 分页版，返回 { list, total } */
export async function getUserVideosPage(mid: string, cookie = '', page = 1, page_size = 20, keyword = ''): Promise<{ list: any[]; total: number }> {
  if (!mid) throw new Error('缺少 mid');
  const nav = await biliApi('/x/web-interface/nav', cookie);
  const imgKey = wbiKeysFromUrl(nav?.data?.wbi_img?.img_url || '');
  const subKey = wbiKeysFromUrl(nav?.data?.wbi_img?.sub_url || '');
  let j: any = null;
  if (imgKey && subKey) {
    try {
      const qs = encWbi({ mid, pn: page, ps: page_size, order: 'pubdate', tid: 0, keyword, platform: 'web', web_location: '1550101' }, imgKey, subKey);
      j = await biliApi('/x/space/wbi/arc/search?' + qs, cookie);
    } catch { j = null; }
  }
  if ((!j || !(j?.data?.list?.vlist || []).length) && !keyword) {
    try {
      const j2 = await biliApi(`/x/space/arc/search?mid=${encodeURIComponent(mid)}&pn=${page}&ps=${page_size}&order=pubdate`, cookie);
      if ((j2?.data?.list?.vlist || []).length) j = j2;
    } catch {}
  }
  if (!j) throw new Error('获取投稿视频失败（B站接口可能要求登录或风控）');
  const vlist = j?.data?.list?.vlist || [];
  const total = Number(j?.data?.page?.count || 0);
  return {
    list: vlist.map((v: any) => ({
      bvid: v.bvid || '', title: v.title || '', cover: v.pic || '',
      description: v.description || '', created: v.created || 0, pubdate: v.created || 0,
      length: v.length || '', play: v.play || 0, danmaku: v.video_review || 0,
    })),
    total,
  };
}

export async function getUserVideos(mid: string, cookie = '', keyword = ''): Promise<any[]> {
  const r = await getUserVideosPage(mid, cookie, 1, 30, keyword);
  return r.list;
}

/** 获取番剧各季度列表（用于 selected_seasons 选择） */
export async function getBangumiSeasons(ssid: string, cookie = ''): Promise<any[]> {
  const m = /(ss)?\s*(\d+)/i.exec(String(ssid || '').trim());
  if (!m) throw new Error('无效的番剧 ss 号');
  const sid = m[2];
  const j = await biliApi(`/pgc/view/web/season?season_id=${sid}`, cookie);
  const d = j?.result || j?.data || {};
  const arr = Array.isArray(d.seasons) ? d.seasons : [];
  const out: any[] = arr.map((x: any) => ({ ssid: 'ss' + String(x.season_id || x.id || ''), title: x.season_title || x.title || '', cover: x.cover || '' }));
  const cur = { ssid: 'ss' + String(d.season_id || sid), title: d.title || '', cover: d.cover || '' };
  if (!out.length) return [cur];
  if (!out.some((x: any) => x.ssid === cur.ssid)) out.unshift(cur);
  return out;
}

/** 校验收藏夹（是否存在/公开），返回 { valid, fid, title, count } */
export async function validateFavorite(fid: string, cookie = ''): Promise<any> {
  const raw = String(fid || '').trim();
  const m = /[?&](?:fid|media_id)=(\d+)/.exec(raw) || /favlist\/(\d+)/.exec(raw) || /^(\d+)$/.exec(raw);
  if (!m) throw new Error('请输入收藏夹 media_id 或收藏夹链接');
  const j = await biliApi(`/x/v3/fav/folder/info?media_id=${m[1]}`, cookie);
  const d = j?.data || {};
  if (!d.title) throw new Error('收藏夹不存在或不公开');
  return { valid: true, fid: String(d.id ?? d.fid ?? m[1]), title: d.title || '', count: Number(d.media_count || 0) };
}

/** 关注的 UP 主列表 */
export async function getUserFollowings(cookie: string, uid = ''): Promise<any[]> {
  const u = await resolveUid(cookie, uid);
  if (!u) return [];
  const out: any[] = [];
  for (let pn = 1; pn <= 5; pn++) {
    const j = await biliApi(`/x/relation/followings?vmid=${encodeURIComponent(u)}&pn=${pn}&ps=50`, cookie);
    const list = j?.data?.list || [];
    if (!list.length) break;
    for (const x of list) out.push({ mid: String(x.mid || ''), name: x.uname || '', face: x.face || '', sign: x.sign || '',
      official_verify: x.official_verify ? { type: Number(x.official_verify.type ?? -1), desc: x.official_verify.desc || '' } : null,
      follower: x.follower ?? null });
    if (list.length < 50) break;
  }
  return out;
}

/** UP主课程列表（pugv） */
export async function getPugvUpCourses(mid: string, cookie = ''): Promise<any[]> {
  const m = String(mid || '').trim();
  if (!/^\d+$/.test(m)) throw new Error('UP主ID必须是纯数字');
  const out: any[] = [];
  for (let pn = 1; pn <= 5; pn++) {
    const j = await biliApi(`/pugv/app/web/season/page?mid=${m}&pn=${pn}&ps=30`, cookie);
    const items = j?.data?.items || [];
    if (!items.length) break;
    for (const it of items) {
      out.push({ season_id: String(it.season_id || ''), title: it.title || '', cover: it.cover || '',
                 episode_count: it.episode_count || 0, subtitle: it.subtitle || '' });
    }
    if (items.length < 30) break;
  }
  return out;
}
