"""Payment / fintech risk audit: PRPilot's differentiator.

Generic AI reviewers check style and generic security. Payment code
fails differently: money in floats, amounts without currency, webhooks
trusted without signature verification, retries that double-charge
because there is no idempotency key, refunds with no bound check, and
state changes with no audit trail. This deterministic layer audits
added lines (and file-level context) for exactly those invariants.
It needs no API key and never echoes a possible secret back.
"""
import re

from agents.base import CodeIssue, IssueSeverity
from agents.deep_analysis import added_lines

# (pattern, severity, title, description)
_LINE_CHECKS = [
    (re.compile(r"(?i)\b(amount|price|total|balance|fee|refund|payout|charge)\w*\s*=\s*float\s*\(|float\s*\([^)]*(amount|price|total|balance)"),
     IssueSeverity.CRITICAL, "Money stored as float",
     "Floating point cannot represent decimal money exactly and rounding drift becomes real loss. Use integer minor units (paise/cents) or Decimal."),
    (re.compile(r"(?i)\b(amount|total|price)\s*/\s*100\b(?![^\n]*(paise|minor|cents|Decimal))"),
     IssueSeverity.MEDIUM, "Minor-unit conversion without rounding rule",
     "Dividing minor units by 100 needs an explicit rounding rule and currency. Prefer integer minor units end to end."),
    (re.compile(r"(?i)(refund|payout|transfer|charge|capture)\w*\s*\([^)]*\)"),
     IssueSeverity.HIGH, "Money movement: verify bound and idempotency",
     "Money-moving call added. Confirm amount is bounded by the original capture/balance, currency matches, and an idempotency key makes retries safe."),
    (re.compile(r"(?i)except[^\n]*:\s*$"),
     IssueSeverity.MEDIUM, "Payment error path must not swallow state",
     "On payment errors, record the provider state before retrying; a swallowed timeout can double-charge or lose a successful payment."),
]

_WEBHOOK_HINT = re.compile(r"(?i)webhook")
_SIGNATURE_HINT = re.compile(r"(?i)(signature|hmac|verify.*sign|sign.*verify|construct_event)")
_IDEMPOTENCY_HINT = re.compile(r"(?i)idempot")
_AUDIT_HINT = re.compile(r"(?i)(audit|ledger|event_log|transaction_log)")
_MONEY_HINT = re.compile(r"(?i)(payment|refund|payout|charge|order|transaction|razorpay|stripe)")
_CURRENCY_HINT = re.compile(r"(?i)(currency|INR|USD|paise|cents|minor)")


def _issue(path, line, severity, title, description):
    return CodeIssue(
        file_path=path, line_start=line, line_end=None, severity=severity,
        category="payment-risk", title=title, description=description,
        suggestion=None, code_snippet=None, confidence=0.9, source="static",
    )


def payment_risk_checks(file_path, patch=None, content=None):
    """Audit added lines plus file-level payment invariants."""
    if patch:
        lines = added_lines(patch)
        added_text = "\n".join(t for _, t in lines)
        context = patch
    else:
        lines = list(enumerate((content or "").splitlines(), start=1))
        added_text = content or ""
        context = content or ""
    issues = []
    for lineno, text in lines:
        for pattern, severity, title, description in _LINE_CHECKS:
            if pattern.search(text):
                # The generic bare-except check already covers non-payment files.
                if title.startswith("Payment error") and not _MONEY_HINT.search(context):
                    continue
                issues.append(_issue(file_path, lineno, severity, title, description))

    first_line = lines[0][0] if lines else 1
    if _WEBHOOK_HINT.search(added_text) and not _SIGNATURE_HINT.search(context):
        issues.append(_issue(
            file_path, first_line, IssueSeverity.CRITICAL,
            "Webhook without signature verification",
            "A webhook handler was added with no signature/HMAC verification in the file. Anyone can forge payment events. Verify the provider signature on the raw body before trusting any field."))
    if _WEBHOOK_HINT.search(added_text) and not _IDEMPOTENCY_HINT.search(context):
        issues.append(_issue(
            file_path, first_line, IssueSeverity.HIGH,
            "Webhook replay / duplicate-event risk",
            "Providers retry webhooks. Without an idempotency check on the event/payment id, a replay can fulfil or refund twice. Store processed event ids and skip duplicates."))
    if _MONEY_HINT.search(added_text) and not _CURRENCY_HINT.search(context):
        issues.append(_issue(
            file_path, first_line, IssueSeverity.MEDIUM,
            "Amount without explicit currency",
            "Money code added with no currency/minor-unit mention in the file. Carry currency and integer minor units with every amount; never assume INR."))
    if _MONEY_HINT.search(added_text) and not _AUDIT_HINT.search(context):
        issues.append(_issue(
            file_path, first_line, IssueSeverity.MEDIUM,
            "No audit trail for money state change",
            "Payment state changes need an append-only audit/ledger record (who, what, before, after, provider id) so disputes and reconciliation are possible."))
    return issues
