/* Searchable, editable glossaries grounded in the selected source documents. */
(() => {
  'use strict';

  const $ = selector => document.querySelector(selector);
  const dialog = $('#source-glossary-dialog');
  const createDialog = $('#source-glossary-create-dialog');
  const bridge = () => window.sourceMindmapWorkspace;
  let glossaries = [];
  let current = null;
  let editingEntry = null;
  let passages = [];
  let detailRevision = 0;
  let searchTimer = 0;
  let passageRevision = 0;

  const element = (tag, text, className) => {
    const item = document.createElement(tag);
    if (text !== undefined && text !== '') item.textContent = text;
    if (className) item.className = className;
    return item;
  };
  const entryId = entry => entry.id || entry.entry_id;
  const sourceId = source => source.id || source.document_id;
  const sourcesOf = data => data.sources || [];
  const entriesOf = data => data.entries || data.terms || [];
  const reportError = error => {
    $('#source-glossary-error').textContent = error.message;
    $('#source-glossary-error').hidden = false;
    $('#source-glossary-status').textContent = '';
  };
  const splitValues = value => value.split(/[\n,，、;；]+/).map(item => item.trim()).filter(Boolean);

  function setStatus(message) {
    $('#source-glossary-status').textContent = message;
    $('#source-glossary-error').hidden = true;
  }

  function renderList(selectedId = current?.id) {
    const picker = $('#source-glossary-picker');
    const options = [element('option', glossaries.length ? '选择术语表…' : '还没有术语表')];
    options[0].value = '';
    for (const item of glossaries) {
      const count = Number.isInteger(item.entry_count) ? ` · ${item.entry_count} 个术语` : '';
      const option = element('option', `${item.title}${count}`);
      option.value = item.id;
      options.push(option);
    }
    picker.replaceChildren(...options);
    if (selectedId && glossaries.some(item => item.id === selectedId)) picker.value = selectedId;

    const list = $('#source-glossary-list');
    list.replaceChildren();
    if (!glossaries.length) {
      list.append(element('p', '还没有保存的术语表。可以先手工新建，或从左侧已选资料生成。', 'muted compact'));
      return;
    }
    for (const item of glossaries) {
      const button = element('button', undefined, `source-glossary-list-item${item.id === selectedId ? ' active' : ''}`);
      button.type = 'button';
      button.append(element('strong', item.title), element('small', `${item.entry_count ?? 0} 个术语`));
      button.onclick = () => openGlossary(item.id);
      list.append(button);
    }
  }

  async function loadGlossaries(selectedId = current?.id) {
    glossaries = await bridge().api('/api/source-glossaries');
    if (!Array.isArray(glossaries)) glossaries = glossaries.glossaries || [];
    renderList(selectedId);
    return glossaries;
  }

  function renderEntry(entry) {
    const card = element('article', undefined, 'source-glossary-entry');
    const top = element('div', undefined, 'source-glossary-entry-top');
    const heading = element('div');
    heading.append(element('h3', entry.term));
    if (entry.source_title || entry.source_document_id) {
      heading.append(element('small', `来源释义 · ${entry.source_title || entry.source_document_id}`, 'source-glossary-sense'));
    }
    const edit = element('button', '编辑', 'edit-doc');
    edit.type = 'button'; edit.onclick = () => openEntryEditor(entry);
    top.append(heading, edit);
    card.append(top, element('p', entry.definition || '尚未填写释义。', 'source-glossary-definition'));
    const labels = element('div', undefined, 'source-glossary-labels');
    for (const [name, values] of [['缩写', entry.abbreviations], ['别名', entry.aliases]]) {
      if (!values?.length) continue;
      const row = element('div', undefined, 'source-glossary-label-row');
      row.append(element('span', `${name}：`, 'source-glossary-label-name'));
      for (const value of values) row.append(element('span', value, 'source-glossary-chip'));
      labels.append(row);
    }
    if (labels.childNodes.length) card.append(labels);
    if (entry.evidence?.length) {
      const evidenceBox = element('div', undefined, 'source-glossary-evidence');
      evidenceBox.append(element('h4', '原文证据'));
      for (const evidence of entry.evidence) {
        const button = element('button', undefined, 'source-glossary-evidence-link');
        button.type = 'button';
        button.append(element('strong', evidence.title || evidence.document_title || evidence.document_id), element('span', evidence.quote || '打开来源片段'));
        if (evidence.stale || evidence.freshness === 'stale') button.append(element('small', '来源版本已更新', 'stale-note'));
        button.onclick = () => bridge().openSource(evidence.document_id, evidence);
        evidenceBox.append(button);
      }
      card.append(evidenceBox);
    }
    return card;
  }

  function renderGlossary(data) {
    current = data;
    glossaries = glossaries.map(item => item.id === current.id
      ? { ...item, title: current.title, entry_count: current.entry_count ?? entriesOf(current).length, revision: current.revision, updated_at: current.updated_at }
      : item);
    const sources = sourcesOf(current);
    const entries = [...entriesOf(current)].sort((a, b) => a.term.localeCompare(b.term, undefined, { sensitivity: 'base' }));
    $('#source-glossary-detail').hidden = false;
    $('#source-glossary-welcome').hidden = true;
    $('#source-glossary-name').textContent = current.title;
    const total = current.entry_count ?? entries.length;
    const count = current.query ? `${entries.length} / ${total} 个匹配释义` : `${total} 个释义`;
    $('#source-glossary-meta').textContent = `${count} · ${sources.length} 份来源`;
    $('#source-glossary-export-md').href = `/api/source-glossaries/${encodeURIComponent(current.id)}/export.md`;
    $('#source-glossary-export-csv').href = `/api/source-glossaries/${encodeURIComponent(current.id)}/export.csv`;
    $('#source-glossary-export-md').hidden = false;
    $('#source-glossary-export-csv').hidden = false;
    $('#source-glossary-entries').replaceChildren(...entries.map(renderEntry));
    $('#source-glossary-empty').textContent = current.query ? '没有找到匹配的术语。' : '术语表还是空的。可手动新增术语，或从左侧已选资料生成。';
    $('#source-glossary-empty').hidden = entries.length > 0;
    renderList(current.id);
  }

  async function openGlossary(id, query = '') {
    const revision = ++detailRevision;
    $('#source-glossary-error').hidden = true;
    $('#source-glossary-status').textContent = query ? '正在搜索…' : '正在载入术语表…';
    try {
      const suffix = query ? `?q=${encodeURIComponent(query)}` : '';
      const data = await bridge().api(`/api/source-glossaries/${encodeURIComponent(id)}${suffix}`);
      if (revision !== detailRevision) return;
      renderGlossary(data);
      setStatus(query ? `找到 ${entriesOf(data).length} 个匹配释义` : '已载入并按术语排序');
    } catch (error) {
      if (revision === detailRevision) reportError(error);
    }
  }

  function openScreen() {
    bridge().setScreen('source-glossaries');
    $('#source-glossary-error').hidden = true;
    $('#source-glossary-search').value = '';
    loadGlossaries().then(items => {
      if (current && items.some(item => item.id === current.id)) return openGlossary(current.id);
      if (items[0]) return openGlossary(items[0].id);
      current = null;
      $('#source-glossary-detail').hidden = true;
      $('#source-glossary-welcome').hidden = false;
      $('#source-glossary-export-md').hidden = true;
      $('#source-glossary-export-csv').hidden = true;
      setStatus('可手工新建术语表，无需配置模型。');
    }).catch(reportError);
  }

  async function buildSelected() {
    const sources = bridge().getSelectedDocuments();
    bridge().setScreen('source-glossaries');
    if (!sources.length) {
      setStatus('请先在左侧勾选一份或多份资料，再构建术语表。');
      $('#source-glossary-detail').hidden = true;
      $('#source-glossary-welcome').hidden = false;
      return;
    }
    if (sources.length > 8) {
      setStatus('一次最多可从 8 份资料生成术语表。请在左侧减少选择后重试。');
      $('#source-glossary-detail').hidden = true;
      $('#source-glossary-welcome').hidden = false;
      return;
    }
    $('#source-glossary-error').hidden = true;
    const button = $('#build-source-glossary');
    button.disabled = true;
    setStatus(`正在读取 ${sources.length} 份已选资料并生成术语表…`);
    try {
      const health = await bridge().api('/api/health');
      if (!health.model_configured) {
        setStatus('尚未配置模型服务。可以先手工新建术语表并添加术语，无需 AI 账号。');
        return;
      }
      const title = sources.length === 1 ? `${sources[0].title} · 术语表`.slice(0, 120) : '已选资料 · 术语表';
      const created = await bridge().api('/api/source-glossaries', {
        method: 'POST',
        body: JSON.stringify({ title, document_ids: sources.map(item => item.id), mode: 'generate' }),
      });
      const id = created.id || created.glossary?.id;
      await loadGlossaries(id);
      if (id) await openGlossary(id);
      else if (glossaries[0]) await openGlossary(glossaries[0].id);
      setStatus('术语表已根据已选来源生成并保存，可继续修改释义。');
    } catch (error) {
      reportError(error);
    } finally {
      button.disabled = false;
    }
  }

  async function openCreateGlossary() {
    $('#source-glossary-create-error').hidden = true;
    $('#source-glossary-title-input').value = '';
    const docs = await bridge().api('/api/documents');
    const selected = new Set(bridge().getSelectedDocuments().map(item => item.id));
    const container = $('#source-glossary-create-sources');
    container.replaceChildren();
    $('#save-source-glossary-create').disabled = docs.length === 0;
    if (!docs.length) container.append(element('p', '先导入或新建资料，之后可以建立术语表。', 'muted compact'));
    for (const doc of docs) {
      const label = element('label');
      const input = document.createElement('input');
      input.type = 'checkbox'; input.value = doc.id; input.checked = selected.has(doc.id);
      label.append(input, element('span', doc.title));
      container.append(label);
    }
    if (!createDialog.open) createDialog.showModal();
    $('#source-glossary-title-input').focus();
  }

  async function createManualGlossary(event) {
    event.preventDefault();
    const documentIds = [...$('#source-glossary-create-sources').querySelectorAll('input:checked')].map(input => input.value);
    if (!documentIds.length) {
      $('#source-glossary-create-error').textContent = '至少选择一份关联来源。';
      $('#source-glossary-create-error').hidden = false;
      return;
    }
    if (documentIds.length > 20) {
      $('#source-glossary-create-error').textContent = '最多关联 20 份来源。';
      $('#source-glossary-create-error').hidden = false;
      return;
    }
    const button = $('#save-source-glossary-create');
    button.disabled = true;
    $('#source-glossary-create-error').hidden = true;
    try {
      const data = await bridge().api('/api/source-glossaries', {
        method: 'POST', body: JSON.stringify({ title: $('#source-glossary-title-input').value.trim(), document_ids: documentIds, mode: 'manual' }),
      });
      createDialog.close();
      const id = data.id || data.glossary?.id;
      await loadGlossaries(id);
      if (id) await openGlossary(id);
      setStatus('空术语表已保存。手工添加术语和证据无需模型服务。');
    } catch (error) {
      $('#source-glossary-create-error').textContent = error.message;
      $('#source-glossary-create-error').hidden = false;
    } finally {
      button.disabled = false;
    }
  }

  async function loadPassages(ids) {
    passages = [];
    if (!ids.length) return;
    const query = new URLSearchParams();
    for (const id of ids) query.append('document_ids', id);
    const result = await bridge().api(`/api/source-glossaries/passages?${query}`);
    passages = result.passages || [];
  }

  function openEntryEditor(entry = null) {
    editingEntry = entry;
    $('#source-glossary-form-error').hidden = true;
    $('#source-glossary-dialog-title').textContent = entry ? '编辑术语释义' : '新增术语';
    $('#glossary-term').value = entry?.term || '';
    $('#glossary-definition').value = entry?.definition || '';
    $('#glossary-abbreviations').value = (entry?.abbreviations || []).join(', ');
    $('#glossary-aliases').value = (entry?.aliases || []).join(', ');
    $('#delete-source-glossary-entry').hidden = !entry;
    $('#save-source-glossary-entry').textContent = entry ? '保存修改' : '保存术语';
    const sourceSelect = $('#glossary-evidence-source');
    const selectedSource = entry?.source_document_id || entry?.evidence?.[0]?.document_id || '';
    sourceSelect.replaceChildren(element('option', '选择来源…'));
    sourceSelect.options[0].value = '';
    for (const source of sourcesOf(current)) {
      const id = sourceId(source);
      if (!id) continue;
      const option = element('option', source.title || source.document_title || id);
      option.value = id;
      sourceSelect.append(option);
    }
    sourceSelect.value = selectedSource;
    if (!sourceSelect.value && sourceSelect.options.length > 1 && !entry) sourceSelect.selectedIndex = 1;
    loadEntryPassages(entry);
    if (!dialog.open) dialog.showModal();
    $('#glossary-term').focus();
  }

  async function loadEntryPassages(entry = null) {
    const revision = ++passageRevision;
    const select = $('#glossary-evidence-passage');
    const documentId = $('#glossary-evidence-source').value;
    select.replaceChildren();
    if (!documentId) {
      select.append(element('option', '选择来源后可添加原文证据'));
      return;
    }
    $('#save-source-glossary-entry').disabled = true;
    select.append(element('option', '正在读取来源原文片段…'));
    try {
      await loadPassages([documentId]);
      if (revision !== passageRevision) return;
      const options = passages.map(passage => {
        const option = element('option', `${passage.title || passage.document_id} · ${passage.quote || '原文片段'}`);
        option.value = JSON.stringify({ document_id: passage.document_id, start: passage.start, end: passage.end });
        option.selected = Boolean(entry?.evidence?.some(evidence => evidence.document_id === passage.document_id && evidence.start === passage.start && evidence.end === passage.end));
        return option;
      });
      for (const evidence of entry?.evidence || []) {
        if (evidence.document_id !== documentId) continue;
        const exists = options.some(option => {
          const value = JSON.parse(option.value);
          return value.start === evidence.start && value.end === evidence.end;
        });
        if (!exists) {
          const option = element('option', `${evidence.title || evidence.document_title || documentId} · ${evidence.quote || '已保存的证据'}`);
          option.value = JSON.stringify({ document_id: evidence.document_id, start: evidence.start, end: evidence.end });
          option.selected = true;
          options.push(option);
        }
      }
      select.replaceChildren(...options);
      if (!options.length) select.append(element('option', '这份资料没有可引用的原文片段'));
    } catch (error) {
      if (revision !== passageRevision) return;
      select.replaceChildren(element('option', `暂时无法载入原文片段：${error.message}`));
    } finally {
      if (revision === passageRevision) $('#save-source-glossary-entry').disabled = false;
    }
  }

  async function saveEntry(event) {
    event.preventDefault();
    const button = $('#save-source-glossary-entry');
    button.disabled = true;
    $('#source-glossary-form-error').hidden = true;
    try {
      const evidence = [...$('#glossary-evidence-passage').selectedOptions]
        .map(option => { try { return JSON.parse(option.value); } catch { return null; } })
        .filter(Boolean);
      if (!evidence.length) throw new Error('至少选择一段原文证据来支持释义。');
      const body = {
        term: $('#glossary-term').value.trim(),
        definition: $('#glossary-definition').value.trim(),
        abbreviations: splitValues($('#glossary-abbreviations').value),
        aliases: splitValues($('#glossary-aliases').value),
        evidence,
        ...( $('#glossary-evidence-source').value ? { source_document_id: $('#glossary-evidence-source').value } : {} ),
        ...(editingEntry ? { expected_revision: current.revision } : {}),
      };
      const path = `/api/source-glossaries/${encodeURIComponent(current.id)}/entries`;
      const result = editingEntry
        ? await bridge().api(`${path}/${encodeURIComponent(entryId(editingEntry))}`, { method: 'PATCH', body: JSON.stringify(body) })
        : await bridge().api(path, { method: 'POST', body: JSON.stringify(body) });
      dialog.close();
      $('#source-glossary-search').value = '';
      renderGlossary(result);
      setStatus('术语已保存，原文来源已保留。');
    } catch (error) {
      $('#source-glossary-form-error').textContent = error.message;
      $('#source-glossary-form-error').hidden = false;
    } finally {
      button.disabled = false;
    }
  }

  async function deleteEntry() {
    if (!editingEntry || !current) return;
    const button = $('#delete-source-glossary-entry'); button.disabled = true;
    try {
      const result = await bridge().api(`/api/source-glossaries/${encodeURIComponent(current.id)}/entries/${encodeURIComponent(entryId(editingEntry))}?expected_revision=${encodeURIComponent(current.revision)}`, { method: 'DELETE' });
      dialog.close(); $('#source-glossary-search').value = ''; renderGlossary(result); setStatus('术语已删除。');
    } catch (error) {
      $('#source-glossary-form-error').textContent = error.message;
      $('#source-glossary-form-error').hidden = false;
    } finally { button.disabled = false; }
  }

  $('#source-glossaries-nav').onclick = openScreen;
  $('#build-source-glossary').onclick = buildSelected;
  $('#source-glossary-picker').onchange = event => event.target.value && openGlossary(event.target.value);
  $('#new-source-glossary').onclick = () => openCreateGlossary().catch(reportError);
  $('#source-glossary-create-form').addEventListener('submit', createManualGlossary);
  $('#close-source-glossary-create').onclick = $('#cancel-source-glossary-create').onclick = () => createDialog.close();
  $('#add-glossary-entry').onclick = () => openEntryEditor();
  $('#source-glossary-form').addEventListener('submit', saveEntry);
  $('#close-source-glossary-dialog').onclick = $('#cancel-source-glossary-entry').onclick = () => dialog.close();
  $('#delete-source-glossary-entry').onclick = deleteEntry;
  $('#glossary-evidence-source').onchange = () => loadEntryPassages(editingEntry);
  $('#source-glossary-search').addEventListener('input', event => {
    window.clearTimeout(searchTimer);
    const query = event.target.value.trim();
    if (!current) return;
    searchTimer = window.setTimeout(() => openGlossary(current.id, query), 220);
  });
})();
