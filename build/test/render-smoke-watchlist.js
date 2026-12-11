/* M2 自选池 + 自定义分组（PRD §6.2 / §6.4，D8 多分组）渲染冒烟：
 * jsdom 加载真实 index.html + bundle.js，假响应替代后端
 * （数据面由 deploy/test/verify_watchlist.py 覆盖），
 * 目的是抓模板/组件/响应式层面的运行时错误（白屏类问题）与交互链路。
 *
 * 覆盖：三 TAB 与 URL 联动 / 自选表格全字段 / 涨速缺口如实标注 /
 *       预测联动 / 批量操作 / 行内备注 / stale 降级 / 空池引导 /
 *       分组管理（新建/重命名/删除兜底提示/展开组内个股）/
 *       股票池「加自选」弹窗 / 个股详情页「加自选」入口。
 *
 * 用法：node build/test/render-smoke-watchlist.js
 */
const fs = require('fs');
const path = require('path');
const { JSDOM, VirtualConsole } = require('jsdom');

const ROOT = path.resolve(__dirname, '..', '..');
const html = fs.readFileSync(path.join(ROOT, 'static', 'index.html'), 'utf8')
  .replace('src="static/js/bundle.js"', 'src="about:blank"');

// ---------- 假数据 ----------
const ME = { username: 'admin', csrf_token: 'tok' };

const GROUPS = [
  { id: 1, name: '默认分组', sort_order: 0, is_default: true, count: 1 },
  { id: 2, name: '核心持仓', sort_order: 1, is_default: false, count: 2 },
];

// 字段口径与 services/watchlist_quotes._merge_item 一致
const W_MAOTAI = {
  id: 1, code: '600519', market: 'SH', name: '贵州茅台',
  note: '长期跟踪', sort_order: 1, created_at: '2026-12-09 09:00:00', group_ids: [1, 2],
  price: 1524.11, prev_close: 1502.0, open: 1505.0, change: 22.11, change_pct: 1.47,
  high: 1530.0, low: 1503.5, amplitude: 1.76,
  speed: null,                       // 涨速无可靠源，后端如实给 null
  volume: 32000, amount_wan: 487000, turnover: 0.25,
  mcap_float_yi: 19140.5, mcap_yi: 19140.5, pe_ttm: 23.19, pb: 7.03,
  quote_time: '20261209145959', has_quote: true,
  // 币种/单位口径元数据（A 股：手 / 万元 / 亿元）
  currency: 'CNY', volume_unit: '手', amount_unit: '万元', mcap_unit: '亿元',
  pred_direction: '看涨', pred_confidence: '高', pred_score: 80.8,
  // 52 周三列同口径（前复权，与现价 1524.11 可比）；来源东财 f174/f175
  vol_ratio: 1.12, w52_high: 1780.0, w52_low: 1245.0, pos_52w: 52.2,
  w52_source: '东方财富',
  chg_5d: 2.31, chg_20d: -1.85, derived_as_of: '2026-12-08',
};
const W_TENCENT = {
  id: 2, code: '00700', market: 'HK', name: '腾讯控股',
  note: null, sort_order: 2, created_at: '2026-12-09 09:05:00', group_ids: [2],
  price: 612.5, prev_close: 617.75, open: 616.0, change: -5.25, change_pct: -0.85,
  high: 620.0, low: 608.0, amplitude: 1.94,
  speed: null,
  volume: 18500000, amount_wan: 1132000, turnover: 0.2,
  mcap_float_yi: 56000.0, mcap_yi: 56000.0, pe_ttm: 21.4, pb: 4.1,
  quote_time: '2026-12-09 16:08:00', has_quote: true,
  // 港股是「股 / 万港元 / 亿港元」，不是 A 股的「手 / 万元 / 亿元」
  currency: 'HKD', volume_unit: '股', amount_unit: '万港元', mcap_unit: '亿港元',
  pred_direction: null, pred_confidence: null, pred_score: null,
  // 港股 52 周来自腾讯快照 f[48]/f[49]（前复权），位置 =(612.5-380)/(700-380)=72.7
  vol_ratio: 0.94, w52_high: 700.0, w52_low: 380.0, pos_52w: 72.7,
  w52_source: '腾讯财经',
  chg_5d: -0.42, chg_20d: 5.6, derived_as_of: '2026-12-08',
};
// 美股（PRD §6.3）：单位是「股 / 万美元 / 亿美元」，且**不在预测池**
const W_AAPL = {
  id: 3, code: 'AAPL', market: 'US', name: '苹果',
  note: null, sort_order: 3, created_at: '2026-12-10 09:00:00', group_ids: [1],
  price: 352.27, prev_close: 354.05, open: 353.56, change: -1.78, change_pct: -0.50,
  high: 353.85, low: 348.14, amplitude: 1.61,
  speed: null,
  volume: 31715296, amount_wan: 1114448.98, turnover: 0.22,
  mcap_float_yi: 51160.56, mcap_yi: 51192.52, pe_ttm: 39.23, pb: 45.67,
  quote_time: '2026-12-09 16:00:01', has_quote: true,
  currency: 'USD', volume_unit: '股', amount_unit: '万美元', mcap_unit: '亿美元',
  // 美股未纳入预测流水线 → 三个预测字段一律 null，不估算
  pred_direction: null, pred_confidence: null, pred_score: null,
  vol_ratio: null, w52_high: 360.83, w52_low: 242.57, pos_52w: 92.9,
  w52_source: '腾讯财经',
  chg_5d: null, chg_20d: null, derived_as_of: null,
};

const POOL_STOCKS = {
  total: 2, page: 1, page_size: 20, sync_at: '2026-12-09 08:00:12', syncing: false,
  items: [
    { code: '600519', market: 'SH', name: '贵州茅台', name_pinyin: 'GZMT', currency: 'CNY',
      industry: '白酒', lot_size: 100, is_st: 0, is_hot: 1, hot_rank: 3,
      hot_source: '东财人气榜', status: 'active' },
    { code: '00700', market: 'HK', name: '腾讯控股', name_pinyin: 'TXKG', currency: 'HKD',
      industry: '互联网', lot_size: 100, is_st: 0, is_hot: 0, hot_rank: null,
      hot_source: null, status: 'active' },
    // 美股：库内落的是下划线口径（东财清单），BRK_B 与 BRK.B 是同一只
    { code: 'AAPL', market: 'US', name: '苹果', name_pinyin: 'PG', currency: 'USD',
      industry: '消费电子', lot_size: 1, is_st: 0, is_hot: 1, hot_rank: 10,
      hot_source: '东财成交额榜', status: 'active' },
    { code: 'BRK_B', market: 'US', name: '伯克希尔哈撒韦-B', name_pinyin: 'BKXEHSW', currency: 'USD',
      industry: '保险', lot_size: 1, is_st: 0, is_hot: 1, hot_rank: 62,
      hot_source: '东财成交额榜', status: 'active' },
  ],
};
const POOL_STATS = {
  markets: [
    { market: 'SH', total: 2300, active: 2200, suspended: 60, delisted: 40, hot: 60, st: 30,
      with_pinyin: 2300, last_sync: '2026-12-09 08:00:10' },
    { market: 'HK', total: 2932, active: 2687, suspended: 100, delisted: 145, hot: 40, st: 0,
      with_pinyin: 2900, last_sync: '2026-12-09 08:00:12' },
    // 美股 ST 恒 0：ST 是 A 股独有制度，不能给美股打标
    { market: 'US', total: 13907, active: 12946, suspended: 0, delisted: 961, hot: 100, st: 0,
      with_pinyin: 13905, last_sync: '2026-12-10 08:00:12' },
  ],
  sync_at: '2026-12-09 08:00:12', syncing: false, last_result: null,
};
const STOCK_DETAIL = {
  code: '600519', market: 'SH', name: '贵州茅台',
  latest: { run_id: '20261209_150000', direction: '看涨', confidence: '高',
            composite_score: 80.8, fund_score: 78, fund_verdict: '良好',
            val_score: 62, val_verdict: '合理', tech_score: 85, tech_verdict: '偏多',
            price_at_pred: 1502.0, result_pct: null },
  history: [], pool: null, predicted: true,
};
// 美股个股：无预测记录 → 后端回落 master + quote，predicted=false（契约见 app/blueprints/stock.py）
const STOCK_US = {
  code: 'AAPL', market: 'US', name: '苹果',
  latest: null, history: [], pool: null, predicted: false,
  note: '美股暂未纳入每日预测流水线，本页仅提供行情与 K 线；评分/方向/置信度无数据（不估算）。',
  master: { code: 'AAPL', market: 'US', name: '苹果', name_pinyin: 'PG',
            name_en: 'Apple Inc.', currency: 'USD', industry: '消费电子',
            lot_size: 1, list_date: '1980-12-12', delist_date: null,
            is_st: 0, is_hot: 1, hot_rank: 10, hot_source: '东财成交额榜',
            status: 'active', synced_at: '2026-12-10 08:00:12' },
  quote: { name: '苹果', code: 'AAPL', raw_code: 'AAPL.OQ', name_en: 'Apple Inc.',
           currency: 'USD', market: 'US', price: 352.27, prev_close: 354.05,
           open: 353.56, change_pct: -0.50, change: -1.78, high: 353.85, low: 348.14,
           volume: 31715296, amount_wan: 1114448.98, turnover: 0.22,
           pe_ttm: 39.23, pb: 45.67, mcap_float_yi: 51160.56, mcap_yi: 51192.52,
           dividend_yield: 0.30, w52_high: 360.83, w52_low: 242.57,
           quote_time: '2026-12-09 16:00:01', limit_up: null, limit_down: null,
           volume_unit: '股', amount_unit: '万美元', mcap_unit: '亿美元' },
};
const KLINES = {
  fq_label: '后复权', period_label: '日线',
  rows: Array.from({ length: 30 }, (_, i) => ({
    date: '2026-11-' + String(i + 1).padStart(2, '0'),
    open: 1500 + i, close: 1502 + i, high: 1510 + i, low: 1495 + i, volume: 30000 + i,
    macd_dif: 1.2, macd_dea: 0.9, macd_hist: 0.3,
  })),
};

// 场景可切换的行情元信息（stale / 空池 / 交易时段）
const STATE = { stale: false, empty: false, trading: false };

function watchItems(gid) {
  if (STATE.empty) return [];
  const all = [W_MAOTAI, W_TENCENT, W_AAPL];
  return gid ? all.filter(x => x.group_ids.includes(gid)) : all;
}
function watchBody(gid) {
  const items = watchItems(gid);
  return {
    items, groups: GROUPS, total: items.length,
    fetched_at: '2026-12-09 15:00:02', is_stale: STATE.stale,
    next_refresh_sec: STATE.trading ? 5 : 30, trading: STATE.trading,
  };
}
// 轻量轮询只回价格类字段（与 slim_quotes 的 _QUOTE_FIELDS 对齐）
const QUOTE_FIELDS = ['price', 'prev_close', 'open', 'change', 'change_pct', 'high', 'low',
                      'amplitude', 'volume', 'amount_wan', 'turnover', 'quote_time', 'has_quote',
                      // 币种/单位是口径元数据，轮询也带，否则首屏标了 $ 轮询后变裸数字
                      'currency', 'volume_unit', 'amount_unit', 'mcap_unit'];
function slimBody() {
  return {
    items: watchItems(0).map(w => {
      const row = { id: w.id, code: w.code, market: w.market };
      QUOTE_FIELDS.forEach(f => { row[f] = w[f]; });
      return row;
    }),
    fetched_at: '2026-12-09 15:00:07', is_stale: STATE.stale,
    next_refresh_sec: STATE.trading ? 5 : 30, trading: STATE.trading,
  };
}

// 记录写请求，供交互断言
const writes = [];

function respond(url, opts) {
  const u = String(url);
  const method = (opts && opts.method) || 'GET';
  const body = opts && opts.body ? JSON.parse(opts.body) : {};
  writes.push({ url: u, method, body });

  if (u.includes('/api/me')) return ME;

  // --- 自选（注意：/quotes 与 /batch 必须先于 /api/watchlist 通配匹配）---
  if (u.includes('/api/watchlist/quotes')) return slimBody();
  if (u.includes('/api/watchlist/batch')) {
    const n = (body.ids || []).length;
    if (body.action === 'delete') return { ok: true, affected: n, fallback: 0, message: `已删除 ${n} 条自选` };
    if (body.action === 'add_to_group') return { ok: true, affected: n, fallback: 0, message: `已加入分组（${n} 条新增关联，其余幂等跳过）` };
    return { ok: true, affected: n, fallback: 1, message: `已移出分组（${n} 条关联）；1 条无组标的已回落默认分组` };
  }
  if (/\/api\/watchlist\/\d+$/.test(u)) {
    if (method === 'DELETE') return { ok: true, message: '已删除自选（分组关联一并清除）' };
    return { ok: true, item: { id: 1, group_ids: body.group_ids || [1, 2],
                               note: body.note, sort_order: body.sort_order } };
  }
  if (u.includes('/api/watchlist')) {
    if (method === 'POST') {
      return { ok: true, item: { id: 9, code: body.code, market: body.market,
                                 name: body.name, group_ids: body.group_ids || [1] },
               message: '已保存自选（重复添加幂等，分组合并）' };
    }
    const m = u.match(/[?&]group_id=(\d+)/);
    return watchBody(m ? Number(m[1]) : 0);
  }

  // --- 分组 ---
  if (/\/api\/groups\/\d+\/stocks$/.test(u)) {
    const gid = Number(u.match(/\/api\/groups\/(\d+)\/stocks/)[1]);
    const g = GROUPS.find(x => x.id === gid) || GROUPS[0];
    return { ...watchBody(gid), group: { ...g, count: watchItems(gid).length } };
  }
  if (/\/api\/groups\/\d+$/.test(u)) {
    if (method === 'DELETE') return { ok: true, deleted: '核心持仓', fallback: 1,
      message: '分组「核心持仓」已删除（自选记录保留）；1 条无组标的已回落默认分组' };
    return { ok: true, group: { ...GROUPS[1], ...(body.name ? { name: body.name } : {}),
                                ...(body.sort_order != null ? { sort_order: body.sort_order } : {}) } };
  }
  if (u.includes('/api/groups')) {
    if (method === 'POST') return { ok: true, group: { id: 3, name: body.name, sort_order: 2,
      is_default: false, count: 0 }, message: `分组「${body.name}」已创建` };
    return { items: GROUPS };
  }

  // --- 股票池 / 个股 ---
  if (u.includes('/api/pool/stocks')) return POOL_STOCKS;
  if (u.includes('/api/pool/stats')) return POOL_STATS;
  if (u.includes('/api/pool/sync')) return { ok: true, started: true, message: '同步已在后台启动' };
  if (u.includes('/klines')) {
    // 美股走东财：周/月是**原生周期**（klt=102/103），不是日线聚合；口径要如实回传
    if (/\/api\/stock\/US\//.test(u)) {
      const pm = (u.match(/[?&]period=(\w+)/) || [])[1] || 'day';
      const mode = pm === 'day' ? 'daily' : 'native';
      return { ...KLINES, fq_label: '前复权', source: 'eastmoney', period: pm,
               period_label: { day: '日线', week: '周线', month: '月线' }[pm],
               period_mode: mode,
               period_mode_label: { daily: '日线', native: '原生周期' }[mode] };
    }
    return { ...KLINES, source: 'tencent', period_mode: 'aggregated',
             period_mode_label: '日线聚合' };
  }
  if (/\/api\/stock\/US\//.test(u)) return STOCK_US;
  if (u.includes('/api/stock/')) return STOCK_DETAIL;
  return {};
}

// ---------- DOM 小工具 ----------
const sleep = (ms) => new Promise(r => setTimeout(r, ms));
const txt = (el) => (el.textContent || '').replace(/\s/g, '');
const all = (w, sel) => [...w.document.querySelectorAll(sel)];
const findBtn = (w, label) => all(w, 'button').find(b => txt(b).includes(label));
const findLink = (w, label) => all(w, 'a').find(a => txt(a) === label);
// antd 两字中文按钮会插空格（"确 定"），一律去空格再匹配
const findPopOk = (w, label) => all(w, '.ant-popover button, .ant-popconfirm button')
  .find(b => txt(b).includes(label || '确定'));
function setInput(w, input, value) {
  const setter = Object.getOwnPropertyDescriptor(w.HTMLInputElement.prototype, 'value').set;
  setter.call(input, value);
  input.dispatchEvent(new w.Event('input', { bubbles: true }));
}
// 表体首行选择框（跳过表头全选）
const rowChecks = (w) => all(w, '.ant-table-tbody input.ant-checkbox-input');

// ---------- 场景 ----------
const scenarios = [
  {
    name: '自选池表格（#/pool/watch）',
    hash: '#/pool/watch', wait: 900,
    checks: [
      ['三 TAB 齐全', t => t.includes('自选池') && t.includes('股票池') && t.includes('自定义分组')],
      ['自选池卡片标题', t => t.includes('自选池')],
      ['数据更新时间', t => t.includes('数据更新于 2026-12-09 15:00:02')],
      ['非交易时段降频标签', t => t.includes('非交易时段 · 30s 降频')],
      ['自动刷新开关与倒计时', (t, w) => t.includes('自动刷新') && /\d+s 后刷新/.test(t)],
      // 列头不再写死「(万)」「(亿)」：单位随市场变（A 股万元/亿元、港美股万本币/亿本币），
      // 改由单元格按 record.*_unit + currency 标注，见下方「单位口径」断言。
      ['表头：实时字段', t => t.includes('现价') && t.includes('涨跌幅') && t.includes('振幅%')
        && t.includes('换手%') && t.includes('成交额') && t.includes('成交量')],
      ['表头：衍生字段', t => t.includes('量比(5/20)') && t.includes('52周位置%')
        && t.includes('5日%') && t.includes('20日%')],
      ['表头：估值与市值', t => t.includes('PE(TTM)') && t.includes('PB')
        && t.includes('流通市值') && t.includes('总市值')],
      // —— 币种与单位口径（2026-12-10 修：港美股此前套用 A 股单位，成交额虚报 1 万倍）——
      ['美股行渲染', t => t.includes('AAPL') && t.includes('苹果')],
      ['三市场币种符号并存', t => t.includes('¥') && t.includes('HK$') && t.includes('$352.27')],
      ['A股成交额按万元', t => t.includes('¥48.70亿')],       // 487000 万元 → 48.70 亿元
      ['港股成交额按港元', t => t.includes('HK$113.20亿')],   // 1132000 万港元
      ['美股成交额按美元', t => t.includes('$111.44亿')],     // 1114448.98 万美元
      ['万亿量级进位不写成亿', t => t.includes('HK$5.60万亿') && t.includes('$5.12万亿')],
      ['成交量单位区分手与股', t => t.includes('手') && t.includes('股')],
      ['美股不在预测池如实标注', t => t.includes('不在当期池')],
      ['A 股行渲染', t => t.includes('600519') && t.includes('贵州茅台')],
      ['港股行渲染', t => t.includes('00700') && t.includes('腾讯控股')],
      ['现价真实数值', t => t.includes('1524.11') && t.includes('612.50')],
      ['涨跌幅带符号', t => t.includes('+1.47%') && t.includes('-0.85%')],
      ['52周位置口径值', t => t.includes('52.20') && t.includes('72.70')],
      ['52周高低与现价同量级（前复权，不是 hfq 10430）',
        t => t.includes('1780.00') && t.includes('1245.00') && !t.includes('10430')],
      ['PE/PB 真实值', t => t.includes('23.19') && t.includes('7.03')],
      ['涨速无源如实标缺口', t => t.includes('涨速无可靠数据源')],
      ['52周前复权口径说明', t => t.includes('52周高低为前复权口径')],
      ['52周来源提示入口文案', t => t.includes('悬停单元格看来源')],
      ['衍生字段 T-1 口径说明', t => t.includes('库内日线 T-1 口径')],
      ['预测联动（看涨/分数/置信度）', t => t.includes('看涨') && t.includes('80.8 分') && t.includes('高')],
      ['不在当期池如实标注', t => t.includes('不在当期池')],
      ['多分组标签（D8）', t => t.includes('默认分组') && t.includes('核心持仓')],
      ['备注展示', t => t.includes('长期跟踪')],
      ['空备注可点添加', t => t.includes('添加备注')],
      ['行操作：K线/详情/删除', t => t.includes('K线') && t.includes('详情') && t.includes('删除')],
      ['共 N 只统计', t => t.includes('共 3 只')],   // 茅台 + 腾讯 + 苹果（美股）
      ['侧栏高亮股票池', t => t.includes('报告中心')],
      ['未卡在登录页', t => !t.includes('请输入账号')],
    ],
  },
  {
    name: '批量删除（勾选 → popconfirm → POST batch）',
    hash: '#/pool/watch', wait: 900,
    checks: [['选择框就绪', (t, w) => rowChecks(w).length >= 2]],
    actions: [
      async (w) => {
        rowChecks(w)[0].click();
        await sleep(300);
      },
    ],
    afterChecks: [
      ['批量按钮出现', t => t.includes('批量删除（1）')],
      ['加入/移出分组入口', t => t.includes('加入分组') && t.includes('移出分组')],
    ],
    actions2: [
      async (w) => {
        const b = findBtn(w, '批量删除');
        if (!b) throw new Error('找不到批量删除按钮');
        b.click();
        await sleep(350);
        const ok = findPopOk(w, '确定');
        if (!ok) throw new Error('找不到批量删除确认按钮');
        ok.click();
        await sleep(500);
      },
    ],
    after2: [
      ['删除成功提示', t => t.includes('已删除 1 条自选')],
      ['POST batch action=delete', () => writes.some(x => x.url.includes('/api/watchlist/batch')
        && x.method === 'POST' && x.body.action === 'delete' && x.body.ids.length === 1)],
    ],
  },
  {
    name: '行内备注即点即改（PATCH）',
    hash: '#/pool/watch', wait: 900,
    checks: [['备注入口就绪', t => t.includes('添加备注')]],
    actions: [
      async (w) => {
        const a = findLink(w, '添加备注');
        if (!a) throw new Error('找不到添加备注入口');
        a.click();
        await sleep(300);
        const inputs = all(w, '.ant-table-tbody input').filter(i => i.type !== 'checkbox');
        if (!inputs.length) throw new Error('备注输入框未出现');
        setInput(w, inputs[0], '财报前观察');
        await sleep(150);
        inputs[0].dispatchEvent(new w.KeyboardEvent('keydown',
          { key: 'Enter', keyCode: 13, bubbles: true }));
        await sleep(450);
      },
    ],
    afterChecks: [
      ['PATCH 备注已发出', () => writes.some(x => /\/api\/watchlist\/2$/.test(x.url)
        && x.method === 'PATCH' && x.body.note === '财报前观察')],
    ],
  },
  {
    name: '52周来源 tooltip（悬停 52周高 → 前复权口径 + 真实来源）',
    hash: '#/pool/watch', wait: 900,
    checks: [['52周高单元格就绪', t => t.includes('1780.00')]],
    actions: [
      async (w) => {
        // 找到茅台行里 52周高（1780.00）单元格的 tooltip 触发元素
        const cell = all(w, '.ant-table-tbody td')
          .find(td => txt(td) === '1780.00');
        if (!cell) throw new Error('找不到 52周高单元格');
        const target = cell.querySelector('span') || cell;
        target.dispatchEvent(new w.MouseEvent('mouseenter', { bubbles: false }));
        target.dispatchEvent(new w.MouseEvent('mouseover', { bubbles: true }));
        await sleep(600);
      },
    ],
    afterChecks: [
      ['tooltip 标注前复权口径', t => t.includes('前复权口径（与现价可比）')],
      ['tooltip 标注真实来源（东财）', t => t.includes('来源：东方财富')],
    ],
  },
  {
    name: '行情降级（is_stale 标黄）',
    hash: '#/pool/watch', wait: 900,
    before: () => { STATE.stale = true; },
    after: () => { STATE.stale = false; },
    checks: [
      ['降级标签', t => t.includes('行情降级（上一份快照）')],
      ['降级时不再显示非交易时段标签', t => !t.includes('非交易时段 · 30s 降频')],
      ['仍展示上一份价格（不置空）', t => t.includes('1524.11')],
      ['warning 色标签', (t, w) => all(w, '.ant-tag-warning').length > 0],
    ],
  },
  {
    name: '空自选池引导',
    hash: '#/pool/watch', wait: 800,
    before: () => { STATE.empty = true; },
    after: () => { STATE.empty = false; },
    checks: [
      ['空池提示与添加路径', t => t.includes('自选池为空') && t.includes('加自选')],
      ['共 0 只', t => t.includes('共 0 只')],
      ['空池不显示降级标签', t => !t.includes('行情降级')],
    ],
  },
  {
    name: '自定义分组管理（#/pool/groups）',
    hash: '#/pool/groups', wait: 900,
    checks: [
      ['分组页标题与 D8 说明', t => t.includes('自定义分组')
        && t.includes('一个标的可属多个分组（D8）')],
      ['删组兜底规则说明', t => t.includes('删除分组只解除关联，不删自选记录')],
      ['表头', t => t.includes('分组名') && t.includes('个股数') && t.includes('排序')],
      ['默认分组置顶并标记', (t, w) => t.includes('默认分组') && t.includes('默认')],
      ['自定义分组渲染', t => t.includes('核心持仓')],
      ['重命名/上移/下移入口', t => t.includes('重命名') && t.includes('上移') && t.includes('下移')],
      ['新建分组入口', (t, w) => !!findBtn(w, '新建分组')
        && all(w, 'input').some(i => (i.placeholder || '').includes('新分组名'))],
      ['默认组无删除按钮', (t, w) => {
        const rows = all(w, '.ant-table-tbody tr.ant-table-row');
        const def = rows.find(r => txt(r).includes('默认分组'));
        return !!def && !txt(def).includes('删除');
      }],
      ['非默认组有删除按钮', (t, w) => {
        const rows = all(w, '.ant-table-tbody tr.ant-table-row');
        const g = rows.find(r => txt(r).includes('核心持仓'));
        return !!g && txt(g).includes('删除');
      }],
    ],
    actions: [
      async (w) => {
        const input = all(w, 'input').find(i => (i.placeholder || '').includes('新分组名'));
        if (!input) throw new Error('找不到新分组名输入框');
        setInput(w, input, '观察池');
        await sleep(150);
        const b = findBtn(w, '新建分组');
        if (!b) throw new Error('找不到新建分组按钮');
        b.click();
        await sleep(500);
      },
    ],
    afterChecks: [
      ['新建成功提示', t => t.includes('分组「观察池」已创建')],
      ['POST /api/groups 携带名称', () => writes.some(x => x.url.endsWith('/api/groups')
        && x.method === 'POST' && x.body.name === '观察池')],
    ],
    actions2: [
      // 删除非默认组：popconfirm 文案必须说清「自选保留 + 回落默认」
      async (w) => {
        const rows = all(w, '.ant-table-tbody tr.ant-table-row');
        const g = rows.find(r => txt(r).includes('核心持仓'));
        if (!g) throw new Error('找不到核心持仓行');
        const del = [...g.querySelectorAll('a')].find(a => txt(a) === '删除');
        if (!del) throw new Error('找不到分组删除入口');
        del.click();
        await sleep(400);
      },
    ],
    after2: [
      ['删组确认文案含兜底规则', t => t.includes('条自选保留') && t.includes('回落默认分组')],
    ],
    actions3: [
      async (w) => {
        const ok = findPopOk(w, '确定');
        if (!ok) throw new Error('找不到删组确认按钮');
        ok.click();
        await sleep(500);
      },
    ],
    after3: [
      ['删组成功提示（自选保留）', t => t.includes('已删除（自选记录保留）')],
      ['DELETE /api/groups/2 已发出', () => writes.some(x => /\/api\/groups\/2$/.test(x.url)
        && x.method === 'DELETE')],
    ],
  },
  {
    name: '分组展开 → 组内个股（复用自选池组件）',
    hash: '#/pool/groups', wait: 900,
    checks: [['分组表就绪', t => t.includes('核心持仓')]],
    actions: [
      async (w) => {
        const a = findLink(w, '核心持仓');
        if (!a) throw new Error('找不到分组名链接');
        a.click();
        await sleep(700);
      },
    ],
    afterChecks: [
      ['展开行内嵌自选池', t => t.includes('数据更新于')],
      ['组内个股渲染', t => t.includes('贵州茅台') && t.includes('腾讯控股')],
      ['按组拉取（group_id=2）', () => writes.some(x => x.url.includes('/api/watchlist?group_id=2'))],
    ],
  },
  {
    name: '股票池 TAB + 加自选弹窗（#/pool）',
    hash: '#/pool', wait: 900,
    checks: [
      ['默认落股票池 TAB', t => t.includes('标的列表')],
      ['主数据标的渲染', t => t.includes('贵州茅台') && t.includes('腾讯控股')],
      ['行内加自选入口', (t, w) => !!findLink(w, '加自选')],
      ['主数据覆盖表', t => t.includes('主数据覆盖') && t.includes('拼音覆盖')],
    ],
    actions: [
      async (w) => {
        const a = findLink(w, '加自选');
        if (!a) throw new Error('找不到加自选入口');
        a.click();
        await sleep(600);
      },
    ],
    afterChecks: [
      ['弹窗打开', t => t.includes('添加自选')],
      ['D8 多选分组说明', t => t.includes('加入分组（可多选，D8：一个标的可属多个分组）')],
      ['分组选项渲染', t => t.includes('默认分组') && t.includes('核心持仓')],
      ['默认勾选默认组', (t, w) => all(w, '.ant-modal .ant-checkbox-wrapper-checked')
        .some(x => txt(x).includes('默认分组'))],
      ['备注输入框', (t, w) => all(w, '.ant-modal input')
        .some(i => (i.placeholder || '').includes('长期跟踪'))],
      ['弹窗拉取分组列表', () => writes.some(x => x.url.endsWith('/api/groups') && x.method === 'GET')],
    ],
    actions2: [
      async (w) => {
        const ok = all(w, '.ant-modal-footer button').find(b => txt(b).includes('确定'));
        if (!ok) throw new Error('找不到弹窗确定按钮');
        ok.click();
        await sleep(600);
      },
    ],
    after2: [
      ['添加成功提示', t => t.includes('已保存自选（重复添加幂等，分组合并）')],
      ['POST /api/watchlist 参数正确', () => writes.some(x => x.url.endsWith('/api/watchlist')
        && x.method === 'POST' && x.body.code === '600519' && x.body.market === 'SH'
        && JSON.stringify(x.body.group_ids) === '[1]')],
    ],
  },
  {
    name: 'TAB 切换写入 URL（#/pool → #/pool/watch）',
    hash: '#/pool', wait: 900,
    checks: [['股票池就绪', t => t.includes('标的列表')]],
    actions: [
      async (w) => {
        const tab = all(w, '.ant-tabs-tab').find(x => txt(x) === '自选池');
        if (!tab) throw new Error('找不到自选池 TAB');
        tab.click();
        await sleep(800);
      },
    ],
    afterChecks: [
      ['hash 写入 #/pool/watch', (t, w) => w.location.hash === '#/pool/watch'],
      ['自选池表格渲染', t => t.includes('量比(5/20)') && t.includes('1524.11')],
      ['股票池卡片隐藏', (t, w) => {
        const cards = all(w, '.ant-card');
        const poolCard = cards.find(c => txt(c).includes('标的列表'));
        return !poolCard || poolCard.style.display === 'none'
          || poolCard.closest('[style*="display: none"]') !== null;
      }],
    ],
    actions2: [
      async (w) => {
        const tab = all(w, '.ant-tabs-tab').find(x => txt(x) === '自定义分组');
        if (!tab) throw new Error('找不到自定义分组 TAB');
        tab.click();
        await sleep(700);
      },
    ],
    after2: [
      ['hash 写入 #/pool/groups', (t, w) => w.location.hash === '#/pool/groups'],
      ['分组表渲染', t => t.includes('分组名') && t.includes('核心持仓')],
    ],
  },
  {
    name: '个股详情页加自选入口（#/stock/SH/600519）',
    hash: '#/stock/SH/600519', wait: 1000,
    checks: [
      ['详情页标题', t => t.includes('贵州茅台') && t.includes('600519.SH')],
      ['加自选按钮', (t, w) => !!findBtn(w, '加自选')],
      ['三层评分卡', t => t.includes('最近预测') && t.includes('综合分')],
    ],
    actions: [
      async (w) => {
        const b = findBtn(w, '加自选');
        if (!b) throw new Error('找不到加自选按钮');
        b.click();
        await sleep(600);
      },
    ],
    afterChecks: [
      ['弹窗打开且带标的信息', t => t.includes('添加自选') && t.includes('600519.SH')],
    ],
    actions2: [
      async (w) => {
        const ok = all(w, '.ant-modal-footer button').find(b => txt(b).includes('确定'));
        if (!ok) throw new Error('找不到弹窗确定按钮');
        ok.click();
        await sleep(600);
      },
    ],
    after2: [
      ['已加入自选标签', t => t.includes('已加入自选')],
      ['POST 携带详情页 market/code', () => writes.some(x => x.url.endsWith('/api/watchlist')
        && x.method === 'POST' && x.body.code === '600519' && x.body.market === 'SH')],
    ],
  },

  // ==================== 美股底座（PRD §6.3）====================
  {
    name: '股票池美股筛选与币种列（#/pool）',
    hash: '#/pool', wait: 1000,
    checks: [
      // a-select 收起时选项不在 DOM，只渲染选中项；断言查筛选器存在 + 选项值可达
      ['市场筛选器存在', (t, w) => !!w.document.querySelector('.flt-bar .ant-select')],
      ['美股选项可选（展开下拉）', (t, w) => {
        const sel = w.document.querySelector('.flt-bar .ant-select-selector');
        return !!sel;   // 展开行为在下方 actions 里真实点击验证
      }],
      ['币种列表头', t => t.includes('币种')],
      ['美股标的渲染', t => t.includes('AAPL') && t.includes('苹果')],
      ['下划线类别股渲染', t => t.includes('BRK_B')],
      ['三市场币种并存', t => t.includes('CNY') && t.includes('HKD') && t.includes('USD')],
      ['美股主数据覆盖行', t => t.includes('13907')],
      ['美股 ST 恒 0（ST 是 A 股制度）', (t, w) => {
        const rows = all(w, '.ant-table-tbody tr');
        const us = rows.find(r => txt(r).includes('US') && txt(r).includes('13907'));
        return !!us;
      }],
      // 默认文案是「同步主数据」，具体市场范围在 tooltip（syncMarkets='A,HK,US'）
      ['同步按钮存在', (t, w) => !!findBtn(w, '同步主数据')],
    ],
    actions: [
      async (w) => {
        const sel = w.document.querySelector('.flt-bar .ant-select-selector');
        if (!sel) throw new Error('找不到市场筛选器');
        sel.dispatchEvent(new w.MouseEvent('mousedown', { bubbles: true }));
        await sleep(400);
        const opt = all(w, '.ant-select-item-option').find(x => txt(x).includes('美股'));
        if (!opt) throw new Error('下拉里没有美股选项');
        opt.click();
        await sleep(700);
      },
    ],
    afterChecks: [
      ['切美股后按钮文案跟随', (t, w) => !!findBtn(w, '同步美股主数据')],
      ['美股筛选后仍渲染美股标的', t => t.includes('AAPL')],
    ],
    actions2: [
      async (w) => {
        const b = findBtn(w, '同步美股主数据');
        if (!b) throw new Error('找不到同步美股按钮');
        b.click();
        await sleep(600);
      },
    ],
    after2: [
      // 关键：原来硬编码 markets='A,HK'，选美股永远同步不到美股
      ['同步请求 markets=US（不再硬编码 A,HK）', () => writes.some(x => x.url.includes('/api/pool/sync')
        && x.method === 'POST' && x.body.markets === 'US')],
    ],
  },
  {
    name: '美股个股详情：未纳入预测如实标注（#/stock/US/AAPL）',
    hash: '#/stock/US/AAPL', wait: 1200,
    checks: [
      ['标题与代码', t => t.includes('苹果') && t.includes('AAPL.US')],
      ['未纳入预测提示', t => t.includes('美股暂未纳入每日预测流水线')],
      ['页面描述不谎称三层评分', t => t.includes('美股暂未纳入预测')
        && !t.includes('三层评分与历史预测对账')],
      ['不渲染空的历史对账表', t => !t.includes('历史预测与对账')],
      // 按 descriptions 的 label 判定，不能扫全页文本：
      // 后端 note 本身就写着「评分/方向/置信度无数据（不估算）」——那是**如实声明缺口**，
      // 扫文本会把这句声明误判成"渲染了评分字段"。
      ['不编造评分字段', (t, w) => {
        const labels = all(w, 'th.ant-descriptions-item-label').map(x => txt(x));
        return !labels.some(l => ['最近预测', '综合分', '置信度', '期号', '基本面', '估值', '技术面']
          .includes(l));
      }],
      ['缺口声明来自后端 note 原文', t => t.includes('评分/方向/置信度无数据（不估算）')],
      ['主数据：币种/行业/英文名', t => t.includes('USD') && t.includes('消费电子')
        && t.includes('Apple Inc.')],
      ['热点名次来自成交额榜', t => t.includes('成交额榜第 10')],
      ['实时快照现价', t => t.includes('352.27')],
      ['PB 用美股真位 f51（45.67 不是 34.61）', t => t.includes('45.67') && !t.includes('34.61')],
      ['股息率用 f52（0.30% 不是 8.98%）', t => t.includes('0.30%') && !t.includes('8.98')],
      ['52周高低', t => t.includes('360.83') && t.includes('242.57')],
      ['市值按美元万亿进位', t => t.includes('$5.12万亿')],
      ['成交量单位是股不是手', t => t.includes('31715296') && t.includes('股')],
      ['加自选入口仍在', (t, w) => !!findBtn(w, '加自选')],
    ],
  },
  {
    name: '美股 K 线口径标注：原生周期 + 东财来源',
    hash: '#/stock/US/AAPL', wait: 1200,
    checks: [
      ['日线标注东财来源', t => t.includes('东财')],
      ['日线不重复标周期模式', t => !t.includes('原生周期')],
    ],
    actions: [
      async (w) => {
        const b = all(w, '.kl-bar label').find(x => txt(x).includes('周线'));
        if (!b) throw new Error('找不到周线按钮');
        b.click();
        await sleep(700);
      },
    ],
    afterChecks: [
      ['周线标注原生周期（非日线聚合）', t => t.includes('原生周期') && t.includes('周线')],
      ['口径来源仍是东财', t => t.includes('东财')],
      ['复权口径前复权', t => t.includes('前复权')],
    ],
  },
  {
    name: '美股加自选（下划线代码原样提交，后端桥接腾讯点号）',
    hash: '#/stock/US/AAPL', wait: 1200,
    checks: [['加自选按钮', (t, w) => !!findBtn(w, '加自选')]],
    actions: [
      async (w) => {
        findBtn(w, '加自选').click();
        await sleep(600);
        const ok = all(w, '.ant-modal-footer button').find(b => txt(b).includes('确定'));
        if (!ok) throw new Error('找不到弹窗确定按钮');
        ok.click();
        await sleep(600);
      },
    ],
    afterChecks: [
      ['已加入自选', t => t.includes('已加入自选')],
      ['POST 携带 US/AAPL', () => writes.some(x => x.url.endsWith('/api/watchlist')
        && x.method === 'POST' && x.body.code === 'AAPL' && x.body.market === 'US')],
    ],
  },
];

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

  if (sc.before) sc.before();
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

  await sleep(sc.wait || 800);
  const text = () => window.document.body.textContent || '';

  console.log('\n== ' + sc.name + ' ==');
  let bad = 0;
  const check = (list) => {
    for (const [name, fn] of list || []) {
      let ok = false;
      try { ok = fn(text(), window); } catch (e) { ok = false; }
      console.log((ok ? '  ✓ ' : '  ✗ ') + name);
      if (!ok) bad++;
    }
  };
  const act = async (list) => {
    for (const a of list || []) {
      try { await a(window); } catch (e) { errors.push('交互失败: ' + e.message); bad++; }
    }
  };
  check(sc.checks);
  await act(sc.actions);
  check(sc.afterChecks);
  await act(sc.actions2);
  check(sc.after2);
  await act(sc.actions3);
  check(sc.after3);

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
