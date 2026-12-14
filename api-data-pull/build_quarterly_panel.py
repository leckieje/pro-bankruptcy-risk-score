#!/usr/bin/env python3
"""
build_quarterly_panel.py — Build the quarterly input files (output/historical/Q*.csv)
from true fiscal-quarter LSEG data, aligned to calendar quarters.

Replaces the LSEG step of historical.py, which used period strings that LSEG
answers with fiscal-YEAR values (so every "quarter" repeated annual figures).

What it does
------------
1. Universe = today's active matched companies (FSS taxonomy + match cache)
   PLUS US companies that delisted since the study start (LSEG inactive
   screen), so companies that failed or were acquired stay in history
   (removes survivorship bias).
2. Pulls ~32 fiscal quarters of approved raw items per company, each value
   paired with its period-end date.
3. Places each fiscal quarter in the calendar quarter containing
   (period_end - 15 days), so 52/53-week years ending a few days into the next
   month still land in the right quarter.
4. Adds trailing-twelve-month (TTM) sums for flow items (revenue, EBIT, ...).
5. Market cap on each calendar quarter's last trading day.
6. Sentiment (FSS) for each calendar quarter: reused from existing files when
   available, pulled otherwise.

Usage
-----
    python build_quarterly_panel.py                    # all quarters
    python build_quarterly_panel.py --recent 3         # rebuild latest 3 quarters only (ongoing pulls)
    python build_quarterly_panel.py --limit 50         # small test run
    python build_quarterly_panel.py --skip-fss-pull    # never call FSS; reuse only
"""

import argparse
import asyncio
import json
import logging
import re
import shutil
import sys
from datetime import date, datetime
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).parent))

from config import CACHE_DIR, HISTORICAL_OUTPUT_DIR, LSEG_MODULE_PATH, get_lseg_credentials, load_env
from filters import ETF_EXCLUSION_KEYWORDS, exclude_etfs, filter_active_listed_usa
from quarters import FIRST_QUARTER, Quarter, latest_completed_quarter, quarter_range

sys.path.insert(0, LSEG_MODULE_PATH)
from lseg_client import LSEGClient  # noqa: E402
import lseg_financials as lf  # noqa: E402

sys.path.insert(0, str(Path(__file__).parent.parent))
from model.sector_distress import is_excluded_sector  # noqa: E402

logger = logging.getLogger(__name__)

_US_SUFFIXES = (".O", ".N", ".A", ".K", ".OQ", ".PK", ".NB")
# This pipeline is the only user of the LSEG credentials, so take over any
# session a crashed earlier run left open instead of failing on the quota.
FORCE_SIGNON = True
N_QUARTERS_PULL = 32          # ~8 years: covers Q4_2019 lookback + TTM
QUARTER_SHIFT_DAYS = 15       # period_end - 15d decides the calendar quarter
MCAP_MAX_DAYS_BEFORE_QEND = 7  # market cap must be within a week of quarter-end
FUND_TRBC = {"Closed End Funds", "Mutual Funds", "Exchange-Traded Funds", "UK Investment Trusts"}

# Flow items (one quarter's activity) — TTM = sum of the last 4 quarters
FLOW_COLS = [
    "IQ_TOTAL_REV_Q", "IQ_EBIT_Q", "IQ_EBITDA_Q", "IQ_DA_Q", "IQ_INT_EXP_Q", "IQ_GP_Q",
    "IQ_NET_INC_PARENT_Q", "IQ_OPER_INC_RE_Q", "IQ_NET_CASHFLOW_OP_Q",
    "FIN_LOAN_LOSS_PROV", "FIN_NET_INT_INCOME", "FIN_NET_PREM_EARNED",
    "FIN_LOSSES_BENEFITS", "FIN_UW_COMMISSIONS", "FIN_AMORT_PAC",
]

# In the latest N quarters, a saved row with ALL sentiment columns empty counts as missing and is
# pulled again (recovers from an FSS outage). Older quarters keep what was saved.
FSS_RETRY_QUARTERS = 3

FSS_COLS = [
    "FSS_Score_Avg", "FSS_Score_Max", "FSS_Weekly_Change_Avg",
    "FSS_Total_Articles", "FSS_Negative_Articles", "FSS_Positive_Articles",
]

_SUFFIX_RE = re.compile(
    r"\b(the|inc|incorporated|corp|corporation|co|company|ltd|limited|plc|llc|lp|"
    r"holdings?|group|sa|nv|ag)\b"
)


def norm_name(name) -> str:
    if name is None or pd.isna(name):
        return ""
    s = str(name).lower()
    s = re.sub(r"[^a-z0-9 ]", " ", s)
    s = _SUFFIX_RE.sub(" ", s)
    return " ".join(s.split())


def assign_quarter(ts: pd.Series) -> pd.Series:
    shifted = ts - pd.Timedelta(days=QUARTER_SHIFT_DAYS)
    return "Q" + shifted.dt.quarter.astype(str) + "_" + shifted.dt.year.astype(str)


# ---------------------------------------------------------------------------
# Universe
# ---------------------------------------------------------------------------

def load_active_universe(limit=None) -> pd.DataFrame:
    """Today's Active/Listed/USA FSS companies (all rows, matched or not)."""
    with open(CACHE_DIR / "fss_companies.json", encoding="utf-8") as f:
        taxonomy = json.load(f)
    filtered = exclude_etfs(filter_active_listed_usa(taxonomy))
    if limit:
        filtered = filtered[:limit]
    with open(CACHE_DIR / "match_cache.json", encoding="utf-8") as f:
        match_cache = json.load(f)

    rows = []
    for c in filtered:
        code, ticker = c.get("_CompanyCode", ""), c.get("ExchangeTicker", "")
        entry = match_cache.get(f"{code}_{ticker}", {})
        ric = entry.get("lseg_ric") if entry.get("verified") else None
        if ric and (not any(ric.endswith(s) for s in _US_SUFFIXES) or "^" in ric):
            ric = None
        rows.append({
            "Company": c.get("CompanyName", ""),
            "CompanyCode": code,
            "Ticker": ticker,
            "LSEG_RIC": ric,
            "Industry": c.get("IndustryDescriptor", ""),
            "ListingStatus": "active",
            "RetireDate": None,
        })
    df = pd.DataFrame(rows)
    # One row per RIC (a few FSS entries map to the same instrument)
    with_ric = df[df.LSEG_RIC.notna()].drop_duplicates("LSEG_RIC")
    return pd.concat([with_ric, df[df.LSEG_RIC.isna()]], ignore_index=True)


def load_inactive_universe(client, active: pd.DataFrame, active_ref: pd.DataFrame) -> pd.DataFrame:
    """US companies delisted since the study start, not already in the active set."""
    study_start = pd.Timestamp(FIRST_QUARTER.fss_start)
    ina = lf.fetch_inactive_us_equities(client)
    n0 = len(ina)
    ina = ina[ina.retire_date >= study_start]
    ina = ina[~ina.trbc_industry.isin(FUND_TRBC)]  # funds without TRBC already dropped

    # Drop companies that are still active under another RIC (same org or same name)
    active_orgs = set(active_ref.org_id.dropna().astype(str))
    # Only names of active companies we actually have a RIC for. Many FSS rows
    # without a RIC are dead companies still in the taxonomy; matching against
    # them wrongly threw away real delistings.
    active_names = (set(active.loc[active.LSEG_RIC.notna(), "Company"].map(norm_name))
                    | set(active_ref.name.map(norm_name)))
    ina = ina[~ina.org_id.astype(str).isin(active_orgs)]
    ina = ina[~ina.name.map(norm_name).isin(active_names)]
    ina["_n"] = ina.name.map(norm_name)
    ina = ina.sort_values("retire_date").drop_duplicates("_n", keep="last")

    # Map to FSS company codes by name where possible (for sentiment)
    with open(CACHE_DIR / "fss_companies.json", encoding="utf-8") as f:
        taxonomy = json.load(f)
    us = [c for c in taxonomy if (c.get("Region") or "").upper() in ("USA", "UNITED STATES", "US")]
    by_name = {}
    for c in us:
        by_name.setdefault(norm_name(c.get("CompanyName")), c)

    rows = []
    for _, r in ina.iterrows():
        fss = by_name.get(r["_n"])
        rows.append({
            "Company": r["name"],
            "CompanyCode": fss["_CompanyCode"] if fss else f"LSEG-{r['Instrument']}",
            "Ticker": r["Instrument"].split(".")[0].split("^")[0],
            "LSEG_RIC": r["Instrument"],
            "Industry": (fss.get("IndustryDescriptor") if fss else None) or r["trbc_industry"],
            "ListingStatus": "inactive",
            "RetireDate": r["retire_date"].date().isoformat(),
        })
    out = pd.DataFrame(rows)
    logger.info(
        f"Inactive universe: {n0} US inactive → {len(out)} delisted since "
        f"{study_start.date()} and not active elsewhere "
        f"({(~out.CompanyCode.str.startswith('LSEG-')).sum()} matched to FSS codes)"
    )
    return out


# ---------------------------------------------------------------------------
# LSEG pulls
# ---------------------------------------------------------------------------

def pull_lseg(universe: pd.DataFrame, creds: dict, session_chunk: int = 400):
    rics = universe.LSEG_RIC.dropna().unique().tolist()
    fin_rics = universe.loc[
        universe.LSEG_RIC.notna() & universe.Industry.fillna("").astype(str).map(is_excluded_sector),
        "LSEG_RIC",
    ].unique().tolist()
    logger.info(f"LSEG: {len(rics)} RICs ({len(fin_rics)} financial-sector)")

    last_q = latest_completed_quarter()
    mcap_start = quarter_range(FIRST_QUARTER, FIRST_QUARTER)[0]
    mcap_start = f"{mcap_start.year - 1}-12-31"  # one extra year for lookback context
    panels, fin_panels, mcaps = [], [], []
    for i in range(0, len(rics), session_chunk):
        chunk = rics[i:i + session_chunk]
        chunk_fin = [r for r in chunk if r in set(fin_rics)]
        logger.info(f"  Session {i // session_chunk + 1}: {len(chunk)} RICs")
        with LSEGClient(app_key=creds["app_key"], username=creds["username"],
                        password=creds["password"], signon_control=FORCE_SIGNON) as client:
            panels.append(lf.fetch_quarterly_panel(
                chunk, client, lf.QUARTERLY_FIELDS + lf.CHECK_FIELDS, n_quarters=N_QUARTERS_PULL))
            if chunk_fin:
                fin_panels.append(lf.fetch_quarterly_panel(
                    chunk_fin, client,
                    lf.FINANCIAL_SECTOR_FIELDS + lf.FINANCIAL_CHECK_FIELDS,
                    n_quarters=N_QUARTERS_PULL))
            mcaps.append(lf.fetch_market_cap_series(
                chunk, client, mcap_start, last_q.end_date.isoformat()))

    panel = pd.concat(panels, ignore_index=True)
    panel["ReportingBasis"] = "quarterly"

    # Fallbacks for companies with no quarterly data since the study start:
    #   semi-annual filers (many foreign issuers) → Frq=FS, then annual-only → Frq=FY
    study_start = pd.Timestamp(FIRST_QUARTER.fss_start)
    for freq, basis, n in (("FS", "semiannual", 17), ("FY", "annual", 9)):
        covered = set(panel.loc[pd.to_datetime(panel.period_end) >= study_start, "Instrument"])
        todo = [r for r in rics if r not in covered]
        if not todo:
            break
        logger.info(f"  {basis} fallback for {len(todo)} RICs without more frequent data")
        extra = []
        for i in range(0, len(todo), session_chunk):
            with LSEGClient(app_key=creds["app_key"], username=creds["username"],
                            password=creds["password"], signon_control=FORCE_SIGNON) as client:
                extra.append(lf.fetch_quarterly_panel(
                    todo[i:i + session_chunk], client,
                    lf.QUARTERLY_FIELDS + lf.CHECK_FIELDS, n_quarters=n, frequency=freq))
        extra = pd.concat(extra, ignore_index=True)
        extra = extra[extra.Instrument.isin(
            set(extra.loc[pd.to_datetime(extra.period_end) >= study_start, "Instrument"]))]
        extra["ReportingBasis"] = basis
        panel = pd.concat([panel[~panel.Instrument.isin(set(extra.Instrument))], extra], ignore_index=True)
        logger.info(f"    recovered {extra.Instrument.nunique()} RICs as {basis}")

    if fin_panels:
        fin = pd.concat(fin_panels, ignore_index=True)
        panel = panel.merge(fin, on=["Instrument", "period_end"], how="left")
    mcap = pd.concat(mcaps, ignore_index=True)
    return panel, mcap


def to_calendar_quarters(panel: pd.DataFrame, mcap: pd.DataFrame) -> pd.DataFrame:
    """Fiscal-quarter rows → one row per (Instrument, calendar quarter), with TTM + market cap."""
    p = panel.copy()
    p["period_end"] = pd.to_datetime(p.period_end)
    # Our own EBIT / EBITDA from approved Standard Financials items
    # (LSEG's TR.EBIT / TR.EBITDA are pulled only as LSEG_EBIT / LSEG_EBITDA checks)
    if "IQ_OPER_INC_RE_Q" in p.columns:
        p["IQ_EBIT_Q"] = p["IQ_OPER_INC_RE_Q"]
        p["IQ_EBITDA_Q"] = p["IQ_OPER_INC_RE_Q"] + p.get("IQ_DA_Q", pd.Series(np.nan, index=p.index)).fillna(0)
    p["Quarter"] = assign_quarter(p.period_end)
    # If two fiscal periods land in one calendar quarter (fiscal-year change), keep the later one
    p = p.sort_values(["Instrument", "period_end"]).drop_duplicates(["Instrument", "Quarter"], keep="last")

    # TTM: sum of 4 consecutive calendar quarters (all 4 must be present)
    p["_qi"] = (p.period_end - pd.Timedelta(days=QUARTER_SHIFT_DAYS)).dt.year * 4 + \
               (p.period_end - pd.Timedelta(days=QUARTER_SHIFT_DAYS)).dt.quarter
    p = p.sort_values(["Instrument", "_qi"]).reset_index(drop=True)
    basis = p.get("ReportingBasis", pd.Series("quarterly", index=p.index)).fillna("quarterly")
    is_q, is_s, is_a = basis.eq("quarterly"), basis.eq("semiannual"), basis.eq("annual")
    same3 = p.Instrument.eq(p.Instrument.shift(3)) & (p._qi - p._qi.shift(3) == 3)
    same1h = p.Instrument.eq(p.Instrument.shift(1)) & (p._qi - p._qi.shift(1) == 2)
    for col in [c for c in FLOW_COLS if c in p.columns]:
        s = p[col]
        name = col[:-2] + "_TTM" if col.endswith("_Q") else col + "_TTM"
        ttm_q = (s + s.shift(1) + s.shift(2) + s.shift(3)).where(same3 & is_q)  # 4 quarters
        ttm_s = (s + s.shift(1)).where(same1h & is_s)                            # 2 halves
        ttm_a = s.where(is_a)                                                    # fiscal year
        p[name] = ttm_q.fillna(ttm_s).fillna(ttm_a)
        p.loc[~is_q, col] = np.nan   # a half-year/annual flow is not a quarterly value

    # Non-quarterly filers: carry the latest report forward until the next one
    # is due (semi-annual: 1 quarter, annual: 3) — it is the newest information
    carry = {"semiannual": 1, "annual": 3}
    carried = []
    for b, kmax in carry.items():
        a = p[basis.eq(b)]
        for k in range(1, kmax + 1):
            c = a.copy()
            c["_qi"] = c._qi + k
            c["ReportingBasis"] = f"{b}_carried"
            carried.append(c)
    if carried:
        carried = pd.concat(carried, ignore_index=True)
        carried["Quarter"] = "Q" + (((carried._qi - 1) % 4) + 1).astype(str) + "_" + ((carried._qi - 1) // 4).astype(str)
        p = pd.concat([p, carried], ignore_index=True)
        # an actual report beats a carried one; a nearer carry beats an older one
        p["_rank"] = p.ReportingBasis.str.endswith("_carried").astype(int)
        p = p.sort_values(["Instrument", "_qi", "_rank", "period_end"], ascending=[True, True, True, False])
        p = p.drop_duplicates(["Instrument", "Quarter"], keep="first").drop(columns=["_rank"])

    # Market cap: last trading day of each calendar quarter
    m = mcap.copy()
    m["date"] = pd.to_datetime(m.date)
    m["Quarter"] = "Q" + m.date.dt.quarter.astype(str) + "_" + m.date.dt.year.astype(str)
    qend = m.date.dt.to_period("Q").dt.end_time.dt.normalize()
    m = m[(qend - m.date).dt.days <= MCAP_MAX_DAYS_BEFORE_QEND]
    m = m.sort_values("date").drop_duplicates(["Instrument", "Quarter"], keep="last")
    m = m.rename(columns={"market_cap": "SP_MARKETCAP_Q", "date": "MarketCapDate"})

    out = p.drop(columns=["_qi"]).merge(
        m[["Instrument", "Quarter", "SP_MARKETCAP_Q", "MarketCapDate"]],
        on=["Instrument", "Quarter"], how="outer")
    out = out.rename(columns={"period_end": "PeriodEnd"})
    return out


# ---------------------------------------------------------------------------
# Sentiment (FSS)
# ---------------------------------------------------------------------------

def load_existing_fss(source_dir: Path, quarter: Quarter) -> pd.DataFrame:
    f = source_dir / f"{quarter.label}.csv"
    if not f.exists():
        return pd.DataFrame(columns=["CompanyCode"] + FSS_COLS)
    df = pd.read_csv(f, usecols=lambda c: c in ["CompanyCode"] + FSS_COLS)
    return df.dropna(subset=["CompanyCode"]).drop_duplicates("CompanyCode")


def fill_empty_fss(out_dir: Path, quarters) -> None:
    """--fss-only: fill sentiment for rows with no FSS values in existing quarter files (no LSEG calls)."""
    for q in quarters:
        f = out_dir / f"{q.label}.csv"
        if not f.exists():
            logger.warning(f"  {q.label}: no file, skipped")
            continue
        df = pd.read_csv(f)
        empty = df[FSS_COLS].isna().all(axis=1) & ~df.CompanyCode.astype(str).str.startswith("LSEG-")
        codes = sorted(df.loc[empty, "CompanyCode"].dropna().astype(str).unique())
        logger.info(f"  {q.label}: pulling FSS for {len(codes)} companies with no saved sentiment")
        got = pull_fss(codes, q).drop_duplicates("CompanyCode").set_index("CompanyCode")
        idx = df.index[empty & df.CompanyCode.astype(str).isin(got.index.astype(str))]
        got.index = got.index.astype(str)
        for c in FSS_COLS:
            if c in got.columns:
                df.loc[idx, c] = df.loc[idx, "CompanyCode"].astype(str).map(got[c]).values
        df.to_csv(f, index=False)
        logger.info(f"[DONE] {q.label}: {df.FSS_Score_Avg.notna().sum()} with FSS")


def pull_fss(codes: list[str], quarter: Quarter) -> pd.DataFrame:
    from historical import _extract_fss_quarter
    if not codes:
        return pd.DataFrame(columns=["CompanyCode"] + FSS_COLS)
    agg = asyncio.run(_extract_fss_quarter(codes, quarter))
    if agg.empty:
        return pd.DataFrame(columns=["CompanyCode"] + FSS_COLS)
    return agg.rename(columns={"_company_code": "CompanyCode"})


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def parse_args(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--recent", type=int, default=None, help="Only (re)write the latest N quarters")
    p.add_argument("--fss-only", action="store_true",
                   help="Only fill empty sentiment in existing files (with --recent N); no LSEG calls")
    p.add_argument("--limit", type=int, default=None, help="Limit active universe (testing)")
    p.add_argument("--no-inactive", action="store_true", help="Skip delisted companies (testing only)")
    p.add_argument("--skip-fss-pull", action="store_true", help="Reuse existing FSS only; never call FSS API")
    p.add_argument("--fss-source", type=Path, default=None,
                   help="Directory of previous quarter files to reuse FSS from (default: backup of output dir)")
    p.add_argument("--output-dir", type=Path, default=HISTORICAL_OUTPUT_DIR)
    p.add_argument("--verbose", action="store_true")
    return p.parse_args(argv)


def main(argv=None):
    global N_QUARTERS_PULL
    args = parse_args(argv)
    if args.recent:
        # enough history for the TTM sums of the quarters being rewritten
        N_QUARTERS_PULL = min(N_QUARTERS_PULL, args.recent + 5)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s [%(levelname)s] %(message)s", datefmt="%H:%M:%S")
    load_env()
    creds = get_lseg_credentials()

    quarters = quarter_range(FIRST_QUARTER, latest_completed_quarter())
    write_quarters = quarters[-args.recent:] if args.recent else quarters
    out_dir: Path = args.output_dir
    out_dir.mkdir(parents=True, exist_ok=True)

    # Back up current files once per day before overwriting (never deleted)
    fss_source = args.fss_source
    existing = sorted(out_dir.glob("Q*_*.csv"))
    if existing:
        backup = out_dir.parent / f"historical_backup_{date.today().isoformat()}"
        if not backup.exists():
            backup.mkdir(parents=True)
            for f in existing:
                shutil.copy2(f, backup / f.name)
            logger.info(f"Backed up {len(existing)} existing files → {backup}")
        fss_source = fss_source or backup
    fss_source = fss_source or out_dir

    if args.fss_only:
        fill_empty_fss(out_dir, write_quarters)
        return

    # 1. Universe
    active = load_active_universe(args.limit)
    with LSEGClient(app_key=creds["app_key"], username=creds["username"], password=creds["password"], signon_control=FORCE_SIGNON) as client:
        active_ref = lf.fetch_reference(active.LSEG_RIC.dropna().tolist(), client)
        inactive = (pd.DataFrame(columns=active.columns) if args.no_inactive
                    else load_inactive_universe(client, active, active_ref))
    # A delisted RIC that maps to an FSS code with no RIC replaces that empty row
    if len(inactive):
        taken = set(inactive.CompanyCode)
        active = active[~(active.LSEG_RIC.isna() & active.CompanyCode.isin(taken))]
    universe = pd.concat([active, inactive], ignore_index=True)
    logger.info(f"Universe: {len(active)} active rows ({active.LSEG_RIC.notna().sum()} with RIC), "
                f"{len(inactive)} delisted")

    # 2. LSEG
    panel, mcap = pull_lseg(universe, creds)
    cq = to_calendar_quarters(panel, mcap)
    logger.info(f"Calendar-quarter panel: {len(cq)} rows, {cq.Instrument.nunique()} RICs")

    # 3. Write one file per calendar quarter
    for q in write_quarters:
        rows = universe.copy()
        # Delisted companies only appear while they were listed
        retired = pd.to_datetime(rows.RetireDate, errors="coerce")
        rows = rows[retired.isna() | (retired >= pd.Timestamp(q.fss_start))]

        fin = cq[cq.Quarter == q.label].drop(columns=["Quarter"])
        df = rows.merge(fin, left_on="LSEG_RIC", right_on="Instrument", how="left").drop(columns=["Instrument"])

        fss = load_existing_fss(fss_source, q)
        if q in quarters[-FSS_RETRY_QUARTERS:]:
            fss = fss.dropna(subset=[c for c in FSS_COLS if c in fss.columns], how="all")
        missing = sorted(set(df.CompanyCode) - set(fss.CompanyCode))
        missing = [c for c in missing if not str(c).startswith("LSEG-")]
        if missing and not args.skip_fss_pull:
            logger.info(f"  {q.label}: pulling FSS for {len(missing)} companies not in existing files")
            fss = pd.concat([fss, pull_fss(missing, q)], ignore_index=True)
        df = df.merge(fss.drop_duplicates("CompanyCode"), on="CompanyCode", how="left")

        id_cols = ["Company", "CompanyCode", "Ticker", "LSEG_RIC", "Industry",
                   "ListingStatus", "RetireDate", "PeriodEnd", "MarketCapDate"]
        cols = id_cols + FSS_COLS + sorted(c for c in df.columns if c not in id_cols + FSS_COLS)
        df = df[[c for c in cols if c in df.columns]]
        df.to_csv(out_dir / f"{q.label}.csv", index=False)
        logger.info(f"[DONE] {q.label}: {len(df)} rows, {df.IQ_TOTAL_ASSETS_Q.notna().sum()} with financials, "
                    f"{df.SP_MARKETCAP_Q.notna().sum()} with market cap, {df.FSS_Score_Avg.notna().sum()} with FSS")

    # Panel-level provenance for audits
    meta = {
        "built_at": datetime.now().isoformat(timespec="seconds"),
        "quarters": [q.label for q in write_quarters],
        "n_active_rics": int(active.LSEG_RIC.notna().sum()),
        "n_inactive": int(len(inactive)),
        "quarter_rule": f"calendar quarter of (period_end - {QUARTER_SHIFT_DAYS} days)",
        "market_cap_rule": "last trading day of calendar quarter",
    }
    (out_dir / "_panel_meta.json").write_text(json.dumps(meta, indent=2))


if __name__ == "__main__":
    main()
