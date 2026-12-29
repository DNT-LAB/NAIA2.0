// ⚠️ 주소(`?v=`)까지 다른 모듈들과 같아야 한다 - 쿼리가 다르면 브라우저가 같은 파일(1.6MB)을 한 벌 더 받아
//    따로 평가한다(감사 2026-12-13). `tests/test_module_single_address.py` 가 지킨다.
import { PALETTES, SLIDERS } from './interactiveAxes.mjs?v=20260913-gap3385';
import { applyRecommendation, promptTagList, promptTagSet, recommendRowsHtml } from './tagRecommendRows.mjs?v=20260927-nohint2';

// 캐릭터 정보 카드의 칩 가지치기.
//
// 프로필(`character_analysis.json`)은 **순위 전체**를 담는다 - 그게 프로필의 일이다.
// 화면은 그중 무엇을 보여줄지 정해야 하는데, 지금까지는 개수로만 잘라서(앞 6개)
// **같은 축의 하위 후보가 그대로 나왔다**: `purple hair 94%` 옆에
// `multicolored hair 3.1%`, `yellow eyes 90%` 옆에 `orange eyes 3.1%`.
// 실측 2026-08-23: 11,890종 중 **4,744종(39.9%)** 이 머리색/눈색을 2개 이상 달고 있었다.
//
// ⚠️ Copy All 이 더 나빴다 - 거긴 자르지도 않아 45개 전량이 복사됐다.
//    `orange eyes`·`purple eyes`·`red eyes`·`brown eyes` 가 **한 프롬프트에** 들어갔다.
//
// 규칙은 새로 만들지 않는다. `tools/build_character_presets.mjs:94-102` 가 쓰는 것과
// 같다: **배타 축은 1위 하나만, 나머지는 50% 문턱.** 축 표도 `interactiveAxes.mjs`
// 한 곳에서 가져온다 - 여기에 베껴 두면 언젠가 갈린다.
const CHAR_FEATURE_PCT = 50;

let _exclusiveAxisMap = null;
function exclusiveAxisOf(tag) {
  if (!_exclusiveAxisMap) {
    _exclusiveAxisMap = new Map();
    for (const [ref, rows] of Object.entries(PALETTES || {})) {
      for (const d of (rows || [])) _exclusiveAxisMap.set(String(d.tag).toLowerCase(), ref);
    }
    for (const [ref, def] of Object.entries(SLIDERS || {})) {
      for (const t of ((def || {}).steps || [])) _exclusiveAxisMap.set(String(t).toLowerCase(), ref);
    }
  }
  return _exclusiveAxisMap.get(String(tag || '').trim().toLowerCase()) || '';
}

/** pct 내림차순 목록에서 축별 1위 + 50% 이상만 남긴다. 입력 순서를 믿는다. */
export function pruneCharacterProfileTags(items) {
  const taken = new Set();
  const kept = [];
  for (const item of (Array.isArray(items) ? items : [])) {
    if (!item || !item.tag) continue;
    const axis = exclusiveAxisOf(item.tag);
    if (axis) {
      if (taken.has(axis)) continue;          // 같은 축의 하위 값 - 모순이라 버린다
      taken.add(axis);
      kept.push(item);
    } else if (Number(item.pct) >= CHAR_FEATURE_PCT) {
      kept.push(item);                        // 배타 축이 아닌 특징은 과반만
    }
  }
  return kept;
}

export function autocompleteCandidateForRow(row) {
  return row?.candidate && typeof row.candidate === 'object' ? row.candidate : null;
}

export function autocompleteInsertPolicyForRow(row) {
  if (!row || row.disabled || row._wc_type === 'preset_status' || row._wc_type === 'lora_status') return 'none';
  const candidate = autocompleteCandidateForRow(row);
  return String(candidate?.insertPolicy || row.insertPolicy || 'default').toLowerCase();
}

export function canSelectAutocompleteRow(row, {manual = false} = {}) {
  const policy = autocompleteInsertPolicyForRow(row);
  if (policy === 'none') return false;
  if (manual) return policy === 'default' || policy === 'insert' || policy === 'manual';
  return policy === 'default' || policy === 'insert';
}

// LoRA 부르기 - `<lora:` 와 `lora:` 어느 쪽으로 쳐도 같은 후보가 뜨고, 고르면 `<lora:이름:강도>` 가 된다(사용자 결정 12-27).
// 서버는 core/anima_engine/prompt_loras.py 가 읽고(COMFYUI · ANIMA), WEBUI 는 Forge 가 읽는다. 목록은 LoRA 창이 준다
// ({rows: [{word, label, title, keyword, folder, weight, note, search, variant, epochs, epoch, training}], note}) - LoRA 를 걸 수 없는
// 상태면 null. epochs = 에폭이 여럿인 학습의 대표 줄 {count, last(모르면 0), training(에폭 앞에 적을 이름)} · epoch = 에폭 파일의 번호.
const LORA_ROWS_MAX = 60;

// 캐럿이 있는 LoRA 표기. stage 1 = `<` ~ `<lora`(여는 중) · 2 = 이름을 치는 중 · 0 = 강도 위(후보를 닫는다). 없으면 null.
// 쉼표 조각(getActiveTokenInfo)으로 재지 않는다 - 이름에 쉼표가 들 수 있고, 가중치 묶음 안에도 쓴다.
export function loraTokenAt(value, caret) {
  const text = String(value || '');
  const pos = Number.isInteger(caret) ? caret : text.length;
  const head = text.slice(0, pos);
  const tail = text.slice(pos);
  const angle = /<([^<>\n|]*)$/.exec(head);
  if (angle) {
    const start = angle.index;
    const typed = angle[1].toLowerCase();
    if (typed.length < 5 && 'lora:'.startsWith(typed)) {
      // `>_<` · `:<` 같은 표정 태그의 끝, 이미 있는 `<a|b>` 의 머리에서는 뜨지 않는다
      const opens = start === 0 || /[\s,(\[{>]/.test(text[start - 1]);
      return opens && !/^[^\s,)\]}<]/.test(tail) ? {stage: 1, start, end: pos, query: typed, weight: ''} : null;
    }
    // 앞 조각의 표정 태그(`>_<, lora:ink` · `<3, lora:ink`)는 LoRA 의 `<` 가 아니다 - 아래의 `lora:` 를 마저 본다
    if (!typed.startsWith('lora:')) return typed.includes(',') ? loraBareAt(text, pos) : null;
    const name = angle[1].slice(5);
    if (name.includes(':')) return {stage: 0, start, end: pos, query: '', weight: ''};
    // 닫힌 표기를 고치는 중이면 `>` 까지, 아니면 이름 글자까지만 바꾼다 - 뒤의 태그를 삼키지 않게
    // (쉼표가 든 이름도 닫는 `>` 까지 통째로. ` >_<` 의 `>` 는 닫는 꺾쇠가 아니다)
    const closed = /^[^<>:,\n|]*(?::([^<>,\n|]*))?(?:(?<!\s)>|>(?=[\s,)\]}<]|$))/.exec(tail)
      || /^[^<>:\n|]*(?<!\s)>(?=[\s,)\]}<]|$)/.exec(tail)
      || /^[^<>:\n|]*:[^\S\n]*([+-]?(?:\d+(?:\.\d*)?|\.\d+))[^\S\n]*>/.exec(tail);
    const open = closed || loraOpenTail(tail);
    return {stage: 2, start, end: pos + open[0].length, query: name.trim(), weight: loraWeight(open[1])};
  }
  return loraBareAt(text, pos);
}

function loraBareAt(text, pos) {
  const head = text.slice(0, pos);
  const tail = text.slice(pos);
  const bare = /(?:^|[,\n([{]|&connect:)[^\S\n]*(lora:([^,\n<>|()[\]{}]*))$/i.exec(head);
  if (!bare) return null;
  const start = pos - bare[1].length;
  if (bare[2].includes(':')) return {stage: 0, start, end: pos, query: '', weight: ''};
  const rest = loraOpenTail(tail);
  return {stage: 2, start, end: pos + rest[0].length, query: bare[2].trim(), weight: loraWeight(rest[1])};
}

// 캐럿 뒤의 남은 이름 글자와 `:강도`. 묶음의 가중치(`(a, lora:wc|:1.2)`)는 LoRA 강도가 아니다 - 건드리지 않는다.
function loraOpenTail(tail) {
  return /^[\p{L}\p{N}_.\-/]*(?:(?:[^\S\n]*:[^\S\n]*([+-]?(?:\d+(?:\.\d*)?|\.\d+))|:(?=[^\S\n]*(?:[,\n]|$)))(?![^\S\n]*[\d.)\]}]))?/u.exec(tail);
}

function loraWeight(raw) {
  const text = String(raw || '').trim();
  if (!text || !Number.isFinite(Number(text))) return '';
  const short = String(Number(text));
  return short.includes('e') ? text : short;       // 1e-7 은 서버가 읽지 않는 표기다
}

// `학습 이름-` 까지 쳤다 - 그 학습의 에폭을 최근 것부터. 번호는 짧게(`-12`) 쳐도 되고, 다 맞는 것이 먼저다.
// 마지막 파일은 번호 없는 이름으로 적힌다(서버가 그 이름을 마지막 에폭으로 읽는다).
export function loraEpochRows(query, words) {
  const typed = /^(.+)-(\d{0,6})$/.exec(String(query || '').trim().toLowerCase().replace(/\\/g, '/'));
  if (!typed) return [];
  const list = Array.isArray(words?.rows) ? words.rows : [];
  const digits = typed[2];
  const leads = list.filter(row => row.epochs && [row.epochs.training, row.keyword, row.label]
    .some(name => name && String(name).replace(/\\/g, '/').toLowerCase() === typed[1]));
  const fits = epoch => !digits || (epoch > 0 && (String(epoch).startsWith(digits) || String(epoch).padStart(6, '0').startsWith(digits)));
  return leads.flatMap(lead => {
    const files = list.filter(row => row.variant && row.training === lead.epochs.training && row.name !== lead.name);
    const last = {...lead, word: lead.epochs.training, epoch: lead.epochs.last, isLast: true};
    const found = [last, ...files.sort((a, b) => b.epoch - a.epoch)].filter(row => fits(row.epoch));
    const same = row => Number(Boolean(digits) && row.epoch === Number(digits));
    return found.sort((a, b) => same(b) - same(a)).map(row => ({tag: row.word, _wc_type: 'lora_keyword', cat: '',
      label: row.epoch ? `e${row.epoch}` : '마지막 에폭', group: leads.length > 1 ? (lead.folder || lead.label) : '',
      desc: row.isLast && row.epoch ? '마지막' : '', weight: row.weight, epochOf: lead.label}));
  });
}

// 예약어가 같은 것 > 이름이 같은 것 > 앞부분이 같은 것 > 들어 있는 것 > 제목 · 폴더 · 트리거에 든 것. 에폭 파일(variant)은 학습 이름으로 못 찾을
// 때만 나온다(`redt100_v10-0`) - 처음부터 다 늘어놓으면 같은 학습이 목록을 채운다.
export function loraRows(query, words) {
  const list = Array.isArray(words?.rows) ? words.rows : [];
  if (!list.length) return [{tag: '', _wc_type: 'lora_status', cat: '', desc: words?.note || 'LoRA 파일이 없습니다.'}];
  const q = String(query || '').trim().toLowerCase();
  const rank = row => {
    const names = [row.word, row.keyword, row.label].filter(Boolean).map(name => String(name).toLowerCase());
    if (!q || String(row.keyword || '').toLowerCase() === q) return 0;           // 서버도 예약어를 먼저 본다
    const path = String(row.name || '').replace(/\\/g, '/').replace(/\.[a-z0-9]+$/i, '').toLowerCase();
    if (names.includes(q) || path === q.replace(/\\/g, '/')) return 1;                // 폴더까지 적은 것도 같은 이름이다
    if (names.some(name => name.startsWith(q))) return 2;
    if (names.some(name => name.includes(q))) return 3;
    return [row.title, row.name, ...(row.search || [])].some(text => String(text || '').toLowerCase().includes(q)) ? 4 : -1;
  };
  const found = variant => list.filter(row => Boolean(row.variant) === variant)
    .map(row => ({row, r: rank(row)})).filter(x => x.r >= 0)
    .sort((a, b) => a.r - b.r || String(a.row.label).localeCompare(String(b.row.label), undefined, {numeric: true}));
  let hits = found(false);
  const epochs = loraEpochRows(query, words);
  const show = ({row}) => ({tag: row.word, _wc_type: 'lora_keyword', cat: '', label: row.label,
    group: [row.keyword ? `예약어 ${row.keyword}` : '', row.title && row.title !== row.label ? row.title : '', row.folder]
      .filter(Boolean).join(' · '),
    desc: row.note || '', weight: row.weight, ...(row.epochs ? {epochs: row.epochs} : {})});
  if (epochs.length) {
    return [...hits.filter(x => x.r === 0).map(show), ...epochs, ...hits.filter(x => x.r > 0).map(show)].slice(0, LORA_ROWS_MAX);
  }
  if (!hits.length) hits = found(true);
  else if (q) hits = [...hits.filter(x => x.r === 0), ...found(true).filter(x => x.r === 1), ...hits.filter(x => x.r > 0)];   // 에폭까지 다 적었으면 그 파일(예약어 다음)
  return hits.slice(0, LORA_ROWS_MAX).map(show);
}

// 이미 적어 둔 강도가 있으면 그것을, 없으면 LoRA 창의 값(창에서 켜지 않았으면 1)을 쓴다
export function loraInsertion(token, row) {
  return `<lora:${row.tag}:${token.weight || String(row.weight ?? 1)}>`;
}

export function firstDefaultAutocompleteIndexForRows(rows = []) {
  const index = rows.findIndex(row => canSelectAutocompleteRow(row));
  return index >= 0 ? index : -1;
}

const RATING_KEYS = ['g', 's', 'q', 'e'];

/** 태그 정보 툴팁의 등급별 등장 횟수 줄(사용자 지정 2026-09-24). counts = [g, s, q, e].
 *  카드 **맨 아래**(RELATED 다음) 칸: 'rating' 라벨 · 비율 막대 · 등급 칩(Quick Filter 등급 단추 색) + 수.
 *  칩에 마우스를 올리면 정확한 수와 비율. 수가 없으면(표에 없는 태그) 칸을 그리지 않는다 - 0 과 '모름' 은 다르다. */
export function ratingCountsHtml(counts, fmtCount = n => String(n)) {
  if (!Array.isArray(counts) || counts.length < 4) return '';
  const values = counts.slice(0, 4).map(n => Math.max(0, Number(n) || 0));
  const total = values.reduce((sum, n) => sum + n, 0);
  if (!total) return '';
  const pct = n => `${(n / total * 100).toFixed(1)}%`;
  const bar = RATING_KEYS.map((key, i) => values[i] > 0
    ? `<span class="ttr-seg" data-r="${key}" style="width:${(values[i] / total * 100).toFixed(2)}%"></span>` : '').join('');
  const cells = RATING_KEYS.map((key, i) =>
    `<span class="ttr-cell${values[i] ? '' : ' is-zero'}" data-r="${key}" title="${key.toUpperCase()} ${values[i].toLocaleString('en-US')} (${pct(values[i])})">` +
    `<b>${key.toUpperCase()}</b>${fmtCount(values[i])}</span>`).join('');
  return '<div class="tag-tooltip-ratings"><span class="tag-tooltip-extra-label">rating</span>' +
    `<span class="ttr-bar">${bar}</span><span class="ttr-cells">${cells}</span></div>`;
}

export function normalizeWebuiEscapedTagForLookup(text) {
  return String(text || '').replace(/\\([()])/g, '$1');
}

// 쉼표 조각 안의 **태그 자리** [start, end) - 앞뒤의 가중치 · 괄호 장식을 벗긴 곳.
// 가중치 묶음 안의 쉼표가 조각을 `(a` · `here:1.15)` · `{a` · `smil}` 로 자르면, 예전 규칙(통째로 감싼 괄호 · 끝의
// :가중치만)으로는 `here:1.15)` 가 그대로 질의가 되어 자동완성이 안 떴다(오래된 버그 - 제보 2026-09-29, NAI · WEBUI ·
// ComfyUI 모두). 앞 = 공백 · NAI 가중치(1.2::) · 음수 강조의 - · ( { [ / 뒤 = 공백 · NAI 닫기(::) · ) } ] · :가중치.
// 둥근 괄호는 **짝이 남을 때(또는 통째로 감쌀 때)만** 벗긴다 - `klee (genshin impact)` 의 괄호는 이름이다. 이스케이프
// (`\(` · `\)`)는 셈하지 않는다(WEBUI · ComfyUI 의 이름). 괄호를 벗겨 글자가 안 남으면 두고(`:)` · `;)` 는 태그다),
// 벗겨 빈 태그가 되는 가중치(`:3`)도 둔다.
export function tokenCoreSpan(raw) {
  const text = String(raw || '');
  const worded = s => /[\p{L}\p{N}]/u.test(s);
  const unclosed = s => {   // > 0 = 여는 괄호가 남는다, < 0 = 닫는 괄호가 남는다
    let depth = 0;
    for (let i = 0; i < s.length; i++) {
      if (s[i] === '\\') i += 1;
      else if (s[i] === '(') depth += 1;
      else if (s[i] === ')') depth -= 1;
    }
    return depth;
  };
  const wrapped = s => {    // 첫 ( 가 맨 끝의 ) 와 짝이다 - `(smile:1.2)`
    let depth = 0;
    for (let i = 0; i < s.length; i++) {
      if (s[i] === '\\') { i += 1; continue; }
      if (s[i] === '(') depth += 1;
      else if (s[i] === ')') depth -= 1;
      if (depth <= 0 && i < s.length - 1) return false;
    }
    return depth === 0;
  };
  let start = 0;
  let end = text.length;
  while (start < end) {
    const rest = text.slice(start, end);
    const lead = /^(?:\s+|[+-]?(?:\d+(?:\.\d*)?|\.\d+)::|-(?=\())/.exec(rest);
    if (lead) { start += lead[0].length; continue; }
    if (/^[([{]/.test(rest) && worded(rest.slice(1))
        && (rest[0] !== '(' || unclosed(rest) > 0 || wrapped(rest))) { start += 1; continue; }
    const tail = /(?:\s+|::)$/.exec(rest);
    if (tail) { end -= tail[0].length; continue; }
    if (/[)\]}]$/.test(rest) && rest[rest.length - 2] !== '\\' && worded(rest.slice(0, -1))
        && (!rest.endsWith(')') || unclosed(rest) < 0)) { end -= 1; continue; }
    const weight = /:\s*[-+]?(?:\d+(?:\.\d*)?|\.\d+)$/.exec(rest);
    if (weight && weight.index > 0) { end -= weight[0].length; continue; }
    break;
  }
  return { start, end };
}

/** 슬래시 작은 창(/assist · /translate)이 돌려준 글을 캐럿 자리에 **앞뒤 태그와 쉼표로 이어** 넣을 글(사용자 지정 2026-10-01).
 *  before = 캐럿 앞 글, after = 캐럿 뒤 글. 앞이 비었거나 쉼표 · 줄바꿈으로 끝나면 그대로(`a,` 처럼 붙어 있으면 한 칸), 태그로
 *  끝나면 `, ` 로 가른다(기다리는 동안 글이 통째 바뀌면 태그 끝에 떨어진다 — `sky` + `cat` 이 `skycat` 이 됐다, Codex S1 ③).
 *  뒤에 태그가 이어지면 `, ` 를 붙인다. 넣을 글 앞뒤의 쉼표 · 공백은 걷는다. 넣을 것이 없으면 '' */
export function slashJoinText(before, after, text) {
  const body = String(text || '').replace(/^[\s,]+|[\s,]+$/g, '');
  if (!body) return '';
  const head = String(before || '');
  const lead = !head.trim() || /[,\n][ \t]*$/.test(head) ? (/,$/.test(head) ? ' ' : '') : ', ';
  const rest = String(after || '');
  const tail = !rest.trim() || /^\s*[,\n]/.test(rest) ? '' : ', ';
  return `${lead}${body}${tail}`;
}

/** 작은 창이 답을 기다리는 동안 글이 바뀌었을 수 있다 — 넣을 자리를 다시 찾는다. 글이 그대로거나 캐럿 앞 글이 그대로면 그 자리,
 *  캐럿 뒤 글이 그대로면 끝에서 같은 거리, 아니면 null(부르는 쪽이 지금 캐럿을 쓴다). ⚠️ 빈 앞 · 빈 뒤는 근거가 아니다 — 빈 글은
 *  어디에나 맞아서, 통째 바뀐 글에도 '그대로' 로 읽었다(Codex S1 ③) */
export function slashReanchor(valueAtOpen, caret, value) {
  const was = String(valueAtOpen || '');
  const now = String(value || '');
  const at = Math.max(0, Math.min(Number(caret) || 0, was.length));
  if (now === was) return at;
  const head = was.slice(0, at);
  if (head && now.startsWith(head)) return at;
  const tail = was.slice(at);
  if (tail && now.endsWith(tail)) return now.length - tail.length;
  return null;
}

export function createTagAssistController({
  document,
  window,
  navigator,
  tooltip,
  promptEdit,
  negEdit,
  WebSocket,
  getWs,
  getMode,
  getChunkPanelControl,
  openChunkPanel,
  getChunkAnchor,
  onPromptEdit,
  fireModuleOninput,
  escHtml,
  fmtCount,
  catStyle,
  showToast,
  openTagSearch = null,
  getSlashCommands = null,       // app.js 가 주입하는 명령 레지스트리(호출 시점에 읽는다)
  getEventPresetPanel,
  // LoRA 예약어 목록([{keyword, name, label, folder}]) - 관리형 ANIMA 가 아니면 null. app.js 가 LoRA 창에서 읽어 준다.
  getLoraWords = null,
  // 태그 정보 툴팁(캐럿 위 태그 설명 + RELATED)을 억제할지 묻는 훅. Interactive 편집 팝업처럼
  // 화면을 이미 점유한 UI 위에 큰 툴팁이 겹치면 방해가 된다. 자동완성 드롭다운은 영향 없다.
  isTagInfoSuppressed = () => false,
  // 설정 > 자동완성(사용자 지시 2026-11-07). false 면 후보 목록 · 태그 카드를 띄우지 않는다(실행 PC / 원격 판정은 app.js).
  isAutocompleteEnabled = () => true,
  // 손가락 기기의 후보 자리 - 'bottom'(키보드 위 띠) | 'caret'(PC 와 같음). 기기마다 저장 · 기본값은 app.js 가 정한다.
  getTouchPlacement = () => 'bottom',
}) {
  const tagTooltip = tooltip;
  // 떠 있는 팝업의 원래 자리. 칸이 inlineHost 를 가지면 그 안으로 옮겨 붙이고(창 안 빈 곳에
  // 그린다), 다른 칸으로 넘어가면 여기로 되돌린다.
  const tooltipHome = tagTooltip ? tagTooltip.parentNode : null;

  // 끄기는 프롬프트 칸에만 건다 - 검색칸(bindTagAssist 의 searchField: Search Keyword · 심층 검색 · 시퀀스 포함/제외)은
  // 늘 켠다(Codex 리뷰 2026-11-07 P2-2). target 을 안 주면 지금 칸(acTarget)으로 판정한다.
  function autocompleteOn(target = acTarget) {
    if (target && target._acSearchField) return true;
    try { return isAutocompleteEnabled() !== false; } catch (_) { return true; }
  }

  /** 태그 정보 툴팁 억제 여부. 훅이 던져도 툴팁 로직이 죽지 않게 감싼다. */
  function suppressedTagInfo() {
    try { return !!isTagInfoSuppressed(); } catch (_) { return false; }
  }

  /** 억제 상태에서 이미 떠 있는 태그 정보 툴팁을 닫는다.
   *  정보 툴팁은 tagLookupReadOnly 여부에 따라 두 요소를 쓴다 — 둘 다 닫아야 한다.
   *  (자동완성은 ac-mode 로 같은 tagTooltip 을 쓰므로 acMode 일 때는 건드리지 않는다.) */
  function closeTagInfoTooltips() {
    cancelTagLookup();
    hidePromptInfoTooltip();
    if (!acMode) {
      tagTooltip.classList.remove(
        'open', 'ac-mode', 'left-side', 'preset-event-mode', 'preset-event-observed-mode',
        'preset-event-staged-mode', 'preset-event-expression-mode');
    }
  }
  let lastLookupTag = '';
  // 조회를 보낸 입력칸 - 같은 태그라도 칸이 바뀌면 다시 조회한다(Codex 리뷰 F1: Negative 의 shirt 다음 메인의
  // shirt 로 옮기면 조회를 건너뛰어 카드가 안 떴다. 메인만 추천 줄을 그리니 칸이 다르면 카드도 다르다).
  let lastLookupTarget = null;
  let tagLookupTimer = null;
  // 같은 태그를 다시 보낸 경우도 구분한다. 취소할 때도 번호를 넘겨 다음 전송 전까지 옛 응답을 막는다.
  let lookupSeq = 0;
  function cancelTagLookup() {
    window.clearTimeout(tagLookupTimer);
    window.clearTimeout(tagLookupRetryTimer);
    tagLookupRetryTries = 0;
    lastLookupTag = '';
    lastLookupTarget = null;
    tagLookupReadOnly = false;
    lookupSeq++;
  }
  let tagLookupReadOnly = false;
  let tagChipInfoTooltip = null;
  let chipRowsSpan = null;              // 올린 칩의 카드에서 누를 수 있는 것들의 세로 범위(chipRowsSpanFor)
  let unsavedActionsWatch = null;       // 저장 · 삭제 줄이 뜨고 지는 것을 보는 관찰자(unsavedActionsRect)
  let promptInfoTooltip = null;
  let promptInfoAnchor = null;
  let lastPromptInfoRawTag = '';
  let acMode = false;
  // 휴대폰 띠의 [ⓘ] - 태그 카드를 다 펴 보이는가(이 페이지 동안 기억 - 펴 두고 쓰는 사람은 계속 편다).
  let dockExpanded = false;
  let acResults = [];
  let acSel = -1;
  let renderedAcResults = null;   // 마지막으로 그린 후보 배열 - 같은 배열을 다시 그리면 스크롤 자리를 지킨다
  let acTimer = null;
  let acTranslationTimer = null;
  let visibleTranslatedAutocompleteQuery = '';
  let presetInlineSearchTimer = null;
  let lastAcQuery = '';
  let lastTranslationRequestQuery = '';
  let lastTranslationRequestId = '';
  let autocompleteTranslationRequestSeq = 0;
  // 자동완성 색인이 '준비 중' 이라는 답(첫 기동 · 태그 데이터 설치 직후, 09-27)을 받았을 때 같은 질의 ·
  // 같은 태그를 잠시 뒤 다시 묻는 타이머. 백엔드는 색인을 뒤에서 만들며 기다리지 않고 곧바로 답한다.
  let acPendingTimer = null;
  let acPendingTries = 0;
  let tagLookupRetryTimer = null;
  let tagLookupRetryTries = 0;
  let acTarget = null;
  let presetAutocompleteMeta = null;
  let presetEventContext = {ratingId: 's', personId: '1girl_solo'};
  let presetPersonMenuOpen = false;
  let presetEventSourceResults = [];
  let presetEventSecondarySourceResults = [];
  let presetEventSecondaryResults = [];
  let presetExpressionHoverRow = null;
  let presetEventSearch = '';
  let presetInlineSearchRequestId = 0;
  const hangulRe = /[가-힣ㄱ-ㅎㅏ-ㅣ]/;
  const HANGUL_TRANSLATION_POLL_MS = 600;
  const HANGUL_COMPOSITION_STABLE_RETRY_MS = 600;
  const imeStates = new WeakMap();

  function sendWs(payload) {
    const ws = getWs();
    if (!ws || ws.readyState !== WebSocket.OPEN) return false;
    if (payload.type === 'tag_lookup') {
      if (!tagLookupReadOnly && suppressedTagInfo()) { closeTagInfoTooltips(); return false; }
      payload.req_id = ++lookupSeq;
    }
    ws.send(JSON.stringify(payload));
    return true;
  }

  function isPresetEventsQuery(query) {
    return String(query || '').trim().toLowerCase().startsWith('preset:events');
  }

  function presetEventPrefixAndTail(token) {
    const raw = String(token || '').trim();
    const base = 'preset:events';
    if (!raw.toLowerCase().startsWith(base)) return {prefix: '', tail: ''};
    let tailStart = base.length;
    if (raw[tailStart] === '(') {
      const close = raw.indexOf(')', tailStart + 1);
      if (close > tailStart) tailStart = close + 1;
    }
    return {
      prefix: raw.slice(0, tailStart) || base,
      tail: raw.slice(tailStart).replace(/^\/+/, ''),
    };
  }

  function presetEventTokenWithContext(token, context = {}) {
    const {tail} = presetEventPrefixAndTail(token);
    const rating = String(context.ratingId || presetEventContext.ratingId || 's').trim().toLowerCase();
    const safeRating = ['g', 's', 'q', 'e'].includes(rating) ? rating : 's';
    const person = String(context.personId || presetEventContext.personId || '1girl_solo').trim() || '1girl_solo';
    return `preset:events(${safeRating}|${person})${tail ? '/' + tail : ''}`;
  }

  function switchPresetEventContext(nextContext = {}) {
    presetPersonMenuOpen = false;
    presetEventSearch = '';
    presetEventContext = {...presetEventContext, ...nextContext};
    const nextQuery = isPresetEventsQuery(lastAcQuery)
      ? presetEventTokenWithContext(lastAcQuery, presetEventContext)
      : lastAcQuery;
    const target = acTarget || promptEdit;
    const info = getActiveTokenInfo(target);
    if (info && isPresetEventsQuery(info.stripped)) {
      swapToken(target, info, nextQuery);
    }
    renderAutocomplete();
    requestPresetAutocomplete(nextQuery);
  }

  function isPresetClothesQuery(query) {
    return String(query || '').trim().toLowerCase().startsWith('preset:clothes');
  }

  function isPresetExpressionsQuery(query) {
    return String(query || '').trim().toLowerCase().startsWith('preset:expressions');
  }

  function isLocalPresetQuery(query) {
    return isPresetEventsQuery(query) || isPresetClothesQuery(query) || isPresetExpressionsQuery(query);
  }

  function presetQueryAxis(query) {
    if (isPresetClothesQuery(query)) return 'clothes';
    if (isPresetExpressionsQuery(query)) return 'expressions';
    if (isPresetEventsQuery(query)) return 'events';
    return '';
  }

  function presetEventTokenStage(token) {
    const {tail} = presetEventPrefixAndTail(token);
    const count = tail ? tail.split('/').filter(Boolean).length : 0;
    if (count >= 4) return 'combo';
    if (count === 3) return 'item';
    if (count === 2) return 'subcategory';
    if (count === 1) return 'category';
    return 'axis';
  }

  function presetEventStageLabel(stage) {
    const normalized = String(stage || '').toLowerCase();
    if (normalized === 'combo') return 'Observed combo';
    if (normalized === 'item') return 'Main item';
    if (normalized === 'subcategory') return 'Subcategory';
    if (normalized === 'category') return 'Category';
    if (normalized === 'axis') return 'Events';
    if (normalized === 'status') return 'Status';
    if (normalized === 'error') return 'Error';
    return normalized ? normalized.charAt(0).toUpperCase() + normalized.slice(1) : 'Preset';
  }

  function presetEventNextStageLabel(stage) {
    const normalized = String(stage || '').toLowerCase();
    if (normalized === 'combo') return 'observed combos';
    if (normalized === 'item') return 'main items';
    if (normalized === 'subcategory') return 'subcategories';
    if (normalized === 'category') return 'categories';
    return 'items';
  }

  function presetEventTokenTail(token) {
    return presetEventPrefixAndTail(token).tail;
  }

  function presetEventTokenLabel(token, crumbs = []) {
    const lastCrumb = crumbs[crumbs.length - 1]?.label;
    if (lastCrumb) return lastCrumb;
    const tail = presetEventTokenTail(token);
    const last = tail ? tail.split('/').filter(Boolean).pop() : 'events';
    return String(last || 'events').replace(/[_-]+/g, ' ').replace(/^./, ch => ch.toUpperCase());
  }

  function presetRequestPayload(query) {
    const payload = {type: 'autocomplete_preset', query};
    if (isPresetEventsQuery(query) || isPresetExpressionsQuery(query)) {
      payload.presetContext = {...presetEventContext};
    }
    return payload;
  }

  function presetStatusRow(query, message, status = 'preset', axis = 'events') {
    return {
      tag: String(status || 'preset'),
      value: query,
      count: 0,
      desc: message || `${presetAxisDisplayLabel(axis)} Preset data is not ready.`,
      group: `preset/${axis || 'events'}`,
      cat: 'status',
      _wc_type: 'preset_status',
      disabled: true,
      axis: axis || 'events',
      stage: 'status',
    };
  }

  function showPresetEventStatus(query, message, status = 'loading', axis = 'events') {
    presetAutocompleteMeta = {
      axis,
      stage: status,
      context: {...presetEventContext},
      loadState: {main: status, message},
      dataReady: false,
    };
    presetEventSecondarySourceResults = [];
    presetEventSecondaryResults = [];
    acResults = [presetStatusRow(query, message, status, axis)];
    acSel = 0;
    acMode = true;
    renderAutocomplete();
  }

  /** 떠 있는 팝업을 리모컨 층 위로 올릴지 정한다.
   *
   *  ⚠️ 리모컨 창(10150)·보조 판(10193)은 기본 팝업 층(2230)보다 훨씬 위다 - 그 판에
   *     사는 칸의 팝업을 그대로 두면 **판 뒤에 숨어 아예 안 보인다**(실측).
   *  ⚠️ 태그 **정보** 툴팁 경로는 `acTarget` 을 비워 둔다 - 그래서 초점도 함께 본다.
   *     실제로 정보 툴팁만 판 뒤로 숨는 것을 화면에서 봤다.
   *  메인 프롬프트의 팝업까지 올리지는 않는다(창을 끌 때 유령·제목 툴팁과 순서가 엉킨다). */
  /** 칸이 **창 안에 붙여 그리기**를 원하면 **태그 정보 카드**를 그 자리로 옮긴다(Search 창: 하단의 비어 있는 공간).
   *
   *  ⚠️ 자동완성 목록(acMode)은 옮기지 않는다 - 예전처럼 입력칸 아래 떠 있는 드롭다운이다(사용자 정정
   *     2026-09-25: "Autocomplete 메뉴 자체는 기존 사양. 하단 UI 는 이미 선택된 태그에 대해"). 목록과 카드가
   *     같은 요소라, 모드가 바뀔 때마다 여기서 자리를 다시 정한다.
   *
   *  ⚠️ 판단 기준은 **요소가 지금 어디 붙어 있나**다(플래그가 아니다). 창이 innerHTML 로 다시 그려지면
   *     자리째 사라져 팝업이 문서에서 떨어져 나가는데, 그때도 다음 호출에서 원래 자리로 돌아온다.
   *  돌려주는 값 = 붙여 그리는 자리(없으면 null = 예전처럼 떠 있는 팝업). */
  function syncTooltipHost() {
    if (!tagTooltip) return null;
    const target = acTarget || document.activeElement;
    const host = acMode ? null : target?._tagAssistInlineHost;
    if (host && host.isConnected) {
      if (tagTooltip.parentNode !== host) host.appendChild(tagTooltip);
      tagTooltip.classList.add('inline-host');
      return host;
    }
    tagTooltip.classList.remove('inline-host');
    if (tooltipHome && tagTooltip.parentNode !== tooltipHome) tooltipHome.appendChild(tagTooltip);
    return null;
  }

  function syncTooltipLayer() {
    if (!tagTooltip) return;
    const host = acTarget || document.activeElement;
    // .pe-popup = PE 보조 창(프리셋 관리 · Setting & Preview ...). 떠 있는 창들 위 층(--z-drag-panel-side)에 산다(2026-10-15).
    const on = !!host?.closest?.('.rctl-side, .dragpanel, .pe-popup');
    tagTooltip.classList.toggle('drag-panel-target', on);
    tagChipInfoTooltip?.classList.toggle('drag-panel-target', on);
    promptInfoTooltip?.classList.toggle('drag-panel-target', on);
  }

  function syncTooltipSide() {
    if (!tagTooltip) return;
    if (!acMode && acTarget?._tagAssistInlineHost) { tagTooltip.classList.remove('left-side'); return; }
    tagTooltip.classList.toggle('feature-modal-target', !!acTarget?.closest?.('.char-bench'));
    syncTooltipLayer();
    if (window.innerWidth < 768) return;
    // 캐릭터 퀵 패널(Result 위 C1 · C2 …)의 프롬프트 칸: 카드는 보통 패널 + Find/필터 오른쪽에 뜬다. 거기 자리가
    // 모자랄 때만 왼쪽 프롬프트 자리로 보낸다(사용자 제보 · 결정 2026-10-23) - 그대로 두면 기본 자리(뷰어 왼쪽 위 = 그 패널)로
    // 떨어져 치고 있는 칸을 덮었다.
    const inQuickPanel = !!acTarget?.closest?.('.cq-float') && !quickPanelHasRoomBeside();
    const inModule = acTarget && acTarget.closest('.module-popup, .refine-popup, .tag-filter-popup');
    tagTooltip.classList.toggle('left-side', !!inModule || inQuickPanel);
  }

  // 캐릭터 퀵 패널이 펼쳐져 있으면 그 상자(.cq-box)의 오른쪽 끝. Find · 필터 단추는 카드가 덮어도 된다(사용자 지정
  // 2026-10-23) - 지킬 것은 치고 있는 칸뿐이다. 접혀 있거나 없으면 null.
  const TAG_CARD_SIDE_GAP = 22;
  const TAG_CARD_MIN_WIDTH = 320;
  const TAG_CARD_SAFE_GAP = 10;
  function quickPanelRight() {
    const box = document.querySelector('.cq-float.open .cq-box.is-open')?.getBoundingClientRect();
    if (!box || box.width <= 0 || box.height <= 0) return null;
    return box.right;
  }

  function quickPanelHasRoomBeside() {
    const right = quickPanelRight();
    if (right === null) return true;
    const viewportWidth = window.visualViewport ? window.visualViewport.width : window.innerWidth;
    return right + TAG_CARD_SIDE_GAP + TAG_CARD_MIN_WIDTH + TAG_CARD_SAFE_GAP <= viewportWidth;
  }

  function clearAutocompletePositionStyles() {
    if (!tagTooltip) return;
    tagTooltip.style.removeProperty('top');
    tagTooltip.style.removeProperty('left');
    tagTooltip.style.removeProperty('right');
    tagTooltip.style.removeProperty('max-width');
    tagTooltip.style.removeProperty('max-height');
    tagTooltip.style.removeProperty('width');
  }

  function copyCaretMirrorStyle(source, mirror) {
    const style = window.getComputedStyle(source);
    [
      'boxSizing', 'width', 'height', 'fontFamily', 'fontSize', 'fontWeight',
      'fontStyle', 'letterSpacing', 'textTransform', 'lineHeight', 'paddingTop',
      'paddingRight', 'paddingBottom', 'paddingLeft', 'borderTopWidth',
      'borderRightWidth', 'borderBottomWidth', 'borderLeftWidth',
    ].forEach(name => {
      mirror.style[name] = style[name];
    });
    mirror.style.whiteSpace = source.tagName === 'TEXTAREA' ? 'pre-wrap' : 'pre';
    // 줄바꿈 규칙은 원본 textarea에서 그대로 복사한다. 프롬프트/모듈 textarea는
    // word-break:break-all 이라 긴 토큰을 글자 단위로 끊는데, 미러가 'break-word'(=normal)
    // 로 고정돼 있으면 미러는 긴 토큰을 끊지 않아 캐럿 마커가 박스 오른쪽 바깥으로
    // 밀려나고(좌표는 클리핑돼도 살아있음) 자동완성 팝업이 캐럿이 아닌 화면 오른쪽에 뜬다.
    mirror.style.wordBreak = style.wordBreak || 'normal';
    mirror.style.overflowWrap = style.overflowWrap || style.wordWrap || 'normal';
  }

  function getInputCaretPoint(target) {
    if (!target || target.selectionStart == null) return null;
    const rect = target.getBoundingClientRect();
    if (!rect.width || !rect.height) return null;
    const mirror = document.createElement('div');
    const marker = document.createElement('span');
    mirror.setAttribute('aria-hidden', 'true');
    mirror.style.position = 'fixed';
    mirror.style.visibility = 'hidden';
    mirror.style.pointerEvents = 'none';
    mirror.style.left = `${rect.left}px`;
    mirror.style.top = `${rect.top}px`;
    mirror.style.width = `${rect.width}px`;
    mirror.style.height = `${rect.height}px`;
    mirror.style.overflow = 'hidden';
    copyCaretMirrorStyle(target, mirror);
    // 세로 스크롤바가 떠 있으면 textarea의 실제 줄바꿈 폭은 스크롤바만큼 좁다.
    // 미러는 overflow:hidden 이라 스크롤바가 없어 그만큼 더 넓게 줄바꿈하므로,
    // 스크롤바 폭을 오른쪽 패딩으로 예약해 줄바꿈 지점을 맞춘다(없으면 0).
    const cs = window.getComputedStyle(target);
    const scrollbarW = Math.max(0, target.offsetWidth - target.clientWidth
      - (parseFloat(cs.borderLeftWidth) || 0) - (parseFloat(cs.borderRightWidth) || 0));
    if (scrollbarW > 0) {
      mirror.style.paddingRight = `${(parseFloat(cs.paddingRight) || 0) + scrollbarW}px`;
    }
    mirror.textContent = String(target.value || '').slice(0, target.selectionStart);
    marker.textContent = '\u200b';
    mirror.appendChild(marker);
    document.body.appendChild(mirror);
    mirror.scrollTop = target.scrollTop || 0;
    mirror.scrollLeft = target.scrollLeft || 0;
    const markerRect = marker.getBoundingClientRect();
    const point = {
      left: markerRect.left,
      top: markerRect.top,
      bottom: markerRect.bottom,
    };
    mirror.remove();
    return point;
  }

  // ── 휴대폰 = 키보드 바로 위 띠(사용자 지정 2026-11-06) ─────────────────────────────────────────
  // 손가락 기기에서는 자동완성 후보와 태그 카드를 **보이는 화면의 맨 아래**(= 화상 키보드 바로 위)에 붙인다.
  // 커서 밑에 뜨던 후보는 키보드에 가렸고, 위에 붙던 카드는 치고 있는 칸을 덮었다.
  //  - 후보 = 옆으로 미는 알약 한 줄 + 그 위 한 줄 설명.
  //  - 카드 = 한 줄 설명 + 관련 칩 한 줄. [ⓘ] 를 누르면 RELATED · RATING 까지 다 편다.
  // 마우스 기기(PC)는 그대로다. 프리셋 · 덩어리(chunk) 팝업은 제 모양이 따로 있어 건드리지 않는다.
  function isPhoneDockSurface() {
    if (!tagTooltip?.classList.contains('open')) return false;
    if (tagTooltip.classList.contains('preset-event-mode') || tagTooltip.classList.contains('chunk-ac-mode')) return false;
    // 자리는 설정 > 자동완성 > [터치 기기에서 후보 위치] 가 정한다(기기마다 저장). 기본값은 app.js 가 기기로 고른다 -
    // 터치 화면 윈도 노트북 · 태블릿(ASUS Z Flow 등)도 coarse / hover:none 으로 잡혀 2.0.68 에서 후보가 맨 아래로 갔다
    // (사용자 제보 2026-11-07). 그래서 윈도 기본 = 커서 옆, 나머지 = 화면 아래. 8인치 윈도 태블릿은 화면 아래로 바꿔 쓴다.
    let placement = 'bottom';
    try { placement = getTouchPlacement() === 'caret' ? 'caret' : 'bottom'; } catch (_) { /* 기본 */ }
    if (placement !== 'bottom') return false;
    try {
      return window.matchMedia('(pointer: coarse)').matches || window.matchMedia('(hover: none)').matches;
    } catch (_) {
      return false;
    }
  }

  function setPhoneDock(on) {
    if (!tagTooltip) return false;
    if (on) {
      tagTooltip.classList.add('phone-dock');
      tagTooltip.classList.remove('left-side');
      return true;
    }
    if (tagTooltip.classList.contains('phone-dock')) {
      tagTooltip.classList.remove('phone-dock', 'dock-collapsed', 'dock-expanded');
      tagTooltip.style.removeProperty('width');
    }
    return false;
  }

  function positionDockedTooltip() {
    const vv = window.visualViewport;
    const viewTop = vv ? vv.offsetTop : 0;
    const viewLeft = vv ? vv.offsetLeft : 0;
    const viewWidth = vv ? vv.width : window.innerWidth;
    const viewHeight = vv ? vv.height : window.innerHeight;
    // 접고 펴기는 태그 카드에만. '자동완성 준비 중…' 안내는 acMode 가 꺼져 있어도 ac-mode 판이다 - 변수로 가르면
    // 접힌 카드 규칙이 그 안내까지 숨겨 빈 띠가 됐다(Codex 리뷰 2026-11-06).
    const isCard = !tagTooltip.classList.contains('ac-mode');
    const expanded = isCard && dockExpanded;
    tagTooltip.classList.toggle('dock-collapsed', isCard && !dockExpanded);
    tagTooltip.classList.toggle('dock-expanded', expanded);
    const maxHeight = Math.max(80, Math.round(viewHeight * (expanded ? 0.5 : 0.4)));
    tagTooltip.style.left = `${Math.round(viewLeft)}px`;
    tagTooltip.style.right = 'auto';
    tagTooltip.style.width = `${Math.round(viewWidth)}px`;
    tagTooltip.style.maxWidth = `${Math.round(viewWidth)}px`;
    tagTooltip.style.maxHeight = `${maxHeight}px`;
    // 폭 · 상한을 먼저 걸고 잰다 - 바닥을 보이는 화면 맨 아래(키보드 윗변)에 맞춘다.
    const height = Math.min(maxHeight, tagTooltip.getBoundingClientRect().height || 0);
    tagTooltip.style.top = `${Math.round(viewTop + viewHeight - height)}px`;
  }

  // 키보드가 오르내리거나 화면이 밀리면 보이는 화면이 바뀐다 - 띠를 따라 붙인다.
  function onDockViewportChange() {
    if (tagTooltip?.classList.contains('phone-dock') && tagTooltip.classList.contains('open')) positionDockedTooltip();
  }
  window.visualViewport?.addEventListener('resize', onDockViewportChange);
  window.visualViewport?.addEventListener('scroll', onDockViewportChange);
  // 띠의 빈 곳을 눌러도 입력칸이 초점을 잃지 않게(잃으면 키보드가 내려가며 띠도 닫힌다).
  tagTooltip?.addEventListener('mousedown', event => {
    if (tagTooltip.classList.contains('phone-dock') && !event.target.closest?.('input, textarea, select')) {
      event.preventDefault();
    }
  });

  // 접힌 카드에 남길 칩 한 줄 - 맨 앞의 관계 줄(implies · related · 추천 줄의 첫 줄).
  function markDockStrip(root) {
    const strip = root.querySelector(':scope > .tag-tooltip-extra:not(.char-details-row), .tag-reco .tag-reco-row');
    if (!strip) return;
    strip.classList.add('tt-dock-strip');
    if (strip.parentElement && strip.parentElement !== root) strip.parentElement.classList.add('tt-dock-strip-host');
  }

  function positionAutocompleteTooltip() {
    if (!tagTooltip) return;
    const target = acTarget || promptEdit;
    const targetRect = target?.getBoundingClientRect?.();
    const caret = getInputCaretPoint(target);
    const viewport = window.visualViewport || {
      width: window.innerWidth,
      height: window.innerHeight,
      offsetLeft: 0,
      offsetTop: 0,
    };
    const margin = 8;
    const gap = 5;
    const fallbackLeft = targetRect ? targetRect.left : viewport.offsetLeft + margin;
    const fallbackBottom = targetRect ? targetRect.bottom : viewport.offsetTop + 48;
    const anchorLeft = Math.max(viewport.offsetLeft + margin, caret?.left ?? fallbackLeft);
    const anchorBottom = caret?.bottom ?? fallbackBottom;
    const observedPresetPopup = tagTooltip.classList.contains('preset-event-observed-mode');
    const stagedPresetPopup = tagTooltip.classList.contains('preset-event-staged-mode');
    const expressionPresetPopup = tagTooltip.classList.contains('preset-event-expression-mode');
    const widthCeiling = stagedPresetPopup ? 700 : (observedPresetPopup ? 760 : (expressionPresetPopup ? 680 : 560));
    const widthFloor = (observedPresetPopup || stagedPresetPopup || expressionPresetPopup) ? 430 : 280;
    const maxWidth = Math.max(widthFloor, Math.min(widthCeiling, viewport.width - margin * 2));
    const measured = tagTooltip.getBoundingClientRect();
    const width = Math.min(maxWidth, measured.width || maxWidth);
    const maxLeft = viewport.offsetLeft + viewport.width - width - margin;
    const left = Math.max(viewport.offsetLeft + margin, Math.min(anchorLeft, maxLeft));
    const belowTop = anchorBottom + gap;
    const maxHeightBelow = viewport.offsetTop + viewport.height - belowTop - margin;
    const height = measured.height || 220;
    const top = maxHeightBelow >= Math.min(height, 160)
      ? belowTop
      : Math.max(viewport.offsetTop + margin, (caret?.top ?? fallbackBottom) - height - gap);
    const maxHeight = Math.max(120, viewport.offsetTop + viewport.height - top - margin);
    tagTooltip.classList.remove('left-side');
    tagTooltip.style.top = `${Math.round(top)}px`;
    tagTooltip.style.left = `${Math.round(left)}px`;
    tagTooltip.style.right = 'auto';
    tagTooltip.style.maxWidth = `${Math.round(maxWidth)}px`;
    tagTooltip.style.maxHeight = `${Math.round(maxHeight)}px`;
  }

  // 결과 뷰어의 저장 · 삭제 줄(#resultUnsavedActions). 떠 있을 때만 자리를 돌려준다.
  // 이 줄이 나타나거나 사라지면 떠 있는 카드의 자리를 다시 잡는다(생성이 끝나며 줄이 생기는 경우).
  function unsavedActionsRect() {
    const row = document.getElementById('resultUnsavedActions');
    if (!row) return null;
    if (!unsavedActionsWatch && typeof MutationObserver === 'function') {
      unsavedActionsWatch = new MutationObserver(() => {
        if (tagTooltip?.classList.contains('open') && !acMode) positionTagTooltip();
      });
      unsavedActionsWatch.observe(row, {attributes: true, attributeFilter: ['hidden', 'class', 'style']});
    }
    if (row.hidden) return null;
    const rect = row.getBoundingClientRect();
    return rect.width > 0 && rect.height > 0 ? rect : null;
  }

  function positionTagTooltip() {
    if (syncTooltipHost()) {
      setPhoneDock(false);
      // 창 안 자리에서는 흐름대로 놓인다 - 떠 있는 팝업의 좌표·상한을 전부 걷는다.
      clearAutocompletePositionStyles();
      for (const name of ['--tag-tooltip-top', '--tag-tooltip-left', '--tag-tooltip-max-width', '--tag-tooltip-max-height']) {
        tagTooltip.style.removeProperty(name);
      }
      tagTooltip.classList.remove('left-side');
      // ⚠️ 층 맞추기는 **건너뛰지 않는다.** 카드 자체는 창 안이라 층이 필요 없지만, 카드 칩에 올리면
      //    뜨는 칩 설명 말풍선·읽기 전용 카드는 여전히 떠 있는 요소다 - 여기서 돌아가 버리면 그것들이
      //    기본 층(2230)에 남아 창(10150~) **뒤에** 깔린다(사용자 제보 2026-09-25).
      syncTooltipLayer();
      return;
    }
    syncTooltipLayer();
    if (setPhoneDock(isPhoneDockSurface())) {
      positionDockedTooltip();
      return;
    }
    if (acMode) {
      positionAutocompleteTooltip();
      return;
    }
    clearAutocompletePositionStyles();
    // 캐릭터 퀵 패널 칸이면 **놓을 때마다** 좌우를 다시 정한다 - 카드를 연 채 창을 줄이면 오른쪽 자리가 사라져 패널 위로
    // 떨어지고, 넓히면 쓸데없이 왼쪽에 남았다(Codex 리뷰 2026-10-23). syncTooltipSide 와 같은 판정.
    if (tagTooltip && acTarget?.closest?.('.cq-float') && window.innerWidth >= 768) {
      tagTooltip.classList.toggle('left-side', !quickPanelHasRoomBeside());
    }
    if (!tagTooltip || window.innerWidth < 768) {
      tagTooltip?.style.removeProperty('--tag-tooltip-top');
      tagTooltip?.style.removeProperty('--tag-tooltip-left');
      tagTooltip?.style.removeProperty('--tag-tooltip-max-width');
      tagTooltip?.style.removeProperty('--tag-tooltip-max-height');
      return;
    }

    const viewerWrapper = document.querySelector('.viewer-wrapper');
    const tabBar = document.querySelector('.right-tab-bar');
    const viewerRect = viewerWrapper?.getBoundingClientRect();
    const tabRect = tabBar?.getBoundingClientRect();
    const viewportHeight = window.visualViewport ? window.visualViewport.height : window.innerHeight;
    const viewportWidth = window.visualViewport ? window.visualViewport.width : window.innerWidth;
    const viewportTop = window.visualViewport ? window.visualViewport.offsetTop : 0;
    const safeGap = 10;
    const sideGap = 22;
    const safeTop = tabRect
      ? tabRect.bottom + safeGap
      : viewportTop + 44;
    let top = Math.max(viewportTop + safeGap, safeTop);
    let maxHeight = Math.max(180, viewportHeight - (top - viewportTop) - safeGap);

    // **Assist 창 안 편집칸이면 그 창 바로 왼쪽, 편집칸 높이에 붙인다**(사용자 지정 2026-09-28). 기본 자리(뷰어 왼쪽 위)는
    // Assist 창이 떠 있는 곳이라 창 머리를 덮었고, 왼쪽 프롬프트 영역(left-side)에 두니 메인 프롬프트에 붙은 것처럼 보였다.
    // 창 왼쪽에 280px 가 안 남으면 기본 자리로. Interactive 의 씬 태그 판 자리보다 먼저 본다 — 뒤에 두니 Interactive 에서는
    // 판 위에 붙었다(Codex 11차 R9).
    const assistBox = acTarget?.closest?.('.as-overlay');
    if (assistBox) {
      const box = assistBox.getBoundingClientRect();
      const room = box.left - 8 - safeGap;
      if (room >= 280) {
        const wCeil = Math.min(560, room);
        const bottom = viewportTop + viewportHeight - safeGap;
        tagTooltip.style.setProperty('--tag-tooltip-max-width', `${Math.round(wCeil)}px`);
        tagTooltip.style.setProperty('--tag-tooltip-max-height', `${Math.round(bottom - (viewportTop + safeGap))}px`);
        const measured = tagTooltip.getBoundingClientRect();
        const w = Math.min(measured.width || wCeil, wCeil);
        const h = Math.min(measured.height || 220, bottom - (viewportTop + safeGap));
        const anchorTop = acTarget.getBoundingClientRect().top;
        const tipTop = Math.max(viewportTop + safeGap, Math.min(anchorTop, bottom - h));
        tagTooltip.style.setProperty('--tag-tooltip-top', `${Math.round(tipTop)}px`);
        tagTooltip.style.setProperty('--tag-tooltip-left', `${Math.round(box.left - 8 - w)}px`);
        tagTooltip.style.setProperty('--tag-tooltip-max-height', `${Math.round(bottom - tipTop)}px`);
        return;
      }
    }

    // **Interactive 에서는 씬 태그 판 바로 위에 붙인다**(사용자 지정 2026-08-11).
    // 기본 자리는 화면 맨 위인데, Interactive 는 태그를 다루는 손이 아래쪽 씬 태그
    // 판에 있다 - 아래에서 만지는데 설명은 위에서 뜨니 눈이 화면을 세로로 왕복했다.
    // 바닥을 판 위에 맞추고 **위로 자란다**. 자리가 모자라면 위 여백까지만 쓰고
    // 스스로 스크롤한다(카드에 overflow-y: auto 가 걸려 있다).
    const scenePanel = document.getElementById('resultInfoPanel');
    const sceneRect = (document.body.classList.contains('interactive-mode') && scenePanel)
      ? scenePanel.getBoundingClientRect() : null;
    if (sceneRect && sceneRect.height > 0) {
      const floor = sceneRect.top - safeGap;
      const ceil = Math.max(viewportTop + safeGap, safeTop);
      const room = floor - ceil;
      if (room > 120) {
        // **재기 전에 자리를 다 열어 둔다.** 지난번 상한이 남아 있으면 그 안에서
        // 재게 되어, 카드가 한 번 작아지면 다음 태그의 설명이 길어도 계속 그
        // 크기에 갇힌다 - 잴 때마다 상한이 스스로를 깎는다. 폭도 같은 함정이다.
        const wCeil = Math.max(320, Math.min(680, viewerRect
          ? viewerRect.width - sideGap * 2 : viewportWidth - safeGap * 2));
        tagTooltip.style.setProperty('--tag-tooltip-max-height', Math.round(room) + 'px');
        tagTooltip.style.setProperty('--tag-tooltip-max-width', Math.round(wCeil) + 'px');
        const measured = tagTooltip.getBoundingClientRect();

        // 세로: 바닥을 씬 태그 판 위에 맞추고 위로 자란다.
        top = Math.max(ceil, floor - Math.min(measured.height || 220, room));
        maxHeight = room;      // 위 여백까지는 쓸 수 있다 - 넘치면 스스로 스크롤

        // 가로: **가운데로 몬다**(사용자 지정 2026-08-11). 왼쪽 끝에 두면 에셋
        // 버튼(C1/ASSETS)을 덮고, 오른쪽 끝은 앞으로 씬 버튼이 쓸 자리다.
        //
        // 기준은 **씬 태그 판**이다. 뷰어(.viewer-wrapper)로 재면 오른쪽 히스토리
        // 레일까지 폭에 들어가 그만큼 오른쪽으로 쏠린다(사용자 지적) - 카드가
        // 딸린 곳이 이 판이니 눈도 이 판과 견준다.
        const w = Math.min(measured.width || wCeil, wCeil);
        const mid = sceneRect.left + sceneRect.width / 2;
        const maxLeft = sceneRect.right - w - safeGap;
        const minLeft = sceneRect.left + safeGap;
        const left = Math.max(minLeft, Math.min(mid - w / 2, maxLeft));
        tagTooltip.style.setProperty('--tag-tooltip-top', Math.round(top) + 'px');
        tagTooltip.style.setProperty('--tag-tooltip-max-height', Math.round(maxHeight) + 'px');
        tagTooltip.style.setProperty('--tag-tooltip-left', Math.round(left) + 'px');
        tagTooltip.style.setProperty('--tag-tooltip-max-width', Math.round(wCeil) + 'px');
        return;
      }
    }

    tagTooltip.style.setProperty('--tag-tooltip-top', `${Math.round(top)}px`);
    tagTooltip.style.setProperty('--tag-tooltip-max-height', `${Math.round(maxHeight)}px`);

    if (tagTooltip.classList.contains('left-side')) {
      tagTooltip.style.removeProperty('--tag-tooltip-left');
      tagTooltip.style.removeProperty('--tag-tooltip-max-width');
      return;
    }

    let left = viewerRect
      ? Math.min(viewerRect.left + sideGap, viewportWidth - 320 - safeGap)
      : 494;
    // ⚠️ **캐릭터 퀵 패널이 바로 이 자리에 떠 있다.** 기본 자리가 뷰어 왼쪽 위인데,
    //    그 패널도 거기 얹힌다 - 그대로 두면 이 카드가 슬롯을 통째로 덮는다
    //    (사용자 제보: C1/C2 가 안 보였다). 패널이 열려 있으면 그 오른쪽에서 시작한다.
    //    오른쪽에 최소 폭(320)이 안 남으면 원래 자리를 지킨다 - 밀다가 화면 밖으로
    //    나가는 것이 덮이는 것보다 나쁘다.
    //
    //    **펼쳐진 때만** 비켜선다(`.cq-box.is-open`). 접혀 있으면 머리줄 한 칸이라
    //    가릴 슬롯이 없다 - 그때까지 밀면 원래 자리를 괜히 잃는다.
    const quickRight = quickPanelRight();
    if (quickRight !== null) {
      const beside = quickRight + sideGap;
      if (beside + 320 + safeGap <= viewportWidth) left = Math.max(left, beside);
    }
    const availableWidth = viewerRect
      ? viewerRect.right - left - sideGap
      : viewportWidth - left - safeGap;
    const maxWidth = Math.max(320, Math.min(680, availableWidth));

    tagTooltip.style.setProperty('--tag-tooltip-left', `${Math.round(Math.max(safeGap, left))}px`);
    tagTooltip.style.setProperty('--tag-tooltip-max-width', `${Math.round(maxWidth)}px`);

    // **저장 · 삭제 줄을 덮지 않는다**(사용자 승인 2026-12-13). 기본 자리(뷰어 왼쪽 위)는 그 줄과 같은 높이라
    // 카드가 단추를 통째로 가렸고, 카드는 pointer-events: none 이라 **안 보이는 단추가 클릭을 받았다**
    // (삭제를 모르고 누른다). 줄이 떠 있고 카드와 겹칠 때만 카드를 그 줄 아래에서 시작한다 - 폭을 줄여
    // 비키면 1024 폭에서 308px 밖에 안 남는다. 위에서 기본 top 을 먼저 써 두고 재므로 매번 같은 답이 나온다.
    const unsaved = unsavedActionsRect();
    if (unsaved) {
      const card = tagTooltip.getBoundingClientRect();
      const covers = card.width > 0 && card.left < unsaved.right && card.right > unsaved.left
        && card.top < unsaved.bottom && card.bottom > unsaved.top;
      if (covers) {
        const lowered = Math.ceil(unsaved.bottom) + 8;
        const room = Math.max(180, viewportHeight - (lowered - viewportTop) - safeGap);
        tagTooltip.style.setProperty('--tag-tooltip-top', `${lowered}px`);
        tagTooltip.style.setProperty('--tag-tooltip-max-height', `${Math.round(room)}px`);
      }
    }
  }

  function ensurePromptInfoTooltip() {
    if (!promptInfoTooltip) {
      promptInfoTooltip = document.createElement('div');
      promptInfoTooltip.className = 'result-info-tag-popup';
      document.body.appendChild(promptInfoTooltip);
    }
    return promptInfoTooltip;
  }

  function hidePromptInfoTooltip() {
    if (tagLookupReadOnly) cancelTagLookup();
    if (promptInfoTooltip) promptInfoTooltip.classList.remove('open');
  }

  /** 읽기 전용 정보 카드를 창 안 자리(host)에 붙여 그리거나(Tag Filter 층의 아래 빈 자리 - 칩을 누를 때),
   *  host 가 없으면 예전처럼 문서에 떠 있게 되돌린다. */
  function placePromptInfoTooltip(host) {
    const popup = ensurePromptInfoTooltip();
    if (host && host.isConnected) {
      if (popup.parentNode !== host) host.appendChild(popup);
      popup.classList.add('inline-host');
      for (const name of ['left', 'top', 'maxWidth', 'maxHeight']) popup.style[name] = '';
      return;
    }
    popup.classList.remove('inline-host');
    if (popup.parentNode !== document.body) document.body.appendChild(popup);
  }

  function copyTextFallback(text) {
    if (typeof document.execCommand !== 'function') return false;
    const textarea = document.createElement('textarea');
    textarea.value = text;
    textarea.setAttribute('readonly', '');
    textarea.style.position = 'fixed';
    textarea.style.left = '-9999px';
    textarea.style.top = '0';
    textarea.style.opacity = '0';
    document.body.appendChild(textarea);
    textarea.focus();
    textarea.select();
    textarea.setSelectionRange(0, textarea.value.length);
    let copied = false;
    try {
      copied = document.execCommand('copy');
    } catch (_) {
      copied = false;
    }
    textarea.remove();
    return copied;
  }

  async function copyTextToClipboard(text) {
    const value = String(text || '');
    if (!value) return false;
    if (copyTextFallback(value)) return true;
    if (navigator.clipboard?.writeText) {
      try {
        await navigator.clipboard.writeText(value);
        return true;
      } catch (_) {
        return false;
      }
    }
    return false;
  }

  function positionPromptInfoTooltip() {
    if (!promptInfoTooltip || !promptInfoTooltip.classList.contains('open')) return;
    if (promptInfoTooltip.classList.contains('inline-host')) return;   // 창 안 자리 - 흐름대로 놓인다
    const panel = document.getElementById('resultInfoPanel');
    const header = panel?.querySelector('.result-info-header');
    const label = header?.querySelector('span');
    const anchor = label || header || promptInfoAnchor || panel;
    if (!anchor) return;

    const viewport = window.visualViewport || {
      width: window.innerWidth,
      height: window.innerHeight,
      offsetLeft: 0,
      offsetTop: 0,
    };
    const margin = 10;
    const gap = 8;
    const panelRect = panel?.getBoundingClientRect();
    const anchorRect = anchor.getBoundingClientRect();
    const maxWidth = Math.max(260, Math.min(680, (panelRect?.width || viewport.width) - margin * 2));
    const maxHeight = Math.min(420, Math.max(140, anchorRect.top - viewport.offsetTop - margin - gap));
    promptInfoTooltip.style.maxWidth = `${Math.round(maxWidth)}px`;
    promptInfoTooltip.style.maxHeight = `${Math.round(maxHeight)}px`;

    const popupRect = promptInfoTooltip.getBoundingClientRect();
    const minLeft = viewport.offsetLeft + margin;
    const maxLeft = viewport.offsetLeft + viewport.width - popupRect.width - margin;
    let left = panelRect ? panelRect.left + 18 : anchorRect.left;
    left = Math.max(minLeft, Math.min(left, maxLeft));

    const minTop = viewport.offsetTop + margin;
    let top = anchorRect.top - popupRect.height - gap;
    if (top < minTop) top = Math.min(anchorRect.bottom + gap, viewport.offsetTop + viewport.height - popupRect.height - margin);
    top = Math.max(minTop, top);

    promptInfoTooltip.style.left = `${Math.round(left)}px`;
    promptInfoTooltip.style.top = `${Math.round(top)}px`;
  }

  function extraTagInfoFor(infoMap, tag) {
    if (!infoMap || !tag) return null;
    const key = String(tag);
    return infoMap[key] || infoMap[key.toLowerCase()] || null;
  }

  function renderTooltipExtraTag(tag, infoMap, extraClass = '', extraAttrs = '') {
    const tagText = String(tag || '');
    const info = extraTagInfoFor(infoMap, tagText);
    const desc = info?.desc || '';
    const groupText = info ? [info.group, info.subgroup].filter(Boolean).join(' / ') : '';
    const countValue = Number(info?.count || 0);
    const countText = countValue > 0 ? fmtCount(countValue) : '';
    const classes = ['tag-tooltip-extra-tag'];
    if (extraClass) classes.push(extraClass);
    if (desc) classes.push('has-hover-info');
    const attrs = [
      `class="${classes.join(' ')}"`,
      `data-insert="${escHtml(tagText)}"`,
    ];
    if (extraAttrs) attrs.push(extraAttrs);
    if (desc) {
      attrs.push(`data-tooltip-title="${escHtml(info.tag || tagText)}"`);
      attrs.push(`data-tooltip-desc="${escHtml(desc)}"`);
      if (groupText) attrs.push(`data-tooltip-group="${escHtml(groupText)}"`);
      if (countText) attrs.push(`data-tooltip-count="${escHtml(countText)}"`);
      if (info.cat) attrs.push(`data-tooltip-cat="${escHtml(info.cat)}"`);
    }
    return `<span ${attrs.join(' ')}>${escHtml(tagText)}</span>`;
  }

  function autocompleteInfoAttrs(result, title, descOverride = null) {
    const desc = String(descOverride ?? result?.desc ?? result?.prompt ?? '').trim();
    if (!desc) return '';
    const groupText = [result?.group, result?.subgroup].filter(Boolean).join(' / ');
    const countValue = Number(result?.count || 0);
    const countText = countValue > 0 ? fmtCount(countValue) : '';
    const attrs = [
      `data-tooltip-title="${escHtml(title || result?.tag || '')}"`,
      `data-tooltip-desc="${escHtml(desc)}"`,
    ];
    if (groupText) attrs.push(`data-tooltip-group="${escHtml(groupText)}"`);
    if (countText) attrs.push(`data-tooltip-count="${escHtml(countText)}"`);
    if (result?.cat) attrs.push(`data-tooltip-cat="${escHtml(result.cat)}"`);
    return ` ${attrs.join(' ')}`;
  }

  function bindAutocompleteInfoHover(root) {
    if (root?.classList?.contains('preset-event-expression-mode')) return;
    root.querySelectorAll('.tag-ac-item[data-tooltip-desc]').forEach(el => {
      el.addEventListener('mouseenter', e => showTagChipInfoTooltip(el, e));
      el.addEventListener('mousemove', e => positionTagChipInfoTooltip(el, e));
      el.addEventListener('mouseleave', hideTagChipInfoTooltip);
    });
  }

  function normalizePromptInfoLookupTag(raw) {
    let text = String(raw || '').trim();
    if (!text || text.startsWith('#')) return '';
    while (/^[+-]?(?:\d+(?:\.\d*)?|\.\d+)::\s*/.test(text)) {
      text = text.replace(/^[+-]?(?:\d+(?:\.\d*)?|\.\d+)::\s*/, '').trim();
    }
    text = text.replace(/\s*::\s*$/, '').trim();
    text = stripAutocompleteTokenDecorators(text);
    text = text.replace(/^(artist|character|copyright|general|meta):/i, '').trim();
    if (!text || text.startsWith('$') || text.startsWith('__')) return '';
    return text;
  }

  function renderPromptInfoToken(raw) {
    const source = String(raw || '');
    const leading = source.match(/^\s*/)?.[0] || '';
    const trailing = source.match(/\s*$/)?.[0] || '';
    const core = source.trim();
    if (!core) return escHtml(source);
    const lookupTag = normalizePromptInfoLookupTag(core);
    if (!lookupTag) return escHtml(source);
    return escHtml(leading) +
      `<button type="button" class="generation-info-tag" data-tag="${escHtml(lookupTag)}" data-copy-tag="${escHtml(core)}" title="Show tag info">${escHtml(core)}</button>` +
      escHtml(trailing);
  }

  function renderPromptInfoText(text) {
    const parts = String(text || '').split(',');
    return parts.map((part, index) => {
      const rendered = renderPromptInfoToken(part);
      return index < parts.length - 1 ? rendered + '<span class="generation-info-comma">,</span>' : rendered;
    }).join('');
  }

  function renderPromptInfoHtml(label, text) {
    return `<div class="pf-island"><span class="pf-label">${escHtml(label)}</span>` +
      `<span class="generation-info-tags">${renderPromptInfoText(text)}</span></div>`;
  }

  function lookupPromptInfoTag(tag, options = {}) {
    const lookupOptions = options && options.nodeType ? {anchor: options} : options;
    const lookupTag = normalizePromptInfoLookupTag(tag);
    if (!lookupTag) return;
    if (isLocalPresetQuery(lookupTag)) {
      void lookupPresetEventTokenInfo(lookupTag, {
        readOnly: true,
        anchor: lookupOptions?.anchor || null,
        rawTag: lookupOptions?.rawTag || tag || lookupTag,
      });
      return;
    }
    acMode = false;
    cancelTagLookup();
    acTarget = null;
    lastLookupTag = lookupTag;
    tagLookupReadOnly = true;
    promptInfoAnchor = lookupOptions?.anchor || null;
    lastPromptInfoRawTag = String(lookupOptions?.rawTag || tag || lookupTag).trim();
    hideTagChipInfoTooltip();
    tagTooltip.classList.remove('open', 'ac-mode', 'left-side', 'preset-event-mode', 'preset-event-observed-mode', 'preset-event-staged-mode', 'preset-event-expression-mode');
    const promptPopup = ensurePromptInfoTooltip();
    placePromptInfoTooltip(lookupOptions?.host || null);
    promptPopup.innerHTML = '<div class="tag-tooltip-main"><span class="tag-tooltip-tag">loading...</span></div>';
    promptPopup.classList.add('open');
    positionPromptInfoTooltip();
    sendWs({type: 'tag_lookup', tag: lookupTag});
  }

  function presetEventTooltipRoot(readOnly) {
    return readOnly ? ensurePromptInfoTooltip() : tagTooltip;
  }

  function presetAxisLabel(axis) {
    if (axis === 'expressions') return 'Expression';
    return axis === 'clothes' ? 'Clothes' : 'Event';
  }

  function presetAxisDisplayLabel(axis) {
    if (axis === 'expressions') return 'Expression';
    if (axis === 'clothes') return 'Clothes';
    return 'Event';
  }

  function showPresetEventTooltipLoading(token, {readOnly = false, anchor = null, rawTag = ''} = {}) {
    acMode = false;
    cancelTagLookup();
    acTarget = readOnly ? null : acTarget;
    lastLookupTag = token;
    lastLookupTarget = acTarget;
    tagLookupReadOnly = !!readOnly;
    promptInfoAnchor = anchor || null;
    lastPromptInfoRawTag = String(rawTag || token).trim();
    hideTagChipInfoTooltip();
    tagTooltip.classList.remove('open', 'ac-mode', 'left-side', 'preset-event-mode', 'preset-event-observed-mode', 'preset-event-staged-mode', 'preset-event-expression-mode');
    const root = presetEventTooltipRoot(readOnly);
    root.innerHTML = '<div class="tag-tooltip-main"><span class="tag-tooltip-tag">Loading preset...</span></div>';
    root.classList.add('open');
    if (readOnly) positionPromptInfoTooltip();
    else {
      hidePromptInfoTooltip();
      syncTooltipSide();
      positionTagTooltip();
    }
  }

  function bindPresetEventTooltipActions(root, readOnly) {
    bindTagChipInfoHover(root);
    root.querySelectorAll('.tag-tooltip-extra-tag[data-insert]').forEach(el => {
      el.addEventListener('mousedown', e => {
        e.preventDefault();
        hideTagChipInfoTooltip();
        const tag = el.dataset.insert || '';
        if (!tag) return;
        if (readOnly) {
          lookupPromptInfoTag(tag);
          return;
        }
        const target = acTarget || promptEdit;
        const info = getActiveTokenInfo(target);
        if (!info) return;
        const text = target.value;
        const _st = target.scrollTop, _sl = target.scrollLeft; // value 재대입 scrollTop 리셋 → 복원
        target.value = text.substring(0, info.end) + ', ' + tag + text.substring(info.end);
        const newPos = info.end + 2 + tag.length;
        target.selectionStart = target.selectionEnd = newPos;
        target.focus({ preventScroll: true }); // 복원 전 focus(미포커스 시 재스크롤 방지, Codex)
        target.scrollTop = _st; target.scrollLeft = _sl; // 긴 프롬프트 스크롤 점프 방지
        if (target === promptEdit) onPromptEdit();
        else fireModuleOninput(target);
        lastLookupTag = '';
        checkTagHint();
      });
    });
    const tagCopyBtn = root.querySelector('.tag-tooltip-copy-btn');
    if (tagCopyBtn) {
      tagCopyBtn.addEventListener('click', e => {
        e.preventDefault();
        e.stopPropagation();
        copyTextToClipboard(tagCopyBtn.dataset.copyTag || '').then(copied => {
          showToast(copied ? 'Copied to clipboard' : 'Copy failed', copied ? 'success' : 'error');
        });
      });
    }
  }

  function renderPresetEventTokenTooltip(token, payload, {readOnly = false} = {}) {
    if (lastLookupTag.toLowerCase() !== token.toLowerCase()) return;
    const rows = Array.isArray(payload?.results) ? payload.results : [];
    const usableRows = rows.filter(item => item && !item.disabled && item._wc_type !== 'preset_status');
    const row = usableRows[0] || rows[0] || null;
    const preset = payload?.preset || {};
    const crumbs = Array.isArray(preset.crumbs) ? preset.crumbs : [];
    const tokenStage = presetEventTokenStage(token);
    const payloadStage = String(preset.stage || row?.stage || '').toLowerCase();
    const summary = presetEventTooltipSummary(token, tokenStage, payloadStage, usableRows, row, crumbs);
    const groupText = ['preset/events', presetEventStageLabel(tokenStage)].filter(Boolean).join(' / ');
    const pathText = ['Events', ...crumbs.map(crumb => crumb?.label).filter(Boolean)].join(' / ');
    const descParts = [];
    if (pathText) descParts.push(pathText);
    if (summary.desc) descParts.push(summary.desc);
    const root = presetEventTooltipRoot(readOnly);
    let html = '<div class="tag-tooltip-main">' +
      `<span class="tag-tooltip-tag">${escHtml(summary.title)}</span>` +
      (summary.countText ? `<span class="tag-tooltip-count">${escHtml(summary.countText)}</span>` : '') +
      (groupText ? ` <span class="tag-tooltip-group">${escHtml(groupText)}</span>` : '') +
      (descParts.length ? `<span class="tag-tooltip-desc">${escHtml(descParts.join(' · '))}</span>` : '') +
      '</div>';
    if (summary.tags.length) {
      html += `<div class="tag-tooltip-extra"><span class="tag-tooltip-extra-label">${escHtml(summary.extraLabel)}</span>` +
        summary.tags.map(tag => renderTooltipExtraTag(tag, {})).join('') +
        '</div>';
    }
    if (readOnly) {
      html += '<div class="tag-tooltip-copy-row">' +
        `<button type="button" class="tag-tooltip-copy-btn" data-copy-tag="${escHtml(lastPromptInfoRawTag || token)}">Copy Token</button>` +
        '</div>';
    }
    root.innerHTML = html;
    root.classList.remove('ac-mode');
    root.classList.add('open');
    if (readOnly) {
      tagTooltip.classList.remove('open', 'ac-mode', 'left-side', 'preset-event-mode', 'preset-event-observed-mode', 'preset-event-staged-mode', 'preset-event-expression-mode');
      positionPromptInfoTooltip();
    } else {
      hidePromptInfoTooltip();
      tagTooltip.classList.remove('ac-mode', 'preset-event-mode', 'preset-event-observed-mode', 'preset-event-staged-mode', 'preset-event-expression-mode');
      syncTooltipSide();
      positionTagTooltip();
    }
    bindPresetEventTooltipActions(root, readOnly);
  }

  function presetClothesStageLabel(stage) {
    const normalized = String(stage || '').toLowerCase();
    if (normalized === 'combo') return 'Combo';
    if (normalized === 'item') return 'Clothes item';
    if (normalized === 'subcategory') return 'Group';
    if (normalized === 'category') return 'Category';
    if (normalized === 'status') return 'Status';
    if (normalized === 'error') return 'Error';
    return normalized ? normalized.charAt(0).toUpperCase() + normalized.slice(1) : 'Clothes';
  }

  function presetClothesCurrentSegment(parsed) {
    if (!parsed || parsed.mode !== 'staged') return null;
    const index = Number.isInteger(parsed.activeIndex) ? parsed.activeIndex : -1;
    return Array.isArray(parsed.segments)
      ? parsed.segments.find(segment => segment.index === index) || null
      : null;
  }

  function presetClothesTokenLabel(token, preset, rows) {
    const parsed = preset?.parsed || {};
    const crumbs = Array.isArray(preset?.crumbs) ? preset.crumbs : [];
    const active = presetClothesCurrentSegment(parsed);
    if (active?.raw) return String(active.raw).replace(/[_-]+/g, ' ');
    const lastCrumb = crumbs[crumbs.length - 1]?.label;
    if (lastCrumb) return lastCrumb;
    const firstRow = rows?.[0];
    if (parsed.mode === 'staged') return parsed.activeQuery ? parsed.activeQuery : 'Add clothes item';
    if (firstRow?.tag && preset?.stage === 'combo') return firstRow.tag;
    const tail = String(token || '').slice('preset:clothes'.length).replace(/^\/+/, '');
    const last = tail ? tail.split(/[\/&]/).filter(Boolean).pop() : '';
    return last ? last.replace(/[_-]+/g, ' ') : 'Clothes Preset';
  }

  function presetClothesResolveTags(parsed) {
    if (!parsed || parsed.mode !== 'staged') return [];
    return Array.isArray(parsed.resolveTags) && parsed.resolveTags.length
      ? parsed.resolveTags
      : (Array.isArray(parsed.stagedTags) ? parsed.stagedTags : []);
  }

  function presetClothesGenerationText(parsed, {short = false} = {}) {
    const tags = presetClothesResolveTags(parsed);
    if (!tags.length) return '';
    if (parsed?.randomizeOnResolve) {
      return short ? 'Add random match' : 'Generation keeps these tags and adds one matching random Clothes combo';
    }
    return short ? 'Use tags only' : 'Generation applies exactly these staged tags';
  }

  function encodeClothesSegment(value) {
    return String(value || '').trim().replace(/&/g, '%26');
  }

  function clothesTokenFromSegments(segments, {randomize = false} = {}) {
    const cleanSegments = [];
    const seen = new Set();
    for (const segment of segments || []) {
      const clean = String(segment || '').trim();
      if (!clean) continue;
      const key = clean.toLowerCase();
      if (seen.has(key)) continue;
      seen.add(key);
      cleanSegments.push(clean);
    }
    if (!cleanSegments.length) return 'preset:clothes';
    const body = cleanSegments.map(encodeClothesSegment).join('&');
    return `preset:clothes/${body}${randomize ? '&' : ''}`;
  }

  function presetClothesRawSegments(parsed) {
    return Array.isArray(parsed?.segments)
      ? parsed.segments.map(segment => String(segment?.raw || '').trim())
      : [];
  }

  function clothesSegmentBounds(token, segmentIndex) {
    const raw = String(token || '');
    const prefix = 'preset:clothes';
    if (!raw.toLowerCase().startsWith(prefix)) return null;
    let tailStart = prefix.length;
    while (raw[tailStart] === '/') tailStart += 1;
    const tail = raw.slice(tailStart);
    const parts = tail.split('&');
    let start = 0;
    for (let index = 0; index < parts.length; index += 1) {
      const end = start + parts[index].length;
      if (index === segmentIndex) {
        return {start: tailStart + start, end: tailStart + end};
      }
      start = end + 1;
    }
    return null;
  }

  function focusClothesSegment(textarea, tokenInfo, segmentIndex) {
    const token = String(tokenInfo?.stripped || '');
    const bounds = clothesSegmentBounds(token, segmentIndex);
    if (!bounds || !textarea) return false;
    const tokenOffset = Math.max(0, String(tokenInfo.raw || '').indexOf(token));
    const tokenStart = tokenInfo.start + tokenOffset;
    const pos = tokenStart + bounds.end;
    textarea.selectionStart = textarea.selectionEnd = Math.max(tokenInfo.start, pos);
    textarea.focus({preventScroll: true});
    return true;
  }

  function presetClothesTooltipSummary(token, preset, rows, fallbackRow) {
    const parsed = preset?.parsed || {};
    const stage = String(preset?.stage || fallbackRow?.stage || '').toLowerCase();
    const stagedTags = presetClothesResolveTags(parsed);
    const rowCount = rows.length;
    const countText = rowCount ? `${rowCount}${rowCount >= 500 ? '+' : ''}` : '';
    if (fallbackRow?.disabled || fallbackRow?._wc_type === 'preset_status') {
      return {
        title: fallbackRow?.tag || 'Clothes preset',
        countText: '',
        desc: fallbackRow?.desc || 'Clothes Preset data is not ready.',
        extraLabel: 'contains',
        tags: [],
      };
    }
    if (stage === 'combo') {
      return {
        title: fallbackRow?.tag || presetClothesTokenLabel(token, preset, rows),
        countText: fallbackRow?.count ? fmtCount(fallbackRow.count || 0) : countText,
        desc: fallbackRow?.prompt || fallbackRow?.desc || '',
        extraLabel: 'contains',
        tags: rowTags(fallbackRow),
      };
    }
    if (parsed.mode === 'staged') {
      const active = presetClothesCurrentSegment(parsed);
      const activeText = String(active?.raw || parsed.activeQuery || '').trim();
      const parts = [];
      parts.push(`${stagedTags.length} staged ${stagedTags.length === 1 ? 'item' : 'items'}`);
      const generationText = presetClothesGenerationText(parsed);
      if (generationText) parts.push(generationText);
      if (activeText) parts.push(`editing "${activeText}"`);
      if (rowCount) parts.push(`${countText} ${stage === 'item' ? 'candidate items' : 'next options'}`);
      else parts.push('no matching candidates');
      const tags = stagedTags.length ? stagedTags : uniqueLimitedTags(rows, 14);
      return {
        title: activeText || 'Add clothes item',
        countText,
        desc: parts.join(' · '),
        extraLabel: stagedTags.length ? 'staged context' : 'examples',
        tags,
      };
    }
    if (stage === 'category' || stage === 'subcategory') {
      const examples = rows
        .map(row => String(row?.tag || '').trim())
        .filter(Boolean)
        .slice(0, 12);
      return {
        title: presetClothesTokenLabel(token, preset, rows),
        countText,
        desc: rowCount ? `${countText} ${stage === 'category' ? 'slots' : 'groups'}` : 'No child items loaded',
        extraLabel: stage === 'category' ? 'slots' : 'groups',
        tags: examples,
      };
    }
    return {
      title: presetClothesTokenLabel(token, preset, rows),
      countText,
      desc: rowCount ? `${countText} ${stage === 'item' ? 'candidate items' : 'items'}` : 'No matching items loaded',
      extraLabel: 'examples',
      tags: uniqueLimitedTags(rows, 14),
    };
  }

  function renderPresetClothesTokenTooltip(token, payload, {readOnly = false} = {}) {
    if (lastLookupTag.toLowerCase() !== token.toLowerCase()) return;
    const rows = Array.isArray(payload?.results) ? payload.results : [];
    const usableRows = rows.filter(item => item && !item.disabled && item._wc_type !== 'preset_status');
    const row = usableRows[0] || rows[0] || null;
    const preset = payload?.preset || {};
    const crumbs = Array.isArray(preset.crumbs) ? preset.crumbs : [];
    const stage = String(preset.stage || row?.stage || '').toLowerCase();
    const summary = presetClothesTooltipSummary(token, preset, usableRows, row);
    const groupText = ['preset/clothes', presetClothesStageLabel(stage)].filter(Boolean).join(' / ');
    const pathText = ['Clothes', ...crumbs.map(crumb => crumb?.label).filter(Boolean)].join(' / ');
    const descParts = [];
    if (pathText) descParts.push(pathText);
    if (summary.desc) descParts.push(summary.desc);
    const root = presetEventTooltipRoot(readOnly);
    let html = '<div class="tag-tooltip-main">' +
      `<span class="tag-tooltip-tag">${escHtml(summary.title)}</span>` +
      (summary.countText ? `<span class="tag-tooltip-count">${escHtml(summary.countText)}</span>` : '') +
      (groupText ? ` <span class="tag-tooltip-group">${escHtml(groupText)}</span>` : '') +
      (descParts.length ? `<span class="tag-tooltip-desc">${escHtml(descParts.join(' · '))}</span>` : '') +
      '</div>';
    if (summary.tags.length) {
      html += `<div class="tag-tooltip-extra"><span class="tag-tooltip-extra-label">${escHtml(summary.extraLabel)}</span>` +
        summary.tags.map(tag => renderTooltipExtraTag(tag, {})).join('') +
        '</div>';
    }
    if (readOnly) {
      html += '<div class="tag-tooltip-copy-row">' +
        `<button type="button" class="tag-tooltip-copy-btn" data-copy-tag="${escHtml(lastPromptInfoRawTag || token)}">Copy Token</button>` +
        '</div>';
    }
    root.innerHTML = html;
    root.classList.remove('ac-mode');
    root.classList.add('open');
    if (readOnly) {
      tagTooltip.classList.remove('open', 'ac-mode', 'left-side', 'preset-event-mode', 'preset-event-observed-mode', 'preset-event-staged-mode', 'preset-event-expression-mode');
      positionPromptInfoTooltip();
    } else {
      hidePromptInfoTooltip();
      tagTooltip.classList.remove('ac-mode', 'preset-event-mode', 'preset-event-observed-mode', 'preset-event-staged-mode', 'preset-event-expression-mode');
      syncTooltipSide();
      positionTagTooltip();
    }
    bindPresetEventTooltipActions(root, readOnly);
  }

  function rowTags(row) {
    if (Array.isArray(row?.tags) && row.tags.length) {
      return row.tags.map(tag => String(tag || '').trim()).filter(Boolean);
    }
    return String(row?.prompt || '').split(',').map(part => part.trim()).filter(Boolean);
  }

  function uniqueLimitedTags(rows, limit = 12) {
    const seen = new Set();
    const tags = [];
    for (const row of rows || []) {
      for (const tag of rowTags(row)) {
        const key = tag.toLowerCase();
        if (!key || seen.has(key)) continue;
        seen.add(key);
        tags.push(tag);
        if (tags.length >= limit) return tags;
      }
    }
    return tags;
  }

  function presetEventTooltipSummary(token, tokenStage, payloadStage, rows, fallbackRow, crumbs) {
    const title = presetEventTokenLabel(token, crumbs);
    const rowCount = rows.length;
    const countText = rowCount ? `${rowCount}${rowCount >= 500 ? '+' : ''}` : '';
    if (fallbackRow?.disabled || fallbackRow?._wc_type === 'preset_status') {
      return {
        title: fallbackRow?.tag || 'Event preset',
        countText: '',
        desc: fallbackRow?.desc || 'Event Preset data is not ready.',
        extraLabel: 'contains',
        tags: [],
      };
    }
    if (tokenStage === 'combo') {
      const tags = rowTags(fallbackRow);
      return {
        title: fallbackRow?.tag || title,
        countText: fallbackRow?.count ? fmtCount(fallbackRow.count || 0) : '',
        desc: fallbackRow?.prompt || fallbackRow?.desc || '',
        extraLabel: 'contains',
        tags,
      };
    }
    if (tokenStage === 'item') {
      return {
        title,
        countText,
        desc: rowCount ? `${rowCount}${rowCount >= 500 ? '+' : ''} in observed combos` : 'No observed combos loaded',
        extraLabel: 'example tags',
        tags: uniqueLimitedTags(rows, 14),
      };
    }
    if (tokenStage === 'subcategory') {
      return {
        title,
        countText,
        desc: rowCount ? `${rowCount}${rowCount >= 500 ? '+' : ''} ${presetEventNextStageLabel(payloadStage)}` : 'No main items loaded',
        extraLabel: 'example tags',
        tags: uniqueLimitedTags(rows, 14),
      };
    }
    if (tokenStage === 'category' || tokenStage === 'axis') {
      const examples = rows
        .map(row => String(row?.tag || '').trim())
        .filter(Boolean)
        .slice(0, 12);
      return {
        title,
        countText,
        desc: rowCount ? `${rowCount}${rowCount >= 500 ? '+' : ''} ${presetEventNextStageLabel(payloadStage)}` : 'No child items loaded',
        extraLabel: tokenStage === 'axis' ? 'categories' : 'subcategories',
        tags: examples,
      };
    }
    return {
      title: fallbackRow?.tag || title,
      countText,
      desc: fallbackRow?.prompt || fallbackRow?.desc || '',
      extraLabel: 'contains',
      tags: uniqueLimitedTags(rows, 12),
    };
  }

  async function lookupPresetEventTokenInfo(token, {readOnly = false, anchor = null, rawTag = ''} = {}) {
    const lookupTag = String(token || '').trim();
    if (!lookupTag) return;
    const axis = presetQueryAxis(lookupTag) || 'events';
    const renderTooltip = axis === 'clothes' ? renderPresetClothesTokenTooltip : renderPresetEventTokenTooltip;
    const panel = getEventPresetPanel?.();
    showPresetEventTooltipLoading(lookupTag, {readOnly, anchor, rawTag});
    if (!panel || typeof panel.getPresetAutocompletePayload !== 'function') {
      renderTooltip(lookupTag, {
        results: [presetStatusRow(lookupTag, `${presetAxisLabel(axis)} Preset page is not loaded yet.`, 'unavailable', axis)],
        preset: {axis, stage: 'status'},
      }, {readOnly});
      return;
    }
    try {
      const target = readOnly ? null : (acTarget || promptEdit);
      const info = target ? getActiveTokenInfo(target) : null;
      const caretOffset = info ? Math.max(0, (target?.selectionStart || 0) - info.start) : null;
      const payload = await panel.getPresetAutocompletePayload(lookupTag, {
        context: {...presetEventContext},
        limit: 500,
        caretOffset,
      });
      renderTooltip(lookupTag, payload || {}, {readOnly});
    } catch (error) {
      renderTooltip(lookupTag, {
        results: [presetStatusRow(lookupTag, error?.message || `${presetAxisLabel(axis)} Preset lookup failed.`, 'error', axis)],
        preset: {axis, stage: 'error'},
      }, {readOnly});
    }
  }

  function ensureTagChipInfoTooltip() {
    if (!tagChipInfoTooltip) {
      tagChipInfoTooltip = document.createElement('div');
      tagChipInfoTooltip.className = 'tag-chip-info-tooltip';
      document.body.appendChild(tagChipInfoTooltip);
    }
    return tagChipInfoTooltip;
  }

  function hideTagChipInfoTooltip() {
    chipRowsSpan = null;
    if (tagChipInfoTooltip) tagChipInfoTooltip.classList.remove('open');
  }

  function isPresetEventInfoAnchor(anchor) {
    return !!anchor.closest?.('.tag-tooltip.preset-event-mode');
  }

  // 일반 설명 카드에서 누를 수 있는 것(추천 칩 · 유형 단추)들이 차지한 세로 범위.
  // 올린 칩 하나에 한 번만 잰다 - 이 자리 계산은 포인터를 따라가지 않아 mousemove 마다 다시 잴 것이 없다.
  function chipRowsSpanFor(anchor) {
    if (chipRowsSpan?.anchor === anchor) return chipRowsSpan;
    const card = anchor.closest?.('.tag-tooltip, .result-info-tag-popup');
    if (!card) return null;
    let top = Infinity;
    let bottom = -Infinity;
    card.querySelectorAll('.tag-tooltip-extra-tag, [data-reco-tab]').forEach(el => {
      const r = el.getBoundingClientRect();
      if (r.width <= 0 || r.height <= 0) return;
      if (r.top < top) top = r.top;
      if (r.bottom > bottom) bottom = r.bottom;
    });
    chipRowsSpan = Number.isFinite(top) ? {anchor, top, bottom} : null;
    return chipRowsSpan;
  }

  function positionTagChipInfoTooltip(anchor, event = null) {
    if (!tagChipInfoTooltip || !tagChipInfoTooltip.classList.contains('open')) return;
    const rect = anchor.getBoundingClientRect();
    const presetEventInfo = isPresetEventInfoAnchor(anchor);
    const acRoot = presetEventInfo ? null : anchor.closest?.('.tag-tooltip.ac-mode');
    const acRect = acRoot?.getBoundingClientRect?.();
    const viewport = window.visualViewport || {
      width: window.innerWidth,
      height: window.innerHeight,
      offsetLeft: 0,
      offsetTop: 0,
    };
    const margin = 8;
    const gap = 7;
    const maxWidth = Math.max(180, Math.min(280, viewport.width - margin * 2));
    tagChipInfoTooltip.style.maxWidth = `${Math.round(maxWidth)}px`;
    const tipRect = tagChipInfoTooltip.getBoundingClientRect();
    const minLeft = viewport.offsetLeft + margin;
    const maxLeft = viewport.offsetLeft + viewport.width - tipRect.width - margin;
    const sideAnchor = acRect || rect;
    const rightSideLeft = sideAnchor.right + gap;
    const leftSideLeft = sideAnchor.left - tipRect.width - gap;
    let left = Math.max(minLeft, Math.min(rect.left, maxLeft));
    const pointerX = Number(event?.clientX);
    const pointerY = Number(event?.clientY);
    if (presetEventInfo && Number.isFinite(pointerX)) {
      const pointerRight = pointerX + gap;
      const pointerLeft = pointerX - tipRect.width - gap;
      left = pointerRight <= maxLeft ? pointerRight : Math.max(minLeft, pointerLeft);
    } else if (acRect && rightSideLeft <= maxLeft) {
      left = rightSideLeft;
    } else if (acRect && leftSideLeft >= minLeft) {
      left = leftSideLeft;
    }
    const bottomLimit = viewport.offsetTop + viewport.height - margin;
    let top = presetEventInfo && Number.isFinite(pointerY)
      ? pointerY + gap
      : (acRect ? rect.top : rect.bottom + gap);
    if (presetEventInfo || acRect) {
      top = Math.min(top, bottomLimit - tipRect.height);
    } else {
      // **추천 줄이 끝난 아래에 놓는다**(사용자 승인 2026-12-13). 칩 바로 아래(7px)에 두면 다음 줄의 칩을 덮어,
      // 첫 추천을 읽는 동안 그 아래 선택지를 못 골랐다. 아래에 자리가 없으면 추천 줄들 **위**로 올린다 -
      // 거기는 설명 글이라 덮여도 누를 것이 없다. 카드 밖의 칩(외부 소비자)은 예전대로 칩 바로 아래.
      const span = chipRowsSpanFor(anchor);
      if (span) top = span.bottom + gap;
      if (top + tipRect.height > bottomLimit) {
        top = (span ? span.top : rect.top) - tipRect.height - gap;
      }
    }
    top = Math.max(viewport.offsetTop + margin, top);
    tagChipInfoTooltip.style.left = `${Math.round(left)}px`;
    tagChipInfoTooltip.style.top = `${Math.round(top)}px`;
  }

  function showTagChipInfoTooltip(anchor, event = null) {
    const desc = anchor.dataset.tooltipDesc || '';
    const meta = [anchor.dataset.tooltipCount, anchor.dataset.tooltipGroup].filter(Boolean).join(' · ');
    // desc 없이 count/group 메타만 있어도 표시 — 설명 미등재 태그의 빈도 확인용
    // (기존 소비자는 desc 있을 때만 data-tooltip-* 를 달므로 동작 불변).
    if (!desc && !meta) {
      hideTagChipInfoTooltip();
      return;
    }
    const title = anchor.dataset.tooltipTitle || anchor.dataset.insert || '';
    const chipTooltip = ensureTagChipInfoTooltip();
    chipTooltip.classList.toggle('feature-modal-target', !!acTarget?.closest?.('.char-bench'));
    // 층은 **올린 칩이 어디 사는가**로 정한다. 말풍선은 처음 올릴 때 만들어져서, 카드를 그릴 때 돈
    // syncTooltipLayer 는 그것을 못 봤다 - 창(리모컨·Search 창) 안 카드의 칩 설명이 기본 층(2230)에 떠
    // 창 **뒤에** 깔렸다(사용자 제보 2026-09-25). 떠 있는 카드의 칩이면 초점 칸이 창 안인지 본다.
    const inPanel = '.rctl-side, .dragpanel, .pe-popup';
    chipTooltip.classList.toggle('drag-panel-target', !!anchor.closest?.(inPanel)
      || !!(acTarget || document.activeElement)?.closest?.(inPanel));
    chipTooltip.innerHTML =
      `<div class="tag-chip-info-title">${escHtml(title)}</div>` +
      (meta ? `<div class="tag-chip-info-meta">${escHtml(meta)}</div>` : '') +
      (desc ? `<div class="tag-chip-info-desc">${escHtml(desc)}</div>` : '');
    chipTooltip.classList.add('open');
    chipTooltip.classList.toggle('preset-event-info-tooltip', isPresetEventInfoAnchor(anchor));
    positionTagChipInfoTooltip(anchor, event);
  }

  // selector 는 외부 소비자(예: Setting & Preview 사전 chip)가 자기 chip 셀렉터로
  // 같은 호버 설명 툴팁을 재사용할 수 있게 일반화. 기본값=기존 내부 사용처 유지.
  function bindTagChipInfoHover(root, selector = '.tag-tooltip-extra-tag[data-tooltip-desc]') {
    root.querySelectorAll(selector).forEach(el => {
      el.addEventListener('mouseenter', e => showTagChipInfoTooltip(el, e));
      el.addEventListener('mousemove', e => positionTagChipInfoTooltip(el, e));
      el.addEventListener('mouseleave', hideTagChipInfoTooltip);
    });
  }

  function getActiveTokenInfo(textarea, source = null) {
    const text = source?.text != null ? String(source.text) : textarea.value;
    const pos = source?.pos != null
      ? Number(source.pos)
      : (textarea.selectionStart != null ? textarea.selectionStart : -1);
    if (pos < 0 || text.length === 0) return null;
    // 경계는 쉼표 **와 줄바꿈**이다(하이라이터의 `[,\n]` 과 같은 규칙). 쉼표만 보면
    // 줄 끝에서 친 `klee (g` 가 다음 줄의 주석(`#포즈/동작:`)까지 삼켜, 한글 질의로
    // 포즈 태그와 번역 힌트가 나오고 후보를 고르면 주석 줄이 지워졌다(제보 2026-09-26).
    let start = Math.max(text.lastIndexOf(',', pos - 1), text.lastIndexOf('\n', pos - 1)) + 1;
    let end = text.length;
    for (const mark of [',', '\n']) {
      const at = text.indexOf(mark, pos);
      if (at !== -1 && at < end) end = at;
    }
    while (start < end && /\s/.test(text[start])) start++;
    let rawEnd = end;
    while (rawEnd > start && /\s/.test(text[rawEnd - 1])) rawEnd--;
    // Connect 구간 표식(`&connect:` … `&end`)은 태그가 아니라 **경계선**이다. 캐릭터
    // 슬롯에서 `&connect:lacrimosa (nte)&end` 처럼 한 태그를 감싸면 토큰 전체가 그 모양이
    // 되어 조회가 통째로 빗나갔다 - 자동완성도 와일드카드도 안 걸렸다(제보 2026-08-24).
    // ⚠️ `stripped` 만 손보면 모자란다. 후보를 고를 때 `swapToken` 이 start..end 를
    //    갈아끼우므로 **경계까지 안쪽으로 당겨야** 표식이 살아남는다.
    // 표식 문법은 백엔드가 SSOT 다 - `core/character_settings.py` 의
    // `_CONNECT_OPEN_RE` / `_CONNECT_CLOSE_RE` 와 같은 모양으로 맞춘다.
    const openMark = /^&connect\s*:?\s*/i.exec(text.substring(start, rawEnd));
    if (openMark) start += openMark[0].length;
    const closeMark = /\s*&end\s*$/i.exec(text.substring(start, rawEnd));
    if (closeMark) rawEnd -= closeMark[0].length;
    const raw = text.substring(start, rawEnd);
    if (!raw || raw.startsWith('#')) return null;
    // 태그 자리 - 가중치 묶음 안의 조각이어도(`(a, here:1.15)` · `{a, smil}` · `2::a, b ::`) 앞뒤 장식을 벗긴다
    const span = tokenCoreSpan(raw);
    const stripped = normalizeWebuiEscapedTagForLookup(raw.slice(span.start, span.end)).trim();
    if (!stripped) return null;
    // 캐럿이 태그 밖의 장식 위다 - 가중치 숫자(`here:1.1|5`) · NAI 앞머리(`0.|7::`) · `::` 뒤. 후보 창은 이때 뜨지
    // 않는다(옛 데스크톱 자동완성의 is_weight_value 와 같은 규칙). 태그 뒤의 공백 · 닫는 괄호만 지났으면 아직 그 태그다.
    const caretOutsideTag = (pos >= start && pos < start + span.start)
      || /[^\s)\]}]/.test(text.slice(start + span.end, pos));
    return { raw, stripped, start, end: rawEnd, coreStart: span.start, coreEnd: span.end, caretOutsideTag };
  }

  function getImeState(textarea) {
    return textarea ? imeStates.get(textarea) : null;
  }

  function isImeComposing(textarea) {
    const state = getImeState(textarea);
    return !!(state && state.composing);
  }

  function compositionTextOverride(textarea) {
    const state = getImeState(textarea);
    if (!state?.active || !state.data) return null;
    const baseValue = String(state.baseValue ?? textarea.value ?? '');
    const start = Math.max(0, Math.min(Number(state.start || 0), baseValue.length));
    const end = Math.max(start, Math.min(Number(state.end ?? start), baseValue.length));
    const data = String(state.data || '');
    return {
      text: baseValue.substring(0, start) + data + baseValue.substring(end),
      pos: start + data.length,
    };
  }

  function stripAutocompleteTokenDecorators(raw) {
    const text = String(raw || '');
    const span = tokenCoreSpan(text);
    return normalizeWebuiEscapedTagForLookup(text.slice(span.start, span.end)).trim();
  }

  function getTagAtCursor(textarea) {
    const info = getActiveTokenInfo(textarea);
    return info ? info.stripped : '';
  }

  // 메인 입력칸 조회 = 추천 줄 + 추천 프롬프트. 추천 프롬프트의 맥락으로 그 칸의 **명확한 태그**를 싣는다
  // (promptTagList - 자연어 문장 · 와일드카드는 뺀다). 다른 칸(Prefix/Postfix 등)은 추천도 맥락도 없다.
  function tagLookupRequest(tag, target) {
    return target === promptEdit
      ? {type: 'tag_lookup', tag, recommend: true, prompt_tags: promptTagList(target.value)}
      : {type: 'tag_lookup', tag, recommend: false};
  }

  function checkTagHint() {
    if (acMode) return;
    const target = acTarget || promptEdit;
    if (!autocompleteOn(target) || suppressedTagInfo()) return closeTagInfoTooltips();
    const tag = getTagAtCursor(target);
    if (tag === lastLookupTag && target === lastLookupTarget) return;
    closeTagInfoTooltips();
    hideTagChipInfoTooltip();
    if (!tag) return;
    lastLookupTag = tag;
    lastLookupTarget = target;
    tagLookupTimer = window.setTimeout(() => {
      if (!autocompleteOn(target)) return;                 // 기다리는 사이에 꺼졌다
      if (isLocalPresetQuery(tag)) {
        void lookupPresetEventTokenInfo(tag, {readOnly: false});
        return;
      }
      // 유형별 추천 줄은 메인 입력칸에서만 그린다 - 그 조회에만 recommend 를 싣는다.
      sendWs(tagLookupRequest(tag, target));
    }, 200);
  }

  function openPresetAutocompleteAtCursor(textarea) {
    if (!autocompleteOn(textarea || acTarget || promptEdit)) return false;
    const target = textarea || acTarget || promptEdit;
    const info = getActiveTokenInfo(target);
    if (!info || !isLocalPresetQuery(info.stripped)) return false;
    acTarget = target;
    hidePromptInfoTooltip();
    hideTagChipInfoTooltip();
    presetEventSearch = '';
    requestPresetAutocomplete(info.stripped);
    return true;
  }

  function onTagLookupResult(m) {
    if (acMode || !lastLookupTag || (m.req_id !== undefined && m.req_id !== lookupSeq)) return;
    if (!tagLookupReadOnly && suppressedTagInfo()) { closeTagInfoTooltips(); return; }
    if (m.pending) { scheduleTagLookupRetry(m.tag); return; }
    window.clearTimeout(tagLookupRetryTimer);
    tagLookupRetryTries = 0;
    hideTagChipInfoTooltip();
    if (!m.tag) {
      if (tagLookupReadOnly) hidePromptInfoTooltip();
      else tagTooltip.classList.remove('open', 'ac-mode', 'preset-event-mode', 'preset-event-observed-mode', 'preset-event-staged-mode', 'preset-event-expression-mode');
      return;
    }
    const renderedTag = m.tag.toLowerCase();
    if (renderedTag !== lastLookupTag.toLowerCase()) return;
    const groupText = [m.group, m.subgroup].filter(Boolean).join(' / ');
    const extraTagInfo = m.extra_tag_info || {};
    let html = '<div class="tag-tooltip-main">' +
      `<span class="tag-tooltip-tag"${catStyle(m.cat)}>${escHtml(m.tag)}</span>` +
      `<span class="tag-tooltip-count">${fmtCount(m.count || 0)}</span>` +
      (groupText ? ` <span class="tag-tooltip-group">${escHtml(groupText)}</span>` : '') +
      (m.desc ? `<span class="tag-tooltip-desc">${escHtml(m.desc)}</span>` : '') +
      // 휴대폰 띠에서만 보인다(CSS) - 접힌 카드를 다 편다.
      '<button type="button" class="tt-dock-more" data-dock-more aria-label="태그 정보 더 보기">ⓘ</button>' +
      '</div>';
    if (m.implications && m.implications.length) {
      html += '<div class="tag-tooltip-extra"><span class="tag-tooltip-extra-label">implies</span>' +
        m.implications.map(t => renderTooltipExtraTag(t, extraTagInfo)).join('') + '</div>';
    }
    // 메인 입력칸이면 관계 팩의 유형별 추천 줄(Siblings·Variations·State…)이 옛 related 줄을 대신한다.
    // 팩에 없는 태그거나 권할 칩이 모두 이미 프롬프트에 있으면 옛 줄로 돌아간다.
    const recoTarget = acTarget || promptEdit;
    const recoHtml = (!tagLookupReadOnly && recoTarget === promptEdit && Array.isArray(m.recommend?.groups))
      ? recommendRowsHtml(m.recommend.groups, {
        present: promptTagSet(recoTarget.value),
        current: m.tag,
        renderChip: (t, cls, attrs) => renderTooltipExtraTag(t, extraTagInfo, cls, attrs),
        fill: m.recommend?.fill,
      })
      : '';
    if (recoHtml) {
      html += recoHtml;
    } else if (m.related && m.related.length) {
      html += '<div class="tag-tooltip-extra"><span class="tag-tooltip-extra-label">related</span>' +
        m.related.map(t => renderTooltipExtraTag(t, extraTagInfo)).join('') + '</div>';
    }
    // 등급별 등장 횟수 - 관계 칸들 다음(사용자 지정: RELATED 아래), 캐릭터 상세보다 앞.
    html += ratingCountsHtml(m.rating_counts, fmtCount);
    if (tagLookupReadOnly) {
      const copyText = lastPromptInfoRawTag || m.tag;
      html += '<div class="tag-tooltip-copy-row">' +
        `<button type="button" class="tag-tooltip-copy-btn" data-copy-tag="${escHtml(copyText)}">Copy Tag</button>` +
        '</div>';
    }
    const cd = m.character_details;
    if (cd) {
      const fmtPct = p => p >= 10 ? Math.round(p) + '%' : p.toFixed(1) + '%';
      const DISPLAY_MAX = 6;
      const mkTag = (t, cls) => `<span class="tag-tooltip-extra-tag char-tag ${cls}" data-insert="${escHtml(t.tag)}">${escHtml(t.tag)} <small>${fmtPct(t.pct)}</small></span>`;
      // 축별 1위 + 과반만 남긴다. 표시와 Copy All 이 **같은 목록**을 써야 한다 -
      // 갈라 두면 화면에 없는 태그가 복사되는 지금 상태로 되돌아간다.
      const pcTags = pruneCharacterProfileTags(cd.personal_color);
      const chTags = pruneCharacterProfileTags(cd.characteristics);
      let charTags = '';
      if (cd.copyright) charTags += `<span class="char-copyright">${escHtml(cd.copyright)}</span>`;
      charTags += pcTags.slice(0, DISPLAY_MAX).map(t => mkTag(t, 'ct-pc')).join('');
      if (pcTags.length > DISPLAY_MAX) charTags += `<span class="char-more">+${pcTags.length - DISPLAY_MAX}</span>`;
      charTags += chTags.slice(0, DISPLAY_MAX).map(t => mkTag(t, 'ct-ch')).join('');
      if (chTags.length > DISPLAY_MAX) charTags += `<span class="char-more">+${chTags.length - DISPLAY_MAX}</span>`;
      if (cd.breast_size_top) charTags += `<span class="tag-tooltip-extra-tag char-tag ct-body" data-insert="${escHtml(cd.breast_size_top)}">${escHtml(cd.breast_size_top)}</span>`;
      if (charTags) html += `<div class="tag-tooltip-extra char-details-row">${charTags}</div>`;
      const allTags = [];
      pcTags.forEach(t => allTags.push(t.tag));
      if (cd.breast_size_top) allTags.push(cd.breast_size_top);
      chTags.forEach(t => allTags.push(t.tag));
      // 대표 특징을 문장으로(서버가 만든다). 로컬은 괄호가 가중치라 태그를 넣을 때와 같이 이스케이프한다.
      const sentence = getMode() === 'NAI' ? String(cd.sentence || '')
        : String(cd.sentence || '').replace(/\(/g, '\\(').replace(/\)/g, '\\)');
      html += `<div class="char-copy-row"><button class="char-copy-btn" data-tags="${escHtml(allTags.join(', '))}">\u{1F4CB} Copy All</button>` +
        (sentence ? `<button class="char-copy-btn" data-tags="${escHtml(sentence)}" title="${escHtml(sentence)}">\u{1F4CB} Copy All (자연어 기반)</button>` : '') +
        `<small class="char-sample-count">${cd.total_rows || 0} samples</small></div>`;
    }
    const tooltipRoot = tagLookupReadOnly ? ensurePromptInfoTooltip() : tagTooltip;
    tooltipRoot.innerHTML = html;
    tooltipRoot.classList.remove('ac-mode');
    tooltipRoot.classList.add('open');
    markDockStrip(tooltipRoot);
    tooltipRoot.querySelector('[data-dock-more]')?.addEventListener('mousedown', event => {
      event.preventDefault();
      event.stopPropagation();
      dockExpanded = !dockExpanded;
      if (tooltipRoot === tagTooltip) positionTagTooltip();
    });
    if (tagLookupReadOnly) {
      tagTooltip.classList.remove('open', 'ac-mode', 'left-side', 'preset-event-mode', 'preset-event-observed-mode', 'preset-event-staged-mode', 'preset-event-expression-mode');
      positionPromptInfoTooltip();
    } else {
      hidePromptInfoTooltip();
      syncTooltipSide();
      positionTagTooltip();
    }
    bindTagChipInfoHover(tooltipRoot);
    tooltipRoot.querySelectorAll('.tag-tooltip-extra-tag[data-insert]').forEach(el => {
      el.addEventListener('mousedown', e => {
        e.preventDefault();
        hideTagChipInfoTooltip();
        const tag = el.dataset.insert;
        if (tagLookupReadOnly) {
          lookupPromptInfoTag(tag);
          return;
        }
        const target = acTarget || promptEdit;
        const info = getActiveTokenInfo(target);
        if (target !== recoTarget || info?.stripped.toLowerCase() !== renderedTag) {
          return checkTagHint();
        }
        const _st = target.scrollTop, _sl = target.scrollLeft; // value 재대입 scrollTop 리셋 → 복원
        // 추천 칩의 data-op="replace"(Siblings·Variations·no X) 는 지금 태그를 갈아 끼운다. 나머지는 뒤에 더한다.
        const next = applyRecommendation(target.value, info, tag, el.dataset.op === 'replace' ? 'replace' : 'add');
        target.value = next.text;
        const newPos = next.caret;
        target.selectionStart = target.selectionEnd = newPos;
        target.focus({ preventScroll: true }); // 복원 전 focus(미포커스 시 재스크롤 방지, Codex)
        target.scrollTop = _st; target.scrollLeft = _sl; // 긴 프롬프트 스크롤 점프 방지
        if (target === promptEdit) onPromptEdit();
        else fireModuleOninput(target);
        lastLookupTag = '';
        checkTagHint();
      });
    });
    // 유형 단추 = 그 유형의 칸을 펴고, 다시 누르면 접는다. 한 번에 한 유형만(다른 단추를 누르면 그리로 바뀐다).
    // 칸은 단추 줄 아래라 펴도 단추가 제자리다. 포커스는 입력칸에 남긴다(mousedown 기본 동작을 막는다).
    tooltipRoot.querySelectorAll('[data-reco-tab]').forEach(el => {
      el.addEventListener('mousedown', e => {
        e.preventDefault();
        e.stopPropagation();
        const box = el.closest('.tag-reco');
        if (!box) return;
        const open = !el.classList.contains('is-active');
        const key = el.dataset.recoTab;
        box.querySelectorAll('[data-reco-tab]').forEach(tab => tab.classList.toggle('is-active', open && tab === el));
        box.querySelectorAll('[data-reco-panel]').forEach(panel => {
          panel.classList.toggle('is-open', open && panel.dataset.recoPanel === key);
        });
        if (!tagLookupReadOnly) positionTagTooltip();
      });
    });
    const tagCopyBtn = tooltipRoot.querySelector('.tag-tooltip-copy-btn');
    if (tagCopyBtn) {
      tagCopyBtn.addEventListener('click', e => {
        e.preventDefault();
        e.stopPropagation();
        copyTextToClipboard(tagCopyBtn.dataset.copyTag || '').then(copied => {
          showToast(copied ? 'Copied to clipboard' : 'Copy failed', copied ? 'success' : 'error');
        });
      });
    }
    tooltipRoot.querySelectorAll('.char-copy-btn').forEach(copyBtn => {
      copyBtn.addEventListener('click', e => {
        e.preventDefault();
        e.stopPropagation();
        copyTextToClipboard(copyBtn.dataset.tags).then(copied => {
          showToast(copied ? 'Copied to clipboard' : 'Copy failed', copied ? 'success' : 'error');
        });
      });
    });
  }

  function normalizeAutocompleteQuery(stripped, allowTriggers) {
    const query = String(stripped || '').trim();
    if (!query) return '';
    const lower = query.toLowerCase();
    if (allowTriggers && (
      lower.startsWith('__') ||
      lower.startsWith('$') ||
      lower.startsWith('vibe:') ||
      lower.startsWith('ref:') ||
      lower.startsWith('preset:')
    )) return query;
    // ⚠️ 막는 것은 **콜론까지 친 빈 namespace** 뿐이다(`artist:` 하나만 덜렁).
    //    예전에는 `prefix.startsWith(lower)` 로 접두어의 **앞부분**까지 막아서,
    //    `art`·`arti`·`artist` 는 물론 `charm`·`charcoal` 같은 평범한 낱말도
    //    검색이 아예 안 나갔다(`artist collaboration` 은 여덟 글자째에야 떴다).
    //    치는 중에 낱말 후보가 잠깐 보이는 것이 죽은 칸보다 낫다.
    for (const namespace of ['artist', 'character', 'copyright']) {
      const prefix = namespace + ':';
      if (lower === prefix) return '';
      if (lower.startsWith(prefix)) {
        const suffix = query.slice(prefix.length).trim();
        return suffix ? query : '';
      }
    }
    if (lower === '@') return '';
    if (lower.startsWith('@')) return query.slice(1).trim() ? query : '';
    return query;
  }

  function isAutocompleteControlQuery(query, allowTriggers) {
    if (!allowTriggers) return false;
    const lower = String(query || '').toLowerCase();
    return lower.startsWith('__') ||
      lower.startsWith('$') ||
      lower.startsWith('vibe:') ||
      lower.startsWith('ref:') ||
      lower.startsWith('preset:');
  }

  function clearAutocompleteTranslationTimer() {
    if (acTranslationTimer) {
      window.clearTimeout(acTranslationTimer);
      acTranslationTimer = null;
    }
  }

  function clearPendingAutocompleteTranslation(query = '', requestId = '') {
    if (!query && !requestId) {
      lastTranslationRequestQuery = '';
      lastTranslationRequestId = '';
      return;
    }
    if (query && lastTranslationRequestQuery !== query) return;
    if (requestId && lastTranslationRequestId !== requestId) return;
    lastTranslationRequestQuery = '';
    lastTranslationRequestId = '';
  }

  function hasPendingAutocompleteTranslation(query) {
    return !!query
      && hangulRe.test(query)
      && (lastTranslationRequestQuery === query || !!acTranslationTimer);
  }

  function hideAutocompleteWhileTranslationPending() {
    acMode = false;
    acResults = [];
    acSel = -1;
    visibleTranslatedAutocompleteQuery = '';
    presetAutocompleteMeta = null;
    presetPersonMenuOpen = false;
    presetEventSourceResults = [];
    presetEventSecondarySourceResults = [];
    presetEventSecondaryResults = [];
    presetEventSearch = '';
    presetInlineSearchRequestId += 1;
    hideTagChipInfoTooltip();
    tagTooltip.classList.remove('open', 'ac-mode', 'chunk-ac-mode', 'preset-event-mode', 'preset-event-observed-mode', 'preset-event-staged-mode', 'preset-event-expression-mode');
    clearAutocompletePositionStyles();
  }

  const AC_PENDING_RETRY_MS = 700;
  // 42초까지. 색인은 느린 PC 에서도 그 안에 끝난다(09-27 실측: 개발 PC 8초 · 클린 PC 약 15초).
  const AC_PENDING_RETRY_MAX = 60;

  function stopAutocompletePendingRetry() {
    window.clearTimeout(acPendingTimer);
    acPendingTimer = null;
    acPendingTries = 0;
  }

  // '자동완성 준비 중…' 한 줄을 보이고 같은 질의를 잠시 뒤 다시 묻는다. 목록이 아니라 안내라 acMode 는 끈다 -
  // 빈 목록을 ↑↓ · Enter 가 고르지 않게(결과가 오면 applyAutocompleteResult 가 다시 켠다).
  function showAutocompletePending(query) {
    acMode = false;
    acResults = [];
    acSel = -1;
    hideTagChipInfoTooltip();
    tagTooltip.innerHTML = '<div class="tag-ac-list"><div class="tag-ac-item tag-ac-pending">'
      + '<span class="tag-ac-tag">자동완성 준비 중…</span></div></div>';
    tagTooltip.classList.add('open', 'ac-mode');
    tagTooltip.classList.remove('chunk-ac-mode', 'preset-event-mode', 'preset-event-observed-mode', 'preset-event-staged-mode', 'preset-event-expression-mode');
    syncTooltipSide();
    positionTagTooltip();
    window.clearTimeout(acPendingTimer);
    if (acPendingTries >= AC_PENDING_RETRY_MAX) return;
    acPendingTries += 1;
    acPendingTimer = window.setTimeout(() => {
      acPendingTimer = null;
      if (lastAcQuery !== query) return;        // 그 사이 다른 것을 쳤거나 닫았다 - 새 질의가 알아서 묻는다
      sendWs({type: 'autocomplete', query});
    }, AC_PENDING_RETRY_MS);
  }

  // 태그 카드도 같은 사정(사전을 아직 읽는 중) - 카드를 비워 두고 같은 태그를 잠시 뒤 다시 묻는다.
  function scheduleTagLookupRetry(tag) {
    window.clearTimeout(tagLookupRetryTimer);
    if (!tag || tagLookupRetryTries >= AC_PENDING_RETRY_MAX) return;
    tagLookupRetryTries += 1;
    tagLookupRetryTimer = window.setTimeout(() => {
      tagLookupRetryTimer = null;
      if (acMode || String(lastLookupTag).toLowerCase() !== String(tag).toLowerCase()) return;
      sendWs(tagLookupRequest(lastLookupTag, lastLookupTarget));
    }, AC_PENDING_RETRY_MS);
  }

  function scheduleAutocompleteTranslation(query, allowTriggers) {
    clearAutocompleteTranslationTimer();
    if (!query || !hangulRe.test(query) || isAutocompleteControlQuery(query, allowTriggers)) return;
    if (lastTranslationRequestQuery === query) return;
    acTranslationTimer = window.setTimeout(() => {
      acTranslationTimer = null;
      if (lastAcQuery !== query) return;
      lastTranslationRequestQuery = query;
      const requestId = `ac-tr-${Date.now()}-${++autocompleteTranslationRequestSeq}`;
      lastTranslationRequestId = requestId;
      if (!sendWs({type: 'autocomplete_translate', query, requestId})) {
        clearPendingAutocompleteTranslation(query, requestId);
        return;
      }
      window.setTimeout(() => clearPendingAutocompleteTranslation(query, requestId), 10000);
    }, HANGUL_TRANSLATION_POLL_MS);
  }

  // `__` 와일드카드 토큰을 분류한다.
  //  plain      : __name__            → 일반 (랜덤)
  //  seq        : __*name__           → 순차
  //  dep_master : __$ / __$mas        → 종속 1단계 (master 선택)
  //  dep_slave  : __$master:slave     → 종속 2단계 (slave 선택)
  function wildcardAutocompleteSpec(stripped) {
    const body = String(stripped || '').replace(/^_+/, '').replace(/_+$/, '');
    if (body.startsWith('$')) {
      const rest = body.slice(1);
      const ci = rest.indexOf(':');
      if (ci === -1) return {kind: 'dep_master', master: '', query: rest};
      return {kind: 'dep_slave', master: rest.slice(0, ci), query: rest.slice(ci + 1)};
    }
    if (body.startsWith('*')) return {kind: 'seq', query: body.slice(1)};
    return {kind: 'plain', query: body};
  }

  // 현재 Prefix/Postfix 프롬프트에서 __*name__ (순차) 와일드카드 이름을 수집.
  function collectSequentialMasters() {
    const names = [];
    const seen = new Set();
    ['modPrePrompt', 'modPostPrompt'].forEach(id => {
      const el = document.getElementById(id);
      if (!el) return;
      const re = /__\*(.+?)__/g;
      let mm;
      while ((mm = re.exec(String(el.value || ''))) !== null) {
        const name = mm[1].trim();
        if (name && !seen.has(name)) { seen.add(name); names.push(name); }
      }
    });
    return names;
  }

  // 종속 1단계: __$ 입력 시 프롬프트의 __* master 후보를 클라이언트측으로 나열.
  function showDependentMasterCandidates(query) {
    const ql = String(query || '').toLowerCase();
    const filtered = collectSequentialMasters()
      .filter(name => !ql || name.toLowerCase().includes(ql))
      .sort((a, b) => (a.toLowerCase() !== ql) - (b.toLowerCase() !== ql)
        || (!a.toLowerCase().startsWith(ql) - !b.toLowerCase().startsWith(ql))
        || a.localeCompare(b));
    if (!filtered.length) { hideAutocomplete(); checkTagHint(); return; }
    acResults = filtered.map(name => ({
      tag: name, _wc_type: 'wildcard_master', group: 'master', desc: 'sequential master', cat: '',
    }));
    acSel = firstDefaultAutocompleteIndex(acResults);
    acMode = true;
    renderAutocomplete();
  }

  function readLoraWords() {
    try {
      const words = typeof getLoraWords === 'function' ? getLoraWords() : null;
      return words && Array.isArray(words.rows) ? words : null;
    } catch (_) {
      return null;
    }
  }

  // ---- LoRA 에폭 고르기(사용자 결정 12-29) - 후보의 오른쪽 칸 · → 로 열고 ← · [뒤로] 로 돌아간다 ----
  let loraEpochKey = '';             // 에폭 목록을 열거나 닫은 방향키 - 아직 누르고 있다
  let loraEpochFrom = null;          // {typed: 열면서 적은 글, query: 그 전에 치던 글}

  /** 캐럿이 있는 LoRA 의 이름만 바꾼다 - 뒤에 적어 둔 강도 · 닫는 꺾쇠는 그대로. 캐럿이 이름의 끝이 아니면 false(atEnd). */
  function retypeLoraName(target, name, {atEnd = false} = {}) {
    if (isImeComposing(target) || target.selectionStart !== target.selectionEnd) return false;
    const pos = target.selectionStart, token = loraTokenAt(target.value, pos);
    if (token?.stage !== 2 || `<lora:${token.query}` !== lastAcQuery) return false;
    const rest = target.value.slice(pos, token.end), stop = rest.search(/\s*[:>]/);
    const end = pos + (stop < 0 ? rest.length : stop);
    if (atEnd && end !== pos) return false;
    const raw = target.value.slice(token.start, end);
    swapToken(target, {raw, stripped: raw, start: token.start, end, coreStart: 0, coreEnd: raw.length}, `<lora:${name}`);
    scheduleAutocomplete({force: true, target});
    return true;
  }

  function openLoraEpochs(index, options) {
    const row = acResults[index];
    const training = row?._wc_type === 'lora_keyword' && row.epochs?.training;
    if (!training) return false;
    const query = String(lastAcQuery).slice('<lora:'.length);
    if (!retypeLoraName(acTarget || promptEdit, `${training}-`, options)) return false;
    loraEpochFrom = {typed: `${training}-`, query};
    return true;
  }

  function closeLoraEpochs(options) {
    if (!acResults.some(row => row.epochOf)) return false;
    const query = String(lastAcQuery).slice('<lora:'.length);
    const back = loraEpochFrom?.typed === query ? loraEpochFrom.query : query.replace(/-\d*$/, '');
    const title = acResults.find(row => row.epochOf).epochOf;
    if (!retypeLoraName(acTarget || promptEdit, back, options)) return false;
    loraEpochFrom = null;
    const at = acResults.findIndex(row => row.epochs && row.label === title);      // 보던 LoRA 에 그대로
    if (at >= 0) { acSel = at; renderAutocomplete(); }
    return true;
  }

  const isLoraRow = row => String(row?._wc_type || '').startsWith('lora_');

  /** LoRA 목록이 새로 왔다(WEBUI) - LoRA 후보가 떠 있으면 다시 그린다. 고르던 줄은 그대로 둔다. */
  function refreshLoraRows() {
    if (!acMode || !acResults.some(isLoraRow)) return;
    const waited = acResults.some(row => row._wc_type === 'lora_status');
    const at = acResults[acSel]?.tag;
    scheduleAutocomplete({force: true});
    if (waited || !acMode) return;
    const again = at ? acResults.findIndex(row => row.tag === at) : -1;      // 고르던 줄이 없어졌으면 다른 것을 대신 고르지 않는다
    if (again !== acSel) { acSel = again; renderAutocomplete(); }
  }

  /** `ref:` 를 풀지 않는 칸 - 네거티브 칸들(메인 · 세션 · 하이레스 · 벤치 · 캐릭터 네거티브). */
  function isRefBlockedField(el) {
    if (!el) return false;
    if (el === negEdit || el.matches?.('[data-cq-min="uc"], [data-cw-min="uc"]')) return true;
    return /negative|negedit/i.test(`${el.id || ''} ${el.dataset?.field || ''}`);
  }

  function scheduleAutocomplete(options = {}) {
    const target = options.target || acTarget || promptEdit;
    if (!autocompleteOn(target)) {
      if (acMode) hideAutocomplete();
      return;
    }
    const info = options.info || getActiveTokenInfo(target);
    const allowTriggers = target !== negEdit;
    // LoRA 부르기 - 목록은 이미 손에 있다(서버에 묻지 않는다). 네거티브 · 검색 칸에서는 안 뜬다.
    const lora = isRefBlockedField(target) || target?._acExplicitSelect ? null : loraTokenAt(target?.value, target?.selectionStart);
    // 다 적은 `<lora:..>` 의 바로 뒤도 태그를 치는 중이 아니다 - 그 글자로 태그를 찾지 않는다
    const loraDone = !lora && info && /^<lora:[^<>\n]*>$/i.test(String(info.raw).trim());
    const loraWords = lora || loraDone ? readLoraWords() : null;
    if (loraWords) {
      window.clearTimeout(acTimer);
      clearAutocompleteTranslationTimer();
      const rows = !lora || !lora.stage ? []
        : (lora.stage === 1 ? [{tag: '<lora:', _wc_type: 'lora_open', cat: '', group: 'LoRA 넣기', desc: ''}] : loraRows(lora.query, loraWords));
      // 닫지 않은 `<lora:이름, 다음 태그` 에서는 평소 태그 자동완성을 막지 않는다
      if (rows.length || !lora?.query.includes(',')) {
        if (!rows.length) { hideAutocomplete(); return; }
        lastAcQuery = `<lora:${lora.query}`;
        acResults = rows;
        // `<` 하나만 친 때는 미리 고르지 않는다 - `<a|b>` 를 쓰거나 줄을 바꾸려던 Enter 에 `<lora:` 가 들어간다
        acSel = lora.stage === 1 && !lora.query ? -1 : firstDefaultAutocompleteIndex(acResults);
        acMode = true;
        renderAutocomplete();
        return;
      }
    }
    // LoRA 자리를 벗어났다 - 다른 후보가 오기 전에 Tab 을 누르면 앞의 LoRA 후보가 뒤에 붙인 태그를 지웠다(Codex 12-27)
    if (acMode && acResults.some(isLoraRow)) hideAutocomplete();
    const isChunkTrigger = !!(info && allowTriggers && info.stripped.startsWith('$'));
    const isVibeClusterTrigger = !!(info && allowTriggers && info.stripped.toLowerCase().startsWith('vibe:'));
    const isPresetTrigger = !!(info && allowTriggers && info.stripped.toLowerCase().startsWith('preset:'));
    // `ref:분류:이름` · `ref:분류:__폴더__` - REFERENCE 보관함 호출(2026-11-25). `ref:` 만 쳐도 분류 셋이 뜬다.
    // 부정 칸(캐릭터 네거티브 · 세션 · 벤치 Negative 등)은 `ref:` 를 풀지 않는다 - 후보도 안 띄운다(Codex 리뷰 #11 · 2차 #8).
    // 판정은 **원문 토큰**으로 - 괄호로 감싼 `(ref:…)` 는 호출이 아니고, 숫자 폴더 `ref:123:86` 은 가중치처럼 보여도
    // 호출이다(2차 #6).
    const refRawToken = info ? String(info.raw || '').trim() : '';
    const isRefTrigger = !!(info && allowTriggers && !isRefBlockedField(target) && /^ref:/i.test(refRawToken));
    const isTrigger = isChunkTrigger || isVibeClusterTrigger || isPresetTrigger || isRefTrigger;
    // 가중치 숫자 · `::` 위의 캐럿은 태그를 치는 중이 아니다 - 후보 창만 닫고 태그 힌트는 그대로 둔다
    if (!info || (info.caretOutsideTag && !isTrigger) || (!isTrigger && info.stripped.length < 2)) {
      hideAutocomplete();
      checkTagHint();
      return;
    }
    // `ref:` 는 가중치를 걷기 전 원문으로 묻는다 - `ref:캐릭터:86`(숫자로 시작하는 해시) · `ref:폴더:이름:1.5`(강도)가
    // 태그 가중치로 잘려 폴더 목록으로 되돌아가지 않게(Codex 리뷰 #12).
    // 이름의 괄호는 마지막 다듬기가 `\(` 로 감싼다 - 묻는 글에서는 푼다(해석기와 같다 · 2차 #7).
    const query = isRefTrigger ? refRawToken.replace(/\\([()])/g, '$1')
      : normalizeAutocompleteQuery(info.stripped, allowTriggers);
    if (!query) {
      hideAutocomplete();
      checkTagHint();
      return;
    }
    if (query === lastAcQuery && !options.force) return;
    if (query !== lastAcQuery) visibleTranslatedAutocompleteQuery = '';
    lastAcQuery = query;
    scheduleAutocompleteTranslation(query, allowTriggers);
    window.clearTimeout(acTimer);
    cancelTagLookup();
    acTimer = window.setTimeout(() => {
      // 기다리는 사이에 다른 연결이 끄기를 켰다 - 프리셋 · 종속 와일드카드는 서버를 거치지 않아 응답 가드로 못 막는다(P2-1).
      if (!autocompleteOn(target)) return;
      const s = query;
      if (allowTriggers && s.startsWith('__')) {
        const spec = wildcardAutocompleteSpec(s);
        if (spec.kind === 'dep_master') {
          // 종속 1단계: 프롬프트의 __* master 후보를 클라이언트측으로 나열
          showDependentMasterCandidates(spec.query);
        } else {
          // seq/plain/dep_slave 모두 백엔드 와일드카드 검색 (빈 쿼리=전체 나열)
          sendWs({type: 'autocomplete_wildcard', query: spec.query});
        }
      } else if (allowTriggers && s.startsWith('$')) {
        sendWs({type: 'autocomplete_chunk', query: s.slice(1).trim()});
      } else if (allowTriggers && s.toLowerCase().startsWith('vibe:')) {
        sendWs({type: 'autocomplete_vibe_cluster', query: s.slice(5).trim()});
      } else if (isRefTrigger && s.toLowerCase().startsWith('ref:')) {
        // 캐릭터 프롬프트 칸(슬롯 창 data-cw-min · 퀵 패널 data-cq-min)에서만 캐릭터 분류 폴더가 뜬다 - 메인에서는 못 부른다
        sendWs({type: 'autocomplete_ref', query: s.slice(4).trim(),
          scope: target?.matches?.('[data-cw-min="prompt"], [data-cq-min="prompt"]') ? 'char' : 'main'});
      } else if (allowTriggers && s.toLowerCase().startsWith('preset:')) {
        requestPresetAutocomplete(s);
      } else {
        sendWs({type: 'autocomplete', query: s});
      }
    }, 150);
  }

  function applyAutocompleteResult(m) {
    const q = lastAcQuery;
    // 기다리는 질의가 없다 = 목록을 닫았다. 보낸 질의는 늘 비어 있지 않다('$' 만 쳐도 '$') - 빈 질의의 늦은 답이
    // 닫은 목록을 다시 열었다(청크 '$' · Draft PE 패널을 닫은 뒤 - Codex 재리뷰 11-21)
    if (!q) return false;
    const isTranslatedResponse = Object.prototype.hasOwnProperty.call(m || {}, 'translated_query');
    const wcSpec = q && q.startsWith('__') ? wildcardAutocompleteSpec(q) : null;
    // dep_master 는 클라이언트측으로 렌더되므로 백엔드 응답 매칭 대상이 아니다.
    const matchesWc = !!wcSpec && wcSpec.kind !== 'dep_master' && m.query === wcSpec.query;
    const matchesChunk = q && q.startsWith('$') && m.query === q.slice(1).trim();
    const matchesVibeCluster = q && q.toLowerCase().startsWith('vibe:') && m.query === q.slice(5).trim();
    const matchesPreset = q && q.toLowerCase().startsWith('preset:') && m.query === q;
    const matchesRef = q && q.toLowerCase().startsWith('ref:') && m.query === q.slice(4).trim();
    if (!matchesWc && !matchesChunk && !matchesVibeCluster && !matchesPreset && !matchesRef && m.query !== q) return false;
    if (m.pending) {
      showAutocompletePending(m.query || q);
      return true;
    }
    stopAutocompletePendingRetry();
    const target = acTarget || promptEdit;
    const dropRow = r => {
      if (!target) return false;
      if (target._excludeE621Autocomplete && r.cat === 'e621') return true;
      const cats = target._excludeAutocompleteCats;
      if (!cats || !cats.length) return false;
      const cat = String(r.cat || '').toLowerCase();
      if (cat) return cats.includes(cat);
      // **`cat` 이 비어 있는 항목이 있다.** 사전이 고르지 않아서 `hakurei reimu` 는
      // `cat='character'` 인데 `sendai hakurei no miko (m.u.g.e.n)` 은 `cat=''` 에
      // `group='캐릭터 > 동방 프로젝트'` 다(실측). 빈 경우에만 그룹으로 보완한다 —
      // `cat` 이 있으면 그쪽을 믿는다(그래야 `저작권 > 캐릭터` 같은 그룹을 오인하지 않는다).
      const group = String(r.group || '');
      if (cats.includes('character') && /^캐릭터/.test(group)) return true;
      if (cats.includes('artist') && /^작가/.test(group)) return true;
      return false;
    };
    let results = (m.results || []).filter(r => !dropRow(r));
    const secondaryResults = (
      Array.isArray(m.secondaryResults) ? m.secondaryResults :
      (Array.isArray(m?.preset?.secondaryResults) ? m.preset.secondaryResults :
      (Array.isArray(m.secondarySuggestions) ? m.secondarySuggestions : []))
    ).filter(r => !dropRow(r));
    // 빈 쿼리(`__` 전체 나열 등)는 기본값('')과 우연히 일치하므로 가드에서 제외.
    if (!isTranslatedResponse && m.query && m.query === visibleTranslatedAutocompleteQuery) {
      return true;
    }
    presetAutocompleteMeta = matchesPreset ? (m.preset || null) : null;
    if (['events', 'clothes', 'expressions'].includes(presetAutocompleteMeta?.axis)) {
      const secondaryAxis = presetAutocompleteMeta?.axis === 'events' || presetAutocompleteMeta?.axis === 'clothes';
      presetExpressionHoverRow = null;
      presetEventSourceResults = results;
      presetEventSecondarySourceResults = secondaryAxis ? secondaryResults : [];
      results = filteredPresetEventResults();
      presetEventSecondaryResults = secondaryAxis
        ? filteredPresetEventSecondaryResults()
        : [];
    } else {
      presetExpressionHoverRow = null;
      presetEventSourceResults = [];
      presetEventSecondarySourceResults = [];
      presetEventSecondaryResults = [];
      presetEventSearch = '';
    }
    const context = presetAutocompleteMeta?.context || {};
    if (context.ratingId || context.personId) {
      presetEventContext = {
        ratingId: context.ratingId || presetEventContext.ratingId,
        personId: context.personId || presetEventContext.personId,
      };
    }
    if (!results.length && !presetEventSecondaryResults.length) {
      if (hasPendingAutocompleteTranslation(m.query || q)) {
        hideAutocompleteWhileTranslationPending();
        return true;
      }
      hideAutocomplete();
      checkTagHint();
      return true;
    }
    // 번역 응답은 **같은 질의의 두 번째 답**이다(600ms 뒤). 그 사이 ↑↓ 로 고른 줄을
    // 첫 줄로 되돌리면 Enter 가 엉뚱한 태그를 넣는다 - 고른 태그가 남아 있으면 그 자리를 지킨다.
    const keepTag = isTranslatedResponse && acMode ? String(acResults[acSel]?.tag || '') : '';
    const keptIndex = keepTag ? results.findIndex(row => row.tag === keepTag) : -1;
    acResults = results;
    visibleTranslatedAutocompleteQuery = isTranslatedResponse ? (m.query || '') : '';
    acSel = keptIndex >= 0 ? keptIndex : firstDefaultAutocompleteIndex(results);
    acMode = true;
    renderAutocomplete();
    return true;
  }

  function onAutocompleteResult(m) {
    if (!autocompleteOn(acTarget)) return;                // 끄기 직전에 보낸 요청의 늦은 답
    if (Object.prototype.hasOwnProperty.call(m || {}, 'translated_query')) {
      const requestId = String(m.requestId || '');
      if (requestId && requestId !== lastTranslationRequestId) {
        return true;
      }
      clearPendingAutocompleteTranslation(m.query || '', requestId);
    }
    applyAutocompleteResult(m);
  }

  function requestChunkAutocomplete(query) {
    const normalized = String(query || '').trim();
    if (!normalized) return false;
    lastAcQuery = normalized.startsWith('$') ? normalized : `$${normalized}`;
    window.clearTimeout(acTimer);
    cancelTagLookup();
    return sendWs({type: 'autocomplete_chunk', query: lastAcQuery.slice(1).trim()});
  }

  function requestPresetAutocomplete(query) {
    const normalized = String(query || '').trim();
    if (!normalized) return false;
    const nextQuery = normalized.toLowerCase().startsWith('preset:') ? normalized : `preset:${normalized}`;
    if (nextQuery !== lastAcQuery) {
      presetEventSearch = '';
      presetInlineSearchRequestId += 1;
    }
    lastAcQuery = nextQuery;
    window.clearTimeout(acTimer);
    cancelTagLookup();
    if (isLocalPresetQuery(lastAcQuery)) {
      void requestEventPresetAutocomplete(lastAcQuery);
      return true;
    }
    return sendWs(presetRequestPayload(lastAcQuery));
  }

  async function requestEventPresetAutocomplete(query, {search = '', showLoading = true, restoreSearchFocus = false, inlineSearchRequestId = null} = {}) {
    const requestQuery = String(query || '').trim();
    const requestSearch = String(search || '');
    const axis = presetQueryAxis(requestQuery) || 'events';
    const panel = getEventPresetPanel?.();
    if (!panel || typeof panel.getPresetAutocompletePayload !== 'function') {
      showPresetEventStatus(requestQuery, `${presetAxisDisplayLabel(axis)} Preset page is not loaded yet.`, 'unavailable', axis);
      return false;
    }
    if (showLoading) {
      showPresetEventStatus(requestQuery, `Loading ${presetAxisDisplayLabel(axis)} Preset page...`, 'loading', axis);
    }
    try {
      const target = acTarget || promptEdit;
      const info = getActiveTokenInfo(target);
      const caretOffset = info ? Math.max(0, (target?.selectionStart || 0) - info.start) : null;
      const usesInlineSearch = axis === 'clothes' || axis === 'events' || axis === 'expressions';
      const payload = await panel.getPresetAutocompletePayload(requestQuery, {
        context: {...presetEventContext},
        limit: 500,
        caretOffset,
        search: usesInlineSearch ? requestSearch : '',
      });
      if (lastAcQuery !== requestQuery) return true;
      if (usesInlineSearch) {
        if (inlineSearchRequestId !== null && inlineSearchRequestId !== presetInlineSearchRequestId) return true;
        if ((restoreSearchFocus || inlineSearchRequestId !== null) && requestSearch !== presetEventSearch) return true;
      }
      const applied = applyAutocompleteResult({
        type: 'autocomplete_result',
        query: payload?.query || requestQuery,
        results: payload?.results || [],
        secondaryResults: payload?.secondaryResults || payload?.preset?.secondaryResults || [],
        preset: payload?.preset || {},
      });
      if (restoreSearchFocus && usesInlineSearch) {
        const searchInput = tagTooltip.querySelector('[data-preset-event-search]');
        if (searchInput) {
          searchInput.focus({preventScroll: true});
          searchInput.selectionStart = searchInput.selectionEnd = searchInput.value.length;
        }
      }
      return applied;
    } catch (error) {
      if (lastAcQuery !== requestQuery) return false;
      const usesInlineSearch = axis === 'clothes' || axis === 'events' || axis === 'expressions';
      if (usesInlineSearch) {
        if (inlineSearchRequestId !== null && inlineSearchRequestId !== presetInlineSearchRequestId) return false;
        if ((restoreSearchFocus || inlineSearchRequestId !== null) && requestSearch !== presetEventSearch) return false;
      }
      showPresetEventStatus(requestQuery, error?.message || `${presetAxisDisplayLabel(axis)} Preset page load failed.`, 'error', axis);
      return false;
    }
  }

  const REF_AC_TYPES = new Set(['ref_folder', 'ref_wild', 'ref_item']);

  /** `ref:` 후보 미리보기 - 그림 하나(그림 후보) 또는 폴더 앞 몇 장. 인스턴트 와일드카드 미리보기 칸을 그대로 쓴다. */
  function refPreviewHtml(result) {
    const urls = result.thumb ? [result.thumb] : (Array.isArray(result.thumbs) ? result.thumbs : []);
    const img = url => `<img class="ref-ac-img" src="${escHtml(url)}" alt="" loading="lazy" draggable="false">`;
    const pics = urls.length
      ? `<div class="ref-ac-thumbs${urls.length === 1 ? ' is-one' : ''}">${urls.map(img).join('')}</div>`
      : '<div class="chunk-ac-preview-meta">그림이 없습니다</div>';
    return '<div class="chunk-ac-preview-title">' + escHtml(result.value || '') + '</div>'
      + '<div class="chunk-ac-preview-meta">' + escHtml([result.group, result.preview].filter(Boolean).join(' · ')) + '</div>'
      + pics + (result._wc_type === 'ref_item' ? refCallTextHtml(result) : '');
  }

  /** 그림 하나가 부른 자리에 넣을 글(프롬프트 · UC) - 자동완성 미리보기와 프롬프트 칸 마우스 카드가 같이 쓴다. */
  function refCallTextHtml(row) {
    const state = String(row.prompt_state || 'empty');
    const line = (label, text, cls = '') => `<div class="ref-ac-text${cls}"><span class="ref-ac-label">${label}</span>`
      + `<span class="ref-ac-value">${escHtml(text)}</span></div>`;
    let html = '<div class="ref-ac-texts">';
    if (state === 'empty') html += line('넣는 글', '없음', ' is-dim');
    else {
      if (state === 'off') html += line('넣는 글', '꺼 둠 - 그림만 갑니다', ' is-dim');
      if (row.call_prompt) html += line('프롬프트', row.call_prompt, state === 'off' ? ' is-off' : '');
      if (row.call_uc) html += line('UC', row.call_uc, state === 'off' ? ' is-off' : ' is-uc');
    }
    if (row.same_outfit_off) html += line('같은 옷', '유지 끔(프롬프트 호출)', ' is-dim');
    return html + '</div>';
  }

  function chunkPreviewHtml(result) {
    if (!result) return '';
    if (REF_AC_TYPES.has(result._wc_type)) return refPreviewHtml(result);
    const title = result._wc_type === 'vibe_cluster'
      ? `vibe:${result.tag}`
      : (result._wc_type === 'chunk_group' ? `$${result.tag}:` : `$${result.tag}`);
    const meta = result._wc_type === 'chunk_group'
      ? `${result.desc || ''}`
      : (result._wc_type === 'vibe_cluster'
        ? `${result.group || ''}${result.count ? ` - ${result.count} frame(s)` : ''}`
        : `${result.group || ''}`);
    const body = result.preview || result.value || result.desc || '';
    return '<div class="chunk-ac-preview-title">' + escHtml(title) + '</div>' +
      (meta ? '<div class="chunk-ac-preview-meta">' + escHtml(meta) + '</div>' : '') +
      '<pre class="chunk-ac-preview-body">' + escHtml(body) + '</pre>';
  }

  function renderPresetEventToolbar(context) {
    const axis = presetAutocompleteMeta?.axis || 'events';
    const ratingOptions = Array.isArray(context?.ratingOptions) && context.ratingOptions.length
      ? context.ratingOptions
      : [
          {id: 'g', label: 'G', name: 'General'},
          {id: 's', label: 'S', name: 'Sensitive'},
          {id: 'q', label: 'Q', name: 'Questionable'},
          {id: 'e', label: 'E', name: 'Explicit'},
        ];
    const personOptions = Array.isArray(context?.personOptions) && context.personOptions.length
      ? context.personOptions
      : [{id: presetEventContext.personId, label: presetEventContext.personId.replace(/_/g, ' ')}];
    const selectedRating = presetEventContext.ratingId || context?.ratingId || 's';
    const selectedPerson = presetEventContext.personId || context?.personId || '1girl_solo';
    const selectedPersonOption = personOptions.find(option => String(option.id || '') === selectedPerson) || personOptions[0] || {};
    const selectedPersonLabel = selectedPersonOption.label || selectedPerson.replace(/_/g, ' ');
    const ratingHtml = ratingOptions.map(option => {
      const id = String(option.id || '').toLowerCase();
      const label = option.label || id.toUpperCase();
      const active = id === selectedRating ? ' active' : '';
      return `<button type="button" class="preset-event-rating${active}" data-rating="${escHtml(id)}" title="${escHtml(option.name || label)}">${escHtml(label)}</button>`;
    }).join('');
    const personHtml = personOptions.map(option => {
      const id = String(option.id || '');
      const selected = id === selectedPerson ? ' active' : '';
      const label = option.label || id.replace(/_/g, ' ');
      return `<button type="button" class="preset-event-person-option${selected}" data-person="${escHtml(id)}" role="option" aria-selected="${id === selectedPerson ? 'true' : 'false'}">${escHtml(label)}</button>`;
    }).join('');
    const personMenuHtml = axis === 'clothes' ? '' :
      `<div class="preset-event-person-menu${presetPersonMenuOpen ? ' open' : ''}">` +
        `<button type="button" class="preset-event-person-trigger" aria-haspopup="listbox" aria-expanded="${presetPersonMenuOpen ? 'true' : 'false'}">` +
          `<span>${escHtml(selectedPersonLabel)}</span><span class="preset-event-person-caret" aria-hidden="true"></span>` +
        '</button>' +
        `<div class="preset-event-person-options" role="listbox">${personHtml}</div>` +
      '</div>';
    const randomHtml = axis === 'clothes'
      ? '<button type="button" class="preset-event-random" data-preset-clothes-random title="Random Clothes">Random</button>'
      : '';
    return '<div class="preset-event-toolbar">' +
      `<div class="preset-event-ratings">${ratingHtml}</div>` +
      personMenuHtml +
      randomHtml +
      '</div>';
  }

  function eventPresetDisplayTag(row) {
    return row.tag || row.label || row.value || '';
  }

  function presetRowKoLabel(row) {
    return String(row?.displayLabelKo || row?.labelKo || '').trim();
  }

  function renderPresetAutocompleteTag(row, displayTag, axis) {
    const labelKo = axis === 'clothes' ? presetRowKoLabel(row) : '';
    if (!labelKo) return `<span class="tag-ac-tag">${escHtml(displayTag)}</span>`;
    return `<span class="tag-ac-tag preset-event-tag-with-ko">` +
      `<span class="preset-event-tag-main">${escHtml(displayTag)}</span>` +
      `<small class="preset-event-tag-ko">${escHtml(labelKo)}</small>` +
      `</span>`;
  }

  function presetEventParentToken(token) {
    const {prefix, tail: path} = presetEventPrefixAndTail(token);
    if (!prefix) return '';
    const segments = path ? path.split('/').filter(Boolean) : [];
    if (!segments.length) return '';
    const parent = segments.slice(0, -1);
    return `${prefix}${parent.length ? '/' + parent.join('/') : ''}`;
  }

  function presetClothesParentToken(token, parsed) {
    const raw = String(token || '').trim();
    if (!raw.toLowerCase().startsWith('preset:clothes')) return '';
    const prefix = 'preset:clothes';
    const tail = raw.slice(prefix.length).replace(/^\/+/, '');
    if (!tail) return '';
    if (tail.includes('&')) {
      const segments = tail.split('&');
      const activeIndex = Number.isInteger(parsed?.activeIndex)
        ? Math.max(0, Math.min(parsed.activeIndex, segments.length - 1))
        : Math.max(0, segments.length - 1);
      const active = segments[activeIndex] || '';
      const parts = active.split('/').filter(Boolean);
      if (parts.length > 1) {
        segments[activeIndex] = parts.slice(0, -1).join('/');
        return `${prefix}/${segments.join('&')}`;
      }
      if (active) {
        segments[activeIndex] = '';
        return `${prefix}/${segments.join('&')}`;
      }
      return '';
    }
    const parts = tail.split('/').filter(Boolean);
    if (!parts.length) return '';
    const parent = parts.slice(0, -1);
    return `${prefix}${parent.length ? '/' + parent.join('/') : ''}`;
  }

  function simplePresetParentToken(token, axis) {
    const raw = String(token || '').trim();
    const prefix = `preset:${axis}`;
    if (!raw.toLowerCase().startsWith(prefix)) return '';
    const tail = raw.slice(prefix.length).replace(/^\/+/, '');
    const parts = tail.split('/').filter(Boolean);
    if (!parts.length) return '';
    const parent = parts.slice(0, -1);
    return `${prefix}${parent.length ? '/' + parent.join('/') : ''}`;
  }

  function presetParentToken(token) {
    const axis = presetAutocompleteMeta?.axis || presetQueryAxis(token);
    if (axis === 'clothes') return presetClothesParentToken(token, presetAutocompleteMeta?.parsed || null);
    if (axis === 'expressions') return simplePresetParentToken(token, 'expressions');
    return presetEventParentToken(token);
  }

  function presetEventResultMatches(row, query) {
    const needle = String(query || '').trim().toLowerCase();
    if (!needle) return true;
    const tags = Array.isArray(row?.tags) ? row.tags.join(' ') : '';
    const haystack = [
      row?.tag,
      row?.label,
      row?.desc,
      row?.prompt,
      row?.value,
      row?.id,
      tags,
    ].join(' ').toLowerCase();
    return haystack.includes(needle);
  }

  function filteredPresetEventResults() {
    return (presetEventSourceResults || []).filter(row => presetEventResultMatches(row, presetEventSearch));
  }

  function filteredPresetEventSecondaryResults() {
    return (presetEventSecondarySourceResults || []).filter(row => presetEventResultMatches(row, presetEventSearch));
  }

  function refreshClothesInlineSearch() {
    const query = String(lastAcQuery || '').trim();
    if (!isPresetClothesQuery(query)) return;
    const requestId = ++presetInlineSearchRequestId;
    void requestEventPresetAutocomplete(query, {
      search: presetEventSearch,
      showLoading: false,
      restoreSearchFocus: true,
      inlineSearchRequestId: requestId,
    });
  }

  function refreshEventInlineSearch() {
    const query = String(lastAcQuery || '').trim();
    if (!isPresetEventsQuery(query) && !isPresetExpressionsQuery(query)) return;
    const requestId = ++presetInlineSearchRequestId;
    void requestEventPresetAutocomplete(query, {
      search: presetEventSearch,
      showLoading: false,
      restoreSearchFocus: true,
      inlineSearchRequestId: requestId,
    });
  }

  async function randomizeClothesAutocomplete() {
    const panel = getEventPresetPanel?.();
    if (!panel || typeof panel.getClothesRandomAutocompleteSelection !== 'function') return false;
    const target = acTarget || promptEdit;
    const info = getActiveTokenInfo(target);
    if (!info) return false;
    const caretOffset = Math.max(0, (target?.selectionStart || 0) - info.start);
    const dismissedAt = acDismissSeq;
    const result = await panel.getClothesRandomAutocompleteSelection(lastAcQuery || info.stripped, {
      context: {...presetEventContext},
      caretOffset,
      search: presetEventSearch,
      limit: 500,
    });
    if (dismissedAt !== acDismissSeq) return false;   // 기다리는 사이 칸의 주인이 칸을 감췄다(dismissFor) - 감춘 칸에 넣지 않는다
    if (!result?.ok || !result.token) {
      showToast?.(result?.message || 'No random Clothes candidates.', 'warning');
      return false;
    }
    presetPersonMenuOpen = false;
    presetEventSearch = '';
    swapToken(target, info, result.token);
    target.focus({ preventScroll: true }); // swapToken이 이미 스크롤 복원 — 재스크롤 방지(Codex)
    requestPresetAutocomplete(result.token);
    return true;
  }

  function replaceActivePresetToken(nextToken, {focusEnd = true} = {}) {
    const target = acTarget || promptEdit;
    const info = getActiveTokenInfo(target);
    if (!info) return false;
    swapToken(target, info, nextToken);
    target.focus({preventScroll: true});
    if (focusEnd) {
      const nextInfo = getActiveTokenInfo(target);
      if (nextInfo) {
        target.selectionStart = target.selectionEnd = nextInfo.end;
      }
    }
    presetPersonMenuOpen = false;
    presetEventSearch = '';
    requestPresetAutocomplete(nextToken);
    return true;
  }

  function clothesTokenFromCurrentSegments(transform, {randomize = null} = {}) {
    const parsed = presetAutocompleteMeta?.parsed || {};
    const segments = presetClothesRawSegments(parsed);
    const nextSegments = typeof transform === 'function' ? transform([...segments], parsed) : segments;
    const nextRandomize = randomize === null ? !!parsed.randomizeOnResolve : !!randomize;
    return clothesTokenFromSegments(nextSegments, {randomize: nextRandomize});
  }

  function removeClothesStageSegment(index) {
    const nextToken = clothesTokenFromCurrentSegments(segments => {
      if (index >= 0 && index < segments.length) segments.splice(index, 1);
      return segments;
    });
    return replaceActivePresetToken(nextToken);
  }

  function addClothesStageSegment() {
    const parsed = presetAutocompleteMeta?.parsed || {};
    const nextToken = clothesTokenFromSegments(presetClothesRawSegments(parsed), {randomize: true});
    return replaceActivePresetToken(nextToken);
  }

  function toggleClothesResolveMode() {
    const parsed = presetAutocompleteMeta?.parsed || {};
    const nextToken = clothesTokenFromCurrentSegments(null, {randomize: !parsed.randomizeOnResolve});
    return replaceActivePresetToken(nextToken);
  }

  function focusClothesStageSegment(index) {
    const target = acTarget || promptEdit;
    const info = getActiveTokenInfo(target);
    if (!info) return false;
    if (!focusClothesSegment(target, info, index)) return false;
    presetEventSearch = '';
    requestPresetAutocomplete(info.stripped);
    return true;
  }

  function presetEventStageText(stage) {
    const normalized = String(stage || '').toLowerCase();
    if (normalized === 'category') return 'Category';
    if (normalized === 'subcategory') return 'Subcategory';
    if (normalized === 'item') return 'Main item';
    if (normalized === 'combo') return 'Observed combos';
    if (normalized === 'loading') return 'Loading';
    if (normalized === 'error') return 'Error';
    if (normalized === 'status') return 'Status';
    return normalized ? normalized.charAt(0).toUpperCase() + normalized.slice(1) : 'Preset';
  }

  function presetAutocompleteStageText(axis, stage) {
    if (axis === 'clothes') return presetClothesStageLabel(stage);
    if (axis === 'expressions') return presetEventStageText(stage).replace('Main item', 'Expression');
    return presetEventStageText(stage);
  }

  function presetAutocompletePathParts() {
    const axis = presetAutocompleteMeta?.axis || 'events';
    const crumbs = Array.isArray(presetAutocompleteMeta?.crumbs) ? presetAutocompleteMeta.crumbs : [];
    if (axis === 'clothes') {
      return ['Clothes', ...crumbs.map(crumb => crumb?.label).filter(Boolean)];
    }
    if (axis === 'expressions') {
      return ['Expressions', ...crumbs.map(crumb => crumb?.label).filter(Boolean)];
    }
    return ['Events', ...crumbs.map(crumb => crumb?.label).filter(Boolean)];
  }

  function renderPresetEventStageLine() {
    const axis = presetAutocompleteMeta?.axis || 'events';
    const stage = presetAutocompleteMeta?.stage || '';
    const path = presetAutocompletePathParts();
    const canBack = !!presetParentToken(lastAcQuery);
    const total = presetEventSourceResults.length;
    const visible = acResults.length;
    const countText = presetEventSearch && total !== visible ? ` ${visible}/${total}` : (total ? ` ${total}` : '');
    const optionCountLabel = count => `${count} option${count === 1 ? '' : 's'}`;
    const optionText = presetEventSearch && total !== visible
      ? `${visible}/${total} options`
      : (total ? optionCountLabel(total) : '');
    const generationText = axis === 'clothes'
      ? presetClothesGenerationText(presetAutocompleteMeta?.parsed || {}, {short: true})
      : '';
    const parsed = presetAutocompleteMeta?.parsed || {};
    const stageText = axis === 'clothes' && parsed.mode === 'staged'
      ? [generationText, optionText].filter(Boolean).join(' · ')
      : [
          generationText,
          presetAutocompleteStageText(axis, stage) + countText,
        ].filter(Boolean).join(' · ');
    const pathHtml = path.map((part, index) => {
      const cls = index === path.length - 1 ? ' current' : '';
      return `<span class="preset-event-stage-part${cls}">${escHtml(part)}</span>`;
    }).join('<span class="preset-event-stage-sep">/</span>');
    return '<div class="preset-event-stage-line">' +
      `<button type="button" class="preset-event-back" data-preset-event-back ${canBack ? '' : 'disabled'} title="Back">‹</button>` +
      `<span class="preset-event-stage-path">${pathHtml}</span>` +
      `<span class="preset-event-stage-next">${escHtml(stageText)}</span>` +
      `<input class="preset-event-inline-search" data-preset-event-search value="${escHtml(presetEventSearch)}" placeholder="search" autocomplete="off" spellcheck="false">` +
      '</div>';
  }

  function renderPresetClothesStagedControls({panel = false} = {}) {
    if ((presetAutocompleteMeta?.axis || '') !== 'clothes') return '';
    const parsed = presetAutocompleteMeta?.parsed || {};
    if (parsed.mode !== 'staged') return '';
    const segments = Array.isArray(parsed.segments) ? parsed.segments : [];
    const resolveTags = presetClothesResolveTags(parsed);
    const activeEmpty = segments.some(segment => segment?.active && segment.empty);
    const chips = segments
      .filter(segment => segment?.tag)
      .map(segment => {
        const active = segment.active ? ' active' : '';
        const index = Number(segment.index);
        const label = String(segment.tag || '');
        return '<span class="preset-clothes-chip-wrap">' +
          `<button type="button" class="preset-clothes-chip${active}" data-clothes-chip="${index}" title="Replace ${escHtml(label)}">${escHtml(label)}</button>` +
          `<button type="button" class="preset-clothes-chip-remove" data-clothes-remove="${index}" title="Remove ${escHtml(label)}">×</button>` +
          '</span>';
      })
      .join('');
    if (!chips && !resolveTags.length && !panel) return '';
    const modeLabel = parsed.randomizeOnResolve ? 'Add random match' : 'Use tags only';
    const modeTitle = parsed.randomizeOnResolve
      ? 'Generation keeps staged tags and adds one matching random Clothes combo'
      : 'Generation applies staged tags exactly';
    const modeHint = parsed.randomizeOnResolve
      ? 'Generation keeps selected tags and adds one compatible random clothes match.'
      : 'Generation uses selected clothes tags exactly.';
    const addLabel = activeEmpty ? 'Search empty slot' : 'Add item';
    const addTitle = activeEmpty ? 'Search for a clothes item in the active empty slot' : 'Add another clothes item';
    const addClass = `preset-clothes-chip-add${activeEmpty ? ' active' : ''}`;
    const empty = panel && !chips
      ? '<div class="preset-clothes-panel-empty">No staged clothes selected.</div>'
      : '';
    return `<div class="preset-clothes-staged-controls${panel ? ' panel' : ''}">` +
      `<div class="preset-clothes-chips">${chips}${empty}` +
      `<button type="button" class="${addClass}" data-clothes-add title="${escHtml(addTitle)}">${escHtml(addLabel)}</button>` +
      '</div>' +
      `<button type="button" class="preset-clothes-mode-toggle${parsed.randomizeOnResolve ? ' random' : ' fixed'}" data-clothes-mode-toggle title="${escHtml(modeTitle)}">${escHtml(modeLabel)}</button>` +
      (panel ? `<div class="preset-clothes-staged-hint">${escHtml(modeHint)}</div>` : '') +
      '</div>';
  }

  function renderPresetClothesStagedPanel() {
    if ((presetAutocompleteMeta?.axis || '') !== 'clothes') return '';
    const parsed = presetAutocompleteMeta?.parsed || {};
    if (parsed.mode !== 'staged') return '';
    const resolveTags = presetClothesResolveTags(parsed);
    const title = resolveTags.length === 1 ? '1 tag' : `${resolveTags.length} tags`;
    return '<section class="preset-clothes-primary-staged">' +
      `<div class="preset-clothes-staged-head"><span>Selected Clothes</span><span>${escHtml(title)}</span></div>` +
      renderPresetClothesStagedControls({panel: true}) +
      '</section>';
  }

  function renderPresetExpressionPanel() {
    if ((presetAutocompleteMeta?.axis || '') !== 'expressions') return '';
    const detail = presetExpressionHoverRow
      ? presetExpressionDetailFromRow(presetExpressionHoverRow)
      : (presetAutocompleteMeta?.detail || {});
    const tags = Array.isArray(detail.tags) && detail.tags.length
      ? detail.tags.map(tag => String(tag || '').trim()).filter(Boolean)
      : uniqueLimitedTags(acResults, 12);
    const title = String(detail.title || 'Expression Detail').trim();
    const subtitle = String(detail.subtitle || '').trim();
    const prompt = String(detail.prompt || tags.join(', ')).trim();
    const count = detail.type === 'item' ? Number(detail.count || 0) : 0;
    const tagCount = tags.length;
    const headText = tagCount === 1 ? '1 tag' : `${tagCount} tags`;
    const tagHtml = tags.length
      ? tags.map(tag => `<span class="preset-expression-tag">${escHtml(tag)}</span>`).join('')
      : '<span class="preset-expression-empty">No expression tags.</span>';
    const meta = [
      subtitle,
      count > 0 ? fmtCount(count) : '',
      detail.source ? String(detail.source) : '',
    ].filter(Boolean).join(' · ');
    return '<section class="preset-event-expression-panel">' +
      `<div class="preset-expression-detail-head"><span>Expression Detail</span><span>${escHtml(headText)}</span></div>` +
      '<div class="preset-expression-detail-body">' +
      `<div class="preset-expression-detail-title">${escHtml(title)}</div>` +
      (meta ? `<div class="preset-expression-detail-meta">${escHtml(meta)}</div>` : '') +
      `<div class="preset-expression-tags">${tagHtml}</div>` +
      (prompt ? `<div class="preset-expression-prompt">${escHtml(prompt)}</div>` : '') +
      '</div>' +
      '</section>';
  }

  function presetExpressionDetailFromRow(row) {
    const tags = rowTags(row);
    const detail = row?.detail && typeof row.detail === 'object' ? row.detail : {};
    const title = String(detail.title || eventPresetDisplayTag(row) || row?.tag || 'Expression Detail').trim();
    const subtitle = String(detail.subtitle || row?.desc || '').trim();
    const prompt = String(detail.prompt || row?.prompt || tags.join(', ')).trim();
    return {
      type: detail.type || row?.stage || 'item',
      title,
      subtitle,
      count: Number(detail.count || row?.count || 0) || 0,
      tags: Array.isArray(detail.tags) && detail.tags.length ? detail.tags : tags,
      prompt,
      source: detail.source || row?.group || '',
    };
  }

  function updatePresetExpressionHoverDetail(row) {
    if ((presetAutocompleteMeta?.axis || '') !== 'expressions') return;
    presetExpressionHoverRow = row || null;
    const panel = tagTooltip.querySelector('.preset-event-expression-panel');
    if (!panel) return;
    const html = renderPresetExpressionPanel();
    const template = document.createElement('template');
    template.innerHTML = html;
    const next = template.content.firstElementChild;
    if (next) panel.replaceWith(next);
  }

  function renderPresetEventAutocomplete() {
    const context = presetAutocompleteMeta?.context || {};
    const axis = presetAutocompleteMeta?.axis || 'events';
    const clothesStagedMode = axis === 'clothes' && (presetAutocompleteMeta?.parsed || {}).mode === 'staged';
    const hasObservedPanel = axis === 'events' || clothesStagedMode;
    const hasStagedPanel = clothesStagedMode;
    const hasExpressionPanel = axis === 'expressions';
    let html = `<div class="preset-event-picker${hasObservedPanel ? ' has-observed-panel' : ''}${hasStagedPanel ? ' has-staged-panel' : ''}${hasExpressionPanel ? ' has-expression-panel' : ''}">` +
      renderPresetEventToolbar(context) +
      renderPresetEventStageLine() +
      '<div class="preset-event-popup-body">' +
      '<section class="preset-event-primary-panel">' +
      '<div class="tag-ac-list preset-event-list">';
    acResults.forEach((r, i) => {
      const sel = i === acSel ? ' selected' : '';
      const disabled = r._wc_type === 'preset_status' || r.disabled;
      const itemClass = disabled ? ' disabled' : '';
      const countText = r.count ? fmtCount(r.count || 0) : '';
      const displayTag = eventPresetDisplayTag(r);
      const descText = r.desc || r.prompt || rowTags(r).join(', ');
      const active = r.active ? ' active' : '';
      html += `<div class="tag-ac-item preset-event-item${itemClass}${sel}${active}" data-idx="${i}"${autocompleteInfoAttrs(r, displayTag, descText)}>` +
        renderPresetAutocompleteTag(r, displayTag, axis) +
        `<span class="tag-ac-count">${escHtml(countText)}</span>` +
        '</div>';
    });
    if (!acResults.length) {
      html += '<div class="preset-event-empty">No matches</div>';
    }
    html += '</div>';
    if (hasStagedPanel) {
      html += renderPresetClothesStagedPanel();
    }
    html += '</section>';
    if (hasObservedPanel) {
      const observedCount = presetEventSecondaryResults.length;
      const observedSourceCount = presetEventSecondarySourceResults.length;
      const observedLabel = axis === 'clothes' ? 'Observed Combos' : 'Observed Combos';
      const observedTitle = observedSourceCount
        ? `${observedLabel} ${presetEventSearch && observedCount !== observedSourceCount ? `${observedCount}/${observedSourceCount}` : observedSourceCount}`
        : observedLabel;
      const observedEmpty = axis === 'clothes'
        ? 'No compatible observed combos for selected clothes.'
        : 'Select a main item to inspect observed combos.';
      html += '<section class="preset-event-observed-panel">' +
        `<div class="preset-event-observed-head"><span>${escHtml(observedTitle)}</span><span>Count</span></div>` +
        '<div class="tag-ac-list preset-event-list preset-event-observed-list">';
      presetEventSecondaryResults.forEach((r, i) => {
        const disabled = r._wc_type === 'preset_status' || r.disabled;
        const itemClass = disabled ? ' disabled' : '';
        const countText = r.count ? fmtCount(r.count || 0) : '';
        const displayTag = eventPresetDisplayTag(r);
        const descText = r.desc || r.prompt || rowTags(r).join(', ');
        html += `<div class="tag-ac-item preset-event-item preset-event-observed-item${itemClass}" data-observed-idx="${i}"${autocompleteInfoAttrs(r, displayTag, descText)}>` +
          renderPresetAutocompleteTag(r, displayTag, axis) +
          `<span class="tag-ac-count">${escHtml(countText)}</span>` +
          '</div>';
      });
      if (!presetEventSecondaryResults.length) {
        html += `<div class="preset-event-empty">${escHtml(observedEmpty)}</div>`;
      }
      html += '</div></section>';
    }
    if (hasExpressionPanel) {
      html += renderPresetExpressionPanel();
    }
    html += '</div></div>';
    tagTooltip.innerHTML = html;
    tagTooltip.classList.add('open', 'ac-mode', 'preset-event-mode');
    tagTooltip.classList.toggle('preset-event-observed-mode', hasObservedPanel);
    tagTooltip.classList.toggle('preset-event-staged-mode', hasStagedPanel);
    tagTooltip.classList.toggle('preset-event-expression-mode', hasExpressionPanel);
    tagTooltip.classList.remove('chunk-ac-mode');
    positionTagTooltip();

    const toolbar = tagTooltip.querySelector('.preset-event-toolbar');
    if (toolbar) toolbar.addEventListener('mousedown', e => e.preventDefault());
    tagTooltip.querySelectorAll('[data-clothes-chip]').forEach(button => {
      button.addEventListener('mousedown', e => e.preventDefault());
      button.addEventListener('click', e => {
        e.preventDefault();
        const index = Number(button.dataset.clothesChip);
        if (Number.isInteger(index)) focusClothesStageSegment(index);
      });
    });
    tagTooltip.querySelectorAll('[data-clothes-remove]').forEach(button => {
      button.addEventListener('mousedown', e => e.preventDefault());
      button.addEventListener('click', e => {
        e.preventDefault();
        const index = Number(button.dataset.clothesRemove);
        if (Number.isInteger(index)) removeClothesStageSegment(index);
      });
    });
    const clothesAdd = tagTooltip.querySelector('[data-clothes-add]');
    if (clothesAdd) {
      clothesAdd.addEventListener('mousedown', e => e.preventDefault());
      clothesAdd.addEventListener('click', e => {
        e.preventDefault();
        addClothesStageSegment();
      });
    }
    const clothesModeToggle = tagTooltip.querySelector('[data-clothes-mode-toggle]');
    if (clothesModeToggle) {
      clothesModeToggle.addEventListener('mousedown', e => e.preventDefault());
      clothesModeToggle.addEventListener('click', e => {
        e.preventDefault();
        toggleClothesResolveMode();
      });
    }
    const clothesRandom = tagTooltip.querySelector('[data-preset-clothes-random]');
    if (clothesRandom) {
      clothesRandom.addEventListener('mousedown', e => e.preventDefault());
      clothesRandom.addEventListener('click', e => {
        e.preventDefault();
        void randomizeClothesAutocomplete();
      });
    }
    const backButton = tagTooltip.querySelector('[data-preset-event-back]');
    if (backButton) {
      backButton.addEventListener('mousedown', e => e.preventDefault());
      backButton.addEventListener('click', e => {
        e.preventDefault();
        if (backButton.disabled) return;
        const parentToken = presetParentToken(lastAcQuery);
        if (!parentToken) return;
        const target = acTarget || promptEdit;
        const info = getActiveTokenInfo(target);
        if (info) swapToken(target, info, parentToken);
        presetPersonMenuOpen = false;
        presetEventSearch = '';
        requestPresetAutocomplete(parentToken);
      });
    }
    const searchInput = tagTooltip.querySelector('[data-preset-event-search]');
    if (searchInput) {
      searchInput.addEventListener('mousedown', e => e.stopPropagation());
      searchInput.addEventListener('click', e => e.stopPropagation());
      searchInput.addEventListener('input', () => {
        presetEventSearch = searchInput.value || '';
        window.clearTimeout(presetInlineSearchTimer);
        if (presetAutocompleteMeta?.axis === 'clothes') {
          presetInlineSearchTimer = window.setTimeout(refreshClothesInlineSearch, 180);
        } else if (presetAutocompleteMeta?.axis === 'events' || presetAutocompleteMeta?.axis === 'expressions') {
          presetInlineSearchTimer = window.setTimeout(refreshEventInlineSearch, 180);
        }
      });
      searchInput.addEventListener('keydown', e => {
        e.stopPropagation();
        if ((e.key === 'Enter' || e.key === 'Tab') && acSel >= 0) {
          e.preventDefault();
          selectAutocomplete(acSel);
        } else if (e.key === 'Escape') {
          e.preventDefault();
          presetEventSearch = '';
          window.clearTimeout(presetInlineSearchTimer);
          if (presetAutocompleteMeta?.axis === 'clothes') {
            refreshClothesInlineSearch();
          } else if (presetAutocompleteMeta?.axis === 'events' || presetAutocompleteMeta?.axis === 'expressions') {
            refreshEventInlineSearch();
          } else {
            acResults = filteredPresetEventResults();
            presetEventSecondaryResults = filteredPresetEventSecondaryResults();
            acSel = firstDefaultAutocompleteIndex(acResults);
            renderAutocomplete();
            (acTarget || promptEdit)?.focus?.({preventScroll: true});
          }
        }
      });
    }
    tagTooltip.querySelectorAll('.preset-event-rating').forEach(button => {
      button.addEventListener('mousedown', e => e.preventDefault());
      button.addEventListener('click', e => {
        e.preventDefault();
        const nextRating = button.dataset.rating || presetEventContext.ratingId;
        if (!nextRating || nextRating === presetEventContext.ratingId) return;
        switchPresetEventContext({ratingId: nextRating});
      });
    });
    const personTrigger = tagTooltip.querySelector('.preset-event-person-trigger');
    if (personTrigger) {
      personTrigger.addEventListener('mousedown', e => e.preventDefault());
      personTrigger.addEventListener('click', e => {
        e.preventDefault();
        presetPersonMenuOpen = !presetPersonMenuOpen;
        renderAutocomplete();
      });
    }
    tagTooltip.querySelectorAll('.preset-event-person-option').forEach(button => {
      button.addEventListener('mousedown', e => e.preventDefault());
      button.addEventListener('click', e => {
        e.preventDefault();
        const nextPerson = button.dataset.person || presetEventContext.personId;
        if (!nextPerson || nextPerson === presetEventContext.personId) return;
        switchPresetEventContext({personId: nextPerson});
      });
    });
    tagTooltip.querySelectorAll('.preset-event-item').forEach(el => {
      el.addEventListener('mouseenter', () => {
        if (presetAutocompleteMeta?.axis !== 'expressions' || !el.hasAttribute('data-idx')) return;
        const idx = +el.dataset.idx;
        if (Number.isInteger(idx)) updatePresetExpressionHoverDetail(acResults[idx]);
      });
      el.addEventListener('mousedown', e => {
        if (el.hasAttribute('data-observed-idx')) return;
        e.preventDefault();
        presetPersonMenuOpen = false;
        const idx = +el.dataset.idx;
        if (Number.isInteger(idx)) selectAutocomplete(idx, {manual: true});
      });
    });
    tagTooltip.querySelectorAll('[data-observed-idx]').forEach(el => {
      el.addEventListener('mousedown', e => {
        e.preventDefault();
        presetPersonMenuOpen = false;
        const idx = +el.dataset.observedIdx;
        if (Number.isInteger(idx)) selectPresetObservedCombo(idx);
      });
    });
    bindAutocompleteInfoHover(tagTooltip);
  }

  function renderAutocomplete() {
    if (!slashEntry && !autocompleteOn(acTarget)) { hideAutocomplete(); return; }
    hideTagChipInfoTooltip();
    if (presetAutocompleteMeta?.axis === 'events' || presetAutocompleteMeta?.axis === 'clothes' || presetAutocompleteMeta?.axis === 'expressions') {
      renderPresetEventAutocomplete();
      return;
    }
    const chunkMode = acResults.some(r => r._wc_type === 'chunk' || r._wc_type === 'chunk_group' || r._wc_type === 'vibe_cluster'
      || REF_AC_TYPES.has(r._wc_type));
    // `ref:` 후보만 있으면 한 줄짜리 낮은 줄(사용자 2026-11-25 - 종류 줄이 붙어도 7줄 이상이 한 화면에)
    const refMode = chunkMode && acResults.every(r => REF_AC_TYPES.has(r._wc_type));
    let html = chunkMode
      ? `<div class="chunk-ac-layout"><div class="tag-ac-list chunk-ac-list${refMode ? ' is-ref' : ''}">`
      : '<div class="tag-ac-list">';
    // 휴대폰 띠에서만 보이는 한 줄 설명(CSS) - 고른 후보(없으면 첫 후보)의 뜻. 태그 후보에만.
    const dockRow = chunkMode ? null : acResults[acSel >= 0 ? acSel : 0];
    if (dockRow && !dockRow._wc_type && dockRow.desc) {
      html = '<div class="tag-ac-dockinfo">'
        + `<span class="tag-ac-dockinfo-tag">${escHtml(dockRow.tag || '')}</span>`
        + `<span class="tag-ac-dockinfo-count">${escHtml(fmtCount(dockRow.count || 0))}</span>`
        + `<span class="tag-ac-dockinfo-desc">${escHtml(dockRow.desc)}</span></div>` + html;
    }
    const epochRow = acResults.find(r => r.epochOf);
    if (epochRow) {
      html = '<div class="tag-ac-epoch-head"><button type="button" data-lora-back>‹ 뒤로</button>'
        + `<span>${escHtml(epochRow.epochOf)}</span></div>` + html;
    }
    acResults.forEach((r, i) => {
      const sel = i === acSel ? ' selected' : '';
      const wcType = r._wc_type;
      const tagColor = wcType ? catStyle(wcType) : catStyle(r.cat);
      const prefix = REF_AC_TYPES.has(wcType) ? 'ref:' : (wcType === 'wildcard' ? '__' : (wcType === 'wildcard_master' ? '$' : (wcType === 'vibe_cluster' ? 'vibe:' : (wcType === 'chunk' || wcType === 'chunk_group' ? '$' : (wcType === 'slash' ? '/' : '')))));
      // 슬래시 선택지(slash_choice)는 접두가 없다 - 위 표에서 '' 로 떨어진다.
      const suffix = wcType === 'wildcard' ? '__' : (wcType === 'chunk_group' || wcType === 'ref_folder' ? ':' : '');
      const itemClass = (chunkMode ? ' chunk-ac-item' : '') + (r.ref_variant ? ' ref-ac-variant' : '');
      const displayTag = wcType === 'preset_path'
        ? (r.tag || r.label || r.prompt || r.value || '')
        : (wcType === 'preset_status' || wcType === 'lora_status' ? (r.desc || r.tag || '')
          // `ref:분류:` 다음의 폴더 · 그림 줄은 콜론 뒤만(서버가 label 을 준다 · 사용자 2026-11-25)
          : ((REF_AC_TYPES.has(wcType) || wcType === 'lora_keyword') && r.label ? r.label : prefix + r.tag + suffix));
      const metaText = wcType === 'chunk'
        ? (r.group || '')
        : (wcType === 'lora_status' ? '' : (wcType ? (r.desc || '') : fmtCount(r.count)));
      const inlinePreview = wcType === 'chunk_group' ? (r.preview || '') : '';
      const hoverTitle = wcType === 'preset_status' ? (r.tag || '') : displayTag;
      html += `<div class="tag-ac-item${itemClass}${sel}${r._rowClass || ''}" data-idx="${i}"${autocompleteInfoAttrs(r, hoverTitle)}>` +
        `<span class="tag-ac-tag"${tagColor}>${escHtml(displayTag)}</span>` +
        `<span class="tag-ac-group">${escHtml(r.group || '')}</span>` +
        `<span class="tag-ac-count">${escHtml(metaText)}${r.epochs ? loraEpochChip(r) : ''}</span>` +
        (chunkMode && inlinePreview ? `<span class="chunk-ac-inline-preview">${escHtml(inlinePreview)}</span>` : '') +
        '</div>';
    });
    html += chunkMode
      ? `</div><div class="chunk-ac-preview">${chunkPreviewHtml(acResults[Math.max(0, acSel)] || acResults[0])}</div></div>`
      : '</div>';
    if (epochRow || acResults.some(r => r.epochs)) {
      html += `<div class="tag-ac-epoch-foot">${epochRow ? 'Enter 넣기 · ← 뒤로' : 'Enter 마지막 에폭 · → 에폭 고르기'}</div>`;
    }
    const moreQuery = String(lastAcQuery || '').replace(/^(?:artist:|character:|copyright:|@)\s*/i, '').trim();
    const showMore = typeof openTagSearch === 'function' && moreQuery
      && !isAutocompleteControlQuery(lastAcQuery, true)
      && !String(lastAcQuery).startsWith('/') && !acResults.some(r => r._wc_type);
    if (showMore) html += '<div class="tag-ac-footer"><button type="button" class="search-more-btn" data-ac-more title="Tag Search에서 ALL 검색">더보기+</button></div>';
    // 같은 후보를 다시 그릴 때(마우스를 올려 고르는 줄만 바뀜 · 화살표) 스크롤 자리를 지킨다 - 안 그러면 줄에
    // 마우스를 올리는 순간 목록이 맨 위로 튀어 아래 후보를 못 고른다(2026-11-25 ref: 후보 22장).
    const prevList = tagTooltip.querySelector('.tag-ac-list');
    const keepScroll = prevList && renderedAcResults === acResults ? prevList.scrollTop : 0;
    renderedAcResults = acResults;
    tagTooltip.innerHTML = html;
    const listEl = tagTooltip.querySelector('.tag-ac-list');
    if (listEl && keepScroll) listEl.scrollTop = keepScroll;
    const selEl = listEl?.querySelector('.tag-ac-item.selected');
    if (listEl && selEl && listEl.scrollHeight > listEl.clientHeight) {
      const top = selEl.getBoundingClientRect().top - listEl.getBoundingClientRect().top + listEl.scrollTop;
      if (top < listEl.scrollTop) listEl.scrollTop = top;
      else if (top + selEl.offsetHeight > listEl.scrollTop + listEl.clientHeight) {
        listEl.scrollTop = top + selEl.offsetHeight - listEl.clientHeight;
      }
    }
    const more = tagTooltip.querySelector('[data-ac-more]');
    if (more) {
      more.addEventListener('mousedown', e => e.preventDefault());
      more.addEventListener('click', () => {
        hideAutocomplete();
        void openTagSearch(moreQuery);
      });
    }
    const back = tagTooltip.querySelector('[data-lora-back]');
    if (back) {
      back.addEventListener('mousedown', e => e.preventDefault());         // 입력 칸의 포커스를 지킨다
      back.addEventListener('click', () => closeLoraEpochs());
    }
    tagTooltip.querySelectorAll('[data-lora-epochs]').forEach(chip => chip.addEventListener('mousedown', e => {
      e.preventDefault();
      e.stopPropagation();                                                 // 줄을 고르는 것(마지막 에폭 넣기)이 아니다
      openLoraEpochs(Number(chip.dataset.loraEpochs));
    }));
    tagTooltip.classList.add('open', 'ac-mode');
    tagTooltip.classList.remove('preset-event-mode', 'preset-event-observed-mode', 'preset-event-staged-mode', 'preset-event-expression-mode');
    tagTooltip.classList.toggle('chunk-ac-mode', chunkMode);
    syncTooltipSide();
    positionTagTooltip();
    tagTooltip.querySelectorAll('.tag-ac-item').forEach(el => {
      if (el.dataset.tooltipDesc) {
        el.addEventListener('mouseenter', () => showTagChipInfoTooltip(el));
        el.addEventListener('mousemove', () => positionTagChipInfoTooltip(el));
        el.addEventListener('mouseleave', hideTagChipInfoTooltip);
      }
      el.addEventListener('mouseenter', () => {
        if (!chunkMode) return;
        const idx = +el.dataset.idx;
        if (Number.isInteger(idx) && idx !== acSel) {
          acSel = idx;
          renderAutocomplete();
        }
      });
      el.addEventListener('mousedown', e => {
        e.preventDefault();
        selectAutocomplete(+el.dataset.idx, {manual: true});
      });
    });
  }

  function loraEpochChip(row) {
    const {count, last} = row.epochs;
    return `<span class="tag-ac-epochs" data-lora-epochs="${acResults.indexOf(row)}" title="에폭을 고릅니다.">${
      last ? `e${last}` : '마지막'} · ${count}개 ›</span>`;
  }

  function canSelectAutocomplete(row, {manual = false} = {}) {
    return canSelectAutocompleteRow(row, {manual});
  }

  function firstDefaultAutocompleteIndex(rows = acResults) {
    // `explicitSelect` 칸(bindTagAssist)은 첫 줄을 미리 고르지 않는다 - 그러면 Enter 가 사람이 안 고른 후보를 넣고 칸의 Enter
    // (검색)를 삼켰다(사용자 제보 2026-10-18 · Sequence 포함/제외 칸). 친 낱말과 **정확히 같은** 후보만 미리 고른다 - 그 Enter 는
    // 어차피 그 낱말이다(아티스트 검색 칸 artistSearchPanel 과 같은 규칙).
    if (acTarget && acTarget._acExplicitSelect) {
      const norm = text => String(text || '').replace(/_/g, ' ').trim().toLowerCase();
      const typed = norm(getActiveTokenInfo(acTarget)?.stripped);
      if (!typed) return -1;
      return rows.findIndex(row => canSelectAutocompleteRow(row) && norm(row.tag) === typed);
    }
    return firstDefaultAutocompleteIndexForRows(rows);
  }

  function moveAutocompleteSelection(delta) {
    if (!acResults.length) {
      acSel = -1;
      return;
    }
    const direction = delta >= 0 ? 1 : -1;
    let index = acSel;
    for (let step = 0; step < acResults.length; step++) {
      index += direction;
      if (index < 0 || index >= acResults.length) {
        acSel = -1;
        return;
      }
      if (canSelectAutocomplete(acResults[index])) {
        acSel = index;
        return;
      }
    }
    acSel = -1;
  }

  function selectAutocomplete(idx, options = {}) {
    const r = acResults[idx];
    if (!r) return;
    if (!canSelectAutocomplete(r, options)) return;
    const target = acTarget || promptEdit;
    if (isImeComposing(target)) return;
    if (r._wc_type === 'slash' || r._wc_type === 'slash_choice' || r._wc_type === 'slash_arg') { runSlashCommand(r); return; }
    if (r._wc_type === 'lora_open' || r._wc_type === 'lora_keyword') {
      const opening = r._wc_type === 'lora_open';
      const token = loraTokenAt(target.value, target.selectionStart);
      // 후보를 띄운 뒤 글 · 목록 · 모드가 바뀌었을 수 있다 - 지금 것으로 다시 본다
      const words = readLoraWords();
      const row = !words || !token || `<lora:${token.query}` !== lastAcQuery ? null
        : opening ? r : loraRows(token.query, words).find(item => item.tag === r.tag);
      if (row && token.stage === (opening ? 1 : 2)) {
        const raw = target.value.slice(token.start, token.end);
        swapToken(target, {raw, stripped: raw, start: token.start, end: token.end, coreStart: 0, coreEnd: raw.length},
          opening ? '<lora:' : loraInsertion(token, row));
      }
      hideAutocomplete();
      const dismissed = acDismissSeq;
      if (opening) window.setTimeout(() => {      // 그사이 칸을 닫았거나 다른 칸으로 갔으면 열지 않는다
        if (dismissed === acDismissSeq && document.activeElement === target) scheduleAutocomplete({force: true, target});
      }, 0);
      return;
    }
    const info = getActiveTokenInfo(target);
    if (!info) return;
    let newTag = r.tag;
    if (r._wc_type === 'wildcard_master') {
      // 종속 1단계: master 선택 → __$master: 삽입 후 2단계(slave) 자동완성 트리거
      swapToken(target, info, `__$${r.tag}:`);
      window.setTimeout(() => scheduleAutocomplete({force: true, target}), 0);
      return;
    }
    if (r._wc_type === 'wildcard') {
      const spec = wildcardAutocompleteSpec(info.stripped);
      if (spec.kind === 'dep_slave') newTag = `__$${spec.master}:${r.tag}__`;
      else if (spec.kind === 'seq') newTag = `__*${r.tag}__`;
      else newTag = `__${r.tag}__`;
      swapToken(target, info, newTag);
      hideAutocomplete();
      return;
    }
    if (r._wc_type === 'chunk_group') {
      const groupToken = r.value || `$${r.tag}:`;
      swapToken(target, info, groupToken);
      acMode = true;
      acResults = [];
      acSel = -1;
      tagTooltip.innerHTML = '<div class="chunk-ac-loading">Loading chunk items...</div>';
      tagTooltip.classList.add('open', 'ac-mode', 'chunk-ac-mode');
      syncTooltipSide();
      positionTagTooltip();
      requestChunkAutocomplete(groupToken);
      return;
    }
    if (r._wc_type === 'chunk') {
      swapToken(target, info, r.value || '');
      hideAutocomplete();
      return;
    }

    if (r._wc_type === 'vibe_cluster') {
      swapToken(target, info, r.value || `vibe:${r.tag}`);
      hideAutocomplete();
      return;
    }
    // `ref:` 후보는 친 글 **전체**를 갈아 끼운다 - 가중치처럼 보여 걷힌 꼬리(`ref:캐릭터:86` 의 `:86` · 강도)가
    // 뒤에 남아 `ref:캐릭터:86d60a62:86` 이 되지 않게(질의도 원문으로 묻는다 · Codex 리뷰 #12).
    const refInfo = /^ref:/i.test(String(info.raw || '').trim())
      ? {...info, coreStart: 0, coreEnd: String(info.raw).length} : info;
    if (r._wc_type === 'ref_folder') {
      // 분류를 고르면 `ref:분류:` 까지 넣고 그 분류의 폴더 · 그림을 이어서 띄운다
      swapToken(target, refInfo, r.value || `ref:${r.tag}:`);
      window.setTimeout(() => scheduleAutocomplete({force: true, target}), 0);
      return;
    }
    if (r._wc_type === 'ref_wild' || r._wc_type === 'ref_item') {
      swapToken(target, refInfo, r.value || `ref:${r.tag}`);
      hideAutocomplete();
      return;
    }
    if (r._wc_type === 'preset_status') {
      return;
    }
    if (r._wc_type === 'preset_path') {
      const presetToken = r.axis === 'clothes' && r.clothesTokenValue
        ? r.clothesTokenValue
        : (r.value || `preset:${r.tag}`);
      swapToken(target, info, presetToken);
      if (r.final) {
        hideAutocomplete();
        return;
      }
      acMode = true;
      acResults = [];
      acSel = -1;
      tagTooltip.innerHTML = '<div class="chunk-ac-loading">Loading preset items...</div>';
      tagTooltip.classList.add('open', 'ac-mode');
      tagTooltip.classList.remove('chunk-ac-mode');
      positionTagTooltip();
      requestPresetAutocomplete(presetToken);
      return;
    }
    if (getMode() !== 'NAI') {
      newTag = newTag.replace(/\(/g, '\\(').replace(/\)/g, '\\)');
    }
    const sLower = info.stripped.toLowerCase();
    // `@이름` (작가 검색)일 때만 `@` 를 되붙인다 - `@ @` 로 찾은 기호 태그에 붙이면 엉뚱한 작가가 된다(2026-11-30)
    if (sLower.startsWith('@') && /[\p{L}\p{N}]/u.test(sLower.slice(1)) && !newTag.startsWith('@')) {
      newTag = '@' + newTag;
    } else {
      for (const pfx of ['artist:', 'character:', 'copyright:']) {
        if (sLower.startsWith(pfx) && !newTag.toLowerCase().startsWith(pfx)) {
          newTag = pfx + newTag;
          break;
        }
      }
    }
    swapToken(target, info, newTag);
    hideAutocomplete();
    lastLookupTag = newTag;
    lastLookupTarget = target;
    sendWs(tagLookupRequest(r.tag, target));
  }

  function selectPresetObservedCombo(idx) {
    const r = presetEventSecondaryResults[idx];
    if (!r || r.disabled) return;
    const target = acTarget || promptEdit;
    if (isImeComposing(target)) return;
    const info = getActiveTokenInfo(target);
    if (!info) return;
    if (r._wc_type !== 'preset_path') return;
    const presetToken = r.value || `preset:${r.tag}`;
    swapToken(target, info, presetToken);
    if (r.final) {
      hideAutocomplete();
      return;
    }
    acMode = true;
    acResults = [];
    acSel = -1;
    presetEventSecondaryResults = [];
    tagTooltip.innerHTML = '<div class="chunk-ac-loading">Loading preset items...</div>';
    tagTooltip.classList.add('open', 'ac-mode');
    tagTooltip.classList.remove('chunk-ac-mode');
    positionTagTooltip();
    requestPresetAutocomplete(presetToken);
  }

  function swapToken(textarea, tokenInfo, newTag) {
    const text = textarea.value;
    const _st = textarea.scrollTop, _sl = textarea.scrollLeft; // value 재대입 scrollTop=0 리셋 → 복원
    const raw = tokenInfo.raw;
    const stripped = tokenInfo.stripped;
    let prefix = '', suffix = '';
    if (Number.isInteger(tokenInfo.coreStart) && Number.isInteger(tokenInfo.coreEnd)) {
      // 잰 태그 자리 그대로(tokenCoreSpan) - 질의가 이스케이프(`\(`)를 풀어 글자가 달라도 앞뒤 장식이 산다
      prefix = raw.substring(0, tokenInfo.coreStart);
      suffix = raw.substring(tokenInfo.coreEnd);
    } else {
      const idx = raw.toLowerCase().indexOf(stripped.toLowerCase());
      if (idx >= 0) {
        prefix = raw.substring(0, idx);
        suffix = raw.substring(idx + stripped.length);
      }
    }
    const replacement = prefix + newTag + suffix;
    textarea.value = text.substring(0, tokenInfo.start) + replacement + text.substring(tokenInfo.end);
    const newPos = tokenInfo.start + replacement.length;
    textarea.selectionStart = textarea.selectionEnd = newPos;
    // 스크롤 복원은 focus() 뒤에 — 미포커스 상태(preset/클릭 경로)에서 focus()가 캐럿으로
    // 재스크롤하면 복원이 무효화되고, 이어진 onPromptEdit이 잘못된 스크롤로 오버레이를
    // 동기화한다(Codex 적대리뷰). preventScroll로 focus 자체의 스크롤도 막는다.
    textarea.focus({ preventScroll: true });
    textarea.scrollTop = _st; textarea.scrollLeft = _sl; // 긴 프롬프트 스크롤 점프 방지
    if (textarea === promptEdit) onPromptEdit();
    else fireModuleOninput(textarea);
  }

  function hideAutocomplete() {
    if (!tagLookupReadOnly) cancelTagLookup();
    acMode = false;
    acResults = [];
    acSel = -1;
    lastAcQuery = '';
    lastTranslationRequestQuery = '';
    lastTranslationRequestId = '';
    visibleTranslatedAutocompleteQuery = '';
    presetAutocompleteMeta = null;
    presetPersonMenuOpen = false;
    presetEventSourceResults = [];
    presetEventSecondarySourceResults = [];
    presetEventSecondaryResults = [];
    presetEventSearch = '';
    presetInlineSearchRequestId += 1;
    window.clearTimeout(acTimer);
    window.clearTimeout(presetInlineSearchTimer);
    stopAutocompletePendingRetry();
    clearAutocompleteTranslationTimer();
    hideTagChipInfoTooltip();
    tagTooltip.classList.remove('open', 'ac-mode', 'chunk-ac-mode', 'preset-event-mode', 'preset-event-observed-mode', 'preset-event-staged-mode', 'preset-event-expression-mode');
    clearAutocompletePositionStyles();
  }

  // 슬래시 인라인 엔트리(사용자 지정 2026-09-13). 메인 프롬프트에서 토큰 첫머리에 `/` 를 치면 그 글자를
  // **textarea 에 넣지 않고** 캐럿 자리에 입력칸을 띄운다 - 사용자는 치던 자리에서 그대로 명령을 친다.
  // 아래에는 자동완성 팝업이 명령 목록을 그린다(같은 캐럿 기준으로 자리를 잡으니 엔트리 바로 밑이다).
  // 고르면 엔트리가 닫히고 결과만 캐럿에 들어간다 - 명령은 메인 프롬프트에 한 글자도 안 들어간다.
  // (붙여넣기·옛 저장본으로 남은 `/명령` 은 경고색 + 백엔드 `_strip_slash_commands` 가 안전망.)
  //
  // ⚠️ 토큰 첫머리 `/` 로 시작하는 태그는 없다(2026-09-13 실측: 사전 33,895 · e621 5,450 · danbooru 카운트
  //    158,800 · 이벤트 맵 어휘 100,537 전부 0건). `/` 를 **품는** 태그(`fate/stay night`·`\m/`)는 토큰 안이라
  //    안 걸린다.
  const SEQUENCE_SKELETON = ':begin,\n:seq1 text,\n:seq2 text,\n:end';
  // 명령 하나 = {name, aliases?, desc, insert?(→ 캐럿에 넣을 글) | run?() | choices?() → [{label, desc?, current?, run()}]}
  // instant: true = 이름을 다 치는 순간 Enter 없이 곧바로 실행한다(`/의상` 등 미니 프리셋 창 - 사용자 11-20 "완성되면 즉시 UI Draw").
  // choice.run() 이 {next: [...]} 를 돌려주면 엔트리는 **안 닫히고** 그 목록으로 이어진다(해상도 Preset ▸).
  const BUILTIN_SLASH_COMMANDS = [
    {name: 'seq', desc: '시퀀스 뼈대 삽입 (:begin / :seq1 / :seq2 / :end)', insert: () => SEQUENCE_SKELETON},
  ];
  function allSlashCommands() {
    let injected = [];
    try { injected = typeof getSlashCommands === 'function' ? (getSlashCommands() || []) : []; }
    catch (error) { console.warn('slash command registry failed', error); }
    return [...BUILTIN_SLASH_COMMANDS, ...injected.filter(c => c && c.name)];
  }
  let slashEntry = null;        // {el, input, label, textarea, caret, valueAtOpen, stage} - 열려 있을 때만
  function isTokenStart(text, caret) {
    return /(^|[,\n])[ \t]*$/.test(String(text || '').slice(0, caret));
  }
  function slashRows(query) {
    const q = String(query || '').trim().toLowerCase();
    const stage = slashEntry?.stage;
    if (stage && stage.arg) {
      // 값을 받는 명령(/step 23 …): 목록 대신 "이 값으로 적용" 한 줄. Enter 가 입력칸의 값을 읽는다.
      const raw = String(query || '').trim();
      return [{tag: raw ? `${stage.cmd.name} ${raw}` : `${stage.cmd.name} …`, _wc_type: 'slash_arg', group: raw ? '↵ 적용' : '값 입력',
        desc: stage.arg.hint || '', cat: ''}];
    }
    if (stage) {
      return (stage.choices || [])
        .filter(c => !q || String(c.label || '').toLowerCase().includes(q) || String(c.search || '').toLowerCase().includes(q))
        .map(c => ({
          tag: String(c.label || ''), _wc_type: 'slash_choice', cat: '', _choice: c,
          // 토글 줄은 ON/OFF 를 **배경색**으로 말한다(사용자 지정) - 글로 또 말하지 않는다.
          group: c.toggle ? (c.current ? 'ON' : 'OFF') : (c.current ? '✓ 현재' : ''),
          desc: c.desc || '',
          _rowClass: c.toggle ? (c.current ? ' slash-on' : ' slash-off') : '',
        }));
    }
    // `step 23` 처럼 값을 이어 쳤으면 **첫 낱말**로만 명령을 찾는다(값은 실행 때 읽는다).
    const head = q.split(/\s+/)[0] || '';
    return allSlashCommands()
      .filter(c => !head || c.name.startsWith(head) || (c.aliases || []).some(a => String(a).startsWith(head)))
      .map(c => ({tag: c.name, _wc_type: 'slash', group: '명령', desc: c.desc || '', cat: '', _cmd: c}));
  }
  /** 엔트리 입력에서 명령 이름 뒤의 값(`step 23` → `23`). 없으면 ''. */
  function slashArgText(input) {
    const parts = String(input || '').trim().split(/\s+/);
    return parts.length > 1 ? parts.slice(1).join(' ') : '';
  }
  function runSlashArg(cmd, raw) {
    const arg = cmd.arg || {};
    const text = String(raw || '').trim();
    if (!text) { showToast?.(`/${cmd.name} 에는 값이 필요합니다`, 'error'); return false; }
    if (arg.type === 'text' && typeof arg.apply === 'function') {
      // 선택지가 연 글 단계(예: 새 프리셋 이름). apply 가 문자열을 돌려주면 그것이 거절 사유다.
      let problem = null;
      try { problem = arg.apply(text); } catch (error) { problem = error?.message || String(error); }
      if (problem) { showToast?.(String(problem), 'error'); return false; }
      return true;
    }
    let value = text;
    if (arg.type === 'number') {
      value = Number(text);
      if (!Number.isFinite(value)) { showToast?.(`/${cmd.name}: 숫자가 아닙니다 — ${text}`, 'error'); return false; }
      if (arg.integer) value = Math.round(value);
      if (typeof arg.min === 'number' && value < arg.min) { showToast?.(`/${cmd.name}: 최소 ${arg.min}`, 'error'); return false; }
      if (typeof arg.max === 'number' && value > arg.max) { showToast?.(`/${cmd.name}: 최대 ${arg.max}`, 'error'); return false; }
    }
    try { cmd.run(value); } catch (error) { showToast?.(`명령 실패 — ${error?.message || error}`, 'error'); return false; }
    return true;
  }
  function renderSlashList(query) {
    acResults = slashRows(query);
    acSel = acResults.length ? 0 : -1;
    acMode = true;
    if (!acResults.length) {
      tagTooltip.innerHTML = '<div class="chunk-ac-loading">맞는 항목이 없습니다 (Esc 로 닫기)</div>';
      tagTooltip.classList.add('open', 'ac-mode');
      tagTooltip.classList.remove('chunk-ac-mode');
      positionTagTooltip();
      hideSlashDetail();
      afterSlashRender();          // 칩 바는 남긴다 - 빈 갈래에서 다른 갈래로 돌아가야 한다
      return;
    }
    renderAutocomplete();
    afterSlashRender();
  }
  /** 토글 뒤: 목록을 다시 만들어 같은 검색어·같은 줄로 다시 그린다 - 창은 그대로. */
  function refreshSlashStage() {
    const open = slashEntry;
    if (!open || !open.stage) return;
    const stage = open.stage;
    if (typeof stage.refresh === 'function') {
      try { stage.choices = stage.refresh(stage.filters?.active) || []; } catch (_error) { /* 옛 목록 그대로 */ }
    }
    const keepSel = acSel;
    renderSlashList(open.input.value);
    if (keepSel >= 0 && keepSel < acResults.length) { acSel = keepSel; renderAutocomplete(); afterSlashRender(); }
  }
  // ── 갈래 칩 · 상세 패널(/preset) ────────────────────────────────────────────
  //
  // 목록 위 칩: stage.filters = {groups:[{key,label}], active}. 누르면 refresh(active) 로 다시 만든다.
  // 상세: 고르는 줄에 c.detail() 이 있으면 오른쪽에 PREFIX/POSTFIX/MAIN/NEGATIVE + 썸네일을 띄운다 -
  // PE 프리셋 화면의 미리보기와 같은 사양(사용자 지정). 값은 캐시한다.
  let slashDetailEl = null;
  const slashDetailCache = new Map();
  let slashDetailSeq = 0;
  function afterSlashRender() {
    const open = slashEntry;
    if (!open || !open.stage) return;
    const stage = open.stage;
    const listEl = tagTooltip.querySelector('.tag-ac-list') || tagTooltip.firstElementChild;
    if (stage.filters && Array.isArray(stage.filters.groups) && listEl && !tagTooltip.querySelector('.slash-filterbar')) {
      const bar = document.createElement('div');
      bar.className = 'slash-filterbar';
      stage.filters.groups.forEach(g => {
        if (!g || !g.key) return;
        const b = document.createElement('button');
        b.type = 'button';
        b.className = 'slash-filter-btn' + (String(g.key) === String(stage.filters.active || '') ? ' is-active' : '');
        b.textContent = String(g.label || g.key);
        b.addEventListener('mousedown', e => { e.preventDefault(); e.stopPropagation(); });
        b.addEventListener('click', e => {
          e.preventDefault(); e.stopPropagation();
          // 같은 칩을 다시 누르면 기본(현재 갈래)으로 돌아간다.
          stage.filters.active = String(g.key) === String(stage.filters.active || '') ? '' : String(g.key);
          acSel = 0;
          refreshSlashStage();
          open.input.focus();
        });
        bar.appendChild(b);
      });
      listEl.parentNode.insertBefore(bar, listEl);
    }
    // 마우스가 올라간 줄도 '고르는 줄'이다 - 상세가 따라간다.
    tagTooltip.querySelectorAll('.tag-ac-item').forEach(el => {
      el.addEventListener('mouseenter', () => {
        const idx = +el.dataset.idx;
        if (Number.isInteger(idx) && idx !== acSel) { acSel = idx; renderAutocomplete(); afterSlashRender(); }
      });
    });
    updateSlashDetail();
  }
  function hideSlashDetail() {
    if (slashDetailEl) { slashDetailEl.remove(); slashDetailEl = null; }
  }
  function updateSlashDetail() {
    const row = acResults[acSel];
    const choice = row?._choice;
    if (!slashEntry || !choice || typeof choice.detail !== 'function') { hideSlashDetail(); return; }
    if (!slashDetailEl) {
      slashDetailEl = document.createElement('div');
      slashDetailEl.className = 'slash-detail';
      document.body.appendChild(slashDetailEl);
    }
    const key = String(choice.label || '');
    const mine = ++slashDetailSeq;
    const paint = (data) => {
      if (mine !== slashDetailSeq || !slashDetailEl) return;
      const f = data?.fields || {};
      const block = (title, text) => `<div class="slash-detail-label">${escHtml(title)}</div>` +
        `<div class="slash-detail-text${text ? '' : ' is-empty'}">${escHtml(text || '저장된 값 없음')}</div>`;
      slashDetailEl.innerHTML = `<div class="slash-detail-head"><b>${escHtml(key)}</b>` +
        (data?.thumbnail ? `<img class="slash-detail-thumb" src="${escHtml(data.thumbnail)}" alt="">` : '') + '</div>' +
        block('PREFIX', f.prefix) + block('POSTFIX', f.postfix) + block('MAIN', f.main) + block('NEGATIVE', f.negative);
      positionSlashDetail();
    };
    if (slashDetailCache.has(key)) { paint(slashDetailCache.get(key)); return; }
    slashDetailEl.innerHTML = `<div class="slash-detail-head"><b>${escHtml(key)}</b></div><div class="slash-detail-text is-empty">불러오는 중…</div>`;
    positionSlashDetail();
    Promise.resolve().then(() => choice.detail()).then(data => {
      slashDetailCache.set(key, data || {});
      paint(data || {});
    }).catch(() => paint({}));
  }
  function positionSlashDetail() {
    if (!slashDetailEl) return;
    const tip = tagTooltip.getBoundingClientRect();
    const box = slashDetailEl.getBoundingClientRect();
    const vw = window.innerWidth, vh = window.innerHeight;
    let left = tip.right + 8;
    if (left + box.width > vw - 8) left = Math.max(8, tip.left - box.width - 8);
    let top = tip.top;
    if (top + box.height > vh - 8) top = Math.max(8, vh - box.height - 8);
    slashDetailEl.style.left = `${Math.round(left)}px`;
    slashDetailEl.style.top = `${Math.round(top)}px`;
  }
  function setSlashStage(stage) {
    if (!slashEntry) return;
    slashEntry.stage = stage;
    slashEntry.label.textContent = stage ? `/${stage.cmd.name} ›` : '/';
    slashEntry.input.value = '';
    slashEntry.input.placeholder = stage ? (stage.arg ? (stage.arg.hint || '값') : '고르기') : '명령';
    renderSlashList('');
  }
  /** @param {{command?: string}} [options] `command` 를 주면 그 명령의 **선택지 단계로 바로**
   *  들어간다(이벤트 맵의 [PE설정] 이 `/pe` 를 이렇게 연다). 목록을 베껴 그리지 않는 것이
   *  요점이다 - ON/OFF 상태가 두 곳이 되면 반드시 어긋난다. */
  function openSlashEntry(textarea, caret, options = {}) {
    closeSlashEntry({restoreFocus: false});
    cancelTagLookup();
    acTarget = textarea;
    const point = getInputCaretPoint(textarea);
    const rect = textarea.getBoundingClientRect();
    const lineHeight = parseFloat(window.getComputedStyle(textarea).lineHeight) || 18;
    const el = document.createElement('div');
    el.className = 'slash-entry';
    el.innerHTML = '<span class="slash-entry-mark">/</span>' +
      '<input class="slash-entry-input" type="text" autocomplete="off" autocapitalize="off" spellcheck="false" placeholder="명령">';
    const label = el.querySelector('.slash-entry-mark');
    el.style.left = `${Math.round(point?.left ?? rect.left)}px`;
    el.style.top = `${Math.round(point?.top ?? rect.top)}px`;
    el.style.height = `${Math.round(lineHeight)}px`;
    document.body.appendChild(el);
    const input = el.querySelector('input');
    slashEntry = {el, input, label, textarea, caret, valueAtOpen: String(textarea.value || ''), stage: null};
    input.addEventListener('input', () => { if (!runInstantSlash(input.value)) renderSlashList(input.value); });
    input.addEventListener('keydown', onSlashEntryKey);
    input.focus();
    renderSlashList('');
    const want = String(options.command || '').trim();
    if (want) {
      const cmd = allSlashCommands().find(c => String(c?.name || '') === want);
      if (cmd) { label.textContent = `/${want} ›`; runSlashCommand({_wc_type: 'slash', _cmd: cmd}); }
    }
  }

  /** 이름을 다 친 명령이 instant 면 곧바로 실행한다(명령 고르기 단계에서만 · 뒤에 공백 없이 이름과 똑같을 때). */
  function runInstantSlash(value) {
    const open = slashEntry;
    if (!open || open.stage) return false;
    const typed = String(value || '').toLowerCase();
    const cmd = typed ? allSlashCommands().find(c => c.instant && String(c.name || '').toLowerCase() === typed) : null;
    if (!cmd) return false;
    // 한글 이름(`/의상`)은 마지막 글자가 아직 조합 중이다 - 먼저 놓아 조합을 이 칸에서 끝낸다(새 창의 칸으로 새지 않게).
    try { open.input.blur(); } catch (_) {}
    runSlashCommand({_wc_type: 'slash', _cmd: cmd});
    return true;
  }

  /** 밖에서 명령 하나를 곧장 여는 길(이벤트 맵 [PE설정]).
   *  ⚠️ 캐럿 자리는 **엔트리를 띄울 좌표**로만 쓴다 - `/pe` 는 글을 안 넣는다. */
  function openSlashCommandByName(name, textarea = null) {
    const host = textarea || promptEdit;
    if (!host) return false;
    const caret = Number.isInteger(host.selectionStart) ? host.selectionStart : (host.value || '').length;
    openSlashEntry(host, caret, {command: name});
    return true;
  }
  function onSlashEntryKey(e) {
    if (!slashEntry) return;
    if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); closeSlashEntry({restoreFocus: true}); return; }
    if (e.key === 'Backspace' && !slashEntry.input.value) {
      e.preventDefault();
      if (slashEntry.stage) setSlashStage(null); else closeSlashEntry({restoreFocus: true});
      return;
    }
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      if (acResults.length) { moveAutocompleteSelection(e.key === 'ArrowDown' ? 1 : -1); renderAutocomplete(); afterSlashRender(); }
      return;
    }
    if (e.key === 'Enter' || e.key === 'Tab') {
      e.stopPropagation();   // Ctrl+Enter 가 명령 실행과 함께 Generate 를 누르던 것
      // 한글 조합 중의 Enter 는 글자를 확정하는 키다 - 막지 않고(확정이 끊긴다) 명령은 확정 뒤의 Enter 로
      // (`/assist 창가의 소녀` 를 치고 Enter 하면 조합 Enter 와 확정 뒤 Enter 가 둘 다 와 명령이 두 번 돌 수 있었다)
      if (e.isComposing || e.keyCode === 229) return;
      e.preventDefault();
      const row = acResults[acSel] || acResults[0];
      if (row) runSlashCommand(row); else closeSlashEntry({restoreFocus: true});
    }
  }
  /** 작은 임시 편집창. editor = {title, get() → 글, set(글)}. Ctrl+Enter 저장 · Esc 취소.
   *  엔트리와 같은 자리(캐럿)에 뜨고, 저장/취소 뒤 textarea 캐럿으로 돌아간다. */
  function openSlashEditor(open, editor) {
    const {textarea, caret} = open;
    const left = open.el.style.left, top = open.el.style.top;
    closeSlashEntry({restoreFocus: false});
    const box = document.createElement('div');
    box.className = 'slash-editor';
    box.style.left = left;
    box.style.top = top;
    box.innerHTML = `<div class="slash-editor-head"><span class="slash-editor-title"></span>` +
      `<span class="slash-editor-hint">Ctrl+Enter 저장 · Esc 취소</span></div>` +
      `<textarea class="slash-editor-text" rows="4" spellcheck="false"></textarea>`;
    box.querySelector('.slash-editor-title').textContent = String(editor.title || '');
    const text = box.querySelector('textarea');
    let value = '';
    try { value = String(editor.get() || ''); } catch (_error) { value = ''; }
    text.value = value;
    document.body.appendChild(box);
    // 화면 밖으로 나가면 안쪽으로 당긴다
    const rect = box.getBoundingClientRect();
    const vw = window.innerWidth, vh = window.innerHeight;
    if (rect.right > vw - 8) box.style.left = `${Math.max(8, vw - rect.width - 8)}px`;
    if (rect.bottom > vh - 8) box.style.top = `${Math.max(8, vh - rect.height - 8)}px`;
    const done = (save) => {
      if (!box.isConnected) return;
      if (save) { try { editor.set(text.value); } catch (error) { showToast?.(`저장 실패 — ${error?.message || error}`, 'error'); } }
      box.remove();
      document.removeEventListener('mousedown', outside, true);
      textarea.focus({preventScroll: true});
      textarea.setSelectionRange(caret, caret);
    };
    const outside = (e) => { if (!box.contains(e.target)) done(false); };
    text.addEventListener('keydown', e => {
      // ⚠️ 글로벌 단축키는 document 의 **버블** 단계에 붙어 있다 - 전파를 끊지 않으면
      //    Ctrl+Enter 가 저장과 **동시에 Generate** 를 눌렀다(사용자 제보 2026-09-13).
      if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); done(false); return; }
      if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) { e.preventDefault(); e.stopPropagation(); done(true); }
    });
    document.addEventListener('mousedown', outside, true);
    text.focus();
    text.setSelectionRange(text.value.length, text.value.length);
  }
  function closeSlashEntry({restoreFocus = true} = {}) {
    const open = slashEntry;
    if (!open) return;
    slashEntry = null;
    open.el.remove();
    hideSlashDetail();
    hideAutocomplete();
    if (restoreFocus) {
      open.textarea.focus({preventScroll: true});
      open.textarea.setSelectionRange(open.caret, open.caret);
    }
  }
  function runSlashCommand(row) {
    const open = slashEntry;
    if (!open) return;
    if (row._wc_type === 'slash_arg') {
      const cmd = open.stage?.cmd;
      // ⚠️ 선택지가 연 글 단계(ask)는 arg 가 stage 에 있다 - 명령의 arg 를 보면 undefined 다.
      const spec = cmd ? {...cmd, arg: open.stage?.arg || cmd.arg} : null;
      if (spec && runSlashArg(spec, open.input.value)) closeSlashEntry({restoreFocus: true});
      else open.input.focus();
      return;
    }
    if (row._wc_type === 'slash_choice') {
      const choice = row._choice;
      let result = null;
      try { result = typeof choice?.run === 'function' ? choice.run() : null; }
      catch (error) { showToast?.(`명령 실패 — ${error?.message || error}`, 'error'); }
      if (result && result.stay) {
        // 토글 - 창은 그대로, 상태만 다시 그린다(사용자 지정: 닫히지 않게 · 토스트 없이).
        refreshSlashStage();
        open.input.focus();
        return;
      }
      if (result && result.ask) {
        // 글을 묻는다(새 프리셋 이름). Enter 가 ask.apply(text) 를 부른다.
        setSlashStage({cmd: open.stage?.cmd || {name: ''}, choices: [],
          arg: {type: 'text', hint: result.ask.hint || '', apply: result.ask.apply}});
        open.input.focus();
        return;
      }
      if (result && result.editor) {
        // 작은 임시 편집창(prefix/postfix/autohide) - 엔트리 자리에 뜬다.
        openSlashEditor(open, result.editor);
        return;
      }
      if (result && Array.isArray(result.next)) {
        // 안 닫힌다 - 다음 목록으로 이어진다(해상도 Preset ▸ 뒤에 그 밴드의 해상도들).
        setSlashStage({cmd: open.stage?.cmd || {name: ''}, choices: result.next,
          refresh: typeof result.refresh === 'function' ? result.refresh : null});
        open.input.focus();
        return;
      }
      // ⚠️ 초점 복귀는 실행이 준 초점을 덮으면 안 된다(prefix ▸ 가 PE 칸에 초점을 준다).
      //    실행이 초점을 옮겼으면 textarea 로 되돌리지 않는다.
      const moved = document.activeElement && document.activeElement !== open.input
        && document.activeElement !== open.textarea && document.activeElement !== document.body;
      closeSlashEntry({restoreFocus: !moved});
      return;
    }
    const cmd = row._cmd;
    if (!cmd) { closeSlashEntry({restoreFocus: true}); return; }
    if (typeof cmd.popup === 'function') {
      // 작은 창(/assist · /translate, 사용자 지정 2026-10-01) - 엔트리 자리에 뜨고, 끝나면 **엔트리를 연 캐럿**에 글을 넣는다.
      // 명령 뒤에 이어 친 글(`/assist 창가의 소녀`)은 창에 채워 바로 실행한다(`/preset recom` 의 첫 검색어와 같은 버릇).
      const seed = slashArgText(open.input.value);
      const {textarea, caret, valueAtOpen} = open;
      const left = parseFloat(open.el.style.left) || 0;
      const top = parseFloat(open.el.style.top) || 0;
      closeSlashEntry({restoreFocus: false});
      const backToCaret = () => {
        textarea.focus({preventScroll: true});
        const at = slashReanchor(valueAtOpen, caret, textarea.value);
        if (at != null) textarea.setSelectionRange(at, at);
      };
      try {
        cmd.popup({left, top, seed, insert: text => insertAtSlashCaret(textarea, caret, valueAtOpen, text), cancel: backToCaret});
      } catch (error) {
        showToast?.(`명령 실패 — ${error?.message || error}`, 'error');
        backToCaret();
      }
      return;
    }
    if (cmd.arg) {
      // 값을 이어 쳤으면(`step 23`) 바로 적용, 아니면 값 단계로 들어간다.
      const raw = slashArgText(open.input.value);
      if (raw) { if (runSlashArg(cmd, raw)) closeSlashEntry({restoreFocus: true}); else open.input.focus(); return; }
      setSlashStage({cmd, choices: [], arg: cmd.arg});
      open.input.focus();
      return;
    }
    if (typeof cmd.choices === 'function') {
      // `/preset recom` 처럼 이름 뒤에 이어 친 글은 선택지 단계의 **첫 검색어**가 된다 - 빠른 자동완성.
      const seed = slashArgText(open.input.value);
      let choices = [];
      try { choices = cmd.choices() || []; }
      catch (error) { showToast?.(`명령 실패 — ${error?.message || error}`, 'error'); }
      const filters = typeof cmd.filters === 'function' ? cmd.filters() : null;
      setSlashStage({cmd, choices, filters, refresh: active => cmd.choices(active) || []});
      if (seed) { open.input.value = seed; renderSlashList(seed); }
      open.input.focus();
      return;
    }
    const {textarea} = open;
    // 열려 있는 동안 본문이 바뀌었으면(WS prompt_sync 등) 기억한 캐럿은 낡았다 - 지금 캐럿을 쓴다.
    const same = String(textarea.value || '') === open.valueAtOpen;
    const caret = same ? open.caret : Math.min(textarea.selectionStart ?? open.caret, String(textarea.value || '').length);
    closeSlashEntry({restoreFocus: true});
    if (!same) textarea.setSelectionRange(caret, caret);
    if (typeof cmd.insert === 'function') { applySlashInsert(textarea, caret, cmd); return; }
    if (typeof cmd.run === 'function') {
      try { cmd.run(); } catch (error) { showToast?.(`명령 실패 — ${error?.message || error}`, 'error'); }
    }
  }
  /** 토큰 첫머리에서 `/` 가 눌리면 가로챈다(데스크톱). 모바일 IME 는 keydown 이 229 로 와서 못 잡는다 - 아래 input 폴백. */
  function maybeOpenSlashEntryOnKey(textarea, e) {
    if (e.key !== '/' || e.ctrlKey || e.metaKey || e.altKey) return false;
    // ⚠️ `imeState` 는 bindTagAssist 의 클로저다 - 여기서는 못 본다. 조합 중 여부는 부르는 쪽이 먼저 거른다.
    if (e.isComposing || e.keyCode === 229) return false;
    const caret = textarea.selectionStart;
    if (caret == null || caret !== textarea.selectionEnd) return false;
    if (!isTokenStart(textarea.value, caret)) return false;
    e.preventDefault();
    openSlashEntry(textarea, caret);
    return true;
  }
  /** 폴백: `/` 가 이미 들어와 버렸으면(모바일) 그 한 글자를 도로 빼고 엔트리를 연다. */
  function maybeOpenSlashEntryOnInput(textarea, e) {
    if (!e || e.inputType !== 'insertText' || e.data !== '/') return false;
    const caret = textarea.selectionStart;
    if (caret == null || caret < 1 || textarea.value[caret - 1] !== '/') return false;
    if (!isTokenStart(textarea.value, caret - 1)) return false;
    textarea.setRangeText('', caret - 1, caret, 'end');
    if (textarea === promptEdit) onPromptEdit();
    openSlashEntry(textarea, caret - 1);
    return true;
  }
  /** [start, end) 를 `replacement` 로. `execCommand('insertText')` 라 네이티브 undo 한 단계.
   *  (setRangeText 는 undo 스택을 끊는다 - 안 되는 런타임에서만 폴백.) */
  function replaceRangeUndoable(textarea, start, end, replacement) {
    textarea.focus({preventScroll: true});
    textarea.setSelectionRange(start, end);
    let inserted = false;
    try {
      inserted = typeof document.execCommand === 'function'
        && document.execCommand('insertText', false, replacement);
    } catch (_error) { inserted = false; }
    if (!inserted || !String(textarea.value || '').slice(start).startsWith(replacement)) {
      textarea.setRangeText(replacement, start, end, 'end');
      textarea.dispatchEvent(new Event('input', {bubbles: true}));
    }
  }
  /** 작은 창의 결과를 엔트리를 연 캐럿 자리에(앞뒤 태그와 쉼표로 잇는다). 그 사이 글이 바뀌었으면 자리를 다시 찾는다 */
  function insertAtSlashCaret(textarea, caret, valueAtOpen, text) {
    if (!textarea || !textarea.isConnected) return false;
    const value = String(textarea.value || '');
    let at = slashReanchor(valueAtOpen, caret, value);
    if (at == null) at = Math.min(Number.isInteger(textarea.selectionStart) ? textarea.selectionStart : value.length, value.length);
    const joined = slashJoinText(value.slice(0, at), value.slice(at), text);
    if (!joined) return false;
    replaceRangeUndoable(textarea, at, at, joined);
    const end = at + joined.length - (/, $/.test(joined) ? 2 : 0);
    textarea.setSelectionRange(end, end);
    if (textarea === promptEdit) onPromptEdit();
    return true;
  }
  function applySlashInsert(textarea, caret, cmd) {
    if (cmd.name === 'seq' && /:begin\b/i.test(String(textarea.value || ''))) {
      showToast?.('이미 시퀀스(:begin)가 있습니다. 하나만 둘 수 있습니다.', 'error');
      return;
    }
    const text = String(cmd.insert(caret) || '');
    if (!text) return;
    replaceRangeUndoable(textarea, caret, caret, text);
    if (cmd.name === 'seq') {
      const firstText = caret + ':begin,\n:seq1 '.length;
      textarea.setSelectionRange(firstText, firstText + 'text'.length);
    }
    if (textarea === promptEdit) onPromptEdit();
  }

  function bindTagAssist(textarea, options = {}) {
    if (!textarea) return;
    textarea._excludeE621Autocomplete = !!options.excludeE621;
    // 사람이 고른 후보만 넣는다(↑↓ · 마우스) - Enter 는 칸의 주인에게 흘려보낸다(firstDefaultAutocompleteIndex 참조).
    textarea._acExplicitSelect = !!options.explicitSelect;
    // 검색 조건 칸 - 설정 > [태그 자동완성 끄기] 가 걸리지 않는다(autocompleteOn).
    textarea._acSearchField = !!options.searchField;
    // 자동완성·태그 정보를 떠 있는 팝업 대신 이 요소 안에 그린다(syncTooltipHost).
    textarea._tagAssistInlineHost = options.inlineHost || null;
    // 카테고리 통째로 빼기. Interactive 의 글로벌 태그 칸이 캐릭터·아티스트를
    // 뺀다 — 그 자리는 그림 전체에 걸리는 태그용이고, 인물과 작가는 캐릭터
    // 슬롯이 맡는다. 값은 백엔드의 `_cat`(artist/character/copyright/e621…).
    textarea._excludeAutocompleteCats = Array.isArray(options.excludeCats)
      ? options.excludeCats.map(c => String(c).toLowerCase()) : null;
    const imeState = {
      composing: false,
      active: false,
      baseValue: '',
      start: 0,
      end: 0,
      data: '',
      stableTimer: null,
      settleTimer: null,
    };
    imeStates.set(textarea, imeState);
    const allowChunkBridge = !options.disableChunkBridge;
    let lastContextPointer = {type: '', time: 0};
    function clearImeTimers() {
      if (imeState.stableTimer) {
        window.clearTimeout(imeState.stableTimer);
        imeState.stableTimer = null;
      }
      if (imeState.settleTimer) {
        window.clearTimeout(imeState.settleTimer);
        imeState.settleTimer = null;
      }
    }
    function captureCompositionAnchor() {
      imeState.active = true;
      imeState.baseValue = String(textarea.value || '');
      const start = textarea.selectionStart != null ? textarea.selectionStart : imeState.baseValue.length;
      const end = textarea.selectionEnd != null ? textarea.selectionEnd : start;
      imeState.start = Math.max(0, Math.min(start, imeState.baseValue.length));
      imeState.end = Math.max(imeState.start, Math.min(end, imeState.baseValue.length));
    }
    function scheduleCompositionAutocomplete({force = false} = {}) {
      const override = compositionTextOverride(textarea);
      if (!override) return;
      const info = getActiveTokenInfo(textarea, override);
      if (!info) return;
      acTarget = textarea;
      scheduleAutocomplete({target: textarea, info, force});
    }
    function scheduleCompositionStableRetry() {
      if (imeState.stableTimer) window.clearTimeout(imeState.stableTimer);
      const override = compositionTextOverride(textarea);
      if (!override || !hangulRe.test(override.text)) return;
      imeState.stableTimer = window.setTimeout(() => {
        imeState.stableTimer = null;
        if (!imeState.active || !imeState.data) return;
        scheduleCompositionAutocomplete({force: true});
      }, HANGUL_COMPOSITION_STABLE_RETRY_MS);
    }
    function scheduleCompositionSettle() {
      if (imeState.settleTimer) window.clearTimeout(imeState.settleTimer);
      const settle = () => {
        imeState.settleTimer = null;
        imeState.active = false;
        imeState.data = '';
        scheduleAutocomplete({target: textarea, force: true});
      };
      const requestFrame = typeof window.requestAnimationFrame === 'function'
        ? window.requestAnimationFrame.bind(window)
        : null;
      if (requestFrame) {
        requestFrame(() => {
          imeState.settleTimer = window.setTimeout(settle, 50);
        });
      } else {
        imeState.settleTimer = window.setTimeout(settle, 50);
      }
    }
    function rememberContextPointer(event) {
      lastContextPointer = {
        type: String(event.pointerType || ''),
        time: Date.now(),
      };
    }
    function isMobileTextContextSurface() {
      const vv = window.visualViewport;
      const viewportWidth = vv ? vv.width : window.innerWidth;
      if (viewportWidth <= 767) return true;
      const mediaQuery = window.matchMedia?.('(hover: none), (pointer: coarse)');
      if (mediaQuery?.matches) return true;
      return Number(window.navigator?.maxTouchPoints || 0) > 0 && window.innerWidth <= 900;
    }
    function isDesktopSecondaryTextContextMenu(event) {
      const eventPointerType = typeof event.pointerType === 'string' ? event.pointerType : '';
      if (eventPointerType && eventPointerType !== 'mouse') return false;
      if (event.button !== 2 && event.buttons !== 2) return false;
      return !isMobileTextContextSurface();
    }
    function shouldUseNativeTextContextMenu(event) {
      if (!isDesktopSecondaryTextContextMenu(event)) return true;
      const eventPointerType = typeof event.pointerType === 'string' ? event.pointerType : '';
      if (eventPointerType) return eventPointerType !== 'mouse';
      const elapsed = Date.now() - (lastContextPointer.time || 0);
      if (elapsed >= 0 && elapsed < 2500 && lastContextPointer.type) {
        return lastContextPointer.type !== 'mouse';
      }
      return false;
    }
    textarea.addEventListener('compositionstart', () => {
      clearImeTimers();
      imeState.composing = true;
      imeState.data = '';
      captureCompositionAnchor();
    });
    textarea.addEventListener('compositionupdate', e => {
      if (!imeState.active) captureCompositionAnchor();
      imeState.composing = true;
      imeState.data = String(e.data || '');
      scheduleCompositionAutocomplete();
      scheduleCompositionStableRetry();
    });
    textarea.addEventListener('compositionend', e => {
      if (!imeState.active) captureCompositionAnchor();
      imeState.data = String(e.data || imeState.data || '');
      imeState.composing = false;
      if (imeState.stableTimer) {
        window.clearTimeout(imeState.stableTimer);
        imeState.stableTimer = null;
      }
      scheduleCompositionAutocomplete({force: true});
      scheduleCompositionSettle();
    });
    textarea.addEventListener('pointerdown', rememberContextPointer, true);
    textarea.addEventListener('input', e => {
      acTarget = textarea;
      if (imeState.composing || e.isComposing) {
        if (e.data) imeState.data = String(e.data);
        scheduleCompositionAutocomplete();
        scheduleCompositionStableRetry();
        return;
      }
      imeState.active = false;
      imeState.data = '';
      if (imeState.stableTimer) {
        window.clearTimeout(imeState.stableTimer);
        imeState.stableTimer = null;
      }
      if (textarea === promptEdit && maybeOpenSlashEntryOnInput(textarea, e)) return;
      scheduleAutocomplete({target: textarea});
    });
    textarea.addEventListener('click', () => {
      acTarget = textarea;
      if (acMode) hideAutocomplete();
      if (openPresetAutocompleteAtCursor(textarea)) return;
      checkTagHint();
    });
    textarea.addEventListener('keyup', e => {
      if (imeState.composing || e.isComposing || e.keyCode === 229) return;
      if (acMode && acResults.length && (e.key === 'ArrowUp' || e.key === 'ArrowDown')) return;
      if (loraEpochKey === e.key) { loraEpochKey = ''; return; }        // 방금 연 에폭 목록을 떼는 키가 닫지 않게
      if (['ArrowLeft','ArrowRight','Home','End','ArrowUp','ArrowDown','PageUp','PageDown'].includes(e.key)) {
        if (acMode) hideAutocomplete();
        if (openPresetAutocompleteAtCursor(textarea)) return;
        checkTagHint();
      }
    });
    textarea.addEventListener('focus', () => {
      // 앞 칸의 후보 목록이 떠 있으면 바로 닫는다 - 그 후보는 앞 칸 것이다. blur 의 200ms 정리를 기다리면 그 사이 Enter 가
      // 검색칸의 후보를 (자동완성을 끈) 프롬프트 칸에 넣었다(Codex 재리뷰 F3). 슬래시 목록은 제 입력칸이 따로 있어 제외.
      if (acMode && acTarget && acTarget !== textarea && !slashEntry) hideAutocomplete();
      acTarget = textarea;
      if (!acMode && !openPresetAutocompleteAtCursor(textarea)) checkTagHint();
    });
    textarea.addEventListener('contextmenu', e => {
      const chunkPanelControl = getChunkPanelControl();
      if (!allowChunkBridge || textarea === negEdit || textarea.classList.contains('mod-uc')) return;
      // 선택 없는 데스크톱 우클릭에도 메뉴를 띄운다(리모트/Paste/Select all 등) —
      // 선택 의존 항목은 chunkPanel이 no-selection 클래스로 숨긴다. 모바일
      // 롱프레스는 아래 shouldUseNativeTextContextMenu가 네이티브로 돌려보낸다.
      if (!chunkPanelControl) return;
      if (shouldUseNativeTextContextMenu(e)) {
        chunkPanelControl.hideSelectionMenu?.();
        return;
      }
      acTarget = textarea;
      hideAutocomplete();
      // 선택이 없을 때 쓸 **커서 밑 태그**를 함께 넘긴다(사용자 지정 2026-08-31:
      // "open clothes 에서 우클릭"). 크롬은 우클릭으로 캐럿을 옮기므로 클릭한
      // 자리의 태그가 잡힌다. 이 함수는 여기(tagAssist)에만 있다.
      if (chunkPanelControl.showSelectionMenu(textarea, e, {
        tagAtCursor: getTagAtCursor(textarea) || '',
      })) {
        e.preventDefault();
      }
    });
    textarea.addEventListener('blur', () => {
      window.setTimeout(() => {
        if (acTarget === textarea && document.activeElement !== textarea && !tagTooltip.contains(document.activeElement)
            && !(slashEntry && slashEntry.el.contains(document.activeElement))) {
          hideAutocomplete();
        }
      }, 200);
    });
    textarea.addEventListener('keydown', e => {
      loraEpochKey = '';
      if (imeState.composing || e.isComposing || e.keyCode === 229) return;
      if (textarea === promptEdit && maybeOpenSlashEntryOnKey(textarea, e)) return;
      if (!acMode || !acResults.length) return;
      // 이 칸이 자동완성을 끈 칸이면 남은 목록을 고르지 않는다(위 focus 정리의 안전망).
      if (!slashEntry && !autocompleteOn(textarea)) { hideAutocomplete(); return; }
      // ⚠️ **Ctrl/⌘ + Enter 는 자동완성보다 세다**(사용자 지정 2026-09-01).
      //    아래 Enter 가지가 `preventDefault + stopPropagation` 을 걸어 전역
      //    Ctrl+Enter(=생성)를 삼키고 있었다 - 태그를 치다 생성하려고 누르면
      //    후보만 들어가고 그림이 안 나갔다. 팝업은 닫고 키는 흘려보낸다.
      if ((e.key === 'Enter' || e.key === 'Tab') && (e.ctrlKey || e.metaKey)) {
        hideAutocomplete();
        return;
      }
      if (textarea._acExplicitSelect && e.key === 'Enter') {
        // 고른 줄이 있으면 그것을 넣고, 없으면 친 그대로 둔다. 어느 쪽이든 Enter 는 막지 않는다 - 칸의 주인(검색)이 받는다
        // (아티스트 검색 칸: 고른 것을 넣고 바로 검색).
        const row = acSel >= 0 ? acResults[acSel] : null;
        // 단계형 후보(청크 그룹 · 와일드카드 master · 중간 프리셋 경로)는 다음 목록을 연다 - 그 Enter 는 고르기의 한 단계라
        // 예전처럼 삼키고 목록을 둔다(닫으면 하위 후보 응답이 버려졌다 - Codex 리뷰).
        const stepping = !!row && (row._wc_type === 'chunk_group' || row._wc_type === 'wildcard_master' || row._wc_type === 'ref_folder'
          || (row._wc_type === 'preset_path' && !row.final));
        if (stepping) {
          e.preventDefault();
          e.stopPropagation();
          selectAutocomplete(acSel);
          return;
        }
        if (row) selectAutocomplete(acSel);
        hideAutocomplete();
        return;
      }
      if (e.key === 'ArrowDown') {
        e.preventDefault();
        moveAutocompleteSelection(1);
        renderAutocomplete();
      } else if (e.key === 'ArrowUp') {
        e.preventDefault();
        moveAutocompleteSelection(-1);
        renderAutocomplete();
      } else if ((e.key === 'ArrowRight' || e.key === 'ArrowLeft') && !e.shiftKey && !e.ctrlKey && !e.metaKey && !e.altKey) {
        // 이름의 끝에서만 - 그 밖에는 캐럿을 옮기는 키다. 번호를 치던 중(`-12`)의 ← 도 캐럿이다
        const opened = e.key === 'ArrowRight' ? openLoraEpochs(acSel, {atEnd: true})
          : String(lastAcQuery).endsWith('-') && closeLoraEpochs({atEnd: true});
        if (opened) { e.preventDefault(); loraEpochKey = e.key; }
      } else if ((e.key === 'Enter' || e.key === 'Tab') && acSel >= 0) {
        e.preventDefault();
        e.stopPropagation();
        selectAutocomplete(acSel);
      } else if (e.key === 'Escape') {
        e.preventDefault();
        hideAutocomplete();
        if (isPresetEventsQuery(getTagAtCursor(textarea)) || isPresetExpressionsQuery(getTagAtCursor(textarea))) return;
        checkTagHint();
      }
    });
  }

  function bindDefaultTextareas() {
    bindTagAssist(promptEdit);
    bindTagAssist(negEdit);
  }

  document.addEventListener('mousedown', e => {
    if (slashEntry && !slashEntry.el.contains(e.target) && !tagTooltip?.contains(e.target)) {
      closeSlashEntry({restoreFocus: false});
    }
  }, true);
  document.addEventListener('mousedown', e => {
    if (!promptInfoTooltip || !promptInfoTooltip.classList.contains('open')) return;
    const target = e.target;
    if (promptInfoTooltip.contains(target)) return;
    if (target?.closest?.('.generation-info-tag')) return;
    hidePromptInfoTooltip();
  }, true);
  window.addEventListener('resize', positionPromptInfoTooltip);
  window.addEventListener('scroll', positionPromptInfoTooltip, true);
  // Assist 창 안 편집칸의 말풍선은 그 창을 따라간다 — 결과 칸을 굴려도, 창 크기가 바뀌어도 옛 좌표에 남았다(Codex 11차 R10).
  // Assist 창은 제 resize 처리에서 자리를 잡는다(이 앱의 앞선 resize 처리가 말풍선을 먼저 놓는다) — 처리가 다 끝난 뒤에 잰다.
  // requestAnimationFrame 은 가려지거나 느려진 창에서 멈춘다 — setTimeout 으로
  let assistFollowTimer = 0;
  function followAssistWindow(event) {
    if (!tagTooltip?.classList.contains('open') || !acTarget?.closest?.('.as-overlay')) return;
    if (event?.type === 'scroll' && !event.target?.closest?.('.as-overlay')) return;
    if (assistFollowTimer) return;
    assistFollowTimer = window.setTimeout(() => {
      assistFollowTimer = 0;
      positionTagTooltip();
    }, 0);
  }
  window.addEventListener('resize', followAssistWindow);
  window.addEventListener('scroll', followAssistWindow, true);

  // 설정이 바뀌면 떠 있는 것을 바로 맞춘다 - 끄면 닫고, 자리를 바꾸면 다시 놓는다.
  // ⚠️ 서버는 옵션 하나만 바뀌어도 전체 options 를 다시 보낸다 - 값이 그대로면 닫지 않는다(Codex 리뷰 P2-3).
  //    닫을 때도 프롬프트의 자동 후보 · 자동 카드만: 슬래시 목록 · 생성 정보에서 연 읽기 전용 카드 · 검색칸 후보는 둔다.
  let lastSettingEnabled = null;
  function refreshAutocompleteSetting() {
    if (!tagTooltip) return;
    const enabled = autocompleteOn(promptEdit);
    const was = lastSettingEnabled;
    lastSettingEnabled = enabled;
    if (enabled || was === enabled) {
      if (tagTooltip.classList.contains('open') && !slashEntry) positionTagTooltip();
      return;
    }
    if (acTarget && acTarget._acSearchField) return;
    window.clearTimeout(acTimer);
    stopAutocompletePendingRetry();
    clearAutocompleteTranslationTimer();
    if (!slashEntry) hideAutocomplete();
    // 생성 정보에서 연 명시적 조회(읽기 전용 · promptInfoTooltip)는 끄기와 상관없다 - 응답을 기다리는 중이어도
    // 조회 표식을 지우지 않는다. 지우면 답이 태그 대조에서 떨어져 'loading...' 만 남았다(Codex 재리뷰 F1).
    if (slashEntry && !tagLookupReadOnly) cancelTagLookup();
  }

  /** 칸의 주인이 칸을 감출 때 - 그 칸의 자동완성 목록 · 태그 정보 판 · 기다리는 요청을 지금 끝낸다(Draft PE 패널 · Codex 리뷰 11-21:
   *  패널을 닫은 뒤 남은 후보를 누르면 저장을 마친 감춘 칸에 들어갔다). 떠 있던 것이 있었으면 true. 다른 칸 것 · 슬래시 목록은 두고 false. */
  let acDismissSeq = 0;
  function dismissFor(textarea) {
    if (!tagTooltip || !textarea || acTarget !== textarea || slashEntry) return false;
    acDismissSeq += 1;                    // 기다리는 비동기 고르기(옷 무작위)를 무효로
    const wasOpen = tagTooltip.classList.contains('open');
    hideAutocomplete();
    return wasOpen;
  }

  return {
    bindDefaultTextareas,
    bindTagAssist,
    dismissFor,
    refreshAutocompleteSetting,
    refreshLoraRows,
    openSlashCommandByName,
    bindTagChipInfoHover,
    lookupPromptInfoTag,
    hidePromptInfoTooltip,
    onTagLookupResult,
    onAutocompleteResult,
    positionTagTooltip,
    renderPromptInfoHtml,
    getTooltip: () => tagTooltip,
    getAcTarget: () => acTarget,
  };
}
