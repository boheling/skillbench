"""Adversarial benchmarking engine.

Sets up benchmark rounds where a with-skill agent competes against
a without-skill baseline. Manages round directories, instructions,
cost tracking, and scoring.
"""

from __future__ import annotations

import json
import re
import shutil
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

import yaml

from .models import (
    BenchReport,
    CostData,
    EvalCase,
    GradingResult,
    MODEL_PRICING,
    SecurityFinding,
    SkillInfo,
)


# ==================================================================
# SKILL.md Parser
# ==================================================================

class SkillParser:
    """Parse a SKILL.md file to extract metadata."""

    @staticmethod
    def parse(skill_path: Path) -> SkillInfo:
        if skill_path.is_file() and skill_path.name == "SKILL.md":
            skill_dir = skill_path.parent
            md_path = skill_path
        elif skill_path.is_dir():
            md_path = skill_path / "SKILL.md"
            skill_dir = skill_path
        else:
            raise FileNotFoundError(f"Not a valid skill path: {skill_path}")

        if not md_path.exists():
            raise FileNotFoundError(f"No SKILL.md found at {md_path}")

        content = md_path.read_text(encoding="utf-8", errors="replace")
        name = skill_dir.name

        # Extract YAML frontmatter
        fm_name = None
        if content.startswith("---"):
            end = content.find("---", 3)
            if end > 0:
                try:
                    fm = yaml.safe_load(content[3:end])
                    if isinstance(fm, dict):
                        fm_name = fm.get("name", None)
                except yaml.YAMLError:
                    pass

        # Extract description
        description = ""
        lines = content.split("\n")
        for i, line in enumerate(lines):
            stripped = line.strip()
            if stripped and not stripped.startswith("#") and not stripped.startswith("---"):
                para_lines = []
                for j in range(i, min(i + 5, len(lines))):
                    if lines[j].strip():
                        para_lines.append(lines[j].strip())
                    else:
                        break
                description = " ".join(para_lines)[:300]
                break

        # Extract triggers
        triggers = []
        trigger_pattern = re.compile(
            r"(?:trigger|use when|invoke when|use this)[:\s]+(.+)",
            re.IGNORECASE,
        )
        for line in lines:
            m = trigger_pattern.search(line)
            if m:
                triggers.append(m.group(1).strip()[:200])

        # Extract capabilities
        capabilities = []
        cap_pattern = re.compile(r"^[-*]\s+\*?\*?(\w[\w\s]{3,50})\*?\*?", re.MULTILINE)
        for m in cap_pattern.finditer(content):
            cap = m.group(1).strip()
            if len(cap) > 5 and not cap.startswith("http"):
                capabilities.append(cap)
                if len(capabilities) >= 20:
                    break

        has_scripts = (skill_dir / "scripts").is_dir()
        has_references = (skill_dir / "references").is_dir()
        file_count = sum(1 for _ in skill_dir.rglob("*") if _.is_file())

        return SkillInfo(
            name=fm_name or name,
            path=str(skill_dir),
            description=description,
            triggers=triggers[:10],
            capabilities=capabilities,
            has_scripts=has_scripts,
            has_references=has_references,
            file_count=file_count,
            line_count=len(lines),
            raw_content=content,
        )


# ==================================================================
# Benchmark Runner
# ==================================================================

class BenchRunner:
    """Sets up and manages benchmark rounds."""

    def __init__(self, workspace: Path):
        self.workspace = workspace
        self.rounds_dir = workspace / "rounds"

    def next_round_number(self) -> int:
        if not self.rounds_dir.exists():
            return 1
        existing = [
            int(d.name.split("-")[1])
            for d in self.rounds_dir.iterdir()
            if d.is_dir() and d.name.startswith("round-")
        ]
        return max(existing, default=0) + 1

    def setup_round(
        self,
        skill_info: SkillInfo,
        eval_cases: list[EvalCase],
        security_findings: list[SecurityFinding],
    ) -> Path:
        num = self.next_round_number()
        rd = self.rounds_dir / f"round-{num:03d}"
        rd.mkdir(parents=True, exist_ok=True)

        meta = {
            "round": num,
            "type": "benchmark",
            "skill": skill_info.name,
            "skill_path": skill_info.path,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "eval_cases": [asdict(e) for e in eval_cases],
            "security_findings_count": len(security_findings),
            "status": "setup",
        }
        with open(rd / "round.yaml", "w") as f:
            yaml.dump(meta, f, default_flow_style=False, sort_keys=False)

        if security_findings:
            with open(rd / "security-findings.yaml", "w") as f:
                yaml.dump(
                    [asdict(s) for s in security_findings],
                    f, default_flow_style=False, sort_keys=False,
                )

        # Copy skill for reference
        skill_ref = rd / "skill-under-test"
        skill_ref.mkdir(exist_ok=True)
        skill_dir = Path(skill_info.path)
        for fpath in skill_dir.rglob("*"):
            if fpath.is_file():
                rel = fpath.relative_to(skill_dir)
                dest = skill_ref / rel
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(fpath, dest)

        for side in ("with-skill", "without-skill"):
            side_dir = rd / side
            side_dir.mkdir(exist_ok=True)
            (side_dir / "outputs").mkdir(exist_ok=True)
            instructions = self._build_instructions(skill_info, eval_cases, side)
            (side_dir / "INSTRUCTIONS.md").write_text(instructions)

        return rd

    def _build_instructions(
        self, skill_info: SkillInfo, eval_cases: list[EvalCase], side: str,
    ) -> str:
        lines = [f"# Benchmark — {side}\n"]

        if side == "with-skill":
            lines.append(
                "You have access to the skill under test. "
                "The SKILL.md content is in `../skill-under-test/SKILL.md`. "
                "Load it and follow its guidance to complete each eval case.\n"
            )
        else:
            lines.append(
                "You are the baseline agent. You do NOT have access to any skill "
                "guidance. Solve each task using only your built-in capabilities.\n"
            )

        lines.append("## Eval Cases\n")
        for ec in eval_cases:
            lines.append(f"### {ec.id}: {ec.name}\n")
            lines.append(f"**Task:** {ec.task_description}\n")
            lines.append(f"**Expected output type:** {ec.expected_output_type}\n")
            lines.append(f"**Save output to:** `outputs/{ec.id}/`\n")
            if ec.assertions:
                lines.append("**Will be graded on:**")
                for a in ec.assertions:
                    lines.append(f"- {a}")
            lines.append("")

        lines.append("## Metrics\n")
        lines.append("After completing all eval cases, save:\n")
        lines.append('- `timing.json` — `{"total_seconds": N}`')
        lines.append("- Any notes in `notes.md`\n")

        return "\n".join(lines)


# ==================================================================
# Cost Tracker
# ==================================================================

class CostTracker:
    """Track token usage and compute cost estimates."""

    @staticmethod
    def extract_from_round(round_dir: Path) -> dict:
        sides: dict[str, CostData] = {}

        for side in ("with-skill", "without-skill"):
            cd = CostData(side=side)
            side_dir = round_dir / side

            for timing_candidate in [
                side_dir / "outputs" / "timing.json",
                side_dir / "timing.json",
            ]:
                if timing_candidate.exists():
                    try:
                        timing = json.loads(timing_candidate.read_text())
                        cd.duration_seconds = timing.get("total_seconds", 0)
                    except Exception:
                        pass
                    break

            for usage_candidate in [
                side_dir / "outputs" / "usage.json",
                side_dir / "usage.json",
            ]:
                if usage_candidate.exists():
                    try:
                        usage = json.loads(usage_candidate.read_text())
                        cd.total_tokens = usage.get("total_tokens", 0)
                        cd.input_tokens = usage.get("input_tokens", 0)
                        cd.output_tokens = usage.get("output_tokens", 0)
                        cd.model = usage.get("model", "unknown")
                    except Exception:
                        pass
                    break

            if cd.total_tokens > 0:
                pricing = MODEL_PRICING.get(cd.model, MODEL_PRICING["default"])
                cd.estimated_cost_usd = (
                    (cd.input_tokens / 1_000_000) * pricing["input"]
                    + (cd.output_tokens / 1_000_000) * pricing["output"]
                )
            elif cd.duration_seconds > 0:
                est_tokens = int(cd.duration_seconds * 500)
                cd.total_tokens = est_tokens
                cd.input_tokens = int(est_tokens * 0.7)
                cd.output_tokens = int(est_tokens * 0.3)
                pricing = MODEL_PRICING["default"]
                cd.estimated_cost_usd = (
                    (cd.input_tokens / 1_000_000) * pricing["input"]
                    + (cd.output_tokens / 1_000_000) * pricing["output"]
                )
                cd.model = "estimated-from-duration"

            sides[side] = cd

        ws = sides.get("with-skill", CostData("with-skill"))
        wos = sides.get("without-skill", CostData("without-skill"))

        return {
            "with_skill": asdict(ws),
            "without_skill": asdict(wos),
            "total_tokens": ws.total_tokens + wos.total_tokens,
            "total_duration_seconds": ws.duration_seconds + wos.duration_seconds,
            "total_estimated_cost_usd": round(
                ws.estimated_cost_usd + wos.estimated_cost_usd, 4
            ),
        }


# ==================================================================
# Scoring
# ==================================================================

def compute_scores(
    grading_results: list[GradingResult],
    security_findings: list[SecurityFinding],
) -> BenchReport:
    """Compute the 0-100 quality score."""

    security_score = 20
    for f in security_findings:
        if f.severity == "critical":
            security_score -= 5
        elif f.severity == "warning":
            security_score -= 2
    security_score = max(0, security_score)

    ws_results = [r for r in grading_results if r.side == "with-skill"]
    wos_results = [r for r in grading_results if r.side == "without-skill"]

    ws_total = sum(r.assertions_total for r in ws_results)
    ws_passed = sum(r.assertions_passed for r in ws_results)
    correctness_score = round(40 * (ws_passed / ws_total)) if ws_total > 0 else 0

    ws_with_output = sum(1 for r in ws_results if r.has_output)
    completeness_score = round(20 * (ws_with_output / len(ws_results))) if ws_results else 0

    wins = 0
    comparisons = 0
    ws_by_id = {r.eval_id: r for r in ws_results}
    wos_by_id = {r.eval_id: r for r in wos_results}
    for eid in ws_by_id:
        if eid in wos_by_id:
            comparisons += 1
            if ws_by_id[eid].assertions_passed > wos_by_id[eid].assertions_passed:
                wins += 1
            elif ws_by_id[eid].assertions_passed == wos_by_id[eid].assertions_passed:
                wins += 0.5
    robustness_score = round(20 * (wins / comparisons)) if comparisons > 0 else 0

    total = security_score + correctness_score + completeness_score + robustness_score
    if total >= 75:
        grade = "recommended"
    elif total >= 50:
        grade = "acceptable"
    else:
        grade = "needs-improvement"

    return BenchReport(
        skill_name="",
        skill_path="",
        timestamp=datetime.now(timezone.utc).isoformat(),
        security_findings=[asdict(f) for f in security_findings],
        security_score=security_score,
        correctness_score=correctness_score,
        completeness_score=completeness_score,
        robustness_score=robustness_score,
        total_score=total,
        grade=grade,
    )
