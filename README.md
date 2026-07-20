# Cloud CDS Monitor

面向美国大型云厂商的本地信用风险监控器。它每天从免费公开源获取 CDS 日终结算价和股票日线，估算 5 年期 CDS spread、风险中性累计违约概率，并用“信用恶化 + 股价下跌”的共振信号辅助预警。

当前覆盖：

- Oracle（ORCL / OCI）
- Amazon（AMZN / AWS）
- Microsoft（MSFT / Azure）
- Alphabet（GOOGL / Google Cloud）
- Meta（META，作为 AI hyperscaler 参考样本）

## 主要功能

- 从 LCH CDSClear 免费日终数据选择标准北美 5Y 单名 CDS 合约。
- 由结算价反推 conventional spread、平坦风险强度和到期累计违约概率。
- 获取 CDX.NA.IG 5Y 作为投资级信用市场基准。
- 获取股票历史，计算 1/5/20 日收益、20 日回撤和年化波动率。
- 合并绝对信用风险、同行偏离、CDS 扩宽与股价急跌，生成分级预警。
- 以 CSV/JSON 持久化历史；相同估值日重复运行时幂等更新。
- 提供 Streamlit 动态页面，可筛选公司、调整回收率、观察 CDS 与股价走势，并手动刷新数据。

## 项目结构

```text
cds_monitor/
├── README.md
├── scripts/
│   ├── update_cloud_cds_monitor.py  # 异步采集、定价、历史写入与预警计算
│   └── cloud_cds_dashboard.py       # Streamlit 动态看板
├── tests/
│   └── test_update_cloud_cds_monitor.py
├── data/cloud_cds_monitor/
│   ├── cds_history.csv              # CDS 历史，valuation_date + symbol 唯一
│   ├── stock_history.csv            # 股票历史，date + symbol 唯一
│   └── latest.json                  # 最新信用、股票和预警快照
├── reports/
│   ├── cloud_cds_monitor.md         # 使用方法、模型与限制
│   └── 美国云厂商_CDS查询与违约率解读.md
└── output/playwright/cloud_cds_monitor/
    └── *.png                        # 页面验证截图
```

## 数据来源

| 数据 | 免费来源 | 用途 |
|---|---|---|
| 单名 CDS 结算价 | [LCH CDSClear Pricing Data](https://www.lseg.com/en/post-trade/clearing/lch-services/cdsclear/essentials/pricing-data) | 估算发行人 5Y CDS 与违约概率 |
| CDX.NA.IG | LCH CDSClear | 衡量相对投资级信用市场的风险溢价 |
| 5 年期美债收益率 | [FRED DGS5](https://fred.stlouisfed.org/series/DGS5) | 定价模型贴现率 |
| 股票日线 | Yahoo Finance chart endpoint | 收益、回撤、波动率和共振预警 |

FRED 暂时不可用时，采集器优先使用本地最近一次利率；没有历史时使用 4% 固定降级值。实际采用的来源记录在 `risk_free_rate_status` 字段中。

## 环境

项目使用 Python 3.12 和 conda 环境 `py312aiproxy`。运行前激活环境：

```bash
source "$(conda info --base)/etc/profile.d/conda.sh"
conda activate py312aiproxy
```

运行依赖包括 `pandas`、`requests`、`structlog`、`streamlit` 和 `plotly`；测试使用 `pytest`。

## 获取每日数据

采集脚本每次启动立即执行一次，不在进程内循环：

```bash
cd /Users/scottliyq/go/codex_space/cds_monitor
python scripts/update_cloud_cds_monitor.py
```

常用参数：

```bash
python scripts/update_cloud_cds_monitor.py \
  --data-dir data/cloud_cds_monitor \
  --recovery-rate 0.40 \
  --timeout-seconds 30 \
  --stock-range 1y \
  --log-level INFO
```

要实现无人值守的“每天获取”，应由 macOS `launchd`、cron 或其他任务调度器每天调用一次上述命令。建议在美股收盘且 LCH 日终数据发布后运行；周末重复执行不会制造重复记录。

## 启动动态页面

```bash
cd /Users/scottliyq/go/codex_space/cds_monitor
streamlit run scripts/cloud_cds_dashboard.py
```

默认访问地址为 [http://localhost:8501](http://localhost:8501)。页面侧边栏的“立即抓取最新公开数据”按钮会调用同一采集脚本。

页面包括：

- 当前 CDS、违约概率和预警级别总览；
- 各公司 CDS 与 CDX IG 横向比较；
- CDS 历史走势和股价归一化走势；
- 风险中性违约概率与 20 日股价回撤的共振散点图；
- 可调整回收率的情景重估；
- 预警原因和原始合约字段明细。

## 违约概率模型

默认模型采用：

- 40% 回收率；
- 平坦风险强度；
- 季度 premium leg / default leg；
- LCH 结算价、100bp 固定票息与约 5 年剩余期限。

页面中的 PD 是由市场价格反推的**风险中性到期累计违约概率**，包含风险溢价和流动性影响，不等于评级机构的历史违约率，也不应直接解释为公司未来五年真实违约频率。它适合做同一发行人的时间序列监控、同行比较和情景分析。

## 预警逻辑

综合风险分考虑：

1. 风险中性累计违约概率的绝对水平；
2. CDS 相对云厂商同行中位数及 CDX IG 的偏离；
3. 有足够历史后，最近 5 个 CDS 观测日的扩宽；
4. 股票 1 日、5 日跌幅与相对 20 日高点的回撤。

“急跌共振”满足任一条件即触发：

- 估算 5Y CDS 不低于 150bp，且股票 5 日跌幅不低于 5%；
- CDS 最近 5 个观测日扩大至少 15bp，且股票 20 日回撤不低于 8%；
- 股票单日跌幅不低于 8%。

该信号用于识别信用市场和股票市场是否同步恶化，不证明 CDS 导致股价下跌，也不是确定性交易信号。仅有一个 CDS 估值日时只能做横向比较；持续每日运行后才会形成有意义的趋势和变化率。

## 测试

```bash
cd /Users/scottliyq/go/codex_space/cds_monitor
pytest -q tests/test_update_cloud_cds_monitor.py
```

测试覆盖结算价反推 spread/PD、5Y 合约筛选、CDX 选择、风险预警和历史幂等写入。

## 免费数据限制

- LCH 免费页面主要提供当前日终快照，完整 CDS 历史需从本项目首次运行后自行积累。
- 免费端点没有 SLA，字段或页面结构改变可能导致采集失败。
- CDS 与股票估值日期可能相差 1–2 个工作日，页面分别展示二者日期。
- 透明近似模型不是官方 ISDA Standard Model，不能替代交易终端报价、正式估值或投资建议。
