# 云厂商 CDS 与股价压力监控

## 目标

每天无密钥获取 Oracle、Amazon、Microsoft、Alphabet 和 Meta 的公开 CDS 日终结算价与股票日线，估算风险中性违约概率，并监控“信用恶化 + 股价急跌”的联合压力。

## 文件

- 数据脚本：`scripts/update_cloud_cds_monitor.py`
- 动态页面：`scripts/cloud_cds_dashboard.py`
- CDS 历史：`data/cloud_cds_monitor/cds_history.csv`
- 股价历史：`data/cloud_cds_monitor/stock_history.csv`
- 最新快照：`data/cloud_cds_monitor/latest.json`

## 运行

先确认 conda 环境：

```bash
source $(conda info --base)/etc/profile.d/conda.sh && conda activate py312aiproxy
```

每天执行一次采集：

```bash
python scripts/update_cloud_cds_monitor.py
```

启动动态页面：

```bash
streamlit run scripts/cloud_cds_dashboard.py
```

页面默认地址为 `http://localhost:8501`。侧边栏“立即抓取最新公开数据”按钮也会运行一次相同采集流程。

## 数据与模型

- CDS 主源：[LCH CDSClear Pricing Data](https://www.lseg.com/en/post-trade/clearing/lch-services/cdsclear/essentials/pricing-data)
- 合约：USD / SNRFOR / XR14 / ISDA2014Credit / 100bp，选择距离估值日最接近 5 年的标准到期。
- 无风险利率：[FRED DGS5](https://fred.stlouisfed.org/series/DGS5)
- 股票日线：Yahoo Finance chart endpoint。
- 概率：40% 默认回收率、平坦风险强度、季度 premium/default legs。本地结果是透明近似估算，不是官方 ISDA pricer 输出。

FRED 仅请求最近 60 天。若该辅助利率源临时不可用，脚本使用本地最近一次利率；首次运行且没有本地历史时使用 4% 降级值，并在 `risk_free_rate_status` 标记 `fred`、`local_fallback` 或 `fixed_fallback`。

## 预警逻辑

风险分由四部分组成：

1. 风险中性累计违约概率的绝对水平；
2. CDS 相对云厂商同行中位数和 CDX IG 的偏离；
3. 累积历史足够后，5 个观测日的 CDS 扩宽；
4. 股价 1 日、5 日跌幅与相对 20 日高点回撤。

“急跌共振”在以下任一条件触发：

- 估算 5Y CDS 至少 150bp 且股价 5 日下跌至少 5%；
- CDS 5 个观测日扩大至少 15bp 且股价 20 日回撤至少 8%；
- 股价单日下跌至少 8%。

该信号衡量信用与股价是否同时恶化，**不证明 CDS 导致股价下跌，也不是确定性的交易信号**。

## 免费数据限制

LCH 免费页面稳定提供当前结算快照，不提供可直接批量下载的完整历史。因此 CDS 曲线从首次运行开始积累；脚本以 `valuation_date + symbol` 幂等更新，同一天重复执行不会制造重复点。股票历史每次刷新最近一段时间并按 `date + symbol` 去重。
