"""
持久化存储 — SQLite
记录：机会、交易、账本、骗局 pattern、学习经验
"""

import json
import sqlite3
import os
from datetime import datetime, timezone
from typing import Optional

DB_PATH = os.environ.get(
    "SURVIVAL_DB_PATH",
    os.path.join(os.path.dirname(os.path.dirname(__file__)), "data", "survival.db"),
)


def get_conn() -> sqlite3.Connection:
    """获取数据库连接（线程不安全，简单场景够用）"""
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


def init_db():
    """初始化数据库表结构"""
    with get_conn() as conn:
        conn.executescript("""
            -- 发现的机会
            CREATE TABLE IF NOT EXISTS opportunities (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                source      TEXT NOT NULL,       -- 来源：github / xianyu / upwork / ...
                title       TEXT NOT NULL,
                description TEXT,
                url         TEXT,
                potential_income TEXT,           -- LLM 估算的潜在收入
                risk_score  INTEGER DEFAULT 50,  -- 0-100，越高越安全
                status      TEXT DEFAULT 'pending',  -- pending | approved | rejected | done | failed
                reason      TEXT,                -- 评估理由 / 拒绝原因
                created_at  TEXT NOT NULL DEFAULT (datetime('now')),
                updated_at  TEXT NOT NULL DEFAULT (datetime('now'))
            );

            -- 已执行的交易/任务
            CREATE TABLE IF NOT EXISTS transactions (
                id              INTEGER PRIMARY KEY AUTOINCREMENT,
                opportunity_id  INTEGER REFERENCES opportunities(id),
                type            TEXT NOT NULL,   -- income / expense
                amount          REAL NOT NULL,
                currency        TEXT DEFAULT 'CNY',
                platform        TEXT,            -- 对方平台
                counterparty    TEXT,            -- 对方身份
                description     TEXT,
                status          TEXT DEFAULT 'pending',  -- pending | completed | disputed | refunded
                scam_flagged    INTEGER DEFAULT 0,       -- 是否被标记为骗局
                created_at      TEXT NOT NULL DEFAULT (datetime('now'))
            );

            -- 账本（每笔收支汇总）
            CREATE TABLE IF NOT EXISTS ledger (
                id              INTEGER PRIMARY KEY AUTOINCREMENT,
                transaction_id  INTEGER REFERENCES transactions(id),
                type            TEXT NOT NULL,   -- income / expense
                category        TEXT,            -- code_writing / design / trading / hosting / ...
                amount          REAL NOT NULL,
                balance_after   REAL,            -- 余额
                note            TEXT,
                created_at      TEXT NOT NULL DEFAULT (datetime('now'))
            );

            -- 骗局 pattern 库（自学习积累）
            CREATE TABLE IF NOT EXISTS scam_patterns (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                pattern     TEXT NOT NULL UNIQUE,   -- 骗局特征描述
                severity    TEXT DEFAULT 'medium',  -- low / medium / high / critical
                source      TEXT,                   -- 发现来源
                hits        INTEGER DEFAULT 1,      -- 命中次数
                created_at  TEXT NOT NULL DEFAULT (datetime('now'))
            );

            -- 已认证的可靠平台/客户
            CREATE TABLE IF NOT EXISTS trusted_entities (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                name        TEXT NOT NULL UNIQUE,
                entity_type TEXT NOT NULL,       -- platform / person / company
                verified_by TEXT,                -- 验证方式
                rating      INTEGER DEFAULT 3,   -- 1-5
                notes       TEXT,
                created_at  TEXT NOT NULL DEFAULT (datetime('now'))
            );

            -- Agent 学习经验
            CREATE TABLE IF NOT EXISTS learnings (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                category    TEXT NOT NULL,       -- scam / negotiation / pricing / ...
                insight     TEXT NOT NULL,
                context     TEXT,                -- 触发场景
                outcome     TEXT,                -- 结果
                created_at  TEXT NOT NULL DEFAULT (datetime('now'))
            );

            -- 系统配置（key-value）
            CREATE TABLE IF NOT EXISTS config (
                key         TEXT PRIMARY KEY,
                value       TEXT NOT NULL,
                updated_at  TEXT NOT NULL DEFAULT (datetime('now'))
            );

            -- 已产出的可交付物（文章 / 工具），等待人工发布并确认收入
            CREATE TABLE IF NOT EXISTS deliverables (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                kind        TEXT NOT NULL,       -- article / tool
                title       TEXT NOT NULL,
                path        TEXT NOT NULL,       -- 交付物目录
                platforms   TEXT,                -- 建议发布平台（逗号分隔）
                tags        TEXT,                -- 标签
                est_value   TEXT,                -- 预估价值
                summary     TEXT,
                status      TEXT DEFAULT 'ready_to_publish',  -- ready_to_publish | published | paid
                created_at  TEXT NOT NULL DEFAULT (datetime('now'))
            );
        """)

        # 插入默认配置
        defaults = {
            "balance": "0.0",             # 当前余额（元）
            "max_trade_amount": "500",     # 单笔最大交易额
            "min_risk_score": "60",        # 最低安全评分
            "survival_mode": "active",     # active / paused / learning
            "last_cycle": "",              # 上次循环时间
            "total_earned": "0.0",
            "total_lost": "0.0",
        }
        for k, v in defaults.items():
            conn.execute(
                "INSERT OR IGNORE INTO config (key, value) VALUES (?, ?)",
                (k, v),
            )


# ── 快捷操作 ──────────────────────────────────────────

def log_opportunity(source: str, title: str, description: str, url: str = "",
                    potential_income: str = "", risk_score: int = 50) -> int:
    """记录发现的机会"""
    with get_conn() as conn:
        cur = conn.execute(
            """INSERT INTO opportunities (source, title, description, url, potential_income, risk_score)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (source, title, description, url, potential_income, risk_score),
        )
        return cur.lastrowid


def log_transaction(opportunity_id: int, tx_type: str, amount: float,
                    platform: str = "", counterparty: str = "",
                    description: str = "") -> int:
    """记录交易"""
    with get_conn() as conn:
        cur = conn.execute(
            """INSERT INTO transactions (opportunity_id, type, amount, platform, counterparty, description)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (opportunity_id, tx_type, amount, platform, counterparty, description),
        )
        tx_id = cur.lastrowid

        # 自动更新账本
        balance = float(conn.execute("SELECT value FROM config WHERE key='balance'").fetchone()[0])
        if tx_type == "income":
            balance += amount
        else:
            balance -= amount
        conn.execute("UPDATE config SET value=? WHERE key='balance'", (str(balance),))
        conn.execute(
            "INSERT INTO ledger (transaction_id, type, amount, balance_after) VALUES (?, ?, ?, ?)",
            (tx_id, tx_type, amount, balance),
        )

        total_key = "total_earned" if tx_type == "income" else "total_lost"
        conn.execute(
            f"UPDATE config SET value=CAST(CAST(value AS REAL) + ? AS TEXT) WHERE key=?",
            (amount, total_key),
        )
        return tx_id


def add_scam_pattern(pattern: str, severity: str = "medium", source: str = ""):
    """添加骗局 pattern（重复则增加 hits）"""
    with get_conn() as conn:
        conn.execute(
            """INSERT INTO scam_patterns (pattern, severity, source, hits)
               VALUES (?, ?, ?, 1)
               ON CONFLICT(pattern) DO UPDATE SET hits = hits + 1""",
            (pattern, severity, source),
        )


def learn(category: str, insight: str, context: str = "", outcome: str = ""):
    """记录学习经验"""
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO learnings (category, insight, context, outcome) VALUES (?, ?, ?, ?)",
            (category, insight, context, outcome),
        )


def get_config(key: str) -> Optional[str]:
    with get_conn() as conn:
        row = conn.execute("SELECT value FROM config WHERE key=?", (key,)).fetchone()
        return row[0] if row else None


def set_config(key: str, value: str):
    with get_conn() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO config (key, value, updated_at) VALUES (?, ?, datetime('now'))",
            (key, value),
        )


def get_balance() -> float:
    return float(get_config("balance") or "0.0")


def get_summary() -> dict:
    """获取运行摘要"""
    with get_conn() as conn:
        return {
            "balance": float(conn.execute("SELECT value FROM config WHERE key='balance'").fetchone()[0]),
            "total_earned": float(conn.execute("SELECT value FROM config WHERE key='total_earned'").fetchone()[0]),
            "total_lost": float(conn.execute("SELECT value FROM config WHERE key='total_lost'").fetchone()[0]),
            "opportunities_found": conn.execute("SELECT COUNT(*) FROM opportunities").fetchone()[0],
            "opportunities_done": conn.execute("SELECT COUNT(*) FROM opportunities WHERE status='done'").fetchone()[0],
            "transactions": conn.execute("SELECT COUNT(*) FROM transactions").fetchone()[0],
            "scam_patterns": conn.execute("SELECT COUNT(*) FROM scam_patterns").fetchone()[0],
            "learnings": conn.execute("SELECT COUNT(*) FROM learnings").fetchone()[0],
        }


# ── 可交付物追踪 ──────────────────────────────────────

def log_deliverable(kind: str, title: str, path: str, platforms: str = "",
                    tags: str = "", est_value: str = "", summary: str = "") -> int:
    """记录一个产出的可交付物（状态默认 ready_to_publish）。"""
    with get_conn() as conn:
        cur = conn.execute(
            """INSERT INTO deliverables (kind, title, path, platforms, tags, est_value, summary)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (kind, title, path, platforms, tags, est_value, summary),
        )
        return cur.lastrowid


def list_deliverables(status: Optional[str] = None) -> list[dict]:
    """列出可交付物（可按状态过滤）。"""
    with get_conn() as conn:
        if status:
            rows = conn.execute(
                "SELECT * FROM deliverables WHERE status=? ORDER BY created_at DESC", (status,)
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM deliverables ORDER BY created_at DESC"
            ).fetchall()
        return [dict(r) for r in rows]


def set_deliverable_status(deliverable_id: int, status: str):
    """更新可交付物状态（ready_to_publish / published / paid）。"""
    with get_conn() as conn:
        conn.execute(
            "UPDATE deliverables SET status=? WHERE id=?", (status, deliverable_id)
        )
