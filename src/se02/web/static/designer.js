"use strict";

// Keep the editor draft separate from the plan attached to a running job.
function createDesigner({request, apply}) {
  const get = id => document.getElementById(id);
  const dialog = get("designer"), map = get("flow-map");
  const width = 170, height = 88;
  const names = { start:"开始", analyst:"需求分析", coder:"编码", upload:"载入源码",
    reviewer:"审查", router:"条件分流", fixer:"修复", done:"交付", manual:"人工处理" };
  const hints = { start:"接收任务", analyst:"制定验收用例", coder:"生成初稿", upload:"保留原始文件",
    reviewer:"逐项核对", router:"按规则选择", fixer:"按意见修改", done:"提供终稿下载", manual:"保留审查意见" };
  const descriptions = {
    start:"任务从这里进入流程。右侧的输出可连到需求分析或初稿来源。",
    analyst:"只读取需求，给出 2 至 6 个验收用例。放到编码后，可补充新要求再审查。",
    coder:"根据初始需求生成 v1。先做需求分析时，编码也能参考验收用例。",
    upload:"保留上传原稿，跳过初稿生成。可接入独立验收，修复后生成新版本。",
    reviewer:"通过走绿色出口，退回走橙色出口。修复后的代码必须回到这里复审。",
    fixer:"根据审查问题生成下一版源码，再交审查角色复核。",
    router:"退回后读取本轮报告和剩余额度，再选择修复或转人工。修改右侧规则即可改变决策。",
    done:"只有通过审查的版本才能到达这里并下载。",
    manual:"保留未通过的版本与审查意见，停止后续请求。",
  };
  const rules = {always:"退回即修复", major:"主要或严重问题", blocker:"仅严重问题",
                 unmet:"用例未满足", progress:"重复问题转人工", ask:"人工确认"};
  const ruleText = {
    always:"只要有剩余额度，就交给修复角色。",
    major:"出现主要或严重问题时才修复，其余情况转人工。",
    blocker:"只有严重问题触发修复。主要问题和建议转人工。",
    unmet:"至少一条用例未满足或被阻断时才修复，需要需求分析节点。",
    progress:"优先比较独立验收。失败减少或同等程度的失败发生变化时继续，停滞或退步转人工。没有失败用例时比较问题编号。",
    ask:"每次退回都由你选择下一步。等待 5 分钟没有操作会转人工，不再请求模型。",
  };
  const icons = {
    start:"M8 5L19 12 8 19Z", analyst:"M6 4h12v16H6z M9 9h6m-6 4h5m-5 4h3",
    coder:"m7 7-5 5 5 5m10-10 5 5-5 5m-3-13-4 16",
    upload:"M5 4h10l4 4v12H5z M12 17V9m-3 3 3-3 3 3",
    reviewer:"M17 10a7 7 0 1 1-14 0 7 7 0 0 1 14 0zm-2 5 6 6M7 10l2 2 4-4",
    router:"M4 5h4q4 0 4 5v4q0 5 4 5h4M4 19h4q4 0 4-5v-4q0-5 4-5h4m-3-3 3 3-3 3m0 8 3 3-3 3",
    fixer:"M15 5a5 5 0 0 0-5 6l-7 7 3 3 7-7a5 5 0 0 0 6-6l-3 3-3-3 3-3z",
    done:"M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0zm-13 0 3 3 5-6",
    manual:"M16 8a4 4 0 1 1-8 0 4 4 0 1 1 8 0zM4 20a8 6 0 0 1 16 0",
  };
  const labels = {pass:"通过", fail:"退回", repair:"修复", manual:"转人工", next:"下一步"};
  const base = ["start","done","manual"];
  const colors = {plain:"#809b9a",success:"#168369",reject:"#bb7026",loop:"#4a67bc",manual:"#818691"};
  let draft, checked, source, previewKey = 0, selected, wire, drag, scale = 1;
  let undo = [], redo = [], readonly = false, historyRun, notice, actionId = 0, restoreFocus;
  const branches = createReviewBranches({mutate,tell});
  let catalog = [];
  const copy = obj => structuredClone(obj);
  const byId = id => draft.nodes.find(n => n.id === id);
  const linkId = edge => edge.source + "." + edge.port;
  const nameOf = key => names[key] || key;
  const selectedOrder = graph => {
    const order = [];
    let cursor = "start";
    for (let i=0; i<2; ++i) {
      cursor = graph.edges.find(e => e.source === cursor && e.port === "next")?.target;
      if (!["coder","upload","analyst"].includes(cursor)) break;
      order.push(cursor);
    }
    return order;
  };
  function describe(graph) {
    const first = selectedOrder(graph).map(nameOf);
    const rule = graph.max_repairs ? rules[graph.rule] + " · 最多 " + graph.max_repairs + " 次" : "只审查";
    const extra = graph.parallel_agents?.length || 0;
    return first.concat(extra ? "审查 + "+extra+" 路并行核对" : "审查").join(" → ") + "　·　" + rule;
  }
  function svg(tag, attributes = {}, text) {
    const n = document.createElementNS("http://www.w3.org/2000/svg",tag);
    for (const [k,v] of Object.entries(attributes)) n.setAttribute(k, v);
    if (text !== undefined) n.textContent = text;
    return n;
  }
  function inside(e) {
    return new DOMPoint(e.clientX, e.clientY).matrixTransform(map.getScreenCTM().inverse());
  }
  function tell(message) {
    const banner = get("designer-toast");
    clearTimeout(notice);
    banner.textContent = message;
    banner.hidden = false;
    notice = setTimeout(() => { banner.hidden = true; }, 3400);
  }
  function markDefs() {
    const defs = map.querySelector("defs");
    for (const [kind,color] of Object.entries({...colors, selected:"#13554f"})) {
      const marker = svg("marker",{id:"arrow-"+kind,viewBox:"0 0 10 10",refX:9,refY:5,
        markerWidth:6,markerHeight:6,orient:"auto-start-reverse"});
      marker.append(svg("path",{d:"M0 0 10 5 0 10Z",fill:color}));
      defs.append(marker);
    }
  }
  markDefs();

  function outputs(id) {
    if (id === "reviewer") return ["pass","fail"];
    if (id === "router") return ["repair","manual"];
    return ["done","manual"].includes(id) ? [] : ["next"];
  }
  function anchor(n, port, incoming = false, from = "") {
    let cx = n.x + width/2, cy = n.y + height/2;
    if (incoming) {
      if (n.id === "router") return [cx,n.y,0,-1];
      if (n.id === "fixer") return [n.x+width,cy,1,0];
      if (n.id === "reviewer" && from === "fixer") return [n.x+36,n.y+height,0,1];
      return [n.x,cy,-1,0];
    }
    if (port === "fail") return [cx,n.y+height,0,1];
    if (port === "repair") return [n.x,cy,-1,0];
    if (n.id === "fixer") return [cx,n.y,0,-1];
    return [n.x+width,cy,1,0];
  }
  function path(a,b) {
    const [x,y,dx,dy] = a, [u,v,du,dv] = b;
    const k = Math.max(12, Math.min(175, Math.hypot(x-u,y-v)*.45));
    return "M"+x+" "+y+" C"+(x+k*dx)+" "+(y+k*dy)+" "+(u+k*du)+" "+(v+k*dv)+" "+u+" "+v;
  }
  function linkKind(edge) {
    return ({pass:"success",fail:"reject",repair:"loop",manual:"manual"})[edge.port]
      || (edge.source === "fixer" ? "loop" : "plain");
  }
  function history() {
    const used = new Set(), taken = new Set(), visits = {}, routeRows = [];
    let current, last, failed;
    function arrive(id) {
      if (last) {
        const edge = draft.edges.find(e => e.source === last && e.target === id);
        if (edge) taken.add(linkId(edge));
      }
      used.add(id);
      visits[id] = (visits[id] || 0) + 1;
      last = id;
    }
    if (historyRun) {
      arrive("start");
      for (const event of historyRun.events) {
        if (event.phase === "node" && event.status === "running") {
          current = event.node.startsWith("review_") ? "reviewer" :
                    event.node.startsWith("repair_") ? "fixer" : event.node;
          arrive(current);
        }
        if (event.phase === "node" && event.status === "failed") {
          failed = current;
        }
        if (event.phase === "route") {
          const target = event.decision.target;
          if (target !== "done" && byId("router")) arrive("router");
          if (target !== "fixer") arrive(target);
          routeRows.push("v" + event.artifact_version + " · " + event.detail);
        }
      }
      if (historyRun.pending_decision) {
        arrive("router");
        current = "router";
      }
      if (!["running","pending"].includes(historyRun.status)) current = null;
    }
    return {used, taken, visits, routeRows, current, failed};
  }
  function drawLinks(trace) {
    const layer = get("flow-links");
    layer.replaceChildren();
    for (const edge of draft.edges) {
      const a = byId(edge.source), b = byId(edge.target);
      if (!a || !b) continue;
      const key = linkId(edge), kind = linkKind(edge);
      const picked = selected?.edge === key;
      const used = trace.taken.has(key);
      const line = svg("g",{"data-edge":key, class:"connection-line "+kind+(picked?" picked":"")+(used?" taken":""),
        tabindex: readonly ? -1 : 0,role:"button","aria-label":names[a.id]+" "+labels[edge.port]+"至"+names[b.id]});
      const start = anchor(a,edge.port), end = anchor(b,null,true,a.id);
      // Leave space for the input port at the arrowhead.
      end[0] += end[2] * 8; end[1] += end[3] * 8;
      const d = path(start,end);
      const linePath = svg("path",{d, class:"edge",stroke:colors[kind],
        "marker-end":"url(#arrow-"+(picked?"selected":kind)+")"});
      line.append(linePath,svg("path",{d,class:"hit"}));
      layer.append(line);
      if (kind !== "plain" && linePath.getTotalLength() > 84) {
        const center = linePath.getPointAtLength(linePath.getTotalLength()*.5);
        const label = edge.source === "fixer" ? "复审" : labels[edge.port];
        const w = label.length*15+18;
        const pill = svg("g",{transform:"translate("+center.x+" "+center.y+")",class:"wire-title"});
        pill.append(svg("rect",{x:-w/2,y:-13,width:w,height:26,rx:9}),
          svg("text",{y:5,fill:colors[kind],"text-anchor":"middle"},label));
        line.append(pill);
      }
    }
  }
  function dot(n, port, incoming, from = "") {
    const [x,y] = anchor(n,port,incoming,from);
    const key = n.id+"."+port;
    const slot = svg("g",{transform:"translate("+(x-n.x)+" "+(y-n.y)+")",
      class:"port"+(incoming?" in":" out")+(wire?.key===key?" chosen":""),
      tabindex:readonly?-1:0,role:"button","aria-label":names[n.id]+(incoming?" 输入":" 输出 "+labels[port])});
    if (incoming) slot.setAttribute(from ? "data-return" : "data-in",n.id);
    else slot.setAttribute("data-out",key);
    slot.append(svg("circle",{r:14,class:"hit"}),svg("circle",{r:6,class:"pin"}));
    return slot;
  }
  function paint() {
    const trace = history();
    drawLinks(trace);
    get("flow-nodes").replaceChildren();
    for (const n of draft.nodes) {
      const group = svg("g",{"data-node":n.id,transform:"translate("+n.x+" "+n.y+")",
        class:"graph-node "+n.id+(selected?.node===n.id?" picked":"")+(trace.used.has(n.id)?" visited":"")
            +(trace.current===n.id?" active":"")+(trace.failed===n.id?" interrupted":""),
        tabindex:readonly?-1:0,role:"button","aria-label":names[n.id]});
      const detail = n.id==="router" ? rules[draft.rule] :
        n.id==="reviewer" && draft.parallel_agents?.length ? "并行 +"+draft.parallel_agents.length+" 路" : hints[n.id];
      const icon = svg("g",{transform:"translate(21 31)"});
      icon.append(svg("rect",{class:"icon-pad",x:-7,y:-7,width:38,height:38,rx:11}),
                  svg("path",{d:icons[n.id],class:"role-icon"}));
      group.append(svg("rect",{width,height,rx:16,class:"node-box"}),icon,
        svg("text",{x:61,y:39,class:"node-title"},names[n.id]),
        svg("text",{x:61,y:62,class:"node-sub"},detail));
      if (trace.used.has(n.id)) {
        const label = trace.failed===n.id ? "!" : trace.current===n.id ? "…"
          : trace.visits[n.id]>1 ? "×"+trace.visits[n.id] : "✓";
        group.append(svg("circle",{cx:width-11,cy:5,r:13,class:"visited-dot"}),
                     svg("text",{x:width-11,y:10,"text-anchor":"middle",class:"visited-check"},label));
      }
      if (n.id!=="start") group.append(dot(n,null,true));
      if (n.id==="reviewer" && byId("fixer")) group.append(dot(n,null,true,"fixer"));
      for (const port of outputs(n.id)) group.append(dot(n,port,false));
      get("flow-nodes").append(group);
    }
    if (readonly) {
      const rows = get("run-branches");
      rows.replaceChildren();
      for (const caption of trace.routeRows) {
        const p = document.createElement("p");
        p.textContent = caption;
        rows.append(p);
      }
    }
  }

  function select(item) {
    selected = item;
    const id = item?.node;
    const edge = draft.edges.find(e => linkId(e) === item?.edge);
    get("selection-title").textContent = id ? names[id] : edge ? "已选中连线" : "编辑画布";
    get("selection-text").textContent = id ? descriptions[id] : edge
      ? names[edge.source]+" · "+labels[edge.port]+" → "+names[edge.target]
      : "拖动节点调整位置。拖到另一个初稿或分析节点可交换顺序。点击输出圆点，再点击目标节点即可连线。";
    get("delete-node").hidden = !id || base.includes(id);
    get("delete-link").hidden = !edge;
    if (wire) {
      get("selection-title").textContent = "正在连线";
      get("selection-text").textContent = names[wire.source]+" · "+labels[wire.port]+"。请选择输入圆点或目标节点，按 Esc 取消。";
    }
  }
  function library() {
    const shelf = get("palette");
    shelf.replaceChildren();
    for (const id of ["analyst",source,"reviewer","router","fixer"]) {
      const button = document.createElement("button");
      button.type = "button";
      button.dataset.add = id;
      button.disabled = Boolean(byId(id));
      button.setAttribute("aria-label","添加"+names[id]);
      button.title = button.disabled ? "已在画布中" : "点击添加或拖到画布中";
      const logo = svg("svg",{viewBox:"0 0 24 24","aria-hidden":"true"});
      logo.append(svg("path",{d:icons[id]}));
      button.append(logo,names[id],button.disabled?"✓":"＋");
      button.onclick = event => {
        if (event.detail === 0 || !event.currentTarget.dataset.moved) addNode(id);
        delete event.currentTarget.dataset.moved;
      };
      button.onpointerdown = event => {
        if (!event.isPrimary || event.button!==0) return;
        delete button.dataset.moved;
        drag = {add:id, pointer:event.pointerId, x:event.clientX, y:event.clientY};
        button.setPointerCapture(event.pointerId);
      };
      shelf.append(button);
    }
    get("palette-hint").textContent = [...shelf.children].every(b=>b.disabled)
      ? "节点已全部加入" : "拖入或点击添加";
  }
  function cancelWire() {
    wire = null;
    get("wire").setAttribute("visibility","hidden");
    map.classList.remove("connecting");
  }
  function setZoom(value) {
    scale = Math.max(.25, Math.min(1.7,value));
    map.style.width = (1220*scale)+"px";
    map.style.height = (610*scale)+"px";
    get("zoom-fit").textContent = Math.round(100*scale)+"%";
  }
  function fit() {
    const frame = get("viewport");
    const fixed = [".designer-top", ".studio-toolbar", ".studio-palette", ".canvas-key",
                   "#designer-foot", "#review-branches"]
      .reduce((height, selector) => height + dialog.querySelector(selector).offsetHeight, 0);
    const available = window.innerHeight * .94 - fixed - 8;
    const space = window.innerWidth > 970 ? available : window.innerHeight * .48;
    setZoom(Math.max(.60, Math.min(frame.clientWidth/1220,space/610)));
    frame.scrollTo(0,0);
  }
  function sync() {
    get("undo-flow").disabled = !undo.length;
    get("redo-flow").disabled = !redo.length;
    get("swap-order").disabled = !byId("analyst") || !byId(source);
    get("flow-limit").value = String(draft.max_repairs);
    get("flow-limit").disabled = readonly;
    get("flow-rule").value = draft.rule;
    get("flow-rule").disabled = readonly || !draft.max_repairs;
    get("rule-caption").textContent = draft.max_repairs
      ? ruleText[draft.rule]+" 额度用完后转人工。" : "第一次退回就转人工处理，不能下载未通过的终稿。";
    get("apply-flow").disabled = get("store-flow").disabled = get("export-flow").disabled = !checked;
    if (!readonly) library();
    branches.sync(draft,catalog,readonly);
    select(selected);
    paint();
  }
  function verdict(ok,text) {
    get("flow-verdict").textContent = text;
    get("flow-verdict").className = ok ? "valid" : "invalid";
  }
  function ready(plan) {
    checked = plan;
    get("apply-flow").disabled = get("store-flow").disabled = get("export-flow").disabled = false;
    get("layout-flow").disabled = false;
    verdict(true,describe(plan.graph));
    const extra = "同一流程在线最多调用 "+plan.max_calls+" 次角色，网络重试另计。";
    get("flow-help").textContent = readonly
      ? "高亮显示实际经过的节点与分支，角标标出重复访问次数。"
      : (plan.can_amend ? "在线需求可在初稿后加入补充要求。" : "图中仅保存节点、位置、连线与规则。")+extra;
  }
  function invalidate(message) {
    checked = null;
    get("apply-flow").disabled = get("store-flow").disabled = get("export-flow").disabled = true;
    get("flow-verdict").textContent = message;
    get("flow-verdict").className = "";
    return ++previewKey;
  }
  async function validate() {
    const key = invalidate("正在校验…");
    try {
      const result = await request("/api/plan",{graph:draft});
      if (key===previewKey && dialog.open) ready(result);
    } catch (error) {
      if (key!==previewKey || !dialog.open) return;
      verdict(false,error.message);
      get("flow-help").textContent = "修正连线后才能应用。可以撤销上一步或使用模板。";
    }
  }
  function replaceDraft(graph, {item=null, remember=true}={}) {
    ++actionId;
    cancelWire();
    if (remember) {
      undo.push(copy(draft));
      if (undo.length > 50) undo.shift();
      redo = [];
    }
    draft = copy(graph);
    checked = null;
    selected = item;
    get("preset").value = "custom";
    sync();
    validate();
  }
  function mutate(fn,item=null) {
    const candidate = copy(draft);
    fn(candidate);
    replaceDraft(candidate,{item});
  }
  function reverse(from,to) {
    if (!from.length) return;
    to.push(copy(draft));
    replaceDraft(from.pop(),{remember:false});
  }
  function connect(graph, src, port, target) {
    graph.edges = graph.edges.filter(edge => edge.source!==src || edge.port!==port);
    graph.edges.push({source:src,port,target});
  }
  function dropNodes(graph,ids) {
    graph.nodes = graph.nodes.filter(n => !ids.includes(n.id));
    graph.edges = graph.edges.filter(e => !ids.includes(e.source) && !ids.includes(e.target));
  }
  function introPath(graph,order) {
    const ids = ["start",...order,"reviewer"];
    for (let i=1;i<ids.length;i++) connect(graph,ids[i-1],"next",ids[i]);
  }
  function pair(graph,limit) {
    graph.max_repairs = limit;
    if (!limit) {
      graph.rule = "always";
      dropNodes(graph,["fixer","router"]);
      if (byId("reviewer")) connect(graph,"reviewer","fail","manual");
      return;
    }
    if (!byId("router")) graph.nodes.push({id:"router",x:662,y:346});
    if (!byId("fixer")) graph.nodes.push({id:"fixer",x:336,y:346});
    if (byId("reviewer")) {
      connect(graph,"reviewer","fail","router");
      connect(graph,"fixer","next","reviewer");
    }
    connect(graph,"router","repair","fixer");
    connect(graph,"router","manual","manual");
  }
  function snap(value,max) {
    return Math.max(0, Math.min(max,Math.round(value/4)*4));
  }
  function addNode(id, pos) {
    if (byId(id)) return;
    if (pos && draft.nodes.some(n => Math.abs(n.x+width/2-pos.x)<74 && Math.abs(n.y+height/2-pos.y)<40)) {
      tell("这里已有节点，请拖到画布空白处。");
      return;
    }
    const defaults = {analyst:[228,96], coder:[444,96], upload:[444,96], reviewer:[664,96],
                      router:[664,348],fixer:[336,348]};
    const [x,y] = pos ? [snap(pos.x-width/2,1032),snap(pos.y-height/2,512)] : defaults[id];
    mutate(graph => {
      graph.nodes.push({id,x,y});
      const has = key=>graph.nodes.some(n => n.id===key);
      if (id==="analyst" && has(source) && !pos && Math.abs(byId(source).x-x)<width) {
        graph.nodes.find(n=>n.id===source).x=444;
      }
      if ([source,"analyst","reviewer"].includes(id)) {
        const first = graph.nodes.filter(n => n.id===source || n.id==="analyst").sort((a,b)=>a.x-b.x);
        if (has("reviewer")) introPath(graph,first.map(n=>n.id));
        else if (first.length) {
          connect(graph,"start","next",first[0].id);
          if (first.length===2) connect(graph,first[0].id,"next",first[1].id);
        }
      }
      if (id==="fixer" || id==="router") graph.max_repairs ||= 1;
      if (has("reviewer")) {
        connect(graph,"reviewer","pass","done");
        connect(graph,"reviewer","fail",has("router")?"router":"manual");
        if (has("fixer")) connect(graph,"fixer","next","reviewer");
      }
      if (has("router")) {
        connect(graph,"router","manual","manual");
        if (has("fixer")) connect(graph,"router","repair","fixer");
      }
    },{node:id});
  }
  function swap() {
    if (!byId(source) || !byId("analyst")) return;
    mutate(graph => {
      const a = graph.nodes.find(n => n.id==="analyst");
      const b = graph.nodes.find(n => n.id===source);
      [a.x,b.x] = [b.x,a.x];
      [a.y,b.y] = [b.y,a.y];
      for (const edge of graph.edges) {
        for (const k of ["source","target"]) {
          if (edge[k]===source) edge[k]="analyst";
          else if (edge[k]==="analyst") edge[k]=source;
        }
      }
    });
  }
  function remove() {
    if (readonly || !selected) return;
    if (selected.edge) {
      mutate(graph => {graph.edges = graph.edges.filter(e=>linkId(e)!==selected.edge);});
    } else if (selected.node && !base.includes(selected.node)) {
      const id = selected.node;
      mutate(graph => {
        if (id==="fixer" || id==="router") pair(graph,0);
        else {
          dropNodes(graph,[id]);
          if (id==="analyst") {
            if (graph.rule==="unmet") graph.rule="always";
            if (byId(source) && byId("reviewer")) introPath(graph,[source]);
          }
        }
      });
    }
  }
  function beginLink(key) {
    const [id,port] = key.split(".");
    wire = {key,source:id,port};
    map.classList.add("connecting");
    select(null);
    paint();
  }
  function endLink(id) {
    if (!wire) return;
    if (wire.source===id || id==="start") {
      tell("不能连接到自身或开始节点。");
      return;
    }
    mutate(graph=>connect(graph,wire.source,wire.port,id),{edge:wire.key});
  }

  function press(target,event) {
    if (readonly) return;
    if (event) get("viewport").focus({preventScroll:true});
    const out = target.closest("[data-out]");
    const tile = target.closest("[data-node]");
    const line = target.closest("[data-edge]");
    if (out) {
      beginLink(out.dataset.out);
      if (event) drag = {wire:true,x:event.clientX,y:event.clientY,pointer:event.pointerId};
    } else if (tile && wire) {
      endLink(tile.dataset.node);
    } else {
      cancelWire();
      if (tile) {
        const node = byId(tile.dataset.node);
        select({node:node.id});
        if (event) {
          const start = inside(event);
          drag = {node:node.id,dx:start.x-node.x,dy:start.y-node.y,
                  pointer:event.pointerId,x:event.clientX,y:event.clientY};
        }
      } else select(line ? {edge:line.dataset.edge} : null);
      paint();
    }
  }
  map.addEventListener("pointerdown",event => {
    if (readonly || !event.isPrimary || event.button!==0 || !event.target.closest("[data-node],[data-edge]")) return;
    event.preventDefault();
    map.setPointerCapture(event.pointerId);
    press(event.target,event);
  });
  get("board").addEventListener("click",()=> {
    if (!readonly && !drag) {cancelWire();select(null);paint();}
  });
  dialog.addEventListener("pointermove",e=>{
    if (!drag || drag.pointer!==e.pointerId) return;
    if (Math.hypot(e.clientX-drag.x,e.clientY-drag.y)<4 && !drag.moved) return;
    drag.moved = true;
    const pos = inside(e);
    if (drag.wire && wire) {
      get("wire").setAttribute("d",path(anchor(byId(wire.source),wire.port),[pos.x,pos.y,-1,0]));
      get("wire").setAttribute("visibility","visible");
    } else if (drag.node) {
      const node = byId(drag.node), original = {x:node.x,y:node.y};
      node.x = snap(pos.x-drag.dx,1032);
      node.y = snap(pos.y-drag.dy,512);
      drag.position = {x:node.x,y:node.y};
      const elem = map.querySelector('[data-node="'+drag.node+'"]');
      elem.setAttribute("transform","translate("+node.x+" "+node.y+")");
      elem.classList.add("moving");
      elem.parentNode.append(elem);
      drawLinks(history());
      Object.assign(node,original);
    } else {
      const b = get("palette").querySelector('[data-add="'+drag.add+'"]');
      b.dataset.moved="1";
      if (!drag.ghost) {
        drag.ghost = document.createElement("span");
        drag.ghost.textContent = names[drag.add];
        drag.ghost.className = "palette-ghost";
        dialog.append(drag.ghost);
      }
      drag.ghost.style.left = (e.clientX-40)+"px";
      drag.ghost.style.top = (e.clientY-20)+"px";
    }
  });
  function abortDrag() {
    drag?.ghost?.remove();
    drag = null;
    cancelWire();
    select(null);
    paint();
  }
  dialog.addEventListener("pointercancel",abortDrag);
  dialog.addEventListener("pointerup",e=>{
    if (!drag || drag.pointer!==e.pointerId) return;
    const item = drag;
    drag = null;
    item.ghost?.remove();
    if (!item.moved) return;
    const pos = inside(e);
    if (item.add) {
      if (pos.x>=0 && pos.x<=1220 && pos.y>=0 && pos.y<=610) addNode(item.add,pos);
      return;
    }
    if (item.wire) {
      const hit = document.elementFromPoint(e.clientX,e.clientY)?.closest("[data-node]");
      if (hit && wire) endLink(hit.dataset.node);
      else abortDrag();
      get("wire").setAttribute("visibility","hidden");
    } else if (item.position) {
      const other = byId(item.node==="analyst" ? source : "analyst");
      if (other && [source,"analyst"].includes(item.node) && Math.abs(other.x-item.position.x)<58
          && Math.abs(other.y-item.position.y)<38) {
        swap();
        tell("已交换需求分析与初稿顺序。");
      } else if (draft.nodes.some(n => n.id!==item.node && Math.abs(n.x-item.position.x)<140
          && Math.abs(n.y-item.position.y)<76)) {
        paint();
        tell("两个节点重叠了，已恢复原位置。");
      } else {
        mutate(graph=>Object.assign(graph.nodes.find(n=>n.id===item.node),item.position),{node:item.node});
      }
    }
  });
  dialog.addEventListener("cancel",event=>{
    if (wire || drag) {event.preventDefault();abortDrag();}
  });
  dialog.addEventListener("keydown",event=>{
    if (readonly || ["INPUT","SELECT","TEXTAREA"].includes(event.target.tagName)) return;
    const target = event.target;
    const node = target.closest("[data-node]");
    const key = event.key.toLowerCase();
    if (["delete","backspace"].includes(key) && selected) {
      event.preventDefault();remove();
    } else if ((event.ctrlKey || event.metaKey) && ["z","y"].includes(key)) {
      event.preventDefault();
      if (key==="y" || event.shiftKey) reverse(redo,undo);
      else reverse(undo,redo);
    } else if ((key==="enter" || key===" ") && map.contains(target)) {
      event.preventDefault();
      const attr = ["data-out","data-in","data-node","data-edge"].find(k=>target.hasAttribute(k));
      const value = attr && target.getAttribute(attr);
      press(target);
      if (attr) map.querySelector("["+attr+'="'+value+'"]')?.focus();
    } else if (node && ["arrowdown","arrowup","arrowleft","arrowright"].includes(key)) {
      event.preventDefault();
      const id = node.dataset.node;
      mutate(graph=>{
        const moved = graph.nodes.find(n=>n.id===id);
        const step = event.shiftKey ? 40 : 8;
        moved.x=snap(moved.x+(key==="arrowleft"?-step:key==="arrowright"?step:0),1032);
        moved.y=snap(moved.y+(key==="arrowup"?-step:key==="arrowdown"?step:0),512);
      },{node:id});
      map.querySelector('[data-node="'+id+'"]').focus();
    }
  });
  function key() {return "FlowReview:diagram:1:"+source;}
  function entry() {return source==="upload" ? "upload" : "task";}
  function newTemplate(analyst,limit,rule="always") {
    return request("/api/plan",{template:{entry:entry(),analyst,limit,rule}});
  }
  async function loadDrawing(build, {preset="custom", imported=false}={}) {
    // The previous drawing may still be visible while the replacement is in flight.
    const id = ++actionId;
    invalidate("正在载入流程…");
    try {
      const graph = await build();
      if (id!==actionId || !dialog.open) return;
      if (drag) abortDrag();
      replaceDraft(graph);
      get("preset").value = preset;
      fit();
      if (imported) tell("流程图已载入。");
    } catch (error) {
      if (id!==actionId || !dialog.open) return;
      get("preset").value = "custom";
      tell((imported ? "导入失败，当前画布未改变。" : "加载失败。")+error.message);
      validate();
    }
  }
  function loadPreset(type) {
    if (type==="custom") {
      ++actionId;
      validate();
      return;
    }
    loadDrawing(async()=>{
      const limit = type==="review" || type==="blank" ? 0 : (draft.max_repairs||1);
      const {graph} = await newTemplate(type==="after"?"after":"before",limit,
                                        type==="gate"?"ask":"always");
      if (type==="blank") {
        graph.nodes = graph.nodes.filter(n=>base.includes(n.id));
        graph.edges = [];
      }
      return graph;
    },{preset:type});
  }
  function layout() {
    loadDrawing(async()=>{
      const graph = copy(draft);
      const first = selectedOrder(graph);
      const order = byId("analyst") ? (first[0]===source?"after":"before") : "off";
      const plan = await newTemplate(order,byId("fixer") || byId("router") ? 1 : 0);
      for (const n of graph.nodes) {
        const found = plan.graph.nodes.find(d=>d.id===n.id);
        if (found) Object.assign(n,found);
      }
      return graph;
    });
  }
  async function parseDrawing(text) {
    // Send the original text to the strict parser so duplicate fields are rejected.
    const response = await fetch("/api/plan",{method:"POST",signal:AbortSignal.timeout(8000),
      headers:{"Content-Type":"application/json","X-SE02-Request":"1"},body:'{"graph":'+text+"}"});
    const result = await response.json();
    if (!response.ok) throw new Error(result.error||"流程图无效。");
    if (result.entry!==entry()) throw new Error("初稿来源不同，请先切换到"+(result.entry==="upload"?"上传代码。":"在线需求或离线示例。"));
    return result.graph;
  }
  get("flow-file").onchange = event=>{
    const file = event.target.files[0];
    event.target.value="";
    if (!file) return;
    loadDrawing(async()=>{
      if (file.size>32768) throw new Error("流程图不能超过 32 KiB。");
      return parseDrawing(new TextDecoder("utf-8",{fatal:true}).decode(await file.arrayBuffer()));
    },{imported:true});
  };
  get("store-flow").onclick=()=>{
    if (!checked) return;
    try {
      localStorage.setItem(key(),JSON.stringify(checked.graph));
      tell("已保存在此浏览器，不含题面、源码或凭据。");
    } catch {tell("此浏览器无法保存，请导出 JSON。");}
  };
  get("restore-flow").onclick=()=>{
    try {
      const data=localStorage.getItem(key());
      if (!data) return tell("此浏览器没有保存此类流程。");
      loadDrawing(()=>parseDrawing(data),{imported:true});
    } catch (error) {tell("读取失败。"+error.message);}
  };
  get("export-flow").onclick=()=>{
    if (!checked) return;
    const url=URL.createObjectURL(new Blob([JSON.stringify(checked.graph,null,2)+"\n"],{type:"application/json"}));
    const a=document.createElement("a");
    a.href=url;
    a.download="flowreview-"+entry()+".json";
    a.click();
    setTimeout(()=>URL.revokeObjectURL(url),4000);
  };
  get("import-flow").onclick=()=>get("flow-file").click();
  get("flow-limit").onchange=e=>mutate(graph=>pair(graph,Number(e.target.value)));
  get("flow-rule").onchange=e=>mutate(graph=>{graph.rule=e.target.value;},{node:"router"});
  get("preset").onchange=e=>loadPreset(e.target.value);
  get("layout-flow").onclick=layout;
  get("undo-flow").onclick=()=>reverse(undo,redo);
  get("redo-flow").onclick=()=>reverse(redo,undo);
  get("swap-order").onclick=swap;
  get("delete-node").onclick=get("delete-link").onclick=remove;
  get("zoom-in").onclick=()=>setZoom(scale+.1);
  get("zoom-out").onclick=()=>setZoom(scale-.1);
  get("zoom-fit").onclick=fit;
  get("apply-flow").onclick=()=>{
    if (!checked || readonly || drag) return;
    apply(copy(checked));
    dialog.close();
  };
  get("close-designer").onclick=()=>dialog.close();
  dialog.addEventListener("close",()=>{
    ++previewKey;
    ++actionId;
    get("designer-toast").hidden=true;
    drag?.ghost?.remove();
    drag=null;
    cancelWire();
    restoreFocus?.focus();
  });
  window.addEventListener("resize",()=>{if (dialog.open) fit();});
  async function open({mode,graph,analyst,limit,run=null}) {
    if (dialog.open) return;
    const id=++actionId;
    source=mode==="file"?"upload":"coder";
    restoreFocus=document.activeElement;
    // Historical graphs retain their frozen labels even after a local extension is uninstalled.
    const [plan, registered] = await Promise.all([
      run && graph ? {graph} : graph ? request("/api/plan",{graph}) : newTemplate(analyst?"before":"off",limit),
      run?.plan ? {agents: run.plan.parallel_agents || []} : request("/api/agents"),
    ]);
    if (id!==actionId || dialog.open) return;
    readonly=Boolean(run);
    historyRun=run;
    catalog=registered.agents;
    draft=copy(plan.graph);
    checked=plan;
    undo=[];redo=[];
    selected=null;
    get("preset").value="custom";
    get("preset").querySelector('[value="before"]').textContent=mode==="file"?"先分析再载入":"先分析再编码";
    get("preset").querySelector('[value="after"]').textContent=mode==="file"?"先载入再分析":"先编码再补充需求";
    get("designer-title").textContent=readonly?"执行路径":"编排工作流";
    get("designer-context").textContent=({file:"上传源码",demo:"离线示例",task:"在线需求"})[mode]+
      (readonly?" · "+run.id.slice(0,7):" · 应用后由工作台启动");
    dialog.classList.toggle("readonly",readonly);
    get("apply-flow").hidden=readonly;
    get("playback-title").hidden=get("run-branches").hidden=!readonly;
    dialog.showModal();
    sync();
    ready(plan);
    fit();
  }
  function observe(run) {
    if (!dialog.open || !readonly || run?.id!==historyRun?.id) return;
    if (run.pending_decision) {
      dialog.close();
      get("gate").scrollIntoView({block:"center"});
    } else {
      historyRun=run;
      paint();
    }
  }
  return {open,observe,describe,selectedOrder};
}
