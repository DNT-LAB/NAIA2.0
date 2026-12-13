/** REFERENCE 보관함 - 보관 그림 자르기 창(우클릭 > 이미지 크롭 · 사용자 지시 2026-11-25).
 *
 *  - 떠 있는 창(`createDraggablePanel` · 사용자 규칙). 위 = 비율(자유 · 1:1 · 2:3 · 3:2 · 원본), 가운데 = 원본 그림 위의
 *    자를 영역(끌어서 옮기기 · 모서리/변 끌기 · 영역 밖을 끌면 새 영역), 아래 = 크기 + [닫기] [저장] [새 그림으로 저장].
 *  - [저장](적색) = 원본 자리를 자른 그림으로(서버가 옛 그림을 지운다 · 이 PC 에서만). [새 그림으로 저장] = 사본(`원본_2`).
 *  - 좌표는 **원본 픽셀**로 다룬다 - 썸네일은 640 까지라 원본 그림(`/api/ref-vibe/library/image`)을 그린다.
 *  ⚠️ 끄는 중엔 pointer capture 를 잡는다 - 영역 밖으로 나가도 계속 따라와야 한다.
 */

const RATIOS = [
  {id: 'free', label: '자유'},
  {id: '1:1', label: '1:1', value: 1},
  {id: '2:3', label: '2:3', value: 2 / 3},
  {id: '3:2', label: '3:2', value: 3 / 2},
  {id: 'orig', label: '원본'},
];
const MIN_SIDE = 8;          // 서버 CROP_MIN_SIDE 와 같다
const HANDLES = ['nw', 'n', 'ne', 'e', 'se', 's', 'sw', 'w'];

export function createRefCropWindow({
  document: doc,
  window: win = globalThis.window,
  createDraggablePanel,
  escHtml = value => String(value ?? ''),
  api,                        // (path, {method, body}) => Promise<data> - 실패는 throw
  showToast = () => {},
  confirmDialog = async () => false,
  onSaved = () => {},         // (item, mode) - 보관함을 다시 받는다
}) {
  let panel = null;
  let el = null;
  let item = null;
  let natural = {w: 0, h: 0};
  let box = null;             // {x, y, w, h} 원본 픽셀
  let ratioId = 'free';
  let view = {left: 0, top: 0, scale: 1};
  let drag = null;
  let busy = false;
  let loadSeq = 0;
  let resizeObserver = null;

  function ensurePanel() {
    if (panel) return panel;
    panel = createDraggablePanel({
      document: doc, window: win,
      title: '이미지 크롭',
      variant: 'rcw',
      storageKey: 'ref-crop-window',
      width: 480, height: 580, minWidth: 380, minHeight: 400, maxWidth: 1200,
      resizable: true, collapsible: false,
      initial: {x: 560, y: 110},
      escHtml,
      onClose: () => { drag = null; item = null; loadSeq += 1; el.img.removeAttribute('src'); },
    });
    panel.body.innerHTML = `<div class="rcw">`
      + `<div class="rcw-ratios" data-rcw-ratios>`
      + RATIOS.map(r => `<button type="button" class="rcw-ratio" data-rcw-ratio="${r.id}">${escHtml(r.label)}</button>`).join('')
      + `</div>`
      + `<div class="rcw-stage" data-rcw-stage>`
      + `<img class="rcw-img" data-rcw-img alt="" draggable="false">`
      + `<div class="rcw-box" data-rcw-box hidden>`
      + `<span class="rcw-grid rcw-v1"></span><span class="rcw-grid rcw-v2"></span>`
      + `<span class="rcw-grid rcw-h1"></span><span class="rcw-grid rcw-h2"></span>`
      + HANDLES.map(h => `<span class="rcw-h rcw-h-${h}" data-rcw-h="${h}"></span>`).join('')
      + `</div>`
      + `<div class="rcw-msg" data-rcw-msg></div>`
      + `</div>`
      + `<div class="rcw-foot">`
      + `<span class="rcw-size" data-rcw-size></span>`
      + `<span class="rcw-btns">`
      + `<button type="button" class="rcw-btn" data-rcw-act="close">닫기</button>`
      + `<button type="button" class="rcw-btn is-replace" data-rcw-act="replace" title="원본을 자른 그림으로 바꿉니다 (되돌릴 수 없습니다)">원본 교체</button>`
      + `<button type="button" class="rcw-btn is-new" data-rcw-act="new" title="원본은 두고 자른 그림을 새로 넣습니다">새 그림으로 저장</button>`
      + `</span></div></div>`;
    el = {
      ratios: panel.body.querySelector('[data-rcw-ratios]'),
      stage: panel.body.querySelector('[data-rcw-stage]'),
      img: panel.body.querySelector('[data-rcw-img]'),
      box: panel.body.querySelector('[data-rcw-box]'),
      msg: panel.body.querySelector('[data-rcw-msg]'),
      size: panel.body.querySelector('[data-rcw-size]'),
    };
    el.ratios.addEventListener('click', event => {
      const button = event.target.closest('[data-rcw-ratio]');
      if (button && !busy) setRatio(button.dataset.rcwRatio);
    });
    panel.body.addEventListener('click', event => {
      const button = event.target.closest('[data-rcw-act]');
      if (!button) return;
      const act = button.dataset.rcwAct;
      if (act === 'close') panel.close();
      else save(act);
    });
    el.stage.addEventListener('pointerdown', onPointerDown);
    el.stage.addEventListener('pointermove', onPointerMove);
    el.stage.addEventListener('pointerup', onPointerUp);
    el.stage.addEventListener('pointercancel', onPointerUp);
    el.img.addEventListener('load', onImageLoad);
    el.img.addEventListener('error', () => {
      if (!item) return;
      el.msg.textContent = '그림을 읽지 못했습니다';
    });
    if (typeof win?.ResizeObserver === 'function') {
      resizeObserver = new win.ResizeObserver(() => layout());
      resizeObserver.observe(el.stage);
    }
    paintRatios();
    return panel;
  }

  // ── 열기 ────────────────────────────────────────────────────────────────
  function open(target, name = '') {
    ensurePanel();
    drag = null;
    item = target;
    natural = {w: 0, h: 0};
    box = null;
    busy = false;
    paintBusy();
    panel.setTitle(`이미지 크롭 · ${name || target.display_name || target.file_hash}`);
    el.box.hidden = true;
    el.size.textContent = '';
    el.msg.textContent = '읽는 중…';
    el.img.hidden = true;
    loadSeq += 1;
    el.img.dataset.seq = String(loadSeq);
    el.img.removeAttribute('src');   // 같은 그림을 다시 열어도 load 가 다시 오게
    el.img.src = `/api/ref-vibe/library/image?file_hash=${encodeURIComponent(String(target.file_hash || ''))}`;
    panel.open();
    panel.raise?.();
  }

  function close() { panel?.close(); }
  function isOpen() { return Boolean(panel?.isOpen()); }

  function onImageLoad() {
    if (!item || el.img.dataset.seq !== String(loadSeq)) return;
    natural = {w: el.img.naturalWidth, h: el.img.naturalHeight};
    el.msg.textContent = '';
    el.img.hidden = false;
    box = fitBox(ratioValue());
    layout();
  }

  // ── 비율 ────────────────────────────────────────────────────────────────
  function ratioValue() {
    if (ratioId === 'orig') return natural.w && natural.h ? natural.w / natural.h : null;
    return RATIOS.find(r => r.id === ratioId)?.value || null;
  }

  function paintRatios() {
    el.ratios.querySelectorAll('[data-rcw-ratio]').forEach(button => {
      button.classList.toggle('is-on', button.dataset.rcwRatio === ratioId);
    });
    el.box.classList.toggle('is-locked', ratioId !== 'free');
  }

  function setRatio(id) {
    ratioId = RATIOS.some(r => r.id === id) ? id : 'free';
    paintRatios();
    if (!natural.w) return;
    const ratio = ratioValue();
    // 비율을 고르면 지금 영역의 가운데를 지키며 그 비율로 - 자유로 돌아가면 영역은 그대로.
    if (ratio && box) box = ratioAround(box, ratio);
    else if (!box) box = fitBox(ratio);
    layout();
  }

  /** 그림 안에서 가장 큰, 가운데 놓인 영역(비율이 없으면 전체). */
  function fitBox(ratio) {
    const {w: W, h: H} = natural;
    if (!ratio) return {x: 0, y: 0, w: W, h: H};
    let w = W;
    let h = w / ratio;
    if (h > H) { h = H; w = h * ratio; }
    w = Math.round(w); h = Math.round(h);
    return {x: Math.round((W - w) / 2), y: Math.round((H - h) / 2), w, h};
  }

  function ratioAround(current, ratio) {
    const {w: W, h: H} = natural;
    const cx = current.x + current.w / 2;
    const cy = current.y + current.h / 2;
    const area = current.w * current.h;
    let w = Math.sqrt(area * ratio);
    let h = w / ratio;
    const maxW = Math.min(W, H * ratio);
    if (w > maxW) { w = maxW; h = w / ratio; }
    w = Math.max(MIN_SIDE, Math.round(w)); h = Math.max(MIN_SIDE, Math.round(h));
    const x = Math.round(Math.min(Math.max(0, cx - w / 2), W - w));
    const y = Math.round(Math.min(Math.max(0, cy - h / 2), H - h));
    return {x, y, w, h};
  }

  // ── 그리기 ──────────────────────────────────────────────────────────────
  function layout() {
    if (!el || !natural.w || !box) return;
    const stage = el.stage.getBoundingClientRect();
    if (!(stage.width > 0) || !(stage.height > 0)) return;
    const pad = 8;
    const scale = Math.min((stage.width - pad * 2) / natural.w, (stage.height - pad * 2) / natural.h);
    const w = natural.w * scale;
    const h = natural.h * scale;
    view = {left: (stage.width - w) / 2, top: (stage.height - h) / 2, scale};
    Object.assign(el.img.style, {left: `${view.left}px`, top: `${view.top}px`, width: `${w}px`, height: `${h}px`});
    paintBox();
  }

  function paintBox() {
    if (!box) return;
    const {left, top, scale} = view;
    el.box.hidden = false;
    Object.assign(el.box.style, {
      left: `${left + box.x * scale}px`, top: `${top + box.y * scale}px`,
      width: `${box.w * scale}px`, height: `${box.h * scale}px`,
    });
    el.size.textContent = `${box.w} × ${box.h} px · 원본 ${natural.w} × ${natural.h}`;
  }

  // ── 끌기 ────────────────────────────────────────────────────────────────
  function toImage(event) {
    const stage = el.stage.getBoundingClientRect();
    return {
      x: (event.clientX - stage.left - view.left) / view.scale,
      y: (event.clientY - stage.top - view.top) / view.scale,
    };
  }

  function clampPoint(p) {
    return {x: Math.min(Math.max(0, p.x), natural.w), y: Math.min(Math.max(0, p.y), natural.h)};
  }

  function onPointerDown(event) {
    if (!box || busy || event.button !== 0) return;
    const handle = event.target.closest('[data-rcw-h]')?.dataset.rcwH || '';
    const p = toImage(event);
    if (handle) {
      drag = {kind: 'resize', handle, start: {...box}};
    } else if (event.target.closest('[data-rcw-box]')) {
      drag = {kind: 'move', from: p, start: {...box}};
    } else {
      const at = clampPoint(p);
      drag = {kind: 'resize', handle: 'se', start: {x: at.x, y: at.y, w: 0, h: 0}, prev: {...box}};
    }
    el.stage.setPointerCapture?.(event.pointerId);
    event.preventDefault();
  }

  function onPointerMove(event) {
    if (!drag) return;
    const p = toImage(event);
    if (drag.kind === 'move') {
      const s = drag.start;
      const x = Math.round(Math.min(Math.max(0, s.x + p.x - drag.from.x), natural.w - s.w));
      const y = Math.round(Math.min(Math.max(0, s.y + p.y - drag.from.y), natural.h - s.h));
      box = {...s, x, y};
    } else {
      const next = resizeBox(drag.start, drag.handle, clampPoint(p), ratioValue());
      if (next) box = next;
    }
    paintBox();
  }

  function onPointerUp(event) {
    if (!drag) return;
    el.stage.releasePointerCapture?.(event.pointerId);
    // 빈 곳을 찍기만 했으면(영역이 너무 작다) 앞 영역을 되살린다.
    if (box && (box.w < MIN_SIDE || box.h < MIN_SIDE)) box = drag.prev || {...drag.start};
    drag = null;
    paintBox();
  }

  /** 모서리/변 끌기 - 반대편을 고정한다. 비율이 있으면 모서리만 움직인다(변 손잡이는 숨는다). */
  function resizeBox(start, handle, p, ratio) {
    const {w: W, h: H} = natural;
    const right = start.x + start.w;
    const bottom = start.y + start.h;
    const west = handle.includes('w');
    const east = handle.includes('e');
    const north = handle.includes('n');
    const south = handle.includes('s');
    if (ratio) {
      if (!(west || east) || !(north || south)) return null;
      const ax = west ? right : start.x;
      const ay = north ? bottom : start.y;
      const dirX = p.x >= ax ? 1 : -1;
      const dirY = p.y >= ay ? 1 : -1;
      let w = Math.abs(p.x - ax);
      let h = Math.abs(p.y - ay);
      w = Math.max(w, h * ratio);
      h = w / ratio;
      const maxW = dirX > 0 ? W - ax : ax;
      const maxH = dirY > 0 ? H - ay : ay;
      if (w > maxW) { w = maxW; h = w / ratio; }
      if (h > maxH) { h = maxH; w = h * ratio; }
      w = Math.round(w); h = Math.round(h);
      return {x: Math.round(dirX > 0 ? ax : ax - w), y: Math.round(dirY > 0 ? ay : ay - h), w, h};
    }
    let x1 = start.x; let y1 = start.y; let x2 = right; let y2 = bottom;
    if (west) x1 = p.x;
    if (east) x2 = p.x;
    if (north) y1 = p.y;
    if (south) y2 = p.y;
    const x = Math.round(Math.min(x1, x2));
    const y = Math.round(Math.min(y1, y2));
    return {x, y, w: Math.min(W - x, Math.round(Math.abs(x2 - x1))), h: Math.min(H - y, Math.round(Math.abs(y2 - y1)))};
  }

  // ── 저장 ────────────────────────────────────────────────────────────────
  function paintBusy() {
    panel?.body.querySelectorAll('[data-rcw-act="replace"], [data-rcw-act="new"]').forEach(button => {
      button.disabled = busy;
      button.classList.toggle('is-busy', busy);
    });
  }

  async function save(mode) {
    if (!item || !box || busy) return;
    if (box.w < MIN_SIDE || box.h < MIN_SIDE) {
      showToast(`자를 영역이 너무 작습니다(한 변 ${MIN_SIDE}px 이상)`, 'error');
      return;
    }
    const target = item;
    const seq = loadSeq;
    const area = {x: box.x, y: box.y, width: box.w, height: box.h};
    if (area.width === natural.w && area.height === natural.h) {
      showToast('먼저 자를 영역을 줄여 주세요.', 'info');
      return;
    }
    busy = true;
    paintBusy();
    try {
      if (mode === 'replace') {
        const ok = await confirmDialog('보관함 원본을 자른 그림으로 교체합니다. 되돌릴 수 없습니다. 연결된 모든 모드의 참조 칸에도 자른 그림이 적용됩니다.',
          {title: '원본 교체', okText: '교체'});
        if (!ok || seq !== loadSeq || target !== item) return;
      }
      const data = await api('/api/ref-vibe/library/crop', {method: 'POST', body: {
        kind: 'character_reference', file_hash: target.file_hash, mode,
        box: area,
      }});
      if (data.unchanged) {
        showToast('영역이 그림 전체라 바뀐 것이 없습니다', 'info');
        return;
      }
      if (loadSeq === seq) panel.close();
      await onSaved(data, mode, String(target.file_hash));
    } catch (error) {
      showToast(`자르지 못했습니다: ${error.message || error}`, 'error');
    } finally {
      if (seq === loadSeq) { busy = false; paintBusy(); }
    }
  }

  return {open, close, isOpen, _state: () => ({box: box && {...box}, natural: {...natural}, ratioId, view: {...view}})};
}
