/** 아티스트 매칭 검색 — 조건을 쌓아 작가를 좁히는 판(사용자 지정 2026-09-19).
 *
 *  믹스 띠와 **같은 자리**(창 상단 줄)에 산다 - 처음에는 창 옆 보조 판이었는데
 *  화면을 두 번 먹고, 무엇보다 **왼쪽 목록과 오른쪽 격자가 어긋나 보였다**
 *  (사용자 지정 2026-09-19). 지금은 결과를 **격자가 보여 주고** 이 판은 조건만 쌓는다.
 *
 *  백엔드는
 *  `core/artist_search.py` 이고 **상태가 없다** - 이 판이 depth 목록을 쥐고
 *  매번 통째로 보낸다. 그래서 뒤로 가기가 그냥 `stack.slice(0, n)` 이다.
 *
 *      [캐릭터 | 작품 | 태그 | 등급]      <- 갈래 넷(사용자 지정)
 *      ┌ genshin impact ─┐ ┌ rating q+e ─┐
 *      │ count>=10       │ │ 비중>=45%    │
 *      │ post >=200      │ │ post >=100   │
 *      └── 1,159 ────────┘ └── 397 ──────┘
 *
 *  ⚠️ **갈래는 자리를 가리지 않는다.** 등급 → 캐릭터 → 태그 처럼 섞어 쌓는 것이
 *     본래 쓰임이다(사용자 지정). 상한만 **세 단계**다.
 *  ⚠️ **다음 depth 는 서버가 받아 준 뒤에 쌓는다.** 색인 밖 낱말은 검색이
 *     안 되는데(사용자 지정), 먼저 쌓아 두면 지우러 돌아가야 한다.
 *  ⚠️ **LIFT 는 정렬이 아니다.** 한 질의 안에서 P(태그)가 상수라 순서가 '날 비중'
 *     과 완전히 같아진다 - Wilson 이 막아 둔 '표본이 얇은 작가 1등' 이 되살아난다.
 *     보여 주기만 하고 고르게 하지 않는다.
 *  ⚠️ 카드는 `data-artist` 를 단다. 그래야 리모컨의 **확대 보기**와 **끌기**가
 *     격자와 같은 문으로 들어온다(선택자만 늘리면 된다).
 */

/** 갈래 넷. 앞의 셋은 **팩의 축 이름 그대로** 다 - 화면이 축을 실어 보내므로
 *  서버가 추정할 일이 없고, 같은 낱말이 두 축에 있어도 엉뚱한 쪽이 잡히지 않는다.
 *  ⚠️ 어느 축이 실제로 있는지는 `/state` 가 말해 준다. 여기 적힌 것은 **차례와
 *     이름표뿐**이고, 없는 축은 스스로 잠긴다(팩마다 담은 축이 다르다). */
const KINDS = [
  ['character', '캐릭터', '예: artoria pendragon (fate)'],
  ['copyright', '작품', '예: genshin impact'],
  ['general', '태그', '예: small breasts'],
  ['rating', '등급', ''],
];

const TAG_KINDS = KINDS.filter(([, , hint]) => hint).map(([value]) => value);

/** 판이 처음 열릴 때 골라져 있는 갈래(사용자 지정 2026-10-12: 작품 -> 태그).
 *  ⚠️ 태그 축은 **옆 파일**(집계표)이라 혼자 빠져 있을 수 있다. 그때는 전에 처음 열리던
 *     작품으로 물러난다 - 잠긴 갈래를 골라 둔 채 열리면 [추가] 가 죽은 판이 뜬다. */
const DEFAULT_KIND = 'general';
const FALLBACK_KINDS = ['copyright', ...KINDS.map(([value]) => value)];
const isTagKind = value => TAG_KINDS.includes(value);

const ORDERS = [
  ['posts', '총 Post', '이 조건을 만족하는 작가를 게시물 수로 줄 세웁니다.'],
  ['count', '매칭 수', '마지막 단계에서 잡힌 수로 줄 세웁니다.'],
  ['wilson', 'Wilson', '비중의 신뢰 하한 - 표본이 얇은 작가를 스스로 낮춥니다.'],
];

/** 결과의 범위(사용자 지정 2026-09-30). 기본은 **썸네일 있음**이다.
 *
 *  '있음' 은 **격자 카드에 그림이 뜨는가** 그대로다 - 지금 고른 썸네일 모드의 팩 ·
 *  관심 · 그룹 사본 · 생성한 썸네일. 판정은 서버가 격자와 같은 규칙으로 한다.
 *  ⚠️ '없음' 은 두지 않는다(사용자 결정) - 그림이 없다는 것이 "안 받았다" 인지
 *     "원래 없다" 인지 가를 길이 없다. */
const THUMBS = [
  ['has', '썸네일 있음', '지금 불러온 썸네일에 그림이 있는 작가만 보여 줍니다.'],
  ['all', '모두', '그림이 없는 작가(No Image)도 모두 보여 줍니다.'],
];

/** 등급 묶음 둘(사용자 사양). 셋 이상을 열면 화면만 복잡해진다. */
const RATING_SETS = [
  ['e', 'e'],
  ['q+e', 'q+e'],
];

/** 사용자 지정 2026-09-19: **세 단계까지**. 백엔드의 `MAX_DEPTH` 와 같은 값이다. */
const MAX_DEPTH = 3;

/** 작가의 총 게시물 문턱. **기본값이자 하한**이다(사용자 지정 2026-09-19).
 *
 *  ⚠️ 200 · 100 -> 30 -> **10**(사용자 지정 2026-10-12). 썸네일 색인이 게시물 20장대
 *     작가까지 내려갔는데(NAID5 54,880명) 30 으로는 그중 92.4% 만 닿았다 - 10 이면
 *     99.5% 다. 그보다 낮게는 **못 내린다**. 표본이 얇은 작가가 위를 덮는 것은 Wilson
 *     이 막는다(10/10 의 하한 72% 는 30/30 의 89% 아래에 선다).
 */
const POST_FLOOR = 10;

/** 태그를 그린 횟수의 기본값(사용자 지정 2026-10-12: 10 -> 5). 게시물 20장대 작가는 한
 *  태그를 10번 그리기 어렵다. 태그(general) 축의 집계표도 5회부터 담아 다시 구웠다 -
 *  그 축의 바닥(`/state` 의 `min_count`)이 이 값보다 높으면 `resetNums()` 가 바닥을 쓴다. */
function tagDefaults() {
  return {minCount: 5, minPosts: POST_FLOOR};
}

const fmt = n => Number(n || 0).toLocaleString('en-US');

/** 0~1 을 사람이 읽는 비중으로. 작을수록 자릿수를 늘린다 - `0%` 로 뭉개면
 *  "안 그린다" 와 "드물게 그린다" 가 같아 보인다. */
export function pctText(value) {
  const v = Math.max(0, Number(value) || 0) * 100;
  if (v <= 0) return '0%';
  if (v < 1) return '<1%';
  return v < 10 ? `${v.toFixed(1)}%` : `${Math.round(v)}%`;
}

export function createArtistSearchPanel({
  document: doc,
  escHtml,
  showToast,
  getJson,
  postJson,
  // 조건이 바뀔 때마다 `{stack, order, thumbs}` 또는 `null`(비었음)을 준다.
  // ⚠️ 여기서 **목록을 그리지 않는다** - 격자가 그린다(사용자 지정 2026-09-19).
  onQuery = null,
  // [닫기] - 판을 접고 보던 자리로 돌려놓는다(조건은 안 지운다).
  onClose = null,
  // 결과가 바뀔 때마다 한 번. 바깥이 상태줄을 다시 쓴다.
  onUpdate = null,
  // 지금 격자가 보는 썸네일 모드. [썸네일 있음] 의 판정이 그 모드의 그림으로 한다.
  getThumbMode = () => '',
}) {
  const el = doc.createElement('div');
  el.className = 'asx';
  el.innerHTML = `
    <div class="asx-head">
      <span class="asx-title">아티스트 검색</span>
      <span class="asx-count"></span>
      <span class="asx-spacer"></span>
      <div class="asx-seg asx-thumbs" data-asx-seg="thumbs">
        ${THUMBS.map(([v, label, tip]) => `<button type="button" data-asx-thumbs="${v}" title="${escHtml(tip)}">${escHtml(label)}</button>`).join('')}
      </div>
      <button type="button" class="asx-btn" data-asx-act="close"
              title="검색을 닫고 보던 자리로 돌아갑니다">닫기</button>
      <button type="button" class="asx-btn" data-asx-act="reset" title="단계를 모두 지웁니다">지우기</button>
    </div>
    <div class="asx-body rctl-fold-body">
      <div class="asx-stack" role="list"></div>
      <div class="asx-form">
        <div class="asx-seg asx-kinds" data-asx-seg="kind">
          ${KINDS.map(([value, label]) => `<button type="button" data-asx-kind="${value}">${escHtml(label)}</button>`).join('')}
        </div>
        <div class="asx-main">
          <div class="asx-tag">
            <div class="asx-input-wrap">
              <input class="asx-input" type="text" spellcheck="false" autocomplete="off">
              <div class="asx-sugg" hidden></div>
            </div>
          </div>
          <div class="asx-rating" hidden>
            <div class="asx-seg" data-asx-seg="ratings">
              ${RATING_SETS.map(([v, label]) => `<button type="button" data-asx-ratings="${v}">${escHtml(label)}</button>`).join('')}
            </div>
            <div class="asx-seg" data-asx-seg="mode">
              <button type="button" data-asx-mode="count">개수</button>
              <button type="button" data-asx-mode="ratio">비중</button>
            </div>
          </div>
          <!-- 문턱과 단추가 **입력칸과 한 줄**이다(사용자 지정 2026-09-19).
               판이 그만큼 낮아져 아래 격자가 더 보인다. 덤으로 자동완성 목록이
               덮을 것이 없어진다 - 누르는 것이 전부 목록 **위**에 모이기 때문이다
               (전에는 [추가]가 목록에 깔려 영영 안 눌렸다). -->
          <div class="asx-nums">
            <label class="asx-num" data-asx-for="count"><span>count ≥</span>
              <input class="asx-n" type="number" min="0" step="1" data-asx-num="count"></label>
            <label class="asx-num" data-asx-for="ratio" hidden><span>비중 ≥</span>
              <input class="asx-n" type="number" min="0" max="100" step="1" data-asx-num="ratio"><span class="asx-unit">%</span></label>
            <label class="asx-num"><span>post ≥</span>
              <input class="asx-n" type="number" min="0" step="1" data-asx-num="posts"></label>
          </div>
          <button type="button" class="asx-btn primary" data-asx-act="add">추가</button>
          <button type="button" class="asx-btn" data-asx-act="refresh"
                  title="쌓인 단계 전부에 지금 문턱을 얹고 다시 검색합니다">갱신</button>
        </div>
      </div>
      <div class="asx-seg asx-orders" data-asx-seg="order">
        ${ORDERS.map(([v, label, tip]) => `<button type="button" data-asx-order="${v}" title="${escHtml(tip)}">${escHtml(label)}</button>`).join('')}
      </div>
      <div class="asx-note"></div>
    </div>`;

  const headCountEl = el.querySelector('.asx-count');
  const stackEl = el.querySelector('.asx-stack');
  const formEl = el.querySelector('.asx-form');
  const tagBoxEl = el.querySelector('.asx-tag');
  const ratingBoxEl = el.querySelector('.asx-rating');
  const inputEl = el.querySelector('.asx-input');
  const suggEl = el.querySelector('.asx-sugg');
  const noteEl = el.querySelector('.asx-note');
  const addBtn = el.querySelector('[data-asx-act="add"]');
  const refreshBtn = el.querySelector('[data-asx-act="refresh"]');
  const numEls = {
    count: el.querySelector('[data-asx-num="count"]'),
    ratio: el.querySelector('[data-asx-num="ratio"]'),
    posts: el.querySelector('[data-asx-num="posts"]'),
  };
  const numWrap = {
    count: el.querySelector('[data-asx-for="count"]'),
    ratio: el.querySelector('[data-asx-for="ratio"]'),
  };

  let packState = null;      // /state 응답 - `missing` 이면 판이 통째로 잠긴다
  let axesReady = new Set(); // 이 팩이 실제로 담은 축. 나머지 갈래는 스스로 잠긴다.
  // 축마다의 **셀 수 있는 가장 낮은 횟수**. 집계로 담은 축(general)만 1보다 크다.
  let axisFloor = new Map();
  let stack = [];            // 서버가 받아 준 depth 만 쌓인다
  let order = 'wilson';
  let thumbs = 'has';        // 사용자 지정: 기본값은 썸네일 있음
  // 처음 열리는 갈래는 **태그**다(사용자 지정 2026-10-12 - 전에는 작품이었다).
  let kind = DEFAULT_KIND;
  let ratingsPick = 'e';
  let ratingMode = 'count';
  let steps = [];
  let total = 0;
  // 범위 밖까지 센 수. 서버가 범위를 걸었을 때만 온다(모두면 null).
  let totalAll = null;
  let busy = false;
  let seq = 0;               // 늦게 온 응답이 새 결과를 덮지 않게
  let suggSeq = 0;
  let suggTimer = null;
  let suggRows = [];
  let suggFor = '';   // 보이는 후보가 답한 글자 - 새 답을 기다리는 동안에는 앞 후보를 확정하지 않는다.
  // 방향키로 고른 줄. -1 = 아무것도 안 골랐다.
  // ⚠️ **첫 줄을 미리 고르지 않는다.** 그러면 Enter 가 사용자가 안 고른 것을 꽂는다
  //    (메인 프롬프트에서 `pig` 가 `pigeon-toed` 로 바뀐 그 자리다 - 사용자 제보).
  let suggActive = -1;

  const kindLabel = value => (KINDS.find(([v]) => v === value) || [, value])[1];
  const kindHint = value => (KINDS.find(([v]) => v === value) || [, , ''])[2];
  /** 갈래를 쓸 수 있는가. 등급은 팩만 있으면 늘 된다(축이 아니라 행의 속성이다). */
  const kindUsable = value => (value === 'rating' ? true : axesReady.has(value));

  // ── 화면 그리기 ───────────────────────────────────────────────────────

  function stepLabel(step) {
    if (step.kind === 'tag') return step.tag;
    const set = (step.ratings || []).join('+');
    return step.mode === 'ratio'
      ? `rating:${set} ${Math.round((step.min_ratio || 0) * 100)}%`
      : `rating:${set} ≥${fmt(step.min_count)}`;
  }

  function paintStack() {
    if (!stack.length) {
      stackEl.innerHTML = '<span class="asx-stack-empty">조건을 하나 넣어 시작하세요.</span>';
      return;
    }
    stackEl.innerHTML = stack.map((step, i) => {
      const passed = steps[i]?.passed;
      const count = passed === undefined ? '' : `<b>${fmt(passed)}</b>`;
      return `<button type="button" class="asx-chip" role="listitem" data-asx-depth="${i}"
        title="여기까지만 남기고 뒤를 지웁니다">${escHtml(stepLabel(step))}${count}</button>`;
    }).join('<span class="asx-chip-arrow">›</span>');
  }

  function paintCount() {
    headCountEl.textContent = stack.length ? `${fmt(total)}명` : '';
    // 범위에 걸러진 수가 있으면 말풍선으로만 알린다 - 줄에 글자를 늘리지 않는다.
    headCountEl.title = stack.length && totalAll !== null && totalAll > total
      ? `썸네일 있는 작가 ${fmt(total)}명 · 모두 ${fmt(totalAll)}명` : '';
  }

  function paintForm() {
    const tagMode = isTagKind(kind);
    tagBoxEl.hidden = !tagMode;
    ratingBoxEl.hidden = tagMode;
    const isRatio = kind === 'rating' && ratingMode === 'ratio';
    numWrap.count.hidden = isRatio;
    numWrap.ratio.hidden = !isRatio;
    inputEl.placeholder = kindHint(kind);
    const floor = isTagKind(kind) ? floorOf(kind) : 1;
    numWrap.count.querySelector('span').textContent = floor > 1
      ? `count ≥ ${floor}+` : 'count ≥';
    numWrap.count.title = floor > 1
      ? `${kindLabel(kind)} 축은 집계표라 ${floor}회 이상만 셉니다.` : '';
    // 세그먼트 다섯 - 각각 제 `data-asx-<이름>` 을 읽어 고른 것에 불을 켠다.
    for (const [seg, attr, on] of [['kind', 'asxKind', kind],
                                   ['ratings', 'asxRatings', ratingsPick],
                                   ['mode', 'asxMode', ratingMode],
                                   ['order', 'asxOrder', order],
                                   ['thumbs', 'asxThumbs', thumbs]]) {
      el.querySelectorAll(`[data-asx-seg="${seg}"] button`).forEach(btn => {
        btn.classList.toggle('is-on', btn.dataset[attr] === on);
      });
    }
    // 이 팩에 없는 축은 **잠근다**(고장이 아니다 - 담은 것이 다를 뿐).
    el.querySelectorAll('[data-asx-kind]').forEach(btn => {
      const value = btn.dataset.asxKind;
      const usable = kindUsable(value);
      btn.classList.toggle('is-off', !usable);
      btn.title = usable ? `${kindLabel(value)} 로 좁힙니다`
        : `${kindLabel(value)} 축은 이 색인에 없습니다`;
    });
    const full = stack.length >= MAX_DEPTH;
    addBtn.disabled = full || !kindUsable(kind);
    // 쌓인 것이 없으면 갱신할 것도 없다.
    refreshBtn.disabled = busy || !stack.length;
    formEl.classList.toggle('is-busy', busy);
    formEl.classList.toggle('is-full', full);
  }

  /** 이 갈래가 셀 수 있는 가장 낮은 횟수. 집계표로 담은 축만 1보다 크다. */
  const floorOf = value => Math.max(1, Number(axisFloor.get(value)) || 1);

  function resetNums() {
    const defaults = tagDefaults();
    const floor = isTagKind(kind) ? floorOf(kind) : 1;
    // ⚠️ 입력칸의 바닥을 안 잡아 주면 사용자가 바닥보다 낮은 값을 넣고 **조용히 바닥의 답**을
    //    본다(집계표는 그 아래를 못 센다 - 지금 태그 축의 바닥은 5 다).
    numEls.count.min = String(floor);
    numEls.count.value = String(Math.max(defaults.minCount, floor));
    numEls.ratio.value = '45';
    numEls.posts.min = String(POST_FLOOR);
    numEls.posts.value = String(defaults.minPosts);
  }

  function note(text, kindName = '') {
    noteEl.textContent = text || '';
    noteEl.className = `asx-note${kindName ? ` is-${kindName}` : ''}`;
  }

  /** 결과에 딸린 한 줄. 판 자신의 셈과 격자가 받아 온 셈이 **같은 말**을 하게 한 곳에 둔다.
   *  ⚠️ 범위 탓의 0 은 따로 말한다 - "문턱을 낮춰 보세요" 라고 하면 낮춰도 그대로다. */
  function resultNote() {
    const floored = steps.find(s => s.min_count_floor);
    return !total ? (totalAll ? `썸네일이 있는 작가가 없습니다 - [모두] 에는 ${fmt(totalAll)}명입니다.`
                              : '조건이 너무 좁습니다 - 문턱을 낮춰 보세요.')
      : floored ? `이 축은 ${floored.min_count_floor}회 이상만 셉니다 `
                  + `(${floored.min_count_asked} -> ${floored.min_count}).`
      : stack.length >= MAX_DEPTH ? `${MAX_DEPTH}단계까지입니다.` : '';
  }

  /** 지금 조건 - 격자가 받아 가는 모양 그대로. 범위(`thumbs`)도 조건이다. */
  function currentQuery() {
    return stack.length ? {stack: stack.map(step => ({...step})), order, thumbs} : null;
  }

  // ── 서버 ──────────────────────────────────────────────────────────────

  /** `candidate` 를 끝에 붙여 본다. 서버가 받아 주면 그때 `stack` 이 된다. */
  async function run(nextStack, {commit = true, keepNums = false} = {}) {
    if (!nextStack.length) {
      stack = []; steps = []; total = 0; totalAll = null;
      paintStack(); paintCount(); paintForm(); note('');
      onQuery?.(null);
      onUpdate?.();
      return true;
    }
    const mine = ++seq;
    busy = true;
    paintForm();
    let data = null;
    try {
      // ⚠️ 여기서는 **셈만 한다**(`limit: 1`). 목록은 격자가 제 쪽수만큼 따로
      //    받아 간다 - 같은 것을 두 번 그리면 둘이 어긋나 보인다.
      // ⚠️ 범위와 모드를 **격자와 똑같이** 싣는다 - 안 그러면 칩의 수와 격자의 쪽수가 갈린다.
      data = await postJson('/api/artist-affinity/search',
                            {stack: nextStack, order, thumbs, thumb_mode: getThumbMode(), limit: 1});
    } catch (error) {
      if (mine !== seq) return false;
      busy = false; paintForm();
      note(`검색에 실패했습니다 — ${error.message}`, 'bad');
      return false;
    }
    if (mine !== seq) return false;
    busy = false;
    if (data?.state === 'unknown_tag') {
      paintForm();
      note(`색인에 없는 낱말입니다: ${data.tag}`, 'bad');
      return false;
    }
    if (data?.state && data.state !== 'ready') {
      paintForm();
      note(`검색을 쓸 수 없습니다 — ${data.reason || data.state}`, 'bad');
      return false;
    }
    if (commit) stack = nextStack;
    steps = data.steps || [];
    total = Number(data.total || 0);
    totalAll = data.total_all === undefined ? null : Number(data.total_all);
    paintStack(); paintCount(); paintForm();
    note(resultNote());
    // ⚠️ 갱신 뒤에는 칸을 되돌리지 않는다 - 방금 사용자가 넣은 값이 곧 지금
    //    stack 의 값이라, 기본값으로 되돌리면 화면과 조건이 어긋나 보인다.
    if (!keepNums) resetNums();
    // 조건이 정해졌다 - 목록은 **격자가** 받아 간다(사용자 지정 2026-09-19).
    onQuery?.(currentQuery());
    onUpdate?.();
    return true;
  }

  /** 지금 칸의 값. ⚠️ `min` 속성은 **타자를 막지 않는다** - 여기서 한 번 더 건다.
   *
   *  ⚠️ 누른 값은 **칸에 돌려쓴다**. 안 그러면 칸에는 1 이 남고 답은 하한의 답이라
   *     화면과 조건이 어긋나 보인다(실측: 1을 치고 갱신하니 9,464명 그대로였다).
   */
  function currentThresholds() {
    const minPosts = Math.max(Number(numEls.posts.value) || 0, POST_FLOOR);
    if (numEls.posts.value !== String(minPosts)) numEls.posts.value = String(minPosts);
    return {minPosts, minCount: Math.max(Number(numEls.count.value) || 0, 0)};
  }

  function buildStep() {
    const {minPosts} = currentThresholds();
    if (isTagKind(kind)) {
      const tag = inputEl.value.trim();
      if (!tag) { note(`${kindLabel(kind)} 를 적어 주세요.`, 'bad'); inputEl.focus(); return null; }
      // ⚠️ 축은 **화면이 정한다**(고른 갈래 그대로). 서버가 추정하게 두면 같은
      //    낱말이 두 축에 있을 때 사용자가 안 고른 쪽이 잡힌다.
      return {kind: 'tag', tag, axis: kind,
              min_count: currentThresholds().minCount, min_posts: minPosts};
    }
    const ratings = ratingsPick.split('+');
    if (ratingMode === 'ratio') {
      const pct = Math.min(Math.max(Number(numEls.ratio.value) || 0, 0), 100);
      return {kind: 'rating', ratings, mode: 'ratio', min_ratio: pct / 100, min_posts: minPosts};
    }
    return {kind: 'rating', ratings, mode: 'count',
            min_count: currentThresholds().minCount, min_posts: minPosts};
  }

  /** 쌓인 단계 **전부**에 지금 문턱을 얹고 다시 돌린다(사용자 지정).
   *
   *  ⚠️ 비중으로 건 등급 단계는 `min_count` 를 안 쓴다 - 거기에 얹으면 화면에는
   *     안 보이는 값이 조용히 바뀐다. 그 단계는 `min_posts` 만 갈아 준다.
   */
  async function refreshStack() {
    if (busy || !stack.length || packState?.state !== 'ready') return;
    const {minPosts, minCount} = currentThresholds();
    const next = stack.map(step => {
      const out = {...step, min_posts: minPosts};
      if (step.kind === 'rating' && step.mode === 'ratio') return out;
      return {...out, min_count: minCount};
    });
    note('');
    await run(next, {keepNums: true});
  }

  async function addDepth() {
    if (busy || packState?.state !== 'ready') return;
    if (stack.length >= MAX_DEPTH) { note(`${MAX_DEPTH}단계까지입니다.`, 'bad'); return; }
    if (!kindUsable(kind)) { note(`${kindLabel(kind)} 축은 이 색인에 없습니다.`, 'bad'); return; }
    const step = buildStep();
    if (!step) return;
    note('');
    const ok = await run([...stack, step]);
    if (ok) { inputEl.value = ''; closeSugg(); }
  }

  // ── 자동완성 ──────────────────────────────────────────────────────────
  //  ⚠️ 목록은 **`mousedown` 을 막아** 고른다. 안 그러면 누르는 순간 입력칸이 초점을
  //     잃고 `blur` 가 목록을 닫아 클릭이 허공에 떨어진다(이 저장소의 단골 함정).

  function closeSugg() {
    // ⚠️ 닫기만 하면 **예약된 조회가 뒤늦게 다시 연다**(실측: [추가] 를 누른 뒤에도
    //    목록이 남아 있었다). 시계와 답 둘 다 무효로 만든다.
    if (suggTimer) { clearTimeout(suggTimer); suggTimer = null; }
    suggSeq += 1;
    suggEl.hidden = true;
    suggEl.innerHTML = '';
    suggRows = [];
    suggActive = -1;
  }

  function paintSugg() {
    if (!suggRows.length) { closeSugg(); return; }
    // 목록이 새로 오면 고른 줄은 푼다 - 단, **정확히 친 것**이 목록에 있으면 그것만
    // 미리 고른다(그 Enter 는 어차피 그 낱말로 갈 것이라 놀랄 일이 없다).
    const typed = inputEl.value.trim().toLowerCase();
    suggActive = suggRows.findIndex(row => String(row.tag).toLowerCase() === typed);
    // 오른쪽 숫자는 **그 태그가 달린 게시물 수**다(사용자 지정). 축은 고른 갈래라
    // 여기 다시 적지 않는다 - 좁은 칸에서는 숫자가 훨씬 쓸모 있다.
    suggEl.innerHTML = suggRows.map((row, i) => `
      <button type="button" data-asx-sugg="${i}"${i === suggActive ? ' class="is-on"' : ''}><span>${escHtml(row.tag)}</span><em>${fmt(row.posts)}</em></button>`).join('');
    suggEl.hidden = false;
  }

  /** 고른 줄에만 표시를 옮긴다. innerHTML 을 다시 쓰지 않는다 - 다시 쓰면 스크롤이
   *  맨 위로 튀어 방금 고른 줄이 화면 밖으로 나간다. */
  function paintSuggActive() {
    const nodes = suggEl.querySelectorAll('[data-asx-sugg]');
    nodes.forEach((node, i) => node.classList.toggle('is-on', i === suggActive));
    if (suggActive >= 0) nodes[suggActive]?.scrollIntoView({block: 'nearest'});
  }

  /** 방향키. 끝에서 한 번 더 누르면 **아무것도 안 고른 상태**를 거쳐 반대편으로 간다
   *  - 친 글자 그대로 보내고 싶을 때 돌아올 자리가 있어야 한다. */
  function moveSugg(delta) {
    const n = suggRows.length;
    if (!n) return;
    const next = suggActive + delta;
    suggActive = next < -1 ? n - 1 : next >= n ? -1 : next;
    paintSuggActive();
  }

  function scheduleSuggest() {
    if (suggTimer) clearTimeout(suggTimer);
    const value = inputEl.value.trim();
    if (value.length < 2 || !isTagKind(kind)) { closeSugg(); return; }
    const axis = kind;
    suggTimer = setTimeout(async () => {
      suggTimer = null;
      const mine = ++suggSeq;
      let data = null;
      try {
        data = await getJson(`/api/artist-affinity/suggest?q=${encodeURIComponent(value)}`
                             + `&axis=${encodeURIComponent(axis)}`);
      } catch (_) { return; }
      if (mine !== suggSeq || value !== inputEl.value.trim()) return;
      suggFor = value;
      suggRows = data?.rows || [];
      paintSugg();
    }, 160);
  }

  // ── 손잡이 ────────────────────────────────────────────────────────────

  el.addEventListener('click', event => {
    const act = event.target.closest('[data-asx-act]')?.dataset.asxAct;
    if (act === 'reset') { void run([]); note(''); return; }
    // 조건은 그대로 두고 판만 닫는다 - 다시 켜면 그 조건이 그대로 걸린다.
    if (act === 'close') { onClose?.(); return; }
    if (act === 'add') { void addDepth(); return; }
    if (act === 'refresh') { void refreshStack(); return; }

    const kindBtn = event.target.closest('[data-asx-kind]');
    if (kindBtn) {
      kind = kindBtn.dataset.asxKind;
      closeSugg();
      inputEl.value = '';
      paintForm(); resetNums();
      if (!kindUsable(kind)) { note(`${kindLabel(kind)} 축은 이 색인에 없습니다.`, 'bad'); return; }
      note('');
      if (isTagKind(kind)) inputEl.focus();
      return;
    }
    const ratingsBtn = event.target.closest('[data-asx-ratings]');
    if (ratingsBtn) { ratingsPick = ratingsBtn.dataset.asxRatings; paintForm(); return; }
    const modeBtn = event.target.closest('[data-asx-mode]');
    if (modeBtn) { ratingMode = modeBtn.dataset.asxMode; paintForm(); resetNums(); return; }

    const orderBtn = event.target.closest('[data-asx-order]');
    if (orderBtn) {
      const next = orderBtn.dataset.asxOrder;
      if (next === order) return;
      order = next;
      paintForm();
      // 정렬만 바뀌었으니 depth 는 그대로다 - 같은 stack 을 다시 던진다.
      if (stack.length) void run(stack);
      return;
    }

    const thumbsBtn = event.target.closest('[data-asx-thumbs]');
    if (thumbsBtn) {
      const next = thumbsBtn.dataset.asxThumbs;
      if (next === thumbs) return;
      thumbs = next;
      paintForm();
      // 범위만 바뀌었다 - 같은 stack 을 다시 센다. 문턱 칸은 사용자가 쳐 둔 그대로 둔다.
      if (stack.length) void run(stack, {keepNums: true});
      return;
    }

    const chip = event.target.closest('[data-asx-depth]');
    if (chip) {
      // 칩을 누르면 **거기까지만** 남는다. 마지막 칩이면 그 단계를 뺀다(뒤로 가기).
      const at = Number(chip.dataset.asxDepth);
      const next = at === stack.length - 1 ? stack.slice(0, at) : stack.slice(0, at + 1);
      void run(next);
      return;
    }

  });

  // 자동완성 목록은 **mousedown 에서** 고른다(초점을 잃기 전에).
  suggEl.addEventListener('mousedown', event => {
    const btn = event.target.closest('[data-asx-sugg]');
    if (!btn) return;
    event.preventDefault();
    // 눌린 줄은 **보이는 그 줄**이다 - 새 답을 기다리는 중이어도 막지 않는다(Enter 와 다르다: 그쪽은 안 보고 누른다).
    const row = suggRows[Number(btn.dataset.asxSugg)];
    if (!row) return;
    inputEl.value = row.tag;
    closeSugg();
    inputEl.focus();
  });

  /** 지금 고른 줄을 칸에 앉힌다. 고른 것이 없으면 아무것도 안 한다.
   *  @returns {boolean} 앉혔는가 */
  function takeSugg() {
    if (suggEl.hidden || suggFor !== inputEl.value.trim()) return false;
    // 하나뿐이면 고른 것으로 친다(예전부터 그랬다 - 고를 여지가 없다).
    const at = suggActive >= 0 ? suggActive : (suggRows.length === 1 ? 0 : -1);
    const row = suggRows[at];
    if (!row) return false;
    inputEl.value = row.tag;
    closeSugg();
    return true;
  }

  inputEl.addEventListener('input', scheduleSuggest);
  inputEl.addEventListener('keydown', event => {
    // ⚠️ 한글 조합 중의 Enter 는 **글자를 확정하는 Enter** 다 - 여기서 가로채면
    //    조합이 끊긴다. 태그는 영문이지만 칸은 아무 글자나 받는다.
    if (event.isComposing || event.keyCode === 229) return;
    if ((event.key === 'ArrowDown' || event.key === 'ArrowUp') && !suggEl.hidden) {
      event.preventDefault();
      moveSugg(event.key === 'ArrowDown' ? 1 : -1);
      return;
    }
    if (event.key === 'Enter') {
      event.preventDefault();
      // 목록에서 고른 것이 있으면 **그것을** 넣고 바로 검색한다(사용자 제보
      // 2026-09-20: 고를 길이 마우스뿐이라 Enter 로 빨리 못 찾았다).
      takeSugg();
      void addDepth();
      return;
    }
    if (event.key === 'Escape' && !suggEl.hidden) {
      event.preventDefault();
      event.stopPropagation();
      closeSugg();
    }
  });
  inputEl.addEventListener('blur', () => { setTimeout(closeSugg, 0); });

  el.querySelectorAll('.asx-n').forEach(input => {
    input.addEventListener('keydown', event => {
      if (event.key !== 'Enter') return;
      event.preventDefault();
      // 문턱 칸에서 Enter = 방금 고친 값을 **쌓인 것에 얹는다**. 새 단계를 넣는
      // 중이면(태그를 적어 두었으면) 그쪽이 먼저다.
      if (isTagKind(kind) && inputEl.value.trim()) { void addDepth(); return; }
      if (stack.length) { void refreshStack(); return; }
      void addDepth();
    });
  });

  // ── 바깥에서 부르는 것 ────────────────────────────────────────────────

  async function ensureState() {
    if (packState) return packState;
    try { packState = await getJson('/api/artist-affinity/state'); }
    catch (error) { packState = {state: 'missing', reason: error.message}; }
    const ready = packState?.state === 'ready';
    el.classList.toggle('is-missing', !ready);
    if (!ready) {
      note('검색 색인(artist_tag_affinity.naiapack)이 없습니다.', 'bad');
      paintForm();
      return packState;
    }
    // ⚠️ 어느 축이 있는지는 **서버가 말한다**. 화면에 박아 두면 팩을 바꿨을 때
    //    있지도 않은 갈래가 열려 있고, 누르면 그제야 400 이 난다.
    axesReady = new Set(Object.keys(packState.axes || {}));
    axisFloor = new Map(Object.entries(packState.axes || {})
      .map(([name, info]) => [name, Number(info?.min_count) || 1]));
    if (!kindUsable(kind)) {
      kind = FALLBACK_KINDS.find(kindUsable) || 'rating';
    }
    paintForm();
    resetNums();
    return packState;
  }

  paintStack();
  paintForm();
  resetNums();

  return {
    el,
    ensureState,
    /** 접혔을 때 판이 보여 줄 요약 줄. */
    summary: () => (stack.length
      ? [stack.map(stepLabel).join(' › '), `${fmt(total)}명`]
      : []),
    /** 지금 조건. 격자가 쪽을 넘길 때마다 쓴다. */
    query: currentQuery,
    /** 격자가 받아 온 셈으로 칩 · 머리의 수를 맞춘다.
     *
     *  ⚠️ [썸네일 있음] 의 수는 **썸네일 모드 · 백엔드**에 따라 달라진다. 그것들이 바뀌면
     *     격자는 제 길로 다시 받아 오지만 판은 모른다 - 여기서 받지 않으면 칩과 `N명` 이
     *     옛 모드의 수로 남는다. 조건이 **지금 판의 것과 같을 때만** 받는다.
     *  ⚠️ 수가 그대로면 아무것도 안 건드린다 - 쪽을 넘길 때마다 판의 안내(예: 색인에 없는
     *     낱말)를 지우면 안 된다. */
    syncCounts: meta => {
      if (busy || !meta || JSON.stringify(meta.query) !== JSON.stringify(currentQuery())) return;
      const nextSteps = meta.steps || [];
      const nextTotal = Number(meta.total || 0);
      const nextAll = meta.total_all === undefined ? null : Number(meta.total_all);
      if (nextTotal === total && nextAll === totalAll
          && JSON.stringify(nextSteps) === JSON.stringify(steps)) return;
      steps = nextSteps; total = nextTotal; totalAll = nextAll;
      paintStack(); paintCount();
      note(resultNote());
      onUpdate?.();
    },
    isReady: () => packState?.state === 'ready',
    focus: () => { if (isTagKind(kind) && kindUsable(kind)) inputEl.focus(); },
    reset: () => { void run([]); },
    /** 저장해 둔 조건을 다시 건다(창을 닫았다 연 뒤 - 랜덤 풀이 쥔 검색 · 사용자 지정 2026-11-04).
     *  정렬 · 범위도 그 조건대로. 서버가 받아 주면 `onQuery` 로 격자에 걸린다. */
    restore: async query => {
      if (!query || !Array.isArray(query.stack) || !query.stack.length) return false;
      order = ['wilson', 'posts', 'count'].includes(query.order) ? query.order : 'wilson';
      thumbs = query.thumbs === 'all' ? 'all' : 'has';
      paintForm();
      return run(query.stack.map(step => ({...step})), {keepNums: true});
    },
    destroy: () => { seq += 1; suggSeq += 1; if (suggTimer) clearTimeout(suggTimer); el.remove(); },
  };
}
