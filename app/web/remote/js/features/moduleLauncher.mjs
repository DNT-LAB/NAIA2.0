/**
 * 모바일(좁은 폭)에서 진입을 막는 모듈.
 *
 * 왜: 이 팝업들은 가로로 펼치는 배치라 767px 아래에서 화면을 덮고, 닫는 버튼까지
 * 밀려나 빠져나올 수 없었다(사용자 지정 2026-09-03).
 */
const MOBILE_BLOCKED_MODULES = new Set(['character']);

/** 좁은 화면 판정 - 앱의 기준폭 767px(다른 곳의 미디어쿼리와 한 값). */
function isNarrowViewport() {
  return typeof window !== 'undefined' && !!window.matchMedia
    && window.matchMedia('(max-width: 767px)').matches;
}

const MODULE_REGISTRY = {
  prompt_engineering: {
    label: '프롬프트 엔지니어링',
    title: '프롬프트 엔지니어링',
    action: 'module',
  },
  e621_event: {
    label: 'E621 연구모듈',
    title: 'E621 연구모듈',
    category: 'prompt_tools',
    action: 'module',
  },
  danbooru_browser: {
    label: '📦 Danbooru',
    title: 'Danbooru 웹 열기',
    category: 'prompt_tools',
    action: 'danbooru_browser',
    className: 'module-detached-tool',
  },
  // 구도 / 시점 제어(사용자 지시 2026-10-16) - 반구 위 관찰점 -> 구도 가중치 태그. 떠 있는 창(viewpointControlWindow).
  viewpoint_control: {
    label: '구도 / 시점 제어',
    title: '구도 / 시점 제어 - 반구로 시점을 고르면 구도 가중치 태그를 만든다',
    category: 'prompt_tools',
    action: 'viewpoint_control',
  },
  wildcard: {
    label: '와일드카드 관리',
    title: '와일드카드 관리',
    category: 'prompt_tools',
    action: 'module',
    shortcut: 'W',
  },
  // ⚠️ 어느 카테고리에도 안 실린다 = 드롭다운에 안 뜬다(2026-09-03). 항목만 지우고
  //    이 표는 남긴다 - `moduleIsActive('chunk')` 가 우클릭으로 열린 패널의 상태를
  //    여기로 물어보기 때문이다. 표까지 지우면 그 조회가 조용히 undefined 가 된다.
  chunk: {
    label: '와일드카드 청크',
    title: '와일드카드 청크',
    category: 'prompt_tools',
    action: 'chunk',
  },
  conditional_prompt: {
    label: '조건부 프롬프트',
    title: '조건부 프롬프트',
    category: 'prompt_tools',
    action: 'module',
  },
  // Wire-Flow · 조건부 와일드카드(사용자 지시 2026-10-31) - 노드 그래프 창(wireFlowWindow) + 줄 끝 [켜기] = 모드.
  // 모드가 켜지면 조건부 프롬프트 · E · S 가 일시 해제된다.
  wire_flow: {
    label: 'Wire-Flow (조건부 와일드카드)',
    title: 'Wire-Flow · 조건부 와일드카드 - 노드를 선으로 잇는 워크플로우',
    category: 'prompt_tools',
    action: 'wire_flow',
    badgeId: 'badgeWireFlow',
    categoryBadgeLabel: '',
    categoryBadgeClass: 'wire-flow',
  },
  event_stream: {
    label: '이벤트 스트림 설정',
    title: '이벤트 스트림 설정',
    category: 'prompt_tools',
    action: 'module',
    // 스트림 활성(EV 자동화) 시 카테고리 버튼에 분홍 EV 칩 표시.
    badgeId: 'badgeEventStream',
    categoryBadgeLabel: '',
    categoryBadgeClass: 'event-stream',
  },
  character: {
    label: 'Character',
    title: 'NAID4 Character',
    category: 'character_tools',
    action: 'module',
    modes: ['NAI'],
    shortcut: 'P',
    badgeId: 'badgeChar',
    categoryBadgeLabel: 'C',
    categoryBadgeClass: 'char',
  },
  character_reference: {
    label: 'Char Ref',
    title: 'Character Reference',
    category: 'character_tools',
    action: 'module',
    modes: ['NAI'],
    badgeId: 'badgeCharRef',
    categoryBadgeLabel: 'R',
    categoryBadgeClass: 'ref',
  },
  vibe_transfer: {
    label: 'Vibe',
    title: 'Vibe Transfer',
    category: 'character_tools',
    action: 'module',
    modes: ['NAI'],
    badgeId: 'badgeVibe',
    categoryBadgeLabel: 'V',
    categoryBadgeClass: 'vibe',
  },
  webui_resolution_preset: {
    label: '해상도 프리셋',
    title: 'WEBUI 해상도 프리셋',
    category: 'webui_tools',
    action: 'resolution_preset',
    modes: ['WEBUI'],
    presetMode: 'WEBUI',
  },
  webui_lora: {
    label: 'LoRA',
    title: 'LoRA · WEBUI',
    category: 'webui_tools',
    action: 'webui_lora',
    modes: ['WEBUI'],
  },
  webui_hiresfix_assist: {
    label: 'Hiresfix Assist',
    title: 'WEBUI Hiresfix Assist',
    category: 'webui_tools',
    action: 'webui_hiresfix_assist',
    modes: ['WEBUI'],
  },
  // NAI 해상도 밴드. WEBUI/COMFYUI 의 '해상도 프리셋' 과 **같은 자리**에 둔다 -
  // 같은 성격의 것을 다른 자리에 두면 사용자가 두 군데를 뒤진다.
  // ⚠️ `action` 이 다르다. 저 둘은 ANIMA 밴드(`resolution_preset`)를 쓰고 NAI 는
  //    자기 키(`nai_resolution_preset`)를 쓴다 - id 공간이 섞이면 안 된다.
  nai_resolution_band: {
    label: '해상도 프리셋',
    title: 'NAI 해상도 프리셋 (Small / Normal / Large / Wallpaper)',
    category: 'character_tools',
    action: 'nai_resolution_band',
    modes: ['NAI'],
  },
  comfyui_resolution_preset: {
    label: '해상도 프리셋',
    title: 'COMFYUI 해상도 프리셋',
    category: 'comfyui_tools',
    action: 'resolution_preset',
    modes: ['COMFYUI'],
    presetMode: 'COMFYUI',
  },
  comfyui_workflow_default: {
    label: '기본 워크플로우 전환',
    title: '기본 ComfyUI 워크플로우로 전환',
    category: 'comfyui_tools',
    action: 'comfyui_workflow_default',
    modes: ['COMFYUI'],
  },
  comfyui_workflow_upload: {
    label: '커스텀 워크플로우',
    title: 'ComfyUI 워크플로우 JSON/PNG/WEBP 업로드',
    category: 'comfyui_tools',
    action: 'comfyui_workflow_upload',
    modes: ['COMFYUI'],
  },
  comfyui_workflow_free_upload: {
    label: '커스텀 워크플로우 (Bypass)',
    title: 'Bypass ComfyUI 워크플로우 JSON 업로드',
    category: 'comfyui_tools',
    action: 'comfyui_workflow_free_upload',
    modes: ['COMFYUI'],
  },
  comfyui_open_web: {
    label: 'ComfyUI 웹 열기',
    title: '외부 브라우저에서 ComfyUI 열기',
    category: 'comfyui_tools',
    action: 'comfyui_open_web',
    modes: ['COMFYUI'],
    className: 'module-comfyui-tool',
  },
  // ANIMA 관리형 엔진 전용(사용자 지정 2026-09-27) — `anima: true` 는 관리형일 때만 보이고, 그때는
  // COMFYUI 전용 도구가 숨는다(고정 그래프라 워크플로 교체 · 웹 열기가 뜻이 없다). 해상도 프리셋은
  // COMFYUI 것과 같은 키(presetMode COMFYUI)를 쓴다 — app.js 가 같은 속성의 행을 전부 채운다.
  anima_resolution_preset: {
    label: '해상도 프리셋',
    title: 'ANIMA 해상도 프리셋',
    category: 'anima_tools',
    action: 'resolution_preset',
    modes: ['COMFYUI'],
    presetMode: 'COMFYUI',
    anima: true,
  },
  anima_lora: {
    label: 'LoRA',
    title: 'ANIMA LoRA — 직렬 LoRA 체인(순서 · 강도 · 켜기)',
    category: 'anima_tools',
    action: 'anima_lora',
    modes: ['COMFYUI'],
    anima: true,
    badgeId: 'badgeAnimaLora',
    categoryBadgeLabel: 'L',
  },
  automation: {
    label: 'Automation',
    title: 'Automation',
    category: 'assistant_tools',
    action: 'module',
    badgeId: 'badgeAuto',
  },
  // 아티스트 태그 관리(사용자 지시 2026-11-11) - 메인 프롬프트에 쓴 작가의 썸네일을 한 번 보여 주는 떠 있는 창(artistTagWindow).
  artist_tags: {
    label: '아티스트 태그 관리',
    title: '아티스트 태그 관리 - 메인 프롬프트에 쓴 작가의 썸네일을 봅니다',
    category: 'assistant_tools',
    action: 'artist_tags',
  },
  // 프리셋 벤치(사용자 지시 2026-11-19) - 의상 · 자세 · 표정 · 배경 세트를 골라 비교 생성하는 떠 있는 창(presetBenchWindow).
  // Fn › Preset 탭을 대치할 창이다 - 지금은 여기서 연다(탭 정리는 따로).
  preset_bench: {
    label: 'Presets 벤치',
    title: 'Presets 벤치 - 의상 · 자세 · 표정 · 배경 세트를 골라 비교 생성합니다',
    category: 'prompt_tools',
    action: 'preset_bench',
  },
};

// 단축키(Ctrl+글자) -> 모듈(사용자 지정 2026-09-29). 위 표의 `shortcut` 이 단 하나의 원본이다 - 단추 말풍선의
// 안내(' · Ctrl+W')도 거기서 나온다. 모듈이 아닌 것(Ctrl+Q = Tag Filter)은 만드는 쪽이 `shortcuts` 로 넘긴다.
const SHORTCUT_MODULES = new Map(Object.entries(MODULE_REGISTRY)
  .filter(([, config]) => config.shortcut)
  .map(([moduleId, config]) => [config.shortcut, moduleId]));

/** Ctrl(⌘)+글자면 그 글자(대문자), 아니면 ''. 글자는 `key` 로 먼저 본다 - 물리 키(code)로만 보면 AZERTY 의
 *  Ctrl+Z(되돌리기)가 Ctrl+W 자리라 와일드카드가 열린다. 한글 자판은 key 가 'ㅈ' · 'ㅔ' · 'ㅂ' 라 그때만 물리
 *  키로 본다(Ctrl+O 와 같은 사정). */
function shortcutLetter(event) {
  if (!(event.ctrlKey || event.metaKey) || event.altKey || event.shiftKey) return '';
  const key = String(event.key || '');
  return /^[a-z]$/i.test(key) ? key.toUpperCase()
    : (/^Key([A-Z])$/.exec(String(event.code || ''))?.[1] || '');
}

const WIRE_FLOW_VISIBLE = (() => {
  try { return globalThis.localStorage?.getItem('naia.wireFlow.dev') === '1'; } catch { return false; }
})();

const CATEGORY_REGISTRY = [
  {
    id: 'prompt_tools',
    label: '프롬프트 도구',
    title: '프롬프트 도구',
    // ⚠️ `chunk` 를 뺐다(사용자 지정 2026-09-03). 청크는 이제 도구 칩 줄의 [Chunk] 창이
    //    맡는다 - 편집·추가·관리가 전부 거기 있다.
    //    ⚠️ 옛 `chunkPanel.mjs` 은 이제 **열리는 길이 없다**. 우클릭 › [Add to Chunk] 도
    //    새 창으로 가게 바꿔서(`onAddToChunkWindow`), 그 파일은 지금 사실상 죽은 코드다.
    //    지우는 것은 별도 작업으로 둔다(31KB · 배선이 여러 곳).
    // Wire-Flow 는 아직 개발 중 - 런처 줄을 숨겨 들어가는 길만 막는다(사용자 지시 2026-11-02 · 코드는 그대로 싣는다).
    // 개발 중에 보려면 localStorage 'naia.wireFlow.dev' = '1' 뒤 새로고침.
    moduleIds: [...(WIRE_FLOW_VISIBLE ? ['wire_flow'] : []), 'preset_bench', 'event_stream', 'e621_event', 'wildcard', 'conditional_prompt', 'danbooru_browser', 'viewpoint_control'],
    // EV 칩을 합산 숫자가 아닌 개별 칩으로 렌더(NAI 전용 도구의 C/V 패턴).
    splitBadges: true,
  },
  {
    id: 'character_tools',
    label: 'NAI 전용 도구',
    title: 'NAI 전용 도구 (다른 모드에서 차단)',
    moduleIds: ['nai_resolution_band', 'character', 'character_reference', 'vibe_transfer'],
    splitBadges: true,
  },
  {
    id: 'webui_tools',
    label: 'WEBUI 전용 도구',
    title: 'WEBUI 전용 도구',
    moduleIds: ['webui_hiresfix_assist', 'webui_resolution_preset', 'webui_lora'],
  },
  {
    id: 'comfyui_tools',
    label: 'COMFYUI 전용 도구',
    title: 'COMFYUI 전용 도구',
    moduleIds: ['comfyui_resolution_preset', 'comfyui_workflow_default', 'comfyui_workflow_upload', 'comfyui_workflow_free_upload', 'comfyui_open_web'],
  },
  {
    id: 'anima_tools',
    label: 'ANIMA 전용 도구',
    title: 'ANIMA 전용 도구 (관리형 엔진)',
    moduleIds: ['anima_resolution_preset', 'anima_lora'],
    splitBadges: true,
  },
  {
    id: 'assistant_tools',
    label: '자동화 / 고급 기능',
    title: '자동화 / 고급 기능',
    moduleIds: ['automation', 'artist_tags'],
  },
];

export function createModuleLauncher({
  document,
  getMode,
  getCurrentModuleId,
  isModulePopupOpen,
  isChunkOpen,
  openModule,
  openChunkPanel,
  openDanbooruBrowser,
  // 구도 / 시점 제어 창 열기(다시 누르면 닫힌다) · 열려 있나.
  openViewpointControl = null,
  isViewpointControlOpen = () => false,
  // 아티스트 태그 관리 창 열기(다시 누르면 닫힌다) · 열려 있나.
  openArtistTags = null,
  isArtistTagsOpen = () => false,
  // 프리셋 벤치 창 열기(다시 누르면 닫힌다) · 열려 있나.
  openPresetBench = null,
  isPresetBenchOpen = () => false,
  // Wire-Flow 창 열기(다시 누르면 닫힌다) · 열려 있나 · 모드가 켜져 있나 · 모드 바꾸기.
  openWireFlow = null,
  isWireFlowOpen = () => false,
  isWireFlowOn = () => false,
  setWireFlowMode = null,
  getComfyUiWorkflowState,
  switchComfyUiWorkflowDefault,
  // '기본 워크플로우 전환' 옆 [Turbo] - 기본 워크플로 + anima-turbo 모델 + Turbo 값(12-02).
  switchComfyUiTurbo = null,
  uploadComfyUiWorkflow,
  uploadComfyUiFreeWorkflow,
  // 모드 단추 = 그 모드의 마지막 워크플로 되살리기(없으면 업로드) · 기억 칸 요약 다시 묻기(12-02).
  selectComfyUiWorkflowMode = null,
  refreshComfyUiWorkflowSlots = null,
  openComfyUiWeb,
  setModuleParam,
  naiReferenceBlocked = () => false,
  naiToolUnsupported = () => false,
  // 모듈 팝업이 아니라 떠 있는 창으로 사는 모듈(조건부 프롬프트)이 열려 있나.
  isWindowModuleOpen = () => false,
  // ANIMA 관리형 엔진인가 · LoRA 창 열기 · 열려 있나(09-27).
  isAnimaManaged = () => false,
  openWebuiLora = null,
  isWebuiLoraOpen = () => false,
  openAnimaLora = null,
  isAnimaLoraOpen = () => false,
  // 모듈이 아닌 단축키 {글자: 동작} - Ctrl+Q = Tag Filter(09-29). 표의 모듈 글자와 겹치면 모듈이 이긴다.
  shortcuts = {},
}) {
  const root = document.getElementById('moduleLauncher');
  let observer = null;
  let narrowQuery = null;
  let updateQueued = false;
  let tooltipEl = null;
  let tooltipOwner = null;
  let eventStreamState = {active: false};
  // Extensions 퀵 버튼(placement=카테고리)이 주입하는 동적 항목.
  // [{id, label, title, category: 'prompt_tools'|'assistant_tools', enabled}]
  let extensionItems = [];
  let onExtensionItemClick = null;

  function tooltipAttr(text) {
    return String(text || '')
      .replace(/&/g, '&amp;')
      .replace(/"/g, '&quot;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;');
  }

  function ensureTooltip() {
    if (tooltipEl) return tooltipEl;
    tooltipEl = document.createElement('div');
    tooltipEl.className = 'module-tooltip';
    document.body.append(tooltipEl);
    return tooltipEl;
  }

  function positionTooltip(target) {
    if (!tooltipEl || !target) return;
    const win = document.defaultView;
    const viewportWidth = document.documentElement.clientWidth || win.innerWidth;
    const viewportHeight = document.documentElement.clientHeight || win.innerHeight;
    const rect = target.getBoundingClientRect();
    const tipRect = tooltipEl.getBoundingClientRect();
    const gap = 8;
    let left = rect.left + rect.width / 2 - tipRect.width / 2;
    left = Math.max(gap, Math.min(left, viewportWidth - tipRect.width - gap));
    let top = rect.top - tipRect.height - gap;
    if (top < gap) top = rect.bottom + gap;
    top = Math.max(gap, Math.min(top, viewportHeight - tipRect.height - gap));
    tooltipEl.style.left = `${Math.round(left)}px`;
    tooltipEl.style.top = `${Math.round(top)}px`;
  }

  function showTooltip(target) {
    if (!target || !root?.contains(target)) return;
    const text = target.dataset.moduleTooltip || '';
    if (!text.trim()) return;
    const tooltip = ensureTooltip();
    tooltipOwner = target;
    tooltip.textContent = text;
    tooltip.classList.add('open');
    document.defaultView.requestAnimationFrame(() => {
      if (tooltipOwner === target) positionTooltip(target);
    });
  }

  function hideTooltip(target = null) {
    if (target && tooltipOwner && target !== tooltipOwner) return;
    tooltipOwner = null;
    if (tooltipEl) tooltipEl.classList.remove('open');
  }

  function findTooltipTarget(target) {
    const tooltipTarget = target?.closest?.('[data-module-tooltip]');
    return tooltipTarget && root?.contains(tooltipTarget) ? tooltipTarget : null;
  }

  function moduleTitle(moduleId) {
    return MODULE_REGISTRY[moduleId]?.title || moduleId;
  }

  function sendModuleParam(moduleId, key, value) {
    if (typeof setModuleParam === 'function') {
      setModuleParam(moduleId, key, value);
    } else if (typeof globalThis.setModuleParam === 'function') {
      globalThis.setModuleParam(moduleId, key, value);
    }
  }

  function isBlocked(moduleId) {
    const config = MODULE_REGISTRY[moduleId];
    if (!config) return false;
    if (!isVisibleInMode(moduleId)) return true;
    if (config.disabled) return true;
    // NAID3(V3)는 Character / Character Reference / Vibe Transfer 가 V4 계열과 사양이 달라
    // 일시 차단(사용자 요청). V3 는 V4 멀티 캐릭터/레퍼런스/바이브 스펙을 지원하지 않는다.
    if (['character', 'character_reference', 'vibe_transfer'].includes(moduleId) && naiReferenceBlocked()) {
      return true;
    }
    // 모델별 도구 능력(계약의 capabilities). V5 는 CR/VT 를 못 쓰지만 Character 는
    // 쓰므로 위 셋 묶음과 **따로** 본다.
    if (naiToolUnsupported(moduleId)) return true;
    // 모바일 차단(사용자 지정 2026-09-03). 캐릭터 프롬프트 모듈 팝업은 슬롯 다섯 + POS
    // 캔버스를 가로로 펼치는 화면이라 좁은 폭에서 쓸 수 없다. 모바일에서는 결과 화면의
    // 빠른 캐릭터 패널만 쓰게 한다(그쪽도 Manage 를 같은 이유로 감춘다).
    if (MOBILE_BLOCKED_MODULES.has(moduleId) && isNarrowViewport()) return true;
    if (moduleId === 'comfyui_workflow_default') {
      const state = typeof getComfyUiWorkflowState === 'function' ? getComfyUiWorkflowState() : null;
      // 이미 기본(그리고 Turbo 아님)일 때만 막는다 - Turbo 에서 누르면 기본 값으로 돌아간다.
      return !Boolean(state?.has_custom) && state?.basic_profiles?.active !== 'turbo';
    }
    return false;
  }

  function isActiveWorkflowMode(moduleId) {
    const state = typeof getComfyUiWorkflowState === 'function' ? getComfyUiWorkflowState() : null;
    const mode = state?.workflow_mode || (state?.has_custom ? 'custom' : 'basic');
    const turbo = state?.basic_profiles?.active === 'turbo';
    return (moduleId === 'comfyui_workflow_default' && mode === 'basic' && !turbo)
      || (moduleId === 'comfyui_workflow_upload' && mode === 'custom')
      || (moduleId === 'comfyui_workflow_free_upload' && mode === 'bypass');
  }

  const WORKFLOW_SLOT_KIND = {comfyui_workflow_upload: 'custom', comfyui_workflow_free_upload: 'bypass'};

  // 모드 단추 아래 "마지막: 파일이름" · 옆 [새 파일]. 기억이 없으면 둘 다 숨긴다(단추가 곧 업로드).
  function updateWorkflowSlotRows() {
    const state = typeof getComfyUiWorkflowState === 'function' ? getComfyUiWorkflowState() : null;
    root.querySelectorAll('[data-workflow-slot-row]').forEach(row => {
      const kind = row.dataset.workflowSlotRow;
      const slot = state?.slots?.[kind] || null;
      const nameEl = row.querySelector('[data-workflow-slot-name]');
      const newFile = row.querySelector('[data-workflow-new-file]');
      const name = slot ? (slot.file_name || '(이름 없음)') : '';
      if (nameEl) {
        nameEl.textContent = slot ? `마지막: ${name}` : '';
        nameEl.classList.toggle('hidden', !slot);
      }
      if (newFile) newFile.classList.toggle('hidden', !slot);
      row.classList.toggle('has-slot', Boolean(slot));
      const button = row.querySelector('.module-btn[data-module]');
      if (button) {
        const config = MODULE_REGISTRY[button.dataset.module];
        const active = (state?.workflow_mode || '') === kind;
        const tip = slot && !active ? `마지막 워크플로 되살리기 - ${name}` : (config?.title || '');
        button.setAttribute('data-module-tooltip', tip);
        button.setAttribute('aria-label', tip);
      }
    });
  }

  function profileText(values) {
    if (!values) return '';
    const parts = [];
    if (values.steps !== undefined && values.steps !== null && values.steps !== '') parts.push(`${values.steps} step`);
    const cfg = Number(values.cfg_scale);
    if (values.cfg_scale !== undefined && values.cfg_scale !== null && Number.isFinite(cfg)) {
      parts.push(`CFG ${Math.round(cfg * 100) / 100}`);
    }
    return parts.join(' · ');
  }

  // '기본 워크플로우 전환' 아래 기본 값 요약 · 옆 [Turbo] 아래 Turbo 값 요약 · 지금 쓰는 쪽 강조.
  function updateWorkflowBasicRow() {
    const row = root.querySelector('[data-workflow-basic-row]');
    if (!row) return;
    const state = typeof getComfyUiWorkflowState === 'function' ? getComfyUiWorkflowState() : null;
    const profiles = state?.basic_profiles || null;
    const basicText = profileText(profiles?.basic);
    const turboText = profileText(profiles?.turbo) || '8 step · CFG 1';
    const basicEl = row.querySelector('[data-workflow-basic-summary]');
    if (basicEl) {
      // 메뉴 폭(230px)에 [Turbo] 와 나란히 들어가게 값만 적는다 - '마지막:' 까지 붙이면 CFG 가 잘린다(라이브 실측).
      basicEl.textContent = basicText;
      basicEl.classList.toggle('hidden', !basicText);
    }
    const basicButton = row.querySelector('.module-btn[data-module]');
    if (basicButton) {
      const turboActive = profiles?.active === 'turbo';
      const model = profiles?.basic?.model;
      const tip = turboActive && basicText
        ? `기본 워크플로로 돌아가며 마지막 기본 값을 되살립니다 - ${basicText}${model ? ` · ${model}` : ''}`
        : (MODULE_REGISTRY.comfyui_workflow_default?.title || '');
      basicButton.setAttribute('data-module-tooltip', tip);
      basicButton.setAttribute('aria-label', tip);
    }
    const turboEl = row.querySelector('[data-workflow-turbo-summary]');
    if (turboEl) turboEl.textContent = turboText;
    const turboButton = row.querySelector('[data-workflow-turbo]');
    if (turboButton) {
      const mode = state?.workflow_mode || (state?.has_custom ? 'custom' : 'basic');
      turboButton.classList.toggle('module-workflow-active', mode === 'basic' && profiles?.active === 'turbo');
      const model = profiles?.turbo?.model;
      const tip = `Turbo - 기본 워크플로 + ${model || 'anima-turbo 모델'} · ${turboText}. 누르기 전 기본 값은 따로 기억합니다`;
      turboButton.setAttribute('data-module-tooltip', tip);
      turboButton.setAttribute('aria-label', tip);
    }
  }

  function isVisibleInMode(moduleId) {
    const config = MODULE_REGISTRY[moduleId];
    if (!config) return false;
    if (Array.isArray(config.modes) && config.modes.length && !config.modes.includes(getMode())) return false;
    // ANIMA 관리형이면 ANIMA 전용 도구만, 아니면 COMFYUI 전용 도구만 — 같은 자리를 나눠 쓴다.
    if (config.anima) return Boolean(isAnimaManaged());
    if (config.category === 'comfyui_tools' && isAnimaManaged()) return false;
    return true;
  }

  function visibleCategoryModules(category) {
    return category.moduleIds.filter(isVisibleInMode);
  }

  function renderModuleButton(moduleId, extraClass = '') {
    const config = MODULE_REGISTRY[moduleId];
    if (!config) return '';
    if (config.action === 'resolution_preset') {
      const mode = tooltipAttr(config.presetMode || '');
      const tooltip = tooltipAttr(config.title);
      return `
        <div class="module-resolution-preset-row" data-module="${moduleId}" data-resolution-preset-mode="${mode}" data-module-tooltip="${tooltip}">
          <label class="module-resolution-preset-toggle">
            <input type="checkbox" data-resolution-preset-enabled="${mode}" onchange="setResolutionPresetEnabled('${mode}', this.checked)">
            <span>${config.label}</span>
          </label>
          <select class="param-select module-resolution-preset-select" data-resolution-preset-select="${mode}" onchange="setResolutionPreset('${mode}', this.value)"></select>
        </div>
      `;
    }
    if (config.action === 'nai_resolution_band') {
      const tooltip = tooltipAttr(config.title);
      return `
        <div class="module-resolution-preset-row" data-module="${moduleId}" data-nai-band-row data-module-tooltip="${tooltip}">
          <label class="module-resolution-preset-toggle">
            <input type="checkbox" data-nai-band-enabled onchange="setNaiResolutionBandEnabled(this.checked)">
            <span>${config.label}</span>
          </label>
          <select class="param-select module-resolution-preset-select" data-nai-band-select onchange="setNaiResolutionBand(this.value)"></select>
        </div>
      `;
    }
    if (config.action === 'webui_hiresfix_assist') {
      const tooltip = tooltipAttr(config.title);
      return `
        <div class="module-hiresfix-assist-row" data-module="${moduleId}" data-module-tooltip="${tooltip}">
          <label class="module-hiresfix-assist-toggle">
            <input type="checkbox" data-webui-hiresfix-assist-enabled onchange="setWebUiHiresfixAssistEnabled(this.checked)">
            <span>${config.label}</span>
          </label>
          <div class="module-hiresfix-assist-targets" role="group" aria-label="Hiresfix Assist base resolution">
            <button type="button" class="module-hiresfix-assist-target" data-webui-hiresfix-assist-target="512" aria-pressed="false" onclick="setWebUiHiresfixAssistTarget(512)">512^2</button>
            <button type="button" class="module-hiresfix-assist-target" data-webui-hiresfix-assist-target="768" aria-pressed="false" onclick="setWebUiHiresfixAssistTarget(768)">768^2</button>
          </div>
        </div>
      `;
    }
    if (moduleId === 'wire_flow') {
      const tooltip = tooltipAttr(config.title);
      return `
        <div class="module-wire-flow-row" data-module-wire-flow>
          <button type="button" class="module-btn module-menu-item" data-module="wire_flow" aria-label="${tooltip}" data-module-tooltip="${tooltip}" data-module-static-disabled="0">
            <span>${config.label}</span><span class="module-badge hidden" id="badgeWireFlow"></span>
          </button>
          <label class="module-wire-flow-toggle" data-module-tooltip="켜면 조건부 프롬프트 · E · S 가 일시 해제되고 W 가 뜹니다">
            <input type="checkbox" data-wire-flow-toggle aria-label="Wire-Flow 모드">
            <span>켜기</span>
          </label>
        </div>
      `;
    }
    if (moduleId === 'comfyui_workflow_default') {
      const tooltip = tooltipAttr(config.title);
      return `
        <div class="module-workflow-slot-row has-slot module-workflow-basic-row" data-workflow-basic-row>
          <button type="button" class="module-btn module-menu-item module-workflow-slot-main" data-module="${moduleId}" aria-label="${tooltip}" data-module-tooltip="${tooltip}" data-module-static-disabled="0">
            <span class="module-workflow-slot-text"><span>${config.label}</span><small class="module-workflow-slot-name hidden" data-workflow-basic-summary></small></span>
          </button>
          <button type="button" class="module-workflow-new-file module-workflow-turbo" data-workflow-turbo data-module-tooltip="Turbo">
            <span class="module-workflow-slot-text"><span>Turbo</span><small class="module-workflow-slot-name" data-workflow-turbo-summary>8 step · CFG 1</small></span>
          </button>
        </div>
      `;
    }
    if (WORKFLOW_SLOT_KIND[moduleId]) {
      const kind = WORKFLOW_SLOT_KIND[moduleId];
      const tooltip = tooltipAttr(config.title);
      return `
        <div class="module-workflow-slot-row" data-workflow-slot-row="${kind}">
          <button type="button" class="module-btn module-menu-item module-workflow-slot-main" data-module="${moduleId}" aria-label="${tooltip}" data-module-tooltip="${tooltip}" data-module-static-disabled="0">
            <span class="module-workflow-slot-text"><span>${config.label}</span><small class="module-workflow-slot-name hidden" data-workflow-slot-name></small></span>
          </button>
          <button type="button" class="module-workflow-new-file hidden" data-workflow-new-file="${kind}" data-module-tooltip="새 워크플로 파일 올리기 - 이 모드의 기억을 새 파일로 바꿉니다">새 파일</button>
        </div>
      `;
    }
    if (moduleId === 'event_stream') {
      const tooltip = tooltipAttr(config.title);
      return `
        <div class="module-event-stream-row" data-module-event-stream>
          <button type="button" class="module-btn module-menu-item module-event-stream-settings" data-module="event_stream" aria-label="${tooltip}" data-module-tooltip="${tooltip}" data-module-static-disabled="0">
            <span>${config.label}</span><span class="module-badge hidden" id="badgeEventStream"></span>
          </button>
          <label class="module-event-stream-toggle" data-module-tooltip="이벤트 스트림 활성">
            <input type="checkbox" data-event-stream-toggle aria-label="이벤트 스트림 활성">
            <span>활성</span>
          </label>
        </div>
      `;
    }
    const badge = config.badgeId
      ? `<span class="module-badge hidden" id="${config.badgeId}"></span>`
      : '';
    const className = ['module-btn', extraClass, config.className || ''].filter(Boolean).join(' ');
    const disabledReason = config.disabledReason ? ` — ${config.disabledReason}` : '';
    const shortcutHint = config.shortcut ? ` · Ctrl+${config.shortcut}` : '';
    const tooltip = tooltipAttr(`${config.title}${disabledReason}${shortcutHint}`);
    return `
      <button type="button" class="${className}" data-module="${moduleId}" aria-label="${tooltip}" data-module-tooltip="${tooltip}" data-module-static-disabled="${config.disabled ? '1' : '0'}">
        <span>${config.label}</span>${badge}
      </button>
    `;
  }

  function renderExtensionItem(item) {
    // Settings에서 꺼진 확장은 항목 자체가 안 온다(노출 계약). armedOff는
    // "작동만 멈춤"(팝업 Activate OFF) — 노출은 유지하되 흐리게 표시.
    const tooltip = tooltipAttr(item.title || item.label);
    const offClass = item.armedOff ? ' ext-armed-off' : '';
    return `
      <button type="button" class="module-btn module-menu-item ext-launcher-item${offClass}" data-ext-item="${tooltipAttr(item.id)}" aria-label="${tooltip}" data-module-tooltip="${tooltip}">
        <span>🧩 ${tooltipAttr(item.label)}</span>
      </button>
    `;
  }

  function renderCategory(category) {
    const items = category.moduleIds.map(moduleId => renderModuleButton(moduleId, 'module-menu-item')).join('');
    const extItems = extensionItems
      .filter(item => item.category === category.id)
      .map(renderExtensionItem)
      .join('');
    return `
      <div class="module-category" data-module-category="${category.id}">
        <button type="button" class="module-btn module-category-btn" data-category-toggle="${category.id}" aria-label="${tooltipAttr(category.title)}" data-module-tooltip="${tooltipAttr(category.title)}">
          <span class="module-category-label">${category.label}</span><span class="module-category-badges hidden"></span>
        </button>
        <div class="module-category-menu" role="menu" aria-label="${category.title}">
          <div class="module-category-title">${category.title}</div>
          ${items}
          ${extItems}
        </div>
      </div>
    `;
  }

  function setExtensionItems(items, onClick) {
    extensionItems = Array.isArray(items) ? items : [];
    if (typeof onClick === 'function') onExtensionItemClick = onClick;
    render();
    updateState();
  }

  function render() {
    if (!root) return;
    // [Quick] = 즐겨찾기한 PE 프리셋으로 바로 바꾸는 판(peQuickSwitch.mjs - 사용자 지시 2026-10-23). 보임은 body[data-pe-quick-state].
    const peQuick = `<button type="button" class="module-btn pe-quick-btn" data-pe-quick aria-haspopup="dialog" aria-expanded="false"`
      + ` aria-label="Quick PE" data-module-tooltip="Quick — 즐겨찾기한 PE 프리셋으로 바로 바꾸기">Quick</button>`;
    root.innerHTML = [
      `<div class="module-pe-wrap">${renderModuleButton('prompt_engineering', 'module-primary-btn')}${peQuick}</div>`,
      ...CATEGORY_REGISTRY.map(renderCategory),
    ].join('');
  }

  function closeMenus(exceptCategory = '') {
    if (!root) return;
    root.querySelectorAll('.module-category.menu-open').forEach(category => {
      if (category.dataset.moduleCategory !== exceptCategory) {
        category.classList.remove('menu-open');
      }
    });
    hideTooltip();
  }

  function toggleCategory(categoryId) {
    if (!root) return;
    const category = root.querySelector(`.module-category[data-module-category="${categoryId}"]`);
    if (!category || category.classList.contains('hidden')) return;
    const willOpen = !category.classList.contains('menu-open');
    closeMenus(categoryId);
    category.classList.toggle('menu-open', willOpen);
    updateState();
    // 프리셋 적용은 서버에서 기억 칸을 바꾼다 - 메뉴를 열 때 "마지막: …" 을 새로 받는다.
    if (willOpen && categoryId === 'comfyui_tools') refreshComfyUiWorkflowSlots?.();
  }

  function launchModule(moduleId) {
    const config = MODULE_REGISTRY[moduleId];
    if (!config || isBlocked(moduleId)) return;
    closeMenus();
    if (config.action === 'chunk') {
      openChunkPanel(null, true);
    } else if (config.action === 'danbooru_browser') {
      openDanbooruBrowser?.();
    } else if (config.action === 'viewpoint_control') {
      openViewpointControl?.();
    } else if (config.action === 'artist_tags') {
      openArtistTags?.();
    } else if (config.action === 'preset_bench') {
      openPresetBench?.();
    } else if (config.action === 'wire_flow') {
      openWireFlow?.();
    } else if (config.action === 'comfyui_workflow_default') {
      switchComfyUiWorkflowDefault?.();
    } else if (config.action === 'comfyui_workflow_upload') {
      if (selectComfyUiWorkflowMode) selectComfyUiWorkflowMode('custom');
      else uploadComfyUiWorkflow?.();
    } else if (config.action === 'comfyui_workflow_free_upload') {
      if (selectComfyUiWorkflowMode) selectComfyUiWorkflowMode('bypass');
      else uploadComfyUiFreeWorkflow?.();
    } else if (config.action === 'comfyui_open_web') {
      openComfyUiWeb?.();
    } else if (config.action === 'webui_lora') {
      openWebuiLora?.();
    } else if (config.action === 'anima_lora') {
      openAnimaLora?.();
    } else {
      openModule(moduleId);
    }
    updateState();
  }

  function visibleBadges(category) {
    return category.moduleIds
      .map(moduleId => {
        const config = MODULE_REGISTRY[moduleId];
        const badge = config?.badgeId ? document.getElementById(config.badgeId) : null;
        if (!badge || badge.classList.contains('hidden') || !badge.textContent.trim()) return null;
        return {
          moduleId,
          // ?? : EV처럼 라벨 없이 배지 값만 쓰는 칩 허용(''는 유효한 라벨).
          label: config.categoryBadgeLabel ?? config.label,
          className: config.categoryBadgeClass || '',
          title: config.title,
          value: badge.textContent.trim(),
        };
      })
      .filter(Boolean);
  }

  function activeExtensionsFor(category) {
    // 활성(armed) Extension 칩 — "내가 켜둔 확장이 있다"를 카테고리 헤더에서
    // 바로 알 수 있게 한다(연주황 E{n}, NAI 전용 도구의 C/V 칩 패턴).
    return extensionItems.filter(item => item.category === category.id && !item.armedOff);
  }

  function appendExtensionBadge(badgeGroup, activeExts) {
    const chip = document.createElement('span');
    chip.className = 'module-category-badge module-category-badge-ext';
    chip.textContent = `E${activeExts.length}`;
    const names = activeExts.map(item => item.label).join(', ');
    chip.setAttribute('aria-label', `활성 Extension: ${names}`);
    chip.dataset.moduleTooltip = `활성 Extension: ${names}`;
    badgeGroup.append(chip);
  }

  function applyCategoryBadge(category, categoryEl) {
    const badgeGroup = categoryEl.querySelector('.module-category-badges');
    if (!badgeGroup) return;
    const badges = visibleBadges(category);
    const activeExts = activeExtensionsFor(category);
    if (!badges.length && !activeExts.length) {
      if (badgeGroup.dataset.badgeSignature === '' && badgeGroup.classList.contains('hidden')) return;
      badgeGroup.dataset.badgeSignature = '';
      badgeGroup.classList.add('hidden');
      badgeGroup.replaceChildren();
      return;
    }
    const extSignature = activeExts.map(item => item.id).join(',');
    const signature = (category.splitBadges
      ? badges.map(badge => `${badge.moduleId}:${badge.value}`).join('|')
      : badges.map(badge => badge.value).join('|')) + `#ext:${extSignature}`;
    if (badgeGroup.dataset.badgeSignature === signature && !badgeGroup.classList.contains('hidden')) return;
    badgeGroup.dataset.badgeSignature = signature;
    badgeGroup.replaceChildren();
    if (category.splitBadges || !badges.length) {
      badges.forEach(badge => {
        const chip = document.createElement('span');
        chip.className = `module-category-badge module-category-badge-${badge.className || badge.moduleId}`;
        chip.textContent = `${badge.label}${badge.value}`;
        chip.setAttribute('aria-label', `${badge.title}: ${badge.value}`);
        chip.dataset.moduleTooltip = `${badge.title}: ${badge.value}`;
        badgeGroup.append(chip);
      });
      if (activeExts.length) appendExtensionBadge(badgeGroup, activeExts);
      badgeGroup.classList.remove('hidden');
      return;
    }
    const values = badges.map(badge => badge.value);
    const numericValues = values.map(value => Number(value)).filter(value => Number.isFinite(value));
    const chip = document.createElement('span');
    chip.className = 'module-category-badge';
    chip.textContent = numericValues.length === values.length
      ? String(numericValues.reduce((sum, value) => sum + value, 0))
      : (values.length === 1 ? values[0] : String(values.length));
    badgeGroup.append(chip);
    if (activeExts.length) appendExtensionBadge(badgeGroup, activeExts);
    badgeGroup.classList.remove('hidden');
  }

  function moduleIsActive(moduleId) {
    if (moduleId === 'chunk') return isChunkOpen();
    if (MODULE_REGISTRY[moduleId]?.action === 'danbooru_browser') return false;
    if (MODULE_REGISTRY[moduleId]?.action === 'viewpoint_control') return Boolean(isViewpointControlOpen());
    if (MODULE_REGISTRY[moduleId]?.action === 'artist_tags') return Boolean(isArtistTagsOpen());
    if (MODULE_REGISTRY[moduleId]?.action === 'preset_bench') return Boolean(isPresetBenchOpen());
    if (MODULE_REGISTRY[moduleId]?.action === 'wire_flow') return Boolean(isWireFlowOpen());
    if (MODULE_REGISTRY[moduleId]?.action === 'webui_lora') return Boolean(isWebuiLoraOpen());
    if (MODULE_REGISTRY[moduleId]?.action === 'anima_lora') return Boolean(isAnimaLoraOpen());
    if (isWindowModuleOpen(moduleId)) return true;
    return isModulePopupOpen() && getCurrentModuleId() === moduleId;
  }

  function updateState() {
    if (!root) return;
    root.querySelectorAll('.module-btn[data-module]').forEach(button => {
      const moduleId = button.dataset.module;
      const visible = isVisibleInMode(moduleId);
      const blocked = isBlocked(moduleId);
      button.classList.toggle('hidden', !visible);
      button.classList.toggle('nai-only-disabled', blocked);
      button.classList.toggle('module-static-disabled', button.dataset.moduleStaticDisabled === '1');
      button.classList.toggle('module-workflow-active', visible && isActiveWorkflowMode(moduleId));
      button.classList.toggle('event-stream-enabled', moduleId === 'event_stream' && Boolean(eventStreamState.active));
      if (moduleId === 'event_stream') {
        const evBadge = document.getElementById('badgeEventStream');
        if (evBadge) {
          const streamOn = Boolean(eventStreamState.active);
          evBadge.textContent = streamOn ? 'EV' : '';
          evBadge.classList.toggle('hidden', !streamOn);
        }
      }
      button.disabled = blocked;
      button.classList.toggle('active', visible && moduleIsActive(moduleId));
    });
    updateWorkflowSlotRows();
    updateWorkflowBasicRow();
    const wireFlowOn = Boolean(isWireFlowOn());
    const wfBadge = document.getElementById('badgeWireFlow');
    if (wfBadge) {
      wfBadge.textContent = wireFlowOn ? 'W' : '';
      wfBadge.classList.toggle('hidden', !wireFlowOn);
    }
    root.querySelectorAll('[data-module-wire-flow]').forEach(row => {
      row.classList.toggle('active', wireFlowOn);
      const checkbox = row.querySelector('[data-wire-flow-toggle]');
      if (checkbox && checkbox.checked !== wireFlowOn) checkbox.checked = wireFlowOn;
    });
    root.querySelectorAll('[data-module-event-stream]').forEach(row => {
      row.classList.toggle('active', Boolean(eventStreamState.active));
      const checkbox = row.querySelector('[data-event-stream-toggle]');
      if (checkbox && checkbox.checked !== Boolean(eventStreamState.active)) {
        checkbox.checked = Boolean(eventStreamState.active);
      }
    });
    CATEGORY_REGISTRY.forEach(category => {
      const categoryEl = root.querySelector(`.module-category[data-module-category="${category.id}"]`);
      if (!categoryEl) return;
      const button = categoryEl.querySelector('.module-category-btn');
      const visibleModules = visibleCategoryModules(category);
      const visible = visibleModules.length > 0;
      categoryEl.classList.toggle('hidden', !visible);
      if (!visible) {
        categoryEl.classList.remove('menu-open');
        return;
      }
      const anyActive = visibleModules.some(moduleIsActive);
      const allBlocked = visibleModules.length > 0 && visibleModules.every(isBlocked);
      const hasStatus = visibleModules.some(moduleId => {
        if (moduleId === 'event_stream' && eventStreamState.active) return true;
        if (moduleId === 'wire_flow' && isWireFlowOn()) return true;
        const leaf = root.querySelector(`.module-btn[data-module="${moduleId}"]`);
        return leaf?.classList.contains('auto-active')
          || leaf?.classList.contains('char-active')
          || leaf?.classList.contains('charref-active')
          || leaf?.classList.contains('vibe-active');
      });
      categoryEl.classList.toggle('category-active', anyActive);
      categoryEl.classList.toggle('category-blocked', allBlocked);
      categoryEl.classList.toggle('category-status', hasStatus);
      if (button) {
        button.classList.toggle('active', anyActive || categoryEl.classList.contains('menu-open'));
        button.classList.toggle('module-category-disabled', allBlocked);
        button.classList.toggle('category-status', hasStatus);
        button.disabled = false;
      }
      applyCategoryBadge(category, categoryEl);
    });
  }

  function observeRoot() {
    if (observer && root) {
      observer.observe(root, {
        subtree: true, attributes: true, childList: true, characterData: true,
        attributeFilter: ['class', 'disabled'],
      });
    }
  }

  function scheduleUpdateState() {
    if (updateQueued) return;
    updateQueued = true;
    document.defaultView.requestAnimationFrame(() => {
      updateQueued = false;
      // updateState()는 root 하위의 class/disabled를 바꾼다 → 이를 관찰하는
      // MutationObserver가 다시 fire → scheduleUpdateState → rAF → updateState …
      // 매 프레임 도는 무한 rAF 루프(idle GPU 점유)였다. 자기 변경은 관찰에서
      // 빼기 위해 disconnect→updateState→reconnect.
      if (observer) observer.disconnect();
      try { updateState(); } finally { observeRoot(); }
    });
  }

  function bind() {
    if (!root) return;
    root.addEventListener('click', event => {
      if (event.target.closest('[data-event-stream-toggle], [data-wire-flow-toggle]')) return;
      const categoryToggle = event.target.closest('[data-category-toggle]');
      if (categoryToggle && root.contains(categoryToggle)) {
        event.preventDefault();
        toggleCategory(categoryToggle.dataset.categoryToggle);
        return;
      }
      const extItem = event.target.closest('[data-ext-item]');
      if (extItem && root.contains(extItem)) {
        event.preventDefault();
        // 메뉴를 닫으면 항목 rect가 0,0이 되므로 닫기 전에 캡처해서 넘긴다
        // (퀵 팝업 앵커 포지셔닝용).
        const anchorRect = extItem.getBoundingClientRect();
        closeMenus();
        onExtensionItemClick?.(extItem.dataset.extItem, anchorRect);
        return;
      }
      const turbo = event.target.closest('[data-workflow-turbo]');
      if (turbo && root.contains(turbo)) {
        event.preventDefault();
        closeMenus();
        switchComfyUiTurbo?.();
        return;
      }
      const newFile = event.target.closest('[data-workflow-new-file]');
      if (newFile && root.contains(newFile)) {
        event.preventDefault();
        closeMenus();
        if (newFile.dataset.workflowNewFile === 'bypass') uploadComfyUiFreeWorkflow?.();
        else uploadComfyUiWorkflow?.();
        return;
      }
      const moduleButton = event.target.closest('.module-btn[data-module]');
      if (moduleButton && root.contains(moduleButton)) {
        event.preventDefault();
        launchModule(moduleButton.dataset.module);
      }
    });
    root.addEventListener('change', event => {
      const wfToggle = event.target.closest('[data-wire-flow-toggle]');
      if (wfToggle && root.contains(wfToggle)) {
        event.preventDefault();
        setWireFlowMode?.(Boolean(wfToggle.checked));
        return;
      }
      const toggle = event.target.closest('[data-event-stream-toggle]');
      if (!toggle || !root.contains(toggle)) return;
      event.preventDefault();
      eventStreamState = {...eventStreamState, active: Boolean(toggle.checked)};
      updateState();
      sendModuleParam('event_stream', 'active', String(Boolean(toggle.checked)));
    });
    document.addEventListener('pointerdown', event => {
      // ⚠️ 커스텀 셀렉트(`customSelects.mjs`)는 목록과 미리보기를 **`document.body`
      //    에 붙인다** - 런처 root 밖이라 여기서 '바깥 클릭' 으로 읽혔다. 그래서
      //    해상도 프리셋에서 항목을 고르는 순간 팝업이 닫히고 선택이 반영되지
      //    않았다(사용자 제보 2026-08-28). 그 목록은 **런처 UI 의 일부**다.
      //
      //    WEBUI/COMFYUI 의 해상도 프리셋도 같은 자리에 있어 같은 증상이었다 -
      //    NAI 밴드를 넣으면서 드러났을 뿐 새 버그가 아니다.
      const target = event.target;
      if (target instanceof Element
          && target.closest('.custom-select-menu, .custom-select-preview')) {
        return;
      }
      if (!root.contains(target)) closeMenus();
    }, true);
    root.addEventListener('pointerover', event => {
      const target = findTooltipTarget(event.target);
      if (target) showTooltip(target);
    });
    root.addEventListener('pointermove', () => {
      if (tooltipOwner) positionTooltip(tooltipOwner);
    });
    root.addEventListener('pointerout', event => {
      if (tooltipOwner && !tooltipOwner.contains(event.relatedTarget)) hideTooltip(tooltipOwner);
    });
    root.addEventListener('focusin', event => {
      const target = findTooltipTarget(event.target);
      if (target) showTooltip(target);
    });
    root.addEventListener('focusout', event => {
      const target = findTooltipTarget(event.target);
      if (target) hideTooltip(target);
    });
    document.addEventListener('keydown', event => {
      if (event.key === 'Escape') closeMenus();
    });
    // Ctrl+W 와일드카드 관리 · Ctrl+P 캐릭터 프롬프트 · Ctrl+Q Tag Filter(넘겨받은 동작)(사용자 지정 2026-09-29) -
    // 단추를 누른 것과 같다: 다시 누르면
    // 닫히고(모듈 팝업 토글), 막힌 모듈이면 openModule 의 가드가 까닭을 토스트로 알린다(NAI 모드 전용 · NAID3 ·
    // 좁은 화면). 캡처로 받는다 - 전역 단축키(Ctrl+Enter)를 막으려고 전파를 멈추는 창 · 판에 같이 걸리지 않게
    // (Ctrl+E · Ctrl+O 와 같다). Ctrl+P 는 브라우저의 인쇄를 대신 가져온다.
    // ⚠️ 브라우저 탭의 Ctrl+W 는 브라우저 몫(탭 닫기)이라 페이지가 막을 수 없다 - 앱 창은 메뉴가 없어 여기로 온다.
    document.addEventListener('keydown', event => {
      const letter = shortcutLetter(event);
      const moduleId = SHORTCUT_MODULES.get(letter) || '';
      const action = moduleId || !letter ? null : shortcuts[letter];
      if (!moduleId && typeof action !== 'function') return;
      event.preventDefault();
      if (event.repeat) return;           // 누르고 있으면 열고 닫기를 되풀이한다
      closeMenus();
      if (moduleId) openModule(moduleId);
      else action();
      updateState();
    }, true);
    observer = new MutationObserver(scheduleUpdateState);
    observeRoot();
    // 폭이 기준선을 넘나들면 MOBILE_BLOCKED_MODULES 의 판정이 뒤집힌다. 여기서
    // 다시 그려 주지 않으면 창을 좁힌 뒤에도 캐릭터 버튼이 살아 있다.
    if (typeof window !== 'undefined' && window.matchMedia) {
      narrowQuery = window.matchMedia('(max-width: 767px)');
      narrowQuery.addEventListener?.('change', scheduleUpdateState);
    }
    updateState();
  }

  function cleanup() {
    narrowQuery?.removeEventListener?.('change', scheduleUpdateState);
    narrowQuery = null;
    if (observer) observer.disconnect();
    observer = null;
    hideTooltip();
    tooltipEl?.remove();
    tooltipEl = null;
  }

  return {
    render,
    bind,
    cleanup,
    closeMenus,
    openCategory: toggleCategory,
    updateState,
    updateEventStreamState(state = {}) {
      eventStreamState = {...eventStreamState, ...state, active: Boolean(state.active)};
      updateState();
    },
    setExtensionItems,
    moduleTitle,
  };
}
