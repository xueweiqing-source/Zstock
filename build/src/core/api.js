/* API 基础地址与客户端（sessionStorage 里的 CSRF 随请求走） */
/* 由 build/src/main.js 拆分而来（P2-1），外层缩进保留原样 */

const API_BASE = new URL('./api/', document.baseURI).href;
const apiUrl = (p) => API_BASE + p.replace(/^\//, '');

// ---------- API 客户端 ----------
  const api = {
    async req(url, opts = {}) {
      const csrf = sessionStorage.getItem('csrf') || '';
      const res = await fetch(url, {
        credentials: 'same-origin',
        headers: {
          'Content-Type': 'application/json',
          'X-CSRF-Token': csrf,
          ...(opts.headers || {}),
        },
        ...opts,
      });
      if (res.status === 401) {
        // 解析服务端具体错误（如"账号或密码错误"），而非一律显示"未登录"
        let msg = '请先登录';
        try { msg = (await res.json()).message || msg; } catch (e) {}
        // 登录接口自身的 401 不跳转（已在登录页），其余 401 跳回登录
        if (!url.includes('/login')) {
          window.location.hash = '#/login';
        }
        throw new Error(msg);
      }
      if (!res.ok) {
        let msg = '请求失败';
        try { msg = (await res.json()).message || msg; } catch (e) {}
        throw new Error(msg);
      }
      return res.json();
    },
    get(url) { return this.req(url); },
    post(url, body) { return this.req(url, { method: 'POST', body: JSON.stringify(body || {}) }); },
    patch(url, body) { return this.req(url, { method: 'PATCH', body: JSON.stringify(body || {}) }); },
    del(url) { return this.req(url, { method: 'DELETE' }); },
  };

export { API_BASE, apiUrl, api };
