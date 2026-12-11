/* 报告中心（PRD §7：#/reports） */
/* 由 build/src/main.js 拆分而来（P2-1），外层缩进保留原样 */
import * as Vue from 'vue';
import { api, apiUrl } from '../core/api.js';
import { dirTag, fmt } from '../core/format.js';
import { computed, onMounted, ref } from 'vue';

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

export { RunsList };
