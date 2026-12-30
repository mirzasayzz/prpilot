"""Payment-risk audit tests."""
from agents.payment_risk import payment_risk_checks

BAD = """@@ -1 +1,5 @@
+def razorpay_webhook(request):
+    amount = float(request.json["amount"])
+    refund_payment(amount)
+    mark_order_paid(request.json["order_id"])
"""

GOOD = """@@ -1 +1,6 @@
+def razorpay_webhook(request):
+    verify_signature(request.body, request.headers["x-razorpay-signature"])
+    if already_processed_idempotency_key(event_id):
+        return ok()
+    amount_paise = int(request.json["amount"])  # INR minor units
+    audit_log.record("payment.captured", amount_paise, currency="INR")
"""


def test_bad_payment_code_flagged():
    titles = {i.title for i in payment_risk_checks("pay.py", patch=BAD)}
    assert "Money stored as float" in titles
    assert "Webhook without signature verification" in titles
    assert "Webhook replay / duplicate-event risk" in titles
    assert "No audit trail for money state change" in titles
    assert all(i.category == "payment-risk" for i in payment_risk_checks("pay.py", patch=BAD))


def test_good_payment_code_clean_of_invariant_warnings():
    titles = {i.title for i in payment_risk_checks("pay.py", patch=GOOD)}
    assert "Webhook without signature verification" not in titles
    assert "Webhook replay / duplicate-event risk" not in titles
    assert "Money stored as float" not in titles
    assert "No audit trail for money state change" not in titles


def test_non_payment_code_untouched():
    patch = "@@ -1 +1,2 @@\n+def add(a, b):\n+    return a + b\n"
    assert payment_risk_checks("math.py", patch=patch) == []
