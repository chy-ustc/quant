#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
xtquant 环境引导（quant_etf_rotation.miniqmt）：
- 优先使用环境变量 XTQUANT_PATH（指向包含 xtquant/ 的目录）
- 若未配置且当前环境也无法直接 import xtquant，则保持未配置，由调用方决定如何提示/失败
"""

from __future__ import annotations

import importlib.util
import os
import re
import sys
from pathlib import Path


def ensure_xtquant() -> str:
    """
    将 `XTQUANT_PATH` 指定的目录注入到 `sys.path`，以便 `import xtquant`。

    返回：实际注入的路径（未注入则返回空字符串）。
    """
    env = (os.environ.get("XTQUANT_PATH", "") or "").strip()
    if env:
        path = str(Path(env))
        if path and path not in sys.path:
            # 追加到 sys.path 末尾：避免覆盖当前 venv 中的 numpy/pandas 等依赖。
            # 部分 QMT 安装目录自带的 pandas 可能缺少依赖（如 numpy/pytz），若插到最前会导致导入失败。
            sys.path.append(path)
        return path

    if importlib.util.find_spec("xtquant") is not None:
        return ""

    # 不再写死个人电脑路径，避免仓库在其它机器上“默认失败/误导”。
    return ""


def _detect_supported_cpython_versions(xtquant_root: Path) -> list[str]:
    """
    尝试从 `xtquant/` 目录下的 .pyd 文件名推断支持的 CPython 版本（如 3.10/3.11）。

    典型文件名：IPythonApiClient.cp311-win_amd64.pyd
    """
    xtquant_dir = xtquant_root / "xtquant"
    if not xtquant_dir.is_dir():
        return []

    tags: set[str] = set()
    for pyd in xtquant_dir.glob("*.pyd"):
        m = re.search(r"\.cp(\d+)-", pyd.name)
        if m:
            tags.add(m.group(1))

    versions: list[tuple[int, int]] = []
    for tag in tags:
        if len(tag) < 2:
            continue
        try:
            major = int(tag[0])
            minor = int(tag[1:])
        except ValueError:
            continue
        if major >= 2 and minor >= 0:
            versions.append((major, minor))

    return [f"{major}.{minor}" for major, minor in sorted(set(versions))]


def import_xtdata():
    """
    导入并返回 `xtquant.xtdata` 模块。

    若无法导入，会抛出更明确的 RuntimeError（通常需要先设置 `XTQUANT_PATH`）。
    """
    ensure_xtquant()
    try:
        from xtquant import xtdata  # type: ignore[import-not-found]

        return xtdata
    except Exception as exc:  # pragma: no cover - 取决于用户环境
        env = (os.environ.get("XTQUANT_PATH", "") or "").strip()
        hint = ""
        if env:
            versions = _detect_supported_cpython_versions(Path(env))
            if versions:
                cur = f"{sys.version_info.major}.{sys.version_info.minor}"
                if cur not in versions:
                    hint = (
                        f"\n检测到当前 Python={cur}，但该 xtquant 目录仅提供 {', '.join(versions)} 的二进制扩展。"
                        f"\n请改用匹配版本的 Python（建议 3.11），并在该解释器下重建 venv/安装依赖。"
                    )
        raise RuntimeError(
            "无法导入 xtquant：请先设置环境变量 XTQUANT_PATH（指向包含 xtquant/ 的目录），或确认 xtquant 已安装在当前 Python 环境。"
            + hint
        ) from exc
