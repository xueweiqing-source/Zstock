/* 大师持仓：巴菲特（13F + 非 13F 全口径）/ 段永平 / 李录 / 林园 */
import * as Vue from 'vue';
import { api, apiUrl } from '../core/api.js';
import { computed, onMounted, ref, watch } from 'vue';

const TABS = [
  { key: 'berkshire', label: '巴菲特（伯克希尔）' },
  { key: 'duan', label: '段永平' },
  { key: 'li', label: '李录' },
  { key: 'lin', label: '林园' },
];

const Masters = {
  template: `
    <div>
      <h2 class="page-title">大师持仓</h2>
      <div class="mst-tabs">
        <a v-for="t in tabs" :key="t.key" :class="['mst-tab', { on: active === t.key }]" @click="go(t.key)">{{ t.label }}</a>
        <span class="mst-tab off">腾讯（待接入）</span>
      </div>

      <a-alert v-if="error" type="error" show-icon :message="error" style="margin-bottom:12px" />

      <a-spin :spinning="loading">
        <template v-if="data">
          <div class="mst-card">
            <div class="mst-meta">
              <span class="mst-tag"><i class="mst-dot"></i>{{ data.mode === '13f' ? 'SEC 13F 申报' : '公开重仓（非 13F）' }}</span>
              <span class="mst-tag gold">报告期 {{ data.asof }}</span>
              <span>{{ data.vehicle }}</span>
              <span>·</span>
              <span>行情 {{ data.quote_date }} 收盘</span>
              <span>·</span>
              <span>币种 {{ data.ccy }}</span>
              <span class="mst-right">数据快照 · 随版本发布</span>
            </div>
            <div class="mst-notice">{{ data.notice }}</div>
          </div>

          <div class="mst-kpis">
            <div class="mst-kpi">
              <div class="t">{{ data.mode === '13f' ? '13F 持仓市值' : '估算持仓市值' }}</div>
              <div class="v">{{ fmtMoney(data.total) }}</div>
              <div class="s">{{ data.items.length }} 只持仓<span v-if="data.mode === '13f'"> · 前五集中度 {{ fmtPct(kpi.top5, 1) }}</span></div>
            </div>
            <div class="mst-kpi" v-if="data.mode === '13f'">
              <div class="t">前五大集中度</div>
              <div class="v">{{ fmtPct(kpi.top5, 1) }}</div>
              <div class="s">{{ topNames }}</div>
            </div>
            <div class="mst-kpi" v-else>
              <div class="t">加权近三年涨跌</div>
              <div class="v" :class="kpi.lin3 >= 0 ? 'up' : 'down'">{{ signed(kpi.lin3, 1) }}</div>
              <div class="s">按持仓市值加权 · 前复权收盘价</div>
            </div>
            <div class="mst-kpi" v-if="data.mode === '13f'">
              <div class="t">估算总浮盈</div>
              <div class="v" :class="clsOf(kpi.pnl)">{{ fmtMoney(kpi.pnl) }}</div>
              <div class="s">成本约 {{ fmtMoney(kpi.cost) }} · 加权 {{ signed(kpi.pnlPct, 0) }} · {{ kpi.nEst }} 只可估</div>
            </div>
            <div class="mst-kpi" v-else>
              <div class="t">中药 + 白酒占比</div>
              <div class="v">{{ fmtPct(kpi.consPct, 1) }}</div>
              <div class="s">林园核心赛道：品牌中药、高端白酒</div>
            </div>
            <div class="mst-kpi" v-if="data.mode === '13f'">
              <div class="t">近三年浮盈</div>
              <div class="v" :class="clsOf(kpi.pnl3)">{{ fmtMoney(kpi.pnl3) }}</div>
              <div class="s">加权 {{ signed(kpi.pnl3Pct, 1) }} · 现股数 ×（现价 − 2023-12-11 收盘）</div>
            </div>
          </div>

          <div class="mst-summ" v-if="data.mode === '13f' && hasSummary">
            <b>{{ data.change_period[0] }}→{{ data.change_period[1] }} 调仓：</b>
            <span>新增 {{ (data.summary['新增'] || []).length }}（{{ groupNames('新增') }}）</span>
            <span>加仓 {{ (data.summary['加仓'] || []).length }}（{{ groupNames('加仓') }}）</span>
            <span>减仓 {{ (data.summary['减仓'] || []).length }}（{{ groupNames('减仓') }}）</span>
            <span>清仓 {{ (data.summary['清仓'] || []).length }}（{{ groupNames('清仓') }}）</span>
          </div>

          <div class="mst-card" v-if="data.mode === '13f'">
            <table class="mst-table">
              <thead><tr>
                <th style="width:52px">排名</th><th>股票 / 代码</th><th class="ctr">首次买入</th>
                <th class="num">持仓股数</th><th class="num">现价</th><th class="num">当前金额</th>
                <th style="width:170px">比重</th><th class="num">估算盈亏</th><th class="num">近三年涨跌</th>
                <th class="ctr" style="width:104px">最近变动</th>
              </tr></thead>
              <tbody>
                <tr v-for="(x, i) in data.items" :key="x.ticker || x.name">
                  <td class="ctr">{{ i + 1 }}</td>
                  <td class="mst-stock">
                    <b>{{ x.name }}</b><span class="mst-code">{{ x.ticker || '未上市' }}</span>
                    <span class="mst-en">{{ x.cls ? x.cls + ' · ' : '' }}{{ x.en }}</span>
                  </td>
                  <td class="ctr">{{ x.first_buy }}<span v-if="x.est" class="mst-est">估</span></td>
                  <td class="num">{{ fmtInt(x.shares) }}</td>
                  <td class="num">{{ x.px == null ? '—' : x.px.toFixed(2) }}</td>
                  <td class="num"><b>{{ fmtMoney(x.value) }}</b></td>
                  <td>
                    <div class="mst-wbar"><i :style="{ width: barW(x.weight) + 'px' }"></i><b>{{ x.weight.toFixed(2) }}%</b></div>
                  </td>
                  <td class="num"><span v-if="x.pnl_pct == null" class="na">—</span><span v-else :class="clsOf(x.pnl_pct)">{{ signed(x.pnl_pct, 1) }}</span></td>
                  <td class="num"><span v-if="x.p3_pct == null" class="na">—</span><span v-else :class="clsOf(x.p3_pct)">{{ signed(x.p3_pct, 1) }}</span></td>
                  <td class="ctr">
                    <span v-if="!x.change" class="mst-tg gray">—</span>
                    <template v-else>
                      <span :class="['mst-tg', CHG_CLS[x.change.type] || 'gray']">{{ x.change.type }}</span>
                      <div class="mst-pct">{{ x.change.delta_pct == null ? (x.change.q || '') : signed(x.change.delta_pct, 0) }}</div>
                    </template>
                  </td>
                </tr>
              </tbody>
            </table>
            <div class="mst-foot" v-html="data.foot"></div>
          </div>

          <div class="mst-card" v-if="data.mode === 'public'">
            <table class="mst-table">
              <thead><tr>
                <th style="width:52px">排名</th><th>股票 / 代码</th><th class="ctr">行业</th>
                <th class="num">持仓股数</th><th class="num">现价</th><th class="num">估算市值</th>
                <th class="num">比重</th><th class="num">近三年涨跌</th><th>持有逻辑</th>
              </tr></thead>
              <tbody>
                <tr v-for="(x, i) in data.items" :key="x.ticker">
                  <td class="ctr">{{ i + 1 }}</td>
                  <td class="mst-stock">
                    <b>{{ x.name }}</b><span class="mst-code">{{ x.ticker }}</span>
                    <span class="mst-en">{{ x.en }}</span>
                  </td>
                  <td class="ctr"><span class="mst-tag plain">{{ x.industry }}</span></td>
                  <td class="num">{{ x.shares == null ? '—' : fmtInt(x.shares) }}</td>
                  <td class="num">{{ x.px.toFixed(2) }}</td>
                  <td class="num"><b>{{ (x.value / 1e8).toFixed(1) }} 亿</b></td>
                  <td class="num">{{ x.weight.toFixed(1) }}%</td>
                  <td class="num"><span v-if="x.p3_pct == null" class="na">—</span><span v-else :class="clsOf(x.p3_pct)">{{ signed(x.p3_pct, 1) }}</span></td>
                  <td class="mst-note">{{ x.note }}</td>
                </tr>
              </tbody>
            </table>
            <div class="mst-foot">{{ data.foot }}</div>
          </div>

          <!-- 伯克希尔：全口径 + 非 13F -->
          <template v-if="active === 'berkshire' && n13">
            <div class="mst-card">
              <div class="mst-card-title">全口径汇总<span class="hint">13F 美股 + 日本商社 + 现金/短债 + 优先股/权证，同一时点、同一币种合并</span></div>
              <div class="mst-stack">
                <i class="s-cash" :style="{ width: n13.cash.weight_all + '%' }"></i>
                <i class="s-13f" :style="{ width: n13.weight_13f + '%' }"></i>
                <i class="s-jp" :style="{ width: n13.japan.weight_all + '%' }"></i>
                <i class="s-pref" :style="{ width: n13.oxy_pref.weight_all + '%' }"></i>
              </div>
              <div class="mst-legend">
                <span><i class="s-cash"></i>现金及短债 {{ n13.cash.weight_all.toFixed(1) }}%</span>
                <span><i class="s-13f"></i>13F 美股 {{ n13.weight_13f.toFixed(1) }}%</span>
                <span><i class="s-jp"></i>日本五大商社 {{ n13.japan.weight_all.toFixed(1) }}%</span>
                <span><i class="s-pref"></i>OXY 优先股 {{ n13.oxy_pref.weight_all.toFixed(1) }}%</span>
              </div>
              <table class="mst-table">
                <thead><tr><th>资产类别</th><th class="num">市值（USD）</th><th class="num">占全口径</th><th>说明</th></tr></thead>
                <tbody>
                  <tr><td><b>13F 美股多头</b></td><td class="num"><b>{{ fmtMoney(n13.total_13f) }}</b></td><td class="num">{{ n13.weight_13f.toFixed(1) }}%</td><td>{{ data.items.length }} 只 · 前五集中度 {{ kpi.top5.toFixed(1) }}%</td></tr>
                  <tr><td><b>日本五大商社</b></td><td class="num">{{ fmtMoney(n13.japan.value) }}</td><td class="num">{{ n13.japan.weight_all.toFixed(1) }}%</td><td>持股均 &gt;10% · 成本 {{ fmtMoney(n13.japan.cost) }}</td></tr>
                  <tr><td><b>现金及短期国债</b></td><td class="num">{{ fmtMoney(n13.cash.gross) }}</td><td class="num">{{ n13.cash.weight_all.toFixed(1) }}%</td><td>剔除铁路/公用事业与未结算款后 {{ fmtMoney(n13.cash.net) }}</td></tr>
                  <tr><td><b>西方石油 8% 优先股</b></td><td class="num">{{ fmtMoney(n13.oxy_pref.value) }}</td><td class="num">{{ n13.oxy_pref.weight_all.toFixed(1) }}%</td><td>年息 {{ fmtMoney(n13.oxy_pref.annual_div) }}</td></tr>
                  <tr><td><b>西方石油认股权证</b></td><td class="num">$0</td><td class="num">—</td><td>行权价 $62.50 · 现价 ${{ (n13.oxy_warrant.px || 0).toFixed(2) }} 虚值</td></tr>
                  <tr class="sumrow"><td><b>合计</b></td><td class="num"><b>{{ fmtMoney(n13.total_all) }}</b></td><td class="num">100.0%</td><td>13F {{ fmtMoney(n13.total_13f) }} + 非 13F {{ fmtMoney(n13.total_non13f) }} · 现金类占 {{ n13.cash.weight_all.toFixed(1) }}%</td></tr>
                </tbody>
              </table>
              <div class="mst-foot">「全口径」= 可交易证券 + 现金/短债 的合并口径，不含 BNSF、BHE、保险等并表运营子公司；比亚迪 H 已于 2025-09 清仓，不计入。</div>
            </div>

            <div class="mst-card">
              <div class="mst-card-title">非 13F 持仓<span class="hint">补充披露：10-Q 财报 + 公司公告 + 港交所权益披露</span></div>
              <div class="mst-mini">
                <div class="mst-kpi"><div class="t">非 13F 资产合计</div><div class="v">{{ fmtMoney(n13.total_non13f) }}</div><div class="s">占全口径 {{ pctAll(n13.total_non13f) }}%</div></div>
                <div class="mst-kpi"><div class="t">现金及短期国债</div><div class="v">{{ fmtMoney(n13.cash.gross) }}</div><div class="s">占全口径 {{ n13.cash.weight_all.toFixed(1) }}%</div></div>
                <div class="mst-kpi"><div class="t">日本五大商社</div><div class="v">{{ fmtMoney(n13.japan.value) }}</div><div class="s">成本 {{ fmtMoney(n13.japan.cost) }} · 估算 <span class="up">+{{ n13.japan.pnl_pct.toFixed(0) }}%</span></div></div>
                <div class="mst-kpi"><div class="t">西方石油优先股</div><div class="v">{{ fmtMoney(n13.oxy_pref.value) }}</div><div class="s">8% 永续 · 年息 {{ fmtMoney(n13.oxy_pref.annual_div) }}</div></div>
              </div>

              <h3 class="mst-h3">日本五大商社<span class="hint">持股均超过 10% · 2019 年起分批建仓 · 日元债融资</span></h3>
              <table class="mst-table">
                <thead><tr><th>标的</th><th class="num">持股比例</th><th class="num">现价（JPY）</th><th class="num">市值（USD）</th><th class="num">占全口径</th></tr></thead>
                <tbody>
                  <tr v-for="x in n13.japan.items" :key="x.code">
                    <td class="mst-stock"><b>{{ x.cn }}</b><span class="mst-code">{{ x.code }}</span><span class="mst-en">{{ x.en }}</span></td>
                    <td class="num">{{ x.stake.toFixed(1) }}%</td>
                    <td class="num">{{ fmtInt(x.px) }}</td>
                    <td class="num"><b>{{ fmtMoney(x.value) }}</b></td>
                    <td class="num">{{ x.weight_all.toFixed(2) }}%</td>
                  </tr>
                  <tr class="sumrow">
                    <td colspan="3">合计 · 成本 {{ fmtMoney(n13.japan.cost) }} · 估算浮盈 <span class="up">+{{ fmtMoney(n13.japan.pnl) }}</span>（<span class="up">+{{ n13.japan.pnl_pct.toFixed(0) }}%</span>）· 2025 年股息约 {{ fmtMoney(n13.japan.div_2025) }}</td>
                    <td class="num"><b>{{ fmtMoney(n13.japan.value) }}</b></td>
                    <td class="num">{{ n13.japan.weight_all.toFixed(2) }}%</td>
                  </tr>
                </tbody>
              </table>

              <h3 class="mst-h3">其他非 13F 资产</h3>
              <table class="mst-table">
                <thead><tr><th>资产</th><th>类型</th><th class="num">规模</th><th>说明</th><th class="num">占全口径</th></tr></thead>
                <tbody>
                  <tr><td><b>现金及短期国债</b></td><td>现金 / T-bill</td><td class="num"><b>{{ fmtMoney(n13.cash.gross) }}</b></td><td>收益率约 4%–5%；剔除铁路/公用事业与未结算款后 {{ fmtMoney(n13.cash.net) }}</td><td class="num">{{ n13.cash.weight_all.toFixed(1) }}%</td></tr>
                  <tr><td><b>西方石油 8% 优先股</b><span class="mst-est">非上市</span></td><td>优先股</td><td class="num"><b>{{ fmtMoney(n13.oxy_pref.value) }}</b></td><td>年息 {{ fmtMoney(n13.oxy_pref.annual_div) }}（8% 累计）· 永久资本</td><td class="num">{{ n13.oxy_pref.weight_all.toFixed(1) }}%</td></tr>
                  <tr><td><b>西方石油认股权证</b><span class="mst-est">衍生品</span></td><td>权证</td><td class="num">8,000 万股 · 行权价 $62.50</td><td>现价 ${{ (n13.oxy_warrant.px || 0).toFixed(2) }} · 内在价值 $0（虚值）</td><td class="num">—</td></tr>
                  <tr class="sumrow"><td colspan="2"><b>非 13F 资产合计</b></td><td class="num"><b>{{ fmtMoney(n13.total_non13f) }}</b></td><td>—</td><td class="num">{{ pctAll(n13.total_non13f) }}%</td></tr>
                  <tr class="sumrow"><td colspan="2"><b>全口径投资资产</b></td><td class="num"><b>{{ fmtMoney(n13.total_all) }}</b></td><td>13F {{ fmtMoney(n13.total_13f) }} + 非 13F {{ fmtMoney(n13.total_non13f) }} · 现金类占 {{ n13.cash.weight_all.toFixed(1) }}%</td><td class="num">100.0%</td></tr>
                </tbody>
              </table>

              <h3 class="mst-h3">已退出：比亚迪 H<span class="hint">2008 买入 2.25 亿股 · 2025-09 确认清仓 · 回报约 38 倍</span></h3>
              <table class="mst-table">
                <thead><tr><th class="ctr" style="width:90px">时间</th><th>事件</th><th class="num">数量 / 价格</th></tr></thead>
                <tbody>
                  <tr v-for="e in n13.byd.events" :key="e[0]">
                    <td class="ctr">{{ e[0] }}</td><td>{{ e[1] }}</td><td class="num">{{ e[2] }}</td>
                  </tr>
                  <tr class="sumrow"><td class="ctr">合计</td><td>持有 17 年</td><td class="num">股价涨幅约 3,890% · 回报约 38 倍</td></tr>
                </tbody>
              </table>
              <div class="mst-foot">现金及短债为 2026-09-30 财报口径（含铁路/公用事业现金与未结算购置款），剔除后约 {{ fmtMoney(n13.cash.net) }}；商社市值为 2026-12-11 收盘 × 持股比例 × USDJPY {{ n13.usdjpy.toFixed(2) }} 的估算；OXY 优先股按面值 100% 列示，权证内在价值按现价与行权价差额计算；比亚迪数据来自港交所权益披露与公司公告。</div>
            </div>
          </template>

          <!-- 段永平 / 李录：调仓明细 -->
          <div class="mst-card" v-if="data.mode === '13f' && active !== 'berkshire'">
            <div class="mst-card-title">调仓明细<span class="hint">按 13F 股数环比 · {{ data.change_period[0] }} → {{ data.change_period[1] }}</span></div>
            <table class="mst-table">
              <thead><tr><th class="ctr" style="width:90px">类型</th><th>标的</th><th class="num">数量</th></tr></thead>
              <tbody>
                <tr v-for="g in changeGroups" :key="g.kind">
                  <td class="ctr"><span :class="['mst-tg', CHG_CLS[g.kind]]">{{ g.kind }}</span></td>
                  <td><span v-for="x in g.items" :key="x.name" class="mst-chip">{{ x.name }}{{ x.delta_pct == null ? '' : ' ' + signed(x.delta_pct, 0) }}</span><span v-if="!g.items.length" class="na">无</span></td>
                  <td class="num">{{ g.items.length }} 只</td>
                </tr>
              </tbody>
            </table>
            <div class="mst-foot">变动幅度为股数环比；「新增」为本季首次出现在 13F。</div>
          </div>
        </template>
      </a-spin>
    </div>`,
  props: ['params'],
  setup(props) {
    const active = ref('berkshire');
    const data = ref(null);
    const loading = ref(false);
    const error = ref('');
    const CHG_CLS = { '新增': 'blue', '加仓': 'red', '减仓': 'green', '清仓': 'gray' };

    const keyFromProps = () => {
      const id = props.params && props.params.id;
      return TABS.some(t => t.key === id) ? id : 'berkshire';
    };

    async function load(k) {
      loading.value = true;
      error.value = '';
      data.value = null;
      try {
        data.value = await api.get(apiUrl('masters/' + k));
      } catch (e) {
        error.value = e.message || '加载失败';
      } finally {
        loading.value = false;
      }
    }

    function go(k) {
      if (k === active.value) return;
      active.value = k;
      window.location.hash = '#/masters/' + k;
    }

    watch(() => props.params && props.params.id, () => {
      const k = keyFromProps();
      if (k !== active.value) active.value = k;
    });
    watch(active, k => load(k));
    onMounted(() => {
      active.value = keyFromProps();
      load(active.value);
    });

    const kpi = computed(() => {
      const d = data.value;
      if (!d) return { top5: 0, pnl: 0, cost: 0, pnlPct: 0, pnl3: 0, pnl3Pct: 0, nEst: 0, maxW: 1, lin3: 0, consPct: 0 };
      const items = d.items;
      const top5 = items.slice(0, 5).reduce((s, x) => s + x.weight, 0);
      const est = items.filter(x => x.px != null && x.cost_px != null && x.shares != null);
      const pnl = est.reduce((s, x) => s + x.shares * (x.px - x.cost_px), 0);
      const cost = est.reduce((s, x) => s + x.shares * x.cost_px, 0);
      const threes = items.filter(x => x.px != null && x.p3_px != null && x.shares != null);
      const pnl3 = threes.reduce((s, x) => s + x.shares * (x.px - x.p3_px), 0);
      const base3 = threes.reduce((s, x) => s + x.shares * x.p3_px, 0);
      const wsum = items.reduce((s, x) => s + x.value, 0) || 1;
      const lin3 = items.reduce((s, x) => s + x.value * (x.p3_pct || 0), 0) / wsum;
      const consPct = items.filter(x => x.industry === '白酒' || x.industry === '中药')
        .reduce((s, x) => s + x.value, 0) / wsum * 100;
      return {
        top5, pnl, cost, pnlPct: cost ? pnl / cost * 100 : 0,
        pnl3, pnl3Pct: base3 ? pnl3 / base3 * 100 : 0,
        nEst: est.length, maxW: Math.max(1, ...items.map(x => x.weight)),
        lin3, consPct,
      };
    });

    const n13 = computed(() => (data.value && data.value.extra && data.value.extra.non13f) || null);
    const hasSummary = computed(() => {
      const s = data.value && data.value.summary;
      return !!(s && Object.values(s).some(a => a && a.length));
    });
    const topNames = computed(() => {
      if (!data.value) return '';
      return data.value.items.slice(0, 3).map(x => x.name + ' ' + x.weight.toFixed(1) + '%').join(' · ');
    });
    const changeGroups = computed(() => {
      const s = (data.value && data.value.summary) || {};
      return ['新增', '加仓', '减仓', '清仓'].map(kind => ({ kind, items: s[kind] || [] }));
    });

    function fmtMoney(v) {
      if (v == null) return '—';
      const ccy = data.value && data.value.ccy === 'CNY' ? '¥' : '$';
      const a = Math.abs(v);
      const s = v < 0 ? '-' : '';
      if (ccy === '¥') {
        if (a >= 1e8) return s + ccy + (a / 1e8).toFixed(1) + ' 亿';
        return s + ccy + (a / 1e4).toFixed(0) + ' 万';
      }
      if (a >= 1e9) return s + ccy + (a / 1e9).toFixed(1) + 'B';
      if (a >= 1e6) return s + ccy + (a / 1e6).toFixed(1) + 'M';
      return s + ccy + (a / 1e3).toFixed(0) + 'K';
    }
    const fmtInt = v => (v == null ? '—' : v.toLocaleString('en-US'));
    const fmtPct = (v, d) => (v == null ? '—' : v.toFixed(d) + '%');
    const signed = (v, d) => (v == null ? '—' : (v > 0 ? '+' : '') + v.toFixed(d) + '%');
    const clsOf = v => (v > 0 ? 'up' : (v < 0 ? 'down' : 'na'));
    const barW = w => Math.max(3, Math.round(w / kpi.value.maxW * 100));
    const pctAll = v => (n13.value ? (v / n13.value.total_all * 100).toFixed(1) : '—');
    const groupNames = kind => {
      const arr = (data.value.summary && data.value.summary[kind]) || [];
      if (!arr.length) return '无';
      return arr.map(x => x.name + (x.delta_pct == null ? '' : ' ' + signed(x.delta_pct, 0))).join('、');
    };

    return {
      tabs: TABS, active, data, loading, error, CHG_CLS, kpi, n13, hasSummary,
      topNames, changeGroups, go,
      fmtMoney, fmtInt, fmtPct, signed, clsOf, barW, pctAll, groupNames,
    };
  },
};

export { Masters };
