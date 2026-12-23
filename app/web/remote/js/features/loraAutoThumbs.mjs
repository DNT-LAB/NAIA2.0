// 외부 ComfyUI LoRA 창의 '썸네일 만들기' 칸(사용자 승인 목업 2026-12-23). 그리는 일은 서버가 한다(core/comfyui_lora_auto_thumbs.py) -
// 창을 닫거나 화면을 새로 고쳐도 이어지고, 다시 열면 진행을 물어 보여 준다. 누르지 않으면 아무것도 그리지 않는다.
//   GET /auto-thumbs · POST /auto-thumbs/start {names, prompt, strength, width, height, seed, use_trigger, overwrite} · POST /auto-thumbs/stop {id}

const STORE_KEY = 'naia.comfyuiLora.autoThumbs';
const POLL_MS = 1200;
const SIZES = ['832x832', '832x1216', '1024x1024'];
const DEFAULTS = { prompt: '1girl, solo, upper body, looking at viewer, simple background', strength: '0.8', size: SIZES[0], seed: '12345', trigger: true };

export const AUTO_THUMB_STYLE = `
.anima-lora-popup .alr-auto { flex: none; display: flex; flex-direction: column; gap: 6px; margin: 0 8px 8px; padding: 8px;
  border: 1px solid var(--border-glow); border-radius: 8px; background: var(--bg-card); font-size: 10.5px; color: var(--text-dim); }
.anima-lora-popup .alr-auto[hidden] { display: none; }
.anima-lora-popup .alr-auto label { display: inline-flex; align-items: center; gap: 5px; }
.anima-lora-popup .alr-auto input[type=checkbox] { margin: 0; accent-color: var(--accent); }
.anima-lora-popup .ala-prompt { flex: 1; min-width: 160px; }
.anima-lora-popup .ala-num { width: 74px; }
.anima-lora-popup .ala-acts > .alg-gap { flex: 1 1 0; }
.anima-lora-popup .ala-note { flex-basis: 100%; }
.anima-lora-popup .ala-status { line-height: 1.5; }
.anima-lora-popup .ala-status:empty { display: none; }
`;

// host: {document, win, esc, call, pick, titleOf(name), wordsOf(item), targets() -> 지금 보이는 카드 [{name, hasThumb}],
//        picked() -> 고른 카드, onThumbs({이름: thumb}), paintButton(글)}
export function createAutoThumbs(host) {
  const { win, esc, call } = host;
  let form = { ...DEFAULTS };
  let open = false;
  let job = null;            // 서버가 준 진행
  let error = '';
  let asking = null;         // 이미 있는 썸네일을 다시 만들지 묻는 중 - {names, have}
  let timer = 0;
  let starting = false;
  try { form = { ...DEFAULTS, ...JSON.parse(win.localStorage?.getItem(STORE_KEY) || '{}') }; } catch (_) { /* 기본값으로 */ }
  if (!SIZES.includes(form.size)) form.size = DEFAULTS.size;

  // 다른 모델용 LoRA 는 ANIMA 로 그려도 그 LoRA 의 그림이 안 나온다 - 묶어서 만들 때는 뺀다
  const missingOf = list => list.filter(row => !row.hasThumb && !row.other);
  const running = () => job?.running === true;

  function buttonText() {
    return running() ? `썸네일 ${job.done} / ${job.total}` : '썸네일 만들기';
  }

  function statusHtml() {
    if (error) return `<span class="alr-error">${esc(error)}</span>`;
    if (asking) return `이미 있는 썸네일 ${asking.have}개도 새 그림으로 바꿉니다.
        <button type="button" class="alr-link" data-lora-auto="confirm">${asking.names.length}개 만들기</button>
        <button type="button" class="alr-mini" data-lora-auto="cancel">취소</button>`;
    if (running()) return `${job.done} / ${job.total} · ${job.waiting ? '진행 중인 생성이 끝나기를 기다립니다' : esc(host.titleOf(job.current))}`;
    if (!job) return '';
    const parts = [job.message, `${Object.keys(job.thumbs).length}개를 만들었습니다.`,
      job.skipped.length ? `${job.skipped.length}개는 그사이 썸네일이 바뀌어 건너뛰었습니다.` : '',
      job.others?.length ? `${job.others.length}개는 다른 모델용으로 보여 건너뛰었습니다.` : ''].filter(Boolean).map(esc);
    const failed = job.failed.length ? `<div class="alr-error" title="${esc(job.failed.map(f => `${f.name}: ${f.message}`).join('\n'))}">${
      job.failed.length}개 실패: ${esc(job.failed.map(f => host.titleOf(f.name)).join(', '))} - ${esc(job.failed[0].message)}</div>` : '';
    return parts.join(' ') + failed;
  }

  function actionsHtml() {
    // 여는 단추는 창 맨 위에 있다 - 접는 단추는 이 칸 안에도 둔다(사용자 지시 2026-12-23)
    const fold = '<span class="alg-gap"></span><button type="button" class="tagsearch-act" data-lora-auto="fold" title="이 칸을 접습니다. 만드는 중이면 이어서 그립니다">접기 ▾</button>';
    if (running()) return `<button type="button" class="tagsearch-act" data-lora-auto="stop">중지</button>${fold}`;
    const list = host.targets();
    const missing = missingOf(list).length;
    const others = list.filter(row => row.other && !row.hasThumb).length;
    return `<button type="button" class="tagsearch-act" data-lora-auto="missing"${missing && !starting ? '' : ' disabled'}>썸네일 없는 것 ${missing}개</button>
      <button type="button" class="tagsearch-act" data-lora-auto="all"${list.length && !starting ? '' : ' disabled'}>지금 보이는 것 ${list.length}개 모두</button>${fold}${
        others ? `<span class="ala-note">다른 모델용으로 보이는 ${others}개는 '없는 것' 에서 뺍니다.</span>` : ''}`;
  }

  function sentHtml() {
    const item = host.picked();
    const words = form.trigger && item ? host.wordsOf(item) : [];
    return `<span>보낼 글</span>${words.map(word => `<span class="alr-chip">${esc(word)}</span>`).join('')}<span class="alg-file">${esc(form.prompt)}</span>`;
  }

  // 입력칸은 열 때 한 번만 만든다 - 진행이 바뀔 때마다 다시 만들면 치던 글이 사라진다
  function paint(rebuild = false) {
    // 묻는 사이 분류 · 찾기로 보이는 카드가 바뀌었다 - 옛 목록을 그대로 바꾸면 엉뚱한 것이 바뀐다
    if (asking && asking.names.join('\n') !== host.targets().map(row => row.name).join('\n')) asking = null;
    host.paintButton(buttonText());
    const el = host.pick('.alr-auto');
    if (!el) return;
    el.hidden = !open;
    if (!open) return;
    if (rebuild || !el.innerHTML) {
      el.innerHTML = `<div class="alg-line"><label class="ala-prompt">그림 내용 <input class="alg-in ala-prompt" data-lora-autof="prompt" value="${esc(form.prompt)}"
            maxlength="2000" spellcheck="false" autocomplete="off"></label></div>
        <div class="alg-line"><label>강도 <input class="alg-in ala-num" data-lora-autof="strength" type="number" min="-2" max="2" step="0.05" value="${esc(form.strength)}"></label>
          <label>크기 <select class="rvw-sel" data-lora-autof="size">${SIZES.map(size => `<option value="${size}"${size === form.size ? ' selected' : ''}>${size.replace('x', ' x ')}</option>`).join('')}</select></label>
          <label>시드 <input class="alg-in ala-num" data-lora-autof="seed" type="number" min="0" step="1" value="${esc(form.seed)}"></label>
          <label><input type="checkbox" data-lora-autof="trigger"${form.trigger ? ' checked' : ''}> 트리거 워드를 맨 앞에 넣습니다</label></div>
        <div class="alg-line ala-sent"></div>
        <div class="alg-line ala-acts"></div>
        <div class="ala-status" aria-live="polite"></div>
        <div>지금 고른 모델 · 샘플러 · 스텝 · CFG · 네거티브로 그립니다. 그림은 ComfyUI 서버의 output 에도 NAIA_thumb 이름으로 남습니다.</div>`;
    }
    const set = (cls, html) => { const part = el.querySelector?.(cls); if (part && part.innerHTML !== html) part.innerHTML = html; };
    set('.ala-sent', sentHtml());
    set('.ala-acts', actionsHtml());
    set('.ala-status', statusHtml());
  }

  function take(next, mine = false) {
    // 새로 끝난 것만 한 번 붙인다 - 그 뒤 사람이 바꾸거나 지운 그림을 옛 진행이 되돌리지 않는다
    const fresh = next ? Object.entries(next.thumbs).filter(([name]) => !(next.id === job?.id ? job.thumbs : mine ? {} : next.thumbs)[name]) : [];
    job = next;
    if (fresh.length) host.onThumbs(Object.fromEntries(fresh));
    win.clearTimeout?.(timer);
    if (running()) timer = win.setTimeout?.(poll, POLL_MS);
    paint();
  }

  // 진행을 묻는다 - 창을 열 때 한 번, 도는 동안만 이어서
  async function poll() {
    try {
      take((await call('GET', '/auto-thumbs')).job || null);
    } catch (_) {
      if (running()) timer = win.setTimeout?.(poll, POLL_MS * 4);      // 잠깐 끊겼다 - 서버의 작업은 그대로 돈다
    }
  }

  async function start(names, overwrite, skipOther = false) {
    if (!names.length || running() || starting) return;
    const [width, height] = form.size.split('x').map(Number);
    asking = null;
    error = '';
    starting = true;
    paint();
    try {
      const data = await call('POST', '/auto-thumbs/start', { names, overwrite, skip_other: skipOther, width, height, prompt: form.prompt,
        strength: Number(form.strength), seed: Number(form.seed), use_trigger: form.trigger });
      starting = false;
      take(data.job, true);
    } catch (err) {
      starting = false;
      error = err.message;
      paint();
    }
  }

  // 고른 카드 하나 - 있던 것은 [다시 만들기] 를 눌렀을 때만 바꾼다
  function one(item) {
    if (!open) toggle();
    if (running()) { error = ''; paint(); return; }
    start([item.name], host.hasThumb(item));
  }

  function toggle() {
    open = !open;
    asking = null;
    error = '';
    paint(true);
  }

  async function act(which) {
    const list = host.targets();
    if (which === 'pane' || which === 'fold') toggle();
    else if (which === 'missing') start(missingOf(list).map(row => row.name), false, true);
    else if (which === 'all') {
      const have = list.filter(row => row.hasThumb).length;
      if (!have) { start(list.map(row => row.name), false); return; }
      asking = { names: list.map(row => row.name), have };
      error = '';
      paint();
    } else if (which === 'confirm' && asking) start(asking.names, true);
    else if (which === 'cancel') { asking = null; paint(); }
    else if (which === 'stop' && running()) {
      try { take((await call('POST', '/auto-thumbs/stop', { id: job.id })).job); } catch (err) { error = err.message; paint(); }
    }
  }

  function onClick(event) {
    const which = event.target.closest?.('[data-lora-auto]')?.getAttribute('data-lora-auto');
    if (!which) return false;
    act(which);
    return true;
  }

  function onInput(event) {
    const field = event.target.closest?.('[data-lora-autof]');
    if (!field) return false;
    const key = field.getAttribute('data-lora-autof');
    form[key] = key === 'trigger' ? field.checked : field.value;
    try { win.localStorage?.setItem(STORE_KEY, JSON.stringify(form)); } catch (_) { /* 이번 화면에서만 */ }
    paint();
    return true;
  }

  return { onClick, onInput, onChange: onInput, one, poll, paint, running };
}
