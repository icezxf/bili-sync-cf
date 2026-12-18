/**
 * bili-sync-cf Worker 入口
 * 前端：视频源/设置/云盘/状态管理页（bili-sync-up 风格）
 * 后端重活：GitHub Actions 负责下载+上传移动云盘
 */
import { qrStart, qrPoll } from "./qr139";
import { biliQrGenerate, biliQrPoll } from "./qr_bili";
import type { SocksProxy } from "./socks_http";
import { makeToken, verifyToken, bearer } from "./auth";

export interface Env {
  DB: D1Database;
  APP_TITLE: string;
}

const DEFAULT_PASSWORD = "admin123";


/** 读取B站扫码 SOCKS5 代理配置（settings: bili_socks5_*） */
async function getBiliSocksProxy(env: Env): Promise<SocksProxy | undefined> {
  const rows = await env.DB.prepare(
    "SELECT key,value FROM settings WHERE key IN ('bili_socks5_host','bili_socks5_port','bili_socks5_user','bili_socks5_pass')"
  ).all();
  const map: Record<string, string> = {};
  for (const r of rows.results as any[]) {
    let v = r.value;
    try { v = JSON.parse(v); } catch { /* raw */ }
    map[r.key] = String(v ?? '');
  }
  const host = (map['bili_socks5_host'] || '').trim();
  if (!host) return undefined;
  const port = parseInt((map['bili_socks5_port'] || '1080').trim(), 10) || 1080;
  return {
    host,
    port,
    username: map['bili_socks5_user'] || '',
    password: map['bili_socks5_pass'] || '',
  };
}

async function getPassword(env: Env): Promise<string> {
  const row = await env.DB.prepare("SELECT value FROM settings WHERE key='admin_password'").first<{ value: string }>();
  if (!row) return DEFAULT_PASSWORD;
  try { return JSON.parse(row.value) || DEFAULT_PASSWORD; } catch { return row.value || DEFAULT_PASSWORD; }
}

function json(data: unknown, status = 200): Response {
  return new Response(JSON.stringify(data), {
    status,
    headers: { "Content-Type": "application/json; charset=utf-8" },
  });
}

function now(): string {
  return new Date().toISOString().replace("T", " ").slice(0, 19);
}

export default {
  async fetch(request: Request, env: Env): Promise<Response> {
    const url = new URL(request.url);
    const path = url.pathname;
    const method = request.method;

    // ===== API =====
    if (path.startsWith("/api/")) {
      // 登录接口免鉴权
      if (path === "/api/login" && method === "POST") {
        try {
          const body = await request.json() as any;
          const pwd = await getPassword(env);
          if ((body.password || "") !== pwd) return json({ success: false, error: "密码错误" }, 401);
          return json({ success: true, token: await makeToken(pwd) });
        } catch (e) { return json({ success: false, error: String(e) }, 500); }
      }
      // 校验 token
      const pwd = await getPassword(env);
      if (!(await verifyToken(bearer(request), pwd))) {
        return json({ success: false, error: "未登录或已过期", unauthorized: true }, 401);
      }
      try {
        return await handleApi(request, env, path, method, url);
      } catch (e) {
        return json({ success: false, error: String(e) }, 500);
      }
    }

    // ===== 静态页面 =====
    if (path === "/" || path === "/index.html") {
      return new Response(INDEX_HTML, {
        headers: { "Content-Type": "text/html; charset=utf-8" },
      });
    }
    return new Response("Not Found", { status: 404 });
  },
} satisfies ExportedHandler<Env>;

async function handleApi(request: Request, env: Env, path: string, method: string, url: URL): Promise<Response> {
  const db = env.DB;

  // 视频源列表
  if (path === "/api/sources" && method === "GET") {
    const { results } = await db.prepare("SELECT * FROM sources ORDER BY id").all();
    return json({ success: true, data: results });
  }
  // 添加/更新视频源
  if (path === "/api/sources" && method === "POST") {
    const body = await request.json() as any;
    const hasId = body.id !== undefined && body.id !== null;
    if (!hasId && (!body.type || !body.name)) return json({ success: false, error: "缺少 type/name" }, 400);
    // 源字段（对齐 bili-sync-up），bool 转 0/1
    const cols = ['name','enabled','source_id','path','cloud_dir','property','scan_deleted_videos','scan_deleted_once',
      'keyword_filters','blacklist_keywords','whitelist_keywords','min_duration','max_duration',
      'download_subtitle','download_danmaku','audio_only','flat_folder','ai_rename','ai_rename_prompt','season_structure',
      'ai_subtitle_language','generate_image_post_video','published_after','published_before','audio_only_m4a_only','subtitle_language'];
    const boolCols = new Set(['enabled','scan_deleted_videos','scan_deleted_once','download_subtitle','download_danmaku','audio_only','flat_folder','ai_rename','season_structure','generate_image_post_video','audio_only_m4a_only']);
    // 未传字段用 schema 默认值（对齐 bili-sync-up），避免 undefined→0
    const defaults: Record<string, any> = {
      enabled: 1, scan_deleted_videos: 0, scan_deleted_once: 0,
      download_subtitle: 1, download_danmaku: 1, audio_only: 0, flat_folder: 0,
      ai_rename: 0, season_structure: 1, generate_image_post_video: 0, audio_only_m4a_only: 0,
      path: '', cloud_dir: '', property: {}, keyword_filters: '', blacklist_keywords: '', whitelist_keywords: '',
      min_duration: 0, max_duration: 0, ai_rename_prompt: '', ai_subtitle_language: 'zh-CN',
      published_after: '', published_before: '', subtitle_language: '', source_id: '',
    };
    const vals = cols.map(c => {
      let v = body[c];
      if (v === undefined || v === null) v = defaults[c];
      if (boolCols.has(c)) v = v ? 1 : 0;
      if (c === 'property') return JSON.stringify(v || {});
      if (typeof v === 'string') return v;
      if (typeof v === 'number') return v;
      return boolCols.has(c) ? 0 : '';
    });
    if (hasId) {
      const sets = cols.map(c => `${c}=?`).join(',');
      await db.prepare(`UPDATE sources SET ${sets},updated_at=? WHERE id=?`).bind(...vals, now(), body.id).run();
    } else {
      const ins = ['type', ...cols];
      const placeholders = ins.map(() => '?').join(',');
      await db.prepare(`INSERT INTO sources (${ins.join(',')},created_at,updated_at) VALUES (${placeholders},?,?)`).bind(body.type, ...vals, now(), now()).run();
    }
    return json({ success: true });
  }
  // 删除视频源
  if (path.startsWith("/api/sources/") && method === "DELETE") {
    const id = path.split("/")[3];
    await db.prepare("DELETE FROM sources WHERE id=?").bind(id).run();
    return json({ success: true });
  }

  // 修改登录密码
  if (path === "/api/password" && method === "POST") {
    const body = await request.json() as any;
    const newPwd = (body.password || "").trim();
    if (!newPwd) return json({ success: false, error: "密码不能为空" }, 400);
    await db.prepare(
      `INSERT INTO settings(key,value,updated_at) VALUES('admin_password',?,?)
       ON CONFLICT(key) DO UPDATE SET value=excluded.value,updated_at=excluded.updated_at`
    ).bind(JSON.stringify(newPwd), now()).run();
    return json({ success: true, token: await makeToken(newPwd), message: "密码已修改，请用新密码重新登录" });
  }

  // 设置读写
  if (path === "/api/settings" && method === "GET") {
    const { results } = await db.prepare("SELECT key,value FROM settings").all();
    const obj: Record<string, unknown> = {};
    for (const r of results as any[]) {
      try { obj[r.key] = JSON.parse(r.value); } catch { obj[r.key] = r.value; }
    }
    return json({ success: true, data: obj });
  }
  if (path === "/api/settings" && method === "POST") {
    const body = await request.json() as Record<string, unknown>;
    for (const [k, v] of Object.entries(body)) {
      await db.prepare(
        `INSERT INTO settings(key,value,updated_at) VALUES(?,?,?)
         ON CONFLICT(key) DO UPDATE SET value=excluded.value,updated_at=excluded.updated_at`
      ).bind(k, JSON.stringify(v), now()).run();
    }
    return json({ success: true });
  }

  // B站扫码登录
  if (path === "/api/bili/qr/start" && method === "POST") {
    const proxy = await getBiliSocksProxy(env);
    const r = await biliQrGenerate(proxy);
    return json({ success: true, token: r.token, qr_url: r.qr_url, message: "请用 B站 App 扫码", viaProxy: !!proxy });
  }
  if (path === "/api/bili/qr/poll" && method === "POST") {
    const body = await request.json() as any;
    const proxy = await getBiliSocksProxy(env);
    const r = await biliQrPoll(body.token || "", proxy);
    if (r.status === "success" && r.credential) {
      const entries = Object.entries(r.credential).filter(([k, v]) => k && v);
      for (const [k, v] of entries) {
        await db.prepare(
          `INSERT INTO settings(key,value,updated_at) VALUES(?,?,?)
           ON CONFLICT(key) DO UPDATE SET value=excluded.value,updated_at=excluded.updated_at`
        ).bind(k, JSON.stringify(v), now()).run();
      }
    }
    return json({ success: true, ...r });
  }

  // 诊断：完整 SOCKS5 + tls.connect({socket}) 分步
  if (path === "/api/diag/nodesocks" && method === "GET") {
    const target = url.searchParams.get("host") || "passport.bilibili.com";
    const rpath = url.searchParams.get("path") || "/";
    const proxy = await getBiliSocksProxy(env);
    if (!proxy) return json({ success: false, error: "no proxy config" });
    const steps: string[] = [];
    try {
      // @ts-ignore
      const net: any = await import('node:net');
      // @ts-ignore
      const tls: any = await import('node:tls');
      const result: any = await new Promise((resolve) => {
        const done = (ok: boolean, extra: any) => resolve({ ok, steps, ...extra });
        const to = setTimeout(() => done(false, { step: 'timeout' }), 15000);
        let sock: any;
        try {
          sock = net.connect({ host: proxy.host, port: proxy.port });
        } catch (e) { clearTimeout(to); return done(false, { step: 'net-sync', error: String(e) }); }
        let buf = new Uint8Array(0);
        const waiters: Array<() => void> = [];
        const wake = () => { const w = waiters.slice(); waiters.length = 0; w.forEach((f) => f()); };
        sock.on('data', (d: any) => { const b = d instanceof Uint8Array ? d : new Uint8Array(d); const m = new Uint8Array(buf.length + b.length); m.set(buf); m.set(b, buf.length); buf = m; wake(); });
        sock.on('error', (e: any) => { clearTimeout(to); done(false, { step: 'sock-error', error: String(e) }); });
        const readN = async (n: number): Promise<Uint8Array> => {
          while (buf.length < n) { if (sock.destroyed) throw new Error('closed'); await new Promise<void>((r) => waiters.push(r)); }
          const out = buf.slice(0, n); buf = buf.slice(n); return out;
        };
        (async () => {
          steps.push('net-connected-wait');
          await new Promise<void>((res, rej) => { sock.once('connect', () => res()); sock.once('error', (e: any) => rej(e)); });
          steps.push('tcp-ok');
          const u = new TextEncoder().encode(proxy.username || '');
          const pw = new TextEncoder().encode(proxy.password || '');
          sock.write(new Uint8Array([5, 2, 0, 2]));
          let g = await readN(2); steps.push('greet-' + g[1]);
          if (g[1] === 2) {
            const auth = new Uint8Array(3 + u.length + pw.length);
            auth[0] = 1; auth[1] = u.length; auth.set(u, 2); auth[2 + u.length] = pw.length; auth.set(pw, 3 + u.length);
            sock.write(auth);
            const ar = await readN(2); steps.push('auth-' + ar[1]);
          }
          const hb = new TextEncoder().encode(target);
          const req = new Uint8Array(5 + hb.length + 2);
          req[0] = 5; req[1] = 1; req[2] = 0; req[3] = 3; req[4] = hb.length; req.set(hb, 5);
          req[5 + hb.length] = 443 >> 8; req[6 + hb.length] = 443 & 0xff;
          sock.write(req);
          const cr = await readN(4); steps.push('socks-connect-' + cr[1]);
          const atyp = cr[3];
          if (atyp === 1) await readN(6);
          else if (atyp === 3) { const l = await readN(1); await readN(l[0] + 2); }
          else if (atyp === 4) await readN(18);
          steps.push('socks-done');
          // detach listeners
          sock.removeAllListeners?.('data');
          sock.removeAllListeners?.('error');
          let ts: any;
          try {
            ts = tls.connect({ socket: sock, servername: target, host: target, rejectUnauthorized: false });
          } catch (e) { clearTimeout(to); return done(false, { step: 'tls-sync', error: String(e) }); }
          ts.on('error', (e: any) => { clearTimeout(to); done(false, { step: 'tls-error', error: String(e) }); });
          ts.once('secureConnect', () => {
            steps.push('tls-secure');
            clearTimeout(to);
            try { ts.destroy(); sock.destroy(); } catch {}
            done(true, {});
          });
        })().catch((e) => { clearTimeout(to); done(false, { step: 'async-error', error: String(e) }); });
      });
      return json({ success: true, ...result });
    } catch (e) {
      return json({ success: false, error: String(e), steps });
    }
  }

  // 诊断：node:net / node:tls 分步连接
  if (path === "/api/diag/nodeconn" && method === "GET") {
    const host = url.searchParams.get("host") || "example.com";
    const port = Number(url.searchParams.get("port") || "443");
    const useTls = url.searchParams.get("tls") !== "0";
    const servername = url.searchParams.get("servername") || host;
    try {
      // @ts-ignore
      const net: any = await import('node:net');
      // @ts-ignore
      const tls: any = await import('node:tls');
      const result: any = await new Promise((resolve) => {
        const steps: string[] = [];
        const done = (ok: boolean, extra: any) => resolve({ ok, steps, ...extra });
        let sock: any;
        try {
          sock = net.connect({ host, port });
        } catch (e) {
          return done(false, { error: String(e), step: 'connect-sync' });
        }
        steps.push('connected-called');
        const to = setTimeout(() => { try { sock?.destroy(); } catch {} done(false, { step: 'timeout' }); }, 12000);
        sock.on('error', (e: any) => { clearTimeout(to); done(false, { step: 'socket-error', error: String(e) }); });
        sock.on('connect', () => {
          steps.push('tcp-connected');
          if (!useTls) { clearTimeout(to); try { sock.destroy(); } catch {} return done(true, {}); }
          try {
            const ts = tls.connect({ socket: sock, servername, host: servername, rejectUnauthorized: false });
            ts.on('error', (e: any) => { clearTimeout(to); done(false, { step: 'tls-error', error: String(e) }); });
            ts.on('secureConnect', () => { steps.push('tls-secure'); clearTimeout(to); try { ts.destroy(); } catch {} done(true, {}); });
          } catch (e) {
            clearTimeout(to); done(false, { step: 'tls-sync', error: String(e) });
          }
        });
      });
      return json({ success: true, ...result });
    } catch (e) {
      return json({ success: false, error: String(e) });
    }
  }

  // 诊断：直连 startTls 测试 SNI
  if (path === "/api/diag/directtls" && method === "GET") {
    const host = url.searchParams.get("host") || "www.baidu.com";
    const sni = url.searchParams.get("sni") || undefined;
    const dpath = url.searchParams.get("path") || "/";
    try {
      const { directTlsGet } = await import("./socks_http");
      const r = await directTlsGet(host, dpath, sni);
      return json({ success: true, ...r });
    } catch (e) {
      return json({ success: false, error: String(e) });
    }
  }

  // 诊断：node:tls 可用性
  if (path === "/api/diag/nodessl" && method === "GET") {
    try {
      // @ts-ignore
      const net: any = await import('node:net');
      // @ts-ignore
      const tls: any = await import('node:tls');
      return json({ success: true, net: Object.keys(net).slice(0, 12), tls: Object.keys(tls).slice(0, 12) });
    } catch (e) {
      return json({ success: false, error: String(e) });
    }
  }

  // 诊断：经 SOCKS5 代理请求任意 host（排障用）
  if (path === "/api/diag/socks" && method === "GET") {
    const host = url.searchParams.get("host") || "passport.bilibili.com";
    const rpath = url.searchParams.get("path") || "/";
    const proxy = await getBiliSocksProxy(env);
    if (!proxy) return json({ success: false, error: "未配置 bili_socks5_host" });
    try {
      const { socks5HttpRequestNode } = await import("./socks_http");
      const r = await socks5HttpRequestNode(proxy, host, "GET", rpath, { "User-Agent": "Mozilla/5.0", "Referer": "https://www.bilibili.com/" });
      return json({ success: true, status: r.status, headers: r.headers.slice(0, 20), body: r.body.slice(0, 500) });
    } catch (e) {
      return json({ success: false, error: String(e) });
    }
  }

  // 移动云盘扫码登录
  if (path === "/api/qr/start" && method === "POST") {
    const r = qrStart();
    return json({ success: true, token: r.token, qr_url: r.qr_url, message: "请用移动云盘 App 扫码", expires_in: r.expires_in });
  }
  if (path === "/api/qr/poll" && method === "POST") {
    const body = await request.json() as any;
    const r = await qrPoll(body.token || "");
    if (r.status === "success" && r.authorization) {
      await db.prepare(
        `INSERT INTO settings(key,value,updated_at) VALUES('mobile139_auth',?,?)
         ON CONFLICT(key) DO UPDATE SET value=excluded.value,updated_at=excluded.updated_at`
      ).bind(JSON.stringify(r.authorization), now()).run();
    }
    return json({ success: true, ...r });
  }

  // 同步状态 / 记录
  if (path === "/api/jobs" && method === "GET") {
    const { results } = await db.prepare("SELECT * FROM sync_jobs ORDER BY id DESC LIMIT 30").all();
    return json({ success: true, data: results });
  }

  // 触发同步：往 D1 插一条 pending 任务，Actions 定时轮询并执行（无需 GitHub token）
  if (path === "/api/sync/trigger" && method === "POST") {
    await db.prepare("INSERT INTO sync_jobs(status,trigger,started_at) VALUES('pending','manual',?)").bind(now()).run();
    return json({ success: true, message: "同步任务已排队，将在下次 Actions 运行时执行" });
  }

  // Actions 回写状态
  if (path === "/api/sync/report" && method === "POST") {
    const body = await request.json() as any;
    await db.prepare(
      "UPDATE sync_jobs SET status=?,finished_at=?,summary=?,error=? WHERE id=(SELECT id FROM sync_jobs WHERE status IN ('pending','running') ORDER BY id DESC LIMIT 1)"
    ).bind(body.status || "success", now(), JSON.stringify(body.summary || {}), body.error || null).run();
    return json({ success: true });
  }

  // 云盘映射（只读）
  if (path === "/api/cloud-files" && method === "GET") {
    const { results } = await db.prepare("SELECT * FROM cloud_files ORDER BY id DESC LIMIT 100").all();
    return json({ success: true, data: results });
  }

  // 日志查询
  if (path === "/api/logs" && method === "GET") {
    const limit = Math.min(Number(url.searchParams.get("limit")) || 200, 1000);
    const level = url.searchParams.get("level");
    const sql = level
      ? "SELECT * FROM sync_logs WHERE level=? ORDER BY id DESC LIMIT ?"
      : "SELECT * FROM sync_logs ORDER BY id DESC LIMIT ?";
    const stmt = level ? db.prepare(sql).bind(level, limit) : db.prepare(sql).bind(limit);
    const { results } = await stmt.all();
    return json({ success: true, data: results });
  }
  // Actions 写日志
  if (path === "/api/logs" && method === "POST") {
    const body = await request.json() as any;
    const items = Array.isArray(body) ? body : [body];
    for (const it of items) {
      if (!it.message) continue;
      await db.prepare("INSERT INTO sync_logs(level,job_id,message,created_at) VALUES(?,?,?,?)")
        .bind(it.level || "info", it.job_id || null, String(it.message).slice(0, 2000), now()).run();
    }
    // 保留最近 2000 条
    await db.prepare("DELETE FROM sync_logs WHERE id NOT IN (SELECT id FROM sync_logs ORDER BY id DESC LIMIT 2000)").run();
    return json({ success: true });
  }

  // 视频列表（已同步项，可按源/平台筛选）
  if (path === "/api/videos" && method === "GET") {
    const sid = url.searchParams.get("source_id");
    const q = url.searchParams.get("q") || "";
    let sql = `SELECT i.*, s.name AS source_name, s.type AS source_type
               FROM synced_items i LEFT JOIN sources s ON i.source_id=s.id WHERE 1=1`;
    const binds: any[] = [];
    if (sid) { sql += " AND i.source_id=?"; binds.push(sid); }
    if (q) { sql += " AND i.title LIKE ?"; binds.push(`%${q}%`); }
    sql += " ORDER BY i.id DESC LIMIT 500";
    const { results } = await db.prepare(sql).bind(...binds).all();
    return json({ success: true, data: results });
  }
  // 删除单个已同步视频（清记录+云盘映射由下次反向同步处理）
  if (path.startsWith("/api/videos/") && method === "DELETE") {
    const id = path.split("/")[3];
    await db.prepare("DELETE FROM synced_items WHERE id=?").bind(id).run();
    return json({ success: true });
  }

  // 数据库管理：统计
  if (path === "/api/db/stats" && method === "GET") {
    const [sources, videos, files, jobs, logs] = await Promise.all([
      db.prepare("SELECT count(*) c FROM sources").first<{ c: number }>(),
      db.prepare("SELECT count(*) c FROM synced_items").first<{ c: number }>(),
      db.prepare("SELECT count(*) c FROM cloud_files").first<{ c: number }>(),
      db.prepare("SELECT count(*) c FROM sync_jobs").first<{ c: number }>(),
      db.prepare("SELECT count(*) c FROM sync_logs").first<{ c: number }>(),
    ]);
    return json({ success: true, data: {
      sources: sources?.c || 0, videos: videos?.c || 0, files: files?.c || 0,
      jobs: jobs?.c || 0, logs: logs?.c || 0,
    } });
  }
  // 数据库管理：清理
  if (path === "/api/db/clean" && method === "POST") {
    const body = await request.json() as any;
    const what = body.what || "";
    let n = 0;
    if (what === "logs") {
      await db.prepare("DELETE FROM sync_logs").run();
    } else if (what === "jobs") {
      await db.prepare("DELETE FROM sync_jobs").run();
    } else if (what === "orphan_files") {
      // 清理 synced_items 里已无对应源的孤儿记录
      const r = await db.prepare("DELETE FROM synced_items WHERE source_id NOT IN (SELECT id FROM sources)").run();
      n = r.success ? (r.meta?.changes || 0) : 0;
    } else if (what === "all") {
      await db.prepare("DELETE FROM sync_logs").run();
      await db.prepare("DELETE FROM sync_jobs").run();
      await db.prepare("DELETE FROM synced_items WHERE source_id NOT IN (SELECT id FROM sources)").run();
    } else {
      return json({ success: false, error: "未知清理项" }, 400);
    }
    return json({ success: true, cleaned: n, message: "清理完成" });
  }

  return json({ success: false, error: "Not Found" }, 404);
}

// ===== 前端页面（bili-sync-up 风格简化版）=====
const INDEX_HTML = `<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<title>Bili Sync CF</title><link rel="icon" href="data:image/svg+xml,%3Csvg%20xmlns%3D%22http%3A%2F%2Fwww.w3.org%2F2000%2Fsvg%22%20width%3D%2225%22%20height%3D%2224%22%20fill%3D%22none%22%20viewBox%3D%220%200%2025%2024%22%20id%3D%22bilibili%22%3E%3Crect%20width%3D%2224%22%20height%3D%2224%22%20x%3D%22.463%22%20fill%3D%22url%28%23paint0_linear_302_5217%29%22%20rx%3D%228%22%3E%3C%2Frect%3E%3Cpath%20fill%3D%22%23fff%22%20fill-rule%3D%22evenodd%22%20d%3D%22M8.74933%205.15976C8.53632%204.94675%208.19095%204.94675%207.97794%205.15976C7.76493%205.37277%207.76493%205.71814%207.97794%205.93115L9.41043%207.36363H6.18182C4.97684%207.36363%204%208.34047%204%209.54545V16.8182C4%2018.0232%204.97684%2019%206.18182%2019H7.45455V19.3636C7.45455%2019.6649%207.69876%2019.9091%208%2019.9091C8.30124%2019.9091%208.54545%2019.6649%208.54545%2019.3636V19H15.4545V19.3636C15.4545%2019.6649%2015.6988%2019.9091%2016%2019.9091C16.3012%2019.9091%2016.5455%2019.6649%2016.5455%2019.3636V19H17.8182C19.0232%2019%2020%2018.0232%2020%2016.8182V9.54545C20%208.34047%2019.0232%207.36363%2017.8182%207.36363H14.5896L16.022%205.93115C16.2351%205.71814%2016.2351%205.37277%2016.022%205.15976C15.809%204.94675%2015.4637%204.94675%2015.2507%205.15976L13.0689%207.34158C13.0617%207.34878%2013.0547%207.35614%2013.048%207.36363H10.952C10.9453%207.35614%2010.9383%207.34878%2010.9311%207.34158L8.74933%205.15976ZM5.81818%2010.2727C5.81818%209.67023%206.3066%209.18182%206.90909%209.18182H17.0909C17.6934%209.18182%2018.1818%209.67023%2018.1818%2010.2727V16.0909C18.1818%2016.6934%2017.6934%2017.1818%2017.0909%2017.1818H6.90909C6.3066%2017.1818%205.81818%2016.6934%205.81818%2016.0909V10.2727ZM13.6417%2012.4328L16.5508%2013.1601L16.9036%2011.7489L13.9945%2011.0217L13.6417%2012.4328ZM10.3582%2012.4328L7.44911%2013.1601L7.09633%2011.7489L10.0054%2011.0217L10.3582%2012.4328ZM12.4866%2015.1623C12.4231%2015.1108%2012.3765%2015.0596%2012.3468%2015.0225C12.2515%2014.9042%2012.1757%2014.7648%2012.1011%2014.6276C12.0677%2014.5663%2012.0345%2014.5053%2012%2014.4469C11.9655%2014.5053%2011.9324%2014.5663%2011.899%2014.6276C11.8244%2014.7648%2011.7485%2014.9041%2011.6532%2015.0225C11.6235%2015.0596%2011.5769%2015.1108%2011.5134%2015.1623C11.3883%2015.2636%2011.2015%2015.3636%2010.9393%2015.3636C10.8537%2015.3636%2010.7596%2015.307%2010.6612%2015.1607C10.6164%2015.094%2010.5823%2015.0248%2010.5592%2014.9708C10.5423%2014.9312%2010.5299%2014.8946%2010.5299%2014.8946L9.83423%2015.1068C9.84994%2015.1577%209.86943%2015.2075%209.89033%2015.2564C9.92551%2015.3388%209.98022%2015.4514%2010.0577%2015.5666C10.2039%2015.7839%2010.4886%2016.0909%2010.9393%2016.0909C11.4043%2016.0909%2011.7479%2015.9084%2011.9713%2015.7273C11.9811%2015.7193%2011.9907%2015.7114%2012%2015.7035C12.0094%2015.7114%2012.0189%2015.7193%2012.0287%2015.7273C12.2521%2015.9084%2012.5957%2016.0909%2013.0608%2016.0909C13.5114%2016.0909%2013.7961%2015.7839%2013.9423%2015.5666C14.0198%2015.4514%2014.0745%2015.3388%2014.1097%2015.2564C14.1306%2015.2075%2014.1501%2015.1577%2014.1658%2015.1068L13.4701%2014.8946C13.4701%2014.8946%2013.4577%2014.9312%2013.4409%2014.9708C13.4178%2015.0248%2013.3837%2015.094%2013.3389%2015.1607C13.2404%2015.307%2013.1464%2015.3636%2013.0608%2015.3636C12.7985%2015.3636%2012.6117%2015.2636%2012.4866%2015.1623Z%22%20clip-rule%3D%22evenodd%22%3E%3C%2Fpath%3E%3Cdefs%3E%3ClinearGradient%20id%3D%22paint0_linear_302_5217%22%20x1%3D%22.463%22%20x2%3D%2224.463%22%20y1%3D%2212%22%20y2%3D%2212%22%20gradientUnits%3D%22userSpaceOnUse%22%3E%3Cstop%20stop-color%3D%22%23ED6D6B%22%3E%3C%2Fstop%3E%3Cstop%20offset%3D%221%22%20stop-color%3D%22%23F0B076%22%3E%3C%2Fstop%3E%3C%2FlinearGradient%3E%3C%2Fdefs%3E%3C%2Fsvg%3E">
<style>
:root{--bg:#f6f8fa;--card:#fff;--text:#1f2328;--muted:#656d76;--border:#d0d7de;--primary:#0969da;--primary-bg:#ddf4ff;--danger:#cf222e;--success:#1a7f37;--shadow:0 1px 3px rgba(0,0,0,.06);--sidebar:#fff}
[data-theme=dark]{--bg:#0d1117;--card:#161b22;--text:#e6edf3;--muted:#8b949e;--border:#30363d;--primary:#4493f8;--primary-bg:#12283f;--danger:#f85149;--success:#3fb950;--shadow:0 1px 3px rgba(0,0,0,.3);--sidebar:#161b22}
*{box-sizing:border-box}html,body{margin:0;padding:0}body{background:var(--bg);color:var(--text);font:14px -apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif;-webkit-font-smoothing:antialiased}
.app{display:flex;min-height:100vh}.sidebar{width:210px;flex-shrink:0;background:var(--sidebar);border-right:1px solid var(--border);display:flex;flex-direction:column;position:sticky;top:0;height:100vh}
.brand{padding:20px 16px;font-size:16px;font-weight:700;border-bottom:1px solid var(--border);display:flex;align-items:center;gap:8px}
.nav{flex:1;padding:10px 8px;overflow-y:auto}.nav-item{display:flex;align-items:center;gap:9px;padding:9px 11px;border-radius:8px;cursor:pointer;color:var(--muted);margin-bottom:2px;user-select:none;font-size:13px}
.nav-item:hover{background:var(--bg)}.nav-item.active{background:var(--primary-bg);color:var(--primary);font-weight:600}
.nav-item .ico{font-size:15px;width:19px;text-align:center}.nav-sec{padding:12px 12px 4px;font-size:11px;color:var(--muted);text-transform:uppercase;letter-spacing:.5px}
.sidebar-footer{padding:12px;border-top:1px solid var(--border)}
.main{flex:1;min-width:0;padding:24px 28px;max-width:1100px}.topbar{display:none}
.page-head{margin-bottom:20px}.page-head h1{font-size:22px;margin:0 0 4px}.page-head p{color:var(--muted);margin:0;font-size:13px}
.card{background:var(--card);border:1px solid var(--border);border-radius:12px;padding:18px;margin-bottom:16px;box-shadow:var(--shadow)}
.card h2{font-size:15px;margin:0 0 14px;display:flex;align-items:center;gap:8px}
label{display:block;margin:12px 0 5px;color:var(--muted);font-size:13px}
input,select,textarea{width:100%;padding:9px 11px;border:1px solid var(--border);border-radius:8px;background:var(--bg);color:var(--text);font-size:14px;outline:none;font-family:inherit}
input:focus,select:focus,textarea:focus{border-color:var(--primary)}textarea{min-height:80px;resize:vertical}
input[type=checkbox]{width:auto;accent-color:var(--primary)}
button{padding:9px 16px;border:0;border-radius:8px;background:var(--primary);color:#fff;cursor:pointer;font-size:14px;font-weight:500}
button:hover{opacity:.9}button:disabled{opacity:.5;cursor:not-allowed}button.danger{background:var(--danger)}button.ghost{background:transparent;color:var(--text);border:1px solid var(--border)}
.row{display:flex;gap:10px;align-items:flex-end;flex-wrap:wrap}.row>*{flex:1;min-width:130px}.row .act{flex:0 0 auto}
table{width:100%;border-collapse:collapse;font-size:13px}td,th{padding:10px 8px;border-bottom:1px solid var(--border);text-align:left}th{color:var(--muted);font-weight:600}tr:last-child td{border-bottom:0}
.badge{display:inline-block;padding:2px 9px;border-radius:12px;font-size:12px;background:var(--primary-bg);color:var(--primary)}
.badge.ok{background:rgba(26,127,55,.12);color:var(--success)}.badge.bad{background:rgba(207,34,46,.12);color:var(--danger)}
.stat{display:flex;gap:16px;flex-wrap:wrap}.stat .box{flex:1;min-width:110px;background:var(--bg);border-radius:10px;padding:14px;text-align:center}
.stat .box b{display:block;font-size:22px;margin-bottom:2px}.stat .box span{color:var(--muted);font-size:12px}
.muted{color:var(--muted);font-size:12px}.hint{background:var(--bg);border-radius:8px;padding:10px 12px;margin:10px 0;font-size:12px;color:var(--muted)}
.qrbox{text-align:center;padding:16px}.qrbox img{max-width:220px;border:1px solid var(--border);border-radius:8px}
.tabbar{display:none}
@media(max-width:768px){
 .sidebar{display:none}.main{padding:16px 14px 90px;max-width:100%}
 .topbar{display:flex;align-items:center;justify-content:space-between;padding:14px 16px;background:var(--sidebar);border-bottom:1px solid var(--border);position:sticky;top:0;z-index:10}
 .topbar b{font-size:16px}.theme-btn{background:transparent;border:1px solid var(--border);color:var(--text);padding:6px 12px}
 .tabbar{display:flex;position:fixed;bottom:0;left:0;right:0;background:var(--sidebar);border-top:1px solid var(--border);z-index:20;padding-bottom:env(safe-area-inset-bottom)}
 .tabbar .tab{flex:1;text-align:center;padding:10px 2px;color:var(--muted);font-size:11px;cursor:pointer}.tabbar .tab.active{color:var(--primary);font-weight:600}
 .tabbar .tab .ico{display:block;font-size:19px;margin-bottom:2px}.page-head h1{font-size:19px}
 .row>*{min-width:100%}.stat .box{min-width:calc(50% - 8px)}
 .setlayout{display:block!important}.setnav{display:flex;gap:6px;overflow-x:auto;margin-bottom:12px;padding-bottom:4px}
 .setnav .nav-item{white-space:nowrap;padding:7px 12px;margin:0}
}
</style></head><body>
<div class="app">
<aside class="sidebar"><div class="brand"><img src="data:image/svg+xml,%3Csvg%20xmlns%3D%22http%3A%2F%2Fwww.w3.org%2F2000%2Fsvg%22%20width%3D%2225%22%20height%3D%2224%22%20fill%3D%22none%22%20viewBox%3D%220%200%2025%2024%22%20id%3D%22bilibili%22%3E%3Crect%20width%3D%2224%22%20height%3D%2224%22%20x%3D%22.463%22%20fill%3D%22url%28%23paint0_linear_302_5217%29%22%20rx%3D%228%22%3E%3C%2Frect%3E%3Cpath%20fill%3D%22%23fff%22%20fill-rule%3D%22evenodd%22%20d%3D%22M8.74933%205.15976C8.53632%204.94675%208.19095%204.94675%207.97794%205.15976C7.76493%205.37277%207.76493%205.71814%207.97794%205.93115L9.41043%207.36363H6.18182C4.97684%207.36363%204%208.34047%204%209.54545V16.8182C4%2018.0232%204.97684%2019%206.18182%2019H7.45455V19.3636C7.45455%2019.6649%207.69876%2019.9091%208%2019.9091C8.30124%2019.9091%208.54545%2019.6649%208.54545%2019.3636V19H15.4545V19.3636C15.4545%2019.6649%2015.6988%2019.9091%2016%2019.9091C16.3012%2019.9091%2016.5455%2019.6649%2016.5455%2019.3636V19H17.8182C19.0232%2019%2020%2018.0232%2020%2016.8182V9.54545C20%208.34047%2019.0232%207.36363%2017.8182%207.36363H14.5896L16.022%205.93115C16.2351%205.71814%2016.2351%205.37277%2016.022%205.15976C15.809%204.94675%2015.4637%204.94675%2015.2507%205.15976L13.0689%207.34158C13.0617%207.34878%2013.0547%207.35614%2013.048%207.36363H10.952C10.9453%207.35614%2010.9383%207.34878%2010.9311%207.34158L8.74933%205.15976ZM5.81818%2010.2727C5.81818%209.67023%206.3066%209.18182%206.90909%209.18182H17.0909C17.6934%209.18182%2018.1818%209.67023%2018.1818%2010.2727V16.0909C18.1818%2016.6934%2017.6934%2017.1818%2017.0909%2017.1818H6.90909C6.3066%2017.1818%205.81818%2016.6934%205.81818%2016.0909V10.2727ZM13.6417%2012.4328L16.5508%2013.1601L16.9036%2011.7489L13.9945%2011.0217L13.6417%2012.4328ZM10.3582%2012.4328L7.44911%2013.1601L7.09633%2011.7489L10.0054%2011.0217L10.3582%2012.4328ZM12.4866%2015.1623C12.4231%2015.1108%2012.3765%2015.0596%2012.3468%2015.0225C12.2515%2014.9042%2012.1757%2014.7648%2012.1011%2014.6276C12.0677%2014.5663%2012.0345%2014.5053%2012%2014.4469C11.9655%2014.5053%2011.9324%2014.5663%2011.899%2014.6276C11.8244%2014.7648%2011.7485%2014.9041%2011.6532%2015.0225C11.6235%2015.0596%2011.5769%2015.1108%2011.5134%2015.1623C11.3883%2015.2636%2011.2015%2015.3636%2010.9393%2015.3636C10.8537%2015.3636%2010.7596%2015.307%2010.6612%2015.1607C10.6164%2015.094%2010.5823%2015.0248%2010.5592%2014.9708C10.5423%2014.9312%2010.5299%2014.8946%2010.5299%2014.8946L9.83423%2015.1068C9.84994%2015.1577%209.86943%2015.2075%209.89033%2015.2564C9.92551%2015.3388%209.98022%2015.4514%2010.0577%2015.5666C10.2039%2015.7839%2010.4886%2016.0909%2010.9393%2016.0909C11.4043%2016.0909%2011.7479%2015.9084%2011.9713%2015.7273C11.9811%2015.7193%2011.9907%2015.7114%2012%2015.7035C12.0094%2015.7114%2012.0189%2015.7193%2012.0287%2015.7273C12.2521%2015.9084%2012.5957%2016.0909%2013.0608%2016.0909C13.5114%2016.0909%2013.7961%2015.7839%2013.9423%2015.5666C14.0198%2015.4514%2014.0745%2015.3388%2014.1097%2015.2564C14.1306%2015.2075%2014.1501%2015.1577%2014.1658%2015.1068L13.4701%2014.8946C13.4701%2014.8946%2013.4577%2014.9312%2013.4409%2014.9708C13.4178%2015.0248%2013.3837%2015.094%2013.3389%2015.1607C13.2404%2015.307%2013.1464%2015.3636%2013.0608%2015.3636C12.7985%2015.3636%2012.6117%2015.2636%2012.4866%2015.1623Z%22%20clip-rule%3D%22evenodd%22%3E%3C%2Fpath%3E%3Cdefs%3E%3ClinearGradient%20id%3D%22paint0_linear_302_5217%22%20x1%3D%22.463%22%20x2%3D%2224.463%22%20y1%3D%2212%22%20y2%3D%2212%22%20gradientUnits%3D%22userSpaceOnUse%22%3E%3Cstop%20stop-color%3D%22%23ED6D6B%22%3E%3C%2Fstop%3E%3Cstop%20offset%3D%221%22%20stop-color%3D%22%23F0B076%22%3E%3C%2Fstop%3E%3C%2FlinearGradient%3E%3C%2Fdefs%3E%3C%2Fsvg%3E" style="width:24px;height:24px;vertical-align:middle"> Bili Sync CF</div><nav class="nav" id="nav"></nav>
<div class="sidebar-footer"><button class="ghost" style="width:100%" onclick="toggleTheme()">🌓 切换主题</button></div></aside>
<div class="main"><div class="topbar"><b><img src="data:image/svg+xml,%3Csvg%20xmlns%3D%22http%3A%2F%2Fwww.w3.org%2F2000%2Fsvg%22%20width%3D%2225%22%20height%3D%2224%22%20fill%3D%22none%22%20viewBox%3D%220%200%2025%2024%22%20id%3D%22bilibili%22%3E%3Crect%20width%3D%2224%22%20height%3D%2224%22%20x%3D%22.463%22%20fill%3D%22url%28%23paint0_linear_302_5217%29%22%20rx%3D%228%22%3E%3C%2Frect%3E%3Cpath%20fill%3D%22%23fff%22%20fill-rule%3D%22evenodd%22%20d%3D%22M8.74933%205.15976C8.53632%204.94675%208.19095%204.94675%207.97794%205.15976C7.76493%205.37277%207.76493%205.71814%207.97794%205.93115L9.41043%207.36363H6.18182C4.97684%207.36363%204%208.34047%204%209.54545V16.8182C4%2018.0232%204.97684%2019%206.18182%2019H7.45455V19.3636C7.45455%2019.6649%207.69876%2019.9091%208%2019.9091C8.30124%2019.9091%208.54545%2019.6649%208.54545%2019.3636V19H15.4545V19.3636C15.4545%2019.6649%2015.6988%2019.9091%2016%2019.9091C16.3012%2019.9091%2016.5455%2019.6649%2016.5455%2019.3636V19H17.8182C19.0232%2019%2020%2018.0232%2020%2016.8182V9.54545C20%208.34047%2019.0232%207.36363%2017.8182%207.36363H14.5896L16.022%205.93115C16.2351%205.71814%2016.2351%205.37277%2016.022%205.15976C15.809%204.94675%2015.4637%204.94675%2015.2507%205.15976L13.0689%207.34158C13.0617%207.34878%2013.0547%207.35614%2013.048%207.36363H10.952C10.9453%207.35614%2010.9383%207.34878%2010.9311%207.34158L8.74933%205.15976ZM5.81818%2010.2727C5.81818%209.67023%206.3066%209.18182%206.90909%209.18182H17.0909C17.6934%209.18182%2018.1818%209.67023%2018.1818%2010.2727V16.0909C18.1818%2016.6934%2017.6934%2017.1818%2017.0909%2017.1818H6.90909C6.3066%2017.1818%205.81818%2016.6934%205.81818%2016.0909V10.2727ZM13.6417%2012.4328L16.5508%2013.1601L16.9036%2011.7489L13.9945%2011.0217L13.6417%2012.4328ZM10.3582%2012.4328L7.44911%2013.1601L7.09633%2011.7489L10.0054%2011.0217L10.3582%2012.4328ZM12.4866%2015.1623C12.4231%2015.1108%2012.3765%2015.0596%2012.3468%2015.0225C12.2515%2014.9042%2012.1757%2014.7648%2012.1011%2014.6276C12.0677%2014.5663%2012.0345%2014.5053%2012%2014.4469C11.9655%2014.5053%2011.9324%2014.5663%2011.899%2014.6276C11.8244%2014.7648%2011.7485%2014.9041%2011.6532%2015.0225C11.6235%2015.0596%2011.5769%2015.1108%2011.5134%2015.1623C11.3883%2015.2636%2011.2015%2015.3636%2010.9393%2015.3636C10.8537%2015.3636%2010.7596%2015.307%2010.6612%2015.1607C10.6164%2015.094%2010.5823%2015.0248%2010.5592%2014.9708C10.5423%2014.9312%2010.5299%2014.8946%2010.5299%2014.8946L9.83423%2015.1068C9.84994%2015.1577%209.86943%2015.2075%209.89033%2015.2564C9.92551%2015.3388%209.98022%2015.4514%2010.0577%2015.5666C10.2039%2015.7839%2010.4886%2016.0909%2010.9393%2016.0909C11.4043%2016.0909%2011.7479%2015.9084%2011.9713%2015.7273C11.9811%2015.7193%2011.9907%2015.7114%2012%2015.7035C12.0094%2015.7114%2012.0189%2015.7193%2012.0287%2015.7273C12.2521%2015.9084%2012.5957%2016.0909%2013.0608%2016.0909C13.5114%2016.0909%2013.7961%2015.7839%2013.9423%2015.5666C14.0198%2015.4514%2014.0745%2015.3388%2014.1097%2015.2564C14.1306%2015.2075%2014.1501%2015.1577%2014.1658%2015.1068L13.4701%2014.8946C13.4701%2014.8946%2013.4577%2014.9312%2013.4409%2014.9708C13.4178%2015.0248%2013.3837%2015.094%2013.3389%2015.1607C13.2404%2015.307%2013.1464%2015.3636%2013.0608%2015.3636C12.7985%2015.3636%2012.6117%2015.2636%2012.4866%2015.1623Z%22%20clip-rule%3D%22evenodd%22%3E%3C%2Fpath%3E%3Cdefs%3E%3ClinearGradient%20id%3D%22paint0_linear_302_5217%22%20x1%3D%22.463%22%20x2%3D%2224.463%22%20y1%3D%2212%22%20y2%3D%2212%22%20gradientUnits%3D%22userSpaceOnUse%22%3E%3Cstop%20stop-color%3D%22%23ED6D6B%22%3E%3C%2Fstop%3E%3Cstop%20offset%3D%221%22%20stop-color%3D%22%23F0B076%22%3E%3C%2Fstop%3E%3C%2FlinearGradient%3E%3C%2Fdefs%3E%3C%2Fsvg%3E" style="width:22px;height:22px;vertical-align:middle"> Bili Sync CF</b><button class="theme-btn" onclick="toggleTheme()">🌓</button></div><div id="pages"></div></div>
</div><nav class="tabbar" id="tabbar"></nav>
<script>
const PAGES=[
 {id:'sync',ico:'🚀',name:'同步',title:'同步控制',desc:'视频源与移动云盘同步',render:renderSync},
 {id:'sources',ico:'📺',name:'视频源',title:'视频源管理',desc:'B站 / YouTube / 抖音 / TikTok，4平台分开',render:renderSources},
 {id:'settings',ico:'⚙️',name:'设置',title:'设置',desc:'凭证、下载、推送、AI等全部配置',render:renderSettings},
 {id:'qr',ico:'📱',name:'扫码',title:'扫码登录',desc:'移动云盘 / B站扫码授权',render:renderQr},
 {id:'status',ico:'📋',name:'状态',title:'同步状态',desc:'任务记录与云盘文件',render:renderStatus},
 {id:'videos',ico:'🎞️',name:'视频',title:'视频列表',desc:'已同步的视频，搜索/筛选/删除',render:renderVideos},
 {id:'logs',ico:'📄',name:'日志',title:'同步日志',desc:'每轮同步的详细日志',render:renderLogs},
 {id:'database',ico:'🗄️',name:'数据库',title:'数据库管理',desc:'统计与清理',render:renderDatabase},
];
const SETGROUPS=[
 {id:'cloud',ico:'☁️',name:'移动云盘',fields:[['mobile139_enabled','启用云盘同步','bool'],['mobile139_auth','Authorization（可扫码填入）','password'],['mobile139_remote_root','云盘根目录','text','BiliSync']]},
 {id:'naming',ico:'📝',name:'文件命名',fields:[['video_name','视频文件夹模板','text','{{upper_name}}/{{title}}'],['page_name','单P文件名模板','text','{{upper_name}}-{{title}}-{{pubtime|%Y%m%d}}'],['multi_page_name','多P文件名模板','text','P{{pid_pad}}.{{ptitle}}'],['bangumi_name','番剧文件名模板','text','S{{season_pad}}E{{pid_pad}}'],['bangumi_folder_name','番剧文件夹模板','text','Season {{season_pad}}'],['collection_unified_name','合集统一命名','text','S{{season_pad}}E{{episode_pad}} - {{title}}'],['folder_structure','文件夹结构','text','Season {{season_pad}}'],['time_format','时间格式','text','%Y-%m-%d'],['download_staging_dir','下载暂存目录','text'],['multi_page_use_season_structure','多P使用分季结构','bool'],['auto_reorganize_pages','自动重组分页','bool'],['filename_strict_cleaning','文件名严格清理','bool'],['collection_use_season_structure','合集使用分季结构','bool'],['bangumi_use_season_structure','番剧使用分季结构','bool'],['nfo_include_genre','NFO包含类型','bool']]},
 {id:'quality',ico:'🎬',name:'视频质量',fields:[['video_max_quality','视频最高质量','select:8k,4k,1080p,720p,480p,360p'],['video_min_quality','视频最低质量','select:360p,480p,720p,1080p,4k'],['audio_max_quality','音频最高质量','select:hires,320k,192k,128k,64k'],['audio_min_quality','音频最低质量','select:64k,128k'],['codec_priority','编解码器优先级','select:av1_hev_avc,hev_avc_av1,avc_only'],['no_dolby_video','禁用杜比视界','bool'],['no_dolby_audio','禁用杜比音频','bool'],['no_hdr','禁用HDR','bool'],['no_hires','禁用Hi-Res','bool'],['prefer_douyin_original','抖音优先原画','bool']]},
 {id:'download',ico:'⬇️',name:'下载设置',fields:[['ytdlp_format','yt-dlp格式（留空自动生成）','text'],['ytdlp_args','额外参数','text'],['timeout','单源超时(秒)','number','1800'],['concurrent_sources','同时处理源数','number','1'],['parallel_download_threads','下载线程数','number','8'],['parallel_download_googlevideo_max_connections','GoogleVideo连接数','number','4'],['parallel_download_enabled','启用并行下载','bool'],['parallel_download_use_aria2','使用Aria2','bool'],['concurrent_video','同时处理视频数','number','2'],['concurrent_page','每视频并发分页','number','2'],['rate_limit','速率限制','text'],['rate_duration','限速时长','text']]},
 {id:'danmaku',ico:'💬',name:'弹幕设置',fields:[['danmaku_duration','弹幕持续时间(秒)','number','8'],['danmaku_font','字体','text','SimHei'],['danmaku_font_size','字体大小','number','25'],['danmaku_width_ratio','宽度比例','number','0.8'],['danmaku_horizontal_gap','水平间距','number','6'],['danmaku_lane_size','轨道高度','number','30'],['danmaku_float_percentage','滚动弹幕比例','number','0.8'],['danmaku_bottom_percentage','底部弹幕比例','number','0.1'],['danmaku_opacity','透明度','number','1'],['danmaku_outline','描边','number','1'],['danmaku_time_offset','时间偏移','number','0'],['danmaku_bold','粗体','bool'],['danmaku_update_enabled','启用弹幕更新','bool'],['danmaku_update_fresh_days','新视频更新天数','number','7'],['danmaku_update_fresh_interval_hours','新视频更新间隔(时)','number','6'],['danmaku_update_mature_days','成熟视频天数','number','30'],['danmaku_update_mature_interval_days','成熟视频更新间隔(天)','number','3'],['danmaku_update_cold_days','冷门视频天数','number','90'],['danmaku_update_cold_interval_days','冷门视频更新间隔(天)','number','15']]},
 {id:'cred',ico:'🔑',name:'B站凭证',fields:[['sessdata','SESSDATA','password'],['bili_jct','bili_jct','password'],['buvid3','buvid3','password'],['dedeuserid','DedeUserID','text'],['ac_time_value','ac_time_value','password'],['buvid4','buvid4','password'],['dedeuserid_ck_md5','DedeUserID__ckMd5','password']]},
 {id:'platform',ico:'🌐',name:'平台凭证',fields:[['youtube_cookies','YouTube cookies.txt(Netscape)','textarea'],['douyin_cookie','抖音 Cookie','password'],['tiktok_cookie','TikTok Cookie','password'],['network_proxy','网络代理地址','text'],['ai_subtitle_language','AI字幕语言','text','zh-CN']]},
 {id:'biliproxy',ico:'🧦',name:'B站扫码代理',fields:[['bili_socks5_host','SOCKS5 主机','text',''],['bili_socks5_port','SOCKS5 端口','text','2026'],['bili_socks5_user','SOCKS5 用户名','text',''],['bili_socks5_pass','SOCKS5 密码','password','']]},
 {id:'risk',ico:'🛡️',name:'风控设置',fields:[['large_submission_threshold','大量视频UP主阈值','number','100'],['base_request_delay','基础请求间隔(ms)','number','200'],['source_delay','源之间延迟(秒)','number','2'],['submission_source_delay','投稿源延迟(秒)','number','2'],['dynamic_api_delay_multiplier','动态API延迟倍数','number','1'],['batch_size','批量大小','number','20'],['batch_delay_seconds','批量间隔(秒)','number','1'],['max_delay_multiplier','最大延迟倍数','number','5'],['auto_backoff_base_seconds','退避基数(秒)','number','1'],['auto_backoff_max_multiplier','退避最大倍数','number','10'],['large_source_download_threshold','大源下载阈值','number','200'],['large_source_max_videos_per_round','大源每轮最大视频','number','50'],['large_source_max_pages_per_round','大源每轮最大分页','number','100'],['large_source_concurrent_video','大源并发视频','number','2'],['large_source_concurrent_page','大源并发分页','number','2'],['enable_progressive_delay','渐进式延迟','bool'],['enable_dynamic_api_delay','动态API延迟','bool'],['enable_batch_processing','批量处理','bool'],['enable_auto_backoff','自动退避','bool'],['enable_large_source_download_limit','大源下载限制','bool'],['large_submission_delay_multiplier','大量投稿延迟倍数','number','3'],['large_source_download_page_threshold','大源下载分页阈值','number','50'],['large_source_playurl_limit','大源playurl限制','number','20'],['large_source_playurl_duration_ms','大源playurl时长(ms)','number','200'],['enable_incremental_fetch','启用增量获取','bool'],['incremental_fallback_to_full','增量回退全量','bool'],['audio_only_use_low_qn_for_playurl','仅音频用低质量playurl','bool']]},
 {id:'captcha',ico:'🔐',name:'验证码风控',fields:[['risk_control_enabled','启用风控验证','bool'],['risk_control_timeout','验证超时(秒)','number','30'],['auto_solve_api_key','验证码服务API Key','password'],['auto_solve_max_retries','最大重试','number','3'],['auto_solve_timeout','打码超时(秒)','number','30']]},
 {id:'aria2',ico:'📦',name:'Aria2监控',fields:[['enable_aria2_health_check','启用健康检查','bool'],['aria2_health_check_interval','检查间隔(秒)','number','60'],['enable_aria2_auto_restart','启用自动重启','bool']]},
 {id:'notify',ico:'🔔',name:'推送通知',fields:[['notify_channel','渠道','select:none,serverchan,serverchan3,wecom,webhook'],['serverchan_key','Server酱 SendKey','password'],['serverchan3_uid','Server酱3 UID','text'],['serverchan3_sendkey','Server酱3 SendKey','password'],['wecom_webhook','企业微信Webhook','text'],['wecom_mentioned_list','企业微信@列表','text'],['wecom_mention_all','@所有人','bool'],['webhook_url','Webhook URL','text'],['webhook_bearer','Bearer Token','password'],['webhook_custom_headers','自定义Headers','textarea'],['webhook_body','自定义Body','textarea'],['notify_min_videos','最少新增视频','number','1'],['notify_channel_enabled','启用推送','bool'],['webhook_synology_chat_template','群晖Chat模板','textarea','']]},
 {id:'ai',ico:'🤖',name:'AI重命名',fields:[['ai_rename_enabled','启用AI重命名','bool'],['ai_provider','提供商','select:deepseek_web,deepseek,custom'],['ai_token','DeepSeek Web Token','password'],['ai_base_url','API Base URL','text','https://api.deepseek.com/v1'],['ai_api_key','API Key','password'],['ai_model','模型','text','deepseek-v4-flash'],['ai_timeout','超时(秒)','number','20'],['ai_video_prompt','视频命名提示词','textarea'],['ai_audio_prompt','音频命名提示词','textarea'],['ai_rename_parent_dir','重命名父目录','bool']]},
 {id:'quickpaths',ico:'📁',name:'快捷路径',fields:[['favorite_quick_path','收藏夹默认路径模板','text','/Downloads/收藏夹/{{name}}'],['collection_quick_path','合集默认路径模板','text','/Downloads/合集/{{name}}'],['submission_quick_path','投稿默认路径模板','text','/Downloads/{{upper_name}}/{{name}}'],['bangumi_quick_path','番剧默认路径模板','text','/Downloads/番剧/{{name}}'],['youtube_quick_path','YouTube默认路径模板','text','/Downloads/YouTube/{{name}}'],['douyin_quick_path','抖音默认路径模板','text','/Downloads/抖音/{{name}}']]},
 {id:'system',ico:'⚙️',name:'系统设置',fields:[['interval','扫描间隔(秒)','number','21600'],['theme','主题','select:auto,light,dark'],['admin_password','登录密码(改后立即生效)','password'],['bind_address','服务端口','text','0.0.0.0:12345'],['upper_path','UP主头像路径','text'],['ffmpeg_path','ffmpeg路径','text'],['cdn_sorting','启用CDN排序','bool'],['scan_deleted_videos','默认扫描已删除','bool']]},
];
let loggedIn=false,current='sync',setGroup='cloud',platformFilter='all',videoQ='',ST={},JOBS=[],FILES=[],SOURCES=[],VIDEOS=[],LOGS=[],DBSTATS={},qrToken='',qrTimer=null,qrImg='',biliQrToken='',biliQrTimer=null,biliQrImg='',biliQrMsg='';
function esc(s){return String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]))}
function toggleTheme(){const d=document.documentElement.dataset.theme==='dark'?'':'dark';document.documentElement.dataset.theme=d;localStorage.setItem('theme',d)}
function applyTheme(){let t=ST.theme||'auto';if(t==='auto')t=matchMedia('(prefers-color-scheme:dark)').matches?'dark':'light';document.documentElement.dataset.theme=t==='dark'?'dark':''}
let TOKEN=localStorage.getItem('bscf_token')||'';
function showLogin(msg){document.getElementById('pages').innerHTML='<div class="card" style="max-width:380px;margin:60px auto"><h2>🔒 登录</h2><p class="muted">'+(msg||'请输入访问密码')+'</p><label>访问密码</label><input id="loginPwd" type="password" placeholder="默认 admin123" onkeydown="if(event.keyCode==13)doLogin()"><button style="margin-top:14px;width:100%" onclick="doLogin()">登录</button></div>'}
async function doLogin(){const pwd=document.getElementById('loginPwd').value;const r=await fetch('/api/login',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({password:pwd})});const d=await r.json();if(d.success){TOKEN=d.token;localStorage.setItem('bscf_token',TOKEN);loggedIn=true;loadAll()}else{showLogin(d.error||'密码错误')}}
async function api(p,o){o=o||{};o.headers=o.headers||{};if(typeof Headers==='function'&&!(o.headers instanceof Headers)){}o.headers['Authorization']='Bearer '+TOKEN;const r=await fetch(p,o);const d=await r.json();if(d.unauthorized||r.status===401){loggedIn=false;showLogin(d.error);throw new Error('unauthorized')}return d.data??d}
function renderNav(){document.getElementById('nav').innerHTML=PAGES.map(p=>'<div class="nav-item '+(p.id===current?'active':'')+'" onclick="go(\\''+p.id+'\\')"><span class="ico">'+p.ico+'</span>'+p.name+'</div>').join('');
document.getElementById('tabbar').innerHTML=PAGES.map(p=>'<div class="tab '+(p.id===current?'active':'')+'" onclick="go(\\''+p.id+'\\')"><span class="ico">'+p.ico+'</span>'+p.name+'</div>').join('')}
function go(id){current=id;renderNav();renderPage()}
function renderPage(){if(!loggedIn){showLogin();return}const p=PAGES.find(x=>x.id===current);document.getElementById('pages').innerHTML='<div class="page-head"><h1>'+p.title+'</h1><p>'+p.desc+'</p></div>'+p.render()}
function renderSync(){const last=JOBS[0];return '<div class="card"><h2>🚀 立即同步</h2><p class="muted">排队后由 GitHub Actions 定时执行（每6小时）。4平台分开同步到云盘。</p><button onclick="triggerSync()">立即同步</button> <span id="syncMsg" class="muted"></span></div>'+
'<div class="card"><h2>📊 概览</h2><div class="stat"><div class="box"><b>'+SOURCES.length+'</b><span>视频源</span></div><div class="box"><b>'+FILES.length+'</b><span>云盘文件</span></div><div class="box"><b>'+(last?esc(last.status):'-')+'</b><span>最近状态</span></div></div></div>'+
'<div class="card"><h2>📋 最近任务</h2>'+(JOBS.length?'<table><tr><th>时间</th><th>状态</th><th>触发</th></tr>'+JOBS.slice(0,8).map(j=>'<tr><td>'+esc(j.started_at)+'</td><td><span class="badge '+(j.status==='success'?'ok':j.status==='failed'?'bad':'')+'">'+esc(j.status)+'</span></td><td>'+esc(j.trigger)+'</td></tr>').join('')+'</table>':'<p class="muted">暂无</p>')+'</div>'}
function renderSources(){return '<div class="card"><h2>➕ 添加视频源</h2><div class="hint">云盘目录留空 → 自动按平台分（B站/YouTube/抖音/TikTok）。</div><div class="row"><select id="sType"><option value="submission">B站-UP主投稿</option><option value="favorite">B站-收藏夹</option><option value="watch_later">B站-稍后再看</option><option value="collection">B站-合集</option><option value="bangumi">B站-番剧</option><option value="youtube">YouTube</option><option value="douyin">抖音</option><option value="tiktok">TikTok</option></select><input id="sName" placeholder="源名称"><input id="sId" placeholder="源ID/链接"></div><div class="row" style="margin-top:10px"><input id="sCloudDir" placeholder="云盘目录（可选）"><div class="act"><button onclick="addSource()">添加</button></div></div></div>'+
'<div class="card"><h2>📺 视频源列表</h2>'+(SOURCES.length?'<table><tr><th>平台/类型</th><th>名称</th><th>云盘目录</th><th>状态</th><th>操作</th></tr>'+SOURCES.map(s=>'<tr><td>'+esc(s.type)+'</td><td>'+esc(s.name)+'</td><td class="muted">'+esc(s.cloud_dir||(platformName(s.type)+' / '+s.name))+'</td><td>'+(s.enabled?'<span class="badge ok">启用</span>':'<span class="badge">停用</span>')+'</td><td><button class="ghost" onclick="editSource('+s.id+')">编辑</button> <button class="danger" onclick="delSource('+s.id+')">删</button></td></tr>').join('')+'</table>':'<p class="muted">还没有视频源</p>')+'</div><div id="editBox"></div>'}
function platformName(t){return ['submission','favorite','watch_later','collection','bangumi'].includes(t)?'B站':t==='youtube'?'YouTube':t==='douyin'?'抖音':t==='tiktok'?'TikTok':t}
function renderSettings(){const g=SETGROUPS.find(x=>x.id===setGroup)||SETGROUPS[0];return '<div class="setlayout" style="display:flex;gap:16px"><div class="setnav" style="width:150px;flex-shrink:0">'+SETGROUPS.map(x=>'<div class="nav-item '+(x.id===setGroup?'active':'')+'" onclick="setGroup=\\''+x.id+'\\';renderPage()"><span class="ico">'+x.ico+'</span>'+x.name+'</div>').join('')+'</div>'+
'<div style="flex:1;min-width:0"><div class="card"><h2>'+g.ico+' '+g.name+'</h2>'+g.fields.map(f=>fieldHtml(f[0],f[1],f[2],f[3])).join('')+'<button style="margin-top:16px" onclick="saveGroup()">保存'+g.name+'</button></div></div></div>'}
function fieldHtml(key,label,type,def){const v=ST[key]??def??'';if(type==='bool')return '<label class="row" style="margin:10px 0"><input type="checkbox" id="f_'+key+'" '+(v?'checked':'')+' style="width:auto"> '+esc(label)+'</label>';
if(type.startsWith('select'))return '<label>'+esc(label)+'</label><select id="f_'+key+'">'+type.slice(7).split(',').map(o=>'<option value="'+o+'" '+(v===o?'selected':'')+'>'+o+'</option>').join('')+'</select>';
if(type==='textarea')return '<label>'+esc(label)+'</label><textarea id="f_'+key+'" placeholder="'+esc(label)+'">'+esc(v)+'</textarea>';
return '<label>'+esc(label)+'</label><input id="f_'+key+'" type="'+(type==='password'?'password':type==='number'?'number':'text')+'" value="'+esc(v)+'" placeholder="'+esc(label)+'">'}

function renderQr(){return '<div class="card"><h2>☁️ 移动云盘扫码登录</h2><p class="muted">用「中国移动云盘」App 扫码，成功后自动填入 Authorization。</p><div class="qrbox"><div id="qrArea">'+(qrImg?'<img src="'+qrImg+'" alt="二维码">':'')+'</div><p id="qrStatus" class="muted">'+esc(qrMsg)+'</p><button onclick="startQr()">'+(qrImg?'重新生成':'生成二维码')+'</button></div></div>'+
'<div class="card"><h2>📺 B站扫码登录</h2><p class="muted">用「哔哩哔哩」App 扫码，成功后自动填入 SESSDATA / bili_jct / buvid3 / DedeUserID。</p><div class="qrbox"><div id="biliQrArea">'+(biliQrImg?'<img src="'+biliQrImg+'" alt="二维码">':'')+'</div><p class="muted">'+esc(biliQrMsg)+'</p><button onclick="startBiliQr()">'+(biliQrImg?'重新生成':'生成二维码')+'</button></div></div>'}
let qrMsg='';
function renderStatus(){return '<div class="card"><h2>📋 任务记录</h2>'+(JOBS.length?'<table><tr><th>ID</th><th>状态</th><th>触发</th><th>开始</th><th>结束</th></tr>'+JOBS.map(j=>'<tr><td>'+j.id+'</td><td><span class="badge '+(j.status==='success'?'ok':j.status==='failed'?'bad':'')+'">'+esc(j.status)+'</span></td><td>'+esc(j.trigger)+'</td><td>'+esc(j.started_at||'-')+'</td><td>'+esc(j.finished_at||'-')+'</td></tr>').join('')+'</table>':'<p class="muted">暂无</p>')+'</div>'+
'<div class="card"><h2>☁️ 云盘文件（最近100）</h2>'+(FILES.length?'<table><tr><th>文件名</th><th>云盘目录</th><th>大小</th></tr>'+FILES.map(f=>'<tr><td>'+esc(f.file_name)+'</td><td>'+esc(f.remote_path)+'</td><td>'+(f.size?Math.round(f.size/1024/1024)+'MB':'-')+'</td></tr>').join('')+'</table>':'<p class="muted">暂无</p>')+'</div>'}
function renderVideos(){const list=VIDEOS.filter(v=>platformFilter==='all'||platformName(v.source_type)===platformFilter);
return '<div class="card"><h2>🎞️ 已同步视频（'+list.length+'）</h2><div class="row"><input id="vq" placeholder="搜索标题" value="'+esc(videoQ)+'" onkeydown="if(event.keyCode==13)searchVideos()"><select id="vplat" onchange="platformFilter=this.value;renderPage()"><option value="all"'+(platformFilter==='all'?' selected':'')+'>全部平台</option>'+['B站','YouTube','抖音','TikTok'].map(p=>'<option value="'+p+'" '+(platformFilter===p?'selected':'')+'>'+p+'</option>').join('')+'</select><div class="act"><button onclick="searchVideos()">搜索</button></div></div>'+
'<table style="margin-top:12px"><tr><th>标题</th><th>来源</th><th>状态</th><th>时间</th><th></th></tr>'+list.slice(0,200).map(v=>'<tr><td>'+esc(v.title||'-')+'</td><td>'+esc(v.source_name||'-')+'</td><td><span class="badge '+(v.status==='synced'?'ok':'bad')+'">'+esc(v.status)+'</span></td><td>'+esc(v.created_at||'-')+'</td><td><button class="danger" onclick="delVideo('+v.id+')">删记录</button></td></tr>').join('')+'</table>'+(list.length?'':'<p class="muted">暂无视频记录</p>')+'</div>'}
function renderLogs(){return '<div class="card"><h2>📄 同步日志（'+LOGS.length+'）</h2><button class="ghost" onclick="loadAll()">刷新</button><div style="margin-top:12px;max-height:600px;overflow:auto;font-family:monospace;font-size:12px;line-height:1.7">'+LOGS.map(l=>'<div><span class="muted">'+esc(l.created_at||'')+'</span> '+esc(l.message)+'</div>').join('')+'</div>'+(LOGS.length?'':'<p class="muted">暂无日志，跑一次同步后会有</p>')+'</div>'}
function renderDatabase(){const d=DBSTATS||{};return '<div class="card"><h2>🗄️ 数据统计</h2><div class="stat"><div class="box"><b>'+(d.sources||0)+'</b><span>视频源</span></div><div class="box"><b>'+(d.videos||0)+'</b><span>视频记录</span></div><div class="box"><b>'+(d.files||0)+'</b><span>云盘映射</span></div><div class="box"><b>'+(d.jobs||0)+'</b><span>任务记录</span></div><div class="box"><b>'+(d.logs||0)+'</b><span>日志</span></div></div></div>'+
'<div class="card"><h2>🧹 清理</h2><p class="muted">清理只删本项目的记录，不动云盘文件。</p><button class="ghost" onclick="cleanDB(LOG)">清理日志</button> <button class="ghost" onclick="cleanDB(JOB)">清理任务记录</button> <button class="ghost" onclick="cleanDB(ORPHAN)">清理孤立视频记录</button> <button class="danger" onclick="cleanDB(ALL)">全部清理</button></div>'}
async function searchVideos(){videoQ=document.getElementById('vq').value;platformFilter=document.getElementById('vplat').value;const v=await api('/api/videos?q='+encodeURIComponent(videoQ));VIDEOS=v||[];renderPage()}
async function delVideo(id){if(!confirm('删除该视频记录？（不删云盘文件，下次反向同步会处理）'))return;await fetch('/api/videos/'+id,{method:'DELETE',headers:{'Authorization':'Bearer '+TOKEN}});loadAll()}
async function cleanDB(code){const map={LOG:'logs',JOB:'jobs',ORPHAN:'orphan_files',ALL:'all'};const what=map[code];if(!what||!confirm('确认清理？此操作不可撤销'))return;const d=await api('/api/db/clean',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({what:what})});alert(d.message||'完成');loadAll()}

async function loadAll(){const [s,j,f,src,v,l,ds]=await Promise.all([api('/api/settings'),api('/api/jobs'),api('/api/cloud-files'),api('/api/sources'),api('/api/videos'),api('/api/logs'),api('/api/db/stats')]);ST=s||{};JOBS=j||[];FILES=f||[];SOURCES=src||[];VIDEOS=v||[];LOGS=l||[];DBSTATS=ds||{};applyTheme();renderPage()}
async function triggerSync(){document.getElementById('syncMsg').textContent='触发中...';const d=await api('/api/sync/trigger',{method:'POST'});document.getElementById('syncMsg').textContent=d.message||d.error||'';setTimeout(loadAll,800)}
async function addSource(){await fetch('/api/sources',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({type:document.getElementById('sType').value,name:document.getElementById('sName').value,source_id:document.getElementById('sId').value,cloud_dir:document.getElementById('sCloudDir').value,enabled:true})});loadAll()}
async function delSource(id){if(!confirm('删除该视频源？'))return;await fetch('/api/sources/'+id,{method:'DELETE'});loadAll()}
function editSource(id){const s=SOURCES.find(x=>x.id===id);if(!s)return;let p={};try{p=JSON.parse(s.property||'{}')}catch{}
const cb=(k,label)=>'<label class="row" style="margin:8px 0"><input type="checkbox" id="e_'+k+'" '+(s[k]?'checked':'')+' style="width:auto"> '+label+'</label>';
const tx=(k,label,val)=>'<label>'+label+'</label><input id="e_'+k+'" value="'+esc(val??'')+'">';
document.getElementById('editBox').innerHTML='<div class="card"><h2>✏️ 编辑：'+esc(s.name)+'</h2>'+
'<h3 style="font-size:14px;color:var(--muted);margin:14px 0 6px">基础</h3>'+
tx('name','源名称',s.name)+tx('source_id','源ID/链接',s.source_id)+tx('cloud_dir','云盘目录（留空按平台自动）',s.cloud_dir)+cb('enabled','启用')+
'<h3 style="font-size:14px;color:var(--muted);margin:18px 0 6px">扫描已删除</h3>'+
cb('scan_deleted_videos','扫描源侧已删除视频（删除本地+云盘）')+cb('scan_deleted_once','仅下次扫描执行一次')+
'<h3 style="font-size:14px;color:var(--muted);margin:18px 0 6px">过滤</h3>'+
tx('keyword_filters','关键词过滤（逗号分隔）',s.keyword_filters)+tx('blacklist_keywords','黑名单关键词',s.blacklist_keywords)+tx('whitelist_keywords','白名单关键词',s.whitelist_keywords)+
'<div class="row">'+tx('min_duration','最短时长(秒)',s.min_duration)+tx('max_duration','最长时长(秒)',s.max_duration)+'</div>'+
'<h3 style="font-size:14px;color:var(--muted);margin:18px 0 6px">下载选项（B站/外源通用）</h3>'+
cb('download_subtitle','下载字幕')+cb('download_danmaku','下载弹幕')+cb('audio_only','仅音频')+cb('audio_only_m4a_only','仅音频仅M4A')+cb('flat_folder','平铺目录')+cb('season_structure','分季结构')+cb('generate_image_post_video','生成图片帖子视频')+
'<div class="row">'+tx('ai_subtitle_language','AI字幕语言',s.ai_subtitle_language||'zh-CN')+tx('subtitle_language','字幕语言',s.subtitle_language)+'</div>'+
'<div class="row">'+tx('published_after','发布时间起',s.published_after)+tx('published_before','发布时间止',s.published_before)+'</div>'+
'<h3 style="font-size:14px;color:var(--muted);margin:18px 0 6px">AI 重命名</h3>'+
cb('ai_rename','启用AI重命名')+tx('ai_rename_prompt','命名提示词',s.ai_rename_prompt)+
'<h3 style="font-size:14px;color:var(--muted);margin:18px 0 6px">凭证 / 参数</h3>'+
'<label>该源专用 Cookie</label><input id="e_cred" type="password" value="'+esc(p.credential||'')+'">'+
tx('ytdlp_args','yt-dlp 额外参数',p.ytdlp_args)+
'<div style="margin-top:16px"><button onclick="saveSource('+id+')">保存</button> <button class="ghost" onclick="document.getElementById(\\'editBox\\').innerHTML=\\''+''+'\\'">取消</button></div></div>'}
async function saveSource(id){const s=SOURCES.find(x=>x.id===id);let p={};try{p=JSON.parse(s.property||'{}')}catch{}
p.credential=document.getElementById('e_cred').value;p.ytdlp_args=document.getElementById('e_ytdlp_args').value;
const bools=['enabled','scan_deleted_videos','scan_deleted_once','download_subtitle','download_danmaku','audio_only','audio_only_m4a_only','flat_folder','ai_rename','season_structure','generate_image_post_video'];
const texts=['name','source_id','cloud_dir','keyword_filters','blacklist_keywords','whitelist_keywords','min_duration','max_duration','ai_rename_prompt','ai_subtitle_language','subtitle_language','published_after','published_before'];
const body={id:id,property:p};
bools.forEach(k=>{const el=document.getElementById('e_'+k);if(el)body[k]=el.checked});
texts.forEach(k=>{const el=document.getElementById('e_'+k);if(el)body[k]=el.value});
await fetch('/api/sources',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});loadAll()}

async function saveGroup(){const g=SETGROUPS.find(x=>x.id===setGroup);const st={};for(const f of g.fields){const el=document.getElementById('f_'+f[0]);if(!el)continue;st[f[0]]=f[2]==='bool'?el.checked:el.value}
await fetch('/api/settings',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(st)});await loadAll();alert('已保存')}
async function startBiliQr(){biliQrMsg='生成中...';biliQrImg='';renderPage();try{const d=await api('/api/bili/qr/start',{method:'POST'});biliQrToken=d.token;biliQrImg='https://api.qrserver.com/v1/create-qr-code/?size=220x220&data='+encodeURIComponent(d.qr_url);biliQrMsg='请用 B站 App 扫码';renderPage();if(biliQrTimer)clearInterval(biliQrTimer);biliQrTimer=setInterval(pollBiliQr,2000)}catch(e){biliQrMsg='生成失败:'+e;renderPage()}}
async function pollBiliQr(){try{const d=await api('/api/bili/qr/poll',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({token:biliQrToken})});biliQrMsg=d.message||'';if(d.status==='success'){clearInterval(biliQrTimer);biliQrTimer=null;biliQrImg='';await loadAll();biliQrMsg='登录成功，B站凭证已保存'}else if(d.status==='expired'||d.status==='failed'){clearInterval(biliQrTimer);biliQrTimer=null}renderPage()}catch{}}
async function startQr(){qrMsg='生成中...';qrImg='';renderPage();try{const d=await api('/api/qr/start',{method:'POST'});qrToken=d.token;qrMsg=d.message||'请用移动云盘 App 扫码';qrImg='https://api.qrserver.com/v1/create-qr-code/?size=220x220&data='+encodeURIComponent(d.qr_url)+'&qrUrl='+encodeURIComponent(d.qr_url);renderPage();if(qrTimer)clearInterval(qrTimer);qrTimer=setInterval(pollQr,2000)}catch(e){qrMsg='生成失败:'+e;renderPage()}}
async function pollQr(){try{const d=await api('/api/qr/poll',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({token:qrToken})});qrMsg=d.message||'';if(d.status==='success'){clearInterval(qrTimer);qrTimer=null;qrImg='';await loadAll();qrMsg='登录成功，凭据已保存'}else if(d.status==='expired'||d.status==='failed'){clearInterval(qrTimer);qrTimer=null}renderPage()}catch{}}
renderNav();(async()=>{if(TOKEN){try{await api('/api/settings');loggedIn=true}catch{loggedIn=false}}if(!loggedIn)showLogin();else loadAll()})();
</script></body></html>`;
