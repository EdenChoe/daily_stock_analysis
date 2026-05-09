# -*- coding: utf-8 -*-
"""Run single-stock analysis with timing profiling.
Simple version: logs + wall-clock timing at key stages."""
import os, sys, time, json
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from dotenv import load_dotenv
load_dotenv()
from src.config import setup_env
setup_env()

STOCK = "588790"

# Allow model override from command line: python profile_analysis.py deepseek/deepseek-v4-flash
if len(sys.argv) > 1:
    MODEL_OVERRIDE = sys.argv[1]
    os.environ["LITELLM_MODEL"] = MODEL_OVERRIDE
    os.environ["AGENT_LITELLM_MODEL"] = MODEL_OVERRIDE
    print(f"[profile] Model override: {MODEL_OVERRIDE}")

# -- Patch pipeline for timing --
import src.core.pipeline as pmod
_orig_analyze = pmod.StockAnalysisPipeline.analyze_stock
_orig_process = pmod.StockAnalysisPipeline.process_single_stock
_orig_run_backtest = pmod.StockAnalysisPipeline._run_strategy_backtest

_timings = {}

def _timed(key, func):
    def wrapper(*args, **kwargs):
        t0 = time.perf_counter()
        try:
            return func(*args, **kwargs)
        finally:
            _timings[key] = time.perf_counter() - t0
    return wrapper

pmod.StockAnalysisPipeline.analyze_stock = _timed("analyze_stock", _orig_analyze)
pmod.StockAnalysisPipeline.process_single_stock = _timed("process_single_stock", _orig_process)
pmod.StockAnalysisPipeline._run_strategy_backtest = _timed("strategy_backtest", _orig_run_backtest)

# -- Patch ETF valuation --
from src.services.etf_valuation_service import EtfValuationService
_orig_calc = EtfValuationService.calculate
def _timed_calc(self, *args, **kwargs):
    t0 = time.perf_counter()
    try:
        return _orig_calc(self, *args, **kwargs)
    finally:
        _timings["etf_valuation"] = time.perf_counter() - t0
EtfValuationService.calculate = _timed_calc

# -- Patch orchestrator stages --
import src.agent.orchestrator as orch
_orig_run_stage = orch.AgentOrchestrator._run_stage_agent
def _timed_run_stage(self, agent, ctx, progress_callback=None, timeout_seconds=None):
    t0 = time.perf_counter()
    name = agent.agent_name
    try:
        return _orig_run_stage(self, agent, ctx, progress_callback=progress_callback, timeout_seconds=timeout_seconds)
    finally:
        _timings[f"orch:{name}"] = time.perf_counter() - t0
orch.AgentOrchestrator._run_stage_agent = _timed_run_stage

# -- Run --
import logging
from src.config import get_config
from src.logging_config import setup_logging

config = get_config()
config.agent_mode = True
setup_logging(log_prefix="profile", debug=True, log_dir=config.log_dir)
logger = logging.getLogger("profile")

logger.info("="*60)
logger.info("PROFILE: %s | model=%s agent_model=%s arch=%s mode=%s",
    STOCK,
    os.getenv("LITELLM_MODEL","?"), os.getenv("AGENT_LITELLM_MODEL","?"),
    os.getenv("AGENT_ARCH","?"), os.getenv("AGENT_ORCHESTRATOR_MODE","?"))

t_total = time.perf_counter()

pipeline = pmod.StockAnalysisPipeline(
    config=config, max_workers=1,
    query_id="profile", query_source="cli", save_context_snapshot=False)

results = pipeline.run(stock_codes=[STOCK], dry_run=False, send_notification=False)

elapsed = time.perf_counter() - t_total
logger.info("TOTAL: %.1fs", elapsed)

# -- Report --
print("\n" + "="*70)
print(f" 耗时分析 — {STOCK}  ({os.getenv('LITELLM_MODEL','?')})")
print("="*70)
for k, v in sorted(_timings.items(), key=lambda x: x[1], reverse=True):
    pct = v/elapsed*100 if elapsed>0 else 0
    bar = "█"*int(pct/2)
    print(f"  {k:<40} {v:>7.1f}s ({pct:>5.1f}%) {bar}")
print("-"*70)
print(f"  {'TOTAL':<40} {elapsed:>7.1f}s")
print("="*70)

if results:
    r = results[0]
    print(f"\n  OK {r.name}({r.code}) score={r.sentiment_score} advice={r.operation_advice}")
    s = getattr(r, 'analysis_summary', '') or ''
    print(f"  summary: {s[:200]}...")
else:
    print("\n  ✗ No results")

# Save
out = {"stock":STOCK,"model":os.getenv("LITELLM_MODEL"),"elapsed":elapsed,"stages":_timings}
outdir = Path("reports/profile")
outdir.mkdir(parents=True,exist_ok=True)
ts = __import__('datetime').datetime.now().strftime("%Y%m%d_%H%M%S")
with open(outdir/f"profile_{STOCK}_{ts}.json","w",encoding="utf-8") as f:
    json.dump(out,f,ensure_ascii=False,indent=2,default=str)
print(f"\n  Saved: reports/profile/profile_{STOCK}_{ts}.json")
