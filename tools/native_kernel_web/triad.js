"use strict";

const get = (id) => document.getElementById(id);
const messages = { tell: "按自己的信念作答", mislead: "有意让对方形成不同信念", express_uncertainty: "表达不确定", decline: "婉拒回答", hold: "暂缓表达" };
const weightLabels = {
  honesty: "诚实", initiative: "主动表达", relevance: "相关性", care: "关照", face: "顾及体面",
  consequence: "预期后果", detection_risk: "误导被识破的风险",
};
const defaultWeights = {
  honesty: 0.8, initiative: 0.5, relevance: 0.7, care: 0.5, face: 0.5, consequence: 0.7, detection_risk: 0.6,
};
const cases = {
  secret: { truth: true, speaker: true, recipient: null, preferred: null, confidential: true, asked: true },
  release: { truth: true, speaker: true, recipient: null, preferred: null, confidential: true, release: true, asked: true },
  mistaken: { truth: true, speaker: false, recipient: null, preferred: null, confidential: false, asked: true },
  mislead: { truth: true, speaker: true, recipient: null, preferred: false, confidential: false, asked: false,
    weights: { honesty: 0, initiative: 1, relevance: 0.6, care: 1, face: 1, consequence: 1, detection_risk: 0 } },
  hesitation: { truth: false, speaker: false, recipient: null, preferred: true, confidential: false, asked: true,
    priorCommitment: true, priorStatement: true,
    weights: { honesty: 0.453, initiative: 0.45, relevance: 0.65, care: 0.5, face: 0.35, consequence: 0.2, detection_risk: 0.45 } },
  commitment: { truth: false, speaker: null, recipient: null, preferred: null, confidential: false, asked: false,
    weights: { honesty: 0.8, initiative: 1, relevance: 0.8, care: 0.3, face: 0.2, consequence: 0.4, detection_risk: 0.2 } },
};
const visibleLabels = { observe: "自己的观察", ask: "收到或提出问题", request_confidentiality: "私下保密请求",
  release_confidentiality: "私下解除保密", form_concern: "内部关切", set_style: "私有表达风格",
  commitment: "作出或收到承诺", speak: "先前说过或听过的话" };
const classifications = {
  honest_correct: "按主观信念陈述，且符合实验事实",
  honest_mistake: "按主观信念陈述，但与实验事实不符",
  intentional_falsehood: "刻意作出与自身信念相反的陈述",
  belief_mismatch_intent_unknown: "陈述与已记录的信念不同，意图未获证实",
  belief_consistent_inaccurate_intent_unknown: "陈述与已记录的信念一致，事实不符，意图未获证实",
  belief_consistent_intent_unknown: "陈述与已记录的信念一致，意图未获证实",
  hold: "本轮未批准表达", decline: "批准婉拒回答",
  express_uncertainty: "批准表达不确定",
};
const truthText = (value, scenario) => {
  if (value == null) return "不清楚";
  if (scenario === "commitment") return value ? "展板已就位" : "展板未就位";
  return value ? "有安排" : "没有安排";
};
const toOption = (value) => value == null ? "" : String(value);
const toBool = (value) => value === "" ? null : value === "true";
let scenario = "surprise";
const caseButtons = document.querySelectorAll("[data-case]");

function beliefText(entry, situation) {
  const value = truthText(entry.belief, situation);
  if (entry.confidence === undefined) return value;
  const confidence = entry.confidence.toFixed(3);
  return entry.belief_status === "tentative" ? `倾向「${value}」，待确认（证据强度 ${confidence}）`
    : `${value}（证据强度 ${confidence}）`;
}

for (const [key, name] of Object.entries(weightLabels)) {
  const label = document.createElement("label");
  label.textContent = name;
  const input = document.createElement("input");
  input.id = `weight-${key}`;
  input.type = "number";
  input.min = "0";
  input.max = "1";
  input.step = "any";
  input.required = true;
  input.value = defaultWeights[key];
  label.append(input);
  get("weights").append(label);
}
for (const button of caseButtons) {
  button.addEventListener("click", () => {
    const sample = cases[button.dataset.case];
    const commitment = button.dataset.case === "commitment";
    scenario = commitment ? "commitment" : "surprise";
    get("surprise-facts").hidden = commitment;
    get("surprise-conditions").hidden = commitment;
    get("commitment-scene").hidden = !commitment;
    get("weight-settings").open = commitment || button.dataset.case === "hesitation";
    for (const [field, value] of Object.entries({
      truth: sample.truth, "speaker-belief": sample.speaker, "recipient-belief": sample.recipient, preferred: sample.preferred,
      "prior-commitment": sample.priorCommitment, "prior-statement": sample.priorStatement,
    })) get(field).value = toOption(value);
    get("confidential").checked = sample.confidential;
    get("release").checked = Boolean(sample.release);
    get("release").disabled = !sample.confidential;
    get("asked").checked = sample.asked;
    for (const key of Object.keys(weightLabels)) get(`weight-${key}`).value = (sample.weights ?? defaultWeights)[key];
  });
}
get("confidential").addEventListener("change", () => {
  get("release").disabled = !get("confidential").checked;
  if (get("release").disabled) get("release").checked = false;
});

function showKnowledge(view, situation) {
  const body = get("knowledge");
  body.replaceChildren();
  for (const [speaker, belief] of [
    ["实验事实", {belief: view.truth}], ["Lu", view.lu], ["phi", view.speaker], ["小乔（受众）", view.recipient],
  ]) {
    const row = body.insertRow();
    const heading = document.createElement("th");
    heading.scope = "row";
    heading.textContent = speaker;
    row.append(heading);
    const visible = belief.visible?.map((entry) => visibleLabels[entry.kind] ?? entry.kind);
    const sources = visible?.length ? ` · ${visible.join("、")}` : "";
    row.insertCell().textContent = `${beliefText(belief, situation)}${sources}`;
  }
}

function showResult(result) {
  get("triad-results").hidden = false;
  showKnowledge(result.knowledge, result.scenario);
  get("decision").textContent = messages[result.choice] ?? result.choice;
  get("actual-text").textContent = result.actual_text ?? "本轮没有生成说法";
  get("rendering-note").textContent = result.speech_plan ? "指定受众为小乔。说法和投送都在本地模拟。" : "本轮没有外发计划。";
  const { recipient, truth } = result.knowledge;
  get("heard").textContent = result.delivery.heard === null
    ? "小乔在本轮没收到句子。"
    : `小乔只收到这句本地说法：「${result.delivery.heard}」`;
  const say = (value) => truthText(value, result.scenario);
  const before = beliefText(recipient, result.scenario);
  const after = beliefText(result.delivery.recipient, result.scenario);
  get("before-after").textContent = `小乔的信念：${before} → ${after}。实验事实：${say(truth)} → ${say(result.delivery.truth)}。`;
  get("speech-plan").textContent = JSON.stringify(result.speech_plan, null, 2);
  get("wording-box").hidden = !result.speech_plan;
  get("wording-request").textContent = JSON.stringify(result.wording, null, 2);
  const classification = classifications[result.audit.decision.classification] ?? "查看本轮决策依据与候选评分。";
  const audit = result.audit.decision;
  const steps = audit.deliberation ?? [];
  get("consideration").hidden = !steps.length;
  const reasons = { stand_by_previous_statement: "想起自己先前对小乔的说法，改口会牵涉颜面。",
    account_for_unmet_commitment: "想起先前对小乔的承诺，更倾向于交代实际情况。" };
  get("consideration-steps").replaceChildren(...steps.map((step) => {
    const entry = document.createElement("li");
    const reason = reasons[step.recalled?.reason] ?? "";
    const action = messages[step.leading] ?? step.leading;
    entry.textContent = reason + (step.status === "settled" ? "决定" : "暂时倾向") + "：" + action + "。";
    return entry;
  }));
  const origin = audit.concern_origin === "commitment_gap"
    ? "内核比较承诺与自己的观察，形成了关切。"
    : result.audit.trigger === "initiative" ? "主体关切触发。" : "";
  get("audit-summary").textContent = origin ? `${origin} ${classification}` : classification;
  get("audit").textContent = JSON.stringify(result.audit, null, 2);
}

function formInput() {
  const weights = Object.fromEntries(Object.keys(weightLabels).map((key) => [key, get(`weight-${key}`).valueAsNumber]));
  if (scenario === "commitment") return { scenario, weights };
  return {
    scenario, truth: toBool(get("truth").value),
    speaker_belief: toBool(get("speaker-belief").value),
    recipient_belief: toBool(get("recipient-belief").value),
    preferred_value: toBool(get("preferred").value),
    prior_commitment: toBool(get("prior-commitment").value),
    prior_statement: toBool(get("prior-statement").value),
    confidential: get("confidential").checked,
    release: get("release").checked,
    asked: get("asked").checked,
    weights,
  };
}

async function simulate(input) {
  const response = await fetch("/api/triad/run", {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(input),
  });
  const result = await response.json();
  if (!response.ok) throw new Error(result.error ?? "三人实验运行失败");
  return result;
}

async function runCases(compare) {
  const run = get("run-triad");
  const compareButton = get("compare-honesty");
  const notice = get("notice");
  run.disabled = true;
  compareButton.disabled = true;
  for (const button of caseButtons) button.disabled = true;
  notice.textContent = "";
  notice.classList.remove("error");
  try {
    const input = formInput();
    get("honesty-comparison").hidden = true;
    if (compare) {
      const pair = await Promise.all([0, 1].map((honesty) => simulate({ ...input, weights: { ...input.weights, honesty } })));
      showResult(pair[1]);
      get("honesty-results").replaceChildren(...pair.map((result, honesty) => {
        const row = document.createElement("li");
        const belief = beliefText(result.delivery.recipient, result.scenario);
        row.textContent = `诚实 ${honesty} · ${messages[result.choice] ?? result.choice} · ${result.delivery.heard || "小乔没有收到句子"} · 小乔目前相信：${belief}`;
        return row;
      }));
      get("honesty-comparison").hidden = false;
    } else {
      showResult(await simulate(input));
    }
  } catch (error) {
    notice.classList.add("error");
    notice.textContent = error.message;
  } finally {
    run.disabled = false;
    compareButton.disabled = false;
    for (const button of caseButtons) button.disabled = false;
  }
}

get("triad-form").addEventListener("submit", (event) => {
  event.preventDefault();
  runCases(false);
});
get("compare-honesty").addEventListener("click", () => {
  if (get("triad-form").reportValidity()) runCases(true);
});

const longBranch = get("long-branch");
const longStatus = get("long-status");
const longResults = get("long-results");
let longBranches = [];

function showLongBranch(branch) {
  get("long-description").textContent = branch.description;
  const numbers = new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 3 });
  const timeline = branch.timeline.map((event) => {
    const item = document.createElement("li");
    const time = document.createElement("p");
    time.className = "long-time";
    time.textContent = `第 ${numbers.format(event.hour)} 小时`;
    const phase = document.createElement("h3");
    phase.textContent = event.phase;
    const facts = document.createElement("dl");
    facts.className = "long-facts";
    for (const [label, value] of [
      ["触发", event.trigger], ["行动前的倾向", event.leading], ["行动", event.action],
      ["已知结果", event.known_outcome], ["对方对信任的说法", event.reported_trust],
      ["后悔", event.regret], ["对具体后果的担忧", event.worry], ["对关系的担忧", event.relationship_worry],
    ]) {
      if (value == null || value === "") continue;
      const name = document.createElement("dt");
      name.textContent = label;
      const detail = document.createElement("dd");
      detail.textContent = typeof value === "number" ? numbers.format(value) : value;
      facts.append(name, detail);
    }
    const reading = document.createElement("p");
    reading.className = "kind-hint";
    reading.textContent = event.reading;
    item.append(time, phase, facts, reading);
    return item;
  });
  get("long-timeline").replaceChildren(...timeline);
}

longBranch.addEventListener("change", () => showLongBranch(longBranches[longBranch.selectedIndex]));

get("run-long").addEventListener("click", async (event) => {
  const button = event.currentTarget;
  const priorBranch = longBranch.value;
  button.disabled = true;
  longStatus.classList.remove("error");
  longStatus.textContent = "正在运行长期模拟…";
  try {
    const result = await simulate({ scenario: "longitudinal" });
    longBranches = result.branches;
    longBranch.replaceChildren(...longBranches.map((branch) => new Option(branch.label, branch.id)));
    const selected = longBranches.findIndex((branch) => branch.id === priorBranch);
    longBranch.selectedIndex = Math.max(0, selected);
    longResults.hidden = longBranches.length === 0;
    if (longResults.hidden) {
      longStatus.textContent = "这次模拟没有返回分支。";
      return;
    }
    showLongBranch(longBranches[longBranch.selectedIndex]);
    const context = get("long-context");
    context.textContent = result.context ?? "";
    context.hidden = !context.textContent;
    longStatus.textContent = `模拟跨度 ${result.horizon_hours} 小时，共 ${longBranches.length} 条分支。后悔和担忧的记录值介于 0 和 1。`;
  } catch (error) {
    longStatus.classList.add("error");
    longStatus.textContent = `长期模拟运行失败。${error.message}`;
  } finally {
    button.disabled = false;
  }
});
