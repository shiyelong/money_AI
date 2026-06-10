"""
Agent state - tracks everything across the survival loop.
"""

from dataclasses import dataclass, field
from typing import Optional


@dataclass
class Opportunity:
    title: str
    description: str
    source: str                 # how it was found (url, search query, etc.)
    url: str = ""
    potential_income: str = ""
    risk_score: int = 50
    kind: str = "article"       # article | tool — 决定产出哪种交付物
    scam_flags: list[str] = field(default_factory=list)
    action: str = "pending"     # pending | approved | rejected | done | failed
    reason: str = ""


@dataclass
class SurvivalState:
    # loop control
    cycle: int = 0
    max_cycles: int = 10
    paused: bool = False

    # accumulated discoveries
    opportunities: list[Opportunity] = field(default_factory=list)
    current: Optional[Opportunity] = None

    # financial tracking
    balance: float = 0.0
    total_earned: float = 0.0
    total_lost: float = 0.0

    # recent activity for reflection
    last_action: str = ""
    last_result: str = ""
    errors: list[str] = field(default_factory=list)
