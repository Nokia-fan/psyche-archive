"use strict";
const get = id => document.getElementById(id);
const facets = {fairy_tale: "童话体裁", popular_science: "科普用途"};
const decisions = {yes: "有", no: "没有", unknown: "依据不足"};
const usages = {name:"称名", bound_name:"沿用上文的称呼", definition:"定义", work_title:"作品题名", embedded_quote:"引文或台词",
  direct_speech:"直接话语", unresolved_quote:"引号用途待定", simile:"明喻",
  metaphorical_predicate:"暗喻", inscribed_name:"文字标记", named_place:"场所称名"};

function showReferences(mappings) {
  const list = get("reference-list");
  list.replaceChildren();
  if (!mappings.length) {
    list.textContent = "这次阅读没有提取到可定位的词义关系。";
    return;
  }
  const numbers = new Map();
  for (const m of mappings) {
    const item = document.createElement("blockquote");
    const label = document.createElement("strong");
    label.textContent = "「" + m.form + "」 · " + (usages[m.usage] || m.usage);
    const meaning = document.createElement("p");
    meaning.textContent = m.referent ? "原文指向「" + m.referent + "」" : "具体所指待定";
    if (m.object_id) {
      if (!numbers.has(m.object_id)) numbers.set(m.object_id, numbers.size + 1);
      meaning.append(" · 本文对象 " + numbers.get(m.object_id));
      meaning.title = m.object_id;
    }
    if (m.source_role) meaning.append("　引文来源线索为「" + m.source_role + "」");
    const evidence = document.createElement("small");
    evidence.textContent = m.evidence;
    item.append(label, meaning, evidence);
    list.append(item);
  }
}
const reasons = {
  learned_article_features: "判断依据来自正文与历次教学。",
  learned_article_semantics: "这篇正文整体上接近以前教过的文章。下方可以对照原文与教学例子。",
  learned_local_episode: "文中有一段连贯的叙事或解释，为这个判断提供了依据。",
  fragment_without_work_structure: "这段文字给出了一些细节，还看不出整篇作品怎样展开。",
  insufficient_teaching: "这一方面仍缺少可比较的教学例子。",
  contradictory_teaching: "以前对这篇正文的教学相互冲突。",
  insufficient_article_text: "片段太短，无法判断整篇。",
  mixed_or_weak_evidence: "现有线索较弱或指向不同结论。",
  unsupported_context: "当前只学习了认真询问文章体裁的情境。",
};
const body = get("body");
const notice = get("notice");
let version = 0;

body.addEventListener("input", () => {
  version++;
  queryVersion++;
  get("concept-result").textContent = "";
  get("results").hidden = true;
  get("teaching").reset();
  notice.textContent = "";
});

async function submit(event, teach) {
  event.preventDefault();
  if (!body.reportValidity()) return;
  const requestVersion = ++version;
  const content = {text: body.value};
  if (teach) {
    content.labels = Object.fromEntries(Object.keys(facets)
      .filter(key => get(key).value !== "").map(key => [key, get(key).value === "yes"]));
    if (!Object.keys(content.labels).length) {
      notice.textContent = "请至少选择一个想教的方面。";
      return;
    }
  }
  notice.textContent = teach ? "正在保存教学…" : "正在辨读…";
  try {
    const response = await fetch("/api/article/" + (teach ? "teach" : "assess"), {
      method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(content),
    });
    const result = await response.json();
    if (requestVersion !== version) return;
    if (!response.ok) throw new Error(result.error || "请求失败");
    if (teach) {
      notice.textContent = "这次教学已保存。";
      get("results").hidden = true;
      return;
    }
    const columns = [];
    // Python offsets count Unicode code points, including astral characters once.
    const points = Array.from(content.text);
    for (const [key, label] of Object.entries(facets)) {
      const facet = result.facets[key];
      const column = document.createElement("div");
      const heading = document.createElement("h3");
      heading.textContent = label + " · " + decisions[facet.verdict];
      column.append(heading);
      const why = document.createElement("p");
      why.textContent = reasons[facet.reason] || (facet.verdict === "unknown" ? "现有依据不足。" : "依据来自正文和以往教学。");
      column.append(why);
      const excerpts = new Set();
      const evidence = [...(facet.evidence || [])].sort((a, b) => Number(b.feature === "local_episode") - Number(a.feature === "local_episode"));
      for (const e of evidence) {
        if (!e.text) continue;
        let lo = e.start, hi = e.end;
        while (lo > 0 && e.start - lo < 22 && !/[。！？\n]/u.test(points[lo-1])) lo--;
        while (hi < points.length && hi - e.end < 22 && !/[。！？\n]/u.test(points[hi])) hi++;
        const passage = points.slice(lo,hi).join("");
        if (excerpts.has(passage)) continue;
        excerpts.add(passage);
        const quote = document.createElement("blockquote");
        const matched = document.createElement("mark");
        matched.textContent = e.text;
        quote.append(points.slice(lo,e.start).join(""), matched, points.slice(e.end,hi).join(""));
        const direction = document.createElement("small");
        direction.textContent = e.contribution > 0 ? "支持此方面" : "削弱此方面";
        quote.append(document.createElement("br"), direction);
        column.append(quote);
        if (excerpts.size >= 3) break;
      }
      const examples = (facet.supporting_examples || []).filter(item => item.excerpt);
      if (examples.length) {
        const details = document.createElement("details");
        const summary = document.createElement("summary");
        summary.textContent = "查看相近的教学例子";
        details.append(summary);
        for (const example of examples.slice(0, 3)) {
          const passage = document.createElement("p");
          passage.textContent = (example.label ? "曾教为「有」　" : "曾教为「没有」　") + example.excerpt + (example.excerpt_truncated ? "…" : "");
          details.append(passage);
        }
        column.append(details);
      }
      columns.push(column);
    }
    get("facets").replaceChildren(...columns);
    showReferences(result.reference_mappings || []);
    get("raw").textContent = JSON.stringify(result, null, 2);
    get("results").hidden = false;
    notice.textContent = "已参照 " + result.taught_samples + " 篇教学材料。";
  } catch (error) {
    if (requestVersion === version) notice.textContent = error.message;
  }
}
get("reading").addEventListener("submit", event => submit(event, false));
get("teaching").addEventListener("submit", event => submit(event, true));

async function conceptRequest(action, payload) {
  const response = await fetch("/api/article/" + action, {
    method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify(payload),
  });
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || "请求失败");
  return data;
}

function conceptName(concept) {
  const names = concept.designations.filter(n => !Object.keys(n.context || {}).length);
  return (names.find(n => n.language === "zh") || names[0] || concept.designations[0])?.text || concept.id;
}
get("name-teaching").addEventListener("toggle", async () => {
  if (!get("name-teaching").open) return;
  try {
    const {concepts} = await conceptRequest("concepts", {});
    get("concept-target").replaceChildren(...concepts.map(c => new Option(conceptName(c), c.id)));
  } catch (error) { get("concept-result").textContent = error.message; }
});
let queryVersion = 0;
get("concept-form").addEventListener("input", () => { queryVersion++; get("concept-result").textContent = ""; });
get("concept-form").addEventListener("submit", async event => {
  event.preventDefault();
  const current = ++queryVersion;
  const teach = event.submitter?.value === "teach-name";
  const ask = event.submitter?.value === "ask";
  const query = {form:get("concept-form-name").value.trim()};
  const context = get("concept-context").value.trim();
  if (context) query.context = context;
  if (ask) {
    if (!body.reportValidity()) return;
    query.text = body.value;
  }
  if (teach) {
    query.concept_id = get("concept-target").value;
    if (!query.concept_id) return;
  }
  const output = get("concept-result");
  try {
    const reply = await conceptRequest(ask ? "ask" : teach ? "name" : "resolve", query);
    if (queryVersion !== current) return;
    const result = ask ? reply.resolution : reply;
    const names = result.candidates.map(conceptName).join("、");
    const messages = {resolved:"指向「" + names + "」", ambiguous:"有多个可能的所指：" + names,
      context_required:"需要指定语境。候选有 " + names, unknown:"还查不到这个称呼的所指。"};
    output.textContent = (teach ? "已保存。" : "") + messages[result.status];
    if (ask && result.status === "resolved") {
      output.append(reply.assessment ? "。就这篇文章判断：" + decisions[reply.assessment.verdict] : "。这个概念尚无对应的文章判别器。");
    }
  } catch (error) { if (queryVersion === current) output.textContent = error.message; }
});
