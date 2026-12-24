"use strict";

const byId = (id) => document.getElementById(id);
const profileKeys = ["recognition", "closeness", "autonomy", "caution"];
const profileLabels = ["重视认可", "重视亲近", "重视自主", "谨慎程度"];
const choices = {
  reciprocate: "回应并靠近", acknowledge: "简短回应", clarify: "询问原意",
  set_boundary: "表达边界", hold: "暂缓回应",
};
const meanings = { sincere: "认真表达", playful: "玩笑", quoted: "引用" };
const audienceLabels = { private: "私下", public: "公开" };
const responseLabels = { offered: "可以稍后回答", pressured: "要求立刻回答" };
const ownerLabel = "Lu · 主人（实验角色）";
const ownerRelationship = 0.85;
const ownerAdmiration = 0.70;
const ownerPerson = "@affect-lab:lu";
const appraisalLabels = {
  wish_pleasure: "愿望满足", wish_discomfort: "愿望受挫", contact_pleasure: "接触愉悦",
  boundary_discomfort: "边界压力", uncertainty_discomfort: "不确定带来的不适", openness: "当下开放倾向",
};
const numeric = (value) => typeof value === "number" ? value.toFixed(3) : "—";
const rapportProfile = { recognition: 0.95, closeness: 0.65, autonomy: 0.35, caution: 0.55 };
const affection = { signal: "approach", context: "direct", text: "我喜欢你", profile: rapportProfile };
const dislikedAffection = { ...affection, person: "乙", relationship: -0.8 };
const ambiguousAffection = { ...affection, person: "演员甲", relationship: 0.8, context: "ambiguous" };
const examples = {
  "owner-affirmation": { role: "owner", signal: "praise", context: "direct", text: "我看见你用心了。", audience: "private" },
  "owner-offered": { role: "owner", signal: "approach", context: "playful", text: "你要不要跟我一起？",
    audience: "private", response_space: "offered" },
  "owner-pressured": { role: "owner", signal: "approach", context: "playful", text: "你要不要跟我一起？",
    audience: "public", response_space: "pressured" },
  "close-affection": { ...affection, person: "甲", relationship: 0.8 },
  "disliked-affection": dislikedAffection,
  "autonomous-affection": { ...dislikedAffection, profile: { ...rapportProfile, autonomy: 0.95 } },
  "ambiguous-affection": ambiguousAffection,
  "quote-correction": {
    ...ambiguousAffection, signal: "clarification", context: "direct", text: "我只是在念台词",
    meaning: "quoted", target: ambiguousAffection,
  },
  familiar: { person: "小林", signal: "praise", context: "direct", relationship: 0.65, text: "你还真厉害。" },
  stranger: { person: "初次见面的人", signal: "praise", context: "direct", relationship: 0, text: "你还真厉害。" },
  quoted: { person: "小林", signal: "praise", context: "quoted", relationship: 0.65, text: "你还真厉害。" },
  check: { person: "小林", signal: "clarification", context: "direct", relationship: 0.65,
    text: "我刚才是在引用别人的原话。", meaning: "quoted" },
};
let state = null;
let selectedRow = null;
let busy = false;
const baselineKey = "psyche.affect.baseline.v1";
const comparisonLabels = ["对象", "原话", "关系初值", "人格", "语境", "愉悦", "不适", "唤醒", "应对"];
let baseline = null;
try {
  const stored = JSON.parse(localStorage.getItem(baselineKey));
  if (Array.isArray(stored) && stored.length === comparisonLabels.length &&
      stored.every((value) => typeof value === "string")) {
    baseline = stored;
    const settingIndex = comparisonLabels.indexOf("语境");
    if (!baseline[settingIndex].includes(" · ")) {
      const legacyPublic = baseline[settingIndex] === "公开场合";
      baseline[settingIndex] = legacyPublic
        ? settingLabel({context: "public"})
        : `${baseline[settingIndex]} · 场合未说明 · 回应空间未说明`;
    }
  }
} catch {
  // Viewing and submitting still work when browser storage is unavailable.
}

function contextLabel(value) {
  if (value === "public") return "公开场合（旧语境）";
  return Array.from(byId("context").options).find((entry) => entry.value === value)?.text ?? value;
}

function settingLabel(input) {
  const audience = input.audience ?? (input.context === "public" ? "public" : "");
  return `${contextLabel(input.context)} · ${audienceLabels[audience] ?? "场合未说明"} · ${responseLabels[input.response_space] ?? "回应空间未说明"}`;
}

function personLabel(input) {
  return input.role === "owner" ? ownerLabel : input.person;
}

function comparisonValues(row) {
  const { input, feeling } = row;
  const relationship = input.admiration === undefined ? String(input.relationship)
    : `${input.relationship} · 仰慕 ${input.admiration}`;
  return [
    personLabel(input), input.text, relationship,
    profileKeys.map((key, index) => `${profileLabels[index]} ${input.profile[key]}`).join(" · "),
    settingLabel(input), numeric(feeling.pleasure), numeric(feeling.discomfort),
    numeric(feeling.arousal), choices[row.choice] ?? row.choice,
  ];
}

function renderComparison() {
  byId("comparison-box").hidden = !baseline;
  const body = byId("comparison-rows");
  body.replaceChildren();
  if (!baseline) return;
  const current = selectedRow ? comparisonValues(selectedRow) : [];
  comparisonLabels.forEach((label, index) => {
    const row = body.insertRow();
    const heading = document.createElement("th");
    heading.scope = "row";
    heading.textContent = label;
    row.append(heading);
    row.insertCell().textContent = baseline[index];
    row.insertCell().textContent = current[index] ?? "—";
  });
}

function notice(message = "", error = false) {
  byId("notice").textContent = message;
  byId("notice").classList.toggle("error", error);
}

function selectable(value, label) {
  return new Option(label, value);
}

function updateInputs() {
  const person = byId("person").value.trim();
  const owner = byId("person-role").value === "owner";
  const samePerson = (input) => owner ? input.role === "owner" : input.role !== "owner" && input.person === person;
  const known = state?.history.find((row) => samePerson(row.input));
  byId("custom-person").hidden = owner;
  byId("person").disabled = owner;
  byId("owner-role-note").hidden = !owner;
  const relation = byId("relationship");
  relation.disabled = owner || Boolean(known);
  if (owner) {
    relation.value = known?.input.relationship ?? ownerRelationship;
    byId("relationship-note").textContent = `预设关系初值 ${relation.value}，主体仰慕倾向 ${known?.input.admiration ?? ownerAdmiration}。`;
  } else {
    if (known) relation.value = known.input.relationship;
    byId("relationship-note").textContent = known
      ? "该人物沿用首次提交时的关系初始值。"
      : "首次出现时使用，−1 表示疏远，0 表示中性，1 表示亲近。";
  }

  const checking = byId("signal").value === "clarification";
  byId("clarification").hidden = !checking;
  const target = byId("clarifies");
  const previous = target.value;
  const candidates = (state?.history ?? []).filter((row) =>
    samePerson(row.input) && row.input.signal !== "clarification" && row.changed);
  target.replaceChildren(...candidates.map((row) =>
    selectable(row.input.id, `${row.input.id} · ${row.input.text.slice(0, 28)}`)));
  if (candidates.some((row) => row.input.id === previous)) target.value = previous;
  if (!candidates.length) target.add(selectable("", "该人物暂无可核对事件"));
  byId("submit").disabled = busy || !state || (checking && !candidates.length);
  byId("fresh").disabled = busy || !state;
  byId("replay").disabled = busy || !selectedRow || Boolean(selectedRow.input.replay_of);
}

function renderRow(row) {
  selectedRow = row;
  renderComparison();
  byId("replay").disabled = busy || !row || Boolean(row.input.replay_of);
  byId("details").hidden = !row;
  byId("choice").textContent = row ? choices[row.choice] ?? row.choice : "等待输入";
  byId("result-text").textContent = row
    ? `${personLabel(row.input)} · ${row.input.text}`
    : "还没有关系体验";
  byId("result-note").textContent = row
    ? (row.duplicate_of
      ? `本次输入与 ${row.duplicate_of} 重合，显示该次记录的情感读数。`
      : `当前解释倾向于${meanings[row.interpretation.hypothesis] ?? row.interpretation.hypothesis}。`)
    : "提交后可查看内核的情感计算、解释与应对选择。";
  if (!row) return;

  for (const key of ["pleasure", "discomfort", "arousal"]) {
    byId(key).textContent = numeric(row.feeling[key]);
  }
  byId("uncertainty").textContent = numeric(row.interpretation.uncertainty);
  const evidence = byId("evidence");
  evidence.replaceChildren();
  function add(label, detail) {
    const item = document.createElement("li");
    const heading = document.createElement("b");
    heading.textContent = label;
    item.append(heading, document.createTextNode(detail));
    evidence.append(item);
  }
  const source = row.evidence;
  const signal = Array.from(byId("signal").options).find((entry) => entry.value === row.input.signal);
  add("输入", `${row.input.id} · ${signal.text} · ${settingLabel(row.input)} · 关系基线 ${row.input.relationship}`);
  if (row.input.role === "owner") {
    add("实验角色", `${ownerLabel} · 主体仰慕倾向 ${row.input.admiration}`);
  }
  add("人格参数", profileKeys.map((key, index) =>
    `${profileLabels[index]} ${numeric(row.input.profile[key])}`).join(" · "));
  if (source.replayed_event) add("沿用", `先前事件 ${source.replayed_event} 的读数，本轮没有叠加情感。`);
  if (source.clarifies_event) {
    add("核对", `对 ${source.clarifies_event} 的补充反馈为「${meanings[source.reported_meaning]}」。`);
    const original = state?.history.find((entry) => entry.input.id === source.clarifies_event);
    const setting = row.effective_context ?? original?.input;
    if (setting) add("原事件语境", settingLabel(setting));
  }
  const weights = (values) => Object.entries(values).map(([key, value]) =>
    `${meanings[key]} ${numeric(value)}`).join(" · ");
  if (row.interpretation.evidence_possibilities) {
    add("材料支持", weights(row.interpretation.evidence_possibilities));
  }
  add("暂定看法", weights(row.interpretation.possibilities));
  if (row.interpretation.history_sources?.length) {
    add("既往核对", row.interpretation.history_sources.join("、"));
  }
  if (row.adaptation) {
    const sources = Object.entries(row.adaptation.sources ?? {}).map(([person, source]) =>
      `${person === ownerPerson ? ownerLabel : person}（${source.events.join("、")}，${numeric(source.adjustment)}）`);
    const explanation = sources.length >= 2 ? sources.join(" · ")
      : "新人物首次出现时，需至少两位其他人物提供过核对反馈";
    add("审慎偏移", `${numeric(row.adaptation.caution_offset)} · ${explanation}`);
  }
  if (row.appraisal) {
    add("评估分量", Object.entries(appraisalLabels).map(([key, label]) =>
      `${label} ${numeric(row.appraisal[key])}`).join(" · "));
    if (row.appraisal.admiration > 0) {
      add("仰慕分量", `愉悦 ${numeric(row.appraisal.admiration_pleasure)} · 不适 ${numeric(row.appraisal.admiration_discomfort)}`);
    }
    if (typeof row.appraisal.response_pressure === "number") {
      add("回应压力", numeric(row.appraisal.response_pressure));
    }
  }
  if (Object.keys(row.choices ?? {}).length) {
    add("应对评分", Object.entries(row.choices).map(([key, value]) =>
      `${choices[key]} ${numeric(value)}`).join(" · "));
  }
  const reconsideration = row.reconsideration;
  if (reconsideration) {
    const initial = choices[reconsideration.initial_choice];
    const current = choices[row.choice];
    add("接近的重估", `初步倾向「${initial}」 · 考虑其他含义后的倾向「${current}」`);
    add("可能的含义", reconsideration.counterfactuals.map((scenario) =>
      `${meanings[scenario.meaning]} ${numeric(scenario.weight)}时较倾向「${choices[scenario.preferred_choice]}」`).join(" · "));
    if (reconsideration.history_sources.length) {
      add("重估参考的核对记录", reconsideration.history_sources.join("、"));
    }
  }
  byId("json").textContent = JSON.stringify(row, null, 2);
}

function render() {
  const history = byId("history");
  history.replaceChildren(...state.history.map((row) =>
    selectable(row.turn, `${row.input.id} · ${personLabel(row.input)}`)));
  if (!state.turn) history.add(selectable("", "暂无记录"));
  history.disabled = !state.turn;
  history.value = state.turn || "";
  const savedProfile = state.history[0]?.input.profile;
  for (const key of profileKeys) {
    if (savedProfile) byId(key).value = savedProfile[key];
    byId(key).disabled = Boolean(savedProfile);
  }
  byId("profile-note").textContent = savedProfile
    ? "本实验的人格参数已固定。可新建实验后更换参数，重复提交同一事件。"
    : "四项取值为 0 到 1，用于实验计算。首轮提交后固定，可新建实验做对照。";
  updateInputs();
  renderRow(state.history.at(-1));
}

async function api(action, event) {
  if (busy) return;
  busy = true;
  updateInputs();
  notice();
  try {
    const response = await fetch(`/api/affect/${action}`, action === "state" ? {} : {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ expected_session: state.session_id, expected_turn: state.turn, event }),
    });
    const json = await response.json();
    if (response.status === 409) {
      const latest = await fetch("/api/affect/state");
      if (latest.ok) {
        state = await latest.json();
        render();
        notice("实验或轮次已改变，已读取最新记录。请检查输入后重新提交。", true);
        return;
      }
    }
    if (!response.ok) throw new Error(json.error ?? "实验台请求失败");
    state = json;
    render();
    if (action === "new") notice("已开始新的关系实验。");
  } catch (error) {
    notice(error.message || "无法读取关系实验", true);
  } finally {
    busy = false;
    updateInputs();
  }
}

byId("event").addEventListener("submit", (e) => {
  e.preventDefault();
  const event = {
    person: byId("person").value, text: byId("text").value,
    signal: byId("signal").value, context: byId("context").value,
    relationship: byId("relationship").valueAsNumber,
    profile: Object.fromEntries(profileKeys.map((key) => [key, byId(key).valueAsNumber])),
  };
  if (byId("person-role").value === "owner") {
    event.role = "owner";
    event.person = ownerLabel;
  }
  for (const field of ["audience", "response_space"]) {
    if (byId(field).value) event[field] = byId(field).value;
  }
  if (event.signal === "clarification") {
    event.clarifies = byId("clarifies").value;
    event.meaning = byId("meaning").value;
  }
  api("step", event);
});
byId("replay").addEventListener("click", () => {
  if (!selectedRow) return;
  const { id, admiration, ...event } = selectedRow.input;
  api("step", { ...event, replay_of: id });
});
byId("save-baseline").addEventListener("click", () => {
  if (!selectedRow) return;
  const next = comparisonValues(selectedRow);
  try {
    localStorage.setItem(baselineKey, JSON.stringify(next));
    baseline = next;
    renderComparison();
    notice("已保存所选记录作为对照。");
  } catch {
    notice("浏览器未能保存对照。", true);
  }
});
byId("clear-baseline").addEventListener("click", () => {
  try {
    localStorage.removeItem(baselineKey);
    baseline = null;
    renderComparison();
    notice("已清除对照。");
  } catch {
    notice("浏览器未能清除对照。", true);
  }
});
byId("fresh").addEventListener("click", () => api("new"));
byId("person").addEventListener("input", updateInputs);
byId("person-role").addEventListener("change", () => {
  if (byId("person-role").value === "custom") byId("relationship").value = 0;
  updateInputs();
});
byId("signal").addEventListener("change", updateInputs);
byId("history").addEventListener("change", () => renderRow(state.history[Number(byId("history").value) - 1]));

for (const button of document.querySelectorAll("[data-example]")) {
  button.addEventListener("click", () => {
    const { profile, role = "custom", target, ...fields } = examples[button.dataset.example];
    const savedProfile = state?.history[0]?.input.profile;
    if (profile && savedProfile && profileKeys.some((key) => profile[key] !== savedProfile[key])) {
      notice("此示例需要另一组人格参数。请先点击「新建关系实验」，再填入示例。");
      return;
    }
    const targetRow = target && state?.history.findLast((entry) => entry.changed && entry.input.role !== "owner" &&
      ["person", "text", "signal", "context"].every((key) => entry.input[key] === target[key]));
    if (target && !targetRow) {
      notice("请先填入并提交「语境含混」的事件，再填写澄清。");
      return;
    }
    if (profile) {
      for (const key of profileKeys) byId(key).value = profile[key];
    }
    byId("person-role").value = role;
    byId("audience").value = "";
    byId("response_space").value = "";
    for (const [field, value] of Object.entries(fields)) byId(field).value = value;
    updateInputs();
    if (targetRow) byId("clarifies").value = targetRow.input.id;
    if (fields.signal === "clarification" && !byId("clarifies").value) {
      notice("请先提交一条该人物的事件，再选择要核对的记录。");
      return;
    }
    if (fields.relationship !== undefined && byId("relationship").valueAsNumber !== fields.relationship) {
      notice("此人物已有不同的关系初值。可更换人物名称，或新建实验后再对照。");
      return;
    }
    notice();
  });
}

api("state");
