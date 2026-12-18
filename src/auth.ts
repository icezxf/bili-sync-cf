/**
 * 简单 token 鉴权（无状态）
 * 密码存在 D1 settings（key: admin_password，默认 admin123），token 用密码做 HMAC 签名。
 * 密码一改，旧 token 立即失效。
 */

const enc = new TextEncoder();

function b64url(buf: Uint8Array): string {
  let s = '';
  for (const b of buf) s += String.fromCharCode(b);
  return btoa(s).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
}

function fromB64url(s: string): Uint8Array {
  const b64 = s.replace(/-/g, '+').replace(/_/g, '/');
  const bin = atob(b64);
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out;
}

async function hmacKey(password: string): Promise<CryptoKey> {
  return crypto.subtle.importKey('raw', enc.encode(password), { name: 'HMAC', hash: 'SHA-256' }, false, ['sign', 'verify']);
}

/** 生成 token：base64url(ts) + '.' + base64url(HMAC(ts))，7 天有效 */
export async function makeToken(password: string): Promise<string> {
  const ts = String(Date.now());
  const key = await hmacKey(password);
  const sig = await crypto.subtle.sign('HMAC', key, enc.encode(ts));
  return `${b64url(enc.encode(ts))}.${b64url(new Uint8Array(sig))}`;
}

/** 校验 token */
export async function verifyToken(token: string, password: string): Promise<boolean> {
  try {
    const [tsPart, sigPart] = token.split('.');
    if (!tsPart || !sigPart) return false;
    const ts = new TextDecoder().decode(fromB64url(tsPart));
    const age = Date.now() - Number(ts);
    if (!Number.isFinite(age) || age < 0 || age > 7 * 24 * 3600 * 1000) return false;
    const key = await hmacKey(password);
    const sig = fromB64url(sigPart);
    return await crypto.subtle.verify('HMAC', key, sig, enc.encode(ts));
  } catch {
    return false;
  }
}

/** 从请求头取Bearer token */
export function bearer(request: Request): string {
  const h = request.headers.get('Authorization') || '';
  return h.startsWith('Bearer ') ? h.slice(7).trim() : '';
}
