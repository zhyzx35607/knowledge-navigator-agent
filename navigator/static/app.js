const $ = (selector) => document.querySelector(selector);
let documents = [], entries = [], collections = [], sourceFavorites = [], editing = null, pendingFiles = [];
let sourceComparisons = [], activeSourceComparison = null;
const sourceComparisonHighlights = new Map(), sourceComparisonSaveQueues = new Map();
const favoriteOperations = new Set();
let activeRecord = null, resolveConfirmation = null, continuationParentId = null, searchRevision = 0;
let versionRevision = 0;
let viewRevision = 0, libraryRevision = 0, historyRevision = 0, editorRevision = 0;
let trails = [], trailDraft = [], editingTrailId = null, trailRevision = 0, searchScreenState = null;
let flashcards = [], dueFlashcards = [], flashcardStats = null, flashcardSets = [], editingFlashcardId = null, flashcardRevision = 0;
let flashcardSetCreateTarget = '#review-card-set';
let reviewQueue = [], reviewPosition = 0, reviewRevealed = false;
let quoteBoards = [], activeQuoteBoardId = null, quoteBoardRevision = 0, quoteToSave = null, quoteSaveButton = null;
let evidenceCollections = [], activeEvidenceCollectionId = null, evidenceCollectionRevision = 0, excerptToSave = null;
let readingNotes = [], readingNotesRevision = 0, readingNotesSearchTimer = null;
let readingGlossaryEntries = [], readingGlossaryRevision = 0, readingGlossarySearchTimer = null;
let readingGlossaryDraftSource = null, readingGlossaryDraftTitle = '', editingReadingGlossary = null;
const readingNoteSources = new Map();
const selectedSummaryNoteIds = new Set();
let readingSummaries = [], activeReadingSummary = null;
let readingProgressByDocument = new Map();
let queueItems = [];
let readingHistoryItems = [];
let readingHistoryRevision = 0;
let readingExportSources = [];
let readingExportSourcesRevision = 0;
let crossSourceLookupState = { origin: null, revision: 0 };
let bilingualState = { documentId: null, targetLanguage: 'Chinese', data: null, selected: new Set(), drafts: new Map(), revision: 0 };
const selectedDocs = new Set(), selectedEntries = new Set();
async function api(path, options = {}) {
  const response = await fetch(path, { ...options, headers: { 'Content-Type': 'application/json', ...options.headers } });
  if (response.status === 204) return null;
  const body = await response.json();
  if (!response.ok) {
    const error = new Error(typeof body.detail === 'string' ? body.detail : body.detail?.message || body.detail?.answer || '请求数据无效，请检查输入。');
    error.status = response.status; error.record = body.detail?.research_id ? body.detail : null; throw error;
  }
  return body;
}
function node(tag, text, className) { const el = document.createElement(tag); if (text) el.textContent = text; if (className) el.className = className; return el; }
function showError(error, selector = '#error') { $(selector).textContent = error.message; $(selector).hidden = false; }
function confirmAction(message, action = '确认打开') {
  if (resolveConfirmation) return Promise.resolve(false);
  $('#confirm-message').textContent = message; $('#confirm-action').textContent = action;
  $('#confirm-dialog').returnValue = 'cancel'; $('#confirm-dialog').showModal();
  return new Promise(resolve => { resolveConfirmation = resolve; });
}
$('#confirm-dialog').addEventListener('close', () => {
  if (resolveConfirmation) resolveConfirmation($('#confirm-dialog').returnValue === 'confirmed');
  resolveConfirmation = null;
});
function checkbox(id, title, selected, onChange) {
  const label = node('label'), input = document.createElement('input'); input.type = 'checkbox'; input.value = id; input.checked = selected;
  input.addEventListener('change', () => onChange(input.checked)); label.append(input, node('span', title)); return label;
}
function visibleDocuments() {
  const filter = $('#collection-filter').value;
  return filter === 'all' ? documents : documents.filter(doc => (doc.collection_id || 'unfiled') === filter);
}
function visibleReadingDocuments() {
  const filter = $('#reading-progress-filter').value;
  return filter === 'unread'
    ? visibleDocuments().filter(doc => (readingProgressByDocument.get(doc.id)?.progress_percent || 0) < 100)
    : visibleDocuments();
}
function readingLocation(doc, progress) {
  const match = /^p(\d+)$/.exec(progress.current_paragraph_id || '');
  if (!match) return { label: '尚未记录位置', detail: '' };
  const paragraphNumber = Number(match[1]);
  const paragraph = (doc.body || '').split(/\r?\n(?:[ \t]*\r?\n)+/).filter(text => text.trim())[paragraphNumber - 1] || '';
  const detail = paragraph.replace(/\s+/g, ' ').trim();
  return { label: `第 ${paragraphNumber} 段`, detail };
}
function updateOfflinePackButton() {
  const button = $('#download-offline-pack');
  button.textContent = `打包已选资料（${selectedDocs.size}）`;
  button.disabled = selectedDocs.size === 0;
}
function renderReaderFavoriteButton() {
  const button = $('#reading-favorite');
  const documentId = $('#reading-dialog').dataset.documentId;
  const isFavorite = sourceFavorites.some(item => item.document_id === documentId);
  button.textContent = isFavorite ? '取消收藏' : '收藏来源';
  button.setAttribute('aria-pressed', String(isFavorite));
  button.disabled = !documentId || favoriteOperations.has(documentId);
}
function renderSourceFavorites() {
  const list = $('#source-favorites-list');
  if (!list) return;
  const query = $('#source-favorites-search').value.trim().toLocaleLowerCase('zh-CN');
  const matches = sourceFavorites.filter(item =>
    !query || `${item.title} ${item.document_id}`.toLocaleLowerCase('zh-CN').includes(query));
  list.replaceChildren();
  if (!matches.length) {
    list.append(node('p', sourceFavorites.length
      ? '没有匹配的收藏来源。' : '还没有收藏来源。可在来源列表或阅读器中收藏资料。', 'source-favorites-empty'));
    return;
  }
  for (const item of matches) {
    const card = node('article', '', 'source-favorite-card');
    const heading = node('div', '', 'source-favorite-heading');
    const open = node('button', item.title || item.document_id, 'source-favorite-open');
    open.type = 'button';
    open.onclick = () => openDocumentReader(item.document_id);
    const remove = node('button', '移除', 'danger');
    remove.type = 'button';
    remove.setAttribute('aria-label', `移除收藏：${item.title || item.document_id}`);
    remove.disabled = favoriteOperations.has(item.document_id);
    remove.onclick = () => toggleSourceFavorite(item.document_id);
    heading.append(open, remove);
    card.append(heading, node('p', `来源 ID：${item.document_id}`, 'source-favorite-meta'));
    list.append(card);
  }
}
async function loadSourceFavorites() {
  sourceFavorites = await api('/api/favorites');
  renderLibrary();
  renderSourceFavorites();
  renderReaderFavoriteButton();
}
async function toggleSourceFavorite(documentId) {
  if (!documentId || favoriteOperations.has(documentId)) return;
  favoriteOperations.add(documentId);
  renderReaderFavoriteButton();
  renderLibrary();
  renderSourceFavorites();
  try {
    const isFavorite = sourceFavorites.some(item => item.document_id === documentId);
    if (isFavorite) await api(`/api/favorites/${encodeURIComponent(documentId)}`, { method: 'DELETE' });
    else await api('/api/favorites', { method: 'POST', body: JSON.stringify({ document_id: documentId }) });
    await loadSourceFavorites();
    $('#source-favorites-error').hidden = true;
  } catch (error) {
    const errorSelector = $('#reading-dialog').open ? '#reading-error'
      : ($('#source-favorites-screen').hidden ? '#error' : '#source-favorites-error');
    showError(error, errorSelector);
  } finally {
    favoriteOperations.delete(documentId);
    renderLibrary();
    renderSourceFavorites();
    renderReaderFavoriteButton();
  }
}
function sourceComparisonPassageUrl(documentId, excerpt = null) {
  const params = new URLSearchParams({ document_id: documentId, read: '1' });
  if (excerpt && Number.isInteger(excerpt.version) && Number.isInteger(excerpt.start) && Number.isInteger(excerpt.end)) {
    params.set('version', String(excerpt.version));
    params.set('start', String(excerpt.start));
    params.set('end', String(excerpt.end));
  }
  return `/?${params.toString()}`;
}
function comparisonHighlightKey(excerpt) {
  const excerptId = excerpt?.excerpt_id || excerpt?.id;
  return excerpt?.notebook_id && excerptId ? `${excerpt.notebook_id}:${excerptId}` : '';
}
function setSourceComparisonStatus(message) {
  const status = $('#source-comparison-status');
  if (status) status.textContent = message;
}
function renderSourceComparisonList() {
  const list = $('#source-comparison-list');
  list.replaceChildren();
  if (!sourceComparisons.length) {
    list.append(node('p', '还没有对照表。先在知识导航中勾选至少两份资料，再创建一张表。', 'muted compact'));
    return;
  }
  for (const comparison of sourceComparisons) {
    const button = node('button', '', activeSourceComparison?.id === comparison.id ? 'active' : '');
    button.type = 'button';
    button.append(node('strong', comparison.title || '未命名对照表'));
    button.append(node('span', `${comparison.source_count} 份资料 · ${comparison.dimension_count} 个维度`, 'muted compact'));
    button.onclick = () => openSourceComparison(comparison.id).catch(error => showError(error, '#source-comparison-error'));
    list.append(button);
  }
}
async function loadSourceComparisonList() {
  sourceComparisons = await api('/api/source-comparisons');
  renderSourceComparisonList();
  return sourceComparisons;
}
function updateSourceComparisonCellEvidence(view, cell, source) {
  const evidence = view.querySelector('.source-comparison-evidence');
  evidence.replaceChildren();
  if (cell.excerpt?.quote) {
    evidence.append(node('blockquote', cell.excerpt.quote));
    const link = node('a', `回到摘录位置 · ${cell.excerpt.title || source.title}`);
    link.href = cell.excerpt.source_url || sourceComparisonPassageUrl(source.document_id, cell.excerpt);
    evidence.append(link);
  }
}
function saveSourceComparisonCell(comparisonId, dimensionId, source, fields, view) {
  const key = `${comparisonId}:${dimensionId}:${source.document_id}`;
  const previous = sourceComparisonSaveQueues.get(key) || Promise.resolve();
  setSourceComparisonStatus('正在保存单元格…');
  const saving = previous.catch(() => {}).then(() => api(
    `/api/source-comparisons/${encodeURIComponent(comparisonId)}/cells/${encodeURIComponent(dimensionId)}/${encodeURIComponent(source.document_id)}`,
    { method: 'PATCH', body: JSON.stringify(fields) },
  ));
  sourceComparisonSaveQueues.set(key, saving);
  return saving.then(cell => {
    if (activeSourceComparison?.id === comparisonId) {
      const dimension = activeSourceComparison.dimensions.find(item => item.id === dimensionId);
      if (dimension) dimension.cells[source.document_id] = cell;
      updateSourceComparisonCellEvidence(view, cell, source);
    }
    setSourceComparisonStatus('已保存');
    return cell;
  }).catch(error => {
    setSourceComparisonStatus('保存失败');
    showError(error, '#source-comparison-error');
    throw error;
  }).finally(() => {
    if (sourceComparisonSaveQueues.get(key) === saving) sourceComparisonSaveQueues.delete(key);
  });
}
function renderSourceComparisonCell(comparison, dimension, source) {
  const cell = dimension.cells[source.document_id] || { text: '', excerpt: null };
  const view = node('div', '', 'source-comparison-source');
  const textarea = document.createElement('textarea');
  textarea.className = 'source-comparison-cell';
  textarea.rows = 4;
  textarea.maxLength = 8000;
  textarea.value = cell.text || '';
  textarea.placeholder = '填写你的摘要或判断…';
  const openSource = node('a', `打开资料：${source.title || source.document_id}`);
  openSource.href = source.source_url || sourceComparisonPassageUrl(source.document_id);
  view.append(textarea, openSource);
  const evidence = node('div', '', 'source-comparison-evidence');
  view.append(evidence);
  updateSourceComparisonCellEvidence(view, cell, source);

  let saveTimer = null;
  const persistText = () => saveSourceComparisonCell(comparison.id, dimension.id, source,
    { text: textarea.value }, view).catch(() => {});
  textarea.oninput = () => {
    clearTimeout(saveTimer);
    setSourceComparisonStatus('有未保存的修改…');
    saveTimer = setTimeout(persistText, 450);
  };
  textarea.onblur = () => {
    if (saveTimer) { clearTimeout(saveTimer); saveTimer = null; persistText(); }
  };

  const picker = document.createElement('select');
  picker.className = 'source-comparison-excerpt-picker';
  picker.setAttribute('aria-label', `为“${source.title}”选择高亮摘录`);
  const empty = node('option', '选择此资料的已有高亮（可选）'); empty.value = ''; picker.append(empty);
  const highlights = sourceComparisonHighlights.get(source.document_id) || [];
  for (const excerpt of highlights) {
    const option = node('option', `${excerpt.notebook_name ? `${excerpt.notebook_name} · ` : ''}${excerpt.title || '高亮摘录'}：“${excerpt.quote.slice(0, 50)}${excerpt.quote.length > 50 ? '…' : ''}”`);
    option.value = comparisonHighlightKey(excerpt);
    picker.append(option);
  }
  const selectedKey = comparisonHighlightKey(cell.excerpt);
  if (selectedKey && !highlights.some(excerpt => comparisonHighlightKey(excerpt) === selectedKey)) {
    const option = node('option', `当前摘录：“${(cell.excerpt.quote || '').slice(0, 50)}”`);
    option.value = selectedKey;
    picker.append(option);
  }
  picker.value = selectedKey;
  picker.onchange = () => {
    const excerpt = highlights.find(item => comparisonHighlightKey(item) === picker.value)
      || (selectedKey === picker.value ? cell.excerpt : null);
    saveSourceComparisonCell(comparison.id, dimension.id, source,
      { text: textarea.value, excerpt: excerpt ? {
        notebook_id: excerpt.notebook_id, excerpt_id: excerpt.id || excerpt.excerpt_id,
        document_id: source.document_id,
      } : null }, view).then(saved => { cell.excerpt = saved.excerpt; }).catch(() => {});
  };
  view.append(picker);
  return view;
}
function renderSourceComparisonTable(comparison) {
  const table = $('#source-comparison-table');
  const head = document.createElement('thead'), headRow = document.createElement('tr');
  headRow.append(node('th', '比较维度'));
  for (const source of comparison.sources) {
    const th = document.createElement('th');
    const link = node('a', source.title || source.document_id);
    link.href = source.source_url || sourceComparisonPassageUrl(source.document_id);
    th.append(link);
    headRow.append(th);
  }
  head.append(headRow);
  const body = document.createElement('tbody');
  for (let index = 0; index < comparison.dimensions.length; index += 1) {
    const dimension = comparison.dimensions[index];
    const row = node('tr', '', 'source-comparison-dimension-row');
    const label = document.createElement('th'), controls = node('div');
    const name = document.createElement('input');
    name.value = dimension.name;
    name.maxLength = 80;
    name.setAttribute('aria-label', '比较维度名称');
    name.onchange = async () => {
      const updatedName = name.value.trim();
      if (!updatedName || updatedName === dimension.name) { name.value = dimension.name; return; }
      try {
        const updated = await api(`/api/source-comparisons/${encodeURIComponent(comparison.id)}/dimensions/${encodeURIComponent(dimension.id)}`, {
          method: 'PATCH', body: JSON.stringify({ name: updatedName }),
        });
        activeSourceComparison = updated;
        await loadSourceComparisonList();
        renderSourceComparisonEditor(updated);
        setSourceComparisonStatus('维度名称已保存');
      } catch (error) { name.value = dimension.name; showError(error, '#source-comparison-error'); }
    };
    controls.append(name);
    const move = (offset, labelText) => {
      const button = node('button', labelText); button.type = 'button';
      button.disabled = index + offset < 0 || index + offset >= comparison.dimensions.length;
      button.setAttribute('aria-label', `${labelText}“${dimension.name}”`);
      button.onclick = async () => {
        const ids = comparison.dimensions.map(item => item.id);
        const target = index + offset;
        [ids[index], ids[target]] = [ids[target], ids[index]];
        try {
          activeSourceComparison = await api(`/api/source-comparisons/${encodeURIComponent(comparison.id)}/dimensions/order`, {
            method: 'PUT', body: JSON.stringify({ dimension_ids: ids }),
          });
          await loadSourceComparisonList();
          renderSourceComparisonEditor(activeSourceComparison);
          setSourceComparisonStatus('维度顺序已保存');
        } catch (error) { showError(error, '#source-comparison-error'); }
      };
      return button;
    };
    controls.append(move(-1, '↑'), move(1, '↓'));
    label.append(controls);
    row.append(label);
    for (const source of comparison.sources) {
      const td = document.createElement('td');
      td.append(renderSourceComparisonCell(comparison, dimension, source));
      row.append(td);
    }
    body.append(row);
  }
  table.replaceChildren(head, body);
}
function renderSourceComparisonEditor(comparison) {
  activeSourceComparison = comparison;
  $('#source-comparison-empty').hidden = true;
  $('#source-comparison-detail').hidden = false;
  const title = $('#source-comparison-title');
  title.value = comparison.title;
  renderSourceComparisonTable(comparison);
  renderSourceComparisonList();
}
async function openSourceComparison(comparisonId) {
  setScreen('source-comparisons');
  $('#source-comparison-error').hidden = true;
  const comparison = await api(`/api/source-comparisons/${encodeURIComponent(comparisonId)}`);
  sourceComparisonHighlights.clear();
  await Promise.all(comparison.sources.map(async source => {
    sourceComparisonHighlights.set(source.document_id, await api(`/api/source-comparisons/highlights?document_id=${encodeURIComponent(source.document_id)}`));
  }));
  renderSourceComparisonEditor(comparison);
  setSourceComparisonStatus('');
  const url = new URL(location.href);
  url.search = '';
  url.searchParams.set('source_comparison_id', comparison.id);
  history.replaceState(null, '', `${url.pathname}?${url.searchParams.toString()}${url.hash}`);
  return comparison;
}
async function createSourceComparison() {
  setScreen('source-comparisons');
  const documentIds = [...selectedDocs].filter(id => documents.some(document => document.id === id));
  if (documentIds.length < 2) {
    showError(new Error('请先在知识导航的资料列表中勾选至少两份资料。'), '#source-comparison-error');
    return;
  }
  $('#source-comparison-error').hidden = true;
  const buttons = [$('#create-source-comparison'), $('#source-comparison-new')];
  buttons.forEach(button => { if (button) button.disabled = true; });
  try {
    const comparison = await api('/api/source-comparisons', {
      method: 'POST', body: JSON.stringify({ title: '', document_ids: documentIds, dimensions: ['结论', '数据', '风险'] }),
    });
    await loadSourceComparisonList();
    await openSourceComparison(comparison.id);
  } catch (error) { showError(error, '#source-comparison-error'); }
  finally { buttons.forEach(button => { if (button) button.disabled = false; }); }
}
function collectionOptions(select, value = '', includeAll = false) {
  const options = [];
  if (includeAll) { const option = node('option', '全部资料'); option.value = 'all'; options.push(option); }
  const unfiled = node('option', '未归档'); unfiled.value = includeAll ? 'unfiled' : ''; options.push(unfiled);
  for (const item of collections) { const option = node('option', `${item.name} (${item.document_count})`); option.value = item.id; options.push(option); }
  select.replaceChildren(...options); select.value = options.some(option => option.value === value) ? value : (includeAll ? 'all' : '');
}
function renderLibrary() {
  $('#documents').replaceChildren();
  const visible = visibleReadingDocuments();
  const groups = $('#collection-filter').value === 'all'
    ? [...collections, { id: 'unfiled', name: '未归档' }] : [];
  const parents = new Map();
  for (const group of groups) {
    const wrapper = node('details', '', 'document-group');
    wrapper.open = true;
    wrapper.append(node('summary', group.name));
    parents.set(group.id, wrapper);
    $('#documents').append(wrapper);
  }
  for (const doc of visible) {
    const row = node('div', '', 'document-row');
    row.append(checkbox(doc.id, doc.title, selectedDocs.has(doc.id), value => {
      if (value) selectedDocs.add(doc.id); else selectedDocs.delete(doc.id);
      updateOfflinePackButton();
    }));
    const edit = node('button', '编辑', 'edit-doc');
    edit.setAttribute('aria-label', `编辑 ${doc.title}`);
    edit.onclick = () => openEditor(doc);
    const versions = node('button', '版本', 'edit-doc');
    versions.setAttribute('aria-label', `${doc.title} 版本比较`);
    versions.onclick = () => openVersions(doc.id);
    const bilingual = node('button', '双语阅读', 'edit-doc');
    bilingual.setAttribute('aria-label', `双语阅读 ${doc.title}`);
    bilingual.onclick = () => openBilingualReader(doc.id);
    const read = node('button', '阅读', 'edit-doc');
    read.setAttribute('aria-label', `阅读 ${doc.title}`);
    read.onclick = () => openDocumentReader(doc.id);
    const isFavorite = sourceFavorites.some(item => item.document_id === doc.id);
    const favorite = node('button', isFavorite ? '取消收藏' : '收藏', 'edit-doc');
    favorite.setAttribute('aria-label', `${isFavorite ? '取消收藏' : '收藏'} ${doc.title}`);
    favorite.disabled = favoriteOperations.has(doc.id);
    favorite.onclick = () => toggleSourceFavorite(doc.id);
    const enqueue = node('button', '加入队列', 'edit-doc');
    enqueue.setAttribute('aria-label', `将 ${doc.title} 加入阅读队列`);
    enqueue.onclick = () => openQueueEnqueue(doc);
    row.append(edit, versions, bilingual, read, favorite, enqueue);
    const progress = readingProgressByDocument.get(doc.id) || { progress_percent: 0, current_paragraph_id: null };
    const progressRow = node('div', '', 'document-progress');
    progressRow.dataset.documentId = doc.id;
    const location = readingLocation(doc, progress);
    const progressLabel = node('span', `已读 ${progress.progress_percent}% · 最近位置 ${location.label}`);
    if (location.detail) progressLabel.title = location.detail;
    const progressBar = node('span', '', 'document-progress-bar');
    progressBar.setAttribute('role', 'progressbar');
    progressBar.setAttribute('aria-label', `${doc.title} 阅读进度`);
    progressBar.setAttribute('aria-valuemin', '0');
    progressBar.setAttribute('aria-valuemax', '100');
    progressBar.setAttribute('aria-valuenow', String(progress.progress_percent));
    const progressFill = node('span');
    progressFill.style.width = `${progress.progress_percent}%`;
    progressBar.append(progressFill);
    progressRow.append(progressLabel, progressBar);
    row.append(progressRow);
    (parents.get(doc.collection_id || 'unfiled') || $('#documents')).append(row);
  }
  if (!visible.length) {
    const emptyMessage = $('#reading-progress-filter').value === 'unread'
      ? '没有未读资料。' : '集合中还没有资料，可导入文件或点击 ＋ 添加。';
    $('#documents').append(node('p', emptyMessage, 'muted compact'));
  }
  $('#entries').replaceChildren();
  for (const entry of entries) $('#entries').append(checkbox(entry.id, entry.title, selectedEntries.has(entry.id), value => value ? selectedEntries.add(entry.id) : selectedEntries.delete(entry.id)));
  $('#document-count').textContent = `${documents.length} 份文档 · ${collections.length} 个集合`;
  updateOfflinePackButton();
}
window.addEventListener('reading-progress-updated', event => {
  const progress = event.detail;
  if (!progress?.document_id) return;
  readingProgressByDocument.set(progress.document_id, progress);
  renderLibrary();
  loadReadingHistory();
  if (!$('#reading-queue-screen').hidden && queueItems.some(item => item.document_id === progress.document_id)) {
    loadReadingQueue().catch(error => showError(error, '#queue-error'));
  }
});

function renderReadingHistory() {
  const list = $('#recent-reading-list');
  if (!list) return;
  renderReadingExportSources();
  list.replaceChildren();
  $('#reading-history-count').textContent = readingHistoryItems.length
    ? `${readingHistoryItems.length} 篇` : '';
  if (!readingHistoryItems.length) {
    list.append(node('p', '还没有最近阅读的资料。打开一篇资料后，它会显示在这里。', 'reading-history-empty'));
    return;
  }
  const dateFormatter = new Intl.DateTimeFormat('zh-CN', { dateStyle: 'medium', timeStyle: 'short' });
  for (const item of readingHistoryItems) {
    const card = node('article', '', 'reading-history-card');
    card.dataset.documentId = item.document_id;
    const heading = node('div', '', 'reading-history-heading');
    const open = node('button', item.title || item.document_id, 'reading-history-open');
    open.type = 'button';
    open.setAttribute('aria-label', `继续阅读：${item.title || item.document_id}`);
    open.onclick = () => openDocumentReader(item.document_id);
    const remove = node('button', '移除', 'reading-history-remove danger');
    remove.type = 'button';
    remove.setAttribute('aria-label', `从最近阅读中移除：${item.title || item.document_id}`);
    remove.onclick = () => removeReadingHistoryItem(item.document_id, remove);
    heading.append(open, remove);
    const time = node('time', `最后阅读：${dateFormatter.format(new Date(item.opened_at))}`, 'reading-history-time');
    time.dateTime = item.opened_at;
    const position = item.paragraph_number
      ? `上次读到第 ${item.paragraph_number} 段（共 ${item.paragraph_count} 段）`
      : '尚未记录阅读位置';
    card.append(heading, time, node('p', position, 'reading-history-position'));
    list.append(card);
  }
}

function renderReadingExportSources() {
  const select = $('#reading-export-source-filter');
  const selectedDocumentId = select.value;
  select.replaceChildren(new Option('全部来源', ''));
  for (const item of readingExportSources) {
    const option = new Option(item.title || item.document_id, item.document_id);
    select.add(option);
  }
  if (readingExportSources.some(item => item.document_id === selectedDocumentId)) {
    select.value = selectedDocumentId;
  }
  updateReadingExportLink();
}

async function loadReadingExportSources() {
  const revision = ++readingExportSourcesRevision;
  try {
    const sources = await api('/api/reading-export/sources');
    if (revision !== readingExportSourcesRevision) return;
    readingExportSources = sources;
    renderReadingExportSources();
  } catch (error) {
    if (revision === readingExportSourcesRevision) showError(error, '#reading-history-error');
  }
}

function localDateBoundary(value, addDays = 0) {
  const [year, month, day] = value.split('-').map(Number);
  return new Date(year, month - 1, day + addDays).toISOString();
}

function updateReadingExportLink() {
  const params = new URLSearchParams();
  const fromDate = $('#reading-export-from-date').value;
  const toDate = $('#reading-export-to-date').value;
  const documentId = $('#reading-export-source-filter').value;
  if (fromDate) {
    params.set('from_date', fromDate);
    params.set('from_at', localDateBoundary(fromDate));
  }
  if (toDate) {
    params.set('to_date', toDate);
    params.set('before_at', localDateBoundary(toDate, 1));
  }
  if (documentId) params.set('document_id', documentId);
  const query = params.toString();
  $('#reading-export-download').href = `/api/reading-export.md${query ? `?${query}` : ''}`;
}

async function loadReadingHistory() {
  const revision = ++readingHistoryRevision;
  try {
    const items = await api('/api/reading-history?limit=100');
    if (revision !== readingHistoryRevision) return;
    readingHistoryItems = items;
    renderReadingHistory();
    $('#reading-history-error').hidden = true;
  } catch (error) {
    if (revision === readingHistoryRevision) showError(error, '#reading-history-error');
  }
}

async function removeReadingHistoryItem(documentId, button) {
  button.disabled = true;
  try {
    await api(`/api/reading-history/${encodeURIComponent(documentId)}`, { method: 'DELETE' });
    await loadReadingHistory();
    await loadReadingExportSources();
  } catch (error) {
    showError(error, '#reading-history-error');
  } finally {
    button.disabled = false;
  }
}

async function loadLibrary(initial = false) {
  const revision = ++libraryRevision;
  const data = await Promise.all([api('/api/documents'), api('/api/entries'), api('/api/collections'), api('/api/reading-progress'), api('/api/favorites')]);
  if (revision !== libraryRevision) return;
  [documents, entries, collections, , sourceFavorites] = data;
  readingProgressByDocument = new Map(data[3].map(progress => [progress.document_id, progress]));
  collectionOptions($('#collection-filter'), $('#collection-filter').value || 'all', true);
  if (initial) { documents.forEach(doc => selectedDocs.add(doc.id)); entries.forEach(entry => selectedEntries.add(entry.id)); }
  const existing = new Set(documents.map(doc => doc.id)); for (const id of selectedDocs) if (!existing.has(id)) selectedDocs.delete(id);
  renderLibrary();
}

const queueStatusLabels = { queued: '待阅读', in_progress: '阅读中', snoozed: '稍后阅读', completed: '已读' };
function queueTitle(item) { return item.document_title || item.title || item.document_id; }
function queueField(labelText, name, tag, value, options = {}) {
  const label = node('label', labelText, 'queue-field');
  const input = document.createElement(tag);
  input.dataset.field = name;
  if (tag === 'select') {
    for (const [key, text] of options.choices || []) {
      const option = node('option', text); option.value = key; input.append(option);
    }
  }
  if (tag === 'textarea') input.rows = 3;
  if (options.type) input.type = options.type;
  if (options.min !== undefined) input.min = options.min;
  if (options.max !== undefined) input.max = options.max;
  if (options.maxLength) input.maxLength = options.maxLength;
  input.value = value ?? '';
  label.append(input);
  return label;
}
function renderQueueItems(items = queueItems) {
  const list = $('#queue-list');
  list.replaceChildren();
  $('#queue-reader').replaceChildren(node('p', '选择队列条目的“继续阅读”，即可在来源阅读器中继续；阅读进度会保存在队列中。', 'muted compact'));
  if (!items.length) {
    list.append(node('p', '队列中还没有资料。可从左侧已保存资料点击“加入队列”。', 'muted compact'));
    return;
  }
  for (const item of items) {
    const card = node('article', '', 'queue-item');
    card.dataset.documentId = item.document_id;
    const heading = node('div', '', 'queue-item-heading');
    const title = node('button', queueTitle(item), 'queue-open-title');
    title.type = 'button'; title.onclick = () => continueQueueItem(item, title);
    const status = node('span', queueStatusLabels[item.status] || item.status, `queue-status ${item.status || ''}`);
    heading.append(title, status);
    const meta = node('p', `优先级 ${item.priority} · ${item.estimated_minutes} 分钟${item.topic ? ` · ${item.topic}` : ''}${item.due_date ? ` · 截止 ${item.due_date}` : ''}`, 'queue-item-meta');
    const open = node('button', '继续阅读', 'entry-button');
    open.type = 'button'; open.onclick = () => continueQueueItem(item, open);
    const sourceLink = node('a', '查看原资料', 'queue-source-link');
    sourceLink.href = `/?document_id=${encodeURIComponent(item.document_id)}&read=1`;
    const progressPercent = Math.max(0, Math.min(100, Number(item.progress_percent) || 0));
    const progress = node('div', '', 'queue-item-progress');
    const progressLabel = node('span', `阅读进度 ${progressPercent}%`);
    const progressBar = node('span', '', 'queue-progress-bar');
    progressBar.setAttribute('role', 'progressbar');
    progressBar.setAttribute('aria-label', `${queueTitle(item)} 阅读进度`);
    progressBar.setAttribute('aria-valuemin', '0');
    progressBar.setAttribute('aria-valuemax', '100');
    progressBar.setAttribute('aria-valuenow', String(progressPercent));
    const progressFill = node('span');
    progressFill.style.width = `${progressPercent}%`;
    progressBar.append(progressFill);
    progress.append(progressLabel, progressBar);
    card.append(heading, meta, progress, open, sourceLink);

    const actions = node('div', '', 'queue-item-actions');
    const canReorder = $('#queue-sort').value === 'position'
      && !$('#queue-status-filter').value
      && !$('#queue-topic-filter').value.trim();
    if (canReorder) {
      const index = items.findIndex(row => row.document_id === item.document_id);
      const up = node('button', '上移', 'entry-button');
      up.type = 'button'; up.disabled = index <= 0;
      up.setAttribute('aria-label', `将 ${queueTitle(item)} 上移`);
      up.onclick = () => moveQueueItem(item.document_id, 'up', up);
      const down = node('button', '下移', 'entry-button');
      down.type = 'button'; down.disabled = index === items.length - 1;
      down.setAttribute('aria-label', `将 ${queueTitle(item)} 下移`);
      down.onclick = () => moveQueueItem(item.document_id, 'down', down);
      actions.append(up, down);
    }
    const remove = node('button', '移出队列', 'danger');
    remove.type = 'button';
    remove.onclick = () => removeQueueItem(item.document_id, remove);
    actions.append(remove);
    card.append(actions);

    const form = node('form', '', 'queue-edit-form');
    form.append(
      queueField('优先级', 'priority', 'select', String(item.priority ?? 3), { choices: [['1', '1 · 最高'], ['2', '2'], ['3', '3'], ['4', '4'], ['5', '5 · 最低']] }),
      queueField('状态', 'status', 'select', item.status || 'queued', { choices: [['queued', '待阅读'], ['in_progress', '阅读中'], ['snoozed', '稍后阅读'], ['completed', '已读']] }),
      queueField('主题', 'topic', 'input', item.topic || '', { maxLength: 120 }),
      queueField('截止日期', 'due_date', 'input', item.due_date || '', { type: 'date' }),
      queueField('预计阅读分钟', 'estimated_minutes', 'input', String(item.estimated_minutes ?? 20), { type: 'number', min: 1, max: 480 }),
      queueField('个人笔记', 'notes', 'textarea', item.notes || '', { maxLength: 4000 }),
    );
    const save = node('button', '保存安排', 'entry-button'); save.type = 'submit'; form.append(save);
    form.onsubmit = async event => {
      event.preventDefault(); save.disabled = true;
      const payload = Object.fromEntries([...form.querySelectorAll('[data-field]')].map(input => [input.dataset.field, input.value]));
      payload.priority = Number(payload.priority); payload.estimated_minutes = Number(payload.estimated_minutes);
      try { await api(`/api/reading-queue/${encodeURIComponent(item.document_id)}`, { method: 'PATCH', body: JSON.stringify(payload) }); await loadReadingQueue(); }
      catch (error) { showError(error, '#queue-error'); save.disabled = false; }
    };
    card.append(form);
    list.append(card);
  }
}
async function moveQueueItem(documentId, direction, button) {
  button.disabled = true;
  $('#queue-error').hidden = true;
  try {
    await api(`/api/reading-queue/${encodeURIComponent(documentId)}/move`, {
      method: 'POST', body: JSON.stringify({ direction }),
    });
    await loadReadingQueue();
  } catch (error) {
    showError(error, '#queue-error');
    button.disabled = false;
  }
}
async function removeQueueItem(documentId, button) {
  const item = queueItems.find(row => row.document_id === documentId);
  if (!await confirmAction(`将“${queueTitle(item || { document_id: documentId })}”移出阅读队列？`, '移出队列')) return;
  button.disabled = true;
  $('#queue-error').hidden = true;
  try {
    await api(`/api/reading-queue/${encodeURIComponent(documentId)}`, { method: 'DELETE' });
    await loadReadingQueue();
  } catch (error) {
    showError(error, '#queue-error');
    button.disabled = false;
  }
}
async function loadReadingQueue() {
  const params = new URLSearchParams();
  if ($('#queue-status-filter').value) params.set('status', $('#queue-status-filter').value);
  if ($('#queue-topic-filter').value.trim()) params.set('topic', $('#queue-topic-filter').value.trim());
  params.set('sort', $('#queue-sort').value);
  const data = await api(`/api/reading-queue?${params}`);
  queueItems = Array.isArray(data) ? data : (data.items || []);
  $('#queue-error').hidden = true;
  renderQueueItems();
}
function openQueueEnqueue(doc) {
  $('#queue-enqueue-title').textContent = doc.title;
  $('#queue-enqueue-form').reset();
  $('#queue-enqueue-id').value = doc.id;
  $('#queue-enqueue-priority').value = '3';
  $('#queue-enqueue-status').value = 'queued';
  $('#queue-enqueue-estimate').value = '20';
  $('#queue-enqueue-error').hidden = true;
  $('#queue-enqueue-dialog').showModal();
}
async function continueQueueItem(item, button) {
  const documentId = item.document_id;
  if (button) button.disabled = true;
  try {
    $('#queue-error').hidden = true;
    await api(`/api/reading-queue/${encodeURIComponent(documentId)}`, {
      method: 'PATCH', body: JSON.stringify({ status: 'in_progress' }),
    });
    await openDocumentReader(documentId);
    await loadReadingQueue();
  } catch (error) { showError(error, '#queue-error'); }
  finally { if (button) button.disabled = false; }
}
async function openVersions(id) {
  const revision = ++versionRevision;
  const path = `/api/documents/${encodeURIComponent(id)}`;
  const dialog = $('#version-dialog'), output = $('#version-diff');
  const before = $('#version-before'), after = $('#version-after');
  output.textContent = '载入版本…';
  before.replaceChildren(); after.replaceChildren();
  before.onchange = after.onchange = null;
  if (!dialog.open) dialog.showModal();
  try {
    const versions = await api(`${path}/versions`);
    if (revision !== versionRevision) return;
    for (const select of [before, after]) select.replaceChildren(...versions.map(item => {
      const option = node('option', `v${item.version} · ${item.title}`);
      option.value = String(item.version);
      return option;
    }));
    before.value = String((versions[1] || versions[0]).version);
    after.value = String(versions[0].version);
    let diffRevision = 0;
    const compare = async () => {
      const request = ++diffRevision;
      try {
        const diff = await api(`${path}/diff?before=${encodeURIComponent(before.value)}&after=${encodeURIComponent(after.value)}`);
        if (request === diffRevision && revision === versionRevision) output.textContent = diff.diff.join('\n') || '正文相同';
      } catch (error) {
        if (request === diffRevision && revision === versionRevision) output.textContent = error.message;
      }
    };
    before.onchange = after.onchange = compare;
    await compare();
  } catch (error) { if (revision === versionRevision) output.textContent = error.message; }
}

function bilingualDraftKey(paragraphId) {
  return `${bilingualState.documentId}\u0000${bilingualState.targetLanguage}\u0000${paragraphId}`;
}

function renderBilingualParagraphs() {
  const container = $('#bilingual-paragraphs');
  const paragraphs = bilingualState.data?.paragraphs || [];
  if (!paragraphs.length) {
    container.replaceChildren(node('p', '这份资料没有可翻译的段落。', 'muted compact'));
    return;
  }
  container.replaceChildren(...paragraphs.map(paragraph => {
    const article = node('article', '', 'bilingual-paragraph');
    article.dataset.paragraphId = paragraph.id;
    article.tabIndex = 0;
    const original = node('div', '', 'bilingual-original');
    const selection = node('label', '', 'bilingual-selection');
    const checkboxInput = document.createElement('input');
    checkboxInput.type = 'checkbox';
    checkboxInput.checked = bilingualState.selected.has(paragraph.id);
    checkboxInput.setAttribute('aria-label', `选择段落 ${paragraph.id}`);
    checkboxInput.onchange = () => {
      if (checkboxInput.checked) bilingualState.selected.add(paragraph.id);
      else bilingualState.selected.delete(paragraph.id);
      article.classList.toggle('selected', checkboxInput.checked);
    };
    article.classList.toggle('selected', checkboxInput.checked);
    selection.append(checkboxInput, node('span', paragraph.id));
    const originalText = node('p', paragraph.original, 'bilingual-original-text');
    originalText.dataset.paragraphId = paragraph.id;
    const saveExcerpt = node('button', '收藏选中文字', 'entry-button');
    saveExcerpt.type = 'button';
    saveExcerpt.onmousedown = event => event.preventDefault();
    saveExcerpt.onclick = () => saveBilingualSelection(originalText);
    original.append(selection, originalText, saveExcerpt);

    const translated = node('div', '', 'bilingual-translation');
    const draftKey = bilingualDraftKey(paragraph.id);
    const textarea = document.createElement('textarea');
    textarea.value = bilingualState.drafts.has(draftKey) ? bilingualState.drafts.get(draftKey) : (paragraph.translation || '');
    textarea.rows = Math.max(4, Math.min(12, textarea.value.split('\n').length + 2));
    textarea.setAttribute('aria-label', `段落 ${paragraph.id} 的译文，可编辑`);
    textarea.placeholder = '翻译后会显示在这里，也可以直接输入修订。';
    textarea.oninput = () => {
      bilingualState.drafts.set(draftKey, textarea.value);
      save.disabled = !textarea.value.trim();
      save.textContent = '保存修订';
    };
    const save = node('button', '保存修订', 'entry-button');
    save.type = 'button';
    save.disabled = !textarea.value.trim();
    save.onclick = () => saveBilingualCorrection(paragraph.id, textarea, save);
    translated.append(textarea, save);
    article.append(original, translated);
    article.addEventListener('focusin', () => {
      container.querySelectorAll('.bilingual-paragraph.current').forEach(item => item.classList.remove('current'));
      article.classList.add('current');
    });
    return article;
  }));
}

function updateBilingualLinks() {
  const language = encodeURIComponent(bilingualState.targetLanguage);
  const documentId = encodeURIComponent(bilingualState.documentId);
  $('#bilingual-export').href = `/api/bilingual/${documentId}/export.md?target_language=${language}`;
}

async function loadBilingualReader(documentId, targetLanguage) {
  const revision = ++bilingualState.revision;
  bilingualState.documentId = documentId;
  bilingualState.targetLanguage = targetLanguage;
  bilingualState.data = null;
  $('#bilingual-language').value = targetLanguage;
  $('#bilingual-title').textContent = documents.find(item => item.id === documentId)?.title || '双语阅读';
  $('#bilingual-status').textContent = '正在载入原文和已保存的译文…';
  $('#bilingual-paragraphs').replaceChildren();
  updateBilingualLinks();
  try {
    const data = await api(`/api/bilingual/${encodeURIComponent(documentId)}?target_language=${encodeURIComponent(targetLanguage)}`);
    if (revision !== bilingualState.revision) return;
    const source = await api(`/api/documents/${encodeURIComponent(documentId)}/versions/${encodeURIComponent(data.source_version)}`);
    if (revision !== bilingualState.revision) return;
    let sourceCursor = 0;
    for (const paragraph of data.paragraphs) {
      const start = source.body.indexOf(paragraph.original, sourceCursor);
      if (start >= 0) {
        paragraph.start = Array.from(source.body.slice(0, start)).length;
        sourceCursor = start + paragraph.original.length;
      }
    }
    bilingualState.data = data;
    $('#bilingual-title').textContent = data.title;
    $('#bilingual-source-meta').textContent = `版本 ${data.source_version} · ${data.paragraphs.length} 段 · ${targetLanguage}`;
    $('#bilingual-source-link').href = data.source_url || `/?document_id=${encodeURIComponent(documentId)}`;
    $('#bilingual-target-heading').textContent = `译文 · ${targetLanguage}`;
    $('#bilingual-status').textContent = data.paragraphs.some(item => item.translation)
      ? '已载入已保存的译文。原文保持只读。' : '选择段落后可翻译选中内容，也可翻译全文。';
    renderBilingualParagraphs();
  } catch (error) {
    if (revision !== bilingualState.revision) return;
    $('#bilingual-status').textContent = error.message;
  }
}

function openBilingualReader(documentId, targetLanguage = $('#bilingual-language').value || 'Chinese') {
  bilingualState.selected.clear();
  setScreen('bilingual');
  const params = new URLSearchParams({ document_id: documentId, bilingual: '1', target_language: targetLanguage });
  history.replaceState(null, '', `${location.pathname}?${params}`);
  loadBilingualReader(documentId, targetLanguage);
}

async function translateBilingual(paragraphIds = null) {
  if (!bilingualState.documentId || !bilingualState.data) return;
  if (paragraphIds && !paragraphIds.length) {
    $('#bilingual-status').textContent = '先选择要翻译的段落。';
    return;
  }
  const documentId = bilingualState.documentId;
  const targetLanguage = bilingualState.targetLanguage;
  const buttons = [$('#translate-all'), $('#translate-selected')];
  buttons.forEach(button => { button.disabled = true; });
  $('#bilingual-status').textContent = `正在通过已配置的翻译服务翻译${paragraphIds ? '所选段落' : '全文'}…`;
  try {
    const payload = { target_language: targetLanguage };
    if (paragraphIds) payload.paragraph_ids = paragraphIds;
    await api(`/api/bilingual/${encodeURIComponent(documentId)}/translate`, {
      method: 'POST', body: JSON.stringify(payload),
    });
    if (bilingualState.documentId === documentId && bilingualState.targetLanguage === targetLanguage) {
      await loadBilingualReader(documentId, targetLanguage);
      $('#bilingual-status').textContent = '翻译已保存，可继续修订译文。';
    }
  } catch (error) {
    if (bilingualState.documentId === documentId && bilingualState.targetLanguage === targetLanguage) {
      $('#bilingual-status').textContent = error.message;
    }
  } finally {
    buttons.forEach(button => { button.disabled = false; });
  }
}

async function saveBilingualCorrection(paragraphId, textarea, button) {
  const documentId = bilingualState.documentId;
  const targetLanguage = bilingualState.targetLanguage;
  const revision = bilingualState.revision;
  const translation = textarea.value.trim();
  if (!translation) return;
  button.disabled = true;
  button.textContent = '保存中…';
  try {
    await api(`/api/bilingual/${encodeURIComponent(documentId)}/paragraphs/${encodeURIComponent(paragraphId)}`, {
      method: 'PUT', body: JSON.stringify({ target_language: targetLanguage, translation }),
    });
    if (revision !== bilingualState.revision) return;
    const paragraph = bilingualState.data?.paragraphs.find(item => item.id === paragraphId);
    if (paragraph) paragraph.translation = translation;
    bilingualState.drafts.delete(bilingualDraftKey(paragraphId));
    button.textContent = '已保存';
    $('#bilingual-status').textContent = `段落 ${paragraphId} 的译文已保存。`;
  } catch (error) {
    if (revision === bilingualState.revision) {
      button.disabled = false;
      button.textContent = '重试保存';
      $('#bilingual-status').textContent = error.message;
    }
  }
}

$('#translate-all').onclick = () => translateBilingual();
$('#translate-selected').onclick = () => translateBilingual([...bilingualState.selected]);
$('#bilingual-language').onchange = () => {
  if (!bilingualState.documentId) return;
  bilingualState.targetLanguage = $('#bilingual-language').value;
  const params = new URLSearchParams({ document_id: bilingualState.documentId, bilingual: '1', target_language: bilingualState.targetLanguage });
  history.replaceState(null, '', `${location.pathname}?${params}`);
  loadBilingualReader(bilingualState.documentId, bilingualState.targetLanguage);
};
$('#close-bilingual').onclick = () => {
  bilingualState.revision++;
  history.replaceState(null, '', location.pathname);
  setScreen('search');
};

function comparisonKey() {
  return globalThis.crypto?.randomUUID?.() || `draft-${Date.now()}-${Math.random().toString(16).slice(2)}`;
}

function comparisonExcerpt(row, side, parent = comparisonState.active) {
  const excerpt = row[`${side}_excerpt`];
  return excerpt || (row[`${side}_quote`] ? {
    document_id: parent?.[`${side}_document_id`],
    title: parent?.[`${side}_title`],
    quote: row[`${side}_quote`], start: row[`${side}_start`], end: row[`${side}_end`],
    version: row[`${side}_version`],
  } : null);
}

function normalizeComparison(data) {
  const rows = (data.rows || []).map(row => ({
    ...row,
    _key: comparisonKey(),
    topic: row.topic || '',
    difference: row.difference || '',
    left_excerpt: comparisonExcerpt(row, 'left', data),
    right_excerpt: comparisonExcerpt(row, 'right', data),
  }));
  return { ...data, rows };
}

function renderComparisonList() {
  const list = $('#comparison-list');
  list.replaceChildren();
  if (!comparisonState.list.length) {
    list.append(node('p', '还没有保存的比较笔记。', 'muted compact'));
    return;
  }
  for (const comparison of comparisonState.list) {
    const button = node('button', '', 'comparison-list-item');
    button.type = 'button';
    button.id = `comparison-entry-${comparison.id}`;
    button.classList.toggle('active', comparisonState.active?.id === comparison.id);
    button.append(node('strong', comparison.title),
      node('small', `${comparison.left_title}  ↔  ${comparison.right_title}`),
      node('small', `${comparison.row_count || 0} 行比较笔记`));
    button.onclick = () => openComparison(comparison.id);
    list.append(button);
  }
}

async function loadComparisons() {
  const result = await api('/api/comparisons');
  comparisonState.list = Array.isArray(result) ? result : (result.comparisons || result.items || []);
  renderComparisonList();
}

async function loadComparisonSource(side, documentId, version = null) {
  const sideName = side === 'left' ? '左侧' : '右侧';
  const versions = await api(`/api/documents/${encodeURIComponent(documentId)}/versions`);
  const selectedVersion = Number(version || versions[0]?.version);
  if (!Number.isInteger(selectedVersion)) throw new Error(`${sideName}资料没有可阅读版本。`);
  const source = await api(`/api/documents/${encodeURIComponent(documentId)}/versions/${encodeURIComponent(selectedVersion)}`);
  comparisonState.sources[side] = source;
  $(`#comparison-${side}-title`).textContent = source.title;
  $(`#comparison-${side}-meta`).textContent = `版本 ${source.version} · ${Array.from(source.body).length} 字`;
  const body = $(`#comparison-${side}-body`);
  body.textContent = source.body;
  body.dataset.documentId = documentId;
  body.dataset.version = String(source.version);
  return source;
}

function updateComparisonExport() {
  const link = $('#comparison-export');
  if (!comparisonState.active?.id) {
    link.hidden = true;
    return;
  }
  link.href = `/api/comparisons/${encodeURIComponent(comparisonState.active.id)}/export.md`;
  link.hidden = false;
}

async function openComparison(comparisonId) {
  const revision = ++comparisonState.revision;
  setScreen('comparisons');
  $('#comparison-error').hidden = true;
  $('#comparison-detail').hidden = false;
  $('#comparison-empty').hidden = true;
  $('#comparison-status').textContent = '正在载入比较笔记和来源…';
  try {
    const data = await api(`/api/comparisons/${encodeURIComponent(comparisonId)}`);
    if (revision !== comparisonState.revision) return;
    if (!data) throw new Error('找不到这份比较笔记。');
    comparisonState.active = normalizeComparison(data);
    comparisonState.currentRowKey = comparisonState.active.rows[0]?._key || null;
    $('#comparison-name').value = comparisonState.active.title;
    updateComparisonExport();
    await Promise.all([
      loadComparisonSource('left', data.left_document_id, comparisonState.active.rows.find(row => row.left_excerpt)?.left_excerpt?.version),
      loadComparisonSource('right', data.right_document_id, comparisonState.active.rows.find(row => row.right_excerpt)?.right_excerpt?.version),
    ]);
    if (revision !== comparisonState.revision) return;
    renderComparisonRows();
    $('#comparison-status').textContent = '比较笔记已载入。选中一行后，可继续添加两侧摘录。';
    await loadComparisons();
    if (revision === comparisonState.revision) history.replaceState(null, '', `${location.pathname}?comparison_id=${encodeURIComponent(comparisonId)}`);
  } catch (error) {
    if (revision === comparisonState.revision) showError(error, '#comparison-error');
  }
}

async function createComparisonFromSelection() {
  const ids = [...selectedDocs].filter(id => documents.some(doc => doc.id === id));
  if (ids.length !== 2) {
    showError(new Error('请先在左侧资料列表中恰好勾选两份资料。'), '#comparison-error');
    setScreen('comparisons');
    $('#comparison-detail').hidden = true;
    $('#comparison-empty').hidden = false;
    return;
  }
  const [left, right] = ids.map(id => documents.find(doc => doc.id === id));
  try {
    const created = await api('/api/comparisons', {
      method: 'POST',
      body: JSON.stringify({
        title: `${Array.from(left.title).slice(0, 48).join('')} 与 ${Array.from(right.title).slice(0, 48).join('')} 比较`,
        left_document_id: left.id,
        right_document_id: right.id,
      }),
    });
    await openComparison(created.id);
  } catch (error) { showError(error, '#comparison-error'); }
}

function renderComparisonRows() {
  const container = $('#comparison-rows');
  const rows = comparisonState.active?.rows || [];
  container.replaceChildren();
  if (!rows.length) {
    container.append(node('p', '还没有比较行。点击“新增比较行”，围绕一个主题记录两份资料的说法。', 'muted compact'));
    return;
  }
  for (const row of rows) {
    const article = node('article', '', 'comparison-row');
    article.classList.toggle('active', row._key === comparisonState.currentRowKey);
    const top = node('div', '', 'comparison-row-top');
    const topicLabel = node('label', '比较主题', 'comparison-field');
    const topic = document.createElement('input');
    topic.type = 'text'; topic.maxLength = 200; topic.value = row.topic;
    topic.dataset.comparisonField = 'topic'; topic.placeholder = '例如：数据保留期限';
    topic.oninput = () => { row.topic = topic.value; };
    topicLabel.append(topic);
    const select = node('button', row._key === comparisonState.currentRowKey ? '当前行' : '设为当前行', 'edit-doc');
    select.type = 'button';
    select.onclick = () => { comparisonState.currentRowKey = row._key; renderComparisonRows(); };
    top.append(topicLabel, select);
    const excerpts = node('div', '', 'comparison-row-excerpts');
    for (const side of ['left', 'right']) {
      const excerpt = comparisonExcerpt(row, side);
      const panel = node('section', '', 'comparison-row-side');
      panel.append(node('h3', side === 'left' ? '左侧说法' : '右侧说法'));
      panel.append(node('blockquote', excerpt?.quote || '尚未添加摘录'));
      const back = node('button', side === 'left' ? '回到左侧原文' : '回到右侧原文', `entry-button comparison-return-${side}`);
      back.type = 'button'; back.disabled = !excerpt;
      back.onclick = () => returnToComparisonExcerpt(side, row);
      panel.append(back);
      excerpts.append(panel);
    }
    const differenceLabel = node('label', '差异说明', 'comparison-field');
    const difference = document.createElement('textarea');
    difference.rows = 3; difference.maxLength = 8000; difference.value = row.difference;
    difference.dataset.comparisonField = 'difference';
    difference.placeholder = '记录两份资料在条件、范围、时间或操作上的具体差别。';
    difference.oninput = () => { row.difference = difference.value; };
    differenceLabel.append(difference);
    article.append(top, excerpts, differenceLabel);
    container.append(article);
  }
}

function addComparisonRow() {
  if (!comparisonState.active) return;
  const row = { _key: comparisonKey(), topic: '', difference: '', left_excerpt: null, right_excerpt: null };
  comparisonState.active.rows.push(row);
  comparisonState.currentRowKey = row._key;
  renderComparisonRows();
  $('#comparison-rows').lastElementChild?.querySelector('[data-comparison-field="topic"]')?.focus();
  $('#comparison-status').textContent = '填写此行主题，再分别选中原文并加入当前行。';
}

function comparisonSelection(side) {
  const body = $(`#comparison-${side}-body`), selection = window.getSelection();
  if (!body || !selection || selection.isCollapsed || !selection.rangeCount) return null;
  const range = selection.getRangeAt(0);
  if (!body.contains(range.startContainer) || !body.contains(range.endContainer)) return null;
  const startRange = document.createRange();
  startRange.selectNodeContents(body);
  startRange.setEnd(range.startContainer, range.startOffset);
  const quote = selection.toString();
  const start = Array.from(startRange.toString()).length;
  const end = start + Array.from(quote).length;
  if (!quote || end <= start) return null;
  const source = comparisonState.sources[side];
  return {
    document_id: body.dataset.documentId,
    title: source.title,
    version: Number(body.dataset.version),
    start, end, quote,
  };
}

function addSelectedComparisonExcerpt(side) {
  if (!comparisonState.active) return;
  const row = comparisonState.active.rows.find(item => item._key === comparisonState.currentRowKey);
  if (!row) {
    $('#comparison-status').textContent = '请先新增比较行，或选择一行作为当前行。';
    return;
  }
  const excerpt = comparisonSelection(side);
  if (!excerpt) {
    $('#comparison-status').textContent = `请先在${side === 'left' ? '左' : '右'}侧正文中选中文字。`;
    return;
  }
  row[`${side}_excerpt`] = excerpt;
  renderComparisonRows();
  $('#comparison-status').textContent = `已将${side === 'left' ? '左' : '右'}侧摘录加入“${row.topic || '未命名主题'}”。`;
}

function selectComparisonRange(side, start, end) {
  const body = $(`#comparison-${side}-body`);
  const textNode = body.firstChild;
  if (!textNode || textNode.nodeType !== Node.TEXT_NODE) return;
  const characters = Array.from(textNode.textContent);
  if (!Number.isInteger(start) || !Number.isInteger(end) || start < 0 || end > characters.length || end <= start) return;
  const utf16Start = characters.slice(0, start).join('').length;
  const utf16End = characters.slice(0, end).join('').length;
  body.focus();
  const selection = window.getSelection();
  selection.removeAllRanges();
  selection.setBaseAndExtent(textNode, utf16Start, textNode, utf16End);
  const range = document.createRange();
  range.setStart(textNode, utf16Start); range.setEnd(textNode, utf16End);
  const rect = range.getBoundingClientRect(), bodyRect = body.getBoundingClientRect();
  body.scrollTop += rect.top - bodyRect.top - body.clientHeight / 2;
}

async function returnToComparisonExcerpt(side, row) {
  const excerpt = comparisonExcerpt(row, side);
  if (!excerpt) return;
  try {
    await openDocumentReader(excerpt.document_id, {
      version: Number(excerpt.version), start: Number(excerpt.start), end: Number(excerpt.end),
    });
    $('#comparison-status').textContent = `已在阅读器中打开${side === 'left' ? '左' : '右'}侧原文位置。`;
  } catch (error) { showError(error, '#comparison-error'); }
}

async function saveComparison() {
  if (!comparisonState.active) return;
  const title = $('#comparison-name').value.trim();
  const rows = comparisonState.active.rows;
  if (!title) { showError(new Error('请填写比较主题名称。'), '#comparison-error'); return; }
  if (rows.some(row => !row.topic.trim())) { showError(new Error('请为每一行填写比较主题。'), '#comparison-error'); return; }
  const button = $('#comparison-save'); button.disabled = true; button.textContent = '正在保存…';
  try {
    const payload = {
      title,
      rows: rows.map(row => {
        const item = { topic: row.topic.trim(), difference: row.difference.trim() };
        if (row.id) item.id = row.id;
        for (const side of ['left', 'right']) {
          const excerpt = row[`${side}_excerpt`];
          if (excerpt) item[`${side}_excerpt`] = excerpt;
        }
        return item;
      }),
    };
    const saved = await api(`/api/comparisons/${encodeURIComponent(comparisonState.active.id)}`, {
      method: 'PUT', body: JSON.stringify(payload),
    });
    comparisonState.active = normalizeComparison(saved);
    comparisonState.currentRowKey = comparisonState.active.rows[0]?._key || null;
    $('#comparison-name').value = comparisonState.active.title;
    renderComparisonRows(); updateComparisonExport(); await loadComparisons();
    $('#comparison-status').textContent = '比较笔记已保存。可以导出 Markdown，或稍后从列表重新打开。';
    $('#comparison-error').hidden = true;
  } catch (error) { showError(error, '#comparison-error'); }
  finally { button.disabled = false; button.textContent = '保存比较笔记'; }
}

function searchComparisonSource(side) {
  const query = $(`#comparison-${side}-search input`).value;
  const source = comparisonState.sources[side];
  if (!source || !query.trim()) return;
  const index = source.body.toLocaleLowerCase().indexOf(query.trim().toLocaleLowerCase());
  if (index < 0) {
    $('#comparison-status').textContent = `在${side === 'left' ? '左' : '右'}侧资料中没有找到“${query}”。`;
    return;
  }
  const start = Array.from(source.body.slice(0, index)).length;
  selectComparisonRange(side, start, start + Array.from(query.trim()).length);
  $('#comparison-status').textContent = `已定位到${side === 'left' ? '左' : '右'}侧的搜索结果，可继续选择原文。`;
}

if ($('#comparison-nav')) {
  $('#comparison-create-selected').onclick = createComparisonFromSelection;
  $('#comparison-create-button').onclick = createComparisonFromSelection;
  $('#comparison-nav').onclick = async () => {
    setScreen('comparisons');
    $('#comparison-error').hidden = true;
    try {
      await loadComparisons();
      const activeId = comparisonState.active?.id;
      if (activeId) await openComparison(activeId);
      else { $('#comparison-detail').hidden = true; $('#comparison-empty').hidden = false; }
    } catch (error) { showError(error, '#comparison-error'); }
  };
  $('#comparison-add-row').onclick = addComparisonRow;
  $('#comparison-save').onclick = saveComparison;
  $('#comparison-add-left').onmousedown = $('#comparison-add-right').onmousedown = event => event.preventDefault();
  $('#comparison-add-left').onclick = () => addSelectedComparisonExcerpt('left');
  $('#comparison-add-right').onclick = () => addSelectedComparisonExcerpt('right');
  $('#comparison-left-search').onsubmit = event => { event.preventDefault(); searchComparisonSource('left'); };
  $('#comparison-right-search').onsubmit = event => { event.preventDefault(); searchComparisonSource('right'); };
  $('#comparison-divider').oninput = event => {
    const leftWidth = Number(event.target.value), rightWidth = 100 - leftWidth;
    $('#comparison-readers').style.setProperty('--comparison-columns', `${leftWidth}fr 10px ${rightWidth}fr`);
    $('#comparison-width-label').textContent = `${leftWidth}% / ${rightWidth}%`;
  };
}

function renderConflicts(pairs = []) {
  $('#conflicts').replaceChildren(...pairs.map(pair => {
    const card = node('article', '', 'conflict-card');
    card.append(node('h3', `矛盾证据 · ${pair.subject}`));
    for (const item of [pair.left, pair.right]) {
      card.append(node('small', `${item.title} · v${item.version} · ${item.start}–${item.end}`),
                  node('blockquote', item.quote));
    }
    return card;
  }));
}

function renderChannels(retrieval = {}) {
  const channels = [['BM25', 'bm25_candidates'], ['向量', 'dense_candidates'], ['图谱', 'graph_candidates']];
  $('#retrieval-channels').replaceChildren(...channels.filter(([, key]) => key in retrieval).map(([label, key]) =>
    node('span', `${label} ${retrieval[key]}`, 'tag')));
}

function renderEvidence(citations = [], conflicts = []) {
  renderConflicts(conflicts);
  $('#citations').replaceChildren(...citations.map(renderCitation));
  const hasEvidence = citations.length > 0 || conflicts.length > 0;
  $('#evidence-empty').hidden = hasEvidence;
  $('#show-evidence').hidden = !hasEvidence;
}

$('#show-evidence').onclick = () => {
  const heading = $('#evidence-title');
  heading.focus({ preventScroll: true });
  heading.scrollIntoView({ block: 'nearest' });
};

function renderCitation(item, index) {
  const card = node('article', '', `citation${item.stale ? ' stale' : ''}`), head = node('header');
  head.append(node('span', `${index + 1}. ${item.title}`), node('small', `v${item.version}${item.stale ? ' · 已过期' : ''}`));
  card.append(head, node('blockquote', item.quote || item.body));
  if (item.parent_quote && Number.isInteger(item.start)) {
    const context = node('details', '', 'parent-evidence');
    const quote = node('blockquote');
    const chars = Array.from(item.parent_quote);
    const start = item.start - item.parent_start, end = item.end - item.parent_start;
    quote.append(node('span', chars.slice(0, start).join('')), node('mark', chars.slice(start, end).join('')),
                 node('span', chars.slice(end).join('')));
    context.append(node('summary', `原文上下文 · 字符 ${item.start}–${item.end}`), quote);
    card.append(context);
  }
  if (item.channel_ranks) card.append(node('small', Object.entries(item.channel_ranks)
    .map(([channel, rank]) => `${channel} #${rank}`).join(' · '), 'source-meta'));
  if (item.freshness === 'relocated') card.append(node('p', `文档已更新，引文仍有效 · v${item.current_version}`, 'freshness'));
  if (item.diff?.length) card.append(node('pre', item.diff.join('\n'), 'citation-diff'));
  if (item.stale) card.append(node('p', `${item.stale_reason}。这里保留的是研究当时的原文。`, 'stale-note'));
  if (item.citation_id) card.append(node('small', `来源 ${item.document_id} · ${item.citation_id} · SHA256 ${item.digest.slice(0, 12)}`, 'source-meta'));
  if (item.document_id && !item.stale && documents.some(doc => doc.id === item.document_id)) {
    const makeCard = node('button', '用这段引文制成闪卡', 'entry-button');
    makeCard.type = 'button'; makeCard.onclick = () => startFlashcardFromQuote(item);
    card.append(makeCard);
  }
  if (item.citation_id && item.document_id && !item.stale) {
    const save = node('button', '保存到引文板', 'entry-button');
    save.type = 'button'; save.onclick = () => openQuoteSave(item, save);
    card.append(save);
  }
  return card;
}

async function loadQuoteBoards() {
  const revision = ++quoteBoardRevision;
  const result = await api('/api/quote-boards');
  if (revision !== quoteBoardRevision) return quoteBoards;
  quoteBoards = result;
  if (!quoteBoards.some(board => board.id === activeQuoteBoardId)) activeQuoteBoardId = quoteBoards[0]?.id || null;
  renderQuoteBoardList();
  return quoteBoards;
}

function renderQuoteBoardList() {
  const list = $('#quote-board-list');
  if (!list) return;
  list.replaceChildren();
  if (!quoteBoards.length) {
    list.append(node('p', '还没有引文板。保存检索结果中的原文引句，或先创建一个主题。', 'muted compact'));
    return;
  }
  for (const board of quoteBoards) {
    const button = node('button', '', `quote-board-list-item${board.id === activeQuoteBoardId ? ' active' : ''}`);
    button.append(node('strong', board.title), node('small', `${board.quote_count} 条引文`));
    button.onclick = () => openQuoteBoard(board.id);
    list.append(button);
  }
}

function quoteId(item) { return item.quote_id || item.id; }
function quoteSourceId(item) { return item.source_document_id || item.document_id || ''; }
function quoteTags(value) { return (Array.isArray(value) ? value : String(value || '').split(',')).map(tag => tag.trim()).filter(Boolean).filter((tag, index, all) => all.indexOf(tag) === index); }

async function openQuoteBoard(id) {
  const revision = ++quoteBoardRevision;
  activeQuoteBoardId = id;
  try {
    const board = await api(`/api/quote-boards/${encodeURIComponent(id)}`);
    if (revision !== quoteBoardRevision) return;
    const boardIndex = quoteBoards.findIndex(item => item.id === id);
    const summary = { id: board.id, title: board.title, quote_count: (board.quotes || []).length };
    if (boardIndex >= 0) quoteBoards[boardIndex] = { ...quoteBoards[boardIndex], ...summary };
    else quoteBoards.unshift(summary);
    renderQuoteBoardList();
    renderQuoteBoard(board);
    $('#quote-board-error').hidden = true;
  } catch (error) { showError(error, '#quote-board-error'); }
}

function renderQuoteBoard(board) {
  const detail = $('#quote-board-detail');
  detail.hidden = false;
  const heading = node('div', '', 'quote-board-detail-heading'), title = node('h2', board.title);
  const actions = node('div', '', 'quote-board-actions');
  const exportLink = node('a', '导出 Markdown 学习包', 'entry-button');
  exportLink.href = `/api/quote-boards/${encodeURIComponent(board.id)}/export.md`;
  exportLink.download = '';
  actions.append(exportLink);
  heading.append(title, actions);
  const quotes = board.quotes || [];
  const cards = quotes.map((item, index) => {
    const card = node('article', '', 'quote-board-quote');
    const top = node('div', '', 'quote-board-quote-top');
    const source = node('a', item.title || item.source_title || quoteSourceId(item) || '来源资料', 'quote-board-source');
    source.href = item.source_url || `/?document_id=${encodeURIComponent(quoteSourceId(item))}`;
    const locator = node('small', `字符 ${item.start}–${item.end}${item.version ? ` · v${item.version}` : ''}`, 'source-meta');
    top.append(source, locator);
    card.append(top, node('blockquote', item.quote));
    if (item.context) {
      const context = node('details', '', 'quote-board-context');
      context.append(node('summary', '查看保存时的上下文'), node('blockquote', item.context));
      card.append(context);
    }
    if (item.tags?.length) {
      const tags = node('div', '', 'quote-board-tags');
      for (const tag of item.tags) tags.append(node('span', `#${tag}`, 'tag'));
      card.append(tags);
    }
    const edit = node('div', '', 'quote-board-edit');
    const noteLabel = node('label', '个人注释');
    const note = node('textarea'); note.rows = 2; note.maxLength = 1000; note.value = item.annotation || '';
    const tagsLabel = node('label', '标签');
    const tagsInput = node('input'); tagsInput.maxLength = 300; tagsInput.value = (item.tags || []).join(', '); tagsInput.placeholder = '逗号分隔';
    const controls = node('div', '', 'quote-board-quote-actions');
    const save = node('button', '保存注释和标签', 'entry-button'); save.type = 'button';
    save.onclick = async () => {
      save.disabled = true;
      try { await api(`/api/quote-boards/${encodeURIComponent(board.id)}/quotes/${encodeURIComponent(quoteId(item))}`, {
        method: 'PATCH', body: JSON.stringify({ annotation: note.value, tags: quoteTags(tagsInput.value) })
      }); await openQuoteBoard(board.id); }
      catch (error) { showError(error, '#quote-board-error'); save.disabled = false; }
    };
    const up = node('button', '↑ 上移', 'entry-button'); up.type = 'button'; up.disabled = index === 0;
    up.onclick = () => moveQuote(board.id, item, index - 1);
    const down = node('button', '↓ 下移', 'entry-button'); down.type = 'button'; down.disabled = index === quotes.length - 1;
    down.onclick = () => moveQuote(board.id, item, index + 1);
    const remove = node('button', '移除', 'danger'); remove.type = 'button';
    remove.onclick = async () => {
      if (!await confirmAction('从引文板移除这条引文？', '移除引文')) return;
      try { await api(`/api/quote-boards/${encodeURIComponent(board.id)}/quotes/${encodeURIComponent(quoteId(item))}`, { method: 'DELETE' }); await loadQuoteBoards(); await openQuoteBoard(board.id); }
      catch (error) { showError(error, '#quote-board-error'); }
    };
    controls.append(save, up, down, remove);
    edit.append(noteLabel, note, tagsLabel, tagsInput, controls);
    card.append(edit);
    return card;
  });
  detail.replaceChildren(...[heading, ...(quotes.length ? cards : [node('p', '这个引文板还没有引文。可在检索结果的原文证据中保存引句。', 'muted compact')])]);
}

async function moveQuote(boardId, item, position) {
  try {
    await api(`/api/quote-boards/${encodeURIComponent(boardId)}/quotes/${encodeURIComponent(quoteId(item))}`, {
      method: 'PATCH', body: JSON.stringify({ position })
    });
    await openQuoteBoard(boardId);
  } catch (error) { showError(error, '#quote-board-error'); }
}

let evidenceSourceFilter = 'all';

async function loadEvidenceCollections() {
  const revision = ++evidenceCollectionRevision;
  const result = await api('/api/highlight-notebooks');
  if (revision !== evidenceCollectionRevision) return evidenceCollections;
  evidenceCollections = result;
  if (!evidenceCollections.some(item => item.id === activeEvidenceCollectionId)) {
    activeEvidenceCollectionId = evidenceCollections[0]?.id || null;
  }
  renderEvidenceCollectionList();
  return evidenceCollections;
}

function renderEvidenceCollectionList() {
  const list = $('#evidence-collection-list');
  if (!list) return;
  list.replaceChildren();
  if (!evidenceCollections.length) {
    list.append(node('p', '还没有主题笔记。阅读时选中文字并选择“新建主题”，即可开始整理。', 'muted compact'));
    return;
  }
  for (const collection of evidenceCollections) {
    const button = node('button', '', `quote-board-list-item${collection.id === activeEvidenceCollectionId ? ' active' : ''}`);
    button.append(node('strong', collection.name), node('small', `${collection.excerpt_count} 条摘录`));
    button.onclick = () => openEvidenceCollection(collection.id);
    list.append(button);
  }
}

async function openEvidenceCollection(id) {
  const revision = ++evidenceCollectionRevision;
  const changedCollection = activeEvidenceCollectionId !== id;
  activeEvidenceCollectionId = id;
  if (changedCollection) evidenceSourceFilter = 'all';
  try {
    const result = await api(`/api/highlight-notebooks/${encodeURIComponent(id)}`);
    if (revision !== evidenceCollectionRevision) return;
    renderEvidenceCollectionList();
    renderEvidenceCollection(result);
    $('#evidence-collection-error').hidden = true;
  } catch (error) { showError(error, '#evidence-collection-error'); }
}

function evidenceReaderLink(item) {
  const params = new URLSearchParams({ document_id: item.document_id || item.source_document_id, read: '1' });
  for (const key of ['version', 'start', 'end', 'citation_id']) {
    if (item[key] !== undefined && item[key] !== null && item[key] !== '') params.set(key, item[key]);
  }
  return `/?${params.toString()}`;
}

function renderEvidenceCollection(collection) {
  const detail = $('#evidence-collection-detail');
  detail.hidden = false;
  const heading = node('div', '', 'quote-board-detail-heading');
  const title = node('h2', collection.name);
  const actions = node('div', '', 'quote-board-actions');
  const exportLink = node('a', '下载 Markdown 笔记', 'entry-button');
  exportLink.id = 'evidence-collection-export';
  exportLink.href = `/api/highlight-notebooks/${encodeURIComponent(collection.id)}/export.md`;
  exportLink.download = '';
  actions.append(exportLink);
  heading.append(title, actions);

  const sourceSelect = $('#evidence-collection-filter');
  const excerpts = collection.excerpts || [];
  const sources = [...new Map(excerpts.map(item => [item.document_id || item.source_document_id,
    { id: item.document_id || item.source_document_id, title: item.title || item.source_title || '来源资料' }])).values()];
  const selectedFilter = evidenceSourceFilter;
  sourceSelect.replaceChildren(node('option', '全部来源'));
  sourceSelect.options[0].value = 'all';
  for (const source of sources) {
    const option = node('option', source.title); option.value = source.id; sourceSelect.append(option);
  }
  sourceSelect.value = selectedFilter;
  sourceSelect.onchange = () => { evidenceSourceFilter = sourceSelect.value; renderEvidenceCollection(collection); };

  const visible = selectedFilter === 'all' ? excerpts : excerpts.filter(item =>
    (item.document_id || item.source_document_id) === selectedFilter);
  const cards = visible.map(item => {
    const card = node('article', '', 'quote-board-quote');
    const top = node('div', '', 'quote-board-quote-top');
    const source = node('a', item.title || item.source_title || item.document_id || '来源资料', 'quote-board-source');
    source.href = evidenceReaderLink(item);
    const locator = node('small', `字符 ${item.start}–${item.end}${item.version ? ` · v${item.version}` : ''}`, 'source-meta');
    top.append(source, locator);
    card.append(top, node('blockquote', item.quote));
    if (item.context) {
      const context = node('details', '', 'quote-board-context');
      context.append(node('summary', '查看摘录上下文'), node('blockquote', item.context));
      card.append(context);
    }
    const edit = node('div', '', 'quote-board-edit');
    const noteLabel = node('label', '我的批注');
    const note = node('textarea'); note.rows = 2; note.maxLength = 4000; note.value = item.note || item.annotation || '';
    const controls = node('div', '', 'quote-board-quote-actions');
    const save = node('button', '保存批注', 'entry-button'); save.type = 'button';
    save.onclick = async () => {
      save.disabled = true;
      try {
        await api(`/api/highlight-notebooks/${encodeURIComponent(collection.id)}/excerpts/${encodeURIComponent(item.excerpt_id || item.id)}`, {
          method: 'PATCH', body: JSON.stringify({ note: note.value })
        });
        await openEvidenceCollection(collection.id);
      } catch (error) { showError(error, '#evidence-collection-error'); save.disabled = false; }
    };
    const position = Number.isInteger(item.position) ? item.position : excerpts.findIndex(value => (value.excerpt_id || value.id) === (item.excerpt_id || item.id));
    const up = node('button', '↑ 上移', 'entry-button'); up.type = 'button'; up.disabled = position <= 0;
    up.onclick = () => moveEvidenceExcerpt(collection.id, item, position - 1);
    const down = node('button', '↓ 下移', 'entry-button'); down.type = 'button'; down.disabled = position >= excerpts.length - 1;
    down.onclick = () => moveEvidenceExcerpt(collection.id, item, position + 1);
    const locate = node('button', '回到原文', 'entry-button'); locate.type = 'button';
    locate.onclick = () => openDocumentReader(item.document_id || item.source_document_id, item);
    controls.append(save, up, down, locate);
    edit.append(noteLabel, note, controls); card.append(edit);
    return card;
  });
  detail.replaceChildren(heading, ...(visible.length ? cards : [node('p',
    selectedFilter !== 'all' ? '这个来源下没有摘录。' : '这个主题还没有摘录。阅读原文并选中文字即可加入。',
    'muted compact')]));
}

async function moveEvidenceExcerpt(collectionId, item, position) {
  try {
    await api(`/api/highlight-notebooks/${encodeURIComponent(collectionId)}/excerpts/${encodeURIComponent(item.excerpt_id || item.id)}`, {
      method: 'PATCH', body: JSON.stringify({ position })
    });
    await openEvidenceCollection(collectionId);
  } catch (error) { showError(error, '#evidence-collection-error'); }
}

function rangeOffsets(root, range) {
  if (!root || !root.contains(range.startContainer) || !root.contains(range.endContainer)) return null;
  const prefix = document.createRange();
  prefix.selectNodeContents(root);
  prefix.setEnd(range.startContainer, range.startOffset);
  const quote = range.toString();
  if (!quote.trim()) return null;
  const start = Array.from(prefix.toString()).length;
  return { start, end: start + Array.from(quote).length, quote };
}

function selectionIn(root) {
  const selection = document.getSelection();
  if (!selection || !selection.rangeCount || selection.isCollapsed) return null;
  return rangeOffsets(root, selection.getRangeAt(0));
}

function openReadingNoteDialog(payload) {
  const dialog = $('#reading-note-dialog');
  dialog.payload = payload;
  $('#reading-note-preview').textContent = payload.quote;
  $('#reading-note-source').textContent = `${payload.title || '来源资料'} · 字符 ${payload.start}–${payload.end} · v${payload.source_version}`;
  $('#reading-note-text').value = '';
  $('#reading-note-error').hidden = true;
  dialog.showModal();
}

function openSaveExcerptDialog(payload) {
  excerptToSave = payload;
  loadEvidenceCollections().then(() => {
    const select = $('#save-excerpt-collection');
    const options = evidenceCollections.map(item => { const option = node('option', item.name); option.value = item.id; return option; });
    const create = node('option', '＋ 新建主题…'); create.value = '__new__'; options.push(create);
    select.replaceChildren(...options);
    select.value = evidenceCollections.some(item => item.id === activeEvidenceCollectionId) ? activeEvidenceCollectionId : '__new__';
    $('#save-excerpt-new-collection').hidden = select.value !== '__new__';
    $('#save-excerpt-new-collection').required = select.value === '__new__';
    $('#save-excerpt-new-collection').value = '';
    $('#save-excerpt-preview').textContent = payload.quote;
    $('#save-excerpt-source').textContent = `${payload.title || '来源资料'} · 字符 ${payload.start}–${payload.end} · v${payload.version}`;
    $('#save-excerpt-note').value = '';
    $('#save-excerpt-error').hidden = true;
    $('#save-excerpt-dialog').showModal();
  }).catch(error => showError(error, '#save-excerpt-error'));
}

function saveBilingualSelection(originalText) {
  const selected = selectionIn(originalText);
  if (!selected) { $('#bilingual-status').textContent = '先在原文段落中选中文字。'; return; }
  const paragraph = bilingualState.data?.paragraphs.find(item => item.id === originalText.dataset.paragraphId);
  if (!paragraph || !Number.isInteger(paragraph.start)) { $('#bilingual-status').textContent = '无法确定这段原文的位置，请重新载入双语阅读。'; return; }
  openSaveExcerptDialog({
    document_id: bilingualState.documentId, version: bilingualState.data.source_version,
    start: paragraph.start + selected.start, end: paragraph.start + selected.end,
    quote: selected.quote, title: bilingualState.data.title,
  });
}

function openNewQuoteBoard() {
  $('#quote-board-title-input').value = '';
  $('#quote-board-form-error').hidden = true;
  $('#quote-board-dialog').showModal();
}

async function openQuoteSave(item, button) {
  quoteToSave = item; quoteSaveButton = button;
  try {
    await loadQuoteBoards();
    $('#save-quote-preview').textContent = item.quote || item.body || '';
    $('#save-quote-source').textContent = `${item.title || '来源资料'} · 字符 ${item.start ?? '?'}–${item.end ?? '?'}${item.version ? ` · v${item.version}` : ''}`;
    const select = $('#save-quote-board'), options = quoteBoards.map(board => {
      const option = node('option', board.title); option.value = board.id; return option;
    });
    const create = node('option', '＋ 新建引文板…'); create.value = '__new__'; options.push(create);
    select.replaceChildren(...options); select.value = activeQuoteBoardId || '__new__';
    $('#save-quote-new-board').hidden = select.value !== '__new__';
    $('#save-quote-new-board').required = select.value === '__new__';
    $('#save-quote-new-board').value = '';
    $('#save-quote-annotation').value = ''; $('#save-quote-tags').value = '';
    $('#save-quote-error').hidden = true; $('#save-quote-dialog').showModal();
  } catch (error) { showError(error); }
}

$('#save-quote-board').onchange = () => {
  const createBoard = $('#save-quote-board').value === '__new__';
  $('#save-quote-new-board').hidden = !createBoard;
  $('#save-quote-new-board').required = createBoard;
};
$('#save-quote-form').onsubmit = async event => {
  event.preventDefault();
  const submit = $('#save-quote-form button[type="submit"]');
  submit.disabled = true; $('#save-quote-error').hidden = true;
  try {
    let boardId = $('#save-quote-board').value;
    if (boardId === '__new__') {
      const board = await api('/api/quote-boards', { method: 'POST', body: JSON.stringify({ title: $('#save-quote-new-board').value.trim() }) });
      boardId = board.id; quoteBoards.unshift({ ...board, quote_count: 0 }); activeQuoteBoardId = boardId;
    }
    const result = await api(`/api/quote-boards/${encodeURIComponent(boardId)}/quotes`, {
      method: 'POST', body: JSON.stringify({ citation_id: quoteToSave.citation_id, document_id: quoteToSave.document_id,
        annotation: $('#save-quote-annotation').value.trim(), tags: quoteTags($('#save-quote-tags').value) })
    });
    await loadQuoteBoards();
    if (quoteSaveButton) { quoteSaveButton.textContent = result.duplicate ? '引文已在板中' : '已保存到引文板'; quoteSaveButton.disabled = true; }
    $('#save-quote-dialog').close();
  } catch (error) { showError(error, '#save-quote-error'); }
  finally { submit.disabled = false; }
};

$('#quote-board-form').onsubmit = async event => {
  event.preventDefault();
  const submit = $('#quote-board-form button[type="submit"]'); submit.disabled = true;
  try {
    const board = await api('/api/quote-boards', { method: 'POST', body: JSON.stringify({ title: $('#quote-board-title-input').value.trim() }) });
    $('#quote-board-dialog').close(); await loadQuoteBoards(); setScreen('quote-boards'); await openQuoteBoard(board.id);
  } catch (error) { showError(error, '#quote-board-form-error'); }
  finally { submit.disabled = false; }
};

function renderResult(result, historical = false) {
  activeRecord = result;
  $('#result-title').textContent = historical ? '研究记录' : '检索结果';
  $('#answer').textContent = result.answer || result.message || '本次未生成回答。';
  $('#result-mode').textContent = result.status === 'failed' ? '检索失败 · 已保存动作摘要' : result.model_called ? `智能体 · ${result.model_calls} 步` : '本地检索 · 未调用模型';
  const route = result.retrieval?.path || result.retrieval?.requested || 'bm25';
  const fallback = result.retrieval?.fallback_reason;
  $('#record-meta').textContent = `${result.query} · ${new Date(result.recorded_at).toLocaleString()} · ${result.scope_document_ids.length} 份资料 · ${route}${fallback ? `（${fallback}）` : ''}${result.parent_research_id ? ' · 已使用上一轮公开上下文' : ''}`;
  $('#freshness').hidden = !historical;
  $('#freshness').className = result.evidence_status === 'stale' ? 'freshness stale-note' : 'freshness';
  const relocated = (result.citations || []).filter(item => item.freshness === 'relocated').length;
  $('#freshness').textContent = result.evidence_status === 'stale' ? `${result.stale_citation_count} 条引用已过期。回答是历史快照，请重新检索后使用。` : result.evidence_status === 'current' ? (relocated ? `${relocated} 条引文在更新后的文档中仍有效。回答保留保存时的内容。` : '引用与当前文档一致。回答保留保存时的内容。') : '这份记录没有可核对的引用证据。';
  renderChannels(result.retrieval);
  renderEvidence(result.citations, result.conflicts);
  const trailDocuments = [...new Map((result.citations || []).filter(item => item.document_id && documents.some(doc => doc.id === item.document_id))
    .map(item => [item.document_id, documents.find(doc => doc.id === item.document_id)])).values()];
  $('#save-to-trail').hidden = !trailDocuments.length;
  $('#save-to-trail').onclick = () => openTrailComposer(trailDocuments);
  $('#continue-record').disabled = result.research_depth >= 4 || result.evidence_status === 'stale';
  $('#recommendations').replaceChildren();
  if (result.entries?.length && result.evidence_status !== 'stale') {
    $('#recommendations').append(node('p', '引用文档关联的工作入口：', 'muted compact'));
    for (const entry of result.entries) { const button = node('button', `${entry.title} ↗`, 'entry-button'); button.onclick = async () => { if (await confirmAction(`打开“${entry.title}”？\n${entry.description}`)) location.href = entry.path; }; $('#recommendations').append(button); }
  }
  $('#trace').replaceChildren(...(result.trace || []).map(item => node('li', item.detail + (Number.isFinite(item.model_ms) ? ` · 模型 ${item.model_ms} ms` : '') + (Number.isFinite(item.tool_ms) ? ` · 工具 ${item.tool_ms} ms` : '') + (item.retrieval ? ` · 路径 ${item.retrieval.path}` : ''))));
  $('#record-actions').hidden = !result.research_id;
  for (const format of ['md', 'json', 'html']) $(`#export-${format}`).href = `/api/research/${encodeURIComponent(result.research_id)}/export?format=${format}`;
  $('#result').hidden = false; $('#welcome').hidden = true; $('#workspace').hidden = true;
}
function renderHistory(records) {
  const ids = new Set(records.map(record => record.id)), children = new Map();
  for (const record of records) {
    const parent = ids.has(record.parent_research_id) ? record.parent_research_id : null;
    if (!children.has(parent)) children.set(parent, []);
    children.get(parent).push(record);
  }
  function branch(parent) {
    const list = node('ul', '', 'research-branch');
    for (const record of children.get(parent) || []) {
      const item = node('li'), button = node('button', '', 'history-item');
      button.append(node('strong', record.query), node('small', `${new Date(record.created_at).toLocaleString()} · ${record.mode === 'local' ? '本地' : '智能体'} · ${{matched: '有证据', not_found: '未命中', failed: '失败'}[record.status]}`));
      button.onclick = () => openRecord(record.id);
      item.append(button);
      if (children.has(record.id)) item.append(branch(record.id));
      list.append(item);
    }
    return list;
  }
  $('#history-count').textContent = `${records.length} 条`;
  $('#history-list').replaceChildren(records.length ? branch(null) : node('p', '完成一次检索后，记录会出现在这里。', 'muted compact'));
}
async function loadHistory() {
  const revision = ++historyRevision, records = await api('/api/research');
  if (revision === historyRevision) renderHistory(records);
}
async function openRecord(id) {
  const revision = ++viewRevision; $('#error').hidden = true;
  try { const record = await api(`/api/research/${encodeURIComponent(id)}`); if (revision === viewRevision) renderResult(record, true); }
  catch (error) { if (revision === viewRevision) showError(error); }
}
async function search(event, originalScope = null) {
  event?.preventDefault();
  const requestRevision = ++searchRevision;
  const revision = ++viewRevision; activeRecord = null; $('#error').hidden = true; $('#result').hidden = true; $('#welcome').hidden = true; $('#workspace').hidden = true;
  renderEvidence();
  $('#search-button').disabled = true; $('#search-button').textContent = '检索中…';
  const filter = $('#collection-filter').value;
  const payload = originalScope || { query: $('#query').value, mode: $('#mode').value, document_ids: [...selectedDocs], entry_ids: [...selectedEntries], collection_ids: filter === 'all' ? null : [filter], retrieval_method: $('#retrieval-method').value, parent_research_id: continuationParentId };
  try {
    const result = await api('/api/search', { method: 'POST', body: JSON.stringify(payload) });
    if (revision === viewRevision) renderResult(result);
  } catch (error) { if (revision === viewRevision) { showError(error); if (error.record) renderResult(error.record); } }
  finally {
    // Another history selection may own the visible result while this request finishes.
    if (requestRevision === searchRevision) { $('#search-button').disabled = false; $('#search-button').textContent = '检索知识 ↗'; }
    loadHistory().catch(error => { if (revision === viewRevision) showError(error); });
  }
}
async function refreshEvidence(expectedRevision) { if (activeRecord && expectedRevision === viewRevision) await openRecord(activeRecord.research_id); }
function openEditor(doc = null) {
  ++editorRevision; editing = doc; $('#dialog-title').textContent = doc ? '编辑文档' : '新增文档'; $('#document-title').value = doc?.title || ''; $('#document-body').value = doc?.body || '';
  const filter = $('#collection-filter').value;
  collectionOptions($('#document-collection'), doc ? doc.collection_id || '' : ['all', 'unfiled'].includes(filter) ? '' : filter);
  $('#delete-document').hidden = !doc; $('#document-error').hidden = true;
  $('#document-entry-options').replaceChildren(...entries.map(entry => checkbox(entry.id, entry.title, doc?.entry_ids.includes(entry.id) || false, () => {})));
  $('#document-dialog').showModal(); $('#document-title').focus();
}
$('#document-form').onsubmit = async (event) => {
  event.preventDefault(); const revision = editorRevision, current = editing, evidenceRevision = viewRevision;
  $('#save-document').disabled = true; $('#document-error').hidden = true;
  try {
    const value = { title: $('#document-title').value, body: $('#document-body').value, collection_id: $('#document-collection').value || null, entry_ids: [...document.querySelectorAll('#document-entry-options input:checked')].map(el => el.value), expected_version: current?.version || 0 };
    const saved = await api(current ? `/api/documents/${current.id}` : '/api/documents', { method: current ? 'PUT' : 'POST', body: JSON.stringify(value) });
    selectedDocs.add(saved.id); await loadLibrary(); if (revision === editorRevision) $('#document-dialog').close(); await refreshEvidence(evidenceRevision);
  } catch (error) { if (revision === editorRevision) showError(error, '#document-error'); }
  finally { $('#save-document').disabled = false; }
};
$('#delete-document').onclick = async () => {
  const current = editing, revision = editorRevision, evidenceRevision = viewRevision;
  if (!current || !await confirmAction(`删除“${current.title}”？研究记录会保留原文并标记过期。`, '确认删除')) return;
  try { await api(`/api/documents/${current.id}`, { method: 'DELETE' }); selectedDocs.delete(current.id); await loadLibrary(); if (revision === editorRevision) $('#document-dialog').close(); await refreshEvidence(evidenceRevision); }
  catch (error) { showError(error, '#document-error'); }
};
function chooseImport(files) {
  pendingFiles = [...files]; $('#import-error').hidden = true;
  $('#import-preview').replaceChildren(...pendingFiles.map(file => node('li', `${file.name} · ${(file.size / 1024).toFixed(1)} KiB`)));
  const filter = $('#collection-filter').value; collectionOptions($('#import-collection'), ['all', 'unfiled'].includes(filter) ? '' : filter);
  if (!$('#import-dialog').open) $('#import-dialog').showModal();
}
async function encodeFile(file) {
  const bytes = new Uint8Array(await file.arrayBuffer()); let binary = '';
  for (let index = 0; index < bytes.length; index += 8192) binary += String.fromCharCode(...bytes.subarray(index, index + 8192));
  return { filename: file.name, content_base64: btoa(binary) };
}
$('#import-form').onsubmit = async event => {
  event.preventDefault(); $('#import-error').hidden = true; $('#submit-import').disabled = true; $('#choose-files').disabled = true;
  try {
    const files = [...pendingFiles];
    if (!files.length || files.length > 20) throw new Error('请选择 1–20 个文件；整批未导入。');
    if (files.some(file => file.size > 256 * 1024) || files.reduce((sum, file) => sum + file.size, 0) > 2 * 1024 * 1024) throw new Error('单文件最多 256 KiB，整批最多 2 MiB；整批未导入。');
    const result = await api('/api/documents/import', { method: 'POST', body: JSON.stringify({ files: await Promise.all(files.map(encodeFile)), collection_id: $('#import-collection').value || null }) });
    result.imported.forEach(doc => selectedDocs.add(doc.id)); await loadLibrary(); $('#import-dialog').close(); $('#health').textContent = `已导入 ${result.count} 份资料`;
  } catch (error) { showError(error, '#import-error'); }
  finally { $('#submit-import').disabled = false; $('#choose-files').disabled = false; $('#file-input').value = ''; }
};
function renderCollections() {
  $('#collection-list').replaceChildren(...collections.map(collection => {
    const row = node('div', '', 'collection-row'), input = document.createElement('input'); input.value = collection.name; input.maxLength = 80; input.setAttribute('aria-label', `重命名 ${collection.name}`);
    const save = node('button', '保存', 'entry-button'), remove = node('button', '删除', 'danger');
    save.onclick = async () => { try { await api(`/api/collections/${collection.id}`, { method: 'PUT', body: JSON.stringify({ name: input.value }) }); await loadLibrary(); renderCollections(); } catch (error) { showError(error, '#collection-error'); } };
    remove.onclick = async () => { if (!await confirmAction(`删除集合“${collection.name}”？其中 ${collection.document_count} 份文档会保留并移到未归档。`, '删除集合')) return; try { await api(`/api/collections/${collection.id}`, { method: 'DELETE' }); await loadLibrary(); renderCollections(); } catch (error) { showError(error, '#collection-error'); } };
    row.append(input, node('span', `${collection.document_count} 份`, 'muted compact'), save, remove); return row;
  }));
}
$('#collection-form').onsubmit = async event => { event.preventDefault(); $('#collection-error').hidden = true; try { await api('/api/collections', { method: 'POST', body: JSON.stringify({ name: $('#collection-name').value }) }); $('#collection-name').value = ''; await loadLibrary(); renderCollections(); } catch (error) { showError(error, '#collection-error'); } };
$('#manage-collections').onclick = () => { $('#collection-error').hidden = true; renderCollections(); $('#collections-dialog').showModal(); };
$('#close-collections').onclick = () => $('#collections-dialog').close();
$('#collection-filter').onchange = () => { selectedDocs.clear(); visibleDocuments().forEach(doc => selectedDocs.add(doc.id)); renderLibrary(); };
$('#reading-progress-filter').onchange = renderLibrary;
$('#reading-export-from-date').onchange = updateReadingExportLink;
$('#reading-export-to-date').onchange = updateReadingExportLink;
$('#reading-export-source-filter').onchange = updateReadingExportLink;
$('#import-files').onclick = $('#choose-files').onclick = () => $('#file-input').click();
$('#import-directory').onclick = () => $('#directory-input').click();
$('#directory-input').onchange = event => {
  if (event.target.files.length) chooseImport(event.target.files);
  event.target.value = '';
};
$('#file-input').onchange = event => { if (event.target.files.length) chooseImport(event.target.files); };
$('#close-import').onclick = () => { if (!$('#submit-import').disabled) $('#import-dialog').close(); };
$('#import-dialog').addEventListener('cancel', event => { if ($('#submit-import').disabled) event.preventDefault(); });
const dropZone = $('#drop-zone');
for (const type of ['dragenter', 'dragover']) dropZone.addEventListener(type, event => { event.preventDefault(); dropZone.classList.add('dragging'); });
for (const type of ['dragleave', 'drop']) dropZone.addEventListener(type, event => { event.preventDefault(); dropZone.classList.remove('dragging'); });
dropZone.addEventListener('drop', event => { if (event.dataTransfer.files.length) chooseImport(event.dataTransfer.files); });
$('#delete-record').onclick = async () => {
  const id = activeRecord?.research_id; if (!id || !await confirmAction('删除这份研究记录？原始文档会保留。', '删除记录')) return;
  try { await api(`/api/research/${id}`, { method: 'DELETE' }); if (activeRecord?.research_id === id) { ++viewRevision; activeRecord = null; $('#result').hidden = true; $('#welcome').hidden = false; renderEvidence(); } await loadHistory(); } catch (error) { showError(error); }
};
$('#rerun-record').onclick = () => {
  const record = activeRecord; if (!record) return;
  $('#query').value = record.query; $('#mode').value = record.mode;
  search(null, { query: record.query, mode: record.mode, document_ids: record.scope_document_ids.filter(id => documents.some(doc => doc.id === id)), entry_ids: record.scope_entry_ids, collection_ids: null, retrieval_method: record.retrieval?.requested || 'bm25' });
};
$('#continue-record').onclick = () => {
  if (!activeRecord || $('#continue-record').disabled) return;
  continuationParentId = activeRecord.research_id; $('#continuation-label').textContent = `继续：${activeRecord.query}。范围会与上一轮取交集，过期引用会被拒绝。`;
  $('#continuation-banner').hidden = false; $('#query').value = ''; $('#query').focus(); $('#search-form').scrollIntoView({ behavior: 'smooth', block: 'center' });
};
$('#end-continuation').onclick = () => { continuationParentId = null; $('#continuation-banner').hidden = true; };
$('#search-form').onsubmit = search; $('#add-doc').onclick = () => openEditor(); $('#close-dialog').onclick = () => $('#document-dialog').close();
$('#select-all').onclick = () => { visibleDocuments().forEach(doc => selectedDocs.add(doc.id)); renderLibrary(); }; $('#select-none').onclick = () => { selectedDocs.clear(); renderLibrary(); };
$('#download-offline-pack').onclick = async () => {
  const documentIds = [...selectedDocs].filter(id => documents.some(document => document.id === id));
  if (!documentIds.length) return;
  const button = $('#download-offline-pack');
  const status = $('#offline-pack-status');
  button.disabled = true;
  status.textContent = '正在生成离线阅读包…';
  try {
    const response = await fetch('/api/offline-reading-pack', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ document_ids: documentIds }),
    });
    if (!response.ok) {
      let message = '无法生成离线阅读包。';
      try {
        const detail = await response.json();
        if (typeof detail.detail === 'string') message = detail.detail;
      } catch {}
      throw new Error(message);
    }
    const blob = await response.blob();
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    link.download = '离线阅读包.zip';
    document.body.append(link);
    link.click();
    link.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
    status.textContent = `已下载 ${documentIds.length} 篇资料。`;
  } catch (error) {
    status.textContent = error.message;
  } finally {
    updateOfflinePackButton();
  }
};
document.querySelectorAll('[data-query]').forEach(button => button.onclick = () => { $('#query').value = button.dataset.query; $('#search-form').requestSubmit(); });

function setScreen(name) {
  const queue = name === 'reading-queue', reading = name === 'trails', cards = name === 'flashcards';
  const favorites = name === 'source-favorites';
  const comparisons = name === 'source-comparisons';
  const boards = name === 'quote-boards', evidence = name === 'evidence-collections', notes = name === 'reading-notes';
  const summaries = name === 'reading-summaries', glossary = name === 'reading-glossary';
  const secondary = queue || favorites || comparisons || reading || cards || boards || evidence || notes || summaries || glossary;
  const searchElements = ['.intro', '.search-card', '.suggestions', '#error', '#result', '#workspace', '#welcome', '.history-section', '.main-footer'];
  if (secondary && !searchScreenState) {
    searchScreenState = new Map(searchElements.map(selector => [selector, $(selector).hidden]));
  }
  if (secondary) {
    for (const selector of searchElements) $(selector).hidden = true;
  } else if (searchScreenState) {
    for (const [selector, hidden] of searchScreenState) $(selector).hidden = hidden;
    searchScreenState = null;
  }
  $('#reading-queue-screen').hidden = !queue;
  $('#source-favorites-screen').hidden = !favorites;
  $('#source-comparisons-screen').hidden = !comparisons;
  $('#trails-screen').hidden = !reading;
  $('#flashcards-screen').hidden = !cards;
  $('#quote-boards-screen').hidden = !boards;
  $('#evidence-collections-screen').hidden = !evidence;
  $('#reading-notes-screen').hidden = !notes;
  $('#reading-glossary-screen').hidden = !glossary;
  $('#reading-summaries-panel').hidden = !summaries;
  $('#evidence-pane').hidden = secondary;
  if (secondary) $('#search-nav').classList.remove('active'); else $('#search-nav').classList.add('active');
  if (queue) $('#reading-queue-nav').classList.add('active'); else $('#reading-queue-nav').classList.remove('active');
  if (favorites) $('#source-favorites-nav').classList.add('active'); else $('#source-favorites-nav').classList.remove('active');
  if (comparisons) $('#source-comparisons-nav').classList.add('active'); else $('#source-comparisons-nav').classList.remove('active');
  if (reading) $('#trails-nav').classList.add('active'); else $('#trails-nav').classList.remove('active');
  if (cards) $('#flashcards-nav').classList.add('active'); else $('#flashcards-nav').classList.remove('active');
  if (boards) $('#quote-boards-nav').classList.add('active'); else $('#quote-boards-nav').classList.remove('active');
  if (evidence) $('#evidence-collections-nav').classList.add('active'); else $('#evidence-collections-nav').classList.remove('active');
  if (notes) $('#reading-notes-nav').classList.add('active'); else $('#reading-notes-nav').classList.remove('active');
  if (glossary) $('#reading-glossary-nav').classList.add('active'); else $('#reading-glossary-nav').classList.remove('active');
  if (summaries) $('#reading-summaries-nav').classList.add('active'); else $('#reading-summaries-nav').classList.remove('active');
}

function updateReadingNoteSources(items = []) {
  for (const source of documents) readingNoteSources.set(source.id, source.title);
  for (const item of items) readingNoteSources.set(item.document_id, item.document_title || item.title || '来源资料');
  const select = $('#reading-notes-source'), selected = select.value || 'all';
  const options = [node('option', '全部来源')];
  options[0].value = 'all';
  for (const [id, title] of [...readingNoteSources].sort((left, right) => left[1].localeCompare(right[1], 'zh-CN'))) {
    const option = node('option', title); option.value = id; options.push(option);
  }
  select.replaceChildren(...options);
  select.value = options.some(option => option.value === selected) ? selected : 'all';
}

function updateReadingGlossarySources(items = []) {
  const sources = new Map(documents.map(source => [source.id, source.title]));
  for (const item of items) sources.set(item.document_id, item.document_title || '来源资料');
  const select = $('#reading-glossary-source'), selected = select.value || 'all';
  const options = [node('option', '全部资料')];
  options[0].value = 'all';
  for (const [id, title] of [...sources].sort((left, right) => left[1].localeCompare(right[1], 'zh-CN'))) {
    const option = node('option', title);
    option.value = id;
    options.push(option);
  }
  select.replaceChildren(...options);
  select.value = options.some(option => option.value === selected) ? selected : 'all';
}

function renderReadingGlossary(items = readingGlossaryEntries) {
  const list = $('#reading-glossary-list');
  list.replaceChildren();
  $('#reading-glossary-empty').hidden = items.length > 0;
  for (const item of items) {
    const card = node('article', '', 'reading-glossary-card');
    const heading = node('div', '', 'reading-glossary-card-heading');
    heading.append(
      node('h2', item.term, 'reading-glossary-term'),
      node('p', item.document_title || '来源资料', 'reading-glossary-card-source'),
    );
    const location = item.location_valid
      ? `${item.paragraph_id ? `第 ${Number.parseInt(item.paragraph_id.slice(1), 10)} 段` : '原文'}${item.start !== null && item.start !== undefined ? ` · 字符 ${item.start}–${item.end}` : ''}`
      : '原文位置已失效';
    const meta = node('p', location, 'reading-glossary-card-location');
    const actions = node('div', '', 'reading-glossary-card-actions');
    const locate = node('button', '回到原文', 'entry-button reading-glossary-locate');
    locate.type = 'button';
    locate.disabled = !item.location_valid;
    locate.onclick = () => openReadingGlossarySource(item).catch(error => showError(error, '#reading-glossary-error'));
    const edit = node('button', '编辑', 'entry-button');
    edit.type = 'button';
    edit.onclick = () => openReadingGlossaryEditor(item);
    actions.append(locate, edit);
    card.append(
      heading,
      node('p', item.explanation, 'reading-glossary-card-explanation'),
      node('blockquote', item.quote, 'reading-glossary-card-quote'),
      meta,
      actions,
    );
    list.append(card);
  }
}

async function loadReadingGlossary() {
  const revision = ++readingGlossaryRevision;
  const params = new URLSearchParams();
  const query = $('#reading-glossary-search').value.trim();
  const documentId = $('#reading-glossary-source').value;
  if (query) params.set('query', query);
  if (documentId && documentId !== 'all') params.set('document_id', documentId);
  $('#reading-glossary-error').hidden = true;
  try {
    const suffix = params.toString();
    const items = await api(`/api/reading-glossary${suffix ? `?${suffix}` : ''}`);
    if (revision !== readingGlossaryRevision) return;
    readingGlossaryEntries = items;
    updateReadingGlossarySources(items);
    renderReadingGlossary(items);
  } catch (error) {
    if (revision === readingGlossaryRevision) showError(error, '#reading-glossary-error');
  }
}

function openReadingGlossaryEditor(entry) {
  const dialog = $('#reading-glossary-dialog');
  editingReadingGlossary = entry || null;
  if (entry) {
    readingGlossaryDraftSource = null;
    readingGlossaryDraftTitle = '';
  }
  const isEditing = Boolean(entry);
  $('#reading-glossary-dialog-title').textContent = isEditing ? '编辑术语' : '新增术语';
  $('#reading-glossary-term').value = entry?.term || '';
  $('#reading-glossary-explanation').value = entry?.explanation || '';
  $('#reading-glossary-quote').textContent = entry?.quote || readingGlossaryDraftSource?.quote || '';
  const source = entry
    ? `${entry.document_title || '来源资料'} · ${entry.location_valid ? (entry.paragraph_id || '原文') : '原文位置已失效'}`
    : `${readingGlossaryDraftTitle || '来源资料'} · 字符 ${readingGlossaryDraftSource?.start}–${readingGlossaryDraftSource?.end}`;
  $('#reading-glossary-source-location').textContent = source;
  $('#reading-glossary-draft').hidden = isEditing;
  $('#reading-glossary-delete').hidden = !isEditing;
  $('#reading-glossary-form-error').hidden = true;
  dialog.showModal();
  if (!isEditing) $('#reading-glossary-term').focus();
}

function openReadingGlossaryFromSelection() {
  const body = $('#reading-body'), selected = selectionIn(body);
  if (!selected) {
    $('#reading-status').textContent = '先在原文中选中要加入术语表的词语。';
    return;
  }
  const selection = document.getSelection();
  const range = selection?.rangeCount ? selection.getRangeAt(0) : null;
  const reader = $('#reading-dialog');
  readingGlossaryDraftSource = {
    document_id: reader.dataset.documentId,
    source_version: Number(reader.dataset.version),
    source_digest: reader.dataset.digest,
    paragraph_id: range ? paragraphIdAtRangeStart(range) : null,
    start: selected.start,
    end: selected.end,
    quote: selected.quote,
  };
  readingGlossaryDraftTitle = $('#reading-title').textContent;
  openReadingGlossaryEditor(null);
  $('#reading-glossary-term').value = selected.quote.trim();
}

async function openReadingGlossarySource(item) {
  const evidence = {
    paragraph_id: item.paragraph_id,
    start: item.start,
    end: item.end,
    quote: item.quote,
  };
  if (!item.location_updated) evidence.version = item.source_version;
  await openDocumentReader(item.document_id, evidence);
}

async function requestReadingGlossaryDraft() {
  if (!readingGlossaryDraftSource) return;
  const button = $('#reading-glossary-draft');
  button.disabled = true;
  button.textContent = '正在生成…';
  $('#reading-glossary-form-error').hidden = true;
  try {
    const draft = await api('/api/reading-glossary/draft', {
      method: 'POST',
      body: JSON.stringify({
        ...readingGlossaryDraftSource,
        term: $('#reading-glossary-term').value.trim(),
      }),
    });
    $('#reading-glossary-term').value = draft.term;
    $('#reading-glossary-explanation').value = draft.explanation;
    $('#reading-glossary-explanation').focus();
  } catch (error) {
    showError(error, '#reading-glossary-form-error');
  } finally {
    button.disabled = false;
    button.textContent = '生成解释初稿';
  }
}

async function saveReadingGlossary(event) {
  event.preventDefault();
  const button = $('#reading-glossary-save');
  button.disabled = true;
  $('#reading-glossary-form-error').hidden = true;
  try {
    const value = {
      term: $('#reading-glossary-term').value.trim(),
      explanation: $('#reading-glossary-explanation').value.trim(),
    };
    if (editingReadingGlossary) {
      await api(`/api/reading-glossary/${encodeURIComponent(editingReadingGlossary.id)}`, {
        method: 'PATCH',
        body: JSON.stringify(value),
      });
    } else {
      if (!readingGlossaryDraftSource) throw new Error('请从阅读资料中的选区创建术语。');
      await api('/api/reading-glossary', {
        method: 'POST',
        body: JSON.stringify({ ...readingGlossaryDraftSource, ...value }),
      });
    }
    $('#reading-glossary-dialog').close();
    await loadReadingGlossary();
  } catch (error) {
    showError(error, '#reading-glossary-form-error');
  } finally {
    button.disabled = false;
  }
}

async function deleteReadingGlossaryEntry() {
  if (!editingReadingGlossary || !await confirmAction(`确定删除“${editingReadingGlossary.term}”吗？`, '删除术语')) return;
  const button = $('#reading-glossary-delete');
  button.disabled = true;
  try {
    await api(`/api/reading-glossary/${encodeURIComponent(editingReadingGlossary.id)}`, { method: 'DELETE' });
    $('#reading-glossary-dialog').close();
    await loadReadingGlossary();
  } catch (error) {
    showError(error, '#reading-glossary-form-error');
  } finally {
    button.disabled = false;
  }
}

function renderReadingNotes(items = readingNotes) {
  const list = $('#reading-notes-list');
  list.replaceChildren();
  if (!items.length) {
    list.append(node('p', '没有找到读书笔记。阅读资料时选中原文并写下旁注，笔记会显示在这里。', 'reading-notes-empty'));
    return;
  }
  for (const item of items) {
    const card = node('article', '', 'reading-note-card');
    card.dataset.noteId = item.id;
    const selectLabel = node('label', '', 'reading-summary-note-select');
    const selectNote = document.createElement('input');
    selectNote.type = 'checkbox';
    selectNote.dataset.readingSummaryNoteId = item.id;
    selectNote.checked = selectedSummaryNoteIds.has(item.id);
    selectNote.setAttribute('aria-label', `将《${item.document_title}》中的笔记加入学习摘要`);
    selectNote.onchange = () => {
      if (selectNote.checked) selectedSummaryNoteIds.add(item.id);
      else selectedSummaryNoteIds.delete(item.id);
      updateReadingSummarySelectionCount();
    };
    selectLabel.append(selectNote, node('span', '加入学习摘要'));
    card.append(selectLabel);
    const heading = node('div', '', 'reading-note-heading');
    const quote = node('button', item.quote, 'reading-note-quote-link');
    quote.type = 'button';
    quote.setAttribute('aria-label', `回到《${item.document_title}》中的这段原文`);
    quote.onclick = () => openReadingNote(item).catch(error => showError(error, '#reading-notes-error'));
    heading.append(quote);
    const paragraphNumber = item.paragraph_id ? Number.parseInt(item.paragraph_id.slice(1), 10) : NaN;
    const paragraph = Number.isInteger(paragraphNumber) ? ` · 第 ${paragraphNumber} 段` : '';
    const position = item.start !== null && item.start !== undefined
      ? ` · 字符 ${item.start}–${item.end}` : '';
    const changed = item.location_updated ? ' · 已在更新后的原文中核对' : '';
    const provenance = node('p', `来源：${item.document_title}${paragraph}${position} · 原文版本 ${item.source_version}${changed}`, 'reading-note-provenance');
    card.append(heading, provenance);

    const editor = node('div', '', 'reading-note-editor');
    const quoteLabel = node('label', '原文摘录');
    const quoteEditor = document.createElement('textarea');
    quoteEditor.className = 'reading-note-quote'; quoteEditor.rows = 3; quoteEditor.maxLength = 20000; quoteEditor.value = item.quote;
    quoteLabel.htmlFor = `reading-note-quote-${item.id}`; quoteEditor.id = quoteLabel.htmlFor;
    editor.append(quoteLabel, quoteEditor);
    const label = node('label', '我的旁注');
    const textarea = document.createElement('textarea');
    textarea.className = 'reading-note-note'; textarea.rows = 3; textarea.maxLength = 8000; textarea.value = item.note || '';
    label.htmlFor = `reading-note-${item.id}`; textarea.id = label.htmlFor;
    editor.append(label, textarea);
    const actions = node('div', '', 'reading-note-actions');
    const saveQuote = node('button', '保存摘录', 'entry-button'); saveQuote.type = 'button'; saveQuote.classList.add('reading-note-save-quote');
    saveQuote.onclick = async () => {
      saveQuote.disabled = true; $('#reading-notes-error').hidden = true;
      try {
        const updated = await api(`/api/reading-notes/${encodeURIComponent(item.id)}`, {
          method: 'PATCH', body: JSON.stringify({ quote: quoteEditor.value }),
        });
        Object.assign(item, updated);
        renderReadingNotes();
      } catch (error) { showError(error, '#reading-notes-error'); }
      finally { saveQuote.disabled = false; }
    };
    const save = node('button', '保存旁注', 'entry-button'); save.type = 'button'; save.classList.add('reading-note-save');
    save.onclick = async () => {
      save.disabled = true; $('#reading-notes-error').hidden = true;
      try {
        await api(`/api/reading-notes/${encodeURIComponent(item.id)}`, {
          method: 'PATCH', body: JSON.stringify({ note: textarea.value }),
        });
        item.note = textarea.value.trim();
        $('#reading-notes-error').hidden = true;
        await loadReadingNotes();
      } catch (error) { showError(error, '#reading-notes-error'); }
      finally { save.disabled = false; }
    };
    const remove = node('button', '删除笔记', 'danger'); remove.type = 'button'; remove.classList.add('reading-note-delete');
    remove.onclick = async () => {
      remove.disabled = true; $('#reading-notes-error').hidden = true;
      try {
        await api(`/api/reading-notes/${encodeURIComponent(item.id)}`, { method: 'DELETE' });
        readingNotes = readingNotes.filter(note => note.id !== item.id);
        selectedSummaryNoteIds.delete(item.id);
        renderReadingNotes();
      } catch (error) { showError(error, '#reading-notes-error'); remove.disabled = false; }
    };
    actions.append(saveQuote, save, remove); editor.append(actions); card.append(editor);
    if (!item.location_valid) card.append(node('p', '原文位置已失效，摘录和旁注仍然保留；打开来源时不会跳到其他段落。', 'reading-note-invalid'));
    list.append(card);
  }
  updateReadingSummarySelectionCount();
}

function updateReadingSummarySelectionCount() {
  const count = selectedSummaryNoteIds.size;
  $('#reading-summary-selection-count').textContent = count ? `已选择 ${count} 条笔记` : '选择要整理的笔记';
  $('#create-reading-summary').disabled = count === 0;
}

function renderReadingSummaryList() {
  const list = $('#reading-summary-list');
  list.replaceChildren();
  if (!readingSummaries.length) {
    list.append(node('p', '还没有学习摘要。先在“读书笔记”中选择笔记并整理一个主题。', 'reading-summaries-empty'));
    return;
  }
  for (const summary of readingSummaries) {
    const button = node('button', '', 'reading-summary-list-item');
    button.type = 'button';
    button.classList.toggle('active', summary.id === activeReadingSummary?.id);
    button.setAttribute('aria-current', summary.id === activeReadingSummary?.id ? 'true' : 'false');
    button.setAttribute('aria-label', summary.title);
    button.append(node('strong', summary.title), node('span', `${summary.source_count} 条来源笔记`));
    button.onclick = () => openReadingSummary(summary.id).catch(error => showError(error, '#reading-summaries-error'));
    list.append(button);
  }
}

function renderReadingSummarySources(sources = []) {
  const container = $('#reading-summary-sources');
  container.replaceChildren();
  if (!sources.length) {
    container.append(node('p', '这份摘要没有关联来源。', 'muted compact'));
    return;
  }
  for (const [index, source] of sources.entries()) {
    const article = node('article', '', 'reading-summary-source');
    article.append(node('h3', `[${index + 1}] ${source.document_title || source.title || '来源资料'}`));
    article.append(node('blockquote', source.quote || ''));
    if (source.note) article.append(node('p', source.note, 'reading-summary-source-note'));
    const link = node('a', '回到对应资料 ↗');
    link.href = source.reader_url || source.source_url || '/';
    link.className = 'reading-summary-source-link';
    link.setAttribute('aria-label', `回到《${source.document_title || source.title || '来源资料'}》`);
    article.append(link);
    container.append(article);
  }
}

function renderActiveReadingSummary() {
  const selected = Boolean(activeReadingSummary);
  $('#reading-summary-edit-title').disabled = !selected;
  $('#reading-summary-editor').disabled = !selected;
  $('#reading-summary-save').disabled = !selected;
  $('#reading-summary-download').disabled = !selected;
  $('#reading-summary-edit-title').value = activeReadingSummary?.title || '';
  $('#reading-summary-editor').value = activeReadingSummary?.body || '';
  $('#reading-summary-save-status').textContent = '';
  renderReadingSummarySources(activeReadingSummary?.sources || []);
  renderReadingSummaryList();
}

async function loadReadingSummaries() {
  readingSummaries = await api('/api/reading-summaries');
  renderReadingSummaryList();
  if (activeReadingSummary && !readingSummaries.some(item => item.id === activeReadingSummary.id)) {
    activeReadingSummary = null;
    renderActiveReadingSummary();
  }
}

async function openReadingSummary(summaryId) {
  activeReadingSummary = await api(`/api/reading-summaries/${encodeURIComponent(summaryId)}`);
  renderActiveReadingSummary();
}

$('#create-reading-summary').onclick = async () => {
  const button = $('#create-reading-summary');
  const title = $('#reading-summary-title').value.trim();
  const noteIds = [...selectedSummaryNoteIds];
  if (!title) { showError(new Error('请先填写学习主题。'), '#reading-notes-error'); return; }
  if (!noteIds.length) { showError(new Error('请至少选择一条要整理的读书笔记。'), '#reading-notes-error'); return; }
  button.disabled = true;
  $('#reading-notes-error').hidden = true;
  try {
    const summary = await api('/api/reading-summaries', {
      method: 'POST', body: JSON.stringify({ title, note_ids: noteIds }),
    });
    selectedSummaryNoteIds.clear();
    $('#reading-summary-title').value = '';
    renderReadingNotes();
    setScreen('reading-summaries');
    await loadReadingSummaries();
    await openReadingSummary(summary.id);
  } catch (error) { showError(error, '#reading-notes-error'); }
  finally { updateReadingSummarySelectionCount(); }
};

$('#reading-summary-save').onclick = async () => {
  if (!activeReadingSummary) return;
  const button = $('#reading-summary-save');
  button.disabled = true;
  $('#reading-summaries-error').hidden = true;
  try {
    activeReadingSummary = await api(`/api/reading-summaries/${encodeURIComponent(activeReadingSummary.id)}`, {
      method: 'PATCH', body: JSON.stringify({
        title: $('#reading-summary-edit-title').value.trim(),
        body: $('#reading-summary-editor').value,
      }),
    });
    const index = readingSummaries.findIndex(item => item.id === activeReadingSummary.id);
    if (index >= 0) readingSummaries[index] = { ...readingSummaries[index], ...activeReadingSummary };
    $('#reading-summary-save-status').textContent = '已保存';
    renderReadingSummaryList();
  } catch (error) { showError(error, '#reading-summaries-error'); }
  finally { button.disabled = !activeReadingSummary; }
};

$('#reading-summary-download').onclick = async () => {
  if (!activeReadingSummary) return;
  const button = $('#reading-summary-download');
  button.disabled = true;
  $('#reading-summaries-error').hidden = true;
  try {
    const response = await fetch(`/api/reading-summaries/${encodeURIComponent(activeReadingSummary.id)}/export.md`);
    if (!response.ok) throw new Error('下载学习摘要失败，请重试。');
    const objectUrl = URL.createObjectURL(await response.blob());
    const link = document.createElement('a');
    link.href = objectUrl;
    link.download = '学习摘要.md';
    document.body.append(link);
    link.click();
    link.remove();
    window.setTimeout(() => URL.revokeObjectURL(objectUrl), 1000);
  } catch (error) { showError(error, '#reading-summaries-error'); }
  finally { button.disabled = !activeReadingSummary; }
};

async function loadReadingNotes() {
  const revision = ++readingNotesRevision;
  const sourceId = $('#reading-notes-source').value;
  const query = $('#reading-notes-search').value.trim();
  const params = new URLSearchParams();
  if (sourceId && sourceId !== 'all') params.set('document_id', sourceId);
  if (query) params.set('q', query);
  const queryString = params.toString();
  $('#reading-notes-export').href = `/api/reading-notes/export.md${queryString ? `?${queryString}` : ''}`;
  const suffix = queryString ? `?${queryString}` : '';
  $('#reading-notes-error').hidden = true;
  try {
    const items = await api(`/api/reading-notes${suffix}`);
    if (revision !== readingNotesRevision) return;
    readingNotes = items;
    updateReadingNoteSources(items);
    renderReadingNotes(items);
  } catch (error) {
    if (revision === readingNotesRevision) showError(error, '#reading-notes-error');
  }
}

async function openReadingNote(item) {
  const source = documents.find(document => document.id === item.document_id);
  let version = Number(item.source_version);
  if (item.location_updated || !item.location_valid) {
    const versions = await api(`/api/documents/${encodeURIComponent(item.document_id)}/versions`);
    version = Number(versions[0]?.version);
  }
  const evidence = item.location_valid ? {
    version, paragraph_id: item.paragraph_id, start: item.start, end: item.end, quote: item.quote,
  } : {
    version: Number.isInteger(version) && version > 0 ? version : Number(source?.version),
    location_valid: false,
  };
  if (!Number.isInteger(evidence.version) || evidence.version < 1) delete evidence.version;
  await openDocumentReader(item.document_id, evidence);
}

function renderTrailList() {
  const list = $('#trail-list');
  list.replaceChildren();
  if (!trails.length) {
    list.append(node('p', '还没有阅读路径。检索到资料后，可以从结果中保存一条路径。', 'muted compact'));
    return;
  }
  for (const trail of trails) {
    const button = node('button', '', 'trail-list-item');
    const steps = trail.steps || [];
    const done = steps.filter(step => step.completed).length;
    button.append(node('strong', trail.title), node('small', `${done}/${steps.length} 步已完成`));
    button.onclick = () => openTrail(trail.id);
    list.append(button);
  }
}

async function loadTrails() {
  const revision = ++trailRevision;
  const result = await api('/api/trails');
  if (revision !== trailRevision) return;
  trails = result;
  renderTrailList();
}

function renderTrailDetail(trail) {
  const detail = $('#trail-detail'), steps = trail.steps || [];
  const next = steps.find(step => !step.completed);
  detail.replaceChildren();
  detail.hidden = false;
  const heading = node('div', '', 'trail-detail-heading');
  const title = node('div');
  title.append(node('h2', trail.title), node('p', `${steps.filter(step => step.completed).length} / ${steps.length} 步已完成`, 'muted compact'));
  heading.append(title);
  const actions = node('div', '', 'trail-actions');
  const continueButton = node('button', '继续阅读', 'primary');
  continueButton.disabled = !next;
  continueButton.onclick = () => { if (next) location.href = `/?document_id=${encodeURIComponent(next.document_id)}`; };
  const editButton = node('button', '编辑路径', 'entry-button');
  editButton.onclick = () => openTrailComposer(null, trail);
  const makeCards = node('button', '生成复习卡', 'entry-button');
  makeCards.type = 'button'; makeCards.disabled = !steps.length;
  makeCards.onclick = async () => {
    makeCards.disabled = true;
    setScreen('flashcards'); $('#flashcard-error').hidden = true;
    try {
      await api(`/api/flashcards/from-trail/${encodeURIComponent(trail.id)}`, {
        method: 'POST', body: JSON.stringify({}),
      });
      await loadFlashcards();
    } catch (error) { showError(error, '#flashcard-error'); }
    finally { makeCards.disabled = false; }
  };
  const exportLink = node('a', '导出 Markdown', 'entry-button');
  exportLink.href = `/api/trails/${encodeURIComponent(trail.id)}/export.md`;
  exportLink.download = `${trail.title}.md`;
  actions.append(continueButton, makeCards, editButton, exportLink);
  heading.append(actions);
  detail.append(heading);
  if (!steps.length) detail.append(node('p', '这条路径还没有步骤。', 'muted compact'));
  const ordered = node('ol', '', 'trail-steps');
  steps.forEach((step, index) => {
    const article = node('li', '', `trail-step${step.completed ? ' completed' : ''}`);
    article.id = `trail-step-${step.id}`;
    article.dataset.trailStep = step.id;
    const top = node('div', '', 'trail-step-top');
    const check = document.createElement('input');
    check.type = 'checkbox'; check.checked = Boolean(step.completed);
    check.setAttribute('aria-label', `完成 ${step.document_title}`);
    check.onchange = async () => {
      check.disabled = true;
      try {
        await api(`/api/trails/${encodeURIComponent(trail.id)}/steps/${encodeURIComponent(step.id)}`, {
          method: 'PATCH', body: JSON.stringify({ completed: check.checked }),
        });
        await openTrail(trail.id);
      } catch (error) { showError(error, '#trail-error'); check.disabled = false; check.checked = Boolean(step.completed); }
    };
    const label = node('label', '', 'trail-step-check');
    label.append(check, node('span', `第 ${index + 1} 步`));
    const source = node('a', step.document_title, 'trail-source');
    source.href = `/?document_id=${encodeURIComponent(step.document_id)}`;
    top.append(label, source);
    article.append(top, node('p', step.question || '尚未添加阅读问题。', 'trail-question'));
    if (step.notes) article.append(node('p', step.notes, 'trail-notes'));
    ordered.append(article);
  });
  detail.append(ordered);
}

async function openTrail(id) {
  const revision = ++trailRevision;
  $('#trail-error').hidden = true;
  try {
    const trail = await api(`/api/trails/${encodeURIComponent(id)}`);
    if (revision === trailRevision) renderTrailDetail(trail);
  } catch (error) { if (revision === trailRevision) showError(error, '#trail-error'); }
}

function renderTrailDraft() {
  const list = $('#trail-draft-list');
  list.replaceChildren();
  if (!trailDraft.length) {
    list.append(node('p', '没有可加入的文档。先从检索结果保存，或导入资料。', 'muted compact'));
    return;
  }
  trailDraft.forEach((step, index) => {
    const row = node('article', '', 'trail-draft-row');
    const top = node('div', '', 'trail-draft-top');
    const select = document.createElement('input');
    select.type = 'checkbox'; select.checked = step.selected;
    select.setAttribute('aria-label', `选择 ${step.title}`);
    select.onchange = () => {
      step.selected = select.checked; question.disabled = notes.disabled = !select.checked;
      if (select.checked) row.classList.remove('muted-step'); else row.classList.add('muted-step');
    };
    const label = node('label', '', 'trail-draft-source');
    label.append(select, node('span', step.title));
    const controls = node('span', '', 'trail-order');
    const up = node('button', '↑', 'edit-doc'); up.type = 'button'; up.disabled = index === 0;
    const down = node('button', '↓', 'edit-doc'); down.type = 'button'; down.disabled = index === trailDraft.length - 1;
    up.setAttribute('aria-label', `上移 ${step.title}`); down.setAttribute('aria-label', `下移 ${step.title}`);
    up.onclick = () => { [trailDraft[index - 1], trailDraft[index]] = [trailDraft[index], trailDraft[index - 1]]; renderTrailDraft(); };
    down.onclick = () => { [trailDraft[index + 1], trailDraft[index]] = [trailDraft[index], trailDraft[index + 1]]; renderTrailDraft(); };
    controls.append(up, down); top.append(label, controls);
    const questionLabel = node('label', '这一步要回答的问题', 'trail-question-label');
    const question = document.createElement('textarea');
    question.rows = 2; question.maxLength = 1000; question.required = step.selected;
    question.placeholder = '例如：哪些做法可以在本周开始？'; question.value = step.question || '';
    question.disabled = !step.selected;
    question.oninput = () => { step.question = question.value; };
    questionLabel.append(question);
    const notesLabel = node('label', '阅读笔记（可选）', 'trail-question-label');
    const notes = document.createElement('textarea');
    notes.rows = 2; notes.maxLength = 4000;
    notes.placeholder = '记录想法、摘记或读完后的行动。'; notes.value = step.notes || '';
    notes.disabled = !step.selected;
    notes.oninput = () => { step.notes = notes.value; };
    row.append(top, questionLabel, notesLabel);
    notesLabel.append(notes);
    list.append(row);
  });
}

function openTrailComposer(sourceDocuments = null, trail = null, selectAll = true) {
  editingTrailId = trail?.id || null;
  $('#trail-dialog-title').textContent = trail ? '编辑阅读路径' : '新建阅读路径';
  $('#trail-title-input').value = trail?.title || '';
  $('#trail-form-error').hidden = true;
  trailDraft = trail
    ? trail.steps.map(step => ({ ...step, title: step.document_title, selected: true }))
    : (sourceDocuments || documents).map(doc => ({ id: null, document_id: doc.id, title: doc.title, question: '', completed: false, selected: selectAll }));
  renderTrailDraft();
  $('#trail-dialog').showModal();
  $('#trail-title-input').focus();
}

$('#trail-form').onsubmit = async event => {
  event.preventDefault();
  const selected = trailDraft.filter(step => step.selected);
  if (!selected.length) { $('#trail-form-error').textContent = '请至少选择一份文档。'; $('#trail-form-error').hidden = false; return; }
  if (selected.some(step => !step.question?.trim())) { $('#trail-form-error').textContent = '请为每个阅读步骤写下一个问题。'; $('#trail-form-error').hidden = false; return; }
  const payload = { title: $('#trail-title-input').value.trim(), steps: selected.map(step => ({ id: step.id, document_id: step.document_id, question: step.question.trim(), notes: (step.notes || '').trim() })) };
  if (!payload.title) { $('#trail-form-error').textContent = '请填写路径名称。'; $('#trail-form-error').hidden = false; return; }
  const button = $('#save-trail'); button.disabled = true; $('#trail-form-error').hidden = true;
  try {
    const path = editingTrailId ? `/api/trails/${encodeURIComponent(editingTrailId)}` : '/api/trails';
    const saved = await api(path, { method: editingTrailId ? 'PUT' : 'POST', body: JSON.stringify(payload) });
    $('#trail-dialog').close(); setScreen('trails'); await loadTrails(); renderTrailDetail(saved);
  } catch (error) { showError(error, '#trail-form-error'); }
  finally { button.disabled = false; }
};

function cardSourceId(card) { return card.source_document_id || card.document_id || ''; }
function flashcardExcerpt(doc, limit = 1200) {
  const body = (doc?.body || '').trim();
  const firstBlock = body.split(/\n\s*\n/)[0].trim();
  return (firstBlock || body).slice(0, limit);
}
function populateFlashcardSources(selectedId = '') {
  const select = $('#flashcard-document');
  select.replaceChildren(...documents.map(doc => {
    const option = node('option', doc.title); option.value = doc.id; return option;
  }));
  select.value = documents.some(doc => doc.id === selectedId) ? selectedId : (documents[0]?.id || '');
}
function populateFlashcardSets(selectedId = '') {
  for (const selector of ['#flashcard-set', '#review-card-set']) {
    const select = $(selector);
    if (!select) continue;
    const previous = selectedId || select.value || 'default';
    select.replaceChildren(...flashcardSets.map(set => {
      const option = node('option', `${set.title}（${set.card_count}）`); option.value = set.id; return option;
    }));
    select.value = flashcardSets.some(set => set.id === previous) ? previous : (flashcardSets[0]?.id || 'default');
  }
  const filter = $('#flashcard-set-filter'), filterValue = filter.value;
  filter.replaceChildren(node('option', '全部卡片集'));
  filter.options[0].value = '';
  for (const set of flashcardSets) {
    const option = node('option', set.title); option.value = set.id; filter.append(option);
  }
  filter.value = flashcardSets.some(set => set.id === filterValue) ? filterValue : '';
}
function openFlashcardSetDialog(target) {
  flashcardSetCreateTarget = target;
  $('#flashcard-set-title').value = '';
  $('#flashcard-set-error').hidden = true;
  $('#flashcard-set-dialog').showModal();
  $('#flashcard-set-title').focus();
}
function populateFlashcardTrails(selectedTrailId = '', selectedStepId = '') {
  const select = $('#flashcard-trail');
  select.replaceChildren(node('option', '不关联路径'));
  select.options[0].value = '';
  for (const trail of trails) {
    const option = node('option', trail.title); option.value = trail.id; select.append(option);
  }
  select.value = trails.some(trail => trail.id === selectedTrailId) ? selectedTrailId : '';
  populateFlashcardSteps(selectedStepId);
}
function populateFlashcardSteps(selectedStepId = '') {
  const trail = trails.find(item => item.id === $('#flashcard-trail').value), select = $('#flashcard-step');
  select.replaceChildren(node('option', '不关联具体条目'));
  select.options[0].value = '';
  for (const [index, step] of (trail?.steps || []).entries()) {
    const option = node('option', `${index + 1}. ${step.document_title}${step.question ? ` · ${step.question}` : ''}`);
    option.value = step.id; option.dataset.documentId = step.document_id; select.append(option);
  }
  select.value = (trail?.steps || []).some(step => step.id === selectedStepId) ? selectedStepId : '';
  const step = trail?.steps?.find(item => item.id === select.value);
  if (step) $('#flashcard-document').value = step.document_id;
}
function startNewFlashcard(documentId = '') {
  editingFlashcardId = null;
  $('#flashcard-form-title').textContent = '创建卡片';
  $('#flashcard-document').disabled = false; $('#flashcard-trail').disabled = false; $('#flashcard-step').disabled = false;
  $('#flashcard-prompt').value = ''; $('#flashcard-answer').value = ''; $('#flashcard-passage').value = '';
  $('#flashcard-set').value = $('#review-card-set').value || 'default';
  populateFlashcardSources(documentId);
  populateFlashcardTrails();
  $('#flashcard-prompt').focus();
}
function startFlashcardFromQuote(item) {
  setScreen('flashcards');
  startNewFlashcard(item.document_id);
  $('#flashcard-prompt').value = '这段原文说明了什么？';
  $('#flashcard-passage').value = item.quote || item.body || '';
  $('#flashcard-answer').focus();
}
function editFlashcard(card) {
  editingFlashcardId = card.id || card.card_id;
  $('#flashcard-form-title').textContent = '编辑卡片';
  populateFlashcardSources(cardSourceId(card));
  populateFlashcardTrails(card.trail_id || '', card.trail_step_id || '');
  $('#flashcard-document').disabled = true; $('#flashcard-trail').disabled = true; $('#flashcard-step').disabled = true;
  $('#flashcard-prompt').value = card.prompt || '';
  $('#flashcard-answer').value = card.answer || '';
  $('#flashcard-passage').value = card.passage || '';
  $('#flashcard-set').value = card.set_id || 'default';
  $('#flashcard-form').scrollIntoView({ behavior: 'smooth', block: 'nearest' });
}
function renderFlashcardList() {
  const list = $('#flashcard-list'); list.replaceChildren();
  if (!flashcards.length) {
    list.append(node('p', '还没有闪卡。勾选资料后可以批量生成，也可以从路径问题或一段引文开始。', 'muted compact'));
    return;
  }
  for (const card of flashcards) {
    const row = node('article', '', 'flashcard-list-item'), top = node('div', '', 'flashcard-list-top');
    const prompt = node('button', card.prompt, 'flashcard-open'); prompt.type = 'button'; prompt.onclick = () => editFlashcard(card);
    const edit = node('button', '编辑', 'edit-doc'); edit.type = 'button'; edit.onclick = () => editFlashcard(card);
    top.append(prompt, edit); row.append(top, node('p', card.answer, 'flashcard-answer-preview'));
    const links = node('div', '', 'flashcard-provenance');
    const source = node('a', card.source_title || cardSourceId(card) || '来源资料');
    source.href = card.source_url || `/?document_id=${encodeURIComponent(cardSourceId(card))}`;
    links.append(source);
    const trailUrl = card.trail_item_url || card.trail_url;
    if (trailUrl) { const trail = node('a', card.trail_title || '阅读路径条目'); trail.href = trailUrl; links.append(trail); }
    row.append(node('p', card.set_title || '默认卡片集', 'muted compact'), links); list.append(row);
  }
}
function renderFlashcardCount(dueCount = dueFlashcards.length, totalCount = flashcards.length) {
  $('#flashcard-count').textContent = `${dueCount} 张到期 · 共 ${totalCount} 张卡片`;
  $('#review-due').disabled = dueCount === 0;
  $('#review-all').disabled = totalCount === 0;
  $('#review-unmastered').disabled = !flashcards.some(card => !card.mastered);
}
function flashcardDateKey(card) {
  const date = new Date(card.due_at || card.next_review_at || '');
  if (Number.isNaN(date.getTime())) return '未安排';
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}-${String(date.getDate()).padStart(2, '0')}`;
}
function renderFlashcardStats() {
  const stats = $('#flashcard-stats');
  if (!stats) return;
  const values = [
    ['卡片总数', flashcardStats?.total_count ?? flashcards.length],
    ['待复习', flashcardStats?.due_count ?? dueFlashcards.length],
    ['今日已复习', flashcardStats?.reviewed_today ?? 0],
  ];
  stats.replaceChildren(...values.map(([label, value]) => {
    const item = node('article', '', 'flashcard-stat');
    item.append(node('span', label), node('strong', `${value} 张`));
    return item;
  }));
}
function dateGroupLabel(dateKey, today) {
  if (dateKey === '未安排') return dateKey;
  if (dateKey < today) return `逾期 · ${dateKey}`;
  if (dateKey === today) return `今天 · ${dateKey}`;
  const tomorrowDate = new Date(); tomorrowDate.setDate(tomorrowDate.getDate() + 1);
  const tomorrow = `${tomorrowDate.getFullYear()}-${String(tomorrowDate.getMonth() + 1).padStart(2, '0')}-${String(tomorrowDate.getDate()).padStart(2, '0')}`;
  return dateKey === tomorrow ? `明天 · ${dateKey}` : dateKey;
}
function renderFlashcardSchedule() {
  const container = $('#flashcard-due-groups');
  if (!container) return;
  container.replaceChildren();
  const groups = new Map();
  for (const card of flashcards) {
    const date = flashcardDateKey(card);
    if (!groups.has(date)) groups.set(date, []);
    groups.get(date).push(card);
  }
  if (!groups.size) {
    container.append(node('p', '还没有待复习卡片。阅读资料并摘录重点，即可建立第一张卡片。', 'muted compact'));
    return;
  }
  const todayDate = new Date();
  const today = `${todayDate.getFullYear()}-${String(todayDate.getMonth() + 1).padStart(2, '0')}-${String(todayDate.getDate()).padStart(2, '0')}`;
  const dueIds = new Set(dueFlashcards.map(card => card.id || card.card_id));
  const sortedDates = [...groups.keys()].sort((left, right) => {
    if (left === '未安排') return 1;
    if (right === '未安排') return -1;
    return left.localeCompare(right);
  });
  for (const date of sortedDates) {
    const cards = groups.get(date);
    const group = node('section', '', 'flashcard-due-group');
    group.dataset.date = date;
    const heading = node('div', '', 'flashcard-due-heading');
    const title = node('h3', dateGroupLabel(date, today));
    const reviewable = date !== '未安排' && date <= today ? cards.filter(card => dueIds.has(card.id || card.card_id)) : [];
    heading.append(title, node('span', `${cards.length} 张`, 'muted compact'));
    if (reviewable.length) {
      const review = node('button', `复习本组（${reviewable.length} 张）`, 'entry-button flashcard-group-review');
      review.type = 'button'; review.dataset.date = date;
      review.onclick = () => beginReview(reviewable);
      heading.append(review);
    }
    group.append(heading);
    const list = node('div', '', 'flashcard-due-list');
    for (const card of cards) {
      const row = node('article', '', 'flashcard-due-item');
      const question = node('strong', card.prompt || '未命名卡片');
      row.append(question);
      const sourceId = cardSourceId(card);
      const source = node('a', card.source_title || sourceId || '查看来源', 'flashcard-due-source');
      source.href = card.source_url || `/?document_id=${encodeURIComponent(sourceId)}`;
      row.append(source);
      const tags = Array.isArray(card.tags) ? card.tags : (typeof card.tags === 'string' ? card.tags.split(',').map(tag => tag.trim()).filter(Boolean) : []);
      if (tags.length) row.append(node('span', tags.join(' · '), 'flashcard-tags'));
      const isDue = dueIds.has(card.id || card.card_id);
      const open = node('button', isDue ? '复习此卡' : '尚未到期', 'flashcard-due-card');
      open.type = 'button'; open.disabled = !isDue;
      open.onclick = () => beginReview([card]);
      row.append(open);
      list.append(row);
    }
    group.append(list);
    container.append(group);
  }
}
async function loadFlashcards() {
  const revision = ++flashcardRevision;
  const filter = $('#flashcard-set-filter').value;
  const query = filter ? `?set_id=${encodeURIComponent(filter)}` : '';
  const [sets, all, due] = await Promise.all([
    api('/api/flashcard-sets'), api(`/api/flashcards${query}`), api(`/api/flashcards/due${query}`),
  ]);
  if (revision !== flashcardRevision) return;
  flashcardSets = Array.isArray(sets) ? sets : [];
  populateFlashcardSets();
  flashcards = Array.isArray(all) ? all : (all.cards || []);
  dueFlashcards = Array.isArray(due) ? due : (due.cards || []);
  renderFlashcardList();
  renderFlashcardCount(due.due_count ?? dueFlashcards.length, due.total_count ?? flashcards.length);
  renderFlashcardStats();
  renderFlashcardSchedule();
  populateFlashcardSources($('#flashcard-document').value);
  populateFlashcardTrails($('#flashcard-trail').value, $('#flashcard-step').value);
  api('/api/flashcards/stats').then(stats => {
    if (revision !== flashcardRevision) return;
    flashcardStats = stats;
    renderFlashcardStats();
  }).catch(() => {});
}
function renderReview() {
  const panel = $('#flashcard-review'); panel.replaceChildren(); panel.hidden = false;
  const card = reviewQueue[reviewPosition];
  if (!card) {
    panel.append(node('h2', '本轮复习完成'), node('p', '进度已保存，可以继续浏览卡片或稍后再来。', 'muted'));
    const close = node('button', '返回卡片列表', 'entry-button'); close.type = 'button';
    close.onclick = () => { panel.hidden = true; }; panel.append(close); return;
  }
  panel.append(node('p', `第 ${reviewPosition + 1} / ${reviewQueue.length} 张`, 'muted compact'));
  panel.append(node('h2', card.prompt));
  const reveal = node('button', reviewRevealed ? '答案与原文' : '显示答案和原文', 'primary'); reveal.type = 'button';
  reveal.onclick = () => { reviewRevealed = true; renderReview(); };
  panel.append(reveal);
  if (!reviewRevealed) return;
  panel.append(node('p', card.answer, 'review-answer'));
  panel.append(node('h3', '支持原文'));
  panel.append(node('blockquote', card.passage));
  const links = node('div', '', 'flashcard-provenance'), sourceId = cardSourceId(card);
  const source = node('a', card.source_title || sourceId || '查看来源');
  source.href = card.source_url || `/?document_id=${encodeURIComponent(sourceId)}`; links.append(source);
  const trailUrl = card.trail_item_url || card.trail_url;
  if (trailUrl) { const trail = node('a', card.trail_title || '查看阅读路径条目'); trail.href = trailUrl; links.append(trail); }
  panel.append(links);
  const ratings = node('div', '', 'review-ratings');
  for (const [confidence, label] of [['good', '掌握'], ['again', '需要再看']]) {
    const button = node('button', label, 'entry-button'); button.type = 'button';
    button.onclick = async () => {
      button.disabled = true;
      try {
        await api(`/api/flashcards/${encodeURIComponent(card.id || card.card_id)}/review`, {
          method: 'POST', body: JSON.stringify({ confidence }),
        });
        reviewPosition += 1; reviewRevealed = false;
        await loadFlashcards(); renderReview();
      } catch (error) { showError(error, '#flashcard-error'); button.disabled = false; }
    };
    ratings.append(button);
  }
  panel.append(node('p', '你对答案的把握如何？', 'muted compact'), ratings);
}
function beginReview(cards) {
  reviewQueue = [...cards]; reviewPosition = 0; reviewRevealed = false;
  if (!reviewQueue.length) { showError(new Error('目前没有需要复习的卡片。'), '#flashcard-error'); return; }
  $('#flashcard-error').hidden = true; renderReview();
  $('#flashcard-review').scrollIntoView({ behavior: 'smooth', block: 'center' });
}
$('#flashcards-nav').onclick = () => {
  setScreen('flashcards');
  loadFlashcards().catch(error => showError(error, '#flashcard-error'));
};
$('#flashcard-form').onsubmit = async event => {
  event.preventDefault();
  const sourceId = $('#flashcard-document').value;
  const trailId = $('#flashcard-trail').value, trailStepId = $('#flashcard-step').value;
  const content = {
    prompt: $('#flashcard-prompt').value.trim(), answer: $('#flashcard-answer').value.trim(),
    passage: $('#flashcard-passage').value.trim(),
  };
  const payload = editingFlashcardId ? { ...content, set_id: $('#flashcard-set').value } : {
    ...content, source_document_id: sourceId, set_id: $('#flashcard-set').value,
    ...(trailId && trailStepId ? { trail_id: trailId, trail_step_id: trailStepId } : {}),
  };
  const button = $('#save-flashcard'); button.disabled = true;
  try {
    const path = editingFlashcardId ? `/api/flashcards/${encodeURIComponent(editingFlashcardId)}` : '/api/flashcards';
    await api(path, { method: editingFlashcardId ? 'PATCH' : 'POST', body: JSON.stringify(payload) });
    $('#flashcard-error').hidden = true; startNewFlashcard(sourceId); await loadFlashcards();
  } catch (error) { showError(error, '#flashcard-error'); }
  finally { button.disabled = false; }
};
$('#reset-flashcard').onclick = () => startNewFlashcard($('#flashcard-document').value);
$('#flashcard-set-filter').onchange = () => loadFlashcards().catch(error => showError(error, '#flashcard-error'));
$('#new-flashcard-set').onclick = () => openFlashcardSetDialog('#flashcard-set');
$('#new-review-card-set').onclick = () => openFlashcardSetDialog('#review-card-set');
$('#flashcard-set-form').onsubmit = async event => {
  event.preventDefault();
  const button = $('#save-flashcard-set'); button.disabled = true;
  try {
    const set = await api('/api/flashcard-sets', {
      method: 'POST', body: JSON.stringify({ title: $('#flashcard-set-title').value.trim() }),
    });
    flashcardSets.push(set);
    populateFlashcardSets(set.id);
    $(flashcardSetCreateTarget).value = set.id;
    $('#flashcard-set-dialog').close();
    await loadFlashcards();
  } catch (error) { showError(error, '#flashcard-set-error'); }
  finally { button.disabled = false; }
};
$('#close-flashcard-set').onclick = $('#cancel-flashcard-set').onclick = () => $('#flashcard-set-dialog').close();
$('#flashcard-trail').onchange = () => populateFlashcardSteps();
$('#flashcard-step').onchange = () => populateFlashcardSteps($('#flashcard-step').value);
$('#use-trail-note').onclick = () => {
  const trail = trails.find(item => item.id === $('#flashcard-trail').value);
  const step = trail?.steps?.find(item => item.id === $('#flashcard-step').value);
  if (!step) { showError(new Error('先选择一条路径和其中的问题。'), '#flashcard-error'); return; }
  $('#flashcard-prompt').value = step.question || `阅读《${step.document_title}》后，记下一个值得回忆的问题。`;
  if (step.notes?.trim()) $('#flashcard-answer').value = step.notes.trim();
  const doc = documents.find(item => item.id === step.document_id);
  if (doc) $('#flashcard-passage').value = flashcardExcerpt(doc);
  $('#flashcard-error').hidden = true;
};
$('#use-source-excerpt').onclick = () => {
  const doc = documents.find(item => item.id === $('#flashcard-document').value);
  if (!doc) { showError(new Error('先选择来源资料。'), '#flashcard-error'); return; }
  $('#flashcard-passage').value = flashcardExcerpt(doc);
  $('#flashcard-error').hidden = true;
};
$('#generate-selected-cards').onclick = async () => {
  const sources = documents.filter(doc => selectedDocs.has(doc.id));
  if (!sources.length) { showError(new Error('先在左侧勾选一份或多份资料。'), '#flashcard-error'); return; }
  const button = $('#generate-selected-cards'); button.disabled = true;
  try {
    for (const doc of sources) {
      const passage = flashcardExcerpt(doc);
      if (!passage) continue;
      await api('/api/flashcards', { method: 'POST', body: JSON.stringify({
        prompt: `用自己的话概括《${doc.title}》的核心内容。`,
        answer: passage.slice(0, 500), passage, source_document_id: doc.id,
      }) });
    }
    await loadFlashcards(); $('#flashcard-error').hidden = true;
  } catch (error) { showError(error, '#flashcard-error'); }
  finally { button.disabled = false; }
};
$('#generate-trail-cards').onclick = async () => {
  const trailId = $('#flashcard-trail').value;
  if (!trailId) { showError(new Error('先选择一条阅读路径。'), '#flashcard-error'); return; }
  const button = $('#generate-trail-cards'); button.disabled = true;
  try {
    await api(`/api/flashcards/from-trail/${encodeURIComponent(trailId)}`, { method: 'POST', body: JSON.stringify({}) });
    await loadFlashcards(); $('#flashcard-error').hidden = true;
  } catch (error) { showError(error, '#flashcard-error'); }
  finally { button.disabled = false; }
};
$('#review-due').onclick = () => beginReview(dueFlashcards);
$('#review-all').onclick = () => beginReview(flashcards);
$('#review-unmastered').onclick = async () => {
  const filter = $('#flashcard-set-filter').value;
  const query = new URLSearchParams({ unmastered: 'true' });
  if (filter) query.set('set_id', filter);
  try { beginReview(await api(`/api/flashcards?${query.toString()}`)); }
  catch (error) { showError(error, '#flashcard-error'); }
};

$('#search-nav').onclick = () => setScreen('search');
$('#source-comparisons-nav').onclick = async () => {
  setScreen('source-comparisons');
  $('#source-comparison-error').hidden = true;
  try {
    await loadSourceComparisonList();
    if (activeSourceComparison && sourceComparisons.some(item => item.id === activeSourceComparison.id)) {
      await openSourceComparison(activeSourceComparison.id);
    } else {
      $('#source-comparison-detail').hidden = true;
      $('#source-comparison-empty').hidden = false;
    }
  } catch (error) { showError(error, '#source-comparison-error'); }
};
$('#create-source-comparison').onclick = createSourceComparison;
$('#source-comparison-new').onclick = createSourceComparison;
$('#source-comparison-title').onchange = async () => {
  if (!activeSourceComparison) return;
  const title = $('#source-comparison-title').value.trim();
  if (!title || title === activeSourceComparison.title) {
    $('#source-comparison-title').value = activeSourceComparison.title;
    return;
  }
  try {
    activeSourceComparison = await api(`/api/source-comparisons/${encodeURIComponent(activeSourceComparison.id)}`, {
      method: 'PATCH', body: JSON.stringify({ title }),
    });
    await loadSourceComparisonList();
    renderSourceComparisonEditor(activeSourceComparison);
    setSourceComparisonStatus('对照表名称已保存');
  } catch (error) {
    $('#source-comparison-title').value = activeSourceComparison.title;
    showError(error, '#source-comparison-error');
  }
};
async function addSourceComparisonDimension() {
  if (!activeSourceComparison) return;
  const input = $('#source-comparison-dimension-name'), name = input.value.trim();
  if (!name) { input.focus(); setSourceComparisonStatus('请输入维度名称'); return; }
  const button = $('#source-comparison-add-dimension'); button.disabled = true;
  try {
    activeSourceComparison = await api(`/api/source-comparisons/${encodeURIComponent(activeSourceComparison.id)}/dimensions`, {
      method: 'POST', body: JSON.stringify({ name }),
    });
    input.value = '';
    await loadSourceComparisonList();
    renderSourceComparisonEditor(activeSourceComparison);
    setSourceComparisonStatus('已新增比较维度');
  } catch (error) { showError(error, '#source-comparison-error'); }
  finally { button.disabled = false; }
}
$('#source-comparison-add-dimension').onclick = addSourceComparisonDimension;
$('#source-comparison-dimension-name').onkeydown = event => {
  if (event.key === 'Enter') { event.preventDefault(); addSourceComparisonDimension(); }
};
$('#source-favorites-nav').onclick = () => {
  setScreen('source-favorites');
  $('#source-favorites-error').hidden = true;
  loadSourceFavorites().catch(error => showError(error, '#source-favorites-error'));
};
$('#source-favorites-search').oninput = renderSourceFavorites;
$('#trails-nav').onclick = () => { setScreen('trails'); loadTrails().catch(error => showError(error, '#trail-error')); };
$('#reading-queue-nav').onclick = () => {
  setScreen('reading-queue');
  loadReadingQueue().catch(error => showError(error, '#queue-error'));
};
$('#reading-notes-nav').onclick = () => {
  setScreen('reading-notes');
  loadReadingNotes();
};
$('#reading-glossary-nav').onclick = () => {
  setScreen('reading-glossary');
  loadReadingGlossary();
};
$('#reading-summaries-nav').onclick = async () => {
  setScreen('reading-summaries');
  $('#reading-summaries-error').hidden = true;
  try {
    await loadReadingSummaries();
    if (activeReadingSummary) await openReadingSummary(activeReadingSummary.id);
  } catch (error) { showError(error, '#reading-summaries-error'); }
};
$('#reading-notes-source').onchange = () => loadReadingNotes();
$('#reading-notes-search').oninput = () => {
  clearTimeout(readingNotesSearchTimer);
  readingNotesSearchTimer = setTimeout(() => loadReadingNotes(), 180);
};
$('#reading-glossary-source').onchange = () => loadReadingGlossary();
$('#reading-glossary-search').oninput = () => {
  clearTimeout(readingGlossarySearchTimer);
  readingGlossarySearchTimer = setTimeout(() => loadReadingGlossary(), 180);
};
$('#queue-status-filter').onchange = () => loadReadingQueue().catch(error => showError(error, '#queue-error'));
$('#queue-sort').onchange = () => loadReadingQueue().catch(error => showError(error, '#queue-error'));
let queueTopicFilterTimer = null;
$('#queue-topic-filter').oninput = () => {
  clearTimeout(queueTopicFilterTimer);
  queueTopicFilterTimer = setTimeout(() => loadReadingQueue().catch(error => showError(error, '#queue-error')), 180);
};
$('#queue-daily').onclick = async () => {
  const button = $('#queue-daily'); button.disabled = true;
  try {
    const data = await api('/api/reading-queue/daily', { method: 'POST', body: JSON.stringify({ limit: 5 }) });
    queueItems = Array.isArray(data) ? data : (data.items || []);
    renderQueueItems();
    $('#queue-error').hidden = !queueItems.length;
    if (!queueItems.length) showError(new Error('今日没有到期或待读资料，队列已为你保持清爽。'), '#queue-error');
  } catch (error) { showError(error, '#queue-error'); }
  finally { button.disabled = false; }
};
$('#queue-enqueue-close').onclick = $('#queue-enqueue-cancel').onclick = () => $('#queue-enqueue-dialog').close();
$('#queue-enqueue-form').onsubmit = async event => {
  event.preventDefault();
  const payload = {
    document_id: $('#queue-enqueue-id').value,
    priority: Number($('#queue-enqueue-priority').value),
    topic: $('#queue-enqueue-topic').value.trim(),
    due_date: $('#queue-enqueue-due').value,
    status: $('#queue-enqueue-status').value,
    estimated_minutes: Number($('#queue-enqueue-estimate').value),
    notes: $('#queue-enqueue-notes').value.trim(),
  };
  try {
    await api('/api/reading-queue', { method: 'POST', body: JSON.stringify(payload) });
    $('#queue-enqueue-dialog').close(); setScreen('reading-queue'); await loadReadingQueue();
  } catch (error) {
    if (error.status === 409) {
      try {
        const existing = await api('/api/reading-queue');
        const match = existing.find(item => item.document_id === payload.document_id);
        if (match) { $('#queue-enqueue-dialog').close(); setScreen('reading-queue'); await loadReadingQueue(); await continueQueueItem(match); return; }
      } catch (lookupError) { showError(lookupError, '#queue-enqueue-error'); return; }
    }
    showError(error, '#queue-enqueue-error');
  }
};
$('#new-trail').onclick = () => openTrailComposer(documents, null, false);
$('#close-trail-dialog').onclick = $('#cancel-trail').onclick = () => $('#trail-dialog').close();
$('#quote-boards-nav').onclick = async () => {
  setScreen('quote-boards');
  try { await loadQuoteBoards(); if (activeQuoteBoardId) await openQuoteBoard(activeQuoteBoardId); else $('#quote-board-detail').hidden = true; }
  catch (error) { showError(error, '#quote-board-error'); }
};
$('#evidence-collections-nav').onclick = async () => {
  setScreen('evidence-collections');
  try { await loadEvidenceCollections(); if (activeEvidenceCollectionId) await openEvidenceCollection(activeEvidenceCollectionId); else $('#evidence-collection-detail').hidden = true; }
  catch (error) { showError(error, '#evidence-collection-error'); }
};
$('#new-quote-board').onclick = openNewQuoteBoard;
$('#close-quote-board-dialog').onclick = $('#cancel-quote-board').onclick = () => $('#quote-board-dialog').close();
$('#close-save-quote').onclick = $('#cancel-save-quote').onclick = () => $('#save-quote-dialog').close();
$('#new-evidence-collection').onclick = () => { $('#evidence-collection-name-input').value = ''; $('#evidence-collection-form-error').hidden = true; $('#evidence-collection-dialog').showModal(); };
$('#close-evidence-collection-dialog').onclick = $('#cancel-evidence-collection').onclick = () => $('#evidence-collection-dialog').close();
$('#evidence-collection-form').onsubmit = async event => {
  event.preventDefault();
  const submit = $('#evidence-collection-form button[type="submit"]'); submit.disabled = true;
  try {
    const created = await api('/api/highlight-notebooks', { method: 'POST', body: JSON.stringify({ name: $('#evidence-collection-name-input').value.trim() }) });
    $('#evidence-collection-dialog').close();
    await loadEvidenceCollections(); setScreen('evidence-collections'); await openEvidenceCollection(created.id);
  } catch (error) { showError(error, '#evidence-collection-form-error'); }
  finally { submit.disabled = false; }
};
$('#save-excerpt-collection').onchange = () => {
  const create = $('#save-excerpt-collection').value === '__new__';
  $('#save-excerpt-new-collection').hidden = !create;
  $('#save-excerpt-new-collection').required = create;
};
$('#save-excerpt-form').onsubmit = async event => {
  event.preventDefault();
  const submit = $('#save-excerpt-form button[type="submit"]'); submit.disabled = true;
  try {
    let collectionId = $('#save-excerpt-collection').value;
    if (collectionId === '__new__') {
      const created = await api('/api/highlight-notebooks', { method: 'POST', body: JSON.stringify({ name: $('#save-excerpt-new-collection').value.trim() }) });
      collectionId = created.id;
    }
    const result = await api(`/api/highlight-notebooks/${encodeURIComponent(collectionId)}/excerpts`, {
      method: 'POST', body: JSON.stringify({
        document_id: excerptToSave.document_id,
        version: excerptToSave.version,
        start: excerptToSave.start,
        end: excerptToSave.end,
        quote: excerptToSave.quote,
        citation_id: excerptToSave.citation_id,
        note: $('#save-excerpt-note').value.trim(),
      })
    });
    await loadEvidenceCollections();
    activeEvidenceCollectionId = collectionId;
    $('#save-excerpt-dialog').close();
    if (result.duplicate) $('#reading-status').textContent = '这段原文已在主题笔记中。';
    else $('#reading-status').textContent = '已保存到主题笔记。';
    void refreshReaderHighlights();
    if (!$('#evidence-collections-screen').hidden) await openEvidenceCollection(collectionId);
  } catch (error) { showError(error, '#save-excerpt-error'); }
  finally { submit.disabled = false; }
};
$('#close-save-excerpt').onclick = $('#cancel-save-excerpt').onclick = () => $('#save-excerpt-dialog').close();

async function initialize() {
  try {
    const health = await api('/api/health'); $('#health').textContent = '本地索引已就绪';
    if (!health.model_configured) $('#mode option[value=model]').textContent = '智能体检索 · 尚未配置服务';
    if (!health.embedding_configured) $('#retrieval-method option[value=hybrid]').textContent = '混合检索 · 未配置向量时仅 BM25';
    await Promise.all([loadLibrary(true), loadHistory(), loadTrails(), loadQuoteBoards(), loadEvidenceCollections(), loadSourceComparisonList(), loadReadingHistory(), loadReadingExportSources()]);
    await loadFlashcards();
    const parameters = new URLSearchParams(location.search || '');
    const trailId = parameters.get('trail_id'), stepId = parameters.get('step_id');
    if (trailId) {
      setScreen('trails');
      await openTrail(trailId);
      if (stepId) {
        const origin = document.getElementById(`trail-step-${stepId}`);
        if (origin) { origin.classList.add('flashcard-origin'); origin.scrollIntoView({ behavior: 'smooth', block: 'center' }); }
      }
    }
    const comparisonId = parameters.get('comparison_id');
    if (comparisonId) await openComparison(comparisonId);
    const sourceComparisonId = parameters.get('source_comparison_id');
    if (sourceComparisonId) {
      try { await openSourceComparison(sourceComparisonId); }
      catch (error) { setScreen('source-comparisons'); showError(error, '#source-comparison-error'); }
    }
    const documentId = parameters.get('document_id');
    const readingLink = documentId && parameters.get('read') === '1';
    const passageLink = documentId && parameters.has('version') && parameters.has('start') && parameters.has('end');
    const paragraphLink = documentId && parameters.has('paragraph_id');
    if (readingLink) {
      await openDocumentReader(documentId, passageLink ? {
        version: Number(parameters.get('version')),
        start: Number(parameters.get('start')),
        end: Number(parameters.get('end')),
        citation_id: parameters.get('citation_id') || '',
      } : parameters.get('location_valid') === '0' ? { location_valid: false } : paragraphLink ? {
        version: parameters.has('version') ? Number(parameters.get('version')) : undefined,
        paragraph_id: parameters.get('paragraph_id'),
      } : null);
    } else if (passageLink) {
      await openSourcePassage(documentId, {
        version: Number(parameters.get('version')),
        start: Number(parameters.get('start')),
        end: Number(parameters.get('end')),
        citation_id: parameters.get('citation_id') || '',
      });
    }
    if (documentId && !trailId && !passageLink && !readingLink) {
      const source = documents.find(doc => doc.id === documentId);
      if (source && parameters.get('bilingual') === '1') {
        const targetLanguage = parameters.get('target_language') || 'Chinese';
        $('#bilingual-language').value = [...$('#bilingual-language').options].some(option => option.value === targetLanguage)
          ? targetLanguage : 'Chinese';
        openBilingualReader(source.id, $('#bilingual-language').value);
      } else if (source) openEditor(source);
    }
    if (location.pathname.startsWith('/workspace/')) {
      const revision = viewRevision, id = location.pathname.split('/').pop(), data = await api(`/api/workspace/${encodeURIComponent(id)}`);
      if (revision !== viewRevision) return;
      $('#workspace-title').textContent = data.entry.title; $('#workspace-description').textContent = data.entry.description;
      $('#workspace-docs').replaceChildren(...data.documents.map(renderCitation)); $('#workspace').hidden = false; $('#welcome').hidden = true;
    }
  } catch (error) { $('#health').textContent = '连接失败'; showError(error); }
}
globalThis.conceptMapWorkspace = {
  api,
  getSelectedDocuments: () => visibleDocuments().filter(doc => selectedDocs.has(doc.id)),
  openDocument: id => {
    const source = documents.find(doc => doc.id === id);
    if (source) openEditor(source);
  },
};
async function openSourcePassage(documentId, evidence) {
  const reader = $('#source-reader-dialog');
  const bilingualButton = $('#source-reader-bilingual');
  bilingualButton.hidden = true;
  bilingualButton.onclick = () => {
    reader.close();
    openBilingualReader(documentId);
  };
  $('#source-reader-error').hidden = true;
  $('#source-reader-body').value = '';
  $('#source-reader-meta').textContent = '正在载入已保存版本…';
  if (!reader.open) reader.showModal();
  try {
    const source = await api(`/api/documents/${encodeURIComponent(documentId)}/versions/${encodeURIComponent(evidence.version)}`);
    const latest = documents.find(item => item.id === documentId);
    bilingualButton.hidden = !latest || Number(latest.version) !== Number(source.version);
    const start = evidence.start, end = evidence.end;
    const codepoints = Array.from(source.body);
    if (!Number.isInteger(start) || !Number.isInteger(end) || start < 0 || end < start || end > codepoints.length) {
      throw new Error('原文位置超出已保存版本的范围。');
    }
    $('#source-reader-title').textContent = source.title;
    $('#source-reader-meta').textContent = `版本 ${source.version} · 字符 ${start}–${end}${evidence.citation_id ? ` · ${evidence.citation_id}` : ''}`;
    const body = $('#source-reader-body');
    body.value = source.body;
    body.focus();
    const utf16Start = codepoints.slice(0, start).join('').length;
    const utf16End = codepoints.slice(0, end).join('').length;
    body.setSelectionRange(utf16Start, utf16End);
    const line = codepoints.slice(0, start).filter(character => character === '\n').length;
    const lineHeight = parseFloat(getComputedStyle(body).lineHeight) || 20;
    body.scrollTop = Math.max(0, line - 3) * lineHeight;
  } catch (error) {
    $('#source-reader-meta').textContent = '';
    showError(error, '#source-reader-error');
  }
}

const readingProgressStates = new Map();
let readingProgressTimer = null;

function readingProgressState(documentId, progress = null) {
  const existing = readingProgressStates.get(documentId);
  if (existing) return existing;
  const state = {
    currentParagraphId: progress?.current_paragraph_id || null,
    readParagraphIds: new Set(progress?.read_paragraph_ids || []),
    paragraphCount: progress?.paragraph_count || 0,
    updatedAt: progress?.updated_at || null,
    revision: 0,
    savedRevision: 0,
    savePromise: Promise.resolve(),
  };
  readingProgressStates.set(documentId, state);
  return state;
}

function appendReadingProgressControls() {
  if ($('#reading-progress-toolbar')) return;
  const toolbar = node('div', '', 'dialog-actions reading-progress-toolbar');
  toolbar.id = 'reading-progress-toolbar';
  const summary = node('span', '', 'muted compact');
  summary.id = 'reading-progress-summary';
  const actions = node('div');
  const save = node('button', '保存进度', 'entry-button');
  save.type = 'button'; save.id = 'reading-save-progress';
  const markRead = node('button', '标记本段已读', 'entry-button');
  markRead.type = 'button'; markRead.id = 'reading-mark-read';
  const snooze = node('button', '加入稍后阅读', 'entry-button');
  snooze.type = 'button'; snooze.id = 'reading-snooze';
  actions.append(save, markRead, snooze);
  toolbar.append(summary, actions);
  $('#reading-layout').before(toolbar);
  save.onclick = () => saveCurrentReadingPosition(true);
  markRead.onclick = () => markCurrentReadingParagraph();
  snooze.onclick = () => addCurrentDocumentToLaterReading();
}

function readingParagraphs() {
  return [...$('#reading-body').querySelectorAll('[data-paragraph-id]')];
}

function visibleReadingParagraph() {
  const body = $('#reading-body');
  const bodyTop = body.getBoundingClientRect().top + 8;
  return readingParagraphs().find(paragraph => paragraph.getBoundingClientRect().bottom > bodyTop) || null;
}

function renderReadingProgress(documentId) {
  const reader = $('#reading-dialog');
  if (reader.dataset.documentId !== documentId) return;
  const state = readingProgressState(documentId);
  const count = state.readParagraphIds.size;
  const percent = state.paragraphCount ? Math.round(count * 100 / state.paragraphCount) : 0;
  const latestPosition = state.currentParagraphId ? `最近位置 ${state.currentParagraphId}` : '尚未记录位置';
  $('#reading-progress-summary').textContent = `已读 ${count}/${state.paragraphCount} 段（${percent}%） · ${latestPosition}`;
  $('#reading-mark-read').disabled = !state.currentParagraphId;
}

function setCurrentReadingParagraph(documentId, paragraphId) {
  if (!paragraphId) return;
  const state = readingProgressState(documentId);
  if (state.currentParagraphId === paragraphId) return;
  state.currentParagraphId = paragraphId;
  state.revision += 1;
  renderReadingProgress(documentId);
}

function persistReadingProgress(documentId) {
  const state = readingProgressState(documentId);
  state.savePromise = state.savePromise.catch(() => {}).then(async () => {
    if (state.savedRevision === state.revision) return null;
    const revision = state.revision;
    const result = await api(`/api/reading-progress/${encodeURIComponent(documentId)}`, {
      method: 'PATCH',
      body: JSON.stringify({
        current_paragraph_id: state.currentParagraphId,
        read_paragraph_ids: [...state.readParagraphIds],
      }),
    });
    if (revision === state.revision) {
      state.currentParagraphId = result.current_paragraph_id;
      state.readParagraphIds = new Set(result.read_paragraph_ids);
      state.paragraphCount = result.paragraph_count;
      state.updatedAt = result.updated_at;
      state.savedRevision = revision;
      renderReadingProgress(documentId);
      window.dispatchEvent(new CustomEvent('reading-progress-updated', { detail: result }));
    }
    return result;
  });
  return state.savePromise;
}

async function saveCurrentReadingPosition(showFeedback = false) {
  const reader = $('#reading-dialog');
  const documentId = reader.dataset.documentId;
  const state = readingProgressState(documentId);
  const paragraph = visibleReadingParagraph();
  setCurrentReadingParagraph(documentId, paragraph?.dataset.paragraphId || state.currentParagraphId);
  if (!state.currentParagraphId) {
    $('#reading-status').textContent = '没有可保存的段落位置。';
    return;
  }
  clearTimeout(readingProgressTimer);
  try {
    await persistReadingProgress(documentId);
    if (showFeedback && reader.dataset.documentId === documentId) $('#reading-status').textContent = '阅读进度已保存。';
  } catch (error) {
    if (reader.dataset.documentId === documentId) $('#reading-status').textContent = `进度保存失败：${error.message}`;
  }
}

async function markCurrentReadingParagraph() {
  const reader = $('#reading-dialog');
  const documentId = reader.dataset.documentId;
  if (reader.dataset.progressEnabled !== 'true') {
    $('#reading-status').textContent = '历史版本不支持保存阅读进度。';
    return;
  }
  const paragraph = visibleReadingParagraph();
  const state = readingProgressState(documentId);
  const paragraphId = paragraph?.dataset.paragraphId || state.currentParagraphId;
  if (!paragraphId) {
    $('#reading-status').textContent = '当前没有可标记的段落。';
    return;
  }
  state.currentParagraphId = paragraphId;
  state.readParagraphIds.add(paragraphId);
  state.revision += 1;
  renderReadingProgress(documentId);
  clearTimeout(readingProgressTimer);
  try {
    await persistReadingProgress(documentId);
    if (reader.dataset.documentId === documentId) $('#reading-status').textContent = `已标记 ${paragraphId} 为已读。`;
  } catch (error) {
    if (reader.dataset.documentId === documentId) $('#reading-status').textContent = `进度保存失败：${error.message}`;
  }
}

function tomorrowDate() {
  const tomorrow = new Date();
  tomorrow.setDate(tomorrow.getDate() + 1);
  return `${tomorrow.getFullYear()}-${String(tomorrow.getMonth() + 1).padStart(2, '0')}-${String(tomorrow.getDate()).padStart(2, '0')}`;
}

async function addCurrentDocumentToLaterReading() {
  const reader = $('#reading-dialog');
  const documentId = reader.dataset.documentId;
  const progressEnabled = reader.dataset.progressEnabled === 'true';
  const dueDate = tomorrowDate();
  const button = $('#reading-snooze');
  button.disabled = true;
  try {
    if (progressEnabled) await saveCurrentReadingPosition();
    const paragraphId = progressEnabled ? readingProgressState(documentId).currentParagraphId : null;
    try {
      await api('/api/reading-queue', {
        method: 'POST',
        body: JSON.stringify({ document_id: documentId, status: 'snoozed', due_date: dueDate }),
      });
    } catch (error) {
      if (error.status !== 409) throw error;
      await api(`/api/reading-queue/${encodeURIComponent(documentId)}`, {
        method: 'PATCH', body: JSON.stringify({ status: 'snoozed', due_date: dueDate }),
      });
    }
    if (paragraphId) {
      await api(`/api/reading-queue/${encodeURIComponent(documentId)}`, {
        method: 'PATCH', body: JSON.stringify({ paragraph_id: paragraphId }),
      });
    }
    if (reader.dataset.documentId === documentId) $('#reading-status').textContent = `已加入稍后阅读，${dueDate} 再提醒。`;
  } catch (error) {
    if (reader.dataset.documentId === documentId) $('#reading-status').textContent = `稍后阅读添加失败：${error.message}`;
  } finally {
    button.disabled = false;
  }
}

function appendReadingParagraphs(body, sourceText, targetParagraphId, highlightRange = null) {
  const parts = sourceText.split(/(\r?\n(?:[ \t]*\r?\n)+)/);
  const ranges = (Array.isArray(highlightRange) ? highlightRange : [highlightRange]).filter(Boolean);
  let paragraphNumber = 0;
  let pageNumber = null;
  let characterOffset = 0;
  let target = null;
  for (let index = 0; index < parts.length; index += 1) {
    const part = parts[index];
    const partLength = Array.from(part).length;
    if (index % 2 === 1 || !part.trim()) {
      body.append(document.createTextNode(part));
      characterOffset += partLength;
      continue;
    }
    paragraphNumber += 1;
    const paragraphId = `p${String(paragraphNumber).padStart(4, '0')}`;
    const pageHeading = /^\s*#{1,6}\s*第\s*(\d+)\s*页\s*$/.exec(part);
    if (pageHeading) pageNumber = Number(pageHeading[1]);
    const paragraph = node('span', '', paragraphId === targetParagraphId ? 'reading-highlight' : '');
    paragraph.dataset.paragraphId = paragraphId;
    if (pageNumber !== null) paragraph.dataset.pageNumber = String(pageNumber);
    const partStart = characterOffset, partEnd = characterOffset + partLength;
    const characters = Array.from(part);
    const overlapping = ranges.filter(range => range.start < partEnd && range.end > partStart);
    if (overlapping.length) {
      const boundaries = new Set([0, partLength]);
      for (const range of overlapping) {
        boundaries.add(Math.max(0, range.start - partStart));
        boundaries.add(Math.min(partLength, range.end - partStart));
      }
      const offsets = [...boundaries].sort((a, b) => a - b);
      for (let boundary = 0; boundary < offsets.length - 1; boundary += 1) {
        const segmentStart = offsets[boundary], segmentEnd = offsets[boundary + 1];
        if (segmentStart === segmentEnd) continue;
        const absoluteStart = partStart + segmentStart, absoluteEnd = partStart + segmentEnd;
        const covering = overlapping.filter(range => range.start < absoluteEnd && range.end > absoluteStart);
        const text = characters.slice(segmentStart, segmentEnd).join('');
        if (!covering.length) {
          paragraph.append(document.createTextNode(text));
          continue;
        }
        const active = covering.some(range => range.active);
        const mark = node('mark', text, `reading-highlight${active ? ' reading-highlight-active' : ''}`);
        mark.dataset.highlightIds = covering.map(range => range.excerptId).filter(Boolean).join(' ');
        paragraph.append(mark);
        if (!target && active) target = mark;
      }
    } else {
      paragraph.textContent = part;
    }
    body.append(paragraph);
    if (paragraphId === targetParagraphId) target = paragraph;
    characterOffset = partEnd;
  }
  return target;
}

async function loadSourceHighlights(documentId) {
  const notebooks = await api('/api/highlight-notebooks');
  const populated = notebooks.filter(notebook => notebook.excerpt_count > 0);
  const collections = await Promise.all(populated.map(notebook =>
    api(`/api/highlight-notebooks/${encodeURIComponent(notebook.id)}?source_document_id=${encodeURIComponent(documentId)}`)));
  return collections.flatMap(collection => (collection.excerpts || []).map(item => ({
    ...item,
    notebook_id: collection.id,
    notebook_name: collection.name,
  })));
}

function validReaderHighlightRanges(excerpts, source) {
  const characters = Array.from(source.body);
  return excerpts.filter(item => {
    if (item.version !== source.version || (item.digest && item.digest !== source.digest)) return false;
    if (!Number.isInteger(item.start) || !Number.isInteger(item.end) || item.start < 0 || item.end <= item.start || item.end > characters.length) return false;
    return characters.slice(item.start, item.end).join('') === item.quote;
  }).map(item => ({
    start: item.start,
    end: item.end,
    excerptId: item.excerpt_id || item.id,
  }));
}

function renderReaderHighlights(excerpts, validRanges, documentId, loadError = false) {
  const list = $('#reading-highlights');
  if (!list) return;
  const cards = excerpts.map(item => {
    const excerptId = item.excerpt_id || item.id;
    const card = node('article', '', 'reading-saved-excerpt');
    card.append(node('strong', item.notebook_name || '主题笔记', 'reading-saved-excerpt-topic'));
    card.append(node('blockquote', item.quote, 'reading-saved-excerpt-quote'));
    if (item.note || item.annotation) card.append(node('p', `我的批注：${item.note || item.annotation}`, 'reading-saved-excerpt-note'));
    card.append(node('small', `版本 ${item.version} · 字符 ${item.start}–${item.end}`, 'muted compact'));
    const locate = node('button', '回到原文', 'entry-button');
    locate.type = 'button';
    locate.onclick = () => {
      const range = validRanges.find(value => value.excerptId === excerptId);
      if (!range) {
        openDocumentReader(documentId, item);
        return;
      }
      const mark = [...$('#reading-body').querySelectorAll('mark[data-highlight-ids]')]
        .find(element => element.dataset.highlightIds.split(' ').includes(excerptId));
      if (mark) {
        mark.scrollIntoView({ block: 'center' });
        $('#reading-status').textContent = `已定位到“${item.notebook_name || '主题笔记'}”中的摘录。`;
      }
    };
    card.append(locate);
    return card;
  });
  if (loadError) list.replaceChildren(node('p', '暂时无法载入已保存的主题摘录。', 'muted compact'), ...cards);
  else list.replaceChildren(node('h3', `本资料的主题摘录（${excerpts.length}）`), ...(cards.length ? cards : [node('p', '此资料还没有已保存摘录。选中文字即可加入主题笔记。', 'muted compact')]));
}

async function refreshReaderHighlights() {
  const reader = $('#reading-dialog'), body = $('#reading-body');
  const documentId = reader.dataset.documentId;
  if (!documentId || !reader.open) return;
  const sourceText = body.textContent;
  const scrollTop = body.scrollTop;
  const currentParagraph = visibleReadingParagraph()?.dataset.paragraphId || readingProgressState(documentId).currentParagraphId;
  const excerpts = await loadSourceHighlights(documentId);
  const source = { body: sourceText, version: Number(reader.dataset.version), digest: reader.dataset.digest };
  const ranges = validReaderHighlightRanges(excerpts, source);
  body.replaceChildren();
  appendReadingParagraphs(body, sourceText, currentParagraph, ranges);
  body.scrollTop = scrollTop;
  renderReaderHighlights(excerpts, ranges, documentId);
}

function scheduleReadingProgressSave() {
  const reader = $('#reading-dialog'), body = $('#reading-body');
  if (reader.dataset.progressEnabled !== 'true' || reader.dataset.trackProgress !== 'true') return;
  const documentId = reader.dataset.documentId;
  const paragraphId = visibleReadingParagraph()?.dataset.paragraphId;
  if (!paragraphId) return;
  setCurrentReadingParagraph(documentId, paragraphId);
  clearTimeout(readingProgressTimer);
  readingProgressTimer = setTimeout(() => {
    persistReadingProgress(documentId).then(() => {
      if (reader.dataset.documentId === documentId) $('#reading-status').textContent = '阅读位置已自动保存。';
    }).catch(error => {
      if (reader.dataset.documentId === documentId) $('#reading-status').textContent = `进度保存失败：${error.message}`;
    });
  }, 450);
}

$('#reading-body').addEventListener('scroll', scheduleReadingProgressSave, { passive: true });
for (const eventName of ['wheel', 'touchmove', 'pointerdown']) {
  $('#reading-body').addEventListener(eventName, () => { $('#reading-dialog').dataset.trackProgress = 'true'; }, { passive: true });
}
$('#reading-body').addEventListener('keydown', event => {
  if (['ArrowDown', 'ArrowUp', 'PageDown', 'PageUp', 'Home', 'End', ' '].includes(event.key)) {
    $('#reading-dialog').dataset.trackProgress = 'true';
  }
});

async function openDocumentReader(documentId, evidence = null) {
  appendReadingProgressControls();
  const reader = $('#reading-dialog'), body = $('#reading-body');
  const previousDocumentId = reader.dataset.documentId;
  const revision = (Number(reader.dataset.revision) || 0) + 1;
  reader.dataset.revision = String(revision);
  clearTimeout(readingProgressTimer);
  if (previousDocumentId && reader.dataset.progressEnabled === 'true') {
    const previousState = readingProgressState(previousDocumentId);
    const paragraph = visibleReadingParagraph();
    setCurrentReadingParagraph(previousDocumentId, paragraph?.dataset.paragraphId || previousState.currentParagraphId);
    try {
      await persistReadingProgress(previousDocumentId);
    } catch (error) {
      if (previousDocumentId === documentId) {
        $('#reading-status').textContent = `进度保存失败：${error.message}`;
        return;
      }
    }
  }
  reader.dataset.progressEnabled = 'false';
  reader.dataset.trackProgress = 'false';
  reader.dataset.documentId = documentId;
  renderReaderFavoriteButton();
  $('#reading-status').textContent = '正在载入原文…';
  $('#reading-error').hidden = true;
  body.replaceChildren();
  if (!reader.open) reader.showModal();
  try {
    const [, versions, savedProgress] = await Promise.all([
      api(`/api/reading-history/${encodeURIComponent(documentId)}/open`, { method: 'POST' }),
      api(`/api/documents/${encodeURIComponent(documentId)}/versions`),
      api(`/api/reading-progress/${encodeURIComponent(documentId)}`),
    ]);
    await loadReadingHistory();
    loadReadingExportSources();
    const version = Number.isInteger(evidence?.version) ? evidence.version : versions[0]?.version;
    if (!Number.isInteger(version)) throw new Error('没有可阅读的原文版本。');
    const source = await api(`/api/documents/${encodeURIComponent(documentId)}/versions/${encodeURIComponent(version)}`);
    if (String(reader.dataset.revision) !== String(revision)) return;
    const state = readingProgressState(documentId, savedProgress);
    state.currentParagraphId = savedProgress.current_paragraph_id;
    state.readParagraphIds = new Set(savedProgress.read_paragraph_ids);
    state.paragraphCount = savedProgress.paragraph_count;
    state.updatedAt = savedProgress.updated_at;
    reader.dataset.progressEnabled = String(source.version === versions[0]?.version);
    reader.dataset.version = String(source.version);
    reader.dataset.digest = source.digest;
    $('#reading-title').textContent = source.title;
    $('#reading-meta').textContent = `版本 ${source.version} · ${Array.from(source.body).length} 字`;
    const characters = Array.from(source.body);
    const start = evidence?.start, end = evidence?.end;
    const hasCharacterRange = Number.isInteger(start) && Number.isInteger(end);
    const quotedTextMatches = !evidence?.quote || (hasCharacterRange && characters.slice(start, end).join('') === evidence.quote);
    const digestMatches = !evidence?.source_digest || evidence.source_digest === source.digest;
    const locationValid = evidence?.location_valid !== false && digestMatches;
    const validCharacterRange = locationValid && hasCharacterRange && quotedTextMatches && start >= 0 && end > start && end <= characters.length;
    const validParagraph = locationValid && !hasCharacterRange && evidence?.paragraph_id;
    const paragraphTarget = validParagraph ? evidence.paragraph_id : null;
    const mark = appendReadingParagraphs(body, source.body, paragraphTarget,
      validCharacterRange ? { start, end, active: true } : null);
    renderReadingProgress(documentId);
    if (validCharacterRange && mark) {
      $('#reading-status').textContent = '已定位到摘录原文。';
      mark.scrollIntoView({ block: 'center' });
    } else if (validParagraph && mark) {
      $('#reading-status').textContent = '已回到摘录所在段落。';
      mark.scrollIntoView({ block: 'center' });
    } else if (validParagraph) {
      $('#reading-status').textContent = '原文段落位置已失效，已保留摘录；请重新查找，不会跳到其他段落。';
    } else if (evidence && (hasCharacterRange || evidence.paragraph_id || evidence.location_valid === false)) {
      $('#reading-status').textContent = '原文位置已失效，已保留摘录；请重新查找，不会跳到其他段落。';
    } else {
      const savedParagraph = state.currentParagraphId && body.querySelector(`[data-paragraph-id="${CSS.escape(state.currentParagraphId)}"]`);
      const firstParagraph = readingParagraphs()[0];
      const target = savedParagraph || firstParagraph;
      if (target) {
        if (!state.currentParagraphId && reader.dataset.progressEnabled === 'true') state.currentParagraphId = target.dataset.paragraphId;
        requestAnimationFrame(() => {
          if (String(reader.dataset.revision) === String(revision)) target.scrollIntoView({ block: 'start' });
        });
      }
      $('#reading-status').textContent = state.currentParagraphId
        ? `已恢复到 ${state.currentParagraphId}，滚动后会自动保存。`
        : '选中原文中的文字，再点击“写读书笔记”或“收藏选中文字”。';
    }
    $('#reading-mark-read').disabled = reader.dataset.progressEnabled !== 'true';
    $('#reading-save-progress').disabled = reader.dataset.progressEnabled !== 'true';
    $('#reading-snooze').disabled = false;
    if (reader.dataset.progressEnabled !== 'true') $('#reading-progress-summary').textContent = '历史版本不记录阅读进度。';
    reader.dataset.trackProgress = 'false';
  } catch (error) { if (String(reader.dataset.revision) === String(revision)) showError(error, '#reading-error'); }
}

$('#reading-dialog').addEventListener('close', () => {
  clearTimeout(readingProgressTimer);
  const documentId = $('#reading-dialog').dataset.documentId;
  if (documentId && $('#reading-dialog').dataset.progressEnabled === 'true') {
    saveCurrentReadingPosition().catch(() => {});
  }
});

function updateCrossSourceScope() {
  const scope = $('#cross-source-scope').value;
  $('#cross-source-project-help').hidden = scope !== 'project';
  $('#cross-source-project-options').hidden = scope !== 'project';
  $('#cross-source-collection-label').hidden = scope !== 'collection';
  $('#cross-source-collection').hidden = scope !== 'collection';
  $('#cross-source-collection').required = scope === 'collection';
}

function renderCrossSourceEntryOptions() {
  const root = $('#cross-source-entry-options');
  root.replaceChildren();
  if (!entries.length) {
    root.append(node('p', '当前没有可用的项目入口。', 'muted compact'));
    return;
  }
  for (const entry of entries) {
    root.append(checkbox(entry.id, entry.title, selectedEntries.has(entry.id), selected => {
      if (selected) selectedEntries.add(entry.id);
      else selectedEntries.delete(entry.id);
      for (const label of $('#entries').children) {
        const input = label.children[0];
        if (input.value === entry.id) input.checked = selected;
      }
    }));
  }
}

function renderCrossSourceResults(result) {
  const root = $('#cross-source-results');
  root.replaceChildren();
  const groups = [
    ['exact_matches', '精确匹配', '原文精确匹配'],
    ['keyword_matches', '关键词检索', '关键词检索结果'],
  ];
  const total = groups.reduce((count, [key]) => count + result[key].length, 0);
  if (!total) {
    root.append(node('p', '没有找到其他资料中的原文位置。可以直接修改上方查询词再试。', 'cross-source-empty'));
    return;
  }
  for (const [key, title, label] of groups) {
    const matches = result[key];
    if (!matches.length) continue;
    const section = node('section', '', 'cross-source-group');
    section.append(node('h4', `${title} · ${matches.length}`));
    for (const match of matches) {
      const card = node('article', '', 'cross-source-result');
      const heading = node('div', '', 'cross-source-result-heading');
      heading.append(node('strong', match.title), node('span', label, 'cross-source-match-type'));
      const context = node('p', '', 'cross-source-context');
      context.append(document.createTextNode(match.before));
      context.append(node('mark', match.quote));
      context.append(document.createTextNode(match.after));
      const open = node('button', '打开匹配原文', 'entry-button');
      open.type = 'button';
      open.onclick = async () => {
        const reader = $('#reading-dialog');
        if (!crossSourceLookupState.origin) {
          const selected = selectionIn($('#reading-body'));
          crossSourceLookupState.origin = {
            documentId: reader.dataset.documentId,
            version: Number(reader.dataset.version),
            scrollTop: $('#reading-body').scrollTop,
            start: selected?.start,
            end: selected?.end,
          };
        }
        $('#cross-source-back').hidden = false;
        await openDocumentReader(match.document_id, {
          version: match.version, start: match.start, end: match.end,
        });
      };
      card.append(heading, context, open);
      section.append(card);
    }
    root.append(section);
  }
}

async function submitCrossSourceLookup(event) {
  event?.preventDefault();
  const query = $('#cross-source-query').value.trim();
  if (!query) { $('#cross-source-status').textContent = '请输入要查找的词句。'; return; }
  const scope = $('#cross-source-scope').value;
  const collectionId = $('#cross-source-collection').value;
  if (scope === 'collection' && !collectionId) {
    $('#cross-source-status').textContent = '请选择一个知识集合。';
    return;
  }
  const entryIds = scope === 'project' ? entries.filter(entry => selectedEntries.has(entry.id)).map(entry => entry.id) : null;
  const button = $('#cross-source-submit');
  if (scope === 'project' && !entryIds.length) {
    crossSourceLookupState.revision++;
    $('#cross-source-results').replaceChildren();
    $('#cross-source-status').textContent = entries.length ? '请至少选择一个项目入口。' : '当前没有可用的项目入口。';
    button.disabled = false;
    button.textContent = '查找原文';
    return;
  }
  const request = ++crossSourceLookupState.revision;
  button.disabled = true;
  button.textContent = '查找中…';
  $('#cross-source-status').textContent = '正在查找已收录资料中的原文…';
  $('#cross-source-results').replaceChildren();
  const payload = {
    query,
    current_document_id: $('#reading-dialog').dataset.documentId,
    scope,
    include_keyword: $('#cross-source-keyword').checked,
    entry_ids: entryIds,
    collection_id: scope === 'collection' ? collectionId : null,
  };
  try {
    const result = await api('/api/cross-source-lookup', { method: 'POST', body: JSON.stringify(payload) });
    if (request !== crossSourceLookupState.revision) return;
    $('#cross-source-status').textContent = `已查找 ${result.searched_document_count} 份其他资料。结果均来自原文。`;
    renderCrossSourceResults(result);
  } catch (error) {
    if (request === crossSourceLookupState.revision) $('#cross-source-status').textContent = error.message;
  } finally {
    if (request === crossSourceLookupState.revision) {
      button.disabled = false;
      button.textContent = '查找原文';
    }
  }
}

$('#find-cross-source').onmousedown = event => event.preventDefault();
$('#find-cross-source').onclick = () => {
  const body = $('#reading-body');
  const selected = selectionIn(body);
  if (!selected) { $('#reading-status').textContent = '先在原文中选中一个词或短句，再查找。'; return; }
  const reader = $('#reading-dialog');
  const query = Array.from(selected.quote).slice(0, 200).join('');
  crossSourceLookupState.origin = {
    documentId: reader.dataset.documentId,
    version: Number(reader.dataset.version),
    scrollTop: body.scrollTop,
    start: selected.start,
    end: selected.end,
  };
  $('#reading-dialog').classList.add('lookup-open');
  $('#cross-source-panel').hidden = false;
  $('#cross-source-back').hidden = true;
  $('#cross-source-query').value = query;
  renderCrossSourceEntryOptions();
  $('#cross-source-status').textContent = Array.from(query).length < Array.from(selected.quote).length
    ? '选中文字较长，已取前 200 字；可在上方修改查询词。' : '';
  const collection = $('#cross-source-collection');
  const options = [node('option', '请选择知识集合')];
  options[0].value = '';
  const unfiled = node('option', '未归档'); unfiled.value = 'unfiled'; options.push(unfiled);
  for (const item of collections) { const option = node('option', `${item.name} (${item.document_count})`); option.value = item.id; options.push(option); }
  collection.replaceChildren(...options);
  const currentFilter = $('#collection-filter').value;
  collection.value = currentFilter !== 'all' && [...collection.options].some(option => option.value === currentFilter)
    ? currentFilter : '';
  $('#cross-source-scope').value = 'all';
  $('#cross-source-keyword').checked = false;
  updateCrossSourceScope();
  submitCrossSourceLookup();
};
$('#cross-source-scope').onchange = updateCrossSourceScope;
$('#cross-source-form').onsubmit = submitCrossSourceLookup;
function closeCrossSourcePanel() {
  $('#cross-source-panel').hidden = true;
  $('#reading-dialog').classList.remove('lookup-open');
  crossSourceLookupState.origin = null;
  crossSourceLookupState.revision++;
}
$('#cross-source-close').onclick = closeCrossSourcePanel;
$('#reading-dialog').addEventListener('close', closeCrossSourcePanel);
$('#cross-source-back').onclick = async () => {
  const origin = crossSourceLookupState.origin;
  if (!origin) return;
  crossSourceLookupState.origin = null;
  $('#cross-source-back').hidden = true;
  await openDocumentReader(origin.documentId, Number.isInteger(origin.start) ? {
    version: origin.version, start: origin.start, end: origin.end,
  } : { version: origin.version });
  $('#reading-body').scrollTop = origin.scrollTop;
  $('#reading-status').textContent = '已返回原资料并恢复阅读位置。';
};

$('#save-selected-excerpt').onmousedown = event => event.preventDefault();
$('#save-selected-excerpt').onclick = () => {
  const selected = selectionIn($('#reading-body'));
  if (!selected) { $('#reading-status').textContent = '先在原文中选中文字，再收藏。'; return; }
  const reader = $('#reading-dialog');
  openSaveExcerptDialog({
    document_id: reader.dataset.documentId, version: Number(reader.dataset.version),
    start: selected.start, end: selected.end, quote: selected.quote,
    title: $('#reading-title').textContent,
  });
};
function paragraphIdAtRangeStart(range) {
  const start = range.startContainer;
  const element = start.nodeType === Node.ELEMENT_NODE ? start : start.parentElement;
  return element?.closest('[data-paragraph-id]')?.dataset.paragraphId || null;
}
function pageNumberAtRangeStart(range) {
  const start = range.startContainer;
  const element = start.nodeType === Node.ELEMENT_NODE ? start : start.parentElement;
  const pageNumber = Number(element?.closest('[data-page-number]')?.dataset.pageNumber);
  return Number.isInteger(pageNumber) && pageNumber > 0 ? pageNumber : null;
}
function setReadingQuizPanel(panelId) {
  for (const id of [
    'reading-quiz-chapter-panel', 'reading-quiz-preview-panel', 'reading-quiz-create-panel',
    'reading-quiz-question-panel', 'reading-quiz-result-panel',
  ]) {
    $(`#${id}`).hidden = id !== panelId;
  }
  const titleId = {
    'reading-quiz-chapter-panel': 'reading-quiz-chapter-title',
    'reading-quiz-preview-panel': 'reading-quiz-preview-title',
    'reading-quiz-create-panel': 'reading-quiz-dialog-title',
    'reading-quiz-question-panel': 'reading-quiz-title',
    'reading-quiz-result-panel': 'reading-quiz-result-title',
  }[panelId];
  if (titleId) $('#reading-quiz-dialog').setAttribute('aria-labelledby', titleId);
}
function openReadingQuizDialog(payload) {
  const dialog = $('#reading-quiz-dialog');
  dialog.payload = payload;
  dialog.chapterData = null;
  dialog.previewQuestions = null;
  dialog.quiz = null;
  dialog.position = 0;
  dialog.feedback = null;
  setReadingQuizPanel('reading-quiz-create-panel');
  $('#reading-quiz-title-input').value = `${payload.source_title}小测验`;
  $('#reading-quiz-count').value = '3';
  $('#reading-quiz-selection-preview').textContent = payload.quote;
  $('#reading-quiz-create-error').hidden = true;
  dialog.showModal();
  $('#reading-quiz-title-input').focus();
}
function renderReadingQuizSavedList(quizzes) {
  const list = $('#reading-quiz-saved-list');
  if (!quizzes.length) {
    list.replaceChildren(node('p', '此资料还没有已保存的测验。', 'muted compact'));
    return;
  }
  list.replaceChildren(...quizzes.map(quiz => {
    const item = node('article', '', 'reading-quiz-saved-item');
    const details = node('div');
    details.append(node('h4', quiz.title));
    const status = quiz.status === 'completed'
      ? `已完成 · 得分 ${quiz.score ?? 0} 分`
      : `进行中 · 已答 ${quiz.answered_count || 0}/${quiz.total || quiz.questions?.length || 0} 题`;
    details.append(node('p', status, 'muted compact'));
    const open = node('button', quiz.status === 'completed' ? '查看结果' : '继续作答', 'entry-button');
    open.type = 'button';
    open.addEventListener('click', () => openSavedReadingQuiz(quiz.id));
    item.append(details, open);
    return item;
  }));
}
async function openReadingChapterQuizDialog() {
  const reader = $('#reading-dialog'), dialog = $('#reading-quiz-dialog');
  const documentId = reader.dataset.documentId;
  dialog.payload = null;
  dialog.chapterData = null;
  dialog.previewQuestions = null;
  dialog.quiz = null;
  dialog.chapterRequest = (dialog.chapterRequest || 0) + 1;
  const request = dialog.chapterRequest;
  setReadingQuizPanel('reading-quiz-chapter-panel');
  $('#reading-quiz-chapter-title').textContent = `${$('#reading-title').textContent} · 创建章节小测验`;
  $('#reading-quiz-chapter-select').replaceChildren();
  $('#reading-quiz-chapter-status').textContent = '正在载入章节和已保存测验…';
  $('#reading-quiz-chapter-error').hidden = true;
  $('#reading-quiz-saved-list').replaceChildren();
  if (!dialog.open) dialog.showModal();
  const chaptersRequest = api(`/api/source-quizzes/${encodeURIComponent(documentId)}/chapters`);
  const quizzesRequest = api(`/api/reading-quizzes?document_id=${encodeURIComponent(documentId)}`);
  const [chaptersResult, quizzesResult] = await Promise.allSettled([chaptersRequest, quizzesRequest]);
  if (dialog.chapterRequest !== request) return;
  if (chaptersResult.status === 'rejected') {
    $('#reading-quiz-chapter-status').textContent = '';
    showError(chaptersResult.reason, '#reading-quiz-chapter-error');
  } else {
    const chapters = chaptersResult.value;
    dialog.chapterData = chapters;
    $('#reading-quiz-chapter-select').replaceChildren(...chapters.chapters.map(chapter => {
      const option = document.createElement('option');
      option.value = chapter.id;
      option.textContent = chapter.title;
      return option;
    }));
    $('#reading-quiz-chapter-status').textContent = `${chapters.chapters.length} 个章节可用于生成题目。`;
  }
  if (quizzesResult.status === 'fulfilled') renderReadingQuizSavedList(quizzesResult.value);
  else $('#reading-quiz-saved-list').replaceChildren(node('p', `已保存测验载入失败：${quizzesResult.reason.message}`, 'muted compact'));
}
function renderReadingQuizPreview() {
  const dialog = $('#reading-quiz-dialog'), questions = dialog.previewQuestions || [];
  const list = $('#reading-quiz-preview-list');
  list.replaceChildren(...questions.map((question, index) => {
    const card = node('article', '', 'reading-quiz-preview-question');
    card.dataset.questionIndex = String(index);
    const heading = node('div', '', 'reading-quiz-preview-heading');
    heading.append(node('h3', `第 ${index + 1} 题`));
    const remove = node('button', '移除此题', 'entry-button');
    remove.type = 'button';
    remove.addEventListener('click', () => {
      dialog.previewQuestions.splice(index, 1);
      renderReadingQuizPreview();
    });
    heading.append(remove);
    const promptLabel = node('label', '题干');
    const prompt = document.createElement('textarea');
    prompt.rows = 3;
    prompt.value = question.prompt;
    prompt.dataset.field = 'prompt';
    promptLabel.append(prompt);
    const options = node('div', '', 'reading-quiz-preview-options');
    options.append(node('p', '选项（选择正确答案）', 'muted compact'));
    question.options.forEach((optionText, optionIndex) => {
      const optionRow = node('label', '', 'reading-quiz-preview-option');
      const correct = document.createElement('input');
      correct.type = 'radio';
      correct.name = `reading-quiz-correct-${index}`;
      correct.value = String(optionIndex);
      correct.checked = question.correct_index === optionIndex;
      correct.required = true;
      correct.dataset.field = 'correct-index';
      const option = document.createElement('input');
      option.type = 'text';
      option.value = optionText;
      option.required = true;
      option.dataset.field = 'option';
      optionRow.append(correct, option);
      options.append(optionRow);
    });
    const explanationLabel = node('label', '解析');
    const explanation = document.createElement('textarea');
    explanation.rows = 3;
    explanation.value = question.explanation || '';
    explanation.dataset.field = 'explanation';
    explanationLabel.append(explanation);
    const citation = node('div', '', 'reading-quiz-preview-citation');
    citation.append(node('span', '原文出处'), node('blockquote', question.quote));
    citation.append(quizSourceButton({
      document_id: dialog.chapterData.document_id,
      version: dialog.chapterData.source_version,
      digest: dialog.chapterData.source_digest,
      start: question.start,
      end: question.end,
      quote: question.quote,
    }));
    card.append(heading, promptLabel, options, explanationLabel, citation);
    return card;
  }));
}
async function openSavedReadingQuiz(quizId) {
  const dialog = $('#reading-quiz-dialog');
  try {
    const quiz = await api(`/api/reading-quizzes/${encodeURIComponent(quizId)}`);
    dialog.quiz = quiz;
    dialog.position = 0;
    if (quiz.status === 'completed') {
      const result = await api(`/api/reading-quizzes/${encodeURIComponent(quizId)}/review`);
      await showReadingQuizResult(result);
      return;
    }
    const unanswered = quiz.questions.findIndex(question => !question.answered);
    if (unanswered < 0) {
      await api(`/api/reading-quizzes/${encodeURIComponent(quizId)}/submit`, { method: 'POST', body: '{}' });
      const result = await api(`/api/reading-quizzes/${encodeURIComponent(quizId)}/review`);
      await showReadingQuizResult(result);
      return;
    }
    dialog.position = unanswered;
    setReadingQuizPanel('reading-quiz-question-panel');
    renderReadingQuizQuestion();
  } catch (error) {
    $('#reading-quiz-chapter-status').textContent = `测验载入失败：${error.message}`;
    setReadingQuizPanel('reading-quiz-chapter-panel');
  }
}
async function saveReadingChapterQuiz() {
  const dialog = $('#reading-quiz-dialog'), chapters = dialog.chapterData;
  if (!chapters) return;
  const chapter = chapters.chapters.find(item => item.id === $('#reading-quiz-chapter-select').value);
  if (!chapter) {
    showError(new Error('请选择一个章节。'), '#reading-quiz-preview-error');
    return;
  }
  const cards = [...$('#reading-quiz-preview-list').querySelectorAll('.reading-quiz-preview-question')];
  if (!cards.length) {
    showError(new Error('至少保留一道题目。'), '#reading-quiz-preview-error');
    return;
  }
  const questions = [];
  for (const card of cards) {
    const original = dialog.previewQuestions[Number(card.dataset.questionIndex)];
    const prompt = card.querySelector('[data-field="prompt"]').value.trim();
    const options = [...card.querySelectorAll('[data-field="option"]')].map(input => input.value.trim());
    const correct = card.querySelector('[data-field="correct-index"]:checked');
    const explanation = card.querySelector('[data-field="explanation"]').value.trim();
    if (!prompt || options.length < 2 || options.some(option => !option) || !correct) {
      showError(new Error('请填写每道题的题干和选项，并指定正确答案。'), '#reading-quiz-preview-error');
      return;
    }
    questions.push({
      prompt,
      options,
      correct_index: Number(correct.value),
      explanation,
      quote: original.quote,
      paragraph_id: original.paragraph_id,
      start: original.start,
      end: original.end,
    });
  }
  const reader = $('#reading-dialog'), characters = Array.from($('#reading-body').textContent);
  const selection = characters.slice(chapter.start, chapter.end).join('');
  if (reader.dataset.documentId !== chapters.document_id
      || Number(reader.dataset.version) !== chapters.source_version
      || reader.dataset.digest !== chapters.source_digest
      || selection.length !== chapter.end - chapter.start) {
    showError(new Error('原文版本已变化，请重新打开资料后创建测验。'), '#reading-quiz-preview-error');
    return;
  }
  const save = $('#reading-quiz-save');
  save.disabled = true;
  $('#reading-quiz-preview-error').hidden = true;
  try {
    const quiz = await api('/api/reading-quizzes', {
      method: 'POST',
      body: JSON.stringify({
        document_id: chapters.document_id,
        title: $('#reading-quiz-preview-name').value.trim(),
        selection,
        start: chapter.start,
        end: chapter.end,
        source_version: chapters.source_version,
        source_digest: chapters.source_digest,
        questions,
      }),
    });
    dialog.quiz = quiz;
    dialog.position = 0;
    dialog.feedback = null;
    setReadingQuizPanel('reading-quiz-question-panel');
    renderReadingQuizQuestion();
  } catch (error) { showError(error, '#reading-quiz-preview-error'); }
  finally { save.disabled = false; }
}
function quizSourceButton(source, label = '定位到原文出处') {
  const button = node('button', label, 'entry-button');
  button.type = 'button';
  button.addEventListener('click', () => {
    $('#reading-quiz-dialog').close();
    openDocumentReader(source.document_id, {
      version: source.version,
      start: source.start,
      end: source.end,
      quote: source.quote,
      source_digest: source.digest,
    });
  });
  return button;
}
function renderReadingQuizQuestion() {
  const dialog = $('#reading-quiz-dialog'), quiz = dialog.quiz;
  const question = quiz.questions[dialog.position];
  if (!question) return;
  $('#reading-quiz-title').textContent = quiz.title;
  $('#reading-quiz-progress').textContent = `第 ${dialog.position + 1} 题，共 ${quiz.total} 题`;
  $('#reading-quiz-prompt').textContent = question.prompt;
  $('#reading-quiz-answer-error').hidden = true;
  $('#reading-quiz-feedback').hidden = true;
  $('#reading-quiz-answer-form').hidden = false;
  $('#reading-quiz-answer-submit').disabled = false;
  $('#reading-quiz-answer-submit').textContent = '确认答案';
  $('#reading-quiz-options').replaceChildren(...question.options.map((option, index) => {
    const label = node('label', '', 'reading-quiz-option');
    const input = document.createElement('input');
    input.type = 'radio'; input.name = 'reading-quiz-answer'; input.value = String(index); input.required = true;
    label.append(input, node('span', option));
    return label;
  }));
}
async function showReadingQuizResult(result) {
  const dialog = $('#reading-quiz-dialog');
  setReadingQuizPanel('reading-quiz-result-panel');
  $('#reading-quiz-result-title').textContent = result.title;
  $('#reading-quiz-score').textContent = `得分 ${result.score} 分 · 答对 ${result.correct_count}/${result.total} 题`;
  $('#reading-quiz-redo').hidden = result.status !== 'completed';
  $('#reading-quiz-redo').disabled = false;
  const mistakes = result.incorrect || [];
  if (!mistakes.length) {
    $('#reading-quiz-mistakes').replaceChildren(node('p', '全部答对了，可以回到原文继续阅读。', 'muted compact'));
    return;
  }
  $('#reading-quiz-mistakes').replaceChildren(...mistakes.map(question => {
    const card = node('article', '', 'reading-quiz-mistake');
    card.append(node('h4', `${question.number}. ${question.prompt}`));
    card.append(node('p', `你的答案：${question.options[question.selected_index]}`));
    card.append(node('p', `正确答案：${question.options[question.correct_index]}`));
    if (question.explanation) card.append(node('p', `解析：${question.explanation}`));
    card.append(node('blockquote', question.source.quote));
    card.append(quizSourceButton(question.source));
    return card;
  }));
}
$('#create-reading-quiz').onmousedown = event => event.preventDefault();
$('#create-reading-quiz').onclick = () => {
  const body = $('#reading-body'), selected = selectionIn(body);
  if (!selected) { openReadingChapterQuizDialog(); return; }
  const reader = $('#reading-dialog'), range = document.getSelection().getRangeAt(0);
  openReadingQuizDialog({
    document_id: reader.dataset.documentId,
    source_version: Number(reader.dataset.version),
    source_digest: reader.dataset.digest,
    source_title: $('#reading-title').textContent,
    start: selected.start,
    end: selected.end,
    paragraph_id: paragraphIdAtRangeStart(range),
    quote: selected.quote,
  });
};
$('#reading-quiz-chapter-form').onsubmit = async event => {
  event.preventDefault();
  const dialog = $('#reading-quiz-dialog'), chapters = dialog.chapterData;
  if (!chapters) return;
  const questionCount = Number($('#reading-quiz-chapter-count').value);
  if (!Number.isInteger(questionCount) || questionCount < 3 || questionCount > 5) {
    showError(new Error('题目数量必须在 3 到 5 之间。'), '#reading-quiz-chapter-error');
    return;
  }
  const chapterId = $('#reading-quiz-chapter-select').value;
  const chapter = chapters.chapters.find(item => item.id === chapterId);
  if (!chapter) {
    showError(new Error('请选择一个章节。'), '#reading-quiz-chapter-error');
    return;
  }
  const generate = $('#reading-quiz-chapter-generate');
  generate.disabled = true;
  $('#reading-quiz-chapter-error').hidden = true;
  $('#reading-quiz-chapter-status').textContent = '正在依据章节原文生成题目…';
  try {
    const generated = await api('/api/source-quizzes/generate', {
      method: 'POST',
      body: JSON.stringify({
        document_id: chapters.document_id,
        chapter_id: chapter.id,
        question_count: questionCount,
        source_version: chapters.source_version,
        source_digest: chapters.source_digest,
      }),
    });
    dialog.chapterData = chapters;
    dialog.chapter = generated.chapter;
    dialog.previewQuestions = generated.questions;
    $('#reading-quiz-preview-title').textContent = generated.chapter.title;
    $('#reading-quiz-preview-name').value = `${generated.source_title} · ${generated.chapter.title}小测验`;
    $('#reading-quiz-preview-error').hidden = true;
    renderReadingQuizPreview();
    setReadingQuizPanel('reading-quiz-preview-panel');
    $('#reading-quiz-preview-name').focus();
  } catch (error) {
    showError(error, '#reading-quiz-chapter-error');
    $('#reading-quiz-chapter-status').textContent = '';
  } finally { generate.disabled = false; }
};
$('#reading-quiz-save').onclick = saveReadingChapterQuiz;
$('#reading-quiz-preview-cancel').onclick = () => {
  const dialog = $('#reading-quiz-dialog');
  dialog.previewQuestions = null;
  $('#reading-quiz-preview-error').hidden = true;
  setReadingQuizPanel('reading-quiz-chapter-panel');
};
$('#reading-quiz-create-form').onsubmit = async event => {
  event.preventDefault();
  const dialog = $('#reading-quiz-dialog'), payload = dialog.payload;
  if (!payload) return;
  const currentText = Array.from($('#reading-body').textContent).slice(payload.start, payload.end).join('');
  if (currentText !== payload.quote || !payload.document_id || !Number.isInteger(payload.source_version)) {
    showError(new Error('原文位置已变化，请重新选中文字后创建测验。'), '#reading-quiz-create-error');
    return;
  }
  const submit = $('#reading-quiz-create-submit');
  submit.disabled = true; $('#reading-quiz-create-error').hidden = true;
  try {
    const quiz = await api('/api/reading-quizzes', {
      method: 'POST',
      body: JSON.stringify({
        document_id: payload.document_id,
        title: $('#reading-quiz-title-input').value.trim(),
        selection: payload.quote,
        source_version: payload.source_version,
        source_digest: payload.source_digest,
        start: payload.start,
        end: payload.end,
        paragraph_id: payload.paragraph_id,
        question_count: Number($('#reading-quiz-count').value),
      }),
    });
    dialog.quiz = quiz;
    dialog.position = 0;
    setReadingQuizPanel('reading-quiz-question-panel');
    renderReadingQuizQuestion();
  } catch (error) { showError(error, '#reading-quiz-create-error'); }
  finally { submit.disabled = false; }
};
$('#reading-quiz-answer-form').onsubmit = async event => {
  event.preventDefault();
  const dialog = $('#reading-quiz-dialog'), quiz = dialog.quiz;
  if (!quiz) return;
  const question = quiz.questions[dialog.position];
  const selected = $('#reading-quiz-options input:checked');
  if (!selected) { showError(new Error('请选择一个答案。'), '#reading-quiz-answer-error'); return; }
  const submit = $('#reading-quiz-answer-submit');
  submit.disabled = true; $('#reading-quiz-answer-error').hidden = true;
  try {
    const feedback = await api(`/api/reading-quizzes/${encodeURIComponent(quiz.id)}/answers`, {
      method: 'POST', body: JSON.stringify({ question_id: question.id, selected_index: Number(selected.value) }),
    });
    dialog.feedback = feedback;
    $('#reading-quiz-answer-form').hidden = true;
    $('#reading-quiz-feedback-status').textContent = feedback.correct ? '回答正确。' : `回答错误，正确答案是：${question.options[feedback.correct_index]}`;
    $('#reading-quiz-explanation').textContent = feedback.explanation || '请结合原文出处复习这一题。';
    const source = question.source || feedback.source;
    $('#reading-quiz-answer-quote').textContent = source.quote;
    $('#reading-quiz-answer-source').onclick = () => {
      $('#reading-quiz-dialog').close();
      openDocumentReader(source.document_id, {
        version: source.version,
        start: source.start,
        end: source.end,
        quote: source.quote,
        source_digest: source.digest,
      });
    };
    $('#reading-quiz-next').textContent = dialog.position + 1 === quiz.total ? '查看成绩与错题' : '下一题';
    $('#reading-quiz-feedback').hidden = false;
    $('#reading-quiz-feedback-status').className = feedback.correct ? 'quiz-correct' : 'quiz-incorrect';
  } catch (error) {
    showError(error, '#reading-quiz-answer-error');
    submit.disabled = false;
  }
};
$('#reading-quiz-next').onclick = async () => {
  const dialog = $('#reading-quiz-dialog'), quiz = dialog.quiz;
  if (!quiz) return;
  if (dialog.position + 1 < quiz.total) {
    dialog.position++;
    renderReadingQuizQuestion();
    return;
  }
  const next = $('#reading-quiz-next');
  next.disabled = true;
  try {
    await api(`/api/reading-quizzes/${encodeURIComponent(quiz.id)}/submit`, { method: 'POST', body: '{}' });
    const result = await api(`/api/reading-quizzes/${encodeURIComponent(quiz.id)}/review`);
    await showReadingQuizResult(result);
  } catch (error) {
    $('#reading-quiz-feedback-status').textContent = `提交测验失败：${error.message}`;
  } finally { next.disabled = false; }
};
for (const id of ['reading-quiz-close', 'reading-quiz-close-question', 'reading-quiz-close-result', 'reading-quiz-cancel', 'reading-quiz-done']) {
  $(`#${id}`).onclick = () => $('#reading-quiz-dialog').close();
}
for (const id of ['reading-quiz-close-chapter', 'reading-quiz-close-preview', 'reading-quiz-chapter-cancel']) {
  $(`#${id}`).onclick = () => $('#reading-quiz-dialog').close();
}
$('#reading-quiz-redo').onclick = async () => {
  const dialog = $('#reading-quiz-dialog'), quiz = dialog.quiz;
  if (!quiz) return;
  const redo = $('#reading-quiz-redo');
  redo.disabled = true;
  try {
    dialog.quiz = await api(`/api/reading-quizzes/${encodeURIComponent(quiz.id)}/redo`, { method: 'POST', body: '{}' });
    dialog.position = 0;
    dialog.feedback = null;
    setReadingQuizPanel('reading-quiz-question-panel');
    renderReadingQuizQuestion();
  } catch (error) {
    $('#reading-quiz-score').textContent = `重新作答失败：${error.message}`;
    redo.disabled = false;
  }
};
$('#create-review-card').onmousedown = event => event.preventDefault();
$('#create-review-card').onclick = async () => {
  const body = $('#reading-body'), selected = selectionIn(body);
  if (!selected) { $('#reading-status').textContent = '先在原文中选中文字，再制作复习卡。'; return; }
  const reader = $('#reading-dialog'), range = document.getSelection().getRangeAt(0);
  const dialog = $('#review-card-dialog');
  dialog.payload = {
    document_id: reader.dataset.documentId,
    source_version: Number(reader.dataset.version),
    source_title: $('#reading-title').textContent,
    start: selected.start,
    end: selected.end,
    paragraph_id: paragraphIdAtRangeStart(range),
    page_number: pageNumberAtRangeStart(range),
    quote: selected.quote,
  };
  try {
    flashcardSets = await api('/api/flashcard-sets');
    populateFlashcardSets($('#review-card-set').value || 'default');
  } catch (error) {
    showError(error, '#review-card-error');
    dialog.showModal();
    return;
  }
  $('#review-card-preview').textContent = selected.quote;
  $('#review-card-source').textContent = `${dialog.payload.source_title} · 字符 ${selected.start}–${selected.end} · v${dialog.payload.source_version}`;
  const promptExcerpt = Array.from(selected.quote).slice(0, 240).join('');
  $('#review-card-prompt').value = `关于“${promptExcerpt}”，需要记住什么？`;
  $('#review-card-answer').value = selected.quote;
  $('#review-card-tags').value = '';
  $('#review-card-error').hidden = true;
  dialog.showModal();
  $('#review-card-prompt').focus();
};
$('#review-card-form').onsubmit = async event => {
  event.preventDefault();
  const dialog = $('#review-card-dialog'), payload = dialog.payload;
  if (!payload) return;
  const currentText = Array.from($('#reading-body').textContent).slice(payload.start, payload.end).join('');
  if (currentText !== payload.quote || !payload.document_id || !Number.isInteger(payload.source_version)) {
    showError(new Error('原文位置已变化，请重新选中文字后制作复习卡。'), '#review-card-error');
    return;
  }
  const submit = $('#save-review-card-submit');
  const tags = $('#review-card-tags').value.split(/[,，]/).map(tag => tag.trim()).filter(Boolean);
  const sourceLocator = {
    document_id: payload.document_id,
    selected_text: payload.quote,
    source_version: payload.source_version,
    start: payload.start,
    end: payload.end,
    paragraph_id: payload.paragraph_id,
    page_number: payload.page_number,
  };
  submit.disabled = true; $('#review-card-error').hidden = true;
  try {
    await api('/api/flashcards', {
      method: 'POST',
      body: JSON.stringify({
        document_id: payload.document_id,
        source_version: payload.source_version,
        source_title: payload.source_title,
        prompt: $('#review-card-prompt').value.trim(),
        answer: $('#review-card-answer').value.trim(),
        passage: payload.quote,
        tags,
        set_id: $('#review-card-set').value,
        start: payload.start,
        end: payload.end,
        paragraph_id: payload.paragraph_id,
        source_locator: sourceLocator,
      }),
    });
    dialog.close();
    $('#reading-status').textContent = '复习卡已保存，可在“闪卡复习”中查看。';
    $('#flashcard-set-filter').value = $('#review-card-set').value;
    loadFlashcards().catch(() => {});
  } catch (error) { showError(error, '#review-card-error'); }
  finally { submit.disabled = false; }
};
$('#close-review-card').onclick = $('#cancel-review-card').onclick = () => $('#review-card-dialog').close();
$('#save-reading-note').onmousedown = event => event.preventDefault();
$('#save-reading-note').onclick = () => {
  const selected = selectionIn($('#reading-body'));
  if (!selected) { $('#reading-status').textContent = '先在原文中选中文字，再写读书笔记。'; return; }
  const reader = $('#reading-dialog');
  openReadingNoteDialog({
    document_id: reader.dataset.documentId,
    source_version: Number(reader.dataset.version),
    source_digest: reader.dataset.digest,
    start: selected.start,
    end: selected.end,
    quote: selected.quote,
    title: $('#reading-title').textContent,
  });
};
$('#save-reading-glossary').onmousedown = event => event.preventDefault();
$('#save-reading-glossary').onclick = openReadingGlossaryFromSelection;
$('#reading-glossary-form').onsubmit = saveReadingGlossary;
$('#reading-glossary-draft').onclick = requestReadingGlossaryDraft;
$('#reading-glossary-delete').onclick = deleteReadingGlossaryEntry;
$('#reading-glossary-dialog-close').onclick = $('#reading-glossary-cancel').onclick = () => {
  $('#reading-glossary-dialog').close();
};
$('#reading-note-form').onsubmit = async event => {
  event.preventDefault();
  const dialog = $('#reading-note-dialog'), submit = $('#save-reading-note-submit');
  if (!dialog.payload) return;
  submit.disabled = true; $('#reading-note-error').hidden = true;
  try {
    const { document_id, source_version, source_digest, start, end, quote } = dialog.payload;
    await api('/api/reading-notes', {
      method: 'POST',
      body: JSON.stringify({ document_id, source_version, source_digest, start, end, quote,
        note: $('#reading-note-text').value.trim() }),
    });
    dialog.close();
    $('#reading-status').textContent = '读书笔记已保存，可在项目的“读书笔记”页查看。';
  } catch (error) { showError(error, '#reading-note-error'); }
  finally { submit.disabled = false; }
};
$('#close-reading-note').onclick = $('#cancel-reading-note').onclick = () => $('#reading-note-dialog').close();
$('#reading-close').onclick = () => $('#reading-dialog').close();
$('#reading-favorite').onclick = () => toggleSourceFavorite($('#reading-dialog').dataset.documentId);
globalThis.sourceMindmapWorkspace = {
  api,
  getSelectedDocuments: () => visibleDocuments().filter(doc => selectedDocs.has(doc.id)),
  openSource: openSourcePassage,
  setScreen,
};
$('#source-reader-close').onclick = () => $('#source-reader-dialog').close();
if (!globalThis.__NAVIGATOR_TEST__) initialize();
