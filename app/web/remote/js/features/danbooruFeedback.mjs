// Danbooru Auto-Weight 창(2026-12-06 개편) - 강도 · 상황 반영 · Vibration · 단위로 묶기 · 미리보기.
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

// 서버 기본값과 같다(core.danbooru_weight_post.DEFAULTS) - 저장 파일에 없는 칸을 그릴 때만 쓴다.
export const DANBOORU_WEIGHT_DEFAULTS = {
  context_mode: 'rating_person',
  vibration_on: false,
  vibration_count: 2,
  vibration_strength: 1.6,
  vibration_chance: 60,
  vibration_pools: ['body', 'face', 'clothes'],
  vibration_prefer_weak: true,
  step: 0,
  group_equal: true,
};

const CONTEXT_OPTIONS = [['off', '끔'], ['rating', '등급'], ['rating_person', '등급 + 인원']];
const STEP_OPTIONS = [[0, '끔'], [0.05, '0.05'], [0.1, '0.1'], [0.25, '0.25']];
const POOL_OPTIONS = [
  ['body', '신체'], ['face', '얼굴·표정'], ['clothes', '의상·장신구'],
  ['composition', '구도'], ['objects', '사물'], ['place', '장소·배경'],
];
const PERSON_LABEL = { girls: '여', boys: '남', mixed: '남녀', other: '그 외' };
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

  /** 지금 화면 값 - 저장 · 미리보기가 같은 것을 보낸다. */
  function collect() {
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
      vibration_count: Math.max(1, Math.min(3, parseInt(segValue('count', '2'), 10) || 2)),
      vibration_strength: numberValue('dawVibStrength', DANBOORU_WEIGHT_DEFAULTS.vibration_strength),
      vibration_chance: numberValue('dawVibChance', DANBOORU_WEIGHT_DEFAULTS.vibration_chance),
      vibration_pools: pools,
      vibration_prefer_weak: !!byId('dawVibWeak')?.checked,
      step: Number(segValue('step', '0')) || 0,
      group_equal: !!byId('dawGroup')?.checked,
    };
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
      <section class="daw-sec">
        <div class="daw-head"><span>강도</span><span class="daw-val" id="dawMagText"></span></div>
        <input type="range" class="daw-range" id="modDanMagnitude" min="1" max="10" step="1" value="${esc(mag)}">
        <div class="daw-row">
          <span class="daw-key">상황 반영</span>
          ${seg('context', CONTEXT_OPTIONS, s.context_mode)}
          <span class="daw-hint" id="dawCtxNow"></span>
        </div>
      </section>
      <section class="daw-sec" id="dawVibSec">
        <label class="daw-head daw-toggle"><span><input type="checkbox" id="dawVibOn"${s.vibration_on ? ' checked' : ''}> Vibration</span>
          <span class="daw-hint">생성마다 몇 개를 튀게</span></label>
        <div class="daw-body">
          <div class="daw-row">
            <span class="daw-key">개수</span>${seg('count', [[1, '1'], [2, '2'], [3, '3']], s.vibration_count)}
            <span class="daw-key daw-key-gap">세기</span>
            <input type="range" class="daw-range" id="dawVibStrength" min="1.3" max="2" step="0.05" value="${esc(s.vibration_strength)}">
            <span class="daw-val" id="dawVibStrengthText"></span>
          </div>
          <div class="daw-row">
            <span class="daw-key">확률</span>
            <input type="range" class="daw-range" id="dawVibChance" min="0" max="100" step="10" value="${esc(s.vibration_chance)}">
            <span class="daw-val" id="dawVibChanceText"></span>
          </div>
          <div class="daw-row daw-wrap">
            <span class="daw-key">대상</span>
            ${POOL_OPTIONS.map(([key, label]) => `<button type="button" class="daw-chip${pools.has(key) ? ' is-on' : ''}"
              data-daw-pool="${key}" aria-pressed="${pools.has(key)}">${label}</button>`).join('')}
          </div>
          <label class="daw-check"><input type="checkbox" id="dawVibWeak"${s.vibration_prefer_weak ? ' checked' : ''}>
            평소 약하게 나오는 태그를 먼저 고름</label>
        </div>
      </section>
      <section class="daw-sec">
        <div class="daw-head"><span>단위로 묶기</span><span class="daw-hint">Vibration 뒤에 적용</span></div>
        <div class="daw-row daw-wrap">
          ${seg('step', STEP_OPTIONS, s.step)}
          <label class="daw-check"><input type="checkbox" id="dawGroup"${s.group_equal ? ' checked' : ''}> 같은 값이 이웃하면 한 괄호로</label>
        </div>
      </section>
      <section class="daw-sec">
        <div class="daw-head"><span>미리보기 <span class="daw-hint">지금 프롬프트</span></span>
          <button type="button" class="daw-btn" id="dawRoll" data-naia-guide="Vibration 을 다시 굴립니다(저장 안 함)">다시 굴리기</button></div>
        <div class="daw-tokens" id="dawTokens"></div>
        <div class="daw-out" id="dawOut"></div>
        <div class="daw-hint" id="dawCov"></div>
      </section>
      <details class="daw-adv"${advOpen ? ' open' : ''}>
        <summary>고급 - 직접 곡선 · 반영 세기 · 등급 고정 · 반전</summary>
        <label class="daw-check"><input type="checkbox" id="modDanOverrideOn"${s.override_on ? ' checked' : ''}> 직접 곡선(강도 단계 대신)</label>
        <div class="daw-grid3">
          <label><span>Scale</span><input class="mod-input" id="modDanOverrideScale" type="number" min="0" max="5" step="0.05" value="${esc(s.override_scale ?? 0.35)}"></label>
          <label><span>Min</span><input class="mod-input" id="modDanOverrideMin" type="number" min="0" max="5" step="0.05" value="${esc(s.override_min ?? 0.8)}"></label>
          <label><span>Max</span><input class="mod-input" id="modDanOverrideMax" type="number" min="0" max="10" step="0.05" value="${esc(s.override_max ?? 1.35)}"></label>
        </div>
        <div class="daw-row">
          <span class="daw-key">반영 세기</span>
          <input type="range" class="daw-range" id="modDanBlend" min="0" max="1" step="0.05" value="${esc(blend)}">
          <span class="daw-val" id="dawBlendText"></span>
        </div>
        <div class="daw-row">
          <label class="daw-check"><input type="checkbox" id="modDanRatingOverrideOn"${s.rating_override_on ? ' checked' : ''}> 등급 고정</label>
          <select class="mod-select" id="modDanRatingOverride">${ratingOpt('g', 'General')}${ratingOpt('s', 'Sensitive')}${ratingOpt('q', 'Questionable')}${ratingOpt('e', 'Explicit')}</select>
        </div>
        <label class="daw-check"><input type="checkbox" id="modDanInvertWeight"${s.invert_weight ? ' checked' : ''}> 반전(흔한 태그를 강조)</label>
      </details>
      <div class="pe-aux-foot">
        <button type="button" class="pe-aux-save" onclick="savePromptEngineeringDanbooruSettings()">저장</button>
      </div>
    </div>`;
  }

  function syncLabels() {
    const state = collect();
    const preset = DANBOORU_MAGNITUDE_TABLE[state.magnitude] || DANBOORU_MAGNITUDE_TABLE[3];
    const min = state.override_on ? state.override_min : preset.min_weight;
    const max = state.override_on ? state.override_max : preset.max_weight;
    const set = (id, text) => { const el = byId(id); if (el) el.textContent = text; };
    set('dawMagText', `${state.magnitude} · ${state.override_on ? '직접 곡선' : preset.label} · ${min.toFixed(2)} ~ ${max.toFixed(2)}`);
    set('dawVibStrengthText', state.vibration_strength.toFixed(2));
    set('dawVibChanceText', `${Math.round(state.vibration_chance)}%`);
    set('dawBlendText', state.rating_blend.toFixed(2));
    root?.querySelector('#dawVibSec')?.classList.toggle('is-off', !state.vibration_on);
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
      const tip = reason === 'missing' ? '색인 밖 - 가중치를 못 붙임'
        : reason === 'quality' ? '품질 · 등급 토큰 - 손대지 않음'
          : reason === 'person' ? '인원 태그 - 손대지 않음'
            : reason === 'artist' ? '작가 태그 - 손대지 않음'
              : reason === 'user' ? '직접 붙인 가중치 - 그대로' : spike ? 'Vibration 으로 튐' : '';
      return `<span class="daw-tok ${cls}"${tip ? ` title="${esc(tip)}"` : ''}>${esc(row.tag)}${shown ? ` <b>${weight.toFixed(2)}</b>` : ''}</span>`;
    }).join('');
    out.textContent = data?.output || '';
    const c = data?.coverage || {};
    const parts = [`반영 ${Number(c.weighted || 0)}`];
    if (c.unchanged) parts.push(`그대로 ${Number(c.unchanged)}`);
    if (c.user) parts.push(`직접 ${Number(c.user)}`);
    if (c.missing) parts.push(`색인 밖 ${Number(c.missing)}: ${(c.missing_tags || []).slice(0, 6).join(', ')}`);
    const vib = Array.isArray(report.vibration) ? report.vibration : [];
    if (collect().vibration_on) parts.push(vib.length ? `이번에 튐: ${vib.map(v => v.tag).join(', ')}` : '이번에는 안 튐');
    if (data?.table?.source === 'legacy_json') parts.push('옛 표 사용 중(인원 반영 없음)');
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

  function onChange() {
    syncLabels();
    schedulePreview();
  }

  /** 창 몸통을 그리고 묶는다(promptEngineeringPopupRenderers.renderDanbooru 가 부른다). */
  function render(body, settings = {}) {
    if (!body) return;
    body.innerHTML = markup(settings || {});
    root = body.querySelector('.daw');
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
    schedulePreview(0);
  }

  // 옛 이름(app.js 의 bindDanbooruFeedback · syncDanbooruFeedback) - 지금 창에서는 라벨 · 미리보기 갱신이다.
  function sync() { if (root?.isConnected) onChange(); }
  function bind() { if (root?.isConnected) onChange(); }
  function getPreviewState() { return root?.isConnected ? collect() : {}; }
  function renderVisualFeedback() { return ''; }

  return { render, collect, refreshPreview, sync, bind, getPreviewState, renderVisualFeedback };
}
