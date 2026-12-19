"""微信公众号编辑器交互探针（只读验证，绝不点击「发表」）。

验证四件事，为 wechat_sync.py 提供依据：
  1. 标题写入可见的 ProseMirror 后，隐藏 textarea#title 是否自动同步（提交载体）；
  2. 正文 paste text/html 是否保留结构、正文字数是否更新；
  3. 粘贴博客园外链图后，微信是否自动转存到 mmbiz.qpic.cn（防盗链会不会失败）；
  4. 工具栏「图片」与「拖拽或选择封面」弹窗里的上传入口 / file input。

用法:
    python tools/wechat_interact_probe.py [--url URL] [--profile PATH] [--out DIR]
"""

from __future__ import annotations

import argparse
import json
import os
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_PROFILE = str(ROOT / "browser_data_wechat")
IMG_URL = "https://img2024.cnblogs.com/blog/2127802/202612/2127802-20261208195250682-1864655987.png"

TEST_HTML = (
    "<p>这是一段用于验证的测试段落。</p>"
    "<p><strong>加粗文字</strong> 与 <code>inline code</code>。</p>"
    "<h2>测试小标题</h2>"
    "<ul><li>列表项一</li><li>列表项二</li></ul>"
    f'<p><img src="{IMG_URL}" alt="test"></p>'
)

READ_STATE_JS = r"""() => {
    const pms = [...document.querySelectorAll('div.ProseMirror[contenteditable="true"]')];
    const info = pms.map((el, i) => ({
        i,
        placeholder: el.getAttribute('data-placeholder'),
        hasBodyPlaceholder: !!el.querySelector('.editor_content_placeholder'),
        textLen: (el.textContent || '').length,
        textHead: (el.innerText || '').slice(0, 120),
        imgs: [...el.querySelectorAll('img')].map(x => x.getAttribute('src')).slice(0, 8),
        htmlHead: (el.innerHTML || '').slice(0, 400),
    }));
    const t = document.body.innerText || '';
    const btn = document.querySelector('#js_send button.mass_send, button.mass_send');
    return {
        url: location.href,
        titleTextarea: (document.querySelector('textarea#title') || {}).value,
        author: (document.querySelector('input#author') || {}).value,
        digest: (document.querySelector('textarea#js_description') || {}).value,
        prosemirrors: info,
        counter: (t.match(/\d+\/64/) || [''])[0],
        bodyCount: (t.match(/正文字数\s*\d+/) || [''])[0],
        digestCount: (t.match(/\d+\/120/) || [''])[0],
        publishDisabled: btn ? !!btn.disabled : null,
        publishClass: btn ? (btn.className || '') : null,
        bodyTextTail: t.slice(-1200),
    };
}
"""

DUMP_DIALOG_JS = r"""() => {
    const vis = el => {
        const r = el.getBoundingClientRect();
        const s = getComputedStyle(el);
        return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none';
    };
    const sels = '.weui-desktop-dialog, .dialog, [role="dialog"], .modal, .popover, .weui-desktop-dialog__wrp, .js_pic_dialog, .editor_image_dialog';
    const dialogs = [...document.querySelectorAll(sels)].filter(vis).map(el => ({
        tag: el.tagName.toLowerCase(), cls: String(el.className).slice(0, 200), id: el.id,
        text: (el.innerText || '').slice(0, 900),
        outer: (el.outerHTML || '').slice(0, 900),
    }));
    const files = [...document.querySelectorAll('input[type="file"]')].map(el => ({
        outer: (el.outerHTML || '').slice(0, 300),
        parent: (el.parentElement ? el.parentElement.outerHTML : '').slice(0, 400),
        visible: vis(el),
    }));
    const buttons = [...document.querySelectorAll('button, a, span.btn, div.btn, label')]
        .filter(el => vis(el) && /上传|选择|确定|确认|取消|本地|图片库|从正文|裁剪|下一步|使用/.test(el.innerText || ''))
        .slice(0, 50)
        .map(el => ({tag: el.tagName.toLowerCase(), text: (el.innerText || '').slice(0, 60),
                     cls: String(el.className).slice(0, 140), id: el.id,
                     outer: (el.outerHTML || '').slice(0, 300)}));
    return {dialogs, files, buttons, url: location.href};
}
"""


def editor_url(args) -> str:
    if args.url:
        return args.url
    p = ROOT / "outputs" / "wechat" / "editor_url.json"
    if p.exists():
        data = json.loads(p.read_text(encoding="utf-8"))
        u = data.get("editor_url") or ""
        # 去掉过期 timestamp
        from urllib.parse import parse_qs, urlencode, urlparse, urlunparse
        pr = urlparse(u)
        q = {k: v for k, v in parse_qs(pr.query).items() if k != "timestamp"}
        return urlunparse(pr._replace(query=urlencode(q, doseq=True)))
    raise RuntimeError("缺少 --url 且未找到 editor_url.json，请先跑 wechat_probe.py 完成登录")


def paste_html(page, index: int, html: str) -> None:
    page.evaluate(
        """([idx, html]) => {
            const els = [...document.querySelectorAll('div.ProseMirror[contenteditable="true"]')];
            const el = els[idx];
            if (!el) throw new Error('ProseMirror not found at index ' + idx);
            el.focus();
            const doc = new DOMParser().parseFromString(html, 'text/html');
            const plain = doc.body.textContent || '';
            const dt = new DataTransfer();
            dt.setData('text/html', html);
            dt.setData('text/plain', plain);
            el.dispatchEvent(new ClipboardEvent('paste', {
                bubbles: true, cancelable: true, clipboardData: dt
            }));
        }""",
        [index, html],
    )


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="")
    ap.add_argument("--profile", default=os.environ.get("WECHAT_PROFILE", DEFAULT_PROFILE))
    ap.add_argument("--out", default=str(ROOT / "outputs" / "wechat"))
    ap.add_argument("--wait-img", type=int, default=12, help="外链图自动转存观察秒数")
    args = ap.parse_args()

    from playwright.sync_api import sync_playwright

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    report: dict = {"editor_url": editor_url(args), "profile": args.profile}

    with sync_playwright() as pw:
        ctx = pw.chromium.launch_persistent_context(
            user_data_dir=args.profile, headless=False, locale="zh-CN",
            viewport={"width": 1440, "height": 960},
            args=["--disable-blink-features=AutomationControlled", "--no-sandbox"],
        )
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        try:
            print("OPEN:", report["editor_url"], flush=True)
            page.goto(report["editor_url"], wait_until="domcontentloaded", timeout=90000)
            page.wait_for_timeout(9000)
            report["initial"] = page.evaluate(READ_STATE_JS)
            page.screenshot(path=str(out / "interact_01_initial.png"), full_page=True)

            # --- 1) 标题写入可见 ProseMirror，检查隐藏 textarea#title 同步 ---
            try:
                title_pm = page.locator('div.ProseMirror[data-placeholder="请在这里输入标题"]')
                title_pm.click(timeout=10000)
                page.keyboard.insert_text("测试标题ABC123")
                page.wait_for_timeout(2500)
                report["after_title"] = page.evaluate(READ_STATE_JS)
                print("TITLE_SYNC:", repr(report["after_title"]["titleTextarea"]), flush=True)
            except Exception as exc:
                report["title_error"] = str(exc)
                print("TITLE_ERR:", exc, flush=True)

            # --- 2/3) 正文 paste HTML + 外链图自动转存 ---
            try:
                body_idx = next(
                    (x["i"] for x in report["initial"]["prosemirrors"] if x["hasBodyPlaceholder"]),
                    1,
                )
                paste_html(page, body_idx, TEST_HTML)
                page.wait_for_timeout(3000)
                report["after_paste_3s"] = page.evaluate(READ_STATE_JS)
                page.wait_for_timeout(args.wait_img * 1000)
                report["after_paste_full"] = page.evaluate(READ_STATE_JS)
                imgs = report["after_paste_full"]["prosemirrors"][body_idx]["imgs"] if len(report["after_paste_full"]["prosemirrors"]) > body_idx else []
                print("BODY_IMGS:", json.dumps(imgs, ensure_ascii=False)[:500], flush=True)
                page.screenshot(path=str(out / "interact_02_pasted.png"), full_page=True)
            except Exception as exc:
                report["paste_error"] = str(exc)
                print("PASTE_ERR:", exc, flush=True)

            # --- 4a) 工具栏「图片」弹窗 ---
            try:
                pic = page.get_by_text("图片", exact=True)
                print("PIC_MATCHES:", pic.count(), flush=True)
                pic.first.click(timeout=8000)
                page.wait_for_timeout(2500)
                report["picture_dialog"] = page.evaluate(DUMP_DIALOG_JS)
                page.screenshot(path=str(out / "interact_03_picture_dialog.png"), full_page=True)
                print("PIC_DIALOGS:", len(report["picture_dialog"]["dialogs"]),
                      "FILES:", len(report["picture_dialog"]["files"]), flush=True)
                # 关闭弹窗（按 Esc），避免影响封面探测
                page.keyboard.press("Escape")
                page.wait_for_timeout(1000)
            except Exception as exc:
                report["picture_error"] = str(exc)
                print("PIC_ERR:", exc, flush=True)

            # --- 4b) 封面弹窗 ---
            try:
                cover = page.get_by_text("拖拽或选择封面", exact=True)
                print("COVER_MATCHES:", cover.count(), flush=True)
                cover.first.click(timeout=8000)
                page.wait_for_timeout(3000)
                report["cover_dialog"] = page.evaluate(DUMP_DIALOG_JS)
                page.screenshot(path=str(out / "interact_04_cover_dialog.png"), full_page=True)
                print("COVER_DIALOGS:", len(report["cover_dialog"]["dialogs"]),
                      "FILES:", len(report["cover_dialog"]["files"]), flush=True)
            except Exception as exc:
                report["cover_error"] = str(exc)
                print("COVER_ERR:", exc, flush=True)

            report["final"] = page.evaluate(READ_STATE_JS)
            path = out / "interact_probe.json"
            path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
            print("JSON:", path, flush=True)
            return 0
        finally:
            ctx.close()


if __name__ == "__main__":
    import sys
    sys.exit(main())
