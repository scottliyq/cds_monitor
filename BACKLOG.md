# BACKLOG

## 2026-07-20

- 将数据采集/处理与 Streamlit UI 拆分为两个独立运行边界。
- 新增 Supabase Repository：后台使用 secret key 批量 upsert，UI 使用 publishable key 游标分页只读。
- 新增 CDS 历史、股票历史和最新快照 migration，包含唯一约束、索引、最小权限与 RLS。
- 移除 UI 对本地 CSV/JSON 和采集子进程的运行时依赖。
- 新增架构决策记录、配置说明与 Supabase/页面数据访问测试。
- 兼容 `.env` 中带 `/rest/v1` 后缀的 Supabase URL，避免客户端重复拼接 REST path。
- 首次 Supabase 同步验证成功；抑制 `httpx/httpcore` INFO 请求日志，避免输出项目请求 URL。
- 基于现有 Supabase CDS/股票历史派生综合风险历史，严格按估值日截断股票数据，避免未来数据穿越。
- Streamlit 新增统一历史窗口、数据覆盖指标、综合风险阈值图、股价压力图与风险恶化/改善摘要。
- 最新风险卡片改用当前回收率重算结果，保证情景滑块与风险分同步。
- 历史风险计算先向量化生成每日股票指标，再按 CDS 日期取最近数据，避免随历史增长重复计算滚动窗口。
- 新增 SPCX、NBIS、CRWV 行情采集与 UI 展示；CRWV 接入 LCH 500bp CDS，SPCX/NBIS 在无公开 CDS 时作为股票压力观察标的，且不影响整批同步。
- 新增基于 Python `schedule` 的常驻调度入口和 YAML 配置，支持时区、星期、执行时间、启动即运行及采集参数校验；单次失败不终止后续调度。
- 新增根目录 `requirements.txt`，锁定后台、UI、Supabase、YAML 调度及测试检查所需的直接依赖版本，便于 Ubuntu 等新环境一次安装。
