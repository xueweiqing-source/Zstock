/* 回测状态、策略名与百分比着色（任务/详情/对比/任务页共用） */
/* 由 build/src/main.js 拆分而来（P2-1），外层缩进保留原样 */

  const BT_STATUS = {
    pending:   { label: '排队中', color: 'default' },
    running:   { label: '执行中', color: 'processing' },
    succeeded: { label: '成功',   color: 'success' },
    failed:    { label: '失败',   color: 'error' },
  };
  const BT_STRATEGY = { ma: '双均线', rsi: 'RSI 均值回归', pred: '预测跟随' };
  const btPctCls = (v) => (v == null ? '' : v > 0 ? 'c-up' : v < 0 ? 'c-down' : '');
  const btPctStr = (v) => (v == null ? '—' : (v > 0 ? '+' : '') + Number(v).toFixed(2) + '%');

export { BT_STATUS, BT_STRATEGY, btPctCls, btPctStr };
