/* 加自选弹窗（股票池 / 个股详情 / 首页预测栏共用） */
/* 由 build/src/main.js 拆分而来（P2-1），外层缩进保留原样 */
import * as Vue from 'vue';
import { api, apiUrl } from '../core/api.js';
import { computed, ref, watch } from 'vue';

  // ---------- 加自选弹窗（股票池 / 个股详情共用，PRD §6.2.2：添加时选分组）----------
  const AddWatchModal = {
    props: ['open', 'code', 'market', 'name'],
    emits: ['update:open', 'added'],
    template: `
      <a-modal :open="open" title="添加自选" :confirm-loading="saving"
               @ok="submit" @cancel="$emit('update:open', false)">
        <p style="margin-bottom:12px">
          <b>{{ name || code }}</b>
          <span class="mono" style="color:rgba(0,0,0,.45);margin-left:6px">{{ code }}.{{ market }}</span>
        </p>
        <a-form layout="vertical">
          <a-form-item label="加入分组（可多选，D8：一个标的可属多个分组）">
            <a-checkbox-group v-model:value="gids" :options="groupOpts" />
          </a-form-item>
          <a-form-item label="备注（可选）">
            <a-input v-model:value="note" placeholder="如：长期跟踪 / 财报前观察" :maxlength="255" />
          </a-form-item>
        </a-form>
        <a-alert v-if="err" type="error" :message="err" show-icon style="margin-top:4px" />
      </a-modal>`,
    setup(props, { emit }) {
      const gids = ref([]);
      const note = ref('');
      const groups = ref([]);
      const saving = ref(false);
      const err = ref('');
      const groupOpts = computed(() => groups.value.map(g => ({ label: g.name, value: g.id })));
      watch(() => props.open, async (v) => {
        if (!v) return;
        err.value = ''; note.value = '';
        try {
          const d = await api.get(apiUrl('groups'));
          groups.value = d.items || [];
          const def = groups.value.find(g => g.is_default);
          gids.value = def ? [def.id] : [];
        } catch (e) { err.value = e.message; }
      });
      async function submit() {
        saving.value = true; err.value = '';
        try {
          const r = await api.post(apiUrl('watchlist'), {
            code: props.code, market: props.market, name: props.name || '',
            group_ids: gids.value, note: note.value || undefined,
          });
          emit('added', r);
          emit('update:open', false);
        } catch (e) { err.value = e.message; }
        saving.value = false;
      }
      return { gids, note, groupOpts, saving, err, submit };
    },
  };

export { AddWatchModal };
