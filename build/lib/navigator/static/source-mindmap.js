/* Source-linked topic maps for the saved knowledge workspace. */
(() => {
  'use strict';

  const $ = selector => document.querySelector(selector);
  const svgNS = 'http://www.w3.org/2000/svg';
  const dialog = $('#source-mindmap-dialog');
  const bridge = () => window.sourceMindmapWorkspace;
  let current = null;
  let selectedId = null;
  let busy = false;
  let pan = null;
  let positions = new Map();

  const element = (tag, text, className) => {
    const item = document.createElement(tag);
    if (text !== undefined) item.textContent = text;
    if (className) item.className = className;
    return item;
  };

  const svgElement = (tag, attrs = {}, text) => {
    const item = document.createElementNS(svgNS, tag);
    for (const [name, value] of Object.entries(attrs)) item.setAttribute(name, value);
    if (text !== undefined) item.textContent = text;
    return item;
  };

  const reportError = error => {
    const message = $('#source-mindmap-error');
    message.replaceChildren(document.createTextNode(error.message));
    if (current) {
      const reload = element('button', '重新载入已保存版本', 'source-mindmap-reload');
      reload.type = 'button';
      reload.onclick = () => openMap(current.id);
      message.append(' ', reload);
    }
    message.hidden = false;
    $('#source-mindmap-status').textContent = '修改未保存';
  };

  const mapPath = () => `/api/source-mindmaps/${encodeURIComponent(current.id)}`;
  const rootNode = () => current?.nodes.find(item => item.parent_id === null) || null;
  const childrenOf = parentId => current.nodes
    .filter(item => item.parent_id === parentId)
    .sort((a, b) => a.position - b.position || a.id.localeCompare(b.id));

  function setBusy(value) {
    busy = value;
    for (const button of dialog.querySelectorAll('button')) button.disabled = value;
  }

  function updateSourceSummary(documents) {
    const summary = $('#source-mindmap-selection');
    summary.textContent = documents.length
      ? `当前选择 ${documents.length} 份资料：${documents.map(item => item.title).join('、')}`
      : '从左侧勾选一份或多份已保存资料，再生成主题图。';
  }

  function showEmptyState() {
    if ($('#source-mindmap-empty')) return;
    const empty = element('div', undefined, 'source-mindmap-empty');
    empty.id = 'source-mindmap-empty';
    empty.append(
      element('h3', '从来源中梳理主题'),
      element('p', '选择已保存资料并生成简洁主题层级。每个主题都链接到实际原文段落。'),
    );
    $('#source-mindmap-content').after(empty);
  }

  async function refreshMaps(selectedMapId = current?.id) {
    const maps = await bridge().api('/api/source-mindmaps');
    const select = $('#source-mindmap-saved');
    const options = [element('option', maps.length ? '打开已保存的主题图…' : '还没有已保存的主题图')];
    options[0].value = '';
    for (const map of maps) {
      const count = Number.isInteger(map.node_count) ? ` · ${map.node_count} 个主题` : '';
      const option = element('option', `${map.title}${count}`);
      option.value = map.id;
      options.push(option);
    }
    select.replaceChildren(...options);
    if (selectedMapId && maps.some(item => item.id === selectedMapId)) select.value = selectedMapId;
  }

  async function openDialog() {
    const docs = bridge().getSelectedDocuments();
    updateSourceSummary(docs);
    $('#source-mindmap-error').hidden = true;
    if (!$('#source-mindmap-title').value.trim()) {
      $('#source-mindmap-title').value = docs[0]?.title
        ? `${docs[0].title} · 主题图`.slice(0, 120)
        : '我的主题图';
    }
    if (!dialog.open) dialog.showModal();
    $('#source-mindmap-generate').disabled = docs.length === 0;
    try {
      await refreshMaps();
    } catch (error) {
      reportError(error);
    }
  }

  function visibleTree() {
    const root = rootNode();
    const output = [];
    const laidOut = new Map();
    let row = 0;

    function visit(item, depth) {
      const children = item.collapsed ? [] : childrenOf(item.id);
      const childRows = children.map(child => visit(child, depth + 1));
      const y = childRows.length ? childRows.reduce((sum, value) => sum + value, 0) / childRows.length : row++;
      const point = { x: 130 + depth * 250, y: 100 + y * 128 };
      laidOut.set(item.id, point);
      output.push({ item, point, depth, childCount: childrenOf(item.id).length });
      return y;
    }

    if (root) visit(root, 0);
    positions = laidOut;
    return output;
  }

  function nodeLines(label) {
    const words = label.split(/\s+/);
    const lines = [];
    let line = '';
    for (const word of words) {
      const next = line ? `${line} ${word}` : word;
      if (next.length > 21 && line) {
        lines.push(line);
        line = word;
      } else line = next;
    }
    if (line) lines.push(line);
    return lines.slice(0, 3);
  }

  function renderMap() {
    if (!current) return;
    const svg = $('#source-mindmap-canvas');
    const layout = visibleTree();
    const viewport = current.viewport || { x: 0, y: 0, zoom: 1 };
    const width = Math.max(500, svg.clientWidth || 920) / viewport.zoom;
    const height = Math.max(340, svg.clientHeight || 580) / viewport.zoom;
    svg.setAttribute('viewBox', `${viewport.x} ${viewport.y} ${width} ${height}`);
    svg.replaceChildren();

    const background = svgElement('rect', {
      x: -10000, y: -10000, width: 20000, height: 20000,
      fill: 'url(#source-mindmap-dots)', 'pointer-events': 'none',
    });
    const defs = svgElement('defs');
    const pattern = svgElement('pattern', {
      id: 'source-mindmap-dots', width: 24, height: 24, patternUnits: 'userSpaceOnUse',
    });
    pattern.append(svgElement('circle', { cx: 2, cy: 2, r: 1, fill: '#d9e3da' }));
    defs.append(pattern);
    svg.append(defs, background);

    for (const { item, point } of layout) {
      if (item.parent_id === null) continue;
      const parent = positions.get(item.parent_id);
      if (!parent) continue;
      const startX = parent.x + 88;
      const endX = point.x - 88;
      const middle = (startX + endX) / 2;
      const path = svgElement('path', {
        d: `M${startX} ${parent.y} C${middle} ${parent.y}, ${middle} ${point.y}, ${endX} ${point.y}`,
        class: 'source-mindmap-link',
      });
      const label = svgElement('text', {
        x: middle, y: (parent.y + point.y) / 2 - 7, class: 'source-mindmap-link-label',
        'text-anchor': 'middle',
      }, '建议归类');
      svg.append(path, label);
    }

    for (const { item, point, childCount } of layout) {
      const unsupported = item.origin === 'user';
      const group = svgElement('g', {
        class: `source-mindmap-node${unsupported ? ' is-unsupported' : ''}${item.id === selectedId ? ' is-selected' : ''}`,
        tabindex: 0,
        role: 'button',
        'aria-label': `${item.label}${unsupported ? '，用户添加，暂无来源支持' : ''}`,
        'aria-pressed': item.id === selectedId ? 'true' : 'false',
        'data-node-id': item.id,
      });
      group.append(svgElement('rect', { x: point.x - 88, y: point.y - 38, width: 176, height: 76, rx: 14 }));
      const lines = nodeLines(item.label);
      const firstY = point.y - ((lines.length - 1) * 8);
      const text = svgElement('text', { x: point.x, y: firstY, 'text-anchor': 'middle' });
      lines.forEach((line, index) => text.append(svgElement('tspan', {
        x: point.x, dy: index === 0 ? 0 : 17,
      }, line)));
      group.append(text);
      group.append(svgElement('text', {
        x: point.x, y: point.y + 29, 'text-anchor': 'middle', class: 'source-mindmap-node-meta',
      }, unsupported ? '用户添加 · 无来源支持' : `${item.evidence.length} 个原文依据`));
      if (childCount) {
        group.append(svgElement('circle', { cx: point.x + 74, cy: point.y - 24, r: 12, class: 'source-mindmap-collapse' }));
        group.append(svgElement('text', {
          x: point.x + 74, y: point.y - 20, 'text-anchor': 'middle', class: 'source-mindmap-collapse-mark',
        }, item.collapsed ? '+' : '−'));
      }
      group.addEventListener('click', event => {
        event.stopPropagation();
        if (event.offsetX && event.offsetY) {
          const bounds = svg.getBoundingClientRect();
          const scaleX = Number(svg.viewBox.baseVal.width) / bounds.width;
          const scaleY = Number(svg.viewBox.baseVal.height) / bounds.height;
          const worldX = viewport.x + (event.clientX - bounds.left) * scaleX;
          const worldY = viewport.y + (event.clientY - bounds.top) * scaleY;
          if (Math.hypot(worldX - (point.x + 74), worldY - (point.y - 24)) < 17 && childCount) {
            mutate('toggle_node', { node_id: item.id, collapsed: !item.collapsed });
            return;
          }
        }
        selectedId = item.id;
        renderMap();
        renderEvidence();
      });
      group.addEventListener('keydown', event => {
        if (event.key === ' ' && childCount) {
          event.preventDefault();
          mutate('toggle_node', { node_id: item.id, collapsed: !item.collapsed });
        } else if (event.key === 'Enter' || event.key === ' ') {
          event.preventDefault();
          selectedId = item.id;
          renderMap();
          renderEvidence();
        }
      });
      svg.append(group);
    }
  }

  function renderEvidence() {
    const panel = $('#source-mindmap-evidence');
    panel.replaceChildren();
    const item = current?.nodes.find(node => node.id === selectedId);
    if (!item) {
      panel.append(element('h3', '选择一个主题'), element('p', '查看支持段落，或编辑主题层级。', 'muted compact'));
      return;
    }

    panel.append(element('p', item.parent_id === null ? '主题图根主题' : '主题节点', 'eyebrow'));
    const title = element('h3', item.label);
    panel.append(title);
    if (item.origin === 'user') {
      panel.append(element('p', '用户添加 · 没有来源支持', 'source-mindmap-unsupported-note'));
    }
    const renameLabel = element('label', '重命名主题');
    const renameInput = element('input');
    renameInput.value = item.label;
    renameInput.maxLength = 80;
    renameInput.setAttribute('aria-label', '主题名称');
    const rename = element('button', '保存名称', 'entry-button');
    rename.type = 'button';
    rename.onclick = () => {
      const label = renameInput.value.trim();
      if (label && label !== item.label) mutate('rename_node', { node_id: item.id, label });
    };
    renameLabel.append(renameInput);
    panel.append(renameLabel, rename);

    const siblingList = item.parent_id === null ? [] : childrenOf(item.parent_id);
    const siblingIndex = siblingList.findIndex(child => child.id === item.id);
    const order = element('div', undefined, 'source-mindmap-order');
    const up = element('button', '上移', 'entry-button');
    const down = element('button', '下移', 'entry-button');
    up.type = down.type = 'button';
    up.disabled = busy || siblingIndex <= 0;
    down.disabled = busy || siblingIndex < 0 || siblingIndex >= siblingList.length - 1;
    up.onclick = () => mutate('move_node', { node_id: item.id, parent_id: item.parent_id, position: siblingIndex - 1 });
    down.onclick = () => mutate('move_node', { node_id: item.id, parent_id: item.parent_id, position: siblingIndex + 1 });
    order.append(up, down);
    const addLabel = element('label', '添加子主题');
    const addInput = element('input');
    addInput.maxLength = 80;
    addInput.placeholder = '输入主题名称';
    const add = element('button', '添加', 'entry-button');
    add.type = 'button';
    add.onclick = () => {
      const label = addInput.value.trim();
      if (label) mutate('add_node', { parent_id: item.id, label });
    };
    addLabel.append(addInput);
    order.append(addLabel, add);
    panel.append(order);

    if (item.parent_id !== null) {
      const remove = element('button', '删除主题及其子主题', 'danger source-mindmap-delete');
      remove.type = 'button';
      remove.onclick = () => {
        if (window.confirm(`删除“${item.label}”及其子主题？`)) {
          mutate('delete_node', { node_id: item.id });
        }
      };
      panel.append(remove);
    }

    const evidenceHeading = element('h4', '支持原文');
    panel.append(evidenceHeading);
    if (!item.evidence.length) {
      panel.append(element('p', '这个主题没有来源段落。', 'muted compact'));
      return;
    }

    for (const ref of item.evidence) {
      const card = element('article', undefined, `source-mindmap-evidence-card${ref.stale ? ' is-stale' : ''}`);
      const heading = element('strong', ref.title);
      const locator = element('small', `${ref.citation_id} · v${ref.version} · 字符 ${ref.start}–${ref.end}`);
      const quote = element('blockquote', ref.quote);
      const open = element('button', '打开这段原文', 'source-mindmap-source-link');
      open.type = 'button';
      open.onclick = () => bridge().openSource(ref.document_id, ref);
      card.append(heading, locator, quote);
      if (ref.stale) card.append(element('small', '来源版本已变化', 'source-mindmap-stale'));
      card.append(open);
      panel.append(card);
    }
  }

  async function save(action, fields) {
    if (!current || busy) return;
    $('#source-mindmap-error').hidden = true;
    $('#source-mindmap-status').textContent = '正在保存…';
    setBusy(true);
    try {
      const map = await bridge().api(mapPath(), {
        method: 'PATCH',
        body: JSON.stringify({ expected_revision: current.revision, action, ...fields }),
      });
      renderCurrent(map);
      $('#source-mindmap-status').textContent = '已保存';
    } catch (error) {
      reportError(error);
    } finally {
      setBusy(false);
      renderEvidence();
    }
  }

  function renderCurrent(map) {
    current = map;
    if (!current.viewport) current.viewport = { x: 0, y: 0, zoom: 1 };
    if (!current.nodes.some(item => item.id === selectedId)) selectedId = rootNode()?.id || null;
    $('#source-mindmap-content').hidden = false;
    const empty = $('#source-mindmap-empty');
    if (empty) empty.hidden = true;
    let heading = $('.source-mindmap-map-heading');
    if (!heading) {
      heading = element('div', undefined, 'source-mindmap-map-heading');
      const name = element('h3');
      name.id = 'source-mindmap-name';
      const meta = element('p', undefined, 'muted compact');
      meta.id = 'source-mindmap-meta';
      heading.append(name, meta);
      $('#source-mindmap-content').prepend(heading);
    }
    $('#source-mindmap-name').textContent = current.title;
    $('#source-mindmap-meta').textContent = `${current.nodes.length} 个主题 · ${current.sources.length} 份资料 · 版本 ${current.revision}`;
    $('#source-mindmap-export-svg').href = `${mapPath()}/export.svg`;
    $('#source-mindmap-export-md').href = `${mapPath()}/export.md`;
    renderMap();
    renderEvidence();
    refreshMaps(current.id).catch(reportError);
  }

  async function openMap(id) {
    if (busy) return;
    $('#source-mindmap-error').hidden = true;
    $('#source-mindmap-status').textContent = '正在打开…';
    try {
      const map = await bridge().api(`/api/source-mindmaps/${encodeURIComponent(id)}`);
      current = map;
      selectedId = map.nodes.find(item => item.parent_id === null)?.id || null;
      renderCurrent(map);
      $('#source-mindmap-status').textContent = '';
    } catch (error) {
      reportError(error);
    }
  }

  function fitMap() {
    if (!current) return;
    const layout = visibleTree();
    if (!layout.length) return;
    const svg = $('#source-mindmap-canvas');
    const minX = Math.min(...layout.map(item => item.point.x - 100));
    const maxX = Math.max(...layout.map(item => item.point.x + 100));
    const minY = Math.min(...layout.map(item => item.point.y - 54));
    const maxY = Math.max(...layout.map(item => item.point.y + 54));
    const width = Math.max(360, svg.clientWidth || 920);
    const height = Math.max(280, svg.clientHeight || 580);
    const zoom = Math.min(width / (maxX - minX + 80), height / (maxY - minY + 80), 1.5);
    const viewport = {
      x: minX - 40, y: minY - 40,
      zoom: Math.max(0.15, Math.min(3.5, zoom)),
    };
    if (busy) {
      current.viewport = viewport;
      renderMap();
    } else save('set_view', viewport);
  }

  function zoomBy(factor) {
    if (!current) return;
    const view = current.viewport || { x: 0, y: 0, zoom: 1 };
    const width = Math.max(500, $('#source-mindmap-canvas').clientWidth || 920) / view.zoom;
    const height = Math.max(340, $('#source-mindmap-canvas').clientHeight || 580) / view.zoom;
    const nextZoom = Math.max(0.15, Math.min(3.5, view.zoom * factor));
    const nextWidth = width * view.zoom / nextZoom;
    const nextHeight = height * view.zoom / nextZoom;
    save('set_view', {
      x: view.x + (width - nextWidth) / 2,
      y: view.y + (height - nextHeight) / 2,
      zoom: nextZoom,
    });
  }

  $('#source-mindmap-generate-form').addEventListener('submit', async event => {
    event.preventDefault();
    if (busy) return;
    const documents = bridge().getSelectedDocuments();
    if (!documents.length) {
      $('#source-mindmap-status').textContent = '请先在左侧选择资料。';
      return;
    }
    $('#source-mindmap-error').hidden = true;
    $('#source-mindmap-status').textContent = '正在阅读所选资料并生成主题图…';
    setBusy(true);
    let generated = false;
    try {
      const map = await bridge().api('/api/source-mindmaps', {
        method: 'POST',
        body: JSON.stringify({ title: $('#source-mindmap-title').value.trim(), document_ids: documents.map(item => item.id) }),
      });
      selectedId = map.nodes.find(item => item.parent_id === null)?.id || null;
      renderCurrent(map);
      $('#source-mindmap-status').textContent = '主题图已生成并保存';
      generated = true;
    } catch (error) {
      reportError(error);
    } finally {
      setBusy(false);
    }
    if (generated) fitMap();
  });

  $('#source-mindmap-saved').addEventListener('change', event => {
    if (event.target.value) openMap(event.target.value);
  });
  $('#source-mindmap-close').addEventListener('click', () => dialog.close());
  $('#open-source-mindmaps').addEventListener('click', openDialog);
  $('#source-mindmap-zoom-in').addEventListener('click', () => zoomBy(1.25));
  $('#source-mindmap-zoom-out').addEventListener('click', () => zoomBy(0.8));
  $('#source-mindmap-fit').addEventListener('click', fitMap);
  $('#source-mindmap-export-md').href = '#';
  $('#source-mindmap-export-svg').href = '#';

  const canvas = $('#source-mindmap-canvas');
  canvas.addEventListener('pointerdown', event => {
    if (!current || event.target.closest('.source-mindmap-node')) return;
    pan = { x: event.clientX, y: event.clientY, view: { ...current.viewport }, moved: false };
    canvas.setPointerCapture(event.pointerId);
    canvas.classList.add('is-panning');
  });
  canvas.addEventListener('pointermove', event => {
    if (!pan || !current) return;
    pan.moved = true;
    const bounds = canvas.getBoundingClientRect();
    const view = pan.view;
    const width = Math.max(500, bounds.width || 920) / view.zoom;
    const height = Math.max(340, bounds.height || 580) / view.zoom;
    const x = pan.x - event.clientX;
    const y = pan.y - event.clientY;
    const deltaX = x * width / Math.max(1, bounds.width);
    const deltaY = y * height / Math.max(1, bounds.height);
    current.viewport = { ...view, x: view.x + deltaX, y: view.y + deltaY };
    renderMap();
  });
  canvas.addEventListener('pointerup', () => {
    if (!pan || !current) return;
    const moved = pan.moved;
    pan = null;
    canvas.classList.remove('is-panning');
    if (moved) save('set_view', current.viewport);
  });
  canvas.addEventListener('pointercancel', () => {
    pan = null;
    canvas.classList.remove('is-panning');
  });

  $('#source-mindmap-content').hidden = true;
  showEmptyState();
})();
