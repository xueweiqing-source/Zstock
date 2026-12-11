/* 首页（PRD §5：指数栏 / 消息栏 / 预测栏） */
/* 由 build/src/main.js 拆分而来（P2-1），外层缩进保留原样 */
import * as Vue from 'vue';
import { AddWatchModal } from '../components/add-watch-modal.js';
import { KlinePanel } from '../components/kline-panel.js';
import { api, apiUrl } from '../core/api.js';
import { confTag, dirTag, fmt } from '../core/format.js';
import { computed, onBeforeUnmount, onMounted, reactive, ref } from 'vue';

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

          <a-alert v-if="watchMsg" type="success" :message="watchMsg" show-icon closable
                   style="margin-bottom:10px" @close="watchMsg = ''" />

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
                <a-divider type="vertical" />
                <!-- P1-4：PRD §5.3.2/§6.2.2 要求「预测栏 / 股票池 / 个股详情」三处都能加自选 -->
                <a @click.stop="openAddWatch(record)">加自选</a>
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

        <!-- P1-4：加自选（复用自选页同一个弹窗，分组多选口径一致） -->
        <AddWatchModal v-model:open="addWatch.open" :code="addWatch.code"
                       :market="addWatch.market" :name="addWatch.name" @added="onWatchAdded" />
      </div>`,
    components: { KlinePanel, AddWatchModal },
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
        { title: '操作', key: 'act', width: 170 },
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

      // ---------- 加自选（P1-4）----------
      // 预测栏是"今天该看什么"的入口，看完一只想直接收进自选是最自然的下一步；
      // 原来只有 K线/详情 两个动作，用户必须跳到详情页再加 —— 多两次跳转。
      const addWatch = reactive({ open: false, code: '', market: '', name: '' });
      const watchMsg = ref('');
      function openAddWatch(rec) {
        addWatch.code = rec.code;
        addWatch.market = rec.market;
        addWatch.name = rec.name || '';
        addWatch.open = true;
      }
      function onWatchAdded(r) {
        // 落库成功才提示；失败由弹窗自己显示（不在这里吞掉原因）
        const nm = (r && (r.name || addWatch.name)) || addWatch.code;
        watchMsg.value = `已加入自选：${nm}（${addWatch.code}.${addWatch.market}）`;
        setTimeout(() => { watchMsg.value = ''; }, 4000);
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
        drawer, openKline, addWatch, watchMsg, openAddWatch, onWatchAdded,
        pctCls, signed, pctStr, amtStr, shortTime, relTime, trendClass,
        fmt, dirTag, confTag, go: (h) => { window.location.hash = h; },
      };
    },
  };

export { Home };
