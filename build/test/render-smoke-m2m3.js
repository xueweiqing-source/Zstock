/* M2 股票池 + M3 回测任务/详情/对比 渲染冒烟：
 * jsdom 加载真实 index.html + bundle.js，假响应替代后端
 * （数据面已由 deploy/test/verify_stock_master.py / verify_backtest_async.py 覆盖），
 * 目的是抓模板/组件/响应式层面的运行时错误（白屏类问题）。
 *
 * 用法：node build/test/render-smoke-m2m3.js
 */
const fs = require('fs');
const path = require('path');
const { JSDOM, VirtualConsole } = require('jsdom');

const ROOT = path.resolve(__dirname, '..', '..');
const html = fs.readFileSync(path.join(ROOT, 'static', 'index.html'), 'utf8')
  .replace('src="static/js/bundle.js"', 'src="about:blank"');

// ---------- 假数据 ----------
const ME = { username: 'admin', csrf_token: 'tok' };

const POOL_STOCKS = {
  total: 2, page: 1, page_size: 20, sync_at: '2026-12-09 08:00:12', syncing: false,
  items: [
    { code: '600519', market: 'SH', name: '贵州茅台', name_pinyin: 'GZMT', currency: 'CNY',
      industry: '白酒', lot_size: 100, is_st: 0, is_hot: 1, hot_rank: 3,
      hot_source: '东财人气榜', status: 'active' },
    { code: '00700', market: 'HK', name: '腾讯控股', name_pinyin: 'TXKG', currency: 'HKD',
      industry: '互联网', lot_size: 100, is_st: 0, is_hot: 0, hot_rank: null,
      hot_source: null, status: 'active' },
  ],
};
const POOL_SEARCH = {
  total: 1, page: 1, page_size: 20, query: 'GZMT', sync_at: '2026-12-09 08:00:12', syncing: false,
  items: [POOL_STOCKS.items[0]],
};
const POOL_STATS = {
  markets: [
    { market: 'SH', total: 2300, active: 2200, suspended: 60, delisted: 40, hot: 60, st: 30,
      with_pinyin: 2300, last_sync: '2026-12-09 08:00:10' },
    { market: 'HK', total: 2932, active: 2687, suspended: 100, delisted: 145, hot: 40, st: 0,
      with_pinyin: 2900, last_sync: '2026-12-09 08:00:12' },
  ],
  sync_at: '2026-12-09 08:00:12', syncing: false, last_result: null,
};

const BT_RUNS = {
  total: 3, page: 1, page_size: 20,
  items: [
    { id: 12, name: 'SH600519 ma 止损8%', type: 'single', strategy: 'ma', status: 'succeeded',
      progress: 100, error: null, created_at: '2026-12-09 10:00:00', duration_sec: 1.2,
      total_return_pct: 12.5, max_drawdown_pct: 8.3, sharpe: 1.1, win_rate_pct: 55 },
    { id: 13, name: '全池预测跟随', type: 'pool', strategy: 'pred', status: 'running',
      progress: 42, error: null, created_at: '2026-12-09 10:05:00', duration_sec: null,
      total_return_pct: null, max_drawdown_pct: null, sharpe: null, win_rate_pct: null },
    { id: 14, name: 'SZ000002 rsi', type: 'single', strategy: 'rsi', status: 'failed',
      progress: 0, error: 'ValueError: klines 仅 12 根（需 >= 30）',
      created_at: '2026-12-09 10:06:00', duration_sec: 0.1,
      total_return_pct: null, max_drawdown_pct: null, sharpe: null, win_rate_pct: null },
  ],
};
const BT_DETAIL = {
  id: 12, name: 'SH600519 ma 止损8%', type: 'single', strategy: 'ma', status: 'succeeded',
  progress: 100, error: null, created_at: '2026-12-09 10:00:00', finished_at: '2026-12-09 10:00:02',
  duration_sec: 1.2, start_date: '2023-01-01', end_date: null, init_cash: 1000000,
  commission: 0.0003, stamp_tax: 0.0005, slippage_bps: 0, stop_loss_pct: 8,
  indicator_version_id: null,
  params: { fast: 5, slow: 20 }, universe: { code: '600519', market: 'SH' },
  total_return_pct: 12.5, ann_return_pct: 4.1, max_drawdown_pct: 8.3, sharpe: 1.1, calmar: 0.49,
  buy_hold_pct: 17.2, excess_pct: -4.7, n_trades: 6, n_open: 0, win_rate_pct: 55,
  profit_factor: 1.8, avg_win_pct: 5.2, avg_loss_pct: -2.9,
};
const BT_EQUITY = {
  run_id: 12,
  items: [
    { date: '2023-01-03', equity: 1000000, bench_equity: 1000000 },
    { date: '2023-01-04', equity: 1012000, bench_equity: 1008000 },
    { date: '2023-01-05', equity: 1005000, bench_equity: 1020000 },
    { date: '2023-01-06', equity: 1125000, bench_equity: 1172000 },
  ],
};
const BT_TRADES = {
  run_id: 12, total: 2, page: 1, page_size: 50,
  items: [
    { seq: 1, code: '600519', market: 'SH', entry_date: '2023-01-04', entry_price: 1700.5,
      exit_date: '2023-01-06', exit_price: 1780.2, shares: 100, ret_pct: 4.69, reason: '信号' },
    { seq: 2, code: '600519', market: 'SH', entry_date: '2023-02-01', entry_price: 1800,
      exit_date: null, exit_price: null, shares: 100, ret_pct: null, reason: '持仓中' },
  ],
};
const BT_POOL_DETAIL = {
  id: 13, name: '全池预测跟随', type: 'pool', strategy: 'pred', status: 'succeeded',
  progress: 100, error: null, created_at: '2026-12-09 10:05:00', duration_sec: 35.2,
  start_date: '2023-01-01', end_date: null, init_cash: 1000000,
  commission: 0.0003, stamp_tax: 0.0005, slippage_bps: 0, stop_loss_pct: 0,
  params: { weighted: true }, universe: { mode: 'all' },
  total_return_pct: 0.62, ann_return_pct: 0.2, max_drawdown_pct: 3.1, sharpe: 0.1, calmar: 0.06,
  buy_hold_pct: 17.12, excess_pct: -16.5, n_trades: 12, n_open: 0, win_rate_pct: null,
  profit_factor: null,
};
const BT_PER_STOCK = {
  run_id: 13,
  items: [
    { code: '600519', market: 'SH', bars: 250, n_preds: 8, n_signals: 6, n_bull: 5,
      pred_return_pct: 26.0, buy_hold_pct: 17.0, excess_pct: 9.0, max_dd_pct: 5.2,
      n_trades: 3, win_rate: 66.7 },
    { code: '00700', market: 'HK', bars: 240, n_preds: 6, n_signals: 4, n_bull: 2,
      pred_return_pct: -2.1, buy_hold_pct: 8.0, excess_pct: -10.1, max_dd_pct: 6.0,
      n_trades: 2, win_rate: 50 },
  ],
};
const BT_COMPARE = {
  runs: [
    { id: 12, name: 'SH600519 ma 止损8%', type: 'single', strategy: 'ma',
      start_date: '2023-01-01', end_date: null, init_cash: 1000000, commission: 0.0003,
      stamp_tax: 0.0005, slippage_bps: 0, stop_loss_pct: 8, status: 'succeeded',
      total_return_pct: 12.5, ann_return_pct: 4.1, max_drawdown_pct: 8.3, sharpe: 1.1,
      calmar: 0.49, buy_hold_pct: 17.2, excess_pct: -4.7, n_trades: 6, win_rate_pct: 55,
      profit_factor: 1.8, duration_sec: 1.2, params: { fast: 5, slow: 20 } },
    { id: 15, name: 'SH600519 ma 无快线10', type: 'single', strategy: 'ma',
      start_date: '2023-01-01', end_date: null, init_cash: 1000000, commission: 0.0003,
      stamp_tax: 0.0005, slippage_bps: 0, stop_loss_pct: 0, status: 'succeeded',
      total_return_pct: 9.8, ann_return_pct: 3.2, max_drawdown_pct: 10.1, sharpe: 0.8,
      calmar: 0.32, buy_hold_pct: 17.2, excess_pct: -7.4, n_trades: 4, win_rate_pct: 50,
      profit_factor: 1.4, duration_sec: 1.1, params: { fast: 10, slow: 30 } },
  ],
  equity: {
    '12': BT_EQUITY.items,
    '15': [
      { date: '2023-01-03', equity: 1000000, bench_equity: 1000000 },
      { date: '2023-01-04', equity: 1002000, bench_equity: 1008000 },
      { date: '2023-01-05', equity: 998000, bench_equity: 1020000 },
      { date: '2023-01-06', equity: 1098000, bench_equity: 1172000 },
    ],
  },
  diffs: { fast: [5, 10], slow: [20, 30], stop_loss_pct: [8, 0] },
};

function respond(url, opts) {
  const u = String(url);
  const body = opts && opts.body ? JSON.parse(opts.body) : {};
  if (u.includes('/api/me')) return ME;
  if (u.includes('/api/pool/stocks')) return u.includes('q=GZMT') ? POOL_SEARCH : POOL_STOCKS;
  if (u.includes('/api/pool/stats')) return POOL_STATS;
  if (u.includes('/api/pool/sync')) return { ok: true, started: true, message: '同步已在后台启动' };
  if (u.includes('/api/backtest/compare')) return BT_COMPARE;
  if (u.includes('/api/backtest/runs/12/equity')) return BT_EQUITY;
  if (u.includes('/api/backtest/runs/12/trades')) return BT_TRADES;
  if (u.includes('/api/backtest/runs/13/per-stock')) return BT_PER_STOCK;
  if (u.includes('/api/backtest/runs/13/equity')) return { run_id: 13, items: BT_EQUITY.items };
  if (u.includes('/api/backtest/runs/12')) return BT_DETAIL;
  if (u.includes('/api/backtest/runs/13')) return BT_POOL_DETAIL;
  if (u.includes('/api/backtest/runs')) {
    if (opts && opts.method === 'POST') return { ok: true, id: 99, name: body.name || 'x', status: 'pending' };
    return BT_RUNS;
  }
  if (u.includes('/api/backtest')) return { total: { n: 0, hit: 0, rate: null, avg_pct: null },
    by_direction: {}, by_confidence: {}, by_market: {} };
  if (u.includes('/api/stock/')) return { code: '600519', market: 'SH', name: '贵州茅台',
    latest: {}, history: [], pool: null };
  return {};
}

// ---------- 场景 ----------
const scenarios = [
  {
    hash: '#/pool', wait: 700,
    checks: [
      ['股票池标题', t => t.includes('股票池')],
      ['热门/全部 TAB', t => t.includes('热门') && t.includes('全部')],
      ['标的渲染（贵州茅台）', t => t.includes('贵州茅台') && t.includes('600519')],
      ['港股标的渲染', t => t.includes('腾讯控股')],
      ['热点标签与来源', t => t.includes('热 #3') && t.includes('东财人气榜')],
      ['同步时间展示', t => t.includes('2026-12-09 08:00:12')],
      ['覆盖统计表', t => t.includes('主数据覆盖') && t.includes('拼音覆盖')],
      ['侧栏含股票池菜单', t => t.includes('报告中心')],
      ['未卡在登录页', t => !t.includes('请输入账号')],
    ],
    actions: [
      // 搜索：触发 input + search
      async (window) => {
        const input = window.document.querySelector('.ant-input-search input, input[placeholder*="拼音"]');
        if (!input) throw new Error('找不到搜索框');
        const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set;
        setter.call(input, 'GZMT');
        input.dispatchEvent(new window.Event('input', { bubbles: true }));
        await sleep(500);   // 300ms 防抖
      },
    ],
    afterChecks: [
      ['拼音搜索命中', t => t.includes('贵州茅台')],
      ['搜索后港股行被过滤', t => !t.includes('腾讯控股')],
    ],
  },
  {
    hash: '#/backtest', wait: 700,
    checks: [
      ['回测任务标题', t => t.includes('回测任务')],
      ['任务名渲染', t => t.includes('SH600519 ma 止损8%') && t.includes('全池预测跟随')],
      ['状态标签（执行中/失败）', t => t.includes('执行中') && t.includes('失败')],
      ['失败原因展示', t => t.includes('klines 仅 12 根')],
      ['收益着色数值', t => t.includes('+12.50%')],
      ['新建回测按钮', t => t.includes('新建回测')],
      ['对比按钮（未选禁用态文案）', t => t.includes('对比所选')],
      ['旧版入口保留（准确率菜单可达）', t => t.includes('回测与准确率')],
    ],
    actions: [
      async (window) => {
        // 打开新建弹窗
        const btns = [...window.document.querySelectorAll('button')];
        const b = btns.find(x => x.textContent.includes('新建回测'));
        if (!b) throw new Error('找不到新建回测按钮');
        b.click();
        await sleep(400);
      },
    ],
    afterChecks: [
      ['新建弹窗打开', t => t.includes('新建回测任务') && t.includes('单标的策略')],
      ['表单字段齐全', t => t.includes('初始资金') && t.includes('佣金') && t.includes('止损%')],
    ],
  },
  {
    hash: '#/bt/12', wait: 900,
    checks: [
      ['详情页任务名', t => t.includes('SH600519 ma 止损8%')],
      ['指标卡渲染', t => t.includes('累计收益') && t.includes('+12.50%') && t.includes('买入持有基准')],
      ['参数快照', t => t.includes('参数快照') && t.includes('fast=5') && t.includes('600519.SH')],
      ['指标版本如实标注', t => t.includes('未绑定')],
      ['交易明细', t => t.includes('交易明细') && t.includes('1700.5') && t.includes('（持仓中）')],
      ['返回链接', t => t.includes('任务列表')],
    ],
  },
  {
    hash: '#/bt/13', wait: 900,
    checks: [
      ['全池详情任务名', t => t.includes('全池预测跟随')],
      ['分标的表', t => t.includes('分标的') && t.includes('有效信号/预测')],
      ['分标的收益', t => t.includes('+26.00%') && t.includes('-2.10%')],
      ['信号口径 6 / 8', t => t.includes('6 / 8')],
    ],
  },
  {
    hash: '#/bt/compare/12,15', wait: 900,
    checks: [
      ['对比标题（2 组）', t => t.includes('回测对比（2 组）')],
      ['指标对比表', t => t.includes('指标对比') && t.includes('累计收益')],
      ['两组数值都在', t => t.includes('+12.50%') && t.includes('+9.80%')],
      ['差异归因表', t => t.includes('参数 / 区间差异') && t.includes('快线') && t.includes('止损%')],
      ['曲线叠加区块', t => t.includes('净值曲线叠加')],
    ],
  },
  {
    hash: '#/accuracy', wait: 700,
    checks: [
      ['旧版页标题', t => t.includes('准确率对账与即时回测（旧版）')],
      ['新版入口链接', t => t.includes('前往新版「回测任务」')],
      ['对账统计仍在', t => t.includes('已对账样本')],
    ],
  },
];

const sleep = (ms) => new Promise(r => setTimeout(r, ms));

async function runScenario(sc) {
  const errors = [];
  const IGNORE = [/Not implemented: window\.getComputedStyle/];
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
  window.sessionStorage.setItem('csrf', 'tok');
  window.sessionStorage.setItem('user', 'admin');
  window.fetch = async (url, opts) => ({
    ok: true, status: 200,
    json: async () => respond(url, opts),
    text: async () => JSON.stringify(respond(url, opts)),
  });
  window.matchMedia = window.matchMedia || (() => ({
    matches: false, addListener() {}, removeListener() {},
    addEventListener() {}, removeEventListener() {},
  }));
  window.ResizeObserver = window.ResizeObserver || class { observe() {} unobserve() {} disconnect() {} };
  // jsdom 无 canvas 实现：返回 null 会让 echarts.init 抛错（真实浏览器不存在此问题）。
  // 给一个 no-op 2d context 桩，让图表代码路径完整跑通。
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
  // antd Modal/Drawer 挂到 body（Teleport），不在 #app 内 → 断言用 body 全文
  const text = () => window.document.body.textContent || '';

  console.log('\n== ' + sc.hash + ' ==');
  let bad = 0;
  const check = (list) => {
    for (const [name, fn] of list) {
      let ok = false;
      try { ok = fn(text()); } catch (e) { ok = false; }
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
  if (errors.length) {
    console.log('  运行时错误：');
    for (const e of new Set(errors)) console.log('  ! ' + e);
    bad++;
  }
  try { window.close(); } catch (e) {}
  return bad;
}

(async () => {
  let totalBad = 0;
  for (const sc of scenarios) totalBad += await runScenario(sc);
  console.log('\n' + (totalBad ? `存在 ${totalBad} 处失败/错误` : '全部场景通过'));
  process.exit(totalBad ? 1 : 0);
})();
