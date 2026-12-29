# PRD：规则与研判菜单 · 页签拆分

- 版本：v1.0
- 日期：2026-12-29
- 关联页面：`#/settings`（侧栏「规则与研判」）
- 关联代码：`build/src/pages/settings.js`、`build/src/router.js`、`app/blueprints/settings.py`
- 关联原型：`docs/prototype/settings-tabs.html`
- 分支：`feat/settings-tabs`（自 `opt/fixed-sider-layout` 切出）

## 0. 一句话目标

把「规则与研判」这一张长滚动页按能力板块拆成 **3 个页签**——**规则与研判 / LLM 研判配置 / 系统配置**——
页签样式对齐「回测与准确率」下的页签，页签状态写入 URL，每个页签独立保存自己的数据。

## 0.1 已确认决策

| # | 决策项 | 结论 |
|---|---|---|
| 1 | 页签数量 | **3 个**（用户确认：不提「四个」；LLM 调用统计不单独成页签，并入「LLM 研判配置」下半部） |
| 2 | 页签名称与顺序 | 规则与研判 → LLM 研判配置 → 系统配置，固定顺序，默认第一个 |
| 3 | 页签样式 | 复用现网 `<a-tabs size="small">`（与回测与准确率 / 股票池 / 指标管理一致），**不新造样式** |
| 4 | 路由 | 页签写入 hash：`#/settings`（默认）/ `#/settings/llm` / `#/settings/system` |
| 5 | 保存语义 | 按页签分区保存：规则只提交 `rules`，LLM 只提交 `llm`，系统配置走独立接口；互不牵连 |
| 6 | 页面标题 | `h2` 固定「规则与研判」（与侧栏菜单、面包屑一致），不随页签变化；页签承担板块区分 |
| 7 | 本期范围 | 仅前端信息架构 + 一处处存量缺陷顺带修复（API Key 掩码回填，见 §3.3）；**不改**阈值项、接口语义、数据表 |

## 0.2 落地状态（2026-12-29 已实现）

| 项 | 结果 |
|---|---|
| 前端 | `settings.js` 改为页签容器，新增 `settings-rules.js` / `settings-llm.js` / `settings-system.js`；`router.js` 产出 `params.tab`；`main.js` 注册三个新组件；`npm run build` 通过（模板预编译 0 失败） |
| 后端 | `GET /api/settings` 不再下发 `api_key` 掩码串（返回空串 + `api_key_set`）；`POST /api/settings` 未改 |
| 测试 | 新增 `build/test/render-smoke-settings.js`（15 个场景全过）；`render-smoke-indicators.js` 的设置相关场景改走对应页签路由后全部通过；`render-smoke.js` / `render-smoke-m2m3.js` / `render-smoke-watchlist.js` 均通过 |
| 后端接口验证 | 用隔离 stub 单测验证：GET 不下发掩码、留空 key 保留原值、只存 llm 不写规则、只存 rules 不写 llm、`reset_rules` 不触碰 llm、`test_llm` 回落已存 key（17 项全过）；`deploy/test/verify_app_split.py` 补一条「不下发 api_key 掩码串」断言，需 MySQL 环境在部署侧复跑 |

## 1. 背景与现状

| 项 | 现状 |
|---|---|
| 页面结构 | `settings.js` 单组件长滚动：三层权重与方向阈值 / 基本面规则 / 估值规则 / 技术面规则 / 大盘与回测 / LLM 研判配置 / LLM 调用统计 / 说明 / 系统配置，共 9 个区块一屏到底 |
| 问题 | ① 五张规则卡片占了首屏，LLM 配置与调用统计被压到折叠以下，要翻很久；② 系统配置混在最后，保存按钮位置与作用域不直观；③ 「保存配置」一次同时提交 `rules` 和 `llm`——只改 LLM 也会生成一版新的规则快照 |
| 参考样式 | `backtest-hub.js`：`<a-tabs :activeKey="tab" @change="onTab" size="small" style="margin-bottom:4px">` + 两个 `a-tab-pane`，切换写回 hash（`#/backtest` / `#/backtest/accuracy`），刷新/收藏/前进后退都停在同一个页签 |
| 后端能力 | `POST /api/settings` 已支持**只传 `rules` 或只传 `llm`**（`settings.py` L69–92），页签分区保存无需改后端接口 |
| 存量缺陷 | `GET /api/settings` 把 `llm.api_key` 以掩码串（`sk-xxxx…********`）返回，前端把它绑进 API Key 输入框再随保存回传 → **保存一次就把真实 key 覆盖成掩码串**。拆页签后 LLM 配置会被更频繁地单独保存，必须同期修（见 §3.3、§4） |

## 2. 页签划分

| # | 页签 | 路由 | 承载内容（原区块） | 页签主操作 | 数据 |
|---|---|---|---|---|---|
| 1 | 规则与研判 | `#/settings`（默认） | 版本提示 alert、三层权重与方向阈值、基本面规则、估值规则、技术面规则、大盘与回测、说明 | 保存规则 / 恢复默认规则 | `GET/POST /api/settings`（`rules`）、`action=reset_rules` |
| 2 | LLM 研判配置 | `#/settings/llm` | LLM 研判配置（启用开关 / API Base / API Key / 模型）、降级策略说明、**LLM 调用统计**（状态标签、口径说明、4 项指标、分组明细、失败原因 TOP5、最近 10 次调用） | 保存 LLM 配置 / 测试 LLM 连接 / 刷新统计 | `GET/POST /api/settings`（`llm`）、`action=test_llm`、`GET /api/settings/llm/stats` |
| 3 | 系统配置 | `#/settings/system` | 刷新间隔与保留策略、数据源开关、定时任务（只读）、任务状态入口、保存/恢复默认 | 保存系统配置 / 恢复默认 | `GET/POST /api/settings/system` |

不变项：`#/settings/tasks` 仍指向独立「任务状态」页（不属于本页三个页签），入口链接保留在「系统配置」页签内。

## 3. 详细需求

### 3.1 页章头与页签栏

- 页头保留 `h2.page-title`「规则与研判」+ 一句 `p.page-desc`，文案改为描述整体：
  「按能力拆分为规则阈值 / LLM 研判 / 系统运行参数三块；修改下次运行生效，历史报告与回测记录不变。完整规则版本管理请前往「指标管理」。」
- 页签栏位于页头之下、卡片之上，写法与回测页一致：
  `<a-tabs v-model:activeKey="tab" size="small" style="margin-bottom:4px">`，三个 `a-tab-pane` 不挂内容，内容由下方组件条件渲染。
- 页签文案：`规则与研判` / `LLM 研判配置` / `系统配置`，顺序固定，默认激活第一个。
- 页签栏下方不再有全局的跨页签 alert；每个页签自己维护提示区（§3.7）。

### 3.2 页签 1：规则与研判

内容与顺序：
1. info alert（保留）：规则阈值已接入版本管理：每次保存生成新版本快照，可在「回测管理 → 指标管理」查看历史与回滚（链接跳 `#/backtest/indicators`）。
2. 卡片：三层权重与方向阈值（W1/W2/W3、看涨阈值、看跌阈值）。
3. 卡片：基本面规则（5 项）。
4. 卡片：估值规则（9 项）。
5. 卡片：技术面规则（8 项）。
6. 卡片：大盘与回测（4 项）。
7. 操作行：`保存规则`（primary，loading 态）+ `恢复默认规则`（danger，Popconfirm「确认恢复默认规则？LLM 配置不受影响。」）。
8. 卡片：说明（分档参数格式、校验规则、版本回滚入口）。

行为：
- 加载：首次进入本页签请求 `GET /api/settings` 取 `rules`；请求中 `a-spin` 覆盖，避免空表单先渲染再跳数。
- 保存：`POST /api/settings`，body **只含** `{ rules }`；成功提示「规则已保存（生成新版本），下次运行生效」；422 校验失败透出后端 `message` 原文，表单值保留不清空。
- 恢复默认：`POST /api/settings` `{ action: 'reset_rules' }`，成功后回填 `rules`，提示「已恢复默认规则」；不触碰 LLM 配置（后端原有行为）。
- 所有字段、步进、宽度、校验沿用现网，不增不减。

### 3.3 页签 2：LLM 研判配置

内容与顺序：
1. 卡片「LLM 研判配置」：启用开关（旁注「关闭时全部走确定性规则」）、API Base、API Key、模型（宽 240px）；卡片底部保留降级策略说明。
2. 操作行：`保存 LLM 配置`（primary）+ `测试 LLM 连接`。
3. 卡片「LLM 调用统计」：与现网逐项一致——
   - 标题右侧状态标签（已启用 / 未启用 / 配置不全）+ 天数下拉（近 7 / 30 / 90 天 / 全部）+ `刷新`；
   - `state_note` info alert；无调用记录时 `a-empty`；
   - 4 项指标：最近调用、调用成功率、结论采用率、平均耗时（`null` 显示「—」，不假报 0%）；
   - 口径说明（成功率 vs 采用率）；
   - 分组明细表（调用类型 / 次数 / 成功率 / 采用率 / 平均耗时 / 最近调用）；
   - 失败原因 TOP5（有数据才显示）；最近 10 次调用表（有数据才显示）。

行为：
- 加载：首次进入本页签请求 `GET /api/settings`（取 `llm`）与 `GET /api/settings/llm/stats?days=30`；**不再在进入页面时就请求统计**（懒加载）。
- 保存：`POST /api/settings`，body **只含** `{ llm }`；不提交 `rules` → 不产生新的规则版本。成功提示「LLM 配置已保存，下次研判生效」；保存后重新拉取统计以刷新状态标签。
- 测试连接：`POST /api/settings` `{ action: 'test_llm', llm_api_base, llm_api_key, llm_model }`；成功后重新拉取统计（测试调用已落 `llm_calls`，`kind=connectivity_test` 单独成组）。
- 切换天数：立即请求统计；`刷新`按钮重拉当前天数；切走再回来保留上次结果，不自动重复请求。

**API Key 交互（顺带修复，必做）**
- `GET /api/settings` 的 `llm.api_key` 改为**返回空串**，仅以 `api_key_set: true/false` 表示是否已配置；不再下发掩码串。
- 前端输入框：`api_key_set=true` 时 placeholder「已配置（留空保持不变）」，否则「sk-...」；输入为空表示不修改。
- 提交 `{ llm }` 时 `api_key` 传空串；后端现有逻辑 `new_key = llm_in.get("api_key") or cur.get("api_key")` 自动保留原 key，无需改动。
- `test_llm` 同理：未填新 key 时传空，后端 `data.get("llm_api_key") or cur.get("api_key")` 回落已存 key（现有逻辑已支持）。
- 验收：已配置 key 的情况下，不填 API Key、只改模型并保存 → 真实 key 保持不变；测试连接仍可成功。

### 3.4 页签 3：系统配置

内容与顺序（与现网「系统配置」卡片逐项一致）：
1. 卡片头：「系统配置」+ 副标「刷新间隔 / 数据保留 / 数据源开关 · 保存即时生效，无需重启」。
2. 一行参数：指数刷新(秒)、自选刷新(秒)、新闻拉取(秒)、新闻保留(天)、回测保留(条)，范围/步进/宽度沿用。
3. 说明：指数/自选间隔仅交易时段生效；回测保留只修剪已完成/失败的历史任务。
4. 数据源开关：东方财富 / 腾讯财经 / 同花顺 / 国外 RSS + 旁注「摘除后该源短路，走备源/缓存降级并如实标缺口」。
5. 定时任务（只读）表：任务 / 时间 / 管理方式 + `schedule_note`。
6. 任务状态入口：「执行情况与手动重跑请见 任务状态（执行记录 / 回测队列 / 限流重跑）」→ 跳 `#/settings/tasks`。
7. 操作行：`保存系统配置`（primary）+ `恢复默认`；下方系统配置专属提示 alert。

行为：
- 懒加载：首次进入请求 `GET /api/settings/system`；保存 `POST /api/settings/system`，成功后回填 `system` 并显示后端 `message`；`恢复默认` 仅回填 `defaults` 不自动保存，提示「已填入默认值（尚未保存，点「保存系统配置」生效）」。

### 3.5 路由与深链接

| hash | 落地 |
|---|---|
| `#/settings` | 规则与研判（默认；侧栏入口、旧书签） |
| `#/settings/rules` | 规则与研判（兼容别名） |
| `#/settings/llm` | LLM 研判配置 |
| `#/settings/system` | 系统配置 |
| `#/settings/tasks` | 任务状态页（保持现状，不在本页签内） |
| `#/settings/<其他>` | 回落规则与研判 |

- `router.js`：`parseRoute` 中 `settings` 分支显式产出 `params.tab`（`tasks` 仍优先分流到任务状态页）。
- 容器组件 `watch` `params.tab` 同步 `activeKey`，浏览器前进/后退、直接改地址栏都生效；切页签用 `window.location.hash` 写回：rules 写 `#/settings`，llm 写 `#/settings/llm`，system 写 `#/settings/system`（与回测页写回策略一致）。
- 侧栏点「规则与研判」：hash 回到 `#/settings` → 自动回到第一个页签。
- 侧栏高亮、面包屑标题仍由 `routeName='settings'` 驱动，不随页签变化。

### 3.6 加载与状态保留

- 每个页签组件**首次激活才 mount 并请求自身数据**（进入页面只请求当前页签那 1–2 个接口，不再一进来就打 3 个接口）。
- 已访问过的页签用 `v-if="visited[tab]" v-show="tab === key"` 保活：来回切换不丢未保存的编辑、不重复请求；刷新整页后按 URL 恢复当前页签并重新加载。
- 三块数据互不共享（`rules`/`llm` 虽同属 `GET /api/settings`，各页签首次进入各取一次，接口轻量，换取组件独立，与「股票池」三个子页的拆法一致）。

### 3.7 提示消息分区

- 每个页签维护自己的消息状态（规则 / LLM / 系统各一），alert 只渲染在本页签内容顶部；切换页签互不清空、互不串显。
- 保存类提示文案：
  - 规则：「规则已保存（生成新版本），下次运行生效」/ 失败透出后端 `message`；
  - LLM：「LLM 配置已保存，下次研判生效」/ 测试连接结果沿用现有 `r.message` + `ok` 决定 type；
  - 系统：后端 `message` / 失败 `e.message`。

### 3.8 非目标（本期不做）

- 不做未保存拦截弹窗（保活已避免切换丢编辑；刷新/离开页面按浏览器默认行为）。
- 不新增/删除/改名字段与阈值项，不改校验规则。
- 不做页签级权限控制，不做页签内二级导航。
- 不调整后端接口路径与数据结构，不做数据库变更。
- 不涉及移动端 H5（H5 导航另行维护）。
- 不在页签上挂状态角标/红点（保持与回测页视觉一致）。

## 4. 接口与后端影响

| 项 | 影响 |
|---|---|
| `GET /api/settings` | **一处改动**：`llm.api_key` 返回空串（只保留 `api_key_set`），不再返回掩码串。前端唯一使用方为 `settings.js`，已按 `api_key_set` 写占位符 |
| `POST /api/settings` | 不改；利用既有「只传 `rules` 或只传 `llm`」能力分区保存 |
| `POST /api/settings`（`action=reset_rules` / `test_llm`） | 不改 |
| `GET/POST /api/settings/system` | 不改 |
| `GET /api/settings/llm/stats` | 不改；改为前端进入 LLM 页签时才请求 |

## 5. 验收标准

| # | 验收点 | 通过标准 |
|---|---|---|
| 1 | 默认落地 | 打开 `#/settings`，页签栏 3 个页签，默认激活「规则与研判」，只显示规则卡片组 + 操作行 + 说明 |
| 2 | 样式一致 | 页签使用 `a-tabs size="small"`，视觉与「回测与准确率 → 回测任务/预测对账」一致 |
| 3 | 切页签写 hash | 点「LLM 研判配置」→ 地址栏 `#/settings/llm`；点「系统配置」→ `#/settings/system`；回到第一个 → `#/settings` |
| 4 | 刷新保持 | 停在 `#/settings/llm` 刷新页面，仍停在 LLM 页签且数据正常加载 |
| 5 | 前进后退 | 依次切换 3 个页签后浏览器后退，页签逐级回退且内容正确 |
| 6 | 深链接/兼容 | `#/settings/system` 直达系统配置；`#/settings/rules` 落到规则页签；`#/settings/xyz` 回落规则页签；`#/settings/tasks` 仍是任务状态页 |
| 7 | 规则保存隔离 | 改一个权重点「保存规则」→ 请求体只有 `rules`；提示「规则已保存（生成新版本），下次运行生效」；LLM 配置不变 |
| 8 | 规则校验 | 权重和 ≠ 1 保存 → 422 提示后端原文，表单不清空 |
| 9 | 恢复默认规则 | Popconfirm 确认后规则回默认，LLM 配置不变 |
| 10 | LLM 保存隔离 | 只改模型点「保存 LLM 配置」→ 请求体只有 `llm`；不新增规则版本（`indicator_versions` 无新行） |
| 11 | API Key 不被覆盖 | 已配置 key 时留空 API Key 保存 → 再次 GET 仍 `api_key_set=true`，实际研判/测试连接可用；输入新 key 保存后生效 |
| 12 | 测试连接 | 点「测试 LLM 连接」出结果提示（成功/失败），统计随之刷新且 `connectivity_test` 不混入研判成功率 |
| 13 | 统计懒加载与交互 | 只进规则页签时不请求 `/api/settings/llm/stats`；进 LLM 页签才请求；切换天数、点刷新有响应；无记录时显示空态与「—」 |
| 14 | 系统配置 | 参数/数据源开关/定时任务表/任务状态链接与现网一致；保存即时生效提示；恢复默认只填表不保存 |
| 15 | 保活 | 规则页签改一个值 → 切到 LLM 再切回，修改仍在，且未重新请求 `GET /api/settings` |
| 16 | 构建与冒烟 | `cd build && npm run build` 通过；`node build/test/render-smoke.js`（及新增 settings 冒烟）无 console.error；页面在严格 CSP 下无白屏 |

## 6. 实施拆解（文件级）

| # | 文件 | 改动 |
|---|---|---|
| 1 | `build/src/router.js` | `settings` 分支产出 `params.tab`（`tasks` 仍优先分流到任务状态页） |
| 2 | `build/src/pages/settings.js` | 改为页签容器：页头 + `a-tabs` + 三个子组件按 `visited` 懒挂载 / `v-show` 保活 + hash 写回 + `watch params.tab` |
| 3 | `build/src/pages/settings-rules.js`（新增） | 规则页签：5 张规则卡 + 版本提示 + 操作行 + 说明；只 GET/POST `rules`、`reset_rules` |
| 4 | `build/src/pages/settings-llm.js`（新增） | LLM 页签：LLM 配置卡 + 行动作 + 调用统计卡；只 GET/POST `llm`、`test_llm`、懒加载 stats；API Key 空值语义 |
| 5 | `build/src/pages/settings-system.js`（新增） | 系统配置页签：原系统配置卡片整体迁入 |
| 6 | `app/blueprints/settings.py` | `GET /api/settings` 的 `llm.api_key` 改为空串（保留 `api_key_set`） |
| 7 | `build/test/render-smoke-settings.js`（新增） | jsdom 渲染冒烟：三页签切换、无 console.error、API Key 回填为空、懒加载首屏只打当前页签接口 |
| 8 | `static/js/bundle.js`、`static/js/bundle.css` | `npm run build` 重新打包产物 |
| 9 | `docs/PRD-Zstock-2.0.md` | §4.2 路由表与 §9 配置管理补一行落地状态，指向本 PRD |

实现约束：
- 组件仍用 `template: '...'` 字符串写法，由 `build/vue-template-plugin.js` 构建期预编译；**不要**引入运行时模板编译（CSP 无 `unsafe-eval`，会白屏）。
- 子页拆法参照 `pool.js` → `watchlist.js / groups.js` 的既有模式，不引入新的状态管理库。
- `main.js` 全局注册需同步新增的三个组件（`pageMap` 只注册 `Settings` 容器）。

## 7. 风险与注意点

| 风险 | 说明 / 应对 |
|---|---|
| API Key 被掩码覆盖（存量） | 当前保存会把掩码串回传覆盖真实 key；拆页签后 LLM 单独保存更频繁，必须按 §3.3 同期修复并验收 #11 |
| 统计全量查询开销 | `days=0` 全量统计在数据量大时有成本；改为进入 LLM 页签才请求，默认 30 天 |
| 保活带来的「看到未保存值」 | 与现网行为一致（表单一直留在内存）；保存按钮就在操作行，不额外做脏检查 |
| CSP 白屏 | 新组件沿用字符串模板 + 构建期预编译；改完必须以真实 CSP 冒烟测试验证，不能只看 curl |
| hash 写回与 router 默认兜底 | `#/settings` 不带 tab 段，容器需把空值归一为 `rules`，避免 `activeKey` 为空导致无页签高亮 |
