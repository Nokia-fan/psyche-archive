"use strict";

const el = id => document.getElementById(id);
const ports = ["a0", "a1"];
const rawNotes = {
  result: "handled 表示调度器是否处理了工作。action 或 reason 说明本轮结局；action_id 可用来核对回执。",
  appraisal: "candidates 列出当时可用的候选。predicted_change 是预期变化，investment 是综合得分。selected 是执行前的选择。",
  receipt: "环境独立保存动作编号、前后读数与回执编号。before_json 和 after_json 在数据库里是字符串。null 表示本轮没有该环境回执。",
  trace: "内核将一次实测结果与动作对应。change 是实测变化，prediction_error 是实测减预测，receipt_id 可与环境回执核对。null 表示本轮没有新增经历。",
  full: "整轮记录并列展示输入、环境设置、执行前评估、原始返回和执行后的状态。elapsed_ms 是本轮耗时（毫秒）。"
};
let state = null;
let viewing = 0;
let busy = false;
const senseMode = () => document.querySelector('input[name="mode"]:checked').value === "sense";
const fmt = n => Number.isFinite(n) ? String(Number(n.toFixed(4))) : "—";
const vec = a => Array.isArray(a) ? "[" + a.map(fmt).join(", ") + "]" : "—";
const readPair = (x, y) => [el(x).valueAsNumber, el(y).valueAsNumber];

function notice(message, error = false) {
  el("notice").textContent = message;
  el("notice").classList.toggle("error", error);
}

async function request(url, body) {
  const response = await fetch(url, body === undefined ? {cache:"no-store"} : {
    method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify(body)
  });
  const value = await response.json();
  if (!response.ok) {
    const error = new Error(value.error || value.detail || "请求失败，请重试。");
    error.status = response.status;
    throw error;
  }
  return value;
}

function renderMeter(frame, title, note) {
  const targets = state?.target || [.8, .8];
  el("scope-title").textContent = title;
  el("scope-foot").textContent = note;
  el("target").textContent = targets.map(fmt).join(" / ");
  document.querySelectorAll(".channel").forEach((channel, i) => {
    const n = frame?.sensed?.[i];
    channel.querySelector("output").textContent = fmt(n);
    channel.querySelector("i").style.width = (Number.isFinite(n) ? Math.max(0, Math.min(1, n))*100 : 0) + "%";
    channel.querySelector("b").style.left = (targets[i]*100) + "%";
  });
}

function emptyMeter() {
  const sense = senseMode();
  renderMeter(sense ? {sensed:readPair("s0","s1")} : null, sense ? "待提交的读数" : "尚无观测",
    sense ? "推进一轮后可对照实际读数。" : "空白实验尚未收到传感读数。");
}

function modeChange() {
  const sense = senseMode();
  el("observation").hidden = !sense;
  el("observation").querySelectorAll("input").forEach(i => { i.disabled = !sense; });
  el("idle-help").hidden = sense;
  if (!viewing) emptyMeter();
}

function rowViewed() { return state?.history.find(r => r.turn === viewing); }

function rawOutput() {
  const key = el("raw-kind").value;
  const row = rowViewed();
  el("raw-help").textContent = rawNotes[key];
  el("json").textContent = row ? JSON.stringify(key === "full" ? row : row[key], null, 2) : "尚无输出";
  el("copy").disabled = !row;
}

function renderRow() {
  const row = rowViewed();
  el("measurements").hidden = !row;
  if (!row) {
    emptyMeter();
    el("decision").textContent = "等待第一轮输入";
    el("explain").textContent = "可以直接使用左侧初始值；两种动作均可用，内核将自行选择。";
    rawOutput();
    return;
  }
  const {result, appraisal, before, after, receipt, trace} = row;
  renderMeter(after, "第 " + row.turn + " 轮结束时", "轮前 " + vec(before?.sensed) + "　·　轮后缺口 " + vec(row.tension));
  const code = result.action || result.reason;
  const action = result.actuator_id;
  let title = code || "本轮已结束";
  let explanation = "完整返回可在下方查看。";
  if (code === "primary_act") {
    title = "内核执行了 " + action;
    explanation = trace ? "预计读数变化 " + vec(trace.predicted_change) + "，环境实测 " + vec(trace.change) +
      "。这次经历已记录，可参与下一轮评估。" : "可通过动作编号查看执行记录。";
  } else if (code === "primary_wait") {
    title = "内核选择等待";
    explanation = !before ? "尚无传感读数。" : !before.available.length ? "这一帧没有可用动作。" : "本轮可用动作的得分均未超过行动门槛。";
  } else if (code === "no_runnable_need") {
    title = "本轮没有可推进的工作";
    explanation = "调度器本轮没有选中任务。此前的读数与经历仍然保留。";
  } else if (code === "primary_rest") {
    title = "当前目标已满足";
    explanation = "两个通道都已达到目标，本轮进入静息。";
  } else if (code === "await_primary_feedback") {
    title = "等待动作回执";
    explanation = "这个动作仍缺少带回执编号的实测读数。";
  }
  el("decision").textContent = title;
  el("explain").textContent = explanation;
  const body = el("candidates");
  body.replaceChildren();
  for (const c of appraisal.candidates || []) {
    const tr = body.insertRow();
    [c.actuator_id, vec(c.predicted_change), trace && action === c.actuator_id ? vec(trace.change) : "—", fmt(c.investment)]
      .forEach(v => { tr.insertCell().textContent = v; });
  }
  if (!body.rows.length) {
    const td = body.insertRow().insertCell();
    td.colSpan = 4;
    td.textContent = "本轮评估没有候选动作。";
  }
  el("comparison").textContent = "本轮耗时 " + fmt(row.elapsed_ms) + " 毫秒。"
    + (receipt && trace ? (receipt.receipt_id === trace.receipt_id ? "环境回执与经历编号一致。" : "回执编号有差异。") : "本轮没有可对照的动作回执与经历。");
  rawOutput();
}

function applyState(value, loadEffects = false) {
  state = value;
  viewing = state.turn;
  if (loadEffects) {
    ports.forEach((p, i) => state.effects[p].forEach((v,j) => { el("e"+i+j).value = v; }));
  }
  const history = el("history");
  history.replaceChildren();
  if (state.history.length) {
    for (const r of [...state.history].reverse()) history.add(new Option("第 " + r.turn + " 轮", r.turn));
    history.value = String(viewing);
  } else history.add(new Option("尚无记录", 0));
  history.disabled = !viewing;
  renderRow();
}

function toggleBusy(value) {
  busy = value;
  el("step").disabled = value || !state;
  el("fresh").disabled = value || !state;
  el("step").textContent = value ? "正在处理…" : "▸ 推进一轮";
}

async function mutate(url, extra) {
  if (busy || !state) return;
  toggleBusy(true);
  notice("");
  const expected = {expected_session:state.session_id, expected_turn:state.turn};
  try {
    const value = await request(url, {...expected, ...extra});
    applyState(value, url === "/api/new");
    if (url === "/api/new") notice("已打开空白实验。");
  } catch (e) {
    if (e.status === 409 || !e.status) {
      try {
        applyState(await request("/api/state"), true);
        notice("已重新读取实验进度，请核对最新一轮。", true);
      } catch { notice("连接中断。恢复本地服务后刷新页面可查看已保存的轮次。", true); }
    } else notice(e.message, true);
  } finally { toggleBusy(false); }
}

el("inputs").addEventListener("submit", event => {
  event.preventDefault();
  const observation = senseMode() ? {
    cue:readPair("c0","c1"), sensed:readPair("s0","s1"), available:ports.filter(p => el(p).checked)
  } : null;
  mutate("/api/step", {observation, effects:{a0:readPair("e00","e01"), a1:readPair("e10","e11")}});
});
el("inputs").addEventListener("invalid", e => {
  if (el("environment").contains(e.target)) el("environment").open = true;
}, true);
el("fresh").addEventListener("click", () => mutate("/api/new", {}));
el("history").addEventListener("change", e => { viewing = Number(e.target.value); renderRow(); });
el("raw-kind").addEventListener("change", rawOutput);
el("copy").addEventListener("click", async () => {
  try { await navigator.clipboard.writeText(el("json").textContent); notice("已复制当前显示的 JSON。"); }
  catch { notice("浏览器未允许复制。可在原始输出框中选中文本复制。", true); }
});
document.querySelectorAll('input[name="mode"]').forEach(i => i.addEventListener("change", modeChange));
["s0","s1"].forEach(id => el(id).addEventListener("input", () => { if (!viewing) emptyMeter(); }));
modeChange();
request("/api/state").then(value => {applyState(value, true); toggleBusy(false);})
  .catch(() => notice("未能读取本地实验。请检查启动窗口，然后刷新此页。", true));
