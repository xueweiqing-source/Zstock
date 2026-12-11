/* 自定义分组（PRD §6.4：新建 / 重命名 / 排序 / 删除） */
/* 由 build/src/main.js 拆分而来（P2-1），外层缩进保留原样 */
import * as Vue from 'vue';
import { api, apiUrl } from '../core/api.js';
import { Watchlist } from '../pages/watchlist.js';
import { onMounted, reactive, ref } from 'vue';

  // ---------- 自定义分组（PRD §6.4：新建/重命名/排序/删除 + 组内个股）----------
  const Groups = {
    components: { Watchlist },
    template: `
      <div>
        <a-card size="small">
          <template #title>
            <span class="sec-title">自定义分组</span>
            <span class="sec-sub">一个标的可属多个分组（D8）；删除分组只解除关联，不删自选记录</span>
          </template>
          <template #extra>
            <a-input v-model:value="newName" size="small" placeholder="新分组名" style="width:150px" @pressEnter="create" />
            <a-button size="small" type="primary" style="margin-left:6px" :loading="creating" @click="create">新建分组</a-button>
          </template>

          <a-alert v-if="msg.text" :type="msg.type" :message="msg.text" show-icon closable
                   style="margin-bottom:10px" @close="msg.text=''" />

          <!-- antd-vue 4.x 的 Table 只认扁平 expandedRowKeys/onExpand，
               不认 React 风格的 :expandable="{...}" 对象（会被当 attr 丢弃，展开行渲染为空） -->
          <a-table :dataSource="groups" :columns="cols" rowKey="id" size="small" :pagination="false"
                   :expandedRowKeys="expanded" @expand="(ex, rec) => toggle(rec, ex)">
            <template #bodyCell="{ column, record }">
              <template v-if="column.key === 'name'">
                <a-input v-if="editId === record.id" v-model:value="editName" size="small" style="width:160px"
                         @pressEnter="rename(record)" />
                <template v-else>
                  <a class="link" @click="toggle(record, !expanded.includes(record.id))">{{ record.name }}</a>
                  <a-tag v-if="record.is_default" color="blue" style="margin-left:6px">默认</a-tag>
                </template>
              </template>
              <template v-else-if="column.key === 'act'">
                <a v-if="editId === record.id" @click="rename(record)">保存</a>
                <a v-else @click="editId = record.id; editName = record.name">重命名</a>
                <a-divider type="vertical" />
                <a @click="move(record, -1)">上移</a>
                <a-divider type="vertical" />
                <a @click="move(record, 1)">下移</a>
                <template v-if="!record.is_default">
                  <a-divider type="vertical" />
                  <a-popconfirm :title="'删除分组「' + record.name + '」？组内 ' + record.count + ' 条自选保留，无组标的回落默认分组'"
                                @confirm="remove(record)">
                    <a style="color:#cf1322">删除</a>
                  </a-popconfirm>
                </template>
              </template>
            </template>
            <template #expandedRowRender="{ record }">
              <Watchlist v-if="expanded.includes(record.id)" :groupId="record.id" />
              <div v-if="expanded.includes(record.id) && !record.count" class="empty-tip">
                空分组 —— 到「股票池」添加个股时勾选本分组，或在自选池批量「加入分组」。
              </div>
            </template>
          </a-table>
        </a-card>
      </div>`,
    setup() {
      const groups = ref([]);
      const newName = ref('');
      const creating = ref(false);
      const editId = ref(null);
      const editName = ref('');
      const expanded = ref([]);
      const msg = reactive({ text: '', type: 'info' });
      const cols = [
        { title: '分组名', key: 'name' },
        { title: '个股数', dataIndex: 'count', key: 'count', width: 90 },
        { title: '排序', dataIndex: 'sort_order', key: 'sort', width: 70 },
        { title: '操作', key: 'act', width: 260 },
      ];
      async function load() {
        try {
          const d = await api.get(apiUrl('groups'));
          groups.value = d.items || [];
        } catch (e) { msg.text = e.message; msg.type = 'error'; }
      }
      function toggle(rec, ex) {
        expanded.value = ex ? [...expanded.value, rec.id] : expanded.value.filter(x => x !== rec.id);
      }
      async function create() {
        if (!newName.value.trim()) return;
        creating.value = true;
        try {
          const r = await api.post(apiUrl('groups'), { name: newName.value.trim() });
          msg.text = r.message; msg.type = 'success';
          newName.value = '';
          await load();
        } catch (e) { msg.text = e.message; msg.type = 'error'; }
        creating.value = false;
      }
      async function rename(rec) {
        try {
          await api.patch(apiUrl('groups/' + rec.id), { name: editName.value.trim() });
          editId.value = null;
          await load();
        } catch (e) { msg.text = e.message; msg.type = 'error'; }
      }
      async function move(rec, dir) {
        // 与相邻非默认组交换 sort_order（默认组恒置顶，不参与）
        const movable = groups.value.filter(g => !g.is_default);
        const idx = movable.findIndex(g => g.id === rec.id);
        const other = movable[idx + dir];
        if (!other) return;
        try {
          await api.patch(apiUrl('groups/' + rec.id), { sort_order: other.sort_order });
          await api.patch(apiUrl('groups/' + other.id), { sort_order: rec.sort_order });
          await load();
        } catch (e) { msg.text = e.message; msg.type = 'error'; }
      }
      async function remove(rec) {
        try {
          const r = await api.del(apiUrl('groups/' + rec.id));
          msg.text = r.message; msg.type = 'success';
          expanded.value = expanded.value.filter(x => x !== rec.id);
          await load();
        } catch (e) { msg.text = e.message; msg.type = 'error'; }
      }
      onMounted(load);
      return { groups, newName, creating, editId, editName, expanded, msg, cols,
               load, toggle, create, rename, move, remove };
    },
  };

export { Groups };
