/* 股票池（PRD §6.1 三 TAB：自选池 / 股票池 / 自定义分组） */
/* 由 build/src/main.js 拆分而来（P2-1），外层缩进保留原样 */
import * as Vue from 'vue';
import { AddWatchModal } from '../components/add-watch-modal.js';
import { KlinePanel } from '../components/kline-panel.js';
import { api, apiUrl } from '../core/api.js';
import { curSymbol } from '../core/format.js';
import { Groups } from '../pages/groups.js';
import { Watchlist } from '../pages/watchlist.js';
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue';

  // ---------- 股票池（PRD §6.1 三 TAB：自选池 / 股票池 / 自定义分组，TAB 写入 URL）----------
  const Pool = {
    components: { KlinePanel, Watchlist, Groups, AddWatchModal },
    props: ['params'],
    template: `
      <div>
        <h2 class="page-title">股票池</h2>
        <p class="page-desc">自选池（实时行情 + 多分组）/ 股票池（全量主数据搜索）/ 自定义分组。TAB 状态写入 URL，刷新与分享保持。</p>

        <a-tabs v-model:activeKey="topTab" @change="onTopTab" style="margin-bottom:4px">
          <a-tab-pane key="watch" tab="自选池" />
          <a-tab-pane key="pool" tab="股票池" />
          <a-tab-pane key="groups" tab="自定义分组" />
        </a-tabs>

        <Watchlist v-if="topTab === 'watch'" />
        <Groups v-else-if="topTab === 'groups'" />

        <a-card v-show="topTab === 'pool'" size="small">
          <template #title>
            <span class="sec-title">标的列表</span>
            <span class="sec-sub" v-if="syncAt">主数据同步于 {{ syncAt }}</span>
            <a-tag v-if="syncing" color="processing" style="margin-left:8px">同步中…</a-tag>
          </template>
          <template #extra>
            <a-tooltip :title="syncTip">
              <a-button size="small" :loading="syncing" :disabled="!syncMarkets" @click="doSync">{{ syncLabel }}</a-button>
            </a-tooltip>
          </template>

          <a-alert v-if="msg.text" :type="msg.type" :message="msg.text" show-icon closable
                   style="margin-bottom:10px" @close="msg.text=''" />

          <!-- P1-3：受限市场如实说明。不"尽力而为"地塞个股，而是空表 + 讲清为什么 -->
          <a-alert v-if="marketLimit" type="warning" show-icon style="margin-bottom:10px"
                   message="该市场本期仅支持指数，不提供个股列表" :description="marketLimit" />

          <div class="flt-bar">
            <a-radio-group v-model:value="tab" size="small" button-style="solid" @change="onTab">
              <a-radio-button value="hot">热门</a-radio-button>
              <a-radio-button value="all">全部</a-radio-button>
            </a-radio-group>
            <a-select v-model:value="market" size="small" style="width:150px" @change="applyFlt">
              <a-select-option value="">全部市场</a-select-option>
              <a-select-option value="a">A股（含北交所）</a-select-option>
              <a-select-option value="hk">港股</a-select-option>
              <a-select-option value="us">美股</a-select-option>
              <a-select-option value="kr">韩国 KOSPI（仅指数）</a-select-option>
            </a-select>
            <a-input-search v-model:value="q" placeholder="代码 / 名称 / 拼音首字母 / 行业，如 600519、茅台、GZMT"
                            size="small" style="width:320px" allow-clear
                            @search="onSearch" @change="onQChange" />
            <a-checkbox v-model:checked="showAllStatus" size="small" @change="applyFlt">含停牌/退市</a-checkbox>
            <span class="flt-sum">
              共 {{ total }} 条<template v-if="truncated">（命中过多，仅显示前 {{ total }}+ 条，请细化关键词）</template>
            </span>
          </div>

          <a-table :dataSource="items" :columns="cols" size="small" :loading="loading"
                   :rowKey="rowKey" :pagination="pager" :customRow="rowClick" @change="onTableChange">
            <template #bodyCell="{ column, record }">
              <template v-if="column.key === 'name'">
                <a class="link mono" @click.stop="openKline(record)">{{ record.code }}</a>
                <span style="margin-left:6px">{{ record.name || '—' }}</span>
                <a-tag v-if="record.is_st" color="warning" style="margin-left:4px">ST</a-tag>
              </template>
              <template v-else-if="column.key === 'market'">
                <a-tag :color="record.market === 'HK' ? 'purple' : record.market === 'US' ? 'geekblue' : 'blue'">{{ record.market }}</a-tag>
              </template>
              <template v-else-if="column.key === 'currency'">
                <span class="mono" style="font-size:12px">{{ record.currency || '—' }}</span>
                <span v-if="curSymbol(record.currency)" style="margin-left:3px;color:rgba(0,0,0,.45)">{{ curSymbol(record.currency) }}</span>
              </template>
              <template v-else-if="column.key === 'hot'">
                <template v-if="record.is_hot">
                  <a-tag color="red">热{{ record.hot_rank != null && record.hot_rank < 9999 ? ' #' + record.hot_rank : '' }}</a-tag>
                  <span class="hot-src" :title="record.hot_source || ''">{{ record.hot_source || '' }}</span>
                </template>
                <span v-else style="color:rgba(0,0,0,.25)">—</span>
              </template>
              <template v-else-if="column.key === 'status'">
                <a-tag v-if="record.status === 'suspended'" color="orange">停牌</a-tag>
                <a-tag v-else-if="record.status === 'delisted'" color="default">退市</a-tag>
                <span v-else style="color:#389e0d;font-size:12px">在市</span>
              </template>
              <template v-else-if="column.key === 'act'">
                <a @click.stop="openKline(record)">K线</a>
                <a-divider type="vertical" />
                <a @click.stop="go('#/stock/' + record.market + '/' + record.code)">详情</a>
                <a-divider type="vertical" />
                <a @click.stop="openAdd(record)">加自选</a>
              </template>
            </template>
          </a-table>
          <div v-if="hint" class="empty-tip">{{ hint }}</div>
        </a-card>

        <a-card title="主数据覆盖" size="small" style="margin-top:12px">
          <a-table :dataSource="stats" :columns="statCols" rowKey="market" size="small" :pagination="false" />
          <div v-if="lastResult" style="margin-top:8px;font-size:12px;color:rgba(0,0,0,.45)">
            最近一次手动同步：{{ lastResult.finished_at || '' }}
            <a-tag :color="lastResult.ok ? 'success' : 'error'" style="margin-left:6px">{{ lastResult.ok ? '成功' : '失败' }}</a-tag>
          </div>
        </a-card>

        <a-drawer v-model:open="drawer.open" :width="920" :title="drawer.title" destroyOnClose>
          <KlinePanel v-if="drawer.open" :market="drawer.market" :code="drawer.code" :height="520" />
          <div style="margin-top:12px">
            <a @click="go('#/stock/' + drawer.market + '/' + drawer.code)">查看个股详情 →</a>
          </div>
        </a-drawer>

        <AddWatchModal v-model:open="add.open" :code="add.code" :market="add.market" :name="add.name"
                       @added="onAdded" />
      </div>`,
    setup(props) {
      // 顶层 TAB（PRD §6.1）：#/pool/watch | #/pool/groups | #/pool（默认股票池，兼容旧链接）
      const topTab = ref(['watch', 'groups'].includes(props.params && props.params.id)
        ? props.params.id : 'pool');
      function onTopTab(key) {
        window.location.hash = key === 'pool' ? '#/pool' : '#/pool/' + key;
      }
      const add = reactive({ open: false, code: '', market: '', name: '' });
      function openAdd(rec) {
        add.code = rec.code; add.market = rec.market; add.name = rec.name || '';
        add.open = true;
      }
      function onAdded(r) {
        msg.text = (r && r.message) || '已添加自选'; msg.type = 'success';
      }
      const tab = ref('hot');
      const market = ref('');
      const q = ref('');
      const showAllStatus = ref(false);
      const items = ref([]);
      const total = ref(0);
      const truncated = ref(false);
      const hint = ref('');
      // P1-3：受限市场说明（由 /api/pool/stocks 的 market_limit 下发）
      const poolLimit = ref('');
      const loading = ref(false);
      const page = ref(1);
      const pageSize = ref(20);
      const sort = ref('code');
      const order = ref('asc');
      const syncAt = ref('');
      const syncing = ref(false);
      const stats = ref([]);
      const lastResult = ref(null);
      const msg = reactive({ text: '', type: 'info' });
      let qTimer = null;
      let syncTimer = null;

      const cols = [
        { title: '代码/名称', key: 'name', width: 220 },
        { title: '市场', key: 'market', width: 80 },
        // 币种列（PRD §6.3）：A股 CNY / 港股 HKD / 美股 USD 混排必须标清楚，
        // 否则用户会把美股价格当人民币读。取不到显示 —，不猜默认值。
        { title: '币种', key: 'currency', width: 70 },
        { title: '行业', dataIndex: 'industry', key: 'industry', ellipsis: true,
          customRender: ({ text }) => text || '—' },
        { title: '热度', key: 'hot', width: 170 },
        { title: '状态', key: 'status', width: 80 },
        { title: '操作', key: 'act', width: 110 },
      ];
      const statCols = [
        { title: '市场', dataIndex: 'market', key: 'market' },
        { title: '总数', dataIndex: 'total', key: 'total' },
        { title: '在市', dataIndex: 'active', key: 'active' },
        { title: '停牌', dataIndex: 'suspended', key: 'suspended' },
        { title: '退市', dataIndex: 'delisted', key: 'delisted' },
        { title: '热点', dataIndex: 'hot', key: 'hot' },
        { title: 'ST', dataIndex: 'st', key: 'st' },
        { title: '拼音覆盖', dataIndex: 'with_pinyin', key: 'py' },
        { title: '最近同步', dataIndex: 'last_sync', key: 'sync',
          customRender: ({ text }) => text || '—' },
      ];
      const rowKey = (r) => r.market + '/' + r.code;
      const pager = computed(() => ({
        current: page.value, pageSize: pageSize.value, total: total.value,
        showSizeChanger: true, pageSizeOptions: ['20', '50', '100'],
        showTotal: (t) => '共 ' + t + ' 条',
        // 搜索模式后端不分页（命中截断探测），隐藏分页避免"翻页无效"的错觉
        disabled: !!q.value.trim(),
      }));

      async function load() {
        loading.value = true;
        hint.value = '';
        try {
          const qs = new URLSearchParams({
            market: market.value, page: String(page.value), page_size: String(pageSize.value),
            sort: sort.value, order: order.value,
            status: showAllStatus.value ? 'all' : 'active',
          });
          const kw = q.value.trim();
          if (kw) qs.set('q', kw);
          else if (tab.value === 'hot') qs.set('hot', '1');
          const d = await api.get(apiUrl('pool/stocks?' + qs));
          items.value = d.items || [];
          total.value = d.total || 0;
          truncated.value = !!d.truncated;
          hint.value = d.hint || '';
          poolLimit.value = d.market_limit || '';   // P1-3 受限市场说明（服务端下发）
          syncAt.value = d.sync_at || '';
          syncing.value = !!d.syncing;
        } catch (e) {
          msg.text = e.message || '股票池查询失败'; msg.type = 'error';
          items.value = []; total.value = 0; poolLimit.value = '';
        }
        loading.value = false;
      }

      async function loadStats() {
        try {
          const d = await api.get(apiUrl('pool/stats'));
          stats.value = d.markets || [];
          syncAt.value = d.sync_at || syncAt.value;
          syncing.value = !!d.syncing;
          lastResult.value = d.last_result || null;
        } catch (e) { console.error(e); }
      }

      function applyFlt() { page.value = 1; load(); }
      function onTab() { q.value = ''; applyFlt(); }
      function onSearch() { page.value = 1; load(); }
      function onQChange() {
        // 边打字边搜（300ms 防抖）；清空时立即回到列表
        if (qTimer) clearTimeout(qTimer);
        qTimer = setTimeout(() => { page.value = 1; load(); }, q.value.trim() ? 300 : 0);
      }
      function onTableChange(pg, _f, sorter) {
        if (pg && pg.current) page.value = pg.current;
        if (pg && pg.pageSize) pageSize.value = pg.pageSize;
        if (sorter && sorter.columnKey) {
          sort.value = sorter.columnKey === 'name' ? 'code' : sorter.columnKey;
          order.value = sorter.order === 'descend' ? 'desc' : 'asc';
        }
        load();
      }

      // 同步市场跟随当前筛选（PRD §6.3）：原来硬编码 'A,HK'，
      // 选了美股点同步也永远同步不到美股 —— 按钮与用户预期不符。
      const syncMarkets = computed(() => {
        const m = market.value;
        if (m === 'a') return 'A';
        if (m === 'hk') return 'HK';
        if (m === 'us') return 'US';
        if (m === 'kr') return '';        // P1-3：韩股主数据源不可用，不做假同步
        return 'A,HK,US';      // 全部市场
      });
      const syncLabel = computed(() => {
        const m = market.value;
        if (m === 'kr') return '韩国主数据不可同步';
        return m === 'us' ? '同步美股主数据'
          : m === 'hk' ? '同步港股主数据'
          : m === 'a' ? '同步A股主数据' : '同步主数据';
      });
      const syncTip = computed(() => {
        const m = market.value;
        if (m === 'kr') return '韩国 KOSPI 本期不提供个股主数据（数据源不可靠），只保留指数';
        return '本轮同步市场：' + syncMarkets.value;
      });
      // 受限市场说明（由服务端下发，前端不硬编码口径文案）
      const marketLimit = computed(() => (market.value === 'kr' ? poolLimit.value : ''));

      async function doSync() {
        msg.text = '';
        try {
          const r = await api.post(apiUrl('pool/sync'), { markets: syncMarkets.value });
          msg.text = r.message || '同步已启动'; msg.type = 'info';
          syncing.value = true;
          // A+HK 约 50s，美股 140 页约 80s，全量约 130s：每 10s 查状态，完成后刷新
          if (syncTimer) clearInterval(syncTimer);
          syncTimer = setInterval(async () => {
            await loadStats();
            if (!syncing.value) {
              clearInterval(syncTimer); syncTimer = null;
              load();
            }
          }, 10000);
        } catch (e) { msg.text = e.message || '同步触发失败'; msg.type = 'error'; }
      }

      const drawer = reactive({ open: false, market: '', code: '', title: '' });
      function openKline(rec) {
        drawer.market = rec.market; drawer.code = rec.code;
        drawer.title = (rec.name || '') + ' ' + rec.code + '.' + rec.market;
        drawer.open = true;
      }
      const rowClick = (record) => ({ onClick: () => openKline(record) });

      onMounted(() => { load(); loadStats(); });
      onBeforeUnmount(() => {
        if (qTimer) clearTimeout(qTimer);
        if (syncTimer) clearInterval(syncTimer);
      });

      return {
        topTab, onTopTab, add, openAdd, onAdded,
        tab, market, q, showAllStatus, items, total, truncated, hint, loading,
        syncAt, syncing, stats, lastResult, msg, cols, statCols, rowKey, pager,
        applyFlt, onTab, onSearch, onQChange, onTableChange, doSync,
        syncMarkets, syncLabel, syncTip, marketLimit, curSymbol,
        drawer, openKline, rowClick,
        go: (h) => { window.location.hash = h; },
      };
    },
  };

export { Pool };
