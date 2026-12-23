/** draggablePanel — 화면 위에 떠 있는 창 하나를 만드는 공용 뼈대.
 *
 *  이 저장소의 팝업은 지금까지 전부 **고정 위치**이거나 **누른 단추에 붙는 앵커**였다.
 *  사용자가 원하는 자리에 놓고 그대로 두는 창은 없었다. Remote 컨트롤러가 그것을
 *  요구하므로 여기서 한 번만 만들어 두고 앞으로 다 여기에 얹는다.
 *
 *      ┌─ 머리줄(잡는 곳) ────────── [—] [×] ┐
 *      │                                     │
 *      │            본문(호출자가 채운다)      │
 *      │                                  ◢  │  ← 크기 조절(선택)
 *      └─────────────────────────────────────┘
 *
 *  왜 이렇게 만들었는지 — 전부 실제로 밟은 함정이다:
 *
 *  ⚠️ **`[hidden]` 은 `display:flex` 에 진다.** 이 저장소에서 세 번 밟았다
 *     (`.fs-*`, `.em-tab`, 모듈 팝업). 짝 규칙 `.dragpanel[hidden]{display:none!important}`
 *     이 style.css 에 **같은 커밋으로** 들어가 있어야 한다.
 *  ⚠️ **Pointer Events 한 길로만 간다.** mouse/touch 를 따로 달면 폰에서 두 번 발화하거나
 *     한쪽만 먹는다. `setPointerCapture` 를 쓰면 포인터가 창 밖으로 나가도 끊기지 않는다.
 *  ⚠️ **머리줄에 `touch-action:none`** 이 없으면 폰에서 창을 끄는 대신 페이지가 스크롤된다.
 *  ⚠️ **놓을 때가 아니라 옮기는 내내 clamp 한다.** 화면을 줄이면(창 크기 변경·폰 회전)
 *     밖으로 나간 창은 영영 못 잡는다 - `resize` 에서도 다시 clamp 한다. 조건은
 *     "창 전체가 보인다" 가 아니라 **"머리줄을 잡을 수 있다"** 다(실제 창 관리자와 같다).
 *  ⚠️ **문턱(3px) 없이 드래그를 시작하면** 머리줄의 단추가 눌리지 않는다 - 손가락은
 *     반드시 1~2px 움직인다.
 *  ⚠️ 위치는 **localStorage**(기기별)에 둔다. 서버에 두면 PC 에서 정한 자리가 폰에도
 *     가서 화면 밖에 놓인다. 메모와 달리 위치는 기기의 사정이다.
 */

// 떠 있는 창들의 앞뒤 순서. 마지막이 맨 앞.
const REGISTRY = [];
// DOM 컨테이너(parent)와 별개인 창의 부모. 순환 연결을 막는다.
const PARENTS = new WeakMap();
let zBase = 0;

function zIndexBase(doc) {
  if (zBase) return zBase;
  const raw = doc?.defaultView?.getComputedStyle?.(doc.documentElement)
    ?.getPropertyValue?.('--z-drag-panel');
  const parsed = Number.parseInt(String(raw || '').trim(), 10);
  zBase = Number.isFinite(parsed) && parsed > 0 ? parsed : 10150;
  return zBase;
}

function restack(doc) {
  const base = zIndexBase(doc);
  REGISTRY.forEach((panel, index) => {
    panel.el.style.zIndex = String(base + index);
  });
}

// ── 실행마다 첫 자리 ─────────────────────────────────────────────────────
// 기억해 둔 자리는 다른 크기의 화면·다른 배치에서 정한 것이라 엉뚱한 곳에 뜨곤 했다(사용자 제보
// 2026-09-27). 그래서 **이번 실행에서 처음 여는 창**은 기억을 쓰지 않고 왼쪽 패널과 오른쪽 탭 사이
// (FN | Result 경계), 탭 줄 바로 아래에 연다. 여럿이면 조금씩 비껴 놓는다. 그 뒤로는 이번 실행의
// 자리를 따른다. '이번 실행에 이미 열었다' 는 sessionStorage 에 적는다 - 크기 기억과 같은 수명
// (앱을 다시 켜면 비고, F5 에는 남는다). 오른쪽 영역이 안 보이면(0 크기) 예전처럼 기억을 쓴다.
const SESSION_SEAM = '.viewer-wrapper';
const SESSION_TAB_BAR = '.right-tab-bar';
const SESSION_STEP = 28;
let sessionCascade = 0;

function sessionStartAnchor(doc) {
  const seam = doc.querySelector?.(SESSION_SEAM)?.getBoundingClientRect?.();
  if (!seam || !(seam.width > 0) || !(seam.height > 0)) return null;
  const bar = doc.querySelector?.(SESSION_TAB_BAR)?.getBoundingClientRect?.();
  const top = bar && bar.height > 0 ? bar.bottom : seam.top;
  const step = SESSION_STEP * (sessionCascade % 6);
  sessionCascade += 1;
  return {x: seam.left + 12 + step, y: top + 12 + step};
}

function clamp(value, low, high) {
  if (high < low) return low;
  return value < low ? low : (value > high ? high : value);
}

export function createDraggablePanel({
  document: doc,
  window: win = (typeof window !== 'undefined' ? window : null),
  id = '',
  title = '',
  // 뿌리 요소에 함께 붙는 클래스. 기능별 옷은 여기로 입힌다(`.rctl` 처럼).
  variant = '',
  parent = null,
  parentPanel = null,
  // 위치를 기억할 열쇠. 비우면 기억하지 않는다.
  storageKey = '',
  storage = (typeof localStorage !== 'undefined' ? localStorage : null),
  // ⚠️ **크기는 이번 실행에만** 산다(사용자 지정). 앱을 다시 켜면 새 창이라 이 저장소가
  //    비어 있고 크기가 기본값으로 돌아온다 - 새로고침(F5)에는 남는다.
  //    자리를 기억하는 것과 규칙이 다른 이유: 화면에 안 맞는 크기가 저장되면 손잡이가
  //    닿지 않는 자리로 가서, 고치려면 앱을 최대화해야 했다(사용자 제보).
  sizeStorage = (typeof sessionStorage !== 'undefined' ? sessionStorage : null),
  // 처음 열릴 때의 자리. right/bottom 은 화면 오른쪽/아래에서 잰 값.
  initial = {},
  width = 300,
  // ⚠️ `resizable` 창은 **처음부터 높이가 정해져 있어야 한다.** 안 그러면 내용만큼
  //    자란다 - 썸네일 격자를 넣었더니 창이 2,942px 이 됐다(실측). 화면을 넘는 창은
  //    머리줄만 잡힐 뿐 아래쪽을 영영 못 본다.
  height = 360,
  minWidth = 200,
  minHeight = 96,
  maxWidth = 720,
  resizable = false,
  collapsible = true,
  closable = true,
  // 가장자리에 이만큼 가까우면 딱 붙인다. 0 이면 끄기.
  edgeSnap = 12,
  // 창의 이 만큼은 언제나 화면 안에 남는다(가로).
  keepVisible = 72,
  onOpen = null,
  onClose = null,
  onCollapse = null,
  onMove = null,
  escHtml = value => String(value ?? '')
    .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;'),
} = {}) {
  if (!doc) throw new Error('createDraggablePanel: document 가 필요합니다');
  const view = win || doc.defaultView;

  const el = doc.createElement('div');
  el.className = ['dragpanel', variant].filter(Boolean).join(' ');
  if (id) el.id = id;
  el.hidden = true;
  el.setAttribute('role', 'dialog');
  el.setAttribute('aria-label', title || 'panel');
  el.style.width = `${width}px`;

  el.innerHTML = `
    <div class="dragpanel-head" data-drag-handle tabindex="0"
         role="toolbar" aria-label="${escHtml(title)} 이동">
      <span class="dragpanel-grab" aria-hidden="true"></span>
      <span class="dragpanel-title">${escHtml(title)}</span>
      <!-- 칸에는 data-nodrag 를 걸지 않는다. 걸면 단추 사이 빈칸까지 끌기가
           죽어서 머리줄의 절반이 안 잡힌다(사용자 제보). 안 끌릴 것은
           NO_DRAG 선택자가 요소 단위로 가린다. -->
      <span class="dragpanel-slot"></span>
      <span class="dragpanel-tools" data-nodrag>
        <button type="button" class="dragpanel-btn dragpanel-pin" hidden
            aria-label="부모 창에 고정" aria-pressed="true" title="고정: 부모 창을 따라갑니다">
          <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor"
               stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
            <path d="M9 3h6l-1 6 4 4v2H6v-2l4-4-1-6Z M12 15v6"/>
          </svg>
        </button>
        ${collapsible ? `<button type="button" class="dragpanel-btn dragpanel-collapse"
            aria-label="접기" title="접기">&#8211;</button>` : ''}
        ${closable ? `<button type="button" class="dragpanel-btn dragpanel-x"
            aria-label="닫기" title="닫기">&times;</button>` : ''}
      </span>
    </div>
    <div class="dragpanel-body"></div>
    ${resizable ? '<span class="dragpanel-grip" data-nodrag aria-hidden="true"></span>' : ''}
  `;

  const head = el.querySelector('.dragpanel-head');
  const body = el.querySelector('.dragpanel-body');
  const slot = el.querySelector('.dragpanel-slot');
  const titleEl = el.querySelector('.dragpanel-title');
  const grip = el.querySelector('.dragpanel-grip');
  const collapseBtn = el.querySelector('.dragpanel-collapse');
  const closeBtn = el.querySelector('.dragpanel-x');
  const pinBtn = el.querySelector('.dragpanel-pin');

  (parent || doc.body).appendChild(el);

  const api = {
    el, body, head, slot,
    open, close, toggle, isOpen, setTitle, moveTo, sizeTo, resetGeometry, bringIntoView,
    collapse, expand, isCollapsed, raise, refit, destroy,
    setParentPanel, setPinned, isPinned,
  };
  const entry = {el, api};

  let pos = {x: 0, y: 0};
  let collapsed = false;
  let placed = false;          // 한 번이라도 자리를 정했는가
  // ⚠️ `place()` 는 **자기 안에서 다시 불릴 수 있다**: 기억에서 `collapsed` 를
  //    되살리면 `setCollapsed -> refit -> place` 로 돌아온다. 그때 `placed` 는
  //    아직 false 라 `refit` 이 또 `place` 를 부른다 - 스택이 터진다(실측).
  let placing = false;
  let drag = null;
  let placeRetry = 0;
  let heldHeight = '';   // 접기 전의 세로 크기(펴면 되돌린다)
  // 사용자가 **직접** 크기를 잡았는가. 안 잡았으면 기본값을 따라간다 - 안 그러면
  // 기본값을 고쳐도 한 번이라도 창을 옮긴 사람에게는 영영 안 먹는다(사용자 제보).
  let userSized = false;
  let rafId = 0;
  let pending = null;

  // ── 기억 ────────────────────────────────────────────────────────────
  const memoryKey = storageKey ? `naia.dragpanel.${storageKey}` : '';
  const sizeKey = storageKey ? `naia.dragpanel.size.${storageKey}` : '';
  const seenKey = storageKey ? `naia.dragpanel.seen.${storageKey}` : '';
  let pinned = readSlot(memoryKey, storage)?.pinned !== false;
  let parentEl = null;
  let parentOffset = null;
  let alignOnOpen = false;
  let destroyed = false;

  function readSlot(key, box) {
    if (!key || !box) return null;
    try {
      const parsed = JSON.parse(box.getItem(key) || 'null');
      return (parsed && typeof parsed === 'object') ? parsed : null;
    } catch { return null; }
  }

  /** 자리(오래 간다) + 크기(이번 실행만)를 하나로 합쳐 돌려준다. */
  function readMemory() {
    const where = readSlot(memoryKey, storage);
    const size = readSlot(sizeKey, sizeStorage);
    if (!where && !size) return null;
    return {...(where || {}), ...(size || {})};
  }

  function writeMemory() {
    if (memoryKey && storage) {
      try {
        storage.setItem(memoryKey, JSON.stringify({
          x: Math.round(pos.x), y: Math.round(pos.y),
          collapsed,
          pinned,
        }));
      } catch { /* 사파리 프라이빗 모드 등 - 위치를 못 외우는 것뿐이다 */ }
    }
    if (sizeKey && sizeStorage) {
      try {
        sizeStorage.setItem(sizeKey, JSON.stringify({
          w: Math.round(el.getBoundingClientRect().width) || width,
          h: resizable
            ? (collapsed ? Number.parseInt(heldHeight, 10) || 0
                         : Math.round(el.getBoundingClientRect().height))
            : 0,
          // 이 표가 없으면(옛 기록 포함) 크기는 안 되살린다.
          sized: userSized,
        }));
      } catch { /* noop */ }
    }
    // 프레임마다 저장하지 않고 부모의 이동이 끝날 때 자식 자리도 함께 기억한다.
    el.dispatchEvent(new view.CustomEvent('dragpanel-move-end'));
  }

  function parentPosition() {
    const width = parentEl.getBoundingClientRect().width
      || Number.parseFloat(parentEl.style.width) || 0;
    return {x: Number.parseFloat(parentEl.style.left) || 0,
            y: Number.parseFloat(parentEl.style.top) || 0, w: width};
  }

  // 부모 **오른쪽**에 붙은 자식은 부모의 오른쪽 모서리에 매단다. 왼쪽 모서리에 매달면 부모를
  // 넓힐 때 간격이 줄다 못해 겹친다(Codex UI 감사 2026-09-26: 8px -> -122px).
  function rememberParentOffset() {
    if (!parentEl || !placed) return;
    const anchor = parentPosition();
    const side = pos.x >= anchor.x + anchor.w - 1 ? 'right' : 'left';
    const baseX = side === 'right' ? anchor.x + anchor.w : anchor.x;
    parentOffset = {side, x: pos.x - baseX, y: pos.y - anchor.y};
  }

  function followParent() {
    if (!pinned || !parentEl || !parentOffset || !isOpen()) return;
    const anchor = parentPosition();
    const baseX = parentOffset.side === 'right' ? anchor.x + anchor.w : anchor.x;
    // 경계에 걸려도 원래 간격을 기억해, 부모가 돌아오면 간격도 복구한다.
    moveTo(baseX + parentOffset.x, anchor.y + parentOffset.y,
      {persist: false, fromParent: true});
  }

  /** 가로 크기가 바뀌었다 - 오른쪽에 매달린 자식들이 따라온다. */
  function announceResize() {
    el.dispatchEvent(new view.CustomEvent('dragpanel-resize'));
  }

  function persistFollowing() {
    if (pinned && isOpen()) writeMemory();
  }

  function paintPin() {
    pinBtn.hidden = !parentEl;
    pinBtn.setAttribute('aria-pressed', String(pinned));
    pinBtn.title = pinned ? '고정: 부모 창을 따라갑니다 (클릭하여 해제)'
      : '고정 해제: 독립적으로 이동합니다 (클릭하여 고정)';
  }

  function setPinned(next, {persist = true} = {}) {
    pinned = !!next;
    rememberParentOffset();
    paintPin();
    if (persist) writeMemory();
  }

  function isPinned() { return pinned; }
  function detachParent() { setParentPanel(null); }

  function setParentPanel(next, {align = false} = {}) {
    const nextEl = next?.el || null;
    for (let ancestor = nextEl; ancestor; ancestor = PARENTS.get(ancestor)) {
      if (ancestor === el) throw new Error('draggablePanel: 부모 창을 순환 연결할 수 없습니다');
    }
    if (nextEl === parentEl) return;
    if (parentEl) {
      parentEl.removeEventListener('dragpanel-move', followParent);
      parentEl.removeEventListener('dragpanel-resize', followParent);
      parentEl.removeEventListener('dragpanel-move-end', persistFollowing);
      parentEl.removeEventListener('dragpanel-destroy', detachParent);
    }
    parentEl = nextEl;
    parentOffset = null;
    alignOnOpen = !!parentEl && align;
    PARENTS.delete(el);
    if (parentEl) {
      PARENTS.set(el, parentEl);
      parentEl.addEventListener('dragpanel-move', followParent);
      parentEl.addEventListener('dragpanel-resize', followParent);
      parentEl.addEventListener('dragpanel-move-end', persistFollowing);
      parentEl.addEventListener('dragpanel-destroy', detachParent);
      rememberParentOffset();
    }
    paintPin();
    if (alignOnOpen && isOpen() && placeBesideParent()) alignOnOpen = false;
  }

  // ── 자리 ────────────────────────────────────────────────────────────
  function viewport() {
    return {
      w: view?.innerWidth || doc.documentElement.clientWidth || 0,
      h: view?.innerHeight || doc.documentElement.clientHeight || 0,
    };
  }

  /** 화면 밖으로 못 나가게 — 단, "전부 보이게" 가 아니라 **머리줄을 잡을 수 있게**.
   *  창을 반쯤 가장자리에 걸쳐 두는 것은 사용자의 자유다. */
  function clampPos(x, y) {
    const {w: vw, h: vh} = viewport();
    const rect = el.getBoundingClientRect();
    const w = rect.width || width;
    const headH = head.getBoundingClientRect().height || 34;
    const keep = Math.min(keepVisible, w);
    return {
      x: clamp(x, keep - w, Math.max(keep - w, vw - keep)),
      y: clamp(y, 0, Math.max(0, vh - headH)),
    };
  }

  /** 처음 놓을 때만 - 창이 통째로 들어갈 수 있으면 들어가게 위로 당긴다.
   *  ⚠️ 끄는 중의 clampPos 와 섞지 말 것. 그쪽은 '머리줄만 잡히면 된다' 가 규칙이고
   *     (가장자리에 걸쳐 두는 것은 사용자의 자유), 이쪽은 '처음에는 다 보여야 한다' 다.
   *     안 그러면 아래쪽 단추가 잘린 채 뜬다(실측: 866px 창 + 900px 화면). */
  function fitWholePanel(x, y) {
    const {w: vw, h: vh} = viewport();
    const rect = el.getBoundingClientRect();
    const h = rect.height || minHeight;
    const w = rect.width || width;
    let nx = x;
    let ny = y;
    if (h <= vh - 12 && y + h > vh - 8) ny = Math.max(8, vh - h - 8);
    // ⚠️ 가로도 같이 들여놓는다. 안 하면 `clampPos` 로 흘러가 72px 만 남기고 걸치는데,
    //    그 규칙은 **끄는 중**의 것이다. 좁아진 화면에서 다시 열면 오른쪽이 - 크기
    //    손잡이째 - 화면 밖에 놓인다(실측: 저장 x=1086, 화면 502, 490 창이 x=430).
    if (w <= vw - 12 && x + w > vw - 8) nx = Math.max(8, vw - w - 8);
    return {x: nx, y: ny};
  }

  /** A child's first position follows its current parent, never stale absolute memory. */
  function placeBesideParent() {
    if (!parentEl || parentEl.hidden) return false;
    const {w: vw, h: vh} = viewport();
    if (vw <= 0 || vh <= 0) return false;
    const anchor = parentEl.getBoundingClientRect();
    if (!anchor.width) return false;
    const rect = el.getBoundingClientRect();
    const w = rect.width || width;
    const h = rect.height || minHeight;
    const gap = 8;
    const right = anchor.right + gap;
    const left = anchor.left - w - gap;
    // 같은 부모의 **열린 형제 창**은 피한다 - 안 피하면 새 창이 형제를 머리줄째 덮어
    // 형제를 다시 잡을 길이 없다(Codex UI 감사 2026-09-26: 필터 창 위의 Parquet 창).
    const siblings = REGISTRY
      .filter(other => other.el !== el && !other.el.hidden && PARENTS.get(other.el) === parentEl)
      .map(other => other.el.getBoundingClientRect())
      .filter(r => r.width > 0);
    const hits = (x, y, r) => x < r.right && x + w > r.left && y < r.bottom && y + h > r.top;
    const fits = x => x >= gap && x + w <= vw - gap;
    // 부모 오른쪽 > 왼쪽 > 형제 오른쪽 > 형제 왼쪽. 머리줄 높이는 그대로 맞춘다.
    const candidates = [right, left,
      ...siblings.map(r => r.right + gap), ...siblings.map(r => r.left - w - gap)];
    let x = candidates.find(cx => fits(cx) && !hits(cx, anchor.top, anchor)
      && !siblings.some(r => hits(cx, anchor.top, r)));
    let y = anchor.top;
    if (x === undefined) {
      // 빈 옆자리가 없다(좁은 화면) - 예전처럼 한쪽에 붙이되, 형제의 머리줄을 덮지 않을
      // 만큼 아래로 내린다. 머리줄이 보이면 눌러서 앞으로 부를 수 있다.
      const side = right + w <= vw - gap ? right : left >= gap ? left
        : (vw - anchor.right >= anchor.left ? right : left);
      x = clamp(side, gap, Math.max(gap, vw - w - gap));
      const headH = head.getBoundingClientRect().height || 34;
      const step = headH + 4;
      const band = r => ({left: r.left, right: r.right, top: r.top, bottom: r.top + headH});
      const covers = yy => siblings.some(r => hits(x, yy, band(r)));
      if (covers(y)) {
        // 1) 아래로: 새 창이 형제의 몸은 덮어도 머리줄은 남긴다.
        let found = null;
        for (let yy = y + step; yy <= vh - headH - gap; yy += step) if (!covers(yy)) { found = yy; break; }
        // 2) 아래에 자리가 없으면(부모가 화면 아래쪽 - Codex 리뷰 2026-09-26 #10: 두 머리줄이 한 점에 겹쳤다)
        //    위로: 새 창 **전체가** 형제 머리줄 위에서 끝나야 한다(몸이 걸쳐도 머리줄을 덮는다).
        if (found === null) for (let yy = y - step; yy >= 0; yy -= step) if (!covers(yy)) { found = yy; break; }
        // 3) 그래도 없으면 늘일 수 있는 창은 형제 머리줄 위의 자리에 맞게 줄여서 올린다.
        if (found === null && resizable && !collapsed) {
          const over = siblings.filter(r => x < r.right && x + w > r.left);
          const room = Math.min(...over.map(r => r.top)) - gap - 4 - gap;
          if (room >= minHeight) {
            el.style.height = `${Math.floor(room)}px`;
            heldHeight = el.style.height;
            found = gap;
          }
        }
        if (found !== null) y = found;
      }
    }
    // Keep both headers level. Fit a tall child below that line instead of moving it up.
    const availableHeight = vh - y - gap;
    if (resizable && !collapsed && rect.height > availableHeight && availableHeight >= minHeight) {
      el.style.height = `${Math.floor(availableHeight)}px`;
      heldHeight = el.style.height;
    }
    moveTo(x, y, {persist: false});
    return true;
  }

  /** 창이 화면에 **다 들어오지 않으면** 다시 놓는다 - 부모가 있으면 처음 열 때처럼 그 옆(placeBesideParent), 없으면
   *  화면 안으로 당긴다. 다 보이면 아무것도 안 한다(사용자가 둔 자리를 지킨다). 옮겼으면 true.
   *  ⚠️ 끄는 중의 clampPos('머리줄만 잡히면 된다')와 다른 규칙이다 - 부르는 쪽이 '열 때' 만 부른다(PE 보조 창, 사용자 지시
   *     2026-10-17: 구석에 박힌 채 열려 아래쪽 저장 단추가 화면 밖에 있었다). 다른 창의 동작은 바뀌지 않는다. */
  function bringIntoView() {
    if (!isOpen()) return false;
    const {w: vw, h: vh} = viewport();
    if (vw <= 0 || vh <= 0) return false;
    const rect = el.getBoundingClientRect();
    if (!rect.width || (rect.left >= 0 && rect.top >= 0 && rect.right <= vw && rect.bottom <= vh)) return false;
    if (placeBesideParent()) return true;
    const fit = fitWholePanel(rect.left, rect.top);
    moveTo(fit.x, fit.y);
    return true;
  }

  /** 이번 실행에서 처음 여는 창이면 FN | Result 경계에 놓고 true. (맨 위 '실행마다 첫 자리' 참고) */
  function placeAtSessionStart() {
    if (!seenKey || !sizeStorage) return false;
    try { if (sizeStorage.getItem(seenKey)) return false; } catch { return false; }
    const anchor = sessionStartAnchor(doc);
    if (!anchor) return false;
    try { sizeStorage.setItem(seenKey, '1'); } catch { /* 표를 못 남기면 다음 열기에도 여기 뜰 뿐이다 */ }
    const fit = fitWholePanel(anchor.x, anchor.y);
    moveTo(fit.x, fit.y, {persist: false});
    return true;
  }

  /** 가로 하한. 보통은 `minWidth` 지만 화면이 그보다 좁으면 화면이 이긴다 -
   *  안 그러면 폰에서 창이 화면을 넘는다. */
  function widthFloor() {
    const {w: vw} = viewport();
    return vw > 0 ? Math.min(minWidth, Math.max(120, vw - 8)) : minWidth;
  }

  function applyPos({fromParent = false} = {}) {
    const oldX = el.style.left;
    const oldY = el.style.top;
    el.style.left = `${Math.round(pos.x)}px`;
    el.style.top = `${Math.round(pos.y)}px`;
    if (!fromParent) rememberParentOffset();
    if (oldX !== el.style.left || oldY !== el.style.top) {
      el.dispatchEvent(new view.CustomEvent('dragpanel-move'));
    }
  }

  function schedule() {
    if (rafId) return;
    const raf = view?.requestAnimationFrame || (fn => setTimeout(fn, 16));
    rafId = raf.call(view || null, () => {
      rafId = 0;
      if (!pending) return;
      pos = clampPos(pending.x, pending.y);
      pending = null;
      applyPos();
    });
  }

  function moveTo(x, y, {persist = true, fromParent = false} = {}) {
    pos = clampPos(x, y);
    placed = true;
    applyPos({fromParent});
    if (persist) writeMemory();
    if (typeof onMove === 'function') onMove({x: pos.x, y: pos.y});
    return {...pos};
  }

  function sizeTo(w, h) {
    const {w: vw, h: vh} = viewport();
    userSized = true;
    if (Number.isFinite(w)) {
      el.style.width = `${Math.round(clamp(w, widthFloor(), Math.min(maxWidth, vw - 8)))}px`;
    }
    if (resizable && Number.isFinite(h) && h > 0) {
      el.style.height = `${Math.round(clamp(h, minHeight, vh - 8))}px`;
    }
    refit();
    announceResize();
  }

  /** 첫 자리 — 기억 > initial > 오른쪽 아래에서 살짝 띄운 기본값. */
  function place() {
    // 재진입 빗장. 되돌아온 호출은 그냥 지나간다 - 바깥의 `place` 가 끝까지 가서
    // `moveTo` 로 자리를 정하면 `placed` 가 서고 다음부터는 정상 경로로 돈다.
    if (placing) return;
    placing = true;
    try {
      placeBody();
    } finally {
      placing = false;
    }
  }

  function placeBody() {
    const {w: vw, h: vh} = viewport();
    // ⚠️ 화면을 **못 재는 순간**(숨은 탭·최소화·접힌 pane — innerWidth 가 0)에 자리를
    //    정하면 창이 화면 밖에 놓인다. 그런데 refit 은 정해진 자리를 안으로 들일 뿐
    //    되돌리지 못해 영영 그 자리다 — 잴 수 있을 때까지 미룬다.
    if (vw <= 0 || vh <= 0) {
      placed = false;
      if (placeRetry < 120) {
        placeRetry += 1;
        const raf = view?.requestAnimationFrame || (fn => setTimeout(fn, 32));
        raf.call(view || null, () => { if (isOpen() && !placed) place(); });
      }
      return;
    }
    placeRetry = 0;
    if (resizable && !el.style.height) {
      el.style.height = `${Math.round(clamp(height, minHeight, vh - 16))}px`;
      heldHeight = el.style.height;
    }
    const saved = readMemory();
    if (saved) {
      // ⚠️ 크기는 **사용자가 직접 잡았을 때만** 되살린다. 자리만 옮긴 사람에게까지
      //    그때의 크기를 씌우면 기본값을 고쳐도 반영되지 않는다(사용자 제보).
      userSized = !!saved.sized;
      if (userSized && Number.isFinite(saved.w)) {
        el.style.width = `${clamp(saved.w, widthFloor(), Math.min(maxWidth, vw - 8))}px`;
      }
      if (userSized && resizable && Number.isFinite(saved.h) && saved.h > 0) {
        el.style.height = `${clamp(saved.h, minHeight, vh - 8)}px`;
        heldHeight = el.style.height;
      }
      if (saved.collapsed && collapsible) setCollapsed(true, {persist: false});
    }
    if (placeBesideParent()) return;
    if (placeAtSessionStart()) return;
    if (Number.isFinite(saved?.x) && Number.isFinite(saved?.y)) {
      // 더 큰 화면에서 정한 자리일 수 있다 - 들어갈 수 있으면 들여놓는다.
      const fit = fitWholePanel(saved.x, saved.y);
      moveTo(fit.x, fit.y, {persist: false});
      return;
    }
    const rect = el.getBoundingClientRect();
    const w = rect.width || width;
    const h = rect.height || minHeight;
    const x = Number.isFinite(initial.x) ? initial.x
      : (Number.isFinite(initial.right) ? vw - w - initial.right : vw - w - 24);
    const y = Number.isFinite(initial.y) ? initial.y
      : (Number.isFinite(initial.bottom) ? vh - h - initial.bottom : Math.max(24, vh * 0.28));
    const fit = fitWholePanel(x, y);
    moveTo(fit.x, fit.y, {persist: false});
  }

  /** 화면이 바뀌었다(창 크기·폰 회전·주소창 접힘) → 다시 안으로 들인다. */
  function refit() {
    // 아직 자리를 못 정했으면(0x0 이었다) 이제 잴 수 있는지 다시 본다.
    if (!placed) { if (isOpen()) place(); return; }
    // 화면보다 큰 창은 줄인다 - 창을 줄이면 아래쪽이 영영 화면 밖에 남는다.
    const {w: vw, h: vh} = viewport();
    if (vw > 0 && vh > 0) {
      const rect = el.getBoundingClientRect();
      if (rect.width > vw - 8) {
        el.style.width = `${Math.max(widthFloor(), vw - 8)}px`;
        announceResize();
      }
      if (resizable && rect.height > vh - 8) el.style.height = `${Math.max(minHeight, vh - 8)}px`;
    }
    const next = clampPos(pos.x, pos.y);
    if (next.x !== pos.x || next.y !== pos.y) {
      pos = next;
      applyPos();
    }
  }

  function resetGeometry() {
    if (memoryKey && storage) { try { storage.removeItem(memoryKey); } catch { /* noop */ } }
    if (sizeKey && sizeStorage) { try { sizeStorage.removeItem(sizeKey); } catch { /* noop */ } }
    el.style.width = `${width}px`;
    el.style.height = '';
    heldHeight = '';
    userSized = false;
    setPinned(true, {persist: false});
    setCollapsed(false, {persist: false});
    placed = false;
    place();
    writeMemory();
  }

  // ── 앞뒤 ────────────────────────────────────────────────────────────
  function raise() {
    const at = REGISTRY.indexOf(entry);
    if (at >= 0) REGISTRY.splice(at, 1);
    REGISTRY.push(entry);
    restack(doc);
  }

  // ── 끌기 ────────────────────────────────────────────────────────────
  const DRAG_THRESHOLD = 3;

  /** 머리줄에서 **끌면 안 되는 것**. 누르거나 글을 넣는 것들이다.
   *
   *  ⚠️ 칸(`.dragpanel-slot`)을 통째로 막지 않는다 - 거기 단추를 올리면 단추
   *     사이의 여백까지 죽어서, 머리줄의 절반이 안 잡힌다(사용자 제보 2026-09-19).
   */
  const NO_DRAG = '[data-nodrag], button, input, select, textarea, a[href],'
    + ' [contenteditable=""], [contenteditable="true"]';

  function onHeadPointerDown(event) {
    if (event.button != null && event.button !== 0) return;
    if (event.target.closest(NO_DRAG)) return;
    raise();
    drag = {
      id: event.pointerId,
      startX: event.clientX, startY: event.clientY,
      originX: pos.x, originY: pos.y,
      moved: false, mode: 'move',
    };
    try { head.setPointerCapture(event.pointerId); } catch { /* 캡처 못해도 문서 리스너가 받는다 */ }
  }

  function onGripPointerDown(event) {
    if (event.button != null && event.button !== 0) return;
    event.preventDefault();
    raise();
    const rect = el.getBoundingClientRect();
    drag = {
      id: event.pointerId,
      startX: event.clientX, startY: event.clientY,
      originW: rect.width, originH: rect.height,
      moved: false, mode: 'resize',
    };
    try { grip.setPointerCapture(event.pointerId); } catch { /* noop */ }
  }

  function onPointerMove(event) {
    if (!drag || event.pointerId !== drag.id) return;
    const dx = event.clientX - drag.startX;
    const dy = event.clientY - drag.startY;
    if (!drag.moved) {
      if (Math.abs(dx) < DRAG_THRESHOLD && Math.abs(dy) < DRAG_THRESHOLD) return;
      drag.moved = true;
      el.classList.add('is-dragging');
      doc.body.classList.add('dragpanel-dragging');
    }
    event.preventDefault();
    if (drag.mode === 'resize') {
      const {w: vw, h: vh} = viewport();
      el.style.width = `${Math.round(clamp(drag.originW + dx, widthFloor(), Math.min(maxWidth, vw - 8)))}px`;
      el.style.height = `${Math.round(clamp(drag.originH + dy, minHeight, vh - 8))}px`;
      heldHeight = el.style.height;
      userSized = true;
      refit();
      announceResize();
      return;
    }
    pending = {x: drag.originX + dx, y: drag.originY + dy};
    schedule();
  }

  function onPointerUp(event) {
    if (!drag || event.pointerId !== drag.id) return;
    const wasMoved = drag.moved;
    const mode = drag.mode;
    drag = null;
    el.classList.remove('is-dragging');
    doc.body.classList.remove('dragpanel-dragging');
    if (!wasMoved) return;
    if (pending) { pos = clampPos(pending.x, pending.y); pending = null; applyPos(); }
    if (mode === 'move' && edgeSnap > 0) snapToEdges();
    placed = true;
    writeMemory();
    if (typeof onMove === 'function') onMove({x: pos.x, y: pos.y});
  }

  /** 가장자리 근처면 딱 붙인다 — 손으로 맞추면 1~2px 이 늘 어긋난다. */
  function snapToEdges() {
    const {w: vw, h: vh} = viewport();
    const rect = el.getBoundingClientRect();
    let {x, y} = pos;
    if (Math.abs(x) <= edgeSnap) x = 0;
    else if (Math.abs(vw - (x + rect.width)) <= edgeSnap) x = vw - rect.width;
    if (Math.abs(y) <= edgeSnap) y = 0;
    else if (Math.abs(vh - (y + rect.height)) <= edgeSnap) y = vh - rect.height;
    pos = clampPos(x, y);
    applyPos();
  }

  /** 머리줄에 초점이 있으면 화살표로 1px(Shift 10px) 씩 — 미세 조정과 키보드 접근성. */
  function onHeadKeyDown(event) {
    if (event.target !== head) return;
    const step = event.shiftKey ? 10 : 1;
    let dx = 0;
    let dy = 0;
    if (event.key === 'ArrowLeft') dx = -step;
    else if (event.key === 'ArrowRight') dx = step;
    else if (event.key === 'ArrowUp') dy = -step;
    else if (event.key === 'ArrowDown') dy = step;
    else return;
    event.preventDefault();
    moveTo(pos.x + dx, pos.y + dy);
  }

  // ── 접기 ────────────────────────────────────────────────────────────
  function setCollapsed(next, {persist = true} = {}) {
    if (!collapsible) return;
    collapsed = !!next;
    // ⚠️ 접힌 상태에서 `height` 를 그대로 두면 머리줄 아래가 빈 채로 남는다. 그렇다고
    //    그냥 지우면 **펼 때 사용자가 잡아 둔 세로 크기를 잃는다** - 따로 들고 있다가
    //    되돌린다(잡아 둔 적이 없으면 내용에 맡긴다).
    if (collapsed) {
      if (!el.classList.contains('is-collapsed')) heldHeight = el.style.height || '';
      el.style.height = '';
    } else if (heldHeight) {
      el.style.height = heldHeight;
    }
    el.classList.toggle('is-collapsed', collapsed);
    if (collapseBtn) {
      collapseBtn.innerHTML = collapsed ? '&#9633;' : '&#8211;';
      collapseBtn.setAttribute('aria-label', collapsed ? '펴기' : '접기');
      collapseBtn.title = collapsed ? '펴기' : '접기';
    }
    refit();
    if (persist) writeMemory();
    if (typeof onCollapse === 'function') onCollapse(collapsed);
  }

  // ⚠️ 화살표 함수(const)로 두면 위의 `api` 리터럴이 TDZ 에 걸린다
  //    ("Cannot access 'collapse' before initialization"). 선언문으로 두어 끌어올린다.
  function collapse() { setCollapsed(true); }
  function expand() { setCollapsed(false); }
  function isCollapsed() { return collapsed; }

  // ── 열고 닫기 ────────────────────────────────────────────────────────
  function isOpen() { return !el.hidden; }

  function open() {
    if (isOpen()) { raise(); return; }
    el.hidden = false;
    if (!placed) place();
    else {
      if (alignOnOpen) placeBesideParent(); else followParent();
      refit();
    }
    alignOnOpen = false;
    raise();
    if (typeof onOpen === 'function') onOpen();
  }

  function close() {
    if (!isOpen()) return;
    el.hidden = true;
    const at = REGISTRY.indexOf(entry);
    if (at >= 0) REGISTRY.splice(at, 1);
    if (typeof onClose === 'function') onClose();
  }

  function toggle() { if (isOpen()) close(); else open(); }

  function setTitle(text) {
    titleEl.textContent = String(text ?? '');
    el.setAttribute('aria-label', String(text ?? ''));
  }

  // ── 배선 ────────────────────────────────────────────────────────────
  head.addEventListener('pointerdown', onHeadPointerDown);
  head.addEventListener('keydown', onHeadKeyDown);
  head.addEventListener('dblclick', event => {
    // 머리줄에 올린 단추를 빠르게 두 번 누른 것은 창을 접으라는 뜻이 아니다(사용자 제보 2026-12-23) - 끌기와 같은 빗장을 쓴다.
    if (event.target.closest(NO_DRAG)) return;
    setCollapsed(!collapsed);
  });
  if (grip) grip.addEventListener('pointerdown', onGripPointerDown);
  // 캡처가 잡히면 이 둘은 head/grip 으로 오지만, 캡처가 실패한 브라우저를 위해 문서에도 건다.
  doc.addEventListener('pointermove', onPointerMove, {passive: false});
  doc.addEventListener('pointerup', onPointerUp);
  doc.addEventListener('pointercancel', onPointerUp);
  // 본문 어디를 눌러도 맨 앞으로.
  el.addEventListener('pointerdown', () => { if (isOpen()) raise(); }, true);
  if (collapseBtn) collapseBtn.addEventListener('click', () => setCollapsed(!collapsed));
  if (closeBtn) closeBtn.addEventListener('click', () => close());
  pinBtn.addEventListener('click', () => setPinned(!pinned));
  setParentPanel(parentPanel);
  const onViewportChange = () => refit();
  view?.addEventListener?.('resize', onViewportChange);
  view?.addEventListener?.('orientationchange', onViewportChange);
  // ⚠️ `resize` 만으로는 놓치는 화면 변화가 있다 — 개발자도구 뷰포트 에뮬레이션(실측:
  //    한 번도 안 왔다), 폰 주소창 접힘, 창 분할. 뿌리 요소를 직접 지켜보는 쪽이 확실하다.
  //    관측은 refit 만 부른다(값을 안 읽고 다시 재기만 하므로 되먹임 고리가 없다).
  let rootObserver = null;
  if (typeof ResizeObserver === 'function') {
    rootObserver = new ResizeObserver(() => refit());
    try { rootObserver.observe(doc.documentElement); } catch { rootObserver = null; }
  }

  function destroy() {
    if (destroyed) return;
    destroyed = true;
    close();
    detachParent();
    el.dispatchEvent(new view.CustomEvent('dragpanel-destroy'));
    if (rafId) (view?.cancelAnimationFrame || clearTimeout).call(view, rafId);
    pending = null;
    head.removeEventListener('pointerdown', onHeadPointerDown);
    head.removeEventListener('keydown', onHeadKeyDown);
    doc.removeEventListener('pointermove', onPointerMove);
    doc.removeEventListener('pointerup', onPointerUp);
    doc.removeEventListener('pointercancel', onPointerUp);
    view?.removeEventListener?.('resize', onViewportChange);
    view?.removeEventListener?.('orientationchange', onViewportChange);
    rootObserver?.disconnect?.();
    el.remove();
  }

  return api;
}
