# 美国云厂商 CDS 查询与违约率解读

数据截止：2026-07-20（Asia/Shanghai）  
研究对象：Oracle、Amazon、Microsoft、Alphabet；需要扩展时可加入 Meta、IBM、Salesforce  
用途：建立可复核的信用风险监测方法，不构成投资建议

## 一、先说结论

1. **比较云厂商信用风险，最干净的指标是美元高级无担保 5 年期单名 CDS 的 conventional/par spread（基点），不是网页上模糊的“CDS price”。**
2. Oracle 的标准比较口径应固定为：`Oracle Corporation / 5Y / USD / SNRFOR / XR14 / ISDA 2014 / 100bp fixed coupon`。AMZN、MSFT、GOOGL 也用同一口径。
3. 真正连续、可回测的单名 CDS 复合报价主要是付费数据。免费渠道可以看到 ICE/LCH 清算结算价、SEC SBSDR 或交易场所的实际成交，但不能把零散成交当成连续公允价。
4. CDS spread 可以换算为**风险中性隐含违约概率**。在回收率 40%、平坦风险强度的简化假设下：

   `年化风险强度 λ ≈ CDS spread ÷ (1 − Recovery)`

   `T 年累计违约概率 PD(0,T) ≈ 1 − exp(−λT)`

5. 例如 5 年 CDS 为 173bp 时，简化模型给出年化风险强度约 2.88%、5 年累计风险中性违约概率约 **13.43%**。这**不是**“Oracle 未来五年真实违约概率就是 13.43%”，因为价差还包含信用风险溢价、流动性、供需、对冲压力和模型假设。

## 二、应该查询哪一个合约

| 字段 | 统一口径 | 为什么 |
|---|---|---|
| Reference entity | Oracle Corporation 等发行人 | 不要用股票本身或某一只债券代替参照实体 |
| Tenor | 5Y constant maturity | 单名 CDS 最常用、通常流动性最好 |
| Currency | USD | 保证云厂商横向可比 |
| Tier | SNRFOR | 高级无担保债务口径 |
| Doc clause | XR14 | 2014 ISDA、No Restructuring 的北美公司标准口径 |
| Fixed coupon | 100bp | 北美 IG 标准票息；市场风险差异通过 upfront/price 反映 |
| 观察值 | Composite mid conventional spread | 优先于单边 bid、ask 或单笔成交 |

S&P 对 CDX North America IG 的常规价差定义也采用 5Y、USD、100bp、XR14、SNRFOR；ISDA 标准模型的北美公司高级债标准回收率设置为 40%。  
来源：[S&P CDX/iTraxx 价差口径说明](https://www.spglobal.com/spdji/en/documents/indexnews/announcements/20250611-1478486/1478486_cdx-itraxx-spreads-clarification-20250611.pdf)、[ISDA Standard Model fee settings](https://www.cdsmodel.com/fee-computations.html)

### 为什么要盯住合约字段

同一个发行人可能同时出现不同期限、币种、债务层级、文档条款和固定票息。把这些序列混在一起，会产生并不存在的“跳点”。另外，原始 CDS 合约在每年 3、6、9、12 月滚动；做趋势图时最好直接使用供应商提供的 **5Y constant-maturity spread**，否则必须处理 roll date。

## 三、四条查询路径

### 路径 A：专业终端或数据服务——最适合日常监控

#### S&P Global Market Intelligence / Markit

1. 在 Price Viewer、Excel 插件或 API 中搜索发行人。
2. 单名 CDS 可按 `Market Ticker + Tier + Currency + DocClause` 定位；不要凭股票代码猜 CDS 标识符。
3. 选择 5Y、USD、SNRFOR、XR14，导出：
   - composite bid / mid / ask spread；
   - conventional spread；
   - upfront 或 price；
   - recovery assumption；
   - liquidity/quote count；
   - 1Y、3Y、5Y、10Y 全期限曲线（若授权包含）。
4. 频率至少用日终；做事件研究再用盘中快照。

S&P 称其单名 CDS 数据覆盖约 3,800 个实体，提供日内、当日和日终数据，并可通过 API、SFTP、Excel 插件或 Price Viewer 获取。  
来源：[S&P CDS Pricing Data](https://www.spglobal.com/market-intelligence/en/solutions/products/pricing-data-cds)、[Price Viewer Quick Reference](https://assets.marketplace.spglobal.com/SupportLinks/Price_Viewer_Quick_Reference_Guide_20240806-d4126299-783b-4883-836c-4bc12506376e.pdf)

#### Bloomberg Terminal

1. 从 Oracle 的 issuer/company 页面进入 Credit Profile，搜索其 Credit Default Swap securities。
2. 在安全搜索器中核对上述六个字段，再选择 5Y 合约或 5Y composite curve。
3. 打开历史图表，显示 `conventional/par spread`，并叠加：
   - AMZN、MSFT、GOOGL；
   - CDX North America IG；
   - ORCL 一只接近 5 年久期的美元高级债 OAS。
4. 导出日度历史到 Excel。不同数据权限下证券短码可能不同，因此应通过安全搜索器确定，不应照抄网上未经核验的 ticker。

Bloomberg SBSEF 另外提供在其场所成交的单名 CDS 历史价格和成交量，但那是**实际成交样本**，不是完整市场的连续 composite curve。  
来源：[Bloomberg SEF/SBSEF historical data](https://professional.bloomberg.com/products/trading/electronic-markets/venues/swap-execution-facility/)

#### LSEG Workspace / ICE Data

操作逻辑相同：先通过 instrument/reference-data 搜索确定 Oracle 的有效 CDS 标识，再固定 5Y、USD、SNRFOR、XR14。不要自行猜测 RIC。ICE 的商业数据提供单名 CDS 的日内、日终和历史序列。  
来源：[ICE Derivatives Credit Data](https://developer.ice.com/fixed-income-data-services/catalog/ice-data-derivatives-credit-data)

### 路径 B：ICE/LCH 免费清算结算价——适合查看当日水平

- ICE 在官网免费公开指数和 5 年期单名 CDS 的每日 settlement price；完整历史库需要许可。
- LCH CDSClear 页面公开其已清算 CDS 的日度 settlement price、ticker、tier、doc clause、fixed rate 和 maturity。
- 这些结算价由清算会员贡献并用于逐日盯市，质量通常优于随意转载的新闻数字。

入口：  
[ICE 5Y single-name settlement prices](https://www.ice.com/cds-settlement-prices/iceu/single-name-instruments)  
[LCH CDSClear pricing data](https://www.lseg.com/en/post-trade/clearing/lch-services/cdsclear/essentials/pricing-data)

局限：公开页可能显示的是标准合约 **price/settlement price**，而不是直接显示 par spread。若要换成 spread，应用 ISDA Standard Model，并输入交易日、到期日、100bp 固定票息、upfront/price、回收率和当日无风险曲线。

### 路径 C：SEC SBSDR / SBSEF 免费成交披露——适合验证是否真的有交易

单名 CDS 属于 SEC 的 security-based swap 监管范围。Regulation SBSR 要求注册仓库公开交易和定价数据；当前可从 ICE Trade Vault、DTCC DDR 等注册 SBSDR 查信用类 SBS 的公开数据。Bloomberg SBSEF 也提供其场所的日终历史成交。

使用时：

1. 按 reference entity、product identifier、USD、5Y 附近期限筛选 Oracle。
2. 去掉取消、更正和重复生命周期事件。
3. 区分新交易、压缩、清算转移和修订。
4. 同一天多笔成交取 notional-weighted median，不建议用最后一笔直接画线。
5. 若数日没有交易，保持缺失值，不要前向填充后假装市场没变化。

监管成交披露能证明“成交发生在什么价”，但单名 CDS 较稀疏时，无法替代多做市商 composite quote。  
来源：[SEC Security-Based Swap Data Repositories](https://www.sec.gov/about/divisions-offices/division-trading-markets/security-based-swap-markets/security-based-swap-data-repositories)、[SEC 对单名 CDS 监管说明](https://www.sec.gov/newsroom/press-releases/2019-263)

### 路径 D：没有 CDS 权限时，用债券 OAS 做替代验证

1. 在 FINRA Fixed Income Data 搜索 Oracle Corporation 的美元高级债。
2. 选择流动性较好、剩余期限约 4—7 年、结构简单、非可转债的债券。
3. 记录实际成交价/yield，并用 Bloomberg、LSEG 或债券分析工具计算 G-spread、Z-spread 或 OAS。
4. 用相同剩余期限美国国债或 SOFR 曲线作为基准，不要只比较绝对收益率。
5. 计算 `CDS-bond basis = CDS spread − bond spread`，并观察两个市场是否同时走弱。

FINRA 明确说明 TRACE 展示的是已执行债券交易而非报价，公开页面可提供单只证券最长三年逐笔数据和更长期日终数据。  
来源：[FINRA Corporate & Agency Trade Activity Data](https://www.finra.org/finra-data/fixed-income/about-cna-trade)

## 四、price、upfront、spread 为什么容易看反

北美 IG 标准单名 CDS 的季度票息固定为 100bp。市场公允 spread 若高于 100bp，保护买方还要支付 upfront；若低于 100bp，保护买方通常会收到 upfront 调整。

因此：

- **conventional/par spread 上升**：保护变贵，市场信用风险判断恶化；
- 对 100bp 固定票息的某些 settlement price 报价，**price 下跌**可能对应 spread 上升；
- upfront 的正负号可能因平台采用保护买方还是卖方视角而相反。

最安全的监控字段始终是以 bp 表示的 `5Y conventional spread`。只有 price/upfront 时，再用 ISDA 官方模型转换。ISDA 公开模型的目的正是统一固定票息合约在 upfront 与 spread 之间的换算。  
来源：[ISDA CDS Standard Model](https://www.cdsmodel.com/)

## 五、从 CDS spread 推算隐含违约概率

### 1. 快速近似

假定：

- 风险强度在五年内恒定；
- 违约回收率 `R = 40%`；
- 忽略季度付费、应计利息和贴现的二阶影响。

则：

```text
s = CDS spread / 10,000
λ ≈ s / (1 - R)
5Y PD ≈ 1 - exp(-λ × 5)
```

Excel 公式（A2 为 spread，单位 bp；B2 为回收率）：

```text
年化风险强度 = A2/10000/(1-B2)
五年累计PD   = 1-EXP(-(A2/10000/(1-B2))*5)
```

### 2. 常用速查表（回收率 40%）

| 5Y CDS spread | 近似年化风险强度 | 近似 5Y 累计风险中性 PD |
|---:|---:|---:|
| 40bp | 0.67% | 3.28% |
| 50bp | 0.83% | 4.08% |
| 100bp | 1.67% | 8.00% |
| 139bp | 2.32% | 10.94% |
| 173bp | 2.88% | 13.43% |
| 200bp | 3.33% | 15.35% |
| 500bp | 8.33% | 34.08% |

### 3. 回收率敏感性

同样是 173bp：

| 假设回收率 | 近似 5Y 累计风险中性 PD |
|---:|---:|
| 20% | 10.25% |
| 40% | 13.43% |
| 60% | 19.45% |

给定同一 spread，假设回收率越高，每次违约造成的损失越小，因此模型必须用更高的违约强度解释同样的保护费。

### 4. 正式计算

正式估值应使用 ISDA CDS Standard Model，以 SOFR/RFR 曲线贴现，按季度 premium leg 与 default/protection leg 逐期求平衡，并从 1Y、3Y、5Y、7Y、10Y 报价 bootstrap 分段 hazard curve。简化公式只适合快速解释，不能代替成交估值或风险资本计算。

## 六、ORCL 当前案例应该怎么读

一个可公开检索但尚未用商业终端二次核验的市场快照显示：Oracle 5Y CDS 从一年前低于 40bp 扩大到 2026-07-08 左右约 173bp。该数字适合说明方法，不应冒充 2026-07-20 的实时结算价。  
二手来源：[S3 Partners, 2026-07-08](https://www.s3partners.com/articles/oracle-longs-step-aside-while-shorts-press-their-bets)

若 173bp 的输入无误：

- 40% 回收率简化模型：5Y 风险中性累计 PD 约 **13.43%**；
- 一年前 40bp 对应约 **3.28%**；
- 这表示市场尾部风险定价显著上升，不等于现实世界违约概率从 3.28% 精确升到 13.43%。

这次扩宽有基本面交叉证据：Oracle 披露 FY2026 债务融资 430 亿美元、资本开支 556.63 亿美元、过去十二个月自由现金流为负 236.86 亿美元；公司仍预计 FY2027 通过债务和股权合计融资约 400 亿美元。S&P 最新信用概况已将 Oracle 列为 BBB-，即最低投资级；公开市场报道显示该调整于 2026-07-09 发生，短期评级为 A-3、展望稳定。  
来源：[Oracle FY2026 results](https://investor.oracle.com/investor-news/news-details/2026/Oracle-Announces-Record-Q4-and-FY-2026-Results-Driven-by-Cloud-Infrastructure--Cloud-Applications/)、[S&P 最新 S&P 500 信用概况](https://www.spglobal.com/spdji/en/documents/additional-material/sp-ratings-sp-500-credit-profile.pdf)、[评级调整日期与完整等级报道](https://www.streetinsider.com/Credit%2BRatings/S%26P%2BDowngrades%2BOracle%2BTo%2Bbbb-A-3%3B%2BOutlook%2BStable/26752616.html)

正确判断是：**ORCL 的相对信用风险、融资成本和尾部风险显著上升，并且得到现金流与评级变化的确认；但仅凭 5Y CDS 不能断言公司有约 13% 的真实违约概率。**

## 七、怎样把走势变成可执行的风险信号

每天保存以下列：

```text
date, issuer, spread_5y_mid_bps, bid_bps, ask_bps,
cdx_ig_bps, bond_oas_bps, recovery_assumption,
quote_count_or_volume, rating, source
```

然后计算：

1. `Δ1D、Δ5D、Δ20D`：短期扩宽速度；
2. `3Y percentile / z-score`：是否进入自身历史极端；
3. `issuer spread − peer median`：ORCL 相对 AMZN/MSFT/GOOGL 的公司特异风险；
4. `issuer spread − β × CDX IG`：剔除大盘信用风险后的残差；
5. `CDS spread − comparable bond OAS`：CDS-bond basis；
6. 1Y/3Y/5Y 曲线：若短端快速追上甚至高于长端，通常比单纯 5Y 扩宽更值得警惕；
7. bid-ask 和成交/报价数：区分真实重定价与流动性噪音。

### 判断框架

| 状态 | 市场表现 | 需要的确认 | 含义 |
|---|---|---|---|
| 绿色 | CDS 随 CDX 同步或收窄 | 债券 OAS 稳定 | 更多是大盘波动或风险改善 |
| 黄色 | ORCL 明显跑输同行，5Y 持续扩宽 | 债券 OAS、评级展望至少一项确认 | 公司特异信用压力上升 |
| 橙色 | CDS、债券 OAS 同时急扩，bid-ask 变宽 | 现金流、融资计划、评级动作确认 | 再融资和基本面风险正在重新定价 |
| 红色 | 短端倒挂、多个期限跳升、成交活跃 | 流动性吃紧、契约/抵押品问题或评级跌破 IG | 市场开始交易近端信用事件风险 |

不要使用固定的“超过 100bp 就会违约”规则。更可靠的是看**水平、速度、相对同行、相对指数、期限结构、流动性和基本面确认**是否同时恶化。

## 八、如何从风险中性 PD 走向现实世界 PD

建议保留三套概率，不要强行合并成一个假精确数字：

1. **CDS-implied Q-PD**：用 ISDA 模型算出的风险中性概率，反映市场定价和风险厌恶；
2. **Rating historical P-PD**：用 S&P/Moody's 年度违约研究中相同评级、相同期限、同一经济周期的历史累计违约率；
3. **Fundamental/structural PD**：基于净债务、利息覆盖、自由现金流、到期墙、资本开支承诺、客户集中度及股权波动的情景模型。

实际决策时，CDS 最适合回答“市场认为风险比昨天/同行提高了多少”，评级历史数据更适合给现实世界基准概率，基本面模型则解释风险是否会兑现。若三者同向恶化，信号可信度才高。

## 九、对抗式审查：最容易翻车的五点

1. **把 settlement price 的下跌看成风险下降**：方向可能正好相反；统一转换为 conventional spread。
2. **把零散成交当连续市场价**：SEC/SBSEF 数据有成交选择偏差；用 composite quote 或清算结算价交叉验证。
3. **忽略 roll 和合约字段**：会制造虚假跳点；固定 USD/SNRFOR/XR14/ISDA2014/5Y。
4. **把风险中性 PD 当真实预测**：会高估精度；同时报告回收率敏感性和历史评级 PD。
5. **只盯 ORCL 绝对 spread**：宏观风险扩宽也会推高所有 CDS；必须与 CDX IG、同行 CDS 和债券 OAS 做相对比较。

## 十、最省事的实施方案

- **有 Bloomberg/LSEG/S&P 权限**：每天导出五家 5Y conventional spread + CDX IG + 一只可比债 OAS；这是首选。
- **只有免费数据**：每天定时保存 ICE/LCH 5Y settlement price，使用 ISDA 模型转为 spread；再用 FINRA TRACE 债券成交和 SEC SBSDR 成交做验证。免费方案可行，但历史需要从现在开始自行积累。
- **只想看 ORCL 是否继续恶化**：至少同时盯 `ORCL 5Y CDS、ORCL 5Y 附近债券 OAS、CDX IG、ORCL/同行 CDS 比值、S&P/Moody's 评级动作、未来 24 个月融资与到期墙`。
