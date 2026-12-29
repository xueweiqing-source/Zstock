/* 烟蒂股榜单：连续分红 + 高股息 + 同行盈利领先的全市场筛选结果（手动触发） */
import * as Vue from 'vue';   // 模板预编译产物依赖模块内的 Vue 命名空间绑定，勿删
import { api, apiUrl } from '../core/api.js';
import { useStickyHeader } from '../core/sticky.js';
import { reactive, ref, computed, onMounted } from 'vue';

const GROUP_LABEL = { normal: '一般行业', financial: '金融分组' };

const ValueScreen = {
  emits: ['analyze'],
  template: `
    <div>
      <a-alert v-if="meta" type="info" show-icon style="margin-bottom:12px">
        <template #message>本期口径</template>
        <template #description>
          <ul style="margin:0;padding-left:18px">
            <li v-for="(r, i) in meta.rules" :key="i">{{ r }}</li>
            <li v-for="(n, i) in meta.notes" :key="'n' + i" style="color:rgba(0,0,0,.55)">{{ n }}</li>
          </ul>
        </template>
      </a-alert>

      <a-card size="small" style="margin-bottom:12px">
        <a-space wrap>
          <a-select v-model:value="q.market" style="width:120px" @change="load">
            <a-select-option value="">A股 + 港股</a-select-option>
            <a-select-option value="A">仅 A 股</a-select-option>
            <a-select-option value="HK">仅港股</a-select-option>
          </a-select>
          <a-select v-model:value="q.group_kind" style="width:130px" @change="load">
            <a-select-option value="">全部分组</a-select-option>
            <a-select-option value="normal">一般行业</a-select-option>
            <a-select-option value="financial">金融分组</a-select-option>
          </a-select>
          <a-select v-model:value="q.run_id" style="width:230px" @change="loadRun">
            <a-select-option v-for="r in runs" :key="r.run_id" :value="r.run_id">
              {{ String(r.trade_date).slice(0, 10) }}（{{ r.markets }}·{{ statusLabel(r.status) }}）
            </a-select-option>
          </a-select>
          <a-button @click="load">刷新</a-button>
          <a-button type="primary" :loading="refreshing" @click="refresh">
            {{ refreshing ? '筛选进行中…' : '立即重跑' }}
          </a-button>
          <a-button :disabled="!rows.length" @click="exportCsv">导出 CSV</a-button>
        </a-space>
      </a-card>

      <a-alert v-if="error" type="error" show-icon style="margin-bottom:12px" :message="error" />
      <a-alert v-else-if="!run" type="warning" show-icon style="margin-bottom:12px"
               message="还没有成功运行的榜单，点「立即重跑」开始第一次筛选（约 3–10 分钟）。" />

      <template v-if="run">
        <a-card size="small" style="margin-bottom:12px">
          <a-descriptions :column="4" size="small" bordered>
            <a-descriptions-item label="交易日">{{ String(run.trade_date).slice(0, 10) }}</a-descriptions-item>
            <a-descriptions-item label="市场">{{ run.markets }}</a-descriptions-item>
            <a-descriptions-item label="状态">{{ statusLabel(run.status) }}</a-descriptions-item>
            <a-descriptions-item label="入榜数">{{ total }}（达标股全部入榜，不截断）</a-descriptions-item>
            <a-descriptions-item label="开始">{{ run.started_at }}</a-descriptions-item>
            <a-descriptions-item label="结束">{{ run.finished_at || '—' }}</a-descriptions-item>
            <a-descriptions-item label="运行号">{{ run.run_id }}</a-descriptions-item>
            <a-descriptions-item label="错误">{{ run.error || '—' }}</a-descriptions-item>
          </a-descriptions>
          <div v-if="stageText" style="margin-top:8px;font-size:12px;color:rgba(0,0,0,.55)">{{ stageText }}</div>
        </a-card>

        <a-card size="small">
          <div ref="tableWrap">
          <a-table :data-source="rows" :columns="columns" :loading="loading" size="small"
                   row-key="rowKey" :pagination="false" :scroll="{ x: 1500 }" :sticky="stickyCfg"
                   :custom-row="customRow" @change="onSort">
            <template #bodyCell="{ column, record }">
              <template v-if="column.key === 'name'">
                <a @click.prevent="openDetail(record)">{{ record.name }}</a>
                <span style="color:rgba(0,0,0,.45)">（{{ record.code }}）</span>
                <a-tag v-if="record.note && record.note.indexOf('股息率需复核') >= 0"
                       color="volcano" style="margin-left:2px">待核</a-tag>
              </template>
              <template v-else-if="column.key === 'market'">{{ record.market }}</template>
              <template v-else-if="column.key === 'industry'">{{ record.industry || '—' }}</template>
              <template v-else-if="column.key === 'group_kind'">
                <a-tag :color="record.group_kind === 'financial' ? 'gold' : 'blue'">
                  {{ groupLabel(record.group_kind) }}
                </a-tag>
              </template>
              <template v-else-if="column.key === 'yield_pct'">
                <b style="color:#cf1322">{{ fmt(record.yield_pct, 2) }}%</b>
              </template>
              <template v-else-if="column.key === 'act'">
                <a-button size="small" type="link" @click="analyze(record)">深度分析</a-button>
              </template>
              <template v-else>{{ fmtNum(record[column.key]) }}</template>
            </template>
          </a-table>
          </div>
          <div style="margin-top:12px;text-align:right">
            <a-pagination v-model:current="page" :page-size="pageSize" :total="total"
                          size="small" show-size-changer :page-size-options="['50','100','200','500']"
                          @change="onPage" @showSizeChange="onSize" />
          </div>
        </a-card>
      </template>

      <a-drawer v-model:open="detail.open" :title="detail.title" width="620">
        <a-spin :spinning="detail.loading">
          <a-descriptions v-if="detail.item" :column="2" size="small" bordered>
            <a-descriptions-item label="收盘价">{{ fmtNum(detail.item.base_close) }}</a-descriptions-item>
            <a-descriptions-item label="股息率">{{ fmt(detail.item.yield_pct, 2) }}%</a-descriptions-item>
            <a-descriptions-item label="TTM 每股分红">{{ fmt(detail.item.dps_ttm, 4) }}</a-descriptions-item>
            <a-descriptions-item label="连续分红">{{ detail.item.div_years }} 年（{{ detail.item.div_year_basis === 'ex_date' ? '按除权除息日年度' : '按财报年度' }}）</a-descriptions-item>
            <a-descriptions-item label="毛利率">{{ fmt(detail.item.gross_margin_pct, 2) }}%</a-descriptions-item>
            <a-descriptions-item label="加权 ROE">{{ fmt(detail.item.roe_pct, 2) }}%</a-descriptions-item>
            <a-descriptions-item label="净利率">{{ fmt(detail.item.net_margin_pct, 2) }}%</a-descriptions-item>
            <a-descriptions-item label="行业">{{ detail.item.industry || '—' }}</a-descriptions-item>
            <a-descriptions-item label="组内分位">盈利 {{ fmt(detail.item.gm_rank_pct, 1) }} / 净利率 {{ fmt(detail.item.nm_rank_pct, 1) }}</a-descriptions-item>
            <a-descriptions-item label="综合分">{{ fmt(detail.item.score, 2) }}（第 {{ detail.item.rank_no }} 名）</a-descriptions-item>
          </a-descriptions>
          <a-alert v-if="detail.item && detail.item.note" type="warning" show-icon
                   style="margin:10px 0" :message="detail.item.note" />
          <h4 style="margin:14px 0 6px">分红流水（本地缓存，近 {{ detail.dividends.length }} 条）</h4>
          <a-table :data-source="detail.dividends" :columns="divColumns" size="small"
                   row-key="rowKey" :pagination="false" />
          <div style="margin-top:14px">
            <a-button type="primary" @click="analyzeDetail">对这只股票做深度分析</a-button>
          </div>
        </a-spin>
      </a-drawer>
    </div>`,
  setup(props, { emit }) {
    const meta = ref(null);
    const run = ref(null);
    const runs = ref([]);
    const rows = ref([]);
    const total = ref(0);
    const page = ref(1);
    const pageSize = ref(100);
    const loading = ref(false);
    const refreshing = ref(false);
    const error = ref('');
    const q = reactive({ market: '', group_kind: '', run_id: '', sort_by: '', sort_dir: '' });
    const detail = reactive({ open: false, loading: false, title: '', item: null, dividends: [] });
    const { wrapRef: tableWrap, sticky: stickyCfg } = useStickyHeader([run]);
    let poll = null;

    // 三态排序：升序 → 降序 → 取消（sortDirections 末位 null 表示第三次点击清除）
    const SORTABLE = ['ascend', 'descend', null];
    const sortable = (key) => ({ sorter: true, sortDirections: SORTABLE });

    const columns = [
      { title: '排名', dataIndex: 'rank_no', key: 'rank_no', width: 62, fixed: 'left', ...sortable() },
      { title: '名称 / 代码', dataIndex: 'name', key: 'name', width: 210, fixed: 'left', ...sortable() },
      { title: '市场', dataIndex: 'market', key: 'market', width: 62, ...sortable() },
      { title: '分组', dataIndex: 'group_kind', key: 'group_kind', width: 96, ...sortable() },
      { title: '行业', dataIndex: 'industry', key: 'industry', width: 120, ...sortable() },
      { title: '收盘价', dataIndex: 'base_close', key: 'base_close', width: 90, ...sortable() },
      { title: '股息率', dataIndex: 'yield_pct', key: 'yield_pct', width: 90, ...sortable() },
      { title: '连续年数', dataIndex: 'div_years', key: 'div_years', width: 88, ...sortable() },
      { title: '毛利率%', dataIndex: 'gross_margin_pct', key: 'gross_margin_pct', width: 92, ...sortable() },
      { title: 'ROE%', dataIndex: 'roe_pct', key: 'roe_pct', width: 84, ...sortable() },
      { title: '净利率%', dataIndex: 'net_margin_pct', key: 'net_margin_pct', width: 92, ...sortable() },
      { title: '盈利分位', dataIndex: 'gm_rank_pct', key: 'gm_rank_pct', width: 92, ...sortable() },
      { title: '综合分', dataIndex: 'score', key: 'score', width: 84, ...sortable() },
      { title: '成交额', dataIndex: 'turnover', key: 'turnover', width: 120, ...sortable() },
      { title: '操作', key: 'act', width: 96, fixed: 'right' },
    ];
    const divColumns = [
      { title: '年度', dataIndex: 'year', key: 'year' },
      { title: '除权除息日', dataIndex: 'ex_date', key: 'ex_date' },
      { title: '每股派息', dataIndex: 'dps', key: 'dps' },
      { title: '币种', dataIndex: 'currency', key: 'currency' },
      { title: '方案', dataIndex: 'plan_text', key: 'plan_text' },
    ];

    const fmt = (v, d = 2) => (v === null || v === undefined || v === '' ? '—' : Number(v).toFixed(d));
    const fmtNum = (v) => {
      if (v === null || v === undefined || v === '') return '—';
      const n = Number(v);
      if (!Number.isFinite(n)) return '—';
      if (Math.abs(n) >= 1e8) return (n / 1e8).toFixed(2) + ' 亿';
      if (Math.abs(n) >= 1e4) return (n / 1e4).toFixed(2) + ' 万';
      return n.toLocaleString('zh-CN', { maximumFractionDigits: 3 });
    };
    const groupLabel = (g) => GROUP_LABEL[g] || g || '—';
    const statusLabel = (s) => ({ running: '运行中', succeeded: '成功', failed: '失败', skipped: '跳过' }[s] || s);

    const stageText = computed(() => {
      const st = (run.value && run.value.stage) || {};
      return Object.keys(st).map((k) => {
        const s = st[k] || {};
        if (s.error) return `[${k}] ${s.error}`;
        return `[${k}] 行情 ${s.quotes || 0} → 基础 ${s.after_basic || 0} → 分红 ${s.after_dividend || 0}`
          + ` → 入榜 ${s.passed || 0}，耗时 ${s.total_secs || 0}s`;
      }).join('　');
    });

    const qs = (extra = {}) => {
      const p = new URLSearchParams();
      if (q.market) p.set('market', q.market);
      if (q.group_kind) p.set('group_kind', q.group_kind);
      if (q.run_id) p.set('run_id', q.run_id);
      if (q.sort_by && q.sort_dir) {
        p.set('sort_by', q.sort_by);
        p.set('sort_dir', q.sort_dir);
      }
      p.set('limit', String(pageSize.value));
      p.set('offset', String((page.value - 1) * pageSize.value));
      Object.entries(extra).forEach(([k, v]) => p.set(k, String(v)));
      return p.toString();
    };

    const onSort = (_pag, _filters, sorter) => {
      const o = sorter && sorter.order;
      if (o && sorter.field) {
        q.sort_by = sorter.field;
        q.sort_dir = o === 'ascend' ? 'asc' : 'desc';
      } else {
        q.sort_by = '';
        q.sort_dir = '';
      }
      page.value = 1;
      load();
    };

    const decorate = (list) => list.map((it) => ({ ...it, rowKey: it.market + '/' + it.code }));

    const load = async () => {
      loading.value = true;
      error.value = '';
      try {
        if (q.run_id) {
          const r = await api.get(apiUrl('value-screen/run/' + encodeURIComponent(q.run_id)) + '?' + qs());
          run.value = r.run;
          rows.value = decorate(r.items || []);
          total.value = r.total || 0;
        } else {
          const r = await api.get(apiUrl('value-screen/latest') + '?' + qs());
          run.value = r.run;
          rows.value = decorate(r.items || []);
          total.value = r.total || 0;
          if (r.run) q.run_id = r.run.run_id;
        }
      } catch (e) {
        error.value = e.message || '加载榜单失败';
      } finally {
        loading.value = false;
      }
    };

    const loadRuns = async () => {
      try {
        const r = await api.get(apiUrl('value-screen/runs') + '?limit=30');
        runs.value = r.runs || [];
      } catch (e) { /* 历史列表失败不阻塞主表 */ }
    };
    const loadRun = () => { page.value = 1; load(); };
    const onPage = (p) => { page.value = p; load(); };
    const onSize = (_c, size) => { pageSize.value = size; page.value = 1; load(); };
    const customRow = (record) => ({ style: 'cursor:pointer' , onClick: () => openDetail(record) });

    const openDetail = async (record) => {
      detail.open = true;
      detail.loading = true;
      detail.title = (record.name || record.code) + '　' + record.market + '/' + record.code;
      detail.item = record;
      detail.dividends = [];
      try {
        const r = await api.get(apiUrl('value-screen/item') + '?' + new URLSearchParams({
          market: record.market, code: record.code, run_id: (run.value && run.value.run_id) || '',
        }));
        detail.item = r.item || record;
        detail.dividends = (r.dividends || []).map((d) => ({
          ...d, rowKey: d.year + '_' + d.ex_date,
          ex_date: String(d.ex_date || '').slice(0, 10),
        }));
      } catch (e) {
        error.value = e.message || '明细加载失败';
      } finally {
        detail.loading = false;
      }
    };

    const analyze = (record) => emit('analyze', {
      market: record.market === 'HK' ? 'hk' : 'a', code: record.code,
    });
    const analyzeDetail = () => {
      if (!detail.item) return;
      detail.open = false;
      analyze(detail.item);
    };

    const refresh = async () => {
      refreshing.value = true;
      error.value = '';
      try {
        const markets = q.market || 'A,HK';
        const r = await api.post(apiUrl('value-screen/refresh'), { markets });
        window.alert(r.message || '已启动');
        if (poll) clearInterval(poll);
        poll = setInterval(async () => {
          try {
            const st = await api.get(apiUrl('value-screen/run/' + encodeURIComponent(r.run_id)));
            if (st.run && st.run.status !== 'running') {
              clearInterval(poll); poll = null; refreshing.value = false;
              q.run_id = '';
              await Promise.all([load(), loadRuns()]);
            }
          } catch (e) { /* 记录还没建好，继续等 */ }
        }, 10000);
      } catch (e) {
        refreshing.value = false;
        error.value = e.message || '重跑失败';
      }
    };

    const exportCsv = () => {
      const head = ['组内排名', '市场', '代码', '名称', '行业', '分组', '收盘价', '股息率%',
        'TTM每股分红', '连续分红年数', '毛利率%', '加权ROE%', '净利率%', '盈利组内分位',
        '净利率组内分位', '综合分', '成交额', '备注'];
      const keys = ['rank_no', 'market', 'code', 'name', 'industry', 'group_kind', 'base_close',
        'yield_pct', 'dps_ttm', 'div_years', 'gross_margin_pct', 'roe_pct', 'net_margin_pct',
        'gm_rank_pct', 'nm_rank_pct', 'score', 'turnover', 'note'];
      const esc = (v) => {
        const s = v === null || v === undefined ? '' : String(v);
        return /[",\n]/.test(s) ? '"' + s.replace(/"/g, '""') + '"' : s;
      };
      const lines = [head.join(',')];
      rows.value.forEach((it) => lines.push(keys.map((k) => esc(it[k])).join(',')));
      const blob = new Blob(['\ufeff' + lines.join('\n')], { type: 'text/csv;charset=utf-8' });
      const a = document.createElement('a');
      a.href = URL.createObjectURL(blob);
      a.download = '烟蒂股榜单_' + String((run.value && run.value.trade_date) || '').slice(0, 10) + '.csv';
      a.click();
      URL.revokeObjectURL(a.href);
    };

    onMounted(async () => {
      try { meta.value = await api.get(apiUrl('value-screen/meta')); } catch (e) { /* 忽略 */ }
      await Promise.all([load(), loadRuns()]);
    });

    return { meta, run, runs, rows, total, page, pageSize, loading, refreshing, error, q, detail,
             columns, divColumns, fmt, fmtNum, groupLabel, statusLabel, stageText, tableWrap, stickyCfg,
             load, loadRun, onPage, onSize, onSort, customRow, openDetail, analyze, analyzeDetail,
             refresh, exportCsv };
  },
};

export { ValueScreen };
