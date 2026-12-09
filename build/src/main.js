/* Zstock 前端入口（esbuild 打包：vue + ant-design-vue + echarts + 页面逻辑） */
import { createApp, ref, reactive, computed, onMounted, watch, h, onBeforeUnmount, nextTick } from 'vue';
import * as Vue from 'vue';
import Antd from 'ant-design-vue';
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
    { key: '#/runs', label: '报告中心' },
    { key: '#/backtest', label: '回测与准确率' },
    { key: '#/settings', label: '规则与研判' },
  ];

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
        const name = props.routeName || 'home';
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
            <span style="float:right">
              <a-button size="small" :loading="predLoading" @click="loadPred">刷新</a-button>
            </span>
          </template>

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
          if (!runId.value && runs.value.length) runId.value = runs.value[0].run_id;
        } catch (e) { console.error(e); }
      }

      function reloadPred() { flt.page = 1; loadPred(); }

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
        runs, runId, run, summary, pred, predLoading, flt, pager, predCols,
        rowKey, rowClick, applyFlt, onTableChange, reloadPred, loadPred,
        drawer, openKline,
        pctCls, signed, pctStr, amtStr, shortTime, relTime, trendClass,
        fmt, dirTag, confTag, go: (h) => { window.location.hash = h; },
      };
    },
  };

  // ---------- 报告中心 ----------
  const RunsList = {
    template: `
      <div>
        <h2 class="page-title">报告中心</h2>
        <p class="page-desc">历史报告列表，点击行内链接查看明细</p>
        <a-table :dataSource="rows" :columns="cols" rowKey="run_id" :loading="loading" :pagination="{ pageSize: 10 }">
          <template #bodyCell="{ column, record }">
            <template v-if="column.key === 'trend'">
              <a-tag :color="dirTag(record.market_trend)">{{ record.market_trend || '—' }}</a-tag>
            </template>
            <template v-if="column.key === 'score'">{{ fmt(record.market_score, 1) }}</template>
            <template v-if="column.key === 'action'">
              <a @click="go('#/report/' + record.run_id)">查看</a>
            </template>
          </template>
        </a-table>
      </div>`,
    setup() {
      const rows = ref([]); const loading = ref(true);
      const cols = [
        { title: '期号', dataIndex: 'run_id', key: 'id', sorter: (a, b) => a.run_id.localeCompare(b.run_id) },
        { title: '生成时间', dataIndex: 'generated_at', key: 'time' },
        { title: '执行日', dataIndex: 'weekday', key: 'wd' },
        { title: '消息窗口', dataIndex: 'news_window', key: 'window', ellipsis: true },
        { title: '大盘', key: 'trend' },
        { title: '综合分', key: 'score' },
        { title: '样本股', dataIndex: 'stock_count', key: 'n' },
        { title: '消息', dataIndex: 'news_count', key: 'news' },
        { title: '操作', key: 'action' },
      ];
      onMounted(async () => {
        try { rows.value = (await api.get(apiUrl('runs'))).runs; } catch (e) { console.error(e); }
        loading.value = false;
      });
      return { rows, loading, cols, fmt, dirTag, go: (h) => window.location.hash = h };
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
        } catch (e) { console.error(e); }
      });
      return {
        run, stocks, factors, risks, stockCols, reportUrl, fmt, fmtPct, dirTag, confTag,
        goStock: (rec) => window.location.hash = `#/stock/${rec.market}/${rec.code}`,
        openFull: () => window.open(reportUrl.value, '_blank'),
      };
    },
  };

  // ---------- 个股详情 ----------
  const StockDetail = {
    props: ['params'],
    components: { KlinePanel },
    template: `
      <div>
        <h2 class="page-title">{{ stock.name || '—' }}
          <span class="mono" style="color:rgba(0,0,0,.45);font-size:13px">{{ stock.code }}.{{ stock.market }}</span>
        </h2>
        <p class="page-desc">三层评分与历史预测对账 · K 线支持日/周/月与 MACD/KDJ/RSI 切换</p>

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
                <a class="link" @click="go('#/report/' + record.run_id)">{{ record.run_id }}</a>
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
        stock, latest, histCols, fmt, fmtPct, dirTag, confTag,
        go: (h) => window.location.hash = h,
      };
    },
  };

  // ---------- 回测 ----------
  const Backtest = {
    template: `
      <div>
        <h2 class="page-title">回测与准确率</h2>
        <p class="page-desc">对账口径：预测时点价格 vs 当前价格实际涨跌。看涨=实际上涨；看跌=实际下跌；震荡=|涨跌|&lt;阈值。</p>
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
      };
    },
  };

  // ---------- 设置 ----------
  const Settings = {
    template: `
      <div>
        <h2 class="page-title">规则与研判</h2>
        <p class="page-desc">参数修改后下次运行生效，历史报告不变。</p>
        <a-spin :spinning="loading">
          <a-alert v-if="msg.text" :type="msg.type" :message="msg.text" show-icon closable style="margin-bottom:16px" @close="msg.text=''" />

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
          </a-card>

          <a-card title="说明" size="small" style="margin-top:12px">
            <p style="margin:0;color:rgba(0,0,0,.65);font-size:13px;line-height:1.8">
              修改只影响之后的运行，已生成的历史报告与回测记录不变。规则调整后建议观察 3-5 期命中率变化再决定是否回调。
              分档类参数（营收/净利/ROE）为 JSON 数组格式 <code class="mono">[[阈值,加分],...]</code>，如需调整请用 API 或直接编辑服务器
              <code class="mono">data/rules_config.json</code>。
            </p>
          </a-card>
        </a-spin>
      </div>`,
    setup() {
      const rules = ref({}); const llm = ref({}); const loading = ref(true);
      const saving = ref(false); const testing = ref(false);
      const msg = ref({ text: '', type: 'success' });
      onMounted(async () => {
        try {
          const r = await api.get(apiUrl('settings'));
          rules.value = r.rules; llm.value = r.llm;
        } catch (e) { console.error(e); }
        loading.value = false;
      });
      const save = async () => {
        saving.value = true;
        try {
          await api.post(apiUrl('settings'), { rules: rules.value, llm: llm.value });
          msg.value = { text: '配置已保存，下次运行生效', type: 'success' };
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
        } catch (e) { msg.value = { text: e.message, type: 'error' }; }
        testing.value = false;
      };
      return { rules, llm, loading, saving, testing, msg, save, reset, testLlm };
    },
  };

  // ---------- 根应用 + hash 路由 ----------
  const App = {
    components: { LoginPage, AppLayout, Home, KlinePanel, RunsList, ReportDetail, StockDetail, Backtest, Settings },
    template: `
      <component v-if="isLogin" :is="'LoginPage'"></component>
      <AppLayout v-else :page="currentPage" :pageParams="pageParams" :routeName="routeName" />
    `,
    setup() {
      // PRD §4.2：无路径/空 hash 一律落首页 #/home；#/dashboard 作为 1.x 兼容别名
      const parseRoute = () => {
        const h = (window.location.hash || '#/home').slice(1);
        const seg = h.split('/').filter(Boolean);
        let name = seg[0] || 'home';
        if (name === 'dashboard') name = 'home';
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
        home: Home, runs: RunsList, report: ReportDetail,
        stock: StockDetail, backtest: Backtest, settings: Settings,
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
      return { isLogin, currentPage, pageParams, routeName };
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
app.component('Backtest', Backtest);
app.component('Settings', Settings);
app.mount('#app');
