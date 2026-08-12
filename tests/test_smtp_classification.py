from app.config import get_rules
from app.services.smtp_engine import _classify_response


def _cfg():
    return get_rules()["network"]


def test_250_is_accepted():
    status, _ = _classify_response(250, "2.1.5 OK", _cfg())
    assert status == "SMTP_ACCEPTED"


def test_550_no_such_user_is_rejected():
    status, _ = _classify_response(550, "5.1.1 No such user here", _cfg())
    assert status == "SMTP_REJECTED"


def test_550_with_blocked_keyword_is_blocked_not_rejected():
    # This is the core requirement: a provider/network restriction (rate
    # limiting, IP reputation, policy) must NOT be reported as a definitive
    # "mailbox doesn't exist" rejection.
    status, _ = _classify_response(550, "5.7.1 Message blocked due to spam content", _cfg())
    assert status == "SMTP_BLOCKED"


def test_421_rate_limited_is_blocked():
    status, _ = _classify_response(421, "4.7.0 Too many connections, rate limit exceeded", _cfg())
    assert status == "SMTP_BLOCKED"


def test_450_generic_is_temporary_failure():
    status, _ = _classify_response(450, "4.2.0 Mailbox temporarily unavailable", _cfg())
    assert status == "SMTP_TEMPORARY_FAILURE"


def test_451_greylist_is_temporary_failure():
    status, detail = _classify_response(451, "4.7.1 Greylisted, please try again later", _cfg())
    assert status == "SMTP_TEMPORARY_FAILURE"
    assert "greylist" in detail.lower() or "Greylisted" in detail


def test_unrecognized_code_is_uncertain():
    status, _ = _classify_response(299, "unexpected", _cfg())
    assert status == "SMTP_UNCERTAIN"
