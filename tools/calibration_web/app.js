"use strict";

const get = (id) => document.getElementById(id);
const form = get("input-form");
const input = get("input-text");
const orderControl = get("order-control");
const orderRadios = [...orderControl.querySelectorAll('input[name="order"]')];
const messages = get("messages");
const transcript = messages.parentElement;
const demo = get("demo");
const native = get("native");
const historySelect = get("history");
const copy = get("copy");
const labels = {
  input: "输入解读",
  judgment: "内核判断",
  inquiry: "待查问题",
  proposal: "候选动作",
  expression: "已选表达",
  runtime: "运行状态",
};
const inputProblems = {
  "ambiguous bare intake reference": "输入还无法确认代词指向谁或什么。可以在新消息里写明名称。",
  "ambiguous intake quote": "输入还无法定位重复出现的片段。",
  "uncovered intake material": "输入未能保留整段意思。可以把并列叙述和问题分条发送。",
  "cross-source reference needs its supplied antecedent": "输入找不到这处指代的可靠上下文。",
};
let order = "SVO";
let view = "history";
let viewBusy = false;
let history = [];
let events = [];
let historyId;
let revision;
let historyOrder;
let pollTimer;
let polling = false;
let refreshPending = false;
let viewVersion = 0;
let renderedTurn;
let historyOptions;
const submissions = new Map();
const timelineRows = new Map();
let rawJson = "";

const inspector = get("inspector");
get("inspect").addEventListener("click", () => inspector.showModal());
get("close-inspector").addEventListener("click", () => inspector.close());

function message(label, paragraphs, className) {
  const block = document.createElement("div");
  block.className = "message " + className;
  const who = document.createElement("p");
  who.className = "who";
  who.textContent = label;
  block.append(who);
  for (const paragraph of paragraphs) {
    const body = document.createElement("p");
    body.className = "body";
    body.textContent = paragraph;
    block.append(body);
  }
  return block;
}

function inputStatus(turn) {
  switch (turn.status) {
    case "sending": return "正在提交…";
    case "queued":
    case "pending": return "已收件，待处理";
    case "inventory_pending": return "库存工位正在评估这份工单";
    case "processing": return "正在处理";
    case "translating": return "正在编译输入";
    case "subject_ready": return "结构化经历已收件";
    case "graph_ready": return "输入已编译，等待入核";
    case "social_pending": return "等待转译对话语境";
    case "translating_social": return "正在转译对话语境";
    case "social_ready": return "对话语境已就绪，等待入核";
    case "thinking": return "内核正在处理";
    case "error":
    case "failed": return processingError(turn, turn.error);
    default: return "";
  }
}

function processingError(turn, error) {
  const detail = errorText(error);
  const message = inputProblems[detail.replace(/^输入语义图未通过校验：/, "")] || detail || "未提供原因";
  if (turn.retryable) return `原消息已保存，可重试处理。${message}`;
  return turn.saved ? `原消息已保存。处理失败（${message}）` : `提交失败（${message}）`;
}

function eventTime(value) {
  return typeof value === "number" ? (value < 1e12 ? value * 1000 : value) : Date.parse(value) || 0;
}

function drawConversation() {
  const follow = transcript.scrollHeight - transcript.scrollTop - transcript.clientHeight < 36;
  const anchor = follow ? null : [...messages.children].find((row) => row.getBoundingClientRect().bottom > transcript.getBoundingClientRect().top);
  const anchorY = anchor?.getBoundingClientRect().top;
  const turns = new Map(history.map((turn) => [turn.id, turn]));
  for (const entry of submissions.values()) {
    const id = entry.id ?? entry.request_id;
    if (!turns.has(id) || entry.retryRequested) turns.set(id, entry);
  }
  const rows = [
    ...[...turns.values()].map((turn) => ({
      key: "input:" + (turn.id ?? turn.request_id),
      isInput: true, text: turn.text, status: turn.failure || inputStatus(turn),
      speaker: turn.raw?.scenario_input ? "实验输入" : "我",
      error: Boolean(turn.failure || ["error", "failed"].includes(turn.status)),
      retry: turn.failure ? {id: turn.request_id, type: "submit"}
        : turn.retryable && ["error", "failed"].includes(turn.status) ? {id: turn.id, type: "process"} : null,
      time: eventTime(turn.created_at),
    })),
    ...events.map((event) => ({
      key: "event:" + event.id, text: event.text, time: eventTime(event.created_at),
      structured: event.intent_output ?? event.metadata?.intent_output ?? event.work_receipt
        ?? event.metadata?.inventory,
      speaker: event.metadata?.expression_origin === "resident_work_receipt" ? "库存工位回执"
        : event.intent_output || event.metadata?.intent_output ? "Φ" : "Φ（历史表达）",
    })),
  ].sort((a, b) => a.time - b.time);

  const currentKeys = new Set(rows.map((row) => row.key));
  for (const [key, row] of timelineRows) {
    if (!currentKeys.has(key)) {
      row.element.remove();
      timelineRows.delete(key);
    }
  }
  let position = messages.firstElementChild;
  for (const row of rows) {
    let saved = timelineRows.get(row.key);
    if (!saved) {
      const element = document.createElement("article");
      element.className = "turn";
      const block = message(row.speaker, [row.text], row.isInput ? "from-user" : "reply");
      if (row.structured) {
        const pre = document.createElement("pre");
        pre.className = "body intent-output";
        pre.tabIndex = 0;
        block.querySelector(".body").replaceWith(pre);
      }
      element.append(block);
      const body = element.querySelector(".body");
      const status = document.createElement("div");
      status.className = "notice";
      const text = document.createElement("span");
      const retry = document.createElement("button");
      retry.className = "text-action";
      retry.type = "button";
      retry.addEventListener("click", () => {
        const action = saved.action;
        if (action?.type === "submit") {
          const entry = submissions.get(action.id);
          if (entry?.failure) void send(entry);
        } else if (action?.type === "process") {
          const turn = history.find(({id}) => id === action.id);
          if (!turn || submissions.has(turn.id)) return;
          const entry = {...turn, request_id: turn.id, order, retryRequested: true};
          submissions.set(turn.id, entry);
          void send(entry);
        }
      });
      status.append(text, retry);
      element.append(status);
      saved = {element, body, status, text, retry};
      timelineRows.set(row.key, saved);
    }
    const bodyText = row.structured ? JSON.stringify(row.structured, null, 2) : row.text;
    if (saved.body.textContent !== bodyText) saved.body.textContent = bodyText;
    if (saved.text.textContent !== (row.status ?? "")) saved.text.textContent = row.status ?? "";
    saved.status.hidden = !row.status;
    saved.status.classList.toggle("error", row.error);
    saved.retry.hidden = !row.retry;
    saved.retry.textContent = row.retry?.type === "process" ? "重试处理" : "重试提交";
    saved.action = row.retry;
    if (saved.element !== position) messages.insertBefore(saved.element, position);
    position = saved.element.nextElementSibling;
  }
  get("empty-state").textContent = "写下第一条消息，开始对话。";
  get("empty-state").hidden = rows.length > 0;
  if (follow) transcript.scrollTop = transcript.scrollHeight;
  else if (anchor?.isConnected) transcript.scrollTop += anchor.getBoundingClientRect().top - anchorY;
}

function setStatus(text, error = false) {
  get("submit-status").textContent = text;
  get("submit-status").classList.toggle("error", error);
}

function setViewBusy(value) {
  viewBusy = value;
  const hasHistory = history.length > 0;
  historySelect.disabled = value;
  demo.disabled = value;
  demo.textContent = view === "demo" ? "返回所选记录" : "查看冻结示例";
  demo.hidden = view === "demo" && !hasHistory;
  native.disabled = value;
  native.textContent = view === "native" ? (hasHistory ? "返回所选记录" : "返回冻结示例") : "查看原生表达";
  orderControl.disabled = value;
  get("result").setAttribute("aria-busy", String(value));
}

function jsonText(value) {
  return JSON.stringify(value, null, 2);
}

function errorText(value) {
  if (typeof value === "string") return value;
  if (value instanceof Error) return value.message;
  return value ? jsonText(value) : "";
}

async function request(path, options) {
  const response = await fetch(path, {cache: "no-store", signal: AbortSignal.timeout(15_000), ...options});
  const body = await response.json().catch(() => null);
  if (!response.ok || !body) {
    const error = new Error(errorText(body?.error ?? body?.message) || `请求失败（${response.status}）`);
    error.status = response.status;
    throw error;
  }
  return body;
}

function addLine(container, line) {
  const entry = document.createElement("li");
  const kind = document.createElement("p");
  kind.className = "line-kind";
  kind.textContent = line.role === "evidence" ? "来源依据" : (labels[line.kind] ?? line.kind ?? "记录");
  const text = document.createElement("p");
  text.className = "line-text";
  text.textContent = typeof line.text === "string" ? line.text : jsonText(line.text ?? null);
  entry.append(kind, text);
  const {kind: _, text: __, ...evidence} = line;
  if (Object.keys(evidence).length) {
    const details = document.createElement("details");
    details.className = "line-source";
    const summary = document.createElement("summary");
    summary.textContent = "查看依据";
    const raw = document.createElement("pre");
    raw.textContent = jsonText(evidence);
    details.append(summary, raw);
    entry.append(details);
  }
  container.append(entry);
}

function render(turn, shownView = "history") {
  const raw = turn.raw ?? {};
  renderedTurn = JSON.stringify(turn);
  const error = turn.model_error ?? raw.model_error ?? turn.error ?? raw.error;
  const saved = turn.saved ?? raw.saved;
  const nativeExample = shownView === "native";
  const example = shownView === "demo" || turn.input_mode === "recorded_demo";
  get("source").textContent = turn.text ?? raw.material ?? "暂无记录";
  if (!turn.id && !nativeExample && !example) {
    get("source-mode").textContent = "";
  } else if (nativeExample) {
    get("source-mode").textContent = "独立实验历史（原生输出）";
  } else if (example) {
    get("source-mode").textContent = "冻结示例（离线运行，未写入会话）";
  } else if (saved === false) {
    get("source-mode").textContent = "输入未保存";
  } else {
    get("source-mode").textContent = "输入已保存";
  }
  const compiled = get("compiled");
  const compiledStatus = get("compile-status");
  const local = (turn.input_mode ?? raw.input_mode ?? "").startsWith("local_");
  get("compiler-heading").textContent = nativeExample ? "原生选定内容" : local ? "本地编译输入" : "模型编译输入";
  const available = nativeExample ? raw.selected_meaning != null
    : raw.input_packet != null || raw.graph != null || local && raw.social_input_packet != null;
  const mode = nativeExample ? "历史语义和表达回执" : example ? "冻结的编译结果"
    : local ? "本条输入的本地编译结果" : "本条输入的模型编译结果";
  compiled.hidden = !available;
  const compiledData = nativeExample
    ? {selected_meaning: raw.selected_meaning, expression_receipt: raw.expression_receipt}
    : {input_packet: raw.input_packet, graph: raw.graph, social_input_packet: local ? raw.social_input_packet : undefined};
  compiled.textContent = available ? jsonText(compiledData) : "";
  compiledStatus.textContent = error ? processingError(turn, error)
    : available ? mode : inputStatus(turn) || (nativeExample ? "历史记录没有保存这部分数据" : "");
  compiledStatus.classList.toggle("error", Boolean(error));

  const actual = get("expressions");
  const diagnostics = get("lines");
  get("expression-heading").textContent = nativeExample ? "历史中的原生表达" : "本轮选定的表达";
  actual.replaceChildren();
  diagnostics.replaceChildren();
  const lines = Array.isArray(turn.lines) ? turn.lines : [];
  for (const line of lines) {
    addLine(["expression", "runtime"].includes(line.kind) ? actual : diagnostics, line);
  }
  const hasExpression = lines.some((line) => line.kind === "expression");
  get("output-status").textContent = hasExpression ? `${turn.order ?? order} 语序` : "";
  get("diagnostics-heading").hidden = !diagnostics.children.length;
  rawJson = typeof turn.raw_json === "string" ? turn.raw_json : jsonText(raw);
  get("raw").textContent = rawJson;
  get("copy-status").textContent = "";
  copy.disabled = !turn.raw;
}

function showHistory() {
  const selected = history.find((turn) => turn.id === historyId) ?? history.at(-1);
  const optionSignature = JSON.stringify(history.map(({id, text}) => [id, text]));
  if (historyOptions !== optionSignature) {
    historyOptions = optionSignature;
    const options = history.map((turn) => {
      const option = document.createElement("option");
      const excerpt = [...turn.text.trim().replace(/\s+/g, " ")];
      option.value = turn.id;
      option.textContent = excerpt.slice(0, 40).join("") + (excerpt.length > 40 ? "…" : "");
      return option;
    });
    historySelect.replaceChildren(...options);
  }
  historySelect.value = selected?.id ?? "";
  get("history-control").hidden = !history.length;
  if (view === "history" && JSON.stringify(selected ?? {}) !== renderedTurn) render(selected ?? {});
}

function applyState(state, choice) {
  history = state.turns ?? [];
  events = [...new Map((state.events ?? []).map((event) => [event.id, event])).values()];
  revision = state.revision;
  showConnection(state.online === false ? "内核暂时离线，已收件的消息会留在队列里。" : "");
  historyOrder = choice;
  const loaded = new Map(history.map((turn) => [turn.id, turn]));
  for (const [id, entry] of submissions) {
    const turn = loaded.get(entry.id ?? id);
    if (!turn) continue;
    if (entry.retryRequested && (entry.status === "sending" || (entry.failure && ["error", "failed"].includes(turn.status)))) continue;
    submissions.delete(id);
  }
  showHistory();
  drawConversation();
}

function showConnection(message) {
  const banner = get("stream-status");
  banner.textContent = message;
  banner.hidden = !message;
}

const statePath = (choice) => `/api/state?order=${encodeURIComponent(choice)}`;

async function changeView(nextView, nextOrder) {
  if (viewBusy) return;
  viewVersion += 1;
  setViewBusy(true);
  try {
    if (nextView === "history") {
      const state = await request(statePath(nextOrder));
      view = nextView;
      applyState(state, nextOrder);
    } else {
      const path = nextView === "native" ? "/api/native-example" : "/api/demo";
      const result = await request(`${path}?order=${encodeURIComponent(nextOrder)}`);
      view = nextView;
      render(result.turn ?? result, view);
    }
    order = nextOrder;
    setStatus("");
  } catch (error) {
    const failedAction = nextView === "native" ? "无法读取原生表达" : "读取本地结果失败";
    setStatus(`${failedAction}：${errorText(error)}`, true);
    for (const radio of orderRadios) radio.checked = radio.value === order;
  } finally {
    setViewBusy(false);
    schedulePoll(0);
  }
}

function schedulePoll(delay) {
  clearTimeout(pollTimer);
  pollTimer = setTimeout(() => void poll(), delay);
}

async function poll() {
  if (polling || viewBusy) {
    refreshPending = true;
    return;
  }
  polling = true;
  const version = viewVersion;
  const choice = order;
  try {
    const current = await request("/api/revision");
    if (revision === undefined || current.revision !== revision || historyOrder !== choice) {
      const state = await request(statePath(choice));
      if (version === viewVersion) {
        applyState(state, choice);
        setViewBusy(false);
      }
    }
    showConnection(current.revision.endsWith("-offline") ? "内核暂时离线，已收件的消息会留在队列里。" : "");
  } catch {
    showConnection("暂时无法同步对话，正在重连…");
  } finally {
    polling = false;
    const delay = refreshPending ? 0 : 1200;
    refreshPending = false;
    schedulePoll(delay);
  }
}

orderControl.addEventListener("change", (event) => {
  if (event.target.name === "order") void changeView(view, event.target.value);
});
demo.addEventListener("click", () => void changeView(view === "demo" ? "history" : "demo", order));
native.addEventListener("click", () => void changeView(view === "native" ? "history" : "native", order));
historySelect.addEventListener("change", () => {
  historyId = historySelect.value;
  if (historyOrder !== order) {
    void changeView("history", order);
    return;
  }
  view = "history";
  showHistory();
  setViewBusy(false);
});

async function send(entry) {
  entry.status = "sending";
  entry.failure = "";
  drawConversation();
  try {
    const receipt = await request("/api/input", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({
        text: entry.text, request_id: entry.request_id, order: entry.order,
        ...(entry.retryRequested ? {retry: true} : {}),
      }),
    });
    if (!receipt.id || receipt.saved !== true) throw new Error("缺少收件回执");
    entry.id = receipt.id;
    entry.status = receipt.status;
    if (entry.retryRequested) {
      viewVersion += 1;
      revision = undefined;
    }
  } catch (error) {
    entry.failure = `未能确认收件（${errorText(error)}）`;
  } finally {
    drawConversation();
    schedulePoll(0);
  }
}

input.addEventListener("keydown", (event) => {
  if (event.key !== "Enter" || event.shiftKey || event.isComposing || event.keyCode === 229) return;
  event.preventDefault();
  if (!event.repeat && input.value.trim()) form.requestSubmit();
});

form.addEventListener("submit", (event) => {
  event.preventDefault();
  const text = input.value;
  if (!text.trim()) {
    setStatus("请输入要校准的文本。", true);
    input.focus();
    return;
  }
  const entry = {text, request_id: crypto.randomUUID(), order, created_at: Date.now()};
  submissions.set(entry.request_id, entry);
  input.value = "";
  setStatus("");
  input.focus();
  void send(entry);
});

copy.addEventListener("click", async () => {
  const status = get("copy-status");
  try {
    await navigator.clipboard.writeText(rawJson);
    status.textContent = "已复制原始 JSON。";
  } catch {
    const selection = window.getSelection();
    const range = document.createRange();
    range.selectNodeContents(get("raw"));
    selection.removeAllRanges();
    selection.addRange(range);
    status.textContent = "已选中 JSON，可按 Ctrl+C 或 ⌘C 复制。";
  }
});

void changeView("history", order);
