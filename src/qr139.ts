/**
 * 中国移动云盘（139）扫码登录 - Cloudflare Worker 版
 * 完整移植自 rust-em-cf 的 drive139.ts qrStart/qrPoll（已实测）。
 * 关键点：请求体需要 AES-256-CBC + IV 加密后 base64，不能发明文。
 */

const QR_THIRD_LOGIN = 'https://user-njs.yun.139.com/user/thirdlogin';
const QR_PAGE_PREFIX = 'https://yun.139.com/w/#/qrcLogin';
const QR_CLIENT_TYPE = 670;
const QR_CPID = 292;
const QR_PIN_TYPE = 21;
const QR_APP_VERSION = 'mCloud_4.3.0_536';
const QR_WEB_VERSION = '7.17.9';
const WEB_ORIGIN = 'https://yun.139.com';
const QR_TRANSPORT_KEY = 'UqEZkrjCKfa02pP6jntzFmkzOz86zHUC'; // AES-256-CBC
const QR_DATA_KEY = 'qPqDw263XgFgL3u8'; // AES-128-ECB
const QR_TIMEOUT = 300;
const UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36';

interface QrSession { ts: number; sid: string; vid: string }

function rand(n: number): string {
  const ch = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789';
  let s = '';
  for (let i = 0; i < n; i++) s += ch[Math.floor(Math.random() * ch.length)];
  return s;
}

function md5(input: string): string {
  const bytes = new TextEncoder().encode(input);
  const len = bytes.length;
  const bitLen = len * 8;
  const paddedLen = Math.ceil((len + 1) / 64) * 64;
  const buf = new Uint8Array(paddedLen);
  buf.set(bytes);
  buf[len] = 0x80;
  const dv = new DataView(buf.buffer);
  dv.setUint32(paddedLen - 8, bitLen >>> 0, true);
  dv.setUint32(paddedLen - 4, Math.floor(bitLen / 0x100000000), true);
  let a0 = 0x67452301, b0 = 0xefcdab89, c0 = 0x98badcfe, d0 = 0x10325476;
  const S = [7,12,17,22,7,12,17,22,7,12,17,22,7,12,17,22,5,9,14,20,5,9,14,20,5,9,14,20,5,9,14,20,4,11,16,23,4,11,16,23,4,11,16,23,4,11,16,23,6,10,15,21,6,10,15,21,6,10,15,21,6,10,15,21];
  const K = new Uint32Array(64);
  for (let i = 0; i < 64; i++) K[i] = Math.floor(Math.abs(Math.sin(i + 1)) * 0x100000000);
  const rotl = (x: number, n: number) => ((x << n) | (x >>> (32 - n))) >>> 0;
  for (let off = 0; off < paddedLen; off += 64) {
    const M = new Uint32Array(16);
    for (let i = 0; i < 16; i++) M[i] = dv.getUint32(off + i * 4, true);
    let A = a0, B = b0, C = c0, D = d0;
    for (let i = 0; i < 64; i++) {
      let f: number, g: number;
      if (i < 16) { f = (B & C) | (~B & D); g = i; }
      else if (i < 32) { f = (D & B) | (~D & C); g = (5 * i + 1) % 16; }
      else if (i < 48) { f = B ^ C ^ D; g = (3 * i + 5) % 16; }
      else { f = C ^ (B | ~D); g = (7 * i) % 16; }
      const tmp = D; D = C; C = B;
      B = (B + rotl((A + f + K[i] + M[g]) >>> 0, S[i])) >>> 0; A = tmp;
    }
    a0 = (a0 + A) >>> 0; b0 = (b0 + B) >>> 0; c0 = (c0 + C) >>> 0; d0 = (d0 + D) >>> 0;
  }
  const out = new Uint8Array(16);
  const od = new DataView(out.buffer);
  od.setUint32(0, a0, true); od.setUint32(4, b0, true); od.setUint32(8, c0, true); od.setUint32(12, d0, true);
  return Array.from(out, b => b.toString(16).padStart(2, '0')).join('');
}

function goQueryEscape(s: string): string {
  return encodeURIComponent(s).replace(/!/g, '%21').replace(/\*/g, '%2A').replace(/'/g, '%27').replace(/\(/g, '%28').replace(/\)/g, '%29');
}

function calcSign(body: string, ts: string, rnd: string): string {
  const encoded = goQueryEscape(body);
  const sorted = encoded.split('').sort().join('');
  const b64 = btoa(sorted);
  return md5(md5(b64) + md5(`${ts}:${rnd}`)).toUpperCase();
}

function b64urlEncode(data: Uint8Array): string {
  let s = '';
  for (const b of data) s += String.fromCharCode(b);
  return btoa(s).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
}

function b64urlDecode(s: string): Uint8Array {
  const b64 = s.replace(/-/g, '+').replace(/_/g, '/');
  const bin = atob(b64);
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out;
}

function pkcs7Pad(data: Uint8Array, block = 16): Uint8Array {
  const n = block - (data.length % block);
  const out = new Uint8Array(data.length + n);
  out.set(data); out.fill(n, data.length);
  return out;
}

function pkcs7Unpad(data: Uint8Array): Uint8Array {
  if (!data.length) return data;
  const n = data[data.length - 1];
  if (n <= 0 || n > 16 || n > data.length) return data;
  return data.slice(0, data.length - n);
}

async function importAesKey(key: Uint8Array, algo: string): Promise<CryptoKey> {
  return crypto.subtle.importKey('raw', key as BufferSource, { name: algo }, false, ['encrypt', 'decrypt']);
}

async function sha1Hex(s: string): Promise<string> {
  const hash = await crypto.subtle.digest('SHA-1', new TextEncoder().encode(s));
  return Array.from(new Uint8Array(hash), b => b.toString(16).padStart(2, '0')).join('').toUpperCase();
}

/** AES-128-ECB 解密（WebCrypto 不支持 ECB，用 CBC+伪造块模拟） */
async function aesEcbDecrypt(key: Uint8Array, data: Uint8Array): Promise<Uint8Array> {
  const k = await importAesKey(key, 'AES-CBC');
  const zero = new Uint8Array(16);
  const n = data.length / 16;
  if (!n) return new Uint8Array();
  const last = data.slice((n - 1) * 16, n * 16);
  const padBlock = new Uint8Array(16).fill(16);
  const xored = new Uint8Array(16);
  for (let i = 0; i < 16; i++) xored[i] = padBlock[i] ^ last[i];
  const fakeEnc = new Uint8Array(await crypto.subtle.encrypt({ name: 'AES-CBC', iv: zero }, k, xored));
  const fake = fakeEnc.slice(0, 16);
  const combined = new Uint8Array(data.length + 16);
  combined.set(data); combined.set(fake, data.length);
  const dec = new Uint8Array(await crypto.subtle.decrypt({ name: 'AES-CBC', iv: zero }, k, combined));
  const out = new Uint8Array(data.length);
  for (let i = 0; i < n; i++) {
    const prev = i === 0 ? zero : data.slice((i - 1) * 16, i * 16);
    for (let j = 0; j < 16; j++) out[i * 16 + j] = dec[i * 16 + j] ^ prev[j];
  }
  return out;
}

/** AES-256-CBC 解密传输层（前16字节IV） */
async function qrDecryptTransport(text: string): Promise<string | null> {
  try {
    let s = text.trim();
    if (s.startsWith('"')) { try { s = JSON.parse(s); } catch {} }
    const raw = Uint8Array.from(atob(s), c => c.charCodeAt(0));
    if (raw.length < 16 || raw.length % 16 !== 0) return null;
    const iv = raw.slice(0, 16);
    const ct = raw.slice(16);
    const k = await importAesKey(new TextEncoder().encode(QR_TRANSPORT_KEY), 'AES-CBC');
    const dec = pkcs7Unpad(new Uint8Array(await crypto.subtle.decrypt({ name: 'AES-CBC', iv }, k, ct)));
    return new TextDecoder().decode(dec);
  } catch { return null; }
}

async function parseQRData(raw: unknown): Promise<Record<string, unknown>> {
  if (raw == null) return {};
  if (typeof raw === 'object') return raw as Record<string, unknown>;
  const str = String(raw).trim();
  if (!str) return {};
  if (str.startsWith('{')) { try { return JSON.parse(str); } catch { return {}; } }
  try {
    const hex = str.replace(/^0x/i, '');
    const bytes = new Uint8Array(hex.length / 2);
    for (let i = 0; i < bytes.length; i++) bytes[i] = parseInt(hex.slice(i * 2, i * 2 + 2), 16);
    const dec = pkcs7Unpad(await aesEcbDecrypt(new TextEncoder().encode(QR_DATA_KEY), bytes));
    return JSON.parse(new TextDecoder().decode(dec));
  } catch { return {}; }
}

function scalarToString(v: unknown): string {
  if (typeof v === 'string') return v.trim();
  if (typeof v === 'number') return String(v);
  return '';
}

function findDeep(obj: unknown, keys: string[]): unknown {
  const want = keys.map(k => k.toLowerCase());
  if (Array.isArray(obj)) {
    for (const v of obj) { const f = findDeep(v, keys); if (f) return f; }
  } else if (obj && typeof obj === 'object') {
    for (const [k, v] of Object.entries(obj)) if (want.includes(k.toLowerCase()) && scalarToString(v)) return v;
    for (const v of Object.values(obj)) { const f = findDeep(v, keys); if (f) return f; }
  }
  return null;
}

/** 发起扫码 */
export function qrStart(): { token: string; qr_url: string; expires_in: number } {
  const sid = rand(16);
  const vid = rand(32);
  const qr_url = `${QR_PAGE_PREFIX}?sID=${sid}&dID=${vid}&cType=9`;
  const sess: QrSession = { ts: Math.floor(Date.now() / 1000), sid, vid };
  const token = b64urlEncode(new TextEncoder().encode(JSON.stringify(sess)));
  return { token, qr_url, expires_in: QR_TIMEOUT };
}

/** 轮询扫码状态（请求体 AES 加密） */
export async function qrPoll(token: string): Promise<{ status: string; message: string; authorization?: string }> {
  let sess: QrSession;
  try { sess = JSON.parse(new TextDecoder().decode(b64urlDecode(token))); }
  catch { return { status: 'failed', message: '会话无效' }; }
  if (!sess.sid || Math.floor(Date.now() / 1000) - sess.ts > QR_TIMEOUT) {
    return { status: 'expired', message: '二维码已过期' };
  }
  const body: Record<string, unknown> = {
    msisdn: '', random: '', dycpwd: sess.sid, cpid: QR_CPID,
    clienttype: QR_CLIENT_TYPE, version: QR_APP_VERSION, pintype: QR_PIN_TYPE,
    secinfo: await sha1Hex(`fetion.com.cn:${sess.sid}`),
    loginMode: '0', extInfo: {},
  };
  const plain = JSON.stringify(body);
  // 传输层加密：IV(16) + AES-256-CBC(body)
  const iv = crypto.getRandomValues(new Uint8Array(16));
  const k = await importAesKey(new TextEncoder().encode(QR_TRANSPORT_KEY), 'AES-CBC');
  const encrypted = new Uint8Array(await crypto.subtle.encrypt({ name: 'AES-CBC', iv }, k, pkcs7Pad(new TextEncoder().encode(plain))));
  const payload = new Uint8Array(iv.length + encrypted.length);
  payload.set(iv); payload.set(encrypted, iv.length);
  const b64 = btoa(Array.from(payload, c => String.fromCharCode(c)).join(''));

  const ts = new Date(Date.now() + 8 * 3600 * 1000).toISOString().replace('T', ' ').slice(0, 19);
  const rnd = rand(16);
  const sign = calcSign(plain, ts, rnd);
  const headers: Record<string, string> = {
    Accept: 'application/json, text/plain, */*',
    CMS_DEVICE: 'default', 'Content-Type': 'application/json;charset=UTF-8',
    'Inner-Hcy-Router-Https': '1', Caller: 'web',
    'mcloud-channel': '1000101', 'mcloud-client': '10701', 'mcloud-route': '001',
    'mcloud-sign': `${ts},${rnd},${sign}`,
    'mcloud-version': QR_WEB_VERSION, Origin: WEB_ORIGIN, Referer: `${WEB_ORIGIN}/w/`,
    'User-Agent': UA,
    'x-DeviceInfo': `||9|${QR_WEB_VERSION}|chrome|120.0.0.0|${sess.vid}||windows 10||zh-CN|||`,
    'x-yun-client-info': `||9|${QR_WEB_VERSION}|chrome|120.0.0.0|${sess.vid}||windows 10||zh-CN|||dW5kZWZpbmVk||`,
    'hcy-cool-flag': '1',
  };
  try {
    const r = await fetch(QR_THIRD_LOGIN, {
      method: 'POST', headers, body: JSON.stringify(b64),
      signal: AbortSignal.timeout(20000),
    });
    let text = await r.text();
    if (!text.trim()) return { status: 'waiting', message: '等待扫码' };
    let envelope: Record<string, unknown> | null = null;
    const decrypted = await qrDecryptTransport(text);
    if (decrypted) { try { envelope = JSON.parse(decrypted); } catch {} }
    if (!envelope) { try { envelope = JSON.parse(text); } catch { return { status: 'waiting', message: '等待扫码' }; } }
    const success = envelope?.success === true || envelope?.success === 'true';
    const code = String(envelope?.code ?? '');
    const statusCode = String(envelope?.statusCode ?? '');
    const data = await parseQRData(envelope?.data);
    const hasCreds = Boolean(
      scalarToString(data.account) || scalarToString(data.msisdn) || scalarToString(data.phoneNumber)
      || scalarToString(data.authToken) || scalarToString(data.token)
      || findDeep(data, ['account', 'msisdn', 'phoneNumber', 'encryptAccount', 'authToken', 'token', 'accessToken']),
    );
    if (hasCreds || success || code === '0' || code === '0000' || statusCode === '200') {
      let phoneAcct = scalarToString(data.account) || scalarToString(data.msisdn) || scalarToString(data.phoneNumber)
        || scalarToString(findDeep(data, ['account', 'msisdn', 'phoneNumber']));
      const encAcc = scalarToString(data.encryptAccount) || scalarToString(findDeep(data, ['encryptAccount']));
      if (!phoneAcct && encAcc) { try { phoneAcct = atob(encAcc).trim(); } catch { phoneAcct = encAcc; } }
      const token2 = scalarToString(data.token) || scalarToString(data.authToken) || scalarToString(data.accessToken)
        || scalarToString(findDeep(data, ['authToken', 'token', 'accessToken']));
      if (phoneAcct && token2) {
        const authorization = btoa(unescape(encodeURIComponent(`pc:${phoneAcct}:${token2}`)));
        return { status: 'success', message: '登录成功', authorization };
      }
      return { status: 'failed', message: '扫码成功但未返回账号或令牌' };
    }
    if (['200059542'].includes(code) || Math.floor(Date.now() / 1000) - sess.ts > QR_TIMEOUT) {
      return { status: 'expired', message: '二维码已过期' };
    }
    if (['200059549','200059543','200059545','200059546','200059547','9101'].includes(code)) {
      return { status: 'failed', message: scalarToString(envelope?.message) || '登录失败' };
    }
    return { status: 'waiting', message: '请用移动云盘 App 扫码并在手机上确认' };
  } catch {
    return { status: 'waiting', message: '等待扫码' };
  }
}
