/**
 * SalesPilot 资料库前端冒烟测试（jsdom）
 *
 * 覆盖：资料列表分组渲染 / 详情抽屉 / 切块搜索与高亮 / 标签切换 /
 *       重命名 / 删除单份 / 分组清空 / 筛选框 / 切到资料模式 / 重新入库 /
 *       上传归属开关（临时·长期） / 抽屉内切换归属 / 注入防护
 *
 * 为什么单独一个文件：ui_smoke.mjs 只覆盖「历史记录」，资料库是后加的一整块交互
 * （抽屉、PATCH、按组 DELETE、scope 开关），不测就等于没验证。
 *
 * 运行（项目本身零 npm 依赖，jsdom 需单独安装）：
 *   npm install --no-save jsdom && node tests/ui_smoke_docs.mjs
 *   # 或指定已有的 node_modules：
 *   JSDOM_HOME=/path/to/node_modules node tests/ui_smoke_docs.mjs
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

const HTML_FILE = process.env.SP_HTML || path.join(ROOT, 'web/index.html');
const HTML = fs.readFileSync(HTML_FILE, 'utf8');
const ORIGIN = 'http://127.0.0.1:8000';
const NOW = Math.floor(Date.now() / 1000);

const tick = ms => new Promise(r => setTimeout(r, ms));
const $ = (doc, s) => doc.querySelector(s);
const $$ = (doc, s) => [...doc.querySelectorAll(s)];
const click = (window, el) => el.dispatchEvent(new window.MouseEvent('click', { bubbles: true }));
const type = (window, el, v) => { el.value = v; el.dispatchEvent(new window.Event('input', { bubbles: true })); };
const fire = (window, el, ev) => el.dispatchEvent(new window.Event(ev, { bubbles: true }));

/* ---------------- 假数据 ---------------- */

// 注意括号：不包起来的话 `+` 优先级高于 .repeat()，前半段只会算一次，
// 长度就掉到折叠阈值以下，用例 5 会取到错位的元素。
const CHUNK_A0 = ('一、在售版本与指导价\n定金膨胀：线上支付 2000 元定金，可抵 8000 元车款。'
  + '本品置换补贴 15000 元。').repeat(6);
const CHUNK_A1 = ('二、核心参数销售速查\n| 纯电续航（CLTC） | 252 km |\n快充 30% → 80% 约 18 分钟。')
  .repeat(7);

function docItem(id, name, scope) {
  return {
    doc_id: id, name, scope, collection: 'up_' + id,
    chars: 2532, chunks: 2, created_at: NOW - 300, created_text: '2026-09-21 15:05'
  };
}
function docDetail(item) {
  return {
    ...item,
    text: '一、在售版本与指导价\n\n定金膨胀：2000 抵 8000 元。\n\n二、核心参数\n\n纯电续航 252 km。',
    text_total: 2532, text_truncated: false,
    source_file: 'source.md', source_bytes: 4096,
    chunk_list: [
      { index: 0, chars: CHUNK_A0.length, text: CHUNK_A0 },
      { index: 1, chars: CHUNK_A1.length, text: CHUNK_A1 }
    ],
    chunk_total: 2, avg_chunk_chars: Math.round((CHUNK_A0.length + CHUNK_A1.length) / 2)
  };
}

const DOC_A = docItem('aaaaaaaa1111', '测试资料-传祺向往S9门店商务手册.md', 'persist');
const DOC_B = docItem('bbbbbbbb2222', '竞品对标-理想L8配置摘录.md', 'persist');
const DOC_C = docItem('cccccccc3333', '门店金融方案2026Q3.md', 'temp');
const DOC_D = docItem('dddddddd4444', '客户异议处理话术集.md', 'temp');

/* ---------------- 起页面 ---------------- */

async function boot({
  uploads = [DOC_A, DOC_B],
  promptValue = null,
  reindexFail = false,
  savedScope = null
} = {}) {
  const alerts = [], confirms = [], prompts = [], errors = [], calls = [];
  const state = { uploads: uploads.map(u => ({ ...u })) };

  const vc = new VirtualConsole();
  vc.on('jsdomError', e => errors.push('jsdomError: ' + e.message));

  const jsonResp = (obj, ok = true, status = 200) =>
    ({ ok, status, json: async () => obj, text: async () => JSON.stringify(obj) });

  const dom = new JSDOM(HTML, {
    url: ORIGIN + '/',
    runScripts: 'dangerously',
    pretendToBeVisual: true,
    virtualConsole: vc,
    beforeParse(window) {
      window.alert = m => alerts.push(String(m));
      window.confirm = m => { confirms.push(String(m)); return true; };
      window.prompt = (msg, def) => { prompts.push({ msg, def }); return promptValue; };
      if (!window.matchMedia) window.matchMedia = () => ({ matches: false, addListener() {}, removeListener() {} });
      window.console.error = (...a) => errors.push('console.error: ' + a.map(String).join(' '));
      window.console.warn = (...a) => errors.push('console.warn: ' + a.map(String).join(' '));
      if (savedScope) window.localStorage.setItem('sp-up-scope', savedScope);

      window.fetch = async (url, opts = {}) => {
        const method = (opts.method || 'GET').toUpperCase();
        // body 可能是 JSON 字符串（PATCH），也可能是文件本体（上传）
        let body = null;
        if (typeof opts.body === 'string') {
          try { body = JSON.parse(opts.body); } catch (e) { body = opts.body; }
        } else if (opts.body) body = '(blob)';
        calls.push({ url, method, body });

        const qs = u => new URLSearchParams(u.split('?')[1] || '');

        if (url.endsWith('/api/auth/me')) {
          return jsonResp({ ok: true, user: { id: 'u_test', username: 'tester', display_name: '测试用户', created_at: NOW }, auth_enabled: true });
        }
        if (url.endsWith('/api/health')) {
          return jsonResp({ brand: '广汽传祺ES9', llm_model: 'deepseek-flash', llm_configured: true,
                            web_search: false, embed_provider: 'none', uploads: state.uploads.length });
        }
        if (url === '/api/conversations' && method === 'GET') return jsonResp({ conversations: [] });
        if (url.startsWith('/api/conversations')) return jsonResp({ ok: true });

        // 上传（注意与 /api/uploads 区分：'upload?' 不是 'uploads'）
        if (url.startsWith('/api/upload?') && method === 'POST') {
          const p = qs(url);
          const scope = p.get('scope') || 'persist';
          const item = docItem('new' + Math.random().toString(36).slice(2, 8),
                               decodeURIComponent(p.get('filename') || 'upload.md'), scope);
          state.uploads.push(item);
          return jsonResp({ ok: true, ...item });
        }

        if (url.startsWith('/api/uploads?') && method === 'GET') {
          const scope = qs(url).get('scope');
          return jsonResp({ uploads: state.uploads.filter(u => !scope || u.scope === scope) });
        }
        if (url === '/api/uploads' && method === 'GET') return jsonResp({ uploads: state.uploads });

        if (url.startsWith('/api/uploads?') && method === 'DELETE') {
          const scope = qs(url).get('scope');
          const hit = scope ? state.uploads.filter(u => u.scope === scope) : state.uploads;
          state.uploads = scope ? state.uploads.filter(u => u.scope !== scope) : [];
          return jsonResp({ ok: true, deleted: hit.length });
        }

        if (url.startsWith('/api/uploads/')) {
          const parts = url.slice('/api/uploads/'.length).split('/');
          const id = parts[0], sub = parts[1];

          if (sub === 'reindex' && method === 'POST') {
            if (reindexFail) return jsonResp({ ok: false, error: '找不到原始文件' }, false, 400);
            const item = state.uploads.find(u => u.doc_id === id) || DOC_A;
            return jsonResp({ ok: true, ...item });
          }
          if (method === 'DELETE') {
            state.uploads = state.uploads.filter(u => u.doc_id !== id);
            return jsonResp({ ok: true });
          }
          if (method === 'PATCH') {
            const item = state.uploads.find(u => u.doc_id === id) || DOC_A;
            if (body.name !== undefined) item.name = body.name;
            if (body.scope !== undefined) item.scope = body.scope;
            return jsonResp({ ok: true, ...item });
          }
          if (method === 'GET') {
            const item = state.uploads.find(u => u.doc_id === id);
            if (!item) return jsonResp({ ok: false, error: '资料不存在' }, false, 404);
            return jsonResp(docDetail(item));
          }
        }
        return jsonResp({ error: 'unexpected ' + url }, false, 404);
      };
    }
  });

  await tick(70);
  return { dom, window: dom.window, doc: dom.window.document,
           alerts, confirms, prompts, errors, calls, state };
}

const results = [];
function check(name, cond, extra = '') {
  results.push({ name, pass: !!cond, extra });
  console.log(`${cond ? '  PASS' : '  FAIL'}  ${name}${extra ? '  → ' + extra : ''}`);
}

/* ================= 用例 1：资料列表渲染 ================= */
console.log('\n[1] 资料列表渲染（单组）');
{
  const { doc, alerts, errors } = await boot();
  const items = $$(doc, '.up-item');
  check('渲染出 2 份资料', items.length === 2, `实际 ${items.length}`);
  check('计数徽标显示 2', $(doc, '#upCount').textContent === '2', $(doc, '#upCount').textContent);
  check('每份都有详情按钮', $$(doc, '.up-item .up-act.info').length === 2);
  check('每份都有删除按钮', $$(doc, '.up-item .up-act.del').length === 2);
  check('副标题含切块数与字数', /2 切块 · 2\.5k 字/.test($(doc, '.up-sub').textContent),
        $(doc, '.up-sub').textContent);
  check('2 份时不显示筛选框', $(doc, '#upSearchWrap').hidden);
  check('有资料后隐藏上传格式提示', $(doc, '#upTip').hidden);
  check('名称元素存在且为 span', $(doc, '.up-name') && $(doc, '.up-name').tagName === 'SPAN');
  check('无 alert', alerts.length === 0, alerts.join(' | '));
  check('无渲染错误', errors.length === 0, errors.join(' | '));
}

/* ================= 用例 2：临时 / 长期分组 ================= */
console.log('\n[2] 临时与长期分组');
{
  const { doc, errors } = await boot({ uploads: [DOC_A, DOC_B, DOC_C, DOC_D] });
  const groups = $$(doc, '.up-group');
  check('渲染出 2 个分组', groups.length === 2, `实际 ${groups.length}`);
  check('临时组在前', groups[0].classList.contains('temp'));
  check('长期组在后', groups[1].classList.contains('persist'));

  const names = $$(doc, '.up-group .g-name').map(e => e.textContent);
  check('分组标题正确', names[0] === '临时资料' && names[1] === '长期资料', names.join(' / '));

  const notes = $$(doc, '.up-group .g-note').map(e => e.textContent);
  check('临时组标注重启后清除', notes[0].includes('重启后清除'), notes[0]);
  check('长期组标注重启后仍在', notes[1].includes('重启后仍在'), notes[1]);

  const nums = $$(doc, '.up-group .g-n').map(e => e.textContent);
  check('各组数量正确（临时2 / 长期2）', nums[0] === '2' && nums[1] === '2', nums.join(' / '));
  check('临时组里是临时资料',
        $$(doc, '.up-group.temp .up-name').every(e => /门店金融|异议/.test(e.textContent)),
        $$(doc, '.up-group.temp .up-name').map(e => e.textContent).join(' | '));
  check('长期组里是长期资料',
        $$(doc, '.up-group.persist .up-name').every(e => /向往S9|竞品/.test(e.textContent)),
        $$(doc, '.up-group.persist .up-name').map(e => e.textContent).join(' | '));
  check('每组都有清空入口', $$(doc, '.up-clear').length === 2);
  check('无渲染错误', errors.length === 0, errors.join(' | '));
}
{
  // 两份都是长期资料 → 临时组为空，不该渲染出来占地方
  const { doc } = await boot({ uploads: [DOC_A, DOC_B] });
  check('空组不占地方（只有长期资料时不渲染临时组）',
        $$(doc, '.up-group').length === 1 && $(doc, '.up-group').classList.contains('persist'),
        `实际 ${$$(doc, '.up-group').length} 组`);
}

/* ================= 用例 3：打开详情抽屉 ================= */
console.log('\n[3] 打开详情抽屉');
{
  const { window, doc, calls, alerts, errors } = await boot();
  check('抽屉初始隐藏', $(doc, '#docDrawer').hidden);
  click(window, $(doc, '.up-item .up-act.info'));
  await tick(80);

  check('抽屉已滑出（带 .show）', $(doc, '#docDrawer').classList.contains('show'));
  check('遮罩已显示', $(doc, '#docScrim').classList.contains('show'));
  check('请求了详情接口', calls.some(c => c.method === 'GET' && c.url === '/api/uploads/' + DOC_A.doc_id),
        calls.map(c => c.method + ' ' + c.url).join(', '));
  check('标题为资料名', $(doc, '#dwTitle').textContent === DOC_A.name, $(doc, '#dwTitle').textContent);
  check('副标题含源文件与时间', $(doc, '#dwSub').textContent.includes('source.md')
        && $(doc, '#dwSub').textContent.includes('2026-09-21'), $(doc, '#dwSub').textContent);
  check('统计块渲染 5 项（含归属）', $$(doc, '.dw-stat').length === 5, `实际 ${$$(doc, '.dw-stat').length}`);
  const statVals = $$(doc, '.dw-stat b').map(e => e.textContent);
  check('统计含切块数 2', statVals.includes('2'));
  check('统计含归属（长期 · 重启仍在）', statVals.some(v => v.includes('长期') && v.includes('重启仍在')),
        statVals.join(' | '));
  check('切块明细渲染 2 块', $$(doc, '.dw-chunk').length === 2, `实际 ${$$(doc, '.dw-chunk').length}`);
  check('切块编号可读', $(doc, '.dw-chunk-id').textContent === '#0', $(doc, '.dw-chunk-id').textContent);
  check('解析全文 tab 默认隐藏', $(doc, '#dwPaneText').hidden);
  check('无 alert', alerts.length === 0, alerts.join(' | '));
  check('无渲染错误', errors.length === 0, errors.join(' | '));

  click(window, $(doc, '#dwClose'));
  await tick(320);
  check('点关闭后抽屉收起', !$(doc, '#docDrawer').classList.contains('show'));
}

/* ================= 用例 4：切块搜索与高亮 ================= */
console.log('\n[4] 切块搜索与高亮');
{
  const { window, doc } = await boot();
  click(window, $(doc, '.up-item .up-act.info'));
  await tick(80);
  const before = $$(doc, '.dw-chunk').length;

  type(window, $(doc, '#dwChunkSearch'), '定金');
  await tick(30);
  const after = $$(doc, '.dw-chunk').length;
  check('搜索后只剩命中的块', after === 1 && before === 2, `${before} → ${after}`);

  const marks = $$(doc, '.dw-chunk-body mark');
  check('高亮出 <mark>', marks.length > 0, `实际 ${marks.length}`);
  check('高亮内容就是关键词', marks.length > 0 && marks.every(m => m.textContent === '定金'));

  type(window, $(doc, '#dwChunkSearch'), '不存在的词xyz');
  await tick(30);
  check('无命中时显示空态', $$(doc, '.dw-chunk').length === 0
        && $(doc, '.dw-empty').textContent.includes('不存在的词xyz'));

  type(window, $(doc, '#dwChunkSearch'), '');
  await tick(30);
  check('清空搜索后恢复全部', $$(doc, '.dw-chunk').length === 2);
}

/* ================= 用例 5：切块展开与标签页 ================= */
console.log('\n[5] 切块展开与标签页切换');
{
  const { window, doc } = await boot();
  click(window, $(doc, '.up-item .up-act.info'));
  await tick(80);

  const more = $(doc, '.dw-more');
  check('超长切块有展开按钮', !!more, more ? more.textContent : '无');
  const shortLen = $(doc, '.dw-chunk-body').textContent.length;
  click(window, more);
  await tick(30);
  const longLen = $(doc, '.dw-chunk-body').textContent.length;
  check('展开后文本变长', longLen > shortLen, `${shortLen} → ${longLen}`);
  check('展开后按钮变为收起', $(doc, '.dw-more').textContent === '收起');

  const tabs = $$(doc, '.dw-tab');
  click(window, tabs[1]);
  await tick(30);
  check('切到解析全文 tab', !$(doc, '#dwPaneText').hidden && $(doc, '#dwPaneChunks').hidden);
  check('全文有内容', $(doc, '#dwText').textContent.includes('定金膨胀'));
  check('tab 高亮跟随', tabs[1].classList.contains('active') && !tabs[0].classList.contains('active'));
  click(window, tabs[0]);
  await tick(30);
  check('切回切块 tab', $(doc, '#dwPaneText').hidden && !$(doc, '#dwPaneChunks').hidden);
}

/* ================= 用例 6：重命名 ================= */
console.log('\n[6] 重命名资料');
{
  const { window, doc, calls, prompts } = await boot({ promptValue: '向往S9商务手册（已改名）' });
  click(window, $(doc, '.up-item .up-act.info'));
  await tick(80);
  click(window, $(doc, '#dwRename'));
  await tick(90);

  check('弹出了输入框且带原值', prompts.length === 1 && prompts[0].def === DOC_A.name,
        JSON.stringify(prompts[0] || {}));
  const patch = calls.find(c => c.method === 'PATCH');
  check('发出了 PATCH 请求', !!patch, calls.map(c => c.method + ' ' + c.url).join(', '));
  check('PATCH 打到正确的 doc_id', patch && patch.url === '/api/uploads/' + DOC_A.doc_id, patch && patch.url);
  check('PATCH 体是新名字', patch && patch.body.name === '向往S9商务手册（已改名）',
        patch && JSON.stringify(patch.body));
  check('侧边栏名字已更新', $(doc, '.up-name').textContent === '向往S9商务手册（已改名）',
        $(doc, '.up-name').textContent);
  check('抽屉标题已更新', $(doc, '#dwTitle').textContent === '向往S9商务手册（已改名）',
        $(doc, '#dwTitle').textContent);
}

/* ================= 用例 7：重命名的取消与空值 ================= */
console.log('\n[7] 重命名的取消与空值');
{
  const { window, doc, calls } = await boot({ promptValue: null });   // 用户点了取消
  click(window, $(doc, '.up-item .up-act.info'));
  await tick(80);
  click(window, $(doc, '#dwRename'));
  await tick(60);
  check('取消时不发 PATCH', !calls.some(c => c.method === 'PATCH'));
}
{
  const { window, doc, calls } = await boot({ promptValue: '   ' });  // 只输空格
  click(window, $(doc, '.up-item .up-act.info'));
  await tick(80);
  click(window, $(doc, '#dwRename'));
  await tick(60);
  check('空白名不发 PATCH', !calls.some(c => c.method === 'PATCH'));
}

/* ================= 用例 8：删除单份 ================= */
console.log('\n[8] 删除单份资料');
{
  const { window, doc, calls, confirms, errors } = await boot();
  click(window, $(doc, '.up-item .up-act.del'));
  await tick(90);

  check('弹出了确认框', confirms.length === 1, `实际 ${confirms.length}`);
  check('确认文案含资料名', confirms[0] && confirms[0].includes('传祺向往S9'), confirms[0] || '');
  const del = calls.find(c => c.method === 'DELETE');
  check('发出了 DELETE 请求', !!del, calls.map(c => c.method + ' ' + c.url).join(', '));
  check('DELETE 打到正确的 doc_id', del && del.url === '/api/uploads/' + DOC_A.doc_id, del && del.url);
  check('列表刷新为 1 条', $$(doc, '.up-item').length === 1, `实际 ${$$(doc, '.up-item').length}`);
  check('删掉的那条不在了', !$$(doc, '.up-name').some(e => e.textContent === DOC_A.name));
  check('无渲染错误', errors.length === 0, errors.join(' | '));
}

/* ================= 用例 9：按组清空 ================= */
console.log('\n[9] 分组清空');
{
  const { window, doc, calls, confirms } = await boot({ uploads: [DOC_A, DOC_C, DOC_D] });
  const tempClear = $(doc, '.up-group.temp .up-clear');
  check('临时组有清空按钮', !!tempClear);
  click(window, tempClear);
  await tick(90);

  check('弹出了确认框', confirms.length === 1, confirms.join(' | '));
  check('确认文案含「临时资料」', confirms[0] && confirms[0].includes('临时资料'), confirms[0] || '');
  check('确认文案写明数量', confirms[0] && confirms[0].includes('2 份'), confirms[0] || '');
  const del = calls.find(c => c.method === 'DELETE');
  check('DELETE 带上了 scope=temp', del && del.url === '/api/uploads?scope=temp', del && del.url);
  check('只清掉了临时组', $$(doc, '.up-item').length === 1, `实际 ${$$(doc, '.up-item').length}`);
  check('长期资料仍在', $(doc, '.up-name').textContent === DOC_A.name, $(doc, '.up-name').textContent);
  check('临时组已消失（空组不渲染）', $$(doc, '.up-group.temp').length === 0);
}
{
  const { window, doc, calls } = await boot({ uploads: [DOC_A, DOC_B] });
  click(window, $(doc, '.up-group.persist .up-clear'));
  await tick(90);
  const del = calls.find(c => c.method === 'DELETE');
  check('长期组清空带 scope=persist', del && del.url === '/api/uploads?scope=persist', del && del.url);
  check('清空后显示空态', ($(doc, '.up-empty') || {}).textContent?.includes('还没有上传资料'));
}

/* ================= 用例 10：列表筛选 ================= */
console.log('\n[10] 列表筛选');
{
  const { window, doc } = await boot({ uploads: [DOC_A, DOC_B, DOC_C, DOC_D] });
  check('4 份时筛选框出现', !$(doc, '#upSearchWrap').hidden);
  check('筛选框中立时显示 4 条', $$(doc, '.up-item').length === 4);

  type(window, $(doc, '#upSearch'), '竞品');
  await tick(30);
  check('筛选后只剩 1 条', $$(doc, '.up-item').length === 1, `实际 ${$$(doc, '.up-item').length}`);
  check('筛出的是竞品那份', $(doc, '.up-name').textContent.includes('竞品对标'));
  check('无匹配的组显示组内空态', $$(doc, '.up-group.temp .up-empty').length === 1);
  check('组计数显示 命中/总数', $(doc, '.up-group.persist .g-n').textContent === '1/2',
        $(doc, '.up-group.persist .g-n').textContent);

  type(window, $(doc, '#upSearch'), 'zzz不存在');
  await tick(30);
  check('全无匹配时给总空态', ($(doc, '.up-empty') || {}).textContent?.includes('没有匹配'));

  type(window, $(doc, '#upSearch'), '');
  await tick(30);
  check('清空筛选后恢复 4 条', $$(doc, '.up-item').length === 4);
}

/* ================= 用例 11：从抽屉切到资料模式 ================= */
console.log('\n[11] 从抽屉切到资料模式');
{
  const { window, doc, errors } = await boot();
  click(window, $(doc, '.up-item .up-act.info'));
  await tick(80);
  check('抽屉按钮初始文案', $(doc, '#dwUse').textContent === '切到资料模式', $(doc, '#dwUse').textContent);

  click(window, $(doc, '#dwUse'));
  await tick(320);

  check('顶栏出现资料模式标识', !$(doc, '#docChip').hidden);
  check('标识显示资料名', $(doc, '#docChipName').textContent.includes(DOC_A.name),
        $(doc, '#docChipName').textContent);
  check('侧边栏该条高亮', $$(doc, '.up-item.active').length === 1);
  check('输入框提示已换成资料口径', $(doc, '#query').placeholder.includes('针对《'),
        $(doc, '#query').placeholder);
  check('抽屉已关闭', !$(doc, '#docDrawer').classList.contains('show'));

  click(window, $(doc, '.up-item .up-act.info'));
  await tick(80);
  check('再次打开按钮变为退出', $(doc, '#dwUse').textContent === '退出资料模式', $(doc, '#dwUse').textContent);
  check('无渲染错误', errors.length === 0, errors.join(' | '));
}

/* ================= 用例 12：重新入库 ================= */
console.log('\n[12] 重新入库');
{
  const { window, doc, calls, confirms } = await boot();
  click(window, $(doc, '.up-item .up-act.info'));
  await tick(80);
  click(window, $(doc, '#dwReindex'));
  await tick(90);

  check('弹出了确认框', confirms.some(c => c.includes('重新解析')), confirms.join(' | '));
  check('发出了 reindex 请求',
        calls.some(c => c.method === 'POST' && c.url === '/api/uploads/' + DOC_A.doc_id + '/reindex'),
        calls.map(c => c.method + ' ' + c.url).join(', '));
  check('按钮文案已复原', $(doc, '#dwReindex').textContent === '重新入库', $(doc, '#dwReindex').textContent);
  check('按钮已重新可用', !$(doc, '#dwReindex').disabled);
}
{
  const { window, doc, errors } = await boot({ reindexFail: true });
  click(window, $(doc, '.up-item .up-act.info'));
  await tick(80);
  click(window, $(doc, '#dwReindex'));
  await tick(90);
  check('失败时按钮仍复原', $(doc, '#dwReindex').textContent === '重新入库' && !$(doc, '#dwReindex').disabled);
  check('失败时不抛渲染错误', errors.length === 0, errors.join(' | '));
}

/* ================= 用例 13：上传归属开关 ================= */
console.log('\n[13] 上传归属开关');
{
  const { window, doc, calls, state, errors } = await boot();
  const toggle = $(doc, '#scopeToggle'), cb = $(doc, '#upPersist');

  check('默认勾选＝长期', cb.checked === true);
  check('默认样式带 on', toggle.classList.contains('on'));
  check('默认文案为长期/保留', $(doc, '#scopeLabel').textContent === '长期'
        && $(doc, '#scopeNote').textContent === '保留',
        $(doc, '#scopeLabel').textContent + '/' + $(doc, '#scopeNote').textContent);
  check('开关有生命周期说明', (toggle.getAttribute('title') || '').includes('重启后自动清除'),
        toggle.getAttribute('title') || '');

  cb.checked = false;
  fire(window, cb, 'change');
  await tick(20);
  check('关闭后文案变为临时/重启清', $(doc, '#scopeLabel').textContent === '临时'
        && $(doc, '#scopeNote').textContent === '重启清',
        $(doc, '#scopeLabel').textContent + '/' + $(doc, '#scopeNote').textContent);
  check('关闭后样式去掉 on', !toggle.classList.contains('on'));

  // 触发一次上传，验证请求带上了 scope=temp
  const input = $(doc, '#fileInput');
  Object.defineProperty(input, 'files', { value: [{ name: '临时上传测试.md', size: 128 }], configurable: true });
  fire(window, input, 'change');
  await tick(140);

  const up = calls.find(c => c.url.startsWith('/api/upload?'));
  check('上传请求带 scope=temp', up && up.url.includes('scope=temp'), up ? up.url : '未发出上传');
  check('文件名已 URL 编码', up && up.url.includes(encodeURIComponent('临时上传测试.md')));
  check('新资料落入临时组',
        state.uploads.some(u => u.name === '临时上传测试.md' && u.scope === 'temp'),
        JSON.stringify(state.uploads.map(u => u.scope)));
  check('上传后自动切为当前资料', !$(doc, '#docChip').hidden);
  check('选择被记住到 localStorage', window.localStorage.getItem('sp-up-scope') === 'temp',
        String(window.localStorage.getItem('sp-up-scope')));
  check('无渲染错误', errors.length === 0, errors.join(' | '));
}
{
  const { doc } = await boot({ savedScope: 'temp' });
  check('重新打开时沿用上次归属', $(doc, '#upPersist').checked === false);
}

/* ================= 用例 14：抽屉内切换归属 ================= */
console.log('\n[14] 抽屉内切换临时/长期');
{
  const { window, doc, calls, confirms } = await boot({ uploads: [DOC_A, DOC_C] });
  click(window, $(doc, '.up-group.temp .up-act.info'));
  await tick(80);
  check('临时资料的按钮显示「转为长期保存」',
        $(doc, '#dwScope').textContent === '转为长期保存', $(doc, '#dwScope').textContent);
  check('抽屉统计显示临时归属',
        $$(doc, '.dw-stat b').map(e => e.textContent).some(v => v.includes('临时') && v.includes('重启清除')),
        $$(doc, '.dw-stat b').map(e => e.textContent).join(' | '));

  click(window, $(doc, '#dwScope'));
  await tick(90);
  const patch = calls.find(c => c.method === 'PATCH');
  check('发出 PATCH 且 scope=persist', patch && patch.body.scope === 'persist',
        patch ? JSON.stringify(patch.body) : '未发出');
  check('转长期不需要二次确认', confirms.length === 0, confirms.join(' | '));
  check('侧边栏已移入长期组', $$(doc, '.up-group.temp .up-name').length === 0,
        `临时组剩 ${$$(doc, '.up-group.temp .up-name').length} 条`);
}
{
  const { window, doc, calls, confirms } = await boot();
  click(window, $(doc, '.up-item .up-act.info'));
  await tick(80);
  check('长期资料的按钮显示「改为临时」', $(doc, '#dwScope').textContent === '改为临时',
        $(doc, '#dwScope').textContent);
  click(window, $(doc, '#dwScope'));
  await tick(90);
  check('转临时要二次确认（会丢数据）', confirms.some(c => c.includes('重启后会被自动清除')),
        confirms.join(' | '));
  const patch = calls.find(c => c.method === 'PATCH');
  check('PATCH scope=temp', patch && patch.body.scope === 'temp', patch ? JSON.stringify(patch.body) : '无');
}

/* ================= 用例 15：兜底与注入防护 ================= */
console.log('\n[15] 兜底与注入防护');
{
  const evil = docItem('evil00001234', '<img src=x onerror=alert(1)>恶意名.md', 'temp');
  const { doc, alerts, errors } = await boot({ uploads: [evil] });
  check('文件名按纯文本渲染（无 img 注入）', $$(doc, '.up-name img').length === 0);
  check('名字原样显示', $(doc, '.up-name').textContent === evil.name, $(doc, '.up-name').textContent);
  check('未触发注入 alert', alerts.length === 0, alerts.join(' | '));
  check('无渲染错误', errors.length === 0, errors.join(' | '));
}
{
  const { window, doc, errors } = await boot();
  click(window, $(doc, '.up-item .up-act.info'));
  await tick(80);
  click(window, $(doc, '.dw-tab:last-child'));
  await tick(30);
  type(window, $(doc, '#dwChunkSearch'), '*');
  await tick(30);
  check('搜索正则元字符不报错（走字符串切片）', errors.length === 0, errors.join(' | '));
}
{
  // 脏数据：后端漏了 scope 字段时，前端要兜成长期，而不是渲染出没有归属的怪条目
  const noScope = docItem('noscope00001', '没写scope.md', undefined);
  const { doc, errors } = await boot({ uploads: [noScope] });
  check('缺 scope 的资料兜底进长期组', $$(doc, '.up-group.persist .up-name').length === 1);
  check('无渲染错误', errors.length === 0, errors.join(' | '));
}

/* ================= 汇总 ================= */
const passed = results.filter(r => r.pass).length;
console.log('\n' + '='.repeat(60));
console.log(`共 ${results.length} 项断言，通过 ${passed}，失败 ${results.length - passed}`);
if (passed === results.length) console.log('全部通过');
else {
  console.log('\n失败明细：');
  results.filter(r => !r.pass).forEach(r => console.log(`  - ${r.name}  ${r.extra}`));
  process.exitCode = 1;
}
