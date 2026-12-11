/* 根组件：按 hash 路由切换 登录页 / 布局内页面。
 * 页面解析与映射见 router.js；这里只负责"渲染哪个壳"。 */
import * as Vue from 'vue';
import { computed, onMounted, ref } from 'vue';
import zhCN from 'ant-design-vue/es/locale/zh_CN';
import { api, apiUrl } from './core/api.js';
import { pageMap, parseRoute, Home } from './router.js';
import { LoginPage } from './layout/login-page.js';
import { AppLayout } from './layout/app-layout.js';

const App = {
  components: { LoginPage, AppLayout, Home },
  template: `
      <a-config-provider :locale="zhCN">
        <component v-if="isLogin" :is="'LoginPage'"></component>
        <AppLayout v-else :page="currentPage" :pageParams="pageParams" :routeName="routeName" />
      </a-config-provider>
    `,
  setup() {
    const r = ref(parseRoute());
    window.addEventListener('hashchange', () => {
      r.value = parseRoute();
      window.scrollTo(0, 0);
    });
    const isLogin = computed(() => r.value.name === 'login');
    const currentPage = computed(() => pageMap[r.value.name] || Home);
    const pageParams = computed(() => r.value.params);
    const routeName = computed(() => r.value.name);
    onMounted(async () => {
      if (r.value.name !== 'login') {
        try {
          const m = await api.get(apiUrl('me'));
          sessionStorage.setItem('user', m.username);
          sessionStorage.setItem('csrf', m.csrf_token);
        } catch (e) { /* 已跳转登录 */ }
      }
    });
    // antd 默认 en_US：Modal/Popconfirm 会显示 OK/Cancel、空表显示 No data。
    // 全站中文界面必须显式注入 zh_CN（否则确认按钮是英文，用户不知道点哪个）。
    return { isLogin, currentPage, pageParams, routeName, zhCN };
  },
};

export { App };
