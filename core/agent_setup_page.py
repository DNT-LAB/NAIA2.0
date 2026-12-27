"""The setup page of one CLI session: which NAIA folder, engine and preset to use, with the settings that result from it.

Opened by `setup` while something is undecided. The settings it shows for a choice are the answer of the `setup` command
itself, run in the resident server's queue, so page and CLI cannot disagree; the preset list and the text of a preset are
read from its files at once (core.agent_presets). Its button stores the same three things as the chat answers do:
`profile use` (kept for this program folder), `connections use` and `options set` (this session only). The app's
settings are never changed and no token is accepted here. The page has its own key; an image page cannot use it.
"""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
import os
from pathlib import Path
import threading
import time
from types import SimpleNamespace
from typing import Any
import uuid

SEEN = 15   # seconds after its last question that a page still counts as open

HTML = """<!DOCTYPE html>
<html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>NAIA CLI 셋업</title><link rel="stylesheet" href="/setup.css"></head>
<body><main>
<header><h1>NAIA CLI 셋업</h1><span class="dim">고르신 값은 에이전트에게 바로 전달됩니다.</span></header>
<p id="notice" role="status" hidden></p>
<section><h2 id="h-folder">NAIA 폴더</h2><div id="folders" role="radiogroup" aria-labelledby="h-folder"></div></section>
<section><h2 id="h-engine">이미지 엔진</h2><div id="engines" role="radiogroup" aria-labelledby="h-engine"></div></section>
<section><div class="bar"><h2 id="h-preset">프리셋</h2><span class="dim">최근에 사용한 순서입니다.</span><input id="find" type="search" placeholder="이름으로 찾기" aria-label="프리셋 이름으로 찾기"></div>
<div class="two"><div><div id="presets" role="radiogroup" aria-labelledby="h-preset"></div><button id="more" type="button" hidden></button></div>
<div id="inside" aria-live="polite" aria-label="고른 프리셋의 내용"></div></div></section>
<section><h2>이 설정으로 만듭니다</h2><div id="problems"></div>
<p id="pick" hidden><label for="model">모델</label><select id="model"></select></p>
<dl id="settings"></dl><p id="graph" class="dim" hidden></p><p id="working" class="dim" role="status">설정을 읽고 있습니다.</p></section>
<section><h2>이미지 요청을 처리하는 방식</h2><div id="ways"></div></section>
<section><h2>큰 데이터</h2><dl id="data"></dl></section>
<footer><button id="go" type="button">이 설정으로 시작</button><span id="said" class="dim" role="status">앱에 저장된 설정은 바뀌지 않습니다.</span><button id="remote" type="button">리모컨 띄우기</button></footer>
</main><script src="/setup.js"></script></body></html>
"""

CSS = """:root{color-scheme:dark;--bg:#16181c;--panel:#1f2227;--line:#33373e;--text:#e6e8eb;--dim:#9aa1ab;--on:#5b9dff;--tint:#1d2b40;--good:#7ccf9a;--goodbg:#1c3226;--warn:#f0c36a}
*{box-sizing:border-box}
[hidden]{display:none!important}
body{margin:0;background:var(--bg);color:var(--text);font:14px/1.55 "Pretendard","Malgun Gothic",system-ui,sans-serif}
main{max-width:940px;margin:0 auto;padding:20px 16px 48px}
header{display:flex;flex-wrap:wrap;gap:4px 14px;align-items:baseline}
h1{margin:0;font-size:18px}
h2{margin:0 0 10px;font-size:14px}
.dim{color:var(--dim);font-size:13px;overflow-wrap:anywhere}
#notice{margin:12px 0 0;padding:10px 14px;border:1px solid var(--line);border-radius:8px;background:var(--panel)}
section{margin-top:12px;padding:14px 16px;border:1px solid var(--line);border-radius:10px;background:var(--panel)}
.choice{display:grid;grid-template-columns:auto minmax(0,1fr) auto;gap:4px 10px;align-items:start;padding:9px 11px;border:1px solid var(--line);border-radius:7px;cursor:pointer}
.choice:hover{border-color:#4a505a}
.choice:has(input:checked){border-color:var(--on);background:var(--tint)}
.choice:has(input:focus-visible){outline:2px solid var(--on);outline-offset:2px}
.choice input{margin:4px 0 0;accent-color:var(--on)}
.choice span{display:block;min-width:0}
.choice .badge{padding:1px 8px;border-radius:5px;background:var(--goodbg);color:var(--good);font-size:12px;white-space:nowrap}
#folders{display:grid;gap:6px}
#engines{display:grid;grid-template-columns:repeat(auto-fit,minmax(190px,1fr));gap:8px}
.bar{display:flex;flex-wrap:wrap;gap:6px 12px;align-items:center;margin-bottom:10px}
.bar h2{margin:0}
#find{margin-left:auto;width:210px;max-width:100%;padding:6px 10px;border:1px solid var(--line);border-radius:6px;background:#2a2e35;color:var(--text);font:inherit;font-size:13px}
.two{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:14px;align-items:start}
#presets{display:grid;gap:5px}
#presets.all{max-height:430px;overflow-y:auto;padding:2px}
#presets .choice{grid-template-columns:auto minmax(0,1fr) auto auto;padding:7px 11px}
#presets .choice>span:nth-child(2){overflow-wrap:anywhere}
#presets .time{white-space:nowrap;grid-column:4}
#more{width:100%;margin-top:6px;padding:7px;border:1px solid var(--line);border-radius:7px;background:none;color:var(--dim);font:inherit;font-size:13px;cursor:pointer}
#more:hover{border-color:#4a505a;color:var(--text)}
#inside{display:grid;gap:8px;min-width:0}
#inside h3{margin:0 0 3px;font-size:13px;font-weight:400;color:var(--dim)}
#inside article{min-width:0}
#inside div{max-height:92px;overflow-y:auto;padding:7px 10px;border:1px solid var(--line);border-radius:6px;background:var(--bg);font-size:13px;white-space:pre-wrap;overflow-wrap:anywhere}
#graph{margin:8px 0 0}
.old{opacity:.45}
dl{display:grid;grid-template-columns:110px minmax(0,1fr);gap:5px 12px;margin:0}
dt{color:var(--dim)}dd{margin:0;overflow-wrap:anywhere}
#problems p{margin:0 0 8px;color:var(--warn)}
#pick{display:grid;grid-template-columns:110px minmax(0,1fr);gap:12px;align-items:center;margin:0 0 8px}
#pick label{color:var(--dim)}
select{width:100%;padding:7px;border:1px solid var(--line);border-radius:6px;background:#2a2e35;color:var(--text);font:inherit}
#working{margin:0}
.way{display:grid;grid-template-columns:128px minmax(0,1fr);gap:0 12px;align-items:start;padding:10px 0;border-top:1px solid var(--line)}
.way:first-child{border-top:0;padding-top:0}
.way:last-child{padding-bottom:0}
.way label{padding-top:7px;color:var(--dim)}
.way p{margin:5px 0 0}
footer{display:flex;flex-wrap:wrap;gap:8px 14px;align-items:center;margin-top:16px}
#said{flex:1;min-width:220px}
#go{padding:9px 18px;border:0;border-radius:7px;background:var(--text);color:#16181c;font:inherit;font-weight:600;cursor:pointer}
#go:hover{background:#fff}
#remote{padding:8px 14px;border:1px solid var(--line);border-radius:7px;background:none;color:var(--text);font:inherit;cursor:pointer}
#remote:hover{background:var(--panel)}
button:focus-visible,select:focus-visible,input[type=search]:focus-visible{outline:2px solid var(--on);outline-offset:2px}
@media(max-width:700px){.two{grid-template-columns:minmax(0,1fr)}#find{margin-left:0;width:100%}}
@media(max-width:520px){dl,#pick,.way{grid-template-columns:84px minmax(0,1fr)}.choice .badge{grid-column:2;justify-self:start}}
"""

JS = """'use strict';
const key = decodeURIComponent(location.hash.slice(1));
const el = id => document.getElementById(id);
const PROBLEMS = {
  nai_token: 'NovelAI 토큰이 없습니다. NAIA 앱의 설정에서 토큰을 입력하시면 이 칸이 자동으로 바뀝니다.',
  webui_url: 'WebUI 주소가 저장되어 있지 않습니다. NAIA 앱의 설정에서 주소를 입력하시면 이 칸이 자동으로 바뀝니다.',
  comfyui_url: 'ComfyUI 주소가 저장되어 있지 않습니다. NAIA 앱의 설정에서 주소를 입력하시면 이 칸이 자동으로 바뀝니다.',
  webui_server: '지금 응답하지 않습니다. WebUI를 켜시면 이 칸이 자동으로 바뀝니다.',
  comfyui_server: '지금 응답하지 않습니다. ComfyUI를 켜시면 이 칸이 자동으로 바뀝니다.'};
const REMOVES = {remove_author: '작가', remove_work_title: '작품명', remove_character_name: '캐릭터 이름', remove_character_features: '캐릭터 특징',
  remove_clothes: '의상', remove_clothing_event: '의상 이벤트', remove_color: '색상', remove_location_and_background_color: '장소 · 배경',
  remove_expression: '표정', remove_pose_action: '포즈 · 동작', remove_meta_tags: '메타 태그', remove_object_tags: '사물', remove_noise_tags: '저빈도 태그'};
const DOES = {closed_eyes_sync: '눈 구도 동기화', e621_auto_boost: 'e621 자동 보강', danbooru_auto_weight: 'Danbooru 자동 가중치',
  tag_implication_compression: '함의 태그 압축', category_annotation: '카테고리 주석'};
/* the options of core.agent_compose: name -> [label, {value: [label, what it does]}] */
const WAYS = {
  prompt_from: ['프롬프트 재료', {
    'auto': ['자동 (이벤트 맵, 없으면 태그 검색)', '실제 게시물의 태그로 장면을 채웁니다.'],
    'event-map': ['이벤트 맵만', '이벤트 맵에서만 게시물을 찾습니다.'],
    'archive': ['태그 검색만', '태그 검색 데이터에서만 게시물을 찾습니다.'],
    'written': ['요청한 내용만', '게시물을 찾지 않고 요청한 내용과 프리셋만 사용합니다.']}],
  characters_in: ['캐릭터 위치', {
    'auto': ['자동 (캐릭터 프롬프트)', '인물마다 캐릭터 프롬프트를 따로 씁니다. 지원하지 않는 엔진에서는 메인 프롬프트에 넣습니다.'],
    'main': ['메인 프롬프트', '모든 인물을 메인 프롬프트에 넣습니다.']}],
  strip_looks: ['캐릭터 특징 제거', {
    'auto': ['자동 (캐릭터를 지정했을 때)', '지정한 캐릭터와 섞이지 않도록 게시물 인물의 머리, 눈, 체형, 장신구, 옷 색상 태그를 뺍니다.'],
    'always': ['항상', '캐릭터를 지정하지 않아도 게시물 인물의 특징을 뺍니다.'],
    'preset': ['프리셋 설정대로', '앱 프리셋의 제거 항목만 적용합니다.']}]};
const FEW = 6, READING = 100;
const UNCHANGED = '앱에 저장된 설정은 바뀌지 않습니다.';
let folder = '', engine = '', enginePicked = false, state = null, stateShown = '', card = null, cardFor = '', failures = 0, turn = 0, sending = false, ended = false;
let waysPicked = {};
let presets = null, preset = '', presetPicked = false, presetsFor = '', presetsShown = '', all = false, insideFor = '', insideText = '';
const ask = (path, options = {}) => fetch('/setup-page/' + path, {...options, headers: {'X-NAIA-Page': key}});
function make(tag, text, name) { const node = document.createElement(tag); if (text) node.textContent = text; if (name) node.className = name; return node; }
function notice(text) { if (el('notice').textContent !== text) el('notice').textContent = text; el('notice').hidden = !text; }
function say(text) { el('said').textContent = text; }
function rows(id, pairs) { el(id).replaceChildren(...pairs.filter(pair => pair[1]).flatMap(pair => [make('dt', pair[0]), make('dd', pair[1])])); }
function choice(group, value, title, detail, badge, checked, pick) {
  const box = make('label', '', 'choice'), input = make('input'), text = make('span');
  input.type = 'radio'; input.name = group; input.value = value; input.checked = checked;
  input.addEventListener('change', () => { say(UNCHANGED); pick(value); });
  text.append(make('span', title), make('span', detail, 'dim'));
  box.append(input, text); if (badge) box.append(make('span', badge, 'badge'));
  return box;
}
function when(saved) { const p = saved.match(/\\d+/g).map(Number); return p[1] + '월 ' + p[2] + '일 ' + saved.slice(11); }
function engineDetail(row) {
  if (!row.configured) return '설정되지 않음';
  const where = row.address ? ' · ' + row.address : '';
  if (row.answers_now === true) return '연결됨' + where;
  if (row.answers_now === false) return '응답 없음' + where;
  return row.mode === 'NAI' ? '토큰 저장됨 · 확인 전' : '다른 컴퓨터의 주소 · 확인 전';
}
function drawChoices() {
  const inside = document.activeElement && document.activeElement.name;
  el('folders').replaceChildren(...state.folders.map(row => choice('folder', row.id, row.label,
    row.path + ' · ' + (row.saved ? '마지막 저장 ' + when(row.saved) : '저장된 설정 없음'), row.last_used ? '가장 최근에 사용' : '', row.id === folder,
    value => { folder = value; enginePicked = false; presetPicked = false; refresh(); })));
  el('engines').replaceChildren(...state.engines.map(row => choice('engine', row.mode, row.label, engineDetail(row), '', row.mode === engine,
    value => { engine = value; enginePicked = true; presetPicked = false; refresh(); })));
  if (inside === 'folder' || inside === 'engine') { const again = document.querySelector('input[name=' + inside + ']:checked'); if (again) again.focus(); }
}
function presetName(name) { return name.startsWith('*randomized') ? '랜덤 프리셋' + (name.includes(':') ? ' ' + name.slice(12) : '') : name; }
function drawPresets() {
  const word = el('find').value.trim().toLowerCase(), found = presets.rows.filter(row => presetName(row.name).toLowerCase().includes(word));
  const few = !all && !word, list = few ? found.filter((row, place) => place < FEW || row.id === preset) : found;
  const next = JSON.stringify([list, preset, few]);
  el('more').hidden = !!word || presets.rows.length <= FEW;
  el('more').textContent = all ? '최근 ' + FEW + '개만 보기' : '전체 ' + presets.rows.length + '개 보기';
  if (next === presetsShown) return;
  presetsShown = next;
  const inside = document.activeElement && document.activeElement.name === 'preset', top = el('presets').scrollTop;
  el('presets').className = few ? '' : 'all';
  el('presets').replaceChildren(...list.map(row => {
    const box = make('label', '', 'choice'), input = make('input');
    input.type = 'radio'; input.name = 'preset'; input.value = row.id; input.checked = row.id === preset;
    input.addEventListener('change', () => { preset = row.id; presetPicked = true; presetsShown = JSON.stringify([list, preset, few]); say(UNCHANGED); refresh(true); });
    box.append(input, make('span', presetName(row.name)));
    if (row.in_app) box.append(make('span', '앱에서 쓰는 중', 'badge'));
    box.append(make('span', row.modified ? when(row.modified) : '', 'dim time'));
    return box;
  }));
  if (!list.length) el('presets').append(make('p', '찾으시는 이름의 프리셋이 없습니다.', 'dim'));
  el('presets').scrollTop = top;
  if (inside) { const again = document.querySelector('input[name=preset]:checked'); if (again) again.focus(); }
}
function drawInside(text) {
  if (text === insideText) return;
  insideText = text;
  const p = JSON.parse(text);
  if (!p.fixed) { el('inside').replaceChildren(make('p', '프롬프트를 만들 때마다 앱에서 담아 두신 프리셋 중 하나를 뽑습니다. Prefix와 Postfix는 그때 정해집니다.', 'dim')); return; }
  const picked = names => p.options.filter(key => names[key]).map(key => names[key]).join(', ');
  el('inside').replaceChildren(...[['Prefix', p.prefix], ['Postfix', p.postfix], ['네거티브', p.negative], ['제거하는 태그 종류', picked(REMOVES)],
    ['켜진 기능', picked(DOES)], ['Auto-Hide (숨기는 태그)', p.auto_hide]].map(pair => {
    const part = make('article');
    part.append(make('h3', pair[0]), make('div', pair[1].trim() || '비어 있습니다.', pair[1].trim() ? '' : 'dim'));
    return part;
  }));
}
function graphText(flow) {
  if (!flow || flow.workflow === 'default') return '';
  if (flow.workflow === 'bypass') return 'Bypass 워크플로우는 모델과 샘플링을 직접 정합니다. 프리셋을 바꾸시면 프롬프트, 네거티브'
    + (flow.filled_by_naia.includes('width') ? ', 크기' : '') + '만 달라집니다. 에이전트에게도 같은 내용을 안내합니다.';
  return flow.model_from === 'workflow node' ? '이 워크플로우는 모델을 직접 정합니다. 프리셋을 바꾸셔도 모델은 그대로입니다. 에이전트에게도 같은 내용을 안내합니다.' : '';
}
function choiceKey() { return folder + '/' + engine + '/' + preset; }
function workflowText(flow) {
  if (!flow) return '';
  if (flow.workflow === 'default') return flow.graph.includes('ANIMA') ? '내장 ANIMA' : '내장 Checkpoint';
  return (flow.workflow === 'bypass' ? 'Bypass' : '사용자 워크플로우') + ' (사용자 그래프, 노드 ' + parseInt(flow.graph, 10) + '개)';
}
function dataText(row) {
  if (row.from === 'profile') return '이 폴더의 것을 씁니다.' + (row.files > 1 ? ' (' + row.files + '개 파일)' : '');
  if (row.from === 'other_profile') return row.label + '의 것을 함께 씁니다. 내려받지 않습니다.';
  if (row.from) return '프로그램 폴더의 것을 씁니다. 내려받지 않습니다.';
  return '이 PC에서 찾지 못했습니다. 이 기능이 필요할 때 에이전트가 내려받을지 여쭤봅니다.' + (row.approx_mb ? ' (약 ' + row.approx_mb.toLocaleString() + 'MB)' : '');
}
function sizeText(s) {
  const own = s.width + ' x ' + s.height;
  return s.size_from === 'Rnd Res' ? '앱의 해상도 목록에서 무작위로 고릅니다 (Rnd Res)' : s.size_from === 'Auto Res' ? '원본 그림의 비율에 맞춥니다 (Auto Res) · 비율을 모르면 ' + own : own;
}
function anlasText(s) {
  if (s.anlas == null) return '';
  return s.anlas === 0 ? '무료 생성 조건에 맞는 설정입니다. 계정이 조건에 맞지 않으면 장당 약 ' + s.anlas_if_paid + ' Anlas가 듭니다.' : '장당 약 ' + s.anlas + ' Anlas가 듭니다.';
}
function modelNeed() { return card && card.ok ? card.needs.find(need => need.kind === 'choice') : null; }
function blockers() { return card && card.ok ? card.needs.filter(need => need.kind !== 'choice') : []; }
function drawCard() {
  const old = !!card && cardFor !== choiceKey();   // the last preset's values stay, dimmed, until the new ones are read
  el('settings').className = el('graph').className = old ? 'old' : ''; el('graph').classList.add('dim');
  el('working').hidden = !!card && !old; el('working').textContent = state && state.busy ? '앞 작업이 끝나면 설정을 읽습니다.' : '설정을 읽고 있습니다.';
  const need = modelNeed();
  el('pick').hidden = !need;
  if (old) return;
  const graph = card && card.ok ? graphText(card.workflow) : '';
  el('graph').hidden = !graph; el('graph').textContent = graph;
  if (!card) { rows('settings', []); rows('data', []); el('problems').replaceChildren(); return; }
  if (!card.ok) { rows('settings', []); rows('data', []); el('problems').replaceChildren(make('p', '설정을 읽지 못했습니다: ' + card.message)); return; }
  el('problems').replaceChildren(...blockers().map(item => make('p', PROBLEMS[item.id] || item.ask)));
  if (need) {
    const first = make('option', need.options.length ? '모델을 골라 주세요' : '고를 수 있는 모델이 없습니다'); first.value = '';
    el('model').replaceChildren(first, ...need.options.map(option => { const node = make('option', option.label); node.value = option.value; return node; }));
  }
  const s = card.settings, flow = card.workflow, own = flow && flow.fixed_by_workflow;
  const sampling = [s.steps != null ? s.steps + '스텝' : '', s.cfg_scale != null ? 'CFG ' + s.cfg_scale : '', [s.sampler, s.scheduler].filter(Boolean).join(' / ')].filter(Boolean).join(' · ');
  rows('settings', [['프리셋', presetName(s.preset)], ['워크플로우', workflowText(flow)],
    ['모델', s.model || (need ? '' : engine === 'WEBUI' ? 'WebUI에서 지금 선택된 모델' : '정해지지 않음')],
    ['크기', flow && flow.workflow === 'bypass' && !flow.filled_by_naia.includes('width') ? '워크플로우 고정값' : sizeText(s)], ['샘플링', sampling + (own ? ' (워크플로우 고정값)' : '')],
    ['저장 형식', flow ? flow.saves_as : ''], ['비용', anlasText(s) + (s.anlas != null && s.size_from ? ' 뽑힌 크기에 따라 달라질 수 있습니다.' : '')]]);
  rows('data', card.data.map(row => [{tag_archive: '태그 검색', event_map: '이벤트 맵'}[row.id], dataText(row)]));
}
function wayText(name) { el(name + '-does').textContent = WAYS[name][1][el(name).value][1]; }
function buildWays() {
  el('ways').replaceChildren(...Object.entries(WAYS).map(([name, [title, values]]) => {
    const row = make('div', '', 'way'), label = make('label', title), box = make('div'), list = make('select'), does = make('p', '', 'dim');
    label.htmlFor = list.id = name; does.id = name + '-does'; list.setAttribute('aria-describedby', does.id);
    list.append(...Object.entries(values).map(([value, words]) => { const node = make('option', words[0]); node.value = value; return node; }));
    list.addEventListener('change', () => { waysPicked[name] = list.value; wayText(name); say(UNCHANGED); });
    box.append(list, does); row.append(label, box);
    return row;
  }));
  Object.keys(WAYS).forEach(wayText);
}
/* what the session has now, except where the user picked something on this page */
function drawWays() {
  for (const name of Object.keys(WAYS)) {
    const value = waysPicked[name] || state.options[name];
    if (el(name).value !== value) { el(name).value = value; wayText(name); }
  }
}
/* folders, engines and the preset list; also settles what is selected */
async function readChoices(mine) {
  const answer = await ask('state' + (folder ? '/' + folder : ''));
  if (mine !== turn) return;
  if (answer.status === 403) { ended = true; notice('이 주소는 더 이상 쓸 수 없습니다. 에이전트에게 셋업을 다시 요청해 주세요.'); return; }
  if (!answer.ok) throw new Error();
  const now = await answer.text();
  if (mine !== turn) return;
  failures = 0; state = JSON.parse(now);
  folder = state.folder;
  if (!enginePicked) engine = state.suggested;
  if (now + engine !== stateShown) { stateShown = now + engine; drawChoices(); }
  drawWays();
  notice(state.decided && !sending ? '지금 정해진 값은 ' + state.decided + '입니다. 바꾸시려면 고른 뒤 다시 눌러 주세요.' : '');
  const listed = await ask('presets/' + folder + '/' + engine);
  if (mine !== turn) return;
  if (!listed.ok) throw new Error();
  presets = await listed.json();
  if (mine !== turn) return;
  if (presetsFor !== folder + '/' + engine) { presetsFor = folder + '/' + engine; all = false; el('find').value = ''; el('presets').scrollTop = 0; }
  if (!presetPicked || !presets.rows.some(row => row.id === preset)) { presetPicked = false; preset = presets.chosen; }
  drawPresets();
}
async function refresh(presetOnly = false) {
  const mine = ++turn;
  if (state && cardFor !== choiceKey()) { if (!cardFor.startsWith(folder + '/' + engine + '/')) card = null; drawCard(); }
  let wait = 4000;
  try {
    if (!presetOnly) await readChoices(mine);
    if (mine !== turn || ended) return;
    const read = await ask('preset/' + choiceKey());
    if (mine !== turn) return;
    if (!read.ok) throw new Error();
    const text = await read.text();
    if (mine !== turn) return;
    drawInside(text);
    const reply = await ask('card/' + choiceKey());
    if (mine !== turn) return;
    if (!reply.ok) throw new Error();
    const found = await reply.json();
    if (mine !== turn) return;
    if (found.card) {
      const next = JSON.stringify(found.card);
      if (cardFor !== choiceKey() || JSON.stringify(card) !== next) { card = found.card; cardFor = choiceKey(); drawCard(); }
    } else { wait = READING; if (cardFor !== choiceKey()) drawCard(); }
  } catch {
    if (mine !== turn) return;
    failures += 1;
    if (failures > 2) { notice('CLI 서버가 끝났습니다. 이미 정하신 값은 그대로 남아 있습니다. 새 주소는 에이전트에게 요청해 주세요.'); wait = 10000; }
  }
  setTimeout(() => { if (mine === turn) refresh(wait === READING); }, wait);
}
el('find').addEventListener('input', () => { if (presets) drawPresets(); });
el('more').addEventListener('click', () => { all = !all; if (presets) drawPresets(); });
el('model').addEventListener('change', () => say(UNCHANGED));
el('go').addEventListener('click', async () => {
  if (sending) return;
  const label = (state && state.engines.find(row => row.mode === engine) || {}).label;
  if (!card || !card.ok || cardFor !== choiceKey()) return say('설정을 다 읽은 뒤에 시작할 수 있습니다.');
  if (blockers().length) return say(label + '를 지금 쓸 수 없어 시작할 수 없습니다. 위 안내를 확인하시거나 다른 엔진을 골라 주세요.');
  if (modelNeed() && !el('model').value) { el('model').focus(); return say('먼저 모델을 골라 주세요.'); }
  sending = true; say('전달하고 있습니다.');
  try {
    const answer = await ask('choose', {method: 'POST', body: JSON.stringify({folder, engine, preset, model: modelNeed() ? el('model').value : '',
      options: Object.fromEntries(Object.keys(WAYS).map(name => [name, el(name).value]))})});
    const done = await answer.json();
    if (!answer.ok) say(done.message || '저장하지 못했습니다. 다시 눌러 주세요.');
    else say(done.waiting ? '에이전트에게 전달했습니다. 대화로 돌아가셔도 됩니다.' : '저장했습니다. 대화로 돌아가 에이전트에게 계속하라고 말씀해 주세요.');
  } catch { say('CLI 서버에 연결하지 못했습니다. 에이전트에게 셋업을 다시 요청해 주세요.'); }
  sending = false; refresh();
});
el('remote').addEventListener('click', async () => {
  say('리모컨을 띄우고 있습니다.');
  const answer = await ask('remote', {method: 'POST', body: '{}'}).catch(() => null);
  say(answer && answer.ok ? '리모컨을 띄웠습니다.' : '리모컨을 띄우지 못했습니다.' + (answer && answer.status === 409 ? ' 이 PC의 파이썬에 Tk가 없거나 화면을 열 수 없습니다.' : ''));
});
window.addEventListener('hashchange', () => location.reload());
buildWays();
refresh();
"""

FILES = {"/setup": ("text/html; charset=utf-8", HTML), "/setup.css": ("text/css; charset=utf-8", CSS),
         "/setup.js": ("text/javascript; charset=utf-8", JS)}


class Setup:
    """The open question of one session: who asked, whether a page is open, and what was read for it so far."""

    def __init__(self, session: str, request: dict[str, Any]):
        self.session = session
        self.args = SimpleNamespace(user_data=request.get("user_data"), mode=None, session=session)
        self.env = {str(key): str(value) for key, value in (request.get("env") or {}).items()}
        self.seen = -SEEN - 1.0
        self.waiting = 0
        self.answered = threading.Event()
        self.guard = threading.Lock()
        self.cards: dict[tuple[str, str, str], tuple[Any, Any]] = {}   # (folder, engine, preset) -> (what it was read from, job or card)
        self._engines: dict[str, tuple[float, dict[str, Any]]] = {}

    def engines(self, source: Any) -> dict[str, Any]:
        """agent_connections.evidence, kept for two seconds: one look at the page asks twice."""
        from core import agent_connections
        when, known = self._engines.get(str(source.user_root), (0.0, {}))
        if not known or time.monotonic() - when > 2:
            known = agent_connections.evidence(source)
            self._engines[str(source.user_root)] = (time.monotonic(), known)
        return known

    @contextmanager
    def waiter(self):
        with self.guard:
            self.waiting += 1
        try:
            yield
        finally:
            with self.guard:
                self.waiting -= 1


def _id(path: str) -> str:
    return hashlib.sha256(os.path.normcase(path).encode()).hexdigest()[:12]


def _source(setup: Setup, row: dict[str, Any]) -> Any:
    from core import agent_profile
    from core.runtime_paths import RuntimePaths
    base, _ = agent_profile.resolve(setup.args, env=setup.env)
    return RuntimePaths(base.project_root, base.resource_root, Path(row["path"]), base.portable)


def _state(owner: Any, setup: Setup, wanted: str) -> dict[str, Any]:
    from core import agent_compose, agent_connections, agent_profile
    from core.agent_session import Session
    rows = agent_profile.folders(setup.args, env=setup.env)
    row = next((row for row in rows if _id(row["path"]) == wanted), rows[0])
    source = _source(setup, row)
    evidence = setup.engines(source)
    here = Session(source, setup.session)
    chosen = here.data.get("engine")
    # A session belongs to a folder. Until one is chosen here, `options set` in the chat goes to the folder the CLI resolves to.
    said = Session(agent_profile.resolve(setup.args, env=setup.env)[0], setup.session).data.get("options") or {}
    ways = SimpleNamespace(data={"options": {**(here.data.get("options") or {}), **said}})
    configured = [item["mode"] for item in evidence["engines"] if item["configured"]]
    suggested = chosen or evidence["suggested"] or (evidence["last_used"] or {}).get("mode") or (configured or ["NAI"])[0]
    decided = ""
    current = next((item for item in rows if item["in_use"]), None)
    if current:
        session = Session(_source(setup, current), setup.session)
        engine = session.data.get("engine")
        if engine in agent_connections.ENGINES:
            preset, _ = agent_connections.picked(session, engine)
            decided = " · ".join([current["label"], agent_connections.ENGINES[engine], *([preset] if preset else [])])
    with owner.guard:
        busy = any(job.state == "running" and job.command != "setup" for job in owner.jobs.values())
    return {"folder": _id(row["path"]), "folders": [{"id": _id(item["path"]), **item} for item in rows],
            "engines": [{key: item.get(key) for key in ("mode", "label", "configured", "address", "answers_now")} for item in evidence["engines"]],
            "suggested": suggested, "decided": decided, "busy": busy, "options": agent_compose.options(ways)}


IN_APP = "app"   # the id of the preset the app is using: choosing it means following the app, not pinning its name


def _presets(setup: Setup, row: dict[str, Any], mode: str) -> dict[str, Any]:
    from core import agent_connections, agent_presets
    from core.agent_session import Session
    source = _source(setup, row)
    rows = agent_presets.names(source, mode)
    using = agent_presets.current(source, mode, [item["name"] for item in rows])
    rows = [{**item, "in_app": item["name"] == using, "id": IN_APP if item["name"] == using else _id(item["name"])} for item in rows]
    chosen, _ = agent_connections.picked(Session(source, setup.session), mode)
    return {"rows": rows, "chosen": next((item["id"] for item in rows if item["name"] == chosen), IN_APP)}


def _stamp(source: Any, setup: Setup, mode: str, preset: str) -> tuple[Any, ...]:
    """Everything a card depends on that can change while the page is open."""
    from core import agent_connections
    from core.agent_session import Session

    def time_of(file: Path) -> int:
        try:
            return file.stat().st_mtime_ns
        except OSError:
            return 0
    row = next(item for item in setup.engines(source)["engines"] if item["mode"] == mode)
    return (row["configured"], row.get("answers_now"), agent_connections.picked(Session(source, setup.session), mode),
            time_of(source.save_dir / "presets" / mode / f"{preset}.json"), *(time_of(source.save_dir / name) for name in ("app_settings.json", "presets/last_used_preset.json", "comfyui_workflow_slots.json")))


def _card(owner: Any, setup: Setup, row: dict[str, Any], mode: str, preset: dict[str, Any]) -> dict[str, Any] | None:
    """The `setup` answer for this choice, or None while the server's queue is working on it."""
    stamp, key = _stamp(_source(setup, row), setup, mode, preset["name"]), (row["path"], mode, preset["id"])
    choice = ["--app-preset"] if preset["in_app"] else [f"--preset={preset['name']}"]   # a name may begin with a dash
    with setup.guard:
        known, value = setup.cards.get(key, (None, None))
        if known != stamp:
            job = owner.submit({"id": uuid.uuid4().hex[:16], "command": "setup", "session": setup.session, "stdin": None, "cwd": str(owner.folder),
                                "env": setup.env, "argv": ["--user-data", row["path"], "--mode", mode, "--session", setup.session, "setup", "--every-model", *choice]})
            if job is None:
                raise OSError("the server is ending")
            setup.cards[key] = (stamp, job)
            return None
        if isinstance(value, dict):
            return value
        if not value.done.is_set():
            return None
        payload = value.payload
        with owner.guard:
            owner.jobs.pop(value.id, None)   # not a command of the agent
        card = ({"ok": True, **{name: payload["result"].get(name) for name in ("needs", "settings", "workflow", "data")}} if payload["ok"]
                else {"ok": False, "message": payload["error"]["message"]})
        setup.cards[key] = (stamp, card)
        return card


def _choose(owner: Any, setup: Setup, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    from core import agent_compose, agent_connections, agent_profile
    from core.agent_session import Session
    row = next((row for row in agent_profile.folders(setup.args, env=setup.env) if _id(row["path"]) == body.get("folder")), None)
    mode, model = body.get("engine"), str(body.get("model") or "")
    if row is None or mode not in agent_connections.ENGINES:
        return 409, {"message": "고르신 폴더가 바뀌었습니다. 다시 골라 주세요."}
    preset = next((item for item in _presets(setup, row, mode)["rows"] if item["id"] == body.get("preset")), None)
    if preset is None:
        return 409, {"message": "고르신 프리셋이 없어졌습니다. 다시 골라 주세요."}
    card = _card(owner, setup, row, mode, preset)
    if card is None or not card["ok"]:
        return 409, {"message": "설정이 방금 바뀌어 다시 읽고 있습니다. 잠시 뒤에 다시 눌러 주세요."}
    if any(need["kind"] != "choice" for need in card["needs"]):
        return 409, {"message": "고르신 엔진을 지금 쓸 수 없습니다. 다른 엔진을 골라 주세요."}
    allowed = {option["value"] for need in card["needs"] for option in need["options"]}
    if bool(allowed or card["needs"]) != bool(model) or (model and model not in allowed):
        return 409, {"message": "먼저 모델을 골라 주세요."}
    source = _source(setup, row)
    try:   # before anything else is stored
        agent_compose.keep_options(Session(source, setup.session), body.get("options") or {})
    except (agent_compose.ComposeError, AttributeError):
        return 409, {"message": "이미지 요청을 처리하는 방식을 다시 골라 주세요."}
    # The engine first: once the folder is saved, a waiting `setup` may already read that folder's session.
    agent_connections.choose(SimpleNamespace(engine=mode, model=model or None, app_preset=preset["in_app"],
                                                preset=None if preset["in_app"] else preset["name"]), source, Session(source, setup.session))
    if not row["in_use"] and (row["saved"] or (source.data_dir / "tags").is_dir()):   # nothing to remember on a PC without NAIA data
        agent_profile.save_choice(row["path"], env=setup.env)
    owner.used = time.monotonic()
    setup.answered.set()
    return 200, {"waiting": setup.waiting > 0}


def answer(owner: Any, session: str, method: str, path: str, read_body: Any) -> tuple[int, dict[str, Any]]:
    from core import agent_connections, agent_presets, agent_profile
    setup = owner.setups.get(session)
    if setup is None:
        return 403, {"error": "setup"}
    setup.seen = time.monotonic()
    what = path.split("/")
    if method == "GET" and what[0] == "state" and len(what) <= 2:
        return 200, _state(owner, setup, what[1] if len(what) == 2 else "")
    if method == "GET" and len(what) == {"presets": 3, "preset": 4, "card": 4}.get(what[0]) and what[2] in agent_connections.ENGINES:
        row, mode = next((row for row in agent_profile.folders(setup.args, env=setup.env) if _id(row["path"]) == what[1]), None), what[2]
        if row is None:
            return 404, {"error": "folder"}
        listed = _presets(setup, row, mode)
        if what[0] == "presets":
            return 200, listed
        preset = next((item for item in listed["rows"] if item["id"] == what[3]), None)
        if preset is None:
            return 404, {"error": "preset"}
        if what[0] == "preset":
            return 200, agent_presets.contents(_source(setup, row), mode, preset["name"], as_in_app=preset["in_app"])
        return 200, {"card": _card(owner, setup, row, mode, preset)}
    if method == "POST" and what == ["choose"]:
        return _choose(owner, setup, read_body())
    if method == "POST" and what == ["remote"]:
        from core import agent_remote
        try:
            return 200, {"opened": agent_remote.open_window(owner.source, session)["opened"]}
        except agent_remote.RemoteError as exc:
            return 409, {"error": exc.code}
    return 404, {"error": "not found"}


def control(owner: Any, what: tuple[str, ...], body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    """The CLI's side: register the question and get the address (setup), or wait for the button (setup/wait)."""
    session = str(body.get("session") or "default")
    owner.used = time.monotonic()
    if what == ("setup",):
        owner.session(session)   # refuses a bad name
        old = owner.setups.get(session)
        setup = Setup(session, body)
        if old is not None:
            setup.seen, setup.cards = old.seen, old.cards if old.env == setup.env else {}
        owner.setups[session] = setup
        return 200, {"page": owner.setup_url(session), "open_now": time.monotonic() - setup.seen < SEEN, "first": old is None}
    setup = owner.setups.get(session)
    if setup is None:
        return 404, {"error": "setup"}
    with setup.waiter():
        answered = setup.answered.wait(min(20.0, max(0.0, float(body.get("seconds") or 0))))
    owner.used = time.monotonic()
    return 200, {"answered": answered, "page": owner.setup_url(session), "open_now": time.monotonic() - setup.seen < SEEN}
