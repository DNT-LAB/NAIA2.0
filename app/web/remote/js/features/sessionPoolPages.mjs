/**
 * 세션 풀(랜덤 와일드카드)의 줄을 보이는 만큼만 받는다 - Find [풀] 탭과 세션 와일드카드 창이 함께 쓴다.
 *
 * 풀은 1만 명을 넘을 수 있다. 예전에는 상태가 바뀔 때마다 전부(5MB 남짓) 다시 받아 한꺼번에 그려, 생성할 때마다
 * 화면이 멈췄다(제보 2026-12-30). 이제 첫 쪽만 받고 목록 끝에 닿으면 이어 받는다. 검색 · 정렬은 서버가 한다.
 *
 * info = GET /api/character-viewer/session-pool 의 머리 정보 + `members`(지금까지 받은 줄) · `total`(조건에 맞는 수).
 */
export const POOL_PAGE = 60;
const PICKS_KEEP = 600;            // '뽑힌 수' 차례는 뽑힐 때마다 다시 받는다 - 기록이 500개까지라 그 아래는 모두 0회다

const idOf = (group, character) => `${group}\u0000${character}`;

/** 받아 둔 줄에 뽑힌 수 · 숨김만 새로 적는다. */
function remark(members, marks) {
  const picks = new Map((marks?.picks || []).map(([group, character, number]) => [idOf(group, character), number]));
  const hidden = new Set((marks?.hidden || []).map(([group, character]) => idOf(group, character)));
  return members.map(member => {
    const id = idOf(member.group, member.character);
    return {...member, picks: picks.get(id) || 0, hidden: hidden.has(id)};
  });
}

export function createSessionPoolPages({fetch: fetchFn = (...args) => globalThis.fetch(...args), query = () => ({})} = {}) {
  let info = null;
  let seq = 0;
  let asked = '';                  // 지금 줄을 받은 조건 - 바뀌면 첫 쪽부터
  let moreFor = 0;                 // 이어 받는 중인 번호(0 = 아님)
  let pending = null;              // 첫 쪽(다시 받기)이 오는 중

  async function read(params) {
    try {
      const res = await fetchFn(`/api/character-viewer/session-pool?${new URLSearchParams(params)}`, {cache: 'no-store'});
      const data = await res.json().catch(() => ({}));
      return res.ok ? data : {active: false};
    } catch (_) {
      return {active: false};
    }
  }

  const conditions = () => Object.fromEntries(Object.entries(query()).filter(([, value]) => value));

  async function reload({rows = true, grow = false} = {}) {
    const mine = ++seq;
    moreFor = 0;
    const where = conditions();
    const key = JSON.stringify(where);
    let kept = rows && key === asked ? (info?.members || []).length : 0;
    if (kept > POOL_PAGE && !grow) {
      // 많이 펼쳤다 - 풀이 그대로면 줄은 두고 표시만 고친다(생성할 때마다 펼친 만큼 다시 받지 않게).
      const head = await read({...where, limit: 0, marks: true});
      if (mine !== seq) return false;
      if (head.active && head.rev === info.rev) {
        info = {...head, members: remark(info.members, head.marks)};
        return true;
      }
      if (head.key !== info.key) kept = 0;          // 다른 풀이다 - 첫 쪽부터
      else if (where.sort === 'picks') kept = Math.min(kept, PICKS_KEEP);
    }
    const next = await read({...where, limit: rows ? Math.max(POOL_PAGE, kept + (grow ? POOL_PAGE : 0)) : 0});
    if (mine !== seq) return false;
    asked = rows ? key : '';
    info = next;
    return true;
  }

  return {
    get info() { return info; },
    /** 다시 받는다. rows = false 면 머리 정보만(풀 탭을 보고 있지 않을 때). grow = 펼친 것보다 한 쪽 더.
     *  늦게 온 옛 답이면 false. */
    load(options) {
      const run = reload(options).finally(() => { if (pending === run) pending = null; });
      pending = run;
      return run;
    },
    /** 다음 쪽을 이어 붙인다. 그사이 풀이 바뀌었으면(rev) 처음부터 다시 받는다. 바뀐 것이 없으면 false. */
    async more() {
      // 새 조건의 첫 쪽이 오는 중이면 기다린다 - 옛 목록을 이어 받으면 그 첫 쪽이 늦은 답으로 버려진다.
      const before = asked;
      while (pending) await pending;
      if (asked !== before) return false;
      const have = (info?.members || []).length;
      if (moreFor || !info?.active || !asked || have >= Number(info.total || 0)) return false;
      const mine = moreFor = ++seq;
      const next = await read({...JSON.parse(asked), limit: POOL_PAGE, offset: have});
      if (mine !== seq) return false;
      moreFor = 0;
      const seen = new Set(info.members.map(member => idOf(member.group, member.character)));
      const fresh = (next.members || []).filter(member => !seen.has(idOf(member.group, member.character)));
      if (!next.active || next.rev !== info.rev || !fresh.length) return this.load({grow: true});
      info = {...next, members: info.members.concat(fresh)};
      return true;
    },
  };
}

/** 목록 끝에 닿았는가(한 쪽이 창보다 짧아 스크롤이 없을 때도). */
export const nearListEnd = list => !!list && list.clientHeight > 0
  && list.scrollTop + list.clientHeight >= list.scrollHeight - 160;
