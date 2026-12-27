# core/comfyui_service.py
import ipaddress
import uuid
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
import time
from typing import Dict, Any, Optional, Callable, List
from urllib.parse import urlparse
from PIL import Image
from io import BytesIO

# combo 선택지 추출은 legacy/V3 두 스키마를 아는 이 헬퍼 하나로 모은다.
from core.headless_api_option_service import extract_combo_options
from core.local_generation_timeout import DEFAULT_SECONDS, timeout_message

# 한 장을 기다리는 한도(초). 넘기면 작업을 멈추고 큐에서 정리한다 — 예전엔 기다림만 끝내고 작업은 ComfyUI 에 남겨,
# 다음 생성이 그 뒤에 줄을 섰다(사용자 제보 2026-11-10).
# 이 값은 부르는 쪽이 한도를 주지 않을 때의 기본이다 - 실제 생성은 Settings > 생성의 값을 넘긴다
# (core/local_generation_timeout.py · 0 = Off = 제한 없음).
GENERATION_TIMEOUT_SECONDS = DEFAULT_SECONDS


def _short(value: Any, limit: int = 100) -> str:
    text = " ".join(str(value).split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


def _rejection_reason(error: Dict[str, Any]) -> str:
    """ComfyUI 의 검사 오류 하나를 화면 문장으로. 모르는 종류는 서버가 준 말을 그대로 쓴다."""
    kind = error.get("type")
    info = error.get("extra_info") if isinstance(error.get("extra_info"), dict) else {}
    name = info.get("input_name")
    config = info.get("input_config")
    limits = config[1] if isinstance(config, (list, tuple)) and len(config) > 1 and isinstance(config[1], dict) else {}
    if kind == "missing_node_type" and info.get("class_type"):
        return "이 노드가 ComfyUI 서버에 없습니다(커스텀 노드 설치 필요)"
    if kind == "required_input_missing" and (name or error.get("details")):
        return f"{_short(name or error['details'])} 입력이 비어 있습니다"
    if name and "received_value" in info:
        value = f"{name} 값 '{_short(info['received_value'])}'"
        if kind == "value_not_in_list":
            return f"{value} 이(가) ComfyUI 서버의 목록에 없습니다"
        if kind == "value_smaller_than_min":
            return f"{value} 이(가) 최솟값 {limits['min']} 보다 작습니다" if "min" in limits else f"{value} 이(가) 너무 작습니다"
        if kind == "value_bigger_than_max":
            return f"{value} 이(가) 최댓값 {limits['max']} 보다 큽니다" if "max" in limits else f"{value} 이(가) 너무 큽니다"
    return _short(": ".join(str(part) for part in (error.get("message"), error.get("details")) if part), 200)


def rejection_message(body: Any, workflow: Any) -> str:
    """/prompt 가 400 으로 돌려준 검사 결과 -> 거절된 노드와 이유. ComfyUI 의 거절이 아니면(중간 프록시의 400 등) ''."""
    if not isinstance(body, dict) or not (body.get("error") or body.get("node_errors")):
        return ""

    def label(node_id: Any, class_type: Any) -> str:
        node = workflow.get(str(node_id)) if isinstance(workflow, dict) else None
        node = node if isinstance(node, dict) else {}
        meta = node.get("_meta") if isinstance(node.get("_meta"), dict) else {}
        kind = _short(class_type or node.get("class_type") or "노드", 60)
        title = _short(meta.get("title") or "", 60)
        return f"{title}({kind} #{node_id})" if title and title != kind else f"{kind}(#{node_id})"

    found: List[str] = []
    rows = body.get("node_errors")
    for node_id, row in (rows.items() if isinstance(rows, dict) else ()):
        errors = [item for item in (row.get("errors") if isinstance(row, dict) else None) or [] if isinstance(item, dict)]
        reasons = list(dict.fromkeys(filter(None, map(_rejection_reason, errors))))
        if reasons:
            more = f" 외 {len(reasons) - 2}건" if len(reasons) > 2 else ""
            found.append(f"{label(node_id, row.get('class_type'))}: {', '.join(reasons[:2])}{more}")
    if not found:                                   # 노드 하나를 짚지 않는 거절(없는 커스텀 노드 · 출력 노드 없음 등)
        error = body.get("error")
        error = error if isinstance(error, dict) else {"message": error}
        info = error.get("extra_info") if isinstance(error.get("extra_info"), dict) else {}
        reason = _rejection_reason(error) or "이유를 알려 주지 않았습니다"
        node_id = info.get("node_id")
        found.append(f"{label(node_id, info.get('class_type'))}: {reason}" if node_id is not None else reason)
    more = f" / 외 노드 {len(found) - 2}개" if len(found) > 2 else ""
    return f"ComfyUI가 워크플로우를 거절했습니다 - {' / '.join(found[:2])}{more}"


class ComfyUIService:
    """
    ComfyUI API 통신을 담당하는 서비스 클래스

    🔧 완전한 스레드 안전 구현:
    - WebSocket 완전 제거 (타이머 충돌 원인)
    - 순수 HTTP 폴링만 사용
    - QObject::killTimer 오류 완전 해결
    """

    def __init__(self, server_url: str = "127.0.0.1:8188"):
        self.server_url = server_url.rstrip('/')
        if not self.server_url.startswith('http'):
            self.server_url = f"http://{self.server_url}"

        self.client_id = str(uuid.uuid4())
        self.progress_callback: Optional[Callable] = None
        self.last_error_detail = ""
        self.last_rejection = ""        # 방금 보낸 워크플로를 서버가 거절한 이유(화면 문장) - 거절이 아니면 ''
        # 연결 하나를 계속 쓴다(keep-alive). 요청마다 requests.get 을 부르면 매번 새 HTTPS 연결을 맺어
        # cloudflared 터널 너머에서 요청당 0.3~0.9초가 들었다 - 한 장에 요청이 6번이라 2~3초가 여기서 샜다(12-02 실측:
        # 클릭→화면 3.8~4.1초 -> 1.2~1.4초). APIService 가 서버 URL 이 같으면 이 객체를 다시 쓰므로 연결도 이어진다.
        self._http = requests.Session()
        # 이어 쓰던 연결을 서버가 막 닫은 순간에 요청이 실리면 'Connection aborted' 로 끝난다(연결 검사는 이미 통과한 뒤).
        # GET 은 새 연결로 한 번 더 읽는다 - 안 그러면 완료된 작업의 결과 조회가 실패로 끝나 APIService 가 /prompt 부터 다시
        # 보내 같은 그림을 한 번 더 만든다(Codex 리뷰 12-02 #1). POST(/prompt · /interrupt · /queue)는 다시 보내지 않는다 -
        # 서버가 이미 받았을 수 있다.
        get_retry = Retry(total=2, connect=2, read=1, status=0, other=0, redirect=0,
                          allowed_methods=frozenset({"GET"}), raise_on_status=False, backoff_factor=0)
        for scheme in ("http://", "https://"):
            self._http.mount(scheme, HTTPAdapter(max_retries=get_retry))
        # 이 서버에서 마지막으로 200 을 받은 때(monotonic). 연결 검사(ensure_connection)를 건너뛸지 가른다.
        self._last_ok_at: Optional[float] = None
        # 완료를 알아챈 /history 응답 - 결과 조회가 같은 것을 한 번 더 묻지 않게 한 장만 들고 있는다.
        self._completed_entry: Optional[tuple] = None

    POLL_INTERVAL_SECONDS = 0.5
    # 같은 PC 의 엔진(관리형 ANIMA · 로컬 ComfyUI)은 자주 물어도 비용이 거의 없다. 0.5초 간격은 끝난 그림을 평균 0.25초,
    # 많게는 0.5초 늦게 알아챘다 - Turbo(1024² 8스텝 3.1초)에선 한 장의 11%(12-08 실측: 3.55 -> 3.18초/장).
    # Tailscale 너머 서버(*.ts.net · 100.64.0.0/10)도 같다 - 연결을 이어 쓰므로 묻기 한 번이 왕복 8~13ms 다. 연결 검사 · 결과
    # 재조회를 덜어 낸 것과 함께 서버가 다음 요청을 기다리는 공백(서버 시계)이 중앙값 834 -> 538ms(12-12 실측 · Turbo 한 장 1.5초).
    # cloudflared 같은 터널 · 그 밖의 원격 서버는 0.5초 그대로.
    LOCAL_POLL_INTERVAL_SECONDS = 0.05
    _LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
    _TAILSCALE_NET = ipaddress.ip_network("100.64.0.0/10")

    def _poll_interval(self) -> float:
        host = (urlparse(self.server_url).hostname or "").lower()
        if host in self._LOCAL_HOSTS:
            return self.LOCAL_POLL_INTERVAL_SECONDS
        if host.endswith(".ts.net"):
            return self.LOCAL_POLL_INTERVAL_SECONDS
        try:
            address = ipaddress.ip_address(host)
            if address.is_loopback or address in self._TAILSCALE_NET:
                return self.LOCAL_POLL_INTERVAL_SECONDS
        except ValueError:
            pass
        return self.POLL_INTERVAL_SECONDS

    # 연결 검사(/system_stats)를 건너뛰는 한도(초). 이 안에 같은 서버에서 200 을 받았으면 연결이 살아 있다.
    # 예전엔 매 장 검사해 연속 생성마다 왕복 하나(10ms)를 더 썼다. 한도를 짧게 두는 까닭: 검사(GET, 끊긴 연결이면 새로
    # 맺어 다시 읽음)가 다시 보내지 않는 POST /prompt 앞에서 오래 쉰 연결을 갈아 주는 몫도 한다(__init__ 의 Retry 설명).
    CONNECTION_FRESH_SECONDS = 5.0

    def _mark_ok(self) -> None:
        self._last_ok_at = time.monotonic()

    def ensure_connection(self) -> bool:
        """방금(CONNECTION_FRESH_SECONDS 안) 이 서버가 답했으면 검사를 건너뛰고, 아니면 test_connection 으로 묻는다."""
        last = getattr(self, "_last_ok_at", None)
        if last is not None and time.monotonic() - last < self.CONNECTION_FRESH_SECONDS:
            return True
        return self.test_connection()

    def set_progress_callback(self, callback: Callable[[int, int], None]):
        """진행률 콜백 함수 설정"""
        self.progress_callback = callback
    
    def test_connection(self) -> bool:
        """ComfyUI 서버 연결 테스트"""
        self._last_ok_at = None
        try:
            response = self._http.get(f"{self.server_url}/system_stats", timeout=5)
            if response.status_code == 200:
                self._mark_ok()
                print("✅ ComfyUI 서버 연결 성공")
                return True
            else:
                print(f"❌ ComfyUI 서버 응답 오류: {response.status_code}")
                return False
        except Exception as e:
            print(f"❌ ComfyUI 서버 연결 실패: {e}")
            return False
    
    def _note_queue_error(self, response) -> None:
        """서버가 워크플로를 거절한 까닭(노드 · 입력 · 이유)을 남긴다 - 오류 문구만으로는 원인을 알 수 없다(Agent CLI 가 읽는다)."""
        try:
            body = response.json()
            error = body.get("error") if isinstance(body.get("error"), dict) else {}
            nodes = [{"node": str(node_id), "class": row.get("class_type"),
                      "reasons": [f"{item.get('message')}: {item.get('details')}"[:400] for item in row.get("errors") or []]}
                     for node_id, row in (body.get("node_errors") or {}).items()]
            record = {"status": response.status_code, "message": error.get("message"), "nodes": nodes}
        except Exception:  # noqa: BLE001 - 진단을 못 읽어도 실패 처리는 그대로여야 한다
            record = {"status": response.status_code, "message": str(getattr(response, "text", ""))[:400], "nodes": []}
        errors = self.__dict__.setdefault("queue_errors", [])
        if record not in errors:
            errors.append(record)
            del errors[:-5]

    def queue_workflow(self, workflow: Dict[str, Any], extra_pnginfo: Optional[Dict[str, Any]] = None) -> Optional[str]:
        """워크플로우를 실행 큐에 추가. 서버가 검사해서 거절했으면 None 이고 last_rejection 에 이유가 남는다."""
        self.last_rejection = ""
        try:
            payload = {
                "prompt": workflow,
                "client_id": self.client_id
            }
            if extra_pnginfo:
                payload["extra_data"] = {"extra_pnginfo": extra_pnginfo}
            
            headers = {'Content-Type': 'application/json'}
            response = self._http.post(
                f"{self.server_url}/prompt",
                json=payload,
                headers=headers,
                timeout=10
            )
            
            if response.status_code == 200:
                result = response.json()
                prompt_id = result.get('prompt_id')
                if prompt_id:
                    print(f"✅ 워크플로우 큐 등록 성공: {prompt_id}")
                    return prompt_id
                else:
                    print("❌ 응답에서 prompt_id를 찾을 수 없음")
                    self._last_ok_at = None
                    return None
            else:
                print(f"❌ 워크플로우 큐 등록 실패: {response.status_code} - {response.text}")
                self._note_queue_error(response)
                if response.status_code == 400:
                    try:
                        self.last_rejection = rejection_message(response.json(), workflow)
                    except Exception:  # noqa: BLE001 - 이유를 못 읽으면 예전 문구로 끝난다
                        pass
                self._last_ok_at = None   # 다음 시도는 연결 검사부터(예전과 같은 '연결할 수 없습니다' 안내)
                return None
                
        except Exception as e:
            print(f"❌ 워크플로우 큐 등록 중 예외 발생: {e}")
            self._last_ok_at = None
            return None
    
    def wait_for_completion(self, prompt_id: str, timeout: int = 300) -> bool:
        """워크플로우 완료 대기 (순수 HTTP 폴링). 성공이면 True — 실패 · 시간 초과를 가르려면 wait_for_prompt 를 쓴다."""
        return self.wait_for_prompt(prompt_id, timeout=timeout) == "success"

    def wait_for_prompt(self, prompt_id: str, timeout: float = 300, cancel_event=None) -> str:
        """prompt_id 가 끝나기를 기다린다(순수 HTTP 폴링, 0.5초마다 /history).

        반환: ``"success"`` · ``"error"``(ComfyUI 가 실패로 끝냄) · ``"timeout"``(한도 초과 — 작업은 아직 살아 있다)
        · timeout 이 0 이하면 제한 없이 기다린다(Settings 의 Off).
        · ``"cancelled"``(cancel_event 가 세워짐). 쉬는 동안 cancel_event 를 기다리므로 중단에 곧바로 깬다.
        시간 초과 · 중단 뒤의 정리(cancel_prompt)는 부르는 쪽(generate_image)이 한다."""
        print(f"🔄 워크플로우 완료 대기 시작 (HTTP 폴링): {prompt_id}")
        self.last_error_detail = ""
        self._completed_entry = None
        start_time = time.monotonic()
        last_progress = 0
        unlimited = not timeout or timeout <= 0
        try:
            while True:
                if cancel_event is not None and cancel_event.is_set():
                    print(f"[ComfyUI] wait cancelled prompt_id={prompt_id}", flush=True)
                    return "cancelled"
                elapsed = time.monotonic() - start_time
                if not unlimited and elapsed >= timeout:
                    print("❌ 워크플로우 완료 대기 시간 초과")
                    return "timeout"
                poll_failed = False
                try:
                    response = self._http.get(f"{self.server_url}/history/{prompt_id}", timeout=5)
                    poll_failed = response.status_code != 200

                    if response.status_code == 200:
                        history = response.json()
                        self._mark_ok()

                        if prompt_id in history:
                            result = history[prompt_id]
                            status = result.get('status', {})

                            # 완료 상태 확인
                            if status.get('status_str') == 'success':
                                print("✅ 워크플로우 실행 완료 (HTTP 폴링)")
                                # ComfyUI 는 outputs 와 status 를 한 번에 기록한다 - 결과 조회가 이 응답을 그대로 쓴다
                                # (예전엔 /history 를 한 번 더 물었다).
                                self._completed_entry = (prompt_id, result)
                                if self.progress_callback:
                                    self.progress_callback(100, 100)
                                return "success"
                            elif status.get('status_str') == 'error':
                                print(f"❌ 워크플로우 실행 실패: {status}")
                                self.last_error_detail = self._history_error_detail(status)
                                return "error"

                            # 진행률 추정 (실행 시간 기반)
                            if self.progress_callback:
                                estimated_progress = min(int((elapsed / 60) * 100), 95)  # 최대 95%까지
                                if estimated_progress > last_progress:
                                    self.progress_callback(estimated_progress, 100)
                                    last_progress = estimated_progress

                except Exception as poll_e:
                    poll_failed = True
                    print(f"⚠️ 폴링 체크 실패: {poll_e}")

                # 묻기에 실패하면(엔진이 죽음 · 응답 오류) 예전 간격으로 - 빠른 간격이면 실패 줄이 초당 20개씩 로그를 덮는다
                if poll_failed:
                    self._last_ok_at = None
                interval = self.POLL_INTERVAL_SECONDS if poll_failed else self._poll_interval()
                if unlimited:
                    delay = interval
                else:
                    remaining = timeout - (time.monotonic() - start_time)
                    delay = min(interval, max(0.0, remaining))
                if cancel_event is not None:
                    cancel_event.wait(delay)
                else:
                    time.sleep(delay)

        except Exception as e:
            print(f"❌ 워크플로우 완료 대기 중 예외 발생: {e}")
            return "error"

    @staticmethod
    def _history_error_detail(status: Dict[str, Any]) -> str:
        """history 의 실패 기록에서 화면에 보여 줄 짧은 단서(노드 종류 · 예외 문구)를 꺼낸다."""
        try:
            for message in status.get('messages') or []:
                if not isinstance(message, (list, tuple)) or len(message) < 2:
                    continue
                kind, data = message[0], message[1] if isinstance(message[1], dict) else {}
                if kind == 'execution_interrupted':
                    return "ComfyUI 쪽에서 중단됨"
                if kind == 'execution_error':
                    node_type = str(data.get('node_type') or '').strip()
                    detail = " ".join(str(data.get('exception_message') or '').split())[:160]
                    return " - ".join(part for part in (node_type, detail) if part)
        except Exception:
            pass
        return ""

    def _queue_ids(self):
        """GET /queue → (실행 중 prompt_id 집합, 대기 중 prompt_id 집합). 읽지 못하면 (None, None).
        항목 모양은 [number, prompt_id, prompt, extra_data, outputs_to_execute, ...] 다."""
        try:
            response = self._http.get(f"{self.server_url}/queue", timeout=5)
            if response.status_code != 200:
                return None, None
            payload = response.json()
        except Exception as exc:
            print(f"[ComfyUI] queue read failed: {ascii(str(exc))}", flush=True)
            return None, None

        def ids(items):
            found = set()
            for item in items or []:
                if isinstance(item, (list, tuple)) and len(item) > 1:
                    found.add(str(item[1]))
            return found

        return ids(payload.get('queue_running')), ids(payload.get('queue_pending'))

    def _post_json(self, path: str, payload: Dict[str, Any]) -> bool:
        try:
            response = self._http.post(f"{self.server_url}{path}", json=payload, timeout=5)
            return response.status_code == 200
        except Exception as exc:
            print(f"[ComfyUI] POST {path} failed: {ascii(str(exc))}", flush=True)
            return False

    def cancel_prompt(self, prompt_id: str) -> str:
        """**내 prompt_id 만** 멈춘다 — 돌고 있으면 interrupt, 큐에서 기다리는 중이면 큐에서 지운다.

        - 남의 작업은 건드리지 않는다: /queue 로 내 것이 지금 도는지 먼저 확인한 뒤에만 /interrupt 를 보낸다.
          본문에 prompt_id 를 실어 그 작업일 때만 멈추게 한다(ComfyUI 0.22 — 예전 판은 본문을 무시하는 전역 중단이라
          확인을 먼저 한다). 중단 표식은 다음 작업이 시작될 때 지워지므로 다음 장으로 번지지 않는다.
        - 지우는 사이 실행이 시작됐을 수 있어 다시 본다(최대 3번).
        - 보낸 중단 · 삭제가 실패하면(ComfyUI 가 답하지 않음 · 200 아님) 멈췄다고 하지 않는다 — 다시 보고, 끝내 안 되면
          ``"failed"`` 다(Codex 리뷰 11-12: 503 을 받고도 'interrupted' 라 화면은 멈췄다는데 작업은 돌았다).
        반환: ``"interrupted"`` · ``"deleted"`` · ``"not_found"``(이미 끝났거나 없다) · ``"failed"``(큐를 못 읽음 ·
        중단/삭제 요청이 실패함)."""
        outcome = "not_found"
        for _ in range(3):
            running, pending = self._queue_ids()
            if running is None:
                return "failed" if outcome == "not_found" else outcome
            if prompt_id in running:
                if self._post_json("/interrupt", {"prompt_id": prompt_id}):
                    return "interrupted"
                outcome = "failed"
                continue
            if prompt_id in pending:
                outcome = "deleted" if self._post_json("/queue", {"delete": [prompt_id]}) else "failed"
                continue
            # 이제 큐에 없다 — 요청은 실패했지만 그 사이 스스로 끝났다(멈출 것이 남지 않았다)
            return "not_found" if outcome == "failed" else outcome
        return outcome
    
    @staticmethod
    def _node_sort_key(node_id: Any):
        try:
            return (1, int(str(node_id)))
        except Exception:
            return (0, str(node_id))

    _SAVE_OUTPUT_NODE_TYPES = {"SaveImage", "SaveAnimatedWEBP"}
    _NAIA_OUTPUT_HINTS = {"naia_output", "naia output", "final_output", "final output"}

    @staticmethod
    def _node_display_name(node: Dict[str, Any]) -> str:
        meta = node.get("_meta") if isinstance(node.get("_meta"), dict) else {}
        properties = node.get("properties") if isinstance(node.get("properties"), dict) else {}
        for value in (
            node.get("title"),
            meta.get("title"),
            properties.get("Node name for S&R"),
            node.get("type"),
            node.get("class_type"),
        ):
            if value:
                return str(value)
        return ""

    @staticmethod
    def _label_has_output_hint(label: str) -> bool:
        normalized = str(label or "").strip().lower()
        compact = "".join(ch for ch in normalized if ch.isalnum())
        spaced = " ".join("".join(ch if ch.isalnum() else " " for ch in normalized).split())
        for hint in ComfyUIService._NAIA_OUTPUT_HINTS:
            hint_compact = "".join(ch for ch in hint.lower() if ch.isalnum())
            hint_spaced = " ".join("".join(ch if ch.isalnum() else " " for ch in hint.lower()).split())
            if hint_compact and hint_compact in compact:
                return True
            if hint_spaced and hint_spaced in spaced:
                return True
        return False

    def _take_completed_entry(self, prompt_id: str) -> Optional[Dict[str, Any]]:
        """wait_for_prompt 가 완료를 알아챈 /history 항목(그 prompt_id 의 것일 때만, 한 번만)."""
        held = getattr(self, "_completed_entry", None)
        if not held or held[0] != prompt_id:
            return None
        self._completed_entry = None
        return held[1]

    @staticmethod
    def _has_final_image(entry, preferred_output_node_id) -> bool:
        # 성공 상태에도 PreviewImage나 다른 노드의 출력만 먼저 올 수 있다.
        # 선호 노드가 지정됐다면 그 노드의 완성본이 있을 때만 재조회를 생략한다.
        outputs = entry.get("outputs") if isinstance(entry, dict) else None
        if not isinstance(outputs, dict):
            return False
        for node_id, node in outputs.items():
            if preferred_output_node_id and str(node_id) != str(preferred_output_node_id):
                continue
            if not isinstance(node, dict) or not isinstance(node.get("images"), list):
                continue
            if any(isinstance(img, dict) and img.get("filename") and img.get("type", "output") == "output"
                   for img in node["images"]):
                return True
        return False

    def get_generation_result(
        self,
        prompt_id: str,
        workflow: Optional[Dict[str, Any]] = None,
        preferred_output_node_id: Optional[str] = None,
        history_entry: Optional[Dict[str, Any]] = None,
    ) -> List[Dict[str, Any]]:
        """
        생성 결과를 조회하고, SaveImage/output 결과를 우선하여 반환합니다.
        history_entry: 완료 확인 때 받은 /history 항목. 선호 출력이 없거나 임시 그림뿐이면 한 번 더 조회한다.
        """
        image_results = []
        try:
            if self._has_final_image(history_entry, preferred_output_node_id):
                result = history_entry
            else:
                response = self._http.get(f"{self.server_url}/history/{prompt_id}", timeout=10)

                if response.status_code != 200:
                    print(f"❌ 생성 결과 조회 실패: {response.status_code}")
                    return []

                history = response.json()
                if prompt_id not in history:
                    return []

                result = history[prompt_id]
            outputs = result.get('outputs', {})
            
            node_types = {}
            node_output_hints = {}
            if isinstance(workflow, dict):
                for node_id, node in workflow.items():
                    if isinstance(node, dict):
                        node_id_text = str(node_id)
                        node_types[node_id_text] = node.get("class_type") or node.get("type") or ""
                        node_output_hints[node_id_text] = self._label_has_output_hint(self._node_display_name(node))

            # 1. 이미지를 실제로 생성한 노드들만 후보로 수집합니다.
            candidates = []
            for node_id, node_output in outputs.items():
                if isinstance(node_output, dict) and isinstance(node_output.get('images'), list):
                    node_type = node_types.get(str(node_id), "")
                    for image_info in node_output['images']:
                        if not isinstance(image_info, dict) or not image_info.get('filename'):
                            continue
                        candidates.append({
                            'filename': image_info.get('filename'),
                            'subfolder': image_info.get('subfolder', ''),
                            'type': image_info.get('type', 'output'),
                            'source_node_id': str(node_id),
                            'source_node_type': node_type,
                        })
            
            if not candidates:
                print("❌ 생성 결과에서 이미지 정보를 찾을 수 없음")
                return []

            def candidate_score(info: Dict[str, Any]):
                source_node_id = str(info.get('source_node_id') or '')
                node_type = str(info.get('source_node_type') or '')
                image_type = str(info.get('type') or '')
                return (
                    1 if preferred_output_node_id and source_node_id == str(preferred_output_node_id) else 0,
                    1 if node_output_hints.get(source_node_id) else 0,
                    1 if node_type in self._SAVE_OUTPUT_NODE_TYPES else 0,
                    1 if image_type == "output" else 0,
                    0 if image_type == "temp" else 1,
                    self._node_sort_key(info.get('source_node_id')),
                )

            best = max(candidates, key=candidate_score)
            selected_node_id = best['source_node_id']
            image_results = [item for item in candidates if item['source_node_id'] == selected_node_id]

            print(
                f"✅ 최종 이미지 노드(ID: {selected_node_id}, type: {best.get('source_node_type') or 'unknown'})"
                f"에서 {len(image_results)}개의 결과를 찾았습니다."
            )
            return image_results

        except Exception as e:
            print(f"❌ 생성 결과 조회 중 예외 발생: {e}")
            return []
    
    def download_image(self, filename: str, subfolder: str = '', image_type: str = 'output') -> Optional[Image.Image]:
        """
        [수정] 생성된 이미지를 다운로드하고, PIL 객체와 원본 바이트를 함께 반환합니다.
        """
        try:
            params = {
                'filename': filename,
                'type': image_type
            }
            
            if subfolder:
                params['subfolder'] = subfolder
            
            response = self._http.get(
                f"{self.server_url}/view",
                params=params,
                timeout=30
            )
            
            if response.status_code == 200:
                self._mark_ok()
                image = Image.open(BytesIO(response.content))
                raw_bytes = response.content
                print(f"✅ 이미지 다운로드 성공: {filename}")
                return image, raw_bytes
            else:
                print(f"❌ 이미지 다운로드 실패: {response.status_code}")
                return None
                
        except Exception as e:
            print(f"❌ 이미지 다운로드 중 예외 발생: {e}")
            return None
    
    def generate_image(
        self,
        workflow: Dict[str, Any],
        progress_callback: Optional[Callable] = None,
        extra_pnginfo: Optional[Dict[str, Any]] = None,
        preferred_output_node_id: Optional[str] = None,
        cancel_event=None,
        timeout: Optional[float] = None,
    ) -> Optional[Dict[str, Any]]:
        """완전한 이미지 생성 파이프라인.

        cancel_event(threading.Event)가 세워지면 내 작업만 정리하고 ``{'status': 'cancelled'}`` 를 돌려준다 — 오류가 아니다.
        한도(timeout, 기본 GENERATION_TIMEOUT_SECONDS · 0 = 제한 없음)를 넘기면 같은 정리를 하고 ``no_retry`` 오류를
        돌려준다(같은 작업을 다시 보내도 또 넘긴다 - Auto Gen 의 재시도 체크박스만 예외, call_generation_api)."""
        from core.local_generation_cancel import CANCELLED_MESSAGE

        if timeout is None:
            timeout = GENERATION_TIMEOUT_SECONDS
        if progress_callback:
            self.set_progress_callback(progress_callback)

        if cancel_event is not None and cancel_event.is_set():
            return {'status': 'cancelled', 'message': CANCELLED_MESSAGE}

        print("🚀 ComfyUI 이미지 생성 시작")

        # 1. 워크플로우 큐에 추가
        prompt_id = self.queue_workflow(workflow, extra_pnginfo=extra_pnginfo)
        if not prompt_id:
            rejection = getattr(self, 'last_rejection', '')
            if rejection:
                # 서버가 검사하고 거절했다 - 같은 것을 다시 보내도 같은 답이다.
                return {'status': 'error', 'message': rejection, 'no_retry': True, 'rejected': True}
            return {'status': 'error', 'message': '워크플로우 큐 등록 실패'}

        # 2. 실행 완료 대기
        outcome = self.wait_for_prompt(prompt_id, timeout=timeout, cancel_event=cancel_event)
        if outcome == "cancelled":
            cleanup = self.cancel_prompt(prompt_id)
            print(f"[ComfyUI] cancelled prompt_id={prompt_id} cleanup={cleanup}", flush=True)
            message = CANCELLED_MESSAGE
            if cleanup == "failed":
                # 기다리기는 그만두지만 ComfyUI 의 작업은 그대로일 수 있다 — 멈췄다고만 하면 다음 장이 그 뒤에 줄을 선다
                message = f"{CANCELLED_MESSAGE} - ComfyUI 의 작업은 멈추지 못했습니다(ComfyUI 에서 확인해 주세요)"
            return {'status': 'cancelled', 'message': message, 'prompt_id': prompt_id}
        if outcome == "timeout":
            cleanup = self.cancel_prompt(prompt_id)
            print(f"[ComfyUI] timeout after {timeout:g}s prompt_id={prompt_id} cleanup={cleanup}", flush=True)
            return {
                'status': 'error',
                'message': timeout_message(
                    'ComfyUI', timeout,
                    'ComfyUI 의 작업은 멈추지 못했습니다(ComfyUI 에서 확인해 주세요)' if cleanup == "failed" else
                    'ComfyUI 에서 이 작업을 멈추고 큐에서 정리했습니다'),
                'no_retry': True,
                'timeout': True,
                'prompt_id': prompt_id,
            }
        if outcome != "success":
            detail = str(getattr(self, 'last_error_detail', '') or '')
            message = '워크플로우 실행 실패(ComfyUI 실행 오류)'
            return {'status': 'error', 'message': f'{message}: {detail}' if detail else message}

        # 3. 결과 조회 (이제 리스트를 반환받음)
        # [수정] 변수명을 복수형(result_infos)으로 변경하여 리스트임을 명시
        result_infos = self.get_generation_result(
            prompt_id,
            workflow=workflow,
            preferred_output_node_id=preferred_output_node_id,
            history_entry=self._take_completed_entry(prompt_id),
        )
        if not result_infos:
            return {'status': 'error', 'message': '생성 결과 조회 실패'}
        
        # [핵심 수정] 반환된 리스트에서 첫 번째 결과(딕셔너리)를 선택합니다.
        first_image_info = result_infos[0]
        
        # 4. 이미지 다운로드 (선택된 딕셔너리를 사용)
        download_result = self.download_image(
            first_image_info['filename'],
            first_image_info.get('subfolder', ''),
            first_image_info.get('type', 'output')
        )
        
        if download_result:
            image, raw_image_bytes = download_result
            
            return {
                'status': 'success',
                'image': image,
                'raw_bytes': raw_image_bytes,
                'prompt_id': prompt_id,
                'filename': first_image_info['filename'],
                'source_node_id': first_image_info.get('source_node_id'),
                'source_node_type': first_image_info.get('source_node_type'),
            }
        else:
            return {'status': 'error', 'message': '이미지 다운로드 실패'}
    
    def get_available_models(self) -> List[str]:
        """
        사용 가능한 모델 목록 조회 (CheckpointLoader + UNETLoader 합침)

        CheckpointLoader와 UNETLoader의 모델을 모두 가져와서
        set으로 중복 제거 후 정렬하여 반환

        Returns:
            모델 파일명 리스트 (중복 제거됨)
        """
        try:
            response = self._http.get(f"{self.server_url}/object_info", timeout=10)

            if response.status_code == 200:
                object_info = response.json()
                all_models = set()  # 중복 제거를 위한 set

                # CheckpointLoaderSimple + UNETLoader 모델 수집.
                # 선택지 추출은 legacy/V3 스키마를 모두 아는 단일 헬퍼에 위임한다.
                #
                # ⚠️ 예전에는 `spec[0]` 을 그대로 `set.update()` 에 넣었다. V3 스펙에서는
                # 그게 문자열 "COMBO" 라, set 이 **글자 단위로 쪼개** 모델 이름 C/O/M/B
                # 를 만들었다(같은 버그의 더 나쁜 형태).
                for node_name, key in (
                    ('CheckpointLoaderSimple', 'ckpt_name'),
                    ('UNETLoader', 'unet_name'),
                ):
                    node = object_info.get(node_name) or {}
                    spec = (node.get('input') or {}).get('required', {}).get(key)
                    found = [
                        str(value).strip()
                        for value in extract_combo_options(spec)
                        if not isinstance(value, (dict, list)) and str(value or "").strip()
                    ]
                    all_models.update(found)
                    print(f"[ComfyUI] {node_name}: {len(found)} models")

                # 3. 정렬하여 반환
                if all_models:
                    sorted_models = sorted(list(all_models))
                    print(f"✅ 총 {len(sorted_models)}개 모델 (중복 제거됨): {sorted_models[:3]}{'...' if len(sorted_models) > 3 else ''}")
                    return sorted_models

            print("❌ 모델 리스트 조회 실패")
            return []

        except Exception as e:
            print(f"❌ 모델 리스트 조회 중 예외 발생: {e}")
            import traceback
            traceback.print_exc()
            return []
    
    def get_system_stats(self) -> Optional[Dict[str, Any]]:
        """시스템 상태 조회"""
        try:
            response = self._http.get(f"{self.server_url}/system_stats", timeout=5)
            
            if response.status_code == 200:
                return response.json()
            else:
                return None
                
        except Exception as e:
            print(f"❌ 시스템 상태 조회 실패: {e}")
            return None
