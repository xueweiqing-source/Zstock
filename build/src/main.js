/* Zstock 前端入口（esbuild 打包：vue + ant-design-vue + echarts + 页面逻辑）
 *
 * P2-1 之后本文件只剩三件事：引依赖、建应用、全局注册组件。
 * 具体页面在 pages/，共用组件在 components/，工具在 core/，路由在 router.js。
 * 拆分前的单文件备份见 build/_archive/main.js.p21.bak（不参与构建，仅供对照）。
 *
 * 为什么还要"全局注册"一遍：模板里存在 <component :is="'LoginPage'"> 这类
 * 按字符串找组件的写法；全局注册让任意层级的按名解析都成立，
 * 不依赖各页面的 components 选项是否齐全。
 */
import { createApp } from 'vue';
import Antd from 'ant-design-vue';
import 'ant-design-vue/dist/reset.css';

import { App } from './app.js';
import { LoginPage } from './layout/login-page.js';
import { AppLayout } from './layout/app-layout.js';
import { KlinePanel } from './components/kline-panel.js';
import { AddWatchModal } from './components/add-watch-modal.js';
import { Home } from './pages/home.js';
import { Pool } from './pages/pool.js';
import { RunsList } from './pages/reports.js';
import { ReportDetail } from './pages/report-detail.js';
import { StockDetail } from './pages/stock-detail.js';
import { Watchlist } from './pages/watchlist.js';
import { Groups } from './pages/groups.js';
import { BacktestHub } from './pages/backtest-hub.js';
import { Backtest } from './pages/backtest-accuracy.js';
import { BacktestTasks } from './pages/backtest-tasks.js';
import { BacktestDetail } from './pages/backtest-detail.js';
import { BacktestCompare } from './pages/backtest-compare.js';
import { Indicators } from './pages/indicators.js';
import { Settings } from './pages/settings.js';
import { SettingsRules } from './pages/settings-rules.js';
import { SettingsLlm } from './pages/settings-llm.js';
import { SettingsSystem } from './pages/settings-system.js';
import { Tasks } from './pages/tasks.js';
import { ValueAnalysis } from './pages/value-analysis.js';
import { Masters } from './pages/masters.js';

const app = createApp(App);
app.use(Antd);

// 全局注册页面组件，确保 <component :is="字符串"> 在任意层级可解析
for (const [name, comp] of Object.entries({
  LoginPage, AppLayout, Home, KlinePanel, RunsList, ReportDetail, StockDetail,
  Pool, Watchlist, Groups, AddWatchModal, BacktestHub, Backtest, BacktestTasks,
  BacktestDetail, BacktestCompare, Indicators, Settings, SettingsRules, SettingsLlm,
  SettingsSystem, Tasks, ValueAnalysis, Masters,
})) {
  app.component(name, comp);
}

app.mount('#app');
