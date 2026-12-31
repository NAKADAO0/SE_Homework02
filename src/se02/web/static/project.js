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
const submit = byId("project-submit");
let config = {}, upload = null, busy = false, sampleTask = "";
let session = 0, current = null, localJob = null, timer;
let delta = null, position = 0, diffRequest = 0, view = "diff";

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
  if (!response.headers.get("Content-Type")?.startsWith("application/zip")) {
    throw new Error("没有收到有效的项目压缩包。");
  }
  return response.blob();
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
  const info = byId("send-notice");
  info.classList.toggle("invalid", !!warning);
  const calls = 3 + 2 * Number(byId("project-limit").value);
  info.textContent = warning || (config.live_available
    ? "预览仅在本机进行。开始后将向 " + displayModel(config) + " 发送需求、所选文件及指定的新增路径，最多 " +
      calls + " 次模型调用（不含网络重试）。"
    : "当前未配置在线模型，可预览 ZIP 或运行离线样例。");
  submit.disabled = busy || !upload || !!warning || !config.live_available || !byId("project-task").value.trim();
}

function setBusy(value) {
  busy = value;
  for (const id of ["choose-project", "load-example", "project-demo", "open-projects",
    "project-task", "project-limit", "new-paths"]) byId(id).disabled = busy;
  byId("scope").inert = busy;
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
    list.append(label);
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

function encodeZip(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onerror = () => reject(new Error("无法读取 ZIP，请重新选择。"));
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
  byId("project-file").value = "";
  byId("project-name").textContent = "拖入项目 ZIP 或点击选择";
  byId("upload-note").textContent = "最大 20 MiB · 解压后 64 MiB · 2000 个条目";
}

async function preview(file, example = false) {
  if (busy) return;
  setBusy(true);
  notice();
  clearUpload();
  try {
    byId("project-name").textContent = "正在读取目录…";
    if (example) file = new File([await request(endpoint + "/sample.zip", undefined, true)], "shop.zip");
    if (!file || !/\.zip$/i.test(file.name) || !file.size || file.size > 20 * 1048576) {
      throw new Error("请选择一个不超过 20 MiB 的非空 ZIP 文件。");
    }
    const archive = await encodeZip(file);
    const manifest = await request(endpoint + "/preview", {archive});
    upload = {...manifest, filename: file.name, archive};
    byId("project-name").textContent = file.name;
    byId("upload-note").textContent = size(file.size) + " · " + manifest.count + " 个文件 · 点击更换";
    if (example) byId("project-task").value = sampleTask;
    else if (byId("project-task").value === sampleTask) byId("project-task").value = "";
    byId("new-paths").value = "";
    byId("scope").hidden = false;
    selectCode();
  } catch (error) {
    clearUpload();
    notice(error.message);
  } finally {
    setBusy(false);
  }
}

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
  } catch (error) {
    if (token !== diffRequest) return;
    panel.replaceChildren(node("p", "message", error.message));
    downloadButton.disabled = true;
  }
}

function showChanges(row) {
  byId("project-review").hidden = !row.files.length;
  byId("change-count").textContent = row.files.length;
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
      if (i < (step.local?.length || 0)) line.append("本机检查 · ");
      if (entry.path) line.append(node("code", "", entry.path));
      line.append(entry.action || entry.reason);
      content.append(line);
    });
    details.append(content);
  });
}

function updateResult(row) {
  current = row;
  byId("result-name").textContent = row.filename;
  byId("project-status").textContent = states[row.status];
  byId("project-status").dataset.state = row.status;
  byId("result-count").textContent = [displayModel(row), row.count + " 个原文件", "选中 " + row.selected + " 个",
    "已返工 " + row.repairs + " / " + row.max_repairs + " 次"].join(" · ");
  byId("project-summary").textContent = row.summary;
  showSteps(row);
  downloadButton.disabled = !(row.status === "succeeded" && row.download_sha256 && row.files.length);
  const retry = row.status === "failed" || row.status === "needs_attention";
  byId("project-retry").hidden = !retry || localJob !== row.id || !upload;
  byId("review-note").textContent = (retry ? "此次结果未通过，不能下载。可在协作详情中查看原因。" : "") +
    "本机对所选 Python 文件进行语法与部分直接调用检查，并解析修改的 JSON 和 TOML。不会执行上传的程序，请在使用前自行验证。";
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
  view = "diff";
  notice();
  byId("project-intake").hidden = !!id;
  byId("project-result").hidden = !id;
  byId("project-review").hidden = byId("project-retry").hidden = downloadButton.disabled = true;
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
      filename: upload.filename, archive: upload.archive, sha256: upload.sha256,
      task: byId("project-task").value.trim(), additions: additional(),
      files: upload.files.filter(f => chosen.has(f.path)).map(f => f.path),
      max_repairs: Number(byId("project-limit").value)
    };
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

async function download() {
  if (!current || downloadButton.disabled) return;
  const job = current;
  downloadButton.disabled = true;
  notice();
  try {
    const blob = await request(endpoint + "/" + job.id + "/download", undefined, true);
    const digest = new Uint8Array(await crypto.subtle.digest("SHA-256", await blob.arrayBuffer()));
    const hash = Array.from(digest, n => n.toString(16).padStart(2, "0")).join("");
    if (hash !== job.download_sha256) throw new Error("下载内容校验失败，请重新打开记录。");
    if (current !== job) return;
    const link = node("a");
    link.href = URL.createObjectURL(blob);
    link.download = job.filename.slice(0, -4) + "-modified.zip";
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 30000);
    downloadButton.disabled = false;
  } catch (error) {
    if (current === job) notice(error.message);
  }
}

function newProject() {
  switchPage();
  clearUpload();
  byId("project-form").reset();
  byId("add-files").open = false;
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
  const {projects, sample_task} = await request(endpoint);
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
  const files = event.dataTransfer.files;
  if (files.length === 1) preview(files[0]);
  else notice("请一次拖入一个 ZIP 文件。");
};
byId("project-file").onchange = event => {
  const file = event.target.files[0];
  if (file) preview(file);
};
byId("project-demo").onclick = () => start(true);
byId("load-example").onclick = () => preview(null, true);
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
downloadButton.onclick = download;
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
