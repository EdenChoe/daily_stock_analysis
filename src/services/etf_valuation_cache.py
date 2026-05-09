# -*- coding: utf-8 -*-
"""
Stock-level JSON cache for ETF valuation data (daily_basic / income / balancesheet).

Cross-index reusable — cached stock data is shared across different index valuations
so that the same constituent stock is not re-fetched when evaluating different ETFs.

Follows the ETF_Analysis caching pattern:
  data/etf_valuation_cache/{api_name}/{ts_code}.json
"""

import json
import os
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd

CACHE_MAX_AGE_DAYS = 7
DEFAULT_CACHE_DIR = Path("data/etf_valuation_cache")


class EtfValuationCache:
    """Stock-level JSON cache for ETF valuation pipeline data."""

    def __init__(self, cache_dir: Optional[Path] = None) -> None:
        self.cache_dir = Path(cache_dir) if cache_dir else DEFAULT_CACHE_DIR
        self.cache_dir.mkdir(parents=True, exist_ok=True)

    def _stock_cache_path(self, api_name: str, ts_code: str) -> Path:
        safe_code = ts_code.replace('.', '_')
        sub_dir = self.cache_dir / api_name
        sub_dir.mkdir(parents=True, exist_ok=True)
        return sub_dir / f'{safe_code}.json'

    def load_stock_cache(self, api_name: str, ts_code: str) -> Optional[Dict]:
        path = self._stock_cache_path(api_name, ts_code)
        if not path.exists():
            return None
        try:
            with open(path, 'r', encoding='utf-8') as f:
                return json.load(f)
        except (json.JSONDecodeError, IOError):
            return None

    def save_stock_cache(
        self,
        api_name: str,
        ts_code: str,
        records: Any,
        extra_meta: Optional[Dict] = None,
    ) -> None:
        if hasattr(records, 'to_dict'):
            records = records.to_dict(orient='records')

        cache: Dict[str, Any] = {
            'ts_code': ts_code,
            'fetch_date': datetime.now().strftime('%Y%m%d'),
            'api_name': api_name,
            'records': records,
        }
        if extra_meta:
            cache.update(extra_meta)

        path = self._stock_cache_path(api_name, ts_code)
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(cache, f, ensure_ascii=False, default=str)

    def is_cache_fresh(
        self, api_name: str, ts_code: str, max_age_days: int = CACHE_MAX_AGE_DAYS
    ) -> bool:
        cache = self.load_stock_cache(api_name, ts_code)
        if not cache:
            return False
        fetch_date_str = cache.get('fetch_date', '19700101')
        try:
            fetch_dt = datetime.strptime(fetch_date_str, '%Y%m%d')
            return (datetime.now() - fetch_dt).days <= max_age_days
        except ValueError:
            return False

    def merge_daily_basic_cache(self, ts_code: str, new_df: pd.DataFrame) -> pd.DataFrame:
        """Merge new daily_basic rows into cache, dedup by trade_date (keep latest)."""
        cache = self.load_stock_cache('daily_basic', ts_code)
        if cache and cache.get('records'):
            cached_df = pd.DataFrame(cache['records'])
            combined = pd.concat([cached_df, new_df], ignore_index=True)
            combined = combined.drop_duplicates(subset=['trade_date'], keep='last')
            combined = combined.sort_values('trade_date')
        else:
            combined = new_df.sort_values('trade_date') if len(new_df) > 0 else new_df

        self.save_stock_cache('daily_basic', ts_code, combined)
        return combined

    def daily_basic_missing_range(
        self, ts_code: str, date_min: str, date_max: str
    ) -> Tuple[bool, Optional[str], Optional[str]]:
        """
        Check if daily_basic cache covers the requested date range.

        Returns: (need_fetch, fetch_start, fetch_end)
          (False, None, None) → cache fully covers the range
          (True, start, end)   → need to fetch [start, end]
        """
        cache = self.load_stock_cache('daily_basic', ts_code)
        if not cache or not cache.get('records'):
            return True, date_min, date_max

        cached = pd.DataFrame(cache['records'])
        if 'trade_date' not in cached.columns or len(cached) == 0:
            return True, date_min, date_max

        cached_dates = pd.to_datetime(cached['trade_date']).sort_values()
        cached_min = cached_dates.iloc[0].strftime('%Y%m%d')
        cached_max = cached_dates.iloc[-1].strftime('%Y%m%d')

        if cached_min <= date_min and cached_max >= date_max:
            return False, None, None

        fetch_start = date_min if cached_min > date_min else cached_max
        return True, fetch_start, date_max

    # === income / balancesheet cache (dedup by end_date) ===

    def merge_finance_cache(self, ts_code: str, api_name: str, new_df: pd.DataFrame) -> pd.DataFrame:
        """Merge new income/balancesheet rows into cache, dedup by end_date (keep last)."""
        cache = self.load_stock_cache(api_name, ts_code)
        if cache and cache.get('records'):
            cached_df = pd.DataFrame(cache['records'])
            combined = pd.concat([cached_df, new_df], ignore_index=True)
            if 'end_date' in combined.columns:
                combined = combined.drop_duplicates(subset=['end_date'], keep='last')
            combined = combined.sort_values('end_date') if 'end_date' in combined.columns else combined
        else:
            combined = new_df.sort_values('end_date') if 'end_date' in new_df.columns and len(new_df) > 0 else new_df

        self.save_stock_cache(api_name, ts_code, combined)
        return combined

    def finance_missing_range(
        self, ts_code: str, api_name: str, date_min: str, date_max: str
    ) -> Tuple[bool, Optional[str], Optional[str]]:
        """
        Check if income/balancesheet cache covers the requested date range (by end_date).

        Returns: (need_fetch, fetch_start, fetch_end)
        """
        cache = self.load_stock_cache(api_name, ts_code)
        if not cache or not cache.get('records'):
            return True, date_min, date_max

        cached = pd.DataFrame(cache['records'])
        if 'end_date' not in cached.columns or len(cached) == 0:
            return True, date_min, date_max

        cached_dates = pd.to_datetime(cached['end_date']).sort_values()
        cached_min = cached_dates.iloc[0].strftime('%Y%m%d')
        cached_max = cached_dates.iloc[-1].strftime('%Y%m%d')

        if cached_min <= date_min and cached_max >= date_max:
            return False, None, None

        fetch_start = date_min if cached_min > date_min else cached_max
        return True, fetch_start, date_max


class IndexValuationCache:
    """Index-level result cache.

    Caches the final EtfValuationService.calculate() output per index code.
    Avoids re-fetching all constituent stocks and recalculation on same-day runs.

    File: data/etf_valuation_cache/index_result/{index_code}.json
    TTL: same-day only (date-based invalidation).
    """

    def __init__(self, cache_dir: Optional[Path] = None) -> None:
        self.cache_dir = (Path(cache_dir) if cache_dir else DEFAULT_CACHE_DIR) / "index_result"
        self.cache_dir.mkdir(parents=True, exist_ok=True)

    def _cache_path(self, index_code: str) -> Path:
        safe = index_code.replace('.', '_')
        return self.cache_dir / f"{safe}.json"

    def get(self, index_code: str) -> Optional[Dict[str, Any]]:
        """Return cached index valuation if it exists and is from today."""
        path = self._cache_path(index_code)
        if not path.exists():
            return None
        try:
            with open(path, 'r', encoding='utf-8') as f:
                data = json.load(f)
        except (json.JSONDecodeError, IOError):
            return None

        # TTL check: same-day only
        cached_date = data.get("cache_date", "")
        today = datetime.now().strftime("%Y%m%d")
        if cached_date != today:
            return None

        return data.get("result")

    def save(self, index_code: str, result: Dict[str, Any]) -> None:
        """Save index valuation result to cache with today's date."""
        path = self._cache_path(index_code)
        data = {
            "index_code": index_code,
            "cache_date": datetime.now().strftime("%Y%m%d"),
            "result": result,
        }
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, default=str)


class IndexValuationRecordCache:
    """Persistent per-period valuation record cache per index.

    Caches the individual valuation records (PE/PB/PS/ROE per date) produced
    by EtfValuationService. Historical records are immutable, so once a date
    is computed it never needs to be re-calculated. Only NEW dates (after the
    latest cached date) are computed on subsequent runs.

    File: data/etf_valuation_cache/index_records/{index_code}.json
    TTL: persistent (never expires — historical data does not change).
    """

    def __init__(self, cache_dir: Optional[Path] = None) -> None:
        self.cache_dir = (Path(cache_dir) if cache_dir else DEFAULT_CACHE_DIR) / "index_records"
        self.cache_dir.mkdir(parents=True, exist_ok=True)

    def _cache_path(self, index_code: str) -> Path:
        safe = index_code.replace('.', '_')
        return self.cache_dir / f"{safe}.json"

    def load_records(self, index_code: str) -> List[Dict[str, Any]]:
        """Load cached valuation records for an index. Returns empty list if none."""
        path = self._cache_path(index_code)
        if not path.exists():
            return []
        try:
            with open(path, 'r', encoding='utf-8') as f:
                data = json.load(f)
            return data.get("records", [])
        except (json.JSONDecodeError, IOError):
            return []

    def save_records(self, index_code: str, records: List[Dict[str, Any]]) -> None:
        """Persist all valuation records (cached + newly computed)."""
        path = self._cache_path(index_code)
        data = {
            "index_code": index_code,
            "cache_date": datetime.now().strftime("%Y%m%d"),
            "record_count": len(records),
            "records": records,
        }
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, default=str)
