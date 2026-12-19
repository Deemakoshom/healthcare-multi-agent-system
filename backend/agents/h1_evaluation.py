
import json
import argparse
import time
from pathlib import Path

from backend.agents.h1_llm import extract_llm, extract_llm_raw
from backend.agents.h1_text_extractor import extract_mock


ROOT = Path(__file__).resolve().parents[2]


def fact_set(data):

    facts = set()

    for field in ["patient_count", "critical_count"]:
        value = data.get(field)

        if value is not None:
            facts.add((field, value))

    for need in data.get("care_needs", []):
        facts.add(("care_need", need))

    return facts


def normalize(data):

    return {
        "patient_count": data.get("patient_count"),
        "critical_count": data.get("critical_count"),
        "care_needs": sorted(set(data.get("care_needs", []))),
        "ambiguous": data.get("ambiguous")
    }


def evaluate(extractor, name, reports):

    tp = 0
    fp = 0
    fn = 0
    correct = 0
    ambiguity_correct = 0
    failures = 0

    start = time.perf_counter()

    print(f"\n===== {name} EVALUATION =====")

    for report in reports:

        expected = report["expected"]
        gold = fact_set(expected)

        try:
            result = extractor(
                report["text"]
            ).model_dump()

        except Exception as error:

            failures += 1
            fn += len(gold)

            print(
                f"Report {report['id']}: ERROR - "
                f"{type(error).__name__}",
                flush=True
            )

            continue

        predicted = fact_set(result)

        tp += len(predicted & gold)
        fp += len(predicted - gold)
        fn += len(gold - predicted)

        is_correct = (
            normalize(result) == normalize(expected)
        )

        if is_correct:
            correct += 1

        if result["ambiguous"] == expected["ambiguous"]:
            ambiguity_correct += 1

        status = "CORRECT" if is_correct else "INCORRECT"

        print(
            f"Report {report['id']}: {status}",
            flush=True
        )

        if not is_correct:
            print("Expected:", expected)
            print("Predicted:", result, flush=True)

    accuracy = correct / len(reports)

    precision = (
        tp / (tp + fp) if tp + fp else 0
    )

    recall = (
        tp / (tp + fn) if tp + fn else 0
    )

    f1 = (
        2 * precision * recall / (precision + recall)
        if precision + recall else 0
    )

    elapsed = time.perf_counter() - start

    print("\n===== FINAL RESULTS =====")

    print("Extractor:", name)
    print("Total reports:", len(reports))
    print("Correct reports:", correct)
    print("Failed requests:", failures)
    print("True Positives:", tp)
    print("False Positives:", fp)
    print("False Negatives:", fn)

    print(f"Accuracy:  {accuracy:.2%}")
    print(f"Precision: {precision:.2%}")
    print(f"Recall:    {recall:.2%}")
    print(f"F1-score:  {f1:.2%}")

    print(
        f"Ambiguity Accuracy: "
        f"{ambiguity_correct / len(reports):.2%}"
    )

    print(f"Total time: {elapsed:.2f} seconds")


def main():

    parser = argparse.ArgumentParser()

    parser.add_argument(
        "--mode",
        choices=["llm", "regex", "both"],
        default="both"
    )

    parser.add_argument(
        "--dataset",
        default="tests/h1_labeled_reports.json",
        help="JSON report dataset, relative to the project root or an absolute path",
    )

    args = parser.parse_args()

    path = Path(args.dataset)
    if not path.is_absolute():
        path = ROOT / path
    if not path.is_file():
        raise FileNotFoundError(f"Evaluation dataset not found: {path}")

    reports = json.loads(
        path.read_text(encoding="utf-8")
    )

    if not reports:
        raise ValueError("Evaluation dataset is empty")

    if args.mode in ["regex", "both"]:
        evaluate(extract_mock, "Regex", reports)

    if args.mode in ["llm", "both"]:
        evaluate(extract_llm_raw, "Qwen3 raw", reports)
        evaluate(extract_llm, "Hybrid rules + Qwen evidence validation", reports)


if __name__ == "__main__":
    main()
