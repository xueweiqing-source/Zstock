/* 自选池（PRD §6.2：实时行情 + 多分组 + 5s 刷新） */
/* 由 build/src/main.js 拆分而来（P2-1），外层缩进保留原样 */
import * as Vue from 'vue';
import { KlinePanel } from '../components/kline-panel.js';
import { api, apiUrl } from '../core/api.js';
import { curSymbol, dirTag, fmt, fmtMoney, fmtPct } from '../core/format.js';
import { onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue';

  // ---------- 自选池（PRD §6.2：实时行情 + 多分组 + 5s 刷新）----------
  const Watchlist = {
    components: { KlinePanel },
    props: ['groupId'],
    template: `
      <div>
        <a-card size="small">
          <template #title>
            <span class="sec-title">自选池</span>
            <span class="sec-sub" v-if="fetchedAt">数据更新于 {{ fetchedAt }}</span>
            <a-tag v-if="isStale" color="warning" style="margin-left:8px">行情降级（上一份快照）</a-tag>
            <a-tag v-else-if="trading === false" color="default" style="margin-left:8px">非交易时段 · 30s 降频</a-tag>
          </template>
          <template #extra>
            <span style="font-size:12px;color:rgba(0,0,0,.45);margin-right:8px" v-if="autoRefresh && countdown > 0">{{ countdown }}s 后刷新</span>
            <a-switch v-model:checked="autoRefresh" size="small" checked-children="自动刷新" un-checked-children="已暂停" />
            <a-button size="small" style="margin-left:8px" :loading="loading" @click="load">刷新</a-button>
          </template>

          <a-alert v-if="msg.text" :type="msg.type" :message="msg.text" show-icon closable
                   style="margin-bottom:10px" @close="msg.text=''" />

          <div class="flt-bar">
            <a-select v-model:value="fltGroup" size="small" style="width:150px" @change="load">
              <a-select-option :value="0">全部分组</a-select-option>
              <a-select-option v-for="g in groups" :key="g.id" :value="g.id">{{ g.name }}（{{ g.count }}）</a-select-option>
            </a-select>
            <template v-if="selected.length">
              <a-popconfirm :title="'删除 ' + selected.length + ' 条自选？（从所有分组移除）'" @confirm="batch('delete')">
                <a-button size="small" danger>批量删除（{{ selected.length }}）</a-button>
              </a-popconfirm>
              <a-dropdown>
                <a-button size="small">加入分组</a-button>
                <template #overlay>
                  <a-menu @click="({key}) => batch('add_to_group', Number(key))">
                    <a-menu-item v-for="g in groups" :key="g.id">{{ g.name }}</a-menu-item>
                  </a-menu>
                </template>
              </a-dropdown>
              <a-dropdown>
                <a-button size="small">移出分组</a-button>
                <template #overlay>
                  <a-menu @click="({key}) => batch('remove_from_group', Number(key))">
                    <a-menu-item v-for="g in groups" :key="g.id">{{ g.name }}</a-menu-item>
                  </a-menu>
                </template>
              </a-dropdown>
            </template>
            <span class="flt-sum">共 {{ items.length }} 只 · 涨速无可靠数据源（如实标缺口）· 52周高低为前复权口径（与现价可比，悬停单元格看来源）· 量比/5日20日涨幅为库内日线 T-1 口径</span>
          </div>

          <a-table :dataSource="items" :columns="cols" size="small" :loading="loading" rowKey="id"
                   :pagination="false" :rowSelection="{ selectedRowKeys: selected, onChange: (k) => selected = k }"
                   :scroll="{ x: 2720 }" @change="onSort">
            <template #bodyCell="{ column, record }">
              <template v-if="column.key === 'name'">
                <a class="link mono" @click.stop="openKline(record)">{{ record.code }}</a>
                <span style="margin-left:6px">{{ record.name || '—' }}</span>
                <a-tag :color="record.market === 'HK' ? 'purple' : record.market === 'US' ? 'geekblue' : 'blue'" style="margin-left:4px">{{ record.market }}</a-tag>
              </template>
              <template v-else-if="column.key === 'price'">
                <span style="color:rgba(0,0,0,.45);font-size:11px;margin-right:2px">{{ curSymbol(record.currency) }}</span>
                <span :class="pctCls(record.change_pct)" style="font-weight:600">{{ fmt(record.price, 2) }}</span>
                <span v-if="!record.has_quote" style="color:rgba(0,0,0,.35);font-size:11px">（无行情）</span>
              </template>
              <template v-else-if="column.key === 'volume'">
                <span>{{ fmt(record.volume, 0) }}</span>
                <span class="bt-sub">{{ record.volume_unit || '' }}</span>
              </template>
              <template v-else-if="column.key === 'amount_wan'">
                {{ fmtMoney(record.amount_wan, 'wan', record.currency) }}
              </template>
              <template v-else-if="column.key === 'mcap_float_yi' || column.key === 'mcap_yi'">
                {{ fmtMoney(record[column.key], 'yi', record.currency) }}
              </template>
              <template v-else-if="column.key === 'change_pct'">
                <span :class="pctCls(record.change_pct)">{{ fmtPct(record.change_pct) }}</span>
                <div class="bt-sub" :class="pctCls(record.change)">{{ fmt(record.change, 2) }}</div>
              </template>
              <template v-else-if="column.key === 'w52_high' || column.key === 'w52_low' || column.key === 'pos_52w'">
                <a-tooltip :title="w52Tip(record)"><span>{{ fmt(record[column.key], 2) }}</span></a-tooltip>
              </template>
              <template v-else-if="column.key === 'groups'">
                <a-tag v-for="gid in record.group_ids" :key="gid" style="margin-bottom:2px">{{ groupName(gid) }}</a-tag>
              </template>
              <template v-else-if="column.key === 'pred'">
                <template v-if="record.pred_direction">
                  <a-tag :color="dirTag(record.pred_direction)">{{ record.pred_direction }}</a-tag>
                  <span class="bt-sub">{{ fmt(record.pred_score, 1) }} 分 · {{ record.pred_confidence || '—' }}</span>
                </template>
                <span v-else style="color:rgba(0,0,0,.25)">不在当期池</span>
              </template>
              <template v-else-if="column.key === 'note'">
                <a-input v-if="noteEdit.id === record.id" v-model:value="noteEdit.text" size="small"
                         style="width:130px" @pressEnter="saveNote(record)" @blur="saveNote(record)" />
                <a v-else @click.stop="noteEdit.id = record.id; noteEdit.text = record.note || ''"
                   :style="{ color: record.note ? 'inherit' : 'rgba(0,0,0,.25)' }">{{ record.note || '添加备注' }}</a>
              </template>
              <template v-else-if="column.key === 'act'">
                <a @click.stop="openKline(record)">K线</a>
                <a-divider type="vertical" />
                <a @click.stop="go('#/stock/' + record.market + '/' + record.code)">详情</a>
                <a-divider type="vertical" />
                <a-popconfirm title="删除该自选？（从所有分组移除）" @confirm="delOne(record)">
                  <a style="color:#cf1322" @click.stop>删除</a>
                </a-popconfirm>
              </template>
            </template>
          </a-table>
          <div v-if="!loading && !items.length" class="empty-tip">
            自选池为空 —— 到「股票池」TAB 搜索标的后点「加自选」，或在个股详情页添加。
          </div>
        </a-card>

        <a-drawer v-model:open="drawer.open" :width="920" :title="drawer.title" destroyOnClose>
          <KlinePanel v-if="drawer.open" :market="drawer.market" :code="drawer.code" :height="520" />
        </a-drawer>
      </div>`,
    setup(props) {
      const items = ref([]);
      const groups = ref([]);
      const loading = ref(false);
      const fltGroup = ref(props.groupId ? Number(props.groupId) : 0);
      const selected = ref([]);
      const autoRefresh = ref(true);
      const countdown = ref(0);
      const fetchedAt = ref('');
      const isStale = ref(false);
      const trading = ref(null);
      const nextSec = ref(5);
      const msg = reactive({ text: '', type: 'info' });
      const noteEdit = reactive({ id: null, text: '' });
      const sortState = reactive({ key: '', order: '' });
      let timer = null;

      const pctCls = (v) => (v == null ? '' : v > 0 ? 'c-up' : v < 0 ? 'c-down' : 'c-flat');
      const numCol = (title, key, w, digits = 2, sorter = true) => ({
        title, dataIndex: key, key, width: w, sorter,
        customRender: ({ text }) => fmt(text, digits),
      });
      const cols = [
        { title: '代码/名称', key: 'name', width: 210, fixed: 'left' },
        { title: '现价', key: 'price', width: 110 },
        { title: '涨跌幅', key: 'change_pct', width: 100, sorter: true },
        numCol('涨速%', 'speed', 80),
        numCol('今开', 'open', 90),
        numCol('最高', 'high', 90),
        numCol('最低', 'low', 90),
        numCol('昨收', 'prev_close', 90),
        numCol('振幅%', 'amplitude', 85),
        // 量/额/市值的单位随市场变（A 股 手/万元/亿元；港美股 股/万本币/亿本币），
        // 列头不写死单位，改由单元格按 record.*_unit + currency 标注，避免口径误读。
        { title: '成交量', key: 'volume', width: 120, sorter: true },
        { title: '成交额', key: 'amount_wan', width: 125, sorter: true },
        numCol('换手%', 'turnover', 85),
        numCol('量比(5/20)', 'vol_ratio', 100),
        { title: '流通市值', key: 'mcap_float_yi', width: 125, sorter: true },
        { title: '总市值', key: 'mcap_yi', width: 120, sorter: true },
        numCol('PE(TTM)', 'pe_ttm', 90),
        numCol('PB', 'pb', 75),
        // 52 周三列同源同口径（前复权），缺口时后端给 null → 显示 —，不拿后复权值顶替
        numCol('52周高', 'w52_high', 95),
        numCol('52周低', 'w52_low', 95),
        numCol('52周位置%', 'pos_52w', 105),
        numCol('5日%', 'chg_5d', 85),
        numCol('20日%', 'chg_20d', 85),
        { title: '预测联动', key: 'pred', width: 150 },
        { title: '分组', key: 'groups', width: 150 },
        { title: '备注', key: 'note', width: 150 },
        { title: '操作', key: 'act', width: 150, fixed: 'right' },
      ];

      const groupName = (gid) => (groups.value.find(g => g.id === gid) || {}).name || ('#' + gid);

      // 52 周三列 tooltip：标注前复权口径 + 真实来源（A 股东财 f174/f175，港/美股腾讯快照）；
      // 缺口时如实说"无数据"，绝不暗示有后复权兜底值
      const w52Tip = (r) => {
        if (r.w52_high == null && r.w52_low == null)
          return '52周高低暂无数据（无可靠前复权来源，如实标缺口，不用后复权值顶替）';
        const src = r.w52_source || '未知来源';
        return `前复权口径（与现价可比）· 来源：${src}`;
      };

      async function load() {
        loading.value = true;
        try {
          const qs = fltGroup.value ? '?group_id=' + fltGroup.value : '';
          const d = await api.get(apiUrl('watchlist' + qs));
          items.value = d.items || [];
          groups.value = d.groups || [];
          fetchedAt.value = d.fetched_at || '';
          isStale.value = !!d.is_stale;
          trading.value = d.trading;
          nextSec.value = d.next_refresh_sec || 5;
          applySort();
        } catch (e) { msg.text = e.message || '自选池加载失败'; msg.type = 'error'; }
        loading.value = false;
        countdown.value = nextSec.value;
      }

      // 轻量轮询：只拉价格类字段合并进表格（不重拉 43 字段全量，PRD §6.2.4）
      async function poll() {
        try {
          const d = await api.get(apiUrl('watchlist/quotes'));
          const map = {};
          (d.items || []).forEach(x => { map[x.id] = x; });
          items.value = items.value.map(it => map[it.id] ? { ...it, ...map[it.id] } : it);
          fetchedAt.value = d.fetched_at || fetchedAt.value;
          isStale.value = !!d.is_stale;
          trading.value = d.trading;
          nextSec.value = d.next_refresh_sec || 5;
          applySort();
        } catch (e) { /* 轮询失败静默，下一轮再试；全量 load 会显式报错 */ }
        countdown.value = nextSec.value;
      }

      function applySort() {
        if (!sortState.key) return;
        const k = sortState.key, desc = sortState.order === 'descend';
        items.value = [...items.value].sort((a, b) => {
          const x = a[k], y = b[k];
          if (x == null && y == null) return 0;
          if (x == null) return 1;
          if (y == null) return -1;
          return desc ? y - x : x - y;
        });
      }
      function onSort(_pg, _f, sorter) {
        sortState.key = sorter && sorter.order ? sorter.columnKey : '';
        sortState.order = sorter ? sorter.order : '';
        applySort();
      }

      // 5s 轮询 + 倒计时；非交易时段后端给 next_refresh_sec=30 自动降频
      function startTimer() {
        stopTimer();
        timer = setInterval(() => {
          if (!autoRefresh.value) return;
          countdown.value -= 1;
          if (countdown.value <= 0) poll();
        }, 1000);
      }
      function stopTimer() { if (timer) { clearInterval(timer); timer = null; } }

      async function batch(action, groupId) {
        try {
          const r = await api.post(apiUrl('watchlist/batch'),
            { action, ids: selected.value, group_id: groupId });
          msg.text = r.message || '操作完成'; msg.type = 'success';
          selected.value = [];
          await load();
        } catch (e) { msg.text = e.message; msg.type = 'error'; }
      }
      async function delOne(rec) {
        try {
          await api.del(apiUrl('watchlist/' + rec.id));
          msg.text = '已删除 ' + (rec.name || rec.code); msg.type = 'success';
          await load();
        } catch (e) { msg.text = e.message; msg.type = 'error'; }
      }
      async function saveNote(rec) {
        const text = noteEdit.text;
        noteEdit.id = null;
        if (text === (rec.note || '')) return;
        try {
          await api.patch(apiUrl('watchlist/' + rec.id), { note: text });
          rec.note = text;
        } catch (e) { msg.text = e.message; msg.type = 'error'; }
      }

      const drawer = reactive({ open: false, market: '', code: '', title: '' });
      function openKline(rec) {
        drawer.market = rec.market; drawer.code = rec.code;
        drawer.title = (rec.name || '') + ' ' + rec.code + '.' + rec.market;
        drawer.open = true;
      }

      onMounted(() => { load(); startTimer(); });
      onBeforeUnmount(stopTimer);
      watch(() => props.groupId, (v) => { fltGroup.value = v ? Number(v) : 0; load(); });

      return {
        items, groups, loading, fltGroup, selected, autoRefresh, countdown,
        fetchedAt, isStale, trading, msg, noteEdit, cols, pctCls, fmt, fmtPct,
        curSymbol, fmtMoney,
        dirTag, groupName, w52Tip, load, batch, delOne, saveNote, onSort,
        drawer, openKline,
        go: (h) => { window.location.hash = h; },
      };
    },
  };

export { Watchlist };
