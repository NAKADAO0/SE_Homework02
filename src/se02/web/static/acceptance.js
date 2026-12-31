"use strict";

function createCaseEditor({$, el, entry, changed, busy, showError, focusEvidence}) {
  const panel = $("case-editor");
  const spec = $("case-spec");
  const active = () => Boolean(spec.value.trim());
  const reasons = {
    matched:"通过", mismatch:"返回值或类型不符", mutation:"修改了输入", alias:"复用了输入列表",
    runtime:"求值出错", unsupported:"超出支持范围", syntax:"语法错误", limit:"超过求值上限",
  };
  const labels = {passed:"功能验收通过", failed:"功能验收未通过", blocked:"暂无法验收"};
  const colors = {passed:"pass", failed:"fail", blocked:"manual"};
  let generation = 0;

  function open(visible) {
    panel.hidden = !visible;
    $("open-cases").setAttribute("aria-expanded", String(visible));
  }

  function set(raw) {
    ++generation;
    spec.value = raw;
    $("case-file").value = "";
    open(false);
  }

  function edit(raw) {
    set(raw);
    open(true);
    showError();
    changed();
  }

  function summary() {
    if (!active()) return "";
    try {
      const suite = JSON.parse(spec.value);
      if (typeof suite.function === "string" && Array.isArray(suite.cases)) {
        return suite.function.slice(0, 20) + " · " + suite.cases.length;
      }
    } catch { /* The server validates the original text, including duplicate fields. */ }
    return "待检查";
  }

  function update(run, mode) {
    $("sample-cases").hidden = mode !== "demo";
    $("case-count").textContent = summary();
    $("case-count").hidden = !active();
    document.querySelector("[data-pane=behavior]").hidden = !run?.has_acceptance;
    const badge = $("behavior-status");
    badge.hidden = !run || ["pending", "running"].includes(run.status);
    const item = run?.versions.length ? run.behavior[run.versions.length-1] : null;
    badge.className = "tag " + (item ? colors[item.status] : "");
    badge.textContent = item
      ? "v" + run.versions.length + " · " + labels[item.status] + " " + item.passed + "/" + item.total
      : "功能未验证";
  }

  function detail(run, version) {
    const item = run.behavior[version - 1];
    if (!item) {
      entry("等待独立功能验收").append(el("p","minor",
        run.error ? "此版本没有可核验的结果。" : "审查完成后，将在本机按同一组输入逐条核对。"));
      return;
    }
    const header = entry("v" + version + " · " + item.function,
      item.passed + "/" + item.total + " 通过", colors[item.status]);
    const original = item.reviewer_verdict === "pass" ? "原审查通过" : "原审查退回";
    header.append(el("p","minor", original + " · " + labels[item.status] + " · 本机受限求值"));
    for (const hint of item.guidance ?? []) {
      const row = el("p", "case-guidance");
      const link = el("button", "branch-line", "第 " + hint.line + " 行");
      link.type = "button";
      link.onclick = () => focusEvidence(version, hint.line);
      row.append("建议检查 ", link, " " + hint.message);
      header.append(row);
    }
    const review = el("details");
    review.append(el("summary","","查看原审查意见"), el("p","",item.reviewer_summary));
    header.append(review);
    const tests = [...item.cases].sort((a,b) => Number(a.status === "passed") - Number(b.status === "passed"));
    for (const test of tests) {
      const tag = test.status === "passed" ? "pass" : test.status === "blocked" ? "manual" : "fail";
      const card = entry(test.id, reasons[test.reason], tag);
      card.classList.add("test-result");
      const data = el("dl");
      const args = test.args.map(arg => JSON.stringify(arg)).join(", ");
      for (const [label, value] of [["输入", item.function + "(" + args + ")"],
               ["期望", JSON.stringify(test.expected)], ["实际", test.actual_json ?? "无可用结果"]]) {
        data.append(el("dt","",label), el("dd","",value));
      }
      card.append(data);
    }
  }

  $("open-cases").onclick = () => open(panel.hidden);
  $("clear-cases").onclick = () => edit("");
  $("sample-cases").onclick = () => edit(JSON.stringify({
    function:"total", preserve_args:true,
    cases:[{id:"empty",args:[[]],expected:0}, {id:"mixed",args:[[4,-5,2]],expected:1},
           {id:"negative",args:[[-7,-1]],expected:-8}, {id:"zero",args:[[0]],expected:0}],
  },null,2));
  spec.oninput = () => { ++generation; showError(); changed(); };
  $("import-cases").onclick = () => $("case-file").click();
  $("case-file").onchange = async event => {
    const file = event.target.files[0];
    const current = ++generation;
    if (!file) return;
    event.target.value = "";
    try {
      if (!file.size || file.size > 16384) throw new Error();
      const raw = new TextDecoder("utf-8",{fatal:true}).decode(await file.arrayBuffer());
      if (!raw.trim()) throw new Error();
      if (current === generation && !busy()) edit(raw);
    } catch {
      if (current === generation) showError("请导入不超过 16 KiB 的 UTF-8 JSON 用例文件。");
    }
  };
  return {active, raw: () => spec.value, update, detail, set};
}
