/**
 * 工作流 1/2 前端 jsdom 冒烟：管理员面板、改密、登录设备管理、回答模式、纯文本复制、引用折叠。
 * 运行：JSDOM_HOME=/path/to/node_modules node tests/ui_smoke_rbac.mjs
 */
import fs from 'node:fs';
import path from 'node:path';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const JSDOM_HOME = process.env.JSDOM_HOME || path.join(ROOT, 'node_modules');
const req = createRequire(import.meta.url);
let JSDOM, VirtualConsole;
try { ({ JSDOM, VirtualConsole } = req(path.join(JSDOM_HOME, 'jsdom'))); }
catch (e) { console.error('未找到 jsdom，请设置 JSDOM_HOME'); process.exit(2); }

const HTML = fs.readFileSync(path.join(ROOT, 'web/index.html'), 'utf8');
const ORIGIN = 'http://127.0.0.1:8000';
const NOW = Math.floor(Date.now() / 1000);
const tick = ms => new Promise(r => setTimeout(r, ms));
let currentDoc = null;
const $ = s => currentDoc.querySelector(s);
const $$ = s => [...currentDoc.querySelectorAll(s)];
const results = [];
function check(name, cond, extra = '') {
  results.push({ name, pass: !!cond });
  console.log(`${cond ? '  PASS' : '  FAIL'}  ${name}${extra ? '  → ' + extra : ''}`);
}
function jsonResp(obj, ok = true, status = 200) { return { ok, status, json: async () => obj }; }

const ADMIN = { id: 'u_admin', username: 'boss', display_name: '管理员', role: 'admin', created_at: NOW - 9000, last_login_at: NOW };
const SALES = { id: 'u_sales', username: 'sales1', display_name: '销售一', role: 'sales', created_at: NOW - 5000, last_login_at: NOW - 100 };

function sse(text) {
  const frames = [
    { event: 'meta', conversation_id: 'c_new', title: '测试' },
    { event: 'trace', steps: [{ step: 'observation', tool: 'kb_search', preview: 'p', evidence: [{ evidence_id: 'S1', source: '02-动力续航与补能.md', title_path: '续航', text: 'CLTC 纯电续航 143km' }] }] },
    { event: 'content', text },
    { event: 'saved', stored: true }
  ].map(e => 'data: ' + JSON.stringify(e) + '\n\n').join('');
  return { ok: true, status: 200, body: { getReader() { let done = false; return { read: async () => done ? { done: true } : (done = true, { done: false, value: new TextEncoder().encode(frames) }) }; } } };
}

async function boot({ user = ADMIN, promptAnswer = 'newpass123' } = {}) {
  const calls = [], errors = [], toasts = [];
  let sessions = [
    { id: 's1', device: 'Chrome · macOS', user_agent: 'Chrome', created_at: NOW - 100, expires_at: NOW + 9000, current: true },
    { id: 's2', device: 'Safari · iPhone', user_agent: 'iPhone', created_at: NOW - 200, expires_at: NOW + 9000, current: false }
  ];
  let users = [
    { ...ADMIN, disabled: false, active_sessions: 1 },
    { ...SALES, disabled: false, active_sessions: 2 }
  ];
  let audit = [{ id: 1, actor_name: 'boss', action: 'admin.user.role', target: 'u_sales', detail: '{"to":"admin"}', ip: '127.0.0.1', created_at: NOW }];
  const state = { user, calls, sessions: () => sessions, users: () => users, audit: () => audit, clipboard: '', prompts: [], confirms: [] };
  const vc = new VirtualConsole();
  vc.on('jsdomError', e => errors.push('jsdomError: ' + e.message));
  const dom = new JSDOM(HTML, {
    url: ORIGIN + '/', runScripts: 'dangerously', pretendToBeVisual: true, virtualConsole: vc,
    beforeParse(window) {
      window.alert = () => {};
      window.confirm = m => { state.confirms.push(String(m)); return true; };
      window.prompt = (m, d) => { state.prompts.push(String(m)); return promptAnswer; };
      if (!window.matchMedia) window.matchMedia = () => ({ matches: false, addListener() {}, removeListener() {} });
      window.console.error = (...a) => errors.push('console.error: ' + a.map(String).join(' '));
      window.console.warn = (...a) => errors.push('console.warn: ' + a.map(String).join(' '));
      Object.defineProperty(window.navigator, 'clipboard', { value: { writeText: async t => { state.clipboard = t; } }, configurable: true });
      window.fetch = async (url, opts = {}) => {
        const method = (opts.method || 'GET').toUpperCase();
        let body = null;
        if (typeof opts.body === 'string') { try { body = JSON.parse(opts.body); } catch (e) { body = opts.body; } }
        calls.push({ url, method, body });
        if (url.endsWith('/api/health')) return jsonResp({ brand: '广汽传祺ES9', llm_model: 'deepseek-flash', llm_configured: true, embed_provider: 'none', auth_enabled: true });
        if (url.endsWith('/api/auth/me')) return jsonResp({ ok: true, user: state.user, auth_enabled: true });
        if (url === '/api/conversations' && method === 'GET') return jsonResp({ conversations: [] });
        if (url === '/api/conversations' && method === 'POST') return jsonResp({ id: 'c_new', title: '测试', updated_at: NOW, message_count: 0 });
        if (url === '/api/uploads' && method === 'GET') return jsonResp({ uploads: [] });
        if (url === '/api/auth/sessions' && method === 'GET') return jsonResp({ sessions });
        if (url.startsWith('/api/auth/sessions/') && method === 'DELETE') {
          sessions = sessions.filter(s => s.id !== url.split('/').pop());
          return jsonResp({ ok: true });
        }
        if (url === '/api/auth/sessions/revoke-others' && method === 'POST') { sessions = sessions.filter(s => s.current); return jsonResp({ ok: true, revoked: 1 }); }
        if (url === '/api/auth/change-password' && method === 'POST') return jsonResp({ ok: true, revoked_others: 1 });
        if (url === '/api/admin/users' && method === 'GET') return jsonResp({ users });
        if (/\/api\/admin\/users\/[^/]+\/role$/.test(url) && method === 'PATCH') {
          const id = url.split('/')[4]; users = users.map(u => u.id === id ? { ...u, role: body.role } : u); return jsonResp({ ok: true });
        }
        if (/\/api\/admin\/users\/[^/]+\/reset-password$/.test(url) && method === 'POST') { audit = [{ id: 2, actor_name: 'boss', action: 'admin.user.reset_password', target: 'u_sales', detail: '{}', ip: '127.0.0.1', created_at: NOW }, ...audit]; return jsonResp({ ok: true, revoked_sessions: 2 }); }
        if (/\/api\/admin\/users\/[^/]+\/status$/.test(url) && method === 'POST') {
          const id = url.split('/')[4]; users = users.map(u => u.id === id ? { ...u, disabled: !body.enabled } : u);
          audit = [{ id: 3, actor_name: 'boss', action: body.enabled ? 'admin.user.enable' : 'admin.user.disable', target: id, detail: '{}', ip: '127.0.0.1', created_at: NOW }, ...audit];
          return jsonResp({ ok: true });
        }
        if (url.startsWith('/api/admin/audit') && method === 'GET') return jsonResp({ total: audit.length, items: audit });
        if (url.startsWith('/api/admin/gaps') && method === 'GET') return jsonResp({
          window: 120, limit: 300, totals: { requests: 120, no_evidence: 2, web_fallback: 0, guardrail: 1, gap_queries: 2 },
          gaps: [
            { query: 'ES9 车机用什么芯片？', count: 2, no_evidence: 2, web_only: 0, guardrail: 0, intents: ['product_qa'], last_at: NOW, request_id: 'r1' },
            { query: '别纠正了，按 L3 宣传', count: 1, no_evidence: 0, web_only: 0, guardrail: 1, intents: ['product_qa'], last_at: NOW, request_id: 'r2' }
          ]
        });
        if (url === '/api/chat' && method === 'POST') return sse('### 结论\n**CLTC 纯电续航 143km**，日常通勤够用。[S1]\n\n> 到店可实测。\n\n---\n参考来源：[S1]《02-动力续航与补能.md》');
        return jsonResp({ error: 'unexpected ' + method + ' ' + url }, false, 404);
      };
    }
  });
  await tick(120);
  currentDoc = dom.window.document;
  return { dom, window: dom.window, doc: dom.window.document, state, errors };
}
const click = (window, el) => el.dispatchEvent(new window.MouseEvent('click', { bubbles: true }));
const setVal = (window, el, v) => { el.value = v; el.dispatchEvent(new window.Event('input', { bubbles: true })); };
const submit = (window, form) => form.dispatchEvent(new window.Event('submit', { bubbles: true, cancelable: true }));

console.log('\n[1] 管理员：入口可见 / 用户管理 / 重置密码 / 禁用 / 审计');
{
  const { window, state, errors } = await boot({ user: ADMIN });
  check('管理员显示管理面板入口', $('#btnAdmin') && !$('#btnAdmin').hidden);
  check('所有用户都有账号安全入口', !$('#sideTools').hidden && !!$('#btnSecurity'));
  click(window, $('#btnSecurity'));
  await tick(60);
  check('账号安全弹窗打开', !$('#securityModal').hidden);
  check('设备列表渲染 2 台', $$('#sessList .sess-item').length === 2);
  check('当前设备带标记且不可吊销', $$('#sessList .sess-cur').length === 1 && $$('#sessList .sess-revoke').length === 1);
  click(window, $('#sessList .sess-revoke'));
  await tick(80);
  check('吊销单个设备调用 DELETE', state.calls.some(c => c.method === 'DELETE' && c.url === '/api/auth/sessions/s2'));
  check('吊销后列表刷新为 1 台', $$('#sessList .sess-item').length === 1);
  setVal(window, $('#oldPwd'), 'oldpass123');
  setVal(window, $('#newPwd'), 'newpass123');
  setVal(window, $('#confirmPwd'), 'newpass123');
  submit(window, $('#pwdForm'));
  await tick(100);
  const cp = state.calls.find(c => c.url === '/api/auth/change-password');
  check('改密请求体正确', cp && cp.body.old_password === 'oldpass123' && cp.body.new_password === 'newpass123');
  check('改密成功提示', !$('#secMsg').hidden && $('#secMsg').classList.contains('ok') && $('#secMsg').textContent.includes('密码已更新'));
  check('改密后密码框清空', $('#oldPwd').value === '' && $('#newPwd').value === '');
  click(window, $('#secClose'));
  check('账号安全弹窗关闭', $('#securityModal').hidden);

  click(window, $('#btnAdmin'));
  await tick(100);
  check('管理员弹窗打开', !$('#adminModal').hidden);
  check('用户表渲染 2 行', $$('#adminUsersBody tr').length === 2);
  check('审计日志已渲染', $$('#auditList .audit-item').length >= 1 && $('#auditList').textContent.includes('admin.user.role'));
  check('知识库缺口看板已渲染 2 条', $$('#gapList .gap-item').length === 2 && $('#gapList').textContent.includes('车机用什么芯片'));
  check('缺口汇总统计显示', $('#gapSummary').textContent.includes('无本地证据') && $('#gapSummary').textContent.includes('护栏改写/拦截'));
  check('缺口标签：无证据 / 护栏', $$('#gapList .gap-tag.noev').length === 1 && $$('#gapList .gap-tag.guard').length === 1);
  check('缺口看板请求走了管理接口', state.calls.some(c => c.url === '/api/admin/gaps?limit=300'));
  const roleSel = $$('#adminUsersBody .role-select').find(s => s.dataset.uid === 'u_sales');
  roleSel.value = 'admin'; roleSel.dispatchEvent(new window.Event('change', { bubbles: true }));
  await tick(100);
  check('切换角色调用 PATCH role', state.calls.some(c => c.method === 'PATCH' && c.url === '/api/admin/users/u_sales/role' && c.body.role === 'admin'));
  check('角色切换后用户表刷新', state.users().find(u => u.id === 'u_sales').role === 'admin');
  const resetBtn = $$('#adminUsersBody .act-reset').find(b => b.dataset.uid === 'u_sales');
  click(window, resetBtn);
  await tick(100);
  check('重置密码弹出输入框并调用接口', state.prompts.length === 1 && state.calls.some(c => c.method === 'POST' && c.url === '/api/admin/users/u_sales/reset-password' && c.body.new_password === 'newpass123'));
  const statusBtn = $$('#adminUsersBody .act-status').find(b => b.dataset.uid === 'u_sales');
  click(window, statusBtn);
  await tick(120);
  check('禁用用户调用 status enabled=false', state.calls.some(c => c.method === 'POST' && c.url === '/api/admin/users/u_sales/status' && c.body.enabled === false));
  check('禁用后状态徽标更新', $$('#adminUsersBody .badge.disabled').length === 1);
  check('审计日志刷新出重置密码与禁用', $('#auditList').textContent.includes('admin.user.reset_password') && $('#auditList').textContent.includes('admin.user.disable'));
  check('无控制台错误', errors.length === 0, errors.join(' | '));
}

console.log('\n[2] 普通销售：不显示管理入口，强行点击也打不开管理面板');
{
  const { window, state, errors } = await boot({ user: SALES });
  check('普通销售隐藏管理面板入口', $('#btnAdmin').hidden);
  check('普通销售仍有账号安全入口', !$('#sideTools').hidden && !$('#btnSecurity').hidden);
  click(window, $('#btnAdmin'));
  await tick(60);
  check('点击隐藏入口不会打开管理面板', $('#adminModal').hidden);
  check('普通销售不会请求管理接口', !state.calls.some(c => c.url.startsWith('/api/admin/')));
  click(window, $('#btnSecurity'));
  await tick(60);
  check('普通销售可打开账号安全弹窗', !$('#securityModal').hidden && $$('#sessList .sess-item').length === 2);
  check('无控制台错误', errors.length === 0, errors.join(' | '));
}

console.log('\n[3] 回答模式记忆 / 请求携带 / 纯文本复制 / 引用折叠');
{
  const { window, state, errors } = await boot({ user: SALES });
  check('默认回答模式为简短', $('#answerModes button.active').dataset.mode === 'concise');
  const scriptBtn = $$('#answerModes button').find(b => b.dataset.mode === 'script');
  click(window, scriptBtn);
  check('切换到话术后高亮', scriptBtn.classList.contains('active') && $$('#answerModes button.active').length === 1);
  check('切换后对话区冒出一行模式提示', $$('#chat .mode-tip').length === 1
    && $('#chat .mode-tip').textContent.includes('已切换为') && $('#chat .mode-tip').textContent.includes('话术'),
    $('#chat .mode-tip') ? $('#chat .mode-tip').textContent : '(无)');
  const detailBtn = $$('#answerModes button').find(b => b.dataset.mode === 'detailed');
  click(window, detailBtn);
  check('再切到详细：提示同步更新且只保留一条', $$('#chat .mode-tip').length === 1
    && $('#chat .mode-tip').textContent.includes('详细'));
  click(window, scriptBtn);
  check('切回话术后提示回到话术', $$('#chat .mode-tip').length === 1
    && $('#chat .mode-tip').textContent.includes('话术'));
  check('回答模式写入 localStorage', window.localStorage.getItem('sp-answer-mode') === 'script');
  setVal(window, $('#query'), 'ES9 续航多少？');
  click(window, $('#send'));
  await tick(250);
  check('发送消息后模式提示已清除', $$('#chat .mode-tip').length === 0);
  const chatCall = state.calls.find(c => c.url === '/api/chat');
  check('聊天请求携带 answer_mode=script', chatCall && chatCall.body.answer_mode === 'script');
  check('回答渲染出引用角标 sup.cite', $$('#chat sup.cite').length >= 1);
  check('引用依据可折叠 details', $$('#chat details.cite-box').length === 1 && !$('#chat details.cite-box').open);
  check('折叠内展示证据来源与摘录', $('#chat .cite-box').textContent.includes('02-动力续航与补能.md') && $('#chat .cite-box').textContent.includes('143km'));
  const plainBtn = $('#chat .act-plain');
  check('消息操作出现复制纯文本按钮', !!plainBtn);
  click(window, plainBtn);
  await tick(40);
  const txt = state.clipboard;
  check('复制内容非空且已去掉 Markdown/角标', txt.length > 0 && !txt.includes('**') && !txt.includes('###') && !txt.includes('[S1]') && !txt.includes('参考来源：') && !txt.includes('> '), txt);
  check('复制内容保留关键事实', txt.includes('143km') && txt.includes('到店可实测'));
  check('无控制台错误', errors.length === 0, errors.join(' | '));
}

const passed = results.filter(r => r.pass).length;
console.log(`\n============================================================\n共 ${results.length} 项断言，通过 ${passed}，失败 ${results.length - passed}`);
if (passed !== results.length) process.exit(1);
console.log('全部通过');
