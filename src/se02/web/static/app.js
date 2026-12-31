"use strict";

const $ = id => document.getElementById(id);
const app = {
  config: null, graph: null, mode: "demo", run: null, busy: false, tab: "reviews",
  view: "code", version: 0, generation: 0, history: [], comparison: null,
};
const statuses = {
  pending: "等待执行", running: "执行中", succeeded: "审查通过",
  failed: "执行失败", needs_attention: "待人工处理", completed: "已完成", skipped: "已跳过",
};
const scenarios = {
  repair_pass: "修复后通过", direct_pass: "首次审查通过",
  always_reject: "持续退回", call_failure: "模拟调用失败", repair_failure: "修复时中断",
};
const roles = { user: "用户", analyst: "需求分析", coder: "编码", reviewer: "审查", fixer: "修复", workflow: "工作流" };
const kinds = { task: "任务", criteria: "验收用例", code: "源码", review: "审查报告", fix: "修复记录" };
const previews = {
  repair_pass: ["coder", "review_0", "repair_1", "review_1"],
  direct_pass: ["coder", "review_0"],
  call_failure: ["coder"],
  repair_failure: ["coder", "review_0", "repair_1"],
  always_reject: ["coder", "review_0", "repair_1", "review_1", "repair_2", "review_2"],
};
const pending = run => run && ["pending", "running"].includes(run.status);
let toastTimer;

function el(tag, cls, text) {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (text !== undefined) node.textContent = text;
  return node;
}

function notify(message) {
  clearTimeout(toastTimer);
  $("toast").textContent = message;
  $("toast").hidden = false;
  toastTimer = setTimeout(() => { $("toast").hidden = true; }, 2500);
}

function showError(message = "") {
  $("error").textContent = message;
  $("error").hidden = !message;
}

async function request(path, data) {
  const options = { cache: "no-store", signal: AbortSignal.timeout(12000) };
  if (data) Object.assign(options, {
    method: "POST",
    headers: {"Content-Type": "application/json", "X-SE02-Request": "1"},
    body: JSON.stringify(data),
  });
  const response = await fetch(path, options);
  const object = await response.json();
  if (!response.ok) {
    if (response.status === 409) throw new Error("已有任务正在运行，请在运行记录中查看。");
    if (response.status === 404) throw new Error("找不到这次运行，请刷新记录。");
    throw new Error(object.error || "请求未成功，请检查本机服务。");
  }
  return object;
}

const studio = createDesigner({
  request,
  apply: plan => {
    applyPlan(plan.graph);
    reset(app.mode);
    notify("已应用编排，点击运行后才会启动工作流。");
  },
});

function applyPlan(graph) {
  app.graph = graph;
  if (graph) {
    $("with-analyst").checked = graph.nodes.some(n => n.id === "analyst");
    $("max-repairs").value = String(graph.max_repairs);
  }
}

function canChange() {
  return app.mode === "task" && app.graph && studio.selectedOrder(app.graph).join(",")==="coder,analyst";
}

const cases = createCaseEditor({$, el, entry, showError, focusEvidence,
  changed: () => app.run ? reset(app.mode) : updateControls(),
  busy: () => app.busy,
});

function updateControls() {
  cases.update(app.run, app.mode);
  const demo = app.mode === "demo", fileMode = app.mode === "file";
  const taskMode = app.mode === "task";
  $("demo-input").hidden = $("demo-desc").hidden = !demo;
  $("upload-input").hidden = !fileMode;
  $("task-field").hidden = !taskMode;
  $("change-field").hidden = !canChange();
  for (const mode of ["demo","file","task"]) {
    $("use-"+mode).setAttribute("aria-pressed", String(app.mode===mode));
  }
  const live = Boolean(app.config?.live_available);
  const planned = $("with-analyst").checked;
  $("requirements-field").hidden = !fileMode || !planned;
  $("analyst-hint").textContent = app.graph ? "角色和上限由画布决定。"
    : demo ? "先确定验收用例，逐轮对照源码。" : "按题面生成验收用例，增加一次模型请求。";
  document.querySelector("[data-pane=criteria]").hidden = !planned;
  document.querySelector("[data-pane=parallel]").hidden = !(app.run?.panels?.length || app.graph?.parallel_agents?.length);
  const file = $("source-file").files[0];
  const valid = file && /\.py$/i.test(file.name) && file.size > 0 && file.size <= 32768;
  $("file-info").textContent = file
    ? file.name + " · " + (file.size / 1024).toFixed(1) + " KiB" + (valid ? "" : " · 请选择非空的 .py 文件，最大 32 KiB")
    : "UTF-8 编码，最大 32 KiB";
  const calls = Number(planned) + Number(!fileMode) + 1 + 2 * Number($("max-repairs").value);
  $("mode-note").textContent = demo
    ? "使用固定响应运行工作流，无需密钥。"
    : live
      ? "运行时将"+(fileMode?"源码与要求":"需求与生成的代码")+"发送给 "+(app.config.model || "已配置模型")+
        "，最多 "+calls+" 次角色调用，网络重试另计，可能产生费用。"
      : "在线任务需要服务端配置模型和 SE02_API_KEY。可先切回离线示例。";
  for (const id of ["scenario","source-file","use-demo","use-file","use-task","task-requirement",
                    "online-task","change-request","clear-flow","example-change","open-history",
                    "open-cases","sample-cases","case-file","import-cases","clear-cases","case-spec"]) {
    $(id).disabled = app.busy;
  }
  $("with-analyst").disabled = $("max-repairs").disabled = app.busy || Boolean(app.graph);
  $("open-designer").disabled = app.busy || !app.config;
  $("applied-flow").hidden = !app.graph;
  $("plan-info").textContent = app.graph ? studio.describe(app.graph) : "";
  $("view-flow").hidden = !app.run?.graph || Boolean(app.run?.pending_decision);
  $("compare-budgets").hidden = !demo || Boolean(app.graph) || cases.active();
  $("compare-budgets").disabled = app.busy || !app.config || $("compare-budgets").hidden;
  const missingTask = (fileMode && planned && !$("task-requirement").value.trim())
    || (taskMode && !$("online-task").value.trim());
  $("send-task").disabled = app.busy || !app.config || missingTask || (!demo && !live) || (fileMode && !valid);
  $("run-label").textContent = app.busy ? (app.run?.pending_decision ? "等待确认" : "运行中…")
    : demo ? "运行示例" : fileMode ? (Number($("max-repairs").value) ? "审查与修复" : "上传并审查") : "在线运行";
  const canResume = Boolean(app.run?.can_resume);
  $("recovery").hidden = !canResume;
  $("resume-run").hidden = !canResume;
  $("resume-run").disabled = app.busy || !canResume;
  if (canResume) {
    $("recovery-note").textContent = app.run.mode === "mock"
      ? "在新记录中接着运行，保留原记录并移除模拟故障。"
      : "将向已配置的模型发送未完成步骤所需的内容，可能产生费用。原记录会保留。";
  }
}

function nodeLabel(name) {
  if (name === "analyst") return "需求分析";
  if (name === "coder") return "编码";
  if (name === "upload") return "载入源码";
  if (name === "review_0") return "首次审查";
  if (name.startsWith("review_")) return "复审 " + name.slice(7);
  if (name.startsWith("repair_")) return "修复 " + name.slice(7);
  return "准备任务";
}

function stage(name, kind, description) {
  const tile = el("li", kind);
  const number = String($("steps").children.length + 1).padStart(2, "0");
  const content = el("div");
  content.append(el("strong", "", nodeLabel(name)), el("small", "", description));
  tile.append(el("b", "", number), content);
  $("steps").append(tile);
}

function renderSteps() {
  const run = app.run;
  $("steps").replaceChildren();
  if (!run) {
    if (app.graph) {
      const first = studio.selectedOrder(app.graph);
      const details = {analyst:"建立验收用例", coder:"按初始需求生成 v1",upload:"保留原稿 v1"};
      for (const id of first) stage(id,"",details[id]);
      stage("review_0","","按本轮结果分流");
      for (let i=1;i<=app.graph.max_repairs;++i) {
        stage("repair_"+i,"","满足条件才修复");
        stage("review_"+i,"","修复后必须复审");
      }
      return;
    }
    const file = app.mode === "file";
    if ($("with-analyst").checked) {
      stage("analyst", "", "建立验收用例");
      if (app.mode === "demo" && $("scenario").value === "call_failure") return;
    }
    const nodes = app.mode === "demo" ? previews[$("scenario").value]
      : [file ? "upload" : "coder", "review_0", "repair_1", "review_1", "repair_2", "review_2"];
    for (const name of nodes.slice(0, 2 + 2 * Number($("max-repairs").value))) {
      const help = {coder: "生成初稿 v1", upload: "保留原稿 v1", review_0: "核对需求与边界",
        repair_1: "按意见生成 v2", review_1: "检查 v2", repair_2: "再次修复", review_2: "检查 v3"};
      stage(name, "", help[name]);
    }
    return;
  }
  const last = new Map();
  for (const event of run.events) {
    if (event.phase === "node" && event.status !== "skipped") last.set(event.node, event);
  }
  for (const event of last.values()) {
    const version = event.artifact_version;
    const review = event.node.startsWith("review_") && run.reviews.find(r => r.artifact_version === version);
    let kind = {completed:"good", failed:"bad", running:"busy"}[event.status];
    let detail = statuses[event.status];
    if (event.node === "analyst" && run.criteria) detail = run.criteria.cases.length + " 条验收用例";
    if (review && event.status === "completed") {
      kind = review.verdict === "pass" ? "good" : "bad";
      detail = review.verdict === "pass" ? "通过" : "退回修改";
    }
    if (run.inspection?.reused_nodes?.includes(event.node)) detail = "已复用";
    stage(event.node, kind, (version ? "v" + version + " · " : "") + detail);
  }
  if (!last.size && pending(run)) stage("setup", "busy", "正在准备任务");
}

function highlight(target, line) {
  // Token color is purely presentational. Always insert source and model text as text nodes.
  const tokens = /(#.*$|"[^"]*"|'[^']*'|\b(?:def|return|assert|if|else|for|in|import|from|class|try|except|raise|while|and|or|not|None|True|False|[0-9]+)\b|\b[A-Za-z_]\w*(?=\())/g;
  let index = 0;
  for (const match of line.matchAll(tokens)) {
    const value = match[0];
    const kind = value.startsWith("#") ? "com" : /^["'0-9]|^(True|False|None)$/.test(value) ? "lit"
      : line[match.index + value.length] === "(" ? "fn" : "kw";
    target.append(line.slice(index, match.index), el("span", kind, value));
    index = match.index + value.length;
  }
  target.append(line.slice(index));
}

function showLines(text, diff = false) {
  const wrapper = el("div", "lines");
  const lines = text.split(/\r\n|\r|\n/);
  if (lines.at(-1) === "") lines.pop();
  lines.slice(0, 600).forEach((line, i) => {
    const style = !diff ? "" : /^(---|\+\+\+|@@)/.test(line) ? "meta"
      : line.startsWith("+") ? "add" : line.startsWith("-") ? "remove" : "";
    const row = el("div", "line " + style);
    const code = el("code");
    if (diff || line.length > 2000) code.textContent = line;
    else highlight(code, line);
    row.append(el("span", "num", diff ? "" : i + 1), code);
    wrapper.append(row);
  });
  $("code").append(wrapper);
  if (lines.length > 600) $("code").append(el("p", "sample-info", "预览前 600 行，可复制完整源码。"));
}

function currentVersion() {
  return app.run?.versions.find(v => v.version === app.version);
}

function renderCode() {
  const run = app.run;
  const versions = run?.versions || [];
  const selected = currentVersion();
  const diff = app.view === "diff" && versions.length > 1;
  $("file-title").textContent = run?.filename || (run?.mode === "mock" || (!run && app.mode === "demo")
    ? "total.py" : "源码");
  $("version").replaceChildren();
  if (!versions.length) $("version").add(new Option("暂无版本"));
  for (const v of versions) {
    const label = v.version === 1 ? "初稿" : "修复稿";
    $("version").add(new Option("v" + v.version + " · " + label, v.version, false, v === selected));
  }
  $("version").disabled = diff || versions.length < 2;
  $("download").disabled = !run?.inspection || run.status !== "succeeded" || !versions.length
    || (run.has_acceptance && run.behavior.at(-1)?.status !== "passed");
  $("copy").disabled = !selected || diff;
  document.querySelectorAll("[data-view]").forEach(b => {
    b.setAttribute("aria-pressed", String(b.dataset.view === (diff ? "diff" : "code")));
    b.disabled = b.dataset.view === "diff" && versions.length < 2;
  });
  $("code").replaceChildren();
  if (diff) {
    if (run.diff) showLines(run.diff, true);
    else $("code").append(el("p", "sample-info", "首版与末版没有可见的逐行差异。"));
  } else if (selected) {
    showLines(selected.source);
  } else if (!run && app.mode === "demo") {
    $("code").append(el("p", "sample-info", "示例要求 · 以下为验收用例，尚未运行"));
    showLines("def total(values):\n    # 补全求和逻辑\n    ...\n\nassert total([2, 3]) == 5\nassert total([]) == 0");
  } else {
    $("code").append(el("p", "sample-info", !run ? (app.mode==="task"
      ? "输入需求后，编码角色将生成 Python 初稿。" : "选择文件后，运行审查以查看代码与修复差异。")
      : pending(run) ? "等待工作流完成并核对版本…" : "没有可供展示的已核验源码。"));
  }
}

function entry(title, tag = "", kind = "") {
  const block = el("article", "entry");
  const heading = el("div", "row");
  heading.append(el("strong", "", title));
  if (tag) heading.append(el("span", "tag " + kind, tag));
  block.append(heading);
  $("detail").append(block);
  return block;
}

function renderReviews(run) {
  for (const report of run.reviews) {
    const v = report.artifact_version;
    const passed = report.verdict === "pass";
    const block = entry("v" + v + (v === 1 ? " 初次审查" : " 复审"),
      passed ? "通过" : "需修改", report.verdict);
    block.append(el("p", "", report.summary));
    for (const item of report.issues) {
      const evidence = el("div", "evidence");
      const severity = {blocker: "严重", major: "主要问题", minor: "建议"}[item.severity];
      evidence.append(el("code", "", severity + " · " + item.issue_id),
        el("p", "", item.description), el("p", "minor", "建议　" + item.suggestion));
      block.append(evidence);
    }
    const fix = run.fixes.find(item => item.version === v + 1);
    if (fix) {
      const change = el("details");
      change.append(el("summary", "", "查看 v" + (v + 1) + " 的修改说明"));
      for (const [id, text] of Object.entries(fix.changes)) {
        change.append(el("p", "minor", id + "　" + text));
      }
      block.append(change);
    }
  }
  if (run.status === "needs_attention") {
    const why = run.inspection?.decisions?.at(-1)?.detail || "已用完修复次数，最后一版未通过。";
    $("detail").append(el("p", "warning", why+" 请人工检查审查意见。"));
  }
  if (run.status === "failed") {
    const message = run.can_resume
      ? nodeLabel(run.current_node) + "节点未完成，可从上方继续。"
      : "运行中断或保存的记录未通过核验，已停用下载。";
    $("detail").append(el("p", "warning", message));
  }
  if (pending(run)) entry("正在运行").append(el("p", "minor", "完成后将按版本显示审查意见。"));
}

function focusEvidence(version, line) {
  app.version = version;
  app.view = "code";
  renderCode();
  const row = $("code").querySelectorAll(".line")[line - 1];
  if (!row) {
    notify("源码预览仅显示前 600 行，请复制完整源码核对第 " + line + " 行。");
    return;
  }
  row.classList.add("focused");
  row.scrollIntoView({block:"nearest", inline:"nearest"});
}

function renderCriteria(run) {
  if (!run.criteria) {
    const message = pending(run) ? "正在生成验收用例…" : "需求分析未完成，请查看事件记录。";
    entry("需求分析").append(el("p", "minor", message));
    return;
  }
  const labels = { normal: "常规", boundary: "边界", error: "异常" };
  const outcomes = { met: "满足", missed: "未满足", blocked: "待核对" };
  const last = run.review?.assessments || [];
  const count = last.filter(item => item.status === "met").length;
  const intro = el("div", "case-intro");
  intro.append(el("strong", "", last.length ? "最新审查 · " + count + "/" + last.length + " 项满足"
                                            : "等待本轮审查"),
               el("span", "", "静态判断，未执行代码"));
  $("detail").append(intro);
  for (const test of run.criteria.cases) {
    const card = entry(labels[test.kind] + " · " + test.case_id);
    card.classList.add("case-card");
    card.append(el("code", "case-example", test.example + " → " + test.expected));
    for (const report of run.reviews) {
      const item = report.assessments.find(a => a.case_id === test.case_id);
      const v = report.artifact_version;
      const row = el("div", "case-check");
      const caption = "v" + v + " " + outcomes[item.status] + (item.line ? " · L" + item.line : "");
      const link = el(item.line ? "button" : "span", "tag " + (item.status === "met" ? "pass" : "fail"), caption);
      if (item.line) {
        link.dataset.case = item.case_id;
        link.dataset.version = v;
        link.setAttribute("aria-label", "查看 " + test.case_id + " 依据，" + caption);
        link.onclick = () => focusEvidence(v, item.line);
      }
      const reason = el("p", "", item.reason);
      if (item.issue_id) reason.append(el("code", "", " · " + item.issue_id));
      row.append(link, reason);
      card.append(row);
    }
  }
}

function renderDetail() {
  const run = app.run;
  $("detail").replaceChildren();
  $("detail").scrollTop = 0;
  $("message-count").textContent = run?.messages.length || "";
  document.querySelectorAll("[data-pane]").forEach(b => {
    b.setAttribute("aria-pressed", String(b.dataset.pane === app.tab));
  });
  if (!run) {
    if (app.tab === "criteria") {
      entry("需求分析").append(el("p", "", "启动后根据题面确定正常输入和边界用例。每一轮都将核对同一组用例，点击判断标签可以查看对应源码。"));
    } else if (app.tab !== "reviews") {
      entry("尚未运行").append(el("p", "minor", "启动工作流后可在这里核对实际记录。"));
    } else if (app.mode === "demo") {
      const notes = {
        repair_pass: "初稿会在空列表时返回 None。审查角色指出问题后，修复角色会按意见修改，再次交由审查角色判断。",
        always_reject: "每轮审查都会退回代码。观察工作流如何在修复次数耗尽时停止，并保留最后一轮意见。",
        direct_pass: "初稿满足示例要求。审查通过后将跳过修复，终稿与初稿相同。",
        call_failure: "模拟首次模型请求失败。工作流会保存失败节点，并停用终稿下载。",
        repair_failure: "初审后模拟修复服务中断。点击“从中断处继续”可以复用初稿和已有意见，继续修复与复审。",
      };
      const scenario = $("scenario").value;
      const noRepairs = Number($("max-repairs").value) === 0;
      const rejected = ["repair_pass", "always_reject", "repair_failure"].includes(scenario);
      let note = notes[scenario];
      if (rejected && noRepairs) {
        note = "修复上限为 0。初稿在空输入时出错，审查退回后将直接转为待人工处理。";
      } else if (rejected && app.graph) {
        note = "初稿在空列表时返回 None，审查会报告主要问题。后续是否修复由画布中的分流条件决定。";
      }
      entry("这次要检查什么").append(el("p", "", note));
      const block = entry("验收条件");
      block.append(el("pre", "testcase", "total([2, 3])  →  5\ntotal([])      →  0"));
    } else {
      if (app.mode==="file") {
        entry("保留上传原稿").append(el("p", "", "上传的文件会保留为 v1。设置修复次数后，发现问题会按流程生成修复稿，复审通过后可下载。需要指定修改目标时，勾选需求分析并填写预期功能。"));
      } else {
        entry("在线生成").append(el("p","",canChange() ?
          "编码只读取初始需求。需求分析再接收补充要求，审查与修复使用更新后的题面。"
          : "从需求生成初稿，再核对实现。你可以通过编排工作流改变分析顺序和修复条件。"));
      }
      entry("确认后再提交").append(el("p", "", "代码与审查要求将发送至服务端配置的模型。请先移除敏感内容。"));
    }
    return;
  }
  if (app.tab === "reviews") {
    renderReviews(run);
  } else if (app.tab === "criteria") {
    renderCriteria(run);
  } else if (app.tab === "behavior") {
    cases.detail(run, app.version);
  } else if (app.tab === "parallel") {
    renderReviewBranches(run, app.version, {el,entry,focusEvidence});
  } else if (app.tab === "messages") {
    for (const item of run.messages) {
      const block = entry(roles[item.sender] + " → " + roles[item.receiver], kinds[item.kind]);
      block.append(el("code", "", item.payload_ref));
    }
    if (!run.messages.length) entry("暂无已核验的消息");
  } else {
    for (const event of run.events) {
      if (event.phase==="route") {
        entry("v"+event.artifact_version+" · 动态分流").append(el("p","",event.detail));
        continue;
      }
      const provider = event.phase === "provider" ? " · 模型请求 " + event.attempt : "";
      const block = entry(nodeLabel(event.node) + provider, statuses[event.status],
        event.status === "failed" ? "fail" : "");
      const version = event.artifact_version ? "v" + event.artifact_version + " · " : "";
      const duration = event.elapsed_ms === null ? "" : " · " + event.elapsed_ms.toFixed(1) + " ms";
      block.append(el("p", "minor", version + event.node + duration));
      if (event.usage) {
        const u = event.usage;
        block.append(el("p","minor",u.model+" · 输入 "+u.prompt_tokens+" / 输出 "+u.completion_tokens+" tokens"));
      }
      const detail = event.status === "failed" ? "该步骤未完成。"
        : event.detail==="HTTP request started" ? "已向模型发送请求。"
        : event.detail==="HTTP response accepted" ? "收到模型响应，仍需校验角色输出。" : event.detail;
      if (detail) block.append(el("p", "", detail));
    }
    if (!run.events.length) entry("暂无事件");
  }
}

function renderRouting(run) {
  const gate = run?.pending_decision;
  $("gate").hidden = !gate;
  if (gate) {
    if ($("gate").dataset.ticket !== gate.ticket) {
      $("gate").dataset.ticket = gate.ticket;
      $("gate-title").textContent = "v"+gate.version+" 审查未通过，等待选择";
      $("gate-report").textContent = gate.report.summary+"　"+
        gate.report.issues.map(i=>i.issue_id+" · "+i.description).join("　");
      $("gate-code").textContent = gate.source;
      $("approve-repair").disabled = $("decline-repair").disabled = false;
      $("gate").querySelector("details").open=false;
    }
    $("gate-note").textContent = "还可修复 "+(run.max_repairs-run.repair_count)+" 次。"+
      (run.mode==="http" ? "继续将调用在线模型，可能产生费用。" : "")+
      gate.seconds_left+" 秒内未选择将转人工处理。";
  } else {
    delete $("gate").dataset.ticket;
    $("gate-code").textContent = $("gate-report").textContent = "";
  }
  const events = (run?.events || []).filter(e=>e.phase==="route");
  $("route-log").hidden = !events.length;
  $("route-log").replaceChildren();
  for (const event of events) {
    $("route-log").append(el("span",event.decision.target,"v"+event.artifact_version+" · "+event.detail));
  }
  studio.observe(run);
}

async function answerGate(choice) {
  const run = app.run;
  if (!run?.pending_decision || $("approve-repair").disabled) return;
  const ticket = run.pending_decision.ticket;
  $("approve-repair").disabled = $("decline-repair").disabled = true;
  try {
    await request("/api/runs",{decide:run.id,ticket,choice});
    notify(choice==="repair" ? "已确认继续修复。" : "已转人工处理。");
  } catch (error) {
    if (app.run?.pending_decision?.ticket===ticket) {
      $("approve-repair").disabled = $("decline-repair").disabled = false;
      showError(error.message);
    }
  }
}

async function openDesigner(readonly) {
  const graph = readonly ? app.run?.graph : app.graph;
  if (readonly && !graph) return;
  try {
    await studio.open({mode:app.mode,graph,analyst:$("with-analyst").checked,
      limit:Number($("max-repairs").value),run:readonly ? app.run : null});
  } catch(error) {
    showError("编排器无法打开。"+error.message);
  }
}

function chooseMode(mode) {
  if (app.busy) return;
  if (mode !== app.mode) cases.set("");
  if ((mode==="file") !== (app.mode==="file")) applyPlan(null);
  if (mode==="task" && !app.graph) {
    $("with-analyst").checked = true;
    $("max-repairs").value = "1";
  }
  reset(mode);
}

async function sampleChange() {
  if (app.busy) return;
  try {
    const generation = app.generation;
    const plan = await request("/api/plan",{template:{entry:"task", analyst:"after", limit:1, rule:"major"}});
    if (generation!==app.generation || app.mode!=="task" || app.busy) return;
    applyPlan(plan.graph);
    cases.set("");
    $("online-task").value="实现纯函数 distinct(values)，输入是整数列表。返回去重后按数值升序排列的新列表，不修改输入。空列表返回空列表。";
    $("change-request").value="取消数值排序。严格保留每个整数首次出现的顺序。例如 distinct([3,1,3,2,1]) 应返回 [3,1,2]。仍返回新列表，不修改输入。";
    reset("task");
    notify("示例已填入，尚未请求模型。");
  } catch (error) {showError(error.message);}
}

function render() {
  const run = app.run;
  $("run-title").textContent = !run ? "工作流预览" : run.filename || (run.mode === "mock"
    ? "求和函数审查" : "在线审查");
  $("status").textContent = !run ? "尚未运行" : statuses[run.status];
  $("status").className = run?.status || "";
  if (run?.pending_decision) {
    $("status").className = "waiting";
    $("status").textContent = "等待确认";
  }
  const parts = [];
  if (run) {
    parts.push(run.mode === "mock" ? "离线示例" : "在线模型");
    parts.push("修复 " + run.repair_count + "/" + run.max_repairs + " 次");
    parts.push(run.versions.length + " 个版本");
    if (run.inspection?.resumed_from) parts.push("复用 " + run.inspection.reused_nodes.length + " 个节点");
    const usage = run.inspection?.usage;
    if (usage) parts.push(usage.recorded_calls+" 次已报告用量 · "+(usage.prompt_tokens+usage.completion_tokens)+" tokens");
    parts.push("记录 " + run.id.slice(0, 7));
  }
  $("run-info").textContent = parts.join("　·　");
  updateControls();
  renderComparison();
  renderRouting(run);
  renderSteps();
  renderCode();
  renderDetail();
}

function reset(mode) {
  if (app.busy) return;
  app.generation++;
  Object.assign(app, { run: null, comparison:null, mode, version: 0, tab: "reviews", view: "code" });
  showError();
  render();
}

async function refreshHistory() {
  const { runs } = await request("/api/runs");
  app.history = runs;
  $("history-count").textContent = runs.length;
  $("history-list").replaceChildren();
  if (!runs.length) $("history-list").append(el("p", "", "还没有运行记录。"));
  for (const run of runs) {
    const button = el("button");
    const title = run.comparison
      ? scenarios[run.scenario] + " · 上限 " + run.max_repairs + " 次 · 对照 " + run.comparison.slice(0, 5)
      : run.filename || (run.mode === "mock" ? "求和示例 · " + scenarios[run.scenario] : run.title);
    const date = new Date(run.created_at).toLocaleString("zh-CN", { hour12:false });
    button.append(el("span", "", (run.designed ? "编排 · " : "")+title), el("small", "", date + " · " + run.id.slice(0, 7)),
      el("span", "tag " + ({succeeded:"pass",failed:"fail"}[run.status] || ""), statuses[run.status]));
    button.addEventListener("click", () => {
      $("history").close();
      readRun(run.id);
    });
    $("history-list").append(button);
  }
  return runs;
}

function renderComparison() {
  const panel = $("comparison");
  const report = app.comparison;
  panel.hidden = !report;
  if (!report) return;

  const running = report.branches.some(pending);
  const minimum = report.minimum_passing_budget;
  let summary = "三个上限均未通过审查，需要人工处理。";
  if (running) summary = "三条离线流程正在并行运行…";
  else if (!report.comparable) summary = "存在失败、缺失或不一致的结果，本次不作推荐。";
  else if (minimum !== null) summary = "本例通过审查的最小修复上限为 " + minimum + " 次。";
  $("comparison-summary").textContent = summary;
  $("branches").replaceChildren();
  for (const row of report.branches) {
    const button = el("button", "trial");
    button.type = "button";
    button.disabled = app.busy;
    button.dataset.limit = row.max_repairs;
    button.setAttribute("aria-pressed", String(app.run?.id === row.id));
    const badge = {succeeded:"pass", failed:"fail", needs_attention:"manual"}[row.status] || "";
    const status = el("span", "tag " + badge, statuses[row.status]);
    const heading = el("span", "row");
    heading.append(el("strong", "", "上限 " + row.max_repairs + " 次"), status);
    const detail = row.messages === null
      ? (pending(row) ? "正在生成记录…" : "无可核验的完整记录")
      : "实际修复 " + row.repair_count + " 次 · " + row.versions + " 版代码 · " + row.messages + " 条消息";
    button.append(heading, el("small", "", detail));
    button.onclick = () => readRun(row.id);
    $("branches").append(button);
  }
}

async function loadComparison(group, generation) {
  while (generation === app.generation) {
    const report = await request("/api/comparisons/" + group);
    if (generation !== app.generation) return;
    app.comparison = report;
    renderComparison();
    if (!report.branches.some(pending)) return report;
    await new Promise(resolve => setTimeout(resolve, 450));
  }
}

async function compareBudgets() {
  if (app.busy || app.mode !== "demo" || app.graph) return;
  const generation = ++app.generation;
  Object.assign(app, {busy:true, run:null, comparison:null, version:0});
  showError();
  render();
  try {
    const group = await request("/api/runs", {compare:true, scenario:$("scenario").value,
      with_analyst:$("with-analyst").checked});
    const report = await loadComparison(group.comparison, generation);
    if (!report) return;
    const preferred = report.minimum_passing_budget ?? 2;
    await readRun(report.branches.find(row => row.max_repairs === preferred).id, report);
  } catch (error) {
    app.busy = false;
    render();
    showError("无法完成对照，请在运行记录中查看各任务。 " + error.message);
  }
}

async function readRun(id, comparison = null, fromSubmission = false) {
  const generation = ++app.generation;
  const sameGroup = app.comparison?.branches.some(branch => branch.id === id);
  Object.assign(app, { busy:true, version:0, run:null, tab:"reviews", view:"code",
    comparison: comparison || (sameGroup ? app.comparison : null) });
  showError();
  updateControls();
  renderComparison();
  try {
    do {
      const run = await request("/api/runs/" + id);
      if (generation !== app.generation) return;
      if (!app.run) {
        applyPlan(run.graph || null);
        $("with-analyst").checked = Boolean(run.with_analyst);
        if (run.mode==="http" && !run.filename) {
          $("online-task").value=run.task;
          $("change-request").value=run.change_request||"";
        }
        if (!fromSubmission) $("source-file").value="";
        if (run.with_analyst && run.filename) $("task-requirement").value = run.task;
        cases.set(run.acceptance || "");
        app.tab = run.has_acceptance ? "behavior" : run.with_analyst ? "criteria" : "reviews";
      }
      app.run = run;
      app.version = run.versions.at(-1)?.version || 0;
      app.mode = run.mode === "mock" ? "demo" : run.filename ? "file" : "task";
      if (run.mode === "mock") $("scenario").value = run.scenario;
      $("max-repairs").value = run.max_repairs;
      render();
      if (!pending(run)) break;
      await new Promise(resolve => setTimeout(resolve, 450));
    } while (generation === app.generation);
    if (app.run?.comparison && !comparison) {
      try {
        await loadComparison(app.run.comparison, generation);
      } catch {
        app.comparison = null;
        showError("对照组不完整，当前记录仍可单独查看。");
      }
    }
    await refreshHistory();
  } catch (error) {
    showError("读取记录失败。请在运行记录中重试。 " + error.message);
  } finally {
    if (generation === app.generation) {
      app.busy = false;
      render();
    }
  }
}

async function buildRequest() {
  const max_repairs = Number($("max-repairs").value);
  const with_analyst = $("with-analyst").checked;
  const settings = app.graph ? {graph:app.graph} : {max_repairs,with_analyst};
  if (cases.active()) settings.acceptance = cases.raw();
  if (app.mode === "demo") return {mode:"mock", scenario:$("scenario").value, ...settings};
  if (app.mode === "task") {
    const body = {mode:"http", task:$("online-task").value.trim(), ...settings};
    if (canChange() && $("change-request").value.trim()) body.change_request = $("change-request").value.trim();
    return body;
  }
  const file = $("source-file").files[0];
  if (!file || file.size > 32768 || !/\.py$/i.test(file.name)) throw new Error("请选择 32 KiB 内的 .py 文件。");
  let source;
  try {
    // Preserve a leading BOM so that version 1 matches the bytes supplied by the user.
    source = new TextDecoder("utf-8", {fatal:true, ignoreBOM:true}).decode(await file.arrayBuffer());
  } catch {
    throw new Error("无法读取源码，请检查文件是否为 UTF-8 编码。");
  }
  if (!source.trim() || source.includes("\0")) throw new Error("文件为空或包含空字符。");
  const body = {mode:"http", filename:file.name, source, ...settings};
  if (with_analyst) body.task = $("task-requirement").value.trim();
  return body;
}

async function submitRun(retry = false) {
  if (app.busy || (retry ? !app.run?.can_resume : $("send-task").disabled)) return;
  app.busy = true;
  showError();
  updateControls();
  try {
    const { id } = await request("/api/runs", retry ? {resume: app.run.id} : await buildRequest());
    await readRun(id, null, !retry);
  } catch (error) {
    app.busy = false;
    updateControls();
    showError(error.message);
  }
}

$("composer").addEventListener("submit", event => {
  event.preventDefault();
  submitRun();
});
$("resume-run").onclick = () => submitRun(true);
$("compare-budgets").onclick = compareBudgets;

$("use-demo").onclick = () => chooseMode("demo");
$("use-file").onclick = () => chooseMode("file");
$("use-task").onclick = () => chooseMode("task");
$("open-designer").onclick = () => openDesigner(false);
$("view-flow").onclick = () => openDesigner(true);
$("clear-flow").onclick = () => {applyPlan(null);reset(app.mode);};
$("example-change").onclick = sampleChange;
$("online-task").oninput = $("change-request").oninput = () => app.run ? reset(app.mode) : updateControls();
$("approve-repair").onclick = () => answerGate("repair");
$("decline-repair").onclick = () => answerGate("manual");
$("source-file").onchange = () => {
  $("task-requirement").value = "";
  reset("file");
};
$("with-analyst").onchange = () => reset(app.mode);
$("task-requirement").oninput = () => app.run ? reset(app.mode) : updateControls();
$("scenario").onchange = () => reset("demo");
$("max-repairs").onchange = () => reset(app.mode);
$("version").onchange = event => {
  app.version = Number(event.target.value);
  renderCode();
  if (app.tab === "behavior" || app.tab === "parallel") renderDetail();
};
document.querySelectorAll("[data-pane]").forEach(b => {
  b.onclick = () => { app.tab = b.dataset.pane; renderDetail(); };
});
document.querySelectorAll("[data-view]").forEach(b => {
  b.onclick = () => { app.view = b.dataset.view; renderCode(); };
});
$("open-history").onclick = async () => {
  try {
    await refreshHistory();
    $("history").showModal();
  } catch (error) { showError(error.message); }
};
$("close-history").onclick = () => $("history").close();
$("copy").onclick = async () => {
  try {
    await navigator.clipboard.writeText(currentVersion().source);
    notify("已复制当前版本");
  } catch { notify("剪贴板不可用，请手动复制源码。"); }
};
$("download").onclick = async () => {
  if ($("download").disabled || app.run?.status !== "succeeded") return;
  const id = app.run.id;
  try {
    const response = await fetch("/api/runs/" + id + "/download", {cache:"no-store"});
    if (!response.ok) throw new Error("终稿未通过记录核验，无法下载。");
    const link = el("a");
    link.href = URL.createObjectURL(await response.blob());
    link.download = "reviewed-" + id.slice(0, 8) + ".py";
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 5000);
  } catch (error) { showError(error.message); }
};
document.addEventListener("keydown", event => {
  if ((event.ctrlKey || event.metaKey) && event.key === "Enter" && !$("history").open && !$("designer").open) {
    event.preventDefault();
    $("send-task").click();
  }
});

async function start() {
  render();
  try {
    app.config = await request("/api/config");
    $("connection").textContent = app.config.live_available ? app.config.model || "模型已配置" : "离线可用";
    $("max-repairs").value = app.config.max_repairs;
    const runs = await refreshHistory();
    if (runs.length && !app.generation && !app.busy) await readRun(runs[0].id);
    else render();
  } catch (error) {
    $("connection").textContent = "连接失败";
    showError("无法连接本地工作流服务。请确认服务已启动。");
  }
}
start();
