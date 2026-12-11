/* 登录页 */
/* 由 build/src/main.js 拆分而来（P2-1），外层缩进保留原样 */
import * as Vue from 'vue';
import { api, apiUrl } from '../core/api.js';
import { ref } from 'vue';

  // ---------- 登录页 ----------
  const LoginPage = {
    template: `
      <div class="login-wrap">
        <div class="login-card">
          <div class="login-title">Zstock 预测分析平台</div>
          <div class="login-sub">热点股票池 · 三层分析 · 回测对账</div>
          <a-alert v-if="error" type="error" :message="error" show-icon style="margin-bottom:16px" />
          <a-form layout="vertical" @submit.prevent="doLogin">
            <a-form-item label="账号">
              <a-input v-model:value="username" placeholder="请输入账号" size="large" autofocus />
            </a-form-item>
            <a-form-item label="密码">
              <a-input-password v-model:value="password" placeholder="请输入密码" size="large" @pressEnter="doLogin" />
            </a-form-item>
            <a-button type="primary" block size="large" :loading="loading" html-type="submit">登 录</a-button>
          </a-form>
          <div class="login-foot">仅供内部参考，不构成投资建议 · 市场有风险</div>
        </div>
      </div>`,
    setup() {
      const username = ref(''); const password = ref('');
      const loading = ref(false); const error = ref('');
      const doLogin = async () => {
        loading.value = true; error.value = '';
        try {
          const r = await api.post(apiUrl('login'), { username: username.value, password: password.value });
          sessionStorage.setItem('csrf', r.csrf_token);
          // 首启播种的口令（must_change_password）→ 进站后强制弹改密
          if (r.must_change_password) sessionStorage.setItem('mustchg', '1');
          window.location.hash = '#/dashboard';
        } catch (e) { error.value = e.message; }
        finally { loading.value = false; }
      };
      return { username, password, loading, error, doLogin };
    },
  };

export { LoginPage };
