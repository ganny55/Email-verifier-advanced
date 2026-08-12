from app.services.classifier import EngineSignals, classify


def _base_signals(**overrides) -> EngineSignals:
    defaults = dict(
        normalized_email="john.smith@example.com",
        local_part="john.smith",
        domain="example.com",
        syntax_status="VALID_FORMAT",
        syntax_reason="ok",
        mx_status="MX_FOUND",
        mx_hosts=["mx1.example.com"],
        disposable_status="NOT_DISPOSABLE",
        disposable_reason="ok",
        role_status="NOT_ROLE_BASED",
        role_reason="ok",
        generic_status="NOT_GENERIC",
        generic_reason="ok",
        smtp_status="SMTP_ACCEPTED",
        smtp_detail="ok",
        catch_all_status="NOT_CATCH_ALL",
        catch_all_detail="ok",
        provider="Google Workspace",
        person_score=85.0,
        person_band="VERY_HIGH",
    )
    defaults.update(overrides)
    return EngineSignals(**defaults)


def test_high_confidence_personal_email_is_valid():
    result = classify(_base_signals())
    assert result.verification_tier == "VALID"
    assert result.final_category == "PERSONAL_VALID"


def test_invalid_syntax_is_always_invalid():
    result = classify(_base_signals(syntax_status="INVALID"))
    assert result.verification_tier == "INVALID"
    assert result.final_status == "INVALID_SYNTAX"


def test_no_mx_is_invalid():
    result = classify(_base_signals(mx_status="MX_NOT_FOUND"))
    assert result.verification_tier == "INVALID"
    assert result.final_status == "NO_MX"


def test_smtp_definitive_rejection_is_invalid():
    result = classify(_base_signals(smtp_status="SMTP_REJECTED"))
    assert result.verification_tier == "INVALID"
    assert result.final_status == "SMTP_REJECTED"


def test_disposable_is_risky_not_invalid():
    # v2: disposable is a RISKY business-risk signal, not a hard mailbox-existence rejection.
    result = classify(_base_signals(disposable_status="DISPOSABLE"))
    assert result.verification_tier == "RISKY"
    assert "DISPOSABLE_DOMAIN" in result.risk_flags


def test_role_based_is_risky_not_invalid():
    result = classify(_base_signals(role_status="ROLE_BASED", local_part="support"))
    assert result.verification_tier == "RISKY"
    assert result.final_status == "ROLE_BASED"


def test_catch_all_is_risky_never_valid():
    result = classify(_base_signals(catch_all_status="CATCH_ALL"))
    assert result.verification_tier == "RISKY"
    assert result.final_status == "CATCH_ALL"
    assert result.final_category == "UNCERTAIN"


def test_smtp_blocked_is_risky_not_invalid():
    # Requirement: provider/network restrictions must never produce a false INVALID.
    result = classify(_base_signals(smtp_status="SMTP_BLOCKED", smtp_detail="421 4.7.0 rate limited"))
    assert result.verification_tier == "RISKY"
    assert result.final_status == "PROVIDER_RESTRICTED"


def test_smtp_temporary_failure_is_risky():
    result = classify(_base_signals(smtp_status="SMTP_TEMPORARY_FAILURE"))
    assert result.verification_tier == "RISKY"


def test_low_person_score_does_not_block_valid():
    # Core v2 requirement: person_likelihood_score is supplementary only and
    # must NEVER reject a deliverable, non-risky address like johnsmith123@gmail.com.
    result = classify(_base_signals(person_score=5.0, person_band="LOW", local_part="johnsmith123"))
    assert result.verification_tier == "VALID"


def test_smtp_unavailable_is_unknown_not_invalid():
    result = classify(_base_signals(smtp_status="SMTP_UNAVAILABLE", smtp_detail="SMTP disabled"))
    assert result.verification_tier == "UNKNOWN"
    assert result.final_category == "UNCERTAIN"


def test_smtp_timeout_is_unknown_not_invalid():
    result = classify(_base_signals(smtp_status="SMTP_TIMEOUT"))
    assert result.verification_tier == "UNKNOWN"


def test_never_claims_100_percent_in_reason_text():
    result = classify(_base_signals())
    assert "100% accurate" not in result.reason.lower()


def test_risk_flags_populated_for_multiple_signals():
    result = classify(_base_signals(role_status="ROLE_BASED", local_part="support", disposable_status="DISPOSABLE"))
    assert "ROLE_BASED_ADDRESS" in result.risk_flags or "DISPOSABLE_DOMAIN" in result.risk_flags
