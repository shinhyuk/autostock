# Short-term / intraday / systematic trading: what the published evidence says, for a retail SOXL/SOXS trader (~0.25% commission per side plus spread)

Method note: the full-text hosts were not reachable from this research session: papers.ssrn.com, alexandria.unisg.ch, www3.nd.edu, alphaarchitect.com, cxoadvisory.com and mql5.com all failed DNS. Every finding below therefore comes from search-engine extracts of the cited pages, not from a full read of the PDFs. Treat exact table values as "reported by the cited page". Items I could not confirm are listed under Gaps.

**The cost frame used throughout.** At 0.25% per side, a round trip costs 0.50% plus the bid-ask spread. The academic and practitioner backtests below assume costs one to two orders of magnitude lower: for example $0.0005 per share, which is about 0.0001% on a $400 ETF.

---

## 1. Intraday momentum (first half-hour predicts last half-hour; gamma hedging; LETF close rebalancing)

### Takeaway
There is solid peer-reviewed evidence that the last 30 minutes of the session continue the earlier direction of the day. Two mechanisms are documented: option dealers' short-gamma hedging and leveraged-ETF rebalancing. The per-trade edge is only a few basis points, though, so at 0.50% round-trip cost it is economically unexploitable for this trader. Its best use is as a filter or timing input, for example deciding whether to hold into the close, not as a standalone trade.

### Cited Findings
- Gao, Han, Li & Zhou, "Market Intraday Momentum", *Journal of Financial Economics* 129(2), 2018, pp. 394-414. They use SPY from 1993 to 2013. The first half-hour return, measured from the prior close, predicts the last half-hour return with an in-sample R² of about 1.6%. Adding the 12th half-hour raises R² to about 2.6%, and the out-of-sample R² is about 1.2% — [RePEc](https://econpapers.repec.org/RePEc:eee:jfinec:v:129:y:2018:i:2:p:394-414); [WUSTL profile](https://profiles.wustl.edu/en/publications/market-intraday-momentum/); [working-paper PDF](https://c.mql5.com/forextsd/forum/173/intraday_momentum_-_the_first_half-hour_return_predicts_the_last_half-hour_return.pdf)
- An Alpha Architect summary of the working-paper version gives R² of about 2% for the full sample and 4.3% during the financial crisis. This conflicts with the 1.6% in the published abstract, probably because of a different version or specification — [Alpha Architect](https://alphaarchitect.com/2014/08/attention-prop-traders-the-first-half-hour-of-trading-predicts-the-last-half-hour/)
- Gao et al. state that predictability survives "reasonable transaction costs", meaning institutional-level costs. A secondary summary says it is strongest after decimalization (2001) — [working-paper PDF](https://c.mql5.com/forextsd/forum/173/intraday_momentum_-_the_first_half-hour_return_predicts_the_last_half-hour_return.pdf)
- A cross-market follow-up finds significant first-to-last half-hour predictability in 12 of 16 markets — [Hull repository](https://hull-repository.worktribe.com/OutputFile/3016448)
- Baltussen, Da, Lammers & Martens, "Hedging Demand and Market Intraday Momentum", *JFE* 142(1), 2021, pp. 377-403. They study more than 60 futures across equities, bonds, commodities and FX from 1974 to 2020. The rest-of-day return predicts the last 30 minutes, and the effect partially reverses over the following days — [RePEc](https://econpapers.repec.org/RePEc:eee:jfinec:v:142:y:2021:i:1:p:377-403); [EUR Pure](https://pure.eur.nl/en/publications/hedging-demand-and-market-intraday-momentum/)
- Their mechanism is short-gamma hedging by option market makers and leveraged-ETF providers, who must trade in the direction of the day's move. Intraday momentum is present when net gamma exposure (NGE) is negative and stronger when it is more negative. It is not significant on days with positive NGE — [EUR Pure](https://pure.eur.nl/en/publications/hedging-demand-and-market-intraday-momentum/); [Alpha Architect commentary](https://alphaarchitect.com/hot-topic-does-gamma-hedging-actually-affect-stock-prices/)
- Baltussen and coauthors (2025) find a separate end-of-day reversal in individual stocks that liquidity or gamma hedging does not explain — [nd.edu EOD paper](https://www3.nd.edu/~zda/EOD.pdf) (as reported in search extract)
- LETF rebalancing: Cheng & Madhavan (2009) argue that aggregate LETF rebalancing demand affects S&P 500 end-of-day returns — [Fed FEDS 2013-48, Tuzun](https://www.federalreserve.gov/pubs/feds/2013/201348/201348pap.pdf)
- Tuzun (Federal Reserve, 2013) estimates that a 1% S&P 500 move produces LETF rebalancing demand that raises the price of an average large-cap stock by 6.9 bp and its daily volatility by 22.7 bp — [Fed FEDS 2013-48](https://www.federalreserve.gov/pubs/feds/2013/201348/)
- Rebalancing demand produces significant last-hour volume increases — [UVA thesis on S&P 500-linked LETFs](https://libraetd.lib.virginia.edu/public_view/1n79h438n)
- Lenkey's 2024 survey finds that the literature consistently reports statistically significant links between LETF rebalancing and late-day returns and volatility. It also says the broader policy concerns are "not supported by the overall empirical evidence" — [Penn State survey](https://pure.psu.edu/en/publications/the-market-impact-of-leveraged-etfs-a-survey-of-the-literature/)
- Barbon, Beckmeyer, Buraschi & Moerke (2021) study LETF rebalancing together with option hedging and individual-stock end-of-day dynamics — [unisg PDF](https://www.alexandria.unisg.ch/server/api/core/bitstreams/5a99db31-0d37-4f86-9502-8cb0f3bff4fe/content)
- Older evidence warns that intraday patterns are "quite difficult to profit from… without some exogenous desire to trade" (Heston, Korajczyk & Sadka) — [arXiv 1005.3535](https://arxiv.org/pdf/1005.3535). A Stanford class project found that transaction costs eliminate the benefit of intraday statistical correlations — [Stanford report](https://web.stanford.edu/class/msande448/2017/Final/Reports/gr3.pdf)

### Inferences
- An R² of 1-2.6% at a 30-minute horizon means the expected last-half-hour move conditional on the signal is a few basis points on SPY. Even scaled 3x for SOXL, that is far below a 0.50% round trip. As a standalone trade (enter at 15:30, exit at 16:00) it cannot overcome these commissions.
- It is usable as a hold/exit rule for a position already open. If you are already long SOXL and the day is strongly up, momentum into the close argues against selling at 15:30, and vice versa. That costs no extra commission.
- SOXL and SOXS are themselves part of the rebalancing flow, buying into up days and selling into down days near the close. In semis, the LETF rebalance is large relative to sector ETF liquidity, which plausibly strengthens the close-momentum effect there. I found no SOXL-specific quantification (see Gaps).

### Gaps
- I could not verify the Gao et al. annualized timing-strategy return or Sharpe; the full text was not reachable.
- I found no post-2013 replication of the SPY first-to-last half-hour signal that reports net returns at retail costs.
- Ivanov & Lenkey (LETF rebalancing and its non-effect on volatility) and "Shum et al." could not be confirmed with specific numbers from these searches.
- I found no paper measuring close-rebalancing impact specifically for semiconductor LETFs (SOXL/SOXS on SOXX/SMH components).

---

## 2. Opening range breakout (Zarattini & Aziz): QQQ/TQQQ and "Stocks in Play"

### Takeaway
The ORB papers report strong backtests: 676% on QQQ and 1,484% on TQQQ for 2016-2023, and Sharpe 2.81 for Stocks in Play. They assume commissions of $0.0005 per share with no spread or slippage. An independent replication puts break-even at about 2.2¢ per share of slippage, and a CFD replication finds net returns of zero. A cost of 0.25% per side is roughly 100 times above the paper's cost assumption, so ORB as published is not viable for this trader.

### Cited Findings
- Zarattini & Aziz, "Can Day Trading Really Be Profitable?", SSRN 4416622, April 2023. The test uses a 5-minute opening range on QQQ: go long or short in the direction of the first 5-minute candle on the breakout, risk 1% per trade, exit at the close, over January 2016 to February 2023 — [SSRN](https://papers.ssrn.com/abstract=4416622); [Concretum](https://concretumgroup.com/can-day-trading-really-be-profitable/); [PDF mirror](https://static1.squarespace.com/static/5983d931579fb366729580d8/t/643ed6765176b45506e41a01/1681839734183/SSRN-id4416622.pdf)
- Reported results: 676% on QQQ versus 169% for buy-and-hold, and 1,484% on TQQQ from the same signals. The per-trade figures are a 24% hit rate, +0.13R average, and about 33% a year on QQQ with 4x leverage. Costs were $0.0005 per share commission, with no slippage and no spread — [QuantInsti](https://www.quantinsti.com/articles/opening-range-breakout-strategy/)
- The paper used TQQQ to get around broker leverage limits — [CXO Advisory summary](https://www.cxoadvisory.com/technical-trading/day-trading-with-an-opening-range-breakout-strategy)
- Independent GitHub replication: Sharpe 1.06 versus the paper's 1.12, max drawdown 22% (same as the paper), and 1,775 trades versus the paper's 1,795. **Break-even comes at about 2.2¢ per share of slippage.** An NQ-confirmation filter is significant per trade (t=2.05), but 76% of its P&L comes from 2022 alone — [giovannibrusco/zarattini-2023-orb-qqq](https://github.com/giovannibrusco/zarattini-2023-orb-qqq)
- A replication on five index CFDs (Sept 2026) found that "gross [results] reproduced, net zero". Net of costs, no market was distinguishable from zero and four of five were negative. The paper has no out-of-sample period — [MQL5 blog](https://www.mql5.com/en/blogs/post/776235) (via search extract)
- Concretum (the authors' firm) posted a follow-up, "Opening Range Breakout on TQQQ: The Last 2 Years" — [Concretum Substack](https://concretumgroup.substack.com/p/opening-range-breakout-on-tqqq-the). I did not see its numbers.
- Zarattini, Barbon & Aziz, "A Profitable Day Trading Strategy for the U.S. Equity Market", SSRN 4729284 / SFI RP 24-98. A 5-minute ORB is applied to "Stocks in Play", meaning names with unusually high relative volume, often news-driven. The universe is more than 7,000 US stocks from January 2016 to December 2023, with price above $5 and 14-day average volume of at least 1M shares — [RePEc/IDEAS](https://ideas.repec.org/p/chf/rpseri/rp2498.html); [abarbon.com](https://abarbon.com/papers/a-profitable-day-trading-strategy-for-the-u-s-equity-market); [PDF mirror](https://www.wealth-lab.com/api/discussion/download/pdf/8007-ssrn-4729284-1-pdf)
- Its top-20 Stocks-in-Play portfolio returned more than 1,600% net, with Sharpe 2.81 and annualized alpha of 36%, versus 198% for the S&P 500. A secondary source gives about 41.6% a year versus about 15%, and Sharpe 2.81 versus 0.78, "net of commissions". The authors say restricting trades to Stocks in Play is what creates the edge — [IDEAS](https://ideas.repec.org/p/chf/rpseri/rp2498.html); [CXO](https://www.cxoadvisory.com/?p=45379)
- A QuantConnect recreation of Stocks-in-Play ORB reports Sharpe of about 2.4 with beta near 0, and 2.24 after a volume adjustment — [QuantConnect forum](https://www.quantconnect.com/forum/discussion/18444/opening-range-breakout-for-stocks-in-play/)
- A summary of both papers — [danfin.net](https://danfin.net/opening-range-breakout-research)

### Inferences
- Cost arithmetic: at QQQ around $400, $0.0005 per share is about 0.000125% per side. The replication's break-even of 2.2¢ per share is about 0.0055%. A cost of 0.25% per side is about 45 times the break-even cost on QQQ. A 0.13R expectancy with 1% risk per trade (about 0.13% of equity per trade) is wiped out by a 0.5% round trip on positions sized near 1x equity.
- On SOXL, the 3x leverage raises the daily move size but not the commission rate. A percentage-of-notional commission scales exactly with position size, so the leverage does not help the cost ratio. Only a per-share or flat commission model makes LETF ORB cheaper per unit of exposure.
- The 24% hit rate with right-tail payoffs means long losing streaks. Behaviourally this is hard for retail traders to hold through, and results depend heavily on a few trend days; see the replication's "76% of P&L in 2022" finding.

### Gaps
- I could not read the Stocks-in-Play paper's exact commission and slippage assumptions.
- I found no peer-reviewed (journal) version of either ORB paper; both are SSRN or SFI working papers.

---

## 3. "Beat the Market" (Zarattini, Aziz, Barbon): SPY noise-area / VWAP intraday momentum

### Takeaway
The SPY "noise area" breakout with a VWAP trailing stop reports 1,985% net (19.6% a year, Sharpe 1.33) for 2007 to early 2024. It is the most cost-aware of the Concretum papers, but it still assumes institutional per-share costs. The exact commission and slippage figures could not be extracted.

### Cited Findings
- SFI working paper N°24-97. The model trades breakouts beyond a "noise area", a band from the average absolute move from the open at that time of day over recent days. Signals are checked at :00 and :30, a VWAP-based trailing stop is used, and positions are flat at the close. Total return is 1,985% net of costs from 2007 to early 2024, 19.6% annualized, Sharpe 1.33, with a reported max drawdown of about -25% — [SFI](https://www.sfi.ch/de/publications/n-24-97-beat-the-market-an-effective-intraday-momentum-strategy-for-s-p500-etf-spy); [Concretum](https://concretumgroup.com/beat-the-market-an-effective-intraday-momentum-strategy-for-sp500-etf-spy/); [CXO](https://www.cxoadvisory.com/momentum-investing/complex-intraday-time-series-momentum-strategy-applied-to-spy/); [IDEAS](https://ideas.repec.org/p/chf/rpseri/rp2497.html)
- Unlike Gao et al., it enters trend-following positions earlier in the day rather than only in the last 30 minutes — [unisg PDF via search extract](https://alexandria.unisg.ch/server/api/core/bitstreams/a99aba00-f967-49b3-aceb-f544dc386e0b/content)
- It won 4th place in the Quantpedia Awards 2025 — [unisg FSI news](https://fsi.unisg.ch/de/newsdetail/news/quantpedia-awards-2025-fsis-barbon-and-team-secure-4th-place-with-intraday-momentum-strategy/)
- The authors link the mechanism to dealer delta and gamma hedging — [Concretum delta-hedging tag](https://concretumgroup.com/tag/delta-hedging/)

### Inferences
- The strategy trades on most days, sometimes several times a day. At 0.50% or more per round trip and about 250 round trips a year, the gross drag is on the order of 100% or more of notional a year. A 19.6% gross-ish CAGR cannot absorb that.
- The noise-area concept could still serve as a regime filter, for example "today is a trend day", for a lower-frequency SOXL decision.

### Gaps
- I could not extract the exact commission and slippage per share or a cost-sensitivity table.

---

## 4. Short-term mean reversion, overnight vs intraday, trend following, volatility targeting

### Takeaway
On the index, RSI(2)-style mean reversion has weak post-2016 net evidence. The overnight-versus-intraday split is real: momentum earns overnight and reverses intraday. The best-supported systematic ideas for a retail trader are low-frequency: time-series momentum and trend filters, and volatility scaling. They trade rarely, so a 0.25% commission matters little. Volatility-managed alpha is contested out of sample.

### Cited Findings
- Lou, Polk & Skouras, "A Tug of War: Overnight Versus Intraday Expected Returns", *JFE* 2019. Momentum profits accrue almost entirely overnight and are partly offset intraday. For reversal and various momentum strategies, profits are either entirely overnight or entirely intraday, with opposite signs. The authors attribute this to investor clienteles — [LSE PDF](https://personal.lse.ac.uk/polk/research/TugOfWar.pdf); [LSE eprint](https://researchonline.lse.ac.uk/id/eprint/87481); [Alpha Architect](https://alphaarchitect.com/2015/02/overnight-momentum-vs-intraday-momentum/)
- Connors RSI(2) on the S&P 500 CFD, 2016-2026, at 0.02% per side: +18.1% total versus +255.4% buy-and-hold, a CAGR of 1.7%, and a worst year of -9.8% in 2018. There were only 73 trades, so costs were not what hurt it — [Backtrex](https://backtrex.com/en/backtests/connors-rsi-2-sp-500)
- Quantified Strategies reports buying SPY when RSI(2) is below 10 and exiting above 80 since 1993. The result is about 9% CAGR while invested about 28% of the time, with a 34% max drawdown. Whether costs are included is unclear — [pulse.bot repost](https://www.pulse.bot/stock-trading/blogs/rsi-2-strategy-explained-larry-connors-2-period-rsi-trading-rules-c24def76-2466-424f-84fa-6cdac590eab2)
- Vendor claim (TradingMarkets): 84% winners on 102 trades in 1995-2006. This is promotional — [TradingMarkets](https://tradingmarkets.com/?p=674361)
- Moskowitz, Ooi & Pedersen, "Time Series Momentum", *JFE* 104(2), 2012. They find significant TSMOM in all 58 liquid futures studied (equity index, FX, commodity, bond), using a 12-month sign rule. The diversified portfolio has substantial abnormal returns, little exposure to standard factors, and performs best in extreme markets — [RePEc](https://econpapers.repec.org/RePEc:eee:jfinec:v:104:y:2012:i:2:p:228-250); [AQR data](https://www.aqr.com/insights/datasets/time-series-momentum-original-paper-data?aqrPDF=1)
- Moreira & Muir, "Volatility-Managed Portfolios", *Journal of Finance* 2017. Scaling exposure by the inverse of the prior month's realized variance gives the market portfolio an alpha of 4.9%, an appraisal ratio of 0.33, and about a 25% Sharpe improvement — [NBER w22208](https://www.nber.org/papers/w22208)
- Critiques find that volatility-managed portfolios do not systematically beat the unmanaged versions in direct out-of-sample comparisons (e.g. Cederburg, O'Doherty, Wang & Yan) — [Lehigh PDF](https://www.lehigh.edu/~xuy219/research/COWY.pdf); [SBFC 2019](https://sbfc.sydney.edu.au/2019/papers/P057_Named.pdf)

### Inferences
- For SOXL/SOXS specifically, volatility scaling is doubly relevant. LETF decay grows with variance (section 5), so cutting exposure when realized volatility is high reduces both risk and decay drag. This is the logic behind Gayed's "Leverage for the Long Run" trend filter, which holds leverage only above the 200-day moving average. I could not retrieve that paper's numbers.
- The Lou-Polk-Skouras pattern means a buy-at-close, sell-at-open approach captures the overnight component of momentum. Each such trade still costs 0.50% round trip, though, which is far larger than an average overnight index return.

### Gaps
- I did not retrieve numbers for Gayed and Bilello's "Leverage for the Long Run" (Dow Award 2016).
- I found no numbers on weekly reversal net of costs.
- I did not retrieve the MOP 2012 Sharpe figures.
- I found no independent post-publication data on the "overnight drift" for ETFs at retail costs.

---

## 5. Leveraged ETF volatility decay and implications for holding SOXL/SOXS

### Takeaway
Because LETFs reset daily, their multi-day return falls short of L times the index return by an amount proportional to realized variance (Avellaneda & Zhang). At semiconductor-level volatility, the drag on 3x and especially -3x products is very large, so SOXL and SOXS suit short holding periods or strongly trending regimes, not buy-and-hold or holding both as a "hedge".

### Cited Findings
- Avellaneda & Zhang, "Path-dependence of Leveraged ETF returns" (NYU, May 2009; SIAM J. Financial Math 2010). They derive LETF returns from the underlying's return and its realized variance. Value erosion is proportional to realized variance and largest in high-volatility periods. Their empirical work uses 10-day realized volatility as the proxy — [NYU PDF](https://math.nyu.edu/~avellane/LeveragedETF20090515.pdf); [slides](https://math.nyu.edu/inmemoriam/avellaneda/LETFSlides.pdf)
- Recent work says LETF outcomes also depend on return autocorrelation, volatility clustering and regime persistence. Trending, autocorrelated markets can help a daily-reset LETF beat L times the index, while choppy ones hurt — [arXiv 2504.20116](https://arxiv.org/html/2504.20116v1); [arXiv 2506.19200](https://arxiv.org/html/2506.19200v1)

### Inferences
- These are worked numbers from the standard continuous-time result consistent with Avellaneda & Zhang: the LETF log-return is about L·(index log-return) − ((L² − L)/2)·σ²·t.
  - SOXL (L=3) has a drag coefficient of 3σ². With the underlying's volatility at about 40% a year (σ² = 0.16), that is about a 48% a year log-drag relative to 3x the index's log-return.
  - SOXS (L=-3) has a coefficient of 6σ², or about 96% a year at the same volatility. Inverse LETFs decay twice as fast.
  - The 40% volatility figure is an illustrative assumption, not a sourced statistic.
- Holding SOXL and SOXS together does not hedge. Both decay, so the combined position loses about 9σ²·t plus double commissions.
- Intraday-only holding (flat at the close) avoids the reset path dependence entirely. Holding over multiple days in a strong trend can produce more than 3x returns (autocorrelation effect). The main killer is multi-day choppy, high-volatility regimes.

### Gaps
- I found no SOXL-specific published tracking or decay study; the numbers above are formula-based.

---

## 6. Why retail day traders lose

### Takeaway
Large-sample administrative data from Taiwan and Brazil and the US Robinhood evidence agree. The overwhelming majority of day traders lose money after costs, persistent day traders do worse, and attention-driven buying predicts negative returns. Transaction costs are a primary driver.

### Cited Findings
- Barber, Lee, Liu & Odean (Taiwan, 1992-2006): the vast majority of day traders are unprofitable, and many keep trading despite long histories of losses — [Berkeley PDF, "Do Day Traders Rationally Learn…"](https://faculty.haas.berkeley.edu/odean/papers/day%20traders/day%20trading%20and%20learning%20110217.pdf); [Berkeley PDF, "The Cross-Section of Speculator Skill"](https://faculty.haas.berkeley.edu/odean/papers/day%20traders/Day%20Trading%20Skill%20110523.pdf)
- Different sources give different headline numbers for the Taiwan studies:
  - One secondary review says fewer than 1% of day traders predictably earn positive abnormal returns net of fees — [Substack review](https://faisalharoon.substack.com/p/day-trading-failure-rate-analysis)
  - A search extract of the skill paper gives about 15% earning abnormal returns in a given period
  - Another citing paper gives about 20% profitable net of fees
  - The "<1% predictably" figure refers to persistent profitability; the 15-20% figures refer to single-period profitability. I could not verify any of them from the primary text.
- Chague, De-Losso & Giovannetti, "Day Trading for a Living?" (Brazil, mini-index futures). Among people who day-traded on at least 300 days, 97% lost money and only about 1.1% earned more than the minimum wage. Separately, only about 0.4% earned more than a bank teller's starting salary. Of those who traded only one day, about 30% made a profit — [IDEAS](https://ideas.repec.org/p/fgv/eesptd/525.html); [IDEAS WP 2019](https://ideas.repec.org/p/spa/wpaper/2019wpecon47.html); [ZME Science](https://zmescience.com/science/news-science/day-traders-earn-less-minimum-wage-052352); [Finance Magnates](https://www.financemagnates.com/forex/analysis/new-study-shows-just-how-unprofitable-day-trading-is/amp)
- A 2025 follow-up on COVID-era day trading in Brazil was published in the Brazilian Review of Finance — [RBFin](https://periodicos.fgv.br/rbfin/article/view/94291)
- Barber, Huang, Odean & Schwarz, "Attention-Induced Trading and Returns: Evidence from Robinhood Users", *Journal of Finance* 77(6), 2022, pp. 3141-3190. Intense buying by Robinhood users forecasts negative returns: the top stocks bought each day have average 20-day abnormal returns of -4.7%. Herding episodes are predictable from attention measures such as lagged absolute returns and abnormal volume. UC Davis press coverage cites about 5% next-month declines and about 9% reversals in extreme herding events — [RePEc](https://econpapers.repec.org/RePEc:bla:jfinan:v:77:y:2022:i:6:p:3141-3190); [IIMB PDF](https://iimb.ac.in/sites/default/files/inline-files/attention-induced-trading.pdf); [UC Davis](https://www.ucdavis.edu/curiosity-gap/what-effect-brokerage-robinhood-having-stock-market/)

### Inferences
- Edge versus cost: the published intraday edges (sections 1-3) are a few basis points to about 0.1% per trade gross. A trader paying 0.50% or more per round trip needs an edge more than five times larger than anything documented for liquid ETFs.
- Retail traders also tend to trade on attention signals, such as big movers and news, which the Robinhood evidence shows have negative subsequent returns. In addition, persistence despite losses (Taiwan) suggests overconfidence and a failure to learn from feedback.
- Practical implications for the SOXL/SOXS trader:
  - Minimize the number of round trips.
  - Use intraday signals (gamma/LETF close momentum, ORB, noise area) only as filters for when to enter or exit a lower-frequency position.
  - Prefer trend or volatility-filtered exposure that trades a few times a month.
  - Compare any backtest against a cost of at least 0.5% plus spread per round trip before trusting it.

### Gaps
- I could not verify the exact Taiwan percentages from the primary PDF.
- I found no peer-reviewed estimate specific to US retail day traders of leveraged ETFs.
