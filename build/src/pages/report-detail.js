/* 报告详情 */
/* 由 build/src/main.js 拆分而来（P2-1），外层缩进保留原样 */
import * as Vue from 'vue';
import { api, apiUrl } from '../core/api.js';
import { confTag, dirTag, fmt, fmtPct } from '../core/format.js';
import { computed, onMounted, ref } from 'vue';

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

export { ReportDetail };
