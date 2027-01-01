"use strict";

// Keep task settings, local approval and revision evidence separate from file upload and download.
function createProjectReview({byId, node, sync, notice, openDiff, answer}) {
  const $ = byId;
  const rule = $("project-rule");
  const cases = $("project-cases");
  const amendment = $("project-amendment");
  const options = $("collaboration-settings");
  const evidence = $("review-evidence");
  const round = $("review-round");
  const content = $("evidence-content");
  const panel = $("approval-panel");
  const notes = {
    progress: "首次退回可以修复。再次出现同样的问题或用例没有改善时转人工。",
    ask: "每轮最多等待 5 分钟。可查看当前差异，再决定是否允许一次修复。",
    major: "存在重大或阻断问题时修复。只有轻微问题时转人工。",
    blocker: "仅修复阻断问题，例如接口不匹配或业务结果错误。",
    unmet: "只在独立业务用例未通过时修复。未配置用例时退回转人工。",
    always: "仍有返工次数时允许继续。范围不足或超出求值能力时仍会停止。"
  };
  const source = {integration: "接口检查", reviewer: "集成复审", acceptance: "业务验收",
    analyst: "需求分析", patch: "应用修改"};
  const labels = {expected_error: "预期参数异常", matched: "参数匹配", mismatch: "参数不符", missing: "缺少定义", unknown: "无法静态判断",
    pass: "通过", revise: "退回", observed: "已统计", not_found: "未找到", passed: "通过",
    not_configured: "未配置", blocked: "待核验", failed: "未通过", error: "求值出错",
    blocker: "阻断", major: "重大", minor: "轻微", pending: "待处理", reviewed: "已复审",
    verified: "用例涉及"};
  const cause = {mismatch: "结果或类型不符", mutation: "修改输入", alias: "复用输入",
    runtime: "调用出错", unsupported: "不支持的操作或依赖", limit: "超出限额", syntax: "语法错误"};
  let sample = null, job = null, rounds = [], selected = "cases", stamp = "", approval = null;
  let importId = 0;

  function checkForm(paths, limit) {
    let warning = "", total = 0;
    const raw = cases.value.trim();
    if (raw) {
      try {
        const data = JSON.parse(raw);
        if (new TextEncoder().encode(raw).length > 16384) warning = "验收 JSON 不能超过 16 KiB。";
        else if (!Array.isArray(data?.targets) || !data.targets.length || data.targets.length > 8 ||
                 data.targets.some(t => !t?.path?.endsWith(".py") || !t.function ||
                   !Array.isArray(t.cases) || !t.cases.length)) {
          warning = "请为 1 至 8 个 Python 函数填写文件路径、函数名和用例。";
        } else {
          total = data.targets.reduce((n, t) => n + t.cases.length, 0);
          if (total > 24) warning = "整个项目最多 24 条业务用例。";
          else if (paths.size && data.targets.some(t => !paths.has(t.path))) {
            warning = "验收目标必须是已选择或允许新增的 Python 文件。";
          }
        }
      } catch {
        warning = "请检查验收 JSON 格式。";
      }
    }
    const brief = warning ? "请检查用例" : total ? total + " 条用例" : "未配置用例";
    $("case-help").textContent = warning || (total ? "已填写 " + total + " 条用例，提交时由本机完整校验。" :
      "支持最多 8 个函数、24 条用例，合计不超过 16 KiB。");
    $("case-help").classList.toggle("invalid", !!warning);
    $("rule-help").textContent = limit ? notes[rule.value] : "返工次数为 0，退回直接转人工。";
    $("option-brief").textContent = [limit ? rule.selectedOptions[0].text : "退回转人工", brief,
      amendment.value.trim() && "有补充要求"].filter(Boolean).join(" · ");
    return warning;
  }

  function payload(demo) {
    const settings = {rule: rule.value};
    if (!demo && cases.value.trim()) settings.acceptance = cases.value.trim();
    if (!demo && amendment.value.trim()) settings.change_request = amendment.value.trim();
    return settings;
  }

  function replaceCases(text) {
    importId++;
    cases.value = text;
    sync();
  }
  $("sample-cases").onclick = () => {
    if (sample) replaceCases(JSON.stringify(sample, null, 2));
  };
  $("clear-cases").onclick = () => replaceCases("");
  $("load-cases").onclick = () => $("case-file").click();
  $("case-file").onchange = async event => {
    const file = event.target.files[0];
    event.target.value = "";
    if (!file) return;
    const token = ++importId;
    try {
      if (file.size > 16384) throw new Error();
      const text = new TextDecoder("utf-8", {fatal: true}).decode(await file.arrayBuffer());
      if (token === importId) {
        notice();
        replaceCases(text);
      }
    } catch {
      if (token === importId) notice("导入失败，请选择不超过 16 KiB 的 UTF-8 JSON 文件。");
    }
  };
  for (const input of [rule, amendment, cases]) {
    input.oninput = () => { if (input === cases) ++importId; sync(); };
  }

  function link(path, line) {
    const index = job.files.findIndex(file => file.path === path);
    const label = path + (line ? " · L" + line : "");
    if (index < 0) return node("code", "", label);
    const button = node("button", "file-ref", label);
    button.dataset.path = path;
    button.title = "查看此文件的最终差异";
    button.onclick = () => openDiff(index);
    return button;
  }

  function row(...items) {
    const entry = node("div", "evidence-row");
    for (const item of items) entry.append(typeof item === "string" ? node("span", "", item) : item);
    content.append(entry);
    return entry;
  }

  function badge(text, warn) {
    return node("span", "check-badge" + (warn ? " warn" : ""), text);
  }

  function showCases(step) {
    const report = step.acceptance;
    if (!report?.total) {
      row("未配置独立用例。本轮只核对角色意见、接口和静态测试引用。");
      return;
    }
    const first = step.recheck?.first_cases || [];
    if (first.length) row("优先复测 " + first.join("、") + (first.length < report.total ? "，随后核对全部剩余用例。" : "。"));
    for (const c of report.cases) {
      const args = [...c.args.map(v => JSON.stringify(v)),
        ...Object.entries(c.kwargs).map(([k, v]) => k + "=" + JSON.stringify(v))].join(", ");
      const actual = Object.hasOwn(c, "actual") ? JSON.stringify(c.actual) : "无结果";
      const item = row(badge(labels[c.status], c.status !== "passed"), node("strong", "", c.id),
        link(c.path), node("code", "", c.function + "(" + args + ")"),
        "期望 " + JSON.stringify(c.expected), "实际 " + actual);
      if (cause[c.reason]) item.append(node("span", "reason", cause[c.reason]));
      if (c.calls.length > 1) item.append(node("small", "", "涉及函数  " +
        c.calls.map(call => call.path + " · " + call.function + " L" + call.line).join(" → ")));
    }
    row(node("small", "", "候选文件 SHA-256  " + report.source_sha256 + "  ·  用例 SHA-256  " + report.suite_sha256));
  }

  function showIssues(step, index) {
    const closed = step.resolved || [];
    const prior = rounds.slice(0, index).flatMap(s => s.items).reverse();
    const issues = [...step.items, ...closed.map(id => prior.find(r => r.id === id)).filter(Boolean)];
    if (!issues.length) row("本轮没有待处理或刚解决的问题。");
    for (const issue of issues) {
      const done = closed.includes(issue.id);
      const item = row(badge(done ? "已解决" : labels[issue.severity] || "待处理", !done),
        node("strong", "", issue.id), source[issue.source] || "复审");
      if (issue.path) item.append(link(issue.path, issue.line));
      if (issue.target) item.append(" → ", link(issue.target));
      if (issue.case_ids) item.append(node("span", "", "用例 " + issue.case_ids.join("、")));
      item.append(node("small", "", issue.reason));
      if (issue.requirements?.length) item.append(node("small", "", "关联需求 " + issue.requirements.join(" · ")));
    }
  }

  function spans(ranges) {
    return ranges.map(([a, b]) => "L" + a + (a === b ? "" : "–" + b)).join("、");
  }

  function showRules(step) {
    if (step.change_request) row("以下为初稿分析时的规则。复审采用上方补充要求，文件关联仅表示用例经过该文件。");
    const entries = step.trace?.requirements || [];
    if (!entries.length) row("本轮没有可核对的需求关联。");
    for (const rule of entries) {
      const item = row(badge(labels[rule.state], rule.state === "pending"), node("strong", "", rule.id), rule.rule);
      for (const path of rule.changed) item.append(link(path));
      if (rule.cases.length) item.append(node("small", "", "经过关联文件的用例  " + rule.cases.join(" · ")));
      if (rule.issues.length) item.append(node("small", "", "待处理  " + rule.issues.join(" · ")));
    }
    const editor = job.steps[job.steps.indexOf(step) - 1];
    if (!editor || !["coder", "fixer"].includes(editor.role)) return;
    row(node("strong", "", "本轮改动位置"), "行号相对上一份草稿，点击文件名查看当前版本与原件的差异。");
    for (const file of editor.items) {
      const range = file.whole_file ? "整份文件" :
        [file.old_lines?.length && "原 " + spans(file.old_lines), file.new_lines?.length && "新 " + spans(file.new_lines)]
          .filter(Boolean).join(" → ");
      row(link(file.path), node("code", "", file.symbols?.join(" · ") || ""), range + (file.truncated ? "…" : ""),
        node("small", "", file.action));
    }
  }

  function showLinks(step) {
    if (!step.trace) return;
    const {links, link_count, coverage} = step.trace;
    row(node("strong", "", "静态引用"), "共 " + link_count + " 处可定位的直接调用，显示 " + links.length + " 处。");
    for (const ref of links) {
      row(badge(labels[ref.signature], !["matched", "expected_error"].includes(ref.signature)), link(ref.caller, ref.line),
        "→", link(ref.target, ref.definition), node("code", "", ref.name + "(" + ref.parameters.join(", ") + ")"),
        ref.positional + " 个位置参数" + (ref.keywords.length ? " · 关键字 " + ref.keywords.join("、") : ""));
    }
    row(node("strong", "", "测试文件"), "只统计断言与直接引用，未执行上传的测试文件。");
    for (const test of coverage.tests) {
      row(link(test.path), test.assertions + " 处断言", "原文件 " + test.previous + " 处",
        test.changed ? "已修改" : "未改动");
    }
    if (!coverage.tests.length) row("所选范围内未发现 Python 测试文件。");
    if (coverage.no_direct_test.length) {
      row("在已选测试中未找到直接调用", ...coverage.no_direct_test.map(path => link(path)));
    }
  }

  const renderers = {cases: showCases, issues: showIssues, rules: showRules, links: showLinks};
  const buttons = Array.from(document.querySelectorAll("[data-panel]"));
  function renderRound() {
    const index = Number(round.value);
    const step = rounds[index];
    if (!step) return;
    const route = step.route;
    const text = [(route?.detail || step.summary).replace(/。$/, "")];
    if (route && route.targets.length && route.target !== "done") text.push("涉及 " + route.targets.join("、"));
    if (step.recheck?.ids.length) {
      text.push("复核 " + step.recheck.ids.length + " 项，复查 " + step.recheck.related.length +
        " 个关联文件，共检查 " + step.recheck.total_files + " 个文件");
    }
    $("review-route").textContent = text.join(" · ");
    $("review-change").hidden = !step.change_request;
    $("review-change").textContent = step.change_request ? "补充要求  " + step.change_request : "";
    const names = {reviewer: "模型复审", integration: "接口与语法", coverage: "测试引用", acceptance: "独立验收"};
    const branches = $("review-branches");
    branches.replaceChildren();
    for (const branch of step.branches || []) {
      const entry = node("div");
      const passed = branch.name === "acceptance" && step.acceptance.total ?
        " · " + step.acceptance.passed + " / " + step.acceptance.total : "";
      entry.dataset.status = branch.status;
      entry.append(node("span", "", names[branch.name]), node("strong", "", labels[branch.status] + passed),
        node("small", "", Math.max(0, branch.end_ms - branch.start_ms).toLocaleString("zh-CN") + " ms"));
      branches.append(entry);
    }
    for (const button of buttons) {
      button.hidden = !step.trace && button.dataset.panel !== "issues";
      if (button.hidden && button.dataset.panel === selected) selected = "issues";
    }
    for (const button of buttons) button.setAttribute("aria-pressed", String(button.dataset.panel === selected));
    content.replaceChildren();
    renderers[selected](step, index);
  }
  round.onchange = renderRound;
  for (const button of buttons) button.onclick = () => { selected = button.dataset.panel; renderRound(); };

  function showApproval(next) {
    panel.hidden = !next;
    if (!next) {
      approval = null;
      $("approval-preview").querySelector("div").replaceChildren();
      return;
    }
    $("approval-time").textContent = "剩余 " + next.seconds_left + " 秒，超时转人工。修复后仍需复审。";
    if (approval?.ticket === next.ticket) return;
    approval = next;
    $("approval-scope").textContent = "仅允许修改 " + next.report.targets.join("、");
    $("allow-repair").disabled = $("decline-repair").disabled = false;
    const preview = $("approval-preview");
    preview.open = false;
    const list = preview.querySelector("div");
    list.replaceChildren();
    for (const file of next.report.changes) {
      const changes = file.rows.filter(r => r.kind === "remove" || r.kind === "add");
      const lines = changes.slice(0, 120).map(r => (r.kind === "add" ? "+ " : "− ") + r.text);
      if (changes.length > 120) lines.push("… 仅预览前 120 行改动");
      list.append(node("strong", "", file.path),
        node("pre", "", file.whole_file ? "整份文件有大量变化，无法预览行级差异。" : lines.join("\n")));
    }
    if (!next.report.changes.length) list.append(node("p", "", "上一批修改未应用，原文件仍保留。"));
  }
  async function choose(choice) {
    const id = job.id, token = approval?.ticket;
    if (!token) return;
    $("allow-repair").disabled = $("decline-repair").disabled = true;
    try {
      await answer(id, {ticket: token, choice});
      if (approval?.ticket === token) $("approval-time").textContent = "已提交，正在更新结果…";
    } catch (error) {
      if (approval?.ticket === token) {
        $("allow-repair").disabled = $("decline-repair").disabled = false;
        $("approval-time").textContent = error.message;
      }
    }
  }
  $("allow-repair").onclick = () => choose("repair");
  $("decline-repair").onclick = () => choose("manual");

  function render(run) {
    job = run;
    showApproval(run.pending_decision);
    const history = run.steps.filter(s => s.route);
    const last = history.at(-1);
    evidence.hidden = !last;
    if (!last) return;
    const key = [run.id, run.status, history.length, last.route.reason].join("-");
    if (stamp === key) return;
    const follow = !stamp || rounds.length !== history.length;
    stamp = key;
    rounds = history;
    const report = last.acceptance;
    const counts = report?.total ? "业务用例 " + report.passed + " / " + report.total : "无独立用例";
    const closed = new Set(rounds.flatMap(s => s.resolved || []));
    for (const i of last.items) closed.delete(i.id);
    const stats = [last.items.length + " 项待处理", closed.size ? closed.size + " 项已解决" : ""];
    $("evidence-summary").textContent = ["最新一轮", counts, ...stats].filter(Boolean).join(" · ");
    if (follow) {
      round.replaceChildren();
      rounds.forEach((entry, i) => {
        const label = entry.role === "reviewer" ? "复审" : "检查";
        round.add(new Option("第 " + (i + 1) + " 轮" + label + " · " +
          (entry.status === "pass" ? "通过" : "退回"), String(i)));
      });
      round.value = String(rounds.length - 1);
      selected = last.items.length ? "issues" : report?.total ? "cases" : "rules";
    }
    renderRound();
  }

  function reset() {
    job = null;
    stamp = "";
    rounds = [];
    showApproval(null);
    evidence.hidden = true;
    evidence.open = false;
    content.replaceChildren();
  }
  return {payload, checkForm, render, reset, setSample(value) { sample = value; },
    clear() { ++importId; options.open = false; }};
}
