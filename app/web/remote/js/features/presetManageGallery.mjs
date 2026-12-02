/* Manage Preset 2단 - 오른쪽 썸네일 그리드 + 왼쪽 선택 프리셋 내용 · 썸네일 일괄 생성 · HTML 리포트(사용자 지시 2026-12-01).
 *
 * - 옛 '저장된 프롬프트 미리보기'(검색 칸 + 목록 상자)를 오른쪽 2단 썸네일 그리드로 옮겼다. 카드를 누르면 왼쪽에 그 프리셋의
 *   저장된 글(Prefix · Postfix · Main · Negative · Auto-Hide)과 복사 단추, [선택 프리셋 적용]. Prefix · Postfix 는 PE 창과
 *   같은 하이라이터로 칠한다(12-02 사용자 지시).
 * - 검색(12-02 사용자 지시) = 이름 · Prefix · Postfix 본문. 쉼표로 나눈 낱말이 **모두** 들어 있어야 걸린다(Quick Preset 과 같은
 *   규칙). [전체 N] [미생성 M] 은 검색에 걸린 것만 센다 - 일괄 생성 · 리포트도 같은 묶음에 건다.
 * - 일괄 생성(NAI 전용 - 사용자 결정)은 **Manage Preset 창에 붙은 작은 창**(12-02 사용자 지시 - 왼쪽 칸에 있으니 너무 불편)에 있다.
 *   그리드 위 [일괄 생성] 이 연다. draggablePanel 의 자식 창이라 부모를 끌면 따라오고 📌 로 떼어 낼 수 있다.
 *   메인 프롬프트 + 캐릭터 프롬프트로 프리셋마다 한 장. [미생성만] / [전체] 는 **그리드가 지금 보여 주는 프리셋**(검색 · 필터)에
 *   건다. 한 장씩 차례로 보낸다 - 결과(…_batch_thumb_updated)나 오류(preset_bench_generation_error)를 받으면 다음 장.
 *   큐 패널에서 지운 장은 QUEUE_GONE_MS 뒤 '취소' 로 접고 넘어간다.
 * - 결과는 프리셋 썸네일과 따로 보관한다(사용자 결정) - 카드는 일괄 결과가 있으면 그것, 없으면 프리셋 썸네일. 둘 다 없을 때만
 *   '미생성'(필터 · [미생성만] 도 같은 잣대 - 12-02 사용자 지적). [이 결과를 프리셋 썸네일로] 를 눌렀을 때만 옮긴다.
 * - 12-02 사용자 지시: 카드는 예전의 80%(폭 166px) · 카드 우클릭 = [즉시 적용] [썸네일 생성] [썸네일 제거] [삭제] ·
 *   일괄 생성 중에는 그리드 위에 대기열 줄(진행 막대 · 순서 칩 · [중지]). [썸네일 생성] 은 NAI 면 그 프리셋 한 장을 일괄 방식으로
 *   (도는 중이면 대기열 끝에 붙는다), 다른 모드면 예전 '임시 썸네일 생성'. [썸네일 제거] 는 카드가 보여 주는 그림을 휴지통으로.
 * - 진행 상태 · 일괄 창은 이 모듈(Manage 창 바깥)에 있다 - 창을 닫았다 열어도 이어서 보인다. 서버 push 재렌더는 카드 하나만 고친다.
 * - 12-02 사용자 지시 둘째 묶음: 왼쪽 칸 폭 = 위 단추 줄(Save Current ~ 썸네일 편집) · 검색칸 아래 모델 분류(NAI 만) = Quick Preset
 *   과 같은 구조(6c7a6070 - 사용자가 참고하라고 함): 갈래 탭 [ALL | NAI5 | NAI4.5 | ETC] + 갈래 아래 작은 모델 콤보(전체 모드 ·
 *   V5-Full-High · V5-Full-Medium · V5-Curated / V4.5-Full · V4.5-Curated / ETC 는 목록에 있는 모델만) · 일괄 창 이름 = '썸네일 생성 설정' · 메인 프롬프트가 비었으면 그리지 않고 그 창을
 *   연다(비우면 프리셋 prefix/postfix 만으로 그려져 임의의 그림처럼 보였다) · 우클릭 메뉴는 툴팁(--z-title-tooltip) 밑 층.
 * - CSS 는 이 모듈이 싣는다(style.css 는 바이트로만 고치는 파일이라 건드리지 않는다). ⚠️ CSS 템플릿 안에 백틱 금지.
 */

const STYLE_ID = 'pm-gallery-style';
const CSS = `
.pe-popup-body.pm-split { overflow: hidden; padding: 0; container-type: inline-size; }
/* 오른쪽 칸 = 카드 두 장 폭 그대로(12-02 사용자 지시 '2칸으로 하고 너비를 줄입시다') - 남는 폭은 왼쪽이 갖는다. */
/* 왼쪽 칸 = 위 단추 줄의 폭(12-02 사용자 지시 '썸네일 편집 버튼의 위치까지') - 줄을 접지 않아 그 폭이 칸의 최소 폭이 된다.
   창이 그보다 넓으면 남는 폭은 왼쪽이 갖는다. 긴 낱말(경로 · 이름)이 칸을 넓히지 않게 글줄은 아무 데서나 접는다. */
.pm-layout { display: grid; grid-template-columns: minmax(min-content, 1fr) auto; flex: 1 1 auto; min-height: 0; }
.pm-left .pm-actions { flex-wrap: nowrap; }
.pm-left .pm-actions > button { flex: none; white-space: nowrap; }
.pm-left .pe-preset-hint, .pm-left .pm-src, .pm-left .mod-section-label, .pm-left .mod-info-chip { overflow-wrap: anywhere; }
.pm-left, .pm-right { min-height: 0; overflow-y: auto; padding: 12px 14px; display: flex; flex-direction: column; gap: 8px; }
.pm-left { border-right: 1px solid var(--border-dim); }
.pm-right { scrollbar-gutter: stable; }
@container (max-width: 640px) {
  .pm-layout { grid-template-columns: minmax(0, 1fr); overflow-y: auto; }
  .pm-left, .pm-right { overflow: visible; }
  .pm-left { border-right: 0; border-bottom: 1px solid var(--border-dim); }
}
.pm-sep { border-top: 1px solid var(--border-dim); margin: 2px 0; }
.pm-head { display: flex; align-items: center; justify-content: space-between; gap: 8px; min-width: 0; }
.pm-head > .mod-section-label { margin: 0; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.pm-src { font-size: 11px; color: var(--text-dim); }
.pm-src:empty, .pm-left [data-pm-status]:empty { display: none; }
/* 고른 프리셋이 지금 프리셋과 다르면 이름을 연노랑 · [선택 프리셋 적용] 을 연보라로(12-02 사용자 지시) - 눌러야 바뀐다는 표시. */
.pm-head > .mod-section-label.is-other { color: #f5d27a; }
.pm-left [data-pm-apply]:not(:disabled) { background: rgba(127,119,221,0.28); border-color: #7f77dd; color: #e4e1fb; }
.pm-left [data-pm-apply]:not(:disabled):hover { background: rgba(127,119,221,0.42); }
.pm-filters { display: flex; gap: 5px; flex-wrap: wrap; align-items: center; }
.pm-filters .pm-grow { flex: 1 1 auto; }
.pm-filters .is-on { border-color: var(--accent); color: var(--text-primary); background: rgba(88,76,170,0.35); }
/* 카드 폭 = 예전(900 창의 2단 ≈ 207px)의 80%(12-02 사용자 지시) · 늘 2칸 - auto-fill 은 세 번째 칸이 안 되는
   남는 폭을 오른쪽 빈 줄로 남겼다(사용자 지적 12-02). */
.pm-grid { display: grid; grid-template-columns: repeat(2, 166px); gap: 8px; align-content: start; }
.pm-queue { border: 1px solid var(--border-dim); border-radius: 7px; padding: 7px 9px; display: flex; flex-direction: column; gap: 6px; background: #12111a; }
/* ⚠️ [hidden] 은 display:flex 에 진다 - 짝 규칙(숨긴 대기열 줄이 빈 테두리로 남았다). */
.pm-queue[hidden] { display: none; }
.pm-queue-head { display: flex; align-items: center; gap: 8px; font-size: 11px; min-width: 0; }
.pm-queue-head b { font-weight: 600; white-space: nowrap; }
.pm-queue-head span { flex: 1 1 auto; min-width: 0; color: var(--text-muted); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.pm-queue-bar { height: 4px; border-radius: 2px; background: #2c2a3a; overflow: hidden; }
.pm-queue-bar > i { display: block; height: 100%; background: var(--accent); transition: width 0.2s; }
.pm-queue-chips { display: flex; gap: 4px; overflow-x: auto; scrollbar-width: thin; padding-bottom: 2px; }
.pm-chip { flex: none; font-size: 10px; padding: 1px 6px; border-radius: 4px; border: 1px solid #3a3750; color: #9a97ad;
  background: transparent; cursor: pointer; white-space: nowrap; }
.pm-chip.done { color: #9fe1cb; border-color: #0f6e56; }
.pm-chip.running { color: #fac775; border-color: #854f0b; background: #412402; }
.pm-chip.error { color: #f7c1c1; border-color: #a32d2d; }
.pm-chip.cancelled { text-decoration: line-through; opacity: 0.6; }
/* 메뉴는 툴팁(.naia-title-tooltip = --z-title-tooltip) **밑** - 위에 두면 항목 설명이 메뉴에 가렸다(사용자 제보 12-02).
   떠 있는 창(--z-drag-panel + 순번)보다는 위. */
.pm-ctx.result-context-menu { z-index: calc(var(--z-title-tooltip, 10320) - 1); min-width: 170px; }
/* 모델 분류 - Quick Preset 의 갈래 탭 · 모델 콤보(style.css .custom-select-filter-btn · -subfilter-select)와 같은 모양.
   그 규칙을 빌리지 않고 여기 둔다 - 이 모듈만 먼저 실려도 모양이 같게. */
.pm-groupbar { display: flex; flex-wrap: wrap; gap: 4px; align-items: center; }
.pm-groupbar[hidden] { display: none; }
.pm-gbtn { flex: 1; padding: 4px 6px; border: 1px solid rgba(255,255,255,0.10); border-radius: 6px; background: transparent;
  color: var(--text-dim); font-family: var(--font-mono); font-size: 11px; font-weight: 700; cursor: pointer; white-space: nowrap; }
.pm-gbtn:hover { border-color: rgba(255,255,255,0.24); color: var(--text); }
.pm-gbtn.is-active { background: rgba(120,140,255,0.20); border-color: rgba(120,140,255,0.55); color: #dfe4ff; }
.pm-subrow { flex-basis: 100%; display: flex; align-items: center; min-width: 0; }
.pm-subrow[hidden] { display: none; }
.pm-sub { height: 20px; min-height: 0; padding: 0 4px; border: 1px solid rgba(255,255,255,0.12); border-radius: 5px;
  background: rgba(255,255,255,0.04); color: var(--text); font-family: var(--font-mono); font-size: 11px; line-height: 18px;
  color-scheme: dark; cursor: pointer; max-width: 100%; }
.pm-sub:hover { border-color: rgba(255,255,255,0.24); }
.pm-sub option { background: #1c1d24; color: #dddddd; }
.pm-card { position: relative; border: 1px solid var(--border-dim); border-radius: 7px; overflow: hidden; background: #0f0e16;
  cursor: pointer; text-align: left; padding: 0; color: inherit; font: inherit; }
.pm-card:hover { border-color: var(--text-dim); }
.pm-card.is-sel { border-color: var(--accent); box-shadow: 0 0 0 1px var(--accent); }
.pm-th { display: block; width: 100%; aspect-ratio: 960 / 1088; object-fit: cover; object-position: top; background: #000; }
.pm-none { display: flex; align-items: center; justify-content: center; color: var(--text-dim); font-size: 11px; background: #12111a; }
.pm-name { display: flex; align-items: center; gap: 5px; padding: 4px 6px; font-size: 11px; min-width: 0; }
.pm-name > span:first-child { flex: 1 1 auto; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.pm-badge { flex: none; font-size: 10px; padding: 0 5px; border-radius: 4px; background: #2c2a3a; color: #b7b4c9; }
.pm-badge.cur { background: #3c3489; color: #cecbf6; }
.pm-badge.run { background: #633806; color: #fac775; }
.pm-badge.err { background: #791f1f; color: #f7c1c1; }
.pm-badge.miss { background: transparent; border: 1px solid #3a3750; color: #9a97ad; }
.pm-empty { color: var(--text-dim); padding: 18px 4px; text-align: center; font-size: 12px; }
.pm-left .pe-hl-box > .pe-textarea[readonly] { border-style: solid; }
.pm-batch-win { display: flex; flex-direction: column; gap: 8px; padding: 10px 12px; overflow-y: auto; min-height: 0; flex: 1 1 auto; }
.pm-batch-win textarea { width: 100%; resize: vertical; min-height: 46px; }
.pm-batch-win .mod-inline-row { flex-wrap: wrap; }
.pm-target { font-size: 11px; color: var(--text-muted); line-height: 1.5; word-break: break-all; }
.pm-progress { font-size: 11px; color: var(--text-muted); min-height: 15px; }
.pm-progress.is-err { color: #f0997b; }
`;

const QUEUE_GONE_MS = 8000;
const SIZES = ['960 x 1088', '1024 x 1024', '896 x 1152', '832 x 1216', '768 x 1344', '1088 x 960', '1152 x 896', '1216 x 832'];
const INPUT_KEY = 'naia.presetManage.batch.v1';
// Manage 창의 처음 폭(app.js PE_AUX_WIDTHS.presetManage 와 같게) - 이 폭일 때만 창을 내용에 맞춰 줄인다(아래 fitWindow).
const DEFAULT_WINDOW_WIDTH = 900;
// 모델 분류(12-02 사용자 지시) - Quick Preset(promptEngineeringPanel.mjs 6c7a6070)과 같은 갈래 · 이름 · 키.
// 갈래 = 요약의 model_group. 콤보 키 = NAI5 · NAI4.5 는 배지의 변형(full · medium · curated), ETC 는 배지 라벨(없으면 '모델 없음').
const GROUP_TABS = [['all', 'ALL'], ['v5', 'NAI5'], ['v4.5', 'NAI4.5'], ['etc', 'ETC']];
const SUB_FIXED = {
  v5: [['full', 'V5-Full-High'], ['medium', 'V5-Full-Medium'], ['curated', 'V5-Curated']],
  'v4.5': [['full', 'V4.5-Full'], ['curated', 'V4.5-Curated']],
};
const ETC_MODEL_NAMES = {'NAI4.0F': 'V4.0-Full', 'NAI4.0C': 'V4.0-Curated', 'NAI4.0': 'V4.0', 'NAI3.0': 'V3'};
const NO_MODEL_KEY = '__none__';
const FIELD_LABELS = {prefix: 'Prefix', postfix: 'Postfix', main: 'Main', negative: 'Negative', auto_hide: 'Auto-Hide'};
// 색을 칠하는 칸 - PE 창과 같다(Main · Negative · Auto-Hide 는 맨 글자).
const HIGHLIGHT_FIELDS = new Set(['prefix', 'postfix']);

export function createPresetManageGallery({
  document = globalThis.document,
  window = globalThis.window,
  escHtml,
  applyPromptPreset = () => {},
  showToast = () => {},
  // (textarea, overlay) => Promise<손잡이|null> - 메인 프롬프트 · PE 창과 **같은** 하이라이터(app.js attachPromptHighlight).
  attachHighlight = null,
  // () => Promise<createDraggablePanel> - ⚠️ app.js 와 **같은 URL** 로 불러야 창 목록(REGISTRY)이 하나다.
  loadDraggablePanel = null,
  // (name) => Promise<bool> - 확인을 묻고 그 프리셋을 지운다(app.js - preset_delete).
  deletePreset = null,
  // (kind, getBlob, {name, mode}) - 예전 '임시 썸네일 생성'(NAI 밖의 [썸네일 생성]).
  presetThumbnailAction = null,
} = {}) {
  const esc = escHtml || (value => String(value == null ? '' : value)
    .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;'));
  // 프리셋 이름을 키로 쓰는 객체 - 원형이 없어야 'constructor' 같은 이름이 상속 속성으로 읽히지 않는다(Codex 리뷰 12-02).
  const dict = (src = null) => Object.assign(Object.create(null), src || {});
  const st = {
    root: null, mode: '', names: [], current: '', thumbs: new Map(), hay: new Map(), results: dict(), resultsMode: '', batchable: null,
    selected: '', query: '', filter: 'all', detailSeq: 0, detailReady: false,
    // 모델 분류 - 갈래(GROUP_TABS) · 그 아래 콤보 키('all' = 전체 모드) · 프리셋 이름 -> {group, sub}.
    group: 'all', sub: 'all', model: new Map(),
    // 목록 GET 차례 · 그 GET 을 보낸 뒤 WS 로 바뀐 결과(이름 -> 항목 | null=지움) - 늦게 온 목록이 그것을 지우지 않게.
    loadSeq: 0, touched: new Map(),
  };
  // 마지막 큐 상태 - 생성 POST 응답이 오기 전에 큐에서 빠진 장을 응답 뒤에 다시 대조한다(Codex 재리뷰 12-02).
  let lastQueueState = null;
  // 일괄 실행 - 창을 닫아도 남는다.
  let run = null;   // {mode, order:[name], status:{name: waiting|running|done|error|cancelled}, msg:{}, cur, reqId, queueId, goneAt, stopping}
  let goneTimer = 0;
  // 일괄 창(Manage 창에 붙은 자식 창). 한 번 만들면 계속 쓴다.
  let batchWin = null;
  let batchWinPromise = null;
  let batchEl = null;
  let batchInputsMode = '';
  let parentObserver = null;
  let observedParent = null;
  let observedPopup = null;
  let closedWithParent = false;
  let highlightHandles = [];

  function ensureStyle() {
    if (document.getElementById(STYLE_ID)) return;
    const style = document.createElement('style');
    style.id = STYLE_ID;
    style.textContent = CSS;
    document.head.appendChild(style);
  }
  const isNai = () => st.mode === 'NAI';
  const mounted = () => Boolean(st.root && st.root.isConnected);
  const q = sel => st.root?.querySelector(sel);
  const bq = sel => batchEl?.querySelector(sel) || null;

  function readInputs() {
    try {
      const all = JSON.parse(window.localStorage.getItem(INPUT_KEY) || '{}');
      const mine = all && typeof all === 'object' ? all[st.mode] : null;
      return mine && typeof mine === 'object' ? mine : {};
    } catch (_) { return {}; }
  }
  function writeInputs(patch) {
    try {
      const all = JSON.parse(window.localStorage.getItem(INPUT_KEY) || '{}') || {};
      all[st.mode] = {...(all[st.mode] || {}), ...patch};
      window.localStorage.setItem(INPUT_KEY, JSON.stringify(all));
    } catch (_) { /* 저장소가 막혀도 칸은 그대로 쓴다 */ }
  }

  async function postJson(url, body) {
    const response = await window.fetch(url, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)});
    const data = await response.json().catch(() => ({}));
    if (!response.ok || data.ok === false) {
      const error = new Error(data.error || data.message || data.blocked_reason || `HTTP ${response.status}`);
      error.status = response.status;
      throw error;
    }
    return data;
  }

  async function loadResults() {
    const mode = st.mode;
    const seq = ++st.loadSeq;
    st.touched = new Map();
    try {
      const response = await window.fetch(`/api/prompt-engineering/preset-batch-thumbs?mode=${encodeURIComponent(mode)}`, {cache: 'no-store'});
      const data = await response.json();
      if (st.mode !== mode || seq !== st.loadSeq) return;
      // 실패 응답은 '준비됨' 이 아니다 - 빈 목록으로 받으면 결과만 있는 프리셋을 미생성으로 다시 그린다.
      if (!response.ok || !data || data.ok === false || typeof data.items !== 'object') return;
      const merged = dict(data.items);
      st.touched.forEach((entry, name) => { if (entry) merged[name] = entry; else delete merged[name]; });
      st.results = merged;
      st.batchable = Array.isArray(data?.presets) ? new Set(data.presets.map(String)) : null;
      st.resultsMode = mode;
      if (mounted()) { renderGrid(); renderDetailHead(); }
      renderBatch();
    } catch (_) { /* 결과 목록을 못 받아도 프리셋 썸네일로 그린다 */ }
  }

  // ---------------------------------------------------------------- 그리드
  // 일괄 생성 대상 - 파일이 있는 프리셋만(목록을 아직 못 받았으면 다 넣고 서버가 거른다).
  const canBatch = name => !st.batchable || st.batchable.has(name);
  // 이 모드의 결과 · 대상 목록을 받았나 - 받기 전의 '미생성' 은 결과만 있는 프리셋까지 센다(Codex 리뷰 12-02).
  const listReady = () => st.resultsMode === st.mode;
  // 그림이 있으면 '생성됨' - 일괄 결과든 원래 프리셋 썸네일이든(사용자 지적 12-02: 썸네일 있는 프리셋이 미생성으로 떴다).
  const hasImage = name => Boolean(st.results[name] || st.thumbs.get(name));
  const isMissing = name => !hasImage(name) && canBatch(name);
  const terms = () => st.query.split(',').map(t => t.trim().toLocaleLowerCase()).filter(Boolean);
  /** 검색어에만 걸린 프리셋(분류 전). */
  function searched() {
    const words = terms();
    if (!words.length) return st.names.slice();
    return st.names.filter(name => {
      const hay = st.hay.get(name) ?? name.toLocaleLowerCase();
      return words.every(word => hay.includes(word));
    });
  }
  /** 갈래 AND 콤보(Quick Preset 과 같다) - 분류는 NAI 모드에서만 건다(다른 모드는 모델 배지가 없다). 요약이 없으면 ETC · 모델 없음. */
  function inCat(name) {
    if (st.group === 'all' || !isNai()) return true;
    const model = st.model.get(name) || {group: 'etc', sub: NO_MODEL_KEY};
    return model.group === st.group && (st.sub === 'all' || model.sub === st.sub);
  }
  /** 지금 갈래의 콤보 칸 - NAI5 · NAI4.5 는 늘 같은 칸, ETC 는 목록에 있는 모델만. */
  function subItems(group) {
    const all = [['all', '전체 모드']];
    if (SUB_FIXED[group]) return [...all, ...SUB_FIXED[group]];
    const known = Object.keys(ETC_MODEL_NAMES);
    const rank = key => (key === NO_MODEL_KEY ? 1000 : (known.indexOf(key) < 0 ? 500 : known.indexOf(key)));
    const seen = new Set(st.names.map(name => st.model.get(name) || {group: 'etc', sub: NO_MODEL_KEY})
      .filter(model => model.group === 'etc').map(model => model.sub));
    return [...all, ...[...seen].sort((a, b) => rank(a) - rank(b) || a.localeCompare(b))
      .map(key => [key, key === NO_MODEL_KEY ? '모델 없음' : (ETC_MODEL_NAMES[key] || key)])];
  }
  /** 검색 · 분류에 걸린 프리셋(필터 전) - [전체 N] 의 N 이고 [미생성 M] 의 모수다. 일괄 생성 · 리포트도 이 묶음. */
  function matched() {
    // ETC 콤보는 목록에 있는 모델만 싣는다 - 고른 모델의 프리셋이 다 사라졌으면 '전체 모드' 로.
    if (st.group === 'etc' && st.sub !== 'all' && !subItems('etc').some(([key]) => key === st.sub)) st.sub = 'all';
    return searched().filter(name => inCat(name));
  }
  function shown() {
    const list = matched();
    return st.filter === 'missing' ? list.filter(isMissing) : list;
  }
  function cardStatus(name) {
    if (run && run.mode === st.mode && run.status[name]) return run.status[name];
    return '';
  }
  function cardHtml(name) {
    const result = st.results[name];
    const thumb = st.thumbs.get(name) || '';
    const status = cardStatus(name);
    let pic;
    if (status === 'running') pic = '<div class="pm-th pm-none">생성 중…</div>';
    else if (result) pic = `<img class="pm-th" src="${esc(result.url)}" alt="" loading="lazy">`;
    else if (thumb) pic = `<img class="pm-th" src="${esc(thumb)}" alt="" loading="lazy">`;
    else pic = '<div class="pm-th pm-none">그림 없음</div>';
    const badges = [];
    if (name === st.current) badges.push('<span class="pm-badge cur">현재</span>');
    if (status === 'running') badges.push('<span class="pm-badge run">생성 중</span>');
    else if (status === 'waiting') badges.push('<span class="pm-badge">대기</span>');
    else if (status === 'error') badges.push(`<span class="pm-badge err" title="${esc(run?.msg?.[name] || '')}">실패</span>`);
    else if (status === 'cancelled') badges.push('<span class="pm-badge">취소</span>');
    else if (isNai() && isMissing(name)) badges.push('<span class="pm-badge miss">미생성</span>');
    return `<button type="button" class="pm-card${name === st.selected ? ' is-sel' : ''}" data-pm-card="${esc(name)}" title="${esc(name)}">${pic}<div class="pm-name"><span>${esc(name)}</span>${badges.join('')}</div></button>`;
  }
  /** [전체 N] [미생성 M] - 검색에 걸린 것만 센다(12-02 사용자 지시). 카드를 다시 그리지 않는다. */
  function renderCounts(base = matched()) {
    const allBtn = q('[data-pm-filter="all"]');
    const missBtn = q('[data-pm-filter="missing"]');
    if (allBtn) { allBtn.textContent = `전체 ${base.length}`; allBtn.classList.toggle('is-on', st.filter === 'all'); }
    if (missBtn) {
      missBtn.textContent = `미생성 ${base.filter(isMissing).length}`;
      missBtn.classList.toggle('is-on', st.filter === 'missing');
      missBtn.hidden = !isNai();
    }
    paintCat();
    paintToggle();
  }
  function paintCat() {
    const bar = q('[data-pm-groupbar]');
    if (!bar) return;
    bar.hidden = !isNai();
    bar.querySelectorAll('[data-pm-group]').forEach(btn => {
      const on = btn.dataset.pmGroup === st.group;
      btn.classList.toggle('is-active', on);
      btn.setAttribute('aria-pressed', String(on));
    });
    // ALL 에는 콤보가 없다(Quick Preset 과 같다).
    const row = q('[data-pm-subrow]');
    const combo = q('[data-pm-sub]');
    const items = st.group === 'all' ? [] : subItems(st.group);
    row.hidden = items.length < 2;
    const html = items.map(([key, label]) => `<option value="${esc(key)}">${esc(label)}</option>`).join('');
    if (combo.dataset.html !== html) { combo.innerHTML = html; combo.dataset.html = html; }
    if (combo.value !== st.sub) combo.value = st.sub;
  }
  function renderGrid() {
    const grid = q('[data-pm-grid]');
    if (!grid) return;
    const base = matched();
    const list = st.filter === 'missing' ? base.filter(isMissing) : base;
    renderCounts(base);
    grid.innerHTML = list.length ? list.map(cardHtml).join('') : '<div class="pm-empty" style="grid-column: 1 / -1">검색 결과가 없습니다.</div>';
  }
  function renderCard(name) {
    const old = st.root ? [...st.root.querySelectorAll('[data-pm-card]')].find(el => el.dataset.pmCard === name) : null;
    if (!old) return;
    const holder = document.createElement('div');
    holder.innerHTML = cardHtml(name);
    old.replaceWith(holder.firstElementChild);
  }
  /** 검색 · 필터 · 결과가 바뀌었다 - 그리드와 일괄 창의 숫자를 같이 고친다. */
  function refreshLists() {
    if (mounted()) renderGrid();
    renderBatch();
    renderQueue();
  }

  // ---------------------------------------------------------------- 왼쪽: 고른 프리셋
  function renderDetailHead() {
    const head = q('[data-pm-detail-name]');
    if (!head) return;
    head.textContent = st.selected ? `선택: ${st.selected}` : '선택한 프리셋 없음';
    head.classList.toggle('is-other', Boolean(st.selected) && st.selected !== st.current);
    const apply = q('[data-pm-apply]');
    if (apply) apply.disabled = !st.detailReady || !st.selected || st.selected === st.current;
    const promote = q('[data-pm-promote]');
    const result = st.results[st.selected];
    if (promote) promote.hidden = !result;
    const src = q('[data-pm-src]');
    if (src) {
      const sent = result?.meta?.sent || {};
      src.textContent = result
        ? `일괄 결과 ${String(result.meta?.created_at || '').slice(5, 16).replace('T', ' ')}${sent.model ? ` · ${sent.model}` : ''}${sent.steps ? ` · ${sent.steps}스텝` : ''}`
        : '';
    }
  }
  function detachHighlights() {
    highlightHandles.forEach(handle => { try { handle.detach(); } catch (_) { /* 이미 없다 */ } });
    highlightHandles = [];
  }
  /** Prefix · Postfix 칸에 색칠 층을 붙인다 - 칸은 고른 프리셋마다 새것이라 이전 손잡이는 걷는다(전역 CSS.highlights 정리). */
  function attachFieldHighlight(textarea, overlay, seq) {
    if (typeof attachHighlight !== 'function') return;
    Promise.resolve(attachHighlight(textarea, overlay))
      .then(handle => {
        if (!handle) return;
        if (seq !== st.detailSeq || !textarea.isConnected) { handle.detach?.(); return; }
        highlightHandles.push(handle);
        textarea.addEventListener('scroll', () => handle.syncScroll());
        textarea.addEventListener('focus', () => handle.applyState());
        textarea.addEventListener('blur', () => handle.applyState());
        handle.applyState();
        handle.update();
      })
      .catch(() => { /* 색이 없을 뿐이다 */ });
  }
  async function loadDetail() {
    const seq = ++st.detailSeq;
    const name = st.selected;
    const mode = st.mode;
    const fields = q('[data-pm-fields]');
    const status = q('[data-pm-status]');
    st.detailReady = false;
    renderDetailHead();
    if (!fields) return;
    detachHighlights();
    fields.replaceChildren();
    if (status) status.textContent = name ? `${name} 불러오는 중…` : '';
    if (!name) return;
    try {
      const response = await window.fetch(`/api/prompt-engineering/preset-detail?${new URLSearchParams({mode, name})}`, {cache: 'no-store'});
      const detail = await response.json();
      if (seq !== st.detailSeq || !mounted()) return;
      if (!response.ok) throw new Error(detail.error || '프리셋을 불러오지 못했습니다.');
      if (detail.mode !== mode || detail.name !== name) throw new Error('프리셋 응답이 일치하지 않습니다. 다시 선택하세요.');
      for (const [key, label] of Object.entries(FIELD_LABELS)) {
        const value = detail.fields?.[key];
        const text = typeof value === 'string' ? value : '';
        const painted = HIGHLIGHT_FIELDS.has(key);
        const section = document.createElement('div');
        section.className = 'pe-preset-detail-field';
        const box = painted
          ? `<div class="pe-hl-box"><div class="pe-hl" aria-hidden="true"></div><textarea class="mod-textarea pe-textarea" aria-label="${label} 미리보기" readonly spellcheck="false"></textarea></div>`
          : `<textarea class="mod-textarea" aria-label="${label} 미리보기" readonly rows="3"></textarea>`;
        section.innerHTML = `<div class="pe-preset-detail-label"><span>${label} <small>${value == null ? '저장된 값 없음' : text ? '' : '비어 있음'}</small></span><button type="button" class="mod-btn-secondary mod-btn-compact" ${text ? '' : 'disabled'}>${label} 복사</button></div>${box}`;
        const textarea = section.querySelector('textarea');
        textarea.value = text;
        section.querySelector('button').addEventListener('click', () => copyText(text, textarea, `${name} · ${label}`));
        fields.appendChild(section);
        if (painted) attachFieldHighlight(textarea, section.querySelector('.pe-hl'), seq);
      }
      // 다 불러왔으면 줄을 비운다(12-02 사용자 지시 - '저장된 내용 …' 안내 줄을 없앤다). 복사 · 오류 알림만 이 줄을 쓴다.
      if (status) status.textContent = '';
      st.detailReady = true;
      renderDetailHead();
    } catch (error) {
      if (seq === st.detailSeq && mounted() && status) status.textContent = error.message;
    }
  }
  async function copyText(text, textarea, label) {
    const status = q('[data-pm-status]');
    try {
      let copied = false;
      if (window.navigator?.clipboard?.writeText) {
        try { await window.navigator.clipboard.writeText(text); copied = true; } catch (_) {}
      }
      if (!copied) {
        textarea.focus();
        textarea.select();
        if (!document.execCommand('copy')) throw new Error('clipboard unavailable');
      }
      if (status) status.textContent = `${label} 복사됨`;
    } catch (_) {
      textarea.focus();
      textarea.select();
      if (status) status.textContent = '복사할 내용을 선택했습니다. Ctrl+C 또는 복사 메뉴를 사용하세요.';
    }
  }
  function select(name) {
    if (!name || name === st.selected) return;
    const prev = st.selected;
    st.selected = name;
    renderCard(prev);
    renderCard(name);
    loadDetail();
  }

  // ---------------------------------------------------------------- 일괄 창(Manage 창에 붙은 자식 창)
  const running = () => Boolean(run && !run.finished);
  const batchOpen = () => Boolean(batchWin && batchWin.isOpen());
  function paintToggle() {
    const btn = q('[data-pm-batch-toggle]');
    if (!btn) return;
    btn.textContent = isNai() ? '썸네일 생성 설정' : 'HTML 리포트';
    btn.classList.toggle('is-on', batchOpen());
    btn.setAttribute('aria-pressed', String(batchOpen()));
    btn.title = isNai() ? '썸네일을 그릴 메인 · 캐릭터 프롬프트 · 해상도를 정하고 일괄 생성 · HTML 리포트를 하는 창을 엽니다(우클릭 [썸네일 생성] 도 이 값으로 그립니다)'
      : 'HTML 리포트 창을 엽니다(썸네일 생성은 NAI 모드에서만)';
  }
  function batchHtml() {
    return `
      <div class="pm-batch-win" data-pm-batch>
        <div class="pm-target" data-pm-target></div>
        <div data-pm-batch-body>
          <label class="mod-field"><span class="mod-field-label">메인 프롬프트</span>
            <textarea class="mod-textarea" rows="3" data-pm-main spellcheck="false" placeholder="1girl, solo, upper body, looking at viewer"></textarea></label>
          <label class="mod-field"><span class="mod-field-label">캐릭터 프롬프트 (NAI · 비우면 캐릭터 없이)</span>
            <textarea class="mod-textarea" rows="3" data-pm-char spellcheck="false" placeholder="girl, long hair, school uniform"></textarea></label>
          <select class="mod-select" data-pm-size aria-label="해상도">${SIZES.map(s => `<option value="${s}">${s}</option>`).join('')}</select>
          <div class="mod-inline-row" style="margin-top:8px">
            <button type="button" class="mod-btn-secondary" data-pm-run="missing">미생성만</button>
            <button type="button" class="mod-btn-secondary" data-pm-run="all">전체</button>
            <button type="button" class="mod-btn-secondary" data-pm-stop disabled>중지</button>
          </div>
          <div class="pm-progress" data-pm-progress></div>
        </div>
        <p class="pe-preset-hint" data-pm-batch-off hidden>일괄 생성은 NAI 모드에서만 됩니다. 리포트는 이 모드의 프리셋 썸네일로 만듭니다.</p>
        <div class="pm-sep"></div>
        <div class="mod-inline-row"><button type="button" class="mod-btn-secondary" data-pm-report>HTML 리포트 내려받기</button></div>
      </div>`;
  }
  /** 칸 값은 모드마다 따로 기억한다 - 모드가 바뀌면 그 모드의 값으로 다시 채운다. */
  function fillBatchInputs() {
    if (!batchEl || batchInputsMode === st.mode) return;
    batchInputsMode = st.mode;
    const saved = readInputs();
    bq('[data-pm-main]').value = saved.main || '';
    bq('[data-pm-char]').value = saved.character || '';
    bq('[data-pm-size]').value = SIZES.includes(saved.size) ? saved.size : SIZES[0];
  }
  /** 창 폭 = 왼쪽 단추 줄 + 오른쪽 카드 두 장(12-02 사용자 지시). 단추 줄 폭은 글꼴마다 달라 고정값으로 못 정한다 - 재서 맞춘다.
   *  처음 폭(DEFAULT_WINDOW_WIDTH)이거나 지난번에 맞춘 폭일 때만 - 사용자가 끌어 바꾼 폭은 그대로 둔다. */
  function fitWindow() {
    const win = managerWindowEl();
    const layout = st.root;
    const row = layout?.querySelector?.('.pm-actions');
    const left = layout?.querySelector?.('.pm-left');
    const right = layout?.querySelector?.('.pm-right');
    if (!win || !row || !left || !right || win.hidden || !row.offsetWidth) return;
    const now = Math.round(parseFloat(win.style.width) || win.offsetWidth);
    const fitted = Number(win.dataset.pmFitW || 0);
    if (now !== DEFAULT_WINDOW_WIDTH && now !== fitted) return;
    // 왼쪽 칸의 최소 폭(단추 줄은 접지 않으니 보통 그 줄) - 줄 요소 자체는 칸 폭으로 늘어나 있어 scrollWidth 로는 못 잰다.
    const held = left.style.width;
    left.style.width = 'min-content';
    const leftNeed = left.getBoundingClientRect().width;
    left.style.width = held;
    const chrome = win.offsetWidth - layout.clientWidth;
    const want = Math.min(DEFAULT_WINDOW_WIDTH, Math.ceil(chrome + leftNeed + right.offsetWidth + 1));
    if (want < 600 || want === now) return;   // 좁은 화면(한 단) · 이미 맞음
    win.style.width = `${want}px`;
    win.dataset.pmFitW = String(want);
  }
  function managerWindowEl() {
    return st.root?.closest?.('.dragpanel') || null;
  }
  // Manage Preset 패널 자체(.pe-popup) - 떠 있는 창이든 예전 팝업(떼어 낸 창)이든 닫으면 'open' 이 빠진다.
  function managerPopupEl() {
    return st.root?.closest?.('.pe-popup') || null;
  }
  function parentClosed() {
    return Boolean((observedParent && observedParent.hidden)
      || (observedPopup && !observedPopup.classList.contains('open')));
  }
  /** 부모(Manage 창)가 닫히면 같이 닫고, 다시 열리면 같이 연다. */
  function watchParent(parentEl) {
    const popupEl = managerPopupEl();
    if (parentEl === observedParent && popupEl === observedPopup) return;
    parentObserver?.disconnect();
    parentObserver = null;
    observedParent = parentEl;
    observedPopup = popupEl;
    if ((!parentEl && !popupEl) || typeof window.MutationObserver !== 'function') return;
    parentObserver = new window.MutationObserver(() => {
      if (!batchWin) return;
      if (parentClosed()) {
        if (batchWin.isOpen()) { closedWithParent = true; batchWin.close(); }
      } else if (closedWithParent) {
        closedWithParent = false;
        batchWin.open();
        renderBatch();
      }
    });
    if (parentEl) parentObserver.observe(parentEl, {attributes: true, attributeFilter: ['hidden']});
    if (popupEl) parentObserver.observe(popupEl, {attributes: true, attributeFilter: ['class']});
  }
  async function ensureBatchWin() {
    if (batchWin) return batchWin;
    if (typeof loadDraggablePanel !== 'function') return null;
    if (!batchWinPromise) {
      batchWinPromise = Promise.resolve(loadDraggablePanel()).then(createDraggablePanel => {
        const parentEl = managerWindowEl();
        const viewH = window.innerHeight || document.documentElement.clientHeight || 800;
        const panel = createDraggablePanel({
          document,
          window,
          parentPanel: parentEl ? {el: parentEl} : null,
          title: '썸네일 생성 설정',
          variant: 'em-overlay em-window pe-aux-window pm-batch-window',
          storageKey: 'prompt-engineering-preset-batch',
          width: 320,
          height: Math.max(240, Math.min(600, viewH - 70)),
          minWidth: 260,
          maxWidth: 560,
          minHeight: 200,
          resizable: true,
          escHtml: esc,
          onClose: () => { if (!parentClosed()) closedWithParent = false; paintToggle(); },
          onOpen: () => paintToggle(),
        });
        panel.body.innerHTML = batchHtml();
        batchEl = panel.body.querySelector('[data-pm-batch]');
        bq('[data-pm-main]').addEventListener('input', event => writeInputs({main: event.target.value}));
        bq('[data-pm-char]').addEventListener('input', event => writeInputs({character: event.target.value}));
        bq('[data-pm-size]').addEventListener('change', event => writeInputs({size: event.target.value}));
        batchEl.querySelectorAll('[data-pm-run]').forEach(btn => btn.addEventListener('click', () => startRun(btn.dataset.pmRun)));
        bq('[data-pm-stop]').addEventListener('click', stopRun);
        bq('[data-pm-report]').addEventListener('click', downloadReport);
        batchWin = panel;
        watchParent(parentEl);
        return panel;
      }).catch(error => {
        batchWinPromise = null;
        showToast(`썸네일 생성 설정 창을 열지 못했습니다: ${error?.message || error}`, 'error');
        return null;
      });
    }
    return batchWinPromise;
  }
  async function toggleBatch() {
    if (batchOpen()) { closedWithParent = false; batchWin.close(); paintToggle(); return; }
    const panel = await ensureBatchWin();
    if (!panel || !mounted()) return;   // 만드는 사이 그리드를 떠났다(Randomized) - 고아 창을 열지 않는다
    // Manage 창이 떠 있는 창이 된 뒤에 처음 여는 경우 등 - 부모를 지금 창에 맞춘다.
    const parentEl = managerWindowEl();
    if (parentEl) panel.setParentPanel({el: parentEl});
    watchParent(parentEl);
    fillBatchInputs();
    panel.open();
    if (panel.isCollapsed?.()) panel.expand();
    panel.bringIntoView?.();
    renderBatch();
    paintToggle();
  }
  /** Randomized 화면 등 그리드가 사라질 때 - 일괄 창도 닫는다(진행 중인 실행은 그대로 간다). */
  function closeBatch() {
    closedWithParent = false;
    if (batchOpen()) batchWin.close();
  }
  /** 그리드를 떠난다(Randomized 화면) - 일괄 창 · 메뉴를 닫고 색칠 손잡이(전역 CSS.highlights)와 늦은 상세 응답을 걷는다. */
  function unmount() {
    st.detailSeq += 1;
    detachHighlights();
    closeMenu();
    closeBatch();
    st.root = null;
  }

  function progressText() {
    if (!run) return '';
    const total = run.order.length;
    const count = s => run.order.filter(name => run.status[name] === s).length;
    const done = count('done');
    const failed = count('error');
    const cancelled = count('cancelled');
    const tail = `${failed ? ` · 실패 ${failed}` : ''}${cancelled ? ` · 취소 ${cancelled}` : ''}`;
    if (run.finished) return `끝 · ${done} / ${total}장${tail}${run.note ? ` · ${run.note}` : ''}`;
    if (run.stopping) return `중지 중 · ${run.cur || ''} 은 이미 그리는 중이라 끝까지 갑니다${tail}`;
    const next = run.order.find(name => run.status[name] === 'waiting');
    return `${done + failed + cancelled + 1} / ${total} · ${run.cur || ''} 생성 중${next ? ` · 다음 ${next}` : ''}${tail}`;
  }
  function renderBatch() {
    if (!batchEl) return;
    fillBatchInputs();
    const nai = isNai();
    bq('[data-pm-batch-body]').hidden = !nai;
    bq('[data-pm-batch-off]').hidden = nai;
    const list = shown();
    const targets = list.filter(canBatch);
    const missing = targets.filter(name => !hasImage(name)).length;
    const where = [`그리드 ${list.length}개`];
    if (terms().length) where.push(`검색 "${st.query.trim()}"`);
    if (st.filter === 'missing') where.push('미생성 필터');
    bq('[data-pm-target]').textContent = `대상 = ${where.join(' · ')}`;
    const busy = running() && run.mode === st.mode;
    const otherBusy = running() && run.mode !== st.mode;
    const missingBtn = bq('[data-pm-run="missing"]');
    const allBtn = bq('[data-pm-run="all"]');
    missingBtn.textContent = `미생성만 (${missing})`;
    allBtn.textContent = `전체 (${targets.length})`;
    missingBtn.disabled = busy || otherBusy || !listReady() || !missing;
    allBtn.disabled = busy || otherBusy || !listReady() || !targets.length;
    bq('[data-pm-stop]').disabled = !running() || run.stopping;
    bq('[data-pm-report]').textContent = `HTML 리포트 내려받기 (${reportNames().length})`;
    bq('[data-pm-report]').disabled = !listReady();
    const progress = bq('[data-pm-progress]');
    progress.textContent = otherBusy ? `${run.mode} 모드의 일괄 생성이 아직 도는 중입니다` : (run && run.mode === st.mode ? progressText() : '');
    progress.classList.toggle('is-err', Boolean(run && run.finished && run.order.some(name => run.status[name] === 'error')));
  }

  /** 일괄 창의 칸 값 - 창을 아직 안 열었으면 이 모드의 저장된 값(우클릭 [썸네일 생성] 은 창 없이도 된다). */
  function batchInputs() {
    if (batchEl && batchInputsMode === st.mode) {
      return {main: bq('[data-pm-main]').value, character: bq('[data-pm-char]').value, size: bq('[data-pm-size]').value};
    }
    const saved = readInputs();
    return {main: saved.main || '', character: saved.character || '', size: SIZES.includes(saved.size) ? saved.size : SIZES[0]};
  }
  /** 메인 프롬프트가 비었으면 그리지 않는다 - 프리셋 prefix/postfix 만으로 그려져 임의의 그림처럼 보였다(사용자 제보 12-02).
   *  설정 창을 열고 그 칸에 초점을 준다. 비었으면 true. */
  function promptMissing(inputs) {
    if (String(inputs.main || '').trim()) return false;
    showToast('썸네일 생성 설정 창에 메인 프롬프트를 먼저 넣으세요', 'info');
    void (async () => {
      if (!batchOpen()) await toggleBatch();
      bq('[data-pm-main]')?.focus();
    })();
    return true;
  }
  async function startRun(kind, names = null) {
    if (running() || !isNai() || !listReady()) return;
    if (promptMissing(batchInputs())) return;
    const list = names || shown().filter(canBatch);
    const order = kind === 'missing' ? list.filter(name => !hasImage(name)) : list;
    if (!order.length) return;
    run = {mode: st.mode, order, status: dict(), msg: dict(), cur: '', reqId: '', queueId: '', goneAt: 0, stopping: false, finished: false, note: '',
      dismissed: false, ...batchInputs()};
    order.forEach(name => { run.status[name] = 'waiting'; });
    refreshLists();
    await sendNext();
  }
  /** 우클릭 [썸네일 생성](NAI) - 도는 중이면 대기열 끝에 붙이고, 아니면 이 한 장으로 새로 돈다. */
  function queueOne(name) {
    if (running() && run.mode === st.mode && !run.stopping) {
      if (run.status[name] === 'waiting' || run.status[name] === 'running') return;
      // 끝낸 · 실패한 장을 다시 넣으면 옛 자리가 아니라 끝으로 - sendNext 는 앞에서부터 대기를 찾는다.
      run.order = run.order.filter(n => n !== name);
      run.order.push(name);
      run.status[name] = 'waiting';
      delete run.msg[name];
      paint(name);
      showToast(`'${name}' 을 대기열 끝에 넣었습니다`, 'success');
      return;
    }
    if (running()) { showToast('다른 일괄 생성이 끝난 뒤에 다시 하세요', 'error'); return; }
    if (!listReady()) { showToast('프리셋 목록을 불러오는 중입니다. 잠시 뒤 다시 하세요', 'info'); return; }
    void startRun('all', [name]);
  }

  async function sendNext() {
    if (!run || run.finished) return;
    const mine = run;
    if (mine.stopping) { finish(); return; }
    const name = mine.order.find(n => mine.status[n] === 'waiting');
    if (!name) { finish(); return; }
    // 요청 id 는 화면이 정하고 서버는 그대로 쓴다(preset_bench generation_commands) - 보내기 **전에** 적어야
    // 완료 WS 가 HTTP 응답보다 먼저 와도 이 장으로 알아본다(Codex 리뷰 12-02).
    const reqId = `pbt-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 7)}`;
    mine.status[name] = 'running';
    mine.cur = name;
    mine.reqId = reqId;
    mine.queueId = '';
    mine.goneAt = 0;
    paint(name);
    // 응답이 왔을 때 이 장이 아직 도는 장인가 - 먼저 온 WS 가 이미 접고 다음 장으로 갔으면 손대지 않는다.
    const stillMine = () => run === mine && mine.cur === name && mine.reqId === reqId;
    try {
      const data = await postJson('/api/prompt-engineering/preset-batch-thumbs/generate', {
        mode: mine.mode, name, main: mine.main, character: mine.character, size: mine.size, request_id: reqId,
      });
      if (!stillMine()) return;
      mine.queueId = String(data.queue_request_id || '');
      if (lastQueueState) handleQueueState(lastQueueState);
      if (mine.stopping) await removeFromQueue(mine);
    } catch (error) {
      if (!stillMine()) return;
      mine.status[name] = 'error';
      mine.msg[name] = error.message;
      paint(name);
      if (error.status === 409) {
        // 모드 · 자격 · 큐가 막혔다 - 다음 장도 같은 이유로 막힌다.
        mine.order.forEach(n => { if (mine.status[n] === 'waiting') mine.status[n] = 'cancelled'; });
        mine.note = error.message;
        showToast(`일괄 생성을 멈췄습니다: ${error.message}`, 'error');
        finish();
        return;
      }
      void sendNext();
    }
  }
  function settle(name, status, message = '') {
    const mine = run;
    if (!mine || mine.cur !== name || mine.status[name] !== 'running') return;
    mine.status[name] = status;
    if (message) mine.msg[name] = message;
    mine.cur = '';
    paint(name);
    void sendNext();
  }
  function finish() {
    if (!run) return;
    run.finished = true;
    run.cur = '';
    if (goneTimer) { window.clearTimeout(goneTimer); goneTimer = 0; }
    refreshLists();
  }
  function paint(name) {
    if (st.mode !== run?.mode) return;
    if (mounted()) renderCard(name);
    renderBatch();
    renderQueue();
  }
  async function removeFromQueue(mine) {
    if (!mine.queueId) return;
    const name = mine.cur;
    try {
      await postJson('/api/queue/action', {action: 'remove', request_id: mine.queueId});
      if (run === mine) settle(name, 'cancelled');
    } catch (_) {
      // 404 = 이미 그리는 중 - 그 장은 끝까지 간다(결과가 오면 채운다).
    }
  }
  async function stopRun() {
    if (!running() || run.stopping) return;
    const mine = run;
    mine.stopping = true;
    mine.order.forEach(name => { if (mine.status[name] === 'waiting') mine.status[name] = 'cancelled'; });
    refreshLists();
    if (mine.cur && mine.queueId) await removeFromQueue(mine);
    if (run === mine && !mine.finished && !mine.cur) finish();
  }

  // ---------------------------------------------------------------- 대기열 줄(그리드 위 - 12-02 사용자 지시)
  function renderQueue() {
    const box = q('[data-pm-queue]');
    if (!box) return;
    const show = Boolean(run && run.mode === st.mode && !run.dismissed);
    box.hidden = !show;
    if (!show) { box.innerHTML = ''; return; }
    const total = run.order.length;
    const count = s => run.order.filter(name => run.status[name] === s).length;
    const settled = count('done') + count('error') + count('cancelled');
    const failed = count('error');
    const cancelled = count('cancelled');
    const tail = `${failed ? ` · 실패 ${failed}` : ''}${cancelled ? ` · 취소 ${cancelled}` : ''}`;
    let head;
    let line;
    if (run.finished) { head = `끝 · ${count('done')} / ${total}`; line = `${tail.replace(/^ · /, '')}${run.note ? ` · ${run.note}` : ''}`; }
    else if (run.stopping) { head = `중지 중 · ${settled} / ${total}`; line = `${run.cur ? `${run.cur} 은 끝까지 갑니다` : ''}${tail}`; }
    else {
      const next = run.order.find(name => run.status[name] === 'waiting');
      head = `일괄 생성 ${Math.min(total, settled + (run.cur ? 1 : 0))} / ${total}`;
      line = `${run.cur ? `${run.cur} 생성 중` : ''}${next ? ` · 다음 ${next}` : ''}${tail}`;
    }
    const button = run.finished
      ? '<button type="button" class="mod-btn-secondary mod-btn-compact" data-pm-queue-close title="대기열 줄 닫기">×</button>'
      : `<button type="button" class="mod-btn-secondary mod-btn-compact" data-pm-queue-stop ${run.stopping ? 'disabled' : ''}>중지</button>`;
    const chips = run.order.map(name => `<button type="button" class="pm-chip ${esc(run.status[name] || '')}" data-pm-chip="${esc(name)}" title="${esc(run.msg[name] || name)}">${run.status[name] === 'done' ? '✓ ' : ''}${esc(name)}</button>`).join('');
    box.innerHTML = `<div class="pm-queue-head"><b>${esc(head)}</b><span>${esc(line)}</span>${button}</div>`
      + `<div class="pm-queue-bar"><i style="width:${total ? Math.round(settled / total * 100) : 0}%"></i></div>`
      + `<div class="pm-queue-chips">${chips}</div>`;
    // 지금 그리는 칩이 보이게 - 줄 안에서만 민다(scrollIntoView 는 바깥 칸까지 굴린다).
    const row = box.querySelector('.pm-queue-chips');
    const current = run.cur ? [...row.children].find(el => el.dataset.pmChip === run.cur) : null;
    if (current) row.scrollLeft = Math.max(0, current.offsetLeft - row.offsetLeft - row.clientWidth / 2 + current.offsetWidth / 2);
  }
  function onQueueClick(event) {
    if (event.target.closest('[data-pm-queue-stop]')) { void stopRun(); return; }
    if (event.target.closest('[data-pm-queue-close]')) { if (run) run.dismissed = true; renderQueue(); return; }
    const chip = event.target.closest('[data-pm-chip]');
    if (!chip) return;
    const name = chip.dataset.pmChip;
    select(name);
    const card = st.root ? [...st.root.querySelectorAll('[data-pm-card]')].find(el => el.dataset.pmCard === name) : null;
    card?.scrollIntoView({block: 'nearest'});
  }

  // ---------------------------------------------------------------- 카드 우클릭 메뉴(12-02 사용자 지시)
  let menuEl = null;
  function closeMenu() {
    if (!menuEl) return;
    menuEl.classList.remove('open');
    menuEl.innerHTML = '';
  }
  function ensureMenu() {
    if (menuEl && menuEl.isConnected) return menuEl;
    menuEl = document.createElement('div');
    menuEl.className = 'result-context-menu pm-ctx';
    menuEl.setAttribute('role', 'menu');
    document.body.appendChild(menuEl);
    menuEl.addEventListener('click', event => {
      const item = event.target.closest('[data-pm-act]');
      if (!item || item.disabled) return;
      const name = menuEl.dataset.name || '';
      const target = menuEl.dataset.target || '';
      closeMenu();
      void menuAction(item.dataset.pmAct, name, target);
    });
    // 바깥을 누르거나 Esc · 굴리기 · 창 크기 변경이면 닫는다.
    document.addEventListener('pointerdown', event => { if (menuEl?.classList.contains('open') && !menuEl.contains(event.target)) closeMenu(); }, true);
    document.addEventListener('keydown', event => { if (event.key === 'Escape' && menuEl?.classList.contains('open')) closeMenu(); }, true);
    document.addEventListener('scroll', event => { if (!menuEl?.contains(event.target)) closeMenu(); }, true);
    window.addEventListener('resize', closeMenu);
    window.addEventListener('blur', closeMenu);
    return menuEl;
  }
  function openMenu(name, x, y) {
    const menu = ensureMenu();
    const fileBacked = canBatch(name) && name !== 'default';
    const queued = run && run.mode === st.mode && ['waiting', 'running'].includes(run.status[name]);
    const genTitle = isNai()
      ? '이 프리셋 한 장을 [썸네일 생성 설정] 창의 메인 · 캐릭터 프롬프트 · 해상도로 그립니다(도는 중이면 대기열 끝에)'
      : '임시 썸네일을 생성해 이 프리셋의 썸네일로 씁니다';
    const item = (act, label, enabled, title = '', danger = false) =>
      `<button type="button" class="result-context-item${danger ? ' danger' : ''}" role="menuitem" data-pm-act="${act}" ${enabled ? '' : 'disabled'} title="${esc(title)}"><span>${label}</span></button>`;
    menu.dataset.name = name;
    menu.dataset.target = st.results[name] ? 'batch' : 'preset';
    menu.innerHTML = [
      item('apply', '즉시 적용', name !== st.current, name === st.current ? '지금 쓰는 프리셋입니다' : ''),
      item('generate', '썸네일 생성', fileBacked && !queued, queued ? '이미 대기열에 있습니다' : genTitle),
      item('remove', '썸네일 제거', hasImage(name) && name !== 'default',
        st.results[name] ? '일괄 생성 결과를 휴지통으로 옮깁니다(원래 프리셋 썸네일이 다시 보입니다)' : '프리셋 썸네일을 휴지통으로 옮깁니다'),
      '<div class="pm-sep"></div>',
      item('delete', '삭제', fileBacked && !queued, name === 'default' ? '기본 프리셋은 지울 수 없습니다' : '프리셋을 지웁니다(확인을 묻습니다)', true),
    ].join('');
    menu.classList.add('open');
    const rect = menu.getBoundingClientRect();
    const vw = window.innerWidth || document.documentElement.clientWidth;
    const vh = window.innerHeight || document.documentElement.clientHeight;
    menu.style.left = `${Math.max(4, Math.min(x, vw - rect.width - 4))}px`;
    menu.style.top = `${Math.max(4, Math.min(y, vh - rect.height - 4))}px`;
  }
  async function menuAction(act, name, removeTarget = '') {
    if (!name) return;
    if (act === 'apply') { if (name !== st.current) applyPromptPreset(name); return; }
    if (act === 'generate') {
      if (isNai()) { queueOne(name); return; }
      if (typeof presetThumbnailAction === 'function') await presetThumbnailAction('generate', null, {name, mode: st.mode});
      return;
    }
    if (act === 'remove') {
      try {
        // 카드가 지금 보여 주는 쪽만 - 'auto' 로 보내면 다른 탭이 먼저 일괄 결과를 치운 뒤 원래 썸네일까지 지운다.
        const target = removeTarget || (st.results[name] ? 'batch' : 'preset');
        const data = await postJson('/api/prompt-engineering/preset-batch-thumbs/remove', {mode: st.mode, name, target});
        if (data.removed === 'batch') showToast(`'${name}' 일괄 생성 결과를 휴지통으로 옮겼습니다`, 'success');
        else if (data.removed === 'preset') showToast(`'${name}' 프리셋 썸네일을 휴지통으로 옮겼습니다`, 'success');
        else { showToast('이미 지워졌습니다 - 목록을 다시 읽습니다', 'info'); void loadResults(); }
      } catch (error) {
        showToast(`썸네일을 지우지 못했습니다: ${error.message}`, 'error');
      }
      return;
    }
    if (act === 'delete') {
      if (typeof deletePreset !== 'function') return;
      // 확인 창이 떠 있는 동안 모드가 바뀌면 다른 모드의 같은 이름을 지운다 - 서버는 그때의 모드로 지운다(Codex 리뷰 12-02).
      // 일괄 결과 정리는 서버가 삭제에 성공했을 때 같이 한다(headless_prompt_engineering_service preset_delete).
      const mode = st.mode;
      await deletePreset(name, {mode, isStale: () => st.mode !== mode});
    }
  }

  // ---------------------------------------------------------------- 리포트 · 옮기기
  /** 리포트에 실릴 것 - 검색에 걸린 것 중 그림이 있는 것(미생성 필터는 무시 - 그림 없는 줄은 리포트에 안 들어간다). */
  function reportNames() {
    return matched().filter(hasImage);
  }
  async function downloadReport() {
    if (!listReady()) return;
    const button = bq('[data-pm-report]');
    if (button) button.disabled = true;
    try {
      const response = await window.fetch('/api/prompt-engineering/preset-batch-thumbs/report', {
        method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({mode: st.mode, names: reportNames()}),
      });
      if (!response.ok) {
        const data = await response.json().catch(() => ({}));
        throw new Error(data.error || `HTTP ${response.status}`);
      }
      const blob = await response.blob();
      const match = /filename\*=UTF-8''([^;]+)/.exec(response.headers.get('Content-Disposition') || '');
      const filename = match ? decodeURIComponent(match[1]) : 'NAIA_preset_report.html';
      const url = window.URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = url;
      link.download = filename;
      document.body.appendChild(link);
      link.click();
      link.remove();
      window.setTimeout(() => window.URL.revokeObjectURL(url), 4000);
      showToast(`리포트를 내려받았습니다 - ${filename}`, 'success');
    } catch (error) {
      showToast(`리포트를 만들지 못했습니다: ${error.message || error}`, 'error');
    } finally {
      if (button) button.disabled = !listReady();
    }
  }
  async function promote() {
    const name = st.selected;
    if (!name || !st.results[name]) return;
    try {
      await postJson('/api/prompt-engineering/preset-batch-thumbs/promote', {mode: st.mode, name});
      showToast(`'${name}' 프리셋 썸네일을 일괄 결과로 바꿨습니다`, 'success');
    } catch (error) {
      showToast(`프리셋 썸네일로 옮기지 못했습니다: ${error.message}`, 'error');
    }
  }

  // ---------------------------------------------------------------- 그리기 · 갱신
  function leftHtml() {
    return `
      <div class="pm-sep"></div>
      <div class="pm-head"><div class="mod-section-label" data-pm-detail-name></div>
        <div class="mod-inline-row" style="margin:0">
          <button type="button" class="mod-btn-secondary mod-btn-compact" data-pm-promote hidden title="일괄 생성 결과를 이 프리셋의 썸네일로 씁니다(지금 썸네일은 바뀝니다)">이 결과를 프리셋 썸네일로</button>
          <button type="button" class="mod-btn-secondary mod-btn-compact" data-pm-apply disabled>선택 프리셋 적용</button>
        </div></div>
      <div class="pm-src" data-pm-src></div>
      <div class="pe-preset-hint" role="status" aria-live="polite" data-pm-status></div>
      <div data-pm-fields></div>`;
  }
  function rightHtml() {
    return `
      <input class="mod-input" type="search" aria-label="프리셋 검색" placeholder="이름 · Prefix · Postfix 검색 (쉼표 = 그리고)"
        title="이름 · Prefix · Postfix 본문에서 찾습니다. 쉼표로 나눈 낱말이 모두 들어 있어야 걸립니다." data-pm-q>
      <div class="pm-groupbar" data-pm-groupbar role="group" aria-label="모델 갈래">${GROUP_TABS.map(([key, label]) =>
        `<button type="button" class="pm-gbtn" data-pm-group="${key}" aria-pressed="false">${label}</button>`).join('')}
        <div class="pm-subrow" data-pm-subrow hidden><select class="pm-sub" data-pm-sub data-native-select="1" aria-label="모델"
          title="이 갈래 안에서 모델로 더 좁힙니다"></select></div></div>
      <div class="pm-filters"><button type="button" class="mod-btn-secondary mod-btn-compact" data-pm-filter="all"></button>
        <button type="button" class="mod-btn-secondary mod-btn-compact" data-pm-filter="missing"></button>
        <span class="pm-grow"></span>
        <button type="button" class="mod-btn-secondary mod-btn-compact" data-pm-batch-toggle aria-pressed="false"></button></div>
      <div class="pm-queue" data-pm-queue hidden></div>
      <div class="pm-grid" data-pm-grid></div>`;
  }

  function syncState(m) {
    st.current = String(m.preset || '');
    const summaries = (m.preset_summaries || []).filter(s => s && s.name);
    st.thumbs = new Map(summaries.map(s => [String(s.name), String(s.thumbnail_url || '')]));
    // 검색 대상 = 이름 · Prefix · Postfix(12-02 사용자 지시). Auto-Hide 는 넣지 않는다 - 프리셋끼리 공유해 전부가 걸린다.
    st.hay = new Map(summaries.map(s => [String(s.name),
      [s.name, s.pre_prompt_preview, s.post_prompt_preview].map(v => String(v || '')).join('\n').toLocaleLowerCase()]));
    st.model = new Map(summaries.map(s => {
      const group = String(s.model_group || 'etc');
      return [String(s.name), {group, sub: group === 'etc' ? (String(s.model_label || '') || NO_MODEL_KEY) : String(s.model_variant || '')}];
    }));
  }

  /** 처음 그리기 - leftHost 는 위쪽(현재 프리셋 단추들) 아래에 붙일 자리, rightHost 는 오른쪽 칸. */
  function mount(leftHost, rightHost, m, names, previous = null) {
    ensureStyle();
    const modeChanged = st.mode !== String(m.api_mode || '');
    st.mode = String(m.api_mode || '');
    st.names = names.slice();
    syncState(m);
    if (modeChanged) { st.results = dict(); st.resultsMode = ''; st.batchable = null; st.query = ''; st.filter = 'all'; st.group = 'all'; st.sub = 'all'; }
    if (!st.names.includes(st.selected)) st.selected = st.names.includes(st.current) ? st.current : st.names[0] || '';
    // 검색어는 갤러리의 st.query 가 그대로 이어진다 - previous(옛 마운트 때의 값)로 되돌리면 치던 글이 사라진다(Codex 리뷰 12-02).
    void previous;
    detachHighlights();
    leftHost.innerHTML = leftHtml();
    rightHost.innerHTML = rightHtml();
    st.root = leftHost.closest('.pm-layout') || leftHost;
    const search = q('[data-pm-q]');
    search.value = st.query;
    search.addEventListener('input', () => { st.query = search.value; refreshLists(); });
    st.root.querySelectorAll('[data-pm-filter]').forEach(btn => btn.addEventListener('click', () => {
      st.filter = btn.dataset.pmFilter; refreshLists();
    }));
    q('[data-pm-batch-toggle]').addEventListener('click', () => { void toggleBatch(); });
    st.root.querySelectorAll('[data-pm-group]').forEach(btn => btn.addEventListener('click', () => {
      // 갈래를 바꾸면 콤보는 '전체 모드'(Quick Preset 과 같다).
      if (st.group === btn.dataset.pmGroup) return;
      st.group = btn.dataset.pmGroup;
      st.sub = 'all';
      refreshLists();
    }));
    q('[data-pm-sub]').addEventListener('change', event => { st.sub = event.target.value || 'all'; refreshLists(); });
    q('[data-pm-grid]').addEventListener('click', event => {
      const card = event.target.closest('[data-pm-card]');
      if (card) select(card.dataset.pmCard);
    });
    q('[data-pm-grid]').addEventListener('contextmenu', event => {
      const card = event.target.closest('[data-pm-card]');
      if (!card) return;
      event.preventDefault();
      select(card.dataset.pmCard);
      openMenu(card.dataset.pmCard, event.clientX, event.clientY);
    });
    q('[data-pm-queue]').addEventListener('click', onQueueClick);
    q('[data-pm-grid]').addEventListener('dblclick', event => {
      const card = event.target.closest('[data-pm-card]');
      if (card && st.detailReady && card.dataset.pmCard === st.selected && st.selected !== st.current) applyPromptPreset(st.selected);
    });
    q('[data-pm-apply]').addEventListener('click', () => {
      if (st.detailReady && st.selected && st.selected !== st.current) applyPromptPreset(st.selected);
    });
    q('[data-pm-promote]').addEventListener('click', promote);
    const parentEl = managerWindowEl();
    if (batchWin) { if (parentEl) batchWin.setParentPanel({el: parentEl}); watchParent(parentEl); }
    renderGrid();
    renderBatch();
    renderQueue();
    loadDetail();
    void loadResults();
    // 그린 뒤에 잰다 - 웹 글꼴이 늦게 오면 단추 줄 폭이 바뀌니 한 번 더.
    window.requestAnimationFrame?.(() => { if (mounted()) fitWindow(); });
    document.fonts?.ready?.then(() => { if (mounted()) fitWindow(); });
    return st;
  }

  /** 서버 push(목록 · 모드가 같을 때) - 현재 프리셋 · 프리셋 썸네일만 고친다. 입력 · 스크롤 · 선택은 그대로. */
  function update(m) {
    const prevCurrent = st.current;
    const prevThumbs = st.thumbs;
    const prevHay = st.hay;
    const prevModel = st.model;
    syncState(m);
    if (!mounted()) return;
    // 저장으로 Prefix · Postfix 가 바뀌어 검색 결과가 달라질 수 있다 - 검색 중이면 목록을 다시 거른다.
    const hayChanged = (terms().length && st.names.some(name => prevHay.get(name) !== st.hay.get(name)))
      || (st.group !== 'all' && st.names.some(name => {
        const a = prevModel.get(name);
        const b = st.model.get(name);
        return (a?.group || '') !== (b?.group || '') || (a?.sub || '') !== (b?.sub || '');
      }));
    const thumbChanged = [...st.thumbs].filter(([name, url]) => prevThumbs.get(name) !== url).map(([name]) => name);
    // 미생성 필터에서 그림이 생기거나 없어졌다 - 그 카드가 들어오거나 나가야 개수 · 대상과 그리드가 맞는다.
    if (hayChanged || (st.filter === 'missing' && thumbChanged.length)) { refreshLists(); renderDetailHead(); return; }
    const changed = new Set([prevCurrent, st.current, ...thumbChanged]);
    changed.forEach(name => name && renderCard(name));
    renderCounts();
    renderBatch();
    renderDetailHead();
  }

  // ---------------------------------------------------------------- WS (app.js 가 부른다)
  function handleBatchThumbUpdated(message) {
    const name = String(message?.name || '');
    const mine = run && run.cur === name && message?.request_id && message.request_id === run.reqId;
    if (message?.ok === false) {
      if (mine) settle(name, 'error', String(message.error || '저장 실패'));
      return;
    }
    if (message?.removed) {
      // [썸네일 제거] 로 일괄 결과가 휴지통으로 갔다 - 카드는 원래 프리셋 썸네일(없으면 미생성)로.
      if (name && message.mode === st.mode && st.results[name]) {
        const next = dict(st.results);
        delete next[name];
        st.results = next;
      }
      if (name && message.mode === st.mode) st.touched.set(name, null);
      if (st.filter === 'missing') { refreshLists(); if (name === st.selected) renderDetailHead(); return; }
      if (mounted()) { renderCard(name); renderCounts(); if (name === st.selected) renderDetailHead(); }
      renderBatch();
      return;
    }
    if (name && message?.mode && message.mode === st.mode) {
      const next = dict(st.results);
      next[name] = {url: String(message.url || ''), meta: message.meta || {}};
      st.results = next;
      st.touched.set(name, next[name]);
    }
    if (mine) settle(name, 'done');
    else if (mounted()) renderCard(name);
    // 미생성 필터 - 그림이 생긴 카드는 빠져야 개수와 맞는다(지울 때와 같다).
    if (st.filter === 'missing' && mounted()) renderGrid();
    renderBatch();
    if (mounted()) { renderCounts(); if (name === st.selected) renderDetailHead(); }
  }
  function handleBenchError(message) {
    if (!run || !run.cur || String(message?.requestId || '') !== run.reqId) return false;
    settle(run.cur, 'error', String(message?.message || '실패'));
    return true;
  }
  // 큐 패널에서 지운 장 - 큐(대기 · 도는 장)에서 사라졌는데 결과 · 오류가 안 오면 QUEUE_GONE_MS 뒤 '취소' 로 접고 다음 장.
  function handleQueueState(m) {
    lastQueueState = m;
    if (!run || !run.cur || !run.queueId) return;
    const live = new Set([...(Array.isArray(m?.items) ? m.items : []), ...(m?.active ? [m.active] : [])]
      .map(row => String(row?.generation_request_id || row?.id || '')).filter(Boolean));
    if (live.has(run.queueId)) { run.goneAt = 0; return; }
    if (run.goneAt) return;
    run.goneAt = Date.now();
    const mine = run;
    const name = run.cur;
    const queueId = run.queueId;
    if (goneTimer) window.clearTimeout(goneTimer);
    goneTimer = window.setTimeout(() => {
      goneTimer = 0;
      if (run === mine && mine.cur === name && mine.queueId === queueId && mine.goneAt) settle(name, 'cancelled', '큐에서 빠졌습니다');
    }, QUEUE_GONE_MS);
  }

  return {mount, update, closeBatch, unmount, handleBatchThumbUpdated, handleBenchError, handleQueueState, get query() { return st.query; }};
}
