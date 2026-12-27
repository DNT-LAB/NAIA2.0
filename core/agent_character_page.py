"""The character page of one CLI session: the answer of `characters --page` as a grid of pictures, where the user can choose some.

The grid is the agent's last question: a new one replaces it on the open page. What the user chooses is kept in the session
file, so `characters --picked` finds it even after the server ended. The page starts no generation and changes nothing of
the app. If the picture pack is on no NAIA folder of this PC, the server downloads it while the page is already usable
(the user wants that without a question; see NO_APPROVAL in core.agent_setup). The page has its own key.
"""
from __future__ import annotations

import json
from pathlib import Path
import threading
import time
from typing import Any

SEEN = 15    # seconds after its last question that a page still counts as open
STEP = 60    # characters per request
MOST = 50    # characters that can be handed over at once

HTML = """<!DOCTYPE html>
<html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>NAIA CLI 캐릭터</title><link rel="stylesheet" href="/characters.css"></head>
<body>
<header><h1>캐릭터</h1><div id="asked"></div><span id="count" class="dim"></span><span id="pack" class="dim" role="status"></span></header>
<p id="notice" role="status" hidden></p>
<main><section aria-label="캐릭터 목록"><div id="grid"></div><p id="end" class="dim" role="status"></p></section>
<aside aria-label="고른 캐릭터의 내용"><div id="large"></div><h2 id="name"></h2><p id="work" class="dim"></p>
<p id="prompt"></p><button id="copy" type="button" hidden>프롬프트 복사</button><p id="copied" class="dim" role="status"></p></aside></main>
<footer><span id="chosen" role="status"></span><button id="clear" type="button">선택 지우기</button>
<button id="send" type="button">고른 캐릭터를 에이전트에게 전하기</button></footer>
<script src="/characters.js"></script></body></html>
"""

CSS = """:root{color-scheme:dark;--bg:#16181c;--panel:#1f2227;--line:#33373e;--text:#e6e8eb;--dim:#9aa1ab;--on:#5b9dff}
*{box-sizing:border-box}
[hidden]{display:none!important}
body{margin:0;min-height:100vh;display:flex;flex-direction:column;background:var(--bg);color:var(--text);font:14px/1.5 "Pretendard","Malgun Gothic",system-ui,sans-serif}
header,footer{position:sticky;z-index:2;display:flex;flex-wrap:wrap;gap:6px 10px;align-items:center;padding:10px 18px;background:var(--panel)}
header{top:0;border-bottom:1px solid var(--line)}
footer{bottom:0;border-top:1px solid var(--line)}
h1{margin:0;font-size:15px}
.dim{color:var(--dim);font-size:13px}
#asked{display:flex;flex-wrap:wrap;gap:6px}
.chip{padding:1px 10px;border:1px solid #4a4f58;border-radius:12px;background:#2a2e35;font-size:13px;overflow-wrap:anywhere}
#pack{margin-left:auto}
#notice{margin:0;padding:10px 18px;border-bottom:1px solid var(--line)}
main{flex:1;display:grid;grid-template-columns:minmax(0,1fr) 300px}
#grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(150px,1fr));gap:10px;padding:14px 18px 0}
#end{margin:0;padding:14px 18px 20px;text-align:center}
.card{position:relative;display:flex;flex-direction:column;padding:0;border:1px solid var(--line);border-radius:8px;overflow:hidden;background:var(--panel);color:var(--text);font:inherit;text-align:left;cursor:pointer}
.card:hover{border-color:#4a505a}
.card[aria-pressed=true]{outline:2px solid var(--on);outline-offset:-1px}
.card[aria-pressed=true]::after{content:"\\2713";position:absolute;right:7px;top:7px;width:22px;height:22px;border-radius:50%;background:var(--on);color:#0b1a33;font-size:14px;line-height:22px;text-align:center}
.picture,#large{display:grid;place-items:center;background:#101114;color:#6d747e;font-size:13px;text-align:center}
.picture{height:200px;width:100%}
.picture img,#large img{display:block;width:100%;height:100%;object-fit:cover;object-position:top}
.text{padding:7px 9px 9px}
.text b,.text span{display:block;overflow-wrap:anywhere}
.text b{font-weight:600}
aside{position:sticky;top:46px;align-self:start;max-height:calc(100vh - 100px);overflow:auto;padding:16px;background:var(--panel);border-left:1px solid var(--line);min-height:calc(100vh - 100px)}
#large{aspect-ratio:1;border-radius:6px;overflow:hidden}
#large img{object-fit:contain}
aside h2{margin:12px 0 0;font-size:15px;overflow-wrap:anywhere}
aside p{margin:4px 0 10px;overflow-wrap:anywhere}
button:focus-visible{outline:2px solid var(--on);outline-offset:2px}
#copy,#clear,#send{padding:7px 14px;border:1px solid #4a4f58;border-radius:6px;background:#2a2e35;color:var(--text);font:inherit;cursor:pointer}
#copy{width:100%}
#copy:hover,#clear:hover{background:#343942}
#send{margin-left:auto;border-color:var(--on);background:var(--on);color:#0b1a33}
#send:hover{background:#7ab0ff}
@media(max-width:820px){main{grid-template-columns:1fr;align-content:start}aside{position:static;order:-1;max-height:none;min-height:0;display:grid;grid-template-columns:110px minmax(0,1fr);gap:0 12px;border-left:0;border-bottom:1px solid var(--line)}
#large{grid-row:1/6;align-self:start}aside h2{margin:0}#grid{grid-template-columns:repeat(auto-fill,minmax(110px,1fr));padding:12px 12px 0}.picture{height:150px}#send{margin-left:0;flex:1 1 100%}}
"""

JS = """'use strict';
const key = decodeURIComponent(location.hash.slice(1));
const el = id => document.getElementById(id);
const ask = (path, options = {}) => fetch('/character-page/' + path, {...options, headers: {'X-NAIA-Page': key}});
function make(tag, text, name) { const node = document.createElement(tag); if (text) node.textContent = text; if (name) node.className = name; return node; }
function notice(text) { el('notice').textContent = text; el('notice').hidden = !text; }
const idOf = row => row.work + '\\n' + row.name;
let asked = 0, pictures = 0, next = 0, loading = false, shown = null, largeUrl = '', failures = 0, gone = false;
let rows = new Map();          // number in the list -> row
const chosen = new Map();      // work and name -> row; survives a new list of the same question
const WORDS = {girl: '여성', boy: '남성', other: '기타'};

async function picture(number) {
  const answer = await ask('picture/' + asked + '/' + number);
  if (!answer.ok) throw new Error();
  return URL.createObjectURL(await answer.blob());
}
function fill(box, url) { const image = make('img'); image.alt = ''; image.src = url; box.replaceChildren(image); }
// Pictures only for cards near the window: a list can have thousands.
const near = new IntersectionObserver(entries => {
  for (const entry of entries) {
    const box = entry.target, row = rows.get(Number(box.dataset.number));
    if (!row || !row.has_picture) continue;
    box.near = entry.isIntersecting;
    if (!box.near) {
      if (box.url) { URL.revokeObjectURL(box.url); box.url = ''; box.replaceChildren(); }
    } else if (!box.url && !box.busy) {
      box.busy = true;
      picture(row.number).then(url => { if (box.near && box.isConnected) { box.url = url; fill(box, url); } else URL.revokeObjectURL(url); },
        () => { box.textContent = '그림을 읽지 못했습니다.'; }).finally(() => { box.busy = false; });
    }
  }
}, {rootMargin: '900px'});
const atEnd = new IntersectionObserver(entries => { if (entries.some(entry => entry.isIntersecting)) more(); }, {rootMargin: '900px'});

function count() {
  el('chosen').textContent = chosen.size ? chosen.size + '명을 골랐습니다.' : '카드를 누르면 골라집니다.';
}
function card(row) {
  const button = make('button', '', 'card'), box = make('span', row.has_picture ? '' : '그림 없음', 'picture'), text = make('span', '', 'text');
  button.type = 'button'; button.setAttribute('aria-pressed', String(chosen.has(idOf(row))));
  box.dataset.number = row.number;
  text.append(make('b', row.name), make('span', (row.work_ko || row.work) + ' · ' + row.posts.toLocaleString() + '장', 'dim'));
  button.append(box, text);
  button.addEventListener('click', () => {
    const id = idOf(row), on = !chosen.has(id);
    if (on) chosen.set(id, row); else chosen.delete(id);
    button.setAttribute('aria-pressed', String(on));
    count(); show(row);
  });
  near.observe(box);
  return button;
}
async function show(row) {
  const id = shown = idOf(row);
  el('name').textContent = row.name;
  el('work').textContent = (row.work_ko ? row.work_ko + ' (' + row.work + ')' : row.work) + ' · 그림 ' + row.posts.toLocaleString() + '장';
  el('prompt').textContent = row.prompt; el('copy').hidden = false; el('copied').textContent = '';
  el('large').textContent = row.has_picture ? '' : '그림 없음';
  if (!row.has_picture) return;
  try {
    const url = await picture(row.number);
    if (shown !== id) { URL.revokeObjectURL(url); return; }
    if (largeUrl) URL.revokeObjectURL(largeUrl);
    largeUrl = url; fill(el('large'), url);
  } catch { if (shown === id) el('large').textContent = '그림을 읽지 못했습니다.'; }
}
async function more() {
  if (loading || next === null || !asked) return;
  loading = true;
  const mine = asked + '/' + pictures;
  try {
    const answer = await ask('list/' + asked + '/' + next);
    if (!answer.ok) throw new Error();
    const page = await answer.json();
    if (mine !== asked + '/' + pictures) return;   // another question came meanwhile
    for (const row of page.rows) rows.set(row.number, row);
    el('grid').append(...page.rows.map(card));
    if (!shown && page.rows.length) show(page.rows[0]);
    next = page.next;
    el('end').textContent = next !== null ? '' : rows.size ? '모두 보여 드렸습니다.' : '조건에 맞는 캐릭터가 없습니다.';
  } catch { el('end').textContent = '목록을 읽지 못했습니다. 잠시 뒤에 다시 읽습니다.'; setTimeout(watchEnd, 3000); return; }
  finally { loading = false; }
  if (next !== null) watchEnd();
}
function watchEnd() { atEnd.unobserve(el('end')); atEnd.observe(el('end')); }   // reports again if the end is still in view
function restart(state) {
  const other = state.asked !== asked;
  asked = state.asked; pictures = state.pictures; next = 0; rows = new Map(); near.disconnect();
  el('grid').replaceChildren();
  if (other) { chosen.clear(); shown = null; scrollTo(0, 0); for (const id of ['name', 'work', 'prompt', 'large']) el(id).replaceChildren(); el('copy').hidden = true; }
  el('asked').replaceChildren(...state.words.map(row => { const chip = make('span', row.tag, 'chip'); chip.title = row.word; return chip; }),
    ...state.exclude.map(tag => make('span', '제외: ' + tag, 'chip')), ...(state.gender ? [make('span', WORDS[state.gender], 'chip')] : []));
  el('count').textContent = state.total.toLocaleString() + '명 · 그림 많은 순';
  count(); more();
}
async function poll() {
  try {
    const answer = await ask('state');
    if (answer.status === 403) { notice('이 주소는 더 이상 쓸 수 없습니다. 에이전트에게 페이지를 다시 열어 달라고 해 주세요.'); gone = true; return; }
    if (!answer.ok) throw new Error();
    const state = await answer.json();
    failures = 0; notice('');
    el('pack').textContent = state.pack.state === 'downloading' ? '썸네일을 받는 중입니다. ' + state.pack.percent + '%'
      : state.pack.state === 'failed' ? '썸네일을 받지 못했습니다. 그림이 없는 캐릭터가 있습니다.' : '';
    if (state.asked !== asked || state.pictures !== pictures) { loading = false; restart(state); }
  } catch {
    failures += 1;
    if (failures > 2) notice('CLI 서버가 끝났습니다. 에이전트에게 페이지를 다시 열어 달라고 해 주세요.');
  }
  setTimeout(poll, failures > 2 ? 10000 : 2000);
}
el('copy').addEventListener('click', async () => {
  let copied = true;
  try { await navigator.clipboard.writeText(el('prompt').textContent); }
  catch { getSelection().selectAllChildren(el('prompt')); copied = document.execCommand('copy'); }   // some embedded browsers refuse the clipboard API
  el('copied').textContent = copied ? '프롬프트를 복사했습니다.' : '복사하지 못했습니다. 선택된 글을 직접 복사해 주세요.';
});
el('clear').addEventListener('click', () => {
  chosen.clear(); for (const node of document.querySelectorAll('.card')) node.setAttribute('aria-pressed', 'false'); count();
});
el('send').addEventListener('click', async () => {
  if (gone) return;
  if (!chosen.size) { el('chosen').textContent = '캐릭터를 먼저 골라 주세요.'; return; }
  if (chosen.size > MOST) { el('chosen').textContent = '한 번에 ' + MOST + '명까지 전할 수 있습니다.'; return; }
  const body = JSON.stringify({asked, characters: [...chosen.values()].map(row => [row.work, row.name])});
  const answer = await ask('pick', {method: 'POST', body}).catch(() => null);
  el('chosen').textContent = answer && answer.ok ? chosen.size + '명을 에이전트에게 전했습니다. 채팅에서 이어서 말씀해 주세요.'
    : answer && answer.status === 409 ? '목록이 방금 바뀌었습니다. 다시 골라 주세요.' : '전하지 못했습니다. 다시 눌러 주세요.';
});
window.addEventListener('hashchange', () => location.reload());
poll();
""".replace("MOST", str(MOST))

FILES = {"/characters": ("text/html; charset=utf-8", HTML), "/characters.css": ("text/css; charset=utf-8", CSS),
         "/characters.js": ("text/javascript; charset=utf-8", JS)}


class Pack:
    """One download of the picture pack into one NAIA folder, by the app's own installer."""

    def __init__(self, source: Any):
        from core.agent_characters import PACK
        from core.runtime_install_manager import RuntimeInstallManager
        self.manager = RuntimeInstallManager(source)
        self.manager.start_archive_download(PACK)

    def state(self) -> dict[str, Any]:
        now = dict(self.manager._download_state)
        if now.get("active"):
            return {"state": "downloading", "percent": int(now.get("percent") or 0)}
        return {"state": "ready" if now.get("done") and not now.get("error") else "failed", "percent": 100}


class Grid:
    """The question a session's page shows now."""

    def __init__(self, source: Any, plan: dict[str, Any], asked: int):
        self.source, self.wanted, self.asked = source, plan, asked
        self.seen = -SEEN - 1.0
        self.pictures = 0          # grows when a finished download brought new pictures
        self.waited = False        # a download was running when the page last asked
        self.who: dict[int, tuple[str, str]] = {}
        self.guard = threading.Lock()
        self.read()

    def read(self) -> None:
        """Open data and pictures once; the page's threads then only read them. Looking for the files anew at every request
        would depend on the environment of the command that happens to run meanwhile."""
        from core.agent_pictures import CharacterThumbs
        self.store = CharacterThumbs(self.source, self.wanted["mode"])   # opened packs are shared with the commands
        self.store.state()


_change = threading.Lock()   # a choice for the old question must not be saved after the new question cleared it


def downloading(owner: Any) -> bool:
    return any(pack.state()["state"] == "downloading" for pack in list(owner.packs.values()))


def _pack(owner: Any, source: Any) -> dict[str, Any]:
    pack = owner.packs.get(str(source.user_root))
    return pack.state() if pack else {"state": "ready", "percent": 100}


def _source(owner: Any, folder: str) -> Any:
    from core.runtime_paths import RuntimePaths
    return RuntimePaths(owner.source.project_root, owner.source.resource_root, Path(folder), owner.source.portable)


def fetch(owner: Any, folder: str) -> str:
    """Start the download of the pictures if they are missing, and say what is going on; empty when all are there."""
    from core.agent_characters import missing_pack
    source = _source(owner, folder)
    if not missing_pack(source):
        return ""
    if _pack(owner, source)["state"] != "downloading":
        try:
            owner.packs[str(source.user_root)] = Pack(source)
        except (OSError, ValueError, KeyError, RuntimeError) as exc:
            return f"Some pictures are missing and their download did not start ({type(exc).__name__})"
    return ("Some pictures are still missing: the picture pack (about 420 MB, once) is being downloaded by the server "
            f"({_pack(owner, source)['percent']}%). Nothing to do or to ask; the same question has all pictures afterwards.")


def show(owner: Any, session: str, plan: dict[str, Any]) -> dict[str, Any]:
    """`characters --page` was answered: put its question on the session's page. Runs in the server's worker thread."""
    source = _source(owner, plan["folder"])
    old = owner.grids.get(session)
    if old is None or old.wanted != plan:   # the same question again keeps what the user is choosing
        grid = Grid(source, plan, int(time.time() * 1000))
        grid.seen = old.seen if old else grid.seen
        with _change:
            owner.grids[session] = grid
            owner.session(session).choose(picked=None, picking=time.time())
    grid = owner.grids[session]
    out = {"address": owner.page_key_url("characters", session), "open_now": time.monotonic() - grid.seen < SEEN, "next": ["characters", "--picked"],
           "note": "The user sees all of them as pictures there and can choose some. Say so in your answer, with the address; no long table is "
                   "needed. When they say they have chosen, or ask you to go on with their choice, run `next`: it returns the chosen characters with their prompts."}
    pictures = fetch(owner, plan["folder"])
    if pictures:
        grid.waited = _pack(owner, source)["state"] == "downloading"
        out["pictures"] = pictures
    return out


def _state(owner: Any, grid: Grid) -> dict[str, Any]:
    pack = _pack(owner, grid.source)
    with grid.guard:
        if pack["state"] == "downloading":
            grid.waited = True
        elif grid.waited:
            grid.waited = False
            if pack["state"] == "ready":
                grid.read()
                grid.pictures += 1
    plan = grid.wanted
    return {"asked": grid.asked, "pictures": grid.pictures, "total": plan["total"], "words": plan["read_as"], "exclude": plan["exclude"],
            "gender": plan["gender"], "pack": pack}


def _list(grid: Grid, offset: int) -> dict[str, Any]:
    from core.agent_characters import listed, row_of
    store = grid.store
    found = listed(store.service, grid.wanted["plan"], offset, STEP)
    rows = [{"number": offset + place, **row_of(store, row)} for place, row in enumerate(found["items"])]
    with grid.guard:
        grid.who.update({row["number"]: (row["work"], row["name"]) for row in rows})
    end = offset + STEP
    return {"rows": rows, "next": end if rows and end < found["total"] else None}


def _pick(owner: Any, session: str, grid: Grid, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    if body.get("asked") != grid.asked:
        return 409, {"error": "asked"}
    wanted = [tuple(pair) for pair in body.get("characters") or [] if isinstance(pair, list) and len(pair) == 2 and all(isinstance(part, str) for part in pair)]
    store = grid.store
    people = store.service.analysis()
    known = [(work, name) for work, name in dict.fromkeys(wanted) if isinstance((people.get(work) or {}).get(name), dict)]
    if not known or len(known) > MOST:
        return 400, {"error": "characters"}
    chosen = [{"name": name, "work": work, "prompt": store._prompt(work, name)} for work, name in known]
    with _change:
        if grid is not owner.grids.get(session):
            return 409, {"error": "asked"}
        owner.session(session).choose(picked={"time": time.strftime("%Y-%m-%d %H:%M:%S"), "characters": chosen})
    from core import agent_remote   # so that "고른 걸로 그려줘" means these too
    agent_remote.hand_over(owner.source, "characters", chosen, ", ".join(row["name"] for row in chosen[:3]))
    return 200, {"kept": len(known)}


def answer(owner: Any, session: str, method: str, path: str, read_body: Any) -> tuple[int, bytes | dict[str, Any], str]:
    kind = "application/json; charset=utf-8"
    grid = owner.grids.get(session)
    if grid is None:
        return 403, {"error": "page"}, kind
    grid.seen = time.monotonic()
    what = path.split("/")
    if method == "GET" and what == ["state"]:
        return 200, _state(owner, grid), kind
    owner.used = time.monotonic()   # the user is looking around; an open page alone does not keep the server
    if method == "POST" and what == ["pick"]:
        return *_pick(owner, session, grid, read_body()), kind
    if method != "GET" or len(what) != 3 or what[1] != str(grid.asked) or not what[2].isdecimal():
        return 404, {"error": "not found"}, kind
    if what[0] == "list":
        return 200, json.dumps(_list(grid, int(what[2])), ensure_ascii=False).encode("utf-8"), kind
    who = grid.who.get(int(what[2]))
    if what[0] == "picture" and who:
        from core.agent_pictures import _suffix
        found = grid.store.picture(who[1], who[0])
        if found:
            return 200, found[0], "image/" + {".jpg": "jpeg"}.get(_suffix(found[0]), _suffix(found[0]).lstrip("."))
    return 404, {"error": "picture"}, kind
