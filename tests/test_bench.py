"""Tests for SkillBench."""

import json
from pathlib import Path

import pytest
import yaml

from skillbench.bench import BenchRunner, SkillParser, compute_scores
from skillbench.grading import BenchGrader
from skillbench.models import BenchReport, EvalCase, GradingResult, SecurityFinding, SkillInfo
from skillbench.report import generate_report_html, generate_report_json
from skillbench.security import SecurityScanner


class TestSkillParser:
    def test_parse_minimal(self, tmp_path):
        skill_dir = tmp_path / "my-skill"
        skill_dir.mkdir()
        (skill_dir / "SKILL.md").write_text("# My Skill\n\nDoes cool things.\n")
        info = SkillParser.parse(skill_dir)
        assert info.name == "my-skill"
        assert "cool things" in info.description.lower()

    def test_parse_frontmatter(self, tmp_path):
        skill_dir = tmp_path / "test-skill"
        skill_dir.mkdir()
        (skill_dir / "SKILL.md").write_text("---\nname: fancy\n---\n# Title\n")
        info = SkillParser.parse(skill_dir)
        assert info.name == "fancy"

    def test_parse_missing(self, tmp_path):
        with pytest.raises(FileNotFoundError):
            SkillParser.parse(tmp_path / "nope")


class TestSecurityScanner:
    def test_clean(self, tmp_path):
        skill_dir = tmp_path / "clean"
        skill_dir.mkdir()
        (skill_dir / "SKILL.md").write_text("# Clean\n\nSafe skill.\n")
        assert len(SecurityScanner.scan(skill_dir)) == 0

    def test_hardcoded_key(self, tmp_path):
        skill_dir = tmp_path / "bad"
        skill_dir.mkdir()
        (skill_dir / "SKILL.md").write_text('api_key = "sk-abc123def456ghi789jklmnopqrst"\n')
        findings = SecurityScanner.scan(skill_dir)
        assert any(f.severity == "critical" for f in findings)

    def test_skips_source_code(self, tmp_path):
        skill_dir = tmp_path / "src-skill"
        skill_dir.mkdir()
        (skill_dir / "SKILL.md").write_text("# Skill\n")
        src = skill_dir / "src"
        src.mkdir()
        (src / "app.ts").write_text('const x = `${process.env.KEY}`;\n')
        findings = SecurityScanner.scan(skill_dir)
        assert len(findings) == 0  # src/ is skipped


class TestBenchRunner:
    def test_setup_round(self, tmp_path):
        ws = tmp_path / "workspace"
        runner = BenchRunner(ws)
        skill_dir = tmp_path / "skill"
        skill_dir.mkdir()
        (skill_dir / "SKILL.md").write_text("# Test\n")
        info = SkillInfo(name="test", path=str(skill_dir))
        cases = [EvalCase(id="e1", name="basic", task_description="Do it",
                          expected_output_type="text")]
        rd = runner.setup_round(info, cases, [])
        assert (rd / "round.yaml").exists()
        assert (rd / "with-skill" / "INSTRUCTIONS.md").exists()
        assert (rd / "without-skill" / "INSTRUCTIONS.md").exists()

    def test_round_numbering(self, tmp_path):
        ws = tmp_path / "ws"
        runner = BenchRunner(ws)
        assert runner.next_round_number() == 1
        (ws / "rounds" / "round-001").mkdir(parents=True)
        assert runner.next_round_number() == 2


class TestGrading:
    def _make_round(self, tmp_path, eval_cases, ws_files=None, wos_files=None):
        rd = tmp_path / "round-001"
        rd.mkdir()
        meta = {"round": 1, "type": "benchmark", "skill": "test",
                "skill_path": str(tmp_path),
                "eval_cases": [{k: v for k, v in ec.__dict__.items()} for ec in eval_cases]}
        (rd / "round.yaml").write_text(yaml.dump(meta))
        for side, files in [("with-skill", ws_files), ("without-skill", wos_files)]:
            side_dir = rd / side / "outputs"
            side_dir.mkdir(parents=True)
            if files:
                for ec_id, fmap in files.items():
                    ec_dir = side_dir / ec_id
                    ec_dir.mkdir()
                    for fname, content in fmap.items():
                        (ec_dir / fname).write_text(content)
        return rd

    def test_grade_pass(self, tmp_path):
        cases = [EvalCase(id="e1", name="t", task_description="x",
                          expected_output_type="text",
                          assertions=["output_exists", "output_non_empty"])]
        rd = self._make_round(tmp_path, cases,
                              ws_files={"e1": {"out.txt": "hello"}},
                              wos_files={"e1": {"out.txt": "hi"}})
        results = BenchGrader.grade_round(rd)
        ws = [r for r in results if r.side == "with-skill"][0]
        assert ws.assertions_passed == 2

    def test_grade_json(self, tmp_path):
        cases = [EvalCase(id="e1", name="t", task_description="x",
                          expected_output_type="structured_data",
                          assertions=["output_exists", "json_valid"])]
        rd = self._make_round(tmp_path, cases,
                              ws_files={"e1": {"data.json": '{"k":"v"}'}},
                              wos_files={"e1": {"data.json": "bad"}})
        results = BenchGrader.grade_round(rd)
        ws = [r for r in results if r.side == "with-skill"][0]
        wos = [r for r in results if r.side == "without-skill"][0]
        assert ws.assertions_passed == 2
        assert wos.assertions_passed == 1

    def test_domain_assertions(self, tmp_path):
        cases = [EvalCase(id="e1", name="t", task_description="x",
                          expected_output_type="file",
                          assertions=["fasta_format"])]
        rd = self._make_round(tmp_path, cases,
                              ws_files={"e1": {"seq.fasta": ">human_hba\nMVLSPADK\n"}},
                              wos_files={"e1": {"seq.txt": "just text"}})
        results = BenchGrader.grade_round(rd)
        ws = [r for r in results if r.side == "with-skill"][0]
        wos = [r for r in results if r.side == "without-skill"][0]
        assert ws.assertions_passed == 1
        assert wos.assertions_passed == 0


class TestScoring:
    def test_perfect(self):
        grading = [
            GradingResult("e1", "with-skill", 2, 2, [], ["f"], True),
            GradingResult("e1", "without-skill", 2, 1, [], ["f"], True),
        ]
        report = compute_scores(grading, [])
        assert report.total_score == 100
        assert report.grade == "recommended"

    def test_security_penalty(self):
        findings = [SecurityFinding("critical", "key", "Bad")]
        grading = [
            GradingResult("e1", "with-skill", 1, 1, [], ["f"], True),
            GradingResult("e1", "without-skill", 1, 1, [], ["f"], True),
        ]
        report = compute_scores(grading, findings)
        assert report.security_score == 15


class TestReport:
    def test_html(self):
        info = SkillInfo(name="test", path="/tmp/t", line_count=10, file_count=1)
        report = compute_scores([], [])
        report.skill_name = "test"
        report.skill_path = "/tmp/t"
        html = generate_report_html(info, report, [])
        assert "<html" in html
        assert "SkillBench" in html

    def test_json(self):
        info = SkillInfo(name="test", path="/tmp/t")
        report = compute_scores([], [])
        report.skill_name = "test"
        report.skill_path = "/tmp/t"
        j = generate_report_json(info, report, [])
        assert j["skill_name"] == "test"
        assert "total_score" in j
