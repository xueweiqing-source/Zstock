/* 指标管理页（M3 硬依赖）渲染冒烟：
 * jsdom 加载真实 index.html + bundle.js，假响应替代后端。
 * 覆盖：两组 TAB / 分组表单 / 版本历史 / 保存交互 / 回滚交互 / 快照弹窗 /
 *       新建回测的版本下拉 / 详情页版本号展示 / 设置页迁移提示。
 *
 * 用法：node build/test/render-smoke-indicators.js
 */
const fs = require('fs');
const path = require('path');
const { JSDOM, VirtualConsole } = require('jsdom');

const ROOT = path.resolve(__dirname, '..', '..');
const html = fs.readFileSync(path.join(ROOT, 'static', 'index.html'), 'utf8')
  .replace('src="static/js/bundle.js"', 'src="about:blank"');

// ---------- 假数据 ----------
const ME = { username: 'admin', csrf_token: 'tok' };

const TECH_PARAMS = {
  ma_periods: [5, 10, 20, 60, 120, 250], macd_fast: 12, macd_slow: 26, macd_signal: 9,
  rsi_period: 14, kdj_n: 9, kdj_m1: 3, kdj_m2: 3, vol_short: 5, vol_long: 20, week52_win: 250,
};
const RULE_PARAMS = {
  w_fund: 0.35, w_val: 0.30, w_tech: 0.35, dir_bull: 62, dir_bear: 45,
  fund_revenue_bands: [[20, 22], [5, 14], [0, 6], [-10, -6]],
  fund_profit_bands: [[30, 22], [10, 14], [0, 6], [-1000, -10]],
  fund_roe_bands: [[15, 22], [8, 14], [0, 6], [-1000, -10]],
  fund_debt_ok: 50, fund_debt_mid: 70, fund_cf_pos: 0.05, fund_verdict_good: 68, fund_verdict_mid: 42,
  val_pe_cheap: 15, val_pe_fair: 30, val_pe_expensive: 60,
  val_pe_cheap_score: 26, val_pe_fair_score: 16, val_pe_exp_score: 2, val_pe_high_score: -12,
  val_pb_cheap: 1.2, val_pb_fair: 3, val_pb_expensive: 6,
  val_pos_low: 30, val_pos_high: 70, val_peg_good: 1, val_peg_fair: 2,
  val_verdict_cheap: 62, val_verdict_mid: 38,
  tech_ma20_w: 14, tech_ma60_w: 13, tech_ma120_w: 9, tech_macd_w: 10,
  tech_rsi_overbought: 70, tech_rsi_oversold: 30, tech_vol_confirm: 1.2,
  tech_pos_low: 40, tech_verdict_bull: 62, tech_verdict_mid: 38,
  breadth_healthy: 55, breadth_weak: 42, breadth_soft: 48, backtest_flat_pct: 1,
};
const techMeta = [
  ['ma_periods', '均线周期列表', '均线', 'int_list'],
  ['macd_fast', 'MACD 快线 EMA', 'MACD', 'int'],
  ['macd_slow', 'MACD 慢线 EMA', 'MACD', 'int'],
  ['macd_signal', 'MACD 信号线 DEA', 'MACD', 'int'],
  ['rsi_period', 'RSI 周期', 'RSI', 'int'],
  ['kdj_n', 'KDJ RSV 窗口', 'KDJ', 'int'],
  ['kdj_m1', 'KDJ K 平滑', 'KDJ', 'int'],
  ['kdj_m2', 'KDJ D 平滑', 'KDJ', 'int'],
  ['vol_short', '量比短均量', '量能', 'int'],
  ['vol_long', '量比长均量', '量能', 'int'],
  ['week52_win', '52周窗口（交易日）', '位置', 'int'],
].map(([key, label, group, type]) => ({
  key, label, group, type, min: 1, max: 500, step: 1,
  impact: '影响技术面打分', default: TECH_PARAMS[key],
}));
const ruleGroups = {
  w_fund: '三层权重与方向', w_val: '三层权重与方向', w_tech: '三层权重与方向',
  dir_bull: '三层权重与方向', dir_bear: '三层权重与方向',
};
const ruleMeta = Object.keys(RULE_PARAMS).map(key => ({
  key, label: key, group: ruleGroups[key] || (key.startsWith('fund_') ? '基本面'
    : key.startsWith('val_') ? '估值' : key.startsWith('tech_') ? '技术面'
    : key.startsWith('breadth_') ? '大盘' : '回测'),
  type: key.endsWith('_bands') ? 'bands' : 'float',
  min: 0, max: 100, step: 1, impact: '影响三层预测打分', default: RULE_PARAMS[key],
}));

const INDICATORS = {
  kinds: {
    technical: {
      meta: techMeta, defaults: TECH_PARAMS, params: TECH_PARAMS,
      active: { id: 1, kind: 'technical', version: 'v1', is_active: true,
                note: '系统初始化播种', created_by: 'system', created_at: '2026-12-09 08:00:00' },
    },
    rule: {
      meta: ruleMeta, defaults: RULE_PARAMS, params: RULE_PARAMS,
      active: { id: 2, kind: 'rule', version: 'v2', is_active: true,
                note: 'RSI 试验', created_by: 'admin', created_at: '2026-12-09 09:30:00' },
    },
  },
};
const VERSIONS_TECH = { items: [
  { id: 3, kind: 'technical', version: 'v2', is_active: false, note: 'RSI 周期试验',
    created_by: 'admin', created_at: '2026-12-09 11:00:00' },
  { id: 1, kind: 'technical', version: 'v1', is_active: true, note: '系统初始化播种',
    created_by: 'system', created_at: '2026-12-09 08:00:00' },
] };
const VERSIONS_RULE = { items: [
  { id: 2, kind: 'rule', version: 'v2', is_active: true, note: 'RSI 试验',
    created_by: 'admin', created_at: '2026-12-09 09:30:00' },
  { id: 4, kind: 'rule', version: 'v1', is_active: false, note: '系统初始化播种',
    created_by: 'system', created_at: '2026-12-09 08:00:00' },
] };
const VERSION_DETAIL = { id: 3, kind: 'technical', version: 'v2', is_active: false,
  note: 'RSI 周期试验', created_by: 'admin', created_at: '2026-12-09 11:00:00',
  params: { ...TECH_PARAMS, rsi_period: 7 } };

const BT_DETAIL_BOUND = {
  id: 21, name: 'SH600519 ma 绑定v2', type: 'single', strategy: 'ma', status: 'succeeded',
  progress: 100, error: null, created_at: '2026-12-09 12:00:00', finished_at: '2026-12-09 12:00:02',
  duration_sec: 1.5, start_date: '2023-01-01', end_date: null, init_cash: 1000000,
  commission: 0.0003, stamp_tax: 0.0005, slippage_bps: 0, stop_loss_pct: 0,
  indicator_version_id: 2, indicator_version: 'v2',
  indicator_snapshot: {
    technical: TECH_PARAMS, rule: RULE_PARAMS,
    versions: { technical: { id: 1, version: 'v1' }, rule: { id: 2, version: 'v2' } },
  },
  params: { fast: 5, slow: 20 }, universe: { code: '600519', market: 'SH' },
  total_return_pct: 8.8, ann_return_pct: 2.9, max_drawdown_pct: 6.1, sharpe: 0.9, calmar: 0.47,
  buy_hold_pct: 17.2, excess_pct: -8.4, n_trades: 5, n_open: 0, win_rate_pct: 60,
  profit_factor: 1.5, avg_win_pct: 4.2, avg_loss_pct: -2.5,
};
const BT_RUNS = { total: 1, page: 1, page_size: 20, items: [
  { id: 21, name: 'SH600519 ma 绑定v2', type: 'single', strategy: 'ma', status: 'succeeded',
    progress: 100, error: null, created_at: '2026-12-09 12:00:00', duration_sec: 1.5,
    total_return_pct: 8.8, max_drawdown_pct: 6.1, sharpe: 0.9, win_rate_pct: 60,
    indicator_version: 'v2' },
] };
const SETTINGS = { rules: RULE_PARAMS, defaults: RULE_PARAMS,
  llm: { enabled: false, api_base: '', api_key: '', api_key_set: false, model: 'deepseek-chat' } };

// 系统配置（PRD §9.2）：GET 回 system/defaults/limits/schedules，POST 回显保存结果
const SYS_DEFAULTS = { index_refresh_sec: 10, watch_refresh_sec: 5, news_interval_sec: 300,
  news_keep_days: 7, bt_keep_runs: 500,
  sources_enabled: { eastmoney: true, tencent: true, ths: true, rss: true } };
const SYS_CONFIG = {
  system: { ...SYS_DEFAULTS, index_refresh_sec: 20, watch_refresh_sec: 8 },
  defaults: SYS_DEFAULTS,
  limits: { index_refresh_sec: [5, 300], watch_refresh_sec: [3, 300],
    news_interval_sec: [60, 3600], news_keep_days: [1, 90], bt_keep_runs: [10, 10000] },
  schedules: [
    { name: '股票池全量同步', schedule: '每日 08:00', managed_by: '宿主机 crontab' },
    { name: '分析流水线 pipeline', schedule: '每日 22:00', managed_by: '宿主机 crontab' },
    { name: '交易日历同步', schedule: '每周日 08:15', managed_by: '宿主机 crontab' },
  ],
  schedule_note: '以上定时任务由宿主机 crontab 管理（install-docker.sh 写入），页面内不提供编辑以免给出假能力。',
};

// 任务状态（PRD §9.3）：GET 回 logs/backtest_queue/whitelist/tasks/log_labels/cooldown_*
const TASK_META = {
  run_pipeline: { label: '分析流水线', kind: 'subprocess', note: '重跑当日三层分析与预测入库（休市会自动 skipped）' },
  sync_calendar: { label: '交易日历同步', kind: 'subprocess', note: '同步 A 股 / 港股交易日历' },
  sync_stock_master: { label: '股票主数据同步', kind: 'subprocess', note: '同步 A 股 / 港股 / 美股全量代码表与热点标记（约 2.3 万只，2 分钟）' },
  requeue_backtests: { label: '回测重新排队', kind: 'dao', note: '把卡在 running 的回测任务重置为排队（worker 重启后自救）' },
};
const LOG_LABELS = {
  pipeline: '分析流水线（定时）', worker_heartbeat: '回测 worker 心跳',
  backtest_run: '回测执行', sync_stock_master: '股票主数据同步（定时）',
  sync_calendar: '交易日历同步（定时）',
  manual_run_pipeline: '分析流水线（手动）',
  manual_sync_calendar: '交易日历同步（手动）',
  manual_sync_stock_master: '股票主数据同步（手动）',
};
const TASK_LOGS = [
  { id: 91, task_name: 'manual_run_pipeline', status: 'running', started_at: '2026-12-10 10:20:00',
    finished_at: null, duration_sec: null, message: null, payload_json: '{"cmd":"python run_pipeline.py"}' },
  { id: 90, task_name: 'pipeline', status: 'skipped', started_at: '2026-12-09 22:00:00',
    finished_at: '2026-12-09 22:00:03', duration_sec: 3.2, message: '池内标的所属市场今日均休市', payload_json: '{}' },
  { id: 89, task_name: 'sync_stock_master', status: 'failed', started_at: '2026-12-09 08:00:00',
    finished_at: '2026-12-09 08:02:11', duration_sec: 131.5,
    message: 'markets=A,HK written=5210 incomplete=HK elapsed=131s\nTraceback: ConnectionError 东财分页超时', payload_json: '{}' },
  { id: 88, task_name: 'backtest_run', status: 'succeeded', started_at: '2026-12-09 07:30:00',
    finished_at: '2026-12-09 07:30:02', duration_sec: 1.8, message: '回测 #21 完成', payload_json: '{}' },
  { id: 87, task_name: 'worker_heartbeat', status: 'succeeded', started_at: '2026-12-09 07:00:00',
    finished_at: '2026-12-09 07:00:00', duration_sec: 0.05, message: '', payload_json: '{}' },
];
const TASKS_PAYLOAD = {
  logs: TASK_LOGS,
  backtest_queue: { pending: 2, running: 1, succeeded: 37, failed: 4 },
  whitelist: ['requeue_backtests', 'run_pipeline', 'sync_calendar', 'sync_stock_master'],
  tasks: Object.keys(TASK_META).sort().map(name => ({ name, ...TASK_META[name] })),
  log_labels: LOG_LABELS,
  cooldown_sec: 300,
  cooldown_left: {},
};
// ---------- LLM 调用统计（§9.1）----------
// 口径与后端一致：4 次研判（3 次拿到响应、2 次被采用）+ 1 次连通性测试。
// business 只算研判，平均耗时 (1+3+5+2)/4 = 2.75。
const LLM_STATS = {
  days: 30,
  state: 'enabled',
  state_note: '已启用：流水线大盘研判会尝试调用 LLM，失败自动降级为规则叙事',
  model: 'deepseek-chat',
  fallback_note: '未配置或调用失败时自动降级为确定性规则叙事，报告与首页均标注本期真实引擎来源。',
  kind_labels: { market_narrative: '大盘研判', stock_narratives: '个股观点', connectivity_test: '连通性测试' },
  business: { total: 4, ok_count: 3, used_count: 2, success_rate: 75.0, used_rate: 50.0,
              avg_sec: 2.75, last_at: '2026-12-10 07:30:12' },
  groups: [
    { kind: 'market_narrative', label: '大盘研判', total: 4, ok_count: 3, used_count: 2,
      fail_count: 1, success_rate: 75.0, used_rate: 50.0, avg_sec: 2.75, max_sec: 5.0,
      min_sec: 1.0, last_at: '2026-12-10 07:30:12' },
    { kind: 'connectivity_test', label: '连通性测试', total: 1, ok_count: 1, used_count: 1,
      fail_count: 0, success_rate: 100.0, used_rate: 100.0, avg_sec: 0.2, max_sec: 0.2,
      min_sec: 0.2, last_at: '2026-12-10 09:12:00' },
  ],
  recent: [
    { kind: 'market_narrative', model: 'deepseek-chat', ok: 1, used: 1, duration_sec: 1.0,
      http_status: 200, error: null, created_at: '2026-12-10 07:30:12' },
    { kind: 'market_narrative', model: 'deepseek-chat', ok: 1, used: 0, duration_sec: 5.0,
      http_status: 200, error: null, created_at: '2026-12-09 07:30:10' },
    { kind: 'market_narrative', model: 'deepseek-chat', ok: 0, used: 0, duration_sec: 2.0,
      http_status: 500, error: 'RuntimeError: 500 Server Error', created_at: '2026-12-08 07:30:09' },
    { kind: 'connectivity_test', model: 'deepseek-chat', ok: 1, used: 1, duration_sec: 0.2,
      http_status: 200, error: null, created_at: '2026-12-10 09:12:00' },
  ],
  errors: [{ error: 'RuntimeError: 500 Server Error', count: 1 }],
};
// 空统计：无记录时后端给 null，前端必须显示「—」而不是 0%
const LLM_STATS_EMPTY = {
  days: 30, state: 'disabled', state_note: '开关未打开：全部走确定性规则叙事',
  model: '', fallback_note: '未配置或调用失败时自动降级为确定性规则叙事。',
  kind_labels: LLM_STATS.kind_labels,
  business: { total: 0, ok_count: 0, used_count: 0, success_rate: null, used_rate: null,
              avg_sec: null, last_at: null },
  groups: [], recent: [], errors: [],
};
// 场景可切换：'full' / 'empty'
let llmStatsMode = 'full';
// 首页引擎三态：'llm' / 'rule' / 'unknown' / 'skipped'
let engineMode = 'llm';
const ENGINE_RUNS = {
  llm: { engine: 'llm:deepseek-chat', llm_used: 1, engine_note: '', is_trading_day: 1 },
  rule: { engine: 'rule', llm_used: 0, is_trading_day: 1,
          engine_note: 'LLM 已启用但降级：RuntimeError: 500 Server Error' },
  unknown: { engine: null, llm_used: null, engine_note: null, is_trading_day: 1 },
  skipped: { engine: null, llm_used: null, engine_note: '非交易日未研判', is_trading_day: 0 },
};
const HOME_PRED = {
  run_id: '20261210_073000',
  run: { run_id: '20261210_073000', generated_at: '2026-12-10 07:30:00',
         market_trend: '偏多', market_score: 66.5, news_count: 12, stock_count: 6 },
  summary: { n: 6, distribution: { 看涨: 3, 震荡: 2, 看跌: 1 },
             confidence_dist: { 高: 2, 中: 2, 低: 2 }, gap_stocks: 2, gap_items: 3 },
  total: 0, page: 1, page_size: 20, pages: 1, items: [],
};
const HOME_INDEX = { items: [], meta: { market_state: 'closed', label: '已收盘' } };
const HOME_NEWS = { items: [], meta: { count: 0 } };

// ---------- 报告池（§7）----------
// 四期覆盖命中率全部真实形态：部分对账 / 全未对账 / 全对账全错(真0%) / 非交易日无预测。
// 关键：未对账必须是 null，前端显示「未对账」；真 0% 才显示 0.0%。
const REPORT_RUNS = [
  { run_id: '20261210_073000', generated_at: '2026-12-10 07:30:00', weekday: '周四',
    news_window: '当日 00:00 至 07:30', market_trend: '偏多', market_score: 66.5,
    stock_count: 280, news_count: 12, is_trading_day: 1,
    hit_rate: 62.5, hit_settled: 8, hit_total: 280,
    hit_stats: { n_pred: 280, settled: 8, hits: 5, pending: 272, rate: 62.5, avg_pct: 1.82 } },
  { run_id: '20261209_073000', generated_at: '2026-12-09 07:30:00', weekday: '周三',
    news_window: '当日 00:00 至 07:30', market_trend: '震荡', market_score: 51.0,
    stock_count: 279, news_count: 9, is_trading_day: 1,
    hit_rate: null, hit_settled: 0, hit_total: 279,
    hit_stats: { n_pred: 279, settled: 0, hits: 0, pending: 279, rate: null, avg_pct: null } },
  { run_id: '20261208_073000', generated_at: '2026-12-08 07:30:00', weekday: '周二',
    news_window: '当日 00:00 至 07:30', market_trend: '偏空', market_score: 38.2,
    stock_count: 132, news_count: 7, is_trading_day: 1,
    hit_rate: 0.0, hit_settled: 4, hit_total: 132,
    hit_stats: { n_pred: 132, settled: 4, hits: 0, pending: 128, rate: 0.0, avg_pct: -2.5 } },
  { run_id: '20261207_073000', generated_at: '2026-12-07 07:30:00', weekday: '周日',
    news_window: '—（非交易日，未采集）', market_trend: null, market_score: null,
    stock_count: 0, news_count: 0, is_trading_day: 0,
    hit_rate: null, hit_settled: 0, hit_total: 0,
    hit_stats: { n_pred: 0, settled: 0, hits: 0, pending: 0, rate: null, avg_pct: null } },
];
const HIT_NOTE = '命中率 = 已对账预测中方向命中的占比，分母是已对账数（非预测总数）。'
  + 't+1 尚未到达或目标日无行情时为「未对账」，不计 0%。';
function reportsPayload(u) {
  const m = /[?&]limit=(\d+)/.exec(u);
  const n = m ? parseInt(m[1], 10) : 50;
  return { runs: REPORT_RUNS.slice(0, Math.max(1, Math.min(n, REPORT_RUNS.length))),
           hit_note: HIT_NOTE };
}

// 手动触发次数：第 2 次同任务模拟服务端 429 限流
const taskRuns = {};
// 需要非 2xx 的响应放这里：{ status, body }，由 fetch mock 读取
let forced = null;

// 记录写请求，供交互断言
const writes = [];

function respond(url, opts) {
  const u = String(url);
  const method = (opts && opts.method) || 'GET';
  const body = opts && opts.body ? JSON.parse(opts.body) : {};
  writes.push({ url: u, method, body });
  forced = null;
  // 任务状态（§9.3）：注意要在 /api/tasks 之外单独处理 run 子路径
  const runMatch = u.match(/\/api\/tasks\/([A-Za-z0-9_]+)\/run/);
  if (runMatch) {
    const name = runMatch[1];
    taskRuns[name] = (taskRuns[name] || 0) + 1;
    if (taskRuns[name] > 1) {
      forced = { status: 429, body: { ok: false, throttled: true, message: '请 287s 后再试' } };
      return forced.body;
    }
    if (name === 'requeue_backtests') {
      return { ok: true, requeued: 3, message: '已把 3 个卡住的任务重新排队' };
    }
    return { ok: true, started: true, task: name, task_id: 92,
             message: '任务已在后台启动，进度见 GET /api/tasks' };
  }
  if (u.includes('/api/tasks')) {
    // 按任务名筛选真实生效（后端 WHERE task_name=%s 等价）
    const qn = /[?&]task_name=([^&]*)/.exec(u);
    const name = qn ? decodeURIComponent(qn[1]) : '';
    // 限流按「实际触发过的任务」逐个下发，不能一律记在 run_pipeline 上
    const left = {};
    Object.keys(taskRuns).forEach(k => { left[k] = 287; });
    return { ...TASKS_PAYLOAD,
      logs: name ? TASK_LOGS.filter(r => r.task_name === name) : TASK_LOGS,
      cooldown_left: left };
  }
  if (u.includes('/api/me')) return ME;
  if (u.includes('/api/indicators/versions/3/activate')) return { ok: true, message: '已切换到 technical v2，下次运行生效' };
  if (u.includes('/api/indicators/versions/3')) return VERSION_DETAIL;
  if (u.includes('/api/indicators/versions')) return u.includes('kind=rule') ? VERSIONS_RULE : VERSIONS_TECH;
  if (u.includes('/api/indicators/validate')) return { ok: true, params: body.params };
  if (u.includes('/api/indicators')) {
    if (method === 'POST') return { ok: true, message: '已保存 technical v3（当前生效）',
      version: { id: 5, version: 'v3', is_active: true }, params: body.params };
    return INDICATORS;
  }
  if (u.includes('/api/backtest/runs/21/equity')) return { run_id: 21, items: [
    { date: '2023-01-03', equity: 1000000, bench_equity: 1000000 },
    { date: '2023-01-04', equity: 1008800, bench_equity: 1008000 },
  ] };
  if (u.includes('/api/backtest/runs/21/trades')) return { run_id: 21, total: 0, page: 1, page_size: 50, items: [] };
  if (u.includes('/api/backtest/runs/21')) return BT_DETAIL_BOUND;
  if (u.includes('/api/backtest/runs')) {
    if (method === 'POST') return { ok: true, id: 22, name: body.name || 'x', status: 'pending',
      indicator_version_id: body.indicator_version_id || 2 };
    return BT_RUNS;
  }
  // 首页（§9.1 引擎标注）：按 engineMode 下发对应三态
  if (u.includes('/api/predictions')) {
    return { ...HOME_PRED, run: { ...HOME_PRED.run, ...ENGINE_RUNS[engineMode] } };
  }
  if (u.includes('/api/report/') && !u.includes('/html')) {
    const id = /\/api\/report\/([0-9_]+)/.exec(u);
    const rid = id ? id[1] : '20261210_073000';
    const row = REPORT_RUNS.find(r => r.run_id === rid) || REPORT_RUNS[0];
    return { run: row, stocks: [], market_factors: ['测试因素'], market_risks: ['测试风险'],
             hit_stats: row.hit_stats };
  }
  if (u.includes('/api/runs')) return reportsPayload(u);
  if (u.includes('/api/market/indices')) return HOME_INDEX;
  if (u.includes('/api/news')) return HOME_NEWS;
  // 注意：必须在 /api/settings 通配之前，否则被吞
  if (u.includes('/api/settings/llm/stats')) {
    return llmStatsMode === 'empty' ? LLM_STATS_EMPTY : LLM_STATS;
  }
  if (u.includes('/api/settings/system')) {
    if (method === 'POST') return { ok: true, system: body,
      message: '系统配置已保存（刷新间隔/新闻调度/源开关即时生效，无需重启）' };
    return SYS_CONFIG;
  }
  if (u.includes('/api/settings')) return SETTINGS;
  if (u.includes('/api/backtest')) return { total: { n: 0, hit: 0, rate: null, avg_pct: null },
    by_direction: {}, by_confidence: {}, by_market: {} };
  return {};
}

// ---------- 场景 ----------
const scenarios = [
  {
    hash: '#/backtest/indicators', wait: 800,
    checks: [
      ['指标管理标题', t => t.includes('指标管理')],
      ['两组 TAB', t => t.includes('技术指标') && t.includes('分析规则（43 项阈值）')],
      ['当前生效版本', t => t.includes('当前生效：v1')],
      ['分组展示（均线/MACD/RSI/KDJ）', t => t.includes('均线') && t.includes('MACD') && t.includes('RSI') && t.includes('KDJ')],
      ['参数字段渲染', t => t.includes('MACD 快线 EMA') && t.includes('RSI 周期') && t.includes('52周窗口')],
      // input 的 value 不在 textContent 里，用 DOM 查
      ['均线周期列表文本', (t, w) => [...w.document.querySelectorAll('input')].some(i => i.value === '5, 10, 20, 60, 120, 250')],
      ['版本历史表', t => t.includes('版本历史') && t.includes('v2') && t.includes('RSI 周期试验')],
      ['生效中标签', t => t.includes('生效中')],
      ['回滚入口', t => t.includes('回滚到此版本')],
      ['保存按钮与备注', t => t.includes('保存为新版本') && t.includes('版本备注')],
      ['校验说明', t => t.includes('权重和=1') && t.includes('阈值单调性')],
      ['侧栏高亮回测菜单', t => t.includes('回测与准确率')],
      ['未卡在登录页', t => !t.includes('请输入账号')],
    ],
    actions: [
      // 切到分析规则 TAB
      async (window) => {
        const tabs = [...window.document.querySelectorAll('.ant-tabs-tab')];
        const tab = tabs.find(x => x.textContent.includes('分析规则'));
        if (!tab) throw new Error('找不到分析规则 TAB');
        tab.click();
        await sleep(400);
      },
    ],
    afterChecks: [
      ['规则分组渲染', t => t.includes('三层权重与方向') && t.includes('基本面') && t.includes('估值') && t.includes('大盘')],
      ['规则版本 v2 生效', t => t.includes('当前生效：v2')],
      ['bands JSON 文本', (t, w) => [...w.document.querySelectorAll('input')].some(i => i.value === '[[20,22],[5,14],[0,6],[-10,-6]]')],
    ],
  },
  {
    hash: '#/backtest/indicators', wait: 800,
    checks: [['页面就绪', t => t.includes('保存为新版本')]],
    actions: [
      // 填备注并保存 → 断言 POST 携带 kind/params/note
      async (window) => {
        const inputs = [...window.document.querySelectorAll('input')];
        const noteInput = inputs.find(x => (x.placeholder || '').includes('RSI 周期'));
        if (!noteInput) throw new Error('找不到备注输入框');
        const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set;
        setter.call(noteInput, '冒烟测试版本');
        noteInput.dispatchEvent(new window.Event('input', { bubbles: true }));
        await sleep(150);
        const btns = [...window.document.querySelectorAll('button')];
        const b = btns.find(x => x.textContent.includes('保存为新版本'));
        if (!b) throw new Error('找不到保存按钮');
        b.click();
        await sleep(500);
      },
    ],
    afterChecks: [
      ['保存成功提示', t => t.includes('已保存 technical v3')],
      ['POST /api/indicators 已发出', () => writes.some(w => w.url.includes('/api/indicators') && w.method === 'POST' && w.body.kind === 'technical' && w.body.note === '冒烟测试版本' && w.body.params && w.body.params.rsi_period === 14)],
    ],
  },
  {
    hash: '#/backtest/indicators', wait: 800,
    checks: [['版本表就绪', t => t.includes('回滚到此版本')]],
    actions: [
      // 回滚：点链接 → popconfirm 确认
      async (window) => {
        const links = [...window.document.querySelectorAll('a')];
        const a = links.find(x => x.textContent.trim() === '回滚到此版本');
        if (!a) throw new Error('找不到回滚链接');
        a.click();
        await sleep(350);
        const btns = [...window.document.querySelectorAll('.ant-popover button, .ant-popconfirm button')];
        // antd 两字按钮会插空格（"回 滚"），去空格再匹配
        const ok = btns.find(x => x.textContent.replace(/\s/g, '').includes('回滚'));
        if (!ok) throw new Error('找不到回滚确认按钮');
        ok.click();
        await sleep(500);
      },
    ],
    afterChecks: [
      ['回滚成功提示', t => t.includes('已切换到 technical v2')],
      ['activate 请求已发出', () => writes.some(w => w.url.includes('/api/indicators/versions/3/activate') && w.method === 'POST')],
    ],
  },
  {
    hash: '#/backtest/indicators', wait: 800,
    checks: [['版本表就绪', t => t.includes('查看快照')]],
    actions: [
      async (window) => {
        const links = [...window.document.querySelectorAll('a')];
        const a = links.find(x => x.textContent.trim() === '查看快照');
        if (!a) throw new Error('找不到查看快照链接');
        a.click();
        await sleep(450);
      },
    ],
    afterChecks: [
      ['快照弹窗打开', t => t.includes('参数快照 v2')],
      ['快照内容含改后参数', t => t.includes('"rsi_period": 7')],
    ],
  },
  {
    hash: '#/backtest', wait: 700,
    checks: [
      ['任务列表含指标管理入口', t => t.includes('指标管理')],
      ['列表展示绑定版本列数据', t => t.includes('SH600519 ma 绑定v2')],
    ],
    actions: [
      async (window) => {
        const btns = [...window.document.querySelectorAll('button')];
        const b = btns.find(x => x.textContent.includes('新建回测'));
        if (!b) throw new Error('找不到新建回测按钮');
        b.click();
        await sleep(500);
      },
    ],
    afterChecks: [
      ['版本下拉字段', t => t.includes('指标参数版本（分析规则）')],
      ['快照说明文案', t => t.includes('创建时冻结该版本')],
      ['版本列表请求已发出', () => writes.some(w => w.url.includes('/api/indicators/versions') && w.url.includes('kind=rule'))],
    ],
  },
  {
    hash: '#/bt/21', wait: 900,
    checks: [
      ['详情页任务名', t => t.includes('SH600519 ma 绑定v2')],
      ['指标版本真实展示', t => t.includes('规则 v2') && t.includes('技术 v1') && t.includes('快照已冻结')],
      ['不再出现未上线占位', t => !t.includes('指标管理未上线')],
      ['指标卡渲染', t => t.includes('+8.80%')],
    ],
  },
  {
    // 规则与研判页签拆分（docs/PRD-规则与研判Tab拆分.md）：#/settings 默认落规则页签
    hash: '#/settings', wait: 700,
    checks: [
      ['设置页迁移提示', t => t.includes('规则阈值已接入版本管理')],
      ['指标管理跳转链接', t => t.includes('回测管理 → 指标管理')],
      ['三个页签齐全', t => t.includes('规则与研判') && t.includes('LLM 研判配置') && t.includes('系统配置')],
      ['规则页签内容', t => t.includes('三层权重与方向阈值') && t.includes('基本面规则')
        && t.includes('估值规则') && t.includes('技术面规则') && t.includes('大盘与回测')],
      ['规则保存/恢复默认按钮', t => t.includes('保存规则') && t.includes('恢复默认规则')],
      ['默认页签不渲染系统配置', t => !t.includes('保存系统配置')],
    ],
  },
  {
    hash: '#/settings/system', wait: 700,
    checks: [
      ['系统配置卡片', t => t.includes('系统配置') && t.includes('保存即时生效，无需重启')],
      ['5 个数值字段', t => t.includes('指数刷新(秒)') && t.includes('自选刷新(秒)')
        && t.includes('新闻拉取(秒)') && t.includes('新闻保留(天)') && t.includes('回测保留(条)')],
      ['间隔字段真实回填', (t, w) => {
        const vals = [...w.document.querySelectorAll('.ant-input-number-input')].map(i => i.value);
        return vals.includes('20') && vals.includes('8') && vals.includes('300')
          && vals.includes('7') && vals.includes('500');
      }],
      ['4 个数据源开关', t => t.includes('东方财富') && t.includes('腾讯财经')
        && t.includes('同花顺') && t.includes('国外 RSS')],
      // 页签保活后系统卡片与 LLM 卡片可能同时在 DOM（隐藏），须限定在系统配置卡片内数
      ['源开关组件渲染 4 个', (t, w) => {
        const card = [...w.document.querySelectorAll('.ant-card')].find(c => {
          const h = c.querySelector('.ant-card-head-title');
          return h && h.textContent.includes('系统配置');
        });
        return card && card.querySelectorAll('.ant-switch').length === 4;
      }],
      ['只读调度表', t => t.includes('定时任务（只读）') && t.includes('股票池全量同步')
        && t.includes('每日 08:00') && t.includes('每日 22:00') && t.includes('每周日 08:15')],
      ['crontab 管理说明', t => t.includes('宿主机 crontab') && t.includes('不提供编辑以免给出假能力')],
      ['任务状态入口链接', t => t.includes('执行情况与手动重跑请见') && t.includes('任务状态')],
      ['保存/恢复默认按钮', t => t.includes('保存系统配置') && t.includes('恢复默认')],
    ],
  },
  {
    hash: '#/settings/system', wait: 700,
    checks: [['系统配置就绪', t => t.includes('保存系统配置')]],
    actions: [
      // 改指数刷新 20→30，摘除同花顺开关，点保存 → 断言 POST 携带完整配置
      async (window) => {
        const idxInput = [...window.document.querySelectorAll('.ant-input-number-input')]
          .find(i => i.value === '20');
        if (!idxInput) throw new Error('找不到指数刷新输入框');
        const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set;
        setter.call(idxInput, '30');
        idxInput.dispatchEvent(new window.Event('input', { bubbles: true }));
        idxInput.dispatchEvent(new window.Event('change', { bubbles: true }));
        idxInput.dispatchEvent(new window.Event('blur', { bubbles: true }));
        await sleep(200);
        // 限定系统配置卡片内的开关（LLM 块也有一个），第 3 个是同花顺
        const card = [...window.document.querySelectorAll('.ant-card')].find(c => {
          const h = c.querySelector('.ant-card-head-title');
          return h && h.textContent.includes('系统配置');
        });
        if (!card) throw new Error('找不到系统配置卡片');
        const switches = [...card.querySelectorAll('.ant-switch')];
        if (switches.length !== 4) throw new Error('源开关数量不是 4，实际 ' + switches.length);
        switches[2].click();
        await sleep(200);
        const b = [...window.document.querySelectorAll('button')]
          .find(x => x.textContent.includes('保存系统配置'));
        if (!b) throw new Error('找不到保存系统配置按钮');
        b.click();
        await sleep(500);
      },
    ],
    afterChecks: [
      ['保存成功提示', t => t.includes('系统配置已保存') && t.includes('无需重启')],
      ['POST /api/settings/system 已发出', () => writes.some(w =>
        w.url.includes('/api/settings/system') && w.method === 'POST'
        && w.body.index_refresh_sec === 30
        && w.body.sources_enabled && w.body.sources_enabled.ths === false
        && w.body.sources_enabled.eastmoney === true)],
    ],
    actions2: [
      // 恢复默认：只回填不保存
      async (window) => {
        const b = [...window.document.querySelectorAll('button')]
          .find(x => x.textContent.replace(/\s/g, '') === '恢复默认');
        if (!b) throw new Error('找不到恢复默认按钮');
        b.click();
        await sleep(300);
      },
    ],
    after2: [
      ['恢复默认提示（未保存语义）', t => t.includes('已填入默认值') && t.includes('尚未保存')],
      ['指数刷新回填默认 10', (t, w) => [...w.document.querySelectorAll('.ant-input-number-input')]
        .some(i => i.value === '10')],
    ],
  },
  // ---------- §9.3 任务状态页 ----------
  {
    hash: '#/settings/tasks', wait: 900,
    checks: [
      ['任务状态标题', t => t.includes('任务状态')],
      ['限流说明如实标注秒数', t => t.includes('同一任务 300 秒一次')],
      ['回测队列概览四态计数', t => t.includes('回测队列概览') && t.includes('排队中')
        && t.includes('执行中') && t.includes('成功') && t.includes('失败')],
      ['队列真实数字', t => t.includes('37') && t.includes('4')],
      ['去回测管理跳转', t => t.includes('去回测管理')],
      ['手动重跑四项（含 dao 类）', t => t.includes('分析流水线') && t.includes('交易日历同步')
        && t.includes('股票主数据同步') && t.includes('回测重新排队')],
      ['原始任务名可见', t => t.includes('run_pipeline') && t.includes('requeue_backtests')],
      ['执行方式区分', t => t.includes('后台子进程') && t.includes('同步返回')],
      ['白名单安全说明', t => t.includes('服务端固定白名单') && t.includes('不接受自定义命令')],
      ['限流持久语义如实标注', t => t.includes('落库时间判定') && t.includes('服务重启也不会绕过')],
      ['执行记录表头', t => t.includes('开始时间') && t.includes('耗时')
        && t.includes('结束时间') && t.includes('输出 / 错误摘要')],
      ['记录中文名 + 原名', t => t.includes('分析流水线（手动）') && t.includes('分析流水线（定时）')
        && t.includes('回测 worker 心跳')],
      ['四态标签（含 skipped）', t => t.includes('跳过')],
      ['skipped 原因如实展示', t => t.includes('池内标的所属市场今日均休市')],
      ['耗时按量级换算', t => t.includes('2.2 分') && t.includes('1.80 秒')],
      ['running 耗时显示进行中', t => t.includes('进行中')],
      ['空 message 显示占位', t => t.includes('—')],
      ['侧栏高亮配置管理', t => t.includes('规则与研判')],
      ['未卡在登录页', t => !t.includes('请输入账号')],
    ],
  },
  {
    hash: '#/settings/tasks', wait: 900,
    checks: [['手动重跑就绪', t => t.includes('立即执行')]],
    actions: [
      // 点「分析流水线」的立即执行 → popconfirm 确认 → 断言 POST 与后台启动提示
      async (window) => {
        const rows = [...window.document.querySelectorAll('.ant-table-row')];
        const row = rows.find(r => r.textContent.includes('run_pipeline'));
        if (!row) throw new Error('找不到 run_pipeline 行');
        const b = row.querySelector('button');
        if (!b) throw new Error('找不到立即执行按钮');
        b.click();
        await sleep(350);
        const ok = confirmBtn(window, '分析流水线');
        ok.click();
        await sleep(600);
      },
    ],
    afterChecks: [
      ['后台启动提示', t => t.includes('任务已在后台启动')],
      ['POST /api/tasks/run_pipeline/run 已发出', () => writes.some(w =>
        w.url.includes('/api/tasks/run_pipeline/run') && w.method === 'POST')],
      ['限流倒计时下发到按钮', t => t.includes('后可重跑')],
    ],
    actions2: [
      // 再触发另一个任务，确认多任务互不影响
      async (window) => {
        const rows = [...window.document.querySelectorAll('.ant-table-row')];
        const row = rows.find(r => r.textContent.includes('sync_calendar'));
        if (!row) throw new Error('找不到 sync_calendar 行');
        row.querySelector('button').click();
        await sleep(350);
        confirmBtn(window, '交易日历同步').click();
        await sleep(600);
      },
    ],
    after2: [
      ['第二个任务触发已发出', () => writes.some(w => w.url.includes('/api/tasks/sync_calendar/run'))],
      ['两次后台启动提示都在', t => t.includes('任务已在后台启动')],
    ],
  },
  {
    // dao 类（requeue_backtests）走 200 同步返回；再点同一任务 → 服务端 429 限流
    hash: '#/settings/tasks', wait: 900,
    checks: [['手动重跑就绪', t => t.includes('回测重新排队')]],
    actions: [
      async (window) => {
        const row = [...window.document.querySelectorAll('.ant-table-row')]
          .find(r => r.textContent.includes('requeue_backtests'));
        if (!row) throw new Error('找不到 requeue_backtests 行');
        row.querySelector('button').click();
        await sleep(350);
        confirmBtn(window, '回测重新排队').click();
        await sleep(600);
      },
    ],
    afterChecks: [
      ['同步返回真实重排队数', t => t.includes('已把 3 个卡住的任务重新排队')],
      ['POST requeue 已发出', () => writes.some(w =>
        w.url.includes('/api/tasks/requeue_backtests/run') && w.method === 'POST')],
    ],
    actions2: [
      // 限流期内二次触发：按钮已禁用，走 fetch 直发验证前端错误展示链路
      async (window) => {
        const res = await window.fetch(
          'http://localhost:18501/forecast/api/tasks/requeue_backtests/run',
          { method: 'POST', body: '{}' });
        if (res.status !== 429) throw new Error('期望 429，实际 ' + res.status);
        const d = await res.json();
        if (!d.throttled || !/请 \d+s 后再试/.test(d.message || '')) {
          throw new Error('429 响应缺少 throttled/message');
        }
        // 前端 api.req 对非 2xx 抛 Error(message)，此处断言 message 能被如实取出
        window.__throttleMsg = d.message;
      },
    ],
    after2: [
      ['429 限流消息可如实展示', (t, w) => /请 \d+s 后再试/.test(w.__throttleMsg || '')],
      ['限流后按钮禁用', (t, w) => {
        const row = [...w.document.querySelectorAll('.ant-table-row')]
          .find(r => r.textContent.includes('requeue_backtests'));
        return row && row.querySelector('button').disabled;
      }],
    ],
  },
  {
    hash: '#/settings/tasks', wait: 900,
    checks: [['记录表就绪', t => t.includes('输出 / 错误摘要')]],
    actions: [
      // 点错误摘要 → 弹窗展示完整输出（长文本不截断丢失）
      async (window) => {
        const links = [...window.document.querySelectorAll('a')];
        const a = links.find(x => x.textContent.includes('incomplete=HK'));
        if (!a) throw new Error('找不到错误摘要链接');
        a.click();
        await sleep(450);
      },
    ],
    afterChecks: [
      ['摘要弹窗打开', t => t.includes('股票主数据同步（定时）')],
      ['完整错误堆栈可见', t => t.includes('ConnectionError 东财分页超时')],
    ],
  },
  {
    hash: '#/settings/tasks', wait: 900,
    checks: [['记录表就绪', t => t.includes('回测 worker 心跳')]],
    actions: [
      // 按任务名筛选 → 断言请求带 task_name 且列表只剩该任务
      async (window) => {
        const sel = [...window.document.querySelectorAll('.ant-select')];
        const target = sel.find(s => s.textContent.includes('按任务名筛选'));
        if (!target) throw new Error('找不到任务名筛选下拉');
        target.querySelector('.ant-select-selector').dispatchEvent(
          new window.MouseEvent('mousedown', { bubbles: true }));
        await sleep(350);
        const opt = [...window.document.querySelectorAll('.ant-select-item-option')]
          .find(o => o.textContent.includes('回测执行'));
        if (!opt) throw new Error('找不到回测执行选项');
        opt.click();
        await sleep(600);
      },
    ],
    afterChecks: [
      ['筛选请求带 task_name', () => writes.some(w =>
        w.url.includes('/api/tasks') && w.url.includes('task_name=backtest_run'))],
      // 只数执行记录表（手动重跑表的任务名常驻，不能一起数）
      ['记录表只剩筛选任务', (t, w) => {
        const card = [...w.document.querySelectorAll('.ant-card')].find(c => {
          const h = c.querySelector('.ant-card-head-title');
          return h && h.textContent.includes('执行记录');
        });
        if (!card) return false;
        const rows = [...card.querySelectorAll('.ant-table-row')];
        return rows.length === 1 && rows[0].textContent.includes('backtest_run');
      }],
    ],
  },

  // ---------- §9.1 LLM 调用统计卡片 ----------
  {
    hash: '#/settings/llm', wait: 900,
    before: () => { llmStatsMode = 'full'; },
    checks: [
      ['统计卡片标题', t => t.includes('LLM 调用统计')],
      ['启用状态标签', t => t.includes('已启用')],
      ['状态说明如实下发', t => t.includes('失败自动降级为规则叙事')],
      ['四项统计标签', t => t.includes('最近调用') && t.includes('调用成功率')
        && t.includes('结论采用率') && t.includes('平均耗时')],
      ['成功率 75.0%', t => t.includes('75.0%')],
      ['采用率 50.0%', t => t.includes('50.0%')],
      ['平均耗时 2.75 秒', t => t.includes('2.75 秒')],
      ['最近调用时间', t => t.includes('2026-12-10 07:30:12')],
      ['研判口径不含测试的说明', t => t.includes('不含连通性测试')],
      ['成功率与采用率差异解释', t => t.includes('接通了但输出不合规')],
      ['分组明细含两类', t => t.includes('大盘研判') && t.includes('连通性测试')],
      ['分组原始 kind 可见', t => t.includes('market_narrative') && t.includes('connectivity_test')],
      ['失败原因 TOP5', t => t.includes('失败原因 TOP5') && t.includes('500 Server Error')],
      ['最近调用列表三态', t => t.includes('已采用') && t.includes('输出不合规') && t.includes('调用失败')],
      ['降级策略说明', t => t.includes('降级策略') && t.includes('标注本期真实引擎来源')],
      ['未卡在登录页', t => !t.includes('请输入账号')],
    ],
    actions: [
      // 测试连通后统计应刷新（这里只验按钮发出请求且提示如实）
      async (window) => {
        const b = [...window.document.querySelectorAll('button')]
          .find(x => x.textContent.replace(/\s/g, '').includes('测试LLM连接'));
        if (!b) throw new Error('找不到测试 LLM 连接按钮');
        b.click();
        await sleep(400);
      },
    ],
    afterChecks: [
      ['测试请求已发出', () => writes.some(w => w.method === 'POST'
        && w.url.includes('/api/settings') && w.body.action === 'test_llm')],
      ['测试后重新拉取统计', () => writes.filter(w => w.url.includes('/api/settings/llm/stats')).length >= 2],
    ],
  },
  {
    hash: '#/settings/llm', wait: 900,
    before: () => { llmStatsMode = 'empty'; },
    checks: [
      ['无记录显示空态', t => t.includes('暂无 LLM 调用记录')],
      ['空态说明未配置情形', t => t.includes('未配置、未启用')],
      ['未启用状态标签', t => t.includes('未启用')],
      ['无记录不假报 0%', (t, w) => {
        const card = [...w.document.querySelectorAll('.ant-card')].find(c => {
          const h = c.querySelector('.ant-card-head-title');
          return h && h.textContent.includes('LLM 调用统计');
        });
        return !!card && !card.textContent.includes('0.0%');
      }],
      ['分组表空态文案', t => t.includes('暂无调用记录')],
    ],
    after: () => { llmStatsMode = 'full'; },
  },

  // ---------- §9.1 首页引擎来源标注：三态 + 非交易日 ----------
  {
    hash: '#/', wait: 900,
    before: () => { engineMode = 'llm'; },
    checks: [
      ['预测栏渲染', t => t.includes('预测栏')],
      ['LLM 引擎标签带模型名', t => t.includes('LLM 研判 · deepseek-chat')],
      ['LLM 期不显示降级提示条', (t, w) => !w.document.querySelector('.ant-alert-banner')],
      ['不误标确定性规则', (t, w) => {
        const tags = [...w.document.querySelectorAll('.ant-tag')].map(x => x.textContent);
        return !tags.some(x => x.includes('确定性规则'));
      }],
    ],
  },
  {
    hash: '#/', wait: 900,
    before: () => { engineMode = 'rule'; },
    checks: [
      ['规则引擎标签', t => t.includes('确定性规则')],
      ['降级原因如实展示', t => t.includes('本期引擎来源：确定性规则')
        && t.includes('500 Server Error')],
      ['降级提示条存在', (t, w) => !!w.document.querySelector('.ant-alert-banner')],
      ['不冒充 LLM', t => !t.includes('LLM 研判 ·')],
    ],
  },
  {
    hash: '#/', wait: 900,
    before: () => { engineMode = 'unknown'; },
    checks: [
      ['历史期标未记录', t => t.includes('引擎未记录')],
      ['历史期不假标 rule', (t, w) => {
        const tags = [...w.document.querySelectorAll('.ant-tag')].map(x => x.textContent);
        return !tags.some(x => x.trim() === '确定性规则');
      }],
      ['历史期不假标 LLM', t => !t.includes('LLM 研判 ·')],
    ],
  },
  {
    hash: '#/', wait: 900,
    before: () => { engineMode = 'skipped'; },
    checks: [
      ['非交易日标未研判', t => t.includes('未研判')],
      ['非交易日不假标 rule', (t, w) => {
        const tags = [...w.document.querySelectorAll('.ant-tag')].map(x => x.textContent);
        return !tags.some(x => x.trim() === '确定性规则');
      }],
    ],
    after: () => { engineMode = 'llm'; },
  },

  // ---------- §7 报告池 #/reports ----------
  {
    hash: '#/reports', wait: 900,
    checks: [
      ['报告中心标题', t => t.includes('报告中心')],
      ['口径说明写明分母', t => t.includes('分母是已对账数')],
      ['口径说明写明未对账不计 0%', t => t.includes('不计 0%')],
      ['四项概览标签', t => t.includes('报告期的数') && t.includes('已对账期')
        && t.includes('整体命中率') && t.includes('待对账')],
      ['概览：4 期 2 期已对账', (t, w) => {
        const items = [...w.document.querySelectorAll('.stat-item')].map(x => x.textContent);
        return items.some(x => x.includes('报告期的数') && x.includes('4'))
          && items.some(x => x.includes('已对账期') && x.includes('2'));
      }],
      // 整体命中率按条加权：(5+0)/(8+4)=41.7%，不是 (62.5+0)/2=31.3%
      ['整体命中率按条加权 41.7%', t => t.includes('41.7%')],
      ['不采用简单平均 31.3%', t => !t.includes('31.3%')],
      // pending 合计 = 272 + 279 + 128 + 0 = 679，按概览卡片定位而非全页文本
      ['待对账合计 679 条', (t, w) => {
        const items = [...w.document.querySelectorAll('.stat-item')];
        const it = items.find(x => {
          const l = x.querySelector('.label');
          return l && l.textContent.trim() === '待对账';
        });
        return !!it && it.querySelector('.value').textContent.trim() === '679';
      }],
      ['列表含命中率列', t => t.includes('命中率')],
      ['样本数与大盘判断列', t => t.includes('样本数') && t.includes('大盘判断')],
      ['部分对账显示 62.5%', t => t.includes('62.5%')],
      ['未对账显示标签而非 0%', t => t.includes('未对账')],
      ['真 0% 如实显示 0.0%', t => t.includes('0.0%')],
      ['非交易日期标记', t => t.includes('非交易日')],
      ['非交易日大盘显示未研判', t => t.includes('未研判')],
      ['待结算条数副文案', t => t.includes('279 条待结算')],
      ['三个操作入口', t => t.includes('明细') && t.includes('预测栏') && t.includes('原始报告')],
      ['侧栏高亮报告中心', (t, w) => {
        const sel = w.document.querySelector('.ant-menu-item-selected');
        return !!sel && sel.textContent.includes('报告中心');
      }],
      ['未卡在登录页', t => !t.includes('请输入账号')],
    ],
    actions: [
      async (window) => {
        const cb = [...window.document.querySelectorAll('.ant-checkbox-wrapper')]
          .find(x => x.textContent.includes('仅看已对账'));
        if (!cb) throw new Error('找不到「仅看已对账」勾选框');
        cb.querySelector('input').click();
        await sleep(350);
      },
    ],
    afterChecks: [
      ['筛选后只剩 2 期已对账', (t, w) => {
        const card = [...w.document.querySelectorAll('.ant-card')].find(c => {
          const h = c.querySelector('.ant-card-head-title');
          return h && h.textContent.includes('报告列表');
        });
        if (!card) return false;
        return card.querySelectorAll('.ant-table-row').length === 2;
      }],
      ['筛选后无未对账行', (t, w) => {
        const card = [...w.document.querySelectorAll('.ant-card')].find(c => {
          const h = c.querySelector('.ant-card-head-title');
          return h && h.textContent.includes('报告列表');
        });
        return !!card && !card.textContent.includes('20261209_073000');
      }],
    ],
    actions2: [
      // 点「预测栏」应带 run_id 跳首页
      async (window) => {
        const cb = [...window.document.querySelectorAll('.ant-checkbox-wrapper')]
          .find(x => x.textContent.includes('仅看已对账'));
        cb.querySelector('input').click();      // 取消筛选，恢复四期
        await sleep(300);
        const card = [...window.document.querySelectorAll('.ant-card')].find(c => {
          const h = c.querySelector('.ant-card-head-title');
          return h && h.textContent.includes('报告列表');
        });
        const row = [...card.querySelectorAll('.ant-table-row')]
          .find(r => r.textContent.includes('20261209_073000'));
        if (!row) throw new Error('找不到目标期行');
        const link = [...row.querySelectorAll('a')].find(a => a.textContent.trim() === '预测栏');
        if (!link) throw new Error('找不到预测栏链接');
        link.click();
        await sleep(600);
      },
    ],
    after2: [
      ['跳首页带 run_id', (t, w) => w.location.hash.includes('#/home')
        && w.location.hash.includes('run_id=20261209_073000')],
      ['首页正常渲染预测栏', t => t.includes('预测栏')],
      ['首页选中该期', (t, w) => {
        const sel = [...w.document.querySelectorAll('.ant-select-selection-item')]
          .map(x => x.textContent);
        return sel.some(x => x.includes('20261209_073000'));
      }],
    ],
  },
  {
    // 旧路由兼容：#/runs 仍可用（旧书签不失效）
    hash: '#/runs', wait: 900,
    checks: [
      ['旧 #/runs 仍渲染报告中心', t => t.includes('报告中心') && t.includes('命中率')],
      ['旧路由侧栏仍高亮报告中心', (t, w) => {
        const sel = w.document.querySelector('.ant-menu-item-selected');
        return !!sel && sel.textContent.includes('报告中心');
      }],
    ],
  },
  {
    // #/reports/<id> 直达详情 + 详情命中率与联动
    hash: '#/reports/20261210_073000', wait: 900,
    checks: [
      ['直达报告详情', t => t.includes('报告详情') && t.includes('20261210_073000')],
      ['详情含预测命中率项', t => t.includes('预测命中率')],
      ['详情命中率与列表同值 62.5%', (t, w) => {
        const th = [...w.document.querySelectorAll('th.ant-descriptions-item-label')]
          .find(x => x.textContent.trim() === '预测命中率');
        const td = th && th.nextElementSibling;
        return !!td && td.textContent.includes('62.5%');
      }],
      ['详情命中分子分母', (t, w) => {
        const th = [...w.document.querySelectorAll('th.ant-descriptions-item-label')]
          .find(x => x.textContent.trim() === '预测命中率');
        const td = th && th.nextElementSibling;
        return !!td && td.textContent.includes('5/8 条');
      }],
      ['详情有跳首页预测栏入口', t => t.includes('在首页预测栏看本期')],
      ['详情有回报告池入口', t => t.includes('回报告池')],
      ['侧栏高亮报告中心', (t, w) => {
        const sel = w.document.querySelector('.ant-menu-item-selected');
        return !!sel && sel.textContent.includes('报告中心');
      }],
    ],
  },
  {
    hash: '#/reports/20261209_073000', wait: 900,
    checks: [
      ['未对账期详情显示未对账', t => t.includes('预测命中率') && t.includes('未对账')],
      // antd bordered descriptions 渲染为 table：th.ant-descriptions-item-label +
      // td.ant-descriptions-item-content，没有 .ant-descriptions-item 包装元素。
      // 必须按 label 取相邻 content，不能全页搜文本（其他单元格可能含 0.0%）。
      ['未对账期详情不假报 0%', (t, w) => {
        const th = [...w.document.querySelectorAll('th.ant-descriptions-item-label')]
          .find(x => x.textContent.trim() === '预测命中率');
        if (!th) return false;
        const td = th.nextElementSibling;
        if (!td || !td.classList.contains('ant-descriptions-item-content')) return false;
        const v = td.textContent;
        return v.includes('未对账') && !v.includes('0.0%') && !v.includes('%');
      }],
      ['未对账期不显示分子分母', (t, w) => {
        const th = [...w.document.querySelectorAll('th.ant-descriptions-item-label')]
          .find(x => x.textContent.trim() === '预测命中率');
        const td = th && th.nextElementSibling;
        return !!td && !td.textContent.includes('条');
      }],
    ],
  },
  {
    // 首页反向联动：预测栏「报告明细」带当前期跳详情
    hash: '#/home', wait: 900,
    checks: [
      ['首页预测栏有报告明细入口', t => t.includes('报告明细')],
    ],
    actions: [
      async (window) => {
        const b = [...window.document.querySelectorAll('button')]
          .find(x => x.textContent.replace(/\s/g, '') === '报告明细');
        if (!b) throw new Error('找不到报告明细按钮');
        b.click();
        await sleep(600);
      },
    ],
    afterChecks: [
      ['跳报告详情带当前期', (t, w) => /#\/reports\/\d{8}_\d{6}/.test(w.location.hash)],
      ['落到详情页', t => t.includes('报告详情')],
    ],
  },
];

const sleep = (ms) => new Promise(r => setTimeout(r, ms));

// jsdom 不跑离场动画：点过的 popconfirm 会滞留在 DOM 里，多个共存。
// 必须按标题文案定位「本次那一个」，否则 find 会命中上一个残留弹层的确认按钮。
function confirmBtn(window, titlePart) {
  const pops = [...window.document.querySelectorAll('.ant-popover, .ant-popconfirm')];
  const pop = pops.find(p => p.textContent.includes(titlePart)
    && !p.className.includes('hidden'));
  if (!pop) throw new Error('找不到「' + titlePart + '」的确认弹层');
  const ok = [...pop.querySelectorAll('button')]
    .find(x => x.textContent.replace(/\s/g, '') === '执行');
  if (!ok) throw new Error('找不到执行确认按钮');
  return ok;
}

async function runScenario(sc) {
  if (sc.before) sc.before();
  const errors = [];
  const IGNORE = [/Not implemented: window\.getComputedStyle/, /Not implemented: window\.scrollTo/];
  const vc = new VirtualConsole();
  vc.on('jsdomError', (e) => {
    const msg = 'jsdomError: ' + ((e && e.message) || '');
    if (!IGNORE.some(re => re.test(msg))) errors.push(msg);
  });
  vc.on('error', (...a) => errors.push('console.error: ' + a.map(
    x => (x && x.stack ? x.stack : (typeof x === 'object' ? JSON.stringify(x) : String(x)))).join(' ')));
  vc.on('warn', () => {});

  const dom = new JSDOM(html, {
    url: 'http://localhost:18501/forecast/' + sc.hash,
    runScripts: 'outside-only', pretendToBeVisual: true, virtualConsole: vc,
  });
  const { window } = dom;
  // jsdom 对无 href 的 <a>.click() 会走默认导航（清空 hash → 路由跳回首页）。
  // 真实浏览器里空 href 锚点不导航，这是测试环境差异：屏蔽无 href 锚点的默认行为。
  window.document.addEventListener('click', (e) => {
    const a = e.target && e.target.closest ? e.target.closest('a') : null;
    if (a && !a.getAttribute('href')) e.preventDefault();
  }, true);
  window.sessionStorage.setItem('csrf', 'tok');
  window.sessionStorage.setItem('user', 'admin');
  window.fetch = async (url, opts) => {
    const data = respond(url, opts);
    const st = forced ? forced.status : 200;
    return {
      ok: st >= 200 && st < 300, status: st,
      json: async () => data,
      text: async () => JSON.stringify(data),
    };
  };
  window.matchMedia = window.matchMedia || (() => ({
    matches: false, addListener() {}, removeListener() {},
    addEventListener() {}, removeEventListener() {},
  }));
  window.ResizeObserver = window.ResizeObserver || class { observe() {} unobserve() {} disconnect() {} };
  const ctxStub = () => new Proxy({
    canvas: null, measureText: (t) => ({ width: String(t || '').length * 6 }),
    getImageData: (x, y, w2, h2) => ({ data: new Uint8ClampedArray(Math.max(1, w2 * h2 * 4)) }),
    createLinearGradient: () => ({ addColorStop() {} }),
    createRadialGradient: () => ({ addColorStop() {} }),
    createPattern: () => ({}),
  }, {
    get(target, prop) {
      if (prop in target) return target[prop];
      return () => {};
    },
    set(target, prop, value) { target[prop] = value; return true; },
  });
  window.HTMLCanvasElement.prototype.getContext = function (type) {
    if (String(type).includes('2d')) { const c = ctxStub(); c.canvas = this; return c; }
    return null;
  };

  const code = fs.readFileSync(path.join(ROOT, 'static', 'js', 'bundle.js'), 'utf8');
  try { window.eval(code); } catch (e) { errors.push('bundle eval 失败: ' + e.message); }

  await sleep(sc.wait || 700);
  const text = () => window.document.body.textContent || '';

  console.log('\n== ' + sc.hash + (sc.actions ? '（含交互）' : '') + ' ==');
  let bad = 0;
  const check = (list) => {
    for (const [name, fn] of list) {
      let ok = false;
      try { ok = fn(text(), window); } catch (e) { ok = false; }
      console.log((ok ? '  ✓ ' : '  ✗ ') + name);
      if (!ok) bad++;
    }
  };
  check(sc.checks);
  if (sc.actions) {
    for (const act of sc.actions) {
      try { await act(window); } catch (e) { errors.push('交互失败: ' + e.message); bad++; }
    }
    if (sc.afterChecks) check(sc.afterChecks);
  }
  if (sc.actions2) {
    for (const act of sc.actions2) {
      try { await act(window); } catch (e) { errors.push('交互2失败: ' + e.message); bad++; }
    }
    if (sc.after2) check(sc.after2);
  }
  if (errors.length) {
    console.log('  运行时错误：');
    for (const e of new Set(errors)) console.log('  ! ' + e);
    bad++;
  }
  try { window.close(); } catch (e) {}
  if (sc.after) sc.after();
  return bad;
}

(async () => {
  let totalBad = 0;
  for (const sc of scenarios) totalBad += await runScenario(sc);
  console.log('\n' + (totalBad ? `存在 ${totalBad} 处失败/错误` : '全部场景通过'));
  process.exit(totalBad ? 1 : 0);
})();