#!/usr/bin/env python3
"""
GB10 Self-Survival Agent
Main entry point. Run directly on your Mac to test.

用法:
  python -m agent.main run --cycles 3        # 跑自主循环（默认命令）
  python -m agent.main status                # 查看账本与统计
  python -m agent.main confirm-income        # 人工确认一笔真实到账收入
"""

import os
import sys
import asyncio
import argparse

# Make sure we can import from project root
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.config import load_env
load_env()

from core.llm import LLMError
from agent.graph import SurvivalGraph


def check_env():
    """Verify required environment variables.
    Only require DEEPSEEK_API_KEY if not using Ollama fallback.
    """
    from core.llm import _using_ollama
    if _using_ollama():
        return True
    api_key = os.environ.get("DEEPSEEK_API_KEY", "")
    if not api_key:
        print("=" * 60)
        print("⚠️  DEEPSEEK_API_KEY 未设置！")
        print()
        print("  设置方法:")
        print("  export DEEPSEEK_API_KEY='your-key-here'")
        print()
        print("  或写入 .env 文件:")
        print("  echo 'DEEPSEEK_API_KEY=your-key' >> .env")
        print()
        print("  没有 Key 时会自动降级到本地 Ollama (需先安装并拉取模型)。")
        print("=" * 60)
        return False
    return True


def _db_path() -> str:
    return os.environ.get(
        "SURVIVAL_DB_PATH",
        os.path.join(os.path.dirname(os.path.dirname(__file__)), "data", "survival.db"),
    )


def cmd_status():
    """打印当前账本与运行统计。"""
    from core.memory import init_db, get_summary
    init_db()
    s = get_summary()
    print("📊 GB10 Survival Agent — 账本")
    print("=" * 40)
    print(f"  当前余额:       ¥{s['balance']}")
    print(f"  累计收入(确认): ¥{s['total_earned']}")
    print(f"  累计支出:       ¥{s['total_lost']}")
    print(f"  发现的机会:     {s['opportunities_found']}")
    print(f"  完成的机会:     {s['opportunities_done']}")
    print(f"  交易笔数:       {s['transactions']}")
    print(f"  骗局特征库:     {s['scam_patterns']}")
    print(f"  学习记录:       {s['learnings']}")
    print("=" * 40)
    print("提示: 收入只有在你用 `confirm-income` 人工确认后才会入账。")


def cmd_deliverables():
    """列出已产出、待发布的可交付物。"""
    from core.memory import init_db, list_deliverables
    init_db()
    items = list_deliverables()
    if not items:
        print("还没有产出任何可交付物。先跑: python -m agent.main run --cycles 1")
        return
    print(f"📦 可交付物 ({len(items)} 个)")
    print("=" * 60)
    for d in items:
        flag = {"ready_to_publish": "🟡待发布", "published": "🔵已发布", "paid": "🟢已收款"}.get(d["status"], d["status"])
        print(f"  #{d['id']} [{d['kind']}] {flag}  {d['title']}")
        print(f"      平台: {d['platforms'] or '掘金/CSDN'}   预估: {d['est_value'] or '—'}")
        print(f"      目录: {d['path']}")
    print("=" * 60)
    print("发布后标记: python -m agent.main mark-published --id <ID>")
    print("收款后入账: python -m agent.main confirm-income --amount <金额> --note <说明>")


def cmd_mark_published(deliverable_id: int):
    from core.memory import init_db, set_deliverable_status
    init_db()
    set_deliverable_status(deliverable_id, "published")
    print(f"✅ 已把交付物 #{deliverable_id} 标记为 published")


def cmd_confirm_income(amount: float, note: str):
    """人工确认一笔真实到账的收入，记入账本。"""
    from core.memory import init_db, log_transaction, get_balance
    if amount <= 0:
        print("❌ 金额必须大于 0")
        sys.exit(1)
    init_db()
    log_transaction(
        opportunity_id=None,
        tx_type="income",
        amount=amount,
        platform="manual_confirm",
        counterparty="human_verified",
        description=note or "人工确认收入",
    )
    print(f"✅ 已入账 ¥{amount}（{note or '人工确认收入'}）")
    print(f"   当前余额: ¥{get_balance()}")


async def cmd_run(args):
    if not check_env():
        sys.exit(1)

    if args.reset_db:
        db_path = _db_path()
        if os.path.exists(db_path):
            os.remove(db_path)
            print(f"[Main] 数据库已重置: {db_path}")

    headless = not args.headed
    print(f"🚀 GB10 Self-Survival Agent 启动")
    print(f"   模式: {'有头' if not headless else '无头'}浏览器")
    print(f"   循环数: {args.cycles}")
    from core.llm import _using_ollama
    print(f"   LLM: {'本地 Ollama' if _using_ollama() else 'DeepSeek API'}")
    print()

    graph = SurvivalGraph()
    graph.browser.headless = headless

    try:
        await graph.run(max_cycles=args.cycles)
    except LLMError as e:
        print(f"\n❌ LLM 错误: {e}")
        print("   请检查 DEEPSEEK_API_KEY 是否正确，或本地 Ollama 是否在运行")
        sys.exit(1)
    except KeyboardInterrupt:
        print("\n\n⏹️  用户中断")
    except Exception as e:
        print(f"\n❌ 运行出错: {e}")
        import traceback
        traceback.print_exc()
        sys.exit(1)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="GB10 Self-Survival Agent")
    sub = parser.add_subparsers(dest="command")

    p_run = sub.add_parser("run", help="跑自主循环（默认）")
    p_run.add_argument("--cycles", type=int, default=3,
                       help="discover→evaluate→execute→reflect 循环数 (默认 3)")
    p_run.add_argument("--headed", action="store_true",
                       help="显示浏览器窗口（调试模式）")
    p_run.add_argument("--resume", action="store_true", help="从暂停状态恢复")
    p_run.add_argument("--reset-db", action="store_true", help="重置数据库重新开始")

    sub.add_parser("status", help="查看账本与统计")
    sub.add_parser("deliverables", help="列出已产出待发布的可交付物")

    p_pub = sub.add_parser("mark-published", help="把某个交付物标记为已发布")
    p_pub.add_argument("--id", type=int, required=True, help="交付物 ID")

    p_inc = sub.add_parser("confirm-income", help="人工确认一笔真实到账收入")
    p_inc.add_argument("--amount", type=float, required=True, help="到账金额（元）")
    p_inc.add_argument("--note", type=str, default="", help="说明（来源/客户等）")

    return parser


def main():
    parser = build_parser()
    # 兼容旧用法：无子命令或直接 --cycles 时默认走 run
    argv = sys.argv[1:]
    if not argv or argv[0].startswith("-"):
        argv = ["run"] + argv
    args = parser.parse_args(argv)

    if args.command == "status":
        cmd_status()
    elif args.command == "deliverables":
        cmd_deliverables()
    elif args.command == "mark-published":
        cmd_mark_published(args.id)
    elif args.command == "confirm-income":
        cmd_confirm_income(args.amount, args.note)
    else:  # run
        asyncio.run(cmd_run(args))


if __name__ == "__main__":
    main()
