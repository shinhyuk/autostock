# 장기 성장주 발굴을 위한 근거 기반 방법론 (미국 주식)

> 조사일: 2026-12-01. 웹 검색 결과 스니펫과 일부 1차 출처 요약을 바탕으로 작성했다. 일부 사이트(aaii.com, open-access.bcu.ac.uk, quantseeker.com, articlegateway.com)는 세션 네트워크에서 직접 fetch가 막혀 검색 스니펫으로만 확인했다. 아래에서 "(스니펫 기준)"이라고 표시한 수치는 원문으로 재확인하는 것이 좋다.

## 1. CAN SLIM (William O'Neil): 규칙과 독립 검증

### Takeaway
CAN SLIM은 펀더멘털(이익 가속)과 기술적 조건(상대강도, 신고가 근처 매수, 시장 방향)을 섞은 방법이다. 동료심사를 거친 학술 검증은 거의 없다. 있는 것은 소수의 실험적 연구(Lutey 등)와 AAII의 스크린 추적 정도이며, 둘 다 S&P 500 대비 초과성과를 보고하지만 방법론상 한계가 크다.

### Cited Findings
- 규칙 개요: C(현재 분기 EPS 성장), A(연간 EPS 성장), N(신제품/신경영/신고가), S(수급, 즉 유통주식 수), L(Leader, 상대강도), I(기관 매수), M(시장 방향). 위키 요약 — [Wikipedia: CAN SLIM](https://en.wikipedia.org/wiki/CAN_SLIM)
- O'Neil은 매수가 대비 8% 하락하면 빠르게 손절해 큰 손실을 피했다 — [AAII: William O'Neil's CAN SLIM Approach](https://www.aaii.com/journal/article/william-oneil-can-slim-approach-to-selecting-growth-stocks)
- AAII 스크린 조건: 5년 연속 이익 증가를 요구하고, 상대강도로 시장 주도주를 고른다. 원래 버전은 유통주식 수(float)를 2,000만 주 이하로 제한했지만, 기업 규모가 커지면서 이 조건이 지나치게 빡빡해졌다 — [AAII: A CAN SLIM Screen With No Float but Plenty of Lift](https://www.aaii.com/journal/article/a-can-slim-screen-with-no-float-but-plenty-of-lift)
- AAII 스크린 성과(가상 추적, 거래비용 제외): "No Float" 버전은 1998년 시작 이후 연 13.4%, 같은 기간 S&P 500은 연 7.3%(2026년 2월 기준). 2023년 중반 기사에서는 원래 O'Neil CAN SLIM 스크린이 1998년 이후 연 19.2%라고 했다. 버전과 시점에 따라 수치가 크게 다르다(스니펫 기준) — [AAII No Float](https://www.aaii.com/journal/article/a-can-slim-screen-with-no-float-but-plenty-of-lift); [AAII Tribute to O'Neil](https://www.aaii.com/journal/article/68036-a-tribute-to-william-o-neil-revisiting-the-can-slim-strategy); [AAII 2025 Screen Review](https://www.aaii.com/guides/screenreview)
- 학술 검증: Lutey & Rayome, "Live Out of Sample Testing of CAN SLIM Stock Selection Strategy," *Journal of Accounting and Finance* 22(2), 2022. O'Neil(1988)의 펀더멘털 스크린을 적용한 뒤 기술적 매수점 근접도로 종목을 골라 실시간 모의매매(paper trading)를 했다. S&P 500 대비 약 20%, 나스닥 대비 약 9% 초과성과를 보고했다. 기간과 수익률 정의는 스니펫으로 확인하지 못했다 — [JAF article page](https://mail.articlegateway.com/index.php/JAF/article/view/5134)
- 같은 그룹의 선행 연구(Lutey, Crum & Rayome 2013, OPBM 전략)도 단순화한 CAN SLIM으로 S&P 500을 이겼다고 보고했다. 1999–2017년의 기존 CAN SLIM 연구들은 자동매매 백테스트였다 — [JAF article](https://mail.articlegateway.com/index.php/JAF/article/view/5134)
- 실무형 백테스트로 Quantified Strategies의 CAN SLIM 백테스트가 있다(결과 수치 미확인) — [Quantified Strategies](https://quantifiedstrategies.substack.com/p/the-canslim-method-does-it-work-backtest)

### Inferences
- CAN SLIM의 핵심 요소는 학계에서 검증된 이상현상과 겹친다. 이익 가속은 earnings momentum / PEAD에, 상대강도(L)와 신고가(N)는 가격 모멘텀 및 52주 신고가 효과에 해당한다. 따라서 성과의 상당 부분은 모멘텀 요인 노출로 설명될 가능성이 높다(추론).
- 회전율이 높고 손절 규칙에 의존하므로, 세금과 거래비용을 반영한 개인 투자자의 실현 수익은 스크린 수치보다 낮을 것이다.
- 무료 구현 방법: EPS 성장은 SEC EDGAR XBRL(companyfacts API)로, 상대강도는 무료 가격 데이터(예: yfinance)의 12개월 수익률 백분위로 계산할 수 있다. IBD의 독점 지표인 RS Rating과 Composite Rating은 근사치만 만들 수 있다.

### Gaps
- 25% EPS 성장, RS 80 이상 같은 구체적 임계값은 이번 검색에서 1차 출처로 확인하지 못했다. O'Neil의 *How to Make Money in Stocks*에서 확인해야 한다.
- 팩터 회귀(FF5 + 모멘텀)로 CAN SLIM의 알파를 분해한 동료심사 연구는 찾지 못했다.

## 2. 팩터 근거: 모멘텀, 퀄리티/수익성, FF5, 2010–2025 가치 대 성장

### Takeaway
모멘텀과 수익성(퀄리티)은 가장 견고한 "성장 친화적" 팩터다. 모멘텀은 1993년 발표 이후 표본 외 기간(1990년대)에도 유지됐지만, 시장 반등기에 급락(crash)하는 꼬리위험이 있다. 수익성(Novy-Marx 2013)과 QMJ(Asness 등)는 "좋은 성장"을 고르는 근거가 된다. 가치(HML)는 2010년대에 마이너스였고, 2007년부터 2020년 중반까지 약 55% 낙폭을 기록했다.

### Cited Findings
**모멘텀**
- Jegadeesh & Titman (1993, *Journal of Finance* 48(1))은 1965–1989년 미국 주식에서 과거 승자를 사고 패자를 파는 전략이 유의한 수익을 낸다고 보였다 — [JT 1993 PDF](https://floridapsc.com/library/filings/2013/07457-2013/Support/Gulf's%20response%20to%20OPC's%201st%20POD,%20No.%2057/Jegadeesh%20and%20Titman%201993%20(140-167).pdf)
- Jegadeesh & Titman (2001, *JF* 56(2):699–720)은 1990–1997(또는 1998)년 8년의 표본 외 데이터에서도 모멘텀 수익이 지속됨을 확인했다. 행동재무학적 설명(지연된 과잉반응 후 반전)을 "신중하게" 지지한다 — [NBER w7159](https://www.nber.org/papers/w7159); [RePEc](https://ideas.repec.org/a/bla/jfinan/v56y2001i2p699-720.html)
- 모멘텀 크래시: Kent Daniel & Tobias Moskowitz, "Momentum Crashes"(*JFE* 2016). 2009년 3–5월 과거 패자 10분위는 약 163%(초기 버전은 156%) 상승했고 승자 10분위는 8% 상승에 그쳤다. 크래시는 시장 하락 뒤 변동성이 높은 "panic" 국면에서 일어나며, 패자 포트폴리오의 높은 시장 베타 때문이다 — [Columbia PDF](https://business.columbia.edu/sites/default/files-efs/pubfiles/4607/mom11.pdf); [NBER w20439](https://www.nber.org/system/files/working_papers/w20439/w20439.pdf); [Chicago Booth Review](https://www.chicagobooth.edu/review/understanding-momentum-crashes)
- 후속 연구(NBER w20660)에 따르면 모멘텀이 최근 좋았을 때 크래시가 일어날 가능성이 더 높았다 — [NBER w20660](https://www.nber.org/papers/w20660.pdf)

**수익성 / 퀄리티**
- Novy-Marx, "The Other Side of Value: The Gross Profitability Premium"(NBER WP 2010, *JFE* 2013). 매출총이익/자산(GP/A)은 B/M과 거의 같은 수준으로 수익률 횡단면을 예측한다. 이익 관련 이상현상 대부분도 GP/A로 설명된다 — [NBER w15940](https://www.nber.org/papers/w15940); [AQR Insight Award](https://www.aqr.com/Our-Firm/AQR-Insight-Award/2012/Distinguished-Paper-1)
- Asness, Frazzini & Pedersen, "Quality Minus Junk": 고퀄리티 매수와 정크 매도로 구성한 QMJ 팩터가 미국과 24개국에서 유의한 위험조정 수익을 낸다. 퀄리티 정의에는 수익성, 성장, 안전성(낮은 레버리지, 이익 변동성, 신용위험)이 포함된다 — [Novy-Marx QDoVI 인용 자료](https://mysimon.rochester.edu/novy-marx/research/QDoVI.pdf)
- Frazzini, Kabiller & Pedersen(2012)은 버크셔 해서웨이 상장 보유종목의 성과 상당 부분이 퀄리티 전략(F-score, GP/A)으로 설명된다고 보고했다 — [Novy-Marx QDoVI](https://mysimon.rochester.edu/novy-marx/research/QDoVI.pdf)
- Medhat & Novy-Marx(2025)는 수익성이 "퀄리티" 투자 전체를 포괄하며, 다른 퀄리티 척도 대비로도 유의한 초과수익을 낸다고 주장한다 — [Novy-Marx QDoVI](https://mysimon.rochester.edu/novy-marx/research/QDoVI.pdf)

**Fama-French 5팩터**
- FF(2015)는 3팩터에 수익성(RMW)과 투자(CMA)를 더하면 HML이 표본 내에서 중복(redundant)된다고 보고했다. 저자들도 이 결과가 표본 특수적일 수 있다고 경고했다 — [uOttawa paper](https://ruor.uottawa.ca/bitstreams/4f6eb873-dfe7-4d6f-a13d-c2bb15c87669/download); [CFA Institute: FF5 Revisited](https://blogs.cfainstitute.org/investor/2022/01/10/fama-and-french-the-five-factor-model-revisited)
- AQR(Asness)의 반론: 모멘텀(UMD)을 추가하면 가치가 다시 비중복이 된다 — [AQR: Our Model Goes to Six](https://www.aqr.com/cliffs-perspective/our-model-goes-to-six-and-saves-value-from-redundancy-along-the-way)
- 함의: CMA는 낮은 자산성장(보수적 투자) 기업이 더 높은 수익을 낸다는 뜻이다. 그러므로 "공격적으로 투자/확장하는 성장주"는 평균적으로 불리하다(FF5 구조에서 도출한 추론).

**가치 대 성장, 2010–2025**
- Blitz(2020)에 따르면 2010–2019년 모든 FF 팩터의 수익이 장기 평균을 크게 밑돌았고, size와 value는 마이너스였다. 1990–1999년과 유사하다 — [Robeco: Factor Performance 2010-2019, A Lost Decade](https://robeco.com/files/docm/docu-robeco-factor-performance-2010-2019-a-lost-decade.pdf)
- HML은 2007년 이후 성장 대비 부진했고, 2020년 중반 기준 낙폭은 약 55%였다. Arnott, Harvey, Kalesnik, Linnainmaa는 상대 밸류에이션 변화(재평가)가 주원인이고, B/P가 무형자산을 반영하지 못하는 점도 기여했다고 본다 — [Advisor Perspectives / Research Affiliates: Reports of Value's Death](https://www.advisorperspectives.com/commentaries/2020/05/14/reports-of-values-death-may-be-greatly-exaggerated)
- MSCI: 가치·사이즈·퀄리티·모멘텀을 결합한 지수가 가치 단독 지수보다 나았다(연 7.3% 대 6.6%) — [MSCI: Value Factor Decade of Disappointment](https://www.msci.com/research-and-insights/blog-post/the-value-factor-marks-a-decade-of-disappointment)

### Inferences
- 성장주 투자자에게 가장 근거가 강한 조합은 "모멘텀 + 고수익성(GP/A) + 과도한 자산성장 회피"다. 단 모멘텀은 약세장 이후 급반등기의 크래시 위험이 있으므로 변동성 스케일링이나 분산이 필요하다.
- 무료 데이터: Ken French Data Library(FF5, 모멘텀 팩터 월간 수익률), AQR Datasets(QMJ, BAB 등)로 팩터 수익률을 내려받아 자기 포트폴리오를 회귀분석할 수 있다 — [Ken French Data Library](https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/data_library.html); [AQR Datasets](https://www.aqr.com/Insights/Datasets)

### Gaps
- JT(1993)의 "월 약 1%" 수익 수치는 이번 검색 스니펫으로 확인하지 못했다(널리 인용되지만 원문 확인이 필요하다).
- 2021–2025년 HML/성장 상대성과(2022년 가치 반등 이후)를 정량화한 출처는 이번에 확보하지 못했다. Ken French 라이브러리에서 직접 계산해야 한다.
- 모멘텀의 2009년 크래시 최대 낙폭(예: −73% 류) 수치는 확인하지 못했다.

## 3. Piotroski F-score (2000)와 Mohanram G-score (2005)

### Takeaway
F-score는 저PBR(가치) 종목 안에서 재무 건전성으로 승자와 패자를 가르는 9개 이진 신호다. 원 논문 기간(1976–1996)에는 강력했지만 미국 표본 외 결과는 엇갈린다. G-score는 저B/M(성장/글래머) 종목용 8개 신호이며, 수익의 대부분이 숏(패자 회피) 쪽에서 나온다. 개인 롱온리 투자자에게는 "성장주 중 피해야 할 종목을 거르는 필터"로 쓰는 것이 가장 실용적이다.

### Cited Findings
- F-score는 1976–1996년 연 23% 수익을 낸 종목을 식별했다(Krauss, Krüger & Beerstecher 2015 인용) — [FAU working paper 13-2015](https://www.iwf.rw.fau.de/files/2016/03/13-2015.pdf)
- Creighton 대학 연구: 1976–1996 결과는 재현되지만, 이후 12년간 고F-score 기업이 저F-score 기업과 가치주 전체보다 낮은 수익을 냈다 — [Creighton: Value Stocks and Accounting Screens](https://researchworks.creighton.edu/esploro/outputs/journalArticle/Value-Stocks-and-Accounting-Screens-Has/991006117468602656)
- 반대 근거: Walkshäusl(2020)은 2000–2018년 국제 시장에서 F-score가 여전히 수익을 예측한다고 보고했다 — [Walkshäusl 2020 PDF](https://epub.uni-regensburg.de/44019/1/Walksh%C3%A4usl2020_Article_PiotroskiSFSCOREInternationalE.pdf). Cardiff 대학 학위논문(2026)은 2000년 이후 저F-score 기업이 더 이상 체계적으로 부진하지 않지만, 로그수익률 기준으로는 예측력이 남는다고 본다 — [Cardiff ORCA](https://orca.cardiff.ac.uk/189413/)
- 2026년 문헌 리뷰에 따르면 보고된 F-score 수익은 기간, 포트폴리오 구성, 리밸런싱 빈도에 따라 크게 달라진다 — [Podgorski 2026](https://managementpapers.polsl.pl/wp-content/uploads/2026/05/245-Podgorski.pdf)
- 비학술 의견: "Why Piotroski's F-Score No Longer Works"(2021) — [Seeking Alpha](https://seekingalpha.com/article/4407684-why-piotroskis-f-score-no-longer-works)
- Mohanram(2005), "Separating Winners from Losers among Low Book-to-Market Stocks using Financial Statement Analysis," *Review of Accounting Studies* 10(2). 8개 이진 신호(수익성, 현금흐름, 이익/매출 성장 변동성, R&D·자본지출·광고 집약도의 산업 대비 수준)로 구성된다. 1979–1999년 GSCORE 롱숏 헤지가 21년 모두 양(+)이었고 17년은 10%를 넘었다. 수익 대부분은 숏 쪽에서 나왔다. 사이즈 조정 기준으로는 "큰 패자" 식별에 더 효과적이며, 위험 기반 설명과 일치하지 않는다 — [RePEc](https://ideas.repec.org/a/spr/reaccs/v10y2005i2d10.1007_s11142-005-1526-4.html); [CXO Advisory 요약](https://www.cxoadvisory.com/fundamental-valuation/classic-paper-mohanrams-efficient-growth-investing/)
- AAII는 고PBR 종목 대상 G-score 스크린을 운영한다(리츠, 중국·러시아 기업, 음(−)의 자본 기업 제외, 산업 중앙값은 엑셀로 계산). 원 논문의 엄밀한 재현은 아니다 — [AAII: Separating Winning and Losing Growth Stocks With the G-Score](https://www.aaii.com/stockideas/article/23359-separating-winning-and-losing-growth-stocks-with-the-g-score)

### Inferences
- F-score와 G-score는 모두 무료 재무제표 데이터(SEC EDGAR XBRL의 ROA, CFO, 레버리지, 유동비율, 마진, 회전율, R&D 등)로 계산할 수 있다. 다만 분기 공시 시차(look-ahead bias)를 반영하지 않으면 백테스트가 과대평가된다.
- G-score 수익이 숏 쪽에 몰려 있으므로, 롱온리 성장 투자자에게는 "저G-score 성장주 배제" 용도가 가장 근거에 부합한다.

### Gaps
- 2000년 이후 미국 표본에서 G-score를 재현한 동료심사 연구는 이번에 찾지 못했다.

## 4. Rule of 40 (SaaS)와 매출성장 + 수익성 스크리닝

### Takeaway
Rule of 40(매출성장률 + 이익률 ≥ 40%)이 주가수익률을 예측한다는 학술 근거는 사실상 Lee(2024) 한 편이다. 이 논문에서도 SaaS 내부의 상대적 우위만 확인됐고, 중앙값 SaaS 종목은 기준 충족 여부와 무관하게 마이너스 수익이었다. 밸류에이션 멀티플(EV/Revenue) 프리미엄과의 연관은 더 일관적이다.

### Cited Findings
- Lee(2024), "Evaluating Stock Selection in the SaaS Industry: The Effectiveness of the Rule of 40," *Applied Finance Letters*. 2003–2022년 전 세계 SaaS 약 1,756–1,771개 기업을 분석했다. Rule of 40은 종목선정 도구로 가치가 있고 Sharpe 비율이 중간 이상이었으며, 롱 포트폴리오 중앙값 종목이 숏 포트폴리오 중앙값 종목을 유의하게 앞섰다. 그러나 중앙값 SaaS 기업은 기준 충족 여부와 무관하게 대체로 마이너스 수익이었다. 밸류에이션을 추가한 "Rule of 65"가 Rule of 40보다 나았다 — [Applied Finance Letters](https://ojs.aut.ac.nz/applied-finance-letters/article/view/761); [MPRA 121568](https://mpra.ub.uni-muenchen.de/121568/1/MPRA_paper_121568.pdf)
- McKinsey(2011–2021년, 소프트웨어 기업 200여 개): 기업들이 Rule of 40을 넘긴 경우는 16%에 불과했다. 기준 이상 기업은 일관되게 더 높은 EV/매출 멀티플을 받았다 — [McKinsey: SaaS and the Rule of 40](https://www.mckinsey.com/industries/technology-media-and-telecommunications/our-insights/saas-and-the-rule-of-40-keys-to-the-critical-value-creation-metric)
- 유럽 SaaS 2019–2023(Gothenburg 석사논문): 2021년부터 Rule of 40 준수 기업이 밸류에이션 프리미엄을 받았다. 수익성 지표 중에서는 매출총이익률만 안정적으로 유의했다 — [GUPEA thesis](https://gupea.ub.gu.se/server/api/core/bitstreams/687c3e47-97e8-4cfa-b0d6-454d1eb8c035/content)

### Inferences
- Rule of 40을 충족한 기업은 이미 높은 멀티플을 받고 있다. 그래서 McKinsey와 Gothenburg 결과에서 보듯 기대수익 우위가 가격에 상당 부분 반영됐을 수 있다. Lee(2024)에서 밸류에이션을 결합한 버전이 더 나았던 것도 같은 맥락이다.
- "매출성장 + 수익성" 스크린의 일반 근거는 Novy-Marx의 GP/A(매출총이익 기반)와 QMJ에서 찾는 편이 더 견고하다(2절).

### Gaps
- Rule of 40의 미국 한정 표본 외 검증이나 거래비용 반영 결과는 찾지 못했다.

## 5. Peter Lynch (GARP, PEG)와 멀티배거 연구

### Takeaway
PEG<1 같은 GARP 규칙은 직관적이지만 동료심사를 거친 미국 표본 외 검증은 드물다. 성과 일부는 적자기업 배제 효과로 설명된다. 멀티배거 연구(Yartseva 2025)의 핵심 결론은 "이익성장이나 모멘텀이 아니라, 작고 싸고(FCF/P, B/M) 수익성 높은 기업을 52주 저점 근처에서 산 경우"가 10배 주식을 예측했다는 것이다. Phelps와 Mayer는 장기 보유(10–30년)를 강조한다.

### Cited Findings
**Lynch / PEG / GARP**
- Validea의 Lynch 모델은 강한 백테스트 성과를 보이지만 가상 결과다. Lynch는 범주별(fast growers 등)로 다른 기준을 적용했다 — [Validea: Peter Lynch](https://zeusnew.validea.com/peter-lynch)
- CFA Institute(2019) "GARP Investing: Golden or Garbage?": PEG<1을 GARP로 정의하면 성과 일부가 단순히 적자 기업을 제외한 효과다. 가치와 성장을 결합하는 것은 학계 연구와 다소 어긋난다 — [CFA Enterprising Investor 2019](https://blogs.cfainstitute.org/investor/2019/03/11/garp-investing-golden-or-garbage)
- CFA Institute(2025): S&P 500 1985–2020년 기준 시장 전체 PEG<1 신호는 1980년대에는 잘 작동했지만 2000년대 이후로는 효과가 약했다(2010년대에는 5번만 발생). PEG는 개별 종목 평가에 더 유용하다 — [CFA Enterprising Investor 2025](https://blogs.cfainstitute.org/investor/2025/02/25/is-the-peg-ratio-a-reliable-market-timing-tool)
- 남아공 JSE(2002–2012): 최저 PEG 5분위가 가치 포트폴리오를 연복리 4.3%p 앞섰고, 24개월 리밸런싱이 3개월이나 12개월보다 나았다(미국 외 표본) — [University of Pretoria repository](https://repository.up.ac.za/handle/2263/29795); [SAJBM](https://sajbm.org/index.php/sajbm/article/download/179/186)

**멀티배거 연구**
- Yartseva(2025), "The Alchemy of Multibagger Stocks," CAFE Working Paper 33(Birmingham City University). 2009–2024년 미국 상장주 중 10배 이상 오른 464개 종목을 분석했다(약 11,600 기업-연도, 150개 이상 변수, 스니펫 기준). 사이즈·가치·수익성(FF 팩터)이 유의한 예측변수였다. FCF/주가가 가장 중요한 동인이었고, 이익성장은 유의하지 않았다. 3개월과 6개월 모멘텀에는 음(−)의 로딩을 보였고, 12개월 고점 근처 종목은 부진했으며, 큰 하락 뒤 12개월 저점 근처가 최적 진입점이었다. 기술 섹터가 중요하지만 지배적이지는 않았다 — [RePEc/IDEAS](https://ideas.repec.org/p/akf/cafewp/33.html); [BCU open access](https://www.open-access.bcu.ac.uk/16180/); [Stockopedia 요약](https://www.stockopedia.com/content/multibaggers-what-a-new-us-study-confirms-about-our-uk-findings-1036614). 2차 요약 간에 수치가 일부 다르다(예: 소형주 연 37.7% 초과수익, FCF 1순위 여부). 원문 확인이 필요하다.
- Thomas Phelps, *100 to 1 in the Stock Market*(1972): 1932–1971년 100배 오른 종목 약 365개(일부 출처는 약 350개)를 분석했다. 10–20년 이상 장기 보유를 강조했고, 마켓 타이밍보다 종목 선택이 중요하다고 봤다 — [Novel Investor notes](https://novelinvestor.com/notes/100-to-1-in-the-stock-market-by-thomas-phelps/?nb=1); [TIP556](https://www.theinvestorspodcast.com/episodes/100-to-1-in-the-stock-market-by-thomas-phelps/)
- Christopher Mayer, *100 Baggers*(2015): 1962–2014년 100배 종목 약 365개를 찾았다(Phelps와 같은 수). "마법의 공식은 없다"고 했고, 100배 달성까지 대략 16–30년이 걸렸다 — [TIP MI276](https://www.theinvestorspodcast.com/millennial-investing/finding-100-bagger-stocks/); [Livewire: 100 Baggers Common Traits](https://livewiremarkets.com/wires/100-baggers-common-traits)

### Inferences
- Yartseva의 결과는 CAN SLIM(신고가와 강한 모멘텀에서 매수)과 정면으로 대비된다. 장기 10배 주식은 "싸고 수익성 있는 소형주가 저점 부근에서 시작한" 경우가 많았다. 다만 이는 사후적으로 선택된 승자 표본의 특성이다. 같은 특성을 가진 종목 전체의 기대수익과는 다르다(생존·선택 편향).
- 무료 구현: FCF/시총, B/M, GP/A, 시가총액, 52주 고점 대비 위치를 EDGAR와 무료 가격 데이터로 계산해 소형 가치·퀄리티 스크린을 만들 수 있다.

### Gaps
- Yartseva 원문(PDF)은 네트워크 제한으로 직접 확인하지 못했다. 계수와 경제적 크기는 원문 확인이 필요하다.
- Lynch 원래 규칙의 미국 표본 외 학술 백테스트는 찾지 못했다.
- "Tony Yiu"의 멀티배거 연구는 출처를 찾지 못했다.

## 6. Bessembinder (2018): 대부분의 주식은 T-bill을 이기지 못한다

### Takeaway
1926년 이후 CRSP 미국 보통주의 과반은 생애 보유수익률이 1개월 T-bill보다 낮다. 시장 전체의 순 부(wealth) 창출은 상위 약 4%(1,092개) 종목이 모두 설명한다. 수익률 분포가 양(+)으로 치우쳐 있기 때문에, 집중된 소수 종목 포트폴리오는 승자를 놓쳐 지수에 뒤질 확률이 높다.

### Cited Findings
- Bessembinder, "Do Stocks Outperform Treasury Bills?" *Journal of Financial Economics* 129(3):440–457, 2018. 1926년 이후 CRSP 보통주의 대다수가 생애 수익률에서 1개월 T-bill을 밑돌았다. 상위 4%가 미국 주식시장 전체의 순 부 창출을 설명하고, 나머지 종목은 합쳐서 T-bill과 비슷했다. 원인은 월간 수익률의 양(+)의 왜도와 복리 효과다. 분산이 부족한 액티브 전략이 대개 시장 평균에 뒤지는 이유도 이것으로 설명된다 — [RePEc](https://econpapers.repec.org/RePEc:eee:jfinec:v:129:y:2018:i:3:p:440-457); [ASU W.P. Carey](https://news.wpcarey.asu.edu/20180917-do-stocks-outperform-treasury-bills); [Paper PDF](https://wpcarey.asu.edu/sites/default/files/2021-10/do-stocks-outperform-treasury-bills.pdf)
- ASU 요약: 약 26,000개 종목 중 1,092개(4.3%)였다. 후속 글로벌 연구에서는 미국 주식의 55.2%, 비미국 주식의 57.4%가 전체 표본에서 1개월 T-bill에 뒤졌다 — [ASU blog](https://blogs.wpcarey.asu.edu/20181212-research-shows-most-stocks-haven%E2%80%99t-outperformed-treasury-bills)
- Morningstar는 2011–2020년 대형주로 재검토한 뒤 "대부분의 주식이 실망스럽다"는 결론에 이견의 여지가 없다고 봤다 — [Morningstar: How Many Stocks Beat the Indexes?](https://www.morningstar.com/markets/how-many-stocks-beat-indexes)

### Inferences
- 종목 선택의 기본값은 지수(코어)이고, 개별 성장주 발굴은 위성(satellite)으로 두는 구조가 근거에 부합한다. 개별 종목 전략은 충분한 분산(수십 종목)과 승자를 오래 보유하는 규칙(Phelps/Mayer)이 있어야 양(+)의 왜도를 잡을 수 있다.

### Gaps
- 2020년대까지 갱신된 Bessembinder 미국 수치(최신 업데이트)는 이번 검색으로 확인하지 못했다.

## 7. 팩터 프리미엄의 발표 후 감소 (McLean & Pontiff 2016)

### Takeaway
학술 논문으로 발표된 97개 예측변수의 롱숏 수익은 표본 외(발표 전) 기간에 26%, 발표 후에 58% 낮아졌다. 차이인 약 32%는 발표된 정보를 이용한 거래 때문으로 추정된다. 미국에서 이 감소는 Jacobs & Müller의 재검증에서도 확인됐다(약 60–66%).

### Cited Findings
- McLean & Pontiff, "Does Academic Research Destroy Stock Return Predictability?" *Journal of Finance*, 2016. 97개 변수의 포트폴리오 수익이 표본 외에서 26%, 발표 후 58% 낮았다. 표본 외 감소분은 데이터마이닝 효과의 상한이고, 32%(58%−26%)는 발표 정보에 기반한 거래 효과로 추정된다 — [Gwern mirror PDF](https://www.gwern.net/doc/economics/2016-mclean.pdf); [Ivey PDF](https://ivey.uwo.ca/media/3775549/pontiff.pdf)
- Jacobs & Müller: 39개 시장 중 신뢰할 만한 발표 후 감소가 나타난 곳은 미국뿐이었다. 미국 감소폭은 동일가중 62%, 가치가중 66%였고, 후속 버전에서는 60%/65%였으며 일부는 일반적 시간 추세일 수 있다 — [HU Berlin PDF](https://www.wiwi.hu-berlin.de/en/Professorships/bwl/finance/seminars/papers-fin-acc-res-seminars/17s/jacobs.pdf); [FoFI 2018](https://wp.lancs.ac.uk/fofi2018/files/2018/03/FoFI-2018-0174-Sebastian-M%25C3%25BCller2.pdf)

### Inferences
- 논문에 나온 초과수익(예: F-score 연 23%, G-score 헤지 10% 이상)은 실전에서 대략 절반 이하로 줄어든다고 가정하는 것이 보수적이다. 거래비용과 공시 시차까지 반영하면 더 줄어든다.
- 그래서 단일 신호보다 여러 근거 있는 팩터(모멘텀, 수익성, 가치/FCF 수익률, 저자산성장)를 결합하는 접근이 더 견고하다. MSCI의 다중팩터 결과도 같은 방향이다(2절).

### Gaps
- 모멘텀, 수익성 등 개별 팩터별 발표 후 감소율은 이번에 따로 확보하지 못했다.
