"""
Shared configuration for the bankruptcy risk scoring model.

Paths are relative to this project's structure:
  - Historical data: ../api-data-pull/output/historical/
  - Frontend output: ../src/data/
  - Supporting data: ./data/
"""

from pathlib import Path

MODEL_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = MODEL_DIR.parent
HISTORICAL_DATA_DIR = PROJECT_ROOT / "api-data-pull" / "output" / "historical"
FRONTEND_DATA_DIR = PROJECT_ROOT / "src" / "data"
MODEL_DATA_DIR = MODEL_DIR / "data"

QUARTERS = [
    "Q4_2019", "Q1_2020", "Q2_2020", "Q3_2020", "Q4_2020",
    "Q1_2021", "Q2_2021", "Q3_2021", "Q4_2021",
    "Q1_2022", "Q2_2022", "Q3_2022", "Q4_2022",
    "Q1_2023", "Q2_2023", "Q3_2023", "Q4_2023",
    "Q1_2024", "Q2_2024", "Q3_2024", "Q4_2024",
    "Q1_2025", "Q2_2025", "Q3_2025", "Q4_2025",
    "Q1_2026",
]

MIN_MARKET_CAP = 5_000_000   # floor for ALL companies (main + financial model, and published output)

# SPACs / shell companies: Z-Score and financial ratios are meaningless for a
# cash-in-trust vehicle, so they are dropped from training, scoring and output.
SHELL_INDUSTRIES = {"Shell Company", "Blank Checks", "Shell Companies"}
# Name rule only where the industry is missing or a holding/investment bucket —
# de-SPAC'd operating companies keep the old "Acquisition Corp" name in FSS but
# carry a real industry, and must stay in.
SPAC_NAME_INDUSTRIES = {"", "Investment Holding Companies", "Financial Investment Services"}
SPAC_NAME_PATTERN = r"\bacquisition\s+(corp|corporation|co|company|holdings)\b|\bblank check\b"
MIN_TOTAL_ASSETS = 1.0
FSS_MIN_ARTICLES = 10

X3_CAP = (-10, 10)
X4_CAP = (0, 100)
X5_CAP = (0, 20)
Z_CAP = (-10, 50)

DISTRESS_THRESHOLD = 1.81
LOOKBACK = 6
N_ESTIMATORS = 200
MAX_DEPTH_RF = 8
# None = unweighted, so RF probabilities stay on the real base-rate scale
# ('balanced' inflated them toward 0.5). Revisited in model/backtest.py.
RF_CLASS_WEIGHT = None
MAX_DEPTH_GB = 4
LEARNING_RATE = 0.05

INDICATORS = ["z_score", "quick_ratio", "ebit_ta", "debt_ebitda", "tl_ta", "fss_score"]
INDICATOR_ORDER = INDICATORS

ALL_INDICATOR_COLS = [
    "z_score", "quick_ratio", "debt_ebitda", "recv_revenue",
    "fss_score", "fss_weekly_change", "current_ratio",
    "interest_coverage", "wc_ta", "ebit_ta", "tl_ta",
]
