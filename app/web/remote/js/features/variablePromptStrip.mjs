// 가변 프롬프트가 무엇을 바꿨나 - 프롬프트 칸 아래쪽에 뜨는 작은 판(사용자 요청 2026-12-07
// "뭐가 추가된건지 알 수 있게 패널을 붙입니다").
//
//   가변 · [Random]  ~~smile~~  ~~vibrator~~  + summer festival  + sparkler  ×
//
// 두 곳에서 채운다:
//   - [Random] 응답의 debug_snapshot.variable_info(가변 엔진의 보고 - status · removed · added)
//   - [생성] 때 다시 바꾸면 서버의 prompt_sync 가 싣는 `variable`({removed, added})
// 닫히는 때: × · 사용자가 칸을 직접 고침(input 이벤트 - 서버가 바꾼 글은 이 이벤트를 쏘지 않는다) ·
// 서버가 칸을 다른 글로 덮음(check - 프리셋 · 다른 창의 동기화).
// [Random] 이 아무것도 안 바꿨으면 왜 그런지를 한 줄로 말한다(12-14 품질 분석 - 예전에는 판이 그냥 닫혀
// '색인 없음' 과 '바꿀 것 없음' 이 화면에서 같았다). [생성] 재배정은 상태가 없다 - 안 바꿨으면 닫는다.
// 읽기 전용이다 - 누르는 것은 ×뿐이다.

const MAX_SHOWN = 8;
// 가변 엔진의 보고 status(core/danbooru_weight_variable.py vary) -> 판에 적을 말
// [판에 적을 짧은 말, 툴팁] - 판은 프롬프트 칸 위에 앉는다. 좁은 창에서도 한두 줄에 들게 짧게.
const STATUS_NOTES = {
  unavailable: ['이벤트 맵 색인이 없어 바꾸지 않았습니다. (Ctrl+E)',
    '가변 프롬프트는 이벤트 맵 색인으로 연관 태그를 찾습니다. 이벤트 맵(Ctrl+E)에서 색인을 받으면 다음 Random 부터 바뀝니다.'],
  no_match: ['연관 태그를 찾지 못해 그대로 두었습니다.',
    '이 프롬프트의 태그끼리 함께 쓰인 그림이 적어 넣을 후보가 없었습니다. 빼기만 하지 않도록 원문을 그대로 둡니다.'],
  unclosed: ['닫히지 않은 괄호가 있어 그대로 두었습니다.',
    '가중치 괄호가 닫히지 않은 프롬프트는 태그 경계를 알 수 없어 바꾸지 않습니다.'],
};
const NOTHING_NOTE = ['바꿀 태그가 없어 그대로 두었습니다.',
  '뺄 수 있는 태그와 넣을 후보가 모두 없어 이번에는 바꾸지 않았습니다.'];

export function createVariablePromptStrip({document: doc, host, input, escHtml}) {
  let shownFor = null;   // 판이 설명하는 칸의 글 - 서버가 칸을 다른 글로 바꾸면(프리셋 · 다른 창) 닫는다
  const box = doc.createElement('div');
  box.className = 'var-strip';
  box.hidden = true;
  box.setAttribute('aria-live', 'polite');
  host.appendChild(box);

  box.addEventListener('click', event => {
    if (event.target.closest('.var-strip-x')) hide();
  });
  input?.addEventListener('input', hide);

  function hide() {
    box.hidden = true;
    box.innerHTML = '';
    shownFor = null;
  }

  // 칸의 글이 판이 설명하던 글이 아니면 닫는다(Codex 리뷰 12-07 - 프리셋 전환 · 다른 창의 prompt_sync).
  function check(text) {
    if (!box.hidden && text !== shownFor) hide();
  }

  // [생성] 가중치 재배정처럼 같은 태그 그대로 가중치만 바뀐 글 - 판은 여전히 맞다. base 를 설명하던 판만 따라간다.
  function follow(base, text) {
    if (!box.hidden && shownFor === base) shownFor = text;
  }

  function names(list) {
    return Array.isArray(list) ? list.map(item => String(item ?? '').trim()).filter(Boolean) : [];
  }

  function chips(list, className, mark) {
    const shown = list.slice(0, MAX_SHOWN)
      .map(tag => `<span class="${className}" title="${escHtml(tag)}">${mark}${escHtml(tag)}</span>`);
    if (list.length > MAX_SHOWN) {
      const rest = list.slice(MAX_SHOWN);
      shown.push(`<span class="var-strip-more" title="${escHtml(rest.join(', '))}">외 ${rest.length}</span>`);
    }
    return shown.join('');
  }

  // source = 'Random' | '생성' · change = {removed, added}(+ status - [Random] 의 보고)
  function show(source, change) {
    if (!change || typeof change !== 'object') {
      hide();
      return false;
    }
    const status = change.status;
    let note = null;
    if (status && status !== 'ok') {
      note = STATUS_NOTES[status] || null;
      if (!note) {   // 모르는 상태 - 지어내지 않는다
        hide();
        return false;
      }
    }
    const removed = note ? [] : names(change.removed);
    const added = note ? [] : names(change.added);
    if (!note && !removed.length && !added.length) {
      if (status !== 'ok') {   // [생성] 재배정(상태 없음)이 안 바꿨다 - 예전처럼 닫는다
        hide();
        return false;
      }
      note = NOTHING_NOTE;
    }
    box.innerHTML = `<span class="var-strip-src">가변 · <b>[${escHtml(source)}]</b></span>`
      + (note
        ? `<span class="var-strip-note">${escHtml(note[0])}</span>`
        : chips(removed, 'var-strip-rm', '') + chips(added, 'var-strip-add', '+ '))
      + '<button type="button" class="var-strip-x" aria-label="가변 프롬프트 판 닫기" title="닫기">×</button>';
    box.title = note ? note[1] : '가변 프롬프트가 뺀 태그(취소선)와 넣은 태그(+)입니다';
    // 토큰 줄(Estimated Tokens · Mode)은 한 줄일 때도 두 줄일 때도 있다 - 그 바로 위에 앉는다
    const footer = host.querySelector('.prompt-token-footer');
    box.style.bottom = footer?.offsetHeight ? `${footer.offsetHeight + 4}px` : '';
    box.hidden = false;
    shownFor = input ? input.value : null;
    return true;
  }

  return {show, hide, check, follow, element: box};
}
