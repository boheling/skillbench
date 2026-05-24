"""Deterministic grading engine for skill benchmarks.

All assertions are deterministic — no LLM in the grading loop.
Assertions are dispatched by string prefix (e.g., "contains:foo",
"word_count_min:100", "specificity:term1,term2").
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import yaml

from .models import EvalCase, GradingResult


class BenchGrader:
    """Grade benchmark round outputs with deterministic assertions."""

    @staticmethod
    def grade_round(round_dir: Path) -> list[GradingResult]:
        meta_path = round_dir / "round.yaml"
        if not meta_path.exists():
            raise FileNotFoundError(f"No round.yaml in {round_dir}")

        meta = yaml.safe_load(meta_path.read_text())
        raw_cases = meta.get("eval_cases", [])
        eval_cases = [EvalCase(**{k: v for k, v in ec.items()
                                  if k in EvalCase.__dataclass_fields__})
                      for ec in raw_cases]
        results: list[GradingResult] = []

        for side in ("with-skill", "without-skill"):
            side_dir = round_dir / side / "outputs"
            for ec in eval_cases:
                gr = BenchGrader._grade_eval(side_dir, ec, side)
                results.append(gr)

        return results

    @staticmethod
    def _grade_eval(outputs_dir: Path, ec: EvalCase, side: str) -> GradingResult:
        eval_dir = outputs_dir / ec.id
        result = GradingResult(eval_id=ec.id, side=side)

        if not eval_dir.exists():
            result.has_output = False
            result.assertions_total = len(ec.assertions) if ec.assertions else 1
            result.assertions_passed = 0
            result.assertions_detail.append({
                "assertion": "output_exists",
                "passed": False,
                "reason": f"No output directory: {eval_dir}",
            })
            return result

        result.output_files = [
            str(f.relative_to(eval_dir))
            for f in eval_dir.rglob("*") if f.is_file()
        ]
        result.has_output = len(result.output_files) > 0

        assertions = ec.assertions or _default_assertions(ec.expected_output_type)
        result.assertions_total = len(assertions)

        for assertion in assertions:
            passed, reason = run_assertion(assertion, eval_dir, ec)
            result.assertions_passed += int(passed)
            result.assertions_detail.append({
                "assertion": assertion,
                "passed": passed,
                "reason": reason,
            })

        return result


def _default_assertions(output_type: str) -> list[str]:
    mapping = {
        "file": ["output_exists", "output_non_empty"],
        "structured_data": ["output_exists", "json_valid"],
        "code": ["output_exists", "output_non_empty"],
        "text": ["output_exists", "output_non_empty"],
    }
    return mapping.get(output_type, ["output_exists"])


def run_assertion(assertion: str, eval_dir: Path, ec: EvalCase) -> tuple[bool, str]:
    """Run a single assertion. Returns (passed, reason)."""

    if assertion == "output_exists":
        files = [f for f in eval_dir.rglob("*") if f.is_file()]
        if files:
            return True, f"Found {len(files)} output file(s)"
        return False, "No output files found"

    if assertion == "output_non_empty":
        for f in eval_dir.rglob("*"):
            if f.is_file() and f.stat().st_size > 0:
                return True, f"Non-empty file: {f.name}"
        return False, "All output files are empty"

    if assertion == "json_valid":
        for f in eval_dir.rglob("*.json"):
            try:
                json.loads(f.read_text())
                return True, f"Valid JSON: {f.name}"
            except (json.JSONDecodeError, Exception) as e:
                return False, f"Invalid JSON in {f.name}: {e}"
        for f in eval_dir.rglob("*"):
            if f.is_file():
                try:
                    json.loads(f.read_text())
                    return True, f"Valid JSON: {f.name}"
                except Exception:
                    continue
        return False, "No valid JSON files found"

    if assertion == "html_valid":
        for f in eval_dir.rglob("*.html"):
            content = f.read_text(errors="replace")
            if "<html" in content.lower() or "<!doctype" in content.lower():
                return True, f"Valid HTML: {f.name}"
        return False, "No valid HTML files found"

    if assertion.startswith("contains:"):
        needle = assertion.split(":", 1)[1].strip()
        for f in eval_dir.rglob("*"):
            if f.is_file():
                try:
                    if needle.lower() in f.read_text(errors="replace").lower():
                        return True, f"Found '{needle}' in {f.name}"
                except Exception:
                    continue
        return False, f"'{needle}' not found in any output file"

    if assertion.startswith("file_ext:"):
        ext = assertion.split(":", 1)[1].strip()
        for f in eval_dir.rglob(f"*{ext}"):
            if f.is_file():
                return True, f"Found {ext} file: {f.name}"
        return False, f"No {ext} files found"

    if assertion == "exit_code_zero":
        marker = eval_dir / "exit_code.txt"
        if marker.exists():
            code = marker.read_text().strip()
            return (True, "Exit code 0") if code == "0" else (False, f"Exit code: {code}")
        return True, "No exit code marker (assumed success)"

    # --- Richer quality assertions ---

    if assertion.startswith("word_count_min:"):
        threshold = int(assertion.split(":", 1)[1].strip())
        total_words = 0
        for f in eval_dir.rglob("*"):
            if f.is_file():
                try:
                    total_words += len(f.read_text(errors="replace").split())
                except Exception:
                    continue
        if total_words >= threshold:
            return True, f"Word count {total_words} >= {threshold}"
        return False, f"Word count {total_words} < {threshold}"

    if assertion.startswith("section_count_min:"):
        threshold = int(assertion.split(":", 1)[1].strip())
        total_sections = 0
        for f in eval_dir.rglob("*"):
            if f.is_file():
                try:
                    content = f.read_text(errors="replace")
                    total_sections += len(re.findall(r"^#{1,4}\s+", content, re.MULTILINE))
                    if not total_sections:
                        try:
                            data = json.loads(content)
                            if isinstance(data, (dict, list)):
                                total_sections += len(data)
                        except Exception:
                            pass
                except Exception:
                    continue
        if total_sections >= threshold:
            return True, f"Section/key count {total_sections} >= {threshold}"
        return False, f"Section/key count {total_sections} < {threshold}"

    if assertion.startswith("file_size_min:"):
        threshold = int(assertion.split(":", 1)[1].strip())
        total_size = sum(f.stat().st_size for f in eval_dir.rglob("*") if f.is_file())
        if total_size >= threshold:
            return True, f"Total size {total_size}B >= {threshold}B"
        return False, f"Total size {total_size}B < {threshold}B"

    if assertion.startswith("specificity:"):
        terms = [t.strip().lower() for t in assertion.split(":", 1)[1].split(",")]
        all_text = ""
        for f in eval_dir.rglob("*"):
            if f.is_file():
                try:
                    all_text += f.read_text(errors="replace").lower() + " "
                except Exception:
                    continue
        found = [t for t in terms if t in all_text]
        ratio = len(found) / len(terms) if terms else 0
        if ratio >= 0.5:
            return True, f"Found {len(found)}/{len(terms)} domain terms: {', '.join(found)}"
        return False, f"Only {len(found)}/{len(terms)} domain terms found (need 50%+)"

    # --- Domain-specific assertions (biomedical) ---
    # Registered here as additional handlers. Add more as needed.

    if assertion == "fasta_format":
        for f in eval_dir.rglob("*"):
            if f.is_file():
                try:
                    content = f.read_text(errors="replace")
                    if content.startswith(">") and "\n" in content:
                        return True, f"Valid FASTA header found in {f.name}"
                except Exception:
                    continue
        return False, "No FASTA-format content found"

    if assertion == "pdb_valid":
        for f in eval_dir.rglob("*.pdb"):
            try:
                content = f.read_text(errors="replace")
                if "ATOM" in content or "HETATM" in content:
                    return True, f"Valid PDB records in {f.name}"
            except Exception:
                continue
        return False, "No valid PDB files found"

    if assertion == "vcf_format":
        for f in eval_dir.rglob("*"):
            if f.is_file():
                try:
                    content = f.read_text(errors="replace")
                    if "##fileformat=VCF" in content or "#CHROM\tPOS" in content:
                        return True, f"Valid VCF format in {f.name}"
                except Exception:
                    continue
        return False, "No VCF-format content found"

    return True, f"Unknown assertion '{assertion}' — skipped"
