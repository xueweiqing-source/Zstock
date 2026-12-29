/* 规则与研判（页签容器：规则与研判 / LLM 研判配置 / 系统配置）
 * 页签拆分见 docs/PRD-规则与研判Tab拆分.md；三个页签各管各的数据与保存：
 *   rules  → settings-rules.js   只提交 { rules }，保存生成新规则版本
 *   llm    → settings-llm.js     只提交 { llm }，含 LLM 调用统计（懒加载）
 *   system → settings-system.js  GET/POST /api/settings/system，即时生效
 * 页签状态写入 hash（#/settings、#/settings/llm、#/settings/system），与「回测与准确率」一致。
 * 首次访问某页签才挂载并请求自身接口；访问过的页签用 v-show 保活（切回不丢未保存编辑、不重复请求）。
 */
import * as Vue from 'vue';
import { SettingsRules } from './settings-rules.js';
import { SettingsLlm } from './settings-llm.js';
import { SettingsSystem } from './settings-system.js';
import { reactive, ref, watch } from 'vue';

  const TABS = ['rules', 'llm', 'system'];
  const TAB_HASH = { rules: '#/settings', llm: '#/settings/llm', system: '#/settings/system' };

  const Settings = {
    props: ['params'],
    components: { SettingsRules, SettingsLlm, SettingsSystem },
    template: `
      <div>
        <h2 class="page-title">规则与研判</h2>
        <p class="page-desc">按能力拆分为规则阈值 / LLM 研判 / 系统运行参数三块；修改下次运行生效，历史报告与回测记录不变。完整规则版本管理请前往「指标管理」。</p>
        <a-tabs :activeKey="tab" @change="onTab" size="small" style="margin-bottom:4px">
          <a-tab-pane key="rules" tab="规则与研判" />
          <a-tab-pane key="llm" tab="LLM 研判配置" />
          <a-tab-pane key="system" tab="系统配置" />
        </a-tabs>
        <SettingsRules v-if="visited.rules" v-show="tab === 'rules'" />
        <SettingsLlm v-if="visited.llm" v-show="tab === 'llm'" />
        <SettingsSystem v-if="visited.system" v-show="tab === 'system'" />
      </div>`,
    setup(props) {
      const tab = ref(TABS.includes(props.params && props.params.tab) ? props.params.tab : 'rules');
      // 已挂载过的页签：首次进入才 true，之后靠 v-show 保活
      const visited = reactive({
        rules: tab.value === 'rules',
        llm: tab.value === 'llm',
        system: tab.value === 'system',
      });
      // 用响应式 prop 同步（浏览器前进后退 / 地址栏直达都经 hashchange → parseRoute → params）
      watch(() => props.params && props.params.tab, (v) => {
        const k = TABS.includes(v) ? v : 'rules';
        tab.value = k;
        visited[k] = true;
      });
      // 切页签写回 hash：刷新/收藏后能停在同一页签，浏览器前进后退也正确
      const onTab = (k) => {
        tab.value = k;
        visited[k] = true;
        const h = TAB_HASH[k] || '#/settings';
        if (window.location.hash !== h) window.location.hash = h;
      };
      return { tab, visited, onTab };
    },
  };

export { Settings };
