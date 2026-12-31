"use strict";

// Branches attach only to the reviewer. Keyboard, touch and drag edit the same graph.
function createReviewBranches({mutate, tell}) {
  const panel = document.getElementById("review-branches");
  const controls = document.getElementById("branch-controls");
  const hint = document.getElementById("branch-hint");
  const board = document.getElementById("flow-map");
  let dragging = null;

  function choose(role, enabled) {
    mutate(graph => {
      const names = new Set(graph.parallel_agents || []);
      if (enabled && names.size >= 4 && !names.has(role)) {
        tell("每轮最多可接入四个核对角色。");
        return;
      }
      if (enabled) names.add(role);
      else names.delete(role);
      if (names.size) graph.parallel_agents = [...names];
      else delete graph.parallel_agents;
    }, {node:"reviewer"});
  }

  function sync(graph, agents, readonly) {
    dragging = null;
    const selected = graph.parallel_agents || [];
    const connected = graph.nodes.some(n => n.id === "reviewer");
    panel.hidden = !connected || !agents.length || (readonly && !selected.length);
    controls.replaceChildren();
    const text = readonly ? "各角色读取同一版源码，核对结果一起进入分流。"
      : "点击启用，或将角色拖到审查节点。所有分支完成后汇总。";
    hint.textContent = text;
    for (const agent of agents) {
      const active = selected.includes(agent.role);
      if (readonly && !active) continue;
      const button = document.createElement("button");
      button.type = "button";
      button.dataset.branch = agent.role;
      button.setAttribute("aria-pressed", String(active));
      button.setAttribute("aria-description", agent.description);
      button.title = agent.description;
      button.textContent = agent.label;
      button.disabled = readonly;
      button.draggable = !readonly && !active;
      button.onfocus = button.onmouseenter = () => { hint.textContent = agent.description; };
      button.onblur = button.onmouseleave = () => { hint.textContent = text; };
      button.onclick = () => {
        choose(agent.role, !active);
        controls.querySelector('[data-branch="'+agent.role+'"]')?.focus({preventScroll:true});
      };
      button.ondragstart = event => {
        dragging = agent.role;
        event.dataTransfer.effectAllowed = "copy";
        event.dataTransfer.setData("text/plain", agent.role);
        board.classList.add("attach-reviewer");
      };
      button.ondragend = stop;
      controls.append(button);
    }
  }

  function stop() {
    dragging = null;
    board.classList.remove("attach-reviewer");
  }
  board.addEventListener("dragover", event => {
    if (dragging && event.target.closest('[data-node="reviewer"]')) {
      event.preventDefault();
      event.dataTransfer.dropEffect = "copy";
    }
  });
  board.addEventListener("drop", event => {
    if (!dragging || !event.target.closest('[data-node="reviewer"]')) return;
    event.preventDefault();
    const role = dragging;
    stop();
    choose(role, true);
  });
  return {sync};
}

function renderReviewBranches(run, version, {el, entry, focusEvidence}) {
  const panel = run.panels?.find(item => item.version === version);
  if (!panel) {
    entry("并行核对").append(el("p","minor","本版尚无完整的并行核对结果。"));
    return;
  }
  const time = ms => ms < .1 ? "<0.1 ms" : ms < 1000 ? ms.toFixed(1)+" ms" : (ms/1000).toFixed(2)+" s";
  const labels = {pass:"通过", passed:"通过", fail:"退回", failed:"不符", blocked:"受阻", observed:"已核对"};
  const intro = entry("v"+version+" · "+panel.branches.length+" 路核对",
    panel.verdict === "pass" ? "通过" : "退回", panel.verdict);
  intro.append(el("p", "minor", (panel.reused ? "复用原记录，原耗时 " : "本轮并行耗时 ")+time(panel.elapsed_ms)+
    "。各行共用同一时间轴，点击行号定位源码。"));
  for (const item of panel.branches) {
    const bad = ["fail", "failed", "blocked"].includes(item.status);
    const block = entry(item.label, labels[item.status], bad ? "fail" : "pass");
    block.classList.add("review-branch");
    block.firstElementChild.append(el("small", "", time(item.elapsed_ms)));
    const track = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    track.setAttribute("aria-hidden", "true");
    track.setAttribute("width", "100%");
    track.setAttribute("height", "6");
    const line = document.createElementNS(track.namespaceURI, "line");
    const scale = 100 / Math.max(panel.elapsed_ms, .0001);
    line.setAttribute("x1", item.start_ms*scale+"%");
    line.setAttribute("x2", Math.min(100,(item.start_ms+item.elapsed_ms)*scale)+"%");
    line.setAttribute("y1","3");
    line.setAttribute("y2","3");
    line.setAttribute("class", bad ? "rejected" : "ok");
    track.append(line);
    block.append(track, el("p","",item.summary));
    if (item.lines.length) {
      const links = el("div", "branch-lines");
      for (const lineNumber of item.lines) {
        const link = el("button","branch-line","第 "+lineNumber+" 行");
        link.type = "button";
        link.onclick = () => focusEvidence(version, lineNumber);
        links.append(link);
      }
      block.append(links);
    }
  }
}
