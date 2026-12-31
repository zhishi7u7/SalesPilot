/**
 * SalesPilot 登录 / 注册前端冒烟测试（jsdom）
 *
 * 覆盖：未登录显示登录页且不拉业务接口 / 登录注册 Tab 切换 / 前端校验 /
 *       注册成功自动进入工作区 / 退出登录 / 登录失败提示 / 登录成功 /
 *       会话过期（业务接口 401）自动回到登录页。
 *
 * 运行（项目本身零 npm 依赖，jsdom 需单独安装）：
 *   npm install --no-save jsdom && node tests/ui_smoke_auth.mjs
 *   # 或指定已有的 node_modules：
 *   JSDOM_HOME=/path/to/node_modules node tests/ui_smoke_auth.mjs
 */
import fs from 'node:fs';
import path from 'node:path';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const JSDOM_HOME = process.env.JSDOM_HOME || path.join(ROOT, 'node_modules');
const req = createRequire(import.meta.url);
let JSDOM, VirtualConsole;
try {
  ({ JSDOM, VirtualConsole } = req(path.join(JSDOM_HOME, 'jsdom')));
} catch (e) {
  console.error('未找到 jsdom。先安装：');
  console.error(`  cd ${path.dirname(JSDOM_HOME)} && npm install jsdom`);
  process.exit(2);
}

const HTML = fs.readFileSync(path.join(ROOT, 'web/index.html'), 'utf8');
const ORIGIN = 'http://127.0.0.1:8000';
const NOW = Math.floor(Date.now() / 1000);
const tick = ms => new Promise(r => setTimeout(r, ms));
let currentDoc = null;
const $ = s => currentDoc.querySelector(s);
const $$ = (doc, s) => [...doc.querySelectorAll(s)];

const USER = { id: 'u_newuser', username: 'newuser', display_name: '销售小王', created_at: NOW };

function jsonResp(obj, ok = true, status = 200) {
  return { ok, status, json: async () => obj, text: async () => JSON.stringify(obj) };
}

async function boot({ session = null } = {}) {
  const alerts = [], errors = [], calls = [];
  const state = { session, expire: false };

  const vc = new VirtualConsole();
  vc.on('jsdomError', e => errors.push('jsdomError: ' + e.message));

  const dom = new JSDOM(HTML, {
    url: ORIGIN + '/',
    runScripts: 'dangerously',
    pretendToBeVisual: true,
    virtualConsole: vc,
    beforeParse(window) {
      window.alert = m => alerts.push(String(m));
      window.confirm = () => true;
      if (!window.matchMedia) window.matchMedia = () => ({ matches: false, addListener() {}, removeListener() {} });
      window.console.error = (...a) => errors.push('console.error: ' + a.map(String).join(' '));
      window.console.warn = (...a) => errors.push('console.warn: ' + a.map(String).join(' '));

      window.fetch = async (url, opts = {}) => {
        const method = (opts.method || 'GET').toUpperCase();
        let body = null;
        if (typeof opts.body === 'string') { try { body = JSON.parse(opts.body); } catch (e) { body = opts.body; } }
        calls.push({ url, method, body });

        if (url.endsWith('/api/health')) {
          return jsonResp({ brand: '广汽传祺ES9', llm_model: 'deepseek-flash', llm_configured: true,
                            web_search: false, embed_provider: 'none', auth_enabled: true });
        }
        if (url.endsWith('/api/auth/me')) {
          return jsonResp({ ok: true, user: state.session, auth_enabled: true });
        }
        if (url === '/api/auth/register' && method === 'POST') {
          if ((body.username || '').toLowerCase() === 'taken') {
            return jsonResp({ ok: false, error: '用户名已被注册，换一个试试', code: 'username_taken' }, false, 409);
          }
          const user = { ...USER, username: body.username, display_name: body.display_name || body.username };
          state.session = user;
          return jsonResp({ ok: true, user });
        }
        if (url === '/api/auth/login' && method === 'POST') {
          if ((body.username || '').toLowerCase() === 'newuser' && body.password === 'abc12345') {
            state.session = USER;
            return jsonResp({ ok: true, user: USER });
          }
          return jsonResp({ ok: false, error: '用户名或密码错误', code: 'bad_credentials' }, false, 401);
        }
        if (url === '/api/auth/logout' && method === 'POST') {
          state.session = null;
          return jsonResp({ ok: true });
        }
        if (state.expire) return jsonResp({ ok: false, error: '未登录或登录已过期', code: 'unauthorized' }, false, 401);
        if (url === '/api/conversations' && method === 'GET') return jsonResp({ conversations: [] });
        if (url === '/api/uploads' && method === 'GET') return jsonResp({ uploads: [] });
        return jsonResp({ error: 'unexpected ' + url }, false, 404);
      };
    }
  });

  await tick(90);
  currentDoc = dom.window.document;
  return { dom, window: dom.window, doc: dom.window.document, alerts, errors, calls, state };
}

const results = [];
function check(name, cond, extra = '') {
  results.push({ name, pass: !!cond, extra });
  console.log(`${cond ? '  PASS' : '  FAIL'}  ${name}${extra ? '  → ' + extra : ''}`);
}
const setVal = (window, el, v) => { el.value = v; el.dispatchEvent(new window.Event('input', { bubbles: true })); };
const submit = (window, form) => form.dispatchEvent(new window.Event('submit', { bubbles: true, cancelable: true }));
const click = (window, el) => el.dispatchEvent(new window.MouseEvent('click', { bubbles: true }));

/* ================= 用例 1：未登录 ================= */
console.log('\n[1] 未登录时显示登录页，不拉业务接口');
{
  const { doc, errors, calls } = await boot();
  check('登录页可见', !$('#authView').hidden);
  check('工作区隐藏', $('#app').hidden);
  check('启动遮罩已收起', $('#bootView').hidden);
  check('默认是登录模式', $('#authTitle').textContent === '欢迎回来');
  check('登录 Tab 高亮', $('#tabLogin').classList.contains('active'));
  check('注册字段隐藏', $('#fieldDisplay').hidden && $('#fieldConfirm').hidden);
  check('没有请求会话列表', !calls.some(c => c.url === '/api/conversations'));
  check('没有请求资料列表', !calls.some(c => c.url === '/api/uploads'));
  check('无渲染错误', errors.length === 0, errors.join(' | '));
}

/* ================= 用例 2：Tab 切换与密码可见 ================= */
console.log('\n[2] 切到注册、密码显示切换');
{
  const { window, doc } = await boot();
  click(window, $('#tabRegister'));
  await tick(10);
  check('注册 Tab 高亮', $('#tabRegister').classList.contains('active'));
  check('显示名称字段出现', !$('#fieldDisplay').hidden);
  check('确认密码字段出现', !$('#fieldConfirm').hidden);
  check('标题切换为创建账号', $('#authTitle').textContent === '创建你的账号');
  check('按钮文案为注册并登录', $('#authSubmit').textContent === '注册并登录');

  click(window, $('#authEye'));
  check('密码框切为明文', $('#authPassword').type === 'text' && $('#authConfirm').type === 'text');
  check('按钮文案变为隐藏', $('#authEye').textContent === '隐藏');
  click(window, $('#authEye'));
  check('再点恢复密文', $('#authPassword').type === 'password' && $('#authEye').textContent === '显示');

  click(window, $('#authSwitchBtn'));
  await tick(10);
  check('底部切换回登录模式', $('#authTitle').textContent === '欢迎回来');
  check('登录按钮文案复位', $('#authSubmit').textContent === '登录');
}

/* ================= 用例 3：前端校验 ================= */
console.log('\n[3] 注册前端校验');
{
  const { window, doc, calls } = await boot();
  click(window, $('#tabRegister'));
  await tick(10);
  setVal(window, $('#authUsername'), 'newuser');
  setVal(window, $('#authPassword'), '12345');
  submit(window, $('#authForm'));
  await tick(20);
  check('密码过短被拦截', !$('#authMsg').hidden && $('#authMsg').textContent.includes('至少需要 6 位'));
  check('未发出注册请求', !calls.some(c => c.url === '/api/auth/register'));

  setVal(window, $('#authPassword'), '123456');
  setVal(window, $('#authConfirm'), '654321');
  submit(window, $('#authForm'));
  await tick(20);
  check('两次密码不一致被拦截', $('#authMsg').textContent.includes('不一致'));
  check('仍未发出注册请求', !calls.some(c => c.url === '/api/auth/register'));
}

/* ================= 用例 4：注册成功自动登录 ================= */
console.log('\n[4] 注册成功 → 自动进入工作区');
{
  const { window, doc, calls, errors, state } = await boot();
  click(window, $('#tabRegister'));
  await tick(10);
  setVal(window, $('#authDisplay'), '销售小王');
  setVal(window, $('#authUsername'), 'newuser');
  setVal(window, $('#authPassword'), '123456');
  setVal(window, $('#authConfirm'), '123456');
  submit(window, $('#authForm'));
  await tick(160);

  const reg = calls.find(c => c.url === '/api/auth/register');
  check('发出了注册请求', !!reg);
  check('注册体带用户名/密码/昵称（纯数字密码可提交）', reg && reg.body.username === 'newuser' && reg.body.password === '123456' && reg.body.display_name === '销售小王');
  check('工作区已显示', !$('#app').hidden);
  check('登录页已隐藏', $('#authView').hidden);
  check('用户卡片显示昵称', $('#suName').textContent === '销售小王', $('#suName').textContent);
  check('用户卡片显示账号', $('#suId').textContent === '@newuser', $('#suId').textContent);
  check('用户卡片可见', !$('#userBox').hidden);
  check('进入后加载了会话列表', calls.some(c => c.url === '/api/conversations'));
  check('进入后加载了资料列表', calls.some(c => c.url === '/api/uploads'));
  check('欢迎页已渲染', $$(doc, '.welcome .card').length === 4);
  // jsdom 的 scrollHeight 恒为 0：autoGrow 不能把输入框写成 0px，否则占位文字会被裁切
  check('输入框高度未被写成 0px', $('#query').style.height !== '0px', `style.height=${$('#query').style.height}`);
  check('会话已建立', state.session && state.session.username === 'newuser');
  check('无渲染错误', errors.length === 0, errors.join(' | '));
}

/* ================= 用例 5：退出登录 ================= */
console.log('\n[5] 退出登录');
{
  const { window, doc, calls, state } = await boot({ session: USER });
  check('已登录时直接进入工作区', !$('#app').hidden && $('#authView').hidden);
  window.localStorage.setItem('sp-last-conv', 'old-conv-id');
  click(window, $('#btnLogout'));
  await tick(120);
  check('发出了退出请求', calls.some(c => c.url === '/api/auth/logout' && c.method === 'POST'));
  check('回到登录页', !$('#authView').hidden && $('#app').hidden);
  check('提示已退出登录', !$('#authMsg').hidden && $('#authMsg').textContent.includes('已退出登录'));
  check('服务端会话已清空', state.session === null);
  check('本地上次会话记录已清除', !window.localStorage.getItem('sp-last-conv'));
  check('用户名输入框已清空', $('#authUsername').value === '');
}

/* ================= 用例 6：登录失败与成功 ================= */
console.log('\n[6] 登录失败提示 → 登录成功');
{
  const { window, doc, calls, errors } = await boot();
  setVal(window, $('#authUsername'), 'newuser');
  setVal(window, $('#authPassword'), 'wrong123');
  submit(window, $('#authForm'));
  await tick(80);
  check('发出了登录请求', calls.some(c => c.url === '/api/auth/login'));
  check('停留在登录页', !$('#authView').hidden && $('#app').hidden);
  check('显示服务端错误', !$('#authMsg').hidden && $('#authMsg').textContent.includes('用户名或密码错误'));
  check('用户名保留便于重试', $('#authUsername').value === 'newuser');

  setVal(window, $('#authPassword'), 'abc12345');
  submit(window, $('#authForm'));
  await tick(160);
  check('登录成功后进入工作区', !$('#app').hidden && $('#authView').hidden);
  check('用户卡片显示正确', $('#suId').textContent === '@newuser');
  check('无渲染错误', errors.length === 0, errors.join(' | '));
}

/* ================= 用例 7：会话过期自动回登录页 ================= */
console.log('\n[7] 业务接口 401 → 自动回登录页');
{
  const { window, doc, state, errors, calls } = await boot({ session: USER });
  state.expire = true;
  setVal(window, $('#query'), 'ES9 的续航是多少？');
  click(window, $('#send'));
  await tick(180);
  check('回到登录页', !$('#authView').hidden && $('#app').hidden);
  check('提示登录已过期', !$('#authMsg').hidden && $('#authMsg').textContent.includes('登录已过期'));
  check('无渲染错误', errors.length === 0, errors.join(' | '));
}

/* ================= 用例 8：退出后重新登录 → 欢迎页仍在 ================= */
console.log('\n[8] 退出后重新登录 → 欢迎页仍在');
{
  const { window, doc, errors } = await boot({ session: USER });
  click(window, $('#btnLogout'));
  await tick(120);
  check('退出后 chat 已清空', $('#chat').children.length === 0);
  setVal(window, $('#authUsername'), 'newuser');
  setVal(window, $('#authPassword'), 'abc12345');
  submit(window, $('#authForm'));
  await tick(160);
  check('重新登录成功', !$('#app').hidden && $('#authView').hidden);
  check('欢迎页重新渲染（4 张快捷卡片）', $$(doc, '.welcome .card').length === 4);
  check('输入框高度未被写成 0px', $('#query').style.height !== '0px', `style.height=${$('#query').style.height}`);
  check('无渲染错误', errors.length === 0, errors.join(' | '));
}

/* ================= 汇总 ================= */
const failed = results.filter(r => !r.pass);
console.log('\n' + '='.repeat(60));
console.log(`共 ${results.length} 项断言，通过 ${results.length - failed.length}，失败 ${failed.length}`);
if (failed.length) {
  console.log('\n失败项：');
  failed.forEach(f => console.log(`  - ${f.name}${f.extra ? '  → ' + f.extra : ''}`));
  process.exit(1);
}
console.log('全部通过');
