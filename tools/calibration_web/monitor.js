"use strict";

const get = (id) => document.getElementById(id);
const axes = {
  eros_connection: "联结",
  eros_curiosity: "求知",
  aggression: "攻击性",
  thanatos_compulsion: "强迫",
  thanatos_nirvana: "归寂",
};
const moods = {
  valence: ["情感效价", -1],
  arousal: ["唤醒度", 0],
  social_caution: ["社交谨慎", 0],
  structured_mood: ["互动心境", -1],
  structured_approach: ["互动趋近", 0],
  structured_avoidance: ["互动回避", 0],
  selection_mood: ["合成心境净值", -1],
};
const kinds = {baseline: "基础倾向", learned: "经验修订", object: "对象经历与关联", structured: "互动反馈"};
const affectEvents = {
  communication_understood: "对方确认理解了表达",
  communication_corrected: "对方纠正了表达",
  communication_misunderstood: "对方反馈表达难以理解",
  adopted_understanding: "内核吸收了新的理解",
};
const formatTime = new Intl.DateTimeFormat("zh-CN", {
  hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false,
});
let paused = false;
let timer;
let inFlight = false;

function cell(tag, value, className = "") {
  const el = document.createElement(tag);
  el.textContent = value;
  el.className = className;
  return el;
}

function metric(name, value, min = 0, baseline = null) {
  const row = document.createElement("div");
  row.className = "metric";
  const amount = cell("dd", Number.isFinite(value) ? value.toFixed(3) : "暂无读数", "amount");
  row.append(cell("dt", name), amount);
  if (!Number.isFinite(value)) return row;
  const line = document.createElement("dd");
  line.className = min < 0 ? "scale signed" : "scale";
  line.setAttribute("aria-hidden", "true");
  const bar = document.createElement("progress");
  bar.max = 1;
  if (min < 0) {
    const negative = document.createElement("progress");
    negative.max = 1;
    negative.value = Math.max(-value, 0);
    bar.value = Math.max(value, 0);
    line.append(negative, bar);
  } else {
    bar.value = value;
    line.append(bar);
  }
  if (Number.isFinite(baseline)) {
    const mark = document.createElement("progress");
    mark.className = "baseline";
    mark.max = 1 - min;
    mark.value = baseline - min;
    mark.title = "基线 " + baseline.toFixed(3);
    line.append(mark);
    amount.setAttribute("aria-label", "当前 " + value.toFixed(3) + "，基线 " + baseline.toFixed(3));
  }
  row.append(line);
  return row;
}

function render(state) {
  const now = new Date(state.sampled_at * 1000);
  get("sampled").dateTime = now.toISOString();
  get("sampled").textContent = "读取于 " + formatTime.format(now);
  get("connection").textContent = state.online ? "正式内核在线" : "内核离线，显示已保存的数据";
  const drives = Object.entries(axes).map(([key, name]) =>
    metric(name, state.drives?.[key], 0, state.base_drives?.[key]));
  for (const [label, value] of [["当前加权值", state.weighted_activation], ["保留张力", state.total_tension]]) {
    if (!Number.isFinite(value)) continue;
    const row = document.createElement("div");
    row.className = "metric";
    row.append(cell("dt", label), cell("dd", value.toFixed(3), "amount"));
    drives.push(row);
  }
  get("drives").replaceChildren(...drives);
  get("mood-summary").textContent = state.affect?.summary || "暂无已结算的情感状态。";
  const recent = state.affect?.latest_event;
  const event = get("mood-event");
  event.hidden = !recent;
  if (recent) {
    const signed = (n) => (n > 0 ? "+" : "") + n.toFixed(3);
    const label = affectEvents[recent.event_type] || "情感结算";
    const when = formatTime.format(new Date(recent.created_at * 1000));
    event.textContent = `最近事件 ${when} ${label}（效价 ${signed(recent.delta_v)}，唤醒 ${signed(recent.delta_a)}，谨慎 ${signed(recent.delta_c)}）`;
  }
  get("affect").replaceChildren(...Object.entries(moods).map(([key, [name, min]]) =>
    metric(name, state.affect?.[key], min)));
  const rows = state.preferences.map(({label, value, kind, direct, indirect, approach, avoidance, object_id}) => {
    const line = document.createElement("tr");
    const name = cell("th", label);
    name.scope = "row";
    const numeric = cell("td", (value > 0 ? "+" : "") + value.toFixed(3),
      value === 0 ? "amount" : value > 0 ? "amount approach" : "amount avoid");
    const basis = cell("td", kinds[kind]);
    if (kind === "object") {
      basis.append(cell("small", "直接 " + direct.toFixed(3) + " / 关联 " + indirect.toFixed(3)));
    } else if (kind === "structured" && Number.isFinite(approach) && Number.isFinite(avoidance)) {
      basis.append(cell("small", "趋近 " + approach.toFixed(3) + " / 回避 " + avoidance.toFixed(3)));
      if (object_id?.startsWith("work:")) name.append(cell("small", object_id));
    }
    line.append(name, basis, numeric);
    return line;
  });
  get("preferences").querySelector("tbody").replaceChildren(...rows);
  get("preferences").hidden = !rows.length;
  get("no-preferences").hidden = Boolean(rows.length);
}

async function refresh() {
  if (paused || inFlight) return;
  inFlight = true;
  try {
    const response = await fetch("/api/supervision", {cache: "no-store", signal: AbortSignal.timeout(8000)});
    if (!response.ok) throw new Error("状态不可用");
    const state = await response.json();
    if (!paused) render(state);
  } catch {
    if (!paused) get("connection").textContent = "暂时无法读取，正在重连…";
  } finally {
    inFlight = false;
    if (!paused) timer = setTimeout(refresh, 2500);
  }
}

get("pause").addEventListener("click", () => {
  paused = !paused;
  get("pause").textContent = paused ? "继续更新" : "暂停更新";
  clearTimeout(timer);
  if (paused) get("connection").textContent = "已暂停更新";
  else void refresh();
});
void refresh();
