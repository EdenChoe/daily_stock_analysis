# -*- coding: utf-8 -*-
"""
===================================
TushareFetcher — 主数据源 (Priority -1)
===================================

数据来源：Tushare Pro API（挖地兔）
特点：需要 Token、有请求配额限制（500次/分）
优点：数据质量高、接口稳定、无反爬风险

流控策略：
1. 实现"每分钟调用计数器"，线程安全
2. 超过配额（500次/分）时，强制休眠到下一分钟
3. 使用 tenacity 实现指数退避重试（ConnectionError / TimeoutError / RateLimitError）
4. API 失败后退还配额计数器（_release_rate_limit_slot），避免浪费预算
5. BoundedSemaphore 控制 batch_get_stock_daily_basic() 并发上限，避免多 ETF 同时争抢 API（全量重建时降为 2）

覆盖能力：
- OHLCV / ETF估值 / 指数权重 / 成分股
- 板块成分（ths_member / dc_member）
- 资金流向（moneyflow / moneyflow_ind_ths）
- 龙虎榜（top_list）
- 量比 / 换手率 / PE / PB（daily_basic / quotation）
"""

import json as _json
import logging
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta
from typing import Optional, Tuple, List, Dict, Any

import pandas as pd
import requests
from tenacity import (
    retry,
    stop_after_attempt,
    wait_exponential,
    retry_if_exception_type,
    before_sleep_log,
)

from .base import BaseFetcher, DataFetchError, RateLimitError, STANDARD_COLUMNS,is_bse_code, is_st_stock, is_kc_cy_stock, normalize_stock_code, _is_hk_market
from .realtime_types import UnifiedRealtimeQuote, ChipDistribution
from src.config import get_config
import os
from zoneinfo import ZoneInfo

logger = logging.getLogger(__name__)


# ETF code prefixes by exchange
# Shanghai: 51xxxx, 52xxxx, 56xxxx, 58xxxx
# Shenzhen: 15xxxx, 16xxxx, 18xxxx
_ETF_SH_PREFIXES = ('51', '52', '56', '58')
_ETF_SZ_PREFIXES = ('15', '16', '18')
_ETF_ALL_PREFIXES = _ETF_SH_PREFIXES + _ETF_SZ_PREFIXES


def _is_etf_code(stock_code: str) -> bool:
    """
    Check if the code is an ETF fund code.

    ETF code ranges:
    - Shanghai ETF: 51xxxx, 52xxxx, 56xxxx, 58xxxx
    - Shenzhen ETF: 15xxxx, 16xxxx, 18xxxx
    """
    code = stock_code.strip().split('.')[0]
    return code.startswith(_ETF_ALL_PREFIXES) and len(code) == 6


def _is_us_code(stock_code: str) -> bool:
    """
    判断代码是否为美股
    
    美股代码规则：
    - 1-5个大写字母，如 'AAPL', 'TSLA'
    - 可能包含 '.'，如 'BRK.B'
    """
    code = stock_code.strip().upper()
    return bool(re.match(r'^[A-Z]{1,5}(\.[A-Z])?$', code))


class _TushareHttpClient:
    """Lightweight Tushare Pro client that does not require the tushare SDK."""

    def __init__(self, token: str, timeout: int = 30, api_url: str = "http://api.tushare.pro") -> None:
        self._token = token
        self._timeout = timeout
        self._api_url = api_url

    def query(self, api_name: str, fields: str = "", **kwargs) -> pd.DataFrame:
        req_params = {
            "api_name": api_name,
            "token": self._token,
            "params": kwargs,
            "fields": fields,
        }
        res = requests.post(self._api_url, json=req_params, timeout=self._timeout)
        if res.status_code != 200:
            raise Exception(f"Tushare API HTTP {res.status_code}")

        result = _json.loads(res.text)
        if result.get("code") != 0:
            raise Exception(result.get("msg") or f"Tushare API error code {result.get('code')}")

        data = result.get("data") or {}
        columns = data.get("fields") or []
        items = data.get("items") or []
        return pd.DataFrame(items, columns=columns)

    def __getattr__(self, api_name: str):
        if api_name.startswith("_"):
            raise AttributeError(api_name)

        def caller(**kwargs) -> pd.DataFrame:
            return self.query(api_name, **kwargs)

        return caller


class TushareFetcher(BaseFetcher):
    """
    Tushare Pro 数据源实现
    
    优先级：2
    数据来源：Tushare Pro API
    
    关键策略：
    - 每分钟调用计数器，防止超出配额
    - 超过 500 次/分钟时强制等待
    - 失败后指数退避重试

    配额说明（Tushare 最高配额）：
    - 每分钟最多 500 次请求
    """
    
    name = "TushareFetcher"
    priority = int(os.getenv("TUSHARE_PRIORITY", "2"))  # 默认优先级，会在 __init__ 中根据配置动态调整

    def __init__(self, rate_limit_per_minute: int = 500):
        """
        初始化 TushareFetcher

        Args:
            rate_limit_per_minute: 每分钟最大请求数（默认500，Tushare最高配额）
        """
        self.rate_limit_per_minute = rate_limit_per_minute
        self._call_count = 0  # 当前分钟内的调用次数
        self._minute_start: Optional[float] = None  # 当前计数周期开始时间
        self._rate_limit_lock = threading.Lock()  # 线程安全锁 (for batch parallel fetches)
        _cfg = get_config()
        # Limit concurrent daily_basic batch fetches to avoid saturating Tushare API
        self._daily_basic_sem = threading.BoundedSemaphore(
            getattr(_cfg, 'tushare_daily_basic_max_concurrency', 6)
        )
        self._api: Optional[object] = None  # Tushare API 实例
        self.date_list: Optional[List[str]] = None  # 交易日列表缓存（倒序，最新日期在前）
        self._date_list_end: Optional[str] = None  # 缓存对应的截止日期，用于跨日刷新
        self._etf_index_cache: Dict[str, Tuple[str, str, str]] = {}  # ETF→指数映射缓存

        # 尝试初始化 API
        self._init_api()

        # 根据 API 初始化结果动态调整优先级
        self.priority = self._determine_priority()
    
    def _init_api(self) -> None:
        """
        初始化 Tushare API

        如果 Token 未配置，此数据源将不可用。
        这里直接使用内置 HTTP client，避免运行时强依赖 tushare SDK，
        从而减少 Docker / PyInstaller / 多虚拟环境场景下因缺包导致的初始化失败。
        """
        config = get_config()

        if not config.tushare_token:
            logger.warning("Tushare Token 未配置，此数据源不可用")
            return

        try:
            self._api = self._build_api_client(config.tushare_token)
            logger.info("Tushare API 初始化成功")
        except Exception as e:
            logger.error(f"Tushare API 初始化失败: {e}")
            self._api = None

    def _build_api_client(self, token: str) -> _TushareHttpClient:
        """
        Build a lightweight Tushare Pro client over direct HTTP requests.

        The project already normalizes all Pro calls through the same request
        contract, so we do not need the official tushare SDK during runtime.
        """
        client = _TushareHttpClient(token=token)
        logger.debug("Tushare API client configured for direct HTTP calls")
        return client

    def _determine_priority(self) -> int:
        """
        根据 Token 配置和 API 初始化状态确定优先级

        策略：
        - Token 配置且 API 初始化成功：优先级 -1（绝对最高，优于 efinance）
        - 其他情况：优先级 2（默认）

        Returns:
            优先级数字（0=最高，数字越大优先级越低）
        """
        config = get_config()

        if config.tushare_token and self._api is not None:
            # Token 配置且 API 初始化成功，提升为最高优先级
            logger.info("TUSHARE_TOKEN 已配置且 API 初始化成功，Tushare 数据源优先级提升为最高 (Priority -1)")
            return -1

        # Token 未配置或 API 初始化失败，保持默认优先级
        return 2

    def is_available(self) -> bool:
        """
        检查数据源是否可用

        Returns:
            True 表示可用，False 表示不可用
        """
        return self._api is not None

    def _check_rate_limit(self) -> None:
        """
        检查并执行速率限制（线程安全）

        流控策略：
        1. 检查是否进入新的一分钟
        2. 如果是，重置计数器
        3. 如果当前分钟调用次数超过限制，强制休眠
        """
        with self._rate_limit_lock:
            current_time = time.time()

            # 检查是否需要重置计数器（新的一分钟）
            if self._minute_start is None:
                self._minute_start = current_time
                self._call_count = 0
            elif current_time - self._minute_start >= 60:
                # 已经过了一分钟，重置计数器
                self._minute_start = current_time
                self._call_count = 0
                logger.debug("速率限制计数器已重置")

            # 检查是否超过配额
            if self._call_count >= self.rate_limit_per_minute:
                # 计算需要等待的时间（到下一分钟）
                elapsed = current_time - self._minute_start
                sleep_time = max(0, 60 - elapsed) + 1  # +1 秒缓冲

                logger.warning(
                    f"Tushare 达到速率限制 ({self._call_count}/{self.rate_limit_per_minute} 次/分钟)，"
                    f"等待 {sleep_time:.1f} 秒..."
                )

                time.sleep(sleep_time)

                # 重置计数器
                self._minute_start = time.time()
                self._call_count = 0

            # 增加调用计数
            self._call_count += 1
            logger.debug(f"Tushare 当前分钟调用次数: {self._call_count}/{self.rate_limit_per_minute}")

    def _release_rate_limit_slot(self) -> None:
        """Refund one rate-limit slot after a failed API call.

        Called by downstream methods when an API request fails after
        _check_rate_limit() has already consumed a quota slot.  This prevents
        transient errors from permanently eroding the 500/min budget.
        """
        with self._rate_limit_lock:
            if self._call_count > 0:
                self._call_count -= 1

    def _call_api_with_rate_limit(self, method_name: str, **kwargs) -> pd.DataFrame:
        """统一通过速率限制包装 Tushare API 调用。"""
        if self._api is None:
            raise DataFetchError("Tushare API 未初始化，请检查 Token 配置")

        self._check_rate_limit()
        try:
            method = getattr(self._api, method_name)
            return method(**kwargs)
        except Exception:
            # Refund the quota slot so transient failures don't eat into budget
            self._release_rate_limit_slot()
            raise

    def _get_china_now(self) -> datetime:
        """返回上海时区当前时间，方便测试覆盖跨日刷新逻辑。"""
        return datetime.now(ZoneInfo("Asia/Shanghai"))

    def _get_trade_dates(self, end_date: Optional[str] = None) -> List[str]:
        """按自然日刷新交易日历缓存，避免服务跨日后继续复用旧日历。"""
        if self._api is None:
            return []

        china_now = self._get_china_now()
        requested_end_date = end_date or china_now.strftime("%Y%m%d")

        if self.date_list is not None and self._date_list_end == requested_end_date:
            return self.date_list

        start_date = (china_now - timedelta(days=20)).strftime("%Y%m%d")
        df_cal = self._call_api_with_rate_limit(
            "trade_cal",
            exchange="SSE",
            start_date=start_date,
            end_date=requested_end_date,
        )

        if df_cal is None or df_cal.empty or "cal_date" not in df_cal.columns:
            logger.warning("[Tushare] trade_cal 返回为空，无法更新交易日历缓存")
            self.date_list = []
            self._date_list_end = requested_end_date
            return self.date_list

        trade_dates = sorted(
            df_cal[df_cal["is_open"] == 1]["cal_date"].astype(str).tolist(),
            reverse=True,
        )
        self.date_list = trade_dates
        self._date_list_end = requested_end_date
        return trade_dates

    @staticmethod
    def _pick_trade_date(trade_dates: List[str], use_today: bool) -> Optional[str]:
        """根据可用交易日列表选择当天或前一交易日。"""
        if not trade_dates:
            return None
        if use_today or len(trade_dates) == 1:
            return trade_dates[0]
        return trade_dates[1]

    @staticmethod
    def _detect_exchange_hint(stock_code: str) -> Optional[str]:
        """Return SH/SZ/BJ when the raw user input carries an explicit exchange hint."""
        upper = (stock_code or "").strip().upper()
        if upper.startswith(("SH", "SS")) or upper.endswith((".SH", ".SS")):
            return "SH"
        if upper.startswith("SZ") or upper.endswith(".SZ"):
            return "SZ"
        if upper.startswith("BJ") or upper.endswith(".BJ"):
            return "BJ"
        return None

    @classmethod
    def _get_legacy_realtime_symbol(cls, stock_code: str) -> str:
        """Build the legacy tushare symbol while preserving explicit SH/SZ hints."""
        code = normalize_stock_code(stock_code)
        exchange_hint = cls._detect_exchange_hint(stock_code)

        if code == '000001' and exchange_hint == 'SH':
            return 'sh000001'
        if code == '399001':
            return 'sz399001'
        if code == '399006':
            return 'sz399006'
        if code == '000300':
            return 'sh000300'
        if is_bse_code(code):
            return f"bj{code}"
        return code
    
    def _convert_stock_code(self, stock_code: str) -> str:
        """
        转换 A 股 / ETF / 北交所等为 Tushare ts_code（不含港股逻辑）。

        Tushare 要求的格式示例：
        - 沪市股票：600519.SH
        - 深市股票：000001.SZ
        - 沪市 ETF：510050.SH
        - 深市 ETF：159919.SZ

        Args:
            stock_code: 原始代码，如 '600519', '000001', '563230'

        Returns:
            Tushare 格式代码，如 '600519.SH', '000001.SZ'
        """
        raw_code = stock_code.strip()
        
        # Already has suffix
        if '.' in raw_code:
            ts_code = raw_code.upper()
            if ts_code.endswith('.SS'):
                return f"{ts_code[:-3]}.SH"
            return ts_code

        if _is_us_code(raw_code):
            raise DataFetchError(f"TushareFetcher 不支持美股 {raw_code}，请使用 AkshareFetcher 或 YfinanceFetcher")

        if _is_hk_market(raw_code):
            #raise DataFetchError(f"TushareFetcher 不支持港股 {raw_code}，请使用 AkshareFetcher")
            return normalize_stock_code(raw_code)

        code = normalize_stock_code(raw_code)
        exchange_hint = self._detect_exchange_hint(raw_code)

        if exchange_hint == "SH":
            return f"{code}.SH"
        if exchange_hint == "SZ":
            return f"{code}.SZ"
        if exchange_hint == "BJ":
            return f"{code}.BJ"

        # ETF: determine exchange by prefix
        if code.startswith(_ETF_SH_PREFIXES) and len(code) == 6:
            return f"{code}.SH"
        if code.startswith(_ETF_SZ_PREFIXES) and len(code) == 6:
            return f"{code}.SZ"
        
        # BSE (Beijing Stock Exchange): 8xxxxx, 4xxxxx, 920xxx
        if is_bse_code(code):
            return f"{code}.BJ"
        
        # Regular stocks
        # Shanghai: 600xxx, 601xxx, 603xxx, 688xxx (STAR Market)
        # Shenzhen: 000xxx, 002xxx, 300xxx (ChiNext)
        if code.startswith(('600', '601', '603', '688')):
            return f"{code}.SH"
        elif code.startswith(('000', '002', '300')):
            return f"{code}.SZ"
        else:
            logger.warning(f"无法确定股票 {code} 的市场，默认使用深市")
            return f"{code}.SZ"

    def _convert_hk_stock_code_for_tushare(self, stock_code: str) -> str:
        """
        将用户输入转为 Tushare Pro 接口所需的 ts_code（含港股 nnnnn.HK）。

        - 非港股：委托 _convert_stock_code（A 股 / ETF / 北交所等）。
        - 港股：从 HK00700、00700、00700.HK 等形式归一为 5 位数字 + .HK。
        """
        raw_code = stock_code.strip()
        if _is_hk_market(raw_code):
            if "." in raw_code:
                ts_code = raw_code.upper()
                if ts_code.endswith(".SS"):
                    return f"{ts_code[:-3]}.SH"
                if ts_code.endswith(".HK"):
                    return ts_code
            digits = re.sub(r"\D", "", raw_code)
            if not digits:
                raise DataFetchError(f"无法识别港股代码 {raw_code}")
            code = digits[-5:].rjust(5, "0")
            return f"{code}.HK"
        return self._convert_stock_code(stock_code)

    @retry(
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=2, max=30),
        retry=retry_if_exception_type((ConnectionError, TimeoutError, RateLimitError)),
        before_sleep=before_sleep_log(logger, logging.WARNING),
    )
    def _fetch_raw_data(self, stock_code: str, start_date: str, end_date: str) -> pd.DataFrame:
        """
        从 Tushare 获取原始数据
        
        根据代码类型选择不同接口：
        - 普通股票：daily()
        - ETF 基金：fund_daily()
        
        流程：
        1. 检查 API 是否可用
        2. 检查是否为美股（不支持）
        3. 执行速率限制检查
        4. 转换股票代码格式
        5. 根据代码类型选择接口并调用
        """
        if self._api is None:
            raise DataFetchError("Tushare API 未初始化，请检查 Token 配置")
        
        # US stocks not supported
        if _is_us_code(stock_code):
            raise DataFetchError(f"TushareFetcher 不支持美股 {stock_code}，请使用 AkshareFetcher 或 YfinanceFetcher")
        
        # Rate-limit check
        self._check_rate_limit()
        
        is_hk = _is_hk_market(stock_code)
         # 判断是否为 ETF / 港股，以选择不同接口
        is_etf = _is_etf_code(stock_code)
        if is_hk:
            ts_code = self._convert_hk_stock_code_for_tushare(stock_code)
            api_name = "hk_daily"
        else:
            ts_code = self._convert_stock_code(stock_code)
            api_name = "fund_daily" if is_etf else "daily"
        
        # Convert date format (Tushare requires YYYYMMDD)
        ts_start = start_date.replace('-', '')
        ts_end = end_date.replace('-', '')
        
       

        logger.debug(f"调用 Tushare {api_name}({ts_code}, {ts_start}, {ts_end})")
        
        try:
            if is_hk:
                # 港股使用 hk_daily 接口
                df = self._api.hk_daily(
                    ts_code=ts_code,
                    start_date=ts_start,
                    end_date=ts_end,
                )
            elif is_etf:
                # ETF uses fund_daily interface
                df = self._api.fund_daily(
                    ts_code=ts_code,
                    start_date=ts_start,
                    end_date=ts_end,
                )
            else:
                # Regular A-share stocks use daily interface
                df = self._api.daily(
                    ts_code=ts_code,
                    start_date=ts_start,
                    end_date=ts_end,
                )
            
            return df
            
        except Exception as e:
            error_msg = str(e).lower()
            
            # 检测配额超限
            if any(keyword in error_msg for keyword in ['quota', '配额', 'limit', '权限']):
                logger.warning(f"Tushare 配额可能超限: {e}")
                raise RateLimitError(f"Tushare 配额超限: {e}") from e
            
            raise DataFetchError(f"Tushare 获取数据失败: {e}") from e
    
    def _normalize_data(self, df: pd.DataFrame, stock_code: str) -> pd.DataFrame:
        """
        标准化 Tushare 数据
        
        Tushare daily / fund_daily 返回的列名：
        ts_code, trade_date, open, high, low, close, pre_close, change, pct_chg, vol, amount
        
        需要映射到标准列名：
        date, open, high, low, close, volume, amount, pct_chg

        单位缩放仅适用于 A 股（及 ETF 等使用同一套单位的接口）：
        - vol 按「手」计，乘以 100 转为「股」
        - amount 按「千元」计，乘以 1000 转为「元」

        港股 hk_daily 返回的 vol / amount 已是可直接使用的量级，不做上述缩放。
        """
        df = df.copy()
        is_hk = _is_hk_market(stock_code)

        # 列名映射
        column_mapping = {
            'trade_date': 'date',
            'vol': 'volume',
            # open, high, low, close, amount, pct_chg 列名相同
        }
        
        df = df.rename(columns=column_mapping)
        
        # 转换日期格式（YYYYMMDD -> YYYY-MM-DD）
        if 'date' in df.columns:
            df['date'] = pd.to_datetime(df['date'], format='%Y%m%d')
        
        # 成交量 / 成交额：仅 A 股类接口做单位换算（港股 hk_daily 不换算）
        if 'volume' in df.columns and not is_hk:
            df['volume'] = df['volume'] * 100
        
        if 'amount' in df.columns and not is_hk:
            df['amount'] = df['amount'] * 1000
        
        # 添加股票代码列
        df['code'] = stock_code
        
        # 只保留需要的列
        keep_cols = ['code'] + STANDARD_COLUMNS
        existing_cols = [col for col in keep_cols if col in df.columns]
        df = df[existing_cols]
        
        return df

    def get_stock_name(self, stock_code: str) -> Optional[str]:
        """
        获取股票名称
        
        使用 Tushare 的 stock_basic 接口获取股票基本信息
        
        Args:
            stock_code: 股票代码
            
        Returns:
            股票名称，失败返回 None
        """
        if self._api is None:
            logger.warning("Tushare API 未初始化，无法获取股票名称")
            return None

        # 检查缓存
        if hasattr(self, '_stock_name_cache') and stock_code in self._stock_name_cache:
            return self._stock_name_cache[stock_code]
        
        # 初始化缓存
        if not hasattr(self, '_stock_name_cache'):
            self._stock_name_cache = {}
        
        try:
            # 速率限制检查
            self._check_rate_limit()
            

            # 根据市场/类型选择基础信息接口
            if _is_hk_market(stock_code):
                ts_code = self._convert_hk_stock_code_for_tushare(stock_code)
                # 港股：使用 hk_basic
                df = self._api.hk_basic(
                    ts_code=ts_code,
                    fields='ts_code,name'
                )
            elif _is_etf_code(stock_code):
                ts_code = self._convert_stock_code(stock_code)
                # ETF：使用 fund_basic
                df = self._api.fund_basic(
                    ts_code=ts_code,
                    fields='ts_code,name'
                )
            else:
                ts_code = self._convert_stock_code(stock_code)
                # A 股股票：使用 stock_basic
                df = self._api.stock_basic(
                    ts_code=ts_code,
                    fields='ts_code,name'
                )
            
            if df is not None and not df.empty:
                name = df.iloc[0]['name']
                self._stock_name_cache[stock_code] = name
                logger.debug(f"Tushare 获取股票名称成功: {stock_code} -> {name}")
                return name
            
        except Exception as e:
            logger.warning(f"Tushare 获取股票名称失败 {stock_code}: {e}")
        
        return None
    
    def get_stock_list(self) -> Optional[pd.DataFrame]:
        """
        获取股票列表
        
        使用 Tushare 的 stock_basic 接口获取 A 股列表（不含港股）。
        
        Returns:
            包含 code, name, industry, area, market 列的 DataFrame，失败返回 None
        """
        if self._api is None:
            logger.warning("Tushare API 未初始化，无法获取股票列表")
            return None
        
        try:
            self._check_rate_limit()

            df = self._api.stock_basic(
                exchange='',
                list_status='L',
                fields='ts_code,name,industry,area,market'
            )

            if df is None or df.empty:
                return None

            df = df.copy()
            df['code'] = df['ts_code'].astype(str).str.split('.').str[0]

            if not hasattr(self, '_stock_name_cache'):
                self._stock_name_cache = {}
            for _, row in df.iterrows():
                self._stock_name_cache[row['code']] = row['name']

            logger.info(f"Tushare 获取股票列表成功: {len(df)} 条")
            return df[['code', 'name', 'industry', 'area', 'market']]

        except Exception as e:
            logger.warning(f"Tushare 获取股票列表失败: {e}")

        return None
    
    def get_realtime_quote(self, stock_code: str) -> Optional[UnifiedRealtimeQuote]:
        """
        获取实时行情

        策略：
        1. 优先尝试 Pro 接口（需要2000积分）：数据全，稳定性高
        2. 失败降级到旧版接口：门槛低，数据较少

        Args:
            stock_code: 股票代码

        Returns:
            UnifiedRealtimeQuote 对象，失败返回 None
        """
        if self._api is None:
            return None

        # HK stocks not supported by Tushare
        if _is_hk_market(stock_code):
            logger.debug(f"TushareFetcher 跳过港股实时行情 {stock_code}")
            return None

        normalized_code = normalize_stock_code(stock_code)

        from .realtime_types import (
            RealtimeSource,
            safe_float, safe_int
        )

        # 速率限制检查
        self._check_rate_limit()

        # 尝试 Pro 接口
        try:
            ts_code = self._convert_stock_code(stock_code)
            # 尝试调用 Pro 实时接口 (需要积分)
            df = self._api.quotation(ts_code=ts_code)

            if df is not None and not df.empty:
                row = df.iloc[0]
                logger.debug(f"Tushare Pro 实时行情获取成功: {stock_code}")

                return UnifiedRealtimeQuote(
                    code=normalized_code,
                    name=str(row.get('name', '')),
                    source=RealtimeSource.TUSHARE,
                    price=safe_float(row.get('price')),
                    change_pct=safe_float(row.get('pct_chg')),
                    change_amount=safe_float(row.get('change')),
                    volume=safe_int(row.get('vol')),
                    amount=safe_float(row.get('amount')),
                    high=safe_float(row.get('high')),
                    low=safe_float(row.get('low')),
                    open_price=safe_float(row.get('open')),
                    pre_close=safe_float(row.get('pre_close')),
                    turnover_rate=safe_float(row.get('turnover_ratio')),
                    volume_ratio=safe_float(row.get('volume_ratio')),
                    pe_ratio=safe_float(row.get('pe')),
                    pb_ratio=safe_float(row.get('pb')),
                    total_mv=safe_float(row.get('total_mv')),
                )
        except Exception as e:
            # 仅记录调试日志，不报错，继续尝试降级
            logger.debug(f"Tushare Pro 实时行情不可用 (可能是积分不足): {e}")

        # 降级：尝试旧版接口
        try:
            import tushare as ts

            symbol = self._get_legacy_realtime_symbol(stock_code)

            # 调用旧版实时接口 (ts.get_realtime_quotes)
            df = ts.get_realtime_quotes(symbol)

            if df is None or df.empty:
                return None

            row = df.iloc[0]

            # 计算涨跌幅
            price = safe_float(row['price'])
            pre_close = safe_float(row['pre_close'])
            change_pct = 0.0
            change_amount = 0.0

            if price and pre_close and pre_close > 0:
                change_amount = price - pre_close
                change_pct = (change_amount / pre_close) * 100

            # 构建统一对象
            return UnifiedRealtimeQuote(
                code=normalized_code,
                name=str(row['name']),
                source=RealtimeSource.TUSHARE,
                price=price,
                change_pct=round(change_pct, 2),
                change_amount=round(change_amount, 2),
                volume=safe_int(row['volume']) // 100,  # 转换为手
                amount=safe_float(row['amount']),
                high=safe_float(row['high']),
                low=safe_float(row['low']),
                open_price=safe_float(row['open']),
                pre_close=pre_close,
            )

        except Exception as e:
            logger.warning(f"Tushare (旧版) 获取实时行情失败 {stock_code}: {e}")
            return None

    def get_main_indices(self, region: str = "cn") -> Optional[List[dict]]:
        """
        获取主要指数实时行情 (Tushare Pro)，仅支持 A 股
        """
        if region != "cn":
            return None
        if self._api is None:
            return None

        from .realtime_types import safe_float

        # 指数映射：Tushare代码 -> 名称
        indices_map = {
            '000001.SH': '上证指数',
            '399001.SZ': '深证成指',
            '399006.SZ': '创业板指',
            '000688.SH': '科创50',
            '000016.SH': '上证50',
            '000300.SH': '沪深300',
        }

        try:
            self._check_rate_limit()

            # Tushare index_daily 获取历史数据，实时数据需用其他接口或估算
            # 由于 Tushare 免费用户可能无法获取指数实时行情，这里作为备选
            # 使用 index_daily 获取最近交易日数据

            end_date = datetime.now().strftime('%Y%m%d')
            start_date = (datetime.now() - pd.Timedelta(days=5)).strftime('%Y%m%d')

            results = []

            # 批量获取所有指数数据
            for ts_code, name in indices_map.items():
                try:
                    df = self._api.index_daily(ts_code=ts_code, start_date=start_date, end_date=end_date)
                    if df is not None and not df.empty:
                        row = df.iloc[0] # 最新一天

                        current = safe_float(row['close'])
                        prev_close = safe_float(row['pre_close'])

                        results.append({
                            'code': ts_code.split('.')[0], # 兼容 sh000001 格式需转换，这里保持纯数字
                            'name': name,
                            'current': current,
                            'change': safe_float(row['change']),
                            'change_pct': safe_float(row['pct_chg']),
                            'open': safe_float(row['open']),
                            'high': safe_float(row['high']),
                            'low': safe_float(row['low']),
                            'prev_close': prev_close,
                            'volume': safe_float(row['vol']),
                            'amount': safe_float(row['amount']) * 1000, # 千元转元
                            'amplitude': 0.0 # Tushare index_daily 不直接返回振幅
                        })
                except Exception as e:
                    logger.debug(f"Tushare 获取指数 {name} 失败: {e}")
                    continue

            if results:
                return results
            else:
                logger.warning("[Tushare] 未获取到指数行情数据")

        except Exception as e:
            logger.error(f"[Tushare] 获取指数行情失败: {e}")

        return None

    def get_market_stats(self) -> Optional[dict]:
        """
        获取市场涨跌统计 (Tushare Pro)
        2000积分 每天访问该接口 ts.pro_api().rt_k 两次
        接口限制见：https://tushare.pro/document/1?doc_id=108
        """
        if self._api is None:
            return None

        try:
            logger.info("[Tushare] ts.pro_api() 获取市场统计...")
            
            # 获取当前中国时间，判断是否在交易时间内
            china_now = self._get_china_now()
            current_clock = china_now.strftime("%H:%M")
            current_date = china_now.strftime("%Y%m%d")

            trade_dates = self._get_trade_dates(current_date)
            if not trade_dates:
                return None

            if current_date in trade_dates:
                if current_clock < '09:30' or current_clock > '16:30':
                    use_realtime = False
                else:
                    use_realtime = True
            else:
                use_realtime = False

            # 若实盘的时候使用 则使用其他可以实盘获取的数据源 akshare、efinance
            if use_realtime:
                try:
                    df = self._call_api_with_rate_limit("rt_k", ts_code='3*.SZ,6*.SH,0*.SZ,92*.BJ')
                    if df is not None and not df.empty:
                        return self._calc_market_stats(df)
                    
                except Exception as e:
                    logger.error(f"[Tushare] ts.pro_api().rt_k 尝试获取实时数据失败: {e}")
                    return None
            else:

                if current_date not in trade_dates:
                    last_date = self._pick_trade_date(trade_dates, use_today=True)  # 拿最近的日期
                else:
                    if current_clock < '09:30': 
                        last_date = self._pick_trade_date(trade_dates, use_today=False)  # 拿取前一天的数据
                    else:  # 即 '> 16:30'                  
                        last_date = self._pick_trade_date(trade_dates, use_today=True)  # 拿取当天的数据

                if last_date is None:
                    return None

                try:
                    df = self._call_api_with_rate_limit(
                        "daily",
                        ts_code='3*.SZ,6*.SH,0*.SZ,92*.BJ',
                        start_date=last_date,
                        end_date=last_date,
                    )
                    # 为防止不同接口返回的列名大小写不一致（例如 rt_k 返回小写，daily 返回大写），统一将列名转为小写
                    df.columns = [col.lower() for col in df.columns]

                    # 获取股票基础信息（包含代码和名称）
                    df_basic = self._call_api_with_rate_limit("stock_basic", fields='ts_code,name')
                    df = pd.merge(df, df_basic, on='ts_code', how='left')
                    # 将 daily的 amount 列的值乘以 1000 来和其他数据源保持一致
                    if 'amount' in df.columns:
                        df['amount'] = df['amount'] * 1000

                    if df is not None and not df.empty:
                        return self._calc_market_stats(df)
                except Exception as e:
                    logger.error(f"[Tushare] ts.pro_api().daily 获取数据失败: {e}")
                    

            
        except Exception as e:
            logger.error(f"[Tushare] 获取市场统计失败: {e}")

        return None
    
    def _calc_market_stats(
            self,
            df: pd.DataFrame,
            ) -> Optional[Dict[str, Any]]:
            """从行情 DataFrame 计算涨跌统计。"""
            import numpy as np

            df = df.copy()
            
            # 1. 提取基础比对数据：最新价、昨收
            # 兼容不同接口返回的列名 sina/em efinance tushare xtdata
            code_col = next((c for c in ['代码', '股票代码', 'ts_code','stock_code'] if c in df.columns), None)
            name_col = next((c for c in ['名称', '股票名称','name','name'] if c in df.columns), None)
            close_col = next((c for c in ['最新价', '最新价', 'close','lastPrice'] if c in df.columns), None)
            pre_close_col = next((c for c in ['昨收', '昨日收盘', 'pre_close','lastClose'] if c in df.columns), None)
            amount_col = next((c for c in ['成交额', '成交额', 'amount','amount'] if c in df.columns), None) 
            
            limit_up_count = 0
            limit_down_count = 0
            up_count = 0
            down_count = 0
            flat_count = 0

            for code, name, current_price, pre_close, amount in zip(
                df[code_col], df[name_col], df[close_col], df[pre_close_col], df[amount_col]
            ):
                
                # 停牌过滤 efinance 的停牌数据有时候会缺失价格显示为 '-'，em 显示为none
                if pd.isna(current_price) or pd.isna(pre_close) or current_price in ['-'] or pre_close in ['-'] or amount == 0:
                    continue
                
                # em、efinance 为str 需要转换为float
                current_price = float(current_price)
                pre_close = float(pre_close)
                
                # 获取去除前缀的纯数字代码
                pure_code = normalize_stock_code(str(code)) 

                # A. 确定每只股票的涨跌幅比例 (使用纯数字代码判断)
                if is_bse_code(pure_code): 
                    ratio = 0.30
                elif is_kc_cy_stock(pure_code): #pure_code.startswith(('688', '30')):
                    ratio = 0.20
                elif is_st_stock(name): #'ST' in str_name:
                    ratio = 0.05
                else:
                    ratio = 0.10

                # B. 严格按照 A 股规则计算涨跌停价：昨收 * (1 ± 比例) -> 四舍五入保留2位小数
                limit_up_price = np.floor(pre_close * (1 + ratio) * 100 + 0.5) / 100.0
                limit_down_price = np.floor(pre_close * (1 - ratio) * 100 + 0.5) / 100.0

                limit_up_price_Tolerance = round(abs(pre_close * (1 + ratio) - limit_up_price), 10)
                limit_down_price_Tolerance = round(abs(pre_close * (1 - ratio) - limit_down_price), 10)

                # C. 精确比对
                if current_price > 0 :
                    is_limit_up = (current_price > 0) and (abs(current_price - limit_up_price) <= limit_up_price_Tolerance)
                    is_limit_down = (current_price > 0) and (abs(current_price - limit_down_price) <= limit_down_price_Tolerance)

                    if is_limit_up:
                        limit_up_count += 1
                    if is_limit_down:
                        limit_down_count += 1

                    if current_price > pre_close:
                        up_count += 1
                    elif current_price < pre_close:
                        down_count += 1
                    else:
                        flat_count += 1
                    
            # 统计数量
            stats = {
                'up_count': up_count,
                'down_count': down_count,
                'flat_count': flat_count,
                'limit_up_count': limit_up_count,
                'limit_down_count': limit_down_count,
                'total_amount': 0.0,
            }
            
            # 成交额统计
            if amount_col and amount_col in df.columns:
                df[amount_col] = pd.to_numeric(df[amount_col], errors='coerce')
                stats['total_amount'] = (df[amount_col].sum() / 1e8)
                
            return stats

    def get_trade_time(self,early_time='09:30',late_time='16:30') -> Optional[str]:
        '''
        获取当前时间可以获得数据的开始时间日期

        Args:
                early_time: 默认 '09:30'
                late_time: 默认 '16:30'
                early_time-late_time 之间为使用上一个交易日数据的时间段，其他时间为使用当天数据的时间段
        Returns:
                start_date: 可以获得数据的开始日期
        '''
        china_now = self._get_china_now()
        china_date = china_now.strftime("%Y%m%d")
        china_clock = china_now.strftime("%H:%M")

        trade_dates = self._get_trade_dates(china_date)
        if not trade_dates:
            return None

        if china_date in trade_dates:
            if  early_time < china_clock < late_time: # 使用上一个交易日数据的时间段
                use_today = False
            else:
                use_today = True
        else:
            # 非交易日： today不在trade_dates中，trade_dates[0]就是最近交易日
            use_today = True

        start_date = self._pick_trade_date(trade_dates, use_today=use_today)
        if start_date is None:
            return None

        if not use_today:
            logger.info(f"[Tushare] 当前时间 {china_clock} 可能无法获取当天筹码分布，尝试获取前一个交易日的数据 {start_date}")

        return start_date
    
    def get_sector_rankings(self, n: int = 5) -> Optional[Tuple[list, list]]:
        """
        获取行业板块涨跌榜 (Tushare Pro)
        
        数据源优先级：
        1. 同花顺接口 (ts.pro_api().moneyflow_ind_ths)
        2. 东财接口 (ts.pro_api().moneyflow_ind_dc)
        注意：每个接口的行业分类和板块定义不同，会导致结果两者不一致
        """
        def _get_rank_top_n(df: pd.DataFrame, change_col: str, industry_name: str, n: int) -> Tuple[list, list]:
            df[change_col] = pd.to_numeric(df[change_col], errors='coerce')
            df = df.dropna(subset=[change_col])

            # 涨幅前n
            top = df.nlargest(n, change_col)
            top_sectors = [
                {'name': row[industry_name], 'change_pct': row[change_col]}
                for _, row in top.iterrows()
            ]

            bottom = df.nsmallest(n, change_col)
            bottom_sectors = [
                {'name': row[industry_name], 'change_pct': row[change_col]}
                for _, row in bottom.iterrows()
            ]
            return top_sectors, bottom_sectors

        # 15:30之后才有当天数据
        start_date = self.get_trade_time(early_time='00:00', late_time='15:30')
        if not start_date:
            return None

        # 优先同花顺接口
        logger.info("[Tushare] ts.pro_api().moneyflow_ind_ths 获取板块排行(同花顺)...")
        try:
            df = self._call_api_with_rate_limit("moneyflow_ind_ths", trade_date=start_date)
            if df is not None and not df.empty:
                change_col = 'pct_change'
                name = 'industry'
                if change_col in df.columns:
                    return _get_rank_top_n(df, change_col, name, n)
        except Exception as e:
            logger.warning(f"[Tushare] 获取同花顺行业板块涨跌榜失败: {e} 尝试东财接口")

        # 同花顺接口失败，降级尝试东财接口
        logger.info("[Tushare] ts.pro_api().moneyflow_ind_dc 获取板块排行(东财)...")
        try:
            df = self._call_api_with_rate_limit("moneyflow_ind_dc", trade_date=start_date)
            if df is not None and not df.empty:
                df = df[df['content_type'] == '行业']  # 过滤出行业板块
                change_col = 'pct_change'
                name = 'name'
                if change_col in df.columns:
                    return _get_rank_top_n(df, change_col, name, n)
        except Exception as e:
            logger.warning(f"[Tushare] 获取东财行业板块涨跌榜失败: {e}")
            return None
        
        # 获取为空或者接口调用失败，返回 None
        return None
    
    

    
    def get_chip_distribution(self, stock_code: str) -> Optional[ChipDistribution]:
        """
        获取筹码分布数据
        
        数据来源：ts.pro_api().cyq_chips()
        包含：获利比例、平均成本、筹码集中度
        
        注意：ETF/指数没有筹码分布数据，会直接返回 None；港股不支持，直接返回 None。
        5000积分以下每天访问15次,每小时访问5次
        
        Args:
            stock_code: 股票代码
            
        Returns:
            ChipDistribution 对象（最新交易日的数据），获取失败返回 None

        """
        if _is_us_code(stock_code):
            logger.warning(f"[Tushare] TushareFetcher 不支持美股 {stock_code} 的筹码分布")
            return None
        
        if _is_etf_code(stock_code):
            logger.warning(f"[Tushare] TushareFetcher 不支持 ETF {stock_code} 的筹码分布")
            return None

        if _is_hk_market(stock_code):
            logger.warning(f"[Tushare] TushareFetcher 不支持港股 {stock_code} 的筹码分布")
            return None
        
        try:
            # 19点之后才有当天数据
            start_date = self.get_trade_time(early_time='00:00', late_time='19:00') 
            if not start_date:
                return None

            ts_code = self._convert_stock_code(stock_code)

            df = self._call_api_with_rate_limit(
                "cyq_chips",
                ts_code=ts_code,
                start_date=start_date,
                end_date=start_date,
            )
            if df is not None and not df.empty:
                daily_df = self._call_api_with_rate_limit(
                    "daily",
                    ts_code=ts_code,
                    start_date=start_date,
                    end_date=start_date,
                )
                if daily_df is None or daily_df.empty:
                    return None
                current_price = daily_df.iloc[0]['close']
                metrics = self.compute_cyq_metrics(df, current_price)

                chip = ChipDistribution(
                    code=stock_code,
                    date=datetime.strptime(start_date, '%Y%m%d').strftime('%Y-%m-%d'),
                    profit_ratio=metrics['获利比例'],
                    avg_cost=metrics['平均成本'],
                    cost_90_low=metrics['90成本-低'],
                    cost_90_high=metrics['90成本-高'],
                    concentration_90=metrics['90集中度'],
                    cost_70_low=metrics['70成本-低'],
                    cost_70_high=metrics['70成本-高'],
                    concentration_70=metrics['70集中度'],
                )
                
                logger.info(f"[筹码分布] {stock_code} 日期={chip.date}: 获利比例={chip.profit_ratio:.1%}, "
                        f"平均成本={chip.avg_cost}, 90%集中度={chip.concentration_90:.2%}, "
                        f"70%集中度={chip.concentration_70:.2%}")
                return chip

        except Exception as e:
            logger.warning(f"[Tushare] 获取筹码分布失败 {stock_code}: {e}")
            return None

    def compute_cyq_metrics(self, df: pd.DataFrame, current_price: float) -> dict:
        """
        基于 Tushare 的筹码分布明细表 (cyq_chips) 计算常用筹码指标  
        :param df: 包含 'price' 和 'percent' 列的 DataFrame  
        :param current_price: 股票当天的当前价/收盘价 (用于计算获利比例)  
        :return: 包含各项筹码指标的字典  
        """
        import numpy as np
        # 1. 确保按价格从小到大排序 (Tushare 返回的数据往往是纯倒序的)
        df_sorted = df.sort_values(by='price', ascending=True).reset_index(drop=True)

        # 2. 防止原始数据 percent 总和产生浮点数误差，归一化到 100%
        total_percent = df_sorted['percent'].sum()

        df_sorted['norm_percent'] = df_sorted['percent'] / total_percent * 100

        # 3. 计算筹码的累积分布
        df_sorted['cumsum'] = df_sorted['norm_percent'].cumsum()

        # --- 获利比例 ---
        # 所有价格 <= 当前价的筹码之和
        winner_rate = df_sorted[df_sorted['price'] <= current_price]['norm_percent'].sum()

        # --- 平均成本 ---
        # 价格的加权平均值
        avg_cost = np.average(df_sorted['price'], weights=df_sorted['norm_percent'])

        # --- 辅助函数：求指定累积比例处的价格 ---
        def get_percentile_price(target_pct):
            # 寻找累积求和第一次大于等于目标百分比的行索引
            idx = df_sorted['cumsum'].searchsorted(target_pct)
            idx = min(idx, len(df_sorted) - 1) # 防止越界
            return df_sorted.loc[idx, 'price']

        # --- 90% 成本区与集中度 ---
        # 去头去尾各 5%
        cost_90_low = get_percentile_price(5)
        cost_90_high = get_percentile_price(95)
        if (cost_90_high + cost_90_low) != 0:
            concentration_90 = (cost_90_high - cost_90_low) / (cost_90_high + cost_90_low) * 100
        else:
            concentration_90 = 0.0
            
        # --- 70% 成本区与集中度 ---
        # 去头去尾各 15%
        cost_70_low = get_percentile_price(15)
        cost_70_high = get_percentile_price(85)
        if (cost_70_high + cost_70_low) != 0:
            concentration_70 = (cost_70_high - cost_70_low) / (cost_70_high + cost_70_low) * 100
        else:
            concentration_70 = 0.0

        # 返回格式化结果
        return {
            "获利比例": round(winner_rate/100, 4), # /100 与akshare保持一致，返回小数格式
            "平均成本": round(avg_cost, 4),
            "90成本-低": round(cost_90_low, 4),
            "90成本-高": round(cost_90_high, 4),
            "90集中度": round(concentration_90/100, 4),
            "70成本-低": round(cost_70_low, 4),
            "70成本-高": round(cost_70_high, 4),
            "70集中度": round(concentration_70/100, 4)
        }

    # ═══════════════════════════════════════════════════════════════
    # ETF / Index valuation methods (P0)
    # ═══════════════════════════════════════════════════════════════

    @staticmethod
    def _pad_hk_code(code: str) -> str:
        """港股代码补零: '0700.HK' → '00700.HK'"""
        if '.HK' in code:
            num = code.replace('.HK', '')
            return num.zfill(5) + '.HK'
        return code

    @staticmethod
    def _classify_stock_market(ts_code: str) -> str:
        """分类股票市场: A / HK / UNKNOWN"""
        if ts_code.endswith('.HK'):
            return 'HK'
        if any(ts_code.endswith(s) for s in ('.SH', '.SZ', '.BJ')):
            return 'A'
        return 'UNKNOWN'

    def resolve_etf_index(self, etf_code: str) -> Optional[Tuple[str, str, str]]:
        """
        Resolve ETF code to underlying index via etf_basic API.

        Returns: (index_code, index_name, etf_type) or None
        Example: resolve_etf_index('510050') → ('000016.SH', '上证50', '指数基金')
        """
        if self._api is None:
            return None

        ts_code = self._convert_stock_code(etf_code)
        cache_key = ts_code
        if cache_key in self._etf_index_cache:
            return self._etf_index_cache[cache_key]

        try:
            self._check_rate_limit()
            df = self._api.etf_basic(ts_code=ts_code)
            if df is not None and len(df) > 0:
                row = df.iloc[0]
                idx_code = row.get('index_code', '')
                idx_name = row.get('index_name', '')
                etf_type = row.get('etf_type', '')
                if idx_code:
                    result = (idx_code, idx_name, etf_type)
                    self._etf_index_cache[cache_key] = result
                    logger.info(f"[ETF估值] {etf_code} → {idx_code} ({idx_name})")
                    return result
        except Exception as e:
            logger.warning(f"[ETF估值] resolve_etf_index 失败 {etf_code}: {e}")

        return None

    def get_index_daily_data(
        self,
        index_code: str,
        start_date: str,
        end_date: str,
    ) -> Optional[pd.DataFrame]:
        """
        Fetch index daily OHLCV from Tushare index_daily API.

        Used for ETF volume enrichment: replaces ETF's own trading volume
        with the underlying index's volume for accurate technical analysis.

        Args:
            index_code: Index ts_code, e.g. '000016.SH'
            start_date: Start date in YYYY-MM-DD format
            end_date: End date in YYYY-MM-DD format

        Returns:
            DataFrame with STANDARD_COLUMNS, or None on failure.
            Volume in shares (converted from 手 * 100).
            Amount in yuan (converted from 千元 * 1000).
        """
        if self._api is None:
            logger.warning("[ETF成交量] Tushare API 未初始化，无法获取指数日线")
            return None

        try:
            self._check_rate_limit()

            ts_start = start_date.replace('-', '')
            ts_end = end_date.replace('-', '')

            logger.debug(
                "[ETF成交量] 调用 index_daily(ts_code=%s, start=%s, end=%s)",
                index_code, ts_start, ts_end,
            )

            df = self._api.index_daily(
                ts_code=index_code,
                start_date=ts_start,
                end_date=ts_end,
            )

            if df is None or df.empty:
                logger.warning("[ETF成交量] index_daily 返回空: %s", index_code)
                return None

            df = df.copy()

            column_mapping = {
                'trade_date': 'date',
                'vol': 'volume',
            }
            df = df.rename(columns=column_mapping)

            if 'date' in df.columns:
                df['date'] = pd.to_datetime(df['date'], format='%Y%m%d')

            if 'volume' in df.columns:
                df['volume'] = df['volume'] * 100
            if 'amount' in df.columns:
                df['amount'] = df['amount'] * 1000

            df['code'] = index_code

            keep_cols = ['code'] + STANDARD_COLUMNS
            existing_cols = [c for c in keep_cols if c in df.columns]
            df = df[existing_cols]

            df = df.sort_values('date', ascending=True).reset_index(drop=True)

            logger.info(
                "[ETF成交量] index_daily 获取成功: %s, rows=%d, range=%s~%s",
                index_code, len(df),
                str(df['date'].min().date()), str(df['date'].max().date()),
            )
            return df

        except Exception as e:
            logger.warning("[ETF成交量] index_daily 获取失败 %s: %s", index_code, e)
            return None

    def get_index_dailybasic(
        self,
        index_code: str,
        trade_date: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        """
        Fetch latest index daily basic data from Tushare index_dailybasic API.

        Returns index-level fundamental metrics: turnover_rate, PE, PB, market cap.

        Args:
            index_code: Index ts_code, e.g. '000016.SH'
            trade_date: Trade date in YYYYMMDD format, defaults to latest available

        Returns:
            Dict with keys: trade_date, turnover_rate, turnover_rate_f,
            pe, pe_ttm, pb, total_mv, float_mv, or None on failure.
        """
        if self._api is None:
            logger.warning("[ETF成交量] Tushare API 未初始化，无法获取指数日常指标")
            return None

        from .realtime_types import safe_float

        try:
            self._check_rate_limit()

            kwargs = {"ts_code": index_code}
            if trade_date:
                kwargs["trade_date"] = trade_date

            logger.debug(
                "[ETF成交量] 调用 index_dailybasic(ts_code=%s, trade_date=%s)",
                index_code, trade_date or "latest",
            )

            df = self._api.index_dailybasic(**kwargs)

            if df is None or df.empty:
                logger.warning("[ETF成交量] index_dailybasic 返回空: %s", index_code)
                return None

            row = df.sort_values("trade_date", ascending=False).iloc[0]

            result = {
                "trade_date": str(row.get("trade_date", "")),
                "turnover_rate": safe_float(row.get("turnover_rate")),
                "turnover_rate_f": safe_float(row.get("turnover_rate_f")),
                "pe": safe_float(row.get("pe")),
                "pe_ttm": safe_float(row.get("pe_ttm")),
                "pb": safe_float(row.get("pb")),
                "total_mv": safe_float(row.get("total_mv")),
                "float_mv": safe_float(row.get("float_mv")),
            }

            logger.info(
                "[ETF成交量] index_dailybasic 获取成功: %s, turnover_rate_f=%.2f%%, "
                "PE_TTM=%.2f, PB=%.2f",
                index_code,
                result["turnover_rate_f"] or 0,
                result["pe_ttm"] or 0,
                result["pb"] or 0,
            )
            return result

        except Exception as e:
            logger.warning("[ETF成交量] index_dailybasic 获取失败 %s: %s", index_code, e)
            return None

    def get_index_weights(self, index_code: str) -> Optional[pd.DataFrame]:
        """
        Fetch all historical weight snapshots for an index via index_weight API.

        Returns DataFrame with columns: ts_code, trade_date, weight, w, w_pct, is_hk
        HK codes are padded to 5-digit format.
        """
        if self._api is None:
            return None

        try:
            self._check_rate_limit()
            df = self._api.index_weight(index_code=index_code)
            if df is None or len(df) == 0:
                logger.warning(f"[ETF估值] index_weight 返回空: {index_code}")
                return None

            df = df.rename(columns={'con_code': 'ts_code'})
            df['w_pct'] = df['weight']
            df['w'] = df['w_pct'] / 100.0

            df['is_hk'] = df['ts_code'].apply(lambda c: c.endswith('.HK'))
            df.loc[df['is_hk'], 'ts_code'] = df.loc[df['is_hk'], 'ts_code'].apply(self._pad_hk_code)

            logger.info(f"[ETF估值] {index_code}: {len(df)}条权重记录, "
                        f"{df['trade_date'].nunique()}个快照, "
                        f"{df['ts_code'].nunique()}只成分股")
            return df
        except Exception as e:
            logger.warning(f"[ETF估值] get_index_weights 失败 {index_code}: {e}")
            return None

    def get_etf_portfolio_weights(self, etf_ts_code: str) -> Optional[pd.DataFrame]:
        """
        Fallback: use fund_portfolio API to get ETF holdings as pseudo weights.

        For HK indices where index_weight returns empty (e.g. HSSCITI.HI),
        the ETF's own holdings serve as the constituent list.

        Returns DataFrame with columns: ts_code, trade_date, weight, w, w_pct, is_hk
        (compatible with get_index_weights output format)
        """
        if self._api is None:
            return None

        try:
            self._check_rate_limit()
            df = self._api.fund_portfolio(ts_code=etf_ts_code)
            if df is None or len(df) == 0:
                logger.warning(f"[ETF估值] fund_portfolio 返回空: {etf_ts_code}")
                return None

            # fund_portfolio columns: ts_code(ETF code), end_date, symbol, name, stk_mkv_ratio
            # Convert to index_weight-compatible format
            # Drop ETF's own ts_code to avoid column conflict, then use symbol as stock code
            df = df.drop(columns=['ts_code', 'name'], errors='ignore')
            df = df.rename(columns={'end_date': 'trade_date'})

            # Convert stock symbols to proper ts_code format
            def _normalize_symbol(sym) -> str:
                sym = str(sym).strip().upper()
                if '.HK' in sym:
                    return self._pad_hk_code(sym)
                if sym.endswith('.SH') or sym.endswith('.SZ') or sym.endswith('.BJ'):
                    return sym
                if sym.startswith('6'):
                    return sym + '.SH'
                if sym.startswith(('0', '3')):
                    return sym + '.SZ'
                if sym.startswith(('8', '4')):
                    return sym + '.BJ'
                if sym.isdigit() and len(sym) <= 5:
                    if len(sym) <= 4:
                        return self._pad_hk_code(sym + '.HK')
                    return sym + '.HK'
                return sym

            df['ts_code'] = df['symbol'].apply(_normalize_symbol)
            df['weight'] = pd.to_numeric(df['stk_mkv_ratio'], errors='coerce')
            df = df.dropna(subset=['weight'])
            if len(df) == 0:
                logger.warning(f"[ETF估值] fund_portfolio 无有效权重: {etf_ts_code}")
                return None

            df['w_pct'] = df['weight']
            df['w'] = df['w_pct'] / 100.0
            df['is_hk'] = df['ts_code'].apply(lambda c: c.endswith('.HK'))
            df.loc[df['is_hk'], 'ts_code'] = df.loc[df['is_hk'], 'ts_code'].apply(self._pad_hk_code)

            logger.info(
                f"[ETF估值] fund_portfolio {etf_ts_code}: {len(df)}条持仓记录, "
                f"{df['trade_date'].nunique()}个报告期, "
                f"{df['ts_code'].nunique()}只成分股"
            )
            return df
        except Exception as e:
            logger.warning(f"[ETF估值] get_etf_portfolio_weights 失败 {etf_ts_code}: {e}")
            return None

    def get_stock_daily_basic(
        self, ts_code: str, start_date: str, end_date: str
    ) -> Optional[pd.DataFrame]:
        """
        Fetch daily_basic data for a single stock.

        Fields: ts_code, trade_date, pe_ttm, pb, ps_ttm, total_mv, close
        """
        if self._api is None:
            return None

        try:
            self._check_rate_limit()
            df = self._api.daily_basic(
                ts_code=ts_code,
                start_date=start_date,
                end_date=end_date,
                fields='ts_code,trade_date,pe_ttm,pb,ps_ttm,total_mv,close,volume_ratio,turnover_rate',
            )
            return df
        except Exception as e:
            logger.debug(f"[ETF估值] daily_basic 失败 {ts_code}: {e}")
            return None

    def get_stock_income(self, ts_code: str) -> Optional[pd.DataFrame]:
        """
        Fetch income statement for a single A-share stock.

        Fields: ts_code, end_date, n_income, total_revenue
        """
        if self._api is None:
            return None

        try:
            self._check_rate_limit()
            df = self._api.income(ts_code=ts_code)
            return df
        except Exception as e:
            logger.debug(f"[ETF估值] income 失败 {ts_code}: {e}")
            return None

    def get_stock_balancesheet(self, ts_code: str) -> Optional[pd.DataFrame]:
        """
        Fetch balance sheet for a single stock.

        Fields: ts_code, end_date, total_hldr_eqy_exc_min_int
        """
        if self._api is None:
            return None

        try:
            self._check_rate_limit()
            df = self._api.balancesheet(ts_code=ts_code)
            return df
        except Exception as e:
            logger.debug(f"[ETF估值] balancesheet 失败 {ts_code}: {e}")
            return None

    def batch_get_stock_daily_basic(
        self,
        ts_codes: List[str],
        start_date: str,
        end_date: str,
        max_workers: int = 8,
    ) -> pd.DataFrame:
        """Batch daily_basic fetch by date range (no ts_code) — one call per year.

        Tushare daily_basic returns ALL stocks per date when ts_code is omitted,
        up to 6000 rows per request. Splitting by year keeps each call well under
        the limit (~5300 A-shares × 1 year ≈ 1200 trading days would be ~5 calls).

        Falls back to per-stock thread-parallel if batch mode fails.
        """
        if self._api is None or not ts_codes:
            return pd.DataFrame()

        slots_before = self._daily_basic_sem._value
        if slots_before == 0:
            logger.debug("[ETF估值] daily_basic 信号量已满 (0/%d)，等待中...",
                         self._daily_basic_sem._initial_value)
        with self._daily_basic_sem:
            slots = self._daily_basic_sem._value
            logger.debug("[ETF估值] daily_basic 信号量获取成功 (剩余 %d/%d)，进入批量获取",
                         slots, self._daily_basic_sem._initial_value)
            # Try batch-by-year approach first
            try:
                all_dfs: List[pd.DataFrame] = []
                ts_codes_set = set(ts_codes)

                # Split date range into year segments to stay under 6000-row limit
                start_y = int(start_date[:4])
                end_y = int(end_date[:4])
                for y in range(start_y, end_y + 1):
                    y_start = f'{y}0101' if y > start_y else start_date
                    y_end = f'{y}1231' if y < end_y else end_date
                    try:
                        self._check_rate_limit()
                        df = self._api.daily_basic(start_date=y_start, end_date=y_end,
                                                   fields='ts_code,trade_date,pe_ttm,pb,ps_ttm,total_mv,'
                                                          'circ_mv,turnover_rate,volume_ratio,close')
                        if df is not None and len(df) > 0:
                            # Filter to only the stocks we need
                            df = df[df['ts_code'].isin(ts_codes_set)]
                            if len(df) > 0:
                                all_dfs.append(df)
                    except Exception:
                        # If a year segment fails, fall through to per-stock fallback
                        all_dfs = []
                        break

                if all_dfs:
                    result = pd.concat(all_dfs, ignore_index=True)
                    logger.debug(
                        f"[ETF估值] daily_basic 批量获取: {len(result)}条, "
                        f"{len(result['ts_code'].unique())}只股票, "
                        f"API调用={end_y - start_y + 1}次"
                    )
                    return result
            except Exception:
                pass

        # Fallback: per-stock thread-parallel (legacy)
        logger.debug(f"[ETF估值] daily_basic 批量模式失败，回退到逐股获取")
        return self._batch_daily_basic_per_stock(ts_codes, start_date, end_date, max_workers)

    def _batch_daily_basic_per_stock(
        self,
        ts_codes: List[str],
        start_date: str,
        end_date: str,
        max_workers: int = 8,
    ) -> pd.DataFrame:
        """Thread-parallel daily_basic fetch with rate limiting (legacy fallback)."""
        if self._api is None or not ts_codes:
            return pd.DataFrame()

        results: List[pd.DataFrame] = []
        success_count = [0]
        lock = threading.Lock()

        def _fetch_one(code: str) -> None:
            df = self.get_stock_daily_basic(code, start_date, end_date)
            if df is not None and len(df) > 0:
                with lock:
                    results.append(df)
                    success_count[0] += 1

        with ThreadPoolExecutor(max_workers=min(max_workers, len(ts_codes))) as executor:
            futures = {executor.submit(_fetch_one, c): c for c in ts_codes}
            done = 0
            for future in as_completed(futures):
                done += 1
                if done % 20 == 0 or done == len(ts_codes):
                    logger.debug(f"[ETF估值] daily_basic {done}/{len(ts_codes)} ({success_count[0]}成功)")

        return pd.concat(results, ignore_index=True) if results else pd.DataFrame()

    def batch_get_stock_income(
        self, ts_codes: List[str], max_workers: int = 8
    ) -> pd.DataFrame:
        """Thread-parallel income fetch."""
        if self._api is None or not ts_codes:
            return pd.DataFrame()

        results: List[pd.DataFrame] = []
        success_count = [0]
        lock = threading.Lock()

        def _fetch_one(code: str) -> None:
            df = self.get_stock_income(code)
            if df is not None and len(df) > 0:
                with lock:
                    results.append(df)
                    success_count[0] += 1

        with ThreadPoolExecutor(max_workers=min(max_workers, len(ts_codes))) as executor:
            futures = {executor.submit(_fetch_one, c): c for c in ts_codes}
            done = 0
            for future in as_completed(futures):
                done += 1
                if done % 20 == 0 or done == len(ts_codes):
                    logger.debug(f"[ETF估值] income {done}/{len(ts_codes)} ({success_count[0]}成功)")

        return pd.concat(results, ignore_index=True) if results else pd.DataFrame()

    def batch_get_stock_balancesheet(
        self, ts_codes: List[str], max_workers: int = 8
    ) -> pd.DataFrame:
        """Thread-parallel balancesheet fetch (legacy, prefer fetch_balancesheet_vip_for_periods)."""
        if self._api is None or not ts_codes:
            return pd.DataFrame()

        results: List[pd.DataFrame] = []
        success_count = [0]
        lock = threading.Lock()

        def _fetch_one(code: str) -> None:
            df = self.get_stock_balancesheet(code)
            if df is not None and len(df) > 0:
                with lock:
                    results.append(df)
                    success_count[0] += 1

        with ThreadPoolExecutor(max_workers=min(max_workers, len(ts_codes))) as executor:
            futures = {executor.submit(_fetch_one, c): c for c in ts_codes}
            done = 0
            for future in as_completed(futures):
                done += 1
                if done % 20 == 0 or done == len(ts_codes):
                    logger.debug(f"[ETF估值] balancesheet {done}/{len(ts_codes)} ({success_count[0]}成功)")

        return pd.concat(results, ignore_index=True) if results else pd.DataFrame()

    # ── VIP 批量接口 (5000+ 积分) ───────────────────────────────────────
    # income_vip / balancesheet_vip: 按报告期一次性获取全市场A股财务数据
    # 单次调用返回 ~6000+ 只股票，替代逐只查询，节省 ~93% API 调用

    INCOME_VIP_FIELDS = 'ts_code,end_date,report_type,n_income,total_revenue'
    BALANCESHEET_VIP_FIELDS = 'ts_code,end_date,report_type,total_hldr_eqy_exc_min_int'

    def fetch_income_vip_for_periods(
        self, periods: List[str], fields: str = ''
    ) -> pd.DataFrame:
        """通过 income_vip 按报告期批量获取全 A 股利润表。

        Args:
            periods: 报告期列表，如 ['20201231','20211231']
            fields: 字段列表，默认 INCOME_VIP_FIELDS

        Returns:
            合并后的 DataFrame，包含所有指定报告期的全市场数据
        """
        if self._api is None or not periods:
            return pd.DataFrame()
        if not fields:
            fields = self.INCOME_VIP_FIELDS

        results = []
        for period in sorted(periods):
            try:
                self._check_rate_limit()
                df = self._api.income_vip(period=period, fields=fields)
                if df is not None and len(df) > 0:
                    results.append(df)
                    logger.debug(f"[ETF估值] income_vip({period}): {len(df)} stocks")
                else:
                    logger.warning(f"[ETF估值] income_vip({period}): 返回空")
            except Exception as e:
                logger.warning(f"[ETF估值] income_vip({period}) 失败: {e}")

        return pd.concat(results, ignore_index=True) if results else pd.DataFrame()

    def fetch_balancesheet_vip_for_periods(
        self, periods: List[str], fields: str = ''
    ) -> pd.DataFrame:
        """通过 balancesheet_vip 按报告期批量获取全 A 股资产负债表。

        Args:
            periods: 报告期列表，如 ['20201231','20211231']
            fields: 字段列表，默认 BALANCESHEET_VIP_FIELDS

        Returns:
            合并后的 DataFrame，包含所有指定报告期的全市场数据
        """
        if self._api is None or not periods:
            return pd.DataFrame()
        if not fields:
            fields = self.BALANCESHEET_VIP_FIELDS

        results = []
        for period in sorted(periods):
            try:
                self._check_rate_limit()
                df = self._api.balancesheet_vip(period=period, fields=fields)
                if df is not None and len(df) > 0:
                    results.append(df)
                    logger.debug(f"[ETF估值] balancesheet_vip({period}): {len(df)} stocks")
                else:
                    logger.warning(f"[ETF估值] balancesheet_vip({period}): 返回空")
            except Exception as e:
                logger.warning(f"[ETF估值] balancesheet_vip({period}) 失败: {e}")

        return pd.concat(results, ignore_index=True) if results else pd.DataFrame()

    # ------------------------------------------------------------------
    #  Tushare-native fundamental data (replace akshare/efinance fallbacks)
    # ------------------------------------------------------------------

    def get_belong_board(self, stock_code: str) -> Optional[pd.DataFrame]:
        """
        获取股票所属板块（同花顺概念/行业分类）。

        API: ths_member — 同花顺概念板块成分
        备选: dc_member — 东方财富概念成分
        """
        if self._api is None:
            return None
        try:
            ts_code = self._convert_stock_code(stock_code)
            self._check_rate_limit()
            try:
                df = self._api.ths_member(ts_code=ts_code)
                if df is not None and not df.empty:
                    result = pd.DataFrame()
                    result['板块名称'] = df['ths_index_name'] if 'ths_index_name' in df.columns else df.get('ths_index_type', pd.Series(dtype=str))
                    result['板块代码'] = df.get('ths_index_code', pd.Series(dtype=str))
                    result['板块类型'] = df.get('ths_index_type', pd.Series(dtype=str))
                    logger.debug(f"Tushare ths_member 成功: {stock_code} → {len(result)} 个板块")
                    return result
            except Exception:
                self._release_rate_limit_slot()
                raise
        except Exception as e:
            logger.debug(f"Tushare ths_member 失败, 尝试 dc_member: {e}")

        try:
            self._check_rate_limit()
            try:
                df = self._api.dc_member(ts_code=ts_code)
                if df is not None and not df.empty:
                    result = pd.DataFrame()
                    result['板块名称'] = df.get('concept_name', df.get('concept', pd.Series(dtype=str)))
                    result['板块代码'] = df.get('concept_code', pd.Series(dtype=str))
                    result['板块类型'] = '东财概念'
                    logger.debug(f"Tushare dc_member 成功: {stock_code} → {len(result)} 个板块")
                    return result
            except Exception:
                self._release_rate_limit_slot()
                raise
        except Exception as e:
            logger.debug(f"Tushare dc_member 失败: {e}")
            return None

        return None

    def get_capital_flow(self, stock_code: str, top_n: int = 5) -> Dict[str, Any]:
        """
        获取个股资金流向 + 行业资金流向排名。

        API: moneyflow (个股每日资金流向) + moneyflow_ind_ths (行业资金流向)
        """
        result: Dict[str, Any] = {
            "status": "not_supported",
            "stock_flow": {},
            "sector_rankings": {"top": [], "bottom": []},
            "source_chain": [],
            "errors": [],
        }

        if self._api is None:
            return result

        # --- 个股资金流向 ---
        try:
            ts_code = self._convert_stock_code(stock_code)
            self._check_rate_limit()
            end_date = datetime.now().strftime('%Y%m%d')
            start_date = (datetime.now() - timedelta(days=20)).strftime('%Y%m%d')
            df = self._api.moneyflow(ts_code=ts_code, start_date=start_date, end_date=end_date)

            if df is not None and not df.empty:
                df = df.sort_values('trade_date')
                latest = df.iloc[-1]
                net_mf_amount = float(latest.get('net_mf_amount', 0) or 0)
                # 5日主力累计净流入
                last_5 = df.tail(5)
                inflow_5d = float(last_5['net_mf_amount'].astype(float).sum())
                # 10日主力累计净流入
                last_10 = df.tail(10)
                inflow_10d = float(last_10['net_mf_amount'].astype(float).sum())

                result["stock_flow"] = {
                    "main_net_inflow": net_mf_amount,
                    "inflow_5d": inflow_5d,
                    "inflow_10d": inflow_10d,
                }
                result["source_chain"].append("capital_stock:tushare_moneyflow")
        except Exception as e:
            result["errors"].append(f"tushare moneyflow: {e}")

        # --- 行业资金流向排名 ---
        try:
            self._check_rate_limit()
            today_str = datetime.now().strftime('%Y%m%d')
            sector_df = self._api.moneyflow_ind_ths(trade_date=today_str)
            if sector_df is not None and not sector_df.empty:
                flow_col = next(
                    (c for c in sector_df.columns if 'net' in c.lower() or '净' in c),
                    None,
                )
                name_col = next(
                    (c for c in sector_df.columns if 'industry' in c.lower() or '行业' in c or 'name' in c.lower()),
                    None,
                )
                if flow_col and name_col:
                    work = sector_df[[name_col, flow_col]].copy()
                    work[flow_col] = pd.to_numeric(work[flow_col], errors='coerce')
                    work = work.dropna(subset=[flow_col])
                    top = work.nlargest(top_n, flow_col)
                    bot = work.nsmallest(top_n, flow_col)
                    result["sector_rankings"] = {
                        "top": [{"name": str(r[name_col]), "net_inflow": float(r[flow_col])} for _, r in top.iterrows()],
                        "bottom": [{"name": str(r[name_col]), "net_inflow": float(r[flow_col])} for _, r in bot.iterrows()],
                    }
                    result["source_chain"].append("capital_sector:tushare_moneyflow_ind_ths")
        except Exception as e:
            result["errors"].append(f"tushare moneyflow_ind_ths: {e}")

        has_content = bool(
            result["stock_flow"]
            or result["sector_rankings"]["top"]
            or result["sector_rankings"]["bottom"]
        )
        result["status"] = "ok" if has_content else "not_supported"
        return result

    def get_dragon_tiger_flag(
        self, stock_code: str, lookback_days: int = 20
    ) -> Dict[str, Any]:
        """
        检查股票是否在近期龙虎榜中。

        API: top_list — 龙虎榜每日交易明细
        """
        result: Dict[str, Any] = {
            "status": "not_supported",
            "is_on_list": False,
            "recent_count": 0,
            "latest_date": None,
            "source_chain": [],
            "errors": [],
        }

        if self._api is None:
            return result

        try:
            ts_code = self._convert_stock_code(stock_code)
            self._check_rate_limit()
            end_date = datetime.now().strftime('%Y%m%d')
            start_date = (datetime.now() - timedelta(days=max(1, lookback_days))).strftime('%Y%m%d')
            df = self._api.top_list(ts_code=ts_code, start_date=start_date, end_date=end_date)

            if df is not None and not df.empty:
                df = df.sort_values('trade_date')
                result["recent_count"] = len(df)
                result["is_on_list"] = len(df) > 0
                result["latest_date"] = str(df.iloc[-1].get('trade_date', ''))
                result["status"] = "ok"
                result["source_chain"].append("dragon_tiger:tushare_top_list")
            else:
                result["status"] = "ok"
                result["source_chain"].append("dragon_tiger:tushare_top_list")
        except Exception as e:
            result["errors"].append(f"tushare top_list: {e}")
            result["status"] = "partial"

        return result

    def get_stock_hk_fina_indicator(self, ts_code: str) -> Optional[pd.DataFrame]:
        """
        Fetch hk_fina_indicator for a single HK stock.

        Fields: ts_code, end_date, pe_ttm, pb_ttm, total_market_cap,
                operate_income, roe_yearly, eps_ttm, bps, etc.
        """
        if self._api is None:
            return None

        try:
            self._check_rate_limit()
            code_api = self._pad_hk_code(ts_code)
            df = self._api.hk_fina_indicator(ts_code=code_api)
            if df is not None and len(df) > 0:
                df['ts_code'] = code_api
            return df
        except Exception as e:
            logger.debug(f"[ETF估值] hk_fina_indicator 失败 {ts_code}: {e}")
            return None

    def batch_get_stock_hk_fina_indicator(
        self, ts_codes: List[str], max_workers: int = 6
    ) -> pd.DataFrame:
        """Thread-parallel hk_fina_indicator fetch for HK stocks."""
        if self._api is None or not ts_codes:
            return pd.DataFrame()

        results: List[pd.DataFrame] = []
        success_count = [0]
        lock = threading.Lock()

        def _fetch_one(code: str) -> None:
            df = self.get_stock_hk_fina_indicator(code)
            if df is not None and len(df) > 0:
                with lock:
                    results.append(df)
                    success_count[0] += 1

        with ThreadPoolExecutor(max_workers=min(max_workers, len(ts_codes))) as executor:
            futures = {executor.submit(_fetch_one, c): c for c in ts_codes}
            done = 0
            for future in as_completed(futures):
                done += 1
                if done % 10 == 0 or done == len(ts_codes):
                    logger.debug(f"[ETF估值] hk_fina {done}/{len(ts_codes)} ({success_count[0]}成功)")

        return pd.concat(results, ignore_index=True) if results else pd.DataFrame()



if __name__ == "__main__":
    # 测试代码
    logging.basicConfig(level=logging.DEBUG)
    
    fetcher = TushareFetcher()
    
    try:
        # 测试历史数据
        df = fetcher.get_daily_data('600519')  # 茅台
        print(f"获取成功，共 {len(df)} 条数据")
        print(df.tail())
        
        # 测试股票名称
        name = fetcher.get_stock_name('600519')
        print(f"股票名称: {name}")
        
    except Exception as e:
        print(f"获取失败: {e}")

    # 测试市场统计
    print("\n" + "=" * 50)
    print("Testing get_market_stats (tushare)")
    print("=" * 50)
    try:
        stats = fetcher.get_market_stats()
        if stats:
            print(f"Market Stats successfully computed:")
            print(f"Up: {stats['up_count']} (Limit Up: {stats['limit_up_count']})")
            print(f"Down: {stats['down_count']} (Limit Down: {stats['limit_down_count']})")
            print(f"Flat: {stats['flat_count']}")
            print(f"Total Amount: {stats['total_amount']:.2f} 亿 (Yi)")
        else:
            print("Failed to compute market stats.")
    except Exception as e:
        print(f"Failed to compute market stats: {e}")


    # 测试筹码分布数据
    print("\n" + "=" * 50)
    print("测试筹码分布数据获取")
    print("=" * 50)
    try:
        chip = fetcher.get_chip_distribution('600519')  # 茅台
    except Exception as e:
        print(f"[筹码分布] 获取失败: {e}")

    # 测试行业板块排名
    print("\n" + "=" * 50)
    print("测试行业板块排名获取")
    print("=" * 50)
    try:
        rankings = fetcher.get_sector_rankings(n=5)
        if rankings:
            top, bottom = rankings
            print("涨幅榜 Top 5:")
            for sector in top:
                print(f"{sector['name']}: {sector['change_pct']}%")
            print("\n跌幅榜 Top 5:")
            for sector in bottom:
                print(f"{sector['name']}: {sector['change_pct']}%")
        else:
            print("未获取到行业板块排名数据")
    except Exception as e:
        print(f"[行业板块排名] 获取失败: {e}")
