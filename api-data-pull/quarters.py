"""Quarter definitions and date math for the historical pipeline."""

from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True)
class Quarter:
    year: int
    q: int

    @property
    def label(self) -> str:
        return f"Q{self.q}_{self.year}"

    @property
    def fss_start(self) -> str:
        month = {1: "01", 2: "04", 3: "07", 4: "10"}[self.q]
        return f"{self.year}-{month}-01"

    @property
    def fss_end(self) -> str:
        ends = {1: "03-31", 2: "06-30", 3: "09-30", 4: "12-31"}
        return f"{self.year}-{ends[self.q]}"

    @property
    def end_date(self) -> date:
        return date.fromisoformat(self.fss_end)

    @property
    def lseg_period(self) -> str:
        # DEPRECATED: LSEG returns fiscal-YEAR values for this period string.
        # Use lseg_financials.fetch_quarterly_panel instead.
        return f"FQ{self.q}{self.year}"


FIRST_QUARTER = Quarter(2019, 4)


def latest_completed_quarter(today: date | None = None) -> Quarter:
    """Most recent calendar quarter that has fully ended."""
    today = today or date.today()
    q = (today.month - 1) // 3 + 1  # current (in-progress) quarter
    return Quarter(today.year - 1, 4) if q == 1 else Quarter(today.year, q - 1)


def current_quarter(today: date | None = None) -> Quarter:
    """Calendar quarter in progress today."""
    today = today or date.today()
    return Quarter(today.year, (today.month - 1) // 3 + 1)


def quarter_of(d) -> Quarter:
    """Calendar quarter containing a date (datetime/date/Timestamp)."""
    return Quarter(d.year, (d.month - 1) // 3 + 1)


def quarter_range(first: Quarter, last: Quarter) -> list[Quarter]:
    out, y, q = [], first.year, first.q
    while (y, q) <= (last.year, last.q):
        out.append(Quarter(y, q))
        y, q = (y + 1, 1) if q == 4 else (y, q + 1)
    return out


# Newest first (matches previous ordering). Grows automatically each quarter.
ALL_QUARTERS = list(reversed(quarter_range(FIRST_QUARTER, latest_completed_quarter())))

QUARTER_MAP = {q.label: q for q in ALL_QUARTERS}


def parse_quarter_arg(arg: str) -> list[Quarter]:
    """Parse comma-separated quarter labels like 'Q1_2026,Q4_2025'."""
    quarters = []
    for token in arg.split(","):
        token = token.strip()
        if token not in QUARTER_MAP:
            raise ValueError(
                f"Unknown quarter '{token}'. Valid: {', '.join(QUARTER_MAP.keys())}"
            )
        quarters.append(QUARTER_MAP[token])
    return quarters
