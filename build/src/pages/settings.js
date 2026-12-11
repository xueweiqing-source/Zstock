/* 规则与研判（配置 / 数据源 / 调度 / LLM 统计） */
/* 由 build/src/main.js 拆分而来（P2-1），外层缩进保留原样 */
import * as Vue from 'vue';
import { api, apiUrl } from '../core/api.js';
import { computed, onMounted, ref } from 'vue';

  // ---------- 设置 ----------
  const Settings = {
    template: `
      <div>
        <h2 class="page-title">规则与研判</h2>
        <p class="page-desc">参数修改后下次运行生效，历史报告不变。完整版本管理（历史/回滚/技术指标）请前往「指标管理」。</p>
        <a-spin :spinning="loading">
          <a-alert v-if="msg.text" :type="msg.type" :message="msg.text" show-icon closable style="margin-bottom:16px" @close="msg.text=''" />
          <a-alert type="info" show-icon style="margin-bottom:16px">
            <template #message>
              规则阈值已接入版本管理：每次保存生成新版本快照，可在
              <a @click="goIndicators">回测管理 → 指标管理</a> 查看历史与回滚。
            </template>
          </a-alert>

          <a-card title="三层权重与方向阈值" size="small">
            <a-form layout="inline" style="flex-wrap:wrap;gap:8px 0">
              <a-form-item label="基本面权重 W1"><a-input-number v-model:value="rules.w_fund" :step="0.05" style="width:110px" /></a-form-item>
              <a-form-item label="估值权重 W2"><a-input-number v-model:value="rules.w_val" :step="0.05" style="width:110px" /></a-form-item>
              <a-form-item label="技术面权重 W3"><a-input-number v-model:value="rules.w_tech" :step="0.05" style="width:110px" /></a-form-item>
              <a-form-item label="看涨阈值"><a-input-number v-model:value="rules.dir_bull" :step="1" style="width:110px" /></a-form-item>
              <a-form-item label="看跌阈值"><a-input-number v-model:value="rules.dir_bear" :step="1" style="width:110px" /></a-form-item>
            </a-form>
          </a-card>

          <a-card title="基本面规则" size="small" style="margin-top:12px">
            <a-form layout="inline" style="flex-wrap:wrap;gap:8px 0">
              <a-form-item label="负债率低杠杆线 %"><a-input-number v-model:value="rules.fund_debt_ok" style="width:100px" /></a-form-item>
              <a-form-item label="负债率中等线 %"><a-input-number v-model:value="rules.fund_debt_mid" style="width:100px" /></a-form-item>
              <a-form-item label="现金流健康线"><a-input-number v-model:value="rules.fund_cf_pos" :step="0.01" style="width:100px" /></a-form-item>
              <a-form-item label="好公司阈值"><a-input-number v-model:value="rules.fund_verdict_good" style="width:100px" /></a-form-item>
              <a-form-item label="一般分界"><a-input-number v-model:value="rules.fund_verdict_mid" style="width:100px" /></a-form-item>
            </a-form>
          </a-card>

          <a-card title="估值规则" size="small" style="margin-top:12px">
            <a-form layout="inline" style="flex-wrap:wrap;gap:8px 0">
              <a-form-item label="PE 低估线"><a-input-number v-model:value="rules.val_pe_cheap" style="width:100px" /></a-form-item>
              <a-form-item label="PE 合理上限"><a-input-number v-model:value="rules.val_pe_fair" style="width:100px" /></a-form-item>
              <a-form-item label="PE 偏贵上限"><a-input-number v-model:value="rules.val_pe_expensive" style="width:100px" /></a-form-item>
              <a-form-item label="PB 破净线"><a-input-number v-model:value="rules.val_pb_cheap" :step="0.1" style="width:100px" /></a-form-item>
              <a-form-item label="PB 合理上限"><a-input-number v-model:value="rules.val_pb_fair" :step="0.5" style="width:100px" /></a-form-item>
              <a-form-item label="52周低位 %"><a-input-number v-model:value="rules.val_pos_low" style="width:100px" /></a-form-item>
              <a-form-item label="52周高位 %"><a-input-number v-model:value="rules.val_pos_high" style="width:100px" /></a-form-item>
              <a-form-item label="PEG 合理"><a-input-number v-model:value="rules.val_peg_good" :step="0.1" style="width:100px" /></a-form-item>
              <a-form-item label="PEG 偏贵"><a-input-number v-model:value="rules.val_peg_fair" :step="0.1" style="width:100px" /></a-form-item>
            </a-form>
          </a-card>

          <a-card title="技术面规则" size="small" style="margin-top:12px">
            <a-form layout="inline" style="flex-wrap:wrap;gap:8px 0">
              <a-form-item label="MA20 权重"><a-input-number v-model:value="rules.tech_ma20_w" style="width:90px" /></a-form-item>
              <a-form-item label="MA60 权重"><a-input-number v-model:value="rules.tech_ma60_w" style="width:90px" /></a-form-item>
              <a-form-item label="MA120 权重"><a-input-number v-model:value="rules.tech_ma120_w" style="width:90px" /></a-form-item>
              <a-form-item label="MACD 权重"><a-input-number v-model:value="rules.tech_macd_w" style="width:90px" /></a-form-item>
              <a-form-item label="RSI 超买"><a-input-number v-model:value="rules.tech_rsi_overbought" style="width:90px" /></a-form-item>
              <a-form-item label="RSI 超卖"><a-input-number v-model:value="rules.tech_rsi_oversold" style="width:90px" /></a-form-item>
              <a-form-item label="放量比"><a-input-number v-model:value="rules.tech_vol_confirm" :step="0.1" style="width:90px" /></a-form-item>
              <a-form-item label="偏多阈值"><a-input-number v-model:value="rules.tech_verdict_bull" style="width:90px" /></a-form-item>
            </a-form>
          </a-card>

          <a-card title="大盘与回测" size="small" style="margin-top:12px">
            <a-form layout="inline" style="flex-wrap:wrap;gap:8px 0">
              <a-form-item label="广度健康 %"><a-input-number v-model:value="rules.breadth_healthy" style="width:100px" /></a-form-item>
              <a-form-item label="广度弱势 %"><a-input-number v-model:value="rules.breadth_weak" style="width:100px" /></a-form-item>
              <a-form-item label="广度偏软 %"><a-input-number v-model:value="rules.breadth_soft" style="width:100px" /></a-form-item>
              <a-form-item label="回测震荡阈值 %"><a-input-number v-model:value="rules.backtest_flat_pct" :step="0.1" style="width:100px" /></a-form-item>
            </a-form>
          </a-card>

          <a-card title="LLM 研判配置" size="small" style="margin-top:12px">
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
              <a-button type="primary" :loading="saving" @click="save">保存配置</a-button>
              <a-button :loading="testing" @click="testLlm">测试 LLM 连接</a-button>
              <a-popconfirm title="确认恢复默认规则？LLM 配置不受影响。" @confirm="reset">
                <a-button danger>恢复默认规则</a-button>
              </a-popconfirm>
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

          <a-card title="说明" size="small" style="margin-top:12px">
            <p style="margin:0;color:rgba(0,0,0,.65);font-size:13px;line-height:1.8">
              修改只影响之后的运行，已生成的历史报告与回测记录不变。规则调整后建议观察 3-5 期命中率变化再决定是否回调。
              分档类参数（营收/净利/ROE）为 JSON 数组格式 <code class="mono">[[阈值,加分],...]</code>，完整编辑与版本回滚请前往
              <a @click="goIndicators">指标管理</a>。保存时会校验权重和=1 与阈值单调性，不合法会被拒绝。
            </p>
          </a-card>

          <a-card size="small" style="margin-top:12px">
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
      const rules = ref({}); const llm = ref({}); const loading = ref(true);
      const saving = ref(false); const testing = ref(false);
      const msg = ref({ text: '', type: 'success' });
      // 系统配置（PRD §9.2）：可写项 + 只读调度信息
      const sys = ref({ sources_enabled: {} });
      const sysDefaults = ref({});
      const schedules = ref([]);
      const scheduleNote = ref('');
      const sysSaving = ref(false);
      const sysMsg = ref({ text: '', type: 'success' });
      const sourceLabels = { eastmoney: '东方财富', tencent: '腾讯财经', ths: '同花顺', rss: '国外 RSS' };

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
      async function loadLlmStats() {
        statLoading.value = true;
        try {
          llmStats.value = await api.get(apiUrl('settings/llm/stats?days=' + statDays.value));
        } catch (e) { console.error('LLM 统计加载失败:', e); }
        statLoading.value = false;
      }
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
      }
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
      onMounted(async () => {
        try {
          const r = await api.get(apiUrl('settings'));
          rules.value = r.rules; llm.value = r.llm;
        } catch (e) { console.error(e); }
        await loadSys();
        await loadLlmStats();
        loading.value = false;
      });
      const goIndicators = () => { window.location.hash = '#/backtest/indicators'; };
      const goTasks = () => { window.location.hash = '#/settings/tasks'; };
      const save = async () => {
        saving.value = true;
        try {
          await api.post(apiUrl('settings'), { rules: rules.value, llm: llm.value });
          msg.value = { text: '配置已保存（生成新规则版本），下次运行生效', type: 'success' };
        } catch (e) { msg.value = { text: e.message, type: 'error' }; }
        saving.value = false;
      };
      const reset = async () => {
        try {
          const r = await api.post(apiUrl('settings'), { action: 'reset_rules' });
          rules.value = r.rules;
          msg.value = { text: '已恢复默认规则', type: 'info' };
        } catch (e) { msg.value = { text: e.message, type: 'error' }; }
      };
      const testLlm = async () => {
        testing.value = true;
        try {
          const r = await api.post(apiUrl('settings'), {
            action: 'test_llm', llm_api_base: llm.value.api_base,
            llm_api_key: llm.value.api_key, llm_model: llm.value.model,
          });
          msg.value = { text: r.message, type: r.ok ? 'success' : 'error' };
          await loadLlmStats();      // 这次测试已落库，立即反映到统计里
        } catch (e) { msg.value = { text: e.message, type: 'error' }; }
        testing.value = false;
      };
      return { rules, llm, loading, saving, testing, msg, save, reset, testLlm, goIndicators,
               sys, schedules, scheduleNote, sysSaving, sysMsg, sourceLabels, schedCols,
               saveSys, resetSys, goTasks,
               llmStats, statDays, statLoading, statCols, recentCols, loadLlmStats,
               pctText, secText, rateColor, llmStateLabel, llmStateColor };
    },
  };

export { Settings };
