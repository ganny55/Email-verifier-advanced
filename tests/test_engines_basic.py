from app.services.disposable_engine import is_disposable
from app.services.generic_engine import analyze_generic
from app.services.normalize import normalize_email
from app.services.role_engine import check_role
from app.services.syntax_engine import check_syntax


def test_normalize_lowercases_and_trims():
    n = normalize_email("  John.Smith@GMAIL.com ")
    assert n.normalized == "john.smith@gmail.com"
    assert n.domain == "gmail.com"
    assert n.local_part == "john.smith"
    assert not n.is_empty


def test_normalize_handles_empty_and_none():
    assert normalize_email("").is_empty
    assert normalize_email(None).is_empty
    assert normalize_email("   ").is_empty


def test_syntax_valid():
    r = check_syntax("john.smith@example.com")
    assert r.status == "VALID_FORMAT"


def test_syntax_invalid_cases():
    for bad in ["john@@gmail.com", "john gmail.com", "john@", "@gmail.com", "notanemail"]:
        r = check_syntax(bad)
        assert r.status == "INVALID", f"expected INVALID for {bad}"


def test_disposable_detection():
    status, _ = is_disposable("mailinator.com")
    assert status == "DISPOSABLE"
    status, _ = is_disposable("gmail.com")
    assert status == "NOT_DISPOSABLE"


def test_disposable_subdomain_detection():
    status, _ = is_disposable("sub.mailinator.com")
    assert status == "DISPOSABLE"


def test_role_exact_match():
    status, _, match = check_role("support")
    assert status == "ROLE_BASED"
    assert match == "support"


def test_role_pattern_match_with_department():
    status, _, match = check_role("support-team")
    assert status == "ROLE_BASED"


def test_role_not_matched_for_personal_name():
    status, _, _ = check_role("john.smith")
    assert status == "NOT_ROLE_BASED"


def test_generic_exact_match():
    r = analyze_generic("test")
    assert r.status == "TEST"


def test_generic_placeholder_pattern():
    r = analyze_generic("noreply")
    assert r.status == "PLACEHOLDER"


def test_generic_not_flagged_for_real_name():
    r = analyze_generic("john.smith")
    assert r.status == "NOT_GENERIC"


def test_generic_heuristic_catches_keyboard_walk():
    r = analyze_generic("qwerty123")
    assert r.status in ("TEST", "PLACEHOLDER", "GENERIC")
