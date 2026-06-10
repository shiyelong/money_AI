"""
Producer — 产出"可直接发布/上架"的真实可交付物，这是 Agent 赚钱的主线。

两类交付物：
  article  → 一篇可直接贴到 掘金/CSDN/公众号 的完整技术文章
             (含标题、标签、正文、可运行代码、发布清单)
  tool     → 一个完整可用的小工具/脚本项目
             (含 README、源码、用法、可上架/变现说明)

产出后状态为 ready_to_publish，由人工 review → 发布 → 用
`python -m agent.main confirm-income` 把真实到账记入账本。
"""

import json
import re
import os
from pathlib import Path
from datetime import datetime

from core.llm import chat, chat_json
from core.memory import log_deliverable, init_db

DELIVERABLES_DIR = Path(__file__).resolve().parent.parent / "deliverables"


def _slug(text: str, maxlen: int = 40) -> str:
    s = re.sub(r"[^\w\u4e00-\u9fff]+", "_", text).strip("_")
    return s[:maxlen] or "untitled"


def _extract_code_blocks(markdown: str) -> list[tuple[str, str, str]]:
    """提取 ```lang [filename]\n...``` 代码块。返回 (lang, filename, code)。"""
    blocks = []
    for m in re.finditer(r"```([\w+\-]*)\s*([^\n]*)\n(.*?)```", markdown, re.DOTALL):
        lang = (m.group(1) or "").strip().lower()
        hint = (m.group(2) or "").strip()
        code = m.group(3).strip()
        blocks.append((lang, hint, code))
    return blocks


_EXT = {
    "python": ".py", "py": ".py", "javascript": ".js", "js": ".js",
    "typescript": ".ts", "ts": ".ts", "go": ".go", "rust": ".rs",
    "java": ".java", "c": ".c", "cpp": ".cpp", "bash": ".sh", "shell": ".sh",
    "html": ".html", "css": ".css", "json": ".json", "yaml": ".yaml",
    "sql": ".sql", "markdown": ".md", "md": ".md",
}


# ═══════════════════════════════════════════════════════════
# 文章
# ═══════════════════════════════════════════════════════════

def _gen_article(topic: str, hint: str) -> str:
    prompt = f"""你是一位资深中文技术博主，在掘金/CSDN 有大量读者。
请围绕主题写一篇**可直接发布**的高质量原创技术文章。

主题: {topic}
补充背景: {hint or '无'}

硬性要求:
1. 用中文写，1500-2800 字，面向中高级开发者。
2. 结构清晰: 引言(为什么重要) → 原理/背景 → 实战(可运行代码) → 常见坑 → 总结。
3. 代码必须**真实可运行**、准确无误，用 ```语言 标注，附必要注释。
4. 内容必须真实准确，不要编造不存在的 API、库或数据。
5. 有实用价值，读者读完能直接上手。不要写空话套话。
6. 开头第一行用 `# 标题` 给出吸引人的标题。

直接输出文章 Markdown 正文，不要任何额外说明。"""
    return chat(messages=[{"role": "user", "content": prompt}],
                temperature=0.6, max_tokens=4096)


def _save_article(topic: str, content: str, meta: dict) -> Path:
    title = meta.get("title") or topic
    out_dir = DELIVERABLES_DIR / f"article_{_slug(title)}_{datetime.now():%Y%m%d_%H%M%S}"
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "ARTICLE.md").write_text(content, encoding="utf-8")
    return out_dir


# ═══════════════════════════════════════════════════════════
# 工具
# ═══════════════════════════════════════════════════════════

def _gen_tool(topic: str, hint: str) -> str:
    prompt = f"""你是一位专业开发者。请创建一个**完整、可直接运行**的小工具/脚本项目，
解决一个真实、常见的开发需求，可以开源发布或作为付费资源上架。

需求方向: {topic}
补充背景: {hint or '无'}

硬性要求:
1. 代码完整可运行，无伪代码、无 TODO 占位。优先用 Python 标准库，减少依赖。
2. 每个文件用 ```python 文件名.py 的形式给出(在语言后写明文件名)。
3. 必须包含: 主程序源码、一个 `README.md`(含安装、用法、示例)。
4. 功能聚焦、真实有用，普通开发者能直接拿来用。
5. 第一行用 `# 工具名` 给出项目名称。

直接输出 Markdown，每个文件一个代码块。"""
    return chat(messages=[{"role": "user", "content": prompt}],
                temperature=0.4, max_tokens=4096)


def _save_tool(topic: str, content: str, meta: dict) -> Path:
    title = meta.get("title") or topic
    out_dir = DELIVERABLES_DIR / f"tool_{_slug(title)}_{datetime.now():%Y%m%d_%H%M%S}"
    out_dir.mkdir(parents=True, exist_ok=True)

    # 完整说明留底
    (out_dir / "_GENERATED.md").write_text(content, encoding="utf-8")

    blocks = _extract_code_blocks(content)
    wrote_readme = False
    idx = 0
    for lang, hint_name, code in blocks:
        # 文件名：优先用代码块标注的文件名
        fname = ""
        m = re.search(r"[\w./\-]+\.\w+", hint_name)
        if m:
            fname = m.group(0).lstrip("./")
        if not fname:
            if lang in ("markdown", "md") and not wrote_readme:
                fname = "README.md"
            else:
                idx += 1
                fname = f"file_{idx}{_EXT.get(lang, '.txt')}"
        if fname.lower() == "readme.md":
            wrote_readme = True
        target = out_dir / fname
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(code, encoding="utf-8")

    if not wrote_readme:
        # 从正文非代码部分凑一个 README
        prose = re.sub(r"```.*?```", "", content, flags=re.DOTALL).strip()
        (out_dir / "README.md").write_text(prose or f"# {title}\n", encoding="utf-8")
    return out_dir


# ═══════════════════════════════════════════════════════════
# 元数据 + 发布清单
# ═══════════════════════════════════════════════════════════

def _gen_metadata(kind: str, topic: str, content: str) -> dict:
    platform_hint = ("掘金, CSDN, 公众号, 知乎" if kind == "article"
                     else "GitHub, 掘金(开源推广), 爱发电, 模板市场")
    prompt = f"""为下面这份{'技术文章' if kind == 'article' else '工具项目'}生成发布元数据。
内容(节选):
---
{content[:2500]}
---
返回 JSON:
- title: 精炼吸引人的标题(中文)
- tags: 3-6 个标签数组
- platforms: 推荐发布平台数组(从这些里选: {platform_hint})
- est_value: 现实的预估收益(人民币区间字符串，保守估计)
- summary: 一句话摘要
- publish_steps: 发布步骤数组(具体到在哪个平台怎么发、怎么收款)"""
    try:
        data = chat_json(messages=[{"role": "user", "content": prompt}], temperature=0.4)
        if isinstance(data, list):
            data = data[0] if data else {}
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _write_manifest(out_dir: Path, kind: str, topic: str, meta: dict):
    title = meta.get("title") or topic
    tags = meta.get("tags") or []
    platforms = meta.get("platforms") or []
    if isinstance(tags, str):
        tags = [t.strip() for t in tags.split(",") if t.strip()]
    if isinstance(platforms, str):
        platforms = [p.strip() for p in platforms.split(",") if p.strip()]
    steps = meta.get("publish_steps") or []
    if isinstance(steps, str):
        steps = [steps]

    # 元数据为空时给出合理兜底，保证发布信息始终可用
    if not platforms:
        platforms = (["掘金", "CSDN", "知乎"] if kind == "article"
                     else ["GitHub", "掘金"])
    if not tags:
        tags = [w for w in re.split(r"[\s，,、:：]+", topic) if len(w) > 1][:5] or ["技术"]
    est_value = meta.get("est_value") or ("50-300 元（稿费+激励+涨粉）"
                                          if kind == "article" else "开源涨粉 / 付费下载 30-200 元")
    summary = meta.get("summary") or title

    manifest = {
        "kind": kind,
        "title": title,
        "topic": topic,
        "tags": tags,
        "platforms": platforms,
        "est_value": est_value,
        "summary": summary,
        "status": "ready_to_publish",
        "created_at": datetime.now().isoformat(),
    }
    (out_dir / "MANIFEST.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

    # 人类可读的发布清单
    lines = [f"# 发布清单: {title}", "",
             f"- 类型: {kind}",
             f"- 建议平台: {', '.join(platforms) or '掘金 / CSDN'}",
             f"- 标签: {', '.join(tags) or '—'}",
             f"- 预估收益: {manifest['est_value']}", "",
             "## 发布步骤", ""]
    if steps:
        lines += [f"{i+1}. {s}" for i, s in enumerate(steps)]
    else:
        lines += ["1. 登录目标平台", "2. 新建文章/仓库，粘贴内容", "3. 填写标题与标签后发布",
                  "4. 开通收益/激励计划"]
    lines += ["", "## 收款后入账", "",
              "发布并实际收到钱后，运行:", "",
              "```bash",
              f'python -m agent.main confirm-income --amount <金额> --note "{title[:30]}"',
              "```", ""]
    (out_dir / "PUBLISH.md").write_text("\n".join(lines), encoding="utf-8")
    return manifest


# ═══════════════════════════════════════════════════════════
# 对外入口
# ═══════════════════════════════════════════════════════════

def produce(kind: str, topic: str, hint: str = "") -> dict:
    """
    产出一个完整可交付物并落盘 + 入库。
    kind: 'article' | 'tool'
    返回: {status, kind, title, path, manifest, files} 或 {error}
    """
    kind = (kind or "article").lower()
    if kind not in ("article", "tool"):
        kind = "article"

    DELIVERABLES_DIR.mkdir(parents=True, exist_ok=True)
    init_db()

    print(f"  [Producer] ✍️  生成{('文章' if kind == 'article' else '工具')}: {topic[:60]}")

    try:
        content = _gen_article(topic, hint) if kind == "article" else _gen_tool(topic, hint)
    except Exception as e:
        return {"error": f"内容生成失败: {e}"}

    if not content or len(content.strip()) < 200:
        return {"error": "生成内容过短，判定失败"}

    # 标题：取正文第一个 # 标题
    m = re.search(r"^#\s+(.+)$", content, re.MULTILINE)
    first_title = m.group(1).strip() if m else topic

    meta = _gen_metadata(kind, topic, content)
    meta.setdefault("title", first_title)

    out_dir = (_save_article(topic, content, meta) if kind == "article"
               else _save_tool(topic, content, meta))
    manifest = _write_manifest(out_dir, kind, topic, meta)

    deliverable_id = log_deliverable(
        kind=kind,
        title=manifest["title"],
        path=str(out_dir),
        platforms=", ".join(manifest["platforms"]),
        tags=", ".join(manifest["tags"]),
        est_value=str(manifest["est_value"]),
        summary=manifest["summary"],
    )

    files = [str(p) for p in out_dir.iterdir()]
    print(f"  [Producer] ✅ 完成 #{deliverable_id}: {manifest['title'][:50]}")
    print(f"             目录: {out_dir}")
    print(f"             平台: {', '.join(manifest['platforms']) or '掘金/CSDN'}  预估: {manifest['est_value']}")

    return {
        "status": "delivered",
        "deliverable_id": deliverable_id,
        "kind": kind,
        "title": manifest["title"],
        "path": str(out_dir),
        "manifest": manifest,
        "files": files,
    }
