// Danbooru Auto-Weight 창(2026-12-06 개편) - 강도 · 상황 반영 · Vibration · 단위로 묶기 · 미리보기.
// 2026-12-16 사용자 지정: **기본은 기존 디자인**(구 사양) · 새 디자인(v2)은 머리 단추로 스왑하는 '테스트 중' 판이다.
// 머리의 [기존 디자인 | 새 디자인](사용자 지정 2026-12-07): 기존 디자인은 예전 창 그대로이고, 저장하면 엔진도
// 예전 방식(등급만 반영 · Vibration · 단위 묶기 꺼짐 - core.danbooru_weight_post.effective_settings)으로 돈다.
// 고른 판은 설정의 `design` 으로 저장된다(생성 결과를 바꾸므로 브라우저가 아니라 설정에 둔다).
// 미리보기는 지금 메인 프롬프트를 서버 엔진(`POST /api/danbooru-weight/preview`)에 그대로 돌려 본다 -
// 화면이 가중치를 따로 흉내 내지 않는다(흉내는 서버와 갈린다).
const DANBOORU_MAGNITUDE_TABLE = {
  1:  { min_weight: 0.88, max_weight: 1.15, scale: 0.15, label: '약한' },
  2:  { min_weight: 0.84, max_weight: 1.25, scale: 0.25, label: '중간' },
  3:  { min_weight: 0.80, max_weight: 1.35, scale: 0.35, label: '추천' },
  4:  { min_weight: 0.75, max_weight: 1.42, scale: 0.42, label: '강한' },
  5:  { min_weight: 0.70, max_weight: 1.50, scale: 0.50, label: '최대' },
  6:  { min_weight: 0.62, max_weight: 1.60, scale: 0.60, label: '최대+' },
  7:  { min_weight: 0.55, max_weight: 1.70, scale: 0.70, label: '최대++' },
  8:  { min_weight: 0.50, max_weight: 1.80, scale: 0.80, label: '극한' },
  9:  { min_weight: 0.45, max_weight: 1.90, scale: 0.90, label: '극한+' },
  10: { min_weight: 0.40, max_weight: 2.00, scale: 1.00, label: '극한++' },
};
// 새 디자인의 최대 가중치(서버 _DANBOORU_MAGNITUDE_MAX_V2 와 같다) - 올리는 폭만 늘었고 최소는 위 표 그대로.
const DANBOORU_MAGNITUDE_MAX_V2 = { 1: 1.30, 2: 1.50, 3: 1.70, 4: 1.84, 5: 2.00, 6: 2.20, 7: 2.40, 8: 2.60, 9: 2.80, 10: 3.00 };

// 서버 기본값과 같다(core.danbooru_weight_post.DEFAULTS) - 저장 파일에 없는 칸을 그릴 때만 쓴다.
export const DANBOORU_WEIGHT_DEFAULTS = {
  context_mode: 'rating_person',
  vibration_on: false,
  vibration_ratio: 10,
  vibration_add_min: 0,
  vibration_add_max: 0.6,
  vibration_chance: 60,
  vibration_pools: ['body', 'face', 'clothes'],
  vibration_prefer_weak: true,
  step: 0,
  group_equal: true,
  chaos_on: false,
  chaos_width: 10,
  reroll_on_generate: false,
  base_on: true,
  assoc_on: false,
  assoc_implication: true,
  assoc_words: true,
  assoc_jitter: 10,
  shuffle_on: false,
  shuffle_on_generate: false,
  variable_on: false,
  variable_on_generate: false,
  variable_cut: 10,
  variable_add: 2,
  variable_band: 60,
  variable_cut_axes: ['situation'],
  variable_add_axes: ['situation'],
};
// 가변 프롬프트가 고를 수 있는 갈래(이벤트 맵 대분류 id) - 사용자 결정 12-07: 사물 · 배경 · 상황만, 기본 상황.
const VARIABLE_AXES = [['object', '사물'], ['scene', '배경·장소'], ['situation', '상황·상태']];

// 얼마나 드문지를 어느 게시물에서 재는가
const CONTEXT_OPTIONS = [['off', '전체'], ['rating', '같은 등급'], ['rating_person', '같은 등급 · 인원']];
// 단위는 제목 체크 상자로 켜고 끈다(끄면 step 0). 꺼져 있을 때 단추는 0.05 를 가리킨다.
const STEP_OPTIONS = [[0.05, '0.05'], [0.1, '0.1'], [0.25, '0.25']];
const RATIO_OPTIONS = [[5, '5%'], [10, '10%'], [15, '15%']];
const POOL_OPTIONS = [
  ['body', '신체'], ['face', '얼굴·표정'], ['clothes', '의상·장신구'],
  ['composition', '구도'], ['objects', '사물'], ['place', '장소·배경'],
];
const PERSON_LABEL = { girls: '여', boys: '남', mixed: '남녀', other: '그 외' };
const RATING_LABEL_MAP = { g: 'General', s: 'Sensitive', q: 'Questionable', e: 'Explicit' };
// 기존 디자인의 조작 칸 - 바뀌면 효과 곡선 카드를 다시 그린다.
const CLASSIC_CONTROL_IDS = [
  'modDanMagnitude', 'modDanBlend', 'modDanOverrideOn', 'modDanOverrideScale', 'modDanOverrideMin',
  'modDanOverrideMax', 'modDanRatingOverrideOn', 'modDanRatingOverride', 'modDanInvertWeight',
];
const PREVIEW_ENDPOINT = '/api/danbooru-weight/preview';

function esc(value) {
  return String(value ?? '').replace(/[&<>"']/g, ch => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  }[ch]));
}

function seg(name, options, current) {
  return `<div class="daw-seg" role="radiogroup" data-daw-seg="${name}">${options.map(([value, label]) => `
    <button type="button" role="radio" data-value="${esc(value)}" aria-checked="${String(value) === String(current)}"
      class="${String(value) === String(current) ? 'is-on' : ''}">${esc(label)}</button>`).join('')}</div>`;
}

export function createDanbooruFeedbackController({
  document,
  fetch: fetchFn = (...args) => globalThis.fetch(...args),
  getPrompt = () => '',
  getApiMode = () => 'NAI',
  setTimeout: setTimer = (...args) => globalThis.setTimeout(...args),
  clearTimeout: clearTimer = (...args) => globalThis.clearTimeout(...args),
}) {
  const byId = id => document.getElementById(id);
  let root = null;
  let host = null;            // 창 몸통(.pe-popup-body) - 판을 바꿀 때 다시 그린다
  let lastSettings = {};      // 마지막으로 그린 설정 + 판을 바꾸며 넘긴 지금 값(저장 안 된 값도 잃지 않는다)
  // 기본은 기존 디자인(사용자 지정 2026-12-16) - 새 디자인(v2)은 '테스트 중' 판이라 저장에 `new` 가 있을 때만.
  let design = 'classic';
  let classicBlendTouched = false;   // 기존 디자인의 Rating 반영 슬라이더(단계 0.1)를 사용자가 움직였나
  let seed = Math.floor(Math.random() * 1e9);
  let previewTimer = null;
  let previewSeq = 0;

  function numberValue(id, fallback) {
    const parsed = parseFloat(byId(id)?.value ?? '');
    return Number.isFinite(parsed) ? parsed : fallback;
  }

  function segValue(name, fallback) {
    const on = root?.querySelector(`[data-daw-seg="${name}"] .is-on`);
    return on ? on.dataset.value : fallback;
  }

  /** 지금 화면 값 - 저장 · 미리보기가 같은 것을 보낸다. 기존 디자인은 예전 칸만 읽고, 새 판의 설정
   *  (Vibration · 단위 · 상황 반영)은 마지막 값 그대로 실어 보낸다 - 저장이 그것들을 지우지 않게. */
  function collect() {
    if (design === 'classic') return collectClassic();
    return { ...collectNew(), design: 'new' };
  }

  /** 기존 디자인의 Rating 반영 - 슬라이더는 0.1 단계라 0.45 를 0.5 로 보여 준다. 사용자가 움직이기 전에는
   *  저장된 값 그대로 쓴다(판만 바꿨는데 값이 바뀌지 않게 - Codex 리뷰 1차). */
  function classicBlend(fallback = 0.3) {
    const stored = Number(lastSettings.rating_blend);
    if (!classicBlendTouched && Number.isFinite(stored)) return stored;
    return numberValue('modDanBlend', fallback);
  }

  function blendText(value) {
    const rounded = Math.round(value * 100) / 100;
    return rounded.toFixed(Math.abs(rounded * 10 - Math.round(rounded * 10)) < 1e-9 ? 1 : 2);
  }

  function collectClassic() {
    return {
      ...lastSettings,
      magnitude: Math.max(1, Math.min(10, parseInt(byId('modDanMagnitude')?.value ?? '3', 10) || 3)),
      rating_blend: classicBlend(0.3),
      override_on: !!byId('modDanOverrideOn')?.checked,
      override_scale: numberValue('modDanOverrideScale', 0.35),
      override_min: numberValue('modDanOverrideMin', 0.8),
      override_max: numberValue('modDanOverrideMax', 1.35),
      rating_override_on: !!byId('modDanRatingOverrideOn')?.checked,
      rating_override: byId('modDanRatingOverride')?.value || 's',
      invert_weight: !!byId('modDanInvertWeight')?.checked,
      design: 'classic',
    };
  }

  function collectNew() {
    const magnitude = Math.max(1, Math.min(10, parseInt(byId('modDanMagnitude')?.value ?? '3', 10) || 3));
    const pools = [...(root?.querySelectorAll('[data-daw-pool].is-on') || [])].map(el => el.dataset.dawPool);
    return {
      magnitude,
      context_mode: segValue('context', DANBOORU_WEIGHT_DEFAULTS.context_mode),
      rating_blend: numberValue('modDanBlend', 0.45),
      override_on: !!byId('modDanOverrideOn')?.checked,
      override_scale: numberValue('modDanOverrideScale', 0.35),
      override_min: numberValue('modDanOverrideMin', 0.8),
      override_max: numberValue('modDanOverrideMax', 1.35),
      rating_override_on: !!byId('modDanRatingOverrideOn')?.checked,
      rating_override: byId('modDanRatingOverride')?.value || 's',
      invert_weight: !!byId('modDanInvertWeight')?.checked,
      vibration_on: !!byId('dawVibOn')?.checked,
      vibration_ratio: parseInt(segValue('ratio', '10'), 10) || 10,
      vibration_add_min: numberValue('dawVibAddMin', DANBOORU_WEIGHT_DEFAULTS.vibration_add_min),
      vibration_add_max: numberValue('dawVibAddMax', DANBOORU_WEIGHT_DEFAULTS.vibration_add_max),
      vibration_chance: numberValue('dawVibChance', DANBOORU_WEIGHT_DEFAULTS.vibration_chance),
      vibration_pools: pools,
      vibration_prefer_weak: !!byId('dawVibWeak')?.checked,
      step: byId('dawStepOn')?.checked ? (Number(segValue('step', '0.05')) || 0.05) : 0,
      group_equal: !!byId('dawGroup')?.checked,
      chaos_on: !!byId('dawChaosOn')?.checked,
      chaos_width: Math.max(2, Math.min(50, Math.round(numberValue('dawChaosWidth', 10) / 2) * 2)),
      reroll_on_generate: !!byId('dawReroll')?.checked,
      base_on: !!byId('dawBaseOn')?.checked,
      assoc_on: !!byId('dawAssocOn')?.checked,
      assoc_implication: !!root?.querySelector('[data-daw-assoc="implication"]')?.classList.contains('is-on'),
      assoc_words: !!root?.querySelector('[data-daw-assoc="words"]')?.classList.contains('is-on'),
      assoc_jitter: Math.max(0, Math.min(30, Math.round(numberValue('dawAssocJitter', 10) / 5) * 5)),
      shuffle_on: !!byId('dawShuffleOn')?.checked,
      shuffle_on_generate: !!byId('dawShuffleGen')?.checked,
      variable_on: !!byId('dawVarOn')?.checked,
      variable_on_generate: !!byId('dawVarGen')?.checked,
      variable_cut: Math.max(0, Math.min(30, Math.round(numberValue('dawVarCut', 10) / 5) * 5)),
      variable_add: Math.max(0, Math.min(5, Math.round(numberValue('dawVarAdd', 2)))),
      variable_band: Math.max(0, Math.min(80, Math.round(numberValue('dawVarBand', 60) / 10) * 10)),
      variable_cut_axes: variableAxes('cut'),
      variable_add_axes: variableAxes('add'),
    };
  }

  function variableAxes(side) {
    return [...(root?.querySelectorAll(`[data-daw-var="${side}"].is-on`) || [])].map(el => el.dataset.dawAxis);
  }

  function variableChips(side, chosen) {
    const on = new Set(Array.isArray(chosen) ? chosen : DANBOORU_WEIGHT_DEFAULTS[`variable_${side}_axes`]);
    return VARIABLE_AXES.map(([id, label]) => `<button type="button" class="daw-chip${on.has(id) ? ' is-on' : ''}"
      data-daw-var="${side}" data-daw-axis="${id}" aria-pressed="${on.has(id)}">${label}</button>`).join('');
  }

  function markup(settings) {
    const s = { ...DANBOORU_WEIGHT_DEFAULTS, ...settings };
    const mag = Number(s.magnitude ?? 3);
    const blend = Number(settings.rating_blend ?? 0.45);
    const pools = new Set(Array.isArray(s.vibration_pools) ? s.vibration_pools : DANBOORU_WEIGHT_DEFAULTS.vibration_pools);
    const advOpen = s.override_on || s.rating_override_on || s.invert_weight;
    const ratingOpt = (v, label) => `<option value="${v}"${(s.rating_override || 's') === v ? ' selected' : ''}>${label}</option>`;
    return `
    <div class="daw">
      <div class="daw-desc" data-daw-testing>새 디자인은 테스트 중인 기능입니다. 생성 결과가 예고 없이 바뀔 수 있으며, 머리의 [기존 디자인]으로 언제든 되돌릴 수 있습니다.</div>
      <section class="daw-sec" id="dawBaseSec">
        <div class="daw-head"><label class="daw-toggle"><input type="checkbox" id="dawBaseOn"${s.base_on ? ' checked' : ''}> 자동 가중치</label>
          <span class="daw-val" id="dawMagText"></span></div>
        <div class="daw-desc" id="dawBaseDesc"></div>
        <div class="daw-body">
          <div class="daw-row" title="올릴수록 드문 태그와 흔한 태그의 가중치 차이가 커집니다">
            <span class="daw-key">강도</span>
            <input type="range" class="daw-range" id="modDanMagnitude" min="1" max="10" step="1" value="${esc(mag)}">
          </div>
          <div class="daw-row daw-wrap" title="태그가 드문지를 어느 게시물에서 잴지 정합니다. 섞는 정도는 고급의 [기준 반영]에서 바꿉니다">
            <span class="daw-key">기준</span>
            ${seg('context', CONTEXT_OPTIONS, s.context_mode)}
            <span class="daw-hint" id="dawCtxNow"></span>
          </div>
          <div class="daw-hint daw-ex" id="dawCtxHint"></div>
        </div>
      </section>
      <section class="daw-sec" id="dawVibSec">
        <label class="daw-head daw-toggle"><span><input type="checkbox" id="dawVibOn"${s.vibration_on ? ' checked' : ''}> Vibration</span></label>
        <div class="daw-desc" title="강조된 태그는 연관 태그 묶기와 Chaos를 받지 않습니다">[Random]마다 태그 몇 개를 무작위로 골라 가중치를 더 올립니다</div>
        <div class="daw-body">
          <div class="daw-row" title="자동 가중치 대상 태그 수에 대한 비율입니다. 적어도 1개는 고릅니다">
            <span class="daw-key">개수</span>${seg('ratio', RATIO_OPTIONS, s.vibration_ratio)}
          </div>
          <div class="daw-row" title="고른 태그의 가중치에 더하는 가장 작은 값입니다">
            <span class="daw-key">최소</span>
            <input type="range" class="daw-range" id="dawVibAddMin" min="0" max="1" step="0.05" value="${esc(s.vibration_add_min)}">
            <span class="daw-val" id="dawVibAddMinText"></span>
          </div>
          <div class="daw-row" title="고른 태그의 가중치에 더하는 가장 큰 값입니다. 3.00까지만 올리고, 이미 3.00을 넘은 가중치는 그대로 둡니다">
            <span class="daw-key">최대</span>
            <input type="range" class="daw-range" id="dawVibAddMax" min="0" max="1" step="0.05" value="${esc(s.vibration_add_max)}">
            <span class="daw-val" id="dawVibAddMaxText"></span>
          </div>
          <div class="daw-row" title="태그마다가 아니라 프롬프트마다 한 번 정합니다">
            <span class="daw-key">확률</span>
            <input type="range" class="daw-range" id="dawVibChance" min="0" max="100" step="10" value="${esc(s.vibration_chance)}">
            <span class="daw-val" id="dawVibChanceText"></span>
          </div>
          <div class="daw-row daw-row-top">
            <span class="daw-key">대상</span>
            <div class="daw-ctl">${POOL_OPTIONS.map(([key, label]) => `<button type="button" class="daw-chip${pools.has(key) ? ' is-on' : ''}"
              data-daw-pool="${key}" aria-pressed="${pools.has(key)}">${label}</button>`).join('')}</div>
          </div>
          <label class="daw-check"><input type="checkbox" id="dawVibWeak"${s.vibration_prefer_weak ? ' checked' : ''}>
            가중치가 낮은 태그일수록 잘 뽑힙니다</label>
          <div class="daw-hint daw-ex" id="dawVibEx"></div>
        </div>
      </section>
      <section class="daw-sec" id="dawStepSec">
        <label class="daw-head daw-toggle"><span><input type="checkbox" id="dawStepOn"${Number(s.step) > 0 ? ' checked' : ''}> 단위로 묶기</span></label>
        <div class="daw-desc" title="Chaos Mode도 켜져 있으면 위아래 단위 중 하나로 무작위로 맞춥니다">제각각인 가중치를 정한 단위로 반올림합니다</div>
        <div class="daw-body">
          <div class="daw-row">
            <span class="daw-key">단위</span>${seg('step', STEP_OPTIONS, Number(s.step) > 0 ? s.step : 0.05)}
            <span class="daw-hint" id="dawStepEx"></span>
          </div>
          <label class="daw-check"><input type="checkbox" id="dawGroup"${s.group_equal ? ' checked' : ''}> 값이 같은 태그가 나란히 있으면 한 괄호로 묶습니다</label>
        </div>
      </section>
      <section class="daw-sec" id="dawAssocSec">
        <label class="daw-head daw-toggle"><span><input type="checkbox" id="dawAssocOn"${s.assoc_on ? ' checked' : ''}> 연관 태그 묶기</span></label>
        <div class="daw-desc" title="Vibration으로 강조된 태그는 묶지 않습니다">뜻이나 이름이 이어진 태그를 첫 태그 옆으로 옮겨 한 괄호로 묶고, 평균 가중치를 함께 씁니다</div>
        <div class="daw-body">
          <div class="daw-row daw-row-top">
            <span class="daw-key">기준</span>
            <div class="daw-ctl">
              <button type="button" class="daw-chip${s.assoc_implication ? ' is-on' : ''}" data-daw-assoc="implication"
                aria-pressed="${!!s.assoc_implication}" title="Danbooru 의 태그 함의를 따릅니다. 예: hitachi magic wand → vibrator → sex toy">의존 관계</button>
              <button type="button" class="daw-chip${s.assoc_words ? ' is-on' : ''}" data-daw-assoc="words"
                aria-pressed="${!!s.assoc_words}" title="한 태그의 단어가 다른 태그에 모두 들어 있으면 묶습니다. 예: shirt · white shirt">이름 겹침</button>
            </div>
          </div>
          <div class="daw-row" title="묶음의 평균 가중치를 이 비율 안에서 무작위로 올리거나 내립니다">
            <span class="daw-key">변동</span>
            <input type="range" class="daw-range" id="dawAssocJitter" min="0" max="30" step="5" value="${esc(s.assoc_jitter)}">
            <span class="daw-val" id="dawAssocJitterText"></span>
          </div>
          <div class="daw-hint daw-ex" id="dawAssocEx"></div>
        </div>
      </section>
      <section class="daw-sec" id="dawChaosSec">
        <label class="daw-head daw-toggle"><span><input type="checkbox" id="dawChaosOn"${s.chaos_on ? ' checked' : ''}> Chaos Mode</span></label>
        <div class="daw-desc" title="한 괄호로 묶인 태그는 함께 바뀌고, Vibration으로 강조된 태그는 그대로입니다">태그마다 가중치를 정한 폭 안에서 무작위로 올리거나 내립니다</div>
        <div class="daw-body">
          <div class="daw-row">
            <span class="daw-key">폭</span>
            <input type="range" class="daw-range" id="dawChaosWidth" min="2" max="50" step="2" value="${esc(s.chaos_width)}">
            <span class="daw-val" id="dawChaosWidthText"></span>
          </div>
          <div class="daw-hint daw-ex" id="dawChaosEx"></div>
        </div>
      </section>
      <section class="daw-sec" id="dawShuffleSec">
        <label class="daw-head daw-toggle"><span><input type="checkbox" id="dawShuffleOn"${s.shuffle_on ? ' checked' : ''}> 태그 섞기</span></label>
        <div class="daw-desc" title="Prefix · Postfix · e621 추가 태그는 섞지 않습니다">랜덤 프롬프트의 태그 순서만 무작위로 바꿉니다. 괄호로 묶인 태그는 함께 움직입니다</div>
        <div class="daw-body">
          <label class="daw-check"><input type="checkbox" id="dawShuffleGen"${s.shuffle_on_generate ? ' checked' : ''}> [생성]할 때도 다시 섞습니다</label>
          <div class="daw-hint daw-ex" id="dawShuffleGenHint"></div>
        </div>
      </section>
      <section class="daw-sec" id="dawVarSec">
        <label class="daw-head daw-toggle"><span><input type="checkbox" id="dawVarOn"${s.variable_on ? ' checked' : ''}> 가변 프롬프트</span></label>
        <div class="daw-desc">[Random]마다 태그 일부를 빼고, 남은 태그와 함께 자주 나오는 덜 흔한 태그를 끝에 넣습니다. 이벤트 맵 데이터가 필요합니다</div>
        <div class="daw-body">
          <div class="daw-row" title="뺄 갈래에 속한 태그 가운데 이 비율만큼 뺍니다">
            <span class="daw-key">빼기</span>
            <input type="range" class="daw-range" id="dawVarCut" min="0" max="30" step="5" value="${esc(s.variable_cut)}">
            <span class="daw-val" id="dawVarCutText"></span>
          </div>
          <div class="daw-row daw-row-top">
            <span class="daw-key">뺄 갈래</span>
            <div class="daw-ctl">${variableChips('cut', s.variable_cut_axes)}</div>
          </div>
          <div class="daw-row" title="넣을 수 있는 최대 개수입니다. 같은 후보가 매번 들어가지 않도록 후보 하나는 Random 네 번에 한 번 정도만 들어가고, 후보가 적으면 이보다 적게 넣습니다">
            <span class="daw-key">넣기</span>
            <input type="range" class="daw-range" id="dawVarAdd" min="0" max="5" step="1" value="${esc(s.variable_add)}">
            <span class="daw-val" id="dawVarAddText"></span>
          </div>
          <div class="daw-row daw-row-top">
            <span class="daw-key">넣을 갈래</span>
            <div class="daw-ctl">${variableChips('add', s.variable_add_axes)}</div>
          </div>
          <div class="daw-row" title="넣을 태그를 고르는 구간입니다. 0%는 가장 흔한 쪽, 100%는 가장 희귀한 쪽입니다">
            <span class="daw-key">희소 구간</span>
            <input type="range" class="daw-range" id="dawVarBand" min="0" max="80" step="10" value="${esc(s.variable_band)}">
            <span class="daw-val" id="dawVarBandText"></span>
          </div>
          <label class="daw-check"><input type="checkbox" id="dawVarGen"${s.variable_on_generate ? ' checked' : ''}> [생성]할 때도 다시 빼고 넣습니다</label>
          <div class="daw-hint daw-ex" id="dawVarGenHint"></div>
          <div class="daw-hint daw-ex" id="dawVarEx"></div>
        </div>
      </section>
      <section class="daw-sec">
        <label class="daw-head daw-toggle"><span><input type="checkbox" id="dawReroll"${s.reroll_on_generate ? ' checked' : ''}> [생성]할 때 가중치 다시 정하기</span></label>
        <div class="daw-desc">끄면 [Random] 때 정한 가중치를 계속 씁니다. 켜면 [생성]과 Auto Gen마다 Vibration · 연관 태그 묶기 · Chaos의 무작위 값을 다시 뽑고, 드문 정도로 정한 기본 가중치는 유지합니다. 랜덤 프롬프트를 직접 고쳤으면 그대로 둡니다</div>
      </section>
      <section class="daw-sec">
        <div class="daw-head"><span>미리보기 <span class="daw-hint">지금 프롬프트</span></span>
          <button type="button" class="daw-btn" id="dawRoll" data-naia-guide="무작위로 정하는 값을 다시 뽑아 봅니다. 저장하거나 프롬프트를 바꾸지 않습니다">다시 굴리기</button></div>
        <div class="daw-tokens" id="dawTokens"></div>
        <div class="daw-out" id="dawOut"></div>
        <div class="daw-hint" id="dawCov"></div>
      </section>
      <details class="daw-adv"${advOpen ? ' open' : ''}>
        <summary>고급 - 직접 범위 · 기준 반영 · 등급 고정 · 반전</summary>
        <div class="daw-hint">자동 가중치를 켰을 때 적용됩니다</div>
        <label class="daw-check"><input type="checkbox" id="modDanOverrideOn"${s.override_on ? ' checked' : ''}> 강도 단계 대신 직접 범위를 정합니다</label>
        <div class="daw-grid3">
          <label title="가장 흔한 태그는 1.00에서 이만큼 내리고, 가장 드문 태그는 이만큼 올립니다"><span>변화량</span><input class="mod-input" id="modDanOverrideScale" type="number" min="0" max="5" step="0.05" value="${esc(s.override_scale ?? 0.35)}"></label>
          <label title="이보다 낮은 가중치는 이 값으로 맞춥니다"><span>최소</span><input class="mod-input" id="modDanOverrideMin" type="number" min="0" max="5" step="0.05" value="${esc(s.override_min ?? 0.8)}"></label>
          <label title="이보다 높은 가중치는 이 값으로 맞춥니다"><span>최대</span><input class="mod-input" id="modDanOverrideMax" type="number" min="0" max="10" step="0.05" value="${esc(s.override_max ?? 1.35)}"></label>
        </div>
        <div class="daw-row" title="0은 전체 게시물의 통계만, 1은 위에서 고른 기준의 통계만 씁니다">
          <span class="daw-key">기준 반영</span>
          <input type="range" class="daw-range" id="modDanBlend" min="0" max="1" step="0.05" value="${esc(blend)}">
          <span class="daw-val" id="dawBlendText"></span>
        </div>
        <div class="daw-row" title="프롬프트의 등급 대신 고른 등급의 통계를 씁니다">
          <label class="daw-check"><input type="checkbox" id="modDanRatingOverrideOn"${s.rating_override_on ? ' checked' : ''}> 등급 고정</label>
          <select class="mod-select" id="modDanRatingOverride">${ratingOpt('g', 'General')}${ratingOpt('s', 'Sensitive')}${ratingOpt('q', 'Questionable')}${ratingOpt('e', 'Explicit')}</select>
        </div>
        <label class="daw-check"><input type="checkbox" id="modDanInvertWeight"${s.invert_weight ? ' checked' : ''}> 반전 - 흔한 태그를 올리고 드문 태그를 내립니다</label>
      </details>
    </div>
    <div class="pe-aux-foot">
      <button type="button" class="pe-aux-save" onclick="savePromptEngineeringDanbooruSettings()">저장</button>
    </div>`;
  }

  function classicMarkup(danbooru) {
    const mag = Number(danbooru.magnitude ?? 3);
    const blend = Number(danbooru.rating_blend ?? 0.3);
    const advOpen = danbooru.override_on || danbooru.rating_override_on || danbooru.invert_weight;
    const ratingOpt = (v, label) => `<option value="${v}"${(danbooru.rating_override || 's') === v ? ' selected' : ''}>${label}</option>`;
    return `
    <div class="daw-classic">
    <div class="mod-boost-block">
      <div class="mod-boost-head">
        <span class="mod-boost-name">강조 강도 <span class="mod-boost-chip" id="modDanMagLabel">추천</span></span>
        <span class="mod-boost-val" id="modDanMagValue">${mag} / 10</span>
      </div>
      <input type="range" class="mod-boost-slider" id="modDanMagnitude" min="1" max="10" step="1" value="${esc(mag)}">
      <div class="mod-boost-scale"><span>약한</span><span>추천</span><span>극한++</span></div>
      <div class="mod-boost-caption">적용 범위 <span id="modDanRange">0.80 ~ 1.35</span></div>
    </div>
    <div class="mod-boost-block">
      <div class="mod-boost-head">
        <span class="mod-boost-name">Rating 반영</span>
        <span class="mod-boost-val" id="modDanBlendValue">${blendText(blend)}</span>
      </div>
      <input type="range" class="mod-boost-slider" id="modDanBlend" min="0" max="1" step="0.1" value="${esc(blend)}">
      <div class="mod-boost-scale"><span>전역 IDF</span><span>Rating IDF</span></div>
    </div>
    <div id="modDanFeedback"></div>
    <details class="mod-boost-adv"${advOpen ? ' open' : ''}>
      <summary>고급 — 오버라이드 · Rating 강제 · 반전</summary>
      <label class="mod-checkbox-item">
        <input type="checkbox" id="modDanOverrideOn" ${danbooru.override_on ? 'checked' : ''}>
        <span class="mod-checkbox-label">커스텀 오버라이드 (프리셋 곡선 대체)</span>
      </label>
      <div class="mod-grid-3">
        <label class="mod-field">
          <span class="mod-field-label">Scale</span>
          <input class="mod-input" id="modDanOverrideScale" type="number" min="0" max="5" step="0.05" value="${esc(danbooru.override_scale ?? 0.35)}">
        </label>
        <label class="mod-field">
          <span class="mod-field-label">Min</span>
          <input class="mod-input" id="modDanOverrideMin" type="number" min="0" max="5" step="0.05" value="${esc(danbooru.override_min ?? 0.8)}">
        </label>
        <label class="mod-field">
          <span class="mod-field-label">Max</span>
          <input class="mod-input" id="modDanOverrideMax" type="number" min="0" max="10" step="0.05" value="${esc(danbooru.override_max ?? 1.35)}">
        </label>
      </div>
      <label class="mod-checkbox-item">
        <input type="checkbox" id="modDanRatingOverrideOn" ${danbooru.rating_override_on ? 'checked' : ''}>
        <span class="mod-checkbox-label">Rating 강제 (모든 태그에 고정 등급 적용)</span>
      </label>
      <div class="mod-inline-row">
        <select class="mod-select" id="modDanRatingOverride">${ratingOpt('g', 'General')}${ratingOpt('s', 'Sensitive')}${ratingOpt('q', 'Questionable')}${ratingOpt('e', 'Explicit')}</select>
      </div>
      <label class="mod-checkbox-item">
        <input type="checkbox" id="modDanInvertWeight" ${danbooru.invert_weight ? 'checked' : ''}>
        <span class="mod-checkbox-label">가중치 반전 (흔한 태그를 강조)</span>
      </label>
    </details>
    </div>
    <div class="pe-aux-foot">
      <button type="button" class="pe-aux-save" onclick="savePromptEngineeringDanbooruSettings()">저장</button>
    </div>`;
  }

  /** 예전 곡선 카드의 값(예전 danbooruFeedback.getPreviewState 그대로). */
  function classicState(baseSettings = {}) {
    const magnitude = Math.max(1, Math.min(10, parseInt(byId('modDanMagnitude')?.value ?? '', 10)
      || Number(baseSettings.magnitude ?? 3)));
    const preset = DANBOORU_MAGNITUDE_TABLE[magnitude] || DANBOORU_MAGNITUDE_TABLE[3];
    const overrideOn = !!byId('modDanOverrideOn')?.checked;
    const ratingOverrideOn = !!byId('modDanRatingOverrideOn')?.checked;
    return {
      magnitude,
      label: preset.label,
      overrideOn,
      ratingOverrideOn,
      ratingOverride: byId('modDanRatingOverride')?.value || baseSettings.rating_override || 's',
      invertWeight: !!byId('modDanInvertWeight')?.checked,
      minWeight: overrideOn ? numberValue('modDanOverrideMin', Number(baseSettings.override_min ?? preset.min_weight)) : preset.min_weight,
      maxWeight: overrideOn ? numberValue('modDanOverrideMax', Number(baseSettings.override_max ?? preset.max_weight)) : preset.max_weight,
      scale: overrideOn ? numberValue('modDanOverrideScale', Number(baseSettings.override_scale ?? preset.scale)) : preset.scale,
      blend: classicBlend(Number(baseSettings.rating_blend ?? 0.3)),
    };
  }

  function classicCard(state) {
    const spread = Math.max(0, state.maxWeight - state.minWeight);
    const chipTone = spread >= 0.9 ? 'danger' : spread >= 0.55 ? 'accent' : 'muted';
    const samples = [
      { label: 'Common', value: state.invertWeight ? state.maxWeight : state.minWeight, tone: state.invertWeight ? 'high' : 'low' },
      { label: 'Neutral', value: 1.0, tone: 'mid' },
      { label: 'Rare', value: state.invertWeight ? state.minWeight : state.maxWeight, tone: state.invertWeight ? 'low' : 'high' },
    ];
    const maxVisual = Math.max(2.0, state.maxWeight, state.minWeight, 1.0);
    const directionText = state.invertWeight ? 'High-frequency tags gain weight' : 'Rare tags gain weight';
    const sampleRows = samples.map(item => {
      const pct = Math.max(6, Math.min(100, (item.value / maxVisual) * 100));
      return `
      <div class="mod-dan-sample-row">
        <span class="mod-dan-sample-label">${item.label}</span>
        <div class="mod-dan-sample-bar">
          <span class="mod-dan-sample-fill ${item.tone}" style="width:${pct}%"></span>
        </div>
        <strong>${item.value.toFixed(2)}</strong>
      </div>`;
    }).join('');
    return `
    <div class="mod-dan-feedback-card">
      <div class="mod-dan-feedback-head">
        <div>
          <div class="mod-dan-feedback-title">${state.magnitude}단계 · ${state.label}</div>
          <div class="mod-dan-feedback-subtitle">${state.overrideOn ? 'Custom curve active' : 'Preset curve active'} · ${directionText}</div>
        </div>
        <span class="mod-dan-pill ${chipTone}">spread ${spread.toFixed(2)}</span>
      </div>
      <div class="mod-dan-pill-row">
        <span class="mod-dan-pill muted">scale ${state.scale.toFixed(2)}</span>
        <span class="mod-dan-pill muted">blend ${(state.blend * 100).toFixed(0)}%</span>
        <span class="mod-dan-pill ${state.ratingOverrideOn ? 'accent' : 'muted'}">${state.ratingOverrideOn ? `IDF ${RATING_LABEL_MAP[state.ratingOverride] || state.ratingOverride}` : 'IDF auto'}</span>
        <span class="mod-dan-pill ${state.invertWeight ? 'danger' : 'muted'}">${state.invertWeight ? 'inverted' : 'normal'}</span>
      </div>
      <div class="mod-dan-range-caption">Effective weight curve</div>
      <div class="mod-dan-sample-list">${sampleRows}</div>
    </div>`;
  }

  function classicSync() {
    const state = classicState(lastSettings);
    const feedback = byId('modDanFeedback');
    if (feedback) feedback.innerHTML = classicCard(state);
    const set = (id, text) => { const el = byId(id); if (el) el.textContent = text; };
    set('modDanMagLabel', state.label);
    set('modDanMagValue', `${state.magnitude} / 10`);
    set('modDanRange', `${state.minWeight.toFixed(2)} ~ ${state.maxWeight.toFixed(2)}`);
    set('modDanBlendValue', blendText(state.blend));
    ['modDanOverrideScale', 'modDanOverrideMin', 'modDanOverrideMax'].forEach(id => {
      const el = byId(id);
      if (el) el.disabled = !state.overrideOn;
    });
    const ratingSelect = byId('modDanRatingOverride');
    if (ratingSelect) ratingSelect.disabled = !state.ratingOverrideOn;
  }

  function syncLabels() {
    if (design === 'classic') {
      classicSync();
      return;
    }
    const state = collect();
    const preset = DANBOORU_MAGNITUDE_TABLE[state.magnitude] || DANBOORU_MAGNITUDE_TABLE[3];
    const min = state.override_on ? state.override_min : preset.min_weight;
    const max = state.override_on ? state.override_max : (DANBOORU_MAGNITUDE_MAX_V2[state.magnitude] ?? preset.max_weight);
    const set = (id, text) => { const el = byId(id); if (el) el.textContent = text; };
    set('dawMagText', `${state.override_on ? '직접 범위' : `${state.magnitude} · ${preset.label}`} · ${min.toFixed(2)} ~ ${max.toFixed(2)}`);
    set('dawBaseDesc', `Danbooru에서 ${state.invert_weight ? '흔한' : '드문'} 태그는 가중치를 올리고 ${state.invert_weight ? '드문' : '흔한'
      } 태그는 내립니다. 끄면 모든 태그가 1.00에서 시작합니다`);
    set('dawCtxHint', {off: '전체 게시물 통계로 드문 정도를 잽니다', rating: '프롬프트와 등급이 같은 게시물의 통계도 함께 씁니다',
      rating_person: '프롬프트와 등급 · 인원 구성이 같은 게시물의 통계도 함께 씁니다'}[state.context_mode] || '');
    const vibCount = Math.max(1, Math.floor(20 * state.vibration_ratio / 100 + 0.5));      // 서버 choose_spikes 와 같은 셈
    set('dawVibEx', !state.vibration_pools.length ? '대상을 하나 이상 골라야 동작합니다'
      : `태그가 20개면 ${vibCount > 1 ? '최대 ' : ''}${vibCount}개를 골라 ${state.vibration_add_min.toFixed(2)} ~ ${state.vibration_add_max.toFixed(2)
        }을 더합니다. 프롬프트 10번 중 ${Math.round(state.vibration_chance / 10)}번꼴로 적용됩니다`);
    set('dawStepEx', `예: 0.57 → ${{0.05: '0.55', 0.1: '0.60', 0.25: '0.50'}[Number(segValue('step', '0.05'))] || ''}`);
    set('dawAssocEx', state.assoc_implication ? '예: hitachi magic wand, vibrator, sex toy → 한 괄호'
      : state.assoc_words ? '예: shirt, white shirt → 한 괄호' : '기준을 하나 이상 골라야 동작합니다');
    const cuts = state.variable_cut > 0 && state.variable_cut_axes.length > 0;
    const adds = state.variable_add > 0 && state.variable_add_axes.length > 0;
    set('dawVarEx', cuts || adds ? '예: 상황 갈래는 summer festival, 사물 갈래는 chalk 같은 태그입니다. 미리보기에는 나오지 않습니다'
      : '빼거나 넣을 갈래와 양을 정해야 동작합니다');
    set('dawVibAddMinText', `+${state.vibration_add_min.toFixed(2)}`);
    set('dawVibAddMaxText', `+${state.vibration_add_max.toFixed(2)}`);
    set('dawChaosWidthText', `${state.chaos_width}%`);
    set('dawChaosEx', `예: 1.00 → ${(1 - state.chaos_width / 200).toFixed(2)} ~ ${(1 + state.chaos_width / 200).toFixed(2)
      }. 결과는 강도 범위(${min.toFixed(2)} ~ ${max.toFixed(2)})를 넘지 않습니다`);
    root?.querySelector('#dawChaosSec')?.classList.toggle('is-off', !state.chaos_on);
    root?.querySelector('#dawStepSec')?.classList.toggle('is-off', !state.step);
    set('dawVibChanceText', `${Math.round(state.vibration_chance)}%`);
    set('dawBlendText', state.rating_blend.toFixed(2));
    root?.querySelector('#dawVibSec')?.classList.toggle('is-off', !state.vibration_on);
    root?.querySelector('#dawBaseSec')?.classList.toggle('is-off', !state.base_on);
    root?.querySelector('#dawAssocSec')?.classList.toggle('is-off', !state.assoc_on);
    root?.querySelector('#dawShuffleSec')?.classList.toggle('is-off', !state.shuffle_on);
    root?.querySelector('#dawVarSec')?.classList.toggle('is-off', !state.variable_on);
    set('dawVarCutText', `${state.variable_cut}%`);
    set('dawVarAddText', `최대 ${state.variable_add}개`);
    const bandFrom = Math.max(0, Math.min(state.variable_band, 60));   // 폭 40 - 끝이 100 을 넘으면 시작을 당긴다(서버 band_start)
    set('dawVarBandText', `${bandFrom}~${bandFrom + 40}%`);
    set('dawAssocJitterText', `±${state.assoc_jitter}%`);
    const needsReroll = '아래의 [생성]할 때 가중치 다시 정하기를 켜야 동작합니다';       // 예전에 저장한 값만 이 상태일 수 있다
    set('dawShuffleGenHint', state.shuffle_on_generate && !state.reroll_on_generate ? needsReroll : '');
    set('dawVarGenHint', state.variable_on_generate && !state.reroll_on_generate ? needsReroll : '');
    ['modDanOverrideScale', 'modDanOverrideMin', 'modDanOverrideMax'].forEach(id => {
      const el = byId(id);
      if (el) el.disabled = !state.override_on;
    });
    const ratingSelect = byId('modDanRatingOverride');
    if (ratingSelect) ratingSelect.disabled = !state.rating_override_on;
    const blend = byId('modDanBlend');
    if (blend) blend.disabled = state.context_mode === 'off';
  }

  function renderPreview(data) {
    const tokens = byId('dawTokens');
    const out = byId('dawOut');
    const cov = byId('dawCov');
    const ctx = byId('dawCtxNow');
    if (!tokens || !out || !cov) return;
    const report = data?.report || {};
    const rows = Array.isArray(report.tags) ? report.tags : [];
    tokens.innerHTML = rows.map(row => {
      const reason = row.reason || 'missing';
      const spike = Boolean(row.spike);
      const weight = Number(row.final ?? row.base);
      const shown = reason === 'ok' && Number.isFinite(weight) && Math.abs(weight - 1) >= 0.005;
      const cls = spike ? 'is-spike' : reason === 'missing' ? 'is-missing' : reason === 'ok' ? '' : 'is-plain';
      const tip = reason === 'missing' ? '통계에 없는 태그 - 손대지 않음'
        : reason === 'quality' ? '품질 · 등급 토큰 - 손대지 않음'
          : reason === 'person' ? '인원 태그 - 손대지 않음'
            : reason === 'artist' ? '작가 태그 - 손대지 않음'
              : reason === 'user' ? '직접 붙인 가중치 - 그대로' : spike ? 'Vibration 으로 강조됨' : '';
      return `<span class="daw-tok ${cls}"${tip ? ` title="${esc(tip)}"` : ''}>${esc(row.tag)}${shown ? ` <b>${weight.toFixed(2)}</b>` : ''}</span>`;
    }).join('');
    out.textContent = data?.output || '';
    const c = data?.coverage || {};
    const parts = [`가중치 ${Number(c.weighted || 0)}개`];
    if (c.unchanged) parts.push(`1.00 ${Number(c.unchanged)}개`);
    if (c.user) parts.push(`직접 붙임 ${Number(c.user)}개`);
    if (c.missing) parts.push(`통계 없음 ${Number(c.missing)}개: ${(c.missing_tags || []).slice(0, 6).join(', ')}`);
    const vib = Array.isArray(report.vibration) ? report.vibration : [];
    if (report.chaos?.on) parts.push(`Chaos ${Number(report.chaos.width) || 0}%`);
    if (collect().vibration_on) parts.push(vib.length ? `이번에 강조됨: ${vib.map(v => v.tag).join(', ')}` : '이번에는 강조 없음');
    if (data?.table?.source === 'legacy_json') parts.push('예전 통계 사용 중(인원 구분 없음)');
    cov.textContent = parts.join(' · ');
    if (ctx) {
      const rc = report.context || {};
      ctx.textContent = rc.rating ? `지금: ${String(rc.rating).toUpperCase()}${rc.person ? ` · ${PERSON_LABEL[rc.person] || rc.person}` : ''}` : '';
    }
  }

  async function refreshPreview() {
    if (!root || !byId('dawTokens')) return;
    const prompt = String(getPrompt() || '').trim();
    const seq = ++previewSeq;
    if (!prompt) {
      byId('dawTokens').innerHTML = '';
      byId('dawOut').textContent = '';
      byId('dawCov').textContent = '메인 프롬프트가 비어 있습니다 - 랜덤 · 생성 뒤에 다시 여세요.';
      return;
    }
    try {
      const res = await fetchFn(PREVIEW_ENDPOINT, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ prompt, api_mode: getApiMode() || 'NAI', settings: collect(), rating: null, seed }),
      });
      const data = await res.json().catch(() => ({}));
      if (seq !== previewSeq || !root?.isConnected) return;   // 그사이 값이 또 바뀌었다 - 늦은 답은 버린다
      if (!res.ok || data.ok === false) throw new Error(data.error || `HTTP ${res.status}`);
      renderPreview(data);
    } catch (error) {
      if (seq !== previewSeq) return;
      const cov = byId('dawCov');
      if (cov) cov.textContent = `미리보기를 못 불렀습니다: ${error.message || error}`;
    }
  }

  function schedulePreview(delay = 220) {
    if (previewTimer) clearTimer(previewTimer);
    previewTimer = setTimer(() => { previewTimer = null; void refreshPreview(); }, delay);
  }

  /** 세기 최소 · 최대 - 하나를 다른 쪽 너머로 끌면 다른 쪽이 따라간다(범위가 뒤집히지 않게). */
  function keepAddRangeOrdered(target) {
    const lo = byId('dawVibAddMin');
    const hi = byId('dawVibAddMax');
    if (!lo || !hi || (target !== lo && target !== hi)) return;
    if (parseFloat(lo.value) <= parseFloat(hi.value)) return;
    if (target === lo) hi.value = lo.value;
    else lo.value = hi.value;
  }

  /** [생성] 때 다시 섞기 · 빼고 넣기는 가중치를 다시 정할 때 함께 일어난다(서버 reroll). 켜 놓고도 아무 일이 없던
   *  조합이 남지 않게 함께 켜고 끈다(제보 2026-12-30). */
  function linkReroll(target) {
    const reroll = byId('dawReroll');
    if (!reroll || !target) return;
    const pairs = [['dawShuffleOn', 'dawShuffleGen'], ['dawVarOn', 'dawVarGen']];
    if (target === reroll) {
      if (!reroll.checked) pairs.forEach(([, gen]) => { const el = byId(gen); if (el) el.checked = false; });
      return;
    }
    if (pairs.some(ids => ids.some(id => byId(id) === target) && ids.every(id => byId(id)?.checked))) reroll.checked = true;
  }

  function onChange(event) {
    keepAddRangeOrdered(event?.target);
    linkReroll(event?.target);
    syncLabels();
    schedulePreview();
  }

  /** 머리의 판 단추를 지금 판에 맞춘다(단추는 index.html 의 창 머리에 있다). */
  function syncDesignSwitch() {
    document.querySelectorAll?.('[data-daw-design]').forEach(btn => {
      const on = btn.dataset.dawDesign === design;
      btn.classList.toggle('is-on', on);
      btn.setAttribute('aria-checked', String(on));
    });
  }

  function draw() {
    if (!host) return;
    previewSeq += 1;                       // 다른 판의 늦은 미리보기 답은 버린다
    if (previewTimer) { clearTimer(previewTimer); previewTimer = null; }
    if (design === 'classic') {
      host.innerHTML = classicMarkup(lastSettings);
      root = host.querySelector('.daw-classic');
      classicBlendTouched = false;
      byId('modDanBlend')?.addEventListener('input', () => { classicBlendTouched = true; });
      CLASSIC_CONTROL_IDS.forEach(id => {
        const el = byId(id);
        if (!el) return;
        el.addEventListener(el.tagName === 'SELECT' || el.type === 'checkbox' ? 'change' : 'input', classicSync);
      });
      classicSync();
      syncDesignSwitch();
      return;
    }
    host.innerHTML = markup(lastSettings);
    root = host.querySelector('.daw');
    root.addEventListener('input', onChange);
    root.addEventListener('change', onChange);
    root.addEventListener('click', event => {
      const segBtn = event.target.closest('[data-daw-seg] button');
      if (segBtn) {
        segBtn.parentElement.querySelectorAll('button').forEach(btn => {
          const on = btn === segBtn;
          btn.classList.toggle('is-on', on);
          btn.setAttribute('aria-checked', String(on));
        });
        onChange();
        return;
      }
      const assocChip = event.target.closest('[data-daw-assoc]');
      if (assocChip) {
        const on = !assocChip.classList.contains('is-on');
        assocChip.classList.toggle('is-on', on);
        assocChip.setAttribute('aria-pressed', String(on));
        onChange();
        return;
      }
      const varChip = event.target.closest('[data-daw-var]');
      if (varChip) {
        const on = !varChip.classList.contains('is-on');
        varChip.classList.toggle('is-on', on);
        varChip.setAttribute('aria-pressed', String(on));
        onChange();
        return;
      }
      const chip = event.target.closest('[data-daw-pool]');
      if (chip) {
        const on = !chip.classList.contains('is-on');
        chip.classList.toggle('is-on', on);
        chip.setAttribute('aria-pressed', String(on));
        onChange();
        return;
      }
      if (event.target.closest('#dawRoll')) {
        seed = Math.floor(Math.random() * 1e9);
        schedulePreview(0);
      }
    });
    syncLabels();
    syncDesignSwitch();
    schedulePreview(0);
  }

  /** 창 몸통을 그리고 묶는다(promptEngineeringPopupRenderers.renderDanbooru 가 부른다). */
  function render(body, settings = {}) {
    if (!body) return;
    host = body;
    lastSettings = { ...(settings || {}) };
    // ⚠️ 서버(`core.danbooru_weight_post.is_new_design`)와 같은 판정 - `design` 이 없으면 기존 디자인이다.
    design = lastSettings.design === 'new' ? 'new' : 'classic';
    draw();
  }

  /** 머리의 [새 디자인 | 기존 디자인] - 지금 칸의 값을 넘겨 다른 판으로 다시 그린다(저장은 [저장] 이 한다). */
  function switchDesign(next) {
    if (next !== 'new' && next !== 'classic') return;
    if (next === design || !host?.isConnected) { syncDesignSwitch(); return; }
    lastSettings = { ...lastSettings, ...collect(), design: next };
    design = next;
    draw();
  }

  document.addEventListener?.('click', event => {
    const btn = event.target?.closest?.('[data-daw-design]');
    if (btn) switchDesign(btn.dataset.dawDesign);
  });

  // 옛 이름(app.js 의 bindDanbooruFeedback · syncDanbooruFeedback) - 지금 창에서는 라벨 · 미리보기 갱신이다.
  function sync() { if (root?.isConnected) syncLabels(); if (design === 'new' && root?.isConnected) schedulePreview(); }
  function bind() { sync(); }
  function getPreviewState(baseSettings = {}) { return design === 'classic' ? classicState(baseSettings) : (root?.isConnected ? collect() : {}); }
  function renderVisualFeedback(state) { return design === 'classic' && state ? classicCard(state) : ''; }

  return { render, collect, refreshPreview, sync, bind, getPreviewState, renderVisualFeedback, switchDesign,
    getDesign: () => design };
}
