/* 回测任务（M3 异步：建任务 → worker → 结果落库 → 对比） */
/* 由 build/src/main.js 拆分而来（P2-1），外层缩进保留原样 */
import * as Vue from 'vue';
import { api, apiUrl } from '../core/api.js';
import { BT_STATUS, BT_STRATEGY, btPctCls, btPctStr } from '../core/backtest-meta.js';
import { computed, onBeforeUnmount, onMounted, reactive, ref } from 'vue';

  const BacktestTasks = {
    template: `
      <div>
        <h2 class="page-title">回测任务</h2>
        <p class="page-desc">异步执行：提交后由 worker 消费，参数快照 / 净值曲线 / 交易明细全部落库，可回溯、可横向对比（2–5 组）。</p>

        <a-card size="small">
          <template #title>
            <span class="sec-title">任务列表</span>
            <span class="sec-sub">勾选 2–5 个「成功」任务可对比</span>
          </template>
          <template #extra>
            <a-button size="small" type="primary" @click="openCreate">新建回测</a-button>
            <a-button size="small" style="margin-left:8px" :disabled="selected.length < 2 || selected.length > 5"
                      @click="doCompare">对比所选（{{ selected.length }}）</a-button>
            <a-button size="small" style="margin-left:8px" @click="go('#/backtest/indicators')">指标管理</a-button>
            <a-button size="small" style="margin-left:8px" :loading="loading" @click="load">刷新</a-button>
          </template>

          <a-alert v-if="msg.text" :type="msg.type" :message="msg.text" show-icon closable
                   style="margin-bottom:10px" @close="msg.text=''" />

          <div class="flt-bar">
            <a-select v-model:value="fltStatus" size="small" style="width:120px" @change="applyFlt">
              <a-select-option value="">全部状态</a-select-option>
              <a-select-option value="pending">排队中</a-select-option>
              <a-select-option value="running">执行中</a-select-option>
              <a-select-option value="succeeded">成功</a-select-option>
              <a-select-option value="failed">失败</a-select-option>
            </a-select>
            <a-select v-model:value="fltType" size="small" style="width:120px" @change="applyFlt">
              <a-select-option value="">全部类型</a-select-option>
              <a-select-option value="single">单标的</a-select-option>
              <a-select-option value="pool">全池</a-select-option>
            </a-select>
            <span class="flt-sum">共 {{ total }} 个任务 · 有任务执行中时每 5s 自动刷新</span>
          </div>

          <a-table :dataSource="items" :columns="cols" size="small" :loading="loading" rowKey="id"
                   :pagination="pager" :rowSelection="rowSelection" @change="onTableChange">
            <template #bodyCell="{ column, record }">
              <template v-if="column.key === 'name'">
                <a class="link" @click="go('#/bt/' + record.id)">{{ record.name }}</a>
                <div class="bt-sub">#{{ record.id }} · {{ record.created_at }}</div>
              </template>
              <template v-else-if="column.key === 'type'">
                <a-tag :color="record.type === 'pool' ? 'purple' : 'blue'">{{ record.type === 'pool' ? '全池' : '单标的' }}</a-tag>
                <span style="font-size:12px;color:rgba(0,0,0,.55)">{{ strategyLabel(record) }}</span>
              </template>
              <template v-else-if="column.key === 'status'">
                <a-tag :color="(BT_STATUS[record.status] || {}).color">{{ (BT_STATUS[record.status] || {}).label || record.status }}</a-tag>
                <a-progress v-if="record.status === 'running'" :percent="Math.round(record.progress || 0)" size="small" style="width:90px" />
                <a-tooltip v-if="record.status === 'failed' && record.error" :title="record.error">
                  <span class="bt-err">{{ shortErr(record.error) }}</span>
                </a-tooltip>
              </template>
              <template v-else-if="column.key === 'ret'">
                <span :class="btPctCls(record.total_return_pct)">{{ btPctStr(record.total_return_pct) }}</span>
              </template>
              <template v-else-if="column.key === 'dd'">
                <span class="c-down">{{ record.max_drawdown_pct != null ? record.max_drawdown_pct + '%' : '—' }}</span>
              </template>
              <template v-else-if="column.key === 'sharpe'">{{ record.sharpe != null ? record.sharpe : '—' }}</template>
              <template v-else-if="column.key === 'dur'">{{ record.duration_sec != null ? record.duration_sec + 's' : '—' }}</template>
              <template v-else-if="column.key === 'act'">
                <a @click="go('#/bt/' + record.id)">详情</a>
                <a-divider type="vertical" />
                <a-popconfirm v-if="record.status !== 'running'" title="删除该回测及其全部结果？" ok-text="删除" cancel-text="取消" @confirm="doDelete(record)">
                  <a class="c-down">删除</a>
                </a-popconfirm>
                <a-tooltip v-else title="任务执行中，无法删除"><span class="bt-disabled">删除</span></a-tooltip>
              </template>
            </template>
          </a-table>
        </a-card>

        <!-- 新建任务 -->
        <a-modal v-model:open="createOpen" title="新建回测任务" :width="640" ok-text="提交任务" cancel-text="取消"
                 :confirm-loading="creating" @ok="submitCreate">
          <a-alert v-if="createErr" type="error" :message="createErr" show-icon style="margin-bottom:12px" />
          <a-form layout="vertical">
            <a-form-item label="任务名称（可空，自动生成）">
              <a-input v-model:value="form.name" placeholder="如：茅台 MA5/20 止损8%" :maxlength="120" />
            </a-form-item>
            <a-form-item label="类型">
              <a-radio-group v-model:value="form.type" button-style="solid">
                <a-radio-button value="single">单标的策略</a-radio-button>
                <a-radio-button value="pool">全池预测跟随</a-radio-button>
              </a-radio-group>
            </a-form-item>
            <template v-if="form.type === 'single'">
              <a-form-item label="标的（代码.市场，如 600519.SH / 00700.HK / 920002.BJ）">
                <a-input v-model:value="form.symbol" placeholder="600519.SH" style="width:220px" />
              </a-form-item>
              <a-form-item label="策略">
                <a-select v-model:value="form.strategy" style="width:220px">
                  <a-select-option value="ma">双均线交叉</a-select-option>
                  <a-select-option value="rsi">RSI 均值回归</a-select-option>
                  <a-select-option value="pred">三层预测跟随</a-select-option>
                </a-select>
              </a-form-item>
              <a-form-item v-if="form.strategy === 'ma'" label="快线 / 慢线（2 ≤ fast < slow ≤ 250）">
                <a-input-number v-model:value="form.fast" :min="2" :max="250" style="width:90px" />
                <span style="margin:0 6px">/</span>
                <a-input-number v-model:value="form.slow" :min="3" :max="250" style="width:90px" />
              </a-form-item>
              <a-form-item v-if="form.strategy === 'rsi'" label="RSI 周期 / 超卖 / 超买">
                <a-input-number v-model:value="form.rsiPeriod" :min="2" :max="100" style="width:80px" />
                <a-input-number v-model:value="form.rsiLow" :min="1" :max="49" style="width:80px;margin-left:6px" />
                <a-input-number v-model:value="form.rsiHigh" :min="51" :max="99" style="width:80px;margin-left:6px" />
              </a-form-item>
            </template>
            <a-form-item v-else label="全池口径">
              <span style="font-size:12px;color:rgba(0,0,0,.55)">
                predictions 覆盖的全部标的，等权组合（只给有可成交信号的标的分配资金），基准 = 同池买入持有。
              </span>
              <a-checkbox v-model:checked="form.weighted" style="margin-left:12px">附置信度加权对照</a-checkbox>
            </a-form-item>
            <a-form-item label="区间（YYYY-MM-DD，可空；全池默认 2023-01-01 起）">
              <a-input v-model:value="form.start" placeholder="起始日" style="width:140px" />
              <span style="margin:0 6px">→</span>
              <a-input v-model:value="form.end" placeholder="结束日" style="width:140px" />
            </a-form-item>
            <a-form-item label="资金与费率">
              <div style="display:flex;flex-wrap:wrap;gap:8px">
                <span>初始资金 <a-input-number v-model:value="form.cash" :min="1000" :max="10000000000" :step="100000" style="width:130px" /></span>
                <span>佣金 <a-input-number v-model:value="form.commission" :min="0" :max="0.01" :step="0.0001" style="width:90px" /></span>
                <span>印花税 <a-input-number v-model:value="form.stampTax" :min="0" :max="0.01" :step="0.0001" style="width:90px" /></span>
                <span>滑点bps <a-input-number v-model:value="form.slippage" :min="0" :max="100" style="width:80px" /></span>
                <span>止损% <a-input-number v-model:value="form.stopLoss" :min="0" :max="50" style="width:80px" /></span>
              </div>
            </a-form-item>
            <a-form-item label="指标参数版本（分析规则）">
              <a-select v-model:value="form.ivId" style="width:320px" :loading="ivLoading" allowClear
                        placeholder="默认：当前生效版本">
                <a-select-option v-for="v in ivVersions" :key="v.id" :value="v.id">
                  {{ v.version }}{{ v.is_active ? '（当前生效）' : '' }} · {{ v.created_at }}
                </a-select-option>
              </a-select>
              <div style="font-size:12px;color:rgba(0,0,0,.45);margin-top:4px">
                创建时冻结该版本与当前技术指标参数为快照，之后改参/回滚不影响本任务复现。
                <a @click="go('#/backtest/indicators')">去指标管理</a>
              </div>
            </a-form-item>
          </a-form>
        </a-modal>
      </div>`,
    setup() {
      const items = ref([]);
      const total = ref(0);
      const loading = ref(false);
      const page = ref(1);
      const pageSize = ref(20);
      const fltStatus = ref('');
      const fltType = ref('');
      const selected = ref([]);
      const msg = reactive({ text: '', type: 'info' });
      let pollTimer = null;

      const cols = [
        { title: '任务', key: 'name', width: 260 },
        { title: '类型/策略', key: 'type', width: 160 },
        { title: '状态', key: 'status', width: 190 },
        { title: '累计收益', key: 'ret', width: 100 },
        { title: '最大回撤', key: 'dd', width: 95 },
        { title: '夏普', key: 'sharpe', width: 80 },
        { title: '耗时', key: 'dur', width: 80 },
        { title: '操作', key: 'act', width: 110 },
      ];
      const pager = computed(() => ({
        current: page.value, pageSize: pageSize.value, total: total.value,
        showSizeChanger: true, pageSizeOptions: ['20', '50'],
        showTotal: (t) => '共 ' + t + ' 个',
      }));
      const rowSelection = computed(() => ({
        selectedRowKeys: selected.value,
        onChange: (keys) => { selected.value = keys; },
        getCheckboxProps: (r) => ({ disabled: r.status !== 'succeeded' }),
      }));
      const strategyLabel = (r) => r.type === 'pool' ? '预测跟随(等权)' : (BT_STRATEGY[r.strategy] || r.strategy || '—');
      const shortErr = (e) => { const s = String(e || ''); return s.length > 26 ? s.slice(0, 26) + '…' : s; };

      async function load(silent) {
        if (!silent) loading.value = true;
        try {
          const qs = new URLSearchParams({ page: String(page.value), page_size: String(pageSize.value) });
          if (fltStatus.value) qs.set('status', fltStatus.value);
          if (fltType.value) qs.set('type', fltType.value);
          const d = await api.get(apiUrl('backtest/runs?' + qs));
          items.value = d.items || [];
          total.value = d.total || 0;
          armPoll();
        } catch (e) {
          if (!silent) { msg.text = e.message || '任务列表加载失败'; msg.type = 'error'; }
        }
        if (!silent) loading.value = false;
      }
      // 有 pending/running 任务时 5s 轮询（PRD §8.2.3：前端轮询进度）
      function armPoll() {
        const active = items.value.some(r => r.status === 'pending' || r.status === 'running');
        if (active && !pollTimer) pollTimer = setInterval(() => load(true), 5000);
        if (!active && pollTimer) { clearInterval(pollTimer); pollTimer = null; }
      }
      function applyFlt() { page.value = 1; load(); }
      function onTableChange(pg) {
        if (pg && pg.current) page.value = pg.current;
        if (pg && pg.pageSize) pageSize.value = pg.pageSize;
        load();
      }

      async function doDelete(record) {
        if (record.status === 'running') { msg.text = '任务执行中，无法删除'; msg.type = 'error'; return; }
        try {
          await api.del(apiUrl('backtest/runs/' + record.id));
          selected.value = selected.value.filter(k => k !== record.id);
          msg.text = '已删除 #' + record.id; msg.type = 'info';
          load();
        } catch (e) { msg.text = e.message || '删除失败'; msg.type = 'error'; }
      }

      function doCompare() {
        if (selected.value.length < 2 || selected.value.length > 5) return;
        window.location.hash = '#/bt/compare/' + selected.value.join(',');
      }

      // ---- 新建 ----
      const createOpen = ref(false);
      const creating = ref(false);
      const createErr = ref('');
      const form = reactive({
        name: '', type: 'single', symbol: '', strategy: 'ma',
        fast: 5, slow: 20, rsiPeriod: 14, rsiLow: 30, rsiHigh: 70,
        start: '', end: '', cash: 1000000, commission: 0.0003, stampTax: 0.0005,
        slippage: 0, stopLoss: 0, weighted: true, ivId: undefined,
      });
      const ivVersions = ref([]);
      const ivLoading = ref(false);
      async function loadIvVersions() {
        ivLoading.value = true;
        try {
          const d = await api.get(apiUrl('indicators/versions?kind=rule&limit=50'));
          ivVersions.value = d.items || [];
        } catch (e) { ivVersions.value = []; }
        ivLoading.value = false;
      }
      function openCreate() { createErr.value = ''; createOpen.value = true; loadIvVersions(); }

      async function submitCreate() {
        createErr.value = '';
        const body = {
          type: form.type, name: form.name.trim(),
          start_date: form.start.trim(), end_date: form.end.trim(),
          init_cash: form.cash, commission: form.commission, stamp_tax: form.stampTax,
          slippage_bps: form.slippage, stop_loss_pct: form.stopLoss,
        };
        if (form.ivId != null) body.indicator_version_id = form.ivId;
        if (form.type === 'single') {
          const raw = (form.symbol || '').trim().toUpperCase();
          const dot = raw.indexOf('.');
          if (dot < 1) { createErr.value = '标的格式：600519.SH / 00700.HK / 920002.BJ'; return; }
          body.code = raw.slice(0, dot);
          body.market = raw.slice(dot + 1);
          if (!['SH', 'SZ', 'BJ', 'HK'].includes(body.market)) { createErr.value = '市场需为 SH/SZ/BJ/HK'; return; }
          body.strategy = form.strategy;
          body.params = form.strategy === 'ma'
            ? { fast: form.fast, slow: form.slow }
            : form.strategy === 'rsi'
              ? { rsi_period: form.rsiPeriod, rsi_low: form.rsiLow, rsi_high: form.rsiHigh }
              : {};
        } else {
          body.params = { weighted: form.weighted };
        }
        creating.value = true;
        try {
          const r = await api.post(apiUrl('backtest/runs'), body);
          createOpen.value = false;
          msg.text = '任务 #' + r.id + ' 已入队，worker 会在一轮轮询内接手'; msg.type = 'info';
          page.value = 1;
          load();
        } catch (e) { createErr.value = e.message || '提交失败'; }
        creating.value = false;
      }

      const go = (h) => { window.location.hash = h; };
      onMounted(() => load());
      onBeforeUnmount(() => { if (pollTimer) clearInterval(pollTimer); });

      return {
        items, total, loading, page, pageSize, fltStatus, fltType, selected, msg,
        cols, pager, rowSelection, BT_STATUS, strategyLabel, shortErr, btPctCls, btPctStr,
        load, applyFlt, onTableChange, doDelete, doCompare,
        createOpen, creating, createErr, form, openCreate, submitCreate, go,
        ivVersions, ivLoading,
      };
    },
  };

export { BacktestTasks };
