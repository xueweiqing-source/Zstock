/* K 线面板（同花顺风格：蜡烛 + MA + 成交量 + 指标副图） */
/* 由 build/src/main.js 拆分而来（P2-1），外层缩进保留原样 */
import * as Vue from 'vue';
import { api, apiUrl } from '../core/api.js';
import { echarts } from '../core/charts.js';
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue';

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
            <template v-if="modeLabel"> · {{ modeLabel }}</template>
            <template v-if="srcLabel"> · {{ srcLabel }}</template>
          </span>
        </div>
        <a-spin :spinning="loading">
          <div ref="el" :style="{width: '100%', height: height + 'px'}"></div>
          <div v-if="!loading && !rows.length" class="kl-empty">
            {{ emptyHint }}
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
      const modeLabel = ref('');
      const srcLabel = ref('');
      // 美股走东财实时通道、klines 表没有美股回补数据，
      // 空态不能再提示去跑 backfill_klines.py（那条路对美股无效）。
      const emptyHint = computed(() => (props.market || '').toUpperCase() === 'US'
        ? 'K 线数据暂不可用：美股走东财实时通道，源限流或熔断时稍后重试'
        : 'K 线数据暂不可用（可先执行 deploy/backfill_klines.py 回补）');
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
          // 日线本身不必再标"日线"（periodLabel 已说），只标聚合/原生差异
          modeLabel.value = d.period_mode === 'daily' ? '' : (d.period_mode_label || '');
          srcLabel.value = { eastmoney: '东财', tencent: '腾讯', db: '库内回补' }[d.source] || '';
          await nextTick();
          render();
        } catch (e) {
          console.error('K线加载失败:', e);
          rows.value = [];
          modeLabel.value = ''; srcLabel.value = '';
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

      return { el, rows, loading, period, indicator, days, fqLabel, periodLabel,
               modeLabel, srcLabel, emptyHint };
    },
  };

export { KlinePanel };
