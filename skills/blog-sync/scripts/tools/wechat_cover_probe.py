"""微信公众号「封面」设置流程探针（只读验证，绝不点击「发表」）。

目标：找出最省事的自动设封面路径。优先「从正文选择」（正文图片已自动转存到 mmbiz 图床），
失败再回退「本地上传」。逐步骤 dump 弹窗/按钮，输出 JSON + 截图供 wechat_sync.py 复用。

用法:
    python tools/wechat_cover_probe.py [--url URL] [--profile PATH] [--out DIR]
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlparse, urlunparse

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_PROFILE = str(ROOT / "browser_data_wechat")
IMG_URL = "https://img2024.cnblogs.com/blog/2127802/202612/2127802-20261208195250682-1864655987.png"

BROAD_DUMP_JS = r"""() => {
    const vis = el => {
        const r = el.getBoundingClientRect();
        const s = getComputedStyle(el);
        return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none';
    };
    const overlays = [...document.querySelectorAll(
        '.weui-desktop-dialog, .weui-desktop-dialog__wrp, [class*="dialog"], [class*="popup"], '
        + '[class*="modal"], [class*="pop-opr"], [class*="crop"], [class*="cover"], [role="dialog"]'
    )].filter(vis).slice(0, 30).map(el => ({
        tag: el.tagName.toLowerCase(), cls: String(el.className).slice(0, 180), id: el.id,
        text: (el.innerText || '').slice(0, 600),
        outer: (el.outerHTML || '').slice(0, 700),
    }));
    const buttons = [...document.querySelectorAll('button, a, span.btn, div.btn, label, li, div[role="button"]')]
        .filter(el => vis(el) && /确定|完成|使用|下一步|裁剪|选择|上传|封面|取消|保存/.test((el.innerText || '').slice(0, 60)))
        .slice(0, 60)
        .map(el => ({tag: el.tagName.toLowerCase(), text: (el.innerText || '').trim().slice(0, 60),
                     cls: String(el.className).slice(0, 150), id: el.id,
                     outer: (el.outerHTML || '').slice(0, 350)}));
    const imgs = [...document.querySelectorAll('img')]
        .filter(el => vis(el) && (el.getAttribute('src') || '').includes('mmbiz'))
        .slice(0, 20)
        .map(el => ({src: (el.getAttribute('src') || '').slice(0, 160),
                     cls: String(el.className).slice(0, 120),
                     parentCls: String(el.parentElement ? el.parentElement.className : '').slice(0, 120)}));
    const files = [...document.querySelectorAll('input[type="file"]')].map(el => ({
        visible: vis(el), parent: (el.parentElement ? el.parentElement.outerHTML : '').slice(0, 350)
    }));
    const coverArea = [...document.querySelectorAll('[class*="cover"], [class*="share"]')]
        .filter(vis).slice(0, 12)
        .map(el => ({cls: String(el.className).slice(0, 150), text: (el.innerText || '').slice(0, 120),
                     outer: (el.outerHTML || '').slice(0, 400)}));
    return {url: location.href, overlays, buttons, imgs, files, coverArea,
            bodyTextTail: (document.body.innerText || '').slice(-1500)};
}
"""

PASTE_JS = r"""([html]) => {
    const els = [...document.querySelectorAll('div.ProseMirror[contenteditable="true"]')];
    const el = els.find(e => !!e.querySelector('.editor_content_placeholder')) || els[1];
    if (!el) throw new Error('body ProseMirror not found');
    el.focus();
    const doc = new DOMParser().parseFromString(html, 'text/html');
    const dt = new DataTransfer();
    dt.setData('text/html', html);
    dt.setData('text/plain', doc.body.textContent || '');
    el.dispatchEvent(new ClipboardEvent('paste', {bubbles: true, cancelable: true, clipboardData: dt}));
}
"""


def editor_url(args) -> str:
    if args.url:
        return args.url
    p = ROOT / "outputs" / "wechat" / "editor_url.json"
    data = json.loads(p.read_text(encoding="utf-8"))
    u = data.get("editor_url") or ""
    pr = urlparse(u)
    q = {k: v for k, v in parse_qs(pr.query).items() if k != "timestamp"}
    return urlunparse(pr._replace(query=urlencode(q, doseq=True)))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="")
    ap.add_argument("--profile", default=os.environ.get("WECHAT_PROFILE", DEFAULT_PROFILE))
    ap.add_argument("--out", default=str(ROOT / "outputs" / "wechat"))
    ap.add_argument("--wait-img", type=int, default=12)
    args = ap.parse_args()

    from playwright.sync_api import sync_playwright

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    report: dict = {"editor_url": editor_url(args)}
    html = (f'<p>封面流程验证段落。</p><p><img src="{IMG_URL}" alt="cover-test"></p>')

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

            page.evaluate(PASTE_JS, [html])
            page.wait_for_timeout(args.wait_img * 1000)
            report["step1_pasted"] = page.evaluate(
                """() => [...document.querySelectorAll('div.ProseMirror img')].map(i => i.getAttribute('src'))"""
            )
            print("STEP1 imgs:", json.dumps(report["step1_pasted"], ensure_ascii=False)[:400], flush=True)

            # 菜单需要真实鼠标事件才会展开（DOM .click() 不触发）；用真实 Playwright 点击
            try:
                page.locator('span.js_share_type_none_image').click(timeout=10000)
            except Exception:
                page.get_by_text("拖拽或选择封面", exact=True).first.click(timeout=10000)
            page.wait_for_timeout(1800)
            report["step2_menu"] = page.evaluate(BROAD_DUMP_JS)
            # 不要在这里 full_page 截图：滚动会让 hover 浮层收起

            # 优先：从正文选择。用 DOM 原生 .click() 绕过 Playwright 对 hover 浮层的可见性判定
            clicked = page.evaluate("""() => {
                const as = [...document.querySelectorAll('a.js_selectCoverFromContent')];
                const a = as.find(el => {
                    const r = el.getBoundingClientRect();
                    const s = getComputedStyle(el);
                    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none';
                });
                if (!a) return false;
                a.click();
                return true;
            }""")
            print("FROM_CONTENT clicked:", clicked, flush=True)
            page.screenshot(path=str(out / "cover_02_menu.png"), full_page=True)
            if clicked:
                page.wait_for_timeout(3000)
                report["step3_from_content"] = page.evaluate(BROAD_DUMP_JS)
                page.screenshot(path=str(out / "cover_03_from_content.png"), full_page=True)
                print("STEP3 overlays:", len(report["step3_from_content"]["overlays"]), flush=True)

                detail_js = r"""() => {
                    const dlg = document.querySelector('.weui-desktop-dialog_img-picker')
                        || document.querySelector('.weui-desktop-dialog');
                    if (!dlg) return {found: false, outer: '', nodes: []};
                    const nodes = [...dlg.querySelectorAll('*')].map(el => {
                        const r = el.getBoundingClientRect();
                        const s = getComputedStyle(el);
                        return {tag: el.tagName.toLowerCase(), cls: String(el.className).slice(0, 140),
                                id: el.id, src: el.getAttribute('src'),
                                bg: (s.backgroundImage || '').slice(0, 180),
                                w: Math.round(r.width), h: Math.round(r.height),
                                outer: (el.outerHTML || '').slice(0, 320)};
                    }).filter(x => x.w > 30 && x.h > 30).slice(0, 45);
                    return {found: true, outer: (dlg.outerHTML || '').slice(0, 9000), nodes};
                }"""
                report["step3_detail"] = page.evaluate(detail_js)
                print("STEP3 DIALOG:", (report["step3_detail"].get("outer") or "")[:2500], flush=True)

                # 缩略图是 li.appmsg_content_img_item > span.appmsg_content_img（background-image），不是 <img>
                try:
                    page.locator('li.appmsg_content_img_item').first.click(timeout=8000)
                    picked = 'li.appmsg_content_img_item'
                except Exception:
                    picked = page.evaluate("""() => {
                        const el = document.querySelector('li.appmsg_content_img_item span.appmsg_content_img')
                            || document.querySelector('li.appmsg_content_img_item');
                        if (!el) return 'no-item';
                        el.click();
                        return 'dom-click';
                    }""")
                print("PICKED:", picked, flush=True)
                report["picked"] = picked
                page.wait_for_timeout(1500)
                report["step3_after_pick"] = page.evaluate(BROAD_DUMP_JS)
                report["next_enabled"] = page.evaluate("""() => {
                    const b = [...document.querySelectorAll('.weui-desktop-dialog__ft button')]
                        .find(x => /下一步/.test(x.innerText || ''));
                    return b ? !b.classList.contains('weui-desktop-btn_disabled') : false;
                }""")
                print("NEXT_ENABLED:", report["next_enabled"], flush=True)

                # 点「下一步」进入裁剪页
                moved = page.evaluate("""() => {
                    const b = [...document.querySelectorAll('.weui-desktop-dialog button')]
                        .find(x => /下一步/.test(x.innerText || ''));
                    if (!b) return false;
                    b.click();
                    return true;
                }""")
                print("NEXT_CLICKED:", moved, flush=True)
                page.wait_for_timeout(3500)
                report["step4_crop"] = page.evaluate(BROAD_DUMP_JS)
                report["step4_detail"] = page.evaluate(detail_js)
                print("STEP4 DIALOG:", (report["step4_detail"].get("outer") or "")[:2500], flush=True)
                page.screenshot(path=str(out / "cover_04_crop.png"), full_page=True)

                # 裁剪页确认按钮
                for label in ("确认", "确定", "完成", "使用", "保存", "提交"):
                    ok = page.evaluate("""(label) => {
                        const scope = document.querySelector('.cover-edit-dialog') || document;
                        const bs = [...scope.querySelectorAll('button')]
                            .filter(b => {
                                const r = b.getBoundingClientRect();
                                return r.width > 0 && r.height > 0 && (b.innerText || '').trim() === label;
                            });
                        if (!bs.length) return false;
                        bs[bs.length - 1].click();
                        return true;
                    }""", label)
                    if ok:
                        print("CONFIRM_CLICKED:", label, flush=True)
                        report.setdefault("clicked", []).append(label)
                        page.wait_for_timeout(3000)
                        break
                report["step5_final"] = page.evaluate(BROAD_DUMP_JS)
                report["cover_check"] = page.evaluate("""() => {
                    const area = document.querySelector('.setting-group__cover');
                    const html = area ? area.outerHTML.slice(0, 2000) : '';
                    return {html, hasImg: !!(area && area.querySelector('img')),
                            hasMmbiz: /mmbiz|qpic|qlogo/.test(html),
                            stillEmpty: /拖拽或选择封面/.test(area ? (area.innerText || '') : ''),
                            text: area ? (area.innerText || '').slice(0, 200) : ''};
                }""")
                print("COVER_CHECK:", json.dumps({k: v for k, v in report["cover_check"].items()
                                                 if k != "html"}, ensure_ascii=False), flush=True)
                page.screenshot(path=str(out / "cover_05_final.png"), full_page=True)
            else:
                report["from_content_missing"] = True

            path = out / "cover_probe.json"
            path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
            print("JSON:", path, flush=True)
            return 0
        finally:
            ctx.close()


if __name__ == "__main__":
    import sys
    sys.exit(main())
