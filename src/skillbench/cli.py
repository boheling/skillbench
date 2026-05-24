"""SkillBench CLI — adversarial benchmarking for AI agent skills."""

from __future__ import annotations

import json
import sys
from dataclasses import asdict
from pathlib import Path

import click
import yaml


@click.group()
@click.version_option(package_name="skillbench")
def cli():
    """SkillBench — adversarial benchmarking for AI agent skills."""


@cli.command()
@click.argument("skill_path", type=click.Path(exists=True))
def scan(skill_path: str):
    """Run security scan on a skill folder."""
    from .bench import SkillParser
    from .security import SecurityScanner

    sp = Path(skill_path)
    info = SkillParser.parse(sp)
    findings = SecurityScanner.scan(sp)

    click.echo(f"Skill: {info.name}")
    click.echo(f"Files: {info.file_count} | Lines: {info.line_count}")
    click.echo()

    if not findings:
        click.echo("No security issues found.")
    else:
        critical = sum(1 for f in findings if f.severity == "critical")
        warning = sum(1 for f in findings if f.severity == "warning")
        info_count = sum(1 for f in findings if f.severity == "info")
        click.echo(f"Findings: {critical} critical, {warning} warning, {info_count} info")
        click.echo()
        for f in findings:
            click.echo(f"  [{f.severity.upper()}] {f.category}: {f.description}")
            if f.evidence:
                click.echo(f"         {f.evidence[:100]}")


@cli.command()
@click.argument("skill_path", type=click.Path(exists=True))
@click.option("--workspace", "-w", type=click.Path(), default=None,
              help="Workspace directory (default: ./benchmarks)")
@click.option("--evals", "-e", type=click.Path(exists=True), default=None,
              help="YAML file with eval cases")
def run(skill_path: str, workspace: str | None, evals: str | None):
    """Set up a benchmark round: parse skill, scan security, create round."""
    from .bench import BenchRunner, SkillParser
    from .models import EvalCase
    from .security import SecurityScanner

    sp = Path(skill_path)
    info = SkillParser.parse(sp)
    findings = SecurityScanner.scan(sp)

    click.echo(f"Skill: {info.name}")
    click.echo(f"Security: {len(findings)} findings")

    cases: list[EvalCase] = []
    if evals:
        raw = yaml.safe_load(Path(evals).read_text())
        cases = [EvalCase(**{k: v for k, v in ec.items()
                             if k in EvalCase.__dataclass_fields__})
                 for ec in raw]
        click.echo(f"Loaded {len(cases)} eval cases from {evals}")
    else:
        cases = [
            EvalCase(
                id="eval-01",
                name="basic-functionality",
                task_description=(
                    f"Use the '{info.name}' skill to perform its primary function. "
                    f"Description: {info.description[:200]}"
                ),
                expected_output_type="text",
                assertions=["output_exists", "output_non_empty"],
            ),
        ]
        click.echo("Generated 1 default eval case (provide --evals for more)")

    ws = Path(workspace) if workspace else Path.cwd() / "benchmarks"
    runner = BenchRunner(ws)
    rd = runner.setup_round(info, cases, findings)

    click.echo(f"\nBenchmark round: {rd}")
    click.echo()
    click.echo("Next steps:")
    click.echo(f"  1. WITH-SKILL agent   -> read {rd}/with-skill/INSTRUCTIONS.md")
    click.echo(f"  2. WITHOUT-SKILL agent -> read {rd}/without-skill/INSTRUCTIONS.md")
    click.echo(f"  3. Grade:  skillbench grade {rd}")
    click.echo(f"  4. Report: skillbench report {rd}")


@cli.command()
@click.argument("round_dir", type=click.Path(exists=True))
def grade(round_dir: str):
    """Grade a completed benchmark round."""
    from .grading import BenchGrader

    rd = Path(round_dir)
    results = BenchGrader.grade_round(rd)

    click.echo(f"Graded {len(results)} eval/side combinations:\n")
    for r in results:
        status = "PASS" if r.assertions_passed == r.assertions_total else "PARTIAL"
        if not r.has_output:
            status = "NO OUTPUT"
        click.echo(
            f"  {r.side:16s} | {r.eval_id:12s} | "
            f"{r.assertions_passed}/{r.assertions_total} assertions | {status}"
        )

    grading_path = rd / "grading.json"
    with open(grading_path, "w") as f:
        json.dump([asdict(r) for r in results], f, indent=2)
    click.echo(f"\nSaved: {grading_path}")


@cli.command()
@click.argument("round_dir", type=click.Path(exists=True))
@click.option("--output", "-o", type=click.Path(), default=None,
              help="Output HTML file (default: <round_dir>/report.html)")
def report(round_dir: str, output: str | None):
    """Generate HTML + JSON benchmark report."""
    from .bench import CostTracker, SkillParser, compute_scores
    from .grading import BenchGrader
    from .models import GradingResult, SecurityFinding
    from .report import generate_report_html, generate_report_json

    rd = Path(round_dir)
    meta = yaml.safe_load((rd / "round.yaml").read_text())

    skill_path = Path(meta["skill_path"])
    info = SkillParser.parse(skill_path)

    sec_path = rd / "security-findings.yaml"
    sec_findings: list[SecurityFinding] = []
    if sec_path.exists():
        raw_sec = yaml.safe_load(sec_path.read_text()) or []
        sec_findings = [SecurityFinding(**s) for s in raw_sec]

    grading_path = rd / "grading.json"
    if grading_path.exists():
        raw_gr = json.loads(grading_path.read_text())
        grading_results = [GradingResult(**{k: v for k, v in g.items()
                                            if k in GradingResult.__dataclass_fields__})
                           for g in raw_gr]
    else:
        grading_results = BenchGrader.grade_round(rd)
        with open(grading_path, "w") as f:
            json.dump([asdict(r) for r in grading_results], f, indent=2)

    bench_report = compute_scores(grading_results, sec_findings)
    bench_report.skill_name = info.name
    bench_report.skill_path = info.path
    bench_report.cost = CostTracker.extract_from_round(rd)

    html = generate_report_html(info, bench_report, grading_results)
    out_path = Path(output) if output else rd / "report.html"
    out_path.write_text(html)

    # Also save JSON report
    report_json = generate_report_json(info, bench_report, grading_results)
    json_path = rd / "report.json"
    with open(json_path, "w") as f:
        json.dump(report_json, f, indent=2)

    click.echo(f"Skill:    {info.name}")
    click.echo(f"Score:    {bench_report.total_score}/100 ({bench_report.grade})")
    click.echo(f"  Correctness:  {bench_report.correctness_score}/40")
    click.echo(f"  Security:     {bench_report.security_score}/20")
    click.echo(f"  Completeness: {bench_report.completeness_score}/20")
    click.echo(f"  Robustness:   {bench_report.robustness_score}/20")
    if bench_report.cost:
        cost = bench_report.cost
        click.echo(f"\nCost:")
        click.echo(f"  Tokens:   {cost.get('total_tokens', 0):,}")
        click.echo(f"  Duration: {cost.get('total_duration_seconds', 0):.0f}s")
        click.echo(f"  Est. $:   ${cost.get('total_estimated_cost_usd', 0):.4f}")
    click.echo(f"\nReport: {out_path}")
    click.echo(f"JSON:   {json_path}")


def main():
    cli()
