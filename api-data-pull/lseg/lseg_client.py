"""
lseg_client.py - Clean wrapper around the lseg.data library.

Usage:
    with LSEGClient() as client:
        df = client.get_data(['AAPL.O', 'MSFT.O'], ['BID', 'ASK', 'TR.Revenue'])
        history = client.get_history('LSEG.L', interval='daily', start='2024-01-01')
        results = client.find_company('Apple')
"""

import logging
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Union

import pandas as pd

logger = logging.getLogger(__name__)


class LSEGClientError(Exception):
    """Base exception for LSEGClient errors."""


class LSEGAuthError(LSEGClientError):
    """Raised when authentication fails."""


class LSEGDataError(LSEGClientError):
    """Raised when a data request fails."""


_VIEW_MAP = {
    "SearchAll": "SEARCH_ALL",
    "EquityQuotes": "EQUITY_QUOTES",
    "GovCorpInstruments": "GOV_CORP_INSTRUMENTS",
    "People": "PEOPLE",
    "IndicatorQuotes": "INDICATOR_QUOTES",
}

_SYMBOL_TYPE_MAP = {
    "RIC": "RIC",
    "ISIN": "ISIN",
    "CUSIP": "CUSIP",
    "SEDOL": "SEDOL",
    "TickerSymbol": "TICKER_SYMBOL",
    "OAPermID": "OA_PERM_ID",
    "LipperID": "LIPPER_ID",
}


class LSEGClient:
    """
    Unified interface to the LSEG Data Library.

    Parameters
    ----------
    config_path : str or Path, optional
        Path to the LSEG config JSON file. Auto-discovers
        'lseg-config.json' if not provided.
    app_key : str, optional
        App key for direct authentication (bypasses config file).
    username : str, optional
        Username for direct authentication.
    password : str, optional
        Password for direct authentication.

    Examples
    --------
    >>> with LSEGClient() as client:
    ...     df = client.get_data('AAPL.O', ['BID', 'ASK'])
    ...     print(df)
    """

    def __init__(
        self,
        config_path: Optional[Union[str, Path]] = None,
        app_key: Optional[str] = None,
        username: Optional[str] = None,
        password: Optional[str] = None,
        signon_control: bool = False,
    ):
        """signon_control=True closes any other open session for these
        credentials if the session quota is full (e.g. one left behind by a
        crashed run)."""
        self._session = None
        self._signon_control = signon_control
        self._explicit_creds = all([app_key, username, password])
        self._app_key = app_key
        self._username = username
        self._password = password
        self._config_path = None if self._explicit_creds else self._resolve_config(config_path)

    def _resolve_config(self, config_path: Optional[Union[str, Path]]) -> str:
        if config_path:
            p = Path(config_path)
            if p.exists():
                return str(p.resolve())
            raise LSEGAuthError(f"Config file not found: {config_path}")

        candidates = [
            Path.cwd() / "lseg-config.json",
            Path(__file__).parent / "lseg-config.json",
            Path.cwd() / "lseg-data.config.json",
        ]
        for candidate in candidates:
            if candidate.exists():
                return str(candidate.resolve())

        raise LSEGAuthError(
            "No config file found. Provide config_path or place "
            "lseg-config.json in the current directory."
        )

    def open(self) -> "LSEGClient":
        """Open the LSEG data session."""
        import lseg.data as ld

        try:
            if self._explicit_creds:
                session = ld.session.platform.Definition(
                    app_key=self._app_key,
                    grant=ld.session.platform.GrantPassword(
                        username=self._username,
                        password=self._password,
                    ),
                    signon_control=self._signon_control,
                ).get_session()
                session.open()
                ld.session.set_default(session)
                self._session = session
            else:
                ld.open_session(config_name=self._config_path)
                self._session = ld
        except Exception as e:
            raise LSEGAuthError(f"Failed to open session: {e}") from e

        return self

    def close(self) -> None:
        """Close the LSEG data session."""
        if self._session is None:
            return
        import lseg.data as ld

        try:
            if self._session is not ld:
                self._session.close()
            else:
                ld.close_session()
        except Exception as e:
            logger.warning(f"Error closing session: {e}")
        finally:
            self._session = None

    def __enter__(self) -> "LSEGClient":
        return self.open()

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.close()

    @property
    def is_open(self) -> bool:
        return self._session is not None

    def _ensure_open(self):
        if not self.is_open:
            raise LSEGClientError(
                "Session not open. Use 'with LSEGClient() as client:' or call client.open()."
            )

    def _to_list(self, val: Optional[Union[str, List[str]]]) -> Optional[List[str]]:
        if val is None:
            return None
        if isinstance(val, str):
            return [val]
        return list(val)

    # -------------------------------------------------------------------------
    # Core Data
    # -------------------------------------------------------------------------

    def get_data(
        self,
        universe: Union[str, List[str]],
        fields: Optional[Union[str, List[str]]] = None,
        parameters: Optional[Dict[str, Any]] = None,
        header_type: Optional[str] = None,
    ) -> pd.DataFrame:
        """
        Retrieve snapshot pricing and/or fundamental data.

        Parameters
        ----------
        universe : str or list of str
            Instrument RIC(s).
        fields : str or list of str, optional
            Fields to retrieve (e.g. 'BID', 'TR.Revenue').
        parameters : dict, optional
            Global parameters (e.g. {'SDate': '0CY', 'Curn': 'CAD'}).
        header_type : str, optional
            'name' to label columns with field codes (e.g. 'TR.REVENUE')
            instead of display titles. Default: display titles.

        Returns
        -------
        pd.DataFrame
        """
        self._ensure_open()
        import lseg.data as ld

        kwargs: Dict[str, Any] = {"universe": self._to_list(universe)}
        if fields:
            kwargs["fields"] = self._to_list(fields)
        if parameters:
            kwargs["parameters"] = parameters
        if header_type == "name":
            kwargs["header_type"] = ld.HeaderType.NAME

        try:
            return ld.get_data(**kwargs)
        except Exception as e:
            raise LSEGDataError(f"get_data failed: {e}") from e

    def get_history(
        self,
        universe: Union[str, List[str]],
        fields: Optional[Union[str, List[str]]] = None,
        interval: Optional[str] = None,
        start: Optional[str] = None,
        end: Optional[str] = None,
        adjustments: Optional[Union[str, List[str]]] = None,
        count: Optional[int] = None,
    ) -> pd.DataFrame:
        """
        Retrieve historical pricing data.

        Parameters
        ----------
        universe : str or list of str
            Instrument RIC(s).
        fields : str or list of str, optional
            Fields (defaults to OHLCV).
        interval : str, optional
            'tick', 'minute', '5min', '10min', '30min', '60min',
            'daily', 'weekly', 'monthly', 'quarterly', 'yearly'.
        start : str, optional
            Start date (ISO format).
        end : str, optional
            End date (ISO format).
        adjustments : str or list of str, optional
            Corporate action adjustments.
        count : int, optional
            Max data points.

        Returns
        -------
        pd.DataFrame
        """
        self._ensure_open()
        import lseg.data as ld

        kwargs: Dict[str, Any] = {"universe": self._to_list(universe)}
        if fields:
            kwargs["fields"] = self._to_list(fields)
        if interval:
            kwargs["interval"] = interval
        if start:
            kwargs["start"] = start
        if end:
            kwargs["end"] = end
        if adjustments:
            kwargs["adjustments"] = self._to_list(adjustments)
        if count:
            kwargs["count"] = count

        try:
            return ld.get_history(**kwargs)
        except Exception as e:
            raise LSEGDataError(f"get_history failed: {e}") from e

    # -------------------------------------------------------------------------
    # Search / Discovery
    # -------------------------------------------------------------------------

    def search(
        self,
        query: Optional[str] = None,
        view: Optional[str] = None,
        filter: Optional[str] = None,
        select: Optional[str] = None,
        top: Optional[int] = None,
        skip: Optional[int] = None,
        order_by: Optional[str] = None,
        boost: Optional[str] = None,
        group_by: Optional[str] = None,
        group_count: Optional[int] = None,
    ) -> pd.DataFrame:
        """
        Search the LSEG data universe.

        Parameters
        ----------
        query : str, optional
            Free-text search query.
        view : str, optional
            'SearchAll', 'EquityQuotes', 'GovCorpInstruments',
            'People', 'IndicatorQuotes'.
        filter : str, optional
            Structured filter expression.
        select : str, optional
            Comma-separated fields to return.
        top : int, optional
            Max results.
        skip : int, optional
            Results to skip (pagination).
        order_by : str, optional
            Sort expression.
        boost : str, optional
            Scoring boost expression.
        group_by : str, optional
            Group results by field.
        group_count : int, optional
            Max items per group.

        Returns
        -------
        pd.DataFrame
        """
        self._ensure_open()
        import lseg.data as ld

        kwargs: Dict[str, Any] = {}
        if query:
            kwargs["query"] = query
        if view:
            mapped = _VIEW_MAP.get(view, view)
            kwargs["view"] = getattr(ld.discovery.Views, mapped)
        if filter:
            kwargs["filter"] = filter
        if select:
            kwargs["select"] = select
        if top is not None:
            kwargs["top"] = top
        if skip is not None:
            kwargs["skip"] = skip
        if order_by:
            kwargs["order_by"] = order_by
        if boost:
            kwargs["boost"] = boost
        if group_by:
            kwargs["group_by"] = group_by
        if group_count is not None:
            kwargs["group_count"] = group_count

        try:
            return ld.discovery.search(**kwargs)
        except Exception as e:
            raise LSEGDataError(f"search failed: {e}") from e

    def find_company(
        self,
        name: str,
        top: int = 10,
    ) -> pd.DataFrame:
        """
        Search for a company by name and return matching instruments.

        Parameters
        ----------
        name : str
            Company name or partial name.
        top : int, optional
            Max results. Default 10.

        Returns
        -------
        pd.DataFrame
            Columns include DTSubjectName, RIC, IssueISIN, ExchangeName, etc.
        """
        return self.search(
            query=name,
            view="EquityQuotes",
            top=top,
            select="DTSubjectName,RIC,IssueISIN,ExchangeName,IssuerCountry,AssetState",
        )

    # -------------------------------------------------------------------------
    # News
    # -------------------------------------------------------------------------

    def get_news(
        self,
        query: str,
        count: int = 10,
        start: Optional[str] = None,
        end: Optional[str] = None,
    ) -> pd.DataFrame:
        """
        Retrieve news headlines.

        Parameters
        ----------
        query : str
            News query (e.g. 'AAPL.O', 'Tesla', 'R:LSEG.L').
        count : int, optional
            Number of headlines. Default 10.
        start : str, optional
            Start date/time.
        end : str, optional
            End date/time.

        Returns
        -------
        pd.DataFrame
        """
        self._ensure_open()
        from lseg.data.content import news

        kwargs: Dict[str, Any] = {"query": query, "count": count}
        if start:
            kwargs["date_from"] = start
        if end:
            kwargs["date_to"] = end

        try:
            response = news.headlines.Definition(**kwargs).get_data()
            return response.data.df
        except Exception as e:
            raise LSEGDataError(f"get_news failed: {e}") from e

    def get_story(self, story_id: str) -> str:
        """
        Retrieve the full text of a news story.

        Parameters
        ----------
        story_id : str
            Story URN from get_news results.

        Returns
        -------
        str
            Story content as HTML.
        """
        self._ensure_open()
        from lseg.data.content import news

        try:
            response = news.story.Definition(story_id).get_data()
            return response.data.story.content.html
        except Exception as e:
            raise LSEGDataError(f"get_story failed: {e}") from e

    # -------------------------------------------------------------------------
    # ESG
    # -------------------------------------------------------------------------

    def get_esg(
        self,
        universe: Optional[Union[str, List[str]]] = None,
        measure_type: str = "scores",
        start: Optional[int] = None,
        end: Optional[int] = None,
    ) -> pd.DataFrame:
        """
        Retrieve ESG data.

        Parameters
        ----------
        universe : str or list of str, optional
            Instrument(s). If None with measure_type='universe',
            returns the full ESG universe.
        measure_type : str, optional
            'universe', 'basic_overview', 'scores', 'full_scores',
            'measures', 'full_measures'. Default 'scores'.
        start : int, optional
            Period offset start (0=current, -5=5 periods back).
        end : int, optional
            Period offset end.

        Returns
        -------
        pd.DataFrame
        """
        self._ensure_open()
        from lseg.data.content import esg

        dispatch = {
            "universe": esg.universe.Definition,
            "basic_overview": esg.basic_overview.Definition,
            "scores": esg.standard_scores.Definition,
            "full_scores": esg.full_scores.Definition,
            "measures": esg.standard_measures.Definition,
            "full_measures": esg.full_measures.Definition,
        }

        defn_cls = dispatch.get(measure_type)
        if defn_cls is None:
            raise LSEGClientError(
                f"Unknown ESG measure_type: {measure_type}. "
                f"Valid: {list(dispatch.keys())}"
            )

        kwargs: Dict[str, Any] = {}
        if universe and measure_type != "universe":
            kwargs["universe"] = universe
        if start is not None:
            kwargs["start"] = start
        if end is not None:
            kwargs["end"] = end

        try:
            response = defn_cls(**kwargs).get_data()
            return response.data.df
        except Exception as e:
            raise LSEGDataError(f"get_esg failed ({measure_type}): {e}") from e

    # -------------------------------------------------------------------------
    # Ownership
    # -------------------------------------------------------------------------

    def get_ownership(
        self,
        universe: Union[str, List[str]],
        report_type: str = "investors",
        limit: Optional[int] = None,
        **kwargs,
    ) -> pd.DataFrame:
        """
        Retrieve ownership data.

        Parameters
        ----------
        universe : str or list of str
            Instrument RIC(s).
        report_type : str, optional
            'breakdown', 'concentration', 'investors',
            'recent_activity', 'shareholders_history',
            'shareholders_report', 'top_n_concentration'.
            Default 'investors'.
        limit : int, optional
            Max results.
        **kwargs
            Additional parameters:
            - stat_type: str for 'breakdown' (e.g. 'InvestorType')
            - sort: str for 'recent_activity' ('asc'/'desc')
            - n: int for 'top_n_concentration'
            - frequency: str for 'shareholders_history'

        Returns
        -------
        pd.DataFrame
        """
        self._ensure_open()
        from lseg.data.content import ownership

        try:
            if report_type == "breakdown":
                stat_type = kwargs.get("stat_type", ownership.StatTypes.INVESTOR_TYPE)
                if isinstance(stat_type, str):
                    stat_type = getattr(ownership.StatTypes, stat_type.upper(), stat_type)
                response = ownership.consolidated.breakdown.Definition(
                    universe, stat_type
                ).get_data()

            elif report_type == "concentration":
                response = ownership.consolidated.concentration.Definition(universe).get_data()

            elif report_type == "investors":
                defn_kwargs: Dict[str, Any] = {}
                if limit:
                    defn_kwargs["limit"] = limit
                response = ownership.consolidated.investors.Definition(
                    self._to_list(universe), **defn_kwargs
                ).get_data()

            elif report_type == "recent_activity":
                sort = kwargs.get("sort", "desc")
                response = ownership.consolidated.recent_activity.Definition(
                    universe, sort
                ).get_data()

            elif report_type == "shareholders_history":
                freq = kwargs.get("frequency", ownership.Frequency.MONTHLY)
                if isinstance(freq, str):
                    freq = getattr(ownership.Frequency, freq.upper(), freq)
                defn_kwargs = {}
                if limit:
                    defn_kwargs["limit"] = limit
                response = ownership.consolidated.shareholders_history_report.Definition(
                    universe, freq, **defn_kwargs
                ).get_data()

            elif report_type == "shareholders_report":
                defn_kwargs = {}
                if limit:
                    defn_kwargs["limit"] = limit
                response = ownership.consolidated.shareholders_report.Definition(
                    universe, **defn_kwargs
                ).get_data()

            elif report_type == "top_n_concentration":
                n = kwargs.get("n", 10)
                response = ownership.consolidated.top_n_concentration.Definition(
                    universe, n
                ).get_data()

            else:
                raise LSEGClientError(
                    f"Unknown ownership report_type: {report_type}. Valid: "
                    "breakdown, concentration, investors, recent_activity, "
                    "shareholders_history, shareholders_report, top_n_concentration"
                )

            return response.data.df
        except LSEGClientError:
            raise
        except Exception as e:
            raise LSEGDataError(f"get_ownership failed ({report_type}): {e}") from e

    # -------------------------------------------------------------------------
    # Symbology
    # -------------------------------------------------------------------------

    def convert_symbols(
        self,
        symbols: Union[str, List[str]],
        from_type: Optional[str] = None,
        to_types: Optional[List[str]] = None,
    ) -> pd.DataFrame:
        """
        Convert between symbol types.

        Parameters
        ----------
        symbols : str or list of str
            Symbol(s) to convert.
        from_type : str, optional
            Input type: 'RIC', 'ISIN', 'CUSIP', 'SEDOL',
            'TickerSymbol', 'OAPermID', 'LipperID'.
        to_types : list of str, optional
            Target types. If None, returns all available.

        Returns
        -------
        pd.DataFrame
        """
        self._ensure_open()
        from lseg.data.content import symbol_conversion

        kwargs: Dict[str, Any] = {"symbols": self._to_list(symbols)}

        if from_type:
            mapped = _SYMBOL_TYPE_MAP.get(from_type, from_type)
            kwargs["from_symbol_type"] = getattr(
                symbol_conversion.SymbolTypes, mapped, from_type
            )

        if to_types:
            kwargs["to_symbol_types"] = [
                getattr(
                    symbol_conversion.SymbolTypes,
                    _SYMBOL_TYPE_MAP.get(t, t),
                    t,
                )
                for t in to_types
            ]

        try:
            response = symbol_conversion.Definition(**kwargs).get_data()
            return response.data.df
        except Exception as e:
            raise LSEGDataError(f"convert_symbols failed: {e}") from e

    # -------------------------------------------------------------------------
    # Fundamental & Reference (Content Layer)
    # -------------------------------------------------------------------------

    def get_fundamentals(
        self,
        universe: Union[str, List[str]],
        fields: Union[str, List[str]],
        parameters: Optional[Dict[str, Any]] = None,
    ) -> pd.DataFrame:
        """
        Retrieve fundamental/reference data via the Content layer.

        Parameters
        ----------
        universe : str or list of str
            Instrument RIC(s) or chain RICs (e.g. '0#.DJI').
        fields : str or list of str
            Fields (e.g. 'TR.Revenue', 'TR.GrossProfit').
        parameters : dict, optional
            E.g. {'SDate': 0, 'EDate': -3, 'FRQ': 'FY', 'Curn': 'EUR'}.

        Returns
        -------
        pd.DataFrame
        """
        self._ensure_open()
        from lseg.data.content import fundamental_and_reference

        args = [self._to_list(universe), self._to_list(fields)]
        if parameters:
            args.append(parameters)

        try:
            response = fundamental_and_reference.Definition(*args).get_data()
            return response.data.df
        except Exception as e:
            raise LSEGDataError(f"get_fundamentals failed: {e}") from e

    # -------------------------------------------------------------------------
    # Pricing Stream
    # -------------------------------------------------------------------------

    def stream_prices(
        self,
        universe: Union[str, List[str]],
        fields: Optional[Union[str, List[str]]] = None,
        on_update: Optional[Callable] = None,
        on_status: Optional[Callable] = None,
    ):
        """
        Open a real-time pricing stream.

        Parameters
        ----------
        universe : str or list of str
            Instrument RIC(s).
        fields : str or list of str, optional
            Fields to stream (e.g. ['BID', 'ASK']).
        on_update : callable, optional
            Callback for updates: on_update(data, instrument, stream).
        on_status : callable, optional
            Callback for status changes.

        Returns
        -------
        Stream object with .open(), .close(), .get_snapshot() methods.
        """
        self._ensure_open()
        import lseg.data as ld

        kwargs: Dict[str, Any] = {}
        if fields:
            kwargs["fields"] = self._to_list(fields)

        try:
            stream = ld.content.pricing.Definition(
                self._to_list(universe), **kwargs
            ).get_stream()

            if on_update:
                stream.on_update(on_update)
            if on_status:
                stream.on_status(on_status)

            stream.open()
            return stream
        except Exception as e:
            raise LSEGDataError(f"stream_prices failed: {e}") from e

    # -------------------------------------------------------------------------
    # Chains
    # -------------------------------------------------------------------------

    def get_chain(self, chain_ric: str) -> List[str]:
        """
        Retrieve constituents of an instrument chain.

        Parameters
        ----------
        chain_ric : str
            Chain RIC (e.g. '0#.FCHI', '0#.DJI').

        Returns
        -------
        list of str
            Constituent RICs.
        """
        self._ensure_open()
        import lseg.data as ld

        try:
            df = ld.get_data(universe=[chain_ric], fields=["CF_NAME"])
            return df["Instrument"].tolist()
        except Exception as e:
            raise LSEGDataError(f"get_chain failed: {e}") from e
