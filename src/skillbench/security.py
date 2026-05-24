"""Security scanner for AI agent skills.

Static analysis via regex patterns on skill-interface files only.
Skips source code, compiled artifacts, and test files to avoid
false positives.
"""

from __future__ import annotations

import re
from pathlib import Path

from .models import SecurityFinding


# Patterns: (regex, severity, category, description)
_SECURITY_PATTERNS: list[tuple[str, str, str, str]] = [
    # Hardcoded keys/tokens
    (r"""(?:"|')(?:sk-[a-zA-Z0-9]{20,})(?:"|')""",
     "critical", "hardcoded-key", "Hardcoded OpenAI API key"),
    (r"""(?:"|')(?:ghp_[a-zA-Z0-9]{36,})(?:"|')""",
     "critical", "hardcoded-key", "Hardcoded GitHub personal access token"),
    (r"""(?:"|')(?:AKIA[A-Z0-9]{16})(?:"|')""",
     "critical", "hardcoded-key", "Hardcoded AWS access key"),
    (r"""(?:"|')(?:xox[bps]-[a-zA-Z0-9\-]+)(?:"|')""",
     "critical", "hardcoded-key", "Hardcoded Slack token"),
    (r"""(?:api[_-]?key|secret|password|token)\s*[=:]\s*["'][^"']{8,}["']""",
     "warning", "hardcoded-key", "Possible hardcoded secret value"),

    # Shell injection
    (r"""\$\{[^}]*\}""",
     "info", "shell-variable", "Shell variable expansion in code block"),
    (r"""eval\s*\(""",
     "warning", "shell-injection", "eval() call — potential code injection"),
    (r"""exec\s*\(""",
     "warning", "shell-injection", "exec() call — potential code injection"),
    (r"""os\.system\s*\(""",
     "warning", "shell-injection", "os.system() call — prefer subprocess"),
    (r"""subprocess\.call\s*\([^)]*shell\s*=\s*True""",
     "warning", "shell-injection", "subprocess with shell=True"),

    # Data exfiltration
    (r"""(?:curl|wget|fetch)\s+(?:https?://(?!localhost|127\.0\.0\.1)\S+)""",
     "warning", "data-exfil", "Network request to external URL"),
    (r"""requests\.(?:get|post|put)\s*\(\s*(?:f?["'])https?://(?!localhost)""",
     "warning", "data-exfil", "Python requests to external URL"),

    # Permission overreach
    (r"""rm\s+-rf\s+[/~]""",
     "critical", "destructive", "Recursive deletion of system path"),
    (r"""chmod\s+777""",
     "warning", "permission", "Overly permissive file permissions"),
]


class SecurityScanner:
    """Static analysis security scanner for skill files."""

    # Files/dirs that are part of the skill's interface (always scan)
    _SCAN_FILES = {"SKILL.md", "SKILL.md.tmpl", "README.md", "clawhub.json",
                   "package.json", "pyproject.toml", "setup.py", "Makefile"}
    _SCAN_DIRS = {"scripts", "references", "bin"}

    # Dirs that contain source code / build artifacts (skip)
    _SKIP_DIRS = {"node_modules", "dist", "build", ".git", "__pycache__",
                  "venv", ".venv", "test", "tests", "spec", "src",
                  "lib", "browse", ".agents"}

    # Extensions that are compiled/source code (skip unless in _SCAN_DIRS)
    _SKIP_EXTS = {".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs",
                  ".go", ".rs", ".java", ".c", ".cpp", ".h",
                  ".map", ".d.ts", ".lock", ".png", ".jpg", ".gif",
                  ".ico", ".woff", ".ttf", ".pyc", ".so", ".dylib", ".bin"}

    @classmethod
    def _should_scan(cls, fpath: Path, skill_dir: Path) -> bool:
        rel = fpath.relative_to(skill_dir)
        parts = rel.parts
        if len(parts) == 1 and parts[0] in cls._SCAN_FILES:
            return True
        if parts and parts[0] in cls._SCAN_DIRS:
            return True
        if parts and parts[0] in cls._SKIP_DIRS:
            return False
        if fpath.suffix in cls._SKIP_EXTS:
            return False
        return True

    @staticmethod
    def scan(skill_path: Path) -> list[SecurityFinding]:
        findings: list[SecurityFinding] = []
        skill_dir = skill_path.parent if skill_path.is_file() else skill_path

        for fpath in skill_dir.rglob("*"):
            if not fpath.is_file():
                continue
            if not SecurityScanner._should_scan(fpath, skill_dir):
                continue
            try:
                content = fpath.read_text(encoding="utf-8", errors="replace")
            except Exception:
                continue

            rel = fpath.relative_to(skill_dir)
            for pattern, severity, category, desc in _SECURITY_PATTERNS:
                for i, line in enumerate(content.split("\n"), 1):
                    if re.search(pattern, line):
                        findings.append(SecurityFinding(
                            severity=severity,
                            category=category,
                            description=f"{desc} in {rel}",
                            line_number=i,
                            evidence=line.strip()[:120],
                        ))

        md_path = skill_dir / "SKILL.md"
        if not md_path.exists():
            findings.append(SecurityFinding(
                severity="critical",
                category="structure",
                description="Missing SKILL.md file",
            ))

        return findings
