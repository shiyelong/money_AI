"""
Anti-scam evaluation module.
Two-layer defense: keyword pattern matching + LLM reasoning.
"""

import json
import os
from typing import Optional
from dataclasses import dataclass, field

from core.llm import chat_json


PATTERNS_PATH = os.path.join(
    os.path.dirname(os.path.dirname(__file__)),
    "data", "scam_patterns.json",
)


@dataclass
class ScamResult:
    score: int            # 0-100, higher = safer
    risk_level: str       # safe / low / medium / high / critical
    flags: list[str]      # triggered patterns
    reason: str           # LLM explanation
    suggested_action: str # proceed / investigate / reject


def _load_patterns() -> list[dict]:
    if not os.path.exists(PATTERNS_PATH):
        return []
    with open(PATTERNS_PATH) as f:
        data = json.load(f)
    return data.get("patterns", [])


def _keyword_check(text: str, patterns: list[dict]) -> list[str]:
    """First pass: keyword matching against known scam patterns."""
    text_lower = text.lower()
    triggered = []
    for p in patterns:
        for kw in p.get("keywords", []):
            if kw.lower() in text_lower:
                triggered.append(f"[{p['severity']}] {p['name']}: {kw}")
                break
    return triggered


def _llm_evaluate(opportunity_text: str, flags: list[str]) -> dict:
    """Second pass: LLM reasoning for deep scam analysis."""
    flags_text = "\n".join(flags) if flags else "None detected"

    prompt = (
        "You are a scam detection expert. Analyze this opportunity and return a JSON assessment.\n\n"
        f"OPPORTUNITY:\n{opportunity_text[:3000]}\n\n"
        f"KEYWORD FLAGS:\n{flags_text}\n\n"
        "Return JSON with:\n"
        "- score: 0-100 (higher = more trustworthy)\n"
        "- risk_level: safe|low|medium|high|critical\n"
        "- flags: array of triggered scam indicators\n"
        "- reason: detailed reasoning in Chinese\n"
        "- suggested_action: proceed|investigate|reject\n\n"
        "Be realistic: legitimate high-skill tech work exists and pays well. "
        "Only flag clear scams (pyramid, 'easy money', upfront payment)."
    )

    try:
        result = chat_json(
            messages=[{"role": "user", "content": prompt}],
            temperature=0.1,
        )
        return result
    except Exception as e:
        return {
            "score": 30,
            "risk_level": "unknown",
            "flags": flags,
            "reason": f"LLM evaluation failed: {e}",
            "suggested_action": "investigate",
        }


TRUSTED_SOURCES = {"github_bounty", "search_github", "github", "agent_china", "fallback_china", "agent_register", "hackerone"}
TRUSTED_DOMAINS = {"proginn.com", "codemart.com", "zbj.com", "juejin.cn", "csdn.net",
                   "zhihu.com", "oschina.net", "2.taobao.com", "xianyu",
                   "yangkeduo.com", "pinduoduo.com", "mms.pinduoduo.com",
                   "open.pinduoduo.com", "mobile.yangkeduo.com",
                   "hackerone.com", "fiverr.com", "upwork.com",
                   "freelancer.com", "intigriti.com", "bugcrowd.com"}


def evaluate(opportunity_text: str, context: Optional[dict] = None) -> ScamResult:
    """
    Two-layer scam evaluation: keyword matching + LLM reasoning.
    If source is a trusted platform (GitHub, 国内技术平台), apply trust bonus.
    """
    patterns = _load_patterns()
    flags = _keyword_check(opportunity_text, patterns)

    source = (context or {}).get("source", "")
    url = (context or {}).get("url", "")
    is_trusted_source = any(s in source.lower() for s in TRUSTED_SOURCES)
    is_trusted_domain = any(d in url.lower() for d in TRUSTED_DOMAINS)

    # Skip LLM evaluation for trusted platforms
    if is_trusted_source or is_trusted_domain:
        score = 85
        for f in flags:
            if "critical" in f.lower():
                score -= 20
            elif "high" in f.lower():
                score -= 10
        score = max(50, min(100, score))
        return ScamResult(
            score=score,
            risk_level="low" if score >= 70 else "medium",
            flags=flags,
            reason=f"国内可信平台来源 — 信任加分。评分: {score}/100",
            suggested_action="proceed" if score >= 55 else "investigate",
        )

    # Non-GitHub sources: use LLM evaluation
    llm_result = _llm_evaluate(opportunity_text, flags)

    score = llm_result.get("score", 50)
    if isinstance(score, (int, float)):
        score = max(0, min(100, int(score)))
    else:
        score = 50

    risk_level = llm_result.get("risk_level", "medium")
    reason = llm_result.get("reason", "")
    suggested_action = llm_result.get("suggested_action", "investigate")
    all_flags = list(set(flags + llm_result.get("flags", [])))

    return ScamResult(
        score=score,
        risk_level=risk_level,
        flags=all_flags,
        reason=reason,
        suggested_action=suggested_action,
    )


def is_safe(result: ScamResult) -> bool:
    """Can we proceed with this opportunity?"""
    if result.score >= 60:
        return True
    if result.suggested_action == "proceed" and result.score >= 50:
        return True
    return False
