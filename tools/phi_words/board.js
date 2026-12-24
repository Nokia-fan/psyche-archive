'use strict';

const $ = selector => document.querySelector(selector);
const all = selector => Array.from(document.querySelectorAll(selector));
const groups = {person: '人称', work: '乐句', book: '读物', thing: '事物', place: '地点'};
let desk, words, verbs, selection, slot = 'right', group, busy = false;
let lastAttempt, cooldown, poll, serial = 0, lastLog = '', shownPiece, sound;
const button = (text, fn, selected) => {
  const b = document.createElement('button');
  b.textContent = text;
  b.addEventListener('click', fn);
  if (selected !== undefined) b.setAttribute('aria-pressed', String(selected));
  return b;
};
const el = (tag, text, cls) => {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (text) node.textContent = text;
  return node;
};
const verb = () => verbs.get(selection.verb);
const available = rule => rule.left.some(has) && (rule.right.some(has) || rule.askRight)
  && (selection.mode === 'ask' || (rule.negative && rule.right.some(has)));
const has = kind => Array.from(words.values()).some(w => w.kind === kind);
const matches = (word, kinds) => kinds.includes(words.get(word)?.kind);
const first = kinds => {
  for (const kind of kinds) {
    const w = Array.from(words.values()).find(w => w.kind === kind);
    if (w) return w.key;
  }
};
const mayAsk = side => selection.mode === 'ask' && (side === 'left' ? verb().askLeft : verb().askRight);
const allowedLeft = key => selection.mode === 'ask' || key !== 'you';
const leftFits = (key, rule) => matches(key, rule.left) && allowedLeft(key);
const selectedWork = () => [selection.left, selection.right].map(k => words.get(k)).find(w => w?.kind === 'work');

function makeSelection(mode, work, key) {
  const w = work?.key;
  const obj = w || '音乐';
  const options = {
    wrote: ['?', 'wrote', w],
    source: [w, 'source', '?'],
    change: [w, 'change', '?'],
    like: ['me', 'like', obj],
    seed: ['种子', 'need', mode === 'ask' ? '?' : '水'],
    who: ['?', 'like', obj],
  };
  const [left, relation, right] = options[key || (mode === 'tell' ? 'like' : w ? 'wrote' : 'seed')];
  selection = {mode, left, verb: relation, right, negative: false};
  focusSlot(key || mode === 'tell' ? (w && right === w ? 'right' : 'left') : 'left');
}
function setMode(mode) {
  if (mode === selection.mode) return;
  const work = selectedWork() || desk.works[0];
  if (mode === 'ask' || (verb().negative && selection.left !== 'you'
      && selection.left !== '?' && selection.right !== '?')) {
    selection.mode = mode;
    selection.negative = false;
    focusSlot('verb');
  } else {
    makeSelection(mode, work);
  }
}
function focusSlot(which) {
  slot = which;
  group = words.get(selection[slot])?.kind;
  draw();
}
function choose(key) {
  const work = selectedWork();
  const s = selection;
  if (slot === 'left') {
    s.left = key;
    if (key !== '?' && !leftFits(key, verb())) {
      const rule = Array.from(verbs.values()).find(v => available(v) && leftFits(key, v));
      s.verb = rule.key;
      if (mayAsk('right')) s.right = '?';
    }
    if ((s.right === '?' && (!mayAsk('right') || key === '?')) ||
        (s.right !== '?' && !matches(s.right, verb().right))) {
      s.right = mayAsk('right') && key !== '?' ? '?' : first(verb().right);
    }
    focusSlot('verb');
  } else if (slot === 'verb') {
    s.verb = key;
    const v = verb();
    if (!(leftFits(s.left, v) || (s.left === '?' && mayAsk('left')))) {
      s.left = matches(work?.key, v.left) ? work.key : mayAsk('left') ? '?' : first(v.left);
    }
    if (key === 'wrote' && work) s.right = work.key;
    if ((s.right === '?' && (!mayAsk('right') || s.left === '?')) ||
        (s.right !== '?' && !matches(s.right, v.right))) {
      s.right = (mayAsk('right') && s.left !== '?') ? '?' : first(v.right);
    }
    focusSlot(v.right.length ? 'right' : 'left');
  } else {
    s.right = key;
    if (s.right === '?' && s.left === '?') s.left = first(verb().left);
    draw();
  }
}
function label(side) {
  if (side === 'verb') return selection.negative ? verb().negative : verb().label;
  return selection[side] === '?' ? mayAsk(side) : words.get(selection[side])?.label;
}
function sentence() {
  return ['left','verb','right'].map(label).join('') + $('#suffix').textContent;
}
function draw() {
  const s = selection;
  for (const node of all('[data-mode]')) node.setAttribute('aria-pressed', String(s.mode === node.dataset.mode));
  for (const node of all('[data-slot]')) {
    const side = node.dataset.slot;
    node.querySelector('strong').textContent = label(side);
    node.classList.toggle('long', label(side).length > 9);
    node.setAttribute('aria-pressed', String(slot === side));
  }
  $('#suffix').textContent = s.mode === 'tell' ? '。' : [s.left, s.right].includes('?') ? '？' : '吗？';
  $('#picktitle').textContent = {left:'选择主语', verb:'选择关系', right:'选择对象'}[slot];
  $('#negative').hidden = s.mode === 'ask';
  $('#negative').setAttribute('aria-pressed', String(s.negative));
  $('#negative').textContent = s.negative ? '改成肯定' : '改成否定';
  $('#preview').textContent = sentence();
  $('#hint').textContent = s.mode === 'tell' ? '以你的陈述写入记忆，不要求回答。' :
    s.verb === 'change' ? '询问她已记录的结构比较。' : '只提交问题，等 Φ 自己回答。';
  renderPicker();
  renderScore();
  renderOffers();
  updateStatus();
}
function renderPicker() {
  const list = $('#options'), tabs = $('#groups');
  tabs.replaceChildren();
  list.replaceChildren();
  list.scrollTop = 0;
  if (slot === 'verb') {
    for (const v of verbs.values()) {
      if (!available(v)) continue;
      const b = button(selection.negative ? v.negative : v.label, () => choose(v.key), v.key === selection.verb);
      b.dataset.key = v.key;
      list.append(b);
    }
    return;
  }
  const choices = Array.from(words.values()).filter(w => slot === 'left'
    ? allowedLeft(w.key) && Array.from(verbs.values()).some(v => available(v) && v.left.includes(w.kind))
    : verb().right.includes(w.kind));
  const kinds = Object.keys(groups).filter(k => choices.some(w => w.kind === k));
  if (!kinds.includes(group)) group = kinds[0];
  if (kinds.length === 1 && !mayAsk(slot)) {
    $('#picktitle').textContent = '选择' + groups[group] + '（' + choices.length + '）';
  }
  if (mayAsk(slot)) {
    const b = button(mayAsk(slot), () => choose('?'), selection[slot] === '?');
    b.className = 'question';
    b.dataset.key = '?';
    tabs.append(b);
  }
  for (const k of kinds.length === 1 && !mayAsk(slot) ? [] : kinds) {
    const primary = k === 'person' && kinds.includes('thing');
    const b = button(primary ? '常用' : groups[k], () => { group = k; renderPicker(); }, k === group);
    b.dataset.group = k;
    tabs.append(b);
  }
  const basic = ['音乐', '节奏', '旋律', '种子', '水', '月亮', '时钟', '纸船'];
  const shown = choices.filter(w => w.kind === group || (group === 'person' && basic.includes(w.key)));
  for (const w of shown) {
    const b = button(w.label, () => choose(w.key), w.key === selection[slot]);
    b.dataset.key = w.key;
    if (w.kind === 'work') {
      b.className = 'piece';
      b.textContent = w.label.split(' ')[0];
      if (w.notes.length) b.append(plot(w.notes[0], true));
      b.title = new Date(w.at * 1000).toLocaleString('zh-CN');
      b.setAttribute('aria-label', w.label);
    }
    if (w.kind === 'person') b.append(el('small', w.key === 'me' ? '自己' : 'Φ'));
    list.append(b);
  }
  if (!choices.length) list.append(el('p', '这类问题向 Φ 询问变奏与原句的差别。'));
}

function renderOffers() {
  const lib = $('#starters');
  const w = selectedWork() || desk.works[0];
  lib.replaceChildren();
  const offers = w ? [
    ['wrote', '谁写了这段乐句？'], ['source', '这段乐句取材于什么？'],
    ['change', '变奏改了哪里？'], ['like', '我喜欢这段乐句。']
  ] : [['seed', '种子需要什么？'], ['like', '我喜欢音乐。'], ['who', '谁喜欢音乐？']];
  for (const [key, title] of offers) {
    const b = button(title, () => {
      makeSelection(key === 'like' ? 'tell' : 'ask', w, key);
      if (matchMedia('(max-width: 800px)').matches) $('#sentence').scrollIntoView({block:'nearest'});
    });
    b.dataset.example = key;
    lib.append(b);
  }
}
function plot(notes, mini) {
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  svg.setAttribute('viewBox', '0 0 160 64');
  svg.setAttribute('aria-hidden', 'true');
  const add = (x, y, w, h, r, cls) => {
    const rect = document.createElementNS(svg.namespaceURI, 'rect');
    for (const [k,v] of Object.entries({x,y,width:w,height:h,rx:r,class:cls})) rect.setAttribute(k, v);
    svg.append(rect);
  };
  if (!mini) {
    for (let k=0;k<4;k++) add(0, 10+14*k, 160, 1, 0, 'guide');
    for (let k=0;k<8;k++) add(20*k, 56, 1, 4, 0, 'guide');
  }
  let x = 0;
  const step = 160 / notes.reduce((n, a) => n+a[1], 0);
  for (const [hz, beats] of notes) {
    const y = 52 - 14*(Math.max(1, Math.min(4, hz/220))-1);
    add(x+1, y-(mini ? 6 : 3), Math.max(1, beats*step-3), mini ? 12 : 7, mini ? 3 : 2, 'note');
    x += beats*step;
  }
  return svg;
}
function renderScore() {
  const w = selectedWork();
  if (shownPiece === w?.key) return;
  stopAudio();
  shownPiece = w?.key;
  $('#music').hidden = !w?.notes?.length;
  $('#score').replaceChildren();
  if ($('#music').hidden) return;
  $('#pieceWhen').textContent = w.label;
  for (const notes of w.notes) $('#score').append(plot(notes, false));
}
function stopAudio() {
  const audio = sound;
  sound = undefined;
  if (audio) audio.close().catch(() => {});
  $('#play span').textContent = '试听';
  $('#play').setAttribute('aria-pressed', 'false');
}
async function play() {
  if (sound) return stopAudio();
  const w = selectedWork();
  if (!w?.notes.length) return;
  try {
    const audio = sound = new AudioContext();
    await audio.resume();
    if (sound !== audio) return;
    $('#play span').textContent = '停止';
    $('#play').setAttribute('aria-pressed', 'true');
    let t = audio.currentTime + .04, last;
    for (const notes of w.notes) {
      for (const [hz, beats] of notes) {
        const osc = audio.createOscillator(), gain = audio.createGain(), end = t + .36*beats;
        osc.frequency.value = hz;
        gain.gain.setValueAtTime(0, t);
        gain.gain.linearRampToValueAtTime(.12,t+.015);
        gain.gain.exponentialRampToValueAtTime(.035,end-.045);
        gain.gain.linearRampToValueAtTime(0,end-.012);
        osc.connect(gain).connect(audio.destination);
        osc.start(t);
        osc.stop(end);
        last = osc;
        t = end;
      }
      t += .22;
    }
    last.onended = () => { if (audio === sound) stopAudio(); };
  } catch {
    stopAudio();
    problem('浏览器暂时无法播放，可以继续选词。');
  }
}

const messages = {
  queued:'已送到收件箱', waiting:'已接收，等待 Φ 回答', received:'Φ 已接收这条陈述',
  error:'内核未完成处理', untranslated:'收到回应，暂时无法用词表表达'
};
function updateStatus() {
  const online = Boolean(desk?.online);
  $('#online').textContent = online ? 'Φ 在线' : '暂时离线';
  $('#online').classList.toggle('live', online);
  $('#send').disabled = !online || busy || !selection || cooldown === JSON.stringify(selection);
  $('#send').firstChild.nodeValue = busy ? '发送中 ' :
    lastAttempt?.text === JSON.stringify(selection) ? '重试 ' : '发送 ';
  if (!desk) return;
  const signature = JSON.stringify(desk.turns);
  if (signature === lastLog) return;
  lastLog = signature;
  const log = $('#turns');
  $('#starter').hidden = desk.turns.length > 0;
  log.replaceChildren();
  for (const turn of desk.turns) {
    const entry = el('article');
    entry.dataset.state = turn.state;
    const date = new Date(turn.at * 1000);
    entry.append(el('time', date.toLocaleTimeString('zh-CN', {hour12:false})));
    entry.append(el('p', turn.text, 'original'));
    if (turn.state === 'answered' || turn.state === 'unknown') {
      const reply = el('div', '', 'reply');
      reply.append(el('b','Φ'));
      const text = el('div');
      for (const line of turn.lines) text.append(el('p', line));
      reply.append(text);
      entry.append(reply);
    } else {
      entry.append(el('p', messages[turn.state], 'status'));
    }
    if (turn.state === 'received' && [turn.selection.left,turn.selection.right].every(k => words.has(k))) {
      const follow = button('用这句话提问', () => {
        selection = {...turn.selection, mode:'ask', negative:false};
        focusSlot('right');
        $('#sentence').scrollIntoView({block:'nearest'});
      });
      follow.className = 'follow';
      entry.append(follow);
    }
    log.append(entry);
  }
  log.scrollTop = log.scrollHeight;
}
function problem(text) {
  $('#problem').hidden = !text;
  $('#problem').textContent = text || '';
}
async function request(path, body) {
  const options = {cache:'no-store', signal:AbortSignal.timeout(8000)};
  if (body) Object.assign(options, {method:'POST', headers:{
    'X-Phi-Board':desk.token, 'Content-Type':'application/json'
  }, body:JSON.stringify(body)});
  const response = await fetch('/api/' + path, options);
  const data = await response.json();
  if (!response.ok) {
    const err = new Error(data.error);
    err.code = response.status;
    throw err;
  }
  return data;
}
function schedule(delay) {
  clearTimeout(poll);
  if (document.hidden || busy) return;
  const waiting = desk?.turns.some(t => ['queued','waiting'].includes(t.state));
  const interval = !desk?.online ? 4500 : waiting ? 600 : 20000;
  poll = setTimeout(() => loadDesk(false), delay ?? interval);
}
async function loadDesk(full) {
  if (busy) return;
  const id = ++serial;
  const fresh = full || !desk;
  try {
    const data = await request(fresh ? 'desk' : 'status');
    if (id !== serial) return;
    if (fresh) {
      const old = selection ? [selection.left, selection.right].map(k => words.get(k))
        .filter(w => w?.kind === 'work') : [];
      desk = data;
      for (const w of old) {
        if (!desk.works.some(item => item.key === w.key)) desk.works.push(w);
      }
      words = new Map([...desk.words,...desk.works].map(w => [w.key, w]));
      verbs = new Map(desk.verbs.map(v => [v.key,v]));
      if (!selection) makeSelection('ask',desk.works[0]);
      else draw();
    } else {
      Object.assign(desk, data);
    }
    if (lastAttempt && desk.turns.some(t => t.id === lastAttempt.id)) lastAttempt = null;
    if (!lastAttempt) problem('');
    updateStatus();
  } catch (err) {
    if (id !== serial) return;
    if (desk) desk.online = false;
    updateStatus();
    problem(err.code ? err.message : '选词台暂时连不上，请稍后刷新。');
  } finally {
    if (id === serial) schedule();
  }
}
async function send() {
  if (busy || !desk?.online) return;
  clearTimeout(poll);
  serial++;
  busy = true;
  const text = JSON.stringify(selection);
  if (lastAttempt?.text !== text) lastAttempt = {id:crypto.randomUUID(), text};
  updateStatus();
  problem('');
  try {
    const turn = await request('send', {id:lastAttempt.id, selection:JSON.parse(text)});
    if (!desk.turns.some(t => t.id === turn.id)) desk.turns.push(turn);
    cooldown = text;
    setTimeout(() => { if (cooldown === text) { cooldown = undefined; updateStatus(); } }, 800);
    lastAttempt = null;
    updateStatus();
    if (matchMedia('(max-width: 800px)').matches) $('#turns').scrollIntoView({block:'nearest'});
  } catch (err) {
    problem(err.code ? err.message : '暂时无法确认送达。点重试会复用同一编号。');
    if (err.code === 403) desk.online = false;
  } finally {
    busy = false;
    updateStatus();
    schedule(250);
  }
}
for (const b of all('[data-mode]')) b.onclick = () => { if (selection) setMode(b.dataset.mode); };
for (const b of all('[data-slot]')) b.onclick = () => { if (selection) focusSlot(b.dataset.slot); };
$('#reset').onclick = () => { if (selection) makeSelection(selection.mode, desk.works[0]); };
$('#refresh').onclick = () => loadDesk(true);
$('#negative').onclick = () => { selection.negative = !selection.negative; draw(); };
$('#send').onclick = send;
$('#play').onclick = play;
document.addEventListener('visibilitychange', () => {
  if (document.hidden) clearTimeout(poll);
  else loadDesk(false);
});
window.addEventListener('pagehide',stopAudio);
loadDesk(true);
