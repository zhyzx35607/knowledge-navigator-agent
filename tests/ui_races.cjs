const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const { test } = require('node:test');

function harness() {
  class Element {
    constructor(tagName) { this.tagName = tagName; this.children = []; this.value = ''; this.hidden = false; this.dataset = {}; this.handlers = {}; this.classList = { add() {}, remove() {} }; }
    get options() { return this.children; }
    append(...items) { this.children.push(...items); }
    replaceChildren(...items) { this.children = items; }
    setAttribute(key, value) { this[key] = value; }
    addEventListener(type, handler) { this.handlers[type] = handler; }
    before(...items) { this.preceding = items; }
    showModal() { this.open = true; }
    close() { this.open = false; }
    focus() { this.focused = true; }
    setSelectionRange(start, end) { this.selection = [start, end]; }
    scrollIntoView() { this.scrolledIntoView = true; }
    click() { this.clicked = true; }
    remove() { this.removed = true; }
    getBoundingClientRect() { return this.rect || { top: 0, bottom: 100 }; }
    querySelectorAll(selector) {
      return selector === '[data-paragraph-id]' ? this.children.filter(child => child.dataset?.paragraphId) : [];
    }
    querySelector(selector) {
      const paragraphId = selector.match(/^\[data-paragraph-id="([^"]+)"\]$/)?.[1];
      return paragraphId ? this.querySelectorAll('[data-paragraph-id]').find(child => child.dataset.paragraphId === paragraphId) || null : null;
    }
  }
  const elements = new Map(), pending = new Map(), requests = new Map(), created = [];
  const element = selector => { if (!elements.has(selector)) elements.set(selector, new Element()); return elements.get(selector); };
  const context = vm.createContext({
    document: { querySelector: element, querySelectorAll: selector => selector === '#citations input.excerpt-result-checkbox'
      ? element('#citations').children.flatMap(card => card.children.filter(child => child.className === 'excerpt-result-choice')
        .flatMap(choice => choice.children.filter(child => child.className === 'excerpt-result-checkbox'))) : [], body: new Element('body'),
      createElement: tag => { const createdElement = new Element(tag); created.push(createdElement); return createdElement; },
      createTextNode: text => Object.assign(new Element('#text'), { textContent: text }) },
    location: { pathname: '/' }, __NAVIGATOR_TEST__: true, console,
    window: { addEventListener() {}, dispatchEvent() {}, setTimeout(callback) { callback(); } },
    URL: { createObjectURL: blob => { context.downloadedBlob = blob; return 'blob:offline-pack'; }, revokeObjectURL: url => { context.revokedUrl = url; } },
    CustomEvent: class { constructor(type, init) { this.type = type; this.detail = init.detail; } },
    CSS: { escape: value => value }, requestAnimationFrame: callback => callback(),
    setTimeout: () => 0, clearTimeout() {},
    URLSearchParams,
    getComputedStyle: () => ({ lineHeight: '20px' }),
    fetch: (url, options = {}) => {
      if (url === '/api/research') return Promise.resolve({ ok: true, status: 200, json: async () => [] });
      if (url === '/api/reading-history' || url.startsWith('/api/reading-history?') ||
          url === '/api/reading-export/sources' || /^\/api\/reading-history\/[^/]+\/open$/.test(url)) {
        requests.set(url, options);
        const data = url === '/api/reading-export/sources' || url === '/api/reading-history' ||
          url.startsWith('/api/reading-history?') ? [] : {};
        return Promise.resolve({ ok: true, status: 200, json: async () => data });
      }
      requests.set(url, options);
      return new Promise(resolve => pending.set(url, (data, response = {}) => resolve({ ok: true, status: 200,
        json: async () => data, blob: async () => data, headers: { get: () => null }, ...response })));
    },
  });
  vm.runInContext(fs.readFileSync(path.join(__dirname, '../navigator/static/app.js'), 'utf8'), context);
  for (const [selector, value] of [['#collection-filter', 'all'], ['#query', 'query'], ['#mode', 'local'], ['#retrieval-method', 'bm25']]) element(selector).value = value;
  return { context, element, pending, requests, created };
}
const record = id => ({ research_id: id, recorded_at: '2026-11-06T00:00:00Z', query: id,
  answer: `Answer ${id}`, mode: 'local', status: 'matched', scope_document_ids: [], scope_entry_ids: [],
  citations: [], entries: [], trace: [], evidence_status: 'none' });

test('late history response cannot replace the selected record or its exports', async () => {
  const { context, element, pending } = harness();
  const first = vm.runInContext('openRecord("A")', context);
  const second = vm.runInContext('openRecord("B")', context);
  pending.get('/api/research/B')(record('B')); await second;
  pending.get('/api/research/A')(record('A')); await first;
  assert.equal(element('#answer').textContent, 'Answer B');
  assert.match(element('#export-md').href, /\/B\/export/);
  assert.equal(vm.runInContext('activeRecord.research_id', context), 'B');
});

test('late search does not overwrite history opened while the search was running', async () => {
  const { context, element, pending } = harness();
  const searching = vm.runInContext('search(null)', context);
  const opening = vm.runInContext('openRecord("B")', context);
  pending.get('/api/research/B')(record('B')); await opening;
  pending.get('/api/search')(record('A')); await searching;
  assert.equal(element('#answer').textContent, 'Answer B');
  assert.match(element('#export-json').href, /\/B\/export/);
  assert.equal(element('#search-button').disabled, false);
});

const excerptRecord = id => ({ ...record(id), citations: [1, 2, 3].map(number => ({
  title: `来源 ${number}`, quote: `原文 ${number}`, document_id: `来源-${number}`, version: 1,
})) });

test('阅读摘录按勾选先后排列，并对非法顺序显示中文错误', () => {
  const { context, element, requests } = harness();
  context.result = excerptRecord('摘录');
  vm.runInContext('renderResult(result)', context);
  const choices = context.document.querySelectorAll('#citations input.excerpt-result-checkbox');
  assert.equal(choices.length, 3);
  assert.equal(element('#excerpt-export-download').disabled, true);
  for (const index of [2, 0]) { choices[index].checked = true; choices[index].onchange(); }
  assert.equal(element('#excerpt-result-order').value, '3,1');
  assert.deepEqual(choices.map(input => input.checked), [true, false, true]);
  for (const value of ['', '1,1', '0', '1.5', '4', '无效']) {
    element('#excerpt-result-order').value = value;
    element('#excerpt-apply-order').onclick();
    assert.equal(element('#excerpt-export-error').hidden, false);
    assert.match(element('#excerpt-export-error').textContent, /编号|范围|重复/);
    assert.equal(vm.runInContext('selectedExcerptNumbers().join(",")', context), '3,1');
  }
  element('#excerpt-result-order').value = '2，1';
  element('#excerpt-apply-order').onclick();
  assert.equal(element('#excerpt-result-order').value, '2,1');
  assert.deepEqual(choices.map(input => input.checked), [true, true, false]);
  element('#excerpt-clear-selection').onclick();
  assert.equal(element('#excerpt-result-order').value, '');
  assert.equal(element('#excerpt-export-download').disabled, true);
  assert.deepEqual(choices.map(input => input.checked), [false, false, false]);
  assert.equal(requests.size, 0);
});

test('阅读摘录仅发送当前记录的所选顺序，并显示下载文件名和保存位置', async () => {
  const { context, element, pending, requests, created } = harness();
  context.result = excerptRecord('当前记录');
  vm.runInContext('renderResult(result); setExcerptSelection([3, 1])', context);
  const downloading = element('#excerpt-export-download').onclick();
  const path = `/api/research/${encodeURIComponent('当前记录')}/excerpts/export`;
  assert.equal(requests.get(path).method, 'POST');
  assert.deepEqual(JSON.parse(requests.get(path).body), { result_numbers: [3, 1] });
  assert.equal(requests.has('/api/search'), false);
  assert.equal(element('#excerpt-export-download').disabled, true);
  assert.equal(element('#excerpt-result-order').disabled, true);
  const markdown = { text: '阅读摘录' };
  pending.get(path)(markdown, { headers: { get: () => 'attachment; filename="reading-excerpts-selected.md"' } });
  await downloading;
  const link = created.at(-1);
  assert.equal(context.downloadedBlob, markdown);
  assert.equal(link.download, 'reading-excerpts-selected.md');
  assert.equal(link.clicked, true);
  assert.equal(link.removed, true);
  assert.match(element('#excerpt-export-status').textContent, /reading-excerpts-selected\.md/);
  assert.match(element('#excerpt-export-status').textContent, /保存位置由浏览器下载设置决定/);
  assert.equal(element('#excerpt-export-download').disabled, false);
  assert.equal(element('#excerpt-result-order').value, '3,1');
});

test('打开记录期间立即清空摘录选择，回访也不恢复旧选择', async () => {
  const { context, element, pending } = harness();
  context.result = excerptRecord('A');
  vm.runInContext('renderResult(result); setExcerptSelection([2])', context);
  const opening = vm.runInContext('openRecord("B")', context);
  assert.equal(element('#excerpt-export-panel').hidden, true);
  assert.equal(element('#excerpt-result-order').value, '');
  assert.equal(element('#excerpt-result-order').disabled, true);
  assert.equal(element('#excerpt-export-download').disabled, true);
  assert.equal(element('#citations').children.length, 0);
  pending.get('/api/research/B')(excerptRecord('B'));
  await opening;
  vm.runInContext('setExcerptSelection([1])', context);
  const returning = vm.runInContext('openRecord("A")', context);
  pending.get('/api/research/A')(excerptRecord('A'));
  await returning;
  assert.equal(element('#excerpt-result-order').value, '');
  assert.equal(element('#excerpt-export-download').disabled, true);
});

test('迟到摘录下载不能污染切换后回访的同一记录', async () => {
  const { context, element, pending } = harness();
  context.result = excerptRecord('A');
  vm.runInContext('renderResult(result); setExcerptSelection([3])', context);
  const downloading = element('#excerpt-export-download').onclick();
  for (const id of ['B', 'A']) {
    const opening = vm.runInContext(`openRecord("${id}")`, context);
    pending.get(`/api/research/${id}`)(excerptRecord(id));
    await opening;
  }
  vm.runInContext('setExcerptSelection([2])', context);
  const status = element('#excerpt-export-status').textContent;
  assert.equal(element('#excerpt-export-download').disabled, false);
  pending.get('/api/research/A/excerpts/export')({ text: '过期的下载' });
  await downloading;
  assert.equal(context.downloadedBlob, undefined);
  assert.equal(element('#excerpt-export-status').textContent, status);
  assert.equal(element('#excerpt-result-order').value, '2');
  assert.equal(element('#excerpt-export-error').hidden, true);
});

test('摘录导出失败保留选择供重试，并兼容没有附件头的响应', async () => {
  const { context, element, pending, created } = harness();
  context.result = excerptRecord('A');
  vm.runInContext('renderResult(result); setExcerptSelection([2, 1])', context);
  const failed = element('#excerpt-export-download').onclick();
  pending.get('/api/research/A/excerpts/export')({ detail: '结果编号超出检索结果范围' }, { ok: false, status: 422 });
  await failed;
  assert.equal(element('#excerpt-export-error').hidden, false);
  assert.equal(element('#excerpt-export-error').textContent, '结果编号超出检索结果范围');
  assert.equal(element('#excerpt-export-download').disabled, false);
  assert.equal(element('#excerpt-result-order').value, '2,1');
  const retrying = element('#excerpt-export-download').onclick();
  pending.get('/api/research/A/excerpts/export')({ text: '阅读摘录' }, { headers: undefined });
  await retrying;
  assert.equal(created.at(-1).download, 'reading-excerpts-A.md');
  assert.equal(element('#excerpt-export-error').hidden, true);
});

test('cross-source project lookup uses its visible entry selections and rejects an empty scope', async () => {
  const { context, element, pending, requests } = harness();
  vm.runInContext("entries = [{ id: 'alpha', title: 'Alpha' }, { id: 'beta', title: 'Beta' }]; selectedEntries.clear(); selectedEntries.add('alpha')", context);
  vm.runInContext('renderCrossSourceEntryOptions()', context);
  const options = element('#cross-source-entry-options').children;
  assert.equal(options[0].children[0].checked, true);
  assert.equal(options[1].children[0].checked, false);

  options[0].children[0].checked = false;
  options[0].children[0].handlers.change();
  options[1].children[0].checked = true;
  options[1].children[0].handlers.change();
  element('#cross-source-query').value = 'term';
  element('#cross-source-scope').value = 'project';
  const searching = vm.runInContext('submitCrossSourceLookup()', context);
  const request = requests.get('/api/cross-source-lookup');
  assert.deepEqual(JSON.parse(request.body).entry_ids, ['beta']);
  pending.get('/api/cross-source-lookup')({ searched_document_count: 0, exact_matches: [], keyword_matches: [] });
  await searching;

  vm.runInContext('selectedEntries.clear()', context);
  const previousRequest = requests.get('/api/cross-source-lookup');
  await vm.runInContext('submitCrossSourceLookup()', context);
  assert.equal(requests.get('/api/cross-source-lookup'), previousRequest);
  assert.match(element('#cross-source-status').textContent, /至少选择一个项目入口/);
  assert.equal(element('#cross-source-results').children.length, 0);
});

test('cross-source results keep exact matches and keyword matches in separate groups', async () => {
  const { context, element, pending } = harness();
  element('#reading-dialog').dataset.documentId = 'origin';
  element('#cross-source-query').value = '证据链';
  const searching = vm.runInContext('submitCrossSourceLookup()', context);
  pending.get('/api/cross-source-lookup')({ searched_document_count: 2,
    exact_matches: [{ title: '精确来源', before: '前文', quote: '证据链', after: '后文' }],
    keyword_matches: [{ title: '关键词来源', before: '相关', quote: '证据', after: '说明' }] });
  await searching;

  const groups = element('#cross-source-results').children;
  assert.equal(groups.length, 2);
  assert.match(groups[0].children[0].textContent, /精确匹配/);
  assert.equal(groups[0].children[1].children[0].children[1].textContent, '原文精确匹配');
  assert.equal(groups[0].children[1].children[1].children[1].textContent, '证据链');
  assert.match(groups[1].children[0].textContent, /关键词检索/);
  assert.equal(groups[1].children[1].children[0].children[1].textContent, '关键词检索结果');
  assert.equal(groups[1].children[1].children[1].children[1].textContent, '证据');
});

test('cross-source empty results allow editing the query and searching again', async () => {
  const { context, element, pending, requests } = harness();
  element('#reading-dialog').dataset.documentId = 'origin';
  element('#cross-source-query').value = '没有命中';
  const first = vm.runInContext('submitCrossSourceLookup()', context);
  assert.equal(JSON.parse(requests.get('/api/cross-source-lookup').body).query, '没有命中');
  pending.get('/api/cross-source-lookup')({ searched_document_count: 1, exact_matches: [], keyword_matches: [] });
  await first;
  assert.match(element('#cross-source-results').children[0].textContent, /修改上方查询词再试/);

  element('#cross-source-query').value = '证据链';
  const second = vm.runInContext('submitCrossSourceLookup()', context);
  assert.equal(JSON.parse(requests.get('/api/cross-source-lookup').body).query, '证据链');
  pending.get('/api/cross-source-lookup')({ searched_document_count: 1,
    exact_matches: [{ title: '命中来源', before: '', quote: '证据链', after: '' }], keyword_matches: [] });
  await second;
  assert.equal(element('#cross-source-results').children[0].children[1].children[0].children[0].textContent, '命中来源');
});

test('historical content is rendered as text and stale records cannot navigate from old entries', () => {
  const { context, element } = harness();
  context.result = { ...record('C'), answer: '<img src=x onerror=alert(1)>', evidence_status: 'stale', stale_citation_count: 1,
    entries: [{ id: 'journal', title: 'Journal', path: '/workspace/journal' }],
    citations: [{ title: '<script>bad()</script>', quote: '<b>literal</b>', version: 1, citation_id: 'a:v1:0', document_id: 'a', digest: '123456789012', stale: true, stale_reason: '文档已删除' }] };
  vm.runInContext('renderResult(result, true)', context);
  assert.equal(element('#answer').textContent, context.result.answer);
  assert.equal(element('#recommendations').children.length, 0);
  assert.match(element('#freshness').textContent, /过期/);
});

test('source passage reader selects the exact Unicode code-point span', async () => {
  const { context, element, pending } = harness();
  const opening = context.sourceMindmapWorkspace.openSource('source', {
    version: 1, start: 2, end: 4, citation_id: 'source:v1:1',
  });
  pending.get('/api/documents/source/versions/1')({
    title: 'Unicode source', version: 1, body: 'a😀BC\nnext',
  });
  await opening;
  assert.equal(element('#source-reader-body').value.slice(...element('#source-reader-body').selection), 'BC');
  assert.equal(element('#source-reader-meta').textContent, '版本 1 · 字符 2–4 · source:v1:1');
  assert.equal(element('#source-reader-dialog').open, true);
});

test('opening a saved excerpt returns to the exact highlighted source passage', async () => {
  const { context, element, pending } = harness();
  context.collection = { id: 'folder', name: '主题', excerpts: [{ id: 'excerpt', document_id: 'source',
    title: 'Unicode source', version: 2, start: 3, end: 7, quote: '目标摘录', note: '写作线索' }] };
  vm.runInContext('renderEvidenceCollection(collection)', context);
  const card = element('#evidence-collection-detail').children[1];
  const locate = card.children[2].children[2].children[3];
  const opening = locate.onclick();
  await tick();
  pending.get('/api/documents/source/versions')([{ version: 2 }]);
  pending.get('/api/reading-progress/source')({ document_id: 'source', current_paragraph_id: null,
    read_paragraph_ids: [], paragraph_count: 0, progress_percent: 0, updated_at: null });
  await tick();
  pending.get('/api/documents/source/versions/2')({ title: 'Unicode source', version: 2, body: 'AA🧭目标摘录ZZ' });
  await opening;
  const paragraph = element('#reading-body').children.find(child => child.dataset?.paragraphId === 'p0001');
  const highlighted = paragraph.children.find(child => child.tagName === 'mark');
  assert.equal(highlighted.textContent, '目标摘录');
  assert.equal(highlighted.scrolledIntoView, true);
  assert.match(element('#reading-status').textContent, /已定位/);
});

test('reopening the same reader flushes its visible position before loading saved progress', async () => {
  const { context, element, pending, requests } = harness();
  const reader = element('#reading-dialog'), body = element('#reading-body');
  reader.dataset.documentId = 'source';
  reader.dataset.progressEnabled = 'true';
  reader.dataset.trackProgress = 'true';
  vm.runInContext(`readingProgressStates.set('source', {
    currentParagraphId: 'p0001', readParagraphIds: new Set(), paragraphCount: 2,
    updatedAt: null, revision: 1, savedRevision: 0, savePromise: Promise.resolve(),
  })`, context);
  const previousFirst = context.document.createElement('span');
  previousFirst.dataset.paragraphId = 'p0001';
  previousFirst.rect = { top: 0, bottom: 5 };
  const previousSecond = context.document.createElement('span');
  previousSecond.dataset.paragraphId = 'p0002';
  previousSecond.rect = { top: 10, bottom: 20 };
  body.children = [previousFirst, previousSecond];

  const opening = vm.runInContext("openDocumentReader('source')", context);
  await tick();
  const progressUrl = '/api/reading-progress/source';
  assert.equal(requests.get(progressUrl).method, 'PATCH');
  assert.equal(JSON.parse(requests.get(progressUrl).body).current_paragraph_id, 'p0002');

  const saved = { document_id: 'source', current_paragraph_id: 'p0002', read_paragraph_ids: [], paragraph_count: 2, progress_percent: 0 };
  pending.get(progressUrl)(saved);
  await tick();
  assert.equal(requests.get(progressUrl).method, undefined);
  pending.get(progressUrl)(saved);
  await tick();
  pending.get('/api/documents/source/versions')([{ version: 1 }]);
  await tick();
  pending.get('/api/documents/source/versions/1')({ title: 'Source', version: 1, body: 'First paragraph.\n\nSecond paragraph.' });
  await opening;

  assert.match(element('#reading-status').textContent, /已恢复到 p0002/);
  assert.equal(body.children.find(child => child.dataset?.paragraphId === 'p0002').scrolledIntoView, true);
});

test('dropping files opens the import review with every filename', () => {
  const { context, element } = harness();
  const files = [{ name: 'alpha.md', size: 100 }, { name: 'beta.txt', size: 200 }];
  let prevented = false;
  element('#drop-zone').handlers.drop({ preventDefault() { prevented = true; }, dataTransfer: { files } });
  assert.equal(element('#import-dialog').open, true);
  assert.equal(element('#import-preview').children.length, 2);
  assert.match(element('#import-preview').children[0].textContent, /alpha.md/);
  assert.equal(vm.runInContext('pendingFiles.length', context), 2);
});


test('scope conflict evidence and hierarchical citation highlights render as text', () => {
  const { context, element } = harness();
  context.result = { ...record('D'), retrieval: { requested: 'fusion', bm25_candidates: 2, graph_candidates: 1 },
    conflicts: [{ subject: 'timeout', left: { title: 'A', version: 1, start: 0, end: 15, quote: 'timeout = 30 ms.' },
      right: { title: 'B', version: 1, start: 0, end: 15, quote: 'timeout = 60 ms.' } }],
    citations: [{ title: 'A', quote: 'timeout = 30 ms.', version: 1, citation_id: 'a:v1:0',
      document_id: 'a', digest: '123456789012', parent_quote: 'before timeout = 30 ms. after',
      parent_start: 0, start: 7, end: 23, channel_ranks: { bm25: 1, graph: 2 } }] };
  vm.runInContext('renderResult(result)', context);
  assert.match(element('#conflicts').children[0].children[0].textContent, /timeout/);
  assert.equal(element('#citations').children[0].children.find(child => child.tagName === 'blockquote').textContent, 'timeout = 30 ms.');
  assert.match(element('#retrieval-channels').children.map(item => item.textContent).join(' '), /图谱 1/);
});

test('research history is rendered as a branch tree', () => {
  const { context, element } = harness();
  vm.runInContext('renderHistory([{id:"root",query:"Root",created_at:"2026-01-01",mode:"local",status:"matched"}, {id:"child",parent_research_id:"root",query:"Child",created_at:"2026-01-02",mode:"local",status:"matched"}])', context);
  assert.equal(element('#history-list').children[0].tagName, 'ul');
  assert.equal(element('#history-list').children[0].children[0].children[0].children[0].textContent, 'Root');
  assert.equal(element('#history-list').children[0].children[0].children[1].children[0].children[0].children[0].textContent, 'Child');
});

test('reading trails restore the search view and continue at the next incomplete document', () => {
  const { context, element } = harness();
  for (const selector of ['#error', '#result', '#workspace']) element(selector).hidden = true;
  vm.runInContext('setScreen("trails"); setScreen("search")', context);
  assert.equal(element('#result').hidden, true);
  assert.equal(element('#welcome').hidden, false);

  context.trail = { title: 'Trail', steps: [
    { id: 'done', document_id: 'weekly-review', document_title: 'Weekly review', question: 'Finished?', completed: true },
    { id: 'next', document_id: 'learning-notes', document_title: 'Learning notes', question: 'Read next?', completed: false },
  ] };
  vm.runInContext('renderTrailDetail(trail)', context);
  const continueButton = element('#trail-detail').children[0].children[1].children[0];
  assert.equal(element('#trail-detail').children[0].children[1].children[1].textContent, '生成复习卡');
  continueButton.onclick();
  assert.equal(context.location.href, '/?document_id=learning-notes');
});

test('flashcard review reveals evidence, records confidence, and completes the queue', async () => {
  const { context, element, pending, requests } = harness();
  context.card = { id: 'card-1', prompt: 'What supports this answer?', answer: 'The source explains the idea.',
    passage: 'A useful card keeps the original source.', source_title: 'Learning notes',
    source_document_id: 'learning-notes', source_url: '/?document_id=learning-notes',
    trail_title: 'Study route', trail_item_url: '/?trail_id=route&step_id=step' };
  vm.runInContext('beginReview([card])', context);
  let review = element('#flashcard-review');
  review.children[2].onclick();
  review = element('#flashcard-review');
  assert.equal(review.children[3].textContent, context.card.answer);
  assert.equal(review.children[5].textContent, context.card.passage);
  assert.equal(review.children[6].children[0].href, context.card.source_url);
  assert.equal(review.children[6].children[1].href, context.card.trail_item_url);

  const submit = review.children[8].children[0].onclick();
  await tick();
  assert.equal(pending.has('/api/flashcards/card-1/review'), true);
  assert.equal(JSON.parse(requests.get('/api/flashcards/card-1/review').body).confidence, 'good');
  pending.get('/api/flashcards/card-1/review')({ ...context.card, repetitions: 1, last_confidence: 'good', mastered: true });
  await tick();
  pending.get('/api/flashcard-sets')([{ id: 'default', title: '默认卡片集', card_count: 1 }]);
  pending.get('/api/flashcards')([{ ...context.card, repetitions: 1, due_at: '2030-01-02T00:00:00Z' }]);
  pending.get('/api/flashcards/due')({ cards: [], due_count: 0, total_count: 1 });
  await submit;
  assert.match(element('#flashcard-review').children[0].textContent, /复习完成/);
  const nextReview = element('#flashcard-due-groups').children[0].children[1].children[0].children[2];
  assert.equal(nextReview.textContent, '尚未到期');
  assert.equal(nextReview.disabled, true);
});

const versions = [{ version: 4, title: 'Current' }, { version: 3, title: 'Interim' }, { version: 1, title: 'Original' }];
const tick = () => new Promise(resolve => setImmediate(resolve));

for (const [label, lines, expected] of [
  ['added and deleted lines', ['-old', '+new'], '-old\n+new'],
  ['empty comparison', [], '正文相同'],
  ['markup stays literal', ['+<b>new</b>'], '+<b>new</b>'],
]) {
  test(`version diff displays ${label}`, async () => {
    const { context, element, pending } = harness();
    const opening = vm.runInContext('openVersions("doc")', context);
    pending.get('/api/documents/doc/versions')(versions);
    await tick();
    assert.deepEqual(element('#version-before').children.map(item => item.value), ['4', '3', '1']);
    assert.equal(element('#version-before').value, '3');
    pending.get('/api/documents/doc/diff?before=3&after=4')({ diff: lines });
    await opening;
    assert.equal(element('#version-diff').textContent, expected);
  });
}

test('arbitrary comparison supersedes an in-flight version diff', async () => {
  const { context, element, pending } = harness();
  const opening = vm.runInContext('openVersions("doc")', context);
  pending.get('/api/documents/doc/versions')(versions);
  await tick();
  element('#version-before').value = '1';
  const arbitrary = element('#version-before').onchange();
  pending.get('/api/documents/doc/diff?before=1&after=4')({ diff: ['+arbitrary'] });
  await arbitrary;
  pending.get('/api/documents/doc/diff?before=3&after=4')({ diff: ['+late'] });
  await opening;
  assert.equal(element('#version-diff').textContent, '+arbitrary');
});

for (const [depth, status, disabled] of [[0, 'current', false], [3, 'none', false], [4, 'current', true], [2, 'stale', true]]) {
  test(`branch control at depth ${depth} with ${status} evidence`, () => {
    const { context, element } = harness();
    context.result = { ...record('R'), research_depth: depth, evidence_status: status };
    vm.runInContext('renderResult(result, true)', context);
    assert.equal(element('#continue-record').disabled, disabled);
  });
}

test('history renders sibling branches regardless of response order', async () => {
  const { context, element, pending } = harness();
  context.rows = ['right', 'root', 'left'].map(id => ({ ...record(id), id,
    parent_research_id: id === 'root' ? null : 'root' }));
  vm.runInContext('renderHistory(rows)', context);
  const siblings = element('#history-list').children[0].children[0].children[1].children;
  assert.deepEqual(siblings.map(li => li.children[0].children[0].textContent), ['right', 'left']);
  const opening = siblings[1].children[0].onclick();
  pending.get('/api/research/left')(record('left'));
  await opening;
  assert.equal(element('#answer').textContent, 'Answer left');
});

for (const [retrieval, labels] of [
  [{ bm25_candidates: 0 }, ['BM25 0']],
  [{ bm25_candidates: 4, dense_candidates: 2, graph_candidates: 5 }, ['BM25 4', '向量 2', '图谱 5']],
  [{ graph_candidates: 3 }, ['图谱 3']],
]) {
  test(`channel counts show ${labels.join(', ')}`, () => {
    const { context, element } = harness();
    context.retrieval = retrieval;
    vm.runInContext('renderChannels(retrieval)', context);
    assert.deepEqual(element('#retrieval-channels').children.map(el => el.textContent), labels);
  });
}

test('highlight maps code-point offsets across an emoji and shows route ranks', () => {
  const { context } = harness();
  context.citation = { title: 'A', quote: '被引', parent_quote: '🧭被引!后', parent_start: 20,
    start: 21, end: 23, channel_ranks: { dense: 2, graph: 1 } };
  const card = vm.runInContext('renderCitation(citation, 0)', context);
  const parts = card.children[2].children[1].children;
  assert.deepEqual(parts.map(el => [el.tagName, el.textContent]), [['span', '🧭'], ['mark', '被引'], ['span', '!后']]);
  assert.equal(card.children[3].textContent, 'dense #2 · graph #1');
});

test('relocated evidence shows version while a changed citation shows its diff', () => {
  const { context } = harness();
  const [relocated, stale] = vm.runInContext(`[
    renderCitation({title:'A',quote:'same',freshness:'relocated',current_version:3}, 0),
    renderCitation({title:'B',quote:'old',stale:true,stale_reason:'changed',diff:['-old','+new']}, 1)
  ]`, context);
  assert.match(relocated.children[2].textContent, /v3/);
  assert.equal(stale.children[2].textContent, '-old\n+new');
  assert.match(stale.className, /stale/);
});

test('evidence navigation focuses the right pane and a new search clears the old evidence', async () => {
  const { context, element, pending } = harness();
  context.result = { ...record('previous'), evidence_status: 'current',
    citations: [{ title: 'Source', quote: 'Saved sentence.', freshness: 'relocated', current_version: 2 }] };
  vm.runInContext('renderResult(result, true)', context);
  assert.match(element('#freshness').textContent, /1 条引文在更新后的文档中仍有效/);
  assert.equal(element('#show-evidence').hidden, false);
  assert.equal(element('#evidence-empty').hidden, true);
  element('#show-evidence').onclick();
  assert.equal(element('#evidence-title').focused, true);
  assert.equal(element('#evidence-title').scrolledIntoView, true);

  const searching = vm.runInContext('search(null)', context);
  assert.equal(element('#citations').children.length, 0);
  assert.equal(element('#show-evidence').hidden, true);
  assert.equal(element('#evidence-empty').hidden, false);
  pending.get('/api/search')(record('next'));
  await searching;
});

test('conflict cards preserve both versions, offsets, and literal quotes', () => {
  const { context, element } = harness();
  vm.runInContext(`renderConflicts([{subject:'budget',
    left:{title:'A',version:3,start:12,end:19,quote:'<b>low'},
    right:{title:'B',version:1,start:0,end:7,quote:'<b>high'}}])`, context);
  const card = element('#conflicts').children[0];
  assert.deepEqual(card.children.slice(1).map(el => el.textContent),
    ['A · v3 · 12–19', '<b>low', 'B · v1 · 0–7', '<b>high']);
  vm.runInContext('renderConflicts()', context);
  assert.equal(element('#conflicts').children.length, 0);
});

test('directory selection previews nested files and resets the picker', () => {
  const { element } = harness();
  const picker = element('#directory-input');
  picker.value = 'picked';
  picker.files = [{ name: 'note.md', webkitRelativePath: 'folder/nested/note.md', size: 40 },
    { name: 'guide.html', webkitRelativePath: 'folder/guide.html', size: 90 }];
  picker.onchange({ target: picker });
  assert.equal(picker.value, '');
  assert.equal(element('#import-dialog').open, true);
  assert.match(element('#import-preview').children[0].textContent, /note.md/);
  assert.match(element('#import-preview').children[1].textContent, /guide.html/);
});

test('offline pack button downloads only selected saved documents from the pack route', async () => {
  const { context, element, pending, requests, created } = harness();
  vm.runInContext("documents = [{ id: 'saved-a' }, { id: 'saved-b' }]; selectedDocs.add('saved-a'); selectedDocs.add('deleted-doc')", context);

  const downloading = element('#download-offline-pack').onclick();
  const request = requests.get('/api/offline-reading-pack');
  assert.equal(request.method, 'POST');
  assert.deepEqual(JSON.parse(request.body), { document_ids: ['saved-a'] });
  assert.equal(element('#download-offline-pack').disabled, true);

  const archive = { name: 'offline-pack.zip' };
  pending.get('/api/offline-reading-pack')(archive);
  await downloading;

  const link = created.at(-1);
  assert.equal(context.downloadedBlob, archive);
  assert.equal(link.download, '离线阅读包.zip');
  assert.equal(link.clicked, true);
  assert.equal(link.removed, true);
  assert.equal(context.revokedUrl, 'blob:offline-pack');
  assert.equal(element('#offline-pack-status').textContent, '已下载 1 篇资料。');
  assert.equal(element('#download-offline-pack').disabled, false);
});
