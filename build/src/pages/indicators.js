/* 指标管理（PRD §8.1：参数 + 版本快照 + 回滚） */
/* 由 build/src/main.js 拆分而来（P2-1），外层缩进保留原样 */
import * as Vue from 'vue';
import { api, apiUrl } from '../core/api.js';
import { computed, onMounted, ref } from 'vue';

  // ---------- 指标管理（M3 硬依赖：参数 + 版本快照 + 回滚，PRD §8.1）----------
  const Indicators = {
    template: `
      <div>
        <h2 class="page-title">指标管理</h2>
        <p class="page-desc">技术指标与分析规则两组参数。每次保存生成新版本快照，支持回滚；回测任务创建时绑定快照，历史结果可复现。</p>
        <a-spin :spinning="loading">
          <a-alert v-if="msg.text" :type="msg.type" :message="msg.text" show-icon closable style="margin-bottom:12px" @close="msg.text=''" />
          <a-tabs v-model:activeKey="kind" @change="onKindChange">
            <a-tab-pane key="technical" tab="技术指标">
              <a-alert type="info" show-icon style="margin-bottom:12px"
                       message="影响分析层技术面打分与 K 线指标副图。回测 ma/rsi 策略的快慢线/周期由任务参数单独指定，不受这里影响。" />
            </a-tab-pane>
            <a-tab-pane key="rule" tab="分析规则（43 项阈值）">
              <a-alert type="info" show-icon style="margin-bottom:12px"
                       message="影响三层预测打分与方向判定。保存后下次 pipeline 运行生效，历史报告不变。" />
            </a-tab-pane>
          </a-tabs>

          <a-card size="small" v-if="cur">
            <template #title>
              <span class="sec-title">当前生效：{{ cur.active ? cur.active.version : '（默认值，未建版本）' }}</span>
              <span class="sec-sub" v-if="cur.active">{{ cur.active.created_at }} · {{ cur.active.created_by || 'system' }}<template v-if="cur.active.note"> · {{ cur.active.note }}</template></span>
            </template>
            <template #extra>
              <a-button size="small" @click="resetDefaults">恢复默认值</a-button>
              <a-button size="small" type="primary" style="margin-left:8px" :loading="saving" @click="save">保存为新版本</a-button>
            </template>

            <a-alert v-if="saveErrs.length" type="error" show-icon style="margin-bottom:12px">
              <template #message>
                <div v-for="(e, i) in saveErrs" :key="i">{{ e }}</div>
              </template>
            </a-alert>

            <div v-for="g in groups" :key="g.name" style="margin-bottom:14px">
              <div class="sec-title" style="margin-bottom:8px">{{ g.name }}</div>
              <a-form layout="inline" style="flex-wrap:wrap;gap:8px 0">
                <a-form-item v-for="m in g.items" :key="m.key" :label="m.label">
                  <template v-if="m.type === 'int_list'">
                    <a-input :value="listText(m.key)" style="width:200px"
                             @change="e => setList(m.key, e.target.value)" />
                  </template>
                  <template v-else-if="m.type === 'bands'">
                    <a-input :value="bandsText(m.key)" style="width:260px" class="mono"
                             @change="e => setBands(m.key, e.target.value)" />
                  </template>
                  <template v-else>
                    <a-input-number v-model:value="form[m.key]" :min="m.min" :max="m.max" :step="m.step || 1" style="width:110px" />
                  </template>
                  <a-tooltip :title="m.impact"><span style="margin-left:4px;color:rgba(0,0,0,.35);cursor:help">ⓘ</span></a-tooltip>
                </a-form-item>
              </a-form>
            </div>

            <a-form layout="inline" style="margin-top:4px">
              <a-form-item label="版本备注">
                <a-input v-model:value="note" placeholder="如：RSI 周期 14→7 试验" style="width:320px" :maxlength="255" />
              </a-form-item>
            </a-form>
            <p style="margin:8px 0 0;font-size:12px;color:rgba(0,0,0,.45)">
              校验：权重和=1、阈值单调性（如看涨&gt;看跌）、类型与区间；分档参数为 JSON 数组 <code class="mono">[[阈值,加分],...]</code>（阈值严格降序）。
            </p>
          </a-card>

          <a-card size="small" style="margin-top:12px">
            <template #title><span class="sec-title">版本历史</span><span class="sec-sub">回滚 = 重新激活旧版本，历史链完整保留</span></template>
            <a-table :dataSource="versions" :columns="vCols" size="small" rowKey="id" :pagination="{ pageSize: 10 }">
              <template #bodyCell="{ column, record }">
                <template v-if="column.key === 'ver'">
                  <span class="mono">{{ record.version }}</span>
                  <a-tag v-if="record.is_active" color="success" style="margin-left:6px">生效中</a-tag>
                </template>
                <template v-else-if="column.key === 'act'">
                  <a-popconfirm v-if="!record.is_active" :title="'回滚到 ' + record.version + '？下次运行生效，历史回测不受影响。'" ok-text="回滚" cancel-text="取消" @confirm="rollback(record)">
                    <a>回滚到此版本</a>
                  </a-popconfirm>
                  <span v-else style="color:rgba(0,0,0,.35)">当前版本</span>
                  <a-divider type="vertical" />
                  <a @click="viewVersion(record)">查看快照</a>
                </template>
              </template>
            </a-table>
          </a-card>
        </a-spin>

        <a-modal v-model:open="snapOpen" :title="'参数快照 ' + (snapRow.version || '')" :footer="null" :width="560">
          <pre class="mono" style="max-height:420px;overflow:auto;background:#fafafa;padding:12px;font-size:12px">{{ snapText }}</pre>
        </a-modal>
      </div>`,
    setup() {
      const kind = ref('technical');
      const data = ref({});
      const cur = computed(() => (data.value.kinds || {})[kind.value] || null);
      const form = ref({});
      const note = ref('');
      const loading = ref(true);
      const saving = ref(false);
      const msg = ref({ text: '', type: 'success' });
      const saveErrs = ref([]);
      const versions = ref([]);
      const snapOpen = ref(false);
      const snapRow = ref({});
      const snapText = ref('');

      const groups = computed(() => {
        const meta = (cur.value && cur.value.meta) || [];
        const out = [];
        for (const m of meta) {
          let g = out.find(x => x.name === m.group);
          if (!g) { g = { name: m.group, items: [] }; out.push(g); }
          g.items.push(m);
        }
        return out;
      });
      const vCols = [
        { title: '版本', key: 'ver', width: 140 },
        { title: '备注', dataIndex: 'note', ellipsis: true },
        { title: '修改人', dataIndex: 'created_by', width: 100 },
        { title: '时间', dataIndex: 'created_at', width: 170 },
        { title: '操作', key: 'act', width: 190 },
      ];

      function fillForm() {
        const p = (cur.value && cur.value.params) || {};
        form.value = JSON.parse(JSON.stringify(p));
        saveErrs.value = [];
      }
      async function load() {
        loading.value = true;
        try {
          data.value = await api.get(apiUrl('indicators'));
          fillForm();
          await loadVersions();
        } catch (e) { msg.value = { text: e.message || '指标配置加载失败', type: 'error' }; }
        loading.value = false;
      }
      async function loadVersions() {
        try {
          const d = await api.get(apiUrl('indicators/versions?kind=' + kind.value));
          versions.value = d.items || [];
        } catch (e) { versions.value = []; }
      }
      function onKindChange() { fillForm(); note.value = ''; loadVersions(); }

      // 列表/分档参数用文本编辑（逗号分隔 / JSON），失焦即解析，非法值保留原文并在保存时报错
      const listText = (key) => (form.value[key] || []).join(', ');
      function setList(key, text) {
        const arr = String(text).split(/[,，\s]+/).filter(Boolean).map(Number);
        form.value[key] = arr.some(isNaN) ? String(text) : arr;
      }
      const bandsText = (key) => JSON.stringify(form.value[key] || []);
      function setBands(key, text) {
        try { form.value[key] = JSON.parse(text); }
        catch (e) { form.value[key] = String(text); }
      }

      async function save() {
        saving.value = true; saveErrs.value = [];
        try {
          const r = await api.post(apiUrl('indicators'), { kind: kind.value, params: form.value, note: note.value });
          msg.value = { text: r.message || '已保存新版本', type: 'success' };
          note.value = '';
          await load();
        } catch (e) {
          saveErrs.value = [e.message || '保存失败'];
          msg.value = { text: '校验未通过，未生成版本', type: 'error' };
        }
        saving.value = false;
      }
      function resetDefaults() {
        form.value = JSON.parse(JSON.stringify((cur.value && cur.value.defaults) || {}));
        saveErrs.value = [];
        msg.value = { text: '已填入默认值（尚未保存，点「保存为新版本」生效）', type: 'info' };
      }
      async function rollback(record) {
        try {
          const r = await api.post(apiUrl('indicators/versions/' + record.id + '/activate'), {});
          msg.value = { text: r.message || '已回滚', type: 'success' };
          await load();
        } catch (e) { msg.value = { text: e.message || '回滚失败', type: 'error' }; }
      }
      async function viewVersion(record) {
        try {
          const r = await api.get(apiUrl('indicators/versions/' + record.id));
          snapRow.value = r;
          snapText.value = JSON.stringify(r.params, null, 2);
          snapOpen.value = true;
        } catch (e) { msg.value = { text: e.message || '快照加载失败', type: 'error' }; }
      }

      onMounted(load);
      return { kind, data, cur, form, note, loading, saving, msg, saveErrs, versions,
               groups, vCols, snapOpen, snapRow, snapText,
               onKindChange, listText, setList, bandsText, setBands,
               save, resetDefaults, rollback, viewVersion };
    },
  };

export { Indicators };
