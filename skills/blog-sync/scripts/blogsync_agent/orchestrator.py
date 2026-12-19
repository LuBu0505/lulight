"""博文分身 Agent 主编排：扫描 → 预检 → 幂等预检 → 审校 → 有限重试发布 → 复核 → 评价 → 报告。"""
from __future__ import annotations

import json
import os
import random
import secrets
import time
from datetime import datetime

from blogsync.canonical import build_article, save_article
from blogsync.config import resolve_path
from blogsync.fsutil import native_mkdir, native_write
from blogsync.llm import enhance
from blogsync.state import load_state, save_state, update_result

from . import comments, idempotency, pending as queue, preflight as auth, profiles, publish, review, scanner, verify
from .registry import AMBIGUOUS, PARKED, PLATFORMS, ORDER, RETRYABLE, SUCCESS


def _run_dir(agent_cfg: dict):
    stamp = datetime.now().strftime("run-%Y%m%d-%H%M%S")
    path = agent_cfg["run_path"] / f"{stamp}-{secrets.token_hex(2)}"
    native_mkdir(path, parents=True)
    return path


def _write_report(run_dir, article, rows, review_result, auth_result):
    json_path = run_dir / "run.json"
    md_path = run_dir / "run.md"
    native_write(json_path, json.dumps(rows, ensure_ascii=False, indent=2))

    title = (article.get("enhanced") or {}).get("title", article.get("title", ""))
    lines = [
        f"# 博文分身报告：{title}",
        "",
        f"- 生成时间：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
        f"- 原文：{article.get('source', '')}",
        f"- 审校结论：{'通过' if review_result['passed'] else '阻断'}",
        f"- 审校提示：{'；'.join(review_result['warnings'][:6]) or '无'}",
        "",
        "| 类别 | 平台 | 状态 | 尝试 | 地址 / 说明 |",
        "|---|---|---|---:|---|",
    ]
    for row in rows:
        note = row.get("url") or row.get("detail") or row.get("error") or ""
        note = note.replace("|", "/").replace("\n", " ")[:160]
        label = PLATFORMS.get(row.get("platform", ""), {}).get("label", row.get("platform", "-"))
        lines.append(
            f"| {row.get('kind', 'publish')} | {label} | {row.get('status', '-')} | "
            f"{row.get('attempt', 1)} | {note} |"
        )

    invalid = [k for k, v in auth_result.items() if not v.get("ok")]
    if invalid:
        lines += ["", "## 需要人工登录", ""]
        for key in invalid:
            lines.append(
                f"- {PLATFORMS[key]['label']}：{auth_result[key].get('detail', '登录态失效')}"
            )
    lines.append("")
    native_write(md_path, "\n".join(lines))
    return md_path, json_path


def _needs_human(row: dict) -> bool:
    status = str(row.get("status") or "")
    error = str(row.get("error") or "")
    return (
        status in PARKED
        or "login" in status.lower()
        or "captcha" in status.lower()
        or any(k in error for k in ("扫码", "验证码", "滑块", "2FA", "登录超时", "需要人工"))
    )


def _backoff(agent_cfg: dict, attempt: int) -> None:
    cfg = agent_cfg.get("retry") or {}
    base = max(1, int(cfg.get("base_delay", 60)))
    ceiling = max(base, int(cfg.get("max_delay", 900)))
    jitter = max(0.0, min(0.5, float(cfg.get("jitter", 0.2))))
    delay = min(ceiling, base * (2 ** max(0, attempt - 1)))
    delay = int(delay * (1 + random.uniform(-jitter, jitter)))
    print(f"  退避 {delay}s 后重试（最多 {cfg.get('max_attempts', 2)} 次）", flush=True)
    time.sleep(max(1, delay))


def _collect_articles(agent_cfg: dict, harness_cfg: dict) -> list[dict]:
    """新文章 + 到期重试文章，按 post_id 去重。"""
    fresh = scanner.discover(agent_cfg, harness_cfg)
    retry_due = queue.due(agent_cfg)
    merged: dict[str, dict] = {}
    for item in retry_due + fresh:
        merged.setdefault(str(item["post_id"]), item)
    ordered = sorted(
        merged.values(),
        key=lambda x: (int(x["post_id"]) if str(x["post_id"]).isdigit() else 0),
        reverse=True,
    )
    limit = max(1, int(agent_cfg.get("limit", 1)))
    return ordered[:limit]


def run(
    agent_cfg: dict,
    harness_cfg: dict,
    *,
    limit: int | None = None,
    mode: str | None = None,
    platforms: list[str] | None = None,
    no_comments: bool = False,
    dry_run: bool = False,
) -> int:
    agent_cfg["_state_path"] = resolve_path(harness_cfg["state_file"])
    if limit is not None:
        agent_cfg["limit"] = limit
    if mode:
        agent_cfg["mode"] = mode

    selected = [p for p in (platforms or ORDER) if p in PLATFORMS]
    if not selected:
        print("没有可同步的平台。", flush=True)
        return 2

    lock = None
    if not dry_run:
        lock = idempotency.acquire_lock(agent_cfg)
        if lock is None:
            print("已有另一轮 Agent 正在运行，本轮退出以避免重复发布。", flush=True)
            return 0

    try:
        print("== 扫描博客园新文章与待重试队列", flush=True)
        articles = _collect_articles(agent_cfg, harness_cfg)
        if not articles:
            print("没有发现新文章或到期重试任务。", flush=True)
            return 0
        print(
            f"  发现 {len(articles)} 篇：{', '.join(a['title'] for a in articles)}",
            flush=True,
        )

        run_dir = _run_dir(agent_cfg)
        auth_result = {}
        if agent_cfg.get("preflight", True) and not dry_run:
            print("== 登录预检（失效平台立即标记，不等待）", flush=True)
            auth_result = auth.run_preflight(selected, run_dir)
            for key in selected:
                state = "OK" if auth_result[key]["ok"] else "需人工登录"
                print(f"  [{key}] {state} {auth_result[key]['detail']}", flush=True)
        else:
            auth_result = {p: {"ok": True, "detail": "预检跳过"} for p in selected}

        invalid = [p for p in selected if not auth_result.get(p, {}).get("ok")]
        if invalid:
            print("\n>>> 需要人工登录：" + ", ".join(PLATFORMS[p]["label"] for p in invalid), flush=True)
            print(">>> 这些平台本次跳过，请登录后由下次任务或单平台脚本补发。", flush=True)

        eligible = [p for p in selected if auth_result.get(p, {}).get("ok")]
        profile_env, profile_warnings = ({}, [])
        if eligible and not dry_run:
            print("== 准备独立浏览器 profile", flush=True)
            profile_env, profile_warnings = profiles.prepare(eligible, agent_cfg["profile_path"])
            for warning in profile_warnings:
                print(f"  [警告] {warning}", flush=True)

        state_path = agent_cfg["_state_path"]
        ledger = load_state(state_path)
        comment_cfg = agent_cfg.get("comment") or {}
        human_platforms: list[str] = []
        total_ok = total_fail = 0

        for article in articles:
            print(f"\n== 处理 {article['title']}", flush=True)
            canonical = build_article(article["url"], agent_cfg["article_path"])
            enhance(canonical, harness_cfg, enabled=bool((harness_cfg.get("llm") or {}).get("enabled")))
            save_article(canonical)

            review_result = review.check(canonical, canonical["enhanced"])
            print(
                f"  审校：{'通过' if review_result['passed'] else '阻断'} | "
                f"{review_result['stats']['chars']}字 {review_result['stats']['images']}图 "
                f"{review_result['stats']['code_blocks']}码块 {review_result['stats']['tables']}表",
                flush=True,
            )
            for warning in review_result["warnings"][:6]:
                print(f"    - {warning}", flush=True)

            rows: list[dict] = []
            final: dict[str, dict] = {}

            if not review_result["passed"]:
                print("  审校阻断，跳过发布：" + "；".join(review_result["blockers"]), flush=True)
                for key in selected:
                    final[key] = {
                        "kind": "publish", "source": article["url"],
                        "post_id": article["post_id"], "platform": key,
                        "title": canonical["enhanced"]["title"],
                        "status": "review_blocked", "url": "",
                        "error": "；".join(review_result["blockers"]),
                    }
                    rows.append(final[key])
            elif dry_run:
                for key in eligible:
                    final[key] = {
                        "kind": "publish", "source": article["url"],
                        "post_id": article["post_id"], "platform": key,
                        "title": canonical["enhanced"]["title"],
                        "status": "dry_run", "url": "",
                        "command": " ".join(publish.build_command(key, canonical, agent_cfg)),
                    }
                    rows.append(final[key])
            else:
                print("== 发布前幂等预检", flush=True)
                publishable = []
                for key in eligible:
                    info = idempotency.check_published(key, canonical, agent_cfg)
                    if info["published"]:
                        print(f"  [{key}] 跳过：{info['reason']} {info['url']}", flush=True)
                        final[key] = {
                            "kind": "publish", "source": article["url"],
                            "post_id": article["post_id"], "platform": key,
                            "title": canonical["enhanced"]["title"],
                            "status": "skipped_idempotent", "url": info["url"],
                            "error": "", "attempt": 0,
                        }
                        rows.append(final[key])
                    elif info["ambiguous"]:
                        print(f"  [{key}] 冻结：{info['reason']}，不自动重发", flush=True)
                        final[key] = {
                            "kind": "publish", "source": article["url"],
                            "post_id": article["post_id"], "platform": key,
                            "title": canonical["enhanced"]["title"],
                            "status": "submitted_unverified", "url": info["url"],
                            "error": "已有提交记录但无法证实，冻结待人工核对", "attempt": 0,
                        }
                        rows.append(final[key])
                    else:
                        publishable.append(key)

                publishable = [p for p in publishable if p in profile_env]
                max_attempts = max(1, int((agent_cfg.get("retry") or {}).get("max_attempts", 2)))
                envs = {}
                for key in publishable:
                    env = os.environ.copy()
                    env.update({
                        "BLOGSYNC_ARTICLE_JSON": canonical["path"],
                        "PYTHONUTF8": "1",
                        PLATFORMS[key]["env"]: profile_env[key],
                    })
                    envs[key] = env

                current = publishable
                for attempt_no in range(1, max_attempts + 1):
                    if not current:
                        break
                    print(f"  发布尝试 {attempt_no}/{max_attempts}：{len(current)} 个平台", flush=True)
                    results = publish.publish_all(current, canonical, agent_cfg, envs, run_dir)
                    for result in results:
                        key = result["platform"]
                        if result["status"] in AMBIGUOUS:
                            checked = verify.verify(key, canonical, agent_cfg, result["status"])
                            if checked["verified"]:
                                result["status"] = "published"
                                result["url"] = checked["url"]
                                result["error"] = ""
                            else:
                                result["status"] = "submitted_unverified"
                                result["error"] = checked["reason"]
                        result["attempt"] = attempt_no
                        final[key] = result
                        rows.append({**result, "kind": "publish"})
                        print(
                            f"  [{key}] {result['status']} {result.get('url', '')} "
                            f"{str(result.get('error') or '')[:120]}",
                            flush=True,
                        )
                        if _needs_human(result):
                            human_platforms.append(key)
                    retry_now = [
                        key for key, result in final.items()
                        if result.get("status") in RETRYABLE
                    ]
                    if not retry_now or attempt_no >= max_attempts:
                        break
                    _backoff(agent_cfg, attempt_no)
                    current = retry_now

                final_results = list(final.values())
                for result in final_results:
                    update_result(ledger, article["url"], result["platform"], result, agent_cfg["mode"])
                save_state(state_path, ledger)

                for result in final_results:
                    if result["status"] in SUCCESS:
                        total_ok += 1
                    else:
                        total_fail += 1

                if comment_cfg.get("enabled") and not no_comments:
                    allow = set(comment_cfg.get("platforms") or [])
                    comment_text = review.build_comment(canonical, canonical["enhanced"], review_result)
                    for result in final_results:
                        key = result["platform"]
                        if (
                            key not in allow
                            or result["status"] not in SUCCESS
                            or result["status"] == "skipped_idempotent"
                        ):
                            continue
                        outcome = comments.post_comment(
                            key,
                            result.get("url", ""),
                            comment_text,
                            profile_env.get(key, ""),
                            int(comment_cfg.get("timeout", 120)),
                        )
                        rows.append({**outcome, "kind": "comment", "source": article["url"]})
                        print(f"  [评论/{key}] {outcome['status']} {outcome['detail'][:80]}", flush=True)

            for key in invalid:
                row = {
                    "kind": "publish", "source": article["url"],
                    "post_id": article["post_id"], "platform": key,
                    "title": canonical["enhanced"]["title"],
                    "status": "need_login", "url": "",
                    "error": auth_result[key].get("detail", "登录态失效"),
                }
                rows.append(row)
                final[key] = row

            if not dry_run:
                queue.update(agent_cfg, canonical, list(final.values()), selected)

            md_path, json_path = _write_report(run_dir, canonical, rows, review_result, auth_result)
            print(f"  报告：{md_path}", flush=True)
            print(f"  明细：{json_path}", flush=True)
            scanner.mark_seen(agent_cfg, [article["post_id"]])

        print(
            f"\n== 完成：发布成功 {total_ok} 项，未成功 {total_fail} 项，"
            f"需人工登录 {len(invalid)} 个平台",
            flush=True,
        )
        if invalid:
            print(">>> 人工登录提醒：" + ", ".join(PLATFORMS[p]["label"] for p in invalid), flush=True)
        if human_platforms:
            print(
                ">>> 人工卡点提醒：" + ", ".join(sorted(set(human_platforms))) + "（浏览器已停留，请手动完成后核对）",
                flush=True,
            )
        print(f"本轮报告目录：{run_dir}", flush=True)
        return 0
    finally:
        idempotency.release_lock(lock)
