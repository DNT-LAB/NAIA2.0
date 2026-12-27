"""The remote (리모컨): a small window beside the chat, `NAIA_cli.py remote`.

Text only. It asks the resident server like any other caller and opens the server's pages for everything with pictures.
It makes no images: what the user chooses is handed over to the chat (core.agent_remote). One window per NAIA folder. It
never keeps the server alive, and closes when an app update is about to replace the program's files.
"""
from __future__ import annotations

from contextlib import suppress
import http.client
import json
import os
from pathlib import Path
import queue
import sys
import threading
import time
from typing import Any, Callable

from core import agent_link, agent_remote

BG, PANEL, LINE, TEXT, DIM, ON, FIELD = "#16181c", "#1f2227", "#33373e", "#e6e8eb", "#9aa1ab", "#5b9dff", "#101114"
CHOSEN, EDGE, OFF = "#416697", "#6a7482", "#848c98"   # what is chosen, the edge of an entry, a button that has nothing to do
PLAIN = {"bg": "#2a2e35", "fg": TEXT, "activebackground": "#343942", "activeforeground": TEXT}
BLUE = {"bg": ON, "fg": "#0b1524", "activebackground": "#79afff", "activeforeground": "#0b1524"}
TABS = (("draw", "랜덤"), ("find", "찾기"), ("log", "기록"), ("help", "안내"))
DRAW = (("scene", "장면"), ("characters", "캐릭터"), ("outfit", "의상"), ("pose", "자세"))
FIND = (("characters", "캐릭터"), ("tags", "태그"), ("artists", "작가"), ("sets", "세트"))
LOG = (("images", "만든 그림"), ("results", "찾은 것"))
RATINGS = (("g", "G"), ("s", "S"), ("q", "Q"), ("e", "E"))
SAY = ("미쿠가 카페에서 책 읽는 그림 그려줘", "이 그림체로 그려줘", "옷만 갈아입혀줘", "4컷 만화로 만들어줘", "방금 그거 손만 고쳐줘", "리모컨에서 고른 걸로 그려줘")
GUIDES = {
    "레퍼런스": "가지고 계신 그림을 보고 그리게 할 수 있습니다. NovelAI V4.5와 V5에서 됩니다.\n\n채팅에 그림 파일을 주시고 무엇을 따라 할지 말씀해 주세요.\n"
                "· 이 캐릭터가 바다에서 노는 그림 - 인물과 옷을 따라 합니다.\n· 이 캐릭터 옷만 교복으로 바꿔줘 - 인물만 따라 합니다.\n· 이 그림체로 그려줘 - 그림체만 따라 합니다.\n"
                "· 이 옷 입혀줘 - 옷만 따라 합니다(V5).\n\n그림 한 장을 만들 때마다 레퍼런스 하나에 5 Anlas가 듭니다.",
    "만화": "컷을 나눈 만화를 한 번에 만들 수 있습니다.\n\n컷 수와 컷마다 있을 일을 차례로 말씀해 주세요.\n"
            "· 4컷 만화로 만들어줘. 1컷은 미쿠가 늦잠 자고, 2컷은 뛰어가고, 3컷은 넘어지고, 4컷은 웃어.\n\n"
            "말풍선은 대사를 따옴표로 적어 주시면 됩니다. 한글 대사는 짧을수록 덜 깨집니다.\n자리를 옮기고 싶으시면 \"미쿠를 조금 더 왼쪽으로\"처럼 말씀해 주세요.",
    "작가": "작가를 섞어 나만의 그림체를 만들 수 있습니다. NovelAI에서 됩니다.\n\n"
            "1. 찾기에서 작가를 골라 넘기시거나, \"이 작가들로 견본 만들어줘\"라고 말씀해 주세요.\n2. 같은 장면을 작가 조합만 바꿔 여러 장 보여 드립니다.\n"
            "3. 마음에 드는 번호를 말씀하시고 \"이걸 프리셋으로 저장해줘\"라고 하시면 앱에서도 쓰실 수 있습니다.\n\n한 번에 작가 2~4명이 다루기 쉽습니다.",
}
PROBLEMS = {
    "no_matches": "맞는 것이 없습니다. 조건을 줄이거나 바꿔 보세요.", "words_not_understood": "알아듣지 못한 말이 있습니다: {words}",
    "preset_seed_not_found": "맞는 세트가 없습니다. 다른 말로 찾아 보세요.", "asset_setup_required": "필요한 자료가 아직 없습니다. 채팅에서 NAIA 셋업을 부탁해 주세요.",
    "runtime_env_missing": "NAIA를 한 번 실행하신 뒤에 쓰실 수 있습니다.", "missing_data": "필요한 자료가 아직 없습니다. 채팅에서 NAIA 셋업을 부탁해 주세요.",
    "result_not_found": "이 그림의 기록이 없어졌습니다.",
}


class Trouble(Exception):
    """What went wrong, as the user reads it."""


class Desk:
    """Everything the window does that is not drawing: runs in worker threads, knows nothing of Tk."""

    def __init__(self, args: Any):
        from core import agent_profile
        from core.agent_session import name_of
        self.args, self.source, self.session = args, agent_profile.resolve(args)[0], name_of(args)
        self.folder = Path(self.source.cache_dir) / agent_remote.FOLDER

    def ask(self, *words: str, session: str = "") -> dict[str, Any]:
        """One command, answered by the server: its whole answer."""
        argv = ["--user-data", str(self.source.user_root), "--session", session or self.session, *words]
        args, _, problem = agent_link.understand(argv)
        if args is None:
            raise Trouble(f"지금은 할 수 없습니다. ({getattr(problem, 'code', 'invalid_arguments')})")
        outcome, why = agent_link.outcome_of(args, argv, None)
        if outcome is None:
            raise Trouble(f"CLI 서버를 쓸 수 없습니다. {why or ''}".strip())
        return outcome[0]

    def run(self, *words: str, session: str = "") -> dict[str, Any]:
        payload = self.ask(*words, session=session)
        if payload.get("ok"):
            return payload["result"]
        error = payload.get("error") or {}
        _, reason, why = str(error.get("message") or "").partition("Reason, for the user: ")
        if reason:   # core.agent_album_page says it in the user's words
            raise Trouble(why)
        text = PROBLEMS.get(error.get("code"), f"지금은 할 수 없습니다. ({error.get('code')})")
        raise Trouble(text.format(words=", ".join(map(str, (error.get("details") or {}).get("words") or []))) if "{words}" in text else text)

    def control(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        try:
            status, answer = agent_link.connect(self.args).ask("POST", path, body, timeout=15)
        except (agent_link.LinkError, OSError, ValueError, http.client.HTTPException) as exc:
            raise Trouble("CLI 서버를 쓸 수 없습니다.") from exc
        if status != 200:
            raise Trouble("페이지를 열지 못했습니다.")
        return answer

    def open(self, page: dict[str, Any]) -> str:
        if page.get("open_now"):
            return "이미 열려 있는 페이지에 보여 드렸습니다."
        if not agent_link.open_browser(page["page"]):
            raise Trouble("브라우저를 열지 못했습니다.")
        return "브라우저에 열었습니다."

    # -- the tabs --
    def draw(self, kind: str, query: str, ratings: str) -> dict[str, Any]:
        return self.run("remote", f"--kind={kind}", f"--ratings={ratings}", "--", "draw", query)

    def find(self, kind: str, query: str) -> dict[str, Any]:
        return self.run("remote", f"--kind={kind}", "--", "find", query)

    def pictures(self, kind: str, query: str, rows: list[dict[str, Any]]) -> str:
        if kind == "characters" and query:
            self.run("characters", "--page", "--limit=1", "--", query)
            return "브라우저에 열었습니다."
        from core import agent_connections
        mode = self.engine() if self.engine() in agent_connections.ENGINES else "NAI"
        return self.open(self.control("samples", {"session": self.session, "title": query or "무작위", "rows": rows, "mode": mode}))

    def image_page(self, session: str, image: str) -> str:
        return self.open({"page": self.control("page", {"session": session})["page"] + (f":{image}" if image else "")})

    def change(self, wish: str, row: dict[str, Any]) -> str:
        """The page where the user makes this picture larger, neater, or changes a part of it."""
        if not Path(row["value"]["file"] or "").is_file():
            raise Trouble("그림 파일이 없어졌습니다.")
        page = self.run("image", f"--picture={row['image']}", "--", wish, session=row["session"]).get("page") or {}
        return "브라우저에 열었습니다. 거기서 단추를 누르시면 시작합니다." if page.get("opened") else "페이지를 열지 못했습니다."

    def settings(self) -> str:
        answer = self.ask("setup", "--page")   # something may still be missing: that is what the page is for
        page = (answer.get("result") or (answer.get("error") or {}).get("details") or {}).get("page") or {}
        if not page.get("opened"):
            raise Trouble("설정 페이지를 열지 못했습니다.")
        return "브라우저에 열었습니다."

    def give(self, rows: list[dict[str, Any]]) -> dict[str, Any]:
        from core.agent_sample_page import give
        return give(self.source, rows)

    # -- the bottom line --
    def engine(self) -> str:
        from core import agent_connections
        from core.agent_session import Session
        return Session(self.source, self.session).data.get("engine") or agent_connections._last_mode(self.source) or ""

    def state(self) -> dict[str, Any]:
        """Asks a running server only; none is started, and the question does not keep it alive."""
        from core import agent_connections
        out = {"at": time.monotonic(), "engine": agent_connections.ENGINES.get(self.engine(), "엔진 미정"), "job": None, "say": "대기 중",
               "picked": agent_remote.kept(self.source)}
        link = agent_link.Link.read(self.folder.parent / "agent_server")
        jobs: list[dict[str, Any]] = []
        if link:
            with suppress(OSError, ValueError, http.client.HTTPException):
                jobs = link.ask("GET", "jobs", timeout=3)[1].get("jobs") or []
        making = [job for job in jobs if job["command"] == "generate" and job["state"] != "done"]
        if making:
            job = next((job for job in making if job["state"] == "running"), making[0])
            at = job.get("progress") or {"done": 0, "of": 1}
            out["say"] = "멈추는 중" if job.get("cancel_requested") else f"만드는 중 {at['done'] + 1} / {at['of']}"
            if at["of"] > 1 and not job.get("cancel_requested"):   # the image being made is always finished
                out["job"] = job["id"]
        return out

    def stop(self, job: str) -> str:
        link = agent_link.Link.read(self.folder.parent / "agent_server")
        try:
            link.ask("POST", f"jobs/{job}/cancel", {})
        except (AttributeError, OSError, ValueError, http.client.HTTPException) as exc:
            raise Trouble("멈추지 못했습니다.") from exc
        return "지금 만드는 그림까지만 만들고 멈춥니다."

    # -- what the window remembers --
    def remembered(self) -> dict[str, Any]:
        try:
            data = json.loads((self.folder / "window.json").read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def remember(self, data: dict[str, Any]) -> None:
        with suppress(OSError):
            self.folder.mkdir(parents=True, exist_ok=True)
            (self.folder / "window.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def _one_of(value: Any, choices: tuple[tuple[str, str], ...]) -> str:
    return value if value in dict(choices) else choices[0][0]


class Window:
    def __init__(self, root: Any, desk: Desk, *, watch: bool = True):
        import tkinter as tk
        self.tk, self.root, self.desk = tk, root, desk
        self.results: queue.Queue[tuple[Callable[..., None], Any]] = queue.Queue()
        self.working: str | None = None
        self.since = 0.0
        self.drawn: dict[str, Any] | None = None
        self.found: list[dict[str, Any]] = []
        self.found_for: tuple[str, str] | None = None
        self.logged: list[dict[str, Any]] = []
        self.job: str | None = None
        self.closed = threading.Event()
        kept = desk.remembered()
        self.scale = max(1.0, root.winfo_fpixels("1i") / 96)
        family = "Malgun Gothic" if os.name == "nt" else "TkDefaultFont"
        self.font, self.small, self.bold = (family, 9), (family, 8), (family, 9, "bold")
        self.tab = _one_of(kept.get("tab"), TABS)
        self.kinds = {"draw": _one_of(kept.get("draw"), DRAW), "find": _one_of(kept.get("find"), FIND), "log": _one_of(kept.get("log"), LOG)}
        self.ratings = "".join(letter for letter, _ in RATINGS if letter in str(kept.get("ratings") or "g")) or "g"
        self.top = kept.get("top") is not False
        self.queries = {"draw": tk.StringVar(root), "find": tk.StringVar(root)}
        self.picked: dict[str, Any] = {}
        self.changed = 0.0   # when a choice was handed over or taken back here
        # Buttons with their look, whether they wait while something is looked up, and what they need to have something to do.
        self.actions: list[tuple[Any, Callable[[], bool] | None, bool, Callable[[], bool]]] = []
        root.title("NAIA 리모컨")
        root.configure(bg=BG)
        root.attributes("-topmost", self.top)
        root.minsize(self.px(280), self.px(400))
        self._place(kept)
        root.protocol("WM_DELETE_WINDOW", self.close)
        self._frame()
        self.show(self.tab)
        self.next = root.after(60, self._pump)
        if watch:
            threading.Thread(target=self._watch, daemon=True).start()

    def px(self, size: float) -> int:
        return round(size * self.scale)

    def _place(self, kept: dict[str, Any]) -> None:
        wide, high = (int(kept[key]) if isinstance(kept.get(key), int) else self.px(size) for key, size in (("w", 310), ("h", 430)))
        left, up = kept.get("x"), kept.get("y")
        full_wide, full_high = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        wide, high = min(max(wide, self.px(280)), full_wide), min(max(high, self.px(400)), full_high)
        if not isinstance(left, int) or not isinstance(up, int):
            left, up = full_wide - wide - self.px(40), self.px(80)
        # A second screen that is gone would leave the window where nobody finds it.
        area = self.root.winfo_vrootx(), self.root.winfo_vrooty(), max(self.root.winfo_vrootwidth(), full_wide), max(self.root.winfo_vrootheight(), full_high)
        left = min(max(left, area[0]), area[0] + area[2] - wide)
        up = min(max(up, area[1]), area[1] + area[3] - self.px(80))
        self.root.geometry(f"{wide}x{high}{left:+d}{up:+d}")

    # -- parts --
    def button(self, parent: Any, text: str, press: Callable[[], None], *, main: Callable[[], bool] | None = None, waits: bool = False, small: bool = False,
               ready: Callable[[], bool] | None = None) -> Any:
        """`main`: whether it is the next thing to press now, and so the blue one. `ready`: whether it has something to do."""
        made = self.tk.Button(parent, text=text, command=press, relief="flat", bd=0, font=self.small if small else self.font, cursor="hand2", padx=self.px(8),
                              pady=self.px(2 if small else 4), disabledforeground=OFF, highlightthickness=1, highlightbackground=BG, highlightcolor=ON, **PLAIN)
        if main or waits or ready:
            self.actions.append((made, main, waits, ready or (lambda: True)))
        return made

    def label(self, parent: Any, text: str = "", **more: Any) -> Any:
        made = self.tk.Label(parent, text=text, font=more.pop("font", self.small), bg=more.pop("bg", BG), fg=more.pop("fg", DIM), anchor="w", justify="left", **more)
        made.bind("<Configure>", lambda event: made.configure(wraplength=max(event.width - 2, 40)))
        return made

    def row(self, parent: Any, gap: float = 6) -> Any:
        made = self.tk.Frame(parent, bg=BG)
        made.pack(fill="x", pady=(self.px(gap), 0))
        return made

    def spread(self, buttons: list[Any]) -> None:
        for at, made in enumerate(buttons):
            made.pack(side="left", fill="x", expand=True, padx=(0 if not at else self.px(4), 0))

    def choices(self, parent: Any, rows: tuple[tuple[str, str], ...], chosen: Callable[[], str], press: Callable[[str], None], *,
                waits: bool = False) -> Callable[[], None]:
        """Buttons of which some are on; returns what paints them again."""
        made = {name: self.button(parent, text, lambda name=name: press(name), small=True) for name, text in rows}
        self.spread(list(made.values()))

        def paint() -> None:
            for name, one in made.items():
                on = name in chosen()
                one.configure(bg="#2f5a94" if on else "#2a2e35", fg=TEXT if on else DIM, disabledforeground=TEXT if on else OFF,
                              font=(*self.small, "bold") if on else self.small)
        paint()
        if waits:
            self.chips = list(made.values())
        self.first = self.first or made[next(name for name, _ in rows if name in chosen())]
        return paint

    def entry(self, parent: Any, tab: str, press: Callable[[], None]) -> Any:
        made = self.tk.Entry(parent, textvariable=self.queries[tab], font=self.font, bg=FIELD, fg=TEXT, insertbackground=TEXT, relief="flat",
                             highlightthickness=1, highlightbackground=EDGE, highlightcolor=ON, selectbackground=CHOSEN)
        made.bind("<Return>", lambda event: press())
        return made

    def text(self, parent: Any, content: str) -> Any:
        made = self.tk.Text(parent, wrap="word", font=self.font, bg=FIELD, fg=TEXT, relief="flat", height=3, width=10, padx=self.px(8), pady=self.px(6),
                            highlightthickness=1, highlightbackground=LINE, highlightcolor=ON, selectbackground=CHOSEN, spacing2=self.px(2),
                            takefocus=1)
        for key, onward in (("<Tab>", made.tk_focusNext), ("<Shift-Tab>", made.tk_focusPrev)):   # it is only read, so Tab moves on
            made.bind(key, lambda event, onward=onward: (onward().focus_set(), "break")[1])
        self.fill(made, content)
        return made

    @staticmethod
    def fill(box: Any, content: str) -> None:
        box.configure(state="normal")
        box.delete("1.0", "end")
        box.insert("1.0", content)
        box.configure(state="disabled")

    def list(self, parent: Any, picked: Callable[[], None], *, several: bool) -> Any:
        """A list whose `note` stands in it while it is empty."""
        frame = self.tk.Frame(parent, bg=FIELD)
        frame.pack(fill="both", expand=True, pady=(self.px(6), 0))
        bar = self.tk.Scrollbar(frame, width=self.px(11))
        made = self.tk.Listbox(frame, font=self.font, bg=FIELD, fg=TEXT, relief="flat", bd=0, highlightthickness=1, highlightbackground=LINE, highlightcolor=ON,
                               activestyle="underline", height=4, width=10,
                               selectmode="extended" if several else "browse", exportselection=False, selectbackground=CHOSEN, selectforeground="#ffffff",
                               yscrollcommand=bar.set)
        bar.configure(command=made.yview)
        bar.pack(side="right", fill="y")
        made.pack(side="left", fill="both", expand=True)
        made.bind("<<ListboxSelect>>", lambda event: picked())
        made.note = self.label(made, "", bg=FIELD, font=self.font)
        return made

    def rows(self, box: Any, lines: list[str], note: str) -> None:
        box.delete(0, "end")
        box.insert("end", *lines)
        box.note.configure(text=note)
        if lines or not note:
            box.note.place_forget()
        else:
            box.note.place(x=self.px(8), y=self.px(6), relwidth=1, width=-self.px(16))

    def _frame(self) -> None:
        tk, px = self.tk, self.px
        head = tk.Frame(self.root, bg=PANEL)
        head.pack(fill="x")
        self.heads = {}
        for name, text in TABS:
            one = tk.Button(head, text=text, command=lambda name=name: self.show(name), relief="flat", bd=0, font=self.font, bg=PANEL, activebackground=PANEL,
                            activeforeground=TEXT, cursor="hand2", padx=px(9), pady=px(6), highlightthickness=1, highlightbackground=PANEL, highlightcolor=ON)
            one.pack(side="left")
            self.heads[name] = one
        self.pin = tk.Button(head, command=self.turn_pin, relief="flat", bd=0, font=self.small, bg=PANEL, activebackground=PANEL, cursor="hand2", padx=px(8),
                             highlightthickness=1, highlightbackground=PANEL, highlightcolor=ON)
        self.pin.pack(side="right", fill="y")
        foot = tk.Frame(self.root, bg=PANEL)
        foot.pack(side="bottom", fill="x")
        self.button(foot, "설정 ↗", lambda: self.work("", self.desk.settings, self.say), small=True).pack(side="right", padx=px(6), pady=px(4))
        self.stopper = self.button(foot, "멈춤", self.stop, small=True)
        self.status = self.label(foot, "", bg=PANEL)
        self.status.pack(side="left", fill="x", expand=True, padx=(px(10), 0))
        self.told = self.label(self.root, "")
        self.told.pack(side="bottom", fill="x", padx=px(10), pady=(px(4), px(6)))
        self.basket = tk.Frame(self.root, bg=BG)
        self.basket.pack(side="bottom", fill="x", padx=px(10))
        self.basket_text = self.label(self.basket, "", fg=TEXT)
        self.basket_clear = self.button(self.basket, "비우기", self.empty, small=True)
        self.basket_clear.configure(bg=BG, fg=DIM)
        self.body = tk.Frame(self.root, bg=BG)
        self.body.pack(fill="both", expand=True, padx=px(10), pady=(px(4), 0))
        self.paint_pin()

    def paint_pin(self) -> None:
        self.pin.configure(text="항상 위 켬" if self.top else "항상 위 끔", fg=ON if self.top else DIM)

    def turn_pin(self) -> None:
        self.top = not self.top
        self.root.attributes("-topmost", self.top)
        self.paint_pin()

    def show(self, tab: str) -> None:
        if tab != self.tab:   # what was said belongs to the tab that is left
            self.say(self.working or "")
        inside = str(self.root.focus_get() or "").startswith(str(self.body) + ".")
        self.tab = tab
        for name, one in self.heads.items():
            one.configure(fg=TEXT if name == tab else DIM, font=self.bold if name == tab else self.font)
        for child in self.body.winfo_children():
            child.destroy()
        self.actions, self.chips, self.first = [], [], None
        getattr(self, "_tab_" + tab)()
        self.wait_or_not()
        self.paint_basket(self.picked)
        if inside and self.first:   # the keyboard goes on where it was
            self.first.focus_set()

    # -- 랜덤 --
    def _tab_draw(self) -> None:
        def choose(kind: str) -> None:
            if kind != self.kinds["draw"]:
                self.kinds["draw"] = kind
                self.drawn = None
                self.show("draw")

        def rate(letter: str) -> None:
            now = set(self.ratings) ^ {letter}
            self.ratings = "".join(one for one, _ in RATINGS if one in now) or letter
            paint()
        self.choices(self.row(self.body), DRAW, lambda: self.kinds["draw"], choose, waits=True)
        self.label(self.row(self.body), "조건 (비워 두시면 무작위로 뽑습니다)").pack(fill="x")
        self.entry(self.row(self.body, 2), "draw", self.draw).pack(fill="x", ipady=self.px(4))
        if self.kinds["draw"] != "characters":
            line = self.row(self.body)
            self.label(line, "등급").pack(side="left", padx=(0, self.px(6)))
            paint = self.choices(line, RATINGS, lambda: self.ratings, rate)
        low = self.tk.Frame(self.body, bg=BG)
        low.pack(side="bottom", fill="x")
        self.count = self.label(self.row(low, 4), "")
        self.count.pack(fill="x")
        first = self.row(low, 4)
        drawn = (lambda: self.drawn is not None)
        self.again = self.button(first, "뽑기", self.draw, main=lambda: self.drawn is None, waits=True)
        self.spread([self.again, self.button(first, "복사", self.copy_drawn, ready=drawn), self.button(first, "채팅에 넘기기", self.give_drawn, main=drawn, ready=drawn)])
        self.sheet = self.text(self.body, "")
        self.sheet.pack(fill="both", expand=True, pady=(self.px(6), 0))
        self.paint_drawn()

    def paint_drawn(self) -> None:
        row = self.drawn
        self.again.configure(text="다시 뽑기" if row else "뽑기")
        if row is None:
            return self.fill(self.sheet, "[뽑기]를 누르시면 여기에 나옵니다.")
        self.fill(self.sheet, f"{row['label']} · {row['sub']}\n{row['text']}" if row["kind"] == "characters" else row["text"])
        missing = row.get("not_on_the_post")
        self.count.configure(text=f"맞는 {row['unit']} {int(row['of'] or 0):,}개에서 뽑았습니다." + (f" 게시물에 없던 말은 앞에 더했습니다: {', '.join(missing)}" if missing else ""))

    def draw(self) -> None:
        kind, query = self.kinds["draw"], self.queries["draw"].get().strip()

        def done(row: dict[str, Any]) -> None:
            self.drawn = row
            self.say("")
            if self.tab == "draw":
                self.paint_drawn()
                self.wait_or_not()
        self.work("뽑고 있습니다.", lambda: self.desk.draw(kind, query, self.ratings), done)

    def copy_drawn(self) -> None:
        if self.drawn:
            self.copy(self.drawn["text"], "복사했습니다.")

    def give_drawn(self) -> None:
        if self.drawn:
            self.give(self.drawn)

    # -- 찾기 --
    def _tab_find(self) -> None:
        def choose(kind: str) -> None:
            if kind != self.kinds["find"]:
                self.kinds["find"] = kind
                self.found, self.found_for = [], None
                self.show("find")
                if self.queries["find"].get().strip():
                    self.find()
        line = self.row(self.body)
        press = self.button(line, "찾기", self.find, main=lambda: not self.chosen(), waits=True)
        press.pack(side="right", padx=(self.px(4), 0))
        self.entry(line, "find", self.find).pack(side="left", fill="both", expand=True)
        self.choices(self.row(self.body), FIND, lambda: self.kinds["find"], choose, waits=True)
        low = self.tk.Frame(self.body, bg=BG)
        low.pack(side="bottom", fill="x")
        self.detail = self.label(self.row(low, 4), "")
        self.detail.pack(fill="x")
        first = self.row(low, 4)
        self.spread([self.button(first, "그림으로 보기 ↗", self.see_found, waits=True, ready=lambda: bool(self.found)),
                     self.button(first, "채팅에 넘기기", self.give_found, main=lambda: bool(self.chosen()), ready=lambda: bool(self.chosen()))])
        self.names = self.list(self.body, self.pick_found, several=True)
        self.paint_found()

    def paint_found(self) -> None:
        lines = []
        for at, row in enumerate(self.found, 1):
            tail = f"{row['sub']} · {row['text']}" if row.get("id") else f"{row['label']} · {row['sub']}" if row["sub"] else row["label"]
            lines.append(f" {at}  {tail}")   # sets of one name differ only in their tags
        self.rows(self.names, lines, "맞는 것이 없습니다. 다른 말로 찾아 보세요." if self.found_for else
                  "한국어로 찾으셔도 됩니다." if self.kinds["find"] == "tags" else "검색어 없이 누르시면 무작위로 보여 드립니다.")
        self.names.yview(0)
        self.detail.configure(text="목록에서 고르시면 내용이 여기에 나옵니다." if self.found else "")
        self.wait_or_not()

    def find(self) -> None:
        kind, query = self.kinds["find"], self.queries["find"].get().strip()
        if kind == "tags" and not query:
            return self.say("찾으실 말을 적어 주세요.")

        def done(answer: dict[str, Any]) -> None:
            self.found, self.found_for = answer["rows"], (kind, query)
            total = answer.get("total")
            self.say("" if not self.found or self.tab != "find" else
                     f"모두 {total:,}개 중 {len(self.found)}개입니다." if total and total > len(self.found) else f"{len(self.found)}개를 찾았습니다.")
            if self.tab == "find":
                self.paint_found()
        self.work("찾고 있습니다.", lambda: self.desk.find(kind, query), done)

    def chosen(self) -> list[dict[str, Any]]:
        return [self.found[at] for at in self.names.curselection() if at < len(self.found)]

    def pick_found(self) -> None:
        rows = self.chosen()
        if rows:
            self.detail.configure(text=rows[0]["text"] if len(rows) == 1 else ", ".join(row["label"] for row in rows))
        self.wait_or_not()

    def see_found(self) -> None:
        if not self.found_for:
            return
        (kind, query), rows = self.found_for, self.found
        self.work("여는 중입니다.", lambda: self.desk.pictures(kind, query, rows), self.say)

    def give_found(self) -> None:
        rows = self.chosen()
        if rows and rows[0]["kind"] not in ("characters", "tags", "artists") and len(rows) > 1:
            return self.say("세트는 하나씩 넘겨 주세요.")
        if rows:
            self.give(*rows)

    # -- 기록 --
    def _tab_log(self) -> None:
        def choose(kind: str) -> None:
            self.kinds["log"] = kind
            self.show("log")
        self.choices(self.row(self.body), LOG, lambda: self.kinds["log"], choose, waits=True)
        low = self.tk.Frame(self.body, bg=BG)
        low.pack(side="bottom", fill="x")
        images = self.kinds["log"] == "images"
        one = (lambda: self.one_logged() is not None)
        if images:
            self.which = self.label(self.row(low), "고른 그림을")
            self.which.pack(fill="x")
            wishes = self.row(low, 2)
            self.spread([self.button(wishes, text, lambda wish=wish: self.change_logged(wish), waits=True, small=True, ready=one)
                         for text, wish in (("크게 ↗", "크게 해줘"), ("다듬기 ↗", "다듬어줘"), ("일부 고치기 ↗", "일부를 고쳐줘"))])
        first = self.row(low)
        self.spread([*([self.button(first, "그림으로 보기 ↗", self.see_logged, waits=True, ready=one)] if images else []),
                     self.button(first, "프롬프트 복사" if images else "태그 복사", self.copy_logged, ready=one)])
        self.button(self.row(low, 4), "채팅에 넘기기", self.give_logged, main=one, ready=one).pack(fill="x")
        self.lines = self.list(self.body, self.pick_logged, several=False)
        self.logged = []
        what = self.kinds["log"]

        def done(rows: list[dict[str, Any]]) -> None:
            if self.tab != "log" or self.kinds["log"] != what:
                return
            self.logged = rows
            today = time.strftime("%Y-%m-%d")
            lines = []
            for row in rows:
                day, _, clock = row["time"].partition(" ")
                lines.append(f" {clock[:5] if day == today else day[5:]}  {row['label']} · {row['sub']}")
            self.rows(self.lines, lines, "에이전트가 만든 그림이 아직 없습니다." if images else "에이전트가 찾은 장면이 아직 없습니다.")
            if rows:
                self.lines.selection_set(0)
            self.pick_logged()
        self.aside(lambda: agent_remote.log(self.desk.source, what), done)

    def one_logged(self) -> dict[str, Any] | None:
        at = self.lines.curselection()
        return self.logged[at[0]] if at and at[0] < len(self.logged) else None

    def pick_logged(self) -> None:
        row = self.one_logged()
        if row and row["kind"] == "image":
            self.which.configure(text="고른 그림을" if row["sub"] == "1장" else f"고른 {row['sub']} 중 마지막 그림을")
        self.wait_or_not()

    def change_logged(self, wish: str) -> None:
        if row := self.one_logged():
            self.work("여는 중입니다.", lambda: self.desk.change(wish, row), self.say)

    def see_logged(self) -> None:
        if row := self.one_logged():
            self.work("여는 중입니다.", lambda: self.desk.image_page(row["session"], row["image"]), self.say)

    def copy_logged(self) -> None:
        if row := self.one_logged():
            self.copy(row["text"], "복사했습니다.")

    def give_logged(self) -> None:
        if row := self.one_logged():
            self.give(row)

    # -- 안내 --
    def _tab_help(self, topic: str = "") -> None:
        if topic:
            self.button(self.row(self.body), "← 돌아가기", lambda: self.show("help"), small=True).pack(side="left")
            box = self.text(self.body, GUIDES[topic])
            box.pack(fill="both", expand=True, pady=(self.px(6), 0))
            return

        def open_topic(name: str) -> None:
            for child in self.body.winfo_children():
                child.destroy()
            self._tab_help(name)
        self.label(self.row(self.body), "채팅에서 이렇게 말해 보세요. 누르시면 복사됩니다.").pack(fill="x")
        for line in SAY:
            one = self.button(self.row(self.body, 3), line, lambda line=line: self.copy(line, "문장을 복사했습니다. 채팅에 붙여 넣어 주세요."))
            one.configure(anchor="w", pady=self.px(3))
            one.pack(fill="x")
        self.label(self.row(self.body, 7), "자세한 안내").pack(fill="x")
        self.spread([self.button(line_, name, lambda name=name: open_topic(name)) for line_ in [self.row(self.body, 2)] for name in GUIDES])

    # -- handing over --
    def give(self, *rows: dict[str, Any]) -> None:
        try:
            kept = self.desk.give(list(rows))
        except (ValueError, OSError):
            return self.say("넘기지 못했습니다. 다시 눌러 주세요.")
        self.changed = time.monotonic()
        self.paint_basket(kept)
        self.copy(agent_remote.sentence(kept), "문장을 복사했습니다. 채팅에 붙여 넣어 주세요.")

    def empty(self) -> None:
        try:
            agent_remote.clear(self.desk.source)
        except (ValueError, OSError):
            return self.say("비우지 못했습니다. 다시 눌러 주세요.")
        self.changed = time.monotonic()
        self.paint_basket({})
        self.say("")

    def paint_basket(self, rows: dict[str, Any]) -> None:
        self.picked = rows
        text = "넘긴 것: " + " · ".join(f"{agent_remote.KINDS[kind]} {row['label']}" for kind, row in rows.items()) if rows and self.tab != "help" else ""
        if text == self.basket_text.cget("text"):
            return
        self.basket_text.configure(text=text)
        for part in (self.basket_clear, self.basket_text):
            part.pack_forget()
        self.basket.configure(height=1)   # an emptied frame keeps its size by itself
        if text:
            self.basket_clear.pack(side="right", pady=(self.px(4), 0))
            self.basket_text.pack(side="left", fill="x", expand=True, pady=(self.px(4), 0))

    def copy(self, text: str, told: str) -> None:
        if self.set_clipboard(text):
            self.say(told)
        else:
            self.say("복사하지 못했습니다. 다시 눌러 주세요.")

    def set_clipboard(self, text: str) -> bool:
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(text)
            self.root.update_idletasks()
            return True
        except self.tk.TclError:   # another program holds it
            return False

    def say(self, text: str) -> None:
        self.told.configure(text=text or "")

    # -- work beside the window --
    def aside(self, do: Callable[[], Any], then: Callable[[Any], None], failed: Callable[[str], None] | None = None) -> None:
        def run() -> None:
            try:
                answer = do()
            except Trouble as exc:
                self.results.put((failed or self.say, str(exc)))
            except Exception as exc:   # a window must not go silent
                self.results.put((failed or self.say, f"지금은 할 수 없습니다. ({type(exc).__name__})"))
            else:
                self.results.put((then, answer))
        threading.Thread(target=run, daemon=True).start()

    def work(self, told: str, do: Callable[[], Any], then: Callable[[Any], None]) -> None:
        """One thing at a time; the server does them one after the other anyway."""
        if self.working is not None:
            return
        self.working, self.since = told or "여는 중입니다.", time.monotonic()
        self.say(self.working)
        self.wait_or_not()

        def ended(use: Callable[[Any], None]) -> Callable[[Any], None]:
            def end(answer: Any) -> None:
                self.working = None
                self.wait_or_not()
                use(answer)
            return end
        self.aside(do, ended(then), ended(self.say))

    def wait_or_not(self) -> None:
        """Every button as it is now: blue when it is the next thing to press, dull when it has nothing to do."""
        for one, main, waits, ready in self.actions:
            can, blue = ready() and not (waits and self.working is not None), main is not None and main()
            one.configure(state="normal" if can else "disabled", **({"bg": PANEL} if not can else BLUE if blue else PLAIN))
            if main is not None:
                one.configure(font=self.bold if blue else self.font)
        for one in self.chips:
            one.configure(state="normal" if self.working is None else "disabled")

    def _pump(self) -> None:
        if self.closed.is_set():
            return
        with suppress(queue.Empty):
            while True:
                then, answer = self.results.get_nowait()
                try:
                    then(answer)
                except self.tk.TclError:   # the tab it belongs to is gone
                    pass
        if self.working and time.monotonic() - self.since > 4:
            self.say(self.working + (" 그림을 만드는 중이라 끝난 뒤에 보여 드립니다." if "만드는 중" in self.status.cget("text") else " 처음 한 번은 30초쯤 걸립니다."))
        self.next = self.root.after(60, self._pump)

    def stop(self) -> None:
        if job := self.job:
            self.aside(lambda: self.desk.stop(job), self.say)

    def paint_state(self, state: dict[str, Any]) -> None:
        self.status.configure(text=f"{state['engine']} · {state['say']}")
        self.job = state["job"]
        if self.job:
            self.stopper.pack(side="right", pady=self.px(4))
        else:
            self.stopper.pack_forget()
        if state["at"] > self.changed:   # else it was read before the last press
            self.paint_basket(state["picked"])

    def front(self, _: Any = None) -> None:
        self.root.deiconify()
        self.root.lift()
        self.root.attributes("-topmost", True)
        self.root.after(300, lambda: self.root.attributes("-topmost", self.top))

    def _watch(self) -> None:
        """Beside the window: is it asked for again, does an update start, what is the server doing."""
        from core.agent_server import update_starting
        sign, asked = self.desk.folder / "show", 0.0
        while not self.closed.wait(0.3):
            with suppress(OSError):
                if sign.exists():
                    sign.unlink()
                    self.results.put((self.front, None))
            if time.monotonic() - asked < 1.5:
                continue
            asked = time.monotonic()
            if update_starting(agent_link.ROOT):
                self.results.put((lambda _: self.close(), None))
                return
            with suppress(OSError, ValueError):
                self.results.put((self.paint_state, self.desk.state()))

    def close(self) -> None:
        self.closed.set()
        self.desk.remember({"x": self.root.winfo_x(), "y": self.root.winfo_y(), "w": self.root.winfo_width(), "h": self.root.winfo_height(), "tab": self.tab,
                            "draw": self.kinds["draw"], "find": self.kinds["find"], "log": self.kinds["log"], "ratings": self.ratings, "top": self.top})
        self.root.after_cancel(self.next)
        self.root.destroy()


class Only:
    """Held while a window is open; the system lets go of it however the process ends."""

    def __init__(self, file: Path):
        file.parent.mkdir(parents=True, exist_ok=True)
        self.file = file.open("a+b")

    def held(self) -> bool:
        try:
            if os.name == "nt":
                import msvcrt
                self.file.seek(0)
                msvcrt.locking(self.file.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.file, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except OSError:
            return False


def main(args: Any) -> int:
    desk = Desk(args)
    only = Only(desk.folder / "window.lock")
    if not only.held():   # the open one sees the file `show` and comes to the front
        return 0
    if os.name == "nt":
        import ctypes
        with suppress(AttributeError, OSError):
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        with suppress(AttributeError, OSError):   # its own button in the task bar, not Python's
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("NAIA.Remote")
    import tkinter as tk
    root = tk.Tk()
    Window(root, desk)
    root.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit("Run NAIA_cli.py remote")
