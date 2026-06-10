"""
Survival loop orchestration.
Simple async loop (no LangGraph dependency for v1).
"""

import asyncio
from datetime import datetime, timezone

from core.memory import init_db, get_conn
from .state import SurvivalState, Opportunity
from .browser import BrowserManager
from .nodes import discover_node, evaluate_node, execute_node, reflect_node


class SurvivalGraph:
    """
    Manages the discover → evaluate → execute → reflect cycle.
    Uses simple async orchestration. Can migrate to LangGraph later.
    """

    def __init__(self):
        self.state = SurvivalState()
        self.browser = BrowserManager(headless=True)
        init_db()

    async def run_cycle(self) -> str:
        """Run one full cycle. Returns 'continue', 'paused', or 'done'."""
        self.state.cycle += 1
        print(f"\n{'#'*60}")
        print(f"# CYCLE {self.state.cycle}")
        print(f"{'#'*60}")

        # 1. DISCOVER
        opportunities = await discover_node(self.state, self.browser)
        self.state.opportunities.extend(opportunities)

        # 2. EVALUATE (for each opportunity)
        for opp in self.state.opportunities:
            if opp.action == "pending":
                opp = await evaluate_node(opp)

        # 3. EXECUTE approved ones
        approved = [o for o in self.state.opportunities if o.action == "approved"]
        for opp in approved:
            result = await execute_node(self.state, self.browser, opp)
            self.state.last_action = opp.title
            self.state.last_result = result

        # 4. REFLECT
        decision = await reflect_node(self.state)

        # Save state to DB
        self._persist_state()

        print(f"\n--- Cycle {self.state.cycle} done. Decision: {decision} ---")
        return decision

    def _persist_state(self):
        """Save current state to config table."""
        with get_conn() as conn:
            conn.execute(
                "UPDATE config SET value=? WHERE key='last_cycle'",
                (datetime.now(timezone.utc).isoformat(),),
            )
            conn.execute(
                "UPDATE config SET value=? WHERE key='survival_mode'",
                ("active" if not self.state.paused else "paused",),
            )

    async def run(self, max_cycles: int = 5):
        """Run the survival loop."""
        self.state.max_cycles = max_cycles
        await self.browser.start()

        try:
            for _ in range(max_cycles):
                if self.state.paused:
                    print("\n⏸️  Agent paused. Use --resume to continue.")
                    break
                decision = await self.run_cycle()
                if decision == "done" or decision == "paused":
                    break
                # Brief pause between cycles
                await asyncio.sleep(2)

            print(f"\n{'='*60}")
            print(f"🏁 SURVIVAL LOOP COMPLETE")
            print(f"{'='*60}")
            self._print_summary()

        finally:
            await self.browser.stop()

    def _print_summary(self):
        print(f"\n📊 SUMMARY:")
        print(f"   Cycles run: {self.state.cycle}")
        print(f"   Opportunities found: {len(self.state.opportunities)}")
        approved = sum(1 for o in self.state.opportunities if o.action == "approved")
        rejected = sum(1 for o in self.state.opportunities if o.action == "rejected")
        print(f"   Approved: {approved}")
        print(f"   Rejected: {rejected}")
        with get_conn() as conn:
            row = conn.execute("SELECT value FROM config WHERE key='balance'").fetchone()
            print(f"   Balance: {row[0] if row else '0.0'}")
            row = conn.execute("SELECT value FROM config WHERE key='total_earned'").fetchone()
            print(f"   Total earned: {row[0] if row else '0.0'}")
