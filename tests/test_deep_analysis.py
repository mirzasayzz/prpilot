"""Deep-analysis layer tests: static checks, dedup, config, state."""
from agents.base import CodeIssue, IssueSeverity
from agents.deep_analysis import (
    ReviewConfig, added_lines, decode_state, dedupe_and_rank,
    encode_state, fingerprint, parse_prpilot_config, path_allowed,
    render_suggestion, static_checks,
)

PATCH = """@@ -1,2 +1,6 @@
 import os
+api_key = "sk-live-1234567890"
+result = eval(user_input)
+def f(items=[]):
+    pass
 unchanged = True
"""


def issue(title="Bug", line=2, severity=IssueSeverity.HIGH, confidence=0.7):
    return CodeIssue("a.py", line, None, severity, "logic", title,
                     "desc", confidence=confidence)


def test_added_lines_numbers():
    assert added_lines(PATCH) == [
        (2, 'api_key = "sk-live-1234567890"'),
        (3, "result = eval(user_input)"),
        (4, "def f(items=[]):"),
        (5, "    pass"),
    ]


def test_static_checks_find_and_redact():
    issues = static_checks("a.py", patch=PATCH)
    titles = {i.title for i in issues}
    assert {"Hardcoded credential", "Dynamic code execution",
            "Mutable default argument"} <= titles
    assert all(i.code_snippet is None for i in issues)
    assert all(i.confidence == 0.95 and i.source == "static" for i in issues)


def test_static_sql_and_bare_except():
    patch = "@@ -1 +1,3 @@\n+cur.execute(f\"SELECT {x}\")\n+try:\n+except:\n"
    titles = {i.title for i in static_checks("a.py", patch=patch)}
    assert "SQL injection risk" in titles
    assert "Bare except clause" in titles


def test_dedupe_rank_filter_and_previous():
    cfg = ReviewConfig(max_comments=2, min_severity="medium")
    dup_low = issue("SQL injection!", confidence=0.6)
    dup_high = issue("sql injection", confidence=0.9)
    old = issue("Old bug", line=9)
    low = issue("Nit", line=3, severity=IssueSeverity.LOW)
    kept, dropped = dedupe_and_rank(
        [dup_low, dup_high, old, low], cfg, [fingerprint(old)])
    assert kept == [dup_high]
    assert dropped == 3


def test_config_parse_and_paths():
    cfg = parse_prpilot_config(
        "max_comments: 10\nmin_severity: high\nauto_approve: true\n"
        "exclude_paths:\n  - 'tests/*'\n  - '*.md'\nunknown: x\n")
    assert cfg.max_comments == 10 and cfg.min_severity == "high"
    assert cfg.auto_approve is True
    assert not path_allowed("tests/test_a.py", cfg)
    assert path_allowed("src/a.py", cfg)
    assert parse_prpilot_config("").max_comments == 50
    assert parse_prpilot_config("max_comments: nope").max_comments == 50


def test_suggestion_code_vs_prose():
    assert "```suggestion" in render_suggestion("x = sanitize(y)")
    prose = render_suggestion("Consider using a parameterized query here.")
    assert "```suggestion" not in prose and "Suggested fix:" in prose
    assert render_suggestion(None) == ""


def test_state_round_trip():
    body = "review\n" + encode_state("abc123", ["fp1"], {"a.py": "h1"})
    state = decode_state(body)
    assert state == {"sha": "abc123", "fp": ["fp1"], "files": {"a.py": "h1"}}
    assert decode_state("no marker") is None
    assert decode_state("") is None
