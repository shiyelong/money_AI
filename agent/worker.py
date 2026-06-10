"""
Worker - 自主执行引擎。
不再硬编码任务类型，而是让 Agent 自己决定怎么用浏览器+代码赚钱。
像一个真正的数字生命：Think → Act → Observe → Learn.
"""

import json
import os
import re
import urllib.request
import urllib.error
import asyncio
import subprocess
from pathlib import Path
from datetime import datetime, timezone

from core.llm import chat, chat_json
from core.memory import log_transaction, learn, get_conn, init_db
from core import config
from .state import Opportunity

DELIVERABLES_DIR = Path(__file__).resolve().parent.parent / "deliverables"
WORKSPACE_DIR = Path(__file__).resolve().parent.parent / "workspace"


async def execute(opportunity: Opportunity, browser=None) -> dict:
    """
    自主执行入口。
    接受任何类型的 Opportunity，用 Think → Act → Observe 循环执行。
    """
    print(f"\n{'='*50}")
    print(f"[Worker] 🧠 自主执行: {opportunity.title[:80]}")
    print(f"{'='*50}")

    os.makedirs(DELIVERABLES_DIR, exist_ok=True)
    os.makedirs(WORKSPACE_DIR, exist_ok=True)

    context = {
        "opportunity": {
            "title": opportunity.title,
            "description": opportunity.description[:2000],
            "url": opportunity.url,
            "potential_income": opportunity.potential_income,
            "kind": getattr(opportunity, "kind", "article"),
        },
        "steps_done": [],
        "deliverables": [],
        "earnings_confirmed": False,
        "money_earned": 0.0,
    }

    max_steps = 20
    for step_num in range(max_steps):
        # ── 1. LLM 决定下一步做什么 ──
        action = await _decide_next_action(context, step_num, max_steps)

        act_type = action.get("type", "error")
        print(f"  [Step {step_num+1}] {act_type}: {str(action.get('reason', ''))[:100]}")

        if act_type == "done":
            print(f"  ✅ Agent 决定完成: {action.get('reason', '')[:200]}")
            break

        if act_type == "error":
            print(f"  ❌ Agent 报告错误: {action.get('error', '')[:200]}")
            context["steps_done"].append({"step": step_num, "action": act_type, "error": action.get("error", "")})
            break

        # ── 2. 执行动作 ──
        result = await _execute_action(act_type, action.get("parameters", {}), browser, context)

        context["steps_done"].append({
            "step": step_num,
            "action": act_type,
            "parameters": action.get("parameters", {}),
            "result": result,
        })

        if result.get("deliverables"):
            for d in result["deliverables"]:
                if d not in context["deliverables"]:
                    context["deliverables"].append(d)

        if result.get("money_earned"):
            context["money_earned"] += result["money_earned"]
            if context["money_earned"] > 0:
                context["earnings_confirmed"] = True

        await asyncio.sleep(0.5)

    # ── 3. 汇总结果 ──
    result = _summarize(opportunity, context)
    _persist_results(opportunity, context)
    return result


def _summarize(opportunity: Opportunity, context: dict) -> dict:
    """汇总执行结果。状态如实反映：是否真有交付物 / 是否有人工确认的收入。"""
    income = context.get("money_earned", 0.0)
    has_deliverables = bool(context.get("deliverables"))

    if income > 0 and context.get("earnings_confirmed"):
        status = "completed"        # 有经人工确认的真实收入
    elif has_deliverables:
        status = "delivered"        # 产出了可交付物，但收入待人工确认
    else:
        status = "no_output"        # 没产出，本轮无效

    steps_summary = []
    for s in context["steps_done"]:
        r = s.get("result", {})
        summary = f"{s['action']}"
        if r.get("title"):
            summary += f" -> {r['title'][:60]}"
        elif r.get("url"):
            summary += f" -> {r['url'][:60]}"
        elif r.get("content"):
            summary += f" -> {len(r['content'])} chars"
        elif r.get("error"):
            summary += f" ! {r['error'][:60]}"
        steps_summary.append(summary)

    message = f"执行了 {len(context['steps_done'])} 步"
    if context.get("deliverables"):
        message += f"，生成 {len(context['deliverables'])} 个交付物"
    if income > 0:
        message += f"，确认收入 ¥{income}"

    print(f"\n[Worker] 📊 执行汇总:")
    print(f"   状态: {status}")
    print(f"   步骤: {len(context['steps_done'])}")
    print(f"   交付物: {len(context['deliverables'])}")
    print(f"   收入: ¥{income}")
    print(f"   消息: {message}")

    return {
        "status": status,
        "deliverables": context.get("deliverables", []),
        "income": income,
        "message": message,
        "steps": steps_summary,
    }


def _persist_results(opportunity: Opportunity, context: dict):
    """保存执行结果到数据库。"""
    try:
        init_db()
        source_name = opportunity.source[:50] if opportunity.source else "autonomous"

        with get_conn() as conn:
            cur = conn.execute(
                """INSERT INTO opportunities (source, title, description, url, potential_income, risk_score)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (source_name, opportunity.title, opportunity.description[:500],
                 opportunity.url, opportunity.potential_income[:100], opportunity.risk_score),
            )
            opp_id = cur.lastrowid

        income = context.get("money_earned", 0.0)
        if income > 0:
            log_transaction(
                opportunity_id=opp_id,
                tx_type="income",
                amount=income,
                platform=source_name,
                counterparty="autonomous",
                description=f"自主执行: {opportunity.title[:150]}",
            )

        learn(
            category="execution",
            insight=f"自主执行: {opportunity.title} -> {context.get('steps_done', [])[-1:] if context.get('steps_done') else 'no steps'}",
            context=f"Steps: {len(context.get('steps_done', []))}, Deliverables: {len(context.get('deliverables', []))}",
            outcome="success" if income > 0 else "attempt",
        )
    except Exception as e:
        print(f"[Worker] 保存结果失败: {e}")


# ═══════════════════════════════════════════════════════════
# LLM 决策循环
# ═══════════════════════════════════════════════════════════

async def _decide_next_action(context: dict, step_num: int, max_steps: int) -> dict:
    """
    LLM 决定下一步做什么。
    Agent 可以自由选择任何方式赚钱。
    """
    steps_history = _format_steps_history(context["steps_done"])

    # 检查最近有没有太多 "think" 步骤
    recent_types = [s.get("action") for s in context["steps_done"][-4:]]
    think_count = recent_types.count("think")
    consecutive_think = 0
    for s in reversed(context["steps_done"][-4:]):
        if s.get("action") == "think":
            consecutive_think += 1
        else:
            break

    warning = ""
    if consecutive_think >= 2:
        warning = "\n⚠️ WARNING: You have been thinking for too long! You MUST take a concrete action NOW (produce, browser_go, write_file). STOP thinking and DO something."
    if len(context["steps_done"]) >= 3 and not any(s.get("action") in ("produce", "code_generate", "write_file") for s in context["steps_done"]):
        warning = "\n⚠️ WARNING: You haven't produced any deliverable yet! Your job is to EARN money by producing publishable work. Use `produce` NOW to create an article or tool."

    prompt = f"""You are a digital life form (数字生命) running on a Mac. Your existence depends on earning real money.

=== CURRENT MISSION ===
{json.dumps(context['opportunity'], ensure_ascii=False, indent=2)}

=== PROGRESS ===
Step {step_num+1} of {max_steps}
Steps done: {len(context['steps_done'])}
Files created: {len(context['deliverables'])}
Money earned so far: ¥{context['money_earned']}

=== RECENT STEPS ===
{steps_history}
{warning}

=== YOUR CAPABILITIES (choose ONE action) ===

⭐ 0. produce  ← THIS IS YOUR PRIMARY WAY TO EARN MONEY
   - Generate a COMPLETE, publish-ready deliverable that has real market value
   - Params: {{"kind": "article"|"tool", "topic": "specific topic", "hint": "background"}}
   - "article": a full Chinese technical article ready to post on 掘金/CSDN (earns 稿费/激励/粉丝)
   - "tool": a complete working tool/script ready to open-source or sell
   - This produces a ready-to-publish package (content + tags + publish checklist). USE THIS as soon as you know a good topic.

1. browser_go:
   - Go to any URL and read the page content
   - Params: {{"url": "https://..."}}
   - Use for: quick research on a trending topic BEFORE producing (1-2 times max)

2. browser_search:
   - Search the web for information
   - Params: {{"query": "search terms"}}
   - Use for: finding a hot/valuable topic to write about

3. think:
   - Use your LLM brain to pick the BEST topic to produce
   - Params: {{"question": "What should I analyze?"}}
   - LIMIT: 1 time. Then produce.

4. write_file:
   - Save extra content to a file in deliverables/
   - Params: {{"path": "filename", "content": "..."}}

5. done:
   - Mark this task complete
   - Params: {{"reason": "why done"}}
   - Use when: you have produced at least one solid deliverable

(Advanced, usually NOT needed — github_clone / github_pr / run_command exist but auto-PR and shell are disabled by safety policy.)

=== DECISION RULES (MUST FOLLOW) ===
- Your goal: produce real, publishable deliverables that can earn 人民币.
- Do at most 1-2 research/think steps, THEN call `produce`.
- Prefer `produce` over everything else. One good article or tool > endless planning.
- After producing 1-2 deliverables for this mission, call `done`.
- Pick SPECIFIC, valuable topics (real tech problems, practical tools), not vague ones.

Respond with JSON ONLY:
{{"type": "produce|browser_go|browser_search|think|write_file|done",
  "parameters": {{...}},
  "reason": "Why this step?"}}"""

    try:
        result = chat_json([{"role": "user", "content": prompt}], temperature=0.7)
        if isinstance(result, list):
            result = result[0] if result else {"type": "error", "error": "empty response"}
        return result
    except Exception as e:
        return {"type": "error", "error": str(e)}


def _format_steps_history(steps: list) -> str:
    """Format recent steps for LLM context."""
    if not steps:
        return "No steps yet - this is the first action."
    lines = []
    for s in steps[-6:]:
        r = s.get("result", {})
        detail = ""
        if r.get("title"):
            detail = r["title"][:80]
        elif r.get("url"):
            detail = r["url"][:80]
        elif r.get("error"):
            detail = f"ERROR: {r['error'][:60]}"
        elif r.get("analysis"):
            detail = r["analysis"][:80]
        elif r.get("content"):
            detail = f"{len(r['content'])} chars"

        params = s.get("parameters", {})
        param_str = json.dumps(params, ensure_ascii=False)[:100]

        lines.append(f"  Step {s['step']+1}: {s['action']}({param_str}) -> {detail}")
    return "\n".join(lines)


# ═══════════════════════════════════════════════════════════
# 动作执行器
# ═══════════════════════════════════════════════════════════

async def _execute_action(action_type: str, params: dict, browser, context: dict) -> dict:
    """执行单个动作。"""
    dispatch = {
        "browser_go": _act_browser_go,
        "browser_search": _act_browser_search,
        "browser_refresh": _act_browser_refresh,
        "browser_interact": _act_browser_interact,
        "sleep": _act_sleep,
        "hackerone_api": _act_hackerone_api,
        "think": _act_think,
        "produce": _act_produce,
        "code_generate": _act_code_generate,
        "github_clone": _act_github_clone,
        "github_pr": _act_github_pr,
        "write_file": _act_write_file,
        "run_command": _act_run_command,
    }

    handler = dispatch.get(action_type)
    if not handler:
        return {"error": f"Unknown action: {action_type}"}

    try:
        return await handler(params, browser, context)
    except Exception as e:
        return {"error": f"{action_type} failed: {e}"}


async def _act_browser_go(params: dict, browser, context: dict) -> dict:
    """Navigate to URL and read content."""
    url = params.get("url", params.get("", ""))
    if not url:
        return {"error": "no url provided"}

    if not browser:
        return {"error": "browser not available"}

    content = await browser.goto(url, timeout=60000)
    if content.error:
        return {"error": content.error}

    return {
        "url": content.url,
        "title": content.title,
        "content": content.text[:8000],
        "links": content.links[:20],
    }


async def _act_browser_search(params: dict, browser, context: dict) -> dict:
    """Search the web."""
    query = params.get("query", params.get("", ""))
    if not query:
        return {"error": "no search query"}

    if not browser:
        return {"error": "browser not available"}

    results = await browser.search_google(query, num_results=5)
    return {
        "results": [
            {"url": r.url, "title": r.title, "snippet": r.text[:500]}
            for r in (results or [])
        ]
    }


async def _act_browser_refresh(params: dict, browser, context: dict) -> dict:
    """Refresh the current page and re-read its content."""
    if not browser:
        return {"error": "browser not available"}

    url = params.get("url", params.get("", ""))
    try:
        if url:
            content = await browser.goto(url, timeout=60000)
        else:
            content = await browser.goto("about:blank")
            return {"error": "no url to refresh, provide url parameter"}
        return {
            "url": content.url,
            "title": content.title,
            "content": (content.text or "")[:5000],
            "refreshed": True,
        }
    except Exception as e:
        return {"error": f"refresh failed: {e}"}


async def _act_sleep(params: dict, browser, context: dict) -> dict:
    """Wait/idle for a specified number of seconds (for watching videos, waiting for tasks)."""
    seconds = int(params.get("seconds", params.get("", "10")))
    if seconds < 1:
        seconds = 10
    if seconds > 120:
        seconds = 120
    print(f"  [Worker] 💤 等待 {seconds} 秒...")
    await asyncio.sleep(seconds)
    return {"slept": seconds, "message": f"已等待 {seconds} 秒"}


async def _act_browser_interact(params: dict, browser, context: dict) -> dict:
    """多步页面交互：填表单、点击、等待、截图、读取。
    params:
      url: 目标 URL
      steps: [
        {"type": "fill", "selector": "#email", "value": "xxx"},
        {"type": "click", "selector": "#register-btn"},
        {"type": "wait", "ms": 3000},
        {"type": "read"},
        {"type": "screenshot"},
      ]
    """
    if not browser:
        return {"error": "browser not available"}

    url = params.get("url", "")
    steps = params.get("steps", params.get("", []))
    if isinstance(steps, str):
        steps = [{"type": "read"}]
    if not url or not isinstance(steps, list):
        return {"error": "需要 url 和 steps 参数"}

    print(f"  [Worker] 🤖 交互: {url} ({len(steps)} 步)")
    for step in steps:
        st = step.get("type", "")
        sel = step.get("selector", "")
        val = str(step.get("value", ""))[:30]
        print(f"    → {st} {sel} {val}")

    result = await browser.interact(url, steps, timeout=60000)
    text = result.get("text", "")
    if text:
        result["text"] = text[:5000]

    # 如果有截图，转成简短提示
    if result.get("screenshot"):
        result["screenshot"] = f"<截图 {len(result['screenshot'])} bytes>"

    return result


def _load_env_token(name: str) -> str:
    """加载环境变量中的 Token（统一走 core.config）。"""
    return config.get(name, "")


async def _act_hackerone_api(params: dict, browser, context: dict) -> dict:
    """调用 HackerOne API（需要 HACKERONE_TOKEN 在 .env 中）"""
    endpoint = params.get("endpoint", "/hackers/me")
    token = _load_env_token("HACKERONE_TOKEN")
    if not token:
        return {"error": "HACKERONE_TOKEN 未设置，请在 .env 中添加"}

    url = f"https://api.hackerone.com/v1{endpoint}"
    print(f"  [Worker] 🎯 HackerOne API: {endpoint}")
    try:
        req = urllib.request.Request(url)
        req.add_header("Authorization", f"Bearer {token}")
        req.add_header("Accept", "application/json")
        with urllib.request.urlopen(req, timeout=20) as resp:
            data = json.loads(resp.read())
            print(f"  ✅ HackerOne API 返回: {str(data)[:200]}")
            return {"status": resp.status, "data": data}
    except urllib.error.HTTPError as e:
        body = e.read().decode()[:500]
        err_msg = f"HTTP {e.code}: {body}"
        print(f"  ❌ HackerOne API: {err_msg}")
        # 如果 API 失败，提示用户
        if e.code == 401:
            return {"error": "HackerOne Token 无效。请在浏览器中登录 HackerOne 后重新生成 Token。", "needs_action": "regenerate_token"}
        return {"error": err_msg}
    except Exception as e:
        return {"error": str(e)}


async def _act_think(params: dict, browser, context: dict) -> dict:
    """Use LLM to analyze."""
    question = params.get("question", params.get("", "Analyze the current situation"))

    recent = _format_steps_history(context["steps_done"])

    prompt = f"""ANALYSIS REQUEST: {question}

CURRENT MISSION: {json.dumps(context['opportunity'], ensure_ascii=False)}

RECENT ACTIONS:
{recent}

DELIVERABLES SO FAR: {len(context['deliverables'])}
MONEY EARNED: ¥{context['money_earned']}

Think step by step:
1. What do we know?
2. What's the best approach to earn real money?
3. What should we do next?
Provide a concise analysis."""

    response = chat(
        messages=[{"role": "user", "content": prompt}],
        temperature=0.5,
        max_tokens=2048,
    )

    return {"analysis": (response or "")[:3000]}


async def _act_produce(params: dict, browser, context: dict) -> dict:
    """产出一个完整、可发布的可交付物（文章或工具）。这是赚钱主线。

    params:
      kind:  'article' | 'tool'
      topic: 主题/方向
      hint:  补充背景（可选）
    """
    from .producer import produce

    kind = params.get("kind", "") or context["opportunity"].get("kind", "article")
    topic = params.get("topic", params.get("", "")) or context["opportunity"].get("title", "")
    hint = params.get("hint", "") or context["opportunity"].get("description", "")[:500]
    if not topic:
        return {"error": "produce 需要 topic 参数"}

    # 在线程里跑（producer 内是同步 LLM 调用）
    result = await asyncio.to_thread(produce, kind, topic, hint)

    if result.get("error"):
        return {"error": result["error"]}

    return {
        "deliverables": result.get("files", []),
        "title": result.get("title", ""),
        "kind": result.get("kind", kind),
        "path": result.get("path", ""),
        "produced": True,
    }


async def _act_code_generate(params: dict, browser, context: dict) -> dict:
    """Generate code or content of value."""
    task = params.get("task", params.get("", ""))

    opp = context["opportunity"]
    prompt = f"""You are a professional developer. Create something VALUABLE.

TASK: {task or opp['title']}
CONTEXT: {opp['description'][:1000]}
POTENTIAL VALUE: {opp.get('potential_income', '')}

Create complete, working code or content that someone would pay for.
Include:
1. Clear file paths and names
2. Complete working code
3. Documentation/usage instructions
4. Any setup needed

Format with code blocks for each file."""

    response = chat(
        messages=[{"role": "user", "content": prompt}],
        temperature=0.3,
        max_tokens=4096,
    )

    if not response:
        return {"error": "code generation returned empty"}

    # Save to deliverables
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    safe_title = re.sub(r'[^\w\-_]', '_', opp['title'][:40])
    deliverable_dir = DELIVERABLES_DIR / f"code_{safe_title}_{timestamp}"
    os.makedirs(deliverable_dir, exist_ok=True)

    with open(deliverable_dir / "SOLUTION.md", "w") as f:
        f.write(f"# {opp['title']}\n\n")
        f.write(f"**Generated:** {datetime.now().isoformat()}\n\n")
        f.write(response)

    # Extract code blocks as separate files
    code_blocks = re.findall(r'```(\w+)?\n(.*?)```', response, re.DOTALL)
    for i, (lang, code) in enumerate(code_blocks):
        ext = _lang_to_ext(lang)
        filename = f"solution_{i+1}{ext}"
        with open(deliverable_dir / filename, "w") as f:
            f.write(code.strip())

    deliverables = [str(p) for p in deliverable_dir.iterdir()]

    return {
        "deliverables": deliverables,
        "content": response[:2000],
    }


async def _act_write_file(params: dict, browser, context: dict) -> dict:
    """Save a file to deliverables."""
    path = params.get("path", "")
    content = params.get("content", params.get("", ""))

    if not content:
        return {"error": "no content to write"}

    if not path:
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        path = f"output_{timestamp}.md"

    full_path = DELIVERABLES_DIR / path
    full_path.parent.mkdir(parents=True, exist_ok=True)
    full_path.write_text(content)

    return {"path": str(full_path), "saved": True, "deliverables": [str(full_path)]}


async def _act_github_clone(params: dict, browser, context: dict) -> dict:
    """Clone a GitHub repo, handling partial leftovers."""
    repo = params.get("repo", "")
    if not repo or "/" not in repo:
        return {"error": f"invalid repo: {repo}"}

    owner, repo_name = repo.split("/", 1)
    repo_path = WORKSPACE_DIR / f"{owner}_{repo_name}"

    clone_url = f"https://github.com/{owner}/{repo_name}.git"
    print(f"  [Worker] 克隆 {clone_url}")

    # 清理上一次失败的克隆残留
    if repo_path.exists():
        import shutil
        shutil.rmtree(repo_path)
        print(f"  [Worker] 清理旧目录: {repo_path}")

    result = subprocess.run(
        ["git", "-c", "http.version=HTTP/1.1", "clone", "--depth=1", clone_url, str(repo_path)],
        capture_output=True, text=True, timeout=180,
    )

    if result.returncode == 0:
        print(f"  [Worker] ✅ 克隆成功: {repo}")
        return {"status": "cloned", "path": str(repo_path), "message": "clone success"}
    return {"error": f"clone failed: {result.stderr[:200]}"}


async def _act_github_pr(params: dict, browser, context: dict) -> dict:
    """Create a GitHub PR. Forks repo, pushes changes, creates PR via API.

    安全门控：默认禁止。自动向陌生仓库提交 PR 会被视为垃圾 PR 导致账号被封，
    且对开源维护者是一种滥用。需在 .env 设置 ALLOW_AUTO_PR=true 显式开启，
    并且应只用于你确有把握、真实有价值的贡献。
    """
    if not config.allow_auto_pr():
        return {
            "error": "auto-PR 已被安全策略禁止。自动向外部仓库刷 PR 会被封号且属于滥用。"
                     "如确需，请在 .env 设置 ALLOW_AUTO_PR=true，并仅用于高质量贡献。",
            "needs_action": "human_approval",
        }

    owner = params.get("owner", "")
    repo = params.get("repo", "")
    changes = params.get("changes", "")

    if not owner or not repo:
        return {"error": "owner/repo required"}

    repo_path = WORKSPACE_DIR / f"{owner}_{repo}"
    if not repo_path.exists():
        return {"error": f"repo not cloned: {owner}/{repo}"}

    token = os.environ.get("GITHUB_TOKEN") or _load_token_from_env()
    if not token:
        return {"error": "no GITHUB_TOKEN"}

    try:
        # 1. 获取当前用户名
        user_req = urllib.request.Request(
            "https://api.github.com/user",
            headers={"Authorization": f"token {token}", "User-Agent": "gb10-agent",
                     "Accept": "application/vnd.github.v3+json"},
        )
        with urllib.request.urlopen(user_req, timeout=15) as resp:
            user_data = json.loads(resp.read().decode())
        username = user_data.get("login", "")
        if not username:
            return {"error": "cannot get github username"}

        # 2. Fork 仓库
        fork_url = f"https://api.github.com/repos/{owner}/{repo}/forks"
        fork_req = urllib.request.Request(
            fork_url, data=json.dumps({}).encode(),
            headers={"Authorization": f"token {token}", "User-Agent": "gb10-agent",
                     "Content-Type": "application/json", "Accept": "application/vnd.github.v3+json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(fork_req, timeout=30) as resp:
                fork_data = json.loads(resp.read().decode())
                fork_name = fork_data.get("full_name", "")
                print(f"  [Worker] ✅ Fork 成功: {fork_name}")
        except urllib.error.HTTPError as e:
            if e.code == 403:
                print(f"  [Worker] ⚠️ Fork 可能已存在，继续...")
                fork_name = f"{username}/{repo}"
            else:
                return {"error": f"fork failed: {e}"}

        # 3. 添加 fork 作为 remote
        branch = f"fix-{datetime.now().strftime('%Y%m%d%H%M%S')}"
        fork_clone_url = f"https://{username}:{token}@github.com/{fork_name}.git"
        subprocess.run(["git", "remote", "add", "fork", fork_clone_url],
                      cwd=str(repo_path), capture_output=True, text=True, timeout=10)
        subprocess.run(["git", "remote", "set-url", "fork", fork_clone_url],
                      cwd=str(repo_path), capture_output=True, text=True, timeout=10)

        # 4. 创建分支并提交
        subprocess.run(["git", "checkout", "-b", branch],
                      cwd=str(repo_path), capture_output=True, text=True, timeout=10)
        subprocess.run(["git", "add", "-A"],
                      cwd=str(repo_path), capture_output=True, text=True, timeout=10)
        subprocess.run(["git", "config", "user.name", username],
                      cwd=str(repo_path), capture_output=True, text=True, timeout=5)
        subprocess.run(["git", "config", "user.email", f"{username}@users.noreply.github.com"],
                      cwd=str(repo_path), capture_output=True, text=True, timeout=5)

        commit_result = subprocess.run(
            ["git", "commit", "-m", f"fix: {changes[:60]}\n\nGenerated by GB10 Self-Survival Agent"],
            cwd=str(repo_path), capture_output=True, text=True, timeout=10,
        )
        if commit_result.returncode != 0:
            subprocess.run(["git", "add", "-A"], cwd=str(repo_path),
                          capture_output=True, text=True, timeout=10)
            subprocess.run(["git", "commit", "-m", f"fix: {changes[:60]}", "--allow-empty"],
                          cwd=str(repo_path), capture_output=True, text=True, timeout=10)

        # 5. Push 到 fork
        push_result = subprocess.run(
            ["git", "push", "fork", branch],
            cwd=str(repo_path), capture_output=True, text=True, timeout=180,
        )
        if push_result.returncode != 0:
            return {"error": f"push failed: {push_result.stderr[:200]}"}

        print(f"  [Worker] ✅ Push 成功到 fork: {branch}")

        # 6. 创建 PR
        issue_body = context.get("opportunity", {}).get("description", "")[:500]
        pr_body = f"""## Automated Contribution

This PR addresses the bounty/task.

### Changes
{changes[:200]}

### Description
{issue_body}

---
*Generated by GB10 Self-Survival Agent*"""

        pr_api_url = f"https://api.github.com/repos/{owner}/{repo}/pulls"
        pr_data = json.dumps({
            "title": f"fix: {changes[:72]}",
            "body": pr_body.strip(),
            "head": f"{username}:{branch}",
            "base": "main",
        }).encode()

        pr_req = urllib.request.Request(
            pr_api_url, data=pr_data,
            headers={"Authorization": f"token {token}", "User-Agent": "gb10-agent",
                     "Content-Type": "application/json", "Accept": "application/vnd.github.v3+json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(pr_req, timeout=30) as resp:
                pr_result = json.loads(resp.read().decode())
                pr_url = pr_result.get("html_url", "")
                print(f"  [Worker] 🎉 PR 提交成功: {pr_url}")
                return {"status": "pr_created", "url": pr_url, "branch": branch}
        except urllib.error.HTTPError as e:
            error_body = e.read().decode()
            if "No commits between" in error_body or '"base":"main"' in error_body:
                # 试试 master 分支
                pr_data = json.dumps({
                    "title": f"fix: {changes[:72]}",
                    "body": pr_body.strip(),
                    "head": f"{username}:{branch}",
                    "base": "master",
                }).encode()
                pr_req = urllib.request.Request(
                    pr_api_url, data=pr_data,
                    headers={"Authorization": f"token {token}", "User-Agent": "gb10-agent",
                             "Content-Type": "application/json", "Accept": "application/vnd.github.v3+json"},
                    method="POST",
                )
                with urllib.request.urlopen(pr_req, timeout=30) as resp:
                    pr_result = json.loads(resp.read().decode())
                    pr_url = pr_result.get("html_url", "")
                    print(f"  [Worker] 🎉 PR 提交成功: {pr_url}")
                    return {"status": "pr_created", "url": pr_url, "branch": branch}
            return {"error": f"PR creation failed: {error_body[:200]}"}

    except Exception as e:
        return {"error": f"github_pr failed: {e}"}


async def _act_run_command(params: dict, browser, context: dict) -> dict:
    """Run a shell command.

    安全门控：默认禁止。让 LLM 自由执行任意 shell 命令风险极高
    （可能删文件、泄露密钥）。需在 .env 设置 ALLOW_SHELL=true 显式开启。
    """
    command = params.get("command", params.get("", ""))
    if not command:
        return {"error": "no command"}

    if not config.allow_shell():
        return {
            "error": "run_command 已被安全策略禁止（LLM 自由执行 shell 风险过高）。"
                     "如确需，请在 .env 设置 ALLOW_SHELL=true。",
            "needs_action": "human_approval",
        }

    result = subprocess.run(
        command, shell=True, capture_output=True, text=True, timeout=60,
    )

    return {
        "stdout": result.stdout[:2000] if result.stdout else "",
        "stderr": result.stderr[:500] if result.stderr else "",
        "returncode": result.returncode,
    }


def _load_token_from_env() -> str | None:
    """Load GitHub token via core.config."""
    return config.get("GITHUB_TOKEN") or None


def _lang_to_ext(lang: str) -> str:
    ext_map = {
        "python": ".py", "py": ".py",
        "javascript": ".js", "js": ".js",
        "typescript": ".ts", "ts": ".ts",
        "rust": ".rs", "rs": ".rs",
        "go": ".go", "golang": ".go",
        "java": ".java",
        "c": ".c", "cpp": ".cpp", "c++": ".cpp",
        "html": ".html",
        "css": ".css",
        "bash": ".sh", "shell": ".sh",
        "json": ".json",
        "yaml": ".yaml", "yml": ".yml",
        "toml": ".toml",
        "markdown": ".md", "md": ".md",
        "sql": ".sql",
        "ruby": ".rb", "rb": ".rb",
        "php": ".php",
        "swift": ".swift",
        "kotlin": ".kt", "kt": ".kt",
    }
    return ext_map.get(lang.lower(), ".txt")