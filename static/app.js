function getToken() { return document.getElementById("token-input").value.trim(); }
function authHeaders() {
  const t = getToken();
  return t ? { "Authorization": `Bearer ${t}` } : {};
}

const API = {
  tree: (path = "") => fetch(`/api/tree?path=${encodeURIComponent(path)}`, { headers: authHeaders() }).then(r => r.json()),
  file: (path) => fetch(`/api/file?path=${encodeURIComponent(path)}`, { headers: authHeaders() }).then(r => r.json()),
  git: (path = "") => fetch(`/api/git?path=${encodeURIComponent(path)}`, { headers: authHeaders() }).then(r => r.json()),
  events: () => fetch(`/api/events`, { headers: authHeaders() }).then(r => r.json()),
  exec: (cmd) => fetch(`/api/exec`, { method: "POST", headers: {"Content-Type":"application/json", ...authHeaders()}, body: JSON.stringify({cmd}) }).then(r => r.json()),
};

let ws;
let currentPath = "";
let gitMap = new Map(); // path -> status object
let selectedFilePath = "";
let expanded = new Set();

const $ = (sel) => document.querySelector(sel);
const treeEl = $("#tree");
const feedList = $("#feed-list");
const codeEl = $("#code");
const filenameEl = $("#filename");
const gitChip = $("#git-chip");
const badge = $("#connection-badge");
const metaRoot = $("#meta-root");
const cmdPalette = $("#cmd-palette");
const cmdInput = $("#cmd-input");
const cmdOutput = $("#cmd-output");

function fmtTime(iso) {
  const d = new Date(iso);
  return d.toLocaleTimeString();
}

async function connectWS() {
  const proto = location.protocol === "https:" ? "wss:" : "ws:";
  ws = new WebSocket(`${proto}//${location.host}/ws`);
  ws.onopen = () => {
    badge.classList.remove("offline");
    const t = getToken();
    if (t) ws.send(JSON.stringify({ token: t }));
  };
  ws.onclose = () => { badge.classList.add("offline"); setTimeout(connectWS, 2000); };
  ws.onmessage = (ev) => {
    const data = JSON.parse(ev.data);
    if (data.type === "pong") return;
    pushFeed(data);
    if (data.type === "modified" || data.type === "created") {
      refreshTreeSoon();
    }
  };
}

function pushFeed(evt) {
  const div = document.createElement("div");
  div.className = "feed-item";
  div.innerHTML = `
    <div><span class="ev-type">${evt.type}</span> <span class="ev-ts">${fmtTime(evt.timestamp)}</span></div>
    <div class="ev-path" title="${evt.path}">${evt.path}</div>
  `;
  feedList.prepend(div);
  while (feedList.children.length > 80) feedList.lastChild.remove();
}

let treeRefreshTimer = null;
function refreshTreeSoon() {
  if (treeRefreshTimer) clearTimeout(treeRefreshTimer);
  treeRefreshTimer = setTimeout(() => loadTree(currentPath), 600);
}

async function loadTree(path = "") {
  currentPath = path;
  const data = await API.tree(path);
  metaRoot.textContent = data.root;
  treeEl.innerHTML = "";
  if (data.items) renderItems(treeEl, data.items, 0);
}

function renderItems(container, items, depth) {
  for (const it of items) {
    const row = document.createElement("div");
    row.className = "tree-item";
    row.style.setProperty("--depth", depth);
    row.dataset.path = it.path;
    row.dataset.type = it.type;
    if (it.path === selectedFilePath) row.classList.add("active");

    const icon = it.type === "directory" ? (expanded.has(it.path) ? "▾" : "▸") : "•";
    const gitStatus = getGitStatusFor(it.path, it.type === "directory");
    const gitBadge = gitStatus === "modified" ? '<span class="badge-modified" title="modified">M</span>'
      : gitStatus === "untracked" ? '<span class="badge-untracked" title="untracked">U</span>'
      : "";

    row.innerHTML = `<span class="icon">${icon}</span><span class="name">${escapeHtml(it.name)}</span>${gitBadge}`;
    row.addEventListener("click", () => onItemClick(it, row));
    container.appendChild(row);

    if (it.type === "directory" && expanded.has(it.path) && it.children) {
      renderItems(container, it.children, depth + 1);
    }
  }
}

function getGitStatusFor(path, isDir) {
  for (const [repoPath, st] of gitMap) {
    if (isDir) {
      // rough check
    }
    for (const m of st.modified || []) if (path === m || path.startsWith(m + "/")) return "modified";
    for (const u of st.untracked || []) if (path === u || path.startsWith(u + "/")) return "untracked";
  }
  return null;
}

async function onItemClick(it, row) {
  if (it.type === "directory") {
    if (expanded.has(it.path)) {
      expanded.delete(it.path);
    } else {
      expanded.add(it.path);
    }
    await loadTree(currentPath);
  } else {
    selectedFilePath = it.path;
    document.querySelectorAll(".tree-item.active").forEach(el => el.classList.remove("active"));
    row.classList.add("active");
    await openFile(it.path);
  }
}

async function openFile(path) {
  const data = await API.file(path);
  filenameEl.textContent = data.path || path;
  codeEl.textContent = data.content || "";
  if (data.git) {
    const g = data.git;
    gitChip.textContent = `${g.branch} · ${g.modified.length}M ${g.untracked.length}U`;
  } else {
    gitChip.textContent = "no git";
  }
}

function escapeHtml(s) {
  const div = document.createElement("div");
  div.textContent = s;
  return div.innerHTML;
}

async function loadInitialEvents() {
  const data = await API.events();
  for (const ev of (data.events || []).slice().reverse()) pushFeed(ev);
}

async function discoverGitRepos() {
  // naive: collect git status for current root (server returns it embedded)
  // In a larger app we would walk and discover; here we rely on server to tag files.
}

// Command palette
$("#btn-cmd").addEventListener("click", () => { cmdPalette.classList.remove("hidden"); cmdInput.focus(); });
cmdPalette.addEventListener("click", (e) => { if (e.target === cmdPalette) cmdPalette.classList.add("hidden"); });
cmdInput.addEventListener("keydown", async (e) => {
  if (e.key === "Enter") {
    const cmd = cmdInput.value.trim();
    if (!cmd) return;
    cmdOutput.textContent = "Running…";
    const res = await API.exec(cmd);
    const out = [];
    if (res.error) out.push(`Error: ${res.error}`);
    if (res.stdout) out.push(res.stdout);
    if (res.stderr) out.push(`stderr: ${res.stderr}`);
    if (res.returncode !== undefined && res.returncode !== 0) out.push(`exit ${res.returncode}`);
    cmdOutput.textContent = out.join("\n");
  }
  if (e.key === "Escape") { cmdPalette.classList.add("hidden"); }
});

// Global shortcuts
document.addEventListener("keydown", (e) => {
  if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
    e.preventDefault();
    cmdPalette.classList.remove("hidden");
    cmdInput.focus();
  }
});

// Filter tree
$("#search-input").addEventListener("input", (e) => {
  const q = e.target.value.toLowerCase();
  for (const row of document.querySelectorAll(".tree-item")) {
    const name = row.querySelector(".name").textContent.toLowerCase();
    row.style.display = name.includes(q) ? "" : "none";
  }
});

async function init() {
  connectWS();
  await loadTree("");
  await loadInitialEvents();
}

init();
