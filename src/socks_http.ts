/**
 * 直连 TLS 的 HTTP 请求（Cloudflare Workers TCP Socket）。
 * 用途：Worker fetch 出口 IP 被 B站 412 风控；TCP socket 出口 IP 不同，能正常访问 B站。
 */
import { connect } from 'cloudflare:sockets';

export interface HttpResult {
  status: number;
  headers: Array<[string, string]>;
  body: string;
}

const CRLF2 = new Uint8Array([13, 10, 13, 10]);
const CRLF = new Uint8Array([13, 10]);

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

class ByteReader {
  private reader: ReadableStreamDefaultReader<Uint8Array>;
  private buf = new Uint8Array(0);
  private ended = false;

  constructor(stream: ReadableStream<Uint8Array>) {
    this.reader = stream.getReader();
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

async function readChunked(reader: ByteReader): Promise<Uint8Array> {
  const chunks: Uint8Array[] = [];
  let total = 0;
  while (true) {
    const line = await reader.readUntil(CRLF);
    const lenStr = new TextDecoder().decode(line.slice(0, -2)).trim().split(';')[0];
    const size = parseInt(lenStr, 16);
    if (!Number.isFinite(size)) throw new Error('chunked 分块大小无效');
    if (size === 0) {
      try {
        const t = await reader.readUntil(CRLF);
        if (t.length > 2) await reader.readUntil(CRLF);
      } catch {
        /* ignore */
      }
      break;
    }
    const chunk = await reader.readN(size);
    chunks.push(chunk);
    total += size;
    await reader.readN(2);
  }
  const out = new Uint8Array(total);
  let off = 0;
  for (const c of chunks) {
    out.set(c, off);
    off += c.length;
  }
  return out;
}

/** 直连目标 443，用 startTls 发 HTTP 请求并解析完整响应 */
export async function directTlsRequest(
  host: string,
  path: string,
  method = 'GET',
  reqHeaders: Record<string, string> = {},
  sni?: string,
  timeoutMs = 25000,
): Promise<HttpResult> {
  const sock = connect({ hostname: host, port: 443 }, { secureTransport: 'starttls', allowHalfOpen: false });
  const timer = setTimeout(() => {
    try {
      sock.close();
    } catch {
      /* ignore */
    }
  }, timeoutMs);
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
    let statusIdx = 0;
    for (let i = 0; i < lines.length; i++) {
      if (/HTTP\/\d\.\d\s+\d+/.test(lines[i])) {
        statusIdx = i;
        break;
      }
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
    return { status, headers, body: new TextDecoder().decode(bodyBytes) };
  } finally {
    clearTimeout(timer);
    try {
      sock.close();
    } catch {
      /* ignore */
    }
  }
}
