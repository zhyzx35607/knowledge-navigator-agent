(() => {
  const dataElement = document.getElementById("offline-pack-data");
  const searchInput = document.getElementById("document-search");
  const documentList = document.getElementById("document-list");
  const chapterList = document.getElementById("chapter-list");
  const reader = document.getElementById("reader");
  const documents = (JSON.parse(dataElement.textContent).documents || []).map((item, index) => ({
    ...item,
    id: String(item.id ?? index),
  }));
  let activeId = documents[0]?.id;

  function safeSourceUrl(value) {
    try {
      const url = new URL(value);
      return ["http:", "https:"].includes(url.protocol) ? url.href : "";
    } catch {
      return "";
    }
  }

  function safeLocalPath(value) {
    if (!value || value.startsWith("/") || value.startsWith("\\") || /^[a-z][a-z\d+.-]*:/i.test(value)) return "";
    try {
      if (decodeURIComponent(value).split(/[\\/]/).includes("..")) return "";
    } catch {
      return "";
    }
    return value;
  }

  function renderDocumentList() {
    documentList.replaceChildren();
    documents.forEach((item, index) => {
      const link = document.createElement("a");
      link.className = "document-link";
      link.href = `#doc-${encodeURIComponent(item.id || index)}`;
      link.dataset.documentId = item.id;
      link.textContent = item.title || `未命名资料 ${index + 1}`;
      link.addEventListener("click", (event) => {
        event.preventDefault();
        showDocument(item.id);
      });
      documentList.append(link);
    });
    document.getElementById("document-count").textContent = `${documents.length} 篇资料`;
    document.getElementById("pack-count").textContent = `共 ${documents.length} 篇`;
  }

  function safeBody(html) {
    const parsed = new DOMParser().parseFromString(`<body>${html || ""}</body>`, "text/html");
    parsed.querySelectorAll("script,style,iframe,object,embed,form,base,meta,link,svg,math,canvas").forEach((node) => node.remove());
    parsed.body.querySelectorAll("*").forEach((node) => {
      [...node.attributes].forEach((attribute) => {
        const name = attribute.name.toLowerCase();
        const value = attribute.value.trim();
        if (name.startsWith("on") || name === "srcdoc" || name === "style" || name === "srcset" || name === "autoplay") node.removeAttribute(attribute.name);
        if (["src", "href", "poster", "xlink:href"].includes(name)) {
          const isLocal = value.startsWith("#") || value.startsWith("./") || value.startsWith("../") || (!/^[a-z][a-z\d+.-]*:/i.test(value) && !value.startsWith("//"));
          const isLink = name === "href" && /^(https?:|mailto:)/i.test(value);
          const isDataImage = name === "src" && /^data:image\/(?:png|jpeg|gif|webp);/i.test(value);
          if (!isLocal && !isLink && !isDataImage) node.removeAttribute(attribute.name);
        }
      });
      if (node.tagName === "A") {
        node.setAttribute("rel", "noopener noreferrer");
        if (/^https?:\/\//i.test(node.getAttribute("href") || "")) node.setAttribute("target", "_blank");
      }
    });
    const container = document.createElement("div");
    [...parsed.body.childNodes].forEach((node) => container.append(document.importNode(node, true)));
    return container;
  }

  function renderChapters(item) {
    chapterList.replaceChildren();
    const sections = item.sections || [];
    sections.forEach((section) => {
      const link = document.createElement("a");
      link.className = "chapter-link";
      link.dataset.level = section.level || 2;
      link.href = `#${encodeURIComponent(section.id)}`;
      link.textContent = section.title || "未命名章节";
      chapterList.append(link);
    });
    if (!sections.length) chapterList.innerHTML = '<span class="sidebar-note">此资料没有章节标题</span>';
  }

  function showDocument(id) {
    const item = documents.find((documentItem) => documentItem.id === id);
    if (!item) return;
    activeId = id;
    document.querySelectorAll(".document-link").forEach((link) => {
      if (link.dataset.documentId === id) link.setAttribute("aria-current", "page");
      else link.removeAttribute("aria-current");
    });

    const heading = document.createElement("header");
    heading.className = "article-heading";
    const title = document.createElement("h1");
    title.textContent = item.title || "未命名资料";
    heading.append(title);
    const provenance = document.createElement("div");
    provenance.className = "provenance";
    const sourceRow = document.createElement("div");
    sourceRow.className = "provenance-row";
    const sourceLabel = document.createElement("span");
    sourceLabel.className = "provenance-label";
    sourceLabel.textContent = "原始来源";
    sourceRow.append(sourceLabel);
    const sourceUrl = safeSourceUrl(item.source_url);
    if (sourceUrl) {
      const source = document.createElement("a");
      source.className = "source-link";
      source.href = sourceUrl;
      source.target = "_blank";
      source.rel = "noopener noreferrer";
      source.textContent = item.source_url;
      sourceRow.append(source);
    } else {
      const unknownSource = document.createElement("span");
      unknownSource.textContent = "来源地址未记录";
      sourceRow.append(unknownSource);
    }
    const importedRow = document.createElement("div");
    importedRow.className = "provenance-row";
    const importedLabel = document.createElement("span");
    importedLabel.className = "provenance-label";
    importedLabel.textContent = "导入时间";
    const importedValue = document.createElement("time");
    importedValue.textContent = item.imported_at || "未记录";
    importedRow.append(importedLabel, importedValue);
    provenance.append(sourceRow, importedRow);
    heading.append(provenance);

    const body = document.createElement("section");
    body.className = "article-body";
    body.setAttribute("aria-label", "资料正文");
    body.append(safeBody(item.body_html));
    const parts = [heading, body];
    if (item.attachments?.length) parts.push(renderAttachments(item.attachments));
    if (item.missing_resources?.length) parts.push(renderMissingResources(item.missing_resources));
    reader.replaceChildren(...parts);
    renderChapters(item);
    reader.scrollIntoView({ block: "start" });
    history.replaceState(null, "", `#doc-${encodeURIComponent(id)}`);
  }

  function renderAttachments(attachments) {
    const section = document.createElement("section");
    section.className = "attachments";
    const title = document.createElement("h2");
    title.textContent = "随包附件";
    const list = document.createElement("ul");
    attachments.forEach((attachment) => {
      const row = document.createElement("li");
      const link = document.createElement("a");
      link.href = safeLocalPath(attachment.path) || "#";
      link.textContent = attachment.name || attachment.path;
      if (link.href !== "#") link.setAttribute("download", "");
      row.append(link);
      list.append(row);
    });
    section.append(title, list);
    return section;
  }

  function renderMissingResources(resources) {
    const section = document.createElement("section");
    section.className = "missing-resources";
    const title = document.createElement("h2");
    title.textContent = "未包含的远程资源";
    const note = document.createElement("p");
    note.className = "missing-note";
    note.textContent = "这些资源没有保存在应用中，因此未加入阅读包。联网后可回到原始来源查看。";
    const list = document.createElement("ul");
    resources.forEach((resource) => {
      const row = document.createElement("li");
      row.textContent = String(resource ?? "");
      list.append(row);
    });
    section.append(title, note, list);
    return section;
  }

  searchInput.addEventListener("input", () => {
    const query = searchInput.value.trim().toLocaleLowerCase();
    const visible = [...documentList.querySelectorAll(".document-link")].filter((link) => {
      const matches = link.textContent.toLocaleLowerCase().includes(query);
      link.hidden = !matches;
      return matches;
    });
    documentList.querySelector(".no-results")?.remove();
    if (!visible.length) {
      const empty = document.createElement("p");
      empty.className = "no-results";
      empty.textContent = "没有找到匹配的资料标题";
      documentList.append(empty);
    } else if (activeId && !visible.some((link) => link.dataset.documentId === activeId)) {
      showDocument(visible[0].dataset.documentId);
    }
  });

  renderDocumentList();
  if (documents.length) showDocument(activeId);
  else reader.innerHTML = '<div class="empty-state">此阅读包中没有资料。</div>';
})();
