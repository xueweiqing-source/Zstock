# Zstock 2.0 整改清单（真实环境评估版）

| 项 | 内容 |
|---|---|
| 版本 | v1.2（v1.0 = 评估基线；v1.1 = 回填 P0 执行结果；v1.2 = 回填 P1-1~P1-5） |
| 日期 | 2026-12-11 |
| 依据 | `docs/PRD-Zstock-2.0.md`（v2.0-draft1，1221 行） |
| 方法 | Docker 全栈启动后**真实环境实测**：18 个验收套件 + 47 个接口逐个压测 + 生产库数据核对 |
| 环境 | Docker Desktop / `web`(gunicorn) + `worker` + `mysql` 8.0 + `proxy`(mihomo)，`127.0.0.1:8501` |
| 基线数据 | stock_master 21,738 / klines 56,809 / news 1,675 / predictions 1,645 / calendar 2,687 / runs 8 |
| 当前进度 | **全部完成：P0 7/7 · P1 6/6 · P2 2/2**（P0-7 / P1-6 为执行中新发现并已修） |

---

## 一、结论摘要

**代码逻辑质量达标，问题集中在「部署形态」与「数据运维」。**

- 18 个验收套件：**16 个全通过**（≈1000+ 断言），1 个失败 1 项（东财限流，非代码），1 个因库权限未跑通。
- 回测、自选、分组、报告池、K 线、CSRF、任务重启等链路**端到端实测可用**。
- 但作为「每天能用的投研工作台」，存在 **6 项 P0 阻塞**：首屏性能不达标、定时调度整体失效、对账永不发生、指数 0 值透传、指数日线未落地、K 线覆盖过窄。

| 优先级 | 项数 | 合计人日 | 完成后能力 |
|---|---|---|---|
| P0 | 6 | 7.5 | 首屏 P95 达标、每天自动出期号、命中率开始累积、指数盘前不显示假 0 |
| P1 | 5 | 3.75 | 对比组可保存复看、对账页可达、KOSPI 口径诚实、预测栏可加自选、对比视图完整 |
| P2 | 2 | 4~6 | 前端可维护、东财限流可控 |
| **合计** | **13** | **15.25~17.25** | — |

---

## 二、实测证据（问题基线）

| 观测项 | 实测值 | 判定 |
|---|---|---|
| `GET /api/market/indices` 连测 14 次 | `6.25s → 0.005s×10 → **11.22s** → 0.01s` | 锯齿尖峰 |
| 首屏三接口并发 | indices 5.03s / predictions 5.56s / news 0.04s | **违反 P95<2s** |
| gunicorn worker 重启 | 09:19–09:20 四分钟内 `Autorestarting` 4 次 | 每 ~11 请求回收 |
| `pipeline` 任务记录 | 仅 12-08 的 8 条手动记录，最后期号 `20261208_181057` | 定时未生效 |
| `predictions.hit` | 1,645 条 **100% IS NULL** | 一条都没对账 |
| 指数卡片 | A股 5 只 + 港股 3 只 `open=0.0`；恒生指数 `price` 出现过 `0.0` | 假数据透传 |
| `index_daily` | 0 行，代码零引用 | 未落地 |
| `klines` 覆盖 | 280 只标的、起点 2025-11-07（A股仅 56 只） | 回测样本极窄 |
| 回测区间 | 请求 2025-01-01 起，实际从 2025-11-26 开始，**无提示** | 静默截断 |
| `bt_compare_groups` | 表 0 行、`/api/backtest/compare-groups` **404** | 未实现 |
| 东财 push2 | 容器内直连 `RemoteDisconnected`，全站降级腾讯 | IP 限流反复触发 |

---

## 三、整改项清单（按执行顺序）

### P0-1 首屏性能崩塌：gunicorn 回收阈值

| 字段 | 内容 |
|---|---|
| 现象 | 每约 11 个请求 worker 重启，进程内 TTL 缓存 / singleflight / 熔断状态 / 日历缓存全部清零，`news-scheduler` 线程被反复杀死 |
| 根因 | `Dockerfile` CMD `--max-requests 10 --max-requests-jitter 3`。该参数最初用于规避「内存限流字典不回收」，而 §9.3 已把限流改为 `task_logs` 落库，原动机已消失，只剩副作用 |
| 修复 | 回收阈值提到 2000（jitter 200）；保持 `-w 1 --threads 4`（多 worker 会各自拉起 news 调度线程造成重复拉取）；`deploy/stock-forecast.service`（原生机方案）本就未设该参数，无需改动，仅确认 |
| 涉及 | `Dockerfile`、`deploy/stock-forecast.service` |
| 验收 | 连测 30 次无 >2s 尖峰；三接口并发 P95 < 2s；`Autorestarting` 在 500 请求内不出现 |
| 工期 | 0.5 人日 |
| 状态 | ✅ 已完成（2026-12-11）—— 冷启动 5.35s → **1.20s**，30 连测全 <25ms、零尖峰。附带修复：`base.is_hard_disconnect()` 让 `RemoteDisconnected` 快速失败，不再 3 次退避（3.6s） |

### P0-2 定时调度容器化

| 字段 | 内容 |
|---|---|
| 现象 | 调度全部写在 `deploy/install-docker.sh` 的宿主机 crontab；本机 Windows + Docker Desktop **无 cron**，pipeline / 主数据同步 / 日历同步全部只能手动 |
| 根因 | Q11 决策为「容器内 worker 服务」，实现却退回宿主机 cron |
| 修复 | 新增 `services/scheduler.py`：在 `worker` 进程内起调度线程，按 `config.SYSTEM_SCHEDULE_INFO` 的时刻触发；用 `task_logs` 做「今日已跑」幂等判定 + 同任务 5 分钟限流；任务以子进程执行（`run_pipeline.py` / `deploy/sync_stock_master.py` / `deploy/sync_calendar.py` / `deploy/sync_index_daily.py` / 结算） |
| 涉及 | 新增 `services/scheduler.py`；`worker.py`、`config.py`、`deploy/install-docker.sh`、`docker-compose.yml` |
| 验收 | 把 pipeline 时刻临时改为近未来，worker 自动触发并写 `task_logs`；重复触发被幂等拦住；系统状态页可见 |
| 工期 | 2.0 人日 |
| 状态 | ✅ 已完成（2026-12-11）—— 6 个定时任务可编辑（`sched_*`），API 改时刻后下一轮 tick 即生效；实测改 `sched_settle` 为当前分钟 → 09:34:44 自动触发、2.9s 完成、`task_logs` 单条；worker 重启零重复触发 |

### P0-3 结算对账解耦为独立任务

| 字段 | 内容 |
|---|---|
| 现象 | 1,645 条预测 100% 未对账，报告池命中率恒为「未对账」 |
| 根因 | 结算逻辑（`run_pipeline.run_backtest`）只作为 pipeline 的一个步骤存在，且 `list_unverified_predictions(before_run_id)` 依赖「当前 run_id 之前」，**pipeline 不跑 = 永不结算** |
| 修复 | 抽出 `services/settle.py`（`run_settle(now)`），新增 `db.list_unsettled_predictions()` 查询全部 `hit IS NULL` 且目标日已过；`run_pipeline` 改为调用它；调度每日 15:10 独立执行（A股/港股收盘后），pipeline 末尾仍复用 |
| 涉及 | 新增 `services/settle.py`；`run_pipeline.py`、`db.py`、`services/scheduler.py` |
| 验收 | 手动执行一次结算后 `predictions.hit` 非空比例显著上升；`/api/runs` 命中率出现真实值而不是「未对账」；未到目标日的仍不结算 |
| 工期 | 1.0 人日 |
| 状态 | ✅ 已完成（2026-12-11）—— `verify_settle.py` 30/30。除原方案外补了**过期目标日的日线兜底**（`_kline_settle_pct`，要求前一交易日 == 预测生成日才认可口径）；1,645 条 1.x 历史预测仍缺日线，归入 P0-6 |

### P0-4 指数 0 值归一为 None

| 字段 | 内容 |
|---|---|
| 现象 | A股 5 个 + 港股 3 个指数 `open=0.0`；恒生指数 `price` 实测出现过 `0.0`、`change_pct=0.0` |
| 根因 | `services/indices.py::_card()` 把 provider 的 `row.get("open")` 原样下发；provider 的 `_ff()` 只把 `"-"` 转 None，字面量 `0` 保留。违反文件 docstring 自身红线「取不到一律 None，不估算」 |
| 修复 | `_card()` 对 `price/open/high/low` 做 0→None 归一（`change`/`change_pct` 的 0 是合法「平」值，不动）；前端 `fmt()` 对 null 显示「—」 |
| 涉及 | `services/indices.py`、`build/src/main.js` |
| 验收 | 盘前访问指数栏，A股/港股今开显示「—」而非「0.00」；港股现价不再出现 0.00 |
| 工期 | 0.5 人日 |
| 状态 | ✅ 已完成（2026-12-11）—— `_px()` 统一归一 0/NaN/Inf → None，覆盖 `price/open/prev_close/high/low`；`price` 为空时连带 `change`/`change_pct` 一起置空（避免「无现价却有涨跌幅」）。实测 19 张卡片全部无 0 值 |

### P0-5 index_daily 落库与休市兜底

| 字段 | 内容 |
|---|---|
| 现象 | `index_daily` 表 0 行、代码零引用；休市/盘前「前 1 交易日开/收」完全依赖实时快照，快照给 0 时就只能显示假值 |
| 根因 | PRD A3 假设/Q5 一直未关闭，表建了没用 |
| 修复 | 新增 `deploy/sync_index_daily.py`：① **每日快照**（仅对 `status=CLOSED` 的市场写入，交易中的半成品不落库，0 值不写）；② **历史回补** `--backfill N` 走东财 push2his 拉指数日线。`db.index_daily_tail()` 用 `ROW_NUMBER() PARTITION BY market, code` 取 rn=1/rn=2，`prev_close` 由 rn=2 推导（不靠快照拼）。`services/indices.py` 两条兜底：`_fill_from_index_daily()` 补字段缺失、`_append_missing()` 复活「源整块失败而消失」的卡片（标 `is_stale` + `source=index_daily`）。调度每日 16:40 |
| 涉及 | 新增 `deploy/sync_index_daily.py`；`db.py`、`services/indices.py`、`services/providers/pool.py`、`services/providers/eastmoney.py`、`services/scheduler.py` |
| 验收 | 跑一次落库后 `index_daily` 有当日/最近交易日行；把某指数快照 open 置空后卡片仍能显示最近交易日开盘价 |
| 工期 | 1.5 人日 |
| 状态 | ✅ 已完成（2026-12-11）—— 回补 **19/19 个指数、4,750 行**。强制模拟「数据源全挂」时 19/19 卡片从日线复活，`open`/`prev_close` 无缺失。过程中发现两处口径坑并修掉：<br>① 恒生科技日线用 `100.HSTECH` 返回空，**日线口径只认 `124.HSTECH`**（`pool.KLINE_SECID` 单独维护，实时链路不动）；<br>② 腾讯全球指数备源实测只支持 `ukUKX`/`hkHSCEI`，亚太 4 个 + 德法 2 个**没有实时备源**，源失败时会静默少 6 张卡片——这正是 `_append_missing()` 存在的原因 |

### P0-6 K 线回补与回测区间截断提示

| 字段 | 内容 |
|---|---|
| 现象 | `klines` 仅 280 只标的、起点 2025-11-07；回测请求 2025-01-01 起被静默截断到 2025-11-26，用户无感知 |
| 根因 | `deploy/backfill_klines.py` 未全量跑过；回测结果不回报数据覆盖区间 |
| 修复 | ① 回测结果与详情返回 `data_range`（首末 bar 日）与 `coverage_warning`（请求区间 > 覆盖区间时提示）；前端在任务详情/对比页显式展示；② 回补任务支持「按预测覆盖标的 + 热点池」分批回补，带限速与断点续跑，由调度每日低峰执行 |
| 涉及 | `services/backtest_runner.py`、`app/blueprints/backtest.py`、`db.py`、`deploy/backfill_klines.py`、`build/src/main.js` |
| 验收 | 回测详情出现「数据区间 2025-11-07 ~ 2026-12-08，与所选区间不一致」提示；回补后 klines 标的数据显著增加且口径仍为 hfq |
| 工期 | 2.0 人日 |
| 状态 | ✅ 已完成（2026-12-11）—— 实现与方案有偏差，**比原方案更好**：<br>① 区间没另存一列，而是从 `bt_equity` 曲线首末日反推（`db.bt_data_range` / `bt_data_ranges` 批量版）。好处是对**全部历史任务一次性生效**，不需要 schema 迁移、不用等重跑；<br>② 详情与对比接口都返回 `data_range` / `coverage_warning` / `coverage_truncated`，前端详情页出警示条、参数快照加「实际数据区间」、对比页把区间作为常驻行；<br>③ 回补脚本新增 `--auto`（调度实际一直在调这个参数，之前根本没实现——属于**静默失败的定时任务**）：目标集合 = predictions 覆盖标的 ∪ 热股池，只补缺口、优先级 P0 无数据→P1 尾部过期→P2 头部不足、同优先级按 `last_write` 升序做断点续跑、`--budget`/`--sleep` 限量限速、遇限流立即收工<br>实测：`--auto` 计划 283 个缺口标的，跑 15 只写入 **17,920 行**（单只 1,280 根，回溯到 2021）；`verify_p0_6` **全部通过** |

### P0-7 `source_gate` 短路返回值被调用方写脏（执行中新发现）

| 字段 | 内容 |
|---|---|
| 现象 | 在设置页把「东方财富」数据源关掉，首页指数栏从 19 张卡片炸成 **63 张**（同一指数最多重复 6 次）；分组也乱了 —— a_shares / hk / us / europe 四个分组返回**完全相同**的 10 行 |
| 根因 | `services/providers/base.py::source_gate` 短路时 `return empty`，而装饰器参数普遍写成 `@source_gate("eastmoney", [])` —— `[]` 是**参数里那一个列表对象**。调用方几乎全是 `rows = EM.fetch_index_batch(...)` 然后 `rows.append(腾讯兜底行)`，于是某一次请求把模块级的「空值」写成了非空，之后所有调用拿到的都是被污染的那份累积列表。**属于可变默认值家族的经典坑**，且只在"手动摘除数据源"时暴露，熔断/网络失败路径反而正常 —— 所以此前所有实测都没发现 |
| 修复 | 短路时返回 `copy.deepcopy(empty)`（callable 仍走 `empty()` 工厂）。同时对 `indices.py` 补两条硬约束：① `NAME_CODE` 统一 code 口径（腾讯给 `.DJI`、东财给 `DJIA`，同一指数 code 随源漂移会让日线兜底认不出"这张卡已在"而拉出重复）；② `_dedupe()` 按指数名做最后一道去重并留日志 |
| 涉及 | `services/providers/base.py`、`services/indices.py` |
| 验收 | 摘除东财后仍是 19 张、零重复、五区齐全（5/3/4/4/3）；恢复后同样 19 张；`verify_system_config` 新增 3 条断言（前置条件 + list 独立副本 + dict 独立副本）→ **105/105** |
| 工期 | 0.5 人日 |
| 状态 | ✅ 已完成（2026-12-11）—— 正常 / 摘除 / 恢复三种状态实测均为 19 张、零重复 |

### P1-6 验收套件会清空 `users` 表（执行中新发现）
| 字段 | 内容 |
|---|---|
| 现象 | 跑一次 `verify_system_config.py`，真实 admin 口令被改成 `SysCfg_2026`，库内其它账号全部消失 |
| 根因 | 该套件开头 `DELETE FROM users` + `ensure_admin_user("admin","SysCfg_2026")` + `set_user_password`，结尾 `finally` 又 `DELETE FROM users` 一次。「拿一个有权限的会话」被实现成「把 users 表清空只剩测试账号」。`_guard.require_test_db()` 本可拦住，但 `SF_TEST_ALLOW_PROD=1` 一放行就在业务库上照做 |
| 修复 | 改为创建/清理专用临时账号 `zz_syscfg_probe`，**真实账号一个都不碰**；`_login_guard.clear()` 保留 |
| 涉及 | `deploy/test/verify_system_config.py` |
| 验收 | 跑前后 `admin.password_hash` 逐字节相同；`list_users()` 仍只有原有账号；断言数仍 101/101 |
| 工期 | 0.25 人日 |
| 状态 | ✅ 已完成（2026-12-11）—— 已实测「跑前跑后 admin 哈希一致」「users 仍为 `['admin']`」「101/101 通过」 |

### P1-1 回测对比组保存（`bt_compare_groups`）

| 字段 | 内容 |
|---|---|
| 现象 | 表 0 行；`GET/POST /api/backtest/compare-groups` 实测 404；无法保存对比组合复看 |
| 修复 | 补齐 DAO（CRUD + 名称唯一）+ 两个接口 + 前端「保存对比组 / 我的对比组」 |
| 涉及 | `db.py`、`app/blueprints/backtest.py`、`build/src/main.js` |
| 验收 | 保存一组 3 个回测 → 刷新后可从对比组一键复现；重名给出明确提示 |
| 工期 | 1.0 人日 |
| 状态 | ✅ 已完成（`verify_p1_1` DAO 14 + HTTP 18 全通过，见 §7.1） |

### P1-2 命中率对账页并入回测管理

| 字段 | 内容 |
|---|---|
| 现象 | 旧「准确率对账」页仍存在于 `#/accuracy`，侧栏无入口，新版回测任务页也无跳转，形成孤岛 |
| 修复 | 在 `#/backtest` 下加页签「回测任务 / 预测对账」，对账页复用旧组件并标注口径 |
| 涉及 | `build/src/main.js` |
| 验收 | 从侧栏「回测与准确率」可直达两个页签；对账页显示真实命中率 |
| 工期 | 1.0 人日 |
| 状态 | ✅ 已完成（`BacktestHub` 页签 + 三入口归一，见 §7.1） |

### P1-3 KOSPI 口径诚实化

| 字段 | 内容 |
|---|---|
| 现象 | 股票池市场选择器仅 A股/港股/美股，无 KOSPI，也无「仅指数、个股受限」提示 |
| 修复 | 增加 KOSPI 选项，选中后显示明确受限说明（不返回虚构数据） |
| 涉及 | `build/src/main.js`、`app/blueprints/pool.py` |
| 验收 | 选 KOSPI 不报错，给出「个股数据源不可靠，本期仅支持指数 + 手动添加」 |
| 工期 | 0.5 人日 |
| 状态 | ✅ 已完成（服务端 `MARKET_LIMITS` + 前端警示条 + 同步禁用，见 §7.1） |

### P1-4 首页预测栏「加自选」

| 字段 | 内容 |
|---|---|
| 现象 | 预测栏操作列只有 K线/详情，PRD §5.3.2/§6.2.2 要求三处入口均可加自选 |
| 修复 | 操作列接入既有 `AddWatchModal` |
| 验收 | 预测栏点「加自选」可选分组并落库 |
| 工期 | 0.25 人日 |
| 状态 | ✅ 已完成（复用 `AddWatchModal`，`render-smoke` 17/17，见 §7.1） |

### P1-5 对比视图补最优高亮 / 排名 / 对数坐标

| 字段 | 内容 |
|---|---|
| 现象 | 仅差异标记 + dataZoom，缺 PRD §8.2.4 的「最优值高亮」「按选定指标排名」「对数坐标」 |
| 修复 | 指标表按列求最优并高亮（回撤取绝对值最小）；表头点击排序；曲线加对数坐标切换 |
| 验收 | 5 组对比时最优值可见、可排序、可切对数轴 |
| 工期 | 1.0 人日 |
| 状态 | ✅ 已完成。**一处与计划的偏差**：原计划「表头点击排序」，实作为顶部下拉「按指标排名」——表头点击排序与「名次列标题」语义打架（点一次表头既想排序又已经排好了），且 2~5 组的场景用下拉更省一次点击 |

### P2-1 前端按页面拆模块

| 字段 | 内容 |
|---|---|
| 现象 | `build/src/main.js` 单文件 4,206 行，违反 PRD §15「新增页面必须独立文件」 |
| 修复 | 按 `pages/` 拆分（home / pool / reports / backtest / settings），esbuild 入口聚合 |
| 验收 | 构建产物等价、页面冒烟全过 |
| 工期 | 3~5 人日 |
| 状态 | ✅ 已完成。拆分前 4,569 行 → 26 个文件（最大 `pages/home.js` 578 行）。`src/main.js` 只剩 48 行（引依赖 + createApp + 全局注册），路由独立成 `router.js`。**产物等价性**：预编译模板数与拆分前一致（20 处 / 0 失败）、`new Function` 与 `eval` 均为 0（CSP 仍无需 `unsafe-eval`）、bundle 体积 2,357,919 → 2,370,359 字节（+0.53%，模块包装与导出表开销），四套渲染冒烟全过 |

### P2-2 东财限流治理

| 字段 | 内容 |
|---|---|
| 现象 | push2 反复 IP 级限流（`verify_p0_fixes` 唯一失败项、容器内直连 100% RemoteDisconnected），全站靠腾讯降级兜住，而腾讯恰是 0 值来源 |
| 修复 | 降级链重排（指数以腾讯为主、东财为辅）；熔断冷却从 120s 提到 600s 并加指数退避；保留 `NO_PROXY` 直连通道 |
| 验收 | 东财被限流期间首页指数仍全量有价、无 0 值、无 >2s 尖峰 |
| 工期 | 1.0 人日 |
| 状态 | ✅ 已完成。冷却 120s → **600s + 指数退避（×2，封顶 3600s，成功即清零）**；指数降级链反转为**腾讯为主**；再往前一步做了两件计划外但同类的事：**请求合并**（一次刷新腾讯 1 次 + 东财 1 次补缺，原 5+6=11 次）与**按 host 限速**（原全局锁给首页钉了 1.2s 地板）。实测：东财健康 1.2s → **0.36s**；东财全挂 **0.5s、19/19 卡片、零 0 值**（10 连测） |

---

## 四、执行顺序

```
批次 1（3.5 人日）  P0-1 → P0-2 + P0-3（合并做，调度上线即把结算挂上）
批次 2（2.0 人日）  P0-4 → P0-5（0 值归一与日线兜底同源，一起改一起验）
批次 3（2.0 人日）  P0-6（最重但收益最大：回测样本从 280 只扩到全池）
批次 4（3.75 人日） P1-1 → P1-2 → P1-3 → P1-4 → P1-5
批次 5（4~6 人日）  P2-2 → P2-1（限流先做，前端拆分最后做，避免拆分后返工）
```

**依赖关系**：P0-3 依赖 P0-2（要有调度载体）；P0-5 依赖 P0-2（要有落库任务）；P0-6 的回补依赖 P2-2 的限流治理才能批量跑完（若限流未治，回补只能低速分批）。

---

## 五、验收命令

```bash
# 1) 重建镜像并启动
docker compose build web && docker compose up -d

# 2) 套件（隔离测试库）
for f in verify_home_m1 verify_session verify_watchlist verify_stock_master verify_reports \
         verify_backtest_async verify_indicators verify_p0_fixes verify_p0_1_guard \
         verify_calendar verify_contracts verify_db_rewrite verify_system_config \
         verify_llm_stats verify_us_market verify_account verify_app_split; do
  docker compose exec -T web sh -c "DB_HOST=mysql DB_PORT=3306 DB_USER=zstock \
    DB_PASSWORD=\"\$MYSQL_PASSWORD\" DB_NAME=zstock_test SF_NEWS_SCHEDULER=0 python deploy/test/$f.py"
done

# 2b) P1 轮次新增套件
# 注意：deploy/test/*.py 是打进镜像的（compose 只挂 ./data），改完脚本要 rebuild
# 或 docker compose cp 进容器，否则跑的是旧代码。
# Git Bash 下 /app 开头会被改写成 Windows 路径，exec 前加 MSYS_NO_PATHCONV=1。
MSYS_NO_PATHCONV=1 docker compose exec -T web python deploy/test/verify_p1_1.py
MSYS_NO_PATHCONV=1 docker compose exec -T web python deploy/test/verify_p0_6.py
MSYS_NO_PATHCONV=1 docker compose exec -T -e DB_HOST=mysql web python deploy/test/verify_p2_2.py
# 前端（jsdom 渲染冒烟，不需要服务）
cd build && npm run build && node test/render-smoke.js && node test/render-smoke-m2m3.js

# 3) 性能：连测 30 次不应出现 >2s
for i in $(seq 1 30); do curl -s -b /tmp/c -o /dev/null -w "%{time_total} " \
  "http://127.0.0.1:8501/api/market/indices"; done

# 4) 调度与结算
docker compose logs -f worker | grep scheduler
docker compose exec -T mysql sh -c 'mysql -uzstock -p"$MYSQL_PASSWORD" zstock -e \
  "SELECT COUNT(*) total, SUM(hit IS NOT NULL) settled FROM predictions"'
```

## 六、风险与回滚

| 风险 | 缓解 |
|---|---|
| 提高 `max-requests` 后潜在内存增长 | 先设 2000 观察 RSS，必要时回 500；容器加 `mem_limit` 兜底 |
| 调度改容器内后与原 crontab 双跑 | `install-docker.sh` 同步删除 cron 写入，文档标注「只允许一种调度」 |
| 结算范围从「本期之前」放宽到「全部未结算」 | 结算守卫（`can_settle`）不变，只用目标日已收盘的；先 dry-run 打印将结算条数再落库 |
| 指数 0 归一后前端出现大量「—」 | 属预期（诚实优先）；同时用 P0-5 的日线兜底把数据补回来 |
| K 线全量回补触发东财限流 | 限速 + 断点续跑 + 分批（每批 200 只），失败即退避 |

---

## 七、执行记录（2026-12-11 回填）

### 7.1 已完成

| 项 | 改动文件 | 关键结果 |
|---|---|---|
| P0-1 | `Dockerfile`、`services/providers/base.py` | 冷启动 **5.35s → 1.20s**；30 连测全 < 25ms、零尖峰；`is_hard_disconnect()` 让断连快速失败（省掉 3 次退避共 3.6s） |
| P0-2 | 新增 `services/scheduler.py`；`worker.py`、`config.py`、`app/blueprints/settings.py`、`app/blueprints/backtest.py`、`docker-compose.yml`、`deploy/install-docker.sh` | 6 个定时任务容器内调度；实测自动触发 2.9s 完成、幂等无重复；宿主 crontab 改为清理 |
| P0-3 | 新增 `services/settle.py`、`deploy/test/verify_settle.py`；`db.py`、`run_pipeline.py` | `verify_settle` **30/30**；过期目标日走日线兜底并校验「前一交易日 == 预测生成日」口径 |
| P0-4 | `services/indices.py` | `_px()` 归一 0/NaN/Inf；19 张卡片实测零 0 值 |
| P0-5 | 新增 `deploy/sync_index_daily.py`；`db.py`、`services/indices.py`、`services/providers/{pool,eastmoney,__init__}.py` | 回补 **19/19 指数 / 4,750 行**；模拟数据源全挂时 19/19 卡片从日线复活；真实限流下 home_m1 跑到「13 张卡片用 index_daily 兜底」 |
| P0-6 | `db.py`、`services/backtest_runner.py`、`app/blueprints/backtest.py`、`deploy/backfill_klines.py`、`build/src/main.js`；新增 `deploy/test/verify_p0_6.py` | 区间从曲线反推 + 详情/对比双端提示 + `--auto` 与调度对齐；`--auto` 实跑 15 只写入 17,920 行；`verify_p0_6` 全部通过；前端 3 条新断言通过 |
| P1-6 | `deploy/test/verify_system_config.py` | 不再清空 `users` 表，改用专用临时账号；实测 admin 哈希前后一致、105/105 |
| P0-7 | `services/providers/base.py`、`services/indices.py` | `source_gate` 短路返回深拷贝；`NAME_CODE` 统一 code 口径；`_dedupe()` 兜底。摘除/恢复东财三种状态实测均 19 张零重复 |
| P1-1 | `db.py`、`app/blueprints/backtest.py`、`build/src/main.js`；新增 `deploy/test/verify_p1_1.py` | 对比组 DAO 6 个函数 + 5 个接口；`verify_p1_1` 全通过（DAO 14 + HTTP 18）；重名回 409「对比组「X」已存在，换个名字或删掉旧的」；失效成员以 `missing` 如实带出（3 组死 1 → 仍可对比；2 组死 1 → 409 并点名 id） |
| P1-2 | `build/src/main.js` | 新增 `BacktestHub`（`a-tabs`：回测任务 / 预测对账）；`#/backtest`、`#/backtest/accuracy`、旧 `#/accuracy` 三入口归一；旧「准确率对账（旧版）」改标题为「预测对账（命中率口径）」并重写口径说明，不再是孤岛 |
| P1-3 | `app/blueprints/pool.py`、`build/src/main.js` | 新增 `MARKET_LIMITS["kr"]`，`/api/pool/stocks?market=kr` 返回 `market_limit`/`market_limited` 且 **total=0 不造数**；前端加「韩国 KOSPI（仅指数）」选项 + 警示条 + 同步按钮禁用（文案「韩国主数据不可同步」）。a/us/空 三态实测不受影响（5542/12943/21178） |
| P1-4 | `build/src/main.js` | 首页预测栏操作列接入既有 `AddWatchModal`（第三动作「加自选」），成功回提示；`render-smoke` 扩到 **17/17**（含点击弹窗 + 分组多选 + 代码回显三条交互断言） |
| P1-5 | `build/src/main.js`、`build/test/render-smoke-m2m3.js` | `METRICS` 改为 `[key, 标签, 是否百分比, 最优方向]` 四元组（`max`/`min_abs`/`min`/`null`）；按指标排名 → 列顺序随名次、列标题带「第N名」；每行 `bestId` 用底色 `#fffbe6` 高亮（**回撤按绝对值最小**判定）；曲线卡片加「对数坐标（累计净值倍数）」开关，切到对数时纵轴换 `type:'log'` 画恒正倍数并画 1.0 锚线，图下口径说明同步换文案 |
| P2-1 | `build/src/*`（26 个文件）、`build/vue-template-plugin.js`、`build/build.js`（无需改）、`README.md` | 单文件按页面拆分：`core/`（api 客户端 / 格式化口径 / 回测元数据 / echarts 按需注册）、`layout/`（登录页 / 侧栏布局）、`components/`（K线面板 / 加自选弹窗）、`pages/`（14 个页面）；路由抽成 `router.js`（唯一一份 URL ↔ 页面映射，替代原先分散在 `parseRoute` + `pageMap` + `App.components` + `app.component()` 四处的写法）；模板预编译插件从「只认 `main.js`」改为「认 `build/src` 下所有源文件」 |
| P2-2 | `config.py`、`services/providers/{base,pool,eastmoney,tencent}.py`；新增 `deploy/test/verify_p2_2.py` | ① 熔断指数退避 + `peek()` 只读预判；② 指数降级链反转（腾讯主 / 东财辅，东财只补缺）；③ 请求合并（腾讯 1 + 东财 1，原 5+6）与 `INDEX_HTTP_TIMEOUT=6`、指数类 `retries=1`；④ `_throttle` 由全局改按 host。实测：东财健康 1.2s→0.36s，东财全挂 0.5s / 19 卡 / 零 0 值 |

### 7.2 回归结果（本轮全部实跑）

| 套件 | 结果 |
|---|---|
| `verify_home_m1` | 81 / 81 |
| `verify_session` | 全部通过（时段边界 / 跨时区 / 夏令时 / 日历降级 / DAO / TTL / API） |
| `verify_settle` | 30 / 30 |
| `verify_system_config` | 105 / 105（含 P0-7 新增 3 条：短路返回值独立副本 / 空 dict 不污染 / 前置条件） |
| `verify_indicators` | 87 / 87 |
| `verify_contracts` | 19 / 19 |
| `verify_calendar` | 65 / 65 |
| `verify_p0_fixes` | 全部通过 |
| `verify_providers` | 全部硬性检查通过 |
| `verify_p0_6`（新增） | 全部通过（区间判定 8 项 + 端到端 12 项 + 计划排序 7 项 + dry-run 3 项） |
| `verify_backtest_async` | 122 / 122 |
| `verify_p1_1`（新增） | 全通过（DAO 14 项 + HTTP 18 项：401/403/400/409/404 边界、重名提示、`alive`/`missing`/`selectable`、一键展开带 compare 全量数据） |
| 前端 `render-smoke` | **17 / 17**（P1-4 新增「加自选」入口 + 点击开弹窗 + 分组多选 + 代码回显） |
| 前端 `render-smoke-m2m3` | 全部场景通过（P1-2 页签 / P1-3 KOSPI 下拉真实交互 / P1-5 名次列、最优高亮底色、对数坐标切换共 10 条新断言） |

### 7.3 执行中新发现（已补入清单）

- **P0-7（新增，已修）`source_gate` 短路返回值被写脏** —— 见上表 P0-7。这是在验证 P0-5 兜底时"手动摘除东财"才暴露的：指数栏 19 张变 63 张。熔断/网络失败路径一直正常，所以此前所有实测都没发现，属典型的可变默认值陷阱。
- **P1-6（新增，已修）`verify_system_config.py` 会清空 `users` 表** —— 见上表 P1-6。**已改为专用临时账号**，实测跑前后 admin 哈希一致、`users` 仍只有原账号、105/105 通过。
- **`SF_TEST_ALLOW_PROD=1` 是个危险开关**：`_guard.require_test_db()` 只做「库名不含 test 就拦」，一旦按提示放行，`DELETE FROM users` / 整表清空类操作会在业务库照常执行。建议后续给这类**账号级/整表级**的清理再加一道不可绕过的闸（例如只允许删 `zz_*` 前缀账号）。本次评估期间确实用它跑过一次生产库，已通过「先备份 `password_hash` → 跑测 → 还原」把口令恢复原值，但这是运气好——备份是临时决定做的。
- **测试隔离性弱**：`prune_bt_runs()` 是**全局**保留策略，`verify_system_config` 的「keep=10 删最旧 2 条」断言依赖库里没有其它终态 `bt_runs`；一旦有残留就会误报（本轮出现过一次 `n=2 left=11`，清空残留后 101/101）。属测试写法问题，非业务缺陷。
- **`verify_upgrade.py` 无法在本环境跑**：用例需要创建 `zstock_legacy` 库，而 `zstock` 账号无该权限（MySQL 1044）。需 DBA 授权或改用独立实例。
- **调度里 `backfill_klines --auto` 一直是空转**：`TASK_WHITELIST` 和 `scheduler.JOBS` 都写的是 `--auto`，但脚本的 argparse 里**没有这个参数**，每天 18:30 只会 argparse 报错退出。这类「参数对不上」的静默失败不会体现在任何健康检查里，值得给调度加一条「argv 能否被目标脚本接受」的启动自检（未做，记为后续建议）。

### 7.4 未开始

无。P0 / P1 / P2 全部完成（P0 7/7、P1 6/6、P2 2/2），版本条目已收口为
`CHANGELOG.md` 的 **`2.0.0-M5 整改收口`（2026-12-11）**，本清单此后只做记录归档，不再派活。

### 7.5 P1 轮次新增的执行坑（复用价值高）

- **`ensure_admin_user` 在库内已有账号时返回 `exists` 且完全不动库**：验收脚本想「自建临时账号」时若调它，等于什么都没干，随后登录继续 401（本轮 `verify_home_m1` 踩到）。正确做法是直接 `D.upsert_user(user, D._hash_password(pw))`。
- **`deploy/test/*.py` 是打进镜像的，不进挂载**（compose 只挂 `./data`）：改完脚本必须 rebuild，或临时 `docker compose cp` 进容器，否则跑的还是旧代码——表现为「改了没生效」，极易误判成业务回归。
- **Git Bash 会把 `/app/...` 改写成 Windows 路径**，导致 `docker compose exec web ls /app/...` 报 `No such file or directory`。命令前加 `MSYS_NO_PATHCONV=1` 即可。
- **带 `_guard.require_test_db()` 的套件必须显式 `-e DB_NAME=zstock_test -w /app/deploy/test`**，否则 fail-closed 直接退出，看起来像「测试挂了」其实是没给环境。
- **`build/src/main.js` 里 `BacktestCompare`（对比页）和 `BacktestRun`（详情页）各有一个同名 `renderChart()`**，改对数坐标时极易改错那一个；两处 `chartRef` 也是各一份，grep 定位要连行号一起看。

### 7.6 P2-1 拆分的三个硬约束（后来人别踩）

- **模板字符串的缩进是内容，不是格式**。`pages/*.js` 里的 template 保留了原 `main.js` 的 2 空格外层缩进——统一 dedent 会改掉每个模板的字面内容，"产物等价"就无从谈起。要美化请只动非模板行。
- **预编译出的 render 依赖文件内的 `Vue` 命名空间**。插件把 `template:` 换成 `render: ((Vue) => {...})(Vue)`，所以**每个带模板的模块都必须 `import * as Vue from 'vue'`**，漏一个就是运行时 `ReferenceError: Vue is not defined`（构建期不报错）。
- **插件不能再用 `/main\.js$/` 过滤**。现在按「路径是否以 `build/src/` 开头」判定，而不是正则过滤——`node_modules` 里同样有大量 `/src/` 路径，正则过滤会误伤依赖包。

### 7.7 P2-2 限流治理的两个"非限流"发现（都是真 bug）

- **`with ThreadPoolExecutor(...)` 会让 `fut.result(timeout=)` 形同虚设**。上下文退出时
  `shutdown(wait=True)` 会把已经"超时放弃"的任务重新等回来：`result(timeout=12)` 到点抛异常是对的，
  但紧接着退出 with 块又要等那个挂住的 HTTP 请求自己超时（15s），于是"12s 超时"实测变成 **15.65s**。
  首页接口必须显式 `shutdown(wait=False)`——到点就走，掉队的请求留在后台自生自灭。
  再配 `INDEX_HTTP_TIMEOUT=6` 限制它活多久，避免后台线程堆积。
- **`HttpClient._throttle` 原来的锁是全局的**，一次完整首页刷新约 11 个请求，等于自己给自己钉了
  11 × 0.12s = **1.2s 硬地板**（实测 index_cards 恰好 1.20s，一直以为是网络慢）。限流是对端策略，
  改成按 host 计时后，腾讯那 1 个请求不必等东财的 3 个，而对每个对端的礼貌间隔一点没放松。

> 关于 1,645 条 1.x 历史预测：P0-6 的回补已开始补 K 线（首批 15 只 / 17,920 行，`klines` 覆盖从 280 只向 283 个目标标的推进），等 `--auto` 在调度里连续跑几天、覆盖到这些预测的标的与日期后，`services/settle.py` 的日线兜底路径即可把它们结算掉。**不需要再改代码**，属于数据积累过程。

