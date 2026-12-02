/* Manage Preset 2단 - 오른쪽 썸네일 그리드 + 왼쪽 선택 프리셋 내용 · 썸네일 일괄 생성 · HTML 리포트(사용자 지시 2026-12-01).
 *
 * - 옛 '저장된 프롬프트 미리보기'(검색 칸 + 목록 상자)를 오른쪽 2단 썸네일 그리드로 옮겼다. 카드를 누르면 왼쪽에 그 프리셋의
 *   저장된 글(Prefix · Postfix · Main · Negative · Auto-Hide)과 복사 단추, [선택 프리셋 적용].
 * - 일괄 생성(NAI 전용 - 사용자 결정): 메인 프롬프트 + 캐릭터 프롬프트로 프리셋마다 한 장. [미생성만] / [전체] 는 **그리드가
 *   지금 보여 주는 프리셋**(검색 · 필터)에 건다. 한 장씩 차례로 보낸다 - 결과(…_batch_thumb_updated)나 오류
 *   (preset_bench_generation_error)를 받으면 다음 장. 큐 패널에서 지운 장은 QUEUE_GONE_MS 뒤 '취소' 로 접고 넘어간다.
 * - 결과는 프리셋 썸네일과 따로 보관한다(사용자 결정) - 카드는 일괄 결과가 있으면 그것, 없으면 프리셋 썸네일. 둘 다 없을 때만
 *   '미생성'(필터 · [미생성만] 도 같은 잣대 - 12-02 사용자 지적). [이 결과를 프리셋 썸네일로] 를 눌렀을 때만 옮긴다.
 * - 진행 상태는 이 모듈(창 바깥)에 있다 - 창을 닫았다 열어도 이어서 보인다. 서버 push 재렌더는 카드 하나만 고친다.
 * - CSS 는 이 모듈이 싣는다(style.css 는 바이트로만 고치는 파일이라 건드리지 않는다). ⚠️ CSS 템플릿 안에 백틱 금지.
 */

const STYLE_ID = 'pm-gallery-style';
const CSS = `
.pe-popup-body.pm-split { overflow: hidden; padding: 0; container-type: inline-size; }
.pm-layout { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); flex: 1 1 auto; min-height: 0; }
.pm-left, .pm-right { min-height: 0; overflow-y: auto; padding: 12px 14px; display: flex; flex-direction: column; gap: 8px; }
.pm-left { border-right: 1px solid var(--border-dim); }
@container (max-width: 640px) {
  .pm-layout { grid-template-columns: minmax(0, 1fr); overflow-y: auto; }
  .pm-left, .pm-right { overflow: visible; }
  .pm-left { border-right: 0; border-bottom: 1px solid var(--border-dim); }
}
.pm-sep { border-top: 1px solid var(--border-dim); margin: 2px 0; }
.pm-head { display: flex; align-items: center; justify-content: space-between; gap: 8px; min-width: 0; }
.pm-head > .mod-section-label { margin: 0; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.pm-src { font-size: 11px; color: var(--text-dim); }
.pm-filters { display: flex; gap: 5px; flex-wrap: wrap; }
.pm-filters .is-on { border-color: var(--accent); color: var(--text-primary); background: rgba(88,76,170,0.35); }
.pm-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 8px; align-content: start; }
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
.pm-batch textarea { width: 100%; resize: vertical; min-height: 46px; }
.pm-batch .mod-inline-row { flex-wrap: wrap; }
.pm-progress { font-size: 11px; color: var(--text-muted); min-height: 15px; }
.pm-progress.is-err { color: #f0997b; }
`;

const QUEUE_GONE_MS = 8000;
const SIZES = ['960 x 1088', '1024 x 1024', '896 x 1152', '832 x 1216', '768 x 1344', '1088 x 960', '1152 x 896', '1216 x 832'];
const INPUT_KEY = 'naia.presetManage.batch.v1';
const FIELD_LABELS = {prefix: 'Prefix', postfix: 'Postfix', main: 'Main', negative: 'Negative', auto_hide: 'Auto-Hide'};

export function createPresetManageGallery({
  document = globalThis.document,
  window = globalThis.window,
  escHtml,
  applyPromptPreset = () => {},
  showToast = () => {},
} = {}) {
  const esc = escHtml || (value => String(value == null ? '' : value)
    .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;'));
  const st = {
    root: null, mode: '', names: [], current: '', thumbs: new Map(), results: {}, resultsMode: '', batchable: null,
    selected: '', query: '', filter: 'all', detailSeq: 0, detailReady: false,
  };
  // 일괄 실행 - 창을 닫아도 남는다.
  let run = null;   // {mode, order:[name], status:{name: waiting|running|done|error|cancelled}, msg:{}, cur, reqId, queueId, goneAt, stopping}
  let goneTimer = 0;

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
    try {
      const response = await window.fetch(`/api/prompt-engineering/preset-batch-thumbs?mode=${encodeURIComponent(mode)}`, {cache: 'no-store'});
      const data = await response.json();
      if (st.mode !== mode) return;
      st.results = data && data.items && typeof data.items === 'object' ? data.items : {};
      st.batchable = Array.isArray(data?.presets) ? new Set(data.presets.map(String)) : null;
      st.resultsMode = mode;
      if (mounted()) { renderGrid(); renderDetailHead(); renderBatch(); }
    } catch (_) { /* 결과 목록을 못 받아도 프리셋 썸네일로 그린다 */ }
  }

  // ---------------------------------------------------------------- 그리드
  // 일괄 생성 대상 - 파일이 있는 프리셋만(목록을 아직 못 받았으면 다 넣고 서버가 거른다).
  const canBatch = name => !st.batchable || st.batchable.has(name);
  // 그림이 있으면 '생성됨' - 일괄 결과든 원래 프리셋 썸네일이든(사용자 지적 12-02: 썸네일 있는 프리셋이 미생성으로 떴다).
  const hasImage = name => Boolean(st.results[name] || st.thumbs.get(name));
  function shown() {
    const needle = st.query.toLocaleLowerCase();
    return st.names.filter(name => (!needle || name.toLocaleLowerCase().includes(needle))
      && (st.filter !== 'missing' || (!hasImage(name) && canBatch(name))));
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
    else pic = '<div class="pm-th pm-none">미생성</div>';
    const badges = [];
    if (name === st.current) badges.push('<span class="pm-badge cur">현재</span>');
    if (status === 'running') badges.push('<span class="pm-badge run">생성 중</span>');
    else if (status === 'waiting') badges.push('<span class="pm-badge">대기</span>');
    else if (status === 'error') badges.push(`<span class="pm-badge err" title="${esc(run?.msg?.[name] || '')}">실패</span>`);
    else if (status === 'cancelled') badges.push('<span class="pm-badge">취소</span>');
    else if (isNai() && !hasImage(name) && canBatch(name)) badges.push('<span class="pm-badge miss">미생성</span>');
    return `<button type="button" class="pm-card${name === st.selected ? ' is-sel' : ''}" data-pm-card="${esc(name)}" title="${esc(name)}">${pic}<div class="pm-name"><span>${esc(name)}</span>${badges.join('')}</div></button>`;
  }
  function renderGrid() {
    const grid = q('[data-pm-grid]');
    if (!grid) return;
    const list = shown();
    const missing = st.names.filter(name => !hasImage(name) && canBatch(name)).length;
    const allBtn = q('[data-pm-filter="all"]');
    const missBtn = q('[data-pm-filter="missing"]');
    if (allBtn) { allBtn.textContent = `전체 ${st.names.length}`; allBtn.classList.toggle('is-on', st.filter === 'all'); }
    if (missBtn) {
      missBtn.textContent = `미생성 ${missing}`;
      missBtn.classList.toggle('is-on', st.filter === 'missing');
      missBtn.hidden = !isNai();
    }
    grid.innerHTML = list.length ? list.map(cardHtml).join('') : '<div class="pm-empty" style="grid-column: 1 / -1">검색 결과가 없습니다.</div>';
  }
  function renderCard(name) {
    const old = st.root ? [...st.root.querySelectorAll('[data-pm-card]')].find(el => el.dataset.pmCard === name) : null;
    if (!old) return;
    const holder = document.createElement('div');
    holder.innerHTML = cardHtml(name);
    old.replaceWith(holder.firstElementChild);
  }

  // ---------------------------------------------------------------- 왼쪽: 고른 프리셋
  function renderDetailHead() {
    const head = q('[data-pm-detail-name]');
    if (!head) return;
    head.textContent = st.selected ? `선택: ${st.selected}` : '선택한 프리셋 없음';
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
  async function loadDetail() {
    const seq = ++st.detailSeq;
    const name = st.selected;
    const mode = st.mode;
    const fields = q('[data-pm-fields]');
    const status = q('[data-pm-status]');
    st.detailReady = false;
    renderDetailHead();
    if (!fields) return;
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
        const section = document.createElement('div');
        section.className = 'pe-preset-detail-field';
        section.innerHTML = `<div class="pe-preset-detail-label"><span>${label} <small>${value == null ? '저장된 값 없음' : text ? '' : '비어 있음'}</small></span><button type="button" class="mod-btn-secondary mod-btn-compact" ${text ? '' : 'disabled'}>${label} 복사</button></div><textarea class="mod-textarea" aria-label="${label} 미리보기" readonly rows="3"></textarea>`;
        const textarea = section.querySelector('textarea');
        textarea.value = text;
        section.querySelector('button').addEventListener('click', () => copyText(text, textarea, `${name} · ${label}`));
        fields.appendChild(section);
      }
      if (status) status.textContent = `${name} · 저장된 내용 (편집 중인 값은 저장 후 다시 누르기)`;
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

  // ---------------------------------------------------------------- 왼쪽: 일괄 생성
  const running = () => Boolean(run && !run.finished);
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
    const box = q('[data-pm-batch]');
    if (!box) return;
    box.hidden = false;
    const nai = isNai();
    q('[data-pm-batch-body]').hidden = !nai;
    q('[data-pm-batch-off]').hidden = nai;
    const list = shown();
    const targets = list.filter(canBatch);
    const missing = targets.filter(name => !hasImage(name)).length;
    const busy = running() && run.mode === st.mode;
    const otherBusy = running() && run.mode !== st.mode;
    const missingBtn = q('[data-pm-run="missing"]');
    const allBtn = q('[data-pm-run="all"]');
    missingBtn.textContent = `미생성만 (${missing})`;
    allBtn.textContent = `전체 (${targets.length})`;
    missingBtn.disabled = busy || otherBusy || !missing;
    allBtn.disabled = busy || otherBusy || !targets.length;
    q('[data-pm-stop]').disabled = !running() || run.stopping;
    const progress = q('[data-pm-progress]');
    progress.textContent = otherBusy ? `${run.mode} 모드의 일괄 생성이 아직 도는 중입니다` : (run && run.mode === st.mode ? progressText() : '');
    progress.classList.toggle('is-err', Boolean(run && run.finished && run.order.some(name => run.status[name] === 'error')));
  }

  async function startRun(kind) {
    if (running() || !isNai()) return;
    const list = shown().filter(canBatch);
    const order = kind === 'missing' ? list.filter(name => !hasImage(name)) : list;
    if (!order.length) return;
    run = {mode: st.mode, order, status: {}, msg: {}, cur: '', reqId: '', queueId: '', goneAt: 0, stopping: false, finished: false, note: '',
      main: q('[data-pm-main]').value, character: q('[data-pm-char]').value, size: q('[data-pm-size]').value};
    order.forEach(name => { run.status[name] = 'waiting'; });
    renderGrid();
    renderBatch();
    await sendNext();
  }

  async function sendNext() {
    if (!run || run.finished) return;
    const mine = run;
    if (mine.stopping) { finish(); return; }
    const name = mine.order.find(n => mine.status[n] === 'waiting');
    if (!name) { finish(); return; }
    mine.status[name] = 'running';
    mine.cur = name;
    mine.reqId = '';
    mine.queueId = '';
    mine.goneAt = 0;
    paint(name);
    try {
      const data = await postJson('/api/prompt-engineering/preset-batch-thumbs/generate', {
        mode: mine.mode, name, main: mine.main, character: mine.character, size: mine.size,
        request_id: `pbt-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 7)}`,
      });
      if (run !== mine) return;
      mine.reqId = String(data.request_id || '');
      mine.queueId = String(data.queue_request_id || '');
      if (mine.stopping) await removeFromQueue(mine);
    } catch (error) {
      if (run !== mine) return;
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
    if (mounted()) { renderGrid(); renderBatch(); }
  }
  function paint(name) {
    if (!mounted() || st.mode !== run?.mode) return;
    renderCard(name);
    renderBatch();
  }
  async function removeFromQueue(mine) {
    if (!mine.queueId) return;
    try {
      await postJson('/api/queue/action', {action: 'remove', request_id: mine.queueId});
      settle(mine.cur, 'cancelled');
    } catch (_) {
      // 404 = 이미 그리는 중 - 그 장은 끝까지 간다(결과가 오면 채운다).
    }
  }
  async function stopRun() {
    if (!running() || run.stopping) return;
    const mine = run;
    mine.stopping = true;
    mine.order.forEach(name => { if (mine.status[name] === 'waiting') mine.status[name] = 'cancelled'; });
    if (mounted()) renderGrid();
    renderBatch();
    if (mine.cur && mine.queueId) await removeFromQueue(mine);
    if (!mine.cur) finish();
  }

  // ---------------------------------------------------------------- 리포트 · 옮기기
  async function downloadReport() {
    const button = q('[data-pm-report]');
    if (button) button.disabled = true;
    try {
      const response = await window.fetch('/api/prompt-engineering/preset-batch-thumbs/report', {
        method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({mode: st.mode, names: shown()}),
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
      if (button) button.disabled = false;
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
    const saved = readInputs();
    const size = SIZES.includes(saved.size) ? saved.size : SIZES[0];
    return `
      <div class="pm-sep"></div>
      <div class="pm-batch" data-pm-batch>
        <div class="mod-section-label">썸네일 일괄 생성 · HTML 리포트</div>
        <div data-pm-batch-body>
          <p class="pe-preset-hint" title="Prefix + 메인 + Postfix · 프리셋의 네거티브 · 모델 설정으로 한 장씩 차례로 그립니다. 스텝은 28 까지(무료 범위). 결과는 프리셋 썸네일과 따로 보관합니다.">오른쪽에 보이는 프리셋을 한 장씩 그립니다 · 스텝 28 상한</p>
          <label class="mod-field"><span class="mod-field-label">메인 프롬프트</span>
            <textarea class="mod-textarea" rows="2" data-pm-main spellcheck="false" placeholder="1girl, solo, upper body, looking at viewer">${esc(saved.main || '')}</textarea></label>
          <label class="mod-field"><span class="mod-field-label">캐릭터 프롬프트 (NAI · 비우면 캐릭터 없이)</span>
            <textarea class="mod-textarea" rows="2" data-pm-char spellcheck="false" placeholder="girl, long hair, school uniform">${esc(saved.character || '')}</textarea></label>
          <div class="mod-inline-row">
            <select class="mod-select" data-pm-size aria-label="해상도" style="width:auto">${SIZES.map(s => `<option value="${s}"${s === size ? ' selected' : ''}>${s}</option>`).join('')}</select>
            <button type="button" class="mod-btn-secondary" data-pm-run="missing">미생성만</button>
            <button type="button" class="mod-btn-secondary" data-pm-run="all">전체</button>
            <button type="button" class="mod-btn-secondary" data-pm-stop disabled>중지</button>
          </div>
          <div class="pm-progress" data-pm-progress></div>
        </div>
        <p class="pe-preset-hint" data-pm-batch-off hidden>일괄 생성은 NAI 모드에서만 됩니다. 리포트는 이 모드의 프리셋 썸네일로 만듭니다.</p>
        <div class="mod-inline-row"><button type="button" class="mod-btn-secondary" data-pm-report>HTML 리포트 내려받기</button></div>
      </div>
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
      <input class="mod-input" type="search" aria-label="프리셋 검색" placeholder="프리셋 검색" data-pm-q>
      <div class="pm-filters"><button type="button" class="mod-btn-secondary mod-btn-compact" data-pm-filter="all"></button>
        <button type="button" class="mod-btn-secondary mod-btn-compact" data-pm-filter="missing"></button></div>
      <div class="pm-grid" data-pm-grid></div>`;
  }

  function syncState(m) {
    st.current = String(m.preset || '');
    st.thumbs = new Map((m.preset_summaries || []).filter(s => s && s.name).map(s => [String(s.name), String(s.thumbnail_url || '')]));
  }

  /** 처음 그리기 - leftHost 는 위쪽(현재 프리셋 단추들) 아래에 붙일 자리, rightHost 는 오른쪽 칸. */
  function mount(leftHost, rightHost, m, names, previous = null) {
    ensureStyle();
    const modeChanged = st.mode !== String(m.api_mode || '');
    st.mode = String(m.api_mode || '');
    st.names = names.slice();
    syncState(m);
    if (modeChanged) { st.results = {}; st.query = ''; st.filter = 'all'; }
    if (!st.names.includes(st.selected)) st.selected = st.names.includes(st.current) ? st.current : st.names[0] || '';
    if (previous?.query != null && !modeChanged) st.query = previous.query;
    leftHost.innerHTML = leftHtml();
    rightHost.innerHTML = rightHtml();
    st.root = leftHost.closest('.pm-layout') || leftHost;
    const search = q('[data-pm-q]');
    search.value = st.query;
    search.addEventListener('input', () => { st.query = search.value; renderGrid(); renderBatch(); });
    st.root.querySelectorAll('[data-pm-filter]').forEach(btn => btn.addEventListener('click', () => {
      st.filter = btn.dataset.pmFilter; renderGrid(); renderBatch();
    }));
    q('[data-pm-grid]').addEventListener('click', event => {
      const card = event.target.closest('[data-pm-card]');
      if (card) select(card.dataset.pmCard);
    });
    q('[data-pm-grid]').addEventListener('dblclick', event => {
      const card = event.target.closest('[data-pm-card]');
      if (card && st.detailReady && card.dataset.pmCard === st.selected && st.selected !== st.current) applyPromptPreset(st.selected);
    });
    q('[data-pm-apply]').addEventListener('click', () => {
      if (st.detailReady && st.selected && st.selected !== st.current) applyPromptPreset(st.selected);
    });
    q('[data-pm-promote]').addEventListener('click', promote);
    q('[data-pm-main]').addEventListener('input', event => writeInputs({main: event.target.value}));
    q('[data-pm-char]').addEventListener('input', event => writeInputs({character: event.target.value}));
    q('[data-pm-size]').addEventListener('change', event => writeInputs({size: event.target.value}));
    st.root.querySelectorAll('[data-pm-run]').forEach(btn => btn.addEventListener('click', () => startRun(btn.dataset.pmRun)));
    q('[data-pm-stop]').addEventListener('click', stopRun);
    q('[data-pm-report]').addEventListener('click', downloadReport);
    renderGrid();
    renderBatch();
    loadDetail();
    void loadResults();
    return st;
  }

  /** 서버 push(목록 · 모드가 같을 때) - 현재 프리셋 · 프리셋 썸네일만 고친다. 입력 · 스크롤 · 선택은 그대로. */
  function update(m) {
    const prevCurrent = st.current;
    const prevThumbs = st.thumbs;
    syncState(m);
    if (!mounted()) return;
    const changed = new Set([prevCurrent, st.current]);
    for (const [name, url] of st.thumbs) if (prevThumbs.get(name) !== url) changed.add(name);
    changed.forEach(name => name && renderCard(name));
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
    if (name && message?.mode && message.mode === st.mode) {
      st.results = {...st.results, [name]: {url: String(message.url || ''), meta: message.meta || {}}};
    }
    if (mine) settle(name, 'done');
    else if (mounted()) renderCard(name);
    if (mounted()) { renderBatch(); if (name === st.selected) renderDetailHead(); }
  }
  function handleBenchError(message) {
    if (!run || !run.cur || String(message?.requestId || '') !== run.reqId) return false;
    settle(run.cur, 'error', String(message?.message || '실패'));
    return true;
  }
  // 큐 패널에서 지운 장 - 큐(대기 · 도는 장)에서 사라졌는데 결과 · 오류가 안 오면 QUEUE_GONE_MS 뒤 '취소' 로 접고 다음 장.
  function handleQueueState(m) {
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

  return {mount, update, handleBatchThumbUpdated, handleBenchError, handleQueueState, get query() { return st.query; }};
}
