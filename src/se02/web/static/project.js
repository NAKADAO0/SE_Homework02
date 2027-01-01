"use strict";

const byId = id => document.getElementById(id);
const endpoint = "/api/projects";
const titles = {analyst: "需求分析", coder: "跨文件编码", reviewer: "集成复审", fixer: "修复"};
const states = {pending: "等待开始", running: "协作中", succeeded: "复审通过",
  needs_attention: "待人工处理", failed: "未完成", done: "完成", pass: "通过", revise: "需要修复"};
const active = status => ["pending", "running"].includes(status);
const displayModel = row => row.mode === "demo" ? "离线样例" : row.model || "已配置模型";
const chosen = new Set();
const drop = byId("choose-project");
const dialog = byId("project-history");
const downloadButton = byId("project-download");
const fileButton = byId("download-file");
const singleResult = row => row.source_kind === "single" && !row.additions.length && row.files.length === 1;
const ready = row => row.status === "succeeded" && row.download_sha256 && row.files.length;
const submit = byId("project-submit");
let config = {}, upload = null, busy = false, sampleTask = "";
let session = 0, current = null, localJob = null, timer;
let delta = null, position = 0, diffRequest = 0, view = "diff";

const reviewUI = createProjectReview({
  byId, node, notice, sync: syncForm,
  answer: (id, data) => request(endpoint + "/" + id + "/decision", data),
  openDiff: async index => {
    view = "diff";
    const run = current;
    await changeFile(index);
    if (run === current) byId("diff-code").focus();
  }
});

function node(tag, name = "", text = "") {
  const item = document.createElement(tag);
  item.className = name;
  item.textContent = text;
  return item;
}

function notice(message = "") {
  const box = byId("project-error");
  box.hidden = !message;
  box.textContent = message;
  if (message) box.scrollIntoView({block: "nearest"});
}

function size(bytes) {
  if (bytes < 1024) return bytes + " B";
  return bytes < 1048576 ? +(bytes / 1024).toFixed(1) + " KiB" : +(bytes / 1048576).toFixed(1) + " MiB";
}

async function request(path, body, binary = false) {
  const response = await fetch(path, body === undefined ? {} : {
    method: "POST", headers: {"X-SE02-Request": "1", "Content-Type": "application/json"},
    body: JSON.stringify(body)
  });
  if (!response.ok) {
    const error = await response.json().catch(() => ({}));
    throw new Error(error.error || "请求失败，请检查本机服务。");
  }
  if (!binary) return response.json();
  const type = binary === "file" ? "application/octet-stream" : "application/zip";
  if (!response.headers.get("Content-Type")?.startsWith(type)) {
    throw new Error("下载类型不符，请重新打开记录。");
  }
  return response;
}

function additional() {
  return byId("new-paths").value.split(/\r?\n/).map(line => line.trim()).filter(Boolean);
}

function syncForm() {
  const additions = additional();
  const files = upload ? upload.files.filter(f => chosen.has(f.path)) : [];
  const total = files.reduce((n, file) => n + file.size, 0);
  let warning = "";
  if (upload) {
    const cap = upload.limits;
    if (!files.length) warning = "至少选择一个现有文本文件。";
    else if (additions.length > cap.additions) warning = "最多指定 12 个新增文件。";
    else if (files.length + additions.length > cap.selection) warning = "所选与新增的文件合计不能超过 48 个。";
    else if (total > cap.context) warning = "所选文件超过 128 KiB，请缩小范围。";
    else if (new Set(additions).size !== additions.length ||
             upload.files.some(file => additions.includes(file.path))) warning = "新增路径不能重复或覆盖已有文件。";
    const e = byId("scope-summary");
    e.textContent = "已选 " + files.length + " / " + upload.count + " 个文件 · " + size(total) +
      " / " + size(cap.context) + (additions.length ? " · 允许新增 " + additions.length + " 个" : "");
    e.classList.toggle("invalid", !!warning);
  }
  const caseWarning = reviewUI.checkForm(new Set([...chosen, ...additions]), Number(byId("project-limit").value));
  warning = warning || caseWarning;
  const info = byId("send-notice");
  info.classList.toggle("invalid", !!warning);
  const calls = 3 + 2 * Number(byId("project-limit").value);
  info.textContent = warning || (config.live_available
    ? "预览仅在本机进行。开始后将向 " + displayModel(config) + " 发送需求、所选文件及指定的新增路径，最多 " +
      calls + " 次模型调用（不含网络重试）。"
    : "当前未配置在线模型，可预览文件或 ZIP 或运行离线样例。");
  submit.disabled = busy || !upload || !!warning || !config.live_available || !byId("project-task").value.trim();
}

function setBusy(value) {
  busy = value;
  for (const id of ["choose-project", "load-example", "project-demo", "open-projects",
    "project-task", "project-limit", "new-paths"]) byId(id).disabled = busy;
  byId("scope").inert = busy;
  byId("collaboration-settings").inert = busy;
  syncForm();
}

function showFiles() {
  const search = byId("file-filter").value.toLowerCase();
  const list = document.createDocumentFragment();
  for (const file of upload.files) {
    if (!file.path.toLowerCase().includes(search)) continue;
    const label = node("label");
    const box = node("input");
    box.type = "checkbox";
    box.checked = chosen.has(file.path);
    box.disabled = !file.editable;
    box.onchange = () => {
      if (box.checked) chosen.add(file.path);
      else chosen.delete(file.path);
      syncForm();
    };
    label.append(box, node("code", "", file.path), node("small", "", size(file.size)),
      node("small", "", file.reason || (file.code ? "源代码" : "文本")));
    if (upload.source.uploads) {
      const row = node("div", "selected-file");
      row.append(label, fileActions(file));
      list.append(row);
    } else list.append(label);
  }
  if (!list.childElementCount) list.append(node("p", "", "没有匹配的文件"));
  byId("scope-files").replaceChildren(list);
  syncForm();
}

function selectCode() {
  chosen.clear();
  let room = upload.limits.context;
  const count = upload.limits.selection - additional().length;
  for (const file of upload.files) {
    if (file.code && file.editable && file.size && file.size <= room && chosen.size < count) {
      room -= file.size;
      chosen.add(file.path);
    }
  }
  showFiles();
}

function encodeFile(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onerror = () => reject(new Error("文件读取失败，请重新选择。"));
    reader.onload = () => resolve(reader.result.split(",")[1]);
    reader.readAsDataURL(file);
  });
}

function clearUpload() {
  upload = localJob = null;
  chosen.clear();
  byId("scope").hidden = true;
  byId("scope-files").replaceChildren();
  byId("file-filter").value = "";
  byId("project-file").value = byId("extra-files").value = "";
  byId("project-name").textContent = "选择或拖入文件（支持多选）";
  byId("upload-note").textContent = "可单独上传 ZIP · 合计最多 20 MiB";
}

function showUpload() {
  const direct = !!upload.source.uploads;
  const title = direct ? upload.files[0].path : upload.source.filename;
  byId("project-name").textContent = direct && upload.count > 1 ? title + " 等 " + upload.count + " 个文件" : title;
  byId("upload-note").textContent = size(upload.bytes) + " · " + upload.count + " 个文件 · 点击更换";
  byId("scope").hidden = false;
  byId("direct-note").hidden = byId("append-files").hidden = !direct;
  byId("file-filter").value = "";
  byId("scope-files").scrollTop = 0;
  localJob = null;
  showFiles();
}

async function previewDirect(uploads, previous = new Map(), selected = chosen) {
  const source = {uploads};
  const manifest = await request(endpoint + "/preview", source);
  const old = new Set(selected);
  // Preserve explicit unchecks when adding, moving or removing a file.
  chosen.clear();
  let room = manifest.limits.context;
  const limit = manifest.limits.selection - additional().length;
  for (const file of manifest.files) {
    if (file.editable && old.has(previous.get(file.path))) {
      room -= file.size;
      chosen.add(file.path);
    }
  }
  for (const file of manifest.files) {
    if (!previous.has(file.path) && file.editable && file.size <= room && chosen.size < limit) {
      room -= file.size;
      chosen.add(file.path);
    }
  }
  upload = {...manifest, bytes: manifest.expanded, source};
  showUpload();
}

async function preview(files, {example = false, append = false} = {}) {
  if (busy) return;
  setBusy(true);
  notice();
  const prior = append ? upload : null;
  if (!append) {
    if (upload || example) byId("new-paths").value = "";
    if (example) {
      byId("project-cases").value = "";
      byId("project-amendment").value = "";
    }
    clearUpload();
  }
  try {
    byId("project-name").textContent = "正在读取文件…";
    if (example) {
      const sample = await request(endpoint + "/sample.zip", undefined, "zip");
      files = [new File([await sample.blob()], "shop.zip")];
    }
    const bytes = files.reduce((total, file) => total + file.size, prior?.bytes || 0);
    const existing = prior?.source.uploads || [];
    if (!files.length || bytes > 20 * 1048576 || files.length + existing.length > 2000) {
      throw new Error("请选择合计不超过 20 MiB 的文件，最多 2,000 个。");
    }
    if (files.some(file => /\.zip$/i.test(file.name))) {
      if (files.length !== 1 || append) throw new Error("请单独上传一个 ZIP，或一次选择多个普通文件。");
      const source = {archive: await encodeFile(files[0])};
      const manifest = await request(endpoint + "/preview", source);
      source.filename = files[0].name;
      upload = {...manifest, source, bytes};
      showUpload();
      selectCode();
    } else {
      const entries = [...existing];
      for (const file of files) entries.push({path: file.name, data: await encodeFile(file)});
      await previewDirect(entries, new Map(existing.map(item => [item.path, item.path])));
    }
    if (example) byId("project-task").value = sampleTask;
    else if (!append && byId("project-task").value === sampleTask) byId("project-task").value = "";
  } catch (error) {
    if (prior) showUpload();
    else clearUpload();
    notice(error.message);
  } finally {
    setBusy(false);
  }
}

async function editSelection(path, newPath) {
  if (busy || !upload?.source.uploads) return;
  notice();
  const items = upload.source.uploads;
  if (!newPath && items.length === 1) {
    clearUpload();
    syncForm();
    return;
  }
  const next = newPath ? items.map(f => f.path === path ? {...f, path:newPath} : f)
                       : items.filter(f => f.path !== path);
  const mapping = new Map(next.map(f => [f.path, f.path === newPath ? path : f.path]));
  setBusy(true);
  try {
    await previewDirect(next, mapping);
  } finally {
    setBusy(false);
  }
}

function fileActions(file) {
  const actions = node("div", "file-actions");
  const folder = node("button", "plain file-folder", "目录");
  const remove = node("button", "plain file-remove", "移除");
  folder.setAttribute("aria-label", "设置目录 " + file.path);
  remove.setAttribute("aria-label", "移除 " + file.path);
  folder.onclick = () => {
    const box = byId("folder-dialog");
    box.dataset.path = file.path;
    byId("folder-error").textContent = "";
    byId("folder-file").textContent = file.path;
    byId("folder-value").value = file.path.split("/").slice(0, -1).join("/");
    box.showModal();
  };
  remove.onclick = () => editSelection(file.path).catch(error => notice(error.message));
  actions.append(folder, remove);
  return actions;
}

byId("folder-cancel").onclick = () => byId("folder-dialog").close();
byId("folder-form").onsubmit = async event => {
  event.preventDefault();
  const box = byId("folder-dialog");
  const path = box.dataset.path;
  const base = path.split("/").at(-1);
  const prefix = byId("folder-value").value.trim().replace(/\/$/, "");
  byId("folder-save").disabled = true;
  try {
    await editSelection(path, prefix ? prefix + "/" + base : base);
    box.close();
  } catch (error) {
    byId("folder-error").textContent = error.message;
  } finally {
    byId("folder-save").disabled = false;
  }
};

function counts(target, file) {
  if (file.whole_file) target.append(" 整体对照");
  else target.append(node("span", "ins", "+" + file.added), node("span", "del", "−" + file.removed));
}

function renderDiff() {
  const panel = byId("diff-code");
  for (const button of document.querySelectorAll("[data-diff]")) {
    button.setAttribute("aria-pressed", String(button.dataset.diff === view));
  }
  if (!delta) return;
  panel.replaceChildren();
  panel.scrollTop = panel.scrollLeft = 0;
  if (view !== "diff") {
    if (view === "before" && current.files[position].kind === "added") {
      panel.append(node("p", "message", "新增文件，原项目中没有此路径。"));
    } else panel.append(node("pre", "", delta[view] || "（空文件）"));
    return;
  }
  if (delta.whole_file) {
    panel.append(node("p", "message", "文件行数较多，以下为完整对照。"),
      node("strong", "message", "修改前"), node("pre", "", delta.before || "（空文件）"),
      node("strong", "message", "修改后"), node("pre", "", delta.after));
    return;
  }
  const lines = node("div", "diff-lines");
  for (const row of delta.rows) {
    if (row.kind === "skip") {
      lines.append(node("p", "skip", "⋯ 省略 " + row.count + " 行相同内容"));
      continue;
    }
    const line = node("div", "diff-line " + row.kind);
    const sign = {add: "+", remove: "−", same: " "}[row.kind];
    line.append(node("span", "ln", row.old ?? ""), node("span", "ln", row.new ?? ""),
      node("span", "sign", sign), node("code", "", row.text));
    lines.append(line);
    if (row.no_newline) lines.append(node("p", "skip", "文件末尾没有换行符"));
  }
  panel.append(lines);
}

async function changeFile(index) {
  const file = current?.files[index];
  if (!file) return;
  const token = ++diffRequest;
  position = index;
  delta = null;
  fileButton.disabled = true;
  byId("prev-change").disabled = index === 0;
  byId("next-change").disabled = index === current.files.length - 1;
  byId("file-position").textContent = (index + 1) + " / " + current.files.length;
  byId("diff-path").textContent = file.path;
  byId("diff-reason").textContent = file.reason;
  byId("line-count").replaceChildren();
  counts(byId("line-count"), file);
  document.querySelectorAll("#changes-list button").forEach((button, i) => {
    button.setAttribute("aria-current", String(i === index));
  });
  const panel = byId("diff-code");
  panel.replaceChildren(node("p", "message", "正在读取文件…"));
  try {
    const next = await request(endpoint + "/" + current.id + "/files/" + index);
    if (token !== diffRequest) return;
    if (next.path !== file.path) throw new Error("对比文件与记录不一致。");
    delta = next;
    renderDiff();
    fileButton.disabled = !ready(current);
  } catch (error) {
    if (token !== diffRequest) return;
    panel.replaceChildren(node("p", "message", error.message));
    downloadButton.disabled = true;
  }
}

function showChanges(row) {
  byId("project-review").hidden = !row.files.length;
  byId("change-count").textContent = row.files.length;
  byId("unchanged-note").hidden = !row.untouched;
  for (const id of ["prev-change", "next-change", "file-position"]) byId(id).hidden = row.files.length < 2;
  byId("unchanged-note").textContent = "另外 " + row.untouched + " 个原文件保持不变。";
  const buttons = row.files.map((file, index) => {
    const button = node("button");
    const stats = node("small", "", file.kind === "added" ? "新增" : "修改");
    counts(stats, file);
    button.append(node("code", "", file.path), stats);
    button.onclick = () => changeFile(index);
    return button;
  });
  byId("changes-list").replaceChildren(...buttons);
  if (buttons.length) changeFile(0);
}

function showSteps(row) {
  const steps = byId("project-steps");
  const details = byId("step-details");
  const intro = node("section");
  intro.append(node("strong", "", "修改目标"), node("p", "", row.task));
  if (row.change_request) intro.append(node("p", "", "初稿后补充要求  " + row.change_request));
  if (row.additions.length) intro.append(node("p", "", "允许新增 " + row.additions.join("、")));
  steps.replaceChildren();
  details.replaceChildren(intro);
  row.steps.forEach((step, index) => {
    const order = String(index + 1).padStart(2, "0");
    const title = titles[step.role];
    const elapsed = step.elapsed_ms == null ? "" : " · " + (step.elapsed_ms / 1000).toFixed(1) + " s";
    const item = node("li");
    item.dataset.status = step.status;
    const desc = node("div");
    desc.append(node("strong", "", title), node("small", "", states[step.status] + elapsed));
    item.append(node("b", "", order), desc);
    steps.append(item);
    const content = node("section");
    content.append(node("strong", "", order + " " + title), node("p", "", step.summary || "正在处理…"));
    step.items.forEach((entry, i) => {
      const line = node("p");
      if (entry.id) line.append(node("strong", "", entry.id + " · "));
      if (i < (step.local?.length || 0)) line.append("本机检查 · ");
      if (entry.path) line.append(node("code", "", entry.path));
      line.append(entry.action || entry.reason);
      content.append(line);
    });
    if (step.addresses?.length) content.append(node("p", "", "本轮处理  " + step.addresses.join(" · ")));
    if (step.route) content.append(node("p", "", step.route.detail));
    details.append(content);
  });
}

function updateResult(row) {
  current = row;
  byId("result-name").textContent = row.filename;
  byId("project-status").textContent = row.pending_decision ? "等待确认" : states[row.status];
  byId("project-status").dataset.state = row.status;
  byId("result-count").textContent = [displayModel(row), row.count + " 个原文件", "选中 " + row.selected + " 个",
    "已返工 " + row.repairs + " / " + row.max_repairs + " 次"].join(" · ");
  byId("project-summary").textContent = row.summary;
  showSteps(row);
  reviewUI.render(row);
  downloadButton.disabled = !ready(row);
  fileButton.hidden = singleResult(row);
  byId("download-label").textContent = singleResult(row) ? "下载修改稿" :
    ["single", "multiple"].includes(row.source_kind) ? "下载全部文件 (ZIP)" : "下载完整项目";
  const retry = row.status === "failed" || row.status === "needs_attention";
  byId("project-retry").hidden = !retry || localJob !== row.id || !upload;
  byId("review-note").textContent = (retry ? "此次结果未通过，不能下载。可查看协作详情与复审依据。" : "") +
    "本机检查 Python 语法和部分直接调用，解析 JSON 与 TOML。独立用例只支持受限的 Python 纯函数。请在可信环境核对完整项目。";
  if (!active(row.status)) showChanges(row);
}

function expandSteps(open) {
  byId("step-details").hidden = !open;
  byId("toggle-steps").setAttribute("aria-expanded", String(open));
  byId("toggle-steps").textContent = open ? "收起详情" : "协作详情";
}

function switchPage(id) {
  ++session;
  ++diffRequest;
  clearTimeout(timer);
  current = delta = null;
  reviewUI.reset();
  view = "diff";
  notice();
  byId("project-intake").hidden = !!id;
  byId("project-result").hidden = !id;
  byId("project-review").hidden = byId("project-retry").hidden = downloadButton.disabled = fileButton.disabled = true;
  for (const name of ["result-name", "result-count", "project-steps", "project-status",
    "step-details", "diff-code", "changes-list", "review-note"]) byId(name).replaceChildren();
  byId("project-summary").textContent = "正在读取项目记录…";
  expandSteps(false);
  history.replaceState(null, "", "/project" + (id ? "#run-" + id : ""));
  window.scrollTo(0, 0);
}

function openJob(id) {
  switchPage(id);
  const ticket = session;
  async function poll() {
    try {
      const job = await request(endpoint + "/" + id);
      if (ticket !== session) return;
      updateResult(job);
      if (active(job.status)) timer = setTimeout(poll, 800);
      else refreshRecords().catch(() => {});
    } catch (error) {
      if (ticket !== session) return;
      notice(error.message);
      byId("project-summary").textContent = "读取中断。可刷新页面或打开项目记录重试。";
    }
  }
  poll();
}

async function start(demo) {
  if (busy || (!demo && submit.disabled)) return;
  setBusy(true);
  notice();
  try {
    const body = demo ? {example: true} : {
      ...upload.source, sha256: upload.sha256,
      task: byId("project-task").value.trim(), additions: additional(),
      files: upload.files.filter(f => chosen.has(f.path)).map(f => f.path),
      max_repairs: Number(byId("project-limit").value)
    };
    Object.assign(body, reviewUI.payload(demo));
    byId("send-notice").textContent = "正在校验并创建任务…";
    const job = await request(endpoint, body);
    if (!demo) localJob = job.id;
    openJob(job.id);
  } catch (error) {
    notice(error.message);
  } finally {
    setBusy(false);
  }
}

async function download(individual) {
  const job = current, index = position;
  if (!job) return;
  const button = individual && !singleResult(job) ? fileButton : downloadButton;
  if (button.disabled) return;
  const sameView = () => current === job && (!individual || position === index);
  button.disabled = true;
  notice();
  try {
    const suffix = individual ? "/files/" + index + "/download" : "/download";
    const response = await request(endpoint + "/" + job.id + suffix, undefined, individual ? "file" : "zip");
    const blob = await response.blob();
    const digest = new Uint8Array(await crypto.subtle.digest("SHA-256", await blob.arrayBuffer()));
    const hash = Array.from(digest, n => n.toString(16).padStart(2, "0")).join("");
    const expected = individual ? response.headers.get("X-Content-SHA256") : job.download_sha256;
    if (hash !== expected) throw new Error("下载内容校验失败，请重新打开记录。");
    if (!sameView()) return;
    const link = node("a");
    link.href = URL.createObjectURL(blob);
    const base = ["single", "multiple"].includes(job.source_kind) ? "files" : job.filename.slice(0, -4);
    link.download = individual ? job.files[index].path.split("/").at(-1) : base + "-modified.zip";
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 30000);
    button.disabled = false;
  } catch (error) {
    if (sameView()) notice(error.message);
  }
}

function newProject() {
  switchPage();
  clearUpload();
  byId("project-form").reset();
  byId("add-files").open = false;
  reviewUI.clear();
  syncForm();
}

async function discard(row) {
  if (!confirm("移除本机记录、文件对比和下载包？\n" + row.filename)) return;
  try {
    await request(endpoint + "/" + row.id + "/discard", {});
    if (location.hash === "#run-" + row.id) newProject();
    await refreshRecords();
  } catch (error) {
    byId("record-error").textContent = error.message;
  }
}

async function refreshRecords() {
  const {projects, sample_task, sample_acceptance} = await request(endpoint);
  reviewUI.setSample(sample_acceptance);
  sampleTask = sample_task;
  byId("history-count").textContent = projects.length;
  const list = byId("record-list");
  list.replaceChildren();
  if (!projects.length) list.append(node("p", "notice", "暂无项目记录"));
  for (const row of projects) {
    const entry = node("div", "record-row");
    const open = node("button", "open-record");
    const time = new Date(row.created_at).toLocaleString("zh-CN", {hour12: false});
    open.append(node("strong", "", row.filename), node("small", "", displayModel(row) + " · " + time));
    open.onclick = () => { dialog.close(); openJob(row.id); };
    const badge = node("span", "project-state", states[row.status]);
    badge.classList.toggle("warn", ["failed", "needs_attention"].includes(row.status));
    const remove = node("button", "plain", "移除");
    remove.disabled = active(row.status);
    remove.onclick = () => discard(row);
    entry.append(open, badge, remove);
    list.append(entry);
  }
}

drop.onclick = () => byId("project-file").click();
drop.ondragover = event => { event.preventDefault(); drop.classList.add("drag"); };
drop.ondragleave = () => drop.classList.remove("drag");
drop.ondrop = event => {
  event.preventDefault();
  drop.classList.remove("drag");
  if (Array.from(event.dataTransfer.items).some(item => item.webkitGetAsEntry?.()?.isDirectory)) {
    notice("请将目录打包为 ZIP，或选择目录中的文件。");
    return;
  }
  const files = Array.from(event.dataTransfer.files);
  if (files.length) preview(files);
};
byId("append-files").onclick = () => byId("extra-files").click();
for (const id of ["project-file", "extra-files"]) {
  byId(id).onchange = event => {
    const files = Array.from(event.target.files);
    event.target.value = "";
    if (files.length) preview(files, {append: id === "extra-files"});
  };
}
byId("project-demo").onclick = () => start(true);
byId("load-example").onclick = () => preview([], {example: true});
byId("project-form").onsubmit = event => { event.preventDefault(); start(false); };
byId("select-code").onclick = selectCode;
byId("clear-files").onclick = () => { chosen.clear(); showFiles(); };
byId("file-filter").oninput = showFiles;
for (const name of ["project-task", "project-limit", "new-paths"]) byId(name).oninput = syncForm;
byId("project-new").onclick = newProject;
byId("project-retry").onclick = () => switchPage();
byId("toggle-steps").onclick = () => expandSteps(byId("step-details").hidden);
byId("prev-change").onclick = () => changeFile(position - 1);
byId("next-change").onclick = () => changeFile(position + 1);
for (const button of document.querySelectorAll("[data-diff]")) {
  button.onclick = () => { view = button.dataset.diff; renderDiff(); };
}
downloadButton.onclick = () => download(singleResult(current));
fileButton.onclick = () => download(true);
byId("close-projects").onclick = () => dialog.close();
byId("open-projects").onclick = async () => {
  byId("record-error").textContent = "";
  dialog.showModal();
  try { await refreshRecords(); }
  catch (error) { byId("record-error").textContent = error.message; }
};

async function initialize() {
  setBusy(true);
  try {
    config = await request("/api/config");
    byId("project-model").textContent = config.live_available ? displayModel(config) : "离线模式";
    await refreshRecords();
    const id = /^#run-([a-f0-9]{32})$/.exec(location.hash);
    if (id) openJob(id[1]);
  } catch (error) {
    notice(error.message);
  } finally {
    setBusy(false);
  }
}

initialize();
