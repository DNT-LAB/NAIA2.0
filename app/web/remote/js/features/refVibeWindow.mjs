/** REF & VIBE — Character Reference · Vibe Transfer 를 한 창에서(사용자 지시 2026-10-23).
 *
 *  예전엔 런처 'NAI 전용 도구' 의 모듈 팝업 두 개였다. 이제는
 *    - Result 위 `REF & VIBE` 알약(캐릭터 퀵 슬롯 바로 아래) → 떠 있는 창(`createDraggablePanel`)
 *    - 창 = [Vibe] [Char Ref] 탭 · 위 = 활성 줄(퀵 슬롯 문법) · 아래 = STORAGE(이름 · ★ · 그룹 · 검색 · IE 고르기)
 *  런처 단추는 남는다 - `openModule` 이 이 창으로 돌린다(app.js).
 *
 *  ⚠️ 모델이 이 도구를 쓰는지는 **모델 능력값**(`capabilities.vibe / character_reference`)으로만 판단한다
 *     (`isToolUnsupported`). V5 를 켤 때 화면을 고칠 일이 없게 - 모델 이름으로 분기하지 않는다.
 *  ⚠️ CR 과 VT 는 서로를 끈다(백엔드). 그래서 알약의 배지는 켜진 쪽 하나만 보인다.
 *  ⚠️ `title` 속성은 앱이 자체 툴팁으로 바꿔 덮는다 - 설명은 `data-naia-title` 로 단다.
 */

import {findOldBlocks, stripOldBlocks} from './animaCharPrompt.mjs?v=20261106';

const TAB_KEY = 'naia.refvibe.tab';
// V5 Precise Reference(2026-11-25): 줄 드롭다운 = Char&Style · Character · Style · Outfit(V5).
// Char&Style · Character 는 '같은 옷 유지'(Prefer same outfit · V5) 와 합쳐 보낼 유형 4종이 된다(NAI 웹과 같다).
function crIsCharType(type) { return String(type || '').startsWith('character'); }
function crCharBase(type) { return String(type || '').startsWith('character&style') ? 'character&style' : 'character'; }
function crKeepOutfit(type) { return type === 'character&style' || type === 'character_mainoutfit'; }
function crCharType(base, keep) {
  if (base === 'character&style') return keep ? 'character&style' : 'character&style_anyoutfit';
  return keep ? 'character_mainoutfit' : 'character';
}
// 나가는 칸 - 켜 두었어도 이 모델이 못 받는 칸(V4.5 의 Outfit · 서버가 is_blocked 로 알린다)은 꺼진 것으로 센다.
const frameOn = frame => Boolean(frame && frame.is_enabled && !frame.is_blocked);
const CR_PROFILE_FALLBACK = {strength_max: 1, fidelity: true, outfit: false};
const PAGE = 60;
const KINDS = {vibe: 'vibe_transfer', cr: 'character_reference'};
const API_KIND = {vibe: 'vibe', cr: 'character_reference'};
// 퀵 슬롯의 접힌 상자와 같은 너비 비율(`.cq-box{width:58%}` · app.js CQ_COLLAPSED_RATIO 와 짝).
const PILL_RATIO = 0.58;

export function createRefVibeWindow({
  document: doc,
  window: win = globalThis.window,
  escHtml,
  setModuleParam,
  getModuleState,            // (moduleId) => 마지막 module_state
  requestModuleState,        // (moduleId) => void
  loadDraggablePanel,        // () => Promise<createDraggablePanel>
  uploadImage,               // (moduleId, file, {quiet}) => void
  pasteImage,                // (moduleId, {quiet}) => Promise
  importVibeFile,            // (file) => void
  isToolUnsupported = () => false,   // (moduleId) => bool  모델 능력 / NAID3 / 모드
  isInteractive = () => false,
  isAnima = () => false,     // 내장 ANIMA - Char Ref 만 · Ref Adapter v2(사용자 지정 2026-11-05)
  usesRefCalls = () => false, // () => 프롬프트 칸 어딘가에 `ref:` 호출이 있나 - 있을 때만 bypass 체크박스(2026-11-25)
  installRefAdapter = async () => ({}),
  readPrefix = () => null,   // () => 선행 고정(PE pre_prompt) 글 · 모르면 null - 옛 [불러오기] 덩어리를 찾는다
  writePrefix = () => false, // (text) => 보냈는가 - 그 덩어리를 걷는다
  getSampler = () => '',     // () => PARAMS 의 샘플러 - euler_spd 면 참조를 켠 생성은 SPD 가 꺼진다고 알린다
  showToast = () => {},
  confirmDialog = async () => false,
  promptDialog = async () => null,
  fetchFn = globalThis.fetch,
  storage = globalThis.localStorage,
  onLayout = () => {},       // 알약 높이 · 자리가 바뀌었다(인셋 배지가 그 아래로 간다)
}) {
  let panel = null;
  let panelReady = null;
  let tab = (() => { try { return storage?.getItem(TAB_KEY) === 'cr' ? 'cr' : 'vibe'; } catch (_) { return 'vibe'; } })();
  let visible = false;
  let pill = null;
  const openRows = new Set();           // `${tab}:${index}` - 펼친 활성 줄
  const nameCache = new Map();          // file_hash -> 보관함 이름(활성 줄 표시용)
  // 슬라이더를 끄는 동안 온 상태는 놓을 때 그린다 - 그리면 잡고 있던 손잡이가 사라진다.
  let pointerHeld = false;
  let renderPending = false;
  const lib = {
    vibe: freshLib(),
    cr: freshLib(),
  };
  let menu = null;

  function freshLib() {
    return {model: '', filter: 'all', categoryId: '', q: '', sort: 'recent', items: [], total: 0, offset: 0,
      loading: false, seq: 0, categories: [], counts: {}, models: [], currentModel: '', supported: true,
      selected: '', ie: null, loaded: false, error: '', group: 'character', groupCounts: {}};
  }

  // ── 알약 ──────────────────────────────────────────────────────────────────
  function ensurePill() {
    const wrapper = doc.querySelector('.viewer-wrapper');
    if (!wrapper) return null;
    if (pill && pill.isConnected && pill.parentElement === wrapper) return pill;
    pill = doc.createElement('div');
    pill.className = 'rvp';
    pill.innerHTML = `<button type="button" class="rvp-box" data-rvp-toggle>`
      + `<span class="rvp-caret" aria-hidden="true">▸</span><span class="rvp-title">REFERENCE</span>`
      + `<span class="rvp-note" data-rvp-note hidden></span>`
      + `<span class="rvp-count" data-rvp-count hidden></span></button>`
      // REFERENCE bypass(사용자 2026-11-25) - 켜면 `ref:` 를 부른 장에는 이 칸들을 안 보낸다(칸은 그대로 · 서버가 장마다 판정)
      + `<label class="rvp-bypass" data-rvp-bypass hidden`
      + ` title="켜면 ref: 를 부른 장에는 REFERENCE 칸을 보내지 않고 ref: 호출만 보냅니다 (칸은 그대로)">`
      + `<input type="checkbox" data-rvp-bypass-box><span>bypass</span></label>`;
    pill.addEventListener('change', event => {
      const box = event.target.closest('[data-rvp-bypass-box]');
      if (!box) return;
      // 못 보냈으면(재연결 중) 되돌린다 - 빨간 체크가 남으면 서버는 끈 채로 보낸다(리뷰 #10)
      if (setModuleParam(KINDS.cr, 'bypass', box.checked ? 'true' : 'false') === false) {
        box.checked = !box.checked;
        showToast('연결이 끊겨 bypass 를 바꾸지 못했습니다 - 다시 눌러 주세요', 'error');
      }
      pill.classList.toggle('is-bypass', box.checked);
    });
    pill.addEventListener('click', event => {
      if (!event.target.closest('[data-rvp-toggle]')) return;
      if (pill.classList.contains('is-unsupported')) {
        showToast('REFERENCE 는 V4 / V4.5 모델에서만 씁니다 - 지금 모델은 지원하지 않습니다', 'info');
        return;
      }
      show({toggle: true});
    });
    wrapper.appendChild(pill);
    pill.classList.toggle('open', visible);
    return pill;
  }

  function setVisible(next) {
    visible = !!next;
    const el = ensurePill();
    if (el) el.classList.toggle('open', visible);
    paintPill();
  }

  function isVisible() { return visible && !!pill?.isConnected; }

  /** 알약을 퀵 패널 바로 아래에 앉힌다. 퀵 패널 높이는 고정이 아니라 잰다(인셋 배지와 같은 방식). */
  function placePill() {
    const el = ensurePill();
    if (!el) return;
    const wrapper = el.parentElement;
    const cq = doc.querySelector('.cq-float.open');
    const cqBox = cq ? cq.getBoundingClientRect() : null;
    if (!cqBox || cqBox.height <= 0) {
      el.style.top = '';
      el.style.left = '';
      el.style.width = '';
    } else {
      const wrapBox = wrapper.getBoundingClientRect();
      el.style.top = `${Math.round(cqBox.bottom - wrapBox.top + 6)}px`;
      el.style.left = `${Math.round(cqBox.left - wrapBox.left)}px`;
      el.style.width = `${Math.round(cqBox.width * PILL_RATIO)}px`;
    }
  }

  function enabledCount(moduleId) {
    const state = getModuleState(moduleId);
    return (state?.frames || []).filter(frameOn).length;
  }

  // 퀵 패널은 높이가 고정이 아니다(슬롯 수 · 펼침) - 크기가 바뀌면 알약이 따라 내려간다.
  // ⚠️ `.cq-float` 는 늦게 생기고, 떨어지면 새로 만들어진다 - 볼 때마다 지금 요소인지 확인해 다시 건다.
  let cqObserved = null;
  let cqObserver = null;
  function watchQuickPanel() {
    const cq = doc.querySelector('.cq-float');
    if (!cq || cq === cqObserved) return;
    cqObserver?.disconnect();
    cqObserved = cq;
    if (typeof win.ResizeObserver !== 'function') return;
    cqObserver = new win.ResizeObserver(() => paintPill());
    cqObserver.observe(cq);
  }

  function paintPill() {
    const el = ensurePill();
    if (!el) return;
    watchQuickPanel();
    const vibeOff = isToolUnsupported(KINDS.vibe);
    const crOff = isToolUnsupported(KINDS.cr);
    const unsupported = vibeOff && crOff;
    // 못 쓰는 모델(V5 등)에서는 알약을 아예 숨긴다(사용자 지시 2026-10-23 - 흐린 'V4.5 전용' 도 자리만 차지했다).
    el.classList.toggle('is-unsupported', unsupported);
    const note = el.querySelector('[data-rvp-note]');
    note.hidden = true;
    note.textContent = '';
    const vibe = vibeOff ? 0 : enabledCount(KINDS.vibe);
    const cr = crOff ? 0 : enabledCount(KINDS.cr);
    const count = el.querySelector('[data-rvp-count]');
    const text = vibe ? `V ${vibe}` : (cr ? `R ${cr}` : '');
    count.hidden = !text || unsupported;
    count.textContent = text;
    el.classList.toggle('is-live', !!text && !unsupported);
    el.classList.toggle('is-win', !!panel?.isOpen());
    // bypass 체크박스 = `ref:` 를 쓸 때만(안 쓰면 아예 안 보이고 서버도 안 쓴다 · 사용자 2026-11-25). ANIMA 는 ref: 가 없다.
    const bypass = el.querySelector('[data-rvp-bypass]');
    const showBypass = !unsupported && !crOff && !isAnima() && !!usesRefCalls();
    const bypassOn = !!getModuleState(KINDS.cr)?.bypass;
    bypass.hidden = !showBypass;
    bypass.querySelector('input').checked = bypassOn;
    el.classList.toggle('has-bypass', showBypass);
    el.classList.toggle('is-bypass', showBypass && bypassOn);
    placePill();
    // ⚠️ placePill 은 onLayout 을 부르지 않는다 - 인셋 배지 쪽이 placePill 을 부르므로 돌고 돈다.
    onLayout();
  }

  // Vibe 탭을 아예 뺀다 - 흐리게 남기지 않는다. 내장 ANIMA(Ref Adapter v2 · 2026-11-05) 그리고
  // Vibe 는 못 쓰고 Char Ref 만 되는 모델(V5 · 사용자 지시 2026-11-19 "Anima Reference 의 UI 를 참조").
  // ⚠️ 둘 다 못 쓰는 경우(V3 · WEBUI 등)는 여기 들지 않는다 - 그때는 두 탭이 흐려지고 안내가 뜬다.
  function vibeHidden() {
    return isAnima() || (isToolUnsupported(KINDS.vibe) && !isToolUnsupported(KINDS.cr));
  }

  // ── 창 ────────────────────────────────────────────────────────────────────
  function ensurePanel() {
    if (panel) return Promise.resolve(panel);
    if (panelReady) return panelReady;
    panelReady = loadDraggablePanel().then(createDraggablePanel => {
      panel = createDraggablePanel({
        document: doc, window: win,
        title: 'REFERENCE',
        variant: 'rvw',
        storageKey: 'ref-vibe-window',
        width: 600, height: 640, minWidth: 440, minHeight: 320, maxWidth: 1200,
        resizable: true, collapsible: true,
        initial: {x: 520, y: 90},
        escHtml,
        onOpen: () => { seedFrameSigs(); paintPill(); },
        onClose: () => { closeMenu(); closePreview(); cropWindow?.close(); paintPill(); },
      });
      panel.slot.innerHTML = `<span class="rvw-tabs" data-nodrag-tabs>`
        + `<button type="button" class="rvw-tab" data-rvw-tab="vibe"></button>`
        + `<button type="button" class="rvw-tab" data-rvw-tab="cr"></button></span>`
        + `<span class="rvw-model" data-rvw-model></span>`;
      panel.slot.addEventListener('click', event => {
        const button = event.target.closest('[data-rvw-tab]');
        if (button) setTab(button.dataset.rvwTab);
      });
      panel.body.innerHTML = `<div class="rvw">`
        + `<div class="rvw-active" data-rvw-active></div>`
        + `<div class="rvw-store" data-rvw-store></div></div>`
        + `<input type="file" accept="image/*" hidden data-rvw-file>`
        + `<input type="file" accept=".naiv4vibe,.naiv4vibebundle,application/json" hidden data-rvw-import>`;
      const body = panel.body;
      body.addEventListener('click', onClick);
      body.addEventListener('dblclick', onDblClick);
      body.addEventListener('input', onInput);
      body.addEventListener('change', onChange);
      body.addEventListener('keydown', onKey);
      body.addEventListener('contextmenu', onContextMenu);
      body.addEventListener('pointerover', onPointerOver);
      body.addEventListener('pointerleave', closePreview);
      body.addEventListener('scroll', closePreview, {capture: true, passive: true});
      body.addEventListener('dragstart', event => { closePreview(); onDragStart(event); });
      body.addEventListener('dragend', onDragEnd);
      body.addEventListener('dragover', onDragOver);
      body.addEventListener('dragleave', onDragLeave);
      body.addEventListener('drop', onDrop);
      body.addEventListener('pointerdown', event => { if (event.target.closest('input[type=range]')) pointerHeld = true; });
      doc.addEventListener('pointerup', () => {
        if (!pointerHeld) return;
        pointerHeld = false;
        if (renderPending) { renderPending = false; renderActive(); }
      });
      body.querySelector('[data-rvw-file]').addEventListener('change', event => {
        const file = event.target.files?.[0];
        event.target.value = '';
        if (file) uploadImage(KINDS[tab], file, {quiet: true});
      });
      body.querySelector('[data-rvw-import]').addEventListener('change', event => {
        const file = event.target.files?.[0];
        event.target.value = '';
        if (file) importVibeFile(file);
      });
      return panel;
    });
    return panelReady;
  }

  function isOpen() { return !!panel?.isOpen(); }

  /** 열기. `toggle` 이면 같은 탭으로 열려 있을 때 닫는다(런처 단추를 두 번 누르는 손버릇).
   *  `find` = {group, fileHash} - Char Ref 보관함에서 그 그림을 찾아 보여 준다(히스토리 '레퍼런스 정보' 의 [보관함]). */
  function show({tab: nextTab = '', toggle = false, find = null} = {}) {
    return ensurePanel().then(() => {
      // ANIMA · V5 에는 Char Ref 탭뿐 - 무엇을 달라 해도 그 탭(기억된 탭은 그대로 - 4.5 로 돌아가면 그 탭)
      const crOnly = vibeHidden();
      const wanted = crOnly ? 'cr' : (nextTab === 'cr' || nextTab === 'vibe' ? nextTab : tab);
      if (toggle && panel.isOpen() && wanted === (crOnly ? 'cr' : tab)) { panel.close(); return; }
      setTab(wanted, {quiet: true});
      if (find && wanted === 'cr') {
        const state = lib.cr;
        if (crGrouped() && CR_GROUPS.some(([group]) => group === find.group)) state.group = find.group;
        state.filter = 'all';
        state.categoryId = '';
        state.q = String(find.fileHash || '');
        state.selected = String(find.fileHash || '');
      }
      panel.open();
      // 이번 실행 첫 열기는 결과 칸 가운데로(사용자 지시 2026-10-23). 공용 규칙(FN | Result 경계)은 퀵 슬롯 ·
      // 이 알약을 덮었다. 그 뒤(같은 실행 - F5 포함)로는 사용자가 옮긴 자리를 따른다.
      centerOnFirstOpen();
      requestModuleState(KINDS.vibe);
      requestModuleState(KINDS.cr);
      renderAll();
      loadLibrary(true);
    });
  }

  function hide() { panel?.close(); }

  // '이번 실행에 이미 가운데 놓았다' 는 sessionStorage 에 - draggablePanel 의 자리 기억과 같은 수명(앱을 다시 켜면 빈다).
  const CENTERED_KEY = 'naia.refvibe.centered';
  function centerOnFirstOpen() {
    try { if (globalThis.sessionStorage?.getItem(CENTERED_KEY)) return; } catch (_) { /* 못 읽으면 매번 가운데 */ }
    const box = panel.el.getBoundingClientRect();
    const area = doc.querySelector('.viewer-wrapper')?.getBoundingClientRect();
    const host = area && area.width > 0 && area.height > 0
      ? area : {left: 0, top: 0, width: win.innerWidth, height: win.innerHeight};
    const x = host.left + Math.max(0, (host.width - box.width) / 2);
    const y = host.top + Math.max(12, (host.height - box.height) / 2);
    panel.moveTo(Math.round(x), Math.round(y));
    try { globalThis.sessionStorage?.setItem(CENTERED_KEY, '1'); } catch (_) { /* 다음에 또 가운데 */ }
  }

  function setTab(next, {quiet = false} = {}) {
    if (next !== 'vibe' && next !== 'cr') return;
    if (next === 'vibe' && vibeHidden()) next = 'cr';
    const changed = next !== tab;
    if (changed) cropWindow?.close();
    tab = next;
    try { storage?.setItem(TAB_KEY, tab); } catch (_) { /* 기억 못 해도 된다 */ }
    if (!panel) return;
    closeMenu();
    renderAll();
    if (changed && !quiet) loadLibrary(!lib[tab].loaded);
  }

  // ── 그리기 ────────────────────────────────────────────────────────────────
  function renderAll() {
    if (!panel) return;
    renderHead();
    renderActive();
    renderStore();
  }

  function renderHead() {
    const vibeState = getModuleState(KINDS.vibe);
    const crState = getModuleState(KINDS.cr);
    const vibeOn = (vibeState?.frames || []).filter(f => f.is_enabled).length;
    const crOn = (crState?.frames || []).filter(frameOn).length;
    const vibeMax = Number(vibeState?.max_frames || 16);
    panel.slot.querySelectorAll('[data-rvw-tab]').forEach(button => {
      const key = button.dataset.rvwTab;
      button.classList.toggle('on', key === tab);
      button.classList.toggle('is-off', isToolUnsupported(KINDS[key]));
      // ANIMA · V5 에는 Vibe 가 없다 - 흐리게 남기지 않고 뺀다(사용자 지정 2026-11-05 · V5 는 2026-11-19)
      button.hidden = key === 'vibe' && vibeHidden();
      const loaded = (key === 'vibe' ? vibeState : crState)?.frames?.length || 0;
      button.textContent = `${key === 'vibe' ? 'Vibe' : 'Char Ref'} ${key === 'vibe' ? vibeOn : crOn}/${loaded}`;
      button.dataset.naiaTitle = key === 'vibe'
        ? `켜진 Vibe ${vibeOn}개 / 올린 ${loaded}개 (최대 ${vibeMax}개 · 4개까지 추가 Anlas 없음)`
        : `켜진 레퍼런스 ${crOn}개 / 올린 ${loaded}개`;
    });
    const model = panel.slot.querySelector('[data-rvw-model]');
    const current = lib[tab].currentModel || lib.vibe.currentModel || '';
    model.textContent = current;
    model.hidden = !current;
  }

  function frameName(frame) {
    const hash = String(frame.file_hash || '');
    const cached = hash && nameCache.get(hash);
    if (cached) return cached;
    const raw = String(frame.display_name || frame.file_name || hash || '').replace(/\.[a-z0-9]+$/i, '');
    return raw || '(이름 없음)';
  }

  function thumbHtml(frame) {
    if (frame.is_no_image || !frame.thumbnail) return `<span class="rvw-th is-empty" aria-hidden="true">enc</span>`;
    return `<img class="rvw-th" src="data:image/jpeg;base64,${frame.thumbnail}" alt="">`;
  }

  function renderActive() {
    if (!panel) return;
    if (pointerHeld) { renderPending = true; return; }
    const host = panel.body.querySelector('[data-rvw-active]');
    const moduleId = KINDS[tab];
    const scrollTop = host.querySelector('.rvw-rows')?.scrollTop || 0;
    if (isToolUnsupported(moduleId)) {
      host.innerHTML = `<div class="rvw-notice">${tab === 'vibe' ? 'Vibe Transfer' : 'Character Reference'} 는 지금 모델에서 쓰지 않습니다. `
        + `${tab === 'vibe' ? 'V4 / V4.5' : 'V4.5 / V5'} 모델을 고르면 쓸 수 있습니다.</div>`;
      return;
    }
    if (tab === 'cr' && isAnima()) {
      renderAnimaActive(host, scrollTop);
      return;
    }
    if (tab === 'cr' && isInteractive()) {
      host.innerHTML = `<div class="rvw-notice">Interactive 에서는 캐릭터 헤더의 [Reference] 가 레퍼런스를 맡습니다.</div>`;
      return;
    }
    const state = getModuleState(moduleId) || {};
    const frames = state.frames || [];
    const tools = tab === 'vibe'
      ? `<button type="button" class="rvw-btn" data-rvw-act="upload" data-naia-title="이미지를 올립니다 - 쓰려면 인코딩(2 Anlas)이 필요합니다">+ 업로드</button>`
        + `<button type="button" class="rvw-btn" data-rvw-act="paste">붙여넣기</button>`
        + `<button type="button" class="rvw-btn" data-rvw-act="import" data-naia-title=".naiv4vibe / .naiv4vibebundle - 이미 인코딩된 파일이라 Anlas 를 쓰지 않습니다">Import</button>`
        + `<label class="rvw-check" data-naia-title="켜진 Vibe 들의 강도 합을 1로 맞춥니다"><input type="checkbox" data-rvw-normalize${state.normalize ? ' checked' : ''}> Normalize</label>`
      : `<button type="button" class="rvw-btn" data-rvw-act="upload">+ 업로드</button>`
        + `<button type="button" class="rvw-btn" data-rvw-act="paste">붙여넣기</button>`;
    const notices = [];
    if (tab === 'vibe') {
      const extra = Number(state.extra_cost_count || 0);
      if (extra > 0) notices.push(`5개 이상 켜면 Anlas 가 더 듭니다(추가 ${extra}개).`);
      if (state.strength_warning) notices.push(`켜진 강도 합이 ${Number(state.strength_total || 0).toFixed(2)} 입니다 - Normalize 를 켜거나 강도를 낮추세요.`);
    }
    const profile = state.cr_profile || CR_PROFILE_FALLBACK;
    const rows = frames.map((frame, index) => (tab === 'vibe' ? vibeRow(frame, index) : crRow(frame, index, profile))).join('');
    const max = tab === 'vibe' ? Number(state.max_frames || 16) : 0;
    if (tab === 'cr' && frames.some(frame => frame.is_blocked)) {
      notices.push('Outfit 은 V5 전용 - 이 모델에선 꺼 둡니다(V5 면 다시 켜짐).');
    }
    host.innerHTML = `<div class="rvw-sec"><span class="rvw-sec-t">활성</span><span class="rvw-sec-n">${frames.length}${max ? ` / ${max}` : ''}</span>`
      + `<span class="rvw-sec-tools">${tools}</span></div>`
      + notices.map(text => `<div class="rvw-notice is-warn">${escHtml(text)}</div>`).join('')
      + (frames.length
        ? `<div class="rvw-rows">${rows}</div>`
        : `<div class="rvw-empty">아래 STORAGE 에서 고르거나, 이미지를 올리거나 붙여 넣으세요.</div>`);
    const list = host.querySelector('.rvw-rows');
    if (list) list.scrollTop = scrollTop;
  }

  // ── ANIMA 참조(Ref Adapter v2 · 사용자 지정 2026-11-05) ─────────────────────
  //  - 칸은 Char Ref 그대로(서버가 모드별 파일로 NAI 와 따로 둔다). 켤 수 있는 수 = anima.max_refs(3).
  //  - 여러 장은 서버가 왼쪽부터 나란히 붙여 한 장으로 보낸다 - 켠 칸의 목록 차례(R1 -> R3)대로 왼쪽 · 가운데 · 오른쪽 표시
  //    (서버도 같은 차례 - 켠 시각 차례가 아니다. 자리를 바꾸려면 칸 차례를 바꾼다).
  //  - 설정은 칸마다가 아니라 하나(anima.settings · 기본값 = 제작자 기본값 4.5 + APG).
  //  - 추가 구성 요소가 없으면 [받기] 만 보인다(POST /api/anima-engine/ref-adapter/install · 이 PC 에서만).
  let animaMore = false;
  let addonTimer = 0;
  const ANIMA_SLIDERS = {
    ref_guidance: {label: '참조 세기', min: 1, max: 10, step: 0.1, digits: 1,
      tip: '참조 그림을 얼마나 따를지(ref_guidance) - 1 = 참조 뺀 계산 없음(빠르다) · 높을수록 참조 쪽'},
    ref_end: {label: '끝 지점', min: 0, max: 1, step: 0.05, digits: 2,
      tip: '참조 세기를 언제까지 쓸지(전체 과정의 비율) - 생김새 · 그림체는 앞쪽에서 정해진다'},
    ref_megapixels: {label: '참조 크기', min: 0.25, max: 2, step: 0.05, digits: 2,
      tip: '참조 그림을 이 넓이(MP)로 줄여 읽는다 - 비율은 그대로'},
    strength: {label: '어댑터 강도', min: 0, max: 2, step: 0.05, digits: 2,
      tip: 'Ref Adapter 가중치의 세기'},
  };

  function animaSlider(key, value) {
    const spec = ANIMA_SLIDERS[key];
    const scale = Math.round(1 / spec.step);
    const number = Number(value);
    return `<div class="rvw-line"><span class="rvw-k" data-naia-title="${escHtml(spec.tip)}">${spec.label}</span>`
      + `<input type="range" class="rvw-range is-wide" min="${Math.round(spec.min * scale)}" max="${Math.round(spec.max * scale)}" step="1"`
      + ` value="${Math.round(number * scale)}" data-rvw-anima="${key}" data-scale="${scale}" data-digits="${spec.digits}">`
      + `<span class="rvw-v" data-rvw-anima-out="${key}">${fmt(number, spec.digits)}</span></div>`;
  }

  // 구성 요소 이름 = 원저자 페이지 링크(사용자 지시 2026-11-05). https 만 - 그 밖의 값은 글자로만.
  // data-open-external = app.js 가 가로채 시스템 브라우저로 연다(Electron 의 _blank 는 앱 안 팝업이 된다).
  function addonNameHtml(item) {
    const name = escHtml(item?.name || '');
    const url = String(item?.url || '');
    if (!/^https:\/\//i.test(url)) return name;
    return `<a class="rvw-link" href="${escHtml(url)}" target="_blank" rel="noopener noreferrer" data-open-external`
      + ` title="${escHtml(url)}">${name}</a>`;
  }

  function animaAddonHtml(addon) {
    const state = String(addon.state || 'idle');
    const licenses = (addon.licenses || []).map(item => `${addonNameHtml(item)} - ${escHtml(item.license)}`).join(' · ');
    const action = state === 'installing'
      ? `<span class="rvw-hint">${escHtml(addon.message || '받는 중…')} ${Number(addon.percent || 0)}%</span>`
      : `<button type="button" class="rvw-btn is-accent" data-rvw-act="addoninstall">${state === 'failed' ? '다시 받기' : '받기'}</button>`;
    return `<div class="rvw-sec"><span class="rvw-sec-t">CHAR REF · ANIMA</span></div>`
      + `<div class="rvw-addon"><div>Character Ref 는 추가 구성 요소(Ref Adapter v2)가 필요합니다.</div>`
      + `<div class="rvw-hint">약 ${Number(addon.download_mb || 0)} MB · ${licenses}</div>`
      + `<div class="rvw-line">${action}</div>`
      + (state === 'failed' ? `<div class="rvw-notice is-warn">${escHtml(addon.message || '')} ${escHtml(addon.error || '')}</div>` : '')
      + `</div>`;
  }

  function pollAddon(addon) {
    win.clearTimeout(addonTimer);
    if (addon?.state !== 'installing') return;
    addonTimer = win.setTimeout(() => requestModuleState(KINDS.cr), 1000);
  }

  // ── 칸마다 캐릭터 프롬프트(사용자 지시 2026-11-05 · 목업대로) ──
  //  [캐릭터 ▾ / +] 를 누르면 아래에 글칸 - 그림에 저장(NAI 보관함의 '캐릭터 프롬프트' 와 같은 값 · 같은 라우트).
  //  생성할 때 백엔드가 프롬프트 끝에 싣는다(사용자 지시 2026-11-06 · core/anima_engine/reference.py) - 1장 =
  //  (character at center: …:0.8) · 여러 장 = 칸 차례대로 'the girl on the left is a girl with …'. 칸은 끌어 순서를 바꾼다.
  const acpOpen = new Set();      // 펼친 그림(file_hash) - 칸 차례가 바뀌어도 따라간다
  const acpDrafts = new Map();    // file_hash -> 치는 중 · 저장 중인 글(상태가 같은 글을 돌려줄 때까지)
  const acpSaving = new Map();    // file_hash -> 보내는 중인 글

  function acpText(frame) {
    const hash = String(frame.file_hash || '');
    return acpDrafts.has(hash) ? acpDrafts.get(hash) : String(frame.character_prompt || '');
  }

  function animaFrame(hash) {
    return (getModuleState(KINDS.cr)?.frames || []).find(frame => String(frame.file_hash || '') === hash) || null;
  }

  function acpChip(frame) {
    const hash = String(frame.file_hash || '');
    if (!hash) return '';
    const has = !!acpText(frame).trim();
    const open = acpOpen.has(hash);
    const cls = has ? (open ? ' on' : '') : ' is-new';
    const label = has ? `캐릭터 ${open ? '▴' : '▾'}` : '캐릭터 +';
    return `<button type="button" class="rvw-chip${cls}" data-rvw-acp="${escHtml(hash)}"`
      + ` data-naia-title="이 그림의 캐릭터 프롬프트 - 생성할 때 프롬프트 끝에 싣습니다">${label}</button>`;
  }

  function acpDetail(frame) {
    const hash = String(frame.file_hash || '');
    if (!hash || !acpOpen.has(hash)) return '';
    const h = escHtml(hash);
    return `<div class="rvw-detail" data-rvw-acp-detail="${h}">`
      + `<span class="rvw-hint">캐릭터 프롬프트 (이 그림에 저장)</span>`
      + `<textarea class="rvw-cp-text" rows="3" spellcheck="false" data-rvw-acp-text="${h}"`
      + ` placeholder="girl, pink eyes, long hair, twintails …">${escHtml(acpText(frame))}</textarea>`
      + `<span class="rvw-hint">생성할 때 실음 - 1장 = (character at center: …:0.8) · 여러 장 = the girl on the left is a girl with …</span></div>`;
  }

  async function saveAnimaPrompt(hash) {
    const frame = animaFrame(hash);
    if (!frame || !acpDrafts.has(hash)) return true;
    const text = String(acpDrafts.get(hash) || '').trim();
    if (text === String(frame.character_prompt || '').trim()) return true;
    // 글칸을 떠나며(change) 한 번 · 바로 누른 단추에서 또 한 번 - 같은 글이 이미 가는 중이면 다시 보내지 않는다
    if (acpSaving.get(hash) === text) return true;
    acpSaving.set(hash, text);
    try {
      // 네거티브는 이 줄에 칸이 없다 - 저장된 것을 그대로 돌려보내 지우지 않는다
      await saveCharacterPrompt(hash, text, String(frame.character_uc || ''));
      requestModuleState(KINDS.cr);
      return true;
    } catch (error) {
      showToast(`캐릭터 프롬프트를 저장하지 못했습니다: ${error.message || error}`, 'error');
      return false;
    } finally {
      if (acpSaving.get(hash) === text) acpSaving.delete(hash);
    }
  }

  // 11-05 판 [불러오기] 가 선행 고정에 넣은 덩어리 - 이제는 생성할 때 실으니 남아 있으면 두 번 들어간다
  function stripOldPrefixBlocks() {
    const prefix = readPrefix();
    if (prefix == null) { showToast('선행 고정 칸을 읽지 못했습니다 - 잠시 뒤 다시 누르세요', 'error'); return; }
    if (!findOldBlocks(prefix).length) { renderActive(); return; }
    if (writePrefix(stripOldBlocks(prefix)) === false) { showToast('연결이 끊겨 선행 고정 칸을 고치지 못했습니다', 'error'); return; }
    showToast('선행 고정에서 옛 캐릭터 덩어리를 지웠습니다', 'info');
    win.setTimeout(() => renderActive(), 400);
  }

  function renderAnimaActive(host, scrollTop) {
    // 치는 중인 글칸은 다시 그린 뒤에도 초점 · 커서를 돌려준다(상태는 설치 진행 · 다른 탭에서 수시로 온다)
    const typing = doc.activeElement?.matches?.('[data-rvw-acp-text]') && host.contains(doc.activeElement)
      ? {hash: doc.activeElement.dataset.rvwAcpText, start: doc.activeElement.selectionStart,
        end: doc.activeElement.selectionEnd, top: doc.activeElement.scrollTop}
      : null;
    renderAnimaRows(host, scrollTop);
    if (!typing) return;
    const box = [...host.querySelectorAll('[data-rvw-acp-text]')].find(el => el.dataset.rvwAcpText === typing.hash);
    if (!box) return;
    box.focus();
    try { box.setSelectionRange(typing.start, typing.end); } catch (_) {}
    box.scrollTop = typing.top;
  }

  function renderAnimaRows(host, scrollTop) {
    const state = getModuleState(KINDS.cr) || {};
    const anima = state.anima || {};
    const addon = anima.addon || {};
    pollAddon(addon);
    if (!addon.installed) {
      host.innerHTML = animaAddonHtml(addon);
      return;
    }
    const frames = state.frames || [];
    const max = Number(anima.max_refs || 3);
    const on = frames.map((frame, index) => ({frame, index})).filter(item => item.frame.is_enabled);
    const places = on.length === 2 ? ['왼쪽', '오른쪽'] : (on.length >= 3 ? ['왼쪽', '가운데', '오른쪽'] : []);
    const place = new Map(on.map((item, i) => [item.index, places[i] || '']));
    const focusedHash = doc.activeElement?.dataset?.rvwAcpText || '';
    frames.forEach(frame => {
      const hash = String(frame.file_hash || '');
      // 저장된 글이 돌아왔으면 초안을 놓는다(치는 중인 칸은 그대로)
      if (acpDrafts.has(hash) && hash !== focusedHash
          && String(acpDrafts.get(hash)).trim() === String(frame.character_prompt || '').trim()) acpDrafts.delete(hash);
    });
    const rows = frames.map((frame, index) => {
      const live = frame.is_enabled ? ' is-live' : ' is-off';
      const where = place.get(index);
      const hash = escHtml(String(frame.file_hash || ''));
      // 칸을 끌어 순서를 바꾼다 - 붙이는 차례 = left/middle/right(백엔드 move_frame · 해시로 지목)
      return `<div class="rvw-row${live}" data-rvw-row="${index}" data-rvw-rowdrag="${hash}" draggable="true">`
        + `<span class="rvw-grip" aria-hidden="true" data-naia-title="끌어서 순서 바꾸기 - 위 칸이 왼쪽">⠿</span>`
        + `<button type="button" class="rvw-en" data-rvw-en="${index}" aria-label="${frame.is_enabled ? '끄기' : '켜기'}">${frame.is_enabled ? '✔' : '✘'}</button>`
        + thumbHtml(frame)
        + `<span class="rvw-name">R${index + 1} · ${escHtml(frameName(frame))}</span>`
        + (where ? `<span class="rvw-pos">${where}</span>` : '')
        + acpChip(frame)
        + `<button type="button" class="rvw-x is-remove" data-rvw-remove="${index}" aria-label="빼기" data-naia-title="활성 칸에서 뺍니다 - 보관함에는 남습니다"><span aria-hidden="true">−</span>빼기</button></div>`
        + acpDetail(frame);
    }).join('');
    const settings = anima.settings || {};
    const tools = `<button type="button" class="rvw-btn" data-rvw-act="upload">+ 업로드</button>`
      + `<button type="button" class="rvw-btn" data-rvw-act="paste">붙여넣기</button>`;
    const sendPrompts = anima.character_prompts !== false;
    const notice = on.length >= 2
      ? `<div class="rvw-notice is-warn">${on.length}장을 위 칸부터 왼쪽에 나란히 붙여 보냅니다 - 끌어서 순서를 바꾸면 자리도 바뀝니다.`
        + ` 장면 프롬프트에 인원수(${on.length}girls · 1girl, 1boy 등)를 적으세요${sendPrompts ? '' : ' · 캐릭터 프롬프트를 싣지 않으니 누가 어느 쪽인지 직접 적으세요'}.</div>`
      : '';
    // Euler + SPD 를 골랐어도 참조를 켜면 그 생성은 Spectrum 만(사용자 지정 2026-11-06 - 참조 2장에서 구도가 무너졌다)
    const spdNotice = on.length && getSampler() === 'euler_spd'
      ? `<div class="rvw-notice is-warn">샘플러가 euler + SPD 여도 참조를 켠 생성은 SPD 가속을 끄고 Spectrum 만 씁니다.</div>` : '';
    // 옛 [불러오기] 덩어리가 선행 고정에 남아 있으면 알린다(켠 칸이 있을 때만 - 없으면 생성에 상관없다)
    const prefix = on.length ? readPrefix() : null;
    const oldBlocks = prefix == null ? 0 : findOldBlocks(prefix).length;
    const oldNotice = oldBlocks && sendPrompts
      ? `<div class="rvw-notice is-warn">선행 고정에 옛 (character at center: …) 덩어리가 ${oldBlocks}개 남아 있습니다 - 이제는 생성할 때 실으니 두 번 들어갑니다.`
        + ` <button type="button" class="rvw-btn" data-rvw-act="stripold">지우기</button></div>`
      : '';
    const promptOpt = `<label class="rvw-line rvw-opt" data-naia-title="켠 칸의 캐릭터 프롬프트를 생성할 때 프롬프트 끝에 싣습니다 - 선행 고정은 고치지 않습니다">`
      + `<input type="checkbox" data-rvw-anima-opt="character_prompts"${sendPrompts ? ' checked' : ''}>`
      + `<span>캐릭터 프롬프트 싣기</span></label>`;
    const corrections = [['apg', 'APG'], ['rescale', 'Rescale'], ['none', '끔']]
      .map(([value, label]) => `<option value="${value}"${value === settings.correction ? ' selected' : ''}>${label}</option>`).join('');
    const more = animaMore
      ? `<div class="rvw-line"><span class="rvw-k" data-naia-title="높은 CFG · 참조 세기에서 색이 타지 않게 잡는다">보정</span>`
        + `<select class="rvw-sel" data-rvw-anima-sel="correction">${corrections}</select>`
        + `<button type="button" class="rvw-btn" data-rvw-act="animareset" data-naia-title="참조 세기 4.5 · APG · 끝 1.00 · 크기 1.00 · 강도 1.00 (제작자 기본값)">기본값</button></div>`
        + animaSlider('ref_end', settings.ref_end) + animaSlider('ref_megapixels', settings.ref_megapixels)
        + animaSlider('strength', settings.strength)
      : '';
    host.innerHTML = `<div class="rvw-sec"><span class="rvw-sec-t">활성</span><span class="rvw-sec-n">${on.length} / ${max}</span>`
      + `<span class="rvw-sec-tools">${tools}</span></div>`
      + notice + spdNotice + oldNotice
      + (frames.length
        ? `<div class="rvw-rows">${rows}</div>`
        : `<div class="rvw-empty">아래 STORAGE 에서 고르거나, 이미지를 올리거나 붙여 넣으세요.</div>`)
      + `<div class="rvw-anima">` + promptOpt
      + animaSlider('ref_guidance', settings.ref_guidance).replace('</div>',
        `<button type="button" class="rvw-btn" data-rvw-act="animamore">${animaMore ? '접기 ▴' : '더 보기 ▾'}</button></div>`)
      + more + `</div>`;
    const list = host.querySelector('.rvw-rows');
    if (list) list.scrollTop = scrollTop;
  }

  function fmt(value, digits = 2) {
    const number = Number(value);
    return Number.isFinite(number) ? number.toFixed(digits) : '0.00';
  }

  function encodedKeys(frame) {
    return (frame.encoding_keys || []).map(Number).filter(Number.isFinite).sort((a, b) => a - b);
  }

  function vibeRow(frame, index) {
    const key = `vibe:${index}`;
    const open = openRows.has(key);
    const rs = fmt(frame.reference_strength);
    const ie = fmt(frame.information_extracted);
    const keys = encodedKeys(frame);
    const hasIe = keys.some(k => Math.abs(k - Number(ie)) < 1e-6);
    const live = frame.is_enabled ? ' is-live' : ' is-off';
    const encoding = frame.encoding_in_progress ? ' is-busy' : '';
    const head = `<div class="rvw-row${live}${encoding}" data-rvw-row="${index}">`
      + `<button type="button" class="rvw-en" data-rvw-en="${index}" aria-label="${frame.is_enabled ? '끄기' : '켜기'}">${frame.is_enabled ? '✔' : '✘'}</button>`
      + thumbHtml(frame)
      + `<button type="button" class="rvw-name" data-rvw-open="${index}">V${index + 1} · ${escHtml(frameName(frame))}</button>`
      + `<span class="rvw-k">RS</span>`
      + `<input type="range" class="rvw-range" min="-100" max="100" step="1" value="${Math.round(Number(rs) * 100)}" data-rvw-rs="${index}">`
      + `<span class="rvw-v" data-rvw-rs-out="${index}">${rs}</span>`
      + `<button type="button" class="rvw-ie${hasIe ? '' : ' is-pending'}" data-rvw-open="${index}" data-naia-title="${hasIe ? '이 IE 로 인코딩되어 있습니다' : '이 IE 는 아직 인코딩되지 않았습니다 - 펼쳐서 인코딩'}">IE ${ie}</button>`
      + `<button type="button" class="rvw-x is-remove" data-rvw-remove="${index}" aria-label="빼기" data-naia-title="활성 칸에서 뺍니다 - 보관함에는 남습니다"><span aria-hidden="true">−</span>빼기</button></div>`;
    if (!open) return head;
    const chips = keys.map(k => `<button type="button" class="rvw-chip${Math.abs(k - Number(ie)) < 1e-6 ? ' on' : ''}" data-rvw-iechip="${index}" data-ie="${fmt(k)}">${fmt(k)}</button>`).join('');
    const locked = frame.is_no_image || frame.no_source;
    const canEncode = frame.can_encode !== false && !locked && !frame.is_naid3 && !frame.encoding_in_progress;
    const detail = `<div class="rvw-detail" data-rvw-detail="${index}">`
      + `<div class="rvw-line"><span class="rvw-k">RS</span><input type="number" class="rvw-num" min="-1" max="1" step="0.01" value="${rs}" data-rvw-rsnum="${index}">`
      + `<span class="rvw-k">IE</span>`
      + (locked
        ? `<span class="rvw-hint">원본 이미지가 없어 인코딩된 IE 만 고릅니다</span>`
        : `<input type="range" class="rvw-range is-wide" min="1" max="100" step="1" value="${Math.round(Number(ie) * 100)}" data-rvw-ie="${index}">`
          + `<span class="rvw-v" data-rvw-ie-out="${index}">${ie}</span>`)
      + `</div><div class="rvw-line">${chips}`
      + (canEncode
        ? `<button type="button" class="rvw-btn is-accent${hasIe ? ' is-hidden' : ''}" data-rvw-encode="${index}" data-ie="${ie}">IE ${ie} 인코딩 (2 Anlas)</button>`
        : (frame.encoding_in_progress ? `<span class="rvw-hint">인코딩 중…</span>`
          // 못 하는 이유를 말한다(토큰 없음 등) - 단추만 사라지면 고장으로 보인다. 원본 없는 Vibe 는 위 줄이 이미 말한다.
          : (locked ? '' : `<span class="rvw-hint">${escHtml(String(frame.encoding_unavailable_reason || '지금은 인코딩할 수 없습니다'))}</span>`)))
      + `</div></div>`;
    return head + detail;
  }

  // V5 Precise Reference(2026-11-25): 캐릭터 칸만 유형 고르기 + 같은 옷 유지(V5) · Strength 상한 = 모델(V5 5 · 4.5 1)
  //  · Fidelity 는 그 모델이 쓸 때만(V5 웹은 숨긴다). 값을 모델 상한으로 자르는 것은 서버의 요청 목이 한다.
  //  조작은 펼치지 않고 줄마다 다 보인다(사용자 지시 2026-11-25 - 공홈 Precise Reference 처럼 한 번에 제어).
  function crRow(frame, index, profile = CR_PROFILE_FALLBACK) {
    const live = frameOn(frame) ? ' is-live' : ' is-off';
    const type = String(frame.reference_type || 'character&style');
    const isChar = crIsCharType(type);
    const shownType = isChar ? crCharBase(type) : type;
    const max = Math.max(1, Number(profile.strength_max) || 1);
    const strength = Math.min(max, Number(frame.strength));
    const choices = [['character&style', 'Char&Style'], ['character', 'Character'], ['style', 'Style']];
    // Outfit 은 V5 만(웹도 V4.5 드롭다운엔 없다) - 이미 Outfit 인 칸은 V4.5 에서도 보이되 'V5 전용' 으로.
    if (profile.outfit) choices.push(['costume', 'Outfit']);
    else if (type === 'costume') choices.push(['costume', 'Outfit (V5 전용)']);
    const options = choices
      .map(([value, label]) => `<option value="${value}"${value === shownType ? ' selected' : ''}>${label}</option>`).join('');
    const typeCell = `<select class="rvw-sel is-crtype" data-rvw-type="${index}" aria-label="종류">${options}</select>`;
    // 한 줄 = [켜기] [썸네일] [종류] [Strength 슬라이더] [값] [빼기](사용자 지시 2026-11-25 · 이름은 썸네일 툴팁).
    // 둘째 줄은 있을 때만 - '같은 옷 유지'(V5 캐릭터 종류) · Fidelity(V4.5).
    const slider = (name, value, top) => `<input type="range" class="rvw-range is-wide" min="0" max="${Math.round(top * 20)}" step="1"`
      + ` value="${Math.round(Number(value) * 20)}" data-rvw-cr="${name}" data-index="${index}" aria-label="${name === 'strength' ? 'Strength' : 'Fidelity'}">`
      + `<input type="number" class="rvw-num is-cr" min="0" max="${top}" step="0.05" value="${fmt(value)}"`
      + ` data-rvw-crnum="${name}" data-index="${index}" data-max="${top}" aria-label="${name === 'strength' ? 'Strength' : 'Fidelity'}">`;
    const keep = isChar && profile.outfit
      ? `<label class="rvw-check" data-naia-title="켜면 그림 속 옷도 따라 그립니다(Prefer same outfit)">`
        + `<input type="checkbox" data-rvw-keep="${index}"${crKeepOutfit(type) ? ' checked' : ''}> 같은 옷 유지</label>`
      : '';
    const fidelity = profile.fidelity
      ? `<div class="rvw-line is-crfid"><span class="rvw-k">Fidelity</span>${slider('fidelity', frame.fidelity, 1)}<span class="rvw-x-pad"></span></div>`
      : '';
    const sub = keep || fidelity;
    const name = `R${index + 1} · ${escHtml(frameName(frame))}`;
    const head = `<div class="rvw-row is-cr${live}${sub ? ' has-sub' : ''}" data-rvw-row="${index}">`
      + (frame.is_blocked
        ? `<button type="button" class="rvw-en" disabled aria-label="V5 전용" data-naia-title="Outfit 은 V5 전용 - V5 로 바꾸면 다시 켜집니다">✘</button>`
        : `<button type="button" class="rvw-en" data-rvw-en="${index}" aria-label="${frame.is_enabled ? '끄기' : '켜기'}">${frame.is_enabled ? '✔' : '✘'}</button>`)
      + `<span class="rvw-crth" data-rvw-crth="${index}" aria-label="${name}">${thumbHtml(frame)}</span>`
      + typeCell
      + slider('strength', strength, max)
      + `<button type="button" class="rvw-x is-remove" data-rvw-remove="${index}" aria-label="빼기" data-naia-title="활성 칸에서 뺍니다 - 보관함에는 남습니다"><span aria-hidden="true">−</span>빼기</button></div>`;
    return head + (sub
      ? `<div class="rvw-crsub${live}" data-rvw-cr-detail="${index}">${keep ? `<div class="rvw-line">${keep}</div>` : ''}${fidelity}</div>`
      : '');
  }


  // ── STORAGE ───────────────────────────────────────────────────────────────
  // 왼쪽 = 카테고리 칸(전체 · ★ · 카테고리들 · 미분류 · ◆ 클러스터) · 오른쪽 = 썸네일 격자(사용자 지시 2026-10-23 · Snapshot 창처럼).
  //  - 카테고리 = 정리용 폴더. 한 항목은 한 카테고리. 썸네일을 끌어 놓으면 **옮긴다** · 카테고리끼리 끌어 순서를 바꾼다.
  //  - 클러스터 = Vibe 묶음(번들 · 멤버마다 IE · RS · 켜짐). 카테고리 칸엔 `◆ 클러스터` 한 줄만 - 많아져도 칸이 안 길어진다.
  //    고르면 오른쪽이 클러스터 목록 → 누르면 멤버 편집. Vibe 전용.
  const DND_ITEM = 'application/x-naia-refvibe-item';
  const DND_CAT = 'application/x-naia-refvibe-category';
const DND_ROW = 'application/x-naia-refvibe-row';      // ANIMA 활성 칸 순서(끌어 놓기 · 2026-11-06)
  const CLUSTER_NAME = /^[A-Za-z0-9가-힣ㄱ-ㅎㅏ-ㅣ]+$/;   // `vibe:이름` 트리거에 쓰인다(vibe_cluster_resolver 와 같은 규칙)
  const clusters = {list: [], loading: false, loaded: false, error: '', openId: '', seq: 0};
  let drag = null;                       // {type: 'item'|'cat', hash?, id?}

  function inClusters() { return tab === 'vibe' && lib.vibe.filter === 'clusters'; }

  // ── 상위 분류(사용자 지시 2026-11-25) ──
  //  캐릭터는 한 번 쓰고 마는 일이 많고 의상 · 스타일은 거듭 쓴다 - 셋을 나눠 각자 폴더로 묶는다.
  //  프롬프트에서는 분류 -> 폴더 -> 그림으로 부른다: `ref:분류:이름[:강도]` · `ref:분류:__폴더__` · `ref:분류:__*폴더__`
  //  · 분류 전체 `ref:__분류__`(강도 생략 = 1.0 · 사용자 2026-11-25 - 폴더는 분류에 속한다).
  //  분류는 보관 그림의 자기 필드 - 활성 칸의 종류 드롭다운과 따로다. ANIMA(Ref Adapter)는 종류가 없어 나누지 않는다.
  const CR_GROUPS = [['character', '캐릭터'], ['outfit', '의상'], ['style', '스타일']];
  function crGrouped() { return tab === 'cr' && !isAnima(); }
  function groupLabel(group) { return (CR_GROUPS.find(([g]) => g === group) || [])[1] || group; }

  function groupTabsHtml() {
    if (!crGrouped()) return '';
    const state = lib.cr;
    const counts = state.groupCounts || {};
    return CR_GROUPS.map(([group, label]) => `<button type="button" class="rvw-chip rvw-grp${state.group === group ? ' on' : ''}" data-rvw-group="${group}">`
      + `${label}<b>${counts[group] ?? ''}</b></button>`).join('');
  }

  /** 이 보관 그림을 프롬프트에서 부르는 말 - 늘 분류 이름으로(`ref:캐릭터:이름` · 사용자 2026-11-25).
   *  이름에 `:` `,` 가 있으면 해시 앞 8자로. */
  function refCall(item) {
    // 서버가 정한 호출이 있으면 그것(이름 겹침 · 해시 충돌까지 생성과 같은 규칙 · Codex 리뷰 2차)
    if (typeof item.ref_call === 'string') return item.ref_call;
    const folder = CR_GROUPS.find(([g]) => g === item.group)?.[1] || '';
    if (!folder) return '';
    const name = itemName(item);
    const unnamed = !name || name === String(item.file_hash || '');   // 이름 없는 그림은 해시 앞 8자로 짧게
    const safe = !unnamed && !/[:,]/.test(name) ? name : String(item.file_hash || '').slice(0, 8);
    return `ref:${folder}:${safe}`;
  }

  // ── 호출 프롬프트(사용자 지시 2026-11-25) ── `ref:` 로 부르면 부른 자리에 넣는 글.
  //  캐릭터 그림 = 캐릭터 프롬프트(부른 캐릭터 슬롯을 대치) · 의상 · 스타일 = 호출 프롬프트(부른 자리에) · 네거티브는 끝에.
  //  켜기 = '호출시 추가 프롬프트 적용'(글이 있으면 켜짐). 저장 = 보관함 색인의 call_prompt · call_uc · call_prompt_on.
  function itemGroup(item) {
    return String(item.group || lib.cr.group || 'character');
  }

  function callTextOf(item) {
    return itemGroup(item) === 'character'
      ? [String(item.character_prompt || ''), String(item.character_uc || '')]
      : [String(item.call_prompt || ''), String(item.call_uc || '')];
  }

  function hasCallText(item) {
    const [prompt, uc] = callTextOf(item);
    return !!(prompt.trim() || uc.trim());
  }

  async function editCallPrompt(item, body) {
    const data = await api('/api/ref-vibe/library/item', {method: 'POST',
      body: {kind: API_KIND.cr, file_hash: item.file_hash, model: lib.cr.model, ...body}});
    replaceCrItem(data.item || data);
    return data;
  }

  async function setCallPromptOn(item, on) {
    try {
      await editCallPrompt(item, {call_prompt_on: on});
      showToast(on ? `${itemName(item)} - 부르면 글도 넣습니다` : `${itemName(item)} - 부르면 그림만 붙습니다`, 'info');
    } catch (error) {
      showToast(`바꾸지 못했습니다: ${error.message || error}`, 'error');
      renderStore();
    }
  }

  async function copyCall(item) {
    const call = refCall(item);
    if (!call) return;
    try {
      await win.navigator.clipboard.writeText(call);
      showToast(`복사했습니다 - ${call}`, 'success');
    } catch (_) {
      showToast(call, 'info');
    }
  }

  function renderStore() {
    if (!panel) return;
    const host = panel.body.querySelector('[data-rvw-store]');
    const state = lib[tab];
    // 틀(머리줄 · 검색칸 · 두 칸)은 탭이 바뀔 때만 새로 짓는다. 치는 중에 목록이 오면 검색칸이 통째로 갈려
    // 초점을 잃었다 - 칸 안쪽만 갈아 끼운다.
    if (host.dataset.tab !== tab || !host.querySelector('[data-rvw-grid]')) {
      host.dataset.tab = tab;
      host.innerHTML = `<div class="rvw-sec"><span class="rvw-sec-t">STORAGE</span><span class="rvw-grps" data-rvw-grps></span>`
        + `<span class="rvw-sec-m" data-rvw-models></span>`
        + `<span class="rvw-sec-tools"><input type="search" class="rvw-q" placeholder="이름 검색" spellcheck="false" autocomplete="off" data-rvw-q>`
        + `<span data-rvw-sortwrap><select class="rvw-sel" data-rvw-sort>`
        + [['recent', '최근순'], ['used', '사용순'], ['name', '이름순']].map(([v, l]) => `<option value="${v}">${l}</option>`).join('')
        + `</select></span></span></div>`
        + `<div class="rvw-split"><div class="rvw-cats" data-rvw-cats></div>`
        + `<div class="rvw-grid" data-rvw-grid></div></div>`
        + `<div data-rvw-pickhost></div>`;
      host.querySelector('[data-rvw-grid]').addEventListener('scroll', onGridScroll, {passive: true});
    }
    const models = tab === 'vibe' && state.models.length > 1 && !inClusters()
      ? `<select class="rvw-sel" data-rvw-libmodel>${state.models.map(m => `<option value="${escHtml(m.key)}"${m.key === state.model ? ' selected' : ''}>${escHtml(m.key)} ${m.count}</option>`).join('')}</select>`
      : (state.model && !inClusters() ? `<span class="rvw-sec-n">${escHtml(state.model)}</span>` : '');
    host.querySelector('[data-rvw-models]').innerHTML = models;
    host.querySelector('[data-rvw-grps]').innerHTML = groupTabsHtml();
    const input = host.querySelector('[data-rvw-q]');
    input.placeholder = inClusters() ? '클러스터 이름' : '이름 검색';
    const q = inClusters() ? (clusters.q || '') : state.q;
    if (doc.activeElement !== input && input.value !== q) input.value = q;
    host.querySelector('[data-rvw-sortwrap]').hidden = inClusters();
    host.querySelector('[data-rvw-sort]').value = state.sort;
    host.querySelector('[data-rvw-cats]').innerHTML = categoriesHtml();
    const grid = host.querySelector('[data-rvw-grid]');
    const gridTop = grid.scrollTop;
    grid.classList.toggle('is-list', inClusters());
    grid.innerHTML = inClusters() ? clustersHtml() : gridHtml();
    grid.scrollTop = gridTop;
    host.querySelector('[data-rvw-pickhost]').innerHTML = inClusters() ? '' : selectionBar();
  }

  function categoriesHtml() {
    const state = lib[tab];
    const counts = state.counts || {};
    const catCounts = counts.categories || {};
    const row = (filter, id, label, count, {drop = null, draggable = false, cls = ''} = {}) => {
      const on = state.filter === filter && (filter !== 'category' || state.categoryId === id);
      return `<button type="button" class="rvw-cat${on ? ' on' : ''}${cls}" data-rvw-filter="${filter}" data-cat="${escHtml(id)}"`
        + (drop !== null ? ` data-rvw-drop="${escHtml(drop)}"` : '')
        + (draggable ? ` draggable="true" data-rvw-catdrag="${escHtml(id)}"` : '')
        + `><span class="rvw-cat-t">${escHtml(label)}</span><b>${count ?? ''}</b></button>`;
    };
    let html = row('all', '', '전체', counts.all)
      + row('favorite', '', '★ 즐겨찾기', counts.favorite, {drop: '__fav'})
      + `<div class="rvw-cat-sep"></div>`
      + state.categories.map(c => row('category', c.id, c.name, catCounts[c.id] ?? c.count, {drop: c.id, draggable: true})).join('')
      + row('uncategorized', '', '미분류', counts.uncategorized, {drop: ''})
      + `<button type="button" class="rvw-cat is-add" data-rvw-act="newcat">+ 카테고리</button>`;
    if (tab === 'vibe') {
      html += `<div class="rvw-cat-sep"></div>`
        + row('clusters', '', '◆ 클러스터', clusters.loaded ? clusters.list.length : '', {drop: '__cluster', cls: ' is-cluster'});
    }
    return html;
  }

  function gridHtml() {
    const state = lib[tab];
    const cards = state.items.map(item => storeCard(item)).join('');
    const empty = state.loading ? '불러오는 중…'
      : (state.error ? escHtml(state.error)
        : (state.q || state.filter !== 'all' ? '맞는 항목이 없습니다.' : '보관된 항목이 없습니다. 위에서 올리고 인코딩하면 여기에 쌓입니다.'));
    return (cards || `<div class="rvw-empty">${empty}</div>`)
      + (state.items.length && state.items.length < state.total ? `<div class="rvw-more">${state.items.length} / ${state.total}</div>` : '');
  }

  /** 이 보관 항목이 활성 몇 번 칸에 있나(0 부터). 같은 것이 여러 칸이면 전부 - 예전 [적용] 이 쌓아 둔 것까지 [해제] 가 걷는다. */
  function activeSlots(hash, kind = tab) {
    // Vibe 는 모델마다 인코딩이 다르다 - 같은 그림이라도 다른 모델 폴더에서 온 칸이면 '활성' 이 아니다. 그래야 [적용] 이
    // apply_storage 를 보내 서버가 그 칸의 인코딩을 지금 모델 것으로 갈아 끼운다(Codex 릴리즈 리뷰 2026-10-23).
    // 모델을 모르는 칸(옛 서버 · 옛 저장)은 예전처럼 해시만 본다.
    const model = kind === 'vibe' ? String(lib.vibe?.model || '') : '';
    return (getModuleState(KINDS[kind])?.frames || [])
      .map((frame, index) => (String(frame.file_hash || '') === String(hash)
        && (!model || !frame.source_model || String(frame.source_model) === model) ? index : -1))
      .filter(index => index >= 0);
  }

  function slotLabel(slots) {
    const letter = tab === 'vibe' ? 'V' : 'R';
    return slots.length > 1 ? `${letter}${slots[0] + 1}+${slots.length - 1}` : `${letter}${slots[0] + 1}`;
  }

  function appliedSig() {
    return (getModuleState(KINDS[tab])?.frames || []).map(f => `${f.file_hash}@${f.source_model || ''}`).join('|');
  }

  function storeCard(item) {
    const hash = String(item.file_hash || '');
    const name = String(item.display_name || item.name || item.file_name || hash);
    const selected = lib[tab].selected === hash ? ' is-sel' : '';
    const img = item.has_image === false || !item.thumbnail_url
      ? `<span class="rvw-card-im is-empty">enc</span>`
      : `<img class="rvw-card-im" loading="lazy" draggable="false" src="${escHtml(item.thumbnail_url)}" alt="">`;
    const ieCount = tab === 'vibe' ? `<span class="rvw-card-ie">${(item.encoding_keys || []).length}</span>` : '';
    const slots = activeSlots(hash);
    return `<button type="button" class="rvw-card${selected}${slots.length ? ' is-applied' : ''}" draggable="true" data-rvw-card="${escHtml(hash)}">${img}`
      + (slots.length ? `<span class="rvw-card-slot" data-naia-title="활성 ${slotLabel(slots)} 칸에 있습니다">${slotLabel(slots)}</span>` : '')
      + (item.favorite ? `<span class="rvw-card-star">★</span>` : '')
      + (tab === 'cr' && crGrouped() && item.call_prompt_on !== false && hasCallText(item)
        ? `<span class="rvw-card-p" data-naia-title="ref: 로 부르면 글도 넣습니다">P</span>` : '')
      + ieCount + `<span class="rvw-card-lb">${escHtml(name)}</span></button>`;
  }

  function selectedItem() {
    const state = lib[tab];
    return state.items.find(item => String(item.file_hash) === state.selected) || null;
  }

  function defaultIe(item) {
    const keys = (item.encoding_keys || []).map(Number).filter(Number.isFinite);
    if (!keys.length) return null;
    // ⚠️ Number(null) 은 0 이다 - 안 쓴 항목이 가장 낮은 IE 로 골라졌다.
    const last = item.last_ie === null || item.last_ie === undefined ? NaN : Number(item.last_ie);
    if (Number.isFinite(last)) return keys.reduce((a, b) => (Math.abs(b - last) < Math.abs(a - last) ? b : a));
    return Math.max(...keys);
  }

  function selectionBar() {
    const item = selectedItem();
    if (!item) {
      // 고르기 전에도 같은 줄을 미리 둔다 - 썸네일을 누르는 순간 줄이 생기며 격자가 밀리지 않게(사용자 지시 2026-10-23).
      // 단추는 잠가 둔다(data-rvw-act 가 없어 눌려도 아무 일 없다).
      const labels = ['적용', '이름', '★', '카테고리 ▾', ...(tab === 'vibe' ? ['클러스터 ▾'] : []), '삭제'];
      return `<div class="rvw-pick is-empty"><span class="rvw-pick-n">썸네일을 고르세요</span><span class="rvw-pick-tools">`
        + labels.map(label => `<button type="button" class="rvw-btn${label === '적용' ? ' is-accent' : ''}${label === '삭제' ? ' is-danger' : ''}"`
          + ` disabled>${label}</button>`).join('')
        + `</span></div>`;
    }
    const state = lib[tab];
    const name = escHtml(String(item.display_name || item.name || item.file_hash));
    const slots = activeSlots(item.file_hash);
    let middle = '';
    if (tab === 'vibe') {
      const keys = (item.encoding_keys || []).map(Number).filter(Number.isFinite).sort((a, b) => a - b);
      const frame = slots.length ? (getModuleState(KINDS.vibe)?.frames || [])[slots[0]] : null;
      const pick = frame ? Number(frame.information_extracted) : (state.ie ?? defaultIe(item));
      middle = `<span class="rvw-k">IE</span>` + keys.map(k => `<button type="button" class="rvw-chip${Math.abs(k - pick) < 1e-6 ? ' on' : ''}" data-rvw-pickie="${fmt(k)}">${fmt(k)}</button>`).join('');
    } else {
      const s = item.settings || {};
      const call = crGrouped() ? refCall(item) : '';
      middle = call
        ? `<code class="rvw-call" data-naia-title="프롬프트에 넣으면 그 장을 만들 때만 칸을 하나 더합니다 · 끝에 :1.75 처럼 강도(생략 = 1.0)">${escHtml(call)}</code>`
          + `<button type="button" class="rvw-btn" data-rvw-act="copycall">호출 복사</button>`
          + (hasCallText(item)
            ? `<label class="rvw-callon" data-naia-title="호출시 추가 프롬프트 적용 - 끄면 ref: 로 불러도 그림만 붙습니다">`
              + `<input type="checkbox" data-rvw-callon${item.call_prompt_on !== false ? ' checked' : ''}>추가 프롬프트</label>`
            : '')
        : (crGrouped()
          ? `<span class="rvw-hint">폴더에 넣으면 ref: 로 부를 수 있습니다</span>`
          : `<span class="rvw-hint">${escHtml(String(s.reference_type || 'character&style'))} · S ${fmt(s.strength ?? 1)} · F ${fmt(s.fidelity ?? 0.8)}</span>`);
    }
    return `<div class="rvw-pick"><span class="rvw-pick-n">${name}</span>`
      + (slots.length ? `<span class="rvw-card-slot is-inline">${slotLabel(slots)}</span>` : '')
      + middle
      + `<span class="rvw-pick-tools">`
      + (slots.length
        ? `<button type="button" class="rvw-btn is-release" data-rvw-act="release" data-naia-title="활성 ${slotLabel(slots)} 칸에서 뺍니다">해제</button>`
        : `<button type="button" class="rvw-btn is-accent" data-rvw-act="apply">적용</button>`)
      + `<button type="button" class="rvw-btn" data-rvw-act="rename">이름</button>`
      + `<button type="button" class="rvw-btn${item.favorite ? ' is-on' : ''}" data-rvw-act="fav">★</button>`
      + `<button type="button" class="rvw-btn" data-rvw-act="catmenu" data-naia-title="카테고리로 옮깁니다 - 썸네일을 왼쪽 카테고리에 끌어 놓아도 됩니다">카테고리 ▾</button>`
      + (tab === 'vibe' ? `<button type="button" class="rvw-btn" data-rvw-act="clustermenu" data-naia-title="클러스터에 넣습니다 - 고른 IE 로">클러스터 ▾</button>` : '')
      + `<button type="button" class="rvw-btn is-danger" data-rvw-act="delete" data-naia-title="보관함에서 지웁니다(이 PC 에서만)">삭제</button>`
      + `</span></div>`;
  }

  async function api(path, {method = 'GET', body = null} = {}) {
    const response = await fetchFn(path, {
      method,
      cache: 'no-store',
      headers: body ? {'Content-Type': 'application/json'} : undefined,
      body: body ? JSON.stringify(body) : undefined,
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(data.error || data.detail || `HTTP ${response.status}`);
    return data;
  }

  function libraryUrl(state, offset, limit = PAGE) {
    const params = new URLSearchParams({kind: API_KIND[tab], sort: state.sort, offset: String(offset), limit: String(limit)});
    if (tab === 'vibe' && state.model) params.set('model', state.model);
    const filter = state.filter === 'clusters' ? 'all' : state.filter;
    params.set('filter', filter);
    if (filter === 'category' && state.categoryId) params.set('category_id', state.categoryId);
    if (state.q.trim() && state.filter !== 'clusters') params.set('q', state.q.trim());
    if (crGrouped()) params.set('group', state.group);
    return `/api/ref-vibe/library?${params}`;
  }

  function takeMeta(state, data) {
    state.categories = Array.isArray(data.categories) ? data.categories : [];
    state.counts = data.counts || {};
    state.groupCounts = data.group_counts || {};
    state.models = Array.isArray(data.models) ? data.models : [];
    state.currentModel = String(data.current_model || '');
    if (!state.model && data.model) state.model = String(data.model);
    state.supported = data.model_supported !== false;
  }

  /** 목록 받기. `reset` 이면 처음부터, 아니면 이어서(끝까지 굴렸을 때). 클러스터 보기면 수만 받고 클러스터를 받는다. */
  async function loadLibrary(reset = false) {
    if (!panel || !panel.isOpen()) return;
    const kind = tab;
    const state = lib[kind];
    if (kind === 'vibe' && (state.filter === 'clusters' || !clusters.loaded)) loadClusters();
    if (state.filter === 'clusters') {
      if (reset) refreshCounts();
      return;
    }
    if (state.loading && !reset) return;
    if (!reset && state.items.length >= state.total && state.loaded) return;
    const seq = ++state.seq;
    const startedAt = crMutationClock;     // 이 요청이 떠난 뒤 고친 캐릭터 프롬프트는 응답보다 새것이다
    state.loading = true;
    state.error = '';
    if (reset) renderStore();
    try {
      const data = await api(libraryUrl(state, reset ? 0 : state.items.length));
      if (seq !== state.seq) return;
      const items = Array.isArray(data.items) ? data.items : [];
      if (kind === 'cr') keepNewerCharacterPrompts(items, startedAt);
      state.items = reset ? items : state.items.concat(items);
      state.total = Number(data.total || 0);
      takeMeta(state, data);
      state.loaded = true;
      items.forEach(item => { if (item.name) nameCache.set(String(item.file_hash), String(item.name)); });
      if (state.selected && !state.items.some(item => String(item.file_hash) === state.selected) && reset) state.selected = '';
    } catch (error) {
      if (seq !== state.seq) return;
      state.error = `목록을 못 받았습니다: ${error.message || error}`;
    } finally {
      if (seq === state.seq) state.loading = false;
    }
    if (kind !== tab) return;
    renderHead();
    renderStore();
    renderActive();
  }

  function onGridScroll(event) {
    if (inClusters()) return;
    const grid = event.currentTarget;
    if (grid.scrollTop + grid.clientHeight >= grid.scrollHeight - 120) loadLibrary(false);
  }

  function replaceItems(updated) {
    const state = lib[tab];
    (Array.isArray(updated) ? updated : [updated]).filter(Boolean).forEach(next => {
      const at = state.items.findIndex(item => String(item.file_hash) === String(next.file_hash));
      if (at >= 0) state.items[at] = {...state.items[at], ...next};
      if (next.name) nameCache.set(String(next.file_hash), String(next.name));
      else nameCache.delete(String(next.file_hash));
    });
  }

  async function refreshCounts() {
    // 카테고리 · ★ 수는 목록 응답에 실려 온다 - 수만 다시 받는다(항목은 그대로 둔다).
    const state = lib[tab];
    try {
      const data = await api(libraryUrl(state, 0, 1));
      takeMeta(state, data);
      renderStore();
    } catch (_) { /* 수는 다음 목록에서 맞춰진다 */ }
  }

  // ── 보관 항목 동작 ────────────────────────────────────────────────────────
  function releaseSelected() {
    const item = selectedItem();
    if (!item) return;
    activeSlots(item.file_hash).sort((a, b) => b - a).forEach(index => {
      openRows.delete(`${tab}:${index}`);
      setModuleParam(KINDS[tab], `remove_frame_${index}`, '');
    });
  }

  function applySelected() {
    const item = selectedItem();
    if (!item) return;
    const state = lib[tab];
    if (activeSlots(item.file_hash).length) return;      // 이미 활성 - 두 번 누르면 쌓이던 결함(사용자 제보 2026-10-23)
    if (tab === 'vibe') {
      const ie = state.ie ?? defaultIe(item);
      setModuleParam(KINDS.vibe, 'apply_storage', JSON.stringify({model: state.model, file_hash: item.file_hash, ie}));
    } else {
      setModuleParam(KINDS.cr, 'apply_storage', JSON.stringify({file_hash: item.file_hash}));
    }
  }

  async function renameSelected() {
    const item = selectedItem();
    if (!item) return;
    const next = await promptDialog('보관함에서 보일 이름입니다. 비우면 파일 이름으로 돌아갑니다.', {title: '이름', defaultValue: String(item.name || ''), placeholder: String(item.display_name || '')});
    if (next === null || next === undefined) return;
    try {
      const data = await api('/api/ref-vibe/library/item', {method: 'POST',
        body: {kind: API_KIND[tab], file_hash: item.file_hash, name: String(next), model: lib[tab].model}});
      replaceItems(data.item || data);
      renderStore();
      renderActive();
    } catch (error) {
      showToast(`이름을 못 바꿨습니다: ${error.message || error}`, 'error');
    }
  }

  // 보관 그림 복제(사용자 2026-11-25) - 같은 그림을 프롬프트만 바꿔 따로 쓰려고. 사본은 최근순에서 원본 바로 앞.
  async function duplicateSelected() {
    const item = selectedItem();
    if (!item || tab !== 'cr') return;
    try {
      const data = await api('/api/ref-vibe/library/duplicate', {method: 'POST',
        body: {kind: API_KIND.cr, file_hash: item.file_hash}});
      const made = data.item || data;
      const state = lib.cr;
      state.selected = String(made.file_hash || '');
      // 원본이 첫 쪽 밖이면 처음부터 받을 때 사본이 목록에 없어 선택이 풀린다 - 원본 바로 앞에 끼워 둔다(Codex 리뷰 11-30 #7)
      // ⚠️ 사본이 **이 목록에 들어가고 원본 바로 앞에 오는** 보기에서만 - 전체 · 최근순 · 검색 없음. 즐겨찾기 보기에 끼우면
      //    즐겨찾기를 안 물려받은 사본이 보이고 다음 쪽 offset 이 하나 밀려 진짜 항목을 건너뛴다(Codex 리뷰 #2)
      const fits = state.filter === 'all' && state.sort === 'recent' && !state.q.trim();
      const at = state.items.findIndex(row => String(row.file_hash) === String(item.file_hash));
      if (fits && at >= PAGE && made.file_hash && !state.items.some(row => String(row.file_hash) === state.selected)) {
        state.items.splice(at, 0, made);
        state.total = Number(state.total || 0) + 1;
        if (made.name) nameCache.set(String(made.file_hash), String(made.name));
        renderStore();
        renderActive();
        refreshCounts();
      } else {
        await loadLibrary(true);
      }
      showToast(`복제본을 만들었습니다: ${itemName(made)}`, 'info');
    } catch (error) {
      showToast(`복제본을 못 만들었습니다: ${error.message || error}`, 'error');
    }
  }

  let cropWindow = null;
  async function cropSelected() {
    const item = selectedItem();
    if (!item || tab !== 'cr') return;
    try {
      if (!cropWindow) {
        const [{createRefCropWindow}, createDraggablePanel] = await Promise.all([
          import('./refCropWindow.mjs?v=20261212-r2'), loadDraggablePanel()]);
        cropWindow ??= createRefCropWindow({
          document: doc, window: win, createDraggablePanel, escHtml, api, showToast, confirmDialog,
          onSaved: async (made, mode, originalHash) => {
            const state = lib.cr;
            state.loaded = false;
            const hash = String(made.file_hash);
            if (mode === 'replace') {
              nameCache.delete(originalHash);
              requestModuleState(KINDS.cr);
            }
            if (made.name) nameCache.set(hash, String(made.name));
            if (tab === 'cr' && isOpen()) {
              const stillSelected = state.selected === originalHash;
              if (stillSelected) state.selected = hash;
              if (stillSelected && state.q === originalHash) state.q = hash;
              // A crop can be on a later page, or outside the current favourites/search filter.
              const previousCount = state.items.length;
              await loadLibrary(true);
              while (stillSelected && tab === 'cr' && isOpen() && !state.error && !state.loading &&
                     state.items.length < Math.min(previousCount + 1, state.total) && !state.selected &&
                     !state.items.some(row => row.file_hash === hash)) {
                const count = state.items.length;
                await loadLibrary();
                if (state.items.length <= count) break;
              }
              if (stillSelected && tab === 'cr' && !state.selected && state.items.some(row => row.file_hash === hash)) {
                state.selected = hash;
                renderStore();
              }
            }
            showToast(mode === 'replace' ? '보관함 원본을 교체했습니다.' : '자른 그림을 보관함에 추가했습니다.', 'info');
            if (made.cleanup_pending) showToast('이전 그림의 임시 파일이 남았습니다.', 'warning');
          },
        });
      }
      if (tab === 'cr' && isOpen() && selectedItem()?.file_hash === item.file_hash) {
        cropWindow.open(item, itemName(item));
      }
    } catch (error) {
      showToast('크롭 창을 열지 못했습니다. ' + (error.message || error), 'error');
    }
  }

  async function setFavorite(hash, favorite) {
    try {
      const data = await api('/api/ref-vibe/library/item', {method: 'POST',
        body: {kind: API_KIND[tab], file_hash: hash, favorite, model: lib[tab].model}});
      replaceItems(data.item || data);
      if (lib[tab].filter === 'favorite') loadLibrary(true);
      else { refreshCounts(); renderStore(); }
    } catch (error) {
      showToast(`즐겨찾기를 못 바꿨습니다: ${error.message || error}`, 'error');
    }
  }

  async function deleteSelected() {
    const item = selectedItem();
    if (!item) return;
    const name = String(item.display_name || item.file_hash);
    const ok = await confirmDialog(`"${name}" 을 보관함에서 지웁니다. 되돌릴 수 없습니다.`, {title: '삭제', okText: '지우기'});
    if (!ok) return;
    if (tab === 'vibe') {
      setModuleParam(KINDS.vibe, 'delete_storage', `${lib.vibe.model}|${item.file_hash}`);
      lib.vibe.selected = '';
      win.setTimeout(() => loadLibrary(true), 400);
      return;
    }
    try {
      await api('/api/ref-vibe/library/delete', {method: 'POST', body: {kind: API_KIND.cr, file_hash: item.file_hash}});
      lib.cr.selected = '';
      loadLibrary(true);
    } catch (error) {
      showToast(`지우지 못했습니다: ${error.message || error}`, 'error');
    }
  }

  // ── 카테고리 ──────────────────────────────────────────────────────────────
  function categoryName(id) {
    return lib[tab].categories.find(c => c.id === id)?.name || '';
  }

  async function moveTo(hashes, categoryId) {
    const state = lib[tab];
    try {
      const data = await api('/api/ref-vibe/library/move', {method: 'POST',
        // 셈은 보고 있는 분류 안으로(분류 없는 화면 = 전체 · Codex 리뷰 2차 #11)
        body: {kind: API_KIND[tab], file_hashes: hashes, category_id: categoryId, model: state.model,
          group: crGrouped() ? lib.cr.group : ''}});
      replaceItems(data.items || []);
      if (data.counts) state.counts = data.counts;
      const first = state.items.find(item => String(item.file_hash) === hashes[0]);
      const label = String(first?.display_name || first?.name || hashes[0]);
      showToast(categoryId ? `${label} → ${categoryName(categoryId)}` : `${label} → 미분류`, 'info');
      // 보고 있는 칸에서 빠졌으면 목록을 다시 받는다.
      if (state.filter === 'category' || state.filter === 'uncategorized') loadLibrary(true);
      else renderStore();
    } catch (error) {
      showToast(`옮기지 못했습니다: ${error.message || error}`, 'error');
    }
  }

  async function categoryOp(body) {
    try {
      const data = await api('/api/ref-vibe/library/category', {method: 'POST',
        body: {kind: API_KIND[tab], model: lib[tab].model, ...(crGrouped() ? {group: lib.cr.group} : {}), ...body}});
      const state = lib[tab];
      if (Array.isArray(data.categories)) state.categories = data.categories;
      if (data.counts) state.counts = data.counts;
      if (data.group_counts) state.groupCounts = data.group_counts;
      return true;
    } catch (error) {
      showToast(`카테고리 작업을 못 했습니다: ${error.message || error}`, 'error');
      return false;
    }
  }

  async function newCategory() {
    const name = await promptDialog(crGrouped() ? `${groupLabel(lib.cr.group)} 폴더 이름 - ref:${groupLabel(lib.cr.group)}:__이름__ 으로 부릅니다(: , __ & 는 못 씁니다)` : '카테고리 이름',
      {title: crGrouped() ? `새 ${groupLabel(lib.cr.group)} 폴더` : '새 카테고리', placeholder: crGrouped() && lib.cr.group === 'outfit' ? '외출복' : '인물 톤'});
    if (!name || !String(name).trim()) return '';
    const before = new Set(lib[tab].categories.map(c => c.id));
    if (!await categoryOp({op: 'create', name: String(name).trim()})) return '';
    renderStore();
    return lib[tab].categories.find(c => !before.has(c.id))?.id || '';
  }

  async function renameCategory(id) {
    const name = await promptDialog('카테고리 이름', {title: '카테고리 이름 바꾸기', defaultValue: categoryName(id)});
    if (!name || !String(name).trim()) return;
    if (!await categoryOp({op: 'rename', category_id: id, name: String(name).trim()})) return;
    // CR 항목은 폴더 경로가 든 호출 글(ref_call)을 들고 있다 - 다시 받아야 '호출 복사' 가 새 이름을 쓴다(Codex 리뷰 11-30 #3)
    if (tab === 'cr') loadLibrary(true);
    else renderStore();
  }

  async function deleteCategory(id) {
    if (!await confirmDialog(`카테고리 "${categoryName(id)}" 을 지웁니다. 안의 항목은 미분류로 갑니다.`, {title: '카테고리 지우기', okText: '지우기'})) return;
    if (!await categoryOp({op: 'delete', category_id: id})) return;
    const state = lib[tab];
    if (state.categoryId === id) { state.filter = 'all'; state.categoryId = ''; }
    loadLibrary(true);
  }

  async function reorderCategory(dragId, targetId, after) {
    const ids = lib[tab].categories.map(c => c.id).filter(id => id !== dragId);
    const at = ids.indexOf(targetId);
    if (at < 0) return;
    ids.splice(after ? at + 1 : at, 0, dragId);
    // 먼저 화면에서 옮겨 둔다(서버 답이 늦어도 손이 놓인 자리 그대로).
    const byId = new Map(lib[tab].categories.map(c => [c.id, c]));
    lib[tab].categories = ids.map(id => byId.get(id)).filter(Boolean);
    renderStore();
    if (await categoryOp({op: 'reorder', order: ids})) renderStore();
  }

  function openCategoryMenu(anchor) {
    const item = selectedItem();
    if (!item) return;
    const current = String(item.category || '');
    const rows = lib[tab].categories.map(c => `<button type="button" class="rvw-menu-i${c.id === current ? ' is-selected' : ''}" data-rvw-menu="${escHtml(c.id)}">`
      + `<span class="rvw-menu-mark">${c.id === current ? '✓' : ''}</span>${escHtml(c.name)}</button>`).join('');
    openMenu(anchor, rows
      + `<button type="button" class="rvw-menu-i${current ? '' : ' is-selected'}" data-rvw-menu="__none"><span class="rvw-menu-mark">${current ? '' : '✓'}</span>미분류</button>`
      + `<div class="rvw-menu-sep"></div>`
      + `<button type="button" class="rvw-menu-i is-new" data-rvw-menu="__new"><span class="rvw-menu-mark">+</span>새 카테고리</button>`, async id => {
      if (id === '__new') {
        const created = await newCategory();
        if (created) moveTo([item.file_hash], created);
        return;
      }
      const target = id === '__none' ? '' : id;
      if (target !== current) moveTo([item.file_hash], target);
    });
  }

  function openCategoryRowMenu(anchor, id) {
    const regroup = crGrouped()
      ? `<div class="rvw-menu-sep"></div><div class="rvw-menu-h">폴더째 보내기</div>`
        + CR_GROUPS.filter(([g]) => g !== lib.cr.group).map(([g, label]) => `<button type="button" class="rvw-menu-i" data-rvw-menu="grp:${g}">`
          + `<span class="rvw-menu-mark">→</span>${label}</button>`).join('')
      : '';
    openMenu(anchor, `<button type="button" class="rvw-menu-i" data-rvw-menu="rename">이름 바꾸기</button>`
      + regroup
      + `<div class="rvw-menu-sep"></div>`
      + `<button type="button" class="rvw-menu-i is-danger" data-rvw-menu="delete">카테고리 지우기</button>`, async op => {
      if (op === 'rename') renameCategory(id);
      else if (op === 'delete') deleteCategory(id);
      else if (op.startsWith('grp:')) {
        const group = op.slice(4);
        const name = categoryName(id);
        if (!await categoryOp({op: 'regroup', category_id: id, group})) return;
        const state = lib.cr;
        if (state.categoryId === id) { state.filter = 'all'; state.categoryId = ''; }
        showToast(`${name} 폴더 → ${groupLabel(group)}`, 'info');
        loadLibrary(true);
      }
    });
  }

  // ── 클러스터 ──────────────────────────────────────────────────────────────
  async function loadClusters() {
    if (!panel || !panel.isOpen()) return;
    const seq = ++clusters.seq;
    clusters.loading = true;
    clusters.error = '';
    if (inClusters()) renderStore();
    try {
      const data = await api('/api/ref-vibe/clusters');
      if (seq !== clusters.seq) return;
      clusters.list = Array.isArray(data.clusters) ? data.clusters : [];
      clusters.loaded = true;
      if (clusters.openId && !clusters.list.some(c => c.id === clusters.openId)) clusters.openId = '';
    } catch (error) {
      if (seq !== clusters.seq) return;
      clusters.error = `클러스터를 못 받았습니다: ${error.message || error}`;
    } finally {
      if (seq === clusters.seq) clusters.loading = false;
    }
    if (tab === 'vibe') renderStore();
  }

  function clusterById(id) { return clusters.list.find(c => c.id === id) || null; }

  function replaceCluster(next) {
    if (!next || !next.id) return;
    const at = clusters.list.findIndex(c => c.id === next.id);
    if (at >= 0) clusters.list[at] = next; else clusters.list.push(next);
    clusters.list.sort((a, b) => String(a.name).localeCompare(String(b.name)));
  }

  async function clusterOp(body, {quiet = false} = {}) {
    try {
      const data = await api('/api/ref-vibe/clusters', {method: 'POST', body});
      if (data.deleted) {
        clusters.list = clusters.list.filter(c => c.id !== data.deleted);
        if (clusters.openId === data.deleted) clusters.openId = '';
      } else {
        replaceCluster(data.cluster || data);
      }
      renderStore();
      return data;
    } catch (error) {
      if (!quiet) showToast(`클러스터 작업을 못 했습니다: ${error.message || error}`, 'error');
      return null;
    }
  }

  function memberThumb(member) {
    return member.has_image && member.thumbnail_url
      ? `<img class="rvw-th" loading="lazy" draggable="false" src="${escHtml(member.thumbnail_url)}" alt="">`
      : `<span class="rvw-th is-empty" aria-hidden="true">enc</span>`;
  }

  function clustersHtml() {
    if (clusters.openId) return clusterDetailHtml(clusterById(clusters.openId));
    const q = String(clusters.q || '').trim().toLowerCase();
    const list = clusters.list.filter(c => !q || String(c.name).toLowerCase().includes(q));
    const current = lib.vibe.currentModel;
    const cards = list.map(c => {
      const thumbs = (c.members || []).slice(0, 4).map(m => (m.has_image && m.thumbnail_url
        ? `<img src="${escHtml(m.thumbnail_url)}" alt="" loading="lazy" draggable="false">` : `<span></span>`)).join('');
      const other = current && c.model && c.model !== current;
      return `<div class="rvw-cl" data-rvw-clopen="${escHtml(c.id)}">`
        + `<span class="rvw-cl-stack">${thumbs}</span>`
        + `<span class="rvw-cl-body"><span class="rvw-cl-n">${escHtml(c.name)}</span>`
        + `<span class="rvw-cl-m">${Number(c.enabled_count ?? 0)}/${Number(c.frame_count ?? 0)} · ${escHtml(c.model || '?')}`
        + (other ? ` <em data-naia-title="지금 모델과 다릅니다 - 적용하면 결과가 달라질 수 있습니다">다른 모델</em>` : '') + `</span></span>`
        + `<button type="button" class="rvw-btn is-accent" data-rvw-clapply="clean" data-id="${escHtml(c.id)}" data-naia-title="활성 Vibe 를 이 클러스터로 바꿉니다">바꾸기</button>`
        + `<button type="button" class="rvw-btn" data-rvw-clapply="append" data-id="${escHtml(c.id)}" data-naia-title="활성 Vibe 뒤에 더합니다">더하기</button></div>`;
    }).join('');
    const empty = clusters.loading ? '불러오는 중…' : (clusters.error ? escHtml(clusters.error)
      : (q ? '맞는 클러스터가 없습니다.' : '클러스터가 없습니다. 활성 Vibe 를 맞춰 두고 아래에서 묶으세요.'));
    return (cards || `<div class="rvw-empty">${empty}</div>`)
      + `<button type="button" class="rvw-cl-new" data-rvw-act="clnew">+ 지금 활성 Vibe 로 새 클러스터</button>`;
  }

  function clusterDetailHtml(c) {
    if (!c) return `<div class="rvw-empty">클러스터를 찾지 못했습니다.</div>`;
    const rows = (c.members || []).map(m => {
      const keys = (m.encoding_keys || []).map(Number).filter(Number.isFinite).sort((a, b) => a - b);
      const ie = Number(m.ie);
      const chips = keys.length
        ? keys.map(k => `<button type="button" class="rvw-chip${Math.abs(k - ie) < 1e-6 ? ' on' : ''}" data-rvw-mie="${m.index}" data-ie="${fmt(k)}">${fmt(k)}</button>`).join('')
        : `<span class="rvw-chip on">IE ${fmt(ie)}</span>`;
      const rs = fmt(m.rs);
      // 두 줄 - 위: 켜짐 · 썸네일 · 이름 · 빼기 / 아래: RS · IE 칩(한 줄에 넣으면 이름이 잘리고 칩이 접혔다).
      return `<div class="rvw-mrow${m.enabled ? ' is-live' : ' is-off'}">`
        + `<button type="button" class="rvw-en" data-rvw-men="${m.index}" aria-label="${m.enabled ? '끄기' : '켜기'}">${m.enabled ? '✔' : '✘'}</button>`
        + memberThumb(m)
        + `<span class="rvw-mrow-main"><span class="rvw-mrow-top">`
        + `<span class="rvw-name">${escHtml(String(m.display_name || `#${m.index + 1}`))}</span>`
        + `<button type="button" class="rvw-x" data-rvw-mremove="${m.index}" aria-label="클러스터에서 빼기">-</button></span>`
        + `<span class="rvw-mrow-sub"><span class="rvw-k">RS</span>`
        + `<input type="range" class="rvw-range" min="-100" max="100" step="1" value="${Math.round(Number(rs) * 100)}" data-rvw-mrs="${m.index}">`
        + `<span class="rvw-v" data-rvw-mrs-out="${m.index}">${rs}</span>`
        + `<span class="rvw-k">IE</span><span class="rvw-mchips">${chips}</span></span></span></div>`;
    }).join('');
    return `<div class="rvw-cl-head">`
      + `<button type="button" class="rvw-btn" data-rvw-act="clback" aria-label="클러스터 목록">←</button>`
      + `<span class="rvw-cl-n">${escHtml(c.name)}</span><span class="rvw-cl-m">${escHtml(c.model || '')}</span>`
      + `<span class="rvw-pick-tools">`
      + `<button type="button" class="rvw-btn is-accent" data-rvw-clapply="clean" data-id="${escHtml(c.id)}">바꾸기</button>`
      + `<button type="button" class="rvw-btn" data-rvw-clapply="append" data-id="${escHtml(c.id)}">더하기</button>`
      + `<button type="button" class="rvw-btn" data-rvw-act="clmore" data-id="${escHtml(c.id)}" aria-label="클러스터 메뉴">⋯</button></span></div>`
      + (c.description ? `<div class="rvw-hint rvw-cl-desc">${escHtml(c.description)}</div>` : '')
      + (rows || `<div class="rvw-empty">멤버가 없습니다. 보관함 썸네일을 [클러스터 ▾] 로 넣으세요.</div>`);
  }

  async function newClusterFromActive() {
    const frames = (getModuleState(KINDS.vibe)?.frames || []).filter(f => f.has_encoding || (f.encoding_keys || []).length);
    if (!frames.length) { showToast('인코딩된 활성 Vibe 가 없습니다 - 먼저 Vibe 를 올리고 인코딩하세요', 'info'); return; }
    const name = await promptDialog(`활성 Vibe ${frames.length}개를 IE · RS · 켜짐까지 묶습니다. 이름은 글자 · 숫자 · 한글만(프롬프트 vibe:이름 으로도 부릅니다).`,
      {title: '새 클러스터', placeholder: 'semireal'});
    if (!name || !String(name).trim()) return;
    if (!CLUSTER_NAME.test(String(name).trim())) { showToast('클러스터 이름은 글자 · 숫자 · 한글만 됩니다(띄어쓰기 · 기호 없이)', 'error'); return; }
    const data = await clusterOp({op: 'create', name: String(name).trim()});
    const made = data?.cluster || data;
    if (made?.id) { clusters.openId = made.id; renderStore(); showToast(`클러스터 "${made.name}" 를 만들었습니다`, 'success'); }
  }

  async function addToCluster(id, item) {
    const c = clusterById(id);
    if (!c || !item) return;
    const ie = lib.vibe.selected === item.file_hash && lib.vibe.ie !== null ? lib.vibe.ie : defaultIe(item);
    const data = await clusterOp({op: 'add', id, model: lib.vibe.model, file_hash: item.file_hash, ie});
    if (data) showToast(`${item.display_name || item.file_hash} → ◆ ${c.name}`, 'info');
  }

  function openClusterPickMenu(anchor, item) {
    if (!item) return;
    const model = lib.vibe.model;
    const rows = clusters.list.map(c => {
      const ok = !c.model || c.model === model;
      return `<button type="button" class="rvw-menu-i${ok ? '' : ' is-off'}" data-rvw-menu="${ok ? escHtml(c.id) : ''}"`
        + (ok ? '' : ` data-naia-title="${escHtml(c.model)} 클러스터 - 같은 모델의 Vibe 만 넣을 수 있습니다"`)
        + `><span class="rvw-menu-mark">◆</span>${escHtml(c.name)}</button>`;
    }).join('');
    openMenu(anchor, (rows || `<div class="rvw-menu-h">클러스터가 없습니다</div>`)
      + `<div class="rvw-menu-sep"></div>`
      + `<button type="button" class="rvw-menu-i is-new" data-rvw-menu="__view"><span class="rvw-menu-mark">◆</span>클러스터 보기</button>`, id => {
      if (id === '__view') { lib.vibe.filter = 'clusters'; clusters.openId = ''; loadLibrary(true); renderStore(); return; }
      if (id) addToCluster(id, item);
    });
  }

  function openClusterMoreMenu(anchor, id) {
    const c = clusterById(id);
    if (!c) return;
    openMenu(anchor, `<button type="button" class="rvw-menu-i" data-rvw-menu="rename">이름 바꾸기</button>`
      + `<button type="button" class="rvw-menu-i" data-rvw-menu="desc">설명 고치기</button>`
      + `<div class="rvw-menu-sep"></div>`
      + `<button type="button" class="rvw-menu-i is-danger" data-rvw-menu="delete" data-naia-title="클러스터 파일을 지웁니다(이 PC 에서만) - 보관함의 Vibe 는 그대로">클러스터 지우기</button>`, async op => {
      if (op === 'rename') {
        const name = await promptDialog('글자 · 숫자 · 한글만(프롬프트 vibe:이름 으로도 부릅니다)', {title: '클러스터 이름', defaultValue: c.name});
        if (!name || !String(name).trim() || String(name).trim() === c.name) return;
        if (!CLUSTER_NAME.test(String(name).trim())) { showToast('클러스터 이름은 글자 · 숫자 · 한글만 됩니다', 'error'); return; }
        clusterOp({op: 'rename', id, name: String(name).trim()});
      } else if (op === 'desc') {
        const text = await promptDialog('설명', {title: '클러스터 설명', defaultValue: c.description || ''});
        if (text === null || text === undefined) return;
        clusterOp({op: 'update', id, description: String(text)});
      } else if (op === 'delete') {
        if (!await confirmDialog(`클러스터 "${c.name}" 을 지웁니다. 보관함의 Vibe 는 그대로 남습니다.`, {title: '클러스터 지우기', okText: '지우기'})) return;
        clusterOp({op: 'delete', id});
      }
    });
  }

  // ── 작은 메뉴 ─────────────────────────────────────────────────────────────
  function closeMenu() {
    if (!menu) return;
    menu.remove();
    menu = null;
    doc.removeEventListener('pointerdown', onMenuOutside, true);
  }

  function onMenuOutside(event) {
    if (menu && !menu.contains(event.target)) closeMenu();
  }

  /** `anchor` = 요소 또는 {x, y}(끌어 놓은 자리). */
  function openMenu(anchor, html, onPick) {
    closeMenu();
    menu = doc.createElement('div');
    menu.className = 'rvw-menu';
    menu.innerHTML = html;
    doc.body.appendChild(menu);
    const box = anchor && typeof anchor.getBoundingClientRect === 'function'
      ? anchor.getBoundingClientRect()
      : {left: anchor.x, right: anchor.x, top: anchor.y, bottom: anchor.y};
    const width = menu.offsetWidth;
    const left = Math.min(box.left, win.innerWidth - width - 8);
    const below = box.bottom + 4;
    const top = below + menu.offsetHeight > win.innerHeight - 8 ? Math.max(8, box.top - menu.offsetHeight - 4) : below;
    menu.style.left = `${Math.max(8, Math.round(left))}px`;
    menu.style.top = `${Math.round(top)}px`;
    menu.addEventListener('click', event => {
      const item = event.target.closest('[data-rvw-menu]');
      if (!item || !item.dataset.rvwMenu) return;
      const keep = onPick(item.dataset.rvwMenu, item) === 'keep';
      if (!keep) closeMenu();
    });
    doc.addEventListener('pointerdown', onMenuOutside, true);
  }

  function openImportMenu(anchor) {
    openMenu(anchor, `<button type="button" class="rvw-menu-i" data-rvw-menu="file">.naiv4vibe / .naiv4vibebundle 파일…</button>`, () => {
      panel.body.querySelector('[data-rvw-import]').click();
    });
  }

  // ── 끌어 놓기 (Snapshot 창과 같은 규칙) ──────────────────────────────────
  // ⚠️ 놓을 자리 판별은 **자료형만으로** 한다 - 끌던 중 목록이 다시 그려져 dragend 가 안 오면 `drag` 가 남는다.
  //    그 값을 통행증으로 쓰면 다른 데서 끌어온 파일이 엉뚱한 항목으로 옮겨진다(Scene 창에서 실측된 결함).
  function dndTypes(event) {
    const types = event.dataTransfer?.types || [];
    const has = type => Array.prototype.indexOf.call(types, type) >= 0;
    return {item: has(DND_ITEM), cat: has(DND_CAT), row: has(DND_ROW)};
  }

  // ANIMA 활성 칸 끌어 놓기 - 놓은 줄의 위/아래 반으로 앞/뒤를 정한다. 보낼 때는 해시 + 새 자리(백엔드 move_frame).
  //  줄 위만 받으면 모서리를 넘기기가 어렵다(사용자 제보 2026-11-06) - 활성 칸 전체(안내문 · 싣기 줄 · 슬라이더)와
  //  그 둘레 ROW_SLACK 까지 받고, 자리는 포인터 높이로만 정한다: 첫 줄보다 위 = 맨 앞 · 마지막 줄보다 아래 = 맨 뒤.
  //  목록이 넘치면 위/아래 모서리 근처에서 저절로 굴린다(dragover 는 멈춰 있어도 계속 온다).
  const ROW_SLACK = 48;
  const ROW_EDGE = 28;
  function rowDropTarget(event) {
    const host = panel?.body.querySelector('[data-rvw-active]');
    const rows = host ? [...host.querySelectorAll('[data-rvw-rowdrag]')] : [];
    if (!rows.length) return null;
    const box = host.getBoundingClientRect();
    const {clientX: x, clientY: y} = event;
    if (x < box.left - ROW_SLACK || x > box.right + ROW_SLACK || y < box.top - ROW_SLACK || y > box.bottom + ROW_SLACK) return null;
    const list = host.querySelector('.rvw-rows');
    if (list && list.scrollHeight > list.clientHeight) {
      const edge = list.getBoundingClientRect();
      if (y < edge.top + ROW_EDGE) list.scrollTop -= 12;
      else if (y > edge.bottom - ROW_EDGE) list.scrollTop += 12;
    }
    for (const row of rows) {
      const r = row.getBoundingClientRect();
      if (y < r.top + r.height / 2) return {row, after: false};
    }
    return {row: rows[rows.length - 1], after: true};
  }

  function dropRow(hash, target) {
    const frames = getModuleState(KINDS.cr)?.frames || [];
    const from = frames.findIndex(frame => String(frame.file_hash || '') === hash);
    const over = frames.findIndex(frame => String(frame.file_hash || '') === target.row.dataset.rvwRowdrag);
    if (from < 0 || over < 0) return;
    let to = over + (target.after ? 1 : 0);
    if (from < to) to -= 1;
    if (to === from) return;
    openRows.clear();       // 펼친 줄 표식은 번호라 순서가 바뀌면 엉뚱한 줄이 펼쳐진다
    setModuleParam(KINDS.cr, 'move_frame', JSON.stringify({file_hash: hash, to}));
  }

  function clearDropMarks() {
    panel?.body.querySelectorAll('.is-drop, .is-drop-before, .is-drop-after').forEach(node => node.classList.remove('is-drop', 'is-drop-before', 'is-drop-after'));
  }

  function onDragStart(event) {
    const card = event.target.closest?.('[data-rvw-card]');
    const catRow = event.target.closest?.('[data-rvw-catdrag]');
    const activeRow = event.target.closest?.('[data-rvw-rowdrag]');
    // 글칸 · 슬라이더 · 고르개 안에서 시작한 끌기는 칸 끌기가 아니다(글 고르기 등)
    if (activeRow && event.target.closest?.('input, textarea, select')) { event.preventDefault(); return; }
    try {
      if (activeRow && activeRow.dataset.rvwRowdrag) {
        drag = {type: 'row', hash: activeRow.dataset.rvwRowdrag};
        event.dataTransfer.setData(DND_ROW, drag.hash);
        event.dataTransfer.setData('text/plain', drag.hash);
        event.dataTransfer.effectAllowed = 'move';
        activeRow.classList.add('is-dragging');
      } else if (card) {
        drag = {type: 'item', hash: card.dataset.rvwCard};
        event.dataTransfer.setData(DND_ITEM, JSON.stringify({kind: tab, hash: drag.hash}));
        event.dataTransfer.setData('text/plain', drag.hash);   // 표준 자료형이 없으면 끌기를 취소하는 브라우저가 있다
        event.dataTransfer.effectAllowed = 'move';
        card.classList.add('is-dragging');
        panel.body.querySelector('[data-rvw-cats]')?.classList.add('is-dropzone');
      } else if (catRow) {
        drag = {type: 'cat', id: catRow.dataset.rvwCatdrag};
        event.dataTransfer.setData(DND_CAT, drag.id);
        event.dataTransfer.setData('text/plain', drag.id);
        event.dataTransfer.effectAllowed = 'move';
        catRow.classList.add('is-dragging');
      }
    } catch (_) { /* drag 값으로도 동작한다 */ }
    closeMenu();
  }

  function onDragEnd() {
    drag = null;
    clearDropMarks();
    panel?.body.querySelectorAll('.is-dragging').forEach(node => node.classList.remove('is-dragging'));
    panel?.body.querySelector('[data-rvw-cats]')?.classList.remove('is-dropzone');
  }

  function onDragOver(event) {
    const types = dndTypes(event);
    if (types.row) {
      const target = rowDropTarget(event);
      if (!target) return;
      event.preventDefault();
      event.dataTransfer.dropEffect = 'move';
      clearDropMarks();
      target.row.classList.add(target.after ? 'is-drop-after' : 'is-drop-before');
    } else if (types.item) {
      const zone = event.target.closest?.('[data-rvw-drop]');
      if (!zone) return;
      event.preventDefault();
      event.dataTransfer.dropEffect = 'move';
      clearDropMarks();
      zone.classList.add('is-drop');
    } else if (types.cat) {
      const row = event.target.closest?.('[data-rvw-catdrag]');
      if (!row) return;
      event.preventDefault();
      event.dataTransfer.dropEffect = 'move';
      clearDropMarks();
      const box = row.getBoundingClientRect();
      row.classList.add(event.clientY < box.top + box.height / 2 ? 'is-drop-before' : 'is-drop-after');
    }
  }

  function onDragLeave(event) {
    const zone = event.target.closest?.('[data-rvw-drop], [data-rvw-catdrag], [data-rvw-rowdrag]');
    if (zone && !zone.contains(event.relatedTarget)) zone.classList.remove('is-drop', 'is-drop-before', 'is-drop-after');
  }

  function onDrop(event) {
    const types = dndTypes(event);
    if (!types.item && !types.cat && !types.row) return;
    event.preventDefault();
    const point = {x: event.clientX, y: event.clientY};
    clearDropMarks();
    if (types.row) {
      const target = rowDropTarget(event);
      let hash = '';
      try { hash = event.dataTransfer.getData(DND_ROW) || ''; } catch (_) { hash = ''; }
      onDragEnd();
      if (target && hash) dropRow(hash, target);
      return;
    }
    if (types.item) {
      const zone = event.target.closest?.('[data-rvw-drop]');
      let hash = '';
      try { hash = JSON.parse(event.dataTransfer.getData(DND_ITEM) || '{}').hash || ''; } catch (_) { hash = ''; }
      hash = hash || (drag?.type === 'item' ? drag.hash : '');
      onDragEnd();
      if (!zone || !hash) return;
      const target = zone.dataset.rvwDrop;
      const item = lib[tab].items.find(i => String(i.file_hash) === hash);
      if (target === '__fav') { if (!item?.favorite) setFavorite(hash, true); return; }
      if (target === '__cluster') { openClusterPickMenu(point, item); return; }
      if (String(item?.category || '') === target) return;          // 제자리면 아무것도 안 한다
      moveTo([hash], target);
      return;
    }
    const row = event.target.closest?.('[data-rvw-catdrag]');
    const dragId = (() => { try { return event.dataTransfer.getData(DND_CAT); } catch (_) { return ''; } })() || drag?.id || '';
    const after = row ? event.clientY >= row.getBoundingClientRect().top + row.getBoundingClientRect().height / 2 : false;
    onDragEnd();
    if (row && dragId && row.dataset.rvwCatdrag !== dragId) reorderCategory(dragId, row.dataset.rvwCatdrag, after);
  }

  // ── 이벤트 ────────────────────────────────────────────────────────────────
  function index(el, attr) {
    return Number.parseInt(el.getAttribute(attr), 10);
  }

  function onClick(event) {
    const t = event.target;
    const moduleId = KINDS[tab];
    let el;
    if ((el = t.closest('[data-rvw-en]'))) {
      const i = index(el, 'data-rvw-en');
      const frame = (getModuleState(moduleId)?.frames || [])[i];
      if (frame) setModuleParam(moduleId, `enable_${i}`, String(!frame.is_enabled));
      return;
    }
    if ((el = t.closest('[data-rvw-open]'))) {
      const key = `${tab}:${index(el, 'data-rvw-open')}`;
      if (openRows.has(key)) openRows.delete(key); else openRows.add(key);
      renderActive();
      return;
    }
    if ((el = t.closest('[data-rvw-acp]'))) {
      const hash = el.dataset.rvwAcp;
      if (acpOpen.has(hash)) { acpOpen.delete(hash); saveAnimaPrompt(hash); } else acpOpen.add(hash);
      renderActive();
      return;
    }
    if ((el = t.closest('[data-rvw-remove]'))) {
      const i = index(el, 'data-rvw-remove');
      openRows.delete(`${tab}:${i}`);
      setModuleParam(moduleId, `remove_frame_${i}`, '');
      return;
    }
    if ((el = t.closest('[data-rvw-iechip]'))) {
      setModuleParam(KINDS.vibe, `info_extracted_${index(el, 'data-rvw-iechip')}`, el.dataset.ie);
      return;
    }
    if ((el = t.closest('[data-rvw-encode]'))) {
      el.disabled = true;
      el.textContent = '인코딩 중…';
      setModuleParam(KINDS.vibe, `encode_${index(el, 'data-rvw-encode')}`, el.dataset.ie);
      return;
    }
    if ((el = t.closest('[data-rvw-group]'))) {
      const state = lib.cr;
      if (state.group === el.dataset.rvwGroup) return;
      state.group = el.dataset.rvwGroup;
      state.filter = 'all';
      state.categoryId = '';
      state.selected = '';
      state.categories = [];
      loadLibrary(true);
      renderStore();
      return;
    }
    if ((el = t.closest('[data-rvw-filter]'))) {
      const state = lib[tab];
      const filter = el.dataset.rvwFilter;
      if (filter === 'clusters') {
        // 이미 클러스터 보기면 목록으로 돌아간다(멤버 편집 중에 다시 누른 손버릇).
        clusters.openId = state.filter === 'clusters' ? '' : clusters.openId;
      }
      state.filter = filter;
      state.categoryId = el.dataset.cat || '';
      state.selected = '';
      loadLibrary(true);
      renderStore();
      return;
    }
    if ((el = t.closest('[data-rvw-clapply]'))) {
      setModuleParam(KINDS.vibe, 'cluster_load', JSON.stringify({id: el.dataset.id, mode: el.dataset.rvwClapply}));
      return;
    }
    if ((el = t.closest('[data-rvw-men]'))) {
      const member = clusterById(clusters.openId)?.members?.find(m => m.index === index(el, 'data-rvw-men'));
      if (member) clusterOp({op: 'update', id: clusters.openId, index: member.index, enabled: !member.enabled});
      return;
    }
    if ((el = t.closest('[data-rvw-mie]'))) {
      clusterOp({op: 'update', id: clusters.openId, index: index(el, 'data-rvw-mie'), ie: Number(el.dataset.ie)});
      return;
    }
    if ((el = t.closest('[data-rvw-mremove]'))) {
      clusterOp({op: 'remove', id: clusters.openId, index: index(el, 'data-rvw-mremove')});
      return;
    }
    if ((el = t.closest('[data-rvw-clopen]'))) {
      clusters.openId = el.dataset.rvwClopen;
      renderStore();
      return;
    }
    if ((el = t.closest('[data-rvw-card]'))) {
      const state = lib[tab];
      const hash = el.dataset.rvwCard;
      state.selected = state.selected === hash ? '' : hash;
      state.ie = null;
      renderStore();
      return;
    }
    if ((el = t.closest('[data-rvw-pickie]'))) {
      const item = selectedItem();
      const slots = item ? activeSlots(item.file_hash) : [];
      // 이미 활성이면 그 칸의 IE 를 바꾼다(칸을 더 만들지 않는다).
      if (slots.length) slots.forEach(index => setModuleParam(KINDS.vibe, `info_extracted_${index}`, el.dataset.rvwPickie));
      lib.vibe.ie = Number(el.dataset.rvwPickie);
      renderStore();
      return;
    }
    if ((el = t.closest('[data-rvw-act]'))) {
      const act = el.dataset.rvwAct;
      if (act === 'upload') panel.body.querySelector('[data-rvw-file]').click();
      else if (act === 'paste') pasteImage(moduleId, {quiet: true});
      else if (act === 'import') openImportMenu(el);
      else if (act === 'apply') applySelected();
      else if (act === 'release') releaseSelected();
      else if (act === 'rename') renameSelected();
      else if (act === 'fav') { const item = selectedItem(); if (item) setFavorite(item.file_hash, !item.favorite); }
      else if (act === 'copycall') { const item = selectedItem(); if (item) copyCall(item); }
      else if (act === 'catmenu') openCategoryMenu(el);
      else if (act === 'clustermenu') { if (!clusters.loaded) loadClusters(); openClusterPickMenu(el, selectedItem()); }
      else if (act === 'delete') deleteSelected();
      else if (act === 'newcat') newCategory();
      else if (act === 'clnew') newClusterFromActive();
      else if (act === 'clback') { clusters.openId = ''; renderStore(); }
      else if (act === 'clmore') openClusterMoreMenu(el, el.dataset.id);
      else if (act === 'animamore') { animaMore = !animaMore; renderActive(); }
      else if (act === 'animareset') setModuleParam(KINDS.cr, 'anima_reset', '1');
      else if (act === 'stripold') stripOldPrefixBlocks();
      else if (act === 'addoninstall') {
        el.disabled = true;
        installRefAdapter()
          .then(() => requestModuleState(KINDS.cr))
          .catch(error => { showToast(String(error?.message || error), 'error'); el.disabled = false; });
      }
    }
  }

  function onDblClick(event) {
    const card = event.target.closest('[data-rvw-card]');
    if (!card) return;
    lib[tab].selected = card.dataset.rvwCard;
    lib[tab].ie = null;
    applySelected();
    renderStore();
  }

  function onContextMenu(event) {
    const card = event.target.closest('[data-rvw-card]');
    if (card) {
      event.preventDefault();
      closePreview();
      lib[tab].selected = card.dataset.rvwCard;
      lib[tab].ie = null;
      renderStore();
      openCardMenu({x: event.clientX, y: event.clientY});
      return;
    }
    const row = event.target.closest('[data-rvw-filter="category"]');
    if (!row) return;
    event.preventDefault();
    openCategoryRowMenu(row, row.dataset.cat);
  }

  // ── 캐릭터 프롬프트(사용자 지시 2026-10-23) ─────────────────────────────────────────────
  //  Character Ref 보관 그림마다 캐릭터 프롬프트를 하나 묶어 둔다 - 옛 데스크톱(Dev0714)의 'C1 할당' 을 되살린 것.
  //  저장 = character_reference/metadata/<해시>.json 의 character_prompt · character_uc(옛 형식 그대로 - 남아 있던 것이 보인다).
  //  [적용] = Character Find 와 같은 add_character(슬롯 맨 아래 · 같은 프롬프트가 있으면 그 슬롯을 켠다).
  //  [추가] · [편집] = 작은 창. [특징 추출] = 레퍼런스 인셋과 같은 WD 태거(그림이 외부로 나간다 - 누를 때만).
  function callPromptRows(item) {
    const has = !!String(item.call_prompt || '').trim() || !!String(item.call_uc || '').trim();
    return `<div class="rvw-menu-sep"></div><div class="rvw-menu-h">호출 프롬프트</div>`
      + (has
        ? `<button type="button" class="rvw-menu-i" data-rvw-menu="call:edit"><span class="rvw-menu-mark">✎</span>호출 프롬프트 편집</button>`
          + `<button type="button" class="rvw-menu-i is-danger" data-rvw-menu="call:delete"><span class="rvw-menu-mark">✕</span>호출 프롬프트 삭제</button>`
        : `<button type="button" class="rvw-menu-i is-new" data-rvw-menu="call:edit"><span class="rvw-menu-mark">＋</span>호출 프롬프트 추가</button>`);
  }

  function characterPromptRows(item) {
    if (tab !== 'cr') return '';
    if (crGrouped() && itemGroup(item) !== 'character') return callPromptRows(item);
    const has = !!String(item.character_prompt || '').trim();
    return `<div class="rvw-menu-sep"></div><div class="rvw-menu-h">캐릭터 프롬프트</div>`
      + (has
        ? `<button type="button" class="rvw-menu-i" data-rvw-menu="cp:apply"><span class="rvw-menu-mark">＋</span>캐릭터 프롬프트 적용</button>`
          + `<button type="button" class="rvw-menu-i" data-rvw-menu="cp:edit"><span class="rvw-menu-mark">✎</span>캐릭터 프롬프트 편집</button>`
          + `<button type="button" class="rvw-menu-i is-danger" data-rvw-menu="cp:delete"><span class="rvw-menu-mark">✕</span>캐릭터 프롬프트 삭제</button>`
        : `<button type="button" class="rvw-menu-i is-new" data-rvw-menu="cp:edit"><span class="rvw-menu-mark">＋</span>캐릭터 프롬프트 추가</button>`);
  }

  function itemName(item) {
    return String(item.display_name || item.name || item.file_hash || '');
  }

  // 고친 캐릭터 프롬프트의 기록 - 그보다 먼저 떠난 목록 요청의 답이 옛 글로 덮지 않게(Codex 리뷰 2026-10-23).
  let crMutationClock = 0;
  const crMutations = new Map();   // file_hash -> {at, character_prompt, character_uc}
  function keepNewerCharacterPrompts(items, startedAt) {
    items.forEach(item => {
      const m = crMutations.get(String(item.file_hash));
      if (m && m.at > startedAt) Object.assign(item, m.fields);
    });
  }

  /** 캐릭터 슬롯이 '같은 캐릭터' 인가 - 서버의 add_character 중복 판정(_set_mark)과 Character Find 와 같은 잣대. */
  function promptMark(prompt, uc) {
    const norm = text => String(text || '').split(',').map(part => part.trim()).filter(Boolean).join(', ');
    const parts = String(prompt || '').split(',').map(part => part.trim()).filter(Boolean);
    if (parts.length && ['girl', 'boy', 'other'].includes(parts[0].toLowerCase())) parts.shift();
    const p = parts.join(', ');
    const u = norm(uc);
    return (p || u) ? `${p}\u0000${u}` : '';
  }

  function activeCharacterSlots() {
    return (getModuleState('character')?.characters || [])
      .map((character, index) => ({character, index}))
      .filter(slot => slot.character && slot.character.active);
  }

  function matchingCharacterSlots(item) {
    const mark = promptMark(item.character_prompt, item.character_uc);
    if (!mark) return [];
    return activeCharacterSlots().filter(({character}) => promptMark(character.prompt, character.uc) === mark);
  }

  /** 이 그림의 캐릭터 프롬프트와 꼭 같은 슬롯을 걷는다(뒤 번호부터 - 앞을 지우면 뒤 번호가 당겨진다).
   *  지우는 조건은 서버가 **지금의 내용**으로 다시 본다(`if_match`) - 그사이 고친 슬롯은 안 지운다(Codex 리뷰 2026-10-23).
   *  끝났는지는 다음 상태로 확인해 알린다 - 보냈다고 지워진 것이 아니다. */
  function releaseCharacterPrompt(item) {
    const slots = matchingCharacterSlots(item).sort((a, b) => b.index - a.index);
    if (!slots.length) return;
    const condition = JSON.stringify({if_match: {prompt: String(item.character_prompt || ''), uc: String(item.character_uc || '')}});
    let sent = 0;
    slots.forEach(({character, index}) => {
      if (setModuleParam('character', `remove_character_${index}`, condition, {slotUuid: character.slot_uuid}) !== false) sent += 1;
    });
    if (sent < slots.length) { showToast('연결이 끊겨 캐릭터 슬롯을 다 걷지 못했습니다', 'error'); return; }
    // 끝났는지는 **짚은 슬롯(uuid)이 새 상태에서 사라졌는가** 로 본다 - 내용으로 보면 서버가 '그사이 고쳤다' 며 남긴 슬롯도
    // 더는 안 맞으니 걷은 것처럼 보였다(Codex 리뷰 2026-10-23). 새 상태가 안 왔으면 모른다고 알린다.
    const name = itemName(item);
    const targets = slots.map(({character}) => String(character.slot_uuid || '')).filter(Boolean);
    const before = getModuleState('character');
    win.setTimeout(() => {
      const now = getModuleState('character');
      if (!targets.length || now === before) {
        showToast(`${name} 의 캐릭터 슬롯을 걷었는지 아직 확인하지 못했습니다 - 슬롯을 확인해 주세요`, 'info');
        return;
      }
      const alive = new Set((now?.characters || []).map(character => String(character.slot_uuid || '')));
      const left = targets.filter(uuid => alive.has(uuid)).length;
      showToast(left ? `${name} 의 캐릭터 슬롯 ${left}개는 그사이 바뀌어 남겨 두었습니다 - 필요하면 슬롯에서 지워 주세요`
        : `${name} 의 캐릭터 슬롯도 걷었습니다`, 'info');
    }, 1200);
  }

  /** 서버가 돌려준 항목으로 CR 목록을 고친다 - 저장하는 사이 탭을 바꿨어도 CR 쪽을 고친다. */
  function replaceCrItem(next) {
    if (!next || !next.file_hash) return;
    crMutationClock += 1;
    // 캐릭터 프롬프트 · 호출 프롬프트 · 켜기 - 그보다 먼저 떠난 목록 답이 옛 글로 덮지 않게
    const fields = {};
    ['character_prompt', 'character_uc', 'call_prompt', 'call_uc', 'call_prompt_on']
      .forEach(key => { if (key in next) fields[key] = next[key]; });
    crMutations.set(String(next.file_hash), {at: crMutationClock, fields});
    const items = lib.cr.items;
    const at = items.findIndex(item => String(item.file_hash) === String(next.file_hash));
    if (at >= 0) items[at] = {...items[at], ...next};
    if (tab === 'cr') renderStore();
  }

  function applyCharacterPrompt(item) {
    const prompt = String(item.character_prompt || '').trim();
    if (!prompt) return false;
    // Character Find 와 같은 확인(사용자 지시 · Codex 리뷰 2026-10-23): 같은 것이 있으면 서버가 그 슬롯을 켠다 - 자리를 안 먹는다.
    // 없고 슬롯이 다 찼으면 서버가 조용히 안 넣으므로 여기서 알린다.
    const duplicate = matchingCharacterSlots(item)[0];
    const max = Number(getModuleState('character')?.max_slots) || 0;
    if (!duplicate && max && activeCharacterSlots().length >= max) {
      showToast(`활성 캐릭터 슬롯은 최대 ${max}개입니다 - 하나를 비운 뒤 다시 하세요`, 'info');
      return false;
    }
    const sent = setModuleParam('character', 'add_character', JSON.stringify({
      prompt, uc: String(item.character_uc || '').trim(), custom_name: itemName(item),
    }));
    if (sent === false) {
      showToast('연결이 끊겨 캐릭터 프롬프트를 넣지 못했습니다', 'error');
      return false;
    }
    showToast(duplicate ? `${itemName(item)} 의 캐릭터 프롬프트는 이미 슬롯에 있습니다 - 그 슬롯을 켭니다`
      : `${itemName(item)} 의 캐릭터 프롬프트를 슬롯 맨 아래에 담았습니다`, 'info');
    return true;
  }

  async function saveCharacterPrompt(fileHash, prompt, uc) {
    const data = await api('/api/ref-vibe/library/character-prompt', {method: 'POST', body: {file_hash: fileHash, prompt, uc}});
    replaceCrItem(data.item || data);
    return data;
  }

  async function deleteCharacterPrompt(item) {
    const ok = await confirmDialog(`"${itemName(item)}" 의 캐릭터 프롬프트를 지웁니다. 그림과 이름은 그대로입니다.`,
      {title: '캐릭터 프롬프트 삭제', okText: '지우기'});
    if (!ok) return;
    try {
      await saveCharacterPrompt(item.file_hash, '', '');
      showToast('캐릭터 프롬프트를 지웠습니다', 'success');
    } catch (error) {
      showToast(`캐릭터 프롬프트를 못 지웠습니다: ${error.message || error}`, 'error');
    }
  }

  let cpBox = null;            // 열린 추가 · 편집 창 {el, hash, extracted, extracting}
  function closeCharacterPrompt() {
    if (!cpBox) return;
    cpBox.endDrag?.();                 // 끌던 중에 Esc 로 닫아도 문서의 pointermove/up 이 남지 않게(Codex 리뷰 2026-10-23)
    cpBox.el.remove();
    doc.removeEventListener('keydown', onCharacterPromptKey, true);
    cpBox = null;
  }

  function onCharacterPromptKey(event) {
    if (event.key === 'Escape' && cpBox) { event.preventDefault(); event.stopPropagation(); closeCharacterPrompt(); }
  }

  function cpModeText(extracted, mode) {
    if (!extracted) return '';
    const tags = mode === 'clothes' ? extracted.clothes
      : mode === 'both' ? [...extracted.features, ...extracted.clothes] : extracted.features;
    return tags.join(', ');
  }

  function openCharacterPrompt(item) {
    closeCharacterPrompt();
    const el = doc.createElement('div');
    el.className = 'rvw-cp';
    el.setAttribute('role', 'dialog');
    el.setAttribute('aria-label', '캐릭터 프롬프트');
    const thumb = item.thumbnail_url ? `<img class="rvw-cp-im" src="${escHtml(item.thumbnail_url)}" alt="">` : '<span class="rvw-cp-im is-empty">enc</span>';
    el.innerHTML = `<div class="rvw-cp-head"><span class="rvw-cp-title">캐릭터 프롬프트 — ${escHtml(itemName(item))}</span>`
      + `<button type="button" class="rvw-cp-x" data-cp="close" aria-label="닫기">✕</button></div>`
      + `<div class="rvw-cp-top">${thumb}<div class="rvw-cp-tools">`
      + `<div class="rvw-cp-row"><button type="button" class="rvw-btn" data-cp="extract">특징 추출</button>`
      + `<span class="rvw-cp-note">그림이 WD 태거(huggingface)로 나갑니다 - 누를 때만</span></div>`
      + `<div class="rvw-cp-row" data-cp-modes hidden><span class="rvw-cp-note">추출 결과</span>`
      + `<button type="button" class="rvw-chip on" data-cp-mode="features">특징만</button>`
      + `<button type="button" class="rvw-chip" data-cp-mode="both">특징+의상</button>`
      + `<button type="button" class="rvw-chip" data-cp-mode="clothes">의상만</button></div></div></div>`
      + `<label class="rvw-cp-k">CHARACTER PROMPT<textarea class="rvw-cp-text" data-cp-prompt rows="4" spellcheck="false"`
      + ` placeholder="girl, orange hair, long hair …">${escHtml(String(item.character_prompt || ''))}</textarea></label>`
      + `<label class="rvw-cp-k">CHARACTER NEGATIVE (선택)<textarea class="rvw-cp-text" data-cp-uc rows="2" spellcheck="false">`
      + `${escHtml(String(item.character_uc || ''))}</textarea></label>`
      + `<div class="rvw-cp-foot"><button type="button" class="rvw-btn" data-cp="cancel">취소</button>`
      + `<button type="button" class="rvw-btn is-accent" data-cp="save">저장</button></div>`;
    doc.body.appendChild(el);
    cpBox = {el, hash: String(item.file_hash), extracted: null, extracting: false};
    doc.addEventListener('keydown', onCharacterPromptKey, true);
    attachCpDrag(el);
    el.addEventListener('click', event => {
      const mode = event.target.closest('[data-cp-mode]');
      if (mode && cpBox?.extracted) {
        el.querySelectorAll('[data-cp-mode]').forEach(b => b.classList.toggle('on', b === mode));
        el.querySelector('[data-cp-prompt]').value = cpModeText(cpBox.extracted, mode.dataset.cpMode);
        return;
      }
      const act = event.target.closest('[data-cp]')?.dataset.cp;
      if (act === 'close' || act === 'cancel') closeCharacterPrompt();
      else if (act === 'extract') extractCharacterPrompt();
      else if (act === 'save') submitCharacterPrompt();
    });
    el.querySelector('[data-cp-prompt]').focus();
  }

  // 의상 · 스타일 그림의 호출 프롬프트 창 - 캐릭터 프롬프트 창과 같은 틀(같은 자리 · 하나만 연다)
  function openCallPrompt(item) {
    closeCharacterPrompt();
    const el = doc.createElement('div');
    el.className = 'rvw-cp';
    el.setAttribute('role', 'dialog');
    el.setAttribute('aria-label', '호출 프롬프트');
    const label = groupLabel(itemGroup(item));
    el.innerHTML = `<div class="rvw-cp-head"><span class="rvw-cp-title">호출 프롬프트 — ${escHtml(itemName(item))} (${escHtml(label)})</span>`
      + `<button type="button" class="rvw-cp-x" data-cp="close" aria-label="닫기">✕</button></div>`
      + `<label class="rvw-cp-on"><input type="checkbox" data-cp-on${item.call_prompt_on !== false ? ' checked' : ''}>호출시 추가 프롬프트 적용</label>`
      + `<label class="rvw-cp-k">PROMPT<textarea class="rvw-cp-text" data-cp-prompt rows="3" spellcheck="false"`
      + ` placeholder="white dress, sundress …">${escHtml(String(item.call_prompt || ''))}</textarea></label>`
      + `<label class="rvw-cp-k">NEGATIVE (선택)<textarea class="rvw-cp-text" data-cp-uc rows="2" spellcheck="false">`
      + `${escHtml(String(item.call_uc || ''))}</textarea></label>`
      + `<div class="rvw-cp-note">부른 자리에 글 그대로 넣습니다 · 네거티브는 부른 칸의 네거티브 끝에 · ref: 는 못 씁니다</div>`
      + `<div class="rvw-cp-foot"><button type="button" class="rvw-btn" data-cp="cancel">취소</button>`
      + `<button type="button" class="rvw-btn is-accent" data-cp="save">저장</button></div>`;
    doc.body.appendChild(el);
    cpBox = {el, hash: String(item.file_hash), extracted: null, extracting: false};
    doc.addEventListener('keydown', onCharacterPromptKey, true);
    attachCpDrag(el);
    el.addEventListener('click', event => {
      const act = event.target.closest('[data-cp]')?.dataset.cp;
      if (act === 'close' || act === 'cancel') closeCharacterPrompt();
      else if (act === 'save') submitCallPrompt(item);
    });
    el.querySelector('[data-cp-prompt]').focus();
  }

  async function submitCallPrompt(item) {
    const box = cpBox;
    if (!box) return;
    const save = box.el.querySelector('[data-cp="save"]');
    save.disabled = true;
    try {
      await editCallPrompt(item, {
        call_prompt: box.el.querySelector('[data-cp-prompt]').value,
        call_uc: box.el.querySelector('[data-cp-uc]').value,
        call_prompt_on: box.el.querySelector('[data-cp-on]').checked,
      });
      showToast('호출 프롬프트를 저장했습니다', 'success');
      if (cpBox === box) closeCharacterPrompt();
    } catch (error) {
      showToast(`호출 프롬프트를 저장하지 못했습니다: ${error.message || error}`, 'error');
      if (cpBox === box) save.disabled = false;
    }
  }

  async function deleteCallPrompt(item) {
    const ok = await confirmDialog(`"${itemName(item)}" 의 호출 프롬프트를 지웁니다. 그림과 이름은 그대로입니다.`,
      {title: '호출 프롬프트 삭제', okText: '지우기'});
    if (!ok) return;
    try {
      await editCallPrompt(item, {call_prompt: '', call_uc: ''});
      showToast('호출 프롬프트를 지웠습니다', 'success');
    } catch (error) {
      showToast(`호출 프롬프트를 못 지웠습니다: ${error.message || error}`, 'error');
    }
  }

  // 머리를 잡고 끌어 옮긴다(사용자 지시 2026-10-23 - 에셋 창의 프롬프트를 옆에 두고 옮겨 적는다). 창 밖으로는 못 나간다.
  function attachCpDrag(el) {
    el.querySelector('.rvw-cp-head').addEventListener('pointerdown', event => {
      if (event.button !== 0 || event.target.closest('[data-cp]')) return;
      event.preventDefault();
      const start = el.getBoundingClientRect();
      const dx = event.clientX - start.left;
      const dy = event.clientY - start.top;
      el.style.transform = 'none';
      el.style.left = `${Math.round(start.left)}px`;
      el.style.top = `${Math.round(start.top)}px`;
      el.classList.add('is-drag');
      const move = e => {
        const r = el.getBoundingClientRect();
        const left = Math.max(0, Math.min(e.clientX - dx, win.innerWidth - r.width));
        const top = Math.max(0, Math.min(e.clientY - dy, win.innerHeight - 40));
        el.style.left = `${Math.round(left)}px`;
        el.style.top = `${Math.round(top)}px`;
      };
      const box = cpBox;
      const up = () => {
        el.classList.remove('is-drag');
        doc.removeEventListener('pointermove', move);
        doc.removeEventListener('pointerup', up);
        doc.removeEventListener('pointercancel', up);
        if (box && box.endDrag === up) box.endDrag = null;
      };
      if (box) box.endDrag = up;
      doc.addEventListener('pointermove', move);
      doc.addEventListener('pointerup', up);
      doc.addEventListener('pointercancel', up);
    });
  }

  async function extractCharacterPrompt() {
    const box = cpBox;
    if (!box || box.extracting) return;
    box.extracting = true;
    const button = box.el.querySelector('[data-cp="extract"]');
    button.disabled = true;
    button.textContent = '특징 추출 중…';
    try {
      const data = await api('/api/ref-vibe/library/extract-features', {method: 'POST', body: {file_hash: box.hash}});
      if (cpBox !== box) return;            // 기다리는 사이 창을 닫았거나 다른 그림을 열었다 - 버린다
      // 사전에 없는 태그(unknown)는 넣지 않는다 - 레퍼런스 인셋과 같다(사용자 결정 2026-10-18).
      box.extracted = {
        features: (data.keep || []).map(String),
        clothes: (data.dropped || []).filter(row => row && row.group === '의상').map(row => String(row.tag)),
      };
      box.el.querySelector('[data-cp-modes]').hidden = false;
      box.el.querySelectorAll('[data-cp-mode]').forEach(b => b.classList.toggle('on', b.dataset.cpMode === 'features'));
      box.el.querySelector('[data-cp-prompt]').value = cpModeText(box.extracted, 'features');
    } catch (error) {
      if (cpBox === box) showToast(`특징을 뽑지 못했습니다: ${error.message || error}`, 'error');
    } finally {
      box.extracting = false;
      if (cpBox === box) {
        button.disabled = false;
        button.textContent = '특징 추출';
      }
    }
  }

  async function submitCharacterPrompt() {
    const box = cpBox;
    if (!box) return;
    const prompt = box.el.querySelector('[data-cp-prompt]').value.trim();
    const uc = box.el.querySelector('[data-cp-uc]').value.trim();
    if (!prompt) { showToast('캐릭터 프롬프트를 적어 주세요 - 지우려면 우클릭 [캐릭터 프롬프트 삭제]', 'info'); return; }
    const save = box.el.querySelector('[data-cp="save"]');
    save.disabled = true;
    try {
      await saveCharacterPrompt(box.hash, prompt, uc);
      showToast('캐릭터 프롬프트를 저장했습니다', 'success');
      if (cpBox === box) closeCharacterPrompt();
    } catch (error) {
      showToast(`캐릭터 프롬프트를 저장하지 못했습니다: ${error.message || error}`, 'error');
      if (cpBox === box) save.disabled = false;
    }
  }

  // ── 보관 그림 보내기(우클릭 · 사용자 지시 2026-11-25) ──
  //  캐릭터 · 의상 · 스타일 중 다른 분류로. 그 분류의 미분류로 가고, 다음 [적용] 의 종류도 그 분류의 것이 된다
  //  (의상 = Outfit · 스타일 = Style). 활성 칸은 건드리지 않는다 - 활성 칸과 보관함은 따로다.
  function groupRows(item) {
    if (!crGrouped()) return '';
    const current = String(item.group || lib.cr.group);
    return `<div class="rvw-menu-sep"></div><div class="rvw-menu-h">보내기</div>`
      + CR_GROUPS.filter(([g]) => g !== current).map(([g, label]) => `<button type="button" class="rvw-menu-i" data-rvw-menu="grp:${g}">`
        + `<span class="rvw-menu-mark">→</span>${label}</button>`).join('');
  }

  async function setItemGroup(item, group) {
    try {
      await api('/api/ref-vibe/library/item', {method: 'POST',
        body: {kind: API_KIND.cr, file_hash: item.file_hash, group, model: lib.cr.model}});
      lib.cr.selected = '';
      showToast(`${itemName(item)} → ${groupLabel(group)}`, 'info');
      loadLibrary(true);
    } catch (error) {
      showToast(`보내지 못했습니다: ${error.message || error}`, 'error');
    }
  }

  /** 썸네일 우클릭(사용자 지시 2026-10-23) - 카테고리 옮기기 · 지우기를 한 자리에서. 옮길 곳은 메뉴 안에 바로 나열한다. */
  function openCardMenu(point) {
    const item = selectedItem();
    if (!item) return;
    const current = String(item.category || '');
    const cats = lib[tab].categories.map(c => `<button type="button" class="rvw-menu-i${c.id === current ? ' is-selected' : ''}" data-rvw-menu="cat:${escHtml(c.id)}">`
      + `<span class="rvw-menu-mark">${c.id === current ? '✓' : ''}</span>${escHtml(c.name)}</button>`).join('')
      + `<button type="button" class="rvw-menu-i${current ? '' : ' is-selected'}" data-rvw-menu="cat:"><span class="rvw-menu-mark">${current ? '' : '✓'}</span>미분류</button>`
      + `<button type="button" class="rvw-menu-i is-new" data-rvw-menu="newcat"><span class="rvw-menu-mark">+</span>새 카테고리로</button>`;
    const sameModel = c => !c.model || c.model === lib.vibe.model;
    const clusterRows = tab === 'vibe'
      ? `<div class="rvw-menu-sep"></div><div class="rvw-menu-h">클러스터에 넣기</div>`
        + (clusters.list.length
          ? clusters.list.map(c => `<button type="button" class="rvw-menu-i${sameModel(c) ? '' : ' is-off'}" data-rvw-menu="${sameModel(c) ? `cl:${escHtml(c.id)}` : ''}">`
            + `<span class="rvw-menu-mark">◆</span>${escHtml(c.name)}</button>`).join('')
          : `<div class="rvw-menu-h">클러스터가 없습니다</div>`)
      : '';
    const applied = activeSlots(item.file_hash);
    const hasPrompt = tab === 'cr' && !!String(item.character_prompt || '').trim();
    const pairedSlots = hasPrompt ? matchingCharacterSlots(item) : [];
    openMenu(point, (applied.length
      ? `<button type="button" class="rvw-menu-i" data-rvw-menu="release"><span class="rvw-menu-mark">■</span>해제 (${slotLabel(applied)})</button>`
        // 같은 캐릭터 프롬프트(글 + 네거티브가 꼭 같은 것)가 슬롯에 있으면 함께 걷는다(사용자 지시 2026-10-23).
        + (pairedSlots.length ? `<button type="button" class="rvw-menu-i" data-rvw-menu="cp:release"><span class="rvw-menu-mark">■</span>REF+프롬프트 해제</button>` : '')
      : `<button type="button" class="rvw-menu-i" data-rvw-menu="apply"><span class="rvw-menu-mark">▶</span>적용</button>`
        + (hasPrompt ? `<button type="button" class="rvw-menu-i" data-rvw-menu="cp:both"><span class="rvw-menu-mark">▶</span>REF+프롬프트 적용</button>` : ''))
      + `<button type="button" class="rvw-menu-i" data-rvw-menu="rename"><span class="rvw-menu-mark"></span>이름 바꾸기</button>`
      + (tab === 'cr' ? `<button type="button" class="rvw-menu-i" data-rvw-menu="dup"><span class="rvw-menu-mark">⧉</span>복제본 만들기</button>`
        + `<button type="button" class="rvw-menu-i" data-rvw-menu="crop"><span class="rvw-menu-mark">⌗</span>이미지 크롭</button>` : '')
      + `<button type="button" class="rvw-menu-i" data-rvw-menu="fav"><span class="rvw-menu-mark">★</span>${item.favorite ? '즐겨찾기 풀기' : '즐겨찾기'}</button>`
      + groupRows(item)
      + `<div class="rvw-menu-sep"></div><div class="rvw-menu-h">카테고리로 옮기기</div>` + cats
      + characterPromptRows(item)
      + clusterRows
      + `<div class="rvw-menu-sep"></div>`
      + `<button type="button" class="rvw-menu-i is-danger" data-rvw-menu="delete"><span class="rvw-menu-mark"></span>보관함에서 삭제</button>`, async op => {
      if (op === 'cp:apply') { applyCharacterPrompt(item); return; }
      if (op === 'cp:both') { applySelected(); applyCharacterPrompt(item); return; }
      if (op === 'cp:release') { releaseSelected(); releaseCharacterPrompt(item); return; }
      if (op === 'cp:edit') { openCharacterPrompt(item); return; }
      if (op === 'cp:delete') { deleteCharacterPrompt(item); return; }
      if (op === 'call:edit') { openCallPrompt(item); return; }
      if (op === 'call:delete') { deleteCallPrompt(item); return; }
      if (op === 'apply') applySelected();
      else if (op === 'release') releaseSelected();
      else if (op === 'rename') renameSelected();
      else if (op === 'dup') duplicateSelected();
      else if (op === 'crop') cropSelected();
      else if (op === 'fav') setFavorite(item.file_hash, !item.favorite);
      else if (op === 'delete') deleteSelected();
      else if (op === 'newcat') { const made = await newCategory(); if (made) moveTo([item.file_hash], made); }
      else if (op.startsWith('cat:')) { const target = op.slice(4); if (target !== current) moveTo([item.file_hash], target); }
      else if (op.startsWith('cl:')) addToCluster(op.slice(3), item);
      else if (op.startsWith('grp:')) setItemGroup(item, op.slice(4));
    });
    if (tab === 'vibe' && !clusters.loaded) loadClusters();
  }

  // ── 마우스를 올리면 크게(사용자 지시 2026-10-23 - Artist · Character Find 썸네일 확대와 같은 결) ──
  //  창 왼쪽(자리가 없으면 오른쪽)에 640px 판으로. 옷은 Character Find 의 `.cq-find-zoom` 을 그대로 입는다.
  let previewEl = null;
  let previewKey = '';
  function closePreview() {
    if (previewEl) previewEl.hidden = true;
    previewKey = '';
  }

  function previewSource(target) {
    const card = target.closest?.('[data-rvw-card]');
    if (card) {
      const item = lib[tab].items.find(i => String(i.file_hash) === card.dataset.rvwCard);
      if (!item || !item.thumbnail_url) return null;
      const note = tab === 'vibe'
        ? `IE ${(item.encoding_keys || []).map(k => fmt(k)).join(' · ')}`
        : `${item.settings?.reference_type || 'character&style'} · S ${fmt(item.settings?.strength ?? 1)} · F ${fmt(item.settings?.fidelity ?? 0.8)}`;
      return {key: `card:${tab}:${item.file_hash}`, src: `${item.thumbnail_url}&size=640`, title: item.display_name || item.file_hash, note, anchor: card};
    }
    // 활성 CR 줄 썸네일(2026-11-25) - 줄을 한 줄로 접으며 이름을 숨겨 그림으로 구분한다. 보관함에 있으면 그 640px 판.
    const crThumb = target.closest?.('[data-rvw-crth]');
    if (crThumb) {
      const i = Number(crThumb.dataset.rvwCrth);
      const frame = (getModuleState(KINDS.cr)?.frames || [])[i];
      if (!frame) return null;
      const item = lib.cr.items.find(it => String(it.file_hash) === String(frame.file_hash || ''));
      const src = item?.thumbnail_url ? `${item.thumbnail_url}&size=640`
        : (frame.thumbnail ? `data:image/jpeg;base64,${frame.thumbnail}` : '');
      if (!src) return null;
      return {key: `crrow:${i}:${frame.file_hash || src.length}`, src, title: `R${i + 1} · ${frameName(frame)}`,
        note: `${frame.reference_type || 'character&style'} · S ${fmt(frame.strength ?? 1)}`, anchor: crThumb.closest('.rvw-row') || crThumb};
    }
    const thumb = target.closest?.('.rvw-mrow img.rvw-th');
    if (thumb) {
      const row = thumb.closest('.rvw-mrow');
      return {key: `member:${thumb.getAttribute('src')}`, src: `${thumb.getAttribute('src')}&size=640`,
        title: row.querySelector('.rvw-name')?.textContent || '', note: '', anchor: row};
    }
    return null;
  }

  function showPreview(source) {
    if (!previewEl) {
      previewEl = doc.createElement('div');
      previewEl.className = 'cq-find-zoom rvw-zoom';
      previewEl.setAttribute('aria-hidden', 'true');
      doc.body.appendChild(previewEl);
    }
    if (previewKey !== source.key) {
      previewKey = source.key;
      previewEl.innerHTML = `<img alt="" decoding="async" src="${escHtml(source.src)}">`
        + `<div class="cq-find-zoom-cap"><b>${escHtml(source.title)}</b><span>${escHtml(source.note)}</span></div>`;
      // ⚠️ 처음 올렸을 때는 큰 그림이 아직 안 받아져 카드 높이가 글줄뿐이다 - 그 높이로 자리를 잡으면 그림이 들어온 뒤
      //    화면 아래로 삐져나갔다(사용자 제보 2026-10-23: 두 번째부터는 캐시라 맞았다). 그림이 들어오면 다시 앉힌다.
      const img = previewEl.querySelector('img');
      const key = source.key;
      if (img && !img.complete) img.addEventListener('load', () => { if (previewKey === key && !previewEl.hidden) placePreview(source); }, {once: true});
    }
    previewEl.hidden = false;
    placePreview(source);
  }

  function placePreview(source) {
    if (!source.anchor.isConnected) return;
    const margin = 8;
    const winBox = panel.el.getBoundingClientRect();
    const row = source.anchor.getBoundingClientRect();
    const width = previewEl.offsetWidth;
    const height = previewEl.offsetHeight;
    let left = winBox.left - width - margin;
    if (left < margin) left = Math.min(win.innerWidth - width - margin, winBox.right + margin);
    const top = Math.max(margin, Math.min(row.top + row.height / 2 - height / 2, win.innerHeight - height - margin));
    previewEl.style.left = `${Math.round(left)}px`;
    previewEl.style.top = `${Math.round(top)}px`;
  }

  function onPointerOver(event) {
    if (drag || menu) { closePreview(); return; }
    const source = previewSource(event.target);
    if (source) showPreview(source); else closePreview();
  }

  let qTimer = 0;
  function onInput(event) {
    const t = event.target;
    if (t.matches('[data-rvw-rs]')) {
      const out = panel.body.querySelector(`[data-rvw-rs-out="${t.dataset.rvwRs}"]`);
      if (out) out.textContent = fmt(Number(t.value) / 100);
    } else if (t.matches('[data-rvw-ie]')) {
      const out = panel.body.querySelector(`[data-rvw-ie-out="${t.dataset.rvwIe}"]`);
      const ie = fmt(Number(t.value) / 100);
      if (out) out.textContent = ie;
      const encode = panel.body.querySelector(`[data-rvw-encode="${t.dataset.rvwIe}"]`);
      if (encode) {
        const frame = (getModuleState(KINDS.vibe)?.frames || [])[Number(t.dataset.rvwIe)];
        const has = encodedKeys(frame || {}).some(k => Math.abs(k - Number(ie)) < 1e-6);
        encode.dataset.ie = ie;
        encode.textContent = `IE ${ie} 인코딩 (2 Anlas)`;
        encode.classList.toggle('is-hidden', has);
      }
    } else if (t.matches('[data-rvw-cr]')) {
      const out = panel.body.querySelector(`[data-rvw-crnum="${t.dataset.rvwCr}"][data-index="${t.dataset.index}"]`);
      if (out) out.value = fmt(Number(t.value) / 20);
    } else if (t.matches('[data-rvw-anima]')) {
      const out = panel.body.querySelector(`[data-rvw-anima-out="${t.dataset.rvwAnima}"]`);
      if (out) out.textContent = fmt(Number(t.value) / Number(t.dataset.scale), Number(t.dataset.digits));
    } else if (t.matches('[data-rvw-acp-text]')) {
      acpDrafts.set(t.dataset.rvwAcpText, t.value);
    } else if (t.matches('[data-rvw-mrs]')) {
      const out = panel.body.querySelector(`[data-rvw-mrs-out="${t.dataset.rvwMrs}"]`);
      if (out) out.textContent = fmt(Number(t.value) / 100);
    } else if (t.matches('[data-rvw-q]')) {
      if (inClusters()) { clusters.q = t.value; renderStore(); return; }
      const state = lib[tab];
      state.q = t.value;
      win.clearTimeout(qTimer);
      qTimer = win.setTimeout(() => loadLibrary(true), 250);
    }
  }

  function onChange(event) {
    const t = event.target;
    if (t.matches('[data-rvw-callon]')) {
      const item = selectedItem();
      if (item) setCallPromptOn(item, t.checked);
      return;
    }
    if (t.matches('[data-rvw-rs]')) {
      setModuleParam(KINDS.vibe, `ref_strength_${t.dataset.rvwRs}`, fmt(Number(t.value) / 100));
    } else if (t.matches('[data-rvw-rsnum]')) {
      const value = Math.max(-1, Math.min(1, Number(t.value)));
      if (Number.isFinite(value)) setModuleParam(KINDS.vibe, `ref_strength_${t.dataset.rvwRsnum}`, fmt(value));
    } else if (t.matches('[data-rvw-ie]')) {
      // 인코딩된 IE 면 바로 쓴다. 아니면 인코딩 단추가 뜬다(값은 아직 안 보낸다 - 인코딩과 어긋난 IE 방지).
      const ie = fmt(Number(t.value) / 100);
      const frame = (getModuleState(KINDS.vibe)?.frames || [])[Number(t.dataset.rvwIe)];
      if (encodedKeys(frame || {}).some(k => Math.abs(k - Number(ie)) < 1e-6)) {
        setModuleParam(KINDS.vibe, `info_extracted_${t.dataset.rvwIe}`, ie);
      }
    } else if (t.matches('[data-rvw-mrs]')) {
      clusterOp({op: 'update', id: clusters.openId, index: Number(t.dataset.rvwMrs), rs: Number(fmt(Number(t.value) / 100))});
    } else if (t.matches('[data-rvw-cr]')) {
      setModuleParam(KINDS.cr, `${t.dataset.rvwCr}_${t.dataset.index}`, fmt(Number(t.value) / 20));
    } else if (t.matches('[data-rvw-crnum]')) {
      // 직접 친 값 - 0 ~ 모델 상한 · 0.05 단위(웹 슬라이더와 같은 칸)
      const top = Number(t.dataset.max) || 1;
      const typed = Number(t.value);
      const value = Math.round(Math.max(0, Math.min(top, Number.isFinite(typed) ? typed : 0)) * 20) / 20;
      t.value = fmt(value);
      const range = panel.body.querySelector(`[data-rvw-cr="${t.dataset.rvwCrnum}"][data-index="${t.dataset.index}"]`);
      if (range) range.value = String(Math.round(value * 20));
      setModuleParam(KINDS.cr, `${t.dataset.rvwCrnum}_${t.dataset.index}`, fmt(value));
    } else if (t.matches('[data-rvw-type]')) {
      const frame = (getModuleState(KINDS.cr)?.frames || [])[Number(t.dataset.rvwType)];
      const current = String(frame?.reference_type || 'character&style');
      // Char&Style · Character 는 지금의 '같은 옷 유지' 를 이어 간다(Style · Outfit 에서 오면 웹 기본 = 켬).
      const keep = crIsCharType(current) ? crKeepOutfit(current) : true;
      setModuleParam(KINDS.cr, `ref_type_${t.dataset.rvwType}`, crIsCharType(t.value) ? crCharType(t.value, keep) : t.value);
    } else if (t.matches('[data-rvw-keep]')) {
      const frame = (getModuleState(KINDS.cr)?.frames || [])[Number(t.dataset.rvwKeep)];
      setModuleParam(KINDS.cr, `ref_type_${t.dataset.rvwKeep}`, crCharType(crCharBase(String(frame?.reference_type || '')), t.checked));
    } else if (t.matches('[data-rvw-anima]')) {
      setModuleParam(KINDS.cr, `anima_${t.dataset.rvwAnima}`, fmt(Number(t.value) / Number(t.dataset.scale), Number(t.dataset.digits)));
    } else if (t.matches('[data-rvw-anima-sel]')) {
      setModuleParam(KINDS.cr, `anima_${t.dataset.rvwAnimaSel}`, t.value);
    } else if (t.matches('[data-rvw-anima-opt]')) {
      setModuleParam(KINDS.cr, `anima_${t.dataset.rvwAnimaOpt}`, String(t.checked));
    } else if (t.matches('[data-rvw-acp-text]')) {
      acpDrafts.set(t.dataset.rvwAcpText, t.value);
      saveAnimaPrompt(t.dataset.rvwAcpText);
    } else if (t.matches('[data-rvw-normalize]')) {
      setModuleParam(KINDS.vibe, 'normalize', String(t.checked));
    } else if (t.matches('[data-rvw-sort]')) {
      lib[tab].sort = t.value;
      loadLibrary(true);
    } else if (t.matches('[data-rvw-libmodel]')) {
      lib.vibe.model = t.value;
      lib.vibe.selected = '';
      loadLibrary(true);
    }
  }

  function onKey(event) {
    const t = event.target;
    if (t.matches('[data-rvw-rsnum], [data-rvw-crnum]') && event.key === 'Enter') { event.preventDefault(); t.blur(); }
    if (t.matches('[data-rvw-q]') && event.key === 'Escape' && t.value) {
      event.preventDefault();
      t.value = '';
      if (inClusters()) { clusters.q = ''; renderStore(); return; }
      lib[tab].q = '';
      loadLibrary(true);
    }
  }

  // ── 바깥에서 부르는 것 ───────────────────────────────────────────────────
  /** module_state 가 왔다(app.js onModuleState). 창이 닫혀 있어도 알약 배지는 맞춘다. */
  function render(moduleId) {
    if (moduleId !== KINDS.vibe && moduleId !== KINDS.cr) return;
    // 칸 서명은 창이 닫혔을 때도 · 다른 탭을 볼 때도 적는다 - 아니면 그쪽 첫 업로드를 '처음 본 칸' 으로 넘겨
    // 목록이 안 바뀌었다(Vibe 로 연 창에서 첫 Char Ref 업로드 · Codex 리뷰 11-30 #5)
    const before = lastFrameSig[moduleId];
    const sig = frameSig(getModuleState(moduleId));
    lastFrameSig[moduleId] = sig;
    paintPill();
    if (!panel || !panel.isOpen()) return;
    renderHead();
    const other = moduleId === KINDS.vibe ? 'vibe' : 'cr';
    if (moduleId !== KINDS[tab] && before !== undefined && before !== sig
        && (other === 'vibe' || addedHashes(before, sig).length)) {
      // 안 보는 탭에 새 그림이 들어왔다 - 그 탭에 돌아올 때 처음부터 받게 표시한다(끝까지 읽은 목록이 '다 받았다' 로
      // 멈춰 새 그림이 안 보였다 · Codex 리뷰 #2)
      lib[other].loaded = false;
    }
    if (moduleId === KINDS[tab]) {
      // 보관함에서 새로 인코딩되면 목록에도 생긴다 - 열려 있는 쪽은 조용히 다시 받는다.
      renderActive();
      const applied = appliedSig();
      if (applied !== lastAppliedSig[tab] && !inClusters()) { lastAppliedSig[tab] = applied; renderStore(); }
      // CR = 목록에 없는 그림이 칸에 새로 들어왔을 때만(업로드 · 붙여넣기 - 사용자 2026-11-25 '창을 다시 열어야 보였다')
      if (before !== undefined && before !== sig && !inClusters()
          && (tab === 'vibe' || addedHashes(before, sig).some(hash => !lib[tab].items.some(item => item.file_hash === hash)))) {
        loadLibrary(true);
      }
    }
  }
  const lastFrameSig = {};
  const lastAppliedSig = {};
  function seedFrameSigs() {
    // 창을 열 때 두 모듈의 지금 칸을 적어 둔다 - 연 뒤 처음 들어온 업로드도 '새 그림' 으로 본다
    [KINDS.vibe, KINDS.cr].forEach(id => { lastFrameSig[id] = frameSig(getModuleState(id)); });
  }
  function addedHashes(before, sig) {
    const old = new Set(String(before || '').split('|').map(part => part.split(':')[0]));
    return String(sig || '').split('|').map(part => part.split(':')[0]).filter(hash => hash && !old.has(hash));
  }
  function frameSig(state) {
    return (state?.frames || []).map(f => `${f.file_hash}:${(f.encoding_keys || []).length}`).join('|');
  }

  /** 모델 · 모드가 바뀌었다 - 알약과 탭의 '지원 안 함' 표시를 다시. */
  function refresh() {
    if (vibeHidden() && tab === 'vibe') tab = 'cr';
    // Char Ref 칸은 모드별(NAI · ANIMA 따로)이다 - 바뀐 모드의 칸을 다시 묻는다(알약 배지도 그 수)
    requestModuleState(KINDS.cr);
    paintPill();
    if (!panel || !panel.isOpen()) return;
    if (isToolUnsupported(KINDS.vibe) && isToolUnsupported(KINDS.cr)) {
      // V4.5 -> V5 프리셋: 창도 즉시 닫는다(사용자 지시 2026-10-23 - 패널도 아예 안 보이게).
      closePreview();
      panel.close();
      return;
    }
    lib.vibe.model = '';
    lib.vibe.loaded = false;
    lib.vibe.selected = '';
    renderAll();
    loadLibrary(true);
  }

  return {
    setVisible, isVisible, show, hide, isOpen, render, refresh,
    placePill, paintPill,
    pillElement: () => (pill && pill.classList.contains('open') ? pill : null),
  };
}
