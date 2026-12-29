/* 规则与研判页签拆分渲染冒烟（docs/PRD-规则与研判Tab拆分.md §5）：
 * jsdom 加载真实 index.html + bundle.js，假响应替代后端（数据面由 deploy/test 覆盖），
 * 目的是验证页签/路由/分区保存/懒加载/保活/API Key 语义这些前端行为。
 *
 * 用法：node build/test/render-smoke-settings.js
 */
const fs = require('fs');
const path = require('path');
const { JSDOM, VirtualConsole } = require('jsdom');

const ROOT = path.resolve(__dirname, '..', '..');
const html = fs.readFileSync(path.join(ROOT, 'static', 'index.html'), 'utf8')
  .replace('src="static/js/bundle.js"', 'src="about:blank"');

const ME = { username: 'admin', csrf_token: 'tok' };

const RULES = {
  w_fund: 0.35, w_val: 0.30, w_tech: 0.35, dir_bull: 62, dir_bear: 45,
  fund_debt_ok: 50, fund_debt_mid: 70, fund_cf_pos: 0.05, fund_verdict_good: 68, fund_verdict_mid: 42,
  val_pe_cheap: 15, val_pe_fair: 30, val_pe_expensive: 60, val_pb_cheap: 1.2, val_pb_fair: 3,
  val_pos_low: 30, val_pos_high: 70, val_peg_good: 1, val_peg_fair: 2,
  tech_ma20_w: 14, tech_ma60_w: 13, tech_ma120_w: 9, tech_macd_w: 10,
  tech_rsi_overbought: 70, tech_rsi_oversold: 30, tech_vol_confirm: 1.2, tech_verdict_bull: 62,
  breadth_healthy: 55, breadth_weak: 42, breadth_soft: 48, backtest_flat_pct: 1,
};
const RULE_DEFAULTS = { ...RULES };
// 当前规则状态：reset_rules / POST 保存后会变，用来验证"恢复默认真的回填"
let rulesState = { ...RULES };

// GET /api/settings：api_key 恒为空串（不下发掩码），只给 api_key_set
const LLM = {
  enabled: true, api_base: 'https://api.deepseek.com/v1', api_key: '',
  api_key_set: true, model: 'deepseek-chat',
};

const LLM_STATS = {
  days: 30, state: 'enabled',
  state_note: '已启用：流水线大盘研判会尝试调用 LLM，失败自动降级为规则叙事',
  model: 'deepseek-chat', kind_labels: { market_narrative: '大盘研判', connectivity_test: '连通性测试' },
  business: { total: 4, ok_count: 3, used_count: 2, success_rate: 75.0, used_rate: 50.0,
              avg_sec: 2.75, last_at: '2026-12-10 07:30:12' },
  groups: [
    { kind: 'market_narrative', label: '大盘研判', total: 4, ok_count: 3, used_count: 2,
      success_rate: 75.0, used_rate: 50.0, avg_sec: 2.75, last_at: '2026-12-10 07:30:12' },
  ],
  recent: [
    { kind: 'market_narrative', model: 'deepseek-chat', ok: 1, used: 1, duration_sec: 1.0,
      error: null, created_at: '2026-12-10 07:30:12' },
  ],
  errors: [{ error: 'RuntimeError: 500 Server Error', count: 1 }],
};

const SYS_DEFAULTS = { index_refresh_sec: 10, watch_refresh_sec: 5, news_interval_sec: 300,
  news_keep_days: 7, bt_keep_runs: 500,
  sources_enabled: { eastmoney: true, tencent: true, ths: true, rss: true } };
const SYS_CONFIG = {
  system: { ...SYS_DEFAULTS, index_refresh_sec: 20, watch_refresh_sec: 8 },
  defaults: SYS_DEFAULTS,
  limits: { index_refresh_sec: [5, 300], watch_refresh_sec: [3, 300],
    news_interval_sec: [60, 3600], news_keep_days: [1, 90], bt_keep_runs: [10, 10000] },
  schedules: [
    { name: '股票池全量同步', schedule: '每日 08:00', managed_by: 'worker 内置调度（容器内）' },
    { name: '分析流水线', schedule: '每日 22:00', managed_by: 'worker 内置调度（容器内）' },
  ],
  schedule_note: '定时任务由 worker 内置调度执行（容器内）。',
};

const TASKS_PAYLOAD = {
  logs: [], backtest_queue: { pending: 0, running: 0, succeeded: 1, failed: 0 },
  whitelist: ['requeue_backtests'], tasks: [], log_labels: {}, cooldown_sec: 300, cooldown_left: {},
};

// 每个场景重新计数
let writes = [];

function respond(url, opts) {
  const u = String(url);
  const method = (opts && opts.method) || 'GET';
  const body = opts && opts.body ? JSON.parse(opts.body) : {};
  writes.push({ url: u, method, body });

  if (u.includes('/api/me')) return { status: 200, data: ME };
  if (u.includes('/api/settings/llm/stats')) return { status: 200, data: LLM_STATS };
  if (u.includes('/api/settings/system')) {
    if (method === 'POST') return { status: 200, data: { ok: true, system: body,
      message: '系统配置已保存（刷新间隔/新闻调度/源开关即时生效，无需重启）' } };
    return { status: 200, data: SYS_CONFIG };
  }
  if (u.includes('/api/settings')) {
    if (method === 'POST') {
      if (body.action === 'reset_rules') {
        rulesState = { ...RULE_DEFAULTS };
        return { status: 200, data: { ok: true, reset: true, rules: rulesState } };
      }
      if (body.action === 'test_llm') {
        return { status: 200, data: { ok: true, message: 'LLM 连接成功（deepseek-chat，耗时 1.20s）' } };
      }
      if (body.rules) {
        // 模拟后端校验：权重和必须为 1 → 422
        const sum = Number(body.rules.w_fund) + Number(body.rules.w_val) + Number(body.rules.w_tech);
        if (Math.abs(sum - 1) > 1e-6) {
          return { status: 422, data: { error: 'validation_failed',
            message: '权重之和必须等于 1（当前 ' + sum.toFixed(2) + '），保存被拒绝' } };
        }
        rulesState = { ...rulesState, ...body.rules };
      }
      return { status: 200, data: { ok: true, rules: rulesState } };
    }
    return { status: 200, data: { rules: rulesState, llm: { ...LLM }, defaults: RULE_DEFAULTS } };
  }
  if (u.includes('/api/tasks')) return { status: 200, data: TASKS_PAYLOAD };
  return { status: 200, data: {} };
}

const sleep = (ms) => new Promise(r => setTimeout(r, ms));

// 工具：按文本点 antd 页签
function clickTab(window, label) {
  const tab = [...window.document.querySelectorAll('.ant-tabs-tab')]
    .find(x => x.textContent.trim() === label);
  if (!tab) throw new Error('找不到页签：' + label);
  tab.click();
}
function activeTab(window) {
  const t = window.document.querySelector('.ant-tabs-tab-active');
  return t ? t.textContent.trim() : '';
}
function setInput(window, el, val) {
  const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set;
  setter.call(el, val);
  el.dispatchEvent(new window.Event('input', { bubbles: true }));
}
function findButton(window, label) {
  const b = [...window.document.querySelectorAll('button')]
    .find(x => x.textContent.replace(/\s/g, '') === label.replace(/\s/g, ''));
  if (!b) throw new Error('找不到按钮：' + label);
  return b;
}
function clickPopconfirmOk(window, titlePart) {
  const pops = [...window.document.querySelectorAll('.ant-popover, .ant-popconfirm')];
  const pop = pops.find(p => p.textContent.includes(titlePart));
  if (!pop) throw new Error('找不到确认弹层：' + titlePart);
  const ok = [...pop.querySelectorAll('button')]
    .find(x => ['确定', 'OK', '确 定'].includes(x.textContent.trim()));
  if (!ok) throw new Error('找不到确认按钮');
  ok.click();
}
function apiUrls(filter) {
  return writes.filter(w => w.url.includes(filter));
}

// ---------- 场景 ----------
const scenarios = [
  {
    name: '默认落地 #/settings：只有规则页签，懒加载只打 settings',
    hash: '#/settings', wait: 800,
    checks: [
      ['三个页签', (t, w) => {
        const labels = [...w.document.querySelectorAll('.ant-tabs-tab')].map(x => x.textContent.trim());
        return labels.join('|') === '规则与研判|LLM 研判配置|系统配置';
      }],
      ['默认激活规则页签', (t, w) => activeTab(w) === '规则与研判'],
      ['规则卡片组渲染', t => t.includes('三层权重与方向阈值') && t.includes('基本面规则')
        && t.includes('估值规则') && t.includes('技术面规则') && t.includes('大盘与回测')],
      ['规则操作按钮', t => t.includes('保存规则') && t.includes('恢复默认规则')],
      ['未挂载 LLM 页签', t => !t.includes('保存 LLM 配置') && !t.includes('LLM 调用统计')],
      ['未挂载系统配置页签', t => !t.includes('保存系统配置')],
      ['只请求 settings，未请求 system/stats', () => {
        const urls = writes.map(w => w.url);
        return urls.some(u => /\/api\/settings(\?|$)/.test(u))
          && !urls.some(u => u.includes('/api/settings/system'))
          && !urls.some(u => u.includes('/api/settings/llm/stats'));
      }],
      ['侧栏高亮规则与研判', (t, w) => {
        const sel = w.document.querySelector('.ant-menu-item-selected');
        return !!sel && sel.textContent.includes('规则与研判');
      }],
    ],
  },
  {
    name: '规则页签保存：只提交 rules，不提交 llm',
    hash: '#/settings', wait: 800,
    actions: [
      async (window) => { findButton(window, '保存规则').click(); await sleep(400); },
    ],
    afterChecks: [
      ['POST 只带 rules', () => {
        const p = writes.find(w => w.method === 'POST' && w.url.includes('/api/settings'));
        return !!p && !!p.body.rules && !('llm' in p.body);
      }],
      ['成功提示文案', t => t.includes('规则已保存（生成新版本），下次运行生效')],
    ],
  },
  {
    name: '规则校验失败：422 原文透出，表单值不清空',
    hash: '#/settings', wait: 800,
    actions: [
      async (window) => {
        const inp = window.document.querySelector('.ant-input-number-input');
        setInput(window, inp, '0.5');
        inp.dispatchEvent(new window.Event('blur', { bubbles: true }));
        await sleep(200);
        findButton(window, '保存规则').click();
        await sleep(400);
      },
    ],
    afterChecks: [
      ['422 文案透出', t => t.includes('权重之和必须等于 1')],
      // antd InputNumber 按 step=0.05 保留两位小数显示（0.50），这里按数值比较
      ['表单值保留未清空', (t, w) => Number(w.document.querySelector('.ant-input-number-input').value) === 0.5],
    ],
  },
  {
    name: '恢复默认规则：action=reset_rules，回填默认值',
    hash: '#/settings', wait: 800,
    before: () => { rulesState = { ...RULES, w_fund: 0.45 }; },
    checks: [
      ['初始值来自后端 0.45', (t, w) => w.document.querySelector('.ant-input-number-input').value === '0.45'],
    ],
    actions: [
      async (window) => {
        findButton(window, '恢复默认规则').click();
        await sleep(250);
        clickPopconfirmOk(window, '确认恢复默认规则');
        await sleep(400);
      },
    ],
    afterChecks: [
      ['POST action=reset_rules', () => writes.some(w => w.method === 'POST'
        && w.body.action === 'reset_rules' && !('llm' in w.body) && !('rules' in w.body))],
      ['已恢复默认规则提示', t => t.includes('已恢复默认规则')],
      ['默认值回填 0.35', (t, w) => w.document.querySelector('.ant-input-number-input').value === '0.35'],
    ],
  },
  {
    name: '切到 LLM 页签：写 hash、懒加载统计、API Key 不回显',
    hash: '#/settings', wait: 800,
    actions: [
      async (window) => { clickTab(window, 'LLM 研判配置'); await sleep(600); },
    ],
    afterChecks: [
      ['hash 写入 #/settings/llm', (t, w) => w.location.hash === '#/settings/llm'],
      ['激活 LLM 页签', (t, w) => activeTab(w) === 'LLM 研判配置'],
      ['LLM 配置卡与统计卡渲染', t => t.includes('保存 LLM 配置') && t.includes('LLM 调用统计') && t.includes('测试 LLM 连接')],
      ['统计接口已请求且默认 30 天', () => writes.some(w => w.url.includes('/api/settings/llm/stats') && w.url.includes('days=30'))],
      ['API Key 输入框为空（无掩码串）', (t, w) => {
        const el = [...w.document.querySelectorAll('input[type=password]')][0];
        return !!el && el.value === '';
      }],
      ['API Key 占位符提示已配置', (t, w) => {
        const el = [...w.document.querySelectorAll('input[type=password]')][0];
        return !!el && el.placeholder === '已配置（留空保持不变）';
      }],
      ['规则页签保活仍在 DOM', t => t.includes('保存规则')],
      ['系统页签仍未挂载', t => !t.includes('保存系统配置')],
      // rules 与 llm 页签各自首次进入各取一次 GET /api/settings（PRD §3.6），共 2 次
      ['settings 仅 rules+llm 各取 1 次', () => apiUrls('/api/settings').filter(w =>
        w.method === 'GET' && !w.url.includes('/stats') && !w.url.includes('/system')).length === 2],
    ],
  },
  {
    name: 'LLM 保存：只提交 llm，api_key 留空不变',
    hash: '#/settings/llm', wait: 900,
    actions: [
      async (window) => { findButton(window, '保存 LLM 配置').click(); await sleep(500); },
    ],
    afterChecks: [
      ['POST 只带 llm', () => {
        const p = writes.find(w => w.method === 'POST' && w.url.includes('/api/settings'));
        return !!p && !!p.body.llm && !('rules' in p.body);
      }],
      ['llm.api_key 为空串（绝非掩码串）', () => {
        const p = writes.find(w => w.method === 'POST' && w.url.includes('/api/settings'));
        return p.body.llm.api_key === '' && p.body.llm.enabled === true
          && p.body.llm.model === 'deepseek-chat';
      }],
      ['成功提示', t => t.includes('LLM 配置已保存，下次研判生效')],
      ['保存后重拉统计刷新状态', () => apiUrls('/api/settings/llm/stats').length >= 2],
    ],
  },
  {
    name: 'LLM 测试连接：留空 key 传空串，成功后重拉统计',
    hash: '#/settings/llm', wait: 900,
    actions: [
      async (window) => { findButton(window, '测试 LLM 连接').click(); await sleep(500); },
    ],
    afterChecks: [
      ['POST action=test_llm 且 key 为空串', () => writes.some(w => w.method === 'POST'
        && w.body.action === 'test_llm' && w.body.llm_api_key === '')],
      ['连接成功提示', t => t.includes('LLM 连接成功（deepseek-chat')],
      ['测试后重拉统计', () => apiUrls('/api/settings/llm/stats').length >= 2],
    ],
  },
  {
    name: 'LLM 输入新 key 保存：明文提交一次，成功后清空输入框',
    hash: '#/settings/llm', wait: 900,
    actions: [
      async (window) => {
        const el = [...window.document.querySelectorAll('input[type=password]')][0];
        setInput(window, el, 'sk-new-key-123456');
        await sleep(150);
        findButton(window, '保存 LLM 配置').click();
        await sleep(500);
      },
    ],
    afterChecks: [
      ['提交新 key', () => writes.some(w => w.method === 'POST' && w.body.llm
        && w.body.llm.api_key === 'sk-new-key-123456')],
      ['保存后输入框清空', (t, w) => [...w.document.querySelectorAll('input[type=password]')][0].value === ''],
      ['占位符仍是已配置', (t, w) => [...w.document.querySelectorAll('input[type=password]')][0].placeholder
        === '已配置（留空保持不变）'],
    ],
  },
  {
    name: '深链 #/settings/system：直达系统配置且不拉其他页签数据',
    hash: '#/settings/system', wait: 900,
    checks: [
      ['激活系统配置页签', (t, w) => activeTab(w) === '系统配置'],
      ['系统配置卡渲染', t => t.includes('保存系统配置') && t.includes('定时任务（只读）')],
      ['数值真实回填 20', (t, w) => [...w.document.querySelectorAll('.ant-input-number-input')]
        .some(i => i.value === '20')],
      ['未挂载规则/LLM 页签', t => !t.includes('保存规则') && !t.includes('LLM 调用统计')],
      ['未请求 stats 与 settings', () => !writes.some(w => w.url.includes('/api/settings/llm/stats')
        || /\/api\/settings(\?|$)/.test(w.url))],
    ],
  },
  {
    name: '兼容别名 #/settings/rules 落规则页签；未知子路径回落规则页签',
    hash: '#/settings/rules', wait: 700,
    checks: [
      ['激活规则页签', (t, w) => activeTab(w) === '规则与研判'],
      ['规则内容渲染', t => t.includes('保存规则')],
    ],
  },
  {
    name: '未知子路径 #/settings/xyz 回落规则页签',
    hash: '#/settings/xyz', wait: 700,
    checks: [
      ['激活规则页签', (t, w) => activeTab(w) === '规则与研判'],
      ['规则内容渲染', t => t.includes('保存规则')],
    ],
  },
  {
    name: '#/settings/tasks 仍为独立任务状态页',
    hash: '#/settings/tasks', wait: 900,
    checks: [
      ['渲染任务状态页', t => t.includes('任务状态') && t.includes('回测队列概览')],
      ['不是页签容器', (t, w) => !w.document.querySelector('.ant-tabs-tab')],
    ],
  },
  {
    name: '保活：规则页签改值 → 切 LLM 再切回，编辑仍在且不重复请求',
    hash: '#/settings', wait: 800,
    actions: [
      async (window) => {
        const inp = window.document.querySelector('.ant-input-number-input');
        setInput(window, inp, '0.4');
        inp.dispatchEvent(new window.Event('blur', { bubbles: true }));
        await sleep(200);
        clickTab(window, 'LLM 研判配置');
        await sleep(500);
      },
      async (window) => {
        clickTab(window, '规则与研判');
        await sleep(400);
      },
    ],
    afterChecks: [
      ['hash 回到 #/settings', (t, w) => w.location.hash === '#/settings'],
      ['激活规则页签', (t, w) => activeTab(w) === '规则与研判'],
      ['未保存编辑保留 0.4', (t, w) => Number(w.document.querySelector('.ant-input-number-input').value) === 0.4],
      // 切回不重新请求：仍只有 rules + llm 首次进入的 2 次 GET /api/settings
      ['切回不重新请求 settings', () => apiUrls('/api/settings').filter(w =>
        w.method === 'GET' && !w.url.includes('/stats')).length === 2],
      ['统计只请求过 1 次（切回不重拉）', () => apiUrls('/api/settings/llm/stats').length === 1],
    ],
  },
  {
    name: '前进后退：hash 变化驱动页签同步',
    hash: '#/settings', wait: 800,
    actions: [
      async (window) => { clickTab(window, '系统配置'); await sleep(500); },
      async (window) => {
        window.location.hash = '#/settings/llm';
        await sleep(500);
      },
      async (window) => {
        window.location.hash = '#/settings';
        await sleep(500);
      },
    ],
    afterChecks: [
      ['最终回到规则页签', (t, w) => activeTab(w) === '规则与研判'
        && w.location.hash === '#/settings'],
      ['系统页签已保活不丢', t => t.includes('保存系统配置')],
    ],
  },
  {
    name: '侧栏点「规则与研判」：从 LLM 页签回默认页签',
    hash: '#/settings/llm', wait: 900,
    actions: [
      async (window) => {
        const item = [...window.document.querySelectorAll('.ant-menu-item')]
          .find(x => x.textContent.trim() === '规则与研判');
        if (!item) throw new Error('找不到侧栏菜单');
        item.click();
        await sleep(600);
      },
    ],
    afterChecks: [
      ['hash 回 #/settings', (t, w) => w.location.hash === '#/settings'],
      ['激活规则页签', (t, w) => activeTab(w) === '规则与研判'],
      ['规则内容渲染', t => t.includes('保存规则')],
    ],
  },
];

async function runScenario(sc) {
  writes = [];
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
  window.document.addEventListener('click', (e) => {
    const a = e.target && e.target.closest ? e.target.closest('a') : null;
    if (a && !a.getAttribute('href')) e.preventDefault();
  }, true);
  window.sessionStorage.setItem('csrf', 'tok');
  window.sessionStorage.setItem('user', 'admin');
  window.fetch = async (url, opts) => {
    const r = respond(url, opts);
    return { ok: r.status >= 200 && r.status < 300, status: r.status,
      json: async () => r.data, text: async () => JSON.stringify(r.data) };
  };
  window.matchMedia = window.matchMedia || (() => ({
    matches: false, addListener() {}, removeListener() {},
    addEventListener() {}, removeEventListener() {},
  }));
  window.ResizeObserver = window.ResizeObserver || class { observe() {} unobserve() {} disconnect() {} };

  const code = fs.readFileSync(path.join(ROOT, 'static', 'js', 'bundle.js'), 'utf8');
  try { window.eval(code); } catch (e) { errors.push('bundle eval 失败: ' + e.message); }

  await sleep(sc.wait || 700);
  const text = () => window.document.body.textContent || '';

  console.log('\n== ' + sc.name + ' ==');
  let bad = 0;
  const check = (list) => {
    for (const [name, fn] of list) {
      let ok = false;
      try { ok = fn(text(), window); } catch (e) { ok = false; }
      console.log((ok ? '  ✓ ' : '  ✗ ') + name);
      if (!ok) bad++;
    }
  };
  check(sc.checks || []);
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
  if (sc.after) sc.after();
  return bad;
}

(async () => {
  let totalBad = 0;
  for (const sc of scenarios) totalBad += await runScenario(sc);
  console.log('\n' + (totalBad ? `存在 ${totalBad} 处失败/错误` : '全部场景通过'));
  process.exit(totalBad ? 1 : 0);
})();
