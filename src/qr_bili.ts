/**
 * B站扫码登录 - Cloudflare Worker 版
 * 调 passport.bilibili.com 的 qrcode/generate + qrcode/poll
 * 成功后从 Set-Cookie 提取 SESSDATA/bili_jct/buvid3/DedeUserID 等
 */

const UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36';

interface BiliSession { qrcode_key: string; created_at: number }

// 会话临时存储（Worker 无状态，用 token 传递 key，前端保存）
export function biliQrStart(): { token: string; qr_url: string; expires_in: number } {
  // 这里返回特殊 token：我们让前端保存 qrcode_key，poll 时传回来
  // 为了统一，token 就是 base64(qrcode_key)，但 generate 是异步的
  throw new Error('use biliQrStartAsync');
}

/** 生成二维码（异步调 B站 API） */
export async function biliQrGenerate(): Promise<{ token: string; qr_url: string; expires_in: number }> {
  const resp = await fetch('https://passport.bilibili.com/x/passport-login/web/qrcode/generate', {
    headers: { 'User-Agent': UA, 'Referer': 'https://www.bilibili.com/' },
  });
  const data = await resp.json() as any;
  if (data?.code !== 0 || !data?.data?.qrcode_key) {
    throw new Error(`B站二维码生成失败: ${data?.code} ${data?.message}`);
  }
  const key = data.data.qrcode_key;
  const qr_url = data.data.url; // B站直接返回二维码 URL
  // token 用 base64 编码 key（含时间戳）
  const sess: BiliSession = { qrcode_key: key, created_at: Date.now() };
  const token = btoa(JSON.stringify(sess));
  return { token, qr_url, expires_in: 180 };
}

function parseCookies(header: string | null): Record<string, string> {
  const out: Record<string, string> = {};
  if (!header) return out;
  // Worker 的 set-cookie 可能是多行，用逗号+分号解析
  for (const part of header.split(/,(?=\s*[^;,]+=)/)) {
    const kv = part.trim().split(';')[0];
    const idx = kv.indexOf('=');
    if (idx > 0) out[kv.slice(0, idx).trim()] = kv.slice(idx + 1).trim();
  }
  return out;
}

/** 轮询扫码状态 */
export async function biliQrPoll(token: string): Promise<{ status: string; message: string; credential?: Record<string,string> }> {
  let sess: BiliSession;
  try { sess = JSON.parse(atob(token)); }
  catch { return { status: 'failed', message: '会话无效' }; }
  if (Date.now() - sess.created_at > 180000) {
    return { status: 'expired', message: '二维码已过期' };
  }

  try {
    const resp = await fetch(
      `https://passport.bilibili.com/x/passport-login/web/qrcode/poll?qrcode_key=${encodeURIComponent(sess.qrcode_key)}`,
      { headers: { 'User-Agent': UA, 'Referer': 'https://www.bilibili.com/' } }
    );
    const data = await resp.json() as any;
    const code = data?.data?.code;
    // 86101 未扫码 / 86090 已扫码未确认 / 86038 已过期
    if (code === 0) {
      // Workers 支持 getAll('set-cookie') 拿到全部 cookie；回退到 get
      const hdrs = resp.headers as Headers & { getAll?: (n: string) => string[] };
      const cookieHeaders = hdrs.getAll ? hdrs.getAll('set-cookie') : [hdrs.get('set-cookie') || ''];
      const cookies = parseCookies(cookieHeaders.join(', '));
      return {
        status: 'success',
        message: '登录成功',
        credential: {
          sessdata: cookies['SESSDATA'] || '',
          bili_jct: cookies['bili_jct'] || '',
          buvid3: cookies['buvid3'] || '',
          buvid4: cookies['buvid4'] || '',
          dedeuserid: cookies['DedeUserID'] || '',
          ac_time_value: data?.data?.ticket || '',
        },
      };
    }
    if (code === 86038) return { status: 'expired', message: '二维码已过期' };
    if (code === 86090) return { status: 'scanned', message: '已扫码，请在手机上确认' };
    return { status: 'waiting', message: '请用 B站 App 扫码并在手机上确认' };
  } catch (e) {
    return { status: 'waiting', message: '等待扫码' };
  }
}
