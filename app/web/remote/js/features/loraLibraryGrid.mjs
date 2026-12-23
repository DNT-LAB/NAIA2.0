// 외부 ComfyUI LoRA 창의 보관함 - 왼쪽 분류 · 썸네일 격자 · 고른 카드 줄(사용자 승인 목업 2026-12-23).
// 레퍼런스 보관함(refVibeWindow)처럼 고르고 정리한다. 창 · 적용 순서 · 저장은 animaLoraPanel.mjs 의 것이고 여기로 `host` 를 넘긴다.
// 관리형 ANIMA 엔진의 LoRA 창은 이 파일을 쓰지 않는다.
//   PUT /library/item {name, title?, folder?, favorite?, hidden?, trigger?} · POST /library/folder {op, id?, name?} · POST /library/relink {from, to}
// 누르기 = 고르고 넣기/빼기(사용자 지시 2026-12-23) · 적용 순서로 끌기 = 넣기 · 왼쪽 분류로 끌기 = 옮기기.
// 우클릭 · [⋯] = 카드 메뉴(loraCardMenu.mjs). 아래 '고른 카드 줄' 은 한 줄로 접혀 있고 [펼치기] 로 고치는 칸을 연다(기억한다).
// 고르기만 해서는 격자를 다시 그리지 않는다 - 카드가 새로 만들어지면 두 번째 누름이 다른 요소에 떨어진다.

import {createCardMenu} from './loraCardMenu.mjs?v=20261223-menu1';

const WIDE_KEY = 'naia.comfyuiLora.pickWide';
const SORT_KEY = 'naia.comfyuiLora.sort';

export const LIBRARY_STYLE = `
.anima-lora-popup.is-library .alr-lib { display: grid; grid-template-columns: repeat(auto-fill, minmax(88px, 1fr));
  grid-auto-rows: max-content; gap: 6px; align-content: start; padding: 2px 8px 8px; }
.anima-lora-popup.is-library .alr-lib > .alr-empty, .anima-lora-popup .alg-note { grid-column: 1 / -1; }
.anima-lora-popup .alg-note { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; padding: 5px 8px; font-size: 10.5px;
  color: #f5df8b; border: 1px solid rgba(245,223,139,0.3); border-radius: 6px; }
.anima-lora-popup .alg-cell { position: relative; display: flex; min-width: 0; }
.anima-lora-popup .alg-more { position: absolute; right: 3px; bottom: 23px; height: 18px; padding: 0 6px; border: 1px solid var(--border-dim); border-radius: 4px;
  background: rgba(10,10,15,.78); color: var(--text-muted); font-size: 11px; line-height: 14px; cursor: pointer; }
.anima-lora-popup .alg-more:hover, .anima-lora-popup .alg-more:focus-visible { border-color: var(--accent); color: #fff; outline: none; }
@media (pointer: coarse) { .anima-lora-popup .alg-more { height: 26px; padding: 0 10px; } }
.anima-lora-popup .alg-card { position: relative; display: flex; flex-direction: column; width: 100%; min-width: 0; padding: 0; overflow: hidden;
  text-align: left; font: inherit; color: inherit; background: var(--bg-card); border: 1px solid var(--border-dim); border-radius: 6px;
  cursor: grab; touch-action: pan-y; }
.anima-lora-popup .alg-card:hover, .anima-lora-popup .alg-card:focus-visible { border-color: rgba(124,106,239,.6); outline: none; }
.anima-lora-popup .alg-card.is-sel { border-color: var(--accent); box-shadow: 0 0 0 1px var(--accent); }
.anima-lora-popup .alg-card.drop { border-color: var(--accent); background: rgba(124,106,239,0.16); }
.anima-lora-popup .alg-im { display: block; width: 100%; aspect-ratio: 1 / 1; object-fit: cover; object-position: 50% 20%; background: #14141c; }
.anima-lora-popup .alg-im.is-empty { display: flex; align-items: center; justify-content: center; color: var(--text-dim); font-size: 10px; }
.anima-lora-popup .alg-lb { padding: 3px 5px; font-size: 10.5px; color: var(--text-muted); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.anima-lora-popup .alg-card.in-chain .alg-lb { color: var(--text-primary); }
.anima-lora-popup .alg-at { position: absolute; top: 4px; left: 4px; padding: 0 5px; border-radius: 4px; background: var(--accent); color: #fff;
  font: 600 10px var(--font-mono); line-height: 16px; }
.anima-lora-popup .alg-at.off { background: rgba(10,10,15,.78); color: var(--text-muted); }
.anima-lora-popup .alg-star { position: absolute; top: 2px; right: 5px; color: #f5c542; font-size: 12px; text-shadow: 0 1px 2px rgba(0,0,0,.8); }
.anima-lora-popup .alg-catrow { display: flex; align-items: center; flex: none; }
.anima-lora-popup .alg-catrow .alr-cat { flex: 1; min-width: 0; }
.anima-lora-popup .alg-catrow.is-drop .alr-cat { background: rgba(124,106,239,.3); color: var(--text-primary); }
.anima-lora-popup .alg-catsep { flex: none; height: 1px; margin: 4px 8px; background: var(--border-dim); }
.anima-lora-popup .alg-catedit { display: flex; flex-wrap: wrap; align-items: center; gap: 4px; padding: 4px 8px; font-size: 10px; color: var(--text-dim); line-height: 1.4; }
.anima-lora-popup .alg-catedit input { width: 100%; }
.anima-lora-popup.is-library .alr-searchrow { display: flex; align-items: center; gap: 6px; }
.anima-lora-popup.is-library .alr-searchrow > .tagsearch-input { flex: 1 1 auto; width: auto; min-width: 0; }
.anima-lora-popup.is-library .alr-searchrow > :last-child { flex: 0 0 118px; width: 118px; }
.anima-lora-popup .alr-pickbar { flex: none; display: flex; flex-direction: column; gap: 6px; margin: 0 8px 8px; padding: 7px 8px; min-height: 40px;
  border: 1px solid var(--border-glow); border-radius: 8px; background: var(--bg-card); font-size: 10.5px; color: var(--text-dim); }
.anima-lora-popup .alg-line { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; min-width: 0; }
.anima-lora-popup .alg-in { height: 24px; min-width: 0; padding: 0 7px; font-family: var(--font-editor); font-size: 11.5px; color: var(--text-primary);
  background: rgba(0,0,0,0.28); border: 1px solid var(--border-dim); border-radius: 5px; outline: none; }
.anima-lora-popup .alg-in:focus { border-color: var(--accent); }
.anima-lora-popup .alg-title { flex: 1 1 130px; }
.anima-lora-popup .alg-line.is-one { flex-wrap: nowrap; }
.anima-lora-popup .is-one > b { flex: 0 1 auto; min-width: 40px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-size: 11.5px;
  font-weight: 600; color: var(--text-primary); }
.anima-lora-popup .is-one > .alr-chip { flex: 0 1 auto; min-width: 30px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.anima-lora-popup .is-one > span { flex: none; }
.anima-lora-popup .is-one > .alg-gap { flex: 1 1 0; }
.anima-lora-popup .alg-line .tagsearch-act { height: 24px; padding: 0 9px; font-size: 10.5px; flex: none; }
.anima-lora-popup .alg-line .tagsearch-act.is-on { color: #f5c542; border-color: rgba(245,197,66,.5); }
.anima-lora-popup .alg-file { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-family: var(--font-mono); font-size: 10px; }
.anima-lora-popup .alg-err { color: #f07070; flex-basis: 100%; }
.anima-lora-popup .alg-err:empty { display: none; }
`;

export function createLoraLibrary(host) {
  const { win, esc, call } = host;
  let folders = [];
  let orphans = [];
  let cat = 'all';           // all · fav · none · hidden · f:<분류> · dir:<서버 폴더>
  let selected = '';         // 고른 카드(card 열쇠) - 목록을 다시 읽어도 그대로다
  let editing = '';          // 고른 카드 줄에서 고치는 칸: '' · trigger · keyword
  let folderEdit = null;     // 왼쪽에서 고치는 분류: {op: add | rename | delete, id}
  let thumbTools = false;
  let wide = false;          // 고른 카드 줄을 펼쳤는가
  let menuSub = '';          // 카드 메뉴에서 펼친 줄: '' · folder · thumb
  let dirsOpen = false;
  let sort = 'name';
  let filter = '';
  let painted = '';          // 격자에 그려 둔 글 - 같으면 건드리지 않는다(썸네일이 깜빡이고 크게 보던 그림이 걷힌다)
  let wrapped = null;
  const dismissed = new Set();
  const menu = createCardMenu({ document: host.document, win, esc });
  try { wide = win.localStorage?.getItem(WIDE_KEY) === '1'; } catch (_) { /* 이번 화면에서만 */ }
  try { sort = win.localStorage?.getItem(SORT_KEY) === 'new' ? 'new' : 'name'; } catch (_) { /* 이번 화면에서만 */ }

  const cards = () => host.available().filter(item => !item.group || host.membersOf(item)[0] === item);
  const itemOf = card => cards().find(item => item.card === card) || null;
  const current = () => itemOf(selected);
  const titleOf = item => item.title || host.fileTitle(item);
  // 사용자가 고친 트리거가 있으면 그것(빈 글자 = 없음), 없으면 파일의 메타에서 읽은 것
  function wordsOf(item) {
    if (item.trigger != null) return item.trigger ? [item.trigger] : [];
    const row = host.membersOf(item).find(member => (member.triggers || []).length);
    return row ? row.triggers.map(t => String(t.word)) : [];
  }
  const thumbRow = item => host.membersOf(item).find(member => member.thumb?.kind) || null;

  function setData(data) {
    folders = Array.isArray(data?.folders) ? data.folders : [];
    orphans = (Array.isArray(data?.orphans) ? data.orphans : []).filter(row => row.to);
  }

  // ---- 분류 ----

  function inCat(item, key = cat) {
    if (key === 'hidden') return item.hidden === true;
    if (item.hidden) return false;
    if (key === 'fav') return item.favorite === true;
    if (key === 'none') return !item.folder;
    if (key.startsWith('f:')) return item.folder === key.slice(2);
    if (key.startsWith('dir:')) return `${host.folderOf(item.name)}/`.startsWith(`${key.slice(4)}/`);
    return true;
  }

  function catsHtml() {
    const all = cards();
    const dirs = host.serverFolders();
    if ((cat.startsWith('f:') && !folders.some(f => `f:${f.id}` === cat))
      || (cat.startsWith('dir:') && !dirs.some(d => `dir:${d.path}` === cat))) cat = 'all';
    const row = (key, label, { depth = 0, title = label, tools = '' } = {}) => `<div class="alg-catrow" data-lora-dropcat="${esc(key)}">
        <button type="button" class="alr-cat${key === cat ? ' on' : ''}" data-lora-lcat="${esc(key)}" style="--depth:${depth}"
          title="${esc(title)}"${key === cat ? ' aria-current="true"' : ''}><span class="alr-cat-name">${esc(label)}</span><span
          class="alr-cat-n">${all.filter(item => inCat(item, key)).length}</span></button>${tools}</div>`;
    const editRow = (value, note = '') => `<div class="alg-catedit"><input class="alg-in" data-lora-foldername value="${esc(value)}" maxlength="40"
        placeholder="분류 이름" aria-label="분류 이름" autocomplete="off" spellcheck="false">${note}
        <button type="button" class="alr-mini" data-lora-lact="folder-save">저장</button>
        <button type="button" class="alr-mini" data-lora-lact="folder-cancel">취소</button></div>`;
    const folderRow = f => {
      const key = `f:${f.id}`;
      if (folderEdit?.id === f.id && folderEdit.op === 'rename') return editRow(f.name);
      const ask = folderEdit?.id === f.id && folderEdit.op === 'delete'
        ? `<div class="alg-catedit">'${esc(f.name)}' 분류를 지웁니다. 안의 LoRA 는 미분류로 옮깁니다.
            <button type="button" class="alr-mini" data-lora-lact="folder-save">지우기</button>
            <button type="button" class="alr-mini" data-lora-lact="folder-cancel">취소</button></div>` : '';
      const tools = key === cat ? `<span class="alr-btns"><button type="button" data-lora-lact="folder-rename" title="분류 이름 바꾸기">✎</button>
          <button type="button" data-lora-lact="folder-delete" title="분류 지우기">✕</button></span>` : '';
      return row(key, f.name, { tools }) + ask;
    };
    return [row('all', '전체', { title: '숨긴 것을 뺀 모든 LoRA' }), row('fav', '★ 즐겨찾기'),
      '<div class="alg-catsep"></div>', ...folders.map(folderRow), row('none', '미분류'), row('hidden', '숨김'),
      folderEdit?.op === 'add' ? editRow('') : '<button type="button" class="alr-cat" data-lora-lact="folder-add"><span class="alr-cat-name">+ 분류</span></button>',
      dirs.length ? `<div class="alg-catsep"></div><button type="button" class="alr-cat" data-lora-lact="dirs" aria-expanded="${dirsOpen}"><span
          class="alr-cat-name">${dirsOpen ? '▾' : '▸'} 서버 폴더</span></button>` : '',
      ...(dirsOpen ? dirs.map(d => row(`dir:${d.path}`, d.label, { depth: d.depth + 1, title: d.path })) : [])].join('');
  }

  // ---- 격자 ----

  const byName = (a, b) => titleOf(a).localeCompare(titleOf(b), undefined, { sensitivity: 'base', numeric: true });
  const newest = item => Math.max(0, ...host.membersOf(item).map(row => Number(row.modified) || 0));

  function matches(item, needle) {
    return [titleOf(item), item.name, host.keywordOf(item), ...wordsOf(item)].some(text => String(text || '').toLowerCase().includes(needle));
  }

  function shownCards() {
    const needle = filter.trim().toLowerCase();
    return cards().filter(item => inCat(item) && (!needle || matches(item, needle)))
      .sort((a, b) => (sort === 'new' ? newest(b) - newest(a) : 0) || byName(a, b));
  }

  // 걸린 자리 · 고른 표시는 여기 적지 않는다 - 누를 때마다 바뀌므로 그려 둔 카드에 얹는다(markCards)
  function cardHtml(item) {
    const thumb = thumbRow(item);
    const url = thumb ? esc(host.thumbUrl(thumb)) : '';
    const title = titleOf(item);
    return `<div class="alg-cell"><button type="button" class="alg-card" data-lora-pickcard="${esc(item.card)}" data-lora-card="${esc(item.name)}"
        data-lora-pngdrop="${esc(item.name)}"${thumb ? ` data-lora-zoom="${url}" data-lora-zoom-title="${esc(title)}"` : ` title="${esc(item.name)}"`}>${
      thumb ? `<img class="alg-im" src="${url}" alt="" loading="lazy" draggable="false">` : '<span class="alg-im is-empty">썸네일 없음</span>'}<span class="alg-at" hidden></span>${
      item.favorite ? '<span class="alg-star">★</span>' : ''}<span class="alg-lb">${esc(title)}</span></button><button type="button" class="alg-more" data-lora-more="${esc(item.card)}"
        aria-label="${esc(title)} 더보기" aria-haspopup="menu" title="더보기 (카드 우클릭)">⋯</button></div>`;
  }

  function gridHtml() {
    const notes = orphans.filter(row => !dismissed.has(row.from)).map(row => `<div class="alg-note">서버에서 파일 이름이 바뀐 것 같습니다:
        ${esc(row.title)} → ${esc(row.to)}
        <button type="button" class="alr-link" data-lora-relink="${esc(row.from)}">이름 · 분류 · 썸네일 이어 주기</button>
        <button type="button" class="alr-mini" data-lora-relink-no="${esc(row.from)}">닫기</button></div>`).join('');
    const shown = shownCards();
    const needle = filter.trim().toLowerCase();
    host.readMeta([...(current() ? [current()] : []), ...shown, ...(needle ? cards() : [])].map(item => item.name));
    if (shown.length) return notes + shown.map(cardHtml).join('');
    const elsewhere = needle && cat !== 'all' ? cards().filter(item => inCat(item, 'all') && matches(item, needle)).length : 0;
    return `${notes}<div class="alr-empty">${!needle ? '이 분류에 LoRA 가 없습니다. 카드를 왼쪽 분류로 끌어 놓아 옮깁니다.'
      : elsewhere ? `이 분류에는 없습니다. <button type="button" class="alr-link" data-lora-lcat="all">전체에서 ${elsewhere}개 보기</button>`
        : '찾는 LoRA 가 없습니다.'}</div>`;
  }

  // message = 격자 대신 보일 안내(서버에 연결되지 않았다 등)
  function paintGrid(el, message = '') {
    const html = message || gridHtml();
    if (el !== wrapped || html !== painted) {
      el.innerHTML = html;
      wrapped = el;
      painted = html;
    }
    markCards();
  }

  function markCards() {
    const byCard = new Map(cards().map(item => [item.card, item]));
    for (const el of host.pick('.alr-lib')?.querySelectorAll?.('[data-lora-pickcard]') || []) {
      const card = el.getAttribute('data-lora-pickcard');
      const at = byCard.has(card) ? host.chainIndexOf(byCard.get(card)) : -1;
      const badge = el.querySelector('.alg-at');
      el.classList.toggle('is-sel', card === selected);
      el.classList.toggle('in-chain', at >= 0);
      el.setAttribute('aria-pressed', String(at >= 0));
      badge.hidden = at < 0;
      badge.textContent = at < 0 ? '' : String(at + 1);
      badge.classList.toggle('off', at >= 0 && host.chain()[at].enabled === false);
    }
  }

  // ---- 고른 카드 줄 ----

  // 접힌 줄 - 이름 · 트리거 하나 · 분류 · 넣기/빼기만. 격자에 자리를 내준다
  function lineHtml(item) {
    const words = wordsOf(item);
    const folder = folders.find(f => f.id === item.folder);
    return `<div class="alg-line is-one"><b title="${esc(item.name)}">${esc(titleOf(item))}</b>${
      words.length ? `<button type="button" class="alr-chip" data-lora-copy="${esc(words[0])}" title="누르면 트리거를 복사합니다: ${esc(words[0])}">${esc(words[0])}</button>` : ''}
        <span>${esc(folder ? folder.name : '미분류')}</span>${
      item.meta?.kind === 'other' ? `<span class="alr-kindnote" title="${esc(item.meta.base)}">ANIMA 용이 아닐 수 있습니다</span>` : ''}<span class="alg-gap"></span>
        <button type="button" class="tagsearch-act" data-lora-lact="toggle"${host.busy() ? ' disabled' : ''}>${host.chainIndexOf(item) >= 0 ? '빼기' : '+ 넣기'}</button>
        <button type="button" class="tagsearch-act" data-lora-lact="wide" aria-expanded="false" title="이름 · 분류 · 트리거 · 예약어를 고칩니다">펼치기 ▴</button></div>
      <div class="alg-err" role="status"></div>`;
  }

  function pickHtml(item) {
    if (!item) return '<div class="alg-line">카드를 누르면 넣고, 다시 누르면 뺍니다. 우클릭하거나 ⋯ 를 누르면 메뉴가 열립니다.</div>';
    if (!wide) return lineHtml(item);
    const off = host.busy() ? ' disabled' : '';
    const inChain = host.chainIndexOf(item) >= 0;
    const keyword = host.keywordOf(item);
    const words = wordsOf(item);
    const guessed = item.trigger == null && host.membersOf(item).some(row => (row.triggers || []).some(t => t.source === 'caption'));
    const field = (which, value, max) => `<input class="alg-in" data-lora-edit="${which}" value="${esc(value)}" maxlength="${max}" spellcheck="false"
        autocomplete="off" aria-label="${which === 'trigger' ? '트리거 워드' : '예약어'}">
        <button type="button" class="alr-mini" data-lora-lact="edit-save">저장</button>
        <button type="button" class="alr-mini" data-lora-lact="edit-cancel">취소</button>`;
    const trigger = editing === 'trigger' ? field('trigger', words.join(', '), 500)
        + (item.trigger != null ? '<button type="button" class="alr-mini" data-lora-lact="trigger-reset">파일에서 읽은 값으로</button>' : '')
      : `${words.map(word => `<button type="button" class="alr-chip" data-lora-copy="${esc(word)}" title="누르면 복사합니다">${esc(word)}</button>`).join('')
        || (item.trigger == null && !item.meta ? '읽는 중' : '없음')}${guessed && words.length ? '<span class="alr-guess" title="학습 캡션에서 추정했습니다">추정</span>' : ''}
        <button type="button" class="alr-mini" data-lora-lact="edit-trigger">고치기</button>`;
    const word = editing === 'keyword' ? `lora:${field('keyword', keyword || host.suggestKeyword(item.name), 48)}`
      : `${keyword ? `<button type="button" class="alr-chip alr-kw-chip" data-lora-copy="lora:${esc(keyword)}:1.0"
          title="프롬프트에 적으면 이 LoRA 를 켭니다. 누르면 복사합니다">lora:${esc(keyword)}</button>` : '없음'}
        <button type="button" class="alr-mini" data-lora-lact="edit-keyword" title="프롬프트에 lora:예약어:1.0 처럼 적어 이 LoRA 를 켤 수 있습니다">${keyword ? '고치기' : '정하기'}</button>`;
    return `<div class="alg-line">
        <input class="alg-in alg-title" data-lora-edit="title" value="${esc(titleOf(item))}" maxlength="80" spellcheck="false" autocomplete="off"
               aria-label="표시 이름" title="NAIA 에서만 쓰는 이름입니다. 서버의 파일 이름은 바뀌지 않습니다">
        <button type="button" class="tagsearch-act" data-lora-lact="toggle"${off}>${inChain ? '빼기' : '+ 넣기'}</button>
        <select class="rvw-sel" data-lora-folder aria-label="분류"><option value="">미분류</option>${folders.map(f => `<option value="${esc(f.id)}"${
          f.id === item.folder ? ' selected' : ''}>${esc(f.name)}</option>`).join('')}</select>
        <button type="button" class="tagsearch-act${item.favorite ? ' is-on' : ''}" data-lora-lact="favorite" aria-pressed="${item.favorite === true}" title="즐겨찾기">★</button>
        <button type="button" class="tagsearch-act" data-lora-lact="thumbs" aria-expanded="${thumbTools}">썸네일 ${thumbTools ? '▴' : '▾'}</button>
        <button type="button" class="tagsearch-act" data-lora-lact="hide" title="전체 목록에서 뺍니다. 숨김 분류에서 다시 볼 수 있습니다">${item.hidden ? '숨김 풀기' : '숨기기'}</button>
        <button type="button" class="tagsearch-act" data-lora-lact="wide" aria-expanded="true" title="한 줄로 접습니다">접기 ▾</button></div>
      ${thumbTools ? `<div class="alg-line">
        <button type="button" class="tagsearch-act" data-lora-lact="thumb-auto"${off}>${thumbRow(item) ? '다시 만들기' : '만들기'}</button>
        <button type="button" class="tagsearch-act" data-lora-history="${esc(item.name)}"${off}>히스토리에서</button>
        <button type="button" class="tagsearch-act" data-lora-png="${esc(item.name)}"${off}>PNG 파일에서</button>
        ${thumbRow(item) ? `<button type="button" class="tagsearch-act" data-lora-thumbdel="${esc(thumbRow(item).name)}"${off}>지우기</button>` : ''}</div>` : ''}
      <div class="alg-line"><span>트리거</span>${trigger}</div>
      <div class="alg-line"><span>예약어</span>${word}</div>
      <div class="alg-line"><span class="alg-file" title="${esc(item.name)}">${esc(item.name)}</span><span>${host.fmtSize(item.size)}</span>${host.kindHtml(item)}</div>
      <div class="alg-err" role="status"></div>`;
  }

  // 글을 치는 중이면 그 줄을 다시 그리지 않는다 - 목록을 다시 읽거나 메타가 늦게 와도 치던 글 · 캐럿이 그대로다
  function paintPick(force = false) {
    menu.refresh();                               // 열어 둔 메뉴도 같은 카드를 보고 있다
    const el = host.pick('.alr-pickbar');
    if (!el) return;
    const active = host.document.activeElement;
    if (!force && el.contains?.(active) && active.getAttribute?.('data-lora-edit') != null) return;
    el.innerHTML = pickHtml(current());
  }

  function showError(text) {
    const el = host.pick('.alr-pickbar')?.querySelector?.('.alg-err');
    if (el) el.textContent = text;
    else host.fail(text);
  }

  function focusEdit(which) {
    const input = host.pick('.alr-pickbar')?.querySelector?.(`[data-lora-edit="${which}"]`);
    input?.focus?.();
    input?.select?.();
  }

  function select(card) {
    if (selected !== card) { selected = card; editing = ''; }
    markCards();
    paintPick(true);
    host.onSelect();
    const item = current();
    if (item && !item.meta) host.readMeta([item.name]);
  }

  function setWide(next) {
    wide = next;
    if (!next) { editing = ''; thumbTools = false; }
    paintPick(true);
  }

  // 고치는 칸은 펼친 줄에 있다 - 메뉴에서 부르면 펼치고 그 칸으로 간다
  function editField(which) {
    editing = which === 'title' ? '' : which;
    setWide(true);
    focusEdit(which);
  }

  // ---- 카드 메뉴 ----

  function menuRows(item) {
    const off = host.busy();
    const words = wordsOf(item);
    const keyword = host.keywordOf(item);
    const inChain = host.chainIndexOf(item) >= 0;
    const more = key => (menuSub === key ? 'open' : 'shut');
    return [
      { act: 'toggle', label: inChain ? '빼기' : '넣기', mark: inChain ? '−' : '+', hint: '카드 누르기', off },
      { act: 'favorite', label: item.favorite ? '즐겨찾기 풀기' : '즐겨찾기', mark: '★' }, '-',
      { act: 'copy-trigger', label: words.length ? '트리거 복사' : item.trigger == null && !item.meta ? '트리거 읽는 중' : '트리거 없음', off: !words.length },
      keyword ? { act: 'copy-keyword', label: '예약어 복사', hint: `lora:${keyword.length > 9 ? `${keyword.slice(0, 8)}…` : keyword}` }
        : { act: 'edit-keyword', label: '예약어 정하기' }, '-',
      { act: 'edit-title', label: '이름 · 트리거 고치기', mark: '✎' },
      { act: 'sub-folder', label: '분류 옮기기', more: more('folder') },
      ...(menuSub === 'folder' ? [...folders, { id: '', name: '미분류' }].map(f => ({ act: `folder:${f.id}`, label: f.name, sub: true,
        on: f.id === item.folder || (!f.id && !folders.some(other => other.id === item.folder)) })) : []),
      { act: 'sub-thumb', label: '썸네일', more: more('thumb') },
      ...(menuSub === 'thumb' ? [{ act: 'thumb-auto', label: thumbRow(item) ? '다시 만들기' : '자동으로 만들기', sub: true, off },
        { act: 'thumb-history', label: '히스토리에서', sub: true, off }, { act: 'thumb-png', label: 'PNG 파일에서', sub: true, off },
        ...(thumbRow(item) ? [{ act: 'thumb-del', label: '지우기', sub: true, off, danger: true }] : [])] : []), '-',
      { act: 'hide', label: item.hidden ? '숨김 풀기' : '숨기기' },
    ];
  }

  function onMenu(card, act) {
    const item = itemOf(card);                    // 여는 사이 목록을 다시 받았을 수 있다
    if (!item) return;
    const idle = !host.busy();
    if (act === 'toggle') host.toggleInChain(item);
    else if (act === 'favorite') change(item, { favorite: !item.favorite });
    else if (act === 'hide') change(item, { hidden: !item.hidden });
    else if (act === 'copy-trigger') host.copy(wordsOf(item).join(', '));
    else if (act === 'copy-keyword') host.copy(`lora:${host.keywordOf(item)}:1.0`);
    else if (act.startsWith('edit-')) editField(act.slice(5));
    else if (act.startsWith('sub-')) menuSub = menuSub === act.slice(4) ? '' : act.slice(4);
    else if (act.startsWith('folder:')) change(item, { folder: act.slice(7) });
    else if (act === 'thumb-auto' && idle) host.makeThumb(item);
    else if (act === 'thumb-history' && idle) host.openPicker(item.name);
    else if (act === 'thumb-png' && idle) host.pickPng(item.name);
    else if (act === 'thumb-del' && idle && thumbRow(item)) host.deleteThumb(thumbRow(item).name);
  }

  function openMenu(card, point) {
    if (!itemOf(card)) return;
    host.hideZoom();
    select(card);
    menuSub = '';
    menu.open(point, () => { const item = itemOf(card); return item && menuRows(item); }, act => onMenu(card, act));
  }

  function onContextMenu(event) {
    const card = event.target.closest?.('.alg-cell')?.querySelector('[data-lora-pickcard]')?.getAttribute('data-lora-pickcard');
    if (card == null) return;
    event.preventDefault();
    event.stopPropagation?.();
    openMenu(card, { x: event.clientX, y: event.clientY });
  }

  // ---- 고치기 ----

  async function change(item, changes) {
    let failed = '';
    try {
      const data = await call('PUT', '/library/item', { name: item.name, ...changes });
      host.available().filter(row => row.card === data.item.card).forEach(row => Object.assign(row, data.item));
      return true;
    } catch (err) {
      failed = err.message;
      return false;
    } finally {
      host.repaint();
      if (failed) showError(failed);       // 다시 그린 뒤에 - 먼저 적으면 그리면서 지워진다
    }
  }

  async function saveKeyword(item, value) {
    try {
      const data = await call('PUT', '/loras/keyword', { name: item.name, keyword: String(value).trim() });
      host.available().filter(row => row.card === item.card).forEach(row => { row.keyword = row.name === item.name ? data.keyword || '' : ''; });
      host.repaint();
      return true;
    } catch (err) {
      showError(err.message);
      return false;
    }
  }

  async function saveEdit() {
    const item = current();
    const which = editing;
    const value = host.pick('.alr-pickbar')?.querySelector?.(`[data-lora-edit="${which}"]`)?.value;
    if (!item || !which || value == null) return;
    // 파일에서 읽은 값을 그대로 두고 저장하면 고친 것이 아니다
    const done = which === 'keyword' ? await saveKeyword(item, value)
      : value.trim() === wordsOf(item).join(', ') || await change(item, { trigger: value });
    if (done && editing === which) { editing = ''; paintPick(true); }
  }

  async function saveFolder() {
    const edit = folderEdit;
    const name = host.pick('.alr-cats')?.querySelector?.('[data-lora-foldername]')?.value || '';
    if (!edit) return;
    try {
      const data = await call('POST', '/library/folder', { ...edit, name });
      folders = data.folders;
      if (edit.op === 'delete') host.available().forEach(row => { if (row.folder === edit.id) row.folder = ''; });
      if (edit.op === 'add') cat = `f:${folders[folders.length - 1].id}`;
      folderEdit = null;
      host.paintCats(true);
      host.repaint();
    } catch (err) {
      host.fail(err.message);
    }
  }

  function editFolder(next) {
    folderEdit = next;
    host.paintCats(true);
    const input = host.pick('.alr-cats')?.querySelector?.('[data-lora-foldername]');
    input?.focus?.();
    input?.select?.();
  }

  async function relink(from) {
    const row = orphans.find(item => item.from === from);
    if (!row) return;
    try {
      await call('POST', '/library/relink', { from: row.from, to: row.to });
      host.flash('이어 주었습니다');
    } catch (err) {
      host.fail(err.message);
    }
    await host.reload();
  }

  // ---- 조작(창이 먼저 여기로 묻는다. true = 처리했다) ----

  function onClick(event) {
    const at = attr => event.target.closest?.(`[${attr}]`)?.getAttribute(attr);
    const more = at('data-lora-more');
    if (more != null) {
      const box = event.target.closest('[data-lora-more]').getBoundingClientRect();
      openMenu(more, { x: box.left, y: box.bottom + 2 });
      return true;
    }
    const card = at('data-lora-pickcard');
    if (card != null) {
      // 같은 자리를 잇달아 눌렀으면 같은 카드다 - 적용 줄이 늘며 격자가 밀려 다른 카드가 손 밑에 와도 그것을 넣지 않는다
      select(event.detail > 1 && current() ? selected : card);
      if (current()) host.toggleInChain(current());
      return true;
    }
    const key = at('data-lora-lcat');
    if (key != null) {
      cat = key;
      folderEdit = null;
      host.hideZoom();
      host.repaint();
      const lib = host.pick('.alr-lib');
      if (lib) lib.scrollTop = 0;
      return true;
    }
    const link = at('data-lora-relink');
    if (link != null) { relink(link); return true; }
    const no = at('data-lora-relink-no');
    if (no != null) { dismissed.add(no); host.repaint(); return true; }
    const act = at('data-lora-lact');
    if (act == null) return false;
    const item = current();
    if (act === 'dirs') { dirsOpen = !dirsOpen; if (!dirsOpen && cat.startsWith('dir:')) cat = 'all'; host.repaint(); }
    else if (act === 'folder-add') editFolder({ op: 'add' });
    else if (act === 'folder-rename') editFolder({ op: 'rename', id: cat.slice(2) });
    else if (act === 'folder-delete') editFolder({ op: 'delete', id: cat.slice(2) });
    else if (act === 'folder-cancel') editFolder(null);
    else if (act === 'folder-save') saveFolder();
    else if (!item) return true;
    else if (act === 'wide') {
      setWide(!wide);
      try { win.localStorage?.setItem(WIDE_KEY, wide ? '1' : '0'); } catch (_) { /* 이번 화면에서만 */ }
    }
    else if (act === 'toggle') host.toggleInChain(item);
    else if (act === 'favorite') change(item, { favorite: !item.favorite });
    else if (act === 'hide') change(item, { hidden: !item.hidden });
    else if (act === 'thumbs') { thumbTools = !thumbTools; paintPick(true); }
    else if (act === 'thumb-auto') host.makeThumb(item);
    else if (act === 'edit-trigger' || act === 'edit-keyword') { editing = act.slice(5); paintPick(true); focusEdit(editing); }
    else if (act === 'edit-cancel') { editing = ''; paintPick(true); }
    else if (act === 'edit-save') saveEdit();
    else if (act === 'trigger-reset') change(item, { trigger: null }).then(ok => { if (ok) { editing = ''; paintPick(true); } });
    return true;
  }

  function onChange(event) {
    const box = event.target.closest?.('[data-lora-folder]');
    if (box) { if (current()) change(current(), { folder: box.value }); return true; }
    const order = event.target.closest?.('[data-lora-sort]');
    if (order) {
      sort = order.value === 'new' ? 'new' : 'name';
      try { win.localStorage?.setItem(SORT_KEY, sort); } catch (_) { /* 이번 화면에서만 */ }
      host.repaint();
      return true;
    }
    const field = event.target.closest?.('[data-lora-edit]');
    if (!field) return false;
    const item = current();
    if (field.getAttribute('data-lora-edit') === 'title' && item) {
      const value = field.value.trim();
      const title = value === host.fileTitle(item) ? '' : value;      // 파일 이름 그대로면 따로 정한 이름이 아니다
      if (title !== (item.title || '')) change(item, { title });
    }
    return true;
  }

  function onKeydown(event) {
    if (event.key !== 'Enter' && event.key !== 'Escape') return false;
    const folder = event.target?.closest?.('[data-lora-foldername]');
    const field = event.target?.closest?.('[data-lora-edit]');
    if (!folder && !field) return false;
    event.preventDefault();
    event.stopPropagation?.();
    if (event.isComposing) return true;            // 한글 조합 중의 Enter 는 글자를 마치는 것이다
    const enter = event.key === 'Enter';
    if (folder) { if (enter) saveFolder(); else editFolder(null); }
    else if (field.getAttribute('data-lora-edit') === 'title') {
      if (!enter && current()) field.value = titleOf(current());
      field.blur?.();                             // 바뀌었으면 change 가 저장한다
    } else if (enter) saveEdit();
    else { editing = ''; paintPick(true); }
    return true;
  }

  // ---- 왼쪽 분류로 끌어 놓기 ----

  function dropRow(point) {
    return [...(host.pick('.alr-cats')?.querySelectorAll?.('[data-lora-dropcat]') || [])].find(row => {
      const box = row.getBoundingClientRect();
      return point && point.y >= box.top && point.y < box.bottom && point.x >= box.left && point.x < box.right;
    });
  }

  // 옮길 수 있는 칸만 - 전체 · 서버 폴더는 놓을 자리가 아니다
  function dropChanges(key) {
    if (key === 'fav') return { favorite: true };
    if (key === 'hidden') return { hidden: true };
    if (key === 'none') return { folder: '', hidden: false };
    return key?.startsWith('f:') ? { folder: key.slice(2), hidden: false } : null;
  }

  function markDrop(point) {
    const target = dropRow(point);
    host.pick('.alr-cats')?.querySelectorAll?.('[data-lora-dropcat]').forEach(row => {
      row.classList.toggle('is-drop', row === target && Boolean(dropChanges(row.getAttribute('data-lora-dropcat'))));
    });
  }

  function dropOnCats(name, point) {
    const changes = dropChanges(dropRow(point)?.getAttribute('data-lora-dropcat'));
    const item = cards().find(row => row.name === name);
    if (!changes || !item) return false;
    change(item, changes);
    return true;
  }

  return {
    setData, catsHtml, paintGrid, paintPick, titleOf, wordsOf, thumbRow, shownCards, current, onClick, onChange, onKeydown, onContextMenu, markDrop, dropOnCats,
    closeMenu: menu.close, menuOpen: menu.isOpen,
    setFilter(text) { filter = text; },
    sortHtml: () => `<select class="rvw-sel alg-sort" data-lora-sort aria-label="정렬"><option value="name"${sort === 'name' ? ' selected' : ''}>이름순</option><option
      value="new"${sort === 'new' ? ' selected' : ''}>새 파일순</option></select>`,
  };
}
