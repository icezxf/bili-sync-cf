/**
 * B站扫码登录 - Cloudflare Worker 版
 * 调 passport.bilibili.com 的 qrcode/generate + qrcode/poll
 * 成功后从 Set-Cookie 提取 SESSDATA/bili_jct/buvid3/DedeUserID 等
 *
 * 可选 SOCKS5 代理：Worker 机房 IP 被 B站 412 风控时，经代理出网。
 */
import { directTlsRequest, socks5HttpRequest, type SocksProxy } from './socks_http';

const UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36';

interface BiliSession { qrcode_key: string; created_at: number }

interface BiliGetResult {
  status: number;
  text: string;
  setCookies: string[];
}

/** 统一的 B站 GET 请求：有代理走 SOCKS5，无代理回退直连 fetch */
async function biliGet(
  url: string,
  proxy?: SocksProxy,
  headers: Record<string, string> = {},
): Promise<BiliGetResult> {
  const allHeaders: Record<string, string> = { 'User-Agent': UA, ...headers };
  // 优先走直连 TLS socket（Worker fetch 出口 IP 被 B站 412 风控；TCP socket 出口不被拦）
  try {
    const u = new URL(url);
    const res = await directTlsRequest(u.hostname, u.pathname + u.search, 'GET', allHeaders, undefined, 20000);
    const setCookies = res.headers.filter(([k]) => k === 'set-cookie').map(([, v]) => v);
    return { status: res.status, text: res.body, setCookies };
  } catch (e) {
    if (proxy && proxy.host) {
      const u = new URL(url);
      const res = await socks5HttpRequest(proxy, u.hostname, 'GET', u.pathname + u.search, allHeaders);
      const setCookies = res.headers.filter(([k]) => k === 'set-cookie').map(([, v]) => v);
      return { status: res.status, text: res.body, setCookies };
    }
    throw e;
  }
  const resp = await fetch(url, { headers: allHeaders });
  const text = await resp.text();
  const hdrs = resp.headers as Headers & { getAll?: (n: string) => string[] };
  const raw = hdrs.getAll ? hdrs.getAll('set-cookie') : [hdrs.get('set-cookie') || ''];
  return { status: resp.status, text, setCookies: raw.filter((x) => !!x) };
}

// 访客 Cookie 缓存（避免每次轮询都访问 B站主页）
let visitorCache: { cookie: string; at: number } = { cookie: '', at: 0 };

/** 访问 B站主页获取 buvid3 等访客 Cookie */
async function getVisitorCookie(proxy?: SocksProxy): Promise<string> {
  if (visitorCache.cookie && Date.now() - visitorCache.at < 10 * 60 * 1000) {
    return visitorCache.cookie;
  }
  try {
    const res = await biliGet('https://www.bilibili.com/', proxy, { Accept: 'text/html' });
    const cookies: string[] = [];
    for (const line of res.setCookies) {
      const kv = String(line).split(';')[0].trim();
      if (/^(buvid3|b_nut|buvid4|bili_ticket)=/.test(kv)) cookies.push(kv);
    }
    const cookie = cookies.join('; ');
    if (cookie) visitorCache = { cookie, at: Date.now() };
    return cookie;
  } catch {
    return '';
  }
}

/** 从 Set-Cookie 行数组解析 cookie（重名取第一个） */
function collectCookies(setCookies: string[]): Record<string, string> {
  const out: Record<string, string> = {};
  for (const line of setCookies) {
    const kv = String(line).split(';')[0].trim();
    const idx = kv.indexOf('=');
    if (idx > 0) {
      const k = kv.slice(0, idx).trim();
      const v = kv.slice(idx + 1).trim();
      if (!(k in out)) out[k] = v;
    }
  }
  return out;
}

/** 生成二维码（异步调 B站 API） */
export async function biliQrGenerate(proxy?: SocksProxy): Promise<{ token: string; qr_url: string; expires_in: number }> {
  const cookie = await getVisitorCookie(proxy);
  const res = await biliGet(
    'https://passport.bilibili.com/x/passport-login/web/qrcode/generate',
    proxy,
    { Referer: 'https://www.bilibili.com/', ...(cookie ? { Cookie: cookie } : {}) },
  );
  let data: any;
  try {
    data = JSON.parse(res.text);
  } catch {
    throw new Error(`B站返回了非JSON响应 (HTTP ${res.status})，可能是IP被风控，请配置 SOCKS5 代理`);
  }
  if (data?.code !== 0 || !data?.data?.qrcode_key) {
    throw new Error(`B站二维码生成失败: ${data?.code} ${data?.message}`);
  }
  const key = data.data.qrcode_key;
  const qr_url = data.data.url;
  const sess: BiliSession = { qrcode_key: key, created_at: Date.now() };
  const token = btoa(JSON.stringify(sess));
  return { token, qr_url, expires_in: 180 };
}

/** 轮询扫码状态 */
export async function biliQrPoll(
  token: string,
  proxy?: SocksProxy,
): Promise<{ status: string; message: string; credential?: Record<string, string> }> {
  let sess: BiliSession;
  try {
    sess = JSON.parse(atob(token));
  } catch {
    return { status: 'failed', message: '会话无效' };
  }
  if (Date.now() - sess.created_at > 180000) {
    return { status: 'expired', message: '二维码已过期' };
  }
  try {
    const cookie = await getVisitorCookie(proxy);
    const res = await biliGet(
      `https://passport.bilibili.com/x/passport-login/web/qrcode/poll?qrcode_key=${encodeURIComponent(sess.qrcode_key)}`,
      proxy,
      { Referer: 'https://www.bilibili.com/', ...(cookie ? { Cookie: cookie } : {}) },
    );
    let data: any;
    try {
      data = JSON.parse(res.text);
    } catch {
      return { status: 'waiting', message: `等待扫码（B站返回 HTTP ${res.status}）` };
    }
    const code = data?.data?.code;
    // code: 0 成功 / 86101 未扫码 / 86090 已扫码未确认 / 86038 已过期
    if (code === 0) {
      const cookies = collectCookies(res.setCookies);
      return {
        status: 'success',
        message: '登录成功',
        credential: {
          sessdata: cookies['SESSDATA'] || '',
          bili_jct: cookies['bili_jct'] || '',
          buvid3: cookies['buvid3'] || '',
          buvid4: cookies['buvid4'] || '',
          dedeuserid: cookies['DedeUserID'] || '',
          ac_time_value: data?.data?.ticket || cookies['ac_time_value'] || '',
        },
      };
    }
    if (code === 86038) return { status: 'expired', message: '二维码已过期' };
    if (code === 86090) return { status: 'scanned', message: '已扫码，请在手机上确认' };
    return { status: 'waiting', message: '请用 B站 App 扫码并在手机上确认' };
  } catch (e) {
    return { status: 'waiting', message: `等待扫码（${String(e).slice(0, 60)}）` };
  }
}
