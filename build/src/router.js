/* hash 路由：把 #/xxx 解析成 { name, params }，并把 name 映射到页面组件。
 *
 * 单独成文件的原因：这是全站唯一一份「URL ↔ 页面」的对应关系，
 * 拆模块前它埋在 App.setup 里，新增页面要同时改 parseRoute、pageMap、
 * App.components、app.component() 四处，漏一处就是白屏。现在只有
 * 本文件的 pageMap 与 main.js 的全局注册两处，且都由 pages 导入驱动。
 */
import { Home } from './pages/home.js';
import { Pool } from './pages/pool.js';
import { RunsList } from './pages/reports.js';
import { ReportDetail } from './pages/report-detail.js';
import { StockDetail } from './pages/stock-detail.js';
import { BacktestHub } from './pages/backtest-hub.js';
import { BacktestDetail } from './pages/backtest-detail.js';
import { BacktestCompare } from './pages/backtest-compare.js';
import { Indicators } from './pages/indicators.js';
import { Settings } from './pages/settings.js';
import { Tasks } from './pages/tasks.js';
import { ValueAnalysis } from './pages/value-analysis.js';
import { Masters } from './pages/masters.js';

// PRD §4.2：无路径/空 hash 一律落首页 #/home；#/dashboard 作为 1.x 兼容别名
export function parseRoute() {
  // 先剥 query（§7 期号联动用 #/home?run_id=xxx），否则 ?run_id 会被当路径段
  const h = (window.location.hash || '#/home').slice(1).split('?')[0];
  const seg = h.split('/').filter(Boolean);
  let name = seg[0] || 'home';
  if (name === 'dashboard') name = 'home';
  // PRD §7：报告池迁到 #/reports；#/runs 作 1.x 兼容别名（旧书签不失效）
  if (name === 'runs') name = 'reports';
  // #/reports/<run_id> → 直接定位该期报告详情（首页预测栏联动入口）
  if (name === 'reports' && seg[1]) return { name: 'report', params: { id: seg[1] } };
  // #/bt/compare/1,2,3 → 对比视图；#/bt/<id> → 任务详情；#/bt → 任务列表
  if (name === 'bt') {
    if (seg[1] === 'compare') return { name: 'bt-compare', params: { id: seg[2] || '' } };
    if (seg[1]) return { name: 'bt-detail', params: { id: seg[1] } };
    name = 'backtest';
  }
  // PRD §4.2：指标管理挂 #/backtest/indicators（回测管理子页）
  if (name === 'backtest' && seg[1] === 'indicators') return { name: 'indicators', params: {} };
  // P1-2：对账页并入「回测管理」第二个页签；#/accuracy 作为 1.x 兼容别名
  // （旧书签不再落到一个侧栏没有入口的孤岛页）
  if (name === 'accuracy') return { name: 'backtest', params: { tab: 'accuracy' } };
  if (name === 'backtest') {
    return { name: 'backtest', params: { tab: seg[1] === 'accuracy' ? 'accuracy' : 'tasks' } };
  }
  // PRD §4.1：任务状态是「配置管理」第三块 → #/settings/tasks
  if (name === 'settings') {
    if (seg[1] === 'tasks') return { name: 'tasks', params: {} };
    // 规则与研判页签（docs/PRD-规则与研判Tab拆分.md）：#/settings 空段与 /rules 都落规则页签，
    // 未知子路径同样回落规则页签，避免 activeKey 无匹配导致页签全灰
    const tab = ['llm', 'system'].includes(seg[1]) ? seg[1] : 'rules';
    return { name: 'settings', params: { tab } };
  }
  return { name, params: { id: seg[1], market: seg[1], code: seg[2] } };
}

// 传组件对象（而非字符串），AppLayout 内 <component :is> 才能解析
export const pageMap = {
  home: Home, pool: Pool, reports: RunsList, report: ReportDetail,
  stock: StockDetail, backtest: BacktestHub, 'bt-detail': BacktestDetail,
  'bt-compare': BacktestCompare, accuracy: BacktestHub, indicators: Indicators,
  settings: Settings, tasks: Tasks, value: ValueAnalysis, masters: Masters,
};

export { Home };
