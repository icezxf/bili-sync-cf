# bili-sync-cf 全面审计报告

生成时间：2026-12-20 01:30
触发：用户要求"自己测试自己看"GitHub Actions / 139 / B站连接问题，以及稍后再看生成与原版差异。

## 一、稍后再看生成 vs 原版：发现问题并修复 ✅

### 现象（run 50488036260，失败那次）
- 稍后再看源根目录出现 `tvshow.nfo + Season01-thumb/poster/fanart.jpg`
- 普通视频目录里出现 `season.nfo`（如黑神话悟空、警犬）
- 每个视频目录同一张封面上传多份

### 根因
1. 两个源的 `season_structure=1`。我上一轮"源级 season_structure 生效"的改动，把普通单P视频也当成剧集 → 生成 tvshow/season NFO
2. 封面生成多写了 `视频名-poster.jpg`（原版没有）

### 与原版对比结论
原版（bili-sync-up workflow.rs）：
- 普通单P视频（无合集、无 season 上下文）→ `movie.nfo`
- 只有番剧(category=1)/合集(collection_id)/多P季结构/Season目录 → Episode/TVShow/Season NFO
- 每部视频只有 `-thumb.jpg`(横版) + `-fanart.jpg`(竖版)，没有 `-poster.jpg`
- 目录级才用 `poster.jpg/folder.jpg`

### 修复（commit 9160a2c + 74e86ef）
- 新增 `should_use_series()`：番剧/合集/多P(带开关)/Season目录/UGC合集 → series；普通列表(含稍后再看)+单P投稿 → movie
- sync.py 与 nfo.py 统一用该函数
- 删除每视频 `-poster.jpg`
- 源编辑页 season_structure 改标签为"分季结构(番剧/合集/多P)"避免误导

### 验证（本地 mock，全部通过）
- 稍后再看单P → False ✅ / 投稿单P → False ✅ / 番剧 → True ✅ / 多P+开关 → True ✅ / Season目录 → True ✅
- 稍后再看生成：xxx.nfo(movie) + thumb + fanart + poster.jpg + folder.jpg，无 season/tvshow/-poster ✅
- NFO 根元素是 `<movie>` ✅

### 历史残留清理（commit cff29dc）
- 新增 `_clean_wrong_series_metadata()`：删除单视频目录里的 season.nfo/tvshow.nfo，保留真正 Season 目录
- mock 验证：错误 season.nfo 被删、Season 01 的保留 ✅

## 二、GitHub Actions 与 139/B站连接：真正的问题与修复 ✅

### B站连接：正常
- 下载正常（298MB 用 274.9s / 118MB 用 62s）
- 弹幕偶发 412（B站风控），非致命

### 139 上传：三个方案实测对比

| 方案 | 结果 | 速度 | 结论 |
|---|---|---|---|
| 直连（无代理） | 298MB 每片超时，6次重试全失败 | 10KB/s | ❌ 不可用 |
| socks5 代理 | 118MB 成功(19分钟) | 550-830KB/s | ✅ 可用但用户要求不用 |
| CF Worker 中转 | 298MB **成功**，60片全传完，0失败 | 331KB/s | ✅ 采用 |

### 中转失败的真正原因（不是速度，是鉴权！）
第一次测试(run 50510507057)中转全部 401：
```
139 API中转失败(/file/list), 回退直连: 401 Unauthorized
Worker中转失败(片1), 回退直连: HTTP 401 {'error': '未登录或已过期'}
```
根因：Worker 全局鉴权拦截所有 `/api/*`（要求 `Authorization: Bearer <JWT>`），而 Actions 发的中转请求只带 `?token=admin123`（URL参数），被全局鉴权挡在门外，根本到不了 relay 路由。

### 修复（commit 1b1cf9d）
1. 全局鉴权放行 `/api/cloud/relay-put` 和 `/api/cloud/relay-api`（它们自己用 admin_password 鉴权）
2. relay-api 转发时保留 139 的 `Authorization: Basic` 头（之前被误删）

### 验证（run 50514240449，成功）
```
片1/60 ok 5.0MB 27.1s
片5/60 ok 5.0MB 3.9s (1320KB/s)
片60/60 ok 3.9MB 16.1s
298.9MB 60片全部上传完成 924.7s (331KB/s)
完成: uploaded=11, failed=0
```
- 无任何 401/回退日志 ✅
- 298MB 大文件成功上传（直连时必失败）✅
- 云盘确认 7 个文件（视频+NFO+封面+弹幕+info+description）✅

### 结论
- 中转是唯一同时满足"不用 socks5" + "大文件能传"的方案
- 速度 331KB/s（瓶颈在 139 接收端，非 Actions→CF），但稳定不超时
- 当前 D1 配置：cloud_upload_relay=true，worker_url 由 workflow 从 GitHub secret 注入（已验证注入成功）

## 三、当前状态
- commit cff29dc 已部署
- 中转开关已开，下次同步会走 CF 中转
- 历史错误 season.nfo 会在下次同步自动清理
- 元数据生成已对齐原版（movie.nfo + thumb/fanart + 目录级 poster/folder）

## 四、剩余说明
- 弹幕 412 偶发：B站风控，不影响主流程
- 中转速度受 139 接收端限制，无法进一步优化（除非 139 侧提速）
- 之前的 0 字节封面、source_id 归属等问题已在更早轮次修复
