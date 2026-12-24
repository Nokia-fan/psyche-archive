"use strict";

const el = id => document.getElementById(id);
const vocabulary = {
  subject: {
    "测量与信号": ["光照探头", "指示灯", "温度传感器", "压力传感器", "电路", "样品 A", "样品 B"],
    "心理与行为观察": ["受试者甲", "受试者乙", "观察者", "任务 A"],
    "日常环境": ["北窗", "门帘", "房间"]
  },
  predicate: {
    "测量状态": ["检测到强光", "亮起", "温度超过阈值", "压力升高", "导通", "出现振荡", "达到稳态"],
    "心理与行为记录": ["自述紧张", "报告疲劳", "主动求助", "完成任务", "反应时延长", "出现注意转移"],
    "日常观察": ["开着", "晃动", "有人在场"]
  }
};
const examples = {
  observation: {subject:"光照探头", predicate:"检测到强光", negative:false},
  question: {subject:"指示灯", predicate:"亮起", negative:false}
};
const kinds = {observation:"观察", rule:"规则", question:"问题"};
const meanings = {supported:"有依据", contradicted:"有相反依据", conflict:"依据冲突", unknown:"尚不能确定"};
const hints = {
  observation:"填写一次观察到或有人明确报告的状态。连续使用相同的对象词和状态词，内核就能把材料对应起来。",
  rule:"填写你要检验的条件关系。规则会留在本次实验里，条件有依据时才能推出结论。",
  question:"选择你想核对的状态。内核会查找本次实验已有的材料，提问本身不会增加证据。"
};
const customValue = "__type_word__";
let state = null;
let busy = false;
let selectedTurn = 0;
let editors = {};

function makeElement(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function wordPicker(key, labelText) {
  const label = makeElement("label", labelText);
  const select = document.createElement("select");
  const custom = document.createElement("input");
  custom.type = "text";
  custom.placeholder = "输入" + labelText;
  custom.maxLength = 100;
  custom.setAttribute("aria-label","自填" + labelText);
  custom.hidden = true;
  const historyWords = document.createElement("optgroup");
  historyWords.label = "本实验已用词";
  for (const [group, words] of Object.entries(vocabulary[key])) {
    const optgroup = document.createElement("optgroup");
    optgroup.label = group;
    words.forEach(word => optgroup.append(new Option(word, word)));
    select.append(optgroup);
  }
  select.append(historyWords, new Option("自行填词…", customValue));
  label.append(select);
  const wrap = makeElement("div", undefined, "word");
  wrap.append(label, custom);
  select.addEventListener("change", () => {
    custom.hidden = select.value !== customValue;
    if (!custom.hidden) custom.focus();
  });
  return {
    wrap,
    read: () => select.value === customValue ? custom.value.trim() : select.value,
    set(word) {
      const known = [...select.options].some(option => option.value === word && word !== customValue);
      select.value = known ? word : customValue;
      custom.hidden = known;
      if (!known) custom.value = word;
    },
    refresh(words) {
      const old = select.value;
      const base = Object.values(vocabulary[key]).flat();
      historyWords.replaceChildren(...[...words].filter(word => !base.includes(word) && word !== customValue)
        .map(word => new Option(word, word)));
      if ([...select.options].some(opt => opt.value === old)) select.value = old;
      else if (old !== customValue) { select.value = customValue; custom.hidden = false; custom.value = old; }
    }
  };
}

function atomEditor(container, title, initial) {
  const field = makeElement("fieldset", undefined, "atom");
  const legend = makeElement("legend", title);
  const fields = makeElement("div", undefined, "atom-fields");
  const subj = wordPicker("subject","对象");
  const pred = wordPicker("predicate","状态或行为");
  const polarity = makeElement("label", "肯否");
  const negative = document.createElement("select");
  negative.append(new Option("肯定", "positive"), new Option("否定", "negative"));
  polarity.append(negative);
  fields.append(subj.wrap, pred.wrap, polarity);
  field.append(legend, fields);
  el(container).append(field);
  const editor = {
    legend, subj, pred,
    get: () => ({subject:subj.read(), predicate:pred.read(), negative:negative.value === "negative"}),
    set(a) { subj.set(a.subject); pred.set(a.predicate); negative.value = a.negative ? "negative" : "positive"; }
  };
  editor.set(initial);
  return editor;
}

const kind = () => document.querySelector('input[name="kind"]:checked').value;
function draft() {
  const isRule = kind() === "rule";
  const conditions = isRule ? [editors.one.get()] : [];
  if (isRule && el("operator").value !== "one") conditions.push(editors.two.get());
  return {kind:kind(), head:editors.head.get(), conditions, operator:el("operator").value === "any" && isRule ? "any" : "all"};
}

function atomText(a) {
  return (a.subject || "〔对象〕") + (a.negative ? "并非" : "") + (a.predicate || "〔状态〕");
}

function sentence(s) {
  const head = atomText(s.head);
  if (s.kind === "question") return head + "吗？";
  if (s.kind === "rule") return "如果" + s.conditions.map(atomText).join(s.operator === "any" ? "，或者" : "，并且") + "，那么" + head + "。";
  return head + "。";
}

function updateDraft() {
  const s = draft();
  el("conditions").hidden = s.kind !== "rule";
  el("condition-two").hidden = s.conditions.length < 2;
  editors.head.legend.textContent = {rule:"那么，结论是", observation:"我观察到", question:"我想核对"}[s.kind];
  el("kind-hint").textContent = hints[s.kind];
  el("preview").textContent = sentence(s);
  el("submit").disabled = busy || !state;
}

function showNotice(message, error=false) {
  el("notice").textContent = message;
  el("notice").classList.toggle("error", error);
}

async function api(endpoint, body) {
  const options = body === undefined ? {cache:"no-store"} : {
    method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify(body)
  };
  const response = await fetch("/api/language/" + endpoint, options);
  const value = await response.json();
  if (!response.ok) {
    const error = new Error(value.error || "提交失败。");
    error.status = response.status;
    throw error;
  }
  return value;
}

function readRow(turn) {
  selectedTurn = turn;
  el("history").value = String(turn);
  const row = state?.history.find(item => item.turn === turn);
  const s = row?.statement;
  el("raw").hidden = el("evidence-box").hidden = !row;
  el("outcome").textContent = row ? meanings[row.status] : "等待输入";
  el("outcome").dataset.status = row?.status || "";
  el("reading-title").textContent = row ? atomText(s.head) : "还没有提交句子";
  if (!row) {
    el("reading-note").textContent = "提交后，这里会显示内核读到了什么，以及哪些材料支持或反对这句话。";
    return;
  }
  const lead = {rule:"已记下这条规则。", observation:"已记下你提交的观察。", question:"已用现有材料核对这个问题。"}[s.kind];
  const feedback = {
    supported:"已有材料能支持上面的判断。", contradicted:"已有材料支持与上面相反的判断。",
    unknown:"现有材料还不足以确定上面的判断。", conflict:"关于这个判断，现有材料存在正反冲突。"
  };
  el("reading-note").textContent = (turn < state.turn ? "这是第 " + turn + " 轮当时的判断。" : "") + lead + feedback[row.status];
  const evidence = el("evidence");
  evidence.replaceChildren();
  for (const id of row.proof_sources) {
    const source = state.history.find(r => r.source === id);
    const li = makeElement("li");
    li.append(makeElement("b", id), document.createTextNode(source ? sentence(source.statement) : "来源记录"));
    evidence.append(li);
  }
  el("evidence-note").textContent = row.proof_sources.length ? "以上材料编号可在记录中逐条核对。" :
    (s.kind === "rule" && row.status === "unknown" ? "可以继续提交条件中的观察，再提问核对结论。" : "本轮没有可列出的完整证明。");
  el("json").textContent = JSON.stringify(row, null, 2);
  const next = el("followups");
  next.replaceChildren();
  const follow = (label, nextKind, atom) => {
    const button = makeElement("button", label, "quiet");
    button.type = "button";
    button.addEventListener("click", () => {
      document.querySelector('input[name="kind"][value="' + nextKind + '"]').checked = true;
      editors.head.set(atom);
      updateDraft();
      el("preview").scrollIntoView({block:"center"});
      showNotice("句子已填入，核对后可提交。");
    });
    next.append(button);
  };
  if (s.kind === "rule") s.conditions.forEach((atom,i) => follow("填入条件" + (s.conditions.length === 1 ? "" : i+1) + "的观察", "observation", atom));
  follow("填入对这项判断的提问", "question", s.head);
}

function apply(value) {
  state = value;
  const history = el("history");
  const entries = [...state.history].reverse();
  history.replaceChildren(...(entries.length ? entries.map(r => new Option(r.source + " · " + kinds[r.statement.kind], r.turn)) :
    [new Option("暂无记录",0)]));
  history.disabled = !entries.length;
  const list = el("log");
  list.replaceChildren();
  const nouns = new Set(), predicates = new Set();
  for (const r of entries) {
    for (const a of [r.statement.head, ...r.statement.conditions]) {
      nouns.add(a.subject); predicates.add(a.predicate);
    }
    const item = makeElement("li");
    const link = makeElement("button", r.source + " · " + kinds[r.statement.kind]);
    link.type = "button";
    link.addEventListener("click", () => readRow(r.turn));
    item.append(link, document.createTextNode(sentence(r.statement)));
    list.append(item);
  }
  for (const e of Object.values(editors)) { e.subj.refresh(nouns); e.pred.refresh(predicates); }
  el("no-history").hidden = entries.length > 0;
  readRow(state.turn);
  updateDraft();
}

async function send(endpoint, statement) {
  if (busy || !state) return;
  busy = true;
  el("fresh").disabled = true;
  updateDraft();
  showNotice("");
  try {
    const body = {expected_session:state.session_id, expected_turn:state.turn};
    if (statement) body.statement = statement;
    apply(await api(endpoint, body));
    showNotice(statement ? "已提交材料 L" + state.turn + "。" : "已开始新的词汇实验。");
    if (statement && window.matchMedia("(max-width:780px)").matches) el("outcome").scrollIntoView({block:"center"});
  } catch (error) {
    if (error.status === 409 || !error.status) {
      try { apply(await api("state")); showNotice("已重新读取最新记录。请核对后再提交。", true); }
      catch { showNotice("未能连接实验台。请检查本地服务后刷新页面。", true); }
    } else showNotice(error.message, true);
  } finally { busy = false; el("fresh").disabled = false; updateDraft(); }
}

editors = {
  one:atomEditor("condition-one","如果，条件一", examples.observation),
  two:atomEditor("condition-two","条件二", {subject:"电路", predicate:"导通", negative:false}),
  head:atomEditor("head","我观察到", examples.observation)
};
el("statement").addEventListener("input",updateDraft);
el("statement").addEventListener("change",updateDraft);
el("statement").addEventListener("submit", e => {
  e.preventDefault();
  const s = draft();
  if ([...s.conditions,s.head].some(a => !a.subject || !a.predicate)) {
    showNotice("请为每个已启用的条件和结论填上对象与状态。",true);
    return;
  }
  send("step",s);
});
document.querySelectorAll("[data-example]").forEach(button => button.addEventListener("click", () => {
  const example = button.dataset.example;
  document.querySelector('input[name="kind"][value="' + example + '"]').checked = true;
  el("operator").value = "one";
  editors.one.set(examples.observation);
  editors.head.set(example === "observation" ? examples.observation : examples.question);
  updateDraft();
  showNotice("例句已填入，可修改后提交。");
}));
el("fresh").addEventListener("click", () => send("new"));
el("history").addEventListener("change", e => readRow(Number(e.target.value)));
updateDraft();
api("state").then(s => {apply(s); el("fresh").disabled = false;})
  .catch(() => showNotice("未能读取词汇实验。请检查本地服务后刷新页面。",true));
