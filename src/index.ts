/**
 * bili-sync-cf Worker 入口
 * 前端：视频源/设置/云盘/状态管理页（bili-sync-up 风格）
 * 后端重活：GitHub Actions 负责下载+上传移动云盘
 */
import { qrStart, qrPoll } from "./qr139";
import { biliQrGenerate, biliQrPoll } from "./qr_bili";
import { resolveSourceName, getBiliVideoPages, searchBili, getBuvid, searchBiliRaw, getUserFavorites, getUserCollections, getUserVideos, getBangumiSeasons } from "./bili_meta";
import { makeToken, verifyToken, bearer } from "./auth";

export interface Env {
  DB: D1Database;
  APP_TITLE: string;
}


// ===== PWA 资源 =====
const APP_ICON_192 = "iVBORw0KGgoAAAANSUhEUgAAAMAAAADACAIAAADdvvtQAAAEzklEQVR42u3d13LbVhRAUf9vYhXSdhL33ntvck23k3wZyU9gCBAnliYiLikCJAGsM/tNtubaZ72IuBgdGxz/rmgr2o52ot2oF/W/LzqRdzI6Ff0Q/Rj9dLzodHQm72x0LjofXZi0lXUxuhRdLhpeybsaXZu0nXU9uhHdjG5Ft/PuTNsZ3o3uRfejB9HD6NGk3azHeU+ip9Gz6Hn0Ylpv+DJ61RtNeh29id5Ge9P6o3fR++hD9DHvU/Q5+vlE0S/Rr9Fv0e95f0R/niz6En2N/or+jv7JOgYQQAABBBBAAAEEEEAAAQQQQAABBBBAAAEEEEAAAQQQQAABBBBAAAEEEEAAAQQQQAABBBBAAAEEEEAAAQQQQAABBBBAAAEEEEAAAQQQQAABBBBAAAEEEEAAAQQQQAABBBBAAAEEEEAAAQRQiwCN981GATpwMIA2E9D4f7MhgA45GECNAJStat2ADj8VQE0B9M3QOgDNPBJADQJUGFo5oLLzANQsQNnOVgsocRiANv+nsJmG6gc0lx6ANvNzoLShmgElDuBzoM3/IDGxwjoBpfT4ILEhn0TPZahqQHPoAag5jzI2CpBHGY18FpYwVCmghB6AGvowtWyv1QFK6wGouU/jE4aWBlT2/T2Nb8d1jrIdLwcooQeg1twHShk6CqC0HoDadKGs1NDCgMq+mwtlbb2RWLb1RQAl9ADU4iutaUMpQGk9ALX7TnTCUCmgsr/rTnR3LtWXOZgNKKEHoE69lZE2dBBQWg9AXXutJ2FoH6CyP+m1ni6/F1YmIwAl9ADU8RcLyw2VfdWLhQBNH2WMFx9vpgJ04Gn8gnq82twQQONuD0ALAxqbEk8AzQIEx2KSANoPCIijG+o4IA6WZdRlQNZfmaEOArL4Kg11DZCV12UIIANQApBl12io9YCsuV5DABmAAAKoHkAWvDpDABmAAAIIIIAAAqgNgKx2pYYAMgABBBBAAAEEEEAGoJXMt3/R7NZ+BoA2DtA8bmpd5NoPANCql1fhCtd+AIDWs7yqVrj2AwDUYEDLH6ByQwA1aXkAdR3QkvsDCCCAAAIIIIAAAggggAACCCCAAAIIIIAAAggggAACCCCAAPI0HiCAAALIhTKA2gNo7EqrS/VrPEMd/yEArWJ/rTwDQAYggAACCCCAAALIAAQQQAABBBBAABmADEAAAQQQQAAZgAxATQFU1fX79d7TAKj9dDaBEUAAAQQQQO34jYVdA+RXXhqAAAIIIIAAAqhdgBhakR6ADEAAAVQDoMFphmrT86nfCUAM1aUHIAPQXIAYqkVPpwANzjBUkZ6P/Y4CYqgaPV0GNDibxcFR6HzoZwHE0NH1APQfoMG5IjjK3LzvFwE0C9DgfHRh0lbXxez1Rnv90bsIoEUBZV2MLkWXi4ZX8q5G1yZtZ12PbkQ3o1vR7bw703aGd6N70f3oQfQwejRpN+tx3pPoafQseh69mNYbvoxe9UaTXkdvorfRXg8ggAACCCCAAAIIIIAAAggggAACCCCAAAIIIIAAAggggAACCCCAAAIIIIAAAggggAACCCCAAAIIIIAAAggggAACCCCAAAIIIIAAAggggAACCCCAAAIIIIAAAggggAACCCCAAAIIIIAAAggggAACCCCADgH0L+GK1N6OI60sAAAAAElFTkSuQmCC";
const APP_ICON_512 = "iVBORw0KGgoAAAANSUhEUgAAAgAAAAIACAIAAAB7GkOtAAAUJ0lEQVR42u3d6XZURRiGUe9XhYSAs4CizA7IoKDgPE9XluYSWtvEkDRVpIf6zqk6tZ/1/XZphfPu5Q/NS/uvvpy+M5k7m7qdzO1m7lzq9v69VxJ3PnMXUvda5l7P3Bupe/PgXl2+t1L3dubeydy7qbuYuUsHd2b5Lqfuvcy9n7kri5st3QeZ+/Dozp64q6m7lrnrqbuRuZuZu3V0O8/uduY+ytzHqfskc59m7s7x2z28zzJ3N3P3Unc/cw9S9/nSnTu8LzL38MQ9PbhHmfsyc1+l7vHzt7e4J5n7OnXfZO7bzH2Xuu+fv/OL+yF1P2bup8z9nLpfMvdr8i48/S11v2fuj8z9mbq/Mvd34l4CAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAADAVAGYz+cAqBCAxc8FAAAAAACKAzDPB4ARAXjRzwUAAAAAALYHYH5aABgFgNN/LgAAAAAAsA0A89UCwMAArPpzAQAAAACAzQCYrxMABgNgvZ8LAAAAAACsC8B8/QAwAACb/FwAAAAAACAagEMDABAGwIY/FAAAAAAAGACAxdwAIAaAzX8iAAAAAAAwDABZAwCwBQBb/TgAAAAAAGB1AOZbB4CCABT4cQAAAAAAwDD/BpA2AAAbAVBy/QEAAAAAYBgAlg0AwPoAlPkpAAAAAADA8ACcMAAAawJQ7EcAAAAAAACjAPDMAACsA0DJ9wcAAAAAgND/Evh0AwCwMgBR6w8AAAAAAMX/X0ArLREAVgMgcP0BAAAAAKDs/w10KwMAMOT6AwAAAABAwd8HsK0BABhy/QEAAAAAYIPfCBZlAAAi1t9vBAMAAABQ9ldChhgAgIj1BwAAAACA4r8TuLwBAIhYfwAAAAAACPql8CUN6B6Aouvvl8IDAAAAiASgsAF9A1B6/QEAAAAAIBiAIQzoAICA9QcAAAAAgHgAwg2YOgAx6w8AAAAAAK0BkDBg0gAUfjoAAAAAABgYgNh/CQDAJusPAAAAAABDATC7GmbAdAEo+WIPdgEAAAAAYDQAogyYKACF1x8AAAAAAMYFIMSAKQJQfv0BAAAAAGB0AMobMDkAQtYfAAAAAABqAKCwAdMCIGr9AQAAAACgEgCGMKBBAALXHwAAAAAA6gEg3IDWAIhdfwAAAAAAqAqA2bVIA5oCoOQ73N8FAAAAAIAGAAg0oB0ACq8/AAAAAAC0AkCUAY0AUH79AQAAAACgIQBCDGgBgJD1BwAAAACAtgAob0D1AEStPwAAAAAANAdAYQPqBiBw/QEAAAAAoEUAYgyoDoDY9QcAAAAAgEYBCDCgLgDC1x8AAAAAANoFYHa9rAEVAVDyn+veLgAAAAAATBCAKANGBaDw+gMAAAAAwFQBCDFgPADKrz8AAAAAAEwYgPIGjARAyPoDAAAAAMC0AShswBgARK0/AAAAAABMHoAhDAgDIHD9AQAAAACgBwDCDYgBIHb9AQAAAACgEwBmNyINCACg5N/t3V0AAAAAAOgagEADSgNQeP0BAAAAAAAAUQYUBaD8+gMAAAAAAACiDCgHQMj6AwAAAAAAAKIMKARA1PoDAAAAAAAAogwoAUDg+gMAAAAAAACGNmBlAGLXHwAAAAAAADC0AasBEL7+AAAAAAAAgFAAEgasAEDhvwEAAAAAAADAigDMbp6dDACL3xQPAAAAAAAAWB2AQANOA6Dw+gMAAAAAAADWBSDKgBcCUH79AQAAAAAAABsAEGJAHoCQ9QcAAAAAAABsBkB5AzIARK0/AAAAAAAAYGMAChuQAiBw/QEAAAAAAADbABBqQOz6AwAAAAAAALYEIMiA8PUHAAAAAAAAbA/A7FZhA0r+1e7sAgAAAAAAAAIBKGtAyfUHAAAAAAAARANQmwGH6w8AAAAAAAAYAIDZrZ1q1n8HAAAAAAAAMCgANRjw3/oDAAAAAAAABgdgXAP+X38AAAAAAADAGACMZcCx9QcAAAAAgHgA5lLdAQAAANgKACOiadoAAAAAIAmAdVB3GAAAAJ0DYAjUuwQAAEBvAPjspbQEAADAhAHwnUsvYgAAAJgkAL5taXMGAACAdgHwSUtbGQAAALQIgC9ZKsAAAADQHAA+YKmMAQAAQEMA+G6lkgwAAACtAOBzlQYyAAAAqAoAH6o0nAEAAEA9APhEpUENAAAAKgHAxykNbQAAAFADAD5LaQQDAACA0QHwQUrjGAAAAIwLgE9RGs0AAABgRAB8hNKYBgAAAGMB4POTajQAAAAAgAQAAAAgBAAfnlSpAQAAQCgAPjmpXgMAAAAASAAAAAAKA+Bjk6o2AAAACALAZybVbgAAAAAACQAAAEAxAHxgUgMGAAAAAJAAAAAAlAHApyW1YQAAAAAACQAAAAAAJAAAAACbAuCjklo2AAAAAIAEAAAAAAASAAAAgNMB8DlJjRsAAAAAQAIAAAAAAAkAAAAAACQAAAAAKQB8SFL7BgAAAACQAAAAAABAAgAAAAAACQAAAAAAJAAAAAAAkAAAAABIAgAAACAJAAAAgCQAAGDKAPiEpEkYAAAAAEACAAAAAAAJAAAAAAAkAAAAAACQAAAAAABAAgAAACAJAAAAgCQAAAAAkgAAAABIAgAAACAJAAAAgCQAAAAAkgAAAABIAgAAACAJAAAAgCQAAAAAFZf901LivK23BQAAANDLKnW+Wd4WAAAAgHnqbqq8LQAAAADz1N1UeVsAAAAAFqrHnfK2AAAAACxUjzvlbQEAAABYqB53ytsCAAAAsFA97pS3BQAAAGCkAOBtAQAAAFiobnbK2wIAAAAwUgDwtgAAAAAsVDc75W0BAAAAGCkAeFsAAAAARgoA3hYAAACAkQKAtwUAAABgpADgbQEAAABYqKnslLcFAAAAYKQA4G0BAAAAGCkAeFsAAAAARgoA3hYAAACAkQKAtwUAAABgpADgbQEAAAAYKQB4WwAAAABGCgDeFgAAAICRAoC3BQAAAGCkvC0AAAAAABgpbwsAAAAAAEbK2wIAAAAAgJHytgAAAAAAYKS8LQAAAAAAGClvCwAAAAAARsrbAgAAAACAkfK2AAAAAABgpLwtAAAAAAAYKW8LAAAAAABGytsCAAAAAICR8rYAAAAAAGCkvC0AAAAAABgpbwsAAAAAAEbK2wIAAAAAAAC8LQAAAAAjBQBvCwAAAMBIAcDbAgAAADBSAPC2AAAAAIwUALwtAAAAACMFAG8LAAAAwEgBwNsCAAAAMFIA8LYAAAAAjBQAAAAAAADASHlbAAAAAAAwUt4WAAAAAAA62Clva/0BAAAAGClvCwAAAAAARsrbAgAAAACAkfK2AAAAAABgpLwtAAAAAABMZae8rbcFAAAAYKS8LQAAAAAAdLNT3tbbAgAAADBS3hYAAAAAALrZKW/rbQEAAAD0uFPe1tsCAAAA6HGnvK23BQAAANDjTnlbbwsAAACgu6nytt4WAAAAQHdT5W29LQAAAIBeNsvbelsAAAAAkgAAAABIAgAAACAJAAAAgCQAAAAAkgAAAABIAgAAACAJAAAAgAQAAAAAABIAAAAAAEgAAAAAACABAAAAAIAEAAAAAAASAAAAAEkAAAAAJAEAAACQBAAAAEASAAAAAEkAAAAAJAEAAACQBAAAAEASAAAAAEkAAAAAJAEAAACQBAAAAEASAAAAAEkAAAAAJAEAAACQBAAAAEASAAAAAEkAAAAAJAEAAACQAAAAAABAAgAAAAAACQAAAAAAJAAAAAAAkAAAAAAAQAIAAACgrcv+SXOp8wcGAAAAgN0ngQAAAABYfwYIAAAAgPVngAAAAAAAAAACAAAAAAAACAAAAID1Z4AAAAAAMMD6AwAAAAAAAAAAAAAAYHUAGAAAALS//gAAAAAYYP0BAAAAAIAB1h8AAAAAAEhg9wEAAAAAQAIAAAAAAAkAAAAAACQAAAAAkgAAAABIAgAApg8AA6TG1x8AAACABAAAAAAAEgAAAAAASAAAAADyADBAann9AQAAAEgAAAAAACABAAAAWBUABkjNrj8AAAAACQAAAAAAJAAAAABrALD/FgOk6tf/uz0AAAAAEgAAAIByADBAqn39AQAAAEgAAAAACgPAAKnq9QcAAEIBYIBU7/oDAAAAkAAAAACEAMAAqdL1BwAABgCAAVKN6w8AAABAAgAAABAIAAOk6tYfAAAYDID9txkgjbT+3+4BAAAjA8AAaZz1BwAAagCAAdII6w8AAFQCAAOkodcfAACoBwAGSIOuPwAAUBUADJCGW38AAKA2ABggDbT+AABAhQAwQBpi/QEAgDoB2H9ncb5badvp/2ZvcQAAQHMAMEAqsP4AAECjAGBA2mr6AQCA1gFggLT5+gMAAK0DgAFpk+kHAAAmA8D+u4vznUvL0//13uIAAIDJA3B0PnvZ/RMHAAD0A8DhXSSBOtv9J3vL0w8AAHQLwPGzDprs6B8/AAAAAM8D8OwuHdyZozMiqn3lH587dnuLe5I5AAAAAGsBcHiXU/de5t7P3JXFzZbug8x9eHRnT9zV1F3L3PXU3cjczczdOrqdZ3c7cx9l7uPUfZK5TzN35/jtHt5nmbubuXupu5+5B6n7fOnOHd4XmXt44p4e3KPMfZm5r1L3+PkDAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAOgKgH8A9eHudWhUTeYAAAAASUVORK5CYII=";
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
const SW_JS = `self.addEventListener('install', function(e){ self.skipWaiting(); });
self.addEventListener('activate', function(e){ e.waitUntil(self.clients.claim()); });
self.addEventListener('fetch', function(e){
  if (e.request.method !== 'GET') return;
  var u = new URL(e.request.url);
  if (u.pathname.indexOf('/api/') === 0) return;
  e.respondWith(fetch(e.request).catch(function(){ return caches.match('/'); }));
});
`;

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
        if (target.startsWith("http://")) target = "https://" + target.slice(7);
        try {
          const u = new URL(target);
          const hostOk = /(^|\.)(hdslb\.com|bilibili\.com|ytimg\.com|douyinpic\.com|byteimg\.com|tiktokcdn\.com|tiktokcdn-us\.com|ibytedtos\.com|bytecdn\.cn)$/i.test(u.hostname);
          if (u.protocol !== "https:" || !hostOk) return new Response("bad url", { status: 400 });
          const r = await fetch(target, { headers: { "Referer": "https://www.bilibili.com/", "User-Agent": "Mozilla/5.0" } });
          if (!r.ok) return new Response("fetch failed", { status: 502 });
          const buf = await r.arrayBuffer();
          return new Response(buf, { headers: { "Content-Type": r.headers.get("content-type") || "image/jpeg", "Cache-Control": "public, max-age=86400" } });
        } catch {
          return new Response("error", { status: 400 });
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
      return new Response(bytes, { headers: { "Content-Type": "image/png", "Cache-Control": "public, max-age=86400" } });
    }
    if (path === "/icon.svg") {
      return new Response(APP_ICON_SVG, { headers: { "Content-Type": "image/svg+xml", "Cache-Control": "public, max-age=86400" } });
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

  // 解析视频源名称（输入ID/链接自动获取名称）
  if (path === "/api/sources/resolve" && method === "GET") {
    const type = url.searchParams.get("type") || "";
    const rawId = url.searchParams.get("id") || "";
    try {
      const name = await resolveSourceName(type, rawId);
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
    try {
      let uid = "";
      try {
        const row = await db.prepare("SELECT value FROM settings WHERE key='dedeuserid'").first<any>();
        if (row) { try { uid = String(JSON.parse(row.value)); } catch { uid = String(row.value); } }
      } catch {}
      let list = await getUserFavorites(await getBiliCookie(db), uid);
      if (q) list = list.filter((x: any) => String(x.name || "").toLowerCase().includes(q));
      return json({ success: true, data: list });
    } catch (e) { return json({ success: false, error: e instanceof Error ? e.message : String(e) }, 500); }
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
    if (!mid) return json({ success: false, error: "缺少 mid" }, 400);
    try {
      const list = await getUserVideos(mid, await getBiliCookie(db), q);
      return json({ success: true, data: list });
    } catch (e) { return json({ success: false, error: e instanceof Error ? e.message : String(e) }, 500); }
  }
  // 我的合集/系列（创建+关注）
  if (path === "/api/bili/collections" && method === "GET") {
    const q = (url.searchParams.get("q") || "").trim().toLowerCase();
    try {
      let uid = "";
      try {
        const row = await db.prepare("SELECT value FROM settings WHERE key='dedeuserid'").first<any>();
        if (row) { try { uid = String(JSON.parse(row.value)); } catch { uid = String(row.value); } }
      } catch {}
      let list = await getUserCollections(await getBiliCookie(db), uid);
      if (q) list = list.filter((x: any) => String(x.name || "").toLowerCase().includes(q));
      return json({ success: true, data: list });
    } catch (e) { return json({ success: false, error: e instanceof Error ? e.message : String(e) }, 500); }
  }
  // B站搜索（UP主 / 番剧）
  if (path === "/api/bili/search" && method === "GET") {
    const stype = url.searchParams.get("type") || "user";
    const q = (url.searchParams.get("q") || "").trim();
    if (!q) return json({ success: false, error: "缺少搜索词" }, 400);
    try {
      const list = await searchBili(stype, q, await getBiliCookie(db));
      return json({ success: true, data: list });
    } catch (e) {
      return json({ success: false, error: e instanceof Error ? e.message : String(e) }, 500);
    }
  }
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
      download_ai_subtitle: 0, download_charge_videos: 0, split_chapters_after_download: 0, use_dynamic_api: 0,
      collection_aggregate_enabled: 0, download_all_seasons: 0, collection_type: 'season', cover: '',
      ai_rename_video_prompt: '', ai_rename_audio_prompt: '', filter_option: '', selected_seasons: '', selected_videos: '',
      ai_rename_enable_multi_page: 0, ai_rename_enable_collection: 0, ai_rename_enable_bangumi: 0, ai_rename_rename_parent_dir: 0,
    };
    const vals = cols.map(c => {
      let v = body[c];
      if (v === undefined || v === null) v = defaults[c];
      if (boolCols.has(c)) v = v ? 1 : 0;
      if (c === 'property') return JSON.stringify(v || {});
      if (c === 'filter_option') return typeof v === 'string' ? v : JSON.stringify(v ?? null);
      if (typeof v === 'string') return v;
      if (typeof v === 'number') return v;
      return boolCols.has(c) ? 0 : '';
    });
    if (hasId) {
      let oldSrc: any = null;
      try { oldSrc = await db.prepare("SELECT * FROM sources WHERE id=?").bind(body.id).first<any>(); } catch {}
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

  // 云盘上传中转：Actions -> Worker -> 139 OSS（解决 GitHub runner 到 139 带宽过低）
  if (path === "/api/cloud/relay-put" && method === "PUT") {
    const target = url.searchParams.get("url") || "";
    try {
      const u = new URL(target);
      if (u.protocol !== "https:" || !/\.cmecloud\.cn$/i.test(u.hostname)) {
        return json({ success: false, error: "target host not allowed" }, 400);
      }
      const body = await request.arrayBuffer();
      if (body.byteLength === 0 || body.byteLength > 90 * 1024 * 1024) {
        return json({ success: false, error: "bad body size" }, 400);
      }
      const r = await fetch(target, {
        method: "PUT",
        headers: { "Content-Type": "application/octet-stream", "Content-Length": String(body.byteLength) },
        body,
      });
      return json({ success: r.ok, status: r.status, size: body.byteLength });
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
      "SELECT i.*, s.name AS source_name, s.type AS source_type FROM synced_items i LEFT JOIN sources s ON i.source_id=s.id" + where + " ORDER BY i.id DESC LIMIT ? OFFSET ?"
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
      await db.prepare("DELETE FROM sync_logs").run();
    } else if (what === "jobs") {
      await db.prepare("DELETE FROM sync_jobs").run();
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
const INDEX_HTML = `<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<title>Bili Sync CF</title><link rel="manifest" href="/manifest.webmanifest"><meta name="theme-color" content="#ed6d6b"><meta name="apple-mobile-web-app-capable" content="yes"><meta name="apple-mobile-web-app-title" content="Bili Sync"><link rel="apple-touch-icon" href="/icon-192.png"><link rel="icon" href="data:image/svg+xml,%3Csvg%20xmlns%3D%22http%3A%2F%2Fwww.w3.org%2F2000%2Fsvg%22%20width%3D%2225%22%20height%3D%2224%22%20fill%3D%22none%22%20viewBox%3D%220%200%2025%2024%22%20id%3D%22bilibili%22%3E%3Crect%20width%3D%2224%22%20height%3D%2224%22%20x%3D%22.463%22%20fill%3D%22url%28%23paint0_linear_302_5217%29%22%20rx%3D%228%22%3E%3C%2Frect%3E%3Cpath%20fill%3D%22%23fff%22%20fill-rule%3D%22evenodd%22%20d%3D%22M8.74933%205.15976C8.53632%204.94675%208.19095%204.94675%207.97794%205.15976C7.76493%205.37277%207.76493%205.71814%207.97794%205.93115L9.41043%207.36363H6.18182C4.97684%207.36363%204%208.34047%204%209.54545V16.8182C4%2018.0232%204.97684%2019%206.18182%2019H7.45455V19.3636C7.45455%2019.6649%207.69876%2019.9091%208%2019.9091C8.30124%2019.9091%208.54545%2019.6649%208.54545%2019.3636V19H15.4545V19.3636C15.4545%2019.6649%2015.6988%2019.9091%2016%2019.9091C16.3012%2019.9091%2016.5455%2019.6649%2016.5455%2019.3636V19H17.8182C19.0232%2019%2020%2018.0232%2020%2016.8182V9.54545C20%208.34047%2019.0232%207.36363%2017.8182%207.36363H14.5896L16.022%205.93115C16.2351%205.71814%2016.2351%205.37277%2016.022%205.15976C15.809%204.94675%2015.4637%204.94675%2015.2507%205.15976L13.0689%207.34158C13.0617%207.34878%2013.0547%207.35614%2013.048%207.36363H10.952C10.9453%207.35614%2010.9383%207.34878%2010.9311%207.34158L8.74933%205.15976ZM5.81818%2010.2727C5.81818%209.67023%206.3066%209.18182%206.90909%209.18182H17.0909C17.6934%209.18182%2018.1818%209.67023%2018.1818%2010.2727V16.0909C18.1818%2016.6934%2017.6934%2017.1818%2017.0909%2017.1818H6.90909C6.3066%2017.1818%205.81818%2016.6934%205.81818%2016.0909V10.2727ZM13.6417%2012.4328L16.5508%2013.1601L16.9036%2011.7489L13.9945%2011.0217L13.6417%2012.4328ZM10.3582%2012.4328L7.44911%2013.1601L7.09633%2011.7489L10.0054%2011.0217L10.3582%2012.4328ZM12.4866%2015.1623C12.4231%2015.1108%2012.3765%2015.0596%2012.3468%2015.0225C12.2515%2014.9042%2012.1757%2014.7648%2012.1011%2014.6276C12.0677%2014.5663%2012.0345%2014.5053%2012%2014.4469C11.9655%2014.5053%2011.9324%2014.5663%2011.899%2014.6276C11.8244%2014.7648%2011.7485%2014.9041%2011.6532%2015.0225C11.6235%2015.0596%2011.5769%2015.1108%2011.5134%2015.1623C11.3883%2015.2636%2011.2015%2015.3636%2010.9393%2015.3636C10.8537%2015.3636%2010.7596%2015.307%2010.6612%2015.1607C10.6164%2015.094%2010.5823%2015.0248%2010.5592%2014.9708C10.5423%2014.9312%2010.5299%2014.8946%2010.5299%2014.8946L9.83423%2015.1068C9.84994%2015.1577%209.86943%2015.2075%209.89033%2015.2564C9.92551%2015.3388%209.98022%2015.4514%2010.0577%2015.5666C10.2039%2015.7839%2010.4886%2016.0909%2010.9393%2016.0909C11.4043%2016.0909%2011.7479%2015.9084%2011.9713%2015.7273C11.9811%2015.7193%2011.9907%2015.7114%2012%2015.7035C12.0094%2015.7114%2012.0189%2015.7193%2012.0287%2015.7273C12.2521%2015.9084%2012.5957%2016.0909%2013.0608%2016.0909C13.5114%2016.0909%2013.7961%2015.7839%2013.9423%2015.5666C14.0198%2015.4514%2014.0745%2015.3388%2014.1097%2015.2564C14.1306%2015.2075%2014.1501%2015.1577%2014.1658%2015.1068L13.4701%2014.8946C13.4701%2014.8946%2013.4577%2014.9312%2013.4409%2014.9708C13.4178%2015.0248%2013.3837%2015.094%2013.3389%2015.1607C13.2404%2015.307%2013.1464%2015.3636%2013.0608%2015.3636C12.7985%2015.3636%2012.6117%2015.2636%2012.4866%2015.1623Z%22%20clip-rule%3D%22evenodd%22%3E%3C%2Fpath%3E%3Cdefs%3E%3ClinearGradient%20id%3D%22paint0_linear_302_5217%22%20x1%3D%22.463%22%20x2%3D%2224.463%22%20y1%3D%2212%22%20y2%3D%2212%22%20gradientUnits%3D%22userSpaceOnUse%22%3E%3Cstop%20stop-color%3D%22%23ED6D6B%22%3E%3C%2Fstop%3E%3Cstop%20offset%3D%221%22%20stop-color%3D%22%23F0B076%22%3E%3C%2Fstop%3E%3C%2FlinearGradient%3E%3C%2Fdefs%3E%3C%2Fsvg%3E">
<style>
:root{
  --radius:0.625rem;
  --background:oklch(1 0 0);
  --foreground:oklch(0.129 0.042 264.695);
  --card:oklch(1 0 0);
  --card-foreground:oklch(0.129 0.042 264.695);
  --primary:oklch(0.208 0.042 265.755);
  --primary-foreground:oklch(0.984 0.003 247.858);
  --secondary:oklch(0.968 0.007 247.896);
  --muted:oklch(0.968 0.007 247.896);
  --muted-foreground:oklch(0.554 0.046 257.417);
  --accent:oklch(0.968 0.007 247.896);
  --accent-foreground:oklch(0.208 0.042 265.755);
  --destructive:oklch(0.577 0.245 27.325);
  --border:oklch(0.929 0.013 255.508);
  --input:oklch(0.929 0.013 255.508);
  --ring:oklch(0.704 0.04 256.788);
  --sidebar:oklch(0.984 0.003 247.858);
  --sidebar-foreground:oklch(0.129 0.042 264.695);
  --sidebar-accent:oklch(0.968 0.007 247.896);
  --sidebar-border:oklch(0.929 0.013 255.508);
}
[data-theme=dark]{
  --background:oklch(0.129 0.042 264.695);
  --foreground:oklch(0.984 0.003 247.858);
  --card:oklch(0.208 0.042 265.755);
  --card-foreground:oklch(0.984 0.003 247.858);
  --primary:oklch(0.929 0.013 255.508);
  --primary-foreground:oklch(0.208 0.042 265.755);
  --secondary:oklch(0.279 0.041 260.031);
  --muted:oklch(0.279 0.041 260.031);
  --muted-foreground:oklch(0.704 0.04 256.788);
  --accent:oklch(0.279 0.041 260.031);
  --accent-foreground:oklch(0.984 0.003 247.858);
  --destructive:oklch(0.704 0.191 22.216);
  --border:oklch(1 0 0 / 10%);
  --input:oklch(1 0 0 / 15%);
  --ring:oklch(0.551 0.027 264.364);
  --sidebar:oklch(0.208 0.042 265.755);
  --sidebar-foreground:oklch(0.984 0.003 247.858);
  --sidebar-accent:oklch(0.279 0.041 260.031);
  --sidebar-border:oklch(1 0 0 / 10%);
}
*{box-sizing:border-box}html,body{margin:0;padding:0}body{background:var(--background);color:var(--foreground);font:14px -apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Microsoft YaHei",system-ui,sans-serif;-webkit-font-smoothing:antialiased}
.app{display:flex;min-height:100vh}
.sidebar{width:240px;flex-shrink:0;background:var(--sidebar);border-right:1px solid var(--sidebar-border);display:flex;flex-direction:column;position:sticky;top:0;height:100vh}
.brand{height:73px;display:flex;align-items:center;gap:12px;padding:0 16px;border-bottom:1px solid var(--sidebar-border);flex-shrink:0}
.brand-logo{width:32px;height:32px;border-radius:8px;overflow:hidden;display:flex;align-items:center;justify-content:center;flex-shrink:0}
.brand-logo img{width:24px;height:24px;display:block}
.brand-text{display:grid;line-height:1.25;min-width:0}
.brand-title{font-size:14px;font-weight:600;color:var(--sidebar-foreground);white-space:nowrap}
.brand-sub{font-size:12px;color:var(--muted-foreground);white-space:nowrap}
.nav{flex:1;padding:12px 8px;overflow-y:auto;display:flex;flex-direction:column;gap:22px}
.nav-group{display:flex;flex-direction:column;gap:2px}
.nav-sec{padding:0 12px 6px;font-size:12px;font-weight:500;letter-spacing:.04em;text-transform:uppercase;color:var(--muted-foreground)}
.nav-item{display:flex;align-items:center;gap:12px;padding:10px 12px;border-radius:8px;cursor:pointer;color:var(--foreground);font-size:14px;font-weight:500;transition:background .15s;user-select:none}
.nav-item:hover{background:var(--sidebar-accent)}
.nav-item.active{background:var(--sidebar-accent);color:var(--foreground);font-weight:600}
.nav-item .ico{font-size:15px;width:18px;text-align:center;opacity:.75}
.nav-bottom{margin-top:auto;display:flex;flex-direction:column;gap:2px;padding-top:12px;border-top:1px solid var(--sidebar-border)}
.sidebar-footer{padding:12px 8px;border-top:1px solid var(--sidebar-border)}
.main{flex:1;min-width:0;padding:24px 28px;max-width:1200px}
.topbar{display:none}
.page-head{margin-bottom:20px}.page-head h1{font-size:24px;font-weight:700;margin:0 0 4px;letter-spacing:-.01em}
.page-head p{color:var(--muted-foreground);margin:0;font-size:13px}
.card{background:var(--card);color:var(--card-foreground);border:1px solid var(--border);border-radius:10px;padding:18px;margin-bottom:16px}
.card h2{font-size:15px;font-weight:600;margin:0 0 14px;display:flex;align-items:center;gap:8px}
label{display:block;margin:12px 0 5px;color:var(--muted-foreground);font-size:13px}
input,select,textarea{width:100%;padding:8px 11px;border:1px solid var(--input);border-radius:8px;background:var(--background);color:var(--foreground);font-size:14px;outline:none;font-family:inherit}
input:focus,select:focus,textarea:focus{border-color:var(--ring);box-shadow:0 0 0 2px color-mix(in oklch,var(--ring) 35%,transparent)}
textarea{min-height:80px;resize:vertical}
input[type=checkbox]{width:auto;accent-color:var(--primary)}
button{padding:8px 14px;border:0;border-radius:8px;background:var(--primary);color:var(--primary-foreground);cursor:pointer;font-size:13px;font-weight:500;line-height:1.3}
button:hover{opacity:.9}button:disabled{opacity:.5;cursor:not-allowed}
button.danger{background:var(--destructive);color:#fff}
button.ghost{background:transparent;color:var(--foreground);border:1px solid var(--border)}
button.ghost:hover{background:var(--accent)}
.row{display:flex;gap:10px;align-items:flex-end;flex-wrap:wrap}.row>*{flex:1;min-width:130px}.row .act{flex:0 0 auto}
table{width:100%;border-collapse:collapse;font-size:13px}td,th{padding:10px 8px;border-bottom:1px solid var(--border);text-align:left}
th{color:var(--muted-foreground);font-weight:500}tr:last-child td{border-bottom:0}
.badge{display:inline-flex;align-items:center;padding:2px 8px;border-radius:6px;font-size:12px;font-weight:500;background:var(--secondary);color:var(--secondary-foreground)}
.badge.ok{background:oklch(0.94 0.05 155 / 0.5);color:oklch(0.42 0.12 155)}
.badge.bad{background:oklch(0.94 0.05 25 / 0.5);color:var(--destructive)}
[data-theme=dark] .badge.ok{background:oklch(0.35 0.06 155 / 0.6);color:oklch(0.85 0.1 155)}
[data-theme=dark] .badge.bad{background:oklch(0.35 0.08 25 / 0.6);color:oklch(0.85 0.1 25)}
.stat{display:flex;gap:16px;flex-wrap:wrap}.stat .box{flex:1;min-width:110px;background:var(--muted);border-radius:10px;padding:14px;text-align:center}
.stat .box b{display:block;font-size:22px;margin-bottom:2px}.stat .box span{color:var(--muted-foreground);font-size:12px}
.muted{color:var(--muted-foreground);font-size:12px}
.hint{background:var(--muted);border-radius:8px;padding:10px 12px;margin:10px 0;font-size:12px;color:var(--muted-foreground)}
.qrbox{text-align:center;padding:16px}.qrbox img{max-width:220px;border:1px solid var(--border);border-radius:8px}
.tabbar{display:none}
@media(max-width:768px){
 .sidebar{display:none}.main{padding:16px 14px 90px;max-width:100%}
 .topbar{display:flex;align-items:center;justify-content:space-between;padding:12px 16px;background:var(--sidebar);border-bottom:1px solid var(--sidebar-border);position:sticky;top:0;z-index:10}
 .topbar b{font-size:15px;font-weight:600}.theme-btn{background:transparent;border:1px solid var(--border);color:var(--foreground);padding:6px 10px}
 .tabbar{display:flex;position:fixed;bottom:0;left:0;right:0;background:var(--sidebar);border-top:1px solid var(--sidebar-border);z-index:20;padding-bottom:env(safe-area-inset-bottom)}
 .tabbar .tab{flex:1;text-align:center;padding:8px 2px;color:var(--muted-foreground);font-size:11px;cursor:pointer}
 .tabbar .tab.active{color:var(--foreground);font-weight:600}
 .tabbar .tab .ico{display:block;font-size:18px;margin-bottom:2px}
 .page-head h1{font-size:20px}
 .row>*{min-width:100%}.stat .box{min-width:calc(50% - 8px)}
 .setlayout{display:block!important}.setnav{display:flex;gap:6px;overflow-x:auto;margin-bottom:12px;padding-bottom:4px}
 .setnav .nav-item{white-space:nowrap;padding:7px 12px;margin:0}
}

/* ==== 对齐 bili-sync-up (shadcn/tailwind tokens) ==== */
.sidebar{width:256px;background:var(--background);border-right:1px solid var(--border)}
.nav{padding:12px 8px;gap:24px}
.nav-sec{padding:0 12px;margin-bottom:8px;font-size:12px;font-weight:500}
.nav-item{padding:10px 12px;border-radius:8px;font-size:14px;font-weight:500;gap:12px;transition:background .15s}
.nav-item:hover{background:color-mix(in oklch,var(--accent) 50%,transparent)}
.nav-item.active{background:var(--accent);font-weight:500}
.nav-item .ico{opacity:.75;font-size:16px;width:16px;display:inline-flex;align-items:center;justify-content:center}
.nav-item .ico svg{width:16px;height:16px;flex-shrink:0}
.nav-bottom{margin-top:auto;border-top:1px solid var(--border);padding-top:12px;gap:2px}
.main{flex:1;min-width:0;padding:0;max-width:none}
.topbar{display:flex;align-items:center;gap:8px;min-height:73px;padding:0 24px;position:sticky;top:0;z-index:40;
  background:color-mix(in oklch,var(--background) 92%,transparent);backdrop-filter:blur(8px);border-bottom:1px solid var(--border)}
.topbar-spacer{flex:1}
.icon-btn{width:36px;height:36px;padding:0;display:inline-flex;align-items:center;justify-content:center;
  background:transparent;color:var(--foreground);border:1px solid var(--border);border-radius:8px;font-size:16px;flex:0 0 auto}
.icon-btn:hover{background:var(--accent)}
.btn-outline{display:inline-flex;align-items:center;justify-content:center;height:36px;padding:0 14px;font-size:13px;
  background:transparent;color:var(--foreground);border:1px solid var(--border);border-radius:8px;text-decoration:none;cursor:pointer;flex:0 0 auto}
.btn-outline:hover{background:var(--accent)}
.content{padding:24px}
.card{border-radius:12px;padding:20px 24px;box-shadow:0 1px 2px 0 rgb(0 0 0 / .05)}
.card h2{font-size:16px;font-weight:600;margin-bottom:16px}
button{height:36px;padding:0 16px;font-size:14px;border-radius:8px}
button.ghost{border:1px solid var(--border)}
label{color:var(--foreground);font-size:13px;font-weight:500;margin:12px 0 6px}
input,select{height:36px;padding:8px 12px;font-size:14px;border-radius:8px}
textarea{padding:8px 12px;font-size:14px;border-radius:8px}
.page-head{margin-bottom:24px}
.page-head h1{font-size:24px;font-weight:600;margin-bottom:6px}
.page-head p{font-size:14px}
.sidebar-mask{display:none}
.sb-trigger{display:none}
@media(max-width:768px){
  .sidebar{display:flex;position:fixed;left:0;top:0;bottom:0;z-index:60;transform:translateX(-105%);transition:transform .2s}
  .sidebar.open{transform:none;box-shadow:0 10px 30px rgb(0 0 0 / .25)}
  .sidebar-mask{display:none;position:fixed;inset:0;background:rgb(0 0 0 / .4);z-index:55}
  .sidebar-mask.show{display:block}
  .sb-trigger{display:inline-flex}
  .topbar{padding:0 16px}
  .content{padding:16px 14px 90px}
  .card{padding:16px}
}

.vgrid{display:grid;grid-template-columns:repeat(auto-fill,minmax(240px,1fr));gap:16px}
.vcard{border:1px solid var(--border);border-radius:12px;overflow:hidden;background:var(--card);display:flex;flex-direction:column}
.vcover{position:relative;aspect-ratio:16/9;background:var(--muted);display:flex;align-items:center;justify-content:center;cursor:pointer;overflow:hidden;font-size:28px}
.vcover img{width:100%;height:100%;object-fit:cover}
.vmeta{padding:12px 14px;display:flex;flex-direction:column;gap:8px}
.vtitle{font-weight:600;font-size:14px;line-height:1.4;cursor:pointer;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
.vrow{display:flex;gap:8px;align-items:center;flex-wrap:wrap}
.vrow button{height:30px;padding:0 10px;font-size:12px}
.vrow .badge{margin-right:auto}
.badge.warn{background:oklch(0.94 0.05 75/.5);color:oklch(0.45 0.12 75)}
.badge.info{background:oklch(0.94 0.04 250/.5);color:oklch(0.42 0.1 250)}
.badge.pink{background:oklch(0.94 0.05 350/.5);color:oklch(0.45 0.15 350)}
.srcbadges{margin-top:5px;display:flex;flex-wrap:wrap;gap:4px}
.pager{display:flex;align-items:center;justify-content:center;gap:12px;margin-top:16px}
.player-wrap{position:relative;width:100%;padding-top:56.25%;margin-bottom:16px;background:#000;border-radius:8px;overflow:hidden}
.player-wrap iframe{position:absolute;inset:0;width:100%;height:100%;border:0}

.tabbar{display:none!important}
@media(max-width:768px){.content{padding-bottom:24px!important}}
.toast-wrap{position:fixed;top:16px;right:16px;z-index:100;display:flex;flex-direction:column;gap:8px}
.toast{padding:10px 14px;border-radius:8px;border:1px solid var(--border);background:var(--card);color:var(--card-foreground);box-shadow:0 4px 12px rgb(0 0 0/.15);font-size:13px;max-width:320px}
.toast.bad{border-color:var(--destructive);color:var(--destructive)}
.vhead{display:flex;align-items:center;gap:10px;flex-wrap:wrap}
.vhead .grow{flex:1}
.vcheck{width:16px;height:16px}
.crumb{font-size:12px;margin-bottom:8px}

.modal-mask{position:fixed;inset:0;background:rgb(0 0 0/.45);z-index:90;display:flex;align-items:center;justify-content:center;padding:16px}
.modal{background:var(--card);color:var(--card-foreground);border:1px solid var(--border);border-radius:12px;max-width:640px;width:100%;max-height:85vh;display:flex;flex-direction:column;box-shadow:0 20px 50px rgb(0 0 0/.25)}
.modal-head{display:flex;align-items:center;justify-content:space-between;padding:14px 20px;border-bottom:1px solid var(--border);font-weight:600}
.modal-body{padding:16px 20px;overflow:auto;flex:1}
.modal-foot{padding:12px 20px;border-top:1px solid var(--border);display:flex;justify-content:flex-end;gap:8px}
.modal-body .row{align-items:flex-start}
.glossary-tip{position:fixed;z-index:120;max-width:300px;background:var(--popover,var(--card));color:var(--card-foreground);border:1px solid var(--border);border-radius:8px;padding:8px 10px;font-size:12px;line-height:1.6;box-shadow:0 8px 24px rgb(0 0 0/.16)}
.has-glossary{cursor:help;text-decoration:underline dotted var(--muted-foreground)}

/* ==== UI 精致化 ==== */
.card{transition:box-shadow .18s,border-color .18s}
.card:hover{border-color:color-mix(in oklch,var(--ring) 35%,var(--border))}
tbody tr:hover{background:color-mix(in oklch,var(--accent) 40%,transparent)}
tbody tr{transition:background .12s}
button{transition:background .15s,transform .1s,box-shadow .15s}
button:active{transform:translateY(1px)}
button:hover{box-shadow:0 2px 8px rgb(0 0 0/.08)}
button.ghost:hover{box-shadow:none}
.nav-item{position:relative}
.nav-item.active::before{content:"";position:absolute;left:0;top:20%;height:60%;width:3px;border-radius:0 3px 3px 0;background:var(--primary)}
.vcard{border:1px solid var(--border);border-radius:12px;overflow:hidden;background:var(--card);transition:transform .15s,box-shadow .15s}
.vcard:hover{transform:translateY(-2px);box-shadow:0 8px 24px rgb(0 0 0/.1)}
.vcover{aspect-ratio:16/9;background:var(--muted);display:flex;align-items:center;justify-content:center;overflow:hidden}
.vcover img{width:100%;height:100%;object-fit:cover;display:block}
.vmeta{padding:10px}
.vtitle{font-weight:600;font-size:13px;line-height:1.4;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden;min-height:36px}
.srcbadges{max-width:100%}
.srcbadges .badge{font-size:10px;padding:1px 6px}
.stat .box{transition:transform .15s}
.stat .box:hover{transform:translateY(-2px)}
.skeleton{background:linear-gradient(90deg,var(--muted) 25%,var(--accent) 50%,var(--muted) 75%);background-size:200% 100%;animation:shimmer 1.4s infinite;border-radius:6px}
@keyframes shimmer{0%{background-position:200% 0}100%{background-position:-200% 0}}
.progress-bar{height:8px;background:var(--muted);border-radius:4px;overflow:hidden}
.progress-bar>i{display:block;height:100%;background:linear-gradient(90deg,var(--primary),color-mix(in oklch,var(--primary) 60%,var(--ring)));border-radius:4px;transition:width .3s}
.empty{padding:28px 12px;text-align:center;color:var(--muted-foreground);font-size:13px}
.empty .ico{font-size:28px;display:block;margin-bottom:8px;opacity:.6}
.toast-wrap{position:fixed;right:20px;bottom:20px;z-index:200;display:flex;flex-direction:column;gap:8px;pointer-events:none}
.toast{background:var(--card);color:var(--card-foreground);border:1px solid var(--border);border-radius:10px;padding:10px 14px;box-shadow:0 8px 30px rgb(0 0 0/.18);font-size:13px;animation:toastIn .2s ease-out;max-width:340px}
.toast.bad{border-color:var(--destructive)}
@keyframes toastIn{from{opacity:0;transform:translateY(10px)}to{opacity:1;transform:none}}
@media(prefers-reduced-motion:reduce){*{animation:none!important;transition:none!important}}
@media(max-width:768px){
 .toast-wrap{left:12px;right:12px;bottom:80px}
 .vcard:hover{transform:none}
 .card:hover{border-color:var(--border)}
}
</style></head><body>
<div id="toastWrap" class="toast-wrap"></div>
<div id="modalRoot"></div>
<div id="glossaryTip" class="glossary-tip" style="display:none"></div>
<div class="app">
<aside class="sidebar" id="sidebar">
<div class="brand"><div class="brand-logo"><img src="data:image/svg+xml,%3Csvg%20xmlns%3D%22http%3A%2F%2Fwww.w3.org%2F2000%2Fsvg%22%20width%3D%2225%22%20height%3D%2224%22%20fill%3D%22none%22%20viewBox%3D%220%200%2025%2024%22%20id%3D%22bilibili%22%3E%3Crect%20width%3D%2224%22%20height%3D%2224%22%20x%3D%22.463%22%20fill%3D%22url%28%23paint0_linear_302_5217%29%22%20rx%3D%228%22%3E%3C%2Frect%3E%3Cpath%20fill%3D%22%23fff%22%20fill-rule%3D%22evenodd%22%20d%3D%22M8.74933%205.15976C8.53632%204.94675%208.19095%204.94675%207.97794%205.15976C7.76493%205.37277%207.76493%205.71814%207.97794%205.93115L9.41043%207.36363H6.18182C4.97684%207.36363%204%208.34047%204%209.54545V16.8182C4%2018.0232%204.97684%2019%206.18182%2019H7.45455V19.3636C7.45455%2019.6649%207.69876%2019.9091%208%2019.9091C8.30124%2019.9091%208.54545%2019.6649%208.54545%2019.3636V19H15.4545V19.3636C15.4545%2019.6649%2015.6988%2019.9091%2016%2019.9091C16.3012%2019.9091%2016.5455%2019.6649%2016.5455%2019.3636V19H17.8182C19.0232%2019%2020%2018.0232%2020%2016.8182V9.54545C20%208.34047%2019.0232%207.36363%2017.8182%207.36363H14.5896L16.022%205.93115C16.2351%205.71814%2016.2351%205.37277%2016.022%205.15976C15.809%204.94675%2015.4637%204.94675%2015.2507%205.15976L13.0689%207.34158C13.0617%207.34878%2013.0547%207.35614%2013.048%207.36363H10.952C10.9453%207.35614%2010.9383%207.34878%2010.9311%207.34158L8.74933%205.15976ZM5.81818%2010.2727C5.81818%209.67023%206.3066%209.18182%206.90909%209.18182H17.0909C17.6934%209.18182%2018.1818%209.67023%2018.1818%2010.2727V16.0909C18.1818%2016.6934%2017.6934%2017.1818%2017.0909%2017.1818H6.90909C6.3066%2017.1818%205.81818%2016.6934%205.81818%2016.0909V10.2727ZM13.6417%2012.4328L16.5508%2013.1601L16.9036%2011.7489L13.9945%2011.0217L13.6417%2012.4328ZM10.3582%2012.4328L7.44911%2013.1601L7.09633%2011.7489L10.0054%2011.0217L10.3582%2012.4328ZM12.4866%2015.1623C12.4231%2015.1108%2012.3765%2015.0596%2012.3468%2015.0225C12.2515%2014.9042%2012.1757%2014.7648%2012.1011%2014.6276C12.0677%2014.5663%2012.0345%2014.5053%2012%2014.4469C11.9655%2014.5053%2011.9324%2014.5663%2011.899%2014.6276C11.8244%2014.7648%2011.7485%2014.9041%2011.6532%2015.0225C11.6235%2015.0596%2011.5769%2015.1108%2011.5134%2015.1623C11.3883%2015.2636%2011.2015%2015.3636%2010.9393%2015.3636C10.8537%2015.3636%2010.7596%2015.307%2010.6612%2015.1607C10.6164%2015.094%2010.5823%2015.0248%2010.5592%2014.9708C10.5423%2014.9312%2010.5299%2014.8946%2010.5299%2014.8946L9.83423%2015.1068C9.84994%2015.1577%209.86943%2015.2075%209.89033%2015.2564C9.92551%2015.3388%209.98022%2015.4514%2010.0577%2015.5666C10.2039%2015.7839%2010.4886%2016.0909%2010.9393%2016.0909C11.4043%2016.0909%2011.7479%2015.9084%2011.9713%2015.7273C11.9811%2015.7193%2011.9907%2015.7114%2012%2015.7035C12.0094%2015.7114%2012.0189%2015.7193%2012.0287%2015.7273C12.2521%2015.9084%2012.5957%2016.0909%2013.0608%2016.0909C13.5114%2016.0909%2013.7961%2015.7839%2013.9423%2015.5666C14.0198%2015.4514%2014.0745%2015.3388%2014.1097%2015.2564C14.1306%2015.2075%2014.1501%2015.1577%2014.1658%2015.1068L13.4701%2014.8946C13.4701%2014.8946%2013.4577%2014.9312%2013.4409%2014.9708C13.4178%2015.0248%2013.3837%2015.094%2013.3389%2015.1607C13.2404%2015.307%2013.1464%2015.3636%2013.0608%2015.3636C12.7985%2015.3636%2012.6117%2015.2636%2012.4866%2015.1623Z%22%20clip-rule%3D%22evenodd%22%3E%3C%2Fpath%3E%3Cdefs%3E%3ClinearGradient%20id%3D%22paint0_linear_302_5217%22%20x1%3D%22.463%22%20x2%3D%2224.463%22%20y1%3D%2212%22%20y2%3D%2212%22%20gradientUnits%3D%22userSpaceOnUse%22%3E%3Cstop%20stop-color%3D%22%23ED6D6B%22%3E%3C%2Fstop%3E%3Cstop%20offset%3D%221%22%20stop-color%3D%22%23F0B076%22%3E%3C%2Fstop%3E%3C%2FlinearGradient%3E%3C%2Fdefs%3E%3C%2Fsvg%3E" alt="Bili Sync"></div><div class="brand-text"><span class="brand-title">Bili Sync</span><span class="brand-sub">视频管理系统</span></div></div>
<nav class="nav" id="nav"></nav>
</aside>
<div class="sidebar-mask" id="sidebarMask" onclick="toggleSidebar()"></div>
<div class="main">
<header class="topbar">
<button class="icon-btn sb-trigger" onclick="toggleSidebar()" title="菜单">☰</button>
<div class="topbar-spacer"></div>
<span class="badge" title="Cloudflare Worker + GitHub Actions" style="height:30px;display:inline-flex;align-items:center">Bili Sync CF</span>
<button class="icon-btn" id="themeBtn" onclick="toggleTheme()" title="切换主题">🌓</button>
<button class="btn-outline" id="installBtn" style="display:none" onclick="installPwa()">安装</button>
<button class="btn-outline" onclick="go('changelog')">更新记录</button>
<a class="btn-outline" href="https://github.com/icezxf/bili-sync-cf" target="_blank" rel="noreferrer">文档</a>
<button class="btn-outline" onclick="logout()">退出</button>
</header>
<div class="content"><div id="pages"></div></div>
</div>
</div><nav class="tabbar" id="tabbar"></nav>
<script>
const ICONS={
 dashboard:'<svg viewBox="0 0 24 24"><path d="M3 3v18h18"/><path d="M18 17V9"/><path d="M13 17V5"/><path d="M8 17v-3"/></svg>',
 logs:'<svg viewBox="0 0 24 24"><path d="M15 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7Z"/><path d="M14 2v4a2 2 0 0 0 2 2h4"/><path d="M8 13h8"/><path d="M8 17h8"/></svg>',
 videos:'<svg viewBox="0 0 24 24"><path d="m16 13 5.223 3.482a.5.5 0 0 0 .777-.416V7.87a.5.5 0 0 0-.752-.432L16 10.5"/><rect x="2" y="6" width="14" height="12" rx="2"/></svg>',
 sources:'<svg viewBox="0 0 24 24"><path d="M8 6h13"/><path d="M8 12h13"/><path d="M8 18h13"/><path d="M3 6h.01"/><path d="M3 12h.01"/><path d="M3 18h.01"/></svg>',
 queue:'<svg viewBox="0 0 24 24"><rect x="3" y="5" width="6" height="6" rx="1"/><path d="m3 17 2 2 4-4"/><path d="M13 6h8"/><path d="M13 12h8"/><path d="M13 18h8"/></svg>',
 settings:'<svg viewBox="0 0 24 24"><path d="M12.22 2h-.44a2 2 0 0 0-2 2v.18a2 2 0 0 1-1 1.73l-.43.25a2 2 0 0 1-2 0l-.15-.08a2 2 0 0 0-2.73.73l-.22.38a2 2 0 0 0 .73 2.73l.15.1a2 2 0 0 1 1 1.72v.51a2 2 0 0 1-1 1.74l-.15.09a2 2 0 0 0-.73 2.73l.22.38a2 2 0 0 0 2.73.73l.15-.08a2 2 0 0 1 2 0l.43.25a2 2 0 0 1 1 1.73V20a2 2 0 0 0 2 2h.44a2 2 0 0 0 2-2v-.18a2 2 0 0 1 1-1.73l.43-.25a2 2 0 0 1 2 0l.15.08a2 2 0 0 0 2.73-.73l.22-.39a2 2 0 0 0-.73-2.73l-.15-.08a2 2 0 0 1-1-1.74v-.5a2 2 0 0 1 1-1.74l.15-.09a2 2 0 0 0 .73-2.73l-.22-.38a2 2 0 0 0-2.73-.73l-.15.08a2 2 0 0 1-2 0l-.43-.25a2 2 0 0 1-1-1.73V4a2 2 0 0 0-2-2z"/><circle cx="12" cy="12" r="3"/></svg>',
 qr:'<svg viewBox="0 0 24 24"><rect width="5" height="5" x="3" y="3" rx="1"/><rect width="5" height="5" x="16" y="3" rx="1"/><rect width="5" height="5" x="3" y="16" rx="1"/><path d="M21 16h-3a2 2 0 0 0-2 2v3"/><path d="M21 21v.01"/><path d="M12 7v3a2 2 0 0 1-2 2H7"/><path d="M3 12h.01"/><path d="M12 3h.01"/><path d="M12 16v.01"/><path d="M16 12h1"/><path d="M21 12v.01"/><path d="M12 21v-1"/></svg>',
 database:'<svg viewBox="0 0 24 24"><ellipse cx="12" cy="5" rx="9" ry="3"/><path d="M3 5V19A9 3 0 0 0 21 19V5"/><path d="M3 12A9 3 0 0 0 21 12"/></svg>'
};
const ICON_SV=' fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"';
const GLOSSARY={
 '视频源':'一个要同步的内容来源：UP主投稿、收藏夹、合集、番剧、YouTube、抖音等。',
 '任务队列':'GitHub Actions 每次同步产生的任务记录与日志。',
 '视频质量':'选择下载视频的最高/最低分辨率范围（如 8k~360p）。',
 '编码优先级':'优先选择 avc（兼容好）/hev/av1 编码。',
 '并发源':'同时处理几个视频源。',
 '并发视频':'同一源内并行下载的视频个数（B站/YouTube 支持）。',
 '并发分页':'单视频内并发分片数（yt-dlp --concurrent-fragments）。',
 '大源':'已同步视频数超过阈值的源，可限制每轮下载数量/分片。',
 '增量获取':'按已同步 archive 扫描，遇到已归档视频即停止。',
 '弹幕刷新':'重新抓取最新弹幕并替换云盘上的 ASS 字幕。',
 '分季结构':'番剧按 Season 目录和 season.nfo 组织文件。',
 '云盘映射':'本地路径与139云盘文件ID的对应关系，用于删除/更新。',
 '秒传':'139云盘发现同内容文件已存在时直接复用（无需上传）。',
 '网络代理':'yt-dlp/云盘/弹幕访问使用的 SOCKS5/HTTP 代理。',
 'HDR':'高动态范围视频；开启禁用HDR后只选 SDR 流。',
 'Aria2':'外置下载器（多连接）；需启用 parallel_download_use_aria2。',
 'AI 重命名':'调用 AI 接口生成新标题，并记录历史保持风格一致。',
 '推送通知':'同步完成或云盘变化时通过 Server酱/企业微信/Webhook 发送通知。',
 '扫码登录':'用 B站 / 移动云盘 App 扫码获取登录凭证。',
 '同时处理源数':'并发处理几个视频源（concurrent_sources）。',
 '同时处理视频数':'同一源内并行下载的视频数（concurrent_video）。',
 '弹幕':'下载 B站弹幕并转 ASS；支持样式设置与定期刷新。',
 '更新记录':'版本更新摘要。',
 '合集文件夹模式':'合集源目录/命名模式：separate 每视频独立目录；unified 合集统一目录；up_seasonal 同UP分季目录。', '分季结构':'把多P/番剧/合集内容放入 Season 目录并采用 SxxEyy 命名。', '每轮扫描数量':'单个B站源每轮最多新下载的视频数（--max-downloads），0 表示不限。', '自适应扫描频率':'上一轮无新增视频时自动延长扫描间隔，上限为自适应最大间隔。', 'NFO':'Kodi/Emby/Jellyfin 可读的元数据文件（movie/tvshow/season/episode）。',
 '暂停扫描':'这些平台的视频源将跳过本轮扫描（仍处理删除/弹幕队列）。',
 '番剧预告':'B站番剧的预告/PV 等 section_type=1 的集，默认跳过不下载同步。',
 '漫画':'B站漫画源：填漫画链接或 mc 号（comic_id），每话打包为 CBZ。',
 '课程':'B站课程源：填课程 season_id 或课程链接。', '元数据':'视频信息、NFO、封面、字幕、弹幕等附属数据。',
};
function showGlossary(el){const term=el.getAttribute('data-glossary-term');const desc=GLOSSARY[term];if(!desc)return;const tip=document.getElementById('glossaryTip');if(!tip)return;tip.textContent=desc;tip.style.display='block';const r=el.getBoundingClientRect();const tw=Math.min(300,window.innerWidth-24);tip.style.maxWidth=tw+'px';tip.style.left=Math.max(8,Math.min(window.innerWidth-tw-8,r.left))+'px';tip.style.top=Math.min(window.innerHeight-100,r.bottom+8)+'px'}
function hideGlossary(){const tip=document.getElementById('glossaryTip');if(tip)tip.style.display='none'}
function attachGlossary(){const root=document.getElementById('pages');if(!root)return;const cand=root.querySelectorAll('label,th,h2,button,[data-glossary-term]');for(const el of cand){if(el.closest('.modal'))continue;let term=el.getAttribute('data-glossary-term')||el.textContent.trim();if(GLOSSARY[term]){el.setAttribute('data-glossary-term',term);el.classList.add('has-glossary')}}}
document.addEventListener('mouseover',e=>{const el=e.target.closest&&e.target.closest('[data-glossary-term]');if(el&&GLOSSARY[el.getAttribute('data-glossary-term')])showGlossary(el)});
document.addEventListener('mouseout',e=>{if(e.target.closest&&e.target.closest('[data-glossary-term]'))hideGlossary()});
document.addEventListener('click',e=>{const el=e.target.closest&&e.target.closest('[data-glossary-term]');if(el&&GLOSSARY[el.getAttribute('data-glossary-term')])showGlossary(el)});
const PAGES=[
 {id:'dashboard',ico:'📊',name:'仪表盘',title:'仪表盘',desc:'同步概览与手动触发',render:renderSync},
 {id:'logs',ico:'📄',name:'日志',title:'日志',desc:'同步日志与运行记录',render:renderLogs},
 {id:'videos',ico:'🎞️',name:'视频',title:'视频',desc:'已同步的视频，搜索/筛选/删除',render:renderVideos},
 {id:'sources',ico:'📺',name:'视频源',title:'视频源',desc:'B站 / YouTube / 抖音 / TikTok',render:renderSources},
 {id:'add-source',ico:'➕',name:'添加视频源',title:'添加视频源',desc:'搜索/输入/批量添加视频源',render:renderAddSource},
 {id:'queue',ico:'📋',name:'任务队列',title:'任务队列',desc:'同步任务记录与云盘文件',render:renderStatus},
 {id:'settings',ico:'⚙️',name:'设置',title:'设置',desc:'凭证、下载、推送、AI等全部配置',render:renderSettings},
 {id:'video',ico:'🎬',name:'视频详情',title:'视频详情',desc:'视频详情与播放',render:renderVideoDetail},
 {id:'changelog',ico:'📜',name:'更新记录',title:'更新记录',desc:'版本更新记录',render:renderChangelog},
 {id:'qr',ico:'📱',name:'扫码登录',title:'扫码登录',desc:'移动云盘 / B站扫码授权',render:renderQr},
 {id:'database',ico:'🗄️',name:'数据库管理',title:'数据库管理',desc:'统计与清理',render:renderDatabase},
];
const EN={
 '仪表盘':'Dashboard','日志':'Logs','视频':'Videos','视频源':'Sources','任务队列':'Task Queue','设置':'Settings','扫码登录':'QR Login','数据库管理':'Database','添加视频源':'Add Source','视频详情':'Video Detail','更新记录':'Changelog',
 '同步概览与手动触发':'Sync overview & manual trigger','同步日志与运行记录':'Sync logs and runs','已同步的视频，搜索/筛选/删除':'Synced videos: search/filter/delete','B站 / YouTube / 抖音 / TikTok':'Sources','同步任务记录与云盘文件':'Sync jobs and cloud files','设置项':'Settings','视频详情与播放':'Video details and playback','移动云盘 / B站扫码授权':'Mobile Cloud / Bilibili QR login','统计与清理':'Stats and cleanup','视频源批量添加与搜索':'Add sources by search or batch',
 '总览':'Overview','内容管理':'Content','系统':'System','其他':'Other','首页':'Home',
 '移动云盘':'Mobile Cloud','文件命名':'Naming','视频质量':'Quality','下载设置':'Download','弹幕设置':'Danmaku','B站凭证':'Bilibili Credential','YouTube登录':'YouTube Login','网络代理':'Network Proxy','抖音登录':'Douyin Login','TikTok登录':'TikTok Login','风控设置':'Risk Control','验证码风控':'Captcha','Aria2监控':'Aria2 Monitor','界面':'Interface','推送通知':'Notifications','AI 重命名':'AI Rename','快捷路径':'Quick Paths','系统设置':'System',
 '保存':'Save','刷新':'Refresh','搜索':'Search','立即同步':'Sync Now','文档':'Docs','退出':'Logout','安装':'Install','添加为源':'Add as source','添加选中':'Add selected','批量删除':'Batch delete','详情':'Detail','删视频':'Delete','取消':'Cancel','确定':'OK','关闭':'Close','清空历史':'Clear history','AI 提示词':'AI Prompts','命名历史':'Rename History',
 '登录':'Login','访问密码':'Password','视频源列表':'Sources','添加视频源':'Add Source','批量添加':'Bulk Add','搜索添加':'Search & Add','更新记录':'Changelog','已同步视频':'Synced Videos','同步日志':'Sync Logs','任务记录':'Sync Jobs','云盘文件（最近100）':'Cloud Files (latest 100)',
 '全部平台':'All Platforms','全部源':'All sources','全部状态':'All statuses','全部级别':'All levels','日志级别':'Log Level','搜索标题':'Search title',
 '上一页':'Prev', '下一页':'Next', '上次同步：':'Last sync:', '下次同步：':'Next sync:', '下载选项（B站/外源通用）':'Download options (Bilibili / external)', '云盘文件':'Cloud files', '云盘映射':'Cloud mappings', '云盘目录':'Cloud directory', '优化数据库':'Optimize database', '停用':'Disabled', '全部清理':'Clean all', '内容':'Content', '凭证 / 参数':'Credential / args', '删':'Delete', '删除视频':'Delete video', '刷新弹幕':'Refresh danmaku', '加入时间':'Added at', '加载中…':'Loading…', '发布日期':'Published', '可视化编辑 filter_option':'Edit filter_option', '合集':'Collections', '同步时间':'Sync time', '名称':'Name', '启用':'Enabled', '基础':'Basic', '大小':'Size', '季度':'Seasons', '平台/类型':'Platform / Type', '开始':'Start', '当前任务：':'Current job:', '打开原视频':'Open original', '扫描已删除':'Scan deleted', '抖音':'Douyin', '搜索中…':'Searching…', '操作':'Actions', '收藏夹':'Favorites','B站漫画':'Bilibili Manga','B站课程':'Bilibili Courses', '文件名':'File name', '无匹配设置项':'No matching settings', '无季度数据':'No season data', '无结果':'No results', '无视频/无结果':'No videos / no results', '日志加载中…':'Loading logs…', '时长':'Duration', '时间':'Time', '暂无':'None', '暂无 AI 命名历史':'No AI rename history', '暂无日志，跑一次同步后会有':'No logs yet; run a sync first', '暂无视频记录':'No videos yet', '最近更新':'Last updated', '最近状态':'Last status', '未选择视频':'No video selected', '来源':'Source', '标题':'Title', '添加':'Add', '清理AI历史':'Clear AI history', '清理任务记录':'Clear job records', '清理历史任务':'Clear job history', '清理只删本项目的记录，不动云盘文件。':'Cleanup only removes records in this project, not cloud files.', '清理孤立视频记录':'Clear orphan video records', '清理日志':'Clear logs', '源':'Source', '状态':'Status', '番剧':'Bangumi', '结束':'Finished', '结果':'Result', '继承全局':'Inherit global','已删除':'Deleted', '编辑':'Edit', '获取名称':'Fetch name', '视频ID':'Video ID', '视频命名提示词':'Video prompt', '视频管理系统':'Video manager', '视频记录':'Videos', '角色':'Role', '触发':'Trigger', '该任务暂无日志':'No logs for this job', '该源专用 Cookie':'Source Cookie', '过滤':'Filter', '还没有视频源':'No sources yet', '选择季度':'Select seasons',
};
function curLang(){return ST.language==='en'?'en':'zh-CN'}
function tr(k){return curLang()==='en'?(EN[k]||k):k}
function pageTitle(p){return curLang()==='en'?(EN[p.title]||p.title):p.title}
function pageDesc(p){return curLang()==='en'?(EN[p.desc]||p.desc):p.desc}
function groupName(g){return curLang()==='en'?(EN[g.name]||g.name):g.name}
function applyLang(){if(curLang()!=='en'){attachGlossary();return}const walk=(root)=>{if(!root)return;const w=document.createTreeWalker(root,NodeFilter.SHOW_TEXT);const arr=[];let n;while((n=w.nextNode()))arr.push(n);for(const t of arr){const v=t.nodeValue;const k=(v||'').trim();if(k&&EN[k])t.nodeValue=v.replace(k,EN[k]);}};walk(document.body);document.querySelectorAll('[placeholder],[title]').forEach(el=>{for(const a of ['placeholder','title']){const v=el.getAttribute(a);if(v&&EN[v.trim()])el.setAttribute(a,EN[v.trim()])}});attachGlossary()}
const SETGROUPS=[
 {id:'naming',ico:'📝',name:'文件命名',fields:[['video_name','视频文件夹模板','text','{{upper_name}}/{{title}}'],['page_name','单P文件名模板','text','{{upper_name}}-{{title}}-{{pubtime|%Y%m%d}}'],['multi_page_name','多P文件名模板','text','P{{pid_pad}}.{{ptitle}}'],['bangumi_name','番剧文件名模板','text','S{{season_pad}}E{{pid_pad}}'],['bangumi_folder_name','番剧文件夹模板','text','{{series_title}}'],['collection_unified_name','合集统一命名','text','S{{season_pad}}E{{episode_pad}}{{#if is_multi_page}}P{{pid_pad}}{{/if}} - {{title}}'],['collection_folder_mode','合集文件夹模式','select:separate,unified,up_seasonal','unified'],['folder_structure','文件夹结构','text','Season {{season_pad}}'],['time_format','时间格式','text','%Y-%m-%d'],['download_staging_dir','下载暂存目录','text'],['multi_page_use_season_structure','多P使用分季结构','bool','false'],['auto_reorganize_pages','自动重组分页','bool','true'],['filename_strict_cleaning','文件名严格清理','bool','true'],['collection_use_season_structure','合集使用分季结构','bool'],['bangumi_use_season_structure','番剧使用分季结构','bool'],['nfo_include_genre','NFO包含类型','bool','true'],['nfo_time_type','NFO时间类型','select:favtime,pubtime','favtime'],['nfo_include_bilibili_info','NFO包含B站信息','bool','true'],['nfo_include_actor_info','NFO包含演员(UP主)信息','bool','true'],['nfo_enabled','生成NFO文件','bool','true'],['nfo_default_country','NFO默认国家','text','中国'],['nfo_default_studio','NFO默认制作方','text','哔哩哔哩'],['nfo_default_tvshow_status','NFO剧集默认状态','text','Continuing'],['nfo_default_mpaa','NFO默认分级(留空不写)','text',''],['nfo_empty_upper_strategy','空UP主策略','select:skip,placeholder,default','skip'],['nfo_empty_upper_placeholder','空UP主占位名','text','官方内容'],['nfo_empty_upper_default_name','空UP主默认名','text','哔哩哔哩']]},
 {id:'quality',ico:'🎬',name:'视频质量',fields:[['video_max_quality','视频最高质量','select:8k,4k,1080p,720p,480p,360p','8k'],['video_min_quality','视频最低质量','select:360p,480p,720p,1080p,4k','360p'],['audio_max_quality','音频最高质量','select:hires,320k,192k,128k,64k','hires'],['audio_min_quality','音频最低质量','select:64k,128k','64k'],['codec_priority','编解码器优先级','select:avc_hev_av1,av1_hev_avc,hev_avc_av1,avc_only','avc_hev_av1'],['no_dolby_video','禁用杜比视界','bool'],['no_dolby_audio','禁用杜比音频','bool'],['no_hdr','禁用HDR','bool'],['no_hires','禁用Hi-Res','bool'],['prefer_douyin_original','抖音优先原画','bool']]},
 {id:'download',ico:'⬇️',name:'下载设置',fields:[['ytdlp_format','yt-dlp格式（留空自动生成）','text'],['ytdlp_args','额外参数','text'],['timeout','单源超时(秒)','number','1800'],['concurrent_sources','同时处理源数','number','1'],['parallel_download_threads','下载线程数','number','4'],['parallel_download_googlevideo_max_connections','GoogleVideo连接数','number','16'],['parallel_download_enabled','启用并行下载','bool'],['parallel_download_use_aria2','使用Aria2','bool'],['concurrent_video','同时处理视频数','number','3'],['concurrent_page','每视频并发分页','number','2'],['rate_limit','速率限制（每时长次数）','text','4'],['rate_duration','限速时长(ms)','text','250'],['submission_scan_batch_size','B站源每轮扫描数量(0=不限)','number','0'],['submission_adaptive_scan','B站源自适应扫描频率','bool'],['submission_adaptive_max_hours','自适应最大间隔(小时)','number','24'],['paused_scan_platforms','暂停扫描平台(逗号分隔:B站,YouTube,抖音,TikTok)','text'],['skip_bangumi_preview','跳过番剧预告','bool','true']]},
 {id:'danmaku',ico:'💬',name:'弹幕设置',fields:[['danmaku_duration','弹幕持续时间(秒)','number','15'],['danmaku_font','字体','text','黑体'],['danmaku_font_size','字体大小','number','25'],['danmaku_width_ratio','宽度比例','number','1.2'],['danmaku_horizontal_gap','水平间距','number','20'],['danmaku_lane_size','轨道高度','number','32'],['danmaku_float_percentage','滚动弹幕比例','number','0.5'],['danmaku_bottom_percentage','底部弹幕比例','number','0.3'],['danmaku_opacity','透明度(0-255)','number','76'],['danmaku_outline','描边','number','0.8'],['danmaku_time_offset','时间偏移','number','0'],['danmaku_bold','粗体','bool','true'],['danmaku_update_enabled','启用弹幕更新','bool'],['danmaku_update_fresh_days','新视频更新天数','number','3'],['danmaku_update_fresh_interval_hours','新视频更新间隔(时)','number','6'],['danmaku_update_mature_days','成熟视频天数','number','30'],['danmaku_update_mature_interval_days','成熟视频更新间隔(天)','number','3'],['danmaku_update_cold_days','冷门视频天数','number','180'],['danmaku_update_cold_interval_days','冷门视频更新间隔(天)','number','30']]},
 {id:'credential',ico:'🔑',name:'B站凭证',fields:[['sessdata','SESSDATA','password'],['bili_jct','bili_jct','password'],['buvid3','buvid3','password'],['dedeuserid','DedeUserID','text'],['ac_time_value','ac_time_value','password'],['buvid4','buvid4','password'],['dedeuserid_ck_md5','DedeUserID__ckMd5','password']]},
 {id:'youtube_login',ico:'▶️',name:'YouTube登录',fields:[['youtube_cookies','YouTube cookies.txt(Netscape)','textarea']]},
 {id:'network_proxy',ico:'🌐',name:'网络代理',fields:[['network_proxy','网络代理地址','text'],['youtube_proxy','YouTube 专用代理（留空用上面的代理）','text']]},
 {id:'douyin_login',ico:'🎵',name:'抖音登录',fields:[['douyin_cookie','抖音 Cookie','password']]},
 {id:'tiktok_login',ico:'🎶',name:'TikTok登录',fields:[['tiktok_cookie','TikTok Cookie','password']]},
 {id:'risk',ico:'🛡️',name:'风控设置',fields:[['large_submission_threshold','大量视频UP主阈值','number','100'],['base_request_delay','基础请求间隔(ms)','number','200'],['source_delay','源之间延迟(秒)','number','2'],['submission_source_delay','投稿源延迟(秒)','number','5'],['dynamic_api_delay_multiplier','动态API延迟倍数','number','1.5'],['batch_size','批量大小','number','5'],['batch_delay_seconds','批量间隔(秒)','number','2'],['max_delay_multiplier','最大延迟倍数','number','4'],['auto_backoff_base_seconds','退避基数(秒)','number','10'],['auto_backoff_max_multiplier','退避最大倍数','number','5'],['large_source_download_threshold','大源下载阈值','number','1000'],['large_source_max_videos_per_round','大源每轮最大视频','number','0'],['large_source_max_pages_per_round','大源每轮最大分页','number','2000'],['large_source_concurrent_video','大源并发视频','number','1'],['large_source_concurrent_page','大源并发分页','number','1'],['enable_progressive_delay','渐进式延迟','bool','true'],['enable_dynamic_api_delay','动态API延迟','bool','true'],['enable_batch_processing','批量处理','bool'],['enable_auto_backoff','自动退避','bool','true'],['enable_large_source_download_limit','大源下载限制','bool','true'],['large_submission_delay_multiplier','大量投稿延迟倍数','number','2'],['large_source_download_page_threshold','大源下载分页阈值','number','1000'],['large_source_playurl_limit','大源playurl限制','number','1'],['large_source_playurl_duration_ms','大源playurl时长(ms)','number','1000'],['enable_incremental_fetch','启用增量获取','bool','true'],['incremental_fallback_to_full','增量回退全量','bool','true'],['audio_only_use_low_qn_for_playurl','仅音频用低质量playurl','bool','true']]},
 {id:'captcha',ico:'🔐',name:'验证码风控',fields:[['risk_control_enabled','启用风控验证','bool'],['risk_control_timeout','验证超时(秒)','number','300'],['auto_solve_api_key','验证码服务API Key','password'],['auto_solve_max_retries','最大重试','number','3'],['auto_solve_timeout','打码超时(秒)','number','300']]},
 {id:'aria2',ico:'📦',name:'Aria2监控',fields:[['enable_aria2_health_check','启用健康检查','bool'],['aria2_health_check_interval','检查间隔(秒)','number','300'],['enable_aria2_auto_restart','启用自动重启','bool']]},
 {id:'interface',ico:'🎨',name:'界面',fields:[['theme','主题','select:auto,light,dark'],['language','界面语言','select:zh-CN,en','zh-CN']]},
 {id:'notification',ico:'🔔',name:'推送通知',fields:[['notify_channel','渠道','select:none,serverchan,serverchan3,wecom,webhook'],['serverchan_key','Server酱 SendKey','password'],['serverchan3_uid','Server酱3 UID','text'],['serverchan3_sendkey','Server酱3 SendKey','password'],['wecom_webhook','企业微信Webhook','text'],['wecom_mentioned_list','企业微信@列表','text'],['wecom_mention_all','@所有人','bool'],['wecom_msgtype','企业微信消息类型','select:markdown,text','markdown'],['webhook_url','Webhook URL','text'],['webhook_bearer','Bearer Token','password'],['webhook_custom_headers','自定义Headers','textarea'],['webhook_body','自定义Body','textarea'],['notify_min_videos','最少新增视频','number','1'],['notify_channel_enabled','扫描完成通知（达到阈值才推）','bool'],['webhook_synology_chat_template','群晖Chat模板','textarea',''],['webhook_format','Webhook 格式','select:auto,generic,opensend,custom,synology_chat','auto'],['notification_timeout','通知超时(秒)','number','10'],['notification_retry_count','通知重试次数','number','3']]},
 {id:'ai_rename',ico:'🤖',name:'AI 重命名',fields:[['ai_rename_enabled','启用AI重命名','bool'],['ai_provider','提供商','select:deepseek_web,deepseek,custom'],['ai_token','DeepSeek Web Token','password'],['ai_base_url','API Base URL','text','https://api.deepseek.com/v1'],['ai_api_key','API Key','password'],['ai_model','模型','text','deepseek-v4-flash'],['ai_timeout','超时(秒)','number','30'],['ai_video_prompt','视频命名提示词','textarea'],['ai_audio_prompt','音频命名提示词','textarea'],['ai_rename_parent_dir','重命名父目录','bool']]},  {id:'database',ico:'🗄️',name:'数据库管理',fields:[]},

 {id:'mobile_cloud',ico:'☁️',name:'移动云盘',fields:[['mobile139_enabled','启用云盘同步','bool'],['mobile139_auth','Authorization（可扫码填入）','password'],['mobile139_remote_root','云盘根目录','text','BiliSync']]},
 {id:'quick_paths',ico:'📁',name:'快捷路径',fields:[['pugv_quick_path','课程快捷路径','text'],['manga_quick_path','漫画快捷路径','text'],['favorite_quick_path','收藏夹默认路径模板','text','/Downloads/收藏夹/{{name}}'],['collection_quick_path','合集默认路径模板','text','/Downloads/合集/{{name}}'],['submission_quick_path','投稿默认路径模板','text','/Downloads/{{upper_name}}/{{name}}'],['bangumi_quick_path','番剧默认路径模板','text','/Downloads/番剧/{{name}}'],['youtube_quick_path','YouTube默认路径模板','text','/Downloads/YouTube/{{name}}'],['douyin_quick_path','抖音默认路径模板','text','/Downloads/抖音/{{name}}']]},
 {id:'system',ico:'⚙️',name:'系统设置',fields:[['interval','扫描间隔(秒)','number','1200'],['admin_password','登录密码(改后立即生效)','password'],['bind_address','服务端口','text','0.0.0.0:12345'],['upper_path','UP主头像缓存路径(云端相对目录)','text','upper_face'],['ffmpeg_path','ffmpeg路径','text'],['cdn_sorting','启用CDN排序','bool'],['scan_deleted_videos','默认扫描已删除','bool'],['ai_subtitle_language','AI字幕语言','text','zh-CN']]},
];
let loggedIn=false,current='dashboard',setGroup='naming',platformFilter='all',videoQ='',ST={},SETQ='',QUEUES={},JOBS=[],VLOADING=false,FILES=[],SOURCES=[],VIDEOS=[],VIDEOTOTAL=0,VIDEOPAGE=1,VPAGES=1,VIDEOFILTER={q:'',platform:'all',source:'all',status:'all'},CURRENTVIDEO=null,VSEL=new Set(),SRC_SEARCH=[],DETAILPAGES=[],DETAILPAGE=1,LOGS=[],DBSTATS={},qrToken='',qrTimer=null,qrImg='',biliQrToken='',biliQrTimer=null,biliQrImg='',biliQrMsg='';
function esc(s){return String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]))}
function themeMode(){return localStorage.getItem('theme_mode')||ST.theme||'auto'}
function applyTheme(){const m=themeMode();let t=m;if(m==='auto')t=matchMedia('(prefers-color-scheme:dark)').matches?'dark':'light';document.documentElement.dataset.theme=t==='dark'?'dark':'';const b=document.getElementById('themeBtn');if(b){b.textContent=m==='auto'?'🌓':m==='dark'?'🌙':'☀️';b.title='主题：'+m}}
function toggleTheme(){const order=['auto','light','dark'];const cur=themeMode();const next=order[(order.indexOf(cur)+1)%3];localStorage.setItem('theme_mode',next);applyTheme();toast('主题：'+next)}
let TOKEN=localStorage.getItem('bscf_token')||'';
(function(){const _f=window.fetch.bind(window);window.fetch=function(p,o){o=Object.assign({},o||{});const h=Object.assign({},o.headers||{});if(TOKEN&&typeof p==='string'&&p.indexOf('/api/')===0&&p.indexOf('/api/login')!==0)h['Authorization']='Bearer '+TOKEN;o.headers=h;return _f(p,o)}})();
function showLogin(msg){document.getElementById('pages').innerHTML='<div class="card" style="max-width:380px;margin:60px auto"><h2>🔒 登录</h2><p class="muted">'+(msg||'请输入访问密码')+'</p><label>访问密码</label><input id="loginPwd" type="password" placeholder="默认 admin123" onkeydown="if(event.keyCode==13)doLogin()"><button style="margin-top:14px;width:100%" onclick="doLogin()">登录</button></div>'}
async function doLogin(){const pwd=document.getElementById('loginPwd').value;const r=await fetch('/api/login',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({password:pwd})});const d=await r.json();if(d.success){TOKEN=d.token;localStorage.setItem('bscf_token',TOKEN);loggedIn=true;loadAll()}else{showLogin(d.error||'密码错误')}}
function toast(msg,kind){try{const w=document.getElementById('toastWrap');if(!w)return;const d=document.createElement('div');d.className='toast'+(kind==='bad'?' bad':'');d.textContent=String(msg);w.appendChild(d);setTimeout(()=>{try{d.remove()}catch(e){}},3200)}catch(e){}}
function openModal(opts){const root=document.getElementById('modalRoot');if(!root)return;const acts=opts.actions||[];window.__modalActions=acts;root.innerHTML='<div class="modal-mask" onclick="if(event.target===this)closeModal()"><div class="modal" role="dialog" aria-modal="true"><div class="modal-head"><span>'+esc(opts.title||'')+'</span><button class="ghost" style="height:28px;padding:0 9px" onclick="closeModal()">✕</button></div><div class="modal-body">'+(opts.bodyHtml||'')+'</div><div class="modal-foot">'+acts.map((a,i)=>'<button class="'+(a.kind||'ghost')+'" onclick="window.__modalAct('+i+')">'+esc(a.label)+'</button>').join('')+'</div></div></div>';document.body.style.overflow='hidden';if(curLang()==='en'){const rootEl=root;const w=document.createTreeWalker(rootEl,NodeFilter.SHOW_TEXT);let n;while((n=w.nextNode())){const k=(n.nodeValue||'').trim();if(EN[k])n.nodeValue=n.nodeValue.replace(k,EN[k])}}if(opts.onMounted)try{opts.onMounted()}catch(e){}}
function closeModal(){const root=document.getElementById('modalRoot');if(root)root.innerHTML='';document.body.style.overflow='';window.__modalActions=[]}
window.__modalAct=function(i){const a=(window.__modalActions||[])[i];if(!a)return;const r=a.onclick?a.onclick():undefined;if(r!==false)closeModal()};
document.addEventListener('keydown',e=>{if(e.key==='Escape')closeModal()});
function confirmDialog(msg){return new Promise(res=>{openModal({title:'确认',bodyHtml:'<p style="margin:0;line-height:1.7">'+esc(msg)+'</p>',actions:[{label:'取消',onclick:()=>{res(false)}},{label:'确定',kind:'danger',onclick:()=>{res(true)}}]})})}
function openAiPromptDialog(){openModal({title:'AI 提示词',bodyHtml:'<label>视频命名提示词</label><textarea id="aiVideoPromptDlg" style="min-height:120px">'+esc(ST.ai_video_prompt||'')+'</textarea><label>音频命名提示词</label><textarea id="aiAudioPromptDlg" style="min-height:100px">'+esc(ST.ai_audio_prompt||'')+'</textarea>',actions:[{label:'取消'},{label:'保存',onclick:async()=>{const vp=document.getElementById('aiVideoPromptDlg').value;const ap=document.getElementById('aiAudioPromptDlg').value;ST.ai_video_prompt=vp;ST.ai_audio_prompt=ap;try{await fetch('/api/settings',{method:'POST',headers:{'Content-Type':'application/json','Authorization':'Bearer '+TOKEN},body:JSON.stringify({ai_video_prompt:vp,ai_audio_prompt:ap})});toast('提示词已保存')}catch(e){toast('保存失败：'+e,'bad')}}}]})}
async function openAiHistoryDialog(){let rows=[];try{const d=await apiFull('/api/ai/history?limit=100');rows=d.data||[]}catch(e){}const body=rows.length?'<div style="max-height:360px;overflow:auto"><table><tr><th>时间</th><th>源</th><th>角色</th><th>内容</th></tr>'+rows.map(r=>'<tr><td>'+esc(r.created_at||'')+'</td><td>'+esc(String(r.source_id||''))+'</td><td>'+esc(r.role||'')+'</td><td style="max-width:260px;word-break:break-all">'+esc(String(r.content||'').slice(0,200))+'</td></tr>').join('')+'</table></div>':'<p class="muted" style="margin:0">暂无 AI 命名历史</p>';openModal({title:'AI 命名历史',bodyHtml:body,actions:[{label:'清空历史',kind:'danger',onclick:async()=>{try{const d=await api('/api/ai/history/clear',{method:'POST'});toast(d.message||'已清空');setTimeout(openAiHistoryDialog,250)}catch(e){toast('清空失败：'+e,'bad')}}},{label:'关闭'}]})}
async function api(p,o){o=o||{};o.headers=o.headers||{};if(typeof Headers==='function'&&!(o.headers instanceof Headers)){}o.headers['Authorization']='Bearer '+TOKEN;const r=await fetch(p,o);const d=await r.json();if(d.unauthorized||r.status===401){loggedIn=false;showLogin(d.error);throw new Error('unauthorized')}return d.data??d}
async function apiFull(p,o){o=o||{};o.headers=o.headers||{};o.headers['Authorization']='Bearer '+TOKEN;const r=await fetch(p,o);const d=await r.json();if(d.unauthorized||r.status===401){loggedIn=false;showLogin(d.error);throw new Error('unauthorized')}return d}
async function loadVideos(page){VSEL.clear();VLOADING=true;VIDEOPAGE=Math.max(1,page||1);const f=VIDEOFILTER;const p=new URLSearchParams();p.set('page',String(VIDEOPAGE));p.set('page_size','12');if(f.q)p.set('q',f.q);if(f.platform&&f.platform!=='all')p.set('platform',f.platform);if(f.source&&f.source!=='all')p.set('source_id',f.source);if(f.status&&f.status!=='all')p.set('status',f.status);try{const d=await apiFull('/api/videos?'+p.toString());VIDEOS=d.data||[];VIDEOTOTAL=d.total||0;VPAGES=d.total_pages||1;VIDEOPAGE=d.page||1}catch(e){VIDEOS=[];VIDEOTOTAL=0;VPAGES=1}finally{VLOADING=false}}
async function videoSearch(page){VIDEOFILTER.q=(document.getElementById('vq')?.value||'').trim();VIDEOFILTER.platform=document.getElementById('vplat')?.value||'all';VIDEOFILTER.source=document.getElementById('vsrc')?.value||'all';VIDEOFILTER.status=document.getElementById('vstatus')?.value||'all';await loadVideos(page||1);renderPage()}
async function openVideo(id){CURRENTVIDEO=null;DETAILPAGES=[];DETAILPAGE=1;try{const d=await apiFull('/api/videos?id='+id+'&page_size=1');CURRENTVIDEO=(d.data||[])[0]||null}catch(e){}if(!CURRENTVIDEO){toast('未找到视频','bad');return}const vid=String(CURRENTVIDEO.item_key||'').split(' ').pop()||'';const isBili=['submission','favorite','watch_later','collection','bangumi'].includes(CURRENTVIDEO.source_type);if(isBili&&/^BV/.test(vid)){try{const p=await apiFull('/api/bili/pages?bvid='+encodeURIComponent(vid));if(p&&p.success&&p.data)DETAILPAGES=p.data.pages||[]}catch(e){}}current='video';renderNav();renderPage()}
function selectPage(n){DETAILPAGE=n;renderPage()}
async function refreshDanmaku(id){try{const d=await api('/api/videos/'+id+'/danmaku',{method:'POST'});toast(d.message||'已加入弹幕刷新队列')}catch(e){toast('刷新失败：'+e,'bad')}}
const NAV_GROUPS=[
 {title:'总览', ids:['dashboard','logs']},
 {title:'内容管理', ids:['videos','sources']},
];
const NAV_SYSTEM=[['queue','任务队列'],['qr','扫码登录'],['database','数据库管理'],['settings','设置']];
function navIco(id){const p=PAGES.find(x=>x.id===id);return p?p.ico:''}
function navItem(id,name){const p=PAGES.find(x=>x.id===id);const svg=ICONS[id]?ICONS[id].replace('<svg ','<svg'+ICON_SV+' '):(p?p.ico:'');return '<div class="nav-item '+(id===current?'active':'')+'" onclick="go(\\''+id+'\\')"><span class="ico">'+svg+'</span><span>'+esc(name||(p?p.name:id))+'</span></div>'}
function renderNav(){
 const nav=document.getElementById('nav');
 let html='';
 for(const g of NAV_GROUPS){
   html+='<div class="nav-group"><div class="nav-sec">'+g.title+'</div>'+g.ids.map(id=>navItem(id)).join('')+'</div>';
 }
 html+='<div class="nav-bottom">'+NAV_SYSTEM.map(([id,n])=>navItem(id,n)).join('')+'</div>';
 nav.innerHTML=html;
 const tabs=['dashboard','videos','sources','queue','settings'];
 document.getElementById('tabbar').innerHTML=tabs.map(id=>{const p=PAGES.find(x=>x.id===id);return '<div class="tab '+(id===current?'active':'')+'" onclick="go(\\''+id+'\\')"><span class="ico">'+(p?p.ico:'')+'</span>'+esc(p?p.name:id)+'</div>'}).join('');
}
function go(id){current=id;renderNav();renderPage();try{window.scrollTo({top:0,behavior:'smooth'})}catch(e){}const sb=document.getElementById('sidebar');if(sb&&sb.classList.contains('open'))toggleSidebar()}
function toggleSidebar(){const sb=document.getElementById('sidebar');const mk=document.getElementById('sidebarMask');if(!sb)return;sb.classList.toggle('open');if(mk)mk.classList.toggle('show')}
function logout(){TOKEN='';localStorage.removeItem('bscf_token');loggedIn=false;showLogin('已退出登录')}
function pageGroup(id){const g=NAV_GROUPS.find(x=>x.ids.includes(id));if(g)return g.title;if(id==='add-source')return '内容管理';if(NAV_SYSTEM.some(x=>x[0]===id))return '系统';return '其他'}
function renderPage(){if(!loggedIn){showLogin();return}const p=PAGES.find(x=>x.id===current);document.getElementById('pages').innerHTML='<div class="crumb muted">首页 / '+pageGroup(current)+' / '+p.name+'</div><div class="page-head"><h1>'+pageTitle(p)+'</h1><p>'+pageDesc(p)+'</p></div>'+p.render();if(current==='sources'||current==='add-source')setTimeout(updateSrcHint,0);applyLang()}
function syncInfoHtml(){const run=JOBS.find(j=>j.status==='running'||j.status==='pending');let lastTs=Number(ST.last_sync_at||0);if(!isFinite(lastTs)||lastTs>2e12)lastTs=Number(lastTs)/1000;const iv=Number(ST.interval||1200);let nextTxt='-';if(lastTs>0){const n=lastTs+iv;nextTxt=n*1000<=Date.now()?'已到期（等待Actions运行）':new Date(n*1000).toLocaleString()}const lastJob=JOBS[0];return '<div style="margin-top:12px;font-size:13px;line-height:1.9"><div><span class="muted">当前任务：</span>'+(run?('#'+run.id+' '+esc(run.status)):'无')+'</div><div><span class="muted">上次同步：</span>'+(lastJob?esc(lastJob.started_at||'-'):'-')+'</div><div><span class="muted">下次同步：</span>'+esc(nextTxt)+'（interval='+iv+'s）</div><div><span class="muted">进度：</span>'+esc(run?((run.progress_text||'')+(Number(run.progress_total||0)>0?' ('+(run.progress_current||0)+'/'+run.progress_total+')':'')):'-')+'</div></div>'}
function renderSync(){const last=JOBS[0];return '<div class="card"><h2>🚀 立即同步</h2><p class="muted">排队后由 GitHub Actions 执行：每小时检查一次，按设置里的 interval（默认 6 小时）判断是否同步；手动排队立即生效。</p><button onclick="triggerSync()">立即同步</button> <span id="syncMsg" class="muted"></span></div>'+
'<div class="card"><h2>📊 概览</h2><div class="stat"><div class="box"><b>'+(DBSTATS.sources||0)+'</b><span>视频源</span></div><div class="box"><b>'+(DBSTATS.videos||0)+'</b><span>视频记录</span></div><div class="box"><b>'+(DBSTATS.files||0)+'</b><span>云盘文件</span></div><div class="box"><b>'+(last?esc(last.status):'-')+'</b><span>最近状态</span></div></div>'+syncInfoHtml()+'</div>'+
'<div class="card"><h2>📋 最近任务</h2>'+(JOBS.length?'<table><tr><th>时间</th><th>状态</th><th>触发</th></tr>'+JOBS.slice(0,8).map(j=>'<tr><td>'+esc(j.started_at)+'</td><td><span class="badge '+(j.status==='success'?'ok':j.status==='failed'?'bad':'')+'">'+esc(j.status)+'</span></td><td>'+esc(j.trigger)+'</td></tr>').join('')+'</table>':'<p class="muted">暂无</p>')+'</div>'}
function renderAddSource(){return '<div class="card"><h2>➕ 添加视频源</h2><div class="hint">填写 ID/链接 即可，名称留空会自动从B站获取；云盘目录留空按平台自动分。</div><div class="row"><select id="sType" onchange="updateSrcHint()"><option value="submission">B站-UP主投稿</option><option value="favorite">B站-收藏夹</option><option value="watch_later">B站-稍后再看</option><option value="collection">B站-合集</option><option value="bangumi">B站-番剧</option><option value="youtube">YouTube</option><option value="douyin">抖音</option><option value="tiktok">TikTok</option><option value="manga">B站漫画</option><option value="pugv">B站课程</option></select><input id="sId" placeholder="源ID/链接" oninput="updateSrcHint()"><input id="sName" placeholder="源名称（留空自动获取）"></div><div class="hint" id="srcHint"></div><div class="row"><input id="sCloudDir" placeholder="云盘目录（可选）"><div class="act"><button class="ghost" onclick="resolveNameBtn()">获取名称</button></div><div class="act"><button onclick="addSource()">添加</button></div></div></div>'+
'<div class="card"><h2>🔍 搜索添加</h2><div class="row"><select id="srcSearchType"><option value="user">UP主</option><option value="favorite">收藏夹</option><option value="collection">合集</option><option value="bangumi">番剧</option></select><input id="srcSearchQ" placeholder="输入关键词搜索" onkeydown="if(event.key===\\'Enter\\')doSourceSearch()"><div class="act"><button onclick="doSourceSearch()">搜索</button></div></div><div id="srcSearchResults"></div></div>'+
'<div class="card"><h2>📦 批量添加</h2><p class="muted">每行一个：type,源ID/链接,名称(可空)。例如：submission,2, 或 favorite,123456</p><textarea id="bulkSrc" placeholder="submission,2\\nfavorite,123456,我的收藏夹"></textarea><div style="margin-top:10px"><button onclick="bulkAddSources()">批量添加</button></div></div>'}
function srcBadges(s){const b=[];const add=(t,c)=>b.push('<span class="badge '+(c||'')+'">'+esc(t)+'</span>');const ext=['youtube','douyin','tiktok'].includes(s.type);if(s.scan_deleted_videos)add('持续扫描删除','ok');else if(s.scan_deleted_once)add('本轮扫描删除','warn');if(s.keyword_filters){let n=0;try{const a=JSON.parse(s.keyword_filters);n=Array.isArray(a)?a.length:String(s.keyword_filters).split(',').filter(x=>x.trim()).length}catch(e){n=1}if(n)add('关键词过滤 '+n,'info')}if(s.audio_only){add('仅音频','warn');if(s.audio_only_m4a_only)add('仅M4A','warn')}if(s.flat_folder)add('平铺目录','info');if((s.type==='douyin'||s.type==='tiktok')&&!s.generate_image_post_video)add('图文不生成视频','info');if(s.split_chapters_after_download)add('分章下载','ok');if(s.filter_option)add('自定义码率','info');if(!ext&&!s.download_charge_videos)add('充电视频下载已禁用','pink');if(s.use_dynamic_api)add('动态API已启用','info');if(s.collection_aggregate_enabled)add('合集聚合','info');if(s.download_all_seasons)add('下载全部季度','info');if(s.download_danmaku===0)add(s.type==='youtube'?'直播聊天下载已禁用':'弹幕下载已禁用');if(s.download_subtitle===0)add('字幕下载已禁用');else if(!ext&&s.download_ai_subtitle===0)add('AI 字幕已禁用');else add((ext?'字幕 ':'AI 字幕 ')+(s.ai_subtitle_language||'zh-CN'),'info');if(s.ai_rename)add('AI重命名已启用'+(s.ai_rename_video_prompt||s.ai_rename_audio_prompt?'（自定义提示词）':''),'info');if(s.selected_seasons){try{const a=JSON.parse(s.selected_seasons);if(Array.isArray(a)&&a.length)add('已选季度 '+a.length,'info')}catch(e){}}if(s.selected_videos){try{const a=JSON.parse(s.selected_videos);if(Array.isArray(a)&&a.length)add('已选投稿 '+a.length,'info')}catch(e){}}return b.join('')}
function renderSources(){return '<div class="card"><div class="vhead"><h2 style="margin:0">📺 视频源列表</h2><span class="grow"></span><span class="badge info">每轮扫描数量: '+(ST.submission_scan_batch_size||0)+'</span><span class="badge info">自适应扫描: '+(ST.submission_adaptive_scan?'开':'关')+'（最大 '+(ST.submission_adaptive_max_hours||24)+'h）</span><button onclick="go(\\'add-source\\')">➕ 添加视频源</button></div>'+(SOURCES.length?'<table style="margin-top:12px"><tr><th>平台/类型</th><th>名称</th><th>云盘目录</th><th>状态</th><th>操作</th></tr>'+SOURCES.map(s=>'<tr><td>'+esc(s.type)+'</td><td><div style="display:flex;align-items:center;gap:8px">'+(s.cover?'<img src="/api/cover?url='+encodeURIComponent(s.cover)+'" alt="" style="width:40px;height:40px;border-radius:6px;object-fit:cover;flex-shrink:0" loading="lazy">':'')+'<div>'+esc(s.name)+'<div class="srcbadges">'+srcBadges(s)+'</div></div></div></td><td class="muted">'+esc(s.cloud_dir||(platformName(s.type)+' / '+s.name))+'</td><td>'+(s.enabled?'<span class="badge ok">启用</span>':'<span class="badge">停用</span>')+'</td><td><button class="ghost" onclick="editSource('+s.id+')">编辑</button> <button class="danger" onclick="delSource('+s.id+')">删</button></td></tr>').join('')+'</table>':'<p class="muted" style="margin-top:12px">还没有视频源</p>')+'</div><div id="editBox"></div>'}
function platformName(t){return ['submission','favorite','watch_later','collection','bangumi'].includes(t)?'B站':t==='youtube'?'YouTube':t==='douyin'?'抖音':t==='tiktok'?'TikTok':t==='manga'?'B站漫画':t==='pugv'?'B站课程':t}
function renderSettings(){const g=SETGROUPS.find(x=>x.id===setGroup)||SETGROUPS[0];const q=String(SETQ||'').trim().toLowerCase();const fields=g.fields.filter(f=>!q||String(f[0]).toLowerCase().includes(q)||String(f[1]).toLowerCase().includes(q));return '<div class="setlayout" style="display:flex;gap:16px"><div class="setnav" style="width:150px;flex-shrink:0">'+SETGROUPS.map(x=>'<div class="nav-item '+(x.id===setGroup?'active':'')+'" onclick="setGroup=\\''+x.id+'\\';SETQ=\\'\\';renderPage()"><span class="ico">'+x.ico+'</span>'+groupName(x)+'</div>').join('')+'</div>'+
'<div style="flex:1;min-width:0"><div class="card"><h2>'+g.ico+' '+groupName(g)+'</h2><div style="display:flex;gap:8px;align-items:center"><input id="setSearch" placeholder="搜索当前分组设置项…" value="'+esc(SETQ||'')+'" oninput="filterSettings(this.value)">'+(SETQ?'<button class="ghost" style="flex:0 0 auto" onclick="SETQ=\\'\\';renderPage()">清空清空</button>':'')+'</div>'+(fields.length?fields.map(f=>fieldHtml(f[0],f[1],f[2],f[3])).join(''):(q?'<p class="muted" style="margin-top:12px">无匹配设置项</p>':''))+(g.fields.length?'<button style="margin-top:16px" onclick="saveGroup()">'+tr('保存')+groupName(g)+'</button>':'')+(g.id==='ai_rename'?'<div style="display:flex;gap:8px;margin-top:12px"><button class="ghost" onclick="openAiPromptDialog()">AI 提示词</button><button class="ghost" onclick="openAiHistoryDialog()">命名历史</button></div>':'')+(g.id==='database'?'<div style="margin-top:16px">'+renderDatabase()+'</div>':'')+'</div></div></div>'}
function filterSettings(v){SETQ=v;const pos=(document.getElementById('setSearch')||{}).selectionStart||0;renderPage();const el=document.getElementById('setSearch');if(el){el.focus();try{el.setSelectionRange(pos,pos)}catch(e){}}}
function openFilterOptionDialog(sourceId){const s=SOURCES.find(x=>x.id===sourceId)||{};let fo={};try{const raw=s.filter_option;fo=raw?JSON.parse(raw):{}}catch(e){}const mk=(id,label,opts,cur)=>'<label>'+label+'</label><select id="'+id+'"><option value="">继承全局</option>'+opts.map(o=>'<option value="'+o+'"'+(String(cur||'')===o?' selected':'')+'>'+o+'</option>').join('')+'</select>';const body='<div class="row"><div>'+mk('fo_max','视频最高质量',['8k','4k','1080p','720p','480p','360p'],fo.max_quality)+'</div><div>'+mk('fo_min','视频最低质量',['360p','480p','720p','1080p','4k'],fo.min_quality)+'</div></div><div class="row"><div>'+mk('fo_amax','音频最高质量',['hires','320k','192k','128k','64k'],fo.audio_max_quality)+'</div><div>'+mk('fo_amin','音频最低质量',['64k','128k','192k','320k'],fo.audio_min_quality)+'</div></div>'+mk('fo_codecs','编码优先级',['avc_hev_av1','av1_hev_avc','hev_avc_av1','avc_only'],fo.codecs)+'<label class="row" style="margin:10px 0"><input type="checkbox" id="fo_nohdr" style="width:auto" '+(fo.no_hdr?'checked':'')+'> 禁用HDR</label><label class="row" style="margin:10px 0"><input type="checkbox" id="fo_nodolby" style="width:auto" '+(fo.no_dolby?'checked':'')+'> 禁用杜比</label><label class="row" style="margin:10px 0"><input type="checkbox" id="fo_nohires" style="width:auto" '+(fo.no_hires?'checked':'')+'> 禁用Hi-Res</label>';openModal({title:'源级流过滤 filter_option',bodyHtml:body,actions:[{label:'取消'},{label:'保存',onclick:()=>{const obj={};const g=id=>{const el=document.getElementById(id);return el?el.value:''};if(g('fo_max'))obj.max_quality=g('fo_max');if(g('fo_min'))obj.min_quality=g('fo_min');if(g('fo_amax'))obj.audio_max_quality=g('fo_amax');if(g('fo_amin'))obj.audio_min_quality=g('fo_amin');if(g('fo_codecs'))obj.codecs=g('fo_codecs');if(document.getElementById('fo_nohdr')&&document.getElementById('fo_nohdr').checked)obj.no_hdr=true;if(document.getElementById('fo_nodolby')&&document.getElementById('fo_nodolby').checked)obj.no_dolby=true;if(document.getElementById('fo_nohires')&&document.getElementById('fo_nohires').checked)obj.no_hires=true;const el=document.getElementById('e_filter_option');if(el)el.value=Object.keys(obj).length?JSON.stringify(obj):'';toast('已写入 filter_option，点击保存源生效')}}]})}
async function loadSpaceVideos(mid){const box=document.getElementById('sv_list');if(box)box.innerHTML='<p class="muted">加载中…</p>';const q=(document.getElementById('sv_q')&&document.getElementById('sv_q').value||'').trim();try{const d=await apiFull('/api/bili/space?mid='+encodeURIComponent(mid)+'&q='+encodeURIComponent(q));if(!d.success)throw new Error(d.error||'加载失败');const list=d.data||[];const sel=window.__sv_selected||new Set();if(box)box.innerHTML=list.length?'<table><tr><th></th><th>标题</th><th>BVID</th></tr>'+list.map(v=>'<tr><td><input type="checkbox" class="svcheck" value="'+esc(v.bvid)+'" '+(sel.has(v.bvid)?'checked':'')+' onchange="if(this.checked)window.__sv_selected.add(this.value);else window.__sv_selected.delete(this.value)"></td><td>'+esc(v.title)+'</td><td class="muted">'+esc(v.bvid)+'</td></tr>').join('')+'</table>':'<p class="muted">无视频/无结果</p>'}catch(e){if(box)box.innerHTML='<p class="muted">加载失败：'+esc(String(e))+'</p>'}}
async function loadSeasons(srcId,ssid){const box=document.getElementById('sg_list');if(box)box.innerHTML='<p class="muted">加载中…</p>';try{const d=await apiFull('/api/bili/seasons?ssid='+encodeURIComponent(ssid));if(!d.success)throw new Error(d.error||'加载失败');const list=d.data||[];const sel=window.__sg_selected||new Set();if(box)box.innerHTML=list.length?'<table><tr><th></th><th>季度</th><th>ID</th></tr>'+list.map(x=>'<tr><td><input type="checkbox" class="sgcheck" value="'+esc(x.ssid)+'" '+(sel.has(x.ssid)?'checked':'')+' onchange="if(this.checked)window.__sg_selected.add(this.value);else window.__sg_selected.delete(this.value)"></td><td>'+esc(x.title||'-')+'</td><td class="muted">'+esc(x.ssid)+'</td></tr>').join('')+'</table>':'<p class="muted">无季度数据</p>'}catch(e){if(box)box.innerHTML='<p class="muted">加载失败：'+esc(String(e))+'</p>'}}
function openSeasonsDialog(sourceId){const s=SOURCES.find(x=>x.id===sourceId)||{};const getSs=(v)=>{const a=String(v||'');const m=/(ss)?\\s*(\\d+)/i.exec(a);return m?('ss'+m[2]):''};let ssid=getSs(s.source_id);if(!ssid){const inp=document.getElementById('e_source_id');if(inp)ssid=getSs(inp.value)}if(!ssid){toast('请先填写番剧 ss 号或链接','bad');return}let sel=[];try{sel=JSON.parse(s.selected_seasons||'[]');if(!Array.isArray(sel))sel=[]}catch(e){}sel=sel.map(x=>{const m=String(x).match(/\\d+/);return m?('ss'+m[0]):String(x)});window.__sg_selected=new Set(sel);openModal({title:'选择番剧季度（'+ssid+'）',bodyHtml:'<p class="muted" style="margin-top:0">勾选要下载的季度；不勾选时默认只下载当前季度（除非启用“下载全部季度”）</p><div id="sg_list" style="margin-top:8px;max-height:320px;overflow:auto"><p class="muted">加载中…</p></div>',actions:[{label:'取消'},{label:'保存选择',onclick:()=>{const chosen=Array.from(document.querySelectorAll('#sg_list input.sgcheck:checked')).map(c=>c.value);const el=document.getElementById('e_selected_seasons');if(el)el.value=chosen.length?JSON.stringify(chosen):'';toast('已选择 '+chosen.length+' 个季度，点击保存源生效')}}],onMounted:()=>loadSeasons(sourceId,ssid)})}
function openSelectedVideosDialog(sourceId){const s=SOURCES.find(x=>x.id===sourceId)||{};const getMid=(v)=>{const a=String(v||'');return (/space\\.bilibili\\.com\\/(\\d+)/.exec(a)||[])[1]||(/^(\\d+)$/.exec(a)||[])[1]||''};let mid=getMid(s.source_id);if(!mid){const inp=document.getElementById('e_source_id');if(inp)mid=getMid(inp.value)}if(!mid){toast('请先填写 UP主 mid 或空间链接','bad');return}let selected=[];try{selected=JSON.parse(s.selected_videos||'[]');if(!Array.isArray(selected))selected=[]}catch(e){}window.__sv_selected=new Set(selected);openModal({title:'选择投稿视频（UP '+mid+'）',bodyHtml:'<div class="row"><input id="sv_q" placeholder="搜索投稿关键词"><div class="act"><button onclick="loadSpaceVideos(\\''+mid+'\\')">搜索</button></div></div><div id="sv_list" style="margin-top:12px;max-height:320px;overflow:auto"><p class="muted">加载中…</p></div>',actions:[{label:'取消'},{label:'保存选择',onclick:()=>{const sel=Array.from(document.querySelectorAll('#sv_list input.svcheck:checked')).map(c=>c.value);const el=document.getElementById('e_selected_videos');if(el)el.value=JSON.stringify(sel);toast('已选择 '+sel.length+' 个视频，点击保存源生效')}}],onMounted:()=>loadSpaceVideos(mid)})}

const SETTING_GLOSSARY={skip_bangumi_preview:'番剧预告',webhook_format:'推送通知',notification_timeout:'推送通知',notification_retry_count:'推送通知',youtube_proxy:'网络代理',paused_scan_platforms:'暂停扫描',collection_folder_mode:'合集文件夹模式',collection_use_season_structure:'分季结构',multi_page_use_season_structure:'分季结构',bangumi_use_season_structure:'分季结构',submission_scan_batch_size:'每轮扫描数量',submission_adaptive_scan:'自适应扫描频率',submission_adaptive_max_hours:'自适应扫描频率',nfo_enabled:'NFO',nfo_time_type:'NFO',nfo_include_genre:'NFO',nfo_include_bilibili_info:'NFO',nfo_include_actor_info:'NFO',nfo_default_country:'NFO',nfo_default_studio:'NFO',nfo_default_tvshow_status:'NFO',nfo_empty_upper_strategy:'NFO',nfo_empty_upper_placeholder:'NFO',nfo_empty_upper_default_name:'元数据',concurrent_sources:'并发源',concurrent_video:'并发视频',concurrent_page:'并发分页',enable_incremental_fetch:'增量获取',video_max_quality:'视频质量',codec_priority:'编码优先级',no_hdr:'HDR',parallel_download_use_aria2:'Aria2',ai_rename_enabled:'AI 重命名',notify_channel:'推送通知',network_proxy:'网络代理',danmaku_update_enabled:'弹幕刷新',large_source_download_threshold:'大源',mobile139_auth:'扫码登录'};
function fieldHtml(key,label,type,def){const v=ST[key]??def??'';const lbl=curLang()==='en'?key.replace(/_/g,' '):label;const gk=SETTING_GLOSSARY[key];const ga=gk?' data-glossary-term="'+esc(gk)+'"':'';
if(type==='bool')return '<label'+ga+' class="row" style="margin:10px 0"><input type="checkbox" id="f_'+key+'" '+(v?'checked':'')+' style="width:auto"> '+esc(lbl)+'</label>';
if(type.startsWith('select'))return '<label'+ga+'>'+esc(lbl)+'</label><select id="f_'+key+'">'+type.slice(7).split(',').map(o=>'<option value="'+o+'" '+(v===o?'selected':'')+'>'+o+'</option>').join('')+'</select>';
if(type==='textarea')return '<label'+ga+'>'+esc(lbl)+'</label><textarea id="f_'+key+'" placeholder="'+esc(lbl)+'">'+esc(v)+'</textarea>';
return '<label'+ga+'>'+esc(lbl)+'</label><input id="f_'+key+'" type="'+(type==='password'?'password':type==='number'?'number':'text')+'" value="'+esc(v)+'" placeholder="'+esc(lbl)+'">'}
function renderQr(){return '<div class="card"><h2>☁️ 移动云盘扫码登录</h2><p class="muted">用「中国移动云盘」App 扫码，成功后自动填入 Authorization。</p><div class="qrbox"><div id="qrArea">'+(qrImg?'<img src="'+qrImg+'" alt="二维码">':'')+'</div><p id="qrStatus" class="muted">'+esc(qrMsg)+'</p><button onclick="startQr()">'+(qrImg?'重新生成':'生成二维码')+'</button></div></div>'+
'<div class="card"><h2>📺 B站扫码登录</h2><p class="muted">用「哔哩哔哩」App 扫码，成功后自动填入 SESSDATA / bili_jct / buvid3 / DedeUserID。</p><div class="qrbox"><div id="biliQrArea">'+(biliQrImg?'<img src="'+biliQrImg+'" alt="二维码">':'')+'</div><p class="muted">'+esc(biliQrMsg)+'</p><button onclick="startBiliQr()">'+(biliQrImg?'重新生成':'生成二维码')+'</button></div></div>'}
let qrMsg='';
function jobSummary(j){try{const s=typeof j.summary==='string'?JSON.parse(j.summary||'{}'):(j.summary||{});const parts=[];if(s.uploaded)parts.push('上传'+s.uploaded);if(s.deleted)parts.push('删除'+s.deleted);if(s.failed)parts.push('失败'+s.failed);if(s.videos&&s.videos.length)parts.push(s.videos.join('、'));return parts.join(' · ')||'-'}catch(e){return '-'}}
async function cancelJob(id){try{const d=await api('/api/jobs/'+id+'/cancel',{method:'POST'});toast(d.message||'完成',d.success===false?'bad':'');loadAll()}catch(e){toast('取消失败：'+e,'bad')}}
async function showJobLogs(id){const box=document.getElementById('jobLogBox');if(!box)return;box.innerHTML='<div class="card"><p class="muted">日志加载中…</p></div>';try{const logs=await api('/api/logs?job_id='+id+'&limit=300');const arr=Array.isArray(logs)?logs:[];box.innerHTML='<div class="card"><h2>📄 任务 #'+id+' 日志（'+arr.length+'）</h2>'+(arr.length?'<div style="max-height:420px;overflow:auto;font-family:monospace;font-size:12px;line-height:1.7">'+arr.map(l=>'<div><span class="muted">'+esc(l.created_at||'')+'</span> '+(l.level&&l.level!=='info'?'<span class="badge '+(l.level==='error'?'bad':'')+'">'+esc(l.level)+'</span> ':'')+esc(l.message)+'</div>').join('')+'</div>':'<p class="muted">该任务暂无日志</p>')+'</div>'}catch(e){box.innerHTML='<div class="card"><p class="muted">日志加载失败：'+esc(String(e))+'</p></div>'}}
function jobProgressHtml(){const run=JOBS.find(j=>j.status==='running'||j.status==='pending')||JOBS[0];if(!run)return '';const cur=Number(run.progress_current||0),tot=Number(run.progress_total||0);const pct=tot>0?Math.max(0,Math.min(100,Math.round(cur*100/tot))):0;return '<div class="card"><h2>⏳ 任务进度</h2><div><span class="badge '+(run.status==='success'?'ok':run.status==='failed'?'bad':'')+'">'+esc(run.status)+'</span> <span>'+esc(run.progress_text||'')+'</span>'+(tot>0?' <span class="muted">'+cur+' / '+tot+'</span>':'')+'</div>'+(tot>0?'<div style="height:8px;background:var(--secondary);border-radius:4px;overflow:hidden;margin-top:8px"><div style="height:100%;width:'+pct+'%;background:var(--primary)"></div></div>':'')+'</div>'}
function renderStatus(){return jobProgressHtml()+'<div class="card"><h2>📋 任务记录</h2>'+(JOBS.length?'<table><tr><th>ID</th><th>状态</th><th>触发</th><th>开始</th><th>结束</th><th>结果</th><th></th></tr>'+JOBS.map(j=>'<tr><td>'+j.id+'</td><td><span class="badge '+(j.status==='success'?'ok':j.status==='failed'?'bad':'')+'">'+esc(j.status)+'</span></td><td>'+esc(j.trigger)+'</td><td>'+esc(j.started_at||'-')+'</td><td>'+esc(j.finished_at||'-')+'</td><td class="muted">'+esc(jobSummary(j))+'</td><td><button class="ghost" onclick="showJobLogs('+j.id+')">日志</button></td></tr>').join('')+'</table>':'<p class="muted">暂无</p>')+'</div>'+
'<div id="jobLogBox"></div>'+
'<div class="card"><h2>🗑️ 待删除视频队列（'+((QUEUES.deletions||[]).length)+'）</h2>'+((QUEUES.deletions||[]).length?'<table><tr><th>标题</th><th>视频ID</th><th>加入时间</th></tr>'+QUEUES.deletions.map(q=>'<tr><td>'+esc(q.title||'-')+'</td><td class="muted">'+esc(q.video_key||'')+'</td><td class="muted">'+esc(q.created_at||'')+'</td></tr>').join('')+'</table>':'<p class="muted">暂无</p>')+'</div>'+
'<div class="card"><h2>💬 待刷新弹幕队列（'+((QUEUES.danmaku||[]).length)+'）</h2>'+((QUEUES.danmaku||[]).length?'<table><tr><th>标题</th><th>BVID</th><th>加入时间</th></tr>'+QUEUES.danmaku.map(q=>'<tr><td>'+esc(q.title||'-')+'</td><td class="muted">'+esc(q.bvid||'')+'</td><td class="muted">'+esc(q.created_at||'')+'</td></tr>').join('')+'</table>':'<p class="muted">暂无</p>')+'</div>'+
'<div class="card"><h2>♻️ 待迁移源目录（'+((QUEUES.source_moves||[]).length)+'）</h2>'+((QUEUES.source_moves||[]).length?'<table><tr><th>源名</th><th>旧目录</th><th>新目录</th></tr>'+QUEUES.source_moves.map(q=>'<tr><td>'+esc(q.name||'-')+'</td><td class="muted">'+esc(q.old_rel_dir||'')+'</td><td class="muted">'+esc(q.new_rel_dir||'')+'</td></tr>').join('')+'</table>':'<p class="muted">暂无</p>')+'</div>'+'<div class="card"><h2>📥 下载任务（最近 '+(Math.min(100,(QUEUES.download_tasks||[]).length))+'）</h2>'+((QUEUES.download_tasks||[]).length?'<table><tr><th>源</th><th>标题</th><th>视频ID</th><th>状态</th><th>时间</th></tr>'+QUEUES.download_tasks.slice(0,50).map(t=>'<tr><td>'+esc(t.source_name||'-')+'</td><td>'+esc(t.title||'-')+'</td><td class="muted">'+esc(t.bvid||'')+'</td><td>'+(t.status==='failed'?'<span class="badge bad">失败</span>':t.status==='cancelled'?'<span class="badge warn">已取消</span>':t.status==='pending'?'<span class="badge">等待</span>':t.status==='running'?'<span class="badge info">进行中</span>':'<span class="badge ok">成功</span>')+((t.status==='pending'||t.status==='running')?' <button class="ghost" onclick="cancelDownloadTask('+t.id+')">取消</button>':'')+((t.error)?' <span class="muted">'+esc(t.error)+'</span>':'')+'</td><td class="muted">'+esc(t.created_at||t.updated_at||'')+'</td></tr>').join('')+'</table>':'<p class="muted">暂无</p>')+'</div>'+'<div class="card"><h2>🗂️ 待删除视频源队列（'+((QUEUES.source_deletions||[]).length)+'）</h2>'+((QUEUES.source_deletions||[]).length?'<table><tr><th>源名称</th><th>云盘目录</th><th>加入时间</th></tr>'+QUEUES.source_deletions.map(q=>'<tr><td>'+esc(q.name||'-')+'</td><td class="muted">'+esc(q.rel_dir||'')+'</td><td class="muted">'+esc(q.created_at||'')+'</td></tr>').join('')+'</table>':'<p class="muted">暂无</p>')+'</div>'+'<div class="card"><h2>🕒 弹幕定期刷新计划（'+((QUEUES.refresh||[]).length)+'）</h2>'+((QUEUES.refresh||[]).length?'<table><tr><th>标题</th><th>视频ID</th><th>最近更新</th></tr>'+QUEUES.refresh.map(q=>'<tr><td>'+esc(q.title||'-')+'</td><td class="muted">'+esc(q.bvid||q.item_key||'')+'</td><td class="muted">'+esc(q.updated_at||q.last_update||'')+'</td></tr>').join('')+'</table>':'<p class="muted">暂无</p>')+'</div>'+'<div class="card"><h2>☁️ 云盘文件（最近100）</h2>'+(FILES.length?'<table><tr><th>文件名</th><th>云盘目录</th><th>大小</th></tr>'+FILES.map(f=>'<tr><td>'+esc(f.file_name)+'</td><td>'+esc(f.remote_path)+'</td><td>'+(f.size?Math.round(f.size/1024/1024)+'MB':'-')+'</td></tr>').join('')+'</table>':'<p class="muted">暂无</p>')+'</div>'}
function renderVideos(){return '<div class="card"><div class="vhead"><h2 style="margin:0">🎞️ 已同步视频（'+VIDEOTOTAL+'）</h2><span class="grow"></span><span class="muted" id="vselInfo">已选 0</span><button class="ghost" onclick="batchResetVideos()">重置</button><button class="ghost" onclick="batchRefreshDanmaku()">刷新弹幕</button><button class="ghost" onclick="batchDeleteVideos()">批量删除</button></div>'+
'<div class="row">'+
'<input id="vq" placeholder="搜索标题" value="'+esc(VIDEOFILTER.q)+'" onkeydown="if(event.key===\\'Enter\\')videoSearch(1)">'+
'<select id="vplat" onchange="videoSearch(1)">'+['all','B站','YouTube','抖音','TikTok'].map(p=>'<option value="'+p+'"'+(VIDEOFILTER.platform===p?' selected':'')+'>'+(p==='all'?'全部平台':p)+'</option>').join('')+'</select>'+
'<select id="vsrc" onchange="videoSearch(1)"><option value="all">全部源</option>'+SOURCES.map(s=>'<option value="'+s.id+'"'+(String(VIDEOFILTER.source)===String(s.id)?' selected':'')+'>'+esc(s.name)+'</option>').join('')+'</select>'+
'<select id="vstatus" onchange="videoSearch(1)">'+['all','synced','deleted','pending','failed'].map(st=>'<option value="'+st+'"'+(VIDEOFILTER.status===st?' selected':'')+'>'+(st==='all'?'全部状态':(st==='deleted'?'已删除':st))+'</option>').join('')+'</select>'+
'<div class="act"><button onclick="videoSearch(1)">搜索</button></div></div>'+
(VIDEOS.length?'<div class="vgrid" style="margin-top:16px">'+VIDEOS.map(v=>'<div class="vcard"><div class="vcover" onclick="openVideo('+v.id+')"><input type="checkbox" class="vcheck" style="position:absolute;margin:8px" onclick="event.stopPropagation();toggleVideoSel('+v.id+',this.checked)">'+(v.cover?'<img src="/api/cover?url='+encodeURIComponent(v.cover)+'" loading="lazy" alt="">':'<span>🎬</span>')+'</div><div class="vmeta"><div class="vtitle" onclick="openVideo('+v.id+')">'+esc(v.title||'-')+'</div><div class="muted">'+esc(v.source_name||'-')+(v.upload_date?' · '+esc(String(v.upload_date)):'')+(v.duration?' · '+Math.round(v.duration/60)+'分钟':'')+'</div><div class="vrow"><span class="badge '+(v.status==='synced'?'ok':'bad')+'">'+esc(v.status)+'</span><button class="ghost" onclick="openVideo('+v.id+')">详情</button><button class="danger" onclick="delVideo('+v.id+')">删视频</button></div></div></div>').join('')+'</div>':'<div class="empty"><span class="ico">🎬</span>'+(VIDEOFILTER.q||VIDEOFILTER.platform!=='all'||VIDEOFILTER.status!=='all'?'没有符合条件的视频，试试调整筛选条件':'还没有同步的视频，添加视频源后运行一次同步即可')+'</div>')+
(VLOADING?'<div class="vgrid" style="margin-top:16px">'+Array.from({length:6},()=>'<div class="vcard"><div class="skeleton" style="aspect-ratio:16/9;border-radius:0"></div><div class="vmeta"><div class="skeleton" style="height:14px;margin-bottom:8px"></div><div class="skeleton" style="height:10px;width:60%"></div></div></div>').join('')+'</div>':'')+
'<div class="pager">'+(VIDEOPAGE>1?'<button class="ghost" onclick="loadVideos('+(VIDEOPAGE-1)+').then(renderPage)">上一页</button>':'')+'<span class="muted">第 '+VIDEOPAGE+' / '+VPAGES+' 页 · 共 '+VIDEOTOTAL+' 条</span>'+(VIDEOPAGE<VPAGES?'<button class="ghost" onclick="loadVideos('+(VIDEOPAGE+1)+').then(renderPage)">下一页</button>':'')+'</div>'+
'</div>'}
function toggleVideoSel(id,on){if(on)VSEL.add(id);else VSEL.delete(id);const el=document.getElementById('vselInfo');if(el)el.textContent='已选 '+VSEL.size}
async function batchResetVideos(){if(!VSEL.size){toast('请先勾选视频');return}if(!(await confirmDialog('重置 '+VSEL.size+' 个视频？将先删除云盘文件，并在下次同步时重新下载上传。')))return;let ok=0;for(const id of Array.from(VSEL)){try{const d=await api('/api/videos/'+id+'/reset',{method:'POST'});if(d&&d.success!==false)ok++}catch(e){}}VSEL.clear();toast('已重置 '+ok+' 个视频，等待下次同步');loadAll()}
async function resetVideo(id){if(!(await confirmDialog('重置该视频？将先删除云盘文件，下次同步重新下载上传。')))return;try{const d=await api('/api/videos/'+id+'/reset',{method:'POST'});toast(d.message||'已重置');current='videos';CURRENTVIDEO=null;renderNav();loadAll()}catch(e){toast('重置失败：'+e,'bad')}}
async function batchRefreshDanmaku(){if(!VSEL.size){toast('请先勾选视频');return}let ok=0,fail=0;for(const id of Array.from(VSEL)){const v=VIDEOS.find(x=>x.id===id);if(!v||!['submission','favorite','watch_later','collection','bangumi'].includes(v.source_type)){fail++;continue}try{const d=await api('/api/videos/'+id+'/danmaku',{method:'POST'});if(d&&d.success!==false)ok++;else fail++}catch(e){fail++}}toast('已加入弹幕刷新队列 '+ok+' 个'+(fail?'，跳过/失败 '+fail:''));VSEL.clear();renderPage()}
async function batchDeleteVideos(){if(!VSEL.size){toast('请先勾选视频');return}if(!(await confirmDialog('批量删除 '+VSEL.size+' 个视频？（下次同步时删除云盘文件）')))return;let ok=0;for(const id of Array.from(VSEL)){try{await api('/api/videos/'+id,{method:'DELETE'});ok++}catch(e){} }VSEL.clear();toast('已加入删除队列 '+ok+' 个');loadAll()}
function renderVideoDetail(){const v=CURRENTVIDEO;if(!v)return '<div class="card"><p class="muted">未选择视频</p></div>';
const raw=String(v.item_key||'');const vid=raw.split(' ').pop()||'';
const isBili=['submission','favorite','watch_later','collection','bangumi'].includes(v.source_type);
let player='';
if(isBili&&/^BV/.test(vid))player='<iframe class="player" src="https://player.bilibili.com/player.html?bvid='+encodeURIComponent(vid)+'&page='+DETAILPAGE+'&autoplay=0" allowfullscreen></iframe>';
else if(v.source_type==='youtube')player='<iframe class="player" src="https://www.youtube.com/embed/'+encodeURIComponent(vid)+'?autoplay=0" allowfullscreen></iframe>';
let orig='';
if(v.source_type==='youtube')orig='https://www.youtube.com/watch?v='+encodeURIComponent(vid);
else if(isBili)orig='https://www.bilibili.com/video/'+encodeURIComponent(vid);
let pagesHtml='';
if(DETAILPAGES.length){
 pagesHtml='<div class="card" style="padding:16px 20px"><h2 style="margin-bottom:10px">📑 分P（'+DETAILPAGES.length+'）</h2><div style="max-height:240px;overflow:auto"><table><tr><th>P</th><th>标题</th><th>时长</th></tr>'+DETAILPAGES.map(p=>'<tr style="cursor:pointer'+(p.page===DETAILPAGE?';background:var(--accent)':'')+'" onclick="selectPage('+p.page+')"><td>'+p.page+'</td><td>'+esc(p.part||'-')+'</td><td>'+(p.duration?Math.round(p.duration/60)+'分钟':'-')+'</td></tr>').join('')+'</table></div></div>';
}
return '<div class="card"><h2><button class="ghost" onclick="go(\\'videos\\')">← 返回</button> '+esc(v.title||'')+'</h2>'+
(player?'<div class="player-wrap">'+player+'</div>':'')+
pagesHtml+
'<div class="row" style="align-items:stretch">'+(v.cover?'<div style="flex:0 0 220px"><img src="/api/cover?url='+encodeURIComponent(v.cover)+'" style="width:220px;border-radius:8px"></div>':'')+
'<div style="flex:1;min-width:220px"><table><tr><th>来源</th><td>'+esc(v.source_name||'-')+'</td></tr><tr><th>视频ID</th><td>'+esc(vid)+'</td></tr><tr><th>状态</th><td>'+esc(v.status)+'</td></tr><tr><th>发布日期</th><td>'+esc(v.upload_date||'-')+'</td></tr><tr><th>时长</th><td>'+(v.duration?Math.round(v.duration/60)+' 分钟':'-')+'</td></tr><tr><th>同步时间</th><td>'+esc(v.created_at||'-')+'</td></tr></table>'+
'<div style="margin-top:12px;display:flex;gap:8px;flex-wrap:wrap">'+(orig?'<a class="btn-outline" target="_blank" rel="noreferrer" href="'+orig+'">打开原视频</a> ':'')+(isBili?'<button class="ghost" onclick="refreshDanmaku('+v.id+')">刷新弹幕</button> ':'')+'<button class="ghost" onclick="resetVideo('+v.id+')">重置同步</button> <button class="danger" onclick="delVideo('+v.id+')">删除视频</button></div></div></div></div>'}
function renderChangelog(){const items=[
 ['2026-12-19','视频面板升级','封面图、服务端分页、按平台/源/状态筛选；视频详情页（B站/YouTube 内嵌播放、分P切换、刷新弹幕、打开原视频）'],
 ['2026-12-19','数据与任务','synced_items 增加封面/日期/时长；日志关联 job_id；任务队列显示结果摘要并可查看任务日志'],
 ['2026-12-19','设置对齐','145 项设置字段与 bili-sync-up 对齐；18 个设置分组；默认值与脚本 fallback 统一'],
 ['2026-12-19','删除与清理','面板删除视频/删除源会加入删除队列，Actions 运行时删除云盘文件并清理映射；删除记录保留墓碑防止重下'],
 ['2026-12-19','同步能力','并发源/并发视频（枚举+分 worker archive）、增量抓取(--break-on-existing)、139分片上传+代理、AI重命名(含历史风格/DeepSeek Web)、弹幕全样式与定期更新、推送通知(Server酱/企微/Webhook/群晖)、风控延迟/退避/限速、Aria2、大源策略'],
 ['2026-12-19','登录与安全','B站/移动云盘扫码；登录 token；封面代理域名白名单'],
];
return '<div class="card"><h2>📜 更新记录</h2>'+items.map(([d,t,c])=>'<div style="padding:12px 0;border-bottom:1px solid var(--border)"><div style="font-weight:600">'+t+' <span class="muted">'+d+'</span></div><div class="muted" style="font-size:13px;line-height:1.7">'+c+'</div></div>').join('')+'</div>'}
function renderLogs(){return '<div class="card"><div class="vhead"><h2 style="margin:0">📄 同步日志（'+LOGS.length+'）</h2><span class="grow"></span><select id="logLevel" style="width:120px" onchange="filterLogs(this.value)"><option value="">全部级别</option><option value="info">info</option><option value="warn">warn</option><option value="error">error</option></select><button class="ghost" onclick="loadAll()">刷新</button></div><div style="margin-top:12px;max-height:600px;overflow:auto;font-family:monospace;font-size:12px;line-height:1.7">'+LOGS.map(l=>'<div><span class="muted">'+esc(l.created_at||'')+'</span> '+esc(l.message)+'</div>').join('')+'</div>'+(LOGS.length?'':'<p class="muted">暂无日志，跑一次同步后会有</p>')+'</div>'}
function renderDatabase(){const d=DBSTATS||{};return '<div class="card"><h2>🗄️ 数据统计</h2><div class="stat"><div class="box"><b>'+(d.sources||0)+'</b><span>视频源</span></div><div class="box"><b>'+(d.videos||0)+'</b><span>视频记录</span></div><div class="box"><b>'+(d.files||0)+'</b><span>云盘映射</span></div><div class="box"><b>'+(d.jobs||0)+'</b><span>任务记录</span></div><div class="box"><b>'+(d.logs||0)+'</b><span>日志</span></div></div></div>'+
'<div class="card"><h2>🧹 清理</h2><p class="muted">清理只删本项目的记录，不动云盘文件。</p><button class="ghost" onclick="cleanDB(LOG)">清理日志</button> <button class="ghost" onclick="cleanDB(JOB)">清理任务记录</button> <button class="ghost" onclick="cleanDB(QHIST)">清理历史任务</button> <button class="ghost" onclick="cleanDB(AIHIST)">清理AI历史</button> <button class="ghost" onclick="cleanDB(ORPHAN)">清理孤立视频记录</button> <button class="ghost" onclick="cleanDB(VACUUM)">优化数据库</button> <button class="danger" onclick="cleanDB(ALL)">全部清理</button></div>'}
async function searchVideos(){videoQ=document.getElementById('vq').value;platformFilter=document.getElementById('vplat').value;const v=await api('/api/videos?q='+encodeURIComponent(videoQ));VIDEOS=v||[];renderPage()}
async function delVideo(id){if(!(await confirmDialog('删除该视频？会删除云盘文件（下次同步时执行）')))return;const d=await api('/api/videos/'+id,{method:'DELETE'});if(d&&d.message)toast(d.message);if(current==='video'){current='videos';CURRENTVIDEO=null}loadAll()}
async function cleanDB(code){const map={LOG:'logs',JOB:'jobs',QHIST:'queue_history',AIHIST:'ai_history',ORPHAN:'orphan_files',VACUUM:'vacuum',ALL:'all'};const what=map[code];if(!what||!(await confirmDialog('确认清理？此操作不可撤销')))return;const d=await api('/api/db/clean',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({what:what})});toast(d.message||'完成');loadAll()}

async function filterLogs(level){try{LOGS=(await api('/api/logs?limit=300'+(level?'&level='+encodeURIComponent(level):'')))||[];renderPage()}catch(e){toast('日志加载失败：'+e,'bad')}}
async function loadAll(){const [s,j,f,src,l,ds,q]=await Promise.all([api('/api/settings'),api('/api/jobs'),api('/api/cloud-files'),api('/api/sources'),api('/api/logs'),api('/api/db/stats'),api('/api/queues')]);ST=s||{};JOBS=j||[];FILES=f||[];SOURCES=src||[];LOGS=l||[];DBSTATS=ds||{};QUEUES=q||{};applyTheme();await loadVideos(VIDEOPAGE);renderPage()}
async function cancelDownloadTask(id){try{const d=await api('/api/download-tasks/'+id+'/cancel',{method:'POST'});toast(d.message||'已取消',d.success===false?'bad':'');loadAll()}catch(e){toast('取消失败：'+e,'bad')}}
async function triggerSync(){document.getElementById('syncMsg').textContent='触发中...';const d=await api('/api/sync/trigger',{method:'POST'});document.getElementById('syncMsg').textContent=d.message||d.error||'';setTimeout(loadAll,800)}
const SRC_HINTS={submission:'UP主投稿：填 UP主空间链接（space.bilibili.com/12345）或 mid 数字',favorite:'收藏夹：填收藏夹链接（.../favlist?fid=123）或 media_id 数字',watch_later:'稍后再看：无需填 ID，直接添加',collection:'合集：填含 mid 与 sid 的合集链接（space.bilibili.com/xxx/channel/collectiondetail?sid=yyy）',bangumi:'番剧：填 ss 号（如 ss12345）或番剧链接',youtube:'YouTube：填频道/播放列表/视频链接（自动取标题名称）',douyin:'抖音：填主页/视频链接',tiktok:'TikTok：填链接或用户名',manga:'B站漫画：填漫画链接(manga.bilibili.com/detail/mc25969)或 mc号/数字 comic_id',pugv:'B站课程：填课程链接或课程ID'};
function updateSrcHint(){const t=document.getElementById('sType').value;const el=document.getElementById('srcHint');if(el)el.textContent=SRC_HINTS[t]||''}
async function resolveNameBtn(){const type=document.getElementById('sType').value;const sid=document.getElementById('sId').value.trim();if(!sid&&type!=='watch_later'){toast('请先填写源ID/链接','bad');return}try{const d=await api('/api/sources/resolve?type='+encodeURIComponent(type)+'&id='+encodeURIComponent(sid));if(d&&d.name){document.getElementById('sName').value=d.name;updateSrcHint();document.getElementById('srcHint').textContent='已获取名称：'+d.name}else{toast('获取失败：'+(d&&d.error||'未知错误'),'bad')}}catch(e){toast('获取失败：'+e,'bad')}}
function quickPathFor(type,name){const map={submission:'submission_quick_path',favorite:'favorite_quick_path',collection:'collection_quick_path',bangumi:'bangumi_quick_path',youtube:'youtube_quick_path',douyin:'douyin_quick_path',manga:'manga_quick_path',pugv:'pugv_quick_path'};const k=map[type];const tpl=k?(ST[k]||''):'';if(!tpl)return '';return tpl.replace(/\\{\\{name\\}\\}/g,name||'').replace(/\{\{upper_name\}\}/g,'').replace(/\\/+/g,'/').replace(/^\\/+|\\/+$/g,'')}
async function addSource(){const type=document.getElementById('sType').value;const sid=document.getElementById('sId').value.trim();let name=document.getElementById('sName').value.trim();if(!name&&(sid||type==='watch_later')){try{const d=await api('/api/sources/resolve?type='+encodeURIComponent(type)+'&id='+encodeURIComponent(sid));if(d&&d.name)name=d.name}catch(e){}}if(!name&&type==='watch_later')name='稍后再看';if(!name){toast('无法自动获取名称，请手动填写源名称','bad');return}const cd=document.getElementById('sCloudDir').value.trim()||quickPathFor(type,name);const d=await api('/api/sources',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({type:type,name:name,source_id:sid,cloud_dir:cd,enabled:true})});if(d&&d.success===false){toast(d.error||'添加失败','bad');return}toast('已添加：'+name);current='sources';renderNav();loadAll()}
function _searchItemToSource(x,kind){const k=x.kind||kind;if(k==='user')return {type:'submission',sid:String(x.mid||''),name:x.name||''};if(k==='bangumi')return {type:'bangumi',sid:'ss'+(x.ssid||''),name:x.name||''};if(k==='favorite')return {type:'favorite',sid:String(x.id||''),name:x.name||''};if(k==='collection')return {type:'collection',sid:'https://space.bilibili.com/'+(x.mid||'')+'/lists/'+(x.id||'')+'?type='+(x.collType||'season'),name:x.name||''};return null}
function _searchMeta(x,kind){const k=x.kind||kind;if(k==='user')return 'UID '+x.mid+(x.fans!==undefined?' · 粉丝 '+x.fans:'');if(k==='bangumi')return 'ss'+x.ssid+(x.eps?' · '+x.eps+'话':'');if(k==='favorite')return '收藏夹'+(x.up_name?' · '+x.up_name:'')+' · '+(x.count||0)+'个';if(k==='collection')return (x.collType==='series'?'系列':'合集')+(x.up_name?' · '+x.up_name:'')+' · '+(x.count||0)+'个';return ''}
async function _addSourceFromSearch(x,kind){try{const t=_searchItemToSource(x,kind);if(!t)return false;const cd=quickPathFor(t.type,t.name);const d=await api('/api/sources',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({type:t.type,name:t.name,source_id:t.sid,cloud_dir:cd,enabled:true})});if(d&&d.success===false){toast(d.error||'添加失败','bad');return false}return true}catch(e){toast('添加失败：'+e,'bad');return false}}
async function doSourceSearch(){const kind=document.getElementById('srcSearchType').value;const q=(document.getElementById('srcSearchQ').value||'').trim();const box=document.getElementById('srcSearchResults');if(box)box.innerHTML='<p class="muted" style="margin-top:10px">搜索中…</p>';try{let url;if(kind==='favorite')url='/api/bili/favs?q='+encodeURIComponent(q);else if(kind==='collection')url='/api/bili/collections?q='+encodeURIComponent(q);else url='/api/bili/search?type='+encodeURIComponent(kind)+'&q='+encodeURIComponent(q);const d=await apiFull(url);if(!d.success)throw new Error(d.error||'搜索失败');SRC_SEARCH=d.data||[];if(!box)return;box.innerHTML=SRC_SEARCH.length?'<div style="margin-top:12px;display:flex;gap:8px;align-items:center"><button onclick="addSelectedSearchResults()">添加选中</button><label style="margin:0;display:inline-flex;gap:6px;align-items:center"><input type="checkbox" id="srcSelAll" style="width:auto" onchange="toggleAllSearchSel(this.checked)"> 全选</label></div><div class="vgrid" style="margin-top:14px">'+SRC_SEARCH.map((x,i)=>'<div class="vcard"><div class="vcover">'+(x.face||x.cover?'<img src="/api/cover?url='+encodeURIComponent(x.face||x.cover)+'" loading="lazy" alt="">':'<span>'+(kind==='user'?'👤':kind==='bangumi'?'📺':'📁')+'</span>')+'</div><div class="vmeta"><div class="vtitle">'+esc(x.name||'-')+'</div><div class="muted">'+esc(_searchMeta(x,kind))+'</div><div class="vrow"><input type="checkbox" class="scheck" data-i="'+i+'"><button onclick="addSearchedSource('+i+')">添加为源</button></div></div></div>').join('')+'</div>':'<p class="muted">无结果</p>'}catch(e){if(box)box.innerHTML='<p class="muted">搜索失败：'+esc(String(e))+'</p>'}}
function toggleAllSearchSel(on){document.querySelectorAll('#srcSearchResults .scheck').forEach(c=>{c.checked=!!on})}
async function addSearchedSource(i){const x=SRC_SEARCH[i];if(!x)return;const kind=document.getElementById('srcSearchType').value;if(await _addSourceFromSearch(x,kind)){toast('已添加：'+(x.name||''));const box=document.getElementById('srcSearchResults');if(box)box.innerHTML='';current='sources';renderNav();loadAll()}}
async function addSelectedSearchResults(){const checks=Array.from(document.querySelectorAll('#srcSearchResults .scheck:checked'));if(!checks.length){toast('请先勾选搜索结果');return}const kind=document.getElementById('srcSearchType').value;let ok=0,fail=0;for(const c of checks){const x=SRC_SEARCH[Number(c.getAttribute('data-i'))];if(!x)continue;if(await _addSourceFromSearch(x,kind))ok++;else fail++}toast('批量添加完成：成功 '+ok+'，失败 '+fail,fail?'bad':'');if(ok){current='sources';renderNav();loadAll()}}
async function bulkAddSources(){const el=document.getElementById('bulkSrc');const lines=(el?el.value:'').split(/\\n/).map(x=>x.trim()).filter(Boolean);let ok=0,fail=0;for(const line of lines){const parts=line.split(/[,\\t]/).map(x=>x.trim());const type=parts[0];const sid=parts[1]||'';let name=parts[2]||'';if(!type)continue;if(!name&&type!=='watch_later'){try{const d=await apiFull('/api/sources/resolve?type='+encodeURIComponent(type)+'&id='+encodeURIComponent(sid));if(d&&d.name)name=d.name}catch(e){}}if(!name&&type==='watch_later')name='稍后再看';if(!name){fail++;continue}const cd=quickPathFor(type,name);try{const d=await api('/api/sources',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({type:type,name:name,source_id:sid,cloud_dir:cd,enabled:true})});if(d&&d.success===false)fail++;else ok++}catch(e){fail++}}toast('批量添加完成：成功 '+ok+'，失败 '+fail, fail?'bad':'');loadAll()}
async function delSource(id){if(!(await confirmDialog('删除该视频源？关联视频会在下次同步时清理云盘文件。')))return;await fetch('/api/sources/'+id,{method:'DELETE'});loadAll()}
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
cb('download_subtitle','下载字幕')+cb('download_danmaku','下载弹幕')+cb('audio_only','仅音频')+cb('audio_only_m4a_only','仅音频仅M4A')+cb('flat_folder','平铺目录')+cb('season_structure','分季结构')+cb('generate_image_post_video','生成图片帖子视频')+cb('download_ai_subtitle','下载AI字幕')+cb('download_charge_videos','下载充电专享视频')+cb('split_chapters_after_download','下载后按章节切分')+cb('use_dynamic_api','使用动态API获取投稿')+cb('collection_aggregate_enabled','启用合集聚合')+cb('download_all_seasons','下载全部季度')+
'<div class="row">'+tx('ai_subtitle_language','AI字幕语言',s.ai_subtitle_language||'zh-CN')+tx('subtitle_language','字幕语言',s.subtitle_language)+'</div>'+
'<div class="row">'+tx('published_after','发布时间起',s.published_after)+tx('published_before','发布时间止',s.published_before)+'</div>'+
'<h3 style="font-size:14px;color:var(--muted);margin:18px 0 6px">AI 重命名</h3>'+
cb('ai_rename','启用AI重命名')+cb('ai_rename_enable_multi_page','多P视频启用AI重命名')+cb('ai_rename_enable_collection','合集启用AI重命名')+cb('ai_rename_enable_bangumi','番剧启用AI重命名')+cb('ai_rename_rename_parent_dir','AI重命名上级目录')+tx('ai_rename_prompt','命名提示词(通用)',s.ai_rename_prompt)+tx('ai_rename_video_prompt','视频AI提示词',s.ai_rename_video_prompt)+tx('ai_rename_audio_prompt','音频AI提示词',s.ai_rename_audio_prompt)+
'<h3 style="font-size:14px;color:var(--muted);margin:18px 0 6px">凭证 / 参数</h3>'+
'<label>该源专用 Cookie</label><input id="e_cred" type="password" value="'+esc(p.credential||'')+'">'+
tx('ytdlp_args','yt-dlp 额外参数',p.ytdlp_args)+tx('collection_type','合集类型(season/series)',s.collection_type)+tx('cover','封面URL',s.cover)+tx('filter_option','源级filter_option(JSON)',s.filter_option)+'<button class="ghost" style="margin-bottom:8px" onclick="openFilterOptionDialog('+s.id+')">可视化编辑 filter_option</button>'+tx('selected_seasons','选中季度(JSON)',s.selected_seasons)+'<button class="ghost" style="margin-bottom:8px" onclick="openSeasonsDialog('+s.id+')">选择季度</button>'+tx('selected_videos','选中投稿BVID(JSON)',s.selected_videos)+'<button class="ghost" style="margin-bottom:8px" onclick="openSelectedVideosDialog('+s.id+')">选择投稿视频</button>'+
'<div style="margin-top:16px"><button onclick="saveSource('+id+')">保存</button> <button class="ghost" onclick="document.getElementById(\\'editBox\\').innerHTML=\\''+''+'\\'">取消</button></div></div>'}
async function saveSource(id){const s=SOURCES.find(x=>x.id===id);let p={};try{p=JSON.parse(s.property||'{}')}catch{}
p.credential=document.getElementById('e_cred').value;p.ytdlp_args=document.getElementById('e_ytdlp_args').value;
const bools=['enabled','scan_deleted_videos','scan_deleted_once','download_subtitle','download_danmaku','audio_only','audio_only_m4a_only','flat_folder','ai_rename','season_structure','generate_image_post_video','download_ai_subtitle','download_charge_videos','split_chapters_after_download','use_dynamic_api','collection_aggregate_enabled','download_all_seasons','ai_rename_enable_multi_page','ai_rename_enable_collection','ai_rename_enable_bangumi','ai_rename_rename_parent_dir'];
const texts=['name','source_id','cloud_dir','keyword_filters','blacklist_keywords','whitelist_keywords','min_duration','max_duration','ai_rename_prompt','ai_rename_video_prompt','ai_rename_audio_prompt','ai_subtitle_language','subtitle_language','published_after','published_before','collection_type','cover','filter_option','selected_seasons','selected_videos'];
const body={id:id,property:p};
bools.forEach(k=>{const el=document.getElementById('e_'+k);if(el)body[k]=el.checked});
texts.forEach(k=>{const el=document.getElementById('e_'+k);if(el)body[k]=el.value});
await fetch('/api/sources',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});loadAll()}

async function saveGroup(){const g=SETGROUPS.find(x=>x.id===setGroup);const st={};for(const f of g.fields){const el=document.getElementById('f_'+f[0]);if(!el)continue;st[f[0]]=f[2]==='bool'?el.checked:el.value}
await fetch('/api/settings',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(st)});if('theme' in st)localStorage.removeItem('theme_mode');await loadAll();toast('已保存')}
async function startBiliQr(){biliQrMsg='生成中...';biliQrImg='';renderPage();try{const d=await api('/api/bili/qr/start',{method:'POST'});biliQrToken=d.token;biliQrImg='https://api.qrserver.com/v1/create-qr-code/?size=220x220&data='+encodeURIComponent(d.qr_url);biliQrMsg='请用 B站 App 扫码';renderPage();if(biliQrTimer)clearInterval(biliQrTimer);biliQrTimer=setInterval(pollBiliQr,2000)}catch(e){biliQrMsg='生成失败:'+e;renderPage()}}
async function pollBiliQr(){try{const d=await api('/api/bili/qr/poll',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({token:biliQrToken})});biliQrMsg=d.message||'';if(d.status==='success'){clearInterval(biliQrTimer);biliQrTimer=null;biliQrImg='';await loadAll();biliQrMsg='登录成功，B站凭证已保存'}else if(d.status==='expired'||d.status==='failed'){clearInterval(biliQrTimer);biliQrTimer=null}renderPage()}catch{}}
async function startQr(){qrMsg='生成中...';qrImg='';renderPage();try{const d=await api('/api/qr/start',{method:'POST'});qrToken=d.token;qrMsg=d.message||'请用移动云盘 App 扫码';qrImg='https://api.qrserver.com/v1/create-qr-code/?size=220x220&data='+encodeURIComponent(d.qr_url)+'&qrUrl='+encodeURIComponent(d.qr_url);renderPage();if(qrTimer)clearInterval(qrTimer);qrTimer=setInterval(pollQr,2000)}catch(e){qrMsg='生成失败:'+e;renderPage()}}
async function pollQr(){try{const d=await api('/api/qr/poll',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({token:qrToken})});qrMsg=d.message||'';if(d.status==='success'){clearInterval(qrTimer);qrTimer=null;qrImg='';await loadAll();qrMsg='登录成功，凭据已保存'}else if(d.status==='expired'||d.status==='failed'){clearInterval(qrTimer);qrTimer=null}renderPage()}catch{}}
let deferredPrompt=null;
window.addEventListener('beforeinstallprompt',e=>{e.preventDefault();deferredPrompt=e;const b=document.getElementById('installBtn');if(b)b.style.display='inline-flex'});
window.addEventListener('appinstalled',()=>{deferredPrompt=null;const b=document.getElementById('installBtn');if(b)b.style.display='none';toast('已安装应用')});
async function installPwa(){if(!deferredPrompt){toast('当前浏览器未提供安装提示，可在浏览器菜单选择“添加到主屏幕”');return}deferredPrompt.prompt();let r=null;try{r=await deferredPrompt.userChoice}catch(e){}if(r&&r.outcome==='accepted')toast('已添加到主屏幕');deferredPrompt=null;const b=document.getElementById('installBtn');if(b)b.style.display='none'}
if('serviceWorker' in navigator){window.addEventListener('load',()=>{navigator.serviceWorker.register('/sw.js').catch(()=>{})})}
renderNav();(async()=>{if(TOKEN){try{await api('/api/settings');loggedIn=true}catch{loggedIn=false}}if(!loggedIn)showLogin();else loadAll()})();
</script></body></html>`;
