/**
 * B站扫码登录 - Cloudflare Worker 版
 * 调 passport.bilibili.com 的 qrcode/generate + qrcode/poll
 * 成功后从 Set-Cookie 提取 SESSDATA/bili_jct/buvid3/DedeUserID 等
 *
 * 关键：不用 fetch（Worker fetch 出口 IP 被 B站 412 风控），改用
 * cloudflare:sockets 的 TCP socket 直连 TLS（出口 IP 不同、不被拦）。
 */
import { directTlsRequest } from './socks_http';

const UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36';

interface BiliSession { qrcode_key: string; created_at: number }

interface BiliGetResult {
  status: number;
  text: string;
  setCookies: string[];
}

/** B站 GET 请求：优先直连 TLS socket；失败再回退 fetch */
async function biliGet(url: string, headers: Record<string, string> = {}): Promise<BiliGetResult> {
  const allHeaders: Record<string, string> = { 'User-Agent': UA, ...headers };
  const u = new URL(url);
  try {
    const res = await directTlsRequest(u.hostname, u.pathname + u.search, 'GET', allHeaders, undefined, 20000);
    const setCookies = res.headers.filter(([k]) => k === 'set-cookie').map(([, v]) => v);
    return { status: res.status, text: res.body, setCookies };
  } catch (e) {
    const resp = await fetch(url, { headers: allHeaders });
    const text = await resp.text();
    const hdrs = resp.headers as Headers & { getAll?: (n: string) => string[] };
    const raw = hdrs.getAll ? hdrs.getAll('set-cookie') : [hdrs.get('set-cookie') || ''];
    return { status: resp.status, text, setCookies: raw.filter((x) => !!x) };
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

/** 生成二维码 */
export async function biliQrGenerate(): Promise<{ token: string; qr_url: string; expires_in: number }> {
  const res = await biliGet(
    'https://passport.bilibili.com/x/passport-login/web/qrcode/generate',
    { Referer: 'https://www.bilibili.com/' },
  );
  let data: any;
  try {
    data = JSON.parse(res.text);
  } catch {
    throw new Error(`B站返回了非JSON响应 (HTTP ${res.status})，可能是IP被风控`);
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
    const res = await biliGet(
      `https://passport.bilibili.com/x/passport-login/web/qrcode/poll?qrcode_key=${encodeURIComponent(sess.qrcode_key)}`,
      { Referer: 'https://www.bilibili.com/' },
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
          dedeuserid_ck_md5: cookies['DedeUserID__ckMd5'] || cookies['DedeUserID_ckMd5'] || '',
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
