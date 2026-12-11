/* 首页渲染冒烟：jsdom 加载真实 index.html + 打包产物 bundle.js，
 * 用假响应替代后端（数据面已由 deploy/test/verify_home_m1.py 覆盖），
 * 目的是抓出模板/组件/响应式层面的**运行时错误**（白屏类问题）。
 *
 * 用法：node build/test/render-smoke.js
 */
const fs = require('fs');
const path = require('path');
const { JSDOM, VirtualConsole } = require('jsdom');

const ROOT = path.resolve(__dirname, '..', '..');
const html = fs.readFileSync(path.join(ROOT, 'static', 'index.html'), 'utf8')
  // 走本地文件加载 bundle，避免 jsdom 真的发网络请求
  .replace('src="static/js/bundle.js"', 'src="about:blank"');

const errors = [];
const IGNORE = [/Not implemented: window\.getComputedStyle/];   // jsdom 未实现，非应用缺陷
const vc = new VirtualConsole();
vc.on('jsdomError', (e) => {
  const msg = 'jsdomError: ' + ((e && e.message) || '');
  if (!IGNORE.some((re) => re.test(msg))) errors.push(msg);
});
vc.on('error', (...a) => errors.push('console.error: ' + a.map(
  (x) => (x && x.stack ? x.stack : (typeof x === 'object' ? JSON.stringify(x) : String(x)))).join(' ')));
vc.on('warn', (...a) => { /* antd 的弃用告警不算失败 */ });

const INDEX = {
  fetched_at: '2026-12-08 14:40:50', is_stale: false, ttl: 3,
  regions: ['a_shares', 'hk', 'us'],
  items: [], any_trading: true, refresh_interval: 10, calendar_verified: false,
  turnover: { total_yi: 14252.5, sh_yi: 6813.4, sz_yi: 7439.1 },
  breadth: { up: 2155, down: 169, flat: 33 },
  groups: [
    { region: 'a_shares', label: 'A股', items: [
      { region: 'a_shares', region_label: 'A股', name: '上证指数', code: '000001', market: 'A',
        market_label: 'A股', status: 'TRADING', phase: 'AFTERNOON', status_label: '交易中',
        phase_label: '午盘', is_trading: true, calendar_verified: false, price: 3642.03,
        open: 3600.1, prev_close: 3600.62, high: 3644.41, low: 3583.17, change: 41.41,
        change_pct: 1.15, amount: 683140000000, amount_yi: 6831.4,
        quote_time_local: '2026-12-08 14:40:50', quote_time_bj: '2026-12-08 14:40:50',
        quote_time_source: 'quote', source: '东方财富' },
      { region: 'a_shares', region_label: 'A股', name: '深证成指', code: '399001', market: 'A',
        market_label: 'A股', status: 'TRADING', phase: 'AFTERNOON', status_label: '交易中',
        phase_label: '午盘', is_trading: true, calendar_verified: false, price: 10776.74,
        open: 10590.28, prev_close: 10599.24, high: 10823.07, low: 10502.2, change: 177.5,
        change_pct: 1.67, amount: null, amount_yi: null,
        quote_time_local: '2026-12-08 14:40:45', quote_time_bj: '2026-12-08 14:40:45',
        quote_time_source: 'quote', source: '东方财富' },
    ]},
    { region: 'hk', label: '港股', items: [
      { region: 'hk', region_label: '港股', name: '恒生指数', code: 'HSI', market: 'HK',
        market_label: '港股', status: 'CLOSED', phase: 'AFTER_CLOSE', status_label: '已收盘',
        phase_label: '已收盘', is_trading: false, calendar_verified: false, price: 22584.29,
        open: 22398.4, prev_close: 22351.86, high: 22604.13, low: 22315.63, change: 232.43,
        change_pct: 1.04, amount: null, amount_yi: null,
        quote_time_local: '2026-12-08 16:08:00', quote_time_bj: '2026-12-08 16:08:00',
        quote_time_source: 'quote', source: '东方财富' },
    ]},
  ],
};

const NEWS = {
  cn: {
    region: 'domestic', region_key: 'cn', label: '国内',
    items: [
      { title: '央行开展逆回购操作', url: 'https://example.com/1', source: '东方财富7x24快讯',
        published_at: '2026-12-08 14:20:00', fetched_at: '2026-12-08 14:40:00', rank: 1 },
      { title: '两市成交额突破万亿', url: 'https://example.com/2', source: '东方财富7x24快讯',
        published_at: '2026-12-08 13:50:00', fetched_at: '2026-12-08 14:40:00', rank: 2 },
    ],
    fetched_at: '2026-12-08 14:40:00', next_fetch_at: '2026-12-08 14:45:00',
    is_stale: false, refetch_seconds: 300, db_error: null,
  },
  intl: {
    region: 'foreign', region_key: 'intl', label: '国外',
    items: [
      { title: "Fed's rate path in focus", url: 'https://example.com/3', source: 'CNBC',
        published_at: '2026-12-08 04:42:00', fetched_at: '2026-12-08 14:40:00', rank: 1 },
    ],
    fetched_at: '2026-12-08 14:40:00', next_fetch_at: '2026-12-08 14:45:00',
    is_stale: false, refetch_seconds: 300, db_error: null,
  },
};

const PRED = {
  run_id: '20991231_235900',
  run: { run_id: '20991231_235900', generated_at: '2099-12-31 23:59:00', market_trend: '偏多',
         market_score: 66.5, news_count: 12, stock_count: 6 },
  summary: { n: 6, distribution: { 看涨: 3, 震荡: 2, 看跌: 1 },
             confidence_dist: { 高: 2, 中: 2, 低: 2 }, gap_stocks: 2, gap_items: 3 },
  total: 2, page: 1, page_size: 20, pages: 1,
  items: [
    { code: '600519', market: 'SH', name: '示例A', direction: '看涨', confidence: '高',
      confidence_score: 80, composite_score: 78.2, brief: '基本面·估值·技术面结论', price: 12.5,
      change_pct: 2.31, pe_ttm: 12.5, pb: 1.52, gap_count: 0, gaps: [], has_gap: false,
      fund_score: 70, val_score: 65, tech_score: 80, price_at_pred: 10 },
    { code: '00700', market: 'HK', name: '腾讯控股', direction: '震荡', confidence: '中',
      confidence_score: 62, composite_score: 55.1, brief: '港股 PB 已修复', price: 380.2,
      change_pct: -1.02, pe_ttm: 18.2, pb: 3.1, gap_count: 2, gaps: ['基本面-PB', '技术面-RSI14'],
      has_gap: true, fund_score: 60, val_score: 50, tech_score: 55, price_at_pred: 385 },
  ],
};

const RUNS = { runs: [{ run_id: '20991231_235900', generated_at: '2099-12-31 23:59:00' }] };
const ME = { username: 'admin', csrf_token: 'tok' };

function respond(url) {
  if (url.includes('/api/me')) return ME;
  if (url.includes('/api/market/indices')) return INDEX;
  if (url.includes('/api/news')) return url.includes('region=intl') ? NEWS.intl : NEWS.cn;
  if (url.includes('/api/predictions')) return PRED;
  if (url.includes('/api/runs')) return RUNS;
  return {};
}

const dom = new JSDOM(html, {
  url: 'http://localhost:18501/forecast/',
  runScripts: 'outside-only',
  pretendToBeVisual: true,
  virtualConsole: vc,
});
const { window } = dom;

// 会话态：直接置登录（跳过登录页）
window.sessionStorage.setItem('csrf', 'tok');
window.sessionStorage.setItem('user', 'admin');
window.fetch = async (url) => ({
  ok: true, status: 200,
  json: async () => respond(String(url)),
  text: async () => JSON.stringify(respond(String(url))),
});
window.matchMedia = window.matchMedia || (() => ({
  matches: false, addListener() {}, removeListener() {},
  addEventListener() {}, removeEventListener() {},
}));
window.ResizeObserver = window.ResizeObserver || class { observe() {} unobserve() {} disconnect() {} };
window.HTMLCanvasElement.prototype.getContext = () => null;

const code = fs.readFileSync(path.join(ROOT, 'static', 'js', 'bundle.js'), 'utf8');
try {
  window.eval(code);
} catch (e) {
  errors.push('bundle eval 失败: ' + e.message);
}

setTimeout(() => {
  const app = window.document.getElementById('app');
  const text = (app ? app.textContent : '') || '';
  const checks = [
    ['挂载成功（#app 有内容）', !!app && app.children.length > 0],
    ['渲染出首页标题', text.includes('首页')],
    ['指数栏区块存在', text.includes('指数栏')],
    ['消息栏区块存在', text.includes('消息栏')],
    ['预测栏区块存在', text.includes('预测栏')],
    ['指数卡片渲染（上证指数）', text.includes('上证指数')],
    ['状态标签渲染（交易中）', text.includes('交易中')],
    ['今开/昨收渲染', text.includes('今开') && text.includes('昨收')],
    ['国内消息渲染', text.includes('央行开展逆回购操作')],
    ['预测表格渲染', text.includes('示例A') && text.includes('看涨')],
    ['缺口标签渲染', text.includes('缺口2')],
    // P1-4：预测栏操作列必须有「加自选」（PRD §5.3.2/§6.2.2 三处入口之一）
    ['预测栏有「加自选」入口', text.includes('加自选')],
    ['菜单项为「首页」', text.includes('报告中心')],
    ['未卡在登录页', !text.includes('登录')],
  ];
  let bad = 0;
  for (const [name, ok] of checks) {
    console.log((ok ? '  ✓ ' : '  ✗ ') + name);
    if (!ok) bad++;
  }

  // 点「加自选」必须真的弹出分组选择弹窗（只放个链接不改状态等于没做）
  const links = [...window.document.querySelectorAll('#app a')]
    .filter(a => (a.textContent || '').trim() === '加自选');
  if (!links.length) {
    console.log('  ✗ 找不到「加自选」链接');
    bad++;
  } else {
    links[0].dispatchEvent(new window.MouseEvent('click', { bubbles: true }));
    setTimeout(() => {
      // antd Modal 走 Teleport 到 body，不在 #app 内
      const body = window.document.body.textContent || '';
      const more = [
        ['点击后弹出加自选弹窗', body.includes('添加自选')],
        ['弹窗含分组多选', body.includes('加入分组（可多选')],
        ['弹窗回显标的代码', body.includes('SH') || body.includes('HK')],
      ];
      for (const [name, ok] of more) {
        console.log((ok ? '  ✓ ' : '  ✗ ') + name);
        if (!ok) bad++;
      }
      if (errors.length) {
        console.log('\n运行时错误：');
        for (const e of new Set(errors)) console.log('  ! ' + e);
        bad++;
      }
      const total = checks.length + more.length;
      console.log(`\n${total - (bad ? 1 : 0)}/${total} 项通过` + (bad ? '（存在失败或运行时错误）' : ''));
      process.exit(bad ? 1 : 0);
    }, 500);
  }
}, 800);
