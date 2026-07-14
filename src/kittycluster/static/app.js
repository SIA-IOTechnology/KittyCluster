const API_BASE = window.__KITTYCLUSTER_API_BASE__ || `${window.location.origin}/api`;

const state = {
    nodes: [],
    topology: null,
    history: [],
    historyPage: 1,
    localNode: null,
    selectedNodeId: null,
    shellLog: [],
    commandHistory: [],
    commandHistoryIndex: -1,
    commandDraft: "",
    topologyView: null,
    topologyPositions: null,
    topologyViewInitialized: false,
};

const UI_VERSION = "30";
const SHELL_STORAGE_KEY = "kittycluster-shell-v1";
const TOPOLOGY_VIEW_KEY = "kittycluster-topology-view-v1";
const SHELL_MAX_LINES = 400;
const HISTORY_PAGE_SIZE = 20;
const TOPOLOGY_MIN_SCALE = 0.25;
const TOPOLOGY_MAX_SCALE = 3;

const $ = (selector) => document.querySelector(selector);
const $$ = (selector) => Array.from(document.querySelectorAll(selector));

function on(selector, event, handler) {
    const el = $(selector);
    if (!el) {
        console.error(`kittyCluster UI v${UI_VERSION}: missing element ${selector}`);
        return false;
    }
    el.addEventListener(event, handler);
    return true;
}

function api(path, options = {}) {
    const headers = { ...(options.headers || {}) };
    if (options.body && !headers["Content-Type"]) {
        headers["Content-Type"] = "application/json";
    }
    return fetch(`${API_BASE}${path}`, { ...options, headers }).then(async (response) => {
        const text = await response.text();
        const payload = text ? JSON.parse(text) : {};
        if (!response.ok) {
            throw new Error(payload.detail || payload.error || response.statusText);
        }
        return payload;
    });
}

function toast(message) {
    const el = $("#toast");
    el.textContent = message;
    el.classList.add("show");
    clearTimeout(el._timer);
    el._timer = setTimeout(() => el.classList.remove("show"), 2600);
}

function statusClass(status) {
    const normalized = String(status || "unknown").toLowerCase();
    if (normalized === "online" || normalized === "ok" || normalized === "healthy") return "online";
    if (normalized === "offline" || normalized === "failed") return "offline";
    return "unknown";
}

function formatDate(value) {
    if (!value) return "-";
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return value;
    return date.toLocaleString();
}

function escapeText(value) {
    return String(value ?? "")
        .replaceAll("&", "&amp;")
        .replaceAll("<", "&lt;")
        .replaceAll(">", "&gt;")
        .replaceAll('"', "&quot;");
}

function truncateText(value, max = 28) {
    const text = String(value ?? "");
    if (text.length <= max) return text;
    return `${text.slice(0, max - 1)}…`;
}

function inferTransport(node) {
    if (node?.transport) return node.transport;
    const url = String(node?.base_url || "").toLowerCase();
    return url.endsWith("/rpc2") ? "rpc" : "api";
}

function openNodeDrawer(node = null) {
    fillNodeForm(node);
    const drawer = $("#node-drawer");
    drawer.classList.add("open");
    drawer.setAttribute("aria-hidden", "false");
}

function closeNodeDrawer() {
    const drawer = $("#node-drawer");
    drawer.classList.remove("open");
    drawer.setAttribute("aria-hidden", "true");
}

function defaultTopologyView() {
    return { scale: 1, panX: 0, panY: 0 };
}

function getTopologyView() {
    if (!state.topologyView) {
        state.topologyView = loadTopologyView();
    }
    return state.topologyView;
}

function loadTopologyView() {
    try {
        const raw = sessionStorage.getItem(TOPOLOGY_VIEW_KEY);
        if (raw) {
            const parsed = JSON.parse(raw);
            return {
                ...defaultTopologyView(),
                scale: clampTopologyScale(Number(parsed.scale) || 1),
                panX: Number(parsed.panX) || 0,
                panY: Number(parsed.panY) || 0,
            };
        }
    } catch (error) {
        console.warn("Could not restore topology view", error);
    }
    return defaultTopologyView();
}

function persistTopologyView() {
    try {
        sessionStorage.setItem(TOPOLOGY_VIEW_KEY, JSON.stringify(getTopologyView()));
    } catch (error) {
        console.warn("Could not persist topology view", error);
    }
}

function clampTopologyScale(scale) {
    return Math.min(TOPOLOGY_MAX_SCALE, Math.max(TOPOLOGY_MIN_SCALE, scale));
}

function applyTopologyTransform() {
    const stage = $("#topology-stage");
    if (!stage) return;
    const view = getTopologyView();
    stage.style.transform = `translate(${view.panX}px, ${view.panY}px) scale(${view.scale})`;
    const label = $("#topology-zoom-level");
    if (label) {
        label.textContent = `${Math.round(view.scale * 100)}%`;
    }
    persistTopologyView();
}

function zoomTopologyAt(clientX, clientY, factor) {
    const viewport = $("#topology-viewport");
    if (!viewport) return;
    const rect = viewport.getBoundingClientRect();
    const view = getTopologyView();
    const mx = clientX - rect.left;
    const my = clientY - rect.top;
    const oldScale = view.scale;
    const newScale = clampTopologyScale(oldScale * factor);
    if (newScale === oldScale) return;
    const ratio = newScale / oldScale;
    view.panX = mx - ratio * (mx - view.panX);
    view.panY = my - ratio * (my - view.panY);
    view.scale = newScale;
    applyTopologyTransform();
}

function zoomTopologyBy(factor) {
    const viewport = $("#topology-viewport");
    if (!viewport) return;
    const rect = viewport.getBoundingClientRect();
    zoomTopologyAt(rect.left + rect.width / 2, rect.top + rect.height / 2, factor);
}

function fitTopologyView(positions = state.topologyPositions) {
    const viewport = $("#topology-viewport");
    if (!viewport || !positions || !positions.size) {
        state.topologyView = defaultTopologyView();
        applyTopologyTransform();
        return;
    }

    const vpW = viewport.clientWidth;
    const vpH = viewport.clientHeight;
    if (!vpW || !vpH) return;

    const nodeW = 200;
    const nodeH = 96;
    let minX = Infinity;
    let minY = Infinity;
    let maxX = -Infinity;
    let maxY = -Infinity;

    for (const point of positions.values()) {
        const x = (point.x / 100) * vpW;
        const y = (point.y / 100) * vpH;
        minX = Math.min(minX, x - nodeW / 2);
        maxX = Math.max(maxX, x + nodeW / 2);
        minY = Math.min(minY, y - nodeH / 2);
        maxY = Math.max(maxY, y + nodeH / 2);
    }

    const pad = 48;
    const contentW = Math.max(maxX - minX + pad * 2, 1);
    const contentH = Math.max(maxY - minY + pad * 2, 1);
    const scale = clampTopologyScale(Math.min(vpW / contentW, vpH / contentH, 1));
    const cx = (minX + maxX) / 2;
    const cy = (minY + maxY) / 2;

    state.topologyView = {
        scale,
        panX: vpW / 2 - cx * scale,
        panY: vpH / 2 - cy * scale,
    };
    applyTopologyTransform();
}

function resetTopologyView() {
    fitTopologyView(state.topologyPositions);
}

function canPanTopologyTarget(target) {
    if (!target) return false;
    if (target.closest(".topology-node")) return false;
    if (target.closest(".topology-map-controls")) return false;
    return true;
}

function bindTopologyViewport() {
    const viewport = $("#topology-viewport");
    if (!viewport || viewport.dataset.bound === "1") return;
    viewport.dataset.bound = "1";

    let panning = false;
    let panStartX = 0;
    let panStartY = 0;
    let panOriginX = 0;
    let panOriginY = 0;

    viewport.addEventListener("wheel", (event) => {
        event.preventDefault();
        const factor = event.deltaY < 0 ? 1.12 : 1 / 1.12;
        zoomTopologyAt(event.clientX, event.clientY, factor);
    }, { passive: false });

    viewport.addEventListener("pointerdown", (event) => {
        if (event.button !== 0 || !canPanTopologyTarget(event.target)) return;
        panning = true;
        panStartX = event.clientX;
        panStartY = event.clientY;
        const view = getTopologyView();
        panOriginX = view.panX;
        panOriginY = view.panY;
        viewport.setPointerCapture(event.pointerId);
        viewport.classList.add("panning");
    });

    viewport.addEventListener("pointermove", (event) => {
        if (!panning) return;
        const view = getTopologyView();
        view.panX = panOriginX + (event.clientX - panStartX);
        view.panY = panOriginY + (event.clientY - panStartY);
        applyTopologyTransform();
    });

    const endPan = (event) => {
        if (!panning) return;
        panning = false;
        viewport.classList.remove("panning");
        try {
            viewport.releasePointerCapture(event.pointerId);
        } catch (error) {
            // Pointer may already be released.
        }
    };

    viewport.addEventListener("pointerup", endPan);
    viewport.addEventListener("pointercancel", endPan);

    viewport.addEventListener("dblclick", (event) => {
        if (!canPanTopologyTarget(event.target)) return;
        resetTopologyView();
    });

    on("#topology-zoom-in", "click", (event) => {
        event.stopPropagation();
        zoomTopologyBy(1.2);
    });
    on("#topology-zoom-out", "click", (event) => {
        event.stopPropagation();
        zoomTopologyBy(1 / 1.2);
    });
    on("#topology-zoom-reset", "click", (event) => {
        event.stopPropagation();
        resetTopologyView();
    });

    applyTopologyTransform();
}

async function loadConfig() {
    const config = await api("/config");
    state.localNode = config.node;
}

async function loadNodes() {
    const payload = await api("/nodes");
    state.nodes = payload.nodes || [];
    renderNodes();
    renderCommandTargets();
    renderMetrics();
}

async function loadTopology() {
    state.topology = await api("/topology");
    renderTopology();
}

async function loadHistory() {
    const payload = await api("/history?limit=200");
    state.history = payload.history || [];
    state.historyPage = 1;
    renderHistory();
    renderMetrics();
}

function renderMetrics() {
    const online = state.nodes.filter((node) => statusClass(node.status) === "online").length;
    $("#metric-online").textContent = online;
    $("#metric-total").textContent = state.nodes.length;
    $("#metric-commands").textContent = state.history.length;
}

function renderNodes() {
    const table = $("#nodes-table");
    if (!state.nodes.length) {
        table.innerHTML = `<tr><td colspan="7" class="empty-state">No nodes yet. Click <strong>Add node</strong> to register a slave.</td></tr>`;
        return;
    }
    table.innerHTML = state.nodes.map((node) => {
        const cls = statusClass(node.status);
        const transport = inferTransport(node);
        const tags = (node.tags || []).map((tag) => `<span class="tag">${escapeText(tag)}</span>`).join(" ");
        const relayHint = node.relay_via
            ? `<div class="history-meta">via ${escapeText(relayNodeName(node.relay_via))}</div>`
            : (String(node.role || "").toLowerCase() === "relay" && node.downstream_url
                ? `<div class="history-meta">→ ${escapeText(node.downstream_url)}</div>`
                : "");
        return `
            <tr data-node-row="${node.id}">
                <td>
                    <strong>${escapeText(node.name)}</strong>
                    <div class="history-meta">${tags || (node.has_token ? "token configured" : "no token")}</div>
                    ${relayHint}
                </td>
                <td><span class="status-pill status-${cls}">${escapeText(node.status || "unknown")}</span></td>
                <td>${escapeText(node.role || "slave")}</td>
                <td><span class="transport-pill">${escapeText(transport)}</span></td>
                <td class="mono-cell">${escapeText(node.base_url)}</td>
                <td>${formatDate(node.last_seen)}</td>
                <td>
                    <div class="node-actions">
                        <button class="icon-button" title="Ping" data-action="ping" data-node="${node.id}">
                            <span class="material-symbols-outlined">network_ping</span>
                        </button>
                        <button class="icon-button" title="Command" data-action="command" data-node="${node.id}">
                            <span class="material-symbols-outlined">terminal</span>
                        </button>
                        <button class="icon-button" title="Edit" data-action="edit" data-node="${node.id}">
                            <span class="material-symbols-outlined">edit</span>
                        </button>
                        <button class="icon-button danger" title="Delete" data-action="delete" data-node="${node.id}">
                            <span class="material-symbols-outlined">delete</span>
                        </button>
                    </div>
                </td>
            </tr>
        `;
    }).join("");
}

function renderCommandTargets() {
    const select = $("#command-target");
    if (!select) return;
    const previous = select.value || "all";
    const targets = state.nodes.filter((node) => node.enabled !== false);
    const nodeOptions = targets.map((node) => {
        const role = String(node.role || "").toLowerCase();
        const suffix = role === "relay"
            ? (node.downstream_url ? ` → ${truncateText(node.downstream_url, 24)}` : " → slave")
            : (node.relay_via ? ` · via ${relayNodeName(node.relay_via)}` : "");
        return `<option value="${node.id}">${escapeText(node.name)}${escapeText(suffix)}</option>`;
    }).join("");
    select.innerHTML = `<option value="all">All enabled nodes</option>${nodeOptions}`;
    const stillExists = previous === "all" || targets.some((node) => node.id === previous);
    select.value = stillExists ? previous : "all";
    updateShellPrompt();
}

function layoutTopology(nodes, edges = []) {
    const local = nodes.find((node) => node.kind === "local") || nodes[0];
    const remotes = nodes.filter((node) => node.id !== local?.id);
    const positions = new Map();

    if (local) {
        positions.set(local.id, { x: 50, y: 52 });
    }

    const relayParent = new Map();
    const chainedSlaveIds = new Set();
    for (const edge of edges) {
        if (edge.kind === "relay") {
            chainedSlaveIds.add(edge.target);
            relayParent.set(edge.target, edge.source);
        }
    }

    const innerNodes = remotes.filter((node) => !chainedSlaveIds.has(node.id));
    innerNodes.forEach((node, index) => {
        const angle = (Math.PI * 2 * index) / Math.max(innerNodes.length, 1) - Math.PI / 2;
        const radiusX = innerNodes.length === 1 ? 0 : 34;
        const radiusY = innerNodes.length === 1 ? 28 : 30;
        positions.set(node.id, {
            x: 50 + Math.cos(angle) * radiusX,
            y: 52 + Math.sin(angle) * radiusY,
        });
    });

    remotes.filter((node) => chainedSlaveIds.has(node.id)).forEach((node) => {
        const relayId = relayParent.get(node.id);
        const relayPos = relayId ? positions.get(relayId) : null;
        if (!relayPos) {
            positions.set(node.id, { x: 72, y: 52 });
            return;
        }
        const dx = relayPos.x - 50;
        const dy = relayPos.y - 52;
        const scale = 1.55;
        positions.set(node.id, {
            x: 50 + dx * scale,
            y: 52 + dy * scale,
        });
    });

    return { local, remotes, positions, relayParent, chainedSlaveIds };
}

function renderTopology() {
    const topology = state.topology || { nodes: [], edges: [] };
    const nodes = topology.nodes || [];
    const edges = topology.edges || [];
    const { local, positions, relayParent, chainedSlaveIds } = layoutTopology(nodes, edges);
    state.topologyPositions = positions;

    if (!state.selectedNodeId && local) {
        state.selectedNodeId = local.id;
    }

    const svg = $("#topology-svg");
    const links = (topology.edges || []).map((edge) => {
        const source = positions.get(edge.source);
        const target = positions.get(edge.target);
        if (!source || !target) return "";
        const online = statusClass(edge.status) === "online";
        const relayHop = edge.kind === "relay" ? " relay-hop" : "";
        return `<line x1="${source.x * 10}" y1="${source.y * 6}" x2="${target.x * 10}" y2="${target.y * 6}" class="topology-link${relayHop} ${online ? "online" : "offline"}" />`;
    }).join("");
    svg.innerHTML = links;

    $("#topology-nodes").innerHTML = nodes.map((node) => {
        const point = positions.get(node.id);
        if (!point) return "";
        const selected = state.selectedNodeId === node.id ? "selected" : "";
        const role = String(node.role || "").toLowerCase();
        const cls = `${statusClass(node.status)} ${node.kind === "local" ? "local" : "remote"} ${role === "relay" ? "relay" : ""} ${node.kind === "downstream" ? "downstream" : ""} ${selected}`;
        const transport = inferTransport(node);
        let meta = node.kind === "local"
            ? (node.role || "master")
            : (node.kind === "downstream"
                ? `slave · ${transport}`
                : `${node.role || "node"} · ${transport}`);
        if (chainedSlaveIds.has(node.id)) {
            const relayName = relayNodeName(relayParent.get(node.id));
            meta = `${meta} · via ${relayName}`;
        }
        const icon = node.kind === "local"
            ? "dns"
            : (role === "relay" ? "hub" : (node.kind === "downstream" ? "router" : "computer"));
        return `
            <button class="topology-node ${cls}" style="left:${point.x}%;top:${point.y}%;" data-node="${node.id}" title="${escapeText(node.name)}">
                <span class="topology-node-icon material-symbols-outlined">${icon}</span>
                <span class="topology-node-name">${escapeText(node.name)}</span>
                <span class="topology-node-meta">${escapeText(meta)}</span>
            </button>
        `;
    }).join("");

    renderTopologyCards(nodes);
    renderSelectedNode();

    if (!state.topologyViewInitialized) {
        const saved = sessionStorage.getItem(TOPOLOGY_VIEW_KEY);
        if (saved) {
            applyTopologyTransform();
        } else {
            fitTopologyView(positions);
        }
        state.topologyViewInitialized = true;
    } else {
        applyTopologyTransform();
    }
}

function renderTopologyCards(nodes) {
    const list = $("#topology-node-cards");
    if (!nodes.length) {
        list.innerHTML = `<div class="empty-state">No nodes in topology</div>`;
        return;
    }
    list.innerHTML = nodes.map((node) => {
        const cls = statusClass(node.status);
        const selected = state.selectedNodeId === node.id ? " selected" : "";
        const meta = node.kind === "local"
            ? (node.role || "master")
            : `${node.role || "node"} · ${inferTransport(node)}`;
        return `
            <button class="node-card${selected}" data-node="${node.id}">
                <div class="node-card-top">
                    <strong>${escapeText(node.name)}</strong>
                    <span class="status-pill status-${cls}">${escapeText(node.status || "unknown")}</span>
                </div>
                <div class="node-card-meta">${escapeText(meta)}</div>
            </button>
        `;
    }).join("");
}

function renderSelectedNode() {
    const nodes = (state.topology && state.topology.nodes) || [];
    const node = nodes.find((item) => item.id === state.selectedNodeId);
    const title = $("#selected-node-title");
    const status = $("#selected-node-status");
    const detail = $("#selected-node-detail");
    const actions = $("#selected-node-actions");

    if (!node) {
        title.textContent = "None";
        status.className = "status-pill status-unknown";
        status.textContent = "unknown";
        detail.innerHTML = `<div class="empty-state">Select a node to inspect it.</div>`;
        actions.innerHTML = "";
        return;
    }

    title.textContent = truncateText(node.name, 42);
    const cls = statusClass(node.status);
    status.className = `status-pill status-${cls}`;
    status.textContent = node.status || "unknown";

    detail.innerHTML = [
        ["Role", node.role || "-"],
        ["Protocol", inferTransport(node)],
        ["Endpoint", node.base_url || "local"],
        ...(node.relay_via ? [["Relay via", relayNodeName(node.relay_via)]] : []),
        ["Version", node.version || "-"],
        ["Workspace", node.workspace || "-"],
        ["Last seen", formatDate(node.last_seen)],
        ["Tags", (node.tags || []).join(", ") || "-"],
        ["Note", node.note || "-"],
    ].map(([label, value]) => `
        <div class="detail-row">
            <small>${label}</small>
            <span class="detail-value">${escapeText(truncateText(value, 80))}</span>
        </div>
    `).join("");

    if (node.kind === "local") {
        actions.innerHTML = `
            <button class="btn secondary" data-action="goto-commands">
                <span class="material-symbols-outlined">terminal</span>
                Open commands
            </button>
        `;
        return;
    }

    const relayActions = String(node.role || "").toLowerCase() === "relay"
        ? `<a class="btn secondary" href="/api/relay/agent" download="kittycluster_relay.py">
                <span class="material-symbols-outlined">download</span>
                Relay agent
           </a>`
        : "";

    actions.innerHTML = `
        ${relayActions}
        <button class="btn secondary" data-action="ping-selected" data-node="${node.id}">
            <span class="material-symbols-outlined">network_ping</span>
            Ping
        </button>
        <button class="btn secondary" data-action="command-selected" data-node="${node.id}">
            <span class="material-symbols-outlined">terminal</span>
            Command
        </button>
        <button class="btn secondary" data-action="edit-selected" data-node="${node.id}">
            <span class="material-symbols-outlined">edit</span>
            Edit
        </button>
    `;
}

function formatHistoryTime(value) {
    if (!value) return "-";
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return value;
    return date.toLocaleString(undefined, {
        month: "2-digit",
        day: "2-digit",
        hour: "2-digit",
        minute: "2-digit",
    });
}

function historyTargetLabel(target) {
    const value = String(target || "all");
    if (value === "all") return "all";
    const node = state.nodes.find((item) => item.id === value);
    if (node?.name) return node.name;
    return truncateText(value, 18);
}

function historyPageCount() {
    return Math.max(1, Math.ceil(state.history.length / HISTORY_PAGE_SIZE));
}

function clampHistoryPage() {
    const pages = historyPageCount();
    if (state.historyPage > pages) state.historyPage = pages;
    if (state.historyPage < 1) state.historyPage = 1;
}

function renderHistoryPagination() {
    const bar = $("#history-pagination");
    if (!bar) return;

    const total = state.history.length;
    if (!total) {
        bar.innerHTML = "";
        bar.hidden = true;
        return;
    }

    bar.hidden = false;
    const pages = historyPageCount();
    const start = (state.historyPage - 1) * HISTORY_PAGE_SIZE + 1;
    const end = Math.min(state.historyPage * HISTORY_PAGE_SIZE, total);

    bar.innerHTML = `
        <span class="history-page-info">${start}–${end} of ${total}</span>
        <div class="history-page-actions">
            <button type="button" class="btn secondary compact" data-page-action="prev" ${state.historyPage <= 1 ? "disabled" : ""}>
                Previous
            </button>
            <span class="history-page-num">Page ${state.historyPage} / ${pages}</span>
            <button type="button" class="btn secondary compact" data-page-action="next" ${state.historyPage >= pages ? "disabled" : ""}>
                Next
            </button>
        </div>
    `;
}

function renderHistory() {
    const list = $("#history-list");
    if (!list) return;

    clampHistoryPage();

    if (!state.history.length) {
        list.innerHTML = `<tr><td colspan="4" class="history-empty">No command history yet.</td></tr>`;
        renderHistoryPagination();
        return;
    }

    const offset = (state.historyPage - 1) * HISTORY_PAGE_SIZE;
    const pageItems = state.history.slice(offset, offset + HISTORY_PAGE_SIZE);

    list.innerHTML = pageItems.map((item) => {
        const ok = !item.failed && item.ok === item.total;
        const targetRaw = item.target || "all";
        const targetLabel = historyTargetLabel(targetRaw);
        return `
            <tr class="history-row">
                <td class="history-time">${escapeText(formatHistoryTime(item.started_at))}</td>
                <td class="history-command" title="${escapeText(item.command)}">${escapeText(item.command)}</td>
                <td class="history-target" title="${escapeText(targetRaw)}">${escapeText(targetLabel)}</td>
                <td class="history-result">
                    <span class="status-pill status-pill-compact ${ok ? "status-online" : "status-offline"}">${item.ok}/${item.total}</span>
                </td>
            </tr>
        `;
    }).join("");

    renderHistoryPagination();
}

function relayNodeName(nodeId) {
    if (!nodeId) return "-";
    const node = state.nodes.find((item) => item.id === nodeId);
    return node?.name || truncateText(nodeId, 18);
}

function relayListenPort() {
    const raw = Number($("#relay-listen-port")?.value || 6000);
    if (!Number.isFinite(raw) || raw < 1 || raw > 65535) return 6000;
    return Math.trunc(raw);
}

function relayUsesSslLab() {
    return Boolean($("#relay-ssl-lab")?.checked);
}

function relayEndpointUrl() {
    const scheme = relayUsesSslLab() ? "https" : "http";
    return `${scheme}://127.0.0.1:${relayListenPort()}`;
}

function relayStartCommand() {
    const relayToken = $("#node-token")?.value?.trim();
    const slaveHost = $("#relay-slave-host")?.value?.trim() || "127.0.0.1";
    const slavePort = $("#relay-slave-port")?.value?.trim() || "5000";
    const slaveToken = $("#relay-slave-token")?.value?.trim() || "SLAVE_API_KEY";
    const listenPort = String(relayListenPort());
    const sslLab = relayUsesSslLab();
    if (!relayToken) {
        return "# Set Token above first (must match --api-key below)\npython3 kittycluster_relay.py --lhost 0.0.0.0 --lport 6000 --api-key \"YOUR_RELAY_KEY\" ...";
    }
    const parts = [
        "python3 kittycluster_relay.py",
        `--lhost 0.0.0.0 --lport ${listenPort}`,
        `--api-key "${relayToken}"`,
    ];
    if (sslLab) {
        parts.push("--slave-scheme https", `--slave-host ${slaveHost}`, `--slave-port ${slavePort}`);
        parts.push(`--slave-api-key "${slaveToken}"`, "--slave-tls-no-verify", "--ssl", "--ssl-generate");
    } else {
        parts.push(`--slave-host ${slaveHost}`, `--slave-port ${slavePort}`, `--slave-api-key "${slaveToken}"`);
    }
    return parts.join(" ");
}

function relaySlaveStartCommand() {
    const slavePort = $("#relay-slave-port")?.value?.trim() || "5000";
    const slaveToken = $("#relay-slave-token")?.value?.trim() || "SLAVE_API_KEY";
    const sslLab = relayUsesSslLab();
    const parts = [
        "python3 kittyconsole.py --api",
        `--api-host 0.0.0.0 --api-port ${slavePort}`,
        `--api-key "${slaveToken}"`,
    ];
    if (sslLab) {
        parts.push("--ssl", "--ssl-generate");
    }
    return parts.join(" ");
}

function syncRelayEndpointUrl(force = false) {
    const endpoint = relayEndpointUrl();
    const endpointEl = $("#relay-endpoint-url");
    if (endpointEl) endpointEl.textContent = endpoint;

    const sslLab = relayUsesSslLab();
    const tlsInput = $("#node-tls-no-verify");
    if (tlsInput) tlsInput.checked = sslLab;

    const urlInput = $("#node-url");
    if (urlInput) {
        const current = urlInput.value.trim();
        const autoPattern = /^https?:\/\/127\.0\.0\.1:\d+$/;
        if (force || !current || autoPattern.test(current)) {
            urlInput.value = endpoint;
        }
    }
}

function updateRelaySetup() {
    const panel = $("#relay-setup");
    const tlsField = $("#node-tls-field");
    const role = ($("#node-role")?.value || "slave").toLowerCase();
    if (!panel) return;
    const isRelay = role === "relay";
    panel.hidden = !isRelay;
    if (tlsField) tlsField.classList.toggle("hidden", isRelay);

    const tokenInput = $("#node-token");
    if (tokenInput) {
        tokenInput.placeholder = isRelay ? "same as --api-key on relay script" : "same as --api-key on slave";
    }

    if (!isRelay) return;

    syncRelayEndpointUrl(false);
    const cmd = $("#relay-start-cmd");
    if (cmd) cmd.textContent = relayStartCommand();
    const slaveCmd = $("#relay-slave-cmd");
    if (slaveCmd) slaveCmd.textContent = relaySlaveStartCommand();
    const sslHint = $("#relay-ssl-hint");
    if (sslHint) {
        sslHint.textContent = relayUsesSslLab()
            ? "HTTPS on relay and slave (--ssl --ssl-generate). KittyCluster accepts the relay cert automatically."
            : "Plain HTTP. Enable only if both relay and slave use trusted certificates or you configure TLS manually.";
    }
}

function fillNodeForm(node = null) {
    $("#node-id").value = node?.id || "";
    $("#node-name").value = node?.name || "";
    $("#node-url").value = node?.base_url || "";
    $("#node-token").value = "";
    $("#node-role").value = node?.role || "slave";
    $("#relay-slave-host").value = "127.0.0.1";
    $("#relay-slave-port").value = "5000";
    $("#relay-slave-token").value = "";
    $("#relay-listen-port").value = "6000";
    $("#relay-ssl-lab").checked = false;

    if (node) {
        const isRelay = String(node.role || "").toLowerCase() === "relay";
        const usesHttps = String(node.base_url || "").toLowerCase().startsWith("https://");
        const portMatch = String(node.base_url || "").match(/:(\d+)\/?$/);
        if (isRelay && portMatch) {
            $("#relay-listen-port").value = portMatch[1];
        }
        if (isRelay) {
            $("#relay-ssl-lab").checked = Boolean(node.tls_no_verify) || usesHttps;
        }
        if (node.downstream_url) {
            try {
                const downstream = new URL(node.downstream_url);
                $("#relay-slave-host").value = downstream.hostname || "127.0.0.1";
                $("#relay-slave-port").value = downstream.port || (downstream.protocol === "https:" ? "443" : "5000");
            } catch (error) {
                // Keep defaults when downstream_url is not a valid URL.
            }
        }
    }

    $("#node-tls-no-verify").checked = node ? Boolean(node.tls_no_verify) : false;
    $("#node-tags").value = (node?.tags || []).join(", ");
    $("#node-note").value = node?.note || "";
    $("#node-form-title").textContent = node ? "Edit node" : "Add node";
    updateRelaySetup();
    if (!node && String($("#node-role").value).toLowerCase() === "relay") {
        syncRelayEndpointUrl(true);
    }
}

function collectNodeForm() {
    const role = $("#node-role").value;
    const isRelay = String(role || "").toLowerCase() === "relay";
    const payload = {
        name: $("#node-name").value.trim(),
        base_url: $("#node-url").value.trim(),
        role,
        enabled: true,
        tls_no_verify: isRelay ? relayUsesSslLab() : $("#node-tls-no-verify").checked,
        tags: $("#node-tags").value.split(",").map((tag) => tag.trim()).filter(Boolean),
        note: $("#node-note").value.trim(),
    };
    if ($("#node-token").value) payload.token = $("#node-token").value;
    return payload;
}

function showView(view) {
    $$(".view-section").forEach((section) => section.classList.toggle("active", section.id === `${view}-view`));
    $$(".nav-item[data-view]").forEach((item) => item.classList.toggle("active", item.dataset.view === view));
    if (view === "map") loadTopology().catch((error) => toast(error.message));
    if (view === "history") loadHistory().catch((error) => toast(error.message));
    if (view === "commands") {
        updateShellPrompt();
        scrollShellToBottom();
        $("#command-input")?.focus();
    }
}

function targetLabel(targetId) {
    if (!targetId || targetId === "all") return "all";
    const node = state.nodes.find((item) => item.id === targetId);
    return node?.name || targetId;
}

function updateShellPrompt() {
    const prompt = $("#shell-prompt");
    if (!prompt) return;
    const target = $("#command-target")?.value || "all";
    prompt.textContent = `kittycluster [${targetLabel(target)}] ›`;
}

function scrollShellToBottom() {
    const output = $("#shell-output");
    if (!output) return;
    output.scrollTop = output.scrollHeight;
}

function persistShellLog() {
    try {
        sessionStorage.setItem(SHELL_STORAGE_KEY, JSON.stringify(state.shellLog.slice(-SHELL_MAX_LINES)));
    } catch (error) {
        console.warn("Could not persist shell log", error);
    }
}

function loadShellLog() {
    try {
        const raw = sessionStorage.getItem(SHELL_STORAGE_KEY);
        state.shellLog = raw ? JSON.parse(raw) : [];
        if (!Array.isArray(state.shellLog)) state.shellLog = [];
    } catch (error) {
        state.shellLog = [];
    }
    if (!state.shellLog.length) {
        state.shellLog.push({
            type: "banner",
            text: "kittyCluster remote shell — commands are dispatched to the selected target. Output is kept until you clear it.",
        });
    }
    renderShellLog();
}

function appendShellEntry(entry) {
    state.shellLog.push(entry);
    if (state.shellLog.length > SHELL_MAX_LINES) {
        state.shellLog = state.shellLog.slice(-SHELL_MAX_LINES);
    }
    persistShellLog();
    const output = $("#shell-output");
    if (!output) return;
    output.appendChild(buildShellLine(entry));
    scrollShellToBottom();
}

function buildShellLine(entry) {
    const line = document.createElement("div");
    line.className = `shell-line shell-${entry.type || "output"}`;
    if (entry.type === "command") {
        const prompt = document.createElement("span");
        prompt.className = "shell-prompt-inline";
        prompt.textContent = entry.prompt || "";
        const command = document.createElement("span");
        command.className = "shell-command-text";
        command.textContent = entry.text || "";
        line.append(prompt, command);
        return line;
    }
    if (entry.type === "node") {
        const badge = document.createElement("span");
        const tone = entry.skipped ? "warn" : (entry.ok ? "ok" : "fail");
        badge.className = `shell-node-badge ${tone}`;
        badge.textContent = entry.label || "";
        line.appendChild(badge);
        return line;
    }
    line.textContent = entry.text || "";
    return line;
}

function renderShellLog() {
    const output = $("#shell-output");
    if (!output) return;
    output.innerHTML = "";
    state.shellLog.forEach((entry) => output.appendChild(buildShellLine(entry)));
    scrollShellToBottom();
}

function clearShellOutput() {
    state.shellLog = [{
        type: "meta",
        text: "— output cleared —",
    }];
    persistShellLog();
    renderShellLog();
}

function formatResultBody(item) {
    const response = item.response || {};
    return response.stdout || response.stderr || response.error || item.error || response.status || "";
}

function appendCommandResult(record, command) {
    const target = record?.target || $("#command-target")?.value || "all";
    const time = new Date().toLocaleTimeString();
    appendShellEntry({
        type: "meta",
        text: `[${time}] ${record?.ok ?? 0}/${record?.total ?? 0} node(s) ok${record?.skipped ? ` · ${record.skipped} skipped` : ""} · target ${targetLabel(target)}`,
    });

    (record?.results || []).forEach((item) => {
        const node = item.node || {};
        const body = formatResultBody(item);
        const skipped = Boolean(item.skipped || item.response?.status === "skipped");
        appendShellEntry({
            type: "node",
            ok: Boolean(item.ok),
            skipped,
            label: skipped
                ? `${node.name || node.id || "node"} :: skipped`
                : `${node.name || node.id || "node"} :: ${item.ok ? "ok" : "failed"}`,
        });
        if (body) {
            appendShellEntry({ type: item.ok ? "output" : "error", text: String(body) });
        } else if (!item.ok) {
            appendShellEntry({ type: "error", text: JSON.stringify(item.response || item, null, 2) });
        }
    });
}

function pushCommandHistory(command) {
    if (!command) return;
    const last = state.commandHistory[state.commandHistory.length - 1];
    if (last !== command) {
        state.commandHistory.push(command);
        if (state.commandHistory.length > 100) {
            state.commandHistory = state.commandHistory.slice(-100);
        }
    }
    state.commandHistoryIndex = state.commandHistory.length;
    state.commandDraft = "";
}

function navigateCommandHistory(direction) {
    const input = $("#command-input");
    if (!input || !state.commandHistory.length) return;
    if (direction < 0) {
        if (state.commandHistoryIndex === state.commandHistory.length) {
            state.commandDraft = input.value;
        }
        if (state.commandHistoryIndex > 0) {
            state.commandHistoryIndex -= 1;
            input.value = state.commandHistory[state.commandHistoryIndex];
        }
    } else if (direction > 0) {
        if (state.commandHistoryIndex < state.commandHistory.length - 1) {
            state.commandHistoryIndex += 1;
            input.value = state.commandHistory[state.commandHistoryIndex];
        } else {
            state.commandHistoryIndex = state.commandHistory.length;
            input.value = state.commandDraft;
        }
    }
    classifyCurrentCommand();
}

async function runShellCommand(command) {
    const trimmed = String(command || "").trim();
    if (!trimmed) return;

    const lower = trimmed.toLowerCase();
    if (lower === "clear" || lower === "cls") {
        clearShellOutput();
        return;
    }

    const target = $("#command-target")?.value || "all";
    appendShellEntry({
        type: "command",
        prompt: `kittycluster [${targetLabel(target)}] › `,
        text: trimmed,
    });
    pushCommandHistory(trimmed);

    try {
        const record = await api("/commands", {
            method: "POST",
            body: JSON.stringify({
                command: trimmed,
                target,
                timeout_seconds: Number($("#command-timeout")?.value || 30),
            }),
        });
        appendCommandResult(record, trimmed);
        await loadNodes();
        await loadHistory();
    } catch (error) {
        appendShellEntry({ type: "error", text: error.message || String(error) });
        toast(error.message);
    }

    const input = $("#command-input");
    if (input) {
        input.value = "";
        input.focus();
    }
    classifyCurrentCommand();
}

async function classifyCurrentCommand() {
    const command = $("#command-input").value.trim();
    const box = $("#classification");
    if (!command) {
        box.innerHTML = "";
        return;
    }
    try {
        const result = await api("/commands/classify", {
            method: "POST",
            body: JSON.stringify({ command }),
        });
        box.innerHTML = `<span class="classification-pill ${result.safety}">${escapeText(result.safety)}</span> <span class="history-meta">${escapeText(result.reason)}</span>`;
    } catch (error) {
        box.innerHTML = `<span class="classification-pill blocked">error</span> <span class="history-meta">${escapeText(error.message)}</span>`;
    }
}

async function pingNode(nodeId, label) {
    toast(`Pinging ${label}...`);
    await api(`/nodes/${nodeId}/ping`, { method: "POST", body: "{}" });
    await loadNodes();
    await loadTopology();
    toast("Node updated");
}

function focusCommandTarget(nodeId) {
    showView("commands");
    const select = $("#command-target");
    if (select) select.value = nodeId;
    updateShellPrompt();
    $("#command-input")?.focus();
}

function bindEvents() {
    $$(".nav-item[data-view]").forEach((item) => item.addEventListener("click", () => showView(item.dataset.view)));

    on("#open-node-form", "click", () => openNodeDrawer());
    on("#close-node-form", "click", closeNodeDrawer);
    on("#reset-node-form", "click", () => fillNodeForm());
    on("#node-role", "change", () => {
        if (String($("#node-role")?.value || "").toLowerCase() === "relay") {
            syncRelayEndpointUrl(true);
        }
        updateRelaySetup();
    });
    on("#node-token", "input", updateRelaySetup);
    on("#node-tls-no-verify", "change", updateRelaySetup);
    on("#relay-ssl-lab", "change", () => {
        syncRelayEndpointUrl(true);
        updateRelaySetup();
    });
    on("#relay-listen-port", "input", () => {
        syncRelayEndpointUrl(true);
        updateRelaySetup();
    });
    on("#relay-slave-host", "input", updateRelaySetup);
    on("#relay-slave-port", "input", updateRelaySetup);
    on("#relay-slave-token", "input", updateRelaySetup);
    $$("[data-close-drawer]").forEach((el) => el.addEventListener("click", closeNodeDrawer));

    on("#refresh-all", "click", async () => {
        toast("Pinging all nodes...");
        await api("/nodes/ping-all", { method: "POST", body: "{}" });
        await loadNodes();
        await loadTopology();
        toast("Ping complete");
    });
    on("#reload-topology", "click", async () => {
        toast("Refreshing topology...");
        await api("/nodes/ping-all", { method: "POST", body: "{}" });
        await loadNodes();
        await loadTopology();
        toast("Topology refreshed");
    });
    on("#reload-history", "click", () => loadHistory().then(() => toast("History refreshed")).catch((error) => toast(error.message)));
    on("#clear-history", "click", async () => {
        if (!window.confirm("Clear all command history?")) return;
        await api("/history", { method: "DELETE" });
        await loadHistory();
        toast("History cleared");
    });

    on("#history-pagination", "click", (event) => {
        const button = event.target.closest("button[data-page-action]");
        if (!button || button.disabled) return;
        if (button.dataset.pageAction === "prev") state.historyPage -= 1;
        if (button.dataset.pageAction === "next") state.historyPage += 1;
        renderHistory();
    });

    on("#nodes-table", "click", async (event) => {
        const button = event.target.closest("button[data-action]");
        if (!button) return;
        const node = state.nodes.find((item) => item.id === button.dataset.node);
        if (!node) return;
        if (button.dataset.action === "edit") openNodeDrawer(node);
        if (button.dataset.action === "command") focusCommandTarget(node.id);
        if (button.dataset.action === "ping") await pingNode(node.id, node.name);
        if (button.dataset.action === "delete") {
            if (!window.confirm(`Delete ${node.name}?`)) return;
            await api(`/nodes/${node.id}`, { method: "DELETE" });
            await loadNodes();
            await loadTopology();
            toast("Node deleted");
        }
    });

    on("#node-form", "submit", async (event) => {
        event.preventDefault();
        const nodeId = $("#node-id").value;
        const payload = collectNodeForm();
        const role = String(payload.role || "slave").toLowerCase();
        const tokenValue = $("#node-token")?.value?.trim() || "";
        const editing = Boolean(nodeId);
        const existing = editing ? state.nodes.find((node) => node.id === nodeId) : null;
        const hasStoredToken = Boolean(existing?.has_token);
        if (role === "relay" && !tokenValue && !hasStoredToken) {
            toast("Relay nodes require a token (same as --api-key on the relay script).");
            return;
        }
        const path = nodeId ? `/nodes/${nodeId}` : "/nodes";
        const method = nodeId ? "PATCH" : "POST";
        await api(path, { method, body: JSON.stringify(payload) });
        closeNodeDrawer();
        fillNodeForm();
        await loadNodes();
        await loadTopology();
        toast("Node saved");
    });

    function selectTopologyNode(nodeId) {
        state.selectedNodeId = nodeId;
        renderTopology();
    }

    on("#topology-viewport", "click", (event) => {
        const nodeButton = event.target.closest(".topology-node[data-node]");
        if (!nodeButton) return;
        selectTopologyNode(nodeButton.dataset.node);
    });

    on("#topology-node-cards", "click", (event) => {
        const card = event.target.closest("[data-node]");
        if (!card) return;
        selectTopologyNode(card.dataset.node);
    });

    on("#selected-node-actions", "click", async (event) => {
        const button = event.target.closest("button[data-action]");
        if (!button) return;
        const node = state.nodes.find((item) => item.id === button.dataset.node);
        if (button.dataset.action === "goto-commands") showView("commands");
        if (button.dataset.action === "select-parent" && button.dataset.node) selectTopologyNode(button.dataset.node);
        if (button.dataset.action === "command-selected" && node) focusCommandTarget(node.id);
        if (button.dataset.action === "edit-selected" && node) openNodeDrawer(node);
        if (button.dataset.action === "ping-selected" && node) await pingNode(node.id, node.name);
    });

    on("#quick-commands", "click", async (event) => {
        const chip = event.target.closest("[data-command]");
        if (!chip) return;
        await runShellCommand(chip.dataset.command);
    });

    on("#command-target", "change", () => updateShellPrompt());
    on("#clear-shell", "click", () => clearShellOutput());

    on("#command-input", "input", () => {
        const input = $("#command-input");
        if (!input) return;
        clearTimeout(input._timer);
        input._timer = setTimeout(classifyCurrentCommand, 260);
    });

    on("#command-input", "keydown", (event) => {
        if (event.key === "ArrowUp") {
            event.preventDefault();
            navigateCommandHistory(-1);
            return;
        }
        if (event.key === "ArrowDown") {
            event.preventDefault();
            navigateCommandHistory(1);
        }
    });

    on("#command-form", "submit", async (event) => {
        event.preventDefault();
        const command = $("#command-input")?.value || "";
        await runShellCommand(command);
    });

    document.addEventListener("keydown", (event) => {
        if (event.key === "Escape") closeNodeDrawer();
    });

    bindTopologyViewport();
}

async function boot() {
    if (!$("#overview-view")) {
        throw new Error("kittyCluster UI markup is outdated. Hard-refresh the page (Ctrl+Shift+R).");
    }
    bindEvents();
    fillNodeForm();
    loadShellLog();
    await loadConfig();
    await loadNodes();
    await loadTopology();
    await loadHistory();
}

function startApp() {
    boot().catch((error) => {
        console.error(error);
        toast(error.message);
    });
}

if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", startApp);
} else {
    startApp();
}
