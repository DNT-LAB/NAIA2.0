// 외부 ComfyUI LoRA 창의 카드 메뉴 - 우클릭(길게 누르기) · 카드의 [⋯] 자리에 뜬다(사용자 승인 목업 2026-12-23).
// 무엇을 넣을지는 부르는 쪽(loraLibraryGrid.mjs)이 `rows()` 로 정한다: '-' = 구분선,
//   {act, label, mark?, hint?, on?(고른 것), off?(못 누름), danger?, more?(펼치는 줄 - 'open' | 'shut'), sub?(펼친 줄)}
// 모양은 앱의 작은 메뉴(.rvw-menu)를 그대로 입는다. 창 밖(body)에 붙어 창의 가장자리에 잘리지 않는다.

export const CARD_MENU_STYLE = `
.alg-menu.rvw-menu { width: 214px; max-height: calc(100vh - 16px); outline: none; }
.alg-menu .rvw-menu-i { flex: none; font-family: inherit; font-size: 11.5px; }
.alg-menu .rvw-menu-i:focus-visible { background: var(--accent); color: #fff; outline: none; }
.alg-menu .rvw-menu-i.is-sub { padding-left: 26px; }
.alg-menu .alg-menu-hint { margin-left: auto; padding-left: 8px; font-size: 10px; opacity: .7; }
@media (pointer: coarse) { .alg-menu .rvw-menu-i { padding-top: 9px; padding-bottom: 9px; } }
`;

export function createCardMenu({ document, win, esc }) {
  let el = null;
  let now = null;            // {x, y, rows, onPick}
  let painted = '';

  const itemHtml = row => (row === '-' ? '<div class="rvw-menu-sep"></div>'
    : `<button type="button" role="menuitem" class="rvw-menu-i${row.on ? ' is-selected' : ''}${row.off ? ' is-off' : ''}${row.danger ? ' is-danger' : ''}${
      row.sub ? ' is-sub' : ''}" data-lora-menu="${esc(row.act)}"${row.off ? ' aria-disabled="true"' : ''}${
      row.more ? ` aria-expanded="${row.more === 'open'}"` : ''}><span class="rvw-menu-mark">${row.on ? '✓' : esc(row.mark || '')}</span>${esc(row.label)}${
      row.hint || row.more ? `<span class="alg-menu-hint">${row.more ? (row.more === 'open' ? '▾' : '▸') : esc(row.hint)}</span>` : ''}</button>`);

  // 같은 글이면 두고, 바뀌었으면 자리와 초점을 지켜 다시 그린다. rows() 가 null 이면 보여 줄 카드가 없어진 것이다.
  function refresh() {
    if (!el) return;
    const rows = now.rows();
    if (!rows) { close(); return; }
    const html = rows.map(itemHtml).join('');
    if (html === painted) return;
    const focused = document.activeElement?.closest?.('[data-lora-menu]')?.getAttribute('data-lora-menu');
    painted = html;
    el.innerHTML = html;
    place();
    if (focused) buttons().find(button => button.getAttribute('data-lora-menu') === focused)?.focus?.({ preventScroll: true });
  }

  function place() {
    const fit = (at, size, room) => `${Math.round(Math.max(8, Math.min(at, room - size - 8)))}px`;
    el.style.left = fit(now.x, el.offsetWidth, win.innerWidth);
    el.style.top = fit(now.y, el.offsetHeight, win.innerHeight);
  }

  const buttons = () => [...(el?.querySelectorAll?.('[data-lora-menu]') || [])];

  function open(point, rows, onPick) {
    close();
    now = { ...point, rows, onPick };
    el = document.createElement('div');
    el.className = 'rvw-menu alg-menu';
    el.tabIndex = -1;
    el.setAttribute('role', 'menu');
    el.addEventListener('click', onClick);
    el.addEventListener('keydown', onKeydown);
    el.addEventListener('contextmenu', event => event.preventDefault());
    document.body.appendChild(el);
    document.addEventListener('pointerdown', onOutside, true);
    win.addEventListener('resize', close);
    win.addEventListener('blur', close);
    refresh();
    el?.focus?.({ preventScroll: true });
  }

  function close() {
    if (!el) return;
    el.remove();
    el = null;
    now = null;
    painted = '';
    document.removeEventListener('pointerdown', onOutside, true);
    win.removeEventListener('resize', close);
    win.removeEventListener('blur', close);
  }

  function onOutside(event) {
    if (el && !el.contains(event.target)) close();
  }

  function onClick(event) {
    const button = event.target.closest?.('[data-lora-menu]');
    if (!button || button.getAttribute('aria-disabled') === 'true') return;
    const { onPick } = now;
    const act = button.getAttribute('data-lora-menu');
    if (button.getAttribute('aria-expanded') == null) close();       // 펼치는 줄만 메뉴를 남긴다
    onPick(act);
    refresh();
  }

  function onKeydown(event) {
    event.stopPropagation();                                         // 창의 Esc(닫기)까지 가지 않는다
    if (event.key === 'Escape' || event.key === 'Tab') { event.preventDefault(); close(); return; }
    const step = { ArrowDown: 1, ArrowUp: -1 }[event.key];
    if (!step) return;
    event.preventDefault();
    const all = buttons();
    const at = all.indexOf(document.activeElement);
    all[at < 0 ? (step > 0 ? 0 : all.length - 1) : (at + step + all.length) % all.length]?.focus?.();
  }

  return { open, close, refresh, isOpen: () => Boolean(el) };
}
