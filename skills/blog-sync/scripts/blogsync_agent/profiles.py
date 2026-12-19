"""为并行发布准备每个平台的独立浏览器 profile。

只复制登录态相关的必要数据，跳过缓存目录；已存在则复用，
避免每次夜间任务都复制数百 MB。
"""
from __future__ import annotations

import shutil
from pathlib import Path

from blogsync.config import ROOT

from .registry import PLATFORMS

BASE_PROFILES = {
    "main": ROOT / "browser_data",
    "wechat": ROOT / "browser_data_wechat",
    "github": ROOT / "browser_data_github",
}

SKIP_DIRS = {
    "Cache",
    "Code Cache",
    "GPUCache",
    "ShaderCache",
    "GrShaderCache",
    "Crashpad",
    "Crash Reports",
    "Service Worker",
    "Sessions",
    "logs",
}


def _ignore(_dir: str, names: list[str]) -> set[str]:
    skipped = set()
    for name in names:
        if name in SKIP_DIRS or name.startswith("Singleton") or name.endswith(".log"):
            skipped.add(name)
    return skipped


def prepare(platforms: list[str], profile_root: Path) -> tuple[dict, list[str]]:
    """返回 (平台 -> 环境变量覆盖, 警告列表)。"""
    envs: dict[str, str] = {}
    warnings: list[str] = []
    for platform in platforms:
        meta = PLATFORMS[platform]
        src = BASE_PROFILES[meta["profile"]]
        dst = profile_root / platform
        if not dst.exists():
            if not src.exists():
                warnings.append(f"{platform}: 源 profile 不存在 {src}")
                continue
            try:
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copytree(src, dst, ignore=_ignore, dirs_exist_ok=True)
            except (OSError, shutil.Error) as exc:
                warnings.append(f"{platform}: profile 复制失败 {exc}")
                continue
        envs[platform] = str(dst)
    return envs, warnings
