#!/usr/bin/env python3
"""
B站扫码登录（本地运行版）
原因：Cloudflare Workers 机房 IP 被 B站风控，扫码只能在用户自己的网络环境完成。

用法：
  python3 bili_login_local.py
  1. 终端显示二维码链接，用 B站 App 打开扫码
  2. 脚本自动轮询，扫码确认后把凭证直接写入 D1（需 CF_API_TOKEN/CF_D1_ID 环境变量）
  3. 前端刷新即可看到凭证已配置

环境变量：
  CF_ACCOUNT_ID / CF_API_TOKEN / CF_D1_ID —— 用于写回凭证到 bili-sync-cf 的 D1
"""
import json, os, sys, time, urllib.request, urllib.parse

UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'


def get(url, headers=None):
    h = {'User-Agent': UA, 'Referer': 'https://www.bilibili.com/'}
    if headers: h.update(headers)
    req = urllib.request.Request(url, headers=h)
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read(), r.headers


def post(url, data=None):
    req = urllib.request.Request(url, data=data, headers={'User-Agent': UA, 'Referer': 'https://www.bilibili.com/'})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read()


def d1_write(settings):
    """把凭证写入 D1 settings 表"""
    acct = os.environ.get('CF_ACCOUNT_ID'); token = os.environ.get('CF_API_TOKEN'); dbid = os.environ.get('CF_D1_ID')
    if not all([acct, token, dbid]):
        print('\n⚠️ 未配置 CF_ACCOUNT_ID/CF_API_TOKEN/CF_D1_ID，无法自动写回 D1')
        print('请手动把下面的凭证填入前端「设置 → B站凭证」：')
        for k, v in settings.items():
            print(f'  {k}: {v}')
        return
    for k, v in settings.items():
        sql = "INSERT INTO settings(key,value,updated_at) VALUES(?,?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value,updated_at=excluded.updated_at"
        req = urllib.request.Request(
            f'https://api.cloudflare.com/client/v4/accounts/{acct}/d1/database/{dbid}/query',
            data=json.dumps({'sql': sql, 'params': [k, json.dumps(v), time.strftime('%Y-%m-%d %H:%M:%S')]}).encode(),
            headers={'Authorization': f'Bearer {token}', 'Content-Type': 'application/json'}, method='POST')
        with urllib.request.urlopen(req, timeout=30) as r:
            d = json.load(r)
        if not d.get('success'):
            print(f'  写入 {k} 失败: {d.get("errors")}')
    print(f'\n✅ 已写入 {len(settings)} 项凭证到 D1，刷新前端即可看到')


def main():
    print('=== B站扫码登录（本地）===')
    # 生成二维码
    raw, _ = get('https://passport.bilibili.com/x/passport-login/web/qrcode/generate')
    data = json.loads(raw)
    if data.get('code') != 0:
        print(f'二维码生成失败: {data}'); sys.exit(1)
    qr_url = data['data']['url']
    key = data['data']['qrcode_key']
    print(f'\n请用 B站 App 扫描下面的二维码（或复制链接打开）：\n')
    try:
        import qrcode
        img = qrcode.make(qr_url)
        img.save('/tmp/bili_qr.png')
        print('二维码已保存到 /tmp/bili_qr.png\n')
    except ImportError:
        pass
    print(f'链接: {qr_url}\n')
    print('等待扫码（每2秒轮询一次，按 Ctrl+C 取消）...\n')

    for i in range(150):  # 5分钟
        time.sleep(2)
        try:
            raw, hdrs = get(f'https://passport.bilibili.com/x/passport-login/web/qrcode/poll?qrcode_key={key}')
            d = json.loads(raw)
            code = d.get('data', {}).get('code')
            if code == 0:
                # 登录成功，从 Set-Cookie 提取凭证
                cookie_header = hdrs.get('Set-Cookie') or ''
                cookies = {}
                for part in cookie_header.split(','):
                    kv = part.strip().split(';')[0]
                    if '=' in kv:
                        k, v = kv.split('=', 1)
                        cookies[k.strip()] = v.strip()
                settings = {
                    'sessdata': cookies.get('SESSDATA', ''),
                    'bili_jct': cookies.get('bili_jct', ''),
                    'buvid3': cookies.get('buvid3', ''),
                    'buvid4': cookies.get('buvid4', ''),
                    'dedeuserid': cookies.get('DedeUserID', ''),
                    'ac_time_value': d.get('data', {}).get('ticket', ''),
                }
                settings = {k: v for k, v in settings.items() if v}
                print(f'\n✅ 扫码成功！获取到 {len(settings)} 项凭证')
                d1_write(settings)
                return
            elif code == 86038:
                print('二维码已过期，请重新运行'); sys.exit(1)
            elif code == 86090:
                print('已扫码，请在手机上确认...')
            elif i % 10 == 0:
                print('等待扫码...')
        except Exception as e:
            if i % 10 == 0:
                print(f'轮询中... ({e})')
    print('超时，请重新运行'); sys.exit(1)


if __name__ == '__main__':
    main()
