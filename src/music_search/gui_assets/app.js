const state = {
  activeScope: "album",
  selectedKey: null,
  hasInteracted: false,
  downloadPath: "./downloads",
  lastDownloadedAlbum: null,
};

const summaryCards = document.getElementById("summary-cards");
const searchForm = document.getElementById("search-form");
const resetButton = document.getElementById("reset-button");
const queryInput = document.getElementById("query-input");
const queryHelp = document.getElementById("query-help");
const advancedFilters = document.getElementById("advanced-filters");
const filtersHint = document.getElementById("filters-hint");
const scopeSelect = document.getElementById("scope-select");
const resultsList = document.getElementById("results-list");
const resultsMeta = document.getElementById("results-meta");
const searchStatus = document.getElementById("search-status");
const detailBody = document.getElementById("detail-body");
const detailMeta = document.getElementById("detail-meta");
const searchExamples = Array.from(document.querySelectorAll(".search-example"));
const layout = document.querySelector(".layout");

document.addEventListener("DOMContentLoaded", async () => {
  updateQueryGuidance();
  updateExampleVisibility();
  updateFilterGroups();
  syncAdvancedFiltersPanel();
  setupInteractionListeners();
  setupConfigListeners();
  setupReviewListeners();
  await loadConfig();
  await loadSummary();
  await loadPendingReviews();
  resultsMeta.textContent = "Ready to search. Enter a query above or click an example to begin.";
  detailMeta.textContent = "Select a result to inspect metadata, files, and manifest entries.";
  detailBody.className = "detail-body empty-state";
  detailBody.textContent = "No result selected yet.";
  const backToTopBtnInit = document.getElementById("back-to-top-btn");
  if (backToTopBtnInit) backToTopBtnInit.hidden = true;
});

function setupInteractionListeners() {
  for (const button of searchExamples) {
    button.addEventListener("click", async () => {
      const scope = button.dataset.scope || "album";
      scopeSelect.value = scope;
      queryInput.value = button.dataset.example || "";
      updateQueryGuidance();
      updateExampleVisibility();
      updateFilterGroups();
      await runSearch();
    });
  }

  const advancedInputs = advancedFilters.querySelectorAll('input[name="artist"], input[name="title"], input[name="year"], input[name="genre"], input[name="identifier"]');
  for (const input of advancedInputs) {
    input.addEventListener("focus", () => {
      if (window.innerWidth <= 640 && !advancedFilters.open) {
        advancedFilters.open = true;
      }
    });
  }

  // Bootstrap panel actions
  const buildDbBtn = document.getElementById("build-db-btn");
  const copySyncCmdBtn = document.getElementById("copy-sync-cmd-btn");

  if (buildDbBtn) {
    buildDbBtn.addEventListener("click", async () => {
      buildDbBtn.disabled = true;
      buildDbBtn.textContent = "Syncing...";
      try {
        const result = await postJson("/api/sync", {});
        if (result.status === "already_running") {
          buildDbBtn.textContent = "Already syncing...";
          return;
        }
        pollSyncStatus();
      } catch (error) {
        buildDbBtn.textContent = "Build database";
        buildDbBtn.disabled = false;
        alert("Failed to start sync: " + error);
      }
    });
  }

  if (copySyncCmdBtn) {
    copySyncCmdBtn.addEventListener("click", () => {
      const cmd = "music-search sync --db music-search.sqlite --sources sources.toml";
      navigator.clipboard.writeText(cmd).then(() => {
        copySyncCmdBtn.textContent = "Copied!";
        setTimeout(() => {
          copySyncCmdBtn.textContent = "Copy command";
        }, 2000);
      }).catch(() => {
        alert("Copy failed. Select and copy manually:\n\n" + cmd);
      });
    });
  }

  const backToTopBtn = document.getElementById("back-to-top-btn");
  if (backToTopBtn) {
    backToTopBtn.addEventListener("click", () => {
      scrollToTop();
    });
  }
}

function setupConfigListeners() {
  const selectFolderBtn = document.getElementById("select-folder-btn");
  if (selectFolderBtn) {
    selectFolderBtn.addEventListener("click", async () => {
      try {
        selectFolderBtn.disabled = true;
        selectFolderBtn.textContent = "Opening...";
        const result = await postJson("/api/select-folder", {});
        if (result.path) {
          await postJson("/api/config", { key: "download_path", value: result.path });
          state.downloadPath = result.path;
          updateDownloadPathDisplay();
        }
      } catch (error) {
        console.error("Failed to select folder:", error);
        alert("Could not open folder picker. Please enter the path manually in the CLI.");
      } finally {
        selectFolderBtn.disabled = false;
        selectFolderBtn.textContent = "Choose folder...";
      }
    });
  }
}

async function loadConfig() {
  try {
    const config = await fetchJson("/api/config");
    if (config.download_path) {
      state.downloadPath = config.download_path;
      updateDownloadPathDisplay();
    }
  } catch (error) {
    console.error("Failed to load config:", error);
  }
}

function updateDownloadPathDisplay() {
  const input = document.getElementById("download-path-input");
  if (input) {
    input.value = state.downloadPath;
  }
}

scopeSelect.addEventListener("change", () => {
  updateQueryGuidance();
  updateExampleVisibility();
  updateFilterGroups();
});

searchForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  await runSearch();
});

resetButton.addEventListener("click", () => {
  searchForm.reset();
  scopeSelect.value = "album";
  searchForm.elements.match.value = "all";
  searchForm.elements.limit.value = "10";
  state.selectedKey = null;
  updateQueryGuidance();
  updateExampleVisibility();
  updateFilterGroups();
  syncAdvancedFiltersPanel();
  resultsList.innerHTML = "";
  resultsMeta.textContent = "Ready to search. Enter a query above or click an example to begin.";
  detailMeta.textContent = "Select a result to inspect metadata, files, and manifest entries.";
  detailBody.className = "detail-body empty-state";
  detailBody.textContent = "No result selected yet.";
  const backToTopBtnReset = document.getElementById("back-to-top-btn");
  if (backToTopBtnReset) backToTopBtnReset.hidden = true;
  if (layout) layout.classList.remove("has-results");
  queryInput.focus();
});



async function loadSummary() {
  const payload = await fetchJson("/api/summary");
  summaryCards.innerHTML = "";

  const dbCard = createNode("article", "summary-card database-card");
  dbCard.innerHTML = `
    <span class="label">Database</span>
    <div class="value mono">${escapeHtml(payload.db_path)}</div>
  `;
  summaryCards.appendChild(dbCard);

  let totalItems = 0;
  for (const [key, value] of Object.entries(payload.counts)) {
    totalItems += Number(value) || 0;
    const card = createNode("article", "summary-card");
    card.innerHTML = `
      <span class="label">${escapeHtml(capitalize(key))}</span>
      <div class="value">${Number(value).toLocaleString()}</div>
    `;
    summaryCards.appendChild(card);
  }

  // Show/hide bootstrap panel based on empty state
  const bootstrapPanel = document.getElementById("bootstrap-panel");
  if (bootstrapPanel) {
    if (totalItems === 0) {
      bootstrapPanel.hidden = false;
    } else {
      bootstrapPanel.hidden = true;
    }
  }
}

async function runSearch() {
  const params = new URLSearchParams();
  const formData = new FormData(searchForm);
  const searchContext = buildSearchContext(formData);
  for (const [key, value] of formData.entries()) {
    const normalized = String(value).trim();
    if (normalized) {
      params.set(key, normalized);
    }
  }

  const scope = params.get("scope") || "album";
  state.activeScope = scope;
  searchStatus.hidden = false;
  resultsMeta.textContent = "";
  detailMeta.textContent = "Select a result to inspect metadata, files, and manifest entries.";
  detailBody.className = "detail-body empty-state";
  detailBody.textContent = "No result selected yet.";
  const backToTopBtn = document.getElementById("back-to-top-btn");
  if (backToTopBtn) backToTopBtn.hidden = true;
  if (layout) layout.classList.add("has-results");

  try {
    const payload = await fetchJson(`/api/search?${params.toString()}`);
    renderResults(payload, scope, searchContext);
    scrollToResults();
  } finally {
    searchStatus.hidden = true;
  }
}

function renderResults(payload, scope, searchContext) {
  const results = payload.results || [];
  const total = payload.total ?? results.length;
  const totalExact = payload.total_exact ?? true;
  const limit = payload.limit ?? results.length;
  const hasMore = payload.has_more ?? false;

  state.selectedKey = null;
  resultsList.innerHTML = "";
  resultsMeta.textContent = describeResults(results.length, total, totalExact, limit, hasMore, scope, searchContext);

  if (!results.length) {
    const empty = createNode("div", "empty-state");
    empty.textContent = "No matches. Try a broader query, clear advanced filters, or leave the query empty to browse the index.";
    resultsList.appendChild(empty);
    return;
  }

  for (const result of results) {
    const key = scope === "album"
      ? `${result.identifier}:${result.album_path}`
      : result.identifier;
    const button = createNode("button", "result-card secondary");
    if (scope === "album" && result.downloaded) {
      button.classList.add("result-card--downloaded");
    }
    if (scope === "album" && result.download_partial) {
      button.classList.add("result-card--partial");
    }
    button.type = "button";
    button.innerHTML = renderResultCard(result, scope);
    button.addEventListener("click", async () => {
      state.selectedKey = key;
      highlightActiveResult();
      await loadDetail(result, scope);
      scrollToDetail();
    });
    button.dataset.resultKey = key;
    resultsList.appendChild(button);
  }
}

function buildSearchContext(formData) {
  const scope = String(formData.get("scope") || "album").trim() || "album";
  const query = String(formData.get("query") || "").trim();
  const hasAdvancedFilters = ["artist", "title", "year", "genre", "identifier"].some((name) => {
    return String(formData.get(name) || "").trim();
  });
  const usesCustomMatch = String(formData.get("match") || "all").trim() !== "all";
  const usesCustomLimit = String(formData.get("limit") || "10").trim() !== "10";
  return {
    scope,
    query,
    hasAdvancedFilters: hasAdvancedFilters || usesCustomMatch || usesCustomLimit,
  };
}

function describeResults(count, total, totalExact, limit, hasMore, scope, searchContext) {
  const label = scope === "album" ? "albums" : "archive items";
  const totalDisplay = totalExact ? total : `${total}+`;

  if (searchContext.query) {
    if (hasMore) {
      return `Showing ${count} of ${totalDisplay} ${label} for "${searchContext.query}".`;
    }
    return `${count} result${count === 1 ? "" : "s"} for "${searchContext.query}".`;
  }

  if (searchContext.hasAdvancedFilters) {
    if (hasMore) {
      return `Showing ${count} of ${totalDisplay} ${label} for the current filters.`;
    }
    return `${count} result${count === 1 ? "" : "s"} for the current filters.`;
  }

  if (hasMore) {
    return `Showing ${count} of ${totalDisplay} ${label}. Start with a name, year, or open advanced filters to narrow the list.`;
  }

  return `Showing ${count} ${label} from the local index. Start with a name, year, or open advanced filters to narrow the list.`;
}

function syncAdvancedFiltersPanel() {
  advancedFilters.open = window.innerWidth >= 960 || hasNonDefaultAdvancedValues();
}

function hasNonDefaultAdvancedValues() {
  const formData = new FormData(searchForm);
  const searchContext = buildSearchContext(formData);
  return searchContext.hasAdvancedFilters;
}

function updateQueryGuidance() {
  const scope = scopeSelect.value || "album";
  if (scope === "item") {
    queryInput.placeholder = "Search archive items by title, creator, or identifier...";
    queryHelp.innerHTML = "Search item titles, creators, years, or identifiers. Try plain text first, or use <code>identifier:</code> when you know the archive item. Leave it empty to browse indexed items.";
    if (filtersHint) filtersHint.textContent = "Pin exact identifier or title";
    return;
  }
  queryInput.placeholder = "Search albums by name, artist, or year...";
  queryHelp.innerHTML = "Search by album or artist name, or add inline fields like <code>artist:</code> and <code>year:</code>. Leave it empty to browse indexed albums.";
  if (filtersHint) filtersHint.textContent = "Pin exact artist, year, or genre";
}

function updateExampleVisibility() {
  const scope = scopeSelect.value || "album";
  for (const button of searchExamples) {
    const isVisible = (button.dataset.scope || "album") === scope;
    button.hidden = !isVisible;
  }
}

function updateFilterGroups() {
  const scope = scopeSelect.value || "album";
  const groups = advancedFilters.querySelectorAll("[data-scope-group]");
  for (const group of groups) {
    const groupScope = group.dataset.scopeGroup;
    if (groupScope === "common") continue;
    const isHidden = groupScope !== scope;
    group.classList.toggle("is-hidden", isHidden);
    const inputs = group.querySelectorAll("input, select");
    for (const input of inputs) {
      input.disabled = isHidden;
    }
  }
}

function renderResultCard(result, scope) {
  const badges = [];
  if (scope === "album" && result.downloaded) badges.push(`<span class="downloaded-badge">Descargado</span>`);
  if (scope === "album" && result.download_partial) badges.push(`<span class="downloaded-badge badge--partial">Parcial</span>`);
  if (scope === "album" && result.normalized) badges.push(`<span class="downloaded-badge badge--normalized">Normalizado</span>`);
  const badgeHtml = badges.length ? `<div class="result-card-badges">${badges.join("")}</div>` : "";

  if (scope === "album") {
    return `
      <div class="result-card-header">
        <h3>${escapeHtml(result.display_title)}</h3>
        ${badgeHtml}
      </div>
      <p class="subline mono">${escapeHtml(result.identifier)}:${escapeHtml(result.album_path)}</p>
      <p class="subline">${escapeHtml(result.file_count)} file(s) | ${escapeHtml(result.release_year || "unknown year")}</p>
      <p class="score">score ${Math.round(result.score || 0)}</p>
    `;
  }

  return `
    <h3>${escapeHtml(result.display_title)}</h3>
    <p class="subline mono">${escapeHtml(result.identifier)}</p>
    <p class="subline">${escapeHtml(result.creator || "unknown creator")} | ${escapeHtml((result.date || "").slice(0, 4) || "unknown year")}</p>
    <p class="score">score ${Math.round(result.score || 0)}</p>
  `;
}

async function loadDetail(result, scope) {
  detailMeta.textContent = "Loading detail...";
  const params = new URLSearchParams({ identifier: result.identifier });
  const endpoint = scope === "album"
    ? `/api/album?${params.toString()}&album_path=${encodeURIComponent(result.album_path)}`
    : `/api/item?${params.toString()}`;
  const payload = await fetchJson(endpoint);
  detailMeta.textContent = scope === "album"
    ? `${payload.files.length} file(s) and ${payload.manifest.length} manifest entrie(s).`
    : `${payload.files.length} file(s) across ${payload.album_groups.length} derived album group(s).`;
  renderDetail(payload);
}

function renderDetail(payload) {
  detailBody.className = "detail-body";
  detailBody.innerHTML = "";

  const backToTopBtn = document.getElementById("back-to-top-btn");
  if (backToTopBtn) backToTopBtn.hidden = false;

  const downloadBtn = document.getElementById("download-btn");
  if (downloadBtn) {
    downloadBtn.hidden = payload.scope !== "album";
    downloadBtn.disabled = false;
    downloadBtn.onclick = null;
    downloadBtn.textContent = "Download album";
    if (payload.scope === "album") {
      if (payload.album && payload.album.downloaded) {
        downloadBtn.disabled = true;
        downloadBtn.textContent = "Ya descargado";
      } else if (payload.album && payload.album.download_partial) {
        downloadBtn.textContent = "Reanudar descarga";
        downloadBtn.onclick = () => startDownload(payload.album);
      } else {
        downloadBtn.onclick = () => startDownload(payload.album);
      }
    }
  }

  if (payload.scope === "album") {
    renderAlbumDetail(payload);
    return;
  }
  renderItemDetail(payload);
}

function renderAlbumDetail(payload) {
  const album = payload.album;
  detailBody.appendChild(renderKeyValueSection("Album", [
    ["Display", album.display_title],
    ["Target", `${album.identifier}:${album.album_path}`],
    ["Archive item", album.item_title || album.identifier],
    ["Creator", album.creator || ""],
    ["Year", album.release_year || (album.date || "").slice(0, 4)],
    ["Files", String(album.file_count)],
    ["Total size", formatBytes(album.total_size)],
    ["Fetched", album.fetched_at || ""],
    ["Downloaded", album.downloaded ? "Yes" : (album.download_partial ? "Partial" : "No")],
    ["Normalized", album.normalized ? "Yes" : (album.downloaded ? "Pending" : "N/A")],
  ]));

  if (payload.enrichment) {
    detailBody.appendChild(renderKeyValueSection("MusicBrainz enrichment", [
      ["State", payload.enrichment.match_state || ""],
      ["Confidence", String(payload.enrichment.confidence_score ?? "")],
      ["Canonical artist", payload.enrichment.canonical_artist || ""],
      ["Canonical title", payload.enrichment.canonical_title || ""],
      ["Release ID", payload.enrichment.release_id || ""],
      ["Release type", payload.enrichment.release_type || ""],
    ]));
  }

  detailBody.appendChild(renderFileSection(payload.files));
  detailBody.appendChild(renderManifestSection(payload.manifest));
}

function renderItemDetail(payload) {
  const item = payload.item;
  detailBody.appendChild(renderKeyValueSection("Archive item", [
    ["Identifier", item.identifier],
    ["Title", item.title || item.identifier],
    ["Creator", item.creator || ""],
    ["Year", (item.date || "").slice(0, 4)],
    ["Collection", item.collection || ""],
    ["Media type", item.mediatype || ""],
    ["Fetched", item.fetched_at || ""],
  ]));

  const groups = createNode("section", "detail-section");
  groups.innerHTML = "<h4>Derived album groups</h4>";
  const list = createNode("div", "album-groups");
  for (const group of payload.album_groups) {
    const node = createNode("article", "stat-chip");
    node.innerHTML = `
      <strong>${escapeHtml(group.album_path)}</strong>
      <p>${escapeHtml(group.file_count)} file(s)</p>
      <p>${escapeHtml(formatBytes(group.total_size))}</p>
    `;
    list.appendChild(node);
  }
  groups.appendChild(list);
  detailBody.appendChild(groups);

  detailBody.appendChild(renderMetadataSection(payload.metadata));
  detailBody.appendChild(renderFileSection(payload.files));
  detailBody.appendChild(renderManifestSection(payload.manifest));
}

function renderKeyValueSection(title, pairs) {
  const section = createNode("section", "detail-section");
  section.innerHTML = `<h4>${escapeHtml(title)}</h4>`;
  const grid = createNode("div", "key-value-grid");
  for (const [label, value] of pairs) {
    if (!value) {
      continue;
    }
    const block = createNode("article", "key-value");
    block.innerHTML = `
      <small>${escapeHtml(label)}</small>
      <p>${escapeHtml(String(value))}</p>
    `;
    grid.appendChild(block);
  }
  section.appendChild(grid);
  return section;
}

function renderMetadataSection(metadata) {
  const section = createNode("section", "detail-section");
  section.innerHTML = "<h4>Metadata JSON</h4>";
  const details = createNode("details", "");
  details.innerHTML = `
    <summary>Show raw metadata</summary>
    <pre>${escapeHtml(JSON.stringify(metadata, null, 2))}</pre>
  `;
  section.appendChild(details);
  return section;
}

function renderFileSection(files) {
  const section = createNode("section", "detail-section");
  const details = createNode("details", "collapsible-section");
  const summary = createNode("summary", "collapsible-summary");
  summary.innerHTML = `<span class="collapsible-toggle" aria-hidden="true">▸</span> Files (${files.length})`;
  details.appendChild(summary);
  const list = createNode("div", "files-list");
  for (const file of files) {
    const row = createNode("article", "file-row");
    row.innerHTML = `
      <p><a href="${escapeAttribute(file.url)}" target="_blank" rel="noreferrer">${escapeHtml(file.name)}</a></p>
      <p class="meta-list">${escapeHtml(file.format || "unknown format")} | ${escapeHtml(file.source || "unknown source")} | ${escapeHtml(formatBytes(file.size || 0))}</p>
    `;
    list.appendChild(row);
  }
  details.appendChild(list);
  section.appendChild(details);
  return section;
}

function renderManifestSection(entries) {
  const section = createNode("section", "detail-section");
  section.innerHTML = `<h4>Manifest preview</h4>`;

  const actions = createNode("div", "manifest-actions");
  const copyButton = createNode("button", "secondary");
  copyButton.type = "button";
  copyButton.textContent = "Copy manifest JSON";
  copyButton.addEventListener("click", async () => {
    await navigator.clipboard.writeText(JSON.stringify(entries, null, 2));
    copyButton.textContent = "Copied";
    window.setTimeout(() => {
      copyButton.textContent = "Copy manifest JSON";
    }, 1200);
  });
  actions.appendChild(copyButton);
  section.appendChild(actions);

  const details = createNode("details", "collapsible-section");
  const summary = createNode("summary", "collapsible-summary");
  summary.innerHTML = `<span class="collapsible-toggle" aria-hidden="true">▸</span> Show entries (${entries.length})`;
  details.appendChild(summary);

  const list = createNode("div", "manifest-list");
  for (const entry of entries) {
    const node = createNode("article", "manifest-entry");
    node.innerHTML = `
      <h5>${escapeHtml(entry.kind)} | <a href="${escapeAttribute(entry.url)}" target="_blank" rel="noreferrer">${escapeHtml(entry.name)}</a></h5>
      <p>${escapeHtml(entry.format || "metadata")} | ${escapeHtml(formatBytes(entry.size || 0))}</p>
    `;
    list.appendChild(node);
  }
  details.appendChild(list);
  section.appendChild(details);

  const rawDetails = createNode("details", "collapsible-section");
  rawDetails.innerHTML = `
    <summary class="collapsible-summary"><span class="collapsible-toggle" aria-hidden="true">▸</span> Raw manifest JSON</summary>
    <pre>${escapeHtml(JSON.stringify(entries, null, 2))}</pre>
  `;
  section.appendChild(rawDetails);
  return section;
}

function highlightActiveResult() {
  document.querySelectorAll("[data-result-key]").forEach((node) => {
    node.classList.toggle("active", node.dataset.resultKey === state.selectedKey);
  });
}

function createNode(tagName, className) {
  const node = document.createElement(tagName);
  if (className) {
    node.className = className;
  }
  return node;
}

async function fetchJson(url) {
  const response = await fetch(url);
  if (!response.ok) {
    let message = `${response.status} ${response.statusText}`;
    try {
      const payload = await response.json();
      if (payload.error) {
        message = payload.error;
      }
    } catch (_error) {
      // Ignore JSON parsing failures and use the HTTP message.
    }
    throw new Error(message);
  }
  return response.json();
}

async function postJson(url, data) {
  const response = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(data),
  });
  if (!response.ok) {
    let message = `${response.status} ${response.statusText}`;
    try {
      const payload = await response.json();
      if (payload.error) {
        message = payload.error;
      }
    } catch (_error) {
      // Ignore JSON parsing failures and use the HTTP message.
    }
    throw new Error(message);
  }
  return response.json();
}

async function pollSyncStatus() {
  const buildDbBtn = document.getElementById("build-db-btn");
  const bootstrapPanel = document.getElementById("bootstrap-panel");
  try {
    const status = await fetchJson("/api/sync/status");
    if (status.status === "running") {
      if (buildDbBtn) {
        buildDbBtn.textContent = `Syncing... ${status.synced || 0}/${status.total || "?"}`;
      }
      setTimeout(pollSyncStatus, 2000);
    } else if (status.status === "completed") {
      if (buildDbBtn) {
        buildDbBtn.textContent = "Build database";
        buildDbBtn.disabled = false;
      }
      await loadSummary();
    } else if (status.status === "error") {
      if (buildDbBtn) {
        buildDbBtn.textContent = "Build database";
        buildDbBtn.disabled = false;
      }
      alert("Sync failed: " + (status.error || "unknown error"));
    } else {
      if (buildDbBtn) {
        buildDbBtn.textContent = "Build database";
        buildDbBtn.disabled = false;
      }
    }
  } catch (_error) {
    if (buildDbBtn) {
      buildDbBtn.textContent = "Build database";
      buildDbBtn.disabled = false;
    }
  }
}

window.addEventListener("error", (event) => {
  searchStatus.hidden = true;
  resultsMeta.textContent = `Error: ${event.message}`;
});

window.addEventListener("unhandledrejection", (event) => {
  searchStatus.hidden = true;
  resultsMeta.textContent = `Error: ${event.reason?.message || event.reason || "request failed"}`;
});

function formatBytes(value) {
  const bytes = Number(value || 0);
  if (!bytes) {
    return "0 B";
  }
  const units = ["B", "KB", "MB", "GB", "TB"];
  let size = bytes;
  let unit = 0;
  while (size >= 1024 && unit < units.length - 1) {
    size /= 1024;
    unit += 1;
  }
  return `${size.toFixed(size >= 10 || unit === 0 ? 0 : 1)} ${units[unit]}`;
}

function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function escapeAttribute(value) {
  return escapeHtml(value);
}

function capitalize(value) {
  return value.charAt(0).toUpperCase() + value.slice(1);
}

// Viewport/focus management
function prefersReducedMotion() {
  return window.matchMedia("(prefers-reduced-motion: reduce)").matches;
}

function scrollToResults() {
  const resultsPanel = document.querySelector(".results-panel");
  if (!resultsPanel) return;
  const behavior = prefersReducedMotion() ? "auto" : "smooth";
  // Scroll and focus the results panel into view
  resultsPanel.scrollIntoView({ behavior, block: "start" });
  resultsPanel.focus();
}

function scrollToDetail() {
  const detailPanel = document.querySelector(".detail-panel");
  if (!detailPanel) return;
  const behavior = prefersReducedMotion() ? "auto" : "smooth";
  // Scroll and focus the detail panel into view
  detailPanel.scrollIntoView({ behavior, block: "start" });
  detailPanel.focus();
}

function scrollToTop() {
  const searchPanel = document.querySelector(".controls-panel");
  if (!searchPanel) {
    window.scrollTo({ top: 0, behavior: prefersReducedMotion() ? "auto" : "smooth" });
    return;
  }
  const behavior = prefersReducedMotion() ? "auto" : "smooth";
  searchPanel.scrollIntoView({ behavior, block: "start" });
  const queryInput = document.getElementById("query-input");
  if (queryInput) queryInput.focus();
}

let currentDownloadId = null;
let progressInterval = null;

function formatBytes(bytes) {
  if (bytes === 0) return "0 B";
  const k = 1024;
  const sizes = ["B", "KB", "MB", "GB"];
  const i = Math.floor(Math.log(bytes) / Math.log(k));
  return parseFloat((bytes / Math.pow(k, i)).toFixed(1)) + " " + sizes[i];
}

function showDownloadProgress() {
  const progressEl = document.getElementById("download-progress");
  const downloadBtn = document.getElementById("download-btn");
  if (progressEl) progressEl.hidden = false;
  if (downloadBtn) downloadBtn.hidden = true;
}

function hideDownloadProgress() {
  const progressEl = document.getElementById("download-progress");
  const downloadBtn = document.getElementById("download-btn");
  if (progressEl) progressEl.hidden = true;
  if (downloadBtn) {
    downloadBtn.hidden = false;
    downloadBtn.textContent = "Download album";
  }
}

function updateProgressUI(status) {
  const progressBar = document.getElementById("progress-bar");
  const progressStatus = document.getElementById("progress-status");
  const progressFile = document.getElementById("progress-file");
  const progressStats = document.getElementById("progress-stats");

  if (!status || !status.progress) return;

  const prog = status.progress;
  const percent = prog.bytes_total > 0 ? Math.round((prog.bytes_done / prog.bytes_total) * 100) : 0;

  if (progressBar) progressBar.style.width = percent + "%";
  if (progressStatus) progressStatus.textContent = status.status === "running" ? "Downloading..." : status.status;
  if (progressFile) progressFile.textContent = prog.current_file || "";
  if (progressStats) {
    const filesText = prog.files_total > 0 ? `${prog.files_done}/${prog.files_total} files` : "";
    const bytesText = `${formatBytes(prog.bytes_done)} / ${formatBytes(prog.bytes_total)}`;
    progressStats.textContent = filesText ? `${filesText} · ${bytesText}` : bytesText;
  }
}

async function pollDownloadStatus(downloadId) {
  try {
    const response = await fetch(`/api/download/status?download_id=${encodeURIComponent(downloadId)}`);
    if (!response.ok) return false;

    const status = await response.json();
    updateProgressUI(status);

    if (status.status === "ok" || status.status === "cancelled" || status.status === "error") {
      currentDownloadId = null;
      hideDownloadProgress();
      const album = state.lastDownloadedAlbum;
      if (album && (status.status === "ok" || (status.status === "error" && status.result && status.result.files > 0))) {
        refreshAlbumState(album.identifier, album.album_path);
      }
      state.lastDownloadedAlbum = null;
      if (status.status === "ok" && status.result) {
        let message = `Download complete!\nFiles: ${status.result.files}\nBytes: ${formatBytes(status.result.bytes)}\nLocation: ${status.result.album_dir}`;
        if (status.normalization && status.normalization.summary) {
          message += `\n\n${status.normalization.summary}`;
        }
        alert(message);
      } else if (status.status === "error") {
        alert(`Download failed: ${status.error || "Unknown error"}`);
      } else if (status.status === "cancelled") {
        alert("Download cancelled");
      }
      return false;
    }
    return true;
  } catch (error) {
    console.error("Failed to poll status:", error);
    return true;
  }
}

async function refreshAlbumState(identifier, albumPath) {
  try {
    const params = new URLSearchParams({ identifier });
    const endpoint = `/api/album?${params.toString()}&album_path=${encodeURIComponent(albumPath)}`;
    const payload = await fetchJson(endpoint);
    const key = `${identifier}:${albumPath}`;

    const card = resultsList.querySelector(`[data-result-key="${CSS.escape(key)}"]`);
    if (card && payload.album) {
      card.innerHTML = renderResultCard(payload.album, "album");
      card.classList.toggle("result-card--downloaded", !!payload.album.downloaded);
      card.classList.toggle("result-card--partial", !!payload.album.download_partial);
    }

    if (state.selectedKey === key && payload.album) {
      await loadDetail(payload.album, "album");
    }
  } catch (error) {
    console.error("Failed to refresh album state:", error);
  }
}

async function cancelDownload() {
  if (!currentDownloadId) return;

  try {
    const response = await fetch("/api/download/cancel", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ download_id: currentDownloadId }),
    });

    if (response.ok) {
      const result = await response.json();
      if (result.cancelled) {
        document.getElementById("progress-status").textContent = "Cancelling...";
      }
    }
  } catch (error) {
    console.error("Failed to cancel:", error);
  }
}

async function startDownload(album) {
  state.lastDownloadedAlbum = album;
  const downloadBtn = document.getElementById("download-btn");
  if (!downloadBtn) return;

  downloadBtn.disabled = true;

  try {
    const response = await fetch("/api/download", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        identifier: album.identifier,
        album_path: album.album_path,
        output_dir: state.downloadPath,
        resume: true,
      }),
    });

    const result = await response.json();

    if (!response.ok) {
      throw new Error(result.error || "Download failed");
    }

    currentDownloadId = result.download_id;
    showDownloadProgress();

    if (progressInterval) clearInterval(progressInterval);
    progressInterval = setInterval(async () => {
      const shouldContinue = await pollDownloadStatus(currentDownloadId);
      if (!shouldContinue && progressInterval) {
        clearInterval(progressInterval);
        progressInterval = null;
        downloadBtn.disabled = false;
        downloadBtn.textContent = "Download album";
      }
    }, 1000);

  } catch (error) {
    alert(`Download failed: ${error.message}`);
    downloadBtn.disabled = false;
    downloadBtn.textContent = "Download album";
  }
}

document.addEventListener("DOMContentLoaded", () => {
  const cancelBtn = document.getElementById("cancel-download-btn");
  if (cancelBtn) {
    cancelBtn.addEventListener("click", cancelDownload);
  }
});

function setupReviewListeners() {
  const refreshBtn = document.getElementById("refresh-reviews-btn");
  if (refreshBtn) {
    refreshBtn.addEventListener("click", loadPendingReviews);
  }
}

async function loadPendingReviews() {
  const reviewSection = document.getElementById("review-section");
  const reviewList = document.getElementById("review-list");
  const reviewMeta = document.getElementById("review-meta");
  if (!reviewSection || !reviewList) return;

  try {
    const data = await fetchJson("/api/enrichment/pending?limit=50");
    if (!data.results || data.results.length === 0) {
      reviewSection.hidden = true;
      return;
    }

    reviewSection.hidden = false;
    reviewMeta.textContent = `${data.total} possible match${data.total !== 1 ? "es" : ""} need your confirmation.`;
    reviewList.innerHTML = "";

    for (const item of data.results) {
      const card = createNode("article", "review-card");
      const displayTitle = item.album_title || item.query_title || item.album_path;

      let candidatesHtml = "";
      if (item.candidates && item.candidates.length > 0) {
        candidatesHtml = '<div class="review-candidates"><h4>Candidates</h4><ol class="candidate-list">';
        for (const c of item.candidates) {
          const artistText = escapeHtml(c.artist || "Unknown");
          const titleText = escapeHtml(c.title || "Unknown");
          const dateText = c.date ? ` (${escapeHtml(c.date)})` : "";
          const countryText = c.country ? ` [${escapeHtml(c.country)}]` : "";
          const scoreText = c.score !== undefined ? ` — ${(c.score * 100).toFixed(0)}%` : "";
          candidatesHtml += `<li class="candidate-item">
            <span class="candidate-info">${artistText} - ${titleText}${dateText}${countryText}${scoreText}</span>
            <button type="button" class="candidate-confirm secondary" data-identifier="${escapeHtml(item.identifier)}" data-album-path="${escapeHtml(item.album_path)}" data-release-id="${escapeHtml(c.release_id || "")}">Confirm</button>
          </li>`;
        }
        candidatesHtml += "</ol></div>";
      }

      card.innerHTML = `
        <div class="review-header">
          <div class="review-info">
            <span class="review-title">${escapeHtml(displayTitle)}</span>
            <span class="review-artist">${escapeHtml(item.query_artist || item.creator || "")}</span>
            <span class="review-score">${(item.confidence_score * 100).toFixed(0)}% confidence</span>
            <span class="review-source">${escapeHtml(item.source)}</span>
          </div>
          <div class="review-actions">
            <button type="button" class="review-reject secondary" data-identifier="${escapeHtml(item.identifier)}" data-album-path="${escapeHtml(item.album_path)}">Reject</button>
          </div>
        </div>
        ${candidatesHtml}
      `;
      reviewList.appendChild(card);
    }

    reviewList.querySelectorAll(".candidate-confirm").forEach((btn) => {
      btn.addEventListener("click", async () => {
        btn.disabled = true;
        btn.textContent = "Confirming...";
        try {
          await postJson("/api/enrichment/review", {
            identifier: btn.dataset.identifier,
            album_path: btn.dataset.albumPath,
            action: "confirm",
            release_id: btn.dataset.releaseId || undefined,
          });
          await loadPendingReviews();
        } catch (error) {
          btn.disabled = false;
          btn.textContent = "Confirm";
          alert("Failed to confirm: " + error);
        }
      });
    });

    reviewList.querySelectorAll(".review-reject").forEach((btn) => {
      btn.addEventListener("click", async () => {
        btn.disabled = true;
        btn.textContent = "Rejecting...";
        try {
          await postJson("/api/enrichment/review", {
            identifier: btn.dataset.identifier,
            album_path: btn.dataset.albumPath,
            action: "reject",
          });
          await loadPendingReviews();
        } catch (error) {
          btn.disabled = false;
          btn.textContent = "Reject";
          alert("Failed to reject: " + error);
        }
      });
    });
  } catch (error) {
    console.error("Failed to load pending reviews:", error);
  }
}
