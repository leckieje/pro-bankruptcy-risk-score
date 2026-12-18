"""
validation.py — QA gates for model_data.json before publishing.

Validates structure, sanity, and stability of generated model data.
"""

import json
import logging
from pathlib import Path

logger = logging.getLogger(__name__)

REQUIRED_TOP_KEYS = {"metadata", "ticker_index", "companies"}
REQUIRED_METADATA_KEYS = {
    "generated_at", "quarters", "latest_quarter", "model",
    "lookback", "indicators", "distress_threshold", "n_companies",
}
REQUIRED_COMPANY_KEYS = {
    "ticker", "company_name", "industry", "current_z_score",
    "in_distress", "insufficient_data",
    "history", "toggle_states", "financials",
}

COUNT_TOLERANCE = 0.05
DISTRESS_TOLERANCE = 0.20
MIN_COVERAGE = 0.85
MIN_FINANCIAL_COMPLETENESS = 0.90
MAX_SCORED_DROP = 0.15      # scored companies may not fall more than this vs the previous file


def is_scored(c: dict) -> bool:
    """A company that has a current score. insufficient_data / in_distress come from the Z-Score,
    which does not apply to financial companies, so those are judged by the sector model."""
    if c.get("sector_excluded"):
        return (c.get("sector_metrics") or {}).get("status") in ("healthy", "distressed")
    return not c.get("insufficient_data")


def validate_model_data(
    model_path: Path,
    previous_path: Path = None,
) -> tuple[bool, list[str]]:
    """
    Run all validation checks on a model_data.json file.

    Args:
        model_path: Path to the new model_data.json
        previous_path: Path to the previous version (for stability checks)

    Returns:
        (is_valid, issues) — True if all checks pass, list of failure descriptions
    """
    issues = []

    # Load the file
    try:
        with open(model_path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (json.JSONDecodeError, FileNotFoundError) as e:
        return False, [f"Cannot load file: {e}"]

    # 1. Schema check
    missing_top = REQUIRED_TOP_KEYS - set(data.keys())
    if missing_top:
        issues.append(f"Missing top-level keys: {missing_top}")

    metadata = data.get("metadata", {})
    missing_meta = REQUIRED_METADATA_KEYS - set(metadata.keys())
    if missing_meta:
        issues.append(f"Missing metadata keys: {missing_meta}")

    companies = data.get("companies", {})
    if not companies:
        issues.append("No companies in output")
        return False, issues

    n_total = len(companies)

    # Check company schema — flag if >5% of entries are missing required keys
    schema_failures = 0
    for code, entry in companies.items():
        missing_keys = REQUIRED_COMPANY_KEYS - set(entry.keys())
        if missing_keys:
            schema_failures += 1
    if schema_failures > 0:
        failure_pct = schema_failures / n_total
        if failure_pct > 0.05:
            issues.append(
                f"{schema_failures} companies ({failure_pct:.1%}) missing required keys"
            )
        else:
            logger.info(f"{schema_failures} companies have minor schema gaps (within tolerance)")

    # 2. Probability sanity
    bad_probs = 0
    for code, entry in companies.items():
        for h in entry.get("history", []):
            p = h.get("probability")
            if p is not None and (p < 0 or p > 1):
                bad_probs += 1
        for key, p in entry.get("toggle_states", {}).items():
            if p is not None and (p < 0 or p > 1):
                bad_probs += 1
    if bad_probs > 0:
        issues.append(f"Found {bad_probs} probability values outside [0, 1]")

    # 3. Coverage check
    n_with_history = sum(
        1 for c in companies.values()
        if c.get("history") and len(c["history"]) > 0
    )
    n_insufficient = sum(1 for c in companies.values() if c.get("insufficient_data"))
    n_scoreable = n_total - n_insufficient
    if n_scoreable > 0:
        coverage = n_with_history / n_scoreable
        if coverage < MIN_COVERAGE:
            issues.append(
                f"History coverage too low: {coverage:.1%} < {MIN_COVERAGE:.0%} "
                f"({n_with_history}/{n_scoreable} scoreable companies have history)"
            )

    # 4. Financial completeness, among scored companies (insufficient-data ones
    #    are listed without a score, so missing financials there are expected)
    n_with_assets = sum(
        1 for c in companies.values()
        if not c.get("insufficient_data")
        and c.get("financials") and c["financials"].get("total_assets") is not None
    )
    if n_scoreable > 0:
        fin_completeness = n_with_assets / n_scoreable
        if fin_completeness < MIN_FINANCIAL_COMPLETENESS:
            issues.append(
                f"Financial completeness too low: {fin_completeness:.1%} < "
                f"{MIN_FINANCIAL_COMPLETENESS:.0%}"
            )

    # 5. No NaN string leaks
    json_str = json.dumps(data)
    if '"NaN"' in json_str or '"nan"' in json_str:
        issues.append("Found 'NaN' string values in JSON (should be null)")

    # 6. Stability checks (if previous version available)
    if previous_path and previous_path.exists():
        try:
            with open(previous_path, "r", encoding="utf-8") as f:
                prev_data = json.load(f)
            prev_companies = prev_data.get("companies", {})
            prev_count = len(prev_companies)

            if prev_count > 0:
                count_change = abs(n_total - prev_count) / prev_count
                if count_change > COUNT_TOLERANCE:
                    issues.append(
                        f"Company count changed by {count_change:.1%} "
                        f"({prev_count} → {n_total}), exceeds {COUNT_TOLERANCE:.0%} tolerance"
                    )

                # A new quarter that is only partly reported must not shrink the scored universe
                # (the model scores each company on its own latest quarter, so it should not).
                prev_scored = sum(1 for c in prev_companies.values() if is_scored(c))
                curr_scored = sum(1 for c in companies.values() if is_scored(c))
                if prev_scored > 0 and (prev_scored - curr_scored) / prev_scored > MAX_SCORED_DROP:
                    issues.append(
                        f"Scored companies fell {(prev_scored - curr_scored) / prev_scored:.1%} "
                        f"({prev_scored} → {curr_scored}), exceeds {MAX_SCORED_DROP:.0%}"
                    )

                prev_distressed = sum(1 for c in prev_companies.values() if c.get("in_distress"))
                curr_distressed = sum(1 for c in companies.values() if c.get("in_distress"))
                if prev_distressed > 0:
                    distress_change = abs(curr_distressed - prev_distressed) / prev_distressed
                    if distress_change > DISTRESS_TOLERANCE:
                        issues.append(
                            f"In-distress count changed by {distress_change:.1%} "
                            f"({prev_distressed} → {curr_distressed}), "
                            f"exceeds {DISTRESS_TOLERANCE:.0%} tolerance"
                        )
        except (json.JSONDecodeError, KeyError) as e:
            logger.warning(f"Could not load previous data for comparison: {e}")

    is_valid = len(issues) == 0
    if is_valid:
        logger.info(f"Validation PASSED: {n_total} companies, {n_with_history} with history")
    else:
        logger.warning(f"Validation FAILED with {len(issues)} issue(s)")

    return is_valid, issues


if __name__ == "__main__":
    import sys
    logging.basicConfig(level=logging.INFO)

    if len(sys.argv) < 2:
        print("Usage: python validation.py <path_to_model_data.json> [previous_version_path]")
        sys.exit(1)

    model_path = Path(sys.argv[1])
    prev_path = Path(sys.argv[2]) if len(sys.argv) > 2 else None

    is_valid, issues = validate_model_data(model_path, prev_path)
    if is_valid:
        print("PASSED")
    else:
        print("FAILED:")
        for issue in issues:
            print(f"  - {issue}")
        sys.exit(1)
