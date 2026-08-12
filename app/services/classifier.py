"""
Multi-signal decision engine (v2 — deliverability-first).

Produces DELIVERABILITY_SCORE, RISK_SCORE, CONFIDENCE_SCORE, a 4-tier
`verification_tier`, and the 3-file-routing `final_category`. This
module is the ONLY place final classification decisions are made —
no other module should decide a tier or category.

--------------------------------------------------------------------
KEY DESIGN CHANGE FROM v1: person_likelihood_score is now purely
SUPPLEMENTARY. It contributes a small, capped share of confidence_score
(see scoring.confidence.person_weight in rules.yaml — 0.10 by default)
and is never checked as a hard requirement anywhere in this module. A
mailbox like `johnsmith123@gmail.com` can and should reach VALID on
deliverability signals alone even though its local-part doesn't look
like a clean firstname.lastname pattern.
--------------------------------------------------------------------

Four-tier model (verification_tier):
  VALID    syntax OK + MX found + SMTP conclusively accepted + domain
           not catch-all + no disqualifying risk signal (disposable /
           role / generic / SMTP blocked)
  INVALID  bad syntax, OR no MX/domain invalid, OR a definitive SMTP
           rejection (mailbox confirmed not to exist)
  RISKY    catch-all domain, disposable domain, role-based address,
           generic/test/placeholder address, SMTP blocked (provider/
           network restriction — NOT proof of non-existence), or SMTP
           temporary failure/greylisting
  UNKNOWN  verification genuinely inconclusive (SMTP unavailable /
           uncertain / timeout) with no other disqualifying signal —
           the safe default over guessing

verification_tier is authoritative. final_category maps it onto the
3 exported files: VALID -> PERSONAL_VALID, INVALID -> INVALID_OR_UNUSABLE,
RISKY & UNKNOWN -> UNCERTAIN (distinguishable inside that file via the
verification_tier and risk_flags columns).

Guiding rule: SMTP_UNAVAILABLE/SMTP_TIMEOUT (couldn't verify at the
mailbox level — often because this host/network has outbound :25
blocked, or the receiving provider throttled the probe) is NEVER, by
itself, a reason to mark an address INVALID. See requirement: provider
or network restrictions must never produce a false INVALID.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from app.config import get_rules


@dataclass
class EngineSignals:
    normalized_email: str
    local_part: str
    domain: str

    syntax_status: str
    syntax_reason: str

    mx_status: str
    mx_hosts: list[str]

    disposable_status: str
    disposable_reason: str

    role_status: str
    role_reason: str

    generic_status: str
    generic_reason: str

    smtp_status: str
    smtp_detail: str

    catch_all_status: str
    catch_all_detail: str

    provider: str

    person_score: float
    person_band: str
    person_signals: list[str] = field(default_factory=list)


@dataclass
class ClassificationResult:
    deliverability_score: float
    risk_score: float
    risk_level: str
    confidence_score: float
    confidence_band: str
    verification_tier: str  # VALID | INVALID | RISKY | UNKNOWN
    final_category: str     # PERSONAL_VALID | INVALID_OR_UNUSABLE | UNCERTAIN (file routing)
    final_status: str       # granular status, e.g. ROLE_BASED, SMTP_REJECTED, VALID, CATCH_ALL...
    risk_flags: list[str]
    reason: str


_TIER_TO_CATEGORY = {
    "VALID": "PERSONAL_VALID",
    "INVALID": "INVALID_OR_UNUSABLE",
    "RISKY": "UNCERTAIN",
    "UNKNOWN": "UNCERTAIN",
}


def _band(score: float, thresholds: dict) -> str:
    if score <= thresholds["low"]:
        return "LOW"
    if score <= thresholds["medium"]:
        return "MEDIUM"
    if score <= thresholds["high"]:
        return "HIGH"
    return "VERY_HIGH"


def _score_deliverability(s: EngineSignals) -> float:
    w = get_rules()["scoring"]["deliverability"]["weights"]
    score = 0.0

    if s.syntax_status == "VALID_FORMAT":
        score += w["valid_syntax"]
    else:
        return 0.0

    if s.mx_status == "MX_FOUND":
        score += w["mx_found"]
        score += w["dns_resolved"]
    else:
        return max(0.0, min(100.0, score + w["penalty_no_mx"]))

    if s.disposable_status == "NOT_DISPOSABLE":
        score += w["not_disposable"]

    if s.catch_all_status != "CATCH_ALL":
        score += w["not_catch_all"]

    if s.smtp_status == "SMTP_ACCEPTED":
        score += w["smtp_accepted"]
    elif s.smtp_status == "SMTP_REJECTED":
        score += w["penalty_smtp_rejected"]
    elif s.smtp_status == "SMTP_BLOCKED":
        score += w.get("penalty_smtp_blocked", -10)
    elif s.smtp_status == "SMTP_TEMPORARY_FAILURE":
        score += w.get("penalty_smtp_temp_failure", -15)

    return max(0.0, min(100.0, score))


def _collect_risk_flags(s: EngineSignals) -> list[str]:
    flags = []
    if s.disposable_status == "DISPOSABLE":
        flags.append("DISPOSABLE_DOMAIN")
    if s.role_status == "ROLE_BASED":
        flags.append("ROLE_BASED_ADDRESS")
    if s.generic_status in ("GENERIC", "TEST", "PLACEHOLDER"):
        flags.append(f"{s.generic_status}_LOCAL_PART")
    if s.catch_all_status == "CATCH_ALL":
        flags.append("CATCH_ALL_DOMAIN")
    if s.smtp_status == "SMTP_BLOCKED":
        flags.append("SMTP_PROVIDER_BLOCKED")
    if s.smtp_status == "SMTP_TEMPORARY_FAILURE":
        flags.append("SMTP_TEMPORARY_FAILURE")
    if s.mx_status in ("DNS_ERROR", "DNS_TIMEOUT"):
        flags.append("DNS_LOOKUP_UNRELIABLE")
    return flags


def _score_risk(s: EngineSignals, risk_flags: list[str]) -> tuple[float, str]:
    """0 = no risk, 100 = maximum risk. Contributing factors are additive."""
    weight_map = {
        "DISPOSABLE_DOMAIN": 40,
        "CATCH_ALL_DOMAIN": 25,
        "ROLE_BASED_ADDRESS": 15,
        "GENERIC_LOCAL_PART": 20,
        "TEST_LOCAL_PART": 20,
        "PLACEHOLDER_LOCAL_PART": 20,
        "SMTP_PROVIDER_BLOCKED": 15,
        "SMTP_TEMPORARY_FAILURE": 10,
        "DNS_LOOKUP_UNRELIABLE": 15,
    }
    risk = sum(weight_map.get(flag, 5) for flag in risk_flags)
    if s.provider == "Unknown":
        risk += 5

    risk = max(0.0, min(100.0, risk))
    if risk >= 70:
        level = "HIGH"
    elif risk >= 35:
        level = "MEDIUM"
    elif risk > 0:
        level = "LOW"
    else:
        level = "NONE"
    return risk, level


def classify(s: EngineSignals) -> ClassificationResult:
    rules = get_rules()
    deliverability = _score_deliverability(s)
    risk_flags = _collect_risk_flags(s)
    risk, risk_level = _score_risk(s, risk_flags)

    conf_cfg = rules["scoring"]["confidence"]
    confidence = (
        deliverability * conf_cfg["deliverability_weight"]
        + s.person_score * conf_cfg["person_weight"]
        + (100 - risk) * conf_cfg["risk_weight"]
    )
    confidence = max(0.0, min(100.0, confidence))
    confidence_band = _band(confidence, conf_cfg["thresholds"])

    reqs = rules["classification"]["valid_requires"]

    def _result(tier: str, status: str, reason: str) -> ClassificationResult:
        return ClassificationResult(
            deliverability_score=deliverability,
            risk_score=risk,
            risk_level=risk_level,
            confidence_score=confidence,
            confidence_band=confidence_band,
            verification_tier=tier,
            final_category=_TIER_TO_CATEGORY[tier],
            final_status=status,
            risk_flags=risk_flags,
            reason=reason,
        )

    # ============================================================
    # 1. INVALID — definitive, hard failures only
    # ============================================================
    if s.syntax_status != "VALID_FORMAT":
        return _result("INVALID", "INVALID_SYNTAX", f"Syntax check failed: {s.syntax_reason}")

    if s.mx_status == "DOMAIN_INVALID":
        return _result("INVALID", "DOMAIN_INVALID", "Domain does not exist or is invalid.")

    if s.mx_status == "MX_NOT_FOUND":
        return _result("INVALID", "NO_MX", "Domain has no MX record and no usable mail-routing fallback.")

    if s.smtp_status == "SMTP_REJECTED":
        return _result(
            "INVALID", "SMTP_REJECTED",
            f"Receiving server gave a definitive rejection for this specific mailbox: {s.smtp_detail}",
        )

    # ============================================================
    # 2. RISKY — deliverable-ish, but with a real, named risk factor
    #    (checked before VALID: these are disqualifying for VALID
    #    even when SMTP accepted the address)
    # ============================================================
    if s.catch_all_status == "CATCH_ALL":
        return _result(
            "RISKY", "CATCH_ALL",
            "Domain accepts mail for arbitrary/nonexistent recipients (catch-all); this specific "
            f"mailbox's existence cannot be confirmed even though SMTP responded '{s.smtp_status}'. "
            f"{s.catch_all_detail}",
        )

    if s.disposable_status == "DISPOSABLE":
        return _result(
            "RISKY", "DISPOSABLE",
            f"Domain is a known disposable/temporary email provider: {s.disposable_reason} "
            "Mail may be deliverable short-term but the address is not suitable for long-term contact.",
        )

    if s.role_status == "ROLE_BASED":
        return _result("RISKY", "ROLE_BASED", f"{s.role_reason} Often deliverable, but not a personal mailbox.")

    if s.generic_status == "PLACEHOLDER":
        return _result("RISKY", "PLACEHOLDER", s.generic_reason)

    if s.generic_status == "TEST":
        return _result("RISKY", "TEST", s.generic_reason)

    if s.generic_status == "GENERIC":
        return _result("RISKY", "GENERIC", s.generic_reason)

    if s.smtp_status == "SMTP_BLOCKED":
        return _result(
            "RISKY", "PROVIDER_RESTRICTED",
            "Receiving server returned a provider/network-level restriction (rate limiting, IP "
            f"reputation, or policy) rather than a statement about this mailbox: {s.smtp_detail} "
            "This is NOT evidence the address is invalid — re-verify from a different IP/warmed-up "
            "sending infrastructure if a confirmed answer is needed.",
        )

    if s.smtp_status == "SMTP_TEMPORARY_FAILURE":
        return _result(
            "RISKY", "TEMPORARY_FAILURE",
            f"Receiving server returned a temporary failure (possibly greylisting): {s.smtp_detail}",
        )

    # ============================================================
    # 3. VALID — syntax + MX + conclusive SMTP accept + nothing above triggered
    # ============================================================
    smtp_conclusive_accept = s.smtp_status == "SMTP_ACCEPTED"
    if (
        smtp_conclusive_accept
        and confidence >= reqs["min_confidence_score"]
        and s.mx_status == "MX_FOUND"
    ):
        return _result(
            "VALID", "VALID",
            "Valid syntax, MX available, SMTP server conclusively accepted the recipient, domain is "
            "not catch-all, and no disposable/role/generic/blocked signal was present. "
            f"Deliverability {deliverability:.0f}/100, confidence {confidence:.0f}/100 "
            f"(person-likelihood {s.person_score:.0f}/100 — supplementary only, did not gate this result).",
        )

    # ============================================================
    # 4. UNKNOWN — everything else. SMTP inconclusive (unavailable /
    #    uncertain / timeout) with no disqualifying signal is the
    #    textbook case, and the safe default over guessing VALID.
    # ============================================================
    return _result(
        "UNKNOWN", "UNKNOWN_PATTERN",
        "Mailbox-level verification was inconclusive "
        f"(SMTP status: {s.smtp_status}) and no disqualifying signal was found. "
        f"Confidence {confidence:.0f}/100. Classified as unknown rather than guessing.",
    )
