from app.services.generic_engine import analyze_generic
from app.services.person_engine import score_person_likelihood
from app.services.role_engine import check_role


def _score(local_part: str) -> float:
    role_status, _, _ = check_role(local_part)
    generic = analyze_generic(local_part)
    result = score_person_likelihood(local_part, role_status, generic)
    return result.score


def test_firstname_lastname_scores_higher_than_role():
    person_score = _score("john.smith")
    role_score = _score("support")
    assert person_score > role_score


def test_firstname_lastname_scores_higher_than_generic():
    person_score = _score("rahul.sharma")
    generic_score = _score("test123")
    assert person_score > generic_score


def test_random_string_scores_low():
    assert _score("xk9q7z2m") < 40


def test_role_term_is_heavily_penalized():
    assert _score("info") < 20
