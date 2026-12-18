/**
 * 通过 SOCKS5 代理发起 HTTPS 请求（Cloudflare Workers TCP Socket 实现）。
 * 用途：Worker 机房 IP 被 B站风控(412)，用外部 SOCKS5 出口访问 B站 API。
 */
import { connect } from 'cloudflare:sockets';

export interface SocksProxy {
  host: string;
  port: number;
  username?: string;
  password?: string;
}

export interface HttpResult {
  status: number;
  headers: Array<[string, string]>;
  body: string;
}

class ByteReader {
  private reader: ReadableStreamDefaultReader<Uint8Array>;
  private buf = new Uint8Array(0);
  private ended = false;

  constructor(stream: ReadableStream<Uint8Array>) {
    this.reader = stream.getReader();
  }

  releaseLock(): void {
    try {
      this.reader.releaseLock();
    } catch {
      /* ignore */
    }
  }

  private async pull(): Promise<boolean> {
    if (this.ended) return false;
    const { done, value } = await this.reader.read();
    if (done) {
      this.ended = true;
      return false;
    }
    if (value && value.length) {
      const merged = new Uint8Array(this.buf.length + value.length);
      merged.set(this.buf);
      merged.set(value, this.buf.length);
      this.buf = merged;
    }
    return true;
  }

  async readN(n: number): Promise<Uint8Array> {
    while (this.buf.length < n) {
      const ok = await this.pull();
      if (!ok) throw new Error(`EOF: 需要 ${n} 字节，只有 ${this.buf.length}`);
    }
    const out = this.buf.slice(0, n);
    this.buf = this.buf.slice(n);
    return out;
  }

  async readUntil(needle: Uint8Array): Promise<Uint8Array> {
    while (true) {
      const idx = indexOfBytes(this.buf, needle);
      if (idx >= 0) {
        const end = idx + needle.length;
        const out = this.buf.slice(0, end);
        this.buf = this.buf.slice(end);
        return out;
      }
      const ok = await this.pull();
      if (!ok) throw new Error('EOF: 未找到分隔符');
    }
  }

  async readRest(): Promise<Uint8Array> {
    while (await this.pull()) {
      /* keep reading */
    }
    const out = this.buf;
    this.buf = new Uint8Array(0);
    return out;
  }
}

function indexOfBytes(hay: Uint8Array, needle: Uint8Array): number {
  if (needle.length === 0) return 0;
  outer: for (let i = 0; i + needle.length <= hay.length; i++) {
    for (let j = 0; j < needle.length; j++) {
      if (hay[i + j] !== needle[j]) continue outer;
    }
    return i;
  }
  return -1;
}

const CRLF2 = new Uint8Array([13, 10, 13, 10]);
const CRLF = new Uint8Array([13, 10]);

async function readChunked(reader: { readN(n: number): Promise<Uint8Array>; readUntil(n: Uint8Array): Promise<Uint8Array>; readRest(): Promise<Uint8Array> }): Promise<Uint8Array> {
  const chunks: Uint8Array[] = [];
  let total = 0;
  while (true) {
    const line = await reader.readUntil(CRLF);
    const lenStr = new TextDecoder().decode(line.slice(0, -2)).trim().split(';')[0];
    const size = parseInt(lenStr, 16);
    if (!Number.isFinite(size)) throw new Error('chunked 分块大小无效');
    if (size === 0) {
      // 读 trailer 结束行（空行）
      try {
        const t = await reader.readUntil(CRLF);
        if (t.length > 2) {
          // 还有 trailer，继续读到空行
          await reader.readUntil(CRLF);
        }
      } catch {
        /* ignore */
      }
      break;
    }
    const chunk = await reader.readN(size);
    chunks.push(chunk);
    total += size;
    await reader.readN(2); // 结束 CRLF
  }
  const out = new Uint8Array(total);
  let off = 0;
  for (const c of chunks) {
    out.set(c, off);
    off += c.length;
  }
  return out;
}

/**
 * 经 SOCKS5 代理请求 https://targetHost/path
 */
export async function socks5HttpRequest(
  proxy: SocksProxy,
  targetHost: string,
  method: string,
  path: string,
  reqHeaders: Record<string, string> = {},
  reqBody?: string,
  timeoutMs = 25000,
): Promise<HttpResult> {
  const sock = connect(
    { hostname: proxy.host, port: proxy.port },
    { secureTransport: 'starttls', allowHalfOpen: false },
  );
  let tlsSock: Socket | null = null;
  const timer = setTimeout(() => {
    try {
      tlsSock?.close();
    } catch {
      /* ignore */
    }
    try {
      sock.close();
    } catch {
      /* ignore */
    }
  }, timeoutMs);

  let stage = 'socks-greeting';
  try {
    const writer = sock.writable.getWriter();
    const reader = new ByteReader(sock.readable);

    // ===== SOCKS5 握手 =====
    const hasAuth = !!(proxy.username || proxy.password);
    if (hasAuth) {
      await writer.write(new Uint8Array([5, 2, 0, 2]));
    } else {
      await writer.write(new Uint8Array([5, 1, 0]));
    }
    const greet = await reader.readN(2);
    stage = 'socks-auth';
    if (greet[0] !== 5) throw new Error('SOCKS5 版本错误');
    if (greet[1] === 2) {
      if (!proxy.username) throw new Error('SOCKS5 需要认证但未配置用户名');
      const u = new TextEncoder().encode(proxy.username);
      const p = new TextEncoder().encode(proxy.password || '');
      const auth = new Uint8Array(3 + u.length + p.length);
      auth[0] = 1;
      auth[1] = u.length;
      auth.set(u, 2);
      auth[2 + u.length] = p.length;
      auth.set(p, 3 + u.length);
      await writer.write(auth);
      const ar = await reader.readN(2);
      if (ar[1] !== 0) throw new Error(`SOCKS5 认证失败(${ar[1]})`);
    } else if (greet[1] !== 0) {
      throw new Error(`SOCKS5 无可接受认证方式(${greet[1]})`);
    }

    // ===== SOCKS5 CONNECT =====
    stage = 'socks-connect';
    const hostB = new TextEncoder().encode(targetHost);
    const creq = new Uint8Array(5 + hostB.length + 2);
    creq[0] = 5;
    creq[1] = 1;
    creq[2] = 0;
    creq[3] = 3; // 域名
    creq[4] = hostB.length;
    creq.set(hostB, 5);
    creq[5 + hostB.length] = 443 >> 8;
    creq[6 + hostB.length] = 443 & 0xff;
    await writer.write(creq);
    const cr = await reader.readN(4);
    if (cr[0] !== 5) throw new Error('SOCKS5 连接响应版本错误');
    if (cr[1] !== 0) throw new Error(`SOCKS5 CONNECT 失败(${cr[1]})`);
    const atyp = cr[3];
    if (atyp === 1) await reader.readN(4 + 2);
    else if (atyp === 3) {
      const l = await reader.readN(1);
      await reader.readN(l[0] + 2);
    } else if (atyp === 4) await reader.readN(16 + 2);
    else throw new Error('SOCKS5 地址类型错误');

    // ===== TLS 升级（必须先释放流上的锁） =====
    stage = 'tls-upgrade';
    reader.releaseLock();
    try {
      writer.releaseLock();
    } catch {
      /* ignore */
    }
    tlsSock = sock.startTls({ expectedServerHostname: targetHost });
    const tlsWriter = tlsSock.writable.getWriter();
    const tlsReader = new ByteReader(tlsSock.readable);

    // ===== HTTP/1.1 请求 =====
    stage = 'http-write';
    const hdrs: Record<string, string> = {
      Host: targetHost,
      'Accept-Encoding': 'identity',
      Connection: 'close',
      ...reqHeaders,
    };
    const bodyBytes = reqBody !== undefined ? new TextEncoder().encode(reqBody) : new Uint8Array(0);
    if (reqBody !== undefined && !Object.keys(hdrs).some((k) => k.toLowerCase() === 'content-length')) {
      hdrs['Content-Length'] = String(bodyBytes.length);
    }
    let head = `${method} ${path} HTTP/1.1\r\n`;
    for (const [k, v] of Object.entries(hdrs)) head += `${k}: ${v}\r\n`;
    head += '\r\n';
    await tlsWriter.write(new TextEncoder().encode(head));
    if (bodyBytes.length) await tlsWriter.write(bodyBytes);

    // ===== 读响应头 =====
    stage = 'http-read-header';
    const headBytes = await tlsReader.readUntil(CRLF2);
    const headText = new TextDecoder('latin1').decode(headBytes);
    const lines = headText.split('\r\n');
    const m = /HTTP\/\d\.\d\s+(\d+)/.exec(lines[0] || '');
    const status = m ? parseInt(m[1], 10) : 0;
    const headers: Array<[string, string]> = [];
    for (let i = 1; i < lines.length; i++) {
      const line = lines[i];
      if (!line) continue;
      const idx = line.indexOf(':');
      if (idx > 0) headers.push([line.slice(0, idx).trim().toLowerCase(), line.slice(idx + 1).trim()]);
    }

    // ===== 读响应体 =====
    stage = 'http-read-body';
    const te = headers.find(([k]) => k === 'transfer-encoding')?.[1]?.toLowerCase() || '';
    const cl = headers.find(([k]) => k === 'content-length')?.[1];
    let outBytes: Uint8Array;
    if (te.includes('chunked')) {
      outBytes = await readChunked(tlsReader);
    } else if (cl !== undefined) {
      const n = parseInt(cl, 10);
      outBytes = n > 0 ? await tlsReader.readN(n) : new Uint8Array(0);
    } else {
      outBytes = await tlsReader.readRest();
    }
    return { status, headers, body: new TextDecoder().decode(outBytes) };
  } catch (e) {
    throw new Error(`[${stage}] ${e instanceof Error ? e.message : String(e)}`);
  } finally {
    clearTimeout(timer);
    try {
      tlsSock?.close();
    } catch {
      /* ignore */
    }
    try {
      sock.close();
    } catch {
      /* ignore */
    }
  }
}

// ==================== Node 兼容版（node:net + node:tls，可指定 SNI） ====================

class SockReader {
  buf = new Uint8Array(0);
  ended = false;
  error: any = null;
  private waiters: Array<() => void> = [];
  private handlers: Record<string, (...args: any[]) => void>;

  constructor(private sock: any) {
    const onData = (chunk: any) => {
      const b = chunk instanceof Uint8Array ? chunk : new Uint8Array(chunk);
      const merged = new Uint8Array(this.buf.length + b.length);
      merged.set(this.buf);
      merged.set(b, this.buf.length);
      this.buf = merged;
      this.wakeAll();
    };
    const onEnd = () => {
      this.ended = true;
      this.wakeAll();
    };
    const onErr = (e: any) => {
      this.error = e;
      this.ended = true;
      this.wakeAll();
    };
    this.handlers = { data: onData, end: onEnd, close: onEnd, error: onErr };
    for (const [ev, fn] of Object.entries(this.handlers)) sock.on(ev, fn);
  }

  detach() {
    for (const [ev, fn] of Object.entries(this.handlers)) {
      try {
        this.sock.removeListener(ev, fn);
      } catch {
        /* ignore */
      }
    }
  }

  private wakeAll() {
    const w = this.waiters;
    this.waiters = [];
    for (const f of w) f();
  }

  private async waitMore() {
    await new Promise<void>((res) => {
      this.waiters.push(res);
    });
  }

  async readN(n: number): Promise<Uint8Array> {
    while (this.buf.length < n) {
      if (this.ended) throw new Error(this.error ? `连接错误: ${String(this.error)}` : 'EOF');
      await this.waitMore();
    }
    const out = this.buf.slice(0, n);
    this.buf = this.buf.slice(n);
    return out;
  }

  async readUntil(needle: Uint8Array): Promise<Uint8Array> {
    while (true) {
      const idx = indexOfBytes(this.buf, needle);
      if (idx >= 0) {
        const end = idx + needle.length;
        const out = this.buf.slice(0, end);
        this.buf = this.buf.slice(end);
        return out;
      }
      if (this.ended) throw new Error(this.error ? `连接错误: ${String(this.error)}` : 'EOF: 未找到分隔符');
      await this.waitMore();
    }
  }

  async readRest(): Promise<Uint8Array> {
    while (!this.ended) await this.waitMore();
    const out = this.buf;
    this.buf = new Uint8Array(0);
    return out;
  }
}

function writeAll(sock: any, data: Uint8Array): Promise<void> {
  return new Promise((resolve, reject) => {
    try {
      sock.write(data, (err?: any) => (err ? reject(err) : resolve()));
    } catch (e) {
      reject(e);
    }
  });
}

/** 经 SOCKS5 代理发起 HTTPS 请求（node:net + node:tls，支持 servername=SNI） */
export async function socks5HttpRequestNode(
  proxy: SocksProxy,
  targetHost: string,
  method: string,
  path: string,
  reqHeaders: Record<string, string> = {},
  reqBody?: string,
  timeoutMs = 25000,
): Promise<HttpResult> {
  // @ts-ignore node:net types not installed
  const net: any = await import('node:net');
  // @ts-ignore node:tls types not installed
  const tls: any = await import('node:tls');

  let rawSock: any = null;
  let tlsSock: any = null;
  let stage = 'connect';
  const timer = setTimeout(() => {
    try {
      tlsSock?.destroy();
    } catch {
      /* ignore */
    }
    try {
      rawSock?.destroy();
    } catch {
      /* ignore */
    }
  }, timeoutMs);

  try {
    rawSock = net.connect({ host: proxy.host, port: proxy.port });
    await new Promise<void>((resolve, reject) => {
      rawSock.once('connect', () => resolve());
      rawSock.once('error', (e: any) => reject(e));
    });
    const reader = new SockReader(rawSock);

    // SOCKS5 greeting
    stage = 'socks-greeting';
    const hasAuth = !!(proxy.username || proxy.password);
    await writeAll(rawSock, hasAuth ? new Uint8Array([5, 2, 0, 2]) : new Uint8Array([5, 1, 0]));
    const greet = await reader.readN(2);
    if (greet[0] !== 5) throw new Error('SOCKS5 版本错误');
    if (greet[1] === 2) {
      if (!proxy.username) throw new Error('SOCKS5 需要认证但未配置用户名');
      const u = new TextEncoder().encode(proxy.username);
      const p = new TextEncoder().encode(proxy.password || '');
      const auth = new Uint8Array(3 + u.length + p.length);
      auth[0] = 1;
      auth[1] = u.length;
      auth.set(u, 2);
      auth[2 + u.length] = p.length;
      auth.set(p, 3 + u.length);
      await writeAll(rawSock, auth);
      const ar = await reader.readN(2);
      if (ar[1] !== 0) throw new Error(`SOCKS5 认证失败(${ar[1]})`);
    } else if (greet[1] !== 0) {
      throw new Error(`SOCKS5 无可接受认证方式(${greet[1]})`);
    }

    // SOCKS5 CONNECT
    stage = 'socks-connect';
    const hostB = new TextEncoder().encode(targetHost);
    const creq = new Uint8Array(5 + hostB.length + 2);
    creq[0] = 5;
    creq[1] = 1;
    creq[2] = 0;
    creq[3] = 3;
    creq[4] = hostB.length;
    creq.set(hostB, 5);
    creq[5 + hostB.length] = 443 >> 8;
    creq[6 + hostB.length] = 443 & 0xff;
    await writeAll(rawSock, creq);
    const cr = await reader.readN(4);
    if (cr[0] !== 5) throw new Error('SOCKS5 连接响应版本错误');
    if (cr[1] !== 0) throw new Error(`SOCKS5 CONNECT 失败(${cr[1]})`);
    const atyp = cr[3];
    if (atyp === 1) await reader.readN(4 + 2);
    else if (atyp === 3) {
      const l = await reader.readN(1);
      await reader.readN(l[0] + 2);
    } else if (atyp === 4) await reader.readN(16 + 2);
    else throw new Error('SOCKS5 地址类型错误');

    // 释放原 socket 上的监听，交给 tls 接管
    reader.detach();
    rawSock.removeAllListeners?.('data');
    rawSock.removeAllListeners?.('end');
    rawSock.removeAllListeners?.('close');
    rawSock.removeAllListeners?.('error');

    // TLS 升级（servername 指定 SNI）
    stage = 'tls-upgrade';
    tlsSock = tls.connect({
      socket: rawSock,
      servername: targetHost,
      host: targetHost,
      rejectUnauthorized: false,
    });
    await new Promise<void>((resolve, reject) => {
      tlsSock.once('secureConnect', () => resolve());
      tlsSock.once('error', (e: any) => reject(e));
    });
    const tlsReader = new SockReader(tlsSock);

    // HTTP 请求
    stage = 'http-write';
    const hdrs: Record<string, string> = {
      Host: targetHost,
      'Accept-Encoding': 'identity',
      Connection: 'close',
      ...reqHeaders,
    };
    const bodyBytes = reqBody !== undefined ? new TextEncoder().encode(reqBody) : new Uint8Array(0);
    if (reqBody !== undefined && !Object.keys(hdrs).some((k) => k.toLowerCase() === 'content-length')) {
      hdrs['Content-Length'] = String(bodyBytes.length);
    }
    let head = `${method} ${path} HTTP/1.1\r\n`;
    for (const [k, v] of Object.entries(hdrs)) head += `${k}: ${v}\r\n`;
    head += '\r\n';
    await writeAll(tlsSock, new TextEncoder().encode(head));
    if (bodyBytes.length) await writeAll(tlsSock, bodyBytes);

    // 读响应头
    stage = 'http-read-header';
    const headBytes = await tlsReader.readUntil(CRLF2);
    const headText = new TextDecoder('latin1').decode(headBytes);
    const lines = headText.split('\r\n');
    const m = /HTTP\/\d\.\d\s+(\d+)/.exec(lines[0] || '');
    const status = m ? parseInt(m[1], 10) : 0;
    const headers: Array<[string, string]> = [];
    for (let i = 1; i < lines.length; i++) {
      const line = lines[i];
      if (!line) continue;
      const idx = line.indexOf(':');
      if (idx > 0) headers.push([line.slice(0, idx).trim().toLowerCase(), line.slice(idx + 1).trim()]);
    }

    // 读响应体
    stage = 'http-read-body';
    const te = headers.find(([k]) => k === 'transfer-encoding')?.[1]?.toLowerCase() || '';
    const cl = headers.find(([k]) => k === 'content-length')?.[1];
    let outBytes: Uint8Array;
    if (te.includes('chunked')) {
      outBytes = await readChunked(new ByteReaderFromSock(tlsReader));
    } else if (cl !== undefined) {
      const n = parseInt(cl, 10);
      outBytes = n > 0 ? await tlsReader.readN(n) : new Uint8Array(0);
    } else {
      outBytes = await tlsReader.readRest();
    }
    return { status, headers, body: new TextDecoder().decode(outBytes) };
  } catch (e) {
    throw new Error(`[node:${stage}] ${e instanceof Error ? e.message : String(e)}`);
  } finally {
    clearTimeout(timer);
    try {
      tlsSock?.destroy();
    } catch {
      /* ignore */
    }
    try {
      rawSock?.destroy();
    } catch {
      /* ignore */
    }
  }
}

// 让 readChunked 可复用于 SockReader（提供与 ByteReader 相同的接口）
class ByteReaderFromSock {
  constructor(private r: SockReader) {}
  readN(n: number) {
    return this.r.readN(n);
  }
  readUntil(n: Uint8Array) {
    return this.r.readUntil(n);
  }
  readRest() {
    return this.r.readRest();
  }
}

/** 直连目标 443，用 startTls 发 HTTP 请求并解析完整响应（body+headers） */
export async function directTlsRequest(
  host: string,
  path: string,
  method = 'GET',
  reqHeaders: Record<string, string> = {},
  sni?: string,
  timeoutMs = 25000,
): Promise<HttpResult & { rawHead: string }> {
  const sock = connect({ hostname: host, port: 443 }, { secureTransport: 'starttls', allowHalfOpen: false });
  const timer = setTimeout(() => { try { sock.close(); } catch {} }, timeoutMs);
  try {
    const tls = sock.startTls({ expectedServerHostname: sni || host });
    const w = tls.writable.getWriter();
    const r = new ByteReader(tls.readable);
    const hdrs: Record<string, string> = {
      Host: host,
      'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
      Accept: 'application/json, text/plain, */*',
      'Accept-Encoding': 'identity',
      Connection: 'close',
      ...reqHeaders,
    };
    let head = `${method} ${path} HTTP/1.1\r\n`;
    for (const [k, v] of Object.entries(hdrs)) head += `${k}: ${v}\r\n`;
    head += '\r\n';
    await w.write(new TextEncoder().encode(head));

    const headBytes = await r.readUntil(CRLF2);
    const headText = new TextDecoder('latin1').decode(headBytes);
    const lines = headText.split('\r\n');
    // 找状态行（TLS 层可能有前缀字节，用非锚定匹配）
    let statusIdx = 0;
    for (let i = 0; i < lines.length; i++) {
      if (/HTTP\/\d\.\d\s+\d+/.test(lines[i])) { statusIdx = i; break; }
    }
    const m = /HTTP\/\d\.\d\s+(\d+)/.exec(lines[statusIdx] || '');
    const status = m ? parseInt(m[1], 10) : 0;
    const headers: Array<[string, string]> = [];
    for (let i = statusIdx + 1; i < lines.length; i++) {
      const line = lines[i];
      if (!line) continue;
      const idx = line.indexOf(':');
      if (idx > 0) headers.push([line.slice(0, idx).trim().toLowerCase(), line.slice(idx + 1).trim()]);
    }
    const te = headers.find(([k]) => k === 'transfer-encoding')?.[1]?.toLowerCase() || '';
    const cl = headers.find(([k]) => k === 'content-length')?.[1];
    let bodyBytes: Uint8Array;
    if (te.includes('chunked')) {
      bodyBytes = await readChunked(r);
    } else if (cl !== undefined) {
      const n = parseInt(cl, 10);
      bodyBytes = n > 0 ? await r.readN(n) : new Uint8Array(0);
    } else {
      bodyBytes = await r.readRest();
    }
    return { status, headers, body: new TextDecoder().decode(bodyBytes), rawHead: lines[statusIdx] || '' };
  } finally {
    clearTimeout(timer);
    try { sock.close(); } catch {}
  }
}

/** 诊断别名 */
export async function directTlsGet(host: string, path: string, sni?: string): Promise<{ status: number; head: string; body: string }> {
  const r = await directTlsRequest(host, path, 'GET', {}, sni);
  return { status: r.status, head: r.rawHead, body: r.body };
}
