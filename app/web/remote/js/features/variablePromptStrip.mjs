// 가변 프롬프트가 무엇을 바꿨나 - 프롬프트 칸 아래쪽에 뜨는 작은 판(사용자 요청 2026-12-07
// "뭐가 추가된건지 알 수 있게 패널을 붙입니다").
//
//   가변 · [Random]  ~~smile~~  ~~vibrator~~  + summer festival  + sparkler  ×
//
// 두 곳에서 채운다:
//   - [Random] 응답의 debug_snapshot.variable_info(가변 엔진의 보고 - status · removed · added)
//   - [생성] 때 다시 바꾸면 서버의 prompt_sync 가 싣는 `variable`({removed, added})
// 닫히는 때: × · 사용자가 칸을 직접 고침(input 이벤트 - 서버가 바꾼 글은 이 이벤트를 쏘지 않는다) ·
// 가변이 아무것도 안 바꾼 새 [Random] · 서버가 칸을 다른 글로 덮음(check - 프리셋 · 다른 창의 동기화).
// 읽기 전용이다 - 누르는 것은 ×뿐이다.

const MAX_SHOWN = 8;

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
    if (!change || typeof change !== 'object' || (change.status && change.status !== 'ok')) {
      hide();
      return false;
    }
    const removed = names(change.removed);
    const added = names(change.added);
    if (!removed.length && !added.length) {
      hide();
      return false;
    }
    box.innerHTML = `<span class="var-strip-src">가변 · <b>[${escHtml(source)}]</b></span>`
      + chips(removed, 'var-strip-rm', '')
      + chips(added, 'var-strip-add', '+ ')
      + '<button type="button" class="var-strip-x" aria-label="가변 프롬프트 판 닫기" title="닫기">×</button>';
    box.title = '가변 프롬프트가 뺀 태그(취소선)와 넣은 태그(+)입니다';
    // 토큰 줄(Estimated Tokens · Mode)은 한 줄일 때도 두 줄일 때도 있다 - 그 바로 위에 앉는다
    const footer = host.querySelector('.prompt-token-footer');
    box.style.bottom = footer?.offsetHeight ? `${footer.offsetHeight + 4}px` : '';
    box.hidden = false;
    shownFor = input ? input.value : null;
    return true;
  }

  return {show, hide, check, follow, element: box};
}
