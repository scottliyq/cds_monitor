# Cloud CDS Monitor

面向美国大型云厂商的信用风险监控器。后台每天从免费公开源获取 CDS 日终结算价和股票日线，估算 5 年期 CDS spread、风险中性累计违约概率，并用“信用恶化 + 股价下跌”的共振信号辅助预警。处理结果写入 Supabase，Streamlit UI 只从 Supabase 读取。

当前覆盖：

- Oracle（ORCL / OCI）
- Amazon（AMZN / AWS）
- Microsoft（MSFT / Azure）
- Alphabet（GOOGL / Google Cloud）
- Meta（META，作为 AI hyperscaler 参考样本）
- CoreWeave（CRWV / AI Cloud，LCH CDS + 股票）
- SpaceX（SPCX，股票风险观察）
- Nebius（NBIS，股票风险观察）

`SPCX` 与 `NBIS` 当前未出现在 LCH 免费单名 CDS 列表中，因此页面只展示股票收益、回撤、波动率和压力分，不生成 CDS、风险中性违约概率或综合信用风险分。`CRWV` 使用 LCH 的 500bp 固定票息合约，其余现有发行人使用各自在 LCH 数据中的配置票息。

## 主要功能

- 从 LCH CDSClear 免费日终数据选择标准北美 5Y 单名 CDS 合约。
- 由结算价反推 conventional spread、平坦风险强度和到期累计违约概率。
- 获取 CDX.NA.IG 5Y 作为投资级信用市场基准。
- 获取股票历史，计算 1/5/20 日收益、20 日回撤和年化波动率。
- 合并绝对信用风险、同行偏离、CDS 扩宽与股价急跌，生成分级预警。
- 以 Supabase/Postgres 持久化历史；相同估值日重复运行时原子 upsert。
- 提供只读 Streamlit 页面，可筛选公司、调整回收率并观察 CDS、综合风险分与股价压力走势。
- 在每个历史 CDS 估值日仅使用当日及之前的股价，重算可复核的历史风险分，避免未来数据穿越。

## 项目结构

```text
cds_monitor/
├── README.md
├── BACKLOG.md
├── docs/adr/
│   └── 0001-separate-collection-and-ui-with-supabase.md
├── scripts/
│   ├── supabase_repository.py       # Supabase 配置、分页读取与批量 upsert
│   ├── update_cloud_cds_monitor.py  # 异步采集、定价、Supabase 写入与预警计算
│   └── cloud_cds_dashboard.py       # Supabase 只读 Streamlit 看板
├── supabase/migrations/
│   └── 202607200001_cloud_monitor.sql
├── tests/
│   ├── test_cloud_cds_dashboard.py
│   ├── test_supabase_repository.py
│   └── test_update_cloud_cds_monitor.py
├── data/cloud_cds_monitor/
│   ├── cds_history.csv              # 迁移前本地历史，仅作为旧产物保留
│   ├── stock_history.csv
│   └── latest.json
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

运行依赖包括 `pandas`、`requests`、`structlog`、`streamlit`、`plotly`、`supabase`、`python-dotenv`、`schedule` 和 `PyYAML`；测试使用 `pytest`。

在新环境中安装完整依赖：

```bash
python -m pip install -r requirements.txt
```

项目根目录 `.env` 需要以下变量；不要把 key 写入代码或提交到 Git：

```dotenv
SUPABASE_URL=...
SUPABASE_SECRET_KEY=...       # 仅后台使用
SUPABASE_PUBLISHABLE_KEY=...  # 仅 UI 使用
```

`SUPABASE_URL` 可以填写项目根 URL，也兼容 Supabase REST endpoint 的 `/rest/v1` 后缀；加载时会规范化为 `supabase-py` 需要的项目根 URL。

首次运行前，在目标 Supabase 项目执行 [migration](supabase/migrations/202607200001_cloud_monitor.sql)。migration 创建三张表、幂等唯一约束、查询索引和 RLS：UI 角色只有 `SELECT` 权限，后台角色可以查询、插入和更新，但不能删除。

## 获取每日数据

采集脚本每次启动立即执行一次，不在进程内循环：

```bash
cd /Users/scottliyq/go/codex_space/cds_monitor
python scripts/update_cloud_cds_monitor.py
```

常用参数：

```bash
python scripts/update_cloud_cds_monitor.py \
  --recovery-rate 0.40 \
  --timeout-seconds 30 \
  --stock-range 1y \
  --log-level INFO
```

## YAML 定时更新

常驻调度入口使用 Python `schedule` 包，并从 [config/cloud_cds_schedule.yaml](config/cloud_cds_schedule.yaml) 读取配置：

```bash
cd /Users/scottliyq/go/codex_space/cds_monitor
python scripts/schedule_cloud_cds_monitor.py \
  --config config/cloud_cds_schedule.yaml
```

默认配置为北京时间周一至周五 09:00 执行，每 30 秒检查一次待运行任务，进程启动时不立即同步。配置字段：

- `scheduler.timezone`：IANA 时区，例如 `Asia/Shanghai`；
- `scheduler.poll_interval_seconds`：任务检查间隔，允许 1–60 秒；
- `scheduler.run_on_startup`：是否在调度进程启动后立即同步一次；
- `scheduler.jobs[].days`：执行星期，使用小写英文星期名；
- `scheduler.jobs[].at`：24 小时制 `HH:MM`；
- `update`：回收率、请求超时、股票历史范围和日志级别。

调度器是常驻进程，终端或机器关闭后不会继续运行；修改 YAML 后需要重启进程。单次任务失败只记录结构化日志，后续周期仍会继续。Supabase 唯一键保证同一日期重复执行不会产生重复行。

## 启动动态页面

```bash
cd /Users/scottliyq/go/codex_space/cds_monitor
streamlit run scripts/cloud_cds_dashboard.py
```

默认访问地址为 [http://localhost:8501](http://localhost:8501)。页面侧边栏的“重新读取 Supabase”按钮只清除 5 分钟页面缓存并重新查询，不会触发后台采集。

页面只使用 `.env` 中的 `SUPABASE_PUBLISHABLE_KEY`，不会持有后台 key、访问本地数据文件或启动采集子进程。

页面包括：

- 当前 CDS、违约概率和预警级别总览；
- 各公司 CDS 与 CDX IG 横向比较；
- 1个月、3个月、6个月、1年或全部历史窗口；
- 综合风险分历史、30/50/70 分级阈值和相对上次观测的恶化/改善摘要；
- 由1日跌幅、5日跌幅与20日回撤构成的每日股价压力走势；
- CDS 历史走势和股价归一化走势；
- 风险中性违约概率与 20 日股价回撤的共振散点图；
- 可调整回收率的情景重估；
- 预警原因和原始合约字段明细。

## 违约概率模型

默认模型采用：

- 40% 回收率；
- 平坦风险强度；
- 季度 premium leg / default leg；
- LCH 结算价、发行人实际固定票息与约 5 年剩余期限。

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

测试覆盖结算价反推 spread/PD、5Y 合约筛选、CDX 选择、风险预警、历史时点对齐、股价压力、Supabase 分页/upsert 和 UI 只读数据加载。

## 免费数据限制

- LCH 免费页面主要提供当前日终快照，完整 CDS 历史需从后台首次写入 Supabase 后自行积累。
- 免费端点没有 SLA，字段或页面结构改变可能导致采集失败。
- CDS 与股票估值日期可能相差 1–2 个工作日，页面分别展示二者日期。
- 透明近似模型不是官方 ISDA Standard Model，不能替代交易终端报价、正式估值或投资建议。
