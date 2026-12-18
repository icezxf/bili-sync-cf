/**
 * bili-sync-cf Worker 入口
 * 前端：视频源/设置/云盘/状态管理页（bili-sync-up 风格）
 * 后端重活：GitHub Actions 负责下载+上传移动云盘
 */

export interface Env {
  DB: D1Database;
  APP_TITLE: string;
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

  return json({ success: false, error: "Not Found" }, 404);
}

// ===== 前端页面（bili-sync-up 风格简化版）=====
const INDEX_HTML = `<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<title>Bili Sync CF</title>
<style>
:root{--bg:#f6f8fa;--card:#fff;--text:#1f2328;--muted:#656d76;--border:#d0d7de;--primary:#0969da;--primary-bg:#ddf4ff;--danger:#cf222e;--success:#1a7f37;--shadow:0 1px 3px rgba(0,0,0,.06);--sidebar:#fff}
[data-theme=dark]{--bg:#0d1117;--card:#161b22;--text:#e6edf3;--muted:#8b949e;--border:#30363d;--primary:#4493f8;--primary-bg:#12283f;--danger:#f85149;--success:#3fb950;--shadow:0 1px 3px rgba(0,0,0,.3);--sidebar:#161b22}
*{box-sizing:border-box}html,body{margin:0;padding:0}
body{background:var(--bg);color:var(--text);font:14px -apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif;-webkit-font-smoothing:antialiased}
.app{display:flex;min-height:100vh}
.sidebar{width:220px;flex-shrink:0;background:var(--sidebar);border-right:1px solid var(--border);display:flex;flex-direction:column;position:sticky;top:0;height:100vh}
.brand{padding:20px 18px;font-size:17px;font-weight:700;border-bottom:1px solid var(--border);display:flex;align-items:center;gap:8px}
.brand .cloud{color:var(--primary)}
.nav{flex:1;padding:12px 8px;overflow-y:auto}
.nav-item{display:flex;align-items:center;gap:10px;padding:10px 12px;border-radius:8px;cursor:pointer;color:var(--muted);margin-bottom:2px;user-select:none}
.nav-item:hover{background:var(--bg)}.nav-item.active{background:var(--primary-bg);color:var(--primary);font-weight:600}
.nav-item .ico{font-size:16px;width:20px;text-align:center}
.sidebar-footer{padding:12px;border-top:1px solid var(--border)}
.main{flex:1;min-width:0;padding:24px 28px;max-width:1100px}
.topbar{display:none}
.page-head{margin-bottom:20px}.page-head h1{font-size:22px;margin:0 0 4px}.page-head p{color:var(--muted);margin:0;font-size:13px}
.card{background:var(--card);border:1px solid var(--border);border-radius:12px;padding:18px;margin-bottom:16px;box-shadow:var(--shadow)}
.card h2{font-size:15px;margin:0 0 14px;display:flex;align-items:center;gap:8px}
label{display:block;margin:12px 0 5px;color:var(--muted);font-size:13px}
input,select{width:100%;padding:9px 11px;border:1px solid var(--border);border-radius:8px;background:var(--bg);color:var(--text);font-size:14px;outline:none}
input:focus,select:focus{border-color:var(--primary)}
input[type=checkbox]{width:auto;accent-color:var(--primary)}
button{padding:9px 16px;border:0;border-radius:8px;background:var(--primary);color:#fff;cursor:pointer;font-size:14px;font-weight:500}
button:hover{opacity:.9}button:disabled{opacity:.5;cursor:not-allowed}
button.danger{background:var(--danger)}button.ghost{background:transparent;color:var(--text);border:1px solid var(--border)}
.row{display:flex;gap:10px;align-items:flex-end;flex-wrap:wrap}.row>*{flex:1;min-width:120px}.row .act{flex:0 0 auto}
table{width:100%;border-collapse:collapse;font-size:13px}td,th{padding:10px 8px;border-bottom:1px solid var(--border);text-align:left}
th{color:var(--muted);font-weight:600}tr:last-child td{border-bottom:0}
.badge{display:inline-block;padding:2px 9px;border-radius:12px;font-size:12px;background:var(--primary-bg);color:var(--primary)}
.badge.ok{background:rgba(26,127,55,.12);color:var(--success)}.badge.bad{background:rgba(207,34,46,.12);color:var(--danger)}
.stat{display:flex;gap:16px;flex-wrap:wrap}.stat .box{flex:1;min-width:110px;background:var(--bg);border-radius:10px;padding:14px;text-align:center}
.stat .box b{display:block;font-size:22px;margin-bottom:2px}.stat .box span{color:var(--muted);font-size:12px}
.muted{color:var(--muted);font-size:12px}.hint{background:var(--bg);border-radius:8px;padding:10px 12px;margin:10px 0;font-size:12px;color:var(--muted)}
.tabbar{display:none}
@media(max-width:768px){
  .sidebar{display:none}.main{padding:16px 14px 90px;max-width:100%}
  .topbar{display:flex;align-items:center;justify-content:space-between;padding:14px 16px;background:var(--sidebar);border-bottom:1px solid var(--border);position:sticky;top:0;z-index:10}
  .topbar b{font-size:16px}.theme-btn{background:transparent;border:1px solid var(--border);color:var(--text);padding:6px 12px}
  .tabbar{display:flex;position:fixed;bottom:0;left:0;right:0;background:var(--sidebar);border-top:1px solid var(--border);z-index:20;padding-bottom:env(safe-area-inset-bottom)}
  .tabbar .tab{flex:1;text-align:center;padding:10px 2px;color:var(--muted);font-size:11px;cursor:pointer}
  .tabbar .tab.active{color:var(--primary);font-weight:600}.tabbar .tab .ico{display:block;font-size:19px;margin-bottom:2px}
  .page-head h1{font-size:19px}.row>*{min-width:100%}.stat .box{min-width:calc(50% - 8px)}
}
</style></head><body>
<div class="app">
<aside class="sidebar">
  <div class="brand"><span class="cloud">☁️</span> Bili Sync CF</div>
  <nav class="nav" id="nav"></nav>
  <div class="sidebar-footer"><button class="ghost" style="width:100%" onclick="toggleTheme()">🌓 切换主题</button></div>
</aside>
<div class="main">
  <div class="topbar"><b>☁️ Bili Sync CF</b><button class="theme-btn" onclick="toggleTheme()">🌓</button></div>
  <div id="pages"></div>
</div>
</div>
<nav class="tabbar" id="tabbar"></nav>
<script>
const PAGES=[
 {id:'sync',ico:'🚀',name:'同步控制',title:'同步控制',desc:'视频源与移动云盘同步',render:renderSync},
 {id:'sources',ico:'📺',name:'视频源',title:'视频源管理',desc:'B站 / YouTube / 抖音 / TikTok',render:renderSources},
 {id:'cloud',ico:'☁️',name:'移动云盘',title:'移动云盘设置',desc:'中国移动云盘（139）授权与目录',render:renderCloud},
 {id:'settings',ico:'⚙️',name:'设置',title:'设置',desc:'同步参数与通知',render:renderSettings},
 {id:'status',ico:'📋',name:'状态',title:'同步状态',desc:'任务记录与云盘文件',render:renderStatus},
];
let current='sync', ST={}, JOBS=[], FILES=[], SOURCES=[];
function esc(s){return String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]))}
function toggleTheme(){const d=document.documentElement.dataset.theme==='dark'?'':'dark';document.documentElement.dataset.theme=d;localStorage.setItem('theme',d)}
if(localStorage.getItem('theme')==='dark')document.documentElement.dataset.theme='dark';
async function api(p,o){const r=await fetch(p,o);const d=await r.json();return d.data??d}
function renderNav(){document.getElementById('nav').innerHTML=PAGES.map(p=>'<div class="nav-item '+(p.id===current?'active':'')+'" onclick="go(\\''+p.id+'\\')"><span class="ico">'+p.ico+'</span>'+p.name+'</div>').join('');
document.getElementById('tabbar').innerHTML=PAGES.map(p=>'<div class="tab '+(p.id===current?'active':'')+'" onclick="go(\\''+p.id+'\\')"><span class="ico">'+p.ico+'</span>'+p.name+'</div>').join('')}
function go(id){current=id;renderNav();renderPage()}
function renderPage(){const p=PAGES.find(x=>x.id===current);document.getElementById('pages').innerHTML='<div class="page-head"><h1>'+p.title+'</h1><p>'+p.desc+'</p></div>'+p.render()}
function renderSync(){const last=JOBS[0];return '<div class="card"><h2>🚀 立即同步</h2><p class="muted">点击后任务排队，GitHub Actions 定时轮询执行（每6小时）。</p><button onclick="triggerSync()">立即同步</button> <span id="syncMsg" class="muted"></span></div>'+
'<div class="card"><h2>📊 同步概览</h2><div class="stat"><div class="box"><b>'+SOURCES.length+'</b><span>视频源</span></div><div class="box"><b>'+FILES.length+'</b><span>云盘文件</span></div><div class="box"><b>'+(last?esc(last.status):'-')+'</b><span>最近状态</span></div></div></div>'+
'<div class="card"><h2>📋 最近任务</h2>'+(JOBS.length?'<table><tr><th>时间</th><th>状态</th><th>触发</th></tr>'+JOBS.slice(0,8).map(j=>'<tr><td>'+esc(j.started_at)+'</td><td><span class="badge '+(j.status==='success'?'ok':j.status==='failed'?'bad':'')+'">'+esc(j.status)+'</span></td><td>'+esc(j.trigger)+'</td></tr>').join('')+'</table>':'<p class="muted">暂无任务记录</p>')+'</div>'}
function renderSources(){return '<div class="card"><h2>➕ 添加视频源</h2><div class="row"><select id="sType"><option value="submission">UP主投稿</option><option value="favorite">收藏夹</option><option value="watch_later">稍后再看</option><option value="collection">合集</option><option value="bangumi">番剧</option><option value="youtube">YouTube</option><option value="douyin">抖音</option><option value="tiktok">TikTok</option></select><input id="sName" placeholder="源名称"><input id="sId" placeholder="源ID/链接"><div class="act"><button onclick="addSource()">添加</button></div></div></div>'+
'<div class="card"><h2>📺 视频源列表</h2>'+(SOURCES.length?'<table><tr><th>类型</th><th>名称</th><th>状态</th><th></th></tr>'+SOURCES.map(s=>'<tr><td>'+esc(s.type)+'</td><td>'+esc(s.name)+'</td><td>'+(s.enabled?'<span class="badge ok">启用</span>':'<span class="badge">停用</span>')+'</td><td><button class="danger" onclick="delSource('+s.id+')">删除</button></td></tr>').join('')+'</table>':'<p class="muted">还没有视频源</p>')+'</div>'}
function renderCloud(){return '<div class="card"><h2>☁️ 移动云盘（139）</h2><div class="hint">把 Authorization 填在下方（base64 格式，可带 Basic 前缀），根目录建议填 BiliSync。</div><label>Authorization</label><input id="cAuth" type="password" value="'+esc(ST.mobile139_auth||'')+'" placeholder="base64(pc:手机号:token)"><label>云盘根目录</label><input id="cRoot" value="'+esc(ST.mobile139_remote_root||'')+'" placeholder="BiliSync"><label class="row" style="margin-top:14px"><input type="checkbox" id="cEnabled" '+(ST.mobile139_enabled?'checked':'')+'> 启用云盘同步</label><button style="margin-top:12px" onclick="saveCloud()">保存设置</button></div>'}
function renderSettings(){return '<div class="card"><h2>⚙️ 同步设置</h2><div class="hint">留空用默认值。修改后保存。</div><label>yt-dlp 格式（可选）</label><input id="set_ytdlp_format" value="'+esc(ST.ytdlp_format||'')+'" placeholder="bestvideo[ext=mp4]+bestaudio[ext=m4a]/best"><label>单源超时（秒）</label><input id="set_timeout" type="number" value="'+esc(ST.timeout||1800)+'"><button style="margin-top:12px" onclick="saveSettings()">保存设置</button></div>'}
function renderStatus(){return '<div class="card"><h2>📋 任务记录</h2>'+(JOBS.length?'<table><tr><th>ID</th><th>状态</th><th>触发</th><th>开始</th><th>结束</th></tr>'+JOBS.map(j=>'<tr><td>'+j.id+'</td><td><span class="badge '+(j.status==='success'?'ok':j.status==='failed'?'bad':'')+'">'+esc(j.status)+'</span></td><td>'+esc(j.trigger)+'</td><td>'+esc(j.started_at||'-')+'</td><td>'+esc(j.finished_at||'-')+'</td></tr>').join('')+'</table>':'<p class="muted">暂无记录</p>')+'</div>'+
'<div class="card"><h2>☁️ 云盘文件（最近100）</h2>'+(FILES.length?'<table><tr><th>文件名</th><th>云盘目录</th><th>大小</th></tr>'+FILES.map(f=>'<tr><td>'+esc(f.file_name)+'</td><td>'+esc(f.remote_path)+'</td><td>'+(f.size?Math.round(f.size/1024/1024)+'MB':'-')+'</td></tr>').join('')+'</table>':'<p class="muted">暂无文件</p>')+'</div>'}
async function loadAll(){const [s,j,f,src]=await Promise.all([api('/api/settings'),api('/api/jobs'),api('/api/cloud-files'),api('/api/sources')]);ST=s||{};JOBS=j||[];FILES=f||[];SOURCES=src||[];renderPage()}
async function triggerSync(){document.getElementById('syncMsg').textContent='触发中...';const d=await api('/api/sync/trigger',{method:'POST'});document.getElementById('syncMsg').textContent=d.message||d.error||'';setTimeout(loadAll,800)}
async function addSource(){await fetch('/api/sources',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({type:document.getElementById('sType').value,name:document.getElementById('sName').value,source_id:document.getElementById('sId').value,enabled:true})});loadAll()}
async function delSource(id){if(!confirm('删除该视频源？'))return;await fetch('/api/sources/'+id,{method:'DELETE'});loadAll()}
async function saveCloud(){await fetch('/api/settings',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({mobile139_auth:document.getElementById('cAuth').value,mobile139_remote_root:document.getElementById('cRoot').value,mobile139_enabled:document.getElementById('cEnabled').checked})});alert('已保存')}
async function saveSettings(){const st={ytdlp_format:document.getElementById('set_ytdlp_format').value,timeout:parseInt(document.getElementById('set_timeout').value)||1800};await fetch('/api/settings',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(st)});alert('已保存')}
renderNav();loadAll();
</script></body></html>`;
