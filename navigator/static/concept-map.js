/* Source-linked concept maps integrated with the reading workspace. */
(() => {
  'use strict';
  const $ = selector => document.querySelector(selector);
  const dialog = $('#concept-map-dialog');
  const bridge = () => window.conceptMapWorkspace;
  const svgNS = 'http://www.w3.org/2000/svg';
  let current = null, selected = null, positions = new Map(), request = 0, busy = false;
  let view = { x: 0, y: 0, width: 1200, height: 840 }, drag = null;
  const el = (tag, text, className) => {
    const item = document.createElement(tag);
    if (text) item.textContent = text;
    if (className) item.className = className;
    return item;
  };
  const svgEl = (tag, attributes = {}, text) => {
    const item = document.createElementNS(svgNS, tag);
    for (const [name, value] of Object.entries(attributes)) item.setAttribute(name, value);
    if (text) item.textContent = text;
    return item;
  };
  const button = (text, handler, className = 'entry-button') => {
    const item = el('button', text, className);
    item.type = 'button'; item.onclick = handler;
    return item;
  };
  const fail = error => { $('#concept-map-error').textContent = error.message; $('#concept-map-error').hidden = false; };
  const path = () => '/api/concept-maps/' + encodeURIComponent(current.id);
  const nodeName = id => current.nodes.find(item => item.id === id)?.label || id;
  const status = edge => edge.confirmed ? '已确认' : '模型建议';
  const clearError = () => { $('#concept-map-error').hidden = true; };

  async function loadList() {
    const maps = await bridge().api('/api/concept-maps');
    const select = $('#concept-map-saved');
    const first = el('option', maps.length ? '打开已保存的概念图…' : '还没有已保存的概念图');
    first.value = '';
    select.replaceChildren(first, ...maps.map(map => {
      const option = el('option', map.title); option.value = map.id; return option;
    }));
    if (current && maps.some(map => map.id === current.id)) select.value = current.id;
  }

  async function show() {
    clearError();
    const docs = bridge().getSelectedDocuments();
    $('#concept-map-selection').textContent = '已选 ' + docs.length + ' 份资料 · 每张图最多 8 份资料、16 个概念、24 条关系';
    if (!$('#concept-map-title-input').value) $('#concept-map-title-input').value = docs.length ? (docs[0].title + ' · 概念图').slice(0, 120) : '我的概念图';
    if (!dialog.open) dialog.showModal();
    try {
      const [health] = await Promise.all([bridge().api('/api/health'), loadList()]);
      const generate = $('#concept-map-generate');
      const validSelection = docs.length >= 1 && docs.length <= 8;
      generate.disabled = !health.model_configured || !validSelection;
      generate.textContent = !health.model_configured ? '配置模型后生成' : validSelection ? '生成概念图' : '选择 1–8 份资料';
      if (!health.model_configured) $('#concept-map-status').textContent = '生成需要已配置的模型服务。请设置 MODEL_BASE_URL 和 MODEL_NAME 后重启应用。';
      else if (!validSelection) $('#concept-map-status').textContent = '请先在左侧选择 1–8 份资料，再生成概念图。';
    } catch (error) { fail(error); }
  }

  function setCurrent(map, reset = false) {
    current = map;
    if (reset) {
      positions = new Map(); selected = null;
      view = { x: 0, y: 0, width: 1200, height: 840 };
      $('#concept-map-search').value = '';
    }
    const count = map.nodes.length;
    map.nodes.forEach((item, index) => {
      if (positions.has(item.id)) return;
      const columns = count <= 4 ? 2 : count <= 9 ? 3 : 4;
      const rows = Math.ceil(count / columns);
      positions.set(item.id, { x: 145 + (index % columns) * (910 / Math.max(1, columns - 1)),
        y: 115 + Math.floor(index / columns) * (610 / Math.max(1, rows - 1)) });
    });
    $('#concept-map-empty').hidden = true;
    $('#concept-map-content').hidden = false;
    $('#concept-map-name').textContent = map.title;
    $('#concept-map-meta').textContent = map.nodes.length + ' 个概念 · ' + map.relationships.length + ' 条关系 · 已自动保存 · 版本 ' + map.revision;
    for (const format of ['md', 'svg']) $('#concept-map-export-' + format).href = path() + '/export.' + format;
    if (selected?.type === 'node' && !map.nodes.some(item => item.id === selected.id)) selected = null;
    if (selected?.type === 'relationship' && !map.relationships.some(item => item.id === selected.id)) selected = null;
    renderSearch(); renderGraph(); renderInspector();
  }

  async function openMap(id) {
    if (busy) return;
    const ticket = ++request;
    clearError();
    $('#concept-map-status').textContent = '正在载入概念图…';
    try {
      const map = await bridge().api('/api/concept-maps/' + encodeURIComponent(id));
      if (ticket === request) { setCurrent(map, true); $('#concept-map-status').textContent = ''; }
    } catch (error) { if (ticket === request) { fail(error); $('#concept-map-status').textContent = ''; } }
  }

  async function mutate(action, fields) {
    if (busy) return;
    busy = true; clearError();
    $('#concept-map-status').textContent = '正在保存修改…';
    renderInspector();
    try {
      const map = await bridge().api(path(), { method: 'PATCH', body: JSON.stringify({
        expected_revision: current.revision, action, ...fields,
      }) });
      setCurrent(map);
      $('#concept-map-status').textContent = '修改已保存';
    } catch (error) { fail(error); $('#concept-map-status').textContent = '保存失败，可重新打开此图后重试。'; }
    finally { busy = false; renderInspector(); }
  }

  function choose(type, id) {
    selected = { type, id }; renderGraph(); renderInspector();
  }

  function renderSearch() {
    if (!current) return;
    const term = $('#concept-map-search').value.trim().toLocaleLowerCase();
    const matches = current.nodes.filter(item => item.label.toLocaleLowerCase().includes(term));
    $('#concept-map-matches').replaceChildren(...matches.map(item => button(item.label, () => choose('node', item.id), 'concept-chip')));
    $('#concept-map-match-count').textContent = term ? matches.length + ' 个匹配概念' : '';
  }

  function renderGraph() {
    if (!current) return;
    const svg = $('#concept-map-svg');
    svg.replaceChildren();
    svg.setAttribute('viewBox', [view.x, view.y, view.width, view.height].join(' '));
    const defs = svgEl('defs');
    for (const [id, color] of [['suggested', '#87958b'], ['confirmed', '#245e4f']]) {
      const marker = svgEl('marker', { id: 'cm-arrow-' + id, viewBox: '0 0 10 10', refX: 9, refY: 5,
        markerWidth: 7, markerHeight: 7, orient: 'auto-start-reverse' });
      marker.append(svgEl('path', { d: 'M 0 0 L 10 5 L 0 10 z', fill: color })); defs.append(marker);
    }
    svg.append(defs);
    const term = $('#concept-map-search').value.trim().toLocaleLowerCase();
    const matching = new Set(current.nodes.filter(item => item.label.toLocaleLowerCase().includes(term)).map(item => item.id));
    current.relationships.forEach((edge, index) => {
      const a = positions.get(edge.source), b = positions.get(edge.target);
      if (!a || !b) return;
      const dx = b.x - a.x, dy = b.y - a.y;
      const scale = Math.min(87 / Math.max(1, Math.abs(dx)), 30 / Math.max(1, Math.abs(dy)));
      const start = { x: a.x + dx * scale, y: a.y + dy * scale };
      const end = { x: b.x - dx * scale, y: b.y - dy * scale };
      const samePair = current.relationships.filter(item => [item.source, item.target].includes(edge.source) && [item.source, item.target].includes(edge.target));
      const offset = samePair.length > 1 ? (samePair.findIndex(item => item.id === edge.id) - (samePair.length - 1) / 2) * 65 : (index % 2 ? -22 : 22);
      const distance = Math.max(1, Math.hypot(dx, dy));
      const control = { x: (a.x + b.x) / 2 - dy / distance * offset, y: (a.y + b.y) / 2 + dx / distance * offset };
      const state = edge.confirmed ? 'confirmed' : 'suggested';
      const group = svgEl('g', { class: 'concept-edge ' + state + (selected?.id === edge.id ? ' selected' : '') + (term && !matching.has(edge.source) && !matching.has(edge.target) ? ' dimmed' : ''),
        role: 'button', tabindex: 0, 'aria-label': nodeName(edge.source) + ' → ' + edge.label + ' → ' + nodeName(edge.target) + ' · ' + status(edge),
        'data-relationship-id': edge.id });
      const curve = 'M ' + start.x + ' ' + start.y + ' Q ' + control.x + ' ' + control.y + ' ' + end.x + ' ' + end.y;
      group.append(svgEl('path', { d: curve, class: 'concept-edge-hit' }),
        svgEl('path', { d: curve, class: 'concept-edge-line', 'marker-end': 'url(#cm-arrow-' + state + ')' }));
      const labelX = .25 * start.x + .5 * control.x + .25 * end.x;
      const labelY = .25 * start.y + .5 * control.y + .25 * end.y;
      group.append(svgEl('text', { x: labelX, y: labelY - 7, 'text-anchor': 'middle', class: 'concept-edge-label' }, Array.from(edge.label).slice(0, 24).join('')));
      group.append(svgEl('title', {}, edge.label + ' · ' + status(edge)));
      group.onclick = () => choose('relationship', edge.id);
      group.onkeydown = event => { if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); choose('relationship', edge.id); } };
      svg.append(group);
    });
    for (const item of current.nodes) {
      const position = positions.get(item.id);
      const group = svgEl('g', { transform: 'translate(' + position.x + ' ' + position.y + ')',
        class: 'concept-node' + (selected?.id === item.id ? ' selected' : '') + (term && !matching.has(item.id) ? ' dimmed' : ''),
        role: 'button', tabindex: 0, 'aria-label': item.label, 'data-node-id': item.id });
      group.append(svgEl('rect', { x: -87, y: -30, width: 174, height: 60, rx: 12 }));
      const chars = Array.from(item.label), lineLength = 12;
      const lines = chars.length > lineLength ? [chars.slice(0, lineLength).join(''), chars.slice(lineLength, lineLength * 2 - 1).join('') + (chars.length >= lineLength * 2 ? '…' : '')] : [item.label];
      lines.forEach((line, index) => group.append(svgEl('text', { 'text-anchor': 'middle', y: lines.length === 1 ? 5 : -4 + index * 20 }, line)));
      group.append(svgEl('title', {}, item.label));
      group.onkeydown = event => { if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); choose('node', item.id); } };
      svg.append(group);
    }
    $('#concept-map-relationships').replaceChildren(...current.relationships.map(edge => {
      const item = button(nodeName(edge.source) + ' → ' + edge.label + ' → ' + nodeName(edge.target), () => choose('relationship', edge.id), 'concept-relationship-row');
      item.classList.toggle('is-selected', selected?.id === edge.id);
      item.append(el('small', status(edge), edge.confirmed ? 'concept-confirmed' : 'concept-suggested'));
      return item;
    }));
  }

  function field(label, input) {
    const wrapper = el('label', label); wrapper.append(input); return wrapper;
  }

  function renderEvidence(edge, pane) {
    pane.append(el('h3', '支持原文 · ' + edge.evidence.length + ' 段'));
    for (const source of edge.evidence) {
      const details = el('details', '', 'concept-evidence');
      const summary = el('summary', source.title + ' · v' + source.version + (source.stale ? ' · 来源已更新或删除' : ''));
      const open = button('在阅读工作台打开来源 ↗', () => { dialog.close(); bridge().openDocument(source.document_id); }, 'concept-source-link');
      details.append(summary, el('blockquote', source.quote), el('small', '字符 ' + source.start + '–' + source.end + ' · SHA256 ' + source.digest.slice(0, 12)), open);
      if (source.stale) details.append(el('p', '此处保留生成时的原文快照，请对照当前资料核查。', 'stale-note'));
      pane.append(details);
    }
  }

  function renderInspector() {
    const pane = $('#concept-map-inspector');
    pane.replaceChildren();
    if (!selected) {
      pane.append(el('h3', '核对与整理'), el('p', '点击关系查看支持原文，点击概念修改名称、合并或移除。', 'muted compact'));
      if (current) {
        const sources = el('details', '', 'concept-evidence');
        sources.append(el('summary', '来源资料 · ' + current.sources.length + ' 份'));
        for (const source of current.sources) sources.append(button(source.title + ' · v' + source.version, () => { dialog.close(); bridge().openDocument(source.document_id); }, 'concept-source-link'));
        pane.append(sources);
      }
      return;
    }
    const edge = selected.type === 'relationship' && current.relationships.find(item => item.id === selected.id);
    const concept = selected.type === 'node' && current.nodes.find(item => item.id === selected.id);
    if (!edge && !concept) return;
    pane.append(el('h3', edge ? '关系与来源' : '整理概念'));
    const form = el('form'), input = el('input');
    input.required = true; input.maxLength = edge ? 120 : 80;
    input.value = edge ? edge.label : concept.label;
    input.id = edge ? 'concept-relationship-label' : 'concept-node-label';
    if (edge) pane.append(el('p', nodeName(edge.source) + ' → ' + nodeName(edge.target), 'concept-direction'),
      el('span', status(edge), edge.confirmed ? 'tag concept-confirmed' : 'tag concept-suggested'));
    form.append(field(edge ? '关系标签' : '概念名称', input));
    const save = el('button', edge ? '保存标签并确认' : '保存名称', 'primary'); save.type = 'submit'; form.append(save);
    form.onsubmit = event => {
      event.preventDefault();
      if (!input.value.trim()) return;
      mutate(edge ? 'rename_relationship' : 'rename_node', edge ? { relationship_id: edge.id, label: input.value.trim(), confirmed: true } : { node_id: concept.id, label: input.value.trim() });
    };
    pane.append(form);
    if (edge) {
      if (!edge.confirmed) pane.append(button('确认这条关系', () => mutate('confirm_relationship', { relationship_id: edge.id })));
      renderEvidence(edge, pane);
      pane.append(button('移除这条关系', () => mutate('remove_relationship', { relationship_id: edge.id }), 'danger concept-remove'));
    } else {
      const merge = el('form'), target = el('select'); target.id = 'concept-merge-target';
      current.nodes.filter(item => item.id !== concept.id).forEach(item => { const option = el('option', item.label); option.value = item.id; target.append(option); });
      const mergeButton = el('button', '合并到所选概念', 'entry-button'); mergeButton.type = 'submit'; mergeButton.disabled = !target.options.length;
      merge.append(field('合并到', target), mergeButton);
      merge.onsubmit = event => { event.preventDefault(); if (target.value) mutate('merge_nodes', { node_id: concept.id, target_node_id: target.value }); };
      pane.append(merge, el('p', '合并会保留关系上的来源引用，并移除自连接。', 'muted compact'));
      pane.append(button('移除此概念及相关关系', () => mutate('remove_node', { node_id: concept.id }), 'danger concept-remove'));
    }
    if (busy) pane.querySelectorAll('button, input, select').forEach(item => { item.disabled = true; });
  }

  $('#concept-map-create').onclick = show;
  $('#concept-maps-nav').onclick = show;
  $('#close-concept-map').onclick = () => dialog.close();
  $('#concept-map-saved').onchange = event => { if (event.target.value) openMap(event.target.value); };
  $('#concept-map-generate-form').onsubmit = async event => {
    event.preventDefault(); if (busy) return;
    const docs = bridge().getSelectedDocuments();
    if (!docs.length || docs.length > 8) { fail(new Error('请在左侧选择 1–8 份资料后生成概念图。')); return; }
    const title = $('#concept-map-title-input').value.trim();
    if (!title) return;
    const ticket = ++request; busy = true; clearError();
    $('#concept-map-generate').disabled = true;
    $('#concept-map-status').textContent = '正在使用已配置模型阅读 ' + docs.length + ' 份资料并生成概念图…';
    try {
      const map = await bridge().api('/api/concept-maps', { method: 'POST', body: JSON.stringify({ title, document_ids: docs.map(doc => doc.id) }) });
      if (ticket === request) { setCurrent(map, true); await loadList(); $('#concept-map-status').textContent = '概念图已生成并保存，关系待你核对确认。'; }
    } catch (error) { if (ticket === request) { fail(error); $('#concept-map-status').textContent = ''; } }
    finally { busy = false; $('#concept-map-generate').disabled = false; renderInspector(); }
  };
  $('#concept-map-search').oninput = () => { renderSearch(); renderGraph(); };
  $('#concept-map-reload').onclick = () => { if (current) openMap(current.id); };
  function zoom(factor) {
    const width = Math.max(400, Math.min(2400, view.width * factor)), height = width * 840 / 1200;
    view.x += (view.width - width) / 2; view.y += (view.height - height) / 2;
    view.width = width; view.height = height; renderGraph();
  }
  $('#concept-map-zoom-in').onclick = () => zoom(.8);
  $('#concept-map-zoom-out').onclick = () => zoom(1.25);
  $('#concept-map-fit').onclick = () => { view = { x: 0, y: 0, width: 1200, height: 840 }; renderGraph(); };
  const svg = $('#concept-map-svg');
  svg.onpointerdown = event => {
    if (event.button !== 0 || event.target !== svg) return;
    drag = { x: event.clientX, y: event.clientY, origin: { ...view }, moved: false };
    svg.setPointerCapture(event.pointerId);
  };
  svg.onpointermove = event => {
    if (!drag || !current) return;
    const bounds = svg.getBoundingClientRect();
    const ratio = Math.max(view.width / bounds.width, view.height / bounds.height);
    const dx = (event.clientX - drag.x) * ratio, dy = (event.clientY - drag.y) * ratio;
    drag.moved = Math.abs(dx) + Math.abs(dy) > 5;
    view.x = drag.origin.x - dx; view.y = drag.origin.y - dy;
    renderGraph();
  };
  svg.onpointerup = event => {
    if (!drag) return;
    drag = null;
    if (svg.hasPointerCapture(event.pointerId)) svg.releasePointerCapture(event.pointerId);
  };
  svg.onpointercancel = () => { drag = null; };
})();
