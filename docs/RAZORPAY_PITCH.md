# PRPilot for Razorpay AI Builder: pitch notes

## One line
Every AI reviewer checks style. PRPilot also audits the money: it
reviews pull requests for payment invariants that generic tools miss,
before they become double charges, forged webhooks, or unreconcilable
ledgers.

## The unique feature: payment-risk audit
Deterministic checks (no API key, runs on every PR) for:
- Money in floats instead of integer minor units (paise) or Decimal
- Webhook handlers with no signature/HMAC verification
- Webhook replay risk: no idempotency check on event/payment id
- Money-moving calls (refund, payout, capture, transfer) flagged to
  verify bound, currency match, and idempotency key
- Amounts with no explicit currency or minor unit
- Money state changes with no audit trail / ledger record
- Payment error paths that swallow provider state before retry

## Why it fits Razorpay tracks
- AI Risk Manager: catches forged-webhook and replay risks in review,
  with every finding explainable and bounded (severity, confidence,
  fingerprint). Deterministic where AI is unnecessary, LLM where
  judgement is needed. That is the AI-judgment bar in the brief.
- AI Growth / Agentic Commerce: an agent that moves money must be
  gated; PRPilot is the gate in the PR itself.
- Open track: a working GitHub App, not a demo notebook.

## Deep-review layer under it
- 4 LLM agents (style, security, performance, logic) with multi-model
  failover, plus deterministic static checks (secrets, SQL injection,
  unsafe deserialization, shell injection, TLS verification off)
- Fingerprint dedup across agents and re-reviews, severity/confidence
  ranking, comment cap: precision over recall, no comment spam
- Inline comments only on diff lines, committable suggestion blocks
  for code, plain advice for prose
- Incremental review: unchanged files and already-reported findings
  are skipped on the next push
- Per-repo .prpilot.yml: path filters, severity floor, comment cap,
  auto-approve policy, payment audit on/off

## 5-minute video structure
1. Problem (30s): a forged webhook or a float amount ships in a PR
   that looks clean to a generic reviewer.
2. Live demo (2m): open a PR with float money and an unverified
   webhook; PRPilot comments inline with severity and fix direction.
3. Architecture (1m): webhook queue, worker, 4 agents + deterministic
   payment/static layer, dedup and ranking, incremental state.
4. What broke (1m): duplicate comments, prose wrapped as suggestion
   code, re-review spam; fixed with fingerprints, suggestion
   rendering rules, and stored review state.
5. Close (30s): money code needs money invariants in review. That is
   what I want to build at Razorpay.

## Honest limits
- Static patterns are heuristics, not a proof; confidence is shown.
- Full-file fallback review is truncated and labelled as such.
- Live webhook-to-review path needs the installed GitHub App and
  provider keys configured in the deployment environment.
