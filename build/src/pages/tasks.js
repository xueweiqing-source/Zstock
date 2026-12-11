/* 任务状态（PRD §9.3 可观测性） */
/* 由 build/src/main.js 拆分而来（P2-1），外层缩进保留原样 */
import * as Vue from 'vue';
import { api, apiUrl } from '../core/api.js';
import { BT_STATUS } from '../core/backtest-meta.js';
import { computed, onBeforeUnmount, onMounted, ref } from 'vue';

  // ---------- 任务状态（PRD §9.3 可观测性）----------
  // 消费 GET /api/tasks：执行记录 + 回测队列概览 + 白名单手动重跑（服务端限流）
  const TASK_STATUS = {
    running:   { label: '执行中', color: 'processing' },
    succeeded: { label: '成功',   color: 'success' },
    failed:    { label: '失败',   color: 'error' },
    skipped:   { label: '跳过',   color: 'warning' },
  };
  const Tasks = {
    template: `
      <div>
        <h2 class="page-title">任务状态</h2>
        <p class="page-desc">定时任务与异步任务的最近执行记录。手动重跑受服务端限流（同一任务 {{ cooldownSec }} 秒一次）。</p>
        <a-alert v-if="msg.text" :type="msg.type" :message="msg.text" show-icon closable
                 style="margin-bottom:16px" @close="msg.text=''" />

        <a-card title="回测队列概览" size="small">
          <div style="display:flex;gap:32px;flex-wrap:wrap;align-items:center">
            <span v-for="s in queueOrder" :key="s" style="display:inline-flex;align-items:baseline;gap:6px">
              <a-tag :color="(BT_STATUS[s] || {}).color">{{ (BT_STATUS[s] || {}).label || s }}</a-tag>
              <span class="mono" style="font-size:20px;font-weight:600">{{ queue[s] || 0 }}</span>
            </span>
            <a @click="go('#/backtest')">去回测管理</a>
          </div>
          <div style="margin-top:8px;color:rgba(0,0,0,.45);font-size:12px">
            worker 常驻轮询取任务；卡在执行中的可用下方「回测重新排队」自救。
          </div>
        </a-card>

        <a-card title="手动重跑" size="small" style="margin-top:12px">
          <a-table :dataSource="tasks" :columns="taskCols" size="small" :pagination="false" rowKey="name">
            <template #bodyCell="{ column, record }">
              <template v-if="column.key === 'label'">
                <div>{{ record.label }}</div>
                <div class="mono" style="font-size:11px;color:rgba(0,0,0,.45)">{{ record.name }}</div>
              </template>
              <template v-else-if="column.key === 'note'">
                <span style="font-size:12px;color:rgba(0,0,0,.65)">{{ record.note }}</span>
              </template>
              <template v-else-if="column.key === 'kind'">
                <a-tag :color="record.kind === 'dao' ? 'purple' : 'blue'">
                  {{ record.kind === 'dao' ? '同步返回' : '后台子进程' }}
                </a-tag>
              </template>
              <template v-else-if="column.key === 'act'">
                <a-popconfirm :title="'确认立即执行「' + record.label + '」？'" ok-text="执行" cancel-text="取消"
                              @confirm="runTask(record)">
                  <a-button size="small" type="primary" :loading="running === record.name"
                            :disabled="leftOf(record.name) > 0">
                    {{ leftOf(record.name) > 0 ? leftOf(record.name) + 's 后可重跑' : '立即执行' }}
                  </a-button>
                </a-popconfirm>
              </template>
            </template>
          </a-table>
          <div style="margin-top:8px;color:rgba(0,0,0,.45);font-size:12px">
            任务名走服务端固定白名单（不接受自定义命令）。限流以执行记录落库时间判定，服务重启也不会绕过。
          </div>
        </a-card>

        <a-card size="small" style="margin-top:12px">
          <template #title>
            <span>执行记录</span>
            <span style="margin-left:8px;color:rgba(0,0,0,.45);font-size:12px;font-weight:400">
              最近 {{ limit }} 条 · 有执行中任务时自动 5 秒刷新
            </span>
          </template>
          <template #extra>
            <a-space>
              <a-select v-model:value="fltName" style="width:220px" size="small" allowClear
                        placeholder="按任务名筛选" @change="load()">
                <a-select-option v-for="n in nameOptions" :key="n" :value="n">{{ logLabel(n) }}</a-select-option>
              </a-select>
              <a-select v-model:value="limit" style="width:110px" size="small" @change="load()">
                <a-select-option :value="30">30 条</a-select-option>
                <a-select-option :value="50">50 条</a-select-option>
                <a-select-option :value="100">100 条</a-select-option>
                <a-select-option :value="200">200 条</a-select-option>
              </a-select>
              <a-button size="small" :loading="loading" @click="load()">刷新</a-button>
            </a-space>
          </template>
          <a-table :dataSource="logs" :columns="logCols" size="small" :loading="loading"
                   rowKey="id" :pagination="{ pageSize: 20, showTotal: (t) => '共 ' + t + ' 条' }"
                   :scroll="{ x: 900 }">
            <template #bodyCell="{ column, record }">
              <template v-if="column.key === 'task'">
                <div>{{ logLabel(record.task_name) }}</div>
                <div class="mono" style="font-size:11px;color:rgba(0,0,0,.45)">{{ record.task_name }}</div>
              </template>
              <template v-else-if="column.key === 'status'">
                <a-tag :color="(TASK_STATUS[record.status] || {}).color">
                  {{ (TASK_STATUS[record.status] || {}).label || record.status }}
                </a-tag>
              </template>
              <template v-else-if="column.key === 'dur'">
                <span class="mono">{{ durText(record) }}</span>
              </template>
              <template v-else-if="column.key === 'msg'">
                <span v-if="!record.message" style="color:rgba(0,0,0,.25)">—</span>
                <a v-else @click="showMsg(record)" :class="record.status === 'failed' ? 'bt-err' : ''">
                  {{ shortMsg(record.message) }}
                </a>
              </template>
            </template>
          </a-table>
          <div v-if="!loading && !logs.length" style="color:rgba(0,0,0,.45);font-size:12px;margin-top:8px">
            暂无执行记录。定时任务由宿主机 crontab 触发（08:00 同步 / 22:00 pipeline / 周日 08:15 日历），
            首次部署后未到调度点时这里为空属正常。
          </div>
        </a-card>

        <a-modal v-model:open="msgOpen" :title="msgTitle" :footer="null" width="720px">
          <pre class="mono" style="max-height:420px;overflow:auto;white-space:pre-wrap;word-break:break-all;font-size:12px;margin:0">{{ msgBody }}</pre>
        </a-modal>
      </div>`,
    setup() {
      const logs = ref([]);
      const tasks = ref([]);
      const queue = ref({});
      const logLabels = ref({});
      const cooldownSec = ref(300);
      const cooldownLeft = ref({});
      const loading = ref(false);
      const running = ref('');
      const limit = ref(30);
      const fltName = ref(undefined);
      const msg = ref({ text: '', type: 'info' });
      const msgOpen = ref(false);
      const msgTitle = ref('');
      const msgBody = ref('');
      let pollTimer = null;
      let tickTimer = null;

      const queueOrder = ['pending', 'running', 'succeeded', 'failed'];
      const taskCols = [
        { title: '任务', key: 'label', width: 200 },
        { title: '说明', key: 'note' },
        { title: '执行方式', key: 'kind', width: 120 },
        { title: '操作', key: 'act', width: 150 },
      ];
      const logCols = [
        { title: '任务', key: 'task', width: 220 },
        { title: '开始时间', dataIndex: 'started_at', key: 'st', width: 170 },
        { title: '状态', key: 'status', width: 90 },
        { title: '耗时', key: 'dur', width: 90 },
        { title: '结束时间', dataIndex: 'finished_at', key: 'ft', width: 170 },
        { title: '输出 / 错误摘要', key: 'msg' },
      ];
      // 筛选下拉：已出现过的任务名 ∪ 已知标签（没跑过的定时任务也能选）
      const nameOptions = computed(() => {
        const s = new Set(logs.value.map(r => r.task_name));
        Object.keys(logLabels.value).forEach(k => s.add(k));
        return [...s].sort();
      });
      const logLabel = (n) => logLabels.value[n] || n;
      const durText = (r) => {
        if (r.status === 'running') return '进行中';
        const v = r.duration_sec;
        if (v == null || v === '') return '—';
        const n = Number(v);
        return n >= 60 ? (n / 60).toFixed(1) + ' 分' : n.toFixed(2) + ' 秒';
      };
      const shortMsg = (m) => {
        const s = String(m || '').replace(/\s+/g, ' ').trim();
        return s.length > 60 ? s.slice(0, 60) + '…' : s;
      };
      function showMsg(r) {
        msgTitle.value = logLabel(r.task_name) + ' · ' + (r.started_at || '');
        msgBody.value = r.message || '';
        msgOpen.value = true;
      }
      const leftOf = (name) => cooldownLeft.value[name] || 0;

      async function load(silent) {
        if (!silent) loading.value = true;
        try {
          const qs = new URLSearchParams({ limit: String(limit.value) });
          if (fltName.value) qs.set('task_name', fltName.value);
          const d = await api.get(apiUrl('tasks?' + qs));
          logs.value = d.logs || [];
          queue.value = d.backtest_queue || {};
          tasks.value = d.tasks || [];
          logLabels.value = d.log_labels || {};
          cooldownSec.value = d.cooldown_sec || 300;
          cooldownLeft.value = d.cooldown_left || {};
          armPoll();
        } catch (e) {
          if (!silent) { msg.value = { text: e.message || '任务记录加载失败', type: 'error' }; }
        }
        if (!silent) loading.value = false;
      }
      // 有 running 记录或限流倒计时未走完 → 5s 轮询；否则停（不做无谓请求）
      function armPoll() {
        const active = logs.value.some(r => r.status === 'running')
          || Object.values(cooldownLeft.value).some(v => v > 0);
        if (active && !pollTimer) pollTimer = setInterval(() => load(true), 5000);
        if (!active && pollTimer) { clearInterval(pollTimer); pollTimer = null; }
      }

      async function runTask(record) {
        running.value = record.name;
        try {
          const r = await api.post(apiUrl('tasks/' + record.name + '/run'), {});
          // dao 类同步返回 requeued 数；子进程类返回「已后台启动」
          msg.value = { text: r.message || '已触发', type: 'success' };
          await load();
        } catch (e) {
          // 429 限流 / 400 非白名单：api.req 已把服务端 message 抛出来，如实展示
          msg.value = { text: e.message || '触发失败', type: 'error' };
          await load(true);
        }
        running.value = '';
      }

      const go = (h) => { window.location.hash = h; };
      onMounted(() => {
        load();
        // 本地倒计时：让「Ns 后可重跑」逐秒走，不必等 5s 轮询
        tickTimer = setInterval(() => {
          const next = {};
          let any = false;
          for (const [k, v] of Object.entries(cooldownLeft.value)) {
            if (v > 1) { next[k] = v - 1; any = true; }
          }
          cooldownLeft.value = next;
          if (!any) armPoll();
        }, 1000);
      });
      onBeforeUnmount(() => {
        if (pollTimer) clearInterval(pollTimer);
        if (tickTimer) clearInterval(tickTimer);
      });

      return { logs, tasks, queue, queueOrder, loading, running, limit, fltName, msg,
               msgOpen, msgTitle, msgBody, cooldownSec, nameOptions,
               taskCols, logCols, TASK_STATUS, BT_STATUS,
               logLabel, durText, shortMsg, showMsg, leftOf, load, runTask, go };
    },
  };

export { Tasks };
