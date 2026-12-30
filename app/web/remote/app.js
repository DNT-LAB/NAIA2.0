/* ============================================================
   NAIA Remote — client-side logic
   ============================================================ */

let ws, blobUrl = null, latestResultBlob = null, generating = false;
const escHtml = s => s ? s.replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/'/g,'&#39;').replace(/"/g,'&quot;') : '';
let genTimer = null, genStartTime = 0;
// 큐에 **기다리는** 요청 수(지금 도는 것 제외) - 마지막 queue_state 의 items 수.
// 사람이 생성 중에 Generate 를 더 누를 수 있게 되면서(사용자 지정 2026-09-23) "바쁘다" 는
// `generating` 만으로 말할 수 없다: 한 장이 끝나고 다음 장이 시작하기 전 수 ms 동안
// `generating` 은 false 인데 큐는 차 있다. 그 틈에 스스로 발사하는 루프(Interactive
// Auto Gen · 반응형 · Studio · 프리셋 Auto Gen)는 이 값도 본다 - `busyForLoops()`.
let queuePending = 0;
let lastHumanGenerateAt = 0;
const genDurations = [];  // last 5 generation durations (ms)
// Auto Boost ON 일 때 Random 버튼에 boost 재작성 경과시간을 실시간 표시.
let rndTimer = null, rndStartTime = 0;
const _RND_BTN_LABEL = '<span class="shortcut-hint">ALT + ENTER</span>Random';
let activePromptTab = 'prompt';
let presetGenerationPending = null;
let presetAutoGenToken = 0;
let presetAutoGenTimer = null;
let latestImageMeta = null;

// 좁은 화면(모바일) 판정. 앱의 기준폭은 767px 하나다 — CSS 의 `@media (max-width: 767px)`
// 와 `mobileHistoryMediaQuery` 와 반드시 같은 값이어야 한다. 이 값으로 갈리는 것들:
// Interactive 진입 · 캐릭터 프롬프트 모듈 진입 · 퀵 패널의 Manage · Enhance 버튼 글자.
const narrowViewportQuery = typeof window !== 'undefined' && window.matchMedia
  ? window.matchMedia('(max-width: 767px)') : null;
function isNarrowViewport() {
  return Boolean(narrowViewportQuery?.matches);
}

// --- GPU 절약: 창이 비포커스/숨김일 때 모든 CSS 애니메이션 정지 ---
// Electron 컴포지터는 창이 가려져도 무한 애니메이션 때문에 매 프레임을 계속 그려
// backdrop-filter 재계산으로 GPU를 점유한다. 앞에 없을 땐 html.anims-paused로 멈춘다.
(() => {
  const root = document.documentElement;
  const setPaused = (paused) => { if (root) root.classList.toggle('anims-paused', !!paused); };
  const update = () => setPaused(document.hidden || (typeof document.hasFocus === 'function' && !document.hasFocus()));
  window.addEventListener('blur', () => setPaused(true));
  window.addEventListener('focus', () => setPaused(false));
  document.addEventListener('visibilitychange', update);
  update();
})();

// --- GPU-PROBE (진단용·기본 OFF): `?gpuprobe=1` URL 또는 localStorage 'naia_gpuprobe'='1'로만 활성.
//     idle/생성 GPU 소스(rAF 루프·transition·streaming) 추적용. 다시 쓸 수 있어 제거 대신 숨김. ---
(() => {
  try {
    const on = (new URLSearchParams(location.search).get('gpuprobe') === '1')
      || (typeof localStorage !== 'undefined' && localStorage.getItem('naia_gpuprobe') === '1');
    if (!on) return;
  } catch (_) { return; }
  let rafN = 0, rafLast = 0;
  const callers = {};
  const _raf = window.requestAnimationFrame.bind(window);
  window.requestAnimationFrame = function (cb) {
    rafN++;
    if (rafN % 3 === 0) {
      try {
        const s = (new Error().stack || '').split('\n');
        const ln = s[2] || s[1] || '';
        const m = ln.match(/([\w.\-]+\.(?:m?js))(?::(\d+))?/);
        const k = m ? (m[1] + (m[2] ? ':' + m[2] : '')) : 'native';
        callers[k] = (callers[k] || 0) + 1;
      } catch (_) {}
    }
    return _raf(cb);
  };
  let imgN = 0, imgLast = 0;
  try {
    const rv = document.getElementById('resultViewer') || document.querySelector('.viewer') || document.body;
    new MutationObserver(() => { imgN++; }).observe(rv, { subtree: true, attributes: true, childList: true, attributeFilter: ['src', 'style', 'class'] });
  } catch (_) {}
  const box = document.createElement('div');
  box.id = '__gpuprobe';
  box.style.cssText = 'position:fixed;left:6px;bottom:6px;z-index:2147483647;background:rgba(0,0,0,0.9);color:#3f6;font:10px/1.4 monospace;padding:6px 8px;border:1px solid #3f6;border-radius:4px;max-width:440px;white-space:pre-wrap;pointer-events:none;';
  const upd = () => {
    try {
      if (document.body && !document.getElementById('__gpuprobe')) document.body.appendChild(box);
      const hz = rafN - rafLast; rafLast = rafN;
      const top = Object.entries(callers).sort((a, b) => b[1] - a[1]).slice(0, 3).map(e => e[0] + '×' + e[1]).join('  ');
      const anims = (document.getAnimations ? document.getAnimations() : []).filter(a => a.playState === 'running');
      const vids = [...document.querySelectorAll('video')];
      const imgHz = imgN - imgLast; imgLast = imgN;
      const animDetail = anims.map(a => {
        const t = a.effect && a.effect.target;
        const tag = t ? (t.id || (t.className || '').toString().split(' ')[0] || t.tagName || '').toString().trim().slice(0, 22) : '';
        return ((a.transitionProperty || a.animationName || (a.constructor && a.constructor.name) || '?')) + '@' + tag;
      }).slice(0, 5).join(' | ');
      box.textContent = 'GPU-PROBE v3\n'
        + 'rafHz=' + hz + '  imgHz=' + imgHz + '\n'
        + 'topRAF: ' + (top || '-') + '\n'
        + 'anims(' + anims.length + '): ' + (animDetail || '-') + '\n'
        + 'paused=' + document.documentElement.classList.contains('anims-paused')
        + '  videos=' + vids.length + '/' + vids.filter(v => !v.paused).length;
    } catch (e) { box.textContent = 'GPU-PROBE err: ' + (e && e.message); }
  };
  setInterval(upd, 1000);
  setTimeout(upd, 600);
})();

let _initDone = false;  // init_complete 수신 후 true → 초기 시딩 제외
let syncingOptions = false, syncingPrompt = false, promptSendTimer = null;
// 걸려 있는 디바운스가 **보낼 일**. `firePendingPromptSend` 가 기다리지 않고 같은 일을 시킬 때 쓴다.
let promptSendFire = null;
// 사용자가 로컬 편집을 했지만 아직 서버로 flush되지 않은 상태 — 서버 브로드캐스트 덮어쓰기 차단
let _localPromptDirty = false;
// **네거티브 입력창에 사용자가 직접 친 것**이 아직 프리셋에 안 들어간 상태.
//
// ⚠️ `_localPromptDirty` 로 대신하면 안 된다. 그건 두 입력창을 합쳐 보는 값이라,
// **메인 프롬프트만 고쳐도** 화면에 떠 있던 남의 네거티브(메타데이터에서 불러온 것
// 등)가 `origin:"edit"` 로 나가 현재 프리셋에 굳는다(Codex 리뷰 2026-08-21, 실측
// 확인). 그래서 네거티브 전용 표시를 따로 둔다.
//
// ⚠️ 이 표시는 **보낼 때만** 지운다. Random 응답 등이 `promptSendTimer` 를 취소하며
// `_localPromptDirty` 를 지우는 자리가 여럿인데, 거기서 같이 지우면 500ms 안에
// Generate/Random 을 누른 사용자의 네거티브 편집이 조용히 사라진다.
let _negativeUserDirty = false;
// 그 네거티브를 **치기 시작했을 때** 화면이 믿던 프리셋. 메인 프롬프트의 `_promptDirtyPreset` 과 같은 일을 한다 -
// 다른 탭이 프리셋을 바꾼 뒤에 닿은 네거티브 편집을 서버가 버릴 수 있게 함께 보낸다. 표식이 없던 때에는 그 글이
// **새 프리셋**에 써졌다(Codex 리뷰 2026-10-10 - Random 앞에 네거티브를 먼저 보내면서 그 길이 하나 더 늘었다).
let _negativeDirtyPreset = '';
// 들고 있는 프리셋 이름을 **믿을 수 없는 동안** 참이다 - 새 PE 상태가 올 때까지 표식을 비운다(서버는 표식이 없으면
// 판정하지 않는다).
// ⚠️ 프리셋을 바꾼 결과(PE 상태)는 **바꾼 창에만** 온다. 다른 창은 옛 이름을 쥔 채라, 서버가 "그 편집은 앞 프리셋의
//    것" 이라며 칸을 고쳐 준 뒤에도 옛 이름표를 계속 달았다 - 고쳐진 칸을 다시 고쳐도 **매번 버려졌다**
//    (Codex 리뷰 2026-10-10). 모드를 바꾼 직후도 같다(새 모드의 PE 상태가 오기 전).
let _presetStampStale = false;
let _presetStampRetry = null;
function refreshPresetStamp() {
  _presetStampStale = true;
  try { requestModuleState('prompt_engineering'); } catch (_) {}
  // 그 답은 **삼켜질 수 있다** - 떼었던 창을 다시 붙인 직후의 가드(0.9초)가 PE 상태를 버린다. 그 뒤에도 이름을
  // 못 믿는 채면 한 번 더 청한다. 가드의 타이머에 얹지 않는다 - 다른 모듈을 다시 붙이면 그 타이머가 갈린다
  // (Codex 리뷰 2026-10-10).
  if (_presetStampRetry) clearTimeout(_presetStampRetry);
  _presetStampRetry = setTimeout(() => {
    _presetStampRetry = null;
    if (_presetStampStale) { try { requestModuleState('prompt_engineering'); } catch (_) {} }
  }, 1500);
}
function markNegativeEdited() {
  // 처음 세울 때만 잡는다 - 계속 치는 동안 다시 잡으면 스왑 뒤의 이름으로 바뀌어 표식의 뜻이 사라진다.
  if (!_negativeUserDirty) {
    _negativeDirtyPreset = _currentPresetStamp();
    // 페이지를 연 뒤 PE 상태를 **한 번도** 받지 않았으면 프리셋 이름을 모른다(부팅 때 받는 모듈이 아니다 - 실측).
    // 표식이 비면 서버는 판정하지 않는다(예전 동작). 다음 편집부터는 알 수 있게 지금 청해 둔다.
    if (!moduleStateCache.get('prompt_engineering') && !lastPromptEngineeringState) {
      try { requestModuleState('prompt_engineering'); } catch (_) {}
    }
  }
  _negativeUserDirty = true;
}
/** 지금 화면이 믿고 있는 프리셋 이름. 사용자가 친 프롬프트에 함께 실어 보내면
 *  백엔드가 **스왑 뒤 늦게 도착한 글**을 버릴 수 있다(Prefix/Postfix 와 같은 방식).
 *  패널이 안 열려 있어도 모듈 상태 캐시에 남아 있으므로 여기서 읽는다. */
function _currentPresetStamp() {
  if (_presetStampStale) return '';
  const st = moduleStateCache.get('prompt_engineering') || lastPromptEngineeringState;
  return st && typeof st.preset === 'string' ? st.preset : '';
}

// 사용자가 **메인 프롬프트 칸의 내용을** 직접 바꿨는가. 이 표식이 붙은 `set_prompt`
// 만 선택된 프리셋에 반영된다. Random 이 서버에서 만든 프롬프트는 `prompt_sync` 로
// 내려올 뿐 이 경로로 돌아오지 않으므로, 랜덤 결과가 프리셋에 굳지 않는다.
let _promptUserDirty = false;
// 우클릭 '불러오기' 가 applyMetadataPrompt 로 칸만 채우고, 전송은 표식을 단 **한 번**으로 하려고 잠깐 세운다
// (loadFromImage). 표식 없는 전송이 먼저 나가면 그 사이 바뀐 프리셋 위에 얹힌다(Codex 리뷰 2차 M11).
let _metadataPromptSendHeld = false;
// 그 편집을 **시작할 때** 화면이 믿던 프리셋. 보낼 때 다시 읽으면 안 된다 - 500ms
// 디바운스 동안 다른 창이 프리셋을 바꾸면, A 를 보며 친 글이 B 의 이름표를 달고
// B 에 저장된다(Codex 리뷰 2026-08-27).
let _promptDirtyPreset = '';
// 마지막으로 서버에 보낸 메인 프롬프트. 서버가 "그 편집은 버렸다" 며 되돌려 줄 때,
// **보낸 뒤에 더 친 글까지 지우지 않도록** 대조하는 데 쓴다.
let _lastSentPromptValue = null;
let awaitingMyRandom = false;  // 내가 Random 클릭했는지 추적
let pendingRandomRequestId = '';
let artistTagRefreshHold = 0;     // 아티스트 태그 관리 창이 제 [랜덤+생성] 을 돌리는 중 - Random 도착 때 다시 읽지 않고 끝나서 한 번 읽는다
let randomArrivalWaiter = null;   // 내 Random 응답을 기다리는 쪽 {id, done}(requestRandomAndWait) - 한 번에 하나
let initialStateRefreshTimer = null;
let promptHighlightIndexTimer = null;
let initialHistoryRefreshTimer = null;
let initialRandomPromptIssued = false;
let initialRandomPromptTimer = null;
let sessionBootstrapReceived = false;
let randomRequestSerial = 0;
let sessionId = null;
const urlParams = new URLSearchParams(location.search);
const isDesktopShell = urlParams.get('desktop_shell') === '1';
// SEAM observer (관측 전용 포커스-드롭 탐지기) — 기본 OFF. ?seam=1 또는 localStorage.naia_seam='1' 로 활성.
// 꺼져 있으면 모듈을 동적 import 조차 하지 않는다(오버헤드/위험 0).
const SEAM_OBSERVE = urlParams.get('seam') === '1'
  || (() => { try { return localStorage.getItem('naia_seam') === '1'; } catch (_) { return false; } })();
let seamObserver = null;
if (SEAM_OBSERVE) {
  import('./js/features/seamObserver.mjs?v=20260610-seam2')
    .then(m => { seamObserver = m.seamObserver; seamObserver.init(); })
    .catch(() => {});
}
const isLocalWebHost = (() => {
  const host = String(location.hostname || '').toLowerCase();
  return (
    host === 'localhost'
    || host === '127.0.0.1'
    || host === '0.0.0.0'
    || host === '::1'
    || host === '[::1]'
    || host === '::ffff:127.0.0.1'
  );
})();
const canUseHostClipboardBridge = isDesktopShell || isLocalWebHost;
const detachedMode = urlParams.get('detached') || '';
const detachedModuleId = urlParams.get('module') || '';
const detachedMetadataPath = urlParams.get('metadata_path') || urlParams.get('path') || '';
const detachedMetadataSource = urlParams.get('source') || '';
const detachedSnapshotToken = urlParams.get('snapshot') || '';
const detachedStandalone = urlParams.get('standalone') === '1';
const isDetachedShell = detachedMode === 'module' || detachedMode === 'metadata';
const isDetachedModule = detachedMode === 'module';
const isDetachedMetadata = detachedMode === 'metadata';
const DETACHED_MODULE_SNAPSHOT_PREFIX = 'naia.detachedModuleSnapshot.';
const detachedDesktopMediaQuery = {
  matches: true,
  addEventListener() {},
  removeEventListener() {},
};
if (isDesktopShell) document.body.classList.add('desktop-shell');
if (isDetachedShell) document.body.classList.add('detached-shell', `detached-${detachedMode}`);
if (isDetachedModule && detachedModuleId) {
  document.body.classList.add(`detached-module-${detachedModuleId.replace(/[^a-z0-9_-]/gi, '_')}`);
}

let wsClient = null;
let quickFilter = null;
let rightTabs = null;
let pendingRightTabAvailability = null;
let resultInfoResizer = null;
let resultHistory = null;
let resultEnhance = null;
let resultImageActions = null;
let resultContextMenu = null;
let resultImageInput = null;
let queuePanel = null;
let imageActionPopup = null;
let imageTaggerPanel = null;      // Image Tagger 결과 창(지연 로드)
let imageTaggerNotice = '';       // 외부 전송 고지 - 백엔드가 SSOT
let metadataViewer = null;
let pendingResultEnhanceConfig = null;
let resultEnhanceAssetRequestId = 0;
let resultUnsavedActionRequestId = 0;
let resultUnsavedActionAsset = null;
let resultUnsavedActionTimer = null;
let resultUnsavedActionBusy = false;
let naiConfigured = false;  // api_status.nai_configured — NAI Director 버튼 게이팅
let grokReady = false;      // progrok proxy 'ready'(로그인 완료) — Grok 컨텍스트 메뉴 게이팅 (Electron 전용)
let promptHighlighter = null;
// 메인 프롬프트 말고 다른 칸에 붙인 강조들(리모컨의 PE 빠른 수정). 색인과 모드는
// 여기 하나가 쥐고 모두에게 나눠 준다 - 두 곳에서 받아 오면 한쪽이 색 없이 남는다.
let createPromptHighlighterFn = null;
let promptHighlightIndexData = null;
let extraPromptHighlightSeq = 0;
const extraPromptHighlighters = new Set();
let moduleBadges = null;
let moduleLauncherControl = null;
let webUiHiresfixAssistState = {enabled: true, target: 512};
let comfyuiWorkflowState = {
  has_custom: false,
  workflow_label: 'Basic Workflow',
  workflow_type: '',
};
// 관리형 ANIMA 엔진 동안 화면의 COMFYUI 플래그는 ANIMA 로 덮는다(사용자 지정 09-27: EPS · V-Pred 미지원).
// 서버가 들고 있는 값은 외부 ComfyUI 로 돌아갈 때 되돌리려고 기억만 한다.
let comfySamplingModeStored = '';
let animaFlagsLocked = false;
let lastAnimaView = false;
let comfyuiWorkflowFileInput = null;
let comfyuiFreeWorkflowFileInput = null;
let cloudflaredControls = null;
let remoteAccessPanel = null;
let generationProgress = null;
let setupController = null;
let naiAccountPanel = null;
let pendingAccountUsage = null;
window.__naiaSetupControllerReady = false;
let promptDrawerControl = null;
let eventPresetPanel = null;
let tokenDisplayControl = null;
let autoSavePanel = null;
let saveDirectoryPanel = null;
let sessionGenerationStats = null;

function openUrlInSystemBrowser(target) {
  const targetUrl = new URL(target, window.location.href);
  if (targetUrl.hostname === '0.0.0.0') targetUrl.hostname = '127.0.0.1';
  if (isDesktopShell) {
    window.location.href = `naia-open-browser://open?url=${encodeURIComponent(targetUrl.toString())}`;
    return true;
  }
  const popup = window.open(targetUrl.toString(), '_blank');
  if (!popup) return false;
  try { popup.opener = null; } catch (error) {}
  popup.focus?.();
  return true;
}

// 데스크톱 셸(Electron)에서는 `<a target="_blank">` 가 시스템 브라우저가 아니라 **앱 내부
// 팝업 창**으로 열린다(main.cjs 의 setWindowOpenHandler → openInternalPopup). 같은 출처를
// 가리키는 평범한 `<a href>` 는 아예 앱 화면을 그 문서로 갈아치운다.
// 가이드·외부 사이트처럼 진짜 브라우저에서 열려야 하는 링크는 `data-open-external` 를 달고
// 여기서 가로채 openUrlInSystemBrowser 로 넘긴다(일반 브라우저에서는 새 탭).
document.addEventListener('click', (event) => {
  const link = event.target?.closest?.('a[data-open-external]');
  if (!link) return;
  const href = link.getAttribute('href');
  if (!href) return;
  event.preventDefault();
  try {
    openUrlInSystemBrowser(href);
  } catch (error) {
    console.warn('external open failed', error);
  }
});

function initNaiaTitleTooltips() {
  if (document.body.dataset.naiaTitleTooltips === '1') return;
  document.body.dataset.naiaTitleTooltips = '1';

  const tooltip = document.createElement('div');
  tooltip.className = 'naia-title-tooltip';
  document.body.append(tooltip);
  let owner = null;

  const shouldKeepNativeTitle = element => {
    if (!(element instanceof Element)) return true;
    return element.matches('option, select, datalist, input[pattern], textarea[pattern]');
  };

  const adoptTitle = element => {
    if (!(element instanceof Element) || shouldKeepNativeTitle(element)) return;
    if (!element.hasAttribute('title')) return;
    const title = element.getAttribute('title');
    element.removeAttribute('title');
    if (!title) {
      // ⚠️ **빈 `title` 은 "이 툴팁을 지워라" 는 뜻이다.** 예전에는 여기서 그냥
      //    돌아서서, 앞서 옮겨 둔 `data-naia-title` 이 그대로 남았다 - 조건이 풀려
      //    멀쩡히 켜진 버튼에 **꺼졌을 때의 설명이 계속 떴다**(사용자 제보 2026-08-25:
      //    메타데이터 뷰어의 "Not connected yet"). 지우는 쪽도 같이 지운다.
      const adopted = element.dataset.naiaTitle;
      if (adopted !== undefined) {
        delete element.dataset.naiaTitle;
        // aria-label 은 그 title 에서 베껴 온 것일 때만 거둔다 - 원래 있던 것은 남긴다.
        if (element.getAttribute('aria-label') === adopted) element.removeAttribute('aria-label');
      }
      // 그 설명이 지금 떠 있으면 같이 닫는다 - 안 그러면 지운 설명이 마우스를 뗄 때까지 남는다
      // (E621 검색칸: 자동완성 목록이 뜨면 칸의 도움말을 뗀다 - 툴팁이 목록의 첫 줄들을 가렸다).
      if (owner === element) hideTooltip();
      return;
    }
    const adopted = element.dataset.naiaTitle;
    element.dataset.naiaTitle = title;
    // aria-label 이 없거나, **앞선 title 에서 베껴 온 것**이면 새 설명으로 맞춘다. 예전에는 없을 때만 채워서,
    // 설명이 바뀌는 단추(`Seed 고정: 꺼짐` -> `켜짐`)의 접근성 이름이 첫 값에 굳었다(감사 2026-12-13).
    // 원래 있던 aria-label(= 화면이 직접 단 이름)은 건드리지 않는다.
    const aria = element.getAttribute('aria-label');
    if (!aria || (adopted !== undefined && aria === adopted)) {
      if (aria !== title) element.setAttribute('aria-label', title);
    }
  };

  const scanTitles = root => {
    if (!(root instanceof Element)) return;
    adoptTitle(root);
    root.querySelectorAll?.('[title]').forEach(adoptTitle);
  };

  const positionTooltip = target => {
    if (!target || !tooltip.classList.contains('open')) return;
    const rect = target.getBoundingClientRect();
    const tipRect = tooltip.getBoundingClientRect();
    const gap = 8;
    const viewportWidth = document.documentElement.clientWidth || window.innerWidth;
    const viewportHeight = document.documentElement.clientHeight || window.innerHeight;
    let left;
    let top;
    if (tooltip.classList.contains('has-thumb')) {
      // **썸네일 툴팁은 옆으로 선다**(사용자 지시 2026-08-18). 아래로 깔면 172x205
      // 짜리 상자가 바로 밑의 칩 두세 줄을 덮어서, 방금 훑던 목록이 사라진다.
      //
      // 기준은 칩이 아니라 **칩이 든 패널**이다(`data-naia-tip-anchor`). 칩 옆에
      // 붙이면 같은 패널의 오른쪽 칩들을 덮어 문제가 그대로 남는다 - 패널을 통째로
      // 비켜서야 목록이 살아 있다. 표시가 없으면 예전처럼 칩 기준이다.
      const anchor = target.closest('[data-naia-tip-anchor]') || target;
      const aRect = anchor.getBoundingClientRect();
      left = aRect.right + gap;
      if (left + tipRect.width > viewportWidth - gap) left = aRect.left - tipRect.width - gap;
      left = Math.max(gap, Math.min(left, viewportWidth - tipRect.width - gap));
      top = rect.top + (rect.height - tipRect.height) / 2;   // 칩 높이의 가운데
      top = Math.max(gap, Math.min(top, viewportHeight - tipRect.height - gap));
    } else {
      left = rect.left + (rect.width - tipRect.width) / 2;
      left = Math.max(gap, Math.min(left, viewportWidth - tipRect.width - gap));
      top = rect.bottom + gap;
      if (top + tipRect.height > viewportHeight - gap) top = rect.top - tipRect.height - gap;
      top = Math.max(gap, Math.min(top, viewportHeight - tipRect.height - gap));
    }
    tooltip.style.left = `${Math.round(left)}px`;
    tooltip.style.top = `${Math.round(top)}px`;
  };

  // 가이드 툴팁(data-naia-guide)은 남색 스타일 + 700ms hover 지연으로 뜬다.
  // 기존 터스(terse)한 title 흡수 툴팁(data-naia-title)은 그대로 즉시 표시.
  const GUIDE_SHOW_DELAY = 700;
  let showTimer = null;
  // 지연 표시를 기다리는 대상. **`owner` 로는 이걸 못 잡는다** - `owner` 는 타이머가
  // 실제로 열릴 때에야 세워지므로, 그 전에 재렌더로 노드가 사라지면 아래
  // MutationObserver 의 `owner && !owner.isConnected` 검사가 null 을 보고 지나친다.
  // 그러면 끊어진 노드 기준으로 툴팁이 열려 화면 구석에 유령이 남는다
  // (Codex 리뷰 2026-08-18). 인터랙티브 칩은 편집마다 통째로 다시 그려진다.
  let pendingTarget = null;

  const cancelPending = () => {
    clearTimeout(showTimer);
    showTimer = null;
    pendingTarget = null;
  };

  // 썸네일 툴팁(data-naia-thumb): 그림 + 설명. Interactive 오른쪽 카드가 글자 칩으로
  // 바뀌면서 "이게 무슨 태그인지" 를 그림으로 볼 길이 없어져 그걸 여기서 갚는다.
  // 지연을 두는 이유: 칩이 수십 개라 마우스가 스쳐 지나가는 일이 잦고, 즉시 띄우면
  // 이미지가 연달아 깜빡인다. 글자만 있는 툴팁은 예전처럼 즉시다.
  const THUMB_SHOW_DELAY = 160;

  const showTooltip = target => {
    const guideText = target?.dataset?.naiaGuide || '';
    const text = guideText || target?.dataset?.naiaTitle || '';
    const thumb = guideText ? '' : (target?.dataset?.naiaThumb || '');
    if (!text && !thumb) return;
    const isGuide = !!guideText;
    const open = () => {
      pendingTarget = null;
      // 지연 사이에 재렌더로 사라진 노드면 열지 않는다(위 `pendingTarget` 설명).
      if (!target.isConnected) return;
      owner = target;
      tooltip.classList.toggle('guide', isGuide);
      tooltip.classList.toggle('has-thumb', !!thumb);
      if (thumb) {
        // **문자열이 아니라 노드로 만든다.** 태그 이름이 그대로 들어오는 자리라
        // innerHTML 을 쓰면 주입 경로가 된다.
        tooltip.textContent = '';
        const img = document.createElement('img');
        img.className = 'naia-tip-thumb';
        img.src = thumb;
        img.alt = '';
        img.decoding = 'async';
        // 그림이 도착하면 크기가 바뀐다 - 그때 다시 앉힌다(안 하면 화면 밖으로 샌다).
        img.addEventListener('load', () => { if (owner === target) positionTooltip(target); });
        img.addEventListener('error', () => { img.remove(); if (owner === target) positionTooltip(target); });
        const cap = document.createElement('div');
        cap.className = 'naia-tip-text';
        cap.textContent = text;
        tooltip.append(img, cap);
      } else {
        // 가이드 툴팁은 줄바꿈(\n 토큰 또는 실제 개행)을 단락으로 렌더 (CSS white-space: pre-line)
        tooltip.textContent = isGuide ? text.replace(/\\n/g, '\n') : text;
      }
      tooltip.classList.add('open');
      requestAnimationFrame(() => {
        if (owner === target) positionTooltip(target);
      });
    };
    cancelPending();
    // 명시적 [ⓘ 가이드] 버튼은 즉시 표시(의도적으로 올린 것). 기능 컨트롤의 가이드는 700ms 지연.
    const isGuideButton = !!(target.classList && target.classList.contains('header-guide-btn'));
    const delay = (isGuide && !isGuideButton) ? GUIDE_SHOW_DELAY : (thumb ? THUMB_SHOW_DELAY : 0);
    if (delay) {
      pendingTarget = target;
      showTimer = setTimeout(() => {
        // **예약한 대상을 아직 가리키고 있을 때만 연다**(F2 · 2026-12-13). 예전에는 DOM 연결만 보고 열어서,
        // 이미 떠난 대상(이벤트 맵에 포커스를 둔 채 Memo 를 90ms 스치고 나감)의 안내가 700ms 뒤에 떠 남았다.
        // 이탈 처리기가 예약을 못 거둔 경우의 마지막 확인이다 - 포인터가 위에 있거나 포커스를 쥐고 있어야 한다.
        if (!target.matches(':hover') && !target.contains(document.activeElement)) {
          cancelPending();
          return;
        }
        open();
      }, delay);
    } else {
      open();
    }
  };

  // 표시 중인 대상(owner)과 대기 대상(pendingTarget)은 따로 거둔다(F2 · 2026-12-13).
  // ⚠️ 예전에는 "소유자와 다르다" 며 **예약을 거두기 전에** 돌아서서, 다른 안내가 떠 있는 동안 스친
  //    대상의 예약이 살아남아 뒤늦게 열렸다(그 안내는 소유자가 이미 떠난 뒤라 클릭 · Esc 로도 안 닫혔다).
  //    대상을 주면: 그 대상의 예약만 거두고(소유자가 누구든), 그 대상이 소유자일 때만 닫는다.
  //    대상이 없으면(resize · scroll · DOM 제거): 둘 다 거둔다.
  const hideTooltip = target => {
    if (!target || target === pendingTarget) cancelPending();
    if (target && owner && target !== owner) return;
    owner = null;
    tooltip.classList.remove('open');
  };

  scanTitles(document.body);
  new MutationObserver(mutations => {
    mutations.forEach(mutation => {
      if (mutation.type === 'attributes') {
        adoptTitle(mutation.target);
        return;
      }
      mutation.addedNodes.forEach(node => scanTitles(node));
    });
    // hover 중이던 owner 가 재렌더로 DOM 에서 사라지면 pointerout 이 오지 않아 툴팁이 남는다
    // (인터랙티브 칩은 편집마다 재렌더됨). 고아 툴팁을 닫는다.
    if (owner && !owner.isConnected) hideTooltip();
    // **아직 안 열린 것도 취소한다.** 지연 중에 사라진 노드는 `owner` 가 아니라
    // `pendingTarget` 이라 위 검사에 안 걸린다(Codex 리뷰 2026-08-18).
    if (pendingTarget && !pendingTarget.isConnected) cancelPending();
  }).observe(document.body, {childList: true, subtree: true, attributes: true, attributeFilter: ['title']});

  // 손가락으로 누를 때는 툴팁을 띄우지 않는다(사용자 제보 2026-11-06 - 휴대폰에서 메뉴 · 단추를 가렸다).
  // 누르면 pointerover 가 오고, 단추가 초점을 쥔 채 남아 focusin 툴팁이 **닫히지 않았다**. 그래서 누른 직후의
  // 초점도 건너뛴다. 명시적 [ⓘ 가이드] 단추만은 손가락으로도 연다. 마우스 · 키보드(PC)는 그대로다.
  const TOUCH_FOCUS_WINDOW_MS = 1000;
  let lastTouchAt = 0;
  const isGuideButtonTarget = target => !!target?.classList?.contains('header-guide-btn');
  document.addEventListener('pointerdown', event => {
    if (event.pointerType !== 'touch' && event.pointerType !== 'pen') return;
    lastTouchAt = Date.now();
    // pointerover 가 pointerdown 보다 먼저 온다 - 방금 연 [ⓘ 가이드] 를 여기서 닫으면 안 된다.
    const tapped = event.target?.closest?.('[data-naia-title],[data-naia-guide],[data-naia-thumb]');
    if (!isGuideButtonTarget(tapped)) hideTooltip();
  }, true);
  document.addEventListener('pointerover', event => {
    const target = event.target?.closest?.('[data-naia-title],[data-naia-guide],[data-naia-thumb]');
    if (!target) return;
    if ((event.pointerType === 'touch' || event.pointerType === 'pen') && !isGuideButtonTarget(target)) return;
    showTooltip(target);
  });
  document.addEventListener('pointerout', event => {
    const target = event.target?.closest?.('[data-naia-title],[data-naia-guide],[data-naia-thumb]');
    if (target && !target.contains(event.relatedTarget)) hideTooltip(target);
  });
  document.addEventListener('focusin', event => {
    const target = event.target?.closest?.('[data-naia-title],[data-naia-guide],[data-naia-thumb]');
    if (!target) return;
    if (Date.now() - lastTouchAt < TOUCH_FOCUS_WINDOW_MS && !isGuideButtonTarget(target)) return;
    showTooltip(target);
  });
  document.addEventListener('focusout', event => {
    const target = event.target?.closest?.('[data-naia-title],[data-naia-guide],[data-naia-thumb]');
    if (target) hideTooltip(target);
  });
  window.addEventListener('resize', () => hideTooltip());
  window.addEventListener('scroll', () => hideTooltip(), true);
}

let automationPanel = null;
let characterPanel = null;
let characterQuickPanel = null;
let characterAssetControl = null;
let characterBuilderV5Control = null;
let conditionalPromptPanel = null;
// 조건부 프롬프트는 모듈 팝업이 아니라 떠 있는 창이다(conditionalPromptWindow.mjs).
let conditionalPromptWindow = null;
// E621 연구모듈도 떠 있는 창이다(e621Window.mjs, 사용자 지정 2026-10-03). 별도 브라우저 창으로 떼어 낸
// 모듈 화면(?detached=module)은 그 창 전체가 모듈 팝업이라 예전 배치를 그대로 쓴다.
const e621UsesWindow = !isDetachedModule;
let e621Window = null;
// 프롬프트 엔지니어링도 떠 있는 창이다(promptEngineeringWindow.mjs, 사용자 지시 2026-10-15 - PE 개편 1단계).
// 떼어 낸 모듈 화면(?detached=module)은 그 창 전체가 모듈 팝업이라 예전 배치를 그대로 쓴다(E621 과 같다).
const peUsesWindow = !isDetachedModule;
let promptEngineeringWindow = null;
// Auto Save · Save Directory 도 떠 있는 창이다(saveSettingsWindow.mjs, 사용자 지시 2026-11-18).
// 떼어 낸 모듈 화면(?detached=module)은 그 창 전체가 모듈 팝업이라 예전 배치를 그대로 쓴다(PE 와 같다).
const saveUsesWindow = !isDetachedModule;
let eventStreamPanel = null;
let wildcardPanel = null;
let latestWildcardFreezeState = {locations: [], legacy: [], characters: []};
let frozenWildcardBar = null;
let extensionsPanel = null;
let lastExtensionsState = null;
let wildcardManagerPanel = null;
let instantWildcardPanel = null;
let e621EventPanel = null;
let imageModulePanels = null;
// REF & VIBE 창(CR · VT). 만들어지기 전에 불리는 함수(인셋 배지 자리 등)가 있어 맨 위에 둔다.
let refVibeWindow = null;
let img2imgPanel = null;
let lastAutoHiddenImg2ImgSubmission = '';
let refinePanelControl = null;
let tagSearchController = null;
let tagSearchPopup = null;
let tagSearchPopupReady = null;
let memoPopup = null;
let memoPopupReady = null;
let wildcardChunkPopup = null;
let wildcardChunkPopupReady = null;
let mobileViewportControl = null;
let searchPanelControl = null;
let chunkPanelControl = null;
let sequencePresetControl = null;
let inpaintCanvasControl = null;
// 캔버스 모듈을 끝내 못 불러왔다. 그러면 캔버스 세션도 재개 dock 으로 열고 닫는다 - 안 그러면
// 세션은 잠금을 걸고 있는데 화면에 아무 길이 없다(Codex 조사 2026-11-14 F1).
let inpaintCanvasFailed = false;
// 지금까지 받은 img2img 상태의 가장 높은 순번(서버 `session_revision`). 이보다 낮은 상태는 닫기 · 새 열기
// 전에 만들어진 옛것이다 - 늦게 도착해도 버린다(Codex 조사 2026-11-14 F3).
let img2imgRevisionSeen = 0;
// 인페인트 진입점이 세션을 요청해 두고 상태를 기다리는 중인가. 상태가 오면 계열에 따라
// 캔버스를 드러내거나 옛 팝업을 연다(위 onModuleState 참조).
let pendingImg2ImgSurface = false;
let pendingImg2ImgSurfaceTimer = 0;
// 인페인트를 시킨 **시점의** 세션 번호. 새 세션이 열리면 이 값과 달라진다 - WS 경로는
// 응답이 없어서, 이것이 "우리가 시킨 그 세션" 임을 아는 유일한 표다.
let pendingImg2ImgSurfaceFromWindow = -1;

// ── 가상 캐릭터 프롬프트 (사용자 지정 2026-08-26) ─────────────────────────
//
// 인페인트 세션 동안에는 메인 캐릭터 퀵 패널을 **숨기고**, 같은 UI 를 그 세션의
// 캐릭터에 물려 띄운다. 내용은 대상 이미지 메타데이터에서 복원되고, POS 도 이쪽을
// 기준으로 돈다. 머리말에 (가상) 을 붙여 갈라져 있음을 알린다.
//
// ⚠️ **두 좌표계가 다르다.** 퀵 패널은 0~1 비율로 말하고(`char_pos_N` = "x,y"),
//    인페인트 세션은 **캔버스 픽셀**로 말한다(`char_position_N` = {x,y}).
//    여기가 그 통역이다 - 한쪽만 고치면 마커가 엉뚱한 데 선다.
function virtualCharacterSession() {
  const state = moduleStateCache.get('img2img');
  return (state && state.active && state.canvas_supported) ? state : null;
}

/** 세션 캐릭터를 퀵 패널이 아는 모양(character 모듈 상태)으로 옮긴다. */
function virtualCharacterState(session) {
  const w = Number(session.canvas_width) || 0;
  const h = Number(session.canvas_height) || 0;
  return {
    type: 'module_state',
    module_id: 'character',
    virtual: true,                 // 머리말이 (가상) 을 붙이는 표
    activated: true,
    // 세션이 들고 있는 POS 모드를 그대로 쓴다(사용자 지정 2026-08-29). 예전에는
    // `'custom'` 으로 못 박아 AUTO 로 갈 길이 없었다 - 인페인트는 해상도가 고정이라
    // 좌표가 뜻을 가지므로 AUTO/CUSTOM 을 고를 수 있어야 한다. RAND 는 없다.
    position_mode: String(session.position_mode || 'custom'),
    // 모델별 위치 규칙(사용자 지정 2026-11-05): V5 = 자유 좌표 · V4/V4.5 = 5x5 칸 · V3 = 위치도 캐릭터도 안 나감(보관만).
    // 저장된 좌표는 그대로다 - 칸에 붙이는 것은 요청을 만들 때(백엔드)와 화면에 그릴 때뿐이다.
    position_policy: String(session.position_policy || 'continuous'),
    // ⚠️ 세션의 `active` 는 **이번 요청에 나가나**(✔/✘)다 - 메인의 `active`(목록에 있나 · ▼)가 아니다.
    //    예전에는 그대로 `active` 로 옮겨, 꺼진 세션 캐릭터가 목록에서 사라지고 되살릴 길이 없었다.
    characters: (session.characters || []).map(c => ({
      prompt: String(c.prompt || ''),
      uc: String(c.uc || ''),
      active: true,
      muted: c.active === false,
      position: (c.position && w > 0 && h > 0)
        ? {x: c.position.x / w, y: c.position.y / h}
        : null,
    })),
  };
}

// ── 레퍼런스 인셋의 가상 캐릭터 프롬프트 (사용자 결정 2026-10-18) ───────────────
//
// 인셋이 켜져 있는 동안 생성은 메인 캐릭터 슬롯 대신 **인셋의 가상 캐릭터만** 쓴다(우회 모드 - 위 인페인트 세션의
// 가상 캐릭터와 같은 방식). 퀵 패널은 같은 UI 로 그것을 보여 주고(머리말 `가상 · 인셋`), 편집은 인셋으로 간다.
// POS 는 AUTO 만이다(좌표를 싣지 않는다). ⚠️ 인페인트 세션이 열려 있으면 그쪽이 먼저다(그때 인셋은 안 실린다).
function insetVirtualCharacters() {
  if (virtualCharacterSession()) return null;
  const state = referenceInsetState;           // 켜져 있을 때만 값이 있다(`setReferenceInsetBadge`)
  return state && state.configured && Array.isArray(state.characters) ? state : null;
}

function insetVirtualCharacterState(inset) {
  return {
    type: 'module_state',
    module_id: 'character',
    virtual: true,
    virtual_label: '인셋',
    activated: true,
    position_mode: 'auto',
    characters: inset.characters.map(c => ({
      prompt: String(c.prompt || ''), uc: String(c.uc || ''), active: true, muted: false, position: null,
    })),
  };
}

/** 퀵 패널이 보낸 가상 캐릭터 편집을 인셋으로 보낸다. 답(인셋 상태)이 띠 · 창 · 패널을 함께 맞춘다.
 *
 *  ⚠️ **누른 차례대로 한 줄로 보낸다**(Codex 리뷰). 글자마다 따로 보내면 서버가 `g` 를 `girl` 뒤에 받아 옛 글로
 *     덮고, 그 답은 더 높은 차례 번호라 화면도 받아들인다 - 생성에는 옛 글이 나간다. 아직 안 나간 같은 칸의 글은
 *     마지막 값 하나로 합치고, 뒤에 기다리는 편집이 있으면 앞의 답은 그리지 않는다(입력 중인 글을 옛 메아리가 덮지 않게). */
let insetCharacterChain = Promise.resolve();
let insetCharacterWaiting = 0;
const insetCharacterQueuedText = new Map();     // 아직 안 나간 글 편집: key -> 마지막 값
// 줄 안의 어느 편집이 실패했나 - 그러면 앞서 성공한 답을 안 그렸을 수 있다(뒤에 기다리는 편집이 있어 건너뛰었다).
// 줄이 비는 순간 서버의 지금 상태를 다시 받아 맞춘다(Codex 리뷰 2차: 서버 6명 · 화면 5명).
let insetCharacterFailed = false;
// 실패 횟수 - Sequence 가 생성 전에 '기다리는 사이 실패했나' 를 본다(`settleInsetCharacterEdits`).
let insetCharacterFailures = 0;

async function refreshInsetAfterCharacterFailure() {
  try {
    const response = await fetch('/api/character-asset/inset/state');
    const fresh = response.ok ? await response.json().catch(() => null) : null;
    if (fresh) setReferenceInsetBadge(fresh);
  } catch (_error) { /* 다음 편집의 답이 맞춘다 */ }
}

function insetCharacterParam(key, value) {
  const text = /^(char_prompt_|char_uc_)\d+$/.test(key);
  if (text && insetCharacterQueuedText.has(key)) {
    insetCharacterQueuedText.set(key, value);   // 줄에 이미 있다 - 그 자리에서 마지막 값으로 나간다
    return insetCharacterChain;
  }
  if (text) insetCharacterQueuedText.set(key, value);
  insetCharacterWaiting += 1;
  const run = insetCharacterChain.then(async () => {
    const sentValue = text ? insetCharacterQueuedText.get(key) : value;
    if (text) insetCharacterQueuedText.delete(key);
    try {
      const response = await fetch('/api/character-asset/inset/character', {
        method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({key, value: sentValue}),
      });
      const data = await response.json().catch(() => null);
      if (!response.ok || !data || data.error) {
        showToast(data?.error || `가상 캐릭터를 바꾸지 못했습니다 (${response.status})`, 'error');
        insetCharacterFailed = true;
        insetCharacterFailures += 1;
        return null;
      }
      if (insetCharacterWaiting <= 1) setReferenceInsetBadge(data);   // 뒤에 더 새 편집이 있으면 그 답이 맞춘다
      return data;
    } catch (error) {
      showToast(`가상 캐릭터를 바꾸지 못했습니다: ${error.message}`, 'error');
      insetCharacterFailed = true;                // 답을 못 받았다 - 서버는 바꿨을 수 있다
      insetCharacterFailures += 1;
      return null;
    } finally {
      insetCharacterWaiting -= 1;
      if (insetCharacterWaiting === 0 && insetCharacterFailed) {
        insetCharacterFailed = false;
        await refreshInsetAfterCharacterFailure();
      }
    }
  });
  insetCharacterChain = run.catch(() => null);
  return run;
}

/** 줄에 선 가상 캐릭터 편집이 다 끝날 때까지 기다린다. 기다리는 사이 실패가 있었으면 false.
 *  Sequence 는 자기 HTTP 로 생성을 보내 이 줄을 앞지를 수 있다 - 화면의 최신 글이 아니라 옛 인물로 그렸다(Codex 리뷰). */
async function settleInsetCharacterEdits() {
  const failuresBefore = insetCharacterFailures;
  while (insetCharacterWaiting > 0) await insetCharacterChain;   // 기다리는 사이 새 편집이 붙으면 그것까지
  return insetCharacterFailures === failuresBefore;
}

/** 인페인트 세션이 화면을 잡고 있는 동안 잠가 두는 것들(사용자 지정 2026-08-26).
 *
 *  ⚠️ 인페인트는 **이 세션의 그림**을 고치는 일이다. 그 사이에 프롬프트를 새로 굴리거나
 *     모드/모델을 바꾸면 세션이 가리키던 전제가 말없이 무너진다 - 특히 모델이 V5 를
 *     벗어나면 캔버스 자체가 성립하지 않는다.
 *  ⚠️ 잠그는 것은 **화면뿐**이다. 저장된 사용자 설정은 건드리지 않는다 - 세션이 끝나면
 *     그대로 돌아와야 한다.
 */
let _inpaintLockRecomputing = false;

function applyInpaintSessionLock() {
  const locked = !!virtualCharacterSession();
  const reason = '인페인트 세션 중에는 쓸 수 없습니다 (세션 닫기 후 사용)';

  // ⚠️ **풀 때 `false` 로 밀면 안 된다.** 이 컨트롤들은 다른 이유로도 잠긴다 - 실측:
  //    사용 가능한 백엔드가 NAI 하나뿐인 판에서 모드 셀렉트는 처음부터 disabled 였다.
  //    일괄 false 로 풀면 인페인트를 한 번 하고 나온 뒤 **없던 모드가 열린다.**
  //    걸 때 원래 값을 적어 두고, 풀 때 그 값으로 되돌린다.
  //    `on` 이 거짓이면 세션 여부와 무관하게 **원래대로 돌린다** - 잠글지 말지의
  //    판단은 부르는 쪽에 둔다(Interactive 처럼 예외가 있는 것이 있다).
  const setLock = (el, on, hint) => {
    if (!el) return;
    if (on) {
      if (el.dataset.inpaintLockPrev === undefined) {
        el.dataset.inpaintLockPrev = el.disabled ? '1' : '0';
        el.dataset.inpaintLockTitle = el.title || '';
      }
      el.disabled = true;
      el.title = hint;
    } else if (el.dataset.inpaintLockPrev !== undefined) {
      el.disabled = el.dataset.inpaintLockPrev === '1';
      el.title = el.dataset.inpaintLockTitle || '';
      delete el.dataset.inpaintLockPrev;
      delete el.dataset.inpaintLockTitle;
    }
  };

  setLock(modeSelect, locked, reason);
  setLock(paramEls?.model, locked, '인페인트 세션 중에는 모델을 바꿀 수 없습니다');
  // ⚠️ **이미 켜져 있으면 잠그지 않는다.** 진입만 막으려던 건데 버튼째 얼려 놓으니
  //    Interactive 를 켠 채로 인페인트에 들어간 사람은 **끄지도 못했다**. 진입 거절은
  //    `canEnter` 가 맡고, 나가는 문은 늘 열어 둔다(Codex 리뷰 2026-08-26).
  setLock($('iaModeToggle'), locked && !interactivePanel?.isActive?.(), reason);

  // ⚠️ Random 과 Generate 는 **스냅샷을 뜨지 않는다.** 이 둘에는 이미 주인이 있다 -
  //    `updateGenerateButtonMode()` 가 prompt_fixed·프리셋 탭 상태로 매번 다시
  //    계산한다. 스냅샷을 되씌우면 세션 중에 바뀐 진짜 상태를 덮어, 예컨대 세션
  //    안에서 prompt_fixed 를 끈 사람은 나온 뒤 Random 이 이유 없이 죽어 있다.
  //    잠글 때만 눌러 두고, 풀 때는 **주인에게 다시 계산시킨다.**
  const rnd = $('btnRnd');
  if (rnd && locked) { rnd.disabled = true; rnd.title = reason; }

  // Generate 는 막지 않고 **인페인트 생성으로 바꾼다** - 큰 버튼이 눈앞의 일을 한다.
  const gen = $('btnGen');
  if (gen) {
    // 라벨은 단축키 힌트 <span> 뒤에 붙은 **맨 뒤 텍스트 노드**다.
    const label = Array.from(gen.childNodes).reverse().find(n => n.nodeType === 3);
    gen.classList.toggle('is-inpaint', locked);
    // ⚠️ 짧게 쓴다(사용자 지정 2026-08-29). `Generate (Inpaint)` 는 길어서 버튼
    //    안의 Anlas 금액 칩을 덮었다 - 돈이 보여야 하는 자리다.
    if (label) label.textContent = locked ? 'Inpaint' : 'Generate';
    gen.title = locked ? '현재 인페인트 세션을 생성합니다' : '';
  }

  if (!locked && !_inpaintLockRecomputing) {
    _inpaintLockRecomputing = true;
    try { updateGenerateButtonMode(); } finally { _inpaintLockRecomputing = false; }
  }
}

/** 퀵 패널을 지금 맞는 상태로 그린다 - 세션이 살아 있으면 **가상**, 아니면 메인.
 *
 *  ⚠️ 진입점이 셋이다(모듈 상태 도착 · 패널 초기화 · 보임 동기화). 한 곳이라도 메인을
 *     바로 그리면, 그쪽이 늦게 돌 때 가상이 메인으로 덮인다 - 실측: 퀵 패널이 동적
 *     import 라 새로고침 때 img2img 상태보다 늦게 준비되어 늘 메인 0명을 그렸다.
 */
// 퀵 패널이 지금 그리는 캐릭터 상태 - 인페인트 세션 > 인셋 > 메인(bypass 체크박스도 같은 것을 본다)
function quickPanelCharacterState() {
  const session = virtualCharacterSession();
  const inset = session ? null : insetVirtualCharacters();
  return session
    ? virtualCharacterState(session)
    : inset ? insetVirtualCharacterState(inset)
      : (moduleStateCache.get('character') || {module_id: 'character', characters: []});
}

function renderCharacterQuickPanel() {
  if (!characterQuickPanel) return;
  characterQuickPanel.render(quickPanelCharacterState());
}

/** 퀵 패널이 `character` 로 쓰려는 것을 인페인트 세션으로 돌린다. */
function virtualSetModuleParam(moduleId, key, value, options) {
  const session = virtualCharacterSession();
  if (moduleId === 'character' && !session && insetVirtualCharacters()) {
    // 인셋의 가상 캐릭터: 프롬프트 · UC · 더하기 · 빼기 · POS AUTO 만. 나머지는 말해 준다.
    if (/^(char_prompt_|char_uc_|remove_character_)\d+$/.test(key) || key === 'add_character') {
      return insetCharacterParam(key, key === 'add_character' ? '' : value);
    }
    if (key === 'position_mode') {
      if (String(value) !== 'auto') showToast("인셋의 가상 캐릭터는 POS AI's Choice 만 씁니다", 'info');
      return undefined;
    }
    showToast('인셋의 가상 캐릭터에는 없는 기능입니다', 'error');
    return undefined;
  }
  // `options.slotUuid` 도 넘긴다 - 퀵 패널의 Find 가 보관함 줄을 올릴 때 그 캐릭터의 uuid 를 싣는다(번호는 낡을 수 있다).
  if (moduleId !== 'character' || !session) return setModuleParam(moduleId, key, value, options);
  const w = Number(session.canvas_width) || 0;
  const h = Number(session.canvas_height) || 0;

  if (key.startsWith('char_pos_')) {
    const index = key.slice('char_pos_'.length);
    const [nx, ny] = String(value).split(',').map(Number);
    if (!(w > 0) || !(h > 0) || !Number.isFinite(nx) || !Number.isFinite(ny)) return undefined;
    // ⚠️ V4/V4.5(grid5)는 반올림하지 않는다 - 832 폭에서 0.2 를 166px 로 줄이면 서버는 166/832 < 0.2 라 옆 칸을 고른다
    //    (화면은 0.3 칸에 그렸다 - Codex 리뷰 2026-11-05). V5 는 예전 그대로 정수 픽셀이다.
    const exact = session.position_policy === 'grid5';
    return setModuleParam('img2img', `char_position_${index}`,
      exact ? {x: nx * w, y: ny * h} : {x: Math.round(nx * w), y: Math.round(ny * h)});
  }
  if (key.startsWith('char_slot_state_')) {
    // ⚠️ ▼ 는 슬롯을 목록에서 내려두는 것인데, **되살리는 UI 가 캐릭터 모듈 팝업에만**
    //    있다. 가상 슬롯은 그 팝업에 없으므로 한 번 내리면 세션을 닫기 전에는 못
    //    돌아온다 - 그러자고 마스크를 버리게 할 수는 없다(Codex 리뷰 2026-08-26).
    showToast('가상 캐릭터는 세션 안에서 내려둘 수 없습니다 (지우려면 − 를 쓰세요)', 'error');
    return undefined;
  }
  if (key.startsWith('remove_character_') || key === 'add_character') {
    return setModuleParam('img2img', key, value);
  }
  if (key.startsWith('char_muted_')) {
    // ✔/✘ = 세션 캐릭터의 켬/끔(`char_active_N`). 꺼진 캐릭터는 보관되고 요청에만 안 나간다.
    const index = key.slice('char_muted_'.length);
    const muted = value === true || String(value) === 'true';
    return setModuleParam('img2img', `char_active_${index}`, String(!muted));
  }
  if (key === 'position_mode') {
    // ⚠️ RAND 는 세션에 없다 - 백엔드도 거절하지만 여기서 먼저 말해 준다.
    if (String(value) === 'random') {
      showToast("가상 캐릭터에는 POS RAND 가 없습니다 (AI's Choice / CUSTOM)", 'error');
      return undefined;
    }
    return setModuleParam('img2img', 'position_mode', value);
  }
  // 세션에 없는 개념(Connect · 활성 토글)은 조용히 흘리지 않고
  // 말해 준다 - 눌렀는데 아무 일이 없으면 고장으로 읽힌다.
  showToast('가상 캐릭터에는 없는 기능입니다', 'error');
  return undefined;
}

/** 퀵 패널의 프롬프트/네거티브 편집을 인페인트 세션으로 돌린다. */
function virtualModTextEdit(moduleId, field, value, slotUuid) {
  const session = virtualCharacterSession();
  if (moduleId === 'character' && !session && insetVirtualCharacters()
      && /^(char_prompt_|char_uc_)\d+$/.test(String(field))) {
    return insetCharacterParam(String(field), value);
  }
  if (moduleId !== 'character' || !session) return onModTextEdit(moduleId, field, value, undefined, slotUuid);
  const map = {char_prompt_: 'char_prompt_', char_uc_: 'char_uc_'};
  for (const prefix of Object.keys(map)) {
    if (String(field).startsWith(prefix)) {
      return setModuleParam('img2img', map[prefix] + String(field).slice(prefix.length), value);
    }
  }
  return undefined;
}
let inpaintSequenceControl = null;
let v5SceneControl = null;
let snapshotControl = null;
let snapshotSaveControl = null;
let danbooruFeedbackControl = null;
let resolutionManagerPanel = null;
let naiModelManagerPanel = null;
let danbooruTabControl = null;
let thumbTabControl = null;
let artistThumbControl = null;
// 결과 화면 작가 패널(사용자 지정 2026-11-03) - [메인 랜덤 버튼 연결] 중 보이는 그림의 작가를 고정 · 임시 · 숨김 · 그룹.
let artistLinkPanel = null;
let artistLinkPendingEarly = null;   // 패널 모듈이 오기 전에 받은 '다음' 작가 - 패널이 서면 넘긴다
// ComfyUI Bypass 를 ANIMA 로 보나(작가 패널 [추가 ▴] '바이패스 - 아니마' · 서버 랜덤 도구 `bypass_anima`).
let bypassAnimaArtist = false;
// 가변 프롬프트 판(js/features/variablePromptStrip.mjs) - updatePromptHighlight 가 첫 그리기부터 부르므로 위에 둔다(TDZ)
let variablePromptStrip = null;
let variablePromptStripPending = null;
let artistInsertTray = null;      // 작가 패널 위의 삽입 그룹 판(js/features/artistInsertTray.mjs)
let characterViewerControl = null;
let studioTabControl = null;
let customSelectsControl = null;
let promptEngineeringPopupRenderers = null;
let promptEngineeringPanelControl = null;
let promptEngineeringActions = null;
let promptEngineeringPopups = null;
let promptHighlightIndexPromise = null;
const moduleStateCache = new Map();
let detachedAttachPosted = false;
let transferredModuleStateGuard = {moduleId: '', until: 0, timer: null};
const quickFilterReady = import('./js/features/quickFilter.mjs?v=20260927-acpending')
  .then(({createQuickFilterController}) => {
    quickFilter = createQuickFilterController({
      document,
      localStorage,
      WebSocket,
      getWs: () => ws,
      getRatingState: getRatingStateSnapshot,
      setActiveRatings: setRatingsFromList,
      syncRatingButtons,
      computeLocalFilteredCount: _computeLocalFilteredCount,
      updateSearchCount,
      closeAuxiliaryPopups,
      escHtml,
      catStyle,
      fmtCount,
      showToast,
      // 저장된 필터를 불러오기 전에 묻는 NAIA 팝업(지금 칩이 덮인다 - 사용자 제보 2026-09-25).
      confirmDialog: options => showAppDialog('', options),
      lockTagSurface,
      unlockTagSurface,
      // Tag Filter 는 Search | Tag Filter 리모컨 창의 아래층에 산다(searchQuickWindow.mjs).
      tagSurface: () => (searchQuickWindow ? searchQuickWindow.tagSurface : null),
      // 필터가 바뀌면 프롬프트 하이라이팅을 다시 칠한다. ⚠️ 우클릭 경로에서만
      // 부르면 **Quick Filter 패널에서 바꿨을 때 낡은 채로 남는다** - 상태가 굳는
      // 자리에서 한 번만 울리게 두고 여기서 받는다.
      onFilterChanged: () => updatePromptHighlight(),
      // 칩을 누르면 그 태그의 정보 카드를 층 아래 빈 자리(host)에 그린다.
      showTagInfo: (tag, host) => { if (tagAssist) tagAssist.lookupPromptInfoTag(tag, {host, rawTag: tag}); },
      // [Filters] = Search 창 옆 '저장된 필터' 창. 창이 없으면 false - 옛 접이식 목록.
      togglePresetsWindow: () => Boolean(searchQuickWindow && searchQuickWindow.togglePresets()),
    });
    quickFilter.bindInputs();
  })
  .catch(error => {
    console.error('Failed to initialize Quick Filter module', error);
  });
const rightTabsReady = import('./js/features/rightTabs.mjs?v=20260829-mark0')
  .then(({createRightTabsController}) => {
    rightTabs = createRightTabsController({
      document,
      onLeaveResult: hideViewerNav,
    });
    if (pendingRightTabAvailability) {
      rightTabs.setAvailability(pendingRightTabAvailability);
      pendingRightTabAvailability = null;
    }
  })
  .catch(error => {
    console.error('Failed to initialize right tabs module', error);
  });

function applyRightTabAvailability(tabAvailability) {
  if (!tabAvailability || typeof tabAvailability !== 'object') return;
  if (rightTabs && typeof rightTabs.setAvailability === 'function') {
    const activeTab = rightTabs.setAvailability(tabAvailability);
    danbooruTabControl?.setActive?.(activeTab === 'danbooru');
    // Assets 탭이 숨겨지며 Result로 복귀한 경우 컨트롤 활성 상태도 동기화.
    characterAssetControl?.setActive?.(activeTab === 'charAssets');
    syncAssetsV5Mode(activeTab);
    return;
  }
  pendingRightTabAvailability = {...(pendingRightTabAvailability || {}), ...tabAvailability};
}

async function loadRuntimeCapabilities() {
  try {
    const response = await fetch('/api/runtime/capabilities', {cache: 'no-store'});
    if (!response.ok) return;
    const payload = await response.json();
    if (payload) {
      applyRightTabAvailability(payload.right_tabs);
    }
  } catch (error) {
    // Older compatibility hosts may not expose this endpoint.
  }
}

loadRuntimeCapabilities();
const danbooruTabReady = import('./js/features/danbooruTab.mjs?v=20260930-dbwin2')
  .then(({createDanbooruBrowserController}) => {
    danbooruTabControl = createDanbooruBrowserController({
      document,
      fetch: window.fetch.bind(window),
      hostElement: document.getElementById('danbooruTabRoot'),
      onRequestTab: tabName => switchRightTab(tabName),
      // 사용자가 헤더 토글로 팝업/우측탭을 바꾸면 우측 탭 가용성을 재적용한다
      // (팝업 모드=탭 숨김, 탭 모드=탭 노출).
      onDisplayModeChange: mode => applyRightTabAvailability({danbooru: mode === 'tab'}),
      showToast,
      onLoadPrompt,
      onGenerateFromPrompt,
      onInsertImageToHistory: payload => callResultImageAction('insertExternalToHistory', payload),
    });
    applyRightTabAvailability({danbooru: danbooruTabControl.mode === 'app'});
  })
  .catch(error => {
    console.error('Failed to initialize Danbooru browser module', error);
  });
const thumbTabReady = import('./js/features/thumbTab.mjs?v=20260829-mark0')
  .then(({createThumbTabController}) => {
    thumbTabControl = createThumbTabController({
      document,
      escHtml,
      showToast,
      promptEdit,
      onPromptEdit: onPromptAuthoredEdit,
    });
  })
  .catch(error => {
    console.error('Failed to initialize Thumb tab module', error);
  });
import('./js/features/artistLinkPanel.mjs?v=20261206-bypassanima2')
  .then(async ({installArtistLinkPanel}) => {
    artistLinkPanel = installArtistLinkPanel({
      document, fetch: window.fetch.bind(window), showToast, escHtml,
      // [그룹 ▴] 의 임시 그룹 줄 - 아티스트 그룹 창으로 연다 · 패널이 그룹을 바꾸면 열린 그룹 창이 새로 읽는다.
      openGroupWindow: groupId => artistThumbReady.then(() => artistThumbControl?.openGroupWindow?.(groupId)),
      onGroupsChanged: () => artistThumbControl?.reloadGroups?.(),
      onBanChanged: (artist, banned) => artistThumbControl?.artistBanChanged?.(artist, banned),
      // [삽입 ▴] - Prefix 맨 앞 / Postfix 맨 뒤에 넣고 삽입 그룹 판이 추적한다.
      onInsert: request => artistInsertTray?.insert(request),
      // 이름을 누르면 뜨는 썸네일 미리보기 - 아티스트 태그 관리와 같은 팩 차례로 그림을 찾는다(사용자 지정 2026-11-14).
      getThumbMode: () => document.getElementById('artistThumbMode')?.value || '',
      // '다음' 작가의 [× 가중치] - 지금 프롬프트의 그 작가 가중치도 바꾼다(생성 없음 · 사용자 지정 2026-11-14).
      onPendingWeight: pendingLinkArtistReweight,
      // [추가 ▴] 의 '바이패스 - 아니마'(사용자 지정 2026-12-06) - 작가 창 서식(@)도 같은 값을 따른다.
      onBypassAnima: on => {
        bypassAnimaArtist = Boolean(on);
        void artistThumbReady.then(() => artistThumbControl?.syncPromptFormat?.());
      },
    });
    artistLinkPanel?.setAsset(resultUnsavedActionAsset);
    if (artistLinkPendingEarly) artistLinkPanel?.setPending(artistLinkPendingEarly);
    artistLinkPendingEarly = null;
    // 삽입 그룹 판은 패널 바로 위에 붙는다 - 패널이 생긴 뒤에 깐다. 글은 `/pe` 편집창과 같은 길로 고친다.
    const {installArtistInsertTray} = await import('./js/features/artistInsertTray.mjs?v=20261104-rv3');
    const peKey = slot => (slot === 'post' ? 'post_prompt' : 'pre_prompt');
    artistInsertTray = installArtistInsertTray({
      document, fetch: window.fetch.bind(window), showToast, escHtml,
      readField: slot => peFieldText(peKey(slot)),
      writeField: (slot, text) => slashPeSetField(peKey(slot), text),
      formatToken: (artist, weight, withPrefix) => artistThumbControl?.formatArtistToken?.(artist, weight, withPrefix) || '',
      getPreset: () => slashPeState().preset || '',
      isNai: () => String(currentMode || modeSelect?.value || 'NAI').toUpperCase() === 'NAI',
    });
    await artistThumbReady;                            // 작가 태그 서식은 아티스트 창이 준다
    artistInsertTray?.reload();
  })
  .catch(error => {
    console.error('Failed to initialize artist link panel', error);
  });
const artistThumbReady = import('./js/features/artistThumbTab.mjs?v=20261213-audit')
  .then(({createArtistThumbController}) => {
    artistThumbControl = createArtistThumbController({
      document,
      fetch: window.fetch.bind(window),
      escHtml,
      showToast,
      // [V5 영점 프리셋] 이 쓴다 - 추천 설정 적용과 **같은 함수**를 건넨다.
      confirmDialog: showConfirmDialog,
      setModuleParam,
      promptEdit,
      negEdit,
      onPromptEdit: onPromptAuthoredEdit,
      setPromptFields: applyPromptFields,
      getGenerationMode: () => currentMode || modeSelect.value || 'NAI',
      getCurrentGenerationParams: () => _collectCurrentParams(),
      // Auto Res·Rnd Res 를 **무시한** 해상도(사용자 지정 2026-08-29).
      // ⚠️ `_collectCurrentParams()` 는 Rnd Res 면 추첨하고, 컨트롤에는 Auto Res 감지값이
      //    앉아 있을 수 있다 - 아티스트 썸네일은 그 둘 다 따르면 안 된다.
      getUserChosenResolution: () => {
        const label = String(storedResolutionValue || baseResolutionValue || '');
        const m = label.match(/(\d+)\s*x\s*(\d+)/);
        return m ? {resolution: label, width: Number(m[1]), height: Number(m[2])} : null;
      },
      isComfyUiAnimaMode,
      isAnimaArtistMode,
      // 리모컨은 더 늦게 실린다(둘 다 지연 로드) - 그때그때 물어본다.
      getRemoteController: () => remoteController,
      // 리모컨을 켜면 Result 로 보낸다(사용자 지정).
      showResultTab: () => { try { switchRightTab('result'); } catch (_) {} },
      // [외부 브라우저] — 작가 썸네일 단독 화면(artist-viewer.html)을 시스템 브라우저로 연다.
      openExternalUrl: openUrlInSystemBrowser,
      // 믹스 판 아래 PE 빠른 수정. `/pe` 임시 편집창과 **같은 길**을 쓴다.
      getPeField: key => peFieldText(key),
      setPeField: (key, text, seenPreset) => slashPeSetField(key, text, seenPreset),
      getPePreset: () => String(slashPeState().preset || ''),
      beforeMixApply: () => {
        if (syncingParams) throw new Error('설정을 동기화하고 있습니다. 잠시 뒤 다시 누르세요.');
        return {blocked_keys: virtualCharacterSession() ? ['model'] : []};
      },
      onMixApplied: result => {
        // 모델 서식은 조합을 조립하기 전에 갱신한다. WS 에코의 도착 차례에 기대지 않는다.
        if (result.params) updateParams(result.params);
        if (result.applied?.includes('negative') && !virtualCharacterSession()) {
          negEdit.value = result.negative;
          syncNegativeMirror();
          _negativeUserDirty = false;
          updateNegativeTokenEstimate();
        }
      },
      requestPeState: () => { try { requestModuleState('prompt_engineering'); } catch (_) {} },
      // 빠른 수정 창의 셋째 칸 = **이 네거티브 칸**(사용자 지정 2026-10-04). 읽기는 칸의 지금 글,
      // 쓰기는 '칸에 직접 친 것' 과 같은 길(`applyNegativeAuthoredEdit`)이다.
      getNegativeField: () => String(negEdit.value || ''),
      setNegativeField: text => applyNegativeAuthoredEdit(text),
      // 믹스 모드의 칸들도 메인 프롬프트와 **같은** 강조·같은 자동완성을 쓴다(사용자 지정).
      attachPromptHighlight,
      bindTagAssist,
      // 큐의 이름줄이 진짜 아티스트 태그인지 - 아니면 색이 안 붙어 오타가 드러난다.
      classifyPromptTag: tag => (promptHighlighter ? promptHighlighter.classifyPromptTag(tag) : null),
    });
  })
  .catch(error => {
    console.error('Failed to initialize Artist Thumb tab module', error);
  });
const characterViewerReady = import('./js/features/characterViewerTab.mjs?v=20261213-audit')
  .then(({createCharacterViewerController}) => {
    characterViewerControl = createCharacterViewerController({
      document,
      fetch: window.fetch.bind(window),
      escHtml,
      showToast,
      promptEdit,
      negEdit,
      onPromptEdit,
      setPromptFields: applyPromptFields,
      getGenerationMode: () => currentMode || modeSelect.value || 'NAI',
      // 탭에서 저장한 Prefix · Postfix 를 떠 있는 생성 설정 창에도 맞춘다(사용자 지시 2026-10-21).
      onOptionsSaved: options => characterGenSettings?.sync(options),
    });
  })
  .catch(error => {
    console.error('Failed to initialize Character Viewer tab module', error);
  });
// ---------------------------------------------------------------------------
// Assets 신 사양(V5) - 캐릭터 제작. Assets 탭 위의 [구 사양 · V4.5] [신 사양 · V5] 가 가른다.
//
// 신 사양 탭이 **보이는 동안만** 왼쪽 메인 프롬프트 자리를 블록 줄이 덮는다(사용자 지정 2026-10-11).
// Result 로 가면(= Assets 탭을 떠나면) 덮개가 저절로 걷힌다 - 이 모드는 Result 를 띄우지 않으므로
// 다른 기능과 같은 자리를 다투지 않는다. 메인 프롬프트 글에는 쓰지 않아 되돌릴 것도 없다.
// 처음 보여 주는 것은 **늘 신 사양**이다(사용자 지시 2026-10-11). 고른 탭은 이 창이 떠 있는 동안만 기억한다 -
// 브라우저에 저장해 두면 구 사양을 한 번 눌러 본 사람은 그 뒤로 계속 구 사양으로 열린다.
let assetSpecTab = 'v5';
// 신 사양 모듈을 **못** 불러왔는가. 아직 불러오는 중인 것과는 다르다 - 불러오는 중에는 구 사양 화면으로 떨어지지 않는다
// (기본 탭이 신 사양이라, 떨어지면 앱을 켤 때마다 구 사양 화면이 몇 초 보였다가 바뀐다).
let characterBuilderV5Failed = false;

function syncAssetsV5Mode(activeRightTab) {
  const rightTab = activeRightTab
    || document.querySelector('.right-tab-btn.active')?.dataset.rightTab || 'result';
  // 모듈을 못 불러왔으면 신 사양 탭은 고를 수 없는 것으로 친다 - 빈 화면을 덮개로 올리지 않는다.
  const showV5 = assetSpecTab === 'v5' && !characterBuilderV5Failed;
  const shown = showV5 && !isDetachedShell && rightTab === 'charAssets';
  document.querySelectorAll('#charAssetSpecTabs [data-asset-spec]').forEach(button => {
    const hit = button.dataset.assetSpec === (showV5 ? 'v5' : 'legacy');
    button.classList.toggle('is-on', hit);
    button.setAttribute('aria-selected', String(hit));
  });
  const legacyRoot = document.getElementById('charAssetRoot');
  const v5Root = document.getElementById('charBuilderV5Root');
  if (legacyRoot) legacyRoot.hidden = showV5;
  if (v5Root) v5Root.hidden = !showV5;
  // 아직 불러오는 중이면 자리만 잡아 둔다(모듈이 뜨면 이 자리를 자기 화면으로 갈아 끼운다).
  if (v5Root && showV5 && !characterBuilderV5Control && !v5Root.childElementCount) {
    v5Root.innerHTML = '<div class="mod-empty">불러오는 중...</div>';
  }
  characterBuilderV5Control?.setActive(shown);
  // 덮개는 **제작 · 바리에이션 화면에서만** 올라온다. 신 사양 탭의 기본 화면(캐릭터 선택)에서는 메인 프롬프트가
  // 그대로 보이고 Generate 도 평소대로다(사용자 정정 2026-10-11). 화면이 바뀌면 모듈이 `onViewChange` 로 다시 부른다.
  const cover = shown && !!characterBuilderV5Control?.wantsCover?.();
  if (cover && window.draftMode?.isActive?.()) void window.draftMode.exit({toast: 'Assets 신 사양 화면을 열어 Draft 를 껐습니다'});
  document.body.classList.toggle('assets-v5-mode', cover);
  // 블록 줄은 Prompt 탭 안에 있다. 다른 탭(Params 등)을 보고 있었으면 덮개가 안 보인다.
  if (cover && activePromptTab !== 'prompt') switchTab('prompt');
}

document.getElementById('charAssetSpecTabs')?.addEventListener('click', event => {
  const button = event.target.closest('[data-asset-spec]');
  if (!button) return;
  assetSpecTab = button.dataset.assetSpec === 'v5' ? 'v5' : 'legacy';
  syncAssetsV5Mode();
  if (assetSpecTab === 'legacy') characterAssetControl?.load?.();
});

const characterBuilderV5Ready = import('./js/features/characterBuilderV5.mjs?v=20261018-insetvc1')
  .then(({createCharacterBuilderV5}) => {
    characterBuilderV5Control = createCharacterBuilderV5({
      document,
      fetchFn: window.fetch.bind(window),
      escHtml,
      showToast,
      showAppDialog,
      showPromptDialog,
      leftMount: document.getElementById('cbBlocks'),
      rightMount: document.getElementById('charBuilderV5Root'),
      isNai: () => String(currentMode || modeSelect?.value || 'NAI').toUpperCase() === 'NAI',
      onViewChange: () => syncAssetsV5Mode(),
      onReferenceInsetPin: state => afterReferenceInsetApplied(state),
      bindTagAssist: (textarea, options) => bindTagAssist(textarea, options),
    });
    syncAssetsV5Mode();
  })
  .catch(error => {
    console.error('Failed to initialize Character Builder V5 module', error);
    characterBuilderV5Failed = true;
    const v5Root = document.getElementById('charBuilderV5Root');
    if (v5Root) v5Root.innerHTML = '';
    syncAssetsV5Mode();
    if (assetSpecTab === 'v5') characterAssetControl?.load?.();      // 구 사양 화면으로 떨어진다 - 목록을 채운다
  });

const characterAssetReady = import('./js/features/characterAssetTab.mjs?v=20261018-insetvc1')
  .then(({createCharacterAssetTabController}) => {
    characterAssetControl = createCharacterAssetTabController({
      document,
      fetch: window.fetch.bind(window),
      escHtml,
      showToast,
      showPromptDialog,
      showAppDialog,
      bindTagAssist,
      getGenerationMode: () => currentMode || modeSelect.value || 'NAI',
      // onModuleState가 모든 module_state를 일반 캐시하므로(접속 직후 일괄 요청 포함)
      // 캐릭터 패널을 연 적이 없어도 C1 프리필이 최신 상태를 읽는다.
      getCharacterState: () => moduleStateCache.get('character') || null,
      // CR capability(is_naid45)는 모듈 팝업을 연 적 없어도 캐시에서 읽는다.
      // 게이트에서 버려지는 건 renderModuleState뿐이고 캐시 적재는 그 앞에서 일어난다.
      getCharacterReferenceState: () => moduleStateCache.get('character_reference') || null,
      onReferenceInsetPin: state => afterReferenceInsetApplied(state),
    });
    // 리로드 복원: 백엔드 인셋 핀은 리로드와 무관하게 살아 있다(생성이 계속
    // 인셋으로 나감) - 배지가 없으면 사용자가 이유 모를 1152x896 생성을 본다.
    fetch('/api/character-asset/inset/state')
      .then(response => (response.ok ? response.json() : null))
      .then(state => setReferenceInsetBadge(state))
      .catch(() => {});
  })
  .catch(error => {
    console.error('Failed to initialize Character Asset tab module', error);
  });

// ---------------------------------------------------------------------------
// 레퍼런스 인셋 - Result 뷰어 왼쪽 위의 **띠**(켜져 있는 동안) + 인셋 창(Fn > 레퍼런스 인셋).
// 켜져 있는 동안 plain 생성이 전부 인셋 인페인트로 나가므로, 항상 보이는 띠 + x 로 바로 끄기를 준다(사용자 계약).
//
// 끄는 것과 꽂아 둔 것은 따로다(사용자 결정 2026-10-10): x 로 꺼도 그림 · 배치 · 해상도는 서버에 남고,
// Fn > 레퍼런스 인셋의 스위치로 다시 켠다. 그래서 상태를 둘로 쥔다.
//   referenceInsetFull  = 서버가 준 상태 그대로(꺼져 있거나 꽂아 둔 것이 없는 상태 포함) - 창이 이것을 본다
//   referenceInsetState = **켜져 있을 때만** - 띠가 이것을 그린다
//
// 해상도는 **눌러서 고른다**(사용자 지정 2026-08-25, V5). 고를 수 있는 목록은 백엔드가 `sizes` 로 실어
// 보낸다 - 여기에 표를 복사하면 한쪽만 고쳐져 서로 다른 말을 한다(SSOT = reference_inpaint_preprocess).
let referenceInsetState = null;
let referenceInsetFull = null;
let referenceInsetMenuEl = null;
let referenceInsetMenuDismiss = null;
let referenceInsetPanelObserver = null;
let referenceInsetObservedPanel = null;
let referenceInsetWindow = null;
// 접힌 캐릭터 퀵 슬롯(`.cq-box`)의 너비 = 퀵 패널의 이 비율. ⚠️ style.css 의 `.cq-box { width: 58% }` 와 짝이다
// (띠가 그 크기를 따라간다 - 사용자 지정 2026-10-10). 한쪽만 고치면 시험이 잡는다.
const CQ_COLLAPSED_RATIO = 0.58;

// 마지막으로 받아들인 상태의 차례(서버가 상태마다 `sync_session` · `sync_seq` 를 싣는다).
let referenceInsetSync = {session: '', seq: -1};
let referenceInsetRefreshTimers = [];

/** 서버의 인셋 상태를 다시 받는다. `followUp` 이면 몇 번 더 묻는다 - 답을 못 받은 요청은 서버가 **나중에** 끝낼 수 있다
 *  (창의 `followUp` 과 같은 까닭). 받은 상태는 차례 번호로 가려진다 - 옛것이면 버려진다. */
function refreshReferenceInsetState({followUp = false} = {}) {
  const ask = () => fetch('/api/character-asset/inset/state')
    .then(response => (response.ok ? response.json() : null))
    .then(state => { if (state) setReferenceInsetBadge(state); })
    .catch(() => {});
  ask();
  if (!followUp) return;
  referenceInsetRefreshTimers.forEach(timer => clearTimeout(timer));
  referenceInsetRefreshTimers = [2000, 5000, 15000].map(delay => setTimeout(ask, delay));
}

/** 서버가 준 인셋 상태를 받아들인다 - 띠 · 창 · 해상도 메뉴가 **전부 이 한 곳**을 지난다.
 *  ⚠️ 답이 오는 길이 여럿이라(창의 요청 줄 · 띠의 x · 해상도 메뉴 · 에셋 탭) 순서가 뒤바뀔 수 있다. 늦게 온 옛 답을
 *     그대로 그리면, 방금 x 로 끈 띠가 그 전에 떠난 답 때문에 도로 켜진 것처럼 보인다(서버는 꺼져 있다 - Codex 리뷰
 *     2026-10-10). 같은 실행(`sync_session`) 안에서 번호가 더 작은 답은 버린다. */
function setReferenceInsetBadge(state) {
  let next = state && typeof state === 'object' ? state : null;
  if (next && Number.isFinite(next.sync_seq)) {
    const session = String(next.sync_session || '');
    if (session === referenceInsetSync.session && next.sync_seq < referenceInsetSync.seq) return;
    referenceInsetSync = {session, seq: next.sync_seq};
  }
  // ⚠️ 인셋의 차례는 같아도 **금액표는 더 옛것일 수 있다**(인셋은 그대로인데 그 사이에 스텝 · 모델이 바뀌었다).
  //    늦게 온 답을 통째로 받으면 창과 띠 메뉴의 'Anlas 소모' 표시가 옛 기준으로 되돌아간다(Codex 리뷰 7차) -
  //    쥐고 있는 금액표가 더 새것이면 그것을 지키고, 이 답의 금액은 쓰지 않는다.
  const heldCost = referenceInsetFull?.nai_cost_rev;
  const nextCost = next?.nai_cost_rev;
  if (next && heldCost && nextCost && String(heldCost.session || '') === String(nextCost.session || '')
      && nextCost.rev < heldCost.rev) {
    const {nai_anlas_cost: _oldCost, nai_anlas_cost_if_paid: _oldPaid, ...rest} = next;
    next = {...rest, canvas_costs: referenceInsetFull.canvas_costs, nai_cost_rev: heldCost};
  }
  referenceInsetFull = next;
  referenceInsetState = referenceInsetFull && referenceInsetFull.active ? referenceInsetFull : null;
  syncRefBypassVisibility();          // 인셋의 가상 캐릭터 프롬프트도 ref: 를 쓴다(리뷰 #7)
  // Generate 옆의 금액도 이 답으로 맞춘다. 인셋이 켜져 있으면 일반 생성이 **인셋 캔버스**로 나가고, 그 캔버스는 1MP 를
  // 넘을 수 있다(고해상도 - 사용자 지정 2026-10-10). 금액은 평소 파라미터 메시지로만 오므로, 인셋을 켜고 끄거나
  // 캔버스를 바꾼 직후에는 여기서 안 받으면 옛 금액(또는 "무료")이 남는다.
  // ⚠️ 금액은 파라미터 메시지로도 온다 - 순서가 뒤바뀔 수 있다. `applyNaiCost` 가 서버의 차례 번호로 옛 금액을 버린다.
  if (next) applyNaiCost(next);
  // 유료 판정은 인셋 캔버스를 본다 - 금액을 안 받았어도(옛 백엔드) 켜고 끌 때마다 칩을 다시 맞춘다.
  updateAnlasPaidIndicator();
  renderReferenceInsetBadge();
  // 창이 떠 있으면 같은 상태를 본다. 꺼져도 창은 닫히지 않는다 - 거기서 다시 켠다.
  referenceInsetWindow?.sync(referenceInsetFull);
  // 퀵 패널: 인셋이 켜져 있으면 가상 캐릭터, 꺼지면 메인(사용자 결정 2026-10-18 - 우회 모드).
  try { renderCharacterQuickPanel(); } catch (_) { /* 패널이 아직 없다 */ }
}

/** 레퍼런스 인셋 창(사용자 지정 2026-10-09 · 10-10 개편). Fn > 레퍼런스 인셋 · 띠의 이름을 누르면 뜬다.
 *  **꽂아 둔 것이 없어도 열린다** - 거기서 그림을 붙여넣거나 Storage 에서 꺼낸다. 처음 열 때만 읽어 온다. */
/** 에셋에서 [C1 + 레퍼런스 인셋 적용] 이 끝났을 때(사용자 지시 2026-10-11): 배지를 맞추고 **Result 탭으로 넘어간다**.
 *  인셋 창은 **닫힌 채**다 - 떠 있었으면 닫는다(결과를 가린다). 켜져 있다는 것은 Result 의 띠가 보여 주고, 거기서 다시 연다.
 *  제작 화면의 시험 그림 · 신 사양 / 구 사양의 캐릭터 목록 어디서 눌러도 여기로 온다. */
function afterReferenceInsetApplied(state) {
  setReferenceInsetBadge(state);
  referenceInsetWindow?.close?.();
  switchRightTab('result');
}

/** 레퍼런스 인셋은 **NAI 전용**이다(사용자 지시 2026-11-25 - ANIMA 에서 창이 떠서 써 봤는데 안 먹는다는 제보).
 *  서버도 NAI 생성에만 싣는다(`HeadlessImageModuleParamService.apply` 가 비NAI 면 바로 빠진다). 그래서 로컬 생성
 *  (WEBUI · ComfyUI · ANIMA)에서는 입구(Fn 메뉴 · 빠른 칸) · Result 띠 · 창을 **전부 숨긴다**. 켜 둔 상태는 서버에
 *  그대로 남는다 - NAI 로 돌아오면 띠가 다시 보인다.
 *  ⚠️ `currentMode` 는 이 파일 아래쪽에서 선언된다 - 모듈 평가 중에 불리면 TDZ 라 try 로 감싼다. */
function referenceInsetModeAllowed() {
  let mode = '';
  try { mode = currentMode || modeSelect?.value || ''; } catch (_) { /* 아직 선언 전 */ }
  return mode === 'NAI';
}

/** 모드가 바뀔 때(`syncMode`) 인셋의 화면을 모드에 맞춘다. */
function syncReferenceInsetModeGate() {
  const allowed = referenceInsetModeAllowed();
  const item = document.getElementById('fnReferenceInsetItem');
  // ⚠️ `.fn-menu button` 이 `display: flex` 라 `hidden` 속성으로는 안 숨는다.
  if (item) item.style.display = allowed ? '' : 'none';
  if (!allowed) referenceInsetWindow?.close?.();
  renderReferenceInsetBadge();
  renderFnQuick();
}

async function openReferenceInsetWindow() {
  closeReferenceInsetMenu();
  if (!referenceInsetModeAllowed()) {
    showToast('레퍼런스 인셋은 NAI 모드 전용입니다', 'info');
    return;
  }
  // 상태를 아직 못 받았으면(접속 직후 · 받다가 실패) 지금 받는다.
  if (!referenceInsetFull) {
    try {
      const response = await fetch('/api/character-asset/inset/state');
      if (response.ok) setReferenceInsetBadge(await response.json());
    } catch (_error) { /* 아래에서 말한다 */ }
  }
  if (!referenceInsetFull) {
    showToast('레퍼런스 인셋의 상태를 받지 못했습니다', 'error');
    return;
  }
  // 재시작 전의 옛 백엔드는 `configured` 를 모르거나(그림 없이 여는 길 · Storage 가 없다) 배치(`box` · `divider`)를
  // 안 실어 보낸다 - 창을 띄우면 누르는 것마다 실패하니 띄우지 않고 까닭을 말한다.
  const usable = 'configured' in referenceInsetFull && (!referenceInsetFull.configured
    || (referenceInsetFull.box && referenceInsetFull.limits && referenceInsetFull.divider > 0));
  if (!usable) {
    showToast('레퍼런스 인셋 창을 쓰려면 앱을 다시 시작해 주세요', 'warning');
    return;
  }
  if (!referenceInsetWindow) {
    try {
      const {createReferenceInsetWindow} = await import('./js/features/referenceInsetWindow.mjs?v=20261018-inset43');
      referenceInsetWindow = createReferenceInsetWindow({
        document, window, fetch: window.fetch.bind(window), escHtml, showToast,
        onState: state => setReferenceInsetBadge(state),
        // [Assets] - Assets 탭을 연다. 에셋의 그림은 거기서 [C1 + 레퍼런스 인셋 적용] 으로 꽂는다.
        openAssets: () => switchRightTab('charAssets'),
        // [붙여넣기] - 클립보드를 읽어 **이 창으로만** 넘긴다. 받는 쪽을 지목한 붙여넣기라 앱의 평소 붙여넣기
        // (이미지 동작 팝업 · 인페인트 레이어)로 가지 않는다. ⚠️ Ctrl+V 는 이리로 오지 않는다(회수 - 사용자 결정).
        // `pressed` = 누른 순간의 {epoch, slot} - 그 붙여넣기의 답에 그대로 돌려준다(요청마다 따로).
        requestPaste: pressed => {
          if (!resultImageInput) { showToast('Image input is not ready', 'error'); return; }
          resultImageInput.pasteFromClipboard({
            label: 'Reference Inset',
            onImageBlob: blob => { referenceInsetWindow?.acceptPastedImage?.(blob, pressed); },
          });
        },
      });
    } catch (error) {
      console.error('Failed to load the reference inset window', error);
      showToast('인셋 창을 열지 못했습니다', 'error');
      return;
    }
  }
  referenceInsetWindow.open(referenceInsetFull);
}

function syncReferenceInsetWithCharRef(m) {
  // 강제 종료 조건(사용자 계약): CR이 활성화되면 백엔드(_persist 훅)가 인셋 핀을
  // 해제한다 - 여기서는 배지를 서버 상태로 재동기화하고 사용자에게 알린다.
  if (!referenceInsetState) return;
  const frames = Array.isArray(m.frames) ? m.frames : [];
  if (!frames.some(frame => frame && frame.is_enabled)) return;
  fetch('/api/character-asset/inset/state')
    .then(response => (response.ok ? response.json() : null))
    .then(state => {
      if (state && state.active) return;
      // 꺼졌을 뿐이다 - 꽂아 둔 그림 · 배치는 남아 있다(창이 그 상태를 본다).
      setReferenceInsetBadge(state);
      showToast('Character Reference 를 켜서 레퍼런스 인셋이 꺼졌습니다 (그림과 배치는 남아 있습니다)', 'warning');
    })
    .catch(() => {});
}

function renderReferenceInsetBadge() {
  const viewer = document.getElementById('resultViewer');
  if (!viewer) return;
  let badge = document.getElementById('referenceInsetBadge');
  // 로컬 생성 모드에서는 켜져 있어도 띠를 그리지 않는다 - 서버가 인셋을 싣지 않는다(`referenceInsetModeAllowed`).
  if (!referenceInsetState || !referenceInsetModeAllowed()) {
    closeReferenceInsetMenu();
    badge?.remove();
    return;
  }
  if (!badge) {
    badge = document.createElement('div');
    badge.id = 'referenceInsetBadge';
    badge.className = 'reference-inset-badge';
    viewer.appendChild(badge);
  }
  // 띠 한 줄이다(사용자 지정 2026-10-10): 접힌 캐릭터 퀵 슬롯과 같은 크기 · 그림 미리보기 없음 · 해상도를 보여 준다.
  // 이름은 '인셋' 두 글자다 - '레퍼런스 인셋' 은 해상도가 아홉 글자(1472x1472)가 되면 197px 띠에서 잘렸다(실측).
  // 예전의 썸네일 달린 96px 배지는 결과 그림을 가렸다. 그림은 이름을 눌러 창에서 본다.
  const width = Number(referenceInsetState.width) || 0;
  const height = Number(referenceInsetState.height) || 0;
  const sizeText = width && height ? `${width}x${height}` : '크기 미상';
  // 이 캔버스가 Anlas 를 무는가(1MP 초과 등) - 해상도 글자의 색으로 알린다. 금액은 메뉴와 Generate 옆에 있다.
  const paid = (Number(referenceInsetState.canvas_costs?.[sizeText]) || 0) > 0;
  badge.innerHTML = `
    <button type="button" class="reference-inset-badge-open"
            data-naia-title="레퍼런스 인셋이 켜져 있습니다 - 눌러서 창을 엽니다 (그림 · 배치 · 켜고 끄기)"
            ><span class="reference-inset-badge-mark" aria-hidden="true"></span><span
            class="reference-inset-badge-name">인셋</span></button>
    <button type="button" class="reference-inset-badge-label${paid ? ' is-paid' : ''}" aria-haspopup="listbox"
            aria-expanded="false" data-naia-title="눌러서 인셋 해상도를 고릅니다${
              paid ? ' (이 해상도는 Anlas 를 소모합니다)' : ''}">${
      escHtml(sizeText)} <span aria-hidden="true">&#9662;</span></button>
    <button type="button" class="reference-inset-badge-x" aria-label="레퍼런스 인셋 끄기"
            data-naia-title="레퍼런스 인셋을 끕니다 - 그림과 배치는 남아 있습니다 (Fn > 레퍼런스 인셋에서 다시 켭니다)"
            >&times;</button>`;
  badge.querySelector('.reference-inset-badge-label').onclick = event => {
    event.stopPropagation();
    toggleReferenceInsetMenu(event.currentTarget);
  };
  badge.querySelector('.reference-inset-badge-open').onclick = () => openReferenceInsetWindow();
  watchQuickPanelForInsetBadge();
  positionReferenceInsetBadge();
  badge.querySelector('.reference-inset-badge-x').onclick = async () => {
    closeReferenceInsetMenu();
    // 끄기만 한다. 끈 뒤의 상태(꽂아 둔 것은 남아 있다)를 다시 받아 창과 맞춘다.
    let state = null;
    try {
      await fetch('/api/character-asset/inset/unpin', {method: 'POST'});
      const response = await fetch('/api/character-asset/inset/state');
      state = response.ok ? await response.json() : null;
    } catch (error) {
      console.error('reference inset off failed', error);
    }
    if (!state || state.active) {
      showToast('레퍼런스 인셋을 끄지 못했습니다', 'error');
      return;
    }
    setReferenceInsetBadge(state);
    showToast('레퍼런스 인셋을 껐습니다 - 일반 생성으로 나갑니다 (Fn > 레퍼런스 인셋에서 다시 켭니다)', 'success');
  };
}

/** 배지를 **캐릭터 퀵 패널 아래로** 내린다(사용자 지정 2026-08-25).
 *
 *  둘 다 뷰어 좌상단에 얹혀 있어 서로를 덮었다. 퀵 패널은 높이가 고정이 아니라
 *  (POS: CUSTOM 이면 컨트롤 줄이 늘고, 슬롯 수만큼 카드가 쌓인다) **고정 오프셋으로는
 *  못 맞춘다** - 실측해서 그 아래에 붙인다.
 *
 *  ⚠️ 두 요소의 기준 상자가 다르다(배지는 `#resultViewer`, 패널은 `.viewer-wrapper`).
 *     그래서 `getBoundingClientRect` 로 화면 좌표를 재서 배지 기준으로 되돌린다.
 *  ⚠️ 패널이 없거나 접혀 있으면 CSS 기본값(좌상단)으로 되돌린다 - 인라인 스타일을
 *     남겨 두면 패널을 끈 뒤에도 허공에 떠 있다.
 */
function positionReferenceInsetBadge() {
  const badge = document.getElementById('referenceInsetBadge');
  if (!badge) return;
  const viewer = document.getElementById('resultViewer');
  const panel = document.querySelector('.cq-float.open');
  const panelBox = panel ? panel.getBoundingClientRect() : null;
  // 퀵 패널 -> REF & VIBE 알약 -> 인셋 배지 순으로 쌓는다(사용자 지시 2026-10-23). 알약은 DOM 으로만 읽는다 -
  // 알약이 퀵 패널 크기를 스스로 따라가고(refVibeWindow 의 ResizeObserver), 옮긴 뒤 이 함수를 다시 부른다.
  const pill = document.querySelector('.rvp.open');
  const pillBox = pill ? pill.getBoundingClientRect() : null;
  const anchorBox = pillBox && pillBox.height > 0 ? pillBox : null;
  if (!viewer || (!anchorBox && (!panelBox || panelBox.height <= 0))) {
    badge.style.top = '';
    badge.style.left = '';
    badge.style.width = '';
    return;
  }
  // 접힌 퀵 슬롯과 같은 너비로(사용자 지정 2026-10-10). 패널이 없을 때의 너비는 CSS 가 같은 식으로 정한다.
  if (panelBox && panelBox.height > 0) badge.style.width = `${Math.round(panelBox.width * CQ_COLLAPSED_RATIO)}px`;
  else badge.style.width = `${Math.round(anchorBox.width)}px`;
  const viewerBox = viewer.getBoundingClientRect();
  const gap = 6;
  const above = anchorBox || panelBox;
  let top = above.bottom - viewerBox.top + gap;
  // 패널이 아주 길면 배지가 뷰어 밖으로 나간다 - 바닥 안쪽으로 물린다.
  const room = viewerBox.height - badge.offsetHeight - gap;
  if (room > 0) top = Math.min(top, room);
  badge.style.top = `${Math.round(Math.max(gap, top))}px`;
  badge.style.left = `${Math.round(above.left - viewerBox.left)}px`;
}

/** 퀵 패널의 높이가 바뀌면 배지를 다시 앉힌다.
 *
 *  ⚠️ `.cq-float` 는 늦게 만들어지고, 떨어져 나가면 **새로 만들어진다**
 *     (`ensureMount`). 그래서 한 번 걸고 마는 것이 아니라 볼 때마다 지금 요소인지
 *     확인해 다시 건다. */
function watchQuickPanelForInsetBadge() {
  const panel = document.querySelector('.cq-float');
  if (!panel || panel === referenceInsetObservedPanel) return;
  referenceInsetPanelObserver?.disconnect();
  referenceInsetObservedPanel = panel;
  if (typeof ResizeObserver !== 'function') return;
  referenceInsetPanelObserver = new ResizeObserver(() => positionReferenceInsetBadge());
  referenceInsetPanelObserver.observe(panel);
}

function closeReferenceInsetMenu() {
  if (referenceInsetMenuDismiss) {
    document.removeEventListener('mousedown', referenceInsetMenuDismiss, true);
    document.removeEventListener('keydown', referenceInsetMenuDismiss, true);
    window.removeEventListener('resize', referenceInsetMenuDismiss, true);
    referenceInsetMenuDismiss = null;
  }
  referenceInsetMenuEl?.remove();
  referenceInsetMenuEl = null;
  document.getElementById('referenceInsetBadge')
    ?.querySelector('.reference-inset-badge-label')
    ?.setAttribute('aria-expanded', 'false');
}

/** 해상도 고르기 메뉴. ⚠️ body 직계 + fixed 다 - 배지가 뷰어 안에 있어서 그 안에
 *  그리면 잘린다(V5 Scene 의 이벤트 메뉴와 같은 이유). */
function toggleReferenceInsetMenu(button) {
  if (referenceInsetMenuEl) { closeReferenceInsetMenu(); return; }
  const sizes = Array.isArray(referenceInsetState?.sizes) ? referenceInsetState.sizes : [];
  if (!sizes.length) { showToast('고를 수 있는 해상도가 없습니다', 'error'); return; }
  const current = `${referenceInsetState.width}x${referenceInsetState.height}`;
  referenceInsetMenuEl = document.createElement('div');
  referenceInsetMenuEl.className = 'cq-connect-menu reference-inset-menu';
  referenceInsetMenuEl.setAttribute('role', 'listbox');
  // 비율(종류)별로 묶어 보인다(사용자 지정 2026-10-10). 묶음 · 금액은 서버가 실어 보낸다 - 옛 백엔드면 한 묶음이다.
  const groups = Array.isArray(referenceInsetState.size_groups) && referenceInsetState.size_groups.length
    ? referenceInsetState.size_groups : [{label: '', sizes}];
  const costs = referenceInsetState.canvas_costs || {};
  referenceInsetMenuEl.innerHTML = '<div class="cq-connect-menu-head">인셋 해상도</div>'
    + groups.map(group => (group.label
      ? `<div class="reference-inset-menu-kind">${escHtml(group.label)}</div>` : '')
      + (Array.isArray(group.sizes) ? group.sizes : []).map(pair => {
        const w = Number(pair[0]) || 0;
        const h = Number(pair[1]) || 0;
        const on = `${w}x${h}` === current;
        const price = Number(costs[`${w}x${h}`]) || 0;
        return `<button type="button" class="cq-connect-item${on ? ' is-on' : ''}" role="option"
                aria-selected="${on ? 'true' : 'false'}" data-inset-w="${w}" data-inset-h="${h}"
                ><b>${w} x ${h}</b>${price > 0
                  ? '<span class="reference-inset-menu-cost">Anlas 소모</span>' : ''}</button>`;
      }).join('')).join('');
  document.body.appendChild(referenceInsetMenuEl);
  button.setAttribute('aria-expanded', 'true');

  const rect = button.getBoundingClientRect();
  const margin = 6;
  const mw = referenceInsetMenuEl.offsetWidth;
  const mh = referenceInsetMenuEl.offsetHeight;
  const left = Math.max(margin, Math.min(rect.left, window.innerWidth - mw - margin));
  let top = rect.bottom + 4;
  if (top + mh > window.innerHeight - margin) top = Math.max(margin, rect.top - mh - 4);
  referenceInsetMenuEl.style.left = `${Math.round(left)}px`;
  referenceInsetMenuEl.style.top = `${Math.round(top)}px`;

  referenceInsetMenuEl.addEventListener('click', async event => {
    const pick = event.target.closest('[data-inset-w]');
    if (!pick) return;
    const w = Number(pick.dataset.insetW);
    const h = Number(pick.dataset.insetH);
    closeReferenceInsetMenu();
    if (`${w}x${h}` === current) return;
    try {
      const response = await fetch('/api/character-asset/inset/canvas', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({width: w, height: h}),
      });
      let bodyLost = false;
      const data = await response.json().catch(() => { bodyLost = true; return null; });
      if (response.ok && bodyLost) throw new Error('response body lost');      // 아래: 결과를 모른다
      if (!response.ok || !data || data.error) {
        showToast(`인셋 해상도를 바꾸지 못했습니다: ${data?.error || response.status}`, 'error');
        return;
      }
      setReferenceInsetBadge(data);
      showToast(`인셋 해상도 ${w} x ${h}`, 'success');
    } catch (error) {
      // 답을 못 받았다(끊김 · 본문 유실) - 서버는 **바꿨을 수 있다**. '못 바꿨다' 고 단정하고 옛 해상도 · 옛 금액을
      // 두면, 유료 캔버스로 바뀌었는데 화면은 무료로 남는다(Codex 리뷰 5차). 서버 상태를 다시 받아 맞춘다.
      showToast('인셋 해상도의 답을 받지 못했습니다 - 서버 상태로 다시 맞춥니다', 'warning');
      refreshReferenceInsetState({followUp: true});
    }
  });

  referenceInsetMenuDismiss = event => {
    if (event.type === 'keydown' && event.key !== 'Escape') return;
    if (event.type === 'mousedown' && referenceInsetMenuEl?.contains(event.target)) return;
    if (event.type === 'mousedown' && button.contains(event.target)) return;
    closeReferenceInsetMenu();
  };
  document.addEventListener('mousedown', referenceInsetMenuDismiss, true);
  document.addEventListener('keydown', referenceInsetMenuDismiss, true);
  window.addEventListener('resize', referenceInsetMenuDismiss, true);
}
const studioTabReady = import('./js/features/studioTab.mjs?v=20260825-dialogue2')
  .then(({createStudioTabController}) => {
    studioTabControl = createStudioTabController({
      document,
      localStorage,
      WebSocket,
      getWs: () => ws,
      // Studio 는 이 값이 false 인 순간 다음 프레임을 쏜다 - 큐에 사람 장이 남았으면
      // 기다린다(안 그러면 뒤에 선 사람 그림이 Studio 프레임 결과로 붙는다).
      getGenerating: () => busyForLoops(),
      promptEdit,
      negEdit,
      getResolutionOptions: () => Array.from(paramEls.resolution?.options || [])
        .map(option => option.value || option.textContent || '')
        .filter(Boolean),
      getCurrentResolution: () => paramEls.resolution?.value || qResolution?.value || '',
      getCurrentCfgScale: () => paramEls.cfg_scale?.value || '',
      isCfgScaleLocked: () => isComfyUiFreeWorkflowActive(),
      setParam,
      setPromptFields: (p, n) => applyPromptFields(p, n, {authored: true}),
      generate: requestGenerate,
      showToast,
      escHtml,
      confirmDialog: showConfirmDialog,
    });
    studioTabControl.init();
  })
  .catch(error => {
    console.error('Failed to initialize Studio tab module', error);
  });
// Ctrl+F 한 칸 검색. 복사하거나 이벤트 맵으로 검색 조건을 전달한다. 프롬프트에 자동 삽입하지 않는다.
import('./js/features/fastSearch.mjs?v=20260928-review2')
  .then(({initFastSearch}) => { window.fastSearch = initFastSearch({openTagSearch: openTagSearchAll, searchEventMap: async item => {
    try {
      if (!window.eventMap) throw new Error("이벤트 맵을 아직 불러오지 못했습니다.");
      await window.eventMap.searchCombination(item);
    } catch (error) { showToast(error.message || "이벤트 맵 검색에 실패했습니다."); }
  }}); })
  .catch(error => console.error('Failed to initialize Fast Search', error));
// Ctrl+E 이벤트 맵. 핀을 쌓아 함께 달린 태그를 따라간다. **삽입과 복사 둘 다** 한다 -
// Fast Search 와 계약이 다르다(사용자 지시 2026-09-11). 삽입은 Tag Search 와 같은 커서 삽입.
import('./js/features/eventMapPanel.mjs?v=20261213-audit')
  .then(({initEventMap}) => {
    window.eventMap = initEventMap({
      // 색인을 받고 나면 Draft 의 '색인 없음' 을 새로 묻는다(알약 툴팁 · 켜기).
      onMapReady: () => { if (window.draftMode?.isAvailable?.() === false) void window.draftMode.reload(); },
      insertTag: text => insertTagIntoPrompt(text),
      insertAtCursor: text => insertTagAtLastPromptCursor(text),
      showToast,
      getPromptText: () => (promptEdit ? promptEdit.value : ''),
      // [적용+생성]: 적용된 프롬프트가 칸에 들어온 뒤 **Generate 버튼과 같은 길**로 낸다.
      generateNow: () => generateAction(),
      onRandomLinkChange: () => { updateGenerateButtonMode(); window.eventStaging?.paint?.(); },
      // S 창(스테이징 · 저장된 조합 - 사용자 지시 2026-10-14). 이벤트 맵 [⋯] 의 '스테이징에 넣기' · '저장된 조합'.
      onStage: selection => window.eventStaging?.stage?.(selection),
      onOpenSaved: () => window.eventStaging?.show?.('saved'),
      onLibraryChange: () => window.eventStaging?.refreshCounts?.(),
      isStaged: selection => Boolean(window.eventStaging?.isStaged?.(selection)),
      stagedKind: selection => window.eventStaging?.stagedKind?.(selection) || '',
      // [스테이징] 옆 숫자 단추 = 스테이징 수 · 누르면 S 창의 스테이징 탭(S 단추를 숨겨도 여기서 연다).
      getStagedCount: () => window.eventStaging?.stagedCount?.() || 0,
      getStagedTotal: () => window.eventStaging?.stagedTotal?.() || 0,
      onOpenStaging: () => window.eventStaging?.show?.('stage'),
      // [PE설정] = 메인 프롬프트의 `/pe` **그 목록**을 연다. 베껴 그리지 않는다 -
      // ON/OFF 상태가 두 곳이 되면 반드시 어긋난다.
      openPeSlash: () => tagAssist?.openSlashCommandByName?.('pe', promptEdit) || false,
      // 압축 중 막의 PE 특징 제거 칸 - Quick Filter 이벤트 압축 창과 같은 길(지금 프리셋에도 들어간다).
      setPeOption: (key, checked) => setPromptEngineeringOption(key, checked),
      // 영구 제외는 Search 의 붉은 줄과 같은 글이다. 이벤트 맵이 저장하면 Search 칸도 같은 글로 바꿔 둔다 -
      // 안 그러면 Search 가 다음 저장 때 옛 글을 다시 써 넣는다(칸의 값을 통째로 보낸다). input 이벤트는
      // 칸 높이 · [영구 제외 · n] 단추만 고친다(저장하지 않는다).
      onPermanentExcludeChange: text => {
        syncPermanentExcludeField(text);
        if (window.draftMode?.isActive?.()) void window.draftMode.reload();   // Draft 의 남은 게시물 · [제외 : N] 도 새 글로
      },
    });
  })
  .catch(error => console.error('Failed to initialize Event Map', error));
// S · 조합 - 스테이징(동결한 이벤트 맵 조합의 랜덤 풀)과 저장된 조합. 왼쪽 가장자리 E · A 아래의 [S] 단추.
import('./js/features/eventMapStaging.mjs?v=20261113-persons')
  .then(({initEventMapStaging}) => {
    window.eventStaging = initEventMapStaging({
      showToast,
      getPromptText: () => (promptEdit ? promptEdit.value : ''),
      generateNow: () => generateAction(),
      // 프리셋 바꾸기의 세 갈래(저장하고 · 저장하지 않고 · 취소) = choices · 프리셋 이름 = 입력 창(사용자 지시 2026-10-31)
      confirmDialog: (message, options) => showConfirmDialog(message, options),
      promptDialog: (message, options) => showPromptDialog(message, options),
      isTabHidden: () => getOptionChecked('hide_staging_button'),
    });
  })
  .catch(error => console.error('Failed to initialize Staging', error));
/** 서버의 영구 제외 글을 Search 칸에 맞춰 넣는다(칸 높이 · [영구 제외 · n] 단추만 고치는 input - 저장하지 않는다).
 *  Draft 영구 제외 창은 청할 때의 칸 글과 건넬 때의 칸 글을 견줘, 그 사이 어느 길로든 바뀌었으면 건네지 않는다
 *  (Codex 리뷰 2026-11-13 6~8차 - 사용자 타자 · 자동완성 · 이벤트 맵 창 · Search 서버 상태 갱신을 한 번에 지킨다). */
function syncPermanentExcludeField(text) {
  const field = document.getElementById('searchExcludePermanent');
  if (!field || field.value === text) return;
  field.value = text;
  field.dispatchEvent(new Event('input', { bubbles: true }));
}
// Draft Mode(사용자 구상 2026-11-07) - 투명 BG 옆 [Draft]. 메인 칸을 포함 · 제외 · Extra 칩 판으로 바꾼다. 상태 · 셈 · 뽑기는
// 서버(/api/event-map/draft*)가 하고, 판은 서버가 보낸 스냅숏을 그린다. 메인 칸 글은 서버가 확정한 글로 늘 맞춘다(재검수 C3).
import('./js/features/draftMode.mjs?v=20261213-audit')
  .then(({initDraftMode}) => {
    window.draftMode = initDraftMode({
      host: promptEdit ? promptEdit.closest('.prompt-highlight-wrap') : null,
      pill: document.getElementById('draftPill'),
      escHtml,
      showToast,
      getPeField: key => peFieldText(key),
      setPeField: (key, text, seenPreset) => {
        if (!slashPeSetField(key, text, seenPreset)) throw new Error('WS 연결이 끊겨 있습니다');
      },
      getPePreset: () => slashPeState().preset || '',
      bindTagAssist: (textarea, options) => bindTagAssist(textarea, options),
      dismissTagAssist: textarea => !!tagAssist?.dismissFor?.(textarea),
      attachHighlight: (textarea, overlay) => attachPromptHighlight(textarea, overlay, {palette: 'pe'}),
      isAutocompleteEnabled: () => tagAutocompleteEnabled(),
      // 인페인트 세션이 입력창을 쥐고 있으면 쓰지 않는다 - 세션을 닫을 때 원본(promptBeforeInpaint)이 돌아온다.
      applyServerPrompt: (prompt, source) => { if (!inpaintOwnsPromptBox()) updatePromptOnly({prompt, source, draftSnapshot: true}); },
      // 안 보낸 편집이 있으면 지금 보내고 그 글을 enter 에 싣는다 - WS 와 HTTP 는 순서가 보장되지 않는다(DRAFT_MODE_API.md).
      takePendingPrompt: () => {
        if (!promptSendTimer && !_localPromptDirty) return null;
        const text = promptTextForSave();
        firePendingPromptSend();
        return text;
      },
      prepareEnter: async () => draftPrepareEnter(),
      dropForeignOwners: () => draftDropForeignOwners(),
      openEventMap: () => { try { void window.eventMap?.show?.(); } catch (_) {} },
      openStaging: () => window.eventStaging?.show?.('stage'),
      onActiveChange: () => { updateGenerateButtonMode(); window.eventStaging?.paint?.(); },
      // Draft 의 영구 제외 창이 저장했다 - Search 칸도 같은 글로(이벤트 맵 창과 같은 이유: 안 그러면 Search 가 옛 글을 다시 쓴다)
      onPermanentExcludeChange: text => syncPermanentExcludeField(text),
      permanentExcludeFieldText: () => document.getElementById('searchExcludePermanent')?.value ?? null,
    });
  })
  .catch(error => console.error('Failed to initialize Draft Mode', error));

/** Draft 를 켜기 전 - 겹치는 기능(D24)을 끄거나 막는다. Interactive 는 기존 끄기(원문 복원)를 쓴다. */
async function draftPrepareEnter() {
  if (virtualCharacterSession() || inpaintOwnsPromptBox()) {
    return {ok: false, message: '인페인트 세션을 닫은 뒤 Draft 를 켜세요'};
  }
  if (document.body.classList.contains('assets-v5-mode')) {
    return {ok: false, message: 'Assets 신 사양 제작 화면을 닫은 뒤 Draft 를 켜세요'};
  }
  if (document.body.classList.contains('preset-bench-mode')) {
    return {ok: false, message: 'Presets 탭을 떠난 뒤 Draft 를 켜세요'};
  }
  if (interactivePanel?.isActive?.()) {
    interactivePanel.setActive(false);
    showToast('Draft 를 켜려고 Interactive 를 껐습니다', 'info');
  }
  return {ok: true};
}

/** 다른 창이 Draft 를 켰다(재검수 C6) - 이 탭이 쥔 Interactive 를 **원문 복원 없이** 내려놓는다(서버가 이미 보관했다). */
function draftDropForeignOwners() {
  if (interactivePanel?.isActive?.()) {
    promptBeforeInteractive = null;
    interactivePanel.setActive(false);
    showToast('다른 창에서 Draft 를 켰습니다', 'info');
  }
}
// Ctrl+O Assist - 말로 찾는 한국어 어시스트(docs/ASSIST_V2_DESIGN_2026_09_23.md). [생성] 은 가상 프롬프트로 뽑아
// 메인·캐릭터 칸을 **건드리지 않는다**(서버 /api/assist/generate). 칸에 넣는 것은 [프롬프트에 넣기] 를 눌렀을 때만 -
// 메인은 이벤트 맵 [적용] 과 같은 Random 파이프라인, 캐릭터 칸은 기존을 **비활성으로** 보내고 덧붙인다(아무것도
// 잃지 않는다 — 메타데이터 적용의 'inactive' 와 같다. Assist 는 넣을 때마다 묻지 않는다).
import('./js/features/assistPanel.mjs?v=20261001-agefix2')
  .then(({initAssist}) => {
    window.assistPanel = initAssist({
      showToast,
      getApiMode: () => currentMode || modeSelect.value,
      applyCharacters: characters => {
        if (!canApplyCharactersNow()) return false;
        return setModuleParam('character', 'bulk_characters', JSON.stringify({
          characters, characters_uc: [], existing: 'inactive',
        }));
      },
      // 결과의 메인 · 캐릭터 칸(고칠 수 있다)에 메인 프롬프트와 같은 자동완성(09-26)
      bindTagAssist: (textarea, options) => bindTagAssist(textarea, options),
      // [현재 모델 : …] 으로 모델 바꾸기 — 설정 창(API 설정 › AI 모델)과 같은 저장 길(부분 저장 — 서버가 디스크 값에 합친다)
      saveLlmSettings: patch => setModuleParam('prompt_engineering', 'boost_v2_settings', JSON.stringify(patch)),
    });
  })
  .catch(error => console.error('Failed to initialize Assist', error));
const customSelectsReady = import('./js/features/customSelects.mjs?v=20261207-eyesync')
  .then(({createCustomSelectController}) => {
    customSelectsControl = createCustomSelectController({
      document,
      window,
      showToast,
      fetchFn: window.fetch.bind(window),
      useNativeClipboardFallback: () => canUseHostClipboardBridge,
    });
    customSelectsControl.start();
  })
  .catch(error => {
    console.error('Failed to initialize custom select module', error);
  });
const resultInfoResizerReady = import('./js/features/resultInfoResizer.mjs?v=20260829-mark0')
  .then(({createResultInfoResizer}) => {
    resultInfoResizer = createResultInfoResizer({
      document,
      window,
      localStorage,
    });
  })
  .catch(error => {
    console.error('Failed to initialize result info resizer module', error);
  });
const resultHistoryReady = import('./js/features/resultHistory.mjs?v=20261223-shown2')
  .then(({createResultHistoryController}) => {
    resultHistory = createResultHistoryController({
      document,
      window,
      localStorage,
      fetch: window.fetch.bind(window),
      preview,
      emptyMsg,
      resultInfoContent,
      escHtml,
      showToast,
      confirmDialog: showConfirmDialog,
      renderPromptInfoHtml,
      onPromptInfoTagLookup: lookupPromptInfoTag,
      onDiskImageSelected: onResultHistorySelectionChanged,
      // 고른 그림을 지워 화면이 비면 [Inpaint] 를 다시 잰다 - 켜진 채 남지 않게(Codex 리뷰 2026-12-16).
      onPreviewCleared: () => updateNaiDirectorButton(),
      // 뷰어 설정 판의 '저장 경로' 줄. 값을 복제하지 않고 원래 판의 것을 읽어
      // 보여 주기만 하고, 누르면 그 판을 연다 — 두 벌이 되면 반드시 어긋난다.
      openSaveDirectory: () => openSaveDirectoryPanel(),
      getSaveDirectory: () => saveDirectoryPanel?.getState()?.current_save_directory || '',
      requestSaveDirectory: () => requestModuleState('save_directory'),
      openQuicksaveSettings: () => openModule('auto_save', {forceOpen: true}),
      // 미저장 이미지는 지우면 휴지통에도 안 남는다 — 확인 창을 건너뛸지
      // 말지가 이 값에 걸린다. 상태가 아직 없으면 -1(모름)로 넘긴다.
      clearAllHistory: () => clearResultHistory(),
      // 인페인트 편집 화면에서는 Del 이 레이어의 것이다(히스토리의 그림을 지우지 않는다). 세션 중의
      // 히스토리 삭제는 '묻지 않기' 를 켜 놨어도 반드시 묻는다(사용자 지정 2026-10-05).
      deleteKeyGuard: () => inpaintCanvasControl?.handleDeleteKey?.() === true,
      mustConfirmDelete: () => inpaintCanvasControl?.isSessionActive?.() === true,
      getUnsavedCount: () => {
        const n = autoSavePanel?.getState()?.unsaved_history_count;
        return Number.isFinite(Number(n)) ? Number(n) : -1;
      },
    });
  })
  .catch(error => {
    console.error('Failed to initialize result history module', error);
  });
const resultEnhanceReady = import('./js/features/resultEnhance.mjs?v=20261213-audit')
  .then(({createResultEnhanceController}) => {
    resultEnhance = createResultEnhanceController({
      document,
      window,
      WebSocket,
      getWs: () => ws,
      getMode: () => currentMode,
      showToast,
      getWebUiHiresSettings: () => getWebUiResultEnhanceSettings(),
      setWebUiHiresSetting: (key, value) => setWebUiResultEnhanceSetting(key, value),
      getWebUiHiresUpscalerOptions: () => getWebUiResultEnhanceUpscalerOptions(),
      getDisplayedSourcePath: () => (preview?.dataset?.source === 'current' ? String(preview.dataset.path || '') : ''),
    });
    if (pendingResultEnhanceConfig) resultEnhance.setConfig(pendingResultEnhanceConfig);
  })
  .catch(error => {
    console.error('Failed to initialize result enhance module', error);
  });
function callResultImageAction(methodName, ...args) {
  const actions = resultImageActions;
  const method = actions ? actions[methodName] : null;
  if (typeof method !== 'function') {
    showToast('Image actions are not ready', 'error');
    return undefined;
  }
  return method(...args);
}

const resultImageActionsReady = import('./js/features/resultImageActions.mjs?v=20261216-dockdrag')
  .then(({createResultImageActions}) => {
    resultImageActions = createResultImageActions({
      document,
      window,
      fetch: window.fetch.bind(window),
      showToast,
      getMode: () => currentMode || modeSelect.value || 'NAI',
      getWs: () => ws,
      getLatestResultBlob: () => latestResultBlob,
      useNativeClipboard: () => canUseHostClipboardBridge,
      getInpaintResize1mp: () => inpaintForce1mp(),
      getPreviewImageUrl: () => (
        preview && preview.classList.contains('show') ? (preview.getAttribute('src') || '') : ''
      ),
      getMetadataViewer: () => metadataViewer,
      getQueuePanel: () => queuePanel,
      discardPendingModuleEdit,
      // ⚠️ 새 그림을 열기 전에 디바운스된 편집을 **버리면 안 된다** - 백엔드가
      //    "작업 중" 을 모른 채 덮어써서 사용자가 방금 친 글이 조용히 사라진다
      //    (Codex HIGH 2026-08-28). 옛 세션으로 **먼저 보내고** 연다.
      flushPendingModuleEdit,
      openModule,
      openImg2ImgSessionSurface,
      onCanvasSession: () => inpaintCanvasControl?.revealForSession?.(),
      onCanvasSessionPending: () => armImg2ImgSurface(),
      // ⚠️ 같은 세션을 WS 로 이미 받았으면 넣지 않는다. 순번은 열기 · 닫기에만 오르므로, 그 뒤에 받은 마스크 ·
      //    프롬프트 편집이 늦게 온 이 첫 응답에 덮여 되돌아간다(Codex 리뷰 2026-11-14).
      applyModuleState: state => {
        const cached = moduleStateCache.get('img2img');
        if (cached && Number(cached.session_revision) >= Number(state?.session_revision)) return;
        onModuleState(state);
      },
      onLoadPrompt,
      applyMetadataSettings,
      switchRightTab,
      onPendingChange: () => updateNaiDirectorButton(),
    });
    resultImageActions.bindDragSource();
  })
  .catch(error => {
    console.error('Failed to initialize result image actions module', error);
  });
const metadataViewerReady = import('./js/features/metadataViewer.mjs?v=20261213-audit')
  .then(({createMetadataViewer}) => {
    metadataViewer = createMetadataViewer({
      document,
      fetch,
      escHtml,
      showToast,
      onApplyPrompt: applyMetadataPrompt,
      onApplySettings: applyMetadataSettings,
      onApplyCharacterSettings: applyMetadataCharacterSettings,
      onApplyCharacters: payload => applyMetadataCharacters(payload, {withSettings: false}),
      onSendImg2Img: payload => callResultImageAction('requestMetadataImageAction', payload, 'img2img'),
      onRestoreVibeTransfer: applyMetadataVibeTransfer,
      canUseDesktopImg2Img,
      // 다른 모드 · 모드 불명 그림의 불러오기 단추를 막는다(11-23).
      getGenerationMode: currentGenerationMode,
      getCurrentImageUrl: () => (
        preview && preview.classList.contains('show') ? (preview.getAttribute('src') || '') : ''
      ),
    });
  })
  .catch(error => {
    console.error('Failed to initialize metadata viewer module', error);
  });
// ── Image Tagger (WD14, 원격) ────────────────────────────────────────────
// DETECTED IMAGE 팝업의 [태그 분석] 이 여기로 온다. 보내는 즉시 그 창은 닫히고
// (팝업이 스스로 닫는다) 여기서는 토스트로만 알린 뒤 기다린다 - 응답이 4초쯤
// 걸리므로 화면을 붙들면 멈춘 것처럼 보인다(사용자 지정).
//
// ⚠️ 큐(2초 간격·취소)는 **패널이 들고 있다.** 여기서는 이미지 하나를 밀어 넣을
//    뿐이다 - 큐를 양쪽에 두면 어느 쪽이 진짜인지 알 수 없게 된다.
let imageTaggerSpaceUrl = '';
async function loadImageTaggerInfo() {
  if (imageTaggerNotice) return true;
  try {
    const info = await fetch('/api/tagger/info');
    if (info.ok) {
      const data = await info.json();
      imageTaggerNotice = data.external_notice || '';
      imageTaggerSpaceUrl = data.space_url || '';
    }
  } catch (error) { /* 아래에서 걸러낸다 */ }
  return !!imageTaggerNotice;
}
async function analyzeImageForTagger(blob) {
  const response = await fetch('/api/tagger/analyze', {
    method: 'POST',
    headers: {'Content-Type': blob.type || 'image/png'},
    body: blob,
  });
  const data = await response.json().catch(() => null);
  if (!response.ok || !data || data.ok !== true) {
    throw new Error((data && data.error) || `태그 분석 실패 (HTTP ${response.status})`);
  }
  return data;
}
async function runImageTagger(payload) {
  // ⚠️ 어느 갈래로 나가든 팝업이 넘겨준 objectURL 을 놓아야 한다. 예전에는 아래
  //    이른 return 들이 `try/finally` 앞에 있어서 그 경로에서만 blob 이 남았다
  //    (Codex CONCERN - 주석은 "여기서 놓는다" 인데 실제로는 안 놓았다).
  const release = () => {
    try { if (payload && typeof payload.revokeImageUrl === 'function') payload.revokeImageUrl(); }
    catch (e) { /* 무해 */ }
  };
  const blob = payload && payload.blob;
  if (!blob) { showToast('이미지를 읽지 못했습니다.', 'error'); release(); return; }
  // ⚠️ 출처 표시를 못 받았으면 **보내지 않는다.** 어디로 가는지 안 보이는 채로
  //    이미지를 내보내지 않는다(사용자 결정: 링크로 명시).
  if (!(await loadImageTaggerInfo())) {
    showToast('태거 안내를 불러오지 못해 분석을 멈췄습니다.', 'error');
    release();
    return;
  }
  showToast('태그 분석 중… 외부 서버 응답을 기다립니다(보통 4초).', 'info');
  try {
    await imageTaggerPanelReady;
    if (!imageTaggerPanel) { showToast('결과 창을 불러오지 못했습니다.', 'error'); return; }
    imageTaggerPanel.push(blob, payload.label || '이미지',
      {externalNotice: imageTaggerNotice, url: imageTaggerSpaceUrl});
  } finally {
    // 팝업이 close({releaseImageUrl:false}) 로 넘겨준 objectURL 을 여기서 놓는다.
    // 패널은 자기 몫의 objectURL 을 따로 만든다.
    release();
  }
}
const imageTaggerPanelReady = import('./js/features/imageTaggerPanel.mjs?v=20260831-lower1')
  .then(({createImageTaggerResultPanel}) => {
    imageTaggerPanel = createImageTaggerResultPanel({
      document,
      window,
      escHtml,
      showToast,
      analyze: analyzeImageForTagger,
      onInsertMain: text => insertTagIntoPrompt(text),
      onInsertCharacter: (index, text) => {
        const list = characterPanel ? characterPanel.getCharacters() : [];
        const current = String(list[index] && list[index].prompt || '');
        const merged = current.trim() ? `${current.replace(/,\s*$/, '')}, ${text}` : text;
        // 사용자가 그 칸에 직접 친 것과 **같은 경로**로 보낸다.
        onModTextEdit('character', `char_prompt_${index}`, merged, undefined,
          String(list[index] && list[index].slot_uuid || ''));
        return true;
      },
      // ⚠️ `characterPanel` 은 그 모듈을 **한 번도 열지 않으면 비어 있다** - 그래서
      //    태거의 대상 칸이 영원히 '캐릭터 없음' 이었다(사용자 지적 2026-08-31).
      //    화면이 늘 들고 있는 모듈 상태 캐시를 쓴다(Result 안 CHARACTER 칸과 같은 원).
      getCharacters: () => {
        const cached = moduleStateCache.get('character');
        const rows = (cached && Array.isArray(cached.characters)) ? cached.characters : null;
        if (rows && rows.length) return rows;
        return characterPanel ? characterPanel.getCharacters() : [];
      },
    });
  })
  .catch(error => {
    console.error('Failed to initialize Image Tagger result panel', error);
  });
// ── 캐릭터 에셋 액자 맞추기 ───────────────────────────────────────────────
// 캐릭터 에셋은 **세로 스탠딩**을 기대한다. 가로 결과를 그대로 저장하면 오작동한다
// (사용자 제보 2026-08-31). 저장 전에 이 크기로 고정된 캔버스에서 먼저 맞춘다.
const CHARACTER_ASSET_FRAME = '704 x 1344';
// 액자를 맞추는 동안 어느 이미지를 저장하려던 것인지 기억해 둔다(취소하면 버린다).
let characterAssetFramePending = null;
// '생성 후 저장' 을 눌렀는가 - 다음 결과 한 장만 저장 대기로 올린다.
let characterAssetAwaitGenerated = false;
async function stageCharacterAssetThroughFrame(pinnedPath, context) {
  // 뷰어 경로에서 바이트를 가져온다(`__history_item__/…` 도 이 라우트가 푼다).
  let blob = null;
  try {
    const image = await fetch('/api/viewer/image/' + encodeURI(pinnedPath));
    if (image.ok) blob = await image.blob();
  } catch (error) { /* 아래에서 걸러낸다 */ }
  if (!blob) { showToast('이미지를 읽지 못했습니다.', 'error'); return; }
  characterAssetFramePending = {path: pinnedPath, label: String(context?.label || pinnedPath)};
  const query = new URLSearchParams({
    label: characterAssetFramePending.label,
    canvas: CHARACTER_ASSET_FRAME,
    purpose: 'character_asset',
  });
  try {
    const response = await fetch(`/api/image-action/inpaint?${query}`, {
      method: 'POST',
      headers: {'Content-Type': blob.type || 'image/png'},
      body: blob,
    });
    const data = await response.json().catch(() => null);
    if (!response.ok || !data || data.ok !== true) {
      characterAssetFramePending = null;
      showToast((data && data.error) || `액자를 열지 못했습니다 (HTTP ${response.status})`, 'error');
      return;
    }
    if (data.state) onModuleState(data.state);
    showToast(`${CHARACTER_ASSET_FRAME} 액자에 맞춘 뒤 저장하세요.`, 'info');
  } catch (error) {
    characterAssetFramePending = null;
    showToast(`액자를 열지 못했습니다: ${error}`, 'error');
  }
}

/** 액자에 맞춘 합성본을 그대로 에셋 저장 대기로 넘긴다(생성 없음 = 0 Anlas). */
async function stageFramedCharacterAsset() {
  if (!characterAssetControl) { showToast('Character Asset tab is not ready', 'error'); return; }
  // ⚠️ **지금 굽는다.** 아래에서 세션을 닫는데, 닫기는 `img2img_session` 을 통째로
  //    지운다 - 저장을 누르는 시점에 합성하려 들면 합성할 것이 없다.
  let baked = null;
  try {
    const response = await fetch('/api/character-asset/stage-canvas', {method: 'POST'});
    baked = await response.json().catch(() => null);
    if (!response.ok || !baked || baked.ok !== true) {
      showToast((baked && baked.error) || '액자를 저장하지 못했습니다.', 'error');
      return;   // ⚠️ 실패하면 세션을 **닫지 않는다** - 다시 시도할 수 있어야 한다.
    }
  } catch (error) {
    showToast(`액자를 저장하지 못했습니다: ${error}`, 'error');
    return;
  }
  const label = characterAssetFramePending?.label || 'framed';
  characterAssetControl.stageSource({kind: 'canvas'}, `${label} (${CHARACTER_ASSET_FRAME})`);
  characterAssetFramePending = null;
  // 액자는 할 일이 끝났다 - 세션을 닫는다(사용자 지정 2026-08-31). 열어 두면
  // Assets 탭으로 넘어간 뒤에도 캔버스가 결과 화면을 덮고 있어 "이건 왜 안
  // 없어지지" 가 된다.
  img2imgPanel?.close?.();
  switchRightTab('charAssets');
}


const imageActionPopupReady = import('./js/features/imageActionPopup.mjs?v=20260831-tagger')
  .then(({createImageActionPopup}) => {
    imageActionPopup = createImageActionPopup({
      document,
      window,
      escHtml,
      showToast,
      getMode: () => currentMode || modeSelect.value || 'NAI',
      canUseDesktopImg2Img,
      onImg2Img: payload => callResultImageAction('requestPopupImageAction', payload, 'img2img'),
      onInpaint: payload => callResultImageAction('requestPopupImageAction', payload, 'inpaint'),
      onDanbooru: payload => callResultImageAction('requestPopupImageAction', payload, 'danbooru'),
      onVibeTransfer: payload => callResultImageAction('requestPopupImageAction', payload, 'vibe'),
      onInsertHistory: payload => callResultImageAction('insertExternalToHistory', payload),
      onTagger: payload => { runImageTagger(payload); return true; },
      onMetadata: payload => {
        // 모바일은 메타데이터 탭이 없다 — 보이지 않는 곳에 로드하고 Result로
        // 강제되는 침묵 동작 대신 명시적으로 안내한다.
        if (!isDetachedShell && !isPC.matches) {
          showToast('모바일에서는 메타데이터 탭을 지원하지 않습니다. PC 화면에서 확인하세요.', 'info');
          return;
        }
        if (!metadataViewer || typeof metadataViewer.displayPayload !== 'function') {
          showToast('Metadata viewer is not ready', 'error');
          return;
        }
        metadataViewer.displayPayload(payload.metadataPayload, {
          label: payload.label,
          blob: payload.blob,
          imageUrl: payload.imageUrl,
          revokeImageUrl: payload.revokeImageUrl,
        });
        switchRightTab('pngInfo', {skipMetadataRefresh: true});
        return true;
      },
    });
    imageActionPopup.bind();
  })
  .catch(error => {
    console.error('Failed to initialize image action popup module', error);
  });
const resultImageInputReady = import('./js/features/resultImageInput.mjs?v=20261216-drop48')
  .then(({createResultImageInput}) => {
    resultImageInput = createResultImageInput({
      document,
      window,
      fetch,
      showImageActionPopup: payload => {
        if (imageActionPopup) imageActionPopup.open(payload);
        else showToast('Image action popup is not ready', 'error');
      },
      showToast,
      onInternalDrop: info => callResultImageAction('handleInternalImageDrop', info) || false,
      // 인페인트 캔버스가 열려 있으면 붙여넣은 이미지는 새 레이어로 간다(사용자 지정 2026-10-03).
      // 세션이 없으면 false 가 돌아와 예전처럼 이미지 동작 팝업이 뜬다.
      // ⚠️ 레퍼런스 인셋 창은 여기에 물리지 않는다 - 창이 떠 있는 동안 Ctrl+V 를 가로채던 것은 회수했다
      //    (사용자 결정 2026-10-10). 그 창은 자기 [붙여넣기] 단추로만 받는다.
      onPasteImageBlob: (blob, label) => inpaintCanvasControl?.acceptPastedImage?.(blob, label) === true,
    });
    resultImageInput.bind();
  })
  .catch(error => {
    console.error('Failed to initialize result image input module', error);
  });
const queuePanelReady = import('./js/features/queuePanel.mjs?v=20261110-qstop')
  .then(({createQueuePanelController}) => {
    queuePanel = createQueuePanelController({
      document,
      fetch,
      localStorage,
      showToast,
      escHtml,
    });
    queuePanel.init();
  })
  .catch(error => {
    console.error('Failed to initialize queue panel module', error);
  });
// 공용 다운로드 띠(사용자 지시 2026-10-22) - 이 띠는 보이기와 [재시도]만. 캐릭터 확장 팩은 화면이 뜬 뒤 아래에서 한 번 요청한다.
let downloadDock = null;
import('./js/features/downloadDock.mjs?v=20261022-dock1')
  .then(({createDownloadDock}) => {
    downloadDock = createDownloadDock({
      document, fetch, escHtml, showToast,
      // 캐릭터 확장 팩을 다 받았다 - 열려 있는 Characters 목록이 이니셜 타일 대신 그림을 청하게 다시 읽는다.
      // 캐릭터 확장 팩을 다 받았다 - 열려 있는 Characters 탭 · Find · Characters 창이 이니셜 타일 대신 그림을 청하게 다시 읽는다
      // (사용자 제보 2026-10-22: 받기 전에 읽어 둔 Find 목록이 그대로였다).
      onDone: key => {
        if (key !== 'character_pack') return;
        characterViewerControl?.reload?.();
        try {
          window.dispatchEvent(new CustomEvent('naia:character-pack-ready'));
          window.dispatchEvent(new CustomEvent('naia:character-thumb-changed', {detail: {pack: true}}));
        } catch (_) {}
      },
    });
    // 캐릭터 확장 팩은 앱이 다 뜬 **뒤에** 받는다(사용자 지시 2026-10-22 - 시작 경로에서 받으면 initialize 가 막혔다).
    // 한 번만 부른다 - 서버도 프로세스당 한 번만 시작하고, 이미 있으면 아무것도 안 한다.
    setTimeout(() => {
      fetch('/api/install-manager/character-pack/auto-start', {method: 'POST'})
        .then(() => downloadDock?.refresh?.())
        .catch(() => {});
    }, 15000);
  })
  .catch(error => console.error('Failed to initialize download dock module', error));
// Tools & Assistants 줄의 더보기(⋯)(사용자 지정 2026-12-13) - 줄이 모자랄 때만 넘치는 칩을 메뉴로 옮긴다.
import('./js/features/assistantsOverflow.mjs?v=20261213-more')
  .then(({createAssistantsOverflow}) => createAssistantsOverflow({document, window}))
  .catch(error => console.error('Failed to initialize assistants overflow module', error));
// 모바일 전체화면(사용자 지시 2026-10-30) - 히스토리 머리줄의 ⛶. 랜덤 · 생성 · 자동은 진짜 단추의 거울이다.
import('./js/features/mobileFullscreen.mjs?v=20261030-mfs4')
  .then(({createMobileFullscreen}) => createMobileFullscreen({document, window}))
  .catch(error => console.error('Failed to initialize mobile fullscreen module', error));
// 히스토리 '레퍼런스 정보' 창 - 처음 열 때 읽는다(우클릭 메뉴가 부른다 · 사용자 2026-11-25)
let refHistoryWindowReady = null;
function openRefHistoryWindow(generationParams) {
  refHistoryWindowReady ||= import('./js/features/refHistoryWindow.mjs?v=20261125-refhist')
    .then(({createRefHistoryWindow}) => createRefHistoryWindow({
      document, window, escHtml,
      loadDraggablePanel: () => import('./js/features/draggablePanel.mjs?v=20260926-childalign'),
      // [Reference] = REFERENCE 창(Char Ref 탭) · 줄의 [보관함] = 그 그림을 찾아서
      openReference: find => refVibeWindowReady.then(() => refVibeWindow?.show({tab: 'cr', find})),
    }));
  refHistoryWindowReady.then(win => win.open(generationParams))
    .catch(error => { console.error('Failed to open reference info', error); showToast('레퍼런스 정보를 열지 못했습니다', 'error'); });
}
const resultContextMenuReady = import('./js/features/resultContextMenu.mjs?v=20261214-wcpin')
  .then(({createResultContextMenu}) => {
    resultContextMenu = createResultContextMenu({
      document,
      window,
      fetch,
      showToast,
      escHtml,
      // 모바일(비분리창)은 우측 탭이 없으므로 '탭에서 보기' 항목을 숨긴다.
      canUseTabView: () => isDetachedShell || isPC.matches,
      getMode: () => currentMode || modeSelect.value || 'NAI',
      getCurrentSavedPath: () => resultHistory ? resultHistory.latestImagePath : '',
      onPasteImage: () => {
        if (resultImageInput) resultImageInput.pasteFromClipboard();
        else showToast('Image input is not ready', 'error');
      },
      onShowMetadata: context => callResultImageAction('showMetadataInTab', context) || false,
      onShowMetadataDetached: openMetadataDetachedFromContext,
      onShowReferences: openRefHistoryWindow,
      onImageAction: (context, action) => callResultImageAction('requestContextImageAction', context, action),
      onLoadPrompt: context => callResultImageAction('loadPromptFromContext', context),
      onRerollPrompt: context => callResultImageAction('rerollPromptFromContext', context),
      onRestoreSettings: context => callResultImageAction('restoreSettingsFromContext', context),
      // '불러오기' 묶음(11-23) - 메뉴를 열 때 모드 문을 미리 보고, 누를 때 한 번 더 본다.
      onLoadFromImage: (context, kind) => loadFromImage(imageRefFromContext(context), kind, {authored: true}),
      getLoadState: context => imageLoadState(imageRefFromContext(context)),
      onOpenLocation: context => callResultImageAction('openLocationFromContext', context),
      onSaveImage: context => callResultImageAction('saveImageFromContext', context),
      onCopyImage: (context, format) => callResultImageAction('copyImageFromContext', context, format),
      onUpscaleNai: context => callResultImageAction('upscaleFromContext', context),
      onInstantOutpaint: context => callResultImageAction('outpaintFromContext', context),
      onWebUiEnhance: context => requestResultEnhanceFromContext(context),
      onGrokI2I: context => { if (grokI2iModal) grokI2iModal.open(context); },
      onGrokI2V: context => { if (grokI2vModal) grokI2vModal.open(context); },
      onDirector: context => openNaiDirector(context),
      onSetCharacterReference: context => callResultImageAction('requestContextImageAction', context, 'character_reference'),
      onSetVibeTransfer: context => callResultImageAction('requestContextImageAction', context, 'vibe'),
      onSaveSnapshot: context => openSnapshotSaveWindow(context),
      onSetPresetThumbnail: context => setResultAsPresetThumbnail(context),
      onSaveCharacterAsset: context => {
        if (!characterAssetControl) {
          showToast('Character Asset tab is not ready', 'error');
          return;
        }
        // 클릭 시점의 이미지를 안정 경로로 고정한다 - '현재 결과'는 rel_path가
        // 없으므로 히스토리 최신 항목(__history_item__/{id})으로 핀한다. 저장
        // 버튼을 누르기 전에 새 결과가 도착해도 대상이 바뀌지 않는다.
        const pinnedPath = String(context?.path || '')
          || (resultHistory ? String(resultHistory.latestImagePath || '') : '');
        if (!pinnedPath) {
          showToast('저장할 이미지를 특정할 수 없습니다', 'error');
          return;
        }
        // ⚠️ 바로 저장하지 않는다. 결과가 **가로**면 그대로 들어가 에셋이 오작동한다
        //    (사용자 제보 2026-08-31: 1152x896 을 저장했다). 먼저 704x1344 로 고정된
        //    가상 캔버스를 열어 스탠딩 이미지를 액자에 맞추게 한다.
        stageCharacterAssetThroughFrame(pinnedPath, context);
      },
      onDelete: (context, mode) => deleteResultFromContext(context, mode),
      onQueueResult: (context, options) => callResultImageAction('queueResultFromContext', context, options),
      getWildcardFreezeState: () => latestWildcardFreezeState,
      setWildcardFreezeState: state => { updateFrozenWildcardBar(state); },
      onToggleWildcardFreeze: (payload, freeze) => {
        setModuleParam('wildcard', freeze ? 'wildcard_freeze' : 'wildcard_unfreeze', JSON.stringify(payload || {}));
      },
      canUseDesktopImg2Img,
      canOpenLocalFiles: () => isLocalWebHost || isDesktopShell,
      isGrokReady: () => grokReady,  // Grok 변형/영상 항목은 로그인(proxy ready) 시에만 표시
    });
    resultContextMenu.bind();
  })
  .catch(error => {
    console.error('Failed to initialize result context menu module', error);
  });
const frozenWildcardBarReady = import('./js/features/frozenWildcardBar.mjs?v=20260705-multichar')
  .then(({createFrozenWildcardBar}) => {
    frozenWildcardBar = createFrozenWildcardBar({
      document,
      mount: document.getElementById('frozenWcBar'),
      escHtml,
      onUnfreeze: payload => setModuleParam('wildcard', 'wildcard_unfreeze', JSON.stringify(payload || {})),
      onReroll: payload => setModuleParam('wildcard', 'wildcard_reroll', JSON.stringify(payload || {})),
      onUnfreezeAll: payloads => (payloads || []).forEach(payload =>
        setModuleParam('wildcard', 'wildcard_unfreeze', JSON.stringify(payload || {}))),
    });
    frozenWildcardBar.render(latestWildcardFreezeState);
  })
  .catch(error => {
    console.error('Failed to initialize frozen wildcard bar module', error);
  });
let interactivePanel = null;
// WS 응답 라우팅. 모듈 로드 전에 도착한 메시지는 조용히 버려진다(요청한 적이 없으므로 안전).
let eventCorpusHandlers = null;
let resetEventCorpus = () => {};
let interactiveAutocomplete = null;
let interactiveAssetsPanel = null;
let interactiveScenePanel = null;
// Interactive 전용 캐릭터 레퍼런스. NAI 모듈과 상태가 독립이다.
let interactiveReferencePanel = null;
const interactiveReferenceReady = import('./js/features/interactiveReferencePanel.mjs?v=20261213-audit')
  .then(({createInteractiveReferencePanel}) => {
    interactiveReferencePanel = createInteractiveReferencePanel({
      document, escHtml, showToast,
      getInteractivePanel: () => interactivePanel,
      // 붙이거나 뗄 때마다 캐릭터 헤더의 [Reference] 배지를 맞춘다.
      onChange: () => { if (interactivePanel) interactivePanel.refreshCharReference(); },
    });
    // **만들자마자 서버 상태를 한 번 읽는다.** 백엔드는 그대로 두고 브라우저만
    // 새로고침하면 패널은 기본값(OFF·배지 0)으로 시작하는데 백엔드는 켜진 채라,
    // 화면은 꺼졌다고 하면서 레퍼런스가 유료 생성에 실린다(Codex 지적 2026-08-05).
    // 이 기능 자체가 그 어긋남을 막으려고 만든 것이라 여기서 반드시 맞춘다.
    return interactiveReferencePanel.refresh();
  })
  .catch(error => console.error('Failed to init interactive reference panel', error));
const interactivePanelReady = import('./js/features/interactivePanel.mjs?v=20261106-leftcol1')
  .then(async ({createInteractivePanel}) => {
    const {
      requestEventCorpusQuery, requestEventCorpusStatus,
      onEventCorpusStatusResult, onEventCorpusQueryResult, resetEventCorpusClient,
    } = await import('./js/features/eventCorpusClient.mjs?v=20260723-ia1');
    const {createInteractiveAutocomplete} =
      await import('./js/features/interactiveAutocomplete.mjs?v=20261213-audit');
    const {createInteractiveAssetsPanel} =
      await import('./js/features/interactiveAssetsPanel.mjs?v=20260823-thumbrev1');
    eventCorpusHandlers = {onStatus: onEventCorpusStatusResult, onQuery: onEventCorpusQueryResult};
    resetEventCorpus = resetEventCorpusClient;
    const wsSend = payload => {
      if (!ws || ws.readyState !== WebSocket.OPEN) throw Object.assign(new Error('offline'), {code: 'disconnected'});
      ws.send(JSON.stringify(payload));
    };
    interactiveAutocomplete = createInteractiveAutocomplete({document, window, escHtml, send: wsSend});
    // 조합 스냅샷 컨트롤(결과 좌하단). 패널을 늦게 참조하는 이유는 아래에서 만들기 때문.
    interactiveAssetsPanel = createInteractiveAssetsPanel({
      document, escHtml, showToast, showAppDialog, getPanel: () => interactivePanel,
    });
    // 씬(이벤트) 기록. Assets 바의 **반대쪽**(우하단)에 선다(사용자 지정).
    const {createInteractiveScenePanel} =
      await import('./js/features/interactiveScenePanel.mjs?v=20260823-thumbrev1');
    interactiveScenePanel = createInteractiveScenePanel({
      document, escHtml, showToast, showAppDialog,
      getPanel: () => interactivePanel,
      // 즉시 생성 / 적용+생성. 패널은 '무엇을' 만 정하고 '어떻게' 는 여기 있다.
      generateScene: body => generateSceneImmediate(body),
      generateNow: () => send('generate'),
    });
    interactivePanel = createInteractivePanel({
      document,
      blocksMount: $('iaBlocks'),
      panelMount: $('iaPanel'),
      toggleButton: $('iaModeToggle'),
      canEnter: () => {
        // 모바일 차단(사용자 지정 2026-09-03). Interactive 는 블록 캔버스 + 슬롯 패널을
        // 가로로 나란히 펴는 화면이라 767px 아래에서는 쓸 수 없다.
        // ⚠️ **진입만 막는다.** 이미 켜 놓고 창을 좁힌 사람은 끌 수 있어야 한다 —
        //    인페인트 잠금에서 한 번 밟은 함정이다(위 setLock 주석).
        if (isNarrowViewport()) {
          showToast('모바일에서는 Interactive 를 쓸 수 없습니다 (화면이 좁습니다)', 'error');
          return false;
        }
        if (!virtualCharacterSession()) return true;
        showToast('인페인트 세션 중에는 Interactive 로 들어갈 수 없습니다 (세션 닫기 후)', 'error');
        return false;
      },
      escHtml,
      showToast,
      autocomplete: interactiveAutocomplete,
      // 슬롯 입력창(textarea)에 범용 자동완성을 붙인다. 팝업 검색창에는 붙이지 않는다.
      bindTagAssist,
      getMode: () => currentMode || modeSelect?.value || 'NAI',
      // 칩 툴팁에 넣을 태그 설명. tagAssist 와 같은 조회를 쓰되, 그쪽은 자기가
      // 보낸 것(lastLookupTag)만 처리하므로 사전 카드가 뜨지는 않는다.
      requestTagInfo: tag => wsSend({type: 'tag_lookup', tag}),
      // 베이스 프롬프트의 선행·후행. 모듈 상태는 접속 직후 일괄 캐시되므로
      // PE 패널을 연 적이 없어도 최신 값을 읽는다.
      getPromptEngineering: () => moduleStateCache.get('prompt_engineering') || null,
      // 반응형 생성. 생성 중이면 패널이 변화를 모았다가 끝난 뒤 한 번만 낸다.
      // 큐에 기다리는 장이 있어도 모은다 - 큐가 빈 뒤 한 번 낸다.
      isGenerating: () => busyForLoops(),
      // **정식 경로로 보낸다.** `requestGenerate()` 를 직접 부르면 빈 페이로드가 나가
      // 프롬프트도 Interactive 캐릭터 오버라이드도 실리지 않는다(실측: 요청은 가는데
      // 아무 일도 안 일어났다). `send('generate')` 가 프롬프트·네거티브·오버라이드·
      // Assets 스냅샷까지 조립한다.
      requestGeneration: () => send('generate'),
      // 시드 고정 버튼이 보여 줄 값. 잡힌 것이 없으면 null 이라 버튼은 숫자 없이 뜬다.
      getLockedSeed: () => interactiveLastSeed,
      getLockedRes: () => interactiveLastRes,
      // 켜고 끈 것은 **바로 남긴다.** 이 토글은 프롬프트를 안 바꾸므로 다른
      // 저장 계기가 없다 — 켜 놓고 새로고침하면 꺼진 채로 돌아왔다(Codex P2).
      onSeedLockChange: on => { if (on) adoptSeedForLock(); scheduleInteractiveStateSave(); },
      // 우클릭 팝업으로 직접 넣은 시드. 해상도는 지금 화면 값으로 함께 묶는다 —
      // 시드만 갈아 끼우고 크기를 옛것으로 두면 무엇이 나올지 알 수 없다.
      onSeedEntered: n => {
        interactiveLastSeed = n;
        interactiveLastRes = currentResolutionWH() || interactiveLastRes;
        // 손으로 넣은 값도 기록이다 — 안 남기면 새로고침 뒤에 **더 오래된**
        // 캡처 값이 되살아나 엉뚱한 시드가 잠긴다(Codex P2).
        saveInteractiveSeedMemo();
        scheduleInteractiveStateSave();
      },
      // 캐릭터 슬롯 삭제 확인에 쓴다.
      showAppDialog,
      // 캐릭터 헤더의 [Reference] — 세션 CR 모듈을 연다. 패널을 복제하지 않는 이유는
      // 같은 상태를 두 곳에서 그리면 한쪽만 낡기 때문이다(이 저장소의 단골 사고).
      onCharReference: () => {
        // 모듈 로딩이 아직이면 **끝난 뒤에 연다.** 예전에는 조용히 아무 일도
        // 안 일어나서 버튼이 고장 난 것처럼 보였다(2026-08-05 Codex 지적).
        if (interactiveReferencePanel) { interactiveReferencePanel.toggle(); return; }
        interactiveReferenceReady
          .then(() => interactiveReferencePanel && interactiveReferencePanel.toggle())
          .catch(() => showToast('레퍼런스 패널을 불러오지 못했습니다', 'error'));
      },
      // 버튼에 붙일 개수 배지의 근거. 켜 둔 프레임만 센다.
      // 배지는 **Interactive 전용 패널**의 개수를 센다. NAI 모듈 상태를 세면
      // 남의 상태를 표시하게 된다(2026-08-04 분리).
      getCharacterReferenceState: () =>
        (interactiveReferencePanel ? {count: interactiveReferencePanel.count()} : null),
      // 자동완성 '대상'이 아니라 '실제로 열려 있는지'를 넘긴다 — tagAssist 는 드롭다운을 닫아도
      // acTarget 을 비우지 않으므로, 대상만 보면 Enter/Escape 를 영원히 양보해 슬롯 편집이
      // 닫히지 않는다(실측 확인).
      getAutocompleteTarget: () => (isTagAutocompleteOpen() ? getTagAssistTarget() : null),
      queryCorpus: params => requestEventCorpusQuery(wsSend, params),
      corpusStatus: () => requestEventCorpusStatus(wsSend),
      onPromptChange: promptText => {
        // 작업 결과를 기억한다 — 블록을 만질 때마다 여기로 온다.
        scheduleInteractiveStateSave();
        // 블록 -> 프롬프트 문자열. Interactive 가 켜져 있는 동안 프롬프트의 소유자는 블록이다.
        //
        // 'input' 이벤트를 dispatch 하면 안 된다 — 프롬프트 자동완성이 그 경로에 붙어 있어서
        // 블록에서 태그를 넣을 때마다 엉뚱한 자동완성 팝업이 뜬다(라이브 테스트에서 확인).
        // 하이라이트/토큰/백엔드 전송만 필요하므로 onPromptEdit() 을 직접 부른다.
        if (promptEdit && promptEdit.value !== promptText) {
          promptEdit.value = promptText;
          onPromptEdit();
        }
      },
      // Interactive 를 켜고 끄면 Generate 가 나가는 길이 바뀐다(인셋이 주입되는가) - 금액 칩도 다시 맞춘다.
      onActiveChange: isActive => { applyInteractiveModeGate(isActive); updateAnlasPaidIndicator(); },
      // 캐릭터 스택(Assets 바)이 현재 슬롯 목록을 따라간다.
      onRosterChange: rosterRows => {
        if (interactiveAssetsPanel) interactiveAssetsPanel.setRoster(rosterRows);
      },
    });
  })
  .catch(error => {
    console.error('Failed to initialize interactive panel module', error);
  });

// Interactive 모드에서는 Prompt Fixed / WC Solo 를 쓸 수 없다. 블록에서 프롬프트를
// 결정론적으로 조립하는데, prompt_fixed(랜덤 생성 잠금)와 wildcard_standalone(빈 source_row)
// 은 서로 다른 소스를 다투게 만든다.
//
// 여기서 하는 것은 **표시 전용**이다. 저장된 사용자 옵션 값은 건드리지 않는다 — set_option 은
// 전 클라이언트에 broadcast 되고 remote_options 로 영속되므로, 한 탭이 Interactive 를 켰다고
// 다른 탭의 설정과 저장값을 꺼버리면 안 된다. 실제 강제는 백엔드가 생성 요청 단위로 한다
// (app/backend/server/event_corpus_commands.py: apply_interactive_generation_gate).
const INTERACTIVE_BLOCKED_OPTIONS = ['prompt_fixed', 'wildcard_standalone'];

// ---- Interactive 작업 결과 보존 ----
// 브라우저 저장소에 둔다. 이건 순수 UI 조립 상태라 서버 세션 스키마
// (`app_settings.json` 의 remote_ui_state)를 넓힐 일이 아니고, Electron 은 프로필이
// 하나라 재시작해도 같은 값을 읽는다.
const INTERACTIVE_STATE_KEY = 'naia.interactive.state.v1';
let interactiveStateSaveTimer = null;

function scheduleInteractiveStateSave() {
  if (!interactivePanel?.exportState) return;
  if (interactiveStateSaveTimer) clearTimeout(interactiveStateSaveTimer);
  // 슬롯을 연타할 때마다 직렬화하지 않는다.
  interactiveStateSaveTimer = setTimeout(() => {
    interactiveStateSaveTimer = null;
    try {
      localStorage.setItem(INTERACTIVE_STATE_KEY,
                           JSON.stringify(interactivePanel.exportState()));
    } catch (_) { /* 용량 초과·프라이빗 모드 — 기억 못 하는 것이 기능을 막지는 않는다 */ }
  }, 400);
}

/** 디바운스 안에 닫으면 마지막 변경이 사라진다 — 언로드 시 즉시 쓴다. */
function flushInteractiveStateSave() {
  if (!interactiveStateSaveTimer) return;
  clearTimeout(interactiveStateSaveTimer);
  interactiveStateSaveTimer = null;
  try {
    localStorage.setItem(INTERACTIVE_STATE_KEY,
                         JSON.stringify(interactivePanel.exportState()));
  } catch (_) { /* 기억 못 하는 것이 종료를 막지는 않는다 */ }
}
window.addEventListener('pagehide', flushInteractiveStateSave);
// Electron 은 창을 숨기고 죽는 경우가 있어 pagehide 가 늦는다 — 숨김도 함께 본다.
document.addEventListener('visibilitychange', () => {
  if (document.visibilityState === 'hidden') flushInteractiveStateSave();
});

function restoreInteractiveState() {
  if (!interactivePanel?.importState) return;
  try {
    const raw = localStorage.getItem(INTERACTIVE_STATE_KEY);
    if (raw) interactivePanel.importState(JSON.parse(raw));
  } catch (_) { /* 깨진 저장분은 무시하고 빈 상태로 시작한다 */ }
}
// Interactive 를 켜기 **직전**의 메인 프롬프트. 모드를 끄면 이걸로 되돌린다.
// Interactive 는 입력창을 자기 렌더값으로 덮어쓰는데, 예전에는 끌 때도 그 값이 남아
// **사용자가 쓰던 메인 프롬프트가 증발했다**(2026-08-05 사용자 지적).
// 블록 상태는 그대로 살아 있으니 다시 켜면 Interactive 프롬프트가 재조립된다 —
// 되돌린다고 잃는 것은 없다.
let promptBeforeInteractive = null;

// ── 가상 메인 프롬프트 (사용자 지정 2026-08-29) ───────────────────────────────
//
// 인페인트 세션은 **자기 메인 프롬프트**(`session.main_prompt`)로 생성한다 - 백엔드가
// `input`/`_raw_input` 에 그것을 싣는다. 그런데 V5 가상 캔버스 경로에는 그것을 고칠
// 칸이 없었다(옛 img2img 팝업에는 있다). 캐릭터는 이미 '가상' 으로 갈라 놨는데
// 메인만 빠져 있어서, 사용자가 세션 안에서 프롬프트를 고칠 수 없었다.
//
// → 세션이 떠 있는 동안 **메인 입력창을 세션이 가져간다.** Interactive 가 하는 것과
//   같은 방식이고(`promptBeforeInteractive`), 원본은 여기 맡겨 두었다가 돌려준다.
// ⚠️ 가져간 동안에는 `set_prompt` 를 **보내지 않는다.** 보내면 세션 프롬프트가
//    사용자의 진짜 메인 프롬프트로 저장돼, 세션을 닫은 뒤에도 남는다.
let promptBeforeInpaint = null;

function inpaintOwnsPromptBox() {
  return promptBeforeInpaint !== null;
}

/** 세션이 떴다/닫혔다에 맞춰 메인 입력창의 주인을 바꾼다. */
function applyVirtualMainPrompt() {
  const session = virtualCharacterSession();
  const box = document.getElementById('promptEdit');
  const wrap = box ? box.closest('.prompt-box') || box.parentElement : null;
  if (session) {
    if (promptBeforeInpaint === null && box) {
      // ⚠️ **걸려 있던 디바운스를 먼저 처리한다.** 안 하면 500ms 안에 세션을 연 경우
      //    타이머가 나중에 깨어나 **가상 문장을 진짜 프롬프트로 저장**한다. 그리고
      //    되돌아온 `prompt_sync` 가 stash 까지 덮어써, 세션을 닫아도 원본이 안
      //    돌아온다(Codex 리뷰 2026-08-29 HIGH 1). 사용자가 방금 친 것은 진짜
      //    프롬프트이므로 **버리지 않고 지금 보낸다.**
      if (promptSendTimer) {
        clearTimeout(promptSendTimer);
        promptSendTimer = null;
        if (ws && ws.readyState === WebSocket.OPEN) {
          const pending = promptTextForSave();
          ws.send(JSON.stringify({
            type: 'set_prompt',
            prompt: pending,
            negative_prompt: negEdit.value,
            ...(_negativeUserDirty ? {origin: 'edit', negative_preset: _negativeDirtyPreset} : {}),
            ...(_promptUserDirty ? {prompt_origin: 'edit', prompt_preset: _promptDirtyPreset} : {}),
          }));
          _lastSentPromptValue = pending;
          _negativeUserDirty = false;
          _promptUserDirty = false;
          _localPromptDirty = false;
        }
      }
      // Interactive 가 이미 입력창을 가져갔다면 화면의 것은 **조립값**이다. 그것을
      // 맡아 두면 세션을 닫은 뒤 조립값이 '사용자 원본' 행세를 한다(Codex MED 3).
      // Draft 가 켜져 있었으면 입력창은 Draft 조립 글이다 - 원본은 Draft 가 보관한 글이고, Draft 는 끈다(D24).
      const draftWasOn = !!window.draftMode?.isActive?.();
      promptBeforeInpaint = draftWasOn
        ? window.draftMode.savedPrompt()
        : (promptBeforeInteractive !== null
          ? String(promptBeforeInteractive)
          : String(box.value || ''));
      if (draftWasOn) void window.draftMode.exit({toast: '인페인트 세션을 열어 Draft 를 껐습니다'});
      syncingPrompt = true;
      box.value = String(session.main_prompt || '');
      syncingPrompt = false;
      updatePromptHighlight();
      updatePromptTokenEstimate();
    } else if (box && !_isPromptEditingActive()) {
      // 세션 값이 서버에서 바뀌면 따라간다 - 단 사용자가 치는 중에는 덮지 않는다.
      const next = String(session.main_prompt || '');
      if (box.value !== next) {
        syncingPrompt = true;
        box.value = next;
        syncingPrompt = false;
        updatePromptHighlight();
        updatePromptTokenEstimate();
      }
    }
  } else if (promptBeforeInpaint !== null) {
    // ⚠️ Interactive 가 아직 입력창을 갖고 있으면 **화면이 아니라 그쪽 stash 로**
    //    돌려준다. 화면에 쓰면 조립값이 덮이고, 그 뒤 Interactive 를 끄면 우리가
    //    맡아 둔 원본이 사라진다 - 주인이 둘인데 stack 이 없어서 생기는 일이다
    //    (Codex 리뷰 2026-08-29 MED 3).
    if (promptBeforeInteractive !== null) {
      promptBeforeInteractive = promptBeforeInpaint;
    } else if (box) {
      syncingPrompt = true;
      box.value = promptBeforeInpaint;
      syncingPrompt = false;
      updatePromptHighlight();
      updatePromptTokenEstimate();
    }
    promptBeforeInpaint = null;
  }
  document.body.classList.toggle('inpaint-prompt-owned', !!session);
  if (wrap) wrap.classList.toggle('is-inpaint-owned', !!session);
  const badge = document.getElementById('promptInpaintBadge');
  // ⚠️ `hidden` 은 CSS 에 진다 - 이 배지는 `display:inline-block` 이라 짝이 되는
  //    `[hidden]{display:none}` 규칙을 스타일에 함께 뒀다.
  if (badge) badge.hidden = !session;
  applyVirtualNegative(session);
}

let sessionNegDeferred = false;   // 칸에 초점이 있어 건너뛴 서버 값이 있다
// 이 탭이 친 세션 네거티브 중 **서버가 아직 되돌려 주지 않은 글**. 그 전에 오는 상태는 보내기 전의 옛 값일 수 있다 -
// 그것으로 칸을 덮으면 친 글이 사라지고, 이어 치면 옛 글 + 새 글자가 나간다(Codex 4차). 4초가 지나면 놓아 준다.
let sessionNegSent = null;
let sessionNegSentAt = 0;
let sessionNegRecheck = 0;
// 스왑이 꺼내 쥔(아직 안 보낸) 네거티브 편집. 스왑이 도는 동안 오는 옛 상태로 칸을 덮으면 실패했을 때 되살릴
// 글이 사라진다 - 스왑이 끝날 때(releasePendingEdit) 내린다(Codex 재리뷰 11-06 NEW-3).
let sessionNegHeld = null;
// 스왑이 꺼내 쥔 편집의 칸과 '그 뒤 사용자가 그 칸을 쳤는가'. 칸의 값은 옛 상태 렌더로도 바뀌므로 친 것은
// 입력 이벤트(onModTextEdit)로만 센다 - 실패 때 되살릴지 가르는 기준이다(Codex 3차 재리뷰 R1).
let swapHeldEdit = null;
/** 세션 네거티브 칸(사용자 지정 2026-11-05). 세션 중에는 NEGATIVE 탭이 **세션 네거티브**를 보여 주고 고친다.
 *
 *  메인 칸과 달리 `negEdit` 을 빌리지 않고 **같은 자리에 세션 전용 칸을 겹쳐 띄운다.** `negEdit.value` 는 사용자의
 *  진짜 네거티브로 서른 곳 넘게 보내지는데(프리셋 저장 · Random · Auto Gen …), 빌리면 그 자리마다 '세션 중이면
 *  맡긴 값' 을 끼워야 하고 하나만 빠져도 인페인트 문장이 진짜 네거티브로 저장된다. 진짜 칸은 숨긴 채 그대로 둔다.
 *  ⚠️ 예전에는 V5 캔버스에 세션 네거티브를 고칠 칸이 아예 없었다 - NEGATIVE 탭을 고쳐도 생성에 안 들어갔다. */
function applyVirtualNegative(session) {
  const box = document.getElementById('sessionNegEdit');
  if (!box || !negEdit) return;
  const on = !!session;
  box.hidden = !on;
  negEdit.style.display = on ? 'none' : '';
  const wrap = box.closest('.prompt-highlight-wrap');
  if (wrap) wrap.classList.toggle('is-inpaint-owned', on);
  const badge = document.getElementById('negativeInpaintBadge');
  if (badge) badge.hidden = !on;
  // 서버 값이 바뀌면(스왑 · 원본 · 다른 탭) 따라간다 - 단 치는 중이거나 아직 안 보낸 글이 있으면 덮지 않는다.
  if (on) {
    const next = String(session.negative_prompt || '');
    if (sessionNegSent !== null && (next === sessionNegSent || Date.now() - sessionNegSentAt > 4000)) sessionNegSent = null;
    if (document.activeElement === box || sessionNegSent !== null || sessionNegHeld !== null
        || (pendingModuleEdit?.moduleId === 'img2img' && pendingModuleEdit.key === 'negative_prompt')) {
      // 건너뛴 새 값은 칸을 떠날 때 맞춘다 - 안 그러면 다른 탭이 바꾼 글 대신 옛 글이 남고 생성은 새 글로 나간다(Codex 3차).
      sessionNegDeferred = box.value !== next;
      // 칸을 떠나지 않은 채 '안 돌려받은 글' 표식만 남았으면 4초 판정이 다음 호출 때까지 미뤄진다 - 그때 다시 본다(M2).
      clearTimeout(sessionNegRecheck);
      if (sessionNegDeferred && sessionNegSent !== null && document.activeElement !== box) {
        sessionNegRecheck = setTimeout(() => applyVirtualNegative(virtualCharacterSession()),
          Math.max(0, 4000 - (Date.now() - sessionNegSentAt)) + 50);
      }
    } else {
      sessionNegDeferred = false;
      if (box.value !== next) box.value = next;
    }
  } else {
    sessionNegDeferred = false;
    sessionNegSent = null;
    sessionNegHeld = null;
  }
  // 토큰 수는 보이는 칸을 센다(`tokenDisplay` 가 세션 칸을 먼저 본다) - 켜고 끌 때 · 서버 값이 바뀔 때 다시 센다.
  // ⚠️ 값을 넣은 **뒤에** 센다 - 앞에서 세면 다른 탭이 바꾼 새 글을 보여 주면서 수는 옛 글의 것이다(Codex 재리뷰).
  try { updateNegativeTokenEstimate(); } catch (_) {}
}
let interactiveStateRestored = false;

/** 캐릭터 프롬프트를 쓰는 모드인가. ComfyUI(ANIMA 포함) · WEBUI 는 생성할 때 프롬프트에 끼운다(2026-12-29). */
function modeHasCharacters(mode = currentMode || modeSelect?.value || 'NAI') {
  return ['NAI', 'COMFYUI', 'WEBUI'].includes(String(mode).toUpperCase());
}

/** 빠른 캐릭터 패널을 보일지. 캐릭터를 쓰는 모드이면서 Interactive 가 꺼져 있을 때만 쓴다. */
function syncCharacterQuickPanelVisibility(interactiveActive) {
  syncRefVibePillVisibility();
  if (!characterQuickPanel) return;
  const active = interactiveActive === undefined
    ? !!interactivePanel?.isActive?.()
    : !!interactiveActive;
  const mode = String(currentMode || modeSelect?.value || 'NAI').toUpperCase();
  // ⚠️ **Result 탭에서만 보인다.** 이 패널은 결과 그림 위에 얹히는 부유창이라,
  //    Metadata/Thumb/Artists 같은 다른 탭으로 가면 그 화면을 덮어 버린다
  //    (사용자 제보). 탭은 `rightTabs` 가 안 내주므로 DOM 의 `.active` 로 읽는다.
  //    분리 창(detached)에는 결과 뷰어 자체가 없으니 아예 띄우지 않는다.
  const rightTab = document.querySelector('.right-tab-btn.active')?.dataset.rightTab || 'result';
  const onResult = !isDetachedShell && rightTab === 'result';
  characterQuickPanel.setVisible(!active && modeHasCharacters(mode) && onResult);
  // 패널이 켜지고 꺼질 때마다 인셋 배지 자리가 달라진다(꺼지면 좌상단으로 복귀).
  watchQuickPanelForInsetBadge();
  positionReferenceInsetBadge();
  renderCharacterQuickPanel();
}

/** REF & VIBE 알약 - NAI 모드 · Result 탭 · 분리 창이 아닐 때. 모델이 못 쓰면 알약이 흐리게 '지원 안 함' 을 보인다. */
function syncRefVibePillVisibility() {
  if (!refVibeWindow) return;
  const mode = String(currentMode || modeSelect?.value || 'NAI').toUpperCase();
  const rightTab = document.querySelector('.right-tab-btn.active')?.dataset.rightTab || 'result';
  // 내장 ANIMA 도(Char Ref 만 - Ref Adapter v2 · 사용자 지정 2026-11-05)
  refVibeWindow.setVisible((mode === 'NAI' || isAnimaManagedMode()) && !isDetachedShell && rightTab === 'result');
}

function applyInteractiveModeGate(isActive) {
  // Interactive 에서는 최종 프롬프트를 상시 노출하지 않는다(사용자 결정). 전체 문자열은
  // 나중에 별도 미리보기 팝업으로만 확인한다.
  if (isActive && window.draftMode?.isActive?.()) {
    // Draft 가 켜져 있었다(D24) - 입력창의 글은 Draft 조립 글이다. 사용자 원본은 Draft 가 보관한 글이다.
    if (promptBeforeInteractive === null) promptBeforeInteractive = window.draftMode.savedPrompt();
    void window.draftMode.exit({toast: 'Interactive 를 켜서 Draft 를 껐습니다'});
  }
  if (isActive) {
    // **원본을 먼저 잡는다.** `restoreInteractiveState()` 는 살아 있는 패널에
    // emitChange 를 일으켜 입력창을 조립값으로 덮는다 — 복원을 먼저 하면 그 조립값을
    // '사용자 원본'으로 잡아 두게 되고, 모드를 꺼도 원본이 안 돌아온다
    // (2026-08-05 Codex 지적: 저장된 작업 결과가 있을 때만 재현되는 순서 버그).
    if (promptBeforeInteractive === null && promptEdit) {
      promptBeforeInteractive = String(promptEdit.value || '');
    }
    // 지난 작업 결과를 되돌린다. 켤 때 한 번만 — 이후에는 살아 있는 상태가 진실이다.
    if (!interactiveStateRestored) { interactiveStateRestored = true; restoreInteractiveState(); }
  } else if (promptBeforeInteractive !== null) {
    if (promptEdit && promptEdit.value !== promptBeforeInteractive) {
      promptEdit.value = promptBeforeInteractive;
      onPromptEdit();          // 하이라이트·토큰 수·백엔드 동기화를 함께 되돌린다
    }
    promptBeforeInteractive = null;
  }
  document.body.classList.toggle('interactive-mode', !!isActive);
  // 모드를 끄면 예약된 Auto Gen 반복도 접는다 — 딜레이 중에 나가면 Interactive
  // 프롬프트가 아닌 것으로 한 장이 더 나간다.
  if (!isActive) cancelInteractiveAutoGen();
  // 베이스 프롬프트에 선행·후행을 넣으려면 PE 상태가 있어야 한다. 부팅 시 일괄
  // 캐시되는 모듈이 아니라(실측) 여기서 한 번 당겨 온다 — 도착하면 onPromptEngineeringState
  // 가 캐시에 넣고 refreshPrompt() 를 불러 프롬프트가 다시 조립된다.
  if (isActive && !moduleStateCache.get('prompt_engineering')) {
    requestModuleState('prompt_engineering');
  }
  // Auto Gen 반복 딜레이는 자동화 모듈이 들고 있는데, 그 상태는 패널을 한 번
  // 열기 전까지 비어 있다(실측: automationRuntime === null). Interactive 는 자기
  // 반복을 직접 몰므로 여기서 한 번 당겨 온다 — 없으면 딜레이가 늘 0 이 된다.
  if (isActive && !automationRuntime) requestModuleState('automation');
  // 빠른 캐릭터 패널은 Interactive **밖에서만** 쓴다 — Interactive 는 자기
  // 캐릭터 UI(C1 Fast 등)를 이미 갖고 있고, 둘이 같은 자리를 다툰다.
  syncCharacterQuickPanelVisibility(isActive);
  // Assets 바는 Interactive 의 도구다 — 모드를 끄면 같이 사라진다.
  if (interactiveScenePanel) interactiveScenePanel.setVisible(!!isActive);
  if (interactiveAssetsPanel) {
    interactiveAssetsPanel.setVisible(!!isActive);
    // 켜는 순간의 캐릭터 목록을 한 번 밀어 넣는다 — onRosterChange 는 '변할 때'만 온다.
    if (isActive && interactivePanel?.getCharacterRoster) {
      try { interactiveAssetsPanel.setRoster(interactivePanel.getCharacterRoster()); } catch (_) {}
    }
  }
  for (const key of INTERACTIVE_BLOCKED_OPTIONS) {
    const control = optBoxes[key];
    if (!control) continue;
    control.disabled = !!isActive;
    control.classList.toggle('is-disabled', !!isActive);
    control.title = isActive
      ? 'Interactive 모드에서는 사용할 수 없습니다 (블록이 프롬프트를 직접 조립합니다).'
      : '';
  }
  // Random 잠금 상태도 여기서 맞춘다 — 토글 직후 버튼이 남아 있으면 눌린다.
  if (typeof unlockRandomButton === 'function') unlockRandomButton({clearRequest: false});
  updateInteractiveNaiToolBlock();
}

// Interactive 모드에서는 NAI 전용 **Character** 도구만 차단한다 —
// 캐릭터 프롬프트는 Interactive 블록이 소유하므로 두 소스가 다투면 안 된다.
// Character Reference 는 다투지 않는다: 프롬프트가 아니라 **이미지**다. 예전엔 한 줄로
// 묶어 같이 막았고, 그래서 캐릭터 헤더의 [Reference] 가 목업으로 남아 있었다.
// 이제 그 버튼이 이 모듈을 연다(interactivePanel 의 onCharReference).
// (백엔드 스트립은 캐릭터->생성 배선 Phase 2 와 함께 처리한다.)
// Interactive 는 캐릭터 블록이 프롬프트의 소유자이고, 레퍼런스도 전용 패널이
// 따로 있다(상태 독립). 둘 다 NAI 모듈을 열면 상태가 갈라진다.
const INTERACTIVE_BLOCKED_NAI_TOOLS = ['character', 'character_reference'];
function updateInteractiveNaiToolBlock() {
  const blocked = document.body.classList.contains('interactive-mode');
  INTERACTIVE_BLOCKED_NAI_TOOLS.forEach(mid => {
    const btn = document.querySelector(`.module-btn[data-module="${mid}"]`);
    if (btn) btn.classList.toggle('interactive-blocked', blocked);
  });
  if (blocked && INTERACTIVE_BLOCKED_NAI_TOOLS.includes(currentModuleId)) {
    closeModule({ keepChunk: false });
  }
}

const promptHighlighterReady = import('./js/features/promptHighlighter.mjs?v=20261130-ux3')
  .then(({createPromptHighlighter}) => {
    createPromptHighlighterFn = createPromptHighlighter;
    promptHighlighter = createPromptHighlighter({
      document,
      promptEdit,
      escHtml,
      // Tag Filter 에 든 태그를 프롬프트에서 알아보게 한다(사용자 사양 2026-08-31).
      getTagFilterState: tag => (quickFilter ? quickFilter.findTag(tag) : null),
    });
    if (_bootFinalized) schedulePromptHighlightIndexLoad();
  })
  .catch(error => {
    console.error('Failed to initialize prompt highlighter module', error);
  });
const tokenDisplayReady = import('./js/features/tokenDisplay.mjs?v=20261229-webuichar')
  .then(({createTokenDisplay}) => {
    tokenDisplayControl = createTokenDisplay({
      promptEdit,
      negEdit,
      promptTokenLabel,
      negativeTokenLabel,
      modeSelect,
      getCurrentMode: () => currentMode,
      isNaiV5: () => naiModelIsV5(),
    });
  })
  .catch(error => {
    console.error('Failed to initialize token display module', error);
  });
const moduleBadgesReady = import('./js/features/moduleBadges.mjs?v=20261125-crblk')
  .then(({createModuleBadges}) => {
    moduleBadges = createModuleBadges({
      document,
      getMode: () => currentMode || modeSelect.value || 'NAI',
      estimateTokenCount,
      setCharacterPromptText: value => { if (tokenDisplayControl) tokenDisplayControl.setCharacterPromptText(value); },
      setCharacterTokenCount: value => { if (tokenDisplayControl) tokenDisplayControl.setCharacterTokenCount(value); },
      updatePromptTokenEstimate,
      openModule,
      openParamsTab: () => switchTab('params'),
      setAnimaWeight: setAnimaWeightFromBadge,
      openComfyUiTools,
      getComfyEngine: () => (isAnimaManagedMode() ? 'managed' : 'external'),
    });
  })
  .catch(error => {
    console.error('Failed to initialize module badges module', error);
  });
const cloudflaredControlsReady = import('./js/features/cloudflaredControls.mjs?v=20261220-remote-access')
  .then(({createCloudflaredControls}) => {
    cloudflaredControls = createCloudflaredControls({
      document,
      getWs: () => ws,
      WebSocket,
      getApiStatus: () => setupController ? setupController.getApiStatus() : null,
      navigator,
      showToast,
      openUrlInSystemBrowser,
    });
  })
  .catch(error => {
    console.error('Failed to initialize cloudflared controls module', error);
  });
const remoteAccessPanelReady = import('./js/features/remoteAccessPanel.mjs?v=20261220-remote-access')
  .then(({createRemoteAccessPanel}) => {
    remoteAccessPanel = createRemoteAccessPanel({
      document,
      fetch: window.fetch.bind(window),
      navigator,
      location,
      showToast,
      confirmDialog: showConfirmDialog,
      openSettings: openApiPopup,
    });
  })
  .catch(error => {
    console.error('Failed to initialize remote access panel module', error);
  });
const setupControllerReady = import('./js/features/setupController.mjs?v=20261230-anima-only')
  .then(({createSetupController}) => {
    setupController = createSetupController({
      document,
      getWs: () => ws,
      WebSocket,
      showToast,
      updateModeSelectAvailability,
      renderCloudflaredControls,
      setupLauncherBtn,
      modeApiCombo,
      confirmDialog: showConfirmDialog,
    });
    window.__naiaSetupControllerReady = true;
    // 계정 패널은 설정 대화상자를 열 수 있어야 해서 setupController 뒤에 만든다.
    return import('./js/features/naiAccountPanel.mjs?v=20261213-usage')
      .then(({createNaiAccountPanel}) => {
        naiAccountPanel = createNaiAccountPanel({
          document,
          getWs: () => ws,
          WebSocket,
          showToast,
          confirmDialog: showConfirmDialog,
          openAccountSettings: () => {
            if (!setupController) return;
            setupController.openApiPopup();
            setupController.switchSetupTab('nai');
          },
        });
        if (pendingAccountUsage) {
          naiAccountPanel.onUsageUpdate(pendingAccountUsage);
          pendingAccountUsage = null;
        }
        naiAccountPanel.requestAccounts();
      })
      .catch(error => console.error('Failed to initialize NAI account panel', error));
  })
  .catch(error => {
    window.__naiaSetupControllerReady = false;
    console.error('Failed to initialize setup controller module', error);
  });
// --- Grok(xAI) I2I 연동 패널 (제거 가능): Setup 모달의 격리된 REST 전용 컨트롤러 ---
let grokConnectPanel = null;
const grokConnectPanelReady = import('./js/features/grokConnectPanel.mjs?v=20260831-grokoff')
  .then(({createGrokConnectPanel}) => {
    grokConnectPanel = createGrokConnectPanel({document, fetch: window.fetch.bind(window), showToast});
  })
  .catch(error => {
    console.error('Failed to initialize grok connect panel module', error);
  });
// --- Grok I2I 모달 (제거 가능): 우클릭 → 이미지 변형 ---
let grokI2iModal = null;
const grokI2iModalReady = import('./js/features/grokI2iModal.mjs?v=20261213-audit')
  .then(({createGrokI2iModal}) => {
    grokI2iModal = createGrokI2iModal({document, getWs: () => ws, WebSocket, showToast, escHtml});
  })
  .catch(error => {
    console.error('Failed to initialize grok i2i modal module', error);
  });
// --- Grok I2V 모달 (제거 가능): 우클릭 → 이미지→영상 ---
let grokI2vModal = null;
const grokI2vModalReady = import('./js/features/grokI2vModal.mjs?v=20260602-grok17')
  .then(({createGrokI2vModal}) => {
    grokI2vModal = createGrokI2vModal({document, getWs: () => ws, WebSocket, showToast, escHtml, fetch: window.fetch.bind(window)});
  })
  .catch(error => {
    console.error('Failed to initialize grok i2v modal module', error);
  });
// --- NAI Director Tools 모달 (제거 가능): GENERATION INFO [Director] → 현재 결과 변형 ---
let naiDirectorModal = null;
const naiDirectorModalReady = import('./js/features/naiDirectorModal.mjs?v=20261018-removebg1')
  .then(({createNaiDirectorModal}) => {
    naiDirectorModal = createNaiDirectorModal({document, getWs: () => ws, WebSocket, showToast, escHtml, bindTagAssist});
  })
  .catch(error => {
    console.error('Failed to initialize nai director modal module', error);
  });
// --- Remote 컨트롤러(사용자 지정 2026-09-14): 탭의 조각을 잠시 빌려 오는 떠 있는 조작판.
//     Web-Remote(폰으로 여는 원격 화면)와는 다른 것 - 같은 화면 안에서 쓰는 리모컨이다.
//     ⚠️ **여는 길은 온보딩뿐이다**(사용자 지정) - 올라온 모듈이 하나라도 있으면 뜨고
//        마지막 하나가 빠지면 닫힌다. 표시/숨김 설정을 따로 두지 않는다(규칙이 둘이면
//        어긋난다). 지금 온보딩하는 곳은 Artists 탭 하나뿐이다. ---
let remoteController = null;
const remoteControllerReady = import('./js/features/remoteController.mjs?v=20261227-within')
  .then(({createRemoteController}) => {
    remoteController = createRemoteController({document, window, showToast, escHtml});
  })
  .catch(error => {
    console.error('Failed to initialize remote controller module', error);
  });
// --- Grok 로그인 상태 추적 (제거 가능): progrok proxy 가 'ready'(OAuth 로그인 완료)일 때만 결과
// 우클릭의 'Grok 변형/영상' 항목을 노출한다. Electron 전용(naiaShell 없으면 false=숨김 → 순수 브라우저도 숨김). ---
(function trackGrokReady() {
  const s = (typeof window !== 'undefined') ? window.naiaShell : null;
  if (!s || typeof s.onGrokStateChanged !== 'function') { grokReady = false; return; }
  const apply = (state) => { grokReady = !!state && state.proxyState === 'ready'; };
  if (typeof s.grokState === 'function') { s.grokState().then(apply).catch(() => {}); }
  s.onGrokStateChanged(apply);
})();
// --- Grok 영상 히스토리 클릭→재생 (제거 가능): 영상 썸네일 클릭 시 실제 mp4 재생 ---
let grokVideoHistory = null;
const grokVideoHistoryReady = import('./js/features/grokVideoHistory.mjs?v=20260602-grok12')
  .then(({createGrokVideoHistory}) => {
    grokVideoHistory = createGrokVideoHistory({document, fetch: window.fetch.bind(window)});
    grokVideoHistory.bind();
  })
  .catch(error => {
    console.error('Failed to initialize grok video history module', error);
  });
let dataMigrationPanel = null;
const dataMigrationReady = import('./js/features/dataMigrationPanel.mjs?v=20261213-audit')
  .then(({createDataMigrationPanel}) => {
    dataMigrationPanel = createDataMigrationPanel({document, showToast});
  })
  .catch(error => {
    console.error('Failed to initialize data migration panel module', error);
  });
let dataBootstrapPanel = null;
const dataBootstrapReady = import('./js/features/dataBootstrapPanel.mjs?v=20260528-bootstrap2')
  .then(({createDataBootstrapPanel}) => {
    dataBootstrapPanel = createDataBootstrapPanel({
      document,
      showToast,
      // Reuse the existing migration popup; the user picks the previous NAIA
      // install and the data/tags bucket now appears in the bucket list.
      onOpenMigration: () => { if (dataMigrationPanel) dataMigrationPanel.open(); },
    });
    dataBootstrapPanel.init();
  })
  .catch(error => {
    console.error('Failed to initialize data bootstrap panel module', error);
  });
// API 설정 > 04 ANIMA 탭 — NAIA 가 설치 · 관리하는 전용 ComfyUI(설치 · 라이선스 동의 · 엔진 상태, 09-27).
// 백엔드는 /api/anima-engine/*(docs/ANIMA_MANAGED_ENGINE_CONTRACT_2026_09_27.md §8). 엔진을 고르거나 설치가 끝나면
// 기존 연결 확인(probe_api)을 다시 태운다 — 새 연결 경로를 만들지 않는다.
let animaSetupPanel = null;
import('./js/features/animaSetupPanel.mjs?v=20261230-anima-only')
  .then(({createAnimaSetupPanel}) => {
    // 엔진을 골랐거나 설치가 끝났다 — 메인 모드 표시(ANIMA) · 연결 · 옵션을 새 엔진으로(onComfyEngineChanged)
    animaSetupPanel = createAnimaSetupPanel({document, showToast, onEngineChanged: engine => onComfyEngineChanged(engine),
      // 연결된 모드가 없거나 NO API 에서 막 연 설정이다 — 04 ANIMA 에 [ANIMA로 시작] 을 보인다
      needsStart: () => !!setupController && !setupController.isNoApiMode()
        && (setupController.isApiSetupPending() || !(setupController.hasConnectedMode() || setupController.isProbePending())),
      onStart: () => switchComfyEngine('managed', {fromSetup: true}),
      // ANIMA 모델 폴더가 바뀌었다 — Model 칸 목록을 새로 받는다(sync = 활성 모드 옵션 새로 고침 + 스키마 재전송)
      onModelsChanged: () => { if (ws && ws.readyState === WebSocket.OPEN) ws.send('sync'); }});
    animaSetupPanel.init();
  })
  .catch(error => {
    console.error('Failed to initialize ANIMA setup panel', error);
  });
// ANIMA 전용 도구 > LoRA 창(09-27, 사용자 지정: COMFYUI 전용 도구 자리에 [해상도 프리셋 · LoRA]).
// 관리형 여부도 이 패널이 상태를 물어 안다 — 런처는 isManaged() 로 COMFYUI 도구 대신 ANIMA 도구를 보인다.
// 모드는 params 적용부가 setMode 로 알려 준다.
let webuiLoraPanel = null;
import('./js/features/webuiLoraPanel.mjs?v=20261228-previews')
  .then(({createWebuiLoraPanel}) => {
    webuiLoraPanel = createWebuiLoraPanel({
      document, window, promptEdit, showToast,
      onStateChange: () => moduleLauncherControl?.updateState(),
      onWords: () => tagAssist?.refreshLoraRows?.(),
      zoom: {
        show: (target, info, rect) => remoteController?.showZoomBeside?.(target, info, rect),
        hide: () => remoteController?.hideZoom?.(),
      },
    });
    webuiLoraPanel.setMode(currentMode || modeSelect?.value || '');
  })
  .catch(error => console.error('Failed to initialize WEBUI LoRA panel', error));
let animaLoraPanel = null;
let comfyuiLoraPanel = null;   // 외부 ComfyUI 의 LoRA(12-22) - 같은 창, 다른 목록
// 카드 -> 적용 순서 끌어다 놓기(09-30)는 리모컨 · 그룹 창과 **같은** 끌기 중개자다 - 주소(쿼리까지)가 같아야 한 인스턴스다.
Promise.all([import('./js/features/animaLoraPanel.mjs?v=20261230-wheel'),
  import('./js/features/dragBroker.mjs?v=20260919-strip')])
  .then(([{createAnimaLoraPanel, comfyuiLoraSource}, {dragBrokerFor}]) => {
    animaLoraPanel = createAnimaLoraPanel({
      document, window, broker: dragBrokerFor(document, window),
      onOpenSetup: () => { openApiPopup(); switchSetupTab('anima'); },
      onStateChange: () => { moduleLauncherControl?.updateState(); syncAnimaModelManageButton(); },
      // PNG 칸 · [히스토리] 후보에 올리면 크게 - Artist Thumbnail(리모컨)의 확대 보기 그대로(창 옆, 같은 자리 규칙)
      zoom: {
        show: (target, info, anchorRect) => remoteController?.showZoomBeside?.(target, info, anchorRect),
        hide: () => remoteController?.hideZoom?.(),
      },
    });
    animaLoraPanel.init();
    animaLoraPanel.setMode(currentMode || modeSelect?.value || '');
    comfyuiLoraPanel = createAnimaLoraPanel({
      document, window, broker: dragBrokerFor(document, window), source: comfyuiLoraSource,
      getTarget: comfyuiLoraTarget,
      onStateChange: () => moduleLauncherControl?.updateState(),
      onWords: () => tagAssist?.refreshLoraRows?.(),
      zoom: {
        show: (target, info, anchorRect) => remoteController?.showZoomBeside?.(target, info, anchorRect),
        hide: () => remoteController?.hideZoom?.(),
      },
    });
    comfyuiLoraPanel.init();
    comfyuiLoraPanel.setMode(currentMode || modeSelect?.value || '');
  })
  .catch(error => {
    console.error('Failed to initialize ANIMA LoRA panel', error);
  });
// 외부 LoRA 목록이 지금 걸리는가(서버의 core/comfyui_loras.applies_to 와 같은 조건). 커스텀은 서버가 그래프를 보고 준 답을 쓴다.
function comfyuiLoraTarget() {
  const custom = comfyuiWorkflowState?.has_custom ? comfyuiWorkflowState.lora_target : null;
  const reason = comfyuiWorkflowState?.has_custom
    ? (custom ? custom.reason : '워크플로우를 확인하지 못했습니다.')
    : (comfySamplingModeStored === 'anima' ? '' : '기본 워크플로우에서는 ANIMA 에서만 적용합니다.');
  return {
    applies: isExternalComfyMode() && !reason,
    reason,
    existing: custom?.loras || 0,
    model: isComfyUiFreeWorkflowActive() ? '' : (paramEls.model?.value || ''),
    server: String(setupController?.getApiStatus?.()?.comfyui_url || ''),
  };
}
// ANIMA 모드 PARAMS › Model 줄의 [Manage](사용자 지정 09-30) — 모델 폴더 열기 · 내장 ComfyUI 새로고침으로 모델 갱신.
// 단추는 관리형 ANIMA 일 때만 보인다(syncAnimaModelManageButton — params 적용부 · LoRA 창의 상태 변화가 부른다).
let animaModelManage = null;
import('./js/features/animaModelManage.mjs?v=20260930-model1')
  .then(({createAnimaModelManage}) => {
    animaModelManage = createAnimaModelManage({document, window, showToast,
      // 새로 찾음 · 사라짐의 기준 = 지금 Model 칸에 보이는 목록
      getModelOptions: () => Array.from(paramEls.model?.options || []).map(option => option.value),
      // 새로고침 뒤 Model 칸 목록을 새로 받는다(sync = 활성 모드 옵션 새로 고침 + 스키마 재전송) — ANIMA 설정의 모델 폴더와 같은 길
      onModelsChanged: () => { if (ws && ws.readyState === WebSocket.OPEN) ws.send('sync'); }});
  })
  .catch(error => {
    console.error('Failed to initialize ANIMA model manage', error);
  });
// 관리형 ANIMA — 엔진이 켜지는 동안 결과 칸 아래쪽에 ComfyUI 출력을 보이는 임시 콘솔(사용자 지정 09-29). 켜지면 스스로
// 닫힌다. 여는 것은 생성 쪽 감시(watchAnimaEngineStart)가 '엔진 켜는 중' 을 알아챌 때.
let animaEngineConsole = null;
import('./js/features/animaEngineConsole.mjs?v=20260930-reviewfix2')
  .then(({createAnimaEngineConsole}) => {
    animaEngineConsole = createAnimaEngineConsole({document, window});
  })
  .catch(error => {
    console.error('Failed to initialize ANIMA engine console', error);
  });
// 외부 ComfyUI(API 모드) — Generate 가 도는 동안 결과 칸 아래쪽에 ComfyUI 서버 출력(사용자 지정 10-01). 관리형 ANIMA 는 위의
// 기동 콘솔(엔진이 켜지는 동안만)을 쓴다. 여닫는 것은 setGen — 성공이면 '완료' 뒤 스스로 닫히고, 실패면 출력을 남긴다.
let comfyServerConsole = null;
import('./js/features/comfyServerConsole.mjs?v=20261001-comfy-log')
  .then(({createComfyServerConsole}) => {
    comfyServerConsole = createComfyServerConsole({document, window, isActive: () => isExternalComfyMode()});
  })
  .catch(error => {
    console.error('Failed to initialize ComfyUI server console', error);
  });
// API 설정 > 05 AI ASSIST 탭 — Assist · Boost 가 함께 쓰는 앱 llama-server 의 엔진 · 모델 · [CPU 모드 | GPU 모드](09-26).
// 다른 곳의 [AI 모델] 단추(Assist 띠 · Boost 설정)는 window.openAiModelSetup() 으로 이 탭을 연다.
let llmSetupPanel = null;
import('./js/features/llmSetupPanel.mjs?v=20260930-install-repair')
  .then(({createLlmSetupPanel}) => {
    llmSetupPanel = createLlmSetupPanel({document, showToast, setModuleParam});
    llmSetupPanel.init();
  })
  .catch(error => {
    console.error('Failed to initialize AI model setup panel', error);
  });
window.openAiModelSetup = () => {
  openApiPopup();
  switchSetupTab('ai');   // API 설정 > 05 AI ASSIST 탭
};
let updateBanner = null;
const updateBannerReady = import('./js/features/updateBannerControls.mjs?v=20260607-srcupd2')
  .then(({createUpdateBanner}) => {
    updateBanner = createUpdateBanner({document, showToast, confirmDialog: showConfirmDialog});
    updateBanner.init();
  })
  .catch(error => {
    console.error('Failed to initialize update banner module', error);
  });
const generationProgressReady = import('./js/features/generationProgress.mjs?v=20260927-hold')
  .then(({createGenerationProgress}) => {
    generationProgress = createGenerationProgress({
      document,
      window,
      getGenStartTime: () => genStartTime,
      getDurations: () => genDurations,
    });
  })
  .catch(error => {
    console.error('Failed to initialize generation progress module', error);
  });
const promptDrawerReady = import('./js/features/promptDrawer.mjs?v=20260829-mobileclose')
  .then(({createPromptDrawer}) => {
    promptDrawerControl = createPromptDrawer({
      document,
      getWs: () => ws,
      WebSocket,
      mediaQuery: layoutMediaQuery,
    });
  })
  .catch(error => {
    console.error('Failed to initialize prompt drawer module', error);
  });
const eventPresetReady = import('./js/features/eventPresetPanel.mjs?v=20260609-scrollfix1')
  .then(({createEventPresetPanel}) => {
    eventPresetPanel = createEventPresetPanel({
      document,
      promptEdit,
      applyPromptText,
      onPromptEdit,
      getGenerating: () => generating,
      showToast,
      escHtml,
      onGenerateStateChange: updateGenerateButtonMode,
      getGenerationOverrides: () => collectWebUiHiresfixAssistOverrides(currentMode || modeSelect.value || 'NAI'),
    });
    syncPromptTabStateFromDom();
  })
  .catch(error => {
    console.error('Failed to initialize Event Preset panel module', error);
  });
const autoSavePanelReady = import('./js/features/autoSavePanel.mjs?v=20261118-savewin4')
  .then(({createAutoSavePanel}) => {
    autoSavePanel = createAutoSavePanel({
      document,
      window,
      useWindow: saveUsesWindow,
      requestState: () => requestModuleState('auto_save'),
      onDetach: () => detachSaveWindow('auto_save'),
      onClose: () => flushPendingModuleEdit('auto_save'),
      getWs: () => ws,
      WebSocket,
      getCurrentModuleId: () => currentModuleId,
      isModulePopupOpen: () => modulePopup.classList.contains('open'),
      escHtml,
      openModule,
      setModuleParam,
      showToast,
      showAppDialog,
    });
  })
  .catch(error => {
    console.error('Failed to initialize auto save panel module', error);
  });
const saveDirectoryPanelReady = import('./js/features/saveDirectoryPanel.mjs?v=20261118-savewin4')
  .then(({createSaveDirectoryPanel}) => {
    saveDirectoryPanel = createSaveDirectoryPanel({
      document,
      window,
      useWindow: saveUsesWindow,
      requestState: () => requestModuleState('save_directory'),
      onDetach: () => detachSaveWindow('save_directory'),
      onClose: () => flushPendingModuleEdit('save_directory'),
      escHtml,
      openModule,
      setModuleParam,
      showToast,
    });
  })
  .catch(error => {
    console.error('Failed to initialize save directory panel module', error);
  });
const sessionGenerationStatsReady = import('./js/features/sessionGenerationStats.mjs?v=20261106-norate1')
  .then(({createSessionGenerationStats}) => {
    sessionGenerationStats = createSessionGenerationStats({
      statsGenCount,
    });
  })
  .catch(error => {
    console.error('Failed to initialize session generation stats module', error);
  });
const automationPanelReady = import('./js/features/automationPanel.mjs?v=20260530-automation-enh2')
  .then(({createAutomationPanel}) => {
    automationPanel = createAutomationPanel({
      document,
      setModuleParam,
    });
  })
  .catch(error => {
    console.error('Failed to initialize automation panel module', error);
  });
const characterPanelReady = import('./js/features/characterPanel.mjs?v=20261229-enabled')
  .then(({createCharacterPanel}) => {
    characterPanel = createCharacterPanel({
      document,
      escHtml,
      bindTagAssist,
      flushCharacterEdits,
      setModuleParam,
      showPromptDialog,

    });
  })
  .catch(error => {
    console.error('Failed to initialize character panel module', error);
  });
// ⚠️ `?v=` 는 이 파일을 고칠 때마다 **함께 바꾼다.** 안 바꾸면 브라우저가 옛
//    모듈을 계속 쓴다 - 서버가 새 코드를 줘도 import 는 URL 로 캐시된다(실측:
//    ResizeObserver 를 넣었는데 새로고침해도 안 붙었다).
const characterQuickPanelReady = import('./js/features/characterQuickPanel.mjs?v=20261230-pages')
  .then(({createCharacterQuickPanel}) => {
    characterQuickPanel = createCharacterQuickPanel({
      document, escHtml,
      // 가상 캐릭터 프롬프트가 켜져 있으면 인페인트 세션으로 돌린다(위 통역기 참조).
      setModuleParam: virtualSetModuleParam,
      onModTextEdit: virtualModTextEdit,
      openCharacterModule: () => openModule('character'),
      getResolution: () => currentResolutionWH(),
      // Rnd Res 중에는 해상도가 매 생성마다 바뀐다 - POS 를 AUTO 로 잠근다.
      isRandomResolution: () => !!qRndRes?.classList.contains('on'),
      // 가상 캔버스가 결과 뷰어를 차지하고 있으면 POS 무대는 그 위에 겹쳐 선다.
      getCanvasStage: () => inpaintCanvasControl?.stageRect?.() || null,
      // POS 는 캔버스 좌표계다 - 결과 보기에서 들어오면 편집 모드로 되돌린다.
      ensureCanvasEditMode: () => inpaintCanvasControl?.ensureEditMode?.(),
      restoreCanvasViewMode: () => inpaintCanvasControl?.restoreViewModeAfterPos?.(),
      // ⚠️ 이걸 빠뜨려서 자동완성이 **통째로 죽어 있었다.** 패널 쪽 배선은 있었지만
      //    기본값이 빈 함수라 아무 일도 안 일어났다 - 오류도 안 난다.
      bindTagAssist,
      showToast,
      // Find 의 [생성 설정] - Characters 탭의 그 캐릭터 상세(Prefix · Postfix)를 연다(사용자 지시 2026-10-19).
      openCharacterPage: (group, character) => {
        switchRightTab('characters');
        void characterViewerReady.then(() => characterViewerControl?.openCharacter?.(group, character));
      },
      // Find ⚙ = 떠 있는 Character 생성 설정 창(사용자 지시 2026-10-21 · PE 창처럼 따로 뺀다).
      openGenSettings: () => openCharacterGenSettings(),
    });
    syncCharacterQuickPanelVisibility();
    // ⚠️ 여기서 메인 캐시를 바로 그리면 안 된다 - 이 import 는 늦게 끝나서, 이미 열려
    //    있는 인페인트 세션의 가상 캐릭터를 메인 0명으로 덮는다(사용자 제보).
    renderCharacterQuickPanel();
  })
  .catch(error => {
    console.error('Failed to initialize character quick panel module', error);
  });
// REF & VIBE - Character Reference · Vibe Transfer 를 한 창에서(사용자 지시 2026-10-23). 런처 단추 · 결과 우클릭 ·
// 메타데이터 복원 · 요약 칩은 전부 openModule 을 지나고, openModule 이 이 창으로 돌린다.
const refVibeWindowReady = import('./js/features/refVibeWindow.mjs?v=20261212-r2')
  .then(({createRefVibeWindow}) => {
    refVibeWindow = createRefVibeWindow({
      document, window, escHtml, setModuleParam,
      getModuleState: moduleId => moduleStateCache.get(moduleId),
      requestModuleState,
      loadDraggablePanel: () => import('./js/features/draggablePanel.mjs?v=20260926-childalign')
        .then(module => module.createDraggablePanel),
      uploadImage: (moduleId, file, options) => imageModulePanelsReady
        .then(() => imageModulePanels?.uploadImage(moduleId, file, options)),
      pasteImage: (moduleId, options) => imageModulePanelsReady
        .then(() => imageModulePanels?.pasteImage(moduleId, options)),
      importVibeFile,
      // 모델 판단은 능력값 한 곳(`naiModelToolUnsupported`)으로 - V5 를 켤 때 화면은 그대로 둔다.
      // 내장 ANIMA 에서는 Char Ref 만(Ref Adapter v2 · 사용자 지정 2026-11-05 - Vibe 는 창에서 아예 뺀다)
      isToolUnsupported: moduleId => (isAnimaManagedMode() ? moduleId !== 'character_reference'
        : String(currentMode || modeSelect?.value || 'NAI').toUpperCase() !== 'NAI'
          || naiModelBlocksReference() || naiModelToolUnsupported(moduleId)),
      isAnima: () => isAnimaManagedMode(),
      usesRefCalls: () => promptUsesRefCalls(),
      installRefAdapter: () => fetch('/api/anima-engine/ref-adapter/install', {
        method: 'POST', headers: {'Content-Type': 'application/json'}, body: '{}',
      }).then(response => response.json().catch(() => ({})).then(data => {
        if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
        return data;
      })),
      // 선행 고정(PE pre_prompt) - 11-05 판 [불러오기] 가 남긴 (character at center: …) 덩어리를 찾고 걷는다
      // (11-06 부터 캐릭터 프롬프트는 생성할 때 백엔드가 싣는다).
      // ⚠️ PE 상태를 아직 못 받았으면 null - 빈 글로 보고 쓰면 사용자의 선행 고정이 통째로 지워진다.
      readPrefix: () => {
        if (typeof slashPeState().pre_prompt !== 'string') {
          try { requestModuleState('prompt_engineering'); } catch (_) {}
          return null;
        }
        return peFieldText('pre_prompt');
      },
      writePrefix: text => slashPeSetField('pre_prompt', text),
      getSampler: () => String(paramEls.sampler?.value || ''),
      isInteractive: () => !!interactivePanel?.isActive?.(),
      showToast,
      confirmDialog: showConfirmDialog,
      promptDialog: showPromptDialog,
      fetchFn: window.fetch.bind(window),
      onLayout: () => positionReferenceInsetBadge(),
    });
    syncRefVibePillVisibility();
  })
  .catch(error => {
    console.error('Failed to initialize REF & VIBE window', error);
  });
// REFERENCE bypass 체크박스는 프롬프트에 `ref:` 호출이 있을 때만 보인다(사용자 2026-11-25) - 메인 · 앞뒤 고정 · 캐릭터.
// 호출 판정은 서버(is_ref_token)와 같게 - 쉼표 조각의 맨 앞 4글자 · 조각 안 줄바꿈은 서버가 지운다(리뷰 #9).
function textHasRefCall(text) {
  return String(text || '').split(',').some(piece => piece.replace(/[\r\n]/g, '').trim().slice(0, 4).toLowerCase() === 'ref:');
}
function promptUsesRefCalls() {
  const texts = [promptEdit?.value, peFieldText('pre_prompt'), peFieldText('post_prompt')];
  // 캐릭터는 퀵 패널이 그리는 것(인페인트 세션 · 인셋의 가상 캐릭터 포함 - 리뷰 #7)
  const characters = quickPanelCharacterState()?.characters;
  if (Array.isArray(characters)) characters.forEach(c => texts.push(c?.prompt));
  return texts.some(textHasRefCall);
}
// 칸을 고칠 때마다(메인 · 앞뒤 고정 · 퀵 패널 · 캐릭터 창 모두 input 이 올라온다) 알약을 다시 칠한다 - 바뀔 때만.
let refCallsShown = null;
function syncRefBypassVisibility(event) {
  // ⚠️ 체크박스 자신의 input 은 건너뛴다 - 다시 칠하면 change 전에 서버 값으로 되돌아가 반대 값이 갔다(리뷰 #1)
  if (event && event.target instanceof Element && event.target.closest('[data-rvp-bypass]')) return;
  const uses = promptUsesRefCalls();
  if (uses === refCallsShown) return;
  refCallsShown = uses;
  refVibeWindow?.paintPill();
}
document.addEventListener('input', syncRefBypassVisibility, true);
// Character 생성 설정 창 - Find ⚙ 가 연다. 값은 Characters 탭의 Prefix · Postfix 와 같다(서로 맞춘다).
let characterGenSettings = null;
let characterGenSettingsReady = null;
function openCharacterGenSettings() {
  return ensureCharacterGenSettings().then(control => control?.toggle());
}
// 고른 캐릭터 = 생성 설정 창의 가상 슬롯(사용자 결정 2026-10-22). 창이 닫혀 있어도 담아 둔다 - 열면 보인다.
window.addEventListener('naia:character-picked', event => {
  const {group, character, variant = ''} = event.detail || {};
  if (group && character) void ensureCharacterGenSettings().then(control => control?.setCharacter(group, character, variant));
});
function ensureCharacterGenSettings() {
  if (!characterGenSettingsReady) {
    characterGenSettingsReady = import('./js/features/characterGenSettingsWindow.mjs?v=20261022-r3')
      .then(({createCharacterGenSettingsWindow}) => {
        characterGenSettings = createCharacterGenSettingsWindow({
          document, window, escHtml, showToast,
          loadPeQuickEdit: () => import('./js/features/peQuickEdit.mjs?v=20261010-escsave')
            .then(module => module.createPeQuickEdit),
          loadDraggablePanel: () => import('./js/features/draggablePanel.mjs?v=20260926-childalign')
            .then(module => module.createDraggablePanel),
          // PE 창과 같은 색 규칙 · 같은 자동완성.
          attachHighlight: (textarea, overlay) => attachPromptHighlight(textarea, overlay, {palette: 'pe'}),
          bindAssist: (textarea, options) => bindTagAssist(textarea, options),
          onSaved: options => characterViewerControl?.syncOptions?.(options),
          openCharacterPage: () => {
            switchRightTab('characters');
            void characterViewerReady.then(() => characterViewerControl?.openCharacter?.('vocaloid', 'hatsune miku'));
          },
          getActions: () => characterQuickPanel?.characterActions || characterActionsWhenReady,
          // 조각이 떠 있는 창으로 갔다 - Characters 창의 서랍은 비었으니 닫는다.
          onMoved: where => { if (where === 'window') characterWindow?.closeDrawer?.(); },
        });
        return characterGenSettings;
      })
      .catch(error => {
        characterGenSettingsReady = null;
        console.error('Failed to initialize character generation settings window', error);
        showToast('생성 설정 창을 열지 못했습니다.', 'error');
        return null;
      });
  }
  return characterGenSettingsReady;
}
// 조건부 프롬프트 창(사용자 지정 2026-09-26: 새 플로팅 스타일 + 컴팩트). Search 창과 같은 방식으로
// 두 모듈에 **같은 요소**를 넘긴다 - 창은 품고, 패널은 그 안에 그린다. 프리셋은 동반 창 요소.
const conditionalHost = document.createElement('div');
const conditionalPresetHost = document.createElement('div');
// Test Rules / Simulation 결과 창의 본문(창 옆 동반 창).
const conditionalSimHost = document.createElement('div');
const conditionalPromptWindowReady = import('./js/features/conditionalPromptWindow.mjs?v=20260926-childalign')
  .then(({createConditionalPromptWindow}) => {
    conditionalPromptWindow = createConditionalPromptWindow({
      document,
      window,
      host: conditionalHost,
      presetHost: conditionalPresetHost,
      simHost: conditionalSimHost,
      escHtml,
      onShow: () => requestConditionalWindowState(),
      // 닫을 때 0.5초 대기 중인 Legacy 편집을 보낸다(예전 closeModule 이 하던 일).
      onHide: () => flushPendingModuleEdit('conditional_prompt'),
      onVisibilityChange: () => updateModuleBtnState(),
      onPresetsVisibility: open => conditionalPromptPanel?.syncPresetsToggle?.(open),
    });
  })
  .catch(error => {
    console.error('Failed to initialize conditional prompt window', error);
  });
const conditionalPromptPanelReady = import('./js/features/conditionalPromptPanel.mjs?v=20261004-snapshot')
  .then(({createConditionalPromptPanel}) => {
    conditionalPromptPanel = createConditionalPromptPanel({
      document,
      escHtml,
      onModTextEdit,
      setModuleParam,
      bindTagAssist,
      confirmDialog: showConfirmDialog,
      moduleBody: conditionalHost,
      presetHost: conditionalPresetHost,
      simHost: conditionalSimHost,
      showSimulation: () => Boolean(conditionalPromptWindow && conditionalPromptWindow.showSimulation()),
      togglePresets: () => Boolean(conditionalPromptWindow && conditionalPromptWindow.togglePresets()),
      isPresetsOpen: () => Boolean(conditionalPromptWindow && conditionalPromptWindow.isPresetsOpen()),
    });
  })
  .catch(error => {
    console.error('Failed to initialize conditional prompt panel module', error);
  });
const eventStreamPanelReady = import('./js/features/eventStreamPanel.mjs?v=20261107-acsearch1')
  .then(({createEventStreamPanel}) => {
    eventStreamPanel = createEventStreamPanel({
      document,
      escHtml,
      setModuleParam,
      runStorytellerCycle,
      bindTagAssist,
      getApiMode: () => currentMode || modeSelect?.value || '',
    });
  })
  .catch(error => {
    console.error('Failed to initialize event stream panel module', error);
  });
const wildcardPanelReady = import('./js/features/wildcardPanel.mjs?v=20260704-wc-folder2')
  .then(({createWildcardPanel}) => {
    wildcardPanel = createWildcardPanel({
      document,
      escHtml,
      renderInlineBrowser: () => wildcardManagerPanel?.renderInlineBrowser(),
    });
  })
  .catch(error => {
    console.error('Failed to initialize wildcard panel module', error);
  });
let pendingExtLauncherItems = null;
function setExtensionLauncherItems(items, onClick) {
  if (moduleLauncherControl && typeof moduleLauncherControl.setExtensionItems === 'function') {
    moduleLauncherControl.setExtensionItems(items, onClick);
    // setExtensionItems → render() 가 leaf 버튼을 통째로 다시 그려 char-active/vibe-active/
    // auto-active 클래스를 날린다(그 후 updateCharacter 등은 모듈 상태 도착 때만 재호출). 확장
    // 리로드가 이 순서로 끼면 요약(Activated:)은 moduleBadges 캐시라 유지되지만 "NAI 전용
    // 도구"/Automation 카테고리 버튼은 비활성으로 보였다(Bug 1). 캐시 상태를 replay해 복원.
    replayLauncherModuleStates();
    moduleLauncherControl.updateState();
    refillLauncherSettingControls();
    return;
  }
  pendingExtLauncherItems = {items, onClick}; // 런처 모듈 초기화 후 flush
}

// 런처를 다시 그리면(첫 그리기 · 확장 항목 갱신) 런처 안의 설정 칸이 **빈 채로 새로** 생긴다 -
// 들고 있는 상태로 다시 채운다. 다시 그리는 길이 둘이라 여기 한 곳에 모은다.
// (2026-11-07: 확장 갱신 길이 이 일을 안 해서, 켜 둔 NAI 해상도 프리셋이 '꺼짐 · 빈 목록'으로 보였다.)
// WEBUI/COMFYUI 해상도 프리셋의 상태는 index.html 의 p*ResolutionPreset* 칸이 들고 있다(런처 칸은 사본).
function refillLauncherSettingControls() {
  ensureResolutionPresetOptions();
  for (const mode of ['WEBUI', 'COMFYUI']) {
    const state = activeResolutionPresetState(mode);
    if (state) syncResolutionPresetControls(mode, state.enabled, state.preset);
  }
  syncNaiResolutionBandControls();
  updateWebUiHiresfixAssistControls();
}
const extensionsPanelReady = import('./js/features/extensionsPanel.mjs?v=20260831-extupdate')
  .then(({createExtensionsUi}) => {
    extensionsPanel = createExtensionsUi({
      document,
      escHtml,
      setModuleParam,
      showToast,
      requestState: () => requestModuleState('extensions'),
      setLauncherItems: setExtensionLauncherItems,
      openExternalUrl: openUrlInSystemBrowser,
      confirmDialog: showConfirmDialog,
    });
    if (lastExtensionsState) extensionsPanel.onState(lastExtensionsState);
  })
  .catch(error => {
    console.error('Failed to initialize extensions UI module', error);
  });
// Settings > Global > 폰트. 저장된 선택 자체는 index.html 의 인라인 부트 스크립트가
// 이미 적용해 둔 상태이고, 여기서는 UI 를 붙이고 서버 폰트 목록을 채운다.
let fontSettingsPanel = null;
const fontSettingsPanelReady = import('./js/features/fontSettingsPanel.mjs?v=20260722-font2')
  .then(({createFontSettingsPanel}) => {
    fontSettingsPanel = createFontSettingsPanel({
      document,
      localStorage,
      escHtml,
      showToast,
      confirmDialog: showConfirmDialog,
    });
    fontSettingsPanel.init();
  })
  .catch(error => {
    console.error('Failed to initialize font settings panel module', error);
  });

// Settings > Global > 생성 > 로컬 생성 시간 제한(ComfyUI · WEBUI · 초 · 0 = Off). 값은 서버가 쥔다 -
// options 메시지로 받아 그리고(syncOptions), 바꾸면 같은 set_option 명령으로 보낸다.
var localTimeoutSetting = null;
var lastLocalTimeoutSeconds = null;
import('./js/features/localTimeoutSetting.mjs?v=20261124-localtimeout')
  .then(({createLocalTimeoutSetting}) => {
    localTimeoutSetting = createLocalTimeoutSetting({
      root: $('localTimeoutSetting'),
      send: (key, value) => {
        if (ws && ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify({type: 'set_option', key, value}));
        else showToast('서버와 연결되지 않아 저장하지 못했습니다', 'error');
      },
    });
    if (lastLocalTimeoutSeconds !== null) localTimeoutSetting.sync(lastLocalTimeoutSeconds);
  })
  .catch(error => console.error('Failed to initialize local timeout setting', error));

// Settings > Global > UI 확대 · 축소. 배율의 주인은 앱 껍데기다(Ctrl+± · Ctrl+휠과 같은 값) -
// 이 화면은 그 값을 비추고, 고르면 껍데기에 청한다. 브라우저 탭 · 옛 껍데기에서는 슬라이더가 꺼진다.
import('./js/features/uiZoomSetting.mjs?v=20261010-uizoom')
  .then(({createUiZoomSetting}) => {
    createUiZoomSetting({document, root: $('uiZoomSetting'), shell: window.naiaShell || null, showToast});
  })
  .catch(error => console.error('Failed to initialize UI zoom setting', error));
const wildcardManagerPanelReady = import('./js/features/wildcardManagerPanel.mjs?v=20260704-wc-folder2')
  .then(({createWildcardManagerPanel}) => {
    wildcardManagerPanel = createWildcardManagerPanel({
      document,
      moduleBody,
      modulePopup,
      escHtml,
      setModuleParam,
      showToast,
      closeAuxiliaryPopups,
      positionFloatingPanel,
      confirmDialog: showConfirmDialog,
      promptDialog: showPromptDialog,
    });
  })
  .catch(error => {
    console.error('Failed to initialize wildcard manager panel module', error);
  });
const instantWildcardPanelReady = import('./js/features/instantWildcardPanel.mjs?v=20261213-audit')
  .then(({createInstantWildcardPanel}) => {
    instantWildcardPanel = createInstantWildcardPanel({
      document,
      window,
      escHtml,
      setModuleParam,
      bindTagAssist,
      showToast,
      confirmDialog: showConfirmDialog,
      promptDialog: showPromptDialog,
    });
  })
  .catch(error => {
    console.error('Failed to initialize instant wildcard panel module', error);
  });
const e621Host = document.createElement('div');
const e621WindowReady = e621UsesWindow
  ? import('./js/features/e621Window.mjs?v=20261005-e621compact')
    .then(({createE621Window}) => {
      e621Window = createE621Window({
        document,
        window,
        host: e621Host,
        escHtml,
        onShow: () => requestModuleState('e621_event'),
        onHide: () => flushPendingModuleEdit('e621_event'),
        onVisibilityChange: () => updateModuleBtnState(),
        // 머리줄의 [작게 보기] - 창은 폭을 바꾸고, 배치는 패널이 바꾼다.
        onCompactChange: compact => { if (e621EventPanel) e621EventPanel.setCompact(compact); },
      });
    })
    .catch(error => {
      console.error('Failed to initialize E621 research window', error);
    })
  : Promise.resolve();
// 패널은 창이 만들어진 뒤에 만든다 - 작게 보기에서 설명이 나가는 옆 창(e621Window.detail)을 받아야 한다.
const e621EventPanelReady = Promise.all([import('./js/features/e621EventPanel.mjs?v=20261007-benchstar'), e621WindowReady])
  .then(([{createE621EventPanel}]) => {
    e621EventPanel = createE621EventPanel({
      document,
      escHtml,
      setModuleParam,
      showToast,
      bindTagAssist,
      // 검색칸의 자동완성은 E621 사전에서만 찾는다 - 답은 autocomplete_result(source: 'e621')로 온다.
      requestSuggest: (query, requestId, limit) => {
        if (ws && ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify({type: 'autocomplete', query, source: 'e621', requestId, limit}));
      },
      moduleBody: e621UsesWindow ? e621Host : null,
      floatDetail: e621Window ? e621Window.detail : null,
    });
    if (e621Window) e621EventPanel.setCompact(e621Window.isCompact());
  })
  .catch(error => {
    console.error('Failed to initialize E621 event panel module', error);
  });
const imageModulePanelsReady = import('./js/features/imageModulePanels.mjs?v=20261125-v5pr2')
  .then(({createImageModulePanels}) => {
    imageModulePanels = createImageModulePanels({
      document,
      moduleBody,
      escHtml,
      setModuleParam,
      showToast,
      openModule,
      getCurrentModuleId: () => currentModuleId,
      fetchFn: window.fetch.bind(window),
      useNativeClipboardFallback: () => canUseHostClipboardBridge,
      modulePopup,
      positionFloatingPanel,
      confirmDialog: showConfirmDialog,
      promptDialog: showPromptDialog,
      // 캐릭터 에셋의 프롬프트를 Interactive 슬롯으로 나눠 넣을 때만 쓴다.
      // 게터로 넘기는 이유는 이 패널이 Interactive 패널보다 먼저 만들어지기 때문이다.
      getInteractivePanel: () => interactivePanel,
    });
  })
  .catch(error => {
    console.error('Failed to initialize image module panels', error);
  });
// 인페인트 프롬프트 스왑(사용자 지정 2026-11-03) - 칩 줄 + 설정 창. 상태는 img2img 모듈 상태를 그대로 읽는다.
let inpaintPromptSwap = null;
const inpaintPromptSwapReady = import('./js/features/inpaintPromptSwap.mjs?v=20261106-rv68b')
  .then(({createInpaintPromptSwap}) => {
    inpaintPromptSwap = createInpaintPromptSwap({
      document, window, escHtml, showToast,
      loadDraggablePanel: () => import('./js/features/draggablePanel.mjs?v=20260926-childalign')
        .then(module => module.createDraggablePanel),
      getSession: () => {
        const state = moduleStateCache.get('img2img');
        return state && state.active ? state : null;
      },
      getPresets: () => lastPromptEngineeringState?.preset_summaries || [],
      // 스왑이 덮는 것은 메인 · 네거티브뿐이다 - 그 대기분만 꺼내고, 캐릭터 칸 대기분은 지금 보낸다.
      takePendingEdit: () => {
        const pending = pendingModuleEdit;
        if (!pending || pending.moduleId !== 'img2img') return null;
        if (pending.key !== 'main_prompt' && pending.key !== 'negative_prompt') {
          flushPendingModuleEdit('img2img');
          return null;
        }
        discardPendingModuleEdit('img2img');
        // 버린 네거티브 편집은 '서버가 아직 안 돌려준 글' 표식도 함께 내린다 - 남겨 두면 스왑 결과가 와도
        // 칸이 그 글을 지키느라 옛 글을 보여 주고, 생성은 새 서버 값으로 나간다(Codex 리뷰 11-06 M2).
        // 대신 스왑이 끝날 때까지는 꺼낸 글을 칸이 지킨다(sessionNegHeld · NEW-3).
        if (pending.key === 'negative_prompt') {
          sessionNegSent = null;
          sessionNegHeld = String(pending.value ?? '');
        }
        swapHeldEdit = {key: pending.key, typed: false};
        return pending;
      },
      // 스왑이 끝났다(성공 · 실패 모두, 실패면 restorePendingEdit 뒤) - 지키던 표식을 내리고 지금 서버 값에 맞춘다.
      releasePendingEdit: () => {
        swapHeldEdit = null;
        if (sessionNegHeld === null) return;
        sessionNegHeld = null;
        applyVirtualNegative(virtualCharacterSession());
      },
      restorePendingEdit: pending => {
        if (!pending) return;
        // 적용을 기다리는 사이 같은 칸을 **사용자가** 더 쳤으면 그 글이 지금의 의사다 - 꺼내 둔 옛 글로 덮지 않는다.
        // ⚠️ 칸의 값으로 견주지 않는다 - 그사이 온 옛 상태로 팝업이 다시 그려지면 값만 바뀌고 친 것은 없다(R1).
        if (swapHeldEdit?.typed) return;
        const value = String(pending.value ?? '');
        const popupField = document.getElementById(pending.key === 'main_prompt' ? 'img2imgMainPrompt' : 'img2imgNegativePrompt');
        if (popupField && popupField.value !== value) popupField.value = value;
        const sessionBox = pending.key === 'negative_prompt' ? document.getElementById('sessionNegEdit') : null;
        if (sessionBox && sessionBox.value !== value) sessionBox.value = value;
        if (pending.key === 'negative_prompt') {
          sessionNegSent = String(pending.value ?? '');
          sessionNegSentAt = Date.now();
        }
        sendPendingModuleEdit(pending);
      },
    });
    // 최근 칩이 바뀌면 지금 떠 있는 두 자리를 다시 그린다.
    inpaintPromptSwap.setOnRecentChange(() => {
      inpaintPromptSwap.renderInto($('inpaintSwapRow'), virtualCharacterSession());
      const state = moduleStateCache.get('img2img');
      if (state && currentModuleId === 'img2img') img2imgPanel?.render?.(state);
    });
  })
  .catch(error => {
    console.error('Failed to initialize inpaint prompt swap', error);
  });
const img2imgPanelReady = import('./js/features/img2imgPanel.mjs?v=20261114-i2iclose')
  .then(({createImg2ImgPanel}) => {
    img2imgPanel = createImg2ImgPanel({
      document,
      moduleBody,
      escHtml,
      setModuleParam,
      onModTextEdit,
      flushPendingModuleEdit,
      showToast,
      bindTagAssist,
      // V3 인페인트는 디노이징 미지원 → 강도 슬라이더 숨김(백엔드 img2img.strength 게이트와 동일 기준).
      hideInpaintStrength: () => naiModelBlocksReference(),
      isOpen: () => currentModuleId === 'img2img',
      renderPromptSwap: state => inpaintPromptSwap?.rowHtml(state) || '',
    });
  })
  .catch(error => {
    console.error('Failed to initialize Img2Img panel', error);
  });
const refinePanelReady = import('./js/features/refinePanel.mjs?v=20261107-acsearch1')
  .then(({createRefinePanel}) => {
    refinePanelControl = createRefinePanel({
      document,
      container: refineView,
      escHtml,
      getWs: () => ws,
      WebSocket,
      enterMode: refineEnterMode,
      exitMode: refineExitMode,
      bindTagAssist,
      showToast,
    });
  })
  .catch(error => {
    console.error('Failed to initialize refine panel module', error);
  });
const tagSearchReady = import('./js/features/tagSearch.mjs?v=20260609-scrollfix1')
  .then(({createTagSearchController}) => {
    tagSearchController = createTagSearchController({
      document,
      input: tagSearchInput,
      results: tagSearchResults,
      promptEdit,
      escHtml,
      getWs: () => ws,
      WebSocket,
      onPromptEdit: onPromptAuthoredEdit,
    });
  })
  .catch(error => {
    console.error('Failed to initialize tag search module', error);
  });
const mobileViewportReady = import('./js/features/mobileViewport.mjs?v=20261106-rv1')
  .then(({createMobileViewportController}) => {
    mobileViewportControl = createMobileViewportController({
      window,
      document,
      isPC: layoutMediaQuery,
      relayoutFloatingPanels,
      positionTagTooltip,
      getTagTooltip,
    });
  })
  .catch(error => {
    console.error('Failed to initialize mobile viewport module', error);
  });
// Search | Tag Filter 리모컨 창. 검색 화면은 이제 공용 모듈 팝업(#modulePopupBody)이 아니라 이
// 창의 위층(searchHost)에 그린다 - 요소는 여기서 **동기로** 만들어 두 모듈에 같은 것을 넘긴다.
const searchHost = document.createElement('div');
searchHost.className = 'search-host';
// Custom Parquets 카드 그리드 - 검색 창 옆 동반 창에 붙는다(searchQuickWindow). 두 모듈에 같은 요소를 넘긴다.
const parquetLibraryHost = document.createElement('div');
let searchQuickWindow = null;
// 이벤트 압축 창(사용자 지시 2026-10-23) - Tag Filter [⇊ 이벤트] 가 연다. 처음 열 때 만든다.
let eventCompressWindow = null;
function paintEventCompressButton(state) {
  const button = document.getElementById('tagFilterEventCompressBtn');
  if (button) button.classList.toggle('is-on', !!(state && state.enabled));
}
function openEventCompressWindow() {
  import('./js/features/eventCompressWindow.mjs?v=20261025-evcsync3').then(({createEventCompressWindow}) => {
    if (!eventCompressWindow) {
      eventCompressWindow = createEventCompressWindow({
        document, window, escHtml, showToast,
        setPeOption: (key, checked) => setPromptEngineeringOption(key, checked),
        toggleRating: r => toggleRating(r),
        activeRatings: () => [...document.querySelectorAll('.tag-filter-rating-row .rating-btn.active')]
          .map(button => button.dataset.r).filter(Boolean),
        onStateChange: paintEventCompressButton,
        // 처음 뜰 자리 = Search 창 오른쪽(사용자 지정 2026-10-23 - Search 창 안에는 자리가 없다).
        anchorRect: () => document.getElementById('tagFilterEventCompressBtn')?.closest('.dragpanel')?.getBoundingClientRect() || null,
        // 커밋 되돌리기 = Tag Filter [재적용] 그대로(사용자 지시 2026-10-23 - Quick Filter 의 재적용과 같게).
        canReapply: () => !!document.getElementById('tagFilterReapplyBtn') && !document.getElementById('tagFilterReapplyBtn').hidden,
        reapplyTagFilter: () => {
          const button = document.getElementById('tagFilterReapplyBtn');
          if (!button || button.hidden) return false;
          button.click();
          return true;
        },
        // [랜덤] [생성] 이 메인 Random · Generate 와 같은 파라미터를 싣게(해상도 · Rnd Res · Auto Res 포함).
        generationParams: () => _collectCurrentParams(),
        // [↑↑풀링] = 파켓 불러오기와 같은 WS 명령 - 답(search_state · loaded)이 Tag Filter 칩을 새 풀에 다시 건다.
        poolToSearch: (commitToken) => {
          if (!ws || ws.readyState !== WebSocket.OPEN) return false;
          ws.send(JSON.stringify({type: 'event_compress_pool', commit_token: commitToken || ''}));
          return true;
        },
      });
    }
    eventCompressWindow.toggleOpen();
  }).catch(error => showToast(`이벤트 압축 창을 열지 못했습니다: ${error.message || error}`, 'error'));
}
let temporarySearchPreview = null;
let temporarySearchLoading = false;
let temporarySearchWorkspace = 'normal';
let temporarySearchState = null;
async function openTemporarySearchPreview() {
  if (temporarySearchLoading) return;
  temporarySearchLoading = true;
  try {
    await Promise.all([searchPanelReady, quickFilterReady, refinePanelReady]);
    if (!temporarySearchPreview) {
      const {createTemporarySearchPreview} = await import('./js/features/temporarySearchPreview.mjs?v=20260926-temp-live2');
      temporarySearchPreview = createTemporarySearchPreview({
        document, showToast, getWs: () => ws,
        getSource: () => searchQuickWindow,
        getSearch: () => searchPanelControl,
        getQuickFilter: () => quickFilter,
        getRefine: () => refinePanelControl,
      });
      if (temporarySearchState) temporarySearchPreview.onState(temporarySearchState);
    }
    await temporarySearchPreview.toggle();
  } catch (error) {
    console.error('Failed to open temporary search preview', error);
    temporarySearchPreview?.disconnected();
    showToast('임시 검색 창을 열지 못했습니다.', 'error');
  } finally { temporarySearchLoading = false; }
}
const searchQuickWindowReady = import('./js/features/searchQuickWindow.mjs?v=20261023-evc4')
  .then(({createSearchQuickWindow}) => {
    searchQuickWindow = createSearchQuickWindow({
      document,
      window,
      searchHost,
      libraryHost: parquetLibraryHost,
      onLibraryVisibility: open => { if (searchPanelControl) searchPanelControl.syncLibraryButton(open); },
      requestSearchState: () => requestModuleState('search'),
      onVisibilityChange: () => updateModuleBtnState(),
      // 심층 검색 = 이 창의 세 번째 층(사용자 결정 2026-09-25). 층이 보이면 준비하고, 창이 닫히면 함께 닫는다.
      onLayerShown: layer => { if (layer === 'refine' && refinePanelControl) refinePanelControl.ensureOpen(); },
      onWindowClose: () => { if (refinePanelControl && refinePanelControl.isOpen()) refinePanelControl.close(); },
      onTemporarySearch: () => { void openTemporarySearchPreview(); },
      confirmDialog: showConfirmDialog,
      // [Filters (N)] 단추의 눌림 표시 = 저장된 필터 창이 열려 있다.
      onPresetsVisibility: open => {
        const button = document.getElementById('tagFilterPresetsBtn');
        if (button) { button.classList.toggle('is-open', open); button.setAttribute('aria-pressed', open ? 'true' : 'false'); }
      },
      escHtml,
    });
  })
  .catch(error => {
    console.error('Failed to initialize search window module', error);
  });
const searchPanelReady = import('./js/features/searchPanel.mjs?v=20261107-acsearch1')
  .then(({createSearchPanel}) => {
    searchPanelControl = createSearchPanel({
      document,
      moduleBody: searchHost,
      searchCountEl,
      isSearchVisible: () => Boolean(searchQuickWindow && searchQuickWindow.isOpen()),
      libraryHost: parquetLibraryHost,
      toggleLibrary: () => { if (searchQuickWindow) searchQuickWindow.toggleLibrary(); },
      showLibrary: () => { if (searchQuickWindow) searchQuickWindow.showLibrary(); },
      isLibraryOpen: () => Boolean(searchQuickWindow && searchQuickWindow.isLibraryOpen()),
      escHtml,
      getWs: () => ws,
      WebSocket,
      getQuickFilter: () => quickFilter,
      getCurrentModuleId: () => currentModuleId,
      bindTagAssist,
      lockTagSurface,
      unlockTagSurface,
      showToast,
    });
  })
  .catch(error => {
    console.error('Failed to initialize search panel module', error);
  });
const chunkPanelReady = import('./js/features/chunkPanel.mjs?v=20260903-tochunkwin')
  .then(({createChunkPanel}) => {
    chunkPanelControl = createChunkPanel({
      // 우클릭 [Add to Chunk] 를 **새 청크 창**으로 보낸다(2026-09-03) - 팝업을 또
      // 만들지 않고 이미 있는 창을 쓴다. 이 줄이 옛 패널의 마지막 일감을 걷어 간다.
      onAddToChunkWindow: async value => {
        await wildcardChunkPopupReady;
        if (!wildcardChunkPopup) { showToast('청크 창을 불러오지 못했습니다.', 'error'); return; }
        void wildcardChunkPopup.addFromSelection(value);
      },
      document,
      panel: chunkPanel,
      moduleBody,
      modulePopup,
      promptEdit,
      getWs: () => ws,
      WebSocket,
      getAcTarget: getTagAssistTarget,
      showToast,
      updateModuleBtnState,
      positionFloatingPanel,
      setModuleParam,
      onPromptEdit: onPromptAuthoredEdit,
      fireModuleOninput: _fireModuleOninput,
      escHtml,
      onTagFilterAdd: (action, tag) => { void addPromptTagToFilter(action, tag); },
      onTagFilterState: tag => (quickFilter ? quickFilter.findTag(tag) : null),
    });
  })
  .catch(error => {
    console.error('Failed to initialize chunk panel module', error);
  });
const danbooruFeedbackReady = import('./js/features/danbooruFeedback.mjs?v=20261230-words')
  .then(({createDanbooruFeedbackController}) => {
    // Auto-Weight 창(2026-12-06 개편) - 미리보기는 지금 메인 프롬프트를 서버 엔진에 돌려 본다.
    danbooruFeedbackControl = createDanbooruFeedbackController({
      document,
      getPrompt: () => $('promptEdit')?.value || '',
      getApiMode: () => modeSelect.value,
    });
  })
  .catch(error => {
    console.error('Failed to initialize Danbooru feedback module', error);
  });
const sequencePresetReady = import('./js/features/sequencePresetPanel.mjs?v=20261107-acsearch1')
  .then(({createSequencePresetPanel}) => {
    sequencePresetControl = createSequencePresetPanel({
      panel: $('sequencePresetPanel'),
      escHtml,
      showToast,
      bindTagAssist,
      getApiMode: () => currentMode || modeSelect?.value || '',
      // 항목을 고르면 메인 Generate 글자가 `#id Generate` 가 된다(사용자 2026-10-18).
      onSelectionChange: () => updateGenerateButtonMode(),
      beforeGenerate: () => settleInsetCharacterEdits(),
      // [라지 (유료)] 를 고르면 Generate 칩 · 상단 알약이 유료를 말한다.
      onSizeChange: () => { updateGenerateButtonMode(); updateAnlasPaidIndicator(); },
    });
    // 패널이 늦게 떴으면 그 전에 온 런 상태(마지막 그룹)를 넘긴다 - '방금 생성' 칸.
    const run = moduleStateCache.get('sequence_run');
    if (run) sequencePresetControl.onRunState?.(run);
  })
  .catch(error => {
    console.error('Failed to initialize Sequence Preset panel', error);
  });
/** 인페인트 도크가 떠 있는 동안 좌하단 알약을 그 **위로** 올린다(사용자 지정).
 *
 *  둘 다 `#resultViewer` 안 `position:absolute; bottom:~; z-index:6` 이라, 도크가
 *  넓어지면(최대 940px, 좁은 화면에선 96%) 알약을 그대로 덮는다.
 *
 *  ⚠️ 도크 높이는 **고정이 아니다** - 접힘/펼침, 줄바꿈에 따라 변한다. 그래서 상수
 *     offset 대신 실측 높이를 CSS 변수로 흘린다. `hidden` 은 높이 0 이라 자연히 0 이
 *     되어, 세션이 없을 때는 알약이 원래 자리로 돌아온다.
 *  ⚠️ `bottom` 에 transition 을 걸지 않는다 - throttle 된 창은 프레임을 안 만들어
 *     기하 애니메이션 시계가 멈춘 채로 남는다([[feedback_transition_gates_content]]).
 */
function syncInpaintDockLift() {
  // ⚠️ `$` 를 쓰지 않는다 - 그 헬퍼는 이 파일 **훨씬 아래**(3300행대)에서 `const` 로
  //    선언돼, 여기서 부르면 TDZ 에 걸린다. 실제로 그렇게 짰다가 app.js 평가가
  //    그 자리에서 멈춰 **뒷부분 전체가 죽었다**(2026-08-28 실측). 선언 순서에
  //    기대지 않는 `document.getElementById` 를 그대로 쓴다.
  const dock = document.getElementById('inpaintCanvasPanel');
  const viewer = document.getElementById('resultViewer');
  if (!dock || !viewer) return;
  const lift = dock.hidden ? 0 : Math.round(dock.getBoundingClientRect().height);
  viewer.style.setProperty('--inpaint-dock-lift', lift ? `${lift + 8}px` : '0px');
}

function watchInpaintDockLift() {
  const dock = document.getElementById('inpaintCanvasPanel');
  if (!dock) return;
  // 크기 변화(접힘/펼침/줄바꿈)와 표시 전환(`hidden`)·내용 교체를 모두 본다.
  // ⚠️ ResizeObserver 는 **프레임 경계에서** 전달된다 - 백그라운드로 밀린 창은
  //    프레임을 안 만들어 영영 안 온다([[feedback_transition_gates_content]]).
  //    MutationObserver 는 마이크로태스크라 그 창에서도 도착한다 - 둘 다 건다.
  new ResizeObserver(syncInpaintDockLift).observe(dock);
  new MutationObserver(syncInpaintDockLift).observe(dock, {
    attributes: true, attributeFilter: ['hidden', 'class'], childList: true,
  });
  syncInpaintDockLift();
}

const inpaintCanvasReady = import('./js/features/inpaintCanvasPanel.mjs?v=20261105-ipm2')
  .then(({createInpaintCanvasPanel}) => {
    inpaintCanvasControl = createInpaintCanvasPanel({
      panel: $('inpaintCanvasPanel'),
      // 화면은 결과 이미지와 같은 자리에 산다 - 컨트롤러(panel)와 스테이지(plane)는
      // 다른 곳에 있고, 둘을 한 모듈이 함께 그린다.
      plane: $('inpaintCanvasPlane'),
      viewer: $('resultViewer'),
      escHtml, setModuleParam, showToast,
      // 프롬프트 복원이 이미지를 고른 뒤 무엇을 되살릴지 묻는다(사용자 지정 2026-09-10).
      showConfirmDialog,
      // V5 는 팝업을 안 여니 조작도 이쪽에 있어야 한다. 다만 **로직은 옮기지 않는다** -
      // 마스크 디코드/슬라이더 디바운스/생성 규약은 img2img 패널이 계속 SSOT 다.
      openMaskEditor: () => img2imgPanel?.openMaskEditor?.(),
      // 도크의 [지우기] 도 에디터의 [초기화] 와 **같은 함수**를 쓴다 - 그쪽만
      // 클라이언트 초안까지 지운다.
      onClearMask: () => img2imgPanel?.clearMask?.(),
      // 캐릭터 에셋 액자(사용자 지정 2026-08-31). 'frame' 은 생성 없이 지금 놓인
      // 그대로, 'generated' 는 인페인트로 메운 뒤 그 결과를 저장한다.
      onSaveCharacterAssetFrame: how => {
        if (how === 'generated') {
          // 생성이 끝나면 그 결과를 저장하도록 표식만 남기고 평소 경로로 보낸다 -
          // 여기서 생성 규약을 한 벌 더 짜면 두 길이 갈린다.
          characterAssetAwaitGenerated = true;
          img2imgPanel?.generate?.();
          showToast('생성이 끝나면 그 결과를 저장 대기로 올립니다.', 'info');
          return;
        }
        stageFramedCharacterAsset();
      },
      onSlider: (key, value) => img2imgPanel?.slider?.(key, value),
      onRepeat: value => img2imgPanel?.repeat?.(value),
      onGenerate: () => img2imgPanel?.generate?.(),
      onClose: () => img2imgPanel?.close?.(),
      // 생성 중이면 [인페인트 생성] 을 잠근다(사용자 지정 2026-08-29).
      isGenerating: () => generating,
      // 캔버스 해상도 목록은 **NAI 밴드와 같은 표**를 쓴다(백엔드가 내려 준 것).
      // 도크가 자기 목록을 따로 들고 있어서 유료권(Large/Wallpaper)이 통째로
      // 빠져 있었다 - 인페인트 도중 유료 해상도로 갈 길이 아예 없었다.
      getResolutionBands: () => naiResolutionBands,
      getFreePixels: () => naiFreeLimits.pixels,
      // 우클릭 메뉴의 [이미지 붙여넣기] - 클립보드를 읽어 붙여넣기 훅(위 onPasteImageBlob)으로 보낸다.
      onRequestPaste: () => {
        if (resultImageInput) resultImageInput.pasteFromClipboard();
        else showToast('Image input is not ready', 'error');
      },
      // Result 패널은 사용자가 손잡이로 높이를 정한다. 캔버스가 열려 있는 동안만
      // 최소 높이를 보장하고, 닫히면 원래 높이로 돌려준다.
    });
    watchInpaintDockLift();
    // ⚠️ 접속 전에 이 모듈을 기다리지 않는다. 새로고침 · 재접속 때 세션 상태가 먼저 오면 위 상태 처리가
    //    `inpaintCanvasControl?.` 에서 조용히 넘어가, 세션은 잠금을 걸었는데 캔버스는 안 그려졌다
    //    (Codex 조사 2026-11-14 F1). 받아 둔 상태를 한 번 더 넣는다.
    const cachedImg2Img = moduleStateCache.get('img2img');
    if (cachedImg2Img) inpaintCanvasControl.handleModuleState?.(cachedImg2Img);
  })
  .catch(error => {
    console.error('Failed to initialize inpaint canvas panel', error);
    inpaintCanvasFailed = true;
    refreshImg2ImgResumeDock();
  });
const inpaintSequenceReady = import('./js/features/inpaintSequencePanel.mjs?v=20261107-acsearch1')
  .then(({createInpaintSequencePanel}) => {
    inpaintSequenceControl = createInpaintSequencePanel({
      panel: $('inpaintSequencePanel'),
      escHtml,
      showToast,
      bindTagAssist,
      getApiMode: () => currentMode || modeSelect?.value || '',
    });
  })
  .catch(error => {
    console.error('Failed to initialize I.Sequence panel', error);
  });
const v5SceneReady = import('./js/features/v5ScenePanel.mjs?v=20261102-aichoice')
  .then(({createV5ScenePanel}) => {
    v5SceneControl = createV5ScenePanel({
      panel: $('v5ScenePanel'),
      escHtml,
      showToast,
      setModuleParam,
      // ⚠️ `window.prompt` 은 **Electron 에서 동작하지 않는다** - 앱 자체 대화상자를 쓴다.
      showPromptDialog,
      showConfirmDialog,
      // 연속 생성용. 패널이 직접 WS 를 몰지 않고 앱의 입구를 빌린다 - 프롬프트 flush·
      // 중복 발사 방지가 이미 거기 들어 있다.
      requestGenerate,
    });
    const cached = moduleStateCache.get('v5_scene');
    if (cached) v5SceneControl.render(cached);
  })
  .catch(error => {
    console.error('Failed to initialize V5 Scene panel', error);
  });
const snapshotReady = import('./js/features/snapshotPanel.mjs?v=20261005-snapreview3')
  .then(({createSnapshotPanel}) => {
    snapshotControl = createSnapshotPanel({
      document,
      escHtml,
      showToast,
      setModuleParam,
      // ⚠️ `window.prompt` 은 **Electron 에서 동작하지 않는다** - 앱 자체 대화상자를 쓴다.
      showPromptDialog,
      showConfirmDialog,
      // 저장 · 불러오기 직전에 밀린 편집을 먼저 보낸다 - 프리셋 전환과 같은 길목이다.
      // ⚠️ 프리셋 쪽(프롬프트 · Prefix · 생성 설정)만 밀면 모자라다. 캐릭터 퀵 패널 · 조건부 규칙도 0.5초 묵혀
      //    보내는데(대기 자리 하나 - `pendingModuleEdit`), 그 안에 [저장] 을 누르면 옛 값이 담겼다
      //    (Codex 리뷰 2026-10-05). 어느 모듈의 것이든 먼저 내보낸다.
      flushEdits: () => {
        flushPendingModuleEdit();
        flushPromptPresetSaveState();
      },
      onSaveAbandoned: request => snapshotSaveControl?.saveAbandoned(request),
    });
    const cached = moduleStateCache.get('snapshot');
    if (cached) snapshotControl.render(cached);
  })
  .catch(error => {
    console.error('Failed to initialize Snapshot panel', error);
  });
// 스냅샷 저장 창(결과 그림 우클릭 > [NAI] 스냅샷 저장). 저장은 Snapshot 창의 입구를 빌린다 -
// 밀린 편집 flush 와 '같은 이름이 있다' 되묻기의 재전송이 거기 들어 있다.
const snapshotSaveReady = snapshotReady
  .then(() => import('./js/features/snapshotSaveWindow.mjs?v=20261005-snapreview3'))
  .then(({createSnapshotSaveWindow}) => {
    snapshotSaveControl = createSnapshotSaveWindow({
      document,
      window,
      escHtml,
      showToast,
      setModuleParam,
      showPromptDialog,
      showConfirmDialog,
      saveSnapshot: (request, options) => snapshotControl?.save(request, options),
    });
    const cached = moduleStateCache.get('snapshot');
    if (cached) snapshotSaveControl.render(cached);
  })
  .catch(error => {
    console.error('Failed to initialize Snapshot save window', error);
  });
const resolutionManagerReady = import('./js/features/resolutionManagerPanel.mjs?v=20260829-mark0')
  .then(({createResolutionManagerPanel}) => {
    resolutionManagerPanel = createResolutionManagerPanel({
      document,
      showToast,
      getApiMode: () => currentMode || modeSelect?.value || '',
      getCurrentResolution: () => paramEls.resolution?.value || qResolution?.value || '',
      onSaved: payload => {
        updateParams({
          schema_only: true,
          api_mode: payload.api_mode || currentMode || modeSelect?.value || '',
          options_resolution: payload.resolutions || [],
          resolution: payload.current_resolution,
        });
      },
    });
  })
  .catch(error => {
    console.error('Failed to initialize resolution manager module', error);
  });
const naiModelManagerReady = import('./js/features/naiModelManagerPanel.mjs?v=20260724-nai-models2')
  .then(({createNaiModelManagerPanel}) => {
    naiModelManagerPanel = createNaiModelManagerPanel({
      document,
      window,
      showToast,
      onStateChanged: payload => {
        const state = payload?.state || {};
        const metadata = [
          ...(Array.isArray(state.built_in) ? state.built_in : []),
          ...(Array.isArray(state.custom) ? state.custom : []),
        ];
        const selectedKey = payload?.model?.key
          || (payload?.selection_reset ? state.default_model : paramEls.model?.value)
          || state.default_model;
        updateParams({
          schema_only: true,
          api_mode: 'NAI',
          options_model: Array.isArray(state.options) ? state.options : [],
          options_model_meta: metadata,
          model: selectedKey,
        });
        if (payload?.model?.key) setParam('model', payload.model.key);
      },
    });
  })
  .catch(error => {
    console.error('Failed to initialize NAI model manager module', error);
  });

function parseParamNumber(value, fallback = null) {
  if (value === undefined || value === null || String(value).trim() === '') return fallback;
  const n = Number(value);
  return Number.isFinite(n) ? n : fallback;
}

function _collectCurrentParams() {
  const p = {};
  const mode = currentMode || modeSelect?.value || 'NAI';
  const parseNumber = parseParamNumber;
  const flagState = key => {
    const el = paramFlags?.querySelector?.(`[data-key="${key}"]`);
    return !!el?.classList.contains('on');
  };
  const randomResolution = flagState('random_resolution') || !!qRndRes?.classList.contains('on');
  const autoFitResolution = flagState('auto_fit_resolution') || !!qAutoRes?.classList.contains('on');
  const resolutionOptions = Array.from(paramEls.resolution?.options || [])
    .map(option => option.value)
    .filter(Boolean);
  const resolution = randomResolution && resolutionOptions.length
    ? resolutionOptions[Math.floor(Math.random() * resolutionOptions.length)]
    : (paramEls.resolution.value || qResolution?.value || '');
  if (resolution) {
    applyResolutionLabelToParams(p, resolution);
  }
  const steps = parseNumber(paramEls.steps.value);
  const cfgScale = parseNumber(paramEls.cfg_scale.value);
  const cfgRescale = parseNumber(paramEls.cfg_rescale.value);
  if (steps !== null) p.steps = Math.trunc(steps);
  if (cfgScale !== null) p.cfg_scale = cfgScale;
  if (cfgRescale !== null) p.cfg_rescale = cfgRescale;
  // 좌하단 고정 알약도 대체 원천이다 — `random_resolution` 이 `qRndRes` 를 대체
  // 원천으로 두는 것과 같은 패턴. 칩이 있으면 아래 `#paramFlags` 훑기가 덮으므로
  // 이 폴백은 칩이 아직 없는 구간에서만 효력이 있다.
  const seedFixed = flagState('seed_fixed') || isSeedResLockOn();
  p.seed_fixed = seedFixed;
  // ⚠️ 고정인데 **물 시드가 없는** 경우가 있다. WEBUI/COMFYUI 는 백엔드가 시드를
  //    굴려 프론트가 실행 시드를 모르고(위 3183 주석), 그 모드 plane 에는 -1 이
  //    남는다(실측: app_settings.json COMFYUI plane `seed: -1`). 예전 코드는
  //    `Math.max(0, -1)` 로 **시드 0** 을 박았다 — 아무도 원하지 않는 값이고
  //    "고정했다" 는 화면과도 다르다(Codex 리뷰 2026-08-24). 그럴 때는 고정을
  //    주장하지 말고 미고정과 같은 값을 보낸다. 한 장 나오면 그 시드를 잡아
  //    (`captureSeedLockDispatch`) 다음 장부터 실제로 물린다.
  const seedBoxValue = seedFixed ? parseNumber(paramEls.seed.value) : null;
  const seedBoxText = String(paramEls.seed.value ?? '').trim();
  if (seedFixed && isUnsafeSeedText(seedBoxText)) {
    // 2^53 을 넘는 시드는 **글자 그대로** 보낸다 — Number 는 끝자리를 바꾼다(ComfyUI 시드는 0~2^64-1).
    // 관리형 ANIMA 는 이 문자열을 정확히 받는다(계약 §14.2). 다른 모드는 백엔드가 예전처럼 숫자로 바꾼다.
    p.seed = seedBoxText;
  } else if (seedFixed && seedBoxValue !== null && seedBoxValue >= 0) {
    p.seed = Math.trunc(seedBoxValue);
  } else {
    p.seed = mode === 'NAI' ? Math.floor(Math.random() * 10000000000) : -1;
  }
  if (paramEls.sampler.value) p.sampler = paramEls.sampler.value;
  if (paramEls.scheduler.value) p.scheduler = paramEls.scheduler.value;
  if (paramEls.model.value) p.model = paramEls.model.value;
  document.querySelectorAll('#paramFlags .param-flag').forEach(el => {
    p[el.dataset.key] = el.classList.contains('on');
  });
  p.random_resolution = randomResolution;
  p.auto_fit_resolution = autoFitResolution;
  p.prompt_fixed = getOptionChecked('prompt_fixed');
  p.wildcard_standalone = getOptionChecked('wildcard_standalone');
  applyResolutionPresetToParams(p, mode, randomResolution);
  const promptWeight = $('pAnimaWeight')?.value?.trim();

  if (mode === 'WEBUI') {
    const enableHr = $('pEnableHr');
    const hrScale = $('pHrScale');
    const hrUpscaler = $('pHrUpscaler');
    const denoise = $('pDenoise');
    const hiresSteps = $('pHiresSteps');
    const hrCfg = $('pHrCfg');
    if (enableHr) p.enable_hr = !!enableHr.checked;
    if (hrScale) p.hr_scale = parseNumber(hrScale.value, 2.0);
    if (hrUpscaler?.value) p.hr_upscaler = hrUpscaler.value;
    if (denoise) p.denoising_strength = parseNumber(denoise.value, 0.5);
    if (hiresSteps) p.hires_steps = Math.trunc(parseNumber(hiresSteps.value, 10));
    if (hrCfg) p.hr_cfg = parseNumber(hrCfg.value, 7.0);
    const presetSwap = ((_hiresPresetSwapValueKnown ? _hiresPresetSwapValue : $('pHiresPresetSwap')?.value) || '').trim();
    if (presetSwap) p.hires_preset_swap = presetSwap;
    if (promptWeight) {
      p.anima_weight = promptWeight;
      p.random_prompt_weight = promptWeight;
    }
    Object.assign(p, collectWebUiHiresfixAssistOverrides(mode));
    // The payload itself is committed via the editor's Apply (-> remote_params, which
    // _normalized_params merges for every path). Only the LIVE enable toggle rides the
    // generate overrides so a generate right after toggling reflects it immediately.
    const webuiCustomEnable = $('pWebuiCustomEnable');
    p.webui_custom_payload_enabled = !!(webuiCustomEnable && webuiCustomEnable.checked);
  }

  if (mode === 'COMFYUI') {
    p.filename_prefix = 'NAIA_ComfyUI';
    if (isComfyUiFreeWorkflowActive()) {
      p.sampling_mode = 'bypass';
      p.comfyui_sampling_mode = 'bypass';
      p.workflow_type = 'bypass';
    } else {
      const samplingMode = currentComfyUiSamplingMode();
      p.sampling_mode = samplingMode;
      p.workflow_type = samplingMode === 'anima' ? 'unet' : 'checkpoint';
      if (samplingMode === 'anima') {
        const rescaleCfg = parseNumber($('pRescaleCfg')?.value);
        if (rescaleCfg !== null) p.rescale_cfg = rescaleCfg;
      }
    }
    if (promptWeight) {
      p.anima_weight = promptWeight;
      p.random_prompt_weight = promptWeight;
    }
    p._comfyui_workflow_mode = comfyuiWorkflowState?.has_custom ? 'custom' : 'basic';
  }
  return p;
}

function normalizeWebUiHiresfixAssistTarget(value) {
  return Number(value) === 768 ? 768 : 512;
}

function normalizeWebUiHiresfixAssistState(state = {}) {
  return {
    enabled: Boolean(state.enabled),
    target: normalizeWebUiHiresfixAssistTarget(state.target),
  };
}

function parseResolutionText(value) {
  const match = String(value || '').match(/(\d+)\s*x\s*(\d+)/i);
  if (!match) return null;
  const width = parseInt(match[1], 10);
  const height = parseInt(match[2], 10);
  if (!Number.isFinite(width) || !Number.isFinite(height) || width <= 0 || height <= 0) return null;
  return {width, height};
}

function normalizeResolutionPresetId(value) {
  const id = String(value || '').trim().toLowerCase().replace(/-/g, '_');
  return RESOLUTION_PRESET_MAP.has(id) ? id : 'standard';
}

function resolutionPresetDef(value) {
  return RESOLUTION_PRESET_MAP.get(normalizeResolutionPresetId(value)) || RESOLUTION_PRESET_MAP.get('standard');
}

function resolutionPresetResolutionOptions(mode = currentMode || modeSelect?.value || 'NAI') {
  const state = activeResolutionPresetState(mode);
  if (!state?.enabled) return null;
  return resolutionPresetDef(state.preset)?.resolutions || null;
}

function isResolutionPresetEnabled(mode = currentMode || modeSelect?.value || 'NAI') {
  return Boolean(activeResolutionPresetState(mode)?.enabled);
}

function resolutionPresetControlSets(mode = currentMode || modeSelect?.value || 'NAI') {
  const normalized = String(mode || '').toUpperCase();
  const controls = [];
  const seen = new Set();
  const addControls = (enabled, preset) => {
    if (!enabled && !preset) return;
    const key = preset || enabled;
    if (seen.has(key)) return;
    seen.add(key);
    controls.push({enabled, preset});
  };
  if (normalized === 'WEBUI') {
    addControls($('pWebuiResolutionPresetEnabled'), $('pWebuiResolutionPreset'));
  }
  if (normalized === 'COMFYUI') {
    addControls($('pComfyuiResolutionPresetEnabled'), $('pComfyuiResolutionPreset'));
  }
  document.querySelectorAll(`[data-resolution-preset-select="${normalized}"]`).forEach(preset => {
    const scope = preset.closest('[data-resolution-preset-mode]') || document;
    const enabled = scope.querySelector(`[data-resolution-preset-enabled="${normalized}"]`);
    addControls(enabled, preset);
  });
  return controls;
}

function resolutionPresetControls(mode = currentMode || modeSelect?.value || 'NAI') {
  return resolutionPresetControlSets(mode)[0] || {enabled: null, preset: null};
}

function ensureResolutionPresetOptions() {
  for (const mode of ['WEBUI', 'COMFYUI']) {
    for (const {preset} of resolutionPresetControlSets(mode)) {
      if (!preset) continue;
      const existing = Array.from(preset.options || []).map(option => option.value);
      if (existing.length === RESOLUTION_PRESET_DEFS.length && existing.every((value, index) => value === RESOLUTION_PRESET_DEFS[index].id)) {
        continue;
      }
      preset.innerHTML = RESOLUTION_PRESET_DEFS
        .map(item => `<option value="${item.id}">${item.label}</option>`)
        .join('');
    }
  }
}

function syncResolutionPresetControls(mode, enabled, presetId) {
  ensureResolutionPresetOptions();
  for (const {enabled: enabledEl, preset} of resolutionPresetControlSets(mode)) {
    if (enabledEl) enabledEl.checked = Boolean(enabled);
    if (preset) preset.value = normalizeResolutionPresetId(presetId);
    const scope = preset?.closest('[data-resolution-preset-mode]') || enabledEl?.closest('.resolution-preset-row');
    scope?.classList.toggle('active', Boolean(enabled));
  }
}

function activeResolutionPresetState(mode = currentMode || modeSelect?.value || 'NAI') {
  const normalized = String(mode || '').toUpperCase();
  if (normalized !== 'WEBUI' && normalized !== 'COMFYUI') return null;
  ensureResolutionPresetOptions();
  const {enabled, preset} = resolutionPresetControls(normalized);
  return {
    enabled: Boolean(enabled?.checked),
    preset: normalizeResolutionPresetId(preset?.value),
  };
}

function applyResolutionLabelToParams(params, label) {
  const parsed = parseResolutionText(label);
  if (!parsed) return false;
  params.resolution = label;
  params.width = parsed.width;
  params.height = parsed.height;
  return true;
}

function applyResolutionPresetToParams(params, mode, randomResolution) {
  const state = activeResolutionPresetState(mode);
  if (!state?.enabled) return false;
  const preset = resolutionPresetDef(state.preset);
  const candidates = preset?.resolutions || [];
  if (!candidates.length) return false;
  let label = candidates[0];
  if (randomResolution) {
    label = candidates[Math.floor(Math.random() * candidates.length)];
  } else if (params.resolution && candidates.includes(params.resolution)) {
    label = params.resolution;
  }
  params.resolution_preset_enabled = true;
  params.resolution_preset = preset.id;
  return applyResolutionLabelToParams(params, label);
}

function setResolutionPresetEnabled(mode, enabled) {
  if (String(mode || '').toUpperCase() === 'WEBUI' && enabled) {
    updateWebUiHiresfixAssistControls({enabled: false});
    setModuleParam('webui_hiresfix_assist', 'enabled', 'false');
    setWebUiHiresfixEnabled(false);
  }
  syncResolutionPresetControls(mode, enabled, activeResolutionPresetState(mode)?.preset || 'standard');
  refreshResolutionPresetDisplay(mode);
  setParam('resolution_preset_enabled', String(Boolean(enabled)));
}

function setResolutionPreset(mode, presetId) {
  const normalizedPreset = normalizeResolutionPresetId(presetId);
  if (String(mode || '').toUpperCase() === 'WEBUI') {
    updateWebUiHiresfixAssistControls({enabled: false});
    setModuleParam('webui_hiresfix_assist', 'enabled', 'false');
    setWebUiHiresfixEnabled(false);
  }
  syncResolutionPresetControls(mode, true, normalizedPreset);
  refreshResolutionPresetDisplay(mode);
  setParam('resolution_preset_enabled', 'true');
  setParam('resolution_preset', normalizedPreset);
}

function nearestWebUiHiresfixAssistResolution(width, height, target) {
  const targetSide = normalizeWebUiHiresfixAssistTarget(target);
  const targetPixels = targetSide * targetSide;
  const multiple = 64;
  const sourceWidth = Number(width);
  const sourceHeight = Number(height);
  if (!Number.isFinite(sourceWidth) || !Number.isFinite(sourceHeight) || sourceWidth <= 0 || sourceHeight <= 0) {
    return {width: targetSide, height: targetSide};
  }
  const sourceRatio = sourceWidth / sourceHeight;
  const idealWidth = Math.sqrt(targetPixels * sourceRatio);
  const idealHeight = Math.sqrt(targetPixels / sourceRatio);
  const nearbyMultiples = value => {
    const base = Math.floor(value / multiple) * multiple;
    return Array.from(new Set(Array.from({length: 8}, (_, index) => Math.max(multiple, base + ((index - 3) * multiple)))))
      .sort((a, b) => a - b);
  };
  const widthCandidates = nearbyMultiples(idealWidth);
  const heightCandidates = nearbyMultiples(idealHeight);
  let best = {width: targetSide, height: targetSide};
  let bestScore = null;
  const isBetterScore = (score, previous) => {
    if (!previous) return true;
    for (let index = 0; index < score.length; index += 1) {
      if (score[index] < previous[index]) return true;
      if (score[index] > previous[index]) return false;
    }
    return false;
  };
  for (const candidateWidth of widthCandidates) {
    for (const candidateHeight of heightCandidates) {
      const candidateRatio = candidateWidth / candidateHeight;
      const ratioDelta = Math.abs(Math.log(candidateRatio / sourceRatio));
      const areaDelta = Math.abs(Math.log((candidateWidth * candidateHeight) / targetPixels));
      const orientationPenalty = Number((sourceWidth >= sourceHeight) !== (candidateWidth >= candidateHeight));
      const dimensionDelta = Math.abs(candidateWidth - idealWidth) + Math.abs(candidateHeight - idealHeight);
      const score = [ratioDelta + areaDelta, orientationPenalty, areaDelta, Math.trunc(dimensionDelta)];
      if (isBetterScore(score, bestScore)) {
        bestScore = score;
        best = {width: candidateWidth, height: candidateHeight};
      }
    }
  }
  return best;
}

function getCurrentSelectedResolution() {
  return parseResolutionText(paramEls?.resolution?.value || qResolution?.value || '');
}

function getWebUiHiresfixAssistState() {
  return normalizeWebUiHiresfixAssistState(webUiHiresfixAssistState);
}

function setWebUiHiresfixEnabled(enabled) {
  const nextEnabled = Boolean(enabled);
  const enableHr = $('pEnableHr');
  if (enableHr) enableHr.checked = nextEnabled;
  setParam('enable_hr', String(nextEnabled));
}

function updateWebUiHiresfixAssistControls(state = null) {
  if (state) webUiHiresfixAssistState = normalizeWebUiHiresfixAssistState({...webUiHiresfixAssistState, ...state});
  const normalized = getWebUiHiresfixAssistState();
  if (normalized.enabled && isResolutionPresetEnabled('WEBUI')) {
    normalized.enabled = false;
    webUiHiresfixAssistState = normalized;
  }
  document.querySelectorAll('[data-webui-hiresfix-assist-enabled]').forEach(toggle => {
    if (toggle.checked !== normalized.enabled) toggle.checked = normalized.enabled;
  });
  document.querySelectorAll('[data-webui-hiresfix-assist-target]').forEach(button => {
    const active = normalizeWebUiHiresfixAssistTarget(button.dataset.webuiHiresfixAssistTarget) === normalized.target;
    button.classList.toggle('active', active);
    button.setAttribute('aria-pressed', active ? 'true' : 'false');
  });
  document.querySelectorAll('.webui-hires-assist-row, .module-hiresfix-assist-row').forEach(row => {
    row.classList.toggle('active', normalized.enabled);
  });
  updateWebUiHrScaleHint();
  if (moduleBadges && typeof moduleBadges.updateWebUiHiresfixAssist === 'function') {
    moduleBadges.updateWebUiHiresfixAssist(normalized);
  }
}

function setWebUiHiresfixAssistEnabled(enabled) {
  if (enabled) {
    const presetState = activeResolutionPresetState('WEBUI');
    if (presetState?.enabled) {
      syncResolutionPresetControls('WEBUI', false, presetState.preset);
      refreshResolutionPresetDisplay('WEBUI');
      setParam('resolution_preset_enabled', 'false');
    }
  }
  updateWebUiHiresfixAssistControls({enabled});
  setWebUiHiresfixEnabled(Boolean(enabled));
  setModuleParam('webui_hiresfix_assist', 'enabled', String(Boolean(enabled)));
}

function setWebUiHiresfixAssistTarget(target) {
  const normalizedTarget = normalizeWebUiHiresfixAssistTarget(target);
  updateWebUiHiresfixAssistControls({target: normalizedTarget});
  setModuleParam('webui_hiresfix_assist', 'target', String(normalizedTarget));
}

function getWebUiHiresfixAssistBaseResolution() {
  const selected = getCurrentSelectedResolution();
  if (!selected) return null;
  const state = getWebUiHiresfixAssistState();
  if (!state.enabled) return selected;
  return nearestWebUiHiresfixAssistResolution(selected.width, selected.height, state.target);
}

function webUiHiresFinalSize(base, scale) {
  return {
    width: Math.max(1, Math.round(base.width * scale)),
    height: Math.max(1, Math.round(base.height * scale)),
  };
}

function fitWebUiHiresfixAssistScale(base, scale) {
  const maxPixels = 1536 * 1536;
  const original = webUiHiresFinalSize(base, scale);
  if (original.width * original.height <= maxPixels) return scale;

  let tenths = Math.max(10, Math.floor(scale * 10 + 1e-9) - 1);
  while (tenths > 10) {
    const candidate = tenths / 10;
    const size = webUiHiresFinalSize(base, candidate);
    if (size.width * size.height <= maxPixels) return candidate;
    tenths -= 1;
  }
  return 1;
}

function updateWebUiHrScaleHint() {
  const hint = $('webuiHrScaleHint');
  if (!hint) return;
  const base = getWebUiHiresfixAssistBaseResolution();
  const assistState = getWebUiHiresfixAssistState();
  const scale = Number($('pHrScale')?.value || 2);
  if (!base || !Number.isFinite(scale) || scale <= 0) {
    hint.textContent = '';
    hint.title = '';
    hint.classList.remove('warning');
    return;
  }
  const effectiveScale = assistState.enabled ? fitWebUiHiresfixAssistScale(base, scale) : scale;
  const {width: finalWidth, height: finalHeight} = webUiHiresFinalSize(base, effectiveScale);
  const text = `(${base.width} x ${base.height} to ${finalWidth} x ${finalHeight})`;
  const exceedsSafeArea = finalWidth * finalHeight > 1536 * 1536;
  hint.textContent = text;
  hint.title = effectiveScale === scale
    ? text
    : `${text} / HR Scale ${scale.toFixed(1)} -> ${effectiveScale.toFixed(1)}`;
  hint.classList.toggle('warning', exceedsSafeArea);
  refreshHiresfixResolutionDisplay();
}

function collectWebUiHiresfixAssistOverrides(mode = currentMode || modeSelect?.value || 'NAI') {
  if (String(mode || '').toUpperCase() !== 'WEBUI') return {};
  const state = getWebUiHiresfixAssistState();
  return {
    webui_hiresfix_assist: Boolean(state.enabled),
    webui_hiresfix_assist_target: state.target,
  };
}

function getWebUiResultEnhanceSettings() {
  const hrUpscaler = $('pHrUpscaler');
  return {
    enable_hr: Boolean($('pEnableHr')?.checked),
    hr_scale: parseParamNumber($('pHrScale')?.value, 2.0),
    hr_upscaler: hrUpscaler?.value || 'Latent (nearest-exact)',
    denoising_strength: parseParamNumber($('pDenoise')?.value, 0.5),
    hires_steps: Math.trunc(parseParamNumber($('pHiresSteps')?.value, 10)),
    hr_cfg: parseParamNumber($('pHrCfg')?.value, 7.0),
    ...collectWebUiHiresfixAssistOverrides('WEBUI'),
  };
}

function getWebUiResultEnhanceUpscalerOptions() {
  return Array.from($('pHrUpscaler')?.options || [])
    .map(option => option.value)
    .filter(value => String(value || '').trim());
}

function setWebUiResultEnhanceSetting(key, value) {
  const normalizedKey = String(key || '');
  let normalizedValue = value;
  if (normalizedKey === 'hr_upscaler') {
    const select = $('pHrUpscaler');
    normalizedValue = String(value || '').trim();
    if (select && normalizedValue) {
      const hasOption = Array.from(select.options || []).some(option => option.value === normalizedValue);
      if (!hasOption) {
        const option = document.createElement('option');
        option.value = normalizedValue;
        option.textContent = normalizedValue;
        select.appendChild(option);
      }
      select.value = normalizedValue;
    }
  } else if (normalizedKey === 'hr_scale') {
    const input = $('pHrScale');
    normalizedValue = String(parseParamNumber(value, 2.0));
    if (input) input.value = normalizedValue;
  } else if (normalizedKey === 'denoising_strength') {
    const input = $('pDenoise');
    normalizedValue = String(parseParamNumber(value, 0.5));
    if (input) input.value = normalizedValue;
  } else if (normalizedKey === 'hires_steps') {
    const input = $('pHiresSteps');
    normalizedValue = String(Math.trunc(parseParamNumber(value, 10)));
    if (input) input.value = normalizedValue;
  } else if (normalizedKey === 'hr_cfg') {
    const input = $('pHrCfg');
    normalizedValue = String(parseParamNumber(value, 7.0));
    if (input) input.value = normalizedValue;
  } else {
    return;
  }
  setParam(normalizedKey, normalizedValue);
  if (normalizedKey === 'hr_scale') updateWebUiHrScaleHint();
}

function _compactHiresPreviewText(text, limit) {
  const normalized = String(text || '').replace(/\s+/g, ' ').trim();
  if (!normalized) return '';
  return normalized.length > limit ? `${normalized.slice(0, Math.max(0, limit - 3))}...` : normalized;
}

function refreshHiresPresetSwapOptions(m) {
  const select = document.getElementById('pHiresPresetSwap');
  if (!select) return;
  const prevValue = _hiresPresetSwapValueKnown ? _hiresPresetSwapValue : select.value;
  const presets = Array.isArray(m?.webui_preset_options)
    ? m.webui_preset_options
    : (Array.isArray(m?.preset_options) ? m.preset_options : []);
  const summaries = Array.isArray(m?.webui_preset_summaries)
    ? m.webui_preset_summaries
    : (Array.isArray(m?.preset_summaries) ? m.preset_summaries : []);
  const summaryMap = new Map();
  summaries.forEach(s => {
    if (!s || !s.name) return;
    const mode = String(s.api_mode || '').toUpperCase();
    if (mode && mode !== 'WEBUI') return;
    summaryMap.set(String(s.name), s);
  });
  // 와일드카드 정합성 평가용 raw 본문 캐시 — 잘리지 않은 전문을 보관.
  _hiresPresetFullTextCache = new Map();
  _hiresCurrentPresetName = String(m?.preset || '');
  const currentSummary = _hiresCurrentPresetName && summaryMap.get(_hiresCurrentPresetName);
  _hiresPresetFullTextCache.set('__main__', currentSummary ? {
    pre: String(currentSummary.pre_prompt_preview || ''),
    post: String(currentSummary.post_prompt_preview || ''),
  } : { pre: '', post: '' });

  const opts = ['<option value="">현재 프리셋 사용</option>'];
  const validValues = new Set(['']);
  for (const raw of presets) {
    const name = String(raw || '');
    if (!name || isRandomizedPresetName(name) || isSnapshotPresetName(name) || name === '(프리셋 없음)') continue;
    const s = summaryMap.get(name);
    if (s && String(s.api_mode || '').toUpperCase() !== 'WEBUI') continue;
    if (!s && Array.isArray(m?.preset_summaries)) continue;
    validValues.add(name);
    if (s) {
      _hiresPresetFullTextCache.set(name, {
        pre: String(s.pre_prompt_preview || ''),
        post: String(s.post_prompt_preview || ''),
      });
    }
    const attrs = s ? [
      `data-preview-name="${escHtml(s.name || name)}"`,
      `data-preview-mode="${escHtml(s.api_mode || '')}"`,
      `data-preview-prefix="${escHtml(_compactHiresPreviewText(s.pre_prompt_preview, 1200))}"`,
      `data-preview-description="${escHtml(_compactHiresPreviewText(s.description, 300))}"`,
      `data-preview-thumbnail="${escHtml(s.thumbnail_url || '')}"`,
    ].join(' ') : '';
    opts.push(`<option value="${escHtml(name)}" ${attrs}>${escHtml(name)}</option>`);
  }
  select.innerHTML = opts.join('');
  select.value = validValues.has(prevValue) ? prevValue : '';
  _hiresPresetSwapValue = select.value;
  _hiresPresetSwapValueKnown = true;
  refreshHiresPresetMismatchBadge();
  refreshHiresEditButtonState();
}

// Hires Preset Overlay editor — 전역 상태
let _hiresPresetFullTextCache = new Map();
let _hiresCurrentPresetName = '';
let _hiresOverlayEditorPreset = '';
let _hiresOverlayOverlayMap = new Map(); // preset_name → overlay body (서버 응답 캐시)
let _hiresPresetSwapValue = '';
let _hiresPresetSwapValueKnown = false;

function refreshHiresEditButtonState() {
  const btn = document.getElementById('hiresPresetEditBtn');
  const sel = document.getElementById('pHiresPresetSwap');
  if (!btn || !sel) return;
  btn.disabled = !sel.value;
}

// __wildcard__ 토큰 추출 (단순 표면 비교용 — fuzzy match 는 서버 와일드카드 해석에 위임)
function extractWildcardTokens(text) {
  if (!text) return new Set();
  const tokens = new Set();
  // 양옆 __ 로 감싸진 토큰. *prefix / $master:slave 같은 변종 prefix 도 핵심 키만 추출.
  // lazy 본문은 \s, , 만 금지하고 단일 underscore 는 허용 (예: __original_character__).
  // 본문 안에 또 다른 __ 가 들어가면 닫는 구분자로 우선 매칭 (lazy quantifier 보장).
  const re = /__(\*?\$?[^\s,_][^\s,]*?)__/g;
  let match;
  while ((match = re.exec(text)) !== null) {
    let key = match[1];
    // 종속 와일드카드: $master:slave → slave 만
    if (key.startsWith('$')) {
      const colonIdx = key.indexOf(':');
      if (colonIdx > 0) key = key.slice(colonIdx + 1);
      else key = key.slice(1);
    }
    if (key.startsWith('*')) key = key.slice(1);
    if (key) tokens.add(key);
  }
  return tokens;
}

function computeHiresWildcardDiff(mainPresetName, swapPresetName) {
  const swap = _hiresPresetFullTextCache.get(swapPresetName);
  const main = _hiresPresetFullTextCache.get('__main__');
  if (!swap) return { added: [], missing: [] };
  // Overlay 가 있으면 그것을 우선 사용
  const overlay = _hiresOverlayOverlayMap.get(swapPresetName);
  const swapPre = overlay ? overlay.prefix_prompt : swap.pre;
  const swapPost = overlay ? overlay.postfix_prompt : swap.post;
  const mainTokens = main ? new Set([
    ...extractWildcardTokens(main.pre),
    ...extractWildcardTokens(main.post),
  ]) : new Set();
  const swapTokens = new Set([
    ...extractWildcardTokens(swapPre),
    ...extractWildcardTokens(swapPost),
  ]);
  const added = [...swapTokens].filter(t => !mainTokens.has(t));
  const missing = [...mainTokens].filter(t => !swapTokens.has(t));
  return { added, missing };
}

function refreshHiresPresetMismatchBadge() {
  const anchor = document.getElementById('hiresPresetMismatchAnchor');
  const sel = document.getElementById('pHiresPresetSwap');
  if (!anchor || !sel) return;
  anchor.innerHTML = '';
  const swapName = sel.value;
  if (!swapName) return;
  const { added, missing } = computeHiresWildcardDiff(_hiresCurrentPresetName, swapName);
  if (added.length === 0 && missing.length === 0) return;

  const count = added.length + missing.length;
  const badge = document.createElement('div');
  badge.className = 'webui-hires-mismatch-badge';
  badge.title = '와일드카드 정합성 경고 (호버해서 상세 확인)';
  badge.textContent = String(count);

  const tooltip = document.createElement('div');
  tooltip.className = 'webui-hires-mismatch-tooltip';
  tooltip.hidden = true;
  const sections = [];
  if (added.length) {
    sections.push(`
      <div class="group-added">
        <span class="group-title">추가됨 — Hires 에서 새로 롤됨</span>
        <ul class="group-list">${added.map(t => `<li><span class="wc-token">__${escHtml(t)}__</span></li>`).join('')}</ul>
      </div>`);
  }
  if (missing.length) {
    sections.push(`
      <div class="group-missing">
        <span class="group-title">누락됨 — 메인의 효과가 Hires 에서 사라짐</span>
        <ul class="group-list">${missing.map(t => `<li><span class="wc-token">__${escHtml(t)}__</span></li>`).join('')}</ul>
      </div>`);
  }
  tooltip.innerHTML = sections.join('');

  badge.addEventListener('mouseenter', () => { tooltip.hidden = false; });
  badge.addEventListener('mouseleave', () => { tooltip.hidden = true; });
  badge.addEventListener('focus', () => { tooltip.hidden = false; });
  badge.addEventListener('blur', () => { tooltip.hidden = true; });
  badge.tabIndex = 0;

  anchor.append(badge, tooltip);
}

function refreshHiresOverlayWildcardDiff(presetName) {
  const box = document.getElementById('hiresOverlayWildcardDiff');
  if (!box) return;
  const name = String(presetName || '');
  if (!name) {
    box.hidden = true;
    box.innerHTML = '';
    return;
  }
  const { added, missing } = computeHiresWildcardDiff(_hiresCurrentPresetName, name);
  if (added.length === 0 && missing.length === 0) {
    box.hidden = true;
    box.innerHTML = '';
    return;
  }
  const sections = [`<div class="wcdiff-headline">와일드카드 정합성 경고 · ${added.length + missing.length}건</div>`];
  if (added.length) {
    sections.push(`
      <div class="group-added">
        <span class="group-title">추가됨 — Hires 에서 새로 롤됨</span>
        <ul class="group-list">${added.map(t => `<li><span class="wc-token">__${escHtml(t)}__</span></li>`).join('')}</ul>
      </div>`);
  }
  if (missing.length) {
    sections.push(`
      <div class="group-missing">
        <span class="group-title">누락됨 — 메인의 효과가 Hires 에서 사라짐</span>
        <ul class="group-list">${missing.map(t => `<li><span class="wc-token">__${escHtml(t)}__</span></li>`).join('')}</ul>
      </div>`);
  }
  box.innerHTML = sections.join('');
  box.hidden = false;
}

function _loadHiresOverlayForPreset(preset) {
  _hiresOverlayEditorPreset = preset;
  document.getElementById('hiresOverlayTitle').textContent = `Hires Overlay — ${preset}`;
  document.getElementById('hiresOverlayStatus').textContent = '서버에서 로드 중…';
  ['hiresOverlayPrefix', 'hiresOverlayPostfix', 'hiresOverlayNegative'].forEach(id => {
    const el = document.getElementById(id);
    if (el) el.value = '';
  });
  refreshHiresOverlayWildcardDiff(preset);
  if (ws && ws.readyState === WebSocket.OPEN) {
    ws.send(JSON.stringify({type: 'read_hires_preset_overlay', preset_name: preset}));
  }
}

function openHiresOverlayEditor() {
  const sel = document.getElementById('pHiresPresetSwap');
  const preset = sel?.value || '';
  if (!preset) {
    showToast('먼저 Hires 패스에 사용할 프리셋을 선택하세요.', 'warning');
    return;
  }
  document.getElementById('hiresOverlayPopup').classList.add('open');
  _loadHiresOverlayForPreset(preset);
}

function syncHiresOverlayEditorIfOpen(newPresetName) {
  const popup = document.getElementById('hiresOverlayPopup');
  if (!popup || !popup.classList.contains('open')) return;
  const preset = String(newPresetName || '');
  if (!preset) {
    closeHiresOverlayEditor();
    return;
  }
  if (preset === _hiresOverlayEditorPreset) return;
  _loadHiresOverlayForPreset(preset);
}

function closeHiresOverlayEditor() {
  document.getElementById('hiresOverlayPopup').classList.remove('open');
  _hiresOverlayEditorPreset = '';
  const box = document.getElementById('hiresOverlayWildcardDiff');
  if (box) { box.hidden = true; box.innerHTML = ''; }
}

function _readHiresOverlayBodyFromUI() {
  return {
    prefix_prompt: document.getElementById('hiresOverlayPrefix')?.value || '',
    postfix_prompt: document.getElementById('hiresOverlayPostfix')?.value || '',
    negative_prompt: document.getElementById('hiresOverlayNegative')?.value || '',
  };
}

function saveHiresOverlayEditor() {
  const preset = _hiresOverlayEditorPreset;
  if (!preset) return;
  if (!ws || ws.readyState !== WebSocket.OPEN) {
    showToast('WS 연결이 끊겨 저장할 수 없습니다.', 'error');
    return;
  }
  ws.send(JSON.stringify({
    type: 'write_hires_preset_overlay',
    preset_name: preset,
    action: 'save',
    body: _readHiresOverlayBodyFromUI(),
  }));
  // 저장 성공 응답이 오면 모달은 닫지 않고 status 만 갱신.
}

function resetHiresOverlayEditor() {
  const preset = _hiresOverlayEditorPreset;
  if (!preset) return;
  if (!ws || ws.readyState !== WebSocket.OPEN) {
    showToast('WS 연결이 끊겨 리셋할 수 없습니다.', 'error');
    return;
  }
  ws.send(JSON.stringify({
    type: 'write_hires_preset_overlay',
    preset_name: preset,
    action: 'reset',
  }));
}

function _applyHiresOverlayResponse(payload) {
  const preset = String(payload?.preset_name || '');
  const original = payload?.original || {};
  const overlay = payload?.overlay; // null 이면 sidecar 없음
  // 캐시 갱신
  if (overlay) {
    _hiresOverlayOverlayMap.set(preset, {
      prefix_prompt: String(overlay.prefix_prompt || ''),
      postfix_prompt: String(overlay.postfix_prompt || ''),
      negative_prompt: String(overlay.negative_prompt || ''),
    });
  } else {
    _hiresOverlayOverlayMap.delete(preset);
  }
  // 모달이 이 프리셋을 편집 중이면 UI 채우기
  if (_hiresOverlayEditorPreset === preset) {
    const fillFrom = overlay || original;
    const pre = document.getElementById('hiresOverlayPrefix');
    const post = document.getElementById('hiresOverlayPostfix');
    const neg = document.getElementById('hiresOverlayNegative');
    if (pre) pre.value = String(fillFrom.prefix_prompt || '');
    if (post) post.value = String(fillFrom.postfix_prompt || '');
    if (neg) neg.value = String(fillFrom.negative_prompt || '');
    const status = document.getElementById('hiresOverlayStatus');
    if (status) {
      if (overlay) {
        status.textContent = '● Overlay 활성 (sidecar 저장됨)';
        status.classList.add('overlay-active');
      } else {
        status.textContent = '○ Overlay 없음 — 원본 프리셋 표시 중';
        status.classList.remove('overlay-active');
      }
    }
  }
  // mismatch 배지 재계산
  refreshHiresPresetMismatchBadge();
  // 편집 모달 안의 wildcard diff 도 overlay 반영 후 재계산
  if (_hiresOverlayEditorPreset === preset) {
    refreshHiresOverlayWildcardDiff(preset);
  }
}

function currentComfyUiSamplingMode() {
  if (isAnimaManagedMode()) return 'anima';
  return $('flagAnima')?.classList.contains('on')
    ? 'anima'
    : ($('flagVpred')?.classList.contains('on') ? 'v_prediction' : 'eps');
}

const COMFYUI_FREE_BYPASS_TEXT = 'Ignore and bypass';
const COMFYUI_FREE_SEED_TEXT = 'Forced always random';
const COMFYUI_FREE_LOCKED_PARAM_KEYS = new Set(['model', 'sampler', 'scheduler', 'steps', 'cfg_scale', 'seed', 'sampling_mode', 'rescale_cfg']);

function buildWebGenerationOverrides(prompt, negativePrompt) {
  const overrides = _collectCurrentParams();
  overrides.input = prompt;
  overrides.negative_prompt = negativePrompt;
  overrides._raw_input = prompt;
  overrides._remote_web_session_params = true;
  overrides._remote_queue_source = 'Web';
  applyInteractiveCharacterOverrides(overrides);
  return overrides;
}

// Interactive 모드에서는 캐릭터의 소유자가 Interactive 블록이다. 캐릭터 프롬프트를
// overrides.characters/uc 로 실어 NAI char_captions 에 반영하고, 같은 요청에서 캐릭터
// 모듈 / Character Reference 의 late-binding 을 차단한다(Vibe Transfer 는 유지 — 사용자 계약).
//
// characters 를 싣기만 해도 api_service 의 EarlyBinding 이 모듈 스냅샷보다 우선하지만,
// 활성 캐릭터가 없을 때는 fallback 이 캐릭터 모듈 프레임을 끌어오므로 skip 플래그가 필요하다.
// NAI 전용: characters/char-ref 는 다른 백엔드에서 쓰이지 않는다.
function applyInteractiveCharacterOverrides(overrides) {
  if (!interactivePanel?.isActive?.()) return;
  const mode = String(currentMode || modeSelect?.value || 'NAI').toUpperCase();
  if (mode !== 'NAI') return;
  overrides._skip_character_late_binding = true;
  overrides._skip_character_reference_late_binding = true;
  // Interactive 전용 레퍼런스를 실어 달라는 표시. 위 skip 플래그는 '붙이지 마라'는
  // 뜻이고 캐릭터 에셋 생성도 쓰므로, 그것에 의미를 얹으면 안 된다.
  overrides._interactive_reference_binding = true;
  let rows = [];
  try { rows = interactivePanel.getGenerationCharacters?.() || []; } catch (_) { rows = []; }
  if (!rows.length) return;
  // uc / character_positions 길이는 characters 와 반드시 일치해야 한다 — 어긋나면
  // NAICharacterData 가 거부하고 캐릭터가 조용히 사라진다(generation_request.py __post_init__).
  overrides.characters = rows.map(row => String(row.prompt || ''));
  overrides.uc = rows.map(row => String(row.uc || ''));
  // 패널이 center 를 안 준 경우(혼자일 때)는 **여기서 지어내지 않는다.** 예전에는
  // 0.5/0.5 로 채워서, 사용자가 정한 적 없는 좌표를 정한 것처럼 실어 보냈다.
  // 다만 이것만으로 'AI Choice' 가 되지는 않는다 — 백엔드(api_service.py `default_center`)가
  // char_captions 의 centers 를 빈 자리에서 0.5/0.5 로 다시 채운다. 그 폴백을 걷어낼지는
  // 캐릭터 모듈 등 다른 경로까지 함께 볼 문제라 여기서 건드리지 않는다.
  const positioned = rows.filter(row => row.center);
  if (positioned.length === rows.length && rows.length) {
    overrides.character_positions = rows.map(row => ({
      x: Number(row.center.x), y: Number(row.center.y),
    }));
  }
}

const $ = id => document.getElementById(id);
const preview      = $('preview');
const emptyMsg     = $('emptyMsg');
const setupLauncherBtn = $('setupLauncher');  // doubles as connection-status indicator
const modeApiCombo = $('modeApiCombo');
const btnGen       = $('btnGen');
const btnRnd       = $('btnRnd');
const promptEdit   = $('promptEdit');
const negEdit      = $('negEdit');
const fnMenuTrigger = $('fnMenuTrigger');
const fnMenu = $('fnMenu');
const translatorPopup = $('translatorPopup');
const translatorInput = $('translatorInput');
const translatorOutput = $('translatorOutput');
const resultViewer = $('resultViewer');
const metaRow      = $('metaRow');
const promptTokenLabel = $('promptTokenLabel');
const negativeTokenLabel = $('negativeTokenLabel');
const paramFlags   = $('paramFlags');
const paramEls = {
  model: $('pModel'), sampler: $('pSampler'), scheduler: $('pScheduler'),
  resolution: $('pResolution'), steps: $('pSteps'), cfg_scale: $('pCfgScale'),
  cfg_rescale: $('pCfgRescale'), rescale_cfg: $('pRescaleCfg'), seed: $('pSeed'),
  hr_scale: $('pHrScale'), hr_upscaler: $('pHrUpscaler'),
  denoising_strength: $('pDenoise'), hires_steps: $('pHiresSteps'), hr_cfg: $('pHrCfg'),
};
const RESOLUTION_PRESET_DEFS = [
  {id: 'draft', label: '512^2', resolutions: ['512 x 512', '448 x 576', '448 x 640', '384 x 640', '576 x 448', '640 x 448', '640 x 384']},
  {id: 'compact', label: '768^2', resolutions: ['768 x 768', '704 x 832', '704 x 896', '640 x 960', '832 x 704', '896 x 704', '960 x 640']},
  {id: 'standard', label: '1024^2', resolutions: ['1024 x 1024', '960 x 1088', '896 x 1152', '832 x 1216', '1088 x 960', '1152 x 896', '1216 x 832']},
  {id: 'hd', label: '1152^2', resolutions: ['1152 x 1152', '1088 x 1216', '1024 x 1280', '960 x 1408', '1216 x 1088', '1280 x 1024', '1408 x 960']},
  {id: 'hd_plus', label: '1216^2', resolutions: ['1216 x 1216', '1152 x 1280', '1088 x 1344', '960 x 1472', '1280 x 1152', '1344 x 1088', '1472 x 960']},
  {id: 'quality', label: '1344^2', resolutions: ['1344 x 1344', '1280 x 1472', '1216 x 1536', '1088 x 1600', '1472 x 1280', '1536 x 1216', '1600 x 1088']},
  {id: 'max', label: '1536^2', resolutions: ['1536 x 1536', '1408 x 1600', '1344 x 1728', '1216 x 1792', '1600 x 1408', '1728 x 1344', '1792 x 1216']},
];
const RESOLUTION_PRESET_MAP = new Map(RESOLUTION_PRESET_DEFS.map(item => [item.id, item]));
const qResolution = $('qResolution');
const qRndRes = $('qRndRes');
const qAutoRes = $('qAutoRes');
let baseResolutionOptions = [];
let baseResolutionValue = '';
// Auto Res 가 소스 행에서 뽑아 컨트롤에 꽂은 해상도.
// **저장은 원본(기준 해상도), 표시·생성은 파생값** 으로 가른다 - Interactive 가
// 프롬프트에서 쓰는 방식과 같다. 이 값이 있는 동안 `params` 에코는 컨트롤을 못 덮는다.
// 푸는 자리는 셋뿐이다: 사용자가 해상도를 직접 고를 때 · Auto Res 를 끌 때 ·
// 모드가 바뀔 때(선택지가 통째로 달라진다). 전부 `setParam`/`syncMode` 를 지난다.
let autoResDetectedLabel = null;
// 방금 **실제로 나간** 해상도(Rnd Res 추첨 결과 포함). 표시 전용이다 - 서버
// (`remote_params`)에는 안 심으므로 다음 랜덤 추첨에 영향을 주지 않는다.
// 사용자 결정 2026-08-29: "사용자는 발화한 해상도만 시각적으로 확인할 수 있으며,
// 이것이 다음 랜덤 생성에 영향을 주지는 않는다. 이후 랜덤 버튼을 해제하여 지금
// 해상도를 고정하거나 원하는 해상도를 할당할 수 있다."
// 그 '고정' 이 성립하려면 에코가 이 값을 못 덮어야 한다 - Rnd Res 를 끄는 것 자체가
// `set_param` 이라 `params` 에코를 부르기 때문이다. 그래서 표식으로 지킨다.
let dispatchedResolutionLabel = null;
// 서버에 저장된 **사용자가 고른** 해상도. Auto Res(감지값)도 Rnd Res(추첨)도 이것을
// 건드리지 않는다 - 그 둘은 컨트롤(표시)과 요청만 바꾼다.
// 아티스트 썸네일처럼 "그 둘을 무시하고 내 설정대로" 가 필요한 자리가 쓴다
// (사용자 지정 2026-08-29).
let storedResolutionValue = '';
const naiModelMetaByKey = new Map();
let syncingParams = false;
const resultInfoContent = $('resultInfoContent');
const statsGenCount  = $('statsGenCount');
const statsSave      = $('statsSave');

// 모바일 한 줄 배치(사용자 지정 2026-08-29): HISTORY 섬 · USAGE 배지 · CHARACTER 머리가
// 결과 화면 맨 윗줄에 나란히 선다. USAGE 는 섬의 **왼쪽**에 붙어야 하는데, 섬의 글자가
// `0` 에서 `12 (1.4/m)` 까지 늘어나 폭이 변한다.
//
// ⚠️ 상수로 비켜 두면 반드시 어긋난다 - 실제 폭을 재서 CSS 로 흘린다
//    (`--inpaint-dock-lift` 와 같은 관용). 글자를 고치는 **자리**를 찾아 붙이지
//    않는다 - 새 경로가 생기면 또 갈린다. 섬 자체를 지켜본다.
//
// ⚠️⚠️ **ResizeObserver 만으로는 안 된다.** 그 콜백은 프레임 끝에 배달되는데,
//    배경 탭/최소화 창은 프레임을 안 만들어 **한 번도 안 온다**(실측 2026-08-29:
//    폭이 28->104 로 바뀌었는데 발화 0회, 변수는 29px 에 멈춰 배지와 섬이 69px
//    겹쳤다). 같은 계열의 함정을 트랜지션에서도 밟았다.
//    → 글자 변화는 **MutationObserver**(마이크로태스크, 프레임과 무관)로 잡고,
//      ResizeObserver 는 폰트/줌처럼 글자가 안 변하는 변화를 위한 덤으로만 둔다.
// ⚠️ 데스크톱에서도 변수는 계속 갱신되지만 쓰는 규칙이 모바일에만 있어 무해하다.
(() => {
  const island = $('statsIsland');
  const viewer = $('resultViewer');
  if (!island || !viewer) return;
  const sync = () => {
    const width = Math.round(island.getBoundingClientRect().width);
    if (width > 0) viewer.style.setProperty('--stats-island-w', `${width}px`);
  };
  new MutationObserver(sync).observe(island, {
    childList: true, subtree: true, characterData: true,
  });
  if (typeof ResizeObserver === 'function') new ResizeObserver(sync).observe(island);
  window.addEventListener('resize', sync);
  sync();
})();
const resultUnsavedActions = $('resultUnsavedActions');
const resultUnsavedSaveBtn = $('resultUnsavedSaveBtn');
const resultUnsavedDeleteBtn = $('resultUnsavedDeleteBtn');
const naiDirectorBtn = $('naiDirectorBtn');
// A 탭(결과 칸 왼쪽 가장자리, E 아래) — Ctrl+O 와 같은 창(앱 내장 모델). 누르면 열고, 열려 있으면 닫는다.
// 도구 줄의 [Assist] 는 거뒀다(사용자 지정 2026-09-28).
const assistTab = $('assistTab');
const tagSearchBtn = $('tagSearchBtn');
const memoBtn = $('memoBtn');
const optBoxes = {
  prompt_fixed: $('optPromptFixed'),
  auto_generate: $('optAutoGen'),
  wildcard_standalone: $('optWcStandalone'),
  nai_streaming_preview: $('optNaiStreaming'),
  nai_keep_newlines: $('optNaiKeepNewlines'),
  nai_send_auto_centers: $('optNaiAutoCenters'),
  // Tag Filter 패널 안에 있지만 상태 통로는 다른 토글과 완전히 같다 - 여기 없으면
  // 서버가 보낸 값이 화면에 안 붙어 새로고침 때마다 꺼진 것처럼 보인다.
  stop_autogen_on_tag_exhaust: $('optStopAutogenOnExhaust'),
  hide_event_map_button: $('optHideEventMapTab'),
  hide_staging_button: $('optHideStagingTab'),
  hide_assist_button: $('optHideAssistTab'),
  show_comfyui_server_console: $('optShowComfyServerConsole'),
  disable_tag_autocomplete: $('optDisableTagAutocomplete'),
  disable_tag_autocomplete_remote: $('optDisableTagAutocompleteRemote'),
  // Settings > 생성 - 로컬 생성(ComfyUI · WEBUI) 시간 초과를 Auto Gen 중에 다시 보낸다(처음 포함 3회까지).
  local_timeout_retry_in_auto_gen: $('optLocalTimeoutRetry'),
};
// 하단 옵션 줄의 톱니 > 확장 기능. 체크 줄을 **옵션 통로에 그대로 물린다**(`optBoxes` 에 등록) - 켜고 끄기 ·
// 서버 동기 · 다른 창과의 맞춤이 세 단추와 같은 길로 간다. 줄은 팝업이 만들어 돌려준다.
let optionExtras = null;
import('./js/features/optionExtras.mjs?v=20261207-enter-rnd')
  .then(({createOptionExtras}) => {
    optionExtras = createOptionExtras({
      document, window,
      button: $('optExtrasBtn'),
      // 줄이 붙기 전에 서버 값이 먼저 와 있을 수 있다 - 기억해 둔 값으로 맞춘다.
      // ⚠️ 서버에 `sync` 를 다시 청하지 않는다. 그 답에는 옵션 말고도 모드 · 파라미터 전체가 실려 와서,
      //    그사이 사용자가 고친 Steps · Seed 나 방금 감지한 해상도를 덮는다(Codex 리뷰 2026-10-10).
      registerOption: (key, control) => {
        optBoxes[key] = control;
        if (key in lastOptionValues) applyOptionState(key, lastOptionValues[key]);
      },
      toggleOption: key => toggleOptionButton(key),
      isChecked: key => getOptionChecked(key),
    });
  })
  .catch(error => console.error('Failed to initialize option extras', error));
const pendingOptionValues = Object.create(null);
// 서버가 마지막으로 알려 준 옵션 값. control 이 **나중에** 붙는 옵션(확장 기능 팝업의 줄)이 이것으로 제 모습을 맞춘다.
const lastOptionValues = Object.create(null);
let translatorPopupRequestId = '';
let translatorPopupRequestText = '';
let translatorPopupTimer = null;
let translatorPopupSeq = 0;
const translatorHangulRe = /[가-힣ㄱ-ㅎㅏ-ㅣ]/;
const TRANSLATOR_AUTO_TRANSLATE_MS = 600;
// ---- Result history wrappers ----
const mobileHistoryMediaQuery = window.matchMedia('(max-width: 767px)');
function isMobileHistoryViewport() {
  return mobileHistoryMediaQuery.matches;
}
function syncMobileHistoryRailOpen(open) {
  document.body.classList.toggle('mobile-history-open', Boolean(open) && isMobileHistoryViewport());
}
function setHistoryRailCollapsed(collapsed, persist = true) {
  if (!resultHistory) return;
  resultHistory.setRailCollapsed(collapsed, persist);
  syncMobileHistoryRailOpen(!collapsed);
}
function toggleHistoryRail() {
  const viewerPanel = $('viewerPanel');
  const nextCollapsed = !viewerPanel?.classList.contains('collapsed');
  setHistoryRailCollapsed(nextCollapsed);
}
function toggleMobileHistoryRail() {
  setHistoryRailCollapsed(document.body.classList.contains('mobile-history-open'), false);
}
function initHistoryRail() {
  if (resultHistory) resultHistory.init();
  if (isMobileHistoryViewport()) setHistoryRailCollapsed(true, false);
}

function initResultInfoResizer() {
  if (resultInfoResizer) resultInfoResizer.init();
}

// ---- WebSocket ----

// 🎬 NAI 스트리밍: nai_preview_meta 직후 도착하는 blob은 '중간 프리뷰'로 처리한다.
let nextBlobIsPreview = false;
let naiPreviewBlobUrl = null;
// 첫 중간 그림이 덮기 **전에** 화면에 있던 것. 생성이 실패하면 이것으로 되돌린다(Codex 재리뷰 3차 2026-12-16).
let naiPreviewRestore = null;

function handleNaiPreviewBlob(data) {
  // 중간 프리뷰: 메인 뷰어에 표시만 하고 완료/히스토리/통계 처리는 하지 않는다.
  try {
    if (preview.dataset.source !== 'preview') {
      naiPreviewRestore = {
        src: preview.getAttribute('src'),
        source: preview.dataset.source || '',
        path: preview.dataset.path || '',
        shown: preview.classList.contains('show'),
      };
    }
    const url = URL.createObjectURL(data);
    if (naiPreviewBlobUrl) URL.revokeObjectURL(naiPreviewBlobUrl);
    naiPreviewBlobUrl = url;
    preview.src = url;
    preview.dataset.source = 'preview';
    preview.classList.add('show');
    emptyMsg.style.display = 'none';
  } catch (e) {
    /* 프리뷰 표시 실패는 무시 (최종 결과에는 영향 없음) */
  }
}

/** 스트리밍 중간 그림만 남긴 채 생성이 실패했을 때 그 그림을 걷고 **그 전에 보던 그림**으로 되돌린다.
 *  그대로 두면 화면은 중간 그림인데 [Inpaint] 는 '생성 중' 이라며 계속 거절한다. 비우기만 하면 [Inpaint] 가
 *  화면에 없는 이전 결과를 연다 - 되돌리면 단추가 보이는 그림을 그대로 잡는다(Codex 재리뷰 2·3차 2026-12-16). */
function discardNaiPreviewFrame() {
  if (preview?.dataset?.source !== 'preview') return;
  if (naiPreviewBlobUrl) { try { URL.revokeObjectURL(naiPreviewBlobUrl); } catch {} naiPreviewBlobUrl = null; }
  const prev = naiPreviewRestore;
  naiPreviewRestore = null;
  if (prev && prev.shown && prev.src) {
    preview.src = prev.src;
    preview.dataset.source = prev.source;
    preview.dataset.path = prev.path;
    preview.classList.add('show');
    emptyMsg.style.display = 'none';
  } else {
    preview.removeAttribute('src');
    preview.classList.remove('show');
    preview.dataset.source = prev ? prev.source : '';
    preview.dataset.path = prev ? prev.path : '';
    emptyMsg.style.display = '';
  }
  updateNaiDirectorButton();
}

function handleWsBlob(data) {
  // 🎬 NAI 스트리밍 중간 프리뷰 프레임이면 가볍게 표시만 하고 종료
  if (nextBlobIsPreview) {
    nextBlobIsPreview = false;
    handleNaiPreviewBlob(data);
    return;
  }
  // 최종 결과 도착: 남아있는 프리뷰 URL 정리
  if (naiPreviewBlobUrl) { try { URL.revokeObjectURL(naiPreviewBlobUrl); } catch {} naiPreviewBlobUrl = null; }
  naiPreviewRestore = null;
  // Live preview: blob → 메인 뷰어에 즉시 표시
  const url = URL.createObjectURL(data);
  if (blobUrl) URL.revokeObjectURL(blobUrl);
  blobUrl = url;
  latestResultBlob = data instanceof Blob ? data : null;
  // Inpaint 버튼은 '결과가 있는가' 로 열린다 - 결과가 바뀌는 이 자리에서 다시 잰다.
  updateNaiDirectorButton();
  // 인페인트 캔버스가 결과 이미지와 같은 자리에 겹쳐 있다. 새 결과가 왔는데 그대로
  // 두면 방금 돈을 쓴 그림을 캔버스가 가린다 - 결과 보기로 넘긴다(컨트롤러는 남는다).
  inpaintCanvasControl?.showResult?.();
  if (studioTabControl) studioTabControl.handleResultBlob(data);
  if (artistThumbControl && typeof artistThumbControl.handleResultBlob === 'function') {
    artistThumbControl.handleResultBlob(data);
  }
  if (characterViewerControl && typeof characterViewerControl.handleResultBlob === 'function') {
    characterViewerControl.handleResultBlob(data);
  }
  // 레퍼런스 인셋 창의 그릴 곳에도 얹는다(사용자 결정 2026-10-18) - 인셋이 켜져 있을 때 온 결과만 쥔다.
  referenceInsetWindow?.showResult?.(data);
  preview.src = url;
  preview.dataset.source = 'current';
  preview.dataset.path = '';
  preview.classList.add('show');
  emptyMsg.style.display = 'none';
  noteResultDisplayChanged();
  scheduleResultUnsavedActionRefresh(180);
  const pendingPresetRequestId = String(presetGenerationPending?.requestId || '');
  const imagePresetRequestId = String(
    latestImageMeta?.remote_preset_request_id
    || latestImageMeta?.event_preset_request_id
    || ''
  );
  const isPendingPresetResult = pendingPresetRequestId
    ? imagePresetRequestId === pendingPresetRequestId
    : (!!presetGenerationPending && (
      !!latestImageMeta?.remote_preset_request
      || !!latestImageMeta?.event_preset_request
    ));
  if (isPendingPresetResult) {
    clearPresetGenerationOptions({autoGenerate: false});
    eventPresetPanel?.focusResultImage?.();
    presetGenerationPending = null;
    maybeContinuePresetAutoGen();
  }
  // 그림이 실제로 도착했다 — 이건 성공이다. status 메시지가 순서상 먼저 올지
  // 나중일지 보장이 없어 양쪽에서 표시한다.
  lastGenerationOk = true;
  setGen(false);
  // Stats update — init_complete 이후의 blob만 카운트
  if (_initDone) {
    if (sessionGenerationStats) sessionGenerationStats.record();
  }
}

function setBootIndicator(text, progressPct, done) {
  const el = document.getElementById('bootIndicator');
  if (!el) return;
  const txt = document.getElementById('bootIndicatorText');
  const fill = document.getElementById('bootIndicatorBarFill');
  if (txt && text != null) txt.textContent = text;
  if (fill && progressPct != null) fill.style.width = Math.max(0, Math.min(100, progressPct)) + '%';
  if (done) {
    el.classList.add('done');
    setTimeout(() => { el.classList.add('hidden'); }, 900);
  } else {
    el.classList.remove('hidden', 'done');
  }
}

// ---- Boot finalization (사용자 사용 가능 시점 동기화) ----
// 사용자 입장에서 "사용 가능"이란 검색/자동완성/태그 lookup 이 동작하는 시점.
// 이는 서버의 lazy 인덱스(KR_tags + character_analysis) warmup 이 끝나야 가능하다.
// 그래서 finalize 트리거는 서버의 명시적 "lazy_indices_ready" broadcast.
// init_complete 는 캐시 도착 단계일 뿐 — 이걸로 finalize 하지 않는다.
let _bootFinalized = false;
let _bootSafetyTimer = null;
let _bootProgressTimer = null;
let _bootProgressPct = 75;
const BOOT_SAFETY_MS = 30000;  // lazy warmup 누락/실패 대비 절대 안전망 (인덱스 빌드 ~수초)

function _clearBootTimers() {
  if (_bootSafetyTimer) { clearTimeout(_bootSafetyTimer); _bootSafetyTimer = null; }
  if (_bootProgressTimer) { clearInterval(_bootProgressTimer); _bootProgressTimer = null; }
}

function finalizeBoot() {
  if (_bootFinalized) return;
  _bootFinalized = true;
  _clearBootTimers();
  setBootIndicator('Ready', 100, true);
}

function _startBootProgressAnimator() {
  // init_complete ~ lazy_indices_ready 사이에 점진적 진행률 애니메이션 (75% → 95% 캡)
  // 사용자에게 정지된 듯한 인상 방지. 실제 finalize 는 lazy_indices_ready 만이 트리거.
  if (_bootProgressTimer) clearInterval(_bootProgressTimer);
  _bootProgressPct = 75;
  setBootIndicator('Building tag indices…', _bootProgressPct, false);
  _bootProgressTimer = setInterval(() => {
    if (_bootFinalized) {
      clearInterval(_bootProgressTimer);
      _bootProgressTimer = null;
      return;
    }
    if (_bootProgressPct < 95) {
      _bootProgressPct += 1;
      setBootIndicator(null, _bootProgressPct, false);
    }
  }, 250);
}

function resetBootIndicatorState() {
  _bootFinalized = false;
  _bootProgressPct = 75;
  _clearBootTimers();
}

async function loadPromptHighlightIndex() {
  if (promptHighlightIndexPromise) return promptHighlightIndexPromise;
  promptHighlightIndexPromise = (async () => {
    try {
      await promptHighlighterReady;
      if (!promptHighlighter) return;
      const response = await fetch('/api/prompt-highlight-index', {cache: 'no-store'});
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const index = await response.json();
      promptHighlightIndexData = index;
      promptHighlighter.setTagClassificationIndex(index);
      extraPromptHighlighters.forEach(extra => extra.setTagClassificationIndex(index));
      if (index?.stats) console.info('Prompt highlight index loaded', index.stats);
    } catch (error) {
      promptHighlightIndexPromise = null;
      console.warn('Failed to load prompt highlight index', error);
    }
  })();
  return promptHighlightIndexPromise;
}

function schedulePromptHighlightIndexLoad(delayMs = 5000) {
  if (promptHighlightIndexPromise) return;
  if (promptHighlightIndexTimer) clearTimeout(promptHighlightIndexTimer);
  promptHighlightIndexTimer = setTimeout(() => {
    promptHighlightIndexTimer = null;
    if (awaitingMyRandom || pendingRandomRequestId) {
      schedulePromptHighlightIndexLoad(1000);
      return;
    }
    loadPromptHighlightIndex();
  }, Math.max(250, Number(delayMs) || 5000));
}

function onLazyIndicesReady() {
  finalizeBoot();
  schedulePromptHighlightIndexLoad();
}

// 첫 상태 베일(index.html #stateVeil) - 처음 한 번만. 재연결 때 다시 덮지 않는다.
// 걷는 때 = 첫 상태(init_complete) + 저장된 검색 풀 · 퀵 필터(첫 search_state) + 자동완성 색인(/api/startup-status).
// 사용자 제보(2026-10-22): 프롬프트만 오면 걷었더니 그 뒤 검색 풀 · 퀵 필터 · 자동완성 준비가 한참 시스템을 잡았다.
// 검색 풀 소식이 안 오면(검색한 적 없음) 10초 뒤 그 조건은 놓는다. 무엇이 안 돼도 90초 안전망.
const _veil = {initDone: false, searchDone: false, serverReady: false, polling: false};
function _veilText(text) {
  const el = document.getElementById('stateVeilText');
  if (el && el.textContent !== text) el.textContent = text;
}
function _veilStep() {
  if (!document.getElementById('stateVeil')) return;
  if (!_veil.initDone) { _veilText('이전 작업 상태를 불러오는 중…'); return; }
  if (!_veil.searchDone) { _veilText('검색 풀 · 퀵 필터를 적용하는 중…'); return; }
  if (!_veil.serverReady) { _veilText('자동완성 색인을 준비하는 중…'); return; }
  liftStateVeil();
}
async function _pollStartupStatus() {
  if (_veil.polling) return;
  _veil.polling = true;
  while (!_veil.serverReady && document.getElementById('stateVeil')) {
    try {
      const res = await fetch('/api/startup-status', {cache: 'no-store'});
      if (res.ok && (await res.json()).ready) _veil.serverReady = true;
    } catch (_) { /* 서버가 아직이면 다음 차례 */ }
    _veilStep();
    if (!_veil.serverReady) await new Promise(r => setTimeout(r, 700));
  }
  _veil.polling = false;
}
function veilInitComplete() {
  if (_veil.initDone) return;
  _veil.initDone = true;
  setTimeout(() => { _veil.searchDone = true; _veilStep(); }, 10000);
  _veilStep();
  void _pollStartupStatus();
}
function veilSearchState() {
  if (_veil.searchDone) return;
  _veil.searchDone = true;
  _veilStep();
}
function liftStateVeil() {
  const veil = document.getElementById('stateVeil');
  if (!veil || veil.classList.contains('lifted')) return;
  veil.classList.add('lifted');
  setTimeout(() => veil.remove(), 400);
}
setTimeout(liftStateVeil, 90000);

function onInitComplete() {
  _initDone = true;
  veilInitComplete();
  // 캐시 리플레이 도착 — 아직 사용 가능 단계 아님.
  // lazy 인덱스 warmup 완료 broadcast 가 와야 finalize.
  resetBootIndicatorState();
  _startBootProgressAnimator();
  // 절대 안전망 — broadcast 누락/예외 시에도 indicator 가 영원히 회전하지 않도록
  _bootSafetyTimer = setTimeout(finalizeBoot, BOOT_SAFETY_MS);
  // 재연결 시 열려있는 모듈 자동 리프레시 (캐시 fallback 적용 위해)
  if (currentModuleId && !isModuleStateGuarded(currentModuleId)) {
    requestModuleState(currentModuleId);
  }
  // 떠 있는 창(조건부)은 currentModuleId 가 아니다 - 열려 있으면 따로 다시 받는다.
  // 없으면 연결 전·재연결 중에 연 창이 영영 빈 채로 남는다.
  if (conditionalPromptWindow && conditionalPromptWindow.isOpen()) requestModuleState('conditional_prompt');
  if (e621Window && e621Window.isOpen()) requestModuleState('e621_event');
  if (promptEngineeringWindow && promptEngineeringWindow.isOpen()) requestModuleState('prompt_engineering');
  if (autoSavePanel?.isWindowOpen?.()) requestModuleState('auto_save');
  if (saveDirectoryPanel?.isWindowOpen?.()) requestModuleState('save_directory');
  // 재시작/재연결 시 NAI 전용 도구(character/charref/vibe) 배지·Activated 요약 하이드레이션:
  // 모듈을 열지 않아도 복원된 활성 상태가 배지에 즉시 반영되도록 접속 직후 module_state 요청.
  for (const naiToolId of ['character', 'character_reference', 'vibe_transfer']) {
    if (naiToolId !== currentModuleId) requestModuleState(naiToolId);
  }
  // Frozen wildcard bar hydration — session-only freezes survive a front-end
  // reload while the backend stays up; pull them so the bar repopulates.
  if (currentModuleId !== 'wildcard') requestModuleState('wildcard');
  // Extensions 퀵 버튼(Tools/Fn)은 탭을 열지 않아도 부팅 직후 나타나야 한다.
  requestModuleState('extensions');
  // 메인 [Quick](즐겨찾기 PE)도 PE 창을 안 열어도 떠야 한다 - 목록이 PE 상태에 실려 온다(사용자 지시 2026-10-23).
  if (currentModuleId !== 'prompt_engineering' && !(promptEngineeringWindow && promptEngineeringWindow.isOpen())) {
    requestModuleState('prompt_engineering');
  }
  // 다중 계정 명부. 패널 생성 시점에는 소켓이 아직 안 열려 있을 수 있어(모듈은
  // 비동기 import 라) 여기서 한 번 더 청한다 - 안 그러면 설정 화면의 계정 목록이
  // '불러오는 중' 에서 영영 안 벗어난다.
  if (naiAccountPanel) naiAccountPanel.requestAccounts();
  scheduleInitialHistoryRefresh();
  scheduleInitialStateRefresh();
  const cachedPe = moduleStateCache.get('prompt_engineering');
  if (cachedPe) refreshHiresPresetSwapOptions(cachedPe);
  // 첫 동기 상태 요청들 뒤에서만 무거운 색인 예열을 허용한다. 재연결 때 다시 보내도 무해하다.
  if (ws && ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify({type: 'startup_ui_batch_end'}));
}

function afterWsJsonMessage(m) {
  if (m.type === 'event_map_random_link') { window.eventMap?.receiveRandomLink?.(m); window.eventStaging?.paint?.(); }
  if (m.type === 'event_map_staging') window.eventStaging?.receiveCount?.(m);
  if (m.type === 'event_map_staging_presets') window.eventStaging?.receivePresets?.();
  if (m.type === 'event_map_draft') window.draftMode?.receive?.(m);
  // Update search count from prompt_generated
  if (m.type === 'prompt_generated' && 'remaining' in m) {
    if (searchPanelControl) searchPanelControl.updatePromptGeneratedCount(m);
  }
  // Random 이 굴린 캐릭터 · 조건부 override 는 캐릭터 상태로 오지 않는다 - [적용 상태] · 토큰 칸을 위해 새로 청한다.
  if (m.type === 'prompt_generated') scheduleCharacterStateRefresh();
  // [메인 랜덤 버튼 연결] + [생성 버튼 → 랜덤 아티스트] - 서버가 뽑은 작가로 아티스트 창의 격자를 넘겨 고른다.
  if (m.type === 'prompt_generated' && m.random_artist) void artistThumbControl?.focusRandomArtist?.(m.random_artist);
  if (m.type === 'prompt_generated') artistThumbControl?.refreshLinkSources?.();
  // 랜덤 도구가 바뀌었다(작가 패널 [고정] · [숨김] · 다른 탭의 토글) - 패널과 아티스트 창이 같은 값을 보게 한다.
  if (m.type === 'artist_random_tools') {
    artistLinkPanel?.receiveTools(m.tools);
    artistThumbControl?.receiveRandomTools?.(m.tools);
  }
  // 삽입 그룹 판 - 어느 탭의 조작이든 같은 목록을 본다.
  if (m.type === 'artist_insert_tracker') artistInsertTray?.receive(m.tracker);
  // [이번 세션 중복 스킵] 으로 뽑을 작가가 바닥났다 - 뽑을 때마다 빨간 알림(사용자 지정 2026-11-04 · 서버는 중복 허용으로 뽑았다).
  if (m.type === 'artist_pool_exhausted') {
    showToast('아티스트 풀 소진됨 - 이번 세션에 다 뽑아서 중복을 허용해 뽑았습니다', 'error');
  }
}

function onWsMessageError(error) {
  console.warn('Failed to handle WebSocket message', error);
}

/** 방금 나간 해상도를 **표시만** 갱신한다.
 *  `_collectCurrentParams` 가 콤보를 읽으므로, 사용자가 Rnd Res 를 끄는 순간
 *  화면에 보이던 그 값이 곧 생성값이 된다 - 서버에 심지 않아도 '고정' 이 성립한다.
 *  ⚠️ 서버에 심지 **않는다**(setParam 금지). 심으면 사용자가 고른 기준 해상도가
 *     추첨값으로 덮인다. 시드는 심고 있지만(주석에 '무해' 라고 적혀 있다) 해상도는
 *     사용자가 직접 고른 값이라 무게가 다르다. */
function applyDispatchedResolutionDisplay(m) {
  // ⚠️ **인페인트 세션 중에는 비추지 않는다**(사용자 제보 2026-08-29).
  //    그때 나가는 해상도는 **캔버스 크기**이지 사용자의 생성 해상도가 아니다.
  //    비추면 그 값이 `dispatchedResolutionLabel` 에 들어가고, 뒤이어 Rnd Res 를 끄거나
  //    시드 알약을 잠그는 순간 **메인 파라미터로 심긴다** - 실측: 세션을 닫고 앱을
  //    껐는데도 `remote_params.resolution` 이 `1536 x 1024` 로 남아 목록에 끼고
  //    유료 표시가 켜져 있었다. 캔버스 크기는 도크가 따로 보여 준다.
  if (virtualCharacterSession()) return;
  const width = Number(m?.params?.width);
  const height = Number(m?.params?.height);
  if (!Number.isFinite(width) || !Number.isFinite(height) || width <= 0 || height <= 0) return;
  // 사용자가 셀렉트를 만지는 중이면 건드리지 않는다(시드 박스와 같은 예의).
  if (document.activeElement === paramEls?.resolution || document.activeElement === qResolution) return;
  const label = `${Math.trunc(width)} x ${Math.trunc(height)}`;
  dispatchedResolutionLabel = label;
  ensureSelectValue(paramEls.resolution, label);
  ensureSelectValue(qResolution, label);
  paramEls.resolution.value = label;
  if (qResolution) qResolution.value = label;
  refreshResolutionPresetDisplay(currentMode || modeSelect?.value || 'NAI', label);
}

function onGenerationDispatched(m) {
  // 고른 모델을 서버가 몰라 요청을 못 만들었다 - 생성 버튼은 러너까지 안 가고 **여기서** 막힌다.
  // 문장은 바로 뒤 `toast` 가 알리니, 여기서는 고칠 자리로 데려가는 일만 한다(`generation_error` 와 같은 일).
  if (m && m.ok === false && m.model_unknown) { guideModelReselect(); return; }
  // 실제 디스패치된 시드를 Params 패널 시드 박스에 반영한다 — Seed Fix OFF면 서버가
  // 요청마다 시드를 재추첨하므로(534fa55) 박스의 직전 값과 어긋난다. 구체 시드(>=0)일
  // 때만 갱신한다(WEBUI/COMFYUI의 -1은 백엔드 랜덤 위임이라 실행 시드를 아직 모름 -
  // WEBUI 는 결과가 나올 때 `updateMeta` 가 `executed_seed_sync` 로 채운다).
  // 사용자가 시드 박스를 편집 중이거나 COMFYUI Free 잠금 표시 중에는 건드리지 않는다.
  if (!m || m.ok !== true) return;
  // 방금 **실제로 나간** 해상도를 콤보에 비춰 준다. Rnd Res 는 매 생성마다 새로 뽑는데
  // (프론트 `_collectCurrentParams` / 백엔드 `_reroll_random_resolution`) 콤보는 그걸
  // 몰라 옛 값을 보여 줬다 - 실측: 그림은 1024x1024 인데 콤보는 `1088 x 960`.
  // 바로 아래에서 **시드는** 이미 이렇게 되돌려 쓰고 있었다. 해상도만 빠진 비대칭이다.
  // ⚠️ 시드 판정(`seed >= 0`)보다 **앞**이다. WEBUI/COMFYUI 는 백엔드가 시드를 굴려
  //    `-1` 로 오지만 해상도는 알고 있다 - 뒤에 두면 그 두 모드에서 영영 안 비친다.
  applyDispatchedResolutionDisplay(m);
  applyExecutedSeed(m, Number(m.params?.seed));
}

/** 실제로 쓰인 시드를 시드 박스 · 좌하단 알약 · 고정 값에 반영한다.
 *  NAI 는 디스패치 때 시드를 알아 `onGenerationDispatched` 가 부르고,
 *  WEBUI 는 결과가 나와서야 알아(디스패치 땐 -1) `updateMeta` 가 `executed_seed_sync` 로 부른다.
 *  `m.params` 에는 seed / width / height / interactive_mode_request 만 있으면 된다. */
function applyExecutedSeed(m, seed) {
  if (!Number.isFinite(seed) || seed < 0) return;
  // 2^53 을 넘는 시드는 JSON 에서 이미 끝자리가 바뀌어 왔다 — 되돌려 쓰면 사용자가 친 시드를 망친다.
  // 이 경우 시드 박스(사용자가 친 그대로)를 믿고 아무것도 덮지 않는다.
  if (!Number.isSafeInteger(Math.trunc(seed))) return;
  // **Interactive 캡처를 먼저 한다.** 아래 두 가드는 '시드 박스를 건드리지
  // 않는다' 는 뜻이지 '이 생성을 없던 일로 한다' 는 뜻이 아니다. 뒤에 두었더니
  // 시드 입력란에 포커스를 둔 채 Ctrl+Enter 로 생성하면 잠금이 그 생성을 놓쳤다
  // (Codex 리뷰 2026-08-10).
  captureInteractiveSeed(m, seed);
  // 좌하단 고정 알약이 물 값도 **여기서** 잡는다. 위 Interactive 캡처와 같은 이유로
  // 아래 두 가드보다 먼저다 — 가드는 '시드 박스를 건드리지 않는다' 는 뜻이다.
  captureSeedLockDispatch(m, seed);
  if (!paramEls?.seed || document.activeElement === paramEls.seed) return;
  if (isComfyUiFreeWorkflowActive()) return;
  const seedText = String(Math.trunc(seed));
  paramEls.seed.value = seedText;
  // remote_params에도 동기화 — 이후 Seed Fix를 켜면 메인 Generate(박스 직독)뿐
  // 아니라 시드 없는 overrides로 enqueue되는 서버 주도 경로(프리셋/Character Viewer
  // 등)도 같은 "마지막 실사용 시드"에 고정되게 한다(Codex High). Seed Fix OFF인
  // 동안의 영속은 무해 — 서버 리셋 가드(534fa55)가 매 요청 재추첨한다.
  setParam('seed', seedText);
  // 좌하단 고정 알약은 이 숫자를 라벨로 쓴다 — 갱신을 안 하면 옛 시드를 계속 보여 준다.
  renderSeedLockPill();
}

/** Interactive '시드 고정' 이 쓸 값 — **그 모드로 나간 것만** 잡는다.
 *  캐릭터 뷰어·프리셋이 중간에 끼어도 남의 시드를 물지 않게, 백엔드가
 *  이 디스패치가 Interactive 것인지 함께 실어 준다(headless_generation_service). */
function captureInteractiveSeed(m, seed) {
  if (!m.params?.interactive_mode_request) return;
  interactiveLastSeed = Math.trunc(seed);
  // 해상도도 함께 잡는다 — 시드만 같고 크기가 달라지면 구도가 그대로일 수 없다.
  const w = Number(m.params?.width), h = Number(m.params?.height);
  if (Number.isFinite(w) && Number.isFinite(h) && w > 0 && h > 0) {
    interactiveLastRes = {w: Math.trunc(w), h: Math.trunc(h)};
  }
  saveInteractiveSeedMemo();
  // 버튼에 적힌 숫자를 그때 바로 고친다 — 렌더가 걸릴 일이 따로 없어서,
  // 안 부르면 생성이 끝나도 '(숫자 없음)' 인 채로 남는다(실측).
  interactivePanel?.refreshSeedLock?.();
}

// 마지막 Interactive 생성의 시드·해상도를 브라우저에 남긴다.
// 이것은 '잠금 값' 이 아니라 **사실의 기록**이다 — 새로고침 뒤에 고정을 켜면
// 출처를 아는 값을 집을 수 있어야 한다. 예전에는 시드 박스로 폴백했는데,
// 그 값은 캐릭터 뷰어·프리셋 것일 수 있어 출처 모를 시드가 잠겼다(Codex 리뷰).
const INTERACTIVE_SEED_KEY = 'naia.interactive.lastseed.v1';

/** 이 기록이 어느 백엔드의 것인가. NAI 의 시드를 COMFYUI 에서 다시 쓰면
 *  숫자만 같고 그림은 전혀 다르다 — 모드가 다르면 안 쓴다(Codex P2). */
function seedMemoMode() {
  return String(currentMode || modeSelect?.value || 'NAI');
}

function saveInteractiveSeedMemo() {
  try {
    localStorage.setItem(INTERACTIVE_SEED_KEY,
      JSON.stringify({mode: seedMemoMode(), seed: interactiveLastSeed, res: interactiveLastRes}));
  } catch (_) { /* 용량 초과·프라이빗 모드 — 기억 못 하는 것이 기능을 막지는 않는다 */ }
}

function loadInteractiveSeedMemo() {
  try {
    const raw = JSON.parse(localStorage.getItem(INTERACTIVE_SEED_KEY) || 'null');
    if (!raw || typeof raw !== 'object') return;
    // 모드가 적혀 있고 지금과 다르면 남의 시드다 — 안 되살린다. 모드가 없는
    // 옛 기록은 NAI 로 본다(그때는 NAI 만 캡처됐다).
    if (String(raw.mode || 'NAI') !== seedMemoMode()) return;
    const s = Number(raw.seed);
    if (Number.isFinite(s) && s >= 0) interactiveLastSeed = Math.trunc(s);
    const w = Number(raw.res?.w), h = Number(raw.res?.h);
    if (Number.isFinite(w) && Number.isFinite(h) && w > 0 && h > 0) {
      interactiveLastRes = {w: Math.trunc(w), h: Math.trunc(h)};
    }
  } catch (_) {}
}
// 호출은 **`let` 선언 뒤**다(아래 참조). 여기서 부르면 TDZ ReferenceError 가
// 나는데 위 try/catch 가 그걸 삼켜서, 복원이 조용히 실패했다(실측).

// Interactive 로 나간 마지막 디스패치의 실제 시드. '시드 고정' 이 이걸 다시 쓴다.
let interactiveLastSeed = null;
// 그 생성의 해상도 {w, h}. 시드와 한 벌로 묶인다.
let interactiveLastRes = null;
// 지난 세션이 남긴 값을 여기서 되살린다 — **선언 뒤여야 한다**(TDZ).
loadInteractiveSeedMemo();

/** 시드 고정을 **켜는 순간** 직전 생성의 시드를 집는다.
 *
 *  이 세션에서 Interactive 로 한 장이라도 만들었으면 그 값이 이미 있다. 없을
 *  때(새로고침 직후 등)는 시드 박스를 본다 — 앱이 디스패치마다 거기에 실제
 *  시드를 적어 두고 remote_params 로 영속하므로, 그것이 '직전 생성' 에 가장
 *  가까운 값이다.
 *
 *  **한 번만 집는다.** 이후로는 Interactive 디스패치만 이 값을 바꾼다 —
 *  계속 박스를 따라가게 두면 캐릭터 뷰어·프리셋이 중간에 끼는 순간 남의
 *  시드로 조용히 갈아탄다. */
function adoptSeedForLock() {
  // 해상도는 시드와 따로 본다 — 시드는 있는데 해상도만 비어 있을 수 있다.
  if (interactiveLastRes == null) {
    const cur = currentResolutionWH();
    if (cur) interactiveLastRes = cur;
  }
  // **시드 박스로 폴백하지 않는다.** 그 값은 캐릭터 뷰어·프리셋 것일 수 있어,
  // 출처 모를 시드와 지금 해상도의 임의 조합이 잠긴다(Codex 리뷰 2026-08-10).
  // 새로고침 뒤에도 잡을 값이 있도록 마지막 Interactive 시드를 따로 기억해 둔다
  // (loadInteractiveSeedMemo). 그것마저 없으면 다음 Interactive 생성을 기다린다.
}

/** 백엔드를 바꾸면 앞 모드에서 잡아 둔 시드는 버린다. 메모(localStorage)는
 *  모드가 적혀 있어 스스로 걸러지지만, **메모리 값은 그대로 남아** 모드를 바꾼
 *  직후 고정을 켜면 남의 시드가 잠겼다(Codex P2). 새 모드의 기록이 있으면
 *  그것으로 갈아 끼우고, 없으면 비운다. */
function resetInteractiveSeedForMode() {
  interactiveLastSeed = null;
  interactiveLastRes = null;
  loadInteractiveSeedMemo();
  interactivePanel?.refreshSeedLock?.();
}

/** 지금 화면에 걸린 해상도 {w, h}. 못 읽으면 null.
 *  `getCurrentResolution` 은 전역 함수가 아니라 다른 모듈에 넘기는 콜백이라
 *  여기서 부를 수 없다(실측: 그대로 두면 ReferenceError). 같은 소스를 직접 읽는다. */
function currentResolutionWH() {
  const label = String(paramEls?.resolution?.value || qResolution?.value || '');
  const m = label.replace(/×/g, 'x').match(/(\d{2,5})\s*x\s*(\d{2,5})/);
  if (!m) return null;
  const w = Number(m[1]), h = Number(m[2]);
  return (w > 0 && h > 0) ? {w, h} : null;
}

const wsMessageHandlers = {
  image_meta: updateMeta,
  nai_preview_meta: () => { nextBlobIsPreview = true; },
  // **완료인지 실패인지 여기서 가른다.** `is_generating:false` 는 성공·실패·큐잉이
  // 모두 같은 모양으로 온다(generation_runner: "completed" / "error" / "queued").
  // Interactive Auto Gen 반복이 이 신호로 다음 장을 예약하므로, 구분하지 않으면
  // 인증 오류·크레딧 부족 같은 실패에서 같은 요청을 딜레이마다 무한 재시도한다
  // (Codex 리뷰 2026-08-08).
  status: m => {
    // ⚠️ **생성 중에 온 `queued`·`blocked` 는 완료가 아니다.** 서버는 요청을 넣자마자
    //    보낸 창에만 `{is_generating:false, message:'queued'}` 를 돌려준다(막혔으면
    //    'blocked'). 생성 중에 더 넣으면 이것이 도는 장의 상태를 꺼 버려 타이머·진행바가
    //    멈추고, "끝났다" 를 기다리는 루프(Interactive Auto Gen 등)가 다음 장을 예약한다.
    //    러너가 먼저 다음 장의 true 를 보내고 이 false 가 뒤따라오는 순서 역전도 있다
    //    (Fable 검토 2026-09-23). 쉬는 중에 온 queued 는 그대로 통과한다.
    const msg = String(m.message || '');
    if (!m.is_generating && generating && (msg === 'queued' || msg === 'blocked')) return;
    if (!m.is_generating) lastGenerationOk = (msg === 'completed');
    // 멈춘 장(Queue 패널 Stop)이 Find [생성] 이었다 - 결과도 generation_error 도 안 오므로 그 기다림만 여기서 푼다.
    // 서버가 그 장의 id 를 실어 줄 때만(다른 장을 멈춘 것으로 대기 중인 Find [생성] 을 풀지 않는다).
    if (!m.is_generating && msg === 'cancelled' && m.character_viewer_request_id) {
      characterQuickPanel?.noteCharacterError?.({character_viewer_request_id: String(m.character_viewer_request_id)});
    }
    // V5 Scene 연속 생성의 런 표. 완료가 **누구 것인지** 가르는 유일한 단서다 -
    // 이 알림은 모든 탭에 가므로, 표가 없으면 남의 완료로 자기 컷을 넘긴다.
    lastGenerationRunTag = String(m.v5_scene_run || '');
    // 서버가 "모든 계정의 무료 사용량이 0%" 라고 알려 준다. 프런트가 돌리는 루프는
    // 서버의 Auto Gen 스위치를 안 보므로, 이 신호가 없으면 계속 유료로 낸다(Codex BLOCK).
    lastGenerationQuotaStop = !!m.quota_exhausted;
    lastGenerationHistoryStop = !!m.history_limit_stopped;
    if (lastGenerationHistoryStop) {
      cancelInteractiveAutoGen();
      v5SceneControl?.stopRun?.();
    }
    setGen(m.is_generating);
  },
  generation_error: m => {
    lastGenerationOk = false;
    discardNaiPreviewFrame();
    // Find [생성] 이 기다리던 것이 실패했을 수 있다 - 일반 실패는 요청 id 를 안 싣는다(퀵 패널이 다 푼다).
    characterQuickPanel?.noteCharacterError?.({});
    cancelInteractiveAutoGen();
    // 연속 생성도 여기서 끊는다 - 실패를 딜레이마다 다시 보내면 크레딧이 탄다.
    // ⚠️ **내 런일 때만** 끊는다. 이 알림도 모든 탭에 가므로 표를 안 보면 남의
    //    실패로 내 연속 생성이 멈춘다(Codex CONCERN). 표 대조는 패널이 한다.
    v5SceneControl?.notifyGenerationDone?.(false, String(m.v5_scene_run || ''));
    // ⚠️ 모델 미상은 바로 앞 `toast` 메시지가 이미 알렸다 - 여기서 또 띄우면 같은 말이
    //    두 번 쌓인다. 여기서는 **고칠 자리로 데려가는 일**만 한다.
    if (m && m.model_unknown) { guideModelReselect(); return; }
    // ANIMA 엔진이 Visual C++ 재배포 패키지가 없어 켜지지 못했다(계약 §15.1) - 받는 단추가 있는 04 ANIMA 로 데려간다
    // (엔진 오류 밑에 [설치 파일 받기]). 설치하기 전에는 몇 번을 다시 생성해도 같은 실패라 고칠 자리를 바로 연다.
    if (m && /\bVCREDIST_MISSING\b/.test(String(m.message || ''))) {
      showToast('Microsoft Visual C++ 재배포 패키지(x64)가 필요합니다 — API 설정 › 04 ANIMA 에서 받을 수 있습니다', 'error');
      openApiPopup();
      switchSetupTab('anima');
      return;
    }
    if (m && m.message) showToast(m.message, 'error', true);
  },
  prompt_generated: updatePromptOnly,
  random_failed: onRandomFailed,
  prompt_sync: syncPrompts,
  prompt_tokens: applyPromptTokenPayload,
  options: syncOptions,
  params: updateParams,
  generation_dispatched: onGenerationDispatched,
  img2img_generation_state: onImg2ImgGenerationState,
  mode: m => {
    syncMode(m.mode);
    // 글로벌 정책: 모드 전환 시 확장 퀵 팝업은 stale(모드별 선택지) — 닫고 재요청.
    if (extensionsPanel) extensionsPanel.onApiModeChanged?.();
  },
  result_enhance_state: m => { if (resultEnhance) resultEnhance.handleState(m); },
  result_upscale_state: m => { resultImageActions?.handleActionState?.('upscale', m); },
  result_outpaint_state: m => { resultImageActions?.handleActionState?.('outpaint', m); },
  grok_i2i_state: m => { if (grokI2iModal) grokI2iModal.onState(m); },
  nai_director_state: m => { if (naiDirectorModal) naiDirectorModal.onState(m); },
  grok_i2v_state: m => { if (grokI2vModal) grokI2vModal.onState(m); },
  grok_video_registered: m => { if (grokVideoHistory) grokVideoHistory.register(m.rel_path, m.video_id); },
  result_enhance_config: m => {
    pendingResultEnhanceConfig = m;
    if (resultEnhance) resultEnhance.setConfig(m);
  },
  queue_state: m => {
    queuePending = Array.isArray(m?.items) ? m.items.length : 0;
    if (queuePanel) queuePanel.handleState(m);
    presetBenchControl?.handleQueueState?.(m);   // 큐 패널에서 지운 벤치 요청을 접는다
    promptEngineeringPopupRenderers?.handleQueueState?.(m);   // Manage Preset 일괄 생성 - 지운 장은 접고 다음 장
    // 대기 수는 Generate 단추에 보인다. 생성 중에는 타이머가 100ms 마다 다시 그린다.
    if (!generating) updateGenerateButtonMode();
  },
  character_asset_generation_error: m => {
    if (characterAssetControl) characterAssetControl.handleGenerationError(m);
    characterBuilderV5Control?.handleGenerationError?.(m);
  },
  preset_bench_generation_error: m => {
    // Manage Preset 썸네일 일괄 생성도 벤치 조립을 써서 같은 오류로 돌아온다 - 제 요청 id 만 받는다.
    if (promptEngineeringPopupRenderers?.handlePresetBenchError?.(m)) return;
    presetBenchControl?.handleGenerationError?.(m);
  },
  prompt_engineering_preset_batch_thumb_updated: m => { promptEngineeringPopupRenderers?.handlePresetBatchThumbUpdated?.(m); },
  comfyui_workflow_state: onComfyUiWorkflowState,
  mode_result: onModeResult,
  api_status: updateApiStatus,
  no_api_result: m => setupController?.onNoApiResult(m),
  verify_result: onVerifyResult,
  clear_api_result: onClearApiResult,
  setup_blocked: onSetupBlocked,
  probe_result: onProbeResult,
  anlas_update: onAnlasUpdate,
  nai_preview_result: onNaiPreviewResult,
  nai_usage_update: onNaiUsageUpdate,
  nai_accounts: m => { if (naiAccountPanel) naiAccountPanel.onAccounts(m); },
  nai_account_result: m => { if (naiAccountPanel) naiAccountPanel.onAccountResult(m); },
  module_state: onModuleState,
  hires_preset_overlay: _applyHiresOverlayResponse,
  prompt_engineering_preset_thumbnail_updated: onPromptEngineeringPresetThumbnailUpdated,
  search_state: onSearchState,
  rating_update: onRatingUpdate,
  search_progress: onSearchProgress,
  search_loading: onSearchLoading,
  bucket_dates: onBucketDates,
  search_history: m => { if (searchPanelControl) searchPanelControl.onSearchHistory(m); },
  temporary_search_state: m => {
    temporarySearchState = m;
    temporarySearchWorkspace = m.workspace_id || 'normal';
    if (ws) {
      ws._searchWorkspace = temporarySearchWorkspace;
      ws._searchUploadToken = m.upload_token || '';
    }
    quickFilter?.setTemporaryMode(!!m.active);
    if (temporarySearchPreview) temporarySearchPreview.onState(m);
    else if (m.active || m.pending) searchQuickWindow?.setTemporaryBusy(true, '다른 창에서 임시 검색 중');
    else searchQuickWindow?.setTemporaryBusy(false);
  },
  search_export_preview: m => { if (searchPanelControl) searchPanelControl.onExportPreview(m); },
  depth_state: onDepthState,
  depth_sample: onDepthSample,
  tag_search_result: onTagSearchResult,
  // 사전 카드(tagAssist)와 Interactive 칩 툴팁이 같은 응답을 나눠 쓴다.
  // pending = 태그 사전을 아직 읽는 중이라는 답(첫 기동) - 카드는 tagAssist 가 다시 묻는다, 다른 소비자에겐 안 준다.
  tag_lookup_result: m => { onTagLookupResult(m); if (!m.pending) interactivePanel?.onTagInfo?.(m); },
  // source: 'e621' = E621 연구모듈의 검색칸이 청한 답 - 메인 자동완성 창과 섞지 않는다.
  autocomplete_result: m => (m && m.source === 'e621' ? (e621EventPanel && e621EventPanel.onSuggest(m)) : onAutocompleteResult(m)),
  translation_result: onTranslationResult,
  tag_filter_result: onTagFilterResult,
  // 할당이 바뀌면(재적용 · 커밋 · 새 칩) 열린 이벤트 압축 창도 다시 묻는다.
  tag_filter_assigned: m => { onTagFilterAssigned(m); eventCompressWindow?.refresh(); },
  tag_filter_stale: onTagFilterStale,
  tag_filter_update: onTagFilterUpdate,
  event_compress_state: m => { if (eventCompressWindow) eventCompressWindow.onState(m); else paintEventCompressButton(m); },
  tag_filter_ac_result: onTagFilterAcResult,
  event_corpus_status_result: m => eventCorpusHandlers?.onStatus(m),
  event_corpus_query_result: m => eventCorpusHandlers?.onQuery(m),
  interactive_autocomplete_result: m => interactiveAutocomplete?.onResult(m),
  interactive_related_result: m => interactiveAutocomplete?.onResult(m),
  storage_list: onStorageList,
  wildcard_manager: onWildcardManager,
  filter_reset: onFilterReset,
  // 확장이 비싼 작업 전에 사용자 동의를 받는 창(ctx.request_confirmation).
  // 답은 **패널 action 버튼을 누른 것과 같은 경로**로 되돌아간다 - 백엔드가
  // 준 key 를 그대로 set_module_param 으로 보낸다. 임의 key 가 와도
  // apply_panel_param 이 '선언된 action 필드' 만 실행하므로 안전하다.
  extension_confirm: m => {
    const confirmKey = String(m.confirm_key || '');
    if (!confirmKey) return;
    // 확장이 준 줄바꿈을 살린다. showAppDialog 는 message 를 통째로 escHtml
    // 하므로 줄바꿈이 뭉개진다 - 줄마다 escape 한 뒤 <br> 로 잇는다
    // (messageHtml 계약: 호출자가 sanitize 한다).
    const lines = String(m.message || '').split(String.fromCharCode(10)).map(escHtml).join('<br>');
    showAppDialog('', {
      title: m.title || '확인',
      messageHtml: lines,
      okText: m.confirm_label || '확인',
      cancelText: m.cancel_label || '취소',
    }).then(ok => {
      const key = ok ? confirmKey : String(m.cancel_key || '');
      if (!key) return;   // 취소 키를 안 준 확장은 취소를 알릴 곳이 없다.
      setModuleParam('extensions', key, true);
    });
  },
  toast: m => { showToast(m.message, m.level || 'success'); if (m.sound) playNotifySound(); if (m.sound === 'complete') flashTaskbarAttention(); },
  comfyui_sampling_mode_swapped: m => {
    // 백엔드 ComfyUI 자동 EPS↔ANIMA 스왑 확정 — UI sampling 플래그를 새 모드로 동기화.
    // (경고 토스트는 별도 toast 메시지로 처리됨)
    const sm = m.sampling_mode;
    if (sm === 'eps' || sm === 'v_prediction' || sm === 'anima') setSamplingMode(sm);
  },
  character_viewer_error: m => {
    characterQuickPanel?.noteCharacterError?.(m);
    if (characterViewerControl && typeof characterViewerControl.handleGenerationError === 'function') {
      characterViewerControl.handleGenerationError(m);
    } else {
      showToast(m.message || 'Character Viewer generation failed', 'error');
    }
  },
  event_preset_generation_error: onEventPresetGenerationError,
  preset_generation_error: onEventPresetGenerationError,
  sequence_preset_generation_error: m => showToast(
    `시퀀스 컷${m.frame ? ' ' + m.frame : ''} 생성 실패: ${m.message || 'failed'}`, 'error'),
  inpaint_sequence_generation_error: m => showToast(
    `I.Sequence 컷${m.frame ? ' ' + m.frame : ''} 생성 실패: ${m.message || 'failed'}`, 'error'),
  load_prompt: m => onLoadPrompt(m.prompt),
  viewer_new_image: onViewerNewImage,
  viewer_history_removed: onViewerHistoryRemoved,
  viewer_history_cleared: onViewerHistoryCleared,
  session: onSession,
  init_complete: onInitComplete,
  lazy_indices_ready: onLazyIndicesReady,
};

const remoteWsClientReady = import('./js/core/remoteWsClient.mjs?v=20260829-mark0')
  .then(({createRemoteWsClient}) => {
    wsClient = createRemoteWsClient({
      window,
      location,
      WebSocket,
      BlobClass: Blob,
      handlers: new Proxy(wsMessageHandlers, {get: (target, type) => {
        const handler = target[type];
        if (!handler) return handler;
        return message => {
          const scoped = /^(search_|tag_filter_|depth_|bucket_dates$|filter_reset$|rating_update$)/.test(String(type));
          if (scoped && message._search_workspace && message._search_workspace !== temporarySearchWorkspace) return;
          handler(message);
        };
      }}),
      onBlob: handleWsBlob,
      afterJson: afterWsJsonMessage,
      onMessageError: onWsMessageError,
      onSocketChange: socket => {
        ws = socket;
        if (!socket) return;
        socket._searchWorkspace = temporarySearchWorkspace;
        const send = socket.send.bind(socket);
        socket.send = data => {
          if (typeof data === 'string' && data.startsWith('{')) {
            const payload = JSON.parse(data);
            // 보내지 않고 삼킨 것을 false 로 알린다(진짜 WebSocket.send 는 undefined) - 결과 보정 잠금이 끝 상태를 기다리며 남지 않게.
            if (temporarySearchPreview?.isRestoring()) return false;
            payload._search_workspace = temporarySearchWorkspace;
            data = JSON.stringify(payload);
          }
          return send(data);
        };
      },
      onOpen: socket => {
        void window.eventMap?.refreshRandomLink?.();
        // 스테이징도 다시 받는다 - 서버가 늦게 떴거나 다시 켜졌으면 첫 조회가 실패해 S 단추 · 배지가 비어 있다(재실행 점검 2026-10-15).
        void window.eventStaging?.reconnected?.();
        void window.draftMode?.reload?.();
        _initDone = false;
        setBootIndicator('Loading state…', 60, false);
        if (setupController) setupController.resetInitialProbe();
        setLauncherConn(true);
        scheduleInitialStateRefresh();
        // 다중 계정 명부는 소켓이 열리는 이 시점이 가장 이르다. 모듈이 아직
        // 안 만들어졌으면 모듈 쪽이 스스로 되묻는다(naiAccountPanel.requestAccounts).
        if (naiAccountPanel) naiAccountPanel.requestAccounts();
        void remoteAccessPanel?.refresh();
        // probe 는 api_status 첫 수신 시점에 1회 실행 (updateApiStatus 내부에서 트리거).
      },
      onClose: () => {
        temporarySearchPreview?.disconnected();
        temporarySearchWorkspace = 'normal';
        temporarySearchState = null;
        if (initialStateRefreshTimer) {
          clearTimeout(initialStateRefreshTimer);
          initialStateRefreshTimer = null;
        }
        if (promptHighlightIndexTimer) {
          clearTimeout(promptHighlightIndexTimer);
          promptHighlightIndexTimer = null;
        }
        if (initialHistoryRefreshTimer) {
          clearTimeout(initialHistoryRefreshTimer);
          initialHistoryRefreshTimer = null;
        }
        // 대기 중인 코퍼스 질의 정리. 안 하면 재연결 후에도 영원히 pending 인 Promise 가
        // 남아 Interactive 패널의 "불러오는 중…" 이 풀리지 않는다.
        try { resetEventCorpus('disconnected'); } catch (error) { /* non-fatal */ }
        // 재연결 사이클을 위해 boot finalize 상태 리셋 (다음 init_complete 가 다시 시퀀스 시작)
        resetBootIndicatorState();
        setBootIndicator('Reconnecting…', 20, false);
        setLauncherConn(false);
        modeSwitching = false;
        if (modeSelect) modeSelect.disabled = true;
        // 끊김 중이던 수동 Random 의 pending 상태 정리(FIX-C/RC-2): 안 비우면 재연결 후 좌측 패널
        // 재동기(scheduleInitialStateRefresh)가 awaitingMyRandom/pendingRandomRequestId 가드에 막혀
        // 영원히 deferral 되고, 늦게 도착한 random 브로드캐스트도 stale id 로 거부된다. 버튼도 재활성화.
        awaitingMyRandom = false;
        pendingRandomRequestId = '';
        settleRandomWaiter(false);      // 끊긴 Random 을 기다리던 쪽([랜덤+생성])도 놓아 준다
        try { window.draftMode?.disarmPeek?.(); } catch (_) {}
        if (window._randomTimeout) { clearTimeout(window._randomTimeout); window._randomTimeout = null; }
        if (typeof btnRnd !== 'undefined' && btnRnd) btnRnd.disabled = false;
        if (typeof stopRndTimer === 'function') stopRndTimer();  // Auto Boost 경과시간 라벨 복원(Codex INFO)
        // 결과 보정(Upscale · Outpaint · Enhance) 잠금 - 끊긴 요청의 끝은 이 소켓으로 오지 않는다(겹침은 서버가 합친다).
        resultImageActions?.resetPendingActions?.();
        resultEnhance?.resetPending?.();
        void remoteAccessPanel?.checkSession();
      },
    });
  })
  .catch(error => {
    console.error('Failed to initialize remote WebSocket client', error);
    throw error;
  });

// ---- Meta / Prompt display ----

function updateMetaChips(m) {
  const chips = [];
  if (m.model) chips.push(`<b>model</b> ${m.model}`);
  if (m.width && m.height) chips.push(`<b>res</b> ${m.width}x${m.height}`);
  if (m.seed) chips.push(`<b>seed</b> ${m.seed}`);
  if (m.steps) chips.push(`<b>steps</b> ${m.steps}`);
  if (m.cfg_scale) chips.push(`<b>cfg</b> ${m.cfg_scale}`);
  if (m.sampler) chips.push(`<b>sampler</b> ${m.sampler}`);
  if (m.size_kb) chips.push(`<b>file</b> ${m.size_kb}KB`);
  if (chips.length) metaRow.innerHTML = chips.map(c => `<span class="chip">${c}</span>`).join('');
}

function updateMeta(m) {
  // Don't overwrite prompt/negative — preserves user's comments (#) and line breaks
  latestImageMeta = m && typeof m === 'object' ? m : null;
  updateMetaChips(m);
  // WEBUI 는 Seed Fix OFF 일 때 시드를 WebUI 가 굴려서, 실제 시드를 결과가 나와서야 안다.
  // 서버가 그런 새 결과에만 `executed_seed_sync` 를 실어 준다(headless_result_service).
  if (m?.executed_seed_sync) {
    applyExecutedSeed({params: m.executed_seed_sync}, Number(m.executed_seed_sync.seed));
  }
  if (artistThumbControl && typeof artistThumbControl.handleResultMeta === 'function') {
    artistThumbControl.handleResultMeta(m);
  }
  if (characterViewerControl && typeof characterViewerControl.handleResultMeta === 'function') {
    characterViewerControl.handleResultMeta(m);
  }
  // Find 의 [생성] 이 기다리는 결과 - 썸네일이 저장됐으면 그 줄을 새로 그린다.
  characterQuickPanel?.noteCharacterResult?.(m);
  if (characterAssetControl && typeof characterAssetControl.handleResultMeta === 'function') {
    characterAssetControl.handleResultMeta(m);
  }
  characterBuilderV5Control?.handleResultMeta?.(m);
  presetBenchControl?.handleResultMeta?.(m);
  if (resultEnhance) {
    resultEnhanceAssetRequestId += 1;
    resultEnhance.setCurrentMeta({
      ...m,
      source: 'current',
      path: '',
      can_enhance: !!m.can_enhance,
    });
  }
}

function enhanceMetaFromAsset(asset, fallback = {}) {
  const capabilities = asset?.capabilities || {};
  return {
    source: asset?.source || fallback.source || '',
    path: asset?.path ?? fallback.path ?? '',
    file_path: asset?.file_path ?? asset?.filePath ?? fallback.file_path ?? fallback.filePath ?? '',
    label: asset?.label ?? fallback.label ?? '',
    width: asset?.width ?? fallback.width,
    height: asset?.height ?? fallback.height,
    can_enhance: Boolean(asset?.can_enhance ?? asset?.canEnhance ?? capabilities.enhance ?? fallback.can_enhance ?? fallback.canEnhance),
  };
}

function requestResultEnhanceFromContext(context = {}) {
  if (!resultEnhance) {
    showToast('Enhance is not ready', 'error');
    return;
  }
  const capabilities = context?.capabilities || {};
  resultEnhance.request(enhanceMetaFromAsset(context, {
    can_enhance: Boolean(context?.can_enhance ?? context?.canEnhance ?? capabilities.enhance),
  }));
}

async function updateResultEnhanceForSavedPath(relPath = '') {
  if (!resultEnhance) return;
  const path = String(relPath || '');
  const requestId = ++resultEnhanceAssetRequestId;
  if (!path) {
    resultEnhance.clearCurrentMeta();
    return;
  }

  resultEnhance.setCurrentMeta(enhanceMetaFromAsset(null, {
    source: 'saved',
    path,
    can_enhance: false,
  }));

  try {
    const response = await fetch('/api/result/asset/saved?path=' + encodeURIComponent(path), {cache: 'no-store'});
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const asset = await response.json();
    if (requestId !== resultEnhanceAssetRequestId || !resultEnhance) return;
    resultEnhance.setCurrentMeta(enhanceMetaFromAsset(asset, {
      source: 'saved',
      path,
    }));
  } catch (error) {
    console.warn('Failed to resolve saved result Enhance state', error);
    if (requestId === resultEnhanceAssetRequestId && resultEnhance) {
      resultEnhance.setCurrentMeta(enhanceMetaFromAsset(null, {
        source: 'saved',
        path,
        can_enhance: false,
      }));
    }
  }
}

function onResultHistorySelectionChanged(relPath = '') {
  noteResultDisplayChanged();
  updateResultEnhanceForSavedPath(relPath);
  scheduleResultUnsavedActionRefresh();
  void syncSequenceFromHistory(relPath);
  // [Inpaint] 는 '화면에 그림이 있나' 로 켜진다. 히스토리에서 고르면 이 함수 **다음에** 그림이 보이게 되므로
  // (resultHistory showImage) 그 뒤에 다시 잰다 - 새로고침 뒤 히스토리를 골라도 꺼진 채였다(2026-12-16 검증 중 발견).
  queueMicrotask(updateNaiDirectorButton);
}

// 히스토리에서 고른 그림이 Sequence 로 만든 것이면 그 이야기를 Sequence 아래 칸에 띄우고 고른다(사용자 2026-10-18).
// 히스토리 항목(`__history_item__/<id>`)만 - 그 항목이 생성 요청의 `sequence_preset_group_id` 를 갖고 있다(이번 서버 세션만).
// 번호는 항목마다 한 번만 묻는다. 빨리 넘기면 마지막에 고른 그림만 반영한다.
const sequenceGroupByHistoryId = new Map();
let sequenceHistoryToken = 0;
async function syncSequenceFromHistory(relPath) {
  const match = /^__history_item__\/([^/]+)/.exec(String(relPath || '').replace(/\\/g, '/'));
  const token = ++sequenceHistoryToken;
  // 앞 그림의 칸을 아직 채우는 중이면 무른다 - 일반 · 디스크 그림을 골랐는데 앞 그림의 이야기가 뒤늦게 뜨지 않게(Codex 재리뷰).
  sequencePresetControl?.cancelHistoryFill?.();
  const selectStamp = sequencePresetControl?.selectionStamp?.();
  if (!match) return;
  const historyId = match[1];
  let gid = sequenceGroupByHistoryId.get(historyId);
  if (gid === undefined) {
    try {
      const response = await fetch(`/api/history/meta/${encodeURIComponent(historyId)}`);
      if (!response.ok) return;
      const meta = await response.json();
      gid = Number(meta?.sequence_group_id) || 0;
    } catch (_) {
      return;
    }
    sequenceGroupByHistoryId.set(historyId, gid);
  }
  if (token !== sequenceHistoryToken || !gid) return;
  sequencePresetControl?.showFromHistory?.(gid, selectStamp);
}

function activeResultAssetUrl() {
  if (!preview || !preview.classList.contains('show')) return '';
  const source = String(preview.dataset?.source || '').toLowerCase();
  const path = String(preview.dataset?.path || '');
  if (source === 'saved' && path) {
    const params = new URLSearchParams({path});
    return '/api/result/asset/saved?' + params.toString();
  }
  return '/api/result/asset/current';
}

function isUnsavedHistoryAsset(asset) {
  if (!asset || typeof asset !== 'object') return false;
  const path = String(asset.path || '');
  const filePath = String(asset.file_path || asset.filePath || '');
  return Boolean(asset.has_image ?? asset.hasImage)
    && path.startsWith('__history_item__/')
    && !filePath;
}

function setResultUnsavedActionBusy(busy) {
  resultUnsavedActionBusy = !!busy;
  if (resultUnsavedSaveBtn) resultUnsavedSaveBtn.disabled = resultUnsavedActionBusy;
  if (resultUnsavedDeleteBtn) resultUnsavedDeleteBtn.disabled = resultUnsavedActionBusy;
}

// ── 결과 화면 작가 패널의 '다음' 작가(사용자 지정 2026-11-14) ───────────────────────────────────────
//  사람이 누른 Random 이 붙인 작가를 그림이 나오기 전부터 패널에 보인다 - 보이는 그림이 실제로 바뀌면(새 결과 · 다른 히스토리
//  그림) 끝난다. **Auto Gen 은 예전대로**(보이는 그림의 작가만): 다음 컷을 미리 만들어 글과 그림이 엇갈린다(사용자 지정).
function setPendingLinkArtist(linked) {
  if (!artistLinkPanel) {
    artistLinkPendingEarly = linked || null;
    return;
  }
  artistLinkPanel.setPending(linked || null);
}

function noteResultDisplayChanged() {
  artistLinkPendingEarly = null;
  artistLinkPanel?.noteDisplayChanged?.();
}

/** 프롬프트 칸에 서버 글이 실제로 들어갔다(`updatePromptOnly`) - 출처를 보고 '다음' 작가를 세우거나 내린다. */
function notePromptLinkArtist(source, message) {
  if (source === 'random' || source === 'bootstrap_random') {
    // Auto Gen 이 켜져 있으면 이 Random 뒤로 컷이 이어진다 - 예전 사양(보이는 그림의 작가)대로 둔다.
    setPendingLinkArtist(getOptionChecked('auto_generate') ? null : (message?.linked_artist || null));
    return;
  }
  if (source === 'auto_generate' || source === 'storyteller' || source === 'automation') {
    setPendingLinkArtist(null);
    return;
  }
  checkPendingLinkArtist();
}

/** 글이 바뀌었다(손 편집 · 남이 꽂은 글 · 다른 탭) - 그 작가가 글에서 사라졌으면 '다음' 작가를 내린다. */
function checkPendingLinkArtist() {
  artistLinkPanel?.checkPrompt?.(promptEdit ? promptEdit.value : '');
}

/** 작가 태그 껍질 둘(서버 `reweight_artist` 의 wrap · one) - 모드의 서식 함수에 물어 만든다. */
function artistReweightShells(weight) {
  const slot = '\uE000';
  // Anima 의 `@` 는 몸통의 몫이다(원래 글에 이미 있다) - 껍질에서 뗀다.
  const wrap = artistToolToken(slot, weight, false).replace('@' + slot, slot);
  // 가중치 1 을 드러내 적어야 할 때(바깥 껍질 안 · 이웃과 붙은 자리)의 껍질 - 모드의 문법으로(Codex 리뷰 2차 #1).
  // 껍질 모양은 같은 서식 함수에 물어 고른다(SD 계열은 `(x:w)` 꼴이다).
  const one = artistToolToken(slot, 0.5, false).replace('@' + slot, slot).startsWith('(') ? `(${slot}:1)` : `1::${slot} ::`;
  return {wrap, one};
}

/** '다음' 작가의 [× 가중치] - 지금 프롬프트에서 그 작가의 가중치만 바꾼다(서버가 글과 그 Random 의 기록을 함께 고치고 모든 탭에
 *  알린다 · 생성은 없다). 돌려주는 것 = 안내 글(못 고쳤을 때) · 고쳤거나 할 일이 없으면 ''. */
async function pendingLinkArtistReweight({artist, weight, isCurrent} = {}) {
  const name = String(artist || '').trim();
  if (!name || !promptEdit) return '';
  if (window.draftMode?.isActive?.()) return 'Draft 중에는 프롬프트 칸을 고치지 않습니다 - 랜덤 가중치만 바꿨습니다';
  if (inpaintOwnsPromptBox() || (interactivePanel?.isActive?.() && promptBeforeInteractive !== null)) {
    return '프롬프트 칸을 다른 창이 쓰는 중이라 랜덤 가중치만 바꿨습니다';
  }
  const seen = promptEdit.value;
  let data = null;
  try {
    const response = await fetch('/api/artist-thumb/link-pending-weight', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({artist: name, weight, seen, ...artistReweightShells(weight)}),
    });
    data = await response.json().catch(() => null);
    if (!response.ok || !data?.ok) {
      const code = String(data?.error || `HTTP ${response.status}`);
      if (code === 'gone') return '';                  // 그사이 다른 Random 이 왔다 - 그 글의 일이 아니다
      if (code === 'edited') return '그사이 프롬프트가 바뀌어 칸은 고치지 않았습니다 - 랜덤 가중치만 바꿨습니다';
      if (code === 'draft') return 'Draft 중에는 프롬프트 칸을 고치지 않습니다 - 랜덤 가중치만 바꿨습니다';
      if (code === 'in_group') return '괄호 묶음 (a, b:1.2) 안에 든 작가라 칸의 가중치는 바꾸지 못했습니다';
      if (code === 'unparsed') return '프롬프트에서 이 작가의 자리를 짚지 못했습니다';
      return `프롬프트의 가중치를 바꾸지 못했습니다 - ${code}`;
    }
  } catch (error) {
    return `프롬프트의 가중치를 바꾸지 못했습니다 - ${error?.message || error}`;
  }
  // 이 탭은 바로 보인다(같은 글이 모든 탭에 prompt_sync 로도 온다). 그사이 사람이 쳤으면 그 글을 지킨다.
  if (data.changed && (typeof isCurrent !== 'function' || isCurrent()) && promptEdit.value === seen) {
    _applyPromptSync({prompt: String(data.prompt || '')});
    if (!artistTagRefreshHold) artistTagWindow?.refresh?.();
  }
  return '';
}

function renderResultUnsavedActions(asset = null) {
  resultUnsavedActionAsset = asset;
  // 보이는 그림이 바뀌었다 - 작가 패널은 **이 그림에 붙은** 작가를 다룬다(`linked_artist`).
  artistLinkPanel?.setAsset(asset);
  // current 프리뷰에 안정적 history 식별자(rel_path)를 각인 → 삭제 시 "표시 중 이미지" 여부를
  // source가 아닌 동일성으로 정확히 판정 (오클리어 방지). source는 'current' 그대로 유지하므로
  // activeResultAssetUrl / buildImagePlaneContext 등 기존 흐름은 영향받지 않는다.
  const assetPath = String(asset?.path || '');
  if (preview && preview.dataset.source === 'current' && assetPath.startsWith('__history_item__/')) {
    preview.dataset.path = assetPath;
  }
  // 캐릭터 에셋 '생성 후 저장' - 방금 도착한 **한 장만** 저장 대기로 올린다.
  // ⚠️ 표식을 먼저 내린다. 저장이 실패해도 다음 결과까지 끌려가면 안 된다.
  if (characterAssetAwaitGenerated && assetPath.startsWith('__history_item__/')) {
    characterAssetAwaitGenerated = false;
    if (characterAssetControl) {
      characterAssetControl.stageSource({kind: 'viewer', rel_path: assetPath},
        characterAssetFramePending?.label || assetPath);
      characterAssetFramePending = null;
      switchRightTab('charAssets');
      showToast('생성 결과를 저장 대기로 올렸습니다.', 'success');
    }
  }
  const visible = isUnsavedHistoryAsset(asset);
  if (resultUnsavedActions) resultUnsavedActions.hidden = !visible;
  if (!visible) setResultUnsavedActionBusy(false);
}

async function refreshResultUnsavedActions() {
  if (!resultUnsavedActions) return;
  const url = activeResultAssetUrl();
  const requestId = ++resultUnsavedActionRequestId;
  if (!url) {
    renderResultUnsavedActions(null);
    return;
  }
  try {
    const response = await fetch(url, {cache: 'no-store'});
    if (requestId !== resultUnsavedActionRequestId) return;
    if (!response.ok) {
      renderResultUnsavedActions(null);
      return;
    }
    const asset = await response.json();
    if (requestId !== resultUnsavedActionRequestId) return;
    renderResultUnsavedActions(asset);
  } catch (error) {
    if (requestId === resultUnsavedActionRequestId) renderResultUnsavedActions(null);
  }
}

function scheduleResultUnsavedActionRefresh(delay = 120) {
  // 보이는 그림이 바뀌었다 - 새 그림의 작가가 올 때까지 작가 패널 단추를 막는다(옛 그림의 작가를 숨기지 않게 · Codex 리뷰).
  artistLinkPanel?.markStale?.();
  resultUnsavedActionRequestId += 1;                   // 도는 옛 조회는 버린다 - 옛 그림의 응답이 막을 먼저 풀지 않게
  if (resultUnsavedActionTimer) clearTimeout(resultUnsavedActionTimer);
  resultUnsavedActionTimer = setTimeout(() => {
    resultUnsavedActionTimer = null;
    void refreshResultUnsavedActions();
  }, delay);
}

function resultHistoryActionPayload(asset = resultUnsavedActionAsset) {
  return {
    source: asset?.source || (preview?.dataset?.source || 'current'),
    path: asset?.path || preview?.dataset?.path || '',
    file_path: asset?.file_path || asset?.filePath || '',
    label: asset?.label || 'Result Image',
  };
}

async function saveDisplayedHistoryImage() {
  if (!isUnsavedHistoryAsset(resultUnsavedActionAsset) || resultUnsavedActionBusy) return;
  setResultUnsavedActionBusy(true);
  try {
    const response = await fetch('/api/result/action/save', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify(resultHistoryActionPayload()),
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok || data.ok === false) {
      throw new Error(data.error || `HTTP ${response.status}`);
    }
    renderResultUnsavedActions(data.asset || null);
    if (data.asset?.path) updateResultEnhanceForSavedPath(data.asset.path);
    showToast('Image saved to history folder', 'success');
  } catch (error) {
    console.error('Result history save failed', error);
    showToast(error.message || 'Image save failed', 'error');
  } finally {
    setResultUnsavedActionBusy(false);
    scheduleResultUnsavedActionRefresh(250);
  }
}

async function deleteDisplayedHistoryImage() {
  if (!isUnsavedHistoryAsset(resultUnsavedActionAsset) || resultUnsavedActionBusy) return;
  const deletedPath = String(resultUnsavedActionAsset.path || '');
  setResultUnsavedActionBusy(true);
  try {
    const response = await fetch('/api/result/action/delete', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify(resultHistoryActionPayload()),
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok || data.ok === false) {
      throw new Error(data.error || `HTTP ${response.status}`);
    }
    renderResultUnsavedActions(null);
    if (resultHistory && data.rel_path) resultHistory.onRemoved(data);
    // 응답 후 "지금" 프리뷰 상태로 판정 (await 사이 새 결과 도착 시 최신 프리뷰/버퍼 보존).
    const stillDisplayed = Boolean(deletedPath) && preview?.dataset?.path === deletedPath;
    const stillCurrentResult = stillDisplayed && preview?.dataset?.source === 'current';
    if (stillDisplayed) {
      preview.removeAttribute('src');
      preview.classList.remove('show');
      preview.dataset.path = '';
      emptyMsg.style.display = '';
      if (resultInfoContent) resultInfoContent.innerHTML = '<span class="result-info-empty">No history item selected</span>';
      if (resultEnhance) resultEnhance.clearCurrentMeta();
      if (stillCurrentResult) releaseLatestResultBuffers();
    }
    showToast('History item deleted', 'success');
  } catch (error) {
    console.error('Result history delete failed', error);
    showToast(error.message || 'History delete failed', 'error');
  } finally {
    setResultUnsavedActionBusy(false);
    scheduleResultUnsavedActionRefresh(250);
  }
}

// 표시 중이던 "현재 결과"를 삭제할 때, 풀사이즈 blob·objectURL·메타 참조까지 즉시 해제한다.
// (이 버퍼들은 평소 handleWsBlob에서 다음 생성 때 교체되지만, 삭제 후엔 잔여 데이터가 남지 않아야 한다.)
function releaseLatestResultBuffers() {
  if (blobUrl) {
    try { URL.revokeObjectURL(blobUrl); } catch (error) { /* noop */ }
    blobUrl = null;
  }
  latestResultBlob = null;
  latestImageMeta = null;
  updateNaiDirectorButton();
}

// 결과/히스토리 컨텍스트 메뉴 "이미지 삭제" 핸들러.
// mode: 'history'(기본) = 히스토리에서만 제거 / 'disk' = 디스크 파일까지 삭제.
// 안전장치: 반드시 __history_item__/<id> rel_path로만 삭제 (오삭제·레이스 방지, 확인 다이얼로그 없음).
async function deleteResultFromContext(context, mode) {
  const deletedPath = String(context?.path || '');
  if (!deletedPath.startsWith('__history_item__/')) {
    showToast('삭제할 수 있는 히스토리 항목이 아닙니다', 'error');
    return;
  }
  const keepFile = mode !== 'disk';
  try {
    const response = await fetch('/api/result/action/delete', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({path: deletedPath, keep_file: keepFile}),
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok || data.ok === false) {
      throw new Error(data.error || `HTTP ${response.status}`);
    }
    renderResultUnsavedActions(null);
    if (resultHistory && data.rel_path) resultHistory.onRemoved(data);
    // 표시/버퍼 정리는 응답을 받은 "지금" 시점의 프리뷰 상태로 판정한다.
    // (await 사이 새 결과가 도착해 프리뷰가 교체됐다면 그 최신 프리뷰/버퍼는 건드리지 않는다 —
    //  오직 rel_path 동일성으로만 확인. current 프리뷰엔 renderResultUnsavedActions가 rel_path를 각인한다.)
    const stillDisplayed = Boolean(deletedPath) && preview?.dataset?.path === deletedPath;
    const stillCurrentResult = stillDisplayed && preview?.dataset?.source === 'current';
    if (stillDisplayed) {
      preview.removeAttribute('src');
      preview.classList.remove('show');
      preview.dataset.path = '';
      emptyMsg.style.display = '';
      if (resultInfoContent) resultInfoContent.innerHTML = '<span class="result-info-empty">No history item selected</span>';
      if (resultEnhance) resultEnhance.clearCurrentMeta();
      if (stillCurrentResult) releaseLatestResultBuffers();
    }
    showToast(data.deleted_file ? '이미지 삭제됨 (디스크 파일 → 휴지통)' : '이미지 삭제됨 (히스토리)', 'success');
  } catch (error) {
    console.error('Result context delete failed', error);
    showToast(error.message || '이미지 삭제 실패', 'error');
  } finally {
    scheduleResultUnsavedActionRefresh(250);
  }
}

function cleanPromptForTokenEstimate(text, mode) {
  return tokenDisplayControl ? tokenDisplayControl.cleanPromptForTokenEstimate(text, mode) : '';
}

function estimateTokenCount(text, mode) {
  return tokenDisplayControl ? tokenDisplayControl.estimateTokenCount(text, mode) : 0;
}

function updateNegativeTokenEstimate() {
  if (tokenDisplayControl) tokenDisplayControl.updateNegativeTokenEstimate();
}

function updatePromptTokenEstimate() {
  if (tokenDisplayControl) tokenDisplayControl.updatePromptTokenEstimate();
}

function applyNegativeTokenPayload(m) {
  if (tokenDisplayControl) tokenDisplayControl.applyNegativeTokenPayload(m);
}

function applyPromptTokenPayload(m) {
  if (tokenDisplayControl) tokenDisplayControl.applyPromptTokenPayload(m);
}

function createRandomRequestId() {
  if (window.crypto && typeof window.crypto.randomUUID === 'function') {
    return window.crypto.randomUUID();
  }
  randomRequestSerial += 1;
  return `random-${Date.now().toString(36)}-${randomRequestSerial.toString(36)}`;
}

function randomRequestIdFromMessage(message = {}) {
  return String(
    message.random_request_id
    || message.remote_random_request_id
    || message.requestId
    || ''
  ).trim();
}

function isExpectedRandomPrompt(message = {}) {
  const requestId = randomRequestIdFromMessage(message);
  if (requestId) return !!pendingRandomRequestId && requestId === pendingRandomRequestId;
  return awaitingMyRandom;
}

function unlockRandomButton({clearRequest = true} = {}) {
  awaitingMyRandom = false;
  if (clearRequest) pendingRandomRequestId = '';
  if (window._randomTimeout) {
    clearTimeout(window._randomTimeout);
    window._randomTimeout = null;
  }
  stopRndTimer();  // boost 경과 타이머 정지 + 'Random' 라벨 복원
  // Interactive 는 블록이 프롬프트를 조립한다 — Random 이 넣을 자리가 없다.
  // Prompt Fixed 와 같은 취급으로 잠근다(사용자 지시).
  const locked = promptFixedHoldsRandom() || !!interactivePanel?.isActive?.();
  btnRnd.disabled = locked;
  btnRnd.style.opacity = locked ? '0.4' : '';
}

function onRandomFailed(m) {
  try { window.draftMode?.disarmPeek?.(); } catch (_) {}
  settleRandomWaiter(false);
  unlockRandomButton();
  if (m && m.message) showToast(m.message, m.level || 'error', true);
}

function resolutionLabelFromMessage(message = {}) {
  if (message.resolution) return String(message.resolution);
  const detected = message.detected_resolution;
  if (detected && typeof detected === 'object') {
    const width = Number(detected.width ?? detected[0]);
    const height = Number(detected.height ?? detected[1]);
    if (Number.isFinite(width) && Number.isFinite(height) && width > 0 && height > 0) {
      return `${Math.trunc(width)} x ${Math.trunc(height)}`;
    }
  }
  return '';
}

function applyGeneratedResolutionUpdate(message = {}) {
  const label = resolutionLabelFromMessage(message);
  if (!label) {
    // Auto Res 가 이번 행에서는 못 뽑았다(치수 없는 행) 또는 Auto Res 가 꺼져 있다.
    // 표식을 **놓아 준다** - 안 그러면 앞 행의 값이 영원히 남아 기준값으로 못 돌아간다.
    // (백엔드의 `reset_resolution_detected` 와 같은 뜻이지만 그것은 프론트까지 안 온다.)
    autoResDetectedLabel = null;
    dispatchedResolutionLabel = null;
    return;
  }
  // ⚠️ **여기를 막으면 Auto Res 가 통째로 죽는다.** 2026-08-28 에 "Rnd Res 가 켜졌을
  //    때만 갈아 끼운다" 는 게이트를 넣었다가 되돌렸다(2026-08-29). 그때 주석에
  //    "Auto Res 가 실제 생성에 쓰는 값은 그대로다 - 여기서 바꾸는 것은 표시뿐" 이라고
  //    적었는데 **틀렸다.** 재보고 알았다:
  //
  //      · 파이프라인(`_step_2_fit_resolution`)은 소스 행에서 해상도를 제대로 뽑는다
  //        (실측: 648x932 행 -> detected_resolution=(832,1216)).
  //      · 그 값이 화면에 닿는 길은 **이 함수 하나뿐**이고, 생성 요청은 화면의
  //        해상도 컨트롤을 읽는다. 여기서 막으면 낡은 값(1024x1024)으로 나간다.
  //      · 백엔드는 `detected_resolution` 과 `resolution` 에 **같은 Auto Res 값**을
  //        싣는다(`headless_random_prompt_service` 페이로드) - 이 메시지에
  //        "Rnd Res 가 뽑은 값" 같은 것은 애초에 없다. 그래서 Rnd Res 로 가를 수 없다.
  //
  //    실측 재현(2026-08-29): Auto Res 만 켠 세션의 산출물 5장이 전부 1024x1024 였다.
  ensureSelectValue(paramEls.resolution, label);
  ensureSelectValue(qResolution, label);
  paramEls.resolution.value = label;
  qResolution.value = label;
  baseResolutionValue = label;
  autoResDetectedLabel = label;
  // 새 프롬프트가 나왔으니 직전 생성의 값은 낡았다 - 감지값에 자리를 내준다.
  dispatchedResolutionLabel = null;
  refreshResolutionPresetDisplay(currentMode || modeSelect?.value || 'NAI', label);
  updateWebUiHrScaleHint();
}

function hasPromptEngineeringDebugSnapshot(snapshot) {
  if (!snapshot || typeof snapshot !== 'object') return false;
  const sourceInfo = snapshot.source_info || {};
  const filterLog = Array.isArray(snapshot.filter_log) ? snapshot.filter_log : [];
  const implicationInfo = Array.isArray(snapshot.implication_info) ? snapshot.implication_info : [];
  const e621Results = Array.isArray(snapshot.e621_info?.results) ? snapshot.e621_info.results : [];
  return Boolean(
    filterLog.length
    || implicationInfo.length
    || e621Results.length
    || Object.values(sourceInfo).some(value => value != null && String(value).trim() !== '')
  );
}

function applyPromptEngineeringDebugSnapshot(snapshot) {
  if (!hasPromptEngineeringDebugSnapshot(snapshot)) return;
  const currentState = cloneModuleState(moduleStateCache.get('prompt_engineering') || lastPromptEngineeringState) || {
    type: 'module_state',
    module_id: 'prompt_engineering',
    available: true,
    runtime: 'web',
  };
  currentState.debug_snapshot = snapshot;
  moduleStateCache.set('prompt_engineering', currentState);
  lastPromptEngineeringState = currentState;
  syncPromptEngineeringPopups();
}

function updatePromptOnly(messageOrPrompt, sourceArg) {
  const message = (typeof messageOrPrompt === 'object' && messageOrPrompt !== null)
    ? messageOrPrompt
    : {prompt: messageOrPrompt, source: sourceArg};
  const prompt = message.prompt == null ? '' : String(message.prompt);
  const source = message.source;
  const isPresetSource = source === 'event_preset' || source === 'preset';
  const acceptsBootstrapPrompt = source === 'bootstrap_random';
  // 패널 갱신은 'random' 프롬프트를 무조건 수용한다(single-user). 예전엔 request-id 일치
  // (isExpectedRandomPrompt)가 게이트라, 브로드캐스트/재연결로 도착한 '적용된' random 프롬프트가
  // 좌측 패널에 안 떴다(RC-1). 버튼 unlock 만 아래에서 request-id 로 게이트한다(isMyRandom).
  const isMyRandom = source === 'random' && isExpectedRandomPrompt(message);
  // Draft 가 확정한 글의 WS 메아리(prompt_generated · source event_map_draft)는 칸에 글을 쓰지 않는다. 글은 draftMode 가
  // fresh()(gen · rev)로 거른 스냅숏(applyServerPrompt -> draftSnapshot)으로만 쓴다 - 늦게 도착한 칩 편집 메아리가
  // Draft 를 끈 뒤의 원문을 조립 글로 덮었다(Codex 리뷰 11-07 HIGH). 해상도 · 토큰 · PE 디버그는 그대로 받는다.
  const draftEcho = source === 'event_map_draft' && !message.draftSnapshot;
  // 빈 프롬프트로는 패널을 비우지 않는다(Codex LOW): 내 random 응답(isMyRandom)이 아닌 한 prompt 가
  // 있을 때만 수용 — 남/stale random 의 빈 prompt 가 좌측 패널을 지우는 일 방지. (성공 random 은 항상
  // prompt 보유, 실패는 random_failed 로 분기되므로 실질 빈-수용은 발생하지 않음.)
  const acceptsRandomPrompt = source === 'random' && (!!prompt || isMyRandom);
  const acceptsGeneratedPrompt = (
    acceptsBootstrapPrompt ||
    acceptsRandomPrompt
    || isPresetSource
    || source === 'auto_generate'
    || source === 'result_reroll'
    || source === 'event_map'     // Ctrl+E 실제 조합 [적용] - Random 과 같은 파이프라인 산출물
    || source === 'event_map_draft' // Draft Mode 가 확정한 메인 글(칩 · Extra 재조립 · 끌 때 복원) - 재검수 C3
    || source === 'event_compress' // 이벤트 압축 창 [랜덤](/api/event-compress/random) - 같은 파이프라인 산출물
    || source === 'assist'        // Assist [프롬프트에 넣기] · [부스트 넣기](/api/assist/apply) - 같은 파이프라인 산출물
    || source === 'storyteller'   // RC-3: 스토리텔러 자동생성 프롬프트도 좌측 패널에 반영
    || source === 'automation'    // RC-3: 자동화 프롬프트도 좌측 패널에 반영
  );
  if (!prompt && !acceptsGeneratedPrompt) return;
  const messagePresetRequestId = String(
    source === 'preset'
      ? (message.remote_preset_request_id || message.requestId || '')
      : (message.event_preset_request_id || message.requestId || '')
  );
  if (
    isPresetSource
    && presetGenerationPending
    && (
      !String(presetGenerationPending.requestId || '')
      || messagePresetRequestId === String(presetGenerationPending.requestId || '')
    )
  ) {
    clearPresetGenerationOptions({autoGenerate: false});
  }
  // 명시적인 prompt 생성 이벤트는 서버의 generation state가 authoritative하다.
  if (acceptsGeneratedPrompt) {
    if (isMyRandom) unlockRandomButton();   // 내가 요청한 random 응답일 때만 버튼 unlock(브로드캐스트로 온 남/재연결분은 패널만 갱신)
    // 내 Random 을 기다리는 쪽(아티스트 태그 관리의 [랜덤+생성])에게 알린다. 약속의 뒷일은 이 핸들러가 끝난 뒤에 돈다 -
    // 그때는 프롬프트 칸에 새 글이 들어가 있다.
    // ⚠️ **그 요청의** 응답일 때만 성공이다. 기다리던 Random 이 실패한 뒤 사람이 누른 다른 Random 의 응답이 오면 실패로 닫는다 -
    //    안 그러면 남의 프롬프트로 앞의 단독 생성이 나간다(Codex 리뷰 2026-11-12 #2).
    if (isMyRandom && randomArrivalWaiter) {
      const arrivedId = randomRequestIdFromMessage(message);
      settleRandomWaiter(!arrivedId || arrivedId === randomArrivalWaiter.id);
    }
    if (promptSendTimer) {
      clearTimeout(promptSendTimer);
      promptSendTimer = null;
    }
    _localPromptDirty = false;
    // ⚠️ **여기서 표식을 안 내리면 랜덤 결과가 프리셋에 굳는다.** 사용자가 뭔가 치던
    //    중에 Random/Storyteller/Automation 이 칸을 덮으면, 위에서 타이머를 껐으니
    //    당장은 안 나가지만 표식은 남는다 - 다음 프리셋 전환의 flush 가 그 표식을 달고
    //    **기계가 만든 글**을 프리셋에 써 버린다. 메인 프롬프트를 원래 저장하지
    //    않았던 이유가 정확히 이 사고다.
    _promptUserDirty = false;
    deferredPromptSync = null;
    syncingPrompt = true;
    // Interactive 가 켜져 있으면 입력창의 주인은 블록이다. 서버 에코를 그대로 쓰면
    // 우리가 저장용으로 보낸 **원본**이 표시값을 덮어써 조립 결과가 사라진다.
    // 저장은 원본으로, 표시는 블록 조립값으로 — 둘을 갈라 둔다.
    if (!draftEcho && !(interactivePanel?.isActive?.() && promptBeforeInteractive !== null)) {
      promptEdit.value = prompt;
      // 아티스트 태그 관리 창이 열려 있으면 새 글로 한 번 다시 읽는다(사용자 지시 2026-11-13). 창이 제 [랜덤+생성] 을 돌리는
      // 중이면 미룬다 - 그 길이 칸을 다시 바꾼 뒤에 읽는다(안 그러면 곧 사라질 글의 작가가 잠깐 뜬다).
      if (!artistTagRefreshHold) artistTagWindow?.refresh?.();
      // 결과 화면 작가 패널의 '다음' 작가 - 칸에 실제로 들어간 글로만 세운다(Draft 메아리 · Interactive 소유 칸은 아니다).
      notePromptLinkArtist(source, message);
    }
    syncingPrompt = false;
    applyGeneratedResolutionUpdate(message);
    updatePromptHighlight();
    applyPromptHighlightState();
    applyPromptTokenPayload(message);
    applyPromptEngineeringDebugSnapshot(message.debug_snapshot);
    // PE 디버그 오버레이 1차 - 그림이 없어도 이 Random 의 기록을 보인다. 그 프롬프트로 생성한 그림이 오면 prompt_run_id 로
    // 다시 붙는다(2차 - 와일드카드 · 단계가 더해진다).
    if (message.debug_snapshot) {
      forwardPeDebugSnapshot(message.debug_snapshot, message.prompt_run_id || message.promptRunId || '');
      // 가변 프롬프트가 뺀 · 넣은 태그(12-07) - 아무것도 안 바꿨으면 앞 판을 닫는다(지금 글의 것이 아니다).
      // 칸이 그 글을 받았을 때만(Interactive · Draft 가 칸을 쥐고 있으면 판은 남의 글을 설명하게 된다 - Codex 3차 리뷰)
      if (promptEdit.value === prompt) showVariablePromptStrip('Random', message.debug_snapshot.variable_info);
      else variablePromptStrip?.check(promptEdit.value);
    } else {
      variablePromptStrip?.check(promptEdit.value);   // 프리셋 등 다른 글 - 판은 그 글의 것이 아니다
    }
    // 랜덤 캐릭터 디버그 줄 - Random 이 굴린 캐릭터(마지막으로 뽑힌 것)를 보인다(세션 와일드카드 슬롯이 있을 때만 묻는다).
    characterQuickPanel?.noteRandom?.();
    // Show new-content dot if drawer is closed
    if (promptDrawerControl) promptDrawerControl.showNewContentDot();
  }
}

// ---- Params ----

function populateSelect(el, options, current, labels = null) {
  if (!el) return;
  const previous = el.value;
  if (options && options.length) {
    const normalized = options.map(value => String(value));
    const labelFor = value => {
      if (labels instanceof Map && labels.has(value)) return String(labels.get(value));
      if (labels && typeof labels === 'object' && value in labels) return String(labels[value]);
      return value;
    };
    const existing = Array.from(el.options);
    const changed = (
      existing.length !== normalized.length
      || existing.some((option, index) => (
        option.value !== normalized[index]
        || option.textContent !== labelFor(normalized[index])
      ))
    );
    if (changed) {
      el.textContent = '';
      normalized.forEach(value => {
        const option = document.createElement('option');
        option.value = value;
        option.textContent = labelFor(value);
        el.append(option);
      });
    }
  }
  if (current !== undefined) el.value = current;
  else if (previous && Array.from(el.options).some(option => option.value === previous)) el.value = previous;
}

function refreshResolutionPresetDisplay(mode = currentMode || modeSelect?.value || 'NAI', preferred = undefined) {
  const presetOptions = resolutionPresetResolutionOptions(mode);
  const active = Array.isArray(presetOptions) && presetOptions.length > 0;
  let options = active ? presetOptions : baseResolutionOptions;
  let current = preferred !== undefined ? preferred : (active ? paramEls.resolution?.value : baseResolutionValue);
  // ⚠️ 호출자가 **명시적으로 요구한 값**(preferred)이 목록에 없으면 버리지 말고 끼워 넣는다.
  //    `populateSelect` 는 목록으로 다시 그리므로, 없는 값은 조용히 사라지고 첫 항목으로
  //    튄다. 사용자가 해상도 매니저에서 목록을 줄여 뒀으면 Auto Res 감지값(표준 1MP 7종
  //    중 하나)이 목록 밖이라 **매번 버려진다** - Auto Res 가 통째로 안 먹는다.
  //    (Codex 리뷰 2026-08-29 HIGH. `ensureSelectValue` 가 DOM 에 해 주던 일과 같은 것을
  //     여기서도 해야 한다 - 그쪽은 이 함수가 다시 그리면서 되돌려 놓았다.)
  //    ⚠️ 프리셋 밴드가 켜져 있을 때는 **예외**다. 밴드는 Anlas 유료 경고의 기준이라
  //       밴드 밖 값을 끼워 넣으면 화면과 요금 판정이 어긋난다.
  //    ⚠️ `baseResolutionOptions` 자체는 안 건드린다(지역 사본) - Rnd Res 추첨 모집단이
  //       세션 내내 소리 없이 커지면 안 된다.
  if (!active && preferred !== undefined && current && !options.includes(String(current))) {
    options = options.concat([String(current)]);
  }
  if (current && options.length && !options.includes(String(current))) current = undefined;
  if (current === undefined && active) current = options[0];
  if (current === undefined && !active) current = baseResolutionValue || options[0];

  populateSelect(paramEls.resolution, options, current);
  populateSelect(qResolution, options, current);
  [paramEls.resolution, qResolution].forEach(select => {
    select?.classList.toggle('resolution-preset-active', active);
    if (select) {
      select.dataset.resolutionPresetActive = active ? 'true' : 'false';
    }
  });
  refreshHiresfixResolutionDisplay();
  if (typeof customSelectsControl?.scan === 'function') customSelectsControl.scan();
  // POS 무대는 **지금 해상도의 비율**로 선다. 해상도가 바뀌었는데 다시 안 그리면
  // 그리드가 옛 비율에 굳어 그림과 어긋난 자리에 원이 놓인다(사용자 지적 2026-08-29).
  // 서명에 해상도를 넣어 뒀으니 실제로 바뀐 경우에만 다시 그린다.
  try { renderCharacterQuickPanel(); } catch (_) {}
}

function resetResolutionOptionLabels(select) {
  Array.from(select?.options || []).forEach(option => {
    option.textContent = option.value;
  });
}

function plannedWebUiHiresfixFinalResolution() {
  if (String(currentMode || modeSelect?.value || '').toUpperCase() !== 'WEBUI') return null;
  if (isResolutionPresetEnabled('WEBUI')) return null;
  const state = getWebUiHiresfixAssistState();
  if (!state.enabled) return null;
  const base = getWebUiHiresfixAssistBaseResolution();
  const scale = Number($('pHrScale')?.value || 2);
  if (!base || !Number.isFinite(scale) || scale <= 0) return null;
  const effectiveScale = fitWebUiHiresfixAssistScale(base, scale);
  const finalSize = webUiHiresFinalSize(base, effectiveScale);
  return {
    base,
    finalSize,
    label: `${finalSize.width} x ${finalSize.height}`,
  };
}

function refreshHiresfixResolutionDisplay() {
  const planned = plannedWebUiHiresfixFinalResolution();
  [paramEls.resolution, qResolution].forEach(select => {
    if (!select) return;
    resetResolutionOptionLabels(select);
    select.classList.toggle('resolution-hiresfix-active', Boolean(planned));
    select.dataset.resolutionHiresfixActive = planned ? 'true' : 'false';
    if (planned) {
      const baseLabel = `${planned.base.width}x${planned.base.height}`;
      const finalLabel = `${planned.finalSize.width}x${planned.finalSize.height}`;
      select.dataset.customSelectLabel = `HR ${finalLabel}`;
      select.dataset.customSelectTitle = `${planned.base.width} x ${planned.base.height} -> ${planned.label}`;
      select.dataset.resolutionHiresfixFinal = planned.label;
      select.dataset.resolutionHiresfixBase = `${planned.base.width} x ${planned.base.height}`;
    } else {
      delete select.dataset.customSelectLabel;
      delete select.dataset.customSelectTitle;
      delete select.dataset.resolutionHiresfixFinal;
      delete select.dataset.resolutionHiresfixBase;
    }
  });
  if (typeof customSelectsControl?.scan === 'function') customSelectsControl.scan();
}

function setSelectWithFallback(el, preferred, fallbacks = []) {
  if (!el) return '';
  const values = Array.from(el.options).map(option => option.value);
  const candidates = [preferred, ...fallbacks].filter(value => value !== undefined && value !== null && String(value).trim() !== '');
  const match = candidates.find(value => values.includes(String(value)));
  if (match !== undefined) {
    el.value = String(match);
    return el.value;
  }
  if (values.length) el.value = values[0];
  return el.value;
}

function normalizeComfyUiWorkflowState(m = {}) {
  const state = m.comfyui_workflow && typeof m.comfyui_workflow === 'object'
    ? m.comfyui_workflow
    : m;
  const hasCustom = 'has_custom' in state
    ? Boolean(state.has_custom)
    : Boolean(m.comfyui_workflow_has_custom);
  const workflowType = state.workflow_type || m.comfyui_workflow_type || '';
  const isBypass = isComfyUiBypassWorkflowType(workflowType);
  // 모드(Custom · Bypass)마다 마지막으로 쓴 워크플로 요약. params 방송에는 없다 - 마지막에 안 것을 이어 간다.
  const slots = state.slots && typeof state.slots === 'object'
    ? state.slots
    : (comfyuiWorkflowState?.slots || null);
  return {
    has_custom: hasCustom,
    workflow_mode: hasCustom ? (isBypass ? 'bypass' : 'custom') : 'basic',
    slots,
    workflow_label: isBypass
      ? 'Bypass Workflow'
      : (state.workflow_label || m.comfyui_workflow_label || (hasCustom ? 'Custom Workflow' : 'Basic Workflow')),
    workflow_type: isBypass ? 'bypass' : workflowType,
    model_compat: state.model_compat || null,
    locked_loader_class: state.locked_loader_class || null,
    locked_model_display: state.locked_model_display || null,
    // LoRA 창의 목록이 이 커스텀 워크플로에 걸리는가 - 서버가 그래프를 보고 정한다(core/comfyui_loras.custom_target)
    lora_target: 'comfyui_lora_target' in m ? m.comfyui_lora_target : (comfyuiWorkflowState?.lora_target || null),
  };
}

function isComfyUiBypassWorkflowType(value) {
  return ['bypass', 'free'].includes(String(value || '').trim().toLowerCase());
}

function isComfyUiFreeWorkflowActive(mode = currentMode || modeSelect?.value || '') {
  return String(mode || '').toUpperCase() === 'COMFYUI'
    && !isAnimaManagedMode()
    && isComfyUiBypassWorkflowType(comfyuiWorkflowState?.workflow_type);
}

function setSelectToBypass(el) {
  if (!el) return;
  if (el.options.length !== 1 || el.options[0]?.value !== COMFYUI_FREE_BYPASS_TEXT) {
    el.textContent = '';
    const option = document.createElement('option');
    option.value = COMFYUI_FREE_BYPASS_TEXT;
    option.textContent = COMFYUI_FREE_BYPASS_TEXT;
    el.append(option);
  }
  el.value = COMFYUI_FREE_BYPASS_TEXT;
}

function applyComfyUiFreeParamLock(mode = currentMode || modeSelect?.value || '') {
  const locked = isComfyUiFreeWorkflowActive(mode);
  // 관리형 ANIMA 엔진도 모델 · 샘플러 · 스케줄러를 고른다(모델 09-28 · 샘플러 · 스케줄러 10-01 핫픽스 "사용자가 자유롭게
  // 선택"). SPD 는 늘 꺼져 있어(11-05, Spectrum 만) 샘플러에 조건이 없다.
  [paramEls.model, paramEls.sampler, paramEls.scheduler].forEach(el => {
    if (!el) return;
    if (locked) setSelectToBypass(el);
    // 풀렸는데 표시 문구가 남아 있으면 비운다 - 곧 오는 params 가 선택지를 채운다. 그 전에 생성해도 서버의 저장값으로 나간다.
    else if (el.value === COMFYUI_FREE_BYPASS_TEXT) el.textContent = '';
    el.disabled = locked;
    el.classList.toggle('param-bypass-lock', locked);
    el.dataset.customSelectLabel = locked ? COMFYUI_FREE_BYPASS_TEXT : '';
    el.dataset.customSelectTitle = locked ? 'Controlled by the Bypass custom workflow' : '';
  });

  [paramEls.steps, paramEls.cfg_scale, paramEls.seed].forEach(el => {
    if (!el) return;
    const displayText = el === paramEls.seed ? COMFYUI_FREE_SEED_TEXT : COMFYUI_FREE_BYPASS_TEXT;
    if (locked) {
      if (!el.dataset.originalType) el.dataset.originalType = el.type || 'text';
      el.type = 'text';
      el.value = displayText;
    } else if (el.dataset.originalType) {
      el.type = el.dataset.originalType;
      delete el.dataset.originalType;
    }
    el.readOnly = locked;
    el.disabled = locked;
    el.classList.toggle('param-bypass-lock', locked);
    el.title = locked ? (el === paramEls.seed ? 'Forced random by the Bypass custom workflow' : 'Controlled by the Bypass custom workflow') : '';
  });

  const samplingBypass = $('comfyuiSamplingBypass');
  const samplingFlags = [$('flagEps'), $('flagVpred'), $('flagAnima')].filter(Boolean);
  samplingFlags.forEach(el => {
    el.classList.toggle('disabled', locked);
    el.classList.toggle('param-bypass-lock', locked);
    el.style.display = locked ? 'none' : '';
    el.title = locked ? 'Controlled by the Bypass custom workflow' : '';
  });
  if (samplingBypass) {
    samplingBypass.style.display = locked ? '' : 'none';
  }
  syncAnimaEngineFlags();   // 관리형이면 ANIMA 하나로 · 막 외부로 돌아왔으면 서버 값으로(아래 Rescale 줄이 그 결과를 읽는다)

  const rescaleRow = $('comfyuiRescaleRow');
  const rescaleInput = $('pRescaleCfg');
  if (rescaleRow) {
    rescaleRow.style.display = locked
      ? ''
      : (currentComfyUiSamplingMode() === 'anima' ? '' : 'none');
  }
  if (rescaleInput) {
    if (locked) {
      if (!rescaleInput.dataset.originalType) rescaleInput.dataset.originalType = rescaleInput.type || 'number';
      rescaleInput.type = 'text';
      rescaleInput.value = COMFYUI_FREE_BYPASS_TEXT;
    } else if (rescaleInput.dataset.originalType) {
      rescaleInput.type = rescaleInput.dataset.originalType;
      delete rescaleInput.dataset.originalType;
    }
    rescaleInput.readOnly = locked;
    rescaleInput.disabled = locked;
    rescaleInput.classList.toggle('param-bypass-lock', locked);
    rescaleInput.title = locked ? 'Controlled by the Bypass custom workflow' : '';
  }

  // 위에서 Sampler · Scheduler · Steps 의 `disabled` 를 통째로 다시 썼다 - NAI Medium 의 잠금이
  // 걸려 있었다면 여기서 풀렸으므로 다시 건다(이 함수는 NAI 모드에서도 불린다: syncMode).
  applyNaiFixedParamLock();
  if (typeof customSelectsControl?.scan === 'function') customSelectsControl.scan();
}

function updateRandomPromptWeightRow(mode, samplingMode = null) {
  const row = $('randomPromptWeightRow');
  if (!row) return;
  const normalizedMode = String(mode || currentMode || modeSelect?.value || '').toUpperCase();
  const visible = normalizedMode === 'WEBUI' || normalizedMode === 'COMFYUI';
  row.style.display = visible ? '' : 'none';
  const label = $('randomPromptWeightLabel');
  if (label) label.textContent = 'Prompt Weight';
}

function onComfyUiWorkflowState(m) {
  const previousMode = comfyuiWorkflowState?.workflow_mode;
  comfyuiWorkflowState = normalizeComfyUiWorkflowState(m);
  applyComfyUiFreeParamLock();
  if (moduleBadges) moduleBadges.updateComfyUiWorkflowState(comfyuiWorkflowState);
  if (moduleLauncherControl) moduleLauncherControl.updateState();
  comfyuiLoraPanel?.sync();
  const carriesSlots = Boolean((m?.comfyui_workflow && typeof m.comfyui_workflow === 'object' ? m.comfyui_workflow : m)?.slots);
  if (carriesSlots) comfyUiWorkflowSlotsSeq += 1;   // 이보다 먼저 떠난 조회 응답은 낡았다(리뷰 #6)
  if (!carriesSlots && (!comfyuiWorkflowState.slots || previousMode !== comfyuiWorkflowState.workflow_mode)) {
    refreshComfyUiWorkflowSlots();
  }
}

let comfyUiWorkflowSlotsFetch = null;
let comfyUiWorkflowSlotsSeq = 0;
// 기억 칸 요약을 서버에 묻는다(워크플로 본문은 안 온다). 겹친 호출은 하나로 묶는다.
function refreshComfyUiWorkflowSlots() {
  if (comfyUiWorkflowSlotsFetch) return comfyUiWorkflowSlotsFetch;
  const startedSeq = comfyUiWorkflowSlotsSeq;
  comfyUiWorkflowSlotsFetch = fetch('/api/comfyui/workflow/state')
    .then(response => (response.ok ? response.json() : null))
    .then(data => {
      if (!data || !data.slots || typeof data.slots !== 'object') return;
      // 조회 중에 칸이 실린 상태(전환 응답 · 방송)를 받았으면 그것이 더 새것이다 - 이 응답은 버린다.
      if (startedSeq !== comfyUiWorkflowSlotsSeq) return;
      comfyuiWorkflowState = {...comfyuiWorkflowState, slots: data.slots};
      if (moduleLauncherControl) moduleLauncherControl.updateState();
    })
    .catch(() => {})
    .finally(() => { comfyUiWorkflowSlotsFetch = null; });
  return comfyUiWorkflowSlotsFetch;
}

function updateParams(m) {
  const schemaOnly = !!m.schema_only;
  if (Array.isArray(m.options_nai_resolution_preset) && m.options_nai_resolution_preset.length) {
    naiResolutionBands = m.options_nai_resolution_preset;
  }
  if ('nai_resolution_preset_enabled' in m || 'nai_resolution_preset' in m) {
    syncNaiResolutionBandControls(
      !!m.nai_resolution_preset_enabled,
      String(m.nai_resolution_preset || 'normal'));
  }
  // 금액은 레퍼런스 인셋의 상태(HTTP)로도 온다 - 서버의 차례 번호로 옛 금액을 버린다(`applyNaiCost`).
  applyNaiCost(m);
  // 모델 · 스텝이 바뀌면 인셋 창과 띠 메뉴의 **크기별 금액**(`canvas_costs`)도 옛것이 된다 - 인셋이 꽂혀 있고 그 상태가
  // 이 메시지보다 앞선 차례의 것이면 다시 받는다(받은 상태는 같은 차례라 한 번으로 끝난다).
  const costRev = m.nai_cost_rev;
  const insetRev = referenceInsetFull?.nai_cost_rev;
  if (referenceInsetFull?.configured && costRev && insetRev
      && String(costRev.session || '') === String(insetRev.session || '') && costRev.rev > insetRev.rev) {
    refreshReferenceInsetState();
  }
  if (m.nai_free_limits) {
    const steps = Number(m.nai_free_limits.steps);
    const pixels = Number(m.nai_free_limits.pixels);
    if (Number.isFinite(steps) && steps > 0) naiFreeLimits.steps = steps;
    if (Number.isFinite(pixels) && pixels > 0) naiFreeLimits.pixels = pixels;
  }
  const mode = m.api_mode || currentMode || modeSelect?.value || '';
  syncingParams = true;
  ensureResolutionPresetOptions();
  if (Array.isArray(m.options_model_meta)) {
    naiModelMetaByKey.clear();
    m.options_model_meta.forEach(item => {
      const key = String(item?.key || '').trim().toUpperCase();
      if (key) naiModelMetaByKey.set(key, item);
    });
  }
  // 콤보 라벨은 기본적으로 키 그대로(NAID4.5F …)를 쓴다. 두 경우만 갈아 끼운다:
  //   - 사용자 등록 모델: 등록할 때 준 이름
  //   - V5: `NAID5F (Opus Limit)` — Anlas 가 아니라 **별도 사용량 풀**을 쓴다는
  //     것을 고르는 자리에서 바로 알려 준다(사용자 지정 2026-08-19).
  //     계약이 표시 이름을 주면 키 대신 그것을 쓴다(`NAID5FM` -> `NAID5F-medium`).
  const modelLabels = mode === 'NAI'
    ? new Map(
      Array.from(naiModelMetaByKey.entries())
        .filter(([, item]) => item?.source === 'user' || item?.family === 'v5')
        .map(([key, item]) => [
          key,
          item?.source === 'user'
            ? String(item?.label || key)
            : `${String(item?.option_label || key)} (Opus Limit)`,
        ])
    )
    : null;
  populateSelect(paramEls.model, m.options_model, m.model, modelLabels);
  // 백엔드가 들고 있는 모델. 모델 변경을 취소했을 때 콤보를 여기로 되돌린다.
  if (m.model !== undefined) lastBackendModel = String(m.model || '');
  // 관리형 ANIMA 의 euler_spd = Euler + SPD(참조를 켜면 그 생성만 SPD 를 끈다 · 2026-11-06)
  populateSelect(paramEls.sampler, m.options_sampler, m.sampler, {euler_spd: 'euler + SPD'});
  populateSelect(paramEls.scheduler, m.options_scheduler, m.scheduler);
  if (Array.isArray(m.options_resolution) && m.options_resolution.length) {
    baseResolutionOptions = m.options_resolution.slice();
  }
  if (m.resolution !== undefined) {
    baseResolutionValue = m.resolution;
    storedResolutionValue = String(m.resolution || '');
  }
  if (m.steps !== undefined) paramEls.steps.value = m.steps;
  if (m.cfg_scale !== undefined) paramEls.cfg_scale.value = m.cfg_scale;
  if (m.cfg_rescale !== undefined) paramEls.cfg_rescale.value = m.cfg_rescale;
  if (m.seed !== undefined) paramEls.seed.value = m.seed;
  if (m.steps_range) {
    paramEls.steps.min = m.steps_range[0];
    paramEls.steps.max = m.steps_range[1];
  }
  // 모드별 표시/숨김
  document.querySelectorAll('.mode-nai').forEach(el => el.style.display = mode === 'NAI' ? '' : 'none');
  if (mode && mode !== 'NAI' && naiModelManagerPanel?.isOpen()) {
    naiModelManagerPanel.close();
  }
  // Assets 탭은 NAI 전용(사용자 지시 2026-07-18): 다른 모드로 바뀌면 숨기고,
  // 사용자가 그 탭을 펼치고 있었다면 setAvailability가 Result로 복귀시킨다.
  if (mode) applyRightTabAvailability({charAssets: mode === 'NAI'});
  $('webuiParams').style.display = mode === 'WEBUI' ? '' : 'none';
  $('comfyuiParams').style.display = mode === 'COMFYUI' ? '' : 'none';
  if (animaLoraPanel) animaLoraPanel.setMode(mode);   // 관리형 ANIMA 인지 확인 — 런처가 ANIMA 전용 도구를 보일지 정한다
  syncAnimaModelManageButton();                        // Model 줄 [Manage] — 관리형 ANIMA 일 때만
  webuiLoraPanel?.setMode(mode);
  comfyuiLoraPanel?.setMode(mode);
  if (
    (mode === 'WEBUI' || mode === 'COMFYUI')
    && ('resolution_preset_enabled' in m || 'resolution_preset' in m)
  ) {
    const currentPresetState = activeResolutionPresetState(mode) || {enabled: false, preset: 'standard'};
    const nextEnabled = 'resolution_preset_enabled' in m
      ? Boolean(m.resolution_preset_enabled)
      : currentPresetState.enabled;
    const nextPreset = 'resolution_preset' in m
      ? m.resolution_preset
      : currentPresetState.preset;
    syncResolutionPresetControls(mode, nextEnabled, nextPreset);
    if (mode === 'WEBUI' && nextEnabled) {
      updateWebUiHiresfixAssistControls({enabled: false});
      setWebUiHiresfixEnabled(false);
    }
  }
  // ⚠️ **Auto Res 가 뽑은 값을 `params` 에코가 덮지 못하게 지킨다.**
  //    서버가 싣는 `m.resolution` 은 저장된 **기준** 해상도(`remote_params`)다.
  //    Auto Res 결과는 어디에도 저장되지 않고 `prompt_generated` 로만 오기 때문에,
  //    파라미터를 **아무거나** 하나 건드리면(`set_param` -> `remote_params_changed`
  //    -> 이 함수) 컨트롤이 기준값으로 되돌아간다.
  //    실측 2026-08-29 (라이브 재현): 랜덤 프롬프트 뒤 832x1216 -> steps 를 28에서
  //    27로 바꾸자 곧바로 1024x1024. 사용자가 제보한 그 값이다.
  //    그리고 **그 컨트롤이 곧 생성 입력**이다(`_collectCurrentParams` 가
  //    `paramEls.resolution.value` 를 읽어 overrides 에 싣는다) - 표시만의 문제가 아니다.
  //    `baseResolutionValue` 는 위에서 그대로 기준값을 따라간다 - 가리는 것은 표시뿐이고,
  //    표식이 풀리면 저절로 기준값으로 돌아온다.
  const presetOpts = resolutionPresetResolutionOptions(mode);
  const usingPresetBand = Array.isArray(presetOpts) && presetOpts.length > 0;
  // 프리셋 밴드가 켜져 있으면 **밴드 안일 때만** 지킨다 - 밴드는 Anlas 유료 경고의
  // 기준이라 밖의 값을 붙들면 화면과 요금 판정이 어긋난다.
  // 밴드가 없으면 목록에 없어도 지킨다 - `refreshResolutionPresetDisplay` 가 끼워 준다.
  // (처음엔 `baseResolutionOptions.includes()` 로 걸렀는데, 사용자가 목록을 줄여 두면
  //  감지값이 목록 밖이라 보호가 통째로 안 걸렸다 - Codex 리뷰 HIGH.)
  // 디스패치값이 감지값보다 **뒤**에 일어난다(프롬프트 -> 생성) - 더 최근이 이긴다.
  const heldCandidate = dispatchedResolutionLabel || autoResDetectedLabel;
  const heldResolution = heldCandidate
    && (!usingPresetBand || presetOpts.includes(String(heldCandidate)))
    ? heldCandidate
    : null;
  refreshResolutionPresetDisplay(mode, heldResolution || m.resolution);

  // 플래그 (공통 + NAI)
  // ⚠️ **서버가** seed_fixed 를 끄는 경로를 잡는다(대표: 프리셋 적용 —
  //    `_apply_main_settings` 는 `PRESET_RUNTIME_STATE_KEYS`(random_resolution/
  //    auto_fit_resolution)만 벗겨 내고 seed_fixed 는 그대로 `set_param` 한다).
  //    그 경로에서도 알약이 빌려 간 Rnd/Auto Res 를 돌려줘야 한다(Codex 리뷰 #3).
  //
  // ⚠️⚠️ 판정을 **로컬 칩**으로 하면 안 된다. 잠금 한 번이 setParam 을 여럿 보내는데
  //      (seed · resolution · rnd · auto · seed_fixed 순서), seed_fixed 보다 먼저 나간
  //      것들의 서버 에코에는 아직 `seed_fixed: false` 가 실려 있다. 그러면 "서버가
  //      껐다" 로 오인해 **잠근 직후 기억을 지운다**(실측: 잠금 500ms 뒤 memo=null).
  //      그래서 **서버가 보내 준 값끼리만** 비교한다 — 낙관적 로컬 상태는 끼지 않는다.
  const serverSeedFixed = ('seed_fixed' in m) ? !!m.seed_fixed : null;
  const serverReleasedLock = serverSeedFixed === false && seedLockLastServerSeedFixed === true;
  if (serverSeedFixed !== null) seedLockLastServerSeedFixed = serverSeedFixed;
  const seedLockRenderMode = String(mode || '');
  const seedLockSameMode = seedLockLastRenderMode === seedLockRenderMode;
  seedLockLastRenderMode = seedLockRenderMode;
  const flags = [];
  const naiFlagsEnabled = m.nai_flags_enabled || {};
  const currentFlagState = key => {
    const existing = paramFlags.querySelector(`[data-key="${key}"]`);
    if (existing) return existing.classList.contains('on');
    if (key === 'random_resolution') return qRndRes.classList.contains('on');
    if (key === 'auto_fit_resolution') return qAutoRes.classList.contains('on');
    return false;
  };
  const incomingFlagState = key => schemaOnly ? currentFlagState(key) : !!m[key];
  if (mode === 'NAI') {
    for (const key of ['SMEA', 'DYN', 'VAR+', 'DECRISP']) {
      if (schemaOnly || key in m) flags.push({key, name: key, on: incomingFlagState(key), enabled: naiFlagsEnabled[key] !== false});
    }
  }
  if (schemaOnly || 'seed_fixed' in m) flags.push({key: 'seed_fixed', name: 'Seed Fix', on: incomingFlagState('seed_fixed'), enabled: true});
  if (schemaOnly || 'random_resolution' in m) flags.push({key: 'random_resolution', name: 'Rnd Res', on: incomingFlagState('random_resolution'), enabled: true});
  if (schemaOnly || 'auto_fit_resolution' in m) flags.push({key: 'auto_fit_resolution', name: 'Auto Res', on: incomingFlagState('auto_fit_resolution'), enabled: true});
  paramFlags.innerHTML = flags.map(f =>
    `<span class="param-flag${f.on ? ' on' : ''}${f.enabled ? '' : ' disabled'}" data-key="${f.key}" onclick="${f.enabled ? 'toggleFlag(this)' : ''}">${f.name}</span>`
  ).join('');
  // Quick flags 동기화
  if ('random_resolution' in m) qRndRes.classList.toggle('on', m.random_resolution);
  else if (schemaOnly) qRndRes.classList.toggle('on', incomingFlagState('random_resolution'));
  if ('auto_fit_resolution' in m) qAutoRes.classList.toggle('on', m.auto_fit_resolution);
  else if (schemaOnly) qAutoRes.classList.toggle('on', incomingFlagState('auto_fit_resolution'));
  // 서버가 고정을 껐다 — 빌린 해상도 설정을 돌려준다.
  // **모드가 그대로일 때만** 한다. 모드 전환도 이 경로로 오는데, 그때 되돌리면
  // 이전 모드의 기억을 새 모드의 판에 심는다(Rnd/Auto Res 는 모드별 플래그다).
  if (seedLockSameMode && serverReleasedLock) {
    applySeedResLockResSideEffect(false);
  }
  // 칩을 새로 그렸으니 좌하단 고정 알약을 여기 맞춘다 — 알약은 `seed_fixed` 칩의
  // 거울이고, `innerHTML` 재생성이 칩의 on 상태를 서버 값으로 갈아 버린다.
  renderSeedLockPill();

  // WEBUI HR
  if (mode === 'WEBUI') {
    if ('enable_hr' in m) $('pEnableHr').checked = m.enable_hr;
    if ('hr_scale' in m) $('pHrScale').value = m.hr_scale;
    const hrUpscalerSelect = $('pHrUpscaler');
    populateSelect(hrUpscalerSelect, m.options_hr_upscaler, undefined);
    setSelectWithFallback(hrUpscalerSelect, m.hr_upscaler, ['Latent (nearest-exact)', 'Latent', 'Lanczos']);
    if ('denoising_strength' in m) $('pDenoise').value = m.denoising_strength;
    if ('hires_steps' in m) $('pHiresSteps').value = m.hires_steps;
    if ('hr_cfg' in m) $('pHrCfg').value = m.hr_cfg;
    // WEBUI Custom Payload — restore the APPLIED value from backend remote_params (per-mode
    // plane). Keep an applied cache; do NOT overwrite the editor textarea while the popup is
    // open (it would clobber an in-progress draft before the user hits Apply).
    if ('webui_custom_payload' in m) {
      _webuiCustomPayloadApplied = m.webui_custom_payload || '';
      const customPayloadEl = $('pWebuiCustomPayload');
      const cpOpen = !!webuiPayloadEditor?.isOpen();
      if (customPayloadEl && !cpOpen) customPayloadEl.value = _webuiCustomPayloadApplied;
    }
    if ('webui_custom_payload_disabled' in m) {
      const value = m.webui_custom_payload_disabled;
      try {
        const names = typeof value === 'string' ? JSON.parse(value) : value;
        _webuiCustomDisabled = Array.isArray(names) ? names : [];
      } catch { _webuiCustomDisabled = []; }
    }
    const customPayloadCb = $('pWebuiCustomEnable');
    if (customPayloadCb && 'webui_custom_payload_enabled' in m) {
      customPayloadCb.checked = (m.webui_custom_payload_enabled === true || String(m.webui_custom_payload_enabled).toLowerCase() === 'true');
    }
    updateWebuiCustomPayloadIndicator();

    if ('hires_preset_swap' in m) {
      _hiresPresetSwapValue = String(m.hires_preset_swap || '').trim();
      _hiresPresetSwapValueKnown = true;
      const swapSelect = $('pHiresPresetSwap');
      if (swapSelect) {
        const hasOption = Array.from(swapSelect.options || []).some(option => option.value === _hiresPresetSwapValue);
        swapSelect.value = hasOption ? _hiresPresetSwapValue : '';
        refreshHiresPresetMismatchBadge();
        refreshHiresEditButtonState();
      }
    }
    if ('anima_weight' in m) $('pAnimaWeight').value = m.anima_weight;
    // 저장된 Assist 상태를 바로 반영한다. 모듈 상태 응답을 기다리는 동안 하드코딩 기본값(켜짐)으로
    // "HR WxH" 가 잠깐 보이지 않게 한다.
    updateWebUiHiresfixAssistControls('webui_hiresfix_assist' in m
      ? {enabled: Boolean(m.webui_hiresfix_assist), target: m.webui_hiresfix_assist_target ?? webUiHiresfixAssistState.target}
      : null);
    updateWebUiHrScaleHint();
  }

  // ComfyUI sampling mode — 서버가 명시적으로 보낸 경우에만 적용 (EPS 기본값 리셋 방지)
  if (mode === 'COMFYUI' && 'sampling_mode' in m) applyComfySamplingParams(m);
  updateRandomPromptWeightRow(mode, mode === 'COMFYUI' && 'sampling_mode' in m ? m.sampling_mode : null);
  if (artistThumbControl && typeof artistThumbControl.syncPromptFormat === 'function') {
    artistThumbControl.syncPromptFormat();
  }
  if ('comfyui_workflow' in m || 'comfyui_workflow_has_custom' in m) onComfyUiWorkflowState(m);
  if (moduleBadges) moduleBadges.updateComfyUiParams(m);
  if (mode === 'COMFYUI') comfyuiLoraPanel?.sync(m.comfyui_loras);   // 프리셋 · 다른 탭이 바꾼 목록, 모델 줄
  if (studioTabControl) studioTabControl.onParamsChanged();
  updateModuleHeaderAction(currentModuleId);
  syncingParams = false;
  if (resultEnhance) resultEnhance.update();
  // 모델이 고정하는 칸(Medium)을 잠근다. 서버 값은 따로 적어 둔다 - 잠금이 풀릴 때 되돌릴 값이다.
  // ⚠️ 아래 유료 경고보다 **앞**이어야 한다 - 경고가 Steps 칸을 읽는데, 저장된 40 이 남아 있으면
  //    14스텝으로 나갈 모델에 유료 경고가 뜬다.
  if (mode === 'NAI') {
    NAI_FIXED_FIELD_KEYS.forEach(key => {
      if (m[key] !== undefined) naiServerParamValues[key] = m[key];
    });
  }
  refreshNaiModelLimits();
  // 모드 전환·프리셋 적용·재접속으로 값이 통째로 바뀌었다 - 유료 경고를 다시 본다.
  updateAnlasPaidIndicator();
  // 투명 BG: 서버가 들고 있는 값이 진실이다. 모델도 여기서 바뀌므로 보임을 함께 갱신한다.
  if ('transparent_background' in m) {
    transparentBgEnabled = (m.transparent_background === true
      || String(m.transparent_background).toLowerCase() === 'true');
  }
  refreshV5DependentChrome();
}

function setParam(key, value) {
  if (syncingParams) return;
  // ⚠️ 모델을 바꾸는 입구가 셋이다: PARAMS 셀렉트 · 모델 매니저 저장 · 메타데이터 적용.
  //    셀렉트만 막았더니 나머지 둘로 그대로 새어, 세션 중에 바뀐 모델로 다음 유료
  //    인페인트가 나갈 수 있었다(Codex 리뷰 2026-08-26). 값이 실리는 목에서 막는다.
  if (key === 'model' && virtualCharacterSession()) {
    showToast('인페인트 세션 중에는 모델을 바꿀 수 없습니다 (세션 닫기 후 변경)', 'error');
    return;
  }
  if (isComfyUiFreeWorkflowActive() && COMFYUI_FREE_LOCKED_PARAM_KEYS.has(key)) return;
  // Auto Res 를 끄면 지킬 것이 없다 - 기준 해상도로 돌아가야 한다.
  // ⚠️ **여기가 목이다.** 토글 진입점이 둘(`toggleFlag` = PARAMS 탭,
  //    `toggleQuickFlag` = Quick 바)인데 둘 다 `setParam` 을 지난다. 어느 한쪽에
  //    걸면 다른 쪽으로 그대로 샌다 - 실제로 toggleFlag 에 먼저 걸었다가 옮겼다.
  if (key === 'auto_fit_resolution'
      && !(value === true || String(value).toLowerCase() === 'true')) {
    autoResDetectedLabel = null;
  }
  // Rnd Res 를 **끄는 순간**, 화면에 보이던 '방금 나간 해상도' 를 서버에도 심는다.
  // 사용자 지시 2026-08-29: 표시는 표시로 두되 "랜덤 버튼을 해제 할 때는 서버도
  // 똑같이 해당 값을 알고 있게 되어야 한다."
  // 이유: overrides 없이 나가는 **서버 주도 경로**(프리셋 적용 · Character Viewer 등)는
  // 콤보가 아니라 `remote_params` 를 읽는다. 심지 않으면 화면만 맞고 그쪽만 옛 값으로
  // 나가서, 사용자는 원인을 알 수 없다.
  // ⚠️ **끌 때만**이다. 켤 때 심으면 다음 추첨에 영향을 준다(표시 전용 원칙).
  // ⚠️ 진입로가 셋이다(`toggleFlag` PARAMS · `toggleQuickFlag` Quick · `setResFlag`
  //    시드 알약 복원). 셋 다 여기를 지나므로 목에서 한 번만 건다.
  // ⚠️ 세션 중에는 심지 않는다 - 그때 보이던 값은 캔버스 크기일 수 있다.
  //    위 `applyDispatchedResolutionDisplay` 가 이미 막지만, 심는 자리에서도 한 번 더
  //    본다(값이 나가는 마지막 줄에 거는 규칙).
  if (key === 'random_resolution'
      && !(value === true || String(value).toLowerCase() === 'true')
      && dispatchedResolutionLabel
      && !virtualCharacterSession()) {
    const pinnedLabel = dispatchedResolutionLabel;
    dispatchedResolutionLabel = null;
    setParam('resolution', pinnedLabel);
  }
  // Rnd Res 가 바뀌면 POS 잠금도 바뀐다 - 퀵 패널을 다시 그린다.
  if (key === 'random_resolution') {
    try { renderCharacterQuickPanel(); } catch (_) {}
  }
  // Quick ↔ Params 탭 양방향 동기화
  if (key === 'resolution') {
    // 사용자가 직접 골랐다(PARAMS/Quick 셀렉트 · 메타데이터 적용). Auto Res 표식을 푼다 -
    // 안 그러면 방금 고른 값이 다음 에코에서 옛 Auto Res 값으로 되돌아간다.
    autoResDetectedLabel = null;
    dispatchedResolutionLabel = null;
    storedResolutionValue = String(value || '');
    paramEls.resolution.value = value;
    qResolution.value = value;
    if (!resolutionPresetResolutionOptions()) baseResolutionValue = value;
    if (typeof customSelectsControl?.scan === 'function') customSelectsControl.scan();
    updateWebUiHrScaleHint();
  } else if (key === 'hr_scale') {
    updateWebUiHrScaleHint();
  } else if (key === 'enable_hr') {
    const enabled = value === true || String(value).toLowerCase() === 'true';
    const enableHr = $('pEnableHr');
    if (enableHr) enableHr.checked = enabled;
    if (!enabled && getWebUiHiresfixAssistState().enabled) {
      updateWebUiHiresfixAssistControls({enabled: false});
      setModuleParam('webui_hiresfix_assist', 'enabled', 'false');
    }
    updateWebUiHrScaleHint();
    refreshHiresfixResolutionDisplay();
  } else if (key === 'hires_preset_swap') {
    _hiresPresetSwapValue = String(value || '').trim();
    _hiresPresetSwapValueKnown = true;
  } else if (key === 'model' && artistThumbControl && typeof artistThumbControl.syncPromptFormat === 'function') {
    artistThumbControl.syncPromptFormat();
  }
  // NAID3 로 바꾸면 NAI 전용 캐릭터 계열(Character/CR/VT)을 즉시 차단(런처 비활성 재계산 +
  // 열려 있으면 닫기)하고, 인페인트 강도 슬라이더 표시 여부도 갱신한다(V3=디노이징 미지원).
  if (key === 'model') {
    // 투명 BG 알약은 V5 에서만 보인다. 에코를 기다리면 한 박자 늦게 사라진다.
    refreshV5DependentChrome();
    if (moduleLauncherControl) moduleLauncherControl.updateState();
    if (['character', 'character_reference', 'vibe_transfer'].includes(currentModuleId)
        && naiModelBlocksReference()
        && modulePopup.classList.contains('open')) {
      closeModule();
      showToast('NAID3에서는 Character / Character Reference / Vibe Transfer를 지원하지 않습니다 (다른 사양)', 'info');
    }
    // 못 쓰는 도구가 열려 있으면 먼저 닫는다(순수 프런트 판단이라 왕복이 필요 없다).
    naiCloseUnsupportedTool();
    if (img2imgPanel) img2imgPanel.refresh();
  }
  if (ws && ws.readyState === WebSocket.OPEN) {
    ws.send(JSON.stringify({type: 'set_param', key, value}));
  }
  if (key === 'model') {
    // ⚠️ **반드시 위 ws.send 뒤다.** 모델이 못 쓰는 CR/VT 는 백엔드가 set_param 의
    //    목에서 꺼 주는데(headless_remote_state_service._disable_unsupported_reference_frames),
    //    그 사실은 저절로 오지 않는다 - publish 는 WS 가 아니다. 그래서 module_state 를
    //    다시 청해야 배지가 꺼진 것을 본다.
    //    앞에서 부르면 **백엔드가 새 모델을 알기도 전에** 묻게 되어 옛 모델의 답
    //    (is_naid45=true, 프레임 켜짐)이 캐시에 앉는다 - 실측으로 확인한 경합이다.
    naiRefreshReferenceToolBadges();
  }
  if (moduleBadges && ['enable_hr', 'hr_scale', 'anima_weight'].includes(key)) {
    moduleBadges.updateComfyUiParams(_collectCurrentParams());
  }
  if (resultEnhance && ['enable_hr', 'hr_scale', 'hr_upscaler', 'denoising_strength', 'hires_steps', 'hr_cfg'].includes(key)) {
    resultEnhance.update();
  }
  // 값이 실리는 목이라 여기 하나만 걸면 입구(PARAMS·Quick·프리셋 적용)를 다 덮는다.
  updateAnlasPaidIndicator();
}

function setAnimaWeightFromBadge(value) {
  const input = $('pAnimaWeight');
  if (input) input.value = value;
  setParam('anima_weight', value);
}

function toggleFlag(el) {
  if (el.classList.contains('disabled')) return;
  const key = el.dataset.key;
  const isOn = el.classList.contains('on');
  el.classList.toggle('on', !isOn);
  setParam(key, String(!isOn));
  // Quick flags 동기화 (Params → Quick)
  if (key === 'random_resolution') {
    qRndRes.classList.toggle('on', !isOn);
    // Rnd Res 가 켜지면 판정 대상이 **후보 목록 전체**로 바뀐다 - 다시 본다.
    updateAnlasPaidIndicator();
  }
  if (key === 'auto_fit_resolution') qAutoRes.classList.toggle('on', !isOn);
  // Params 탭에서 Seed Fix 를 **끄면** 알약이 빌려 간 해상도 설정도 함께 돌려준다.
  // 켜는 방향은 손대지 않는다 — 기존 Seed Fix 는 시드만 고정하는 플래그이고,
  // 여기서 Rnd Res 를 몰래 끄면 이 칩만 쓰던 사용자에게는 원인 모를 변화다.
  if (key === 'seed_fixed') {
    if (isOn) applySeedResLockResSideEffect(false);
    renderSeedLockPill();
  }
  if (key === 'random_resolution' || key === 'auto_fit_resolution') renderSeedLockPill();
}

// ── 시드+해상도 고정 알약 (결과 뷰어 좌하단) ─────────────────────────────────
// NovelAI 공식과 사양 맞춤(사용자 지정). **새 상태를 만들지 않는다** — 기존
// `seed_fixed` 플래그를 몬다. Params 탭 플래그·이 알약이 같은 값을 가리켜야 한다.
//
// ⚠️ 해상도 처리가 특이하다(사용자 지정): 켜기 **전**의 [Rnd Res]·[Auto Res] 를
//    기억해 두고 둘을 끈다(그래야 해상도가 실제로 고정된다). 고정을 풀면 기억한
//    값으로 되돌린다. 기억을 안 하면 사용자가 켜 뒀던 설정을 조용히 잃는다.
// ⚠️ **메모리에만 두면 약속이 깨진다.** `seed_fixed` 는 서버 remote_params 에 남아
//    새로고침/재시작 후에도 켜진 채로 돌아오는데, 기억은 사라져 있다 — 그러면 고정을
//    풀어도 Rnd/Auto Res 가 되살아나지 않고 사용자는 이유를 알 수 없다(실측: 리로드
//    후 두 플래그가 꺼진 채 굳었다). localStorage 로 같이 넘긴다.
// ⚠️ **모드별로 따로 기억한다.** Rnd/Auto Res 는 모드별 플래그다 — 백엔드가
//    `remote_param_planes` 로 모드마다 다른 판을 쓰고, 모드를 넘나드는 키는
//    `RUNTIME_REMOTE_PARAM_KEYS = {"web_session_port"}` 하나뿐이다
//    (headless_remote_state_service.py:13,80-100). 기억을 하나만 두면 NAI 에서
//    잠근 뒤 WEBUI 에서 잠그는 순간 NAI 의 기억이 덮이고, 어느 쪽도 못 되돌린다
//    (Codex 리뷰 2026-08-24 #4).
const SEEDLOCK_RES_MEMO_KEY = 'naia.seedlock.resmemo.v2';
// v1 은 `{mode, rnd, auto}` 단일 객체였다. **키가 다르므로 v2 키만 읽으면 못 본다** —
// 이미 잠근 채 업데이트를 받은 사용자가 복원을 영구히 못 받는다(실측: v1 블롭이
// 남아 있는데 v2 는 null 이었다). v2 가 없을 때만 v1 을 보고, 옮긴 뒤 지운다.
const SEEDLOCK_RES_MEMO_KEY_V1 = 'naia.seedlock.resmemo.v1';
let seedResLockMemos = {};
// `updateModeSchema` 가 마지막으로 그린 모드. 모드 전환과 같은 모드 재렌더를
// 가려내는 데 쓴다(서버가 고정을 끈 것인지, 그냥 모드가 바뀐 것인지).
let seedLockLastRenderMode = '';
// **서버가 보내 준** 마지막 seed_fixed. 로컬 낙관 상태와 섞으면 잠금이 보내는
// setParam 들의 뒤늦은 에코를 "서버가 껐다" 로 오인한다(updateModeSchema 주석 참조).
// null = 아직 서버 값을 본 적 없음.
let seedLockLastServerSeedFixed = null;

function saveSeedResLockMemos() {
  try {
    if (Object.keys(seedResLockMemos).length) {
      localStorage.setItem(SEEDLOCK_RES_MEMO_KEY, JSON.stringify(seedResLockMemos));
    } else {
      localStorage.removeItem(SEEDLOCK_RES_MEMO_KEY);
    }
  } catch (_) { /* 용량 초과·프라이빗 모드 — 기억 못 하는 것이 기능을 막지는 않는다 */ }
}

/** 지난 세션의 기억을 되살린다. v2 가 없으면 v1 을 흡수해 옮긴다. */
function loadSeedResLockMemos() {
  try {
    const raw = JSON.parse(localStorage.getItem(SEEDLOCK_RES_MEMO_KEY) || 'null');
    if (raw && typeof raw === 'object') {
      const out = {};
      for (const [mode, v] of Object.entries(raw)) {
        if (v && typeof v === 'object') out[String(mode)] = {rnd: !!v.rnd, auto: !!v.auto};
      }
      seedResLockMemos = out;
      return;
    }
    const legacy = JSON.parse(localStorage.getItem(SEEDLOCK_RES_MEMO_KEY_V1) || 'null');
    if (legacy && typeof legacy === 'object' && ('rnd' in legacy || 'auto' in legacy)) {
      seedResLockMemos = {[String(legacy.mode || 'NAI')]: {rnd: !!legacy.rnd, auto: !!legacy.auto}};
      saveSeedResLockMemos();
    }
    localStorage.removeItem(SEEDLOCK_RES_MEMO_KEY_V1);
  } catch (_) {}
}

// 이 모드로 **실제 나간** 마지막 디스패치 {seed, w, h}. 시드 박스만 보면 안 되는
// 이유가 둘이다:
//   1) Rnd Res 는 payload 에만 무작위 해상도를 넣고 셀렉터는 그대로 둔다
//      (`_collectCurrentParams` 의 `resolutionOptions[random]`). 그래서 화면의
//      해상도와 방금 나온 그림의 해상도가 다르다 — 시드만 물고 다시 만들면
//      크기가 달라 구도가 재현되지 않는다(Codex 리뷰 2026-08-24 #1).
//   2) WEBUI/COMFYUI 는 백엔드가 시드를 굴려 프론트가 실행 시드를 모른다.
// 모드별로 담는다 — 남의 모드 시드를 물면 숫자만 같고 그림은 전혀 다르다.
const seedLockDispatch = {};

/** 방금 나간 생성의 시드·해상도를 이 모드 칸에 적는다. `onGenerationDispatched` 가
 *  seed>=0 을 확인한 뒤에만 부른다 — 즉 **실행 시드를 아는 경우만** 담긴다. */
function captureSeedLockDispatch(m, seed) {
  const mode = seedMemoMode();
  const entry = {seed: Math.trunc(seed), w: null, h: null};
  // ⚠️ 인페인트 세션의 디스패치 해상도는 **캔버스 크기**다. 그것을 물어 두면 나중에
  //    알약을 잠글 때 `applySeedLockDispatch` 가 그 값을 메인 파라미터에 심는다
  //    (사용자 제보 2026-08-29). 시드는 그대로 물어도 된다 - 해상도만 안 문다.
  const inSession = !!virtualCharacterSession();
  const w = inSession ? NaN : Number(m.params?.width);
  const h = inSession ? NaN : Number(m.params?.height);
  if (Number.isFinite(w) && Number.isFinite(h) && w > 0 && h > 0) {
    entry.w = Math.trunc(w);
    entry.h = Math.trunc(h);
  }
  seedLockDispatch[mode] = entry;
}

/** 이 모드에서 물 수 있는 실측 디스패치. 없으면 null. */
function seedLockKnownDispatch() {
  const d = seedLockDispatch[seedMemoMode()];
  return d && Number.isFinite(d.seed) && d.seed >= 0 ? d : null;
}

/** 잠글 때 그 디스패치의 시드·해상도를 **화면과 서버에 실제로 심는다**.
 *  해상도를 안 심으면 Rnd Res 를 끄기만 해서 셀렉터의 옛 값으로 생성된다. */
function applySeedLockDispatch(d) {
  if (!d) return false;
  if (paramEls?.seed && document.activeElement !== paramEls.seed) {
    paramEls.seed.value = String(d.seed);
    setParam('seed', String(d.seed));
  }
  if (d.w == null || d.h == null) return false;
  // 라벨 형식은 기존 해상도 옵션과 같은 모양을 쓴다(`resolutionLabelFromMessage`).
  // 목록에 없는 조합이면 `ensureSelectValue` 가 옵션을 만들어 준다 — 커스텀
  // 해상도로 나온 결과도 그대로 다시 쓸 수 있어야 한다.
  const label = `${d.w} x ${d.h}`;
  ensureSelectValue(paramEls.resolution, label);
  ensureSelectValue(qResolution, label);
  paramEls.resolution.value = label;
  if (qResolution) qResolution.value = label;
  baseResolutionValue = label;
  setParam('resolution', label);
  refreshResolutionPresetDisplay(currentMode || modeSelect?.value || 'NAI', label);
  updateWebUiHrScaleHint();
  return true;
}

// 꺼짐 상태의 안내문. index.html 의 `data-naia-guide` 초기값과 **같은 글**이어야
// 한다 — 한 번 켜고 끄면 이 상수가 그 자리를 덮는다.
const SEEDLOCK_GUIDE_OFF =
  '시드+해상도 고정.\\n누르면 직전 생성의 시드와 그 생성의 해상도를 그대로 다시 씁니다.\\n' +
  '켜는 동안 Rnd Res / Auto Res 는 잠시 꺼지고, 고정을 풀면 원래대로 돌아옵니다.';

/** `#paramFlags` 의 플래그 상태. `_collectCurrentParams` / `updateModeSchema` 안에
 *  같은 이름의 지역 헬퍼가 있지만 **전역이 아니다** — 여기서 부르면 ReferenceError. */
function paramFlagOn(key) {
  return !!paramFlags?.querySelector?.(`[data-key="${key}"]`)?.classList.contains('on');
}

/** 알약이 켜져 있나(뷰 상태). */
function isSeedResLockOn() {
  return !!$('seedLockPill')?.classList.contains('is-on');
}

/** 지금 실제로 시드가 고정돼 있나.
 *  플래그 칩이 그려져 있으면 **그것이 진실이다** — `_collectCurrentParams` 가
 *  `#paramFlags` 를 훑어 payload 를 만들기 때문(`p[el.dataset.key]`). 칩이 아직
 *  없는 초기 구간에서만 알약이 원천이 된다. */
function seedResLockEffective() {
  const el = paramFlags?.querySelector?.('[data-key="seed_fixed"]');
  return el ? el.classList.contains('on') : isSeedResLockOn();
}

/** 지금 화면의 시드. 생성이 끝나면 시드 박스에 실제 디스패치 값이 들어온다. */
function seedLockPillSeed() {
  const text = String(paramEls?.seed?.value ?? '').trim();
  if (isUnsafeSeedText(text)) return text;   // 2^53 을 넘는 시드는 글자 그대로 보인다
  const n = Number(text);
  return Number.isFinite(n) && n >= 0 ? Math.trunc(n) : null;
}

/** 0 이상 정수를 적은 글자인데 Number 로 바꾸면 끝자리가 바뀌는가(2^53 초과) — 그런 시드는 문자열로 다룬다. */
function isUnsafeSeedText(text) {
  return /^\d{1,20}$/.test(text) && !Number.isSafeInteger(Number(text));
}

function renderSeedLockPill() {
  const pill = $('seedLockPill');
  if (!pill) return;
  const on = seedResLockEffective();
  const seed = on ? seedLockPillSeed() : null;
  pill.classList.toggle('is-on', on);
  pill.classList.toggle('no-seed', on && seed == null);
  pill.setAttribute('aria-pressed', on ? 'true' : 'false');
  const label = $('seedLockPillSeed');
  if (label) label.textContent = on ? (seed != null ? String(seed) : '고정') : '';
  // 설명은 **실제로** 해상도가 잠겼는지 보고 쓴다. Params 탭에서 Seed Fix 만 켠
  // 경로에서는 Rnd/Auto Res 가 그대로 살아 있을 수 있고, 그때 '해상도 고정' 이라
  // 적으면 거짓말이 된다.
  // ⚠️ `title` 이 아니라 `data-naia-guide` 에 쓴다 — 툴팁 시스템이 `title` 을
  //    `data-naia-title` 로 흡수하는데 `data-naia-guide` 가 그것보다 우선이라
  //    (app.js 툴팁 초기화), `title` 로 쓰면 HTML 의 정적 문구만 계속 보인다.
  const res = currentResolutionWH();
  const resLocked = !qRndRes?.classList.contains('on') && !qAutoRes?.classList.contains('on');
  if (on) {
    const head = seed != null ? `시드 ${seed} 고정 중` : '시드 고정 켬 — 다음 장의 시드를 뭅니다';
    const tail = resLocked
      ? `해상도 ${res ? `${res.w}×${res.h}` : '현재값'} 고정`
      : '해상도는 여전히 Rnd / Auto Res 를 따릅니다';
    pill.dataset.naiaGuide = `${head}\\n${tail}\\n다시 누르면 풀립니다.`;
  } else {
    pill.dataset.naiaGuide = SEEDLOCK_GUIDE_OFF;
  }
}

/** 고정을 켤/끌 때의 **해상도 부수효과**. 사양(사용자 지정): 켜기 직전의
 *  [Rnd Res]·[Auto Res] 를 기억하고 둘을 끈다. 풀면 기억한 값으로 되돌린다.
 *  안 끄면 시드만 같고 해상도가 매 장 갈려 "고정"이 아니게 된다.
 *  @returns {boolean} 되돌리기가 실제로 일어났는지 */
function applySeedResLockResSideEffect(on) {
  const mode = seedMemoMode();
  if (on) {
    // **잠기지 않은 상태에서만** 기억을 뜬다. 이미 잠겨 있는데 또 뜨면 "직전"이
    // 이미 꺼진 값이라 원래 설정을 영구히 잃는다.
    // ⚠️ 반대로 "기억이 없을 때만 뜬다" 로 막으면 **남은 쓰레기를 보존한다** —
    //    해제 경로가 한 번이라도 기억을 못 지우고 끝나면(예전 v1/v2 키 불일치가
    //    그랬다) 그 옛 값이 다음 잠금의 복원값이 된다(실측: 이미 꺼진 Auto Res 가
    //    해제 시 켜졌다). 해제는 항상 기억을 지우므로 이 시점의 화면이 곧 진실이다.
    if (!seedResLockEffective()) {
      seedResLockMemos[mode] = {
        rnd: !!qRndRes?.classList.contains('on'),
        auto: !!qAutoRes?.classList.contains('on'),
      };
    }
    setResFlag('random_resolution', false);
    setResFlag('auto_fit_resolution', false);
    saveSeedResLockMemos();
    return false;
  }
  const memo = seedResLockMemos[mode];
  if (!memo) return false;
  setResFlag('random_resolution', memo.rnd);
  setResFlag('auto_fit_resolution', memo.auto);
  delete seedResLockMemos[mode];
  saveSeedResLockMemos();
  return true;
}

// 모바일 리모트(사용자 지정 2026-11-06) - 휴대폰 폭에서 숨은 오른쪽 탭 화면들로 가는 문. 단추는 CSS 가 휴대폰에서만 보인다.
function openMobileRemote() {
  const sheet = $('mobileRemoteSheet');
  if (!sheet) return;
  sheet.hidden = false;
  $('mobileRemoteBackdrop').hidden = false;
  $('mobileRemoteBtn')?.setAttribute('aria-expanded', 'true');
  placeMobileRemoteMenu();
}
// 리모트 단추 왼쪽에 드롭다운으로(사용자 지정 2026-11-06). 단추는 인페인트 도크 · 확대보기에 따라 오르내리므로
// 열 때마다 잰다. 아래 끝 = 단추 아래 끝, 오른쪽 끝 = 단추 왼쪽 6px.
function placeMobileRemoteMenu() {
  const sheet = $('mobileRemoteSheet');
  const btn = $('mobileRemoteBtn');
  if (!sheet || sheet.hidden || !btn) return;
  const rect = btn.getBoundingClientRect();
  if (!rect.width) return;
  sheet.style.right = `${Math.max(4, Math.round(window.innerWidth - rect.left + 6))}px`;
  sheet.style.bottom = `${Math.max(4, Math.round(window.innerHeight - rect.bottom))}px`;
}
window.addEventListener('resize', () => placeMobileRemoteMenu());
function closeMobileRemote() {
  const sheet = $('mobileRemoteSheet');
  if (!sheet) return;
  sheet.hidden = true;
  $('mobileRemoteBackdrop').hidden = true;
  $('mobileRemoteBtn')?.setAttribute('aria-expanded', 'false');
}
let mobileArtistListReady = null;
function ensureMobileArtistList() {
  if (!mobileArtistListReady) {
    mobileArtistListReady = import('./js/features/mobileArtistList.mjs?v=20261106-rv1')
      .then(({createMobileArtistList}) => createMobileArtistList({
        document, window, escHtml, showToast, storage: localStorage,
        // 태그 복사 서식(PC 탭과 같다) - NAI = artist: · ANIMA = @ · 그 밖 = 이름
        getGenerationMode: () => currentMode || modeSelect.value || 'NAI',
        isAnimaArtistMode,
        // [이 작가로 생성] - PC 아티스트 탭 [with random] 과 같은 연결(해상도 · 프롬프트 칸 · 네거티브)
        getCurrentGenerationParams: () => _collectCurrentParams(),
        setPromptFields: applyPromptFields,
        getNegativePrompt: () => negEdit?.value || '',
      }))
      .catch(error => {
        mobileArtistListReady = null;
        console.error('Failed to initialize mobile artist list', error);
        showToast('Artists 화면을 못 열었습니다', 'error');
        return null;
      });
  }
  return mobileArtistListReady;
}
function toggleMobileRemote() {
  if ($('mobileRemoteSheet')?.hidden === false) closeMobileRemote();
  else openMobileRemote();
}

// 확대보기(사용자 지정 2026-11-06) - 리모트 단추 위 [⤢]. 켜면 결과 아래 줄들(Inpaint 줄 · Prompt/Params 띠 ·
// Prompt Fixed 줄 · 해상도 줄)을 걷고 Random · Generate 만 남긴다. 걷는 것은 CSS(휴대폰 폭에서만) - 여기는 표식만.
const MOBILE_ZOOM_KEY = 'naia.mobileZoom';
function setMobileZoom(on) {
  document.body.classList.toggle('mobile-zoom', Boolean(on));
  $('mobileZoomBtn')?.setAttribute('aria-pressed', on ? 'true' : 'false');
  // 결과 무대 높이가 바뀐다 - 그 높이로 자리를 재는 것들(캐릭터 목록 높이 · 무대)이 다시 재게 한다. 창은 그대로라
  // 진짜 resize 는 오지 않는다(2026-11-06 - 켜도 캐릭터 목록이 옛 높이에 남았다).
  window.dispatchEvent(new Event('resize'));
  try { localStorage.setItem(MOBILE_ZOOM_KEY, on ? '1' : ''); } catch (_) { /* 기억 못 해도 지금 화면은 바뀐다 */ }
}
function toggleMobileZoom() {
  setMobileZoom(!document.body.classList.contains('mobile-zoom'));
}
try {
  if (localStorage.getItem(MOBILE_ZOOM_KEY) === '1') setMobileZoom(true);
} catch (_) { /* 저장소를 못 읽으면 꺼진 채로 */ }

// Generation Info 단추 줄 - 자리가 모자라 잘리면 I · D · U · E 한 글자씩(사용자 지정 2026-11-06).
// ⚠️ 표식을 뗀 상태에서 재고 그 자리에서 다시 붙인다(그리기 전이라 깜빡이지 않는다). 지켜보는 쪽은 크기 ·
//    글자 변화뿐이고 이 표식(속성)은 안 본다 - 서로 부르며 돌지 않는다.
function fitResultEnhanceLabels() {
  const box = document.querySelector('.result-enhance-controls');
  if (!box || !box.getClientRects().length) return;
  box.classList.remove('is-initials');
  box.parentElement?.classList.remove('enhance-initials');
  const cut = box.scrollWidth > box.clientWidth + 1
    || [...box.querySelectorAll('.result-enhance-btn')]
      .some(btn => btn.getClientRects().length && btn.scrollWidth > btn.clientWidth + 1);
  if (!cut) return;
  box.classList.add('is-initials');
  box.parentElement?.classList.add('enhance-initials');     // 제목을 비킨다(CSS)
}
(() => {
  const box = document.querySelector('.result-enhance-controls');
  if (!box) return;
  let timer = 0;
  const later = () => {
    if (timer) return;
    timer = window.setTimeout(() => { timer = 0; fitResultEnhanceLabels(); }, 30);
  };
  window.addEventListener('resize', later);
  if (typeof ResizeObserver === 'function' && box.parentElement) new ResizeObserver(later).observe(box.parentElement);
  new MutationObserver(later).observe(box, {subtree: true, childList: true, characterData: true});
  later();
})();
$('mobileRemoteSheet')?.addEventListener('click', event => {
  const item = event.target.closest('[data-mobile-remote]');
  if (!item) return;
  closeMobileRemote();
  const target = item.dataset.mobileRemote;
  // Characters 는 기존 창이 휴대폰 폭에서도 맞는다 - 탭으로 가지 않고 창만 띄운다.
  if (target === 'characters') { void ensureCharacterWindow().then(win => win?.open()); return; }
  // Artists = 휴대폰용 간소판(보기 전용 목록). PC 탭과 같은 라우트를 읽기만 한다.
  if (target === 'artists') { void ensureMobileArtistList().then(list => list?.open()); return; }
  showToast(`${item.dataset.label || target} 휴대폰 화면은 준비 중입니다`, 'info');
});

function toggleSeedResLock() {
  const next = !seedResLockEffective();
  let resPinned = false;
  if (next) {
    // **해상도를 실제로 심는다.** Rnd/Auto Res 를 끄기만 하면 셀렉터의 옛 값으로
    // 생성돼, 방금 본 그림과 크기가 달라 시드를 물어도 재현되지 않는다.
    resPinned = applySeedLockDispatch(seedLockKnownDispatch());
  }
  const restored = applySeedResLockResSideEffect(next);
  setSeedFixedFlag(next);
  const seed = seedLockPillSeed();
  const res = currentResolutionWH();
  let msg;
  if (next) {
    if (seed == null) msg = '시드+해상도 고정 — 아직 물 시드가 없습니다 (다음 장의 시드를 뭅니다)';
    else if (resPinned && res) msg = `시드+해상도 고정 — ${seed} · ${res.w}×${res.h}`;
    else msg = `시드 고정 — ${seed} (직전 생성의 해상도는 알 수 없어 현재값을 씁니다)`;
  } else {
    msg = restored ? '고정 해제 — 해상도 설정을 되돌렸습니다' : '고정 해제';
  }
  showToast(msg, 'info');
}

/** `seed_fixed` 를 **모든 표면에** 세운다(Params 칩 · 알약 · 서버). */
function setSeedFixedFlag(on) {
  const el = paramFlags?.querySelector?.('[data-key="seed_fixed"]');
  if (el) el.classList.toggle('on', !!on);
  setParam('seed_fixed', String(!!on));
  renderSeedLockPill();
}

// 지난 세션이 남긴 해상도 기억을 되살린다. **`let seedResLockMemos` 선언 뒤여야
// 한다** — 위쪽에서 부르면 TDZ ReferenceError 가 나는데 `loadSeedResLockMemos` 의
// try/catch 가 그걸 삼켜 복원이 조용히 실패한다(같은 함정이 3257 줄에 기록돼 있다).
loadSeedResLockMemos();

/** Rnd/Auto Res 를 Quick·Params 양쪽에 세운다. `toggleQuickFlag` 와 같은 일을
 *  하지만 **토글이 아니라 지정**이다 — 기억한 값으로 되돌릴 때 토글은 못 쓴다. */
function setResFlag(key, on) {
  const quick = key === 'random_resolution' ? qRndRes : qAutoRes;
  quick?.classList.toggle('on', !!on);
  const el = paramFlags?.querySelector?.(`[data-key="${key}"]`);
  if (el) el.classList.toggle('on', !!on);
  setParam(key, String(!!on));
}

function toggleQuickFlag(el, key) {
  const isOn = el.classList.contains('on');
  el.classList.toggle('on', !isOn);
  setParam(key, String(!isOn));
  // Params 탭 내 플래그도 동기화
  const paramEl = paramFlags.querySelector(`[data-key="${key}"]`);
  if (paramEl) paramEl.classList.toggle('on', !isOn);
  // 해상도 플래그가 바뀌면 알약 툴팁의 '해상도 고정' 문구가 달라진다.
  if (key === 'random_resolution' || key === 'auto_fit_resolution') renderSeedLockPill();
}

// 서버가 보낸 COMFYUI 플래그를 화면에 싣는다. 관리형 ANIMA 엔진이면 화면은 ANIMA 로 고정하고(EPS · V-Pred 미지원)
// 서버 값은 외부 ComfyUI 로 돌아갈 때를 위해 기억만 한다. Rescale CFG 는 ANIMA 면 열린다(비우면 ANIMA 스펙 0.5).
function applyComfySamplingParams(m) {
  comfySamplingModeStored = String(m.sampling_mode || '');
  const sm = isAnimaManagedMode() ? 'anima' : m.sampling_mode;
  $('flagEps').classList.toggle('on', sm === 'eps');
  $('flagVpred').classList.toggle('on', sm === 'v_prediction');
  $('flagAnima').classList.toggle('on', sm === 'anima');
  $('comfyuiRescaleRow').style.display = sm === 'anima' ? '' : 'none';
  if ('rescale_cfg' in m) $('pRescaleCfg').value = m.rescale_cfg;
  if ('anima_weight' in m) $('pAnimaWeight').value = m.anima_weight;
  syncAnimaEngineFlags();
}

// 관리형 ANIMA 엔진은 ANIMA 전용이다 — 플래그 줄은 ANIMA 하나(눌러도 안 바뀐다)로 고정한다.
// 외부 ComfyUI 로 돌아오면 서버가 들고 있는 플래그로 되돌린다(보이기 · 숨기기는 applyComfyUiFreeParamLock 이 정한다).
function syncAnimaEngineFlags() {
  const eps = $('flagEps');
  const vpred = $('flagVpred');
  const anima = $('flagAnima');
  if (!eps || !vpred || !anima) return;
  const bypassText = $('comfyuiSamplingBypass');
  if (isAnimaManagedMode()) {
    eps.style.display = 'none';
    vpred.style.display = 'none';
    anima.style.display = '';
    if (bypassText) bypassText.style.display = 'none';
    eps.classList.remove('on');
    vpred.classList.remove('on');
    anima.classList.remove('disabled', 'param-bypass-lock');
    anima.classList.add('on');
    anima.style.cursor = 'default';
    anima.title = '관리형 ANIMA 엔진 — ANIMA 스펙 고정(EPS · V-Pred 없음)';
    animaFlagsLocked = true;
    return;
  }
  if (!animaFlagsLocked) return;
  animaFlagsLocked = false;
  anima.style.cursor = '';
  anima.title = '';
  const stored = comfySamplingModeStored || 'eps';
  eps.classList.toggle('on', stored === 'eps');
  vpred.classList.toggle('on', stored === 'v_prediction');
  anima.classList.toggle('on', stored === 'anima');
  // 어느 길로 불렸든 보이기는 바이패스 기준으로 맞춘다(applyComfyUiFreeParamLock 과 같은 규칙)
  const bypass = isComfyUiFreeWorkflowActive();
  [eps, vpred, anima].forEach(el => { el.style.display = bypass ? 'none' : ''; });
  if (bypassText) bypassText.style.display = bypass ? '' : 'none';
}

function setSamplingMode(mode) {
  if (isComfyUiFreeWorkflowActive()) return;
  if (isAnimaManagedMode()) return;   // 관리형 ANIMA 엔진은 ANIMA 고정(EPS · V-Pred 미지원)
  comfySamplingModeStored = mode;
  $('flagEps').classList.toggle('on', mode === 'eps');
  $('flagVpred').classList.toggle('on', mode === 'v_prediction');
  $('flagAnima').classList.toggle('on', mode === 'anima');
  $('comfyuiRescaleRow').style.display = mode === 'anima' ? '' : 'none';
  updateRandomPromptWeightRow('COMFYUI', mode);
  setParam('sampling_mode', mode);
  comfyuiLoraPanel?.sync();
  updateModuleHeaderAction(currentModuleId);
}

// --- WEBUI Custom Payload (alwayson_scripts) -------------------------------
// Paste a WEBUI generation's payload (or just its alwayson_scripts block) to inject user
// extensions (ControlNet/ADetailer/...) into every generation. The captured payload comes
// from the user's WEBUI side (the api-payload extension / a fork); NAIA only accepts it
// here and merges it into alwayson_scripts.
//
// Stored in backend remote_params under WEBUI-SPECIFIC keys (webui_custom_payload /
// webui_custom_payload_enabled) so EVERY generation path injects it — manual, random,
// auto-gen continuation, Event Preset, Studio, Result Enhance all merge remote_params via
// _normalized_params — while the NAI path (which reads the separate use_custom_api_params)
// can never receive it. The editor is restored from the schema broadcast (per-mode plane),
// like the WEBUI hires params; no localStorage (which previously caused a clobber).
// The payload lives in remote_params and is committed ONLY via the editor's Apply button.
// _webuiCustomPayloadApplied mirrors the last applied/known value (from the schema) so the
// editor can load it on open and the Edit button can show an applied indicator.
let _webuiCustomPayloadApplied = '';
let _webuiCustomDisabled = [];
let webuiPayloadEditor;

function setWebuiCustomPayloadEnabled(on) {
  setParam('webui_custom_payload_enabled', String(!!on));
  updateWebuiCustomPayloadIndicator();
}

async function openWebuiCustomPayloadEditor() {
  // 떠 있는 창(draggablePanel) - 생성하는 동안 옆에 열어 두고 고칠 수 있다(사용자 지시 2026-11-21).
  const {createPayloadEditor} = await import('./js/features/webuiCustomPayload.mjs?v=20261121-win');
  webuiPayloadEditor ??= createPayloadEditor({
    onClose: () => $('pWebuiCustomEditBtn')?.focus(),
    save(canonical, disabled, count) {
    if (!ws || ws.readyState !== WebSocket.OPEN) {
      showToast('WS 연결이 끊겨 적용할 수 없습니다.', 'error');
      return;
    }
    // 두 키는 WS 두 번으로 나간다 - 그 사이에 Auto Gen 이 설정을 읽어도 옛 설정 · 새 설정 어느 쪽에서든 꺼 둔
    // 스크립트는 나가지 않도록 꺼짐 목록을 옛것∪새것으로 먼저 넓히고, payload 를 바꾼 뒤 새 목록으로 좁힌다(Codex 리뷰 11-21).
    const widened = [...new Map([..._webuiCustomDisabled, ...disabled].map(n => [String(n).toLowerCase(), n])).values()];
    setParam('webui_custom_payload_disabled', JSON.stringify(widened));
    setParam('webui_custom_payload', canonical);
    setParam('webui_custom_payload_disabled', JSON.stringify(disabled));
    _webuiCustomPayloadApplied = canonical;
    _webuiCustomDisabled = disabled;
    updateWebuiCustomPayloadIndicator();
    showToast(canonical ? `적용됨 · 스크립트 ${count}개(꺼짐 ${disabled.length})` : 'Custom Payload를 비웠습니다.', 'success');
  }});
  return webuiPayloadEditor.open(_webuiCustomPayloadApplied, _webuiCustomDisabled);
}

function closeWebuiCustomPayloadEditor() {
  webuiPayloadEditor?.close();   // 창의 onClose 가 Edit 단추로 초점을 돌린다
}

function onWebuiCustomPayloadInput() {
  webuiPayloadEditor?.input();
}

function applyWebuiCustomPayload(previewOnly = false) {
  return webuiPayloadEditor?.apply(previewOnly);
}

function updateWebuiCustomPayloadIndicator() {
  const btn = $('pWebuiCustomEditBtn');
  if (!btn) return;
  const enabled = $('pWebuiCustomEnable').checked;
  let label = 'off';
  if (enabled) {
    try {
      // 옛 빌드가 저장한 바깥 괄호 없는 조각("ADetailer": {...})도 서버는 받아 보낸다 - 같은 식으로 세어 본다.
      const raw = (_webuiCustomPayloadApplied || '').trim() || '{}';
      let data;
      try { data = JSON.parse(raw); } catch (err) { if (raw.startsWith('"')) data = JSON.parse(`{${raw}}`); else throw err; }
      // 실제로 나가는 개수 - 검사 표에서 끈 스크립트는 세지 않는다
      const off = new Set((_webuiCustomDisabled || []).map(name => String(name).toLowerCase()));
      label = Object.keys(data.alwayson_scripts ?? data).filter(name => !off.has(name.toLowerCase())).length;
    } catch { label = 'on'; }   // 셀 수 없을 뿐 - 맞는지는 Apply 검사 · 생성이 말한다
  }
  btn.textContent = `Edit · ${label}`;
  btn.classList.toggle('has-payload', enabled && !!_webuiCustomPayloadApplied);
}


function getComfyUiWorkflowFileInput({free = false} = {}) {
  const existing = free ? comfyuiFreeWorkflowFileInput : comfyuiWorkflowFileInput;
  if (existing) return existing;

  const input = document.createElement('input');
  input.type = 'file';
  input.accept = free ? 'application/json,.json' : 'application/json,image/png,image/webp,.json,.png,.webp';
  input.hidden = true;
  input.addEventListener('change', () => {
    const file = input.files && input.files[0];
    input.value = '';
    if (file) uploadComfyUiWorkflowFile(file, {free});
  });
  document.body.append(input);
  if (free) {
    comfyuiFreeWorkflowFileInput = input;
  } else {
    comfyuiWorkflowFileInput = input;
  }
  return input;
}

async function readJsonResponse(response) {
  try {
    return await response.json();
  } catch (error) {
    return {};
  }
}

function applyComfyUiWorkflowResponse(data) {
  if (data?.workflow) onComfyUiWorkflowState(data.workflow);
  if (data?.params && Object.keys(data.params).length) updateParams(data.params);
}

function uploadComfyUiWorkflow() {
  if ((currentMode || modeSelect.value) !== 'COMFYUI') {
    showToast('ComfyUI mode is required', 'error');
    return;
  }
  getComfyUiWorkflowFileInput().click();
}

function freeWorkflowNoticeHtml() {
  return [
    '1. 2개의 문자열 노드, 2개의 정수 노드, 1개의 이미지 혹은 WEBP 저장 노드가 필요합니다.',
    '2. 각 문자열 노드의 이름을 naia_prompt, naia_negative 로 수정, 정수 노드의 이름을 naia_width, naia_height로 수정합니다. 이름이 틀리면 업로드가 거부됩니다.',
    '3. Bypass 모드에서는 NAIA가 위 4개의 Primitive 노드와 저장 노드만 제어합니다. 모델, sampler, scheduler, steps, CFG, sampling mode, Rescale CFG는 NAIA에서 수정하지 않습니다.',
    '4. json 내 seed 입력 영역은 매 실행 랜덤값으로 강제됩니다. seed를 0으로 초기화할 필요는 없습니다.',
    '5. 파라미터 수정시 json 파일을 다시 업로드 하십시오.',
    '* json 내보내기는 [파일] > [내보내기 (API)] 로 내보내면 됩니다.',
  ].map(line => escHtml(line)).join('<br>');
}

async function uploadComfyUiFreeWorkflow() {
  if ((currentMode || modeSelect.value) !== 'COMFYUI') {
    showToast('ComfyUI mode is required', 'error');
    return;
  }
  const confirmed = await showConfirmDialog('', {
    title: '[ Bypass 모드 주의사항 ]',
    messageHtml: freeWorkflowNoticeHtml(),
    okText: '.json 업로드',
    cancelText: '취소',
    dialogClass: 'app-confirm-dialog-bypass-workflow',
  });
  if (!confirmed) return;
  getComfyUiWorkflowFileInput({free: true}).click();
}

async function uploadComfyUiWorkflowFile(file, {free = false} = {}) {
  if (!file) return;
  const isWorkflowImage = ['image/png', 'image/webp'].includes(file.type) || /\.(png|webp)$/i.test(file.name || '');
  const isWorkflowJson = file.type === 'application/json' || /\.json$/i.test(file.name || '');
  if (free && !isWorkflowJson) {
    showToast('JSON workflow file is required for Bypass mode', 'error');
    return;
  }
  if (!free && !isWorkflowImage && !isWorkflowJson) {
    showToast('JSON, PNG, or WEBP workflow file is required', 'error');
    return;
  }
  try {
    const response = await fetch(free ? '/api/comfyui/workflow/bypass/upload' : '/api/comfyui/workflow/upload', {
      method: 'POST',
      headers: {
        'Content-Type': file.type || 'application/octet-stream',
        'X-NAIA-Workflow-Name': encodeURIComponent(String(file.name || '')),
      },
      body: file,
    });
    const data = await readJsonResponse(response);
    if (!response.ok || data.ok === false) {
      throw new Error(data.error || 'Workflow upload failed');
    }
    applyComfyUiWorkflowResponse(data);
    showToast(free ? 'Bypass Workflow enabled' : 'Custom Workflow enabled', 'success');
  } catch (error) {
    showToast(error?.message || 'Workflow upload failed', 'error');
  }
}

// 메뉴의 [커스텀 워크플로우] · [커스텀 워크플로우 (Bypass)] - 그 모드에서 마지막으로 쓴 워크플로가 있으면
// 바로 되살리고, 없거나 이미 그 모드면 지금처럼 파일 창을 연다(새 파일은 옆 [새 파일] 단추 · 사용자 결정 12-02).
async function selectComfyUiWorkflowMode(kind) {
  const mode = kind === 'bypass' ? 'bypass' : 'custom';
  const upload = mode === 'bypass' ? uploadComfyUiFreeWorkflow : uploadComfyUiWorkflow;
  if ((currentMode || modeSelect.value) !== 'COMFYUI') {
    showToast('ComfyUI mode is required', 'error');
    return;
  }
  // 이미 그 모드면 새 파일 - 기다리지 않고 바로 연다(파일 창은 클릭 직후여야 열린다).
  if (comfyuiWorkflowState?.workflow_mode === mode) {
    upload();
    return;
  }
  // 칸을 아직 모르면(첫 조회 중) 물어본 뒤에 정한다(리뷰 #6). 조회가 실패해 여전히 모르면 '없음' 으로 읽지 않고
  // 되살리기를 시도한다 - 서버에 기억이 없으면 404 로 돌아와 그때 파일 창을 연다(재리뷰).
  if (comfyUiWorkflowSlotsFetch || !comfyuiWorkflowState?.slots) {
    await (comfyUiWorkflowSlotsFetch || refreshComfyUiWorkflowSlots());
  }
  if (comfyuiWorkflowState?.slots && !comfyuiWorkflowState.slots[mode]) {
    upload();
    return;
  }
  try {
    const response = await fetch('/api/comfyui/workflow/restore', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({mode}),
    });
    const data = await readJsonResponse(response);
    if (response.status === 404) {
      // 서버에 기억이 없다(다른 창이 지웠다 등) - 파일 창으로.
      refreshComfyUiWorkflowSlots();
      upload();
      return;
    }
    if (!response.ok || data.ok === false) throw new Error(data.error || 'Workflow switch failed');
    applyComfyUiWorkflowResponse(data);
    const name = data?.workflow?.slots?.[mode]?.file_name;
    showToast(`${mode === 'bypass' ? 'Bypass' : 'Custom'} Workflow restored${name ? `: ${name}` : ''}`, 'success');
  } catch (error) {
    showToast(error?.message || 'Workflow switch failed', 'error');
  }
}

// 기본 워크플로가 그림을 돌려주는 형식(png | webp). 서버가 `options` 로 되돌려 준 값만 그린다 - 저장되지 않은 값을 켜 보이지 않는다.
var comfyUiReturnFormat = '';
function setComfyUiReturnFormat(format) {
  if (format === comfyUiReturnFormat) return;
  if (ws && ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify({type: 'set_option', key: 'comfyui_return_format', value: format}));
  else showToast('서버와 연결되지 않아 저장하지 못했습니다', 'error');
}

async function switchComfyUiWorkflowDefault() {
  if ((currentMode || modeSelect.value) !== 'COMFYUI') {
    showToast('ComfyUI mode is required', 'error');
    return;
  }
  try {
    const response = await fetch('/api/comfyui/workflow/default', {method: 'POST'});
    const data = await readJsonResponse(response);
    if (!response.ok || data.ok === false) {
      throw new Error(data.error || 'Workflow switch failed');
    }
    applyComfyUiWorkflowResponse(data);
    showToast('Basic Workflow enabled', 'success');
  } catch (error) {
    showToast(error?.message || 'Workflow switch failed', 'error');
  }
}

function openComfyUiWeb() {
  if ((currentMode || modeSelect.value) !== 'COMFYUI') {
    showToast('ComfyUI mode is required', 'error');
    return;
  }
  const apiStatus = setupController ? setupController.getApiStatus() : null;
  if (apiStatus && !apiStatus.comfyui_url) {
    showToast('ComfyUI URL is not configured', 'error', true);
    return;
  }
  if (!openUrlInSystemBrowser('/api/comfyui/web')) {
    showToast('Popup blocked by browser', 'error');
  }
}

function openComfyUiTools() {
  if (moduleLauncherControl && typeof moduleLauncherControl.openCategory === 'function') {
    // 런처와 같은 기준 — ANIMA 전용 도구가 보이는 동안(관리형)은 그쪽을 연다
    moduleLauncherControl.openCategory(animaLoraPanel?.isManaged?.() ? 'anima_tools' : 'comfyui_tools');
  }
}

// ---- Prompt sync ----

let deferredPromptSync = null;

function _isPromptFieldFocused() {
  return document.activeElement === promptEdit || document.activeElement === negEdit;
}

// 사용자가 메인 프롬프트/네거티브를 편집 중인 상태 판정.
// focus 중이거나, 타이핑 후 서버 동기화 debounce가 남은 경우 → 서버 브로드캐스트로 덮어쓰기 금지.
function _isPromptEditingActive() {
  return _isPromptFieldFocused() || _localPromptDirty;
}

function _applyPromptSync(m) {
  syncingPrompt = true;
  // Interactive 가 켜져 있으면 입력창의 주인은 블록이다. 우리가 저장용으로 보낸
  // **원본**이 이 경로로 돌아와 조립값을 덮어쓰던 것을 막는다(실측: 조립값이 쓰인
  // 직후 원본이 다시 쓰였다). 네거티브는 Interactive 소관이 아니라 그대로 둔다.
  const interactiveOwnsPrompt = interactivePanel?.isActive?.() && promptBeforeInteractive !== null;
  if (!interactiveOwnsPrompt && 'prompt' in m && m.prompt !== promptEdit.value) {
    promptEdit.value = m.prompt;
    syncRefBypassVisibility();        // 서버가 칸을 덮었다(Random · 프리셋) - input 이 안 온다(리뷰 #8)
    // 서버 값(Random·프리셋 적용·파이프라인)이 칸을 덮었다 - 사용자 편집 표식을
    // 내린다. 안 내리면 남이 만든 프롬프트가 다음 flush 때 프리셋에 굳는다.
    _promptUserDirty = false;
  }
  const negativeReplaced = 'negative_prompt' in m && m.negative_prompt !== negEdit.value;
  // 서버 값이 네거티브를 덮는다 - 사용자가 치던 글은 화면에서 사라진다. 표식을 내린다(메인 프롬프트와 같은 규칙).
  // 안 내리면 걸려 있던 송신이 이 **서버 값**을 사용자 편집인 척 프리셋에 써 넣는다.
  if (negativeReplaced) _negativeUserDirty = false;
  if (negativeReplaced) negEdit.value = m.negative_prompt;
  syncNegativeMirror();
  syncingPrompt = false;
  variablePromptStrip?.check(promptEdit.value);   // 다른 글로 덮였다(프리셋 · 다른 창) - 가변 판은 그 글의 것이 아니다
  checkPendingLinkArtist();
  updateMetaChips(m);
  applyPromptTokenPayload(m);
  updatePromptHighlight();
  applyPromptHighlightState();
}

function flushDeferredPromptSync() {
  if (!deferredPromptSync || _isPromptFieldFocused()) return;
  const pending = deferredPromptSync;
  deferredPromptSync = null;
  _applyPromptSync(pending);
}

function syncPrompts(m) {
  // ⚠️ 세션이 입력창을 가져간 동안에는 **메인 프롬프트 동기화를 받지 않는다.**
  //    받으면 화면이 세션 것과 메인 것 사이를 오간다(캐릭터 퀵 패널이 같은 이유로
  //    `virtualCharacterSession()` 을 본다). 네거티브는 세션이 안 가져가므로 그대로 둔다.
  if (inpaintOwnsPromptBox()) {
    if (promptBeforeInpaint !== null && 'prompt' in m) promptBeforeInpaint = String(m.prompt || '');
    if ('negative_prompt' in m && !_isPromptEditingActive() && negEdit
        && negEdit.value !== m.negative_prompt) {
      syncingPrompt = true;
      negEdit.value = m.negative_prompt;
      syncNegativeMirror();
      syncingPrompt = false;
    }
    updateMetaChips(m);
    // ⚠️ 토큰 표시도 갱신한다. 평소 경로(`_applyPromptSync`)가 하던 일인데 조기
    //    반환이 빠뜨려, 다른 기기가 네거티브를 바꾸면 글자만 바뀌고 Estimated Tokens
    //    가 옛 값에 굳었다(Codex 리뷰 2026-08-29 LOW).
    applyPromptTokenPayload(m);
    updatePromptTokenEstimate();
    updateNegativeTokenEstimate();
    return;
  }
  const promptChanged = 'prompt' in m && m.prompt !== promptEdit.value;
  const negativeChanged = 'negative_prompt' in m && m.negative_prompt !== negEdit.value;
  let forceSync = !!m.force || !!m.desktop_sync;
  // 서버가 "그 편집은 앞 프리셋의 것이라 버렸다" 며 되돌려 주는 정정이다. 보낸 뒤에
  // 사용자가 더 쳤다면 **그 글이 지금의 의사**이므로 덮어쓰지 않는다 - 다음 송신이
  // 지금 프리셋의 이름표를 달고 제대로 저장한다(Codex 리뷰 2026-08-27).
  if (forceSync && m.stale_correction && promptEdit.value !== _lastSentPromptValue) {
    forceSync = false;
  }
  // 이 창이 쥔 프리셋 이름이 낡았다는 뜻이기도 하다 - 새 이름을 받아 온다(`refreshPresetStamp`).
  // ⚠️ 네거티브는 보낸 뒤에 더 친 글이 있어도 **덮는다**(메인 칸과 다르다). 그 칸의 글은 통째로 앞 프리셋의
  //    네거티브라, 남겨 두면 다음 송신이 그것을 지금 프리셋에 써 넣는다 - 표식으로 막으려던 바로 그 일이다.
  if (m.stale_correction) refreshPresetStamp();

  // [생성] 때 가중치 재배정(Danbooru Auto-Weight): 서버가 '굴리기 전 상자' 를 함께 보낸다. 이 칸이 그 글
  // 그대로면 포커스가 있어도 바꾼다 - Ctrl+Enter 는 칸에 커서를 둔 채 누른다. 그 사이 친 글이 있으면 받지 않는다.
  if (typeof m.reroll_base === 'string') {
    if (promptEdit.value !== m.reroll_base || _localPromptDirty) return;
    const focused = document.activeElement === promptEdit;
    const start = promptEdit.selectionStart;
    const end = promptEdit.selectionEnd;
    variablePromptStrip?.follow(m.reroll_base, m.prompt);   // 가중치만 다시 굴린 글 - 앞 판이 그대로 맞다
    _applyPromptSync(m);
    // 칸이 그 글을 받았을 때만 - Interactive 가 칸을 쥐고 있으면 판이 남의 글을 설명한다(Codex 4차 리뷰)
    if (m.variable && promptEdit.value === m.prompt) showVariablePromptStrip('생성', m.variable);
    else if (m.variable) variablePromptStrip?.check(promptEdit.value);
    if (focused) {
      const length = promptEdit.value.length;
      promptEdit.setSelectionRange(Math.min(start, length), Math.min(end, length));
    }
    return;
  }

  if (!forceSync && _isPromptEditingActive() && (promptChanged || negativeChanged)) {
    // 편집 중: 서버 값 버림. blur해도 자동 flush 안 함 (사용자 편집 보호).
    // 사용자 편집이 flush되면 서버가 다시 브로드캐스트하여 자연스럽게 동기화됨.
    deferredPromptSync = null;
    updateMetaChips(m);
    updatePromptTokenEstimate();
    return;
  }

  _applyPromptSync(m);
}

/** 사용자가 **메인 프롬프트 칸의 내용을 바꾼** 편집. 표식을 세우고 평소 처리를 한다.
 *
 *  ⚠️ **`onPromptEdit` 안에서 세우면 안 된다.** 그 함수는 메인 칸 전용이 아니다 -
 *     네거티브 입력창도(`negEdit` 리스너), Interactive 블록 조립도 그것을 부른다.
 *     안에서 세우면 *네거티브만 고쳐도* 칸에 떠 있던 **랜덤 결과가 사용자가 쓴 것으로
 *     프리셋에 저장된다**(Codex 리뷰 2026-08-27). `_negativeUserDirty` 가 리스너에서
 *     세워지는 것과 같은 이유다 - 바로 그 자리 주석이 같은 경고를 하고 있다. */
function onPromptAuthoredEdit() {
  // 표식을 **처음 세울 때만** 프리셋을 잡는다. 계속 치는 동안 다시 잡으면 스왑
  // 이후의 프리셋으로 갱신돼 표식의 의미가 사라진다.
  if (!_promptUserDirty) _promptDirtyPreset = _currentPresetStamp();
  _promptUserDirty = true;
  onPromptEdit();
}

/** 서버에 **저장용으로** 보낼 메인 프롬프트.
 *
 *  ⚠️ Interactive 가 켜져 있으면 입력창은 블록이 조립한 **표시값**이다. 그것을
 *     저장하면 켠 채로 프리셋을 옮겼을 때 조립값이 프리셋에 굳고 사용자 원본이
 *     사라진다. 디바운스 경로는 원래 이렇게 하고 있었는데 **프리셋 전환 직전의
 *     flush 는 표시값을 그대로 보내고 있었다**(Codex 리뷰 2026-08-27) - 두 자리가
 *     같은 규칙을 쓰도록 여기 한 곳으로 모은다.
 *
 *  ⚠️ 판단은 **`promptBeforeInteractive` 하나**로 한다. 예전 표현은
 *     `interactivePanel?.isActive?.() && promptBeforeInteractive !== null` 이었는데,
 *     진실 소스가 둘이라 어긋난다 - 라이브에서 Interactive 를 켜 원본을 잡아 둔
 *     상태인데 `isActive()` 가 false 라 **조립값이 저장용으로 나갔다**(2026-08-27
 *     실측). 이 변수는 Interactive 가 입력창을 가져갈 때 채워지고 돌려줄 때 비워지므로
 *     "지금 입력창이 조립값인가" 에 그 자체로 답한다. */
function promptTextForSave() {
  // ⚠️ 인페인트 세션이 입력창을 가졌으면 화면의 것은 **세션 문장**이다. 그것을
  //    저장하면 사용자의 진짜 프롬프트가 사라진다 - 맡아 둔 원본을 돌려준다.
  if (inpaintOwnsPromptBox()) return promptBeforeInpaint;
  // Draft 가 켜져 있으면 칸에 든 것은 **조립한 Draft 글**이다 - 원문(saved_prompt)을 보낸다.
  //    서버는 원문과 같은 set_prompt 를 조용히 받는다(네거티브만 고친 경우 · DRAFT_MODE_API late set_prompt).
  if (window.draftMode?.isActive?.()) return window.draftMode.savedPrompt();
  return promptBeforeInteractive !== null ? promptBeforeInteractive : promptEdit.value;
}

/** 프롬프트를 **지금의 주인**에게 보낸다.
 *
 *  ⚠️ `set_prompt` 를 보내는 자리가 다섯인데 예전에는 `onPromptEdit` 하나만 세션을
 *     알았다(Codex 리뷰 2026-08-29 HIGH 2). 나머지 넷(`applyPromptText` ·
 *     `applyPromptFields` · `applyMetadataPrompt` · `flushMainPromptAndParams`)은
 *     · 가상 문장을 진짜 프롬프트로 저장하거나
 *     · 화면만 바꾸고 세션엔 안 알려 **유료 생성이 화면과 달라졌다.**
 *     여기 한 곳으로 모은다 - `true` 를 돌려주면 호출자는 `set_prompt` 를 보내지 않는다.
 */
function routePromptToOwner(text) {
  if (!inpaintOwnsPromptBox()) return false;
  setModuleParam('img2img', 'main_prompt', String(text ?? promptEdit.value ?? ''));
  return true;
}

function onPromptEdit() {
  if (syncingPrompt) return;
  syncRefBypassVisibility();          // 자동완성 · 삽입은 input 을 안 쏜다(리뷰 #8)
  _localPromptDirty = true;
  if (tokenDisplayControl) tokenDisplayControl.invalidatePromptCounts();
  updatePromptHighlight();
  updatePromptTokenEstimate();
  // ⚠️ 세션이 입력창을 가져간 동안에는 **세션으로** 보낸다. `set_prompt` 로 보내면
  //    인페인트용 문장이 사용자의 진짜 메인 프롬프트로 저장돼 세션을 닫아도 남는다.
  if (inpaintOwnsPromptBox()) {
    if (promptSendTimer) { clearTimeout(promptSendTimer); promptSendTimer = null; }
    setModuleParam('img2img', 'main_prompt', promptEdit.value);
    _localPromptDirty = false;
    return;
  }
  if (promptSendTimer) clearTimeout(promptSendTimer);
  // 보낼 일을 이름 붙여 쥐어 둔다 - 기다릴 이유가 없는 편집(칸을 벗어날 때 한 번 오는 저장)이
  // `firePendingPromptSend` 로 **같은 일을 지금** 시킨다. 보내는 규칙을 두 벌로 만들지 않는다.
  promptSendFire = () => {
    // 세션이 입력창을 가졌으면 **세션으로** 보낸다. 안 그러면 (a) 가상 문장이
    // 사용자의 진짜 프롬프트로 저장되거나 (b) 화면만 바뀌어 **유료 생성이 화면과
    // 달라진다**(Codex 리뷰 2026-08-29 HIGH 2).
    if (routePromptToOwner(promptEdit.value)) return;
    if (ws && ws.readyState === WebSocket.OPEN) {
      const sentPrompt = promptTextForSave();
      ws.send(JSON.stringify({
        type: 'set_prompt',
        // Interactive 가 켜져 있으면 입력창은 **블록이 조립한 표시값**이다. 그것을
        // 저장하면 켠 채로 종료했을 때 다음 실행에 그 값이 메인 프롬프트로 굳고
        // 사용자 원본이 사라진다(실측). 저장은 항상 원본으로 한다 — 생성은
        // 요청에 프롬프트를 직접 실어 보내므로 이 값에 의존하지 않는다.
        prompt: sentPrompt,
        negative_prompt: negEdit.value,
        // ⚠️ **네거티브 입력창을 직접 친 경우에만** 표시를 단다. 서버는 이때만
        // 네거티브를 선택된 프리셋에 반영한다. 이 함수는 메인 프롬프트 편집과
        // Interactive 블록 변경에서도 불리므로, 무조건 달면 화면에 떠 있던 남의
        // 네거티브가 프리셋에 굳는다(Codex 리뷰 2026-08-21).
        ...(_negativeUserDirty ? {origin: 'edit', negative_preset: _negativeDirtyPreset} : {}),
        // 메인 프롬프트의 표식은 **따로** 단다. `origin` 은 네거티브 전용이라
        // 겸용하면 한쪽 칸의 값이 다른 칸의 이름으로 프리셋에 들어간다.
        ...(_promptUserDirty ? {prompt_origin: 'edit', prompt_preset: _promptDirtyPreset} : {}),
      }));
      _lastSentPromptValue = sentPrompt;      // 표시값이 아니라 **보낸 값**
      _negativeUserDirty = false;             // 실제로 나갔을 때만 지운다
      _promptUserDirty = false;
    }
    promptSendTimer = null;
    _localPromptDirty = false;
  };
  promptSendTimer = setTimeout(promptSendFire, 500);
}

/** 걸려 있는 프롬프트 · 네거티브 디바운스를 **지금** 보낸다(걸린 것이 없으면 아무 일도 없다). */
function firePendingPromptSend() {
  if (!promptSendTimer || typeof promptSendFire !== 'function') return;
  clearTimeout(promptSendTimer);
  promptSendTimer = null;
  promptSendFire();
}

function applyPromptText(prompt) {
  if (promptSendTimer) {
    clearTimeout(promptSendTimer);
    promptSendTimer = null;
  }
  syncingPrompt = true;
  promptEdit.value = String(prompt || '');
  syncingPrompt = false;
  checkPendingLinkArtist();
  _localPromptDirty = false;
  // 남이 정해 준 프롬프트를 그대로 꽂는 자리다 - 사용자 편집 표식을 내린다.
  // 안 내리면 치던 중에 이 함수가 불렸을 때, 다음 프리셋 전환이 **이 값**을
  // 사용자가 친 것처럼 프리셋에 저장한다.
  _promptUserDirty = false;
  updatePromptHighlight();
  applyPromptHighlightState();
  updatePromptTokenEstimate();
  // 세션이 입력창을 가졌으면 **세션으로** 보낸다. 안 그러면 (a) 가상 문장이
  // 사용자의 진짜 프롬프트로 저장되거나 (b) 화면만 바뀌어 **유료 생성이 화면과
  // 달라진다**(Codex 리뷰 2026-08-29 HIGH 2).
  if (routePromptToOwner(promptEdit.value)) return;
  if (ws && ws.readyState === WebSocket.OPEN) {
    ws.send(JSON.stringify({
      type: 'set_prompt',
      prompt: promptTextForSave(),
      negative_prompt: negEdit.value,
    }));
  }
}

/** 모듈이 조립한 프롬프트를 메인 칸에 꽂는다.
 *
 *  `authored` = 사용자가 **버튼을 눌러 이걸 작업값으로 삼았다**(Studio 프레임 적용,
 *  아티스트 썸네일 적용, 캐릭터 뷰어 적용). 그러면 프리셋에도 따라가야 한다 - 안
 *  그러면 적용해 놓고 프리셋을 옮겼다 돌아왔을 때 사라진다(Codex 리뷰 2026-08-27).
 *  기본값은 false 라, 서버 값이 칸을 덮는 용도로 쓰는 쪽의 동작은 그대로다. */
function applyPromptFields(prompt, negative, {authored = false} = {}) {
  if (promptSendTimer) {
    clearTimeout(promptSendTimer);
    promptSendTimer = null;
  }
  syncingPrompt = true;
  promptEdit.value = String(prompt || '');
  negEdit.value = String(negative || '');
  syncNegativeMirror();
  syncingPrompt = false;
  _localPromptDirty = false;
  // 서버 값이 네거티브를 덮었다 - 사용자가 치던 것은 더 이상 화면에 없으므로
  // 표시도 내린다(안 내리면 남의 값이 사용자 편집인 척 프리셋에 들어간다).
  _negativeUserDirty = false;
  _promptUserDirty = authored;
  if (authored) _promptDirtyPreset = _currentPresetStamp();
  deferredPromptSync = null;
  updatePromptHighlight();
  applyPromptHighlightState();
  updatePromptTokenEstimate();
  updateNegativeTokenEstimate();
  // 세션이 입력창을 가졌으면 **세션으로** 보낸다. 안 그러면 (a) 가상 문장이
  // 사용자의 진짜 프롬프트로 저장되거나 (b) 화면만 바뀌어 **유료 생성이 화면과
  // 달라진다**(Codex 리뷰 2026-08-29 HIGH 2).
  if (routePromptToOwner(promptEdit.value)) return;
  if (ws && ws.readyState === WebSocket.OPEN) {
    ws.send(JSON.stringify({
      type: 'set_prompt',
      prompt: promptEdit.value,
      negative_prompt: negEdit.value,
    }));
  }
}

// ---- Prompt syntax highlight (main prompt only) ----
let currentMode = '';
let viewpointControl = null;   // 구도 / 시점 제어 창(openViewpointControlTool) - 모드가 바뀌면 다시 그린다
function updatePromptHighlight() {
  // 가변 프롬프트 판 - 칸이 판이 설명하던 글이 아니게 됐으면 닫는다(Codex 리뷰 12-07: applyPromptText 등은 input 을 안 쏜다)
  variablePromptStrip?.check(promptEdit.value);
  if (promptHighlighter) promptHighlighter.update();
}
function syncPromptHighlight() { if (promptHighlighter) promptHighlighter.syncScroll(); }
function applyPromptHighlightState() { if (promptHighlighter) promptHighlighter.applyState(); }

function setNaiHighlightMode(mode) {
  currentMode = mode;
  if (promptHighlighter) promptHighlighter.setMode(mode);
  // 구도 / 시점 제어 창의 글 칸은 모드마다 가중치 문법이 다르다(NAI `w::tag ::` · 그 밖 `(tag:w)`).
  if (viewpointControl) viewpointControl.refresh();
  extraPromptHighlighters.forEach(extra => extra.setMode(mode));
  // 모드가 바뀌면 빠른 패널도 따라 나타나고 사라진다(슬롯은 모드마다 따로다).
  syncCharacterQuickPanelVisibility();
}

/** 메인 프롬프트가 아닌 칸에 **같은** 강조를 붙인다(리모컨의 PE 빠른 수정).
 *
 *  같은 코드·같은 색이라야 '메인과 동일' 이 시간이 지나도 참으로 남는다(사용자 지정).
 *  ⚠️ `namePrefix` 를 인스턴스마다 달리 준다 - `CSS.highlights` 의 이름은 문서 전역이라
 *     겹치면 나중 것이 앞의 색을 통째로 덮는다.
 *  @returns {Promise<object|null>} 강조 손잡이 + `detach()`
 */
// `palette` = 'main'(메인 프롬프트 색 규칙) | 'pe'(PE 의 Prefix · Postfix - promptHighlighter.mjs 의 palette 참조).
async function attachPromptHighlight(textarea, overlay, {palette = 'main'} = {}) {
  await promptHighlighterReady;
  if (!createPromptHighlighterFn || !textarea || !overlay) return null;
  extraPromptHighlightSeq += 1;
  const instance = createPromptHighlighterFn({
    document,
    promptEdit: textarea,
    highlight: overlay,
    escHtml,
    namePrefix: `naia-phx${extraPromptHighlightSeq}-`,
    getTagFilterState: tag => (quickFilter ? quickFilter.findTag(tag) : null),
    palette,
  });
  extraPromptHighlighters.add(instance);
  instance.setMode(currentMode || modeSelect.value || 'NAI');
  if (promptHighlightIndexData) instance.setTagClassificationIndex(promptHighlightIndexData);
  else schedulePromptHighlightIndexLoad();
  return {
    ...instance,
    detach() {
      extraPromptHighlighters.delete(instance);
      instance.destroy();
    },
  };
}

// ---- Right panel top-level tabs ----

const DETACHED_MODULE_GEOMETRY = {
  prompt_engineering: {width: 640, height: 860},
  event_stream: {width: 520, height: 640},
  character: {width: 760, height: 860},
  conditional_prompt: {width: 1560, height: 900},
  wildcard: {width: 680, height: 780},
  instant_wildcard: {width: 680, height: 780},
  chunk: {width: 620, height: 700},
  search: {width: 680, height: 760},
  auto_save: {width: 620, height: 680},
  save_directory: {width: 620, height: 680},
  automation: {width: 760, height: 760},
  character_reference: {width: 900, height: 780},
  vibe_transfer: {width: 900, height: 780},
  img2img: {width: 1080, height: 860},
  e621_event: {width: 1120, height: 820},
};
const DEFAULT_DETACHED_MODULE_GEOMETRY = {width: 720, height: 760};
const DETACHED_METADATA_GEOMETRY = {width: 1040, height: 820};

function detachedWindowFeatures({width, height}, {scrollbars = 'no'} = {}) {
  return `popup=yes,width=${width},height=${height},resizable=yes,scrollbars=${scrollbars}`;
}

function getDetachedModuleGeometry(moduleId) {
  return DETACHED_MODULE_GEOMETRY[moduleId] || DEFAULT_DETACHED_MODULE_GEOMETRY;
}

/** [Artists] 탭 단추 전용 문(사용자 지정 2026-09-19).
 *
 *  리모컨이 없거나 접혀 있으면 **리모컨부터** 세우고 탭으로는 가지 않는다 - 조각이
 *  전부 리모컨으로 옮겨 간 뒤로, 탭은 데이터를 관리하는 화면이지 작가를 보는 곳이
 *  아니다. 판단은 탭 쪽이 한다(리모컨 상태를 아는 쪽이 거기다).
 */
/** [Characters] 탭 단추 전용 문(사용자 결정 2026-10-22: Artist 탭처럼).
 *  창이 없거나 접혀 있으면 **떠 있는 Characters 창부터** 세우고 탭으로는 가지 않는다. 창이 펴져 있을 때 다시 누르면 탭으로
 *  (옛 화면 - 상세 · 연속 생성). Find(퀵 패널)는 따로다 - 다만 슬롯 · 풀 · 생성은 Find 의 손잡이를 같이 쓴다. */
let characterWindow = null;
let characterWindowReady = null;
// 퀵 패널 모듈이 아직 안 왔을 때 Characters 창의 단추가 조용히 사라지지 않게 - 도착을 기다렸다가 같은 손잡이를 부른다.
const characterActionsWhenReady = new Proxy({}, {
  get: (_target, name) => async (...args) => {
    await characterQuickPanelReady;
    const fn = characterQuickPanel?.characterActions?.[name];
    if (typeof fn !== 'function') { showToast('캐릭터 패널을 아직 불러오지 못했습니다.', 'error'); return null; }
    return fn(...args);
  },
});
// Characters 창의 손잡이 = 퀵 패널 손잡이 + 가상 슬롯 [생성](생성 설정 창).
const characterWindowActions = new Proxy({}, {
  get: (_target, name) => {
    if (name === 'generateVirtual') {
      return async (group, character, variant = '') => (await ensureCharacterGenSettings())?.generateFor(group, character, variant);
    }
    if (name === 'mountGenOptions') {
      return async container => (await ensureCharacterGenSettings())?.mountInto(container);
    }
    if (name === 'cancelGenOptions') return () => characterGenSettings?.cancelMount?.();
    return (characterQuickPanel?.characterActions || characterActionsWhenReady)[name];
  },
});
function ensureCharacterWindow() {
  if (!characterWindowReady) {
    characterWindowReady = import('./js/features/characterWindow.mjs?v=20261229-signature')
      .then(({createCharacterWindow}) => {
        characterWindow = createCharacterWindow({
          document, window, escHtml, showToast,
          storage: localStorage,
          getActions: () => characterWindowActions,
          openExternalUrl: openUrlInSystemBrowser,
          openCharacterPage: (group, character) => {
            switchRightTab('characters');
            void characterViewerReady.then(() => characterViewerControl?.openCharacter?.(group, character));
          },
        });
        return characterWindow;
      })
      .catch(error => {
        characterWindowReady = null;
        console.error('Failed to initialize character window module', error);
        return null;
      });
  }
  return characterWindowReady;
}
function requestCharactersTab() {
  // 모듈이 아직이면 불러서 창을 세운다(탭으로는 가지 않는다 - 첫 누름).
  if (!characterWindow) { void ensureCharacterWindow().then(win => win?.open()); return; }
  if (!characterWindow.requestTab()) return;
  switchRightTab('characters');
}

// Thumb 창(사용자 결정 2026-10-26) - [Thumb] 탭은 창을 띄우거나 앞으로 가져오기만 한다. 옛 Thumb 탭 화면으로는 가지 않는다
// (Bench 모드는 만들지 않기로 했다 - 옛 탭의 마크업 · thumbTab.mjs 는 지우지 않고 둔다).
let thumbWindow = null;
let thumbWindowReady = null;
function ensureThumbWindow() {
  if (!thumbWindowReady) {
    thumbWindowReady = import('./js/features/thumbWindow.mjs?v=20261121-rv1')
      .then(({createThumbWindow}) => {
        thumbWindow = createThumbWindow({document, window, escHtml, showToast});
        return thumbWindow;
      })
      .catch(error => {
        thumbWindowReady = null;
        console.error('Failed to initialize thumb window module', error);
        return null;
      });
  }
  return thumbWindowReady;
}
function requestThumbTab() {
  void ensureThumbWindow().then(win => win?.open());
}

function requestArtistsTab() {
  if (artistThumbControl && typeof artistThumbControl.requestArtistsTab === 'function') {
    if (!artistThumbControl.requestArtistsTab()) return;
  }
  switchRightTab('artists');
}

function switchRightTab(tabName, options = {}) {
  // 모바일(<768px): 우측 탭 스트립을 숨기고 항상 Result 고정 — 다른 탭으로
  // 전환되면 되돌아올 UI가 없다. (탭 기능은 리모트 패널로 대체 예정)
  // 분리 창(detached metadata/module)은 pngInfo 전환에 의존하므로 예외.
  if (!isDetachedShell && typeof isPC !== 'undefined' && !isPC.matches && tabName !== 'result') {
    tabName = 'result';
  }
  const activeTab = rightTabs ? rightTabs.switchTo(tabName) : tabName;
  if (activeTab === 'settings') requestModuleState('extensions'); // 진입 시 재발견(새 설치 즉시 반영)
  if (tabName === 'pngInfo' && metadataViewer && !options.skipMetadataRefresh) metadataViewer.refresh();
  if (activeTab === 'thumb' && thumbTabControl) thumbTabControl.load();
  if (artistThumbControl && typeof artistThumbControl.setActive === 'function') {
    artistThumbControl.setActive(activeTab === 'artists');
  }
  if (activeTab === 'artists' && artistThumbControl) artistThumbControl.load();
  if (characterViewerControl && typeof characterViewerControl.setActive === 'function') {
    characterViewerControl.setActive(activeTab === 'characters');
  }
  if (activeTab === 'characters' && characterViewerControl) characterViewerControl.load();
  if (characterAssetControl && typeof characterAssetControl.setActive === 'function') {
    characterAssetControl.setActive(activeTab === 'charAssets');
  }
  if (activeTab === 'charAssets' && characterAssetControl) characterAssetControl.load();
  if (danbooruTabControl && typeof danbooruTabControl.setActive === 'function') {
    danbooruTabControl.setActive(activeTab === 'danbooru');
  }
  // 캐릭터 퀵 패널은 Result 위에만 얹힌다 - 탭이 바뀌면 즉시 물러나야 한다.
  syncCharacterQuickPanelVisibility();
  // Assets 신 사양(V5)의 덮개도 탭을 따라 오르내린다 - Assets 를 떠나면 걷힌다.
  syncAssetsV5Mode(activeTab);
  // Presets 벤치 덮개도 같다 - Presets 탭에서만 왼쪽 프롬프트 열을 덮는다.
  syncPresetBenchMode(activeTab);
  return activeTab;
}

function buildDetachedUrl(kind, params = {}) {
  const url = new URL(location.href);
  url.searchParams.set('detached', kind);
  url.searchParams.delete('module');
  url.searchParams.delete('metadata_path');
  url.searchParams.delete('path');
  url.searchParams.delete('source');
  url.searchParams.delete('standalone');
  Object.entries(params).forEach(([key, value]) => {
    if (value !== undefined && value !== null && value !== '') {
      url.searchParams.set(key, String(value));
    }
  });
  return url.toString();
}

function openDetachedWindow(url, name, features) {
  const popup = window.open(url, name, features);
  if (!popup) {
    showToast('Popup blocked by browser', 'error');
    return null;
  }
  popup.focus?.();
  return popup;
}

function openDetachedModule(moduleId, options = {}) {
  if (!moduleId) return null;
  const snapshotToken = options.skipSnapshot ? '' : saveDetachedModuleSnapshot(moduleId);
  const params = {module: moduleId};
  if (snapshotToken) params.snapshot = snapshotToken;
  if (options.standalone) params.standalone = '1';
  return openDetachedWindow(
    buildDetachedUrl('module', params),
    options.windowName || `naia-module-${moduleId}-${Date.now()}`,
    detachedWindowFeatures(getDetachedModuleGeometry(moduleId))
  );
}

function openImg2ImgSessionSurface() {
  openModule('img2img', {forceOpen: true});
  return true;
}

function detachCurrentModule() {
  if (!currentModuleId) {
    showToast('No module is open', 'error');
    return;
  }
  if (isDetachedModule) {
    attachCurrentModule();
    return;
  }
  flushCurrentModuleEditsForDetach();
  const popup = openDetachedModule(currentModuleId);
  if (popup) closeModule();
}

function flushCurrentModuleEditsForDetach() {
  if (currentModuleId === 'prompt_engineering') {
    flushPromptEngineeringEdits();
  } else if (currentModuleId === 'character') {
    flushCharacterEdits();
  } else {
    flushPendingModuleEdit(currentModuleId);
  }
}

function saveDetachedModuleSnapshot(moduleId) {
  const state = collectModuleSnapshotState(moduleId);
  if (!state) return '';
  const token = `${Date.now()}-${Math.random().toString(36).slice(2)}`;
  try {
    localStorage.setItem(
      DETACHED_MODULE_SNAPSHOT_PREFIX + token,
      JSON.stringify({moduleId, state, createdAt: Date.now()}),
    );
    return token;
  } catch (error) {
    console.warn('Failed to save detached module snapshot', error);
    return '';
  }
}

function cloneModuleState(state) {
  if (!state) return null;
  try {
    return typeof structuredClone === 'function'
      ? structuredClone(state)
      : JSON.parse(JSON.stringify(state));
  } catch (_) {
    try { return JSON.parse(JSON.stringify(state)); } catch (error) {
      console.warn('Failed to clone module state snapshot', error);
      return null;
    }
  }
}

function collectModuleSnapshotState(moduleId) {
  const state = cloneModuleState(moduleStateCache.get(moduleId));
  if (!state) return null;

  if (moduleId === 'prompt_engineering') {
    const pre = document.getElementById('modPrePrompt');
    const post = document.getElementById('modPostPrompt');
    const autoHide = document.getElementById('modAutoHide');
    if (pre) state.pre_prompt = pre.value;
    if (post) state.post_prompt = post.value;
    if (autoHide) state.auto_hide = autoHide.value;
  } else if (moduleId === 'character' && Array.isArray(state.characters)) {
    document.querySelectorAll('[data-char-index]').forEach(block => {
      const idx = Number(block.dataset.charIndex);
      const character = state.characters[idx];
      if (!character) return;
      const prompt = block.querySelector('.mod-char-prompt');
      const uc = block.querySelector('.mod-char-uc');
      if (prompt) character.prompt = prompt.value;
      if (uc) character.uc = uc.value;
    });
  } else if (moduleId === 'conditional_prompt') {
    if (conditionalPromptPanel && typeof conditionalPromptPanel.collectState === 'function') {
      return conditionalPromptPanel.collectState(state);
    }
    const mode = document.getElementById('condEditorMode');
    const rules = document.getElementById('condRulesInput');
    if (mode) state.editor_mode = mode.value === 'v2' ? 'v2' : 'legacy';
    if (rules) {
      const key = rules.dataset.condRuleKey || 'rules';
      state[key] = rules.value;
      if ((state.editor_mode || '') === 'v2') {
        state.rules_v2 = rules.value;
      } else {
        state.rules_legacy = rules.value;
      }
      state.rules = rules.value;
      state.active_rules = rules.value;
    }
    const maxPasses = document.getElementById('condMaxPasses');
    const stopOnMatch = document.getElementById('condStopOnMatch');
    if (maxPasses || stopOnMatch) {
      const currentOptions = state.engine_options && typeof state.engine_options === 'object'
        ? state.engine_options
        : {};
      state.engine_options = {
        max_passes: maxPasses ? Math.max(1, Math.round(Number(maxPasses.value) || 1)) : (currentOptions.max_passes || 1),
        stop_on_match: stopOnMatch ? !!stopOnMatch.checked : !!currentOptions.stop_on_match,
      };
    }
  } else if (moduleId === 'img2img') {
    const mainPrompt = document.getElementById('img2imgMainPrompt');
    const negativePrompt = document.getElementById('img2imgNegativePrompt');
    if (mainPrompt) state.main_prompt = mainPrompt.value;
    if (negativePrompt) state.negative_prompt = negativePrompt.value;
    if (Array.isArray(state.characters)) {
      document.querySelectorAll('[data-img2img-char-index]').forEach(block => {
        const idx = Number(block.dataset.img2imgCharIndex);
        const character = state.characters[idx];
        if (!character) return;
        const prompt = block.querySelector('.mod-char-prompt');
        const uc = block.querySelector('.mod-char-uc');
        const active = block.querySelector('input[type="checkbox"]');
        if (prompt) character.prompt = prompt.value;
        if (uc) character.uc = uc.value;
        if (active) character.active = !!active.checked;
      });
    }
  }

  return state;
}

function takeDetachedModuleSnapshot(moduleId) {
  if (!detachedSnapshotToken) return null;
  const key = DETACHED_MODULE_SNAPSHOT_PREFIX + detachedSnapshotToken;
  try {
    const raw = localStorage.getItem(key);
    localStorage.removeItem(key);
    if (!raw) return null;
    const payload = JSON.parse(raw);
    if (!payload || payload.moduleId !== moduleId || !payload.state) return null;
    return payload.state;
  } catch (error) {
    console.warn('Failed to read detached module snapshot', error);
    return null;
  }
}

function currentModuleTransferState(moduleId) {
  if (currentModuleId === moduleId) {
    flushCurrentModuleEditsForDetach();
  } else {
    flushPendingModuleEdit(moduleId);
  }
  const state = collectModuleSnapshotState(moduleId) || moduleStateCache.get(moduleId) || null;
  if (state && state.module_id === moduleId) moduleStateCache.set(moduleId, state);
  return state;
}

function postAttachModuleRequest(moduleId, options = {}) {
  if (!window.opener || window.opener.closed) return false;
  window.opener.postMessage({
    type: 'naia_attach_module',
    moduleId,
    state: currentModuleTransferState(moduleId),
  }, window.location.origin);
  if (options.markPosted !== false) detachedAttachPosted = true;
  return true;
}

function attachCurrentModule() {
  const moduleId = currentModuleId || detachedModuleId;
  if (!moduleId) {
    showToast('No module is open', 'error');
    return;
  }
  if (!postAttachModuleRequest(moduleId)) {
    showToast('Main window is unavailable', 'error');
    return;
  }
  window.close();
}

function handleDetachedMessage(event) {
  if (event.origin !== window.location.origin) return;
  const data = event.data || {};
  // 분리된 메타데이터 창의 'Vibe Transfer 복원' 위임 → 메인 창에서 실제 복원 수행(메인 VT 갱신).
  // 메인 창은 isDetachedShell=false 라 applyMetadataVibeTransfer 가 로컬 경로(forceOpen+복원)로 동작.
  if (data.type === 'naia_restore_vibe' && data.vibeTransfer) {
    applyMetadataVibeTransfer({ vibeTransfer: data.vibeTransfer });
    window.focus?.();
    return;
  }
  // 분리된 메타데이터 창의 '캐릭터 일괄 적용' 위임 → 메인이 대화상자·모드 검사·전송을
  // 모두 맡는다. 분리창이 직접 보내면 백엔드 상태는 바뀌지만 `module_state` 응답이
  // 그 소켓으로만 가서 **메인의 캐릭터 패널이 옛 값을 그대로 보여준다**(Codex 리뷰).
  if (data.type === 'naia_apply_characters' && Array.isArray(data.characters)) {
    applyMetadataCharacters({
      characters: data.characters,
      charactersUc: Array.isArray(data.charactersUc) ? data.charactersUc : [],
      params: data.params || {},
    }, {withSettings: Boolean(data.withSettings)});
    window.focus?.();
    return;
  }
  if (data.type !== 'naia_attach_module' || !data.moduleId) return;
  const moduleId = String(data.moduleId);
  const transferredState = (data.state && data.state.module_id === moduleId) ? data.state : null;
  if (!(currentModuleId === moduleId && modulePopup.classList.contains('open'))) {
    openModule(moduleId, {
      initialState: transferredState,
      skipStateRequest: !!transferredState,
      guardInitialState: !!transferredState,
    });
  } else if (transferredState) {
    moduleStateCache.set(moduleId, transferredState);
    renderModuleState(transferredState);
    guardTransferredModuleState(moduleId);
  }
  window.focus?.();
}

function handleDetachedBeforeUnload() {
  if (!isDetachedModule || detachedAttachPosted || detachedStandalone) return;
  const moduleId = currentModuleId || detachedModuleId;
  if (moduleId) postAttachModuleRequest(moduleId, {markPosted: true});
}

window.addEventListener('message', handleDetachedMessage);
window.addEventListener('beforeunload', handleDetachedBeforeUnload);

function guardTransferredModuleState(moduleId, delayMs = 900) {
  if (!moduleId) return;
  if (transferredModuleStateGuard.timer) {
    clearTimeout(transferredModuleStateGuard.timer);
    transferredModuleStateGuard.timer = null;
  }
  transferredModuleStateGuard.moduleId = moduleId;
  transferredModuleStateGuard.until = Date.now() + delayMs;
  transferredModuleStateGuard.timer = setTimeout(() => {
    if (currentModuleId === moduleId || isWindowModuleOpen(moduleId)) requestModuleState(moduleId);
    if (transferredModuleStateGuard.moduleId === moduleId) {
      transferredModuleStateGuard = {moduleId: '', until: 0, timer: null};
    }
  }, delayMs);
}

function isModuleStateGuarded(moduleId) {
  return !!moduleId
    && transferredModuleStateGuard.moduleId === moduleId
    && Date.now() < transferredModuleStateGuard.until;
}

function openMetadataDetachedFromContext(context = {}) {
  const path = context.path || '';
  const source = context.source || '';
  const params = path
    ? {metadata_path: path}
    : {source: source === 'current' ? 'current' : 'current'};
  return openDetachedWindow(
    buildDetachedUrl('metadata', params),
    `naia-metadata-${Date.now()}`,
    detachedWindowFeatures(DETACHED_METADATA_GEOMETRY, {scrollbars: 'yes'})
  );
}

function detachMetadataViewer() {
  const source = metadataViewer?.getCurrentSource?.() || {};
  if (source.kind === 'saved' && source.path) {
    openMetadataDetachedFromContext({path: source.path, source: 'saved'});
    return;
  }
  if (source.kind === 'current') {
    openMetadataDetachedFromContext({source: 'current'});
    return;
  }
  showToast('Only saved/current result metadata can be detached', 'error');
}

function initializeDetachedShell() {
  if (!isDetachedShell) return;
  if (isDetachedModule) {
    document.title = `NAIA Module - ${detachedModuleId || 'Detached'}`;
    if (detachedModuleId) {
      const snapshot = takeDetachedModuleSnapshot(detachedModuleId);
      openModule(detachedModuleId, {
        initialState: snapshot,
        skipStateRequest: !!snapshot,
        guardInitialState: !!snapshot,
      });
    }
    return;
  }
  if (isDetachedMetadata) {
    document.title = 'NAIA Metadata';
    switchRightTab('pngInfo', {skipMetadataRefresh: true});
    if (detachedMetadataPath) {
      metadataViewer?.loadSaved(detachedMetadataPath, {silent: false});
    } else if (detachedMetadataSource === 'current' || !detachedMetadataSource) {
      metadataViewer?.loadCurrent({silent: false});
    } else {
      showToast('Unsupported detached metadata source', 'error');
    }
  }
}

// ---- Result history (Desktop History mirror) ----
function initViewer() { if (resultHistory) resultHistory.initViewer(); }
function onViewerNewImage(message) {
  // 비운 뒤에 늦게 온 이전 세대 알림이면 레일이 false 를 준다 - History 창도 받지 않는다.
  const acceptedNew = resultHistory ? resultHistory.onNewImage(message) : true;
  if (outputSearchWindow && acceptedNew !== false) outputSearchWindow.sessionEvent('new', message);
  // 방금 생성한 조합에 썸네일이 붙었을 수 있다 — 목록이 열려 있을 때만 다시 읽는다.
  if (interactiveAssetsPanel) interactiveAssetsPanel.refresh();
  // 씬 카드도 방금 썸네일이 붙었을 수 있다 - 열려 있을 때만 다시 읽는다.
  if (interactiveScenePanel) interactiveScenePanel.refresh();
  scheduleResultUnsavedActionRefresh(180);
}
function onViewerHistoryRemoved(message) {
  // current 프리뷰로 표시 중이던 항목이 제거되면(다른 클라이언트 삭제/오버플로우 퇴출 포함)
  // 프리뷰·풀사이즈 버퍼까지 정리한다. (resultHistory.onRemoved는 source==='saved'만 정리)
  const removedPath = String(message?.rel_path || '');
  if (removedPath && preview?.dataset?.source === 'current' && preview?.dataset?.path === removedPath) {
    preview.removeAttribute('src');
    preview.classList.remove('show');
    preview.dataset.path = '';
    emptyMsg.style.display = '';
    if (resultInfoContent) resultInfoContent.innerHTML = '<span class="result-info-empty">No history item selected</span>';
    if (resultEnhance) resultEnhance.clearCurrentMeta();
    releaseLatestResultBuffers();
  }
  // 스트리밍 중간 그림 **밑에** 있던 그림이 지워졌다 - 생성이 실패해도 지운 그림을 되살리지 않는다.
  // 위 분기와 같은 정리를 한다: 최신 결과였다면 그 버퍼도 걷어 [Inpaint] 가 다른 그림으로 새지 않게(Codex 재리뷰 4차 2026-12-16).
  if (removedPath && naiPreviewRestore && naiPreviewRestore.path === removedPath) {
    if (naiPreviewRestore.source === 'current') {
      if (resultEnhance) resultEnhance.clearCurrentMeta();
      releaseLatestResultBuffers();
    }
    naiPreviewRestore = {src: null, source: '', path: '', shown: false};
    if (resultInfoContent) resultInfoContent.innerHTML = '<span class="result-info-empty">No history item selected</span>';
  }
  if (resultHistory) resultHistory.onRemoved(message);
  if (outputSearchWindow) outputSearchWindow.sessionEvent('removed', message);
  // 캐릭터 에셋 벤치 후보는 history_id로 저장한다 - 퇴출되면 만료 표시.
  if (characterAssetControl && typeof characterAssetControl.handleHistoryRemoved === 'function') {
    characterAssetControl.handleHistoryRemoved(message);
  }
  scheduleResultUnsavedActionRefresh(80);
}
function onViewerHistoryCleared(message) {
  // 낡은 세대의 알림이면 컨트롤러가 false 를 준다 — 그때는 현재 결과를 건드리면 안 된다
  // (이미 그 뒤에 도착한 정상 이미지의 blob/메타를 날려 버린다).
  if (!resultHistory || !resultHistory.onCleared(message)) return;
  if (outputSearchWindow) outputSearchWindow.sessionEvent('cleared', message);
  // 서버의 current asset 이 사라졌으므로 object URL/blob/meta 도 함께 놓는다
  // (삭제 경로와 같은 정리 — 안 하면 지운 결과가 메모리에 남는다).
  releaseLatestResultBuffers();
  // Enhance 는 자기 currentMeta 를 따로 들고 있다. 안 지우면 빈 화면에서 버튼이
  // 살아 있고, 누르면 이미 사라진 결과를 조회해 실패한다(단일 삭제 경로와 동일 처리).
  if (resultEnhance) resultEnhance.clearCurrentMeta();
  renderResultUnsavedActions(null);
}
function jumpToLatestViewerImage() { if (resultHistory) resultHistory.jumpToLatest(); }
// 히스토리 칸 머리의 ↗ = History 창(11-22). 옛 히스토리 브라우저 팝업을 Output Search 와 합쳤다 - 진입로는 이것 하나다.
function openViewerPopup() { openOutputSearch('session'); }
// History 창 - [이번 세션 | 전체] 범위로 그림을 태그로 찾는 떠 있는 창. 처음 누를 때 불러온다.
// 본문은 외부 브라우저 화면(output-search.html)과 같은 js/features/outputSearch.mjs 다.
let outputSearchWindow = null;
let outputSearchLoading = null;
function openOutputSearch(scope = 'session') {
  if (outputSearchWindow) { outputSearchWindow.toggle(scope); return; }
  if (outputSearchLoading) return;
  // 이번 세션의 손(삭제 · 저장 · 메인에 띄우기 · 바인딩)은 히스토리 컨트롤러가 쥔다 - 그것이 뜬 뒤에 만든다.
  outputSearchLoading = Promise.all([import('./js/features/outputSearchWindow.mjs?v=20261223-train'), resultHistoryReady])
    .then(([{createOutputSearchWindow}]) => {
      outputSearchWindow = createOutputSearchWindow({
        document, window, showToast,
        confirmDialog: (message, options) => showConfirmDialog(message, options),
        // 메타데이터 뷰어의 [프롬프트/네거티브 적용] 과 같은 길 - 세션이 입력창을 가졌으면 세션으로 간다.
        applyPrompt: payload => applyMetadataPrompt(payload),
        // 그림에서 불러오기(11-23) - 우클릭 메뉴와 같은 모드 문. [프롬프트 넣기] 도 이 길로 간다.
        loadImage: (ref, kind, options) => loadFromImage(ref, kind, options),
        loadState: ref => imageLoadState(ref),
        showMetadata: ref => showImageMetadataInTab(ref),
        openExternalUrl: openUrlInSystemBrowser,
        session: resultHistory ? resultHistory.sessionActions : null,
      });
      outputSearchWindow.open(scope);
      syncLoraTrainSender();
    })
    .catch(error => {
      console.error('Failed to open Output Search', error);
      showToast('Output Search 를 열지 못했습니다.', 'error');
    })
    .finally(() => { outputSearchLoading = null; });
}
function viewerThumbClick(relPath) { if (resultHistory) resultHistory.thumbClick(relPath); }
function navViewer(direction) { if (resultHistory) resultHistory.navViewer(direction); }
function hideViewerNav() { if (resultHistory) resultHistory.hideNav(); }
function openResultFolder() { if (resultHistory) resultHistory.openFolder(); }
function requestResultEnhance() { if (resultEnhance) resultEnhance.request(); }
function refreshMetadataViewer() { if (metadataViewer) metadataViewer.refresh(); }

// ── 그림에서 불러오기 · 모드 문(11-23) ─────────────────────────────────────────
// 우클릭 '불러오기' 묶음 · History 창이 함께 쓴다. 메타를 받아 **모드 문**을 본 뒤 메타데이터 뷰어 단추와
// 같은 함수로 넣는다. 다른 모드 · 모드 불명 그림은 막는다(사용자 지정 11-23 - ANIMA 와 외부 ComfyUI 도 다른 모드).
let generationModeGate = null;
const generationModeGateReady = import('./js/features/generationModeGate.mjs?v=20261123-loadgate')
  .then(mod => { generationModeGate = mod; return mod; });
// 지금 모드 - ANIMA 는 COMFYUI + 관리형 엔진이다(셀렉트 값은 둘 다 COMFYUI).
function currentGenerationMode() {
  const mode = String(currentMode || modeSelect?.value || '').toUpperCase();
  return mode === 'COMFYUI' && isAnimaManagedMode() ? 'ANIMA' : mode;
}
function imageRefFromContext(context = {}) {
  const path = context.path || '';
  let metadataUrl = context.metadataUrl
    || (path ? `/api/viewer/meta?path=${encodeURIComponent(path)}&full=1`
      : (context.source === 'current' ? '/api/result/metadata' : ''));
  // 자산 정보가 주는 메타 주소는 요약판이다(설정 · 캐릭터가 빠진다) - 메타데이터 탭처럼 전체판을 읽는다.
  if (/^\/api\/history\/meta\/[^?]+$/.test(metadataUrl)) metadataUrl += '?full=1';
  else if (metadataUrl.startsWith('/api/viewer/meta') && !/[?&]full=/.test(metadataUrl)) {
    metadataUrl += (metadataUrl.includes('?') ? '&' : '?') + 'full=1';
  }
  return {metadataUrl, label: context.label || path || '', imageUrl: context.imageSrc || ''};
}
// 메뉴를 열 때 받은 메타를 누를 때 다시 쓴다 - 같은 그림을 두 번 받지 않게 잠깐만 쥔다.
// 히스토리 id 주소만 쥔다 - '/api/result/metadata' 는 새 그림이 오면, 색인 행 주소는 색인 압축 때, 파일 경로 주소는
// 파일을 갈아 끼우면 가리키는 것이 바뀐다(Codex 리뷰 2차 M9).
const imageMetaCache = new Map();
function fetchImageMeta(url) {
  const cacheable = url.startsWith('/api/history/meta/');
  const hit = cacheable ? imageMetaCache.get(url) : null;
  if (hit && Date.now() - hit.at < 15000) return hit.promise;
  const promise = fetch(url).then(async response => {
    if (!response.ok) {
      let message = `메타데이터를 읽지 못했습니다 (HTTP ${response.status})`;
      try {
        const body = await response.json();
        if (body?.error || body?.detail) message = String(body.error || body.detail);
      } catch (_) { /* 본문 없음 */ }
      throw new Error(message);
    }
    return response.json();
  });
  if (cacheable) {
    imageMetaCache.set(url, {at: Date.now(), promise});
    promise.catch(() => imageMetaCache.delete(url));
    if (imageMetaCache.size > 24) imageMetaCache.delete(imageMetaCache.keys().next().value);
  }
  return promise;
}
const METADATA_SETTING_KEYS = ['resolution', 'steps', 'cfg_scale', 'cfg_rescale', 'rescale_cfg', 'seed',
  'sampler', 'scheduler', 'model',
  'enable_hr', 'hr_scale', 'hr_upscaler', 'denoising_strength', 'hires_steps', 'hr_cfg', 'sm', 'sm_dyn', 'VAR+'];
async function buildImageLoadPayload(ref) {
  if (!ref?.metadataUrl) throw new Error('불러올 메타데이터가 없습니다.');
  const [data, gate] = await Promise.all([fetchImageMeta(ref.metadataUrl), generationModeGateReady]);
  await metadataViewerReady;
  if (!metadataViewer?.actionPayloadFor) throw new Error('메타데이터 뷰어가 준비되지 않았습니다.');
  const payload = metadataViewer.actionPayloadFor(data, {kind: 'url', url: ref.metadataUrl, label: ref.label, imageUrl: ref.imageUrl});
  // 설정은 옛 '생성 설정 복원' 이 읽던 값(WEBUI hires 등)을 함께 싣는다 - 뷰어 표는 그 칸을 안 가진다.
  const extra = resultImageActions?.buildMetadataActionPayload?.(data, {})?.params || {};
  payload.params = {...payload.params, ...extra};
  return {payload, block: gate.loadBlockReason(payload.generationMode, currentGenerationMode())};
}
function imageLoadHas(payload) {
  const characters = (payload.characters || []).some(character => String(character ?? '').trim());
  const params = payload.params || {};
  return {
    prompt: Boolean(payload.prompt || payload.negative),
    settings: METADATA_SETTING_KEYS.some(key => params[key] !== undefined && params[key] !== null && params[key] !== ''),
    characters,
    char_settings: characters,
    vibe: Boolean(payload.vibeTransfer?.reference_image_multiple?.length),
  };
}
async function imageLoadState(ref) {
  if (!ref?.metadataUrl) return null;
  const {payload, block} = await buildImageLoadPayload(ref);
  return {block, mode: payload.generationMode, has: imageLoadHas(payload)};
}
// `authored`: 사용자가 우클릭 '불러오기' 로 **골라서** 넣었다 - 옛 '프롬프트 불러오기'(onLoadPrompt)처럼 프리셋에도
// 반영한다. History 창의 [프롬프트 넣기] 는 예전처럼 반영하지 않는다(applyMetadataPrompt 그대로).
async function loadFromImage(ref, kind, {authored = false} = {}) {
  let built;
  try {
    built = await buildImageLoadPayload(ref);
  } catch (error) {
    showToast(error?.message || '메타데이터를 읽지 못했습니다.', 'error');
    return false;
  }
  // 누른 지금의 모드로 본 결과다(메뉴를 연 뒤 모드가 바뀌었어도).
  const {payload, block} = built;
  if (block) {
    showToast(block, 'error');
    return false;
  }
  switch (kind) {
    case 'prompt':
      if (!payload.prompt && !payload.negative) {
        showToast('이 그림에는 프롬프트가 없습니다.', 'error');
        return false;
      }
      // 세션 · Interactive · Draft 가 입력창을 가졌으면 칸의 글은 그쪽 것이다 - 표식 전송(promptTextForSave)은 칸이
      // 아니라 맡아 둔 원문을 보내므로 메타데이터 탭처럼 applyMetadataPrompt 만 쓴다(Codex 리뷰 3차 M11).
      const boxOwned = inpaintOwnsPromptBox() || promptBeforeInteractive !== null || Boolean(window.draftMode?.isActive?.());
      if (!authored || boxOwned) {
        applyMetadataPrompt(payload);
        return true;
      }
      // 칸만 채우고(표식은 내려간다) 표식을 다시 세워 **지금 한 번** 보낸다(Codex 리뷰 11-23 M11 · 2차).
      _metadataPromptSendHeld = true;
      try { applyMetadataPrompt(payload); } finally { _metadataPromptSendHeld = false; }
      if (payload.negative != null) markNegativeEdited();
      onPromptAuthoredEdit();
      firePendingPromptSend();
      return true;
    case 'settings':
      return applyMetadataSettings(payload) > 0;
    case 'characters':
      await applyMetadataCharacters(payload, {withSettings: false});
      return true;
    case 'char_settings':
      await applyMetadataCharacters(payload, {withSettings: true});
      return true;
    case 'vibe':
      applyMetadataVibeTransfer(payload);
      return true;
    default:
      return false;
  }
}
// History 창 전체 범위 그림의 메타를 우측 메타데이터 탭에 띄운다.
async function showImageMetadataInTab(ref) {
  await metadataViewerReady;
  if (!metadataViewer?.loadUrl || !ref?.metadataUrl) return false;
  switchRightTab('pngInfo', {skipMetadataRefresh: true});
  metadataViewer.loadUrl(ref.metadataUrl, ref.label, {imageUrl: ref.imageUrl});
  return true;
}

// 결과 화면의 [Upscale] — 우클릭 메뉴의 'NAI 2x 업스케일' 과 **같은 경로**다
// (`result_upscale` 커맨드). 자주 쓰는 것을 메뉴 두 단계 안쪽에 두지 않으려고
// Director 와 Enhance 사이에 버튼을 뒀다(사용자 지시 2026-08-21).
//
// 업스케일은 모델을 안 받는 별도 엔드포인트(`/ai/upscale`)라 V5 에서도 그냥 된다 -
// img2img 계열처럼 4.5 로 대체할 필요가 없다.
function requestResultUpscale() {
  // ⚠️ **`source:'current'` 는 "마지막 생성물" 이다.** 히스토리에서 예전 그림을
  //    보다가 눌러도 서버는 최신 항목을 집어 **엉뚱한 그림에 Anlas 를 쓴다**
  //    (Codex 리뷰 2026-08-27). Inpaint 는 이미 고쳤는데 Upscale 만 남아 있었다 -
  //    같은 표(`displayedImageContext`)를 쓴다.
  callResultImageAction('upscaleFromContext', displayedImageContext());
}

/** 지금 **보고 있는** 그림이 무엇인지 백엔드에 말해 주는 표. Director 와 같은 규약이다. */
function displayedImageContext() {
  const kind = String(preview?.dataset?.source || '');
  const path = String(preview?.dataset?.path || '');
  return {source: kind || 'current', path, label: path || 'Result Image'};
}

/** 지금 보고 있는 그림을 인페인트로 연다.
 *
 *  ⚠️ **바이트를 다시 올리지 않는다.** 예전에는 화면의 그림을 fetch 해서 POST 했는데,
 *     브라우저를 한 번 거치는 동안 그림이 **자기 메타데이터를 잃는다** - 그래서 V5
 *     가상 캐릭터가 늘 0명이었다(사용자 제보 2026-08-26). 백엔드는 결과 저장소에
 *     그 항목의 `generation_params` 를 그대로 갖고 있고, 거기에 캐릭터와 좌표가 들어
 *     있다(`_executed_characters` / `_executed_character_positions`).
 *  ⚠️ 그래서 우클릭 메뉴와 **같은 WS 경로**로 보낸다. 진입점이 하나면 갈라질 일도 없다 -
 *     Codex BLOCK 3 이 지적한 "두 경로" 를 여기서 끝낸다.
 */
// ── 인페인트 진입 옵션 (⚙ 미니 팝업, 사용자 지정 2026-08-29) ──────────────
// 기본은 **켜짐** = 기존 동작(늘 ~1MP 표준으로 채움). 끄면 원본 크기를 지킨다.
// ⚠️ 끄면 **1MP 를 넘을 수 있다**(사용자 지정 2026-08-29: 상한을 연다). 그 구간은
//    Anlas 가 나간다 - 그래서 기본은 켜짐이고, 끄는 것은 명시적 선택이다.
//    상한은 NAI 가 받는 최대(1472x1472)까지다.
const INPAINT_RESIZE_KEY = 'naia.inpaint.force1mp.v1';
function inpaintForce1mp() {
  try { return localStorage.getItem(INPAINT_RESIZE_KEY) !== '0'; } catch (_) { return true; }
}
function setInpaintForce1mp(on) {
  try { localStorage.setItem(INPAINT_RESIZE_KEY, on ? '1' : '0'); } catch (_) {}
  // 세션이 열려 있으면 **지금 것에도** 먹인다 - 백엔드가 원본 바이트에서 다시 만든다.
  if (virtualCharacterSession()) setModuleParam('img2img', 'resize_1mp', String(!!on));
}

// ── Inpaint 의 NAI 요청 옵션 (⚙ 팝업 · 사용자 지정 2026-12-02) ─────────────
// add original image [공홈 | NAIA] · 강도 100% 일 때 img2img [보냄 | 뺌] · color_correct.
// ⚠️ 값은 **서버가 쥔다**(core/nai_inpaint_request_options.py) - `options` 메시지로 받고 `set_option`
//    으로 바꾼다. 브라우저에 저장하지 않는다: 세션을 어느 길로 열든 · 어느 기기에서 보든 같은 값이 나간다.
//    (불린이 아닌 값이 있어 스위치 통로 `setOption` 을 안 쓰고 여기서 직접 보낸다.)
var inpaintRequestOptions = {
  inpaint_original_overlay: 'naia',
  inpaint_img2img_at_full: 'send',
  inpaint_color_correct: true,
};
var inpaintRequestServerOptions = Object.assign({}, inpaintRequestOptions);   // 서버가 마지막으로 알려 준 값
var inpaintRequestSettleTimer = 0;
function syncInpaintRequestOptions(m) {
  let changed = false;
  for (const key of Object.keys(inpaintRequestOptions)) {
    if (!(m && key in m)) continue;
    inpaintRequestServerOptions[key] = m[key];
    // 방금 누른 것이 가는 중이면 화면은 누른 값 그대로 둔다 - 앞선 클릭의 늦은 답이 화면을 되돌리면, 다시 누른
    // 같은 값이 '이미 그 값' 으로 버려진다(Codex 재리뷰 2026-12-02). 타이머가 서버 값으로 맞춘다.
    if (inpaintRequestSettleTimer) continue;
    if (inpaintRequestOptions[key] !== m[key]) {
      inpaintRequestOptions[key] = m[key];
      changed = true;
    }
  }
  if (changed) paintInpaintRequestOptions();
}
// 누르면 화면부터 바꾸고 서버에 보낸다. 서버는 받아들이면 `options` 를 다시 뿌린다 - 거절하면(검색 전환 중)
// 알림만 오므로, 잠시 뒤 **서버가 마지막으로 알려 준 값**으로 화면을 맞춘다(받아들였으면 같은 값이라 그대로다).
// 못 보냈으면 바꾸지 않는다 - 안 먹은 설정이 골라진 채 남지 않게(Codex 리뷰 2026-12-02).
function setInpaintRequestOption(key, value) {
  if (!(key in inpaintRequestOptions) || inpaintRequestOptions[key] === value) return;
  if (!ws || ws.readyState !== WebSocket.OPEN) {
    paintInpaintRequestOptions();      // 체크박스는 브라우저가 이미 뒤집었다 - 되돌린다
    showToast('서버에 연결되지 않아 옵션을 바꾸지 못했습니다', 'error');
    return;
  }
  inpaintRequestOptions[key] = value;
  paintInpaintRequestOptions();
  ws.send(JSON.stringify({type: 'set_option', key, value}));
  clearTimeout(inpaintRequestSettleTimer);
  inpaintRequestSettleTimer = setTimeout(() => {
    inpaintRequestSettleTimer = 0;
    Object.assign(inpaintRequestOptions, inpaintRequestServerOptions);
    paintInpaintRequestOptions();
  }, 3000);
}
function paintInpaintRequestOptions() {
  if (!inpaintSettingsPopup) return;
  inpaintSettingsPopup.querySelectorAll('[data-inpaint-opt]').forEach(seg => {
    const current = inpaintRequestOptions[seg.dataset.inpaintOpt];
    seg.querySelectorAll('button').forEach(button => {
      const on = button.dataset.value === current;
      button.classList.toggle('is-on', on);
      button.setAttribute('aria-pressed', on ? 'true' : 'false');
    });
  });
  const box = inpaintSettingsPopup.querySelector('#inpaintColorCorrectBox');
  if (box) box.checked = inpaintRequestOptions.inpaint_color_correct !== false;
}

// ⚙ 배선. 늦게 들어오는 요소가 아니라 정적 마크업이라 여기서 바로 건다.
document.getElementById('resultInpaintSettingsBtn')
  ?.addEventListener('click', () => toggleInpaintSettings());

let inpaintSettingsPopup = null;
function closeInpaintSettings() {
  if (!inpaintSettingsPopup) return;
  inpaintSettingsPopup.remove();
  inpaintSettingsPopup = null;
  document.removeEventListener('pointerdown', onInpaintSettingsOutside, true);
}
function onInpaintSettingsOutside(event) {
  if (!inpaintSettingsPopup) return;
  if (inpaintSettingsPopup.contains(event.target)) return;
  if (event.target.closest?.('#resultInpaintSettingsBtn')) return;
  closeInpaintSettings();
}
function toggleInpaintSettings() {
  if (inpaintSettingsPopup) { closeInpaintSettings(); return; }
  const anchor = $('resultInpaintSettingsBtn');
  if (!anchor) return;
  const on = inpaintForce1mp();
  inpaintSettingsPopup = document.createElement('div');
  inpaintSettingsPopup.className = 'inpaint-settings-pop';
  inpaintSettingsPopup.innerHTML =
    '<label class="inpaint-settings-row">'
    + `<input type="checkbox" id="inpaintForce1mpBox"${on ? ' checked' : ''}>`
    + '<span>강제 1MP 리사이징</span>'
    + '</label>'
    + '<div class="inpaint-settings-note">끄면 원본 크기를 지킵니다. 1MP 를 넘으면 Anlas 가 나갑니다 (최대 1472×1472)</div>'
    // NAI 요청 옵션 - 설명은 툴팁에(사용자: "사람들은 글자를 읽기 싫어한다").
    + '<div class="inpaint-settings-sep"></div>'
    + '<div class="inpaint-settings-field">'
    + '<span class="inpaint-settings-label">add original image</span>'
    + '<div class="settings-seg" data-inpaint-opt="inpaint_original_overlay">'
    + '<button type="button" data-value="web" title="add_original_image: false - 받은 그림을 NAIA 가 흐린 마스크로 원본 위에 붙입니다(공홈 방식). 마스크 둘레 약 70px 에는 다시 그린 그림이 섞입니다">공홈</button>'
    + '<button type="button" data-value="naia" title="add_original_image: true - NAI 서버가 마스크 밖을 원본 그대로 되돌립니다(기본)">NAIA</button>'
    + '</div></div>'
    + '<div class="inpaint-settings-field">'
    + '<span class="inpaint-settings-label">강도 100% 일 때 img2img</span>'
    + '<div class="settings-seg" data-inpaint-opt="inpaint_img2img_at_full">'
    + '<button type="button" data-value="send" title="img2img: {strength, color_correct} 를 늘 보냅니다(기본)">보냄</button>'
    + '<button type="button" data-value="omit" title="강도 100% 면 img2img 를 뺍니다(공홈 방식). 같은 시드라도 그림이 달라집니다">뺌</button>'
    + '</div></div>'
    + '<label class="inpaint-settings-row" title="img2img.color_correct 값(기본 켜짐)">'
    + '<input type="checkbox" id="inpaintColorCorrectBox">'
    + '<span>color_correct</span>'
    + '</label>';
  paintInpaintRequestOptions();
  document.body.appendChild(inpaintSettingsPopup);
  // 버튼 **위쪽**에 띄운다(사용자 지정: 상단 미니 팝업). 화면 밖으로 나가면 안쪽으로 민다.
  const rect = anchor.getBoundingClientRect();
  const box = inpaintSettingsPopup.getBoundingClientRect();
  const left = Math.max(8, Math.min(window.innerWidth - box.width - 8, rect.left + rect.width / 2 - box.width / 2));
  const top = Math.max(8, rect.top - box.height - 8);
  inpaintSettingsPopup.style.left = Math.round(left) + 'px';
  inpaintSettingsPopup.style.top = Math.round(top) + 'px';
  inpaintSettingsPopup.querySelector('#inpaintForce1mpBox')?.addEventListener('change', event => {
    setInpaintForce1mp(!!event.target.checked);
  });
  inpaintSettingsPopup.querySelectorAll('[data-inpaint-opt] button').forEach(button => {
    button.addEventListener('click', () => {
      setInpaintRequestOption(button.parentElement.dataset.inpaintOpt, button.dataset.value);
    });
  });
  inpaintSettingsPopup.querySelector('#inpaintColorCorrectBox')?.addEventListener('change', event => {
    setInpaintRequestOption('inpaint_color_correct', !!event.target.checked);
  });
  document.addEventListener('pointerdown', onInpaintSettingsOutside, true);
}

function requestResultInpaint() {
  // ⚠️ **다시 누르면 닫는다**(사용자 지정 2026-08-29). 편집 중에 잘못 누르면 수정이
  //    사라지지만, 여는 입구와 닫는 입구를 하나로 두는 쪽을 택했다.
  if (virtualCharacterSession()) {
    closeInpaintSettings();
    // 캔버스 모듈이 없으면 requestClose 가 없다 - 그래도 닫혀야 한다.
    if (inpaintCanvasControl?.requestClose) inpaintCanvasControl.requestClose();
    else img2imgClose();
    return;
  }
  const shown = !!(preview && preview.classList.contains('show'));
  if (!shown && !latestResultBlob) { showToast('결과 이미지가 없습니다', 'error'); return; }
  // NAI 스트리밍 중간 그림이 떠 있으면 새로 열지 않는다. 화면은 중간 그림인데 남아 있는 주소는 앞서 고른
  // 히스토리 그림이라, 열면 보이는 것과 다른 그림이 인페인트된다(Codex 리뷰 2026-12-16). 닫기는 위에서 이미 처리했다.
  if (preview?.dataset?.source === 'preview') {
    showToast('생성 중인 그림은 아직 인페인트할 수 없습니다. 생성이 끝나면 다시 눌러 주세요.', 'info');
    return;
  }
  callResultImageAction('requestContextImageAction', displayedImageContext(), 'inpaint');
}

// NAI Director Tools (제거 가능) — NAI 계정이 등록돼 있으면(api_status.nai_configured) 모드 무관 활성.
function updateNaiDirectorButton() {
  if (naiDirectorBtn) naiDirectorBtn.disabled = !naiConfigured;
  // Upscale 은 **NAI 모드에서만** 뜻이 있다(엔드포인트가 NAI 전용). Director 는
  // 모드 무관이라 조건이 다르다 - 같이 묶지 않는다.
  const upscaleBtn = $('resultUpscaleBtn');
  if (upscaleBtn) {
    upscaleBtn.disabled = !naiConfigured
      || (currentMode || modeSelect?.value || '') !== 'NAI'
      // 누른 Upscale 이 끝나기 전에는 다시 못 누른다(연타 = 연쇄 · 이중 과금 · 감사 2026-12-13).
      || !!resultImageActions?.isActionPending?.('upscale');
  }
  // 인페인트도 NAI 전용이다(라우트가 그렇게 막는다). 다만 계정 등록이 아니라
  // **결과 이미지가 있는지**가 조건이다 - 없으면 열어도 보여 줄 게 없다.
  const inpaintBtn = $('resultInpaintBtn');
  if (inpaintBtn) {
    // 히스토리에서 고른 그림도 대상이다 - 마지막 생성물이 없어도 화면에 뭔가 있으면 연다.
    const shown = !!(preview && preview.classList.contains('show'));
    // 세션이 열려 있으면 이 단추가 **닫기**다 - 보던 그림을 지워도 눌러 닫을 수 있어야 한다(Codex 재리뷰 2026-12-16).
    const sessionOpen = !!virtualCharacterSession();
    inpaintBtn.disabled = (!latestResultBlob && !shown && !sessionOpen)
      || (currentMode || modeSelect?.value || '') !== 'NAI';
  }
}
async function openNaiDirector(presetContext = null) {
  if (!naiConfigured) { showToast('NAI 계정이 등록되어 있지 않습니다 (API 설정 → NAI).', 'error'); return; }
  await naiDirectorModalReady;
  if (!naiDirectorModal) { showToast('Director 모듈을 불러오지 못했습니다.', 'error'); return; }
  // Context-menu invocation passes the clicked image's context (already the director
  // shape via mergeAssetContext) — augment exactly that image.
  if (presetContext && presetContext.hasImage) {
    naiDirectorModal.open(presetContext);
    return;
  }
  // The [Director] button augments the CURRENTLY VIEWED image: a saved history item
  // when one is shown on the viewer, otherwise the latest result. Previously it always
  // fetched /api/result/asset/current (the latest), ignoring the viewed history item.
  const preview = document.getElementById('preview');
  const savedPath = preview && preview.dataset && preview.dataset.source === 'saved'
    ? String(preview.dataset.path || '') : '';
  let asset = null;
  try {
    const url = savedPath
      ? '/api/result/asset/saved?path=' + encodeURIComponent(savedPath)
      : '/api/result/asset/current';
    const resp = await fetch(url, {cache: 'no-store'});
    if (resp.ok) asset = await resp.json();
  } catch (error) { /* noop */ }
  if (!asset || !(asset.has_image ?? asset.hasImage)) {
    showToast('변형할 결과 이미지가 없습니다.', 'error');
    return;
  }
  naiDirectorModal.open({
    source: String(asset.source || (savedPath ? 'saved' : 'current')),
    path: String(asset.path || savedPath || ''),
    filePath: String(asset.file_path || asset.filePath || ''),
    label: String(asset.label || 'Result Image'),
    imageSrc: String(asset.image_url || asset.imageUrl || (savedPath ? '/api/viewer/image/' + encodeURI(savedPath) : '/api/latest-image')),
    hasImage: true,
  });
}

if (assistTab) {
  assistTab.addEventListener('mousedown', event => event.preventDefault());   // 포커스는 Assist 입력칸이 가져간다
  assistTab.addEventListener('click', () => window.assistPanel?.toggle?.());
}
tagSearchPopupReady = import('./js/features/tagSearchPopup.mjs?v=20260919-search-more')
  .then(({createTagSearchPopup}) => {
    tagSearchPopup = createTagSearchPopup({
      document,
      window,
      escHtml,
      showToast,
      getWs: () => ws,
      onInsertTag: insertTagIntoPrompt,
    });
  })
  .catch(error => {
    console.error('Failed to initialize Tag Search popup', error);
  });
async function openTagSearchAll(query) {
  await tagSearchPopupReady;
  if (!tagSearchPopup) {
    showToast('Tag Search 모듈을 불러오지 못했습니다.', 'error');
    return;
  }
  const text = String(query || '').replace(/^(?:artist:|character:|copyright:|@)\s*/i, '').trim();
  tagSearchPopup.open({query: text});
}
if (tagSearchBtn) {
  // 재클릭 = 토글(Assist·Interactive 와 같은 규약).
  tagSearchBtn.addEventListener('click', async () => {
    await tagSearchPopupReady;
    if (!tagSearchPopup) {
      showToast('Tag Search 모듈을 불러오지 못했습니다.', 'error');
      return;
    }
    if (tagSearchPopup.isOpen()) tagSearchPopup.close();
    else tagSearchPopup.open();
  });
}
memoPopupReady = import('./js/features/memoPopup.mjs?v=20260825-memo3')
  .then(({createMemoPopup}) => {
    memoPopup = createMemoPopup({
      document,
      window,
      escHtml,
      showToast,
      confirmDialog: showConfirmDialog,
      setModuleParam,
      requestModuleState,
      onInsertText: insertTagIntoPrompt,
    });
  })
  .catch(error => {
    console.error('Failed to initialize Memo popup', error);
  });
if (memoBtn) {
  memoBtn.addEventListener('click', async () => {
    await memoPopupReady;
    if (!memoPopup) {
      showToast('Memo 모듈을 불러오지 못했습니다.', 'error');
      return;
    }
    if (memoPopup.isOpen()) memoPopup.close();
    else memoPopup.open();
  });
}

// 와일드카드 청크 — Memo 와 같은 자리·같은 옷(사용자 지정 2026-09-03).
// ⚠️ 이 창이 생기기 전까지 인스턴트 키를 고칠 길이 **아예 없었다** - 옛 `instant_wildcard`
//    모듈 팝업은 런처에 없고 여는 호출이 0건이었다(실측).
wildcardChunkPopupReady = import('./js/features/wildcardChunkPopup.mjs?v=20260903-chunk6')
  .then(({createWildcardChunkPopup}) => {
    wildcardChunkPopup = createWildcardChunkPopup({
      document,
      window,
      escHtml,
      showToast,
      confirmDialog: showConfirmDialog,
      promptDialog: showPromptDialog,
      setModuleParam,
      requestModuleState,
      onInsertText: insertTagIntoPrompt,
    });
  })
  .catch(error => {
    console.error('Failed to initialize Wildcard Chunk popup', error);
  });
const wcChunkBtn = $('wcChunkBtn');
if (wcChunkBtn) {
  wcChunkBtn.addEventListener('click', async () => {
    await wildcardChunkPopupReady;
    if (!wildcardChunkPopup) {
      showToast('청크 모듈을 불러오지 못했습니다.', 'error');
      return;
    }
    wildcardChunkPopup.toggle();
  });
}

function loadMetadataImageBlob(blob, label = 'Input Image') {
  if (!metadataViewer || typeof metadataViewer.loadImageBlob !== 'function') {
    showToast('Metadata viewer is not ready', 'error');
    return Promise.resolve(false);
  }
  return metadataViewer.loadImageBlob(blob, label || 'Input Image', {silent: false});
}

function pasteMetadataImageFromClipboard() {
  if (!resultImageInput || typeof resultImageInput.pasteFromClipboard !== 'function') {
    showToast('Image input is not ready', 'error');
    return;
  }
  resultImageInput.pasteFromClipboard({
    label: 'Clipboard Image',
    onImageBlob: loadMetadataImageBlob,
  });
}

function bindMetadataImageDropTarget() {
  if (!resultImageInput || typeof resultImageInput.bindDropTarget !== 'function') return;
  const stage = document.querySelector('.metadata-image-stage');
  if (!stage) return;
  resultImageInput.bindDropTarget(stage, {
    onImageBlob: loadMetadataImageBlob,
  });
}

function applyMetadataPrompt(payload) {
  if (!payload) return;
  // 인페인트 세션이 입력창을 가졌으면 프롬프트 · 네거티브 **둘 다** 세션으로 간다. 네거티브만 숨은 메인 칸에
  // 쓰면 세션 네거티브는 옛 값으로 남아 다음 생성에 쓰인다(Codex 리뷰 11-23 H5).
  const sessionOwns = inpaintOwnsPromptBox();
  if (promptEdit && payload.prompt != null) {
    promptEdit.value = payload.prompt || '';
    // 이미지에서 불러온 값이지 사용자가 친 것이 아니다 - 프리셋에 넣지 않는다.
    _promptUserDirty = false;
  }
  if (payload.negative != null && sessionOwns) {
    const value = payload.negative || '';
    const box = document.getElementById('sessionNegEdit');
    if (box) box.value = value;
    sessionNegSent = value;
    sessionNegSentAt = Date.now();
    setModuleParam('img2img', 'negative_prompt', value);
  } else if (negEdit && payload.negative != null) {
    negEdit.value = payload.negative || '';
    syncNegativeMirror();
    // 이미지에서 불러온 값이지 사용자가 친 것이 아니다 - 프리셋에 넣지 않는다.
    _negativeUserDirty = false;
  }
  if (promptSendTimer) {
    clearTimeout(promptSendTimer);
    promptSendTimer = null;
  }
  _localPromptDirty = false;
  updatePromptHighlight();
  updatePromptTokenEstimate();
  updateNegativeTokenEstimate();
  // 세션이 입력창을 가졌으면 **세션으로** 보낸다. 안 그러면 (a) 가상 문장이
  // 사용자의 진짜 프롬프트로 저장되거나 (b) 화면만 바뀌어 **유료 생성이 화면과
  // 달라진다**(Codex 리뷰 2026-08-29 HIGH 2).
  if (routePromptToOwner(promptEdit.value)) return;
  if (!_metadataPromptSendHeld && ws && ws.readyState === WebSocket.OPEN) {
    ws.send(JSON.stringify({
      type: 'set_prompt',
      prompt: promptEdit.value,
      negative_prompt: negEdit.value,
    }));
  }
  showToast('Prompt applied from metadata', 'success');
}

function ensureSelectValue(selectEl, value) {
  if (!selectEl || selectEl.tagName !== 'SELECT') return;
  const text = String(value);
  const exists = Array.from(selectEl.options || []).some(option => option.value === text);
  if (!exists) {
    const option = document.createElement('option');
    option.value = text;
    option.textContent = text;
    selectEl.appendChild(option);
  }
}

function applyMetadataParamValue(key, value) {
  if (value === undefined || value === null || value === '') return false;
  let text = String(value);
  // ⚠️ 모델은 **키여야 한다.** NAI 는 PNG 에 표시 라벨을 쓰므로
  // (`Comment.model_name = "NovelAI Diffusion V5"`), 그대로 넣으면 그 문자열이
  // 드롭다운 옵션으로 주입되고 생성 시 `등록되지 않은 NAI 모델 키입니다:
  // NOVELAI DIFFUSION V5` 로 막힌다(사용자 제보 2026-08-22).
  // 못 알아보면 **모델은 건드리지 않는다** - 사용자가 고른 것을 남긴다.
  if (key === 'model' && (currentMode || modeSelect?.value) === 'NAI') {
    const resolved = naiModelKeyFromMetadataText(text);
    if (!resolved) return false;
    text = resolved;
  }
  const target = paramEls ? paramEls[key] : null;
  if (target) {
    ensureSelectValue(target, text);
    target.value = text;
  }
  if (key === 'resolution' && qResolution) {
    ensureSelectValue(qResolution, text);
    qResolution.value = text;
  }
  setParam(key, text);
  return true;
}

// 내장 모델 키 전부(고르는 칸에 안 보이는 F/C 포함) · 옛 계보 키 -> 지금 키.
// 백엔드 `core/nai_model_contract.py` 의 `BUILTIN_NAI_MODEL_SPECS` · `NAI_LEGACY_KEY_ALIASES` 사본이다
// - 어긋나면 `tests/test_nai_legacy_model_keys.py` 가 잡는다.
const NAI_BUILTIN_MODEL_KEYS = [
  'NAID5F', 'NAID5FM', 'NAID5C', 'NAID4.5F', 'NAID4.5C', 'NAID4.5',
  'NAID4.0F', 'NAID4.0C', 'NAID4', 'NAID3',
];
const NAI_LEGACY_MODEL_KEY_ALIASES = new Map([
  ['NAID5.0F', 'NAID5F'], ['NAID5.0C', 'NAID5C'],
]);

// NAI 생성물 메타데이터의 모델 표기를 **모델 키**로 되돌린다. 못 알아보면 ''.
//
// NAI 가 PNG 에 남기는 것(실측 2026-08-22, V5 생성물):
//   Source             'NovelAI Diffusion V5 0ADF9AB7'   (라벨 + 해시)
//   Comment.model_name 'NovelAI Diffusion V5'            (라벨만, Full/Curated 없음)
// 요청 페이로드의 model 은 와이어 이름('nai-diffusion-5-full').
//
// ⚠️ **원문을 그대로 돌려주면 안 된다.** 그게 모델 키 자리로 흘러가 생성이 막힌다.
// 백엔드 SSOT 는 `core/nai_model_contract.py::nai_key_from_metadata` 이고,
// 여기는 그 규칙의 프런트 사본이다 - 새 모델을 추가하면 **양쪽을 같이** 고쳐야 한다
// (테스트 `test_nai_model_from_metadata.py` 가 계약 쪽을 지킨다).
//
// ⚠️ **키처럼 생겼다고 통과시키지 않는다.** 예전에는 `NAID` 로 시작하면 무엇이든 그대로
// 돌려줬는데, 옛 계보(Dev0714)의 V5 키 `NAID5.0F` 가 그 길로 들어와 드롭다운에 박히고
// 생성이 `등록되지 않은 NAI 모델 키입니다: NAID5.0F` 로 막혔다(사용자 제보 2026-10-21).
// 아는 키(내장 · 옛 계보 별칭 · 레지스트리가 보내 준 사용자 모델)만 받는다.
function naiModelKeyFromMetadataText(raw) {
  const text = String(raw || '').trim();
  if (!text) return '';
  const upper = text.toUpperCase();
  if (NAI_BUILTIN_MODEL_KEYS.includes(upper)) return upper;
  // 사용자 등록 모델은 **글자 그대로** 있을 때만. 대소문자를 풀면 wire 이름
  // (`nai-diffusion-5-full`)이 같은 글자의 커스텀 키로 둔갑한다(백엔드와 같은 함정).
  // ⚠️ 옛 계보 별칭보다 **먼저** 본다 - v2.0.60 까지는 `NAID5.0F` 를 커스텀 키로 등록할 수 있었다(업데이트 호환 리뷰 P1).
  if (naiModelMetaByKey.has(text)) return text;
  if (NAI_LEGACY_MODEL_KEY_ALIASES.has(upper)) return NAI_LEGACY_MODEL_KEY_ALIASES.get(upper);
  // ⚠️ **키 모양인데 모르는 것은 아래 부분 문자열 추론으로 넘기지 않는다.** NAI 가 PNG 에 남기는 것은
  // 라벨(공백 있음) · wire 이름(소문자)이고, 공백 없는 대문자 · `NAID…` 는 키다. 넘기면 지운 커스텀 모델
  // `NAID-NAI-DIFFUSION-5-FULL` 이 `nai-diffusion-5-full` 을 품었다고 V5 Full 로 둔갑해 다른 모델로 돈이
  // 나간다(Codex 리뷰). 모르면 '' - 지금 고른 모델을 둔다.
  if (!/\s/.test(text) && (text === upper || /^NAID/i.test(text))) return '';
  const lowered = text.toLowerCase();
  // 해시가 가장 정확하다 - V4 는 Full/Curated 의 라벨이 같아 해시로만 갈린다.
  const hashes = [
    // V5 Full Medium 은 표시 라벨이 Full 과 같다 - 해시로만 갈린다(t2i·i2i / 인페인트 모델).
    ['70ab5786', 'NAID5FM'], ['93f4bd30', 'NAID5FM'], ['657484a5', 'NAID5F'],
    ['0adf9ab7', 'NAID5F'], ['4bde2a90', 'NAID4.5F'], ['c02d4f98', 'NAID4.5C'],
    ['7abffa2a', 'NAID4.0C'], ['37442fca', 'NAID4.0F'],
  ];
  const byHash = hashes.find(([needle]) => lowered.includes(needle));
  if (byHash) return byHash[1];
  // 와이어 이름 -> 라벨 -> 계열. 각 단계에서 **긴 것부터** 봐야
  // 'nai-diffusion-4-full' 이 '...-4-5-full' 을, 'v4' 가 'v4.5' 를 안 삼킨다.
  const table = [
    ['nai-diffusion-5-full-medium', 'NAID5FM'],     // Full 보다 **앞** - 긴 것부터
    ['nai-diffusion-5-curated', 'NAID5C'], ['nai-diffusion-5-full', 'NAID5F'],
    ['nai-diffusion-4-5-curated', 'NAID4.5C'], ['nai-diffusion-4-5-full', 'NAID4.5F'],
    ['nai-diffusion-4-curated', 'NAID4.0C'], ['nai-diffusion-4-full', 'NAID4.0F'],
    ['nai-diffusion-3', 'NAID3'],
    ['novelai diffusion v5 full medium', 'NAID5FM'],
    ['novelai diffusion v5 curated', 'NAID5C'], ['novelai diffusion v5 full', 'NAID5F'],
    ['novelai diffusion v4.5 curated', 'NAID4.5C'], ['novelai diffusion v4.5 full', 'NAID4.5F'],
    ['novelai diffusion v4 curated', 'NAID4.0C'], ['novelai diffusion v4 full', 'NAID4.0F'],
    // ⚠️ 맨 계열 이름의 착지점은 백엔드와 같아야 한다. V4.5/V4 는 **맨 이름 자체가
    // 선택 가능한 내장 키**라 그쪽으로 붙고, V5 는 그런 항목이 없어 Full 로 간다.
    ['novelai diffusion v5', 'NAID5F'], ['novelai diffusion v4.5', 'NAID4.5'],
    ['novelai diffusion v4', 'NAID4'], ['novelai diffusion v3', 'NAID3'],
  ];
  const matched = table.find(([needle]) => lowered.includes(needle));
  return matched ? matched[1] : '';
}

function normalizeMetadataBoolean(value) {
  if (typeof value === 'boolean') return value;
  if (typeof value === 'number') return value !== 0;
  const text = String(value ?? '').trim().toLowerCase();
  return !['', '0', 'false', 'none', 'null', 'undefined'].includes(text);
}

function applyMetadataFlag(key, value) {
  if (value === undefined || value === null || value === '') return false;
  const enabled = normalizeMetadataBoolean(value);
  const flag = paramFlags ? paramFlags.querySelector(`[data-key="${CSS.escape(key)}"]`) : null;
  if (flag) flag.classList.toggle('on', enabled);
  setParam(key, String(enabled));
  return true;
}

function applyMetadataCheckboxParamValue(key, value, elementId) {
  if (value === undefined || value === null || value === '') return false;
  const enabled = normalizeMetadataBoolean(value);
  const target = $(elementId);
  if (target) target.checked = enabled;
  setParam(key, String(enabled));
  return true;
}

function applyMetadataSettings(payload, options = {}) {
  const params = payload && payload.params ? payload.params : {};
  let applied = 0;
  [
    ['resolution', params.resolution],
    ['steps', params.steps],
    ['cfg_scale', params.cfg_scale],
    ['cfg_rescale', params.cfg_rescale],
    ['rescale_cfg', params.rescale_cfg],
    ['seed', params.seed],
    ['sampler', params.sampler],
    ['scheduler', params.scheduler],
    ['model', params.model],
    ['hr_scale', params.hr_scale],
    ['hr_upscaler', params.hr_upscaler],
    ['denoising_strength', params.denoising_strength],
    ['hires_steps', params.hires_steps],
    ['hr_cfg', params.hr_cfg],
  ].forEach(([key, value]) => {
    if (applyMetadataParamValue(key, value)) applied += 1;
  });
  if (applyMetadataCheckboxParamValue('enable_hr', params.enable_hr, 'pEnableHr')) applied += 1;
  [
    ['SMEA', params.sm],
    ['DYN', params.sm_dyn],
    ['VAR+', params['VAR+']],
  ].forEach(([key, value]) => {
    if (applyMetadataFlag(key, value)) applied += 1;
  });
  if (applied > 0) {
    if (!options.silent) showToast('Settings applied from metadata', 'success');
  } else if (!options.silent) {
    showToast('No applicable settings in metadata', 'error');
  }
  return applied;
}

/** 메타데이터의 캐릭터를 슬롯에 얹는다. **기존 슬롯을 어떻게 할지 사용자에게 묻는다.**
 *
 *  ⚠️ 예전에는 묻지도 않았고 **들어가지도 않았다.** 프런트는 `bulk_characters` 를
 *     보내는데 백엔드에 그 키를 받는 곳이 없어 `set_param` 이 None 으로 떨어졌다 -
 *     백엔드가 "Module parameter is not supported in this runtime" 토스트를 보내는
 *     동안 프런트는 이미 "Applied N character prompts" 성공 토스트를 띄운 뒤였다.
 *     두 토스트가 나란히 뜨고 캐릭터는 그대로였다.
 *
 *  `withSettings` 가 true 면 설정값도 함께 적용한다(기존 버튼의 동작).
 */
async function applyMetadataCharacters(payload, {withSettings = false} = {}) {
  const characters = Array.isArray(payload?.characters) ? payload.characters : [];
  const charactersUc = Array.isArray(payload?.charactersUc) ? payload.charactersUc : [];
  const validCharacters = characters
    .map(character => String(character ?? '').trim())
    .filter(Boolean);
  if (!validCharacters.length) {
    showToast('No character prompts in metadata', 'error');
    return;
  }
  // ⚠️ 분리/팝업 메타데이터 창이면 **메인 창에 위임한다** — Vibe 복원과 같은 이유다.
  //    백엔드 세션은 하나라 분리창이 보내도 상태 자체는 바뀌지만, `set_module_param`
  //    의 응답(`module_state`)은 **보낸 소켓에만** 돌아간다(module_commands). 그러면
  //    메인 창의 캐릭터 패널·배지가 갱신되지 않아 조용히 옛 값을 보여준다.
  //    설정값(withSettings)까지 메인이 적용해야 파라미터 입력칸도 같이 갱신된다.
  if (isDetachedShell && window.opener && !window.opener.closed) {
    try {
      window.opener.postMessage({
        type: 'naia_apply_characters',
        characters, charactersUc, withSettings,
        params: payload?.params || null,
      }, window.location.origin);
      showToast('메인 창에 캐릭터 적용을 요청했습니다', 'success');
      return;
    } catch (error) {
      // 위임 실패 시 아래 로컬 경로로 폴백.
    }
  }
  // 모드/모델 검사는 **대화상자 뒤에 한 번 더** 한다(아래). 여기서 먼저 걸러 주는 것은
  // 대화상자를 띄우고 나서 거절하는 것보다 낫기 때문이다.
  if (!canApplyCharactersNow()) return;
  // 기존 슬롯 처리 방식을 묻는다. 취소하면 아무것도 안 한다 - 설정값까지 포함해서다
  // (반쪽만 적용해 놓고 취소한 것처럼 보이면 더 나쁘다).
  const existing = await showConfirmDialog(
    `메타데이터의 캐릭터 ${validCharacters.length}명을 적용합니다.`, {
      title: '기존 캐릭터를 어떻게 할까요?',
      messageHtml: `${escHtml(`메타데이터의 캐릭터 ${validCharacters.length}명을 적용합니다.`)}`
        + `<br>${escHtml('지금 슬롯에 있는 캐릭터를 어떻게 할지 고르세요.')}`
        + `<br>${escHtml('(히스토리 · 즐겨찾기 · 그룹에 보관한 캐릭터는 어느 쪽이든 그대로 둡니다)')}`,
      choices: [
        {key: 'inactive', label: '비활성으로 보내기'},
        {key: 'overwrite', label: '덮어씌우기'},
      ],
    });
  if (existing !== 'inactive' && existing !== 'overwrite') return;
  // ⚠️ **대화상자를 기다리는 동안 모드/모델이 바뀔 수 있다.** 모드 전환은 WS 로 도는
  //    비동기 명령이라 사용자가 고르는 사이에 WEBUI 로 넘어갈 수 있고, 그러면
  //    백엔드는 **그 모드의 슬롯**을 고친다. NAID3 도 마찬가지다 — `openModule` 이
  //    거절해도 반환값이 없어 호출부가 모르고 그대로 전송한다(Codex 리뷰).
  if (!canApplyCharactersNow()) return;

  if (withSettings) applyMetadataSettings(payload, {silent: true});
  // ⚠️ 모바일에서는 **부르지 않는다.** 부르면 위 가드가 "열 수 없습니다" 토스트를
  //    띄우는데, 여기서는 적용이 실패한 게 아니다 — 아래 전송은 팝업이 닫혀 있어도
  //    그대로 간다(백엔드는 어느 팝업이 떠 있는지 모른다). 엉뚱한 실패 안내만 남는다.
  if (currentModuleId !== 'character' && !isNarrowViewport()) {
    openModule('character');
  }
  const sent = setModuleParam('character', 'bulk_characters', JSON.stringify({
    characters,
    characters_uc: charactersUc,
    existing,
  }));
  // ⚠️ 성공 토스트를 **보낸 뒤에** 띄우지 말 것. 재연결 중이면 조용히 유실된다.
  if (!sent) {
    showToast('Remote connection is not open', 'error');
    return;
  }
  // `sent` 는 **`ws.send()` 가 성공했다**는 뜻이지 백엔드가 적용했다는 뜻이 아니다.
  // 그래서 "적용했다" 가 아니라 "보냈다" 로 말한다 — Vibe 복원도 같은 문구를 쓴다.
  const how = existing === 'overwrite' ? '덮어씀' : '기존은 비활성으로';
  showToast(`캐릭터 ${validCharacters.length}명 적용 요청 (${how})`, 'success');
}

/** 지금 캐릭터를 적용할 수 있는 상태인가. **대화상자 전후로 두 번** 부른다.
 *
 *  `openModule` 의 가드와 같은 조건이다. 그쪽은 반환값이 없어 호출부가 실패를
 *  알 수 없다 — 여기서 같은 판정을 해 두면 죽은 명령을 안 보낸다.
 */
function canApplyCharactersNow() {
  if ((currentMode || modeSelect.value) !== 'NAI') {
    showToast('Character prompts are only available in NAI mode', 'error');
    return false;
  }
  if (typeof naiModelBlocksReference === 'function' && naiModelBlocksReference()) {
    showToast('NAID3에서는 캐릭터 프롬프트를 지원하지 않습니다 (다른 사양)', 'error');
    return false;
  }
  return true;
}

function applyMetadataCharacterSettings(payload) {
  return applyMetadataCharacters(payload, {withSettings: true});
}

function applyMetadataVibeTransfer(payload) {
  const vibeTransfer = payload?.vibeTransfer;
  if (!vibeTransfer || !Array.isArray(vibeTransfer.reference_image_multiple) || !vibeTransfer.reference_image_multiple.length) {
    showToast('No Vibe Transfer data in metadata', 'error');
    return;
  }
  // 분리/팝업 메타데이터 창에서 호출되면(=opener 존재) 메인 창으로 복원을 위임한다. 분리창에서 직접
  // openModule('vibe_transfer') 하면 분리창 안에 VT 팝업이 뜨고, 복원이 분리창 ws 로만 가서 메인 VT는
  // 안 바뀐다(사용자 리포트: 메타데이터 팝업에서 복원 시 VT 창이 닫힌/안 뜬 것처럼 보임). 메인이
  // forceOpen 으로 VT를 열고 자기 ws 로 복원하면 메인 VT가 정상 갱신된다. 모드/연결 검증은 메인이 수행.
  if (isDetachedShell && window.opener && !window.opener.closed) {
    try {
      window.opener.postMessage({ type: 'naia_restore_vibe', vibeTransfer }, window.location.origin);
      showToast('메인 창의 Vibe Transfer로 복원 요청을 보냈습니다', 'success');
      return;
    } catch (error) {
      // 위임 실패 시 아래 로컬 경로로 폴백.
    }
  }
  if ((currentMode || modeSelect.value) !== 'NAI') {
    showToast('Vibe Transfer is only available in NAI mode', 'error');
    return;
  }
  if (!ws || ws.readyState !== WebSocket.OPEN) {
    showToast('Remote connection is not open', 'error');
    return;
  }
  // forceOpen: VT가 이미 열려 있으면 토글로 닫지 않고 제자리 갱신, 닫혀 있으면 연다(복원 시 닫힘 차단).
  openModule('vibe_transfer', { forceOpen: true });
  setModuleParam('vibe_transfer', 'restore_metadata', JSON.stringify(vibeTransfer));
  showToast(`Vibe Transfer restore requested (${vibeTransfer.reference_image_multiple.length})`, 'success');
}
// ---- Stats functions ----

function toggleAutoSave() {
  // 아래 상태 줄의 Auto Save 칩 - 예전처럼 다시 누르면 닫힌다(openModule 의 토글과 같다).
  if (autoSavePanel) autoSavePanel.open({toggle: true});
}

function setAutoSaveEnabled(enabled) {
  if (autoSavePanel) autoSavePanel.setEnabled(enabled);
}

function onAutoSaveToggle(enabled) {
  if (autoSavePanel) autoSavePanel.setEnabled(enabled);
}

function renderAutoSavePanel(state) {
  if (autoSavePanel) autoSavePanel.render(state);
}

function _updateSaveUI() {
  if (autoSavePanel) autoSavePanel.updateSaveUi();
}

function updateGenStats() {
  if (sessionGenerationStats) sessionGenerationStats.update();
}

function onLoadPrompt(prompt) {
  if (!prompt) return;
  // 사용자가 히스토리에서 "Load Prompt"를 명시적으로 클릭한 경우 — 편집 중이어도 즉시 적용.
  // (blur 시 자동 flush를 제거했으므로 defer하면 영원히 안 들어감)
  promptEdit.value = prompt;
  // 사용자가 **버튼을 눌러** 이 프롬프트를 작업값으로 삼았다 - 프리셋에도 반영한다.
  // (이미지를 훑다 우연히 적용되는 `applyMetadataPrompt` 와 갈라지는 지점이다.)
  onPromptAuthoredEdit();
  showToast('Prompt loaded', 'success');
}

// Danbooru 임베드의 "이미지 생성" 버튼 — 데스크톱 on_generate_with_image_requested 포팅.
// 추출 프롬프트를 메인 프롬프트 박스에 반영한 뒤 곧바로 생성 파이프라인으로 보낸다.
function onGenerateFromPrompt(prompt) {
  if (!prompt) return false;
  // requestGenerate의 가드(생성 중 / WS 닫힘)를 프롬프트 박스 수정 전에 먼저 적용한다.
  // 그래야 막힌 시도가 사용자의 현재 프롬프트를 덮어쓰지 않는다. (false 반환 → 호출자가 토스트 처리)
  if (generating) return false;
  if (!ws || ws.readyState !== WebSocket.OPEN) return false;
  promptEdit.value = prompt;
  // 남의 프롬프트로 칸을 통째로 갈아치우고 곧바로 생성하는 자리다 - 사용자가 치던
  // 표식이 켜져 있었다면 내린다. 안 내리면 다음 프리셋 전환이 **이 글**을 사용자가
  // 쓴 것처럼 프리셋에 저장한다(히스토리 Load 와 갈라지는 지점: 그쪽은 그 프롬프트로
  // 계속 작업하겠다는 뜻이라 표식을 세운다).
  _promptUserDirty = false;
  onPromptEdit();
  const negative = negEdit ? negEdit.value : '';
  // 이 경로도 buildWebGenerationOverrides 로 Interactive 캐릭터를 싣는다 — 조합을
  // 남기지 않으면 같은 캐릭터로 만든 그림이 Assets 에서 빠진다.
  // 위에서 이미 generating/ws 가드를 통과했으므로 true 로 답한다(호출자는 boolean 계약).
  void generateWithInteractiveSnapshot({
    prompt,
    negative_prompt: negative,
    overrides: buildWebGenerationOverrides(prompt, negative),
  });
  return true;
}

function onSession(m) {
  if (m.session_id) sessionId = m.session_id;
  sessionBootstrapReceived = true;
  if ('prompt' in m || 'negative_prompt' in m) {
    syncPrompts({
      type: 'prompt_sync',
      prompt: m.prompt || '',
      negative_prompt: m.negative_prompt || '',
      force: true,
    });
  }
  const autoGenCb = optBoxes.auto_generate;
  const naiOpt = modeSelect.querySelector('option[value="NAI"]');
  if (autoGenCb) { autoGenCb.disabled = false; autoGenCb.style.opacity = ''; }
  if (statsSave) { statsSave.style.pointerEvents = ''; statsSave.style.opacity = ''; }
  modeSelect.disabled = false;
  if (setupLauncherBtn) setupLauncherBtn.style.display = '';
  if (naiOpt) naiOpt.disabled = false;
  if (ws && ws.readyState === WebSocket.OPEN) {
    ws.send(JSON.stringify({type: 'get_search_state'}));
  }
  scheduleInitialRandomPrompt();
  updateModeSelectAvailability();
}

// ---- Drawer & Tabs ----
const isPC = window.matchMedia('(min-width: 768px)');
// 모바일 진입/전환 시 우측 탭을 Result로 강제 (모바일은 탭 스트립 자체가 숨김).
// 분리 창은 좁아도 자체 탭(pngInfo 등)에 의존하므로 제외.
if (!isDetachedShell) {
  isPC.addEventListener?.('change', () => {
    if (!isPC.matches) switchRightTab('result');
  });
  rightTabsReady.then(() => {
    if (!isPC.matches) switchRightTab('result');
  });
}
const layoutMediaQuery = isDetachedShell ? detachedDesktopMediaQuery : isPC;
const isDesktopLayout = () => isDetachedShell || isPC.matches;
function canUseDesktopImg2Img() {
  const coarsePointer = Boolean(window.matchMedia?.('(hover: none), (pointer: coarse)')?.matches);
  return isDesktopLayout() && !coarsePointer;
}

function toggleDrawer() {
  if (promptDrawerControl) promptDrawerControl.toggle();
}

function switchTab(name) {
  // 네거티브를 안 받는 모델(Medium)에서는 그 탭으로 가지 않는다. 단추는 꺼져 있지만
  // 탭을 여는 길이 단추만은 아니라서 목에서 한 번 더 막는다.
  if (name === 'negative' && naiModelIgnoresNegative()) return;
  activePromptTab = name || 'prompt';
  if (activePromptTab !== 'preset') clearPresetAutoGenTimer();
  if (promptDrawerControl) promptDrawerControl.switchTab(name);
  if (eventPresetPanel) eventPresetPanel.setActiveTab(activePromptTab === 'preset');
  updateGenerateButtonMode();
  // Sequence 의 [라지 (유료)] 는 그 탭에서만 유료다 - 드나들 때 상단 알약도 다시 맞춘다. 미뤄서 부른다(첫 실행 중
  // 아직 안 만든 알약을 건드리지 않게).
  setTimeout(() => { try { updateAnlasPaidIndicator(); } catch (_) {} }, 0);
}

function positionFnMenu() {
  if (!fnMenu || !fnMenuTrigger || fnMenu.hidden) return;
  const rect = fnMenuTrigger.getBoundingClientRect();
  const gap = 5;
  const menuRect = fnMenu.getBoundingClientRect();
  const viewportWidth = document.documentElement.clientWidth || window.innerWidth;
  const left = Math.max(8, Math.min(rect.right - menuRect.width, viewportWidth - menuRect.width - 8));
  fnMenu.style.left = `${Math.round(left)}px`;
  fnMenu.style.top = `${Math.round(rect.bottom + gap)}px`;
}

function closeFnMenu() {
  if (!fnMenu) return;
  fnMenu.hidden = true;
  fnMenuTrigger?.setAttribute('aria-expanded', 'false');
}

function toggleFnMenu(event) {
  event?.preventDefault?.();
  event?.stopPropagation?.();
  if (!fnMenu || !fnMenuTrigger) return;
  const nextOpen = fnMenu.hidden;
  if (!nextOpen) {
    closeFnMenu();
    return;
  }
  fnMenu.hidden = false;
  fnMenuTrigger.setAttribute('aria-expanded', 'true');
  positionFnMenu();
}

// ── Fn 빠른 전환 ─────────────────────────────────────────────────────────
// Fn 메뉴는 두 번 눌러야 목적지에 닿는다(열기 -> 고르기). 거의 늘 같은 것을 고르므로
// **마지막으로 쓴 하나**를 탭바에 그대로 내놓는다(사용자 지정 2026-08-25).
//
// ⚠️ 아래 표의 아이콘/이름은 index.html 의 `#fnMenu` 항목과 **짝이다.** Fn 메뉴에
//    항목을 더하면 여기도 같이 더해야 한다 - 안 그러면 그 기능만 빠른 칸에 못 올라온다.
const FN_QUICK_STORE = 'naia.fn.lastUsed';
const FN_QUICK_ITEMS = [
  // ⚠️ Preset 진입로는 회수했다(사용자 지시 2026-11-20 · 대신 [프롬프트 도구] > [Presets 벤치]).
  //    index.html `#fnMenu` 의 짝도 함께 닫혀 있다. 마지막으로 쓴 칸이 'preset' 으로 저장된
  //    사용자는 `fnQuickItem()` 이 null 을 돌려 빠른 칸이 그냥 빈다. 패널 인스턴스는
  //    `preset:` 자동완성이 데이터를 받느라 계속 만든다.
  // {key: 'preset', icon: '▦', label: 'Preset', tab: 'preset', run: () => openFnPreset()},
  // Presets 벤치(사용자 지시 2026-11-20) - 오른쪽 탭 단추는 숨기고 여기서 연다. 프롬프트 칸 탭이 아니라 tab 은 비운다.
  {key: 'presets', icon: '▤', label: 'Presets', tab: '', run: () => openFnPresets()},
  {key: 'sequence', icon: '▶', label: 'Sequence', tab: 'sequence', run: () => openFnSequence()},
  // ⚠️ I.Sequence 는 진입로를 닫아 뒀다(index.html `#fnMenu` 의 짝도 함께).
  //    기능은 그대로 살아 있고 `openFnISequence()` 도 부를 수 있다 - 메뉴에만
  //    안 내놓는다(사용자 지정 2026-08-28). 여기를 지우면 마지막으로 쓴 칸이
  //    `isequence` 로 저장돼 있던 사용자는 `fnQuickItem()` 이 null 을 돌려
  //    빠른칸이 그냥 비므로, 옛 저장값 때문에 되살아나지 않는다.
  // {key: 'isequence', icon: '▷', label: 'I.Sequence', tab: 'isequence', run: () => openFnISequence()},
  {key: 'v5scene', icon: '🎬', label: 'V5 Scene', tab: 'v5scene', run: () => openFnV5Scene()},
  // Translate 는 탭이 아니라 팝업이다 - `tab` 이 비어 있으면 활성 표시를 하지 않는다.
  {key: 'translate', icon: 'あ', label: 'Translate', tab: '', run: () => openTranslatorPopup()},
  // 레퍼런스 인셋도 탭이 아니라 떠 있는 창이다(사용자 지정 2026-10-10).
  {key: 'refinset', icon: '◧', label: '레퍼런스 인셋', tab: '', run: () => openFnReferenceInset()},
];
let fnQuickKey = (() => {
  try { return String(localStorage.getItem(FN_QUICK_STORE) || ''); } catch (_) { return ''; }
})();

function fnQuickItem() {
  return FN_QUICK_ITEMS.find(item => item.key === fnQuickKey) || null;
}

function rememberFnQuick(key) {
  if (fnQuickKey !== key) {
    fnQuickKey = key;
    try { localStorage.setItem(FN_QUICK_STORE, key); } catch (_) { /* 사생활 모드 */ }
  }
  renderFnQuick();
}

function renderFnQuick() {
  const button = $('fnQuickBtn');
  if (!button) return;
  const item = fnQuickItem();
  // 레퍼런스 인셋은 NAI 전용 - 로컬 생성 모드에서는 빠른 칸을 숨기기만 한다(저장값은 남겨 NAI 로 돌아오면 다시 뜬다).
  if (!item || (item.key === 'refinset' && !referenceInsetModeAllowed())) {
    button.hidden = true;
    return;
  }
  button.hidden = false;
  // `promptDrawer.switchTab` 이 `data-tab` 을 보고 활성 표시를 옮긴다 - 탭이 있는
  // 항목일 때만 달아 준다(Translate 는 탭이 없어 늘 비활성이어야 한다).
  if (item.tab) button.dataset.tab = item.tab;
  else delete button.dataset.tab;
  button.classList.toggle('active', !!item.tab && activePromptTab === item.tab);
  button.querySelector('.fn-quick-icon').textContent = item.icon;
  button.querySelector('.fn-quick-label').textContent = item.label;
  button.setAttribute('aria-label', `${item.label} (Fn 마지막 사용)`);
  button.dataset.naiaTitle = `${item.label} — Fn 에서 마지막으로 쓴 기능`;
}

function openFnQuick() {
  const item = fnQuickItem();
  if (item) item.run();
}

/** 빠른 전환 칸을 치운다. 없앤 것이 아니라 **접어 둔 것**이다 - Fn 에서 아무거나
 *  다시 고르면 그 기능으로 돌아온다(`rememberFnQuick`). */
function dismissFnQuick(event) {
  event?.preventDefault?.();
  // ⚠️ 이 span 은 칸(button) **안에** 있다. 멈추지 않으면 치우려던 클릭이 그대로
  //    부모로 올라가 그 기능을 열어 버린다.
  event?.stopPropagation?.();
  fnQuickKey = '';
  try { localStorage.removeItem(FN_QUICK_STORE); } catch (_) { /* 사생활 모드 */ }
  renderFnQuick();
}

function openFnPreset() {
  closeFnMenu();
  rememberFnQuick('preset');
  switchTab('preset');
}

function openFnPresets() {
  closeFnMenu();
  rememberFnQuick('presets');
  switchRightTab('presets');
}

function openFnSequence() {
  closeFnMenu();
  rememberFnQuick('sequence');
  switchTab('sequence');
  sequencePresetReady.then(() => sequencePresetControl?.onOpen());
}

function openFnISequence() {
  closeFnMenu();
  rememberFnQuick('isequence');
  switchTab('isequence');
  inpaintSequenceReady.then(() => inpaintSequenceControl?.onOpen());
}

function openFnV5Scene() {
  closeFnMenu();
  rememberFnQuick('v5scene');
  switchTab('v5scene');
  // 열 때마다 목록을 다시 받는다 - 다른 창에서 담은 씬이 있을 수 있고, 썸네일
  // 리비전도 그때 갱신된다.
  v5SceneReady.then(() => v5SceneControl?.onOpen());
}

/** Fn > 레퍼런스 인셋. 꽂아 둔 것이 없어도 창이 열린다 - 거기서 그림을 넣고 켠다. */
function openFnReferenceInset() {
  closeFnMenu();
  rememberFnQuick('refinset');
  openReferenceInsetWindow();
}

// Snapshot 의 입구는 Tools & Assistants 제목 옆의 단추다(사용자 지정 2026-10-04 - Fn 메뉴에서 옮겼다).
// 화면을 덮는 창이 뜬다. 목록은 창이 열릴 때마다 다시 받는다.
function openSnapshotWindow() {
  snapshotReady.then(() => {
    if (!snapshotControl) {
      showToast('Snapshot 모듈을 불러오지 못했습니다.', 'error');
      return;
    }
    snapshotControl.open();
  });
}
$('snapshotBtn')?.addEventListener('click', openSnapshotWindow);

// 결과 그림 우클릭 > [NAI] 스냅샷 저장. 바로 담지 않고 저장 창을 거친다 - 카테고리 · 담을 항목을 거기서 정한다.
function openSnapshotSaveWindow(context) {
  // 클릭 시점의 그림을 안정 경로로 고정한다('현재 결과' 는 경로가 없어 히스토리 최신 항목으로 핀한다).
  // 창을 열어 둔 채 새 결과가 와도 담기는 그림이 바뀌지 않는다.
  const pinnedPath = String(context?.path || '')
    || (resultHistory ? String(resultHistory.latestImagePath || '') : '');
  if (!pinnedPath) {
    showToast('저장할 이미지를 특정할 수 없습니다', 'error');
    return;
  }
  snapshotSaveReady.then(() => {
    if (!snapshotControl || !snapshotSaveControl) {
      showToast('Snapshot 모듈을 불러오지 못했습니다.', 'error');
      return;
    }
    snapshotSaveControl.open({image: pinnedPath, imageSrc: String(context?.imageSrc || '')});
  });
}

function positionTranslatorPopup() {
  if (!translatorPopup || translatorPopup.hidden) return;
  const viewportWidth = document.documentElement.clientWidth || window.innerWidth;
  const viewportHeight = document.documentElement.clientHeight || window.innerHeight;
  const viewerRect = resultViewer?.getBoundingClientRect?.();
  const fnRect = fnMenuTrigger?.getBoundingClientRect?.();
  const popupRect = translatorPopup.getBoundingClientRect();
  let popupWidth = popupRect.width || 620;
  const height = popupRect.height || 300;
  let left = 18;
  let top = 76;
  if (viewerRect && viewerRect.width > 220 && viewerRect.height > 160) {
    const targetWidth = Math.min(
      Math.max(460, Math.round(viewerRect.width * 0.56)),
      Math.min(640, viewerRect.width - 28),
    );
    translatorPopup.style.width = `${Math.max(320, targetWidth)}px`;
    const nextRect = translatorPopup.getBoundingClientRect();
    const nextWidth = nextRect.width || targetWidth;
    popupWidth = nextWidth;
    const anchorLeft = fnRect ? Math.max(viewerRect.left + 16, fnRect.right + 18) : viewerRect.left + 18;
    left = Math.min(anchorLeft, viewerRect.right - nextWidth - 18);
    top = viewerRect.top + 18;
  } else if (fnRect) {
    left = fnRect.right + 14;
    top = fnRect.bottom + 10;
  }
  left = Math.max(12, Math.min(left, viewportWidth - popupWidth - 12));
  top = Math.max(54, Math.min(top, viewportHeight - height - 12));
  translatorPopup.style.left = `${Math.round(left)}px`;
  translatorPopup.style.top = `${Math.round(top)}px`;
}

function openTranslatorPopup() {
  closeFnMenu();
  if (!translatorPopup) return;
  translatorPopup.hidden = false;
  positionTranslatorPopup();
  translatorInput?.focus();
  translatorInput?.select?.();
  scheduleTranslatorPopupTranslation();
}

function closeTranslatorPopup() {
  if (!translatorPopup) return;
  translatorPopup.hidden = true;
  clearTranslatorPopupTimer();
  clearPendingTranslatorPopupTranslation();
}

function clearTranslatorPopupTimer() {
  if (!translatorPopupTimer) return;
  window.clearTimeout(translatorPopupTimer);
  translatorPopupTimer = null;
}

/** 진행 중 표식과 '이미 보낸 글자' 기억을 **가른다**.
 *
 *  ⚠️ 예전에는 응답이 올 때마다 둘 다 지웠다. 그러면 `requestText` 로 하는 중복
 *     차단이 매 응답마다 풀려, **글자가 하나도 안 바뀌어도** 같은 요청이 다시
 *     나갔다(실측: 같은 "테스트" 가 3번). `text = value.trim()` 이라 끝에 공백을
 *     넣었다 빼는 것도 재발사였다. 429 중에 사용자가 글자를 만지작거리면 그때마다
 *     요청이 나가 차단이 길어졌다 - 사용자 제보 "가끔 번역 실패" 의 기전이다.
 *  · `keepText` 를 주면 **진행 중 표식만** 지운다(응답 도착 · 10초 안전망).
 *  · 입력이 비거나 팝업을 닫으면 둘 다 지운다 - 그때는 다시 보내는 게 맞다.
 */
function clearPendingTranslatorPopupTranslation(text = '', requestId = '', options = {}) {
  const keepText = !!options.keepText;
  if (!text && !requestId) {
    if (!keepText) translatorPopupRequestText = '';
    translatorPopupRequestId = '';
    return;
  }
  if (text && translatorPopupRequestText !== text) return;
  if (requestId && translatorPopupRequestId !== requestId) return;
  if (!keepText) translatorPopupRequestText = '';
  translatorPopupRequestId = '';
}

function requestTranslatorPopupTranslate(options = {}) {
  const force = options === true || !!options.force;
  const text = translatorInput?.value?.trim() || '';
  clearTranslatorPopupTimer();
  if (!text) {
    if (translatorOutput) translatorOutput.value = '';
    clearPendingTranslatorPopupTranslation();
    return;
  }
  if (!force && !translatorHangulRe.test(text)) {
    return;
  }
  if (!ws || ws.readyState !== WebSocket.OPEN) {
    if (force) showToast('Remote connection is not open', 'error');
    return;
  }
  if (!force && translatorPopupRequestText === text) return;
  translatorPopupRequestText = text;
  translatorPopupRequestId = `translate-${Date.now()}-${++translatorPopupSeq}`;
  const requestId = translatorPopupRequestId;
  if (translatorOutput) translatorOutput.value = '...';
  ws.send(JSON.stringify({
    type: 'translate_text',
    direction: 'ko_en',
    text,
    requestId,
  }));
  // 응답이 영영 안 오는 경우의 안전망. 여기서도 **글자 기억은 남긴다** - 지우면
  // 그 뒤 아무 입력이나 같은 글자를 다시 보낸다.
  window.setTimeout(
    () => clearPendingTranslatorPopupTranslation(text, requestId, {keepText: true}), 10000);
}

function scheduleTranslatorPopupTranslation() {
  clearTranslatorPopupTimer();
  // ⚠️ **조합 중이라고 막지 않는다**(사용자 제보 2026-08-29).
  //    한글 IME 는 마지막 음절의 조합을 공백·구두점·포커스 이동 전까지 **열어 둔다.**
  //    그래서 `보고있대` 를 치고 멈추면 `compositionend` 가 영영 안 와서, 마지막
  //    글자가 번역에 안 실렸다 - 화면에는 그 앞까지의 옛 번역이 남았다.
  //    `input` 은 조합 중에도 오고 그때 `value` 에는 조합 중인 글자가 이미 들어 있다.
  //    **멈춤(디바운스)이 곧 신호**다.
  if (!translatorPopup || translatorPopup.hidden) return;
  const text = translatorInput?.value?.trim() || '';
  if (!text) {
    if (translatorOutput) translatorOutput.value = '';
    clearPendingTranslatorPopupTranslation();
    return;
  }
  if (!translatorHangulRe.test(text)) return;
  // ⚠️ 음절이 **덜 만들어진 상태**에서는 쏘지 않는다. `대` 를 치는 중간은 `ㄷ`
  //    (호환 자모)인데, 그걸 보내면 엉뚱한 번역이 스쳤다가 바뀐다.
  // ⚠️ 그런데 `ㅋㅋ` `ㅠㅠ` `진짜 ㅋ` 은 **진짜 표현**이다. 끝 글자만 보면 그것까지
  //    영영 못 번역하게 막는다(Codex 리뷰 2026-08-29 MED). 그래서 **완성된 음절에
  //    바로 붙은 자모 하나**만 거른다 - 그게 조합 중인 모양이다.
  //      보고있ㄷ  -> 앞이 `있`(완성 음절) -> 조합 중 -> 안 보낸다
  //      ㅋㅋ / 진짜 ㅋㅋ -> 앞이 자모 -> 표현 -> 보낸다
  //      진짜 ㅋ  -> 앞이 공백 -> 표현 -> 보낸다
  if (/[가-힣][ㄱ-ㆎ]$/.test(text)) return;
  translatorPopupTimer = window.setTimeout(() => {
    translatorPopupTimer = null;
    requestTranslatorPopupTranslate({force: false});
  }, TRANSLATOR_AUTO_TRANSLATE_MS);
}

function onTranslationResult(message) {
  // /translate 작은 창이 보낸 것(slash-tr-…)은 그 창이 받는다 - 이 창(Translate)의 출력칸에 앉지 않는다
  if (quickTranslate?.onResult?.(message)) return;
  const requestId = String(message?.requestId || '');
  if (requestId && requestId !== translatorPopupRequestId) return;
  // ⚠️ **글자 기억은 남긴다.** 지우면 같은 글자가 다시 나간다(위 주석 참조).
  //    다시 시도하려면 [Translate] 버튼이 `force: true` 로 중복 검사를 지나간다.
  clearPendingTranslatorPopupTranslation('', requestId, {keepText: true});
  // ⚠️ 늦게 온 응답이 **지금 입력과 다른 글자**의 결과면 출력창에 쓰지 않는다.
  //    요청 ID 만 보면, 한글이 아닌 글자로 바꾼 뒤 옛 응답이 도착했을 때 그것이
  //    현재 입력의 번역인 척 앉는다(Codex 리뷰 2026-08-29 MED 5).
  const answered = String(message?.text || '');
  const current = translatorInput?.value?.trim() || '';
  if (answered && current && answered !== current) return;
  const translated = String(message?.translated || '');
  if (translatorOutput) translatorOutput.value = translated;
  if (!translated) showToast(message?.error || 'Translation failed', 'error');
}

async function copyTranslatorOutput() {
  const text = translatorOutput?.value || '';
  if (!text) return;
  try {
    await navigator.clipboard.writeText(text);
    showToast('Translation copied', 'success');
  } catch (error) {
    showToast('Clipboard copy failed', 'error');
  }
}

function insertTranslatorOutput() {
  const text = translatorOutput?.value || '';
  if (!text) return;
  const target = promptEdit || document.activeElement;
  if (!target || typeof target.setRangeText !== 'function') return;
  const start = Number.isFinite(target.selectionStart) ? target.selectionStart : target.value.length;
  const end = Number.isFinite(target.selectionEnd) ? target.selectionEnd : target.value.length;
  target.setRangeText(text, start, end, 'end');
  target.focus();
  onPromptAuthoredEdit();
}

// /translate 작은 창(사용자 지정 2026-10-01) - 메인 프롬프트의 캐럿 자리에 뜨고 번역을 그 자리에 넣는다. 번역은 이 창과 같은 길
// (WS translate_text) · 같은 규칙(멈춤 뒤에만 · 같은 글 재발사 금지 · 10초 안전망) - 번역기 백오프를 모두가 함께 탄다.
let quickTranslate = null;
import('./js/features/quickTranslate.mjs?v=20261001-slashpop2')
  .then(({createQuickTranslate}) => { quickTranslate = createQuickTranslate({getWs: () => ws, showToast}); })
  .catch(error => console.error('Failed to initialize quick translate', error));

if (translatorInput) {
  translatorInput.addEventListener('input', scheduleTranslatorPopupTranslation);
  // ⚠️ `compositionstart` 는 안 듣는다. 예전에는 거기서 예약을 취소했는데, 한글은
  //    조합이 안 끝나서 그 취소가 곧 "영영 안 나감" 이었다(사용자 제보 2026-08-29).
  //    조합 상태를 기억할 이유도 없어졌다 - 디바운스가 알아서 멈춤을 기다린다.
  //    `compositionend` 만 듣는다: 음절이 완성된 확실한 자리라 여기서 한 번 더 건다
  //    (뒤이어 오는 `input` 과 겹쳐도 중복 차단이 잡는다).
  translatorInput.addEventListener('compositionend', scheduleTranslatorPopupTranslation);
}

document.addEventListener('click', event => {
  if (
    fnMenu
    && !fnMenu.hidden
    && !fnMenu.contains(event.target)
    && !fnMenuTrigger?.contains(event.target)
  ) {
    closeFnMenu();
  }
});
document.addEventListener('keydown', event => {
  if (event.key !== 'Escape') return;
  closeFnMenu();
  if (translatorPopup && !translatorPopup.hidden) closeTranslatorPopup();
});
window.addEventListener('resize', () => {
  positionFnMenu();
  positionTranslatorPopup();
  // 뷰어가 넓어지면 퀵 패널도 자리를 옮긴다 - 그 아래 붙은 배지도 따라가야 한다.
  positionReferenceInsetBadge();
});

function currentPromptTabFromDom() {
  const activeButton = document.querySelector('.tab-btn.active[data-tab]');
  if (activeButton?.dataset?.tab) return activeButton.dataset.tab;
  const activePage = document.querySelector('.tab-page.active[id^="tab"]');
  if (activePage?.id) {
    const raw = activePage.id.slice(3);
    if (raw) return raw.charAt(0).toLowerCase() + raw.slice(1);
  }
  return activePromptTab || 'prompt';
}

function syncPromptTabStateFromDom() {
  activePromptTab = currentPromptTabFromDom();
  if (activePromptTab !== 'preset') clearPresetAutoGenTimer();
  if (eventPresetPanel) eventPresetPanel.setActiveTab(activePromptTab === 'preset');
  updateGenerateButtonMode();
}

// ---- Controls ----
// Interactive 조합을 남기고 생성한다. 스냅샷 id 를 요청에 실으면 백엔드가 결과
// 이미지로 384px 썸네일을 붙인다(core/headless_result_service.py).
//
// 기록은 **생성할 때만** 한다(사용자 결정) — 만들다 만 조합으로 목록이 더러워지지
// 않게. 기록이 실패해도 생성은 그대로 진행한다.
// 씬 카드에서 **작업판을 건드리지 않고** 한 장 뽑는다(사용자 지정 2026-08-12).
//
// 정식 경로(generateWithInteractiveSnapshot)를 그대로 탄다 - 그래야 Interactive
// 마커·시드 고정·Neg Fast·기록 배선이 전부 살아 있다. 다만 프롬프트와 캐릭터만
// **씬을 얹은 계산값**으로 덮는다. 프롬프트 상자(promptEdit)는 손대지 않는다 -
// 거기 쓰면 Interactive 를 끈 뒤에도 남아 다음 생성까지 따라간다.
async function generateSceneImmediate(body) {
  if (!interactivePanel?.getSceneGenerationPlan) return false;
  let plan = null;
  try { plan = interactivePanel.getSceneGenerationPlan(body); } catch (_) { plan = null; }
  if (!plan || !plan.prompt) return false;
  const negative = negEdit ? negEdit.value : '';
  const overrides = buildWebGenerationOverrides(plan.prompt, negative);
  // buildWebGenerationOverrides 는 **지금** 캐릭터로 채운다 - 씬 것으로 갈아끼운다.
  // 길이가 어긋나면 NAICharacterData 가 거부해 캐릭터가 조용히 사라지므로
  // 셋(characters/uc/positions)을 한 번에 다시 세운다.
  const rows = Array.isArray(plan.characters) ? plan.characters : [];
  if (rows.length) {
    overrides.characters = rows.map(r => String(r.prompt || ''));
    overrides.uc = rows.map(r => String(r.uc || ''));
    const positioned = rows.filter(r => r.center);
    if (positioned.length === rows.length) {
      overrides.character_positions = rows.map(r => ({
        x: Number(r.center.x), y: Number(r.center.y),
      }));
    } else {
      delete overrides.character_positions;
    }
  } else {
    delete overrides.characters;
    delete overrides.uc;
    delete overrides.character_positions;
  }
  // 기록도 **나간 그림 그대로** 남긴다 - 작업판을 읽으면 그 그림의 썸네일이
  // 엉뚱한 카드에 붙는다(Codex 8차 · 실측). 씬은 해시가 같아 그 카드가 갱신된다.
  return generateWithInteractiveSnapshot({
    prompt: plan.prompt,
    negative_prompt: negative,
    overrides,
  }, {
    fastNegative: plan.fastNegative,
    snapshotChars: plan.snapshotChars,
    sceneGlobals: plan.sceneGlobals,
    sceneChars: plan.sceneChars,
  });
}

async function generateWithInteractiveSnapshot(payload, resolved = null, {queue = false} = {}) {
  // `resolved` 가 오면 **이 요청은 이미 확정돼 있다**(씬 카드의 즉시 생성).
  // 아래 세 가지가 전부 '지금 작업판'을 읽으므로, 그대로 두면 고른 씬이 아니라
  // 작업판이 나가고 기록도 작업판으로 남는다(Codex 8차 · 실측: 구도 랜덤을 켜면
  // 씬 배경이 사라지고 내 배경이 나갔다).
  // 생성 중이거나 연결이 끊겼으면 기록도 하지 않는다. requestGenerate 가 어차피
  // 거부하는데 먼저 기록하면, 생성되지 않은 조합이 Assets 에 남는다
  // ("생성할 때만 기록" 계약 위반). 단축키는 버튼 비활성화를 우회하므로 실제로 닿는다.
  // 사람이 누른 것(`queue`)이고 쌓을 수 있는 자리면 생성 중이어도 통과한다 - 큐에 선다.
  if (generating && !(queue && canQueueGenerate())) return false;
  if (!ws || ws.readyState !== WebSocket.OPEN) return false;
  // 축 프리셋의 랜덤은 **여기서** 굴린다. renderPrompt 안에서 뽑으면 화면을 다시
  // 그릴 때마다 값이 바뀌어 무엇이 나갈지 알 수 없다 — 계약은 "생성 시 적용"이다.
  // 굴린 뒤에는 프롬프트가 달라졌으므로 overrides 까지 다시 만든다(안 그러면
  // 요청에 옛 프롬프트가 실린다).
  // **확정된 요청은 굴리지 않는다.** rollComposition() 은 작업판의 구도를 실제로
  // 바꾸고, 그 뒤 프롬프트를 promptEdit 값으로 통째로 갈아끼운다 - 씬이 통째로 날아간다.
  if (!resolved && interactivePanel?.isActive?.() && interactivePanel.rollComposition?.()) {
    const rolled = promptEdit.value;
    payload = {
      ...payload,
      prompt: rolled,
      overrides: buildWebGenerationOverrides(rolled, payload?.negative_prompt || ''),
    };
  }
  // Neg Fast — Negative 패널을 열지 않고 적어 둔 추가 네거티브를 뒤에 붙인다.
  // 프롬프트 상자를 건드리지 않고 **이 요청에만** 싣는다: 네거티브 박스에 써 넣으면
  // Interactive 를 끈 뒤에도 남아 다음 생성까지 따라간다.
  if (interactivePanel?.isActive?.()) {
    // 확정된 요청은 **그 씬의** 전역 네거티브를 쓴다(작업판 것이 아니다).
    const extraNeg = resolved
      ? String(resolved.fastNegative || '')
      : (interactivePanel.getFastNegative?.() || '');
    if (extraNeg) {
      const base = String(payload?.negative_prompt || '');
      const merged = base ? `${base}, ${extraNeg}` : extraNeg;
      payload = {...payload, negative_prompt: merged};
      if (payload.overrides) payload.overrides.negative_prompt = merged;
    }
  }
  // **백엔드 Auto Gen 루프를 끈다.** 이 마커는 core/auto_generation_flags.py 의
  // AUTO_GENERATE_SUPPRESSED_FLAGS 에 이미 등록돼 있어, 붙기만 하면 서버 쪽
  // 연쇄(_should_continue_auto_generation)가 멈춘다.
  //
  // 안 붙이면 서버가 Interactive 완료를 '일반 생성' 으로 보고 루프를 이어받는데,
  // 그 루프는 random_service.generate() 로 **완전히 새 랜덤 프롬프트**를 뽑는다 —
  // 블록으로 짠 구도가 두 번째 장부터 통째로 사라진다(실측 2026-08-07: 한 번
  // 누르고 200초 동안 26회 발화, 프롬프트 상자가 랜덤 프롬프트로 덮임).
  //
  // 백엔드에 apply_interactive_generation_gate() 가 있었지만 **아무도 부르지
  // 않았다** — 단위 테스트만 통과하고 있었다. 마커는 Studio(`studio_request`)와
  // 같은 방식으로 프론트가 붙인다.
  if (payload?.overrides && interactivePanel?.isActive?.()) {
    payload.overrides.interactive_mode_request = true;
    // 시드 고정 — Interactive 의 마지막 생성 시드를 그대로 다시 쓴다.
    // `seed_fixed` 도 함께 실어야 한다: 이 값이 없으면 서버 쪽 재추첨 가드가
    // 시드를 -1 로 되돌린다(generation_runner). 아직 한 장도 안 만들었으면
    // 잡아 둔 값이 없으니 평소대로 두고, 그 생성의 시드를 잡아 다음부터 쓴다.
    if (interactivePanel.isSeedLocked?.() && interactiveLastSeed != null) {
      payload.overrides.seed = interactiveLastSeed;
      payload.overrides.seed_fixed = true;
      // 해상도도 같이 묶는다. `random_resolution` 을 끄지 않으면 Rnd Res 가
      // 켜져 있을 때 서버가 다시 뽑아, 시드만 같고 크기가 달라진다 —
      // 그러면 구도가 그대로일 수 없다(사용자 지정).
      if (interactiveLastRes) {
        payload.overrides.width = interactiveLastRes.w;
        payload.overrides.height = interactiveLastRes.h;
        payload.overrides.resolution = `${interactiveLastRes.w} x ${interactiveLastRes.h}`;
        payload.overrides.random_resolution = false;
      }
    }
  }
  const overrides = payload && payload.overrides;
  if (overrides && interactiveAssetsPanel && interactivePanel?.isActive?.()) {
    let chars = [];
    // **이번 생성에 실제로 나간 캐릭터만** 기록한다(사용자 지정 2026-08-11).
    // 거르지 않았더니 빈 슬롯과 OFF 인 슬롯까지 카드가 됐다 — 자기가 없는 그림의
    // 썸네일을 달고 쌓인다(실측: C1 정상 + C2 빈 칸 -> 생성 1명인데 카드 2장).
    try {
      chars = resolved
        ? (resolved.snapshotChars || [])
        : (interactivePanel.getSnapshotChars?.({onlySent: true}) || []);
    } catch (_) { chars = []; }
    // 씬 값은 캐릭터 에셋에 싣지 않는다(사용자 결정 2026-08-07). 씬은 따로
    // 관리하고 그쪽에서 캐릭터 슬롯 캡처를 기록한다 — `getSnapshotGlobals()` 는
    // 그때 쓰려고 패널에 남겨 두었다.
    if (chars.length) {
      // 캐릭터 한 명이 에셋 하나 — id 가 여럿 온다. 그림은 한 장이라 백엔드가
      // 같은 썸네일을 전부에 붙인다(사용자 결정).
      const ids = await interactiveAssetsPanel.record(chars);
      if (ids && ids.length) overrides.interactive_snapshot_id = ids;
    }
    // 씬은 **생성 1회 = 1장**이다. 캐릭터가 0명이어도(배경만) 기록한다 —
    // 값어치가 없으면 백엔드가 건너뛰고 null 을 준다(구도 축만 든 카드 방지).
    if (interactiveScenePanel && interactivePanel?.getSceneGlobals) {
      try {
        const meta = resolved
          ? await interactiveScenePanel.record(resolved.sceneGlobals, resolved.sceneChars)
          : await interactiveScenePanel.record(
              interactivePanel.getSceneGlobals(), interactivePanel.getSceneChars());
        // 라우트가 `{scene: null}` 을 주면 안 쌓은 것이다 — 붙일 카드가 없으므로
        // id 를 싣지 않는다(실으면 백엔드가 없는 카드에 썸네일을 붙이려 한다).
        if (meta && meta.id) overrides.interactive_scene_id = [meta.id];
      } catch (_) { /* 기록 실패가 생성을 막지 않는다 */ }
    }
  }
  // 가드(생성 중 / WS 닫힘)는 requestGenerate 가 다시 본다 — await 사이에 상태가
  // 바뀌었어도 여기서 통과시키지 않는다.
  return requestGenerate(payload, {queue});
}

let _inpaintGenerateToastAt = 0;

function requestGenerate(payload = {}, {queue = false} = {}) {
  if (!ws || ws.readyState !== WebSocket.OPEN) return false;
  const queuing = generating && queue && canQueueGenerate();
  if (generating && !queuing) return false;
  // ⚠️ **여기가 목이다.** 예전에는 `send()` 에만 게이트를 걸었는데, Studio 탭과
  //    V5 Scene 은 `send()` 를 안 거치고 이 함수를 직접 부른다(deps 로 넘겨 받는다).
  //    세션이 살아 있는데 저기서 누르면 인페인트가 아니라 **일반 t2i** 가 나가
  //    엉뚱한 그림에 Anlas 를 쓴다(Codex 리뷰 2026-08-26).
  //    Interactive Auto Gen 도 결국 이리로 오므로 같은 문으로 막힌다 - 다만 타이머라
  //    같은 토스트가 쌓이지 않게 3초에 한 번만 말한다.
  if (virtualCharacterSession()) {
    const now = performance.now();
    if (now - _inpaintGenerateToastAt > 3000) {
      _inpaintGenerateToastAt = now;
      showToast('인페인트 세션 중에는 일반 생성이 나가지 않습니다 ([Inpaint] 를 쓰거나 세션을 닫으세요)', 'error');
    }
    return false;
  }
  flushPromptEngineeringEdits();
  // 캐릭터 칸에 친 글도 **먼저** 보낸다(0.5초 묶음 대기분). 서버는 이 요청을 큐에 넣는 순간의 캐릭터를 고정하므로,
  // 늦게 가면 방금 친 글이 아니라 그 앞 글이 이 장에 묶인다(Codex 리뷰 2026-11-02). 같은 소켓이라 순서가 지켜진다.
  flushPendingModuleEdit('character');
  if (promptSendTimer) { clearTimeout(promptSendTimer); promptSendTimer = null; }
  _localPromptDirty = false;
  const message = {type: 'generate', ...(payload && typeof payload === 'object' ? payload : {})};
  ws.send(JSON.stringify(message));
  // 쌓았으면 큐 패널을 잠깐 연다 - 거기서 [빼기]로 되돌릴 수 있다.
  if (queuing) queuePanel?.wake?.();
  return true;
}

function updateRandomStreamBadge(state) {
  // 스트림(스토리/수동 진행) 활성 시 Random 버튼에 현재 시퀀스 위치 (n/m)를 표시한다.
  // 1.5 모델: 수동 Random도 스텝을 전진시키므로 버튼은 절대 잠그지 않는다.
  const btn = document.getElementById('btnRnd');
  if (!btn) return;
  let textNode = null;
  btn.childNodes.forEach(node => {
    if (node.nodeType === 3 && node.textContent.trim()) textNode = node;
  });
  if (!textNode) {
    textNode = document.createTextNode(randomButtonLabel());
    btn.appendChild(textNode);
  }
  const active = state?.active === true || String(state?.active).toLowerCase() === 'true';
  const total = Number(state?.node_count) || 0;
  if (active && total > 0) {
    const position = ((Number(state?.current_index) || 0) % total) + 1;
    textNode.textContent = `${randomButtonLabel()} (${position}/${total})`;
  } else {
    textNode.textContent = randomButtonLabel();
  }
}

function runStorytellerCycle(request) {
  // One atomic command: the backend arms the cycle AND generates page 1 with these live
  // params server-side, so there is no separate "random" kick that could be skipped on the
  // preset tab or leave the cycle armed-but-idle on failure. `request` may be a bare count
  // or {count, steps} where steps is the authored 1.5-style step sequence.
  const req = (request && typeof request === 'object') ? request : {count: request};
  const pages = Math.max(1, parseInt(req.count, 10) || 1);
  const payload = {
    count: pages,
    overrides: _collectCurrentParams(),
    ratings: getActiveRatings(),
  };
  if (Array.isArray(req.steps) && req.steps.length) payload.steps = req.steps;
  setModuleParam('storyteller', 'run_cycle', JSON.stringify(payload));
}

function requestRandomPrompt({force = false, bootstrap = false, pressed = false} = {}) {
  flushPromptEngineeringEdits();
  if (window.eventMap?.isRandomLinkPending?.()) return false;
  if (window.eventMap?.isRandomLinked?.() && awaitingMyRandom) return false;
  if (activePromptTab === 'preset' && !window.eventMap?.isRandomLinked?.()) {
    if (!force) void randomizeFromPresetTab();
    return false;
  }
  if (!force && getOptionChecked('prompt_fixed')) {
    updateGenerateButtonMode();
    return false;
  }
  // Interactive 는 블록이 프롬프트를 조립한다 — Random 이 넣을 자리가 없다.
  // 버튼 비활성화만으로는 Alt+Enter 단축키가 이 함수를 직접 불러 새어 나간다
  // (2026-08-05 Codex 지적). **여기가 진짜 길목이다.** `force` 도 통과시키지 않는다.
  if (interactivePanel?.isActive?.()) {
    showToast('Interactive 모드에서는 Random 을 쓰지 않습니다', 'info');
    return false;
  }
  if (!ws || ws.readyState !== WebSocket.OPEN) return false;
  if (bootstrap) {
    ws.send(JSON.stringify({
      type: 'bootstrap_random',
      random_request_id: createRandomRequestId(),
      ratings: getActiveRatings(),
      overrides: _collectCurrentParams(),
    }));
    return true;
  }
  if (promptSendTimer) {
    clearTimeout(promptSendTimer);
    promptSendTimer = null;
  }
  // ⚠️ 걸려 있던 **네거티브 편집은 버리지 않고 먼저 보낸다.** 메인 프롬프트의 대기분은 Random 이 칸을 덮으니
  //    버려도 되지만, 네거티브는 Random 뒤의 생성(Auto Gen · '랜덤을 누를 때 생성')이 **서버가 가진 값**으로
  //    나간다 - 고치고 0.5초 안에 Random 을 누르면 옛 네거티브로 생성됐다(Codex 리뷰 2026-10-10 · 유료면 그대로 소모).
  //    같은 소켓이라 이 글이 Random 보다 먼저 닿는다. 메인 프롬프트에는 편집 표식을 달지 않는다(프리셋에 굳지 않게).
  if (_negativeUserDirty && !inpaintOwnsPromptBox()) {
    const heldPrompt = promptTextForSave();
    ws.send(JSON.stringify({
      type: 'set_prompt',
      prompt: heldPrompt,
      negative_prompt: negEdit.value,
      origin: 'edit',
      negative_preset: _negativeDirtyPreset,
    }));
    _lastSentPromptValue = heldPrompt;
    _negativeUserDirty = false;
  }
  _localPromptDirty = false;
  if (pressed) { try { window.draftMode?.armPeek?.(); } catch (_) {} }   // DR Random 을 눌렀다 - 뽑힌 글을 잠깐 보여 준다
  btnRnd.disabled = true;
  awaitingMyRandom = true;
  pendingRandomRequestId = createRandomRequestId();
  if (window._randomTimeout) clearTimeout(window._randomTimeout);
  // Auto Boost 가 켜져 있으면 백엔드가 prompt_generated 를 보내기 전에 앱 내장 모델로 다시 쓴다 — 모델 로드 포함 첫 회는
  // 수십 초, 엔진 제한시간 60초. 그 안에서 버튼을 풀어 주지 않는다(평소 Random 은 2초). 토글 이름(ollama_auto_boost)은
  // Ollama 시절 것 그대로다(세션 전용 키 — 바꾸면 서버 · 화면을 함께 바꿔야 한다).
  const boostArmed = !!(lastPromptEngineeringState && lastPromptEngineeringState.ollama_auto_boost);
  const randomSafetyTimeoutMs = window.eventMap?.isRandomLinked?.() ? 30000 : (boostArmed ? 65000 : 2000);
  // Random 버튼에 boost 재작성 경과시간을 실시간 표시(Generate 버튼처럼).
  if (boostArmed) startRndTimer();
  window._randomTimeout = setTimeout(() => {
    if (awaitingMyRandom) {
      unlockRandomButton({clearRequest: false});
    }
  }, randomSafetyTimeoutMs);
  ws.send(JSON.stringify({
    type: 'random',
    random_request_id: pendingRandomRequestId,
    ratings: getActiveRatings(),
    overrides: _collectCurrentParams(),
    // 사람이 Prompt 탭의 Random(단추 · Alt+Enter)을 눌렀다는 표. 서버가 이 표가 있을 때만
    // '랜덤을 누를 때 생성합니다'(세션 옵션)를 건다 - 첫 실행의 Random 에는 붙지 않는다(이벤트 맵 연동 중의
    // Random 단추에는 붙는다 - 사용자 지시 2026-10-11).
    ...(pressed ? {pressed: true} : {}),
  }));
  return true;
}

function scheduleInitialRandomPrompt(delay = 350) {
  if (initialRandomPromptIssued) return;
  if (!sessionBootstrapReceived) return;
  if (initialRandomPromptTimer) clearTimeout(initialRandomPromptTimer);
  initialRandomPromptTimer = setTimeout(() => {
    initialRandomPromptTimer = null;
    if (initialRandomPromptIssued) return;
    if (!ws || ws.readyState !== WebSocket.OPEN) return;
    if (generating || awaitingMyRandom || pendingRandomRequestId) return;
    if (String(promptEdit?.value || '').trim()) {
      initialRandomPromptIssued = true;
      return;
    }
    initialRandomPromptIssued = true;
    requestRandomPrompt({force: true, bootstrap: true});
  }, Math.max(0, Number(delay) || 0));
}

/** 큰 Generate 버튼과 그 단축키(Ctrl+Enter)**만** 지나는 입구.
 *
 *  ⚠️ 이 갈림길을 `send()` 안에 두면 안 된다. `send('generate')` 는 Interactive 의
 *     **Auto Gen 루프**도 쓰는데(interactivePanel 의 `generateNow`/`requestGeneration`),
 *     거기서 인페인트로 돌려 버리면 타이머가 도는 대로 유료 인페인트가 반복 발사된다.
 *     "버튼을 눌렀다" 와 "무언가가 생성을 요청했다" 는 다른 일이다.
 */
/** "인페인트를 열어 달라고 했다" 는 표를 세운다.
 *
 *  ⚠️ **시간이 지나면 스스로 내려간다.** WS 경로는 실패하면 토스트만 오고
 *     module_state 는 안 온다(예: 작업 중인 세션이 있어 거절될 때). 표가 남아 있으면
 *     그 뒤 **아무 img2img 상태**나 도착했을 때 엉뚱한 화면이 열린다
 *     (Codex 리뷰 2026-08-27).
 */
function armImg2ImgSurface() {
  pendingImg2ImgSurface = true;
  pendingImg2ImgSurfaceFromWindow = Number(moduleStateCache.get('img2img')?.window_id ?? -1);
  clearTimeout(pendingImg2ImgSurfaceTimer);
  // ⚠️ 예전에는 **6초 시계**가 판정이었다 - 백엔드가 큰 그림을 옮기느라 늦으면
  //    성공한 세션을 그대로 버려, 세션은 살아 있는데 캔버스가 안 떴다(Codex
  //    2026-08-28). 이제 판정은 위의 세션 번호가 하고, 시계는 **마지막 안전망**일
  //    뿐이라 넉넉히 잡는다(표가 영영 남아 엉뚱한 세션을 가로채는 것만 막는다).
  pendingImg2ImgSurfaceTimer = setTimeout(() => {
    pendingImg2ImgSurface = false;
    pendingImg2ImgSurfaceFromWindow = -1;
  }, 60000);
}

// 모바일에서 PROMPT/PARAMS/MODULES 서랍을 접는다(사용자 지정 2026-08-29).
// 좁은 화면에서는 이 서랍이 결과를 통째로 덮어, 누른 뒤에도 무엇이 나왔는지 못 본다.
//
// ⚠️ 거는 자리는 **버튼이 부르는 함수**다. 두 버튼은 각각 입구가 둘이라
//    (버튼 onclick · 단축키 CTRL/ALT+ENTER) 버튼에만 걸면 단축키로 샌다 -
//    `generateAction()` / `send('random')` 이 둘 다 지나는 목이다.
// ⚠️ 데스크톱은 모듈 쪽에서 스스로 물러난다(`closeForMobile` 의 mediaQuery 가드).
function collapsePromptDrawerForMobile() {
  try { promptDrawerControl?.closeForMobile?.(); } catch (_) {}
}

function generateAction() {
  collapsePromptDrawerForMobile();
  // 더블클릭·단축키 두 번이 두 장이 되지 않게(생성 중에도 쌓을 수 있게 된 뒤로는 돈이다).
  const now = performance.now();
  if (now - lastHumanGenerateAt < 150) return;
  lastHumanGenerateAt = now;
  // Assets 신 사양(V5) 창이 떠 있으면 Generate 는 그 창의 시험 생성이다(사용자 승인 2026-10-11).
  // **사람이 누른 길에만** 건다 - 자동 반복이 부르는 `send('generate')` 까지 가로채면
  // 시험 생성이 줄줄이 나간다. 덮개가 내려가 있으면 false 라 아래로 그대로 흐른다.
  if (characterBuilderV5Control?.generate?.()) return;
  // Presets 탭(덮개)이 떠 있으면 Generate 단축키는 벤치의 [N장 생성 | 중지] 다 - 사람이 누른 길에만.
  if (presetBenchControl?.generate?.()) return;
  if (virtualCharacterSession()) {
    // ⚠️ 도크의 [인페인트 생성] 과 **같은 함수**를 부른다. 예전에는 여기서 가드만
    //    빌려 쓰고 생성은 직접 불렀는데, 그러다 `flushTransforms()` 를 빠뜨려
    //    **옛 배치로 유료 요청**이 나갔다(Codex 리뷰 2026-08-27).
    inpaintCanvasControl?.generate?.();
    return;
  }
  // **사람이 눌렀다** 는 표 - 이 표가 있을 때만 생성 중에도 큐에 쌓는다. 자동 반복
  // (Interactive Auto Gen · 반응형 · V5 Scene · Studio)은 표 없이 오므로 예전처럼 한 장씩.
  send('generate', {queue: true});
}

function send(cmd, options = {}) {
  // Random 은 출처를 가리지 않고 막는다 - 세션 중에 프롬프트를 새로 굴릴 이유가 없다.
  if (cmd === 'random' && virtualCharacterSession()) {
    showToast('인페인트 세션 중에는 Random 을 쓸 수 없습니다 (세션 닫기 후 사용)', 'error');
    return;
  }
  // Random 버튼(과 그 단축키)도 서랍을 접는다. Generate 쪽은 `generateAction()` 이
  // 이미 접었으므로 여기서 `cmd === 'generate'` 는 안 본다 - 그러면 화면을 거치지
  // 않는 다른 `send('generate')` 호출까지 서랍을 건드리게 된다.
  if (cmd === 'random') collapsePromptDrawerForMobile();
  if (cmd === 'generate') {
    // Sequence 탭에서 그룹 팝업을 보고 있으면 메인 Generate = 그 그룹의 '연속 생성'(req1).
    // 이벤트 미선택 상태로 Generate 를 누르면 일반 프롬프트가 생성돼 혼동을 주므로, 적색
    // 토스트로 안내하고 요청을 스킵한다(일반 생성 폴백 차단). Auto Gen(백엔드 연속 루프)은
    // 이 수동 Generate 분기를 타지 않으므로 영향 없음.
    if (activePromptTab === 'sequence') {
      // 메인 Generate = 고른 이야기(사용자 2026-10-18 - 항목을 누르면 고른다 · 단추 글자 `#id Generate`).
      if (sequencePresetControl?.hasSelection?.()) {
        sequencePresetControl.generateSelected();
      } else {
        showToast('시퀀스에서는 항목을 눌러 고른 뒤 Generate 를 누르거나, [생성] · SEQ Random (생성) 을 눌러 주세요.', 'error');
      }
      return;
    }
    if (activePromptTab === 'isequence') {
      if (inpaintSequenceControl?.hasOpenGroup?.()) {
        inpaintSequenceControl.generateOpenGroup();
      } else {
        showToast('I.Sequence 에서는 Generate 대신 Random 버튼을 누르거나, 생성할 이벤트를 선택한 뒤 Generate를 눌러주세요.', 'error');
      }
      return;
    }
    if (activePromptTab === 'preset') {
      void generateFromPresetTab();
      return;
    }
    if (!ws || ws.readyState !== WebSocket.OPEN) return;
    const sendGenerate = () => {
      const prompt = promptEdit.value;
      const negative = negEdit.value;
      void generateWithInteractiveSnapshot({
        prompt,
        negative_prompt: negative,
        overrides: buildWebGenerationOverrides(prompt, negative),
      }, null, {queue: !!options.queue});
    };
    // Draft: 방금 고친 prefix / postfix / Extra 가 저장 · 재조립될 때까지 기다린 뒤 보낸다 - 안 기다리면 판에는 새 글이
    // 보이는데 생성은 옛 글로 나간다(Codex 리뷰 2026-11-12). 못 끝내면 보내지 않는다(알림은 settle 이 한다).
    if (window.draftMode?.needsSettle?.()) {
      void window.draftMode.settle().then(ok => {
        if (ok && ws && ws.readyState === WebSocket.OPEN) sendGenerate();
      });
      return;
    }
    sendGenerate();
    return;
  }
  if (cmd === 'random') {
    // Sequence 탭의 Random 은 이벤트 맵 연결(EV · ST)보다 먼저다(사용자 2026-10-18 - 스테이징이 연결돼 있으면 SEQ 탭에서도
    // ST Random 이 나갔다). 시퀀스는 검색 풀도 안 쓴다 - 풀 로딩 차단보다도 앞에 둔다.
    if (activePromptTab === 'sequence' && sequencePresetControl?.randomGenerate) {
      sequencePresetControl.randomGenerate();
      return;
    }
    if (window.eventMap?.isRandomLinked?.() || window.eventMap?.isRandomLinkPending?.()) {
      // 이벤트 맵이 Random 을 쥐고 있을 때도 **사람이 누른 Random** 이다 - '랜덤을 누를 때 생성합니다' 가 여기에도
      // 걸린다(사용자 지시 2026-10-11). 답을 기다리는 중의 재입력은 `requestRandomPrompt` 가 스스로 버린다.
      requestRandomPrompt({pressed: true});
      return;
    }
    // Pool still loading (chunk load / parquet load-merge-upload) → block Random
    // (covers the ALT+ENTER shortcut, which bypasses the button's pointer-events).
    if (poolLoad.isActive()) {
      showToast('검색 풀을 불러오는 중입니다. 완료 후 다시 시도해주세요.', 'error');
      return;
    }
    if (activePromptTab === 'isequence' && inpaintSequenceControl?.randomGenerate) {
      inpaintSequenceControl.randomGenerate();
      return;
    }
    // 앞서 누른 Random 의 답을 기다리는 중이면 또 보내지 않는다. 단추는 그동안 꺼져 있지만 단축키는 이 함수를
    // 직접 부른다 - 누를 때마다 새 Random 이 나가고, Random 뒤에 생성이 붙는 설정(Auto Gen · '랜덤을 누를 때
    // 생성')이면 그 수만큼 생성이 쌓였다(Codex 리뷰 2026-10-10).
    if (awaitingMyRandom) return;
    requestRandomPrompt({pressed: true});
    return;
  }
  if (!ws || ws.readyState !== WebSocket.OPEN) return;
  ws.send(cmd);
}

function setGen(v) {
  const next = Boolean(v);
  if (generating === next) {
    if (next) {
      btnGen.disabled = !canQueueGenerate();
      btnGen.classList.add('generating');
      if (!genTimer && genStartTime > 0) startGenTimer();
    } else {
      updateGenerateButtonMode();
    }
    if (resultEnhance) resultEnhance.update();
    return;
  }
  const wasGenerating = generating;
  generating = next;
  // 인페인트 도크의 [인페인트 생성] 도 이 상태를 따라 잠긴다 - 다시 그려야 보인다
  // (사용자 지정 2026-08-29). 서버 에코(`can_generate`)는 한 박자 늦어 연타를 못 막는다.
  try { inpaintCanvasControl?.render?.(); } catch (_) {}
  // 새 생성이 시작됐다 — 직전 성공 표시를 내린다. 안 내리면 실패로 끝나도
  // 옛 true 가 남아 다음 장을 예약한다.
  if (next) lastGenerationOk = false;
  // 반응형 생성: 생성 중에 쌓인 변화를 **여기서 한 번만** 낸다(큐잉 아님).
  // 반응형이 냈으면 Auto Gen 반복은 건너뛴다 — 둘 다 내면 두 장이 나간다.
  // ⚠️ **큐가 빌 때만** 잇는다 - 사람이 쌓아 둔 장이 남았는데 한 장 끝날 때마다 잇면
  //    그 사이로 시키지 않은 장이 끼어든다(서버 Auto Gen 과 같은 규칙: 큐 먼저).
  //    마지막 장이 끝날 때 queuePending 이 0 이 되어 그때 한 번 잇는다.
  if (wasGenerating && !next && !lastGenerationHistoryStop && queuePending === 0 && interactivePanel?.notifyGenerationDone) {
    setTimeout(() => {
      const fired = interactivePanel.notifyGenerationDone();
      if (!fired) scheduleInteractiveAutoGen();
    }, 0);
  } else if (wasGenerating && !next && !lastGenerationHistoryStop && queuePending === 0) {
    setTimeout(scheduleInteractiveAutoGen, 0);
  }
  // V5 Scene 연속 생성: 한 장이 **성공으로** 끝나면 다음 컷을 불러오고 또 낸다.
  // 성공 판정은 위 `lastGenerationOk` 를 그대로 쓴다 - 실패·큐잉도 `is_generating:false`
  // 로 오므로 가르지 않으면 실패한 요청을 영원히 다시 보낸다(Interactive 와 같은 함정).
  if (wasGenerating && !next && v5SceneControl?.notifyGenerationDone) {
    setTimeout(() => v5SceneControl.notifyGenerationDone(lastGenerationOk, lastGenerationRunTag, lastGenerationQuotaStop), 0);
  }
  if (v5SceneControl?.setGeneratingStatus) v5SceneControl.setGeneratingStatus(next);
  if (studioTabControl) studioTabControl.handleGenerationStatus(next);
  if (eventPresetPanel?.setGeneratingStatus) eventPresetPanel.setGeneratingStatus(next);
  btnGen.disabled = next && !canQueueGenerate();
  // 관리형 ANIMA 엔진이 켜지는 사이에 끝난 장(실패 · 취소)은 생성 시간이 아니다 — 진행 막대 예상치에 넣지 않는다
  const engineWait = animaEngineStarting;
  stopAnimaEngineWatch();
  if (next) {
    genStartTime = Date.now();
    btnGen.classList.add('generating');
    startGenTimer();
    startProgress();
    if (isAnimaManagedMode()) watchAnimaEngineStart(animaEngineWatchSeq);
    // 외부 ComfyUI - 생성이 도는 동안 서버 출력. Settings 에서 켠 사람만(기본 꺼짐, 사용자 지시 10-07).
    else if (isExternalComfyMode() && getOptionChecked('show_comfyui_server_console')) comfyServerConsole?.start?.();
  } else {
    if (genStartTime > 0 && !engineWait) {
      const dur = Date.now() - genStartTime;
      if (dur > 500) { // ignore sub-500ms (errors/cancels)
        genDurations.push(dur);
        if (genDurations.length > 5) genDurations.shift();
      }
    }
    btnGen.classList.remove('generating');
    stopGenTimer();
    finishProgress();
    updateGenerateButtonMode();
    animaEngineConsole?.release?.();   // 켜기 전에 끝난 생성(실패 · 취소)이면 콘솔이 스스로 닫는다
    comfyServerConsole?.finish?.(lastGenerationOk);   // 성공이면 '완료' 뒤 닫히고, 실패면 출력을 남긴다
  }
  if (resultEnhance) resultEnhance.update();
}

/** Prompt Fixed 가 수동 [Random] 을 막는가. Draft 중에는 막지 않는다 - Draft 의 [Random] 은 늘 새로 뽑고(D12)
 *  Prompt Fixed 는 Auto Gen 의 반복만 정한다. */
function promptFixedHoldsRandom() {
  return getOptionChecked('prompt_fixed') && !window.draftMode?.isActive?.();
}

function updateGenerateButtonMode() {
  if (!btnGen) return;
  const presetMode = activePromptTab === 'preset';
  btnGen.classList.toggle('preset-mode', presetMode);
  if (btnRnd) {
    const promptFixed = promptFixedHoldsRandom();
    // Sequence 탭은 이벤트 맵 연결을 기다리지 않는다 - 그 탭의 Random 은 시퀀스 것이다.
    const linkPending = activePromptTab !== 'sequence' && window.eventMap?.isRandomLinkPending?.();
    btnRnd.disabled = linkPending || (presetMode && !window.eventMap?.isRandomLinked?.()
      ? (promptFixed || !!presetGenerationPending || generating || !eventPresetPanel?.canRandomize?.())
      : (promptFixed || awaitingMyRandom));
    if (!rndTimer) btnRnd.innerHTML = randomButtonHtml();
  }
  if (!generating) {
    const promptFixed = getOptionChecked('prompt_fixed');
    btnGen.disabled = presetMode
      ? (promptFixed || !!presetGenerationPending || !eventPresetPanel?.canGenerate?.())
      : false;
    btnGen.innerHTML = genButtonHtml(generateButtonLabel());
  } else {
    // 생성 중에 탭을 옮기면 쌓을 수 있는 자리인지가 바뀐다(프리셋·시퀀스 탭은 못 쌓는다).
    btnGen.disabled = !canQueueGenerate();
  }
  // ⚠️ 위에서 innerHTML 을 통째로 다시 쓰고 Random 도 다시 켠다 - 인페인트 세션의
  //    잠금이 여기서 말없이 벗겨졌다(탭을 옮기기만 해도 라벨이 `Generate` 로 되돌아감).
  //    이 함수가 화면을 손보는 마지막 자리이므로 여기서 다시 건다.
  //    (잠금 해제 쪽에서 나를 부른 경우에는 되부르지 않는다 - 서로 부르게 된다.)
  if (!_inpaintLockRecomputing) applyInpaintSessionLock();
  // 입력창의 주인도 같은 신호로 바뀐다 - 자리를 따로 두면 한쪽만 도는 날이 온다.
  applyVirtualMainPrompt();
}

function clearPresetGenerationOptions({autoGenerate = true} = {}) {
  if (autoGenerate && getOptionChecked('auto_generate')) setOption('auto_generate', false);
  if (getOptionChecked('wildcard_standalone')) setOption('wildcard_standalone', false);
}

function clearPresetAutoGenTimer() {
  presetAutoGenToken += 1;
  if (presetAutoGenTimer) {
    window.clearTimeout(presetAutoGenTimer);
    presetAutoGenTimer = null;
  }
}

function presetAutoGenConditionsHold(token = null, {requireIdle = false} = {}) {
  if (token !== null && token !== presetAutoGenToken) return false;
  if (activePromptTab !== 'preset') return false;
  if (!getOptionChecked('auto_generate')) return false;
  if (getOptionChecked('prompt_fixed')) return false;
  if (!eventPresetPanel?.canRandomize?.()) return false;
  if (requireIdle && (!!presetGenerationPending || busyForLoops())) return false;
  return true;
}

function maybeContinuePresetAutoGen() {
  clearPresetAutoGenTimer();
  if (!presetAutoGenConditionsHold()) return;
  const token = ++presetAutoGenToken;
  presetAutoGenTimer = window.setTimeout(() => {
    presetAutoGenTimer = null;
    if (!presetAutoGenConditionsHold(token, {requireIdle: true})) return;
    void randomizeFromPresetTab({continuationToken: token});
  }, 250);
}

async function generateFromPresetTab() {
  if (getOptionChecked('prompt_fixed') || !!presetGenerationPending || generating) {
    updateGenerateButtonMode();
    return;
  }
  if (!eventPresetPanel?.canGenerate?.()) {
    updateGenerateButtonMode();
    return;
  }
  clearPresetGenerationOptions({autoGenerate: false});
  presetGenerationPending = {requestId: ''};
  updateGenerateButtonMode();
  const requested = await eventPresetPanel.generateCurrentPreset();
  if (requested?.requestId) presetGenerationPending = {requestId: requested.requestId};
  else presetGenerationPending = null;
  updateGenerateButtonMode();
}

async function randomizeFromPresetTab({continuationToken = null} = {}) {
  const isContinuation = continuationToken !== null;
  if (!isContinuation) clearPresetAutoGenTimer();
  if (isContinuation && !presetAutoGenConditionsHold(continuationToken, {requireIdle: true})) {
    updateGenerateButtonMode();
    return;
  }
  if (getOptionChecked('prompt_fixed') || !!presetGenerationPending || generating) {
    updateGenerateButtonMode();
    return;
  }
  btnRnd.disabled = true;
  try {
    const changed = await eventPresetPanel?.randomizeCurrentCategory?.();
    if (!changed) {
      showToast(eventPresetPanel?.randomizeUnavailableMessage?.() || '랜덤 선택 가능한 Preset이 없습니다.', 'error');
    } else if (isContinuation) {
      if (presetAutoGenConditionsHold(continuationToken, {requireIdle: true})) {
        await generateFromPresetTab();
      }
    } else if (getOptionChecked('auto_generate')) {
      await generateFromPresetTab();
    }
  } catch (error) {
    showToast(error?.message || 'Event Preset 랜덤 생성에 실패했습니다.', 'error');
  } finally {
    updateGenerateButtonMode();
  }
}

function onEventPresetGenerationError(message = {}) {
  const requestId = String(message.requestId || '');
  const pendingRequestId = String(presetGenerationPending?.requestId || '');
  if (!presetGenerationPending || !pendingRequestId || requestId === pendingRequestId) {
    presetGenerationPending = null;
    updateGenerateButtonMode();
  }
  showToast(message.message || 'Event Preset generation failed', 'error');
}

function startGenTimer() {
  stopGenTimer();
  genTimer = setInterval(() => {
    const elapsed = ((Date.now() - genStartTime) / 1000).toFixed(1);
    btnGen.innerHTML = genButtonHtml(animaEngineStarting ? `엔진 켜는 중 · ${elapsed}s` : `${elapsed}s`);
  }, 100);
}

function stopGenTimer() {
  if (genTimer) { clearInterval(genTimer); genTimer = null; }
}

// ---- 관리형 ANIMA: 꺼진 엔진은 생성이 켠다 ----
// 기동에 수십 초가 걸리는데 버튼에 경과 시간만 돌아 멈춘 것처럼 보였다(통합 시험 2026-09-27 — 자동 끄기가
// 기본 30분이라 자주 겪는다). 생성이 시작되면 엔진 상태를 읽어, 켜지는 동안은 버튼에 "엔진 켜는 중" 을 붙이고
// 진행 막대를 세운다. 켜지면 그때부터 생성 시간을 다시 잰다 — 기동 시간이 genDurations 에 섞이면 다음 장들의
// 막대가 늦게 찬다. 남은 시간은 쓰지 않는다(화면에 예상 시간 금지).
const ANIMA_ENGINE_POLL_MS = 1000;
let animaEngineStarting = false;
let animaEngineWatchSeq = 0;
let animaEngineWatchTimer = null;

function stopAnimaEngineWatch() {
  animaEngineWatchSeq += 1;
  clearTimeout(animaEngineWatchTimer);
  animaEngineWatchTimer = null;
  animaEngineStarting = false;
}

async function watchAnimaEngineStart(seq) {
  let state = '';
  try {
    const response = await fetch('/api/anima-engine/status', {cache: 'no-store'});
    if (response.ok) state = String((await response.json())?.engine?.state || '');
  } catch (_) {}   // 못 읽었으면 다음 차례에 다시 읽는다
  if (seq !== animaEngineWatchSeq || !generating) return;   // 그 사이 생성이 끝났거나 다음 장이 시작됐다
  if (state === 'running') {
    if (animaEngineStarting) {
      animaEngineStarting = false;
      genStartTime = Date.now();
      startProgress();
    }
    return;
  }
  // stopped · starting · stopping(자동 끄기와 겹침) · crashed(한 번 다시 켠다) — 어느 쪽이든 이 장이 엔진을 켠다
  if (state && !animaEngineStarting) {
    animaEngineStarting = true;
    holdProgress();
    showToast('ANIMA 엔진을 켜는 중입니다 — 켜지면 이어서 생성합니다', 'info');
    animaEngineConsole?.show();   // ComfyUI 가 적는 것을 결과 칸 아래에 - 켜지면 스스로 닫힌다
  }
  animaEngineWatchTimer = setTimeout(() => watchAnimaEngineStart(seq), ANIMA_ENGINE_POLL_MS);
}

// Auto Boost ON 일 때 Random 버튼 경과시간 — Generate 버튼과 동일 패턴.
function startRndTimer() {
  stopRndTimer();
  rndStartTime = Date.now();
  rndTimer = setInterval(() => {
    const elapsed = ((Date.now() - rndStartTime) / 1000).toFixed(1);
    if (btnRnd) btnRnd.innerHTML = `<span class="shortcut-hint">ALT + ENTER</span>${elapsed}s`;
  }, 100);
}

function stopRndTimer() {
  if (rndTimer) {
    clearInterval(rndTimer);
    rndTimer = null;
    if (btnRnd) btnRnd.innerHTML = randomButtonHtml();
  }
}

/** Random 버튼의 **기본 글자**. 이벤트 맵의 지금 조합에 연결돼 있으면 EV Random, 스테이징 풀에 연결돼 있으면
 *  ST Random(사용자 지시 2026-10-14).
 *  ⚠️ 버튼 글자를 쓰는 자리가 둘이다(여기 · 스트림 배지). 리터럴 'Random' 을 쓰면 연결 표시가 지워진다. */
function randomButtonLabel() {
  // Sequence 탭의 Random 은 매칭 전체에서 이야기 하나를 골라 바로 생성한다(사용자 2026-10-18). 이벤트 맵이 Random 을
  // 쥐고 있어도 이 탭에서는 시퀀스가 먼저 받는다(`send('random')`) - 글자도 그 순서를 따른다.
  if (activePromptTab === 'sequence') return 'SEQ Random (생성)';
  if (!window.eventMap?.isRandomLinked?.()) return 'Random';
  const linkMode = window.eventMap.randomLinkMode?.();
  if (linkMode === 'draft') return 'DR Random';
  return linkMode === 'staging' ? 'ST Random' : 'EV Random';
}

/** Generate 버튼의 **기본 글자**. Sequence 탭에서 고른 이야기가 있으면 `#번호 Generate`(사용자 2026-10-18). */
function generateButtonLabel() {
  const seqId = activePromptTab === 'sequence' ? sequencePresetControl?.selectedGroupId?.() : 0;
  return seqId ? `#${seqId} Generate` : 'Generate';
}

function randomButtonHtml() {
  return `<span class="shortcut-hint">ALT + ENTER</span>${randomButtonLabel()}`;
}

// ---- Generation Progress Bar ----
function startProgress() {
  if (generationProgress) generationProgress.start();
}

function finishProgress() {
  if (generationProgress) generationProgress.finish();
}

function holdProgress() {
  if (generationProgress?.hold) generationProgress.hold();
}

// ---- Options sync ----
function getOptionChecked(key) {
  const control = optBoxes[key];
  return !!(control && control.dataset.checked === 'true');
}

function applyOptionState(key, value, options = {}) {
  const control = optBoxes[key];
  if (!control) return false;
  const next = !!value;
  const clearPending = options.clearPending !== false;
  control.dataset.checked = next ? 'true' : 'false';
  control.classList.toggle('is-on', next);
  if (clearPending) {
    delete pendingOptionValues[key];
    control.classList.remove('is-pending');
  }
  control.setAttribute('aria-pressed', next ? 'true' : 'false');

  // Auto Gen 이 켜졌다 - 작가 패널은 예전 사양(보이는 그림의 작가)으로 돌아간다(사용자 지정 2026-11-14).
  if (key === 'auto_generate' && next) setPendingLinkArtist(null);
  if (key === 'auto_generate' && !next) {
    clearPresetAutoGenTimer();
    cancelInteractiveAutoGen();   // 딜레이 대기 중이었으면 그것도 접는다
  }
  if (key === 'prompt_fixed') {
    btnRnd.disabled = next;
    btnRnd.style.opacity = next ? '0.4' : '';
    updateGenerateButtonMode();
  }
  if (key === 'prompt_fixed' || key === 'wildcard_standalone') {
    syncRatingBarVisibility();
  }
  if (key === 'hide_event_map_button') {
    // 단추만 감춘다 - Ctrl+E 는 그대로 둔다(사용자 지시 2026-09-13).
    // ⚠️ `.em-tab` 이 display:inline-flex 라 [hidden] 만으로는 안 사라진다 - style.css 에 짝 규칙이 있다.
    const emTab = document.getElementById('eventMapTab');
    if (emTab) emTab.hidden = next;
  }
  if (key === 'hide_staging_button') {
    // S 는 스테이징 · 저장된 조합이 있을 때만 보이므로 감추는 판단은 S 창이 한 곳에서 한다(paintTab 이 이 옵션을 읽는다).
    // 숨겨도 이벤트 맵 [스테이징] 옆 숫자 단추로 연다(사용자 지시 2026-10-14).
    window.eventStaging?.paintTab?.();
  }
  if (key === 'hide_assist_button') {
    // A 탭도 같은 뜻 - 단추만 감추고 Ctrl+O 는 그대로 둔다(사용자 지시 2026-09-30). A 도 `.em-tab` 이라 같은 짝 규칙이 감춘다.
    const asTab = document.getElementById('assistTab');
    if (asTab) asTab.hidden = next;
  }
  // 팝업 안의 옵션은 닫혀 있으면 안 보인다 - 켜져 있다는 것을 톱니 단추가 알린다.
  if (optionExtras?.owns(key)) optionExtras.paint();
  if (key === 'disable_tag_autocomplete' || key === 'disable_tag_autocomplete_remote') {
    // 원격 짝은 본 토글이 켜졌을 때만 뜻이 있다 - 꺼져 있으면 잠근다(값은 그대로 둔다).
    const remote = optBoxes.disable_tag_autocomplete_remote;
    if (remote) remote.disabled = !getOptionChecked('disable_tag_autocomplete');
    paintTouchPlacementSetting();
    tagAssist?.refreshAutocompleteSetting?.();
  }
  if (key === 'show_comfyui_server_console' && !next) {
    // 끄면 지금 떠 있는 것(실패로 남겨 둔 것 포함)도 닫는다 - 다음 Generate 부터가 아니라 바로.
    comfyServerConsole?.hide?.();
  }
  return true;
}

function markOptionPending(key, pending) {
  const control = optBoxes[key];
  if (pending) pendingOptionValues[key] = getOptionChecked(key);
  else delete pendingOptionValues[key];
  if (control) control.classList.toggle('is-pending', !!pending);
}

function hasPendingOption(key) {
  return Object.prototype.hasOwnProperty.call(pendingOptionValues, key);
}

function shouldApplyIncomingOption(key, next, sessionEcho) {
  if (!hasPendingOption(key)) return true;
  return sessionEcho || pendingOptionValues[key] === next;
}

function refreshAllOptionVisuals() {
  for (const key of Object.keys(optBoxes)) {
    applyOptionState(key, getOptionChecked(key));
  }
}

function syncOptions(m) {
  const sessionEcho = !!m._session_echo;
  for (const [key, value] of Object.entries(m || {})) {
    if (typeof value === 'boolean') lastOptionValues[key] = value;
  }
  syncingOptions = true;
  try {
    for (const key of Object.keys(optBoxes)) {
      if (key in m) {
        const next = !!m[key];
        if (!shouldApplyIncomingOption(key, next, sessionEcho)) continue;
        applyOptionState(key, next);
      }
    }
  } finally {
    syncingOptions = false;
  }
  // Auto-save 상태 동기화
  if ('auto_save' in m) {
    if (autoSavePanel) autoSavePanel.syncEnabled(m.auto_save);
  }
  // 로컬 생성 시간 제한(초 · 0 = Off) - 숫자라 스위치 통로가 아니라 그 칸이 그린다. 모듈보다 먼저 오면 기억해 둔다.
  if ('local_generation_timeout_seconds' in m) {
    lastLocalTimeoutSeconds = m.local_generation_timeout_seconds;
    localTimeoutSetting?.sync(lastLocalTimeoutSeconds);
  }
  // 외부 ComfyUI 기본 워크플로의 반환 형식(png | webp) - COMFYUI 전용 도구의 스위치가 그린다.
  if ('comfyui_return_format' in m) {
    comfyUiReturnFormat = m.comfyui_return_format;
    moduleLauncherControl?.updateState();
  }
  // Inpaint 의 NAI 요청 옵션(⚙ 팝업) - 고르는 값이라 스위치 통로가 아니라 그 팝업이 그린다.
  syncInpaintRequestOptions(m);
}

function syncRatingBarVisibility() {
  const pf = getOptionChecked('prompt_fixed');
  const wc = getOptionChecked('wildcard_standalone');
  const bar = document.querySelector('.tag-filter-rating-row');
  if (bar) bar.style.display = (pf || wc) ? 'none' : '';
}

function toggleOptionButton(key) {
  const control = optBoxes[key];
  if (!control || control.disabled) return;
  setOption(key, !getOptionChecked(key));
}

function setOption(key, value) {
  const next = !!value;
  if (syncingOptions) {
    applyOptionState(key, next);
    return;
  }
  if (optionExtras?.owns(key)) {
    // 서버 답을 기다리는 동안 두 Enter가 같이 켜지면 먼저 검사하는 [생성]으로 잘못 나간다.
    // 전송에 성공한 뒤 화면도 enforce_extension_option_rules와 함께 바꾼다. 다음 options가 최종값이다.
    if (key === 'enter_random_generate' && next && !getOptionChecked('generate_on_random')) return;
    try {
      if (!ws || ws.readyState !== WebSocket.OPEN) throw new Error('offline');
      ws.send(JSON.stringify({type: 'set_option', key, value: next}));
    } catch {
      showToast('확장 기능을 변경하지 못했습니다. 연결을 확인해 주세요.', 'error');
      return;
    }
    if (key === 'enter_random_generate' && next) applyOptionState('enter_to_generate', false);
    if ((key === 'enter_to_generate' && next) || (key === 'generate_on_random' && !next)) {
      applyOptionState('enter_random_generate', false);
    }
    applyOptionState(key, next);
    return;
  }
  if (!applyOptionState(key, next, {clearPending: false})) return;
  if (ws && ws.readyState === WebSocket.OPEN) {
    const payload = {type: 'set_option', key, value: next};
    // Random 이 Boost 를 기다리는 중에 켠 Auto Gen — 서버는 이 명령을 Random 이 끝난 뒤에 읽는다.
    // 그 Random 의 id 를 실어 보내면 서버가 그 결과로 첫 장을 낸다(안 실으면 켜졌는데 아무것도 안 돈다).
    if (key === 'auto_generate' && next && awaitingMyRandom && pendingRandomRequestId) {
      payload.random_request_id = pendingRandomRequestId;
    }
    ws.send(JSON.stringify(payload));
    markOptionPending(key, false);
  } else {
    markOptionPending(key, false);
  }
}

// ---- Mode sync ----
const modeSelect = $('modeSelect');
const uiLock = $('uiLock');
const toastEl = $('toast');
let syncingMode = false;
let modeSwitching = false;
let prevMode = modeSelect.value;
let toastTimer = null;

// 알림음(Web Audio, 에셋 불필요) — sound 마커가 붙은 토스트(자동화 완료 등)에서 재생.
let _notifyAudioCtx = null;
function _ensureNotifyAudioCtx() {
  try {
    const Ctx = window.AudioContext || window.webkitAudioContext;
    if (!Ctx) return null;
    if (!_notifyAudioCtx) _notifyAudioCtx = new Ctx();
    if (_notifyAudioCtx.state === 'suspended') _notifyAudioCtx.resume();
    return _notifyAudioCtx;
  } catch (e) { return null; }
}
function playNotifySound() {
  const ctx = _ensureNotifyAudioCtx();
  if (!ctx) return;
  try {
    const now = ctx.currentTime;
    // 2음 차임(A5 → D6)
    [[880, 0], [1174.66, 0.13]].forEach(([freq, t]) => {
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.type = 'sine';
      osc.frequency.value = freq;
      const start = now + t;
      gain.gain.setValueAtTime(0.0001, start);
      gain.gain.exponentialRampToValueAtTime(0.3, start + 0.02);
      gain.gain.exponentialRampToValueAtTime(0.0001, start + 0.28);
      osc.connect(gain).connect(ctx.destination);
      osc.start(start);
      osc.stop(start + 0.3);
    });
  } catch (e) { /* ignore */ }
}
// 브라우저 자동재생 정책: 첫 사용자 제스처에서 AudioContext를 미리 unlock(자동화는 사용자가
// 켜고 시작하므로 그 시점 제스처로 충분; 이후 완료 시 정지 상태 없이 즉시 재생).
let _notifyAudioPrimed = false;
function _primeNotifyAudio() {
  if (_notifyAudioPrimed) return;
  _notifyAudioPrimed = true;
  _ensureNotifyAudioCtx();
  document.removeEventListener('pointerdown', _primeNotifyAudio);
  document.removeEventListener('keydown', _primeNotifyAudio);
}
document.addEventListener('pointerdown', _primeNotifyAudio);
document.addEventListener('keydown', _primeNotifyAudio);

// Electron 셸: Automation 완료 시 작업표시줄 버튼 깜빡임(Windows 노란불)으로 주의를 끈다.
// 웹/비-Electron(naiaShell 없음)에서는 자동 no-op. main이 창 비활성일 때만 실제로 깜빡인다.
function flashTaskbarAttention() {
  try { window.naiaShell?.flashTaskbar?.(); } catch (e) { /* non-electron / no-op */ }
}

let autoModeFallbackInFlight = false;
let autoModeFallbackTarget = '';
const API_MODES = ['NAI', 'WEBUI', 'COMFYUI'];
// ANIMA = COMFYUI 모드의 관리형 엔진(09-27, 사용자 지정: 메인 모드 표시 NAI → WEBUI → COMFYUI → ANIMA).
// api_mode 는 COMFYUI 그대로 두고 엔진(comfyui_engine)만 고른다(계약 FR-S1). 셀렉트의 ANIMA 칸도 value 가
// COMFYUI 라 modeSelect.value 를 읽는 곳은 그대로 COMFYUI 를 본다 — 어느 칸을 보이고 잠글지만 따로 정한다.
let comfyEngineSwitching = false;
let comfyEngineAfterProbe = false;   // 외부 ComfyUI 로 바꾼 뒤 연결 확인이 끝나면 COMFYUI 로 들어간다

function isModeConnected(mode) {
  return setupController ? setupController.isModeConnected(mode) : false;
}

function comfyEngine() {
  return setupController?.getApiStatus?.()?.comfyui_engine === 'managed' ? 'managed' : 'external';
}

// 화면이 ANIMA 모드인가 = COMFYUI 모드 + 관리형 엔진(설치가 깨졌어도 엔진은 ANIMA 다 — 연결 여부는 따로 본다)
function isAnimaManagedMode() {
  return (currentMode || modeSelect?.value || '') === 'COMFYUI' && comfyEngine() === 'managed';
}

// 화면이 외부 ComfyUI(API 모드)인가 = COMFYUI 모드 + 외부 엔진 — Generate 동안 서버 출력 콘솔(comfyServerConsole)을 연다
function isExternalComfyMode() {
  return (currentMode || modeSelect?.value || '') === 'COMFYUI' && comfyEngine() !== 'managed';
}

// 셀렉트의 COMFYUI · ANIMA 두 칸. 아래 반복문은 value 로 찾아 COMFYUI 칸에만 연결을 매긴다 —
// 그 결과는 **지금 엔진**의 것이라 엔진의 칸으로 옮기고, 다른 칸은 "엔진 바꾸기" 로 연다.
function paintComfyEngineOptions(noApi = false) {
  const comfy = modeSelect.querySelector('option[value="COMFYUI"]:not([data-engine])');
  const anima = modeSelect.querySelector('option[data-engine="managed"]');
  if (!comfy || !anima) return;
  if (noApi) {
    anima.disabled = true;
    anima.dataset.connected = '0';
    return;
  }
  const status = setupController?.getApiStatus?.() || {};
  const managed = comfyEngine() === 'managed';
  const inUse = {disabled: comfy.disabled, connected: comfy.dataset.connected};
  const active = managed ? anima : comfy;
  const other = managed ? comfy : anima;
  active.disabled = inUse.disabled;
  active.dataset.connected = inUse.connected;
  // 다른 엔진으로 바꾸기 — 바꿀 곳이 있을 때만(외부 URL · ANIMA 설치). 원격 기기도 된다(사용자 지정 09-27).
  other.disabled = comfyEngineSwitching
    || !(managed ? String(status.comfyui_url || '').trim() : status.anima_ready === true);
  other.dataset.connected = '0';
  // COMFYUI 모드면 지금 엔진의 칸을 보인다. 바꾸는 중에는 사용자가 고른 칸을 그대로 둔다.
  if (currentMode === 'COMFYUI' && !comfyEngineSwitching) active.selected = true;
  // 관리형 ↔ 외부가 바뀌었다(이 탭 · 다른 기기 · 설치 완료 어느 길이든 여기를 지난다) — 플래그 줄 · 배지를 다시 그린다
  const animaView = isAnimaManagedMode();
  if (animaView !== lastAnimaView) {
    lastAnimaView = animaView;
    applyComfyUiFreeParamLock();
    if (!isExternalComfyMode()) comfyServerConsole?.hide?.();   // 관리형으로 바뀌었다 — 외부 서버 출력은 닫는다
    if (moduleBadges) moduleBadges.updateModeState();
    metadataViewer?.refreshGate?.();   // ANIMA ↔ 외부 ComfyUI 는 다른 모드 - 불러오기 단추를 다시 본다(11-23)
  }
  return !other.disabled;   // 엔진을 바꿔 들어갈 칸이 열려 있다 — 연결된 모드가 없어도 셀렉트를 열어 둔다
}

function updateModeSelectAvailability() {
  if (!modeSelect) return;
  if (setupController?.isNoApiMode()) {
    modeSelect.value = 'NAI';
    API_MODES.forEach(mode => {
      const option = modeSelect.querySelector(`option[value="${mode}"]`);
      if (option) { option.disabled = mode !== 'NAI'; option.dataset.connected = '0'; }
    });
    paintComfyEngineOptions(true);
    modeSelect.disabled = true;
    modeSelect.title = 'NO API 모드: NAI 참조 전용';
    modeSelect.classList.remove('mode-unavailable');
    modeApiCombo?.classList.remove('has-connected-mode', 'mode-unavailable');
    return;
  }
  const anyConnected = API_MODES.some(mode => isModeConnected(mode));
  API_MODES.forEach(mode => {
    const opt = modeSelect.querySelector(`option[value="${mode}"]`);
    if (!opt) return;
    const connected = isModeConnected(mode);
    const displayFallback = !anyConnected && mode === modeSelect.value;
    opt.disabled = !(connected || displayFallback);
    opt.dataset.connected = connected ? '1' : '0';
  });
  const otherEngineOpen = paintComfyEngineOptions();

  // 고를 칸이 하나라도 있으면 연다 — ANIMA 만 설치하고 엔진은 외부인 PC · 원격 기기가 ANIMA 로 들어가는 길
  modeSelect.disabled = modeSwitching || comfyEngineSwitching || !(anyConnected || otherEngineOpen);

  const currentConnected = isModeConnected(modeSelect.value);
  modeSelect.classList.toggle('mode-unavailable', !currentConnected);
  modeSelect.title = anyConnected ? 'Only connected API modes are selectable' : 'No connected API session. Open API setup';
  if (modeApiCombo) {
    modeApiCombo.classList.toggle('has-connected-mode', anyConnected);
    modeApiCombo.classList.toggle('no-connected-mode', !anyConnected);
    modeApiCombo.classList.toggle('mode-unavailable', !currentConnected);
  }
  if (moduleLauncherControl) moduleLauncherControl.updateState();
}

function findConnectedFallbackMode(activeMode = '') {
  return API_MODES.find(mode => mode !== activeMode && isModeConnected(mode)) || '';
}

function reconcileActiveApiMode(reason = '') {
  if (!setupController || !modeSelect) return;
  if (setupController.isNoApiMode() || setupController.isApiSetupPending()) {
    setupController.setRuntimeSetupForced(false);
    return;
  }
  const apiStatus = setupController.getApiStatus ? setupController.getApiStatus() : null;
  const activeMode = String(apiStatus?.active_mode || currentMode || modeSelect.value || '').toUpperCase();
  if (activeMode && isModeConnected(activeMode)) {
    setupController.setRuntimeSetupForced?.(false);
    return;
  }

  const fallbackMode = findConnectedFallbackMode(activeMode);
  if (fallbackMode) {
    setupController.setRuntimeSetupForced?.(false);
    if (!autoModeFallbackInFlight && !modeSwitching && activeMode !== fallbackMode
        && ws && ws.readyState === WebSocket.OPEN) {
      autoModeFallbackInFlight = true;
      autoModeFallbackTarget = fallbackMode;
      const source = activeMode || '현재 모드';
      showToast(`${source} 연결이 해제되어 ${fallbackMode}로 전환합니다.`, 'success');
      setMode(fallbackMode);
    }
    return;
  }

  const probeSettled = setupController.hasProbeCompleted?.() && !setupController.isProbePending?.();
  if (probeSettled && !setupController.hasConnectedMode?.()) {
    if (startAnimaAlone(apiStatus)) return;
    // 자동 재프로브가 12초마다 실패 결과를 다시 가져오므로, 이미 강제 상태면 openApiPopup 을
    // 반복 호출하지 않는다 (dataBootstrapPanel.refresh 등 부수효과 반복 방지).
    const alreadyForced = setupController.isRuntimeSetupForced?.();
    setupController.setRuntimeSetupForced?.(true, '연결된 백엔드가 없습니다. API 설정을 확인하세요.');
    if (reason !== 'api_status' && !alreadyForced) openApiPopup();
  }
}

// 쓸 수 있는 백엔드가 설치된 ANIMA 하나뿐인데 엔진은 외부로 되어 있다 — API 설정에 가두지 않고 ANIMA 로 들어간다
// (제보 2026-12-30: 이 상태에서는 [NO API 모드] 만 고를 수 있었다). 저장된 백엔드가 하나라도 있으면 끼어들지 않는다:
// 잠깐 끊긴 것일 수 있다. 실패하면 되풀이하지 않고 원래대로 설정을 연다.
let animaAloneFailed = false;
function startAnimaAlone(status) {
  if (comfyEngineSwitching) return true;
  if (animaAloneFailed || !status || status.anima_ready !== true || comfyEngine() === 'managed'
      || status.nai_configured || status.webui_url || status.comfyui_url) return false;
  void switchComfyEngine('managed').then(() => {
    animaAloneFailed = comfyEngine() !== 'managed';
    reconcileActiveApiMode('anima_alone');
  });
  return true;
}

function syncMode(mode) {
  const previousMode = currentMode || modeSelect.value || prevMode;
  if (previousMode && previousMode !== mode) {
    closeOpenModulesForModeSwitch();
  }
  syncingMode = true;
  modeSelect.value = mode;
  prevMode = mode;
  syncingMode = false;
  currentMode = mode;
  setNaiHighlightMode(mode);
  // 레퍼런스 인셋은 NAI 전용 - 로컬 생성 모드에서는 입구 · 띠 · 창을 숨긴다(사용자 지시 2026-11-25).
  syncReferenceInsetModeGate();
  if (mode === 'WEBUI' && animaLoraPanel?.isOpen()) animaLoraPanel.close();
  if (mode === 'WEBUI' && comfyuiLoraPanel?.isOpen()) comfyuiLoraPanel.close();
  webuiLoraPanel?.setMode(mode);
  // 모드가 바뀌면 해상도 선택지가 통째로 달라진다 - 앞 모드의 값은 둘 다 무효다.
  autoResDetectedLabel = null;
  dispatchedResolutionLabel = null;
  // 백엔드가 바뀌었으니 앞 모드에서 잡아 둔 Interactive 시드는 버린다.
  resetInteractiveSeedForMode();
  updatePromptTokenEstimate();
  updateRandomPromptWeightRow(mode);
  // 투명 BG 알약은 NAI V5 전용이다. `params` 에코에서도 다시 보지만, 그 메시지가
  // `mode` 보다 **먼저** 도착하면 `currentMode` 가 앞 모드라 한 박자 늦게 사라진다.
  // 두 순서 어느 쪽이든 맞도록 여기서도 한 번 본다.
  refreshV5DependentChrome();
  applyComfyUiFreeParamLock(mode);
  // 외부 ComfyUI 가 아니게 됐다 — 서버 출력 콘솔(실패로 남겨 둔 것 포함)을 닫는다
  if (!isExternalComfyMode()) comfyServerConsole?.hide?.();
  // 메타데이터 탭의 불러오기 단추는 지금 모드에 매인다(11-23).
  metadataViewer?.refreshGate?.();
  // Upscale 은 NAI 전용이라 모드가 바뀌면 다시 판정해야 한다(Director 는 모드 무관이라
  // 지금까지 이 자리에서 갱신할 이유가 없었다).
  updateNaiDirectorButton();
  if (moduleBadges) moduleBadges.updateModeState();
  // 모드 전용 모듈 상태 갱신 (NAI 전용 도구는 비NAI에서 숨김)
  const isNai = mode === 'NAI';
  const naiOnlyModules = ['character', 'character_reference', 'vibe_transfer'];
  naiOnlyModules.forEach(mid => {
    const btn = document.querySelector(`.module-btn[data-module="${mid}"]`);
    if (btn) btn.classList.toggle('nai-only-disabled', !(isNai || (mid === 'character' && modeHasCharacters(mode))));
  });
  // **마지막 방어선.** setMode 가 막지만 백엔드 브로드캐스트·세션 복원처럼 프론트를
  // 거치지 않는 경로가 있다. NAI 가 아닌데 Interactive 가 살아 있으면 강제로 끈다 —
  // 끄는 경로가 프롬프트 원본 복원까지 함께 처리한다.
  if (!isNai && interactivePanel?.isActive?.()) {
    interactivePanel.setActive(false);
    showToast('Interactive 모드는 현재 NAI에서만 지원됩니다 — 껐습니다', 'info');
  }
  updateInteractiveNaiToolBlock();   // Interactive 활성 시 Character/CharRef 차단 유지
  // Interactive 헤더의 Position/Reference 는 NAI 전용 — 모드가 바뀌면 다시 그린다.
  if (interactivePanel?.onModeChanged) interactivePanel.onModeChanged();

  // 모드 전환 시 런처 카테고리 상태(category-status = 적용된 Character/Vibe/Ref 표시)를
  // 재계산한다. updateModeState()는 요약(Activated:)만 갱신하고 런처 버튼은 안 건드렸다 —
  // 이것이 사용자가 본 "요약은 맞는데 버튼은 비활성"의 경로 분리다(Bug 1, ComfyUI→NAI 재현).
  if (moduleLauncherControl) moduleLauncherControl.updateState();
  syncRefVibePillVisibility();
  updateModuleHeaderAction(currentModuleId);
  updateModeSelectAvailability();
  if (resultEnhance) resultEnhance.update();
  if (artistThumbControl) artistThumbControl.syncPromptFormat();
  if (sequencePresetControl?.onModeChange) sequencePresetControl.onModeChange(mode);
  // 아티스트 썸네일은 백엔드별로 갈려 있다 - 모드가 바뀌면 그 스코프로 다시 잡는다.
  artistThumbControl?.onApiModeChange?.();
  if (inpaintSequenceControl?.onModeChange) inpaintSequenceControl.onModeChange(mode);
}

// 메인 셀렉트에서 고른 칸(index.html onchange). ANIMA 칸도 value 가 COMFYUI 라 엔진은 칸이 알려 준다.
function onModeSelectChange(select) {
  const option = select.options[select.selectedIndex];
  setMode(select.value, select.value === 'COMFYUI' ? (option?.dataset.engine || 'external') : '');
}

function setMode(mode, engine = '') {
  if (syncingMode) return;
  if (!ws || ws.readyState !== WebSocket.OPEN) return;
  // ⚠️ 셀렉트를 `disabled` 로 두는 것만으로는 부족하다 - 단축키·다른 탭·프로그램 호출이
  //    남는다. 실제로 값을 바꾸는 **이 목**에서 막는다(사용자 지정: 임의의 방법으로도
  //    모드 변경 불가).
  if (virtualCharacterSession()) {
    showToast('인페인트 세션 중에는 모드를 바꿀 수 없습니다 (세션 닫기 후 변경)', 'error');
    syncMode(currentMode || modeSelect?.value || '');
    return;
  }
  // Interactive 는 NAI 전용이다(캐릭터를 char_captions 로 싣는 배선이 NAI 스펙이다).
  // 켜진 채로 다른 모드로 넘어가면 조립한 프롬프트가 갈 곳이 없다 — 먼저 끄게 한다.
  if (mode !== 'NAI' && interactivePanel?.isActive?.()) {
    syncMode(prevMode);
    showToast('Interactive 모드는 현재 NAI에서만 지원됩니다.', 'error');
    return;
  }
  // COMFYUI ↔ ANIMA 는 모드가 아니라 엔진을 바꾼다 — 연결 확인은 바꾼 뒤의 엔진으로 한다.
  if (mode === 'COMFYUI' && engine && engine !== comfyEngine()) {
    switchComfyEngine(engine);
    return;
  }
  if (!isModeConnected(mode)) {
    syncMode(prevMode);
    showToast(`${mode} API is not connected`, 'error', true);
    return;
  }
  if ((currentMode || prevMode || modeSelect.value) !== mode) {
    closeOpenModulesForModeSwitch();
  }
  uiLock.classList.add('active');
  modeSwitching = true;
  updateModeSelectAvailability();
  ws.send(JSON.stringify({type: 'set_mode', mode}));
}

// 엔진을 바꾼다(메인 셀렉트의 COMFYUI ↔ ANIMA). 저장된 설정을 고치는 일이라 로컬에서만 된다(계약 §8.3).
async function switchComfyEngine(engine, {fromSetup = false} = {}) {
  if (comfyEngineSwitching) return;
  comfyEngineSwitching = true;
  updateModeSelectAvailability();
  let failure = null;
  try {
    const response = await fetch('/api/anima-engine/select', {
      method: 'POST',
      cache: 'no-store',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({engine}),
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok || data.ok === false) {
      failure = {status: response.status, code: data.code || '', message: data.error || ''};
    }
  } catch (error) {
    failure = {status: 0, code: '', message: error?.message || ''};
  }
  comfyEngineSwitching = false;
  if (failure) {
    const back = currentMode || prevMode;
    if (back) syncMode(back);          // 고른 칸을 되돌린다 — api_mode 는 그대로다
    else updateModeSelectAvailability();
    showToast(comfyEngineFailureText(failure, engine), 'error');
    if (failure.code === 'ENGINE_NOT_READY') { openApiPopup(); switchSetupTab('anima'); }
    return;
  }
  if (fromSetup) setupController?.closeWhenConnected?.();   // API 설정에서 골랐다 — 들어가면 창을 닫는다
  onComfyEngineChanged(engine, {enter: true});
  if (animaSetupPanel) animaSetupPanel.refresh();
}

function comfyEngineFailureText(failure, engine) {
  if (failure.status === 403) return '이 NAIA 는 아직 원격 기기의 COMFYUI ↔ ANIMA 전환을 막고 있습니다 — NAIA 를 켠 PC 에서 바꿔 주세요.';
  if (failure.status === 404) return '이 버전에는 ANIMA 엔진이 없습니다.';
  if (failure.code === 'ENGINE_NOT_READY') return 'ANIMA 설치를 먼저 끝내 주세요 — API 설정 › 04 ANIMA';
  return failure.message || `${engine === 'managed' ? 'ANIMA' : 'COMFYUI'} 로 바꾸지 못했습니다.`;
}

// 엔진이 바뀐 뒤 — 메인 셀렉트 · API 설정 04 ANIMA 의 선택 · 설치 완료가 모두 여기로 온다.
function onComfyEngineChanged(engine, {enter = false} = {}) {
  const changed = comfyEngine() !== engine;
  setupController?.noteComfyEngine?.(engine, {animaReady: true});
  if (comfyuiLoraPanel) comfyuiLoraPanel.refresh();
  if (animaLoraPanel) animaLoraPanel.refresh();   // ANIMA 전용 도구(해상도 프리셋 · LoRA)를 보일지 다시 판단
  syncNaiReferenceToolChrome();   // REF 알약 · 창 - 외부 ComfyUI 엔 없고 ANIMA 엔 Char Ref 만
  // COMFYUI 도구 ↔ ANIMA 도구가 갈린다 — 떠 있는 모듈은 모드를 바꿀 때처럼 닫는다
  if (changed && currentMode === 'COMFYUI') closeOpenModulesForModeSwitch();
  // 04 ANIMA 의 상태 조회가 같은 선택을 되알린 것이다 — 재는 중이면 들어가려던 뜻(comfyEngineAfterProbe)을 덮지 않는다
  if (!changed && !enter && comfyEngineAfterProbe && setupController?.isProbePending?.()) return;
  const wantComfy = enter || currentMode === 'COMFYUI';
  // 원격 기기는 연결 확인(probe)을 못 보낸다 — 서버의 모드 전환 검사(저장된 연결 정보)를 믿고 바로 들어간다
  const canProbe = setupController?.canProbe?.() !== false;
  if ((engine === 'managed' && !setupController?.isApiSetupPending?.()) || !canProbe) {
    // 관리형은 서버가 준비를 확인하고 받아 줬다 — 다시 잴 것 없이 들어간다. 이미 COMFYUI 여도 다시 들어간다:
    // 옵션(모델 · 샘플러)과 api_status 를 새 엔진으로 받는 길이 이것이다(set_mode).
    if (wantComfy || !isModeConnected(currentMode)) setMode('COMFYUI');
    else updateModeSelectAvailability();
    return;
  }
  // 외부 서버(또는 첫 설정 중)는 먼저 잰다 — 끝나면 들어간다(finishComfyEngineProbe)
  comfyEngineAfterProbe = wantComfy;
  reprobeApiConnections();
  if (!setupController?.isProbePending?.()) comfyEngineAfterProbe = false;   // 재지 못했다(끊김 · 차단)
}

// 외부 ComfyUI 로 바꾼 뒤 연결 확인이 끝났다 — 붙으면 들어가고(옵션 · api_status 를 새로 받는다), 안 붙으면 알린다.
function finishComfyEngineProbe() {
  if (!comfyEngineAfterProbe || setupController?.isProbePending?.()) return;
  comfyEngineAfterProbe = false;
  if (isModeConnected('COMFYUI')) setMode('COMFYUI');
  else showToast('외부 ComfyUI 에 연결하지 못했습니다 — API 설정 › 03 COMFYUI', 'error', true);
}

function onModeResult(m) {
  const wasAutoFallback = autoModeFallbackInFlight;
  uiLock.classList.remove('active');
  modeSwitching = false;
  autoModeFallbackInFlight = false;
  if (m.success) {
    autoModeFallbackTarget = '';
    prevMode = m.mode;
    syncMode(m.mode);
    // 서버는 COMFYUI 라고만 안다 — 관리형 엔진이면 화면 이름은 ANIMA(계약 FR-S1)
    const shownMode = m.mode === 'COMFYUI' && comfyEngine() === 'managed' ? 'ANIMA' : '';
    showToast(shownMode ? `${shownMode} mode active` : (m.message || `${m.mode} mode active`), 'success');
    // 프리셋은 모드마다 따로다 - ANIMA 는 COMFYUI 와 색인이 갈려 엔진만 바꿔도 바뀐다(사용자 지정 09-30). 들고 있던
    // PE 상태(Interactive 조립 · 슬래시 메뉴 · 프리셋 창이 읽는 것)를 새 모드의 것으로 다시 받는다.
    // 답이 올 때까지는 들고 있는 프리셋 이름이 **앞 모드의 것**이다 - 그동안의 편집에 그 이름표를 달지 않는다.
    if (moduleStateCache.get('prompt_engineering') || lastPromptEngineeringState) refreshPresetStamp();
    // [Quick] 은 NAI 프리셋만 다룬다 - 모드가 바뀌면 열린 판을 닫고 단추를 다시 칠한다(새 PE 상태가 오기 전 옛 목록으로
    // 고르면 새 모드의 같은 이름 프리셋이 걸린다 - Codex 리뷰 2026-10-23).
    try { peQuickSwitch?.sync(); } catch (_) {}
  } else {
    syncMode(prevMode);
    showToast(m.message || 'Mode change failed', 'error', true);
    if (wasAutoFallback) {
      setupController?.setRuntimeSetupForced?.(
        true,
        `${autoModeFallbackTarget || 'fallback'} 전환 실패 - API 설정을 확인하세요.`
      );
      setupController?.probeApi?.();
      openApiPopup();
      autoModeFallbackTarget = '';
    }
  }
  updateModeSelectAvailability();
}

function showToast(msg, type, showConfigure) {
  if (toastTimer) clearTimeout(toastTimer);
  if (showConfigure) {
    // 문구는 글자로만 - 서버 오류(Forge 422 detail · 응답 본문)가 실려 온다. HTML 은 Configure 링크뿐(리뷰 11-21).
    toastEl.innerHTML = `${escHtml(String(msg ?? ''))} — <a href="#" onclick="openApiPopup();return false" style="color:inherit;text-decoration:underline">Configure</a>`;
  } else {
    toastEl.textContent = msg;
  }
  // 배경/테두리는 타입 클래스에만 있다 — 타입 없이 부르면 투명한 토스트가 된다.
  toastEl.className = `toast ${type || 'info'}`;
  // 표시를 requestAnimationFrame 대신 강제 reflow 후 동기 적용한다. Electron 백그라운드
  // 스로틀링(창 최소화/가림/hidden) 시 rAF 콜백이 보류되는 동안 제거용 setTimeout 만 발화해
  // 'show' 가 나중에 영구히 붙는 stuck-toast 버그를 차단. (수 초 대기 후 도착하는 토스트에서 발생)
  void toastEl.offsetWidth; // reflow → opacity transition 트리거
  // 긴 오류(ComfyUI 가 거절한 노드와 이유 등)는 읽을 시간을 더 준다 - 짧은 문구는 예전 시간 그대로.
  const readMs = type === 'error' ? Math.min(12000, String(msg ?? '').length * 70) : 0;
  toastEl.classList.add('show');
  toastTimer = setTimeout(() => {
    toastEl.classList.remove('show');
    toastTimer = null;
  }, Math.max(showConfigure ? 4000 : 2500, readMs));
}
// 안전망: 창이 숨겨진 동안 제거 타이머가 발화해 끝난 뒤 복귀했을 때 남아있는 토스트를 정리.
document.addEventListener('visibilitychange', () => {
  if (document.visibilityState === 'visible' && toastEl && toastEl.classList.contains('show') && !toastTimer) {
    toastEl.classList.remove('show');
  }
});

let appDialogCleanup = null;
function showAppDialog(message, options = {}) {
  if (appDialogCleanup) {
    appDialogCleanup(null);
    appDialogCleanup = null;
  }

  const isPrompt = options.type === 'prompt';
  const title = options.title || (isPrompt ? '입력' : '확인');
  const okText = options.okText || '확인';
  const cancelText = options.cancelText || '취소';
  const defaultValue = String(options.defaultValue ?? '');
  const inputHtml = isPrompt ? `
          <input class="app-confirm-input" type="text" data-dialog-input value="${escHtml(defaultValue)}" placeholder="${escHtml(options.placeholder || '')}">
        ` : '';
  // Callers may pass pre-built, already-escaped HTML via options.messageHtml
  // (e.g. multi-line notices with <br>). Fall back to escaping the plain
  // `message` arg. messageHtml must be sanitized by the caller — the only user,
  // freeWorkflowNoticeHtml, escHtml()s each line before joining with <br>.
  const messageMarkup = options.messageHtml != null ? String(options.messageHtml) : escHtml(message);
  // 선택지 다이얼로그: `choices: [{key, label}]` 를 주면 확인 버튼 대신 그 버튼들을
  // 그리고 **고른 key 로 resolve** 한다. 취소는 그대로 false/null.
  // 안 주면 지금까지와 완전히 같다(확인/취소 두 버튼) - 이 함수는 앱 전체가 쓴다.
  const choices = Array.isArray(options.choices) ? options.choices.filter(c => c && c.key) : [];
  // 확인창 안의 체크박스. `{checkbox: {label, checked}}` 를 주면 그린다.
  //
  // 확인 시점의 상태를 **호출자가 준 그 객체에 되적는다**(`options.checkbox.checked`).
  // resolve 값의 모양을 바꾸지 않으므로 기존 호출부는 아무 영향이 없다 - 이 함수는
  // 앱 전체가 쓴다(사용자 지정 2026-08-30: 삭제창의 '이번 실행 동안 묻지 않기').
  const checkbox = (options.checkbox && options.checkbox.label) ? options.checkbox : null;
  // 취소 버튼 숨김. **선택지 모드에서만** 쓴다 - 확인/취소 두 버튼짜리에서
  // 취소를 없애면 빠져나갈 길이 버튼에서 사라진다(Esc 는 남지만 안 보인다).
  const hideCancel = !!options.hideCancel && choices.length > 0;
  const checkboxHtml = checkbox ? `
          <label class="app-confirm-check">
            <input type="checkbox" data-dialog-check${checkbox.checked ? ' checked' : ''}>
            <span>${escHtml(checkbox.label)}</span>
          </label>
        ` : '';
  const choiceHtml = choices.map(c =>
    `<button class="app-confirm-btn app-confirm-btn-primary" data-confirm-action="choice"`
    + ` data-choice-key="${escHtml(c.key)}" type="button">${escHtml(c.label || c.key)}</button>`
  ).join('');

  return new Promise(resolve => {
    const overlay = document.createElement('div');
    overlay.className = 'app-confirm-overlay';
    overlay.innerHTML = `
      <section class="app-confirm-dialog" role="dialog" aria-modal="true" aria-label="${escHtml(title)}">
        <div class="app-confirm-icon" aria-hidden="true">i</div>
        <div class="app-confirm-copy">
          <div class="app-confirm-title">${escHtml(title)}</div>
          <div class="app-confirm-message">${messageMarkup}</div>
          ${inputHtml}
          ${checkboxHtml}
        </div>
        <div class="app-confirm-actions">
          ${choiceHtml || `<button class="app-confirm-btn app-confirm-btn-primary" data-confirm-action="ok" type="button">${escHtml(okText)}</button>`}
          ${hideCancel ? '' : `<button class="app-confirm-btn" data-confirm-action="cancel" type="button">${escHtml(cancelText)}</button>`}
        </div>
      </section>
    `;

    const cleanup = result => {
      if (appDialogCleanup !== cleanup) return;
      appDialogCleanup = null;
      document.removeEventListener('keydown', onKeyDown, true);
      overlay.remove();
      resolve(result);
    };
    const finishOk = () => {
      // 선택지 모드에는 '확인' 버튼이 없다 - 포커스가 대화상자 밖으로 나간 경우에만
      // 여기까지 오고, 그때는 첫 선택지를 고른다. 포커스가 버튼에 있으면 `onKeyDown`
      // 이 그 버튼을 직접 누른다(아래).
      if (choices.length) {
        cleanup(String(choices[0].key));
        return;
      }
      const input = overlay.querySelector('[data-dialog-input]');
      // ⚠️ 체크 상태는 **확인을 누른 순간에만** 되적는다. 취소했는데 적으면 "묻지
      //    않기" 가 켜져, 다음부터 묻지도 않고 지운다.
      if (checkbox) {
        checkbox.checked = Boolean(overlay.querySelector('[data-dialog-check]')?.checked);
      }
      cleanup(isPrompt ? (input?.value ?? '') : true);
    };
    const cancel = () => cleanup(isPrompt ? null : false);
    const onKeyDown = event => {
      if (event.key === 'Escape') {
        event.preventDefault();
        cancel();
      } else if (event.key === 'Enter' && !event.isComposing && event.keyCode !== 229) {
        event.preventDefault();
        // ⚠️ `preventDefault()` 가 브라우저의 기본 버튼 활성화를 막는다 - 포커스가
        // 어느 버튼에 있든 Enter 는 늘 finishOk() 로 갔다. 탭으로 옮긴 버튼을
        // 직접 눌러 준다.
        const focusedBtn = document.activeElement && document.activeElement.closest
          ? document.activeElement.closest('[data-confirm-action]')
          : null;
        if (focusedBtn && overlay.contains(focusedBtn)) {
          focusedBtn.click();
          return;
        }
        finishOk();
      }
    };

    overlay.addEventListener('click', event => {
      if (event.target === overlay) {
        cancel();
        return;
      }
      const button = event.target.closest('[data-confirm-action]');
      if (!button) return;
      const action = button.dataset.confirmAction;
      if (action === 'choice') cleanup(String(button.dataset.choiceKey || ''));
      else if (action === 'ok') finishOk();
      else cancel();
    });

    appDialogCleanup = cleanup;
    document.addEventListener('keydown', onKeyDown, true);
    document.body.appendChild(overlay);
    requestAnimationFrame(() => {
      overlay.classList.add('open');
      const initialFocus = overlay.querySelector('[data-dialog-input]')
        || overlay.querySelector('[data-confirm-action="ok"]')
        || overlay.querySelector('[data-confirm-action="choice"]');
      initialFocus?.focus();
      if (initialFocus?.select) initialFocus.select();
    });
  });
}

function showConfirmDialog(message, options = {}) {
  return showAppDialog(message, { ...options, type: 'confirm' });
}

function showPromptDialog(message, options = {}) {
  return showAppDialog(message, { ...options, type: 'prompt' });
}

// ---- Setup / Initial Configuration ----
// Sits on top of WS `api_status` / `verify_result` / `comfyui_models` / `setup_blocked`.
// When `setup_required` is true the modal is forced open and cannot be dismissed
// until at least one backend is verified.
function openApiPopup() {
  if (setupController) setupController.openApiPopup();
  // Refresh the tag-data section every time the modal opens so the user sees
  // a current download state rather than the snapshot from app load.
  if (dataBootstrapPanel) dataBootstrapPanel.refresh();
  if (llmSetupPanel) llmSetupPanel.refresh();
  if (animaSetupPanel) animaSetupPanel.refresh();
  if (remoteAccessPanel) remoteAccessPanel.refresh();
}

function openDataMigration() {
  if (dataMigrationPanel) dataMigrationPanel.open();
}

function openCurrentDataFolder() {
  if (dataMigrationPanel) dataMigrationPanel.openDataFolder();
}

function probeApi() {
  if (setupController) setupController.probeApi();
}

// Setup 모달 "연결 다시 확인" 버튼 (index.html onclick) — WS 미연결 시 토스트 피드백 포함
function reprobeApiConnections() {
  if (setupController) setupController.reprobeConnections();
}

function onProbeResult(m) {
  if (setupController) setupController.onProbeResult(m);
  reconcileActiveApiMode('probe_result');
  animaSetupPanel?.render?.();
  finishComfyEngineProbe();
}

function closeApiPopup() {
  if (setupController) setupController.closeApiPopup();
}

function onSetupBackdrop(event) {
  if (setupController) setupController.onSetupBackdrop(event);
}

function switchSetupTab(tab) {
  if (setupController) setupController.switchSetupTab(tab);
  if (tab === 'ai' && llmSetupPanel) llmSetupPanel.refresh();   // 탭이 보일 때만 폴링한다 — 들어오면 곧바로 새로 읽는다
  if (tab === 'anima' && animaSetupPanel) animaSetupPanel.refresh();
}

function toggleSetupReveal(id, btn) {
  if (setupController) setupController.toggleSetupReveal(id, btn);
}

function setSetupResult(mode, message, messageType) {
  if (setupController) setupController.setSetupResult(mode, message, messageType);
}

function setSetupLoading(mode, loading) {
  if (setupController) setupController.setSetupLoading(mode, loading);
}

function verifyNai() {
  if (setupController) setupController.verifyNai();
}

function verifyWebui() {
  if (setupController) setupController.verifyWebui();
}

function verifyComfyui() {
  if (setupController) setupController.verifyComfyui();
}

function clearApi(mode) {
  if (setupController) setupController.clearApi(mode);
}

// --- Grok(xAI) I2I 연동 onclick 핸들러 (제거 가능) ---
function grokLogin() {
  if (grokConnectPanel) grokConnectPanel.login();
}

function grokLogout() {
  if (grokConnectPanel) grokConnectPanel.logout();
}

// Grok 상시 활성 토글 (사용자 지정 2026-08-31: 기본 꺼짐, API 메뉴에서만 켠다).
function setGrokAlwaysActive(enabled) {
  if (grokConnectPanel) grokConnectPanel.setAlwaysActive(enabled);
}

function onClearApiResult(m) {
  if (setupController) setupController.onClearApiResult(m);
  if (m && m.success) reconcileActiveApiMode('clear_api_result');
}

function onVerifyResult(m) {
  if (setupController) setupController.onVerifyResult(m);
  reconcileActiveApiMode('verify_result');
}

function onSetupBlocked(m) {
  if (setupController) setupController.onSetupBlocked(m);
  if (m?.command === 'probe_api') comfyEngineAfterProbe = false;   // 잴 수 없게 됐다 — 기다리던 전환을 버린다
}

function renderCloudflaredControls(m) {
  if (cloudflaredControls) cloudflaredControls.render(m);
}

function setCloudflaredEnabled(enabled) {
  if (cloudflaredControls) cloudflaredControls.setEnabled(enabled);
}

function copyCloudflaredUrl() {
  if (cloudflaredControls) cloudflaredControls.copyUrl();
}

// 프롬프트 우클릭 -> Tag Filter [포함]/[제외] 에 추가 (사용자 요청 2026-08-31).
//
// 흐름: 스냅샷 -> 칩 추가 -> **바로 적용**(사용자 지정: 팝업이 뜰 때는 이미 적용된
// 상태) -> 적용이 끝나면 앞뒤 개수를 나란히 보여 주고 묻는다.
//
//   [설정 적용]        그대로 둔다(적용·저장은 이미 끝났다)
//   [되돌리기]         스냅샷으로 되돌리고 다시 적용한다
//   [검색창 열기 (적용)] 그대로 두고 SEARCH 패널을 연다
//
// ⚠️ 칩 목록은 quickFilter 가 소유한다 - 여기서 직접 만지지 않고 API 로만 넘긴다.
//    두 곳이 만지면 화면의 칩과 실제 적용된 필터가 갈린다.
let promptTagFilterBusy = false;

async function addPromptTagToFilter(action, tag) {
  if (!quickFilter) {
    showToast('Tag Filter 가 아직 준비되지 않았습니다.', 'error');
    return;
  }
  // ⚠️ 한 번에 하나만 처리한다(Codex 지적). `flushAssignedOnce` 는 요청을 가리지 않고
  //    **대기 중인 콜백을 전부** 깨우므로, 첫 assign 이 끝나기 전에 두 번째 태그를
  //    누르면 두 호출이 함께 확인창을 연다. 확인창은 싱글턴이라 나중 것이 앞의 것을
  //    `null` 로 닫아 버리고, `null` 은 되돌리기가 아니라서 **첫 변경이 확인 없이
  //    남는다.** 둘째의 되돌리기도 둘째 직전까지만 되돌린다.
  if (promptTagFilterBusy) {
    showToast('앞선 Tag Filter 변경을 처리하는 중입니다.', 'info');
    return;
  }
  promptTagFilterBusy = true;
  try {
    await runPromptTagFilterAction(action, tag);
  } finally {
    promptTagFilterBusy = false;
  }
}

async function runPromptTagFilterAction(action, tag) {
  const before = quickFilter.snapshotTags();
  const beforeCount = currentPromptPoolCount();
  const found = quickFilter.findTag(tag);

  // ⚠️ 훅을 **바꾸기 전에** 건다. 마지막 칩을 지우면 `removeTagAt` 이 그 자리에서
  //    `clearFilter()` 로 들어가 **동기로** flush 하는데, 그 뒤에 걸면 아무도 못 받아
  //    8초 안전망이 끝날 때까지 팝업이 안 뜬다(Codex 지적, 실측 확인).
  const settled = new Promise(resolve => {
    let done = false;
    const finish = () => { if (!done) { done = true; resolve(); } };
    quickFilter.onceAssigned(finish);
    // 소켓이 끊겼거나 결과가 안 오면 팝업이 영영 안 뜬다 - 그러면 사용자는 방금
    // 무슨 일이 일어났는지 모른 채 필터만 바뀐 화면을 본다.
    window.setTimeout(finish, 8000);
  });

  // 추가·퍼펙트 매칭은 팝업으로 앞뒤 개수를 보여 주고 묻는다. **제거만 안 묻는다**
  // (사용자 사양) - 되돌리기 쉬운 동작이라 토스트로 알리기만 한다.
  let title;
  if (action === 'include' || action === 'exclude') {
    const label = action === 'exclude' ? '제외' : '포함';
    if (!quickFilter.addTag(action, tag)) {
      showToast(`이미 ${label} 목록에 있습니다: ${tag}`, 'info');
      return;
    }
    title = `Tag Filter [${label}] 에 추가`;
    quickFilter.apply();
  } else {
    // 제거·퍼펙트 매칭은 **지금 들어 있는 목록**을 대상으로 한다.
    if (!found) {
      showToast(`필터에 없는 태그입니다: ${tag}`, 'info');
      return;
    }
    const label = found.list === 'exclude' ? '제외' : '포함';
    if (action === 'remove') {
      // 제거는 **묻지 않는다**(사용자 사양 2026-08-31). 되돌리기 쉬운 동작이라
      // 확인창을 세우면 손만 더 간다 - 무엇이 빠지고 얼마가 남았는지만 알린다.
      quickFilter.removeTagAt(found.list, found.index);
      await settled;
      const left = await poolCountAfterChange(beforeCount);
      showToast(
        `제거됨 : ${tag} · 남은 프롬프트 : ${left == null ? '?' : left.toLocaleString()}개`,
        'success');
      return;
    }
    {
      const on = action === 'exact-on';
      title = `[${label}] 퍼펙트 매칭 ${on ? '적용' : '취소'}`;
      // ⚠️ `setChipExact` 는 넷째 인자가 true 면 자기가 적용까지 한다 - 여기서 또 부르면 두 번 돈다.
      //    (패널의 칩 메뉴는 초안 = 미리보기, 여기 프롬프트 우클릭은 곧장 적용 - 커밋 모델 2026-09-25)
      quickFilter.setChipExact(found.list, found.index, on, true);
    }
  }

  await settled;

  const afterCount = await poolCountAfterChange(beforeCount);
  const snapshot = quickFilter.snapshotTags();
  const line = (name, tags) =>
    `<b>${name}</b> : ${tags.length ? escHtml(tags.join(', ')) : '<i>없음</i>'}`;
  const messageHtml = [
    line('Include', snapshot.include),
    line('Exclude', snapshot.exclude),
    // join 이 앞뒤로 <br> 을 하나씩 더 넣으므로 여기는 빈 칸이면 된다 - '<br>' 을
    // 두면 빈 줄이 두 겹으로 나온다(실측 2026-08-31).
    '',
    `기존 프롬프트 수 : ${beforeCount == null ? '?' : beforeCount.toLocaleString()}개`,
    `검색 프롬프트 수 : ${afterCount == null ? '?' : afterCount.toLocaleString()}개`,
  ].join('<br>');

  const choice = await showAppDialog('', {
    title,
    messageHtml,
    choices: [
      {key: 'keep', label: '설정 적용'},
      {key: 'revert', label: '되돌리기'},
      {key: 'search', label: '검색창 열기 (적용)'},
    ],
    // ⚠️ 여기서는 '취소' 가 '설정 적용' 과 **같은 일**을 한다(이미 적용된 뒤라
    //    아무것도 안 하는 것이 곧 유지다). 같은 결과를 내는 버튼이 둘이면 사용자가
    //    무엇이 다른지 찾느라 멈춘다 - 세 개만 낸다(사용자 스펙도 셋이다).
    hideCancel: true,
  });

  if (choice === 'revert') {
    quickFilter.restoreTags(before);
    showToast('필터를 되돌렸습니다.', 'info');
    return;
  }
  if (choice === 'search') openModule('search');
}

// 풀 숫자가 실제로 움직일 때까지 잠깐 기다린다.
//
// ⚠️ assign 이 끝났다고 `Prompt: N` 이 벌써 바뀐 것은 아니다. 특히 **필터를 지우는
//    쪽**은 서버가 풀을 되돌려 주므로 숫자가 늦게 온다 - 바로 읽으면 걸러진 옛 값을
//    그대로 말한다(실측 2026-08-31: 해제 직후 토스트가 28,614 라고 했는데 실제
//    풀은 58,205 였다). 안 바뀌는 경우도 있으므로 짧게 끊는다.
async function poolCountAfterChange(before, timeoutMs = 1500) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    const now = currentPromptPoolCount();
    if (now !== before) return now;
    await new Promise(resolve => window.setTimeout(resolve, 80));
  }
  return currentPromptPoolCount();
}

// 툴바의 `Prompt: N` — 현재 풀에 남은 프롬프트 수(그 자리가 권위값이다).
function currentPromptPoolCount() {
  const raw = document.getElementById('searchCount')?.textContent || '';
  const digits = raw.replace(/[^0-9]/g, '');
  return digits ? Number(digits) : null;
}

function applySetupGate(m) {
  if (setupController) setupController.applySetupGate(m);
}

function setLauncherConn(on) {
  if (setupController) setupController.setLauncherConn(on);
}

// ---- NAI Diffusion V5 Opus usage-limit pill (viewer top-right) ----
//
// Anlas 와 **다른 풀**이다. V5 는 무료 범위(캐릭터 레퍼런스 없이 1MP 이하 ·
// steps 28 이하)에서 Anlas 를 안 쓰는 대신 이 한도를 쓰고, 시간당 0.5% 회복한다.
// 서버는 폴링하지 않는다 — 세션 시작 · 모델/모드가 V5 로 바뀔 때만 1회 보낸다.
//
// ⚠️ `percent` 는 정수라 한 장 생성으로는 눈금이 안 움직인다. 값을 못 믿을 만큼
// 세밀한 표시는 하지 않고, 회복까지 남은 시간만 툴팁에 얹는다.
// 다중 계정이면 `percent` 는 **평균**으로 온다(사용자 명세: "통합 SUM -> AVG").
// 계정별 값은 배지를 눌러 여는 팝오버가 그린다 - naiAccountPanel.mjs.
// 배지 테두리 점멸 — 두 가지를 **다른 색·다른 횟수**로 구분한다(사용자 지정
// 2026-08-21). 퍼센트는 정수라 1% 가 움직이는 건 17장쯤에 한 번뿐이라, 계정이
// 바뀌는 것과 사용량이 실제로 닳는 것은 빈도가 전혀 다른 사건이다.
//   계정 전환   노랑   1회
//   1% 차감     연보라 2회
let lastUsagePercent = null;
let lastUsageAccount = null;
let usageFlashTimer = null;
function flashUsagePill(kind) {
  const pill = $('naiUsagePill');
  if (!pill) return;
  pill.classList.remove('usage-flash-switch', 'usage-flash-spend');
  void pill.offsetWidth;          // reflow — 연속 발생 시 매번 다시 재생된다.
  pill.classList.add(kind === 'spend' ? 'usage-flash-spend' : 'usage-flash-switch');
  if (usageFlashTimer) clearTimeout(usageFlashTimer);
  usageFlashTimer = setTimeout(() => {
    pill.classList.remove('usage-flash-switch', 'usage-flash-spend');
  }, kind === 'spend' ? 1500 : 800);
}

function onNaiUsageUpdate(m) {
  const pill = $('naiUsagePill');
  const value = $('naiUsageValue');
  if (naiAccountPanel) naiAccountPanel.onUsageUpdate(m);
  else pendingAccountUsage = m;
  // 무료 풀이 말랐는가. 값이 안 오면(옛 백엔드·조회 실패) **경고하지 않는다** -
  // 모르는 것을 소진으로 읽으면 멀쩡한 무료 생성에 가짜 금액이 뜬다.
  const nextExhausted = !!(m && m.quota_exhausted);
  if (nextExhausted !== naiQuotaExhausted) {
    naiQuotaExhausted = nextExhausted;
    updateAnlasPaidIndicator();
    if (nextExhausted) {
      showToast('무료 사용량을 다 썼습니다 - 지금부터 생성은 Anlas 를 씁니다', 'warning');
    }
  }
  if (!pill || !value) return;
  if (!m || !m.available) {
    pill.classList.add('hidden');
    // 숨김 시 기준을 지운다 - 재표시 첫 값에 오점멸이 나지 않게.
    lastUsagePercent = null;
    lastUsageAccount = null;
    return;
  }
  const pct = Number.isFinite(m.percent) ? m.percent : 0;
  // 차감이 우선이다. 한 번에 둘 다 일어나면 드문 쪽(1% 차감)을 보여 준다.
  const nextAccount = m.next_account_id || null;
  if (lastUsagePercent !== null && pct < lastUsagePercent) {
    flashUsagePill('spend');
  } else if (lastUsageAccount !== null && nextAccount && nextAccount !== lastUsageAccount) {
    flashUsagePill('switch');
  }
  lastUsagePercent = pct;
  if (nextAccount) lastUsageAccount = nextAccount;
  const accounts = Array.isArray(m.accounts) ? m.accounts : [];
  const multi = accounts.length > 1;
  // ⚠️ **V5 와 비V5 는 다른 값을 보여 준다**(사용자 지시 2026-08-21).
  //   V5   : 잔량 퍼센트 - 그 무료 풀을 실제로 쓰고 있으니 잔량이 답이다.
  //   비V5 : 퍼센트가 뜻이 없으므로(그 풀을 안 쓴다) **이번 세션 생성 장수**.
  //
  // ⚠️ 배지는 **총** 장수다. 팝오버 헤더가 '무료 / 총' 을 말하므로 여기서 또 무료를
  // 쓰면 같은 숫자가 나란히 두 번 나온다(사용자 지적 2026-08-21).
  const onV5 = m.uses_usage_limit !== false;
  // ⚠️ 비V5 + 계정 1개면 배지를 **숨긴다**(사용자 지시: "1개일 땐 Mute, 2개 이상이면
  // Show"). 그 조합에서는 보여 줄 게 없다 - 무료 사용량 게이지는 V5 전용이고, 통합
  // Anlas 와 부하 분산은 계정이 둘 이상일 때만 뜻이 있다. 상시 노출로 만들어 뒀더니
  // NAID4.5 에 계정 하나인 사용자에게 쓸모없는 버튼이 남았다(제보 2026-08-22).
  if (!onV5 && !multi) {
    pill.classList.add('hidden');
    if (naiAccountPanel) naiAccountPanel.closePopover();
    lastUsagePercent = null;
    lastUsageAccount = null;
    return;
  }
  value.textContent = onV5 ? `${pct}%` : String(Number(m.session_generations) || 0);
  // 추가 사용량(Extra Usage · 충전분) - 기본 뒤에 노랗게 '+n'. 기본을 다 쓴 뒤 쓰인다(사용자 결정 2026-10-22).
  const extraEl = $('naiUsageExtra');
  const extra = onV5 && !m.is_negative ? Math.max(0, Math.round(Number(m.purchased_percent) || 0)) : 0;
  if (extraEl) {
    extraEl.textContent = extra ? `+${extra}%` : '';
    extraEl.classList.toggle('hidden', !extra);
  }
  // 소진 표시는 V5 를 고른 동안에만 뜻이 있다(V4.5 는 이 무료 풀을 안 쓴다).
  pill.classList.toggle('is-out', !!m.is_negative && onV5);
  pill.classList.toggle('is-multi', multi);
  // ⚠️ `seconds_until_next_percent` 는 이름과 달리 **카운트다운이 아니다.**
  // 실측(2026-08-21): 계정 두 개가 잔량이 다른데도 같은 값(7888)이고, 15분이 지나도
  // 줄지 않는다. 즉 "다음 1% 까지 남은 시간" 이 아니라 **1% 당 걸리는 주기**다.
  // 그래서 "+1% 까지 N분" 이라고 쓰면 거짓말이 된다 - 회복 **속도**로 적는다.
  // (86400/7888 = 하루 10.95% → NAI 자신도 "11% per day" 로 표시한다.)
  const secs = Number(m.seconds_until_next_percent) || 0;
  const perDay = secs > 0 ? Math.round((86400 / secs) * 10) / 10 : 0;
  const rate = perDay > 0 ? `하루 약 ${perDay}% 회복` : '';
  const base = !onV5
    ? '이번 세션에 뽑은 장수 (1MP · 28스텝 이하는 Anlas 를 쓰지 않습니다)'
    : m.is_negative
      ? 'V5 무료 사용량 소진 — 이후 생성은 Anlas 를 씁니다'
      : `NovelAI Diffusion V5 Opus 사용량${rate ? ` · ${rate}` : ''}`;
  const extraNote = extra ? `\n추가 사용량 ${extra}% - 기본을 다 쓴 뒤 사용합니다(Anlas 아님)` : '';
  pill.title = `${base}${extraNote}\n${multi ? `계정 ${accounts.length}개 · ` : ''}눌러서 계정 관리`;
  pill.classList.remove('hidden');
}

// ---- NAI 해상도 밴드 (Small / Normal / Large / Wallpaper) ----
//
// NAI 는 자기 UI 에서 이 이름들을 쓰는데 이름당 Portrait/Landscape/Square 셋만 준다.
// NAIA 는 1MP 종횡비 일곱 개로 돌아가서, 그대로 붙이면 `1088x960`·`1152x896` 같은
// 비율이 Small/Large 에서 사라진다 - 그래서 밴드마다 일곱을 스케일해 채웠다
// (사용자 지시 2026-08-28). ⚠️ 표는 **백엔드가 내려 준다**(`options_nai_resolution_preset`).
// 화면이 같은 숫자를 따로 들면 한쪽만 고쳤을 때 드롭다운이 거짓말을 한다.
let naiResolutionBands = [];      // [{id, label, resolutions:[...]}]
// 마지막으로 아는 상태. 컨트롤은 **'NAI 전용 도구' 런처가 그린다**(WEBUI/COMFYUI 의
// 해상도 프리셋과 같은 자리). 런처 렌더가 우리 뒤에 올 수 있고 모드가 바뀌면 다시
// 그리므로, 상태를 들고 있다가 새로 그려진 칸에 다시 씌운다 - 안 그러면 체크가
// 풀린 채로 남아 화면과 서버가 어긋난다.
let naiBandState = {enabled: false, id: 'normal'};

/** 밴드 컨트롤이 있는 자리를 **전부** 찾는다(런처 · 나중에 다른 화면이 생겨도). */
function naiBandControlSets() {
  return Array.from(document.querySelectorAll('[data-nai-band-select]')).map(select => ({
    select,
    toggle: (select.closest('[data-nai-band-row]') || document)
      .querySelector('[data-nai-band-enabled]'),
  }));
}

function syncNaiResolutionBandControls(enabled, bandId) {
  if (enabled !== undefined) naiBandState.enabled = !!enabled;
  if (bandId) naiBandState.id = String(bandId);
  const wanted = naiResolutionBands.map(b => b.id);
  for (const {select, toggle} of naiBandControlSets()) {
    if (wanted.length) {
      const existing = Array.from(select.options).map(o => o.value);
      if (existing.length !== wanted.length || existing.some((v, i) => v !== wanted[i])) {
        select.innerHTML = naiResolutionBands
          .map(b => `<option value="${escHtml(b.id)}">${escHtml(b.label)}</option>`)
          .join('');
      }
      select.value = naiBandState.id;
    }
    select.disabled = !naiBandState.enabled;
    if (toggle) toggle.checked = naiBandState.enabled;
  }
}

function setNaiResolutionBandEnabled(enabled) {
  syncNaiResolutionBandControls(enabled, naiBandState.id);
  setParam('nai_resolution_preset_enabled', String(Boolean(enabled)));
}

function setNaiResolutionBand(bandId) {
  syncNaiResolutionBandControls(true, bandId);
  // 밴드를 고르면 켜는 것이 의도다 - 켜고 나서 다시 고르라고 하면 한 번 헛돈다.
  setParam('nai_resolution_preset_enabled', 'true');
  setParam('nai_resolution_preset', bandId);
}

// ---- 유료 설정 경고 (상단 Anlas 알약 점멸) ----
//
// 사용자 지정(2026-08-28): NAI 모드에서 이번 생성이 **Anlas 를 물면** 상단 잔량을
// 연노랑↔주황으로 0.5초 간격 점멸시킨다. 무심코 유료 설정으로 넘어간 것을 누르기
// 전에 알아채게 하는 장치다.
//
// ⚠️ 문턱은 **백엔드가 준 값**을 쓴다(`params.nai_free_limits`). 실제 과금 집계가
//    쓰는 `core/nai_free_usage.py` 가 SSOT 이고, 여기 숫자를 따로 들면 한쪽만
//    고쳤을 때 경고가 거짓말을 한다. 아래 기본값은 그 파일이 오기 전 한 순간용.
let naiFreeLimits = {steps: 28, pixels: 1024 * 1024};
// 이번 생성의 **추정** Anlas. 백엔드가 계산해 파라미터와 함께 내려 준다
// (`core/nai_anlas_cost.py`) - 화면이 같은 식을 따로 들면 한쪽만 낡는다.
let naiAnlasCost = 0;
// 무료 풀이 마른 뒤의 가격(무료 대역이어도 값이 있다).
let naiAnlasCostIfPaid = 0;
// 마지막으로 받아들인 금액의 차례(서버가 금액마다 `nai_cost_rev` = `{session, rev}` 를 붙인다 - 금액이 달라질 때마다 +1).
let naiCostRev = {session: '', rev: -1};
// 레퍼런스 인셋으로 나가는 요청의 금액(서버의 `nai_inset_cost` - 인셋이 꺼져 있으면 null). 위의 `naiAnlasCost` 는 인셋
// **없이** 나가는 요청의 금액이다. 어느 쪽을 보일지는 `naiEffectiveAnlasCost` 가 실제로 나갈 길로 고른다.
let naiInsetCost = null;
let naiInsetCostIfPaid = null;

/** 서버가 준 금액(`nai_anlas_cost` · `nai_anlas_cost_if_paid`)을 받아들인다. 받았으면 true.
 *
 *  ⚠️ 금액이 오는 길이 여럿이다 - 파라미터 메시지(WS)와 레퍼런스 인셋의 상태(HTTP). 길이 다르면 순서가 뒤바뀐다:
 *     스텝이나 해상도를 바꿔 새 금액을 받은 뒤에 그 전에 계산된 답이 늦게 오면 옛 금액이 덮는다(유료인데 칩이
 *     사라졌다 - Codex 리뷰 2026-10-10). 같은 실행(`session`) 안에서 **차례가 더 낮은 금액은 버린다.**
 *     차례가 없는 메시지(옛 백엔드 · 인페인트 세션의 상태)는 예전처럼 받는다. */
function applyNaiCost(m) {
  if (!m || !('nai_anlas_cost' in m)) return false;
  const stamp = m.nai_cost_rev;
  if (stamp && Number.isFinite(stamp.rev)) {
    const session = String(stamp.session || '');
    if (session === naiCostRev.session && stamp.rev < naiCostRev.rev) return false;
    naiCostRev = {session, rev: stamp.rev};
  }
  naiAnlasCost = Number(m.nai_anlas_cost) || 0;
  if ('nai_anlas_cost_if_paid' in m) naiAnlasCostIfPaid = Number(m.nai_anlas_cost_if_paid) || 0;
  if ('nai_inset_cost' in m) {
    const known = m.nai_inset_cost !== null && m.nai_inset_cost !== undefined;
    naiInsetCost = known ? Number(m.nai_inset_cost) || 0 : null;
    naiInsetCostIfPaid = known ? Number(m.nai_inset_cost_if_paid) || 0 : null;
  }
  return true;
}
// **이번 생성이 쓸 계정들의 무료 풀이 말랐는가.** 백엔드의 `generation_quota_exhausted`
// 판정을 그대로 받는다 - 화면에서 `percent <= 0` 으로 흉내 내면 지목 계정·미확인
// 캐시에서 판정이 갈라져, 돈 가드와 경고가 서로 다른 말을 한다.
let naiQuotaExhausted = false;

/** 지금 화면에 띄울 금액. 무료 풀이 말랐으면 무료 대역도 값이 있다. */
function naiEffectiveAnlasCost() {
  // ⚠️ 금액은 두 벌이다 - **실제로 나갈 길**의 것을 쓴다. 레퍼런스 인셋으로 나가는 생성이면 인셋 캔버스의 금액,
  //    아니면(프리셋 · 시퀀스 탭 · Interactive · 인페인트 세션 · 인셋 꺼짐) 인셋 없이 나가는 요청의 금액이다.
  //    한 벌로 쓰면 어느 한쪽이 틀린다: 무료 인셋을 켠 채 유료 해상도로 프리셋 생성을 하면 0 이 떴다(Codex 리뷰 8차).
  if (generationGoesThroughInset() && naiInsetCost !== null) {
    return naiQuotaExhausted ? naiInsetCostIfPaid : naiInsetCost;
  }
  return naiQuotaExhausted ? naiAnlasCostIfPaid : naiAnlasCost;
}

/** 지금 설정으로 생성하면 Anlas 를 무는가. (NAI 모드에서만 뜻이 있다) */
function naiGenerationCostsAnlas() {
  if (String(currentMode || modeSelect?.value || '').toUpperCase() !== 'NAI') return false;
  // ⚠️ **무료 풀이 마르면 설정이 무료 대역이어도 돈이 나간다.** 이 한 줄이 없으면
  //    0% 이후에도 화면이 "무료" 라고 말해, 사용자가 모르는 사이에 Anlas 가 빠진다
  //    (사용자 지정 2026-08-28: "지금부터 돈이 나갈 수 있어" 를 알리는 것이 핵심).
  //    판정은 백엔드가 준 것을 그대로 쓴다 - V5 여부·지목 계정까지 그쪽이 본다.
  if (naiQuotaExhausted) return true;
  if (sequenceLargeSelected()) return true;
  // ⚠️ **인페인트를 무조건 유료로 치지 않는다.** 한때 그렇게 했는데 라이브 실측이
  //    뒤집었다(2026-08-28): 832x1216 4스텝 인페인트는 Anlas 가 한 푼도 안 빠졌고,
  //    1280x1280 은 14 가 빠졌다. 규칙은 t2i 와 **같다** - 크기와 스텝만 본다.
  //    (인페인트가 V5 사용량을 깎는 것은 맞지만 그것은 **다른 풀**이고, 화면도
  //     USAGE 알약이 따로 말한다. 여기서 판정하는 것은 Anlas 뿐이다.)
  //    세션 중에는 아래 해상도 후보가 **캔버스**를 가리켜야 하는데, 그 계산은
  //    백엔드가 `cost_params_for_context` 로 하고 금액을 실어 보낸다.
  const steps = Number(paramEls.steps?.value);
  if (Number.isFinite(steps) && steps > naiFreeLimits.steps) return true;
  // ⚠️ Rnd Res 가 켜져 있으면 실제 해상도는 **추첨 결과**다. 화면에 떠 있는 값만
  //    보면 목록에 큰 것이 섞여 있을 때 경고 없이 Anlas 가 나간다 - 켜져 있으면
  //    후보 중 **가장 큰 것**으로 판정한다.
  const randomOn = !!qRndRes?.classList.contains('on');
  // ⚠️ 인페인트 세션 중에 나가는 것은 Params 탭 해상도가 아니라 **캔버스**다.
  //    (Rnd Res 도 세션에는 안 걸린다 - 캔버스는 사용자가 도크에서 직접 고른다.)
  //    이걸 안 보면 도크에서 Wallpaper 를 골라 놓고도 Params 탭이 무료 대역이라
  //    금액 칩이 안 뜬다 - 실제로는 Anlas 가 나간다(실측 2026-08-28).
  const session = moduleStateCache.get('img2img');
  // ⚠️ **레퍼런스 인셋이 켜져 있으면** 일반 생성은 Params 탭 해상도도 Rnd Res 의 추첨도 아닌 **인셋 캔버스**로 나간다.
  //    그 캔버스는 1MP 를 넘을 수 있다(고해상도 캔버스 - 사용자 지정 2026-10-10). 여기서 안 보면 백엔드가 금액을
  //    실어 보내도 칩이 안 뜬다(라이브 실측: 금액 42 인데 '무료' 판정). 반대로 Params 가 큰 해상도여도 인셋 캔버스가
  //    1MP 이하면 무료다. (인페인트 세션이 열려 있으면 인셋은 주입되지 않는다 - 세션 캔버스가 먼저다.)
  const inset = (generationGoesThroughInset() && referenceInsetState.width && referenceInsetState.height)
    ? [`${referenceInsetState.width} x ${referenceInsetState.height}`] : null;
  const candidates = (session?.active && session.width && session.height)
    ? [`${session.width} x ${session.height}`]
    : inset || (randomOn && paramEls.resolution
      ? Array.from(paramEls.resolution.options || []).map(o => o.value)
      : [paramEls.resolution?.value || qResolution?.value || '']);
  return candidates.some(text => {
    const wh = parseResolutionText(text);
    return wh ? wh.width * wh.height > naiFreeLimits.pixels : false;
  });
}

/** Generate 버튼의 내부 HTML. **금액 칩을 여기서 함께 만든다.**
 *
 *  ⚠️ 버튼 안에 칩을 두려면 이 방법뿐이다. `updateGenerateButtonMode` 와 생성 중
 *     경과시간 타이머가 `btnGen.innerHTML` 을 통째로 다시 쓰기 때문에, 밖에서
 *     append 만 하면 100ms 마다 지워진다. 라벨을 만드는 자리를 하나로 모아 칩을
 *     항상 함께 그린다(사용자 지시 2026-08-28).
 *
 *  ⚠️ 칩은 라벨 **뒤**에 온다. 인페인트 잠금이 라벨을 "맨 뒤 텍스트 노드" 로 찾는데
 *     (`applyInpaintSessionLock`), 칩은 element 라 그 탐색에 안 걸린다.
 */
/** Generate 의 금액 칩에 적을 글. 보통은 추정 금액(`27 Anlas`)이다.
 *  ⚠️ **레퍼런스 인셋으로 나가는 생성은 숫자 없이 'Anlas 소모' 라고만 적는다**(사용자 지정 2026-10-10: "Anlas 소모량은
 *     불명확하니 모두 'Anlas 소모' 로 대체"). 추정식은 일반 생성을 웹에서 잰 것이라, 인셋 인페인트의 실제 청구와 다를 수
 *     있다. 인페인트 세션이 열려 있으면 인셋은 주입되지 않는다 - 그때는 예전처럼 숫자다. */
function genCostChipText(cost) {
  return (generationGoesThroughInset() || sequenceLargeSelected()) ? 'Anlas 소모' : `${cost.toLocaleString()} Anlas`;
}

/** Sequence 탭에서 [라지 (유료)] 를 골랐나 - 만화 한 장이 1MP 를 넘어 Anlas 를 쓴다(사용자 2026-10-18).
 *  금액 추정은 Params 해상도로 한 것이라 이 크기를 모른다 - 칩은 숫자 없이 'Anlas 소모'. */
function sequenceLargeSelected() {
  return activePromptTab === 'sequence' && !!sequencePresetControl?.isLarge?.();
}

/** 지금 [Generate] 를 누르면 **레퍼런스 인셋으로 나가는가.** 서버가 인셋을 주입하는 조건과 맞춘다
 *  (`HeadlessImageModuleParamService._apply_reference_inset_pin`): 인셋이 켜져 있고 · 인페인트 세션이 없고 ·
 *  **일반 생성**일 때다. 프리셋 · 시퀀스 · I.Sequence 탭의 Generate 는 자기 요청(특수 요청)을 보내 인셋이 주입되지
 *  않는다 - 거기서 'Anlas 소모' 라고 적거나 인셋 캔버스로 유료를 판정하면 틀린다(Codex 리뷰 7차).
 *  ⚠️ 탭 목록은 `canQueueGenerate` 의 것과 같다 - Generate 가 자기 흐름을 타는 탭들이다. */
function generationGoesThroughInset() {
  if (!referenceInsetState) return false;
  // 서버는 NAI 생성에만 인셋을 싣는다(`HeadlessImageModuleParamService.apply`).
  if (!referenceInsetModeAllowed()) return false;
  if (moduleStateCache.get('img2img')?.active) return false;
  // Interactive 가 켜져 있으면 일반 탭의 Generate 도 `interactive_mode_request` 를 달고 나간다 - 특수 요청이라 인셋이
  // 주입되지 않는다(Codex 리뷰 8차: 화면만 인셋으로 나간다고 보고 '무료' 로 판정했다).
  if (interactivePanel?.isActive?.()) return false;
  return !['preset', 'sequence', 'isequence'].includes(activePromptTab);
}

function genButtonHtml(label) {
  const cost = naiEffectiveAnlasCost();
  const show = naiGenerationCostsAnlas() && (cost > 0 || sequenceLargeSelected());
  // 대기가 있으면 `+N` 을 붙이고, 유료면 금액도 **대기만큼** 곱해 보인다 - 서버의 무료
  // 사용량 차단은 Auto Gen 루프에만 걸리고 사람이 쌓은 장은 그대로 유료로 나간다.
  // 화면이 유일한 경고다(Fable 검토 2026-09-23).
  const waiting = queuePending > 0 ? ` +${queuePending}` : '';
  const times = queuePending > 0 ? ` ×${queuePending}` : '';   // 도는 장은 이미 나갔다 - 남은 것만
  const chip = show
    ? `<span class="gen-cost-chip">${escHtml(genCostChipText(cost))}${escHtml(times)}</span>`
    : '';
  return `<span class="shortcut-hint">CTRL + ENTER</span>${escHtml(label)}${escHtml(waiting)}${chip}`;
}

/** 사람이 누른 Generate 를 **생성 중에도** 큐에 쌓아도 되는 자리인가(사용자 지정 2026-09-23).
 *  일반 프롬프트 탭만이다 - 프리셋·시퀀스·I.Sequence 탭은 자기 흐름이 있고, 인페인트
 *  세션은 도크의 [인페인트 생성] 으로 간다(그쪽 잠금을 그대로 둔다). */
function canQueueGenerate() {
  if (['preset', 'sequence', 'isequence'].includes(activePromptTab)) return false;
  return !virtualCharacterSession();
}

/** 스스로 발사하는 루프가 볼 "바쁨" - 생성 중이거나 **큐에 기다리는 장이 있다**. */
function busyForLoops() {
  return generating || queuePending > 0;
}

/** 값만 바뀐 경우 - 라벨은 건드리지 않고 칩만 갈아 끼운다.
 *  (라벨을 다시 쓰면 인페인트 잠금의 `Inpaint` 라벨이 벗겨진다.) */
function syncGenCostChip() {
  if (!btnGen) return;
  const cost = naiEffectiveAnlasCost();
  const show = naiGenerationCostsAnlas() && (cost > 0 || sequenceLargeSelected());
  let chip = btnGen.querySelector('.gen-cost-chip');
  if (!show) { if (chip) chip.remove(); return; }
  if (!chip) {
    chip = document.createElement('span');
    chip.className = 'gen-cost-chip';
    btnGen.appendChild(chip);
  }
  chip.textContent = genCostChipText(cost);
}

function updateAnlasPaidIndicator() {
  const paid = naiGenerationCostsAnlas();
  if (anlasPill) anlasPill.classList.toggle('is-paid', paid);
  // Generate **안**의 금액 칩. 무료면 아예 안 띄운다 - 늘 떠 있으면 경고가 아니라
  // 배경이 된다.
  syncGenCostChip();
  // USAGE 패널도 기준을 바꾼다 - 유료 설정에서 V5 무료 퍼센트를 크게 띄우면
  // 깎이는 것(Anlas)과 다른 것을 보고 있게 된다(사용자 지정 2026-08-28).
  naiAccountPanel?.setPaidMode?.(paid);
}

// ---- NAI Anlas pill (viewer bottom-left) ----
// Desktop fetches subscription every 5 min + on every NAI generation,
// then broadcasts `anlas_update`. Web is read-only.
// NOTE: Opus 등급도 Anlas 를 소모하므로 무제한/∞ 표시 안 함. 단순 숫자만.
const anlasPill = $('anlasPill');
const anlasValue = $('anlasValue');
let lastAnlasValue = null;       // 직전 표시 잔량 — 감소 감지(소비 점멸)용.
let anlasFlashTimer = null;
function flashAnlasPill() {
  if (!anlasPill) return;
  anlasPill.classList.remove('anlas-flash');
  void anlasPill.offsetWidth;    // reflow로 애니메이션 재시작(연속 소비 시 매번 점멸).
  anlasPill.classList.add('anlas-flash');
  if (anlasFlashTimer) clearTimeout(anlasFlashTimer);
  anlasFlashTimer = setTimeout(() => { if (anlasPill) anlasPill.classList.remove('anlas-flash'); }, 750);
}
function onAnlasUpdate(m) {
  if (!anlasPill || !anlasValue) return;
  if (!m.available) {
    anlasPill.classList.add('hidden');
    lastAnlasValue = null;       // 숨김 시 기준 리셋 — 재표시 첫 값에 오점멸 방지.
    return;
  }
  anlasPill.classList.remove('hidden');
  const n = Number(m.anlas || 0);
  anlasPill.classList.toggle('low', n > 0 && n < 100);
  anlasValue.textContent = n.toLocaleString();
  // 계정이 둘 이상이면 서버가 **합계**를 보낸다(사용자 지정 2026-08-21). 한 계정
  // 잔량만 띄우면 생성이 다른 계정에서 나갈 때 숫자가 안 움직여 "Anlas 가 안 준다"
  // 로 보인다. 합계라는 것을 툴팁과 표식으로 알린다.
  const accounts = Number(m.account_count) || 0;
  anlasPill.classList.toggle('is-combined', accounts > 1);
  anlasPill.title = accounts > 1
    ? `NAI Anlas — 계정 ${accounts}개 합계`
    : 'NAI subscription';
  // 잔량이 줄었을 때만(=소비) pill을 짧게 점멸. 초기 로드(기준 없음)·충전(증가)은 제외.
  if (lastAnlasValue !== null && n < lastAnlasValue) flashAnlasPill();
  lastAnlasValue = n;
}

function updateApiStatus(m) {
  if (setupController) setupController.updateApiStatus(m);
  if (m && typeof m === 'object' && 'nai_configured' in m) {
    naiConfigured = !!m.nai_configured;
    updateNaiDirectorButton();
  }
  reconcileActiveApiMode('api_status');
  animaSetupPanel?.render?.();          // [ANIMA로 시작] 은 연결 상태에 매인다
  void remoteAccessPanel?.refresh();   // 같은 PC 의 다른 창이 스위치 · 코드를 바꾸면 이 방송이 온다
}

// ---- Module floating panel ----
const modulePopup = $('modulePopup');
const moduleTitle = $('modulePopupTitle');
const moduleGuideBtn = $('modulePopupGuide');
const moduleBody = $('modulePopupBody');
const modulePopupAction = $('modulePopupAction');
const modulePopupDetach = $('modulePopupDetach');

// 모듈 헤더 우측 [ⓘ 가이드] 버튼의 오버뷰 문구 (모듈별). 없으면 버튼 숨김.
const MODULE_OVERVIEW_GUIDES = {
  prompt_engineering: [
    'NAIA의 프롬프트 생성은 이 프롬프트 엔지니어링 모듈을 통해 진행됩니다.',
    '일반적인 프롬프트 구조: [랜덤 프롬프트 인원 수] · {Prefix Prompts} · [랜덤 프롬프트] · {Postfix Prompts}',
    'Auto-Hide에 입력한 프롬프트는 랜덤 프롬프트가 Prefix·Postfix와 결합되는 과정에서 소거됩니다.',
    '전처리에서는 랜덤 프롬프트에 포함될 요소를 결정할 수 있습니다. 각 기능을 확인해 보세요.',
    '※ WC Solo 모드에서는 Auto-Hide와 Preprocessing Option이 적용되지 않고, {Prefix Prompt}·{Postfix Prompt}와 와일드카드만으로 구성됩니다.',
  ].join('\n\n'),
  search: [
    'Prompt Search — 태그·키워드로 아카이브 전체를 검색해 생성 풀(결과셋)을 새로 만듭니다. Quick(태그 필터)이 기존 결과셋을 가볍게 좁히는 것과 달리, 이쪽은 무거운 전체 검색이라 [검색] 버튼으로 명시적으로 실행합니다.',
    'Search Keyword(포함) 문법 — 쉼표로 구분한 태그를 모두 포함(AND). {a|b|c} = 그 그룹 중 하나라도 포함(OR). *tag = 정확히 그 태그만(부분일치 없이 완전 일치). 예: 1girl, {smile|grin}, *solo',
    'Exclude Keyword(제외) 문법 — 포함과 문법이 다릅니다. tag = 그 문자열이 든 행을 제외(부분일치 — 예: girl 은 1girl·cowgirl 까지 제외). ~tag = 정확히 그 태그만 제외(예: ~girl 은 1girl 을 남김). ※ 제외 칸에서는 {a|b}·*tag 는 동작하지 않습니다.',
    '공통 — 태그의 _(언더바)는 공백으로 처리됩니다. 검색은 켜진 등급(G/S/Q/E)에만 적용됩니다.',
    'Remaining = 현재 풀에 남은 프롬프트 수. Parquet = 커스텀 결과셋 불러오기/합치기/내보내기. 심층검색 = 결과셋을 테이블로 깊게 다듬기. 복원 = 직전 스냅샷으로 되돌리기.',
  ].join('\n\n'),
  automation: [
    '자동화는 Auto Generate(자동 생성)를 제어하는 컨트롤러입니다. [시작]을 누르면 자동 생성이 켜지고, 설정한 종료 조건에 도달하면 자동으로 꺼집니다 — 자동화 자체가 이미지를 생성하지 않고, 생성은 자동 생성 루프를 통해 진행됩니다.',
    '종료 조건 — 무제한: 직접 [정지]할 때까지 계속 / 타이머: 지정한 시간(분)이 지나면 종료 / 횟수: 지정한 장수를 생성하면 종료.',
    '반복 횟수 — 같은 프롬프트로 N회 생성한 뒤 다음 프롬프트로 넘어갑니다(시드는 매번 바뀌어 변주가 생깁니다). 값은 저장되지 않고 항상 1로 시작합니다.',
    '지속 자동화 — Auto Gen을 켜면 저장된 자동화 설정으로 자동 시작합니다(Auto Gen이 트리거). 완료(횟수/타이머)되면 자동화와 Auto Gen이 모두 꺼지므로 무한 생성되지 않으며, 다시 돌리려면 Auto Gen을 다시 켜면 됩니다.',
  ].join('\n\n'),
  vibe_transfer: [
    'Vibe Transfer — 참조 이미지의 분위기(색감·화풍·구도 등)를 추출해 생성에 반영하는 NAI 전용 도구입니다. Upload/Paste하거나 Storage(저장된 인코딩)·Cluster(묶음)에서 불러온 뒤 Enable하면 적용됩니다.',
    'Ref Strength — 반영 강도(-1~1). Info Extracted(IE) — 참조에서 추출하는 정보량(클수록 원본에 가깝게). 헤드리스에서는 미리 인코딩된 항목만 사용합니다(새 인코딩 생성 불가).',
    '여러 장을 동시에 켤 수 있고 5장 이상은 Anlas가 추가될 수 있습니다. 활성 강도 합이 1.0을 넘으면 Normalize로 정규화하세요. Character Reference와 상호배타입니다(하나를 켜면 다른 쪽이 꺼집니다).',
  ].join('\n\n'),
  character_reference: [
    'Character Reference — 참조 이미지의 캐릭터/화풍을 director 방식으로 반영하는 NAID4.5 · V5 도구입니다. Upload/Paste하거나 Storage에서 불러온 뒤 Enable하면 적용됩니다.',
    '참조 유형 — Char & Style(캐릭터+화풍) / Character(캐릭터만) / Style(화풍만). Strength — 반영 강도. Fidelity — 원본 충실도(높을수록 참조에 가깝게).',
    'Vibe Transfer와 상호배타이며(하나를 켜면 다른 쪽이 꺼짐), NAID4.5F/C 모델에서만 동작합니다.',
  ].join('\n\n'),
  character: [
    'Character — 여러 캐릭터를 개별 슬롯으로 구성해 멀티 캐릭터 생성에 쓰는 NAI 전용 도구입니다. 활성화한 뒤 각 슬롯에 캐릭터별 프롬프트와 UC(네거티브)를 입력합니다.',
    '슬롯 상태 — active(생성에 사용) / inactive(미사용) / cold(보류: 입력은 유지하되 이번 생성에서 제외). 생성에는 active 슬롯만 캐릭터로 들어갑니다.',
    '프롬프트·UC에는 와일드카드(__name__)도 사용할 수 있고, 리롤을 켜면 자동 생성 중 캐릭터 구성을 매 생성마다 다시 적용합니다.',
  ].join('\n\n'),
  wildcard: [
    '와일드카드 — 프롬프트의 __이름__ 토큰을 생성 때마다 해당 파일(이름.txt)의 한 줄로 치환합니다. 좌측 Browse 트리에서 파일을 탐색하고, 파일을 클릭하면 내용 편집·미리보기·조립 팝업이 열립니다.',
    '호출 문법 — __name__ = 일반(랜덤 1줄) · __*name__ = 순차(순서대로 한 줄씩) · __*master__ + __$master:slave__ = 종속(master가 한 바퀴 돌 때마다 slave가 한 칸 전진). 가중치는 200:텍스트(기본 100), 하위폴더는 __folder/name__ 로 호출합니다.',
    '파일 팝업 — 하단 [랜덤 / 순차 / $종속:순차] 탭에서 무작위 샘플을 뽑아보고, $종속:순차에서 slave를 좌측 트리 클릭으로 지정하면 구문과 한 바퀴·완주 생성 횟수를 확인하고 복사·삽입할 수 있습니다.',
  ].join('\n\n'),
};

function applyModuleOverviewGuide(moduleId) {
  if (!moduleGuideBtn) return;
  const guide = MODULE_OVERVIEW_GUIDES[moduleId] || '';
  if (guide) {
    moduleGuideBtn.dataset.naiaGuide = guide;
    moduleGuideBtn.style.display = '';
  } else {
    delete moduleGuideBtn.dataset.naiaGuide;
    moduleGuideBtn.style.display = 'none';
  }
}
const chunkPanel = $('chunkPanel');
let currentModuleId = null;
let moduleSendTimer = null;
let pendingModuleEdit = null;

// ── Tag / Tag Filter surface lock ────────────────────────────────────────────
// A search / parquet load-merge / rating toggle / tag-filter search on a large
// archive (or a slow machine) mutates the shared result pool. Interleaving a
// second op before the first's reply corrupts the pool/rating state, so we lock
// the Tag Filter popup and (when open) the Search module while any such request
// is in flight. Release is keyed to the actual completion WS event, not a fixed
// timeout — so a fast backend barely shows the overlay while a slow one stays
// protected until it truly finishes.
//
// Lock reasons are tracked per SOURCE (not a single boolean) so an overlapping
// op can't be unlocked by another op's completion. Two independent completion
// channels exist: 'pool' ops (search / rating / parquet / restore / chunk-load)
// settle on search_state (or search_loading:false); a background 'tagfilter'
// search settles on tag_filter_result / _assigned. The pool ops are serialized
// server-side, so collapsing them to one 'pool' key is safe; only 'tagfilter'
// genuinely overlaps them. A 120ms show-delay suppresses the flash for
// sub-perceptual round-trips; the 90s safety timer force-clears every source if
// a reply is genuinely lost (re-armed by search_progress for long scans).
const tagSurfaceLock = (() => {
  const SHOW_DELAY_MS = 120;
  const SAFETY_MS = 90000;
  const sources = new Set();   // active lock reasons: 'pool' | 'tagfilter'
  let showTimer = null;
  let safetyTimer = null;
  const isBusy = () => sources.size > 0;
  function paint() {
    const on = isBusy();
    const tf = document.getElementById('tagFilterLock');
    if (tf) tf.classList.toggle('active', on);
    syncModuleSearchLock();
  }
  function syncModuleSearchLock() {
    const el = document.getElementById('moduleSearchLock');
    if (el) el.classList.toggle('active', isBusy() && currentModuleId === 'search');
  }
  function setCaption(text) {
    const value = String(text || '');
    document.querySelectorAll('.panel-lock-caption').forEach(el => { el.textContent = value; });
  }
  function clearTimers() {
    if (showTimer) { clearTimeout(showTimer); showTimer = null; }
    if (safetyTimer) { clearTimeout(safetyTimer); safetyTimer = null; }
  }
  function armSafety() {
    if (safetyTimer) clearTimeout(safetyTimer);
    safetyTimer = setTimeout(clearAll, SAFETY_MS);
  }
  function begin(source) {
    armSafety();
    const wasBusy = isBusy();
    sources.add(String(source || 'pool'));
    if (wasBusy) return;          // overlay already shown/pending — just tracked the extra source
    if (showTimer) clearTimeout(showTimer);
    showTimer = setTimeout(() => { showTimer = null; paint(); }, SHOW_DELAY_MS);
  }
  function refresh() { if (isBusy()) armSafety(); }   // progress heartbeat keeps a long scan locked
  function end(source) {
    sources.delete(String(source || 'pool'));
    if (isBusy()) { paint(); return; }   // other sources still in flight — stay locked
    clearTimers();
    setCaption('');
    paint();
  }
  function clearAll() {
    sources.clear();
    clearTimers();
    setCaption('');
    paint();
  }
  return { begin, refresh, end, clearAll, setCaption, syncModuleSearchLock, isBusy };
})();

// ── Search-pool load (chunk-load) progress + Random gate ─────────────────────
// A dedicated, authoritative state for the *pool load* (startup temp parquet,
// custom parquet load/merge/upload). Distinct from the tag-surface overlay: it
// owns (a) a persistent, always-visible progress toast (so the user sees it even
// with no panel open) and (b) the Random button gate. The gate is re-asserted on
// an interval so an unrelated button re-render can't silently re-enable Random
// mid-load; it clears ONLY on the genuine completion signal (search_loading
// loading:false), never on a stray event. Row progress re-arms nothing here —
// completion is explicit.
const poolLoad = (() => {
  const SAFETY_MS = 180000;   // force-release only if the authoritative search_state is genuinely lost
  let active = false;
  let loaded = 0;
  let total = 0;
  let phase = 'load';   // 'load' (chunk read, %) | 'filter' (tag-filter index build) | 'prepare' (between phases)
  let reassertTimer = null;
  let safetyTimer = null;
  function render() {
    const toast = document.getElementById('poolLoadToast');
    if (toast) {
      if (active) {
        if (phase === 'filter') {
          const pct = total > 0 ? Math.min(100, Math.round((loaded / total) * 100)) : null;
          toast.textContent = pct !== null
            ? `태그 필터 전처리 ${pct}%   (${loaded.toLocaleString()} / ${total.toLocaleString()}행)`
            : '태그 필터 적용 중…  (대용량 풀 전처리)';
        } else if (phase === 'prepare') {
          toast.textContent = '검색 풀 준비 중…';
        } else {
          const pct = total > 0 ? Math.min(100, Math.round((loaded / total) * 100)) : null;
          toast.textContent = pct !== null
            ? `검색 풀 로딩 중… ${pct}%   (${loaded.toLocaleString()} / ${total.toLocaleString()}행)`
            : '검색 풀 로딩 중…';
        }
        toast.classList.add('active');
      } else {
        toast.classList.remove('active');
      }
    }
    const btn = document.getElementById('btnRnd');
    if (btn) btn.classList.toggle('pool-locked', active);
  }
  function armTimers() {
    // Re-assert the gate periodically: if any other render clears .pool-locked,
    // it comes back within the interval while the pool is still preparing.
    if (!reassertTimer) reassertTimer = setInterval(render, 400);
    if (safetyTimer) clearTimeout(safetyTimer);
    safetyTimer = setTimeout(stop, SAFETY_MS);
  }
  function update(l, t, ph) {
    active = true;
    phase = ph === 'filter' ? 'filter' : 'load';
    loaded = Number(l) || 0;
    total = Number(t) || 0;
    render();
    armTimers();
  }
  // A phase's heavy work reported done, but the pool isn't authoritatively ready
  // yet (a reconstruct/assign may follow). Stay gated with an indeterminate
  // status until the final search_state calls stop() — no ungate gap between
  // load → reconstruct → filter.
  function hold() {
    if (!active) return;
    phase = 'prepare';
    render();
    armTimers();
  }
  function stop() {
    active = false;
    if (reassertTimer) { clearInterval(reassertTimer); reassertTimer = null; }
    if (safetyTimer) { clearTimeout(safetyTimer); safetyTimer = null; }
    render();
  }
  return { update, hold, stop, isActive: () => active, curPhase: () => (active ? phase : null) };
})();
const lockTagSurface = source => tagSurfaceLock.begin(source);
const unlockTagSurface = source => tagSurfaceLock.end(source);

// [프롬프트 도구] > [구도 / 시점 제어](사용자 지시 2026-10-16) - 반구 위 관찰점 -> 구도 가중치 태그. 처음 열 때 불러온다.
// (`viewpointControl` 은 setNaiHighlightMode 가 읽어서 그 앞 - currentMode 옆에 선언한다.)
let viewpointControlLoading = null;
function openViewpointControlTool() {
  if (viewpointControl) {
    viewpointControl.toggle();
    if (moduleLauncherControl) moduleLauncherControl.updateState();
    return;
  }
  if (viewpointControlLoading) return;
  // 메인 프롬프트에 넣는 단추는 없다 - 사용자가 글 칸에서 복사해 붙인다(사용자 지시 2026-10-17).
  viewpointControlLoading = import('./js/features/viewpointControlWindow.mjs?v=20261017-vpc27')
    .then(({createViewpointControlWindow}) => {
      viewpointControl = createViewpointControlWindow({
        document,
        window,
        getMode: () => currentMode || modeSelect.value || 'NAI',
        notify: (msg, type) => showToast(msg, type),
        escHtml,
        onVisibilityChange: () => { if (moduleLauncherControl) moduleLauncherControl.updateState(); },
        instantGenerate: generateViewpointInstant,
      });
      viewpointControl.open();
    })
    .catch(error => {
      console.error('Failed to open viewpoint control', error);
      showToast('구도 / 시점 제어를 열지 못했습니다', 'error');
    })
    .finally(() => { viewpointControlLoading = null; });
}

/** 구도 / 시점 제어의 [즉시 생성](사용자 지시 2026-10-17) - 지금 프롬프트 뒤에 그 글을 붙여 **한 장만** 생성한다.
 *  씬 카드의 즉시 생성(generateSceneImmediate)처럼 정식 경로를 그대로 타되 프롬프트만 계산값으로 보낸다 -
 *  프롬프트 칸(promptEdit)에는 쓰지 않는다. 사람이 누른 것이라 생성 중이면 큐에 선다(쌓을 수 있는 자리일 때). */
async function generateViewpointInstant(suffix) {
  const add = String(suffix || '').trim();
  if (!add) return false;
  // **한 장만** 이어야 한다(Codex 리뷰 9차). 연쇄가 생길 수 있는 자리에서는 보내지 않고 까닭을 돌려준다:
  //   - Auto Gen · 자동화: 이 한 장이 끝나면 서버(또는 프론트)가 이어 받아 태그 없는 장을 계속 낸다.
  //     서버의 '특수 요청' 표식으로 막으면 조건부 네거티브 · 레퍼런스 인셋 · Storyteller Vibe 까지 꺼져 메인 생성과 달라진다.
  //   - Interactive: 공통 경로가 랜덤 구도를 굴려 프롬프트 칸을 통째로 갈아 끼운다 - 붙인 태그가 사라진다.
  //   - 프리셋 · 시퀀스 탭 · 인페인트 세션: 메인 Generate 가 따로 보내는 자리다(canQueueGenerate).
  if (getOptionChecked('auto_generate')) return 'Auto Gen 이 켜져 있으면 즉시 생성을 보내지 않습니다(한 장으로 끝나지 않는다)';
  if (automationRuntime && automationRuntime.is_running) return '자동화가 도는 중에는 즉시 생성을 보내지 않습니다';
  if (interactivePanel?.isActive?.()) return 'Interactive 에서는 즉시 생성을 쓸 수 없습니다 - 복사해서 쓰세요';
  if (!canQueueGenerate()) return '이 탭에서는 즉시 생성을 보내지 않습니다';
  // 더블클릭 · 연타가 두 장이 되지 않게 - 메인 Generate 와 같은 300ms 표를 나눠 쓴다.
  const now = performance.now();
  if (now - lastHumanGenerateAt < 300) return false;
  lastHumanGenerateAt = now;
  const base = promptEdit ? promptEdit.value.replace(/[\s,]+$/, '') : '';
  const prompt = base ? `${base}, ${add}` : add;
  const negative = negEdit ? negEdit.value : '';
  return generateWithInteractiveSnapshot({
    prompt,
    negative_prompt: negative,
    overrides: buildWebGenerationOverrides(prompt, negative),
  }, null, {queue: true});
}

/** Random 을 보내고 **내 응답이 프롬프트 칸에 들어올 때까지** 기다린다. 못 보냈거나(Prompt Fixed · 프리셋 탭 · 끊김) 안 오면 false.
 *  '랜덤을 누를 때 생성' 은 걸리지 않는다(pressed 를 싣지 않는다) - 부르는 쪽이 제 글로 따로 생성한다. */
function settleRandomWaiter(ok) {
  const waiter = randomArrivalWaiter;
  if (!waiter) return;
  randomArrivalWaiter = null;
  waiter.done(Boolean(ok));
}

function requestRandomAndWait() {
  return new Promise(resolve => {
    if (randomArrivalWaiter || !requestRandomPrompt()) { resolve(false); return; }
    // 기다리는 한도는 Random 단추의 안전 시간과 같은 갈래(이벤트 맵 연동 30초 · Auto Boost 65초)에 여유를 둔 것.
    const boostArmed = !!(lastPromptEngineeringState && lastPromptEngineeringState.ollama_auto_boost);
    const timeoutMs = boostArmed ? 70000 : (window.eventMap?.isRandomLinked?.() ? 32000 : 15000);
    const waiter = {
      id: pendingRandomRequestId,       // 이 요청의 응답만 성공으로 친다
      done: ok => { clearTimeout(timer); resolve(ok); },
    };
    const timer = setTimeout(() => { if (randomArrivalWaiter === waiter) settleRandomWaiter(false); }, timeoutMs);
    randomArrivalWaiter = waiter;
  });
}

/** 아티스트 태그 관리 창의 [이 아티스트로만 생성](사용자 지시 2026-11-11) - 지금 프롬프트에서 다른 작가를 전부 걷고 이 작가만
 *  넣은 글로 **한 장만** 생성한다. 구도 / 시점 제어의 즉시 생성(generateViewpointInstant)과 같은 길 · 같은 문턱이다 -
 *  프롬프트 칸에는 쓰지 않는다. `random` 이면 먼저 Random 을 받아(칸이 새 글로 바뀐다) 그 글로 만든다. */
/** 아티스트 태그 관리의 한 장 생성이 지금 나가면 안 되는 까닭(없으면 빈 글). Random · 글 만들기를 **기다린 뒤에도** 다시 본다 -
 *  그사이 Auto Gen · Interactive 를 켜거나 탭을 옮기면 연쇄 생성 · 작업판 프롬프트로 나간다(Codex 리뷰 2026-11-12 #3). */
function artistToolGenerateBlocked() {
  if (getOptionChecked('auto_generate')) return 'Auto Gen 이 켜져 있으면 보내지 않습니다(한 장으로 끝나지 않는다)';
  if (automationRuntime && automationRuntime.is_running) return '자동화가 도는 중에는 보내지 않습니다';
  if (interactivePanel?.isActive?.()) return 'Interactive 에서는 쓸 수 없습니다';
  if (!canQueueGenerate()) return '이 탭에서는 생성을 보내지 않습니다';
  return '';
}

/** 작가 태그 하나 - 서식은 Artist Thumbnail 과 같은 함수(모드별 표기가 셋이다). 그 탭이 아직 안 올라왔으면 NAI 꼴로. */
function artistToolToken(name, weight, withPrefix = true) {
  const w = Number.isFinite(Number(weight)) ? Number(weight) : 1;
  return artistThumbControl?.formatArtistToken?.(name, w, withPrefix)
    || (w === 1 ? `${withPrefix ? 'artist:' : ''}${name}` : `${String(Math.round(w * 100) / 100)}::${withPrefix ? 'artist:' : ''}${name} ::`);
}

/** 이 작가의 가중치만 바꾼 글(서버 `/api/artist-thumb/used-reweight`). 껍질은 모드에 맞게 여기서 만들고, 몸통(`hassai` ·
 *  `artist:x` · `@x`)은 서버가 원래 글의 것을 그대로 넣는다 - `artist:` 를 뗀 prefix 칸에 `artist:` 가 붙지 않게.
 *  `insert` 면 글에 없을 때 새 태그를 인원 수 태그 뒤에 넣는다. 돌려주는 것 {prompt, changed, inserted}. 실패는 던진다. */
async function reweightArtistText(text, name, weight, {insert = false} = {}) {
  const {wrap, one} = artistReweightShells(weight);
  const response = await fetch('/api/artist-thumb/used-reweight', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({text: String(text || ''), artist: name, wrap, one, fresh: insert ? artistToolToken(name, weight) : ''}),
  });
  const data = await response.json().catch(() => null);
  if (!response.ok || !data?.ok) {
    const code = String(data?.error || `HTTP ${response.status}`);
    if (code === 'in_group') throw new Error('괄호 묶음 (a, b:1.2) 안에 든 작가는 가중치를 바꾸지 못합니다');
    if (code === 'unparsed') throw new Error('프롬프트에서 이 작가의 자리를 짚지 못했습니다');
    if (code === 'too_long') throw new Error('프롬프트가 너무 깁니다');
    if (code === 'too_many') throw new Error('같은 작가가 너무 많이 들어 있습니다');
    throw new Error(code);
  }
  return data;
}

async function generateArtistSolo({artist, weight = 1, random = false} = {}) {
  const name = String(artist || '').trim();
  if (!name) return false;
  const blocked = artistToolGenerateBlocked;
  const early = blocked();
  if (early) return early;
  const now = performance.now();
  if (now - lastHumanGenerateAt < 300) return false;
  lastHumanGenerateAt = now;
  const stamp = now;                  // 내가 찍은 표 - 기다리는 사이 다른 생성이 표를 갈았는지 본다
  if (!random) return sendArtistSolo(name, weight, stamp, false);
  artistTagRefreshHold += 1;
  try {
    if (!(await requestRandomAndWait())) return 'Random 프롬프트를 받지 못했습니다(Prompt Fixed · 프리셋 탭이면 Random 이 잠긴다)';
    return await sendArtistSolo(name, weight, stamp, true);
  } finally {
    artistTagRefreshHold -= 1;
    artistTagWindow?.refresh?.();      // Random 뒤 한 번 - 칸을 바꿨으면 그 글로
  }
}

/** [이 아티스트로만 생성] 의 뒤쪽 - 글을 만들어 보낸다. `apply` 면 프롬프트 칸도 그 글로 바꾼다([랜덤+생성] · 사용자 지시 2026-11-13). */
async function sendArtistSolo(name, weight, stamp, apply) {
  const blocked = artistToolGenerateBlocked;
  const token = artistToolToken(name, weight);
  let prompt = '';
  try {
    const response = await fetch('/api/artist-thumb/used-solo', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({text: promptEdit ? promptEdit.value : '', token}),
    });
    const data = await response.json();
    if (!response.ok || !data?.ok) throw new Error(data?.error || `HTTP ${response.status}`);
    prompt = String(data.prompt || '');
  } catch (error) {
    return `프롬프트를 만들지 못했습니다 - ${error?.message || error}`;
  }
  if (!prompt) return false;
  const late = blocked();
  if (late) return late;
  // 기다리는 사이 사람이 다른 생성을 눌렀고 그것이 방금(300ms 안)이면 물러선다 - 표를 그냥 덮으면 두 장이 붙어 나간다(리뷰 2차 #4).
  const sendAt = performance.now();
  if (lastHumanGenerateAt !== stamp && sendAt - lastHumanGenerateAt < 300) return false;
  lastHumanGenerateAt = sendAt;       // 실제로 보내는 때 - 메인 Generate 의 연타 문턱과 나눠 쓴다
  return sendArtistToolPrompt(prompt, apply);
}

/** 아티스트 태그 관리의 한 장을 보내고, **보냈을 때만** 프롬프트 칸을 그 글로 바꾼다(`apply`) - 먼저 바꾸면 WS 가 끊겨
 *  못 보냈을 때도 칸이 바뀐다(Codex 리뷰 1차 #2). */
async function sendArtistToolPrompt(prompt, apply) {
  const negative = negEdit ? negEdit.value : '';
  const sent = await generateWithInteractiveSnapshot({
    prompt,
    negative_prompt: negative,
    overrides: buildWebGenerationOverrides(prompt, negative),
  }, null, {queue: true});
  if (!sent) return '생성을 보내지 못했습니다(연결이 끊겼거나 생성 중입니다)';
  if (apply) applyPromptText(prompt);
  return sent;
}

/** 아티스트 태그 관리의 [가중치를 업데이트하여 생성](사용자 지시 2026-11-13 · 목업 승인) - 다른 작가는 두고 이 작가의 가중치만
 *  바꾼 글로 **한 장만** 생성하고, 프롬프트 칸도 그 글로 바꾼다. `random` 이면 먼저 Random 을 받아 그 글에서 바꾼다 - 새 글에
 *  이 작가가 없으면(랜덤 글에서 왔던 작가) 인원 수 태그 뒤에 넣는다. 문턱 · 연타 표는 [이 아티스트로만 생성] 과 같다. */
async function generateArtistReweight({artist, weight = 1, random = false} = {}) {
  const name = String(artist || '').trim();
  if (!name) return false;
  const blocked = artistToolGenerateBlocked;
  const early = blocked();
  if (early) return early;
  const now = performance.now();
  if (now - lastHumanGenerateAt < 300) return false;
  lastHumanGenerateAt = now;
  const stamp = now;
  if (random) artistTagRefreshHold += 1;
  try {
    if (random && !(await requestRandomAndWait())) return 'Random 프롬프트를 받지 못했습니다(Prompt Fixed · 프리셋 탭이면 Random 이 잠긴다)';
    let result = null;
    try {
      result = await reweightArtistText(promptEdit ? promptEdit.value : '', name, weight, {insert: true});
    } catch (error) {
      return `프롬프트를 만들지 못했습니다 - ${error?.message || error}`;
    }
    const prompt = String(result?.prompt || '');
    if (!prompt) return false;
    const late = blocked();
    if (late) return late;
    const sendAt = performance.now();
    if (lastHumanGenerateAt !== stamp && sendAt - lastHumanGenerateAt < 300) return false;
    lastHumanGenerateAt = sendAt;
    return await sendArtistToolPrompt(prompt, true);
  } finally {
    if (random) artistTagRefreshHold -= 1;
    artistTagWindow?.refresh?.();      // 칸의 가중치가 바뀌었다 - 타일 숫자를 맞춘다
  }
}

/** [이 가중치로 prefix / postfix 업데이트] - PE 칸에서 이 작가의 가중치만 고친다. 생성은 하지 않는다 - 메인 칸은 이미 조립된
 *  글이라 다음 Random 부터 나간다. 쓰기는 PE 빠른 창과 같은 문(slashPeSetField)이고, 읽은 때의 프리셋 도장을 찍는다 -
 *  기다리는 사이 프리셋이 바뀌었으면 서버가 버린다(다른 프리셋에 쓰지 않는다). */
async function peReweightArtist({artist, weight = 1, sources = []} = {}) {
  const name = String(artist || '').trim();
  const fields = (sources || []).filter(v => v === 'prefix' || v === 'postfix');
  if (!name || !fields.length) return false;
  const preset = String(slashPeState().preset || '');
  // 칸 둘의 새 글을 **먼저 다 만든다** - 하나라도 못 만들면(묶음 안 등) 아무것도 쓰지 않는다. 쓰면서 만들면 prefix 만 바뀐 채
  // 실패 안내가 뜬다(Codex 리뷰 1차 #3).
  const plans = [];
  for (const field of fields) {
    const key = field === 'prefix' ? 'pre_prompt' : 'post_prompt';
    const seen = peFieldText(key);
    const result = await reweightArtistText(seen, name, weight);
    if (result?.changed) plans.push({field, key, seen, text: String(result.prompt || '')});
  }
  if (!plans.length) return `PE 에서 ${name} 을 찾지 못했습니다`;
  if (String(slashPeState().preset || '') !== preset) return '프리셋이 바뀌어 PE 를 고치지 않았습니다';
  // 기다리는 사이 그 칸을 고쳐 저장했으면 덮지 않는다 - 옛 글로 만든 결과가 방금 친 글을 지운다(Codex 리뷰 2차 #3).
  if (plans.some(plan => peFieldText(plan.key) !== plan.seen)) return '그사이 PE 가 바뀌어 고치지 않았습니다 - 다시 눌러 주세요';
  if (!ws || ws.readyState !== WebSocket.OPEN) throw new Error('WS 연결이 끊겨 있습니다');
  const changed = [];
  for (const plan of plans) {
    if (!slashPeSetField(plan.key, plan.text, preset)) {
      if (!changed.length) throw new Error('WS 연결이 끊겨 있습니다');
      return `${changed.join(' · ')} 만 바꿨습니다 - ${plan.field} 는 연결이 끊겨 못 보냈습니다`;
    }
    changed.push(plan.field);
  }
  const shown = String(Math.round(Number(weight) * 100) / 100);
  return `${changed.join(' · ')} 의 ${name} 가중치를 ${shown} 로 바꿨습니다 - 다음 Random 부터 나갑니다`;
}

// LoRA 학습 창(그림 · 캡션 준비 → 학습 서버) - 처음 열 때 불러온다.
let loraTrainPanel = null;
let loraTrainPanelLoading = null;
// 학습 창이 열려 있는 동안 History 창의 고른 그림 줄에 [학습에 추가] 가 보인다.
function syncLoraTrainSender() {
  outputSearchWindow?.setSender(loraTrainPanel?.isOpen() ? {label: '학습에 추가', run: items => loraTrainPanel.addFromHistory(items)} : null);
}
function openLoraTrainTool() {
  if (loraTrainPanel) {
    loraTrainPanel.toggle();
    return;
  }
  loadLoraTrainPanel().then(panel => panel.open()).catch(error => {
    console.error('Failed to open LoRA training panel', error);
    showToast('LoRA 학습 창을 열지 못했습니다', 'error');
  });
}
// [트레이너로 보내기 버튼 활성화] 를 켜 두었거나, 정한 적 없이 학습기에 연결돼 있으면 창을 열지 않아도 결과 화면에 단추가 있어야 한다
async function showLoraTrainSender() {
  try {
    const choice = localStorage.getItem('naia-lora-train-send');
    if (choice === '0') return;
    const response = await fetch('/api/lora-train/link', {cache: 'no-store'});      // 다른 기기에서 연 화면은 403 - 학습 창을 쓸 수 없다
    if (!response.ok) return;
    const {linked} = await response.json();
    if (choice === '1' || linked) await loadLoraTrainPanel(linked);
  } catch (error) { console.warn('LoRA training button not shown', error); }
}
window.setTimeout(showLoraTrainSender, 2500);
function loadLoraTrainPanel(paired = false) {
  if (loraTrainPanel) return Promise.resolve(loraTrainPanel);
  loraTrainPanelLoading ??= import('./js/features/loraTrainPanel.mjs?v=20261230-send')
    .then(({createLoraTrainPanel}) => {
      loraTrainPanel = createLoraTrainPanel({
        document,
        window,
        showToast: (msg, type) => showToast(msg, type),
        openUrl: openUrlInSystemBrowser,
        viewer: document.getElementById('resultViewer'),
        shownPicture: () => resultHistory?.shownPicture || null,
        paired,
        openEngine: () => { openApiPopup(); switchSetupTab('anima'); },
        pickHistory: () => { if (!outputSearchWindow) { openOutputSearch('all'); return; } outputSearchWindow.open('all'); syncLoraTrainSender(); },
        onStateChange: () => { if (moduleLauncherControl) moduleLauncherControl.updateState(); syncLoraTrainSender(); },
      });
      return loraTrainPanel;
    })
    .finally(() => { loraTrainPanelLoading = null; });
  return loraTrainPanelLoading;
}

// [자동화 / 고급 기능] > [아티스트 태그 관리](사용자 지시 2026-11-11) - 메인 프롬프트의 작가를 부른 그때 한 번 타일로 보여 준다.
let artistTagWindow = null;
let artistTagWindowLoading = null;
function openArtistTagTool() {
  if (artistTagWindow) {
    artistTagWindow.toggle();
    return;
  }
  if (artistTagWindowLoading) return;
  artistTagWindowLoading = import('./js/features/artistTagWindow.mjs?v=20261113-reweight3')
    .then(({createArtistTagWindow}) => {
      artistTagWindow = createArtistTagWindow({
        document,
        window,
        getPrompt: () => (promptEdit ? promptEdit.value : ''),
        getThumbMode: () => document.getElementById('artistThumbMode')?.value || '',
        showZoom: (target, info, anchorRect) => remoteController?.showZoomBeside?.(target, info, anchorRect),
        hideZoom: () => remoteController?.hideZoom?.(),
        soloGenerate: generateArtistSolo,
        reweightGenerate: generateArtistReweight,
        peReweight: peReweightArtist,
        getPeFields: () => ({pre: peFieldText('pre_prompt'), post: peFieldText('post_prompt')}),
        storage: (() => { try { return window.localStorage; } catch (_) { return null; } })(),
        notify: (msg, type) => showToast(msg, type),
        escHtml,
        onVisibilityChange: () => { if (moduleLauncherControl) moduleLauncherControl.updateState(); },
      });
      artistTagWindow.open();
    })
    .catch(error => {
      console.error('Failed to open artist tag window', error);
      showToast('아티스트 태그 관리를 열지 못했습니다', 'error');
    })
    .finally(() => { artistTagWindowLoading = null; });
}

// [Presets 벤치](사용자 지시 2026-11-19 · 11-20 "사이즈상 메인 UI 로") - 오른쪽 Presets 탭 + 왼쪽 프롬프트 열 덮개.
// 기반 프리셋은 이 벤치에서만 쓴다(서버가 요청마다 싣는다) - 메인 화면의 현재 프리셋 · 세션 설정은 그대로다.
// 덮개는 Assets 신 사양(syncAssetsV5Mode)과 같은 방식 - body.preset-bench-mode 가 프롬프트 · 아래 조작줄을 가린다.
let presetBenchControl = null;
let presetBenchLoading = null;
let presetBenchFailed = false;
function loadPresetBench() {
  if (presetBenchControl || presetBenchFailed) return Promise.resolve(presetBenchControl);
  if (!presetBenchLoading) {
    presetBenchLoading = import('./js/features/presetBenchWindow.mjs?v=20261123-pl13')
      .then(({createPresetBench}) => {
        presetBenchControl = createPresetBench({
          document,
          window,
          escHtml,
          bindTagAssist,
          notify: (msg, type) => showToast(msg, type),
          showZoom: (target, info, anchorRect) => remoteController?.showZoomBeside?.(target, info, anchorRect),
          hideZoom: () => remoteController?.hideZoom?.(),
          getSessionParams: presetBenchSessionParams,
          getApiMode: () => String(currentMode || modeSelect?.value || '').toUpperCase(),
          getParamChoices: () => ({model: selectChoices('pModel'), sampler: selectChoices('pSampler'), scheduler: selectChoices('pScheduler')}),
          getPresetSummaries: () => lastPromptEngineeringState?.preset_summaries || [],
          askText: (message, options) => showPromptDialog(message, options),
          leftMount: document.getElementById('pbBlocks'),
          rightMount: document.getElementById('presetBenchRoot'),
          onLeave: () => switchRightTab('result'),
          onVisibilityChange: () => { if (moduleLauncherControl) moduleLauncherControl.updateState(); },
          searchEventMap: async request => {
            if (!window.eventMap?.searchPins) throw new Error('이벤트 맵을 아직 불러오지 못했습니다.');
            await window.eventMap.searchPins(request);
          },
          getEventMapPins: () => window.eventMap?.pins?.() || [],
        });
        return presetBenchControl;
      })
      .catch(error => {
        // 다시 부르지 않는다 - 탭을 열 때마다 실패를 되풀이하지 않게.
        console.error('Failed to load preset bench', error);
        presetBenchFailed = true;
        showToast('Presets 벤치를 불러오지 못했습니다', 'error');
        return null;
      });
  }
  return presetBenchLoading;
}

// 기반 설정 판이 '세션 값' 으로 보이는 값 - 메인 Params 탭의 지금 값(NAI). 해상도는 '1024 x 1024' 꼴에서 숫자 둘.
function presetBenchSessionParams() {
  const value = id => document.getElementById(id)?.value ?? '';
  const size = String(value('pResolution')).match(/(\d+)\D+(\d+)/);
  return {
    model: value('pModel'), sampler: value('pSampler'), scheduler: value('pScheduler'),
    width: size ? Number(size[1]) : '', height: size ? Number(size[2]) : '',
    steps: value('pSteps'), cfg_scale: value('pCfgScale'), cfg_rescale: value('pCfgRescale'),
  };
}

function selectChoices(id) {
  return [...(document.getElementById(id)?.options || [])]
    .map(option => ({value: option.value, label: option.textContent.trim() || option.value}))
    .filter(option => option.value);
}

function syncPresetBenchMode(activeRightTab) {
  const rightTab = activeRightTab
    || document.querySelector('.right-tab-btn.active')?.dataset.rightTab || 'result';
  const shown = rightTab === 'presets' && !isDetachedShell;
  if (shown && !presetBenchControl && !presetBenchFailed) {
    // 처음 들어올 때만 모듈을 받는다 - 받은 뒤 그때의 탭으로 다시 맞춘다(그사이 떠났으면 덮지 않는다).
    void loadPresetBench().then(() => { if (presetBenchControl) syncPresetBenchMode(); });
  }
  const cover = shown && Boolean(presetBenchControl);
  if (cover && !document.body.classList.contains('preset-bench-mode') && window.draftMode?.isActive?.()) {
    void window.draftMode.exit({toast: 'Presets 탭을 열어 Draft 를 껐습니다'});
  }
  document.body.classList.toggle('preset-bench-mode', cover);
  presetBenchControl?.setActive(cover);
  // 덮개는 Prompt 탭 안에 있다 - 다른 탭(Params 등)을 보고 있었으면 안 보인다.
  if (cover && activePromptTab !== 'prompt') switchTab('prompt');
}

// 런처 단추 = Presets 탭 열기 / 닫기(Result 로).
function openPresetBenchTool() {
  const onPresets = document.querySelector('.right-tab-btn.active')?.dataset.rightTab === 'presets';
  switchRightTab(onPresets ? 'result' : 'presets');
}

function openDanbooruBrowserTool() {
  if (danbooruTabControl?.openBrowser) {
    danbooruTabControl.openBrowser();
    return;
  }
  danbooruTabReady.then(() => {
    if (danbooruTabControl?.openBrowser) {
      danbooruTabControl.openBrowser();
    } else {
      showToast('Danbooru browser is not ready', 'error');
    }
  });
}

const moduleLauncherReady = import('./js/features/moduleLauncher.mjs?v=20261229-webuichar')
  .then(({createModuleLauncher}) => {
    moduleLauncherControl = createModuleLauncher({
      document,
      getMode: () => currentMode || modeSelect.value || 'NAI',
      getCurrentModuleId: () => currentModuleId,
      isModulePopupOpen: () => modulePopup.classList.contains('open'),
      isWindowModuleOpen,
      isChunkOpen,
      openModule,
      openChunkPanel,
      openDanbooruBrowser: openDanbooruBrowserTool,
      openViewpointControl: openViewpointControlTool,
      isViewpointControlOpen: () => Boolean(viewpointControl && viewpointControl.isOpen()),
      openArtistTags: openArtistTagTool,
      isArtistTagsOpen: () => Boolean(artistTagWindow && artistTagWindow.isOpen()),
      openLoraTrain: openLoraTrainTool,
      isLoraTrainOpen: () => Boolean(loraTrainPanel && loraTrainPanel.isOpen()),
      openPresetBench: openPresetBenchTool,
      isPresetBenchOpen: () => document.body.classList.contains('preset-bench-mode'),
      getComfyUiWorkflowState: () => comfyuiWorkflowState,
      switchComfyUiWorkflowDefault,
      uploadComfyUiWorkflow,
      uploadComfyUiFreeWorkflow,
      selectComfyUiWorkflowMode,
      refreshComfyUiWorkflowSlots,
      getComfyUiReturnFormat: () => comfyUiReturnFormat,
      setComfyUiReturnFormat,
      openComfyUiWeb,
      setModuleParam,
      naiReferenceBlocked: () => naiModelBlocksReference(),
      naiToolUnsupported: moduleId => naiModelToolUnsupported(moduleId),
      // ANIMA 관리형 엔진이면 COMFYUI 전용 도구 대신 ANIMA 전용 도구[해상도 프리셋 · LoRA](09-27)
      isAnimaManaged: () => Boolean(animaLoraPanel?.isManaged()),
      openWebuiLora: () => webuiLoraPanel?.toggle(),
      isWebuiLoraOpen: () => Boolean(webuiLoraPanel?.isOpen()),
      openAnimaLora: () => animaLoraPanel?.toggle(),
      isAnimaLoraOpen: () => Boolean(animaLoraPanel?.isOpen()),
      openComfyuiLora: () => comfyuiLoraPanel?.toggle(),
      isComfyuiLoraOpen: () => Boolean(comfyuiLoraPanel?.isOpen()),
      // 모듈이 아닌 단축키 - Ctrl+Q = Tag Filter(Quick 단추와 같은 입구 · 다시 누르면 닫힌다, 사용자 지정 2026-09-29).
      shortcuts: {Q: () => toggleTagFilter()},
    });
    moduleLauncherControl.render();
    moduleLauncherControl.bind();
    if (pendingExtLauncherItems) {
      moduleLauncherControl.setExtensionItems(pendingExtLauncherItems.items, pendingExtLauncherItems.onClick);
      pendingExtLauncherItems = null;
    }
    // 재시작 복원: 런처는 async import 라, 적용된 도구(Character/CharRef/Vibe/Automation)의
    // module_state 가 render 이전에 도착하면 leaf 버튼이 아직 없어 배지 갱신이 no-op 으로 빠진다
    // (update* 가 btn==null 시 early-return). render 직후 캐시된 상태를 배지 갱신기로 재생해
    // leaf 클래스를 심고 updateState 로 카테고리 status 를 첫 페인트에 반영한다.
    replayLauncherModuleStates();
    moduleLauncherControl.updateState();
    refillLauncherSettingControls();   // 런처가 방금 그린 해상도 프리셋 · Hiresfix 칸을 채운다
    refreshResolutionPresetDisplay(currentMode || modeSelect?.value || 'NAI');
  })
  .catch(error => {
    console.error('Failed to initialize module launcher', error);
  });

let lastPromptEngineeringState = null;
// PE 디버그 오버레이(사용자 지시 2026-10-15 - PE 개편 3단계 · docs/PE_WINDOW_REDESIGN_2026_10_15.md §4). Result 화면 오른쪽 위의
// 읽기 전용 글 상자 - 지금 보이는 그림(#preview)의 와일드카드 전개 · 단계별 제거. PE 창의 [디버그] 로 켜고 끈다(기기별 기억).
let peDebugOverlay = null;
// 오버레이 모듈이 뜨기 전에 온 Random 기록(1차) - 버리면 그 Random 의 화면도, 나중에 그 그림에 붙는 것도 잃는다(Codex 리뷰).
// 뜨면 차례대로 다시 넣는다. 그 사이 보이는 그림이 바뀌었으면 마지막 것도 '모아 두기' 만 한다(그림이 더 나중이다).
const peDebugSnapshotBacklog = [];
function forwardPeDebugSnapshot(snapshot, runId) {
  if (peDebugOverlay) {
    peDebugOverlay.showSnapshot(snapshot, {runId});
    return;
  }
  peDebugSnapshotBacklog.push({snapshot, runId, src: document.getElementById('preview')?.getAttribute('src') || ''});
  if (peDebugSnapshotBacklog.length > 30) peDebugSnapshotBacklog.shift();
}
// 가변 프롬프트 판(사용자 요청 12-07 "뭐가 추가된건지 알 수 있게") - 모듈이 뜨기 전에 온 것은 마지막 하나만 둔다.
function showVariablePromptStrip(source, change) {
  if (variablePromptStrip) variablePromptStrip.show(source, change);
  else variablePromptStripPending = [source, change, promptEdit.value];
}
import('./js/features/variablePromptStrip.mjs?v=20261214-varnote')
  .then(({createVariablePromptStrip}) => {
    const input = document.getElementById('promptEdit');
    const host = input?.closest('.prompt-highlight-wrap');
    if (!host) return;
    variablePromptStrip = createVariablePromptStrip({document, host, input, escHtml});
    const [source, change, text] = variablePromptStripPending || [];
    if (variablePromptStripPending && text === input.value) variablePromptStrip.show(source, change);
    variablePromptStripPending = null;
  })
  .catch(error => {
    console.error('Failed to initialize variable prompt strip', error);
  });
import('./js/features/peDebugOverlay.mjs?v=20261209-pedbg10')
  .then(({createPeDebugOverlay, replayPeDebugSnapshots}) => {
    const viewerEl = document.getElementById('resultViewer');
    if (!viewerEl) return;
    peDebugOverlay = createPeDebugOverlay({
      document,
      viewer: viewerEl,
      preview: document.getElementById('preview'),
      escHtml,
      onChange: on => syncPeDebugToggles(on),
    });
    replayPeDebugSnapshots(peDebugOverlay, peDebugSnapshotBacklog.splice(0), document.getElementById('preview'));
    syncPeDebugToggles(peDebugOverlay.isOn());
  })
  .catch(error => {
    console.error('Failed to initialize PE debug overlay', error);
  });

/** PE 창의 [디버그] - 오버레이를 켜고 끈다. */
function togglePeDebugOverlay() {
  if (peDebugOverlay) peDebugOverlay.toggle();
}

/** [디버그] 단추의 눌림 표시를 오버레이 상태에 맞춘다(패널이 다시 그려지기 전에도 바로 보이게). */
function syncPeDebugToggles(on) {
  document.querySelectorAll('[data-pe-debug-toggle]').forEach(button => button.setAttribute('aria-pressed', on ? 'true' : 'false'));
}

// PE 창(사용자 지시 2026-10-15 - PE 개편 1단계 · docs/PE_WINDOW_REDESIGN_2026_10_15.md). 패널과 창에 **같은 요소**를
// 넘긴다 - 창은 품고, 패널은 그 안에 그린다(조건부 · E621 창과 같은 방식). 칸 id(modPrePrompt 등)는 그대로다 -
// 다른 화면 아홉 파일이 그 id 로 칸을 읽는다.
const promptEngineeringHost = document.createElement('div');
const promptEngineeringWindowReady = peUsesWindow
  ? import('./js/features/promptEngineeringWindow.mjs?v=20261207-auxhead1')
    .then(({createPromptEngineeringWindow}) => {
      promptEngineeringWindow = createPromptEngineeringWindow({
        document,
        window,
        host: promptEngineeringHost,
        escHtml,
        overviewGuide: MODULE_OVERVIEW_GUIDES.prompt_engineering || '',
        // 닫혀 있던 동안에는 그리지 않았다(onModuleState) - 받아 둔 상태로 먼저 그리고 서버에 한 번 더 묻는다.
        onShow: () => {
          const cached = moduleStateCache.get('prompt_engineering') || lastPromptEngineeringState;
          if (cached) renderPromptEngineering(cached);
          requestModuleState('prompt_engineering');
        },
        // 닫을 때 0.5초 대기 중인 편집과 칸의 글을 보낸다(예전 closeModule 이 하던 일). 창은 이미 닫힌 뒤라 force.
        onHide: () => {
          flushPromptEngineeringEdits({force: true});
          if (promptEngineeringPanelControl) promptEngineeringPanelControl.stopPolling();
        },
        onVisibilityChange: () => updateModuleBtnState(),
        onMove: () => relayoutPromptEngineeringPopups(),
        onAuxClose: () => closeAllPePanels(),
        onApplyRecommended: () => applyRecommendedPromptPreset(),
        onDetach: () => detachPromptEngineeringWindow(),
      });
      promptEngineeringWindow.setRecommended(peRecommendedAvailable());
    })
    .catch(error => {
      console.error('Failed to initialize prompt engineering window', error);
    })
  : Promise.resolve();
const promptEngineeringPanelReady = import('./js/features/promptEngineeringPanel.mjs?v=20261212-r1')
  .then(({createPromptEngineeringPanel}) => {
    promptEngineeringPanelControl = createPromptEngineeringPanel({
      document,
      moduleBody: peUsesWindow ? promptEngineeringHost : moduleBody,
      escHtml,
      bindTagAssist,
      // Lazily resolve the action so panel/actions module import order doesn't matter.
      setOllamaAutoBoost: (checked) => {
        if (promptEngineeringActions) promptEngineeringActions.setOllamaAutoBoost(checked);
      },
      isDebugOverlayOn: () => Boolean(peDebugOverlay && peDebugOverlay.isOn()),
      // Prefix · Postfix 를 메인 프롬프트의 하이라이터로 칠한다 - PE 색 규칙(사용자 지시 2026-10-17).
      attachPromptHighlight: (textarea, overlay) => attachPromptHighlight(textarea, overlay, {palette: 'pe'}),
    });
  })
  .catch(error => {
    console.error('Failed to initialize Prompt Engineering panel module', error);
  });
const promptEngineeringActionsReady = import('./js/features/promptEngineeringActions.mjs?v=20261212-r1')
  .then(({createPromptEngineeringActions}) => {
    promptEngineeringActions = createPromptEngineeringActions({
      document,
      getMode: () => modeSelect.value,
      showToast,
      confirmDialog: showConfirmDialog,
      flushPromptEngineeringEdits,
      flushMainPromptAndParams,
      setModuleParam,
      closePresetAddPanel: closePePresetAddPanel,
      closePresetManagePanel: closePePresetManagePanel,
      getLastPromptEngineeringState: () => lastPromptEngineeringState,
      isComfyUiAnimaMode,
      onPresetCreated: flushPendingModelForNewPreset,
      collectDanbooruSettings: () => danbooruFeedbackControl?.collect?.() || null,
    });
  })
  .catch(error => {
    console.error('Failed to initialize Prompt Engineering actions module', error);
  });

function updateModuleHeaderAction(moduleId) {
  if (modulePopupDetach) {
    const showDetachAction = Boolean(moduleId)
      && moduleId !== 'img2img'
      && !(isDetachedModule && (detachedStandalone || detachedModuleId === 'img2img'));
    modulePopupDetach.style.display = showDetachAction ? '' : 'none';
    if (showDetachAction) {
      modulePopupDetach.textContent = isDetachedModule ? '↙' : '↗';
      modulePopupDetach.title = isDetachedModule ? 'Attach to main window' : 'Open detached window';
      modulePopupDetach.setAttribute(
        'aria-label',
        isDetachedModule ? 'Attach to main window' : 'Open detached window',
      );
    }
  }
  // PE 창의 머리줄에도 같은 단추가 있다 - 모드가 바뀌면 이 함수가 불린다.
  if (promptEngineeringWindow) promptEngineeringWindow.setRecommended(peRecommendedAvailable());
  if (!modulePopupAction) return;
  if (moduleId === 'prompt_engineering' && peRecommendedAvailable()) {
    modulePopupAction.textContent = '추천 설정 적용';
    modulePopupAction.style.display = '';
    modulePopupAction.onclick = applyRecommendedPromptPreset;
    return;
  }
  modulePopupAction.style.display = 'none';
  modulePopupAction.onclick = null;
  modulePopupAction.textContent = '';
}

/** [추천 설정 적용] 을 보일 모드인가 - 추천 프리셋이 있는 모드(NAI · WEBUI · ComfyUI ANIMA). */
function peRecommendedAvailable() {
  const mode = currentMode || modeSelect.value;
  return mode === 'NAI' || mode === 'WEBUI' || isComfyUiAnimaMode();
}

function isComfyUiAnimaMode() {
  return (currentMode || modeSelect.value) === 'COMFYUI'
    && (isAnimaManagedMode() || Boolean($('flagAnima')?.classList.contains('on')));
}

function currentWebUiModelName() {
  return String(paramEls?.model?.value || '').trim();
}

function isWebUiAnimaModel(mode = currentMode || modeSelect.value || '', modelName = currentWebUiModelName()) {
  return String(mode || '').toUpperCase() === 'WEBUI'
    && String(modelName || '').toLowerCase().includes('anima');
}

function isAnimaArtistMode() {
  // Bypass 는 그래프 속 모델을 모른다 - 토글이 정한다(서버 core.anima_artist_tags 와 같은 규칙). 숨은 ANIMA 플래그
  // (Bypass 전에 고른 샘플링)는 보지 않는다.
  if (isComfyUiFreeWorkflowActive()) return bypassAnimaArtist;
  return isComfyUiAnimaMode() || isWebUiAnimaModel();
}

// [적용 상태] · 토큰 칸은 캐릭터 상태의 applied(다음 Generate 에 나갈 것)를 읽는다. Random 이 굴린 값 · 조건부
// override · 📌 고정은 캐릭터 상태를 따로 보내지 않는다 - 그때 새로 청한다(Codex 09-30 2차). 몰려 와도 한 번만.
// ⚠️ 새 브로드캐스트를 더하지 않고 **청한다** - 서버가 보내는 메시지 순서(웹 스모크 계약)를 밀지 않는다.
//    캐릭터는 NAI 전용이다.
let characterStateRefreshTimer = null;
let lastFrozenCharacterPins = null;
function scheduleCharacterStateRefresh() {
  if (!modeSelect || !modeHasCharacters(modeSelect.value)) return;
  if (characterStateRefreshTimer) clearTimeout(characterStateRefreshTimer);
  characterStateRefreshTimer = setTimeout(() => {
    characterStateRefreshTimer = null;
    requestModuleState('character');
  }, 250);
}

function requestModuleState(moduleId) {
  if (!ws || ws.readyState !== WebSocket.OPEN) return false;
  if (moduleId === 'search') {
    ws.send(JSON.stringify({type: 'get_search_state'}));
  } else {
    ws.send(JSON.stringify({type: 'get_module_state', module_id: moduleId}));
  }
  return true;
}

function scheduleInitialStateRefresh(delayMs = 5000) {
  if (initialStateRefreshTimer) clearTimeout(initialStateRefreshTimer);
  initialStateRefreshTimer = setTimeout(() => {
    initialStateRefreshTimer = null;
    if (awaitingMyRandom || pendingRandomRequestId) {
      scheduleInitialStateRefresh(1000);
      return;
    }
    if (!ws || ws.readyState !== WebSocket.OPEN) return;
    ws.send(JSON.stringify({type: 'get_search_state'}));
    // 재연결 시 좌측 패널을 현재 적용 프롬프트로 강제 재동기(FIX-B/RC-2) — session 메시지가 누락/레이스
    // 돼도 복구 보장. 백엔드가 prompt_sync{force:true} 로 응답한다.
    ws.send(JSON.stringify({type: 'get_prompt'}));
    // 끊겼다 다시 붙었다 - 들고 있던 프리셋 이름은 끊긴 동안 낡았을 수 있다(다른 창이 바꿨다 · 재조회가 끊긴 채
    // 소진됐다). 이름을 다시 받을 때까지 표식을 비운다. 처음 붙을 때는 들고 있는 것이 없어 아무 일도 없다.
    if (_presetStampStale || moduleStateCache.get('prompt_engineering') || lastPromptEngineeringState) {
      refreshPresetStamp();
    }
    ws.send(JSON.stringify({type: 'get_module_state', module_id: 'event_stream'}));
    ws.send(JSON.stringify({type: 'get_module_state', module_id: 'storyteller'}));
    ws.send(JSON.stringify({type: 'get_module_state', module_id: 'webui_hiresfix_assist'}));
  }, Math.max(250, Number(delayMs) || 5000));
}

function scheduleInitialHistoryRefresh(delayMs = 5000) {
  if (initialHistoryRefreshTimer) clearTimeout(initialHistoryRefreshTimer);
  initialHistoryRefreshTimer = setTimeout(() => {
    initialHistoryRefreshTimer = null;
    if (awaitingMyRandom || pendingRandomRequestId) {
      scheduleInitialHistoryRefresh(1000);
      return;
    }
    if (resultHistory) resultHistory.prepareInitialHistory();
  }, Math.max(250, Number(delayMs) || 5000));
}

// NAID3(V3)는 Character / Character Reference / Vibe Transfer 가 V4 계열과 다른 사양이라
// 일시 차단한다(사용자 요청). pModel 값은 짧은 코드(NAID3 / NAID4.5F ...)이고 백엔드도
// `"NAID3" in model`(headless_remote_state_service)로 V3 를 판정하므로 동일 기준으로
// NAID3 일 때만 차단한다. NAID4.x/4.5 는 정상 허용. 모델 미확정(빈 값)이면 차단 안 함.
function naiModelBlocksReference() {
  if ((currentMode || modeSelect.value) !== 'NAI') return false;
  const sel = document.getElementById('pModel');
  const model = sel ? String(sel.value || '').trim().toUpperCase() : '';
  if (!model) return false;
  const metadata = naiModelMetaByKey.get(model);
  if (metadata?.capabilities && metadata.capabilities.v4_payload === false) return true;
  return model.includes('NAID3');
}

// 모델별 **도구 능력**. `naiModelBlocksReference()` 와 다른 질문이다 —
// 그쪽은 V3 처럼 사양이 통째로 다른 세대를 셋(Character/CR/VT) 다 막고,
// 이쪽은 계약의 능력 플래그(`capabilities.character_reference` / `.vibe`)를
// 도구 하나씩 본다.
//
// ⚠️ 셋을 한 덩어리로 묶으면 안 된다. V5 는 VT 는 못 쓰지만 **Character · CR 은
//    쓴다**(CR 은 2026-11-19 부터)(V5 도 `v4_prompt` 를 그대로 쓴다 — core/nai_model_contract.py).
//    기존 공용 게이트를 넓혔다가는 V5 에서 멀쩡한 캐릭터 프롬프트 모듈이 잠긴다.
// ⚠️ 모델을 모르거나(커스텀·미확정) 플래그가 없으면 **막지 않는다**. 모르는 것을
//    막으면 사용자가 등록한 모델이 조용히 잠긴다.
const NAI_TOOL_CAPABILITY_KEY = {
  character_reference: 'character_reference',
  vibe_transfer: 'vibe',
};
const NAI_TOOL_LABELS = {
  character_reference: 'Character Reference',
  vibe_transfer: 'Vibe Transfer',
};

function naiModelToolUnsupported(moduleId) {
  const capKey = NAI_TOOL_CAPABILITY_KEY[moduleId];
  if (!capKey) return false;
  if ((currentMode || modeSelect.value) !== 'NAI') return false;
  const sel = document.getElementById('pModel');
  const model = sel ? String(sel.value || '').trim().toUpperCase() : '';
  if (!model) return false;
  const capabilities = naiModelMetaByKey.get(model)?.capabilities;
  if (!capabilities) return false;
  return capabilities[capKey] === false;
}

// 모델이 바뀐 직후 CR/VT 화면 상태를 맞춘다. **두 갈래로 나눠 둔 이유**:
// 닫기는 프런트 혼자 아는 일이라 즉시 하면 되지만, 배지는 백엔드가 프레임을 끈
// 뒤라야 뜻이 있다. 한 함수로 묶어 모델 변경 분기에서 부르면 `ws.send` 보다 앞서
// 돌아 옛 모델의 답을 캐시에 앉힌다(실측 2026-09-19).
function naiCloseUnsupportedTool() {
  // ⚠️ 이름을 **먼저** 집는다. closeModule() 이 currentModuleId 를 비우므로
  //    닫은 뒤에 읽으면 토스트에 빈 이름이 나간다.
  const openTool = naiModelToolUnsupported(currentModuleId) ? currentModuleId : '';
  if (!openTool || !modulePopup.classList.contains('open')) return;
  closeModule();
  showToast(`${NAI_TOOL_LABELS[openTool] || openTool}는 이 모델에서 지원하지 않아 해제했습니다`, 'info');
}

// ⚠️ 못 쓰는 쪽만 청하면 **반대 방향이 낡는다.** V5 -> V4.5 로 내려오면 CR/VT 가
//    다시 쓸 수 있게 되는데, 그때 청하지 않으면 배지와 패널이 V5 시절의 답
//    (is_naid45=false)을 그대로 들고 있다(실측 2026-09-19). 양쪽 다 청한다 -
//    module_state 두 번이라 비용도 없다.
function naiRefreshReferenceToolBadges() {
  Object.keys(NAI_TOOL_CAPABILITY_KEY).forEach(requestModuleState);
}

// 투명 배경(Transparent BG) - 사용자 지정 2026-08-29.
//
// 알약은 **NAI V5 일 때만** 보이고, 실제 태그는 생성 때 **V5 + t2i** 에서만 실린다
// (백엔드 `core/nai_transparent_background.py` 가 그 목이다). 프론트는 스위치만 든다 -
// 프롬프트 창의 글은 안 건드린다(끄면 자국이 남지 않아야 한다).
const TRANSPARENT_BG_GUIDE = [
  'V5 t2i 생성에서 프롬프트 끝에 "transparent background" 를 더해 보냅니다.',
  '프롬프트 창의 글은 바뀌지 않으며, i2i·인페인트에는 실리지 않습니다.',
  '',
  '잘 안 되면: indoors / outdoors / location 및 ~ background,',
  'depth of field 등 배경 관련 프롬프트를 지우고 "has alpha" 를 추가하세요.',
].join('\n');
let transparentBgEnabled = false;

// 지금 고른 모델이 V5 계열인가.
// 판정의 SSOT 는 백엔드 모델 계약이 보낸 `payload_profile` 이다 - 여기서 모델
// 이름 문자열을 따로 뒤지면 **사용자가 등록한 V5 커스텀 모델**이 빠진다.
function naiModelIsV5() {
  if ((currentMode || modeSelect.value) !== 'NAI') return false;
  const sel = document.getElementById('pModel');
  const model = sel ? String(sel.value || '').trim().toUpperCase() : '';
  if (!model) return false;
  return String(naiModelMetaByKey.get(model)?.payload_profile || '') === 'v5';
}

// ── 모델이 받지 않는 것을 화면에서 잠근다(V5 Full Medium · 사용자 지정 2026-10-09) ──
// Medium 은 steps · sampler · cfg_rescale 을 서버가 고정하고(14 / Euler A / 0), scheduler 와
// 네거티브는 보내도 그림이 같다(라이브 실측, 같은 시드 픽셀 대조). 바꿔도 소용없는 칸을 열어
// 두면 "안 먹는다" 가 되므로 고정값을 보여 주며 잠그고, Negative 탭 단추를 끈다.
//
// 무엇을 잠글지는 **백엔드 모델 계약이 정한다**(`fixed_params` · `capabilities.negative_prompt`).
// 여기서 모델 이름을 뒤지지 않는다 - 그러면 표가 둘이 된다.
// ⚠️ 서버에 저장된 값은 그대로다(steps 28 등). 칸에는 고정값만 **비춘다** - 다른 모델로
//    돌아가면 서버 값으로 되돌린다. 실제로 나갈 값은 백엔드가 나가는 자리에서 맞춘다.
const NAI_FIXED_PARAM_TITLE = '이 모델은 이 값을 서버에서 고정합니다';
const NAI_FIXED_FIELD_KEYS = ['steps', 'cfg_rescale', 'sampler', 'scheduler'];
const NAI_FIXED_SELECT_KEYS = new Set(['sampler', 'scheduler']);
// 서버가 마지막으로 보낸 값. 잠금이 풀릴 때 칸을 여기로 되돌린다(`updateParams` 가 채운다).
const naiServerParamValues = {};

function naiSelectedModelMeta() {
  if ((currentMode || modeSelect.value) !== 'NAI') return null;
  const sel = document.getElementById('pModel');
  const model = sel ? String(sel.value || '').trim().toUpperCase() : '';
  return model ? (naiModelMetaByKey.get(model) || null) : null;
}

function naiModelFixedParams() {
  const fixed = naiSelectedModelMeta()?.fixed_params;
  return fixed && typeof fixed === 'object' && Object.keys(fixed).length ? fixed : null;
}

// ⚠️ 플래그가 없으면(커스텀 · 미확정 모델) **끄지 않는다** - 모르는 것을 막지 않는다.
function naiModelIgnoresNegative() {
  return naiSelectedModelMeta()?.capabilities?.negative_prompt === false;
}

function applyNaiFixedParamLock() {
  const fixed = naiModelFixedParams();
  const inNai = (currentMode || modeSelect.value) === 'NAI';
  let selectsTouched = false;
  NAI_FIXED_FIELD_KEYS.forEach(key => {
    const el = paramEls[key];
    if (!el) return;
    const lock = !!fixed && key in fixed;
    // ⚠️ 표식을 단 것만 푼다. 같은 칸을 ComfyUI Bypass 잠금도 쓴다(`applyComfyUiFreeParamLock`) -
    //    표식 없이 `disabled = false` 를 하면 남의 잠금을 연다.
    const wasLocked = el.dataset.naiFixedLock === '1';
    if (lock) {
      el.value = String(fixed[key]);
      el.disabled = true;
      el.title = NAI_FIXED_PARAM_TITLE;
      el.dataset.naiFixedLock = '1';
    } else if (wasLocked) {
      delete el.dataset.naiFixedLock;
      el.disabled = false;
      el.title = '';
      // 모드가 바뀌어 풀린 것이면 되돌리지 않는다 - 그 값은 NAI 것이고, 새 모드의 값은 에코가 싣는다.
      if (inNai && key in naiServerParamValues) el.value = String(naiServerParamValues[key]);
    } else {
      return;
    }
    if (NAI_FIXED_SELECT_KEYS.has(key)) {
      el.dataset.customSelectTitle = lock ? NAI_FIXED_PARAM_TITLE : '';
      selectsTouched = true;
    }
  });
  if (selectsTouched && typeof customSelectsControl?.scan === 'function') customSelectsControl.scan();
}

function refreshNaiNegativeTab() {
  const button = document.querySelector('.tab-btn[data-tab="negative"]');
  if (!button) return;
  const off = naiModelIgnoresNegative();
  button.disabled = off;
  button.title = off ? '이 모델은 네거티브 프롬프트를 받지 않습니다' : '';
  // 그 탭을 보고 있었으면 프롬프트로 돌려보낸다 - 꺼진 단추의 탭에 남으면 나갈 길이 없어 보인다.
  if (off && activePromptTab === 'negative') switchTab('prompt');
}

function refreshNaiModelLimits() {
  applyNaiFixedParamLock();
  refreshNaiNegativeTab();
}

// 캐릭터 '즉시 생성' 결과 창(지연 로드). 그 그림은 평소 생성이라 Results 에도 남는다 - 이 창은 방금 나온 한 장을
// 띄울 뿐이다. (원래 V4.5 프리뷰의 창이었다 - 그 기능은 회수했다. 사용자 지시 2026-10-11)
let naiPreviewWindow = null;
const naiPreviewWindowReady = import('./js/features/naiPreviewWindow.mjs?v=20261011-nopv45')
  .then(({createNaiPreviewWindow}) => {
    naiPreviewWindow = createNaiPreviewWindow({document, window});
  })
  .catch(error => {
    console.error('Failed to initialize the character result window', error);
  });

async function onNaiPreviewResult(message) {
  // 캐릭터 테스트 생성은 자기 잠금을 쓴다(연타 방지) - 결과가 닿았으니 푼다.
  characterPanel?.instantDone?.();
  await naiPreviewWindowReady;
  if (!naiPreviewWindow) { showToast('결과 창을 불러오지 못했습니다.', 'error'); return; }
  naiPreviewWindow.show(message);
}

// V5 여부에 따라 달라지는 화면을 **함께** 갱신한다. 토큰 줄이 빠지면 모델을 바꿔도
// 긴 이름이 남아 있다가 다음 타이핑에서야 짧아진다(사용자가 볼 때 어긋난 상태).
function refreshV5DependentChrome() {
  refreshTransparentBgPill();
  // 프리셋 전환(서버 에코)도 여기를 지난다 - REF & VIBE 와 NAI 전용 도구 칩을 같이 맞춘다.
  syncNaiReferenceToolChrome();
  // 모델 · 모드가 바뀌는 자리마다 여기를 지난다 - Medium 의 칸 잠금 · Negative 탭도 함께 맞춘다.
  refreshNaiModelLimits();
  if (tokenDisplayControl) tokenDisplayControl.updatePromptTokenEstimate();
}

function refreshTransparentBgPill() {
  const pill = document.getElementById('transparentBgPill');
  if (!pill) return;
  const visible = naiModelIsV5();
  pill.hidden = !visible;
  // 알약이 뜨면 토큰 줄을 왼쪽으로 붙이고 알약 자리를 비운다(사용자 제보 2026-08-31).
  // 알약은 absolute 라 흐름에 없어서, 가운데 정렬이면 글자가 그 밑으로 파고들어
  // 잘린다 - 캐릭터가 없을 때(한 줄일 때) 특히 그렇다.
  document.getElementById('promptTokenFooter')
    ?.classList.toggle('has-bg-pill', visible);
  if (!visible) return;
  pill.setAttribute('aria-pressed', transparentBgEnabled ? 'true' : 'false');
  const mark = document.getElementById('transparentBgMark');
  // 꺼지면 x · 켜지면 v (사용자 지정).
  if (mark) mark.textContent = transparentBgEnabled ? 'v' : 'x';
  pill.dataset.naiaGuide = TRANSPARENT_BG_GUIDE;
}

function toggleTransparentBackground() {
  transparentBgEnabled = !transparentBgEnabled;
  refreshV5DependentChrome();
  setParam('transparent_background', String(transparentBgEnabled));
}

function openModule(moduleId, options = {}) {
  // 검색은 모듈 팝업이 아니라 리모컨 창이다. Prompt 단추·우클릭·/search 가 전부 여기를 지난다.
  // 같은 층이 펼쳐져 있으면 닫는다(예전 토글 그대로), forceOpen 이면 펼치기만.
  if (moduleId === 'search') {
    searchQuickWindowReady.then(() => {
      if (searchQuickWindow) searchQuickWindow.showSearch({toggle: !options.forceOpen});
    });
    return;
  }
  // 조건부 프롬프트도 떠 있는 창이다(사용자 지정 2026-09-26). 모듈 팝업을 거치지 않으므로
  // 다른 모듈과 함께 열어 둘 수 있다. 상태는 창이 열릴 때 받는다(onShow).
  if (moduleId === 'conditional_prompt') {
    conditionalPromptWindowReady.then(() => {
      if (!conditionalPromptWindow) return;
      const wasOpen = conditionalPromptWindow.isOpen();
      conditionalPromptWindow.show({toggle: !options.forceOpen});
      // 이미 열려 있던 창을 다시 불렀으면(forceOpen) 최신 상태를 한 번 더 받는다 - 닫혀 있었으면 onShow 가 받는다.
      if (wasOpen && options.forceOpen && !options.skipStateRequest) requestModuleState('conditional_prompt');
    });
    return;
  }
  // E621 연구모듈도 떠 있는 창이다(사용자 지정 2026-10-03). 떼어 낸 브라우저 창에서는 아래 모듈 팝업으로 연다.
  if (moduleId === 'e621_event' && e621UsesWindow) {
    Promise.all([e621WindowReady, e621EventPanelReady]).then(() => {
      if (!e621Window) return;
      const wasOpen = e621Window.isOpen();
      // 떼어 낸 창을 다시 붙이면 그 창의 상태가 함께 온다 - 그대로 그리고 서버에 다시 묻지 않는다.
      const initial = options.initialState && options.initialState.module_id === moduleId ? options.initialState : null;
      if (initial) {
        moduleStateCache.set(moduleId, initial);
        renderModuleState(initial);
        if (options.guardInitialState) guardTransferredModuleState(moduleId);
      }
      e621Window.show({toggle: !options.forceOpen && !initial, requestState: !initial && !options.skipStateRequest});
      if (wasOpen && options.forceOpen && !initial && !options.skipStateRequest) requestModuleState(moduleId);
    });
    return;
  }
  // 프롬프트 엔지니어링도 떠 있는 창이다(사용자 지시 2026-10-15). 모듈 단추 · 우클릭 · /pe · 떼어 낸 창 붙이기가
  // 전부 여기를 지난다. 모듈 팝업을 거치지 않으므로 다른 모듈과 함께 열어 둘 수 있다.
  if (moduleId === 'prompt_engineering' && peUsesWindow) {
    Promise.all([promptEngineeringWindowReady, promptEngineeringPanelReady]).then(() => {
      if (!promptEngineeringWindow) return;
      const wasOpen = promptEngineeringWindow.isOpen();
      // 떼어 낸 창을 다시 붙이면 그 창의 상태가 함께 온다 - 그대로 그리고 서버에 다시 묻지 않는다.
      const initial = options.initialState && options.initialState.module_id === moduleId ? options.initialState : null;
      if (initial) {
        moduleStateCache.set(moduleId, initial);
        renderModuleState(initial);
        if (options.guardInitialState) guardTransferredModuleState(moduleId);
      }
      promptEngineeringWindow.show({toggle: !options.forceOpen && !initial, requestState: !initial && !options.skipStateRequest});
      if (wasOpen && options.forceOpen && !initial && !options.skipStateRequest) requestModuleState(moduleId);
    });
    return;
  }
  // Auto Save · Save Directory 도 떠 있는 창이다(사용자 지시 2026-11-18). 런처 · 상태 줄 칩 · 뷰어 설정 판의
  // '저장 경로' 줄 · [Save Directory Settings] 단추가 전부 여기나 패널의 open() 을 지난다. 상태는 창이 열릴 때 받는다.
  if ((moduleId === 'auto_save' || moduleId === 'save_directory') && saveUsesWindow) {
    const ready = moduleId === 'auto_save' ? autoSavePanelReady : saveDirectoryPanelReady;
    ready.then(() => {
      const target = moduleId === 'auto_save' ? autoSavePanel : saveDirectoryPanel;
      if (!target) return;
      // 떼어 낸 창을 다시 붙이면 그 창의 상태가 함께 온다 - 토글로 닫지 말고 그 상태로 연다(PE 창과 같다).
      const initial = options.initialState && options.initialState.module_id === moduleId ? options.initialState : null;
      if (initial) {
        moduleStateCache.set(moduleId, initial);
        target.setState(initial);
        if (options.guardInitialState) guardTransferredModuleState(moduleId);
      }
      target.open({
        toggle: !options.forceOpen && !initial,
        requestState: !initial && !options.skipStateRequest,
      });
      if (initial) target.render(initial);
    });
    return;
  }
  // NAI 전용 모듈 가드
  if (['character', 'character_reference', 'vibe_transfer'].includes(moduleId) && modeSelect.value !== 'NAI'
      && !(moduleId === 'character_reference' && isAnimaManagedMode())
      && !(moduleId === 'character' && modeHasCharacters(modeSelect.value))) {
    showToast('This module is only available in NAI mode', 'error');
    return;
  }
  // NAID3 에서 Character / CR / VT 차단 (다른 사양 — 일시 미지원)
  if (['character', 'character_reference', 'vibe_transfer'].includes(moduleId) && naiModelBlocksReference()) {
    showToast('NAID3에서는 Character / Character Reference / Vibe Transfer를 지원하지 않습니다 (다른 사양)', 'error');
    return;
  }
  // 모델이 못 쓰는 도구(예: V5 의 CR/VT)는 열지 않는다. 런처 회색 처리만 믿지
  // 않는다 - 여기가 목이라 퀵 패널·복원 경로도 함께 막힌다.
  if (naiModelToolUnsupported(moduleId)) {
    showToast(`${NAI_TOOL_LABELS[moduleId] || moduleId}는 이 모델에서 지원하지 않습니다`, 'error');
    return;
  }
  // 모바일 차단(사용자 지정 2026-09-03).
  //
  // ⚠️ 여기가 **목**이다. 캐릭터 모듈로 들어오는 길은 셋이다 - 런처 버튼
  //    (`moduleLauncher.launchModule`), 퀵 패널의 Manage, 메타데이터 캐릭터 적용.
  //    셋 다 이 함수를 지나므로 런처 쪽 회색 처리만 믿지 말고 여기서 한 번 더 막는다.
  if (moduleId === 'character' && isNarrowViewport()) {
    showToast('모바일에서는 캐릭터 프롬프트 모듈을 열 수 없습니다 (화면이 좁습니다)', 'error');
    return;
  }
  // CR · VT 는 모듈 팝업이 아니라 REF & VIBE 창이다(사용자 지시 2026-10-23). 위의 모드 · 모델 가드를 지난 뒤에 돌린다.
  // forceOpen 이 아니면 같은 탭으로 열려 있을 때 닫는다(런처 단추를 다시 누르는 손버릇).
  if (moduleId === 'character_reference' || moduleId === 'vibe_transfer') {
    if (currentModuleId === moduleId && modulePopup.classList.contains('open')) closeModule();
    refVibeWindowReady.then(() => {
      refVibeWindow?.show({tab: moduleId === 'vibe_transfer' ? 'vibe' : 'cr', toggle: !options.forceOpen});
    });
    return;
  }
  if (imageModulePanels && moduleId !== 'vibe_transfer') {
    imageModulePanels.closeAllVibeClusterPanels();
  }
  // Leaving (or re-clicking) any module exits refine-mode first. 창 층의 심층 검색은 모듈과 무관하다.
  if (refinePanelControl && refinePanelControl.isOpen() && !refineInWindow()) refinePanelControl.close();
  // Toggle: same module clicked again → close
  if (currentModuleId === moduleId && modulePopup.classList.contains('open')) {
    if (options.forceOpen) {
      relayoutFloatingPanels();
      updateModuleBtnState();
      updateModuleHeaderAction(moduleId);
      if (options.initialState && options.initialState.module_id === moduleId) {
        moduleStateCache.set(moduleId, options.initialState);
        renderModuleState(options.initialState);
        if (options.guardInitialState) guardTransferredModuleState(moduleId);
      }
      if (!options.skipStateRequest) {
        requestModuleState(moduleId);
      }
      return;
    }
    closeModule();
    return;
  }
  if (currentModuleId === 'img2img' && img2imgPanel) img2imgPanel.closeMaskEditor();
  if (characterPanel && moduleId !== 'character') characterPanel.hideColdPanel();
  if (currentModuleId === 'prompt_engineering') flushPromptEngineeringEdits();
  else flushPendingModuleEdit(currentModuleId);
  // chunk 는 1차 모듈과 공존 — 닫지 않고 새 anchor 로 재정렬만
  closeAuxiliaryPopups(null, { keepChunk: moduleId !== 'chunk' });
  currentModuleId = moduleId;
  refreshImg2ImgResumeDock();
  modulePopup.classList.toggle('module-popup-e621', moduleId === 'e621_event');
  modulePopup.classList.toggle('module-popup-img2img', moduleId === 'img2img');
  modulePopup.classList.toggle('module-popup-conditional', moduleId === 'conditional_prompt');
  modulePopup.classList.toggle('module-popup-character', moduleId === 'character');
  modulePopup.classList.remove('module-popup-inpaint');
  modulePopup.classList.add('open');
  relayoutFloatingPanels();
  updateModuleBtnState();
  updateModuleHeaderAction(moduleId);
  moduleBody.innerHTML = '<div style="text-align:center;color:var(--text-dim);padding:20px">Loading...</div>';
  const titles = {
    auto_save: 'Auto Save',
    save_directory: 'Save Directory',
    search: 'Prompt Search',
    prompt_engineering: 'Prompt Engineering',
    automation: 'Automation',
    character: 'NAID4 Character',
    character_reference: 'Character Reference',
    vibe_transfer: 'Vibe Transfer',
    img2img: 'Img2Img',
    conditional_prompt: '조건부 프롬프트',
    event_stream: 'Event Stream',
    wildcard: '와일드카드 관리',
    instant_wildcard: 'Instant Wildcard',
    chunk: '와일드카드 청크',
    e621_event: 'E621 연구모듈',
  };
  moduleTitle.textContent = moduleLauncherControl?.moduleTitle(moduleId) || titles[moduleId] || moduleId;
  applyModuleOverviewGuide(moduleId);
  if (moduleId === 'auto_save' && autoSavePanel) {
    autoSavePanel.renderCached();
  }
  if (options.initialState && options.initialState.module_id === moduleId) {
    moduleStateCache.set(moduleId, options.initialState);
    renderModuleState(options.initialState);
    if (options.guardInitialState) guardTransferredModuleState(moduleId);
  }
  if (!options.skipStateRequest) {
    requestModuleState(moduleId);
  }
}

function closeModule(options = {}) {
  if (isDetachedModule) {
    if (window.opener) window.close();
    return;
  }
  if (refinePanelControl && refinePanelControl.isOpen() && !refineInWindow()) refinePanelControl.close();
  if (currentModuleId === 'img2img' && img2imgPanel) img2imgPanel.closeMaskEditor();
  if (currentModuleId === 'vibe_transfer' && imageModulePanels && !options.keepVibeCluster) {
    imageModulePanels.closeAllVibeClusterPanels();
  }
  if (currentModuleId === 'character' && characterPanel) characterPanel.hideColdPanel();
  if (currentModuleId === 'prompt_engineering') flushPromptEngineeringEdits();
  else flushPendingModuleEdit(currentModuleId);
  modulePopup.classList.remove('open');
  modulePopup.classList.remove('refine-mode');
  modulePopup.classList.remove('module-popup-e621');
  modulePopup.classList.remove('module-popup-img2img');
  modulePopup.classList.remove('module-popup-conditional');
  modulePopup.classList.remove('module-popup-character');
  modulePopup.classList.remove('module-popup-inpaint');
  closeAuxiliaryPopups(null, { keepChunk: options.keepChunk !== false });
  currentModuleId = null;
  refreshImg2ImgResumeDock();
  if (chunkPanelControl) chunkPanelControl.clearTriggerInfo();
  updateModuleHeaderAction(null);
  updateModuleBtnState();
  if (chunkPanelControl) chunkPanelControl.relayout();
}

/** 모듈 팝업이 아니라 떠 있는 창으로 사는 모듈이 지금 열려 있나(단추 눌림 표시용). */
function isWindowModuleOpen(moduleId) {
  return (moduleId === 'conditional_prompt' && Boolean(conditionalPromptWindow && conditionalPromptWindow.isOpen()))
    || (moduleId === 'e621_event' && Boolean(e621Window && e621Window.isOpen()))
    || (moduleId === 'prompt_engineering' && Boolean(promptEngineeringWindow && promptEngineeringWindow.isOpen()));
}

/** PE 화면(떠 있는 창 · 떼어 낸 창에서는 모듈 팝업)이 지금 열려 있나. 칸의 글을 믿고 보낼지 · 읽을지 가른다.
 *  ⚠️ 닫힌 창의 칸도 문서에 남아 있다 - 닫혀 있는 동안은 다시 그리지 않으므로 옛 글일 수 있다. */
function isPromptEngineeringOpen() {
  return peUsesWindow
    ? Boolean(promptEngineeringWindow && promptEngineeringWindow.isOpen())
    : currentModuleId === 'prompt_engineering';
}

/** PE 창의 ↗ - 별도 브라우저 창으로 뗀다(모듈 팝업의 ↗ 와 같은 일). 밀린 편집과 칸의 글을 먼저 보내고, 칸의 글로
 *  사본을 만든 뒤 창을 닫는다(닫기가 한 번 더 보내는 것은 같은 글이다). */
// Auto Save · Save Directory 창의 ↗ - 예전 모듈 팝업의 '떼어 내기' 와 같다(대기 중인 글을 먼저 보낸다).
function detachSaveWindow(moduleId) {
  flushPendingModuleEdit(moduleId);
  const popup = openDetachedModule(moduleId);
  const target = moduleId === 'auto_save' ? autoSavePanel : saveDirectoryPanel;
  if (popup && target) target.closeWindow();
}

function detachPromptEngineeringWindow() {
  flushPromptEngineeringEdits();
  const popup = openDetachedModule('prompt_engineering');
  if (popup && promptEngineeringWindow) promptEngineeringWindow.close();
}

function closeOpenModulesForModeSwitch() {
  if (isDetachedModule) return;
  // 조건부 설정은 API 모드마다 따로다 - 창에 옛 모드의 규칙이 남아 있지 않게 닫는다
  // (예전에는 모듈 팝업이라 아래 closeModule 로 함께 닫혔다). 닫기가 대기 중인 편집을 보낸다.
  if (conditionalPromptWindow && conditionalPromptWindow.isOpen()) conditionalPromptWindow.close();
  // PE 프리셋도 API 모드마다 따로다 - 예전 모듈 팝업처럼 닫는다(닫기가 대기 중인 편집을 지금 모드에서 보낸다).
  if (promptEngineeringWindow && promptEngineeringWindow.isOpen()) promptEngineeringWindow.close();
  const hasPrimaryModule = Boolean(currentModuleId) || modulePopup.classList.contains('open');
  if (hasPrimaryModule) {
    closeModule({ keepChunk: false });
  } else {
    closeAuxiliaryPopups(null, { keepChunk: false });
    if (chunkPanelControl) chunkPanelControl.clearTriggerInfo();
    updateModuleBtnState();
  }
}

function updateModuleBtnState() {
  document.querySelectorAll('.module-btn[data-module]').forEach(btn => {
    const isChunkBtn = btn.dataset.module === 'chunk';
    btn.classList.toggle('active', isChunkBtn ? isChunkOpen() : (btn.dataset.module === currentModuleId
      || isWindowModuleOpen(btn.dataset.module)));
  });
  const pb = document.querySelector('.module-prompt-btn');
  if (pb) pb.classList.toggle('active', Boolean(searchQuickWindow && searchQuickWindow.isSearchShown()));
  // Quick 단추 = Tag Filter 층이 보이거나 필터가 걸려 있을 때(예전 팝업 규칙과 같다).
  const quickBtn = document.getElementById('tagFilterToggle');
  if (quickBtn && searchQuickWindow) {
    quickBtn.classList.toggle('active', searchQuickWindow.isTagFilterShown() || Boolean(quickFilter && quickFilter.isActive()));
  }
  if (moduleLauncherControl) moduleLauncherControl.updateState();
  // Reflect the busy overlay whenever the active module changes (the search-side
  // lock only applies while the Search module is the one on screen).
  tagSurfaceLock.syncModuleSearchLock();
}

const peE621Panel = $('peE621Panel');
const pePresetAddPanel = $('pePresetAddPanel');
const pePresetManagePanel = $('pePresetManagePanel');
const peDanbooruPanel = $('peDanbooruPanel');
const peOllamaBoostPanel = $('peOllamaBoostPanel');
const peDebugPanel = $('peDebugPanel');
// Boost v2(llama.cpp) 설정 영역 — Auto Boost Settings 팝업에서 백엔드가 llama.cpp 일 때 그린다.
let boostV2Panel = null;
const boostV2PanelReady = import('./js/features/boostV2Panel.mjs?v=20261017-auxfoot1')
  .then(({createBoostV2Panel}) => {
    boostV2Panel = createBoostV2Panel({
      document, escHtml, setModuleParam, showToast, openLlmSetup: () => window.openAiModelSetup(),
    });
  })
  .catch(error => {
    console.error('Failed to initialize Boost v2 panel module', error);
  });
const promptEngineeringPopupRenderersReady = import('./js/features/promptEngineeringPopupRenderers.mjs?v=20261216-testing')
  .then(({createPromptEngineeringPopupRenderers}) => {
    promptEngineeringPopupRenderers = createPromptEngineeringPopupRenderers({
      renderBoostV2: (host, m) => { if (boostV2Panel) boostV2Panel.render(host, m); },
      renderDanbooruPanel: (body, settings) => {
        if (!danbooruFeedbackControl?.render) return false;
        danbooruFeedbackControl.render(body, settings);
        return true;
      },
      document,
      requestAnimationFrame: window.requestAnimationFrame.bind(window),
      escHtml,
      createPromptPreset,
      renamePromptPreset,
      // Manage Preset [썸네일 편집](사용자 지시 2026-10-23) - 지금 프리셋의 썸네일.
      presetThumbnailAction,
      presetThumbnailTarget,
      showToast,
      // Manage Preset 의 Prefix · Postfix 색칠 · 붙는 일괄 생성 창(사용자 지시 2026-12-02).
      attachPromptHighlight: (textarea, overlay) => attachPromptHighlight(textarea, overlay, {palette: 'pe'}),
      loadDraggablePanel: () => import('./js/features/draggablePanel.mjs?v=20260926-childalign')
        .then(module => module.createDraggablePanel),
      // 카드 우클릭 [삭제] - Delete Current 와 같은 서버 동작(preset_delete)을 이름으로. 되돌릴 수 없어 먼저 묻는다.
      deletePreset: async (name, {mode = '', isStale = null} = {}) => {
        const target = String(name || '');
        if (!target || target === 'default' || target.startsWith('*')) return false;
        if (!await showConfirmDialog(`프리셋 "${target}" 을(를) 삭제할까요? 되돌릴 수 없습니다.`)) return false;
        // 확인 창이 떠 있는 동안 모드가 바뀌었다 - 서버는 지금 모드로 지우므로 다른 모드의 같은 이름이 지워진다.
        if (typeof isStale === 'function' && isStale()) {
          showToast('모드가 바뀌어 삭제하지 않았습니다. 다시 고르세요.', 'error');
          return false;
        }
        // 확인한 모드를 싣는다 - 이 화면이 모드 전환을 받기 전에 보내도 서버가 지금 모드와 대조해 거절한다.
        if (mode) return setModuleParam('prompt_engineering', 'preset_delete_in_mode', JSON.stringify({name: target, mode})) !== false;
        return setModuleParam('prompt_engineering', 'preset_delete', target) !== false;
      },
      applyPromptPreset: onPromptPresetChange,
      addRandomizedPreset: addRandomizedPromptPreset,
      removeRandomizedPreset: removeRandomizedPromptPreset,
      switchRandomizedPreset: switchRandomizedPromptPreset,
      clearRandomizedPresets: clearRandomizedPromptPresets,
      setRandomizedWildcard: setRandomizedPromptWildcard,
      bindTagAssist,
      bindDanbooruFeedback,
      saveCategoryFilter: savePromptEngineeringCategoryFilter,
      // 사전 chip 호버 시 autocomplete 와 동일한 태그 설명 툴팁 재사용.
      bindTagHoverInfo: (root, selector) => {
        if (tagAssist && typeof tagAssist.bindTagChipInfoHover === 'function') {
          tagAssist.bindTagChipInfoHover(root, selector);
        }
      },
      panels: {
        e621: peE621Panel,
        presetAdd: pePresetAddPanel,
        presetManage: pePresetManagePanel,
        danbooru: peDanbooruPanel,
        ollamaBoost: peOllamaBoostPanel,
        debug: peDebugPanel,
      },
    });
  })
  .catch(error => {
    console.error('Failed to initialize Prompt Engineering popup renderers module', error);
  });
const promptEngineeringPopupsReady = import('./js/features/promptEngineeringPopups.mjs?v=20261015-peaux1')
  .then(({createPromptEngineeringPopups}) => {
    promptEngineeringPopups = createPromptEngineeringPopups({
      getWs: () => ws,
      WebSocket,
      modulePopup,
      panels: {
        e621: peE621Panel,
        presetAdd: pePresetAddPanel,
        presetManage: pePresetManagePanel,
        danbooru: peDanbooruPanel,
        ollamaBoost: peOllamaBoostPanel,
        debug: peDebugPanel,
      },
      // 떼어 낸 창(모듈 팝업)에서만 붙는 팝업이다 - PE 창이 있으면 떠 있는 창으로 연다(openPeAuxWindow).
      positionFloatingPanel: panel => { if (!peAuxInWindow(panel)) positionFloatingPanel(panel, peAuxAnchor()); },
      openWindow: (key, panel) => openPeAuxWindow(key, panel),
      closeWindow: key => { if (promptEngineeringWindow) promptEngineeringWindow.closeAux(key); },
      relayoutFloatingPanels,
      closeAuxiliaryPopups,
      refreshDebug: refreshPromptEngineeringDebug,
      getLastState: () => lastPromptEngineeringState,
      renderers: {
        presetAdd: renderPePresetAddPanel,
        presetManage: renderPePresetManagePanel,
        e621: renderPeE621Panel,
        danbooru: renderPeDanbooruPanel,
        ollamaBoost: renderPeOllamaBoostPanel,
        debug: renderPeDebugPanel,
      },
    });
  })
  .catch(error => {
    console.error('Failed to initialize Prompt Engineering popups module', error);
  });

function closeAllPePanels() {
  if (promptEngineeringPopups) promptEngineeringPopups.closeAll();
}

function closeAuxiliaryPopups(exceptPanel = null, options = {}) {
  // chunk 는 prompt-engineering 등 1차 모듈 popup 과 동시에 사용하도록 설계됨.
  // 명시적으로 닫지 않는 한 살아남게 유지하고 새 anchor 로 재정렬만 한다.
  if (exceptPanel !== chunkPanel && isChunkOpen()) {
    if (options.keepChunk) {
      if (chunkPanelControl) chunkPanelControl.relayout();
    } else {
      closeChunkPanel();
    }
  }
  if (exceptPanel !== pePresetAddPanel && promptEngineeringPopups?.isOpen('presetAdd')) closePePresetAddPanel();
  if (exceptPanel !== pePresetManagePanel && promptEngineeringPopups?.isOpen('presetManage')) closePePresetManagePanel();
  if (exceptPanel !== peE621Panel && promptEngineeringPopups?.isOpen('e621')) closePeE621Panel();
  if (exceptPanel !== peDanbooruPanel && promptEngineeringPopups?.isOpen('danbooru')) closePeDanbooruPanel();
  if (exceptPanel !== peOllamaBoostPanel && promptEngineeringPopups?.isOpen('ollamaBoost')) closePeOllamaBoostPanel();
  if (exceptPanel !== peDebugPanel && promptEngineeringPopups?.isOpen('debug')) closePeDebugPanel();
  const resolutionPanel = document.getElementById('resolutionManagerPanel');
  if (exceptPanel !== resolutionPanel && resolutionManagerPanel?.isOpen()) closeResolutionManager();
  const naiModelPanel = document.getElementById('naiModelManagerPanel');
  if (exceptPanel !== naiModelPanel && naiModelManagerPanel?.isOpen()) closeNaiModelManager();
  const wildcardEditorPanel = document.getElementById('wildcardEditorPopup');
  if (exceptPanel !== wildcardEditorPanel && wildcardManagerPanel?.isEditorOpen()) wildcardManagerPanel.closeEditor();

  const tagFilterPopup = document.getElementById('tagFilterPopup');
  if (exceptPanel !== tagFilterPopup && tagFilterPopup?.classList.contains('open')) {
    closeTagFilter();
  }
}

function openResolutionManager() {
  const panel = document.getElementById('resolutionManagerPanel');
  closeAuxiliaryPopups(panel);
  if (resolutionManagerPanel) resolutionManagerPanel.open();
}

function closeResolutionManager() {
  if (resolutionManagerPanel) resolutionManagerPanel.close();
}

function openNaiModelManager() {
  if ((currentMode || modeSelect?.value || '').toUpperCase() !== 'NAI') {
    showToast('NAI 모드에서만 사용자 모델을 관리할 수 있습니다.', 'info');
    return;
  }
  const panel = document.getElementById('naiModelManagerPanel');
  closeAuxiliaryPopups(panel);
  if (naiModelManagerPanel) naiModelManagerPanel.open();
}

function closeNaiModelManager() {
  if (naiModelManagerPanel) naiModelManagerPanel.close();
}

/** ANIMA Model 줄 [Manage] 를 관리형 ANIMA 일 때만 보인다 — 아니게 되면 열린 창도 닫는다 */
function syncAnimaModelManageButton() {
  const btn = document.getElementById('animaModelManageBtn');
  if (!btn) return;
  const on = !!animaLoraPanel?.isManaged?.();
  btn.hidden = !on;
  if (!on && animaModelManage?.isOpen()) animaModelManage.close();
}

function openAnimaModelManage(event) {
  if (!animaModelManage || !animaLoraPanel?.isManaged?.()) return;
  if (!animaModelManage.isOpen()) closeAuxiliaryPopups(null);
  animaModelManage.open(event?.currentTarget || document.getElementById('animaModelManageBtn'));
}

// ---- 샘플러 칸 ------------------------------------------------------------
//
// 관리형 ANIMA 도 샘플러 · 스케줄러를 고른다(사용자 지정 2026-10-01 핫픽스). 예전에는 SPD 가 Euler 전용이라 Euler 밖으로
// 바꿀 때 확인 창으로 물었다 - 11-05 부터 SPD 를 쓰지 않으므로(Spectrum 만, core/anima_engine/profile.py) 조건 없이 바꾼다.

/** PARAMS 의 Sampler 칸 · /sampler 가 부른다. */
function onSamplerSelectChange(value, {announce = ''} = {}) {
  const next = String(value || '');
  setParam('sampler', next);
  if (announce) showToast(`${announce} ${next}`, 'success');
  return true;
}

// ---- 모델 변경 시 프리셋 보호 ----------------------------------------------
//
// 파라미터를 바꾸면 선택된 프리셋에 **즉시 반영된다**(A안). 모델은 그 중에서도
// 프리셋의 성격을 통째로 바꾸는 값이라, 바꾸기 전에 한 번 묻는다(사용자 지시
// 2026-08-21): 이 프리셋을 그대로 고칠지, 아니면 복제해서 새 프리셋에 적용할지.
let lastBackendModel = '';
let modelRevertInFlight = false;
// '복제' 를 고르면 새 프리셋이 만들어진 **뒤에** 이 모델을 적용한다.
let pendingModelForNewPreset = '';

function currentPresetNameForModelGuard() {
  const select = document.getElementById('modPreset');
  const name = select ? String(select.value || '') : '';
  // 실제 프리셋일 때만 묻는다 - 미선택은 고칠 대상이 없고, 랜덤 칸은 '복제' 할 것이 아니다
  // (더한 랜덤 칸은 묻지 않고 그 칸이 기억하는 모델을 바로 고친다 - 서버의 파라미터 반영이 맡는다).
  // `*snapshot` 도 묻지 않는다 - 임시 작업본이라 '복제' 할 것이 아니고, 모델 변경은 그 작업본에 바로 실린다.
  if (!name || isRandomizedPresetName(name) || isSnapshotPresetName(name) || name === '(프리셋 없음)') return '';
  return name;
}

function revertModelSelect() {
  const select = paramEls.model;
  if (!select || !lastBackendModel) return;
  // change 를 다시 쏴야 커스텀 셀렉트의 접힌 라벨이 따라온다. 그 이벤트가 이
  // 핸들러를 또 부르므로 재진입 가드를 둔다.
  modelRevertInFlight = true;
  try {
    select.value = lastBackendModel;
    select.dispatchEvent(new Event('change', { bubbles: true }));
  } finally {
    modelRevertInFlight = false;
  }
}

async function onModelSelectChange(value) {
  if (modelRevertInFlight) return;
  // 모델이 V5 를 벗어나면 캔버스 자체가 성립하지 않는다 - 세션을 닫기 전에는 막는다.
  if (virtualCharacterSession()) {
    showToast('인페인트 세션 중에는 모델을 바꿀 수 없습니다 (세션 닫기 후 변경)', 'error');
    const back = String(lastBackendModel || '');
    if (paramEls?.model && back) paramEls.model.value = back;
    return;
  }
  const mode = currentMode || modeSelect?.value || '';
  const preset = currentPresetNameForModelGuard();
  if (mode !== 'NAI' || !preset || String(value) === lastBackendModel) {
    setParam('model', value);
    return;
  }
  const picked = await showConfirmDialog(
    `현재 프리셋 "${preset}" 의 모델이 ${value} 로 바뀝니다. 어떻게 할까요?`,
    {
      title: '프리셋 모델 변경',
      choices: [
        { key: 'keep', label: '프리셋을 유지한채로 모델 변경' },
        { key: 'duplicate', label: '현재 프리셋을 복제' },
      ],
    });
  if (picked === 'keep') {
    setParam('model', value);
    return;
  }
  if (picked === 'duplicate') {
    // ⚠️ 모델을 **지금 보내면 안 된다.** 보내는 순간 원본 프리셋이 고쳐진다.
    // 새 프리셋이 만들어져 현재 프리셋이 된 다음에 보낸다(createPreset 참조).
    pendingModelForNewPreset = String(value);
    revertModelSelect();
    openPePresetAddPanel();
    return;
  }
  revertModelSelect();                 // 취소
}

/** 프리셋 복제가 끝난 직후 호출된다. 보류해 둔 모델 변경을 **새 프리셋에** 적용한다. */
function flushPendingModelForNewPreset() {
  if (!pendingModelForNewPreset) return;
  const value = pendingModelForNewPreset;
  pendingModelForNewPreset = '';
  setParam('model', value);
}

function cancelPendingModelForNewPreset() {
  pendingModelForNewPreset = '';
}

function openPePresetAddPanel() {
  if (promptEngineeringPopups) promptEngineeringPopups.openPresetAdd();
}

function closePePresetAddPanel() {
  // 복제를 하려다 팝업을 그냥 닫으면 보류해 둔 모델 변경도 버린다. 안 버리면
  // 나중에 아무 프리셋이나 만들 때 엉뚱한 모델이 딸려 들어간다.
  // (만들기로 끝난 경우엔 createPreset 이 이미 비워 놓고 여기로 온다.)
  cancelPendingModelForNewPreset();
  if (promptEngineeringPopups) promptEngineeringPopups.closePresetAdd();
}

function openPePresetManagePanel() {
  if (promptEngineeringPopups) promptEngineeringPopups.openPresetManage();
}

function closePePresetManagePanel() {
  if (promptEngineeringPopups) promptEngineeringPopups.closePresetManage();
}

function openPeE621Panel() {
  if (promptEngineeringPopups) promptEngineeringPopups.openE621();
}

function closePeE621Panel() {
  if (promptEngineeringPopups) promptEngineeringPopups.closeE621();
}

function openPeDanbooruPanel() {
  if (promptEngineeringPopups) promptEngineeringPopups.openDanbooru();
}

function closePeDanbooruPanel() {
  if (promptEngineeringPopups) promptEngineeringPopups.closeDanbooru();
}

function openPeOllamaBoostPanel() {
  if (promptEngineeringPopups) promptEngineeringPopups.openOllamaBoost();
}

function closePeOllamaBoostPanel() {
  if (promptEngineeringPopups) promptEngineeringPopups.closeOllamaBoost();
}

function openPeDebugPanel() {
  if (promptEngineeringPopups) promptEngineeringPopups.openDebug();
}

function closePeDebugPanel() {
  if (promptEngineeringPopups) promptEngineeringPopups.closeDebug();
}

function syncPromptEngineeringPopups() {
  if (promptEngineeringPopups) promptEngineeringPopups.sync(lastPromptEngineeringState);
}

/** 고른 모델을 서버가 모른다 - 생성이 막혔다. 사용자가 **다시 고르면 풀리는** 실패라,
 *  말만 하지 말고 고칠 자리까지 데려간다(사용자 지정 2026-08-25):
 *  PARAMS 탭을 열고 -> 무엇을 해야 하는지 알리고 -> 모델 드롭다운을 펼친다.
 *
 *  ⚠️ 드롭다운은 탭이 실제로 그려진 **다음 프레임**에 편다. 숨은 칸을 기준으로 위치를
 *     잡으면 화면 밖에 뜬다.
 */
function guideModelReselect() {
  // 모바일은 서랍이 닫혀 있을 수 있다 - 탭만 바꾸면 아무것도 안 보인다.
  // 데스크톱에서는 `toggle()` 이 스스로 물러난다(promptDrawer 의 mediaQuery 가드).
  const drawerEl = document.getElementById('promptDrawer');
  if (promptDrawerControl && drawerEl && !drawerEl.classList.contains('open')) {
    promptDrawerControl.toggle();
  }
  switchTab('params');
  const select = paramEls?.model;
  if (!select) return;
  requestAnimationFrame(() => {
    select.scrollIntoView({block: 'center', behavior: 'smooth'});
    if (typeof customSelectsControl?.openFor === 'function') {
      if (customSelectsControl.openFor(select)) return;
    }
    // 커스텀 드롭다운이 아직 안 붙었으면(스캔 전) 원본에 초점만 준다.
    select.focus?.();
  });
}

function onModuleState(m) {
  if (seamObserver) seamObserver.watch('module_state', m && m.module_id);
  if (isModuleStateGuarded(m.module_id)) return;
  if (m.module_id === 'img2img' && isStaleImg2ImgState(m)) return;
  if (m.module_id === 'prompt_engineering') {
    _presetStampStale = false;      // 새 프리셋 이름이 왔다
    // Draft 의 저장 확인은 **서버가 보낸 그대로**의 글로 한다 - 아래 reconcileIncoming 이 '더 새 로컬 글' 로 바꾼 뒤의
    // 값으로 확인하면 아직 서버에 없는 글을 저장됐다고 본다(Codex 리뷰 2026-11-12 3차 #1).
    try { window.draftMode?.notePeServer?.({pre_prompt: m.pre_prompt, post_prompt: m.post_prompt}); } catch (_) {}
    // 보냈지만 아직 답이 안 온 **더 새** PE 글이 있으면 그것을 지킨다 - 앞서 보낸 글의 답이 먼저 와서
    // 방금 보낸 글을 되돌리지 않게(`peFieldHub.reconcileIncoming`).
    m = peFieldHub?.reconcileIncoming(m) || m;
  }
  if (m.module_id) moduleStateCache.set(m.module_id, m);
  // 인페인트 세션이 열리고 닫히면 [Inpaint] 단추의 할 일(열기/닫기)이 바뀐다 - 다시 잰다.
  if (m.module_id === 'img2img') updateNaiDirectorButton();
  // 캐릭터 · PE 칸이 화면 밖에서 바뀌어도(다른 창 · 씬 불러오기 · 서버) bypass 체크박스가 따라간다 - input 만 보면 남는다
  if (m.module_id === 'character' || m.module_id === 'prompt_engineering' || m.module_id === 'img2img') syncRefBypassVisibility();
  // Update status badges regardless of panel open state
  if (m.module_id === 'automation') updateAutoBadge(m);
  else if (m.module_id === 'auto_save' && autoSavePanel) autoSavePanel.setState(m);
  // Sequence 런 상태 - Auto Gen 이 다음 라운드로 넘어가면 그 그룹이 '방금 생성' 칸에 뜬다(사용자 2026-10-18).
  else if (m.module_id === 'sequence_run') sequencePresetControl?.onRunState?.(m);
  else if (m.module_id === 'character') {
    updateCharBadge(m);
    // 결과 화면 위 빠른 캐릭터 패널. 팝업이 열려 있든 말든 상태는 늘 최신이어야
    // 한다 - 팝업에서 슬롯을 고치면 이쪽도 따라 바뀐다(같은 상태를 본다).
    // ⚠️ 가상 캐릭터가 떠 있는 동안에는 메인 상태로 덮지 않는다 - 덮으면 화면이
    //    세션 것과 메인 것 사이를 오간다.
    if (!virtualCharacterSession()) renderCharacterQuickPanel();
    // 퀵 패널이 다시 그려지면 높이가 달라진다 - 인셋 배지를 그 아래로 다시 앉힌다.
    watchQuickPanelForInsetBadge();
    positionReferenceInsetBadge();
  }
  else if (m.module_id === 'character_reference') {
    updateCharRefBadge(m);
    refVibeWindow?.render('character_reference');
    syncReferenceInsetWithCharRef(m);
    // Interactive 캐릭터 헤더의 [Reference] 배지도 이 상태를 쓴다.
    if (interactivePanel && typeof interactivePanel.refreshCharReference === 'function') {
      interactivePanel.refreshCharReference();
    }
  }
  else if (m.module_id === 'prompt_engineering') {
    // Interactive 의 베이스 프롬프트가 선행·후행을 품는다 — PE 가 바뀌면 즉시 다시 조립한다.
    if (interactivePanel && interactivePanel.isActive?.()) interactivePanel.refreshPrompt();
  }
  else if (m.module_id === 'v5_scene') {
    // Fn > V5 Scene 은 탭 페이지라 팝업 배선을 타지 않는다 - 여기서 직접 그린다.
    if (v5SceneControl) v5SceneControl.render(m);
  }
  else if (m.module_id === 'snapshot') {
    // Fn > Snapshot 은 제 창을 가진다(모듈 팝업 배선을 타지 않는다). 닫혀 있어도 상태는 받아 둔다.
    // ⚠️ 저장 창이 **먼저** 받는다 - 거기서 만든 카테고리의 `created_folder` 를 가져가야
    //    Snapshot 창의 선택이 엉뚱하게 옮겨 가지 않는다.
    if (snapshotSaveControl) snapshotSaveControl.render(m);
    if (snapshotControl) snapshotControl.render(m);
  }
  else if (m.module_id === 'memo') {
    // 창이 닫혀 있어도 목록은 받아 둔다 - 다음에 열 때 곧바로 보인다.
    if (memoPopup) memoPopup.onState(m);
  }
  else if (m.module_id === 'vibe_transfer') {
    updateVibeBadge(m);
    refVibeWindow?.render('vibe_transfer');
  }
  else if (m.module_id === 'save_directory') {
    if (saveDirectoryPanel) saveDirectoryPanel.setState(m);
    // 뷰어 설정 판의 '저장 경로' 한 줄도 이 값을 쓴다. renderModuleState 쪽에
    // 걸면 안 된다 — 그쪽은 저장 경로 판을 실제로 띄울 때만 돈다.
    if (resultHistory) resultHistory.onSaveDirectoryState?.();
  }
  else if (m.module_id === 'img2img') updateImg2ImgResumeButton(m);
  // 위 배지 갱신이 leaf 버튼의 상태 클래스(char-active/charref-active/vibe-active/auto-active)를
  // 바꾸므로, 카테고리 버튼의 category-status 를 그 클래스에서 파생하는 런처를 명시적으로 재계산한다.
  // (런처의 MutationObserver 는 재시작 시 경합 — 적용된 도구로 부팅해도 첫 페인트에 상태가 안 뜸.)
  if (['automation', 'character', 'character_reference', 'vibe_transfer'].includes(m.module_id)) {
    moduleLauncherControl?.updateState();
  }
  else if (m.module_id === 'event_stream') {
    if (moduleLauncherControl) moduleLauncherControl.updateEventStreamState(m);
    if (eventStreamPanel) eventStreamPanel.setState(m);
    updateRandomStreamBadge(m);
  } else if (m.module_id === 'storyteller') {
    if (eventStreamPanel) eventStreamPanel.setStorytellerState(m);
  } else if (m.module_id === 'webui_hiresfix_assist') {
    if (m.enabled) {
      const presetState = activeResolutionPresetState('WEBUI');
      if (presetState?.enabled) {
        syncResolutionPresetControls('WEBUI', false, presetState.preset);
        refreshResolutionPresetDisplay('WEBUI');
        setParam('resolution_preset_enabled', 'false');
      }
    }
    updateWebUiHiresfixAssistControls(m);
    if ('enabled' in m) setWebUiHiresfixEnabled(getWebUiHiresfixAssistState().enabled);
  } else if (m.module_id === 'extensions') {
    // Settings 페이지 + 퀵 버튼(Tools/Fn) 동기화 — 탭/팝업 표시 여부와 무관하게 소비.
    renderExtensions(m);
  }

  if (m.module_id === 'prompt_engineering') {
    lastPromptEngineeringState = m;
    syncPromptEngineeringPopups();
    try { inpaintPromptSwap?.syncPresets(); } catch (_) {}
    // 리모컨의 빠른 수정도 같은 값을 비춘다 - 안 걸면 프리셋을 바꾼 뒤 옛 글에
    // 도장만 새로 찍혀 나간다.
    try { artistThumbControl?.syncPromptEngineering?.(); } catch (_) {}
    // 메인 칸의 [prefix] [postfix] 창도 같은 값을 비춘다.
    try { mainPeQuick?.sync(); } catch (_) {}
    try { window.draftMode?.syncPe?.(true); } catch (_) {}   // 서버 상태가 반영됐다 - 보낸 글이 다 확인됐으면 Draft 가 다시 조립한다
    try { peQuickSwitch?.sync(); } catch (_) {}
    // 삽입 그룹 판 - 손으로 고친 글 · 프리셋 전환(= 확정)을 맞춘다.
    try { artistInsertTray?.reconcile(); } catch (_) {}
    refreshHiresPresetSwapOptions(m);
  }
  if (m.module_id === 'chunk' && isChunkOpen()) {
    renderChunk(m);
  }
  // Frozen wildcard bar must stay live even when the wildcard panel isn't the
  // open module — freeze/unfreeze/reroll all broadcast a fresh wildcard state.
  if (m.module_id === 'wildcard') {
    updateFrozenWildcardBar(m.frozen);
    // 📌 캐릭터 고정 · 해제 · 다시 굴림은 다음 Generate 의 캐릭터를 바꾼다 - 와일드카드 상태만 오므로 캐릭터 상태를
    // 청한다(처음 한 번은 접속 때 이미 청했다).
    const pins = JSON.stringify((m.frozen && m.frozen.characters) || []);
    if (pins !== lastFrozenCharacterPins) {
      if (lastFrozenCharacterPins !== null) scheduleCharacterStateRefresh();
      lastFrozenCharacterPins = pins;
    }
  }

  // ⚠️ **이 게이트 앞이어야 한다.** 아래 `currentModuleId` 검사는 '지금 열려 있는
  //    모듈' 만 렌더하는데, V5 가상 캔버스는 모듈 팝업이 아니라 **Result 안에** 산다.
  //    뒤에 두면 팝업을 열어 두지 않는 한 캔버스가 영영 안 그려진다(실측).
  if (m.module_id === 'img2img') {
    // ⚠️ 인페인트 진입점이 둘이다(헤더 버튼 = HTTP 업로드, 결과 우클릭 = WS 명령).
    //    우클릭 쪽은 응답이 없어 그 자리에서 계열을 알 수 없다 - 예전에는 무조건 옛
    //    팝업을 열어 V5 에서도 팝업과 캔버스가 **함께** 떴다(Codex 리뷰 BLOCK 3).
    //    이제 두 진입점 모두 표를 세워 두고, **상태가 도착한 여기서** 갈림길을 정한다.
    // ⚠️ **새 세션이 도착했을 때만** 표를 쓴다. 그냥 도착한 img2img 상태를 다 받으면
    //    옛 세션의 파라미터 echo 가 표를 먼저 먹어, 정작 새 세션이 열렸을 때 띄울
    //    표가 없다. 캐시가 비어 있던 첫 세션(-1)은 무엇이 와도 우리 것이다.
    const img2imgIsNewSession = pendingImg2ImgSurfaceFromWindow < 0
      || Number(m.window_id ?? -1) !== pendingImg2ImgSurfaceFromWindow;
    if (pendingImg2ImgSurface && img2imgIsNewSession) {
      pendingImg2ImgSurface = false;
      pendingImg2ImgSurfaceFromWindow = -1;
      clearTimeout(pendingImg2ImgSurfaceTimer);
      if (m.canvas_supported && !inpaintCanvasFailed) inpaintCanvasControl?.revealForSession?.();
      else openImg2ImgSessionSurface();
    }
    inpaintCanvasControl?.handleModuleState?.(m);
    // ⚠️ 인페인트는 **크기와 무관하게 유료**다. 금액 칩과 상단 알약 점멸은 params
    //    페이로드로만 갱신되는데 캔버스 해상도는 이 메시지로 바뀐다 - 여기서 값을
    //    받아 다시 그리지 않으면, 유료권(Large/Wallpaper)으로 바꿔 놓고도 화면이
    //    옛 금액을 말하거나 아예 "무료" 로 보인다(실측 2026-08-28).
    //    금액은 다른 길로도 온다(파라미터 메시지 · 레퍼런스 인셋의 상태) - 같은 문(`applyNaiCost`)으로 받아 서버의
    //    차례 번호로 옛 금액을 버린다. 여기서만 바로 적으면 늦게 온 옛 답이 방금 받은 금액을 덮는다.
    applyNaiCost(m);
    updateAnlasPaidIndicator();
    // 가상 캐릭터 프롬프트: 세션이 살아 있으면 퀵 패널이 **세션 캐릭터**를 그린다.
    // 세션이 끝나면 원래 캐릭터 모듈 상태로 돌아간다.
    renderCharacterQuickPanel();
    applyInpaintSessionLock();
    applyVirtualMainPrompt();
    // 프롬프트 스왑 칩 줄. V5 캔버스는 왼쪽 메인 칸에, V4.5 팝업은 패널이 자기 메인 칸에 그린다.
    inpaintPromptSwap?.noteState(m);
    inpaintPromptSwap?.renderInto($('inpaintSwapRow'), virtualCharacterSession());
    // 캔버스에서 부르는 마스크 편집기는 img2img 패널의 상태를 본다. 팝업이 닫혀
    // 있어도 상태만은 최신으로 흘려 넣는다 - `isOpen` 가드가 DOM 은 안 건드린다.
    if (m.module_id !== currentModuleId) img2imgPanel?.render?.(m);
  }

  // 청크 창은 **모듈 팝업이 아니다**(Memo 자리에 뜬다). 아래 관문은 '지금 열린 모듈'
  // 것만 통과시키므로, 여기서 먼저 넣어 주지 않으면 상태가 영영 안 온다 - 옛 Instant
  // 패널이 죽어 있던 이유의 절반이 이것이었다(나머지 절반은 여는 길이 없던 것).
  // 창이 닫혀 있어도 흘려 넣는다: 다음에 열 때 이미 최신이다(img2img 와 같은 선례).
  if (m.module_id === 'instant_wildcard' && wildcardChunkPopup) {
    wildcardChunkPopup.onState(m);
  }

  // 프롬프트 엔지니어링도 떠 있는 창이다(떼어 낸 브라우저 창에서는 예전 모듈 팝업이라 아래 관문을 탄다).
  // ⚠️ 닫혀 있으면 그리지 않는다 - 본문이 문서에 붙어 있어서, 그리면 Auto Boost 준비 확인(5초 폴링)이 닫힌 창에서
  //    계속 돈다. 다음에 열 때 받아 둔 상태로 그린다(창의 onShow).
  if (m.module_id === 'prompt_engineering' && peUsesWindow) {
    if (promptEngineeringWindow && promptEngineeringWindow.isOpen()) renderPromptEngineering(m);
    return;
  }

  // E621 연구모듈도 떠 있는 창이다(떼어 낸 브라우저 창에서는 예전 모듈 팝업이라 아래 관문을 탄다).
  // 창이 닫혀 있어도 흘려 넣는다 - 다음에 열 때 이미 최신이다(조건부 창과 같은 원칙).
  if (m.module_id === 'e621_event' && e621UsesWindow) {
    renderE621Event(m);
    return;
  }

  // 조건부 프롬프트도 모듈 팝업이 아니다(떠 있는 창). 아래 관문은 '지금 열린 모듈' 만 통과시키므로
  // 여기서 넘긴다. 창이 닫혀 있어도 흘려 넣는다(Search 창과 같은 원칙 - 다음에 열 때 이미 최신).
  if (m.module_id === 'conditional_prompt') {
    renderConditionalPrompt(m);
    return;
  }

  // Auto Save · Save Directory 도 떠 있는 창이다(떼어 낸 브라우저 창에서는 예전 모듈 팝업이라 아래 관문을 탄다).
  // 열려 있을 때만 그린다 - 닫혀 있으면 위에서 setState 로 받아 두고, 열 때 그것으로 그린다.
  if ((m.module_id === 'auto_save' || m.module_id === 'save_directory') && saveUsesWindow) {
    const target = m.module_id === 'auto_save' ? autoSavePanel : saveDirectoryPanel;
    if (target && target.isWindowOpen()) renderModuleState(m);
    return;
  }

  if (m.module_id !== currentModuleId) return;
  renderModuleState(m);
}

function onPromptEngineeringPresetThumbnailUpdated(m) {
  document.dispatchEvent(new CustomEvent('prompt-engineering-thumbnail-updated', { detail: m || {} }));
  if (m?.message) showToast(m.message, 'success');
  // 메인 [Quick] 의 미니 썸네일도 PE 상태(quick_favorites.thumbnail_url)에서 온다 - 다시 받아 둔다.
  try { requestModuleState('prompt_engineering'); } catch (_) {}
}

// 결과 그림 우클릭 > [프리셋 썸네일로 등록](사용자 지시 2026-10-23). 지금 PE 프리셋의 썸네일을 이 그림으로 바꾼다 -
// PE 콤보 미리보기의 [썸네일 업로드] 와 같은 라우트(저장 뒤 서버가 prompt_engineering_preset_thumbnail_updated 를 쏜다).
async function setResultAsPresetThumbnail(context) {
  const path = String(context?.path || '');
  const src = String(context?.imageSrc || '') || (path ? '/api/viewer/image/' + encodeURI(path) : '');
  if (!src) {
    showToast('썸네일로 쓸 그림을 찾지 못했습니다', 'error');
    return;
  }
  await presetThumbnailAction('image', async () => {
    const image = await fetch(src, {cache: 'no-store'});
    if (!image.ok) throw new Error(`그림을 읽지 못했습니다 (HTTP ${image.status})`);
    return image.blob();
  }, presetThumbnailTarget());
}

/** 누른 순간의 프리셋 = 썸네일을 쓸 곳. 고르는 사이(파일 창 · 클립보드 읽기) 프리셋이 바뀌어도 이 대상에 쓴다(Codex 리뷰 2026-10-23). */
function presetThumbnailTarget() {
  const s = lastPromptEngineeringState || {};
  return {name: String(s.preset || ''), mode: String(s.api_mode || '')};
}

/** 지금 PE 프리셋의 썸네일 고치기 한 벌(우클릭 등록 · Manage Preset [썸네일 편집] - 사용자 지시 2026-10-23).
 *  kind: 'image'(getBlob 이 준 그림) · 'paste'(클립보드) · 'generate'(임시 썸네일 생성 - PE 콤보 미리보기와 같은 라우트).
 *  저장이 끝나면 서버가 prompt_engineering_preset_thumbnail_updated 를 쏘고, 그 처리기가 PE 상태를 다시 받는다. */
async function presetThumbnailAction(kind, getBlob = null, target = null) {
  const {name, mode} = target && target.name ? target : presetThumbnailTarget();
  if (!name || name.startsWith('*')) {
    showToast('랜덤 칸 · 스냅샷에는 썸네일을 둘 수 없습니다 - 파일 프리셋을 고른 뒤 다시 하세요', 'error');
    return false;
  }
  try {
    if (kind === 'generate') {
      const response = await fetch('/api/prompt-engineering/preset-thumbnail/generate', {
        method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({name, mode}),
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok || data.ok === false) throw new Error(data.error || data.message || `HTTP ${response.status}`);
      showToast(data.message || '임시 썸네일 생성을 요청했습니다', 'success');
      return true;
    }
    const blob = kind === 'paste' ? await readClipboardImageForThumbnail() : await getBlob();
    if (!blob) throw new Error('그림이 없습니다');
    const params = new URLSearchParams({name, mode});
    const response = await fetch(`/api/prompt-engineering/preset-thumbnail/upload?${params}`, {
      method: 'POST',
      headers: {'Content-Type': blob.type || 'application/octet-stream'},
      body: blob,
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok || data.ok === false) throw new Error(data.error || `HTTP ${response.status}`);
    showToast(`'${name}' 프리셋 썸네일을 바꿨습니다`, 'success');
    return true;
  } catch (error) {
    showToast(`프리셋 썸네일 저장 실패: ${error.message || error}`, 'error');
    return false;
  }
}

/** 클립보드 그림 - 데스크톱 셸 · 로컬이면 앱의 클립보드 다리를 먼저(customSelects 의 [썸네일 붙여넣기] 와 같은 순서). */
async function readClipboardImageForThumbnail() {
  let failure = null;
  if (canUseHostClipboardBridge) {
    try {
      const response = await fetch('/api/clipboard/png', {cache: 'no-store'});
      if (response.ok) return await response.blob();
      const data = await response.json().catch(() => ({}));
      failure = new Error(data.error || `클립보드 이미지 읽기 실패: HTTP ${response.status}`);
    } catch (error) {
      failure = error;
    }
  }
  try {
    if (!navigator.clipboard?.read) throw new Error('이 브라우저는 이미지 붙여넣기를 지원하지 않습니다');
    for (const item of await navigator.clipboard.read()) {
      const type = item.types.find(candidate => candidate.startsWith('image/'));
      if (type) return await item.getType(type);
    }
    throw new Error('클립보드에 이미지가 없습니다');
  } catch (error) {
    throw failure || error;
  }
}

function renderModuleState(m) {
  if (m.module_id === 'auto_save') renderAutoSavePanel(m);
  else if (m.module_id === 'prompt_engineering') renderPromptEngineering(m);
  else if (m.module_id === 'automation') renderAutomation(m);
  else if (m.module_id === 'character') renderCharacter(m);
  else if (m.module_id === 'conditional_prompt') renderConditionalPrompt(m);
  else if (m.module_id === 'event_stream') renderEventStream(m);
  else if (m.module_id === 'character_reference') renderCharacterReference(m);
  else if (m.module_id === 'vibe_transfer') renderVibeTransfer(m);
  else if (m.module_id === 'img2img') renderImg2Img(m);
  else if (m.module_id === 'save_directory') renderSaveDirectory(m);
  else if (m.module_id === 'wildcard') renderWildcard(m);
  else if (m.module_id === 'instant_wildcard') renderInstantWildcard(m);
  else if (m.module_id === 'e621_event') renderE621Event(m);
  else if (m.module_id === 'extensions') renderExtensions(m);
}

// ---- Extensions UI (Settings ▸ Extension + 퀵 버튼/팝업) ----
// 퀵 버튼 동기화 때문에 탭/팝업 표시 여부와 무관하게 항상 상태를 소비한다.
function renderExtensions(m) {
  lastExtensionsState = m;
  if (extensionsPanel) extensionsPanel.onState(m);
}

function openSaveDirectoryPanel() {
  if (saveDirectoryPanel) saveDirectoryPanel.open();
}

function onAutoSaveWebpChange(checked) {
  if (autoSavePanel) autoSavePanel.onWebpChange(checked);
}

function onBulkSaveOrderChange(value) {
  if (autoSavePanel) autoSavePanel.onBulkSaveOrderChange(value);
}
function onQuicksaveModeChange(value) {
  if (autoSavePanel) autoSavePanel.onQuicksaveModeChange(value);
}

function onQuicksaveDirChange(value) {
  if (autoSavePanel) autoSavePanel.onQuicksaveDirChange(value);
}

function onQuicksaveFolderChange(value) {
  if (autoSavePanel) autoSavePanel.onQuicksaveFolderChange(value);
}

function pickQuicksaveDirectory() {
  if (autoSavePanel) autoSavePanel.pickQuicksaveDirectory();
}

function openQuicksaveFolder() {
  if (autoSavePanel) autoSavePanel.openQuicksaveFolder();
}

function clearResultHistory() {
  if (autoSavePanel) autoSavePanel.clearHistory();
}

function onHistoryLimitToggle(checked) {
  if (autoSavePanel) autoSavePanel.onHistoryLimitToggle(checked);
}

function onHistoryLimitLengthChange(value) {
  if (autoSavePanel) autoSavePanel.onHistoryLimitLengthChange(value);
}

function onHistoryLimitActionChange(value) {
  if (autoSavePanel) autoSavePanel.onHistoryLimitActionChange(value);
}

function saveAllUnsavedHistory() {
  if (autoSavePanel) autoSavePanel.saveAllUnsavedHistory();
}

function downloadUnsavedHistory() {
  if (autoSavePanel) autoSavePanel.downloadUnsavedHistory();
}

function browseSaveDirectory() {
  if (saveDirectoryPanel) saveDirectoryPanel.browse();
}

function pickSaveDirectory() {
  if (saveDirectoryPanel) saveDirectoryPanel.pickAndApply();
}

function onSaveDirectoryToggle(checked) {
  if (saveDirectoryPanel) saveDirectoryPanel.onTimestampToggle(checked);
}

function onSaveDirectoryFilenameFormatChange(value) {
  if (saveDirectoryPanel) saveDirectoryPanel.onFilenameFormatChange(value);
}

function onSaveDirectoryClassificationChange(value) {
  if (saveDirectoryPanel) saveDirectoryPanel.onClassificationChange(value);
}

function resetSaveDirectoryCounter() {
  if (saveDirectoryPanel) saveDirectoryPanel.resetCounter();
}

function renderSaveDirectory(m) {
  if (saveDirectoryPanel) saveDirectoryPanel.render(m);
}

// ---- Module button inline badges ----
function updateAutoBadge(m) {
  setAutomationRuntime(m);
}

function updateCharBadge(m) {
  if (moduleBadges) moduleBadges.updateCharacter(m);
}

function updateCharRefBadge(m) {
  if (moduleBadges) moduleBadges.updateCharacterReference(naiToolShownState('character_reference', m));
}

function updateVibeBadge(m) {
  if (moduleBadges) moduleBadges.updateVibe(naiToolShownState('vibe_transfer', m));
}

/** 모델이 못 쓰는 CR · VT 는 켜진 프레임이 있어도 **0 으로 보인다**(사용자 제보 2026-10-23: V4.5 -> V5 프리셋으로 넘어가도
 *  NAI 전용 도구의 V2 칩 · Activated 요약이 그대로 남았다 - 생성 페이로드에는 안 실리는데 화면만 켜진 것처럼). */
function naiToolShownState(moduleId, m) {
  // 내장 ANIMA 는 Char Ref 만 살아 있다(Ref Adapter v2)
  const off = isAnimaManagedMode() ? moduleId !== 'character_reference'
    : (String(currentMode || modeSelect?.value || 'NAI').toUpperCase() !== 'NAI'
      || naiModelBlocksReference() || naiModelToolUnsupported(moduleId));
  return off ? {...(m || {}), frames: []} : (m || {});
}

/** 모델 · 모드가 바뀐 그 자리에서 CR · VT 표시를 맞춘다 - 배지 · 런처 칩 · REF & VIBE 알약과 창.
 *  ⚠️ 창(목록 다시 받기)은 모드 · 모델이 **실제로 바뀔 때만** - 시작 중엔 같은 모델 에코가 여러 번 와서 목록을 다섯 번 받았다. */
let naiReferenceToolChromeKey = '';
function syncNaiReferenceToolChrome() {
  updateVibeBadge(moduleStateCache.get('vibe_transfer'));
  updateCharRefBadge(moduleStateCache.get('character_reference'));
  if (moduleLauncherControl) moduleLauncherControl.updateState();
  syncRefVibePillVisibility();
  // 엔진도 열쇠에 - COMFYUI 의 외부 · 내장(ANIMA)은 창에 보이는 것이 다르다
  const key = `${String(currentMode || modeSelect?.value || '')}|${comfyEngine()}|${document.getElementById('pModel')?.value || ''}`;
  if (key === naiReferenceToolChromeKey) { refVibeWindow?.paintPill(); return; }
  naiReferenceToolChromeKey = key;
  refVibeWindow?.refresh();
}

// 런처 render 직후, render 이전에 도착해 leaf 버튼 부재로 흘려보낸 module_state 들을 다시 흘려
// leaf 상태 클래스를 심는다(부팅 시 적용된 NAI 도구의 카테고리 status 첫 페인트 보장). 캐시는
// 읽기 전용으로만 소비한다(배지 갱신기는 m 을 변형하지 않음).
function replayLauncherModuleStates() {
  const replays = [
    ['automation', updateAutoBadge],
    ['character', updateCharBadge],
    ['character_reference', updateCharRefBadge],
    ['vibe_transfer', updateVibeBadge],
  ];
  replays.forEach(([moduleId, updater]) => {
    const cached = moduleStateCache.get(moduleId);
    if (cached) {
      try { updater(cached); } catch (error) { console.warn('Failed to replay module state', moduleId, error); }
    }
  });
  const stream = moduleStateCache.get('event_stream');
  if (stream && moduleLauncherControl) {
    try { moduleLauncherControl.updateEventStreamState(stream); } catch (_) {}
  }
  // ANIMA 전용 도구의 LoRA 배지(L{n}) - 확장 목록을 다시 받으면([설정] 탭) 런처가 통째로 다시 그려져 배지가
  // 비었다(사용자 제보 09-29). 체인은 LoRA 창이 쥐고 있다 - 서버를 다시 묻지 않고 그대로 칠한다.
  if (animaLoraPanel) {
    try { animaLoraPanel.paintBadge(); } catch (error) { console.warn('Failed to replay LoRA badge', error); }
  }
  try { comfyuiLoraPanel?.paintBadge(); } catch (error) { console.warn('Failed to replay ComfyUI LoRA badge', error); }
}

function renderPromptEngineering(m) {
  if (promptEngineeringPanelControl) promptEngineeringPanelControl.render(m);
}

function renderPePresetAddPanel(m) {
  if (promptEngineeringPopupRenderers) promptEngineeringPopupRenderers.renderPresetAdd(m);
}

function renderPePresetManagePanel(m) {
  if (promptEngineeringPopupRenderers) promptEngineeringPopupRenderers.renderPresetManage(m);
}

function renderPromptEngineeringDebug(snapshot, categoryFilters = {}) {
  return promptEngineeringPopupRenderers ? promptEngineeringPopupRenderers.renderDebugSnapshot(snapshot, categoryFilters) : '';
}

function renderPeE621Panel(m) {
  if (promptEngineeringPopupRenderers) promptEngineeringPopupRenderers.renderE621(m);
}

function getDanbooruPreviewState(baseSettings = {}) {
  return danbooruFeedbackControl ? danbooruFeedbackControl.getPreviewState(baseSettings) : {};
}

function renderDanbooruVisualFeedback(state) {
  return danbooruFeedbackControl ? danbooruFeedbackControl.renderVisualFeedback(state) : '';
}

function syncDanbooruFeedback(baseSettings = {}) {
  if (danbooruFeedbackControl) danbooruFeedbackControl.sync(baseSettings);
}

function bindDanbooruFeedback(baseSettings = {}) {
  if (danbooruFeedbackControl) danbooruFeedbackControl.bind(baseSettings);
}

function renderPeDanbooruPanel(m) {
  if (promptEngineeringPopupRenderers) promptEngineeringPopupRenderers.renderDanbooru(m);
}

function renderPeOllamaBoostPanel(m) {
  if (promptEngineeringPopupRenderers) promptEngineeringPopupRenderers.renderOllamaBoost(m);
}

function renderPeDebugPanel(m) {
  if (promptEngineeringPopupRenderers) promptEngineeringPopupRenderers.renderDebugPanel(m);
}

function flushPromptEngineeringEdits({force = false} = {}) {
  // ⚠️ **밀린 편집은 화면이 어느 모듈이든 먼저 내보낸다.** 예전에는 아래 조기 반환이
  //    이 줄까지 건너뛰어, 다른 모듈을 보는 동안 걸려 있던 500ms 타이머가 프리셋을
  //    바꾼 **뒤에** 터졌다 - 앞 프리셋의 글이 새 프리셋에 얹혔다.
  flushPendingModuleEdit('prompt_engineering');
  // 칸의 글은 PE 화면이 열려 있을 때만 믿는다 - 닫힌 창의 칸은 다시 그려지지 않아 옛 글일 수 있다.
  // `force` = PE 창이 방금 닫혔다(닫기 신호는 창이 닫힌 뒤에 온다 - 그 순간의 칸은 아직 최신이다).
  if (!force && !isPromptEngineeringOpen()) return;
  const pre = document.getElementById('modPrePrompt');
  const post = document.getElementById('modPostPrompt');
  const autoHide = document.getElementById('modAutoHide');
  // 칸에 박힌 `data-preset` = 이 칸을 그릴 때의 프리셋. 화면이 아직 앞 프리셋을
  // 들고 있으면 그 표식이 따라가고 백엔드가 버린다.
  // 서버가 이미 같은 글을 들고 있는 칸은 보내지 않는다. 보내면 칸마다 PE 상태 전체가 되돌아와 창을 통째로
  // 다시 그린다 - PE 창을 열어 둔 채 Random 을 누르면 매번 세 번씩 그려 단추가 1초 넘게 잠겼다(사용자 제보
  // 2026-10-17). 밀린 편집은 위에서 이미 나갔으므로 여기서 같다는 것은 '바뀐 것이 없다' 이다.
  const known = moduleStateCache.get('prompt_engineering') || lastPromptEngineeringState;
  const send = (key, el) => {
    if (known && known.preset === el.dataset.preset && String(known[key] ?? '') === el.value) return;
    setModuleParam('prompt_engineering', key, stampedEdit(el.value, el.dataset.preset), {skipPendingFlush: true});
  };
  if (pre) send('pre_prompt', pre);
  if (post) send('post_prompt', post);
  if (autoHide) send('auto_hide', autoHide);
}

function flushMainPromptAndParams() {
  // 아직 안 나간 **네거티브** 편집이 있었는가. 이 경로는 디바운스 타이머를 취소하고
  // 대신 보내는 자리라, 표시를 잃으면 방금 친 네거티브가 프리셋에 반영되지 않는다.
  const negativeWasEdited = _negativeUserDirty;
  // 메인 프롬프트도 같다. **이 자리가 프리셋 전환의 길목이다** - 여기서 표식을
  // 잃으면 방금 친 프롬프트가 나가는 프리셋에 저장되지 않고, 돌아왔을 때 옛
  // 저장값이 실린다(사용자 제보 2026-08-27).
  const promptWasEdited = _promptUserDirty;
  if (promptSendTimer) {
    clearTimeout(promptSendTimer);
    promptSendTimer = null;
  }
  _localPromptDirty = false;
  // 세션이 입력창을 가졌으면 **세션으로** 보낸다. 안 그러면 (a) 가상 문장이
  // 사용자의 진짜 프롬프트로 저장되거나 (b) 화면만 바뀌어 **유료 생성이 화면과
  // 달라진다**(Codex 리뷰 2026-08-29 HIGH 2).
  if (routePromptToOwner(promptEdit.value)) return;
  if (ws && ws.readyState === WebSocket.OPEN) {
    // ⚠️ **여기가 프리셋 전환의 길목이다.** 표시값을 그대로 보내면 Interactive 조립값이
    //    프리셋에 굳는다 - 디바운스와 **같은 함수**를 써야 한다(Codex 리뷰 2026-08-27:
    //    한 번 고쳤다가 되돌아왔다. 그때 테스트가 전역 개수만 세서 못 잡았다).
    const sentPrompt = promptTextForSave();
    ws.send(JSON.stringify({
      type: 'set_prompt',
      prompt: sentPrompt,
      negative_prompt: negEdit.value,
      ...(negativeWasEdited ? {origin: 'edit', negative_preset: _negativeDirtyPreset} : {}),
      // ⚠️ 이 길목(프리셋 전환 · 저장 · 만들기 - 모두 **지금 프리셋을 떠나거나 저장하는** 자리)에서는 칸에 보이는
      //    마지막 메인 프롬프트를 **누가 썼든** 지금 프리셋에 남긴다. 사람이 친 글만 남기던 때는 Random 결과가
      //    빠져, 돌아오면 Random 이전 값이 실렸다(사용자 제보 2026-09-25: "마지막 메인 프롬프트 값을 기억해야").
      //    디바운스 경로는 그대로 '사람이 친 글만' 이다 - 치는 도중 도착한 Random 이 프리셋에 새지 않게.
      //    표식(prompt_preset)은 친 글이면 **치기 시작한** 프리셋, 아니면 지금 화면이 믿는 프리셋 - 스왑 뒤 늦게
      //    도착한 글은 백엔드가 여전히 버린다.
      prompt_origin: 'edit',
      prompt_preset: promptWasEdited ? _promptDirtyPreset : _currentPresetStamp(),
    }));
    // 기록은 **실제로 보낸 값**으로. 표시값을 적어 두면 Interactive 에서 둘이 달라
    // 정정 판정이 어긋난다(Codex 리뷰 2026-08-27).
    _lastSentPromptValue = sentPrompt;
    _negativeUserDirty = false;
    _promptUserDirty = false;
    const params = _collectCurrentParams();
    // 이 길은 `setParam` 을 지나지 않는다 - Bypass 잠금을 여기서도 본다. 안 그러면 표시 문구("Ignore and bypass")가
    // 사용자의 Sampler · Scheduler · Model 로 저장된다(사용자 제보 2026-12-22).
    const bypassLocked = isComfyUiFreeWorkflowActive();
    Object.entries(params).forEach(([key, value]) => {
      if (bypassLocked && COMFYUI_FREE_LOCKED_PARAM_KEYS.has(key)) return;
      ws.send(JSON.stringify({type: 'set_param', key, value}));
    });
  }
}

function flushPromptPresetSaveState() {
  if (promptEngineeringActions) promptEngineeringActions.flushPresetSaveState();
}

function onPromptPresetChange(value) {
  if (promptEngineeringActions) promptEngineeringActions.onPresetChange(value);
}

function saveCurrentPromptPreset() {
  if (promptEngineeringActions) promptEngineeringActions.saveCurrentPreset();
}

function createPromptPreset() {
  if (promptEngineeringActions) promptEngineeringActions.createPreset();
}

function createRandomizedSlot() {
  if (promptEngineeringActions) promptEngineeringActions.createRandomizedSlot();
}

/** 랜덤 칸의 이름인가(`*randomized` · `*randomized:이름`). `*` 로 시작하는 이름은 프리셋 파일이 될 수 없어
 *  진짜 프리셋과 겹치지 않는다. ⚠️ `=== '*randomized'` 로 묻지 않는다 - 그건 기본 칸 하나만 맞는다. */
function isRandomizedPresetName(name) {
  return String(name || '').startsWith('*randomized');
}

/** 스냅샷을 불러온 뒤의 임시 프리셋(`*snapshot`)인가. 파일 프리셋이 아니라 작업본 하나다. */
function isSnapshotPresetName(name) {
  return String(name || '') === '*snapshot';
}

function applyRecommendedPromptPreset() {
  if (promptEngineeringActions) promptEngineeringActions.applyRecommendedPreset();
}

function deleteCurrentPromptPreset() {
  if (promptEngineeringActions) promptEngineeringActions.deleteCurrentPreset();
}

/** Manage Preset 의 [이름 바꾸기](사용자 요청 2026-10-17). 반환: 보냈는가. */
function renamePromptPreset(from, to) {
  return promptEngineeringActions ? promptEngineeringActions.renamePreset(from, to) : false;
}

function addRandomizedPromptPreset() {
  if (promptEngineeringActions) promptEngineeringActions.addRandomizedPreset();
}

function removeRandomizedPromptPreset(preset) {
  if (promptEngineeringActions) promptEngineeringActions.removeRandomizedPreset(preset);
}

function switchRandomizedPromptPreset(preset) {
  if (promptEngineeringActions) promptEngineeringActions.switchRandomizedPreset(preset);
}

function clearRandomizedPromptPresets() {
  if (promptEngineeringActions) promptEngineeringActions.clearRandomizedPresets();
}

function setRandomizedPromptWildcard(front, back, enabled) {
  if (promptEngineeringActions) promptEngineeringActions.setRandomizedWildcard(front, back, enabled);
}

function savePromptEngineeringE621Settings() {
  if (promptEngineeringActions) promptEngineeringActions.saveE621Settings();
}

function savePromptEngineeringDanbooruSettings() {
  if (promptEngineeringActions) promptEngineeringActions.saveDanbooruSettings();
}

function refreshPromptEngineeringDebug() {
  if (promptEngineeringActions) promptEngineeringActions.refreshDebug();
}

// ⚠️ 인자를 **하나도 빠뜨리지 않고** 넘긴다. 이 얇은 감싸개가 `hide` 를 흘려
//    `undefined` 로 만들면 저장이 그 목록을 통째로 비운다(실측 2026-08-31:
//    개별 숨김 두 개가 저장 한 번에 사라졌다). 모듈과 호출부만 고치고 여기를
//    지나치면, 고친 것처럼 보이면서 데이터를 지운다.
function savePromptEngineeringCategoryFilter(category, exclude, include, hide) {
  if (!promptEngineeringActions) return false;
  return promptEngineeringActions.saveCategoryFilter(category, exclude, include, hide);
}

function stampedEdit(value, stamp) {
  const preset = String(stamp || '');
  return preset ? {text: String(value ?? ''), preset} : value;
}

/** 쥐고 있던 모듈 글 편집 하나를 보낸다(0.5초 뒤 · 앞당겨 보낼 때 - 두 자리가 같은 일을 한다).
 *
 *  ⚠️ PE 글칸이면 **보낸 글을 '같은 글 비추기' 의 상태에도 적는다.** 보내는 순간 대기 자리는 비고, 초점도 이미
 *     다른 데 있으면 그 칸은 더 이상 "안 보낸 글" 이 아니다 - 서버의 답이 오기 전까지 비추는 창들(메인의 작은 창 ·
 *     리모컨)이 **옛 상태**를 읽고, 그 위에 친 글이 방금 보낸 수정을 덮는다(Codex 리뷰 2026-10-10).
 *     앞 프리셋을 보고 친 글(도장이 지금 프리셋과 다르다)은 `noteLocalWrite` 가 적지 않는다 - 서버도 버린다. */
function sendPendingModuleEdit(pending) {
  const sent = setModuleParam(pending.moduleId, pending.key, pending.value,
    {skipPendingFlush: true, slotUuid: pending.slotUuid});
  if (sent && pending.moduleId === 'prompt_engineering' && Object.hasOwn(PE_FIELD_ELEMENTS, pending.key)) {
    const stamped = pending.value !== null && typeof pending.value === 'object';
    peFieldHub?.noteLocalWrite(pending.key, stamped ? pending.value.text : pending.value,
      {seenPreset: stamped ? pending.value.preset : null, origin: 'module'});
  }
  return sent;
}

function flushPendingModuleEdit(moduleId = null) {
  if (!pendingModuleEdit) return;
  if (moduleId && pendingModuleEdit.moduleId !== moduleId) return;
  if (moduleSendTimer) {
    clearTimeout(moduleSendTimer);
    moduleSendTimer = null;
  }
  const pending = pendingModuleEdit;
  pendingModuleEdit = null;
  sendPendingModuleEdit(pending);
}

function discardPendingModuleEdit(moduleId = null) {
  if (!pendingModuleEdit) return;
  if (moduleId && pendingModuleEdit.moduleId !== moduleId) return;
  if (moduleSendTimer) {
    clearTimeout(moduleSendTimer);
    moduleSendTimer = null;
  }
  pendingModuleEdit = null;
}

function setPromptEngineeringOption(key, checked) {
  if (promptEngineeringActions) promptEngineeringActions.setOption(key, checked);
  // 이벤트 압축의 같음 기준이 바뀐다 - 열린 이벤트 창이 다시 묻는다(서버가 바꾼 뒤).
  if (eventCompressWindow && eventCompressWindow.isOpen()) setTimeout(() => eventCompressWindow.refresh(), 400);
}

function setPromptEngineeringOllamaAutoBoost(checked) {
  if (promptEngineeringActions) promptEngineeringActions.setOllamaAutoBoost(checked);
}

function setModuleParam(moduleId, key, value, options = {}) {
  if (!options.skipPendingFlush) flushPendingModuleEdit(moduleId);
  // 전송 성공 여부 반환 — 재연결 중 조용히 유실되면 호출부(카테고리 필터 저장 등)가
  // dirty 를 유지하고 사용자에게 실패를 알릴 수 있어야 한다(Codex 리뷰 반영).
  if (ws && ws.readyState === WebSocket.OPEN) {
    try {
      const message = {type: 'set_module_param', module_id: moduleId, key, value};
      // 캐릭터 칸은 번호(인덱스)로 주소를 매긴다. 그 칸의 uuid 를 함께 보내면 서버가 번호가 낡았어도 그 칸을
      // 찾아가고, 칸이 사라졌으면 버린다. 옛 서버는 이 필드를 그냥 지나친다.
      if (options.slotUuid) message.slot_uuid = String(options.slotUuid);
      ws.send(JSON.stringify(message));
      return true;
    } catch (error) {
      return false;
    }
  }
  return false;
}

// `stamp` = 이 글을 칠 때 화면이 들고 있던 프리셋 이름(프롬프트 엔지니어링 전용).
// 500ms 디바운스라 **프리셋을 바꾼 뒤에 도착할 수 있고**, 그러면 앞 프리셋의 글이
// 새 프리셋에 얹힌다 — 백엔드가 표식을 보고 그런 글을 버린다(사용자 제보 2026-08-25).
// `slotUuid` = 이 글을 친 캐릭터 칸의 uuid(그 칸을 **그릴 때** 적어 둔 값). 묵히는 동안 배열이 바뀌어도
// 서버가 그 칸을 찾아가게 한다 - 번호만 보내면 낡은 번호가 남의 칸(보관해 둔 캐릭터)을 덮는다.
function onModTextEdit(moduleId, key, value, stamp, slotUuid) {
  if (swapHeldEdit && moduleId === 'img2img' && key === swapHeldEdit.key) swapHeldEdit.typed = true;
  // 모듈 창의 PE 글칸에 글자가 쳐졌다 - 같은 값을 비추는 창들(리모컨 · 메인의 작은 창)이 **묶어 보내기 전의**
  // 그 글을 곧바로 따라온다. 안 알리면 0.5초 + 왕복 동안 옛 글을 보여 주고, 그 위에 친 것이 이 수정을 덮는다.
  if (moduleId === 'prompt_engineering' && Object.hasOwn(PE_FIELD_ELEMENTS, key)) {
    peFieldHub?.noteLiveInput(key, {origin: 'module'});
  }
  // 대기 자리는 하나다. 조건부 창(떠 있는 창)과 모듈 팝업은 함께 열려 있을 수 있어서, 한쪽에서 치고
  // 0.5초 안에 다른 칸을 치면 앞 칸의 대기분이 **덮여 사라진다** - 다른 칸의 것은 먼저 보낸다.
  // ⚠️ **칸(uuid)** 까지 견준다. 번호만 보면, 그 자리에 다른 캐릭터가 온 뒤의 편집이 앞 캐릭터의 대기분을
  //    지운다 - 키는 둘 다 `char_prompt_0` 이다(Codex 리뷰 2026-10-05).
  if (pendingModuleEdit && (pendingModuleEdit.moduleId !== moduleId || pendingModuleEdit.key !== key
      || pendingModuleEdit.slotUuid !== String(slotUuid || ''))) {
    flushPendingModuleEdit();
  }
  if (moduleSendTimer) clearTimeout(moduleSendTimer);
  pendingModuleEdit = {moduleId, key, value: stampedEdit(value, stamp), slotUuid: String(slotUuid || '')};
  moduleSendTimer = setTimeout(() => {
    const pending = pendingModuleEdit;
    pendingModuleEdit = null;
    moduleSendTimer = null;
    if (pending) sendPendingModuleEdit(pending);
  }, 500);
}

function flushCharacterEdits() {
  // ⚠️ 대기 중인 글 편집을 **보내고** 비운다. 예전에는 대기분을 먼저 지운 뒤 옛 모듈 창의 칸
  //    (`[data-char-index]`)에서 다시 모아 보냈는데, 그 칸은 워크스페이스로 바뀌며 없어졌다 - 퀵 패널에 치고
  //    0.5초 안에 모듈 창의 [+ Add] · [Refresh Preview] · 분리를 누르면 친 글이 그대로 버려졌다
  //    (Codex 리뷰 2026-10-05). 모듈 창의 칸은 칠 때마다 바로 보내므로 따로 모을 것이 없다.
  flushPendingModuleEdit('character');
}

function addCharacterSlot() {
  if (characterPanel) characterPanel.addSlot();
}

function removeCharacterSlot(index) {
  if (characterPanel) characterPanel.removeSlot(index);
}

function refreshCharacterPreview() {
  if (characterPanel) characterPanel.refreshPreview();
}

function setCharacterSlotState(index, slotState) {
  if (characterPanel) characterPanel.setSlotState(index, slotState);
}

function toggleCharacterColdPanel() {
  if (characterPanel) characterPanel.toggleColdPanel();
}

function renameCharacterSlot(index) {
  if (characterPanel) characterPanel.renameSlot(index);
}

function setCharacterColdSearch(value) {
  if (characterPanel) characterPanel.setColdSearch(value);
}

// ---- Automation module ----
// Live remaining time/count (future01 QTimer parity). The server pushes
// automation module_state on each generation/delay transition; between pushes a
// client-side 1s tick keeps the timer countdown smooth without server spam.
let automationRuntime = null;
let automationRuntimeAnchorMs = 0;
let automationTickTimer = null;

function automationKindOf(m) {
  const t = String(m && m.automation_type || '').trim().toLowerCase();
  if (t === 'timer' || t === 'count' || t === 'unlimited') return t;
  const byIndex = ['unlimited', 'timer', 'count'][Number(m && m.auto_type)];
  return byIndex || 'unlimited';
}

function formatAutomationClock(totalSeconds) {
  const s = Math.max(0, Math.floor(Number(totalSeconds) || 0));
  const h = Math.floor(s / 3600);
  const mm = Math.floor((s % 3600) / 60);
  const ss = s % 60;
  const pad = n => String(n).padStart(2, '0');
  return h > 0 ? `${pad(h)}:${pad(mm)}:${pad(ss)}` : `${pad(mm)}:${pad(ss)}`;
}

function liveAutomationRemainingSeconds() {
  if (!automationRuntime) return null;
  const base = Number(automationRuntime.remaining_seconds);
  if (!Number.isFinite(base)) return null;
  const elapsed = Math.floor((Date.now() - automationRuntimeAnchorMs) / 1000);
  return Math.max(0, base - elapsed);
}

// ---- Interactive 전용 Auto Gen 반복 ----
// Interactive 생성은 `interactive_mode_request` 마커를 달고 나가므로 백엔드
// Auto Gen 루프가 이어받지 않는다(generateWithInteractiveSnapshot 주석 참조).
// 그래서 반복은 **프론트가 몬다**(사용자 결정 2026-08-07). 그래야 매 장마다
// generateWithInteractiveSnapshot 을 다시 타고, 축 프리셋/Rating 랜덤이 새로
// 굴려진다 — 서버 루프는 직전 params 를 복사하므로 첫 굴림에 고정됐다.
let interactiveAutoGenTimer = null;
// 직전 생성이 **성공으로** 끝났는가. 실패/큐잉에서 다음 장을 예약하지 않으려는 것이다
// (wsMessageHandlers.status 주석 참조). 생성이 시작되면 다시 false 로 내린다.
let lastGenerationOk = false;
// 직전 완료 알림이 달고 온 V5 연속 생성 런 표(없으면 빈 문자열).
let lastGenerationRunTag = '';
let lastGenerationQuotaStop = false;
let lastGenerationHistoryStop = false;
// Automation 미지원 안내는 한 번만 띄운다.
let interactiveAutomationWarned = false;

function cancelInteractiveAutoGen() {
  if (interactiveAutoGenTimer) {
    clearTimeout(interactiveAutoGenTimer);
    interactiveAutoGenTimer = null;
  }
}

/** 자동화 패널의 딜레이(초). '무작위 ±50%' 를 켜면 50~150% 로 흔든다. */
function interactiveAutoGenDelayMs() {
  const m = automationRuntime || {};
  let sec = Number(m.delay);
  if (!Number.isFinite(sec) || sec < 0) sec = 0;
  if (m.random_delay && sec > 0) sec = sec * (0.5 + Math.random());
  return Math.round(sec * 1000);
}

function scheduleInteractiveAutoGen() {
  cancelInteractiveAutoGen();
  if (!interactivePanel?.isActive?.()) return;
  if (!getOptionChecked('auto_generate')) return;
  if (busyForLoops()) return;
  // **성공한 생성 뒤에만 잇는다.** 실패·큐잉도 `is_generating:false` 로 오므로,
  // 가르지 않으면 실패한 요청을 딜레이마다 영원히 다시 보낸다(Codex 리뷰).
  if (!lastGenerationOk) return;
  // **Automation 이 돌면 프론트가 몰지 않는다.** Interactive 요청은
  // `interactive_mode_request` 때문에 `_automation_should_bind` 에서 빠져 완료가
  // 집계되지 않는다 — 횟수/타이머 제한이 영영 줄지 않아 무한 생성이 된다.
  // 지금은 안 도는 쪽이 맞다(Interactive 의 Automation 지원은 별도 과제).
  if (automationRuntime && automationRuntime.is_running) {
    if (!interactiveAutomationWarned) {
      interactiveAutomationWarned = true;
      showToast('Interactive 에서는 자동화(횟수·타이머)가 아직 지원되지 않습니다 — 반복하지 않습니다.', 'error', true);
    }
    return;
  }
  interactiveAutoGenTimer = setTimeout(() => {
    interactiveAutoGenTimer = null;
    // 딜레이 사이에 Auto Gen 을 껐거나 모드를 빠져나갔으면 내지 않는다 —
    // 사용자가 멈추라고 한 뒤에 한 장 더 나가면 그게 제일 놀랍다.
    if (!interactivePanel?.isActive?.()) return;
    if (!getOptionChecked('auto_generate')) return;
    if (busyForLoops()) return;
    if (!ws || ws.readyState !== WebSocket.OPEN) return;
    // 수동 Generate 와 **같은 방식**으로 조립한다(app.js 의 cmd === 'generate' 분기).
    // rollComposition() 이 프롬프트를 다시 쓰면 그 안에서 overrides 를 다시 만든다.
    const prompt = promptEdit.value;
    const negative = negEdit ? negEdit.value : '';
    void generateWithInteractiveSnapshot({
      prompt,
      negative_prompt: negative,
      overrides: buildWebGenerationOverrides(prompt, negative),
    });
  }, interactiveAutoGenDelayMs());
}

function automationLiveState() {
  // Feed the badge formatter a state whose remaining_seconds has ticked down.
  if (!automationRuntime) return {is_running: false};
  if (automationKindOf(automationRuntime) === 'timer') {
    const rem = liveAutomationRemainingSeconds();
    if (rem != null) return {...automationRuntime, remaining_seconds: rem};
  }
  return automationRuntime;
}

function automationPanelStatusText() {
  const m = automationRuntime;
  if (!m || !m.is_running) return (m && m.status) || '';
  if (m.delay_info) return m.delay_info;
  const kind = automationKindOf(m);
  if (kind === 'timer') {
    const rem = liveAutomationRemainingSeconds();
    return rem == null ? 'Running' : `남은 시간 ${formatAutomationClock(rem)}`;
  }
  if (kind === 'count') {
    const c = Number(m.remaining_count);
    return Number.isFinite(c) ? `${c}회 남음` : 'Running';
  }
  const done = Number(m.completed_count);
  return Number.isFinite(done) ? `${done}회 생성됨` : 'Running';
}

function applyAutomationLiveDisplay() {
  if (moduleBadges) moduleBadges.updateAuto(automationLiveState());
  if (currentModuleId === 'automation' && automationPanel && automationPanel.setLiveStatus) {
    automationPanel.setLiveStatus(automationPanelStatusText());
  }
}

function startAutomationTick() {
  if (automationTickTimer) return;
  automationTickTimer = window.setInterval(applyAutomationLiveDisplay, 1000);
}

function stopAutomationTick() {
  if (automationTickTimer) {
    window.clearInterval(automationTickTimer);
    automationTickTimer = null;
  }
}

function setAutomationRuntime(m) {
  automationRuntime = m || {is_running: false};
  automationRuntimeAnchorMs = Date.now();
  if (m && m.is_running && automationKindOf(m) === 'timer') startAutomationTick();
  else stopAutomationTick();
  applyAutomationLiveDisplay();
}

function onAutoTypeChange(val) {
  if (automationPanel) automationPanel.onTypeChange(val);
}

function renderAutomation(m) {
  if (automationPanel) automationPanel.render(m);
  // The panel's render seeds mod-status from state.status; immediately replace
  // it with the live countdown/count so it is correct before the next tick.
  if (currentModuleId === 'automation') applyAutomationLiveDisplay();
}

// ---- Character module ----
function renderCharacter(m) {
  if (characterPanel) characterPanel.render(m);
}

function openCharacterAssetTab() {
  closeModule();
  switchRightTab('charAssets');
}

// 캐릭터 워크스페이스의 [검색] 탭에서 부른다 - Danbooru 캐릭터 열람은 이미
// Characters 탭에 있다(사용자 지정: 기존 기능을 옮기지 않는다).
function openCharacterViewerTab() {
  closeModule();
  switchRightTab('characters');
}

// ---- Conditional Prompt module ----
function formatCondLog(log) {
  return conditionalPromptPanel ? conditionalPromptPanel.formatLog(log) : '';
}

function formatCondRules(text) {
  return conditionalPromptPanel ? conditionalPromptPanel.formatRules(text) : '<br>';
}

function onCondRulesInput(el) {
  if (conditionalPromptPanel) conditionalPromptPanel.onRulesInput(el);
}

function syncCondScroll(el) {
  if (conditionalPromptPanel) conditionalPromptPanel.syncScroll(el);
}

function renderConditionalPrompt(m) {
  if (!conditionalPromptPanel) return;
  // 떠 있는 창은 그리다 죽으면 **빈 창**으로 남는다(사용자 제보 2026-09-26 - 원인을 볼 길이 없었다).
  // 오류를 창 안에 보여 준다 - 다음에 같은 일이 나면 그 글 한 줄로 원인을 잡는다.
  try {
    conditionalPromptPanel.render(m);
  } catch (error) {
    console.error('conditional prompt render failed', error);
    conditionalHost.innerHTML = `<div class="cond-empty cond-load-error">조건부 화면을 그리지 못했습니다: ${escHtml(String(error && error.message || error))}</div>`;
  }
}

// 창을 열었는데 상태가 안 오면(연결 전·재연결 중에 열었거나 응답을 놓쳤으면) 한 번 더 받는다.
let conditionalStateRetryTimer = null;
function requestConditionalWindowState() {
  requestModuleState('conditional_prompt');
  clearTimeout(conditionalStateRetryTimer);
  conditionalStateRetryTimer = setTimeout(() => {
    if (!conditionalPromptWindow || !conditionalPromptWindow.isOpen()) return;
    if (!conditionalHost.querySelector('.cond-loading')) return;
    if (!requestModuleState('conditional_prompt')) {
      conditionalHost.innerHTML = '<div class="cond-empty cond-loading">서버 연결을 기다리는 중… 연결되면 자동으로 불러옵니다.</div>';
    }
  }, 3000);
}

// ---- Event Stream module ----
function renderEventStream(m) {
  if (eventStreamPanel) eventStreamPanel.render(m);
  // Hydrate the Storyteller hero section (saved steps + run state) alongside the
  // Event Stream debug state whenever the panel renders.
  requestModuleState('storyteller');
}

// ---- Wildcard Module ----
// Central sink for the wildcard freeze state → drives the top-left frozen bar.
// Wildcard module states only broadcast on user actions (freeze/unfreeze/reroll/
// jump/reload/boot), so an unconditional re-render is cheap; we deliberately do
// NOT dedupe, because the bar mutates its own state optimistically on unfreeze
// and a stale JSON guard could skip a needed authoritative re-render.
function updateFrozenWildcardBar(frozen) {
  const state = (frozen && typeof frozen === 'object')
    ? frozen : {locations: [], legacy: [], characters: []};
  latestWildcardFreezeState = state;
  if (frozenWildcardBar) frozenWildcardBar.render(state);
}

function renderWildcard(m) {
  updateFrozenWildcardBar(m && m.frozen);
  if (wildcardPanel) wildcardPanel.render(m);
}

// ---- Instant Wildcard editor ----
// ⚠️ 새 청크 창은 여기로 오지 않는다 - `onModuleState` 의 관문 **앞에서** 이미 받았다
//    (이 함수는 '지금 열린 모듈' 일 때만 불린다). 옛 모듈 패널만 남는다.
function renderInstantWildcard(m) {
  if (instantWildcardPanel) instantWildcardPanel.render(m);
}

function instantWildcardSelectFile(value) {
  if (instantWildcardPanel) instantWildcardPanel.selectFile(value);
}

function instantWildcardSelectKey(element) {
  if (instantWildcardPanel) instantWildcardPanel.selectKey(element);
}

function instantWildcardReload() {
  if (instantWildcardPanel) instantWildcardPanel.reload();
}

function instantWildcardAddGroup() {
  if (instantWildcardPanel) instantWildcardPanel.addGroup();
}

function instantWildcardSave() {
  if (instantWildcardPanel) instantWildcardPanel.save();
}

function instantWildcardRename() {
  if (instantWildcardPanel) instantWildcardPanel.rename();
}

function instantWildcardDelete() {
  if (instantWildcardPanel) instantWildcardPanel.deleteCurrent();
}

// ---- E621 Event module ----
// 패널은 클릭을 data-e621-act 위임으로 직접 받는다 - 여기에는 상태를 넘기는 길 하나만 둔다.
function renderE621Event(m) {
  if (e621EventPanel) e621EventPanel.render(m);
}

// ---- Chunk Module (instant wildcard tree browser) ----
function requestChunkState() {
  if (chunkPanelControl) chunkPanelControl.requestState();
}

function getChunkAnchor(target = null) {
  return chunkPanelControl ? chunkPanelControl.getAnchor(target) : modulePopup;
}

function openChunkPanel(anchorEl = null, toggle = false) {
  if (!chunkPanelControl) return;
  if (!(toggle && isChunkOpen())) closeAuxiliaryPopups(chunkPanel);
  chunkPanelControl.open(anchorEl, toggle);
}

function closeChunkPanel() {
  if (chunkPanelControl) chunkPanelControl.close();
}

function renderChunk(m) {
  if (chunkPanelControl) chunkPanelControl.render(m);
}

function chunkToggleGroup(groupEl) {
  if (chunkPanelControl) chunkPanelControl.toggleGroup(groupEl);
}

function chunkInsert(el) {
  if (chunkPanelControl) chunkPanelControl.insert(el);
}

function chunkSaveNew(event) {
  return chunkPanelControl ? chunkPanelControl.saveNew(event) : false;
}

function chunkUseSelection() {
  if (chunkPanelControl) chunkPanelControl.useSelection();
}

function isChunkOpen() {
  return !!(chunkPanelControl && chunkPanelControl.isOpen());
}

// ---- Wildcard Manager (file browser + editor + generator) ----
function wcOpenBrowser() {
  if (wildcardManagerPanel) wildcardManagerPanel.openBrowser();
}

function onWildcardManager(m) {
  if (wildcardManagerPanel) wildcardManagerPanel.onMessage(m);
}

function wcSimTab(tab) { if (wildcardManagerPanel) wildcardManagerPanel.setSimTab(tab); }
function wcPickSlave() { if (wildcardManagerPanel) wildcardManagerPanel.pickSlave(); }
function wcClearSlave() { if (wildcardManagerPanel) wildcardManagerPanel.clearSlave(); }
function wcRoll() { if (wildcardManagerPanel) wildcardManagerPanel.requestInspect(); }
// 순차 와일드카드 [Jump]: 다음 생성이 사용할 순차 위치를 강제 지정한다(1.5의 "생성 예약 후
// 취소로 순차 맞추기" 대체). 백엔드가 current_prompt_context 의 sequential_counters 를 세팅.
// 이름은 버튼의 data-* 에서 읽는다 — onclick 에 이름을 JS 문자열로 보간하지 않아 따옴표/특수
// 문자 인젝션이 원천 차단된다(Codex BLOCK 수정). dataset 은 HTML 엔티티를 자동 디코드해 원본
// 이름을 돌려준다.
async function wcJumpSeq(btn) {
  const ds = (btn && btn.dataset) || {};
  const name = ds.wcName || '';
  const max = Number(ds.wcTotal) || 0;
  const current = Number(ds.wcCurrent) || 1;
  if (!name || max <= 0) return;
  const answer = await Promise.resolve(showPromptDialog(
    `"${name}" 순차 위치로 점프 (1 ~ ${max}). 다음 생성이 이 위치 항목을 사용합니다.`,
    {
      title: '순차 와일드카드 Jump',
      okText: '이동',
      cancelText: '취소',
      defaultValue: String(current || 1),
      placeholder: `1 ~ ${max}`,
    },
  ));
  if (answer == null) return;
  const idx = parseInt(String(answer).trim(), 10);
  if (!Number.isFinite(idx) || idx < 1 || idx > max) {
    showToast(`1 ~ ${max} 사이의 숫자를 입력하세요.`, 'error');
    return;
  }
  setModuleParam('wildcard', 'set_sequential', JSON.stringify({ name, index: idx }));
}
function wcCopySyntax(btn) {
  const row = btn && btn.closest ? btn.closest('.wc-syntax-row') : null;
  const text = row ? (row.querySelector('.wc-syntax')?.textContent || '').trim() : '';
  if (!text) return;
  if (navigator.clipboard) navigator.clipboard.writeText(text);
  showToast('복사됨: ' + text, 'success');
}
function wcInsertSyntax(btn) {
  const row = btn && btn.closest ? btn.closest('.wc-syntax-row') : null;
  const text = row ? (row.querySelector('.wc-syntax')?.textContent || '').trim() : '';
  if (!text) return;
  const pe = document.getElementById('promptEdit');
  if (!pe) return;
  const cur = pe.value || '';
  pe.value = cur.trim() ? (cur.replace(/\s*$/, '') + ', ' + text) : text;
  pe.dispatchEvent(new Event('input', { bubbles: true }));
  showToast('프롬프트에 삽입됨', 'success');
}

function wcRenderTree(tree) {
  if (wildcardManagerPanel) wildcardManagerPanel.renderTree(tree);
}

function wcRenderEditor(path, content) {
  if (wildcardManagerPanel) wildcardManagerPanel.renderEditor(path, content);
}

function wcToggleEdit() {
  if (wildcardManagerPanel) wildcardManagerPanel.toggleEdit();
}

function wcCancelEdit() {
  if (wildcardManagerPanel) wildcardManagerPanel.cancelEdit();
}

function wcSaveFile() {
  if (wildcardManagerPanel) wildcardManagerPanel.saveFile();
}

function wcDeleteFile() {
  if (wildcardManagerPanel) wildcardManagerPanel.deleteFile();
}

function wcAddEntry() {
  if (wildcardManagerPanel) wildcardManagerPanel.addEntry();
}

function wcShowPreview(name, result) {
  if (wildcardManagerPanel) wildcardManagerPanel.showPreview(name, result);
}

function wcPromptNewFile() {
  if (wildcardManagerPanel) wildcardManagerPanel.promptNewFile();
}

function wcCloseEditor() {
  if (wildcardManagerPanel) wildcardManagerPanel.closeEditor();
}

function wcToggleFolder(element) {
  if (wildcardManagerPanel) wildcardManagerPanel.toggleFolder(element);
}

function wcOpenFile(element) {
  if (wildcardManagerPanel) wildcardManagerPanel.openFile(element);
}

function wcOpenFolder() {
  if (wildcardManagerPanel) wildcardManagerPanel.openFolder();
}

// ---- Image upload helper ----
function pasteModuleImage(moduleId) {
  if (imageModulePanels) imageModulePanels.pasteImage(moduleId);
}

function uploadModuleImage(moduleId, file) {
  if (imageModulePanels) imageModulePanels.uploadImage(moduleId, file);
}

// NAI .naiv4vibe / .naiv4vibebundle 가져오기: 파일(JSON 텍스트)을 읽어 백엔드로 전송.
// 백엔드가 사전 인코딩을 per-model 스토리지에 기록(Anlas 0) 후 [toast, storage_list] 반환 →
// Storage 브라우저가 즉시 갱신된다.
function importVibeFile(file) {
  if (!file) return;
  const send = text => {
    if (text && text.trim()) setModuleParam('vibe_transfer', 'import_vibe_file', text);
  };
  if (typeof file.text === 'function') {
    file.text().then(send).catch(err => console.error('Vibe import read failed', err));
  } else {
    const reader = new FileReader();
    reader.onload = () => send(String(reader.result || ''));
    reader.onerror = () => console.error('Vibe import read failed');
    reader.readAsText(file);
  }
}

// Vibe Storage 아이템 우클릭 메뉴: 위치 열기 / 삭제. 백엔드 set_param으로 위임.
function closeVibeStorageMenu() {
  document.getElementById('vibeStorageMenu')?.remove();
}
function showVibeStorageMenu(event, model, fileHash) {
  if (event) event.preventDefault();
  closeVibeStorageMenu();
  const menu = document.createElement('div');
  menu.id = 'vibeStorageMenu';
  menu.style.cssText = 'position:fixed;z-index:99999;min-width:140px;padding:4px;'
    + 'background:var(--bg-panel,#1a1830);border:1px solid var(--border-dim,#3a3550);'
    + 'border-radius:6px;box-shadow:0 6px 20px rgba(0,0,0,0.5);font-family:var(--font-mono,monospace)';
  const btn = 'display:block;width:100%;text-align:left;background:none;border:none;'
    + 'padding:7px 10px;font-size:12px;cursor:pointer;border-radius:4px';
  menu.innerHTML = `
    <button type="button" data-act="open" style="${btn};color:#e8e6f0">위치 열기</button>
    <button type="button" data-act="delete" style="${btn};color:#ff8a8a">삭제</button>`;
  document.body.appendChild(menu);
  const w = menu.offsetWidth || 150;
  const h = menu.offsetHeight || 80;
  menu.style.left = Math.max(4, Math.min(event.clientX, window.innerWidth - w - 4)) + 'px';
  menu.style.top = Math.max(4, Math.min(event.clientY, window.innerHeight - h - 4)) + 'px';
  menu.addEventListener('click', ev => {
    const act = ev.target && ev.target.dataset ? ev.target.dataset.act : '';
    if (act === 'open') {
      setModuleParam('vibe_transfer', 'open_location', model + '|' + fileHash);
    } else if (act === 'delete') {
      if (window.confirm('이 Vibe를 Storage에서 삭제할까요?')) {
        setModuleParam('vibe_transfer', 'delete_storage', model + '|' + fileHash);
      }
    }
    closeVibeStorageMenu();
  });
  setTimeout(() => document.addEventListener('click', closeVibeStorageMenu, {once: true}), 0);
}

// ---- Slider debounce for image modules ----
function onModSlider(moduleId, key, value) {
  if (imageModulePanels) imageModulePanels.onSlider(moduleId, key, value);
}

function onVibeRefStrengthDraft(index, value, source = '') {
  if (imageModulePanels) imageModulePanels.updateVibeRefStrengthDraft(index, value, source);
}

function commitVibeRefStrength(index, value) {
  if (imageModulePanels) imageModulePanels.commitVibeRefStrength(index, value);
}

function onVibeIeDraft(index, value) {
  if (imageModulePanels) imageModulePanels.updateVibeIeDraft(index, value);
}

function commitVibeIeDraft(index, value) {
  if (imageModulePanels) imageModulePanels.commitVibeIeDraft(index, value);
}

function selectVibeEncoding(index, ieValue) {
  if (imageModulePanels) imageModulePanels.selectVibeEncoding(index, ieValue);
}

function encodeVibeFrame(index) {
  if (imageModulePanels) imageModulePanels.encodeVibeFrame(index);
}

// ---- Character Reference module ----
function renderCharacterReference(m) {
  if (imageModulePanels) imageModulePanels.renderCharacterReference(m);
}

// ---- Vibe Transfer module ----
function renderVibeTransfer(m) {
  if (imageModulePanels) imageModulePanels.renderVibeTransfer(m);
}

function openVibeClusterPanel() {
  if (imageModulePanels) imageModulePanels.openVibeClusterPanel();
}

function openVibeClusterListPanel() {
  if (imageModulePanels) imageModulePanels.openVibeClusterListPanel();
}

function closeVibeClusterPanel() {
  if (imageModulePanels) imageModulePanels.closeVibeClusterPanel();
}

function closeVibeClusterSavePanel() {
  if (imageModulePanels) imageModulePanels.closeVibeClusterSavePanel();
}

function saveVibeCluster() {
  if (imageModulePanels) imageModulePanels.saveVibeCluster();
}

function pasteVibeClusterThumbnail(targetId = '') {
  if (imageModulePanels) imageModulePanels.pasteVibeClusterThumbnail(targetId);
}

function setVibeClusterSaveThumbnail(file) {
  if (imageModulePanels) imageModulePanels.setVibeClusterSaveThumbnail(file);
}

function toggleVibeClusterLoadMenu(id, event) {
  if (imageModulePanels) imageModulePanels.toggleVibeClusterLoadMenu(id, event);
}

function toggleVibeClusterManageMenu(id, event) {
  if (imageModulePanels) imageModulePanels.toggleVibeClusterManageMenu(id, event);
}

function loadVibeCluster(id, mode) {
  if (imageModulePanels) imageModulePanels.loadVibeCluster(id, mode);
}

function renameVibeCluster(id) {
  if (imageModulePanels) imageModulePanels.renameVibeCluster(id);
}

function deleteVibeCluster(id) {
  if (imageModulePanels) imageModulePanels.deleteVibeCluster(id);
}

function chooseVibeClusterThumbnail(id) {
  if (imageModulePanels) imageModulePanels.chooseVibeClusterThumbnail(id);
}

function updateVibeClusterThumbnailFromFile(id, file) {
  if (imageModulePanels) imageModulePanels.updateVibeClusterThumbnailFromFile(id, file);
}

function vibeClusterThumbTarget() {
  return imageModulePanels ? imageModulePanels.vibeClusterThumbTargetValue() : '';
}

// ---- Img2Img module ----
function renderImg2Img(m) {
  const mode = String(m?.mode || '').toLowerCase();
  const title = mode === 'inpaint' ? 'Inpaint' : 'Img2Img';
  if (currentModuleId === 'img2img' && moduleTitle) moduleTitle.textContent = title;
  if (modulePopup) modulePopup.classList.toggle('module-popup-inpaint', mode === 'inpaint');
  if (isDetachedModule && detachedModuleId === 'img2img') {
    document.title = `NAIA Module - ${title.toLowerCase()}`;
  }
  if (img2imgPanel) img2imgPanel.render(m);
}

function updateImg2ImgResumeButton(state) {
  const button = document.getElementById('img2imgResumeBtn');
  const dock = document.getElementById('img2imgResumeDock');
  if (!button) return;
  const status = String(state?.generation_status || 'idle');
  const mode = String(state?.mode || 'img2img').toLowerCase();
  const retryable = !!state?.active && (mode !== 'inpaint' || !!state?.has_mask);
  const hasSubmission = !['', 'idle', 'inactive', 'submitting'].includes(status);
  // ⚠️ V5 캔버스에서는 이 dock 을 띄우지 않는다(사용자 지정 2026-08-26: "V5에서는
  //    해당 연결을 단선"). 캔버스 도크에 편집/결과 보기/세션 닫기가 이미 있고, 이 알약은
  //    **뷰어 아래 가운데** - 캔버스 도크와 같은 자리다. 게다가 누르면 옛 img2img 팝업이
  //    열려 인페인트 경로가 둘로 갈린다.
  const canvasPath = !!state?.canvas_supported && !inpaintCanvasFailed;
  // ⚠️ 제출 전이어도 **팝업이 닫혀 있으면** 띄운다. 예전에는 생성을 한 번 보낸 뒤에만 떠서,
  //    마스크를 그리거나 값을 바꾼 뒤 팝업 X 로 닫으면 세션은 서버에 살아 있는데 다시 열
  //    길도 닫을 길도 화면에 없었다 - 새 인페인트는 "먼저 [세션 닫기]" 로 거절돼 NAIA 를
  //    껐다 켜야 풀렸다(사용자 제보 2026-11-14: 4.5 인페인트 → 마스크 → 우상단 X).
  const surfaceOpen = currentModuleId === 'img2img'
    || (isDetachedModule && detachedModuleId === 'img2img');
  if (dock) dock.hidden = canvasPath || !((retryable && hasSubmission) || (!!state?.active && !surfaceOpen));
  const label = mode === 'inpaint' ? 'Inpaint' : 'Img2Img';
  const ico = document.createElement('span');
  ico.className = 'img2img-resume-ico';
  ico.textContent = mode === 'inpaint' ? '🖌' : '🎨';
  const txt = document.createElement('span');
  txt.textContent =
    status === 'queued' || status === 'running' ? `${label} 생성 중…`
    : status === 'completed_with_errors' ? `${label} 일부 실패 · 재시도`
    : status === 'error' ? `${label} 실패 · 재시도`
    : hasSubmission ? `${label} 재시도`
    : `${label} 이어서`;
  button.replaceChildren(ico, txt);
  button.dataset.status = status;
  button.title = status === 'running' || status === 'queued'
    ? '현재 생성 세션과 마스크를 다시 열기 (생성 완료 후 재시도 가능)'
    : '현재 소스와 마스크를 유지한 채 다시 열기';
  if (!state?.active) lastAutoHiddenImg2ImgSubmission = '';
}

/** 팝업이 열리고 닫힐 때 재개 dock 을 캐시된 세션으로 다시 판정한다. */
function refreshImg2ImgResumeDock() {
  const cached = moduleStateCache.get('img2img');
  if (cached) updateImg2ImgResumeButton(cached);
}

/** 이미 받은 것보다 낮은 순번의 img2img 상태인가. 옛 서버(순번 없음)의 상태는 늘 받는다. */
function isStaleImg2ImgState(message) {
  const revision = Number(message?.session_revision);
  if (!Number.isFinite(revision) || revision <= 0) return false;
  if (revision < img2imgRevisionSeen) return true;
  img2imgRevisionSeen = revision;
  return false;
}

function onImg2ImgGenerationState(message) {
  if (!message) return;
  if (isStaleImg2ImgState(message)) return;
  const cached = moduleStateCache.get('img2img');
  const sameSession = cached
    && (!message.window_id || Number(cached.window_id) === Number(message.window_id));
  if (sameSession) {
    const merged = {...cached, ...message, type: 'module_state', module_id: 'img2img'};
    moduleStateCache.set('img2img', merged);
    if (currentModuleId === 'img2img') renderImg2Img(merged);
    // ⚠️ **V5 캔버스는 모듈 팝업이 아니라 Result 안에 산다** - 바로 위 `currentModuleId`
    //    검사에 안 걸린다. 그런데 생명주기(제출/큐/실행/완료)는 **이 타입으로만**
    //    온다(`module_state` 는 이미지·마스크까지 실어 무거워 안 보낸다). 여기서
    //    넘겨주지 않으면 완료가 패널에 영영 안 닿아, 그림은 돌아왔는데도
    //    "앞선 요청이 끝나기를 기다리는 중" 이 안 풀린다(실측 2026-08-28).
    //    `lifecycle_only` 는 자동 마스킹 알림을 이 길이 삼키지 않게 하는 표식이다.
    inpaintCanvasControl?.handleModuleState?.({...merged, lifecycle_only: true});
  }
  updateImg2ImgResumeButton(message);

  const submissionId = String(message.generation_submission_id || '');
  if (message.generation_status !== 'queued'
    || !submissionId
    || submissionId === lastAutoHiddenImg2ImgSubmission) return;
  lastAutoHiddenImg2ImgSubmission = submissionId;
  if (isDetachedModule && detachedModuleId === 'img2img') {
    window.close();
    return;
  }
  if (currentModuleId === 'img2img' && modulePopup.classList.contains('open')) {
    closeModule();
  }
  switchRightTab('result');
}

function resumeImg2ImgSession() {
  // V5 는 팝업이 아니라 Result 안 캔버스다 - 여기로 들어오는 길이 남아 있더라도
  // 옛 팝업을 열지 않는다.
  const cached = moduleStateCache.get('img2img');
  if (cached?.canvas_supported && inpaintCanvasControl) { inpaintCanvasControl.revealForSession?.(); return; }
  openModule('img2img', {forceOpen: true});
}

function dismissImg2ImgResume() {
  // 재개 dock 의 X — 세션을 정리(닫기)한다. 백엔드가 inactive img2img 상태를
  // 브로드캐스트하면 dock 이 확정 숨김되지만, 즉시성 위해 낙관적으로 먼저 숨긴다.
  const dock = document.getElementById('img2imgResumeDock');
  if (dock) dock.hidden = true;
  lastAutoHiddenImg2ImgSubmission = '';
  if (!img2imgClose()) refreshImg2ImgResumeDock();
}

function img2imgSlider(key, value) {
  if (img2imgPanel) img2imgPanel.slider(key, value);
}

function img2imgRepeat(value) {
  if (img2imgPanel) img2imgPanel.repeat(value);
}

function img2imgResize1mp(checked) {
  if (img2imgPanel) img2imgPanel.resize1mp(checked);
}

function img2imgText(key, value) {
  if (img2imgPanel) img2imgPanel.text(key, value);
}

function img2imgAddCharacter() {
  if (img2imgPanel) img2imgPanel.addCharacter();
}

function img2imgRemoveCharacter(index) {
  if (img2imgPanel) img2imgPanel.removeCharacter(index);
}

function img2imgSetCharacterActive(index, checked) {
  if (img2imgPanel) img2imgPanel.setCharacterActive(index, checked);
}

function img2imgGenerate() {
  if (img2imgPanel) img2imgPanel.generate();
}

function img2imgClose() {
  return img2imgPanel ? img2imgPanel.close() !== false : false;
}

function img2imgOpenMaskEditor() {
  if (img2imgPanel) img2imgPanel.openMaskEditor();
}

function img2imgCloseMaskEditor() {
  if (img2imgPanel) img2imgPanel.closeMaskEditor();
}

function img2imgMaskBrush(value) {
  if (img2imgPanel) img2imgPanel.maskBrush(value);
}

function img2imgMaskMode(mode) {
  if (img2imgPanel) img2imgPanel.setMaskMode(mode);
}

function img2imgApplyMask() {
  if (img2imgPanel) img2imgPanel.applyMask();
}

function img2imgClearMask() {
  if (img2imgPanel) img2imgPanel.clearMask();
}

// ---- Storage view ----
function requestStorage(moduleId) {
  if (imageModulePanels) imageModulePanels.requestStorage(moduleId);
}

function onStorageList(m) {
  if (imageModulePanels) imageModulePanels.onStorageList(m);
}

function renderCharRefStorage(m) {
  if (imageModulePanels) imageModulePanels.renderCharRefStorage(m);
}

function applyCharRefStorage(fileHash) {
  if (imageModulePanels) imageModulePanels.applyCharRefStorage(fileHash);
}

// CR Storage 화면의 소스 탭 — 레퍼런스 보관함 / 캐릭터 에셋.


function renderVibeStorage(m) {
  if (imageModulePanels) imageModulePanels.renderVibeStorage(m);
}

function showVibeStorageTab(btn, model) {
  if (imageModulePanels) imageModulePanels.showVibeStorageTab(btn, model);
}

function applyVibeStorage(model, fileHash, ieValue) {
  if (imageModulePanels) imageModulePanels.applyVibeStorage(model, fileHash, ieValue);
}

// ---- Search system ----
const searchCountEl = $('searchCount');
const DEFAULT_RATING_STATE = {g: true, s: true, q: true, e: false};

function getRatingStateSnapshot() {
  return searchPanelControl ? searchPanelControl.getRatingState() : DEFAULT_RATING_STATE;
}

function getActiveRatings() {
  const state = getRatingStateSnapshot();
  return Object.keys(state).filter(key => state[key]);
}

function setRatingsFromList(ratings) {
  if (searchPanelControl) searchPanelControl.setRatingsFromList(ratings);
}

function _computeLocalFilteredCount() {
  return searchPanelControl ? searchPanelControl.computeLocalFilteredCount() : null;
}

function toggleRating(r) {
  if (searchPanelControl) searchPanelControl.toggleRating(r);
}

function onFilterReset(m) {
  if (searchPanelControl) searchPanelControl.onFilterReset(m);
  tagSurfaceLock.end('tagfilter');
}

function onRatingUpdate(m) {
  if (searchPanelControl) searchPanelControl.onRatingUpdate(m);
}

function syncRatingButtons() {
  if (searchPanelControl) searchPanelControl.syncRatingButtons();
}

function updateSearchCount(count) {
  if (searchPanelControl) searchPanelControl.updateSearchCount(count);
}

// 검색 데이터 증분이 남아 있는지 **한 번만** 알린다.
//
// ⚠️ 받기 버튼은 Prompt 패널 안에 있다. 그 패널을 열 이유가 없는 사용자는 새 데이터가
//    있다는 사실 자체를 모른다 - 시작할 때 한 번 말해 준다. 시점은 "이전 태그 데이터가
//    다 올라온 뒤"(아래 pool ready)라야 한다. 그전에 띄우면 로딩 토스트에 묻힌다.
let tagDatasetUpdateNoticeDone = false;
function noticeTagDatasetUpdateOnce() {
  if (tagDatasetUpdateNoticeDone) return;
  tagDatasetUpdateNoticeDone = true;
  // pool ready 가 방금 자기 토스트를 지운다 - 조금 뒤에 말한다.
  setTimeout(async () => {
    try {
      const res = await fetch('/api/install-manager', {cache: 'no-store'});
      if (!res.ok) return;                       // 원격 브라우저에는 설치 관리자가 없다
      const data = await res.json();
      // 베이스가 준비된 사용자에게만. 베이스부터 받아야 하는 사람에게 증분을 권하면
      // 1.4GB 를 건너뛰고 275MB 만 받아 반쪽 코퍼스가 된다.
      if (!data?.tag_archive?.ready) return;
      if (!data?.tag_archive_increment || data.tag_archive_increment.ready) return;
      showToast('검색 데이터 업데이트가 있습니다 — 좌상단 Prompt 버튼을 누르세요.', 'success');
    } catch (_) { /* 조용히 - 알림이 안 뜬다고 앱이 멈출 이유는 없다 */ }
  }, 1500);
}

// 첫 설치의 첫 풀에 Tag Filter "1girl, solo" 가 걸렸다(백엔드 core/first_run_state) - 그 창을 한 번 연다
// (사용자 지정 2026-09-27). 풀을 다 읽은 뒤의 get_search_state 답에만 실려 온다.
function openFirstRunTagFilter() {
  searchQuickWindowReady.then(() => {
    if (searchQuickWindow) searchQuickWindow.showTagFilter({toggle: false});
  });
}

function onSearchState(m) {
  veilSearchState();
  if (m.workspace_changed && temporarySearchPreview?.hasPendingRestore()) m.preserve_local_workspace = true;
  // stale/superseded search_state(revision 가드 거부)는 pool 준비 완료가 아니므로 pool 잠금/
  // Random 게이트를 조기 해제하지 않는다 — newer 작업이 아직 진행 중(Codex NEW 선재 결함).
  const authoritative = searchPanelControl ? searchPanelControl.onSearchState(m) : true;
  if (authoritative === false) return;
  temporarySearchPreview?.afterSearchState(m);
  tagSurfaceLock.end('pool');   // completion of search / parquet load-merge / rating recompute / restore
  poolLoad.stop();              // authoritative 'pool ready' — clears load/reconstruct/filter gate + toast
  noticeTagDatasetUpdateOnce();
  if (m.first_run_tag_filter) openFirstRunTagFilter();
}

function onSearchProgress(m) {
  if (searchPanelControl) searchPanelControl.onSearchProgress(m);
  tagSurfaceLock.refresh();   // long archive scan still running — keep locked, re-arm safety
}

function onSearchLoading(m) {
  // Chunked pool load (startup temp parquet / custom load-merge): lock Tag/Tag
  // Filter with a '풀 로딩 N%' caption while it streams, release + refresh on done.
  if (m && m.loading) {
    const phase = m.phase === 'filter' ? 'filter' : 'load';
    const total = Number(m.total) || 0;
    const loaded = Number(m.loaded) || 0;
    // Authoritative pool-prepare state: persistent toast + robust Random gate.
    poolLoad.update(loaded, total, phase);
    // Also raise the tag-surface overlay + caption (for an open Search/Filter popup).
    tagSurfaceLock.begin('pool');
    tagSurfaceLock.refresh();
    if (phase === 'filter') {
      if (total > 0) {
        const pct = Math.min(100, Math.round((loaded / total) * 100));
        tagSurfaceLock.setCaption(`태그 필터 전처리 ${pct}% (${loaded.toLocaleString()} / ${total.toLocaleString()}행)`);
      } else {
        tagSurfaceLock.setCaption('태그 필터 적용 중…');
      }
    } else {
      if (total > 0) {
        const pct = Math.min(100, Math.round((loaded / total) * 100));
        tagSurfaceLock.setCaption(`풀 로딩 ${pct}% (${loaded.toLocaleString()} / ${total.toLocaleString()}행)`);
      } else {
        tagSurfaceLock.setCaption('풀 로딩 중…');
      }
      // Live-climb the toolbar 'Prompt: N' with rows read so far (settles to the
      // authoritative filtered count on the completion search_state). Direct DOM —
      // the search panel module may not be ready this early at startup.
      const countEl = document.getElementById('searchCount');
      if (countEl) countEl.textContent = String(loaded);
    }
    return;
  }
  // A phase finished (load or filter), but the pool isn't authoritatively ready
  // until the final search_state — hold the gate (no ungate gap between load →
  // reconstruct → filter). After a LOAD phase, fetch the state to drive the
  // reconstruct; after a FILTER phase the natural tag_filter_result→assign→
  // search_state flow completes it, so don't kick a redundant get_search_state
  // (which could trigger an extra reconstruct).
  const wasFilterPhase = poolLoad.curPhase() === 'filter';
  poolLoad.hold();
  tagSurfaceLock.setCaption('검색 풀 준비 중…');
  tagSurfaceLock.refresh();
  if (!wasFilterPhase && ws && ws.readyState === WebSocket.OPEN) {
    ws.send(JSON.stringify({type: 'get_search_state'}));
  }
}

function onBucketDates(m) {
  if (searchPanelControl) searchPanelControl.onBucketDates(m);
}

function renderSearch(m) {
  if (searchPanelControl) searchPanelControl.renderSearch(m);
}

function doSearch() {
  if (searchPanelControl) searchPanelControl.doSearch();
}

function loadParquet(filename) {
  if (searchPanelControl) searchPanelControl.loadParquet(filename);
}

function toggleSearchParquetMenu(event) {
  if (searchPanelControl) searchPanelControl.toggleParquetMenu(event);
}

function openSearchParquetUpload(action) {
  if (searchPanelControl) searchPanelControl.openParquetUpload(action);
}

function selectSearchParquetMode(mode) {
  if (searchPanelControl) searchPanelControl.selectParquetMode(mode);
}

function searchParquetAction(action) {
  if (searchPanelControl) searchPanelControl.runParquetAction(action);
}

function restoreSnapshot() {
  if (searchPanelControl) searchPanelControl.restoreSnapshot();
}

// ---- Refine (Depth Search) tab view (inside #modulePopup) ----
const refineView = $('refineView');

function getFloatingPanelWidth(panel) {
  if (panel === chunkPanel) return 420;
  if (panel === peDebugPanel) return 520;
  if (panel === pePresetManagePanel) return PE_AUX_WIDTHS.presetManage;
  if (panel?.classList?.contains('vibe-cluster-popover')) return 560;
  if (panel?.classList?.contains('vibe-cluster-save-popover')) return 560;
  if (panel?.classList?.contains('wc-editor-popup')) return 560;
  return 420;
}

function positionFloatingPanel(panel, anchorEl = modulePopup) {
  if (!panel || !panel.classList.contains('open')) return;

  const vv = window.visualViewport;
  const viewportTop = vv ? vv.offsetTop : 0;
  const viewportLeft = vv ? vv.offsetLeft : 0;
  const viewportWidth = vv ? vv.width : window.innerWidth;
  const viewportHeight = vv ? vv.height : window.innerHeight;
  const desktopLayout = isDesktopLayout();
  const margin = desktopLayout ? 16 : 12;
  const sideMargin = 12;
  const minWidth = Math.min(320, Math.max(260, viewportWidth - sideMargin * 2));
  const preferredWidth = Math.min(getFloatingPanelWidth(panel), viewportWidth - sideMargin * 2);

  panel.style.right = 'auto';
  panel.style.bottom = 'auto';

  if (!desktopLayout) {
    const width = Math.max(minWidth, preferredWidth);
    panel.style.left = `${viewportLeft + sideMargin}px`;
    panel.style.top = `${viewportTop + sideMargin}px`;
    panel.style.width = `${width}px`;
    panel.style.maxWidth = `${viewportWidth - sideMargin * 2}px`;
    panel.style.maxHeight = `${Math.max(220, viewportHeight - sideMargin * 2)}px`;
    return;
  }

  // 기준은 모듈 팝업(.open) 이거나 떠 있는 창(.dragpanel - hidden 으로 여닫는다, PE 창)이다.
  const anchorShown = anchorEl && (anchorEl.classList.contains('open')
    || (anchorEl.classList.contains('dragpanel') && !anchorEl.hidden));
  const anchorRect = anchorShown ? anchorEl.getBoundingClientRect() : null;
  const fallbackWidth = Math.min(preferredWidth, viewportWidth - sideMargin * 2);

  if (!anchorRect) {
    panel.style.left = `${Math.max(viewportLeft + sideMargin, viewportLeft + viewportWidth - fallbackWidth - sideMargin)}px`;
    panel.style.top = `${viewportTop + sideMargin}px`;
    panel.style.width = `${fallbackWidth}px`;
    panel.style.maxWidth = `${viewportWidth - sideMargin * 2}px`;
    panel.style.maxHeight = `${Math.max(220, viewportHeight - sideMargin * 2)}px`;
    return;
  }

  const availableRight = viewportLeft + viewportWidth - sideMargin - (anchorRect.right + margin);
  const availableLeft = anchorRect.left - viewportLeft - sideMargin - margin;
  let width = Math.min(preferredWidth, Math.max(minWidth, availableRight));
  let left = anchorRect.right + margin;

  if (availableRight < minWidth && availableLeft > availableRight) {
    width = Math.min(preferredWidth, Math.max(minWidth, availableLeft));
    left = Math.max(viewportLeft + sideMargin, anchorRect.left - margin - width);
  } else {
    left = Math.min(left, viewportLeft + viewportWidth - sideMargin - width);
  }

  const top = Math.max(viewportTop + sideMargin, anchorRect.top);
  panel.style.left = `${left}px`;
  panel.style.top = `${top}px`;
  panel.style.width = `${width}px`;
  panel.style.maxWidth = `${viewportWidth - sideMargin * 2}px`;
  panel.style.maxHeight = `${Math.max(220, viewportHeight - (top - viewportTop) - sideMargin)}px`;
}

/** PE 보조 창 여섯이 붙는 자리 - PE 창(떠 있는 창, 결정 D4 = A). 떼어 낸 창에서는 예전처럼 모듈 팝업. */
function peAuxAnchor() {
  return peUsesWindow && promptEngineeringWindow ? promptEngineeringWindow.el : modulePopup;
}

/** PE 보조 창 여섯을 기준 옆에 다시 앉힌다(열린 것만 - 닫힌 것은 positionFloatingPanel 이 건너뛴다).
 *  떠 있는 창에 담긴 것은 건너뛴다 - 그 창이 PE 창을 스스로 따라간다(draggablePanel 의 부모 따라가기). */
function relayoutPromptEngineeringPopups() {
  const anchor = peAuxAnchor();
  [pePresetAddPanel, pePresetManagePanel, peE621Panel, peDanbooruPanel, peOllamaBoostPanel, peDebugPanel]
    .forEach(panel => { if (!peAuxInWindow(panel)) positionFloatingPanel(panel, anchor); });
}

/** 이 보조 팝업이 떠 있는 창에 담겨 있나(openPeAuxWindow 가 옮겨 담는다). */
function peAuxInWindow(panel) {
  return Boolean(panel && panel.closest && panel.closest('.dragpanel'));
}

// 보조 창의 처음 높이. e621은 v2의 태그 상한과 저장 버튼까지 보이게 한다.
// Setting & Preview · Manage 는 내용이 길어(879 · 972) 창 안에서 구른다. 크기는 사용자가 잡을 수 있다.
const PE_AUX_HEIGHTS = {presetAdd: 300, e621: 560, ollamaBoost: 480, danbooru: 560, presetManage: 760, debug: 620};
// 처음 너비 - 다른 창은 420. Setting & Preview 도 420(사용자 지시 2026-10-15 "너무 넓다" - 붙는 팝업 시절 520 은 행 오른쪽이
// 비었다. 420 아래로는 Auto Hide 칩 줄이 한 줄 더 접힌다 - 실측). Manage 는 프리셋 표라 520 그대로.
const PE_AUX_WIDTHS = {presetManage: 900};

// 보조 창의 × = 그 창의 닫기 함수(상태 정리 - 프리셋 추가는 보류해 둔 모델 변경도 버린다).
const PE_AUX_CLOSERS = {
  presetAdd: () => closePePresetAddPanel(),
  presetManage: () => closePePresetManagePanel(),
  e621: () => closePeE621Panel(),
  danbooru: () => closePeDanbooruPanel(),
  ollamaBoost: () => closePeOllamaBoostPanel(),
  debug: () => closePeDebugPanel(),
};

/** PE 보조 창을 떠 있는 창으로 연다(사용자 지시 2026-10-15 - 이벤트 맵 창과 같은 껍데기 · PE 창을 따라간다).
 *  떼어 낸 창(peUsesWindow = false)이나 PE 창이 아직 없으면 false - 예전 붙는 팝업으로 간다. */
function openPeAuxWindow(key, panel) {
  if (!peUsesWindow || !promptEngineeringWindow || !panel) return false;
  const title = panel.querySelector('.module-popup-title')?.textContent?.trim() || '';
  return promptEngineeringWindow.openAux(key, panel, {
    title,
    width: PE_AUX_WIDTHS[key] || 420,
    height: PE_AUX_HEIGHTS[key] || 620,
    onClose: () => { if (promptEngineeringPopups?.isOpen(key)) PE_AUX_CLOSERS[key]?.(); },
  });
}

function relayoutFloatingPanels() {
  if (chunkPanelControl) chunkPanelControl.relayout();
  relayoutPromptEngineeringPopups();
  if (wildcardManagerPanel) wildcardManagerPanel.relayout();
  if (imageModulePanels) imageModulePanels.relayoutVibeClusterPanel();
}

// 심층 검색 화면이 Search 창의 층으로 옮겨졌나(창 모듈이 #refineView 를 가져간다). 옮겨졌으면 모듈
// 팝업을 건드리지 않는다 - 예전 refine-mode(팝업을 통째로 심층검색으로 바꾸던 방식)는 창이 없을 때만.
function refineInWindow() {
  return Boolean(refineView && refineView.closest('.dragpanel'));
}

function refineEnterMode() {
  if (refineInWindow()) return;
  // 검색이 창으로 떠난 뒤로 심층검색은 모듈이 없어도 팝업을 직접 연다.
  modulePopup.classList.add('open', 'refine-mode');
}

function refineExitMode() {
  if (refineInWindow()) return;
  modulePopup.classList.remove('refine-mode');
  if (!currentModuleId) modulePopup.classList.remove('open');
}

function openRefine() {
  // 심층 검색 = Search 창의 세 번째 층. 창을 그 층으로 연다(층이 보이면 onLayerShown 이 준비한다).
  if (searchQuickWindow) { searchQuickWindow.showRefine(); return; }
  if (refinePanelControl) refinePanelControl.open();
}

function closeRefine() {
  if (refinePanelControl) refinePanelControl.close();
}

function refineBack() {
  if (refineInWindow() && searchQuickWindow) { searchQuickWindow.showSearch(); return; }
  closeRefine();
}

function refineSample() {
  if (refinePanelControl) refinePanelControl.refineSample();
}

function refineGenerate() {
  if (refinePanelControl) refinePanelControl.refineGenerate();
}

function onDepthState(m) {
  if (refinePanelControl) refinePanelControl.onDepthState(m);
}

function onDepthSample(m) {
  if (refinePanelControl) refinePanelControl.onDepthSample(m);
}

function depthFilter() {
  if (refinePanelControl) refinePanelControl.depthFilter();
}

function depthAction(action) {
  if (refinePanelControl) refinePanelControl.depthAction(action);
}

// ---- Tag search (KR/EN) ----
const tagSearchInput = $('tagSearchInput');
const tagSearchResults = $('tagSearchResults');
function fireTagSearch() {
  if (tagSearchController) tagSearchController.fireSearch();
}

function onTagSearchResult(m) {
  // Tag Search 팝업이 열려 있으면 그쪽이 먹는다. 옛 `#tagSearchBar` 컨트롤러는
  // 그 바가 `display:none` 하드 숨김이라 사실상 죽어 있지만, 배선을 걷어내는 것보다
  // 뒤로 두는 편이 폭발 반경이 작다.
  if (tagSearchPopup && tagSearchPopup.onResult(m)) return;
  if (tagSearchController) tagSearchController.onResult(m);
}

/** Tag Search 창이 고른 태그를 프롬프트 끝 커서 자리에 넣는다.
 *  옛 `tagSearch.mjs` 의 삽입 규약을 그대로 따른다 - 스크롤 복원까지 포함해서다
 *  (긴 프롬프트에서 value 재대입이 scrollTop 을 0 으로 되돌린다). */
function insertTagIntoPrompt(tag) {
  const clean = String(tag || '').trim();
  if (!clean || !promptEdit) return false;
  const current = promptEdit.value;
  const start = promptEdit.selectionStart != null ? promptEdit.selectionStart : current.length;
  const st = promptEdit.scrollTop;
  const sl = promptEdit.scrollLeft;
  const before = current.substring(0, start);
  const needSep = before.length > 0 && !before.endsWith(', ') && !before.endsWith(',')
    && before.trim().length > 0;
  const sep = needSep ? ', ' : '';
  promptEdit.value = before + sep + clean + ', ' + current.substring(start);
  promptEdit.focus({preventScroll: true});
  const newPos = start + sep.length + clean.length + 2;
  promptEdit.selectionStart = promptEdit.selectionEnd = newPos;
  promptEdit.scrollTop = st;
  promptEdit.scrollLeft = sl;
  onPromptAuthoredEdit();
  return true;
}

function insertTag(tag) {
  if (tagSearchController) tagSearchController.insertTag(tag);
}

// 이벤트 맵 단순 검색 모드의 [삽입](사용자 지시 2026-10-14): **마지막으로 초점이 있던 프롬프트 칸**(메인 · 캐릭터 · 네거티브
// 같은 글 칸)의 커서 자리에 ', 태그'. 이벤트 맵 · S 창 안의 칸(검색 · 영구 제외)은 세지 않는다 - 단추를 누르면 초점이
// 그쪽으로 가기 때문에 '지금 초점' 이 아니라 '마지막 프롬프트 칸' 을 쓴다.
let lastPromptField = null;
document.addEventListener('focusin', event => {
  const el = event.target;
  if (el instanceof HTMLTextAreaElement && !el.readOnly && !el.closest('.em-window, .st-window, .em-overlay')) lastPromptField = el;
}, true);
function insertTagAtLastPromptCursor(tag) {
  const clean = String(tag || '').trim();
  const field = lastPromptField && document.body.contains(lastPromptField) ? lastPromptField : promptEdit;
  if (!clean || !field) return false;
  const value = field.value;
  const start = field.selectionStart != null ? field.selectionStart : value.length;
  const end = field.selectionEnd != null ? field.selectionEnd : start;
  const before = value.slice(0, start), after = value.slice(end);
  const head = before.trim() && !/,\s*$/.test(before) ? `${before.replace(/\s+$/, '')}, ` : before;
  const tail = after.trim() && !/^\s*,/.test(after) ? `, ${after.replace(/^\s+/, '')}` : after;
  const st = field.scrollTop;
  field.value = head + clean + tail;
  const pos = head.length + clean.length;
  field.focus({ preventScroll: true });
  field.selectionStart = field.selectionEnd = pos;
  field.scrollTop = st;
  // 메인 칸은 insertTagIntoPrompt 와 같은 길(onPromptAuthoredEdit), 다른 칸은 input 이벤트로 제 상태를 고치게 한다.
  if (field === promptEdit) onPromptAuthoredEdit();
  else field.dispatchEvent(new Event('input', { bubbles: true }));
  return true;
}

// ---- Tag tooltip + Autocomplete system ----
const fmtCount = n => n >= 1e6 ? (n/1e6).toFixed(1)+'M' : n >= 1e3 ? (n/1e3).toFixed(0)+'k' : String(n);
const CAT_COLORS = { artist: '#d4736a', copyright: '#a87fd4', character: '#6abf7b', e621: '#d4c36a', wildcard: '#6ac4d4', vibe_cluster: '#9d8bff',
  ref_folder: '#e0a96d', ref_wild: '#e0a96d', ref_item: '#f0c38e' };
function catStyle(cat) { return cat && CAT_COLORS[cat] ? ` style="color:${CAT_COLORS[cat]}"` : ''; }

let tagAssist = null;
const pendingTagAssistBinds = [];

function getTagTooltip() {
  return tagAssist ? tagAssist.getTooltip() : $('tagTooltip');
}

function getTagAssistTarget() {
  return tagAssist ? tagAssist.getAcTarget() : null;
}

/** 자동완성 드롭다운이 실제로 열려 있는가. tagAssist 는 tagTooltip 을 ac-mode 로 재사용한다.
 *  (acTarget 은 드롭다운을 닫아도 남아 있어 '열림' 판정에 쓸 수 없다.) */
function isTagAutocompleteOpen() {
  const tooltip = $('tagTooltip');
  return !!tooltip && tooltip.classList.contains('open') && tooltip.classList.contains('ac-mode');
}

function positionTagTooltip() {
  if (tagAssist) tagAssist.positionTagTooltip();
}

function renderPromptInfoHtml(label, text) {
  if (tagAssist) return tagAssist.renderPromptInfoHtml(label, text);
  return `<div class="pf-island"><span class="pf-label">${escHtml(label)}</span>` +
    `<span class="generation-info-tags">${escHtml(text)}</span></div>`;
}

function lookupPromptInfoTag(tag, options = {}) {
  if (tagAssist) tagAssist.lookupPromptInfoTag(tag, options);
}

function bindTagAssist(textarea, options = {}) {
  if (!textarea) return;
  if (tagAssist) {
    tagAssist.bindTagAssist(textarea, options);
    return;
  }
  pendingTagAssistBinds.push([textarea, options]);
}

function onTagLookupResult(m) {
  if (tagAssist) tagAssist.onTagLookupResult(m);
}

function onAutocompleteResult(m) {
  if (tagAssist) tagAssist.onAutocompleteResult(m);
}

function _fireModuleOninput(el) {
  // 실제 버블링 input 이벤트를 디스패치한다 — 인라인 oninput 속성과 document 레벨
  // 리스너(스토리텔러 스텝 카드의 검증 무효화 등)가 사용자 타이핑과 동일하게 반응.
  // 과거엔 인라인 oninput만 수동 호출해서 자동완성의 프로그램적 값 변경이 검증 ✓를
  // stale로 남기는 부류의 버그가 반복됐다(Codex 리뷰 F1).
  el.dispatchEvent(new Event('input', {bubbles: true}));
}

// ---- 슬래시 명령 레지스트리 (사용자 지정 2026-09-13) ----
//
// 메인 프롬프트에서 `/` 를 치면 뜨는 인라인 엔트리가 **호출 시점에** 이 목록을 읽는다.
// 사람이 마우스로 하던 일(샘플러·해상도·토글)을 타이핑으로 한다. 나중에 에이전트도 같은
// 표면을 쓴다 - `window.naia.commands.run('sampler', 'euler_a')`. 그래서 실행은 전부 기존
// 손잡이(setParam · setOption · setResFlag · 밴드/프리셋 세터)를 부르지 화면을 흉내 내지 않는다.
//
// 명령 꼴: {name, aliases?, desc, run?() | choices?() → [{label, desc?, current?, run()}]}
//   choice.run() 이 {next: [...]} 를 돌려주면 엔트리가 안 닫히고 그 목록으로 이어진다.
function slashResolutionListChoices(resolutions) {
  const currentLabel = String(qResolution?.value || '');
  return (resolutions || []).map(label => ({
    label,
    current: label === currentLabel,
    run: () => {
      // 지정 해상도를 고르면 랜덤·자동 해상도는 **끈다**(사용자 지정) - 안 그러면 다음 생성이 덮어쓴다.
      setResFlag('random_resolution', false);
      setResFlag('auto_fit_resolution', false);
      setParam('resolution', label);
      showToast(`해상도 ${label}`, 'success');
    },
  }));
}

function slashResolutionChoices() {
  const mode = String(currentMode || modeSelect?.value || 'NAI').toUpperCase();
  const rnd = !!qRndRes?.classList.contains('on');
  const auto = !!qAutoRes?.classList.contains('on');
  const rows = [
    {label: 'rand+auto', desc: '랜덤 해상도 + 자동 해상도', current: rnd && auto,
      run: () => { setResFlag('random_resolution', true); setResFlag('auto_fit_resolution', true); showToast('Rnd Res + Auto Res', 'success'); }},
    {label: 'auto', desc: '자동 해상도(Auto Res)만', current: auto && !rnd,
      run: () => { setResFlag('random_resolution', false); setResFlag('auto_fit_resolution', true); showToast('Auto Res', 'success'); }},
    {label: 'random', desc: '랜덤 해상도(Rnd Res)만', current: rnd && !auto,
      run: () => { setResFlag('random_resolution', true); setResFlag('auto_fit_resolution', false); showToast('Rnd Res', 'success'); }},
  ];
  if (mode === 'NAI') {
    if (naiResolutionBands.length) {
      rows.push({label: 'Preset ▸', desc: naiResolutionBands.map(b => b.label).join(' · '),
        run: () => ({next: naiResolutionBands.map(band => ({
          label: band.label, desc: '',
          current: !!naiBandState.enabled && naiBandState.id === band.id,
          // 고르면 안 닫힌다: 밴드를 켜고 **그 밴드의 해상도 목록**으로 이어진다(사용자 지정).
          run: () => { setNaiResolutionBand(band.id); return {next: slashResolutionListChoices(band.resolutions)}; },
        }))}),
      });
    }
  } else {
    rows.push({label: 'Preset ▸', desc: RESOLUTION_PRESET_DEFS.map(p => p.label).join(' · '),
      run: () => ({next: RESOLUTION_PRESET_DEFS.map(preset => ({
        label: preset.label, desc: '',
        current: isResolutionPresetEnabled(mode) && activeResolutionPresetState(mode)?.preset === preset.id,
        run: () => { setResolutionPreset(mode, preset.id); return {next: slashResolutionListChoices(preset.resolutions)}; },
      }))}),
    });
  }
  rows.push(...slashResolutionListChoices(Array.from(qResolution?.options || []).map(o => o.value)));
  return rows;
}

function slashToggleCommand(name, key, title) {
  return {
    name, desc: () => `${title} ${getOptionChecked(key) ? '끄기' : '켜기'} (지금 ${getOptionChecked(key) ? 'ON' : 'OFF'})`,
    run: () => { const next = !getOptionChecked(key); setOption(key, next); showToast(`${title} ${next ? 'ON' : 'OFF'}`, 'success'); },
  };
}

// 셀렉트 하나를 그대로 선택지로(샘플러·스케줄러). ⚠️ **모델은 여기에 넣지 않는다**(사용자 지정) -
// 세션 중 모델 교체는 유료 인페인트를 엉뚱한 모델로 보낼 수 있어 setParam 도 목에서 막고 있다.
function slashSelectCommand(name, key, title) {
  const select = paramEls[key];
  return {
    name, desc: `${title} 바꾸기 (지금 ${select?.value || '-'})`,
    choices: () => Array.from(select?.options || []).map(o => ({
      label: o.value, desc: o.textContent !== o.value ? o.textContent : '', current: o.value === select.value,
      run: () => {
        select.value = o.value;
        // 샘플러는 PARAMS 칸과 같은 길
        if (key === 'sampler') { onSamplerSelectChange(o.value, {announce: title}); return; }
        setParam(key, o.value); showToast(`${title} ${o.value}`, 'success');
      },
    })),
  };
}

// 숫자 하나를 받는 명령(/step 23 · /cfg_scale 6.8 · /cfg_rescale 0.25). 범위는 PARAMS 탭 입력칸과 같다.
function slashNumberCommand(name, key, title, {min, max, integer = false, aliases = []} = {}) {
  const el = paramEls[key];
  const hint = `${min}~${max}${integer ? ' 정수' : ''} (지금 ${el?.value ?? '-'})`;
  return {
    name, aliases, desc: `${title} 값 지정 — /${name} 23 처럼 (지금 ${el?.value ?? '-'})`,
    arg: {type: 'number', min, max, integer, hint},
    run: value => { if (el) el.value = String(value); setParam(key, String(value)); showToast(`${title} ${value}`, 'success'); },
  };
}

// ---- /preset · /pe (사용자 지정 2026-09-13 2차) ----
function slashPeState() {
  return moduleStateCache.get('prompt_engineering') || lastPromptEngineeringState || {};
}
/** PE 모듈을 열고(이미 열려 있으면 그대로) 렌더가 끝난 뒤 그 칸에 초점을 준다. */
function slashFocusPeBox(id, after = null) {
  openModule('prompt_engineering', {forceOpen: true});
  let tries = 0;
  const tick = () => {
    const el = document.getElementById(id);
    if (el) {
      if (typeof after === 'function') { after(el); return; }
      el.focus();
      try { el.setSelectionRange(el.value.length, el.value.length); } catch (_) {}
      el.scrollIntoView({block: 'center'});
      return;
    }
    if (tries++ < 30) setTimeout(tick, 50);
  };
  tick();
}
// PE 의 Preprocessing 옵션 키·이름. ⚠️ `promptEngineeringPanel.mjs` 의 PP_OPTIONS 와 같은 목록이다 -
//    거기 항목이 늘면 여기도 늘려야 슬래시에서 보인다(패널이 내보내지 않아 복사해 둔다).
const SLASH_PE_OPTIONS = [
  ['remove_author', 'Remove Artist'], ['remove_work_title', 'Remove Work Title'],
  ['remove_character_name', 'Remove Character Name'], ['remove_character_features', 'Remove Char Features'],
  ['remove_clothes', 'Remove Clothing'], ['remove_clothing_event', 'Remove Clothing Events'],
  ['remove_color', 'Remove Color Tags'], ['remove_location_and_background_color', 'Remove Location/BG'],
  ['remove_expression', 'Remove Expression'], ['remove_pose_action', 'Remove Pose/Action'],
  ['remove_meta_tags', 'Remove Meta Tags'], ['remove_object_tags', 'Remove Object Tags'],
  ['remove_noise_tags', 'Remove Low-freq Tags'], ['closed_eyes_sync', 'Eye Composition Sync'],
  ['tag_implication_compression', 'Tag Implication'], ['category_annotation', 'Category Annotation'],
];
function slashPeOptionChoice(key, title) {
  const on = !!(slashPeState().preprocessing || {})[key];
  // 토글: 창이 안 닫히고 배경색이 바뀐다(사용자 지정) - 토스트는 안 띄운다.
  return {label: title, desc: '', current: on, toggle: true,
    run: () => { setPromptEngineeringOption(key, !on); return {stay: true}; }};
}
/** PE 칸 하나를 고치는 **유일한 길**. `/pe` 임시 편집창과 리모컨의 빠른 수정이 함께 쓴다.
 *  ⚠️ `stampedEdit` 는 낡은 편집 방지 도장이다 - 편집을 시작한 뒤 프리셋이 바뀌면 서버가
 *     그 값을 버릴 수 있게 한다. 이 규칙이 두 곳에 있으면 한쪽이 엉뚱한 프리셋에 쓴다. */
const PE_FIELD_ELEMENTS = {pre_prompt: 'modPrePrompt', post_prompt: 'modPostPrompt', auto_hide: 'modAutoHide'};
// PE 글칸을 고치는 화면이 넷이다(모듈 창 · `/pe` · 리모컨의 창 · 메인의 작은 창). **잠그지 않고 같은 글을 비춘다**
// (사용자 결정 2026-10-10): 어느 화면에서 고치든 열려 있는 다른 화면이 서버를 한 바퀴 돌기 전에 그 글을 본다.
// 읽기는 `peFieldText` 한 곳으로 - 모듈 창의 칸이 떠 있으면 그 칸이 가장 새 글이다(js/features/peFieldHub.mjs).
let peFieldHub = null;
import('./js/features/peFieldHub.mjs?v=20261010-review5')
  .then(({createPeFieldHub}) => {
    peFieldHub = createPeFieldHub({
      getState: () => slashPeState(),
      // ⚠️ 모듈 창을 닫아도 그 칸의 DOM 은 남는다(`closeModule` 은 `currentModuleId` 만 비운다) - 그래서 그것을 본다.
      // ⚠️ 그 칸을 믿는 것은 **거기에 아직 안 보낸 글이 있을 때만**이다: 초점이 그 칸에 있거나(치는 중 - 그동안은
      //    모듈이 그 칸을 다시 그리지도 않는다), 묶어 보내려고 쥐고 있는 편집이 그 칸의 것일 때.
      //    그 밖에는 서버 상태가 진실이다. 조건 없이 믿으면, 서버가 새 글을 알려 온 순간 **아직 다시 그려지지 않은**
      //    칸의 옛 글을 읽어 다른 창들이 한 박자 늦는다(다른 탭이 같은 프리셋을 고쳤을 때 - Codex 리뷰 2026-10-10).
      getLiveBox: key => {
        if (isPromptEngineeringOpen()) {
          const el = document.getElementById(PE_FIELD_ELEMENTS[key]);
          const unsent = el === document.activeElement
            || (pendingModuleEdit?.moduleId === 'prompt_engineering' && pendingModuleEdit.key === key);
          if (el?.isConnected && unsent) return {value: el.value, preset: el.dataset.preset || ''};
        }
        return null;
      },
      commitState: next => {
        moduleStateCache.set('prompt_engineering', next);
        lastPromptEngineeringState = next;
      },
      cloneState: cloneModuleState,
    });
    peFieldHub.subscribe(() => {
      try { artistThumbControl?.syncPromptEngineering?.(); } catch (_) {}
      try { mainPeQuick?.sync(); } catch (_) {}
      try { window.draftMode?.syncPe?.(); } catch (_) {}
      try { artistInsertTray?.reconcile(); } catch (_) {}
    });
  })
  .catch(error => console.error('Failed to initialize PE field hub', error));
function peFieldText(key) {
  return peFieldHub ? peFieldHub.read(key) : String(slashPeState()[key] || '');
}
function slashPeSetField(key, value, seenPreset = null) {
  const text = String(value ?? '');
  // 도장은 **보고 친 프리셋**이다. 상주 패널처럼 전환을 걸쳐 열려 있을 수 있는 쪽은
  // 채울 때 기억해 둔 이름을 넘긴다 - 저장 순간의 이름을 찍으면 도장이 무의미해진다.
  const stamp = seenPreset == null ? (slashPeState().preset || '') : String(seenPreset || '');
  const sent = setModuleParam('prompt_engineering', key, stampedEdit(text, stamp));
  // PE 모듈이 열려 있으면 그 칸도 맞춘다(반대 방향은 모듈 상태가 돌아올 때 온다).
  const el = document.getElementById(PE_FIELD_ELEMENTS[key] || '');
  // ⚠️ 앞 프리셋을 보고 친 글(도장이 지금 프리셋과 다르다)은 서버가 버린다. 그 글을 모듈 창의 칸에 써 두면
  //    버려진 글이 지금 프리셋의 것처럼 보이고, 그 칸을 비추는 다른 창들도 따라간다.
  if (el && (!stamp || stamp === (slashPeState().preset || ''))) el.value = text;
  // ⚠️ **보낸 글만** 비추기 상태에 적는다. 연결이 끊겨 못 보낸 글을 적으면 서버에는 없는 글이 저장된 것처럼
  //    다른 창 · 다시 연 창에 보인다(Codex 리뷰 2026-10-10). 못 보냈으면 `false` 를 돌려준다.
  if (sent) peFieldHub?.noteLocalWrite(key, text, {seenPreset: stamp, origin: 'quick'});
  return sent;
}
/** 작은 임시 편집창으로 PE 칸 하나를 고친다. */
function slashPeEditor(key, _elementId, title) {
  return () => ({editor: {
    title,
    get: () => peFieldText(key),
    set: value => slashPeSetField(key, value),
  }});
}
function slashPeChoices() {
  const m = slashPeState();
  const tools = () => {
    const boostOn = !!slashPeState().ollama_auto_boost;
    return [
      {label: 'preview', desc: 'Setting & Preview 열기', run: () => openPeDebugPanel()},
      slashPeOptionChoice('e621_auto_boost', 'e621'),
      slashPeOptionChoice('danbooru_auto_weight', 'autoweight'),
      {label: 'boost', desc: 'Auto Boost', current: boostOn, toggle: true,
        run: () => { setPromptEngineeringOllamaAutoBoost(!boostOn); return {stay: true}; }},
    ];
  };
  return [
    // 셋은 모듈을 여는 대신 **작은 임시 편집창**(사용자 지정 2026-09-13).
    {label: 'prefix ▸', desc: `Prefix 프롬프트 (${m.preset || '-'})`, run: slashPeEditor('pre_prompt', 'modPrePrompt', 'Prefix Prompt')},
    {label: 'postfix ▸', desc: 'Postfix 프롬프트', run: slashPeEditor('post_prompt', 'modPostPrompt', 'Postfix Prompt')},
    {label: 'autohide ▸', desc: 'Auto-Hide (Filter)', run: slashPeEditor('auto_hide', 'modAutoHide', 'Auto-Hide (Filter)')},
    {label: 'tools ▸', desc: 'preview · e621 · autoweight · boost', run: () => ({next: tools(), refresh: tools})},
    ...SLASH_PE_OPTIONS.map(([key, title]) => slashPeOptionChoice(key, title)),
  ];
}
/** 현재 갈래 = 지금 프리셋의 모델 갈래(프리셋이 모델을 품는다). 없으면 etc. */
function slashPresetCurrentGroup(m) {
  const cur = (m.preset_summaries || []).find(s => String(s?.name || '') === String(m.preset || ''));
  return String(cur?.model_group || 'etc');
}
/** 목록 위 칩: NAI 모드에서만, `all` 과 **현재 갈래는 뺀다**(사용자 지정 - 기본이 현재 갈래라 칩이 필요 없다). */
function slashPresetFilters() {
  const m = slashPeState();
  const groups = Array.isArray(m.preset_filter_groups) ? m.preset_filter_groups : [];
  if (groups.length < 2) return null;
  const current = slashPresetCurrentGroup(m);
  const chips = groups.filter(g => g && g.key && g.key !== 'all' && String(g.key) !== current);
  return chips.length ? {groups: chips, active: ''} : null;
}
async function slashPresetDetail(name) {
  const m = slashPeState();
  const s = (m.preset_summaries || []).find(x => String(x?.name || '') === String(name));
  const mode = String(m.api_mode || currentMode || modeSelect?.value || 'NAI').toUpperCase();
  let fields = {prefix: s?.pre_prompt_preview || '', postfix: s?.post_prompt_preview || '', main: '', negative: ''};
  try {
    const res = await fetch(`/api/prompt-engineering/preset-detail?${new URLSearchParams({mode, name: String(name)})}`, {cache: 'no-store'});
    if (res.ok) { const d = await res.json(); if (d && d.fields) fields = d.fields; }
  } catch (_) { /* 요약으로 버틴다 */ }
  return {fields, thumbnail: String(s?.thumbnail_url || '')};
}
function slashPresetChoices(activeGroup = '') {
  const m = slashPeState();
  const summaries = new Map((m.preset_summaries || []).map(s => [String(s?.name || ''), s]));
  const filters = slashPresetFilters();
  // 기본 = 현재 갈래(NAI). 칩을 누르면 그 갈래만. 갈래 정보가 없는 모드는 목록 전부.
  const wanted = filters ? (activeGroup || slashPresetCurrentGroup(m)) : '';
  const rows = (m.preset_options || []).filter(name => {
    if (!wanted) return true;
    if (String(name) === 'default') return true;                                      // 합성 이름 - 모델이 없다
    const s = summaries.get(String(name));
    // 랜덤 칸: 기본 칸은 모델을 기억하지 않아 어느 갈래에서든 보이고, 더한 칸은 기억하는 모델의 갈래에 보인다.
    if (isRandomizedPresetName(name) && !s?.model_label) return true;
    return String(s?.model_group || 'etc') === wanted;
  }).map(name => {
    const s = summaries.get(String(name));
    return {
      label: String(name), desc: String(s?.model_label || ''), current: String(name) === String(m.preset || ''),
      // 검색은 이름 + prefix + postfix(auto-hide 는 뺀다 - 프리셋끼리 같은 값을 나눠 써 필터가 무뎌진다).
      search: [name, s?.pre_prompt_preview, s?.post_prompt_preview].map(v => String(v || '')).join('\n'),
      detail: () => slashPresetDetail(name),
      run: () => { onPromptPresetChange(String(name)); },
    };
  });
  if (!(m.preset_options || []).length) {
    try { requestModuleState('prompt_engineering'); } catch (_) {}
    rows.push({label: '불러오는 중…', desc: '프리셋 목록을 청했습니다 - Backspace 로 나갔다가 다시 들어오세요', run: () => {}});
  }
  const known = new Set([...(m.preset_options || []), ...(m.preset_summaries || []).map(s => String(s?.name || ''))].map(String));
  return [
    {label: '+ 새 프리셋', desc: '이름을 묻고 만든 뒤 바로 전환', run: () => ({ask: {
      hint: '새 프리셋 이름',
      apply: name => {
        const clean = String(name || '').trim();
        if (!clean) return '이름이 비었습니다';
        if (/[\\/:*?"<>|]/.test(clean)) return '이름에 쓸 수 없는 글자가 있습니다';
        if (known.has(clean)) return `이미 있는 프리셋입니다: ${clean}`;
        // preset_create 는 만든 뒤 현재 프리셋으로 바꾼다(promptEngineeringActions.createPreset 주석).
        setModuleParam('prompt_engineering', 'preset_create', clean);
        return null;
      },
    }})},
    ...rows,
  ];
}

// 미니 프리셋 창(/의상 · /자세 · /표정 · /배경) - 처음 쓸 때 불러온다. 2인 자세는 창 안의 탭.
const PRESET_MINI_COMMANDS = [['의상', 'outfit'], ['자세', 'event'], ['표정', 'expression'], ['배경', 'scene']];
let presetMini = null;
function openPresetMini(ctx) {
  if (presetMini) return presetMini.open(ctx);
  import('./js/features/presetMiniPopup.mjs?v=20261123-pm10')
    .then(({createPresetMiniPopup}) => {
      presetMini ||= createPresetMiniPopup({document, window, showToast});
      presetMini.open(ctx);
    })
    .catch(error => { console.error('Failed to load preset mini popup', error); openSlashQuick(null, ctx, '프리셋 창'); });
  return null;
}

/** 슬래시 작은 창(/assist · /translate) 열기 - 모듈을 아직 못 불러왔으면 알리고 캐럿으로 돌아간다 */
function openSlashQuick(openFn, ctx, title) {
  if (typeof openFn === 'function') return openFn(ctx);
  showToast(`${title}을(를) 아직 불러오는 중입니다 - 잠시 뒤 다시 시도해 주세요`, 'error');
  ctx?.cancel?.();
  return null;
}

function slashCommandRegistry() {
  const withDesc = cmd => ({...cmd, desc: typeof cmd.desc === 'function' ? cmd.desc() : cmd.desc});
  // PE 상태는 모듈을 열어야 캐시에 든다 - `/preset`·`/pe` 가 빈 목록을 보이지 않게 엔트리를 여는 순간 청해 둔다.
  if (!Array.isArray(slashPeState().preset_options)) { try { requestModuleState('prompt_engineering'); } catch (_) {} }
  return [
    // 작은 창(사용자 지정 2026-10-01) - 엔트리 자리에 뜨고, 끝나면 **엔트리를 연 캐럿**에 넣는다(tagAssist 의 popup 갈래).
    // 명령 뒤에 이어 치면(`/assist 창가의 소녀` · `/translate 창가의 소녀`) 창에 채워 바로 실행한다.
    {name: 'assist', desc: 'Assist - 말로 적으면 NAIA 변환 파이프라인으로 찾아 이 자리에 넣기',
      popup: ctx => openSlashQuick(window.assistPanel?.openQuick, ctx, 'Assist')},
    {name: 'translate', desc: '번역 (한 → 영) - 이 자리에 넣기',
      popup: ctx => openSlashQuick(quickTranslate?.open, ctx, '번역기')},
    slashSelectCommand('sampler', 'sampler', '샘플러'),
    slashSelectCommand('scheduler', 'scheduler', '스케줄러'),
    {name: 'resolution', aliases: ['res'], desc: `해상도 (지금 ${qResolution?.value || '-'})`, choices: slashResolutionChoices},
    slashNumberCommand('steps', 'steps', 'Steps', {min: 1, max: 150, integer: true, aliases: ['step']}),
    slashNumberCommand('cfg_scale', 'cfg_scale', 'CFG Scale', {min: 0, max: 30, aliases: ['cfg']}),
    slashNumberCommand('cfg_rescale', 'cfg_rescale', 'CFG Rescale', {min: 0, max: 1, aliases: ['rescale']}),
    slashToggleCommand('autogen', 'auto_generate', 'Auto Gen'),
    slashToggleCommand('promptfix', 'prompt_fixed', 'Prompt Fixed'),
    slashToggleCommand('wcsolo', 'wildcard_standalone', 'WC Solo'),
    {name: 'preset', desc: `프롬프트 프리셋 (지금 ${slashPeState().preset || '-'}) — /preset 이름·본문 으로 좁힌다`,
      choices: slashPresetChoices, filters: slashPresetFilters},
    // 미니 프리셋 창(사용자 11-20 - 옛 `preset:` 대신). 이름을 다 치면 Enter 없이 곧바로 그 탭으로 뜨고, 그림을 누르면 그 세트 태그가 들어간다.
    // ⚠️ `/preset` 은 PE 프롬프트 프리셋 그대로다(사용자 11-20 '기존 사양 회복').
    ...PRESET_MINI_COMMANDS.map(([name, kind]) => ({name, instant: true,
      desc: `${name} 프리셋 - 세트 그림을 누르면 이 자리에 태그로 넣기`, popup: ctx => openPresetMini({...ctx, kind})})),
    {name: 'pe', desc: 'Prompt Engineering — prefix · postfix · autohide · tools · 옵션', choices: slashPeChoices},
    // 바로가기(사용자 지정 2026-09-13: 당장은 여는 것만). /search = **프롬프트 검색 패널**(상단 Prompt: N 단추와 같은 것) -
    // 키워드·제외·등급·기간으로 아카이브를 검색해 생성 풀을 만드는 그 화면. Tag Search 가 아니다(한 번 헛짚었다).
    {name: 'search', desc: `프롬프트 검색 패널 열기 (풀 ${document.getElementById('searchCount')?.textContent || '-'})`,
      run: () => openModule('search', {forceOpen: true})},
    {name: 'quick', desc: 'Quick 태그 필터 열기 (활성 풀을 태그로 즉시 좁힌다)', run: () => openTagFilter()},
  ].map(withDesc);
}

// 에이전트·외부 스크립트용 같은 표면: run('resolution', '832 x 1216') / run('autogen') / list().
window.naia = window.naia || {};
window.naia.commands = {
  list: () => slashCommandRegistry().map(c => ({name: c.name, aliases: c.aliases || [], desc: c.desc,
    choices: typeof c.choices === 'function' ? c.choices().map(ch => ({label: ch.label, current: !!ch.current})) : null})),
  run: (name, value) => {
    if (String(name) === 'model') throw new Error('model cannot be changed through commands');   // 사용자 지정
    const cmd = slashCommandRegistry().find(c => c.name === name || (c.aliases || []).includes(name));
    if (!cmd) throw new Error(`unknown command: ${name}`);
    if (cmd.arg) {
      const n = Number(value);
      if (!Number.isFinite(n)) throw new Error(`/${cmd.name} needs a number`);
      const v = cmd.arg.integer ? Math.round(n) : n;
      if (v < cmd.arg.min || v > cmd.arg.max) throw new Error(`/${cmd.name} out of range ${cmd.arg.min}~${cmd.arg.max}`);
      return cmd.run(v);
    }
    if (typeof cmd.choices === 'function') {
      const choice = cmd.choices().find(ch => ch.label === value);
      if (!choice) throw new Error(`unknown choice for /${name}: ${value}`);
      return choice.run();
    }
    return cmd.run?.();
  },
};

// ── 설정 > 자동완성(사용자 지시 2026-11-07) ────────────────────────────────────────────────────────────
// [태그 자동완성 끄기] 는 NAIA 를 실행한 PC 화면에만 건다. 원격 접속(LAN · Tailscale · Cloudflared)은
// [원격 접속에도 같이 적용](비추천)을 켰을 때만 같이 꺼진다. 실행 PC = 앱 창이거나 루프백 주소로 연 화면.
// 함수로 둔다 - applyOptionState 가 이 줄보다 먼저 불려도 TDZ 에 걸리지 않게.
function isLocalClient() {
  if (window.naiaShell) return true;
  const host = String(window.location?.hostname || '').replace(/^\[|\]$/g, '').toLowerCase();
  return host === 'localhost' || host === '::1' || /^127\./.test(host);
}
function tagAutocompleteEnabled() {
  if (!getOptionChecked('disable_tag_autocomplete')) return true;
  return !(isLocalClient() || getOptionChecked('disable_tag_autocomplete_remote'));
}
// [터치 기기에서 후보 위치] - 기기마다(localStorage). 기본 = 화면 아래, 윈도 기기만 커서 옆 - 터치 화면 윈도 노트북에서
// 후보가 맨 아래로 간다는 제보(2026-11-07). 8인치 윈도 태블릿처럼 아래가 나은 기기는 여기서 바꾼다.
var AC_TOUCH_PLACEMENT_KEY = 'naia.tagAutocomplete.touchPlacement';
var acTouchPlacementPicked = null;        // 이 화면에서 고른 값 - 저장소에 못 써도 이것을 쓴다(Codex 리뷰 P3-2)
function isWindowsDevice() {
  const nav = window.navigator || {};
  const platform = String(nav.userAgentData?.platform || nav.platform || '');
  return /^win/i.test(platform) || /Windows NT/i.test(String(nav.userAgent || ''));
}
function touchAutocompletePlacement() {
  if (acTouchPlacementPicked === 'bottom' || acTouchPlacementPicked === 'caret') return acTouchPlacementPicked;
  try {
    const saved = window.localStorage.getItem(AC_TOUCH_PLACEMENT_KEY);
    if (saved === 'bottom' || saved === 'caret') return saved;
  } catch (_) { /* 저장소를 못 쓰면 기본값 */ }
  return isWindowsDevice() ? 'caret' : 'bottom';
}
function paintTouchPlacementSetting() {
  const root = $('acTouchPlacement');
  if (!root) return;
  const current = touchAutocompletePlacement();
  root.querySelectorAll('[data-ac-placement]').forEach(button => {
    const on = button.dataset.acPlacement === current;
    button.classList.toggle('is-on', on);
    button.setAttribute('aria-pressed', on ? 'true' : 'false');
  });
  root.classList.toggle('is-disabled', !tagAutocompleteEnabled());
}
$('acTouchPlacement')?.addEventListener('click', event => {
  const button = event.target.closest?.('[data-ac-placement]');
  if (!button) return;
  acTouchPlacementPicked = button.dataset.acPlacement;
  try { window.localStorage.setItem(AC_TOUCH_PLACEMENT_KEY, acTouchPlacementPicked); } catch (_) { /* 이번 화면만 */ }
  paintTouchPlacementSetting();
  tagAssist?.refreshAutocompleteSetting?.();
});
paintTouchPlacementSetting();

// 프롬프트 칸의 `ref:` 호출에 마우스를 올리면 그림 · 넣는 글 카드(2026-11-25) - 칸마다 붙이지 않고 문서 하나에 건다
import('./js/features/refHoverCard.mjs?v=20261125-refhover')
  .then(({createRefHoverCard}) => createRefHoverCard({document, window, fetchFn: window.fetch.bind(window), escHtml}))
  .catch(error => console.warn('[refHoverCard] load failed', error));
const tagAssistReady = import('./js/features/tagAssist.mjs?v=20261229-sentence')
  .then(({createTagAssistController}) => {
    tagAssist = createTagAssistController({
      document,
      window,
      navigator,
      tooltip: $('tagTooltip'),
      promptEdit,
      negEdit,
      WebSocket,
      getWs: () => ws,
      getMode: () => modeSelect.value,
      getChunkPanelControl: () => chunkPanelControl,
      openChunkPanel,
      getChunkAnchor,
      onPromptEdit: onPromptAuthoredEdit,
      fireModuleOninput: _fireModuleOninput,
      escHtml,
      fmtCount,
      catStyle,
      showToast,
      openTagSearch: openTagSearchAll,
      getSlashCommands: slashCommandRegistry,
      getEventPresetPanel: () => eventPresetPanel,
      // LoRA 자동완성(09-30 · 12-27) - 지금 모드에서 걸 수 있는 LoRA. 관리형 ANIMA · 외부 ComfyUI(LoRA 가 걸리는 워크플로) ·
      // WEBUI 가 아니면 null 이라 `lora:` 는 그냥 글이다.
      getLoraWords: () => animaLoraPanel?.loraWords?.() ?? comfyuiLoraPanel?.loraWords?.() ?? webuiLoraPanel?.loraWords?.() ?? null,
      // Interactive 슬롯 편집 중에는 태그 정보 툴팁(설명 + RELATED)을 띄우지 않는다 —
      // 앵커 팝업(팔레트/썸네일) 위에 겹쳐 가린다. 자동완성 드롭다운은 그대로 동작한다.
      // Assets 신 사양의 제작 화면도 같다(사용자 지시 2026-10-11): 정보 판이 그리드를 통째로 가린다 -
      // 거기서는 이벤트 맵의 작은 툴팁 카드가 부품을 설명한다(characterBuilderV5.mjs).
      isTagInfoSuppressed: () => document.body.classList.contains('interactive-editing')
        || document.body.classList.contains('assets-v5-mode'),
      isAutocompleteEnabled: tagAutocompleteEnabled,
      getTouchPlacement: touchAutocompletePlacement,
    });
    tagAssist.bindDefaultTextareas();
    // 자동완성 팝업은 body 직속이라 리모컨이 '바깥' 으로 친다 - 후보를 누르는
    // 순간 판이 접힌다. 짝꿍으로 등록해 둔다(리모컨이 없을 때는 아무 뜻도 없다).
    tagAssist.getTooltip()?.setAttribute('data-rctl-companion', 'tag-assist');
    pendingTagAssistBinds.splice(0).forEach(([textarea, options]) => {
      tagAssist.bindTagAssist(textarea, options);
    });
  })
  .catch(error => {
    console.error('Failed to initialize tag assist module', error);
    throw error;
  });
// Main prompt also syncs to server
promptEdit.addEventListener('focus', () => { applyPromptHighlightState(); });
promptEdit.addEventListener('blur', () => {
  applyPromptHighlightState();
  // blur 시 flush 제거: 편집값을 서버 값으로 자동 덮어쓰지 않음 (Q2-B).
  // 남은 defer 값은 버려서 stale overwrite 방지.
  deferredPromptSync = null;
});
negEdit.addEventListener('blur', () => {
  deferredPromptSync = null;
});
promptEdit.addEventListener('compositionend', () => { onPromptAuthoredEdit(); });
promptEdit.addEventListener('input', () => { onPromptAuthoredEdit(); checkPendingLinkArtist(); });
applyPromptHighlightState();
updatePromptTokenEstimate();

// ---- [NAI] Quick PE (사용자 지시 2026-10-23) ----
// 메인 [프롬프트 엔지니어링] 옆 [Quick] - 즐겨찾기한 PE 프리셋으로 바로 바꾼다. 등록은 PE 창 Prefix 옆 ☆.
let peQuickSwitch = null;
function togglePromptPresetQuick(name) {
  if (!setModuleParam('prompt_engineering', 'preset_quick_toggle', String(name || ''))) {
    showToast('연결이 끊겨 Quick 을 바꾸지 못했습니다', 'error');
  }
}
import('./js/features/peQuickSwitch.mjs?v=20261023-peqrev1')
  .then(({createPeQuickSwitch}) => {
    peQuickSwitch = createPeQuickSwitch({
      document, escHtml,
      getState: () => lastPromptEngineeringState,
      // 화면의 지금 모드 - PE 상태(api_mode)가 아직 앞 모드의 것일 수 있어 둘 다 NAI 여야 연다(Codex 리뷰 2026-10-23).
      getMode: () => String(currentMode || modeSelect?.value || ''),
      // Quick Preset 콤보와 같은 길 - PE 창을 한 번도 안 열었으면 액션 모듈이 아직 없을 수 있다.
      selectPreset: name => {
        if (String(currentMode || modeSelect?.value || '').toUpperCase() !== 'NAI'
            || String(lastPromptEngineeringState?.api_mode || '').toUpperCase() !== 'NAI') {
          showToast('Quick 은 NAI 모드에서만 씁니다', 'error');
          return;
        }
        if (promptEngineeringActions) promptEngineeringActions.onPresetChange(name);
        else setModuleParam('prompt_engineering', 'preset', name);
      },
      removeFavorite: name => setModuleParam('prompt_engineering', 'preset_quick_remove', String(name || '')),
    });
    peQuickSwitch.sync();
    if (!lastPromptEngineeringState) { try { requestModuleState('prompt_engineering'); } catch (_) {} }
  })
  .catch(error => console.error('Failed to initialize Quick PE', error));

// ---- 메인 칸의 [prefix] [postfix] 꼬리표 (사용자 지시 2026-10-10) ----
// 프롬프트 엔지니어링 모듈을 열지 않고 그 두 칸을 **작은 떠 있는 창 둘**로 고친다 - 결과 그림을 보면서.
// 판은 리모컨의 PE 빠른 수정과 같은 것이고, 읽기 · 쓰기 · 프리셋 도장도 `/pe` 와 한 길을 쓴다.
let mainPeQuick = null;
import('./js/features/mainPeQuick.mjs?v=20261010-review8')
  .then(({createMainPeQuick}) => {
    mainPeQuick = createMainPeQuick({
      document, window, escHtml, showToast,
      storage: localStorage,
      host: promptEdit.closest('.prompt-highlight-wrap'),
      // ⚠️ 리모컨(artistThumbTab)이 부르는 주소와 **같은 주소**로 부른다 - 같은 모듈 한 벌을 나눠 쓴다.
      loadPeQuickEdit: () => import('./js/features/peQuickEdit.mjs?v=20261010-escsave')
        .then(module => module.createPeQuickEdit),
      loadDraggablePanel: () => import('./js/features/draggablePanel.mjs?v=20260926-childalign')
        .then(module => module.createDraggablePanel),
      getField: key => peFieldText(key),
      // 못 보냈으면 **던진다** - 판(peQuickEdit)이 '저장 실패' 를 알리고 그 줄을 안 보낸 글로 남겨 둔다
      // (다음에 칸을 벗어날 때 다시 보낸다). 조용히 넘어가면 저장된 줄로 보이다가 서버 값으로 되돌아간다.
      setField: (key, text, seenPreset) => {
        if (!slashPeSetField(key, text, seenPreset)) throw new Error('WS 연결이 끊겨 있습니다');
      },
      getPreset: () => String(slashPeState().preset || ''),
      requestState: () => { try { requestModuleState('prompt_engineering'); } catch (_) {} },
      // Prefix · Postfix 칸이다 - PE 창과 같은 색 규칙(같은 글을 두 화면이 다르게 칠하면 안 된다).
      attachHighlight: (textarea, overlay) => attachPromptHighlight(textarea, overlay, {palette: 'pe'}),
      bindAssist: (textarea, options) => bindTagAssist(textarea, options),
    });
  })
  .catch(error => console.error('Failed to initialize main PE quick buttons', error));

// ---- Keyboard shortcuts ----

/** 지금 글자를 치고 있나. 여기서는 Ctrl+S 를 가로채지 않는다 —
 *  프롬프트를 쓰다 무심코 눌렀을 때 이미지가 저장되면 안 된다. */
function isTypingTarget(el) {
  if (!el || !el.tagName) return false;
  if (el.isContentEditable) return true;
  return el.tagName === 'INPUT' || el.tagName === 'TEXTAREA' || el.tagName === 'SELECT';
}

/** 결과(Result) 화면을 보고 있나. 분리 창에는 탭이 없으므로 그때는 항상 참이다. */
function isResultViewActive() {
  const pane = document.querySelector('.right-tab-pane[data-right-pane="result"]');
  if (!pane) return true;                       // 분리 창 — 결과가 곧 화면 전부다
  return pane.classList.contains('active') && !pane.hidden;
}

// Ctrl+S — **판정은 여기 한 곳에서만** 한다. 무엇을 저장할지는 문맥이 정한다:
//
//   글자 입력 중        -> 넘긴다(가로채지 않는다)
//   Result 화면이 아님   -> 넘긴다. 예전에는 어느 탭에 있든 발화했고, 처리하지 않을
//                          때조차 preventDefault 를 걸어 브라우저 기본까지 막았다
//                          (사용자 지적 2026-08-05).
//   히스토리 팝업 열림   -> 팝업이 맡는다(고른 것 일괄 저장). 없으면 아래로 내려간다.
//   그 외               -> 지금 보고 있는 이미지 하나를 빠른 저장
//
// 리스너를 하나로 묶어 두는 이유: document 리스너를 둘로 나누면 `preventDefault()` 가
// 서로를 막지 못해 **둘 다 실행된다**(파일 2개·토스트 2개). 히스토리 다중선택(PR #32)이
// 정확히 그 형태였다 — 새 동작은 리스너를 늘리지 말고 아래 분기를 채운다.
document.addEventListener('keydown', async e => {
  const isSave = (e.key === 's' || e.key === 'S')
    && (e.ctrlKey || e.metaKey) && !e.shiftKey && !e.altKey;
  if (!isSave) return;
  if (isTypingTarget(e.target)) return;
  // History 창 안에서 누른 것이면 창이 맡는다(고른 것 · 보고 있는 것 저장) - 어느 탭에 있든 창은 떠 있다.
  if (outputSearchWindow && outputSearchWindow.handleSaveShortcut(e)) {
    e.preventDefault();
    return;
  }
  if (!isResultViewActive()) return;

  // 히스토리가 자기 규칙(고른 것 일괄 저장)을 가지고 있으면 그쪽이 우선이다.
  // **팝업 여부로 가르지 않는다** — 선택은 레일에서도 만들어진다(실측: 레일에서
  // Ctrl+클릭으로 3개를 골라 두고 Ctrl+S 를 눌렀는데 단건 저장이 나갔다).
  // 고른 것이 없으면 `handleSaveShortcut` 이 false 를 내므로 아래 단건으로 내려간다.
  if (typeof resultHistory?.handleSaveShortcut === 'function'
      && resultHistory.handleSaveShortcut()) {
    e.preventDefault();
    return;
  }

  const path = resultHistory ? resultHistory.currentImagePath : '';
  // 여기서부터는 우리가 처리한다 — 그때만 브라우저의 "페이지 저장"을 막는다.
  e.preventDefault();
  if (!path) { showToast('저장할 이미지가 없습니다', 'info'); return; }
  try {
    const r = await fetch('/api/result/quicksave', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ path }),
    });
    const d = await r.json();
    if (!r.ok || d.ok === false) throw new Error(d.error || '저장 실패');
    const how = d.mode === 'move' ? '이동' : (d.mode === 'noop' ? '이미 있음' : '저장');
    showToast(how + ': ' + String(d.path || '').split(/[\\/]/).pop(), 'success');
  } catch (err) {
    showToast('빠른 저장 실패: ' + err.message, 'error');
  }
});

// 확장 기능 'Enter로 생성' · 'Enter로 랜덤+생성'(사용자 지시 2026-12-07)이 듣는 칸 - **메인 프롬프트 칸들만**
// (프롬프트 · 네거티브 · 인페인트 세션 네거티브). 다른 창 · 팝업의 textarea(캐릭터 프롬프트 · 번역기 · Custom Payload
// JSON 등)는 줄넘김이 제 일이고, 그 창들 가운데 여럿은 제 [생성] 이 따로 있다 - 넓히지 않는다.
function isEnterToGenerateField(el) {
  return !!el && (el === promptEdit || el === negEdit || el.id === 'sessionNegEdit');
}
// 한글 조합을 **확정하는** Enter 는 생성이 아니다. 조합 중 keydown(`isComposing` · 229)은 아래에서 그냥 넘기는데,
// 크롬은 조합 확정 뒤 같은 Enter 의 keydown 을 한 번 더(조합 아님으로) 보내는 경우가 있다 - 확정 직후 잠깐 들어온
// Enter 는 확정의 꼬리로 본다(줄넘김도 생성도 하지 않는다). 사람이 일부러 두 번 누르는 간격보다 훨씬 짧다.
const ENTER_AFTER_COMPOSITION_MS = 60;
let lastMainFieldCompositionEndAt = -Infinity;
document.addEventListener('compositionend', e => {
  if (isEnterToGenerateField(e.target)) lastMainFieldCompositionEndAt = performance.now();
}, true);

// Enter 가 할 일: 'generate'(Enter로 생성) · 'random'(Enter로 랜덤+생성 - 랜덤 시 생성이 켜져 있을 때만) · ''(평소).
// 두 줄은 서버가 함께 켜지 못하게 한다(core/headless_remote_state_service.enforce_extension_option_rules).
function enterShortcutAction() {
  if (getOptionChecked('enter_to_generate')) return 'generate';
  if (getOptionChecked('enter_random_generate') && getOptionChecked('generate_on_random')) return 'random';
  return '';
}

document.addEventListener('keydown', e => {
  const enterAction = (e.key === 'Enter' && !e.ctrlKey && !e.altKey && !e.shiftKey && !e.metaKey
    && isEnterToGenerateField(e.target)) ? enterShortcutAction() : '';
  if (enterAction) {
    // 조합 중 Enter 는 입력기의 것 - 손대지 않는다(막으면 확정이 꼬인다).
    if (e.isComposing || e.keyCode === 229) return;
    // 자동완성이 이 Enter 로 후보를 골랐다(그쪽이 먼저 받고 막는다) - 그대로 둔다.
    if (e.defaultPrevented) return;
    // 여기부터는 이 옵션의 Enter 다 - 줄은 넘기지 않는다(누르고 있거나 · 단추가 막혀 있어도).
    e.preventDefault();
    if (performance.now() - lastMainFieldCompositionEndAt < ENTER_AFTER_COMPOSITION_MS) return;
    if (e.repeat) return;
    if (enterAction === 'random') {
      // Random 단추와 **같은 입구**(Alt+Enter 와 같다) - 랜덤 시 생성이 켜져 있으니 굴린 뒤 한 장 생성까지 간다.
      // 단추가 막혀 있으면(Prompt Fixed · 굴리는 중 · 잠금) Enter 도 보내지 않는다.
      if (!btnRnd || btnRnd.disabled) return;
      send('random');
      return;
    }
    // 생성 단추가 막혀 있으면(생성 중 쌓을 수 없는 상태 · 프리셋 모드 등) Enter 도 생성하지 않는다.
    if (!btnGen || btnGen.disabled) return;
    // 단추와 **같은 입구**(Ctrl+Enter 와 같다).
    generateAction();
  } else if (e.key === 'Enter' && e.ctrlKey && !e.shiftKey && !e.altKey) {
    e.preventDefault();
    // 누르고 있으면 keydown 이 반복된다 - 생성 중에도 쌓이게 된 뒤로는 반복 한 번이 한 장이다.
    if (e.repeat) return;
    // 버튼의 단축키다 - 버튼과 **같은 입구**를 쓴다(라벨이 Inpaint 면 그렇게 돈다).
    generateAction();
  } else if (e.key === 'Enter' && e.altKey && !e.ctrlKey && !e.shiftKey) {
    e.preventDefault();
    // Ctrl+Enter 와 같은 까닭 - 누르고 있으면 keydown 이 반복되고, 반복 한 번이 Random(+ 생성) 한 번이다.
    if (e.repeat) return;
    // 글자를 조합하는 중(한글 · 일본어 입력기)의 keydown 은 **입력기의 것**이다. 작은 PE 창은 그때 치던 글을 보내지
    // 않으므로(`mainPeQuick` - 같은 규칙), 여기서만 Random 을 보내면 방금 친 글이 빠진 채 Random(+ 생성)이 나간다
    // (Codex 리뷰 2026-10-10). 조합이 끝난 뒤의 keydown 이 단축키다.
    if (e.isComposing || e.keyCode === 229) return;
    send('random');
  }
});

// ---- Init ----
// ⚠️ **`_negativeUserDirty` 를 세우는 자리(`markNegativeEdited`)는 이 리스너와 바로 아래 `applyNegativeAuthoredEdit` 둘뿐이다.**
// 사람이 네거티브를 고친 것만 프리셋에 반영한다 - `onPromptEdit` 자체는 메인 프롬프트 편집과
// Interactive 블록 변경에서도 불리므로 그 안에서 세우면 안 된다.
negEdit.addEventListener('input', () => { markNegativeEdited(); onPromptEdit(); });

/** 네거티브 칸을 **비추는 화면**(Artist Thumbnail 리모컨의 빠른 수정 창)이 고친 글을 칸에 넣는다.
 *  사람이 그 칸에 직접 친 것과 **같은 일**이다 - 표식을 세우고 평소 처리를 한다(토큰 수 · 서버 동기 · 프리셋 반영).
 *
 *  ⚠️ input 이벤트를 쏘아 위 리스너를 태우지 않는다 - 자동완성(tagAssist)도 그 이벤트를 듣고 있어서,
 *     손은 다른 창에 있는데 이 칸의 마지막 태그로 후보 창이 뜬다.
 *  ⚠️ 디바운스를 기다리지 않는다. 그 창은 칸을 벗어날 때 **한 번** 저장하므로 묶을 타자가 없고, 0.5초를
 *     기다리는 사이 바로 옆 단추([V5 영점] · 믹스 저장)가 눌리면 방금 고친 글이 엉뚱한 프리셋에 얹힌다. */
function applyNegativeAuthoredEdit(text) {
  negEdit.value = String(text ?? '');
  markNegativeEdited();
  onPromptEdit();
  firePendingPromptSend();
}

/** 네거티브 칸의 글이 바뀐 뒤에 부른다 - 그 칸을 비추는 화면이 따라오게 한다.
 *  ⚠️ `negEdit.value = …` 로 **이벤트 없이** 바꾸는 자리는 전부 바로 뒤에 이것을 부른다(서버 동기 ·
 *     프리셋 전환 · 믹스 · 메타데이터 적용). 빠뜨리면 그 화면이 옛 글을 보여 준다. */
function syncNegativeMirror() {
  try { artistThumbControl?.syncNegativeField?.(); } catch (_) {}
}
// 세션 네거티브 칸은 세션으로만 보낸다(0.5초 묶음 - 팝업의 네거티브 칸과 같은 길).
$('sessionNegEdit')?.addEventListener('input', event => {
  if (virtualCharacterSession()) {
    sessionNegSent = event.target.value;
    sessionNegSentAt = Date.now();
    onModTextEdit('img2img', 'negative_prompt', event.target.value);
  }
  updateNegativeTokenEstimate();
});
$('sessionNegEdit')?.addEventListener('blur', () => {
  if (sessionNegDeferred) applyVirtualNegative(virtualCharacterSession());
});
// 사람이 메인 칸에 직접 친 것도 같은 길로 알린다.
negEdit.addEventListener('input', syncNegativeMirror);

// ---- Tag Filter ----
function toggleTagFilter() { if (quickFilter) quickFilter.toggle(); }
function openTagFilter() { if (quickFilter) quickFilter.open(); }
function closeTagFilter() { if (quickFilter) quickFilter.close(); }
function renderTagFilterChips() { /* rendered by quickFilter controller */ }
function renderTagFilterExcludeChips() { /* rendered by quickFilter controller */ }
function removeTagFilterExcludeTag(idx) { if (quickFilter) quickFilter.removeExcludeTag(idx); }
function removeTagFilterTag(idx) { if (quickFilter) quickFilter.removeIncludeTag(idx); }
// 칩을 누르면 열리는 서브메뉴(퍼펙트 매칭 적용/해제). 칩 마크업이 innerHTML 문자열이라
// 이 파일의 다른 칩 핸들러와 같은 전역 브리지 방식을 쓴다.
function toggleTagFilterChipMenu(list, idx) { if (quickFilter) quickFilter.toggleChipMenu(list, idx); }
function setTagFilterChipExact(list, idx, exact) { if (quickFilter) quickFilter.setChipExact(list, idx, exact); }
function clearTagFilterList(list) { if (quickFilter) quickFilter.clearList(list); }
function applyTagFilter() { if (quickFilter) quickFilter.apply(); }
function assignTagFilter() { if (quickFilter) quickFilter.assign(); }
function commitPendingTagFilterText() { if (quickFilter) quickFilter.commitPendingInputs(); }
function clearTagFilter() { if (quickFilter) quickFilter.clear(); }
function reapplyReleasedTagFilter() { if (quickFilter) quickFilter.reapplyReleased(); }
function resetReleasedTagFilter() { if (quickFilter) quickFilter.resetReleased(); }
function toggleSaveTagFilterRow() { if (quickFilter) quickFilter.toggleSaveRow(); }
function toggleTagFilterPresets() { if (quickFilter) quickFilter.togglePresets(); }
function confirmSaveTagFilterPreset() { if (quickFilter) quickFilter.confirmSavePreset(); }
function loadTagFilterPreset(i) { if (quickFilter) quickFilter.loadPresetAt(i); }
function deleteTagFilterPreset(i) { if (quickFilter) quickFilter.deletePresetAt(i); }
function onTagFilterResult(m) {
  if (!quickFilter || quickFilter.onResult(m)) tagSurfaceLock.end('tagfilter');
}
function onTagFilterAssigned(m) {
  if (!quickFilter || quickFilter.onAssigned(m)) tagSurfaceLock.end('tagfilter');
}
function onTagFilterStale(m) {
  if (!quickFilter || quickFilter.onStale(m)) tagSurfaceLock.end('tagfilter');
}
function onTagFilterUpdate(m) { if (quickFilter) quickFilter.onUpdate(m); }
function onTagFilterAcResult(m) { if (quickFilter) quickFilter.onAutocompleteResult(m); }
Promise.all([
  quickFilterReady,
  remoteWsClientReady,
  rightTabsReady,
  danbooruTabReady,
  thumbTabReady,
  artistThumbReady,
  characterViewerReady,
  studioTabReady,
  customSelectsReady,
  resultInfoResizerReady,
  resultHistoryReady,
  resultEnhanceReady,
  resultImageActionsReady,
  metadataViewerReady,
  imageActionPopupReady,
  resultImageInputReady,
  queuePanelReady,
  resultContextMenuReady,
  frozenWildcardBarReady,
  interactivePanelReady,
  promptHighlighterReady,
  tokenDisplayReady,
  moduleLauncherReady,
  moduleBadgesReady,
  cloudflaredControlsReady,
  remoteAccessPanelReady,
  setupControllerReady,
  generationProgressReady,
  promptDrawerReady,
  eventPresetReady,
  autoSavePanelReady,
  saveDirectoryPanelReady,
  sessionGenerationStatsReady,
  automationPanelReady,
  characterPanelReady,
  conditionalPromptPanelReady,
  conditionalPromptWindowReady,
  eventStreamPanelReady,
  wildcardPanelReady,
  extensionsPanelReady,
  fontSettingsPanelReady,
  wildcardManagerPanelReady,
  instantWildcardPanelReady,
  e621EventPanelReady,
  imageModulePanelsReady,
  img2imgPanelReady,
  refinePanelReady,
  tagSearchReady,
  tagAssistReady,
  mobileViewportReady,
  searchPanelReady,
  chunkPanelReady,
  danbooruFeedbackReady,
  resolutionManagerReady,
  naiModelManagerReady,
  promptEngineeringPopupRenderersReady,
  promptEngineeringPanelReady,
  promptEngineeringActionsReady,
  promptEngineeringPopupsReady,
])
  .then(() => {
    initNaiaTitleTooltips();
    renderFnQuick();
    initHistoryRail();
    initResultInfoResizer();
    bindMetadataImageDropTarget();
    refreshAllOptionVisuals();
    initializeDetachedShell();
    setBootIndicator('Connecting…', 25, false);
    if (wsClient) wsClient.connect();
  })
  .catch(error => {
    console.error('Failed to initialize remote shell', error);
    liftStateVeil();
  });
