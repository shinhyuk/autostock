# LLM-Based Stock Selection, News Sentiment, and Practical Systematic Screening (US equities, to 2026)

Method note: WebFetch to arxiv.org, alphaarchitect.com and anderson-review.ucla.edu failed (hosts are outside this session's allowed network). Every claim below comes from search-engine summaries of those pages, not from a full read. Exact numbers should be checked against the primary PDFs before anyone relies on them. Evidence strength is marked [Strong], [Moderate], [Weak] or [Anecdotal].

## 1. LLMs for stock picking and return prediction: what the research says and how reliable it is

### Takeaway
Academic papers find a statistically significant but economically thin signal when LLMs score news headlines. The signal shows up only when aggregated across many stocks and days, it is largest in small and illiquid names, and it reportedly decays as more investors use LLMs. LLM financial-statement analysis looks promising in backtests. Look-ahead and memorization bias is a real, actively studied threat to every pre-cutoff backtest. Live or forward evidence is thin: one AI ETF (AIEQ) trailed the S&P 500 over the long run, and the popular "ChatGPT beats funds" experiments are hypothetical, short and lack controls.

### Cited Findings
**Lopez-Lira & Tang, "Can ChatGPT Forecast Stock Price Movements?" (arXiv 2304.07619; v1 Apr 2023, v6 revised 28 Oct 2025)**
- ChatGPT sentiment scores on headlines have statistically significant predictive power for next-day returns. The model beats traditional sentiment methods, while GPT-1, GPT-2 and BERT cannot forecast returns. [Moderate: working paper, widely cited] — [arXiv abs](https://arxiv.org/abs/2304.07619); [v5 PDF](https://arxiv.org/pdf/2304.07619v5.pdf)
- Per-headline accuracy was only about 51%. The signal appears when it is aggregated across many firms and days. — [CNBC, Apr 2023](https://www.cnbc.com/2023/04/12/chatgpt-may-be-able-to-predict-stock-movements-finance-professor-says.html)
- Later versions use a GPT-4 sample after the training cutoff to avoid look-ahead bias. The long-short strategy on overnight headlines earned about 34 bps per day before transaction costs, and returns decline as LLM adoption rises, which the authors read as improved price efficiency. — [arXiv v6](https://arxiv.org/html/2304.07619v6); [UCLA Anderson slides, Apr 2024](https://www.anderson.ucla.edu/sites/default/files/document/2024-04/4.19.24%20Alejandro%20Lopez%20Lira%20ChatGPT_V3.pdf)
- Lopez-Lira: "As more and more people use these type of tools, the markets are going to become more efficient, so you would expect return predictability to decline." — [Fortune, Apr 2023](https://fortune.com/2023/04/21/chat-gpt-market-predicting-stock-price-movements/)
- Follow-up work by Chen, Tang, Zhou & Zhu extends the question to ChatGPT and DeepSeek for the stock market and the macroeconomy (first draft Jul 2023, revised Feb 2025). — [arXiv 2502.10008](https://arxiv.org/html/2502.10008v1)

**Pelster & Val, "Can ChatGPT assist in picking stocks?" (Finance Research Letters 59, 2024, DOI 10.1016/j.frl.2023.104786)**
- Published, peer-reviewed short paper. The authors' answer is yes, ChatGPT can help private investors choose stocks. — [RePEc listing](https://ideas.repec.org/a/eee/finlet/v59y2024ics1544612323011583.html); [Bilanz coverage](https://www.bilanz.ch/archiv/chat-gpt-als-anlageberater-wie-kuenstliche-intelligenz-ihnen-hilft-die-besten-aktien/xw914ej)
- Tyler Cowen reposted it with the comment "I don't believe this result will hold up." — [Marginal Revolution, Nov 2023](https://marginalrevolution.com/marginalrevolution/2023/11/can-chatgpt-assist-in-picking-stocks.html)
- Gap: I could not retrieve the methodology or return figures. My understanding is that it was a live, real-time test during an earnings season, but that is unverified, so treat it as a gap.

**Kim, Muhn & Nikolaev, "Financial Statement Analysis with Large Language Models" (Chicago Booth; arXiv 2407.17866)**
- GPT-4 was given anonymized, standardized financial statements with no narrative or industry information. It beat the median analyst at predicting the direction of future earnings and matched a purpose-trained neural network. — [arXiv v2](https://arxiv.org/html/2407.17866v2); [Chicago Booth page](https://www.chicagobooth.edu/research/fama-miller/finance-research/funding/a-demand-system-approach-for-fixed-income/financial-statement-analysis-with-large-language-models)
- Trading strategies built on GPT predictions had higher Sharpe ratios and alphas than strategies built on ML models. The authors argue the results are not memorization, because the inputs are anonymized. — [arXiv v2](https://arxiv.org/html/2407.17866v2); [CLS Blue Sky Blog](https://clsbluesky.law.columbia.edu/2024/09/16/will-large-language-models-propel-financial-statement-analysis-into-a-new-era/?amp=1)
- Versions: v1 is from Jul 2024 and v2 from Nov 2024. Per the search summary, the arXiv page notes a later v3 was withdrawn, while RePEc lists a Feb 2025 revision. The current status is unclear. [Moderate: strong institution, but a backtest that overlaps the training period] — [RePEc](https://ideas.repec.org/p/arx/papers/2407.17866.html)

**Look-ahead and memorization bias**
- Glasserman & Lin (Columbia, arXiv 2309.17322, Sep 2023) compare GPT-3.5 sentiment long-short strategies on original headlines with headlines whose company names are anonymized. The anonymized version outperforms in-sample, which they read as a "distraction effect" (general knowledge of the firm) that outweighs look-ahead bias. Out-of-sample, look-ahead bias is not a concern but distraction remains, and the effect is stronger for large firms. They propose anonymization for de-biased backtests. — [arXiv 2309.17322](https://arxiv.org/abs/2309.17322); [HTML](https://arxiv.org/html/2309.17322v1). Note: a second search summary described the paper as attributing the in-sample distortion to knowledge of the future. That conflicts with the abstract wording above, which I treat as authoritative.
- Sarkar & Vafa, "Lookahead Bias in Pretrained Language Models" (NBER conference paper; ICML 2025 workshop) test for leakage of future information. They find evidence of it when predicting risk factors from earnings calls and election winners from candidate biographies. Their recommended remedy is models pretrained only on text dated before the test period. — [NBER PDF](https://conference.nber.org/conf_papers/f205530/f205530.pdf); [ICML 2025](https://icml.cc/virtual/2025/51018)
- "The Memorization Problem" argues that LLMs cannot be trusted for economic forecasts within their training window. — [arXiv 2504.14765](https://arxiv.org/html/2504.14765v2)
- Gao, Jiang & Yan propose a statistical test for look-ahead bias based on detecting whether a prompt appeared in the training data ("A Test of / Detecting Lookahead Bias in LLM Forecasts"). — [arXiv 2512.23847](https://arxiv.org/html/2512.23847v1)
- Look-Ahead-Bench (Benhenda, Jan 2026) is a benchmark for point-in-time finance LLMs. — [arXiv 2601.13770](https://arxiv.org/pdf/2601.13770)
- DatedGPT (Mar 2026) trains 1.3B-parameter models from scratch with annual data cutoffs from 2013 to 2024 so that backtests are leak-free. — [arXiv 2603.11838](https://arxiv.org/html/2603.11838v1)

**Other LLM sentiment trading studies**
- Kirtac & Germano (Finance Research Letters): on 2010–2023 news, an OPT-based long-short strategy had a Sharpe ratio of 3.05 after 10 bps costs. The sample overlaps the models' training periods, so this is not a clean out-of-sample test. — [arXiv 2412.19245](https://arxiv.org/pdf/2412.19245)
- LLM-enhanced momentum (2025): on a post-cutoff sample, the strategy beats long-only momentum at 2 bps costs, with the best results in concentrated portfolios and with monthly rather than weekly rebalancing. — [arXiv 2510.26228](https://arxiv.org/html/2510.26228v1)
- Financial LMs under market frictions: restricted to news after the LLaMA-3 cutoff, long-short portfolios stay positive at 5 bps costs. Publication status is unverified. — [arXiv 2609.23703](https://arxiv.org/pdf/2609.23703)

**Live and forward tests**
- AIEQ (AI Powered Equity ETF, IBM Watson based, launched Oct 2017) beat the S&P 500 early on. In Oct 2020 it was up about 13% YTD against 7% for the index. — [Bloomberg, Oct 2018](https://www.bloomberg.com/news/articles/2018-10-19/inside-the-robot-mind-an-etf-nails-big-calls-to-match-market); [Bloomberg, Oct 2020](https://www.bloomberg.com/news/articles/2020-10-21/market-beating-robot-fund-manager-shys-away-from-cyclical-bets)
- By Jan 2022, AIEQ was up 57% since inception against 84% for the S&P 500 TR. — [Tech Brew, Jan 2022](https://www.techbrew.com/stories/2022/01/26/how-the-world-s-first-ai-managed-etf-stacks-up-almost-five-years-later). Seeking Alpha says it has underperformed since 2021. — [Seeking Alpha](https://seekingalpha.com/article/4702788-aieq-mobilizing-ai-resources-for-disappointing-results); [Seeking Alpha](https://seekingalpha.com/article/4797167-aieq-the-ai-etf-that-thinks-but-doesnt-outperform-yet). Wealth Management reports it was "derailed by tech bets." — [WealthManagement](https://www.wealthmanagement.com/etfs/ai-fund-that-was-trouncing-market-is-derailed-by-tech-bets). [Moderate: real money, but n=1 and not an LLM]
- Finder.com "ChatGPT fund" (UK, started Mar 2023): a hypothetical, equal-weighted 38-stock portfolio. From Mar 6 to Apr 28, 2023 it gained 4.9%, while the 10 most popular UK funds averaged -0.8%. The tracker later claimed a lead of more than 15 percentage points and a lead on 382 of 386 days. Finder itself warns against taking stock tips from AI. [Anecdotal: no real money, heavy US mega-cap tech tilt in a bull market, no risk adjustment] — [Finder press release](https://www.finder.com/uk/media/press-release-chatgpt-investment-fund); [Finder tracker](https://www.finder.com/uk/ai-investing); [Yahoo/CNN coverage](https://ca.finance.yahoo.com/news/stock-portfolio-created-chatgpt-outperforming-233153966.html)

### Inferences
- The most defensible LLM use is as a fast text classifier: news or 8-K sentiment and statement-based earnings-direction prediction. Its edge is short-lived (next day), concentrated in small and illiquid stocks, and probably shrinking. "Ask ChatGPT for the 10 best stocks" has no rigorous out-of-sample support.
- Any backtest of a commercial LLM on dates before its knowledge cutoff should be treated as contaminated unless it anonymizes the inputs or uses a point-in-time model. Valid evidence requires forward paper trading after the cutoff.
- A gross return of about 34 bps per day with a 51% hit rate implies heavy daily turnover. For a retail investor, spreads and costs on small caps could erase most of it, and the papers mostly assume 0–10 bps costs.

### Gaps
- Pelster & Val's methodology and return figures were not retrieved.
- Lopez-Lira & Tang v6 (Oct 2025) revised figures and the exact decay magnitudes were not verified, because arXiv fetch was blocked.
- I found no current (2025–2026) since-inception AIEQ vs. SPY figure. Check the issuer's page.
- I found no audited, real-money LLM-run (GPT or Claude) US equity fund with a multi-year record.

## 2. News sentiment and short-term returns; PEAD as a tradable anomaly today

### Takeaway
Media sentiment moves prices in the short run, but much of the move reverses within days (Tetlock 2007). Whether PEAD is still tradable is contested: Martineau (2022) finds it gone outside microcaps since the mid-2000s, while 2025 papers argue it persists depending on research design.

### Cited Findings
- Tetlock (2007, Journal of Finance 62(3)) uses a WSJ "Abreast of the Market" column from 1984 to 1999. High media pessimism predicts downward pressure on prices followed by reversion to fundamentals, and extreme pessimism predicts high volume. He interprets media content as a proxy for non-informational sentiment. [Strong: top journal, Smith-Breeden Prize] — [Columbia PDF](https://www.columbia.edu/~pt2238/papers/Tetlock_Media_Sentiment_JF.pdf); [SSRN](https://papers.ssrn.com/abstract=685145)
- Garcia's longer-sample work finds that news effects partly reverse over the following few trading days. — [Garcia working paper](https://leeds-faculty.colorado.edu/garcia/media_v33.pdf)
- Martineau, "Rest in Peace Post-Earnings Announcement Drift" (Critical Finance Review 2022): prices now fully reflect earnings surprises on the announcement date. The drift left non-microcap stocks starting around 2001, was gone by about 2006, and has more recently vanished even in microcaps with analyst coverage. Increased liquidity and arbitrage are the proposed explanation. [Strong for the large-cap claim] — [CFR PDF](https://cfr.ivo-welch.info/published/papers/martineau2021rest.pdf); [Now Publishers](https://nowpublishers.com/article/Details/CFR-0122)
- Counter-evidence: two papers accepted in 2025 (including Dickerson, Julliard & Mueller) claim PEAD is "alive and well." Subrahmanyam argues the disagreement largely reflects research design choices. — [UCLA Anderson Review, "Is PEAD a thing again?"](https://anderson-review.ucla.edu/is-post-earnings-announcement-drift-a-thing-again); [Columbia CEASA, "PEAD declined over time"](https://business.columbia.edu/sites/default/files-efs/imce-uploads/CEASA/Events%20Page/PEAD_Declined_over_time.pdf)

### Inferences
- For a retail system, classic SUE-based PEAD in liquid large caps is unlikely to pay after costs. Any remaining drift is most plausible in small and illiquid names, where execution costs bite. Earnings-surprise signals are better used as a secondary ranking input than as a standalone strategy.
- LLM headline signals and PEAD share the same pattern: alpha concentrated in small caps and decaying as markets become more efficient.

### Gaps
- Exact magnitudes from the 2025 "PEAD alive" papers could not be fetched.

## 3. Practical multi-factor screening for individuals; factor ETF results after fees

### Takeaway
The research supports calendar-based rebalancing (monthly to semi-annual) with turnover control over frequent trading. Smart rebalancing captures most of the premium at much lower cost. Evidence that factor ETFs such as MTUM and QUAL beat the market net of fees is period-dependent and confounded by tech and beta exposure. I found no authoritative long-run net-alpha figure.

### Cited Findings
- Implementation shortfalls (costs, turnover) materially reduce factor premia. Priority-based or "smart" rebalancing, which trades into the strongest signals first, captures most of the premium while cutting turnover. — [CFA Institute Enterprising Investor, 2024](https://rpc.cfainstitute.org/blogs/enterprising-investor/2024/implementation-shortfalls-hamstring-factor-strategies)
- More frequent factor rebalancing raises gross exposure and returns but also costs, so an optimum exists. Simple calendar rebalancing performs on par with complex schemes. [Weak: dissertation] — [UCP repository](https://repositorio.ucp.pt/bitstreams/3d01071c-4113-4b29-bcfb-ec9e84fa5fe6/download)
- At 0.25% costs, rebalancing every 1–2 days underperforms in most years. — [arXiv 2409.10859](https://arxiv.org/pdf/2409.10859)
- A recent multi-factor paper rebalances semi-annually, citing turnover, cost and tax balance. — [arXiv 2601.05428](https://arxiv.org/pdf/2601.05428)
- MTUM and QUAL each charge a 0.15% expense ratio. In Q1 2026 MTUM returned about +8% and QUAL about +6% against about +5% for SPY. Attribution shows much of MTUM's return was mega-cap tech beta. [Weak: blog/aggregator] — [Factor performance Q1 2026](https://ferrante-website.pages.dev/insights/factor-performance-q1-2026-value-momentum-quality/); [PortfoliosLab QUAL vs MTUM](https://portfolioslab.com/tools/stock-comparison/QUAL/MTUM)
- Aggregator sites conflict on 5- and 10-year rankings: one shows QUAL ahead over 5 years (16.0% vs 14.8%), another shows MTUM ahead over 10 years. MTUM has higher beta (about 1.1–1.26) and a drawdown of about -34%. [Weak] — [etfsavant](https://etfsavant.com/mtum-vs-qual/); [myetfjourney](https://myetfjourney.com/compare/mtum-vs-qual)
- Context on fund performance: Robeco finds that mutual funds generate a CAPM alpha of -1.13% per year net. This concerns conventional funds, not factor ETFs. — [Robeco, 2021](https://www.robeco.com/docm/docu-202102-the-performance-of-exchange-traded-funds.pdf)

### Inferences
- A practical individual setup: rank a liquid universe (e.g., the Russell 1000) on composite momentum (12-1), quality (profitability, low accruals) and value. Hold roughly 20–50 names equal-weighted, rebalance monthly or quarterly, and add a buffer or hold rule (only replace a name when it falls well out of rank) to cut turnover. This is an inference from the cost and turnover evidence above. I found no single study that fixes the optimal stock count for individuals.
- Long-run factor ETF results versus SPY depend heavily on the window. In 2015–2025, mega-cap growth dominance made most factor tilts look roughly market-like or worse, except where they overlapped with tech.

### Gaps
- I did not find an authoritative Morningstar or S&P SPIVA-style net-of-fee study of US factor ETFs. The QUAL and MTUM since-inception versus IVV figures need issuer fact sheets.
- Direct evidence on the number of holdings in multifactor portfolios for individual investors is missing.

## 4. Copy-trading signals: Congress, insiders, 13F cloning

### Takeaway
Congressional copy-trading has weak evidence. The early 1990s-era abnormal returns (Ziobrowski) did not hold up in actual portfolios (Eggers & Hainmueller), and the NANC and KRUZ ETFs mostly reflect sector tilts. Insider purchases, not sales, carry information, mostly in small firms [Strong]. 13F "best ideas" cloning has some support, but the 45-day lag and missing short or derivative positions limit it [Weak to Moderate].

### Cited Findings
- Ziobrowski et al.: synthetic portfolios from members' trades beat the market by about 12% per year in the Senate (1993–98) and 6% in the House (1985–2001). — [Eggers & Hainmueller PDF (summarizing)](https://www.mit.edu/~jhainm/Paper/Eggmueller_CapitolLosses.pdf)
- Eggers & Hainmueller, "Capitol Losses" (Journal of Politics 75(2), 2013): actual 2004–2008 portfolios show no informed trading, and the average member would have done better in a passive index fund. — [MIT PDF](https://www.mit.edu/~jhainm/Paper/Eggmueller_CapitolLosses.pdf); [LSE eprints](https://eprints.lse.ac.uk/46513)
- Congressional leaders earn significantly higher abnormal returns after ascending to leadership, in firms that are local or campaign donors. On average, members (Belmont et al. 2022) would still have been better off in index funds. — [CEPR/VoxEU](https://cepr.org/index%2Ephp/voxeu/columns/political-power-and-profitable-trades-us-congress); [NBER w26975](https://www.nber.org/papers/w26975.pdf)
- NANC (Democrat trades) beat KRUZ (Republican trades). Morningstar attributes this to NANC's growth tilt and energy underweight, and NANC's top holdings are NVDA, MSFT and AMZN. — [Morningstar](https://www.morningstar.com/funds/does-it-pay-copy-congress-stock-trades-2); [etf.com](https://www.etf.com/sections/news/how-congress-tracking-etfs-reacted-market-drawdown)
- In a 2025 snapshot, NANC was +16.90% YTD against +10.39% for KRUZ, as of Sep 2025. — [MarketBeat](https://www.marketbeat.com/originals/invest-like-congress-2-etfs-to-add-to-your-watchlist). One commentary says NANC's performance tracks its tech concentration rather than any informational edge. [Opinion] — [24/7 Wall St, Mar 2026](https://247wallst.com/investing/2026/03/17/turn-congressional-stock-disclosures-like-pelosis-into-a-30-return-the-easy-way/)
- Baulkaran & Jain (Economics Letters 250, 2025) study NANC and KRUZ. Their findings were not retrieved. — [RePEc](https://ideas.repec.org/a/eee/ecolet/v250y2025ics0165176525001004.html)
- Lakonishok & Lee (Review of Financial Studies 14(1), 2001; NYSE/AMEX/Nasdaq 1975–95): insiders are contrarian in aggregate, and their predictive power comes from purchases (sales have no predictive ability), mostly in smaller firms. [Strong] — [RePEc](https://ideas.repec.org/a/oup/rfinst/v14y2001i1p79-111.html); [NBER w6656](https://econpapers.repec.org/RePEc:nbr:nberwo:6656)
- Cluster purchases are more informative than non-cluster trades. [Moderate: separate working paper, not Lakonishok & Lee] — [Wichita State working paper](https://www.wichita.edu/academics/business/accountancy/documents/InsiderTradingPatternsWintokiNov2016.pdf); [IBKR summary](https://www.interactivebrokers.com/campus/traders-insight/securities/stocks/what-corporate-insider-buying-can-tell-investors-evidence-from-academic-research/)
- 13F cloning: hedge funds' "best ideas" (building on Cohen, Polk & Silli 2010) earn significant risk-adjusted returns above the S&P 500, best when following low-turnover managers. [Weak to Moderate: working paper] — [Imperial College](https://spiral.imperial.ac.uk/entities/publication/59bae988-0303-450f-8b11-62ebe5d8cb03)
- Novus and Barclays (May 2004–Jun 2019) report that the results survive the 45-day disclosure lag. [Vendor] — [Novus](https://novus.com/blog/novus-barclays-public-ownership-index)
- Limits of 13F cloning: filings omit shorts, bonds and commodities, managers can use confidential treatment, and a clone may hold positions the manager has already sold. A WhaleWisdom backtest of cloning Appaloosa (top 10, rebalanced 46 days after quarter-end) was unimpressive. — [WealthManagement](https://www.wealthmanagement.com/alternative-investments/bring-in-the-clones); [WhaleWisdom](https://whalewisdom.com/whitepapers/backtesting)

### Inferences
- Of the copy signals, open-market insider purchases, especially clusters and in small or mid caps, have the best academic support and are available within about 2 business days via Form 4. Congressional disclosures have up to a 45-day lag and weak evidence. 13F data is 45+ days stale. These suit a ranking or confirmation input rather than a standalone strategy.
- The NANC/KRUZ gap is best explained by factor and sector exposure, not by insider information.

### Gaps
- Specific cluster-buy return magnitudes and post-2010 replication of the insider-purchase anomaly net of costs were not retrieved.
- I found no peer-reviewed study of NANC or KRUZ live performance against a matched factor benchmark.
