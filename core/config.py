"""
集中式配置 — 统一加载 .env、读取环境变量与安全开关。
所有模块都从这里取配置，避免在多处重复解析 .env。
"""

import os
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
ENV_PATH = PROJECT_ROOT / ".env"

_loaded = False


def load_env() -> None:
    """把 .env 读进 os.environ（不覆盖已存在的变量）。幂等。"""
    global _loaded
    if _loaded:
        return
    if ENV_PATH.exists():
        for raw in ENV_PATH.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            os.environ.setdefault(key.strip(), val.strip())
    _loaded = True


def get(name: str, default: str = "") -> str:
    """读取环境变量（确保 .env 已加载）。"""
    load_env()
    return os.environ.get(name, default)


def get_bool(name: str, default: bool = False) -> bool:
    """读取布尔型开关：1/true/yes/on 视为真。"""
    val = get(name, "").strip().lower()
    if not val:
        return default
    return val in ("1", "true", "yes", "on")


# ── 安全开关（默认全部为最保守值）──────────────────────────
def allow_auto_pr() -> bool:
    """是否允许 Agent 自动向外部仓库提交 PR（默认禁止，防止刷垃圾 PR 被封号）。"""
    return get_bool("ALLOW_AUTO_PR", False)


def allow_auto_register() -> bool:
    """是否允许 Agent 自动注册第三方平台账号（默认禁止，多数平台 ToS 不允许）。"""
    return get_bool("ALLOW_AUTO_REGISTER", False)


def allow_shell() -> bool:
    """是否允许 Agent 执行任意 shell 命令（默认禁止，风险高）。"""
    return get_bool("ALLOW_SHELL", False)
