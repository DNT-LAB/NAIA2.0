/** Tools & Assistants 줄의 더보기(⋯) - 사용자 지정 2026-12-13.
 *
 *      TOOLS &      [Snapshot]      [Interactive] [Tag] [Memo] [⋯]
 *      ASSISTANTS                                        ┌─────────┐
 *                                                        │ ✓ Chunk │
 *                                                        └─────────┘
 *
 *  줄이 모자랄 때만 [⋯] 가 뜨고, 넘치는 칩이 오른쪽 끝부터 메뉴 안으로 들어간다. 넓으면 [⋯] 는 없고
 *  줄은 예전 그대로다. 768px(왼쪽 판 379px)에서 Snapshot 이 Interactive 와 겹치던 것이 계기다.
 *
 *  ⚠️ 칩을 **베끼지 않고 진짜 단추를 옮긴다** - 누름 처리기 · 켜짐 표시(`aria-pressed` · `is-on`) · 안내 문구가
 *     그대로 따라온다. 메뉴 안에서의 모양은 style.css 가 바꾼다(`.assistants-more-menu .ia-mode-toggle`).
 *  ⚠️ Snapshot 과 Interactive 는 넣지 않는다(사용자 지정) - 들어가는 순서는 아래 ORDER 뿐이다.
 */

export const OVERFLOW_ORDER = ['wcChunkBtn', 'memoBtn', 'tagSearchBtn'];   // 먼저 들어가는 것부터(오른쪽 끝부터)

export function createAssistantsOverflow({document: doc, window: win} = {}) {
  const label = doc.querySelector('.assistants-label');
  const title = label?.querySelector('.assistants-title');
  const actions = label?.querySelector('.assistants-actions');
  const more = doc.getElementById('assistantsMoreBtn');
  const menu = doc.getElementById('assistantsMoreMenu');
  if (!label || !title || !actions || !more || !menu) return {refresh() {}};
  const chips = OVERFLOW_ORDER.map(id => doc.getElementById(id)).filter(Boolean);
  const inMenu = chip => chip.parentElement === menu;
  const isOn = chip => chip.classList.contains('is-on') || chip.getAttribute('aria-pressed') === 'true';

  function setOpen(open) {
    menu.hidden = !open;
    more.setAttribute('aria-expanded', open ? 'true' : 'false');
  }

  function syncOn() {
    more.classList.toggle('has-on', chips.some(chip => inMenu(chip) && isOn(chip)));
  }

  // 제목 묶음(제목 + Snapshot)은 눌리면 줄어들고, 더 줄 수 없으면 마지막 것(Snapshot)이 묶음 밖으로 밀려나
  // 오른쪽 칩에 닿는다 - 그 밀려남이 '모자라다' 는 신호다.
  function overflowing() {
    const last = title.lastElementChild || title;
    if (last.getBoundingClientRect().right > title.getBoundingClientRect().right + 0.5) return true;
    return label.scrollWidth > label.clientWidth + 1;
  }

  function layout() {
    // 처음 상태(칩 전부 줄에 · ⋯ 없음)로 되돌린 뒤 모자란 만큼만 넣는다 - 넓어지면 저절로 돌아온다.
    for (const chip of [...chips].reverse()) actions.insertBefore(chip, more);
    more.hidden = true;
    if (!chips.length || !overflowing()) {
      setOpen(false);
      syncOn();
      return;
    }
    more.hidden = false;
    for (const chip of chips) {
      menu.insertBefore(chip, menu.firstChild);    // 메뉴 안의 차례는 줄에서의 차례 그대로(Tag · Memo · Chunk)
      if (!overflowing()) break;
    }
    syncOn();
  }

  let lastWidth = -1;
  let timer = 0;
  let forced = false;
  function run() {
    timer = 0;
    const width = Math.round(label.getBoundingClientRect().width);
    if (!forced && width === lastWidth) return;   // 칩을 옮겨도 줄의 폭은 그대로다 - 폭이 바뀔 때만 다시 잰다
    forced = false;
    lastWidth = width;
    layout();
  }
  // ⚠️ requestAnimationFrame 에 걸지 않는다 - 그리지 않는 탭(가려진 창 · 내장 브라우저 판)에서는 프레임이 오지 않아
  //    넓혔는데도 칩이 메뉴에 남았다(실측 2026-12-13). 타이머는 그런 탭에서도 온다.
  function schedule(force = false) {
    forced = forced || force;
    if (!timer) timer = win.setTimeout(run, 40);
  }

  more.addEventListener('click', event => {
    event.stopPropagation();
    setOpen(menu.hidden);
  });
  // 칩의 제 동작은 그 단추의 처리기가 한다 - 여기서는 메뉴만 닫는다.
  menu.addEventListener('click', event => {
    if (event.target.closest('.ia-mode-toggle')) setOpen(false);
  });
  doc.addEventListener('pointerdown', event => {
    if (!menu.hidden && !menu.contains(event.target) && !more.contains(event.target)) setOpen(false);
  }, true);
  doc.addEventListener('keydown', event => {
    if (event.key !== 'Escape' || menu.hidden) return;
    setOpen(false);
    more.focus();
  });

  if (typeof win.MutationObserver === 'function') {
    const observer = new win.MutationObserver(syncOn);
    chips.forEach(chip => observer.observe(chip, {attributes: true, attributeFilter: ['class', 'aria-pressed']}));
  }
  // 줄의 폭은 창 크기로도, 판의 폭이 바뀌어서도 달라진다 - 둘 다 듣는다(같은 폭이면 schedule 이 건너뛴다).
  if (typeof win.ResizeObserver === 'function') new win.ResizeObserver(() => schedule()).observe(label);
  win.addEventListener('resize', () => schedule());
  doc.fonts?.ready?.then(() => schedule(true)).catch(() => {});   // 글꼴이 늦게 오면 칩 폭이 달라진다
  forced = true;
  run();                                                           // 처음 한 번은 기다리지 않는다 - 겹친 채로 보이지 않게
  return {refresh: () => schedule(true)};
}
