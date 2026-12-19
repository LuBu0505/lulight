"""周期数据统计：汇总 Agent 运行报告与 harness 幂等账本。"""
from __future__ import annotations

import json
from collections import Counter
from datetime import date, datetime, timedelta
from pathlib import Path

from blogsync.fsutil import native_mkdir, native_write
from blogsync.state import SUCCESS, load_state

from .registry import PLATFORMS


def _period(period: str) -> tuple[date, date]:
    today = date.today()
    if period == "month":
        first_this = today.replace(day=1)
        end = first_this - timedelta(days=1)
        start = end.replace(day=1)
        return start, end
    start = today - timedelta(days=7)
    return start, today


def _load_runs(run_dir: Path, start: date, end: date) -> list[dict]:
    runs = []
    for path in sorted(run_dir.glob("*/run.json")):
        try:
            stamp = datetime.strptime(path.parent.name, "run-%Y%m%d-%H%M%S").date()
        except ValueError:
            try:
                stamp = datetime.fromtimestamp(path.stat().st_mtime).date()
            except OSError:
                continue
        if start <= stamp <= end:
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            runs.append({"path": str(path), "date": stamp, "rows": data if isinstance(data, list) else []})
    return runs


def _metrics(row: dict) -> dict:
    """若平台报告里带阅读/点赞/评论数则提取，否则留空。"""
    report = row.get("report") or ""
    found = {}
    if report and Path(report).exists():
        try:
            data = json.loads(Path(report).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            data = {}
        for key in ("views", "read_count", "view_count", "likes", "like_count", "comments", "comment_count"):
            if isinstance(data.get(key), (int, float)):
                found[key] = data[key]
    return found


def generate(agent_cfg: dict, period: str = "week") -> Path:
    start, end = _period(period)
    runs = _load_runs(agent_cfg["run_path"], start, end)
    rows = [row for run in runs for row in run["rows"]]

    articles = {row.get("source") for row in rows if row.get("source")}
    publish_rows = [r for r in rows if r.get("platform") in PLATFORMS]
    comment_rows = [r for r in rows if str(r.get("kind", "")) == "comment"]
    ok_rows = [r for r in publish_rows if r.get("status") in SUCCESS]
    failed_rows = [r for r in publish_rows if r.get("status") not in SUCCESS]

    by_platform = Counter(r.get("platform", "") for r in publish_rows)
    ok_platform = Counter(r.get("platform", "") for r in ok_rows)
    comment_ok = Counter(r.get("platform", "") for r in comment_rows if r.get("status") == "posted")

    state = load_state(agent_cfg["_state_path"])
    cumulative_articles = len(state.get("records", {}))
    cumulative_success = sum(
        1
        for rec in state.get("records", {}).values()
        for entry in (rec.get("platforms") or {}).values()
        if (entry or {}).get("status") in SUCCESS
    )

    label = "周报" if period == "week" else "月报"
    lines = [
        f"# 博文分身 Agent {label}",
        "",
        f"- 统计区间：{start.isoformat()} ~ {end.isoformat()}",
        f"- 生成时间：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
        f"- 区间内新文章：{len(articles)} 篇",
        f"- 发布任务：{len(publish_rows)} 项，成功 {len(ok_rows)} 项，未成功 {len(failed_rows)} 项",
        f"- 累计账本文章：{cumulative_articles} 篇，累计成功记录：{cumulative_success} 条",
        "",
        "## 各平台发布情况",
        "",
        "| 平台 | 任务数 | 成功数 | 成功率 | 评论成功 | 阅读/点赞/评论 |",
        "|---|---:|---:|---:|---:|---|",
    ]
    for key in PLATFORMS:
        total = by_platform.get(key, 0)
        if not total:
            continue
        success = ok_platform.get(key, 0)
        rate = f"{success / total * 100:.0f}%" if total else "-"
        metrics = next((_metrics(r) for r in publish_rows if r.get("platform") == key), {})
        metric_text = (
            f"阅 {metrics.get('views', metrics.get('read_count', metrics.get('view_count', '-')))} "
            f"/ 赞 {metrics.get('likes', metrics.get('like_count', '-'))} "
            f"/ 评 {metrics.get('comments', metrics.get('comment_count', '-'))}"
            if metrics else "-"
        )
        lines.append(
            f"| {PLATFORMS[key]['label']} | {total} | {success} | {rate} | "
            f"{comment_ok.get(key, 0)} | {metric_text} |"
        )

    lines += ["", "## 未成功明细", ""]
    if failed_rows:
        for row in failed_rows[:30]:
            lines.append(
                f"- {PLATFORMS.get(row.get('platform'), {}).get('label', row.get('platform', '-'))}："
                f"{row.get('status', '-')} {str(row.get('error') or '')[:120]}"
            )
    else:
        lines.append("- 无")

    lines += ["", "## 运行报告", ""]
    for run in runs:
        lines.append(f"- {run['path']}")
    lines.append("")

    out_dir = agent_cfg["run_path"].parent / "stats"
    native_mkdir(out_dir, parents=True)
    out = out_dir / f"{'week' if period == 'week' else 'month'}-{end.isoformat()}.md"
    native_write(out, "\n".join(lines))
    return out
