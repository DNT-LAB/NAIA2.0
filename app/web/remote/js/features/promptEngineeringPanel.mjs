// 전처리 옵션의 키 · 이름. 키는 서버와 같다 - 이름만 한글이다(PE 개편 2단계 2026-10-15 · 사용자 지시 '특징 제거 계열 한글화').
// 이름은 묶음(PP_GROUPS) 머리가 '이름 제거' · '특징 제거' 를 말하므로 '작가' · '의상' 처럼 짧게 쓴다.
const PP_OPTIONS = [
  ['remove_author', '작가'],
  ['remove_work_title', '작품명'],
  ['remove_character_name', '캐릭터 이름'],
  ['remove_character_features', '캐릭터 특징'],
  ['remove_clothes', '의상'],
  ['remove_clothing_event', '의상 이벤트'],
  ['remove_color', '색상'],
  ['remove_location_and_background_color', '장소 · 배경'],
  ['remove_expression', '표정'],
  ['remove_pose_action', '포즈 · 동작'],
  ['remove_meta_tags', '메타 태그'],
  ['remove_object_tags', '사물'],
  ['remove_noise_tags', '저빈도 태그'],
  ['closed_eyes_sync', '눈 구도 동기화'],
  ['e621_auto_boost', 'e621 자동 보강'],
  ['danbooru_auto_weight', 'Danbooru 자동 가중치'],
  ['tag_implication_compression', '함의 태그 압축'],
  ['category_annotation', '카테고리 주석'],
];

// 행의 묶음(docs/PE_WINDOW_REDESIGN_2026_10_15.md §3.3). 여기 없는 키(서버가 새로 준 옵션)는 맨 뒤 '기타' 에 영문 그대로.
// 'AI 부스트'(세션 토글 - 전처리 옵션이 아니다)는 '가중치 · 보강' 의 끝에 붙는다.
const PP_GROUPS = [
  ['이름 제거', ['remove_author', 'remove_work_title', 'remove_character_name']],
  ['특징 제거', ['remove_character_features', 'remove_clothes', 'remove_clothing_event', 'remove_color',
    'remove_location_and_background_color', 'remove_expression', 'remove_pose_action', 'remove_meta_tags',
    'remove_object_tags', 'remove_noise_tags']],
  ['다듬기', ['closed_eyes_sync', 'tag_implication_compression', 'category_annotation']],
  ['가중치 · 보강', ['e621_auto_boost', 'danbooru_auto_weight']],
];
const PP_BOOST_GROUP = '가중치 · 보강';

// 행 끝의 ⚙ - 예전 Tools 줄의 설정 단추를 그 기능의 행으로 옮겼다(결정 D2). [여는 함수, 이름].
const PP_GEARS = {
  e621_auto_boost: ['openPeE621Panel()', 'e621 자동 보강 설정'],
  danbooru_auto_weight: ['openPeDanbooruPanel()', 'Danbooru 자동 가중치 설정'],
};

// Preprocessing Options 각 항목의 700ms 호버 툴팁(간단 기능 설명).
const PP_DESCRIPTIONS = {
  remove_author: '랜덤 프롬프트에서 아티스트 태그를 제거합니다.',
  remove_work_title: '작품명(저작권) 태그를 제거합니다.',
  remove_character_name: '캐릭터 이름 태그를 제거합니다.',
  remove_character_features: '캐릭터 고유 외형 태그(머리·눈 등 식별 특징)를 제거합니다.',
  remove_clothes: '의상 태그를 제거합니다.',
  remove_clothing_event: '의상 관련 상황·이벤트 태그를 제거합니다.',
  remove_color: '색상 태그를 제거합니다.',
  remove_location_and_background_color: '장소·배경 태그를 제거합니다.',
  remove_expression: '표정 태그를 제거합니다.',
  remove_pose_action: '포즈·동작 태그를 제거합니다.',
  remove_meta_tags: '메타 태그(highres, commentary 등)를 제거합니다.',
  remove_object_tags: '사물 태그를 제거합니다.',
  remove_noise_tags: '저빈도(희귀) 노이즈 태그를 제거합니다.',
  closed_eyes_sync: '원본 랜덤 프롬프트에 눈 색 · 눈동자 태그가 없고 안대 · 감은 눈 · 얼굴이 화면 밖 같은 구도일 때, Prefix · Postfix · 와일드카드 · 캐릭터 프롬프트에서 나온 눈 색 · 눈동자 태그를 숨깁니다. 잠든 모습 · 뒷모습은 원본에 다른 눈 · 시선 태그가 없을 때만 숨깁니다.',
  e621_auto_boost: '현재 프롬프트에 어울리는 e621 태그를 추천하고 설정한 강도로 추가합니다.',
  danbooru_auto_weight: 'Danbooru 태그에 빈도 기반 자동 가중치를 적용합니다.',
  tag_implication_compression: '상위 태그가 함의하는 중복 하위 태그를 압축(제거)합니다.',
  category_annotation: '랜덤 프롬프트를 카테고리별로 묶고 #특징: #의상: #표정: 같은 주석을 줄마다 붙여 보여줍니다. 주석은 생성에 나가지 않습니다.',
};
const PE_DEBUG_OVERLAY_GUIDE = '디버그 — Result 화면 오른쪽 위에 지금 보이는 그림의 PE 기록을 띄웁니다: 와일드카드가 무엇으로 펼쳐졌는지(노랑) · 단계마다 지워지고(빨강) 더해진(초록) 태그.\\n\\n읽기 전용입니다 - 태그 보호 · 필터 설정은 Setting & Preview 에서 합니다.';
const PE_PREPROCESSING_GUIDE = '전처리 — 랜덤(Danbooru) 프롬프트에서 원치 않는 카테고리 태그를 자동으로 걸러내거나, 가중치·태그 정합을 적용해 프롬프트를 다듬습니다.\\n\\n각 항목에 마우스를 올리면 기능 설명이 나옵니다. (WC Solo 모드에서는 적용되지 않습니다)';

const PE_QUICK_PRESET_GUIDE = [
  'Quick Preset — 프롬프트 엔지니어링 설정과 생성 파라미터를 하나로 묶어 저장/불러옵니다. 드롭다운에서 고르면 즉시 적용됩니다.',
  '포함 항목: Prefix·Postfix·Auto-Hide 프롬프트, Preprocessing 옵션, 그리고 생성 파라미터(모델·스텝·CFG·샘플러·해상도 등)와 프롬프트/네거티브.',
  '[Add] 현재 설정을 새 프리셋으로 저장 · [Manage] 이름 변경·삭제·썸네일 관리. 프리셋은 API 모드(NAI/WEBUI/COMFYUI)별로 구분되어 저장됩니다.',
  '랜덤 프리셋(*randomized) — Random 을 누를 때마다 풀에서 프리셋 하나를 뽑아 그 Prefix·Postfix 를 씁니다(뽑힌 글은 읽기 전용입니다 — 고치려면 풀의 프리셋을 고치세요). '
    + '[Add] › [랜덤 프리셋으로 적용] 으로 여러 개 만들 수 있고, 만든 랜덤 프리셋은 그때의 모델·생성 설정·네거티브를 기억합니다 '
    + '(NAI4.5 용 · NAI5 용을 따로 두고, 고르면 그 설정으로 넘어갑니다). 풀은 [Manage] 에서 채웁니다.',
  '*snapshot — Fn › Snapshot 에서 스냅샷을 불러온 뒤의 임시 프리셋입니다. 여기서 고친 것은 프리셋 파일이 아니라 '
    + '그 임시 작업본에만 남습니다. 프리셋으로 남기려면 [Add] 로 새 프리셋을 만드세요.',
].join('\\n\\n');

/** 갈래가 없는 랜덤 칸인가(기본 `*randomized`). 더한 칸은 모델을 기억해 배지와 갈래가 있다 - 프리셋처럼 걸린다. */
function isGrouplessRandomized(option) {
  return !!option && option.dataset.randomized === '1' && !option.dataset.modelLabel;
}

// 갈래 아래 모델 콤보(사용자 지정 2026-12-02). NAI5 · NAI4.5 는 늘 같은 칸, ETC 는 목록에 있는 모델만.
// ALL 에는 콤보가 없다(칸을 안 준다). 키 = NAI5 · NAI4.5 는 변형(full · medium · curated), ETC 는 배지 라벨.
const PRESET_SUBFILTER_FIXED = {
  v5: [['full', 'V5-Full-High'], ['medium', 'V5-Full-Medium'], ['curated', 'V5-Curated']],
  'v4.5': [['full', 'V4.5-Full'], ['curated', 'V4.5-Curated']],
};
const PRESET_ETC_MODEL_NAMES = { 'NAI4.0F': 'V4.0-Full', 'NAI4.0C': 'V4.0-Curated', 'NAI4.0': 'V4.0', 'NAI3.0': 'V3' };
const PRESET_NO_MODEL_KEY = '__none__';

function presetSubKey(option) {
  if (!option) return '';
  if (String(option.dataset.modelGroup || 'etc') === 'etc') {
    return String(option.dataset.modelLabel || '') || PRESET_NO_MODEL_KEY;
  }
  return String(option.dataset.modelVariant || '');
}

function buildPresetSubfilters(options) {
  const all = ['all', '전체 모드'];
  const toItems = rows => rows.map(([key, label]) => ({ key, label }));
  const map = {};
  Object.entries(PRESET_SUBFILTER_FIXED).forEach(([group, rows]) => { map[group] = toItems([all, ...rows]); });
  const seen = new Set();
  options.forEach(opt => {
    if (isGrouplessRandomized(opt) || String(opt.dataset.modelGroup || 'etc') !== 'etc') return;
    seen.add(presetSubKey(opt));
  });
  const known = Object.keys(PRESET_ETC_MODEL_NAMES);
  const rank = key => (key === PRESET_NO_MODEL_KEY ? 1000 : (known.indexOf(key) < 0 ? 500 : known.indexOf(key)));
  const etc = [...seen].sort((a, b) => rank(a) - rank(b) || a.localeCompare(b));
  map.etc = toItems([all, ...etc.map(key => [key,
    key === PRESET_NO_MODEL_KEY ? '모델 없음' : (PRESET_ETC_MODEL_NAMES[key] || key)])]);
  return map;
}

/** 미리보기의 설명 줄. 랜덤 칸은 풀에 든 프리셋을 적는다 - 열어 보지 않고도 무슨 칸인지 알게. */
function presetDescription(summary) {
  // 스냅샷을 불러온 뒤의 임시 프리셋 - 어느 스냅샷에서 왔는지 적는다.
  if (summary && summary.snapshot) {
    return summary.snapshot_source ? `스냅샷 — ${summary.snapshot_source}` : '스냅샷';
  }
  if (!summary || !summary.randomized) return summary ? summary.description : '';
  const pool = Array.isArray(summary.randomized_pool) ? summary.randomized_pool : [];
  return pool.length
    ? `랜덤 풀 ${pool.length}개 — ${pool.join(', ')}`
    : '랜덤 풀이 비어 있습니다 — Manage 에서 프리셋을 넣으세요';
}

// 프리셋 검색창도 여기 넣는다. render() 는 이 목록 중 하나가 포커스를 쥐고 있으면
// 통째로 다시 그리기를 건너뛴다 — 안 넣으면 한 글자 칠 때마다 오는 module_state
// 브로드캐스트가 입력창을 새 노드로 갈아 끼워 포커스가 날아간다.
const PE_EDITABLE_IDS = ['modPrePrompt', 'modPostPrompt', 'modAutoHide', 'modPresetSearch'];
// 그중 태그 자동완성을 붙일 칸(검색창은 제외).
const PE_TAG_ASSIST_IDS = ['modPrePrompt', 'modPostPrompt', 'modAutoHide'];

// Auto Boost — readiness gating. "ready" = 앱 내장 엔진과 고른 모델이 있다(/api/boost-v2/status).
// Ollama 백엔드는 회수했다(사용자 지정 2026-09-26). 변수 이름의 ollama 는 옛 토글 이름을 따른 것이다.
const PE_OLLAMA_POLL_MS = 5000;
const PE_OLLAMA_BOOST_GUIDE = 'AI 부스트 — Random 때마다 프롬프트를 자연어로 보강 · 앱 내장 AI 모델(API 설정 › AI 모델)이 준비됐을 때만 켤 수 있음 · 저장/프리셋에 기록되지 않음(항상 OFF로 시작)\\n\\n⚙ = AI 부스트 설정';

// 섹션 헤더 우측 [ⓘ 가이드] 버튼 문구. \n\n 은 단락 구분 (툴팁 엔진이 변환).
const PE_PREFIX_GUIDE = [
  'Prefix Prompt — 랜덤 프롬프트 앞에 결합됩니다. NAI에서는 보통 아티스트 태그를 나열합니다. WEBUI/COMFYUI에서 Anima 계열 모델을 쓴다면 퀄리티 프롬프트도 여기에 포함하세요.',
  '__이름__ — 랜덤: 매번 무작위로 한 줄 선택',
  '__*이름__ — 순차: 생성할 때마다 다음 줄로 순서대로',
  '__$master:slave__ — 종속: master(순차)가 한 바퀴 돌 때마다 slave가 한 칸 전진합니다. 콜론 앞이 master, 뒤가 출력될 slave이며, master는 프롬프트에 __*master__ 형태로 존재해야 합니다.',
].join('\\n\\n');
const PE_POSTFIX_GUIDE = 'Postfix Prompt — 랜덤 프롬프트 뒤에 결합됩니다. NAI에서는 보통 퀄리티 프롬프트를 나열합니다.\\n\\n[추천 설정 적용]으로 들어가는 1.2::3d ::, 1.2::blender (medium) ::, detailed eyes, silky skin, detailed skin texture 처럼 분위기 조절용 프롬프트에도 활용할 수 있습니다. 와일드카드도 사용 가능하며, 문법은 Prefix Prompt 가이드를 참조하세요.';
const PE_AUTOHIDE_GUIDE = [
  'Auto-Hide (Filter) — 랜덤 프롬프트가 Prefix·Postfix와 결합될 때, 패턴에 맞는 태그를 결과에서 제거합니다. (WC Solo 모드에서는 미적용)',
  '텍스트 — 정확히 같은 태그만 제거',
  '__텍스트__ 또는 _텍스트_ — 텍스트를 포함하는 모든 태그 제거 (부분일치, 밑줄 개수 무관)',
  '_텍스트 또는 __텍스트 — 앞에 공백이 오는 " 텍스트"로 매칭 (단어 경계)',
  '텍스트_ — 텍스트를 포함하는 태그 제거 (부분일치)',
  '중간 밑줄은 공백으로 취급 — blue_eyes 는 "blue eyes"와 같음 (Danbooru 표기 복붙 호환)',
  '~텍스트 — 보호: 텍스트를 포함하는 태그는 위 규칙으로도 제거하지 않음 (예외)',
].join('\\n\\n');

function compactPreviewText(text, limit = 420) {
  const normalized = String(text || '').replace(/\s+/g, ' ').trim();
  if (!normalized) return '';
  return normalized.length > limit ? `${normalized.slice(0, Math.max(0, limit - 3))}...` : normalized;
}

function labelForPreprocessingKey(key) {
  return String(key || '')
    .replace(/^remove_/, 'Remove ')
    .replace(/_/g, ' ')
    .replace(/\b\w/g, char => char.toUpperCase());
}

function buildPreprocessingOptions(preprocessing) {
  const knownKeys = new Set(PP_OPTIONS.map(([key]) => key));
  const dynamicOptions = Object.keys(preprocessing || {})
    .filter(key => !knownKeys.has(key))
    .sort()
    .map(key => [key, labelForPreprocessingKey(key)]);
  return [...PP_OPTIONS, ...dynamicOptions];
}

export function createPromptEngineeringPanel({
  document,
  moduleBody,
  escHtml,
  bindTagAssist,
  setOllamaAutoBoost = () => {},
  // Result 우상단 PE 디버그 오버레이가 켜져 있나 - [디버그] 단추의 눌림 표시(3단계).
  isDebugOverlayOn = () => false,
  // (textarea, overlay) -> Promise<handle|null>. Prefix · Postfix 를 메인 프롬프트의 하이라이터로 칠한다(사용자 지시
  // 2026-10-17 - PE 색 규칙: 단계 없는 흰색 · e621 겨자색 · 마이너스 가중치 회색조 · Quick Filter 강조 없음).
  attachPromptHighlight = null,
}) {
  // 칠하고 있는 칸들. 본문은 렌더마다 innerHTML 로 새로 만들어지므로 그때마다 거두고 새로 붙인다.
  let highlightHandles = [];
  let highlightSeq = 0;

  function detachHighlights() {
    highlightSeq += 1;                       // 아직 붙는 중인 것도 무효 - 늦게 오면 바로 거둔다
    highlightHandles.forEach(handle => { try { handle.detach(); } catch (_) { /* 이미 없다 */ } });
    highlightHandles = [];
  }

  /** Prefix · Postfix 칸에 색칠 층을 붙인다. 랜덤 프리셋의 읽기 전용 칸은 맨 글자로 둔다(점선 · 흐린 글자가
   *  '고칠 수 없다' 를 말한다 - 색을 입히면 고칠 수 있는 칸처럼 보인다). */
  function attachHighlights() {
    detachHighlights();
    if (typeof attachPromptHighlight !== 'function') return;
    const mine = highlightSeq;
    ['modPrePrompt', 'modPostPrompt'].forEach(id => {
      const textarea = document.getElementById(id);
      const overlay = textarea?.parentElement?.querySelector('.pe-hl');
      if (!textarea || !overlay || textarea.readOnly) return;
      Promise.resolve(attachPromptHighlight(textarea, overlay))
        .then(handle => {
          if (!handle) return;
          if (mine !== highlightSeq || !textarea.isConnected) { handle.detach(); return; }
          highlightHandles.push(handle);
          // 하이라이터는 칸에 손을 걸지 않는다(메인 프롬프트는 app.js 가 건다) - 여기서 건다. 칸은 렌더마다 새것이라 풀 필요가 없다.
          textarea.addEventListener('input', () => handle.update());
          textarea.addEventListener('scroll', () => handle.syncScroll());
          textarea.addEventListener('focus', () => handle.applyState());
          textarea.addEventListener('blur', () => handle.applyState());
          handle.applyState();
          handle.update();
        })
        .catch(() => { /* 색이 없을 뿐이다 */ });
    });
  }

  // Readiness gating state for the "Auto Boost" checkbox. We poll /api/boost-v2/status
  // while the PE panel is mounted and reflect ready/not-ready onto the checkbox
  // (enabled vs disabled) in-place, without a full re-render.
  let ollamaReady = false;
  let ollamaBoostOn = false;          // last-known desired state from module_state
  let firstCheck = true;              // 첫 판정에서 준비 안 됐으면 켜진 토글을 끈다
  let ollamaPollTimer = null;
  let ollamaStatusInFlight = false;

  function isBoostCheckboxMounted() {
    const el = document.getElementById('peOllamaBoostCheckbox');
    return !!(el && el.isConnected);
  }

  function applyOllamaBoostGating() {
    const checkbox = document.getElementById('peOllamaBoostCheckbox');
    if (!checkbox) return;
    const hint = document.getElementById('peOllamaBoostHint');
    checkbox.disabled = !ollamaReady;
    // When the model is not ready the toggle can never be armed.
    checkbox.checked = ollamaReady && ollamaBoostOn;
    // 행 전체를 흐리게 · 누를 수 없게(.pe-opt-row.is-disabled). 무엇이 필요한지는 행의 툴팁이 말한다.
    const item = checkbox.closest('.pe-opt-row');
    if (item) item.classList.toggle('is-disabled', !ollamaReady);
    if (hint) hint.hidden = ollamaReady;
  }

  async function pollOllamaStatus() {
    // Panel was closed/unmounted — stop polling to avoid needless fetches.
    if (!isBoostCheckboxMounted()) {
      stopOllamaPolling();
      return;
    }
    if (ollamaStatusInFlight) return;
    ollamaStatusInFlight = true;
    let ready = false;
    try {
      const response = await fetch('/api/boost-v2/status');
      const data = await response.json().catch(() => null);
      ready = !!(data && data.engine_ready === true && data.model_ready === true);
    } catch (error) {
      // Treat any fetch/parse failure as "not ready" — never crash the panel.
      ready = false;
    } finally {
      ollamaStatusInFlight = false;
    }
    const wasReady = ollamaReady;
    ollamaReady = ready;
    // If it just dropped out of ready while armed, clear the backend session flag
    // once so the boost can't stay armed while the engine/model is missing.
    const recheck = firstCheck;
    firstCheck = false;
    if ((wasReady || recheck) && !ready && ollamaBoostOn) {
      ollamaBoostOn = false;
      try { setOllamaAutoBoost(false); } catch (e) {}
    }
    applyOllamaBoostGating();
  }

  function startOllamaPolling() {
    // Kick an immediate check, then poll lightly while the panel is visible.
    void pollOllamaStatus();
    if (ollamaPollTimer) return;
    ollamaPollTimer = setInterval(() => { void pollOllamaStatus(); }, PE_OLLAMA_POLL_MS);
  }

  function stopOllamaPolling() {
    if (ollamaPollTimer) {
      clearInterval(ollamaPollTimer);
      ollamaPollTimer = null;
    }
  }

  // ---- Quick Preset 검색 ----
  // 현재 API 모드의 프리셋 중, 입력한 문자열을 **본문에 포함하는** 것만 남긴다.
  // 쉼표로 여러 개를 주면 **모두** 포함해야 남는다(좁혀 가는 필터). 매칭은 단순
  // 부분 문자열(대소문자 무시) — 토큰 경계나 와일드카드는 보지 않는다.
  let presetQuery = '';
  let presetHaystack = new Map();     // 프리셋 이름 -> 검색 대상 문자열(소문자)
  let presetAllOptions = null;        // 필터 전 원본 <option> 들
  // 마지막으로 갈래를 맞춘 `프리셋 갈래` 쌍. 같은 쌍에 두 번 맞추지 않는다 -
  // 그래야 사용자가 누른 필터가 그대로 남는다(alignPresetGroupToSelection 주석).
  let lastAlignedPreset = null;

  function presetTerms(raw) {
    return String(raw || '').split(',').map(t => t.trim().toLowerCase()).filter(Boolean);
  }

  /** `<option>` 을 **지웠다 되돌린다.** `hidden` 은 듣지 않는다 — 네이티브 select 는
   *  커스텀 위젯으로 대체되는데(customSelects.mjs) 그 메뉴는 `select.options` 를
   *  통째로 훑고 `hidden` 을 보지 않는다. 대신 select 를 MutationObserver 로
   *  지켜보고 있어서, 자식을 갈아 끼우면 메뉴가 알아서 다시 그려진다. */
  /** @param opts.syncOpen 검색어 변화에 맞춰 목록을 열고 닫을까.
   *
   *  ⚠️ **검색 경로에서만 true 다.** 예전에는 이 함수가 끝에서 무조건 열림 상태를
   *  건드렸는데, 갈래 필터(ALL/NAI5/…)도 이 함수를 부르므로 **버튼을 누를 때마다
   *  목록이 닫혔다**(사용자 지적 2026-08-21: "버튼을 클릭할 때 콤보박스에서 포커스가
   *  빠진다"). 필터는 목록 안에 있는 버튼이라 닫히면 연달아 못 누른다. */
  /** 고른 프리셋이 지금 갈래에 없으면 갈래를 그쪽으로 옮긴다.
   *
   *  제보(2026-08-21): "Add 로 v5 모델 기반 프리셋을 만들었는데 콤보박스에 바로
   *  반영되지 않았다." 필터가 NAI4.5 에 있으면 새로 만든 NAI5 프리셋이 걸러져
   *  목록에서 안 보인다 - 방금 만든 것이 안 보이니 실패한 줄 안다.
   *
   *  ⚠️ **프리셋이 바뀐 순간에만** 한다. 필터를 누른 직후에도 맞추면 사용자가 고른
   *  갈래가 곧바로 되돌려져 버튼이 안 먹는 것처럼 보인다(필터 클릭은 select.value 를
   *  안 바꾸므로 아래 조기 반환에 걸린다). ALL 일 때는 어차피 다 보이니 건드리지 않는다. */
  function alignPresetGroupToSelection(select) {
    const current = select.value;
    if (!current) return;
    const source = presetAllOptions || Array.from(select.options);
    const option = source.find(opt => opt.value === current);
    // 모델을 기억하지 않는 랜덤 칸에는 갈래가 없다 - 어느 갈래에서 골랐든 필터를 옮기지 않는다.
    if (isGrouplessRandomized(option)) return;
    const own = String((option && option.dataset.modelGroup) || 'etc');
    const ownSub = presetSubKey(option);
    // ⚠️ **프리셋 이름만 기억하면 안 된다.** 파라미터 자동 반영이 프리셋의 모델을
    // 바꾸면 같은 프리셋의 **갈래가 달라진다** - 이름만 보면 그 변화를 놓친다.
    // 실측(사용자 제보 2026-08-21): 4.5 프리셋을 고른 상태에서 모델을 5.0 으로
    // 바꿨다가 되돌리면, 중간에 v5 로 옮겨 간 필터가 그대로 남아 4.5 프리셋인데
    // 목록은 NAI5 를 보여 줬다.
    const key = `${current}\0${own}\0${ownSub}`;
    if (key === lastAlignedPreset) return;
    lastAlignedPreset = key;
    const group = String(select.dataset.optionFilterActive || 'all');
    if (group === 'all') return;
    if (own !== group) {
      select.dataset.optionFilterActive = own;
      writePresetGroup(own);
      setPresetSubgroup(select, own, 'all');
      return;
    }
    // 같은 갈래라도 모델 콤보에 안 맞으면 '전체 모드' 로 - 고른 프리셋이 콤보 밖에 남지 않게.
    const sub = String(select.dataset.optionSubfilterActive || 'all');
    if (sub !== 'all' && sub !== ownSub) setPresetSubgroup(select, group, 'all');
  }

  function applyPresetFilter(opts) {
    const syncOpen = !!(opts && opts.syncOpen);
    const select = document.getElementById('modPreset');
    if (!select) return;
    if (!presetAllOptions) presetAllOptions = Array.from(select.options);
    alignPresetGroupToSelection(select);
    const terms = presetTerms(presetQuery);
    const current = select.value;
    // 갈래 필터(ALL/NAI5/NAI4.5/ETC)는 검색과 **AND** 로 걸린다 — 좁혀 가는 도구
    // 둘이니 서로를 무르면 안 된다.
    const group = String(select.dataset.optionFilterActive || 'all');
    // 모델 콤보(갈래 아래). 칸 목록은 여기서 매번 만든다 - ETC 는 지금 목록에 있는 모델만 싣는다.
    // 값이 같으면 쓰지 않는다: 셀렉트 속성이 바뀌면 customSelects 가 열린 목록을 다시 그린다.
    const filterBarOn = !!select.dataset.optionFilters;
    const subfilters = buildPresetSubfilters(presetAllOptions);
    const subJson = filterBarOn ? JSON.stringify(subfilters) : '';
    if ((select.dataset.optionSubfilters || '') !== subJson) {
      if (subJson) select.dataset.optionSubfilters = subJson; else delete select.dataset.optionSubfilters;
    }
    let sub = group === 'all' || !filterBarOn ? 'all' : String(select.dataset.optionSubfilterActive || 'all');
    if (sub !== 'all' && !(subfilters[group] || []).some(it => it.key === sub)) {
      sub = 'all';
      setPresetSubgroup(select, group, 'all');
    }
    // 갈래 없는 랜덤 칸(기본 `*randomized`)은 어느 갈래에서든 보인다 - 예전에는 ETC 로 떨어져, 필터가
    // NAI5 · NAI4.5 일 때 목록에서 사라졌다. 더한 칸은 기억하는 모델의 갈래에만 보인다.
    const inGroup = opt => group === 'all'
      || isGrouplessRandomized(opt)
      || (String(opt.dataset.modelGroup || 'etc') === group && (sub === 'all' || presetSubKey(opt) === sub));
    const hits = opt => {
      if (!terms.length) return false;
      const hay = presetHaystack.get(opt.value);
      return hay !== undefined && terms.every(t => hay.includes(t));
    };
    const keep = presetAllOptions.filter(opt => {
      const hit = hits(opt);
      // 실제로 걸린 것에만 표시를 남긴다 — 미리보기가 **매치**를 짚게 하려는 것이다.
      // 이게 없으면 '늘 남기는 현재 프리셋' 이 목록 앞에 있을 때 그쪽이 열려,
      // 검색해 놓고 검색어가 안 칠해진 화면을 본다(Codex 리뷰 2026-08-08).
      if (hit) opt.dataset.searchHit = '1'; else delete opt.dataset.searchHit;
      // 지금 고른 프리셋은 **항상 남긴다.** 지워 버리면 select 의 값이 조용히
      // 다른 프리셋으로 바뀌고, 검색만 했는데 적용된 프리셋이 갈린다.
      if (opt.value === current) return true;
      if (!inGroup(opt)) return false;
      if (!terms.length) return true;
      return hit;
    });
    // **몇 개 걸렸는지 적는다.** 접힌 select 는 검색을 해도 계속 고른 프리셋을
    // 보여주므로(늘 남기는 규칙), 드롭다운을 열기 전에는 걸렸는지조차 알 수 없다 —
    // 아무 일도 안 일어난 것처럼 보인다(사용자 지적 2026-08-08).
    // 세는 것은 **실제로 걸린 것**이다: 늘 남기는 현재 프리셋은 안 맞으면 빼고 센다.
    // 갈래 필터를 먹인 뒤를 모수로 센다 — ALL 이 아닌데 전체 개수를 보이면
    // "걸렀는데 숫자가 안 준다" 로 보인다.
    const pool = presetAllOptions.filter(inGroup);
    const matched = terms.length
      ? pool.filter(opt => {
          const hay = presetHaystack.get(opt.value);
          return hay !== undefined && terms.every(t => hay.includes(t));
        }).length
      : pool.length;
    const badge = document.getElementById('modPresetCount');
    const narrowed = terms.length > 0 || group !== 'all';
    if (badge) {
      badge.textContent = narrowed ? `${matched} / ${presetAllOptions.length}` : '';
      badge.classList.toggle('is-none', narrowed && matched === 0);
    }
    // 모델 콤보 오른쪽에도 같은 숫자(목록을 연 채로 보인다).
    const countText = narrowed ? `${matched} / ${presetAllOptions.length}` : '';
    if ((select.dataset.optionFilterCount || '') !== countText) select.dataset.optionFilterCount = countText;

    // 미리보기에서 형광펜으로 칠할 말들. 줄바꿈으로 넘긴다(검색어에 쉼표가
    // 들어갈 수 있어 쉼표로는 못 가른다).
    select.dataset.previewHighlight = terms.join('\n');

    const same = keep.length === select.options.length
      && keep.every((opt, i) => select.options[i] === opt);
    if (!same) {
      select.replaceChildren(...keep);
      if (select.value !== current) select.value = current;
    }

    // **검색하면 목록이 저절로 열린다.** 따로 눌러야 결과가 보이면 걸렀는지조차
    // 알 수 없다(사용자 지정 2026-08-08). 여는 쪽은 포커스를 옮기지 않으므로
    // 검색창에서 계속 칠 수 있다. 검색어를 지우면 닫는다.
    if (syncOpen) {
      select.dispatchEvent(new CustomEvent(
        terms.length ? 'naia:select-open' : 'naia:select-close'));
    }
  }

  // 갈래 필터의 마지막 선택. 세션이 아니라 **다음 실행까지** 기억한다(사용자 지정).
  const PRESET_GROUP_KEY = 'naia.pe.presetGroup';

  function readPresetGroup() {
    try { return String(localStorage.getItem(PRESET_GROUP_KEY) || 'all'); }
    catch (_) { return 'all'; }        // 프라이빗 모드 등 - 기본값으로 조용히 산다
  }

  function writePresetGroup(key) {
    try { localStorage.setItem(PRESET_GROUP_KEY, String(key || 'all')); } catch (_) {}
  }

  // 모델 콤보의 마지막 선택. 갈래와 짝으로 둔다 - 다른 갈래로 가면 '전체 모드' 다.
  const PRESET_SUBGROUP_KEY = 'naia.pe.presetSubgroup';

  function readPresetSubgroup(group) {
    try {
      const [savedGroup, key] = String(localStorage.getItem(PRESET_SUBGROUP_KEY) || '').split('|');
      return savedGroup === group && key ? key : 'all';
    } catch (_) { return 'all'; }
  }

  function setPresetSubgroup(select, group, key) {
    if (select && String(select.dataset.optionSubfilterActive || 'all') !== key) {
      select.dataset.optionSubfilterActive = key;
    }
    try { localStorage.setItem(PRESET_SUBGROUP_KEY, `${group || 'all'}|${key || 'all'}`); } catch (_) {}
  }

  function bindPresetGroupFilter() {
    const select = document.getElementById('modPreset');
    if (!select || select.dataset.groupBound === '1') return;
    select.dataset.groupBound = '1';
    // customSelects 가 목록 맨 위 바에서 쏜다. 무엇을 거를지는 여기서 정한다.
    select.addEventListener('naia:option-filter', event => {
      writePresetGroup(event.detail?.key);
      setPresetSubgroup(select, event.detail?.key, 'all');     // 갈래를 바꾸면 '전체 모드'
      applyPresetFilter();
    });
    select.addEventListener('naia:option-subfilter', event => {
      setPresetSubgroup(select, String(select.dataset.optionFilterActive || 'all'), String(event.detail?.key || 'all'));
      applyPresetFilter();
    });
  }

  function bindPresetSearch() {
    const input = document.getElementById('modPresetSearch');
    if (!input || input.dataset.bound === '1') return;
    input.dataset.bound = '1';
    input.addEventListener('input', () => {
      presetQuery = input.value;
      applyPresetFilter({ syncOpen: true });
    });
    // 검색어를 지우는 것은 '전체로 되돌리기'다 — search 입력의 ✕ 도 여기로 온다.
    input.addEventListener('search', () => {
      presetQuery = input.value;
      applyPresetFilter({ syncOpen: true });
    });
  }

  function captureFocus() {
    const active = document.activeElement;
    // 읽기 전용 칸(랜덤 프리셋의 Prefix · Postfix)에는 지킬 편집이 없다 - 초점이 있어도 새 굴림을 그대로 그린다.
    if (!active || !PE_EDITABLE_IDS.includes(active.id) || active.readOnly) return null;
    return {
      id: active.id,
      value: active.value,
      selectionStart: active.selectionStart,
      selectionEnd: active.selectionEnd,
      scrollTop: active.scrollTop,
      // ⚠️ **어느 프리셋을 보고 있던 칸인가.** 아래 복원이 이 값을 본다.
      preset: active.dataset.preset || '',
    };
  }

  /** 다시 그린 뒤 커서를 돌려준다.
   *
   *  ⚠️ **프리셋이 바뀌었으면 글자는 돌려주지 않는다.** 예전에는 무조건 되돌렸는데,
   *     그러면 프리셋을 바꾼 순간 새로 그려진 칸에 **앞 프리셋의 글**이 다시 박힌다.
   *     칸의 `data-preset` 은 새 프리셋이므로 그 글이 새 프리셋의 것으로 서명돼
   *     나가고, 백엔드의 스탬프 검사(`_text_and_preset_stamp`)가 **무력화된다** -
   *     앞 프리셋의 prefix 가 새 프리셋 파일에 영구히 박힌다(사용자 제보 2026-08-27:
   *     "A -> B -> A 로 돌아오면 의문의 프롬프트가 나타난다").
   *     실제로 그 사용자의 프리셋 파일에서 `image_generation_bench` 를 고른 화면이
   *     `malang2` 의 prefix/auto-hide 를 들고 있는 것을 확인했다.
   */
  function restoreFocus(snap) {
    if (!snap) return;
    const el = document.getElementById(snap.id);
    if (!el) return;
    const swapped = (el.dataset.preset || '') !== (snap.preset || '');
    if (!swapped) {
      el.value = snap.value;
      el.scrollTop = snap.scrollTop;
    }
    try { el.focus({ preventScroll: true }); } catch (e) { el.focus(); }
    if (!swapped) {
      try { el.setSelectionRange(snap.selectionStart, snap.selectionEnd); } catch (e) {}
    }
  }

  function captureTextareaHeights() {
    const heights = {};
    PE_EDITABLE_IDS.forEach(id => {
      const el = document.getElementById(id);
      if (el && el.style.height) heights[id] = el.style.height;
    });
    return heights;
  }

  function restoreTextareaHeights(heights) {
    if (!heights) return;
    Object.entries(heights).forEach(([id, height]) => {
      const el = document.getElementById(id);
      if (el && height) el.style.height = height;
    });
  }

  function render(m) {
    const focusSnap = captureFocus();
    // While the user is actively editing one of the prompt textareas, this
    // render is almost always the echo of their own keystrokes coming back as a
    // module_state broadcast (after the input debounce). Rebuilding innerHTML
    // here replaces the focused textarea node, which dismisses the open
    // autocomplete popup and drops focus mid-word — even though we restore both
    // afterward, the popup is already gone. The local DOM already holds the
    // edited value, so skip the destructive rebuild while a prompt textarea is
    // focused; the next render after blur reflects any real state change.
    if (focusSnap) return;
    const textareaHeights = captureTextareaHeights();
    const summaryMap = new Map();
    (m.preset_summaries || []).forEach(summary => {
      if (summary && summary.name) summaryMap.set(String(summary.name), summary);
    });

    // 프리셋 검색 색인. 현재 API 모드의 프리셋만 담긴다 — `preset_options` 자체가
    // `store.preset_options()`(현재 모드) 이라 여기서 따로 거를 것이 없다.
    presetHaystack = new Map();
    // 이 렌더가 select 를 새로 만든다 — 원본 option 캐시는 여기서 버린다.
    // 안 버리면 옛 노드를 붙잡고 있어, 프리셋을 추가·삭제해도 목록이 낡은 채로 남는다.
    presetAllOptions = null;
    (m.preset_summaries || []).forEach(s => {
      if (!s || !s.name) return;
      // auto-hide 는 **넣지 않는다.** 대개 프리셋끼리 같은 값을 공유해서, 넣으면
      // 거기 있는 태그로 검색할 때 전부가 걸려 필터가 무뎌진다(사용자 지적).
      presetHaystack.set(String(s.name), [
        s.name, s.description, s.pre_prompt_preview, s.post_prompt_preview,
      ].map(v => String(v || '')).join('\n').toLowerCase());
    });

    const presetOpts = (m.preset_options || [])
      .map(preset => {
        const summary = summaryMap.get(String(preset));
        const title = summary ? compactPreviewText(summary.pre_prompt_preview, 180) : '';
        const previewAttrs = summary ? [
          `data-preview-name="${escHtml(summary.name || preset)}"`,
          `data-preview-mode="${escHtml(summary.api_mode || '')}"`,
          `data-preview-prefix="${escHtml(compactPreviewText(summary.pre_prompt_preview, 1200))}"`,
          // Postfix 도 실어 준다 — 검색이 postfix 까지 훑으므로, 무엇이 걸렸는지
          // 미리보기에서 확인할 수 있어야 한다(사용자 지적 2026-08-08).
          `data-preview-postfix="${escHtml(compactPreviewText(summary.post_prompt_preview, 1200))}"`,
          `data-preview-description="${escHtml(compactPreviewText(presetDescription(summary), 300))}"`,
          `data-preview-thumbnail="${escHtml(summary.thumbnail_url || '')}"`,
        ].join(' ') : '';
        // 모델 배지(`[NAI4.5C]`)와 갈래. customSelects 가 이 둘로 라벨을 색칠하고,
        // 아래 필터가 `modelGroup` 으로 목록을 좁힌다. 옵션 **텍스트에는 넣지 않는다** -
        // 넣으면 프리셋 검색(본문 부분 문자열)이 배지까지 훑어 무뎌진다.
        const badgeAttrs = summary && summary.model_label ? [
          `data-model-label="${escHtml(summary.model_label)}"`,
          `data-model-family="${escHtml(summary.model_family || '')}"`,
          // Full / Curated. 같은 세대 안에서 둘을 색 밝기로 가른다(사용자 지정
          // 2026-08-21: F 는 지금 색, C 는 조금 더 밝게).
          `data-model-variant="${escHtml(summary.model_variant || '')}"`,
        ].join(' ') : '';
        const groupAttr = summary ? ` data-model-group="${escHtml(summary.model_group || 'etc')}"` : '';
        // 랜덤 칸 표식. 갈래 필터가 '모델을 기억하지 않는 칸' 을 가려내는 데 쓴다(isGrouplessRandomized).
        const randomizedAttr = summary && summary.randomized ? ' data-randomized="1"' : '';
        return `<option value="${escHtml(preset)}"${preset === m.preset ? ' selected' : ''}${title ? ` title="${escHtml(title)}"` : ''}${groupAttr}${randomizedAttr} ${previewAttrs} ${badgeAttrs}>${escHtml(preset)}</option>`;
      })
      .join('');

    const preprocessing = m.preprocessing || {};
    const preprocessingOptions = buildPreprocessingOptions(preprocessing);
    const optionLabels = new Map(preprocessingOptions);
    const optionRowHtml = (key, label) => {
      const desc = PP_DESCRIPTIONS[key] || '';
      const guideAttr = desc ? ` data-naia-guide="${escHtml(desc)}"` : '';
      const gear = PP_GEARS[key];
      const gearHtml = gear
        ? `<button type="button" class="pe-opt-gear" onclick="${gear[0]}" title="${escHtml(gear[1])}" aria-label="${escHtml(gear[1])}">⚙</button>`
        : '';
      return `<div class="pe-opt-cell"><label class="pe-opt-row"${guideAttr}>
      <input type="checkbox" class="pe-opt-input" ${preprocessing[key] ? 'checked' : ''} oninput="setPromptEngineeringOption('${key}', this.checked)">
      <span class="pe-opt-check" aria-hidden="true"></span><span class="pe-opt-label">${escHtml(label)}</span>
    </label>${gearHtml}</div>`;
    };

    // Ollama Auto Boost — a SESSION-ONLY toggle rendered separately from the
    // preprocessing grid (it is NOT a preprocessing option). Backend resets it to
    // false on load, so reflect m.ollama_auto_boost as the desired state but only
    // allow it ON when the engine/model is ready (gated by the polling status check below).
    ollamaBoostOn = !!m.ollama_auto_boost;
    const boostChecked = ollamaReady && ollamaBoostOn;
    const boostDisabled = ollamaReady ? '' : ' disabled';
    // 이름은 'AI 부스트'(결정 D3). 모델이 없으면 행이 흐려지고 '모델 필요' 가 붙는다 - 받는 곳은 툴팁이 말한다.
    const ollamaBoostHtml = `<div class="pe-opt-cell"><label class="pe-opt-row${ollamaReady ? '' : ' is-disabled'}" data-naia-guide="${escHtml(PE_OLLAMA_BOOST_GUIDE)}">
      <input type="checkbox" class="pe-opt-input" id="peOllamaBoostCheckbox" ${boostChecked ? 'checked' : ''}${boostDisabled} oninput="setPromptEngineeringOllamaAutoBoost(this.checked)">
      <span class="pe-opt-check" aria-hidden="true"></span><span class="pe-opt-label">AI 부스트<span class="pe-opt-hint" id="peOllamaBoostHint"${ollamaReady ? ' hidden' : ''}>모델 필요</span></span>
    </label><button type="button" class="pe-opt-gear" onclick="openPeOllamaBoostPanel()" title="AI 부스트 설정" aria-label="AI 부스트 설정">⚙</button></div>`;

    // 묶음마다 머리 + 행. 묶음 밖의 키(서버가 새로 준 옵션)는 '기타' 로.
    const grouped = new Set(PP_GROUPS.flatMap(([, keys]) => keys));
    const groupHtml = (title, rows) => (rows ? `<div class="pe-opt-group">${escHtml(title)}</div>${rows}` : '');
    const optionSections = PP_GROUPS.map(([title, keys]) => {
      const rows = keys.filter(key => optionLabels.has(key)).map(key => optionRowHtml(key, optionLabels.get(key))).join('');
      return groupHtml(title, title === PP_BOOST_GROUP ? rows + ollamaBoostHtml : rows);
    });
    const otherRows = preprocessingOptions.filter(([key]) => !grouped.has(key))
      .map(([key, label]) => optionRowHtml(key, label)).join('');
    optionSections.push(groupHtml('기타', otherRows));

    // 갈래 필터 바는 **NAI 모드에서만** 뜬다 — 백엔드가 그때만 목록을 준다.
    // 마지막 선택은 기억한다(사용자 지정 2026-08-21). 저장된 갈래가 이번 목록에
    // 없으면(모드가 바뀌었다든지) 조용히 ALL 로 되돌린다 - 안 그러면 아무것도
    // 안 걸리는 필터가 켜진 채 "프리셋이 사라졌다" 가 된다.
    const filterGroups = Array.isArray(m.preset_filter_groups) ? m.preset_filter_groups : [];
    let activeGroup = readPresetGroup();
    if (!filterGroups.some(g => g && g.key === activeGroup)) activeGroup = 'all';
    const presetFilterAttrs = filterGroups.length >= 2
      ? ` data-option-filters="${escHtml(JSON.stringify(filterGroups))}"`
        + ` data-option-filter-active="${escHtml(activeGroup)}"`
        + ` data-option-subfilter-active="${escHtml(readPresetSubgroup(activeGroup))}"`
      : '';

    const presetControlHtml = `
    <div>
      <div class="mod-section-label has-actions"><span>Quick Preset<input type="search" class="pe-preset-search" id="modPresetSearch" placeholder="검색 — 쉼표로 여러 개" value="${escHtml(presetQuery)}" autocomplete="off" spellcheck="false"><span class="pe-preset-count" id="modPresetCount"></span></span><span class="mod-head-actions"><button type="button" class="header-guide-btn" data-naia-guide="${escHtml(PE_QUICK_PRESET_GUIDE)}">ⓘ 가이드</button></span></div>
      <div class="mod-preset-toolbar">
        <select class="mod-select mod-preset-select" id="modPreset" data-preview-kind="prompt-preset" data-preset-detail="1"${presetFilterAttrs} onchange="onPromptPresetChange(this.value)">${presetOpts}</select>
        <button class="mod-btn-secondary mod-btn-compact" onclick="openPePresetAddPanel()">Add</button>
        <button class="mod-btn-secondary mod-btn-compact" onclick="openPePresetManagePanel()">Manage</button>
      </div>
    </div>
  `;

    // 랜덤 프리셋을 고른 동안 Prefix · Postfix 는 **이번에 뽑힌 프리셋의 글**이다(사용자 지정 2026-10-05: 읽기 전용).
    // 고쳐도 저장되지 않고 다음 Random 이 덮는다 - 고칠 수 있게 두면 랜덤 프리셋의 자기 글처럼 읽힌다. 서버도 받지 않는다.
    const rolled = !!m.randomized_active;
    const rolledPool = Array.isArray(m.randomized_preset_list) ? m.randomized_preset_list : [];
    const pickedName = rolled ? String(m.randomized_picked || '') : '';
    const pickedSummary = pickedName ? summaryMap.get(pickedName) : null;
    const pickedBadge = pickedSummary && pickedSummary.model_label
      ? `<span class="custom-select-model-tag" data-family="${escHtml(pickedSummary.model_family || '')}" data-variant="${escHtml(pickedSummary.model_variant || '')}">[${escHtml(pickedSummary.model_label)}]</span> `
      : '';
    const rolledHtml = !rolled ? '' : (
      !rolledPool.length
        ? '<div class="pe-rolled-line is-empty">풀이 비어 있습니다 — [Manage] 에서 프리셋을 넣으세요</div>'
        : `<div class="pe-rolled-line"><span class="pe-rolled-label">이번에 뽑힌 프리셋</span><span class="pe-rolled-name">${pickedBadge}${escHtml(pickedName || '—')}</span><span class="pe-rolled-count">풀 ${rolledPool.length}개 중</span></div>`
    );
    const rolledNote = rolled ? '<span class="pe-rolled-note">뽑힌 프리셋의 것 · 읽기 전용</span>' : '';
    const rolledAttrs = rolled ? ' readonly aria-readonly="true" title="랜덤 프리셋에서는 고칠 수 없습니다 — 풀의 프리셋을 고치세요"' : '';

    // [NAI] Quick 즐겨찾기(사용자 지시 2026-10-23) - 지금 프리셋을 메인 [Quick] 판에 올리고 내린다. NAI 모드에서만.
    // 랜덤 칸 · 스냅샷 · default 는 서버가 거절한다 - 단추를 흐리게 두고 이유를 툴팁으로.
    const currentPreset = String(m.preset || '');
    const quickNames = new Set((Array.isArray(m.quick_favorites) ? m.quick_favorites : []).map(f => String(f?.name || '')));
    const quickBlocked = !currentPreset || currentPreset === 'default' || currentPreset.startsWith('*');
    const quickOn = quickNames.has(currentPreset);
    const quickFavoriteHtml = String(m.api_mode || '').toUpperCase() !== 'NAI' ? '' : (
      `<button type="button" class="pe-quick-fav${quickOn ? ' is-on' : ''}" data-pe-quick-fav`
      + `${quickBlocked ? ' disabled title="랜덤 칸 · 스냅샷 · default 는 Quick 에 올릴 수 없습니다"'
        : ` title="${quickOn ? '메인 [Quick] 에서 내리기' : '메인 [Quick] 에 올리기 - 빠르게 이 프리셋으로 바꿉니다'}"`}`
      + ` onclick="togglePromptPresetQuick(${escHtml(JSON.stringify(currentPreset))})">${quickOn ? '★ Quick 해제' : '☆ Quick 등록'}</button>`
    );

    moduleBody.innerHTML = `
    <div class="pe-layout"><div class="pe-cols">
    <div class="pe-col pe-col-main">
    ${presetControlHtml}
    ${rolledHtml}
    <div class="pe-prompt-stack">
      <div class="pe-prompt-field pe-prompt-field--tall">
        <div class="mod-section-label has-actions"><span>Prefix Prompt${rolledNote}${quickFavoriteHtml}</span><span class="mod-head-actions"><button type="button" class="header-guide-btn" data-naia-guide="${escHtml(PE_PREFIX_GUIDE)}">ⓘ 가이드</button></span></div>
        <div class="pe-hl-box"><div class="pe-hl" aria-hidden="true"></div>
        <textarea class="mod-textarea pe-textarea" id="modPrePrompt" data-preset="${escHtml(m.preset || '')}" placeholder="prefix tags..."${rolledAttrs} oninput="onModTextEdit('prompt_engineering','pre_prompt',this.value,this.dataset.preset)">${escHtml(m.pre_prompt)}</textarea></div>
      </div>
      <div class="pe-prompt-field pe-prompt-field--tall">
        <div class="mod-section-label has-actions"><span>Postfix Prompt${rolledNote}</span><span class="mod-head-actions"><button type="button" class="header-guide-btn" data-naia-guide="${escHtml(PE_POSTFIX_GUIDE)}">ⓘ 가이드</button></span></div>
        <div class="pe-hl-box"><div class="pe-hl" aria-hidden="true"></div>
        <textarea class="mod-textarea pe-textarea" id="modPostPrompt" data-preset="${escHtml(m.preset || '')}" placeholder="postfix tags..."${rolledAttrs} oninput="onModTextEdit('prompt_engineering','post_prompt',this.value,this.dataset.preset)">${escHtml(m.post_prompt)}</textarea></div>
      </div>
      <div class="pe-prompt-field">
        <div class="mod-section-label has-actions"><span>Auto-Hide (Filter)</span><span class="mod-head-actions"><button type="button" class="header-guide-btn" data-naia-guide="${escHtml(PE_AUTOHIDE_GUIDE)}">ⓘ 가이드</button></span></div>
        <textarea class="mod-textarea pe-textarea" id="modAutoHide" data-preset="${escHtml(m.preset || '')}" placeholder="tags to filter out..." oninput="onModTextEdit('prompt_engineering','auto_hide',this.value,this.dataset.preset)">${escHtml(m.auto_hide)}</textarea>
      </div>
    </div>
    </div>
    <div class="pe-col pe-col-opts">
      <div class="mod-section-label has-actions"><span>전처리</span><span class="mod-head-actions"><button type="button" class="header-action-btn pe-debug-toggle" data-pe-debug-toggle aria-pressed="${isDebugOverlayOn() ? 'true' : 'false'}" onclick="togglePeDebugOverlay()" data-naia-guide="${escHtml(PE_DEBUG_OVERLAY_GUIDE)}">디버그</button><button type="button" class="header-action-btn" onclick="openPeDebugPanel()">Setting &amp; Preview</button><button type="button" class="header-guide-btn" data-naia-guide="${escHtml(PE_PREPROCESSING_GUIDE)}">ⓘ 가이드</button></span></div>
      <div class="pe-opt-list">${optionSections.join('')}</div>
    </div>
    </div></div>
  `;

    // 태그 자동완성은 **프롬프트 칸에만** 건다. 프리셋 검색창은 태그를 치는 자리가
    // 아니라 프리셋 본문을 훑는 자리라, 붙이면 엉뚱한 태그 목록이 뜬다.
    PE_TAG_ASSIST_IDS.forEach(id => {
      const el = document.getElementById(id);
      if (el) bindTagAssist(el);
    });
    bindPresetSearch();
    bindPresetGroupFilter();
    applyPresetFilter();
    restoreTextareaHeights(textareaHeights);
    restoreFocus(focusSnap);
    attachHighlights();
    // Reflect last-known readiness immediately on the freshly rendered checkbox,
    // then (re)start the lightweight status poll while the panel is mounted.
    applyOllamaBoostGating();
    startOllamaPolling();
  }

  return {
    render,
    // PE 창을 닫을 때 부른다 - 창의 본문은 닫혀도 문서에 남아(isConnected) 폴링이 스스로 멈추지 않는다.
    // 다음에 열면 render 가 다시 시작한다.
    // 색칠 층도 함께 거둔다 - 본문은 다른 모듈이 갈아 끼울 수 있고, 남은 하이라이터는 문서 전역 이름을 쥐고 있다.
    stopPolling: () => { stopOllamaPolling(); detachHighlights(); },
  };
}
