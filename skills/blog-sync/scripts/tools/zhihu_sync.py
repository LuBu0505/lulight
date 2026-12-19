"""博客园文章 → 知乎个人文章栏 同步工具。

用法:
    python tools/zhihu_sync.py <博客园文章URL> [--draft] [--keep-open] [--login-wait 600]

流程: 抓取正文 → 转知乎友好 HTML → 启动 Chrome（复用 browser_data 登录态）
      → 填标题 → 粘贴正文 → 发布 → 创作中心复核 → 生成报告

说明: 浏览器操作通过 agent-browser（npm i -g agent-browser）完成。
      每次调用都把 stdout/stderr 重定向到文件，避免 Chrome 子进程继承管道导致卡死。
"""

from __future__ import annotations

import argparse
import base64
import glob
import itertools
import json
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WORK = ROOT / ".tmp"
OUT = ROOT / "zhihu_out"
SOCKET_DIR = WORK / "ab"
PROFILE_DIR = ROOT / "browser_data"

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fetch_cnblogs  # noqa: E402

WRITE_URL = "https://zhuanlan.zhihu.com/write"
TITLE_SELECTOR = "textarea[placeholder^='请输入标题']"
EDITOR_SELECTOR = ".public-DraftEditor-content"


class SyncError(RuntimeError):
    pass


def step(text: str) -> None:
    print(f"\n== {text}", flush=True)


def find_ab() -> str:
    pattern = os.path.join(os.environ.get("APPDATA", ""), "npm", "node_modules",
                           "agent-browser", "bin", "agent-browser-*.exe")
    hits = sorted(glob.glob(pattern))
    if hits:
        return hits[0]
    exe = shutil.which("agent-browser")
    if exe:
        return exe
    raise SyncError("未找到 agent-browser，请先执行: npm i -g agent-browser")


AB_EXE = None
_CALL_SEQ = itertools.count()


def ab(*args: str, timeout: int = 180) -> str:
    """调用 agent-browser；输出走唯一的文件，避免子进程继承管道/文件锁。"""
    global AB_EXE
    if AB_EXE is None:
        AB_EXE = find_ab()
    WORK.mkdir(parents=True, exist_ok=True)
    seq = next(_CALL_SEQ)
    out_path = WORK / f"ab-{os.getpid()}-{seq}-out.txt"
    err_path = WORK / f"ab-{os.getpid()}-{seq}-err.txt"

    with open(out_path, "wb") as out, open(err_path, "wb") as err:
        proc = subprocess.run(
            [AB_EXE, *args],
            stdout=out,
            stderr=err,
            timeout=timeout,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )

    text = ""
    for p in (out_path, err_path):
        if p.exists():
            text += p.read_text(encoding="utf-8", errors="replace")

    if proc.returncode != 0:
        raise SyncError(f"agent-browser {' '.join(args)} 失败 (exit {proc.returncode}):\n{text.strip()}")
    return text.strip()


def ab_js(js: str, timeout: int = 120) -> str:
    b64 = base64.b64encode(js.encode("utf-8")).decode("ascii")
    return ab("eval", "-b", b64, timeout=timeout)


def js_string_result(raw: str) -> str:
    """agent-browser 的 eval 返回被 JSON 序列化过的字符串，这里还原。"""
    raw = raw.strip()
    try:
        return json.loads(raw)
    except Exception:
        return raw


def setup_env() -> None:
    SOCKET_DIR.mkdir(parents=True, exist_ok=True)
    OUT.mkdir(parents=True, exist_ok=True)
    for stale in WORK.glob("ab-*-out.txt"):
        try:
            stale.unlink()
        except OSError:
            pass
    for stale in WORK.glob("ab-*-err.txt"):
        try:
            stale.unlink()
        except OSError:
            pass
    os.environ["AGENT_BROWSER_SOCKET_DIR"] = str(SOCKET_DIR)
    os.environ["AGENT_BROWSER_MAX_OUTPUT"] = "4000"
    os.environ["AGENT_BROWSER_DEFAULT_TIMEOUT"] = "60000"
    os.environ["AGENT_BROWSER_SCREENSHOT_DIR"] = str(OUT)


def build_paste_js(html: str) -> str:
    b64 = base64.b64encode(html.encode("utf-8")).decode("ascii")
    return """(() => {
  const b64 = '%s';
  const bin = atob(b64);
  const bytes = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
  const html = new TextDecoder('utf-8').decode(bytes);

  const editor = document.querySelector('%s');
  if (!editor) return JSON.stringify({ok: false, error: 'editor not found'});

  editor.focus();
  const range = document.createRange();
  range.selectNodeContents(editor);
  range.collapse(false);
  const sel = window.getSelection();
  sel.removeAllRanges();
  sel.addRange(range);

  const dt = new DataTransfer();
  dt.setData('text/html', html);
  dt.setData('text/plain', editor.innerText || '');
  editor.dispatchEvent(new ClipboardEvent('paste', {
    clipboardData: dt, bubbles: true, cancelable: true,
  }));

  return JSON.stringify({ok: true, editorLen: (editor.innerText || '').length});
})()""" % (b64, EDITOR_SELECTOR)


CLICK_PUBLISH_JS = """(() => {
  const btn = Array.from(document.querySelectorAll('button'))
    .find(b => b.innerText.trim() === '发布' && b.offsetParent !== null);
  if (!btn) return 'NO_BUTTON';
  btn.click();
  return 'CLICKED';
})()"""


def ensure_login(login_wait: int) -> None:
    url = ab("get", "url", timeout=60)
    if not re.search(r"signin|login", url):
        return

    print("")
    print("  需要登录知乎：请在弹出的 Chrome 窗口里扫码 / 账号登录。", flush=True)
    print(f"  脚本每 5 秒检查一次，最多等 {login_wait} 秒……", flush=True)

    waited = 0
    while waited < login_wait:
        time.sleep(5)
        waited += 5
        url = ab("get", "url", timeout=60)
        if not re.search(r"signin|login", url):
            break
        print(f"  等待登录… ({waited}/{login_wait} 秒)", flush=True)

    if re.search(r"signin|login", url):
        raise SyncError("等待登录超时。请重新运行并完成登录（登录态保存在 browser_data 目录）。")

    ab("open", WRITE_URL)
    time.sleep(2)
    print("  登录成功。", flush=True)


def normalize_args(argv: list[str]) -> list[str]:
    """兼容 -Draft / -KeepOpen / -LoginWait 这类 PowerShell 风格开关。"""
    alias = {
        "draft": "--draft",
        "keepopen": "--keep-open",
        "keep-open": "--keep-open",
        "loginwait": "--login-wait",
        "login-wait": "--login-wait",
    }
    out = [argv[0]]
    for item in argv[1:]:
        key = item.lstrip("-").lower()
        if item.startswith("-") and key in alias:
            out.append(alias[key])
        else:
            out.append(item)
    return out


def main(argv: list[str]) -> int:
    argv = normalize_args(argv)
    parser = argparse.ArgumentParser(description="博客园文章同步到知乎")
    parser.add_argument("url", help="博客园文章地址")
    parser.add_argument("--draft", action="store_true", help="只填入编辑器，不点发布")
    parser.add_argument("--keep-open", action="store_true", help="结束后不关闭浏览器")
    parser.add_argument("--login-wait", type=int, default=600, help="等待手动登录的秒数")
    args = parser.parse_args(argv[1:])

    setup_env()

    print("博客园 → 知乎 同步")
    print(f"源文章: {args.url}")

    # 1. 抓取并转换
    step("1/6 抓取博客园正文并转换")
    page = fetch_cnblogs.fetch(args.url)
    title = fetch_cnblogs.extract_title(page)
    body_html = fetch_cnblogs.sanitize(fetch_cnblogs.extract_body(page), args.url)
    article_id = fetch_cnblogs.article_id(args.url)
    chars = len(re.sub(r"<[^>]+>", "", body_html))
    images = len(re.findall(r"<img\b", body_html))

    OUT.mkdir(parents=True, exist_ok=True)
    json_path = OUT / f"{article_id}.json"
    json_path.write_text(
        json.dumps({"title": title, "source": args.url, "html": body_html},
                   ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    html_path = OUT / f"{article_id}.html"
    html_path.write_text(
        '<!DOCTYPE html>\n<html lang="zh-CN">\n<head>\n<meta charset="utf-8">\n'
        f"<title>{title}</title>\n</head>\n<body>\n{body_html}\n<hr>\n"
        f'<p>原文：<a href="{args.url}">{args.url}</a></p>\n</body>\n</html>\n',
        encoding="utf-8",
    )
    print(f"  标题: {title}")
    print(f"  正文: {chars} 字 / 图片 {images} 张")
    if images:
        print(f"  ! 文中含 {images} 张图片：知乎不接受外链图，粘贴后可能被丢弃；"
              f"需要的话请在发布后手动上传。")

    # 2. 启动浏览器
    step("2/6 启动 Chrome 并打开知乎写文章页")
    try:
        ab("close", "--all", timeout=60)
    except SyncError:
        pass  # 没有会话时可能报错，忽略
    ab("--headed", "--profile", str(PROFILE_DIR), "open", WRITE_URL, timeout=180)
    time.sleep(2)
    ensure_login(args.login_wait)

    ready = ab_js(f"!!document.querySelector('{EDITOR_SELECTOR}')")
    if "true" not in ready:
        raise SyncError("知乎写文章页没加载出编辑器（可能被风控或页面改版）。")

    # 3. 填标题和正文
    step("3/6 填写标题与正文")
    ab("fill", TITLE_SELECTOR, title, timeout=60)
    title_now = js_string_result(ab("get", "value", TITLE_SELECTOR, timeout=60))
    if title_now.strip() != title.strip():
        print(f"  ! 标题读回不一致，请人工确认: {title_now}")

    paste_result = js_string_result(ab_js(build_paste_js(body_html)))
    print(f"  粘贴结果: {paste_result}")

    time.sleep(2)
    len_now = ab_js(f"(document.querySelector('{EDITOR_SELECTOR}')||{{innerText:''}}).innerText.length")
    digits = re.sub(r"[^\d]", "", len_now) or "0"
    print(f"  编辑器正文字数: {digits}")
    if int(digits) < chars * 0.8:
        raise SyncError(f"正文似乎没粘贴完整（期望约 {chars} 字，实际 {digits} 字）。")

    shot_filled = OUT / f"{article_id}-filled.png"
    ab("screenshot", str(shot_filled), timeout=90)
    print(f"  截图: {shot_filled}")

    # 4. 发布
    zhihu_url = ""
    if args.draft:
        step("4/6 草稿模式：内容已填好，未点发布")
        print("  请在浏览器里确认排版后手动点「发布」。")
    else:
        step("4/6 点击发布")
        result = js_string_result(ab_js(CLICK_PUBLISH_JS))
        if "CLICKED" not in result:
            raise SyncError(f"没找到「发布」按钮（返回 {result}）。内容仍在编辑器里，可手动发布。")
        time.sleep(8)
        current = ab("get", "url", timeout=60)
        m = re.search(r"/p/(\d+)", current)
        if m:
            zhihu_url = f"https://zhuanlan.zhihu.com/p/{m.group(1)}"
            print(f"  文章地址: {zhihu_url}")
        else:
            print(f"  ! 发布后没跳到文章页，当前地址: {current}")

    # 5. 复核
    step("5/6 复核")
    confirmed = "未发布（草稿模式）"
    if not args.draft:
        ab("open", "https://www.zhihu.com/creator/manage/creation/all", timeout=120)
        time.sleep(5)
        listing = js_string_result(ab("eval", "document.body.innerText", timeout=90))
        if title[:16] in listing:
            print("  创作中心已能看到这篇文章 ✓")
            confirmed = "是"
        else:
            print("  ! 创作中心列表里暂时没匹配到标题（可能分页/风控），请手动确认。")
            confirmed = "未确认"
        ab("screenshot", str(OUT / f"{article_id}-verified.png"), timeout=90)

    # 6. 报告
    step("6/6 生成报告")
    report_url = "（草稿模式，未发布）" if args.draft else (zhihu_url or "（发布状态未确认）")
    report = f"""# 知乎同步报告

- 源文章：{args.url}
- 标题：{title}
- 知乎地址：{report_url}
- 正文字数：{chars}
- 图片数量：{images}
- 同步时间：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}
- 创作中心确认：{confirmed}

## 文件

- 正文 HTML：{html_path}
- 文章 JSON：{json_path}
- 填写后截图：{shot_filled}
"""
    report_path = OUT / f"{article_id}-report.md"
    report_path.write_text(report, encoding="utf-8")
    print(f"  报告: {report_path}")

    if not args.keep_open:
        try:
            ab("close", "--all", timeout=60)
        except SyncError:
            pass

    print("")
    if zhihu_url:
        print(f"完成 ✓ {zhihu_url}")
    elif args.draft:
        print("完成 ✓ 内容已填入编辑器，等待你手动发布")
    else:
        print("完成，但发布地址未确认，请到创作中心查看。")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv))
    except SyncError as exc:
        print(f"\n✗ {exc}")
        sys.exit(1)
    except KeyboardInterrupt:
        print("\n已中断")
        sys.exit(130)
