#!/usr/bin/env python3
"""
B站扫码登录（本地运行版，自动刷新二维码）
说明：
  - Cloudflare Workers 的机房 IP 被 B站风控（HTTP 412），云端扫码不可行
  - B站短信接口需要极验图形验证码，纯脚本也过不了
  - 因此扫码登录在本地网络运行：生成二维码 → 自动轮询 → 成功后凭证写回 D1

用法：
  python3 scripts/bili_login_local.py
  （自动读取 /root/.dsh/.env 的 CF_ACCOUNT_ID / CF_API_TOKEN，默认 CF_D1_ID）

行为：
  - 二维码过期会自动重新生成（覆盖 bili_qr.png），等待时间不限
  - 用 B站 App 扫码并在手机上确认后，自动写入 D1 的 B站凭证
  - 也可手动把凭证复制到前端「设置 → B站凭证」
"""
import json, os, sys, time, urllib.request, urllib.parse
from pathlib import Path

# 自动加载 /root/.dsh/.env（无需手动 export）
_env_file = Path('/root/.dsh/.env')
if _env_file.exists():
    for _line in _env_file.read_text(encoding='utf-8').splitlines():
        _line = _line.strip()
        if not _line or _line.startswith('#') or '=' not in _line:
            continue
        _k, _v = _line.split('=', 1)
        os.environ.setdefault(_k.strip(), _v.strip().strip('"').strip("'"))
# 默认 D1 ID（bili-sync-cf-db）
os.environ.setdefault('CF_D1_ID', '9015631e-83e4-44d0-a046-74c888d80dc6')

UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
QR_PATH = Path(__file__).resolve().parent.parent / 'bili_qr.png'


def get(url, headers=None):
    h = {'User-Agent': UA, 'Referer': 'https://www.bilibili.com/'}
    if headers:
        h.update(headers)
    req = urllib.request.Request(url, headers=h)
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read(), r.headers


def get_visitor_cookies():
    """拿访客 Cookie（buvid3/buvid4 兜底）"""
    try:
        _, hdrs = get('https://www.bilibili.com/')
        out = {}
        all_ck = hdrs.get_all('Set-Cookie') or []
        for line in all_ck:
            kv = line.split(';')[0].strip()
            if '=' in kv:
                k, v = kv.split('=', 1)
                out[k.strip()] = v.strip()
        return out
    except Exception:
        return {}


def d1_write(settings):
    """把凭证写入 D1 settings 表"""
    acct = os.environ.get('CF_ACCOUNT_ID')
    token = os.environ.get('CF_API_TOKEN')
    dbid = os.environ.get('CF_D1_ID')
    if not all([acct, token, dbid]):
        print('\n⚠️ 未配置 CF_ACCOUNT_ID / CF_API_TOKEN / CF_D1_ID，无法自动写回 D1')
        print('请手动把下面凭证填入前端「设置 → B站凭证」：', flush=True)
        for k, v in settings.items():
            print(f'  {k}: {v}', flush=True)
        return False
    ok = 0
    for k, v in settings.items():
        if not v:
            continue
        sql = "INSERT INTO settings(key,value,updated_at) VALUES(?,?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value,updated_at=excluded.updated_at"
        req = urllib.request.Request(
            f'https://api.cloudflare.com/client/v4/accounts/{acct}/d1/database/{dbid}/query',
            data=json.dumps({'sql': sql, 'params': [k, json.dumps(v), time.strftime('%Y-%m-%d %H:%M:%S')]}).encode(),
            headers={'Authorization': f'Bearer {token}', 'Content-Type': 'application/json'}, method='POST')
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                d = json.load(r)
            if d.get('success'):
                ok += 1
            else:
                print(f'  写入 {k} 失败: {d.get("errors")}', flush=True)
        except Exception as e:
            print(f'  写入 {k} 异常: {e}', flush=True)
    print(f'\n✅ 已写入 {ok} 项凭证到 D1，刷新前端「设置 → B站凭证」即可看到', flush=True)
    return ok > 0


def draw_qr(url):
    try:
        import qrcode
        img = qrcode.make(url)
        img.save(QR_PATH)
        print(f'二维码已保存: {QR_PATH}', flush=True)
    except ImportError:
        pass


def main():
    print('=== B站扫码登录（本地，自动刷新）===', flush=True)
    visitor = get_visitor_cookies()
    while True:
        # 先生成二维码
        try:
            raw, _ = get('https://passport.bilibili.com/x/passport-login/web/qrcode/generate')
            data = json.loads(raw)
        except Exception as e:
            print(f'二维码生成失败（网络问题，5秒后重试）: {e}', flush=True)
            time.sleep(5)
            continue
        if data.get('code') != 0:
            print(f'二维码生成失败: {data.get("message")}，5秒后重试', flush=True)
            time.sleep(5)
            continue
        qr_url = data['data']['url']
        key = data['data']['qrcode_key']
        print('\n请用 B站 App 扫描二维码（或复制链接打开）：', flush=True)
        draw_qr(qr_url)
        print(f'链接: {qr_url}\n', flush=True)

        scanned = False
        expire_at = time.time() + 170
        while time.time() < expire_at:
            time.sleep(2)
            try:
                raw, hdrs = get(f'https://passport.bilibili.com/x/passport-login/web/qrcode/poll?qrcode_key={key}')
                d = json.loads(raw)
                code = d.get('data', {}).get('code')
            except Exception:
                continue
            if code == 0:
                # 登录成功：从所有 Set-Cookie 头提取凭证
                cookies = {}
                all_ck = hdrs.get_all('Set-Cookie') or []
                if not all_ck:
                    single = hdrs.get('Set-Cookie')
                    if single:
                        all_ck = [single]
                for line in all_ck:
                    kv = line.split(';')[0].strip()
                    if '=' in kv:
                        k, v = kv.split('=', 1)
                        cookies[k.strip()] = v.strip()
                settings = {
                    'sessdata': cookies.get('SESSDATA', ''),
                    'bili_jct': cookies.get('bili_jct', ''),
                    'buvid3': cookies.get('buvid3') or visitor.get('buvid3', ''),
                    'buvid4': cookies.get('buvid4') or visitor.get('buvid4', ''),
                    'dedeuserid': cookies.get('DedeUserID', ''),
                    'ac_time_value': d.get('data', {}).get('ticket', '') or cookies.get('ac_time_value', ''),
                }
                settings = {k: v for k, v in settings.items() if v}
                print(f'\n✅ 扫码成功！获取到 {len(settings)} 项凭证', flush=True)
                d1_write(settings)
                return
            elif code == 86038:
                print('二维码已过期，自动刷新...', flush=True)
                break
            elif code == 86090:
                if not scanned:
                    scanned = True
                    print('已扫码，请在手机上确认...', flush=True)
            # 86101: 未扫码，继续等
        else:
            print('等待超时，自动刷新二维码...', flush=True)


if __name__ == '__main__':
    main()
