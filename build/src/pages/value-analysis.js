/* 价值投资分析：烟蒂股榜单（手动触发）+ 单只深度分析（已分析报告列表 + 凡人资本分析技能实时生成） */
import * as Vue from 'vue';
import { marked } from 'marked';
import DOMPurify from 'dompurify';
import { api, apiUrl } from '../core/api.js';
import { useStickyHeader } from '../core/sticky.js';
import { reactive, ref, computed, onMounted } from 'vue';
import { ValueScreen } from './value-screen.js';

const MARKET_COLOR = { a: 'blue', hk: 'purple', us: 'geekblue' };

const ValueAnalysis = {
  components: { ValueScreen },
  template: `
    <div>
      <h2 class="page-title">价值投资分析</h2>
      <a-tabs v-model:activeKey="tab" @change="onTab">
        <a-tab-pane key="screen" tab="烟蒂股榜单">
          <p class="page-desc">
            全市场扫描 A 股与港股（手动触发，点「立即重跑」执行）：连续 10 年以上稳定分红、
            当前股息率 &gt; 3%、毛利/净利在同行中领先（金融分组改用加权 ROE）。达标股全部入榜，不截断。
          </p>
          <value-screen @analyze="onAnalyze" />
        </a-tab-pane>
        <a-tab-pane key="single" tab="单只深度分析">
          <p class="page-desc">
            基于「凡人资本分析」技能：基本面 → 估值 → 技术面 → 投资大师视角四层框架，
            近 10 年财务底稿（营收/利润/现金流/资产负债/分红/主营构成）+ 前瞻推演。
            已完成的报告随项目发布，点击「分析详情」查看；也可点「发起新分析」实时生成。
          </p>

          <!-- 已分析报告详情 -->
          <template v-if="view === 'report' && activeReport">
            <a-card size="small" style="margin-bottom:12px">
              <div class="va-bar">
                <a-button size="small" @click="backToList">← 返回列表</a-button>
                <b class="va-bar-name">{{ activeReport.name }}</b>
                <span class="mono">{{ activeReport.code_label }}</span>
                <a-tag :color="MARKET_COLOR[activeReport.market]">{{ activeReport.market_label }}</a-tag>
                <span class="va-bar-sub">报告日期 {{ activeReport.date }}</span>
                <a :href="reportSrc" target="_blank" rel="noopener" style="margin-left:auto">新窗口打开</a>
              </div>
            </a-card>
            <iframe class="va-frame" :src="reportSrc" :title="activeReport.name + ' 分析报告'"></iframe>
          </template>

          <!-- 本次实时分析结果 -->
          <template v-else-if="view === 'result' && result">
            <a-card size="small" style="margin-bottom:12px">
              <div class="va-bar">
                <a-button size="small" @click="backToList">← 返回已分析列表</a-button>
                <span class="va-bar-sub">本次实时分析结果（未收入已分析报告列表）</span>
              </div>
            </a-card>
            <a-card size="small" style="margin-bottom:12px">
              <a-descriptions :column="4" size="small" bordered>
                <a-descriptions-item label="股票">{{ result.stock.name }}（{{ result.stock.code }}）</a-descriptions-item>
                <a-descriptions-item label="市场">{{ result.market_label }}</a-descriptions-item>
                <a-descriptions-item label="现价">{{ fmtNum(result.stock.price) }}</a-descriptions-item>
                <a-descriptions-item label="PE / PB">{{ fmtNum(result.stock.pe) }} / {{ fmtNum(result.stock.pb) }}</a-descriptions-item>
              </a-descriptions>
              <div style="margin-top:8px;font-size:12px;color:rgba(0,0,0,.55)">
                数据截止 {{ result.generated_at }}　引擎：{{ result.engine }}
                <span v-if="result.engine_note">（{{ result.engine_note }}）</span>
              </div>
              <a-alert v-if="result.gaps && result.gaps.length" type="warning" show-icon style="margin-top:8px"
                       message="数据缺口（报告内相应位置为 N/A）">
                <ul style="margin:0;padding-left:18px">
                  <li v-for="(g, i) in result.gaps" :key="i">{{ g }}</li>
                </ul>
              </a-alert>
              <div style="margin-top:8px">
                <a-button size="small" @click="copyMd">复制 Markdown</a-button>
                <a-button size="small" style="margin-left:8px" @click="downloadMd">下载 .md</a-button>
              </div>
            </a-card>
            <a-card size="small">
              <div class="va-report" v-html="reportHtml"></div>
            </a-card>
          </template>

          <!-- 已分析股票列表 + 可选的新分析表单 -->
          <template v-else>
            <a-card size="small" style="margin-bottom:12px">
              <div class="va-bar" style="margin-bottom:8px">
                <span class="va-bar-name">已分析报告 <b>{{ reports.length }}</b> 份</span>
                <span class="va-bar-sub">随项目发布 · 按报告日期倒序</span>
                <a-button size="small" :type="showForm ? 'default' : 'primary'" style="margin-left:auto" @click="toggleForm">
                  {{ showForm ? '收起分析表单' : '发起新分析' }}
                </a-button>
              </div>
              <div ref="tableWrap">
              <a-table :dataSource="reports" :columns="reportCols" size="small" :loading="reportsLoading"
                       rowKey="id" :pagination="false" :scroll="{ x: 1560 }" :sticky="stickyCfg"
                       :locale="{ emptyText: reportsError || '暂无已分析报告' }">
                <template #bodyCell="{ column, record }">
                  <template v-if="column.key === 'code'">
                    <span class="mono">{{ record.code_label }}</span>
                  </template>
                  <template v-else-if="column.key === 'name'">
                    <b>{{ record.name }}</b>
                    <a-tag v-if="record.multi" style="margin-left:6px">合集</a-tag>
                    <a-tag v-if="record.unlisted" style="margin-left:6px">未上市</a-tag>
                    <div class="va-rpt-title">{{ record.title }}</div>
                  </template>
                  <template v-else-if="column.key === 'market'">
                    <a-tag :color="MARKET_COLOR[record.market]">{{ record.market_label }}</a-tag>
                  </template>
                  <template v-else-if="column.key.indexOf('layer-') === 0">
                    <span class="va-layer" :class="'tone-' + layerOf(record, column).tone"
                          :title="layerOf(record, column).text">{{ layerOf(record, column).text || '—' }}</span>
                  </template>
                  <template v-else-if="column.key === 'date'">{{ record.date }}</template>
                  <template v-else-if="column.key === 'act'">
                    <a-button type="link" size="small" style="padding:0" @click="openReport(record)">分析详情</a-button>
                  </template>
                </template>
              </a-table>
              </div>
            </a-card>

            <template v-if="showForm">
              <a-alert v-if="meta && !meta.llm_enabled" type="warning" show-icon style="margin-bottom:12px"
                       message="LLM 未启用：将只输出确定性数据底稿（六张数据表），不含推演性结论。可在「规则与研判」页配置模型。" />
              <a-alert v-else-if="meta" type="info" show-icon style="margin-bottom:12px"
                       :message="'引擎：' + (meta.llm_model || 'LLM') + '　技能提示词 ' + meta.prompt_chars + ' 字符'" />

              <a-card size="small" style="margin-bottom:12px">
                <a-space wrap>
                  <a-select v-model:value="form.market" style="width:110px" @change="onMarketChange">
                    <a-select-option value="a">A股</a-select-option>
                    <a-select-option value="hk">港股</a-select-option>
                    <a-select-option value="us">美股</a-select-option>
                  </a-select>
                  <a-auto-complete v-model:value="form.code" :options="options" style="width:300px"
                                   :filter-option="false" placeholder="输入股票代码或名称搜索"
                                   @search="onSearch" @select="onSelect" />
                  <a-button type="primary" :loading="loading" :disabled="!form.code.trim()" @click="analyze">
                    {{ loading ? ('分析中 ' + elapsed + 's') : '开始分析' }}
                  </a-button>
                  <span v-if="loading" style="color:rgba(0,0,0,.45);font-size:12px">
                    LLM 生成完整报告约需 1–3 分钟，请勿关闭页面
                  </span>
                </a-space>
              </a-card>

              <a-alert v-if="error" type="error" show-icon style="margin-bottom:12px" :message="error" />
            </template>
          </template>
        </a-tab-pane>
      </a-tabs>
    </div>`,
  setup() {
    const meta = ref(null);
    const tab = ref('screen');
    const view = ref('list');   // list：已分析列表 / report：历史报告详情 / result：实时分析结果
    const form = reactive({ market: 'a', code: '' });
    const options = ref([]);
    const loading = ref(false);
    const error = ref('');
    const result = ref(null);
    const elapsed = ref(0);
    const showForm = ref(false);
    const reports = ref([]);
    const reportsLoading = ref(false);
    const reportsError = ref('');
    const activeReport = ref(null);
    const { wrapRef: tableWrap, sticky: stickyCfg } = useStickyHeader([tab, view, reportsLoading]);
    let timer = null;

    const reportCols = [
      { title: '代码', key: 'code', dataIndex: 'code_label', width: 190 },
      { title: '名称', key: 'name', dataIndex: 'name', width: 260 },
      { title: '市场', key: 'market', dataIndex: 'market_label', width: 84 },
      { title: '第一层·基本面', key: 'layer-0', width: 170, ellipsis: true },
      { title: '第二层·估值', key: 'layer-1', width: 190, ellipsis: true },
      { title: '第三层·技术面', key: 'layer-2', width: 180, ellipsis: true },
      { title: '第四层·大师视角', key: 'layer-3', width: 210, ellipsis: true },
      { title: '报告日期', key: 'date', dataIndex: 'date', width: 108 },
      { title: '操作', key: 'act', width: 88 },
    ];

    const layerOf = (record, column) => {
      const idx = Number(String(column.key || '').slice(6));
      const l = record.layers && record.layers[idx];
      return l || { text: '', tone: 'neutral' };
    };

    const reportSrc = computed(() => {
      if (!activeReport.value) return '';
      return apiUrl('value-analysis/reports/' + encodeURIComponent(activeReport.value.id));
    });

    const reportHtml = computed(() => {
      if (!result.value || !result.value.report_md) return '';
      try {
        return DOMPurify.sanitize(marked.parse(result.value.report_md));
      } catch (e) {
        return '<pre>' + String(result.value.report_md).replace(/</g, '&lt;') + '</pre>';
      }
    });

    const fmtNum = (v) => (v === null || v === undefined ? 'N/A' : Number(v).toLocaleString('zh-CN'));

    const loadReports = async () => {
      reportsLoading.value = true;
      reportsError.value = '';
      try {
        const r = await api.get(apiUrl('value-analysis/reports'));
        reports.value = r.items || [];
      } catch (e) {
        reportsError.value = e.message || '报告列表加载失败';
      } finally {
        reportsLoading.value = false;
      }
    };

    const openReport = (r) => { activeReport.value = r; view.value = 'report'; };
    const backToList = () => { view.value = 'list'; activeReport.value = null; showForm.value = false; };
    const toggleForm = () => { showForm.value = !showForm.value; if (showForm.value) error.value = ''; };

    let searchSeq = 0;
    const onSearch = (q) => {
      const kw = (q || '').trim();
      if (!kw) { options.value = []; return; }
      const seq = ++searchSeq;
      api.get(apiUrl('pool/stocks') +
        '?market=' + form.market + '&q=' + encodeURIComponent(kw) + '&page_size=12')
        .then((r) => {
          if (seq !== searchSeq) return;
          options.value = (r.items || []).map((it) => ({
            value: it.code,
            label: it.name + '（' + it.code + '）',
          }));
        })
        .catch(() => { /* 本地库不可用时仍允许直接输入代码 */ });
    };
    const onSelect = (code) => { form.code = code; };
    const onMarketChange = () => { form.code = ''; options.value = []; result.value = null; error.value = ''; };

    const analyze = async () => {
      const code = (form.code || '').trim();
      if (!code) return;
      view.value = 'list';
      loading.value = true;
      error.value = '';
      result.value = null;
      elapsed.value = 0;
      timer = setInterval(() => { elapsed.value += 1; }, 1000);
      try {
        result.value = await api.post(apiUrl('value-analysis/analyze'),
          { market: form.market, code });
        view.value = 'result';
      } catch (e) {
        error.value = e.message || '分析失败';
      } finally {
        loading.value = false;
        if (timer) { clearInterval(timer); timer = null; }
      }
    };

    const copyMd = async () => {
      try {
        await navigator.clipboard.writeText(result.value.report_md);
        window.alert('Markdown 已复制');
      } catch (e) { window.alert('复制失败，请手动选择文本'); }
    };
    const downloadMd = () => {
      const s = result.value.stock;
      const blob = new Blob([result.value.report_md], { type: 'text/markdown;charset=utf-8' });
      const a = document.createElement('a');
      a.href = URL.createObjectURL(blob);
      a.download = '价值投资分析_' + s.code + '.md';
      a.click();
      URL.revokeObjectURL(a.href);
    };

    const injectStyle = () => {
      if (document.getElementById('va-report-style')) return;
      const st = document.createElement('style');
      st.id = 'va-report-style';
      st.textContent = `
        .va-report { line-height: 1.75; font-size: 14px; color: rgba(0,0,0,.85); }
        .va-report h1 { font-size: 20px; margin: 8px 0 12px; }
        .va-report h2 { font-size: 17px; margin: 20px 0 10px; padding-bottom: 4px; border-bottom: 1px solid #f0f0f0; }
        .va-report h3 { font-size: 15px; margin: 14px 0 8px; }
        .va-report p { margin: 8px 0; }
        .va-report table { border-collapse: collapse; width: 100%; margin: 10px 0 16px; font-size: 13px; }
        .va-report th, .va-report td { border: 1px solid #e8e8e8; padding: 6px 8px; }
        .va-report th { background: #fafafa; text-align: left; white-space: nowrap; }
        .va-report td { font-variant-numeric: tabular-nums; }
        .va-report blockquote { margin: 10px 0; padding: 8px 12px; background: #f6f8fa; border-left: 3px solid #d9d9d9; color: rgba(0,0,0,.65); }
        .va-report code { background: #f2f3f5; padding: 1px 4px; border-radius: 3px; font-size: 12px; }
        .va-report ul, .va-report ol { padding-left: 22px; margin: 8px 0; }
        .va-bar { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
        .va-bar-name { font-size: 14px; }
        .va-bar-sub { font-size: 12px; color: rgba(0,0,0,.45); }
        .va-rpt-title { font-size: 12px; color: rgba(0,0,0,.45); margin-top: 2px; }
        .va-layer { display: block; max-width: 100%; padding: 1px 8px; border-radius: 4px; font-size: 12px;
                    line-height: 20px; border: 1px solid #d9d9d9; background: #fafafa; color: rgba(0,0,0,.75);
                    white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
        .va-layer.tone-good { border-color: #b7eb8f; background: #f6ffed; color: #389e0d; }
        .va-layer.tone-bad { border-color: #ffa39e; background: #fff1f0; color: #cf1322; }
        .va-layer.tone-warn { border-color: #ffe58f; background: #fffbe6; color: #d48806; }
        .va-frame { display: block; width: 100%; height: calc(100vh - 250px); min-height: 640px;
                    border: 1px solid #f0f0f0; border-radius: 8px; background: #fff; }
      `;
      document.head.appendChild(st);
    };

    onMounted(async () => {
      injectStyle();
      loadReports();
      try { meta.value = await api.get(apiUrl('value-analysis/meta')); } catch (e) { /* 忽略 */ }
    });

    const onTab = () => { /* 切换时各自组件已缓存状态，无需重载 */ };
    const onAnalyze = (p) => {
      form.market = p.market; form.code = p.code;
      options.value = []; result.value = null; error.value = '';
      tab.value = 'single';
      showForm.value = true;
      analyze();
    };

    return { meta, tab, onTab, onAnalyze, form, options, loading, error, result, elapsed, reportHtml,
             fmtNum, onSearch, onSelect, onMarketChange, analyze, copyMd, downloadMd,
             view, showForm, reports, reportsLoading, reportsError, reportCols, activeReport, reportSrc,
             layerOf, tableWrap, stickyCfg, MARKET_COLOR, loadReports, openReport, backToList, toggleForm };
  },
};

export { ValueAnalysis };
