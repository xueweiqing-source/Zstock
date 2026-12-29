/* 规则与研判 · 页签 3：系统配置（刷新间隔 / 数据保留 / 数据源开关 / 定时任务只读）
 * 由 build/src/pages/settings.js 按页签拆出（docs/PRD-规则与研判Tab拆分.md §3.4）。
 * 走独立接口 GET/POST /api/settings/system，保存即时生效，无需重启。
 */
import * as Vue from 'vue';
import { api, apiUrl } from '../core/api.js';
import { onMounted, ref } from 'vue';

  const SettingsSystem = {
    template: `
      <div>
        <a-spin :spinning="loading">
          <a-card size="small">
            <template #title>
              <span>系统配置</span>
              <span style="margin-left:8px;color:rgba(0,0,0,.45);font-size:12px;font-weight:400">刷新间隔 / 数据保留 / 数据源开关 · 保存即时生效，无需重启</span>
            </template>
            <a-form layout="inline" style="flex-wrap:wrap;gap:8px 0">
              <a-form-item label="指数刷新(秒)"><a-input-number v-model:value="sys.index_refresh_sec" :min="5" :max="300" style="width:100px" /></a-form-item>
              <a-form-item label="自选刷新(秒)"><a-input-number v-model:value="sys.watch_refresh_sec" :min="3" :max="300" style="width:100px" /></a-form-item>
              <a-form-item label="新闻拉取(秒)"><a-input-number v-model:value="sys.news_interval_sec" :min="60" :max="3600" :step="60" style="width:110px" /></a-form-item>
              <a-form-item label="新闻保留(天)"><a-input-number v-model:value="sys.news_keep_days" :min="1" :max="90" style="width:100px" /></a-form-item>
              <a-form-item label="回测保留(条)"><a-input-number v-model:value="sys.bt_keep_runs" :min="10" :max="10000" :step="50" style="width:110px" /></a-form-item>
            </a-form>
            <div style="margin-top:8px;color:rgba(0,0,0,.45);font-size:12px">
              指数/自选间隔仅交易时段生效（休市自动降频或停刷）；回测保留只修剪已完成/失败的历史任务，排队与执行中的不受影响。
            </div>
            <a-divider style="margin:12px 0" />
            <div style="display:flex;align-items:center;gap:16px;flex-wrap:wrap">
              <span style="font-size:13px">数据源开关：</span>
              <span v-for="(label, key) in sourceLabels" :key="key" style="display:inline-flex;align-items:center;gap:6px">
                <a-switch size="small" v-model:checked="sys.sources_enabled[key]" />
                <span style="font-size:13px">{{ label }}</span>
              </span>
              <span style="color:rgba(0,0,0,.45);font-size:12px">摘除后该源短路，走备源/缓存降级并如实标缺口</span>
            </div>
            <a-divider style="margin:12px 0" />
            <div style="font-size:13px;margin-bottom:6px">定时任务（只读）：</div>
            <a-table :dataSource="schedules" :columns="schedCols" size="small" :pagination="false" rowKey="name" />
            <div style="margin-top:6px;color:rgba(0,0,0,.45);font-size:12px">{{ scheduleNote }}</div>
            <div style="margin-top:6px;font-size:13px">
              执行情况与手动重跑请见 <a @click="goTasks">任务状态</a>（执行记录 / 回测队列 / 限流重跑）。
            </div>
            <a-space style="margin-top:12px">
              <a-button type="primary" :loading="sysSaving" @click="saveSys">保存系统配置</a-button>
              <a-button @click="resetSys">恢复默认</a-button>
            </a-space>
            <a-alert v-if="sysMsg.text" :type="sysMsg.type" :message="sysMsg.text" show-icon closable
                     style="margin-top:10px" @close="sysMsg.text=''" />
          </a-card>
        </a-spin>
      </div>`,
    setup() {
      // 系统配置（PRD §9.2）：可写项 + 只读调度信息
      const sys = ref({ sources_enabled: {} });
      const sysDefaults = ref({});
      const schedules = ref([]);
      const scheduleNote = ref('');
      const sysSaving = ref(false);
      const sysMsg = ref({ text: '', type: 'success' });
      const loading = ref(true);
      const sourceLabels = { eastmoney: '东方财富', tencent: '腾讯财经', ths: '同花顺', rss: '国外 RSS' };
      const schedCols = [
        { title: '任务', dataIndex: 'name', key: 'name' },
        { title: '时间', dataIndex: 'schedule', key: 'schedule' },
        { title: '管理方式', dataIndex: 'managed_by', key: 'managed_by' },
      ];
      async function loadSys() {
        try {
          const r = await api.get(apiUrl('settings/system'));
          sys.value = r.system; sysDefaults.value = r.defaults;
          schedules.value = r.schedules || []; scheduleNote.value = r.schedule_note || '';
        } catch (e) { console.error(e); }
        loading.value = false;
      }
      onMounted(loadSys);
      async function saveSys() {
        sysSaving.value = true;
        try {
          const r = await api.post(apiUrl('settings/system'), sys.value);
          sys.value = r.system;
          sysMsg.value = { text: r.message || '系统配置已保存', type: 'success' };
        } catch (e) { sysMsg.value = { text: e.message || '保存失败', type: 'error' }; }
        sysSaving.value = false;
      }
      function resetSys() {
        sys.value = JSON.parse(JSON.stringify(sysDefaults.value));
        sysMsg.value = { text: '已填入默认值（尚未保存，点「保存系统配置」生效）', type: 'info' };
      }
      const goTasks = () => { window.location.hash = '#/settings/tasks'; };
      return { sys, sysDefaults, schedules, scheduleNote, sysSaving, sysMsg, loading, sourceLabels,
               schedCols, saveSys, resetSys, goTasks };
    },
  };

export { SettingsSystem };
