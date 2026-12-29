"""lora_training/ 학습기 - GPU · 네트워크 · 실제 kohya 없이 도는 시험(가짜 학습 스크립트를 진짜 프로세스로 띄운다)."""
import importlib.util
import json
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

KIT = Path(__file__).resolve().parents[1] / "lora_training"
spec = importlib.util.spec_from_file_location("naia_lora_trainer_kit", KIT / "trainer.py")
trainer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(trainer)

FAKE = '''
import argparse, json, os, sys, time
from pathlib import Path
p = argparse.ArgumentParser(); p.add_argument("--output_dir"); p.add_argument("--output_name"); p.add_argument("--run_control", action="store_true")
a, _ = p.parse_known_args()
import fakedep
out = Path(a.output_dir); run = out / (a.output_name + "_run")
if "staged" in a.output_name:            # sd-scripts 의 실제 출력에서 옮긴 줄
    print("accelerator device: cuda\\nLoading Qwen3 text encoder...\\ncaching latents...\\n\\r100%|###| 9/9 [00:01<00:00]\\nmove vae to cpu to save memory", flush=True)
    time.sleep(3); print("Loading Anima DiT model with attn_mode=torch", flush=True)
    print("Generating sample images at step 0\\n\\rSampling:   4%|#  | 1/24 [00:01<00:26]\\rSampling:  29%|##| 7/24 [00:06<00:15,  1.08it/s]", end="", flush=True)
if "slowstart" in a.output_name: time.sleep(60)
if "boom" in a.output_name: raise RuntimeError("CUDA out of memory")
(run / "commands").mkdir(parents=True); (out / "sample").mkdir()
for part in ("e000000_00_20261223000000_42", "e000001_00_20261223000001_42"): (out / "sample" / f"{a.output_name}_{part}.png").write_bytes(part.encode())
def status(state, step):
    (run / "s.tmp").write_text(json.dumps({"state": state, "progress": {"global_step": step, "max_train_steps": 20, "epoch": 1}, "speed": {"eta_sec": 5}, "loss": {"average": 0.1}}))
    try: os.replace(run / "s.tmp", run / "status.json")
    except OSError: pass                     # kohya 도 이렇게 넘어간다(윈도에서 읽는 중이면)
for step in range(1, 21 if "long" not in a.output_name else 600):
    status("running", step); time.sleep(0.05)
    if list((run / "commands").glob("*.json")):
        (out / f"{a.output_name}-step{step}.safetensors").write_bytes(b"part"); status("stopped", step); sys.exit(0)
(out / f"{a.output_name}.safetensors").write_bytes(b"lora")
if "quiet" not in a.output_name: status("finished", 20)
'''


@pytest.fixture
def home(tmp_path, monkeypatch):
    root = tmp_path / "학습 home"
    scripts, deps, loras = root / "sd-scripts", root / "deps", tmp_path / "loras"
    for folder in (scripts, deps, loras):
        folder.mkdir(parents=True)
    (scripts / trainer.SCRIPT).write_text(FAKE, encoding="utf-8")
    (deps / "fakedep.py").write_text("", encoding="utf-8")
    for name in ("launch.py", "trainer.py", "monitor.html"):
        (root / name).write_bytes((KIT / name).read_bytes())
    models = {}
    for key in trainer.MODELS:
        (root / key).write_bytes(b"m")
        models[key] = str(root / key)
    trainer.write_json(root / "trainer.json", {"home": str(root), "python": sys.executable, "models": models, "loras_dir": str(loras), "own_env": False,
                                               "sd_scripts": str(scripts), "deps": str(deps), "comfy_urls": [], "host": "127.0.0.1", "port": 0,
                                               "token": "secret-key", "verified": True})
    monkeypatch.setattr(trainer, "gpu_info", lambda: [{"name": "Fake", "total_mb": 24000, "free_mb": 12000, "driver": "1"}])
    yield root
    for job in trainer.jobs(root):
        if job["active"]:
            (root / "runs" / job["name"] / "kill").touch()
            until(lambda: not trainer.job_state(root, job["name"])["active"])


def until(check, seconds=20):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if check():
            return True
        time.sleep(0.05)
    raise AssertionError("기다렸지만 되지 않았다")


def images(folder, count=2):
    folder.mkdir(parents=True, exist_ok=True)
    for index in range(count):
        (folder / f"a{index}.png").write_bytes(b"png%d" % index)
        (folder / f"a{index}.txt").write_text("1girl, solo", encoding="utf-8")
    return folder


def begin(home, tmp_path, name, **extra):
    count = trainer.import_images(home, name, images(tmp_path / f"src-{name}"))
    return trainer.start_job(home, {"name": name, "images": count, **extra})


def test_train_runs_to_the_end_and_puts_the_lora_in_comfyui(home, tmp_path):
    begin(home, tmp_path, "one")
    until(lambda: not trainer.job_state(home, "one")["active"])
    job = trainer.job_state(home, "one")
    assert (job["state"], job["published"]) == ("finished", True), job
    assert (tmp_path / "loras" / "one" / "one.safetensors").read_bytes() == b"lora"
    assert not list((tmp_path / "src-one").glob("*.npz"))


def test_finished_even_when_the_last_status_was_not_written(home, tmp_path):
    begin(home, tmp_path, "quiet")
    until(lambda: not trainer.job_state(home, "quiet")["active"])
    assert trainer.job_state(home, "quiet")["state"] == "finished"


def test_stop_while_training_keeps_what_was_made(home, tmp_path):
    begin(home, tmp_path, "long1")
    until(lambda: trainer.job_state(home, "long1")["state"] == "training")
    trainer.stop_job(home, "long1")
    until(lambda: not trainer.job_state(home, "long1")["active"])
    job = trainer.job_state(home, "long1")
    assert job["state"] == "stopped" and job["files"], job


def test_stop_while_preparing_ends_at_once(home, tmp_path):
    begin(home, tmp_path, "slowstart")
    until(lambda: (home / "runs" / "slowstart" / "alive").exists())
    trainer.stop_job(home, "slowstart")
    until(lambda: not trainer.job_state(home, "slowstart")["active"], 10)
    assert trainer.job_state(home, "slowstart")["state"] == "stopped"


def test_failure_tells_the_reason_and_publishes_nothing(home, tmp_path):
    begin(home, tmp_path, "boom")
    until(lambda: not trainer.job_state(home, "boom")["active"])
    job = trainer.job_state(home, "boom")
    assert job["state"] == "failed" and "out of memory" in job["error"], job
    assert not (tmp_path / "loras" / "boom").exists()


def test_a_vanished_process_is_not_shown_as_running(home, tmp_path, monkeypatch):
    begin(home, tmp_path, "gone")
    until(lambda: not trainer.job_state(home, "gone")["active"])
    run = home / "runs" / "gone"
    (run / "exit.json").unlink()                # 전원이 꺼지면 이 파일이 남지 않는다
    monkeypatch.setattr(trainer, "QUIET_SEC", -1)
    assert trainer.job_state(home, "gone")["state"] == "lost"


@pytest.mark.parametrize("change, code", [({"name": "../x"}, "bad_name"), ({"epochs": 0}, "bad_value"), ({"epochs": True}, "bad_value"),
                                          ({"extra": 1}, "bad_request"), ({"images": 5}, "count_mismatch"), ({"memory": "fast"}, "vram")])
def test_bad_requests_are_refused_before_anything_is_written(home, tmp_path, change, code):
    trainer.import_images(home, "ok", images(tmp_path / "src"))
    with pytest.raises(trainer.TrainerError) as caught:
        trainer.start_job(home, {"name": "ok", "images": 2, **change})
    assert caught.value.code == code
    assert not (home / "runs").exists()


def test_one_at_a_time_and_never_the_same_name(home, tmp_path):
    begin(home, tmp_path, "long2")
    with pytest.raises(trainer.TrainerError) as caught:
        begin(home, tmp_path, "other")
    assert caught.value.code == "busy"
    trainer.stop_job(home, "long2")
    until(lambda: not trainer.job_state(home, "long2")["active"])
    with pytest.raises(trainer.TrainerError) as caught:
        trainer.start_job(home, {"name": "long2"})
    assert caught.value.code == "name_exists"


def test_a_run_right_after_another_waits_for_the_memory(home, tmp_path, monkeypatch):
    begin(home, tmp_path, "first")
    until(lambda: not trainer.job_state(home, "first")["active"])
    free = iter([3000, 3000])
    monkeypatch.setattr(trainer, "gpu_info", lambda: [{"name": "Fake", "total_mb": 24000, "free_mb": next(free, 12000), "driver": "1"}])
    assert begin(home, tmp_path, "second", memory="save")["active"]


def test_missing_caption_and_same_stem_are_refused(home, tmp_path):
    source = images(tmp_path / "src")
    (source / "a0.txt").write_text("  ", encoding="utf-8")
    with pytest.raises(trainer.TrainerError) as caught:
        trainer.import_images(home, "x", source)
    assert caught.value.code == "no_caption"
    (source / "a0.txt").write_text("ok", encoding="utf-8")
    (source / "a0.jpg").write_bytes(b"j")
    with pytest.raises(trainer.TrainerError) as caught:
        trainer.import_images(home, "x", source)
    assert caught.value.code == "same_stem"


def test_a_changed_caption_drops_only_its_own_cache(home):
    trainer.put_file(home, "d", "a.txt", b"one")
    folder = home / "datasets" / "d"
    for name in ("a_anima_te.npz", "a_1024x1024_anima.npz", "a_b_anima_te.npz"):
        (folder / name).write_bytes(b"c")
    assert trainer.put_file(home, "d", "a.txt", b"one")["same"]
    assert (folder / "a_anima_te.npz").exists()
    trainer.put_file(home, "d", "a.txt", b"two")
    assert sorted(p.name for p in folder.glob("*.npz")) == ["a_1024x1024_anima.npz", "a_b_anima_te.npz"]


@pytest.fixture
def server(home):
    made = trainer.make_server(home)
    threading.Thread(target=made.serve_forever, daemon=True).start()

    def call(method, path, data=None, token="secret-key"):
        body = data if isinstance(data, (bytes, type(None))) else json.dumps(data).encode()
        request = urllib.request.Request(f"http://127.0.0.1:{made.server_address[1]}{path}", method=method, data=body, headers={"Authorization": f"Bearer {token}"})
        try:
            with urllib.request.urlopen(request, timeout=20) as response:
                raw = response.read()
                return response.status, json.loads(raw) if "json" in response.headers["Content-Type"] else raw
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read())
    call.port = made.server_address[1]
    yield call
    made.shutdown()
    made.server_close()


def test_only_health_answers_without_the_key(server):
    assert server("GET", "/health", token="")[1]["service"] == trainer.SERVICE
    for method, path in (("GET", "/status"), ("GET", "/jobs"), ("POST", "/jobs"), ("PUT", "/datasets/d/a.png"), ("POST", "/jobs/x/stop")):
        assert server(method, path, b"{}" if method != "GET" else None, token="wrong")[0] == 401, path


def test_the_whole_flow_over_http(server, home):
    assert server("GET", "/status")[1]["gpu"]["free_mb"] == 12000
    for name in ("그림 1", "b"):
        quoted = urllib.request.quote(name)
        assert server("PUT", f"/datasets/set1/{quoted}.png", b"img")[0] == 200
        assert server("PUT", f"/datasets/set1/{quoted}.txt", b"1girl")[0] == 200
    code, data = server("POST", "/jobs", {"name": "web1", "dataset": "set1", "images": 2})
    assert code == 200, data
    until(lambda: server("GET", "/jobs/web1")[1]["job"]["state"] == "finished")
    assert server("GET", "/jobs/web1/files/web1.safetensors") == (200, b"lora")
    assert server("GET", "/jobs/web1/files/..%2Fjob.json")[0] == 404
    assert server("GET", "/jobs/web1/log")[0] == 200


@pytest.mark.parametrize("path", ["/datasets/..%2F..%2Fx/a.png", "/datasets/d/..%2Fa.png", "/datasets/d/a.py", "/datasets/d/C%3Aa.png"])
def test_files_never_leave_the_dataset_folder(server, home, path):
    assert server("PUT", path, b"x")[0] == 422
    assert not (home / "datasets").exists()


def test_link_saves_only_a_working_key(server, tmp_path):
    url = f"http://127.0.0.1:{server.port}"
    with pytest.raises(trainer.TrainerError) as caught:
        trainer.link_url(tmp_path / "pc", url, "wrong")
    assert caught.value.code == "unauthorized" and not (tmp_path / "pc").exists()
    result = trainer.link_url(tmp_path / "pc", url, '\ufeff{"token": "secret-key"}\r\n')
    assert "secret-key" not in json.dumps(result)
    assert trainer.read_json(tmp_path / "pc" / "connection.json") == {"kind": "url", "url": url, "token": "secret-key"}


def test_a_wrong_download_is_removed(tmp_path):
    source = tmp_path / "s.bin"
    source.write_bytes(b"data")
    with pytest.raises(trainer.TrainerError):
        trainer.download(source.as_uri(), tmp_path / "out.bin", 4, "0" * 64)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["s.bin"]


def test_captions_go_to_a_new_folder_and_nothing_half_done(tmp_path):
    from PIL import Image, PngImagePlugin
    kit = importlib.util.spec_from_file_location("naia_lora_captions", KIT / "captions.py")
    captions = importlib.util.module_from_spec(kit)
    kit.loader.exec_module(captions)
    source = tmp_path / "src"
    source.mkdir()
    info = PngImagePlugin.PngInfo()
    info.add_text("parameters", "1girl, solo, artist:someone, {{blue hair}}, masterpiece\nNegative prompt: bad\nSteps: 28, Seed: 1, Size: 64x64")
    Image.new("RGB", (64, 64)).save(source / "a.png", pnginfo=info)
    result = captions.build(source, tmp_path / "new", "mystyle")
    assert result["ok"], result
    text = (tmp_path / "new" / "a.txt").read_text(encoding="utf-8")
    assert text.startswith("mystyle, 1girl, solo") and "blue hair" in text and "someone" not in text and "masterpiece" not in text
    assert [p.name for p in source.iterdir()] == ["a.png"]
    Image.new("RGB", (64, 64)).save(source / "bare.png")
    result = captions.build(source, tmp_path / "again")
    assert not result["ok"] and result["failed"][0]["file"] == "bare.png" and not (tmp_path / "again").exists()


def test_a_sample_picture_is_asked_for_every_epoch(home, tmp_path):
    begin(home, tmp_path, "pics")
    run = home / "runs" / "pics"
    asked = json.loads((run / "sample_prompts.json").read_text(encoding="utf-8"))
    assert [row["prompt"] for row in asked] == ["1girl, solo"] and asked[0]["seed"] == 42
    args = json.loads((run / "job.json").read_text(encoding="utf-8"))["args"]
    assert {"--sample_every_n_epochs=1", "--sample_at_first"} <= set(args)
    until(lambda: not trainer.job_state(home, "pics")["active"])
    assert [row["epoch"] for row in trainer.job_state(home, "pics")["samples"]] == [0, 1]
    begin(home, tmp_path, "nopics", sample="")
    assert not [a for a in json.loads((home / "runs" / "nopics" / "job.json").read_text(encoding="utf-8"))["args"] if a.startswith("--sample")]


def raw(port, method, path, headers):
    import http.client
    link = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    link.request(method, path, body=b"{}" if method == "POST" else None, headers=headers)
    response = link.getresponse()
    return response.status, dict(response.getheaders()), response.read()


def test_the_page_opens_once_per_ticket_and_can_only_watch_and_stop(server, home, tmp_path):
    begin(home, tmp_path, "watch")
    path = server("POST", "/ticket", {})[1]["path"]
    code, headers, _ = raw(server.port, "GET", path, {})
    assert (code, headers["Location"]) == (303, "/") and "secret-key" not in str(headers)
    assert "Set-Cookie" not in raw(server.port, "GET", path, {})[1]
    cookie = {"Cookie": headers["Set-Cookie"].split(";")[0]}
    assert raw(server.port, "GET", "/jobs", {})[0] == 401
    until(lambda: json.loads(raw(server.port, "GET", "/jobs/watch", cookie)[2])["job"]["samples"])
    name = trainer.job_state(home, "watch")["samples"][0]["name"]
    assert raw(server.port, "GET", f"/jobs/watch/samples/{name}", cookie)[0] == 200
    assert raw(server.port, "POST", "/jobs", cookie)[0] == 401
    assert raw(server.port, "POST", "/ticket", cookie)[0] == 401
    assert raw(server.port, "POST", "/jobs/watch/stop", {**cookie, "Origin": "http://127.0.0.1:1"})[0] == 401
    assert raw(server.port, "POST", "/jobs/watch/stop", {**cookie, "Origin": f"http://127.0.0.1:{server.port}"})[0] == 200


def test_the_server_turns_itself_off_only_after_the_work(home, tmp_path, monkeypatch):
    monkeypatch.setattr(trainer, "AFTER_JOB_SEC", 1)
    monkeypatch.setattr(trainer, "IDLE_SEC", 1)
    begin(home, tmp_path, "longer")
    made = trainer.make_server(home, auto_off=True)
    running = threading.Thread(target=made.serve_forever, daemon=True)
    running.start()
    threading.Thread(target=trainer.turn_off_when_done, args=(made,), daemon=True).start()
    running.join(6)
    assert running.is_alive()
    trainer.stop_job(home, "longer")
    running.join(15)
    made.server_close()
    assert not running.is_alive()


def test_this_pc_needs_no_link_and_the_server_starts_on_demand(home, monkeypatch):
    port, started, detach = trainer.free_port(0), [], trainer.detach
    trainer.write_json(home / "trainer.json", {**trainer.read_json(home / "trainer.json"), "port": port})
    monkeypatch.setattr(trainer, "detach", lambda *a: started.append(detach(*a)) or started[-1])
    try:
        result = trainer.connect(home)
        assert result["url"] == f"http://127.0.0.1:{port}" and "secret-key" not in json.dumps(result)
        assert trainer.connect(home)["url"] == result["url"] and len(started) == 1
        assert "/?ticket=" in trainer.monitor_url(home)
    finally:
        for process in started:
            process.terminate()
            process.wait(10)


@pytest.mark.parametrize("host, folder", [("-oProxyCommand=x", "~/a"), ("a b", "~/a"), ("ok", "~/a;reboot"), ("ok", "$(x)"), ("ok", "-x")])
def test_ssh_values_cannot_become_options_or_commands(tmp_path, monkeypatch, host, folder):
    monkeypatch.setattr(trainer.subprocess, "run", lambda *a, **k: pytest.fail("실행하면 안 된다"))
    with pytest.raises(trainer.TrainerError) as caught:
        trainer.link_ssh(tmp_path, host, folder)
    assert caught.value.code in ("bad_host", "bad_path")


@pytest.fixture
def naia(server, home, tmp_path, monkeypatch):
    """NAIA 의 API 를 진짜 학습 서버에 붙인다."""
    pytest.importorskip("fastapi")
    from types import SimpleNamespace

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.backend.server.lora_trainer_routes import register_lora_trainer_routes
    from core.lora_trainer import remote

    async def run(fn, *args):
        return fn(*args)
    pc = tmp_path / "pc"
    monkeypatch.setenv("NAIA_LORA_HOME", str(pc))
    monkeypatch.setattr(remote.trainer, "NO_WINDOW", trainer.NO_WINDOW)
    app = FastAPI()
    register_lora_trainer_routes(app, SimpleNamespace(), run_in_thread=run)
    with TestClient(app) as client:
        client.url, client.pc = f"http://127.0.0.1:{server.port}", pc
        yield client


def test_naia_links_sends_starts_and_opens_the_page_without_showing_the_key(naia, home):
    api = "/api/lora-train/"
    assert naia.get(api + "link").json()["linked"] is False
    assert naia.post(api + "start", json={"name": "x", "dataset": "x"}).json()["code"] == "not_linked"
    refused = naia.post(api + "link", json={"address": naia.url, "key": "wrong"})
    assert refused.status_code == 409 and refused.json()["code"] == "unauthorized"
    answers = [naia.post(api + "link", json={"address": naia.url, "key": "secret-key"}), naia.get(api + "link")]
    assert answers[1].json()["kind"] == "url"
    for index in range(3):
        for name, data in ((f"{index}.png", trainer.fake_png(index, 64)), (f"{index}.txt", b"1girl, solo")):
            answers.append(naia.put(api + "dataset", params={"dataset": "set", "name": name}, content=data))
    answers.append(naia.post(api + "start", json={"name": "fromnaia", "dataset": "set", "epochs": 1, "repeats": 1}))
    answers.append(naia.get(api + "job", params={"name": "fromnaia"}))
    answers.append(naia.post(api + "monitor", json={}))
    until(lambda: not trainer.job_state(home, "fromnaia")["active"])
    got = naia.get(api + "file", params={"name": "fromnaia"})                # 원격 결과를 이 PC 로 받는다
    assert got.content == b"lora" and 'filename="fromnaia.safetensors"' in got.headers["content-disposition"], got.text
    assert naia.get(api + "file", params={"name": "nothing"}).status_code == 404
    assert naia.post(api + "open-folder", params={"name": "fromnaia"}).json()["code"] == "not_here"
    assert [a.status_code for a in answers] == [200] * len(answers), [a.text for a in answers]
    assert "/?ticket=" in answers[-1].json()["url"]
    assert not any("secret-key" in a.text for a in answers)


def test_naia_training_apis_are_for_this_pc_only(naia):
    api = "/api/lora-train/"
    for headers in ({"Host": "remote.example"}, {"Origin": "http://evil.example"}):
        for method, path in (("GET", "link"), ("POST", "link"), ("POST", "start"), ("POST", "monitor"), ("PUT", "dataset?dataset=a&name=b.png"), ("GET", "job?name=a"),
                             ("GET", "file?name=a"), ("POST", "open-folder?name=a")):
            assert naia.request(method, api + path, headers=headers).status_code == 403
    assert naia.get(api + "manual", headers={"Host": "remote.example"}).status_code == 403
    assert "trainer.py" in naia.get(api + "manual").text


def test_time_left_counts_from_the_first_picture(tmp_path):
    import os
    folder = tmp_path / "output" / "sample"
    folder.mkdir(parents=True)
    progress = {"global_step": 10, "max_train_steps": 40}
    assert trainer.time_left(tmp_path, {"updated_at": 1100.0}, progress) is None
    first = folder / "a_e000000_00_1_42.png"
    first.write_bytes(b"x")
    os.utime(first, (1000, 1000))
    assert trainer.time_left(tmp_path, {"updated_at": 1100.0}, progress) == 300
    assert trainer.time_left(tmp_path, {"updated_at": 1100.0}, {**progress, "global_step": 0}) is None


def test_every_file_of_the_kit_exists_and_the_guides_point_at_real_ones():
    assert all((KIT / name).is_file() for name in trainer.KIT)
    text = (KIT / "GUIDE.txt").read_text(encoding="utf-8")
    copied = next(line for line in text.splitlines() if line.startswith("scp ") and "naia-lora-kit" in line)
    assert set(trainer.KIT) <= set(copied.split())


# ---- 리뷰에서 나온 결함 (2026-12-23) ----

def test_a_used_name_never_touches_the_pictures_it_was_trained_on(home, tmp_path):
    begin(home, tmp_path, "style1")
    until(lambda: not trainer.job_state(home, "style1")["active"])
    other = images(tmp_path / "other")
    (other / "a0.txt").write_text("something else", encoding="utf-8")
    for name in ("style1", "STYLE1"):
        with pytest.raises(trainer.TrainerError) as caught:
            trainer.import_images(home, name, other)
        assert caught.value.code == "name_exists"
    assert (home / "datasets" / "style1" / "a0.txt").read_text(encoding="utf-8") == "1girl, solo"
    with pytest.raises(trainer.TrainerError):
        trainer.drop_dataset(home, "style1")
    trainer.put_file(home, "halfsent", "a.png", b"x")
    trainer.drop_dataset(home, "halfsent")
    assert not (home / "datasets" / "halfsent").exists() and (home / "datasets" / "style1").is_dir()


def test_setup_refuses_a_folder_with_someone_elses_scripts(tmp_path, monkeypatch):
    from types import SimpleNamespace
    mine = tmp_path / "work" / "sd-scripts"
    mine.mkdir(parents=True)
    (mine / "edited.py").write_text("mine", encoding="utf-8")
    monkeypatch.setattr(trainer, "check", lambda *a: {"checks": []})
    monkeypatch.setattr(trainer, "resolve", lambda *a: {"models": {}, "own_env": False, "saved": {}})
    with pytest.raises(trainer.TrainerError) as caught:
        trainer.setup(SimpleNamespace(download_models=False, host=None, port=None), tmp_path / "work")
    assert caught.value.code == "home_in_use" and (mine / "edited.py").read_text(encoding="utf-8") == "mine"


def test_an_unreadable_status_still_stops_with_saving(home, tmp_path, monkeypatch):
    begin(home, tmp_path, "long3")
    until(lambda: trainer.job_state(home, "long3")["state"] == "training")
    read = trainer.read_json
    monkeypatch.setattr(trainer, "read_json", lambda path, fallback=None: fallback if Path(path).name == "status.json" else read(path, fallback))
    trainer.stop_job(home, "long3")
    monkeypatch.setattr(trainer, "read_json", read)
    assert not (home / "runs" / "long3" / "kill").exists()
    until(lambda: not trainer.job_state(home, "long3")["active"])
    assert trainer.job_state(home, "long3")["files"]


def test_a_cut_off_upload_leaves_the_old_file(server, home):
    import socket
    trainer.put_file(home, "cut", "a.png", b"whole picture")
    with socket.create_connection(("127.0.0.1", server.port)) as link:
        link.sendall(b"PUT /datasets/cut/a.png HTTP/1.1\r\nHost: x\r\nAuthorization: Bearer secret-key\r\nContent-Length: 13\r\n\r\nhalf")
        link.shutdown(socket.SHUT_WR)
        assert b" 422 " in link.recv(4096)
    assert (home / "datasets" / "cut" / "a.png").read_bytes() == b"whole picture"


def test_the_key_is_not_sent_to_another_trainer(server, tmp_path, monkeypatch):
    from core.lora_trainer import remote
    monkeypatch.setenv("NAIA_LORA_HOME", str(tmp_path / "pc"))
    url, sent = f"http://127.0.0.1:{server.port}", []
    trainer.write_json(tmp_path / "pc" / "connection.json", {"kind": "url", "url": url, "token": "for-another-one"})
    real = remote.trainer.call
    monkeypatch.setattr(remote.trainer, "call", lambda url, path, token="", *a, **k: sent.append(token) or real(url, path, token, *a, **k))
    monkeypatch.setattr(remote, "wake", lambda: (_ for _ in ()).throw(remote.Error("not_started", "x", 503)))
    with pytest.raises(remote.Error):
        remote.job("", "a")
    assert sent == [""]
    with pytest.raises(trainer.TrainerError) as caught:
        trainer.link_url(tmp_path / "pc2", url, "wrong")
    assert caught.value.code == "unauthorized"


def test_requests_for_a_trainer_that_is_no_longer_linked_are_refused(naia, home):
    api = "/api/lora-train/"
    link = naia.post(api + "link", json={"address": naia.url, "key": "secret-key"}).json()["id"]
    assert naia.put(api + "dataset", params={"dataset": "d", "name": "a.txt", "link": link}, content=b"x").status_code == 200
    late = naia.put(api + "dataset", params={"dataset": "d", "name": "b.txt", "link": "other"}, content=b"x")
    assert (late.status_code, late.json()["code"]) == (409, "link_changed") and not (home / "datasets" / "d" / "b.txt").exists()
    assert naia.delete(api + "dataset", params={"dataset": "d", "link": link}).status_code == 200
    assert not (home / "datasets" / "d").exists()


def test_a_start_from_another_process_waits_its_turn(home, tmp_path):
    import subprocess
    trainer.import_images(home, "first", images(tmp_path / "src"))
    code = ("import sys,importlib.util as u,pathlib\ns=u.spec_from_file_location('t',sys.argv[1]);t=u.module_from_spec(s);s.loader.exec_module(t)\n"
            "with t.starting(pathlib.Path(sys.argv[2])):\n print('held',flush=True);sys.stdin.read()")
    other = subprocess.Popen([sys.executable, "-X", "utf8", "-c", code, str(KIT / "trainer.py"), str(home)], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    try:
        assert other.stdout.readline().startswith(b"held")
        done = []
        waiting = threading.Thread(target=lambda: done.append(trainer.start_job(home, {"name": "first"})))
        waiting.start()
        time.sleep(1)
        assert not done and not (home / "runs" / "first").exists()
        other.stdin.close()
        waiting.join(10)
        assert done
    finally:
        other.kill()
        other.wait()


def test_a_long_sleep_of_the_computer_does_not_turn_the_server_off(home, tmp_path, monkeypatch):
    """절전에서 깨면 생존 신호가 한 번 낡아 보인다 - 그 한 번으로 끄지 않는다."""
    made = trainer.make_server(home, auto_off=True)
    made.touched -= 10_000
    seen, off = [], []
    monkeypatch.setattr(made, "shutdown", lambda: off.append(len(seen)))
    monkeypatch.setattr(trainer.time, "sleep", lambda _s: None)
    monkeypatch.setattr(trainer, "jobs", lambda _home: seen.append(1) or [{"active": len(seen) != 3 and len(seen) < 10}])
    trainer.turn_off_when_done(made)
    made.server_close()
    assert off[0] - 9 > trainer.AFTER_JOB_SEC / 2 - 2


def test_paths_are_kept_absolute(tmp_path, monkeypatch):
    from types import SimpleNamespace
    monkeypatch.chdir(tmp_path)
    (tmp_path / "ComfyUI").mkdir()
    (tmp_path / "ComfyUI" / "main.py").write_text("", encoding="utf-8")
    (tmp_path / "py.exe").write_text("", encoding="utf-8")
    want = trainer.resolve(SimpleNamespace(comfy="ComfyUI", python="py.exe", models=None, loras=None, sd_scripts=None, comfy_url=None), tmp_path / "home")
    assert Path(want["python"]) == tmp_path / "py.exe" and Path(want["loras_dir"]) == tmp_path / "ComfyUI" / "models" / "loras"


def test_captions_refuse_two_pictures_with_one_name(tmp_path):
    from lora_training import captions
    source = images(tmp_path / "s", 1)
    (source / "A0.webp").write_bytes(b"x")
    with pytest.raises(ValueError, match="이름이 같고"):
        captions.build(source, tmp_path / "t")


def test_the_preparation_shows_what_it_is_doing(home, tmp_path):
    begin(home, tmp_path, "staged_slowstart")
    run = home / "runs" / "staged_slowstart"
    prep = lambda: trainer.job_state(home, "staged_slowstart")["prep"]
    key = lambda: prep() and prep()["stages"][prep()["now"]]["key"]
    until(lambda: key() == "convert")
    now = prep()["stages"][1]
    assert (now["done"], now["total"]) == (9, 9)
    until(lambda: key() == "sample")
    state = prep()
    assert (state["stages"][3]["done"], state["stages"][3]["total"]) == (7, 24)
    assert [row["sec"] is None for row in state["stages"]] == [False, False, False, False, True]
    assert state["stages"][1]["sec"] >= 2 and state["quiet_sec"] < 10
    assert "Loading Anima DiT model" in trainer.log_tail(run)


def test_a_job_without_stage_marks_or_already_training_has_no_preparation(home, tmp_path):
    begin(home, tmp_path, "long2")
    until(lambda: trainer.job_state(home, "long2")["step"])
    assert trainer.job_state(home, "long2")["prep"] is None
    begun = {"created": time.time(), "sample": ""}
    old = tmp_path / "old"
    old.mkdir()
    (old / "console.log").write_bytes(b"")
    assert trainer.prep_of(old, begun) is None                      # 예전 launch.py 로 시작한 학습
    trainer.write_json(old / "stages.json", {})
    assert [row["key"] for row in trainer.prep_of(old, begun)["stages"]] == ["start", "convert", "model", "train"]


def test_the_log_keeps_its_lines_on_windows(tmp_path):
    (tmp_path / "console.log").write_bytes(b"first\r\n\r 0%\r50%\x1b[A\r\nRuntimeError: CUDA out of memory\r\n")
    assert trainer.log_tail(tmp_path).split("\n") == ["first", "50%", "RuntimeError: CUDA out of memory"]


def test_an_updated_naia_updates_the_installed_trainer_but_never_goes_back(home):
    mine = (KIT / "trainer.py").read_text(encoding="utf-8")
    line = f'VERSION = "{trainer.VERSION}"'
    assert mine.count(line) == 1
    for name in ("GUIDE.txt", "MANUAL.txt"):
        (home / name).write_text("old", encoding="utf-8")
    settings = (home / "trainer.json").read_bytes()
    for version, changed in (("0.1.0", True), ("99.0.0", False)):
        (home / "trainer.py").write_text(mine.replace(line, f'VERSION = "{version}"'), encoding="utf-8")
        (home / "monitor.html").write_text("old", encoding="utf-8")
        trainer.refresh(home)
        assert ((home / "monitor.html").read_bytes() == (KIT / "monitor.html").read_bytes()) is changed
        assert (line in (home / "trainer.py").read_text(encoding="utf-8")) is changed
    assert (home / "trainer.json").read_bytes() == settings and not list(home.glob("*.new"))


def test_a_locked_guide_does_not_hold_back_the_new_version(home, monkeypatch):
    mine = (KIT / "trainer.py").read_text(encoding="utf-8")
    line = f'VERSION = "{trainer.VERSION}"'
    (home / "trainer.py").write_text(mine.replace(line, 'VERSION = "0.1.0"'), encoding="utf-8")
    real = trainer.os.replace

    def locked(source, target):
        if str(target).endswith("GUIDE.txt"):
            raise PermissionError(5, "in use")
        real(source, target)

    monkeypatch.setattr(trainer.os, "replace", locked)
    trainer.refresh(home)
    assert line in (home / "trainer.py").read_text(encoding="utf-8")


def test_a_server_on_another_address_also_counts_as_running(home, monkeypatch):
    done = []
    monkeypatch.setattr(trainer, "refresh", done.append)
    monkeypatch.setattr(trainer, "alive", lambda url, _token: "100.64" in url)
    trainer.write_json(home / "serving.json", {"url": "http://100.64.0.17:7299"})
    trainer.refresh_when_off(home)
    (home / "serving.json").unlink()                                # 예전 판의 서버는 이 파일을 남기지 않는다
    trainer.write_json(home / "trainer.json", {**trainer.load(home), "host": "100.64.0.17"})
    trainer.refresh_when_off(home)
    assert not done
    monkeypatch.setattr(trainer, "alive", lambda _url, _token: False)
    trainer.refresh_when_off(home)
    assert done == [home]


def test_broken_progress_numbers_do_not_break_the_job_state(tmp_path):
    trainer.write_json(tmp_path / "stages.json", {"convert": time.time()})
    (tmp_path / "console.log").write_bytes(b"caching latents...\n" + b"9" * 4301 + b"/8 [00:02]\n 3/8 [00:02]")
    now = trainer.prep_of(tmp_path, {"created": time.time(), "sample": ""})["stages"][1]
    assert (now["done"], now["total"]) == (3, 8)


def test_settings_reach_kohya_and_the_defaults_stay_what_was_tried(home, tmp_path):
    def made(name, **extra):
        job = begin(home, tmp_path, name, **extra)
        until(lambda: not trainer.job_state(home, name)["active"])
        run = home / "runs" / name
        return job, json.loads((run / "job.json").read_text(encoding="utf-8"))["args"], (run / "dataset.toml").read_text(encoding="utf-8")
    _, args, toml = made("plain")
    for arg in ("--network_dim=16", "--network_alpha=8", "--save_every_n_epochs=1", "--seed=42", "--max_train_epochs=12"):
        assert arg in args
    assert float(next(a for a in args if a.startswith("--learning_rate=")).split("=")[1]) == 5e-5
    assert "batch_size = 2\n" in toml and "num_repeats = 5\n" in toml
    job, args, toml = made("tuned", batch=4, learning_rate=1e-4, dim=32, alpha=16, save_every=2, seed=0, repeats=8)
    for arg in ("--network_dim=32", "--network_alpha=16", "--save_every_n_epochs=2", "--seed=0", "--learning_rate=0.0001"):
        assert arg in args
    assert "batch_size = 4\n" in toml and "num_repeats = 8\n" in toml
    assert job["settings"] == {"epochs": 12, "repeats": 8, "batch": 4, "learning_rate": 1e-4, "dim": 32, "alpha": 16, "save_every": 2, "seed": 0, "memory": "save"}


@pytest.mark.parametrize("change", [{"batch": 0}, {"batch": 9}, {"batch": 2.5}, {"dim": 0}, {"alpha": 129}, {"seed": -1}, {"seed": 2 ** 32}, {"save_every": 0},
                                    {"learning_rate": 0}, {"learning_rate": 1}, {"learning_rate": "5e-5"}, {"learning_rate": True}, {"learning_rate": float("nan")}])
def test_settings_out_of_range_are_refused(home, tmp_path, change):
    with pytest.raises(trainer.TrainerError) as caught:
        begin(home, tmp_path, "bad", **change)
    assert caught.value.code == "bad_value" and not (home / "runs" / "bad").exists()


def test_a_bigger_batch_never_picks_the_fast_mode_by_itself(home, tmp_path, monkeypatch):
    monkeypatch.setattr(trainer, "gpu_info", lambda: [{"name": "Fake", "total_mb": 24000, "free_mb": 23900, "driver": "1"}])
    assert begin(home, tmp_path, "big", batch=3)["memory"] == "save"


def test_the_command_line_takes_the_same_settings(home, tmp_path, monkeypatch):
    sent = {}
    monkeypatch.setattr(trainer, "refresh_when_off", lambda home: None)
    monkeypatch.setattr(trainer, "start_job", lambda home, params: sent.update(params))
    trainer.run(trainer.parser().parse_args(["--home", str(home), "train", "--name", "cli", "--images", str(images(tmp_path / "cli")), "--batch", "3", "--learning-rate", "1e-4", "--save-every", "2"]))
    assert {**trainer.DEFAULTS, "batch": 3, "learning_rate": 1e-4, "save_every": 2}.items() <= sent.items()


def test_the_window_starts_from_the_same_defaults():
    import re
    text = (KIT.parent / "app/web/remote/js/features/loraTrainPanel.mjs").read_text(encoding="utf-8")
    line = re.search(r"const DEFAULTS = (\{.*?\});", text)[1]
    assert json.loads(re.sub(r"(\w+):", r'"\1":', line).replace("'", '"')) == trainer.DEFAULTS
    for key, (low, high) in trainer.LIMITS.items():
        assert re.search(rf'data-{key} type="number" min="{low}" max="{high}" value="{trainer.DEFAULTS[key]}"', text), key


def test_the_folder_opens_only_after_a_whole_training_that_asked_for_it(tmp_path, monkeypatch):
    from lora_training import launch
    opened = []
    monkeypatch.setattr(launch, "open_folder", opened.append)
    run, loras = tmp_path / "run", tmp_path / "loras" / "x"
    (run / "output").mkdir(parents=True)

    def done(**job):
        trainer.write_json(run / "job.json", {"name": "x", "publish_dir": str(loras), "open_folder": True, **job})
        opened.clear()
        launch.open_when_done(run)
        return opened
    (run / "output" / "x-step5.safetensors").write_bytes(b"part")
    assert done() == []                                  # 중지한 학습
    (run / "output" / "x.safetensors").write_bytes(b"lora")
    assert done() == [run / "output"]                    # ComfyUI 에 넣지 못했으면 학습기의 폴더
    loras.mkdir(parents=True)
    (loras / "x.safetensors").write_bytes(b"lora")
    assert done() == [loras]
    assert done(open_folder=False) == []


def test_the_result_folder_opens_from_naia_on_this_pc(home, monkeypatch):
    from core.lora_trainer import remote
    opened = []
    monkeypatch.setenv("NAIA_LORA_HOME", str(home))
    monkeypatch.setattr(remote.launch, "open_folder", opened.append)
    (home / "runs" / "x" / "output").mkdir(parents=True)
    with pytest.raises(remote.Error) as caught:
        remote.open_result("", "x")
    assert caught.value.code == "not_found"
    trainer.write_json(home / "runs" / "x" / "job.json", {"name": "x", "publish_dir": "", "dataset": "x", "images": 1, "epochs": 1, "memory": "save", "created": 0})
    remote.open_result("", "x")
    assert opened == [home / "runs" / "x" / "output"]


# ---- 이 PC에 설치 (2026-12-29) ----

@pytest.fixture
def pc(tmp_path, monkeypatch):
    """NAIA 쪽 설치. 실제 학습기 폴더(~/naia-lora-trainer)와 실제 엔진은 보지 않는다."""
    from types import SimpleNamespace

    from core.lora_trainer import local_install, remote
    monkeypatch.setenv("NAIA_LORA_HOME", str(tmp_path / "trainer"))
    monkeypatch.setattr(local_install, "standard_roots", lambda: [])
    comfy = tmp_path / "ComfyUI"
    comfy.mkdir()
    (comfy / "main.py").write_text("", encoding="utf-8")
    context = SimpleNamespace(runtime_paths=SimpleNamespace(save_dir=tmp_path / "save"))
    return SimpleNamespace(context=context, comfy=comfy, install=local_install, remote=remote, folder=tmp_path / "save" / "lora_install")


def progress_options(folder):
    from types import SimpleNamespace
    return SimpleNamespace(progress=folder, download_models=True, host=None, port=None)


def fake_setup(monkeypatch, tmp_path, missing=("unet",), **steps):
    """setup 의 순서만 진짜로 돈다. 받기 · pip · 확인은 부른 것을 적기만 한다."""
    called = []
    found = {key: None if key in missing else "m" for key in trainer.MODELS}
    monkeypatch.setattr(trainer, "check", lambda *a: {"checks": []})
    monkeypatch.setattr(trainer, "resolve", lambda *a: {"python": sys.executable, "models": dict(found), "loras_dir": "", "sd_scripts": "", "comfy_urls": [], "own_env": False, "saved": {}})
    monkeypatch.setattr(trainer, "probe_python", lambda *a: {"python": "3.13.1"})
    monkeypatch.setattr(trainer, "MODULES", [])
    for name in ("unpack_scripts", "install_deps", "download", "verify"):
        monkeypatch.setattr(trainer, name, lambda *a, name=name: called.append(name) or steps.get(name, lambda: None)())
    return called


def test_setup_leaves_a_record_naia_can_read(tmp_path, monkeypatch):
    seen, folder = [], tmp_path / "progress"
    folder.mkdir()
    state = lambda: json.loads((folder / "state.json").read_text(encoding="utf-8"))
    called = fake_setup(monkeypatch, tmp_path, download=lambda: (trainer.PROGRESS.count(5, 10), trainer.PROGRESS.write(), seen.append(state())))
    trainer.setup_reported(progress_options(folder), tmp_path / "home")
    assert called == ["unpack_scripts", "install_deps", "download", "verify"]
    assert (seen[0]["state"], seen[0]["stage"], seen[0]["done"], seen[0]["total"]) == ("running", "models", 5, 10)
    assert state()["state"] == "done" and trainer.load(tmp_path / "home")["verified"]


def test_a_failed_or_canceled_setup_says_so_and_can_run_again(tmp_path, monkeypatch):
    folder = tmp_path / "progress"
    folder.mkdir()
    state = lambda: json.loads((folder / "state.json").read_text(encoding="utf-8"))

    def boom():
        raise RuntimeError("no room")
    fake_setup(monkeypatch, tmp_path, download=boom)
    with pytest.raises(RuntimeError):
        trainer.setup_reported(progress_options(folder), tmp_path / "home")
    assert state()["state"] == "failed" and "no room" in state()["error"]
    called = fake_setup(monkeypatch, tmp_path, install_deps=(folder / "cancel").touch)
    with pytest.raises(trainer.TrainerError) as caught:
        trainer.setup_reported(progress_options(folder), tmp_path / "home")
    assert caught.value.code == "canceled" and state()["state"] == "canceled" and "download" not in called
    assert not trainer.installed(tmp_path / "home")
    (folder / "cancel").unlink()
    fake_setup(monkeypatch, tmp_path)
    trainer.setup_reported(progress_options(folder), tmp_path / "home")
    assert state()["state"] == "done"


def test_cancel_ends_a_running_child_at_once(tmp_path, monkeypatch):
    progress = trainer.Progress(tmp_path)
    monkeypatch.setattr(trainer, "PROGRESS", progress)
    threading.Timer(0.5, (tmp_path / "cancel").touch).start()
    began = time.monotonic()
    with pytest.raises(trainer.TrainerError) as caught:
        trainer.run_watched([sys.executable, "-c", "import time; time.sleep(60)"])
    progress.end("canceled")
    assert caught.value.code == "canceled" and time.monotonic() - began < 15


def test_two_setups_do_not_share_a_folder(tmp_path, monkeypatch):
    fake_setup(monkeypatch, tmp_path)
    (tmp_path / "home").mkdir()
    with trainer.locked(tmp_path / "home" / "setup.lock", 0, ""):
        with pytest.raises(trainer.TrainerError) as caught:
            trainer.setup(progress_options(None), tmp_path / "home")
    assert caught.value.code == "busy"


def test_naia_starts_the_installer_and_reads_how_it_ended(pc):
    # 가짜 ComfyUI 에는 파이썬이 없다 - 진짜 trainer.py 가 점검에서 멈추고 까닭을 남긴다. 받는 것은 없다
    install = pc.install
    with pytest.raises(pc.remote.Error) as caught:
        install.start(pc.context)
    assert caught.value.code == "no_engine"
    with pytest.raises(pc.remote.Error) as caught:
        install.start(pc.context, str(pc.comfy))
    assert caught.value.code == "license" and not pc.folder.exists()
    assert install.start(pc.context, str(pc.comfy.parent), True)["state"] == "running"      # 바깥 폴더를 골라도 안쪽을 찾는다
    until(lambda: install.status(pc.context)["state"] != "running", 60)
    ended = install.status(pc.context)
    assert ended["state"] == "failed" and ended["error"] and Path(ended["log"]).is_file(), ended


def test_an_installer_that_died_is_not_shown_as_running(pc):
    pc.folder.mkdir(parents=True)
    record = {"state": "running", "stage": "models", "done": 1, "total": 2, "error": ""}
    trainer.write_json(pc.folder / "state.json", {**record, "beat": time.time()})
    assert pc.install.status(pc.context)["state"] == "running"
    with pytest.raises(pc.remote.Error) as caught:
        pc.install.start(pc.context, str(pc.comfy), True)
    assert caught.value.code == "busy"
    pc.install.cancel(pc.context)
    assert (pc.folder / "cancel").exists()
    trainer.write_json(pc.folder / "state.json", {**record, "beat": time.time() - 60})
    assert pc.install.status(pc.context)["state"] == "lost"


def test_a_trainer_whose_python_is_gone_is_not_ready(pc, tmp_path):
    home = tmp_path / "trainer"
    home.mkdir()
    (home / trainer.SCRIPT).write_text("", encoding="utf-8")
    fields = {"verified": True, "token": "k", "models": {}, "loras_dir": "", "home": str(home), "sd_scripts": str(home)}
    trainer.write_json(home / "trainer.json", {**fields, "python": sys.executable})
    assert pc.install.ready()
    trainer.write_json(home / "trainer.json", {**fields, "python": str(tmp_path / "gone" / "python.exe")})
    assert not pc.install.ready() and trainer.installed(home)


def test_the_window_can_list_stop_and_show_samples(naia, home):
    api = "/api/lora-train/"
    link = naia.post(api + "link", json={"address": naia.url, "key": "secret-key"}).json()["id"]
    for name, data in (("0.png", trainer.fake_png(0, 64)), ("0.txt", b"1girl")):
        naia.put(api + "dataset", params={"dataset": "long9", "name": name}, content=data)
    assert naia.post(api + "start", json={"name": "long9", "dataset": "long9", "epochs": 1, "repeats": 1}).status_code == 200
    until(lambda: trainer.job_state(home, "long9")["state"] == "training")
    assert [job["name"] for job in naia.get(api + "jobs", params={"link": link}).json()["jobs"]] == ["long9"]
    sample = naia.get(api + "job", params={"name": "long9"}).json()["job"]["samples"][0]["name"]
    got = naia.get(api + "sample", params={"name": "long9", "file": sample, "link": link})
    assert got.status_code == 200 and got.headers["content-type"] == "image/png" and got.content
    assert naia.get(api + "sample", params={"name": "long9", "file": "../job.json", "link": link}).status_code == 404
    assert naia.get(api + "sample", params={"name": "long9", "file": sample}, headers={"Origin": "http://other"}).status_code == 403
    assert naia.post(api + "stop", params={"name": "long9", "link": link}).status_code == 200
    until(lambda: not trainer.job_state(home, "long9")["active"])


def test_a_dropped_look_is_named_but_a_quality_word_is_not():
    pytest.importorskip("pandas")
    from core.lora_trainer import contract
    assert contract.missed(["silver hair", "best quality", "artist:blue eyes", "year 2025", "hair"]) == ["silver hair"]


def test_ending_the_link_keeps_the_trainer_and_forgets_the_key(server, home, tmp_path, monkeypatch):
    # 이 PC 에도 학습기가 있다 - 원격 연결을 끊었다고 그쪽으로 몰래 이어지면 안 된다
    from core.lora_trainer import local_install, remote
    monkeypatch.setenv("NAIA_LORA_HOME", str(home))
    monkeypatch.setattr(remote, "_seen", ("", "", 0.0))
    url = f"http://127.0.0.1:{server.port}"
    trainer.link_url(home, url, "secret-key")
    with pytest.raises(remote.Error) as caught:
        remote.unlink("someone-else")
    assert caught.value.code == "link_changed" and trainer.connection(home)
    now = remote.unlink(trainer.id_of("secret-key"))
    assert (now["linked"], now["last"], now["local"]) == (False, url, True)
    assert "secret-key" not in (home / "connection.json").read_text(encoding="utf-8")
    for ask in (lambda: remote.jobs(""), lambda: remote.unlink("")):
        with pytest.raises(remote.Error) as caught:
            ask()
        assert caught.value.code == "not_linked"
    assert trainer.who(url) == trainer.id_of("secret-key")          # 학습기는 그대로 돈다
    trainer.link_url(home, url, "secret-key")
    assert remote.linked()["linked"] and remote.linked()["last"] == ""


def test_a_picture_is_asked_for_only_at_the_linked_trainer(tmp_path, monkeypatch):
    from core.lora_trainer import remote
    monkeypatch.setenv("NAIA_LORA_HOME", str(tmp_path))
    trainer.write_json(tmp_path / "connection.json", {"kind": "url", "url": "http://127.0.0.1:1", "token": "a"})
    # 전에 닿았던 주소라도 오래됐으면 다시 확인한다. 거기에 그 학습기가 없으면 키를 보내지 않는다
    monkeypatch.setattr(remote, "_seen", ("http://127.0.0.1:1", "a", time.monotonic() - 60))
    monkeypatch.setattr(remote.trainer, "alive", lambda url, token: False)
    opened = []
    monkeypatch.setattr(remote.urllib.request, "build_opener", lambda *_: opened.append(1))

    def moved():                                          # 깨우는 사이 다른 창이 연결을 바꿨다
        trainer.write_json(tmp_path / "connection.json", {"kind": "url", "url": "http://127.0.0.1:2", "token": "b"})
        return {"url": "http://127.0.0.1:1", "id": trainer.id_of("a")}
    monkeypatch.setattr(remote, "wake", moved)
    with pytest.raises(remote.Error) as caught:
        remote.sample("", "job", "x.png")
    assert caught.value.code == "link_changed" and not opened


def test_a_refused_selftest_leaves_no_pictures(monkeypatch):
    from core.lora_trainer import remote
    dropped = []
    monkeypatch.setattr(remote, "send", lambda *_: {})
    monkeypatch.setattr(remote, "drop", lambda expect, name: dropped.append(name))
    for code, count in (("busy", 1), ("unreachable", 1)):          # 답만 못 받았으면 시작됐을 수 있다 - 지우지 않는다
        monkeypatch.setattr(remote, "start", lambda *_: (_ for _ in ()).throw(remote.Error(code, "x")))
        with pytest.raises(remote.Error):
            remote.selftest("")
        assert len(dropped) == count


def test_a_quiet_installer_that_still_holds_the_lock_is_running(pc):
    # PC 가 잠들었다 깨면 기록은 오래됐지만 설치는 이어진다
    pc.folder.mkdir(parents=True)
    trainer.write_json(pc.folder / "state.json", {"state": "running", "stage": "models", "beat": time.time() - 3600})
    pc.remote.home().mkdir(parents=True, exist_ok=True)
    with trainer.locked(pc.remote.home() / "setup.lock", 0, "x"):
        assert pc.install.status(pc.context)["state"] == "running"
        assert pc.install.cancel(pc.context)["state"] == "running" and (pc.folder / "cancel").exists()
    assert pc.install.status(pc.context)["state"] == "lost"


def test_a_half_downloaded_model_needs_only_the_rest(tmp_path):
    key = next(iter(trainer.MODELS))
    spec = trainer.MODELS[key]
    assert trainer.left_bytes([key], tmp_path) == spec["size"]
    partial = tmp_path / "models" / spec["dir"] / (spec["file"] + ".partial")
    partial.parent.mkdir(parents=True)
    partial.write_bytes(b"x" * 1000)
    assert trainer.left_bytes([key], tmp_path) == spec["size"] - 1000


def test_setup_keeps_the_key_and_hears_a_late_cancel(tmp_path, monkeypatch):
    home, folder = tmp_path / "home", tmp_path / "progress"
    fake_setup(monkeypatch, tmp_path)
    home.mkdir()
    trainer.write_json(home / "trainer.json", {"token": "kept", "verified": True})
    trainer.write_json(home / "connection.json", {"kind": "none", "address": "u@h"})
    monkeypatch.setattr(trainer, "verify", lambda config: (folder / "cancel").touch())
    with pytest.raises(trainer.TrainerError) as caught:
        trainer.setup_reported(progress_options(folder), home)
    assert caught.value.code == "canceled" and "python" not in trainer.read_json(home / "trainer.json")
    (folder / "cancel").unlink()
    monkeypatch.setattr(trainer, "verify", lambda config: None)
    trainer.setup_reported(progress_options(folder), home)          # 앞서 읽은 saved 에는 키가 없다(다른 설치가 그새 적었다)
    assert trainer.read_json(home / "trainer.json")["token"] == "kept"
    assert trainer.connection(home)["kind"] == "local"              # 연결을 종료했더라도 새로 설치하면 이어진다


def test_missing_scripts_of_an_old_setup_are_downloaded_again(tmp_path):
    from types import SimpleNamespace
    home, mine = tmp_path / "home", tmp_path / "mine"
    mine.mkdir()
    home.mkdir()
    trainer.write_json(home / "trainer.json", {"own_env": True, "sd_scripts": str(mine), "python": sys.executable})
    options = SimpleNamespace(comfy=None, python=None, models=None, loras=None, sd_scripts=None, comfy_url=None)
    assert trainer.resolve(options, home)["own_env"] is False
    (mine / trainer.SCRIPT).write_text("", encoding="utf-8")
    assert trainer.resolve(options, home)["own_env"] is True
