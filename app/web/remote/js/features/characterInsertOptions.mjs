/** 캐릭터 퀵 패널 머리줄의 톱니 > **캐릭터 삽입 옵션** 팝업(ANIMA · COMFYUI · WEBUI · 사용자 지정 2026-12-29).
 *
 *  옷은 확장 기능 팝업(optionExtras.mjs)의 것을 그대로 입는다(`.ia-alt-popup.opt-extras-popup`).
 *  값은 서버의 캐릭터 설정이 쥔다(core/comfyui_character_prompt.py 의 OPTION_KEYS) - 여기서는 칠하고 보내기만 한다.
 *  ⚠️ 패널은 상태가 올 때마다 머리줄을 새로 그린다 - 단추 노드를 쥐지 않고 누를 때마다 찾는다(`getButton`).
 */
export const INSERT_OPTIONS = [
  {key: 'signature_character', label: '주요 특징만 넣기',
    foot: '눈, 머리, 귀, 꼬리 같은 대표 특징만 넣고 작품명과 가슴 크기는 뺍니다. 이미 있는 슬롯은 바뀌지 않고, 랜덤 풀에는 바로 적용됩니다.'},
  {key: 'plain_character', label: '괄호/가중치 미사용',
    foot: '괄호와 숫자 없이 태그만 넣습니다. 가중치 칸은 숨기고 값은 보관합니다.'},
  {key: 'unlabeled_character', label: '자동 female/male 미사용',
    foot: '성별과 <b>main character:</b> · <b>first character:</b> 같은 머리말을 붙이지 않습니다.'},
];

export function createCharacterInsertOptions({document: doc, window: win, getButton, getState, setOption}) {
  let popup = null;
  const isOpen = () => !!popup && !popup.hidden;

  function paint() {
    if (!popup) return;
    const state = getState() || {};
    popup.querySelectorAll('[data-cq-option]').forEach(row => {
      const on = !!state[row.dataset.cqOption];
      row.classList.toggle('is-on', on);
      row.setAttribute('aria-pressed', on ? 'true' : 'false');
    });
  }

  function build() {
    popup = doc.createElement('div');
    popup.className = 'ia-alt-popup opt-extras-popup';
    popup.style.zIndex = 'var(--z-floating-module-aux)';      // 함께 열어 두는 Find 창보다 위(좁은 화면에서 겹친다)
    popup.hidden = true;
    popup.setAttribute('role', 'dialog');
    popup.setAttribute('aria-label', '캐릭터 삽입 옵션');
    popup.innerHTML = '<div class="ia-alt-head">캐릭터 삽입 옵션</div>'
      + INSERT_OPTIONS.map((item, index) => `<div class="ia-alt-list"${index ? ' style="margin-top:8px"' : ''}>`
        + `<button type="button" class="ia-alt-row" data-cq-option="${item.key}" aria-pressed="false">`
        + `<span class="ia-alt-box"></span><span class="ia-alt-label">${item.label}</span></button></div>`
        + `<div class="ia-alt-foot">${item.foot}</div>`).join('');
    // 체크해도 열린 채 둔다. 치던 칸의 초점도 뺏지 않는다(확장 기능과 같다).
    popup.addEventListener('mousedown', event => event.preventDefault());
    popup.addEventListener('click', event => {
      const row = event.target.closest('[data-cq-option]');
      if (row) setOption(row.dataset.cqOption, !(getState() || {})[row.dataset.cqOption]);
    });
    doc.body.appendChild(popup);
  }

  function place() {
    // 창 크기가 바뀌어도 닫지 않고 다시 앉힌다 - 휴대폰은 자판이 내려가는 것도 크기 변화라, 닫으면 열자마자 사라진다.
    const rect = getButton()?.getBoundingClientRect();
    if (!rect) return;
    const size = popup.getBoundingClientRect();
    // 단추가 화면 위쪽에 있다 - 오른쪽 끝을 맞춰 **아래로** 연다. 아래가 모자라면 화면 안으로 올린다.
    popup.style.left = `${Math.round(Math.max(8, Math.min(rect.right - size.width, win.innerWidth - size.width - 8)))}px`;
    popup.style.top = `${Math.round(Math.max(8, Math.min(rect.bottom + 6, win.innerHeight - size.height - 8)))}px`;
  }

  function close() {
    if (!isOpen()) return;
    popup.hidden = true;
    getButton()?.setAttribute('aria-expanded', 'false');
    doc.removeEventListener('mousedown', onOutside, true);
    doc.removeEventListener('keydown', onKeydown, true);
    win.removeEventListener('resize', place);
  }

  function open() {
    if (!popup) build();
    popup.hidden = false;
    getButton()?.setAttribute('aria-expanded', 'true');
    paint();
    place();
    doc.addEventListener('mousedown', onOutside, true);
    doc.addEventListener('keydown', onKeydown, true);
    win.addEventListener('resize', place);
  }

  function onOutside(event) {
    if (popup.contains(event.target) || getButton()?.contains(event.target)) return;   // 단추는 제 손이 처리한다
    close();
  }
  function onKeydown(event) {
    if (event.key === 'Escape') { event.preventDefault(); event.stopPropagation(); close(); }
  }

  return {
    isOpen, close,
    contains: node => isOpen() && popup.contains(node),
    toggle: () => { if (isOpen()) close(); else open(); },
    /** 패널을 다시 그린 뒤 - 단추가 사라졌으면(모드 전환 · 접힘) 닫고, 남았으면 값만 맞춘다. */
    sync: () => { if (isOpen()) { if (getButton()) paint(); else close(); } },
  };
}
