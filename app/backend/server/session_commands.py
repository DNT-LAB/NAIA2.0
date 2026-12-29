from __future__ import annotations

import json
import math
from typing import Any, Awaitable, Callable

from fastapi import WebSocket

from app.backend.server.anlas_poller import schedule_subscription_refresh
from core.web_session_context import WebSessionContext
from core.anima_engine import integration as anima_integration


BroadcastJson = Callable[[set[WebSocket], dict[str, Any]], Awaitable[None]]
AsyncRunner = Callable[..., Awaitable[Any]]

SESSION_COMMAND_TYPES = {
    "sync",
    "set_option",
    "set_mode",
    "set_prompt",
    "set_param",
    "get_prompt",
}
API_OPTION_TOKEN_KEYS = {
    "WEBUI": "webui_url",
    "COMFYUI": "comfyui_url",
}
RECOMMENDED_PRESET_PARAM_TRIGGERS = {
    "sampling_mode",
    "comfyui_sampling_mode",
    "workflow_type",
    "comfyui_workflow_type",
}


async def broadcast_first_run_recommended_preset_payloads(
    context: WebSessionContext,
    clients: set[WebSocket],
    *,
    broadcast_json: BroadcastJson,
) -> bool:
    payloads = context._prompt_engineering_service().ensure_first_run_recommended_preset_payloads()
    for payload in payloads:
        await broadcast_json(clients, payload)
    return bool(payloads)


async def refresh_active_api_options_if_configured(
    context: WebSessionContext,
    *,
    run_in_thread: AsyncRunner,
) -> dict[str, Any] | None:
    mode = str(context.get_api_mode() or "").strip().upper()
    token_key = API_OPTION_TOKEN_KEYS.get(mode)
    if not token_key:
        return None
    if not str(context.secure_token_manager.get_token(token_key) or "").strip() and not anima_integration.managed_configured(context, mode):
        return None
    try:
        return await run_in_thread(context.refresh_api_options, mode)
    except Exception:
        return None


async def send_sync_messages(
    ws: WebSocket,
    context: WebSessionContext,
    client_host: str,
    *,
    run_in_thread: AsyncRunner | None = None,
) -> None:
    if run_in_thread is not None:
        await refresh_active_api_options_if_configured(context, run_in_thread=run_in_thread)
    messages = [
        {"type": "mode", "mode": context.get_api_mode()},
        {"type": "options", **context.get_options()},
        context.generation_param_schema_payload(),
        context.queue_state_payload(),
        context.api_status_payload(client_host),
        {"type": "lazy_indices_ready"},
    ]
    for message in messages:
        await ws.send_text(json.dumps(message, ensure_ascii=False))


async def _start_auto_generation_from_last_random(
    ws: WebSocket,
    context: WebSessionContext,
    clients: set[WebSocket],
    command: dict[str, Any],
) -> None:
    """Random 이 Boost 를 기다리는 사이 켠 Auto Gen — 그 Random 의 결과로 첫 장을 낸다.

    WS 는 명령을 차례로 읽으므로 Boost(수 초) 중에 누른 Auto Gen 은 Random 이 끝난 **뒤에** 도착한다.
    그때 Random 은 이미 "Auto Gen 꺼짐" 으로 판정해 큐에 넣지 않았다 → 켜졌는데 아무것도 안 돈다(재현됨).
    프론트가 그 Random 의 요청 id 를 실어 보낸 경우에만 잇는다 — 나중에 켠 무관한 토글이 유료 생성을
    내지 않게.
    """
    request_id = str(command.get("random_request_id") or "")
    last = getattr(context, "_last_random_dispatch", None)
    if not request_id or not isinstance(last, dict) or last.get("request_id") != request_id:
        return
    if last.get("enqueued"):
        return
    last["enqueued"] = True
    from app.backend.server.generation_commands import (
        _maybe_enqueue_random_auto_generation,
        _send_generation_queued_state,
    )

    dispatch = await _maybe_enqueue_random_auto_generation(
        context,
        result=last.get("result"),
        command=last.get("command") or {},
        overrides=last.get("overrides"),
        request_id=request_id,
        queue_source="Random",
    )
    if dispatch is None:
        return
    await ws.send_text(json.dumps(dispatch.websocket_payload(), ensure_ascii=False))
    if not dispatch.ok:
        await ws.send_text(json.dumps({"type": "toast", "level": "error", "message": dispatch.blocked_reason},
                                      ensure_ascii=False))
        return
    await _send_generation_queued_state(ws, context)
    if getattr(context, "headless_generation_execute_enabled", False):
        from app.backend.server.generation_runner import ensure_generation_runner

        ensure_generation_runner(context, clients)


async def _maybe_autostart_automation(
    context: WebSessionContext,
    clients: set[WebSocket],
    *,
    broadcast_json: BroadcastJson,
) -> None:
    """Auto Gen을 켤 때 지속 자동화(persist)가 켜져 있으면 자동화를 자동 시작한다.

    Auto Gen이 핵심 트리거다. start는 종료 조건을 무장하고 Auto Gen을 엔게이지만 하므로
    (생성은 사용자 생성으로 점화) 여기서는 무장된 module_state와 타이머 watcher만 동기화한다.
    완료되면 finish가 Auto Gen을 끄므로 다시 켜기 전까지 재시작되지 않는다(무한 루프 없음).
    """
    state = context._automation_service().maybe_autostart()
    if not isinstance(state, dict):
        return
    extra = state.pop("_headless_extra_messages", [])
    if isinstance(extra, list):
        for message in extra:
            if isinstance(message, dict):
                await broadcast_json(clients, message)
    await broadcast_json(clients, state)
    from app.backend.server.generation_runner import ensure_automation_timer_watcher

    ensure_automation_timer_watcher(context, clients)


def _band_exit_distance(label: str, width: int, height: int) -> float:
    """밴드를 끓 때 고를 기본 해상도의 순위. **종횡비가 먼저**다.

    크기는 어차피 전부 1MP 대역으로 내려오므로, 사용자가 잃으면 가장 아쉬운
    것은 그림의 모양이다(세로 그림을 골랐는데 가로로 되돌아오면 구도가 바뀜다).
    """
    from core.resolution_utils import parse_resolution_pair

    pair = parse_resolution_pair(label)
    if not pair or not width or not height:
        return float("inf")
    want = width / height
    got = pair[0] / pair[1] if pair[1] else 0.0
    if want <= 0 or got <= 0:
        return float("inf")
    # ⚠️ **뺄셈으로 재면 안 된다.** 비율은 곱셈 눈금이라 1 아래가 눌려서, 세로 후보가
    #    늘 가깝게 나온다(Codex CONCERN 6). 실제로 1344x1280(1.05) 에서 뺄셈은
    #    0.366(세로 832x1216) < 0.412(가로 1216x832) 로 **가로 그림을 세로로 뒤집었다.**
    #    로그 거리는 회전 대칭이라 배수 오차를 그대로 잰다: 0.429 vs 0.331 -> 가로.
    return abs(math.log(got) - math.log(want))


def _snap_resolution_into_nai_band(context: Any) -> None:
    """지금 해상도를 선택된 NAI 밴드 안으로 옮긴다(이미 안에 있으면 그대로)."""
    try:
        if str(context.get_api_mode() or "").upper() != "NAI":
            return
        params = context.remote_params
        from core.resolution_utils import (
            nai_resolution_preset_labels,
            nearest_nai_preset_resolution,
            parse_resolution_pair,
        )

        if not context._coerce_bool(params.get("nai_resolution_preset_enabled", False)):
            # 밴드를 **끕 때**도 맞춰야 한다(사용자 제보 2026-08-30).
            #
            # 예전에는 여기서 그냥 돌아섬다 - 그러면 밴드가 올려 놓은 큰 해상도가
            # 그대로 남고, 목록만 기본(무료) 대역으로 돌아온다. 사용자는 "프리셋을
            # 끓으니 원래대로 돌아왔다" 고 읽는데 실제로는 유료 해상도에 서 있다.
            #
            # 실측(사용자 실기 7243, 2026-08-30): 밴드 Large 를 끔 뒤 목록이
            #   [1024x1024 ... 1216x832](전부 <=1MP) **+ 1408x1088 (1,531,904px)** 이었고,
            #   그 하나가 선택된 채로 남아 Generate 가 `32 Anlas` 를 붙였다.
            # ⚠️ 표시만의 문제가 아니다 - **Rnd Res 가 그 항목을 추첨할 수 있다.**
            #    목록에 남아 있으면 사용자가 모르는 사이에 Anlas 가 나간다.
            base = list(context.resolution_options_for_mode("NAI"))
            current_off = str(params.get("resolution") or "")
            if not base or current_off in base:
                return
            pair_off = parse_resolution_pair(current_off)
            if not pair_off:
                return
            width_off, height_off = pair_off
            target = min(
                base,
                key=lambda label: _band_exit_distance(label, width_off, height_off),
            )
            snapped = parse_resolution_pair(target)
            if not snapped:
                return
            context.set_param("resolution", f"{snapped[0]} x {snapped[1]}")
            context.set_param("width", snapped[0])
            context.set_param("height", snapped[1])
            return

        band = nai_resolution_preset_labels(params.get("nai_resolution_preset"))
        current = str(params.get("resolution") or "")
        if current in band:
            return
        pair = parse_resolution_pair(current)
        width, height = pair if pair else (1024, 1024)
        new_w, new_h = nearest_nai_preset_resolution(width, height,
                                                     params.get("nai_resolution_preset"))
        context.set_param("resolution", f"{new_w} x {new_h}")
        context.set_param("width", new_w)
        context.set_param("height", new_h)
    except Exception as exc:  # noqa: BLE001 - 맞춤 실패가 파라미터 변경을 막으면 안 된다
        print(f"[warn] NAI resolution band snap failed: {ascii(exc)}", flush=True)


async def handle_session_command(
    ws: WebSocket,
    context: WebSessionContext,
    clients: set[WebSocket],
    client_host: str,
    command: dict[str, Any],
    *,
    broadcast_json: BroadcastJson,
    run_in_thread: AsyncRunner,
) -> bool:
    command_type = str(command.get("type") or "").strip()
    if command_type == "sync":
        await send_sync_messages(ws, context, client_host, run_in_thread=run_in_thread)
        return True
    if command_type == "set_option":
        option_key = str(command.get("key") or "")
        auto_gen_was_on = context._coerce_bool(context.get_options().get("auto_generate", False))
        context.set_option(option_key, command.get("value"))
        await broadcast_json(clients, {"type": "options", **context.get_options()})
        # Auto Gen 을 **켜는 순간**(꺼져 있다가 켤 때만) 히스토리 큐 제한이 켜져 있으면 무슨 일이 일어나는지
        # 적색 토스트로 알린다(사용자 지정 2026-10-06). 켠 창에만 보낸다 - 다른 창은 스위치를 만지지 않았다.
        if (option_key == "auto_generate" and context._coerce_bool(command.get("value"))
                and not auto_gen_was_on):
            notice = context._save_service().history_limit_notice()
            if notice:
                await ws.send_text(json.dumps(context._toast(notice, level="error"), ensure_ascii=False))
        # 지속 자동화: Auto Gen을 켜면(+persist) 자동화를 자동 시작(Auto Gen이 트리거).
        if option_key == "auto_generate" and context._coerce_bool(command.get("value")):
            await _maybe_autostart_automation(context, clients, broadcast_json=broadcast_json)
            await _start_auto_generation_from_last_random(ws, context, clients, command)
        return True
    if command_type == "set_mode":
        await _handle_set_mode(
            ws,
            context,
            clients,
            client_host,
            command,
            broadcast_json=broadcast_json,
            run_in_thread=run_in_thread,
        )
        return True
    if command_type == "set_prompt":
        from core.headless_random_prompt_service import pipeline_swap_lock
        with pipeline_swap_lock(context):
            # 외부 에이전트(NAIA_cli call/batch - 상관 ID 소켓)의 호출은 **보낸 칸만** 바꾼다. 화면은 늘 두 칸을
            # 함께 보내지만 에이전트는 한 칸만 보내기 쉽고, 빠진 칸을 "" 로 받으면 네거티브가 소리없이 지워진다.
            agent_call = isinstance(getattr(ws, "call_id", None), str) and bool(getattr(ws, "call_id", ""))
            has_prompt = not agent_call or "prompt" in command
            has_negative = not agent_call or "negative_prompt" in command or "negative" in command
            # ⚠️ **어느 프리셋을 보고 친 글인가를 먼저 본다.** 예전에는 프롬프트를 먼저
            #    싣고 나중에 표식을 봤는데, 그러면 프리셋 파일은 지켜져도 **살아 있는
            #    세션 프롬프트**가 앞 프리셋의 글로 바뀐다 - 재접속하거나 다시 편집하면
            #    그 글이 새 프리셋의 것인 양 되살아난다(Codex 리뷰 2026-08-27).
            #    표식이 어긋나면 메인 프롬프트는 통째로 무시하고, 화면이 스스로 고치도록
            #    지금 값을 `force` 로 되돌려 준다.
            stale_prompt = context.stale_prompt_edit(
                str(command.get("prompt_origin") or ""),
                str(command.get("prompt_preset") or ""),
            )
            from core.event_map.draft import active, saved_prompt
            draft_active = active(context)
            sent_prompt = str(command.get("prompt") or "")
            late_draft_edit = draft_active and has_prompt and sent_prompt == saved_prompt(context)
            # 지금 Draft 글 그대로 돌아온 것(네거티브만 고친 화면의 에코) = 아무것도 안 바꾼 것 - 토스트 · 되돌림 없음
            draft_echo = draft_active and has_prompt and not late_draft_edit and sent_prompt == str(context.prompt_text or "")
            draft_rejected = draft_active and has_prompt and not late_draft_edit and not draft_echo
            if not stale_prompt and has_prompt and not draft_active:
                context.prompt_text = str(command.get("prompt") or "")
            # 네거티브도 같다. `negative_preset` = 그 네거티브를 **치기 시작했을 때** 화면이 믿던 프리셋.
            # 다른 탭이 프리셋을 바꾼 뒤에 닿은 편집을 받으면 그 글이 **새 프리셋**에 써진다 - 통째로 버리고
            # 화면이 스스로 고치게 지금 값을 돌려준다(Codex 리뷰 2026-10-10). 표식이 없으면(옛 화면 · 사람이 친 게
            # 아닌 에코) 판정하지 않는다 - 예전 그대로.
            stale_negative = context.stale_prompt_edit(
                str(command.get("origin") or ""),
                str(command.get("negative_preset") or ""),
            )
            if not stale_negative and has_negative:
                context.negative_prompt_text = str(command.get("negative_prompt", command.get("negative")) or "")
            context.save_remote_ui_state()
            # 네거티브는 **선택된 프리셋에도** 즉시 반영한다. 안 하면 편집분이 세션에만
            # 남아 프리셋을 옮기는 순간 사라진다(사용자 지적 2026-08-21).
            #
            # ⚠️ `origin == "edit"` 일 때만 한다. 서버가 밀어 준 값을 클라이언트가
            # 되돌려 보내는 에코 경로가 여럿이라(프리셋 적용·메타데이터 적용·재동기),
            # 아무 `set_prompt` 에서나 반영하면 파이프라인이 만든 네거티브가 프리셋에
            # 굳는다.
            if not stale_negative and str(command.get("origin") or "") == "edit":
                context.sync_negative_into_current_preset()
            # 메인 프롬프트도 같다. 표식이 **따로**인 이유: `origin` 은 "네거티브 칸을
            # 직접 쳤다" 는 뜻이라 여기에 새 의미를 얹으면 두 칸이 서로의 값을 프리셋에
            # 밀어 넣는다. Random 이 덮어쓴 값은 `set_prompt` 로 돌아오지 않으므로 이
            # 빗장 하나로 충분하다(사용자 지적 2026-08-27: A -> B -> A 왕복에서 메인
            # 프롬프트가 사라지고 옛 저장값이 나타남).
            if (not stale_prompt and (not draft_active or late_draft_edit)
                    and str(command.get("prompt_origin") or "") == "edit"):
                confirmed = context.prompt_text
                try:
                    if late_draft_edit:
                        context.prompt_text = saved_prompt(context)
                    context.sync_prompt_into_current_preset(str(command.get("prompt_preset") or ""))
                finally:
                    context.prompt_text = confirmed
        await ws.send_text(json.dumps({
            "type": "prompt_sync",
            "prompt": context.prompt_text,
            "negative": context.negative_prompt_text,
            "negative_prompt": context.negative_prompt_text,
            # 버린 편집을 보낸 화면은 아직 앞 프리셋의 글을 들고 있다 - 편집 중이어도
            # 덮어써서 맞춘다(`get_prompt` 가 재접속 때 쓰는 것과 같은 처리).
            # `stale_correction` 은 화면이 **보낸 뒤 더 친 글**을 지키게 하는 표식이다 -
            # 그것까지 지우면 방금 친 글자가 소리없이 사라진다(Codex 리뷰 2026-08-27).
            **({"force": True, "stale_correction": True} if (draft_rejected or ((stale_prompt or stale_negative) and not late_draft_edit)) else {}),
        }, ensure_ascii=False))
        if draft_rejected:
            await ws.send_text(json.dumps({"type": "toast", "level": "info",
                                           "message": "Draft 중에는 칩으로 고칩니다"}, ensure_ascii=False))
        if agent_call:
            # 열린 탭들도 에이전트가 바꾼 칸을 받는다(force 없음 - 사람이 치는 중인 탭은 기존 규칙대로 자기 글을 지킨다).
            synced = {"type": "prompt_sync"}
            if has_prompt:
                synced["prompt"] = context.prompt_text
            if has_negative:
                synced.update(negative=context.negative_prompt_text, negative_prompt=context.negative_prompt_text)
            await broadcast_json(clients, synced)
        return True
    if command_type == "get_prompt":
        # 재연결 시 좌측 패널을 '현재 적용 프롬프트'로 강제 재동기(force) — session 메시지가 누락/레이스
        # 되어도 복구를 보장한다(RC-2). 요청 시점의 context.prompt_text 를 읽으므로 boost-window 레이스
        # (RC-4)도 피한다. force:True 라 편집 중이어도 덮어쓴다(사용자 선택).
        await ws.send_text(json.dumps({
            "type": "prompt_sync",
            "prompt": context.prompt_text,
            "negative": context.negative_prompt_text,
            "negative_prompt": context.negative_prompt_text,
            "force": True,
        }, ensure_ascii=False))
        return True
    if command_type == "set_param":
        key = str(command.get("key") or "")
        context.set_param(key, command.get("value"))
        # NAI 해상도 밴드를 **사용자가 직접** 켜거나 바꿨다 - 지금 해상도가 밴드 밖이면
        # 밴드 안에서 비율이 가장 가까운 것으로 끌어들인다.
        #
        # ⚠️ 안 하면 밴드 밖 값이 드롭다운 끝에 남는다. 그러면 (a) 프런트 Rnd Res 가
        #    그것을 뽑아 밴드 밖 해상도로 생성이 나가고, (b) 화면은 Wallpaper 를
        #    가리키는데 Anlas 유료 경고가 안 켜진다(실측 2026-08-28).
        #
        # ⚠️ 프리셋 적용 경로(`_apply_main_settings`)는 `context.set_param` 을 직접
        #    부르므로 여기를 안 탄다 - 저장된 해상도를 존중한다.
        if key in {"nai_resolution_preset_enabled", "nai_resolution_preset"}:
            _snap_resolution_into_nai_band(context)
        # 선택된 프리셋에 **즉시 반영**한다(사용자 지정 2026-08-21). 프리셋을 열어
        # 둔 채 모델을 바꾸면 그 프리셋이 곧 새 모델의 프리셋이 된다.
        #
        # 프리셋을 **적용하는 중**에는 저절로 건너뛴다 - 그때 들어오는 값은 방금
        # 프리셋에서 읽어 온 값이라 저장된 것과 같고, sync 쪽이 "값이 그대로면 쓰지
        # 않는다" 로 걸러 낸다. 별도 플래그를 두지 않는 이유다.
        synced_preset = context.sync_param_into_current_preset(key)
        recommended_applied = False
        if key.strip() in RECOMMENDED_PRESET_PARAM_TRIGGERS:
            recommended_applied = await broadcast_first_run_recommended_preset_payloads(
                context,
                clients,
                broadcast_json=broadcast_json,
            )
        if not recommended_applied:
            await broadcast_json(clients, context.generation_param_schema_payload())
        # 프리셋이 바뀌었으면 목록도 다시 보낸다 - 안 그러면 `[NAI5.0C]` 배지가
        # 옛 모델을 계속 달고 있어 "반영 안 됐다" 로 보인다(제보의 원래 증상).
        if synced_preset:
            try:
                await broadcast_json(clients, context.module_state_payload("prompt_engineering"))
            except Exception as exc:  # pragma: no cover - 배지 갱신 실패가 세션을 막으면 안 됨
                print(f"[warn] preset badge refresh failed: {exc}", flush=True)
        # 모델이 바뀌면 사용량 배지를 갱신한다 - 그 일은 수신 루프의
        # `refresh_usage_if_model_changed()` 가 커맨드 처리 직후에 한다.
        #
        # ⚠️ 예전에는 여기서 `key == "model"` 일 때만 걸었다. 그런데 **프리셋 적용은
        # 이 핸들러를 안 거친다** - `_apply_main_settings` 가 `context.set_param()` 을
        # 직접 부른다. 그래서 프리셋으로 모델을 바꾸면 드롭다운만 바뀌고 배지와 정책
        # 목록은 옛 모델인 채였다(사용자 지적 2026-08-21). 커맨드가 아니라 **결과**를
        # 보도록 한 곳으로 옮겼다.
        #
        # 어느 쪽이든 **절대 await 하지 않는다** - 조회가 끝날 때까지 이 세션이 다음
        # 메시지를 못 받아 백엔드가 죽은 것처럼 보인다(프리셋 연타 -> 랜덤 버튼
        # 무반응 -> 밀린 쓰기가 앞 프리셋 값을 덮어씀).
        return True
    return False


async def _handle_set_mode(
    ws: WebSocket,
    context: WebSessionContext,
    clients: set[WebSocket],
    client_host: str,
    command: dict[str, Any],
    *,
    broadcast_json: BroadcastJson,
    run_in_thread: AsyncRunner,
) -> None:
    requested_mode = str(command.get("mode") or "").strip().upper()
    from core.generation_access_policy import access_policy
    policy = access_policy(context)
    if policy.blocked:
        await ws.send_text(json.dumps({
            "type": "mode_result", "success": requested_mode == "NAI",
            "mode": "NAI", "message": policy.reason(),
        }, ensure_ascii=False))
        await ws.send_text(json.dumps(context.api_status_payload(client_host), ensure_ascii=False))
        return
    if requested_mode not in {"NAI", "WEBUI", "COMFYUI"}:
        await ws.send_text(json.dumps({
            "type": "mode_result",
            "success": False,
            "mode": requested_mode,
            "message": f"Unknown mode: {requested_mode}",
        }, ensure_ascii=False))
        return
    token_key = {
        "NAI": "nai_token",
        "WEBUI": "webui_url",
        "COMFYUI": "comfyui_url",
    }[requested_mode]
    if not str(context.secure_token_manager.get_token(token_key) or "") and not anima_integration.managed_configured(context, requested_mode):
        await ws.send_text(json.dumps({
            "type": "mode_result",
            "success": False,
            "mode": requested_mode,
            "message": f"{requested_mode} API is not connected",
        }, ensure_ascii=False))
        await ws.send_text(json.dumps(context.api_status_payload(client_host), ensure_ascii=False))
        return
    from core.event_map.draft import active, saved_prompt
    from core.headless_random_prompt_service import pipeline_swap_lock
    with pipeline_swap_lock(context):
        draft_switch = active(context)
        context.set_api_mode(requested_mode)
        if draft_switch:
            if not saved_prompt(context).strip():
                context._prompt_engineering_service().restore_main_prompt_from_preset()
            from core.event_map.draft import DraftError
            try:
                context.event_map_draft.rebuild()
            except DraftError as exc:
                # 모드는 이미 바뀌었다 - 전환을 깨지 않고 Draft 글만 옛것으로 둔다(commit 이 되돌렸다)
                await ws.send_text(json.dumps({"type": "toast", "level": "warning",
                                               "message": f"Draft 글을 다시 만들지 못했습니다: {exc.message}"},
                                              ensure_ascii=False))
    # Bug 2b — lazy empty-prompt restore for the mode we just entered. set_api_mode
    # activated this mode's prompt plane (blank if it was never used this session).
    # When the box is blank AND Prompt Fixed is off: (a) restore the matched
    # (last-used) preset's main_settings.prompt; (b) if that is empty too, run a
    # single Random so the box is never left empty on mode entry. Skipped entirely
    # when Prompt Fixed is on (the user pinned whatever prompt was there).
    #
    # Runs BEFORE the first-run recommended preset below — that's intentional and
    # safe: the recommended preset only seeds params/negative/module-settings, never
    # the main prompt, so it can't overwrite (or be overwritten by) this. Whatever
    # this lands in the box is persisted to the mode's plane, so later switches back
    # find it remembered and skip this entirely.
    pe_service = context._prompt_engineering_service()
    if not draft_switch and not context.get_options().get("prompt_fixed") and not str(context.prompt_text or "").strip():
        try:
            restored = pe_service.restore_main_prompt_from_preset()
        except Exception as exc:  # noqa: BLE001 — never let restore break mode switch
            print(f"Remote Web: empty-prompt preset restore failed: {exc}", flush=True)
            restored = False
        if not restored:
            from app.backend.server.generation_commands import (
                run_random_fallback_for_empty_prompt,
            )

            await run_random_fallback_for_empty_prompt(
                context, clients, broadcast_json=broadcast_json
            )
    # Per-mode prompt memory: set_api_mode swapped in the target mode's stored
    # prompt (possibly just restored above). Push it so the main prompt box reflects
    # THIS mode's prompt (force: the previous mode's prompt is no longer valid here).
    await broadcast_json(clients, {
        "type": "prompt_sync",
        "prompt": context.prompt_text,
        "negative": context.negative_prompt_text,
        "negative_prompt": context.negative_prompt_text,
        "force": True,
    })
    if requested_mode in {"WEBUI", "COMFYUI"}:
        await run_in_thread(context.refresh_api_options, requested_mode)
    recommended_payloads = pe_service.ensure_first_run_recommended_preset_payloads()
    await broadcast_json(clients, {
        "type": "mode_result",
        "success": True,
        "mode": context.get_api_mode(),
        "message": f"{context.get_api_mode()} mode active",
    })
    await broadcast_json(clients, {"type": "mode", "mode": context.get_api_mode()})
    # 모드 전환 시 NAI 전용 모듈(Character / Character Reference / Vibe Transfer) 상태를
    # 새 모드 기준으로 재전송한다. set_api_mode 는 api_mode 만 swap 하고 모듈 상태를 push 하지
    # 않아, 비-NAI(ComfyUI/WEBUI)로 부팅한 뒤 NAI 로 전환하면 프론트가 부팅 시 로드한 빈
    # 상태에 고착되던 버그를 해소한다(서비스 _ensure_loaded 가 새 모드 파일에서 로드 → payload
    # 반영). ComfyUI · WEBUI 는 캐릭터 슬롯만 쓴다(프롬프트에 끼운다 - core/comfyui_character_prompt.py) -
    # 안 보내면 퀵 패널에 NAI 의 캐릭터가 남는다.
    _mode_modules = {"NAI": ("character", "character_reference", "vibe_transfer"), "COMFYUI": ("character",),
                     "WEBUI": ("character",)}
    if context.get_api_mode() in _mode_modules:
        for _nai_module_id in _mode_modules[context.get_api_mode()]:
            try:
                await broadcast_json(clients, context.module_state_payload(_nai_module_id))
            except Exception as exc:  # noqa: BLE001 — 상태 push 실패가 모드 전환을 막지 않게
                print(
                    f"Remote Web: NAI module-state push failed ({_nai_module_id}): {exc}",
                    flush=True,
                )
    if recommended_payloads:
        for payload in recommended_payloads:
            await broadcast_json(clients, payload)
    else:
        await broadcast_json(clients, context.generation_param_schema_payload())
    await ws.send_text(json.dumps(context.api_status_payload(client_host), ensure_ascii=False))
    # 모드 전환 시 Anlas pill 갱신: NAI 진입 시 다시 표시, 비-NAI 진입 시 숨김.
    # (없으면 한 번 숨겨진 pill이 5분 폴링/재연결 전까지 NAI 복귀해도 안 나타남)
    # V5 사용량 배지도 같은 요청으로 함께 갱신한다(둘로 나누면 한쪽만 실패한다).
    # 모드 전환도 사용자 조작이라 기다리게 하지 않는다.
    schedule_subscription_refresh(context, clients)
