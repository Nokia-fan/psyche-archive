"use strict";

const element = (id) => document.getElementById(id);
const goals = { contact: "靠近对方", care: "给对方空间", guard: "自己需要距离" };
const moves = { approach: "靠近", pause: "停下", check: "开口核对", explain: "说明自己的动机" };
const choices = { reciprocate: "回应并靠近", acknowledge: "简短回应", clarify: "询问原意",
  set_boundary: "表达边界", hold: "暂缓回应" };
const hypotheses = { ...goals, undetermined: "暂时分不清" };
const people = { lu: "Lu", Lu: "Lu", phi: "phi" };
const formats = (dict, value) => value == null ? "—" : dict[value] ?? String(value);
const numeric = (value) => typeof value === "number" ? value.toFixed(3) : "—";
let current = null;
let baseline = null;

function part(tag, text, className) {
  const node = document.createElement(tag);
  node.textContent = text;
  if (className) node.className = className;
  return node;
}

function values(person) {
  return Object.fromEntries(Object.keys(goals).map((key) => [key, element(`${person}-${key}`).valueAsNumber]));
}

function actor(value) {
  return formats(people, value);
}

function traceCard(row) {
  const card = document.createElement("section");
  card.className = "notebook";
  card.append(part("h3", `第 ${row.round} 轮 · ${actor(row.speaker)} → ${actor(row.listener)}`));
  card.append(part("p", `动作：${formats(moves, row.move)}。${row.report ? `自述：${formats(goals, row.report)}。` : "没有动机自述。"}`, "kind-hint"));
  const weights = Object.entries(row.estimate?.weights ?? {});
  const reading = weights.length ? " · " + weights.map(([goal, weight]) => `${formats(goals, goal)} ${numeric(weight)}`).join(" · ") : "";
  if (row.estimate) card.append(part("p", `${actor(row.listener)} 的读法：${formats(hypotheses, row.estimate.hypothesis)}${reading}`, "kind-hint"));
  const tendency = ["approach", "pause"].includes(row.move) ? ` · 情感倾向为${formats(choices, row.choice)}` : "";
  card.append(part("p", `${actor(row.listener)} 接下来倾向${formats(moves, row.response)}${tendency} · 不适 ${numeric(row.discomfort)}`, "kind-hint"));
  const target = row.repair_of ?? row.target;
  if (target != null) card.append(part("p", `回到第 ${target} 轮`, "kind-hint"));
  const privateDetails = document.createElement("details");
  privateDetails.append(part("summary", "实验者视图"));
  privateDetails.append(part("p", `${actor(row.speaker)} 的模拟私有动机：${formats(goals, row.private_goal)}。${row.error ? "这一轮出现误判。" : ""}`, "kind-hint"));
  card.append(privateDetails);
  return card;
}

function showRun(where, run) {
  where.replaceChildren(...run.result.trace.map(traceCard));
  if (run.result.revisions?.length) {
    const revisions = document.createElement("details");
    revisions.className = "raw";
    revisions.append(part("summary", "查看读法修正"));
    for (const row of run.result.revisions) {
      revisions.append(part("p", `第 ${row.round} 轮修正第 ${row.target} 轮：${formats(hypotheses, row.old?.hypothesis)} → ${formats(hypotheses, row.new?.hypothesis)}。实验者看到的原动机：${formats(goals, row.actual)}。`, "kind-hint"));
    }
    where.append(revisions);
  }
}

function render() {
  if (current) showRun(element("trace"), current);
  element("save-run").disabled = !current;
  element("comparison").hidden = !baseline;
  if (baseline) {
    const stats = (run) => `核对代价 ${run.input.check_cost}，${run.result.trace.filter((row) => row.error).length} 次误判，${run.result.revisions?.length ?? 0} 次读法修正`;
    element("summary").textContent = `对照：${stats(baseline)}。当前：${stats(current)}。`;
    showRun(element("baseline"), baseline);
  }
}

element("dyad-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const runButton = element("run");
  const notice = element("notice");
  runButton.disabled = true;
  notice.classList.remove("error");
  notice.textContent = "";
  const input = {
    lu: values("lu"), phi: values("phi"),
    check_cost: element("check-cost").valueAsNumber, rounds: element("rounds").valueAsNumber,
  };
  try {
    const response = await fetch("/api/dyad/run", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(input),
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error ?? "模拟运行失败");
    current = { input, result };
    render();
  } catch (error) {
    notice.classList.add("error");
    notice.textContent = error.message;
  } finally {
    runButton.disabled = false;
  }
});

element("save-run").addEventListener("click", () => {
  baseline = current;
  render();
});
element("clear-run").addEventListener("click", () => {
  baseline = null;
  render();
});
for (const button of document.querySelectorAll("[data-cost]")) {
  button.addEventListener("click", () => { element("check-cost").value = button.dataset.cost; });
}
