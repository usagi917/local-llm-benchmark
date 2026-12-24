"use strict";
const $ = id => document.getElementById(id);
const {runs, analysis, csv, purposes, notes} = JSON.parse($("data").textContent);
const categories = ["すべて","日本語","コーディング","JSON","RAG","推論","業務処理","エージェント"];
const palette = ["#f2a600","#ee7fac","#008a17","#6a4ce2","#ec4647"];
const colors = new Map([["gemma","#257de0"],["qwen","#b0379b"],["muse_off","#f47230"],["muse_on","#00b894"],
  ["gemma_nothink","#257de0"]]);
const current = runs.filter(r => r.run_id === runs[0].run_id);
const models = new Map(current.flatMap(r => Object.entries(r.names)));
const visible = new Set(models.keys());
const show = id => id==="DFlash-2" ? visible.has("muse_off") && visible.has("muse_on") : visible.has(id);
let comparison = [];
const fmt = n => n == null ? "N/A" : Number(n.toFixed(2)).toString();
const value = row => row?.value == null ? "N/A" : fmt(row.value) + " " + row.unit;
// グラフとタイルだけ、1024 MB 以上を GiB で表示する。表は元の単位と精度のまま残す。
const scaled = row => row.unit==="MB" && Math.abs(row.value)>=1024
  ? [(row.value/1024).toFixed(1),"GiB"] : [fmt(row.value),row.unit];
const short = row => row?.value == null ? "N/A" : scaled(row).join(" ");
const section = id => $(id).firstElementChild;
function node(parent, tag, text, cls) {
  const el = document.createElement(tag);
  if (text != null) el.textContent = text;
  if (cls) el.className = cls;
  parent.append(el);
  return el;
}
function label(parent, engine, name) {
  const span = node(parent,"span");
  node(span,"i",null,"dot").style.backgroundColor = colors.get(engine);
  node(span,"span",name);
}
function table(parent, headers, rows) {
  const wrap = node(parent,"div",null,"scroll");
  wrap.tabIndex = 0;
  const t = node(wrap,"table");
  const head = node(t,"tr");
  for (const h of headers) node(head,"th",h).scope = "col";
  for (const row of rows) {
    const tr = node(t,"tr");
    for (const item of row) node(tr,"td",item ?? "N/A");
  }
}
function details(parent, rows) {
  const fold = node(parent,"details");
  node(fold,"summary","数値を表で見る");
  const keys = new Set(rows.map(r=>JSON.stringify([r.engine,r.scope,r.metric])));
  const previous = comparison.filter(r=>keys.has(JSON.stringify([r.engine,r.scope,r.metric])));
  table(fold,["測定","モデル","対象","項目","値","n","平均","中央値","最小","最大","標準偏差","計測元"],
    [...rows,...previous].map(r => [r.run_id,models.get(r.engine) ?? r.engine,r.scope,r.metric,value(r),r.n,
      fmt(r.mean),fmt(r.median),fmt(r.min),fmt(r.max),fmt(r.stdev),r.source]));
}
function svg(parent, tag, attrs, text) {
  const el = document.createElementNS("http://www.w3.org/2000/svg",tag);
  for (const [k,v] of Object.entries(attrs)) el.setAttribute(k,v);
  if (text != null) el.textContent = text;
  parent.append(el);
  return el;
}
function graph(parent,title,rows) {
  const fig = node(parent,"figure");
  const heading = node(fig,"h3",title);
  node(heading,"span",title==="ピークメモリ"?"推定":"実測","badge");
  if (title==="ピークメモリ") node(fig,"small","下限寄りの推定");
  const legend = node(fig,"div",null,"legend");
  for (const id of new Set(rows.map(r=>r.engine))) {
    const missing = !rows.some(r=>r.engine===id && r.value!=null);
    label(legend,id,(models.get(id) ?? id)+(missing?"　N/A":""));
  }
  const plot = svg(fig,"svg",{role:"img","aria-label":title});
  const description = node(fig,"div","","note");
  description.setAttribute("aria-live","polite");
  details(fig,rows);
  function explain(mark,r) {
    const info = [models.get(r.engine) ?? r.engine,r.scope,r.metric,value(r),"n "+r.n,
      "中央値 "+fmt(r.median),"最小 "+fmt(r.min),"最大 "+fmt(r.max),"標準偏差 "+fmt(r.stdev),r.source].join("　");
    mark.setAttribute("tabindex",0);
    mark.setAttribute("aria-label",info);
    svg(mark,"title",{},info);
    for (const event of ["focus","mouseenter"]) mark.addEventListener(event,()=>description.textContent = info);
  }
  return {plot,explain,width:Math.max(260,fig.clientWidth)};
}
function bars(parent,title,rows) {
  if (!rows.length) return;
  const {plot,explain,width} = graph(parent,title,rows);
  const height = rows.length*58+8;
  plot.setAttribute("viewBox",[0,0,width,height].join(" "));
  const lo = Math.min(0,...rows.map(r=>r.value));
  const hi = Math.max(rows[0].unit==="点"?100:0,...rows.map(r=>r.value));
  const x = v => (v-lo)/(hi-lo || 1)*(width-120);
  for (let i=0;i<=4;i++) {
    const pos = (width-120)*i/4;
    svg(plot,"line",{x1:pos,x2:pos,y1:0,y2:height,stroke:"#e7e7e7"});
  }
  svg(plot,"line",{x1:x(0),x2:x(0),y1:0,y2:height,stroke:"#c2c2c2"});
  rows.forEach((r,i)=>{
    const y = i*58+26;
    svg(plot,"text",{x:0,y:y-7},models.get(r.engine) ?? r.engine);
    if (r.value != null) {
      const w = x(r.value)-x(0), radius = Math.min(4,Math.abs(w));
      const d = "M0 0 H"+(Math.abs(w)-radius)+" q"+radius+" 0 "+radius+" "+radius+
        " v"+(20-radius*2)+" q0 "+radius+" "+(-radius)+" "+radius+" H0 Z";
      const path = svg(plot,"path",{d,fill:colors.get(r.engine),transform:
        "translate("+x(0)+" "+y+") scale("+(w<0?-1:1)+" 1)"});
      explain(path,r);
    }
    const number = svg(plot,"text",{x:x(Math.max(0,r.value))+6,y:y+16},short(r));
    if (r.value===0) explain(number,r);
  });
}
const axes = ["日本語","推論","コーディング","JSON","RAG","エージェント"];
function series(parent,title,rows,labels,radar) {
  if (!rows.length) return;
  const {plot,explain,width} = graph(parent,title,rows);
  const radius = Math.min(180,width/2-80);
  const h = radar ? radius*2+80 : 240;
  plot.setAttribute("viewBox",[0,0,width,h].join(" "));
  const max = radar ? 100 : Math.max(1,...rows.map(r=>r.value));
  function point(i,v) {
    const angle = Math.PI*i/3;
    if (radar) return [width/2+Math.sin(angle)*radius*v/max,h/2-Math.cos(angle)*radius*v/max];
    return [52+(width-84)*i/(labels.length-1),h-34-v/max*(h-50)];
  }
  for (let step=0;step<=4;step++) {
    const points = labels.map((_,i)=>point(i,max*step/4)).join(" ");
    svg(plot,radar?"polygon":"polyline",{points,stroke:"#e7e7e7",fill:"none"});
    const [x,y] = point(0,max*step/4);
    svg(plot,"text",{x:x-6,y:y+4,"text-anchor":"end"},fmt(max*step/4));
  }
  labels.forEach((name,i)=>{
    const [x,y] = point(i,radar ? 100 : 0);
    if (radar) svg(plot,"line",{x1:width/2,y1:h/2,x2:x,y2:y,stroke:"#c2c2c2"});
    const anchor = radar ? (i%3===0?"middle":i<3?"start":"end") : "middle";
    svg(plot,"text",{x,y:y+(radar && i===0?-12:18),"text-anchor":anchor},name);
  });
  for (const engine of models.keys()) {
    if (!visible.has(engine)) continue;
    const color = colors.get(engine);
    const items = labels.map(name=>rows.find(r=>r.engine===engine &&
      (radar ? r.metric===name : r.scope==="soak "+name)));
    const pts = items.map((r,i)=>r?.value==null ? null : point(i,r.value));
    if (radar && pts.every(Boolean)) {
      svg(plot,"polygon",{points:pts.join(" "),stroke:color,"stroke-width":2,fill:color,"fill-opacity":.1});
    } else {
      pts.forEach((p,i)=>{
        const q = pts[i+1] ?? (radar && i===5 ? pts[0] : null);
        if (p && q) svg(plot,"line",{x1:p[0],y1:p[1],x2:q[0],y2:q[1],stroke:color,"stroke-width":2});
      });
    }
    pts.forEach((p,i)=>{
      if (p) explain(svg(plot,"circle",{cx:p[0],cy:p[1],r:4,fill:color,stroke:"white","stroke-width":2}),items[i]);
    });
  }
}
function tiles(run) {
  for (const [title,ranks] of Object.entries(run.tiles)) {
    const el = node($("tiles"),"div",null,"tile");
    node(el,"span",title);
    node(el,"span",title==="メモリ効率"?"推定":"実測","badge");
    const rank = ranks.find(group=>group.some(r=>show(r.engine))) ?? [];
    const winners = rank.filter(r=>show(r.engine));
    const best = winners[0];
    node(el,"strong",best ? scaled(best)[0] : "N/A");
    if (!best) continue;
    node(el,"small",scaled(best)[1]);
    for (const r of winners) {
      const line = node(el,"div");
      if (r.engine!=="DFlash-2") label(line,r.engine,models.get(r.engine));
      if (title==="最速") {
        const speed = run.table.find(v=>v.engine===r.engine && v.scope==="speed" && v.metric==="生成速度");
        node(line,"small","　"+value(speed));
      }
    }
    if (title==="総合評価") {
      const possible = run.table.find(r=>r.metric==="全構成共通（配点）")?.value;
      if (possible!=null && possible<100-1e-10) node(el,"small","共通 "+fmt(possible)+" 点分で算出");
    }
    if (title==="メモリ効率") node(el,"small","下限寄りの推定");
    if (title==="DFlash-2倍率") node(el,"small","　"+fmt(best.min)+"〜"+fmt(best.max)+" 倍");
  }
}
function draw() {
  for (const id of ["speed","ability","hardware","flash"]) {
    const parent = section(id);
    parent.replaceChildren(parent.firstElementChild);
  }
  $("tiles").replaceChildren();
  for (const run of current) {
    const rows = run.table.filter(r=>visible.has(r.engine));
    if (current.length>1 || run.phase!=="baseline") {
      for (const id of ["speed","ability","hardware","flash"]) node(section(id),"h3",run.phase);
    }
    const matches = (scope,metric) => rows.filter(r=>r.scope===scope && r.metric===metric);
    comparison = runs.find(r=>r.run_id===$("history").value && r.phase===run.phase)?.table ?? [];
    if (run===current[0]) tiles(run);
    for (const metric of ["生成速度","日本語全体基準文字速度","TTFT（思考含む）","TTFT（本文）","回答完了時間","モデルロード時間"]) {
      bars(section("speed"),metric,matches(metric==="モデルロード時間"?"全体":"speed",metric));
    }
    table(section("ability"),["モデル","エラー件数","タイムアウト件数"],
      Object.entries(run.names).filter(([id])=>visible.has(id)).map(([id,name])=>[
        name,...["エラー件数","タイムアウト件数"].map(metric=>value(matches("全体",metric).find(r=>r.engine===id)))
      ]));
    for (const metric of ["総合評価","全構成共通",...axes]) {
      bars(section("ability"),metric,matches(metric==="RAG"?"capability":"総合",metric));
    }
    series(section("ability"),"総合レーダーチャート",rows.filter(r=>axes.includes(r.metric) &&
      r.scope===(r.metric==="RAG"?"capability":"総合")),axes,true);
    for (const metric of ["ピークメモリ","スワップ増減","モデル容量","連続推論時の速度低下"]) {
      bars(section("hardware"),metric,matches(metric==="連続推論時の速度低下"?"soak":"全体",metric));
    }
    series(section("hardware"),"連続推論時の速度推移（tok/s）",rows.filter(r=>r.scope.startsWith("soak ") &&
      r.metric==="生成速度"),run.conditions["測定設定"].soak.windows_min.map(([a,b])=>a+"–"+b+"分"),false);
    if (show("DFlash-2")) {
      const pairs = run.table.filter(r=>r.engine==="DFlash-2");
      node(section("flash"),"span","メモリ差");
      node(section("flash"),"span","推定","badge");
      table(section("flash"),["対象","高速化倍率","時間短縮率","メモリ差","採点差","n"],
        [...new Set(pairs.map(r=>r.scope))].map(scope=>{
          const find = metric => pairs.find(r=>r.scope===scope && r.metric===metric);
          return [scope,...["高速化倍率","時間短縮率","メモリ差","採点差"].map(m=>value(find(m))),find("高速化倍率").n];
        }));
      details(section("flash"),pairs);
    } else node(section("flash"),"p","N/A");
    details(section("speed"),rows.filter(r=>/^(speed|input_length|速度採点)/.test(r.scope)));
    details(section("ability"),rows.filter(r=>/^(総合|capability|recommended)/.test(r.scope)));
    details(section("hardware"),rows.filter(r=>/^(全体|soak)/.test(r.scope)));
  }
}
const questions = new Map();
function answers() {
  const group = questions.get($("question").value) ?? [];
  $("prompt").textContent = group[0]?.prompt ?? "N/A";
  $("columns").replaceChildren();
  for (const id of models.keys()) {
    if (!visible.has(id)) continue;
    const r = group.find(t=>t.engine===id);
    const col = node($("columns"),"article");
    label(node(col,"div"),id,models.get(id));
    node(col,"p",r?.answer || "N/A","answer").tabIndex = 0;
    node(col,"p","採点　"+fmt(r?.score));
    node(col,"p","評価理由　"+(r?.reason ?? "N/A"));
    node(col,"p","生成速度　"+(r?.speed==null?"N/A":fmt(r.speed)+" tok/s"));
    node(col,"p","回答時間　"+(r?.time==null?"N/A":fmt(r.time)+" 秒"));
    node(col,"p","エラー　"+(r ? (r.status==="ok"?"なし":r.status+" "+(r.error ?? "")) : "N/A"));
    if (r?.truncated) node(col,"p","途中終了");
  }
}
function filter(category) {
  $("category").value = category;
  questions.clear();
  $("question").replaceChildren();
  for (const button of $("categories").children) button.setAttribute("aria-pressed",button.textContent===category);
  for (const run of current) {
    for (const t of run.trials) {
      if (category!=="すべて" && category!==t.category) continue;
      const key = [run.phase,t.profile,t.suite,t.item_id,t.rep].join(" / ");
      if (!questions.has(key)) {
        questions.set(key,[]);
        node($("question"),"option",t.title+" · "+key).value = key;
      }
      questions.get(key).push(t);
    }
  }
  answers();
}
function init() {
  for (const s of document.querySelectorAll("section")) {
    node(document.querySelector("nav div"),"a",s.querySelector("h2").textContent).href = "#"+s.id;
  }
  const first = current[0];
  if (!current.some(r=>r.trials.length)) {
    $("empty").hidden = false;
    for (const el of document.querySelectorAll("nav,#controls,section:not(#summary),#summary h3")) el.hidden = true;
    return;
  }
  $("subtitle").textContent = ["MacBook Air M4 32GB",first.date ? new Date(first.date).toLocaleString("ja-JP",{timeZone:"Asia/Tokyo"}) : "N/A",first.synthetic?"合成データ":"",
    first.quick?"quick":""].join("　");
  $("conclusion").textContent = analysis["結論"] ?? "未記入";
  $("discussion").textContent = analysis["考察"] ?? "未記入";
  $("suggestion").textContent = analysis["推奨"] ?? "未記入";
  table(section("purposes"),["用途","おすすめモデル"],purposes.map(p=>[p,analysis[p] ?? "未記入"]));
  for (const note of notes) node(section("conditions"),"p",note,"note");
  for (const r of current) {
    node(section("conditions"),"h3",r.run_id+" / "+r.phase);
    node(section("conditions"),"div",JSON.stringify(r.conditions,null,2),"text");
    table(section("conditions"),["モデル","問題","電源","サーマル状態"],r.trials.map(t=>
      [models.get(t.engine),t.item_id,t.power,t.thermal]));
  }
  let extra = 0;
  const boxes = [];
  function protect() {
    for (const box of boxes) box.disabled = box.checked && visible.size===1;
  }
  for (const [id,name] of models) {
    if (!colors.has(id)) colors.set(id,palette[extra++ % palette.length]);
    const wrap = node($("models"),"label");
    const box = node(wrap,"input");
    box.type = "checkbox";
    box.checked = true;
    boxes.push(box);
    label(wrap,id,name);
    box.onchange = ()=>{
      if (box.checked) visible.add(id); else visible.delete(id);
      protect();
      draw();
      answers();
    };
  }
  protect();
  for (const category of categories) {
    node($("category"),"option",category);
    node($("categories"),"button",category).onclick = ()=>filter(category);
  }
  $("question").onchange = answers;
  filter("すべて");
  $("category").onchange = ()=>filter($("category").value);
  const history = $("history");
  if (runs.length===current.length) {
    node(history,"option","比較できる過去の測定はありません");
    history.disabled = true;
  } else {
    node(history,"option","比較対象 run").value = "";
    const used = new Set([first.run_id]);
    for (const r of runs) {
      if (used.has(r.run_id)) continue;
      used.add(r.run_id);
      node(history,"option",r.run_id+(r.synthetic?" 合成データ":"")+(r.quick?" quick":"")).value = r.run_id;
    }
    history.onchange = draw;
  }
  $("download").href = URL.createObjectURL(new Blob([csv],{type:"text/csv;charset=utf-8"}));
  draw();
  let timer;
  let closed;
  window.addEventListener("resize",()=>{
    clearTimeout(timer);
    if (!closed) timer = setTimeout(draw,150);
  });
  window.addEventListener("beforeprint",()=>{
    clearTimeout(timer);
    closed = document.querySelectorAll("details:not([open])");
    for (const fold of closed) fold.open = true;
  });
  window.addEventListener("afterprint",()=>{
    for (const fold of closed ?? []) fold.open = false;
    closed = null;
  });
}
init();
