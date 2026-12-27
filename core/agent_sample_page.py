"""Pictures for what a search in the remote found: sample images of artists, tag sets and tags, with the numbers of its list.

The remote itself shows only text. Its rows come here as they are (POST /control/samples); the pictures are read from the
installed packs when the browser asks for them. What the user marks here is handed over the same way as in the remote.
"""
from __future__ import annotations

import json
import threading
import time
from typing import Any

from core.agent_page import CSS as _PAGE

STORE = {"artists": "artist", "tags": "style"}   # everything else is a tag set

HTML = """<!DOCTYPE html>
<html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>NAIA 견본</title><link rel="stylesheet" href="/samples.css"></head>
<body>
<header><strong id="title"></strong><span id="count"></span></header>
<p id="notice" role="status" hidden></p>
<main><div id="tiles" class="tiles"></div></main>
<footer><button id="give" type="button" disabled>채팅에 넘기기</button><span id="said" role="status">그림을 눌러 고르실 수 있습니다.</span></footer>
<script src="/samples.js"></script></body></html>
"""

CSS = _PAGE + """main{display:block;padding:14px 18px 90px}
.tiles{grid-template-columns:repeat(auto-fill,minmax(170px,1fr))}
.tile{display:flex;flex-direction:column;justify-content:flex-start;gap:6px;height:auto;min-height:230px;padding:6px}
.tile .see{display:grid;place-items:center;flex:1;min-height:180px}
.tile img{max-height:240px}
.tile b{color:var(--text);font-weight:500;overflow-wrap:anywhere}
footer{position:fixed;inset:auto 0 0 0;display:flex;gap:14px;align-items:center;padding:10px 18px;background:var(--panel);border-top:1px solid var(--line);color:var(--dim)}
footer button{padding:8px 18px;border:0;border-radius:6px;background:var(--on);color:#0b1524;font:inherit;font-weight:600;cursor:pointer}
footer button:disabled{background:#2a2e35;color:var(--dim);cursor:default}
"""

JS = """'use strict';
const key = decodeURIComponent(location.hash.slice(1));
const el = id => document.getElementById(id);
const ask = (path, options = {}) => fetch('/sample-page/' + path, {...options, headers: {'X-NAIA-Page': key}});
let asked = 0, rows = [], chosen = new Set();
function make(tag, text, name) { const node = document.createElement(tag); if (text) node.textContent = text; if (name) node.className = name; return node; }
function notice(text) { el('notice').textContent = text; el('notice').hidden = !text; }
async function picture(box, number, mine) {
  try {
    const answer = await ask('picture/' + mine + '/' + number);
    if (!answer.ok) throw new Error();
    const image = make('img'); image.alt = ''; image.src = URL.createObjectURL(await answer.blob());
    if (mine === asked) box.replaceChildren(image);
  } catch { box.textContent = '견본 그림이 없습니다.'; }
}
function draw(state) {
  asked = state.asked; rows = state.rows; chosen = new Set();
  el('title').textContent = state.title; el('count').textContent = rows.length + '개'; document.title = 'NAIA 견본 · ' + state.title;
  el('tiles').replaceChildren(...rows.map((row, at) => {
    const tile = make('button', '', 'tile'), see = make('span', '불러오는 중', 'see');
    tile.type = 'button'; tile.setAttribute('aria-pressed', 'false');
    tile.append(see, make('b', (at + 1) + '. ' + row.label), make('span', row.sub));
    tile.title = row.text;
    tile.addEventListener('click', () => {
      // Only things of one kind can be handed over together, and one tag set at a time.
      const on = !chosen.has(at);
      for (const other of [...chosen]) if (rows[other].kind !== row.kind || !state.several.includes(row.kind)) chosen.delete(other);
      if (on) chosen.add(at); else chosen.delete(at);
      [...el('tiles').children].forEach((node, place) => node.setAttribute('aria-pressed', String(chosen.has(place))));
      el('give').disabled = !chosen.size;
      el('said').textContent = chosen.size ? [...chosen].map(place => rows[place].label).join(', ') : '그림을 눌러 고르실 수 있습니다.';
    });
    return tile;
  }));
  const boxes = [...document.querySelectorAll('.see')], mine = asked;
  let next = 0;
  const work = async () => { while (next < boxes.length && mine === asked) { const at = next++; await picture(boxes[at], at, mine); } };
  for (let count = 0; count < 4; count++) work();
}
el('give').addEventListener('click', async () => {
  const answer = await ask('give', {method: 'POST', body: JSON.stringify({asked, rows: [...chosen]})}).catch(() => null);
  if (!answer || !answer.ok) { el('said').textContent = '넘기지 못했습니다. 리모컨에서 다시 찾아 주세요.'; return; }
  const given = await answer.json();
  let copied = true;
  try { await navigator.clipboard.writeText(given.sentence); } catch { copied = false; }
  el('said').textContent = copied ? '넘겼습니다. 채팅에 붙여 넣으시면 됩니다.' : '넘겼습니다. 채팅에 "고른 걸로 그려줘"라고 말씀해 주세요.';
});
let failures = 0;
async function poll() {
  try {
    const answer = await ask('state/' + asked);
    if (answer.status === 403) { notice('이 주소는 더 이상 쓸 수 없습니다. 리모컨에서 다시 열어 주세요.'); return; }
    const state = await answer.json(); failures = 0; notice('');
    if (state.rows) draw(state);
  } catch { if (++failures > 2) notice('CLI 서버가 끝났습니다. 리모컨에서 다시 열어 주세요.'); }
  setTimeout(poll, failures > 2 ? 10000 : 2000);
}
window.addEventListener('hashchange', () => location.reload());
poll();
"""

FILES = {"/samples": ("text/html; charset=utf-8", HTML), "/samples.css": ("text/css; charset=utf-8", CSS),
         "/samples.js": ("text/javascript; charset=utf-8", JS)}
SEVERAL = ("artists", "tags")


class Samples:
    """The rows of one search. A new search replaces them, and an open page then shows the new ones."""

    def __init__(self, title: str, rows: list[dict[str, Any]], mode: str):
        self.title, self.rows, self.mode = title, rows, mode
        self.asked, self.seen = int(time.time() * 1000), 0.0
        self.stores: dict[str, Any] = {}
        self.guard = threading.Lock()

    def picture(self, source: Any, number: int) -> bytes | None:
        from core.agent_pictures import STORES, PictureError
        row = self.rows[number]
        kind = STORE.get(row["kind"], "preset")
        with self.guard:
            if kind not in self.stores:
                try:
                    self.stores[kind] = STORES[kind](source, self.mode)
                except (PictureError, OSError, ValueError):   # the pack is not installed
                    self.stores[kind] = None
            found = self.stores[kind] and self.stores[kind].picture(str(row.get("id") or row["label"]))
        return found[0] if found else None


def control(owner: Any, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    """The remote's side: these rows, please."""
    session, rows = str(body.get("session") or "default"), body.get("rows")
    owner.session(session)   # refuses a bad name
    if not isinstance(rows, list) or not 0 < len(rows) <= 60 or not all(
            isinstance(row, dict) and all(isinstance(row.get(key), str) for key in ("label", "sub", "text", "kind")) for row in rows):
        return 400, {"error": "rows"}
    old = owner.samples.get(session)
    made = Samples(str(body.get("title") or "")[:80], rows, str(body.get("mode") or "NAI"))
    made.seen = old.seen if old else 0.0
    owner.samples[session], owner.used = made, time.monotonic()
    return 200, {"page": owner.page_key_url("samples", session), "open_now": bool(made.seen) and time.monotonic() - made.seen < 8}


def answer(owner: Any, session: str, method: str, path: str, read_body: Any) -> tuple[int, bytes | dict[str, Any], str]:
    kind = "application/json; charset=utf-8"
    made = owner.samples.get(session)
    if made is None:
        return 403, {"error": "page"}, kind
    made.seen = time.monotonic()
    what = path.split("/")
    if method == "GET" and what[0] == "state" and len(what) == 2:
        if what[1] == str(made.asked):
            return 200, {"asked": made.asked}, kind
        rows = [{key: row[key] for key in ("label", "sub", "text", "kind")} for row in made.rows]
        return 200, json.dumps({"asked": made.asked, "title": made.title, "rows": rows, "several": SEVERAL}, ensure_ascii=False).encode("utf-8"), kind
    owner.used = time.monotonic()
    if method == "GET" and what[0] == "picture" and len(what) == 3 and what[1] == str(made.asked) and what[2].isdecimal() and int(what[2]) < len(made.rows):
        from core.agent_pictures import _suffix
        data = made.picture(owner.source, int(what[2]))
        if data:
            return 200, data, "image/" + {".jpg": "jpeg"}.get(_suffix(data), _suffix(data).lstrip("."))
    if method == "POST" and what == ["give"]:
        from core import agent_remote
        body = read_body()
        wanted = body.get("rows")
        if body.get("asked") != made.asked or not isinstance(wanted, list) or not wanted or not all(
                isinstance(at, int) and 0 <= at < len(made.rows) for at in wanted):
            return 409, {"error": "asked"}, kind
        given = give(owner.source, [made.rows[at] for at in wanted])
        return 200, {"sentence": agent_remote.sentence(given)}, kind
    return 404, {"error": "not found"}, kind


def give(source: Any, rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Rows of one kind, handed over as one choice."""
    from core import agent_remote
    kind = rows[0]["kind"]
    rows = [row for row in rows if row["kind"] == kind]
    several = kind in (*SEVERAL, "characters")
    value = [item for row in rows for item in row["value"]] if several else rows[0]["value"]
    label = ", ".join(row["label"] for row in rows[:3]) if several else rows[0]["label"]
    return agent_remote.hand_over(source, kind, value, label)
