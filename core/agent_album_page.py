"""The page of `image`: the user's past pictures that fit their words, the button that makes one again, larger or neater
(core.agent_enlarge), and the view where a part of one is painted and drawn anew (core.agent_inpaint).

The agent gets numbers from here, never what a picture shows (see core.agent_album). Making one again starts only with the
user's own press on this page, where the cost stands on the button; an agent cannot answer that question for them. The page
has its own key, like the other pages of core.agent_server.
"""
from __future__ import annotations

from contextlib import suppress
from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import re
import threading
import time
from typing import Any
import uuid

SEEN = 15    # seconds after its last question that a page still counts as open
STEP = 60    # pictures per request

HTML = """<!DOCTYPE html>
<html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>NAIA CLI 지난 그림</title><link rel="stylesheet" href="/album.css"></head>
<body>
<header><h1>지난 그림</h1><div id="asked"></div><span id="count" class="dim" role="status"></span>
<label id="veil"><input type="checkbox" id="blur"> 그림 흐리게 보기</label></header>
<p id="notice" role="status" hidden></p>
<main><section id="found" aria-label="찾은 그림"><div id="new" class="grid" aria-label="방금 만든 그림"></div><div id="grid" class="grid"></div><p id="end" class="dim" role="status"></p></section>
<aside aria-label="고른 그림" hidden><button id="large" type="button" aria-label="원래 크기로 보기"></button>
<dl id="facts"></dl><button id="more" type="button" aria-expanded="false">프롬프트 보기</button><div id="text" hidden></div>
<div id="ways" role="group" aria-label="할 일" hidden><button type="button" data-way="again" aria-pressed="true">다시 만들기</button><button type="button" data-way="big" aria-pressed="false">크게</button><button type="button" data-way="fine" aria-pressed="false">다듬기</button></div>
<form id="make" hidden><div id="way-again" class="way"><label><input type="radio" name="seed" value="new" checked> 새 시드로 다른 그림</label>
<label><input type="radio" name="seed" value="same" id="same"> 같은 시드로 똑같이</label>
<div id="many"><span class="dim">장수</span><button id="less" type="button" aria-label="장수 줄이기">&minus;</button><span id="n" role="status">1</span>
<button id="plus" type="button" aria-label="장수 늘리기">+</button></div></div>
<div id="way-big" class="way" hidden><div id="grown"></div><div class="dim">내용은 그대로 두고 2배로 키웁니다.</div></div>
<div id="way-fine" class="way" hidden><label><input type="radio" name="scale" value="1" checked> <span id="size1"></span></label><label><input type="radio" name="scale" value="1.5"> <span id="size1.5"></span></label>
<label for="much">바꾸는 정도</label><div class="line"><span class="dim">조금</span><input id="much" type="range" min="1" max="5" value="2"><span class="dim">많이</span></div>
<div class="dim">그림을 살짝 다시 그리므로 얼굴이나 손이 조금 달라질 수 있습니다.</div></div>
<button id="go" type="submit"></button><p id="paid" class="dim"></p></form>
<p id="why" class="dim"></p><button id="edit" type="button" hidden>일부 고치기</button><p id="nofix" class="dim"></p><p id="done" role="status"></p></aside>
<section id="painting" aria-label="고칠 자리" hidden><div id="tools" role="group" aria-label="칠하는 도구"><button id="back" type="button">목록으로</button>
<button type="button" data-tool="brush" aria-pressed="true">붓</button><button type="button" data-tool="box" aria-pressed="false">네모</button><button type="button" data-tool="rubber" aria-pressed="false">지우개</button>
<label class="dim">굵기 <input id="wide" type="range" min="1" max="20" value="6"></label><button id="clear" type="button">모두 지우기</button></div>
<div id="stage"><canvas id="paint" aria-label="고칠 곳을 칠하는 그림"></canvas></div><p id="hint" class="dim"></p></section>
<form id="fix" class="side" aria-label="바꿀 내용" hidden><label for="change">바꿀 내용</label><textarea id="change" rows="3" placeholder="예: hand holding a mug, five fingers"></textarea>
<p id="filled" class="dim" hidden>에이전트가 채운 글입니다. 고쳐도 됩니다.</p>
<details><summary>전체 프롬프트 고치기</summary><textarea id="whole" rows="8" aria-label="전체 프롬프트"></textarea><p class="dim">없애려는 것이 여기 있으면 지워 주세요. 바꿀 내용이 이 앞에 붙습니다.</p></details>
<label><input type="checkbox" id="focus" checked> 칠한 곳만 크게 그리기</label><p class="dim">손이나 얼굴처럼 작은 곳을 더 또렷하게 그립니다.</p>
<label for="strength">바꾸는 정도</label><div class="line"><span class="dim">조금</span><input id="strength" type="range" min="1" max="10" value="7"><span class="dim">완전히</span></div>
<div class="line"><span class="dim">장수</span><button id="fless" type="button" aria-label="장수 줄이기">&minus;</button><span id="fn" role="status">1</span><button id="fplus" type="button" aria-label="장수 늘리기">+</button></div>
<button id="fgo" type="submit"></button><p id="fpaid" class="dim"></p><p id="fwhy" class="dim"></p><p id="fdone" role="status"></p>
<div id="results" class="grid" aria-label="원본과 결과"></div></form></main>
<footer class="dim">에이전트에게는 찾은 장수와 만든 결과만 전달됩니다. 그림과 프롬프트는 이 화면에만 보입니다.</footer>
<script src="/album.js"></script></body></html>
"""

CSS = """:root{color-scheme:dark;--bg:#16181c;--panel:#1f2227;--line:#33373e;--text:#e6e8eb;--dim:#9aa1ab;--on:#5b9dff}
*{box-sizing:border-box}
[hidden]{display:none!important}
body{margin:0;min-height:100vh;display:flex;flex-direction:column;background:var(--bg);color:var(--text);font:14px/1.5 "Pretendard","Malgun Gothic",system-ui,sans-serif}
header,footer{position:sticky;z-index:2;display:flex;flex-wrap:wrap;gap:6px 10px;align-items:center;padding:10px 18px;background:var(--panel)}
header{top:0;border-bottom:1px solid var(--line)}
footer{bottom:0;border-top:1px solid var(--line)}
h1{margin:0;font-size:15px}
.dim{color:var(--dim);font-size:13px}
#asked{display:flex;flex-wrap:wrap;gap:6px}
.chip{display:inline-flex;align-items:center;gap:4px;padding:1px 4px 1px 10px;border:1px solid #4a4f58;border-radius:12px;background:#2a2e35;font-size:13px;overflow-wrap:anywhere}
.chip.unknown{padding-right:10px;border-style:dashed;color:var(--dim)}
.chip button{padding:0 6px;border:0;border-radius:10px;background:none;color:var(--dim);font:inherit;cursor:pointer}
.chip button:hover{color:var(--text)}
#veil{margin-left:auto;display:inline-flex;align-items:center;gap:6px;font-size:13px;cursor:pointer}
#notice{margin:0;padding:10px 18px;border-bottom:1px solid var(--line)}
main{flex:1;display:grid;grid-template-columns:minmax(0,1fr) 300px}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(150px,1fr));gap:10px;padding:14px 18px 0}
.grid:empty{display:none}
#end{margin:0;padding:14px 18px 20px;text-align:center}
.card{display:flex;flex-direction:column;padding:0;border:1px solid var(--line);border-radius:8px;overflow:hidden;background:var(--panel);color:var(--text);font:inherit;text-align:left;cursor:pointer}
.card:hover{border-color:#4a505a}
.card[aria-pressed=true]{outline:2px solid var(--on);outline-offset:-1px}
.picture,#large{position:relative;display:grid;place-items:center;width:100%;overflow:hidden;background:#101114;color:#6d747e;font-size:13px;text-align:center}
.picture{height:200px}
.picture img,#large img{position:absolute;inset:0;width:100%;height:100%;object-fit:contain}
.veiled .picture img,.veiled #large img{filter:blur(22px)}
.veiled .card:focus-visible .picture img{filter:blur(22px)}
.text{padding:6px 9px 8px;font-size:13px}
.text b{font-weight:600}
aside{position:sticky;top:46px;align-self:start;max-height:calc(100vh - 88px);min-height:calc(100vh - 88px);overflow:auto;padding:16px;background:var(--panel);border-left:1px solid var(--line)}
#large{aspect-ratio:1;padding:0;border:0;border-radius:6px;font:inherit;cursor:zoom-in}
dl{display:grid;grid-template-columns:auto 1fr;gap:2px 14px;margin:12px 0}
dt{color:var(--dim)}dd{margin:0;overflow-wrap:anywhere}
#text{margin:8px 0 0;font-size:13px;overflow-wrap:anywhere;white-space:pre-wrap}
#text h2{margin:10px 0 2px;font-size:13px;color:var(--dim)}
#text p{margin:0}
button:focus-visible,input:focus-visible{outline:2px solid var(--on);outline-offset:2px}
#more,#less,#plus,#go{padding:7px 14px;border:1px solid #4a4f58;border-radius:6px;background:#2a2e35;color:var(--text);font:inherit;cursor:pointer}
#more,#go{width:100%}
#more:hover,#less:hover,#plus:hover{background:#343942}
form{display:grid;gap:6px;margin-top:14px;padding-top:14px;border-top:1px solid var(--line)}
form label{cursor:pointer}
.way{display:grid;gap:6px}
#ways{display:grid;grid-template-columns:repeat(3,1fr);margin-top:14px;border:1px solid #4a4f58;border-radius:6px;overflow:hidden}
#ways button{padding:7px 0;border:0;background:#2a2e35;color:var(--text);font:inherit;cursor:pointer}
#ways button:hover{background:#343942}
#ways button[aria-pressed=true]{background:var(--on);color:#0b1a33}
#ways button:focus-visible{outline-offset:-3px}
#ways+form{margin-top:10px;padding-top:0;border-top:0}
#many{display:flex;align-items:center;gap:8px}
#many button{padding:2px 11px}
#n{min-width:18px;text-align:center}
#go{border-color:var(--on);background:var(--on);color:#0b1a33}
#go:hover{background:#7ab0ff}
#go[aria-disabled=true]{border-color:#4a4f58;background:#2a2e35;color:var(--dim);cursor:default}
aside p{margin:6px 0;overflow-wrap:anywhere}
.side{position:sticky;top:46px;align-self:start;max-height:calc(100vh - 88px);min-height:calc(100vh - 88px);overflow:auto;margin:0;padding:16px;background:var(--panel);border-left:1px solid var(--line);border-top:0;align-content:start}
.side p{margin:0}
.side textarea{width:100%;padding:7px 9px;border:1px solid #4a4f58;border-radius:6px;background:var(--bg);color:var(--text);font:inherit;resize:vertical}
.side summary{cursor:pointer;color:var(--dim)}
.line{display:flex;align-items:center;gap:8px}
.line input{flex:1;min-width:0}
#fn{min-width:18px;text-align:center}
#results{grid-template-columns:repeat(3,1fr);gap:6px;padding:8px 0 0}
#results .picture{height:104px}
#painting{min-width:0;padding:12px 18px}
#tools{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin-bottom:12px}
#tools label{display:inline-flex;align-items:center;gap:6px}
#wide{width:110px}
#next{grid-column:1/-1}
#tools button,.line button,#edit,#fgo,#next{padding:6px 12px;border:1px solid #4a4f58;border-radius:6px;background:#2a2e35;color:var(--text);font:inherit;cursor:pointer}
#tools button:hover,.line button:hover,#edit:hover{background:#343942}
#tools button[aria-pressed=true]{border-color:var(--on);background:var(--on);color:#0b1a33}
#edit{width:100%;margin-top:14px}
#stage{display:grid;place-items:center}
#paint{max-width:100%;max-height:calc(100vh - 210px);border-radius:6px;touch-action:none;cursor:crosshair}
#fgo{width:100%;border-color:var(--on);background:var(--on);color:#0b1a33}
#fgo[aria-disabled=true]{border-color:#4a4f58;background:#2a2e35;color:var(--dim);cursor:default}
textarea:focus-visible,summary:focus-visible{outline:2px solid var(--on);outline-offset:2px}
@media(max-width:820px){.side{position:static;max-height:none;min-height:0;border-left:0;border-top:1px solid var(--line)}#paint{max-height:60vh}main{grid-template-columns:1fr;align-content:start}aside{position:static;order:-1;max-height:none;min-height:0;border-left:0;border-bottom:1px solid var(--line)}
#large{aspect-ratio:auto;height:46vh}.grid{grid-template-columns:repeat(auto-fill,minmax(110px,1fr));padding:12px 12px 0}.picture{height:150px}}
"""

JS = """'use strict';
const key = decodeURIComponent(location.hash.slice(1));
const el = id => document.getElementById(id), aside = document.querySelector('aside');
const ask = (path, options = {}) => fetch('/album-page/' + path, {...options, headers: {'X-NAIA-Page': key}});
function make(tag, text, name) { const node = document.createElement(tag); if (text) node.textContent = text; if (name) node.className = name; return node; }
function notice(text) { el('notice').textContent = text; el('notice').hidden = !text; }
let asked = 0, kept = [], next = 0, loading = false, chosen = '', shown = null, amount = 1, largeUrl = '', failures = 0, gone = false, working = false, pressed = false;
let state = null, fresh = '', turn = 0, way = 'again';

async function picture(kind, id) {
  const answer = await ask(kind + '/' + asked + '/' + id);
  if (!answer.ok) throw new Error();
  return URL.createObjectURL(await answer.blob());
}
function fill(box, url) { const image = make('img'); image.alt = ''; image.src = url; box.replaceChildren(image); }
// Pictures only for cards near the window: a list can have thousands.
const near = new IntersectionObserver(entries => {
  for (const entry of entries) {
    const box = entry.target;
    box.near = entry.isIntersecting;
    if (!box.near) {
      if (box.url) { URL.revokeObjectURL(box.url); box.url = ''; box.replaceChildren(); }
    } else if (!box.url && !box.busy) {
      box.busy = true;
      picture('thumb', box.dataset.id).then(url => { if (box.near && box.isConnected) { box.url = url; fill(box, url); } else URL.revokeObjectURL(url); },
        () => { box.textContent = '파일이 옮겨졌거나 바뀌었습니다.'; }).finally(() => { box.busy = false; });
    }
  }
}, {rootMargin: '900px'});
const atEnd = new IntersectionObserver(entries => { if (entries.some(entry => entry.isIntersecting)) more(); }, {rootMargin: '900px'});

function card(row) {
  const button = make('button', '', 'card'), box = make('span', '', 'picture'), text = make('span', '', 'text');
  button.type = 'button'; button.dataset.id = row.id; button.setAttribute('aria-pressed', String(row.id === chosen));
  box.dataset.id = row.id;
  text.append(make('b', row.number ? String(row.number) : '새 그림'), ' · ' + row.time);
  button.append(box, text);
  button.addEventListener('click', () => choose(row.id));
  near.observe(box);
  return button;
}
async function choose(id) {
  chosen = id; shown = null;
  for (const node of document.querySelectorAll('.card')) node.setAttribute('aria-pressed', String(node.dataset.id === id));
  aside.hidden = false; el('done').textContent = ''; el('why').textContent = ''; el('make').hidden = el('ways').hidden = true; el('go').hidden = true; el('paid').textContent = ''; el('edit').hidden = true; el('nofix').textContent = '';
  el('facts').replaceChildren(); el('text').replaceChildren(); el('large').replaceChildren();
  try {
    const answer = await ask('detail/' + asked + '/' + id);
    if (!answer.ok) throw new Error();
    const row = await answer.json();
    if (chosen !== id) return;
    shown = row;
    el('facts').replaceChildren(...[['만든 때', row.time], ['모델', row.model || row.engine], ['크기', row.width + ' × ' + row.height], ['시드', row.seed]]
      .filter(pair => pair[1] != null && pair[1] !== '').flatMap(pair => [make('dt', pair[0]), make('dd', String(pair[1]))]));
    const parts = [['프롬프트', row.prompt], ...row.people.map((text, at) => ['캐릭터 ' + (at + 1), text]), ['네거티브', row.negative]].filter(pair => pair[1]);
    el('text').replaceChildren(...(parts.length ? parts.flatMap(pair => [make('h2', pair[0]), make('p', pair[1])]) : [make('p', '이 그림에는 프롬프트가 남아 있지 않습니다.')]));
    el('ways').hidden = ![row.again, row.big, row.fine].some(can => can.ok); el('edit').hidden = !row.fix.ok; el('nofix').textContent = row.fix.ok || !row.again.ok ? '' : row.fix.why; el('same').disabled = row.seed == null;
    if (row.seed == null) document.querySelector('input[value=new]').checked = true;
    price();
  } catch { if (chosen === id) el('done').textContent = '그림의 정보를 읽지 못했습니다. 파일이 옮겨졌거나 바뀌었습니다.'; return; }
  try {
    const url = await picture('picture', id);
    if (chosen !== id) { URL.revokeObjectURL(url); return; }
    if (largeUrl) URL.revokeObjectURL(largeUrl);
    largeUrl = url; fill(el('large'), url);
  } catch { if (chosen === id) el('large').textContent = '그림을 읽지 못했습니다.'; }
}
function ask4(name) {   // again, big or fine
  way = name;
  for (const node of document.querySelectorAll('[data-way]')) node.setAttribute('aria-pressed', String(node.dataset.way === way));
  price();
}
function price() {
  if (!shown) return;
  const can = shown[way], legacy = way === 'big' && state && state.making.old === shown.id;
  el('make').hidden = el('go').hidden = !can.ok; el('why').textContent = can.why;
  for (const node of document.querySelectorAll('.way')) node.hidden = node.id !== 'way-' + way;
  if (!can.ok) return;
  el('go').setAttribute('aria-disabled', String(working));
  if (way === 'big') {
    el('grown').textContent = shown.width + ' × ' + shown.height + ' → ' + can.size.join(' × ');
    el('go').textContent = working ? '만들고 있습니다' : (legacy ? '옛 방식으로 키우기 · ' : '2배로 키우기 · ') + '약 ' + (legacy ? can.old : can.anlas) + ' Anlas' + (can.measured ? '' : ' 이상');
    el('paid').textContent = '무료 범위가 없어 항상 Anlas가 듭니다.';
    return;
  }
  if (way === 'fine') {
    for (const node of document.querySelectorAll('input[name=scale]')) {
      const one = can.ways[node.value];
      node.disabled = !one; if (!one && node.checked) document.querySelector('input[name=scale]:not([value="' + node.value + '"])').checked = true;
      el('size' + node.value).textContent = (node.value === '1' ? '같은 크기' : '1.5배 크기') + (one ? ' (' + one.size.join(' × ') + ')' : ' (너무 커서 안 됩니다)');
    }
    const one = can.ways[document.querySelector('input[name=scale]:checked').value];
    el('go').textContent = working ? '만들고 있습니다' : '다듬기 · ' + (one.anlas ? '최대 약 ' : '') + one.anlas + ' Anlas';
    el('paid').textContent = one.anlas < one.if_paid ? 'Opus 구독의 무료 범위입니다. 무료 사용량이 없으면 최대 약 ' + one.if_paid + ' Anlas가 듭니다.' : '';
    return;
  }
  const same = el('same').checked, count = same ? 1 : amount, cost = shown.again.anlas * count, full = shown.again.if_paid * count;
  el('many').hidden = same; el('n').textContent = amount;
  el('go').textContent = working ? '만들고 있습니다' : count + '장 다시 만들기 · ' + (cost ? '약 ' : '') + cost + ' Anlas';
  el('paid').textContent = cost < full ? 'Opus 구독의 무료 범위입니다. 무료 사용량이 없으면 약 ' + full + ' Anlas가 듭니다.' : '';
}
function chips() {
  el('asked').replaceChildren(...state.words.flatMap((word, at) => {
    if (!kept[at]) return [];
    const chip = make('span', word.not ? '제외: ' + word.said : word.said, 'chip'), out = make('button', '\\u00d7');
    chip.title = word.about; out.type = 'button'; out.setAttribute('aria-label', word.said + ' 조건 빼기');
    out.addEventListener('click', () => { kept[at] = false; chips(); reload(); });
    chip.append(out); return [chip];
  }), ...state.unknown.map(word => { const chip = make('span', word, 'chip unknown'); chip.title = '알아듣지 못해 찾는 데 쓰지 않았습니다.'; return chip; }));
}
function reload() {
  turn += 1; next = 0; loading = false; near.disconnect();
  el('grid').replaceChildren(); el('end').textContent = '';
  for (const box of document.querySelectorAll('#new .picture')) near.observe(box);
  more();
}
async function more() {
  if (loading || next === null || !asked) return;
  loading = true;
  const mine = turn;
  try {
    const answer = await ask('list/' + asked + '/' + (kept.map(on => on ? '1' : '0').join('') || '-') + '/' + next);
    if (!answer.ok) throw new Error();
    const page = await answer.json();
    if (mine !== turn) return;
    el('count').textContent = page.total.toLocaleString() + '장을 찾았습니다.';
    el('grid').append(...page.rows.map(card));
    if (next === 0 && (!chosen || pressed === null)) { pressed = false; const first = page.select || (page.rows[0] || {}).id; if (first) choose(first); else aside.hidden = true; }
    next = page.next;
    el('end').textContent = next !== null ? '' : page.total ? '모두 보여 드렸습니다.' : '조건에 맞는 그림이 없습니다. 위의 조건을 빼 보세요.';
  } catch { if (mine === turn) { el('end').textContent = '목록을 읽지 못했습니다. 잠시 뒤에 다시 읽습니다.'; setTimeout(watchEnd, 3000); } return; }
  finally { if (mine === turn) loading = false; }
  if (next !== null) watchEnd();
}
function watchEnd() { atEnd.unobserve(el('end')); atEnd.observe(el('end')); }   // reports again if the end is still in view
function draw(now) {
  const other = now.asked !== asked || now.select !== (state || {}).select;
  const before = state; state = now;
  if (now.asked !== asked) {
    if (editing) closeEdit();
    asked = now.asked; kept = now.words.map(() => true); chosen = ''; fresh = '';
    el('new').replaceChildren(); el('blur').checked = now.blur; document.body.classList.toggle('veiled', now.blur);
    scrollTo(0, 0); chips(); reload();
  } else if (other && now.select) choose(now.select);
  if (other) {
    ask4('again'); amount = now.count; document.querySelector('input[value=' + (now.same ? 'same' : 'new') + ']').checked = true;
  }
  const names = now.made.map(row => row.id).join();
  if (names !== fresh) { fresh = names; el('new').replaceChildren(...now.made.map(card)); }
  working = now.making.state === 'working';
  if (working) el('done').textContent = now.making.of > 1 ? now.making.of + '장 가운데 ' + (now.making.done + 1) + '번째를 만들고 있습니다.' : '만들고 있습니다.';
  else if (before && before.making.state === 'working') {
    if (editing) el('done').textContent = '';
    else if (!now.making.error && now.made.length) choose(now.made[0].id).then(() => { el('done').textContent = now.making.count + '장을 만들었습니다. 목록 맨 앞에 있습니다.'; });
    else el('done').textContent = now.making.error || '만들었습니다.';
  }
  price();
  if (now.fix && now.fix.turn !== turned) { turned = now.fix.turn; const part = now.fix.kind === 'part'; told = now.fix.open ? '' : part ? '고칠 그림을 고른 뒤 [일부 고치기]를 누르면 칠하는 화면이 열립니다.' : (now.fix.kind === 'big' ? '키울' : '다듬을') + ' 그림을 고른 뒤 파란 단추를 눌러 주세요.';
    if (!part) { if (editing) closeEdit(); ask4(now.fix.kind); }
    if (now.fix.open) choose(now.fix.open).then(() => { if (part) openEdit(); }); }
  if (editing) { fixPrice(); results(); }
}
// -- painting a part --
let editing = null, turned = 0, told = '', tool = 'brush', image = null, mask = null, drag = null, fixCount = 1, priced = null, checking = 0, resultNames = '', looking = '';
function repaint() {
  const canvas = el('paint'), pen = canvas.getContext('2d');
  if (!image) return;
  pen.clearRect(0, 0, canvas.width, canvas.height); pen.drawImage(image, 0, 0, canvas.width, canvas.height);
  if (looking) return;
  pen.globalAlpha = 0.5; pen.drawImage(mask, 0, 0); pen.globalAlpha = 1;
  if (drag && tool === 'box') { pen.strokeStyle = '#5b9dff'; pen.lineWidth = 2; pen.strokeRect(drag.from[0], drag.from[1], drag.to[0] - drag.from[0], drag.to[1] - drag.from[1]); }
}
async function load(id) {
  const url = await picture('picture', id), node = new Image();
  try { await new Promise((good, bad) => { node.onload = good; node.onerror = bad; node.src = url; }); return node; } finally { setTimeout(() => URL.revokeObjectURL(url), 1000); }
}
async function openEdit(carried) {
  if (!shown || !shown.fix.ok) { if (shown) notice(shown.fix.why); return; }
  const row = shown, wish = state.fix || {};
  let node;
  try { node = await load(row.id); } catch { el('done').textContent = '그림을 읽지 못했습니다.'; return; }
  if (shown !== row) return;
  image = node; editing = row; looking = ''; resultNames = null; priced = null;
  const canvas = el('paint'), scale = Math.min(1, 1216 / Math.max(row.width, row.height));
  canvas.width = Math.round(row.width * scale); canvas.height = Math.round(row.height * scale);
  mask = make('canvas'); mask.width = canvas.width; mask.height = canvas.height;
  const mine = !wish.open || wish.open === row.id;
  el('change').value = typeof carried === 'string' ? carried : mine ? wish.change || '' : ''; el('filled').hidden = typeof carried === 'string' || !el('change').value; el('whole').value = row.fix.prompt; el('fwhy').textContent = row.fix.why; el('fdone').textContent = '';
  el('hint').textContent = '고칠 곳을 칠해 주세요. 칠하지 않은 곳은 그대로 남습니다.';
  el('found').hidden = aside.hidden = true; el('painting').hidden = el('fix').hidden = false;
  scrollTo(0, 0); repaint(); results(); check();
}
function closeEdit() { editing = null; el('painting').hidden = el('fix').hidden = true; el('found').hidden = aside.hidden = false; }
function painted() {   // one point for 8 x 8 pixels of the picture
  const wide = Math.ceil(editing.width / 8), high = Math.ceil(editing.height / 8), small = make('canvas');
  small.width = wide; small.height = high;
  const pen = small.getContext('2d', {willReadFrequently: true});
  pen.imageSmoothingQuality = 'high'; pen.drawImage(mask, 0, 0, editing.width / 8, editing.height / 8);
  const data = pen.getImageData(0, 0, wide, high).data;
  let out = '';
  for (let at = 3; at < data.length; at += 4) out += data[at] > 90 ? '1' : '0';
  return out;
}
function wanted() {
  return {asked, id: editing.id, mask: painted(), change: el('change').value, prompt: el('whole').value, strength: el('strength').value / 10, focus: el('focus').checked, count: fixCount};
}
function check() { clearTimeout(checking); priced = null; fixPrice(); checking = setTimeout(async () => {
  if (!editing) return;
  const given = wanted(), answer = await ask('fix-price', {method: 'POST', body: JSON.stringify(given)}).catch(() => null), row = answer ? await answer.json().catch(() => null) : null;
  if (editing && editing.id === given.id) { priced = row && row.error !== undefined && !row.why ? {why: '비용을 읽지 못했습니다.'} : row; fixPrice(); }
}, 350); }
function fixPrice() {
  const ready = priced && !priced.why && !working;
  el('fn').textContent = fixCount;
  const cost = priced && !priced.why ? priced.anlas * fixCount : 0;
  el('fgo').textContent = working ? '만들고 있습니다' : priced && !priced.why ? '칠한 곳 다시 그리기 · ' + fixCount + '장 · ' + (cost ? '약 ' : '') + cost + ' Anlas' : '칠한 곳 다시 그리기';
  el('fgo').setAttribute('aria-disabled', String(!ready));
  el('fpaid').textContent = priced && priced.why ? priced.why : priced && priced.anlas < priced.if_paid ? 'Opus 구독의 무료 범위입니다. 무료 사용량이 없으면 약 ' + priced.if_paid * fixCount + ' Anlas가 듭니다.' : '';
  if (working) el('fdone').textContent = el('done').textContent; else if (state.making.state !== 'none' && el('fdone').textContent) el('fdone').textContent = state.making.error || (state.making.count + '장을 만들었습니다. 아래에서 원본과 비교해 보세요.');
}
function results() {
  const made = state.made.filter(row => row.base === editing.id), names = made.map(row => row.id).join() + looking;
  if (names === resultNames) return;
  resultNames = names;
  el('results').replaceChildren(...(made.length ? [{id: editing.id, label: '원본'}, ...made.map((row, at) => ({id: row.id, label: '결과 ' + (made.length - at)}))] : []).map(row => {
    const button = make('button', '', 'card'), box = make('span', '', 'picture'), current = row.id === (looking || editing.id);
    button.type = 'button'; box.dataset.id = row.id; button.setAttribute('aria-pressed', String(current)); button.append(box, make('span', row.label, 'text'));
    button.addEventListener('click', async () => {
      const node = await load(row.id).catch(() => null);
      if (!node || !editing) return;
      image = node; looking = row.id === editing.id ? '' : row.id; repaint(); results();
      el('hint').textContent = looking ? '결과를 보고 있습니다. [이어서 고치기]를 누르면 이 결과를 다시 칠할 수 있습니다.' : '고칠 곳을 칠해 주세요. 칠하지 않은 곳은 그대로 남습니다.';
    });
    near.observe(box); return button;
  }));
  if (looking) { const next = make('button', '이어서 고치기'); next.type = 'button'; next.id = 'next'; next.addEventListener('click', () => { const text = el('change').value; choose(looking).then(() => openEdit(text)); }); el('results').append(next); }
}
function spot(event) { const box = el('paint').getBoundingClientRect(); return [(event.clientX - box.left) * mask.width / box.width, (event.clientY - box.top) * mask.height / box.height]; }
function stroke(from, to) {
  const pen = mask.getContext('2d');
  pen.globalCompositeOperation = tool === 'rubber' ? 'destination-out' : 'source-over';
  pen.strokeStyle = '#5b9dff'; pen.lineCap = 'round'; pen.lineWidth = el('wide').value / 100 * Math.max(mask.width, mask.height) * 1.2;
  pen.beginPath(); pen.moveTo(...from); pen.lineTo(to[0] + 0.01, to[1]); pen.stroke();
}
el('paint').addEventListener('pointerdown', event => {
  if (!editing || looking || event.button) return;
  drag = {from: spot(event), to: spot(event)}; el('paint').setPointerCapture(event.pointerId);
  if (tool !== 'box') stroke(drag.from, drag.from); repaint();
});
el('paint').addEventListener('pointermove', event => {
  if (!drag) return;
  const now = spot(event);
  if (tool !== 'box') { stroke(drag.to, now); }
  drag.to = now; repaint();
});
for (const name of ['pointerup', 'pointercancel']) el('paint').addEventListener(name, () => {
  if (!drag) return;
  if (tool === 'box' && name === 'pointerup') { const pen = mask.getContext('2d'); pen.globalCompositeOperation = 'source-over'; pen.fillStyle = '#5b9dff'; pen.fillRect(drag.from[0], drag.from[1], drag.to[0] - drag.from[0], drag.to[1] - drag.from[1]); }
  drag = null; repaint(); check();
});
for (const node of document.querySelectorAll('[data-tool]')) node.addEventListener('click', () => { tool = node.dataset.tool; for (const other of document.querySelectorAll('[data-tool]')) other.setAttribute('aria-pressed', String(other === node)); });
el('clear').addEventListener('click', () => { mask.getContext('2d').clearRect(0, 0, mask.width, mask.height); if (!looking) el('hint').textContent = '고칠 곳을 칠해 주세요. 칠하지 않은 곳은 그대로 남습니다.'; repaint(); check(); });
el('edit').addEventListener('click', () => openEdit());
el('back').addEventListener('click', closeEdit);
el('focus').addEventListener('change', check);
el('fless').addEventListener('click', () => { fixCount = Math.max(1, fixCount - 1); fixPrice(); });
el('fplus').addEventListener('click', () => { fixCount = Math.min(FIXES, fixCount + 1); fixPrice(); });
el('fix').addEventListener('submit', async event => {
  event.preventDefault();
  if (gone || working || pressed || !editing || !priced || priced.why) return;
  pressed = true;
  const answer = await ask('fix', {method: 'POST', body: JSON.stringify(wanted())}).catch(() => null);
  pressed = false;
  if (answer && answer.ok) { working = true; el('done').textContent = '만들고 있습니다.'; state = {...state, making: {state: 'working', done: 0, of: fixCount}}; fixPrice(); el('fdone').textContent = '만들고 있습니다.'; }
  else el('fdone').textContent = answer && answer.status === 409 ? '앞의 그림을 만들고 있거나 목록이 방금 바뀌었습니다. 잠시 뒤에 다시 눌러 주세요.' : '시작하지 못했습니다. 다시 눌러 주세요.';
});
async function poll(again = true) {
  try {
    const answer = await ask('state');
    if (answer.status === 403) { notice('이 주소는 더 이상 쓸 수 없습니다. 에이전트에게 다시 찾아 달라고 해 주세요.'); gone = true; return; }
    if (!answer.ok) throw new Error();
    draw(await answer.json());
    failures = 0; notice(editing ? '' : told);
  } catch {
    failures += 1;
    if (failures > 2) notice('CLI 서버가 끝났습니다. 그림은 그대로 있습니다. 에이전트에게 다시 찾아 달라고 해 주세요.');
  }
  if (again) setTimeout(poll, failures > 2 ? 10000 : 2000);
}
el('more').addEventListener('click', () => {
  const open = el('text').hidden; el('text').hidden = !open;
  el('more').textContent = open ? '프롬프트 접기' : '프롬프트 보기'; el('more').setAttribute('aria-expanded', String(open));
});
el('large').addEventListener('click', () => { if (largeUrl) window.open(largeUrl, '_blank', 'noopener'); });
el('blur').addEventListener('change', () => {
  document.body.classList.toggle('veiled', el('blur').checked);
  ask('blur', {method: 'POST', body: JSON.stringify({on: el('blur').checked})}).catch(() => null);
});
for (const node of document.querySelectorAll('[data-way]')) node.addEventListener('click', () => ask4(node.dataset.way));
for (const node of document.querySelectorAll('input[name=seed],input[name=scale]')) node.addEventListener('change', price);
el('less').addEventListener('click', () => { amount = Math.max(1, amount - 1); price(); });
el('plus').addEventListener('click', () => { amount = Math.min(MOST, amount + 1); price(); });
el('make').addEventListener('submit', async event => {
  event.preventDefault();
  if (gone || working || pressed || !shown || !shown[way].ok) return;
  pressed = true; told = ''; notice('');
  const same = el('same').checked, given = way === 'again' ? {same, count: same ? 1 : amount} : way === 'big' ? {kind: 'big', old: state.making.old === shown.id}
    : {kind: 'fine', scale: Number(document.querySelector('input[name=scale]:checked').value), strength: el('much').value / 10};
  const answer = await ask(way === 'again' ? 'make' : 'rework', {method: 'POST', body: JSON.stringify({asked, id: shown.id, ...given})}).catch(() => null);
  pressed = false;
  if (answer && answer.ok) { working = true; price(); el('done').textContent = '만들고 있습니다.'; state = {...state, making: {state: 'working', done: 0, of: 1}}; }
  else el('done').textContent = answer && answer.status === 409 ? '앞의 그림을 만들고 있거나 목록이 방금 바뀌었습니다. 잠시 뒤에 다시 눌러 주세요.' : '시작하지 못했습니다. 다시 눌러 주세요.';
});
window.addEventListener('hashchange', () => location.reload());
poll();
"""


def _files() -> dict[str, tuple[str, str]]:
    from core.agent_album import MOST
    from core.agent_inpaint import MOST as FIXES
    return {"/album": ("text/html; charset=utf-8", HTML), "/album.css": ("text/css; charset=utf-8", CSS),
            "/album.js": ("text/javascript; charset=utf-8", JS.replace("MOST", str(MOST)).replace("FIXES", str(FIXES)))}


FILES = _files()
_KINDS = {".png": "png", ".jpg": "jpeg", ".jpeg": "jpeg", ".webp": "webp"}


class Board:
    """The question that one session's page shows now, and what was made from it."""

    def __init__(self, source: Any, plan: dict[str, Any], album: Any, request: dict[str, Any]):
        self.source, self.plan, self.album, self.asked = source, plan, album, int(time.time() * 1000)
        self.env = dict(request.get("env") or {})   # of the caller; making a picture runs as if they had asked for it
        self.seen = -SEEN - 1.0
        self.select = ""
        self.made: list[Any] = []
        self.making: dict[str, Any] = {"state": "none"}
        self.guard = threading.Lock()
        self.kept = "1" * len(plan["conditions"])
        self.looking = ""                    # what the user has open: "this one"
        self.bases: dict[str, str] = {}      # a changed picture -> the one it was made from
        self.fix: dict[str, Any] | None = None
        self.own: set[str] = set()           # files of this conversation, which the agent knows
        self.told: list[str] = []            # what it is called there: g5
        self._rows: tuple[str, list[int]] = ("", [])

    def rows(self, kept: str) -> list[int]:
        """The list with only these conditions left; "3번" of the user means the one on the page."""
        with self.guard:
            if self._rows[0] != kept + "|":
                self._rows = kept + "|", self.album.find([wish for wish, on in zip(self.plan["conditions"], kept) if on == "1"])
            self.kept = kept
            return self._rows[1]

    def picture(self, name: str) -> Any:
        rows, at = (self.made, name[1:]) if name.startswith("n") else (self.album.pictures, name)
        return rows[int(at)] if at.isdecimal() and int(at) < len(rows) else None


def when(stamp: float) -> str:
    then, today = datetime.fromtimestamp(stamp), datetime.now().date()
    day = {today: "오늘", today - timedelta(days=1): "어제"}.get(then.date()) or (f"{then.year}년 " if then.year != today.year else "") + f"{then.month}월 {then.day}일"
    return f"{day} {then:%H:%M}"


def _blur_file(source: Any) -> Path:
    return source.cache_dir / "agent_server" / "album.json"


def _blur(source: Any) -> bool:
    try:
        return json.loads(_blur_file(source).read_text(encoding="utf-8")).get("blur") is True
    except (OSError, ValueError, AttributeError):
        return False


# -- the answer for the agent --

HIDDEN = "You are not told what is in the pictures or their prompts, and some may be adult. Do not guess, describe or look for them"
TO_USER = ("In the user's language, in one or two plain sentences: how many were found and that they are open in their browser (give the address if `page` says it did not open), where they can click "
           "one to see it large and press the blue button to make it again. If they asked what is in a picture, say that you cannot see it")


def show(owner: Any, job: Any, payload: dict[str, Any]) -> tuple[dict[str, Any], int]:
    """`image` was read: put its answer on the session's page. Runs in the server's worker thread."""
    from core.agent_album import Album, AlbumError, kept_elsewhere
    from core.agent_character_page import _source
    plan = payload["result"].pop("album")
    if plan.get("fix"):
        return _show_fix(owner, job, payload, plan)
    old = owner.albums.get(job.session)
    try:
        if plan["number"] and not plan["conditions"]:
            if old is None:
                raise AlbumError("no_list", "No list of pictures is open yet. Ask the user which picture they mean (when it was made, who or what is on it), then call this with their words")
            board = old
        elif old is not None and old.plan["words"] == plan["words"] and old.making["state"] != "none":
            board = old   # asked again to hear what became of it
        elif plan["unknown"] and not plan["conditions"]:
            raise AlbumError("not_understood", "None of these words could be used to find a picture: " + ", ".join(plan["unknown"])
                             + ". Ask the user when it was made or what is on it (a character, clothes, a place)")
        else:
            source = _source(owner, plan["folder"])
            board = Board(source, plan, Album(source, kept_elsewhere(owner.session(job.session))), job.request)
        result = _answer(owner, job.session, board, plan, old)
    except AlbumError as exc:
        return {**{key: value for key, value in payload.items() if key != "result"}, "ok": False,
                "error": {"code": exc.code, "message": str(exc), **({"details": exc.details} if exc.details else {})}}, 2
    return {**payload, "result": result}, 0


WORK_USER = ("In the user's language, in one or two plain sentences: {what} is open in their browser (give the address if `page` says it did not open){do}, and starts with the blue button. "
             "The price is on the button")
FIX_USER = ("In the user's language, in one or two plain sentences: {what} is open in their browser (give the address if `page` says it did not open); they paint over the place to change, look at "
            "the text beside it and press the blue button. The price is on the button")


def _show_fix(owner: Any, job: Any, payload: dict[str, Any], plan: dict[str, Any]) -> tuple[dict[str, Any], int]:
    """`image` with something to change: the picture opens in the view where a part of it is painted, or beside the button for larger or neater."""
    from core.agent_album import Album, AlbumError, kept_elsewhere
    from core.agent_character_page import _source
    old, wish = owner.albums.get(job.session), plan["fix"]
    own = [*kept_elsewhere(owner.session(job.session)), *([wish["file"]] if wish.get("file") else [])]
    try:
        if plan["unknown"] and not plan["conditions"] and not plan["number"]:
            raise AlbumError("not_understood", "These words did not say which picture: " + ", ".join(plan["unknown"]) + ". Ask the user when it was made or what is on it")
        if old is not None and old.plan["words"] == plan["words"] and old.making["state"] != "none" and old.fix and (old.fix["kind"], old.fix["change"]) == (wish["kind"], wish["change"]) \
                and wish.get("file") in (None, old.fix.get("file")):   # the same words may be about another picture
            board = old   # asked again to hear what became of it
        elif old is not None and (plan["number"] and not plan["conditions"] or not (plan["conditions"] or wish.get("file")) and old.looking and time.monotonic() - old.seen < SEEN):
            board = old   # number 3 of the list, or the one that is open
            select = str(board.rows(board.kept)[plan["number"] - 1]) if plan["number"] and plan["number"] <= len(board.rows(board.kept)) else board.looking
            if plan["number"] and plan["number"] > len(board.rows(board.kept)):
                raise AlbumError("number_not_found", f"The list on the page has {len(board.rows(board.kept))} pictures, so there is no number {plan['number']}")
            board.select, board.plan["words"], board.making = select, plan["words"], board.making if board.making["state"] == "working" else {"state": "none"}
            board.fix = {**wish, "turn": time.time_ns() // 1_000_000, "open": select}
        else:
            if plan["number"] and not plan["conditions"]:
                raise AlbumError("no_list", "No list of pictures is open. Ask the user which picture they mean (when it was made, who or what is on it)")
            source = _source(owner, plan["folder"])
            if not (plan["conditions"] or wish.get("file")):
                plan["conditions"] = [{"kind": "newest", "count": 1, "said": "최근 1장"}]
            board = Board(source, plan, Album(source, own), job.request)
            rows = board.rows(board.kept)
            if file := wish.get("file"):
                key = os.path.normcase(os.path.abspath(file))
                rows = [at for at, row in enumerate(board.album.pictures) if os.path.normcase(os.path.abspath(row.path)) == key]
                if not rows:
                    raise AlbumError("missing_data", "The file of this image is gone. Tell the user")
                board._rows, board.kept = ("|", rows), ""
            if not rows:
                return {**payload, "result": {"found": 0, "searched_for": [w["said"] for w in plan["conditions"]],
                                              "to_user": "Tell the user that no picture of theirs fits, and ask which one they mean. No page was opened"}}, 0
            if plan["number"] and plan["number"] <= len(rows):
                rows = [rows[plan["number"] - 1]]
            board.select = str(rows[0]) if len(rows) == 1 else ""
            board.fix = {**wish, "turn": time.time_ns() // 1_000_000, "open": board.select}
            board.seen = old.seen if old else board.seen
            with owner.guard:
                owner.albums[job.session] = board
        board.own = {os.path.normcase(os.path.abspath(file)) for file in own}
        chosen = board.picture(board.fix["open"]) if board.fix["open"] else None
        if chosen is not None and not (can := _fixable(board, chosen, wish["kind"]))["ok"]:
            board.fix["open"] = ""
            raise AlbumError("not_available", {"part": "This picture cannot be changed in part", "big": "This picture cannot be made larger",
                                               "fine": "This picture cannot be refined"}[wish["kind"]] + ". Reason, for the user: " + can["why"])
    except AlbumError as exc:
        return {**{key: value for key, value in payload.items() if key != "result"}, "ok": False,
                "error": {"code": exc.code, "message": str(exc), **({"details": exc.details} if exc.details else {})}}, 2
    fix, making = board.fix, board.making
    part = fix["kind"] == "part"
    out: dict[str, Any] = {"change": fix["change"] or None} if part else {"wish": {"big": "twice as large", "fine": "drawn lightly anew"}[fix["kind"]]}
    if making["state"] != "none":
        out["changed" if part else "made"] = {"pictures": len(board.made), "state": making["state"], **({"images": board.told} if board.told else {}), **({"problem": making["error"]} if making.get("error") else {})}
    if not fix["open"]:
        out["found"] = len(board.rows(board.kept))
    if part and not fix["change"]:
        out["change_missing"] = "The user has to type what shall be there. Better: call this again with change, as English tags"
    out["page"] = {"address": owner.page_key_url("album", job.session), "open_now": time.monotonic() - board.seen < SEEN,
                   "note": "The user paints the place there." if part else "The user starts it there."}
    if making["state"] == "none":
        out["not_made_yet"] = "Nothing was made. Only the user can start it, with the blue button on the page. Do not use generate instead and do not ask them to confirm in the chat"
    if not (chosen is not None and os.path.normcase(os.path.abspath(chosen.path)) in board.own):
        out["hidden_from_you"] = HIDDEN
    if making["state"] == "done":
        out["to_user"] = "Tell the user that it is made and stands on the page beside the original" + (". `images` is its name for you: show it with look only if they ask you to check it" if board.told else "")
    elif not part:
        out["to_user"] = WORK_USER.format(what="the picture" if fix["open"] else f"a list of {out['found']} pictures", do=("" if fix["open"] else ", where they choose one") + (
            ", where they can set how much may change" if fix["kind"] == "fine" else ""))
    else:
        out["to_user"] = FIX_USER.format(what="the picture" if fix["open"] else f"a list of {out['found']} pictures, where they choose one and press [일부 고치기],")
    return {**payload, "result": out}, 0


def _fixable(board: Board, row: Any, kind: str) -> dict[str, Any]:
    from core import agent_enlarge
    from core.agent_album import content
    from core.agent_inpaint import possible
    try:
        if kind != "part":
            return agent_enlarge.possible(board.source, row, content(row)["embedded"])[kind]
        return possible(board.source, row, content(row)["embedded"])
    except (OSError, ValueError):
        return {"ok": False, "why": "그림 파일을 읽지 못했습니다."}


def _answer(owner: Any, session: str, board: Board, plan: dict[str, Any], old: Board | None) -> dict[str, Any]:
    from core.agent_album import AlbumError
    rows = board.rows(board.kept)
    out: dict[str, Any] = {"found": len(rows), "searched_for": [("not " if wish.get("not") else "") + wish["said"] for wish in board.plan["conditions"]]}
    if plan["unknown"]:
        out["not_understood"] = {"words": plan["unknown"], "note": "Not used for the search. Tell the user, and ask for another word if it matters"}
    if not rows:
        if not board.album.indexed:
            out["note"] = "The NAIA app has made no list of its pictures in this NAIA folder yet; it does so by itself while it is open. Tell the user"
        elif len(board.plan["conditions"]) > 1:
            out["each_word_alone"] = {wish["said"]: len(board.album.find([wish])) for wish in board.plan["conditions"] if wish["kind"] != "newest"}
        return {**out, "to_user": "Tell the user that no picture of theirs fits, and offer to search with fewer words. No page was opened"}
    if plan["number"]:
        if plan["number"] > len(rows):
            raise AlbumError("number_not_found", f"The list on the page has {len(rows)} pictures, so there is no number {plan['number']}")
        board.select = str(rows[plan["number"] - 1])
    if board is not old:
        board.seen = old.seen if old else board.seen
        with owner.guard:
            owner.albums[session] = board
    else:
        board.plan.update(again=plan["again"], same=plan["same"], count=plan["count"])
        board.fix = None
    making = board.making
    if making["state"] != "none":
        out["made_again"] = {"pictures": len(board.made), "state": making["state"], **({"problem": making["error"]} if making.get("error") else {})}
    out["page"] = {"address": owner.page_key_url("album", session), "open_now": time.monotonic() - board.seen < SEEN, "note": "It shows the pictures to the user."}
    out["hidden_from_you"] = HIDDEN
    if plan["again"] and making["state"] == "none":
        out["not_made_yet"] = ("Nothing was made. Only the user can start it, with the blue button on the page, which shows the cost. "
                               "Do not use generate instead and do not ask them to confirm in the chat")
    out["to_user"] = TO_USER
    return out


# -- making one again --

def make(owner: Any, session: str, board: Board, body: dict[str, Any]) -> int:
    from core.agent_album import MOST, unchanged
    row, count, same = board.picture(str(body.get("id"))), body.get("count"), body.get("same") is True
    if body.get("asked") != board.asked:
        return 409
    if row is None or isinstance(count, bool) or not isinstance(count, int) or not 1 <= count <= (1 if same else MOST) or not _again(board.source, row)["ok"] or not unchanged(row):
        return 400
    with board.guard:   # two presses are one
        if board.making["state"] == "working":
            return 409
        board.making = {"state": "working", "done": 0, "of": count}
    argv = ["--user-data", str(board.source.user_root), "--mode", "NAI", "--session", session, "generate", "--like=" + row.path, f"--count={count}",
            *(["--same-seed"] if same else [])]
    job = owner.submit({"id": uuid.uuid4().hex[:16], "argv": argv, "cwd": str(board.source.user_root), "stdin": None, "command": "image", "session": session,
                        "env": board.env, "board": board})
    if job is None:
        board.making = {"state": "failed", "error": "CLI 서버가 끝나는 중이라 만들지 못했습니다."}
        return 503
    board.making["job"] = job
    return 202


def fix(owner: Any, session: str, board: Board, body: dict[str, Any], *, only_price: bool = False, whole: bool = False) -> tuple[int, dict[str, Any]]:
    """The place was painted: what it costs, or make it. `whole`: larger or neater. 422 with `why` in Korean, for the page."""
    from core.agent_album import AlbumError, unchanged
    from core import agent_enlarge, agent_inpaint
    if body.get("asked") != board.asked:
        return 409, {"error": "asked"}
    row = board.picture(str(body.get("id")))
    if row is None or not unchanged(row):
        return 422, {"error": "picture", "why": "그림 파일이 옮겨졌거나 바뀌었습니다."}
    try:
        if whole:
            wish = {**agent_enlarge.wish(body), "count": 1}
            agent_enlarge.check(board.source, row, wish)
        else:
            wish = {**agent_inpaint.wish(body), "kind": "part"}
            asked = agent_inpaint.request(board.source, row, wish)
            if only_price:
                return 200, agent_inpaint.cost(board.source, asked)
    except AlbumError as exc:
        return 422, {"error": exc.code, "why": str(exc)}
    with board.guard:
        if board.making["state"] == "working":
            return 409, {"error": "working"}
        if wish.get("old") and board.making.get("old") != str(body["id"]):   # the dear way only after the page has said so
            return 422, {"error": "price", "why": "먼저 새 방식으로 키워 주세요."}
        board.making = {"state": "working", "done": 0, "of": wish["count"]}
    job = owner.submit({"id": uuid.uuid4().hex[:16], "argv": ["--user-data", str(board.source.user_root), "--mode", "NAI", "--session", session, "generate", "--like=" + row.path,
                                                                 "--fix", f"--count={wish['count']}"],
                        "cwd": str(board.source.user_root), "stdin": None, "command": "image", "session": session, "env": board.env, "board": board,
                        "fix": {**wish, "row": row, "id": str(body["id"])}, "keep": lambda rows: _tell(owner, session, board, row, rows, agent_enlarge.TITLES.get(wish["kind"], "일부 고치기"))})
    if job is None:
        board.making = {"state": "failed", "error": "CLI 서버가 끝나는 중이라 만들지 못했습니다."}
        return 503, {"error": "stopping"}
    board.making["job"] = job
    return 202, {"started": True}


def _tell(owner: Any, session: str, board: Board, base: Any, rows: list[Any], title: str) -> None:
    """A changed image of this conversation is one of this conversation; of any other picture the agent hears only the number."""
    if os.path.normcase(os.path.abspath(base.path)) not in board.own:
        return
    kept = owner.session(session)
    for row in rows:
        board.told.append(kept.add("images", {"group": uuid.uuid4().hex[:12], "title": title, "file": row.path, "stamp": [row.size, row.mtime_ns], "mode": "NAI",
                                              "model": row.model, "seed": row.seed, "width": row.width, "height": row.height}))
        board.own.add(os.path.normcase(os.path.abspath(row.path)))


def made(job: Any, payload: dict[str, Any]) -> dict[str, Any]:
    """The generation of a press ended: its pictures go to the page. The job itself keeps only how many, for whoever asks."""
    board = job.request["board"]
    found = payload.get("result") if payload.get("ok") else (payload.get("error") or {}).get("details")
    found = found if isinstance(found, dict) else {}
    files = [Path(str(item["output"])) for item in found.get("items") or [found] if isinstance(item, dict) and item.get("output")]
    rows = [row for file in files if (row := board.album.read(file))]
    if "fix" in job.request:
        if job.request["fix"]["kind"] == "part":
            board.bases.update({f"n{len(board.made) + at}": job.request["fix"]["id"] for at in range(len(rows))})
        with suppress(OSError, ValueError):
            job.request["keep"](rows)
    board.made = [*board.made, *rows]
    error = "" if payload.get("ok") else _problem(payload.get("error") or {}, len(rows))
    old = (payload.get("error") or {}).get("code") == "old_way_only"
    board.making = {"state": "failed" if error else "done", "count": len(rows), **({"error": error} if error else {}), **({"old": job.request["fix"]["id"]} if old else {})}
    return {"ok": not error, "schema_version": 1, **({"error": {"code": "not_made", "message": error}} if error else {"result": {"made": len(rows)}})}


def _problem(error: dict[str, Any], count: int) -> str:
    text = str(error.get("message") or "")
    if (error.get("details") or {}).get("needs"):
        why = "NovelAI 토큰이 없습니다. NAIA 앱이나 설정 화면에서 NovelAI를 먼저 연결해 주세요."
    elif re.search(r"\b401\b", text):
        why = "NovelAI가 토큰을 받아들이지 않았습니다. NAIA 앱에서 토큰을 다시 확인해 주세요."
    elif re.search(r"\b402\b", text):
        why = "Anlas가 모자라거나 구독이 끝났습니다."
    elif error.get("code") == "old_way_only":
        from core.agent_enlarge import OLD
        return f"NovelAI가 새 방식의 크게 하기를 받지 않았습니다. Anlas는 쓰지 않았습니다. 옛 방식으로는 키울 수 있지만 약 {OLD} Anlas가 듭니다. 그래도 키우려면 단추를 다시 눌러 주세요."
    elif error.get("code") == "cancelled":
        why = "취소했습니다."
    else:
        why = f"NAIA가 알린 이유: {text[:200]}"
    return (f"{count}장을 만든 뒤 멈췄습니다. " if count else "만들지 못했습니다. ") + why


def _again(source: Any, row: Any, embedded: dict[str, Any] | None = None) -> dict[str, Any]:
    from core.agent_album import AlbumError, content, price, recipe
    if row.engine != "NovelAI":
        with_what = {"": "어떤 엔진으로 만들었는지 알 수 없는 그림입니다."}.get(row.engine, f"{row.engine}(으)로 만든 그림입니다.")
        return {"ok": False, "why": with_what + " 다시 만들기는 지금 NovelAI 그림만 됩니다."}
    try:
        found = recipe(source, content(row)["embedded"] if embedded is None else embedded)
        return {"ok": True, "why": "레퍼런스 그림을 함께 쓴 그림입니다. 레퍼런스는 파일에 남지 않아 빼고 만들므로 결과가 달라집니다." if found["references"] else "",
                **price(source, found["values"])}
    except (AlbumError, OSError, ValueError) as exc:
        return {"ok": False, "why": str(exc) if isinstance(exc, AlbumError) else "그림 파일을 읽지 못했습니다."}


# -- the page's questions --

def _row(name: str, row: Any, number: int | None) -> dict[str, Any]:
    return {"id": name, "number": number, "time": when(row.time)}


def _state(board: Board) -> dict[str, Any]:
    making = dict(board.making)
    job = making.pop("job", None)
    if making["state"] == "working" and job is not None and job.progress:
        making["done"] = job.progress[0]
    plan = board.plan
    return {"asked": board.asked, "select": board.select, "same": plan["same"], "count": plan["count"], "blur": _blur(board.source), "making": making,
            "words": [{"said": wish["said"], "not": bool(wish.get("not")), "about": ", ".join(wish.get("tags") or wish.get("engines") or [])[:300]}
                      for wish in plan["conditions"]], "unknown": plan["unknown"],
            "fix": board.fix and {key: board.fix[key] for key in ("turn", "open", "kind", "change")},
            "made": [{**_row(f"n{at}", row, None), "base": board.bases.get(f"n{at}")} for at, row in reversed(list(enumerate(board.made)))]}


def _detail(board: Board, name: str, row: Any) -> dict[str, Any]:
    from core import agent_enlarge
    from core.agent_album import content
    from core.agent_inpaint import possible
    board.looking = name
    found = content(row)
    model = re.sub(r" [0-9A-F]{8}$", "", row.model)
    return {**_row(name, row, None), "engine": row.engine, "model": _label(model), "width": row.width, "height": row.height, "seed": row.seed,
            **{key: found[key] for key in ("prompt", "negative", "people")}, "again": _again(board.source, row, found["embedded"]),
            "fix": possible(board.source, row, found["embedded"]), **agent_enlarge.possible(board.source, row, found["embedded"])}


def _label(model: str) -> str:
    from core.nai_model_contract import BUILTIN_NAI_MODEL_SPECS, nai_key_from_metadata
    spec = BUILTIN_NAI_MODEL_SPECS.get(nai_key_from_metadata(model, model))
    return spec.label if spec else model


def answer(owner: Any, session: str, method: str, path: str, read_body: Any) -> tuple[int, bytes | dict[str, Any], str]:
    from core.agent_album import unchanged
    kind = "application/json; charset=utf-8"
    board = owner.albums.get(session)
    if board is None:
        return 403, {"error": "page"}, kind
    board.seen = time.monotonic()
    what = path.split("/")
    if method == "GET" and what == ["state"]:
        return 200, _state(board), kind
    owner.used = time.monotonic()   # the user is looking around; an open page alone does not keep the server
    if method == "POST" and what == ["make"]:
        status = make(owner, session, board, read_body())
        return status, {"started": status == 202}, kind
    if method == "POST" and what[0] in {"fix", "fix-price", "rework"} and len(what) == 1:
        return (*fix(owner, session, board, read_body(), only_price=what[0] == "fix-price", whole=what[0] == "rework"), kind)
    if method == "POST" and what == ["blur"]:
        file = _blur_file(board.source)
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(json.dumps({"blur": read_body().get("on") is True}), encoding="utf-8")
        return 200, {"kept": True}, kind
    if method != "GET" or len(what) < 3 or what[1] != str(board.asked):
        return 404, {"error": "not found"}, kind
    if what[0] == "list" and len(what) == 4 and what[3].isdecimal():
        kept, start = what[2].strip("-"), int(what[3])
        if len(kept) != len(board.plan["conditions"]) or set(kept) - {"0", "1"}:
            return 404, {"error": "not found"}, kind
        rows = board.rows(kept)
        page = rows[start:start + STEP]
        return 200, {"total": len(rows), "next": start + STEP if start + STEP < len(rows) else None, "select": board.select if start == 0 else "",
                     "rows": [_row(str(at), board.album.pictures[at], start + place) for place, at in enumerate(page, 1)]}, kind
    row = board.picture(what[2])
    if row is None or not unchanged(row):
        return 404, {"error": "picture"}, kind
    if what[0] == "detail":
        return 200, _detail(board, what[2], row), kind
    if what[0] == "thumb":
        from core.agent_page import _thumb
        return 200, _thumb(row.path, (row.size, row.mtime_ns)), "image/webp"
    if what[0] == "picture":
        return 200, Path(row.path).read_bytes(), "image/" + _KINDS.get(os.path.splitext(row.path)[1].lower(), "png")
    return 404, {"error": "not found"}, kind
