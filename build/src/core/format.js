/* 数值 / 金额 / 涨跌方向的统一格式化（口径只此一处） */
/* 由 build/src/main.js 拆分而来（P2-1），外层缩进保留原样 */

  // ---------- 工具 ----------
  const fmt = (v, digits = 2) => (v === null || v === undefined || v === '') ? '—'
    : (typeof v === 'number' ? v.toFixed(digits) : v);
  const fmtPct = (v) => v === null || v === undefined ? '—' : (v >= 0 ? '+' : '') + Number(v).toFixed(2) + '%';
  // 币种符号（美股 USD / 港股 HKD 与 A 股 CNY 的价格不可直接横比）
  const curSymbol = (c) => ({ CNY: '¥', HKD: 'HK$', USD: '$' }[c] || '');
  // 金额自适应：后端 mcap_*_yi 单位是「亿本币」、amount_wan 是「万本币」。
  // 万亿量级若仍按「亿」显示会严重误读（腾讯控股 31762 亿港元 写成 3.18 亿），
  // 故 ≥1e4 亿进位「万亿」、≥1e4 万进位「亿」，并把实际单位一起返回。
  const fmtMoney = (v, base, cur) => {
    if (v === null || v === undefined || v === '') return '—';
    const n = Number(v);
    if (!isFinite(n)) return '—';
    const sym = curSymbol(cur);
    const step = base === 'yi' ? ['亿', '万亿'] : ['万', '亿'];
    let x = n, u = step[0];
    if (Math.abs(x) >= 1e4) { x = x / 1e4; u = step[1]; }
    return sym + x.toFixed(2) + u;
  };
  const dirColor = (d) => d === '看涨' ? '#cf1322' : d === '看跌' ? '#389e0d' : 'rgba(0,0,0,.65)';
  const confTag = (c) => c === '高' ? 'blue' : c === '中' ? 'orange' : 'default';
  const dirTag = (d) => d === '看涨' ? 'red' : d === '看跌' ? 'green' : 'default';

export { fmt, fmtPct, curSymbol, fmtMoney, dirColor, confTag, dirTag };
