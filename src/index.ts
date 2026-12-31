/**
 * bili-sync-cf Worker 入口
 * 前端：视频源/设置/云盘/状态管理页（bili-sync-up 风格）
 * 后端重活：GitHub Actions 负责下载+上传移动云盘
 */
import { qrStart, qrPoll } from "./qr139";
import { biliQrGenerate, biliQrPoll } from "./qr_bili";
import { resolveSourceName, getBiliVideoPages, searchBili, searchBiliPage, getBuvid, searchBiliRaw, getUserFavorites, getUserCollections, getUserVideos, getUserVideosPage, getBangumiSeasons, validateFavorite, getUserFollowings, getPugvUpCourses } from "./bili_meta";
import { makeToken, verifyToken, bearer } from "./auth";
import INDEX_HTML from './index.html';

export interface Env {
  DB: D1Database;
  APP_TITLE: string;
}


// ===== PWA 资源 =====
const APP_ICON_192 = "iVBORw0KGgoAAAANSUhEUgAAAMAAAADACAIAAADdvvtQAAAEzklEQVR42u3d13LbVhRAUf9vYhXSdhL33ntvck23k3wZyU9gCBAnliYiLikCJAGsM/tNtubaZ72IuBgdGxz/rmgr2o52ot2oF/W/LzqRdzI6Ff0Q/Rj9dLzodHQm72x0LjofXZi0lXUxuhRdLhpeybsaXZu0nXU9uhHdjG5Ft/PuTNsZ3o3uRfejB9HD6NGk3azHeU+ip9Gz6Hn0Ylpv+DJ61RtNeh29id5Ge9P6o3fR++hD9DHvU/Q5+vlE0S/Rr9Fv0e95f0R/niz6En2N/or+jv7JOgYQQAABBBBAAAEEEEAAAQQQQAABBBBAAAEEEEAAAQQQQAABBBBAAAEEEEAAAQQQQAABBBBAAAEEEEAAAQQQQAABBBBAAAEEEEAAAQQQQAABBBBAAAEEEEAAAQQQQAABBBBAAAEEEEAAAQRQiwCN981GATpwMIA2E9D4f7MhgA45GECNAJStat2ADj8VQE0B9M3QOgDNPBJADQJUGFo5oLLzANQsQNnOVgsocRiANv+nsJmG6gc0lx6ANvNzoLShmgElDuBzoM3/IDGxwjoBpfT4ILEhn0TPZahqQHPoAag5jzI2CpBHGY18FpYwVCmghB6AGvowtWyv1QFK6wGouU/jE4aWBlT2/T2Nb8d1jrIdLwcooQeg1twHShk6CqC0HoDadKGs1NDCgMq+mwtlbb2RWLb1RQAl9ADU4iutaUMpQGk9ALX7TnTCUCmgsr/rTnR3LtWXOZgNKKEHoE69lZE2dBBQWg9AXXutJ2FoH6CyP+m1ni6/F1YmIwAl9ADU8RcLyw2VfdWLhQBNH2WMFx9vpgJ04Gn8gnq82twQQONuD0ALAxqbEk8AzQIEx2KSANoPCIijG+o4IA6WZdRlQNZfmaEOArL4Kg11DZCV12UIIANQApBl12io9YCsuV5DABmAAAKoHkAWvDpDABmAAAIIIIAAAqgNgKx2pYYAMgABBBBAAAEEEEAGoJXMt3/R7NZ+BoA2DtA8bmpd5NoPANCql1fhCtd+AIDWs7yqVrj2AwDUYEDLH6ByQwA1aXkAdR3QkvsDCCCAAAIIIIAAAggggAACCCCAAAIIIIAAAggggAACCCCAAPI0HiCAAALIhTKA2gNo7EqrS/VrPEMd/yEArWJ/rTwDQAYggAACCCCAAALIAAQQQAABBBBAABmADEAAAQQQQAAZgAxATQFU1fX79d7TAKj9dDaBEUAAAQQQQO34jYVdA+RXXhqAAAIIIIAAAqhdgBhakR6ADEAAAVQDoMFphmrT86nfCUAM1aUHIAPQXIAYqkVPpwANzjBUkZ6P/Y4CYqgaPV0GNDibxcFR6HzoZwHE0NH1APQfoMG5IjjK3LzvFwE0C9DgfHRh0lbXxez1Rnv90bsIoEUBZV2MLkWXi4ZX8q5G1yZtZ12PbkQ3o1vR7bw703aGd6N70f3oQfQwejRpN+tx3pPoafQseh69mNYbvoxe9UaTXkdvorfRXg8ggAACCCCAAAIIIIAAAggggAACCCCAAAIIIIAAAggggAACCCCAAAIIIIAAAggggAACCCCAAAIIIIAAAggggAACCCCAAAIIIIAAAggggAACCCCAAAIIIIAAAggggAACCCCAAAIIIIAAAggggAACCCCADgH0L+GK1N6OI60sAAAAAElFTkSuQmCC";
const APP_ICON_512 = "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AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAOgKgH8A9eHudWhUTeYAAAAASUVORK5CYII=";
const APP_ICON_SVG = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512"><defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="0"><stop offset="0" stop-color="#ed6d6b"/><stop offset="1" stop-color="#f0b076"/></linearGradient></defs><rect width="512" height="512" rx="96" fill="url(#g)"/><rect x="96" y="176" width="320" height="224" rx="48" fill="#fff"/><rect x="170" y="240" width="62" height="66" rx="16" fill="#ed6d6b"/><rect x="286" y="240" width="62" height="66" rx="16" fill="#ed6d6b"/><rect x="200" y="344" width="112" height="12" rx="6" fill="#ed6d6b"/><path d="M188 112 L250 176 M324 112 L262 176" stroke="#fff" stroke-width="18" stroke-linecap="round"/></svg>';
const PWA_MANIFEST = JSON.stringify({
  name: "Bili Sync CF", short_name: "BiliSync",
  description: "视频同步管理系统 (Cloudflare Worker + GitHub Actions)",
  start_url: "/", scope: "/", display: "standalone",
  background_color: "#ffffff", theme_color: "#ed6d6b",
  icons: [
    { src: "/icon-192.png", sizes: "192x192", type: "image/png", purpose: "any" },
    { src: "/icon-512.png", sizes: "512x512", type: "image/png", purpose: "any maskable" },
    { src: "/icon.svg", sizes: "any", type: "image/svg+xml", purpose: "any" },
  ],
});
const SW_JS = `self.addEventListener('install', function(e){
  e.waitUntil(caches.open('bili-sync-shell').then(function(c){ return c.add('/'); }).then(function(){ self.skipWaiting(); }));
});
self.addEventListener('activate', function(e){
  e.waitUntil(caches.keys().then(function(keys){ return Promise.all(keys.filter(function(k){ return k !== 'bili-sync-shell'; }).map(function(k){ return caches.delete(k); })); }).then(function(){ return self.clients.claim(); }));
});
self.addEventListener('fetch', function(e){
  if (e.request.method !== 'GET') return;
  var u = new URL(e.request.url);
  if (u.pathname.indexOf('/api/') === 0) return;
  e.respondWith(caches.match('/').then(function(cached){
    return fetch(e.request).then(function(res){
      if (res.ok && u.pathname === '/') {
        var copy = res.clone();
        caches.open('bili-sync-shell').then(function(c){ return c.put('/', copy); });
      }
      return res;
    }).catch(function(){ return cached; });
  }));
});
`;

// ===== 139 签名工具（测速用，移植自 sync.py） =====
function md5(input: string): string {
  const bytes = new TextEncoder().encode(input);
  const len = bytes.length, bitLen = len * 8;
  const padLen = (((len + 8) >> 6) + 1) * 64;
  const buf = new Uint8Array(padLen);
  buf.set(bytes); buf[len] = 0x80;
  const dv = new DataView(buf.buffer);
  dv.setUint32(padLen - 8, bitLen >>> 0, true);
  dv.setUint32(padLen - 4, Math.floor(bitLen / 4294967296), true);
  const S = [7,12,17,22,7,12,17,22,7,12,17,22,7,12,17,22,5,9,14,20,5,9,14,20,5,9,14,20,5,9,14,20,4,11,16,23,4,11,16,23,4,11,16,23,4,11,16,23,6,10,15,21,6,10,15,21,6,10,15,21,6,10,15,21];
  const K = new Uint32Array(64);
  for (let i = 0; i < 64; i++) K[i] = (Math.floor(Math.abs(Math.sin(i + 1)) * 4294967296)) >>> 0;
  let a0 = 0x67452301, b0 = 0xefcdab89, c0 = 0x98badcfe, d0 = 0x10325476;
  const add = (x: number, y: number) => (x + y) >>> 0;
  for (let off = 0; off < padLen; off += 64) {
    const M = new Uint32Array(16);
    for (let i = 0; i < 16; i++) M[i] = dv.getUint32(off + i * 4, true);
    let A = a0, B = b0, C = c0, D = d0;
    for (let i = 0; i < 64; i++) {
      let F: number, g: number;
      if (i < 16) { F = (B & C) | (~B & D); g = i; }
      else if (i < 32) { F = (D & B) | (~D & C); g = (5 * i + 1) % 16; }
      else if (i < 48) { F = B ^ C ^ D; g = (3 * i + 5) % 16; }
      else { F = C ^ (B | ~D); g = (7 * i) % 16; }
      const T = add(add(add(A, F), K[i]), M[g]);
      const rot = ((T << S[i]) | (T >>> (32 - S[i]))) >>> 0;
      const tmp = D; D = C; C = B; B = add(B, rot); A = tmp;
    }
    a0 = add(a0, A); b0 = add(b0, B); c0 = add(c0, C); d0 = add(d0, D);
  }
  const out = new Uint8Array(16); const odv = new DataView(out.buffer);
  odv.setUint32(0, a0, true); odv.setUint32(4, b0, true); odv.setUint32(8, c0, true); odv.setUint32(12, d0, true);
  return Array.from(out).map(b => b.toString(16).padStart(2, '0')).join('');
}
function goEscape(s: string): string {
  return encodeURIComponent(s).replace(/[!'()*]/g, c => '%' + c.charCodeAt(0).toString(16).toUpperCase());
}
function sign139(body: string, ts: string, rnd: string): string {
  const chars = Array.from(goEscape(body)).sort().join('');
  const b64 = btoa(chars);
  return md5(md5(b64) + md5(ts + ':' + rnd)).toUpperCase();
}
async function sha256hex(data: Uint8Array): Promise<string> {
  const h = await crypto.subtle.digest('SHA-256', data as BufferSource);
  return Array.from(new Uint8Array(h)).map(b => b.toString(16).padStart(2, '0')).join('');
}

const DEFAULT_PASSWORD = "admin123";


async function getPassword(env: Env): Promise<string> {
  const row = await env.DB.prepare("SELECT value FROM settings WHERE key='admin_password'").first<{ value: string }>();
  if (!row) return DEFAULT_PASSWORD;
  try { return JSON.parse(row.value) || DEFAULT_PASSWORD; } catch { return row.value || DEFAULT_PASSWORD; }
}

async function getBiliCookie(db: any): Promise<string> {
  try {
    const rows = (await db.prepare("SELECT key,value FROM settings WHERE key IN ('sessdata','bili_jct','buvid3','buvid4','dedeuserid','dedeuserid_ck_md5','ac_time_value')").all()).results as any[];
    const kv: Record<string, string> = {};
    for (const r of rows) { try { kv[r.key] = String(JSON.parse(r.value)); } catch { kv[r.key] = String(r.value); } }
    const parts: string[] = [];
    if (kv.sessdata) parts.push("SESSDATA=" + kv.sessdata);
    if (kv.bili_jct) parts.push("bili_jct=" + kv.bili_jct);
    if (kv.buvid3) parts.push("buvid3=" + kv.buvid3);
    if (kv.buvid4) parts.push("buvid4=" + kv.buvid4);
    if (kv.dedeuserid) parts.push("DedeUserID=" + kv.dedeuserid);
    if (kv.dedeuserid_ck_md5) parts.push("DedeUserID__ckMd5=" + kv.dedeuserid_ck_md5);
    if (!kv.buvid3) {
      try {
        const b = await getBuvid();
        if (b.buvid3) parts.push("buvid3=" + b.buvid3);
        if (b.buvid4) parts.push("buvid4=" + b.buvid4);
      } catch {}
    }
    return parts.join("; ");
  } catch { return ""; }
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
      // 首次初始化检查（免鉴权）：是否已设置管理员密码
      if (path === "/api/setup/check" && method === "GET") {
        const row = await env.DB.prepare("SELECT value FROM settings WHERE key='admin_password'").first<{value:string}>();
        const has = !!row && !!String(row.value || '').trim();
        return json({ success: true, needs_setup: !has, has_password: has });
      }
      // 首次设置密码（免鉴权，但仅在从未设置过时允许；防止未登录篡改）
      if (path === "/api/setup/password" && method === "POST") {
        const row = await env.DB.prepare("SELECT value FROM settings WHERE key='admin_password'").first<{value:string}>();
        if (row && String(row.value || '').trim()) return json({ success: false, error: '密码已设置，请登录后修改' }, 403);
        try {
          const body = await request.json() as any;
          const pwd = String(body.password || '').trim();
          if (pwd.length < 6) return json({ success: false, error: '密码至少6位' }, 400);
          await env.DB.prepare("INSERT INTO settings(key,value,updated_at) VALUES('admin_password',?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value,updated_at=excluded.updated_at")
            .bind(JSON.stringify(pwd), now()).run();
          return json({ success: true, message: '密码已设置，请登录' });
        } catch (e: any) { return json({ success: false, error: String(e) }, 500); }
      }
      // 登录接口免鉴权
      if (path === "/api/login" && method === "POST") {
        try {
          const body = await request.json() as any;
          const pwd = await getPassword(env);
          if ((body.password || "") !== pwd) return json({ success: false, error: "密码错误" }, 401);
          return json({ success: true, token: await makeToken(pwd) });
        } catch (e) { return json({ success: false, error: String(e) }, 500); }
      }
      // 封面/图片代理（<img> 无法带 Authorization，限定域名白名单）
      if (path === "/api/cover" && method === "GET") {
        let target = url.searchParams.get("url") || "";
        if (target.startsWith("//")) target = "https:" + target;
        if (target.startsWith("http://")) target = "https://" + target.slice(7);
        try {
          const u = new URL(target);
          const hostOk = /(^|\.)(hdslb\.com|biliimg\.com|bilibili\.com|bilivideo\.com|biliapi\.net|ytimg\.com|douyinpic\.com|byteimg\.com|tiktokcdn\.com|tiktokcdn-us\.com|ibytedtos\.com|bytecdn\.cn)$/i.test(u.hostname);
          if (u.protocol !== "https:" || !hostOk) return new Response("bad url", { status: 400, headers: { "Cache-Control": "no-store" } });
          let r: Response | null = null;
          for (let attempt = 0; attempt < 3; attempt++) {
            try {
              const rr = await fetch(target, { headers: { "Referer": "https://www.bilibili.com/", "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120 Safari/537.36" } });
              if (rr.ok) { r = rr; break; }
              await new Promise(res => setTimeout(res, 150 * (attempt + 1)));
            } catch {}
          }
          if (!r) return new Response("fetch failed", { status: 502, headers: { "Cache-Control": "no-store" } });
          const buf = await r.arrayBuffer();
          return new Response(buf, { headers: { "Content-Type": r.headers.get("content-type") || "image/jpeg", "Cache-Control": "public, max-age=3600, stale-while-revalidate=86400" } });
        } catch {
          return new Response("error", { status: 400, headers: { "Cache-Control": "no-store" } });
        }
      }
      // Cloudflare Actions 中转上传/API：自带 admin_password 鉴权（?token=），跳过全局 Bearer 校验
      if (path === "/api/cloud/relay-put" || path === "/api/cloud/relay-api" || path === "/api/bili/relay") {
        try {
          return await handleApi(request, env, path, method, url);
        } catch (e) {
          return json({ success: false, error: String(e) }, 500);
        }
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

    // ===== PWA 资源 =====
    if (path === "/manifest.webmanifest") {
      return new Response(PWA_MANIFEST, { headers: { "Content-Type": "application/manifest+json; charset=utf-8", "Cache-Control": "public, max-age=3600" } });
    }
    if (path === "/sw.js") {
      return new Response(SW_JS, { headers: { "Content-Type": "application/javascript; charset=utf-8", "Cache-Control": "no-cache" } });
    }
    if (path === "/icon-192.png" || path === "/icon-512.png") {
      const b64 = path === "/icon-192.png" ? APP_ICON_192 : APP_ICON_512;
      const bytes = Uint8Array.from(atob(b64), c => c.charCodeAt(0));
      return new Response(bytes, { headers: { "Content-Type": "image/png", "Cache-Control": "public, max-age=3600, stale-while-revalidate=86400" } });
    }
    if (path === "/icon.svg") {
      return new Response(APP_ICON_SVG, { headers: { "Content-Type": "image/svg+xml", "Cache-Control": "public, max-age=3600, stale-while-revalidate=86400" } });
    }
    // ===== 静态页面 =====
    if (path === "/" || path === "/index.html") {
      const etag = '"' + INDEX_HTML.length.toString(16) + '-' + INDEX_HTML.slice(0, 64).length.toString(16) + '"';
      if (request.headers.get("If-None-Match") === etag) {
        return new Response(null, { status: 304, headers: { ETag: etag, "Cache-Control": "no-cache" } });
      }
      return new Response(INDEX_HTML, {
        headers: { "Content-Type": "text/html; charset=utf-8", "Cache-Control": "no-cache", ETag: etag },
      });
    }
    return new Response("Not Found", { status: 404 });
  },
} satisfies ExportedHandler<Env>;

async function handleApi(request: Request, env: Env, path: string, method: string, url: URL): Promise<Response> {
  const db = env.DB;

  // 调试：返回当前 Worker 节点/出口信息（供测试 CF 中转对 139 的链路）
  if (path === '/api/debug/egress' && method === 'GET') {
    const cf = (request as any).cf || {};
    let egressIp = '';
    try {
      const r = await fetch('https://api.ipify.org?format=json');
      egressIp = (await r.json() as any).ip || '';
    } catch {}
    return json({ colo: cf.colo || '', country: cf.country || '', city: cf.city || '',
                  asn: cf.asn || '', asOrganization: cf.asOrganization || '', egressIp });
  }

  // 139 真实上传测速：Worker 上传一个随机块到 139 并删除，返回吞吐速度
  if (path === "/api/speedtest139" && method === "POST") {
    try {
      const authRow = await db.prepare("SELECT value FROM settings WHERE key='mobile139_auth'").first<{ value: string }>();
      const rootRow = await db.prepare("SELECT value FROM settings WHERE key='mobile139_remote_root'").first<{ value: string }>();
      if (!authRow) return json({ success: false, error: '未配置移动云盘 Authorization' }, 400);
      let auth = authRow.value || '';
      try { auth = JSON.parse(auth); } catch {}
      auth = String(auth).replace(/^Basic\s+/i, '').trim();
      const phone = atob(auth).split(':')[1];
      let remoteRoot = rootRow ? rootRow.value : '';
      try { remoteRoot = JSON.parse(remoteRoot); } catch {}
      remoteRoot = String(remoteRoot || '').trim().replace(/^\/+|\/+$/g, '');

      const call139 = async (p: string, body: any, catalog = '/'): Promise<any> => {
        const ts = new Date(Date.now() + 8 * 3600_000).toISOString().replace('T', ' ').slice(0, 19);
        const rnd = Array.from(crypto.getRandomValues(new Uint8Array(16)), b => 'abcdefghijklmnopqrstuvwxyz0123456789'[b % 36]).join('');
        const sb = JSON.stringify({ catalogID: catalog, sortDirection: 1, startNumber: 1, endNumber: 100,
          filterType: 0, catalogSortType: 0, contentSortType: 0, commonAccountInfo: { account: phone, accountType: 1 } });
        const H: Record<string, string> = {
          'Accept': 'application/json, text/plain, */*', 'Authorization': `Basic ${auth}`,
          'CMS-DEVICE': 'default', 'Content-Type': 'application/json;charset=UTF-8',
          'Inner-Hcy-Router-Https': '1', 'Caller': 'web', 'mcloud-channel': '1000101',
          'mcloud-client': '10701', 'mcloud-route': '001', 'mcloud-version': '7.14.0',
          'mcloud-sign': `${ts},${rnd},${sign139(sb, ts, rnd)}`,
          'Origin': 'https://yun.139.com', 'Referer': 'https://yun.139.com/w/',
          'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0.0.0 Safari/537.36',
          'x-DeviceInfo': '||9|7.14.0|chrome|120.0.0.0|||windows 10||zh-CN|||',
          'x-huawei-channelSrc': '10000034', 'x-inner-ntwk': '2', 'x-m4c-caller': 'PC', 'x-m4c-src': '10002',
          'x-SvcType': '1', 'x-yun-api-version': 'v1', 'x-yun-app-channel': '10000034',
          'x-yun-channel-source': '10000034',
          'x-yun-client-info': '||9|7.14.0|chrome|120.0.0.0|||windows 10||zh-CN|||dW5kZWZpbmVk||',
          'x-yun-module-type': '100', 'x-yun-svc-type': '1',
        };
        const raw = JSON.stringify(body);
        const resp = await fetch('https://personal-kd-njs.yun.139.com/hcy' + p, { method: 'POST', headers: H, body: raw });
        const j = await resp.json() as any;
        if (String(j.code) !== '0000') throw new Error(`${p}: ${j.code} ${j.desc || j.message || ''}`);
        return j.data;
      };

      const MB = 2; // 测试 2MB
      const testBytes = new Uint8Array(MB * 1024 * 1024);
      // getRandomValues 单次上限 64KB，分块填充
      const rndChunk = new Uint8Array(64 * 1024);
      for (let off = 0; off < testBytes.length; off += rndChunk.length) {
        crypto.getRandomValues(rndChunk);
        testBytes.set(rndChunk.subarray(0, Math.min(rndChunk.length, testBytes.length - off)), off);
      }
      const digest = await sha256hex(testBytes);
      // 找/建测试目录
      let parent = '/';
      for (const part of [remoteRoot, '_speedtest'].filter(Boolean)) {
        const list = await call139('/file/list', { parentFileId: parent, pageInfo: { pageCursor: '', pageSize: 100, orderBy: 'updated_at', orderDirection: 'DESC' }, commonAccountInfo: { account: phone, accountType: 1 } }, parent);
        const hit = (list?.items || []).find((x: any) => x.name === part && x.type === 'folder');
        if (hit) parent = hit.fileId;
        else parent = (await call139('/file/create', { parentFileId: parent, name: part, type: 'folder' }, parent)).fileId;
      }
      const parts = [{ partNumber: 1, partSize: testBytes.length, parallelHashCtx: { partOffset: 0 } }];
      const created = await call139('/file/create', {
        parentFileId: parent, name: `speedtest_${Date.now()}.bin`, type: 'file',
        contentHash: digest, contentHashAlgorithm: 'SHA256', contentType: 'application/octet-stream',
        size: testBytes.length, fileRenameMode: 'auto_rename', partInfos: parts,
      }, parent);
      const fid = created.fileId;
      let uploadSpeed = 0, rtt = 0, ok = false;
      if (created.rapidUpload) {
        ok = true; uploadSpeed = -1; // 秒传，未真正传输
      } else {
        const uploadUrl = (created.partInfos || [])[0]?.uploadUrl || '';
        if (!uploadUrl) throw new Error('未拿到 uploadUrl');
        const t0 = Date.now();
        const r = await fetch(uploadUrl, { method: 'PUT', headers: { 'Content-Type': 'application/octet-stream', 'Content-Length': String(testBytes.length) }, body: testBytes });
        rtt = Date.now() - t0;
        if (!r.ok) throw new Error(`PUT 失败 ${r.status}`);
        uploadSpeed = MB * 1024 / Math.max(0.001, rtt / 1000);
        await call139('/file/complete', { fileId: fid, uploadId: created.uploadId || '', contentHash: digest, contentHashAlgorithm: 'SHA256', size: testBytes.length }, parent);
        ok = true;
      }
      // 删除测试文件
      try { await call139('/recyclebin/batchTrash', { fileIds: [fid] }, '/'); } catch {}
      const cf = (request as any).cf || {};
      return json({ success: ok, colo: cf.colo || '', rttMs: rtt,
                    speedKBs: Math.round(uploadSpeed), rapid: uploadSpeed === -1,
                    message: uploadSpeed === -1 ? '秒传(未实际传输)' : `上传 ${MB}MB 用时 ${(rtt/1000).toFixed(1)}s` });
    } catch (e) {
      return json({ success: false, error: String(e).slice(0, 200) }, 500);
    }
  }

  // 解析视频源名称（输入ID/链接自动获取名称）
  if (path === "/api/sources/resolve" && method === "GET") {
    const type = url.searchParams.get("type") || "";
    const rawId = url.searchParams.get("id") || "";
    try {
      const cookie = await getBiliCookie(env.DB);
      const name = await resolveSourceName(type, rawId, cookie);
      return json({ success: true, name });
    } catch (e) {
      return json({ success: false, error: e instanceof Error ? e.message : String(e) });
    }
  }

  // AI 命名历史（提示词/风格记录）
  if (path === "/api/ai/history" && method === "GET") {
    try {
      await db.prepare("CREATE TABLE IF NOT EXISTS ai_rename_history (id INTEGER PRIMARY KEY AUTOINCREMENT, source_id INTEGER, role TEXT, content TEXT, created_at TEXT)").run();
    } catch {}
    const sid = url.searchParams.get("source_id");
    const limit = Math.min(200, Number(url.searchParams.get("limit")) || 50);
    let sql = "SELECT * FROM ai_rename_history";
    const binds: any[] = [];
    if (sid) { sql += " WHERE source_id=?"; binds.push(Number(sid)); }
    sql += " ORDER BY id DESC LIMIT ?"; binds.push(limit);
    const { results } = await db.prepare(sql).bind(...binds).all();
    return json({ success: true, data: results });
  }
  if (path === "/api/ai/history/clear" && method === "POST") {
    try { await db.prepare("DELETE FROM ai_rename_history").run(); } catch {}
    return json({ success: true, message: "已清空 AI 命名历史" });
  }
  // B站视频分P信息（视频详情页）
  if (path === "/api/bili/pages" && method === "GET") {
    const bvid = url.searchParams.get("bvid") || "";
    try {
      const d = await getBiliVideoPages(bvid, await getBiliCookie(db));
      return json({ success: true, data: d });
    } catch (e) {
      return json({ success: false, error: e instanceof Error ? e.message : String(e) }, 500);
    }
  }
  // B站搜索调试
  if (path === "/api/bili/searchraw" && method === "GET") {
    try {
      const stype = url.searchParams.get("type") || "bangumi";
      const q = (url.searchParams.get("q") || "").trim();
      return json({ success: true, data: await searchBiliRaw(stype, q, await getBiliCookie(db)) });
    } catch (e) { return json({ success: false, error: String(e) }, 500); }
  }
  // 我的收藏夹（创建+关注）
  if (path === "/api/bili/favs" && method === "GET") {
    const q = (url.searchParams.get("q") || "").trim().toLowerCase();
    const qu = (url.searchParams.get("uid") || "").trim();
    try {
      let uid = qu;
      if (!uid) {
        try {
          const row = await db.prepare("SELECT value FROM settings WHERE key='dedeuserid'").first<any>();
          if (row) { try { uid = String(JSON.parse(row.value)); } catch { uid = String(row.value); } }
        } catch {}
      }
      let list = await getUserFavorites(await getBiliCookie(db), uid);
      if (q) list = list.filter((x: any) => String(x.name || "").toLowerCase().includes(q));
      return json({ success: true, data: list });
    } catch (e) { return json({ success: false, error: e instanceof Error ? e.message : String(e) }, 500); }
  }
  // 校验收藏夹（添加源时提示是否有效）
  if (path === "/api/bili/favs/validate" && method === "GET") {
    const fid = (url.searchParams.get("fid") || "").trim();
    if (!fid) return json({ success: false, error: "缺少 fid" }, 400);
    try { return json({ success: true, data: await validateFavorite(fid, await getBiliCookie(db)) }); }
    catch (e) { return json({ success: false, error: e instanceof Error ? e.message : String(e) }, 500); }
  }
  // 关注的 UP 主
  if (path === "/api/bili/followings" && method === "GET") {
    try { return json({ success: true, data: await getUserFollowings(await getBiliCookie(db)) }); }
    catch (e) { return json({ success: false, error: e instanceof Error ? e.message : String(e) }, 500); }
  }
  // UP主课程列表（pugv）
  if (path === "/api/bili/pugv" && method === "GET") {
    const mid = (url.searchParams.get("mid") || "").trim();
    if (!mid) return json({ success: false, error: "缺少 mid" }, 400);
    try { return json({ success: true, data: await getPugvUpCourses(mid, await getBiliCookie(db)) }); }
    catch (e) { return json({ success: false, error: e instanceof Error ? e.message : String(e) }, 500); }
  }
  // 番剧各季度列表（用于 selected_seasons 选择）
  if (path === "/api/bili/seasons" && method === "GET") {
    const ssid = (url.searchParams.get("ssid") || "").trim();
    try {
      const list = await getBangumiSeasons(ssid, await getBiliCookie(db));
      return json({ success: true, data: list });
    } catch (e) { return json({ success: false, error: e instanceof Error ? e.message : String(e) }, 500); }
  }
  // UP主投稿视频列表（用于源级 selected_videos 选择）
  if (path === "/api/bili/space" && method === "GET") {
    const mid = (url.searchParams.get("mid") || "").trim();
    const q = (url.searchParams.get("q") || "").trim();
    const page = Math.max(1, Number(url.searchParams.get("page") || 1) || 1);
    const page_size = Math.min(50, Math.max(1, Number(url.searchParams.get("page_size") || 20) || 20));
    if (!mid) return json({ success: false, error: "缺少 mid" }, 400);
    try {
      const r = await getUserVideosPage(mid, await getBiliCookie(db), page, page_size, q);
      return json({ success: true, data: r.list, total: r.total });
    } catch (e) { return json({ success: false, error: e instanceof Error ? e.message : String(e) }, 500); }
  }
  // 我的合集/系列（创建+关注）
  if (path === "/api/bili/collections" && method === "GET") {
    const q = (url.searchParams.get("q") || "").trim().toLowerCase();
    const qu = (url.searchParams.get("uid") || "").trim();
    try {
      let uid = qu;
      if (!uid) {
        try {
          const row = await db.prepare("SELECT value FROM settings WHERE key='dedeuserid'").first<any>();
          if (row) { try { uid = String(JSON.parse(row.value)); } catch { uid = String(row.value); } }
        } catch {}
      }
      let list = await getUserCollections(await getBiliCookie(db), uid);
      if (q) list = list.filter((x: any) => String(x.name || "").toLowerCase().includes(q));
      return json({ success: true, data: list });
    } catch (e) { return json({ success: false, error: e instanceof Error ? e.message : String(e) }, 500); }
  }
  // B站搜索（UP主 / 番剧）
  if (path === "/api/bili/search" && method === "GET") {
    const stype = url.searchParams.get("type") || "user";
    const q = (url.searchParams.get("q") || "").trim();
    const page = Math.max(1, Number(url.searchParams.get("page") || 1) || 1);
    const page_size = Math.min(100, Math.max(1, Number(url.searchParams.get("page_size") || 50) || 50));
    if (!q) return json({ success: false, error: "缺少搜索词" }, 400);
    try {
      const r = await searchBiliPage(stype, q, await getBiliCookie(db), page, page_size);
      return json({ success: true, data: r.list, total: r.total, num_pages: r.numPages });
    } catch (e) {
      return json({ success: false, error: e instanceof Error ? e.message : String(e) }, 500);
    }
  }
  // ===== 对齐 bili-sync-up 的视频源操作端点 =====
  // PUT /api/video-sources/{type}/{id}/enabled  {enabled}
  // PUT /api/video-sources/{type}/{id}/scan-deleted  {scan_deleted_videos}
  // PUT /api/video-sources/{type}/{id}/scan-deleted-once  {scan_deleted_videos_once}
  // PUT /api/video-sources/{type}/{id}/download-options  {字段名:值}
  // PUT /api/video-sources/submission/{id}/selected-videos  {selected_videos:[...]}
  // POST /api/video-sources/{type}/{id}/reset-path  {new_path,apply_rename_rules,clean_empty_folders}
  // POST /api/video-sources/{type}/{id}/retry-charge-videos
  {
    const m = /^\/api\/video-sources\/([^/]+)\/(\d+)\/(enabled|scan-deleted|scan-deleted-once|download-options|selected-videos|reset-path|retry-charge-videos)$/.exec(path);
    if (m) {
      const [, stype, sid, action] = m;
      if (action === 'retry-charge-videos' && method === 'POST') {
        return json({ success: true, resetted: false, message: '没有可重试的充电视频', resetted_videos_count: 0, resetted_pages_count: 0 });
      }
      if (method === 'PUT') {
        let body: any = {};
        try { body = await request.json() as any; } catch {}
        if (action === 'enabled') {
          const v = body.enabled ? 1 : 0;
          await db.prepare("UPDATE sources SET enabled=?,updated_at=? WHERE id=?").bind(v, now(), sid).run();
          return json({ success: true, enabled: !!v, message: v ? '视频源已启用' : '视频源已禁用' });
        }
        if (action === 'scan-deleted') {
          const v = body.scan_deleted_videos ? 1 : 0;
          // 互斥：开持续扫描时清掉 once（对齐原版 resolve_scan_deleted_modes）
          await db.prepare("UPDATE sources SET scan_deleted_videos=?, scan_deleted_once=0, updated_at=? WHERE id=?").bind(v, now(), sid).run();
          return json({ success: true, scan_deleted_videos: !!v, scan_deleted_once: false, message: '设置已更新' });
        }
        if (action === 'scan-deleted-once') {
          const v = body.scan_deleted_videos_once ? 1 : 0;
          // 互斥：开 once 时清掉持续扫描
          await db.prepare("UPDATE sources SET scan_deleted_once=?, scan_deleted_videos=0, updated_at=? WHERE id=?").bind(v, now(), sid).run();
          return json({ success: true, scan_deleted_videos: false, scan_deleted_once: !!v, message: '设置已更新' });
        }
        if (action === 'selected-videos') {
          const arr = Array.isArray(body.selected_videos) ? body.selected_videos : [];
          await db.prepare("UPDATE sources SET selected_videos=?,updated_at=? WHERE id=?").bind(JSON.stringify(arr), now(), sid).run();
          return json({ success: true, message: '历史投稿选择已更新' });
        }
        if (action === 'download-options') {
          const map: Record<string, string> = {
            audio_only: 'audio_only', audio_only_m4a_only: 'audio_only_m4a_only',
            flat_folder: 'flat_folder', generate_image_post_video: 'generate_image_post_video',
            split_chapters_after_download: 'split_chapters_after_download',
            download_charge_videos: 'download_charge_videos', use_dynamic_api: 'use_dynamic_api',
            download_danmaku: 'download_danmaku', download_subtitle: 'download_subtitle',
            download_ai_subtitle: 'download_ai_subtitle', ai_subtitle_language: 'ai_subtitle_language',
            filter_option: 'filter_option',
          };
          const sets: string[] = []; const vals: any[] = [];
          for (const [k, col] of Object.entries(map)) {
            if (body[k] === undefined) continue;
            let v = body[k];
            if (k === 'filter_option') v = v ? (typeof v === 'string' ? v : JSON.stringify(v)) : '';
            else if (typeof v === 'boolean') v = v ? 1 : 0;
            sets.push(`${col}=?`); vals.push(v);
          }
          if (sets.length) {
            sets.push('updated_at=?'); vals.push(now(), sid);
            await db.prepare(`UPDATE sources SET ${sets.join(',')} WHERE id=?`).bind(...vals).run();
          }
          const row = await db.prepare("SELECT * FROM sources WHERE id=?").bind(sid).first<any>();
          return json({ success: true, message: '设置已更新', ...(row || {}) });
        }
      }
      if (action === 'reset-path' && method === 'POST') {
        let body: any = {}; try { body = await request.json() as any; } catch {}
        const np = String(body.new_path || '');
        await db.prepare("UPDATE sources SET cloud_dir=?,updated_at=? WHERE id=?").bind(np, now(), sid).run();
        return json({ success: true, new_path: np, moved_files_count: 0, message: '路径已重设' });
      }
    }
  }

  // 视频源列表
  if (path === "/api/sources" && method === "GET") {
    const { results } = await db.prepare("SELECT * FROM sources ORDER BY id").all();
    // 对齐 bili-sync-up：每个源的最新视频发布时间（取 synced_items 最大的 upload_date）
    let latestRows: any[] = [];
    try {
      const r = await db.prepare("SELECT source_id, MAX(upload_date) AS latest FROM synced_items WHERE status='synced' AND upload_date IS NOT NULL AND upload_date<>'' GROUP BY source_id").all();
      latestRows = (r.results || []) as any[];
    } catch {}
    const latestMap = new Map<number, string>();
    for (const r of latestRows) {
      const raw = String(r.latest || '');
      if (/^\d{8}$/.test(raw)) latestMap.set(Number(r.source_id), `${raw.slice(0,4)}-${raw.slice(4,6)}-${raw.slice(6,8)} 00:00:00`);
    }
    const out = (results as any[]).map((row) => ({ ...row, latest_row_at: latestMap.get(Number(row.id)) || null }));
    return json({ success: true, data: out });
  }
  // 添加/更新视频源
  if (path === "/api/sources" && method === "POST") {
    const body = await request.json() as any;
    const hasId = body.id !== undefined && body.id !== null;
    if (!hasId && (!body.type || !body.name)) return json({ success: false, error: "缺少 type/name" }, 400);
    if (!hasId) {
      const okTypes = ["submission","favorite","watch_later","collection","bangumi","youtube","douyin","tiktok","manga","pugv"];
      if (!okTypes.includes(body.type)) return json({ success: false, error: "不支持的源类型" }, 400);
      const ex = await db.prepare("SELECT id FROM sources WHERE type=? AND COALESCE(source_id,'')=?").bind(body.type, String(body.source_id || "")).first<any>();
      if (ex) return json({ success: false, error: "该视频源已存在" }, 409);
    }
    // 源字段（对齐 bili-sync-up），bool 转 0/1
    const cols = ['name','enabled','source_id','path','cloud_dir','property','scan_deleted_videos','scan_deleted_once',
      'keyword_filters','blacklist_keywords','whitelist_keywords','min_duration','max_duration',
      'download_subtitle','download_danmaku','audio_only','flat_folder','ai_rename','ai_rename_prompt','season_structure',
      'ai_subtitle_language','generate_image_post_video','published_after','published_before','audio_only_m4a_only','subtitle_language',
      'download_ai_subtitle','download_charge_videos','split_chapters_after_download','use_dynamic_api',
      'collection_aggregate_enabled','download_all_seasons','collection_type','cover',
      'ai_rename_video_prompt','ai_rename_audio_prompt','filter_option','selected_seasons','selected_videos',
      'ai_rename_enable_multi_page','ai_rename_enable_collection','ai_rename_enable_bangumi','ai_rename_rename_parent_dir'];
    const boolCols = new Set(['enabled','scan_deleted_videos','scan_deleted_once','download_subtitle','download_danmaku','audio_only','flat_folder','ai_rename','season_structure','generate_image_post_video','audio_only_m4a_only','download_ai_subtitle','download_charge_videos','split_chapters_after_download','use_dynamic_api','collection_aggregate_enabled','download_all_seasons','ai_rename_enable_multi_page','ai_rename_enable_collection','ai_rename_enable_bangumi','ai_rename_rename_parent_dir']);
    // 未传字段用 schema 默认值（对齐 bili-sync-up），避免 undefined→0
    const defaults: Record<string, any> = {
      enabled: 1, scan_deleted_videos: 0, scan_deleted_once: 0,
      download_subtitle: 1, download_danmaku: 1, audio_only: 0, flat_folder: 0,
      ai_rename: 0, season_structure: 1, generate_image_post_video: 0, audio_only_m4a_only: 0,
      path: '', cloud_dir: '', property: {}, keyword_filters: '', blacklist_keywords: '', whitelist_keywords: '',
      min_duration: 0, max_duration: 0, ai_rename_prompt: '', ai_subtitle_language: 'zh-CN',
      published_after: '', published_before: '', subtitle_language: '', source_id: '',
      download_ai_subtitle: 1, download_charge_videos: 1, split_chapters_after_download: 0, use_dynamic_api: 0,
      collection_aggregate_enabled: 0, download_all_seasons: 0, collection_type: 'season', cover: '',
      ai_rename_video_prompt: '', ai_rename_audio_prompt: '', filter_option: '', selected_seasons: '', selected_videos: '',
      ai_rename_enable_multi_page: 0, ai_rename_enable_collection: 0, ai_rename_enable_bangumi: 0, ai_rename_rename_parent_dir: 0,
    };
    let oldSrc: any = null;
    if (hasId) { try { oldSrc = await db.prepare("SELECT * FROM sources WHERE id=?").bind(body.id).first<any>(); } catch {} }
    const vals = cols.map(c => {
      // 更新时：前端未提交的字段保留旧值，避免整行覆盖导致 path/filter_option 等丢失
      if (hasId && oldSrc && !(c in body)) return oldSrc[c] ?? defaults[c];
      let v = body[c];
      if (v === undefined || v === null) v = defaults[c];
      if (boolCols.has(c)) v = v ? 1 : 0;
      if (c === 'property') return typeof v === 'string' ? (v || '{}') : JSON.stringify(v || {});
      if (c === 'filter_option') return typeof v === 'string' ? v : JSON.stringify(v ?? null);
      if (typeof v === 'string') return v;
      if (typeof v === 'number') return v;
      return boolCols.has(c) ? 0 : '';
    });
    if (hasId) {
      const sets = cols.map(c => `${c}=?`).join(',');
      await db.prepare(`UPDATE sources SET ${sets},updated_at=? WHERE id=?`).bind(...vals, now(), body.id).run();
      // 云盘目录/源名变化 → 排队迁移旧云盘文件
      try {
        if (oldSrc) {
          let remoteRoot = "";
          try {
            const rr = await db.prepare("SELECT value FROM settings WHERE key='mobile139_remote_root'").first<any>();
            if (rr) { try { remoteRoot = String(JSON.parse(rr.value) || ""); } catch { remoteRoot = String(rr.value || ""); } }
          } catch {}
          const platformOf = (t: string) => t === "youtube" ? "YouTube" : t === "douyin" ? "抖音" : t === "tiktok" ? "TikTok" : "B站";
          const relFor = (t: string, nm: string, cd: string) => {
            const sub = String(cd || "").trim() || `${platformOf(t)}/${nm || ""}`;
            return [remoteRoot, sub].filter(Boolean).join("/");
          };
          const oldRel = relFor(oldSrc.type, oldSrc.name, oldSrc.cloud_dir);
          const newName = body.name !== undefined ? body.name : oldSrc.name;
          const newCloudDir = body.cloud_dir !== undefined ? body.cloud_dir : oldSrc.cloud_dir;
          const newRel = relFor(oldSrc.type, newName, newCloudDir);
          if (oldRel && newRel && oldRel !== newRel) {
            try { await db.prepare("CREATE TABLE IF NOT EXISTS pending_source_moves (id INTEGER PRIMARY KEY AUTOINCREMENT, source_id INTEGER, name TEXT, old_rel_dir TEXT, new_rel_dir TEXT, created_at TEXT, updated_at TEXT)").run(); } catch {}
            const exMove = await db.prepare("SELECT id FROM pending_source_moves WHERE source_id=?").bind(body.id).first<any>();
            if (exMove) {
              await db.prepare("UPDATE pending_source_moves SET name=?, new_rel_dir=?, updated_at=? WHERE id=?").bind(String(newName || ""), newRel, now(), exMove.id).run();
            } else {
              await db.prepare("INSERT INTO pending_source_moves(source_id,name,old_rel_dir,new_rel_dir,created_at,updated_at) VALUES(?,?,?,?,?,?)").bind(body.id, String(newName || ""), oldRel, newRel, now(), now()).run();
            }
          }
        }
      } catch {}
    } else {
      const ins = ['type', ...cols];
      const placeholders = ins.map(() => '?').join(',');
      await db.prepare(`INSERT INTO sources (${ins.join(',')},created_at,updated_at) VALUES (${placeholders},?,?)`).bind(body.type, ...vals, now(), now()).run();
    }
    return json({ success: true });
  }
  // 删除视频源：关联视频加入云盘删除队列并清掉记录
  if (path.startsWith("/api/sources/") && method === "DELETE") {
    const id = path.split("/")[3];
    let src: any = null;
    try { src = await db.prepare("SELECT * FROM sources WHERE id=?").bind(id).first<any>(); } catch {}
    // 源不存在时直接返回，绝不能构造 rel_dir 入队（否则会整目录删除云盘根/平台目录）
    if (!src) return json({ success: true, message: "源不存在，无需删除" });
    try { await db.prepare("CREATE TABLE IF NOT EXISTS pending_deletions (id INTEGER PRIMARY KEY AUTOINCREMENT, video_key TEXT, title TEXT, created_at TEXT)").run(); } catch {}
    try { await db.prepare("CREATE TABLE IF NOT EXISTS pending_source_deletions (id INTEGER PRIMARY KEY AUTOINCREMENT, source_id INTEGER, name TEXT, type TEXT, rel_dir TEXT, created_at TEXT)").run(); } catch {}
    try {
      let remoteRoot = "";
      try {
        const rr = await db.prepare("SELECT value FROM settings WHERE key='mobile139_remote_root'").first<any>();
        if (rr) { try { remoteRoot = String(JSON.parse(rr.value) || ""); } catch { remoteRoot = String(rr.value || ""); } }
      } catch {}
      const stype = String(src?.type || "");
      const platform = stype === "youtube" ? "YouTube" : stype === "douyin" ? "抖音" : stype === "tiktok" ? "TikTok" : "B站";
      const subDir = String(src?.cloud_dir || "").trim() || `${platform}/${src?.name || ""}`;
      const relDir = [remoteRoot, subDir].filter(Boolean).join("/");
      await db.prepare("INSERT INTO pending_source_deletions(source_id,name,type,rel_dir,created_at) VALUES(?,?,?,?,?)")
        .bind(id, src?.name || "", stype, relDir, now()).run();
    } catch {}
    const { results } = await db.prepare("SELECT item_key,title FROM synced_items WHERE source_id=?").bind(id).all();
    for (const r of results as any[]) {
      const vk = String(r.item_key || "").split(" ").pop() || "";
      if (vk) await db.prepare("INSERT INTO pending_deletions(video_key,title,created_at) VALUES(?,?,?)").bind(vk, r.title || "", now()).run();
    }
    try { await db.prepare("DELETE FROM danmaku_refresh WHERE source_id=?").bind(id).run(); } catch {}
    // 清理该源的所有引用表残留，避免 pending_source_moves 继续迁移已删源目录
    try { await db.prepare("DELETE FROM download_tasks WHERE source_id=?").bind(id).run(); } catch {}
    try { await db.prepare("DELETE FROM ai_rename_history WHERE source_id=?").bind(id).run(); } catch {}
    try { await db.prepare("DELETE FROM pending_source_moves WHERE source_id=?").bind(id).run(); } catch {}
    await db.prepare("DELETE FROM synced_items WHERE source_id=?").bind(id).run();
    await db.prepare("DELETE FROM sources WHERE id=?").bind(id).run();
    return json({ success: true, message: "源已删除，关联云盘文件（含元数据/封面）将在下次同步时清理并清理空目录" });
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

  // 通知状态 + 测试推送（对齐 bili-sync-up /api/notification/status|test）
  if (path === "/api/notification/status" && method === "GET") {
    const { results } = await db.prepare("SELECT key,value FROM settings").all<any>();
    const cfg: Record<string, any> = {};
    for (const r of results) { try { cfg[r.key] = JSON.parse(r.value); } catch { cfg[r.key] = r.value; } }
    const channel = String(cfg.notify_channel || cfg.active_channel || 'none');
    const configured = channel === 'serverchan' ? !!cfg.serverchan_key
      : channel === 'serverchan3' ? !!(cfg.serverchan3_uid && cfg.serverchan3_sendkey)
      : channel === 'wecom' ? !!(cfg.wecom_webhook || cfg.wecom_webhook_url)
      : channel === 'webhook' ? !!cfg.webhook_url
      : false;
    return json({ success: true, data: { configured, enabled: channel !== 'none', channel } });
  }
  if (path === "/api/notification/test" && method === "POST") {
    const { results } = await db.prepare("SELECT key,value FROM settings").all<any>();
    const cfg: Record<string, any> = {};
    for (const r of results) { try { cfg[r.key] = JSON.parse(r.value); } catch { cfg[r.key] = r.value; } }
    const channel = String(cfg.notify_channel || cfg.active_channel || 'none');
    const title = 'Bili Sync 测试推送';
    const content = '这是一条测试推送消息。\n如果您收到此消息，说明通知配置正确。';
    try {
      let url = '', body: any = null, headers: Record<string,string> = { 'Content-Type': 'application/json' };
      if (channel === 'serverchan') {
        url = `https://sctapi.ftqq.com/${cfg.serverchan_key}.send`;
        body = { title, desp: content };
      } else if (channel === 'serverchan3') {
        url = `https://${cfg.serverchan3_uid}.push.ft07.com/send/${cfg.serverchan3_sendkey}.send`;
        body = { title, desp: content };
      } else if (channel === 'wecom') {
        url = String(cfg.wecom_webhook || cfg.wecom_webhook_url || '');
        body = { msgtype: 'text', text: { content: `${title}\n${content}` } };
      } else if (channel === 'webhook') {
        url = String(cfg.webhook_url || '');
        body = { source: 'bili-sync-cf', title, content, channel: 'webhook', event: 'test_notification', sent_at: new Date().toISOString() };
        const bearer = String(cfg.webhook_bearer || cfg.webhook_bearer_token || '');
        if (bearer) headers['Authorization'] = `Bearer ${bearer}`;
      } else {
        return json({ success: false, error: '未选择通知渠道' }, 400);
      }
      const resp = await fetch(url, { method: 'POST', headers, body: JSON.stringify(body) });
      return json({ success: resp.ok, message: resp.ok ? '测试推送已发送' : `推送失败 HTTP ${resp.status}` });
    } catch (e: any) {
      return json({ success: false, error: String(e) }, 500);
    }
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

  // B站媒体中转：Actions -> Worker -> B站 CDN（解决 GitHub runner 出口被 B站 412/403 风控）
  // 只放行 B站媒体域名，带 admin_password 鉴权，支持 Range 流式透传。
  if (path === "/api/bili/relay" && method === "GET") {
    const token = url.searchParams.get("token") || bearer(request);
    const pwd = await getPassword(env);
    if (!token || token !== pwd) return json({ success: false, error: "unauthorized" }, 401);
    const target = url.searchParams.get("url") || "";
    try {
      const u = new URL(target);
      const hostOk = /(^|\.)(hdslb\.com|bilivideo\.com|biliapi\.net|bilibili\.com)$/i.test(u.hostname);
      if (u.protocol !== "https:" || !hostOk) return json({ success: false, error: "bad host" }, 400);
      const headers: Record<string, string> = {
        "Referer": "https://www.bilibili.com/",
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
      };
      const range = request.headers.get("Range");
      if (range) headers["Range"] = range;
      const r = await fetch(target, { headers });
      const outHeaders = new Headers();
      for (const h of ["Content-Type", "Content-Length", "Content-Range", "Accept-Ranges", "ETag"]) {
        const v = r.headers.get(h);
        if (v) outHeaders.set(h, v);
      }
      return new Response(r.body, { status: r.status, headers: outHeaders });
    } catch (e) {
      return json({ success: false, error: String(e) }, 502);
    }
  }

  // 云盘上传中转：Actions -> Worker -> 139 OSS（解决 GitHub runner 到 139 带宽过低）
  // mode=139：用 admin_password 鉴权，PUT 到任意 https 预签名 URL
  // 默认模式：仅允许 cmecloud.cn（115 网盘历史路径）
  if (path === "/api/cloud/relay-put" && method === "PUT") {
    const target = url.searchParams.get("url") || "";
    const mode = (url.searchParams.get("mode") || "").toLowerCase();
    try {
      const u = new URL(target);
      if (u.protocol !== "https:") return json({ success: false, error: "https only" }, 400);
      if (mode === "139") {
        const token = url.searchParams.get("token") || bearer(request);
        const pwd = await getPassword(env);
        if (!token || token !== pwd) return json({ success: false, error: "unauthorized" }, 401);
      } else if (!/\.cmecloud\.cn$/i.test(u.hostname)) {
        return json({ success: false, error: "target host not allowed" }, 400);
      }
      // 流式转发：直接把请求 body 管道到 139，避免 arrayBuffer 一次性读入内存
      const contentLength = request.headers.get("Content-Length") || "";
      const r = await fetch(target, {
        method: "PUT",
        headers: {
          "Content-Type": "application/octet-stream",
          ...(contentLength ? { "Content-Length": contentLength } : {}),
        },
        body: request.body,
        duplex: 'half',
      } as RequestInit);
      return json({ success: r.ok, status: r.status, stream: true });
    } catch (e) {
      return json({ success: false, error: String(e) }, 500);
    }
  }

  // 139 API 中转：Actions -> Worker -> personal-kd-njs.yun.139.com（CF 网络直连，不走 socks5）
  if (path === "/api/cloud/relay-api" && method === "POST") {
    const token = url.searchParams.get("token") || bearer(request);
    const pwd = await getPassword(env);
    if (!token || token !== pwd) return json({ success: false, error: "unauthorized" }, 401);
    const apiPath = url.searchParams.get("path") || "";
    if (!/^\/[a-zA-Z0-9_\/-]+$/.test(apiPath)) return json({ success: false, error: "bad path" }, 400);
    try {
      const headers: Record<string, string> = {};
      request.headers.forEach((v, k) => { headers[k] = v; });
      const body = await request.text();
      const r = await fetch("https://personal-kd-njs.yun.139.com/hcy" + apiPath, {
        method: "POST", headers, body,
      });
      const text = await r.text();
      return new Response(text, { status: r.status, headers: { "Content-Type": "application/json; charset=utf-8" } });
    } catch (e) {
      return json({ success: false, error: String(e) }, 500);
    }
  }

  // B站扫码登录
  if (path === "/api/bili/qr/start" && method === "POST") {
    const r = await biliQrGenerate();
    return json({ success: true, token: r.token, qr_url: r.qr_url, message: "请用 B站 App 扫码" });
  }
  if (path === "/api/bili/qr/poll" && method === "POST") {
    const body = await request.json() as any;
    const r = await biliQrPoll(body.token || "");
    if (r.status === "success" && r.credential) {
      if (!r.credential.buvid3 || !r.credential.buvid4) {
        try {
          const b = await getBuvid();
          if (!r.credential.buvid3 && b.buvid3) r.credential.buvid3 = b.buvid3;
          if (!r.credential.buvid4 && b.buvid4) r.credential.buvid4 = b.buvid4;
        } catch {}
      }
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
  // 取消排队中的任务
  if (path.match(/^\/api\/jobs\/[^/]+\/cancel$/) && method === "POST") {
    const id = path.split("/")[3];
    const row = await db.prepare("SELECT status FROM sync_jobs WHERE id=?").bind(id).first<any>();
    if (!row) return json({ success: false, error: "任务不存在" }, 404);
    if (row.status === "pending") {
      await db.prepare("UPDATE sync_jobs SET status='cancelled', finished_at=? WHERE id=?").bind(now(), id).run();
      return json({ success: true, message: "任务已取消" });
    }
    if (row.status === "running") return json({ success: false, error: "运行中的任务无法取消" }, 400);
    return json({ success: false, error: "该任务已结束" }, 400);
  }

  // 待处理队列（删除/弹幕刷新）
  if (path === "/api/queues" && method === "GET") {
    try { await db.prepare("CREATE TABLE IF NOT EXISTS pending_deletions (id INTEGER PRIMARY KEY AUTOINCREMENT, video_key TEXT, title TEXT, created_at TEXT)").run(); } catch {}
    try { await db.prepare("CREATE TABLE IF NOT EXISTS pending_danmaku_refresh (id INTEGER PRIMARY KEY AUTOINCREMENT, bvid TEXT, title TEXT, created_at TEXT)").run(); } catch {}
    try { await db.prepare("CREATE TABLE IF NOT EXISTS danmaku_refresh (id INTEGER PRIMARY KEY AUTOINCREMENT, item_key TEXT NOT NULL UNIQUE, bvid TEXT, page INTEGER, title TEXT, upload_date TEXT, source_id INTEGER, remote_path TEXT, file_name TEXT, remote_file_id TEXT, last_update INTEGER, updated_at TEXT)").run(); } catch {}
    try { await db.prepare("CREATE TABLE IF NOT EXISTS pending_source_deletions (id INTEGER PRIMARY KEY AUTOINCREMENT, source_id INTEGER, name TEXT, type TEXT, rel_dir TEXT, created_at TEXT)").run(); } catch {}
    try { await db.prepare("CREATE TABLE IF NOT EXISTS download_tasks (id INTEGER PRIMARY KEY AUTOINCREMENT, job_id INTEGER, source_id INTEGER, source_name TEXT, bvid TEXT, title TEXT, status TEXT, error TEXT, created_at TEXT, updated_at TEXT)").run(); } catch {}
    try { await db.prepare("CREATE TABLE IF NOT EXISTS pending_source_moves (id INTEGER PRIMARY KEY AUTOINCREMENT, source_id INTEGER, name TEXT, old_rel_dir TEXT, new_rel_dir TEXT, created_at TEXT, updated_at TEXT)").run(); } catch {}
    try { await db.prepare("CREATE TABLE IF NOT EXISTS pending_file_uploads (id INTEGER PRIMARY KEY AUTOINCREMENT, source_id INTEGER, remote_path TEXT, file_name TEXT, video_key TEXT, content_b64 TEXT, size INTEGER, created_at TEXT)").run(); } catch {}
    const [del, dm, rf, sd, dt, sm] = await Promise.all([
      db.prepare("SELECT * FROM pending_deletions ORDER BY id DESC LIMIT 50").all(),
      db.prepare("SELECT * FROM pending_danmaku_refresh ORDER BY id DESC LIMIT 50").all(),
      db.prepare("SELECT * FROM danmaku_refresh ORDER BY updated_at DESC LIMIT 50").all(),
      db.prepare("SELECT * FROM pending_source_deletions ORDER BY id DESC LIMIT 50").all(),
      db.prepare("SELECT * FROM download_tasks ORDER BY id DESC LIMIT 100").all(),
      db.prepare("SELECT * FROM pending_source_moves ORDER BY id DESC LIMIT 50").all(),
    ]);
    return json({ success: true, data: { deletions: del.results || [], danmaku: dm.results || [], refresh: rf.results || [], source_deletions: sd.results || [], download_tasks: dt.results || [], source_moves: sm.results || [] } });
  }
  // 取消下载任务（pending/running）
  if (path.match(/^\/api\/download-tasks\/[^/]+\/cancel$/) && method === "POST") {
    const tid = path.split("/")[3];
    try { await db.prepare("CREATE TABLE IF NOT EXISTS download_tasks (id INTEGER PRIMARY KEY AUTOINCREMENT, job_id INTEGER, source_id INTEGER, source_name TEXT, bvid TEXT, title TEXT, status TEXT, error TEXT, created_at TEXT, updated_at TEXT)").run(); } catch {}
    const row = await db.prepare("SELECT status FROM download_tasks WHERE id=?").bind(tid).first<any>();
    if (!row) return json({ success: false, error: "任务不存在" }, 404);
    if (!["pending", "running"].includes(row.status)) return json({ success: false, error: "该任务已结束" }, 400);
    await db.prepare("UPDATE download_tasks SET status='cancelled', error='用户取消', updated_at=? WHERE id=?").bind(now(), tid).run();
    return json({ success: true, message: "下载任务已取消" });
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
    const jobId = url.searchParams.get("job_id");
    const conds: string[] = [];
    const binds: any[] = [];
    if (level) { conds.push("level=?"); binds.push(level); }
    if (jobId) { conds.push("job_id=?"); binds.push(Number(jobId)); }
    const sql = "SELECT * FROM sync_logs" + (conds.length ? " WHERE " + conds.join(" AND ") : "") + " ORDER BY id DESC LIMIT ?";
    binds.push(limit);
    const { results } = await db.prepare(sql).bind(...binds).all();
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
    const platform = url.searchParams.get("platform") || "";
    const status = url.searchParams.get("status") || "";
    const vidParam = url.searchParams.get("id");
    const sort = url.searchParams.get("sort") || "added_desc";
    const orderBy: Record<string, string> = {
      added_desc: "i.id DESC", added_asc: "i.id ASC",
      pub_desc: "i.upload_date DESC", pub_asc: "i.upload_date ASC",
      name_asc: "i.title ASC", name_desc: "i.title DESC",
      size_desc: "i.size DESC", size_asc: "i.size ASC",
    };
    const page = Math.max(1, Number(url.searchParams.get("page")) || 1);
    const pageSize = Math.min(100, Math.max(1, Number(url.searchParams.get("page_size")) || 24));
    let _show_deleted = false;
    try {
      const _sdRow = await db.prepare("SELECT value FROM settings WHERE key='scan_deleted_videos'").first<any>();
      if (_sdRow) { try { _show_deleted = !!JSON.parse(_sdRow.value); } catch { _show_deleted = String(_sdRow.value) === "true" || String(_sdRow.value) === "1"; } }
    } catch {}
    const conds: string[] = [];
    const binds: any[] = [];
    if (vidParam) { conds.push("i.id=?"); binds.push(Number(vidParam)); }
    if (sid) { conds.push("i.source_id=?"); binds.push(Number(sid)); }
    if (status) { conds.push("i.status=?"); binds.push(status); }
    else if (!_show_deleted) { conds.push("i.status!='deleted'"); }
    if (q) { conds.push("i.title LIKE ?"); binds.push(`%${q}%`); }
    if (platform) {
      const pmap: Record<string, string[]> = {
        "B站": ["submission", "favorite", "watch_later", "collection", "bangumi"],
        "YouTube": ["youtube"], "抖音": ["douyin"], "TikTok": ["tiktok"],
      };
      const types = pmap[platform] || [];
      if (types.length) {
        conds.push("s.type IN (" + types.map(() => "?").join(",") + ")");
        binds.push(...types);
      }
    }
    const where = " WHERE " + conds.join(" AND ");
    const totalRow = await db.prepare("SELECT count(*) c FROM synced_items i LEFT JOIN sources s ON i.source_id=s.id" + where).bind(...binds).first<any>();
    const total = totalRow?.c || 0;
    const totalPages = Math.max(1, Math.ceil(total / pageSize));
    const offset = (page - 1) * pageSize;
    const { results } = await db.prepare(
      "SELECT i.*, s.name AS source_name, s.type AS source_type FROM synced_items i LEFT JOIN sources s ON i.source_id=s.id" + where + " ORDER BY " + (orderBy[sort] || "i.id DESC") + " LIMIT ? OFFSET ?"
    ).bind(...binds, pageSize, offset).all();
    return json({ success: true, data: results, total, page, page_size: pageSize, total_pages: totalPages });
  }
  // 重置某视频：加入云盘删除队列并删除同步记录（下次同步重新下载上传）
  if (path.match(/^\/api\/videos\/[^/]+\/reset$/) && method === "POST") {
    const id = path.split("/")[3];
    const row = await db.prepare("SELECT item_key,title FROM synced_items WHERE id=?").bind(id).first<any>();
    if (!row) return json({ success: false, error: "视频不存在" }, 404);
    try { await db.prepare("CREATE TABLE IF NOT EXISTS pending_deletions (id INTEGER PRIMARY KEY AUTOINCREMENT, video_key TEXT, title TEXT, created_at TEXT)").run(); } catch {}
    const vk = String(row.item_key || "").split(" ").pop() || "";
    await db.prepare("INSERT INTO pending_deletions(video_key,title,created_at) VALUES(?,?,?)").bind(vk, row.title || "", now()).run();
    await db.prepare("DELETE FROM synced_items WHERE id=?").bind(id).run();
    return json({ success: true, message: "已重置：下次同步将重新下载并上传（旧云盘文件会先删除）" });
  }
  // 请求刷新某视频弹幕（加入队列，Actions 下次运行时重新抓取并替换云盘 ASS）
  if (path.match(/^\/api\/videos\/[^/]+\/danmaku$/) && method === "POST") {
    const id = path.split("/")[3];
    try {
      await db.prepare("CREATE TABLE IF NOT EXISTS pending_danmaku_refresh (id INTEGER PRIMARY KEY AUTOINCREMENT, bvid TEXT, title TEXT, created_at TEXT)").run();
    } catch {}
    const row = await db.prepare("SELECT item_key,title FROM synced_items WHERE id=?").bind(id).first<any>();
    if (!row) return json({ success: false, error: "视频不存在" }, 404);
    const bvid = String(row.item_key || "").split(" ").pop() || "";
    if (!/^BV/.test(bvid)) return json({ success: false, error: "仅支持B站视频刷新弹幕" }, 400);
    await db.prepare("INSERT INTO pending_danmaku_refresh(bvid,title,created_at) VALUES(?,?,?)").bind(bvid, row.title || "", now()).run();
    return json({ success: true, message: "已加入弹幕刷新队列，下次同步时执行" });
  }
  // 删除单个已同步视频：记录待删除请求（Actions 下次运行删云盘文件+映射）
  if (path.startsWith("/api/videos/") && method === "DELETE") {
    const id = path.split("/")[3];
    try {
      await db.prepare("CREATE TABLE IF NOT EXISTS pending_deletions (id INTEGER PRIMARY KEY AUTOINCREMENT, video_key TEXT, title TEXT, created_at TEXT)").run();
    } catch {}
    const row = await db.prepare("SELECT item_key,title FROM synced_items WHERE id=?").bind(id).first<any>();
    if (row) {
      const vk = String(row.item_key || "").split(" ").pop() || "";
      await db.prepare("INSERT INTO pending_deletions(video_key,title,created_at) VALUES(?,?,?)").bind(vk, row.title || "", now()).run();
    }
    // 保留一行 status='deleted'：既隐藏于面板，又继续作为 yt-dlp archive 防止重新下载
    await db.prepare("UPDATE synced_items SET status='deleted', updated_at=? WHERE id=?").bind(now(), id).run();
    return json({ success: true, message: "已加入删除队列，下次同步时删除云盘文件" });
  }

  // 数据库管理：统计
  if (path === "/api/db/stats" && method === "GET") {
    const [sources, videos, files, jobs, logs] = await Promise.all([
      db.prepare("SELECT count(*) c FROM sources").first<{ c: number }>(),
      db.prepare("SELECT count(*) c FROM synced_items WHERE status!='deleted'").first<{ c: number }>(),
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
      const r = await db.prepare("DELETE FROM sync_logs").run();
      n = r.success ? (r.meta?.changes || 0) : 0;
    } else if (what === "jobs") {
      // 只删终态任务，保留 pending/running（否则破坏 job_start/sync/report 状态回写）
      const r = await db.prepare("DELETE FROM sync_jobs WHERE status NOT IN ('pending','running')").run();
      n = r.success ? (r.meta?.changes || 0) : 0;
      try { await db.prepare("DELETE FROM download_tasks WHERE status NOT IN ('pending','running')").run(); } catch {}
    } else if (what === "orphan_files") {
      // 清理 synced_items 里已无对应源的孤儿记录
      const r = await db.prepare("DELETE FROM synced_items WHERE source_id NOT IN (SELECT id FROM sources)").run();
      n = r.success ? (r.meta?.changes || 0) : 0;
    } else if (what === "ai_history") {
      try { await db.prepare("CREATE TABLE IF NOT EXISTS ai_rename_history (id INTEGER PRIMARY KEY AUTOINCREMENT, source_id INTEGER, role TEXT, content TEXT, created_at TEXT)").run(); } catch {}
      const r = await db.prepare("DELETE FROM ai_rename_history").run();
      n = r.success ? (r.meta?.changes || 0) : 0;
    } else if (what === "queue_history") {
      // 删除已结束的任务记录（保留 pending/running）
      const r = await db.prepare("DELETE FROM sync_jobs WHERE status NOT IN ('pending','running')").run();
      n = r.success ? (r.meta?.changes || 0) : 0;
      try { await db.prepare("DELETE FROM download_tasks WHERE status NOT IN ('pending','running')").run(); } catch {}
    } else if (what === "vacuum") {
      try { await db.prepare("PRAGMA optimize").run(); } catch {}
    } else if (what === "all") {
      await db.prepare("DELETE FROM sync_logs").run();
      await db.prepare("DELETE FROM sync_jobs WHERE status NOT IN ('pending','running')").run();
      await db.prepare("DELETE FROM synced_items WHERE source_id NOT IN (SELECT id FROM sources)").run();
      try { await db.prepare("DELETE FROM ai_rename_history").run(); } catch {}
    } else {
      return json({ success: false, error: "未知清理项" }, 400);
    }
    return json({ success: true, cleaned: n, message: "清理完成" });
  }

  return json({ success: false, error: "Not Found" }, 404);
}

// ===== 前端页面（bili-sync-up 风格简化版）=====

