"""
Pipeline orchestrator (v2).

Split into two stages so duplicate addresses are verified ONCE and
every original input row still gets its own output record (required:
dedupe for efficiency, but preserve the original row mapping in the
final export):

  1. compute_verification(normalized_email, local_part, domain)
       Runs the full engine chain (syntax -> MX -> disposable -> role
       -> generic -> person -> SMTP -> catch-all -> provider ->
       classify) exactly once per UNIQUE normalized email. Returns a
       VerificationResult — no DB/original-row concerns here.

  2. build_record(job_id, raw_value, source_row_index, verification, is_duplicate)
       Wraps a VerificationResult into an EmailRecord tied to one
       specific original input row (raw text + row index preserved),
       reusing the same computed verification for every row that
       shares a normalized email.

process_single_email() remains as a convenience wrapper (used by the
benchmark script and any single-address callers) that does both
stages for one address with no dedup concerns.
"""
from __future__ import annotations

from dataclasses import dataclass

from app.models.email_record import EmailRecord
from app.services import (
    catchall_engine,
    disposable_engine,
    dns_engine,
    generic_engine,
    person_engine,
    provider_engine,
    role_engine,
    smtp_engine,
    syntax_engine,
)
from app.services.classifier import EngineSignals, classify
from app.services.normalize import normalize_email


@dataclass
class VerificationResult:
    """Everything the pipeline learned about one normalized email address —
    independent of which original input row(s) it came from."""

    normalized_email: str
    domain: str
    local_part: str

    syntax_status: str
    syntax_reason: str
    mx_status: str
    mx_hosts: list[str]
    disposable_status: str
    role_status: str
    role_match: str | None
    generic_status: str
    generic_match: str | None
    smtp_status: str
    smtp_detail: str
    catch_all_status: str
    provider: str
    person_likelihood_score: float
    person_likelihood_band: str

    deliverability_score: float
    risk_score: float
    risk_level: str
    confidence_score: float
    confidence_band: str
    verification_tier: str
    final_category: str
    final_status: str
    risk_flags: list[str]
    reason: str

    processing_error: str | None = None


def _empty_verification_result(reason: str) -> VerificationResult:
    return VerificationResult(
        normalized_email="", domain="", local_part="",
        syntax_status="INVALID", syntax_reason=reason,
        mx_status="DOMAIN_INVALID", mx_hosts=[],
        disposable_status="UNKNOWN", role_status="UNKNOWN", role_match=None,
        generic_status="UNKNOWN", generic_match=None,
        smtp_status="SMTP_UNAVAILABLE", smtp_detail="Skipped — invalid input.",
        catch_all_status="UNKNOWN", provider="Unknown",
        person_likelihood_score=0.0, person_likelihood_band="LOW",
        deliverability_score=0.0, risk_score=0.0, risk_level="UNKNOWN",
        confidence_score=0.0, confidence_band="LOW",
        verification_tier="INVALID", final_category="INVALID_OR_UNUSABLE",
        final_status="INVALID_SYNTAX", risk_flags=[], reason=reason,
    )


def compute_verification(normalized_email: str, local_part: str, domain: str) -> VerificationResult:
    """Runs the full engine chain once for a single (already-normalized,
    already-deduplicated) email address. Never raises — internal errors
    are captured into `processing_error` and the address falls back to
    UNKNOWN rather than crashing the batch."""
    try:
        syn = syntax_engine.check_syntax(normalized_email)

        mx = (
            dns_engine.resolve_mx(domain)
            if syn.status == "VALID_FORMAT" and domain
            else dns_engine.MxResult("DOMAIN_INVALID", [], "Skipped — invalid syntax.")
        )

        disp_status, disp_reason = disposable_engine.is_disposable(domain)
        role_status, role_reason, role_match = role_engine.check_role(local_part)
        generic = generic_engine.analyze_generic(local_part)
        provider = provider_engine.detect_provider(domain, mx.hosts)
        person = person_engine.score_person_likelihood(local_part, role_status, generic)

        smtp = (
            smtp_engine.verify_mailbox(normalized_email, mx.hosts)
            if mx.status == "MX_FOUND"
            else smtp_engine.SmtpResult("SMTP_UNCERTAIN", None, "Skipped — no MX host to probe.")
        )

        catch_all = (
            catchall_engine.check_catch_all(domain, mx.hosts)
            if mx.status == "MX_FOUND"
            else catchall_engine.CatchAllResult("UNKNOWN", "Skipped — no MX host.")
        )

        signals = EngineSignals(
            normalized_email=normalized_email,
            local_part=local_part,
            domain=domain,
            syntax_status=syn.status,
            syntax_reason=syn.reason,
            mx_status=mx.status,
            mx_hosts=mx.hosts,
            disposable_status=disp_status,
            disposable_reason=disp_reason,
            role_status=role_status,
            role_reason=role_reason,
            generic_status=generic.status,
            generic_reason=generic.reason,
            smtp_status=smtp.status,
            smtp_detail=smtp.detail,
            catch_all_status=catch_all.status,
            catch_all_detail=catch_all.detail,
            provider=provider,
            person_score=person.score,
            person_band=person.band,
            person_signals=person.signals,
        )
        result = classify(signals)

        return VerificationResult(
            normalized_email=normalized_email,
            domain=domain,
            local_part=local_part,
            syntax_status=syn.status,
            syntax_reason=syn.reason,
            mx_status=mx.status,
            mx_hosts=mx.hosts,
            disposable_status=disp_status,
            role_status=role_status,
            role_match=role_match,
            generic_status=generic.status,
            generic_match=generic.matched_term,
            smtp_status=smtp.status,
            smtp_detail=smtp.detail,
            catch_all_status=catch_all.status,
            provider=provider,
            person_likelihood_score=person.score,
            person_likelihood_band=person.band,
            deliverability_score=result.deliverability_score,
            risk_score=result.risk_score,
            risk_level=result.risk_level,
            confidence_score=result.confidence_score,
            confidence_band=result.confidence_band,
            verification_tier=result.verification_tier,
            final_category=result.final_category,
            final_status=result.final_status,
            risk_flags=result.risk_flags,
            reason=result.reason,
        )

    except Exception as e:  # noqa: BLE001 — one bad address must never kill the batch
        vr = _empty_verification_result(f"Internal processing error was handled safely: {e}")
        vr.verification_tier = "UNKNOWN"
        vr.final_category = "UNCERTAIN"
        vr.final_status = "UNKNOWN_PATTERN"
        vr.processing_error = str(e)
        return vr


def build_record(
    job_id: str,
    raw_value: str,
    normalized_value: str,
    domain: str,
    local_part: str,
    source_row_index: int | None,
    verification: VerificationResult,
    is_duplicate: bool,
) -> EmailRecord:
    """Wraps a (possibly shared) VerificationResult into an EmailRecord for
    one specific original input row — this is what preserves 1:1 row
    mapping in the export even though verification itself was deduplicated."""
    reason = verification.reason
    if is_duplicate:
        reason = f"{reason} [Duplicate address — verification reused from the first occurrence in this file.]"

    return EmailRecord(
        job_id=job_id,
        original_email=raw_value,
        normalized_email=normalized_value,
        domain=domain,
        local_part=local_part,
        source_row_index=source_row_index,
        syntax_status=verification.syntax_status,
        syntax_reason=verification.syntax_reason,
        mx_status=verification.mx_status,
        mx_hosts=",".join(verification.mx_hosts) if verification.mx_hosts else None,
        disposable_status=verification.disposable_status,
        role_status=verification.role_status,
        role_match=verification.role_match,
        generic_status=verification.generic_status,
        generic_match=verification.generic_match,
        smtp_status=verification.smtp_status,
        smtp_detail=verification.smtp_detail,
        catch_all_status=verification.catch_all_status,
        provider=verification.provider,
        person_likelihood_score=verification.person_likelihood_score,
        person_likelihood_band=verification.person_likelihood_band,
        deliverability_score=verification.deliverability_score,
        risk_score=verification.risk_score,
        risk_level=verification.risk_level,
        confidence_score=verification.confidence_score,
        confidence_band=verification.confidence_band,
        verification_tier=verification.verification_tier,
        risk_flags=",".join(verification.risk_flags) if verification.risk_flags else None,
        final_category=verification.final_category,
        final_status=verification.final_status,
        reason=reason,
        is_duplicate=1 if is_duplicate else 0,
        duplicate_of_normalized_email=normalized_value if is_duplicate else None,
        processing_error=verification.processing_error,
    )


def process_single_email(job_id: str, raw_value: str, is_duplicate: bool = False) -> EmailRecord:
    """Convenience wrapper: normalize + compute + build in one call, for
    single-address callers (benchmark script, ad-hoc checks) that don't
    need cross-row dedup bookkeeping."""
    norm = normalize_email(raw_value)

    if norm.is_empty:
        verification = _empty_verification_result("Empty or missing email value.")
        return build_record(job_id, norm.original, norm.normalized, norm.domain, norm.local_part, None, verification, is_duplicate)

    verification = compute_verification(norm.normalized, norm.local_part, norm.domain)
    return build_record(job_id, norm.original, norm.normalized, norm.domain, norm.local_part, None, verification, is_duplicate)
