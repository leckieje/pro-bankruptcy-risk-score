"""Quarter definitions and date math for the historical pipeline."""

from dataclasses import dataclass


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
    def lseg_period(self) -> str:
        return f"FQ{self.q}{self.year}"


ALL_QUARTERS = [
    Quarter(2026, 1),
    Quarter(2025, 4),
    Quarter(2025, 3),
    Quarter(2025, 2),
    Quarter(2025, 1),
    Quarter(2024, 4),
    Quarter(2024, 3),
    Quarter(2024, 2),
    Quarter(2024, 1),
    Quarter(2023, 4),
    Quarter(2023, 3),
    Quarter(2023, 2),
    Quarter(2023, 1),
    Quarter(2022, 4),
    Quarter(2022, 3),
    Quarter(2022, 2),
    Quarter(2022, 1),
    Quarter(2021, 4),
    Quarter(2021, 3),
    Quarter(2021, 2),
    Quarter(2021, 1),
    Quarter(2020, 4),
    Quarter(2020, 3),
    Quarter(2020, 2),
    Quarter(2020, 1),
    Quarter(2019, 4),
]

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
