# Data File Handover Guide

## What's in the zip?

The zip contains 4 files. Here's what each one does.

---

## The Simple Version

Think of this app like a restaurant:

- **`sheet.csv`** is the menu — it's the list of companies and their basic info
- **`model_data.json`** is the kitchen — it has all the cooked-up scores, predictions, and deep financial details
- **`forecast_predictions.csv`** and **`trajectory_panel.csv`** are the raw ingredients — they get combined in a Python script to *make* `model_data.json`, but the app never touches them directly

```
                                                    ┌─────────────────────────┐
forecast_predictions.csv ───┐                       │                         │
                            ├─► Python script ─►  model_data.json  ─────►  THE APP
trajectory_panel.csv ───────┘                       │                         │
                                                    └─────────────────────────┘

sheet.csv ──────────────────────────────────────────────────────────────►  THE APP
```

---

## Which file feeds which part of the screen?

### `sheet.csv` — The Company List

This is a spreadsheet of companies with columns like Company Name, Ticker, Sector, Sub-Sector, Industry, Z-Score, Quick Ratio, Debt to EBITDA, FSS Score, and Market Cap.

**Monitor tab:**

| What you see on screen | What comes from `sheet.csv` |
|---|---|
| The **Sector** and **Sub-Sector** dropdown filters at the top | The dropdown options are built from every unique Sector and Sub-Sector value in this CSV |
| The **Results** table — columns: Company, Ticker, Sector, SubSector, Industry, Z-Score, Quick Ratio, Debt to EBITDA, Liabilities/Assets, FSS Score, Market Capitalization | Every column in the Results table *except* Probability, Forecast badges, and row rank (#) comes from this CSV |
| The **"Average Score by Sector"** table with columns: #, Sector (or Sub-Sector or Industry), Average, Median, 25%, 75%, High, Low, Companies | The grouping labels (sector/sub-sector/industry names) and company counts come from this CSV. The scores being averaged come from `model_data.json`. |
| The **box-and-whisker plots** that expand when you click a row in the averages table | Same — the groups come from this CSV, the score values from `model_data.json` |
| The **Download CSV** button at the top-right of the Results table | Exports all columns from this CSV plus the probability score from `model_data.json` |

**Lab tab:**

| What you see on screen | What comes from `sheet.csv` |
|---|---|
| **"Scatter: Probability vs Z-Score / ROA"** — the Monitor panel | Company name, ticker, sector label, and market cap come from this CSV |
| **"Bubble: Market Cap x Probability x Sector"** — the Monitor panel | Market cap and sector come from this CSV |
| **"Heatmap: Sector Risk Concentration"** — the Monitor panel | Sector names come from this CSV |
| **"Correlation Matrix: Indicator Independence"** — the Monitor panel (columns: Z-Score, Quick Ratio, Debt/EBITDA, Recv/Rev, FSS Score, FSS Change, Market Cap) | All those indicator values come from this CSV |

---

### `model_data.json` — The Brain

This is the big one. It has the model's predictions, financial details, driver breakdowns, and metadata for every company. Almost every screen on the app depends on it.

**Header (top of every page):**

| What you see | What comes from `model_data.json` |
|---|---|
| **"Data as of Oct 3, 2026"** (the date stamp in the top-right corner) | The `generated_at` date inside this file's metadata |

**Monitor tab:**

| What you see on screen | What comes from `model_data.json` |
|---|---|
| The **Probability** column in the Results table (e.g. "32.4%") | Each company's latest probability from its prediction history |
| The **Forecast** column badges — **High** (red), **Elevated** (orange), **Accelerating** (amber) | Calculated from probability thresholds (High ≥50%, Elevated ≥30%) and the acceleration flag |
| Rows that are **tinted red or amber** | Tint is based on whether the company is High/Elevated/Accelerating |
| The **"Model Indicators"** panel on the left side with checkboxes (Z-Score, Quick Ratio, EBIT/Assets, Debt/EBITDA, Liabilities/Assets, Sentiment) | The list and order of indicator checkboxes come from this file's metadata |
| The **"Distress Probability Distribution"** histogram and its summary stats (Avg, Median, 25th pct, 75th pct, High, Low, companies ≥25%, ≥50%) | The probability values being charted come from this file |
| When you switch the histogram to **"Indicator" view** and pick an indicator from the dropdown | The per-company indicator values (Z-Score, Quick Ratio, etc.) come from this file's financial data |

**Finance tab:**

| What you see on screen | What comes from `model_data.json` |
|---|---|
| The **"Finance Sector Monitor"** intro text showing counts ("X companies scored — Y Warning, Z Alert") | The list of finance-sector companies and their probability tiers |
| The **Results** table with columns: Company, Ticker, Sector, SubSector, Industry, ROA, Quick Ratio, Debt/EBITDA, Liabilities/Assets, Debt/Assets, Int. Coverage, NPL Ratio, Combined Ratio, Sentiment, Market Cap | Every value in this table — the entire Finance tab is built from the finance-sector companies in this file |
| The **Probability** column and **Warning / Alert / Monitor** badges | Same as Monitor — probability from history, tier from thresholds (Warning ≥30%, Alert ≥15%) |
| The **"Sector Model Signals"** panel on the left (ROA, Interest Coverage, Debt/Assets, NPL Ratio, Combined Ratio) | These are the sector model's indicator definitions, hard-coded but the data values come from this file |
| The histogram, averages table, and box-whisker plots on this tab | All probability and indicator values come from this file |

**Company detail popup (click any company row on any tab):**

| What you see in the popup | What comes from `model_data.json` |
|---|---|
| The big **probability number** at the top (e.g. "32.4%") colored green/amber/red | Latest probability from the company's history |
| The **"Distress Probability"** label underneath | — |
| The **up/down arrow** and text like "▲ 4.2% from last quarter" | Difference between the last two quarters in the history |
| The **"Rapid Deterioration"** amber banner (when shown) | The acceleration flag for that company |
| The **interpretation text** like "Elevated risk — monitor closely" | Derived from the probability value |
| **"What's driving the probability"** — horizontal bars for each indicator (Z-Score, Quick Ratio, etc.) with values like "+3.2pp" or "−1.8pp" | The SHAP driver values and current financial values for that company |
| The **line chart** titled **"Distress Probability — 2Q Projection"** with the blue historical line, dashed purple trend line, and shaded confidence cone | The history array (past quarters) and projection array (future quarters) for that company |
| The **"Financial Data"** collapsible accordion at the bottom with ~50 fields organized into sections: Composite Score, Liquidity, Leverage, Profitability, Cash Flow, Efficiency, Sentiment, Market, Size | The entire `financials` object for that company |
| For finance-sector companies: the **"Sector Distress Probability"** hero and the **sector metrics grid** (NPL Ratio, Texas Ratio, ROA, Interest Coverage, Debt/Assets, Combined Ratio) | The sector model probability and sector-specific metrics |

**In Distress tab:**

| What you see on screen | What comes from `model_data.json` |
|---|---|
| The table with columns: **Company, Ticker, Industry, Sector, Z-Score, TL/TA** | Companies flagged as `in_distress` or `distressed_by_sector`, along with their Z-Score and Liabilities/Assets ratio |

**Insufficient Data tab:**

| What you see on screen | What comes from `model_data.json` |
|---|---|
| The count header ("X companies with insufficient data for prediction") | Count of companies flagged as `insufficient_data` |
| The table with columns: **Company, Ticker, Industry, Market Cap** | Company name, ticker, industry, and market cap from the financials of those flagged companies |

**Lab tab:**

| What you see on screen | What comes from `model_data.json` |
|---|---|
| **"Scatter: Probability vs Z-Score / ROA"** — the probability (Y axis) and Z-Score/ROA (X axis) for each dot | Probability from history, Z-Score and ROA from financials/sector metrics |
| **"Bubble: Market Cap x Probability x Sector"** — the probability (X axis) and tier-based dot colors (High=red, Elevated=orange, etc.) | Probability and tier classification |
| **"Heatmap: Sector Risk Concentration"** — the counts, average probabilities, and tier breakdowns per sector | Probability and tier for every company |
| **"Correlation Matrix"** — the Probability row/column | Probability values correlated against indicators |
| All Finance-side panels on the Lab tab | Everything about finance companies comes from this file |

---

### `forecast_predictions.csv` — Raw Ingredient (not used by the app)

Contains the model's raw prediction outputs per company per time period.

**The app never loads this file.** It's an input to the Python script (`model/generate_frontend_data.py`) that builds `model_data.json`. Engineers working on the frontend don't need to touch it. Engineers working on the data pipeline do.

---

### `trajectory_panel.csv` — Raw Ingredient (not used by the app)

Contains historical trajectory data used by the model.

**The app never loads this file.** Same story — it's a pipeline input that gets baked into `model_data.json`.

---

### `about.md` — About Page Text (bonus file, not in the zip)

The raw text content that appears on the **About** tab. It's a markdown file that gets rendered as HTML.

---

## How they all connect

```
┌──────────────────────────────────────────────────────────────────────┐
│                        DATA PIPELINE (Python)                        │
│                                                                      │
│   forecast_predictions.csv ──┐                                       │
│                              ├──► generate_frontend_data.py          │
│   trajectory_panel.csv ──────┘              │                        │
│                                             ▼                        │
│                                      model_data.json                 │
└──────────────────────────────────────────────────────────────────────┘
                                             │
                                             ▼
┌──────────────────────────────────────────────────────────────────────┐
│                        FRONTEND (React app)                          │
│                                                                      │
│   model_data.json ───────────────────────────────┬──► Almost every   │
│                                                   │    screen         │
│   sheet.csv ─────────────────────────────────────┤                   │
│                                                   │                   │
│   about.md ──────────────────────────────────────┘   About tab only  │
└──────────────────────────────────────────────────────────────────────┘
```

## Where both files work together

Some things on screen need data from BOTH files at the same time:

- The **Results table on the Monitor tab** — the company name, ticker, sector, and financial columns come from `sheet.csv`, but the Probability column and Forecast badges come from `model_data.json`
- The **"Average Score by Sector" table** — the sector/industry grouping comes from `sheet.csv`, but the scores being averaged come from `model_data.json`
- The **Lab tab scatter plots and bubble charts (Monitor side)** — company name, sector, and market cap come from `sheet.csv`, but probability and Z-Score come from `model_data.json`
- The **Lab tab correlation matrix (Monitor side)** — the indicator columns (Z-Score, Quick Ratio, etc.) come from `sheet.csv`, but the Probability column comes from `model_data.json`

Everything on the **Finance tab**, **In Distress tab**, and **Insufficient Data tab** comes entirely from `model_data.json`.

## One-sentence summary

**`sheet.csv`** is the company roster, **`model_data.json`** is the model output, and the other two CSVs are raw ingredients that get cooked into `model_data.json` by a Python script — the frontend only reads the first two.
