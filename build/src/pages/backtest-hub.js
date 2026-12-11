/* 回测管理（P1-2：回测任务 / 预测对账 两个页签） */
/* 由 build/src/main.js 拆分而来（P2-1），外层缩进保留原样 */
import * as Vue from 'vue';
import { Backtest } from '../pages/backtest-accuracy.js';
import { BacktestTasks } from '../pages/backtest-tasks.js';
import { ref, watch } from 'vue';

  // ---------- 回测 ----------
  // ---------- 回测管理（P1-2：任务 / 对账 两个页签）----------
  // 为什么不再让对账页独立成 `#/accuracy` 孤岛：
  // 1.x 的"准确率对账"侧栏没有入口、新版任务页也没有跳转，用户根本走不到；
  // 而它承载的恰恰是"预测到底准不准"这个回测的下游结论。归到「回测与准确率」
  // 下的第二个页签，才和菜单名对得上，也才能从任务列表直接看到命中率。
  const BacktestHub = {
    props: ['params'],
    components: { BacktestTasks, Backtest },
    template: `
      <div>
        <a-tabs :activeKey="tab" @change="onTab" size="small" style="margin-bottom:4px">
          <a-tab-pane key="tasks" tab="回测任务" />
          <a-tab-pane key="accuracy" tab="预测对账" />
        </a-tabs>
        <BacktestTasks v-if="tab === 'tasks'" :params="params" />
        <Backtest v-else :params="params" />
      </div>`,
    setup(props) {
      const tab = ref((props.params && props.params.tab) === 'accuracy' ? 'accuracy' : 'tasks');
      watch(() => props.params && props.params.tab, (v) => {
        tab.value = v === 'accuracy' ? 'accuracy' : 'tasks';
      });
      // 切页签写回 hash：刷新/收藏后能停在同一页签，浏览器前进后退也正确
      const onTab = (k) => {
        tab.value = k;
        window.location.hash = k === 'accuracy' ? '#/backtest/accuracy' : '#/backtest';
      };
      return { tab, onTab };
    },
  };

export { BacktestHub };
