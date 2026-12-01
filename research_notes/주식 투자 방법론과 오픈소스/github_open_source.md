# Open-source GitHub projects for algorithmic trading, backtesting, factor research, LLM financial analysis, and KIS API (status as of 2026-12)

Method note: GitHub's REST API was blocked from this sandbox, so star and fork counts were read from the GitHub repo pages with WebFetch on 2026-12-01 and are **approximate, rounded to GitHub's "k" display**. GitHub pages did not show last-commit dates in the fetched text, so **"last release" comes from the PyPI JSON API** (https://pypi.org/pypi/<pkg>/json, queried on 2026-12-01), which is a more reliable maintenance signal. arxiv.org was not reachable from this session.

## Master comparison table

Legend for the "KIS/US fit" column (fit for a Korean retail investor running a Python bot on US stocks through the KIS API): ★★★ = direct use; ★★ = useful as a research or offline component; ★ = marginal; ✗ = not applicable.

| Project | Repo URL | Stars (approx., 2026-12) | Latest PyPI release (date) | License | Lang | Main purpose | KIS/US fit |
|---|---|---|---|---|---|---|---|
| backtrader | https://github.com/mementum/backtrader | ~23.8k | 1.9.78.123 (2023-04-19). Last commit 2023-04-19 | GPL-3.0 | Python | Event-driven backtest and live trading | ★ (unmaintained) |
| vectorbt (OSS) | https://github.com/polakowo/vectorbt | ~10.0k | 1.2.2 (2026-11-28). Frequent releases | Apache-2.0 + Commons Clause | Python (Numba, Rust engine) | Vectorized backtesting and parameter sweeps | ★★★ research |
| vectorbt PRO | https://vectorbt.pro (private repo) | n/a (private) | n/a (not on PyPI) | Proprietary, paid | Python | Superset of vectorbt | ★★ (cost) |
| zipline-reloaded | https://github.com/stefan-jansen/zipline-reloaded | ~2.0k | 3.2.1 (2026-10-25) | Apache-2.0 | Python | Quantopian-style pipeline backtester | ★★ (maintenance mode) |
| QuantConnect Lean | https://github.com/QuantConnect/Lean | ~22.8k | `lean` CLI 1.0.234 (2026-11-18) | Apache-2.0 | C# + Python | Professional event-driven engine, backtest and live | ★★ (no KIS brokerage; used inside the KIS repo's backtester) |
| backtesting.py | https://github.com/kernc/backtesting.py | ~9.3k | 0.6.6 (2026-07-22) | AGPL-3.0 | Python | Simple single-instrument backtests with optimizer | ★★ quick prototyping |
| bt | https://github.com/pmorissette/bt | ~3.0k | 1.4.1 (2026-10-10) | MIT | Python | Allocation and rebalancing strategy backtests | ★★★ for ETF/asset allocation |
| nautilus_trader | https://github.com/nautechsystems/nautilus_trader | ~32.0k | 1.231.0 (2026-08-02). v2 in RC | LGPL-3.0 | Rust core + Python | High-performance backtest and live trading, IB adapter | ★ (no KIS adapter; heavy) |
| freqtrade | https://github.com/freqtrade/freqtrade | ~57.4k | 2026.11 (2026-11-30) | GPL-3.0 (license not shown on fetched page; GPL per project's known LICENSE, verify) | Python | Crypto trading bot | ✗ (crypto only) |
| Jesse | https://github.com/jesse-ai/jesse | ~8.9k | 3.7.2 (2026-11-30) | MIT | Python | Crypto bot (Alpaca/stock topics listed) | ✗/★ |
| Microsoft qlib | https://github.com/microsoft/qlib | ~50.7k | pyqlib 0.9.7 (2025-08-15) | MIT | Python | ML quant research platform, Alpha158/360 factors, RD-Agent | ★★ factor/ML research |
| FinRL | https://github.com/AI4Finance-Foundation/FinRL | ~17.2k | finrl 0.3.7 (2024-04-12) | MIT (+ trademark) | Python | Deep RL trading research | ★ (educational) |
| TensorTrade | https://github.com/tensortrade-org/tensortrade | ~7.4k | 1.0.4 (2026-02-06) | Apache-2.0 | Python | RL trading environments | ★ |
| alphalens-reloaded | https://github.com/stefan-jansen/alphalens-reloaded | ~0.7k | 0.5.1 (2026-10-26) | Apache-2.0 | Python | Factor IC, quantile, and turnover tear sheets | ★★★ factor validation |
| pyfolio-reloaded | https://github.com/stefan-jansen/pyfolio-reloaded | not fetched | 0.10.2 (2026-11-02) | Apache-2.0 (per lineage; verify) | Python | Portfolio performance tear sheets | ★★ |
| empyrical-reloaded | https://github.com/stefan-jansen/empyrical-reloaded | not fetched | 0.7.3 (2026-11-16). Original `empyrical` last 0.5.5 (2020) | Apache-2.0 | Python | Risk and performance metrics | ★★★ |
| ML for Trading (book code) | https://github.com/stefan-jansen/machine-learning-for-trading | ~22.2k | n/a (3rd edition repo) | MIT code; book © 2026 | Python / notebooks | Learning resource, 27 chapters | ★★ learning |
| OpenBB (ODP) | https://github.com/OpenBB-finance/OpenBB | ~76.0k | openbb 5.0.0 (2026-09-29) | Apache-2.0 (as stated on page) | Python | Data integration platform, MCP and REST | ★★ data layer |
| yfinance | https://github.com/ranaroussi/yfinance | ~26.1k | 1.8.0 (2026-11-03) | Apache-2.0 | Python | Yahoo Finance data | ★★★ research data (personal use only) |
| pandas-ta | https://github.com/twopirllc/pandas-ta (**returned HTTP 404 on 2026-12-01**) | unverifiable | 0.4.71b0 (2025-09-14). Only 0.4.67b0 and 0.4.71b0 remain on PyPI | MIT (historical) | Python | 150+ indicators on pandas | ★ (repo availability risk) |
| TA-Lib (python) | https://github.com/TA-Lib/ta-lib-python | ~12.5k | 0.8.3.post1 (2026-11-21) | BSD-2-Clause | Cython/C | Classic indicators. Wheels now bundle the C library | ★★★ |
| ta (bukosabino) | https://github.com/bukosabino/ta | not fetched | 0.11.0 (2023-11-02) | MIT | Python | Pure-pandas indicators | ★ (stale) |
| finviz (mariostoev) | https://github.com/mariostoev/finviz | not fetched | 2.1.0 (2026-11-01) | MIT | Python | Finviz scraper/screener | ★★ |
| finvizfinance | https://github.com/lit26/finvizfinance | ~1.8k | 1.7.1 (2026-11-18) | MIT | Python | Finviz screener, news, insider, calendar | ★★★ US screening |
| edgartools | https://github.com/dgunning/edgartools | ~2.9k | 6.5.0 (2026-11-30) | MIT | Python | SEC EDGAR: XBRL financials, 10-K/Q, 13F, Form 4, 8-K | ★★★ US fundamentals |
| secedgar / sec-edgar-downloader | https://github.com/sec-edgar/sec-edgar ; https://github.com/jadchaar/sec-edgar-downloader | not fetched | secedgar 0.6.0 (2025-05-09). sec-edgar-downloader 5.1.0 (2026-02-02) | Apache-2.0 / MIT | Python | Bulk filing download | ★★ |
| FinGPT | https://github.com/AI4Finance-Foundation/FinGPT | ~21.7k | fingpt 0.0.1 (2023-10-20) | MIT | Python | Fine-tuned financial LLMs (sentiment, forecaster) | ★ (dated, 2023) |
| FinRobot | https://github.com/AI4Finance-Foundation/FinRobot | ~8.5k | finrobot 0.1.5 (2024-06-17). Desktop v0.1.0 on GitHub | Apache-2.0 (page). PyPI says MIT | Python + React/Tauri | Agentic equity research (DCF, comps, reports) | ★★ research reports |
| TradingAgents | https://github.com/TauricResearch/TradingAgents | ~124.3k as fetched (**suspiciously high; verify**) | not on PyPI as `tradingagents` | Apache-2.0 | Python | Multi-agent LLM research and trade decisions | ★★ idea generation, not execution |
| ai-hedge-fund (virattt) | https://github.com/virattt/ai-hedge-fund | ~64.9k | n/a | MIT | Python (+ web app) | Educational LLM "investor agents", paper trading and backtest | ★ educational |
| FinMem | https://github.com/pipiku915/FinMem-LLM-StockTrading | ~1.0k (972) | n/a | MIT | Python | Layered-memory LLM trading agent (paper code) | ★ academic |
| KIS official open-trading-api | https://github.com/koreainvestment/open-trading-api | ~1.7k | n/a (uv project) | Not shown on page | Python 3.11+ (Node 18+ for UI) | Official REST/WebSocket samples, incl. 해외주식, MCP, strategy builder, Lean backtester | ★★★ reference |
| python-kis (Soju06) | https://github.com/Soju06/python-kis | ~288 | 2.1.6 (2025-10-13) | MIT | Python 3.10+ | Typed high-level KIS client, domestic and overseas | ★★★ (watch maintenance) |
| mojito (sharebook-kr) | https://github.com/sharebook-kr/mojito | ~91 | mojito2 0.1.6 (2023-02-23) | MIT | Python | Thin KIS wrapper (Korean book companion) | ★ (stale) |
| pykis (PyPI `pykis`) | https://pypi.org/project/pykis/ | unverified | 0.7.0 (2022-07-07) | Apache-2.0 | Python | Older KIS wrapper | ✗ (abandoned) |

---

## 1. Backtesting and live-trading frameworks (backtrader, vectorbt/PRO, zipline-reloaded, Lean, backtesting.py, bt, nautilus_trader, freqtrade, Jesse)

### Takeaway
backtrader is still popular but effectively unmaintained: its last commit and release are from 2023-04-19. For a Python bot that trades US stocks through KIS, the practical stack is vectorbt (fast research and parameter sweeps), bt (allocation and rebalancing), or backtesting.py (simple single-ticker prototypes). Execution then goes through a separate KIS client. Lean and nautilus_trader are powerful but have no native KIS brokerage. freqtrade and Jesse are crypto-first.

### Cited Findings
- backtrader: ~23.8k stars, ~5.3k forks, GPL-3.0. The README says the issue tracker "is (was, actually)" abused, and the latest commit is "Version 1.9.78.123", dated April 19, 2023 — [GitHub repo](https://github.com/mementum/backtrader), [commit history](https://github.com/mementum/backtrader/commits/master)
- backtrader's last PyPI release is 1.9.78.123, uploaded 2023-04-19 — [PyPI](https://pypi.org/project/backtrader/)
- vectorbt: ~10.0k stars and ~1.3k forks. It is "fair-code distributed under the Apache 2.0 with Commons Clause license": you "may not sell products or services that are primarily this software." It is described as the community edition of VectorBT PRO, which adds parallelization, more data integrations, portfolio optimization, limit orders, leverage, and "over 100 other features". The page gives no PRO pricing — [GitHub](https://github.com/polakowo/vectorbt), [vectorbt.pro](https://vectorbt.pro)
- vectorbt releases on PyPI are frequent: 1.1.1 (2026-09-26), 1.2.0 (2026-10-19), 1.2.1 (2026-11-11), and 1.2.2 (2026-11-28). It requires Python >=3.11,<3.15 — [PyPI](https://pypi.org/project/vectorbt/)
- zipline-reloaded: ~2.0k stars, Apache-2.0. The maintainers will "continue to maintain Zipline Reloaded for bug, security and compatibility fixes", but new feature work has moved to "ML4T Backtest". The quickstart bundle uses NASDAQ Data Link (Quandl WIKI), which needs an API key. The page has no current live-trading docs — [GitHub](https://github.com/stefan-jansen/zipline-reloaded). Latest PyPI release is 3.2.1 (2026-10-25) — [PyPI](https://pypi.org/project/zipline-reloaded/)
- QuantConnect Lean: ~22.8k stars, ~5.5k forks, Apache-2.0. It is an "event-driven, professional-caliber algorithmic trading platform" for Python or C# — [GitHub](https://github.com/QuantConnect/Lean). The `lean` CLI 1.0.234 was released on 2026-11-18 — [PyPI](https://pypi.org/project/lean/)
- backtesting.py: ~9.3k stars, AGPL-3.0, with a built-in SAMBO optimizer. Its example is single-instrument (GOOG), and the page does not address multi-asset support. 49 open issues and 67 open PRs — [GitHub](https://github.com/kernc/backtesting.py). Version 0.6.6 was released on 2026-07-22 — [PyPI](https://pypi.org/project/backtesting/)
- bt: ~3.0k stars, MIT. Strategies are built from reusable algos for scheduling, selection, weighting, and rebalancing (example: an equal-weight portfolio rebalanced monthly) — [GitHub](https://github.com/pmorissette/bt). Version 1.4.1 was released on 2026-10-10 — [PyPI](https://pypi.org/project/bt/)
- nautilus_trader: ~32.0k stars, LGPL-3.0, with a Rust core and a Python control plane. Interactive Brokers is a "stable" integration, alongside many crypto venues, Betfair, Polymarket, and Kalshi. It targets bi-weekly releases, v2 is in the RC line, and "breaking changes can occur" — [GitHub](https://github.com/nautechsystems/nautilus_trader). PyPI latest is 1.231.0 (2026-08-02) and requires Python >=3.12 — [PyPI](https://pypi.org/project/nautilus_trader/)
- freqtrade: ~57.4k stars, a "Free, open source crypto trading bot". Only crypto exchanges are listed — [GitHub](https://github.com/freqtrade/freqtrade). Version 2026.11 was released on 2026-11-30 — [PyPI](https://pypi.org/project/freqtrade/)
- Jesse: ~8.9k stars, MIT. Its topics include crypto plus "alpaca" and "stocks". Recent work includes Jesse MCP, an ML pipeline, and Rust indicators — [GitHub](https://github.com/jesse-ai/jesse). Version 3.7.2 was released on 2026-11-30 — [PyPI](https://pypi.org/project/jesse/)

### Inferences
- Avoid starting a new project on backtrader. It still works, but it will see no fixes for pandas, NumPy, or Python changes, and its GPL-3.0 license is also a factor.
- vectorbt's Commons Clause does not restrict personal use. It would only matter if the user sold a product built primarily on it.
- The AGPL-3.0 on backtesting.py matters only if the bot is offered as a network service to others. For personal use it is a non-issue.
- No framework here ships a KIS broker adapter. The realistic architecture is a backtest library for research, plus a custom execution layer on python-kis or the official KIS samples.

### Gaps
- Exact last-commit dates for most repos were not visible in the fetched pages. PyPI release dates are used as a proxy.
- vectorbt PRO pricing was not on the fetched page. Historically it was a paid GitHub-sponsor membership, but I did not verify the current price.
- I did not verify freqtrade's license from the page (the fetch did not show it). It is GPL-3.0 according to my prior knowledge, so verify it.

---

## 2. ML and quant research platforms (qlib, FinRL, TensorTrade, alphalens/pyfolio/empyrical-reloaded, ML4T)

### Takeaway
qlib is the strongest ML factor-research platform (~50.7k stars, MIT, with LLM factor mining through RD-Agent). However, its official dataset is disabled, its defaults are China-market, and its last PyPI release is from 2025-08. Stefan Jansen's "-reloaded" trio is maintained, but for fixes only, as development moves to the new "ML4T" libraries. FinRL and TensorTrade suit education, not production.

### Cited Findings
- qlib: ~50.7k stars, ~8.0k forks, MIT. The README carries a notice that the "official dataset is temporarily disabled" due to a stricter data security policy. The default region is `cn`, and Alpha158/Alpha360 exist for both US and China. Data comes from Yahoo and "might not be perfect". RD-Agent is an LLM tool for automated factor mining (paper arXiv 2505.15155, 2025). The README calls the project "in active and continuing development" — [GitHub](https://github.com/microsoft/qlib)
- pyqlib's latest PyPI release is 0.9.7 (2025-08-15) — [PyPI](https://pypi.org/project/pyqlib/)
- FinRL: ~17.2k stars, MIT, and the name is a trademark of FinRL LLC. The README points new users to FinRL-X / FinRL-Trading as the "production stack" and describes this repo as the "original end-to-end educational and research framework". It also says "Nothing herein constitutes financial advice" — [GitHub](https://github.com/AI4Finance-Foundation/FinRL). PyPI finrl 0.3.7 was released on 2024-04-12 — [PyPI](https://pypi.org/project/finrl/)
- TensorTrade: ~7.4k stars, Apache-2.0. The docs are inconsistent about the Python version and it ships dev pre-releases — [GitHub](https://github.com/tensortrade-org/tensortrade). PyPI 1.0.4 was released on 2026-02-06 — [PyPI](https://pypi.org/project/tensortrade/)
- alphalens-reloaded: ~0.7k stars, Apache-2.0. It does factor returns, IC, turnover, and grouped analysis. It is maintained "for bug, security, and compatibility fixes", while new development goes to "ML4T Diagnostic" — [GitHub](https://github.com/stefan-jansen/alphalens-reloaded). PyPI 0.5.1 was released on 2026-10-26 — [PyPI](https://pypi.org/project/alphalens-reloaded/)
- pyfolio-reloaded 0.10.2 (2026-11-02) and empyrical-reloaded 0.7.3 (2026-11-16) are both on PyPI. The original `empyrical` has not been released since 0.5.5 (2020-10-13) — [PyPI pyfolio-reloaded](https://pypi.org/project/pyfolio-reloaded/), [PyPI empyrical-reloaded](https://pypi.org/project/empyrical-reloaded/), [PyPI empyrical](https://pypi.org/project/empyrical/)
- machine-learning-for-trading: ~22.2k stars, now the **3rd edition** (27 chapters, nine case studies). The code is MIT, the book is © 2026 Stefan Jansen, and the bundled S&P 500 parquet is © AlgoSeek, not MIT. The 2nd edition is on a branch — [GitHub](https://github.com/stefan-jansen/machine-learning-for-trading)

### Inferences
- For a retail US-stock bot, alphalens-reloaded plus empyrical-reloaded on top of their own yfinance or edgartools data is lightweight factor validation. qlib is worth it only for serious ML factor pipelines, and US data must be self-supplied.
- Jansen's ecosystem is moving to new "ML4T" packages (ML4T Backtest, ML4T Diagnostic). New users should check those, but I did not fetch their repos.

### Gaps
- I did not fetch star counts for pyfolio-reloaded and empyrical-reloaded.
- I did not fetch the URLs or maturity of the ML4T Backtest and ML4T Diagnostic repos.
- I did not verify FinRL-X / FinRL-Trading star counts.

---

## 3. Data, indicators, and screening (OpenBB, yfinance, pandas-ta, TA-Lib, finviz wrappers, edgartools, sec-edgar)

### Takeaway
yfinance (actively released, 1.8.0 in 2026-11) plus edgartools (6.5.0 in 2026-11, SEC XBRL financials) plus finvizfinance (screening) plus TA-Lib (wheels now bundle the C library) form a free and well-maintained US research data stack. pandas-ta is a risk: its GitHub repo returned 404 and only two beta versions remain on PyPI. OpenBB has become a data-integration platform ("ODP") rather than a terminal.

### Cited Findings
- OpenBB: ~76.0k stars, Apache-2.0 as stated on the page. It is now "Open Data Platform by OpenBB (ODP)", which integrates "proprietary, licensed, and public data sources" and serves Python, Excel/Workspace, MCP servers for AI agents, and REST. It supports Python 3.11–3.14 — [GitHub](https://github.com/OpenBB-finance/OpenBB). openbb 5.0.0 was released on 2026-09-29 — [PyPI](https://pypi.org/project/openbb/)
- yfinance: ~26.1k stars, Apache-2.0. It is not affiliated with Yahoo, is "intended for research and educational purposes", and "the Yahoo! finance API is intended for personal use only" — [GitHub](https://github.com/ranaroussi/yfinance). Version 1.8.0 was released on 2026-11-03 — [PyPI](https://pypi.org/project/yfinance/)
- pandas-ta: on 2026-12-01 the GitHub URL https://github.com/twopirllc/pandas-ta returned HTTP 404 through WebFetch. PyPI still lists that repo and the homepage pandas-ta.dev, but only versions 0.4.67b0 and 0.4.71b0 (2025-09-14, requires Python >=3.12) remain — [PyPI](https://pypi.org/project/pandas-ta/)
- TA-Lib python: ~12.5k stars, BSD-2-Clause. Prebuilt wheels bundle the C library for Linux, macOS, and Windows on Python 3.9–3.14, and since 0.8.3 the C library is statically linked. It recently added a Streaming API — [GitHub](https://github.com/TA-Lib/ta-lib-python). 0.8.3.post1 was released on 2026-11-21 — [PyPI](https://pypi.org/project/TA-Lib/)
- finvizfinance: ~1.8k stars, MIT. It covers screeners (overview, valuation, financial, ownership, performance, technical), screeners built from a Finviz URL, news, insider trades, and the earnings calendar. The README has no ToS or Elite disclaimer — [GitHub](https://github.com/lit26/finvizfinance). 1.7.1 was released on 2026-11-18 — [PyPI](https://pypi.org/project/finvizfinance/)
- finviz (mariostoev) 2.1.0 was released on 2026-11-01, MIT — [PyPI](https://pypi.org/project/finviz/)
- edgartools: ~2.9k stars, MIT. It produces standardized income statements, balance sheets, and cash flow statements from XBRL. It also handles 10-K/10-Q sections, 13F, Form 4, N-PORT, and 8-K, plus full-text search. It needs no API key and respects the SEC's 10 requests-per-second limit — [GitHub](https://github.com/dgunning/edgartools). 6.5.0 was released on 2026-11-30 — [PyPI](https://pypi.org/project/edgartools/)
- secedgar 0.6.0 (2025-05-09) and sec-edgar-downloader 5.1.0 (2026-02-02) — [PyPI secedgar](https://pypi.org/project/secedgar/), [PyPI sec-edgar-downloader](https://pypi.org/project/sec-edgar-downloader/)
- `ta` (bukosabino) last released 0.11.0 on 2023-11-02 — [PyPI](https://pypi.org/project/ta/)

### Inferences
- Prefer TA-Lib for indicators now that installation is painless. Pin the pandas-ta version, or vendor it, if it is used at all.
- yfinance and Finviz scrapers depend on unofficial access and can break. A production bot should use KIS quotes for execution-time prices and keep yfinance and Finviz for research and screening.

### Gaps
- I could not confirm why pandas-ta's GitHub repo returns 404 (deleted, renamed, or made private). Do not treat it as confirmed abandoned.
- Finviz's terms on scraping and whether Elite is required were not covered by the wrappers' READMEs.

---

## 4. LLM finance agents (FinGPT, FinRobot, TradingAgents, ai-hedge-fund, FinMem)

### Takeaway
These are extremely popular by stars (ai-hedge-fund ~65k, TradingAgents reported ~124k), but every project disclaims real trading. The published "performance" is short-window academic backtests or self-reported benchmarks, with no audited live track record. They fit a KIS bot best as research and idea-generation layers, with deterministic code handling sizing and execution.

### Cited Findings
- TradingAgents: the fetched page showed **~124.3k stars** and ~23.8k forks, Apache-2.0. It is described as a terminal multi-agent framework (planner plus equity, macro, quant, and risk specialists) that "researches and answers; it does not place trades" and exports PDF or Markdown — [GitHub](https://github.com/TauricResearch/TradingAgents). **Caution:** this star count is far above my prior expectation and should be re-checked manually. The README may also have been rewritten since the original paper.
- The TradingAgents paper (Xiao, Sun, Luo, Wang; Tauric Research; arXiv 2412.20138, v1 28 Dec 2024, latest v7 3 Jun 2025) uses bull and bear researcher debate, a trader, and a risk team. It claims improvements in cumulative return, Sharpe, and max drawdown over baselines — [arXiv abstract](https://arxiv.org/abs/2412.20138), [HF papers](https://huggingface.co/papers/2412.20138.md), [ICML 2025 listing](https://icml.cc/virtual/2025/49302)
- ai-hedge-fund (virattt): ~64.9k stars, MIT. It is a "proof-of-concept" with paper-trading (hash-chained ledger) and backtest modes, and it supports Anthropic, OpenAI, DeepSeek, Google, xAI, and Kimi. It is "for educational and research purposes only" and "does not actually make any trades" — [GitHub](https://github.com/virattt/ai-hedge-fund)
- FinGPT: ~21.7k stars, MIT. Its newest news item is Nov 2023 (FinGPT-Forecaster). v3.3 (Llama2-13B LoRA) self-reports weighted F1 of 0.882 on FPB and 0.874 on FiQA-SA and claims to beat GPT-4 on sentiment. The forecaster is trained only on DOW 30 — [GitHub](https://github.com/AI4Finance-Foundation/FinGPT)
- FinRobot: ~8.5k stars, Apache-2.0 on the page. V2 is a desktop equity-research app (DCF, DDM, LBO, comps), and "all financial numbers come from deterministic Python code, while the LLM handles narration". The desktop build is macOS Apple Silicon only. V0 (AutoGen) is "not intended for production" — [GitHub](https://github.com/AI4Finance-Foundation/FinRobot). finrobot 0.1.5 on PyPI dates from 2024-06-17 and lists the MIT license, which conflicts with the repo's Apache-2.0 — [PyPI](https://pypi.org/project/finrobot/)
- FinMem: ~972 stars, MIT, the code for arXiv 2311.13743 (layered memory, IJCAI 2024 FinLLM challenge Task 3). The README claims outperformance but gives no figures. Its last update note is dated 06-16-2024, and its default config is TSLA, 2022-06-30 to 2022-10-11 — [GitHub](https://github.com/pipiku915/FinMem-LLM-StockTrading)

### Inferences
- There is no evidence of a real, audited live track record for any of these projects. Treat claimed outperformance as in-sample academic results over short windows.
- FinRobot's design (LLM narration over deterministic numbers) is the safest pattern for a retail bot: an LLM summarizes news, filings, and earnings, and rules make the decisions.
- LLM API cost per ticker per day, plus non-determinism, makes these better suited to watchlist research than to intraday signals.

### Gaps
- I could not retrieve TradingAgents' exact test period, tickers, and CR/Sharpe/MDD numbers because arxiv.org is blocked in this session. From memory, the paper used a short (about 3-month) 2024 window on a few large-cap US tickers, but this is **unverified**.
- I did not verify the 124k star count for TradingAgents independently. A cross-check (for example, star-history.com) is needed.
- I did not survey other 2025–2026 LLM trading repos beyond those listed.

---

## 5. KIS (한국투자증권) Open API wrappers: official repo, python-kis, mojito, pykis

### Takeaway
The official `koreainvestment/open-trading-api` repo (~1.7k stars) is the authoritative and actively expanded source. It has `overseas_stock` samples in both `examples_llm` and `examples_user`, plus WebSocket variants. It also now ships an MCP server, a strategy builder (80 indicators, 10 presets), and a Lean-based Docker backtester. Among wrappers, python-kis (Soju06) is the only reasonably maintained one with overseas support (last release 2.1.6, 2025-10-13, more than a year old as of 2026-12). mojito and pykis are stale.

### Cited Findings
- Official repo: ~1.7k stars, ~846 forks, Python 3.11+ with a uv project. Folders include `MCP/` (KIS Code Assistant and Trading MCP), `strategy_builder/` (80 technical indicators, 10 preset strategies, BUY/SELL/HOLD signals, `.kis.yaml` export), `backtester/` (Docker-based QuantConnect Lean, parameter optimization, HTML reports), `examples_llm/` (one folder per API function, each with a call file and a `chk_` test), `examples_user/` (one folder per product category, including `_ws` WebSocket variants), and `legacy/`. `overseas_stock` exists in both example trees. A notice says KIS Developers will offer an OpenAPI AI agent and a strategy playground on its website from Oct 23, 2026. KIS disclaims losses and says samples may change without notice — [GitHub](https://github.com/koreainvestment/open-trading-api)
- python-kis: ~288 stars, ~88 forks, MIT. It supports overseas quotes (README NVDA example), overseas orders (since 1.0.5), and balance including a USD deposit. 2.0.3 fixed overseas holding quantity showing as zero, 2.1.1 fixed overseas realtime execution events not arriving, and 2.0.0 unified the domestic and overseas interface. It has 17 open issues and 4 open PRs, and the README shows 2.1.3 — [GitHub](https://github.com/Soju06/python-kis)
- python-kis PyPI releases: 2.1.3 (2024-12-10), 2.1.4 (2025-07-07), 2.1.5 (2025-09-05), and 2.1.6 (2025-10-13). It requires Python >=3.10 — [PyPI](https://pypi.org/project/python-kis/)
- mojito: ~91 stars, MIT. Its README has a "미국주식 주문" example (`exchange="NASD"`, `create_limit_buy_order("TQQQ", 35, 1)`), but the supported-API table lists only domestic functions — [GitHub](https://github.com/sharebook-kr/mojito). PyPI `mojito2` was last released as 0.1.6 on 2023-02-23 — [PyPI](https://pypi.org/project/mojito2/)
- PyPI `pykis` was last released as 0.7.0 on 2022-07-07 — [PyPI](https://pypi.org/project/pykis/)

### Inferences
- Recommended approach: use the official `examples_user/overseas_stock` functions (or `examples_llm` one-function files) as the ground truth for endpoints and TR IDs, and optionally python-kis for a typed, object-oriented interface. Pin versions and keep a fallback to raw REST calls, because python-kis has had several overseas-specific bugs and no release since 2025-10.
- The official backtester is Lean-based and needs Docker. For a lightweight Python bot, vectorbt or bt is simpler, with the official strategy builder used only for ideas.
- The KIS MCP server makes an LLM-assisted workflow (for example, Claude querying balances and quotes) practical. Order placement through an LLM should stay behind explicit confirmation.

### Gaps
- I could not see the license of the official repo on the fetched page.
- I did not enumerate the overseas functions, including which US order types (for example, LOC/MOC, extended hours) the official samples cover.
- I did not check python-kis's open issues for currently-broken overseas endpoints. The repo's last commit date was not visible.
- The KIS website AI agent and playground (announced for 2026-10-23) were not verified beyond the README notice.
