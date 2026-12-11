/* 回测对比（2–5 组：指标表 + 差异归因 + 曲线叠加） */
/* 由 build/src/main.js 拆分而来（P2-1），外层缩进保留原样 */
import * as Vue from 'vue';
import { api, apiUrl } from '../core/api.js';
import { btPctCls, btPctStr } from '../core/backtest-meta.js';
import { echarts } from '../core/charts.js';
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue';

  // ---------- 回测对比（2–5 组：指标表 + 差异归因 + 曲线叠加）----------
  const BacktestCompare = {
    props: ['params'],
    template: `
      <div>
        <h2 class="page-title">
          <a class="link" style="font-size:13px;margin-right:10px" @click="go('#/backtest')">← 任务列表</a>
          回测对比（{{ (data.runs || []).length }} 组）
        </h2>
        <p class="page-desc">指标横向对比 + 参数差异归因 + 净值曲线叠加（各自归一化为累计收益 %，可切换对数倍数视角）。每行最优值高亮，列顺序可按指标排名。历史绩效不代表未来表现。</p>

        <a-card size="small" style="margin-bottom:12px">
          <a-space wrap :size="8">
            <a-button size="small" type="primary" :disabled="!canSave" @click="openSave">保存为对比组</a-button>
            <a-select v-model:value="pickId" size="small" style="width:250px" allow-clear
                      placeholder="我的对比组…" :options="groupOpts" :loading="gLoading" />
            <a-button size="small" :disabled="!pickId" @click="loadGroup">载入</a-button>
            <a-button size="small" danger :disabled="!pickId" @click="removeGroup">删除</a-button>
            <span style="font-size:12px;color:rgba(0,0,0,.45)">{{ groupHint }}</span>
          </a-space>
        </a-card>

        <a-alert v-if="err" type="error" :message="err" show-icon style="margin-bottom:12px" />
        <a-spin :spinning="loading">
          <a-card title="指标对比" size="small" v-if="(data.runs || []).length">
            <div class="flt-bar" style="margin-bottom:8px">
              <span style="font-size:12px;color:rgba(0,0,0,.55);margin-right:6px">按指标排名</span>
              <a-select v-model:value="rankBy" size="small" style="width:140px" :options="rankOpts" />
              <span style="font-size:12px;color:rgba(0,0,0,.45);margin-left:10px">
                列顺序随名次排列；每行<b>最优值</b>以底色标出（回撤按绝对值最小判定）
              </span>
            </div>
            <a-table :dataSource="metricRows" :columns="metricCols" rowKey="key" size="small"
                     :pagination="false" :scroll="{ x: 600 }">
              <template #bodyCell="{ column, record }">
                <template v-if="column.key === 'metric'">
                  {{ record.label }}
                  <span v-if="record.diff" style="color:#fa8c16;font-size:11px;margin-left:4px">差异</span>
                </template>
                <template v-else>
                  <span :class="record.pct ? btPctCls(record.values[column.key]) : ''"
                        :style="record.bestId === column.key ? bestCellStyle : null">{{ cellText(record, column.key) }}</span>
                </template>
              </template>
            </a-table>
          </a-card>

          <a-alert v-if="truncatedText" type="warning" show-icon style="margin-top:12px"
                   message="所选回测的实际数据区间与请求区间不一致 —— 区间不同时比收益没有意义"
                   :description="truncatedText" />

          <a-card title="参数 / 区间差异（只列实际不同的字段）" size="small" style="margin-top:12px" v-if="diffRows.length">
            <a-table :dataSource="diffRows" :columns="diffCols" rowKey="key" size="small" :pagination="false" />
          </a-card>
          <a-alert v-else-if="(data.runs || []).length" type="success" show-icon style="margin-top:12px"
                   message="所选回测的参数、区间与费率完全一致（差异只在数据或执行时点）" />

          <a-card size="small" style="margin-top:12px" v-if="(data.runs || []).length">
            <template #title>净值曲线叠加</template>
            <template #extra>
              <!-- P1-5：对数坐标。归一化收益可为负，log 轴会崩；所以切到对数时
                   纵轴改为「累计净值倍数」（恒正），口径写在图下方，不让人误解 -->
              <a-checkbox v-model:checked="logScale">对数坐标（累计净值倍数）</a-checkbox>
            </template>
            <div ref="chartRef" style="width:100%;height:340px"></div>
            <p style="font-size:12px;color:rgba(0,0,0,.45);margin:8px 0 0">
              <template v-if="logScale">纵轴为累计净值倍数（对数刻度）：长期复利与回撤在倍数视角下更可比，
                1.0 = 初始资金。悬停可看具体倍数与对应收益率。</template>
              <template v-else>纵轴为各自归一化的累计收益 %（线性刻度）。切换「对数坐标」可看倍数视角。</template>
            </p>
          </a-card>
        </a-spin>

        <a-modal v-model:open="saveOpen" title="保存为对比组" ok-text="保存" cancel-text="取消"
                 :confirm-loading="saving" @ok="doSave">
          <a-input v-model:value="saveName" placeholder="对比组名称（唯一，≤128 字）" :maxlength="128" />
          <a-input v-model:value="saveNote" placeholder="备注（可选）" style="margin-top:8px" :maxlength="255" />
          <p style="font-size:12px;color:rgba(0,0,0,.45);margin:10px 0 0">
            将保存当前 {{ ids.length }} 个回测：{{ ids.join('、') }}
          </p>
        </a-modal>
      </div>`,
    setup(props) {
      const data = ref({});
      const loading = ref(true);
      const err = ref('');
      const chartRef = ref(null);
      let chart = null;

      // ---------- 对比组（P1-1）：把当前 id 组合存下来，下次一键复现 ----------
      const groups = ref([]);
      const gLoading = ref(false);
      const pickId = ref(undefined);
      const saveOpen = ref(false);
      const saveName = ref('');
      const saveNote = ref('');
      const saving = ref(false);
      const gMsg = ref({ text: '', type: 'info' });

      // 指标口径：`[key, 标签, 是否百分比, 最优方向]`
      // 最优方向决定"谁算最优"——这是对比页最容易出错的地方：
      //   max      越大越好（收益/夏普/胜率）
      //   min_abs  越接近 0 越好（回撤：-8% 优于 -20%，但 -2% 也优于 +3% 的回撤定义外情况）
      //   min      越小越好（执行耗时）
      //   null     不参与"最优"判定（买入持有是基准、交易笔数无优劣、盈亏比可能无定义）
      const METRICS = [
        ['total_return_pct', '累计收益', true, 'max'],
        ['ann_return_pct', '年化收益', true, 'max'],
        ['max_drawdown_pct', '最大回撤', true, 'min_abs'],
        ['sharpe', '夏普', false, 'max'],
        ['calmar', 'Calmar', false, 'max'],
        ['buy_hold_pct', '买入持有', true, null],
        ['excess_pct', '超额', true, 'max'],
        ['n_trades', '交易笔数', false, null],
        ['win_rate_pct', '胜率', true, 'max'],
        ['profit_factor', '盈亏比', false, 'max'],
        ['duration_sec', '执行耗时(s)', false, 'min'],
      ];
      const ids = computed(() => String(props.params.id || '').split(',').filter(Boolean));

      // ---------- 最优高亮 / 对数坐标（P1-5）----------
      // 最优单元格底色：用淡黄而非红绿，避免和"涨红跌绿"的业务色语义打架
      const bestCellStyle = { background: '#fffbe6', fontWeight: 600, padding: '0 4px', borderRadius: '3px' };
      // 默认线性；切到对数时纵轴必须换成恒正的「累计净值倍数」，见 renderChart
      const logScale = ref(false);

      // ---------- 排名（P1-5）：按选定指标给各回测排座次，列顺序随排名走 ----------
      const rankBy = ref('total_return_pct');
      const rankOpts = computed(() => METRICS.filter(m => m[3])
        .map(([k, label]) => ({ value: k, label })));
      const rankDir = computed(() => {
        const m = METRICS.find(x => x[0] === rankBy.value);
        return m ? m[3] : 'max';
      });
      // 返回 {runId: 名次}（1 起）；指标缺值的排在最后且不占名次，避免拿 None 当倒数第一
      const rankMap = computed(() => {
        const runs = data.value.runs || [];
        const rows = runs
          .filter(r => r[rankBy.value] != null && !Number.isNaN(Number(r[rankBy.value])))
          .map(r => ({ id: String(r.id), v: Number(r[rankBy.value]) }));
        rows.sort((a, b) => rankDir.value === 'min_abs'
          ? Math.abs(a.v) - Math.abs(b.v)
          : rankDir.value === 'min' ? a.v - b.v : b.v - a.v);
        const out = {};
        rows.forEach((x, i) => { out[x.id] = i + 1; });
        return out;
      });
      const orderedRuns = computed(() => {
        const runs = (data.value.runs || []).slice();
        const rk = rankMap.value;
        // 有名次的按名次在前，缺值的保持原顺序排后面
        return runs.sort((a, b) => {
          const ra = rk[String(a.id)], rb = rk[String(b.id)];
          if (ra && rb) return ra - rb;
          if (ra) return -1;
          if (rb) return 1;
          return 0;
        });
      });

      const metricCols = computed(() => [
        { title: '指标', key: 'metric', width: 150, fixed: 'left' },
        ...orderedRuns.value.map(r => {
          const rk = rankMap.value[String(r.id)];
          return {
            title: (rk ? '第' + rk + '名 · ' : '') + '#' + r.id + ' ' + (r.name || ''),
            key: String(r.id), ellipsis: true,
          };
        }),
      ]);
      const metricRows = computed(() => {
        const runs = data.value.runs || [];
        return METRICS.map(([k, label, pct, best]) => {
          const values = {};
          runs.forEach(r => { values[String(r.id)] = r[k]; });
          const uniq = new Set(runs.map(r => JSON.stringify(r[k] == null ? null : r[k])));
          // 每行的最优 run：只对可比的指标算，且必须有 >=2 个有效值才有意义
          let bestId = null;
          const valid = runs.filter(r => r[k] != null && !Number.isNaN(Number(r[k])));
          if (best && valid.length >= 2) {
            const num = (r) => Number(r[k]);
            // 回撤用绝对值比：-8% 优于 -20%；写成 min 会把 -0.1% 判成最差
            const better = best === 'min_abs'
              ? (a, b) => Math.abs(num(b)) < Math.abs(num(a))
              : best === 'min' ? (a, b) => num(b) < num(a)
              : (a, b) => num(b) > num(a);
            bestId = String(valid.reduce((a, b) => (better(a, b) ? b : a)).id);
          }
          return { key: k, label, pct, best, values, diff: uniq.size > 1, bestId };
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
      const diffRows = computed(() => {
        const runs = data.value.runs || [];
        const rows = Object.entries(data.value.diffs || {}).map(([k, vals]) => {
          const row = { key: k, label: DIFF_LABEL[k] || k };
          runs.forEach((r, i) => {
            const v = vals[i];
            row[String(r.id)] = v == null ? '—' : (typeof v === 'object' ? JSON.stringify(v) : String(v));
          });
          return row;
        });
        // P0-6：实际数据区间**永远展示**（不参与 diff 判定）——哪怕两组区间相同，
        // 用户也需要知道"这两组实际跑了多久"，否则无法判断收益差异是否可比。
        if (runs.length) {
          const row = { key: '__data_range', label: '实际数据区间' };
          runs.forEach(r => {
            const d = r.data_range;
            row[String(r.id)] = d && d.start
              ? d.start + ' ~ ' + d.end + (d.bars ? `（${d.bars}根）` : '')
              : '无法确认';
          });
          rows.unshift(row);
        }
        return rows;
      });
      const truncatedText = computed(() => (data.value.runs || [])
        .filter(r => r.coverage_warning)
        .map(r => '#' + r.id + ' ' + r.coverage_warning)
        .join('；'));

      // ---------- 对比组（P1-1）----------
      const canSave = computed(() => ids.value.length >= 2 && ids.value.length <= 5);
      const groupOpts = computed(() => (groups.value || []).map(g => ({
        value: g.id,
        // 失效成员在选项里就标出来：不要等用户点了「载入」才告诉他组里少了东西
        label: g.name + '（' + g.run_ids.length + ' 组'
          + (g.missing && g.missing.length ? `，${g.missing.length} 个已失效` : '') + '）',
        disabled: !g.selectable,
      })));
      const groupHint = computed(() => {
        if (gMsg.value.text) return gMsg.value.text;
        const cur = (groups.value || []).find(g => g.id === pickId.value);
        if (!cur) return groups.value.length
          ? `已保存 ${groups.value.length} 个对比组`
          : '还没有保存过对比组';
        const bits = ['共 ' + cur.run_ids.length + ' 组'];
        if (cur.note) bits.push(cur.note);
        if (cur.missing && cur.missing.length) bits.push(`已失效 #${cur.missing.join(' #')}`);
        bits.push(cur.created_at);
        return bits.join(' · ');
      });

      async function loadGroups() {
        gLoading.value = true;
        try {
          const r = await api.get(apiUrl('backtest/compare-groups'));
          groups.value = r.items || [];
        } catch (e) {
          gMsg.value = { text: '对比组读取失败：' + e.message, type: 'error' };
        } finally {
          gLoading.value = false;
        }
      }
      function openSave() {
        saveName.value = '';
        saveNote.value = '';
        saveOpen.value = true;
      }
      async function doSave() {
        const name = (saveName.value || '').trim();
        if (!name) { gMsg.value = { text: '请填写对比组名称', type: 'error' }; return; }
        saving.value = true;
        try {
          const r = await api.post(apiUrl('backtest/compare-groups'),
            { name, note: saveNote.value, run_ids: ids.value.map(Number) });
          saveOpen.value = false;
          pickId.value = r.id;
          gMsg.value = { text: `已保存「${name}」`, type: 'success' };
          await loadGroups();
        } catch (e) {
          // 重名等服务端可读原因直接展示，不回落到"请求失败"
          gMsg.value = { text: e.message, type: 'error' };
        } finally {
          saving.value = false;
        }
      }
      async function loadGroup() {
        const id = pickId.value;
        if (!id) return;
        const cur = (groups.value || []).find(g => g.id === id);
        // 组里存活成员不足 2 个时，服务端会回 409 并说明原因；
        // 这里先拦一道，避免把用户带到一个只有 1 条曲线的"对比页"
        if (cur && !cur.selectable) {
          gMsg.value = { text: `「${cur.name}」只剩 ${cur.alive ? cur.alive.length : 0} 个有效回测，无法对比`, type: 'error' };
          return;
        }
        loading.value = true; err.value = '';
        try {
          // 服务端直接返回完整 compare 数据：一次往返，避免"读组→再查"之间成员被删
          data.value = await api.get(apiUrl('backtest/compare-groups/' + id));
          gMsg.value = { text: `已载入「${(data.value.group || {}).name || id}」`, type: 'success' };
          await nextTick();
          renderChart();
        } catch (e) {
          err.value = e.message;
          data.value = {};
        } finally {
          loading.value = false;
        }
      }
      async function removeGroup() {
        const id = pickId.value;
        if (!id) return;
        const cur = (groups.value || []).find(g => g.id === id);
        if (!window.confirm(`删除对比组「${(cur && cur.name) || id}」？`)) return;
        try {
          await api.del(apiUrl('backtest/compare-groups/' + id));
          gMsg.value = { text: '已删除', type: 'success' };
          pickId.value = undefined;
          await loadGroups();
        } catch (e) {
          gMsg.value = { text: e.message, type: 'error' };
        }
      }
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
        const LOG = !!logScale.value;
        const series = runs.map((r, i) => {
          const eq = eqMap[String(r.id)] || [];
          const m = new Map(eq.map(x => [x.date, x.equity]));
          const c0 = eq.length ? eq[0].equity : null;
          return {
            name: '#' + r.id + ' ' + (r.name || ''), type: 'line', showSymbol: false, connectNulls: true,
            data: dates.map(d => {
              const v = m.get(d);
              if (v == null || !c0) return null;
              // 对数模式画「累计净值倍数」（恒正）；线性模式画累计收益 %
              if (LOG) { const mul = v / c0; return mul > 0 ? +mul.toFixed(5) : null; }
              return +((v / c0 - 1) * 100).toFixed(2);
            }),
            lineStyle: { width: 1.8, color: COLORS[i % COLORS.length] },
            itemStyle: { color: COLORS[i % COLORS.length] },
            // 对数刻度下 1.0 这条水平线是阅读锚点（初始资金），不画很难判断赚亏
            ...(LOG && i === 0 ? {
              markLine: {
                silent: true, symbol: 'none', animation: false,
                data: [{ yAxis: 1 }],
                lineStyle: { color: '#bfbfbf', type: 'dashed', width: 1 },
                label: { formatter: '初始资金 1.0x', position: 'insideEndTop', fontSize: 10, color: '#8c8c8c' },
              },
            } : {}),
          };
        });
        chart.setOption({
          animation: false,
          tooltip: {
            trigger: 'axis',
            valueFormatter: LOG
              ? (v) => {
                if (v == null) return '—';
                const pct = (v - 1) * 100;
                return v.toFixed(3) + 'x（' + (pct >= 0 ? '+' : '') + pct.toFixed(2) + '%）';
              }
              : (v) => (v == null ? '—' : (v >= 0 ? '+' : '') + v + '%'),
          },
          legend: { top: 0, type: 'scroll' },
          grid: { left: 60, right: 20, top: 36, bottom: 44 },
          xAxis: { type: 'category', data: dates, axisLabel: { fontSize: 11 }, splitLine: { show: false } },
          yAxis: LOG
            ? { type: 'log', logBase: 10, axisLabel: { formatter: '{value}x', fontSize: 11 }, splitLine: { lineStyle: { color: '#f5f5f5' } } }
            : { type: 'value', axisLabel: { formatter: '{value}%', fontSize: 11 }, splitLine: { lineStyle: { color: '#f5f5f5' } } },
          dataZoom: [{ type: 'inside' }, { type: 'slider', bottom: 4, height: 16 }],
          series,
        });
      }
      // 对数开关只影响呈现，不重新拉数据
      watch(logScale, () => renderChart());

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
      onMounted(() => { load(); loadGroups(); window.addEventListener('resize', onResize); });
      onBeforeUnmount(() => {
        window.removeEventListener('resize', onResize);
        if (chart) { chart.dispose(); chart = null; }
      });

      return { data, loading, err, chartRef, metricCols, metricRows, cellText,
               diffRows, diffCols, truncatedText, btPctCls, go,
               bestCellStyle, logScale, rankBy, rankOpts,
               groups, pickId, groupOpts, groupHint, gLoading, gMsg,
               saveOpen, saveName, saveNote, saving, canSave,
               openSave, doSave, loadGroup, removeGroup };
    },
  };

export { BacktestCompare };
