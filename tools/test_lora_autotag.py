"""LoRA 학습용 캡션 - 랜덤 프롬프트만 남기기 · 저장할 때 함께 쓰기([자동 태깅 활성화]). 생성 API 만 가짜다."""
import asyncio
import io
import shutil
import subprocess
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image

from app.backend.server import result_display_routes
from app.backend.server.lora_trainer_routes import register_lora_trainer_routes
from core.headless_generation_service import HeadlessGenerationService
from core.lora_trainer import contract, sidecar
from core.web_session_context import InMemoryTokenManager, WebSessionContext

PROMPT = """1girl, 1.2::chiaroscuro, film grain ::, artist:somebody

#랜덤프롬프트
smile, white dress, long hair

detailed skin texture, high contrast, best quality"""
CAPTION = "1girl, smile, white dress, long hair"


@pytest.fixture
def context(tmp_path):
    made = WebSessionContext(repo_root=tmp_path, token_manager=InMemoryTokenManager({"nai_token": "test-token"}),
                             headless_generation_execute_enabled=False)
    made.remote_params.update(model="NAID4.5F", width=832, height=1216, steps=28)
    return made


def generate(context, prompt=PROMPT):
    context.prompt_text = prompt
    service, png = HeadlessGenerationService(context), io.BytesIO()
    image = Image.new("RGB", (8, 8), "white")
    image.save(png, format="PNG")
    service._api_service = lambda: SimpleNamespace(
        call_generation_api=lambda *_a, **_k: {"status": "success", "image": image.copy(), "raw_bytes": png.getvalue()})
    return service.execute_request(service.enqueue_remote_request({"type": "generate"}).request).item


@pytest.fixture
def client(context):
    app = FastAPI()
    register_lora_trainer_routes(app, context, run_in_thread=asyncio.to_thread)
    with TestClient(app) as made:
        yield made


def test_caption_keeps_only_the_random_part(context):
    made = contract.from_item(generate(context))
    assert (made["caption"], made["basis"]) == (CAPTION, "random")
    assert {"chiaroscuro", "film grain", "artist:somebody", "high contrast", "best quality"} <= set(made["removed"])
    assert not set(made["removed"]) & set(CAPTION.split(", "))


def test_without_a_random_part_the_whole_prompt_is_used(context):
    made = contract.from_item(generate(context, "1girl, smile, film grain"))
    assert (made["caption"], made["basis"]) == ("1girl, smile, film grain", "final")


def test_a_negative_group_opened_in_the_prefix_does_not_leak():
    raw = "-1::blurry\n\n#랜덤프롬프트\nsmile ::, hat"
    item = SimpleNamespace(generation_params={"_raw_input": raw, "input": raw}, prompt_context={})
    assert contract.from_item(item)["caption"] == "hat"


@pytest.mark.parametrize("webp", [False, True])
def test_saving_writes_the_caption_beside_the_picture(context, webp):
    context.auto_save_state.update(lora_captions=True, save_as_webp=webp)
    path = sidecar.Path(context.save_history_item(generate(context))["path"])
    assert path.suffix == (".webp" if webp else ".png") and path.with_suffix(".txt").read_text(encoding="utf-8") == CAPTION


def test_every_way_of_saving_writes_it(context):
    context.auto_save_state["lora_captions"] = True
    service = context._save_service()
    generate(context)
    bulk = service.save_unsaved_history()["paths"]
    chosen = service.save_history_items([generate(context)])["paths"]
    fresh = service.quicksave_item(generate(context))
    assert fresh["mode"] == "write" and len(bulk + chosen) == 2
    for path in [*bulk, *chosen, fresh["path"]]:
        assert sidecar.Path(path).with_suffix(".txt").read_text(encoding="utf-8") == CAPTION


@pytest.mark.parametrize("state", [{}, {"lora_captions": False}])
def test_off_by_default(context, state):
    context.auto_save_state.update(state)
    path = sidecar.Path(context.save_history_item(generate(context))["path"])
    assert path.is_file() and not list(path.parent.glob("*.txt"))


def test_a_picture_never_shares_its_name_with_another_text_or_picture(context):
    context.auto_save_state["lora_captions"] = True
    folder = context._save_service().current_save_directory()
    folder.mkdir(parents=True)
    (folder / "00001.txt").write_text("my memo", encoding="utf-8")
    (folder / "00002.webp").write_bytes(b"x")
    names = [sidecar.Path(context.save_history_item(generate(context))["path"]).name for _ in range(2)]
    assert names == ["00001 (1).png", "00002 (1).png"]
    assert (folder / "00001.txt").read_text(encoding="utf-8") == "my memo"
    assert (folder / "00001 (1).txt").read_text(encoding="utf-8") == CAPTION


def test_a_failure_never_breaks_saving(context, monkeypatch):
    context.auto_save_state["lora_captions"] = True
    monkeypatch.setattr(contract, "from_item", lambda _item: 1 / 0)
    item = generate(context)
    assert sidecar.Path(context.save_history_item(item)["path"]).is_file() and item.filepath


def shortcut(context, item, mode):
    """뷰어 단축키 저장 - Ctrl+S 와 다른 길이다."""
    from core.headless_viewer_binding_service import HeadlessViewerBindingService

    return HeadlessViewerBindingService(context).copy_or_move(item, {"action": mode, "dest_path": ""})["path"]


@pytest.mark.parametrize("save", [lambda context, item, _mode: context._save_service().quicksave_item(item)["path"], shortcut])
@pytest.mark.parametrize("mode", ["copy", "move"])
def test_quicksave_takes_the_edited_caption_along(context, tmp_path, mode, save):
    context.auto_save_state.update(lora_captions=True, quicksave_mode=mode, quicksave_dir=str(tmp_path / "picked"))
    item = generate(context)
    source = sidecar.Path(context.save_history_item(item)["path"])
    source.with_suffix(".txt").write_text("smile, my own words", encoding="utf-8")
    target = sidecar.Path(save(context, item, mode))
    assert target.parent != source.parent
    assert target.with_suffix(".txt").read_text(encoding="utf-8") == "smile, my own words"
    assert source.with_suffix(".txt").exists() is (mode == "copy")


@pytest.mark.parametrize("mode", ["copy", "move"])
def test_the_shortcut_writes_a_caption_for_an_unsaved_picture(context, mode):
    context.auto_save_state["lora_captions"] = True
    assert sidecar.Path(shortcut(context, generate(context), mode)).with_suffix(".txt").read_text(encoding="utf-8") == CAPTION


def test_a_users_own_text_does_not_follow_a_moved_picture(context, tmp_path):
    context.auto_save_state.update(quicksave_mode="move", quicksave_dir=str(tmp_path / "picked"))
    item = generate(context)
    source = sidecar.Path(context.save_history_item(item)["path"])
    source.with_suffix(".txt").write_text("buy milk", encoding="utf-8")
    target = sidecar.Path(context._save_service().quicksave_item(item)["path"])
    assert target.is_file() and not target.with_suffix(".txt").exists()
    assert source.with_suffix(".txt").read_text(encoding="utf-8") == "buy milk"


@pytest.mark.parametrize("save", [lambda context, item, _mode: context._save_service().quicksave_item(item)["path"], shortcut])
@pytest.mark.parametrize("other", ["txt", "webp"])
def test_a_moved_caption_never_meets_another_file_even_when_switched_off(context, tmp_path, save, other):
    context.auto_save_state.update(lora_captions=True, quicksave_mode="move", quicksave_dir=str(tmp_path / "picked"), quicksave_folder="flat")
    item = generate(context)
    source = sidecar.Path(context.save_history_item(item)["path"])
    context.auto_save_state["lora_captions"] = False
    (tmp_path / "picked").mkdir()
    for name in (source.stem, f"{context.session_timestamp}_{source.stem}"):
        (tmp_path / "picked" / f"{name}.{other}").write_text("buy milk", encoding="utf-8")
    target = sidecar.Path(save(context, item, "move"))
    assert sidecar.read(target)["caption"] == CAPTION and not source.with_suffix(".txt").exists()


def test_a_picture_without_training_tags_gets_no_file(context):
    context.auto_save_state["lora_captions"] = True
    path = sidecar.Path(context.save_history_item(generate(context, "film grain\n\n#랜덤프롬프트\nhighres\n\nhigh contrast"))["path"])
    assert path.is_file() and not path.with_suffix(".txt").exists()


def test_moving_never_replaces_a_text_at_the_destination(tmp_path):
    mine, there = tmp_path / "a.txt", tmp_path / "b.txt"
    mine.write_text("smile", encoding="utf-8")
    there.write_text("memo", encoding="utf-8")
    assert sidecar.moved(mine, tmp_path / "b.png") is False
    assert (mine.read_text(encoding="utf-8"), there.read_text(encoding="utf-8")) == ("smile", "memo")


def picture(path, prompt="1girl, smile"):
    from PIL import PngImagePlugin

    info = PngImagePlugin.PngInfo()
    info.add_text("parameters", prompt + "\nNegative prompt: hat\nSteps: 20")
    Image.new("RGB", (4, 4)).save(path, pnginfo=info)


def test_the_caption_goes_to_the_trash_with_its_picture(tmp_path, monkeypatch):
    gone = []
    monkeypatch.setattr(result_display_routes, "_trash_file", lambda path: gone.append(path.name) or True)
    for name, text in (("a", "smile, edited"), ("b", "smile\nof mine"), ("c", None), ("d", "buy milk")):
        picture(tmp_path / f"{name}.png")
        if text:
            (tmp_path / f"{name}.txt").write_text(text, encoding="utf-8")
        assert result_display_routes._move_to_trash(tmp_path / f"{name}.png")
    (tmp_path / "a.webp").write_bytes(b"x")                       # 이름이 같은 다른 그림이 있으면 누구 것인지 모른다
    result_display_routes._move_to_trash(tmp_path / "a.webp")
    assert gone == ["a.png", "a.txt", "b.png", "c.png", "d.png", "a.webp"]


def test_a_memo_written_while_the_picture_is_being_trashed_stays(tmp_path, monkeypatch):
    gone, memo = [], tmp_path / "a.txt"
    picture(tmp_path / "a.png")
    memo.write_text("smile", encoding="utf-8")
    monkeypatch.setattr(result_display_routes, "_trash_file", lambda path: gone.append(path.name) or memo.write_text("two\nlines", encoding="utf-8"))
    assert result_display_routes._move_to_trash(tmp_path / "a.png") and gone == ["a.png"]


def record(raw, final):
    return contract.from_metadata({"generation_params": {"_raw_input": raw, "input": final}})


def test_only_what_the_random_part_really_gave():
    final = "1girl, film grain, smile, high contrast"
    raw = "1girl, film grain\n\n#랜덤프롬프트\n%s\n\nhigh contrast"
    assert record(raw % "smile", final)["caption"] == "1girl, smile"                         # 파일에 남은 기록(ComfyUI)도 같다
    assert record((raw % "smile").replace("\n", "\r\n"), final)["caption"] == "1girl, smile"
    assert record(raw % "smile, hat", final)["caption"] == "1girl, smile"                    # 실제로 쓰지 않은 태그
    assert record(raw % "highres", "1girl, film grain, highres, high contrast")["caption"] == "1girl"
    assert record(raw % "smile", "1girl, film grain, smilehigh contrast")["caption"] == "1girl, smile"      # 쉼표가 빠져 붙었다
    empty = record("film grain\n\n#랜덤프롬프트\nhighres\n\nhigh contrast", "film grain, highres, high contrast")
    assert empty["caption"] == "" and {"film grain", "high contrast"} <= set(empty["removed"])   # 프리셋 태그로 채우지 않는다
    assert record(raw % "__face__", final)["basis"] == "final"                               # 와일드카드가 무엇을 냈는지 모른다


def test_the_window_reads_the_record_then_the_saved_file(context, client):
    ask = lambda url: client.post("/api/lora-train/caption", json={"source": url})
    item = generate(context)
    url = f"/api/history/image/{item.history_id}"
    assert ask(url).json()["caption"] == CAPTION and ask(url).json()["basis"] == "random"
    context.auto_save_state["lora_captions"] = True
    assert ask("http://elsewhere" + url).status_code == 404
    path = sidecar.Path(context.save_history_item(item)["path"])
    path.with_suffix(".txt").write_text("smile, my own words", encoding="utf-8")
    assert (ask(url).json()["caption"], ask(url).json()["basis"]) == ("smile, my own words", "saved")
    assert {"film grain", "high contrast", "long hair"} <= set(ask(url).json()["removed"])      # 저장한 뒤에도 되살릴 수 있다
    root = context._save_service().current_save_directory()
    viewer = "/api/viewer/image/" + path.relative_to(root).as_posix()
    context.result_store.remove_item(item)                        # 재시작한 것과 같다 - 파일만 남았다
    assert ask(viewer).json()["caption"] == "smile, my own words"
    path.with_suffix(".txt").unlink()
    assert ask(viewer).json()["code"] == "NO_RECORD"


@pytest.mark.parametrize("url", ["/api/viewer/image/../../secret.png", "http://127.0.0.1/api/history/image/x", "/api/output-index/file?row=x",
                                 "/api/output-index/file", "/api/history/image/none", "C:/secret.png", ""])
def test_other_addresses_are_not_read(client, url):
    assert client.post("/api/lora-train/caption", json={"source": url}).status_code == 404


def test_the_switch_is_remembered(context, client):
    from core.headless_remote_ui_state_service import apply_remote_ui_state

    url = "/api/lora-train/autotag"
    assert client.get(url).json()["on"] is False
    assert client.post(url, json={"on": True}).json()["on"] is True
    assert client.post(url, json={"on": "yes"}).status_code >= 400
    assert client.post(url, json={"on": False}, headers={"Origin": "http://other"}).status_code == 403
    again = WebSessionContext(repo_root=context.repo_root, token_manager=InMemoryTokenManager({}), headless_generation_execute_enabled=False)
    apply_remote_ui_state(again)
    assert sidecar.enabled(again)


@pytest.mark.skipif(not shutil.which("node"), reason="node 가 없다")
def test_the_window():
    ran = subprocess.run(["node", str(sidecar.Path(__file__).with_name("test_lora_train_panel.mjs"))], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert ran.returncode == 0, ran.stderr
