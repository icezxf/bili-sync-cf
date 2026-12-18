/**
 * 中国移动云盘（139）扫码登录 - Cloudflare Worker 版
 * 移植自 bili-sync-up 的 mobile_qr.rs（已实测）。
 * 流程：qrStart 生成二维码 URL → 前端渲染 → qrPoll 轮询 → 成功后返回 Authorization。
 */

const QR_THIRD_LOGIN = 'https://user-njs.yun.139.com/user/thirdlogin';
const QR_PAGE_PREFIX = 'https://yun.139.com/w/#/qrcLogin';
const QR_CLIENT_TYPE = 670;
const QR_CPID = 292;
const QR_PIN_TYPE = 21;
const QR_APP_VERSION = 'mCloud_4.3.0_536';
const QR_WEB_VERSION = '7.17.9';
const QR_TRANSPORT_KEY = 'UqEZkrjCKfa02pP6jntzFmkzOz86zHUC'; // AES-256-CBC
const QR_DATA_KEY = 'qPqDw263XgFgL3u8'; // AES-128-ECB
const QR_TIMEOUT = 300;
const UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0.0.0 Safari/537.36';

interface QrSession { ts: number; sid: string; vid: string }

function rand(n: number): string {
  const ch = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789';
  let s = '';
  for (let i = 0; i < n; i++) s += ch[Math.floor(Math.random() * ch.length)];
  return s;
}

function md5Hex(s: string): string {
  // Worker 无 node:crypto，用内置实现（同步 md5）
  return md5(s);
}

// 简易 MD5（纯 JS）
function md5(input: string): string {
  // 标准 MD5（按字节小端填充，输出按小端字节序）
  const bytes = new TextEncoder().encode(input);
  const len = bytes.length;
  const bitLen = len * 8;
  const totalLen = (((len + 8) >> 6) + 1) * 64;
  const buf = new Uint8Array(totalLen);
  buf.set(bytes);
  buf[len] = 0x80;
  const dv = new DataView(buf.buffer);
  dv.setUint32(totalLen - 8, bitLen >>> 0, true);
  dv.setUint32(totalLen - 4, Math.floor(bitLen / 0x100000000), true);
  let a0=0x67452301,b0=0xefcdab89,c0=0x98badcfe,d0=0x10325476;
  const S=[7,12,17,22,7,12,17,22,7,12,17,22,7,12,17,22,5,9,14,20,5,9,14,20,5,9,14,20,5,9,14,20,4,11,16,23,4,11,16,23,4,11,16,23,4,11,16,23,6,10,15,21,6,10,15,21,6,10,15,21,6,10,15,21];
  const K=new Uint32Array(64);
  for(let i=0;i<64;i++)K[i]=Math.floor(Math.abs(Math.sin(i+1))*0x100000000);
  const rotl=(x:number,n:number)=>((x<<n)|(x>>>(32-n)))>>>0;
  for(let off=0;off<totalLen;off+=64){
    const M=new Uint32Array(16);
    for(let i=0;i<16;i++)M[i]=dv.getUint32(off+i*4,true);
    let A=a0,B=b0,C=c0,D=d0;
    for(let i=0;i<64;i++){
      let f:number,g:number;
      if(i<16){f=(B&C)|(~B&D);g=i}
      else if(i<32){f=(D&B)|(~D&C);g=(5*i+1)%16}
      else if(i<48){f=B^C^D;g=(3*i+5)%16}
      else{f=C^(B|~D);g=(7*i)%16}
      const tmp=D;D=C;C=B;
      B=(B+rotl((A+f+K[i]+M[g])>>>0,S[i]))>>>0;A=tmp;
    }
    a0=(a0+A)>>>0;b0=(b0+B)>>>0;c0=(c0+C)>>>0;d0=(d0+D)>>>0;
  }
  const out=new Uint8Array(16);
  const od=new DataView(out.buffer);
  od.setUint32(0,a0,true);od.setUint32(4,b0,true);od.setUint32(8,c0,true);od.setUint32(12,d0,true);
  return Array.from(out,b=>b.toString(16).padStart(2,'0')).join('');
}
function goEscape(s: string): string {
  return encodeURIComponent(s)
    .replace(/!/g, '%21').replace(/\*/g, '%2A').replace(/'/g, '%27')
    .replace(/\(/g, '%28').replace(/\)/g, '%29');
}

function b64urlEncode(data: Uint8Array): string {
  let bin = '';
  for (const b of data) bin += String.fromCharCode(b);
  return btoa(bin).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
}

function b64urlDecode(s: string): Uint8Array {
  const b64 = s.replace(/-/g, '+').replace(/_/g, '/');
  const bin = atob(b64);
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out;
}

function qrSign(plain: string, ts: string, rnd: string): string {
  const enc = goEscape(plain);
  const sorted = enc.split('').sort().join('');
  const b64 = btoa(sorted);
  return md5Hex(md5Hex(b64) + md5Hex(`${ts}:${rnd}`)).toUpperCase();
}

async function sha1Hex(s: string): Promise<string> {
  const hash = await crypto.subtle.digest('SHA-1', new TextEncoder().encode(s));
  return Array.from(new Uint8Array(hash), b => b.toString(16).padStart(2, '0')).join('').toUpperCase();
}

// AES-CBC 解密（传输层）
async function importAesKey(keyStr: string, mode: 'CBC' | 'ECB'): Promise<CryptoKey> {
  return crypto.subtle.importKey('raw', new TextEncoder().encode(keyStr), { name: `AES-${mode}` }, false, ['encrypt', 'decrypt']);
}

async function decryptTransport(text: string): Promise<string | null> {
  try {
    const s = text.trim().replace(/^"|"$/g, '');
    const bin = atob(s);
    const raw = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) raw[i] = bin.charCodeAt(i);
    if (raw.length < 16 || raw.length % 16 !== 0) return null;
    const iv = raw.slice(0, 16);
    const ct = raw.slice(16);
    const key = await importAesKey(QR_TRANSPORT_KEY, 'CBC');
    const plain = await crypto.subtle.decrypt({ name: 'AES-CBC', iv }, key, ct);
    return new TextDecoder().decode(plain);
  } catch { return null; }
}

async function decryptDataEcb(hexStr: string): Promise<string | null> {
  try {
    const clean = hexStr.startsWith('0x') ? hexStr.slice(2) : hexStr;
    const bytes = new Uint8Array(clean.length / 2);
    for (let i = 0; i < bytes.length; i++) bytes[i] = parseInt(clean.slice(i*2, i*2+2), 16);
    if (bytes.length === 0 || bytes.length % 16 !== 0) return null;
    // AES-ECB 用 CBC(iv=0) 模拟：CBC 解密后需异或前一块密文还原 ECB
    const key = await importAesKey(QR_DATA_KEY, 'CBC');
    const zero = new Uint8Array(16);
    const dec = new Uint8Array(await crypto.subtle.decrypt({ name: 'AES-CBC', iv: zero }, key, bytes));
    // 异或前一块恢复 ECB 明文
    const out = new Uint8Array(dec.length);
    for (let i = 0; i < dec.length; i++) {
      const block = Math.floor(i / 16);
      const prev = block === 0 ? zero : bytes.slice((block-1)*16, block*16);
      out[i] = dec[i] ^ prev[i % 16];
    }
    // 去 PKCS#7 padding
    const pad = out[out.length - 1];
    const end = pad > 0 && pad <= 16 ? out.length - pad : out.length;
    return new TextDecoder().decode(out.slice(0, end));
  } catch { return null; }
}

function scalar(v: any): string {
  if (typeof v === 'string') return v.trim();
  if (typeof v === 'number') return String(v);
  return '';
}

function findDeep(obj: any, keys: string[]): any {
  const want = keys.map(k => k.toLowerCase());
  if (Array.isArray(obj)) {
    for (const v of obj) { const f = findDeep(v, keys); if (f) return f; }
  } else if (obj && typeof obj === 'object') {
    for (const [k, v] of Object.entries(obj)) {
      if (want.includes(k.toLowerCase()) && scalar(v)) return v;
    }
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

/** 轮询扫码状态 */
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
  const ts = new Date(Date.now() + 8 * 3600 * 1000).toISOString().replace('T', ' ').slice(0, 19);
  const rnd = rand(16);
  const sign = qrSign(plain, ts, rnd);

  const headers: Record<string, string> = {
    'Accept': 'application/json, text/plain, */*',
    'CMS_DEVICE': 'default', 'Content-Type': 'application/json;charset=UTF-8',
    'Inner-Hcy-Router-Https': '1', 'Caller': 'web',
    'mcloud-channel': '1000101', 'mcloud-client': '10701', 'mcloud-route': '001',
    'mcloud-sign': `${ts},${rnd},${sign}`,
    'mcloud-version': QR_WEB_VERSION, 'Origin': 'https://yun.139.com',
    'Referer': 'https://yun.139.com/w/', 'User-Agent': UA,
    'hcy-cool-flag': '1',
  };
  const device = `||9|${QR_WEB_VERSION}|chrome|120.0.0.0|${sess.vid}||windows 10||zh-CN|||`;
  headers['x-DeviceInfo'] = device;
  headers['x-yun-client-info'] = device + 'dW5kZWZpbmVk||';

  try {
    const resp = await fetch(QR_THIRD_LOGIN, {
      method: 'POST', headers, body: JSON.stringify(JSON.stringify(body)),
      signal: AbortSignal.timeout(20000),
    });
    let text = await resp.text();
    if (!text.trim()) return { status: 'waiting', message: '等待扫码' };

    let envelope: any = null;
    const decrypted = await decryptTransport(text);
    if (decrypted) { try { envelope = JSON.parse(decrypted); } catch {} }
    if (!envelope) { try { envelope = JSON.parse(text); } catch { return { status: 'waiting', message: '等待扫码' }; } }

    const success = envelope?.success === true || envelope?.success === 'true';
    const code = String(envelope?.code ?? '');
    const statusCode = String(envelope?.statusCode ?? '');
    let data = envelope?.data;
    if (typeof data === 'string') {
      if (data.startsWith('{')) { try { data = JSON.parse(data); } catch {} }
      else { const d = await decryptDataEcb(data); if (d) { try { data = JSON.parse(d); } catch {} } }
    }

    const hasCreds = !!findDeep(data, ['account','msisdn','phoneNumber','encryptAccount','authToken','token','accessToken']);
    if (hasCreds || success || code === '0' || code === '0000' || statusCode === '200') {
      let phone = scalar(findDeep(data, ['account','msisdn','phoneNumber']));
      const encAcc = scalar(findDeep(data, ['encryptAccount']));
      if (!phone && encAcc) { try { phone = atob(encAcc).trim(); } catch { phone = encAcc; } }
      const tok = scalar(findDeep(data, ['authToken','token','accessToken']));
      if (phone && tok) {
        const authorization = btoa(`pc:${phone}:${tok}`);
        return { status: 'success', message: '登录成功', authorization };
      }
      return { status: 'failed', message: '扫码成功但未返回账号或令牌' };
    }
    if (code === '200059542' || Math.floor(Date.now()/1000) - sess.ts > QR_TIMEOUT) {
      return { status: 'expired', message: '二维码已过期' };
    }
    if (['200059549','200059543','200059545','200059546','200059547','9101'].includes(code)) {
      return { status: 'failed', message: scalar(envelope?.message) || '登录失败' };
    }
    return { status: 'waiting', message: '请用移动云盘 App 扫码并在手机上确认' };
  } catch (e) {
    return { status: 'waiting', message: '等待扫码' };
  }
}
