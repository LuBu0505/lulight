"""桌面 UI 与 Harness 之间的轻量 JSON 桥接层。

所有命令往 stdout 打印一个 JSON 对象，供 WinForms 端解析。
"""
from __future__ import annotations

import json
import os
import shutil
import sys
from datetime import datetime
from pathlib import Path

from .config import DEFAULTS, ROOT, load_config, resolve_path
from .state import load_state


def _emit(data: object) -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps(data, ensure_ascii=False))


def _config_path() -> Path:
    return ROOT / "config" / "config.yaml"


def cmd_config() -> None:
    try:
        _emit({"ok": True, "config": load_config()})
    except Exception as exc:
        _emit({"ok": False, "error": f"{type(exc).__name__}: {exc}"})


def _validate(payload: dict) -> str:
    if not isinstance(payload, dict):
        return "配置必须是对象"
    platforms = payload.get("platforms")
    if not isinstance(platforms, list) or not platforms:
        return "platforms 不能为空"
    allowed = set(DEFAULTS["platforms"])
    if any(p not in allowed for p in platforms):
        return f"platforms 只能选 {','.join(sorted(allowed))}"
    if payload.get("mode") not in ("draft", "publish"):
        return "mode 只能是 draft 或 publish"
    for key in ("per_platform_timeout", "login_wait", "retry"):
        try:
            if int(payload.get(key, -1)) < 0:
                return f"{key} 不能为负数"
        except (TypeError, ValueError):
            return f"{key} 必须是整数"
    llm = payload.get("llm") or {}
    if not isinstance(llm, dict):
        return "llm 必须是对象"
    base_url = str(llm.get("base_url", ""))
    if llm.get("enabled") and not base_url.startswith(("http://", "https://")):
        return "llm.base_url 需要以 http:// 或 https:// 开头"
    if not str(llm.get("api_key_env", "")).strip():
        return "llm.api_key_env 不能为空"
    for key in ("timeout", "title_max_len", "abstract_max_len"):
        try:
            if int(llm.get(key, -1)) <= 0:
                return f"llm.{key} 必须大于 0"
        except (TypeError, ValueError):
            return f"llm.{key} 必须是整数"
    return ""


def cmd_config_save(payload_file: str) -> None:
    path = _config_path()
    try:
        payload = json.loads(Path(payload_file).read_text(encoding="utf-8"))
    except Exception as exc:
        _emit({"ok": False, "error": f"读取配置内容失败: {exc}"})
        return
    error = _validate(payload)
    if error:
        _emit({"ok": False, "error": error})
        return
    try:
        raw = {}
        if path.exists():
            import yaml

            raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        if not isinstance(raw, dict):
            raw = {}
        backup = ""
        if path.exists():
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            backup_path = path.with_name(path.name + f".bak-{stamp}")
            shutil.copy2(path, backup_path)
            backup = str(backup_path)
        raw["harness"] = payload
        import yaml

        path.write_text(
            yaml.safe_dump(raw, allow_unicode=True, sort_keys=False, default_flow_style=False),
            encoding="utf-8",
        )
        _emit({"ok": True, "backup": backup, "path": str(path)})
    except Exception as exc:
        _emit({"ok": False, "error": f"{type(exc).__name__}: {exc}"})


def _rows_from_state() -> list[dict]:
    cfg = load_config()
    ledger = load_state(resolve_path(cfg["state_file"]))
    rows: list[dict] = []
    for rec in ledger.get("records", {}).values():
        for platform, entry in rec.get("platforms", {}).items():
            rows.append({
                "source": rec.get("source", ""),
                "title": rec.get("title", ""),
                "platform": platform,
                "status": entry.get("status", ""),
                "url": entry.get("url", ""),
                "attempts": entry.get("attempts", 0),
                "last_run": entry.get("last_run", ""),
                "error": entry.get("error", ""),
                "report": entry.get("report", ""),
                "mode": entry.get("mode", ""),
            })
    rows.sort(key=lambda r: (r["last_run"], r["platform"]), reverse=True)
    return rows


def cmd_state() -> None:
    try:
        _emit({"ok": True, "rows": _rows_from_state()})
    except Exception as exc:
        _emit({"ok": False, "error": f"{type(exc).__name__}: {exc}"})


def cmd_runs() -> None:
    try:
        cfg = load_config()
        report_dir = resolve_path(cfg["report_dir"])
        runs = []
        if report_dir.is_dir():
            for folder in sorted(report_dir.glob("run-*"), reverse=True):
                if not folder.is_dir():
                    continue
                logs = sorted(p.name for p in folder.glob("*.log"))
                runs.append({
                    "name": folder.name,
                    "path": str(folder),
                    "report": str(folder / "run.md"),
                    "has_report": (folder / "run.md").exists(),
                    "logs": logs,
                })
        _emit({"ok": True, "runs": runs})
    except Exception as exc:
        _emit({"ok": False, "error": f"{type(exc).__name__}: {exc}"})


def cmd_log(run_path: str, platform: str, keyword: str) -> None:
    try:
        folder = Path(run_path)
        if platform and platform != "all":
            files = [folder / f"{platform}.log"]
            if platform == "report":
                files = [folder / "run.md"]
        else:
            files = [folder / "run.md"] + sorted(folder.glob("*.log"))
        chunks: list[str] = []
        for file in files:
            if not file.exists():
                continue
            content = file.read_text(encoding="utf-8", errors="replace")
            if keyword:
                lowered = keyword.lower()
                hits = [line for line in content.splitlines() if lowered in line.lower()]
                content = "\n".join(hits)
            if content.strip():
                chunks.append(f"===== {file.name} =====\n{content}")
        _emit({"ok": True, "content": "\n\n".join(chunks)})
    except Exception as exc:
        _emit({"ok": False, "error": f"{type(exc).__name__}: {exc}"})


def cmd_open(target: str) -> None:
    try:
        path = Path(target)
        if not path.exists():
            _emit({"ok": False, "error": "路径不存在"})
            return
        os.startfile(str(path))  # noqa: S606 - 用户在本机主动点击打开
        _emit({"ok": True})
    except Exception as exc:
        _emit({"ok": False, "error": f"{type(exc).__name__}: {exc}"})


def cmd_python() -> None:
    _emit({"ok": True, "python": sys.executable})


def main(argv: list[str] | None = None) -> int:
    args = list(argv if argv is not None else sys.argv[1:])
    if not args:
        _emit({"ok": False, "error": "缺少命令"})
        return 2
    command = args[0]
    try:
        if command == "config":
            cmd_config()
        elif command == "config-save":
            cmd_config_save(args[1])
        elif command == "state":
            cmd_state()
        elif command == "runs":
            cmd_runs()
        elif command == "log":
            cmd_log(args[1], args[2] if len(args) > 2 else "all", args[3] if len(args) > 3 else "")
        elif command == "open":
            cmd_open(args[1])
        elif command == "python":
            cmd_python()
        else:
            _emit({"ok": False, "error": f"未知命令: {command}"})
            return 2
    except IndexError:
        _emit({"ok": False, "error": "参数不足"})
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
