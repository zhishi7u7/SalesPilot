/**
 * SalesPilot 前端冒烟测试（jsdom）
 *
 * 目的：接口测试全绿但页面炸过（renderHistoryBot 用了不存在的 s.bubble），
 * 这类 bug 只有真 DOM 才能暴露。这里把 web/index.html 完整跑起来，
 * stub 掉 fetch，覆盖「历史记录」全部交互路径。
 *
 * 运行（项目本身零 npm 依赖，jsdom 需单独安装）：
 *   npm install --no-save jsdom && node tests/ui_smoke.mjs
 *   # 或指定已有的 node_modules：
 *   JSDOM_HOME=/path/to/node_modules node tests/ui_smoke.mjs
 */
import fs from 'node:fs';
import path from 'node:path';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';

// jsdom 是测试期可选依赖（项目运行本身不需要 npm）。
// ESM 不认 NODE_PATH，所以用 createRequire 按目录解析。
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

const HTML_FILE = process.env.SP_HTML || path.join(ROOT, 'web/index.html');
const HTML = fs.readFileSync(HTML_FILE, 'utf8');
const ORIGIN = 'http://127.0.0.1:8000';

const NOW = Math.floor(Date.now() / 1000);
const CONV_A = { id: 'aaaa1111', title: 'ES9 的续航和电池安全…', created_at: NOW - 600, updated_at: NOW - 120, message_count: 2 };
const CONV_B = { id: 'bbbb2222', title: '顶配 Ultra 版比入门版多了哪些…', created_at: NOW - 900, updated_at: NOW - 300, message_count: 2 };

const ANSWER_MD = [
  '### 一、续航与电池安全',
  '- CLTC 纯电续航 **143km**，综合续航 **1215km**',
  '',
  '| 项目 | 参数 |',
  '| --- | --- |',
  '| 电池容量 | 25.57kWh |',
  '',
  '> 话术：这台车的续航标定比较实在。'
].join('\n');

function detailOf(conv) {
  return {
    conversation: conv,
    messages: [
      { id: 1, role: 'user', content: 'ES9 的续航和电池安全怎么样？', reasoning: '', trace: [], created_at: NOW - 120 },
      {
        id: 2, role: 'assistant', content: ANSWER_MD,
        reasoning: '用户问的是续航和安全，先查参数再查电池防护。',
        trace: [{
          round: 'plan',
          steps: [
            { step: 'action', tool: '本地文档搜索', query: 'ES9 续航' },
            { step: 'observation', tool: '本地文档搜索', query: 'ES9 续航', preview: '纯电续航 143km' }
          ]
        }],
        created_at: NOW - 118
      }
    ]
  };
}

const SSE_FRAMES = [
  { event: 'meta', conversation_id: 'cccc3333', title: '新提问测试' },
  { event: 'status', text: '开始任务规划...' },
  { event: 'status', text: '开始任务执行（2 个动作）...' },
  { event: 'trace', steps: [{ step: 'action', tool: '本地文档搜索', query: 'ES9 续航' }] },
  { event: 'reasoning', text: '先确认参数。' },
  { event: 'status', text: '生成最终回答...' },
  { event: 'content', text: '#'.repeat(0) + '### 一、结论\n- 续航 **143km**' },
  { event: 'content', text: '\n\n> 话术：这个数据可以放心讲。' },
  { event: 'saved', conversation_id: 'cccc3333', message_count: 2, stored: true, error: null }
];

function jsonResp(obj, ok = true, status = 200) {
  return { ok, status, json: async () => obj, text: async () => JSON.stringify(obj) };
}
function sseResp(frames) {
  const enc = new TextEncoder();
  const chunks = frames.map(f => enc.encode(`data: ${JSON.stringify(f)}\n\n`));
  let i = 0;
  return {
    ok: true, status: 200,
    body: { getReader: () => ({ read: async () => (i < chunks.length ? { done: false, value: chunks[i++] } : { done: true, value: undefined }) }) }
  };
}

/** 起一个页面实例；stub.fetch 决定接口行为，localStorageSeed 用于测试会话恢复 */
async function boot({ store = {}, localStorageSeed = {} } = {}) {
  const alerts = [], confirms = [], errors = [], calls = [];
  const vc = new VirtualConsole();
  vc.on('jsdomError', e => errors.push('jsdomError: ' + e.message));

  const dom = new JSDOM(HTML, {
    url: ORIGIN + '/',
    runScripts: 'dangerously',
    pretendToBeVisual: true,
    virtualConsole: vc,
    beforeParse(window) {
      window.alert = m => alerts.push(String(m));
      window.confirm = m => { confirms.push(String(m)); return true; };
      if (!window.matchMedia) window.matchMedia = () => ({ matches: false, addListener() {}, removeListener() {} });
      window.console.error = (...a) => errors.push('console.error: ' + a.map(String).join(' '));
      window.console.warn = (...a) => errors.push('console.warn: ' + a.map(String).join(' '));
      for (const k of Object.keys(localStorageSeed)) window.localStorage.setItem(k, localStorageSeed[k]);

      window.fetch = async (url, opts = {}) => {
        const method = (opts.method || 'GET').toUpperCase();
        calls.push({ url, method, body: opts.body ? JSON.parse(opts.body) : null });

        if (url.endsWith('/api/auth/me')) {
          return jsonResp({ ok: true, user: { id: 'u_test', username: 'tester', display_name: '测试用户', created_at: NOW }, auth_enabled: true });
        }
        if (url.endsWith('/api/health')) {
          return jsonResp({ brand: '广汽传祺ES9', llm_model: 'deepseek-flash', llm_configured: true, web_search: false, embed_provider: 'local' });
        }
        if (url === '/api/chat') return sseResp(SSE_FRAMES);
        const [pathOnly, queryStr] = String(url).split('?');
        if (pathOnly === '/api/conversations' && method === 'GET') {
          let list = store.deleted ? [CONV_B] : [CONV_A, CONV_B];
          const q = new URLSearchParams(queryStr || '').get('q') || '';
          if (q) list = list.filter(c => c.title.includes(q));
          return jsonResp({ conversations: list });
        }
        const profileMatch = pathOnly.match(/^\/api\/conversations\/([^/]+)\/profile$/);
        if (profileMatch) {
          if (method === 'DELETE') { store.profileCleared = profileMatch[1]; return jsonResp({ ok: true }); }
          return jsonResp({ slots: { '预算': '25 万', '意向版本': 'Max', '关注点': '续航、安全' }, history: [] });
        }
        if (pathOnly.startsWith('/api/conversations/')) {
          const id = pathOnly.split('/').pop();
          if (method === 'DELETE') { store.deleted = true; return jsonResp({ ok: true }); }
          if (method === 'PATCH') {
            const t = JSON.parse(opts.body).title;
            if (id === CONV_A.id) CONV_A.title = t;
            return jsonResp({ ok: true, conversation: { ...CONV_A, title: t } });
          }
          const conv = id === CONV_B.id ? CONV_B : CONV_A;
          return jsonResp(detailOf(conv));
        }
        return jsonResp({ error: 'unexpected ' + url }, false, 404);
      };
    }
  });

  await tick(60);
  return { dom, window: dom.window, doc: dom.window.document, alerts, confirms, errors, calls };
}
const tick = ms => new Promise(r => setTimeout(r, ms));
const $ = (doc, s) => doc.querySelector(s);
const $$ = (doc, s) => [...doc.querySelectorAll(s)];
function click(window, el) { el.dispatchEvent(new window.MouseEvent('click', { bubbles: true })); }

const results = [];
function check(name, cond, extra = '') {
  results.push({ name, pass: !!cond, extra });
  console.log(`${cond ? '  PASS' : '  FAIL'}  ${name}${extra ? '  → ' + extra : ''}`);
}

/* ================= 用例 1：初始加载 ================= */
console.log('\n[1] 初始加载与侧边栏渲染');
{
  const { doc, alerts, errors } = await boot();
  const items = $$(doc, '.conv-item');
  check('侧边栏渲染出 2 条历史记录', items.length === 2, `实际 ${items.length}`);
  check('每条都有次要行（消息数 + 时间）', $$(doc, '.conv-item .ci-sub').length === 2);
  check('次要行含"2 条消息"', ($(doc, '.ci-sub') || {}).textContent?.includes('2 条消息'));
  check('分组标签为"今天"', $$(doc, '.conv-list .side-label').some(e => e.textContent === '今天'));
  check('欢迎页已渲染（含 4 张建议卡片）', $$(doc, '.welcome .card').length === 4);
  // 左下角状态区必须是单行紧凑条，不能像以前那样折成 3 行占掉侧栏高度
  const foot = $(doc, '#sideFoot');
  check('状态区渲染为模型名 + 3 个状态标签',
    !!foot && foot.querySelectorAll('.sf-name').length === 1 && foot.querySelectorAll('.sf-flag').length === 3,
    foot ? foot.innerHTML.slice(0, 80) : '(无)');
  check('状态区不再使用折行 pill', $$(doc, '#sideFoot .pill').length === 0);
  check('状态标签带说明（title）',
    $$(doc, '#sideFoot .sf-flag').every(el => !!el.getAttribute('title')));
  // 见名知意：每个状态标签必须有文字，不能只剩一个看不懂的图标
  const flagTexts = $$(doc, '#sideFoot .sf-flag').map(el => el.textContent.trim());
  check('状态标签有文字（联网 / 检索通道 / 隔离）',
    flagTexts.join(' ').includes('联网') && flagTexts.join(' ').includes('隔离')
    && flagTexts.some(t => t.includes('BM25') || t.includes('向量')),
    flagTexts.join(' | '));
  // 资料库与历史记录要有明确分区（分隔线），两块不糊在一起
  const convHead = $(doc, '.conv-head');
  const convHeadRule = /\.conv-head\s*\{[^}]*border-top/.test(HTML);
  check('历史记录区独立成块且带分隔线',
    !!convHead && !!convHead.querySelector('.side-label') && !!convHead.querySelector('.conv-search') && convHeadRule);
  check('无 alert', alerts.length === 0, alerts.join(' | '));
  check('无渲染错误', errors.length === 0, errors.join(' | '));
}

/* ================= 用例 2：点击历史记录（本次报错路径）================= */
console.log('\n[2] 点击历史记录载入会话（原报错路径）');
{
  const { window, doc, alerts, errors } = await boot();
  click(window, $(doc, '.conv-item'));
  await tick(80);

  check('未弹出"载入失败"', alerts.length === 0, alerts.join(' | '));
  check('无渲染错误', errors.length === 0, errors.join(' | '));
  check('渲染出用户消息', $$(doc, '#chat .msg.user .bubble').length === 1);
  check('渲染出助手消息', $$(doc, '#chat .msg.bot').length === 1);
  check('回答渲染成 Markdown（含 h3）', $$(doc, '#chat .msg.bot .bubble h3').length === 1);
  check('回答渲染成 Markdown（含表格）', $$(doc, '#chat .msg.bot .bubble table').length === 1);
  check('回答渲染成 Markdown（含引用块）', $$(doc, '#chat .msg.bot .bubble blockquote').length === 1);
  check('思考过程块已还原', $$(doc, '#chat .msg.bot .reasoning').length === 1);
  check('检索轨迹块已还原', $$(doc, '#chat .msg.bot .trace').length === 1);
  check('轨迹里含 2 个步骤', $$(doc, '#chat .msg.bot .trace .step').length === 2);
  check('顶栏标题已更新', $(doc, '#convTitle').textContent === CONV_A.title, $(doc, '#convTitle').textContent);
  check('侧边栏当前项高亮', $$(doc, '.conv-item.active').length === 1);
  check('欢迎页已移除', $$(doc, '.welcome').length === 0);
}

/* ================= 用例 3：流式提问 ================= */
console.log('\n[3] 流式提问（send 路径）');
{
  const { window, doc, alerts, errors } = await boot();
  const q = $(doc, '#query');
  q.value = 'ES9 的续航是多少？';
  q.dispatchEvent(new window.Event('input', { bubbles: true }));
  click(window, $(doc, '#send'));
  await tick(160);

  check('未弹出错误', alerts.length === 0, alerts.join(' | '));
  check('无渲染错误', errors.length === 0, errors.join(' | '));
  check('用户提问已上屏', doc.querySelector('#chat .msg.user .bubble').textContent.includes('续航是多少'));
  check('回答已流式渲染', $$(doc, '#chat .msg.bot .bubble h3').length === 1);
  check('状态行已收起（不残留转圈）', $$(doc, '.status').length === 0);
  check('检索轨迹已渲染', $$(doc, '#chat .msg.bot .trace').length === 1);
  check('思考过程已渲染', $$(doc, '#chat .msg.bot .reasoning').length === 1);
  check('已出现复制按钮', $$(doc, '#chat .msg.bot .msg-actions .act').length === 1);
  check('meta 事件更新了顶栏标题', $(doc, '#convTitle').textContent === '新提问测试', $(doc, '#convTitle').textContent);
  check('发送按钮已复位（非停止态）', !$(doc, '#send').classList.contains('stopping'));
  check('流式光标已移除', !$(doc, '#chat .msg.bot .bubble').classList.contains('streaming'));
}

/* ================= 用例 4：刷新后恢复上次会话 ================= */
console.log('\n[4] 刷新页面自动恢复上次会话');
{
  const { doc, alerts, errors } = await boot({ localStorageSeed: { 'sp-last-conv': CONV_B.id } });
  await tick(120);
  check('自动打开了上次的会话', $(doc, '#convTitle').textContent === CONV_B.title, $(doc, '#convTitle').textContent);
  check('无 alert', alerts.length === 0, alerts.join(' | '));
  check('无渲染错误', errors.length === 0, errors.join(' | '));
}

/* ================= 用例 5：重命名 ================= */
console.log('\n[5] 重命名历史记录');
{
  const { window, doc, alerts, errors, calls } = await boot();
  click(window, $(doc, '.conv-item .ci-btn[data-act="rename"]'));
  await tick(20);
  const input = $(doc, '.conv-item .ci-input');
  check('切换到行内输入框', !!input);
  input.value = '改过的标题';
  input.dispatchEvent(new window.KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));
  await tick(80);
  const patch = calls.find(c => c.method === 'PATCH');
  check('发出了 PATCH 请求', !!patch, patch ? patch.url : '无');
  check('PATCH 带上了新标题', patch && patch.body.title === '改过的标题');
  check('重命名后不影响后续列表刷新', !!$(doc, '.conv-item .ci-sub'));
  check('无 alert', alerts.length === 0, alerts.join(' | '));
  check('无渲染错误', errors.length === 0, errors.join(' | '));
}

/* ================= 用例 6：删除 ================= */
console.log('\n[6] 删除历史记录');
{
  const { window, doc, alerts, errors, calls, confirms } = await boot();
  click(window, $$(doc, '.conv-item')[0].querySelector('.ci-btn[data-act="delete"]'));
  await tick(100);
  check('弹出了确认框', confirms.length === 1, `实际 ${confirms.length}`);
  check('发出了 DELETE 请求', calls.some(c => c.method === 'DELETE' && c.url.endsWith('/' + CONV_A.id)));
  check('列表刷新为 1 条', $$(doc, '.conv-item').length === 1, `实际 ${$$(doc, '.conv-item').length}`);
  check('无 alert', alerts.length === 0, alerts.join(' | '));
  check('无渲染错误', errors.length === 0, errors.join(' | '));
}

/* ================= 用例 7：客户画像条 ================= */
console.log('\n[7] 客户画像条（槽位展示 / 清空）');
{
  const { window, doc, errors, calls } = await boot();
  check('初始无画像条（未打开任何会话）', $(doc, '#profileBar').hidden === true);
  click(window, $(doc, '.conv-item'));
  await tick(80);
  check('打开会话后请求画像接口', calls.some(c => c.method === 'GET' && /\/api\/conversations\/[^/]+\/profile$/.test(c.url)));
  check('画像条显示', $(doc, '#profileBar').hidden === false);
  check('展示 3 个槽位且预算排最前', $$(doc, '#profileChips .pb-chip').length === 3 && $(doc, '#profileChips .pb-chip').textContent.includes('预算'));
  check('槽位文案正确', $(doc, '#profileChips').textContent.includes('25 万') && $(doc, '#profileChips').textContent.includes('续航、安全'));
  click(window, $(doc, '#profileClear'));
  await tick(60);
  check('清空调用 DELETE profile', calls.some(c => c.method === 'DELETE' && c.url.endsWith('/profile')));
  check('清空后画像条隐藏', $(doc, '#profileBar').hidden === true);
  check('无渲染错误', errors.length === 0, errors.join(' | '));
}

/* ================= 用例 8：客户异议 · 一键应对 ================= */
console.log('\n[8] 客户异议 · 一键应对');
{
  const { window, doc, errors } = await boot();
  const chips = $$(doc, '.welcome .obj-chip');
  check('欢迎页有 6 个异议入口', chips.length === 6, `实际 ${chips.length}`);
  check('覆盖常见异议', ['嫌贵', '续航焦虑', '充电不便', '保值率', '电池安全', '竞品更便宜'].every(t => chips.some(b => b.textContent === t)));
  const chip = chips.find(b => b.textContent === '保值率');
  click(window, chip);
  await tick(160);
  check('点异议后以客户口吻提问', $(doc, '#chat .msg.user .bubble').textContent.includes('保值率'));
  check('欢迎页与异议入口一起被清掉', $$(doc, '.welcome').length === 0);
  check('无渲染错误', errors.length === 0, errors.join(' | '));
}

/* ================= 用例 9：历史会话搜索 ================= */
console.log('\n[9] 历史会话搜索');
{
  const { window, doc, errors, calls } = await boot();
  const inp = $(doc, '#convSearch');
  check('历史记录区有搜索框', !!inp);
  inp.value = 'Ultra';
  inp.dispatchEvent(new window.Event('input', { bubbles: true }));
  await tick(320);
  check('搜索请求带 q=Ultra', calls.some(c => c.url === '/api/conversations?q=Ultra'));
  check('只显示匹配的会话', $$(doc, '.conv-item').length === 1 && $(doc, '.conv-item .ci-title').textContent.includes('Ultra'));
  inp.value = '完全不存在的词';
  inp.dispatchEvent(new window.Event('input', { bubbles: true }));
  await tick(320);
  check('无匹配时给出提示', ($(doc, '#convList .empty-hint') || {}).textContent?.includes('没有匹配'));
  inp.value = '';
  inp.dispatchEvent(new window.Event('input', { bubbles: true }));
  await tick(320);
  check('清空搜索恢复全部会话', $$(doc, '.conv-item').length === 2);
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
