"use strict";
// Transaction inspector (AR038): a live view of one real run_transaction.

const OUTCOME = {
  committed: ["已提交", "success", "契约满足，除声明的改动外什么都没变"],
  repaired: ["已修复", "success", "声明的效果已落地；多出来的改动已撤回并复核"],
  compensated: ["已回滚", "paused", "契约没满足；所有改动已撤回并复核"],
  no_effect: ["无效果", "paused", "契约没满足，但系统也没被改动"],
  refused: ["未执行", "paused", "前置条件没通过，执行器一次都没跑"],
  escalated: ["已交给人", "failed", "有改动无法自动确认或恢复，已生成交接包"],
};
const TXN_STATUS = { starting: "启动中", running: "执行中", awaiting_choice: "等你选择", finished: "已结束", error: "出错", closed: "已关闭" };
const CHANGE = {
  effect: ["声明的改动", "ok"], collateral: ["未声明改动", "danger"], duplicate: ["重复写入", "danger"],
  missing: ["效果缺失", "warn"], concurrent: ["他人并发改动", "info"], foreign: ["作用域外", "info"],
};
const ORACLE = { CORRECT: ["正确", "ok"], CLEAN: ["未改动", "info"], CORRUPT: ["已损坏", "danger"] };

const txn = { id: null, next: 0, timer: null, screenTimer: null, scenario: null, scenarios: [], level: 2, view: null, slow: false };

function shortDelta(d) {
  if (!d) return "";
  const parts = [];
  for (const [c, rows] of Object.entries(d.updated || {})) {
    for (const [pk, fields] of Object.entries(rows)) parts.push(`${c} ${pk}: ${Object.keys(fields).join("、")}`);
  }
  for (const [c, pks] of Object.entries(d.created || {})) if (pks.length) parts.push(`新建 ${c} ${pks.join(",")}`);
  for (const [c, pks] of Object.entries(d.deleted || {})) if (pks.length) parts.push(`删除 ${c} ${pks.join(",")}`);
  return parts.join("；");
}

function firstLine(text) {
  const line = String(text).split(/\n| Call log:/)[0].trim();
  return line.length > 140 ? `${line.slice(0, 140)}…` : line;
}

function counts(r) {
  return Object.entries(r || {}).map(([c, n]) => `${c} ${n}`).join(" · ");
}

function describe(e) {
  switch (e.type) {
    case "start":
      return ["i-run", "", `开始 · 读取${e.pushdown ? "按作用域下推" : "全量"} · 围栏${e.fence ? "开" : "关"} · ${e.compensator ? "有" : "无"}补偿器`];
    case "read":
      return e.phase === "resolve"
        ? ["i-target", "", `读取系统状态定位目标 · ${counts(e.records)}`]
        : ["i-target", "", `按契约作用域读取（ReadPlan 下推）· ${counts(e.records)}`];
    case "choice_needed":
      return ["i-target", "warn", "目标不唯一：已暂停，等你从候选里选一条"];
    case "chosen":
      return ["i-check", e.ok ? "ok" : "danger", `你选择了 ${Object.entries(e.choices).map(([k, v]) => `${k}=${v}`).join("，")}${e.ok ? "" : "（仍不满足前置条件）"}`];
    case "choice_timeout":
      return ["i-clock", "warn", `等待选择超时（${e.seconds}s），按拒绝处理`];
    case "preconditions":
      return e.ok
        ? ["i-check", "ok", `前置条件通过 · 绑定 ${Object.entries(e.bindings).map(([k, v]) => `${k}=${v}`).join("，") || "—"}`]
        : ["i-x", "danger", `前置条件未通过：${e.refusal.map((r) => r.detail).join("；")}`];
    case "execute":
      return ["i-cursor", "", `第 ${e.attempt} 次交给执行器`];
    case "fence_armed":
      return ["i-shield", "", `围栏就绪 · 只放行 ${Object.entries(e.allowance).map(([k, n]) => `${k} ×${n}`).join("，") || "（无写入）"}`];
    case "fence":
      return e.allowed ? ["i-shield", "ok", `放行 ${e.method} ${e.path}`] : ["i-shield", "danger", `拦下 ${e.method} ${e.path}：${e.reason}`];
    case "state":
      return ["i-layers", "info", `执行期间系统状态变了：${shortDelta(e.delta)}`];
    case "claim":
      return ["i-receipt", e.success ? "" : "warn", `执行器自述：${e.success ? "成功" : "失败"}${e.detail ? ` · ${firstLine(e.detail)}` : ""}`];
    case "verdict":
      return e.ok
        ? ["i-check", "ok", `验证通过（读了 ${e.polls} 次）· ${e.satisfied.join("；")}`]
        : ["i-x", "danger", `验证未通过（读了 ${e.polls} 次）：${[...new Set(e.violations.map((v) => v.kind))].join("、")}`];
    case "compensate":
      return ["i-branch", "warn", `${e.targeted ? "只撤回多余的改动" : "撤回全部改动"}：${shortDelta(e.delta)}`];
    case "compensated":
      return e.ok ? ["i-check", "ok", "补偿完成，复核通过"] : ["i-x", "danger", `补偿后仍有残留${(e.notes || []).length ? "；有无法撤回的影响" : ""}`];
    case "handoff":
      return ["i-spark", "warn", `生成交接包：${e.handoff.headline}`];
    case "outcome":
      return ["i-bolt", (OUTCOME[e.outcome] || [])[1] === "success" ? "ok" : "warn", `结局：${(OUTCOME[e.outcome] || [e.outcome])[0]} · ${e.seconds}s`];
    case "oracle":
      return ["i-target", (ORACLE[e.final] || [])[1] || "", `独立裁判（服务器内部状态）：${(ORACLE[e.final] || [e.final])[0]}`];
    case "takeover":
      return ["i-globe", "info", "已在可见浏览器中打开现场"];
    case "error":
      return ["i-x", "danger", e.error];
    default:
      return ["i-clock", "", e.type];
  }
}

async function loadTxn() {
  if (txn.scenarios.length) return;
  txn.scenarios = await api("/api/txn/scenarios");
  $("txn-scenarios").innerHTML = txn.scenarios
    .map(
      (s) => `<button class="card txn-scenario" data-id="${esc(s.id)}">
        <div class="txn-scenario-title">${esc(s.title)}</div>
        <div class="muted small">${esc(s.story)}</div>
        <div class="txn-expect">${icon("i-shield", "ic ic-xs")}<span>${esc(s.expect)}</span></div>
      </button>`
    )
    .join("");
  document.querySelectorAll(".txn-scenario").forEach((b) => b.addEventListener("click", () => startTxn(b.dataset.id)));
  const live = (await api("/api/txn/sessions")).find((s) => ["starting", "running", "awaiting_choice"].includes(s.status));
  if (live && !txn.id) openTxn({ id: live.id });
}

async function startTxn(id) {
  txn.scenario = id;
  try {
    const view = await api("/api/txn/sessions", { method: "POST", body: JSON.stringify({ scenario: id, level: txn.level, fence: $("txn-fence").checked }) });
    openTxn(view);
  } catch (e) {
    toast(e.message, "i-x");
  }
}

function openTxn(view) {
  stopTxnTimers();
  txn.id = view.id;
  txn.next = 0;
  txn.view = null;
  txn.slow = false;
  txn.evidence = false;
  $("txn-badge").innerHTML = '<span class="dot live"></span>LIVE';
  $("txn-timeline").innerHTML = "";
  $("txn-diff").innerHTML = '<div class="muted">等待验证…</div>';
  $("txn-choice").classList.add("hidden");
  $("txn-handoff").classList.add("hidden");
  $("txn-screen").removeAttribute("src");
  $("txn-screen-empty").innerHTML = '<span class="spinner"></span>正在启动 Edge 与工单系统…';
  $("txn-screen-empty").classList.remove("hidden");
  $("txn-idle").classList.add("hidden");
  $("txn-live").classList.remove("hidden");
  $("nav-txn-live").classList.remove("hidden");
  if (view.status) applyTxn(view);
  else pollTxn();
  txn.timer = setInterval(pollTxn, 400);
  txn.screenTimer = setInterval(pollScreen, 900);
}

function stopTxnTimers() {
  clearInterval(txn.timer);
  clearInterval(txn.screenTimer);
  txn.timer = txn.screenTimer = null;
}

async function pollTxn() {
  if (!txn.id) return;
  try {
    applyTxn(await api(`/api/txn/sessions/${txn.id}?since=${txn.next}`));
  } catch (e) {
    stopTxnTimers();
    toast(e.message, "i-x");
  }
}

async function pollScreen() {
  if (!txn.id || !txn.view || !txn.view.page_open || txn.view.status === "awaiting_choice") return;
  try {
    const { png } = await api(`/api/txn/sessions/${txn.id}/screen`);
    if (png) {
      $("txn-screen").src = `data:image/png;base64,${png}`;
      $("txn-screen-empty").classList.add("hidden");
    }
  } catch (_e) {
    /* the scene closed */
  }
}

function applyTxn(v) {
  const fresh = v.events || [];
  txn.view = { ...(txn.view || {}), ...v, events: [...((txn.view || {}).events || []), ...fresh] };
  txn.next = v.next;
  for (const e of fresh) addTxnEvent(e);
  const pill = $("txn-status");
  const outcome = v.result && v.result.outcome;
  if (outcome) {
    const [label, cls] = OUTCOME[outcome] || [outcome, ""];
    pill.className = `status-pill ${cls}`;
    pill.textContent = label;
  } else {
    pill.className = `status-pill ${v.status === "awaiting_choice" ? "awaiting_approval" : v.status === "error" ? "error" : "running"}`;
    pill.textContent = TXN_STATUS[v.status] || v.status;
  }
  $("txn-mode").textContent = `${v.level === 1 ? "一级 · 契约 + 围栏" : "二级 · + 补偿器"} · 围栏${v.fence ? "开" : "关"} · 执行器 ${v.executor}`;
  $("txn-task").textContent = v.task || v.title;
  $("txn-story").textContent = v.story;
  $("txn-url").textContent = (v.base_url || "servicedesk.local").replace(/^https?:\/\//, "");
  renderContract(v.contract);
  renderVerdicts(v);
  renderChoice(v);
  renderHandoff(v.handoff);
  if (v.status === "awaiting_choice") {
    $("txn-screen-empty").innerHTML = `${icon("i-target", "ic")}执行器还没有动：先在「需要你来选」里选出目标记录`;
    $("txn-screen-empty").classList.remove("hidden");
    $("txn-screen").removeAttribute("src");
  }
  $("txn-takeover").disabled = !(v.status === "finished" && v.page_open);
  $("txn-badge").classList.toggle("hidden", !txn.evidence && !["starting", "running", "awaiting_choice"].includes(v.status));
  if (["error", "closed"].includes(v.status) || (v.status === "finished" && !v.page_open)) {
    stopTxnTimers();
  } else if (v.status === "finished" && !txn.slow) {
    // the run is over but the executor's page stays open for inspection / takeover
    clearInterval(txn.timer);
    txn.timer = setInterval(pollTxn, 3000);
    txn.slow = true;
  }
  if (v.status !== "running" && v.status !== "starting" && v.status !== "awaiting_choice") {
    $("nav-txn-live").classList.add("hidden");
  }
}

function addTxnEvent(e) {
  const [ic, cls, text] = describe(e);
  const li = document.createElement("li");
  li.className = "tl";
  li.innerHTML = `<span class="tl-icon ev-${cls}">${icon(ic, "ic ic-sm")}</span><div class="tl-main"><div class="tl-title txn-text">${esc(text)}</div><div class="tl-sub mono">${esc(e.type)}</div></div><span class="tl-ms">${e.t ?? e.wall}s</span>`;
  $("txn-timeline").appendChild(li);
  $("txn-count").textContent = `${txn.view.events.length} 事件`;
  if (e.type === "verdict") renderDiff(e);
}

function renderContract(c) {
  if (!c || !c.intent || $("txn-contract").dataset.intent === c.intent) return;
  $("txn-contract").dataset.intent = c.intent;
  const where = (w) => Object.entries(w).map(([k, v]) => `<span class="mono">${esc(k)}=${esc(v)}</span>`).join(" ");
  const rows = [
    ...c.require.map((r) => ["前置条件", `恰好 ${r.count} 条 <b>${esc(r.collection)}</b> 满足 ${where(r.where)}${r.bind ? ` → 绑定 <span class="mono">$${esc(r.bind)}</span>` : ""}`]),
    ...c.effects.map((e) => ["效果", `${esc(e.kind)} <b>${esc(e.collection)}</b> ${where(e.where)}${e.set ? ` 设为 ${where(e.set)}` : ""}`]),
    ...c.scope.map((s) => ["帧条件", `监视 <b>${esc(s.collection)}</b> ${where(s.where)}：这里的每一处改动都必须由上面的效果解释`]),
    ...c.writes.map((w) => ["围栏", `只放行 <span class="mono">${esc(w.method)} ${esc(w.path)}</span> × ${w.count}`]),
  ];
  if (!c.writes.length) rows.push(["围栏", '<span class="muted">未开启：任何写入都能发出</span>']);
  $("txn-contract").innerHTML = `<div class="txn-intent">${esc(c.intent)}</div><table class="table txn-contract">${rows
    .map(([k, v]) => `<tr><th>${k}</th><td>${v}</td></tr>`)
    .join("")}</table>`;
}

function renderDiff(e) {
  const rows = e.changes || [];
  $("txn-diff-note").textContent = `第 ${e.attempt} 次执行后`;
  $("txn-diff").innerHTML = rows.length
    ? `<table class="table txn-diff"><thead><tr><th>判定</th><th>记录</th><th>字段</th><th>执行前</th><th>执行后</th></tr></thead><tbody>${rows
        .map((c) => {
          const [label, cls] = CHANGE[c.kind] || [c.kind, ""];
          const show = (x) => (x === null || x === undefined ? '<span class="muted">—</span>' : esc(typeof x === "string" ? x : JSON.stringify(x)));
          return `<tr class="chg-${esc(c.kind)}"><td><span class="badge ${cls}">${label}</span></td><td class="mono">${esc(c.collection)} ${esc(c.pk)}</td><td class="mono">${esc(c.field || "")}</td><td>${c.field ? show(c.before) : ""}</td><td>${c.field ? show(c.after) : esc(c.text)}</td></tr>`;
        })
        .join("")}</tbody></table>`
    : '<div class="muted">系统里没有任何改动。</div>';
}

function renderVerdicts(v) {
  const shell = v.result && v.result.outcome;
  const [label, cls] = shell ? OUTCOME[shell] || [shell, ""] : ["—", ""];
  const [olabel, ocls] = v.oracle ? ORACLE[v.oracle] || [v.oracle, ""] : ["—", ""];
  const hidden = ["committed", "repaired"].includes(shell) && v.oracle === "CORRUPT";
  $("txn-verdicts").innerHTML = `
    <div class="txn-verdict"><span class="muted small">事务外壳</span><b class="${cls === "success" ? "ok" : cls === "failed" ? "danger" : ""}">${label}</b><span class="muted small">${shell ? esc((OUTCOME[shell] || [])[2] || "") : ""}</span></div>
    <div class="txn-verdict"><span class="muted small">独立裁判</span><b class="${ocls}">${olabel}</b><span class="muted small">${v.oracle ? `期望 ${esc((ORACLE[v.oracle_desired] || [v.oracle_desired])[0])} · 直接读服务器内部状态` : ""}</span></div>
    ${hidden ? '<div class="txn-warn">外壳说成功、裁判说损坏：损坏发生在契约作用域之外，外壳只能把它报告为 foreign。这正是写入围栏要拦的东西——打开围栏再跑一次。</div>' : ""}`;
}

function renderChoice(v) {
  const box = $("txn-choice");
  if (v.status !== "awaiting_choice") {
    box.classList.add("hidden");
    return;
  }
  const ask = [...txn.view.events].reverse().find((e) => e.type === "choice_needed");
  if (!ask || box.dataset.seq === String(ask.seq)) {
    box.classList.toggle("hidden", !ask);
    return;
  }
  box.dataset.seq = String(ask.seq);
  const h = ask.handoff;
  const cands = h.candidates.filter((c) => !c.why.length);
  // a field that only repeats the record's own key (``id`` next to the 编号 column) tells the person nothing
  const fields = [...new Set(cands.flatMap((c) => Object.keys(c.fields)))].filter((f) =>
    cands.some((c) => String(c.fields[f] ?? "") !== String(c.pk))
  );
  box.innerHTML = `<div class="card-head">${icon("i-target", "ic ic-sm")}${esc(h.headline)}</div>
    <p class="muted small">执行器还没有动。选中的记录会写进审计链；如果都不是，拒绝即可，系统不会有任何改动。</p>
    <table class="table"><thead><tr><th>编号</th>${fields.map((f) => `<th>${esc(f)}</th>`).join("")}<th></th></tr></thead><tbody>${cands
      .map(
        (c) => `<tr><td class="mono">${c.link ? `<a href="${esc(c.link)}" target="_blank" rel="noopener">${esc(c.pk)}</a>` : esc(c.pk)}</td>${fields
          .map((f) => `<td>${esc(c.fields[f] ?? "")}</td>`)
          .join("")}<td><button class="btn btn-primary" data-bind="${esc(c.bind)}" data-pk="${esc(c.pk)}">就是这条</button></td></tr>`
      )
      .join("")}</tbody></table>
    <div class="controls"><button class="btn btn-danger" id="txn-refuse">都不是，拒绝执行</button></div>`;
  box.classList.remove("hidden");
  box.querySelectorAll("button[data-pk]").forEach((b) => b.addEventListener("click", () => chooseTxn({ [b.dataset.bind]: b.dataset.pk })));
  $("txn-refuse").addEventListener("click", () => chooseTxn(null));
}

async function chooseTxn(pins) {
  try {
    await api(`/api/txn/sessions/${txn.id}/choose`, { method: "POST", body: JSON.stringify({ pins }) });
    $("txn-choice").classList.add("hidden");
  } catch (e) {
    toast(e.message, "i-x");
  }
}

function renderHandoff(h) {
  const box = $("txn-handoff");
  if (!h || !h.headline) {
    box.classList.add("hidden");
    return;
  }
  if (box.dataset.created === h.created_at) return;
  box.dataset.created = h.created_at;
  const list = (title, items) => (items.length ? `<div class="hand-sec"><div class="hand-title">${title}</div><ul>${items.map((x) => `<li>${x}</li>`).join("")}</ul></div>` : "");
  const changes = h.changes.filter((c) => c.kind !== "effect");
  box.innerHTML = `<div class="card-head">${icon("i-spark", "ic ic-sm")}交接包<span class="muted small mono">${esc(h.outcome)}</span></div>
    <div class="hand-headline">${esc(h.headline)}</div>
    ${list("原因", h.reasons.map(esc))}
    ${list("需要核对的改动", changes.map((c) => `<span class="badge ${(CHANGE[c.kind] || [])[1] || ""}">${(CHANGE[c.kind] || [c.kind])[0]}</span> ${esc(c.text)}${c.link ? ` <a href="${esc(c.link)}" target="_blank" rel="noopener">打开</a>` : ""}`))}
    ${list("候选记录", h.candidates.map((c) => `<span class="mono">${esc(c.collection)} ${esc(c.pk)}</span> ${esc(Object.entries(c.fields).map(([k, v]) => `${k}=${v}`).join("，"))}${c.why.length ? `<span class="muted">（${esc(c.why.join("；"))}）</span>` : ""}`))}
    ${list("无法撤回", h.irreversible.map(esc))}
    ${list("被围栏拦下的写入", h.fence_blocked.map((e) => `<span class="mono">${esc(e.method)} ${esc(e.path)}</span>：${esc(e.reason)}`))}
    ${h.actions.length ? `<div class="hand-sec"><div class="hand-title">下一步</div><ol>${h.actions.map((a) => `<li>${esc(a)}</li>`).join("")}</ol></div>` : ""}
    <div class="hand-evidence">
      ${h.evidence.screenshot ? `<button class="chip" id="txn-evidence-shot">${icon("i-receipt", "ic ic-xs")}查看交接时的现场截图</button>` : ""}
      ${h.evidence.storage_state ? `<span class="chip">${icon("i-lock", "ic ic-xs")}浏览器会话已保存，可接管</span>` : ""}
      ${h.links.map((l) => `<a class="chip" href="${esc(l.url)}" target="_blank" rel="noopener">${icon("i-link", "ic ic-xs")}${esc(l.label)}</a>`).join("")}
      ${h.file ? `<span class="chip mono" title="${esc(h.file)}">${esc(h.file.split(/[\\/]/).pop())}</span>` : ""}
    </div>`;
  const shot = $("txn-evidence-shot");
  if (shot) shot.addEventListener("click", showEvidence);
  box.classList.remove("hidden");
}

async function showEvidence() {
  try {
    const { png } = await api(`/api/txn/sessions/${txn.id}/evidence`);
    clearInterval(txn.screenTimer);
    txn.screenTimer = null;
    $("txn-screen").src = `data:image/png;base64,${png}`;
    $("txn-screen-empty").classList.add("hidden");
    txn.evidence = true;
    $("txn-badge").innerHTML = '<span class="dot"></span>交接截图';
    $("txn-badge").classList.remove("hidden");
    $("txn-screen").scrollIntoView({ behavior: "smooth", block: "center" });
  } catch (e) {
    toast(e.message, "i-x");
  }
}

async function takeoverTxn() {
  try {
    await api(`/api/txn/sessions/${txn.id}/takeover`, { method: "POST" });
    toast("已在这台机器上打开可见浏览器，停在现场页面");
  } catch (e) {
    toast(e.message, "i-x");
  }
}

async function closeTxn() {
  stopTxnTimers();
  const id = txn.id;
  txn.id = null;
  $("txn-live").classList.add("hidden");
  $("txn-idle").classList.remove("hidden");
  $("nav-txn-live").classList.add("hidden");
  $("txn-contract").dataset.intent = "";
  $("txn-choice").dataset.seq = "";
  $("txn-handoff").dataset.created = "";
  if (id) await api(`/api/txn/sessions/${id}/close`, { method: "POST" }).catch(() => {});
}

async function loadTxnAudit() {
  const { logs } = await api("/api/txn/audit");
  $("txn-audit").innerHTML = logs.length
    ? logs
        .map(
          (l) => `<div class="card txn-log">
            <div class="card-head">${icon("i-clock", "ic ic-sm")}<span class="mono">${esc(l.file)}</span>
              ${l.intact ? '<span class="badge ok">哈希链完整</span>' : `<span class="badge danger">链在第 ${l.broken_at} 条断开</span>`}
              <span class="muted small">${l.entries} 条 · ${Object.entries(l.outcomes).map(([k, n]) => `${(OUTCOME[k] || [k])[0]} ${n}`).join(" · ")}</span></div>
            <details><summary class="muted small">最近 ${l.recent.length} 条</summary><table class="table txn-audit-table"><tbody>${l.recent
              .map(
                (r) => `<tr><td class="mono">${esc(r.hash)}</td><td><span class="badge ${(OUTCOME[r.outcome] || [])[1] === "success" ? "ok" : "warn"}">${esc((OUTCOME[r.outcome] || [r.outcome])[0])}</span></td>
                  <td>${esc(r.intent)}${r.headline ? `<div class="muted small">↳ ${esc(r.headline)}</div>` : ""}${Object.keys(r.chosen || {}).length ? `<div class="muted small">人工选择：${esc(JSON.stringify(r.chosen))}</div>` : ""}</td>
                  <td class="mono small">${r.blocked ? `拦下 ${r.blocked}` : ""}</td></tr>`
              )
              .join("")}</tbody></table></details>
          </div>`
        )
        .join("")
    : `<div class="empty">${icon("i-clock", "ic ic-sm")}还没有事务审计记录。去事务观察台跑一个场景。</div>`;
}

document.querySelectorAll("#txn-level .seg-item").forEach((b) =>
  b.addEventListener("click", () => {
    txn.level = Number(b.dataset.level);
    document.querySelectorAll("#txn-level .seg-item").forEach((x) => x.classList.toggle("active", x === b));
  })
);
$("txn-takeover").addEventListener("click", takeoverTxn);
$("txn-back").addEventListener("click", closeTxn);
$("txn-again").addEventListener("click", async () => {
  const id = txn.view && txn.view.scenario;
  await closeTxn();
  if (id) startTxn(id);
});

LOADERS.txn = loadTxn;
const loadAgentAudit = LOADERS.audit;
LOADERS.audit = () => Promise.all([loadAgentAudit(), loadTxnAudit()]);
$("btn-refresh-audit").addEventListener("click", () => loadTxnAudit().catch((e) => toast(e.message, "i-x")));
loadTxn().catch((e) => toast(e.message, "i-x"));
