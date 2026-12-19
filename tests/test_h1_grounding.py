import json
from pathlib import Path

from backend.agents.h1_llm import EvidenceClaim, LLMExtraction, _ground_to_report


DATA = Path(__file__).parents[1] / "tests" / "h1_labeled_reports.json"


def test_grounding_rejects_hallucinations_across_development_examples():
    reports = json.loads(DATA.read_text(encoding="utf-8"))
    hallucinated = LLMExtraction(
        patient_count=99,
        critical_count=8,
        care_needs=["emergency_surgery"],
        ambiguous=False,
    )

    for report in reports:
        grounded = _ground_to_report(hallucinated, report["text"]).model_dump()
        expected = dict(report["expected"])
        grounded.pop("evidence")
        grounded["care_needs"] = sorted(grounded["care_needs"])
        expected["care_needs"] = sorted(expected["care_needs"])
        assert grounded == expected, report["id"]


def test_zero_critical_count_is_distinct_from_unknown():
    facts = LLMExtraction(
        patient_count=None,
        critical_count=None,
        care_needs=[],
        ambiguous=True,
    )

    grounded = _ground_to_report(
        facts,
        "There are 6 patients and 0 critical cases. "
        "They need emergency department services.",
    )

    assert grounded.patient_count == 6
    assert grounded.critical_count == 0
    assert grounded.care_needs == ["emergency_department"]
    assert grounded.ambiguous is False


def test_negated_need_does_not_cancel_positive_need_after_but():
    facts = LLMExtraction(
        patient_count=2,
        critical_count=0,
        care_needs=["icu_bed"],
        ambiguous=False,
    )

    grounded = _ground_to_report(
        facts,
        "There are 2 patients and 0 critical cases. "
        "No ICU bed is required, but emergency surgery is required.",
    )

    assert grounded.care_needs == ["emergency_surgery"]
    assert grounded.ambiguous is False


def test_conflicting_patient_counts_are_withheld_for_review():
    facts = LLMExtraction(
        patient_count=4,
        critical_count=0,
        care_needs=[],
        ambiguous=False,
    )

    grounded = _ground_to_report(
        facts,
        "The first report says 4 patients, but another report says 7 patients. "
        "The correct count is unknown.",
    )

    assert grounded.patient_count is None
    assert grounded.ambiguous is True


def test_llm_can_extract_unusual_wording_with_verbatim_evidence():
    facts = LLMExtraction(
        patient_count=4,
        critical_count=2,
        care_needs=["icu_bed"],
        ambiguous=False,
        evidence=[
            EvidenceClaim(
                field="patient_count",
                value="4",
                quote="Four civilians are present",
            ),
            EvidenceClaim(
                field="critical_count",
                value="2",
                quote="Two have a life-threatening presentation",
            ),
            EvidenceClaim(
                field="care_need",
                value="icu_bed",
                quote="ICU support is required",
            ),
        ],
    )

    grounded = _ground_to_report(
        facts,
        "Four civilians are present. Two have a life-threatening presentation. "
        "ICU support is required.",
    )

    assert grounded.patient_count == 4
    assert grounded.critical_count == 2
    assert grounded.care_needs == ["icu_bed"]
    assert grounded.ambiguous is False


def test_model_claim_without_a_verbatim_quote_is_rejected():
    facts = LLMExtraction(
        patient_count=12,
        critical_count=None,
        care_needs=[],
        ambiguous=False,
        evidence=[
            EvidenceClaim(
                field="patient_count",
                value="12",
                quote="12 patients",
            )
        ],
    )

    grounded = _ground_to_report(
        facts,
        "The number of patients is unknown and required services are unclear.",
    )

    assert grounded.patient_count is None
    assert grounded.ambiguous is True


def test_resource_mention_without_a_request_is_not_a_care_need():
    facts = LLMExtraction(
        patient_count=3,
        critical_count=0,
        care_needs=["icu_bed", "emergency_surgery"],
        ambiguous=False,
        evidence=[
            EvidenceClaim(
                field="care_need",
                value="icu_bed",
                quote="The hospital has an ICU",
            ),
            EvidenceClaim(
                field="care_need",
                value="emergency_surgery",
                quote="The hospital has an operating room",
            ),
        ],
    )

    grounded = _ground_to_report(
        facts,
        "There are 3 patients and 0 critical cases. The hospital has an ICU "
        "and an operating room.",
    )

    assert grounded.care_needs == []
    assert grounded.ambiguous is True


def test_missing_patient_listing_is_not_misread_as_zero():
    facts = LLMExtraction(
        patient_count=0,
        critical_count=0,
        care_needs=[],
        ambiguous=False,
        evidence=[
            EvidenceClaim(field="patient_count", value="0", quote="No patients listed."),
            EvidenceClaim(field="critical_count", value="0", quote="No critical counts listed."),
        ],
    )

    grounded = _ground_to_report(
        facts,
        "No patients listed. No critical counts listed. Required services are unknown.",
    )

    assert grounded.patient_count is None
    assert grounded.critical_count is None
    assert grounded.ambiguous is True

    explicit_none = _ground_to_report(
        facts,
        "There are no patients. The critical count and required services are unknown.",
    )
    assert explicit_none.patient_count == 0
    assert explicit_none.critical_count is None
    assert explicit_none.ambiguous is True


def test_explicit_zero_is_preserved_but_missing_zero_is_not_inferred():
    facts = LLMExtraction(
        patient_count=None,
        critical_count=None,
        care_needs=["emergency_department"],
        ambiguous=True,
    )

    grounded = _ground_to_report(
        facts,
        "There are 4 patients and zero critical cases. They need emergency department services.",
    )

    assert grounded.patient_count == 4
    assert grounded.critical_count == 0
    assert grounded.care_needs == ["emergency_department"]
    assert grounded.ambiguous is False


def test_tentative_count_is_withheld_for_review():
    facts = LLMExtraction(
        patient_count=4,
        critical_count=0,
        care_needs=["emergency_department"],
        ambiguous=False,
        evidence=[
            EvidenceClaim(field="patient_count", value="4", quote="Possibly 4 patients."),
            EvidenceClaim(field="care_need", value="emergency_department", quote="ED support is required."),
        ],
    )

    grounded = _ground_to_report(
        facts,
        "Possibly 4 patients. Zero critical cases. ED support is required.",
    )

    assert grounded.patient_count is None
    assert grounded.critical_count == 0
    assert grounded.ambiguous is True


def test_zero_critical_cases_is_distinct_from_unlisted_critical_count():
    facts = LLMExtraction(
        patient_count=4,
        critical_count=0,
        care_needs=["icu_bed"],
        ambiguous=False,
    )

    explicit_zero = _ground_to_report(
        facts,
        "4 patients. No critical cases. ICU support is required.",
    )
    unlisted = _ground_to_report(
        facts,
        "4 patients. No critical counts listed. ICU support is required.",
    )
    cases_unlisted = _ground_to_report(
        facts,
        "4 patients. No critical cases listed. ICU support is required.",
    )

    assert explicit_zero.critical_count == 0
    assert unlisted.critical_count is None
    assert unlisted.ambiguous is True
    assert cases_unlisted.critical_count is None
    assert cases_unlisted.ambiguous is True


def test_positive_need_survives_adjacent_negated_need():
    facts = LLMExtraction(
        patient_count=2,
        critical_count=0,
        care_needs=["icu_bed"],
        ambiguous=False,
    )

    grounded = _ground_to_report(
        facts,
        "2 patients, zero critical cases. They do not need ICU, but emergency surgery is required.",
    )

    assert grounded.care_needs == ["emergency_surgery"]


def test_approximate_or_range_count_is_not_returned_as_exact():
    facts = LLMExtraction(
        patient_count=4,
        critical_count=2,
        care_needs=["emergency_department"],
        ambiguous=False,
        evidence=[
            EvidenceClaim(field="patient_count", value="4", quote="4 patients"),
            EvidenceClaim(field="critical_count", value="2", quote="2 critical cases"),
            EvidenceClaim(field="care_need", value="emergency_department", quote="ED support is required"),
        ],
    )

    tentative = _ground_to_report(
        facts,
        "At least 4 patients and about 2 critical cases. ED support is required.",
    )
    ranged = _ground_to_report(
        facts,
        "There are 4 patients, with 1 to 2 critical cases. ED support is required.",
    )

    assert tentative.patient_count is None
    assert tentative.critical_count is None
    assert tentative.ambiguous is True
    assert ranged.patient_count == 4
    assert ranged.critical_count is None
    assert ranged.ambiguous is True


def test_tentative_need_is_not_returned_as_confirmed():
    facts = LLMExtraction(
        patient_count=2,
        critical_count=0,
        care_needs=["icu_bed", "emergency_surgery"],
        ambiguous=False,
    )

    grounded = _ground_to_report(
        facts,
        "2 patients, zero critical cases. They may need ICU, but emergency surgery is required.",
    )

    assert grounded.care_needs == ["emergency_surgery"]
    assert grounded.ambiguous is True


def test_impossible_critical_count_is_withheld_not_exposed():
    facts = LLMExtraction(
        patient_count=3,
        critical_count=5,
        care_needs=["emergency_department"],
        ambiguous=False,
    )

    grounded = _ground_to_report(
        facts,
        "There are 3 patients and 5 critical cases. ED support is required.",
    )

    assert grounded.patient_count is None
    assert grounded.critical_count is None
    assert grounded.ambiguous is True
