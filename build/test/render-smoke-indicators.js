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

// 记录写请求，供交互断言
const writes = [];

function respond(url, opts) {
  const u = String(url);
  const method = (opts && opts.method) || 'GET';
  const body = opts && opts.body ? JSON.parse(opts.body) : {};
  writes.push({ url: u, method, body });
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
    hash: '#/settings', wait: 700,
    checks: [
      ['设置页迁移提示', t => t.includes('规则阈值已接入版本管理')],
      ['指标管理跳转链接', t => t.includes('回测管理 → 指标管理')],
      ['LLM 配置仍在', t => t.includes('LLM 研判配置')],
    ],
  },
];

const sleep = (ms) => new Promise(r => setTimeout(r, ms));

async function runScenario(sc) {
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