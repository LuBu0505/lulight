"""51CTO 发布器应急工具：``browser_data`` 被其它进程锁死时，创建独立 profile 副本。

背景
----
Playwright 的 ``launch_persistent_context`` 对 profile 目录是独占的。若上一次
浏览器进程残留（或有后台任务反复拉起浏览器），会报::

    TargetClosedError: ... Target page, context or browser has been closed
    [out] 已经在现有的浏览器会话中打开

Windows 下 Chromium 用命名互斥体锁 profile（没有 SingletonLock 文件可删），
必须先把持有者进程结束掉，才能复制 ``Cookies``（该文件被独占打开，
``shutil.copy2`` / ``CopyFileExW`` / SQLite 只读 / 共享读都会失败）。

做法
----
1. 用纯 Win32 API（Toolhelp 快照 + ``QueryFullProcessImageNameW``）精确找出
   **可执行文件位于 ``ms-playwright`` 目录**的 chrome.exe 并终止；
   用户自己的系统 Chrome 路径不同，绝不会误杀。
2. 把 ``browser_data`` 的关键文件复制到 ``browser_data_pub``：
   ``Local State``（含 os_crypt 主密钥）、``Default/Network/Cookies``（登录态）、
   Preferences 等。DPAPI 主密钥绑定当前用户，跨目录复制后仍可解密。
3. 校验副本里确有 51CTO Cookie。

之后发布时指定环境变量即可（发布器 ``cto51_sync.py`` 支持）::

    CTO51_PROFILE="C:/MyHomework/Study/Sync-blog/browser_data_pub" \\
        python tools/cto51_sync.py <URL>

用法::

    python tools/cto51_profile.py           # 杀占用进程 + 重建副本
    python tools/cto51_profile.py --check  # 只检查现有副本的登录态
"""

from __future__ import annotations

import argparse
import ctypes
import shutil
import sqlite3
import sys
import time
from ctypes import wintypes
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "browser_data"
DST = ROOT / "browser_data_pub"

k32 = ctypes.WinDLL("kernel32", use_last_error=True)
TH32CS_SNAPPROCESS = 0x00000002
INVALID = ctypes.c_void_p(-1).value
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
PROCESS_TERMINATE = 0x0001


class PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.POINTER(wintypes.ULONG)),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", ctypes.c_long),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", wintypes.WCHAR * 260),
    ]


k32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
k32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
k32.Process32FirstW.restype = wintypes.BOOL
k32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
k32.Process32NextW.restype = wintypes.BOOL
k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
k32.OpenProcess.restype = wintypes.HANDLE
k32.QueryFullProcessImageNameW.argtypes = [
    wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)
]
k32.QueryFullProcessImageNameW.restype = wintypes.BOOL
k32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
k32.TerminateProcess.restype = wintypes.BOOL
k32.CloseHandle.argtypes = [wintypes.HANDLE]
k32.CloseHandle.restype = wintypes.BOOL


def _chrome_pids() -> list[int]:
    snap = k32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if snap == INVALID or not snap:
        return []
    out: list[int] = []
    try:
        entry = PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        ok = k32.Process32FirstW(snap, ctypes.byref(entry))
        while ok:
            if (entry.szExeFile or "").lower() == "chrome.exe":
                out.append(entry.th32ProcessID)
            ok = k32.Process32NextW(snap, ctypes.byref(entry))
    finally:
        k32.CloseHandle(snap)
    return out


def _full_path(pid: int) -> str:
    h = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(1024)
        return buf.value if k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)) else ""
    finally:
        k32.CloseHandle(h)


def _kill(pid: int) -> bool:
    h = k32.OpenProcess(PROCESS_TERMINATE, False, pid)
    if not h:
        return False
    try:
        return bool(k32.TerminateProcess(h, 1))
    finally:
        k32.CloseHandle(h)


def kill_playwright_holders() -> tuple[int, int]:
    """只杀 ms-playwright 路径下的 chrome.exe，返回 (目标数, 成功数)。"""
    targets = [pid for pid in _chrome_pids() if "ms-playwright" in _full_path(pid).lower()]
    killed = sum(1 for pid in targets if _kill(pid))
    return len(targets), killed


def _copy(src: Path, dst: Path) -> int:
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(str(src), str(dst))
    return dst.stat().st_size


COOKIE_SRC = SRC / "Default" / "Network" / "Cookies"
COOKIE_DST = DST / "Default" / "Network" / "Cookies"

OTHER_FILES = [
    "Local State",
    "First Run",
    "Last Version",
    "Default/Preferences",
    "Default/Secure Preferences",
    "Default/Login Data",
]


def check() -> int:
    if not COOKIE_DST.exists():
        print("副本不存在或缺少 Cookies:", COOKIE_DST)
        return 0
    con = sqlite3.connect(f"file:{COOKIE_DST}?mode=ro", uri=True)
    rows = list(con.execute("select host_key, name from cookies where host_key like '%51cto%'"))
    con.close()
    print(f"副本: {DST}")
    print(f"51CTO Cookie 行数: {len(rows)}")
    print("域名:", sorted({r[0] for r in rows}))
    return len(rows)


def build() -> bool:
    if not COOKIE_SRC.exists():
        print("源 Cookies 不存在:", COOKIE_SRC)
        return False
    for attempt in range(1, 15):
        total, killed = kill_playwright_holders()
        time.sleep(0.3)
        try:
            size = _copy(COOKIE_SRC, COOKIE_DST)
            print(f"COOKIES_OK attempt={attempt} targets={total} killed={killed} size={size}")
            break
        except Exception as exc:
            print(f"  retry {attempt}: {type(exc).__name__}: {exc}")
    else:
        print("FAILED: 无法复制 Cookies（可能仍有进程独占）")
        return False

    for rel in OTHER_FILES:
        src = SRC / rel
        if src.exists():
            try:
                _copy(src, DST / rel)
            except Exception as exc:
                print(f"  warn {rel}: {exc}")
    return check() > 0


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="browser_data 被占用时创建独立 profile 副本")
    ap.add_argument("--check", action="store_true", help="只检查现有副本登录态")
    args = ap.parse_args(argv)
    if args.check:
        return 0 if check() else 1
    ok = build()
    if ok:
        print("\n发布时设置环境变量：")
        print(f'  CTO51_PROFILE="{DST.as_posix()}"')
        print("  python tools/cto51_sync.py <博客园URL>")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
