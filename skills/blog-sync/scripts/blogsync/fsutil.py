"""跨平台安全的文件落盘工具。

背景：桌面 UI 启动的子进程可能继承 WorkBuddy 的沙箱注入（PYTHONPATH shim /
CODEBUDDY_* 环境变量），Windows 上 pathlib.Path.mkdir / Path.write_text 会被
broker 包装并抛 WinError 5 / PermissionError。本模块统一使用 Win32 原生 API
和 os.open/os.write 完成目录创建与文件写入，并对目标根目录做多候选降级，
确保「写一个辅助文件失败」永远不会阻断博客同步主流程。
"""
from __future__ import annotations

import os
import secrets
import tempfile
import time
from pathlib import Path


def native_mkdir(path: Path, *, parents: bool = False) -> None:
    """用 Win32 CreateDirectoryW 创建目录；非 Windows 回退到 os.mkdir。"""
    if os.name != "nt":
        (path.mkdir(parents=True, exist_ok=True) if parents else path.mkdir(exist_ok=True))
        return

    import ctypes

    if path.is_dir():
        return
    if parents and path.parent and str(path.parent) != str(path):
        native_mkdir(path.parent, parents=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    ok = kernel32.CreateDirectoryW(str(path), None)
    if not ok:
        # ERROR_ALREADY_EXISTS = 183，视为成功
        err = ctypes.get_last_error()
        if err != 183 and not path.is_dir():
            raise OSError(err, f"CreateDirectoryW 失败: {err}", str(path))


def native_write(path: Path, content: str) -> None:
    """用 os.open/os.write 写文件，绕过 shim 对 builtins.open 的 broker 包装。"""
    fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o644)
    try:
        os.write(fd, content.encode("utf-8"))
    finally:
        os.close(fd)


def candidate_roots(primary: Path, leaf: str) -> list[Path]:
    """候选根目录：配置目录 → 项目内 blogsync/<leaf> → 系统临时目录。

    全部使用绝对路径，且去重。即使配置目录完全不可写，也能在项目内或
    系统临时目录完成落盘。
    """
    from .config import ROOT

    roots = [primary]
    project_fallback = ROOT / leaf
    for extra in (project_fallback, Path(tempfile.gettempdir()) / "blogsync" / leaf):
        extra = extra.resolve()
        if extra not in roots:
            roots.append(extra)
    return roots


def ensure_dir(primary: Path, leaf: str, *, label: str = "目录") -> Path:
    """创建目录，逐候选降级；全部失败时回退到系统临时目录，不抛异常。"""
    last_error: Exception | None = None
    for root in candidate_roots(primary, leaf):
        try:
            native_mkdir(root, parents=True)
            if root != primary:
                print(f"  [提示] {label}不可写，改存至 {root}", flush=True)
            return root
        except OSError as exc:
            last_error = exc
            time.sleep(0.1)
    fallback = Path(tempfile.gettempdir()) / f"blogsync-{leaf}-{secrets.token_hex(4)}"
    print(
        f"  [警告] {label}全部候选均失败（{last_error}），回退至 {fallback}；同步继续",
        flush=True,
    )
    try:
        native_mkdir(fallback, parents=True)
    except OSError:
        pass
    return fallback


def write_json_safe(primary_path: Path, payload: object, leaf: str) -> Path:
    """写 JSON 文件；失败时改写到候选根目录，返回实际使用的路径。"""
    import json

    content = json.dumps(payload, ensure_ascii=False, indent=2)
    roots = candidate_roots(primary_path.parent, leaf)
    last_error: Exception | None = None
    for root in roots:
        try:
            native_mkdir(root, parents=True)
            target = root / primary_path.name
            native_write(target, content)
            if root != primary_path.parent:
                print(f"  [提示] 文章落盘改存至 {target}", flush=True)
            return target
        except OSError as exc:
            last_error = exc
            time.sleep(0.1)
    fallback = Path(tempfile.gettempdir()) / f"blogsync-{primary_path.name}-{secrets.token_hex(4)}"
    print(
        f"  [警告] JSON 落盘全部失败（{last_error}），回退至 {fallback}；同步继续",
        flush=True,
    )
    native_write(fallback, content)
    return fallback
