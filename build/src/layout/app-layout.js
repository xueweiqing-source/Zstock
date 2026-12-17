/* 外层布局：侧栏菜单 / 面包屑 / 改密弹窗 */
/* 由 build/src/main.js 拆分而来（P2-1），外层缩进保留原样 */
import * as Vue from 'vue';
import { api, apiUrl } from '../core/api.js';
import { computed, onMounted, reactive, ref } from 'vue';

  // ---------- 布局 ----------
  const menuItems = [
    { key: '#/home', label: '首页' },
    { key: '#/pool', label: '股票池' },
    { key: '#/value', label: '价值投资分析' },
    { key: '#/masters', label: '大师持仓' },
    { key: '#/reports', label: '报告中心' },
    { key: '#/backtest', label: '回测与准确率' },
    { key: '#/settings', label: '规则与研判' },
  ];
  // 详情类路由 → 所属菜单（面包屑与侧栏高亮用）
  const menuAlias = { pool: 'pool', bt: 'backtest', 'bt-detail': 'backtest',
                      'bt-compare': 'backtest', accuracy: 'backtest',
                      indicators: 'backtest', report: 'reports', stock: 'home',
                      tasks: 'settings', value: 'value', masters: 'masters' };

  const AppLayout = {
    template: `
      <a-layout class="layout">
        <a-layout-sider class="sider" :width="208" theme="dark" v-model:collapsed="collapsed">
          <div class="logo"><span class="mark">Z</span><span v-if="!collapsed">Zstock</span></div>
          <a-menu theme="dark" mode="inline" :selectedKeys="selectedKeys" @click="onMenu">
            <a-menu-item v-for="m in menu" :key="m.key">{{ m.label }}</a-menu-item>
          </a-menu>
        </a-layout-sider>
        <a-layout class="main">
          <a-layout-header class="header">
            <a-breadcrumb>
              <a-breadcrumb-item>Zstock</a-breadcrumb-item>
              <a-breadcrumb-item>{{ pageTitle }}</a-breadcrumb-item>
            </a-breadcrumb>
            <a-dropdown>
              <span class="user_entry" title="账号设置">
                <a-avatar :size="30" style="background:#1677ff;cursor:pointer;flex:none">{{ userInitial }}</a-avatar>
                <span class="user_caret">▾</span>
              </span>
              <template #overlay>
                <a-menu @click="onUserMenu">
                  <a-menu-item key="password">修改密码</a-menu-item>
                  <a-menu-item key="logout">退出登录</a-menu-item>
                </a-menu>
              </template>
            </a-dropdown>
          </a-layout-header>
          <a-layout-content class="content">
            <component :is="page" :params="pageParams"></component>
          </a-layout-content>
        </a-layout>

        <!-- 改密：口令落库后改密码不必再改 .env + 重启容器 -->
        <a-modal v-model:open="pwdOpen" title="修改登录密码" ok-text="提交" cancel-text="取消"
                 :confirm-loading="pwdLoading" @ok="doChangePwd" @cancel="resetPwdForm">
          <a-alert v-if="pwdError" type="error" :message="pwdError" show-icon style="margin-bottom:12px" />
          <a-alert v-if="pwdForced" type="warning" show-icon style="margin-bottom:12px"
                   message="当前仍是首次部署时由环境变量播种的口令，请改成一个只有你知道的密码" />
          <a-form layout="vertical">
            <a-form-item label="原密码">
              <a-input-password v-model:value="pwdForm.old" placeholder="请输入原密码" />
            </a-form-item>
            <a-form-item label="新密码">
              <a-input-password v-model:value="pwdForm.new1" placeholder="至少 8 位，别用常见弱口令" />
            </a-form-item>
            <a-form-item label="确认新密码">
              <a-input-password v-model:value="pwdForm.new2" placeholder="再输入一次" @pressEnter="doChangePwd" />
            </a-form-item>
          </a-form>
        </a-modal>
      </a-layout>`,
    props: ['page', 'pageParams', 'routeName'],
    setup(props) {
      const collapsed = ref(false);
      const user = ref(sessionStorage.getItem('user') || 'admin');
      // 头像文字：用户名首字符大写（比整段用户名醒目，深浅底色都可辨识）
      const userInitial = computed(() => (user.value || 'A').charAt(0).toUpperCase());
      const menu = menuItems;
      // 用响应式 prop routeName，而非 window.location.hash（非响应式，路由变了不重算）
      const selectedKeys = computed(() => {
        const name = menuAlias[props.routeName] || props.routeName || 'home';
        return [menuItems.find(m => m.key === '#/' + name)?.key || '#/home'];
      });
      const pageTitle = computed(() => {
        const item = menuItems.find(m => selectedKeys.value[0] === m.key);
        return item ? item.label : '详情';
      });
      const onMenu = ({ key }) => { window.location.hash = key; };

      // ---- 改密 ----
      const pwdOpen = ref(false);
      const pwdLoading = ref(false);
      const pwdError = ref('');
      // 首启播种的口令：登录后强制弹一次改密（不然它会一直是个环境变量里的弱口令）
      const pwdForced = ref(sessionStorage.getItem('mustchg') === '1');
      const pwdForm = reactive({ old: '', new1: '', new2: '' });
      const resetPwdForm = () => {
        pwdForm.old = ''; pwdForm.new1 = ''; pwdForm.new2 = ''; pwdError.value = '';
      };
      const doChangePwd = async () => {
        pwdError.value = '';
        if (!pwdForm.old) { pwdError.value = '请输入原密码'; return; }
        if (!pwdForm.new1 || pwdForm.new1.length < 8) { pwdError.value = '新密码至少 8 位'; return; }
        if (pwdForm.new1 !== pwdForm.new2) { pwdError.value = '两次输入的新密码不一致'; return; }
        pwdLoading.value = true;
        try {
          await api.post(apiUrl('account/password'),
            { old_password: pwdForm.old, new_password: pwdForm.new1 });
          pwdForced.value = false;
          sessionStorage.removeItem('mustchg');
          pwdOpen.value = false;
          resetPwdForm();
          window.alert('密码已更新，下次请用新密码登录');
        } catch (e) { pwdError.value = e.message; }
        finally { pwdLoading.value = false; }
      };

      onMounted(() => { if (pwdForced.value) pwdOpen.value = true; });

      const onUserMenu = async ({ key }) => {
        if (key === 'logout') {
          await api.post(apiUrl('logout')); sessionStorage.clear();
          window.location.hash = '#/login';
        } else if (key === 'password') {
          resetPwdForm();
          pwdOpen.value = true;
        }
      };
      return { collapsed, user, userInitial, menu, selectedKeys, pageTitle, onMenu, onUserMenu,
               pwdOpen, pwdLoading, pwdError, pwdForm, pwdForced, doChangePwd, resetPwdForm };
    },
  };

export { AppLayout };
