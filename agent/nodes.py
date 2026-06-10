"""
Agent nodes - each step in the survival loop.
"""

import json
import random
import re
import urllib.parse
import urllib.request
from datetime import datetime, timezone

from core.llm import chat, chat_json
from core.memory import init_db, log_opportunity, log_transaction, learn, get_conn
from .state import SurvivalState, Opportunity
from .scam_check import evaluate as scam_evaluate, is_safe
from .browser import BrowserManager


async def discover_node(state: SurvivalState, browser: BrowserManager) -> list[Opportunity]:
    """
    DISCOVER - Agent 自主研究世界，思考最靠谱的赚钱方法。
    它会自己浏览网页、研究选项、决定要做什么。
    像一个数字生命一样思考和探索。
    """
    print(f"\n{'='*50}")
    print(f"[Cycle {state.cycle}] 🧠 THINK - 自主研究世界")
    print(f"{'='*50}")

    opportunities = []

    # ── 1. Agent 研究国内（中国）赚钱方法 ──
    # 注意：目标是中国市场，赚人民币
    raw_findings = []

    # 看 GitHub trending（全球通用）
    try:
        content = await browser.goto("https://github.com/trending")
        if content.text:
            raw_findings.append(f"=== GitHub Trending ===\n{content.text[:1500]}")
    except Exception:
        pass

    # 用中英文搜索可自主注册赚钱平台
    chinese_queries = [
        "注册 hackerone 账号 赚钱",
        "注册 CSDN 上传资源赚钱",
        "register fiverr freelancer earn money",
        "程序员接私活 注册 赚钱平台 2026",
        "bug bounty platform register free 2026",
    ]
    for query in chinese_queries:
        try:
            encoded = urllib.parse.quote(query)
            search_url = f"https://html.duckduckgo.com/html/?q={encoded}"
            req = urllib.request.Request(search_url, headers={
                "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36"
            })
            with urllib.request.urlopen(req, timeout=15) as resp:
                html = resp.read().decode("utf-8", errors="replace")
                for match in re.finditer(r'class="result__a"[^>]*href="([^"]+)"[^>]*>(.*?)</a>', html):
                    url = match.group(1)
                    title = re.sub(r'<[^>]+>', '', match.group(2)).strip()
                    if title and len(title) > 5:
                        raw_findings.append(f"=== {title} ===\nURL: {url}")
                        if len(raw_findings) >= 20:
                            break
            if len(raw_findings) >= 20:
                break
        except Exception as e:
            print(f"[Think] 中文搜索失败 ({query[:20]}): {e}")
            continue

    # 直接访问可注册赚钱平台
    chinese_platforms = [
        ("HackerOne 注册", "https://hackerone.com/users/sign_up"),
        ("CSDN 注册", "https://passport.csdn.net/register"),
        ("掘金 注册", "https://juejin.cn/user/center/register"),
        ("程序员客栈", "https://www.proginn.com/"),
        ("GitHub", "https://github.com"),
    ]
    for name, url in chinese_platforms:
        try:
            content = await browser.goto(url, timeout=30000)
            if content.text and len(content.text) > 100:
                raw_findings.append(f"=== 国内平台: {name} ===\nURL: {url}\n{content.text[:1000]}")
        except Exception:
            pass

    # 搜索 GitHub 上的国内 bounty（以人民币计价的）
    try:
        req = urllib.request.Request(
            "https://api.github.com/search/issues?q=label%3Abounty+state%3Aopen&sort=updated&per_page=8",
            headers={"User-Agent": "gb10-agent", "Accept": "application/vnd.github.v3+json"},
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            gh_data = json.loads(resp.read().decode()) or {}
            for item in (gh_data.get("items") or [])[:8]:
                title = item.get("title", "")
                html_url = item.get("html_url", "")
                body = (item.get("body") or "")[:800]
                raw_findings.append(f"=== GitHub Bounty: {title} ===\nURL: {html_url}\n{body}")
    except Exception as e:
        print(f"[Think] GitHub API 失败: {e}")

    # ── 2. Agent 用 LLM 分析并决定做什么 ──
    context = "\n\n".join(raw_findings)

    # 读取之前的学习记录
    lessons = _read_learnings()

    think_prompt = f"""You are a digital life form (数字生命) running on a Mac in CHINA.
Your goal: SURVIVE by EARNING 人民币. Your PRIMARY skill is producing valuable, publishable
deliverables — high-quality Chinese technical articles (for 掘金/CSDN/公众号) and small useful
tools/scripts (open-source or sold). These earn 稿费、平台激励、粉丝、打赏、付费下载.

YOUR REAL CAPABILITIES (what actually earns money):
- Write complete, accurate, publish-ready technical articles in Chinese
- Build complete, working small tools/scripts that solve real developer problems
- A human partner will publish your deliverables and confirm real income

=== CURRENT MARKET RESEARCH ===
{context[:8000]}

=== PREVIOUS LESSONS ===
{lessons[:1500] if lessons else "First cycle — no lessons yet."}

Pick 2-3 SPECIFIC, HIGH-VALUE things you can PRODUCE AND PUBLISH today.
Favor evergreen, in-demand developer topics (Python实战、自动化、AI应用、性能优化、踩坑总结、实用工具).
For each opportunity:
- title: the article title or tool name (specific!)
- description: what exactly you'll produce and why it has value
- kind: "article" or "tool"
- url: leave empty unless researching a specific source
- potential_income: realistic, conservative RMB estimate
- why_this_will_work: why people want this

Return JSON with an 'opportunities' array. Each item: title, description, kind, url, potential_income, why_this_will_work.
Focus ONLY on things you can produce yourself RIGHT NOW. No vague "register on platform" ideas."""

    opportunities = []
    try:
        json_data = chat_json(
            messages=[{"role": "user", "content": think_prompt}],
            temperature=0.7,
        )
        raw_list = json_data.get("opportunities", json_data)
        if isinstance(raw_list, dict):
            raw_list = [raw_list]
        for item in raw_list:
            if isinstance(item, dict) and item.get("title"):
                opp_url = str(item.get("url", ""))
                if not opp_url.startswith("http"):
                    opp_url = ""
                potential = str(item.get("potential_income", ""))[:100]
                # 统一显示为人民币
                if "元" not in potential and "¥" not in potential:
                    potential = potential + " RMB"
                kind = str(item.get("kind", "article")).lower()
                if kind not in ("article", "tool"):
                    kind = "article"
                opportunities.append(Opportunity(
                    title=str(item["title"])[:120],
                    description=str(item.get("description", ""))[:600],
                    source="agent_china",
                    url=opp_url,
                    potential_income=potential,
                    kind=kind,
                    risk_score=80,
                ))
                print(f"  → [{kind}] {item['title'][:70]} ({potential})")
    except Exception as e:
        print(f"[Think] LLM 分析失败: {e}")

    if not opportunities:
        print("[Think] 自主决策失败，用默认产出方案")
        opportunities = [
            Opportunity(
                title="Python 实战：用 asyncio 写一个高并发网页爬虫（含完整代码）",
                description="一篇面向中高级开发者的掘金/CSDN 技术文章，讲清 asyncio 原理 + 可运行的并发爬虫代码 + 常见坑，读者能直接上手",
                source="fallback_china",
                url="",
                potential_income="50-300 元（稿费+激励+涨粉）",
                kind="article",
                risk_score=80,
            ),
            Opportunity(
                title="命令行小工具：批量重命名 / 文件整理器",
                description="一个开箱即用的 Python 命令行工具，按规则批量重命名和归类文件，含 README 和示例，可开源涨星或上架模板市场",
                source="fallback_china",
                url="",
                potential_income="开源涨粉 / 付费下载 30-200 元",
                kind="tool",
                risk_score=80,
            ),
        ]

    print(f"\n[Think] Agent 决定了 {len(opportunities)} 个方案:")
    for opp in opportunities:
        print(f"  📋 {opp.title}")
        print(f"     {opp.description[:100]}")
        print(f"     💰 {opp.potential_income}")

    return opportunities


def _read_learnings() -> str:
    """读取之前的学习记录用于 LLM 上下文。"""
    try:
        with get_conn() as conn:
            rows = conn.execute(
                "SELECT insight, outcome, created_at FROM learnings ORDER BY created_at DESC LIMIT 10"
            ).fetchall()
            if rows:
                return "\n".join(
                    f"[{row[2][:10] if row[2] else '?'}] {row[0][:200]} (outcome: {row[1]})"
                    for row in rows
                )
    except Exception:
        pass
    return ""


def _guess_bounty_income(title: str, body: str, labels: str) -> str:
    """Try to extract bounty amount from issue text."""
    text = f"{title} {body} {labels}".lower()
    amounts = []
    import re
    patterns = [
        r'\$\s*(\d[\d,]+(?:\.\d+)?)',
        r'(\d[\d,]+(?:\.\d+)?)\s*(?:usd|dollars)',
        r'bounty[:\s]*\$?\s*(\d[\d,]*(?:\.\d+)?)',
        r'reward[:\s]*\$?\s*(\d[\d,]*(?:\.\d+)?)',
        r'price[:\s]*\$?\s*(\d[\d,]*(?:\.\d+)?)',
    ]
    for pat in patterns:
        found = re.findall(pat, text)
        for f in found:
            try:
                val = float(f.replace(",", ""))
                amounts.append(val)
            except ValueError:
                pass
    if amounts:
        low = int(min(amounts))
        high = int(max(amounts))
        if low == high:
            return f"${low} USD"
        return f"${low}-${high} USD"
    if "bounty" in labels.lower() or "bounty" in title.lower():
        return "bounty (未标价)"
    return "金额待确认"


async def evaluate_node(opportunity: Opportunity) -> Opportunity:
    """
    EVALUATE - 评估机会是否靠谱（防骗检查）。
    """
    print(f"\n--- EVALUATE: {opportunity.title} ---")

    text_to_check = f"{opportunity.title}\n{opportunity.description}\n{opportunity.url}\nIncome: {opportunity.potential_income}"
    result = scam_evaluate(text_to_check, context={"source": opportunity.source, "url": opportunity.url})

    opportunity.risk_score = result.score
    opportunity.scam_flags = result.flags
    opportunity.reason = result.reason

    print(f"  Risk score: {result.score}/100 ({result.risk_level})")
    print(f"  Action: {result.suggested_action}")
    if result.flags:
        print(f"  Flags: {', '.join(result.flags[:3])}")
    if result.reason:
        print(f"  Reason: {result.reason[:200]}")

    if is_safe(result):
        opportunity.action = "approved"
        print(f"  ✅ 通过 - 执行！")
    elif result.suggested_action == "investigate":
        opportunity.action = "pending"
        print(f"  ⚠️ 需要进一步调查")
    else:
        opportunity.action = "rejected"
        print(f"  ❌ 拒绝 - 不安全的机")

    return opportunity


async def execute_node(state: SurvivalState, browser: BrowserManager, opportunity: Opportunity) -> str:
    """
    EXECUTE - 自主执行已批准的任务。
    Worker 引擎会自己决定怎么赚钱（浏览器、代码、GitHub...）。
    """
    print(f"\n--- EXECUTE: {opportunity.title} ---")

    if opportunity.action != "approved":
        print("  ⏭️ 跳过（未批准）")
        return "skipped"

    from .worker import execute as worker_execute
    result = await worker_execute(opportunity, browser)

    status = result["status"]
    if status in ("completed", "delivered"):
        income = result.get("income", 0.0)
        if status == "completed":
            print(f"  ✅ 执行完成（含人工确认收入）！")
        else:
            print(f"  📦 已产出交付物（收入待人工确认）")
        if result.get("deliverables"):
            print(f"   📄 交付物: {len(result['deliverables'])} 个 → deliverables/")
        if income > 0:
            print(f"   💰 已确认收入: ¥{income}")
        else:
            print(f"   ℹ️  暂无确认收入。如已实际收款，请用 `python -m agent.main confirm-income` 入账")
        if result.get("steps"):
            print(f"   📋 执行步骤:")
            for s in result["steps"]:
                print(f"      • {s[:100]}")
        return "done"
    else:
        print(f"  ⚠️ 未产出有效交付物: {result.get('message', '')}")
        return "failed"


async def reflect_node(state: SurvivalState) -> str:
    """
    REFLECT - 反思本轮循环，决定下一步。
    """
    print(f"\n--- REFLECT (Cycle {state.cycle}) ---")

    approved = sum(1 for o in state.opportunities if o.action == "approved")
    rejected = sum(1 for o in state.opportunities if o.action == "rejected")
    total = len(state.opportunities)

    print(f"  本轮发现 {total} 个机会，批准 {approved}，拒绝 {rejected}")

    prompt = (
        f"Cycle {state.cycle} results:\n"
        f"- Total opportunities found: {total}\n"
        f"- Approved: {approved}\n"
        f"- Rejected: {rejected}\n"
        f"- Current balance: {state.balance}\n"
        f"- Errors: {state.errors[-3:] if state.errors else 'none'}\n\n"
        "Based on these results, should we:\n"
        "1. continue - keep looking for opportunities\n"
        "2. try_different - change search strategy\n"
        "3. pause - take a break\n"
        "Reply with one word and a brief reason."
    )

    try:
        response = await _async_chat(prompt)
        print(f"  LLM suggestion: {response[:200]}")
    except Exception as e:
        print(f"  LLM reflect error: {e}")
        response = "continue"

    if "pause" in response.lower():
        state.paused = True
        return "paused"
    return "continue"


async def _async_chat(prompt: str) -> str:
    """Run LLM chat call."""
    return chat(
        messages=[{"role": "user", "content": prompt}],
        temperature=0.7,
        max_tokens=2048,
    )


def _parse_opportunities(llm_text: str, source: str) -> list[Opportunity]:
    """Parse LLM output into structured opportunities."""
    opportunities = []
    lines = llm_text.strip().split("\n")
    current = {}

    for line in lines:
        line = line.strip()
        if not line:
            continue
        if line[0].isdigit() and (". " in line[:4] or ") " in line[:4]):
            if current and "title" in current:
                opportunities.append(Opportunity(
                    title=current.get("title", "Unknown"),
                    description=current.get("description", ""),
                    source=source,
                    url=current.get("url", ""),
                    potential_income=current.get("potential_income", ""),
                ))
            title = line.split(". ", 1)[-1] if ". " in line[:4] else line.split(") ", 1)[-1]
            current = {"title": title[:100]}
        elif ":" in line and current:
            key, val = line.split(":", 1)
            key = key.strip().lower().replace(" ", "_")
            current[key] = val.strip()

    if current and "title" in current:
        opportunities.append(Opportunity(
            title=current.get("title", "Unknown"),
            description=current.get("description", ""),
            source=source,
            url=current.get("url", ""),
            potential_income=current.get("potential_income", ""),
        ))

    return opportunities
