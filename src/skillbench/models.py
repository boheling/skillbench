"""Data models for SkillBench.

All domain objects are plain dataclasses. No ORM, no database —
results are JSON/YAML on disk.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path


@dataclass
class SkillInfo:
    """Parsed metadata from a SKILL.md file."""
    name: str
    path: str
    description: str = ""
    triggers: list[str] = field(default_factory=list)
    capabilities: list[str] = field(default_factory=list)
    has_scripts: bool = False
    has_references: bool = False
    file_count: int = 0
    line_count: int = 0
    raw_content: str = ""


@dataclass
class SecurityFinding:
    """A single security issue found during static analysis."""
    severity: str  # "critical", "warning", "info"
    category: str  # e.g. "hardcoded-key", "shell-injection"
    description: str
    line_number: int = 0
    evidence: str = ""


@dataclass
class EvalCase:
    """A benchmark eval case."""
    id: str
    name: str
    task_description: str
    expected_output_type: str  # "file", "structured_data", "code", "text"
    assertions: list[str] = field(default_factory=list)
    timeout_seconds: int = 300
    requires_auth: bool = False
    notes: str = ""


@dataclass
class GradingResult:
    """Result of grading one eval case for one side."""
    eval_id: str
    side: str  # "with-skill" or "without-skill"
    assertions_total: int = 0
    assertions_passed: int = 0
    assertions_detail: list[dict] = field(default_factory=list)
    output_files: list[str] = field(default_factory=list)
    has_output: bool = False


@dataclass
class BenchReport:
    """Full benchmark report for a skill."""
    skill_name: str
    skill_path: str
    timestamp: str = ""
    # Security
    security_findings: list[dict] = field(default_factory=list)
    security_score: int = 20  # out of 20
    # Grading
    eval_results: list[dict] = field(default_factory=list)
    correctness_score: int = 0  # out of 40
    completeness_score: int = 0  # out of 20
    robustness_score: int = 0  # out of 20
    # Total
    total_score: int = 0  # out of 100
    grade: str = ""  # "needs-improvement" / "acceptable" / "recommended"
    # Cost tracking
    cost: dict = field(default_factory=dict)


@dataclass
class CostData:
    """Token usage and cost for one side of a benchmark round."""
    side: str
    total_tokens: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    duration_seconds: float = 0.0
    estimated_cost_usd: float = 0.0
    model: str = "unknown"


# Pricing per 1M tokens (March 2026 estimates)
MODEL_PRICING = {
    "opus":    {"input": 15.0, "output": 75.0},
    "sonnet":  {"input": 3.0,  "output": 15.0},
    "haiku":   {"input": 0.25, "output": 1.25},
    "default": {"input": 3.0,  "output": 15.0},
}
