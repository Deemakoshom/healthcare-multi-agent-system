import re
from backend.agents.h1_text_extractor import extract_hybrid
from backend.schemas.internal import Incident, MedicalRequirements
from backend.agents.h1_memory import save_assessment

# Supported needs in the current mock dataset
SUPPORTED_NEEDS = {
    "emergency_department",
    "icu_bed",
    "emergency_surgery"
}


def assess(data: Incident, *, persist: bool = True) -> MedicalRequirements:

    # Validate incident data
    data = Incident.model_validate(data.model_dump())

    review_reasons = []
    care_needs = []
    extraction_method = "structured_input"

    # Check patient count
    if data.patient_count == 0:
        review_reasons.append("No patients reported")

    # Check source reliability
    if data.reliability < 1.0:
        review_reasons.append("Source requires verification")

    # Check professional evidence
    if data.source_kind != "synthetic_professional_assessment":
        review_reasons.append("Professional evidence requires review")

    # Normalize explicit medical needs
    for need in data.care_needs:
        normalized = need.strip().lower()
        normalized = normalized.replace(" ", "_")

        if normalized not in SUPPORTED_NEEDS:
            review_reasons.append(
                f"Unsupported medical need: {need}"
            )

        if normalized not in care_needs:
            care_needs.append(normalized)

    # Check missing medical needs
    if not care_needs:
        review_reasons.append("Medical needs are missing")

   
    # Extract and compare facts from report text
        extraction_method = "structured_input"
    if data.report_text:

        facts, extraction_method = extract_hybrid(data.report_text)

        if extraction_method == "regex_fallback":
            review_reasons.append(
                "LLM unavailable or invalid output; regex fallback used"
            )

        if facts.patient_count is not None:
            if facts.patient_count != data.patient_count:
                review_reasons.append(
                    "Patient count conflicts with report text"
                )

        if facts.critical_count is not None:
            if facts.critical_count != data.critical_count:
                review_reasons.append(
                    "Critical count conflicts with report text"
                )

        for need in facts.care_needs:
            if need not in care_needs:
                review_reasons.append(
                    f"Medical need conflicts with report: {need}"
                )

        if facts.ambiguous:
            review_reasons.append(
                "Report text requires manual review"
            )



    # Determine assessment state
    if review_reasons:
        state = "needs_review"
    else:
        state = "structured"

    # Return shared output model
      
    result = MedicalRequirements(
        context=data.context,
        location=data.location,
        patient_count=data.patient_count,
        critical_count=data.critical_count,
        care_needs=care_needs,
        assessment_state=state,
        source_ref=data.source_ref,
        review_reasons=review_reasons
    )

    if persist:
        save_assessment(data, result, extraction_method)

    return result
