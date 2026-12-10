/* Zstock 前端入口（esbuild 打包：vue + ant-design-vue + echarts + 页面逻辑） */
import { createApp, ref, reactive, computed, onMounted, watch, h, onBeforeUnmount, nextTick } from 'vue';
import * as Vue from 'vue';
import Antd from 'ant-design-vue';
import zhCN from 'ant-design-vue/es/locale/zh_CN';
import 'ant-design-vue/dist/reset.css';
import * as echarts from 'echarts/core';
import { CandlestickChart, BarChart, LineChart } from 'echarts/charts';
import { GridComponent, TooltipComponent, DataZoomComponent, VisualMapComponent, MarkLineComponent, LegendComponent } from 'echarts/components';
import { CanvasRenderer } from 'echarts/renderers';
echarts.use([CandlestickChart, BarChart, LineChart, GridComponent, TooltipComponent, DataZoomComponent, VisualMapComponent, MarkLineComponent, LegendComponent, CanvasRenderer]);

// API 基址：跟随页面挂载点（子路径部署如 /forecast/ 时自动适配）
const API_BASE = new URL('./api/', document.baseURI).href;
const apiUrl = (p) => API_BASE + p.replace(/^\//, '');

// ---------- API 客户端 ----------
  const api = {
    async req(url, opts = {}) {
      const csrf = sessionStorage.getItem('csrf') || '';
      const res = await fetch(url, {
        credentials: 'same-origin',
        headers: {
          'Content-Type': 'application/json',
          'X-CSRF-Token': csrf,
          ...(opts.headers || {}),
        },
        ...opts,
      });
      if (res.status === 401) {
        // 解析服务端具体错误（如"账号或密码错误"），而非一律显示"未登录"
        let msg = '请先登录';
        try { msg = (await res.json()).message || msg; } catch (e) {}
        // 登录接口自身的 401 不跳转（已在登录页），其余 401 跳回登录
        if (!url.includes('/login')) {
          window.location.hash = '#/login';
        }
        throw new Error(msg);
      }
      if (!res.ok) {
        let msg = '请求失败';
        try { msg = (await res.json()).message || msg; } catch (e) {}
        throw new Error(msg);
      }
      return res.json();
    },
    get(url) { return this.req(url); },
    post(url, body) { return this.req(url, { method: 'POST', body: JSON.stringify(body || {}) }); },
    patch(url, body) { return this.req(url, { method: 'PATCH', body: JSON.stringify(body || {}) }); },
    del(url) { return this.req(url, { method: 'DELETE' }); },
  };

  // ---------- 工具 ----------
  const fmt = (v, digits = 2) => (v === null || v === undefined || v === '') ? '—'
    : (typeof v === 'number' ? v.toFixed(digits) : v);
  const fmtPct = (v) => v === null || v === undefined ? '—' : (v >= 0 ? '+' : '') + Number(v).toFixed(2) + '%';
  const dirColor = (d) => d === '看涨' ? '#cf1322' : d === '看跌' ? '#389e0d' : 'rgba(0,0,0,.65)';
  const confTag = (c) => c === '高' ? 'blue' : c === '中' ? 'orange' : 'default';
  const dirTag = (d) => d === '看涨' ? 'red' : d === '看跌' ? 'green' : 'default';

  // ---------- 登录页 ----------
  const LoginPage = {
    template: `
      <div class="login-wrap">
        <div class="login-card">
          <div class="login-title">Zstock 预测分析平台</div>
          <div class="login-sub">热点股票池 · 三层分析 · 回测对账</div>
          <a-alert v-if="error" type="error" :message="error" show-icon style="margin-bottom:16px" />
          <a-form layout="vertical" @submit.prevent="doLogin">
            <a-form-item label="账号">
              <a-input v-model:value="username" placeholder="请输入账号" size="large" autofocus />
            </a-form-item>
            <a-form-item label="密码">
              <a-input-password v-model:value="password" placeholder="请输入密码" size="large" @pressEnter="doLogin" />
            </a-form-item>
            <a-button type="primary" block size="large" :loading="loading" html-type="submit">登 录</a-button>
          </a-form>
          <div class="login-foot">仅供内部参考，不构成投资建议 · 市场有风险</div>
        </div>
      </div>`,
    setup() {
      const username = ref(''); const password = ref('');
      const loading = ref(false); const error = ref('');
      const doLogin = async () => {
        loading.value = true; error.value = '';
        try {
          const r = await api.post(apiUrl('login'), { username: username.value, password: password.value });
          sessionStorage.setItem('csrf', r.csrf_token);
          // 首启播种的口令（must_change_password）→ 进站后强制弹改密
          if (r.must_change_password) sessionStorage.setItem('mustchg', '1');
          window.location.hash = '#/dashboard';
        } catch (e) { error.value = e.message; }
        finally { loading.value = false; }
      };
      return { username, password, loading, error, doLogin };
    },
  };

  // ---------- 布局 ----------
  const menuItems = [
    { key: '#/home', label: '首页' },
    { key: '#/pool', label: '股票池' },
    { key: '#/reports', label: '报告中心' },
    { key: '#/backtest', label: '回测与准确率' },
    { key: '#/settings', label: '规则与研判' },
  ];
  // 详情类路由 → 所属菜单（面包屑与侧栏高亮用）
  const menuAlias = { pool: 'pool', bt: 'backtest', 'bt-detail': 'backtest',
                      'bt-compare': 'backtest', accuracy: 'backtest',
                      indicators: 'backtest', report: 'reports', stock: 'home',
                      tasks: 'settings' };

  const AppLayout = {
    template: `
      <a-layout class="layout">
        <a-layout-sider class="sider" :width="208" theme="dark" v-model:collapsed="collapsed">
          <div class="logo"><span class="mark">Z</span><span v-if="!collapsed">Zstock</span></div>
          <a-menu theme="dark" mode="inline" :selectedKeys="selectedKeys" @click="onMenu">
            <a-menu-item v-for="m in menu" :key="m.key">{{ m.label }}</a-menu-item>
          </a-menu>
        </a-layout-sider>
        <a-layout>
          <a-layout-header class="header">
            <a-breadcrumb>
              <a-breadcrumb-item>Zstock</a-breadcrumb-item>
              <a-breadcrumb-item>{{ pageTitle }}</a-breadcrumb-item>
            </a-breadcrumb>
            <a-dropdown>
              <span style="cursor:pointer">{{ user }} <span style="color:rgba(0,0,0,.35)">▾</span></span>
              <template #overlay>
                <a-menu @click="onUserMenu">
                  <a-menu-item key="password">修改密码</a-menu-item>
                  <a-menu-item key="logout">退出登录</a-menu-item>
                </a-menu>
              </template>
            </a-dropdown>
          </a-layout-header>
          <a-layout-content class="content">
            <component :is="page" :params="pageParams"></component>
          </a-layout-content>
        </a-layout>

        <!-- 改密：口令落库后改密码不必再改 .env + 重启容器 -->
        <a-modal v-model:open="pwdOpen" title="修改登录密码" ok-text="提交" cancel-text="取消"
                 :confirm-loading="pwdLoading" @ok="doChangePwd" @cancel="resetPwdForm">
          <a-alert v-if="pwdError" type="error" :message="pwdError" show-icon style="margin-bottom:12px" />
          <a-alert v-if="pwdForced" type="warning" show-icon style="margin-bottom:12px"
                   message="当前仍是首次部署时由环境变量播种的口令，请改成一个只有你知道的密码" />
          <a-form layout="vertical">
            <a-form-item label="原密码">
              <a-input-password v-model:value="pwdForm.old" placeholder="请输入原密码" />
            </a-form-item>
            <a-form-item label="新密码">
              <a-input-password v-model:value="pwdForm.new1" placeholder="至少 8 位，别用常见弱口令" />
            </a-form-item>
            <a-form-item label="确认新密码">
              <a-input-password v-model:value="pwdForm.new2" placeholder="再输入一次" @pressEnter="doChangePwd" />
            </a-form-item>
          </a-form>
        </a-modal>
      </a-layout>`,
    props: ['page', 'pageParams', 'routeName'],
    setup(props) {
      const collapsed = ref(false);
      const user = ref(sessionStorage.getItem('user') || 'admin');
      const menu = menuItems;
      // 用响应式 prop routeName，而非 window.location.hash（非响应式，路由变了不重算）
      const selectedKeys = computed(() => {
        const name = menuAlias[props.routeName] || props.routeName || 'home';
        return [menuItems.find(m => m.key === '#/' + name)?.key || '#/home'];
      });
      const pageTitle = computed(() => {
        const item = menuItems.find(m => selectedKeys.value[0] === m.key);
        return item ? item.label : '详情';
      });
      const onMenu = ({ key }) => { window.location.hash = key; };

      // ---- 改密 ----
      const pwdOpen = ref(false);
      const pwdLoading = ref(false);
      const pwdError = ref('');
      // 首启播种的口令：登录后强制弹一次改密（不然它会一直是个环境变量里的弱口令）
      const pwdForced = ref(sessionStorage.getItem('mustchg') === '1');
      const pwdForm = reactive({ old: '', new1: '', new2: '' });
      const resetPwdForm = () => {
        pwdForm.old = ''; pwdForm.new1 = ''; pwdForm.new2 = ''; pwdError.value = '';
      };
      const doChangePwd = async () => {
        pwdError.value = '';
        if (!pwdForm.old) { pwdError.value = '请输入原密码'; return; }
        if (!pwdForm.new1 || pwdForm.new1.length < 8) { pwdError.value = '新密码至少 8 位'; return; }
        if (pwdForm.new1 !== pwdForm.new2) { pwdError.value = '两次输入的新密码不一致'; return; }
        pwdLoading.value = true;
        try {
          await api.post(apiUrl('account/password'),
            { old_password: pwdForm.old, new_password: pwdForm.new1 });
          pwdForced.value = false;
          sessionStorage.removeItem('mustchg');
          pwdOpen.value = false;
          resetPwdForm();
          window.alert('密码已更新，下次请用新密码登录');
        } catch (e) { pwdError.value = e.message; }
        finally { pwdLoading.value = false; }
      };

      onMounted(() => { if (pwdForced.value) pwdOpen.value = true; });

      const onUserMenu = async ({ key }) => {
        if (key === 'logout') {
          await api.post(apiUrl('logout')); sessionStorage.clear();
          window.location.hash = '#/login';
        } else if (key === 'password') {
          resetPwdForm();
          pwdOpen.value = true;
        }
      };
      return { collapsed, user, menu, selectedKeys, pageTitle, onMenu, onUserMenu,
               pwdOpen, pwdLoading, pwdError, pwdForm, pwdForced, doChangePwd, resetPwdForm };
    },
  };

  // ---------- K 线面板（同花顺风格，抽屉与个股页共用）----------
  // 主图（蜡烛 + MA5/10/20）+ 成交量 + 指标副图（MACD | KDJ | RSI 可切换）
  // 周期日/周/月由后端聚合（services/klines.py），复权口径由后端标注
  const KlinePanel = {
    props: {
      market: { type: String, default: '' },
      code: { type: String, default: '' },
      height: { type: Number, default: 460 },
    },
    template: `
      <div>
        <div class="kl-bar">
          <a-radio-group v-model:value="period" size="small" button-style="solid">
            <a-radio-button value="day">日线</a-radio-button>
            <a-radio-button value="week">周线</a-radio-button>
            <a-radio-button value="month">月线</a-radio-button>
          </a-radio-group>
          <a-radio-group v-model:value="indicator" size="small" button-style="solid" style="margin-left:8px">
            <a-radio-button value="MACD">MACD</a-radio-button>
            <a-radio-button value="KDJ">KDJ</a-radio-button>
            <a-radio-button value="RSI">RSI</a-radio-button>
          </a-radio-group>
          <a-radio-group v-model:value="days" size="small" button-style="solid" style="margin-left:8px">
            <a-radio-button :value="60">60</a-radio-button>
            <a-radio-button :value="120">120</a-radio-button>
            <a-radio-button :value="250">250</a-radio-button>
          </a-radio-group>
          <span class="kl-meta">
            {{ periodLabel }} · {{ fqLabel || '—' }} · {{ rows.length }} 根
          </span>
        </div>
        <a-spin :spinning="loading">
          <div ref="el" :style="{width: '100%', height: height + 'px'}"></div>
          <div v-if="!loading && !rows.length" class="kl-empty">
            K 线数据暂不可用（可先执行 deploy/backfill_klines.py 回补）
          </div>
        </a-spin>
      </div>`,
    setup(props) {
      const el = ref(null);
      const rows = ref([]);
      const loading = ref(false);
      const period = ref('day');
      const indicator = ref('MACD');
      const days = ref(120);
      const fqLabel = ref('');
      const periodLabel = ref('日线');
      let chart = null;

      const UP = '#ef232a';      // 涨红
      const DOWN = '#14b143';    // 跌绿

      function ma(n, closes) {
        const out = [];
        for (let i = 0; i < closes.length; i++) {
          if (i < n - 1) { out.push(null); continue; }
          let s = 0;
          for (let j = i - n + 1; j <= i; j++) s += closes[j];
          out.push(+(s / n).toFixed(2));
        }
        return out;
      }

      function indicatorSeries(dates, ind) {
        const has = rows.value.length && 'rsi14' in rows.value[0];
        if (!has) return [];
        const g = { xAxisIndex: 2, yAxisIndex: 2, showSymbol: false };
        if (ind === 'KDJ') {
          return [
            { name: 'K', type: 'line', data: rows.value.map(r => r.kdj_k), lineStyle: { width: 1, color: '#1677ff' }, ...g },
            { name: 'D', type: 'line', data: rows.value.map(r => r.kdj_d), lineStyle: { width: 1, color: '#faad14' }, ...g },
            { name: 'J', type: 'line', data: rows.value.map(r => r.kdj_j), lineStyle: { width: 1, color: '#722ed1' }, ...g },
          ];
        }
        if (ind === 'RSI') {
          return [{
            name: 'RSI14', type: 'line', data: rows.value.map(r => r.rsi14), ...g,
            lineStyle: { width: 1.4, color: '#fa8c16' },
            markLine: {
              silent: true, symbol: 'none', label: { show: false },
              lineStyle: { type: 'dashed', color: '#bfbfbf' },
              data: [{ yAxis: 70 }, { yAxis: 30 }],
            },
          }];
        }
        return [
          {
            name: 'MACD', type: 'bar', data: rows.value.map(r => r.macd_hist), ...g,
            itemStyle: { color: (p) => ((p.data == null ? 0 : p.data) >= 0 ? UP : DOWN) },
          },
          { name: 'DIF', type: 'line', data: rows.value.map(r => r.macd_dif), lineStyle: { width: 1, color: '#1677ff' }, ...g },
          { name: 'DEA', type: 'line', data: rows.value.map(r => r.macd_dea), lineStyle: { width: 1, color: '#faad14' }, ...g },
        ];
      }

      function render() {
        if (!el.value) return;
        if (!rows.value.length) {
          if (chart) { chart.dispose(); chart = null; }
          return;
        }
        if (!chart) chart = echarts.init(el.value);

        const dates = rows.value.map(r => r.date);
        const closes = rows.value.map(r => r.close);
        const ohlc = rows.value.map(r => [r.open, r.close, r.low, r.high]);
        const vols = rows.value.map(r => r.volume || 0);
        const volColors = rows.value.map(r => (r.close >= r.open ? UP : DOWN));
        const ind = indicator.value;

        const series = [
          {
            name: 'K线', type: 'candlestick', data: ohlc, xAxisIndex: 0, yAxisIndex: 0,
            itemStyle: { color: UP, color0: DOWN, borderColor: UP, borderColor0: DOWN },
          },
          { name: 'MA5', type: 'line', data: ma(5, closes), xAxisIndex: 0, yAxisIndex: 0, showSymbol: false, smooth: true, lineStyle: { width: 1, color: '#1677ff' } },
          { name: 'MA10', type: 'line', data: ma(10, closes), xAxisIndex: 0, yAxisIndex: 0, showSymbol: false, smooth: true, lineStyle: { width: 1, color: '#faad14' } },
          { name: 'MA20', type: 'line', data: ma(20, closes), xAxisIndex: 0, yAxisIndex: 0, showSymbol: false, smooth: true, lineStyle: { width: 1, color: '#722ed1' } },
          {
            name: '成交量', type: 'bar', data: vols, xAxisIndex: 1, yAxisIndex: 1,
            itemStyle: { color: (p) => volColors[p.dataIndex] },
          },
        ].concat(indicatorSeries(dates, ind));

        const axisCommon = { type: 'category', data: dates, axisTick: { show: false }, axisLine: { lineStyle: { color: '#e0e0e0' } }, splitLine: { show: false } };
        chart.setOption({
          animation: false,
          legend: { top: 0, right: 0, itemWidth: 12, itemHeight: 8, textStyle: { fontSize: 11 } },
          tooltip: {
            trigger: 'axis',
            axisPointer: { type: 'cross' },
            backgroundColor: 'rgba(255,255,255,.97)',
            borderColor: '#e8e8e8',
            textStyle: { color: 'rgba(0,0,0,.85)', fontSize: 12 },
            formatter: (ps) => {
              const k = ps.find(p => p.seriesName === 'K线');
              if (!k) return '';
              const d = k.data;
              const pick = (n) => ps.find(p => p.seriesName === n)?.data;
              const cls = (v, base) => (v >= base ? UP : DOWN);
              let html = '<b>' + k.axisValue + '</b><br/>'
                + '开 <span style="color:' + cls(d[1], d[0]) + '">' + d[0] + '</span>　'
                + '收 <span style="color:' + cls(d[1], d[0]) + '">' + d[1] + '</span><br/>'
                + '低 ' + d[2] + '　高 ' + d[3] + '<br/>'
                + '量 ' + (pick('成交量') ?? '—');
              if (ind === 'KDJ') {
                html += '<br/>K ' + (pick('K') ?? '—') + '　D ' + (pick('D') ?? '—') + '　J ' + (pick('J') ?? '—');
              } else if (ind === 'RSI') {
                html += '<br/>RSI ' + (pick('RSI14') ?? '—');
              } else {
                html += '<br/>DIF ' + (pick('DIF') ?? '—') + '　DEA ' + (pick('DEA') ?? '—');
              }
              return html;
            },
          },
          axisPointer: { link: [{ xAxisIndex: 'all' }] },
          grid: [
            { left: 58, right: 18, top: 26, height: '48%' },
            { left: 58, right: 18, top: '60%', height: '11%' },
            { left: 58, right: 18, top: '75%', height: '15%' },
          ],
          xAxis: [
            Object.assign({}, axisCommon, { gridIndex: 0, axisLabel: { show: false } }),
            Object.assign({}, axisCommon, { gridIndex: 1, axisLabel: { show: false } }),
            Object.assign({}, axisCommon, { gridIndex: 2, axisLabel: { color: 'rgba(0,0,0,.45)', fontSize: 11 } }),
          ],
          yAxis: [
            { scale: true, gridIndex: 0, splitLine: { lineStyle: { color: '#f5f5f5' } }, axisLabel: { color: 'rgba(0,0,0,.45)', fontSize: 11 } },
            {
              scale: true, gridIndex: 1, splitNumber: 2, splitLine: { show: false },
              axisLabel: {
                color: 'rgba(0,0,0,.35)', fontSize: 10,
                formatter: (v) => (v >= 1e8 ? (v / 1e8).toFixed(1) + '亿' : v >= 1e4 ? (v / 1e4).toFixed(0) + '万' : v),
              },
            },
            { scale: true, gridIndex: 2, splitNumber: 2, splitLine: { show: false }, axisLabel: { color: 'rgba(0,0,0,.35)', fontSize: 10 } },
          ],
          dataZoom: [
            { type: 'inside', xAxisIndex: [0, 1, 2], start: 55, end: 100 },
            { type: 'slider', xAxisIndex: [0, 1, 2], bottom: 2, height: 15, borderColor: '#e0e0e0', fillerColor: 'rgba(22,119,255,.08)' },
          ],
          series,
        }, true);
        chart.resize();
      }

      async function load() {
        if (!props.market || !props.code) return;
        loading.value = true;
        try {
          const d = await api.get(apiUrl('stock/' + props.market + '/' + props.code + '/klines'
            + '?days=' + days.value + '&period=' + period.value + '&indicators=1'));
          rows.value = d.rows || [];
          fqLabel.value = d.fq_label || '';
          periodLabel.value = d.period_label || '日线';
          await nextTick();
          render();
        } catch (e) {
          console.error('K线加载失败:', e);
          rows.value = [];
          if (chart) { chart.dispose(); chart = null; }
        }
        loading.value = false;
      }

      const onResize = () => chart && chart.resize();
      watch([period, indicator, days], () => load());
      watch(() => [props.market, props.code], () => load());
      onMounted(() => {
        load();
        window.addEventListener('resize', onResize);
      });
      onBeforeUnmount(() => {
        window.removeEventListener('resize', onResize);
        if (chart) { chart.dispose(); chart = null; }
      });

      return { el, rows, loading, period, indicator, days, fqLabel, periodLabel };
    },
  };

  // ---------- 首页（PRD §5：指数栏 / 消息栏 / 预测栏）----------
  const Home = {
    template: `
      <div>
        <h2 class="page-title">首页</h2>
        <p class="page-desc">指数 · 消息 · 预测 三栏独立加载，互不阻塞；配色遵循 A 股惯例（涨红跌绿）</p>

        <!-- ============ 指数栏 ============ -->
        <a-card size="small" class="sec-card">
          <template #title>
            <span class="sec-title">指数栏</span>
            <span class="sec-sub" v-if="idx.fetched_at">最后更新 {{ idx.fetched_at }}</span>
            <a-tag v-if="idx.is_stale" color="orange" style="margin-left:8px">数据可能过期</a-tag>
            <a-tag v-if="idx.calendar_verified === false" style="margin-left:4px">节假日未校验</a-tag>
            <span style="float:right">
              <a-button size="small" :loading="idxLoading" @click="loadIndices">刷新</a-button>
            </span>
          </template>
          <a-spin :spinning="idxLoading && !(idx.items || []).length">
            <div v-for="g in idx.groups || []" :key="g.region" class="market-section">
              <div class="market-hd">
                <div class="market-label">{{ g.label }}</div>
                <div class="market-turnover" v-if="g.region === 'a_shares' && idx.turnover && idx.turnover.total_yi">
                  两市成交 <b>{{ fmt(idx.turnover.total_yi, 0) }}</b> 亿
                  <span class="turnover-split">（沪 {{ fmt(idx.turnover.sh_yi, 0) }} 亿 · 深 {{ fmt(idx.turnover.sz_yi, 0) }} 亿）</span>
                </div>
              </div>
              <div class="index-grid">
                <div class="index-card" v-for="it in g.items" :key="g.region + it.name">
                  <div class="ic-hd">
                    <span class="ic-name" :title="it.name">{{ it.name }}</span>
                    <span class="ic-status" :class="it.is_trading ? 'on' : 'off'">
                      <i class="dot"></i>{{ it.status_label }}
                    </span>
                  </div>
                  <div class="ic-price" :class="pctCls(it.change_pct)">{{ fmt(it.price, 2) }}</div>
                  <div class="ic-chg">
                    <span :class="pctCls(it.change_pct)">{{ signed(it.change) }}</span>
                    <span :class="pctCls(it.change_pct)">{{ pctStr(it.change_pct) }}</span>
                  </div>
                  <div class="ic-io">
                    <span>今开 <b>{{ fmt(it.open, 2) }}</b></span>
                    <span>昨收 <b>{{ fmt(it.prev_close, 2) }}</b></span>
                  </div>
                  <div class="ic-foot">
                    <span v-if="it.amount_yi != null">额 {{ amtStr(it.amount_yi) }}</span>
                    <span class="ic-time" :title="'北京时间 ' + it.quote_time_bj + (it.quote_time_source === 'fetch' ? '（抓取时点）' : '（行情时间）')">
                      {{ shortTime(it.quote_time_local) }}
                    </span>
                  </div>
                </div>
              </div>
              <div class="breadth-wrap" v-if="g.region === 'a_shares' && idx.breadth && idx.breadth.up != null">
                <div class="breadth-track">
                  <div class="breadth-up" :style="{width: upPct + '%'}"></div>
                  <div class="breadth-flat" :style="{width: flatPct + '%'}"></div>
                  <div class="breadth-down" :style="{width: downPct + '%'}"></div>
                </div>
                <div class="breadth-text">
                  <span class="c-up">涨 {{ idx.breadth.up }}</span> ·
                  <span class="c-flat">平 {{ idx.breadth.flat }}</span> ·
                  <span class="c-down">跌 {{ idx.breadth.down }}</span>
                </div>
              </div>
            </div>
            <div v-if="!idxLoading && !(idx.items || []).length" class="empty-tip">
              指数数据暂不可用，请稍后刷新
            </div>
          </a-spin>
        </a-card>

        <!-- ============ 消息栏 ============ -->
        <a-card size="small" class="sec-card">
          <template #title>
            <span class="sec-title">消息栏</span>
            <span class="sec-sub" v-if="newsMeta.fetched_at">
              最后拉取 {{ newsMeta.fetched_at }} · {{ newsMeta.countdown }}s 后自动刷新
            </span>
            <a-tag v-if="newsMeta.stale" color="orange" style="margin-left:8px">数据可能过期</a-tag>
            <span style="float:right">
              <a-button size="small" :loading="newsRefreshing" @click="refreshNews">立即刷新</a-button>
            </span>
          </template>
          <a-alert v-if="newsMsg.text" type="warning" :message="newsMsg.text" show-icon closable
                   style="margin-bottom:8px" @close="newsMsg.text = ''" />
          <a-tabs v-model:activeKey="newsTab" size="small" @change="loadNews">
            <a-tab-pane key="cn" tab="国内">
              <a-spin :spinning="newsLoading.cn">
                <a-list :dataSource="news.cn.items || []" size="small" :locale="{emptyText: '暂无国内消息（数据源可能限流，稍后自动重试）'}">
                  <template #renderItem="{ item, index }">
                    <a-list-item>
                      <div class="news-row">
                        <span class="news-rank" :class="{ top: index < 3 }">{{ index + 1 }}</span>
                        <div class="news-main">
                          <a :href="item.url || 'javascript:void(0)'" target="_blank" rel="noopener noreferrer" class="news-title">{{ item.title }}</a>
                          <div class="news-meta">
                            <span class="news-src">{{ item.source }}</span>
                            <span>{{ relTime(item.published_at) }}</span>
                            <span class="news-abs">{{ item.published_at }}</span>
                          </div>
                        </div>
                      </div>
                    </a-list-item>
                  </template>
                </a-list>
              </a-spin>
            </a-tab-pane>
            <a-tab-pane key="intl" tab="国外">
              <a-spin :spinning="newsLoading.intl">
                <a-list :dataSource="news.intl.items || []" size="small" :locale="{emptyText: '暂无国外消息（需容器经代理访问 RSS，见 docs/DEPLOYMENT.md）'}">
                  <template #renderItem="{ item, index }">
                    <a-list-item>
                      <div class="news-row">
                        <span class="news-rank" :class="{ top: index < 3 }">{{ index + 1 }}</span>
                        <div class="news-main">
                          <a :href="item.url || 'javascript:void(0)'" target="_blank" rel="noopener noreferrer" class="news-title">{{ item.title }}</a>
                          <div class="news-meta">
                            <span class="news-src">{{ item.source }}</span>
                            <span>{{ relTime(item.published_at) }}</span>
                            <span class="news-abs">{{ item.published_at }}</span>
                          </div>
                        </div>
                      </div>
                    </a-list-item>
                  </template>
                </a-list>
              </a-spin>
            </a-tab-pane>
          </a-tabs>
        </a-card>

        <!-- ============ 预测栏 ============ -->
        <a-card size="small" class="sec-card">
          <template #title>
            <span class="sec-title">预测栏</span>
            <a-select v-model:value="runId" size="small" style="width:210px;margin-left:8px" @change="reloadPred">
              <a-select-option v-for="r in runs" :key="r.run_id" :value="r.run_id">
                {{ r.run_id }}（{{ r.generated_at }}）
              </a-select-option>
            </a-select>
            <a-tooltip v-if="engineInfo.tip" :title="engineInfo.tip">
              <a-tag :color="engineInfo.color" style="margin-left:8px;cursor:help">{{ engineInfo.label }}</a-tag>
            </a-tooltip>
            <span style="float:right">
              <a-button size="small" :loading="predLoading" @click="loadPred">刷新</a-button>
              <a-button size="small" style="margin-left:8px" @click="goReport">报告明细</a-button>
            </span>
          </template>

          <a-alert v-if="engineInfo.note" type="info" show-icon banner
                   :message="engineInfo.note" style="margin-bottom:8px" />

          <div class="stat-row">
            <div class="stat-item">
              <div class="label">大盘判断</div>
              <div class="value" :class="trendClass" style="font-size:18px">{{ run.market_trend || '—' }}</div>
              <div class="sub">综合分 {{ fmt(run.market_score, 1) }}</div>
            </div>
            <div class="stat-item">
              <div class="label">样本股</div>
              <div class="value">{{ summary.n != null ? summary.n : '—' }}</div>
              <div class="sub">消息 {{ run.news_count ?? '—' }} 条</div>
            </div>
            <div class="stat-item">
              <div class="label">数据缺口</div>
              <div class="value">{{ summary.gap_items != null ? summary.gap_items : '—' }}</div>
              <div class="sub">{{ summary.gap_stocks || 0 }} 只标的有缺口</div>
            </div>
            <div class="stat-item">
              <div class="label">方向分布</div>
              <div style="display:flex;gap:6px;flex-wrap:wrap;margin-top:2px">
                <a-tag v-for="(v, k) in summary.distribution || {}" :key="k" :color="dirTag(k)" style="margin:0">{{ k }} {{ v }}</a-tag>
                <span v-if="!(summary.distribution || {})['看涨']" style="color:rgba(0,0,0,.35);font-size:12px">暂无</span>
              </div>
              <div class="sub" style="margin-top:6px">
                置信度
                <a-tag v-for="(v, k) in summary.confidence_dist || {}" :key="k" :color="confTag(k)" style="margin-left:4px">{{ k }} {{ v }}</a-tag>
              </div>
            </div>
          </div>

          <div class="flt-bar">
            <a-radio-group v-model:value="flt.market" size="small" @change="applyFlt">
              <a-radio-button value="all">全部市场</a-radio-button>
              <a-radio-button value="a">A股</a-radio-button>
              <a-radio-button value="hk">港股</a-radio-button>
              <a-radio-button value="us">美股</a-radio-button>
            </a-radio-group>
            <a-select v-model:value="flt.direction" size="small" style="width:110px;margin-left:8px" @change="applyFlt">
              <a-select-option value="all">全部方向</a-select-option>
              <a-select-option value="看涨">看涨</a-select-option>
              <a-select-option value="震荡">震荡</a-select-option>
              <a-select-option value="看跌">看跌</a-select-option>
            </a-select>
            <a-select v-model:value="flt.confidence" size="small" style="width:110px;margin-left:8px" @change="applyFlt">
              <a-select-option value="all">全部置信度</a-select-option>
              <a-select-option value="高">高</a-select-option>
              <a-select-option value="中">中</a-select-option>
              <a-select-option value="低">低</a-select-option>
            </a-select>
            <a-checkbox v-model:checked="flt.onlyGap" style="margin-left:12px" @change="applyFlt">仅看有缺口</a-checkbox>
            <span class="flt-sum">共 {{ pred.total || 0 }} 条 · 第 {{ pred.page || 1 }}/{{ pred.pages || 1 }} 页</span>
          </div>

          <a-table :dataSource="pred.items || []" :columns="predCols" size="small"
                   :rowKey="rowKey" :loading="predLoading" :customRow="rowClick"
                   :pagination="pager" @change="onTableChange">
            <template #bodyCell="{ column, record }">
              <template v-if="column.key === 'name'">
                <a class="link mono" @click.stop="openKline(record)">{{ record.code }}</a>
                <span style="margin-left:6px">{{ record.name || '—' }}</span>
              </template>
              <template v-if="column.key === 'market'">
                <a-tag :color="record.market === 'HK' ? 'purple' : 'blue'">{{ record.market }}</a-tag>
              </template>
              <template v-if="column.key === 'price'">
                <span :class="pctCls(record.change_pct)">{{ fmt(record.price, 2) }}</span>
              </template>
              <template v-if="column.key === 'pct'">
                <span :class="pctCls(record.change_pct)">{{ pctStr(record.change_pct) }}</span>
              </template>
              <template v-if="column.key === 'pepb'">
                <span class="mono">{{ fmt(record.pe_ttm, 1) }} / {{ fmt(record.pb, 2) }}</span>
              </template>
              <template v-if="column.key === 'dir'">
                <a-tag :color="dirTag(record.direction)">{{ record.direction || '—' }}</a-tag>
              </template>
              <template v-if="column.key === 'conf'">
                <a-tag :color="confTag(record.confidence)">{{ record.confidence || '—' }}</a-tag>
              </template>
              <template v-if="column.key === 'score'">
                <b class="mono">{{ fmt(record.composite_score, 1) }}</b>
              </template>
              <template v-if="column.key === 'brief'">
                <span class="brief-cell" :title="record.brief">{{ record.brief || '—' }}</span>
                <a-tooltip v-if="record.has_gap" :title="(record.gaps || []).join('、')">
                  <a-tag color="orange" style="margin-left:4px">缺口{{ record.gap_count }}</a-tag>
                </a-tooltip>
              </template>
              <template v-if="column.key === 'act'">
                <a @click.stop="openKline(record)">K线</a>
                <a-divider type="vertical" />
                <a @click.stop="go('#/stock/' + record.market + '/' + record.code)">详情</a>
              </template>
            </template>
          </a-table>
        </a-card>

        <!-- K 线抽屉 -->
        <a-drawer v-model:open="drawer.open" :width="920" :title="drawer.title" destroyOnClose>
          <KlinePanel v-if="drawer.open" :market="drawer.market" :code="drawer.code" :height="520" />
          <div style="margin-top:12px">
            <a @click="go('#/stock/' + drawer.market + '/' + drawer.code)">查看个股详情 →</a>
          </div>
        </a-drawer>
      </div>`,
    components: { KlinePanel },
    setup() {
      // ---------- 指数栏 ----------
      const idx = ref({});
      const idxLoading = ref(false);
      let idxTimer = null;
      let idxInterval = 0;

      async function loadIndices() {
        idxLoading.value = true;
        try {
          const d = await api.get(apiUrl('market/indices'));
          idx.value = d;
          // PRD §5.1.1：交易中 10s 自动刷新；全休市停止刷新
          const want = d.refresh_interval || 0;
          if (want !== idxInterval) arm(want);
        } catch (e) {
          console.error('指数栏加载失败:', e);
        }
        idxLoading.value = false;
      }

      function arm(seconds) {
        idxInterval = seconds;
        if (idxTimer) { clearInterval(idxTimer); idxTimer = null; }
        if (seconds > 0) {
          idxTimer = setInterval(() => { loadIndices(); }, seconds * 1000);
        }
      }

      const upPct = computed(() => {
        const b = idx.value.breadth || {};
        if (b.up == null) return 50;
        const t = (b.up || 0) + (b.down || 0) + (b.flat || 0);
        return t ? (b.up / t) * 100 : 50;
      });
      const downPct = computed(() => {
        const b = idx.value.breadth || {};
        if (b.down == null) return 50;
        const t = (b.up || 0) + (b.down || 0) + (b.flat || 0);
        return t ? (b.down / t) * 100 : 50;
      });
      const flatPct = computed(() => Math.max(0, 100 - upPct.value - downPct.value));

      // ---------- 消息栏 ----------
      const newsTab = ref('cn');
      const news = reactive({
        cn: { items: [] },
        intl: { items: [] },
      });
      const newsLoading = reactive({ cn: false, intl: false });
      const newsRefreshing = ref(false);
      const newsMsg = reactive({ text: '' });
      const newsMeta = reactive({ fetched_at: '', stale: true, countdown: 60 });
      let newsPollTimer = null;
      let newsCountTimer = null;

      async function loadNews(region) {
        const key = region || newsTab.value;
        newsLoading[key] = true;
        try {
          const d = await api.get(apiUrl('news?region=' + key + '&limit=10'));
          news[key] = d;
          if (key === newsTab.value) {
            newsMeta.fetched_at = d.fetched_at || '';
            newsMeta.stale = !!d.is_stale;
          }
        } catch (e) {
          console.error('消息栏加载失败:', e);
        }
        newsLoading[key] = false;
      }

      async function refreshNews() {
        newsRefreshing.value = true;
        newsMsg.text = '';
        try {
          const r = await api.post(apiUrl('news/refresh'), {});
          if (!r.ok) newsMsg.text = r.message || '刷新失败';
          await loadNews('cn');
          await loadNews('intl');
        } catch (e) {
          newsMsg.text = e.message || '刷新失败';
        }
        newsRefreshing.value = false;
      }

      // ---------- 预测栏 ----------
      const runs = ref([]);
      const runId = ref('');
      const run = ref({});
      const summary = ref({});
      const pred = ref({ items: [] });
      const predLoading = ref(false);
      const flt = reactive({ market: 'all', direction: 'all', confidence: 'all', onlyGap: false, sort: 'composite_score', order: 'desc', page: 1, pageSize: 20 });

      // §9.1 引擎来源标注：严格按库里 engine/llm_used 三态渲染。
      // engine 为 null 有两种真实情形——历史期没记过、非交易日没研判，
      // 都如实说「未记录」，**不默认成 rule**（那等于替库编数据）。
      const engineInfo = computed(() => {
        const r = run.value || {};
        const eng = r.engine;
        const note = r.engine_note || '';
        if (!eng) {
          if (r.is_trading_day === 0) {
            return { label: '未研判', color: 'default', tip: note || '非交易日跳过，本期未做大盘研判', note: '' };
          }
          return { label: '引擎未记录', color: 'default',
                   tip: '本期入库时未记录引擎来源（2.0 之前的历史期），无法判定是否用了 LLM', note: '' };
        }
        if (r.llm_used === 1 || String(eng).indexOf('llm:') === 0) {
          const model = String(eng).replace(/^llm:/, '');
          return { label: 'LLM 研判 · ' + model, color: 'purple',
                   tip: '本期大盘结论由大模型生成（模型 ' + model + '），量化评分仍由确定性规则计算', note: '' };
        }
        return { label: '确定性规则', color: 'blue',
                 tip: note || '本期大盘结论由确定性规则生成',
                 note: note ? '本期引擎来源：确定性规则。' + note : '' };
      });

      const pager = computed(() => ({
        current: flt.page,
        pageSize: flt.pageSize,
        total: pred.value.total || 0,
        showSizeChanger: true,
        pageSizeOptions: ['20', '50'],
        showTotal: (t) => '共 ' + t + ' 条',
      }));

      const predCols = [
        { title: '代码/名称', key: 'name', width: 150 },
        { title: '市场', key: 'market', width: 70 },
        { title: '现价', key: 'price', width: 90, sorter: true },
        { title: '涨跌%', key: 'pct', width: 90, sorter: true },
        { title: 'PE/PB', key: 'pepb', width: 110 },
        { title: '方向', key: 'dir', width: 80 },
        { title: '置信度', key: 'conf', width: 80 },
        { title: '综合分', key: 'score', width: 90, sorter: true, defaultSortOrder: 'descend' },
        { title: '三层摘要', key: 'brief', ellipsis: true },
        { title: '操作', key: 'act', width: 110 },
      ];

      const rowKey = (r) => r.market + '/' + r.code;
      const rowClick = (record) => ({ onClick: () => openKline(record) });

      function predQuery() {
        const q = new URLSearchParams({
          run_id: runId.value,
          market: flt.market,
          direction: flt.direction,
          confidence: flt.confidence,
          only_gap: flt.onlyGap ? 1 : 0,
          sort: flt.sort,
          order: flt.order,
          page: String(flt.page),
          page_size: String(flt.pageSize),
        });
        return 'predictions?' + q.toString();
      }

      async function loadPred() {
        predLoading.value = true;
        try {
          const d = await api.get(apiUrl(predQuery()));
          pred.value = d;
          run.value = d.run || {};
          summary.value = d.summary || {};
          if (!runId.value) runId.value = d.run_id;
        } catch (e) {
          console.error('预测栏加载失败:', e);
          pred.value = { items: [], total: 0 };
        }
        predLoading.value = false;
      }

      function applyFlt() { flt.page = 1; loadPred(); }

      function onTableChange(pg, _filters, sorter) {
        if (pg && pg.current) flt.page = pg.current;
        if (pg && pg.pageSize) flt.pageSize = pg.pageSize;
        if (sorter && sorter.field) {
          const map = { score: 'composite_score', pct: 'change_pct', price: 'price' };
          const key = map[sorter.columnKey || sorter.field];
          flt.sort = key || 'composite_score';
          flt.order = sorter.order === 'ascend' ? 'asc' : 'desc';
        }
        loadPred();
      }

      async function loadRuns() {
        try {
          const d = await api.get(apiUrl('runs'));
          runs.value = d.runs || [];
          // §7 期号联动：报告池「预测栏」跳来时 URL 带 ?run_id=，优先选中该期。
          // 该期不在列表里（超出 50 期）就不硬选，回落最新一期，避免选出空下拉。
          const want = routeRunId();
          if (want && runs.value.some(r => r.run_id === want)) runId.value = want;
          else if (!runId.value && runs.value.length) runId.value = runs.value[0].run_id;
        } catch (e) { console.error(e); }
      }

      // 从 hash 的 query 段取 run_id（#/home?run_id=xxx）
      function routeRunId() {
        const h = window.location.hash || '';
        const q = h.indexOf('?');
        if (q < 0) return '';
        const m = /[?&]run_id=([^&]*)/.exec(h.slice(q));
        return m ? decodeURIComponent(m[1]) : '';
      }

      function reloadPred() { flt.page = 1; loadPred(); }

      // §7 期号联动（反向）：带当前期跳报告详情；没选中期就去报告池列表
      function goReport() {
        window.location.hash = runId.value ? '#/reports/' + runId.value : '#/reports';
      }

      // ---------- K 线抽屉 ----------
      const drawer = reactive({ open: false, market: '', code: '', title: '' });
      function openKline(rec) {
        drawer.market = rec.market;
        drawer.code = rec.code;
        drawer.title = (rec.name || '') + ' ' + rec.code + '.' + rec.market;
        drawer.open = true;
      }

      // ---------- 工具 ----------
      const pctCls = (v) => (v == null ? '' : v > 0 ? 'c-up' : v < 0 ? 'c-down' : 'c-flat');
      const signed = (v) => (v == null ? '—' : (v > 0 ? '+' : '') + Number(v).toFixed(2));
      const pctStr = (v) => (v == null ? '—' : (v > 0 ? '+' : '') + Number(v).toFixed(2) + '%');
      const amtStr = (v) => {
        if (v == null) return '—';
        const yi = Number(v);
        return yi >= 10000 ? (yi / 10000).toFixed(2) + '万亿' : yi.toFixed(0) + '亿';
      };
      const shortTime = (s) => (s ? String(s).slice(5, 16) : '—');
      const trendClass = computed(() => {
        const t = run.value.market_trend;
        return t === '偏多' ? 'pos' : t === '偏空' ? 'neg' : '';
      });
      function relTime(s) {
        if (!s) return '—';
        const t = new Date(String(s).replace(/-/g, '/')).getTime();
        if (!t) return s;
        const diff = Math.max(0, (Date.now() - t) / 1000);
        if (diff < 60) return '刚刚';
        if (diff < 3600) return Math.floor(diff / 60) + ' 分钟前';
        if (diff < 86400) return Math.floor(diff / 3600) + ' 小时前';
        return Math.floor(diff / 86400) + ' 天前';
      }

      onMounted(() => {
        loadIndices();
        loadNews('cn');
        loadNews('intl');
        loadRuns().then(loadPred);

        // 消息栏：前端 60s 轮询 + 倒计时（PRD §5.2.1）
        let left = 60;
        newsPollTimer = setInterval(() => { loadNews(newsTab.value); left = 60; }, 60000);
        newsCountTimer = setInterval(() => {
          left = left > 0 ? left - 1 : 60;
          newsMeta.countdown = left;
        }, 1000);
      });

      onBeforeUnmount(() => {
        if (idxTimer) clearInterval(idxTimer);
        if (newsPollTimer) clearInterval(newsPollTimer);
        if (newsCountTimer) clearInterval(newsCountTimer);
      });

      return {
        idx, idxLoading, loadIndices, upPct, downPct, flatPct,
        newsTab, news, newsLoading, newsRefreshing, newsMeta, newsMsg, loadNews, refreshNews,
        runs, runId, run, summary, pred, predLoading, flt, pager, predCols, engineInfo,
        rowKey, rowClick, applyFlt, onTableChange, reloadPred, loadPred, goReport,
        drawer, openKline,
        pctCls, signed, pctStr, amtStr, shortTime, relTime, trendClass,
        fmt, dirTag, confTag, go: (h) => { window.location.hash = h; },
      };
    },
  };

  // ---------- 报告中心（PRD §7：#/reports）----------
  const RunsList = {
    template: `
      <div>
        <h2 class="page-title">报告中心</h2>
        <p class="page-desc">历史各期报告。点期号看明细，点「预测栏」跳首页同一期的个股预测。</p>

        <a-alert type="info" show-icon style="margin-bottom:12px" :message="hitNote" />

        <div class="stat-row" style="margin-bottom:12px">
          <div class="stat-item">
            <div class="label">报告期的数</div>
            <div class="value">{{ rows.length }}</div>
            <div class="sub">最近 {{ limit }} 期内</div>
          </div>
          <div class="stat-item">
            <div class="label">已对账期</div>
            <div class="value">{{ settledRuns }}</div>
            <div class="sub">共 {{ totalSettled }} 条预测已结算</div>
          </div>
          <div class="stat-item">
            <div class="label">整体命中率</div>
            <div class="value" :style="{color: rateColor(overallRate)}">{{ pctText(overallRate) }}</div>
            <div class="sub">{{ totalHits }} / {{ totalSettled }} 条命中</div>
          </div>
          <div class="stat-item">
            <div class="label">待对账</div>
            <div class="value">{{ totalPending }}</div>
            <div class="sub">t+1 未到或目标日无行情</div>
          </div>
        </div>

        <a-card size="small">
          <template #title>
            <span>报告列表</span>
            <span style="float:right">
              <a-select v-model:value="limit" size="small" style="width:100px" @change="load">
                <a-select-option :value="30">30 期</a-select-option>
                <a-select-option :value="50">50 期</a-select-option>
                <a-select-option :value="100">100 期</a-select-option>
                <a-select-option :value="200">200 期</a-select-option>
              </a-select>
              <a-checkbox v-model:checked="onlySettled" style="margin-left:12px">仅看已对账</a-checkbox>
              <a-button size="small" style="margin-left:8px" :loading="loading" @click="load">刷新</a-button>
            </span>
          </template>
          <a-table :dataSource="shown" :columns="cols" rowKey="run_id" :loading="loading"
                   size="small" :pagination="{ pageSize: 20, showTotal: (t) => '共 ' + t + ' 期' }"
                   :locale="{emptyText: onlySettled ? '没有已对账的期（t+1 尚未到达属正常）' : '暂无报告期'}">
            <template #bodyCell="{ column, record }">
              <template v-if="column.key === 'id'">
                <a class="link mono" @click="go('#/reports/' + record.run_id)">{{ record.run_id }}</a>
                <a-tag v-if="record.is_trading_day === 0" color="default" style="margin-left:6px">非交易日</a-tag>
              </template>
              <template v-else-if="column.key === 'trend'">
                <a-tag v-if="record.market_trend" :color="dirTag(record.market_trend)">{{ record.market_trend }}</a-tag>
                <span v-else style="color:rgba(0,0,0,.35)">未研判</span>
              </template>
              <template v-else-if="column.key === 'score'">{{ fmt(record.market_score, 1) }}</template>
              <template v-else-if="column.key === 'n'">
                {{ record.stock_count ?? '—' }}
                <div style="font-size:11px;color:rgba(0,0,0,.4)">消息 {{ record.news_count ?? '—' }}</div>
              </template>
              <template v-else-if="column.key === 'hit'">
                <a-tooltip :title="hitTip(record)">
                  <span v-if="record.hit_rate != null" :style="{color: rateColor(record.hit_rate), cursor:'help'}">
                    {{ pctText(record.hit_rate) }}
                  </span>
                  <a-tag v-else color="default" style="cursor:help">未对账</a-tag>
                </a-tooltip>
                <div style="font-size:11px;color:rgba(0,0,0,.4)">{{ hitSub(record) }}</div>
              </template>
              <template v-else-if="column.key === 'action'">
                <a-space :size="8">
                  <a @click="go('#/reports/' + record.run_id)">明细</a>
                  <a @click="goPred(record)">预测栏</a>
                  <a @click="openHtml(record)">原始报告</a>
                </a-space>
              </template>
            </template>
          </a-table>
        </a-card>
      </div>`,
    setup() {
      const rows = ref([]); const loading = ref(true);
      const limit = ref(50); const onlySettled = ref(false);
      const hitNote = ref('命中率 = 已对账预测中方向命中的占比，分母是已对账数（非预测总数）。');
      const cols = [
        { title: '期号', key: 'id', width: 200, sorter: (a, b) => a.run_id.localeCompare(b.run_id) },
        { title: '生成时间', dataIndex: 'generated_at', key: 'time', width: 160 },
        { title: '执行日', dataIndex: 'weekday', key: 'wd', width: 70 },
        { title: '大盘判断', key: 'trend', width: 90 },
        { title: '综合分', key: 'score', width: 80 },
        { title: '样本数', key: 'n', width: 90 },
        { title: '命中率', key: 'hit', width: 110,
          sorter: (a, b) => (a.hit_rate ?? -1) - (b.hit_rate ?? -1) },
        { title: '操作', key: 'action', width: 170 },
      ];
      const shown = computed(() => onlySettled.value
        ? rows.value.filter(r => r.hit_rate != null) : rows.value);
      const sum = (f) => rows.value.reduce((a, r) => a + (f(r) || 0), 0);
      const totalSettled = computed(() => sum(r => r.hit_stats && r.hit_stats.settled));
      const totalHits = computed(() => sum(r => r.hit_stats && r.hit_stats.hits));
      const totalPending = computed(() => sum(r => r.hit_stats && r.hit_stats.pending));
      const settledRuns = computed(() => rows.value.filter(r => r.hit_rate != null).length);
      // 整体命中率按「条」加权，不是各期百分比求平均（期样本量差异大，简单平均会失真）
      const overallRate = computed(() => totalSettled.value
        ? Math.round(totalHits.value * 1000.0 / totalSettled.value) / 10 : null);
      const pctText = (v) => (v == null ? '—' : Number(v).toFixed(1) + '%');
      const rateColor = (v) => (v == null ? 'rgba(0,0,0,.35)'
        : (v >= 60 ? '#cf1322' : (v >= 45 ? '#d46b08' : '#389e0d')));
      const hitSub = (r) => {
        const s = r.hit_stats || {};
        if (!s.n_pred) return '无预测';
        if (!s.settled) return s.pending + ' 条待结算';
        return s.hits + '/' + s.settled + (s.pending ? '（' + s.pending + ' 待）' : '');
      };
      const hitTip = (r) => {
        const s = r.hit_stats || {};
        if (r.is_trading_day === 0) return '非交易日跳过，本期未产出预测';
        if (!s.n_pred) return '本期无预测记录';
        if (!s.settled) return '本期 ' + s.n_pred + ' 条预测尚未对账：t+1 交易日还没到，或目标日无行情。未结算不计 0%。';
        return '已对账 ' + s.settled + ' 条，命中 ' + s.hits + ' 条'
          + (s.pending ? '；另有 ' + s.pending + ' 条待结算' : '')
          + (s.avg_pct != null ? '；已对账标的平均实际涨跌 ' + s.avg_pct + '%' : '');
      };
      async function load() {
        loading.value = true;
        try {
          const d = await api.get(apiUrl('runs?limit=' + limit.value));
          rows.value = d.runs || [];
          if (d.hit_note) hitNote.value = d.hit_note;
        } catch (e) { console.error('报告列表加载失败:', e); rows.value = []; }
        loading.value = false;
      }
      const go = (h) => { window.location.hash = h; };
      // 期号联动：跳首页并把该期写进 URL，首页据此选中期号
      const goPred = (r) => go('#/home?run_id=' + encodeURIComponent(r.run_id));
      const openHtml = (r) => window.open(apiUrl('report/' + r.run_id + '/html'), '_blank');
      onMounted(load);
      return { rows, shown, loading, cols, limit, onlySettled, hitNote, load,
               settledRuns, totalSettled, totalHits, totalPending, overallRate,
               pctText, rateColor, hitSub, hitTip, fmt, dirTag, go, goPred, openHtml };
    },
  };

  // ---------- 报告详情 ----------
  const ReportDetail = {
    props: ['params'],
    template: `
      <div>
        <h2 class="page-title">报告详情 <span class="mono" style="color:rgba(0,0,0,.45);font-size:13px">{{ run.run_id }}</span></h2>
        <p class="page-desc">{{ run.generated_at }} · {{ run.news_window }}</p>

        <a-descriptions bordered size="small" :column="3" v-if="run.run_id">
          <a-descriptions-item label="大盘判断">
            <a-tag :color="dirTag(run.market_trend)">{{ run.market_trend || '—' }}</a-tag>
          </a-descriptions-item>
          <a-descriptions-item label="综合分">{{ fmt(run.market_score, 1) }}</a-descriptions-item>
          <a-descriptions-item label="消息面情绪">{{ run.sentiment_label }}（{{ fmt(run.sentiment_score, 0) }}）</a-descriptions-item>
          <a-descriptions-item label="样本股">{{ run.stock_count }}</a-descriptions-item>
          <a-descriptions-item label="消息样本">{{ run.news_count }}</a-descriptions-item>
          <a-descriptions-item label="执行日">{{ run.weekday }}</a-descriptions-item>
          <a-descriptions-item label="预测命中率">
            <a-tooltip :title="hitTip">
              <span :style="{color: hitColor, cursor:'help'}">{{ hitText }}</span>
            </a-tooltip>
            <span v-if="hit.settled" style="margin-left:6px;color:rgba(0,0,0,.45);font-size:12px">
              {{ hit.hits }}/{{ hit.settled }} 条
            </span>
          </a-descriptions-item>
          <a-descriptions-item label="同期操作" :span="2">
            <a-space :size="12">
              <a @click="goPred">在首页预测栏看本期 →</a>
              <a @click="goList">回报告池</a>
            </a-space>
          </a-descriptions-item>
        </a-descriptions>

        <a-card title="大盘影响因素" size="small" style="margin-top:16px" v-if="factors.length">
          <ul style="margin:0;padding-left:18px;line-height:1.9;font-size:13px">
            <li v-for="f in factors" :key="f">{{ f }}</li>
          </ul>
        </a-card>

        <a-card title="风险提示" size="small" style="margin-top:12px" v-if="risks.length">
          <ul style="margin:0;padding-left:18px;line-height:1.9;font-size:13px;color:#cf1322">
            <li v-for="r in risks" :key="r">{{ r }}</li>
          </ul>
        </a-card>

        <a-card size="small" style="margin-top:16px">
          <template #title>个股预测（{{ stocks.length }}）</template>
          <template #extra>
            <a @click="openFull">查看完整报告 →</a>
          </template>
          <a-table :dataSource="stocks" :columns="stockCols" rowKey="id" size="small" :pagination="{ pageSize: 20 }">
            <template #bodyCell="{ column, record }">
              <template v-if="column.key === 'code'">
                <a class="link" @click="goStock(record)">{{ record.code }}.{{ record.market }}</a>
              </template>
              <template v-if="column.key === 'dir'">
                <a-tag :color="dirTag(record.direction)">{{ record.direction }}</a-tag>
              </template>
              <template v-if="column.key === 'conf'">
                <a-tag :color="confTag(record.confidence)">{{ record.confidence }}</a-tag>
              </template>
              <template v-if="column.key === 'price'">{{ fmt(record.price, 2) }}</template>
              <template v-if="column.key === 'chg'">
                <span :style="{color: (record.change_pct||0) >= 0 ? '#cf1322' : '#389e0d'}">{{ fmtPct(record.change_pct) }}</span>
              </template>
              <template v-if="column.key === 'pe'">{{ fmt(record.pe_ttm, 1) }}</template>
              <template v-if="column.key === 'pb'">{{ fmt(record.pb, 2) }}</template>
              <template v-if="column.key === 'comp'">{{ fmt(record.composite_score, 1) }}</template>
            </template>
          </a-table>
        </a-card>

        <a-card title="完整报告" size="small" style="margin-top:16px">
          <iframe v-if="reportUrl" :src="reportUrl" class="report-frame"></iframe>
        </a-card>
      </div>`,
    setup(props) {
      const run = ref({}); const stocks = ref([]);
      const factors = ref([]); const risks = ref([]);
      const reportUrl = computed(() => run.value.run_id ? apiUrl('report/' + run.value.run_id + '/html') : '');
      // §7 命中率：与报告池列表同源同口径，未对账显示「未对账」而非 0%
      const hit = ref({});
      const hitText = computed(() => hit.value.rate == null
        ? '未对账' : Number(hit.value.rate).toFixed(1) + '%');
      const hitColor = computed(() => {
        const v = hit.value.rate;
        return v == null ? 'rgba(0,0,0,.45)'
          : (v >= 60 ? '#cf1322' : (v >= 45 ? '#d46b08' : '#389e0d'));
      });
      const hitTip = computed(() => {
        const s = hit.value || {};
        if (!s.n_pred) return '本期无预测记录';
        if (!s.settled) return '本期 ' + s.n_pred + ' 条预测尚未对账：t+1 交易日还没到，或目标日无行情。未结算不计 0%。';
        return '已对账 ' + s.settled + ' 条，命中 ' + s.hits + ' 条'
          + (s.pending ? '；另有 ' + s.pending + ' 条待结算' : '')
          + (s.avg_pct != null ? '；已对账标的平均实际涨跌 ' + s.avg_pct + '%' : '');
      });
      const stockCols = [
        { title: '代码', key: 'code' },
        { title: '名称', dataIndex: 'name', key: 'name', ellipsis: true },
        { title: '方向', key: 'dir' },
        { title: '置信度', key: 'conf' },
        { title: '综合分', key: 'comp' },
        { title: '现价', key: 'price' },
        { title: '涨跌%', key: 'chg' },
        { title: 'PE(TTM)', key: 'pe' },
        { title: 'PB', key: 'pb' },
        { title: '依据', dataIndex: 'brief', key: 'brief', ellipsis: true },
      ];
      onMounted(async () => {
        try {
          const r = await api.get(apiUrl('report/') + props.params.id);
          run.value = r.run; stocks.value = r.stocks;
          factors.value = r.market_factors || [];
          risks.value = r.market_risks || [];
          hit.value = r.hit_stats || {};
        } catch (e) { console.error(e); }
      });
      return {
        run, stocks, factors, risks, stockCols, reportUrl, fmt, fmtPct, dirTag, confTag,
        hit, hitText, hitColor, hitTip,
        goStock: (rec) => window.location.hash = `#/stock/${rec.market}/${rec.code}`,
        openFull: () => window.open(reportUrl.value, '_blank'),
        goPred: () => window.location.hash = '#/home?run_id=' + encodeURIComponent(props.params.id),
        goList: () => window.location.hash = '#/reports',
      };
    },
  };

  // ---------- 个股详情 ----------
  const StockDetail = {
    props: ['params'],
    components: { KlinePanel, AddWatchModal },
    template: `
      <div>
        <h2 class="page-title">{{ stock.name || '—' }}
          <span class="mono" style="color:rgba(0,0,0,.45);font-size:13px">{{ stock.code }}.{{ stock.market }}</span>
          <a-button size="small" style="margin-left:12px;vertical-align:middle" @click="addOpen = true">加自选</a-button>
          <a-tag v-if="addMsg" color="success" style="margin-left:6px;vertical-align:middle">{{ addMsg }}</a-tag>
        </h2>
        <p class="page-desc">三层评分与历史预测对账 · K 线支持日/周/月与 MACD/KDJ/RSI 切换</p>
        <AddWatchModal v-model:open="addOpen" :code="params.code || ''" :market="params.market || ''"
                       :name="stock.name || ''" @added="addMsg = '已加入自选'" />

        <!-- K 线图（与首页抽屉共用 KlinePanel，口径/交互零漂移）-->
        <a-card size="small" style="margin-bottom:16px">
          <template #title>
            <span style="font-size:15px;font-weight:600">K 线图</span>
          </template>
          <KlinePanel :market="params.market || ''" :code="params.code || ''" :height="560" />
        </a-card>

        <a-descriptions bordered size="small" :column="4" v-if="latest.run_id">
          <a-descriptions-item label="最近预测">
            <a-tag :color="dirTag(latest.direction)">{{ latest.direction }}</a-tag>
          </a-descriptions-item>
          <a-descriptions-item label="置信度">
            <a-tag :color="confTag(latest.confidence)">{{ latest.confidence }}</a-tag>
          </a-descriptions-item>
          <a-descriptions-item label="综合分">{{ fmt(latest.composite_score, 1) }}</a-descriptions-item>
          <a-descriptions-item label="期号">{{ latest.run_id }}</a-descriptions-item>
          <a-descriptions-item label="基本面">{{ fmt(latest.fund_score, 1) }}（{{ latest.fund_verdict || '—' }}）</a-descriptions-item>
          <a-descriptions-item label="估值">{{ fmt(latest.val_score, 1) }}（{{ latest.val_verdict || '—' }}）</a-descriptions-item>
          <a-descriptions-item label="技术面">{{ fmt(latest.tech_score, 1) }}（{{ latest.tech_verdict || '—' }}）</a-descriptions-item>
          <a-descriptions-item label="预测价 / 实际">{{ fmt(latest.price_at_pred, 2) }} / {{ latest.result_pct != null ? fmtPct(latest.result_pct) : '待验证' }}</a-descriptions-item>
        </a-descriptions>

        <a-card title="历史预测与对账" size="small" style="margin-top:16px">
          <a-table :dataSource="stock.history" :columns="histCols" rowKey="id" size="small" :pagination="false">
            <template #bodyCell="{ column, record }">
              <template v-if="column.key === 'dir'">
                <a-tag :color="dirTag(record.direction)">{{ record.direction }}</a-tag>
              </template>
              <template v-if="column.key === 'conf'">
                <a-tag :color="confTag(record.confidence)">{{ record.confidence }}</a-tag>
              </template>
              <template v-if="column.key === 'run'">
                <a class="link" @click="go('#/reports/' + record.run_id)">{{ record.run_id }}</a>
              </template>
              <template v-if="column.key === 'result'">
                <span v-if="record.result_pct != null" :style="{color: record.result_pct >= 0 ? '#cf1322' : '#389e0d'}">{{ fmtPct(record.result_pct) }}</span>
                <span v-else style="color:rgba(0,0,0,.35)">待验证</span>
              </template>
              <template v-if="column.key === 'hit'">
                <span v-if="record.hit === 1" style="color:#389e0d">命中</span>
                <span v-else-if="record.hit === 0" style="color:#cf1322">未中</span>
                <span v-else style="color:rgba(0,0,0,.35)">—</span>
              </template>
            </template>
          </a-table>
        </a-card>
      </div>`,
    setup(props) {
      const stock = ref({}); const latest = ref({});
      const addOpen = ref(false); const addMsg = ref('');

      const histCols = [
        { title: '期号', key: 'run' },
        { title: '生成时间', dataIndex: 'generated_at', key: 'time' },
        { title: '大盘', dataIndex: 'market_trend', key: 'mt' },
        { title: '方向', key: 'dir' },
        { title: '置信度', key: 'conf' },
        { title: '综合分', dataIndex: 'composite_score', key: 'comp', render: (v) => fmt(v, 1) },
        { title: '预测价', dataIndex: 'price_at_pred', key: 'pp', render: (v) => fmt(v, 2) },
        { title: '实际涨跌', key: 'result' },
        { title: '命中', key: 'hit' },
      ];

      onMounted(async () => {
        try {
          stock.value = await api.get(apiUrl('stock/' + props.params.market + '/' + props.params.code));
          latest.value = stock.value.latest || {};
        } catch (e) { console.error(e); }
      });

      return {
        stock, latest, histCols, fmt, fmtPct, dirTag, confTag, addOpen, addMsg,
        go: (h) => window.location.hash = h,
      };
    },
  };

  // ---------- 回测 ----------
  const Backtest = {
    template: `
      <div>
        <h2 class="page-title">准确率对账与即时回测（旧版）</h2>
        <p class="page-desc">
          <a class="link" @click="go('#/backtest')">→ 前往新版「回测任务」（异步执行、结果落库、可对比）</a>
          ｜本页为同步即时回测，结果不持久化。对账口径：预测时点价格 vs 当前价格实际涨跌。看涨=实际上涨；看跌=实际下跌；震荡=|涨跌|&lt;阈值。
        </p>
        <a-spin :spinning="loading">
          <div class="stat-row">
            <div class="stat-item"><div class="label">已对账样本</div><div class="value">{{ s.total.n }}</div></div>
            <div class="stat-item"><div class="label">命中数</div><div class="value">{{ s.total.hit }}</div></div>
            <div class="stat-item"><div class="label">总命中率</div><div class="value">{{ s.total.rate != null ? s.total.rate + '%' : '—' }}</div></div>
            <div class="stat-item"><div class="label">平均实际涨跌</div>
              <div class="value" :class="(s.total.avg_pct||0) >= 0 ? 'pos' : 'neg'">{{ s.total.avg_pct != null ? fmtPct(s.total.avg_pct) : '—' }}</div>
            </div>
          </div>

          <a-card title="按方向统计" size="small">
            <a-table :dataSource="dirRows" :columns="statCols" rowKey="key" size="small" :pagination="false">
              <template #bodyCell="{ column, record }">
                <template v-if="column.key === 'rate'">{{ record.rate != null ? record.rate + '%' : '—' }}</template>
                <template v-else-if="column.key === 'pct'">
                  <span v-if="record.avg_pct != null" :style="{ color: record.avg_pct >= 0 ? '#cf1322' : '#389e0d' }">{{ fmtPct(record.avg_pct) }}</span>
                  <span v-else>—</span>
                </template>
              </template>
            </a-table>
          </a-card>

          <a-card title="按置信度统计" size="small" style="margin-top:12px">
            <a-table :dataSource="confRows" :columns="statCols" rowKey="key" size="small" :pagination="false">
              <template #bodyCell="{ column, record }">
                <template v-if="column.key === 'rate'">{{ record.rate != null ? record.rate + '%' : '—' }}</template>
                <template v-else-if="column.key === 'pct'">
                  <span v-if="record.avg_pct != null" :style="{ color: record.avg_pct >= 0 ? '#cf1322' : '#389e0d' }">{{ fmtPct(record.avg_pct) }}</span>
                  <span v-else>—</span>
                </template>
              </template>
            </a-table>
          </a-card>

          <a-card title="按市场统计" size="small" style="margin-top:12px">
            <a-table :dataSource="mktRows" :columns="statCols" rowKey="key" size="small" :pagination="false">
              <template #bodyCell="{ column, record }">
                <template v-if="column.key === 'rate'">{{ record.rate != null ? record.rate + '%' : '—' }}</template>
                <template v-else-if="column.key === 'pct'">
                  <span v-if="record.avg_pct != null" :style="{ color: record.avg_pct >= 0 ? '#cf1322' : '#389e0d' }">{{ fmtPct(record.avg_pct) }}</span>
                  <span v-else>—</span>
                </template>
              </template>
            </a-table>
          </a-card>
        </a-spin>

        <h2 class="page-title" style="margin-top:28px">策略绩效（量化回测）</h2>
        <p class="page-desc">口径：t 日信号 → t+1 开盘成交，佣金万三 / 卖出印花税万五；全池为等权组合，基准=同池等权买入持有。历史绩效不代表未来表现。</p>
        <a-alert v-if="btMsg.text" :type="btMsg.type" :message="btMsg.text" show-icon closable style="margin-bottom:12px" @close="btMsg.text=''" />

        <a-card size="small">
          <template #title>
            <span style="font-size:15px;font-weight:600">全池预测跟随</span>
            <span style="margin-left:12px;font-size:12px;color:rgba(0,0,0,.45);font-weight:400">等权组合 vs 买入持有</span>
          </template>
          <template #extra>
            <a-input v-model:value="poolSince" placeholder="起始日 如 2023-01-01" size="small" style="width:150px" />
            <a-input-number v-model:value="poolStop" :min="0" :max="50" size="small" style="width:82px;margin-left:8px" placeholder="止损%" />
            <a-button type="primary" size="small" :loading="poolLoading" style="margin-left:8px" @click="runPool">生成全池回测</a-button>
          </template>
          <div v-if="pool">
            <div class="stat-row">
              <div class="stat-item"><div class="label">标的 / 预测</div><div class="value">{{ pool.meta.n_stocks }} / {{ pool.meta.n_preds }}</div></div>
              <div class="stat-item"><div class="label">组合累计</div>
                <div class="value" :class="pool.portfolio.stats.total_return_pct >= 0 ? 'pos' : 'neg'">{{ fmtPct(pool.portfolio.stats.total_return_pct) }}</div></div>
              <div class="stat-item"><div class="label">买入持有基准</div>
                <div class="value" :class="pool.portfolio.stats.buy_hold_pct >= 0 ? 'pos' : 'neg'">{{ fmtPct(pool.portfolio.stats.buy_hold_pct) }}</div></div>
              <div class="stat-item"><div class="label">超额</div>
                <div class="value" :class="pool.portfolio.stats.excess_pct >= 0 ? 'pos' : 'neg'">{{ fmtPct(pool.portfolio.stats.excess_pct) }}</div></div>
              <div class="stat-item" v-if="pool.weighted"><div class="label">置信度加权</div>
                <div class="value" :class="pool.weighted.stats.total_return_pct >= 0 ? 'pos' : 'neg'">{{ fmtPct(pool.weighted.stats.total_return_pct) }}</div></div>
              <div class="stat-item"><div class="label">最大回撤</div><div class="value neg">{{ pool.portfolio.stats.max_drawdown_pct }}%</div></div>
              <div class="stat-item"><div class="label">夏普</div><div class="value">{{ pool.portfolio.stats.sharpe != null ? pool.portfolio.stats.sharpe : '—' }}</div></div>
            </div>
            <div ref="poolChartRef" style="width:100%;height:280px"></div>

            <a-card title="分方向前瞻收益（预测生效 → 次日/5日实际）" size="small" style="margin-top:8px">
              <a-table :dataSource="dirFwdRows" :columns="dirFwdCols" rowKey="key" size="small" :pagination="false">
                <template #bodyCell="{ column, record }">
                  <template v-if="column.key === 'n1'">
                    <span v-if="record.next1_avg_pct != null" :style="{ color: record.next1_avg_pct >= 0 ? '#cf1322' : '#389e0d' }">{{ fmtPct(record.next1_avg_pct) }}</span>
                    <span v-else>—</span>
                  </template>
                  <template v-else-if="column.key === 'nw'">{{ record.next1_win_pct != null ? record.next1_win_pct + '%' : '—' }}</template>
                  <template v-else-if="column.key === 'n5'">
                    <span v-if="record.next5_avg_pct != null" :style="{ color: record.next5_avg_pct >= 0 ? '#cf1322' : '#389e0d' }">{{ fmtPct(record.next5_avg_pct) }}</span>
                    <span v-else>—</span>
                  </template>
                </template>
              </a-table>
            </a-card>

            <a-card title="分标的（按超额降序）" size="small" style="margin-top:8px">
              <a-table :dataSource="poolRows" :columns="poolCols" rowKey="rowKey" size="small"
                       :pagination="{ pageSize: 10 }" :scroll="{ x: 760 }">
                <template #bodyCell="{ column, record }">
                  <template v-if="column.key === 'pr'">
                    <span :style="{ color: record.pred_return_pct >= 0 ? '#cf1322' : '#389e0d' }">{{ fmtPct(record.pred_return_pct) }}</span>
                  </template>
                  <template v-else-if="column.key === 'bh'">
                    <span :style="{ color: record.buy_hold_pct >= 0 ? '#cf1322' : '#389e0d' }">{{ fmtPct(record.buy_hold_pct) }}</span>
                  </template>
                  <template v-else-if="column.key === 'ex'">
                    <span :style="{ color: record.excess_pct >= 0 ? '#cf1322' : '#389e0d' }">{{ fmtPct(record.excess_pct) }}</span>
                  </template>
                  <template v-else-if="column.key === 'wr'">{{ record.win_rate != null ? record.win_rate + '%' : '—' }}</template>
                </template>
              </a-table>
            </a-card>
          </div>
          <a-empty v-else-if="!poolLoading" description="点击「生成全池回测」（需 predictions 与 klines 数据积累）" />
        </a-card>

        <a-card title="单标的策略回测" size="small" style="margin-top:12px">
          <a-form layout="inline" style="flex-wrap:wrap;gap:8px 0">
            <a-form-item label="标的"><a-input v-model:value="sf.code" placeholder="600519.SH" style="width:130px" /></a-form-item>
            <a-form-item label="策略">
              <a-select v-model:value="sf.strategy" style="width:160px">
                <a-select-option value="ma">双均线</a-select-option>
                <a-select-option value="rsi">RSI 均值回归</a-select-option>
                <a-select-option value="pred">三层预测跟随</a-select-option>
              </a-select>
            </a-form-item>
            <a-form-item v-if="sf.strategy==='ma'" label="快/慢线">
              <a-input-number v-model:value="sf.fast" :min="2" :max="250" style="width:72px" />
              <span style="margin:0 4px">/</span>
              <a-input-number v-model:value="sf.slow" :min="3" :max="250" style="width:72px" />
            </a-form-item>
            <a-form-item v-if="sf.strategy==='rsi'" label="周期/低/高">
              <a-input-number v-model:value="sf.rsiPeriod" :min="2" :max="100" style="width:66px" />
              <a-input-number v-model:value="sf.rsiLow" :min="1" :max="49" style="width:66px" />
              <a-input-number v-model:value="sf.rsiHigh" :min="51" :max="99" style="width:66px" />
            </a-form-item>
            <a-form-item label="止损%"><a-input-number v-model:value="sf.stopLoss" :min="0" :max="50" style="width:72px" /></a-form-item>
            <a-form-item label="起始日"><a-input v-model:value="sf.since" placeholder="可空" style="width:110px" /></a-form-item>
            <a-form-item><a-button type="primary" :loading="singleLoading" @click="runSingle">运行回测</a-button></a-form-item>
          </a-form>
          <div v-if="single" style="margin-top:12px">
            <div class="stat-row">
              <div class="stat-item"><div class="label">策略</div><div class="value" style="font-size:14px">{{ single.label }}</div></div>
              <div class="stat-item"><div class="label">累计收益</div>
                <div class="value" :class="single.stats.total_return_pct >= 0 ? 'pos' : 'neg'">{{ fmtPct(single.stats.total_return_pct) }}</div></div>
              <div class="stat-item"><div class="label">买入持有</div>
                <div class="value" :class="single.stats.buy_hold_pct >= 0 ? 'pos' : 'neg'">{{ fmtPct(single.stats.buy_hold_pct) }}</div></div>
              <div class="stat-item"><div class="label">超额</div>
                <div class="value" :class="single.stats.excess_pct >= 0 ? 'pos' : 'neg'">{{ fmtPct(single.stats.excess_pct) }}</div></div>
              <div class="stat-item"><div class="label">最大回撤</div><div class="value neg">{{ single.stats.max_drawdown_pct }}%</div></div>
              <div class="stat-item"><div class="label">夏普</div><div class="value">{{ single.stats.sharpe != null ? single.stats.sharpe : '—' }}</div></div>
              <div class="stat-item"><div class="label">交易 / 胜率</div>
                <div class="value">{{ single.stats.n_trades }} / {{ single.stats.win_rate_pct != null ? single.stats.win_rate_pct + '%' : '—' }}</div></div>
            </div>
            <div ref="singleChartRef" style="width:100%;height:240px"></div>
            <a-table :dataSource="single.trades" :columns="tradeCols" rowKey="entry_date" size="small"
                     :pagination="{ pageSize: 10 }" style="margin-top:8px">
              <template #bodyCell="{ column, record }">
                <template v-if="column.key === 'ep'">{{ fmt(record.entry_price) }}</template>
                <template v-else-if="column.key === 'xp'">{{ record.exit_price != null ? fmt(record.exit_price) : '—' }}</template>
                <template v-else-if="column.key === 'xd'">{{ record.exit_date || '（持仓中）' }}</template>
                <template v-else-if="column.key === 'rt'">
                  <span :style="{ color: record.ret_pct >= 0 ? '#cf1322' : '#389e0d' }">{{ fmtPct(record.ret_pct) }}</span>
                </template>
                <template v-else-if="column.key === 'rs'">{{ ({ stop: '止损', signal: '信号', open: '持仓' })[record.reason] || '—' }}</template>
              </template>
            </a-table>
          </div>
          <a-empty v-else-if="!singleLoading" description="输入标的代码并运行（如 600519.SH）" />
        </a-card>
      </div>`,
    setup() {
      const s = ref({ total: {}, by_direction: {}, by_confidence: {}, by_market: {} });
      const loading = ref(true);
      const statCols = [
        { title: '分类', dataIndex: 'key', key: 'key' },
        { title: '样本', dataIndex: 'n', key: 'n' },
        { title: '命中', dataIndex: 'hit', key: 'hit' },
        { title: '命中率', dataIndex: 'rate', key: 'rate' },
        { title: '平均实际涨跌', dataIndex: 'avg_pct', key: 'pct' },
      ];
      const toRows = (obj) => Object.entries(obj || {}).map(([k, v]) => ({ key: k, ...v }));
      const dirRows = computed(() => toRows(s.value.by_direction));
      const confRows = computed(() => toRows(s.value.by_confidence));
      const mktRows = computed(() => toRows(s.value.by_market));

      // ---------- 策略绩效：全池 ----------
      const btMsg = reactive({ text: '', type: 'info' });
      const pool = ref(null);
      const poolLoading = ref(false);
      const poolSince = ref('');
      const poolStop = ref(0);
      const poolChartRef = ref(null);
      let poolChart = null;

      const renderPoolChart = () => {
        if (!poolChartRef.value || !pool.value?.portfolio) return;
        if (poolChart) poolChart.dispose();
        poolChart = echarts.init(poolChartRef.value);
        const pc = pool.value.portfolio;
        const init0 = pool.value.meta.init_cash;
        const dates = pc.equity_curve.map(x => x[0]);
        const strat = pc.equity_curve.map(x => +((x[1] / init0 - 1) * 100).toFixed(2));
        const bench = pc.bench_curve.map(x => +((x[1] / init0 - 1) * 100).toFixed(2));
        const legend = ['预测跟随(等权)', '等权买入持有'];
        const series = [
          { name: '预测跟随(等权)', type: 'line', data: strat, showSymbol: false, lineStyle: { width: 2, color: '#cf1322' } },
          { name: '等权买入持有', type: 'line', data: bench, showSymbol: false, lineStyle: { width: 1.5, color: '#8c8c8c', type: 'dashed' } },
        ];
        const w = pool.value.weighted;
        if (w?.equity_curve?.length) {
          legend.push('置信度加权');
          series.push({
            name: '置信度加权', type: 'line', showSymbol: false,
            data: w.equity_curve.map(x => +((x[1] / init0 - 1) * 100).toFixed(2)),
            lineStyle: { width: 1.5, color: '#fa8c16' },
          });
        }
        poolChart.setOption({
          animation: false,
          tooltip: {
            trigger: 'axis', backgroundColor: 'rgba(255,255,255,0.96)', borderColor: '#e8e8e8',
            textStyle: { color: 'rgba(0,0,0,.85)', fontSize: 12 },
            valueFormatter: (v) => (v >= 0 ? '+' : '') + v + '%',
          },
          legend: { data: legend, top: 0 },
          grid: { left: 60, right: 20, top: 32, bottom: 44 },
          xAxis: {
            type: 'category', data: dates,
            axisLabel: { color: 'rgba(0,0,0,.45)', fontSize: 11 },
            axisLine: { lineStyle: { color: '#e0e0e0' } }, splitLine: { show: false },
          },
          yAxis: {
            type: 'value',
            axisLabel: { color: 'rgba(0,0,0,.45)', fontSize: 11, formatter: '{value}%' },
            splitLine: { lineStyle: { color: '#f5f5f5' } },
          },
          dataZoom: [
            { type: 'inside' },
            { type: 'slider', bottom: 4, height: 16, borderColor: '#e0e0e0', fillerColor: 'rgba(22,119,255,.08)' },
          ],
          series,
        });
        const onResize = () => poolChart && poolChart.resize();
        window.addEventListener('resize', onResize);
        poolChartRef.value._onResize = onResize;
      };

      async function runPool() {
        poolLoading.value = true;
        btMsg.text = '';
        try {
          const qs = new URLSearchParams({ weighted: '1', stop_loss: poolStop.value || 0 });
          // 默认起始日 2023-01-01，防止全量回测 OOM（2G 机器扛不住 2020 至今全部数据）
          qs.set('since', poolSince.value.trim() || '2023-01-01');
          pool.value = await api.get(apiUrl('backtest/pool?' + qs));
          await nextTick();
          renderPoolChart();
        } catch (e) {
          pool.value = null;
          btMsg.text = e.message || '全池回测失败';
          btMsg.type = 'error';
        }
        poolLoading.value = false;
      }

      const dirFwdCols = [
        { title: '方向', dataIndex: 'key', key: 'key' },
        { title: '样本', dataIndex: 'n', key: 'n' },
        { title: '次日均', dataIndex: 'next1_avg_pct', key: 'n1' },
        { title: '次日胜率', dataIndex: 'next1_win_pct', key: 'nw' },
        { title: '5日均', dataIndex: 'next5_avg_pct', key: 'n5' },
      ];
      const dirFwdRows = computed(() => Object.entries(pool.value?.direction_stats || {}).map(([k, v]) => ({ key: k, ...v })));

      const poolCols = [
        { title: '代码', dataIndex: 'code', key: 'code', fixed: 'left', width: 90 },
        { title: '市场', dataIndex: 'market', key: 'market', width: 70 },
        { title: '预测', dataIndex: 'n_preds', key: 'np', width: 70 },
        { title: '看涨', dataIndex: 'n_bull', key: 'nb', width: 70 },
        { title: '策略', dataIndex: 'pred_return_pct', key: 'pr', width: 92 },
        { title: '买入持有', dataIndex: 'buy_hold_pct', key: 'bh', width: 92 },
        { title: '超额', dataIndex: 'excess_pct', key: 'ex', width: 92 },
        { title: '交易', dataIndex: 'n_trades', key: 'nt', width: 70 },
        { title: '胜率', dataIndex: 'win_rate', key: 'wr', width: 80 },
      ];
      const poolRows = computed(() => (pool.value?.per_stock || [])
        .map(r => ({ ...r, rowKey: r.code + '.' + r.market })));

      // ---------- 策略绩效：单标的 ----------
      const sf = reactive({ code: '', strategy: 'ma', fast: 5, slow: 20, rsiPeriod: 14, rsiLow: 30, rsiHigh: 70, since: '', stopLoss: 0 });
      const single = ref(null);
      const singleLoading = ref(false);
      const singleChartRef = ref(null);
      let singleChart = null;

      const renderSingleChart = () => {
        if (!singleChartRef.value || !single.value?.equity_curve?.length) return;
        if (singleChart) singleChart.dispose();
        singleChart = echarts.init(singleChartRef.value);
        const eq = single.value.equity_curve;
        singleChart.setOption({
          animation: false,
          tooltip: {
            trigger: 'axis', backgroundColor: 'rgba(255,255,255,0.96)', borderColor: '#e8e8e8',
            textStyle: { color: 'rgba(0,0,0,.85)', fontSize: 12 },
            valueFormatter: (v) => Number(v).toLocaleString(),
          },
          grid: { left: 84, right: 20, top: 20, bottom: 42 },
          xAxis: {
            type: 'category', data: eq.map(x => x[0]),
            axisLabel: { color: 'rgba(0,0,0,.45)', fontSize: 11 }, splitLine: { show: false },
          },
          yAxis: {
            type: 'value', scale: true,
            axisLabel: { color: 'rgba(0,0,0,.45)', fontSize: 11 },
            splitLine: { lineStyle: { color: '#f5f5f5' } },
          },
          dataZoom: [
            { type: 'inside' },
            { type: 'slider', bottom: 4, height: 16, borderColor: '#e0e0e0' },
          ],
          series: [
            { name: '资金曲线', type: 'line', data: eq.map(x => +x[1].toFixed(2)), showSymbol: false, lineStyle: { width: 2, color: '#cf1322' } },
          ],
        });
        const onResize = () => singleChart && singleChart.resize();
        window.addEventListener('resize', onResize);
        singleChartRef.value._onResize = onResize;
      };

      async function runSingle() {
        const raw = (sf.code || '').trim().toUpperCase();
        const dot = raw.indexOf('.');
        if (dot < 1) { btMsg.text = '标的格式：600519.SH / 00700.HK'; btMsg.type = 'error'; return; }
        const code = raw.slice(0, dot), market = raw.slice(dot + 1);
        if (!['SH', 'SZ', 'HK'].includes(market)) { btMsg.text = '市场需为 SH/SZ/HK'; btMsg.type = 'error'; return; }
        singleLoading.value = true;
        btMsg.text = '';
        try {
          const qs = new URLSearchParams({
            strategy: sf.strategy, fast: sf.fast, slow: sf.slow,
            rsi_period: sf.rsiPeriod, rsi_low: sf.rsiLow, rsi_high: sf.rsiHigh,
            since: sf.since.trim(), stop_loss: sf.stopLoss || 0,
          });
          single.value = await api.get(apiUrl('backtest/stock/' + market + '/' + code + '?' + qs));
          await nextTick();
          renderSingleChart();
        } catch (e) {
          single.value = null;
          btMsg.text = e.message || '回测失败';
          btMsg.type = 'error';
        }
        singleLoading.value = false;
      }

      const tradeCols = [
        { title: '开仓日', dataIndex: 'entry_date', key: 'ed' },
        { title: '平仓日', dataIndex: 'exit_date', key: 'xd' },
        { title: '开仓价', dataIndex: 'entry_price', key: 'ep' },
        { title: '平仓价', dataIndex: 'exit_price', key: 'xp' },
        { title: '收益', dataIndex: 'ret_pct', key: 'rt' },
        { title: '原因', dataIndex: 'reason', key: 'rs' },
      ];

      onMounted(async () => {
        try { s.value = await api.get(apiUrl('backtest')); } catch (e) { console.error(e); }
        loading.value = false;
      });

      onBeforeUnmount(() => {
        if (poolChart) poolChart.dispose();
        if (singleChart) singleChart.dispose();
        if (poolChartRef.value?._onResize) window.removeEventListener('resize', poolChartRef.value._onResize);
        if (singleChartRef.value?._onResize) window.removeEventListener('resize', singleChartRef.value._onResize);
      });

      return {
        s, loading, statCols, dirRows, confRows, mktRows, fmtPct, fmt,
        btMsg, pool, poolLoading, poolSince, poolStop, poolChartRef, runPool,
        dirFwdCols, dirFwdRows, poolCols, poolRows,
        sf, single, singleLoading, singleChartRef, runSingle, tradeCols,
        go: (h) => { window.location.hash = h; },
      };
    },
  };

  // ---------- 加自选弹窗（股票池 / 个股详情共用，PRD §6.2.2：添加时选分组）----------
  const AddWatchModal = {
    props: ['open', 'code', 'market', 'name'],
    emits: ['update:open', 'added'],
    template: `
      <a-modal :open="open" title="添加自选" :confirm-loading="saving"
               @ok="submit" @cancel="$emit('update:open', false)">
        <p style="margin-bottom:12px">
          <b>{{ name || code }}</b>
          <span class="mono" style="color:rgba(0,0,0,.45);margin-left:6px">{{ code }}.{{ market }}</span>
        </p>
        <a-form layout="vertical">
          <a-form-item label="加入分组（可多选，D8：一个标的可属多个分组）">
            <a-checkbox-group v-model:value="gids" :options="groupOpts" />
          </a-form-item>
          <a-form-item label="备注（可选）">
            <a-input v-model:value="note" placeholder="如：长期跟踪 / 财报前观察" :maxlength="255" />
          </a-form-item>
        </a-form>
        <a-alert v-if="err" type="error" :message="err" show-icon style="margin-top:4px" />
      </a-modal>`,
    setup(props, { emit }) {
      const gids = ref([]);
      const note = ref('');
      const groups = ref([]);
      const saving = ref(false);
      const err = ref('');
      const groupOpts = computed(() => groups.value.map(g => ({ label: g.name, value: g.id })));
      watch(() => props.open, async (v) => {
        if (!v) return;
        err.value = ''; note.value = '';
        try {
          const d = await api.get(apiUrl('groups'));
          groups.value = d.items || [];
          const def = groups.value.find(g => g.is_default);
          gids.value = def ? [def.id] : [];
        } catch (e) { err.value = e.message; }
      });
      async function submit() {
        saving.value = true; err.value = '';
        try {
          const r = await api.post(apiUrl('watchlist'), {
            code: props.code, market: props.market, name: props.name || '',
            group_ids: gids.value, note: note.value || undefined,
          });
          emit('added', r);
          emit('update:open', false);
        } catch (e) { err.value = e.message; }
        saving.value = false;
      }
      return { gids, note, groupOpts, saving, err, submit };
    },
  };

  // ---------- 自选池（PRD §6.2：实时行情 + 多分组 + 5s 刷新）----------
  const Watchlist = {
    components: { KlinePanel },
    props: ['groupId'],
    template: `
      <div>
        <a-card size="small">
          <template #title>
            <span class="sec-title">自选池</span>
            <span class="sec-sub" v-if="fetchedAt">数据更新于 {{ fetchedAt }}</span>
            <a-tag v-if="isStale" color="warning" style="margin-left:8px">行情降级（上一份快照）</a-tag>
            <a-tag v-else-if="trading === false" color="default" style="margin-left:8px">非交易时段 · 30s 降频</a-tag>
          </template>
          <template #extra>
            <span style="font-size:12px;color:rgba(0,0,0,.45);margin-right:8px" v-if="autoRefresh && countdown > 0">{{ countdown }}s 后刷新</span>
            <a-switch v-model:checked="autoRefresh" size="small" checked-children="自动刷新" un-checked-children="已暂停" />
            <a-button size="small" style="margin-left:8px" :loading="loading" @click="load">刷新</a-button>
          </template>

          <a-alert v-if="msg.text" :type="msg.type" :message="msg.text" show-icon closable
                   style="margin-bottom:10px" @close="msg.text=''" />

          <div class="flt-bar">
            <a-select v-model:value="fltGroup" size="small" style="width:150px" @change="load">
              <a-select-option :value="0">全部分组</a-select-option>
              <a-select-option v-for="g in groups" :key="g.id" :value="g.id">{{ g.name }}（{{ g.count }}）</a-select-option>
            </a-select>
            <template v-if="selected.length">
              <a-popconfirm :title="'删除 ' + selected.length + ' 条自选？（从所有分组移除）'" @confirm="batch('delete')">
                <a-button size="small" danger>批量删除（{{ selected.length }}）</a-button>
              </a-popconfirm>
              <a-dropdown>
                <a-button size="small">加入分组</a-button>
                <template #overlay>
                  <a-menu @click="({key}) => batch('add_to_group', Number(key))">
                    <a-menu-item v-for="g in groups" :key="g.id">{{ g.name }}</a-menu-item>
                  </a-menu>
                </template>
              </a-dropdown>
              <a-dropdown>
                <a-button size="small">移出分组</a-button>
                <template #overlay>
                  <a-menu @click="({key}) => batch('remove_from_group', Number(key))">
                    <a-menu-item v-for="g in groups" :key="g.id">{{ g.name }}</a-menu-item>
                  </a-menu>
                </template>
              </a-dropdown>
            </template>
            <span class="flt-sum">共 {{ items.length }} 只 · 涨速无可靠数据源（如实标缺口）· 52周高低为前复权口径（与现价可比，悬停单元格看来源）· 量比/5日20日涨幅为库内日线 T-1 口径</span>
          </div>

          <a-table :dataSource="items" :columns="cols" size="small" :loading="loading" rowKey="id"
                   :pagination="false" :rowSelection="{ selectedRowKeys: selected, onChange: (k) => selected = k }"
                   :scroll="{ x: 1750 }" @change="onSort">
            <template #bodyCell="{ column, record }">
              <template v-if="column.key === 'name'">
                <a class="link mono" @click.stop="openKline(record)">{{ record.code }}</a>
                <span style="margin-left:6px">{{ record.name || '—' }}</span>
                <a-tag :color="record.market === 'HK' ? 'purple' : record.market === 'US' ? 'geekblue' : 'blue'" style="margin-left:4px">{{ record.market }}</a-tag>
              </template>
              <template v-else-if="column.key === 'price'">
                <span :class="pctCls(record.change_pct)" style="font-weight:600">{{ fmt(record.price, 2) }}</span>
                <span v-if="!record.has_quote" style="color:rgba(0,0,0,.35);font-size:11px">（无行情）</span>
              </template>
              <template v-else-if="column.key === 'change_pct'">
                <span :class="pctCls(record.change_pct)">{{ fmtPct(record.change_pct) }}</span>
                <div class="bt-sub" :class="pctCls(record.change)">{{ fmt(record.change, 2) }}</div>
              </template>
              <template v-else-if="column.key === 'w52_high' || column.key === 'w52_low' || column.key === 'pos_52w'">
                <a-tooltip :title="w52Tip(record)"><span>{{ fmt(record[column.key], 2) }}</span></a-tooltip>
              </template>
              <template v-else-if="column.key === 'groups'">
                <a-tag v-for="gid in record.group_ids" :key="gid" style="margin-bottom:2px">{{ groupName(gid) }}</a-tag>
              </template>
              <template v-else-if="column.key === 'pred'">
                <template v-if="record.pred_direction">
                  <a-tag :color="dirTag(record.pred_direction)">{{ record.pred_direction }}</a-tag>
                  <span class="bt-sub">{{ fmt(record.pred_score, 1) }} 分 · {{ record.pred_confidence || '—' }}</span>
                </template>
                <span v-else style="color:rgba(0,0,0,.25)">不在当期池</span>
              </template>
              <template v-else-if="column.key === 'note'">
                <a-input v-if="noteEdit.id === record.id" v-model:value="noteEdit.text" size="small"
                         style="width:130px" @pressEnter="saveNote(record)" @blur="saveNote(record)" />
                <a v-else @click.stop="noteEdit.id = record.id; noteEdit.text = record.note || ''"
                   :style="{ color: record.note ? 'inherit' : 'rgba(0,0,0,.25)' }">{{ record.note || '添加备注' }}</a>
              </template>
              <template v-else-if="column.key === 'act'">
                <a @click.stop="openKline(record)">K线</a>
                <a-divider type="vertical" />
                <a @click.stop="go('#/stock/' + record.market + '/' + record.code)">详情</a>
                <a-divider type="vertical" />
                <a-popconfirm title="删除该自选？（从所有分组移除）" @confirm="delOne(record)">
                  <a style="color:#cf1322" @click.stop>删除</a>
                </a-popconfirm>
              </template>
            </template>
          </a-table>
          <div v-if="!loading && !items.length" class="empty-tip">
            自选池为空 —— 到「股票池」TAB 搜索标的后点「加自选」，或在个股详情页添加。
          </div>
        </a-card>

        <a-drawer v-model:open="drawer.open" :width="920" :title="drawer.title" destroyOnClose>
          <KlinePanel v-if="drawer.open" :market="drawer.market" :code="drawer.code" :height="520" />
        </a-drawer>
      </div>`,
    setup(props) {
      const items = ref([]);
      const groups = ref([]);
      const loading = ref(false);
      const fltGroup = ref(props.groupId ? Number(props.groupId) : 0);
      const selected = ref([]);
      const autoRefresh = ref(true);
      const countdown = ref(0);
      const fetchedAt = ref('');
      const isStale = ref(false);
      const trading = ref(null);
      const nextSec = ref(5);
      const msg = reactive({ text: '', type: 'info' });
      const noteEdit = reactive({ id: null, text: '' });
      const sortState = reactive({ key: '', order: '' });
      let timer = null;

      const pctCls = (v) => (v == null ? '' : v > 0 ? 'c-up' : v < 0 ? 'c-down' : 'c-flat');
      const numCol = (title, key, w, digits = 2, sorter = true) => ({
        title, dataIndex: key, key, width: w, sorter,
        customRender: ({ text }) => fmt(text, digits),
      });
      const cols = [
        { title: '代码/名称', key: 'name', width: 210, fixed: 'left' },
        { title: '现价', key: 'price', width: 100 },
        { title: '涨跌幅', key: 'change_pct', width: 100, sorter: true },
        numCol('涨速%', 'speed', 80),
        numCol('今开', 'open', 90),
        numCol('最高', 'high', 90),
        numCol('最低', 'low', 90),
        numCol('昨收', 'prev_close', 90),
        numCol('振幅%', 'amplitude', 85),
        numCol('成交量(手)', 'volume', 110, 0),
        numCol('成交额(万)', 'amount_wan', 110, 0),
        numCol('换手%', 'turnover', 85),
        numCol('量比(5/20)', 'vol_ratio', 100),
        numCol('流通市值(亿)', 'mcap_float_yi', 115),
        numCol('总市值(亿)', 'mcap_yi', 105),
        numCol('PE(TTM)', 'pe_ttm', 90),
        numCol('PB', 'pb', 75),
        // 52 周三列同源同口径（前复权），缺口时后端给 null → 显示 —，不拿后复权值顶替
        numCol('52周高', 'w52_high', 95),
        numCol('52周低', 'w52_low', 95),
        numCol('52周位置%', 'pos_52w', 105),
        numCol('5日%', 'chg_5d', 85),
        numCol('20日%', 'chg_20d', 85),
        { title: '预测联动', key: 'pred', width: 150 },
        { title: '分组', key: 'groups', width: 150 },
        { title: '备注', key: 'note', width: 150 },
        { title: '操作', key: 'act', width: 150, fixed: 'right' },
      ];

      const groupName = (gid) => (groups.value.find(g => g.id === gid) || {}).name || ('#' + gid);

      // 52 周三列 tooltip：标注前复权口径 + 真实来源（A 股东财 f174/f175，港/美股腾讯快照）；
      // 缺口时如实说"无数据"，绝不暗示有后复权兜底值
      const w52Tip = (r) => {
        if (r.w52_high == null && r.w52_low == null)
          return '52周高低暂无数据（无可靠前复权来源，如实标缺口，不用后复权值顶替）';
        const src = r.w52_source || '未知来源';
        return `前复权口径（与现价可比）· 来源：${src}`;
      };

      async function load() {
        loading.value = true;
        try {
          const qs = fltGroup.value ? '?group_id=' + fltGroup.value : '';
          const d = await api.get(apiUrl('watchlist' + qs));
          items.value = d.items || [];
          groups.value = d.groups || [];
          fetchedAt.value = d.fetched_at || '';
          isStale.value = !!d.is_stale;
          trading.value = d.trading;
          nextSec.value = d.next_refresh_sec || 5;
          applySort();
        } catch (e) { msg.text = e.message || '自选池加载失败'; msg.type = 'error'; }
        loading.value = false;
        countdown.value = nextSec.value;
      }

      // 轻量轮询：只拉价格类字段合并进表格（不重拉 43 字段全量，PRD §6.2.4）
      async function poll() {
        try {
          const d = await api.get(apiUrl('watchlist/quotes'));
          const map = {};
          (d.items || []).forEach(x => { map[x.id] = x; });
          items.value = items.value.map(it => map[it.id] ? { ...it, ...map[it.id] } : it);
          fetchedAt.value = d.fetched_at || fetchedAt.value;
          isStale.value = !!d.is_stale;
          trading.value = d.trading;
          nextSec.value = d.next_refresh_sec || 5;
          applySort();
        } catch (e) { /* 轮询失败静默，下一轮再试；全量 load 会显式报错 */ }
        countdown.value = nextSec.value;
      }

      function applySort() {
        if (!sortState.key) return;
        const k = sortState.key, desc = sortState.order === 'descend';
        items.value = [...items.value].sort((a, b) => {
          const x = a[k], y = b[k];
          if (x == null && y == null) return 0;
          if (x == null) return 1;
          if (y == null) return -1;
          return desc ? y - x : x - y;
        });
      }
      function onSort(_pg, _f, sorter) {
        sortState.key = sorter && sorter.order ? sorter.columnKey : '';
        sortState.order = sorter ? sorter.order : '';
        applySort();
      }

      // 5s 轮询 + 倒计时；非交易时段后端给 next_refresh_sec=30 自动降频
      function startTimer() {
        stopTimer();
        timer = setInterval(() => {
          if (!autoRefresh.value) return;
          countdown.value -= 1;
          if (countdown.value <= 0) poll();
        }, 1000);
      }
      function stopTimer() { if (timer) { clearInterval(timer); timer = null; } }

      async function batch(action, groupId) {
        try {
          const r = await api.post(apiUrl('watchlist/batch'),
            { action, ids: selected.value, group_id: groupId });
          msg.text = r.message || '操作完成'; msg.type = 'success';
          selected.value = [];
          await load();
        } catch (e) { msg.text = e.message; msg.type = 'error'; }
      }
      async function delOne(rec) {
        try {
          await api.del(apiUrl('watchlist/' + rec.id));
          msg.text = '已删除 ' + (rec.name || rec.code); msg.type = 'success';
          await load();
        } catch (e) { msg.text = e.message; msg.type = 'error'; }
      }
      async function saveNote(rec) {
        const text = noteEdit.text;
        noteEdit.id = null;
        if (text === (rec.note || '')) return;
        try {
          await api.patch(apiUrl('watchlist/' + rec.id), { note: text });
          rec.note = text;
        } catch (e) { msg.text = e.message; msg.type = 'error'; }
      }

      const drawer = reactive({ open: false, market: '', code: '', title: '' });
      function openKline(rec) {
        drawer.market = rec.market; drawer.code = rec.code;
        drawer.title = (rec.name || '') + ' ' + rec.code + '.' + rec.market;
        drawer.open = true;
      }

      onMounted(() => { load(); startTimer(); });
      onBeforeUnmount(stopTimer);
      watch(() => props.groupId, (v) => { fltGroup.value = v ? Number(v) : 0; load(); });

      return {
        items, groups, loading, fltGroup, selected, autoRefresh, countdown,
        fetchedAt, isStale, trading, msg, noteEdit, cols, pctCls, fmt, fmtPct,
        dirTag, groupName, w52Tip, load, batch, delOne, saveNote, onSort,
        drawer, openKline,
        go: (h) => { window.location.hash = h; },
      };
    },
  };

  // ---------- 自定义分组（PRD §6.4：新建/重命名/排序/删除 + 组内个股）----------
  const Groups = {
    components: { Watchlist },
    template: `
      <div>
        <a-card size="small">
          <template #title>
            <span class="sec-title">自定义分组</span>
            <span class="sec-sub">一个标的可属多个分组（D8）；删除分组只解除关联，不删自选记录</span>
          </template>
          <template #extra>
            <a-input v-model:value="newName" size="small" placeholder="新分组名" style="width:150px" @pressEnter="create" />
            <a-button size="small" type="primary" style="margin-left:6px" :loading="creating" @click="create">新建分组</a-button>
          </template>

          <a-alert v-if="msg.text" :type="msg.type" :message="msg.text" show-icon closable
                   style="margin-bottom:10px" @close="msg.text=''" />

          <!-- antd-vue 4.x 的 Table 只认扁平 expandedRowKeys/onExpand，
               不认 React 风格的 :expandable="{...}" 对象（会被当 attr 丢弃，展开行渲染为空） -->
          <a-table :dataSource="groups" :columns="cols" rowKey="id" size="small" :pagination="false"
                   :expandedRowKeys="expanded" @expand="(ex, rec) => toggle(rec, ex)">
            <template #bodyCell="{ column, record }">
              <template v-if="column.key === 'name'">
                <a-input v-if="editId === record.id" v-model:value="editName" size="small" style="width:160px"
                         @pressEnter="rename(record)" />
                <template v-else>
                  <a class="link" @click="toggle(record, !expanded.includes(record.id))">{{ record.name }}</a>
                  <a-tag v-if="record.is_default" color="blue" style="margin-left:6px">默认</a-tag>
                </template>
              </template>
              <template v-else-if="column.key === 'act'">
                <a v-if="editId === record.id" @click="rename(record)">保存</a>
                <a v-else @click="editId = record.id; editName = record.name">重命名</a>
                <a-divider type="vertical" />
                <a @click="move(record, -1)">上移</a>
                <a-divider type="vertical" />
                <a @click="move(record, 1)">下移</a>
                <template v-if="!record.is_default">
                  <a-divider type="vertical" />
                  <a-popconfirm :title="'删除分组「' + record.name + '」？组内 ' + record.count + ' 条自选保留，无组标的回落默认分组'"
                                @confirm="remove(record)">
                    <a style="color:#cf1322">删除</a>
                  </a-popconfirm>
                </template>
              </template>
            </template>
            <template #expandedRowRender="{ record }">
              <Watchlist v-if="expanded.includes(record.id)" :groupId="record.id" />
              <div v-if="expanded.includes(record.id) && !record.count" class="empty-tip">
                空分组 —— 到「股票池」添加个股时勾选本分组，或在自选池批量「加入分组」。
              </div>
            </template>
          </a-table>
        </a-card>
      </div>`,
    setup() {
      const groups = ref([]);
      const newName = ref('');
      const creating = ref(false);
      const editId = ref(null);
      const editName = ref('');
      const expanded = ref([]);
      const msg = reactive({ text: '', type: 'info' });
      const cols = [
        { title: '分组名', key: 'name' },
        { title: '个股数', dataIndex: 'count', key: 'count', width: 90 },
        { title: '排序', dataIndex: 'sort_order', key: 'sort', width: 70 },
        { title: '操作', key: 'act', width: 260 },
      ];
      async function load() {
        try {
          const d = await api.get(apiUrl('groups'));
          groups.value = d.items || [];
        } catch (e) { msg.text = e.message; msg.type = 'error'; }
      }
      function toggle(rec, ex) {
        expanded.value = ex ? [...expanded.value, rec.id] : expanded.value.filter(x => x !== rec.id);
      }
      async function create() {
        if (!newName.value.trim()) return;
        creating.value = true;
        try {
          const r = await api.post(apiUrl('groups'), { name: newName.value.trim() });
          msg.text = r.message; msg.type = 'success';
          newName.value = '';
          await load();
        } catch (e) { msg.text = e.message; msg.type = 'error'; }
        creating.value = false;
      }
      async function rename(rec) {
        try {
          await api.patch(apiUrl('groups/' + rec.id), { name: editName.value.trim() });
          editId.value = null;
          await load();
        } catch (e) { msg.text = e.message; msg.type = 'error'; }
      }
      async function move(rec, dir) {
        // 与相邻非默认组交换 sort_order（默认组恒置顶，不参与）
        const movable = groups.value.filter(g => !g.is_default);
        const idx = movable.findIndex(g => g.id === rec.id);
        const other = movable[idx + dir];
        if (!other) return;
        try {
          await api.patch(apiUrl('groups/' + rec.id), { sort_order: other.sort_order });
          await api.patch(apiUrl('groups/' + other.id), { sort_order: rec.sort_order });
          await load();
        } catch (e) { msg.text = e.message; msg.type = 'error'; }
      }
      async function remove(rec) {
        try {
          const r = await api.del(apiUrl('groups/' + rec.id));
          msg.text = r.message; msg.type = 'success';
          expanded.value = expanded.value.filter(x => x !== rec.id);
          await load();
        } catch (e) { msg.text = e.message; msg.type = 'error'; }
      }
      onMounted(load);
      return { groups, newName, creating, editId, editName, expanded, msg, cols,
               load, toggle, create, rename, move, remove };
    },
  };

  // ---------- 股票池（PRD §6.1 三 TAB：自选池 / 股票池 / 自定义分组，TAB 写入 URL）----------
  const Pool = {
    components: { KlinePanel, Watchlist, Groups, AddWatchModal },
    props: ['params'],
    template: `
      <div>
        <h2 class="page-title">股票池</h2>
        <p class="page-desc">自选池（实时行情 + 多分组）/ 股票池（全量主数据搜索）/ 自定义分组。TAB 状态写入 URL，刷新与分享保持。</p>

        <a-tabs v-model:activeKey="topTab" @change="onTopTab" style="margin-bottom:4px">
          <a-tab-pane key="watch" tab="自选池" />
          <a-tab-pane key="pool" tab="股票池" />
          <a-tab-pane key="groups" tab="自定义分组" />
        </a-tabs>

        <Watchlist v-if="topTab === 'watch'" />
        <Groups v-else-if="topTab === 'groups'" />

        <a-card v-show="topTab === 'pool'" size="small">
          <template #title>
            <span class="sec-title">标的列表</span>
            <span class="sec-sub" v-if="syncAt">主数据同步于 {{ syncAt }}</span>
            <a-tag v-if="syncing" color="processing" style="margin-left:8px">同步中…</a-tag>
          </template>
          <template #extra>
            <a-button size="small" :loading="syncing" @click="doSync">同步主数据</a-button>
          </template>

          <a-alert v-if="msg.text" :type="msg.type" :message="msg.text" show-icon closable
                   style="margin-bottom:10px" @close="msg.text=''" />

          <div class="flt-bar">
            <a-radio-group v-model:value="tab" size="small" button-style="solid" @change="onTab">
              <a-radio-button value="hot">热门</a-radio-button>
              <a-radio-button value="all">全部</a-radio-button>
            </a-radio-group>
            <a-select v-model:value="market" size="small" style="width:110px" @change="applyFlt">
              <a-select-option value="">全部市场</a-select-option>
              <a-select-option value="a">A股（含北交所）</a-select-option>
              <a-select-option value="hk">港股</a-select-option>
              <a-select-option value="us">美股</a-select-option>
            </a-select>
            <a-input-search v-model:value="q" placeholder="代码 / 名称 / 拼音首字母 / 行业，如 600519、茅台、GZMT"
                            size="small" style="width:320px" allow-clear
                            @search="onSearch" @change="onQChange" />
            <a-checkbox v-model:checked="showAllStatus" size="small" @change="applyFlt">含停牌/退市</a-checkbox>
            <span class="flt-sum">
              共 {{ total }} 条<template v-if="truncated">（命中过多，仅显示前 {{ total }}+ 条，请细化关键词）</template>
            </span>
          </div>

          <a-table :dataSource="items" :columns="cols" size="small" :loading="loading"
                   :rowKey="rowKey" :pagination="pager" :customRow="rowClick" @change="onTableChange">
            <template #bodyCell="{ column, record }">
              <template v-if="column.key === 'name'">
                <a class="link mono" @click.stop="openKline(record)">{{ record.code }}</a>
                <span style="margin-left:6px">{{ record.name || '—' }}</span>
                <a-tag v-if="record.is_st" color="warning" style="margin-left:4px">ST</a-tag>
              </template>
              <template v-else-if="column.key === 'market'">
                <a-tag :color="record.market === 'HK' ? 'purple' : record.market === 'US' ? 'geekblue' : 'blue'">{{ record.market }}</a-tag>
              </template>
              <template v-else-if="column.key === 'hot'">
                <template v-if="record.is_hot">
                  <a-tag color="red">热{{ record.hot_rank != null && record.hot_rank < 9999 ? ' #' + record.hot_rank : '' }}</a-tag>
                  <span class="hot-src" :title="record.hot_source || ''">{{ record.hot_source || '' }}</span>
                </template>
                <span v-else style="color:rgba(0,0,0,.25)">—</span>
              </template>
              <template v-else-if="column.key === 'status'">
                <a-tag v-if="record.status === 'suspended'" color="orange">停牌</a-tag>
                <a-tag v-else-if="record.status === 'delisted'" color="default">退市</a-tag>
                <span v-else style="color:#389e0d;font-size:12px">在市</span>
              </template>
              <template v-else-if="column.key === 'act'">
                <a @click.stop="openKline(record)">K线</a>
                <a-divider type="vertical" />
                <a @click.stop="go('#/stock/' + record.market + '/' + record.code)">详情</a>
                <a-divider type="vertical" />
                <a @click.stop="openAdd(record)">加自选</a>
              </template>
            </template>
          </a-table>
          <div v-if="hint" class="empty-tip">{{ hint }}</div>
        </a-card>

        <a-card title="主数据覆盖" size="small" style="margin-top:12px">
          <a-table :dataSource="stats" :columns="statCols" rowKey="market" size="small" :pagination="false" />
          <div v-if="lastResult" style="margin-top:8px;font-size:12px;color:rgba(0,0,0,.45)">
            最近一次手动同步：{{ lastResult.finished_at || '' }}
            <a-tag :color="lastResult.ok ? 'success' : 'error'" style="margin-left:6px">{{ lastResult.ok ? '成功' : '失败' }}</a-tag>
          </div>
        </a-card>

        <a-drawer v-model:open="drawer.open" :width="920" :title="drawer.title" destroyOnClose>
          <KlinePanel v-if="drawer.open" :market="drawer.market" :code="drawer.code" :height="520" />
          <div style="margin-top:12px">
            <a @click="go('#/stock/' + drawer.market + '/' + drawer.code)">查看个股详情 →</a>
          </div>
        </a-drawer>

        <AddWatchModal v-model:open="add.open" :code="add.code" :market="add.market" :name="add.name"
                       @added="onAdded" />
      </div>`,
    setup(props) {
      // 顶层 TAB（PRD §6.1）：#/pool/watch | #/pool/groups | #/pool（默认股票池，兼容旧链接）
      const topTab = ref(['watch', 'groups'].includes(props.params && props.params.id)
        ? props.params.id : 'pool');
      function onTopTab(key) {
        window.location.hash = key === 'pool' ? '#/pool' : '#/pool/' + key;
      }
      const add = reactive({ open: false, code: '', market: '', name: '' });
      function openAdd(rec) {
        add.code = rec.code; add.market = rec.market; add.name = rec.name || '';
        add.open = true;
      }
      function onAdded(r) {
        msg.text = (r && r.message) || '已添加自选'; msg.type = 'success';
      }
      const tab = ref('hot');
      const market = ref('');
      const q = ref('');
      const showAllStatus = ref(false);
      const items = ref([]);
      const total = ref(0);
      const truncated = ref(false);
      const hint = ref('');
      const loading = ref(false);
      const page = ref(1);
      const pageSize = ref(20);
      const sort = ref('code');
      const order = ref('asc');
      const syncAt = ref('');
      const syncing = ref(false);
      const stats = ref([]);
      const lastResult = ref(null);
      const msg = reactive({ text: '', type: 'info' });
      let qTimer = null;
      let syncTimer = null;

      const cols = [
        { title: '代码/名称', key: 'name', width: 220 },
        { title: '市场', key: 'market', width: 80 },
        { title: '行业', dataIndex: 'industry', key: 'industry', ellipsis: true,
          customRender: ({ text }) => text || '—' },
        { title: '热度', key: 'hot', width: 170 },
        { title: '状态', key: 'status', width: 80 },
        { title: '操作', key: 'act', width: 110 },
      ];
      const statCols = [
        { title: '市场', dataIndex: 'market', key: 'market' },
        { title: '总数', dataIndex: 'total', key: 'total' },
        { title: '在市', dataIndex: 'active', key: 'active' },
        { title: '停牌', dataIndex: 'suspended', key: 'suspended' },
        { title: '退市', dataIndex: 'delisted', key: 'delisted' },
        { title: '热点', dataIndex: 'hot', key: 'hot' },
        { title: 'ST', dataIndex: 'st', key: 'st' },
        { title: '拼音覆盖', dataIndex: 'with_pinyin', key: 'py' },
        { title: '最近同步', dataIndex: 'last_sync', key: 'sync',
          customRender: ({ text }) => text || '—' },
      ];
      const rowKey = (r) => r.market + '/' + r.code;
      const pager = computed(() => ({
        current: page.value, pageSize: pageSize.value, total: total.value,
        showSizeChanger: true, pageSizeOptions: ['20', '50', '100'],
        showTotal: (t) => '共 ' + t + ' 条',
        // 搜索模式后端不分页（命中截断探测），隐藏分页避免"翻页无效"的错觉
        disabled: !!q.value.trim(),
      }));

      async function load() {
        loading.value = true;
        hint.value = '';
        try {
          const qs = new URLSearchParams({
            market: market.value, page: String(page.value), page_size: String(pageSize.value),
            sort: sort.value, order: order.value,
            status: showAllStatus.value ? 'all' : 'active',
          });
          const kw = q.value.trim();
          if (kw) qs.set('q', kw);
          else if (tab.value === 'hot') qs.set('hot', '1');
          const d = await api.get(apiUrl('pool/stocks?' + qs));
          items.value = d.items || [];
          total.value = d.total || 0;
          truncated.value = !!d.truncated;
          hint.value = d.hint || '';
          syncAt.value = d.sync_at || '';
          syncing.value = !!d.syncing;
        } catch (e) {
          msg.text = e.message || '股票池查询失败'; msg.type = 'error';
          items.value = []; total.value = 0;
        }
        loading.value = false;
      }

      async function loadStats() {
        try {
          const d = await api.get(apiUrl('pool/stats'));
          stats.value = d.markets || [];
          syncAt.value = d.sync_at || syncAt.value;
          syncing.value = !!d.syncing;
          lastResult.value = d.last_result || null;
        } catch (e) { console.error(e); }
      }

      function applyFlt() { page.value = 1; load(); }
      function onTab() { q.value = ''; applyFlt(); }
      function onSearch() { page.value = 1; load(); }
      function onQChange() {
        // 边打字边搜（300ms 防抖）；清空时立即回到列表
        if (qTimer) clearTimeout(qTimer);
        qTimer = setTimeout(() => { page.value = 1; load(); }, q.value.trim() ? 300 : 0);
      }
      function onTableChange(pg, _f, sorter) {
        if (pg && pg.current) page.value = pg.current;
        if (pg && pg.pageSize) pageSize.value = pg.pageSize;
        if (sorter && sorter.columnKey) {
          sort.value = sorter.columnKey === 'name' ? 'code' : sorter.columnKey;
          order.value = sorter.order === 'descend' ? 'desc' : 'asc';
        }
        load();
      }

      async function doSync() {
        msg.text = '';
        try {
          const r = await api.post(apiUrl('pool/sync'), { markets: 'A,HK' });
          msg.text = r.message || '同步已启动'; msg.type = 'info';
          syncing.value = true;
          // 同步约 50s：每 10s 查一次状态，完成后刷新列表
          if (syncTimer) clearInterval(syncTimer);
          syncTimer = setInterval(async () => {
            await loadStats();
            if (!syncing.value) {
              clearInterval(syncTimer); syncTimer = null;
              load();
            }
          }, 10000);
        } catch (e) { msg.text = e.message || '同步触发失败'; msg.type = 'error'; }
      }

      const drawer = reactive({ open: false, market: '', code: '', title: '' });
      function openKline(rec) {
        drawer.market = rec.market; drawer.code = rec.code;
        drawer.title = (rec.name || '') + ' ' + rec.code + '.' + rec.market;
        drawer.open = true;
      }
      const rowClick = (record) => ({ onClick: () => openKline(record) });

      onMounted(() => { load(); loadStats(); });
      onBeforeUnmount(() => {
        if (qTimer) clearTimeout(qTimer);
        if (syncTimer) clearInterval(syncTimer);
      });

      return {
        topTab, onTopTab, add, openAdd, onAdded,
        tab, market, q, showAllStatus, items, total, truncated, hint, loading,
        syncAt, syncing, stats, lastResult, msg, cols, statCols, rowKey, pager,
        applyFlt, onTab, onSearch, onQChange, onTableChange, doSync,
        drawer, openKline, rowClick,
        go: (h) => { window.location.hash = h; },
      };
    },
  };

  // ---------- 回测任务（M3 异步：建任务 → worker → 结果持久化 → 对比）----------
  const BT_STATUS = {
    pending:   { label: '排队中', color: 'default' },
    running:   { label: '执行中', color: 'processing' },
    succeeded: { label: '成功',   color: 'success' },
    failed:    { label: '失败',   color: 'error' },
  };
  const BT_STRATEGY = { ma: '双均线', rsi: 'RSI 均值回归', pred: '预测跟随' };
  const btPctCls = (v) => (v == null ? '' : v > 0 ? 'c-up' : v < 0 ? 'c-down' : '');
  const btPctStr = (v) => (v == null ? '—' : (v > 0 ? '+' : '') + Number(v).toFixed(2) + '%');

  const BacktestTasks = {
    template: `
      <div>
        <h2 class="page-title">回测任务</h2>
        <p class="page-desc">异步执行：提交后由 worker 消费，参数快照 / 净值曲线 / 交易明细全部落库，可回溯、可横向对比（2–5 组）。</p>

        <a-card size="small">
          <template #title>
            <span class="sec-title">任务列表</span>
            <span class="sec-sub">勾选 2–5 个「成功」任务可对比</span>
          </template>
          <template #extra>
            <a-button size="small" type="primary" @click="openCreate">新建回测</a-button>
            <a-button size="small" style="margin-left:8px" :disabled="selected.length < 2 || selected.length > 5"
                      @click="doCompare">对比所选（{{ selected.length }}）</a-button>
            <a-button size="small" style="margin-left:8px" @click="go('#/backtest/indicators')">指标管理</a-button>
            <a-button size="small" style="margin-left:8px" :loading="loading" @click="load">刷新</a-button>
          </template>

          <a-alert v-if="msg.text" :type="msg.type" :message="msg.text" show-icon closable
                   style="margin-bottom:10px" @close="msg.text=''" />

          <div class="flt-bar">
            <a-select v-model:value="fltStatus" size="small" style="width:120px" @change="applyFlt">
              <a-select-option value="">全部状态</a-select-option>
              <a-select-option value="pending">排队中</a-select-option>
              <a-select-option value="running">执行中</a-select-option>
              <a-select-option value="succeeded">成功</a-select-option>
              <a-select-option value="failed">失败</a-select-option>
            </a-select>
            <a-select v-model:value="fltType" size="small" style="width:120px" @change="applyFlt">
              <a-select-option value="">全部类型</a-select-option>
              <a-select-option value="single">单标的</a-select-option>
              <a-select-option value="pool">全池</a-select-option>
            </a-select>
            <span class="flt-sum">共 {{ total }} 个任务 · 有任务执行中时每 5s 自动刷新</span>
          </div>

          <a-table :dataSource="items" :columns="cols" size="small" :loading="loading" rowKey="id"
                   :pagination="pager" :rowSelection="rowSelection" @change="onTableChange">
            <template #bodyCell="{ column, record }">
              <template v-if="column.key === 'name'">
                <a class="link" @click="go('#/bt/' + record.id)">{{ record.name }}</a>
                <div class="bt-sub">#{{ record.id }} · {{ record.created_at }}</div>
              </template>
              <template v-else-if="column.key === 'type'">
                <a-tag :color="record.type === 'pool' ? 'purple' : 'blue'">{{ record.type === 'pool' ? '全池' : '单标的' }}</a-tag>
                <span style="font-size:12px;color:rgba(0,0,0,.55)">{{ strategyLabel(record) }}</span>
              </template>
              <template v-else-if="column.key === 'status'">
                <a-tag :color="(BT_STATUS[record.status] || {}).color">{{ (BT_STATUS[record.status] || {}).label || record.status }}</a-tag>
                <a-progress v-if="record.status === 'running'" :percent="Math.round(record.progress || 0)" size="small" style="width:90px" />
                <a-tooltip v-if="record.status === 'failed' && record.error" :title="record.error">
                  <span class="bt-err">{{ shortErr(record.error) }}</span>
                </a-tooltip>
              </template>
              <template v-else-if="column.key === 'ret'">
                <span :class="btPctCls(record.total_return_pct)">{{ btPctStr(record.total_return_pct) }}</span>
              </template>
              <template v-else-if="column.key === 'dd'">
                <span class="c-down">{{ record.max_drawdown_pct != null ? record.max_drawdown_pct + '%' : '—' }}</span>
              </template>
              <template v-else-if="column.key === 'sharpe'">{{ record.sharpe != null ? record.sharpe : '—' }}</template>
              <template v-else-if="column.key === 'dur'">{{ record.duration_sec != null ? record.duration_sec + 's' : '—' }}</template>
              <template v-else-if="column.key === 'act'">
                <a @click="go('#/bt/' + record.id)">详情</a>
                <a-divider type="vertical" />
                <a-popconfirm v-if="record.status !== 'running'" title="删除该回测及其全部结果？" ok-text="删除" cancel-text="取消" @confirm="doDelete(record)">
                  <a class="c-down">删除</a>
                </a-popconfirm>
                <a-tooltip v-else title="任务执行中，无法删除"><span class="bt-disabled">删除</span></a-tooltip>
              </template>
            </template>
          </a-table>
        </a-card>

        <!-- 新建任务 -->
        <a-modal v-model:open="createOpen" title="新建回测任务" :width="640" ok-text="提交任务" cancel-text="取消"
                 :confirm-loading="creating" @ok="submitCreate">
          <a-alert v-if="createErr" type="error" :message="createErr" show-icon style="margin-bottom:12px" />
          <a-form layout="vertical">
            <a-form-item label="任务名称（可空，自动生成）">
              <a-input v-model:value="form.name" placeholder="如：茅台 MA5/20 止损8%" :maxlength="120" />
            </a-form-item>
            <a-form-item label="类型">
              <a-radio-group v-model:value="form.type" button-style="solid">
                <a-radio-button value="single">单标的策略</a-radio-button>
                <a-radio-button value="pool">全池预测跟随</a-radio-button>
              </a-radio-group>
            </a-form-item>
            <template v-if="form.type === 'single'">
              <a-form-item label="标的（代码.市场，如 600519.SH / 00700.HK / 920002.BJ）">
                <a-input v-model:value="form.symbol" placeholder="600519.SH" style="width:220px" />
              </a-form-item>
              <a-form-item label="策略">
                <a-select v-model:value="form.strategy" style="width:220px">
                  <a-select-option value="ma">双均线交叉</a-select-option>
                  <a-select-option value="rsi">RSI 均值回归</a-select-option>
                  <a-select-option value="pred">三层预测跟随</a-select-option>
                </a-select>
              </a-form-item>
              <a-form-item v-if="form.strategy === 'ma'" label="快线 / 慢线（2 ≤ fast < slow ≤ 250）">
                <a-input-number v-model:value="form.fast" :min="2" :max="250" style="width:90px" />
                <span style="margin:0 6px">/</span>
                <a-input-number v-model:value="form.slow" :min="3" :max="250" style="width:90px" />
              </a-form-item>
              <a-form-item v-if="form.strategy === 'rsi'" label="RSI 周期 / 超卖 / 超买">
                <a-input-number v-model:value="form.rsiPeriod" :min="2" :max="100" style="width:80px" />
                <a-input-number v-model:value="form.rsiLow" :min="1" :max="49" style="width:80px;margin-left:6px" />
                <a-input-number v-model:value="form.rsiHigh" :min="51" :max="99" style="width:80px;margin-left:6px" />
              </a-form-item>
            </template>
            <a-form-item v-else label="全池口径">
              <span style="font-size:12px;color:rgba(0,0,0,.55)">
                predictions 覆盖的全部标的，等权组合（只给有可成交信号的标的分配资金），基准 = 同池买入持有。
              </span>
              <a-checkbox v-model:checked="form.weighted" style="margin-left:12px">附置信度加权对照</a-checkbox>
            </a-form-item>
            <a-form-item label="区间（YYYY-MM-DD，可空；全池默认 2023-01-01 起）">
              <a-input v-model:value="form.start" placeholder="起始日" style="width:140px" />
              <span style="margin:0 6px">→</span>
              <a-input v-model:value="form.end" placeholder="结束日" style="width:140px" />
            </a-form-item>
            <a-form-item label="资金与费率">
              <div style="display:flex;flex-wrap:wrap;gap:8px">
                <span>初始资金 <a-input-number v-model:value="form.cash" :min="1000" :max="10000000000" :step="100000" style="width:130px" /></span>
                <span>佣金 <a-input-number v-model:value="form.commission" :min="0" :max="0.01" :step="0.0001" style="width:90px" /></span>
                <span>印花税 <a-input-number v-model:value="form.stampTax" :min="0" :max="0.01" :step="0.0001" style="width:90px" /></span>
                <span>滑点bps <a-input-number v-model:value="form.slippage" :min="0" :max="100" style="width:80px" /></span>
                <span>止损% <a-input-number v-model:value="form.stopLoss" :min="0" :max="50" style="width:80px" /></span>
              </div>
            </a-form-item>
            <a-form-item label="指标参数版本（分析规则）">
              <a-select v-model:value="form.ivId" style="width:320px" :loading="ivLoading" allowClear
                        placeholder="默认：当前生效版本">
                <a-select-option v-for="v in ivVersions" :key="v.id" :value="v.id">
                  {{ v.version }}{{ v.is_active ? '（当前生效）' : '' }} · {{ v.created_at }}
                </a-select-option>
              </a-select>
              <div style="font-size:12px;color:rgba(0,0,0,.45);margin-top:4px">
                创建时冻结该版本与当前技术指标参数为快照，之后改参/回滚不影响本任务复现。
                <a @click="go('#/backtest/indicators')">去指标管理</a>
              </div>
            </a-form-item>
          </a-form>
        </a-modal>
      </div>`,
    setup() {
      const items = ref([]);
      const total = ref(0);
      const loading = ref(false);
      const page = ref(1);
      const pageSize = ref(20);
      const fltStatus = ref('');
      const fltType = ref('');
      const selected = ref([]);
      const msg = reactive({ text: '', type: 'info' });
      let pollTimer = null;

      const cols = [
        { title: '任务', key: 'name', width: 260 },
        { title: '类型/策略', key: 'type', width: 160 },
        { title: '状态', key: 'status', width: 190 },
        { title: '累计收益', key: 'ret', width: 100 },
        { title: '最大回撤', key: 'dd', width: 95 },
        { title: '夏普', key: 'sharpe', width: 80 },
        { title: '耗时', key: 'dur', width: 80 },
        { title: '操作', key: 'act', width: 110 },
      ];
      const pager = computed(() => ({
        current: page.value, pageSize: pageSize.value, total: total.value,
        showSizeChanger: true, pageSizeOptions: ['20', '50'],
        showTotal: (t) => '共 ' + t + ' 个',
      }));
      const rowSelection = computed(() => ({
        selectedRowKeys: selected.value,
        onChange: (keys) => { selected.value = keys; },
        getCheckboxProps: (r) => ({ disabled: r.status !== 'succeeded' }),
      }));
      const strategyLabel = (r) => r.type === 'pool' ? '预测跟随(等权)' : (BT_STRATEGY[r.strategy] || r.strategy || '—');
      const shortErr = (e) => { const s = String(e || ''); return s.length > 26 ? s.slice(0, 26) + '…' : s; };

      async function load(silent) {
        if (!silent) loading.value = true;
        try {
          const qs = new URLSearchParams({ page: String(page.value), page_size: String(pageSize.value) });
          if (fltStatus.value) qs.set('status', fltStatus.value);
          if (fltType.value) qs.set('type', fltType.value);
          const d = await api.get(apiUrl('backtest/runs?' + qs));
          items.value = d.items || [];
          total.value = d.total || 0;
          armPoll();
        } catch (e) {
          if (!silent) { msg.text = e.message || '任务列表加载失败'; msg.type = 'error'; }
        }
        if (!silent) loading.value = false;
      }
      // 有 pending/running 任务时 5s 轮询（PRD §8.2.3：前端轮询进度）
      function armPoll() {
        const active = items.value.some(r => r.status === 'pending' || r.status === 'running');
        if (active && !pollTimer) pollTimer = setInterval(() => load(true), 5000);
        if (!active && pollTimer) { clearInterval(pollTimer); pollTimer = null; }
      }
      function applyFlt() { page.value = 1; load(); }
      function onTableChange(pg) {
        if (pg && pg.current) page.value = pg.current;
        if (pg && pg.pageSize) pageSize.value = pg.pageSize;
        load();
      }

      async function doDelete(record) {
        if (record.status === 'running') { msg.text = '任务执行中，无法删除'; msg.type = 'error'; return; }
        try {
          await api.del(apiUrl('backtest/runs/' + record.id));
          selected.value = selected.value.filter(k => k !== record.id);
          msg.text = '已删除 #' + record.id; msg.type = 'info';
          load();
        } catch (e) { msg.text = e.message || '删除失败'; msg.type = 'error'; }
      }

      function doCompare() {
        if (selected.value.length < 2 || selected.value.length > 5) return;
        window.location.hash = '#/bt/compare/' + selected.value.join(',');
      }

      // ---- 新建 ----
      const createOpen = ref(false);
      const creating = ref(false);
      const createErr = ref('');
      const form = reactive({
        name: '', type: 'single', symbol: '', strategy: 'ma',
        fast: 5, slow: 20, rsiPeriod: 14, rsiLow: 30, rsiHigh: 70,
        start: '', end: '', cash: 1000000, commission: 0.0003, stampTax: 0.0005,
        slippage: 0, stopLoss: 0, weighted: true, ivId: undefined,
      });
      const ivVersions = ref([]);
      const ivLoading = ref(false);
      async function loadIvVersions() {
        ivLoading.value = true;
        try {
          const d = await api.get(apiUrl('indicators/versions?kind=rule&limit=50'));
          ivVersions.value = d.items || [];
        } catch (e) { ivVersions.value = []; }
        ivLoading.value = false;
      }
      function openCreate() { createErr.value = ''; createOpen.value = true; loadIvVersions(); }

      async function submitCreate() {
        createErr.value = '';
        const body = {
          type: form.type, name: form.name.trim(),
          start_date: form.start.trim(), end_date: form.end.trim(),
          init_cash: form.cash, commission: form.commission, stamp_tax: form.stampTax,
          slippage_bps: form.slippage, stop_loss_pct: form.stopLoss,
        };
        if (form.ivId != null) body.indicator_version_id = form.ivId;
        if (form.type === 'single') {
          const raw = (form.symbol || '').trim().toUpperCase();
          const dot = raw.indexOf('.');
          if (dot < 1) { createErr.value = '标的格式：600519.SH / 00700.HK / 920002.BJ'; return; }
          body.code = raw.slice(0, dot);
          body.market = raw.slice(dot + 1);
          if (!['SH', 'SZ', 'BJ', 'HK'].includes(body.market)) { createErr.value = '市场需为 SH/SZ/BJ/HK'; return; }
          body.strategy = form.strategy;
          body.params = form.strategy === 'ma'
            ? { fast: form.fast, slow: form.slow }
            : form.strategy === 'rsi'
              ? { rsi_period: form.rsiPeriod, rsi_low: form.rsiLow, rsi_high: form.rsiHigh }
              : {};
        } else {
          body.params = { weighted: form.weighted };
        }
        creating.value = true;
        try {
          const r = await api.post(apiUrl('backtest/runs'), body);
          createOpen.value = false;
          msg.text = '任务 #' + r.id + ' 已入队，worker 会在一轮轮询内接手'; msg.type = 'info';
          page.value = 1;
          load();
        } catch (e) { createErr.value = e.message || '提交失败'; }
        creating.value = false;
      }

      const go = (h) => { window.location.hash = h; };
      onMounted(() => load());
      onBeforeUnmount(() => { if (pollTimer) clearInterval(pollTimer); });

      return {
        items, total, loading, page, pageSize, fltStatus, fltType, selected, msg,
        cols, pager, rowSelection, BT_STATUS, strategyLabel, shortErr, btPctCls, btPctStr,
        load, applyFlt, onTableChange, doDelete, doCompare,
        createOpen, creating, createErr, form, openCreate, submitCreate, go,
        ivVersions, ivLoading,
      };
    },
  };

  // ---------- 回测任务详情（指标 / 曲线 / 交易明细 / 分标的）----------
  const BacktestDetail = {
    props: ['params'],
    template: `
      <div>
        <h2 class="page-title">
          <a class="link" style="font-size:13px;margin-right:10px" @click="go('#/backtest')">← 任务列表</a>
          {{ run.name || '回测详情' }}
          <a-tag v-if="run.status" :color="(BT_STATUS[run.status] || {}).color" style="margin-left:8px">{{ (BT_STATUS[run.status] || {}).label || run.status }}</a-tag>
        </h2>
        <p class="page-desc">
          #{{ params.id }} · {{ run.type === 'pool' ? '全池预测跟随' : '单标的 ' + strategyLabel }} ·
          区间 {{ run.start_date || '（默认）' }} → {{ run.end_date || '最新' }} ·
          提交于 {{ run.created_at || '—' }}<template v-if="run.duration_sec != null"> · 耗时 {{ run.duration_sec }}s</template>
        </p>

        <a-alert v-if="run.status === 'failed'" type="error" show-icon style="margin-bottom:12px"
                 :message="'执行失败：' + (run.error || '未知原因')" />
        <a-alert v-if="run.status === 'pending' || run.status === 'running'" type="info" show-icon style="margin-bottom:12px">
          <template #message>
            {{ run.status === 'pending' ? '排队中，等待 worker 接手…' : '执行中 ' + Math.round(run.progress || 0) + '%' }}
            <a-progress v-if="run.status === 'running'" :percent="Math.round(run.progress || 0)" size="small" style="width:200px;margin-left:12px" />
            <span style="margin-left:12px;font-size:12px;color:rgba(0,0,0,.45)">每 3s 自动刷新</span>
          </template>
        </a-alert>

        <a-spin :spinning="loading">
          <div class="stat-row" v-if="run.total_return_pct != null">
            <div class="stat-item"><div class="label">累计收益</div>
              <div class="value" :class="btPctCls(run.total_return_pct)">{{ btPctStr(run.total_return_pct) }}</div></div>
            <div class="stat-item"><div class="label">年化</div>
              <div class="value" :class="btPctCls(run.ann_return_pct)">{{ btPctStr(run.ann_return_pct) }}</div></div>
            <div class="stat-item"><div class="label">买入持有基准</div>
              <div class="value" :class="btPctCls(run.buy_hold_pct)">{{ btPctStr(run.buy_hold_pct) }}</div></div>
            <div class="stat-item"><div class="label">超额</div>
              <div class="value" :class="btPctCls(run.excess_pct)">{{ btPctStr(run.excess_pct) }}</div></div>
            <div class="stat-item"><div class="label">最大回撤</div>
              <div class="value neg">{{ run.max_drawdown_pct != null ? run.max_drawdown_pct + '%' : '—' }}</div></div>
            <div class="stat-item"><div class="label">夏普 / Calmar</div>
              <div class="value" style="font-size:18px">{{ run.sharpe != null ? run.sharpe : '—' }} / {{ run.calmar != null ? run.calmar : '—' }}</div></div>
            <div class="stat-item"><div class="label">交易 / 胜率</div>
              <div class="value" style="font-size:18px">{{ run.n_trades != null ? run.n_trades : '—' }} / {{ run.win_rate_pct != null ? run.win_rate_pct + '%' : '—' }}</div>
              <div class="sub">盈亏比 {{ run.profit_factor != null ? run.profit_factor : '无定义' }}</div></div>
          </div>

          <a-card title="净值曲线（策略 vs 买入持有，归一化 %）" size="small" v-if="equity.length">
            <div ref="chartRef" style="width:100%;height:300px"></div>
          </a-card>

          <a-card title="参数快照" size="small" style="margin-top:12px">
            <a-descriptions bordered size="small" :column="3">
              <a-descriptions-item label="策略参数">{{ paramsText }}</a-descriptions-item>
              <a-descriptions-item label="标的池">{{ universeText }}</a-descriptions-item>
              <a-descriptions-item label="初始资金">{{ run.init_cash != null ? Number(run.init_cash).toLocaleString() : '—' }}</a-descriptions-item>
              <a-descriptions-item label="佣金">{{ run.commission }}</a-descriptions-item>
              <a-descriptions-item label="印花税">{{ run.stamp_tax }}</a-descriptions-item>
              <a-descriptions-item label="滑点(bps)">{{ run.slippage_bps }}</a-descriptions-item>
              <a-descriptions-item label="止损%">{{ run.stop_loss_pct }}</a-descriptions-item>
              <a-descriptions-item label="指标版本">{{ ivText }}</a-descriptions-item>
              <a-descriptions-item label="完成时间">{{ run.finished_at || '—' }}</a-descriptions-item>
            </a-descriptions>
          </a-card>

          <a-card v-if="run.type === 'pool'" :title="'分标的（' + perStock.length + ' 只，按策略收益降序）'" size="small" style="margin-top:12px">
            <a-table :dataSource="perStock" :columns="psCols" size="small" :pagination="{ pageSize: 20, showSizeChanger: true }"
                     :rowKey="psKey" :scroll="{ x: 900 }">
              <template #bodyCell="{ column, record }">
                <template v-if="column.key === 'code'">
                  <a class="link mono" @click="go('#/stock/' + record.market + '/' + record.code)">{{ record.code }}</a>
                  <span style="margin-left:4px;font-size:12px;color:rgba(0,0,0,.45)">{{ record.market }}</span>
                </template>
                <template v-else-if="column.key === 'sig'">{{ record.n_signals != null ? record.n_signals : '—' }} / {{ record.n_preds }}</template>
                <template v-else-if="column.key === 'pr'"><span :class="btPctCls(record.pred_return_pct)">{{ btPctStr(record.pred_return_pct) }}</span></template>
                <template v-else-if="column.key === 'bh'"><span :class="btPctCls(record.buy_hold_pct)">{{ btPctStr(record.buy_hold_pct) }}</span></template>
                <template v-else-if="column.key === 'ex'"><span :class="btPctCls(record.excess_pct)">{{ btPctStr(record.excess_pct) }}</span></template>
                <template v-else-if="column.key === 'wr'">{{ record.win_rate != null ? record.win_rate + '%' : '—' }}</template>
              </template>
            </a-table>
          </a-card>

          <a-card v-else :title="'交易明细（' + tradesTotal + ' 笔）'" size="small" style="margin-top:12px">
            <a-table :dataSource="trades" :columns="tradeCols" size="small" rowKey="seq"
                     :pagination="tradePager" @change="onTradePage">
              <template #bodyCell="{ column, record }">
                <template v-if="column.key === 'ep'">{{ fmt(record.entry_price) }}</template>
                <template v-else-if="column.key === 'xp'">{{ record.exit_price != null ? fmt(record.exit_price) : '—' }}</template>
                <template v-else-if="column.key === 'xd'">{{ record.exit_date || '（持仓中）' }}</template>
                <template v-else-if="column.key === 'rt'"><span :class="btPctCls(record.ret_pct)">{{ btPctStr(record.ret_pct) }}</span></template>
              </template>
            </a-table>
          </a-card>
        </a-spin>
      </div>`,
    setup(props) {
      const run = ref({});
      const equity = ref([]);
      const trades = ref([]);
      const tradesTotal = ref(0);
      const tradePage = ref(1);
      const perStock = ref([]);
      const loading = ref(true);
      const chartRef = ref(null);
      let chart = null;
      let pollTimer = null;

      const strategyLabel = computed(() => BT_STRATEGY[run.value.strategy] || run.value.strategy || '—');
      const paramsText = computed(() => {
        const p = run.value.params || {};
        const s = Object.entries(p).map(([k, v]) => k + '=' + v).join('，');
        return s || '（默认）';
      });
      const universeText = computed(() => {
        const u = run.value.universe || {};
        if (u.code) return u.code + '.' + u.market;
        return u.mode === 'all' ? '全池（predictions 覆盖标的）' : JSON.stringify(u);
      });
      // 指标版本：优先展示快照里冻结的两组版本号（创建时刻口径），无快照的历史任务如实标注
      const ivText = computed(() => {
        const snap = run.value.indicator_snapshot;
        const vs = snap && snap.versions;
        if (vs && (vs.rule || vs.technical)) {
          const parts = [];
          if (vs.rule) parts.push('规则 ' + vs.rule.version);
          if (vs.technical) parts.push('技术 ' + vs.technical.version);
          return parts.join(' · ') + '（快照已冻结）';
        }
        if (run.value.indicator_version) return run.value.indicator_version;
        return run.value.indicator_version_id ? ('#' + run.value.indicator_version_id) : '未绑定（历史任务）';
      });

      const psCols = [
        { title: '代码', key: 'code', width: 130, fixed: 'left' },
        { title: '有效信号/预测', key: 'sig', width: 120 },
        { title: '策略收益', key: 'pr', width: 100 },
        { title: '买入持有', key: 'bh', width: 100 },
        { title: '超额', key: 'ex', width: 100 },
        { title: '交易', dataIndex: 'n_trades', key: 'nt', width: 70 },
        { title: '胜率', key: 'wr', width: 80 },
        { title: 'K线数', dataIndex: 'bars', key: 'bars', width: 80 },
      ];
      const psKey = (r) => r.market + '/' + r.code;
      const tradeCols = [
        { title: '#', dataIndex: 'seq', key: 'seq', width: 50 },
        { title: '开仓日', dataIndex: 'entry_date', key: 'ed' },
        { title: '平仓日', key: 'xd' },
        { title: '开仓价', key: 'ep' },
        { title: '平仓价', key: 'xp' },
        { title: '收益', key: 'rt' },
        { title: '原因', dataIndex: 'reason', key: 'rs' },
      ];
      const tradePager = computed(() => ({
        current: tradePage.value, pageSize: 50, total: tradesTotal.value,
        showTotal: (t) => '共 ' + t + ' 笔',
      }));

      function renderChart() {
        if (!chartRef.value || !equity.value.length) return;
        if (chart) chart.dispose();
        chart = echarts.init(chartRef.value);
        const eq = equity.value;
        const c0 = eq[0].equity;
        const b0 = eq.find(x => x.bench_equity != null);
        const bench0 = b0 ? b0.bench_equity : null;
        const series = [{
          name: '策略', type: 'line', showSymbol: false,
          data: eq.map(x => c0 ? +((x.equity / c0 - 1) * 100).toFixed(2) : null),
          lineStyle: { width: 2, color: '#cf1322' },
        }];
        if (bench0) series.push({
          name: '买入持有', type: 'line', showSymbol: false,
          data: eq.map(x => x.bench_equity != null ? +((x.bench_equity / bench0 - 1) * 100).toFixed(2) : null),
          lineStyle: { width: 1.5, color: '#8c8c8c', type: 'dashed' },
        });
        chart.setOption({
          animation: false,
          tooltip: { trigger: 'axis', valueFormatter: (v) => (v >= 0 ? '+' : '') + v + '%' },
          legend: { top: 0 },
          grid: { left: 60, right: 20, top: 32, bottom: 44 },
          xAxis: { type: 'category', data: eq.map(x => x.date), axisLabel: { fontSize: 11 }, splitLine: { show: false } },
          yAxis: { type: 'value', axisLabel: { formatter: '{value}%', fontSize: 11 }, splitLine: { lineStyle: { color: '#f5f5f5' } } },
          dataZoom: [{ type: 'inside' }, { type: 'slider', bottom: 4, height: 16 }],
          series,
        });
      }

      async function loadTrades() {
        try {
          const d = await api.get(apiUrl('backtest/runs/' + props.params.id + '/trades?page=' + tradePage.value + '&page_size=50'));
          trades.value = d.items || [];
          tradesTotal.value = d.total || 0;
        } catch (e) { console.error(e); }
      }
      function onTradePage(pg) { if (pg && pg.current) tradePage.value = pg.current; loadTrades(); }

      async function load(silent) {
        if (!silent) loading.value = true;
        try {
          run.value = await api.get(apiUrl('backtest/runs/' + props.params.id));
          const st = run.value.status;
          if (st === 'succeeded') {
            const [eq, ps] = await Promise.all([
              api.get(apiUrl('backtest/runs/' + props.params.id + '/equity')),
              run.value.type === 'pool'
                ? api.get(apiUrl('backtest/runs/' + props.params.id + '/per-stock'))
                : Promise.resolve({ items: [] }),
            ]);
            equity.value = eq.items || [];
            perStock.value = ps.items || [];
            if (run.value.type !== 'pool') await loadTrades();
            await nextTick();
            renderChart();
          }
          // 未完成 → 3s 轮询；完成/失败 → 停
          if ((st === 'pending' || st === 'running') && !pollTimer) {
            pollTimer = setInterval(() => load(true), 3000);
          } else if (pollTimer) { clearInterval(pollTimer); pollTimer = null; }
        } catch (e) {
          if (!silent) { run.value = { name: '加载失败', status: 'failed', error: e.message }; }
        }
        if (!silent) loading.value = false;
      }

      const go = (h) => { window.location.hash = h; };
      const onResize = () => chart && chart.resize();
      watch(() => props.params.id, () => {
        equity.value = []; trades.value = []; perStock.value = []; tradePage.value = 1;
        if (pollTimer) { clearInterval(pollTimer); pollTimer = null; }
        load();
      });
      onMounted(() => { load(); window.addEventListener('resize', onResize); });
      onBeforeUnmount(() => {
        if (pollTimer) clearInterval(pollTimer);
        window.removeEventListener('resize', onResize);
        if (chart) { chart.dispose(); chart = null; }
      });

      return {
        run, equity, trades, tradesTotal, perStock, loading, chartRef,
        BT_STATUS, strategyLabel, paramsText, universeText, ivText,
        psCols, psKey, tradeCols, tradePager, onTradePage,
        fmt, btPctCls, btPctStr, go,
      };
    },
  };

  // ---------- 回测对比（2–5 组：指标表 + 差异归因 + 曲线叠加）----------
  const BacktestCompare = {
    props: ['params'],
    template: `
      <div>
        <h2 class="page-title">
          <a class="link" style="font-size:13px;margin-right:10px" @click="go('#/backtest')">← 任务列表</a>
          回测对比（{{ (data.runs || []).length }} 组）
        </h2>
        <p class="page-desc">指标横向对比 + 参数差异归因 + 净值曲线叠加（各自归一化为累计收益 %）。历史绩效不代表未来表现。</p>

        <a-alert v-if="err" type="error" :message="err" show-icon style="margin-bottom:12px" />
        <a-spin :spinning="loading">
          <a-card title="指标对比" size="small" v-if="(data.runs || []).length">
            <a-table :dataSource="metricRows" :columns="metricCols" rowKey="key" size="small"
                     :pagination="false" :scroll="{ x: 600 }">
              <template #bodyCell="{ column, record }">
                <template v-if="column.key === 'metric'">
                  {{ record.label }}
                  <span v-if="record.diff" style="color:#fa8c16;font-size:11px;margin-left:4px">差异</span>
                </template>
                <template v-else>
                  <span :class="record.pct ? btPctCls(record.values[column.key]) : ''">{{ cellText(record, column.key) }}</span>
                </template>
              </template>
            </a-table>
          </a-card>

          <a-card title="参数 / 区间差异（只列实际不同的字段）" size="small" style="margin-top:12px" v-if="diffRows.length">
            <a-table :dataSource="diffRows" :columns="diffCols" rowKey="key" size="small" :pagination="false" />
          </a-card>
          <a-alert v-else-if="(data.runs || []).length" type="success" show-icon style="margin-top:12px"
                   message="所选回测的参数、区间与费率完全一致（差异只在数据或执行时点）" />

          <a-card title="净值曲线叠加" size="small" style="margin-top:12px" v-if="(data.runs || []).length">
            <div ref="chartRef" style="width:100%;height:340px"></div>
          </a-card>
        </a-spin>
      </div>`,
    setup(props) {
      const data = ref({});
      const loading = ref(true);
      const err = ref('');
      const chartRef = ref(null);
      let chart = null;

      const METRICS = [
        ['total_return_pct', '累计收益', true], ['ann_return_pct', '年化收益', true],
        ['max_drawdown_pct', '最大回撤', true], ['sharpe', '夏普', false],
        ['calmar', 'Calmar', false], ['buy_hold_pct', '买入持有', true],
        ['excess_pct', '超额', true], ['n_trades', '交易笔数', false],
        ['win_rate_pct', '胜率', true], ['profit_factor', '盈亏比', false],
        ['duration_sec', '执行耗时(s)', false],
      ];
      const ids = computed(() => String(props.params.id || '').split(',').filter(Boolean));
      const metricCols = computed(() => [
        { title: '指标', key: 'metric', width: 140, fixed: 'left' },
        ...(data.value.runs || []).map(r => ({
          title: '#' + r.id + ' ' + (r.name || ''), key: String(r.id), ellipsis: true,
        })),
      ]);
      const metricRows = computed(() => {
        const runs = data.value.runs || [];
        return METRICS.map(([k, label, pct]) => {
          const values = {};
          runs.forEach(r => { values[String(r.id)] = r[k]; });
          const uniq = new Set(runs.map(r => JSON.stringify(r[k] == null ? null : r[k])));
          return { key: k, label, pct, values, diff: uniq.size > 1 };
        });
      });
      const cellText = (record, id) => {
        const v = record.values[id];
        if (v == null) return '—';
        return record.pct ? btPctStr(v) : String(v);
      };

      const DIFF_LABEL = {
        strategy: '策略', start_date: '起始日', end_date: '结束日', init_cash: '初始资金',
        commission: '佣金', stamp_tax: '印花税', slippage_bps: '滑点(bps)', stop_loss_pct: '止损%',
        fast: '快线', slow: '慢线', rsi_period: 'RSI周期', rsi_low: 'RSI超卖', rsi_high: 'RSI超买',
        weighted: '置信度加权', indicator_version: '指标版本',
      };
      const diffRows = computed(() => Object.entries(data.value.diffs || {}).map(([k, vals]) => {
        const row = { key: k, label: DIFF_LABEL[k] || k };
        (data.value.runs || []).forEach((r, i) => {
          const v = vals[i];
          row[String(r.id)] = v == null ? '—' : (typeof v === 'object' ? JSON.stringify(v) : String(v));
        });
        return row;
      }));
      const diffCols = computed(() => [
        { title: '字段', dataIndex: 'label', key: 'label', width: 140 },
        ...(data.value.runs || []).map(r => ({ title: '#' + r.id, key: String(r.id), dataIndex: String(r.id) })),
      ]);

      const COLORS = ['#cf1322', '#1677ff', '#fa8c16', '#722ed1', '#13c2c2'];
      function renderChart() {
        if (!chartRef.value) return;
        const runs = data.value.runs || [];
        const eqMap = data.value.equity || {};
        if (!runs.length) return;
        if (chart) chart.dispose();
        chart = echarts.init(chartRef.value);
        // 日期轴取并集（各回测区间可能不同）
        const dateSet = new Set();
        runs.forEach(r => (eqMap[String(r.id)] || []).forEach(x => dateSet.add(x.date)));
        const dates = [...dateSet].sort();
        const series = runs.map((r, i) => {
          const eq = eqMap[String(r.id)] || [];
          const m = new Map(eq.map(x => [x.date, x.equity]));
          const c0 = eq.length ? eq[0].equity : null;
          return {
            name: '#' + r.id + ' ' + (r.name || ''), type: 'line', showSymbol: false, connectNulls: true,
            data: dates.map(d => {
              const v = m.get(d);
              return (v != null && c0) ? +((v / c0 - 1) * 100).toFixed(2) : null;
            }),
            lineStyle: { width: 1.8, color: COLORS[i % COLORS.length] },
            itemStyle: { color: COLORS[i % COLORS.length] },
          };
        });
        chart.setOption({
          animation: false,
          tooltip: { trigger: 'axis', valueFormatter: (v) => (v == null ? '—' : (v >= 0 ? '+' : '') + v + '%') },
          legend: { top: 0, type: 'scroll' },
          grid: { left: 60, right: 20, top: 36, bottom: 44 },
          xAxis: { type: 'category', data: dates, axisLabel: { fontSize: 11 }, splitLine: { show: false } },
          yAxis: { type: 'value', axisLabel: { formatter: '{value}%', fontSize: 11 }, splitLine: { lineStyle: { color: '#f5f5f5' } } },
          dataZoom: [{ type: 'inside' }, { type: 'slider', bottom: 4, height: 16 }],
          series,
        });
      }

      async function load() {
        loading.value = true; err.value = '';
        try {
          const runIds = ids.value.map(Number);
          if (runIds.length < 2 || runIds.length > 5 || runIds.some(isNaN)) {
            err.value = '对比需要 2–5 个有效回测 id'; data.value = {}; loading.value = false; return;
          }
          data.value = await api.post(apiUrl('backtest/compare'), { run_ids: runIds });
          await nextTick();
          renderChart();
        } catch (e) { err.value = e.message || '对比失败'; data.value = {}; }
        loading.value = false;
      }

      const go = (h) => { window.location.hash = h; };
      const onResize = () => chart && chart.resize();
      watch(() => props.params.id, load);
      onMounted(() => { load(); window.addEventListener('resize', onResize); });
      onBeforeUnmount(() => {
        window.removeEventListener('resize', onResize);
        if (chart) { chart.dispose(); chart = null; }
      });

      return { data, loading, err, chartRef, metricCols, metricRows, cellText,
               diffRows, diffCols, btPctCls, go };
    },
  };

  // ---------- 指标管理（M3 硬依赖：参数 + 版本快照 + 回滚，PRD §8.1）----------
  const Indicators = {
    template: `
      <div>
        <h2 class="page-title">指标管理</h2>
        <p class="page-desc">技术指标与分析规则两组参数。每次保存生成新版本快照，支持回滚；回测任务创建时绑定快照，历史结果可复现。</p>
        <a-spin :spinning="loading">
          <a-alert v-if="msg.text" :type="msg.type" :message="msg.text" show-icon closable style="margin-bottom:12px" @close="msg.text=''" />
          <a-tabs v-model:activeKey="kind" @change="onKindChange">
            <a-tab-pane key="technical" tab="技术指标">
              <a-alert type="info" show-icon style="margin-bottom:12px"
                       message="影响分析层技术面打分与 K 线指标副图。回测 ma/rsi 策略的快慢线/周期由任务参数单独指定，不受这里影响。" />
            </a-tab-pane>
            <a-tab-pane key="rule" tab="分析规则（43 项阈值）">
              <a-alert type="info" show-icon style="margin-bottom:12px"
                       message="影响三层预测打分与方向判定。保存后下次 pipeline 运行生效，历史报告不变。" />
            </a-tab-pane>
          </a-tabs>

          <a-card size="small" v-if="cur">
            <template #title>
              <span class="sec-title">当前生效：{{ cur.active ? cur.active.version : '（默认值，未建版本）' }}</span>
              <span class="sec-sub" v-if="cur.active">{{ cur.active.created_at }} · {{ cur.active.created_by || 'system' }}<template v-if="cur.active.note"> · {{ cur.active.note }}</template></span>
            </template>
            <template #extra>
              <a-button size="small" @click="resetDefaults">恢复默认值</a-button>
              <a-button size="small" type="primary" style="margin-left:8px" :loading="saving" @click="save">保存为新版本</a-button>
            </template>

            <a-alert v-if="saveErrs.length" type="error" show-icon style="margin-bottom:12px">
              <template #message>
                <div v-for="(e, i) in saveErrs" :key="i">{{ e }}</div>
              </template>
            </a-alert>

            <div v-for="g in groups" :key="g.name" style="margin-bottom:14px">
              <div class="sec-title" style="margin-bottom:8px">{{ g.name }}</div>
              <a-form layout="inline" style="flex-wrap:wrap;gap:8px 0">
                <a-form-item v-for="m in g.items" :key="m.key" :label="m.label">
                  <template v-if="m.type === 'int_list'">
                    <a-input :value="listText(m.key)" style="width:200px"
                             @change="e => setList(m.key, e.target.value)" />
                  </template>
                  <template v-else-if="m.type === 'bands'">
                    <a-input :value="bandsText(m.key)" style="width:260px" class="mono"
                             @change="e => setBands(m.key, e.target.value)" />
                  </template>
                  <template v-else>
                    <a-input-number v-model:value="form[m.key]" :min="m.min" :max="m.max" :step="m.step || 1" style="width:110px" />
                  </template>
                  <a-tooltip :title="m.impact"><span style="margin-left:4px;color:rgba(0,0,0,.35);cursor:help">ⓘ</span></a-tooltip>
                </a-form-item>
              </a-form>
            </div>

            <a-form layout="inline" style="margin-top:4px">
              <a-form-item label="版本备注">
                <a-input v-model:value="note" placeholder="如：RSI 周期 14→7 试验" style="width:320px" :maxlength="255" />
              </a-form-item>
            </a-form>
            <p style="margin:8px 0 0;font-size:12px;color:rgba(0,0,0,.45)">
              校验：权重和=1、阈值单调性（如看涨&gt;看跌）、类型与区间；分档参数为 JSON 数组 <code class="mono">[[阈值,加分],...]</code>（阈值严格降序）。
            </p>
          </a-card>

          <a-card size="small" style="margin-top:12px">
            <template #title><span class="sec-title">版本历史</span><span class="sec-sub">回滚 = 重新激活旧版本，历史链完整保留</span></template>
            <a-table :dataSource="versions" :columns="vCols" size="small" rowKey="id" :pagination="{ pageSize: 10 }">
              <template #bodyCell="{ column, record }">
                <template v-if="column.key === 'ver'">
                  <span class="mono">{{ record.version }}</span>
                  <a-tag v-if="record.is_active" color="success" style="margin-left:6px">生效中</a-tag>
                </template>
                <template v-else-if="column.key === 'act'">
                  <a-popconfirm v-if="!record.is_active" :title="'回滚到 ' + record.version + '？下次运行生效，历史回测不受影响。'" ok-text="回滚" cancel-text="取消" @confirm="rollback(record)">
                    <a>回滚到此版本</a>
                  </a-popconfirm>
                  <span v-else style="color:rgba(0,0,0,.35)">当前版本</span>
                  <a-divider type="vertical" />
                  <a @click="viewVersion(record)">查看快照</a>
                </template>
              </template>
            </a-table>
          </a-card>
        </a-spin>

        <a-modal v-model:open="snapOpen" :title="'参数快照 ' + (snapRow.version || '')" :footer="null" :width="560">
          <pre class="mono" style="max-height:420px;overflow:auto;background:#fafafa;padding:12px;font-size:12px">{{ snapText }}</pre>
        </a-modal>
      </div>`,
    setup() {
      const kind = ref('technical');
      const data = ref({});
      const cur = computed(() => (data.value.kinds || {})[kind.value] || null);
      const form = ref({});
      const note = ref('');
      const loading = ref(true);
      const saving = ref(false);
      const msg = ref({ text: '', type: 'success' });
      const saveErrs = ref([]);
      const versions = ref([]);
      const snapOpen = ref(false);
      const snapRow = ref({});
      const snapText = ref('');

      const groups = computed(() => {
        const meta = (cur.value && cur.value.meta) || [];
        const out = [];
        for (const m of meta) {
          let g = out.find(x => x.name === m.group);
          if (!g) { g = { name: m.group, items: [] }; out.push(g); }
          g.items.push(m);
        }
        return out;
      });
      const vCols = [
        { title: '版本', key: 'ver', width: 140 },
        { title: '备注', dataIndex: 'note', ellipsis: true },
        { title: '修改人', dataIndex: 'created_by', width: 100 },
        { title: '时间', dataIndex: 'created_at', width: 170 },
        { title: '操作', key: 'act', width: 190 },
      ];

      function fillForm() {
        const p = (cur.value && cur.value.params) || {};
        form.value = JSON.parse(JSON.stringify(p));
        saveErrs.value = [];
      }
      async function load() {
        loading.value = true;
        try {
          data.value = await api.get(apiUrl('indicators'));
          fillForm();
          await loadVersions();
        } catch (e) { msg.value = { text: e.message || '指标配置加载失败', type: 'error' }; }
        loading.value = false;
      }
      async function loadVersions() {
        try {
          const d = await api.get(apiUrl('indicators/versions?kind=' + kind.value));
          versions.value = d.items || [];
        } catch (e) { versions.value = []; }
      }
      function onKindChange() { fillForm(); note.value = ''; loadVersions(); }

      // 列表/分档参数用文本编辑（逗号分隔 / JSON），失焦即解析，非法值保留原文并在保存时报错
      const listText = (key) => (form.value[key] || []).join(', ');
      function setList(key, text) {
        const arr = String(text).split(/[,，\s]+/).filter(Boolean).map(Number);
        form.value[key] = arr.some(isNaN) ? String(text) : arr;
      }
      const bandsText = (key) => JSON.stringify(form.value[key] || []);
      function setBands(key, text) {
        try { form.value[key] = JSON.parse(text); }
        catch (e) { form.value[key] = String(text); }
      }

      async function save() {
        saving.value = true; saveErrs.value = [];
        try {
          const r = await api.post(apiUrl('indicators'), { kind: kind.value, params: form.value, note: note.value });
          msg.value = { text: r.message || '已保存新版本', type: 'success' };
          note.value = '';
          await load();
        } catch (e) {
          saveErrs.value = [e.message || '保存失败'];
          msg.value = { text: '校验未通过，未生成版本', type: 'error' };
        }
        saving.value = false;
      }
      function resetDefaults() {
        form.value = JSON.parse(JSON.stringify((cur.value && cur.value.defaults) || {}));
        saveErrs.value = [];
        msg.value = { text: '已填入默认值（尚未保存，点「保存为新版本」生效）', type: 'info' };
      }
      async function rollback(record) {
        try {
          const r = await api.post(apiUrl('indicators/versions/' + record.id + '/activate'), {});
          msg.value = { text: r.message || '已回滚', type: 'success' };
          await load();
        } catch (e) { msg.value = { text: e.message || '回滚失败', type: 'error' }; }
      }
      async function viewVersion(record) {
        try {
          const r = await api.get(apiUrl('indicators/versions/' + record.id));
          snapRow.value = r;
          snapText.value = JSON.stringify(r.params, null, 2);
          snapOpen.value = true;
        } catch (e) { msg.value = { text: e.message || '快照加载失败', type: 'error' }; }
      }

      onMounted(load);
      return { kind, data, cur, form, note, loading, saving, msg, saveErrs, versions,
               groups, vCols, snapOpen, snapRow, snapText,
               onKindChange, listText, setList, bandsText, setBands,
               save, resetDefaults, rollback, viewVersion };
    },
  };

  // ---------- 设置 ----------
  const Settings = {
    template: `
      <div>
        <h2 class="page-title">规则与研判</h2>
        <p class="page-desc">参数修改后下次运行生效，历史报告不变。完整版本管理（历史/回滚/技术指标）请前往「指标管理」。</p>
        <a-spin :spinning="loading">
          <a-alert v-if="msg.text" :type="msg.type" :message="msg.text" show-icon closable style="margin-bottom:16px" @close="msg.text=''" />
          <a-alert type="info" show-icon style="margin-bottom:16px">
            <template #message>
              规则阈值已接入版本管理：每次保存生成新版本快照，可在
              <a @click="goIndicators">回测管理 → 指标管理</a> 查看历史与回滚。
            </template>
          </a-alert>

          <a-card title="三层权重与方向阈值" size="small">
            <a-form layout="inline" style="flex-wrap:wrap;gap:8px 0">
              <a-form-item label="基本面权重 W1"><a-input-number v-model:value="rules.w_fund" :step="0.05" style="width:110px" /></a-form-item>
              <a-form-item label="估值权重 W2"><a-input-number v-model:value="rules.w_val" :step="0.05" style="width:110px" /></a-form-item>
              <a-form-item label="技术面权重 W3"><a-input-number v-model:value="rules.w_tech" :step="0.05" style="width:110px" /></a-form-item>
              <a-form-item label="看涨阈值"><a-input-number v-model:value="rules.dir_bull" :step="1" style="width:110px" /></a-form-item>
              <a-form-item label="看跌阈值"><a-input-number v-model:value="rules.dir_bear" :step="1" style="width:110px" /></a-form-item>
            </a-form>
          </a-card>

          <a-card title="基本面规则" size="small" style="margin-top:12px">
            <a-form layout="inline" style="flex-wrap:wrap;gap:8px 0">
              <a-form-item label="负债率低杠杆线 %"><a-input-number v-model:value="rules.fund_debt_ok" style="width:100px" /></a-form-item>
              <a-form-item label="负债率中等线 %"><a-input-number v-model:value="rules.fund_debt_mid" style="width:100px" /></a-form-item>
              <a-form-item label="现金流健康线"><a-input-number v-model:value="rules.fund_cf_pos" :step="0.01" style="width:100px" /></a-form-item>
              <a-form-item label="好公司阈值"><a-input-number v-model:value="rules.fund_verdict_good" style="width:100px" /></a-form-item>
              <a-form-item label="一般分界"><a-input-number v-model:value="rules.fund_verdict_mid" style="width:100px" /></a-form-item>
            </a-form>
          </a-card>

          <a-card title="估值规则" size="small" style="margin-top:12px">
            <a-form layout="inline" style="flex-wrap:wrap;gap:8px 0">
              <a-form-item label="PE 低估线"><a-input-number v-model:value="rules.val_pe_cheap" style="width:100px" /></a-form-item>
              <a-form-item label="PE 合理上限"><a-input-number v-model:value="rules.val_pe_fair" style="width:100px" /></a-form-item>
              <a-form-item label="PE 偏贵上限"><a-input-number v-model:value="rules.val_pe_expensive" style="width:100px" /></a-form-item>
              <a-form-item label="PB 破净线"><a-input-number v-model:value="rules.val_pb_cheap" :step="0.1" style="width:100px" /></a-form-item>
              <a-form-item label="PB 合理上限"><a-input-number v-model:value="rules.val_pb_fair" :step="0.5" style="width:100px" /></a-form-item>
              <a-form-item label="52周低位 %"><a-input-number v-model:value="rules.val_pos_low" style="width:100px" /></a-form-item>
              <a-form-item label="52周高位 %"><a-input-number v-model:value="rules.val_pos_high" style="width:100px" /></a-form-item>
              <a-form-item label="PEG 合理"><a-input-number v-model:value="rules.val_peg_good" :step="0.1" style="width:100px" /></a-form-item>
              <a-form-item label="PEG 偏贵"><a-input-number v-model:value="rules.val_peg_fair" :step="0.1" style="width:100px" /></a-form-item>
            </a-form>
          </a-card>

          <a-card title="技术面规则" size="small" style="margin-top:12px">
            <a-form layout="inline" style="flex-wrap:wrap;gap:8px 0">
              <a-form-item label="MA20 权重"><a-input-number v-model:value="rules.tech_ma20_w" style="width:90px" /></a-form-item>
              <a-form-item label="MA60 权重"><a-input-number v-model:value="rules.tech_ma60_w" style="width:90px" /></a-form-item>
              <a-form-item label="MA120 权重"><a-input-number v-model:value="rules.tech_ma120_w" style="width:90px" /></a-form-item>
              <a-form-item label="MACD 权重"><a-input-number v-model:value="rules.tech_macd_w" style="width:90px" /></a-form-item>
              <a-form-item label="RSI 超买"><a-input-number v-model:value="rules.tech_rsi_overbought" style="width:90px" /></a-form-item>
              <a-form-item label="RSI 超卖"><a-input-number v-model:value="rules.tech_rsi_oversold" style="width:90px" /></a-form-item>
              <a-form-item label="放量比"><a-input-number v-model:value="rules.tech_vol_confirm" :step="0.1" style="width:90px" /></a-form-item>
              <a-form-item label="偏多阈值"><a-input-number v-model:value="rules.tech_verdict_bull" style="width:90px" /></a-form-item>
            </a-form>
          </a-card>

          <a-card title="大盘与回测" size="small" style="margin-top:12px">
            <a-form layout="inline" style="flex-wrap:wrap;gap:8px 0">
              <a-form-item label="广度健康 %"><a-input-number v-model:value="rules.breadth_healthy" style="width:100px" /></a-form-item>
              <a-form-item label="广度弱势 %"><a-input-number v-model:value="rules.breadth_weak" style="width:100px" /></a-form-item>
              <a-form-item label="广度偏软 %"><a-input-number v-model:value="rules.breadth_soft" style="width:100px" /></a-form-item>
              <a-form-item label="回测震荡阈值 %"><a-input-number v-model:value="rules.backtest_flat_pct" :step="0.1" style="width:100px" /></a-form-item>
            </a-form>
          </a-card>

          <a-card title="LLM 研判配置" size="small" style="margin-top:12px">
            <a-form layout="vertical">
              <a-form-item label="启用 LLM 研判">
                <a-switch v-model:checked="llm.enabled" />
                <span style="margin-left:12px;color:rgba(0,0,0,.45);font-size:12px">关闭时全部走确定性规则</span>
              </a-form-item>
              <a-form-item label="API Base">
                <a-input v-model:value="llm.api_base" placeholder="https://api.deepseek.com/v1" />
              </a-form-item>
              <a-form-item label="API Key">
                <a-input-password v-model:value="llm.api_key" :placeholder="llm.api_key_set ? '已配置（留空保持不变）' : 'sk-...'" />
              </a-form-item>
              <a-form-item label="模型">
                <a-input v-model:value="llm.model" placeholder="deepseek-chat" style="width:240px" />
              </a-form-item>
            </a-form>
            <a-space>
              <a-button type="primary" :loading="saving" @click="save">保存配置</a-button>
              <a-button :loading="testing" @click="testLlm">测试 LLM 连接</a-button>
              <a-popconfirm title="确认恢复默认规则？LLM 配置不受影响。" @confirm="reset">
                <a-button danger>恢复默认规则</a-button>
              </a-popconfirm>
            </a-space>
            <div style="margin-top:10px;color:rgba(0,0,0,.45);font-size:12px;line-height:1.7">
              降级策略：未配置或调用失败时自动降级为确定性规则叙事，系统照常出报告；
              报告与首页均标注本期真实引擎来源。
            </div>
          </a-card>

          <a-card size="small" style="margin-top:12px">
            <template #title>
              <span>LLM 调用统计</span>
              <a-tag :color="llmStateColor" style="margin-left:8px">{{ llmStateLabel }}</a-tag>
              <span style="float:right">
                <a-select v-model:value="statDays" size="small" style="width:110px" @change="loadLlmStats">
                  <a-select-option :value="7">近 7 天</a-select-option>
                  <a-select-option :value="30">近 30 天</a-select-option>
                  <a-select-option :value="90">近 90 天</a-select-option>
                  <a-select-option :value="0">全部</a-select-option>
                </a-select>
                <a-button size="small" style="margin-left:8px" :loading="statLoading" @click="loadLlmStats">刷新</a-button>
              </span>
            </template>

            <a-alert type="info" show-icon :message="llmStats.state_note || ''" style="margin-bottom:10px" />

            <a-empty v-if="!llmStats.business || !llmStats.business.total"
                     description="暂无 LLM 调用记录（未配置、未启用，或本窗口内没跑过研判）" />

            <template v-else>
              <div class="stat-row">
                <div class="stat-item">
                  <div class="label">最近调用</div>
                  <div class="value" style="font-size:15px">{{ llmStats.business.last_at || '—' }}</div>
                  <div class="sub">研判口径，不含连通性测试</div>
                </div>
                <div class="stat-item">
                  <div class="label">调用成功率</div>
                  <div class="value" :style="{color: rateColor(llmStats.business.success_rate)}">
                    {{ pctText(llmStats.business.success_rate) }}
                  </div>
                  <div class="sub">{{ llmStats.business.ok_count }} / {{ llmStats.business.total }} 次拿到响应</div>
                </div>
                <div class="stat-item">
                  <div class="label">结论采用率</div>
                  <div class="value" :style="{color: rateColor(llmStats.business.used_rate)}">
                    {{ pctText(llmStats.business.used_rate) }}
                  </div>
                  <div class="sub">{{ llmStats.business.used_count }} 次输出合规被采用</div>
                </div>
                <div class="stat-item">
                  <div class="label">平均耗时</div>
                  <div class="value">{{ secText(llmStats.business.avg_sec) }}</div>
                  <div class="sub">单次请求实测，含网络往返</div>
                </div>
              </div>
              <div style="margin-top:8px;color:rgba(0,0,0,.45);font-size:12px;line-height:1.7">
                成功率 = HTTP 拿到响应；采用率 = 输出通过 JSON 与枚举校验、真正写进本期结论。
                两者差距就是「接通了但输出不合规」的比例——这部分同样会降级为规则叙事。
              </div>
            </template>

            <a-divider style="margin:12px 0" />
            <div style="font-size:13px;font-weight:500;margin-bottom:6px">分组明细</div>
            <a-table :columns="statCols" :data-source="llmStats.groups || []" :pagination="false"
                     size="small" row-key="kind" :locale="{emptyText:'暂无调用记录'}">
              <template #bodyCell="{ column, record }">
                <template v-if="column.key === 'label'">
                  {{ record.label }}
                  <div class="mono" style="font-size:11px;color:rgba(0,0,0,.4)">{{ record.kind }}</div>
                </template>
                <template v-else-if="column.key === 'success_rate'">
                  <span :style="{color: rateColor(record.success_rate)}">{{ pctText(record.success_rate) }}</span>
                  <div style="font-size:11px;color:rgba(0,0,0,.4)">{{ record.ok_count }}/{{ record.total }}</div>
                </template>
                <template v-else-if="column.key === 'used_rate'">{{ pctText(record.used_rate) }}</template>
                <template v-else-if="column.key === 'avg_sec'">{{ secText(record.avg_sec) }}</template>
                <template v-else-if="column.key === 'last_at'">{{ record.last_at || '—' }}</template>
              </template>
            </a-table>

            <template v-if="(llmStats.errors || []).length">
              <a-divider style="margin:12px 0" />
              <div style="font-size:13px;font-weight:500;margin-bottom:6px">失败原因 TOP5</div>
              <div v-for="(e, i) in llmStats.errors" :key="i" style="font-size:12px;line-height:1.9">
                <a-tag color="red">{{ e.count }} 次</a-tag>
                <span class="mono" style="color:rgba(0,0,0,.65);word-break:break-all">{{ e.error }}</span>
              </div>
            </template>

            <template v-if="(llmStats.recent || []).length">
              <a-divider style="margin:12px 0" />
              <div style="font-size:13px;font-weight:500;margin-bottom:6px">最近 10 次调用</div>
              <a-table :columns="recentCols" :data-source="llmStats.recent" :pagination="false"
                       size="small" :row-key="(r) => r.created_at + '_' + r.kind">
                <template #bodyCell="{ column, record }">
                  <template v-if="column.key === 'kind'">{{ (llmStats.kind_labels || {})[record.kind] || record.kind }}</template>
                  <template v-else-if="column.key === 'ok'">
                    <a-tag v-if="record.used" color="green">已采用</a-tag>
                    <a-tag v-else-if="record.ok" color="orange">输出不合规</a-tag>
                    <a-tag v-else color="red">调用失败</a-tag>
                  </template>
                  <template v-else-if="column.key === 'duration_sec'">{{ secText(record.duration_sec) }}</template>
                  <template v-else-if="column.key === 'error'">
                    <span v-if="record.error" class="mono" style="font-size:11px;word-break:break-all">{{ record.error }}</span>
                    <span v-else style="color:rgba(0,0,0,.3)">—</span>
                  </template>
                </template>
              </a-table>
            </template>
          </a-card>

          <a-card title="说明" size="small" style="margin-top:12px">
            <p style="margin:0;color:rgba(0,0,0,.65);font-size:13px;line-height:1.8">
              修改只影响之后的运行，已生成的历史报告与回测记录不变。规则调整后建议观察 3-5 期命中率变化再决定是否回调。
              分档类参数（营收/净利/ROE）为 JSON 数组格式 <code class="mono">[[阈值,加分],...]</code>，完整编辑与版本回滚请前往
              <a @click="goIndicators">指标管理</a>。保存时会校验权重和=1 与阈值单调性，不合法会被拒绝。
            </p>
          </a-card>

          <a-card size="small" style="margin-top:12px">
            <template #title>
              <span>系统配置</span>
              <span style="margin-left:8px;color:rgba(0,0,0,.45);font-size:12px;font-weight:400">刷新间隔 / 数据保留 / 数据源开关 · 保存即时生效，无需重启</span>
            </template>
            <a-form layout="inline" style="flex-wrap:wrap;gap:8px 0">
              <a-form-item label="指数刷新(秒)"><a-input-number v-model:value="sys.index_refresh_sec" :min="5" :max="300" style="width:100px" /></a-form-item>
              <a-form-item label="自选刷新(秒)"><a-input-number v-model:value="sys.watch_refresh_sec" :min="3" :max="300" style="width:100px" /></a-form-item>
              <a-form-item label="新闻拉取(秒)"><a-input-number v-model:value="sys.news_interval_sec" :min="60" :max="3600" :step="60" style="width:110px" /></a-form-item>
              <a-form-item label="新闻保留(天)"><a-input-number v-model:value="sys.news_keep_days" :min="1" :max="90" style="width:100px" /></a-form-item>
              <a-form-item label="回测保留(条)"><a-input-number v-model:value="sys.bt_keep_runs" :min="10" :max="10000" :step="50" style="width:110px" /></a-form-item>
            </a-form>
            <div style="margin-top:8px;color:rgba(0,0,0,.45);font-size:12px">
              指数/自选间隔仅交易时段生效（休市自动降频或停刷）；回测保留只修剪已完成/失败的历史任务，排队与执行中的不受影响。
            </div>
            <a-divider style="margin:12px 0" />
            <div style="display:flex;align-items:center;gap:16px;flex-wrap:wrap">
              <span style="font-size:13px">数据源开关：</span>
              <span v-for="(label, key) in sourceLabels" :key="key" style="display:inline-flex;align-items:center;gap:6px">
                <a-switch size="small" v-model:checked="sys.sources_enabled[key]" />
                <span style="font-size:13px">{{ label }}</span>
              </span>
              <span style="color:rgba(0,0,0,.45);font-size:12px">摘除后该源短路，走备源/缓存降级并如实标缺口</span>
            </div>
            <a-divider style="margin:12px 0" />
            <div style="font-size:13px;margin-bottom:6px">定时任务（只读）：</div>
            <a-table :dataSource="schedules" :columns="schedCols" size="small" :pagination="false" rowKey="name" />
            <div style="margin-top:6px;color:rgba(0,0,0,.45);font-size:12px">{{ scheduleNote }}</div>
            <div style="margin-top:6px;font-size:13px">
              执行情况与手动重跑请见 <a @click="goTasks">任务状态</a>（执行记录 / 回测队列 / 限流重跑）。
            </div>
            <a-space style="margin-top:12px">
              <a-button type="primary" :loading="sysSaving" @click="saveSys">保存系统配置</a-button>
              <a-button @click="resetSys">恢复默认</a-button>
            </a-space>
            <a-alert v-if="sysMsg.text" :type="sysMsg.type" :message="sysMsg.text" show-icon closable
                     style="margin-top:10px" @close="sysMsg.text=''" />
          </a-card>
        </a-spin>
      </div>`,
    setup() {
      const rules = ref({}); const llm = ref({}); const loading = ref(true);
      const saving = ref(false); const testing = ref(false);
      const msg = ref({ text: '', type: 'success' });
      // 系统配置（PRD §9.2）：可写项 + 只读调度信息
      const sys = ref({ sources_enabled: {} });
      const sysDefaults = ref({});
      const schedules = ref([]);
      const scheduleNote = ref('');
      const sysSaving = ref(false);
      const sysMsg = ref({ text: '', type: 'success' });
      const sourceLabels = { eastmoney: '东方财富', tencent: '腾讯财经', ths: '同花顺', rss: '国外 RSS' };

      // ---------- LLM 调用统计（PRD §9.1）----------
      const llmStats = ref({ groups: [], recent: [], errors: [], business: {} });
      const statDays = ref(30);
      const statLoading = ref(false);
      const statCols = [
        { title: '调用类型', key: 'label' },
        { title: '次数', dataIndex: 'total', key: 'total', width: 70 },
        { title: '成功率', key: 'success_rate', width: 100 },
        { title: '采用率', key: 'used_rate', width: 80 },
        { title: '平均耗时', key: 'avg_sec', width: 90 },
        { title: '最近调用', key: 'last_at', width: 165 },
      ];
      const recentCols = [
        { title: '时间', dataIndex: 'created_at', key: 'created_at', width: 165 },
        { title: '类型', key: 'kind', width: 100 },
        { title: '模型', dataIndex: 'model', key: 'model', width: 130 },
        { title: '结果', key: 'ok', width: 100 },
        { title: '耗时', key: 'duration_sec', width: 80 },
        { title: '错误摘要', key: 'error' },
      ];
      // 无记录时后端给 null，这里必须显示「—」而不是 0%
      const pctText = (v) => (v == null ? '—' : Number(v).toFixed(1) + '%');
      const secText = (v) => (v == null ? '—' : Number(v).toFixed(2) + ' 秒');
      const rateColor = (v) => (v == null ? 'rgba(0,0,0,.35)'
        : (v >= 90 ? '#cf1322' : (v >= 60 ? '#d46b08' : '#389e0d')));
      const llmStateLabel = computed(() => ({
        enabled: '已启用', disabled: '未启用', incomplete: '配置不全',
      }[llmStats.value.state] || '未知'));
      const llmStateColor = computed(() => ({
        enabled: 'green', disabled: 'default', incomplete: 'orange',
      }[llmStats.value.state] || 'default'));
      async function loadLlmStats() {
        statLoading.value = true;
        try {
          llmStats.value = await api.get(apiUrl('settings/llm/stats?days=' + statDays.value));
        } catch (e) { console.error('LLM 统计加载失败:', e); }
        statLoading.value = false;
      }
      const schedCols = [
        { title: '任务', dataIndex: 'name', key: 'name' },
        { title: '时间', dataIndex: 'schedule', key: 'schedule' },
        { title: '管理方式', dataIndex: 'managed_by', key: 'managed_by' },
      ];
      async function loadSys() {
        try {
          const r = await api.get(apiUrl('settings/system'));
          sys.value = r.system; sysDefaults.value = r.defaults;
          schedules.value = r.schedules || []; scheduleNote.value = r.schedule_note || '';
        } catch (e) { console.error(e); }
      }
      async function saveSys() {
        sysSaving.value = true;
        try {
          const r = await api.post(apiUrl('settings/system'), sys.value);
          sys.value = r.system;
          sysMsg.value = { text: r.message || '系统配置已保存', type: 'success' };
        } catch (e) { sysMsg.value = { text: e.message || '保存失败', type: 'error' }; }
        sysSaving.value = false;
      }
      function resetSys() {
        sys.value = JSON.parse(JSON.stringify(sysDefaults.value));
        sysMsg.value = { text: '已填入默认值（尚未保存，点「保存系统配置」生效）', type: 'info' };
      }
      onMounted(async () => {
        try {
          const r = await api.get(apiUrl('settings'));
          rules.value = r.rules; llm.value = r.llm;
        } catch (e) { console.error(e); }
        await loadSys();
        await loadLlmStats();
        loading.value = false;
      });
      const goIndicators = () => { window.location.hash = '#/backtest/indicators'; };
      const goTasks = () => { window.location.hash = '#/settings/tasks'; };
      const save = async () => {
        saving.value = true;
        try {
          await api.post(apiUrl('settings'), { rules: rules.value, llm: llm.value });
          msg.value = { text: '配置已保存（生成新规则版本），下次运行生效', type: 'success' };
        } catch (e) { msg.value = { text: e.message, type: 'error' }; }
        saving.value = false;
      };
      const reset = async () => {
        try {
          const r = await api.post(apiUrl('settings'), { action: 'reset_rules' });
          rules.value = r.rules;
          msg.value = { text: '已恢复默认规则', type: 'info' };
        } catch (e) { msg.value = { text: e.message, type: 'error' }; }
      };
      const testLlm = async () => {
        testing.value = true;
        try {
          const r = await api.post(apiUrl('settings'), {
            action: 'test_llm', llm_api_base: llm.value.api_base,
            llm_api_key: llm.value.api_key, llm_model: llm.value.model,
          });
          msg.value = { text: r.message, type: r.ok ? 'success' : 'error' };
          await loadLlmStats();      // 这次测试已落库，立即反映到统计里
        } catch (e) { msg.value = { text: e.message, type: 'error' }; }
        testing.value = false;
      };
      return { rules, llm, loading, saving, testing, msg, save, reset, testLlm, goIndicators,
               sys, schedules, scheduleNote, sysSaving, sysMsg, sourceLabels, schedCols,
               saveSys, resetSys, goTasks,
               llmStats, statDays, statLoading, statCols, recentCols, loadLlmStats,
               pctText, secText, rateColor, llmStateLabel, llmStateColor };
    },
  };

  // ---------- 任务状态（PRD §9.3 可观测性）----------
  // 消费 GET /api/tasks：执行记录 + 回测队列概览 + 白名单手动重跑（服务端限流）
  const TASK_STATUS = {
    running:   { label: '执行中', color: 'processing' },
    succeeded: { label: '成功',   color: 'success' },
    failed:    { label: '失败',   color: 'error' },
    skipped:   { label: '跳过',   color: 'warning' },
  };
  const Tasks = {
    template: `
      <div>
        <h2 class="page-title">任务状态</h2>
        <p class="page-desc">定时任务与异步任务的最近执行记录。手动重跑受服务端限流（同一任务 {{ cooldownSec }} 秒一次）。</p>
        <a-alert v-if="msg.text" :type="msg.type" :message="msg.text" show-icon closable
                 style="margin-bottom:16px" @close="msg.text=''" />

        <a-card title="回测队列概览" size="small">
          <div style="display:flex;gap:32px;flex-wrap:wrap;align-items:center">
            <span v-for="s in queueOrder" :key="s" style="display:inline-flex;align-items:baseline;gap:6px">
              <a-tag :color="(BT_STATUS[s] || {}).color">{{ (BT_STATUS[s] || {}).label || s }}</a-tag>
              <span class="mono" style="font-size:20px;font-weight:600">{{ queue[s] || 0 }}</span>
            </span>
            <a @click="go('#/backtest')">去回测管理</a>
          </div>
          <div style="margin-top:8px;color:rgba(0,0,0,.45);font-size:12px">
            worker 常驻轮询取任务；卡在执行中的可用下方「回测重新排队」自救。
          </div>
        </a-card>

        <a-card title="手动重跑" size="small" style="margin-top:12px">
          <a-table :dataSource="tasks" :columns="taskCols" size="small" :pagination="false" rowKey="name">
            <template #bodyCell="{ column, record }">
              <template v-if="column.key === 'label'">
                <div>{{ record.label }}</div>
                <div class="mono" style="font-size:11px;color:rgba(0,0,0,.45)">{{ record.name }}</div>
              </template>
              <template v-else-if="column.key === 'note'">
                <span style="font-size:12px;color:rgba(0,0,0,.65)">{{ record.note }}</span>
              </template>
              <template v-else-if="column.key === 'kind'">
                <a-tag :color="record.kind === 'dao' ? 'purple' : 'blue'">
                  {{ record.kind === 'dao' ? '同步返回' : '后台子进程' }}
                </a-tag>
              </template>
              <template v-else-if="column.key === 'act'">
                <a-popconfirm :title="'确认立即执行「' + record.label + '」？'" ok-text="执行" cancel-text="取消"
                              @confirm="runTask(record)">
                  <a-button size="small" type="primary" :loading="running === record.name"
                            :disabled="leftOf(record.name) > 0">
                    {{ leftOf(record.name) > 0 ? leftOf(record.name) + 's 后可重跑' : '立即执行' }}
                  </a-button>
                </a-popconfirm>
              </template>
            </template>
          </a-table>
          <div style="margin-top:8px;color:rgba(0,0,0,.45);font-size:12px">
            任务名走服务端固定白名单（不接受自定义命令）。限流以执行记录落库时间判定，服务重启也不会绕过。
          </div>
        </a-card>

        <a-card size="small" style="margin-top:12px">
          <template #title>
            <span>执行记录</span>
            <span style="margin-left:8px;color:rgba(0,0,0,.45);font-size:12px;font-weight:400">
              最近 {{ limit }} 条 · 有执行中任务时自动 5 秒刷新
            </span>
          </template>
          <template #extra>
            <a-space>
              <a-select v-model:value="fltName" style="width:220px" size="small" allowClear
                        placeholder="按任务名筛选" @change="load()">
                <a-select-option v-for="n in nameOptions" :key="n" :value="n">{{ logLabel(n) }}</a-select-option>
              </a-select>
              <a-select v-model:value="limit" style="width:110px" size="small" @change="load()">
                <a-select-option :value="30">30 条</a-select-option>
                <a-select-option :value="50">50 条</a-select-option>
                <a-select-option :value="100">100 条</a-select-option>
                <a-select-option :value="200">200 条</a-select-option>
              </a-select>
              <a-button size="small" :loading="loading" @click="load()">刷新</a-button>
            </a-space>
          </template>
          <a-table :dataSource="logs" :columns="logCols" size="small" :loading="loading"
                   rowKey="id" :pagination="{ pageSize: 20, showTotal: (t) => '共 ' + t + ' 条' }"
                   :scroll="{ x: 900 }">
            <template #bodyCell="{ column, record }">
              <template v-if="column.key === 'task'">
                <div>{{ logLabel(record.task_name) }}</div>
                <div class="mono" style="font-size:11px;color:rgba(0,0,0,.45)">{{ record.task_name }}</div>
              </template>
              <template v-else-if="column.key === 'status'">
                <a-tag :color="(TASK_STATUS[record.status] || {}).color">
                  {{ (TASK_STATUS[record.status] || {}).label || record.status }}
                </a-tag>
              </template>
              <template v-else-if="column.key === 'dur'">
                <span class="mono">{{ durText(record) }}</span>
              </template>
              <template v-else-if="column.key === 'msg'">
                <span v-if="!record.message" style="color:rgba(0,0,0,.25)">—</span>
                <a v-else @click="showMsg(record)" :class="record.status === 'failed' ? 'bt-err' : ''">
                  {{ shortMsg(record.message) }}
                </a>
              </template>
            </template>
          </a-table>
          <div v-if="!loading && !logs.length" style="color:rgba(0,0,0,.45);font-size:12px;margin-top:8px">
            暂无执行记录。定时任务由宿主机 crontab 触发（08:00 同步 / 22:00 pipeline / 周日 08:15 日历），
            首次部署后未到调度点时这里为空属正常。
          </div>
        </a-card>

        <a-modal v-model:open="msgOpen" :title="msgTitle" :footer="null" width="720px">
          <pre class="mono" style="max-height:420px;overflow:auto;white-space:pre-wrap;word-break:break-all;font-size:12px;margin:0">{{ msgBody }}</pre>
        </a-modal>
      </div>`,
    setup() {
      const logs = ref([]);
      const tasks = ref([]);
      const queue = ref({});
      const logLabels = ref({});
      const cooldownSec = ref(300);
      const cooldownLeft = ref({});
      const loading = ref(false);
      const running = ref('');
      const limit = ref(30);
      const fltName = ref(undefined);
      const msg = ref({ text: '', type: 'info' });
      const msgOpen = ref(false);
      const msgTitle = ref('');
      const msgBody = ref('');
      let pollTimer = null;
      let tickTimer = null;

      const queueOrder = ['pending', 'running', 'succeeded', 'failed'];
      const taskCols = [
        { title: '任务', key: 'label', width: 200 },
        { title: '说明', key: 'note' },
        { title: '执行方式', key: 'kind', width: 120 },
        { title: '操作', key: 'act', width: 150 },
      ];
      const logCols = [
        { title: '任务', key: 'task', width: 220 },
        { title: '开始时间', dataIndex: 'started_at', key: 'st', width: 170 },
        { title: '状态', key: 'status', width: 90 },
        { title: '耗时', key: 'dur', width: 90 },
        { title: '结束时间', dataIndex: 'finished_at', key: 'ft', width: 170 },
        { title: '输出 / 错误摘要', key: 'msg' },
      ];
      // 筛选下拉：已出现过的任务名 ∪ 已知标签（没跑过的定时任务也能选）
      const nameOptions = computed(() => {
        const s = new Set(logs.value.map(r => r.task_name));
        Object.keys(logLabels.value).forEach(k => s.add(k));
        return [...s].sort();
      });
      const logLabel = (n) => logLabels.value[n] || n;
      const durText = (r) => {
        if (r.status === 'running') return '进行中';
        const v = r.duration_sec;
        if (v == null || v === '') return '—';
        const n = Number(v);
        return n >= 60 ? (n / 60).toFixed(1) + ' 分' : n.toFixed(2) + ' 秒';
      };
      const shortMsg = (m) => {
        const s = String(m || '').replace(/\s+/g, ' ').trim();
        return s.length > 60 ? s.slice(0, 60) + '…' : s;
      };
      function showMsg(r) {
        msgTitle.value = logLabel(r.task_name) + ' · ' + (r.started_at || '');
        msgBody.value = r.message || '';
        msgOpen.value = true;
      }
      const leftOf = (name) => cooldownLeft.value[name] || 0;

      async function load(silent) {
        if (!silent) loading.value = true;
        try {
          const qs = new URLSearchParams({ limit: String(limit.value) });
          if (fltName.value) qs.set('task_name', fltName.value);
          const d = await api.get(apiUrl('tasks?' + qs));
          logs.value = d.logs || [];
          queue.value = d.backtest_queue || {};
          tasks.value = d.tasks || [];
          logLabels.value = d.log_labels || {};
          cooldownSec.value = d.cooldown_sec || 300;
          cooldownLeft.value = d.cooldown_left || {};
          armPoll();
        } catch (e) {
          if (!silent) { msg.value = { text: e.message || '任务记录加载失败', type: 'error' }; }
        }
        if (!silent) loading.value = false;
      }
      // 有 running 记录或限流倒计时未走完 → 5s 轮询；否则停（不做无谓请求）
      function armPoll() {
        const active = logs.value.some(r => r.status === 'running')
          || Object.values(cooldownLeft.value).some(v => v > 0);
        if (active && !pollTimer) pollTimer = setInterval(() => load(true), 5000);
        if (!active && pollTimer) { clearInterval(pollTimer); pollTimer = null; }
      }

      async function runTask(record) {
        running.value = record.name;
        try {
          const r = await api.post(apiUrl('tasks/' + record.name + '/run'), {});
          // dao 类同步返回 requeued 数；子进程类返回「已后台启动」
          msg.value = { text: r.message || '已触发', type: 'success' };
          await load();
        } catch (e) {
          // 429 限流 / 400 非白名单：api.req 已把服务端 message 抛出来，如实展示
          msg.value = { text: e.message || '触发失败', type: 'error' };
          await load(true);
        }
        running.value = '';
      }

      const go = (h) => { window.location.hash = h; };
      onMounted(() => {
        load();
        // 本地倒计时：让「Ns 后可重跑」逐秒走，不必等 5s 轮询
        tickTimer = setInterval(() => {
          const next = {};
          let any = false;
          for (const [k, v] of Object.entries(cooldownLeft.value)) {
            if (v > 1) { next[k] = v - 1; any = true; }
          }
          cooldownLeft.value = next;
          if (!any) armPoll();
        }, 1000);
      });
      onBeforeUnmount(() => {
        if (pollTimer) clearInterval(pollTimer);
        if (tickTimer) clearInterval(tickTimer);
      });

      return { logs, tasks, queue, queueOrder, loading, running, limit, fltName, msg,
               msgOpen, msgTitle, msgBody, cooldownSec, nameOptions,
               taskCols, logCols, TASK_STATUS, BT_STATUS,
               logLabel, durText, shortMsg, showMsg, leftOf, load, runTask, go };
    },
  };

  // ---------- 根应用 + hash 路由 ----------
  const App = {
    components: { LoginPage, AppLayout, Home, KlinePanel, RunsList, ReportDetail, StockDetail,
                  Pool, Watchlist, Groups, AddWatchModal,
                  Backtest, BacktestTasks, BacktestDetail, BacktestCompare, Indicators, Settings, Tasks },
    template: `
      <a-config-provider :locale="zhCN">
        <component v-if="isLogin" :is="'LoginPage'"></component>
        <AppLayout v-else :page="currentPage" :pageParams="pageParams" :routeName="routeName" />
      </a-config-provider>
    `,
    setup() {
      // PRD §4.2：无路径/空 hash 一律落首页 #/home；#/dashboard 作为 1.x 兼容别名
      const parseRoute = () => {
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
        // PRD §4.1：任务状态是「配置管理」第三块 → #/settings/tasks
        if (name === 'settings' && seg[1] === 'tasks') return { name: 'tasks', params: {} };
        return { name, params: { id: seg[1], market: seg[1], code: seg[2] } };
      };
      const r = ref(parseRoute());
      window.addEventListener('hashchange', () => {
        r.value = parseRoute();
        window.scrollTo(0, 0);
      });
      const isLogin = computed(() => r.value.name === 'login');
      // 传组件对象（而非字符串），AppLayout 内 <component :is> 才能解析
      const pageMap = {
        home: Home, pool: Pool, reports: RunsList, report: ReportDetail,
        stock: StockDetail, backtest: BacktestTasks, 'bt-detail': BacktestDetail,
        'bt-compare': BacktestCompare, accuracy: Backtest, indicators: Indicators,
        settings: Settings, tasks: Tasks,
      };
      const currentPage = computed(() => pageMap[r.value.name] || Home);
      const pageParams = computed(() => r.value.params);
      const routeName = computed(() => r.value.name);
      onMounted(async () => {
        if (r.value.name !== 'login') {
          try {
            const m = await api.get(apiUrl('me'));
            sessionStorage.setItem('user', m.username);
            sessionStorage.setItem('csrf', m.csrf_token);
          } catch (e) { /* 已跳转登录 */ }
        }
      });
      // antd 默认 en_US：Modal/Popconfirm 会显示 OK/Cancel、空表显示 No data。
      // 全站中文界面必须显式注入 zh_CN（否则确认按钮是英文，用户不知道点哪个）。
      return { isLogin, currentPage, pageParams, routeName, zhCN };
    },
  };

const app = createApp(App);
app.use(Antd);
// 全局注册页面组件，确保 <component :is="字符串"> 在任意层级可解析
app.component('LoginPage', LoginPage);
app.component('AppLayout', AppLayout);
app.component('Home', Home);
app.component('KlinePanel', KlinePanel);
app.component('RunsList', RunsList);
app.component('ReportDetail', ReportDetail);
app.component('StockDetail', StockDetail);
app.component('Pool', Pool);
app.component('Watchlist', Watchlist);
app.component('Groups', Groups);
app.component('AddWatchModal', AddWatchModal);
app.component('Backtest', Backtest);
app.component('BacktestTasks', BacktestTasks);
app.component('BacktestDetail', BacktestDetail);
app.component('BacktestCompare', BacktestCompare);
app.component('Indicators', Indicators);
app.component('Settings', Settings);
app.component('Tasks', Tasks);
app.mount('#app');
