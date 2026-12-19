#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
从已用远程调试端口启动的 Chrome 导出明文 cookie（Netscape 格式），
供 yt-dlp `--cookies cookies.txt` 给 QQ 音乐 等需登录源使用。

绕过新版 Chrome 的 App-Bound Encryption（--cookies-from-browser 解密失败时用这招）。

前置：
  1. 启动带调试端口的 Chrome（建议独立 user-data-dir，不干扰日常浏览器）：
       chrome.exe --remote-debugging-port=9222 --user-data-dir=C:\\temp\\chrome-debug
  2. 在这个 Chrome 里登录目标站点（如 y.qq.com、music.163.com）
  3. python extract_browser_cookies.py --port 9222 --out cookies.txt

依赖：pip install websocket-client
"""
import argparse
import json
import sys
import time
import urllib.request


def get_browser_ws(port, timeout=30):
    url = f'http://127.0.0.1:{port}/json/version'
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=3) as r:
                return json.loads(r.read().decode()).get('webSocketDebuggerUrl')
        except Exception:
            time.sleep(1)
    return None


class CDP:
    def __init__(self, ws):
        self.ws = ws
        self._id = 0

    def send(self, method, params=None, session_id=None):
        self._id += 1
        msg = {'id': self._id, 'method': method, 'params': params or {}}
        if session_id:
            msg['sessionId'] = session_id
        self.ws.send(json.dumps(msg))
        return self._id

    def recv_until(self, want_id, timeout=30):
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                msg = json.loads(self.ws.recv())
            except Exception:
                continue
            if msg.get('id') == want_id and 'result' in msg:
                return msg['result']
        return None


def main():
    ap = argparse.ArgumentParser(description='从 Chrome CDP 导出目标域名的 Netscape cookies')
    ap.add_argument('--port', type=int, default=9222, help='Chrome 远程调试端口（默认 9222）')
    ap.add_argument('--out', default='cookies.txt', help='输出 Netscape cookie 文件')
    ap.add_argument('--domains', default='163.com,music.163.com,qq.com,y.qq.com,c.y.qq.com',
                    help='逗号分隔的域名后缀')
    ap.add_argument('--wait', type=int, default=30, help='等待调试端口就绪秒（默认 30）')
    args = ap.parse_args()

    try:
        from websocket import create_connection
    except ImportError:
        print('缺少依赖：pip install websocket-client')
        sys.exit(1)

    ws_url = get_browser_ws(args.port, args.wait)
    if not ws_url:
        print(f'ERROR: Chrome 调试端口 {args.port} 未就绪（请先用 --remote-debugging-port 启动 Chrome）')
        sys.exit(1)

    ws = create_connection(ws_url, timeout=60)
    cdp = CDP(ws)

    rid = cdp.send('Target.createTarget', {'url': 'about:blank'})
    target_id = (cdp.recv_until(rid) or {}).get('targetId')
    rid = cdp.send('Target.attachToTarget', {'targetId': target_id, 'flatten': True})
    session_id = (cdp.recv_until(rid) or {}).get('sessionId')
    if not session_id:
        print('ERROR: attachToTarget 失败')
        sys.exit(1)

    cdp.send('Network.enable', {}, session_id)
    cdp.send('Page.enable', {}, session_id)

    # 先导航到目标域名让 cookie 进入该 target 上下文
    for url in ('https://music.163.com', 'https://y.qq.com'):
        rid = cdp.send('Page.navigate', {'url': url}, session_id)
        cdp.recv_until(rid, timeout=20)
        time.sleep(4)

    urls = []
    for d in [x.strip() for x in args.domains.split(',') if x.strip()]:
        urls.append(f'https://{d}')
        if not d.startswith('www.'):
            urls.append(f'https://www.{d}')
    rid = cdp.send('Network.getCookies', {'urls': urls}, session_id)
    res = cdp.recv_until(rid, timeout=30) or {}
    ws.close()

    cookies = res.get('cookies', [])
    if not cookies:
        print('ERROR: Network.getCookies 返回空（确认已在该 Chrome 里登录目标站点）')
        sys.exit(1)

    suffixes = tuple(x.strip().lstrip('.') for x in args.domains.split(',') if x.strip())
    picked = [c for c in cookies if (c.get('domain', '') or '').lstrip('.').endswith(suffixes)]
    print(f'总 cookie={len(cookies)}，目标域名 cookie={len(picked)}')

    lines = ['# Netscape HTTP Cookie File', '# https://curl.se/docs/http-cookies.html', '']
    for c in picked:
        domain = c.get('domain', '')
        include_sub = 'TRUE' if domain.startswith('.') else 'FALSE'
        path = c.get('path', '/') or '/'
        secure = 'TRUE' if c.get('secure') else 'FALSE'
        expires = int(c.get('expires', 0) or c.get('expirationDate', 0) or 0)
        if expires < 0:
            expires = 0
        name = c.get('name', '')
        value = c.get('value', '')
        prefix = '#HttpOnly_' if c.get('httpOnly') else ''
        lines.append(f'{prefix}{domain}\t{include_sub}\t{path}\t{secure}\t{expires}\t{name}\t{value}')

    with open(args.out, 'w', encoding='utf-8') as f:
        f.write('\n'.join(lines) + '\n')
    print(f'written -> {args.out}')

    keys = ('MUSIC_U', 'MUSIC_A', 'qqmusic_key', 'uin', 'wxuin', '__qc__k')
    print('登录态相关 cookie:', [c.get('name') for c in picked if c.get('name') in keys])
    print('提醒：cookie 等同登录凭据，不要提交到仓库或外发')


if __name__ == '__main__':
    main()
