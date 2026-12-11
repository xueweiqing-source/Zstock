/* 回测任务详情（指标 / 曲线 / 交易明细 / 分标的） */
/* 由 build/src/main.js 拆分而来（P2-1），外层缩进保留原样 */
import * as Vue from 'vue';
import { api, apiUrl } from '../core/api.js';
import { BT_STATUS, BT_STRATEGY, btPctCls, btPctStr } from '../core/backtest-meta.js';
import { echarts } from '../core/charts.js';
import { fmt } from '../core/format.js';
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue';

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

          <a-alert v-if="run.coverage_truncated" type="warning" show-icon style="margin-top:12px"
                   message="回测区间被静默截断：实际参与计算的数据少于所选区间"
                   :description="run.coverage_warning" />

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
              <a-descriptions-item label="实际数据区间">{{ dataRangeText }}</a-descriptions-item>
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
      // P0-6：实际参与计算的数据区间（由净值曲线首末日反推，与「所选区间」不是一回事）
      const dataRangeText = computed(() => {
        const d = run.value.data_range;
        if (!d || !d.start) return '无法确认（无净值曲线）';
        const bars = d.bars ? ` · ${d.bars} 根 bar` : '';
        const req = [run.value.start_date, run.value.end_date].filter(Boolean).join(' ~ ');
        const tail = req && run.value.coverage_truncated ? `（所选 ${req}）` : '';
        return d.start + ' ~ ' + d.end + bars + tail;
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
        BT_STATUS, strategyLabel, paramsText, universeText, ivText, dataRangeText,
        psCols, psKey, tradeCols, tradePager, onTradePage,
        fmt, btPctCls, btPctStr, go,
      };
    },
  };

export { BacktestDetail };
