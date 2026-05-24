"""Report generation for SkillBench.

Generates self-contained HTML reports and JSON result files.
"""

from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path

from .models import BenchReport, GradingResult, SkillInfo


def generate_report_html(
    skill_info: SkillInfo,
    report: BenchReport,
    grading_results: list[GradingResult],
) -> str:
    """Generate a self-contained HTML benchmark report."""
    ws_results = [r for r in grading_results if r.side == "with-skill"]
    wos_results = [r for r in grading_results if r.side == "without-skill"]
    ws_by_id = {r.eval_id: r for r in ws_results}
    wos_by_id = {r.eval_id: r for r in wos_results}

    grade_color = {
        "recommended": "#22c55e",
        "acceptable": "#f59e0b",
        "needs-improvement": "#ef4444",
    }.get(report.grade, "#888")

    sec_rows = ""
    for f in report.security_findings:
        sev = f.get("severity", "info")
        sev_color = {"critical": "#ef4444", "warning": "#f59e0b", "info": "#3b82f6"}.get(sev, "#888")
        sec_rows += (
            f'<tr><td><span style="color:{sev_color};font-weight:bold">'
            f'{sev.upper()}</span></td>'
            f'<td>{f.get("category","")}</td>'
            f'<td>{f.get("description","")}</td>'
            f'<td><code>{f.get("evidence","")[:80]}</code></td></tr>\n'
        )

    eval_rows = ""
    all_eval_ids = list(dict.fromkeys(
        [r.eval_id for r in ws_results] + [r.eval_id for r in wos_results]
    ))
    for eid in all_eval_ids:
        ws = ws_by_id.get(eid)
        wos = wos_by_id.get(eid)
        ws_pass = f"{ws.assertions_passed}/{ws.assertions_total}" if ws else "\u2014"
        wos_pass = f"{wos.assertions_passed}/{wos.assertions_total}" if wos else "\u2014"
        winner = ""
        if ws and wos:
            if ws.assertions_passed > wos.assertions_passed:
                winner = "\u2713 skill wins"
            elif ws.assertions_passed < wos.assertions_passed:
                winner = "\u2717 baseline wins"
            else:
                winner = "= tie"
        eval_rows += (
            f"<tr><td>{eid}</td><td>{ws_pass}</td>"
            f"<td>{wos_pass}</td><td>{winner}</td></tr>\n"
        )

    cost_html = _render_cost_section(report.cost)

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<title>SkillBench Report: {skill_info.name}</title>
<style>
  body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
         max-width: 900px; margin: 40px auto; padding: 0 20px; color: #1a1a1a; }}
  h1 {{ border-bottom: 2px solid #e5e7eb; padding-bottom: 12px; }}
  .score-box {{ display: inline-block; padding: 16px 32px; border-radius: 12px;
               background: {grade_color}22; border: 2px solid {grade_color};
               font-size: 2em; font-weight: bold; color: {grade_color}; }}
  .score-label {{ font-size: 0.5em; display: block; color: #666; font-weight: normal; }}
  .breakdown {{ display: flex; gap: 20px; margin: 20px 0; flex-wrap: wrap; }}
  .breakdown div {{ padding: 12px 20px; background: #f9fafb; border-radius: 8px;
                   border: 1px solid #e5e7eb; min-width: 120px; }}
  .breakdown .label {{ font-size: 0.85em; color: #666; }}
  .breakdown .value {{ font-size: 1.4em; font-weight: bold; }}
  table {{ width: 100%; border-collapse: collapse; margin: 16px 0; }}
  th, td {{ text-align: left; padding: 8px 12px; border-bottom: 1px solid #e5e7eb; }}
  th {{ background: #f9fafb; font-weight: 600; }}
  code {{ background: #f3f4f6; padding: 2px 6px; border-radius: 4px; font-size: 0.9em; }}
  .meta {{ color: #666; font-size: 0.9em; }}
  .grade {{ text-transform: uppercase; font-weight: bold; color: {grade_color}; }}
</style>
</head>
<body>
<h1>SkillBench Report: {skill_info.name}</h1>
<p class="meta">Generated {report.timestamp[:19]} UTC | {skill_info.file_count} files | {skill_info.line_count} lines</p>

<div class="score-box">
  {report.total_score}/100
  <span class="score-label">Benchmark Score \u2014 <span class="grade">{report.grade}</span></span>
</div>

<h2>Score Breakdown</h2>
<div class="breakdown">
  <div><div class="label">Correctness</div><div class="value">{report.correctness_score}/40</div></div>
  <div><div class="label">Security</div><div class="value">{report.security_score}/20</div></div>
  <div><div class="label">Completeness</div><div class="value">{report.completeness_score}/20</div></div>
  <div><div class="label">Robustness</div><div class="value">{report.robustness_score}/20</div></div>
</div>

<h2>Security Scan ({len(report.security_findings)} findings)</h2>
{"<p>No security issues found.</p>" if not sec_rows else f'''
<table>
<tr><th>Severity</th><th>Category</th><th>Description</th><th>Evidence</th></tr>
{sec_rows}
</table>'''}

<h2>Eval Comparison: With-Skill vs Without-Skill</h2>
{"<p>No eval cases graded yet. Run the benchmark round and then grade.</p>" if not eval_rows else f'''
<table>
<tr><th>Eval Case</th><th>With-Skill</th><th>Without-Skill</th><th>Winner</th></tr>
{eval_rows}
</table>'''}

<h2>Cost & Token Usage</h2>
{cost_html}

<h2>Skill Info</h2>
<table>
<tr><th>Property</th><th>Value</th></tr>
<tr><td>Name</td><td>{skill_info.name}</td></tr>
<tr><td>Path</td><td><code>{skill_info.path}</code></td></tr>
<tr><td>Files</td><td>{skill_info.file_count}</td></tr>
<tr><td>SKILL.md lines</td><td>{skill_info.line_count}</td></tr>
<tr><td>Has scripts/</td><td>{"Yes" if skill_info.has_scripts else "No"}</td></tr>
<tr><td>Has references/</td><td>{"Yes" if skill_info.has_references else "No"}</td></tr>
<tr><td>Triggers found</td><td>{len(skill_info.triggers)}</td></tr>
</table>

<hr>
<p class="meta">Generated by <strong>SkillBench</strong> \u2014 adversarial benchmarking for AI agent skills</p>
</body>
</html>"""


def generate_report_json(
    skill_info: SkillInfo,
    report: BenchReport,
    grading_results: list[GradingResult],
) -> dict:
    """Generate a JSON report for the results index."""
    return {
        "skill_name": report.skill_name,
        "skill_path": report.skill_path,
        "timestamp": report.timestamp,
        "total_score": report.total_score,
        "grade": report.grade,
        "scores": {
            "correctness": report.correctness_score,
            "security": report.security_score,
            "completeness": report.completeness_score,
            "robustness": report.robustness_score,
        },
        "security_findings_count": len(report.security_findings),
        "eval_results": [asdict(r) for r in grading_results],
        "cost": report.cost,
        "skill_info": {
            "files": skill_info.file_count,
            "lines": skill_info.line_count,
            "has_scripts": skill_info.has_scripts,
            "has_references": skill_info.has_references,
        },
    }


def _render_cost_section(cost: dict) -> str:
    if not cost:
        return "<p>No cost data available.</p>"

    total_tokens = cost.get("total_tokens", 0)
    total_dur = cost.get("total_duration_seconds", 0)
    total_cost = cost.get("total_estimated_cost_usd", 0)
    ws = cost.get("with_skill", {})
    wos = cost.get("without_skill", {})

    return f"""<div class="breakdown">
  <div><div class="label">Total Tokens</div><div class="value">{total_tokens:,}</div></div>
  <div><div class="label">Total Duration</div><div class="value">{total_dur:.0f}s</div></div>
  <div><div class="label">Est. Cost</div><div class="value">${total_cost:.4f}</div></div>
</div>
<table>
<tr><th>Side</th><th>Tokens</th><th>Input</th><th>Output</th><th>Duration</th><th>Model</th><th>Cost</th></tr>
<tr><td>With-Skill</td><td>{ws.get("total_tokens",0):,}</td>
    <td>{ws.get("input_tokens",0):,}</td><td>{ws.get("output_tokens",0):,}</td>
    <td>{ws.get("duration_seconds",0):.0f}s</td><td>{ws.get("model","\u2014")}</td>
    <td>${ws.get("estimated_cost_usd",0):.4f}</td></tr>
<tr><td>Without-Skill</td><td>{wos.get("total_tokens",0):,}</td>
    <td>{wos.get("input_tokens",0):,}</td><td>{wos.get("output_tokens",0):,}</td>
    <td>{wos.get("duration_seconds",0):.0f}s</td><td>{wos.get("model","\u2014")}</td>
    <td>${wos.get("estimated_cost_usd",0):.4f}</td></tr>
</table>"""
