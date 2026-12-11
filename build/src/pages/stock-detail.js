/* 个股详情 */
/* 由 build/src/main.js 拆分而来（P2-1），外层缩进保留原样 */
import * as Vue from 'vue';
import { AddWatchModal } from '../components/add-watch-modal.js';
import { KlinePanel } from '../components/kline-panel.js';
import { api, apiUrl } from '../core/api.js';
import { confTag, curSymbol, dirTag, fmt, fmtMoney, fmtPct } from '../core/format.js';
import { computed, onMounted, ref } from 'vue';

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
        <p class="page-desc">{{ pageDesc }}</p>
        <AddWatchModal v-model:open="addOpen" :code="params.code || ''" :market="params.market || ''"
                       :name="stock.name || ''" @added="addMsg = '已加入自选'" />

        <!-- 美股（PRD §6.3）：底座已落库但未纳入预测流水线。如实标注缺口，不估算评分 -->
        <template v-if="stock.predicted === false">
          <a-alert type="info" show-icon style="margin-bottom:12px"
                   :message="stock.note || '该标的暂未纳入每日预测流水线'" />
          <a-descriptions bordered size="small" :column="4" style="margin-bottom:16px">
            <a-descriptions-item label="币种">{{ master.currency || quote.currency || '—' }}</a-descriptions-item>
            <a-descriptions-item label="行业">{{ master.industry || '—' }}</a-descriptions-item>
            <a-descriptions-item label="上市日期">{{ master.list_date || '—' }}</a-descriptions-item>
            <a-descriptions-item label="状态">{{ statusText(master.status) }}</a-descriptions-item>
            <a-descriptions-item label="英文名" :span="2">{{ master.name_en || quote.name_en || '—' }}</a-descriptions-item>
            <a-descriptions-item label="热点" :span="2">
              <a-tag v-if="master.is_hot" color="orange">成交额榜第 {{ master.hot_rank }}</a-tag>
              <span v-else style="color:rgba(0,0,0,.45)">非热点</span>
            </a-descriptions-item>
          </a-descriptions>

          <a-card size="small" style="margin-bottom:16px">
            <template #title><span style="font-size:15px;font-weight:600">实时快照</span></template>
            <template #extra>
              <span style="font-size:12px;color:rgba(0,0,0,.45)">
                {{ quote.quote_time ? '行情时间 ' + quote.quote_time + '（市场本地时间）' : '' }}
              </span>
            </template>
            <a-empty v-if="!hasQuote" description="行情源暂不可用，无实时快照（不展示估算值）" />
            <a-descriptions v-else bordered size="small" :column="4">
              <a-descriptions-item label="现价">{{ curSym }}{{ fmt(quote.price, 2) }}</a-descriptions-item>
              <a-descriptions-item label="涨跌幅">
                <span :style="{color: quote.change_pct >= 0 ? '#cf1322' : '#389e0d'}">{{ fmtPct(quote.change_pct) }}</span>
              </a-descriptions-item>
              <a-descriptions-item label="今开 / 昨收">{{ fmt(quote.open, 2) }} / {{ fmt(quote.prev_close, 2) }}</a-descriptions-item>
              <a-descriptions-item label="最高 / 最低">{{ fmt(quote.high, 2) }} / {{ fmt(quote.low, 2) }}</a-descriptions-item>
              <a-descriptions-item label="PE(TTM)">{{ fmt(quote.pe_ttm, 2) }}</a-descriptions-item>
              <a-descriptions-item label="PB">{{ fmt(quote.pb, 2) }}</a-descriptions-item>
              <a-descriptions-item label="股息率">{{ quote.dividend_yield != null ? fmt(quote.dividend_yield, 2) + '%' : '—' }}</a-descriptions-item>
              <a-descriptions-item label="52周高 / 低">{{ fmt(quote.w52_high, 2) }} / {{ fmt(quote.w52_low, 2) }}</a-descriptions-item>
              <a-descriptions-item label="成交量">{{ fmt(quote.volume, 0) }} {{ quote.volume_unit || '' }}</a-descriptions-item>
              <a-descriptions-item label="成交额">{{ fmtMoney(quote.amount_wan, 'wan', quote.currency || master.currency) }}</a-descriptions-item>
              <a-descriptions-item label="总市值">{{ fmtMoney(quote.mcap_yi, 'yi', quote.currency || master.currency) }}</a-descriptions-item>
              <a-descriptions-item label="换手率">{{ quote.turnover != null ? fmt(quote.turnover, 2) + '%' : '—' }}</a-descriptions-item>
            </a-descriptions>
          </a-card>
        </template>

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

        <a-card v-if="stock.predicted !== false" title="历史预测与对账" size="small" style="margin-top:16px">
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

      // 美股无预测记录时后端回落 master + quote（predicted=false）；
      // 这里只做展示，绝不给缺失字段补默认值冒充真实评分。
      const master = computed(() => stock.value.master || {});
      const quote = computed(() => stock.value.quote || {});
      const hasQuote = computed(() => quote.value.price != null);
      const curSym = computed(() => curSymbol(master.value.currency || quote.value.currency));
      const statusText = (s) => ({ active: '正常交易', delisted: '已退市',
                                   suspended: '停牌' }[s] || s || '—');
      const pageDesc = computed(() => stock.value.predicted === false
        ? '行情与 K 线（美股暂未纳入预测）· K 线支持日/周/月与 MACD/KDJ/RSI 切换'
        : '三层评分与历史预测对账 · K 线支持日/周/月与 MACD/KDJ/RSI 切换');

      onMounted(async () => {
        try {
          stock.value = await api.get(apiUrl('stock/' + props.params.market + '/' + props.params.code));
          latest.value = stock.value.latest || {};
        } catch (e) { console.error(e); }
      });

      return {
        stock, latest, histCols, fmt, fmtPct, dirTag, confTag, addOpen, addMsg,
        master, quote, hasQuote, curSym, statusText, pageDesc, fmtMoney,
        go: (h) => window.location.hash = h,
      };
    },
  };

export { StockDetail };
