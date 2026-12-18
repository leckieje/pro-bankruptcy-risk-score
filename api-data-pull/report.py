"""
report.py — Generate and send change reports after model regeneration.

Compares the new model_data.json to the previous version and produces
a human-readable summary of what changed.
"""

import json
import logging
import os
import smtplib
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from pathlib import Path
from datetime import datetime

logger = logging.getLogger(__name__)


def generate_change_report(new_path: Path, previous_path: Path = None) -> str:
    """
    Compare new model_data.json to previous and produce a text summary.

    Returns a formatted report string.
    """
    with open(new_path) as f:
        new_data = json.load(f)

    meta = new_data["metadata"]
    companies = new_data["companies"]

    n_total = len(companies)
    # Buckets are exclusive and finance comes first, matching the site's tabs. in_distress and
    # insufficient_data come from the Z-Score, which does not apply to banks, insurers and REITs,
    # so those flags are ignored for sector_excluded companies (the Finance tab scores them with
    # the sector model instead).
    fin = [c for c in companies.values() if c.get("sector_excluded")]
    rest = [c for c in companies.values() if not c.get("sector_excluded")]
    n_sector = len(fin)
    n_sector_scored = sum(1 for c in fin
                          if c.get("history") or (c.get("sector_model") or {}).get("probability") is not None)
    n_distressed = sum(1 for c in rest if c.get("in_distress"))
    n_insufficient = sum(1 for c in rest if c.get("insufficient_data"))
    n_monitor = len(rest) - n_distressed - n_insufficient

    # Tier counts for monitor companies
    high = []
    elevated = []
    accelerating = []
    for code, entry in companies.items():
        if entry.get("in_distress") or entry.get("insufficient_data") or entry.get("sector_excluded"):
            continue
        hist = entry.get("history", [])
        if not hist:
            continue
        prob = hist[-1]["probability"]
        name = entry.get("company_name", code)
        ticker = entry.get("ticker", "")
        if prob >= 0.50:
            high.append((name, ticker, prob))
        elif prob >= 0.30:
            elevated.append((name, ticker, prob))
        elif entry.get("acceleration_flag"):
            accelerating.append((name, ticker, prob))

    lines = [
        f"BANKRUPTCY RISK MONITOR — Update Report",
        f"Generated: {meta.get('generated_at', 'unknown')}",
        f"Latest quarter: {meta.get('latest_quarter', 'unknown')}",
        f"",
        f"═══ UNIVERSE SUMMARY ═══",
        f"  Total companies:    {n_total}",
        f"  Monitor (scored):   {n_monitor}",
        f"  Finance (sector):   {n_sector} ({n_sector_scored} scored)",
        f"  In Distress:        {n_distressed}",
        f"  Insufficient Data:  {n_insufficient}",
    ]
    counts = meta.get("as_of_counts")
    if counts:
        lines += [
            f"",
            f"═══ HOW CURRENT EACH COMPANY IS (scored on its own latest quarter) ═══",
            f"  Newest quarter ({meta.get('latest_quarter')}):  {counts.get('current', 0)}",
            f"  One quarter behind:        {counts.get('1_behind', 0)}",
            f"  Two or more behind:        {counts.get('2_plus_behind', 0)}",
            f"  No recent data (unscored): {counts.get('no_recent_data', 0)}",
            f"  Last complete quarter:     {meta.get('complete_quarter', 'unknown')}",
        ]
    lines += [
        f"",
        f"═══ RISK TIERS (Monitor) ═══",
        f"  High (≥50%):        {len(high)}",
        f"  Elevated (≥30%):    {len(elevated)}",
        f"  Accelerating:       {len(accelerating)}",
    ]

    # Compare to previous if available
    if previous_path and previous_path.exists():
        try:
            with open(previous_path) as f:
                prev_data = json.load(f)
            prev_companies = prev_data["companies"]
            changes = _compute_changes(prev_companies, companies)
            lines.extend(["", "═══ CHANGES FROM PREVIOUS ═══"])
            lines.extend(changes)
        except (json.JSONDecodeError, KeyError) as e:
            lines.extend(["", f"(Could not compare to previous: {e})"])

    # Top risks
    if high:
        lines.extend(["", "═══ HIGH RISK (≥50%) ═══"])
        for name, ticker, prob in sorted(high, key=lambda x: -x[2])[:15]:
            lines.append(f"  {ticker:8s} {name:40s} {prob:.0%}")

    if elevated:
        lines.extend(["", f"═══ ELEVATED (≥30%) — Top 10 of {len(elevated)} ═══"])
        for name, ticker, prob in sorted(elevated, key=lambda x: -x[2])[:10]:
            lines.append(f"  {ticker:8s} {name:40s} {prob:.0%}")

    if accelerating:
        lines.extend(["", f"═══ ACCELERATING (≥10pp jump) ═══"])
        for name, ticker, prob in sorted(accelerating, key=lambda x: -x[2])[:10]:
            lines.append(f"  {ticker:8s} {name:40s} {prob:.0%}")

    return "\n".join(lines)


def _compute_changes(prev_companies: dict, new_companies: dict) -> list[str]:
    """Compute meaningful changes between two model versions."""
    lines = []

    # New to distress
    newly_distressed = []
    left_distress = []
    new_high = []
    dropped_from_high = []
    newly_accelerating = []
    departed = []
    arrived = []

    prev_codes = set(prev_companies.keys())
    new_codes = set(new_companies.keys())

    for code in new_codes - prev_codes:
        entry = new_companies[code]
        arrived.append((entry.get("company_name", code), entry.get("ticker", "")))

    for code in prev_codes - new_codes:
        entry = prev_companies[code]
        departed.append((entry.get("company_name", code), entry.get("ticker", "")))

    for code in prev_codes & new_codes:
        prev = prev_companies[code]
        curr = new_companies[code]
        name = curr.get("company_name", code)
        ticker = curr.get("ticker", "")

        prev_distressed = prev.get("in_distress", False)
        curr_distressed = curr.get("in_distress", False)

        if curr_distressed and not prev_distressed:
            newly_distressed.append((name, ticker))
        elif prev_distressed and not curr_distressed:
            left_distress.append((name, ticker))

        prev_hist = prev.get("history", [])
        curr_hist = curr.get("history", [])
        prev_prob = prev_hist[-1]["probability"] if prev_hist else None
        curr_prob = curr_hist[-1]["probability"] if curr_hist else None

        if curr_prob is not None and prev_prob is not None:
            if curr_prob >= 0.50 and prev_prob < 0.50:
                new_high.append((name, ticker, curr_prob))
            elif prev_prob >= 0.50 and curr_prob < 0.50:
                dropped_from_high.append((name, ticker, curr_prob))

        if curr.get("acceleration_flag") and not prev.get("acceleration_flag"):
            newly_accelerating.append((name, ticker, curr_prob or 0))

    if newly_distressed:
        lines.append(f"  Entered Distress ({len(newly_distressed)}):")
        for name, ticker in newly_distressed[:10]:
            lines.append(f"    ↓ {ticker} — {name}")

    if left_distress:
        lines.append(f"  Left Distress ({len(left_distress)}):")
        for name, ticker in left_distress[:10]:
            lines.append(f"    ↑ {ticker} — {name}")

    if new_high:
        lines.append(f"  Moved to High Risk ({len(new_high)}):")
        for name, ticker, prob in new_high[:10]:
            lines.append(f"    ⚠ {ticker} — {name} ({prob:.0%})")

    if dropped_from_high:
        lines.append(f"  Dropped from High Risk ({len(dropped_from_high)}):")
        for name, ticker, prob in dropped_from_high[:10]:
            lines.append(f"    ✓ {ticker} — {name} ({prob:.0%})")

    if newly_accelerating:
        lines.append(f"  Newly Accelerating ({len(newly_accelerating)}):")
        for name, ticker, prob in newly_accelerating[:10]:
            lines.append(f"    ⇡ {ticker} — {name} ({prob:.0%})")

    if departed:
        lines.append(f"  Departed universe ({len(departed)}):")
        for name, ticker in departed[:5]:
            lines.append(f"    ✕ {ticker} — {name}")

    if arrived:
        lines.append(f"  New to universe ({len(arrived)}):")
        for name, ticker in arrived[:5]:
            lines.append(f"    + {ticker} — {name}")

    if not lines:
        lines.append("  No significant changes detected.")

    return lines


def send_email_report(report: str, recipient: str = None):
    """
    Send the change report via email.

    Requires env vars:
        SMTP_HOST, SMTP_PORT, SMTP_USER, SMTP_PASSWORD
        REPORT_RECIPIENT (or pass recipient arg)
    """
    recipient = recipient or os.environ.get("REPORT_RECIPIENT")
    if not recipient:
        logger.warning("No REPORT_RECIPIENT configured — skipping email")
        return

    smtp_host = os.environ.get("SMTP_HOST", "smtp.gmail.com")
    smtp_port = int(os.environ.get("SMTP_PORT", "587"))
    smtp_user = os.environ.get("SMTP_USER")
    smtp_password = os.environ.get("SMTP_PASSWORD")

    if not smtp_user or not smtp_password:
        logger.warning("SMTP credentials not configured — skipping email")
        logger.info("Report would have been:\n" + report)
        return

    msg = MIMEMultipart()
    msg["From"] = smtp_user
    msg["To"] = recipient
    msg["Subject"] = f"Bankruptcy Monitor Update — {datetime.now().strftime('%b %d, %Y')}"

    msg.attach(MIMEText(report, "plain"))

    try:
        with smtplib.SMTP(smtp_host, smtp_port) as server:
            server.starttls()
            server.login(smtp_user, smtp_password)
            server.send_message(msg)
        logger.info(f"Report emailed to {recipient}")
    except Exception as e:
        logger.error(f"Failed to send email: {e}")
        logger.info("Report contents:\n" + report)


if __name__ == "__main__":
    import sys
    logging.basicConfig(level=logging.INFO)

    if len(sys.argv) < 2:
        print("Usage: python report.py <model_data.json> [previous_model_data.json]")
        sys.exit(1)

    new_path = Path(sys.argv[1])
    prev_path = Path(sys.argv[2]) if len(sys.argv) > 2 else None

    report = generate_change_report(new_path, prev_path)
    print(report)
