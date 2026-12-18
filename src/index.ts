/**
 * bili-sync-cf Worker 入口
 * 前端：视频源/设置/云盘/状态管理页（bili-sync-up 风格）
 * 后端重活：GitHub Actions 负责下载+上传移动云盘
 */

export interface Env {
  DB: D1Database;
  APP_TITLE: string;
  GH_DISPATCH_TOKEN: string;
  GH_REPO: string;
  SYNC_API_SECRET: string;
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
      try {
        return await handleApi(request, env, path, method);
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

async function handleApi(request: Request, env: Env, path: string, method: string): Promise<Response> {
  const db = env.DB;

  // 视频源列表
  if (path === "/api/sources" && method === "GET") {
    const { results } = await db.prepare("SELECT * FROM sources ORDER BY id").all();
    return json({ success: true, data: results });
  }
  // 添加/更新视频源
  if (path === "/api/sources" && method === "POST") {
    const body = await request.json() as any;
    if (!body.type || !body.name) return json({ success: false, error: "缺少 type/name" }, 400);
    await db.prepare(
      `INSERT INTO sources (type,name,enabled,source_id,path,property,created_at,updated_at)
       VALUES (?,?,?,?,?,?,?,?)
       ON CONFLICT(id) DO UPDATE SET name=excluded.name,enabled=excluded.enabled,
         source_id=excluded.source_id,path=excluded.path,property=excluded.property,updated_at=excluded.updated_at`
    ).bind(
      body.type, body.name, body.enabled ? 1 : 0, body.source_id || "", body.path || "",
      JSON.stringify(body.property || {}), now(), now()
    ).run();
    return json({ success: true });
  }
  // 删除视频源
  if (path.startsWith("/api/sources/") && method === "DELETE") {
    const id = path.split("/")[3];
    await db.prepare("DELETE FROM sources WHERE id=?").bind(id).run();
    return json({ success: true });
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

  // 同步状态 / 记录
  if (path === "/api/jobs" && method === "GET") {
    const { results } = await db.prepare("SELECT * FROM sync_jobs ORDER BY id DESC LIMIT 30").all();
    return json({ success: true, data: results });
  }

  // 触发同步（调 GitHub Actions workflow_dispatch）
  if (path === "/api/sync/trigger" && method === "POST") {
    const resp = await fetch(
      `https://api.github.com/repos/${env.GH_REPO}/actions/workflows/sync.yml/dispatches`,
      {
        method: "POST",
        headers: {
          Authorization: `Bearer ${env.GH_DISPATCH_TOKEN}`,
          Accept: "application/vnd.github+json",
          "Content-Type": "application/json",
          "User-Agent": "bili-sync-cf",
        },
        body: JSON.stringify({ ref: "main" }),
      }
    );
    if (!resp.ok) return json({ success: false, error: `GitHub dispatch ${resp.status}: ${await resp.text()}` }, 500);
    await db.prepare("INSERT INTO sync_jobs(status,trigger,started_at) VALUES('pending','manual',?)").bind(now()).run();
    return json({ success: true, message: "同步任务已触发" });
  }

  // Actions 回写状态（带共享密钥）
  if (path === "/api/sync/report" && method === "POST") {
    const secret = request.headers.get("X-Sync-Secret");
    if (secret !== env.SYNC_API_SECRET) return json({ success: false, error: "unauthorized" }, 401);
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

  return json({ success: false, error: "Not Found" }, 404);
}

// ===== 前端页面（bili-sync-up 风格简化版）=====
const INDEX_HTML = `<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Bili Sync CF</title>
<style>
:root{--bg:#f7f7f8;--card:#fff;--text:#1f2328;--muted:#656d76;--border:#d0d7de;--primary:#0969da;--danger:#cf222e}
@media(prefers-color-scheme:dark){:root{--bg:#0d1117;--card:#161b22;--text:#e6edf3;--muted:#8b949e;--border:#30363d;--primary:#4493f8;--danger:#f85149}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);font:14px -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif}
.wrap{max-width:900px;margin:0 auto;padding:24px}h1{font-size:22px;margin:0 0 4px}.sub{color:var(--muted);margin-bottom:20px}
.card{background:var(--card);border:1px solid var(--border);border-radius:8px;padding:16px;margin-bottom:16px}
.card h2{font-size:16px;margin:0 0 12px}label{display:block;margin:8px 0 4px;color:var(--muted)}
input,select{width:100%;padding:8px;border:1px solid var(--border);border-radius:6px;background:var(--bg);color:var(--text)}
button{padding:8px 16px;border:0;border-radius:6px;background:var(--primary);color:#fff;cursor:pointer;margin-top:8px}
button.danger{background:var(--danger)}table{width:100%;border-collapse:collapse}td,th{padding:8px;border-bottom:1px solid var(--border);text-align:left}
.row{display:flex;gap:8px;align-items:center}.row>*{flex:1}.badge{padding:2px 8px;border-radius:10px;background:var(--primary);color:#fff;font-size:12px}
</style></head><body><div class="wrap">
<h1>☁️ Bili Sync CF</h1><p class="sub">视频源与移动云盘同步 · Worker 管理 + GitHub Actions 执行</p>
<div class="card"><h2>🚀 同步控制</h2><button onclick="trigger()">立即同步</button><span id="syncMsg"></span><div id="jobs"></div></div>
<div class="card"><h2>📺 视频源管理</h2>
<div class="row"><select id="sType"><option value="submission">UP主投稿</option><option value="favorite">收藏夹</option><option value="watch_later">稍后再看</option><option value="collection">合集</option><option value="bangumi">番剧</option><option value="youtube">YouTube</option><option value="douyin">抖音</option><option value="tiktok">TikTok</option></select>
<input id="sName" placeholder="名称"><input id="sId" placeholder="源ID/链接"></div>
<button onclick="addSource()">添加视频源</button><div id="sources"></div></div>
<div class="card"><h2>☁️ 移动云盘设置</h2>
<label>Authorization（base64，扫码登录后填入）</label><input id="auth139" placeholder="pc:手机号:token 的 base64，可带 Basic 前缀">
<label>云盘根目录</label><input id="root139" placeholder="BiliSync（留空则根目录）">
<label class="row" style="margin-top:12px"><input type="checkbox" id="cloudEnabled" style="width:auto"> 启用云盘同步</label>
<button onclick="saveCloud()">保存云盘设置</button></div>
<div class="card"><h2>⚙️ 设置</h2><div id="settings"></div><button onclick="saveSettings()">保存设置</button></div>
</div>
<script>
async function api(p,o){const r=await fetch(p,o);return (await r.json()).data??{}}
async function load(){const s=await api('/api/sources');document.getElementById('sources').innerHTML='<table><tr><th>类型</th><th>名称</th><th>状态</th><th></th></tr>'+s.map(x=>'<tr><td>'+x.type+'</td><td>'+x.name+'</td><td>'+(x.enabled?'启用':'停用')+'</td><td><button class="danger" onclick="delSource('+x.id+')">删</button></td></tr>').join('')+'</table>';
const st=await api('/api/settings');document.getElementById('settings').innerHTML=Object.entries(st).filter(([k])=>!k.startsWith('mobile139_')).map(([k,v])=>'<label>'+k+'</label><input id="set_'+k+'" value=\\''+JSON.stringify(v)+'\\'>').join('');
if(st.mobile139_auth!==undefined)document.getElementById('auth139').value=st.mobile139_auth;
if(st.mobile139_remote_root!==undefined)document.getElementById('root139').value=st.mobile139_remote_root;
if(st.mobile139_enabled!==undefined)document.getElementById('cloudEnabled').checked=!!st.mobile139_enabled;
const j=await api('/api/jobs');document.getElementById('jobs').innerHTML='<p>最近同步: '+(j.length?j[0].status+' '+j[0].started_at:'无')+'</p>';}
async function addSource(){await fetch('/api/sources',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({type:document.getElementById('sType').value,name:document.getElementById('sName').value,source_id:document.getElementById('sId').value,enabled:true})});load();}
async function delSource(id){await fetch('/api/sources/'+id,{method:'DELETE'});load();}
async function trigger(){document.getElementById('syncMsg').textContent='触发中...';const r=await fetch('/api/sync/trigger',{method:'POST'});const d=await r.json();document.getElementById('syncMsg').textContent=d.message||d.error||'';load();}
async function saveSettings(){const st={};document.querySelectorAll('[id^=set_]').forEach(e=>{try{st[e.id.slice(4)]=JSON.parse(e.value)}catch{st[e.id.slice(4)]=e.value}});await fetch('/api/settings',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(st)});alert('已保存');}
async function saveCloud(){const st={mobile139_auth:document.getElementById('auth139').value,mobile139_remote_root:document.getElementById('root139').value,mobile139_enabled:document.getElementById('cloudEnabled').checked};await fetch('/api/settings',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(st)});alert('已保存');}
load();
</script></body></html>`;
