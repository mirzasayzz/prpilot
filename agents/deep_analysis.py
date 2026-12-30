"""Deterministic deep-review layer that complements the LLM agents.

Industry code-review tools (CodeRabbit, Qodo, Sourcery) do not rely on
an LLM alone: they run deterministic checks, deduplicate findings by
fingerprint, anchor comments to diff lines, rank by severity and
confidence, honour per-repo config, and review incrementally. This
module implements that layer with the standard library only, so it is
fast, free, testable, and never needs an API key.
"""
import base64
import fnmatch
import hashlib
import json
import re
from dataclasses import dataclass, field

from agents.base import CodeIssue, IssueSeverity

SEVERITY_RANK = {
    IssueSeverity.CRITICAL: 4, IssueSeverity.HIGH: 3,
    IssueSeverity.MEDIUM: 2, IssueSeverity.LOW: 1, IssueSeverity.INFO: 0,
}
STATE_MARKER = "prpilot-state:"


@dataclass
class ReviewConfig:
    max_comments: int = 50
    min_severity: str = "info"
    exclude_paths: list = field(default_factory=list)
    include_paths: list = field(default_factory=list)
    auto_approve: bool = False
    static_checks: bool = True
    payment_audit: bool = True


def parse_prpilot_config(text):
    """Parse the small .prpilot.yml subset PRPilot supports.

    Supported keys: max_comments (int), min_severity (str),
    auto_approve / static_checks (bool), exclude_paths /
    include_paths (block list of ``- glob`` or inline ``[a, b]``).
    Unknown keys and malformed lines are ignored, never fatal.
    """
    cfg = ReviewConfig()
    if not text:
        return cfg
    current_list = None
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].rstrip()
        if not line.strip():
            continue
        stripped = line.strip()
        if stripped.startswith("- ") and current_list:
            getattr(cfg, current_list).append(stripped[2:].strip().strip("'\""))
            continue
        if ":" not in stripped:
            current_list = None
            continue
        key, _, value = stripped.partition(":")
        key, value = key.strip(), value.strip()
        current_list = None
        if key in ("exclude_paths", "include_paths"):
            if value.startswith("["):
                items = [i.strip().strip("'\"") for i in value.strip("[]").split(",")]
                setattr(cfg, key, [i for i in items if i])
            else:
                current_list = key
        elif key == "max_comments":
            try:
                cfg.max_comments = max(1, min(200, int(value)))
            except ValueError:
                pass
        elif key == "min_severity" and value.lower() in SEVERITY_RANK_KEYS:
            cfg.min_severity = value.lower()
        elif key in ("auto_approve", "static_checks", "payment_audit"):
            setattr(cfg, key, value.lower() in ("true", "yes", "1"))
    return cfg


SEVERITY_RANK_KEYS = {s.value for s in IssueSeverity}


def path_allowed(path, cfg):
    if cfg.include_paths and not any(fnmatch.fnmatch(path, p) for p in cfg.include_paths):
        return False
    return not any(fnmatch.fnmatch(path, p) for p in cfg.exclude_paths)


def added_lines(patch):
    """Yield (new_file_line_number, text) for added lines in a patch."""
    out, new_line = [], None
    for raw in (patch or "").splitlines():
        if raw.startswith("@@"):
            try:
                new_line = int(raw.split("+", 1)[1].split(",")[0].split(" ")[0])
            except (IndexError, ValueError):
                new_line = None
            continue
        if new_line is None:
            continue
        if raw.startswith("+") and not raw.startswith("+++"):
            out.append((new_line, raw[1:]))
            new_line += 1
        elif raw.startswith(" "):
            new_line += 1
    return out


# (pattern, severity, category, title, description, suggestion)
_CHECKS = [
    (re.compile(r"""(?i)(api[_-]?key|secret|password|passwd|token)\s*=\s*['"][^'"]{8,}['"]"""),
     IssueSeverity.CRITICAL, "security", "Hardcoded credential",
     "A credential appears to be hardcoded. Move it to an environment variable or secret store and rotate it if it was ever committed.", None),
    (re.compile(r"\b(eval|exec)\s*\("),
     IssueSeverity.HIGH, "security", "Dynamic code execution",
     "eval/exec on untrusted input allows arbitrary code execution. Parse data explicitly instead.", None),
    (re.compile(r"shell\s*=\s*True|os\.system\s*\("),
     IssueSeverity.HIGH, "security", "Shell command injection risk",
     "Running a shell string risks command injection. Pass an argument list with shell=False.", None),
    (re.compile(r"pickle\.loads?\s*\(|yaml\.load\s*\((?![^)]*SafeLoader)"),
     IssueSeverity.HIGH, "security", "Unsafe deserialization",
     "Deserializing untrusted data with pickle/unsafe yaml.load can execute arbitrary code. Use a safe loader or JSON.", None),
    (re.compile(r"""(?i)(execute|executemany)\s*\(\s*(f['"]|['"][^'"]*['"]\s*(%|\+|\.format))"""),
     IssueSeverity.CRITICAL, "security", "SQL injection risk",
     "Building SQL by string interpolation allows injection. Use parameterized queries.", None),
    (re.compile(r"verify\s*=\s*False"),
     IssueSeverity.HIGH, "security", "TLS verification disabled",
     "Disabling certificate verification enables man-in-the-middle attacks. Keep verification on and fix the CA chain instead.", None),
    (re.compile(r"def\s+\w+\([^)]*=\s*(\[\]|\{\})"),
     IssueSeverity.MEDIUM, "logic", "Mutable default argument",
     "Mutable defaults are shared across calls and leak state. Default to None and create the value inside.", None),
    (re.compile(r"^\s*except\s*:"),
     IssueSeverity.MEDIUM, "logic", "Bare except clause",
     "A bare except swallows KeyboardInterrupt and real bugs. Catch specific exceptions and log them.", None),
    (re.compile(r"\b(TODO|FIXME|XXX)\b"),
     IssueSeverity.INFO, "style", "Unresolved TODO/FIXME",
     "This marker was added in the PR. Resolve it or link a tracking issue before merging.", None),
]


def static_checks(file_path, patch=None, content=None):
    """Run deterministic checks on added lines (patch) or full content."""
    if patch:
        lines = added_lines(patch)
    else:
        lines = list(enumerate((content or "").splitlines(), start=1))
    issues = []
    for lineno, text in lines:
        for pattern, severity, category, title, description, suggestion in _CHECKS:
            if pattern.search(text):
                issues.append(CodeIssue(
                    file_path=file_path, line_start=lineno, line_end=None,
                    severity=severity, category=category, title=title,
                    description=description, suggestion=suggestion,
                    code_snippet=None,  # never echo a possible secret back
                    confidence=0.95, source="static",
                ))
    return issues


def fingerprint(issue):
    """Stable identity for a finding across agents and re-reviews."""
    title = re.sub(r"[^a-z0-9 ]", "", (issue.title or "").lower())
    title = " ".join(sorted(set(title.split())))
    raw = "%s|%s|%s" % (issue.file_path, issue.line_start, title)
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


def dedupe_and_rank(issues, cfg=None, previous_fingerprints=()):
    """Filter, dedupe, drop already-reported, rank, and cap findings.

    Returns (kept, dropped_count). Highest severity, then confidence,
    wins when two agents report the same fingerprint.
    """
    cfg = cfg or ReviewConfig()
    floor = SEVERITY_RANK[IssueSeverity(cfg.min_severity)]
    previous = set(previous_fingerprints or ())
    best = {}
    dropped = 0
    for issue in issues:
        if SEVERITY_RANK[issue.severity] < floor:
            dropped += 1
            continue
        fp = fingerprint(issue)
        if fp in previous:
            dropped += 1
            continue
        existing = best.get(fp)
        if existing is None:
            best[fp] = issue
        else:
            dropped += 1
            key = lambda i: (SEVERITY_RANK[i.severity], getattr(i, "confidence", 0.7))
            if key(issue) > key(existing):
                best[fp] = issue
    ranked = sorted(
        best.values(),
        key=lambda i: (-SEVERITY_RANK[i.severity], -getattr(i, "confidence", 0.7),
                       i.file_path, i.line_start),
    )
    if len(ranked) > cfg.max_comments:
        dropped += len(ranked) - cfg.max_comments
        ranked = ranked[: cfg.max_comments]
    return ranked, dropped


_CODE_HINT = re.compile(r"[=(){};\[\]]|^\s*(def |class |import |from |return |if |for )")


def render_suggestion(suggestion):
    """GitHub suggestion block for code, plain text for prose advice."""
    if not suggestion:
        return ""
    text = suggestion.strip()
    first = text.splitlines()[0] if text else ""
    looks_code = bool(_CODE_HINT.search(first)) and not first.endswith(".")
    if looks_code and len(text) < 2000:
        return "\n\n```suggestion\n%s\n```" % text
    return "\n\nSuggested fix: %s" % text


def file_fingerprint(filename, patch=None, content=None):
    raw = "%s\n%s" % (filename, patch if patch is not None else (content or ""))
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


def encode_state(head_sha, fingerprints, file_hashes):
    payload = {"sha": head_sha, "fp": sorted(fingerprints), "files": file_hashes}
    blob = base64.urlsafe_b64encode(json.dumps(payload).encode()).decode()
    return "<!-- %s%s -->" % (STATE_MARKER, blob)


def decode_state(body):
    """Recover incremental state from a previous review body, or None."""
    match = re.search(re.escape(STATE_MARKER) + r"([A-Za-z0-9_=-]+)", body or "")
    if not match:
        return None
    try:
        return json.loads(base64.urlsafe_b64decode(match.group(1)).decode())
    except Exception:
        return None
