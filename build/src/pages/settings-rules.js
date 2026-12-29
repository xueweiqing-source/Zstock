/* 规则与研判 · 页签 1：规则阈值（三层权重 / 基本面 / 估值 / 技术面 / 大盘与回测）
 * 由 build/src/pages/settings.js 按页签拆出（docs/PRD-规则与研判Tab拆分.md §3.2）。
 * 只读写 rules：保存只提交 { rules }，不触碰 LLM 与系统配置。
 */
import * as Vue from 'vue';
import { api, apiUrl } from '../core/api.js';
import { onMounted, ref } from 'vue';

  const SettingsRules = {
    template: `
      <div>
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

          <a-space style="margin-top:12px">
            <a-button type="primary" :loading="saving" @click="save">保存规则</a-button>
            <a-popconfirm title="确认恢复默认规则？LLM 配置不受影响。" @confirm="reset">
              <a-button danger>恢复默认规则</a-button>
            </a-popconfirm>
          </a-space>

          <a-card title="说明" size="small" style="margin-top:12px">
            <p style="margin:0;color:rgba(0,0,0,.65);font-size:13px;line-height:1.8">
              修改只影响之后的运行，已生成的历史报告与回测记录不变。规则调整后建议观察 3-5 期命中率变化再决定是否回调。
              分档类参数（营收/净利/ROE）为 JSON 数组格式 <code class="mono">[[阈值,加分],...]</code>，完整编辑与版本回滚请前往
              <a @click="goIndicators">指标管理</a>。保存时会校验权重和=1 与阈值单调性，不合法会被拒绝。
            </p>
          </a-card>
        </a-spin>
      </div>`,
    setup() {
      const rules = ref({});
      const loading = ref(true);
      const saving = ref(false);
      const msg = ref({ text: '', type: 'success' });

      async function load() {
        try {
          const r = await api.get(apiUrl('settings'));
          rules.value = r.rules;
        } catch (e) { console.error(e); }
        loading.value = false;
      }
      onMounted(load);

      const goIndicators = () => { window.location.hash = '#/backtest/indicators'; };
      const save = async () => {
        saving.value = true;
        try {
          // 只提交 rules：页签拆分后规则与 LLM 各自保存，互不牵连
          await api.post(apiUrl('settings'), { rules: rules.value });
          msg.value = { text: '规则已保存（生成新版本），下次运行生效', type: 'success' };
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
      return { rules, loading, saving, msg, save, reset, goIndicators };
    },
  };

export { SettingsRules };
