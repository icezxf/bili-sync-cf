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
export async function resolveSourceName(type: string, rawId: string): Promise<string> {
  const id = (rawId || '').trim();
  if (type === 'watch_later') return '稍后再看';

  if (type === 'submission') {
    const m = /space\.bilibili\.com\/(\d+)/.exec(id) || /^(\d+)$/.exec(id);
    if (!m) throw new Error('请输入UP主 mid 或空间链接（space.bilibili.com/xxx）');
    const j = await biliApi(`/x/web-interface/card?mid=${m[1]}`);
    const name = j?.data?.card?.name;
    if (!name) throw new Error('未获取到UP主名称');
    return name;
  }

  if (type === 'favorite') {
    const m = /[?&](?:fid|media_id)=(\d+)/.exec(id) || /favlist\/(\d+)/.exec(id) || /^(\d+)$/.exec(id);
    if (!m) throw new Error('请输入收藏夹 media_id 或收藏夹链接');
    const j = await biliApi(`/x/v3/fav/folder/info?media_id=${m[1]}`);
    const title = j?.data?.title;
    if (!title) throw new Error('未获取到收藏夹名称');
    return title;
  }

  if (type === 'bangumi') {
    const m = /(?:ss|season_id=)(\d+)/i.exec(id) || /^(\d+)$/.exec(id);
    if (!m) throw new Error('请输入番剧 ss 号或番剧链接');
    const j = await biliApi(`/pgc/view/web/season?season_id=${m[1]}`);
    const title = j?.result?.title || j?.data?.title;
    if (!title) throw new Error('未获取到番剧名称');
    return title;
  }

  if (type === 'collection') {
    // 合集链接通常含 mid 和 sid：space.bilibili.com/<mid>/channel/collectiondetail?sid=xxx
    const midM = /space\.bilibili\.com\/(\d+)/.exec(id) || /^(\d+)/.exec(id);
    const sidM = /[?&]sid=(\d+)/.exec(id) || /\/lists\/(\d+)/.exec(id) || /season_id=(\d+)/.exec(id);
    if (!midM || !sidM) throw new Error('合集请填带 mid 和 sid 的链接（如 space.bilibili.com/xxx/channel/collectiondetail?sid=xxx）');
    const j = await biliApi(`/x/polymer/web-space/seasons_series_list?mid=${midM[1]}&page_num=1&page_size=100`);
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
