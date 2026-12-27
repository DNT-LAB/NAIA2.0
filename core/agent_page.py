"""The image page of one CLI session: what was generated, newest first. View only; it cannot start a generation.

Served by core.agent_server on this PC only. The address carries the session's page key in its fragment, which the browser
never sends; the script sends it as a header, so neither another site nor another local program's page can read images.
"""
from __future__ import annotations

from functools import lru_cache
import io
import json
import os
from pathlib import Path
from typing import Any

_THUMB = 360

HTML = """<!DOCTYPE html>
<html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>NAIA CLI 이미지</title><link rel="stylesheet" href="/page.css"></head>
<body>
<header><strong>NAIA CLI</strong><span id="engine"></span><span id="profile"></span><span id="count"></span></header>
<p id="notice" role="status" hidden></p>
<main><section id="groups" aria-label="만든 이미지"></section>
<aside id="detail" aria-label="선택한 이미지" hidden>
<img id="large" alt="선택한 이미지">
<div class="actions"><button id="copy" type="button">프롬프트 복사</button><button id="open" type="button">폴더 열기</button></div>
<p id="done" role="status"></p>
<dl id="facts"></dl><h2>프롬프트</h2><p id="prompt"></p><h2>네거티브</h2><p id="negative"></p></aside></main>
<script src="/page.js"></script></body></html>
"""

CSS = """:root{color-scheme:dark;--bg:#16181c;--panel:#1f2227;--line:#33373e;--text:#e6e8eb;--dim:#9aa1ab;--on:#5b9dff}
*{box-sizing:border-box}
[hidden]{display:none!important}
body{margin:0;background:var(--bg);color:var(--text);font:14px/1.55 "Pretendard","Malgun Gothic",system-ui,sans-serif}
header{position:sticky;top:0;z-index:1;display:flex;flex-wrap:wrap;gap:4px 18px;align-items:baseline;padding:10px 18px;background:var(--panel);border-bottom:1px solid var(--line)}
header span{color:var(--dim);overflow-wrap:anywhere}
#count{margin-left:auto}
#notice{margin:0;padding:10px 18px;border-bottom:1px solid var(--line)}
main{display:grid;grid-template-columns:minmax(0,1fr) minmax(300px,420px)}
#groups{padding:6px 18px 40px;min-width:0}
.group{padding:14px 0;border-bottom:1px solid var(--line)}
.group h2{margin:0;font-size:14px;overflow-wrap:anywhere}
.group p{margin:0 0 10px;color:var(--dim);font-size:13px}
.tiles{display:grid;grid-template-columns:repeat(auto-fill,minmax(130px,1fr));gap:8px}
.tile{display:grid;place-items:center;height:180px;padding:4px;border:1px solid var(--line);border-radius:6px;background:#101114;color:var(--dim);font:inherit;font-size:13px;text-align:center}
button.tile{cursor:pointer}
.tile img{max-width:100%;max-height:170px;display:block;border-radius:3px}
.tile[aria-pressed=true]{outline:2px solid var(--on);outline-offset:-1px}
button:focus-visible{outline:2px solid var(--on);outline-offset:2px}
#detail{position:sticky;top:44px;align-self:start;max-height:calc(100vh - 44px);overflow:auto;padding:16px;background:var(--panel);border-left:1px solid var(--line)}
#large{display:block;max-width:100%;max-height:56vh;margin:0 auto 12px;border-radius:4px}
.actions{display:flex;gap:8px}
.actions button{flex:1;padding:8px;border:1px solid var(--line);border-radius:6px;background:#2a2e35;color:var(--text);font:inherit;cursor:pointer}
.actions button:hover{background:#343942}
#done{min-height:1.5em;margin:6px 0;color:var(--dim);font-size:13px}
dl{display:grid;grid-template-columns:auto 1fr;gap:2px 14px;margin:0}
dt{color:var(--dim)}dd{margin:0;overflow-wrap:anywhere}
#detail h2{margin:14px 0 4px;font-size:13px;color:var(--dim)}
#detail p{overflow-wrap:anywhere;white-space:pre-wrap}#prompt,#negative{margin:0}
@media(max-width:820px){main{grid-template-columns:1fr}#detail{position:static;max-height:none;order:-1;border-left:0;border-bottom:1px solid var(--line)}}
"""

JS = """'use strict';
const [session, code, first] = decodeURIComponent(location.hash.slice(1)).split(':');   // first: the image that the remote opened
const key = session + ':' + code;
const el = id => document.getElementById(id);
const thumbs = new Map();
let shown = '', chosen = null, picked = false, images = new Map(), largeUrl = '', failures = 0;
const ask = (path, options = {}) => fetch('/page/' + path, {...options, headers: {'X-NAIA-Page': key}});
function make(tag, text, name) { const node = document.createElement(tag); if (text) node.textContent = text; if (name) node.className = name; return node; }
function notice(text) { el('notice').textContent = text; el('notice').hidden = !text; }
async function picture(path) { const answer = await ask(path); if (!answer.ok) throw new Error(); return URL.createObjectURL(await answer.blob()); }
function tile(row) {
  const button = make('button', '', 'tile');
  button.type = 'button'; button.dataset.id = row.id; button.setAttribute('aria-label', row.id + ' 이미지 보기');
  button.setAttribute('aria-pressed', String(row.id === chosen));
  if (!row.available) button.textContent = '파일이 옮겨졌거나 바뀌었습니다.';
  else {
    if (!thumbs.has(row.id)) thumbs.set(row.id, picture('thumb/' + row.id));
    thumbs.get(row.id).then(url => { const image = make('img'); image.alt = ''; image.src = url; button.replaceChildren(image); },
      () => { thumbs.delete(row.id); button.textContent = '이미지를 읽지 못했습니다.'; });
  }
  button.addEventListener('click', () => { picked = true; choose(row.id); });
  return button;
}
async function choose(id) {
  const row = images.get(id); if (!row) return;
  chosen = id;
  for (const node of document.querySelectorAll('button.tile')) node.setAttribute('aria-pressed', String(node.dataset.id === id));
  el('detail').hidden = false; el('done').textContent = '';
  el('facts').replaceChildren(...[['번호', row.id], ['시각', row.time], ['크기', row.width + ' x ' + row.height], ['시드', row.seed], ['모델', row.model],
    ['프리셋', row.preset], ['파일', row.name]].filter(pair => pair[1] != null && pair[1] !== '').flatMap(pair => [make('dt', pair[0]), make('dd', String(pair[1]))]));
  el('prompt').textContent = row.prompt || ''; el('negative').textContent = row.negative_prompt || '';
  el('large').hidden = true;
  if (!row.available) { el('done').textContent = '파일이 옮겨졌거나 바뀌어 보여 드릴 수 없습니다.'; return; }
  try {
    const url = await picture('image/' + id);
    if (chosen !== id) { URL.revokeObjectURL(url); return; }
    if (largeUrl) URL.revokeObjectURL(largeUrl);
    largeUrl = url; el('large').src = url; el('large').hidden = false;
  } catch { el('done').textContent = '이미지를 읽지 못했습니다.'; }
}
function draw(state) {
  images = new Map(state.groups.flatMap(group => group.images.map(row => [row.id, row])));
  el('engine').textContent = state.engine; el('profile').textContent = state.profile; el('count').textContent = '이미지 ' + images.size + '장';
  const focused = document.activeElement && document.activeElement.dataset.id;
  const nodes = state.jobs.map(job => {
    const box = make('div', '', 'group');
    box.append(make('h2', job.state === 'running' ? '생성하고 있습니다.' : '앞 작업이 끝나기를 기다리고 있습니다.'), make('p', job.started));
    const grid = make('div', '', 'tiles');
    grid.append(make('div', job.state !== 'running' ? '대기 중' : job.progress ? '생성 중 ' + (job.progress.done + 1) + ' / ' + job.progress.of : '생성 중', 'tile'));
    box.append(grid); return box;
  });
  for (const group of state.groups) {
    const box = make('div', '', 'group'), grid = make('div', '', 'tiles');
    grid.append(...group.images.map(tile));
    box.append(make('h2', group.title), make('p', [group.time, group.engine, group.images.length + '장'].join(' · ')), grid);
    nodes.push(box);
  }
  if (!nodes.length) nodes.push(make('p', '아직 만든 이미지가 없습니다. 에이전트가 이미지를 만들면 여기에 나타납니다.'));
  el('groups').replaceChildren(...nodes);
  if (focused) { const again = document.querySelector('button.tile[data-id="' + focused + '"]'); if (again) again.focus(); }
  // Until the user picks one, the newest image is shown (the last of the newest group).
  if (first && !chosen && images.has(first)) { picked = true; choose(first); }
  const newest = state.groups.length ? state.groups[0].images.at(-1).id : null;
  if (!picked && newest && newest !== chosen) choose(newest);
}
async function poll() {
  try {
    const answer = await ask('state');
    if (answer.status === 403) { notice('이 주소는 더 이상 쓸 수 없습니다. 에이전트에게 페이지 주소를 다시 요청해 주세요.'); return; }
    const text = await answer.text();
    failures = 0; notice('');
    if (text !== shown) { shown = text; draw(JSON.parse(text)); }
  } catch {
    failures += 1;
    if (failures > 2) notice('CLI 서버가 끝났습니다. 이미지 파일은 그대로 있습니다. 새 주소는 에이전트에게 요청해 주세요.');
  }
  setTimeout(poll, failures > 2 ? 10000 : 2000);
}
el('copy').addEventListener('click', async () => {
  const row = images.get(chosen); if (!row) return;
  let copied = true;
  try { await navigator.clipboard.writeText(row.prompt || ''); }
  catch {   // some embedded browsers refuse the clipboard API
    getSelection().selectAllChildren(el('prompt'));
    copied = document.execCommand('copy');
  }
  el('done').textContent = copied ? '프롬프트를 복사했습니다.' : '복사하지 못했습니다. 선택된 글을 직접 복사해 주세요.';
});
el('open').addEventListener('click', async () => {
  const answer = await ask('open/' + chosen, {method: 'POST'}).catch(() => null);
  el('done').textContent = answer && answer.ok ? '폴더를 열었습니다.' : '폴더를 열지 못했습니다.';
});
window.addEventListener('hashchange', () => location.reload());
poll();
"""

FILES = {"/": ("text/html; charset=utf-8", HTML), "/page.css": ("text/css; charset=utf-8", CSS),
         "/page.js": ("text/javascript; charset=utf-8", JS)}


def _file(row: dict[str, Any]) -> Path | None:
    """The image file, only while it is the one this session wrote."""
    try:
        path = Path(row["file"])
        stat = path.stat()
        return path if [stat.st_size, stat.st_mtime_ns] == row["stamp"] else None
    except (OSError, KeyError, TypeError):
        return None


@lru_cache(maxsize=256)
def _thumb(path: str, stamp: tuple[int, int]) -> bytes:
    from PIL import Image
    with Image.open(path) as image:
        image.thumbnail((_THUMB, _THUMB))
        output = io.BytesIO()
        image.convert("RGB").save(output, "WEBP", quality=82)
    return output.getvalue()


def _state(owner: Any, name: str, rows: list[dict[str, Any]], data: dict[str, Any]) -> dict[str, Any]:
    from core.agent_connections import ENGINES
    groups: dict[str, dict[str, Any]] = {}
    for row in reversed(rows):
        group = groups.setdefault(row.get("group") or row["id"], {
            "title": row.get("title") or "이미지", "time": row["time"], "engine": ENGINES.get(row.get("mode"), ""), "images": []})
        group["images"].insert(0, {**{key: row.get(key) for key in (
            "id", "time", "width", "height", "seed", "model", "preset", "prompt", "negative_prompt")},
            "name": os.path.basename(str(row.get("file") or "")), "available": _file(row) is not None})
    with owner.guard:
        jobs = [job.view() for job in owner.jobs.values()
                if job.state != "done" and job.command == "generate" and job.session == name]
    for job in jobs:
        job.pop("seconds")   # would change the answer, and so redraw the page, at every poll
    return {"engine": ENGINES.get(data.get("engine")) or (next(iter(groups.values()))["engine"] if groups else ""),
            "profile": str(owner.source.user_root), "jobs": list(reversed(jobs)), "groups": list(groups.values())}


def answer(owner: Any, name: str, method: str, path: str) -> tuple[int, bytes | dict[str, Any], str]:
    kind = "application/json; charset=utf-8"
    data = owner.session(name).data
    rows = data["images"]
    if method == "GET" and path == "state":
        return 200, json.dumps(_state(owner, name, rows, data), ensure_ascii=False).encode("utf-8"), kind
    what, _, identifier = path.partition("/")
    row = next((item for item in rows if item.get("id") == identifier), None)
    file = _file(row) if row else None
    if file is None:
        return 404, {"error": "image"}, kind
    if method == "GET" and what == "thumb":
        return 200, _thumb(str(file), tuple(row["stamp"])), "image/webp"
    if method == "GET" and what == "image":
        return 200, file.read_bytes(), "image/png"
    if method == "POST" and what == "open":
        from core.agent_server import reveal
        reveal(file)
        return 200, {"opened": True}, kind
    return 404, {"error": "not found"}, kind
