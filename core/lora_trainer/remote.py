"""NAIA 와 학습 서버(lora_training/trainer.py) 사이 - 연결, 그림 보내기, 학습 시작, 진행 화면 열기.

학습 서버는 NAIA 와 따로 산다: 필요할 때 깨우고, 학습이 끝나면 스스로 꺼진다. NAIA 를 꺼도 학습은 이어진다.
"""
from __future__ import annotations

import json
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import quote

from lora_training import launch, trainer

Error = trainer.TrainerError
SCRIPT = Path(trainer.__file__).resolve()
_WAKE = threading.Lock()
_seen: tuple[str, str, float] = ("", "", 0.0)


def home() -> Path:
    return trainer.default_home().expanduser().resolve()


def _run(*args: str, stdin: str | None = None, seconds: int = 100) -> dict:
    """trainer.py 를 한 번 거친다. 거기서 띄운 서버 · 터널은 NAIA 의 자식이 아니라서 NAIA 를 꺼도 남는다."""
    try:
        done = subprocess.run([sys.executable, "-X", "utf8", str(SCRIPT), "--home", str(home()), *args], input=stdin, stdin=None if stdin is not None else subprocess.DEVNULL,
                              capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=seconds, creationflags=trainer.NO_WINDOW)
    except subprocess.TimeoutExpired as exc:
        raise Error("not_started", "학습 서버가 제때 답하지 않았습니다.", 503) from exc
    try:
        result = json.loads(done.stdout)
    except ValueError as exc:
        raise Error("internal", "학습기 실행에 실패했습니다: " + (done.stderr.strip()[-300:] or str(done.returncode)), 500) from exc
    if not result.get("ok"):
        raise Error(result.get("code") or "internal", result.get("error") or "학습기 실행에 실패했습니다.", 409)
    return result


def _view(result: dict) -> dict:
    return {key: result[key] for key in ("kind", "host", "url", "id", "status")}


def _current(expect: str) -> dict:
    link = trainer.connection(home())
    if not link:
        raise Error("not_linked", "연결된 학습기가 없습니다.", 409)
    if expect and trainer.id_of(link["token"]) != expect:
        raise Error("link_changed", "다른 학습기로 연결이 바뀌었습니다.", 409)
    return link


def _woken(expect: str) -> tuple[str, str]:
    """깨운 학습기의 (주소, 키). 깨우는 사이 연결이 바뀌었으면 그 주소에 다른 학습기의 키를 보내지 않는다."""
    woke = wake()
    _current(expect)
    return woke["url"], _current(woke["id"])["token"]


def _reach(expect: str) -> tuple[str, str]:
    """지금 연결의 (주소, 키). 그 주소에 정말 그 학습기가 있는지 보고, 없으면 깨운다."""
    link = _current(expect)
    token = link["token"]
    url = link.get("url") or (f"http://127.0.0.1:{trainer.load(home())['port']}" if link["kind"] == "local" else "")
    global _seen
    if _seen[:2] != (url, token) or time.monotonic() - _seen[2] > 10:      # 다른 서버가 그 자리를 쓰고 있으면 키를 보내지 않는다
        if not url or not trainer.alive(url, token):
            url, token = _woken(expect)
        _seen = (url, token, time.monotonic())
    return url, token


def _ask(expect: str, path: str, method: str = "GET", data: bytes | None = None, timeout: int = 60) -> tuple[dict, str]:
    """(답, 서버 주소). 꺼졌거나 끊겼으면 깨우고 한 번 더 묻는다. expect = 창이 보고 있는 학습기 - 그새 연결이 바뀌었으면 보내지 않는다."""
    global _seen
    url, token = _reach(expect)
    try:
        return trainer.call(url, path, token, method, data, timeout), url
    except Error as exc:
        if exc.code != "unreachable":
            raise
        _seen = ("", "", 0.0)
    url, token = _woken(expect)
    return trainer.call(url, path, token, method, data, timeout), url


def wake() -> dict:
    with _WAKE:
        return _view(_run("connect"))


def linked() -> dict:
    """지금 무엇에 연결돼 있는지(깨우지 않는다)."""
    link = trainer.connection(home())
    from core.lora_trainer import local_install

    local = local_install.ready()                      # 엔진을 지우거나 바꾸면 설치한 학습기가 켜지지 않는다 - 그때는 다시 설치하게 한다
    return {"linked": bool(link) and (link["kind"] != "local" or local), "kind": (link or {}).get("kind", ""), "host": (link or {}).get("host", ""), "local": local,
            "last": "" if link else str((trainer.read_json(home() / "connection.json") or {}).get("address") or ""), "guide": str(SCRIPT.with_name("GUIDE.txt"))}


def unlink(expect: str) -> dict:
    """[연결 종료]. 학습기와 돌고 있는 학습은 건드리지 않는다. 다시 이을 때 쓸 주소만 남기고 키는 지운다."""
    global _seen
    with _WAKE:                                        # 깨우는 중이면 그 결과가 연결을 되살리지 않게 끝나기를 기다린다
        link = _current(expect)
        trainer.write_json(home() / "connection.json", {"kind": "none", "address": link.get("host") or (link.get("url", "") if link["kind"] == "url" else "")}, private=True)
        _seen = ("", "", 0.0)
    return linked()


def link(address: str, key: str = "") -> dict:
    address = address.strip()
    with _WAKE:
        if not address:
            return _view(_run("link"))
        if address.startswith(("http://", "https://")):
            return _view(_run("link", "--url", address, stdin=key))
        host = address.removeprefix("ssh ").strip()
        trainer.ssh_command(host)
        return _view(_run("link", "--ssh", host))


def job(expect: str, name: str) -> dict:
    return _ask(expect, f"/jobs/{quote(name, safe='')}", timeout=10)[0]["job"]


def send(expect: str, dataset: str, name: str, data: bytes) -> dict:
    return _ask(expect, f"/datasets/{quote(dataset, safe='')}/{quote(name, safe='')}", "PUT", data, 300)[0]


def drop(expect: str, dataset: str) -> dict:
    """보내다 만 그림을 치운다."""
    return _ask(expect, f"/datasets/{quote(dataset, safe='')}", "DELETE", timeout=30)[0]


def start(expect: str, params: dict) -> dict:
    return _ask(expect, "/jobs", "POST", json.dumps(params).encode(), 120)[0]["job"]


def jobs(expect: str) -> dict:
    """지난 학습까지 모두(새것부터)."""
    return {"jobs": _ask(expect, "/jobs", timeout=20)[0]["jobs"]}


def stop(expect: str, name: str) -> dict:
    return _ask(expect, f"/jobs/{quote(name, safe='')}/stop", "POST", b"{}", 30)[0]["job"]


def sample(expect: str, name: str, filename: str) -> bytes:
    """에폭마다 나온 예시 그림 한 장."""
    url, token = _reach(expect)
    request = urllib.request.Request(f"{url.rstrip('/')}/jobs/{quote(name, safe='')}/samples/{quote(filename, safe='')}", headers={"Authorization": f"Bearer {token}"})
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=30) as source:
            return source.read(trainer.MAX_FILE)
    except urllib.error.HTTPError as exc:
        raise Error("not_found", "예시 그림이 없습니다.", 404) from exc
    except OSError as exc:
        raise Error("unreachable", f"학습 서버에 닿지 않습니다: {exc}", 503) from exc


def selftest(expect: str) -> dict:
    """[짧게 시험하기] - 만들어 낸 그림 4장으로 10스텝(trainer.py selftest 와 같다). GPU 를 쓴다. 결과는 LoRA 폴더에 넣지 않는다."""
    name = time.strftime("selftest_%m%d_%H%M%S")
    try:
        for index in range(4):
            send(expect, name, f"{index}.png", trainer.fake_png(index))
            send(expect, name, f"{index}.txt", f"abstract, gradient, test {index}".encode())
        return start(expect, {"name": name, "dataset": name, "images": 4, "max_steps": 10, "epochs": 1, "publish": False})
    except Error as exc:
        if exc.code != "unreachable":                  # 답만 못 받고 시작됐을 수 있다 - 그때는 두고, 거절당했을 때만 치운다
            try:
                drop(expect, name)
            except Error:
                pass
        raise


def open_result(expect: str, name: str) -> dict:
    """결과 폴더를 연다 - 학습기가 이 PC 에 있을 때만."""
    if _current(expect)["kind"] != "local":
        raise Error("not_here", "원격에서 만든 결과는 폴더를 열 수 없습니다.", 409)
    run = home() / "runs" / trainer.valid_name(name)
    if not (run / "job.json").is_file():
        raise Error("not_found", "그 이름의 학습이 없습니다.", 404)
    try:
        launch.open_folder(launch.result_dir(run))
    except (OSError, ValueError) as exc:
        raise Error("not_opened", f"결과 폴더를 열지 못했습니다: {exc}", 500) from exc
    return {}


def open_file(expect: str, name: str):
    """(파일 이름, 크기, 읽을 것) - 마지막 LoRA. 이름순의 끝이 번호 없는 완성 파일이고, 중지했으면 그때 저장한 것이다."""
    answer, url = _ask(expect, f"/jobs/{quote(name, safe='')}", timeout=10)
    files = answer["job"]["files"]
    if not files:
        raise Error("not_found", "받을 LoRA 가 없습니다.", 404)
    filename = files[-1]["name"]
    request = urllib.request.Request(f"{url.rstrip('/')}/jobs/{quote(name, safe='')}/files/{quote(filename, safe='')}",
                                     headers={"Authorization": f"Bearer {_current(expect)['token']}"})
    try:
        source = urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=60)
    except urllib.error.HTTPError as exc:
        raise Error("refused", f"학습 서버가 {exc.code} 로 답했습니다.", 502) from exc
    except OSError as exc:
        raise Error("unreachable", f"학습 서버에 닿지 않습니다: {exc}", 503) from exc
    return filename, source.headers.get("Content-Length", ""), source


def monitor(expect: str = "") -> str:
    """진행 화면 주소(한 번 쓰는 표가 붙어 있다)."""
    answer, url = _ask(expect, "/ticket", "POST", b"{}")
    return url + answer["path"]
