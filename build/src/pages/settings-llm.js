/* 规则与研判 · 页签 2：LLM 研判配置 + LLM 调用统计
 * 由 build/src/pages/settings.js 按页签拆出（docs/PRD-规则与研判Tab拆分.md §3.3）。
 * 只读写 llm：保存只提交 { llm }，不触碰规则阈值（不会顺带生成新的规则版本）。
 * API Key 语义：GET 不下发掩码串（api_key 恒为空，仅 api_key_set 标是否已配置），
 * 输入框留空 = 保持不变；测试连接同理回落后端已存 key。
 */
import * as Vue from 'vue';
import { api, apiUrl } from '../core/api.js';
import { computed, onMounted, ref } from 'vue';

  const SettingsLlm = {
    template: `
      <div>
        <a-spin :spinning="loading">
          <a-alert v-if="msg.text" :type="msg.type" :message="msg.text" show-icon closable style="margin-bottom:16px" @close="msg.text=''" />

          <a-card title="LLM 研判配置" size="small">
            <a-form layout="vertical">
              <a-form-item label="启用 LLM 研判">
                <a-switch v-model:checked="llm.enabled" />
                <span style="margin-left:12px;color:rgba(0,0,0,.45);font-size:12px">关闭时全部走确定性规则</span>
              </a-form-item>
              <a-form-item label="API Base">
                <a-input v-model:value="llm.api_base" placeholder="https://api.deepseek.com/v1" />
              </a-form-item>
              <a-form-item label="API Key">
                <a-input-password v-model:value="llm.api_key" :placeholder="llm.api_key_set ? '已配置（留空保持不变）' : 'sk-...'" />
              </a-form-item>
              <a-form-item label="模型">
                <a-input v-model:value="llm.model" placeholder="deepseek-chat" style="width:240px" />
              </a-form-item>
            </a-form>
            <a-space>
              <a-button type="primary" :loading="saving" @click="save">保存 LLM 配置</a-button>
              <a-button :loading="testing" @click="testLlm">测试 LLM 连接</a-button>
            </a-space>
            <div style="margin-top:10px;color:rgba(0,0,0,.45);font-size:12px;line-height:1.7">
              降级策略：未配置或调用失败时自动降级为确定性规则叙事，系统照常出报告；
              报告与首页均标注本期真实引擎来源。
            </div>
          </a-card>

          <a-card size="small" style="margin-top:12px">
            <template #title>
              <span>LLM 调用统计</span>
              <a-tag :color="llmStateColor" style="margin-left:8px">{{ llmStateLabel }}</a-tag>
              <span style="float:right">
                <a-select v-model:value="statDays" size="small" style="width:110px" @change="loadLlmStats">
                  <a-select-option :value="7">近 7 天</a-select-option>
                  <a-select-option :value="30">近 30 天</a-select-option>
                  <a-select-option :value="90">近 90 天</a-select-option>
                  <a-select-option :value="0">全部</a-select-option>
                </a-select>
                <a-button size="small" style="margin-left:8px" :loading="statLoading" @click="loadLlmStats">刷新</a-button>
              </span>
            </template>

            <a-alert type="info" show-icon :message="llmStats.state_note || ''" style="margin-bottom:10px" />

            <a-empty v-if="!llmStats.business || !llmStats.business.total"
                     description="暂无 LLM 调用记录（未配置、未启用，或本窗口内没跑过研判）" />

            <template v-else>
              <div class="stat-row">
                <div class="stat-item">
                  <div class="label">最近调用</div>
                  <div class="value" style="font-size:15px">{{ llmStats.business.last_at || '—' }}</div>
                  <div class="sub">研判口径，不含连通性测试</div>
                </div>
                <div class="stat-item">
                  <div class="label">调用成功率</div>
                  <div class="value" :style="{color: rateColor(llmStats.business.success_rate)}">
                    {{ pctText(llmStats.business.success_rate) }}
                  </div>
                  <div class="sub">{{ llmStats.business.ok_count }} / {{ llmStats.business.total }} 次拿到响应</div>
                </div>
                <div class="stat-item">
                  <div class="label">结论采用率</div>
                  <div class="value" :style="{color: rateColor(llmStats.business.used_rate)}">
                    {{ pctText(llmStats.business.used_rate) }}
                  </div>
                  <div class="sub">{{ llmStats.business.used_count }} 次输出合规被采用</div>
                </div>
                <div class="stat-item">
                  <div class="label">平均耗时</div>
                  <div class="value">{{ secText(llmStats.business.avg_sec) }}</div>
                  <div class="sub">单次请求实测，含网络往返</div>
                </div>
              </div>
              <div style="margin-top:8px;color:rgba(0,0,0,.45);font-size:12px;line-height:1.7">
                成功率 = HTTP 拿到响应；采用率 = 输出通过 JSON 与枚举校验、真正写进本期结论。
                两者差距就是「接通了但输出不合规」的比例——这部分同样会降级为规则叙事。
              </div>
            </template>

            <a-divider style="margin:12px 0" />
            <div style="font-size:13px;font-weight:500;margin-bottom:6px">分组明细</div>
            <a-table :columns="statCols" :data-source="llmStats.groups || []" :pagination="false"
                     size="small" row-key="kind" :locale="{emptyText:'暂无调用记录'}">
              <template #bodyCell="{ column, record }">
                <template v-if="column.key === 'label'">
                  {{ record.label }}
                  <div class="mono" style="font-size:11px;color:rgba(0,0,0,.4)">{{ record.kind }}</div>
                </template>
                <template v-else-if="column.key === 'success_rate'">
                  <span :style="{color: rateColor(record.success_rate)}">{{ pctText(record.success_rate) }}</span>
                  <div style="font-size:11px;color:rgba(0,0,0,.4)">{{ record.ok_count }}/{{ record.total }}</div>
                </template>
                <template v-else-if="column.key === 'used_rate'">{{ pctText(record.used_rate) }}</template>
                <template v-else-if="column.key === 'avg_sec'">{{ secText(record.avg_sec) }}</template>
                <template v-else-if="column.key === 'last_at'">{{ record.last_at || '—' }}</template>
              </template>
            </a-table>

            <template v-if="(llmStats.errors || []).length">
              <a-divider style="margin:12px 0" />
              <div style="font-size:13px;font-weight:500;margin-bottom:6px">失败原因 TOP5</div>
              <div v-for="(e, i) in llmStats.errors" :key="i" style="font-size:12px;line-height:1.9">
                <a-tag color="red">{{ e.count }} 次</a-tag>
                <span class="mono" style="color:rgba(0,0,0,.65);word-break:break-all">{{ e.error }}</span>
              </div>
            </template>

            <template v-if="(llmStats.recent || []).length">
              <a-divider style="margin:12px 0" />
              <div style="font-size:13px;font-weight:500;margin-bottom:6px">最近 10 次调用</div>
              <a-table :columns="recentCols" :data-source="llmStats.recent" :pagination="false"
                       size="small" :row-key="(r) => r.created_at + '_' + r.kind">
                <template #bodyCell="{ column, record }">
                  <template v-if="column.key === 'kind'">{{ (llmStats.kind_labels || {})[record.kind] || record.kind }}</template>
                  <template v-else-if="column.key === 'ok'">
                    <a-tag v-if="record.used" color="green">已采用</a-tag>
                    <a-tag v-else-if="record.ok" color="orange">输出不合规</a-tag>
                    <a-tag v-else color="red">调用失败</a-tag>
                  </template>
                  <template v-else-if="column.key === 'duration_sec'">{{ secText(record.duration_sec) }}</template>
                  <template v-else-if="column.key === 'error'">
                    <span v-if="record.error" class="mono" style="font-size:11px;word-break:break-all">{{ record.error }}</span>
                    <span v-else style="color:rgba(0,0,0,.3)">—</span>
                  </template>
                </template>
              </a-table>
            </template>
          </a-card>
        </a-spin>
      </div>`,
    setup() {
      const llm = ref({});
      const loading = ref(true);
      const saving = ref(false);
      const testing = ref(false);
      const msg = ref({ text: '', type: 'success' });

      // ---------- LLM 调用统计（PRD §9.1）----------
      const llmStats = ref({ groups: [], recent: [], errors: [], business: {} });
      const statDays = ref(30);
      const statLoading = ref(false);
      const statCols = [
        { title: '调用类型', key: 'label' },
        { title: '次数', dataIndex: 'total', key: 'total', width: 70 },
        { title: '成功率', key: 'success_rate', width: 100 },
        { title: '采用率', key: 'used_rate', width: 80 },
        { title: '平均耗时', key: 'avg_sec', width: 90 },
        { title: '最近调用', key: 'last_at', width: 165 },
      ];
      const recentCols = [
        { title: '时间', dataIndex: 'created_at', key: 'created_at', width: 165 },
        { title: '类型', key: 'kind', width: 100 },
        { title: '模型', dataIndex: 'model', key: 'model', width: 130 },
        { title: '结果', key: 'ok', width: 100 },
        { title: '耗时', key: 'duration_sec', width: 80 },
        { title: '错误摘要', key: 'error' },
      ];
      // 无记录时后端给 null，这里必须显示「—」而不是 0%
      const pctText = (v) => (v == null ? '—' : Number(v).toFixed(1) + '%');
      const secText = (v) => (v == null ? '—' : Number(v).toFixed(2) + ' 秒');
      const rateColor = (v) => (v == null ? 'rgba(0,0,0,.35)'
        : (v >= 90 ? '#cf1322' : (v >= 60 ? '#d46b08' : '#389e0d')));
      const llmStateLabel = computed(() => ({
        enabled: '已启用', disabled: '未启用', incomplete: '配置不全',
      }[llmStats.value.state] || '未知'));
      const llmStateColor = computed(() => ({
        enabled: 'green', disabled: 'default', incomplete: 'orange',
      }[llmStats.value.state] || 'default'));

      async function loadLlm() {
        try {
          const r = await api.get(apiUrl('settings'));
          llm.value = r.llm || {};
        } catch (e) { console.error(e); }
      }
      async function loadLlmStats() {
        statLoading.value = true;
        try {
          llmStats.value = await api.get(apiUrl('settings/llm/stats?days=' + statDays.value));
        } catch (e) { console.error('LLM 统计加载失败:', e); }
        statLoading.value = false;
      }
      onMounted(async () => {
        // 首次进入本页签才请求：配置 + 统计一起拉，进入其他页签不触发
        await loadLlm();
        loading.value = false;
        await loadLlmStats();
      });

      const save = async () => {
        saving.value = true;
        try {
          // 只提交 llm：不改 rules、不生成新的规则版本
          await api.post(apiUrl('settings'), { llm: llm.value });
          // 成功后才清空输入框：新填的 key 已落库 → 标记已配置；留空回「保持不变」语义
          if (llm.value.api_key) llm.value.api_key_set = true;
          llm.value.api_key = '';
          msg.value = { text: 'LLM 配置已保存，下次研判生效', type: 'success' };
          await loadLlmStats();      // 开关/配置变化会改变统计页签的状态标签
        } catch (e) { msg.value = { text: e.message, type: 'error' }; }
        saving.value = false;
      };
      const testLlm = async () => {
        testing.value = true;
        try {
          // API Key 留空时传空串，后端回落已存 key（不再回传掩码串）
          const r = await api.post(apiUrl('settings'), {
            action: 'test_llm', llm_api_base: llm.value.api_base,
            llm_api_key: llm.value.api_key || '', llm_model: llm.value.model,
          });
          msg.value = { text: r.message, type: r.ok ? 'success' : 'error' };
          await loadLlmStats();      // 这次测试已落库，立即反映到统计里
        } catch (e) { msg.value = { text: e.message, type: 'error' }; }
        testing.value = false;
      };
      return { llm, loading, saving, testing, msg, save, testLlm,
               llmStats, statDays, statLoading, statCols, recentCols, loadLlmStats,
               pctText, secText, rateColor, llmStateLabel, llmStateColor };
    },
  };

export { SettingsLlm };
