import pytest

from app.guardrails.pii import ALL_TYPES, HIGH_RISK, detect_pii, redact_pii


@pytest.mark.parametrize(
    ("text", "kind"),
    [
        ("Card: 4111 1111 1111 1111 exp 12/29", "payment_card"),
        ("Card 5555-5555-5555-4444 on file", "payment_card"),
        ("SSN 123-45-6789", "us_ssn"),
        ("IBAN GB82 WEST 1234 5698 7654 32", "iban"),
        ("key=sk-proj-abcdefghijklmnopqrstuvwx1234", "secret"),
        ("AWS AKIAIOSFODNN7EXAMPLE used here", "secret"),
        ("token ghp_abcdefghijklmnopqrstuvwxyz0123456789", "secret"),
        ("-----BEGIN RSA PRIVATE KEY-----\nMIIEow\n-----END RSA PRIVATE KEY-----", "private_key"),
        ("Contact jane.doe@example.com for access", "email"),
        ("Call +1 (415) 555-0132 now", "phone"),
        ("Ring 020 7946 0958 today", "phone"),
    ],
)
def test_detects_identifiers(text: str, kind: str) -> None:
    assert detect_pii(text)[kind] == 1


@pytest.mark.parametrize(
    "text",
    [
        "Card-like but invalid: 4111 1111 1111 1112",
        "Version 1.29.3 released 2024-06-03",
        "backoffLimit defaults to 2147483647 (MaxInt32)",
        "Use port 6443 and CIDR 10.0.0.0/16",
        "The SSN-like 000-12-3456 is invalid",
        "IBAN-looking GB00 WEST 1234 5698 7654 32 fails the checksum",
        "kubectl get pods --sort-by=.metadata.creationTimestamp",
        "Ordinal 0..N-1 and replicas 3",
    ],
)
def test_ignores_non_identifiers(text: str) -> None:
    assert sum(detect_pii(text).values()) == 0


def test_redaction_replaces_high_risk_and_keeps_contact_by_default() -> None:
    text = "Pay with 4111 1111 1111 1111, questions to ops@example.com, SSN 123-45-6789."
    redacted, counts = redact_pii(text)
    assert "4111" not in redacted and "123-45-6789" not in redacted
    assert "[REDACTED CARD NUMBER]" in redacted and "[REDACTED SSN]" in redacted
    assert "ops@example.com" in redacted
    assert counts == {"payment_card": 1, "us_ssn": 1}


def test_contact_details_can_be_redacted_too() -> None:
    redacted, counts = redact_pii("Mail a@b.co or call 415-555-0132", kinds=ALL_TYPES)
    assert redacted == "Mail [REDACTED EMAIL] or call [REDACTED PHONE]"
    assert counts == {"email": 1, "phone": 1}


def test_high_risk_set_excludes_contact_details() -> None:
    assert "email" not in HIGH_RISK and "phone" not in HIGH_RISK
    assert {"payment_card", "us_ssn", "iban", "secret", "private_key"} <= HIGH_RISK


def test_text_without_pii_is_unchanged() -> None:
    assert redact_pii("A CronJob creates Jobs.") == ("A CronJob creates Jobs.", {})
