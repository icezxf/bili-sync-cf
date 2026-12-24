-- bili-sync-cf 独立 D1 schema
-- 视频源、配置、同步记录、云盘映射都由本仓库自己管理，与 rust-em-cf 无关。

-- 视频源（B站 + 外源统一）
CREATE TABLE IF NOT EXISTS sources (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  type TEXT NOT NULL,              -- submission / favorite / watch_later / collection / bangumi / youtube / douyin / tiktok
  name TEXT NOT NULL,
  enabled INTEGER NOT NULL DEFAULT 1,
  source_id TEXT,                  -- B站 UP mid / fav id / 外源 URL 或频道 ID
  path TEXT NOT NULL DEFAULT '',   -- 本地下载根目录（Actions 用）
  cloud_dir TEXT NOT NULL DEFAULT '', -- 该源的云盘目录（留空则按平台自动分）
  property TEXT,                   -- 额外配置 JSON：凭证、yt-dlp 参数等
  -- 对齐 bili-sync-up 的源选项
  scan_deleted_videos INTEGER NOT NULL DEFAULT 0,
  scan_deleted_once INTEGER NOT NULL DEFAULT 0,
  keyword_filters TEXT NOT NULL DEFAULT '',
  blacklist_keywords TEXT NOT NULL DEFAULT '',
  whitelist_keywords TEXT NOT NULL DEFAULT '',
  min_duration INTEGER NOT NULL DEFAULT 0,
  max_duration INTEGER NOT NULL DEFAULT 0,
  download_subtitle INTEGER NOT NULL DEFAULT 1,
  download_danmaku INTEGER NOT NULL DEFAULT 1,
  audio_only INTEGER NOT NULL DEFAULT 0,
  flat_folder INTEGER NOT NULL DEFAULT 0,
  ai_rename INTEGER NOT NULL DEFAULT 0,
  ai_rename_prompt TEXT NOT NULL DEFAULT '',
  season_structure INTEGER NOT NULL DEFAULT 1,
  subtitle_language TEXT NOT NULL DEFAULT '',
  ai_subtitle_language TEXT NOT NULL DEFAULT 'zh-CN',
  generate_image_post_video INTEGER NOT NULL DEFAULT 0,
  published_after TEXT NOT NULL DEFAULT '',
  published_before TEXT NOT NULL DEFAULT '',
  audio_only_m4a_only INTEGER NOT NULL DEFAULT 0,
  download_ai_subtitle INTEGER NOT NULL DEFAULT 0,
  download_charge_videos INTEGER NOT NULL DEFAULT 0,
  split_chapters_after_download INTEGER NOT NULL DEFAULT 0,
  use_dynamic_api INTEGER NOT NULL DEFAULT 0,
  collection_aggregate_enabled INTEGER NOT NULL DEFAULT 0,
  download_all_seasons INTEGER NOT NULL DEFAULT 0,
  collection_type TEXT NOT NULL DEFAULT '',
  cover TEXT NOT NULL DEFAULT '',
  ai_rename_video_prompt TEXT NOT NULL DEFAULT '',
  ai_rename_audio_prompt TEXT NOT NULL DEFAULT '',
  filter_option TEXT NOT NULL DEFAULT '',
  selected_seasons TEXT NOT NULL DEFAULT '',
  selected_videos TEXT NOT NULL DEFAULT '',
  ai_rename_enable_multi_page INTEGER NOT NULL DEFAULT 0,
  ai_rename_enable_collection INTEGER NOT NULL DEFAULT 0,
  ai_rename_enable_bangumi INTEGER NOT NULL DEFAULT 0,
  ai_rename_rename_parent_dir INTEGER NOT NULL DEFAULT 0,
  auto_subscribe INTEGER NOT NULL DEFAULT 0,  -- 由订阅自动同步管理的源
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

-- 设置（key-value JSON）
CREATE TABLE IF NOT EXISTS settings (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

-- 同步任务记录
CREATE TABLE IF NOT EXISTS sync_jobs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  status TEXT NOT NULL,            -- pending / running / success / failed
  trigger TEXT NOT NULL,           -- cron / manual
  started_at TEXT,
  finished_at TEXT,
  summary TEXT,                    -- JSON 汇总
  error TEXT,
  progress_text TEXT NOT NULL DEFAULT '',
  progress_current INTEGER NOT NULL DEFAULT 0,
  progress_total INTEGER NOT NULL DEFAULT 0
);

-- 已同步到云盘的文件映射（本地路径唯一）
CREATE TABLE IF NOT EXISTS cloud_files (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  local_path TEXT NOT NULL UNIQUE,
  remote_path TEXT NOT NULL,
  remote_file_id TEXT NOT NULL,
  file_name TEXT NOT NULL,
  size INTEGER,
  video_key TEXT,                  -- 视频标识（bvid / 外源 id），供面板删除时定位云盘文件
  source_id INTEGER,               -- 上传所属视频源
  created_at TEXT NOT NULL
);

-- 同步的视频记录（去重，避免重复下载）
CREATE TABLE IF NOT EXISTS synced_items (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  source_id INTEGER NOT NULL,
  item_key TEXT NOT NULL,          -- BVID / 外源视频ID
  title TEXT,
  status TEXT NOT NULL DEFAULT 'synced',  -- synced / pending / failed / deleted
  remote_dir TEXT,
  cover TEXT,                      -- 封面 URL（视频列表/详情页）
  upload_date TEXT,                -- 发布日期 YYYYMMDD
  duration INTEGER,                -- 时长（秒）
  upper_name TEXT,                 -- UP主名
  size INTEGER DEFAULT 0,          -- 文件大小（字节）
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  UNIQUE(source_id, item_key)
);

-- 面板发起的删除请求（由 Actions 下次运行时执行云盘删除）
CREATE TABLE IF NOT EXISTS pending_deletions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  video_key TEXT,
  title TEXT,
  created_at TEXT
);

-- 面板发起的弹幕刷新请求
CREATE TABLE IF NOT EXISTS pending_danmaku_refresh (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  bvid TEXT, title TEXT, created_at TEXT
);

-- AI 重命名历史（风格一致性）
CREATE TABLE IF NOT EXISTS ai_rename_history (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  source_id INTEGER, role TEXT, content TEXT, created_at TEXT
);

-- 弹幕定期更新记录（danmaku_update_*）
CREATE TABLE IF NOT EXISTS danmaku_refresh (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  item_key TEXT NOT NULL UNIQUE,
  bvid TEXT, page INTEGER, title TEXT, upload_date TEXT, source_id INTEGER,
  remote_path TEXT, file_name TEXT, remote_file_id TEXT,
  last_update INTEGER, updated_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_sources_type ON sources(type);
CREATE INDEX IF NOT EXISTS idx_jobs_status ON sync_jobs(status);
CREATE INDEX IF NOT EXISTS idx_files_remote ON cloud_files(remote_file_id);
-- 关键：cloud_files 按路径+文件名查重（每上传文件2次），无索引会全表扫导致 rows_read 暴涨
CREATE INDEX IF NOT EXISTS idx_files_path_name ON cloud_files(remote_path,file_name);
CREATE INDEX IF NOT EXISTS idx_files_video_key ON cloud_files(video_key);
-- download_tasks 每视频4次按 job_id+source_id+bvid 查/更新，无索引全表扫
CREATE INDEX IF NOT EXISTS idx_tasks_job_src_bvid ON download_tasks(job_id,source_id,bvid);
-- synced_items 已有 UNIQUE(source_id,item_key) 覆盖 source_id 查询，idx_items_source 冗余，去掉省写入放大
-- 弹幕刷新按 source_id 删除
CREATE INDEX IF NOT EXISTS idx_danmaku_source ON danmaku_refresh(source_id);

-- 同步日志
CREATE TABLE IF NOT EXISTS sync_logs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  level TEXT NOT NULL DEFAULT 'info',
  job_id INTEGER,
  message TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_logs_job ON sync_logs(job_id);

-- 投稿多P同UP分季的季号持久化映射
CREATE TABLE IF NOT EXISTS submission_season_mapping (
  collection_key TEXT PRIMARY KEY,
  up_mid TEXT,
  base_path TEXT,
  season_id INTEGER,
  updated_at TEXT
);

-- 面板删除源的云盘清理队列
CREATE TABLE IF NOT EXISTS pending_source_deletions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  source_id INTEGER, name TEXT, type TEXT, rel_dir TEXT, created_at TEXT
);

-- 每个视频的下载/上传任务记录（队列页展示）
CREATE TABLE IF NOT EXISTS download_tasks (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  job_id INTEGER, source_id INTEGER, source_name TEXT, bvid TEXT, title TEXT,
  status TEXT, error TEXT, created_at TEXT, updated_at TEXT
);

-- 修改源 cloud_dir/名称后的云盘迁移队列
CREATE TABLE IF NOT EXISTS pending_source_moves (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  source_id INTEGER, name TEXT, old_rel_dir TEXT, new_rel_dir TEXT, created_at TEXT, updated_at TEXT
);

-- 附属文件上传失败待下次重传（base64 内容）
CREATE TABLE IF NOT EXISTS pending_file_uploads (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  source_id INTEGER, remote_path TEXT, file_name TEXT, video_key TEXT,
  content_b64 TEXT, size INTEGER, created_at TEXT
);

-- 大附属文件分块内容（pending_file_uploads.content_b64 = CHUNKED:<key>）
CREATE TABLE IF NOT EXISTS pending_file_chunks (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  upload_key TEXT NOT NULL, chunk_index INTEGER NOT NULL, content_b64 TEXT NOT NULL, created_at TEXT
);
