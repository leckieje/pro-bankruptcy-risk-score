"""
lseg_financials.py — Shared module for LSEG financial data pipeline.

Public API
----------
match_companies(companies, client, ...)
    Resolve a list of FSS companies to LSEG RICs.

fetch_sp_equivalent(rics, client, ...)
    Fetch SP-equivalent financial data for the given RICs, returned with
    SP-style column names (IQ_TOTAL_REV_Q, SP_MARKETCAP_Current, etc.).

detect_display_names(client, probe_ric, ...)
    Probe LSEG field display names once per session. Pass the result as
    _detected= to fetch_sp_equivalent() to avoid re-probing on repeat calls.

Example usage
-------------
    from lseg_client import LSEGClient
    from lseg_financials import match_companies, fetch_sp_equivalent

    companies = [
        {"CompanyName-fss": "Apple Inc.", "Ticker": "AAPL", "CompanyCode-fss": "AAPL01"},
    ]

    with LSEGClient() as client:
        matched = match_companies(companies, client)
        rics = matched.loc[matched["verified"], "lseg_ric"].tolist()
        data = fetch_sp_equivalent(rics, client)
"""

import logging
import time
from typing import Dict, List, Optional, Tuple

import pandas as pd

try:
    from lseg_client import LSEGClient, LSEGDataError
except ImportError:
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).parent.parent / "lseg-api"))
    from lseg_client import LSEGClient, LSEGDataError

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Field definitions
# Tuple format: (TR_field_code, None, SP_column_prefix)
# Middle element is always None — display names are detected at runtime.
# ---------------------------------------------------------------------------

FUNDAMENTAL_FIELDS: List[Tuple[str, None, str]] = [
    ("TR.Revenue",              None, "IQ_TOTAL_REV"),
    ("TR.TotalAssetsReported",  None, "IQ_TOTAL_ASSETS"),
    ("TR.TotalLiabilities",     None, "IQ_TOTAL_LIAB"),
    ("TR.TotalEquity",          None, "IQ_TOTAL_EQUITY"),
    ("TR.TotalDebt",            None, "IQ_TOTAL_DEBT"),
    ("TR.EBIT",                 None, "IQ_EBIT"),
    ("TR.EBITDA",               None, "IQ_EBITDA"),
    ("TR.InterestExpense",      None, "IQ_INT_EXP"),
    ("TR.GrossProfit",          None, "IQ_GP"),
    ("TR.NetIncome",            None, "IQ_NET_INC_PARENT"),
    ("TR.OperatingIncome",      None, "IQ_OPER_INC_RE"),
    ("TR.CashAndSTInvestments", None, "IQ_CASH_EQUIV"),
    ("TR.CurrentRatio",         None, "IQ_CURRENT_RATIO"),
    ("TR.QuickRatio",           None, "IQ_QUICK_RATIO"),
    ("TR.WorkingCapital",       None, "IQ_WORKING_CAP"),
    ("TR.RetainedEarnings",     None, "IQ_RETAINED_EARNINGS"),
    ("TR.TotalCurrentAssets",   None, "SP_CURRENT_ASSETS"),
    ("TR.TotalCurrLiabilities", None, "IQ_TOTAL_CL"),
    ("TR.TotalReceivablesNet",  None, "IQ_TOTAL_RECEIV"),
    ("TR.AccountsReceivable",   None, "IQ_AR_RE"),
    ("TR.CompanyNumEmploy",     None, "IQ_TOTAL_EMPLOYEES"),
    ("TR.EBITDAInterestCoverage", None, "IQ_INT_COVERAGE"),
    ("TR.F.NetCashFlowOp",  None, "IQ_NET_CASHFLOW_OP"),
]

SNAPSHOT_FIELDS: List[Tuple[str, None, str]] = [
    ("TR.CompanyMarketCap", None, "SP_MARKETCAP_Current"),
    ("TR.PriceOpen",        None, "SP_PRICE_OPEN_Current"),
    ("TR.PriceHigh",        None, "SP_PRICE_HIGH_Current"),
    ("TR.PriceLow",         None, "SP_PRICE_LOW_Current"),
]

# Ratio fields — no _Q / _Y suffix (dimensionless, not period-specific)
_NO_PERIOD_SUFFIX: frozenset = frozenset({"IQ_CURRENT_RATIO", "IQ_QUICK_RATIO", "IQ_INT_COVERAGE"})

# Default probe fallbacks for detect_display_names — large-cap, data-rich RICs
_DEFAULT_FALLBACK_RICS: List[str] = ["AAPL.O", "MSFT.O", "JPM.N", "JNJ.N"]

API_DELAY: float = 1.0
BATCH_SIZE: int = 30

OTC_EXCHANGES: frozenset = frozenset({"OTCEM", "OTCPK", "OTCQB", "OTCQX", "CNSX", "PSE"})

EXCHANGE_SUFFIX_MAP: Dict[str, List[str]] = {
    "NYSE":     [".N"],
    "NYSEAM":   [".A"],
    "NASDAQGS": [".O", ".OQ"],
    "NASDAQGM": [".O", ".OQ"],
    "NASDAQCM": [".O", ".OQ"],
}

_US_EXCHANGE_SUFFIXES: frozenset = frozenset(
    {".O", ".N", ".A", ".OQ", ".K", ".P", ".PK", ".NB", ".NS"}
)

_TICKER_SUFFIX_ORDER: List[str] = [".O", ".K", ".N", ".A", ".OQ", ".PK", ".NB"]


# ---------------------------------------------------------------------------
# RIC validation helpers (public — useful to callers)
# ---------------------------------------------------------------------------

def is_us_ric(ric: str) -> bool:
    """Return True if ric ends with a known US exchange suffix."""
    if not ric:
        return False
    return any(ric.endswith(s) for s in _US_EXCHANGE_SUFFIXES)


def is_valid_equity_ric(ric: str) -> bool:
    """Return True if ric is a valid equity/ETF RIC (not a chain, option, or future)."""
    if not ric:
        return False
    if ric.startswith(("0#", "Z#", ".")):
        return False
    if "*" in ric:
        return False
    return True


# ---------------------------------------------------------------------------
# Name matching helper
# ---------------------------------------------------------------------------

def _token_overlap_ratio(name_a: str, name_b: str) -> float:
    """Token overlap ratio between two company names, ignoring legal suffixes."""
    stop = {"inc", "inc.", "corp", "corp.", "co", "co.", "ltd", "ltd.", "llc",
            "plc", "the", "of", "and", "&", "group", "holdings",
            "international", "intl", "company"}

    def tokenize(n: str):
        return set(n.lower().replace(",", "").replace(".", "").split()) - stop

    ta, tb = tokenize(name_a), tokenize(name_b)
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / min(len(ta), len(tb))


# ---------------------------------------------------------------------------
# Matching internals
# ---------------------------------------------------------------------------

def _batch_convert_tickers(
    client: LSEGClient,
    tickers: List[str],
    batch_size: int = 50,
    api_delay: float = 0.5,
) -> Dict[str, str]:
    """Symbology API: batch ticker → RIC. Returns {ticker: ric}."""
    from lseg_client import LSEGDataError
    results: Dict[str, str] = {}
    for i in range(0, len(tickers), batch_size):
        batch = tickers[i:i + batch_size]
        try:
            df = client.convert_symbols(batch, from_type="TickerSymbol", to_types=["RIC"])
            if df is not None and not df.empty:
                for _, row in df.iterrows():
                    symbol = row.get("symbol") or row.get("Symbol") or row.iloc[0]
                    ric = None
                    for col in df.columns:
                        if "ric" in col.lower():
                            val = row[col]
                            try:
                                if val is not None and pd.notna(val) and is_valid_equity_ric(str(val)):
                                    ric = str(val)
                            except (TypeError, ValueError):
                                pass
                            break
                    if ric:
                        results[str(symbol)] = ric
        except LSEGDataError as e:
            logger.warning(f"batch_convert_tickers batch {i//batch_size + 1} failed: {e}")
        time.sleep(api_delay)
    logger.info(f"Ticker conversion resolved {len(results)}/{len(tickers)} tickers")
    return results


def _batch_try_ticker_as_ric(
    client: LSEGClient,
    tickers: List[str],
    batch_size: int = 30,
    api_delay: float = 0.5,
) -> Dict[str, Tuple[str, str]]:
    """
    Direct probe of ticker+suffix combos. Returns {ticker: (ric, lseg_name)}.
    Suffix priority order is preserved: first match per ticker wins.
    """
    from lseg_client import LSEGDataError
    results: Dict[str, Tuple[str, str]] = {}
    for i in range(0, len(tickers), batch_size):
        batch_tickers = tickers[i:i + batch_size]
        candidates = []
        ticker_for_candidate: Dict[str, str] = {}
        for ticker in batch_tickers:
            for suffix in _TICKER_SUFFIX_ORDER:
                ric = f"{ticker}{suffix}"
                candidates.append(ric)
                ticker_for_candidate[ric] = ticker
        try:
            df = client.get_data(candidates, fields=["TR.CommonName"])
            if df is not None and not df.empty:
                name_col = [c for c in df.columns if c != "Instrument"][0]
                for _, row in df.iterrows():
                    instrument = str(row.get("Instrument", ""))
                    val = row[name_col]
                    try:
                        if instrument and val is not None and pd.notna(val) and str(val).strip():
                            ticker = ticker_for_candidate.get(instrument)
                            if ticker and ticker not in results:
                                results[ticker] = (instrument, str(val).strip())
                    except (TypeError, ValueError):
                        pass
        except LSEGDataError as e:
            logger.warning(f"batch_try_ticker_as_ric batch {i//batch_size + 1} failed: {e}")
        time.sleep(api_delay)
    logger.info(f"Ticker-as-RIC resolved {len(results)}/{len(tickers)} tickers")
    return results


def _verify_match(
    client: LSEGClient,
    ric: str,
    fss_name: str,
) -> Tuple[str, float]:
    """Fetch TR.CommonName for ric and compute confidence against fss_name."""
    from lseg_client import LSEGDataError
    try:
        df = client.get_data(ric, fields=["TR.CommonName"])
        if df is not None and not df.empty:
            for col in df.columns:
                if col != "Instrument":
                    val = df[col].iloc[0]
                    try:
                        if val is not None and pd.notna(val) and str(val).strip():
                            lseg_name = str(val).strip()
                            return lseg_name, _token_overlap_ratio(fss_name, lseg_name)
                    except (TypeError, ValueError):
                        pass
    except LSEGDataError:
        pass
    return "", 0.0


def _search_by_name(
    client: LSEGClient,
    name: str,
) -> Optional[Tuple[str, str]]:
    """find_company fallback. Returns (ric, lseg_name) or None."""
    from lseg_client import LSEGDataError
    try:
        df = client.find_company(name, top=5)
        if df is not None and not df.empty:
            for _, row in df.iterrows():
                ric = row.get("RIC")
                lseg_name = row.get("DTSubjectName", "")
                if ric and pd.notna(ric) and is_valid_equity_ric(str(ric)) and is_us_ric(str(ric)):
                    return str(ric), str(lseg_name)
            for _, row in df.iterrows():
                ric = row.get("RIC")
                lseg_name = row.get("DTSubjectName", "")
                if ric and pd.notna(ric) and is_valid_equity_ric(str(ric)):
                    return str(ric), str(lseg_name)
    except LSEGDataError:
        pass
    return None


# ---------------------------------------------------------------------------
# Public: match_companies
# ---------------------------------------------------------------------------

def match_companies(
    companies: List[Dict],
    client: LSEGClient,
    *,
    confidence_threshold: float = 0.70,
    batch_size_symbols: int = 50,
    batch_size_ric: int = 30,
    api_delay: float = 0.5,
) -> pd.DataFrame:
    """
    Resolve a list of FSS companies to LSEG RICs.

    Parameters
    ----------
    companies : list of dict
        Each dict must contain: 'CompanyName-fss', 'Ticker', 'CompanyCode-fss'.
    client : LSEGClient
        An already-opened LSEGClient session.
    confidence_threshold : float
        Minimum token-overlap to mark a match as verified. Default 0.70.
    batch_size_symbols : int
        Batch size for symbology API. Default 50.
    batch_size_ric : int
        Batch size for ticker-as-RIC probing. Default 30.
    api_delay : float
        Seconds between API calls. Default 0.5.

    Returns
    -------
    pd.DataFrame
        One row per input company. Columns:
        fss_id, ticker, lseg_ric, lseg_name, match_method, confidence, verified.

    Notes
    -----
    No caching — the caller is responsible for checkpointing and only
    passing uncached entries.
    """
    unique_tickers = list({c["Ticker"] for c in companies if c.get("Ticker")})

    # Pass 1: symbology API
    ticker_to_ric = _batch_convert_tickers(
        client, unique_tickers, batch_size=batch_size_symbols, api_delay=api_delay
    )

    # Pass 1.5: direct ticker-as-RIC probe for unresolved tickers
    unresolved = [t for t in unique_tickers if t not in ticker_to_ric]
    ticker_as_ric = _batch_try_ticker_as_ric(
        client, unresolved, batch_size=batch_size_ric, api_delay=api_delay
    )

    rows = []
    for comp in companies:
        ticker = comp.get("Ticker", "")
        fss_name = comp.get("CompanyName-fss", "")
        fss_id = comp.get("CompanyCode-fss", "")

        ric = ticker_to_ric.get(ticker)
        lseg_name = ""
        match_method = ""

        if ric:
            match_method = "ticker_conversion"
        elif ticker in ticker_as_ric:
            ric, lseg_name = ticker_as_ric[ticker]
            match_method = "ticker_as_ric"
        else:
            result = _search_by_name(client, fss_name)
            time.sleep(api_delay)
            if result:
                ric, lseg_name = result
                match_method = "name_search"

        confidence = 0.0
        verified = False

        if ric:
            if not lseg_name:
                lseg_name, confidence = _verify_match(client, ric, fss_name)
                time.sleep(api_delay)
            else:
                confidence = _token_overlap_ratio(fss_name, lseg_name)
                if match_method == "ticker_as_ric" and confidence == 0.0:
                    confidence = 0.5

            verified = confidence >= confidence_threshold and is_us_ric(ric)

        rows.append({
            "fss_id":       fss_id,
            "ticker":       ticker,
            "lseg_ric":     ric or "",
            "lseg_name":    lseg_name,
            "match_method": match_method or "none",
            "confidence":   round(confidence, 3),
            "verified":     verified,
        })

    return pd.DataFrame(rows)


# ---------------------------------------------------------------------------
# Display-name detection (public — call once per session and pass _detected)
# ---------------------------------------------------------------------------

def detect_display_names(
    client: LSEGClient,
    probe_ric: str,
    fundamental_fields: Optional[List[Tuple]] = None,
    snapshot_fields: Optional[List[Tuple]] = None,
    fallback_rics: Optional[List[str]] = None,
) -> Dict[str, str]:
    """
    Probe LSEG one field at a time to get the actual display name each TR
    field code returns. Must be done one-at-a-time — LSEG silently drops
    fields with no data in a batch, making index-based mapping unreliable.

    Parameters
    ----------
    client : LSEGClient
    probe_ric : str
        Primary RIC for probing. Use a large-cap with full financials.
    fundamental_fields : list of (tr_code, None, sp_prefix), optional
        Defaults to FUNDAMENTAL_FIELDS.
    snapshot_fields : list of (tr_code, None, sp_prefix), optional
        Defaults to SNAPSHOT_FIELDS.
    fallback_rics : list of str, optional
        Tried in order if probe_ric returns null for a field.

    Returns
    -------
    dict
        {TR_field_code: display_name_string}
    """
    from lseg_client import LSEGDataError

    fund_fields = fundamental_fields if fundamental_fields is not None else FUNDAMENTAL_FIELDS
    snap_fields = snapshot_fields if snapshot_fields is not None else SNAPSHOT_FIELDS
    fallbacks = fallback_rics if fallback_rics is not None else _DEFAULT_FALLBACK_RICS

    logger.info(f"Detecting LSEG display names via {probe_ric} ...")
    detected: Dict[str, str] = {}

    # Snapshot fields (no period params)
    for tr_field, _, _ in snap_fields:
        try:
            df = client.get_data(universe=[probe_ric], fields=[tr_field])
            if df is not None and not df.empty:
                cols = [c for c in df.columns if c != "Instrument"]
                if cols:
                    detected[tr_field] = cols[0]
                    logger.debug(f"  {tr_field} → '{cols[0]}'")
        except LSEGDataError as e:
            logger.warning(f"  {tr_field} probe failed: {e}")

    # Fundamental fields — try probe_ric first, fall back to others
    period_params = {"SDate": "0FQ", "EDate": "0FQ", "FRQ": "FQ", "Scale": "6"}
    for tr_field, _, _ in fund_fields:
        detected_for_field = False
        for ric in [probe_ric] + fallbacks:
            try:
                df = client.get_data(
                    universe=[ric], fields=[tr_field], parameters=period_params
                )
                if df is not None and not df.empty:
                    cols = [c for c in df.columns if c != "Instrument"]
                    if cols:
                        val = df[cols[0]].iloc[0]
                        try:
                            has_data = val is not None and pd.notna(val)
                        except (TypeError, ValueError):
                            has_data = False
                        if has_data:
                            detected[tr_field] = cols[0]
                            logger.debug(f"  {tr_field} → '{cols[0]}' (via {ric})")
                            detected_for_field = True
                            break
                        elif tr_field not in detected:
                            detected[tr_field] = cols[0]
            except LSEGDataError as e:
                logger.warning(f"  {tr_field} probe failed for {ric}: {e}")
        if not detected_for_field and tr_field not in detected:
            logger.warning(f"  {tr_field}: could not detect display name")

    logger.info(f"Detected display names for {len(detected)}/{len(fund_fields) + len(snap_fields)} fields")
    return detected


# ---------------------------------------------------------------------------
# Fetch internals
# ---------------------------------------------------------------------------

def _build_rename_map(
    detected: Dict[str, str],
    suffix: str,
    fundamental_fields: Optional[List[Tuple]] = None,
    snapshot_fields: Optional[List[Tuple]] = None,
) -> Dict[str, str]:
    """
    Build {display_name: sp_style_column_name}.

    Fundamental fields get _{suffix} appended, except ratio fields in
    _NO_PERIOD_SUFFIX which are dimensionless and keep the bare SP prefix.
    Snapshot fields keep their full SP name (already contains '_Current').
    """
    fund_fields = fundamental_fields if fundamental_fields is not None else FUNDAMENTAL_FIELDS
    snap_fields = snapshot_fields if snapshot_fields is not None else SNAPSHOT_FIELDS

    rename: Dict[str, str] = {}
    for tr_field, _, sp_prefix in fund_fields:
        display = detected.get(tr_field)
        if display:
            if sp_prefix in _NO_PERIOD_SUFFIX:
                rename[display] = sp_prefix
            else:
                rename[display] = f"{sp_prefix}_{suffix}"
    for tr_field, _, sp_prefix in snap_fields:
        display = detected.get(tr_field)
        if display:
            rename[display] = sp_prefix  # already ends with _Current

    return rename


def _fetch_lseg_raw(
    client: LSEGClient,
    rics: List[str],
    fund_fields: List[str],
    snap_fields: List[str],
    period: str = "0FQ",
    batch_size: int = 30,
    api_delay: float = 1.0,
) -> pd.DataFrame:
    """
    Fetch snapshot + single-period fundamentals in batches.
    Returns a DataFrame with LSEG display-name columns (not yet renamed).
    """
    from lseg_client import LSEGDataError

    frq = "FY" if period.endswith("FY") else "FQ"
    period_params = {"SDate": period, "EDate": period, "FRQ": frq, "Scale": "6"}

    snap_dfs: List[pd.DataFrame] = []
    fund_dfs: List[pd.DataFrame] = []

    for i in range(0, len(rics), batch_size):
        batch = rics[i:i + batch_size]

        try:
            df = client.get_data(universe=batch, fields=snap_fields)
            if df is not None and not df.empty:
                snap_dfs.append(df)
        except LSEGDataError as e:
            logger.warning(f"Snapshot batch {i//batch_size + 1} failed: {e}")
        time.sleep(api_delay)

        try:
            df = client.get_data(
                universe=batch, fields=fund_fields, parameters=period_params
            )
            if df is not None and not df.empty:
                fund_dfs.append(df)
        except LSEGDataError as e:
            logger.warning(f"Fundamentals batch {i//batch_size + 1} failed: {e}")
        time.sleep(api_delay)

    snap_df = pd.concat(snap_dfs, ignore_index=True) if snap_dfs else pd.DataFrame({"Instrument": rics})

    if fund_dfs:
        fund_df = pd.concat(fund_dfs, ignore_index=True)
        if "Instrument" in fund_df.columns:
            fund_df = fund_df.groupby("Instrument", as_index=False).first()
    else:
        fund_df = pd.DataFrame({"Instrument": rics})

    if "Instrument" in snap_df.columns and "Instrument" in fund_df.columns:
        return snap_df.merge(fund_df, on="Instrument", how="outer")
    return snap_df


# ---------------------------------------------------------------------------
# Public: fetch_sp_equivalent
# ---------------------------------------------------------------------------

def fetch_sp_equivalent(
    rics: List[str],
    client: LSEGClient,
    *,
    period: str = "0FQ",
    batch_size: int = 30,
    api_delay: float = 1.0,
    probe_ric: Optional[str] = None,
    _detected: Optional[Dict[str, str]] = None,
) -> pd.DataFrame:
    """
    Fetch SP-equivalent financial data for the given RICs.

    Parameters
    ----------
    rics : list of str
    client : LSEGClient
        An already-opened LSEGClient session.
    period : str
        LSEG period string: '0FQ' (most recent quarter), '0FY' (annual).
    batch_size : int
        RICs per API call. Default 30.
    api_delay : float
        Seconds between batches. Default 1.0.
    probe_ric : str, optional
        RIC used for display-name detection. Defaults to first RIC in list.
    _detected : dict, optional
        Pre-computed {TR_field: display_name} from detect_display_names().
        Pass this to reuse across multiple calls in the same session:

            detected = detect_display_names(client, 'AAPL.O')
            df1 = fetch_sp_equivalent(rics1, client, _detected=detected)
            df2 = fetch_sp_equivalent(rics2, client, _detected=detected)

    Returns
    -------
    pd.DataFrame
        One row per RIC. Column 'Instrument' holds the RIC. All other columns
        use SP-style names: IQ_TOTAL_REV_Q, SP_CURRENT_ASSETS_Q,
        IQ_CURRENT_RATIO (no suffix), SP_MARKETCAP_Current, etc.
    """
    if not rics:
        return pd.DataFrame()

    # Detect display names if not supplied
    if _detected is None:
        _probe = probe_ric or rics[0]
        _detected = detect_display_names(client, _probe)

    suffix = "Y" if period.endswith("FY") else "Q"
    rename_map = _build_rename_map(_detected, suffix)

    fund_fields = [f[0] for f in FUNDAMENTAL_FIELDS]
    snap_fields = [f[0] for f in SNAPSHOT_FIELDS]

    raw_df = _fetch_lseg_raw(
        client, rics, fund_fields, snap_fields,
        period=period, batch_size=batch_size, api_delay=api_delay,
    )

    return raw_df.rename(columns=rename_map)


# ===========================================================================
# Quarterly time-series pulls (added 2026-12-07)
#
# Why: the period strings used by fetch_sp_equivalent ("FQ32025", "0FQ",
# "-1FQ") are not honoured by LSEG for these fields — they return the latest
# *fiscal-year* value. The request below returns true fiscal-quarter values,
# each paired with its own period-end date so rows can be placed in the right
# calendar quarter.
#
# Only approved "Standard Financials" raw items are used for calculations.
# Fields prefixed LSEG_ are LSEG-computed ratios kept for sanity checks only —
# never used in the model and never published.
# ===========================================================================

# (TR field code, output column)
QUARTERLY_FIELDS: List[Tuple[str, str]] = [
    ("TR.Revenue",               "IQ_TOTAL_REV_Q"),
    ("TR.TotalAssetsReported",   "IQ_TOTAL_ASSETS_Q"),
    ("TR.TotalLiabilities",      "IQ_TOTAL_LIAB_Q"),
    ("TR.TotalEquity",           "IQ_TOTAL_EQUITY_Q"),
    ("TR.TotalDebt",             "IQ_TOTAL_DEBT_Q"),
    # EBIT / EBITDA are OUR calcs (build_quarterly_panel.py):
    #   EBIT = Operating Income (COA SOPI); EBITDA = Operating Income + D&A
    ("TR.F.DeprDeplAmortTot",    "IQ_DA_Q"),
    ("TR.InterestExpense",       "IQ_INT_EXP_Q"),
    ("TR.GrossProfit",           "IQ_GP_Q"),
    ("TR.NetIncome",             "IQ_NET_INC_PARENT_Q"),
    ("TR.OperatingIncome",       "IQ_OPER_INC_RE_Q"),
    ("TR.CashAndSTInvestments",  "IQ_CASH_EQUIV_Q"),
    ("TR.RetainedEarnings",      "IQ_RETAINED_EARNINGS_Q"),
    ("TR.TotalCurrentAssets",    "SP_CURRENT_ASSETS_Q"),
    ("TR.TotalCurrLiabilities",  "IQ_TOTAL_CL_Q"),
    ("TR.TotalReceivablesNet",   "IQ_TOTAL_RECEIV_Q"),
    ("TR.AccountsReceivable",    "IQ_AR_RE_Q"),
    ("TR.F.InvntTot",            "IQ_INVENTORY_Q"),
    ("TR.F.NetCashFlowOp",       "IQ_NET_CASHFLOW_OP_Q"),
    ("TR.GoodwillNet",           "IQ_GOODWILL_Q"),
    ("TR.IntangiblesNet",        "IQ_INTANGIBLES_Q"),
]

# Banks / insurers / REITs only (approved raw items)
FINANCIAL_SECTOR_FIELDS: List[Tuple[str, str]] = [
    ("TR.F.LoansGrossTot",                       "FIN_GROSS_LOANS"),
    ("TR.LoanLossProvision",                     "FIN_LOAN_LOSS_PROV"),
    ("TR.LoanLossAllowances",                    "FIN_LOAN_LOSS_ALLOW"),
    # "Loans - Non-Performing & Impaired" = COA VRUQ Non-Performing Loans (approved).
    # Mapping confirmed 2026-12-08 (non-accrual, restructured and 90+ days past due).
    # LSEG's derived NPL % equals this / gross loans in 99% of bank-quarters.
    ("TR.F.LoansNonPerfImpair",                  "FIN_NPL"),
    ("TR.NetInterestIncome",                     "FIN_NET_INT_INCOME"),
    ("TR.F.DeposTot",                            "FIN_DEPOSITS"),
    ("TR.F.NetPremEarned",                       "FIN_NET_PREM_EARNED"),
    ("TR.LossesBenefitsAndAdjustmentsTotal",     "FIN_LOSSES_BENEFITS"),
    ("TR.UnderwritingAndCommissions",            "FIN_UW_COMMISSIONS"),
    ("TR.AmortizationOfPolicyAcquisitionCosts",  "FIN_AMORT_PAC"),
]

# LSEG-computed ratios — sanity checks only (not approved for redistribution)
CHECK_FIELDS: List[Tuple[str, str]] = [
    ("TR.CurrentRatio",              "LSEG_CURRENT_RATIO"),
    ("TR.QuickRatio",                "LSEG_QUICK_RATIO"),
    ("TR.WorkingCapital",            "LSEG_WORKING_CAP"),
    ("TR.EBITDAInterestCoverage",    "LSEG_INT_COVERAGE"),
    ("TR.EBIT",                      "LSEG_EBIT"),
    ("TR.EBITDA",                    "LSEG_EBITDA"),
]
FINANCIAL_CHECK_FIELDS: List[Tuple[str, str]] = [
    ("TR.F.LoanNonPerfImpairPctLoanGrossTot", "LSEG_NPL_PCT"),
]

_RETRY_MARKERS = ("too many requests", "timed out", "timeout", "429", "503", "502")

# Identifiers skipped because LSEG could not resolve ANY identifier in their batch (see _get_data_with_retry).
# A handful of dead RICs is normal; more than this means LSEG is failing, not the identifiers, so stop the run.
MAX_SKIPPED_IDENTIFIERS = 10
_SKIPPED_IDENTIFIERS: set = set()


def _get_data_with_retry(client, universe, fields, parameters, retries=4, base_delay=5.0):
    """client.get_data with exponential backoff on rate-limit / timeout errors."""
    for attempt in range(retries + 1):
        try:
            return client.get_data(
                universe=universe, fields=fields,
                parameters=parameters, header_type="name",
            )
        except LSEGDataError as e:
            msg = str(e).lower()
            if attempt < retries and any(m in msg for m in _RETRY_MARKERS):
                wait = base_delay * (2 ** attempt)
                logger.warning(f"LSEG retry {attempt + 1}/{retries} in {wait:.0f}s: {str(e)[:120]}")
                time.sleep(wait)
                continue
            # A batch whose identifiers are ALL unresolvable (e.g. a lone delisted RIC left over in the
            # last batch) is skipped, not fatal. Callers treat an empty frame as "no data for this batch".
            if "unable to resolve all requested identifiers" in msg and isinstance(universe, list):
                _SKIPPED_IDENTIFIERS.update(universe)   # a set: later passes over the same RICs do not count twice
                if len(_SKIPPED_IDENTIFIERS) > MAX_SKIPPED_IDENTIFIERS:
                    raise LSEGDataError(
                        f"{len(_SKIPPED_IDENTIFIERS)} identifiers skipped (limit {MAX_SKIPPED_IDENTIFIERS}); "
                        f"LSEG looks unhealthy, not the identifiers. Last batch: {universe[:5]}") from e
                logger.warning(f"LSEG: skipping batch, no identifier resolved: {universe[:5]} "
                               f"({len(_SKIPPED_IDENTIFIERS)}/{MAX_SKIPPED_IDENTIFIERS} skipped so far)")
                return pd.DataFrame()
            raise


def fetch_quarterly_panel(
    rics: List[str],
    client: LSEGClient,
    fields: List[Tuple[str, str]],
    *,
    n_quarters: int = 32,
    batch_size: int = 20,
    api_delay: float = 1.0,
    frequency: str = "FQ",
) -> pd.DataFrame:
    """
    Fetch the last `n_quarters` fiscal periods for each RIC.

    frequency="FQ" (default) = fiscal quarters; "FY" = fiscal years (used as a
    fallback for companies that only report annually).

    Returns one row per (Instrument, period_end) with one column per field.
    Values are in millions (Scale=6). Each value is matched on its own
    period-end date, so a field that is missing in some quarters cannot shift
    another field's values into the wrong quarter.

    Raises LSEGDataError if LSEG drops any requested field (it silently omits
    unresolvable fields when field-code headers are used).
    """
    if not rics:
        return pd.DataFrame(columns=["Instrument", "period_end"])

    request = [x for code, _ in fields for x in (code, f"{code}.periodenddate")]
    params = {"SDate": "0", "EDate": f"-{n_quarters - 1}",
              "Period": f"{frequency}0", "Frq": frequency, "Scale": "6"}

    parts: List[pd.DataFrame] = []
    n_batches = (len(rics) - 1) // batch_size + 1
    for i in range(0, len(rics), batch_size):
        batch = rics[i:i + batch_size]
        bnum = i // batch_size + 1
        if bnum == 1 or bnum % 25 == 0:
            logger.info(f"    panel batch {bnum}/{n_batches}")
        df = _get_data_with_retry(client, batch, request, params)
        time.sleep(api_delay)
        if df is None or df.empty:
            continue
        expected = 1 + 2 * len(fields)
        if df.shape[1] != expected:
            raise LSEGDataError(
                f"LSEG returned {df.shape[1]} columns, expected {expected} — "
                f"a field was dropped. Got: {list(df.columns)}"
            )
        inst = df.iloc[:, 0]
        for j, (_, col) in enumerate(fields):
            part = pd.DataFrame({
                "Instrument": inst.values,
                "period_end": pd.to_datetime(df.iloc[:, 2 + 2 * j], errors="coerce").values,
                "field": col,
                "value": pd.to_numeric(df.iloc[:, 1 + 2 * j], errors="coerce").values,
            })
            parts.append(part.dropna(subset=["period_end", "value"]))

    if not parts:
        return pd.DataFrame(columns=["Instrument", "period_end"])
    long = pd.concat(parts, ignore_index=True)
    wide = long.pivot_table(
        index=["Instrument", "period_end"], columns="field",
        values="value", aggfunc="last",
    ).reset_index()
    wide.columns.name = None
    return wide


def fetch_market_cap_series(
    rics: List[str],
    client: LSEGClient,
    start: str,
    end: str,
    *,
    frequency: str = "CQ",
    batch_size: int = 50,
    api_delay: float = 1.0,
) -> pd.DataFrame:
    """
    Market cap on calendar dates between `start` and `end` (YYYY-MM-DD).

    frequency="CQ" gives one value per calendar quarter-end (last trading day
    close). Pass start == end with frequency="D" for a single as-of date
    (used by the mid-quarter refresh). Values are in raw currency units.
    Returns columns: Instrument, date, market_cap.
    """
    fields = ["TR.CompanyMarketCap", "TR.CompanyMarketCap.date"]
    params = {"SDate": start, "EDate": end, "Frq": frequency}
    parts = []
    for i in range(0, len(rics), batch_size):
        df = _get_data_with_retry(client, rics[i:i + batch_size], fields, params)
        time.sleep(api_delay)
        if df is None or df.empty:
            continue
        if df.shape[1] != 3:
            raise LSEGDataError(f"Unexpected market cap columns: {list(df.columns)}")
        parts.append(pd.DataFrame({
            "Instrument": df.iloc[:, 0].values,
            "date": pd.to_datetime(df.iloc[:, 2], errors="coerce").values,
            "market_cap": pd.to_numeric(df.iloc[:, 1], errors="coerce").values,
        }).dropna())
    if not parts:
        return pd.DataFrame(columns=["Instrument", "date", "market_cap"])
    return pd.concat(parts, ignore_index=True)


def fetch_inactive_us_equities(client: LSEGClient) -> pd.DataFrame:
    """
    Inactive (delisted) US-headquartered equities known to LSEG, one line per
    organisation.

    Used to remove survivorship bias: companies that delisted, went bankrupt
    or were acquired during the study period are still part of history.
    The screen is NOT restricted to "primary" lines: with that flag LSEG
    returns only ~190 operating companies delisted since 2019; without it
    ~1,000. Duplicate lines are collapsed by OrganizationID, preferring the
    main US exchange RIC. Rows without a TRBC industry (funds, ETFs, unit
    trusts) are dropped.
    Returns columns: Instrument, name, retire_date, trbc_industry, org_id.
    """
    screen = 'SCREEN(U(IN(Equity(inactive,public))),IN(TR.HQCountryCode,"US"))'
    fields = ["TR.CommonName", "TR.RetireDate", "TR.TRBCIndustry", "TR.OrganizationID"]
    df = _get_data_with_retry(client, screen, fields, None)
    if df.shape[1] != 1 + len(fields):
        raise LSEGDataError(f"Unexpected inactive-screen columns: {list(df.columns)}")
    df.columns = ["Instrument", "name", "retire_date", "trbc_industry", "org_id"]
    df["retire_date"] = pd.to_datetime(df["retire_date"], errors="coerce")
    df = df[df["trbc_industry"].notna()].copy()

    # One line per organisation: main US exchange first, OTC next, foreign last
    suffix = df["Instrument"].str.extract(r"\.([A-Z]+)\^", expand=False)
    priority = {"OQ": 0, "N": 0, "A": 0, "O": 1, "PK": 2}
    df["_p"] = suffix.map(priority).fillna(9)
    df = df[df["_p"] < 9]
    df["_k"] = df["org_id"].astype(str).where(df["org_id"].notna(), df["Instrument"])
    df = (df.sort_values(["_k", "_p", "retire_date"], ascending=[True, True, False])
            .drop_duplicates("_k").drop(columns=["_p", "_k"]))
    return df.reset_index(drop=True)


def fetch_reference(rics: List[str], client: LSEGClient, batch_size: int = 100) -> pd.DataFrame:
    """Organisation ID + TRBC industry for RICs (dedupe + sector tagging)."""
    fields = ["TR.OrganizationID", "TR.TRBCIndustry", "TR.CommonName"]
    parts = []
    for i in range(0, len(rics), batch_size):
        df = _get_data_with_retry(client, rics[i:i + batch_size], fields, None)
        time.sleep(API_DELAY)
        if df is None or df.empty:
            continue
        if df.shape[1] != 4:
            raise LSEGDataError(f"Unexpected reference columns: {list(df.columns)}")
        df.columns = ["Instrument", "org_id", "trbc_industry", "name"]
        parts.append(df)
    return pd.concat(parts, ignore_index=True) if parts else pd.DataFrame(
        columns=["Instrument", "org_id", "trbc_industry", "name"])
