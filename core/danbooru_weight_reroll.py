"""Session-local, exact-region Auto-Weight rerolls. Callers hold pipeline_swap_lock."""
from __future__ import annotations

from copy import deepcopy
import random
import re
import threading

from core.auto_generation_flags import is_special_request
from core.danbooru_weight_post import (DEFAULTS, assign_weights, associate, effective_settings, load_pools,
                                        render_tokens)
from core.prompt_category_annotation import find_main_block_start


_SLOT = "_danbooru_weight_reroll"
# Held only for a few assignments: the reroll's check-and-commit, and every Random install
# (box + snapshot). A Random landing between the check and the commit must not be overwritten.
PROMPT_COMMIT_LOCK = threading.RLock()
_LINEAGE = 32   # regions one Random has produced - queued requests may still carry an older one
_SOURCES = ("Web", "Auto Generate")   # the main Generate button and Auto Gen continuations
_SEPARATOR = re.compile(r",\s*|[\r\n]+")
_COMMA = re.compile(r",[^\S\r\n]*")   # the only gap that keeps neighbours in one run / one group


def _wrap_runs(text: str, pieces: list, close: str, known: list) -> dict:
    """Random Prompt Weight runs (WEBUI/COMFYUI): the final format wraps every run of plain main tags as
    `(a, b, c:1.2)` - one piece per tag, `(` on the first and `close` (`:1.2)`) on the last.
    Returns piece start -> (bare tag, run start, run end) for every piece inside such a run.
    Only runs the final format recorded as wrapped (`known`) count - a group the user typed with the same
    weight, `(a, b:1.2)`, is the user's weighted text and stays verbatim."""
    known = [[str(tag).strip() for tag in run] for run in known if isinstance(run, (list, tuple))]
    members, i = {}, 0
    while i < len(pieces):
        if not pieces[i][2].startswith("("):
            i += 1
            continue
        j = i
        # Inner tags are escaped - the first piece ending in a bare `)` closes this parenthesis.
        while not (pieces[j][2].endswith(")") and not pieces[j][2].endswith("\\)")):
            if j + 1 >= len(pieces) or not _COMMA.fullmatch(text[pieces[j][1]:pieces[j + 1][0]]):
                j = None
                break
            j += 1
        if j is None:
            i += 1
            continue
        if pieces[j][2].endswith(close) and [p[2].strip() for p in pieces[i:j + 1]] in known:
            for k in range(i, j + 1):
                bare = pieces[k][2]
                bare = bare[1:] if k == i else bare
                bare = bare[:-len(close)] if k == j else bare
                members[pieces[k][0]] = (bare, pieces[i][0], pieces[j][1])
        i = j + 1
    return members


def _render_region(template: list, tokens: list, records: list, close: str | None) -> str:
    """Join the region; with Random Prompt Weight on, wrap each comma-joined run of plain tags again."""
    if not close:
        return "".join(tokens[part] if isinstance(part, int) else part for part in template)
    seq = []
    for part in template:
        if isinstance(part, int):
            # Plain = weight 1.0. A middle tag of a weighted group also shows bare text, but it is weighted.
            # The final format wraps main tags only - WC Solo prefix records stay bare at 1.0.
            record = records[part]
            seq.append([tokens[part], record["weight"] == 1 and record.get("list", "main_tags") == "main_tags"])
        elif isinstance(part, dict):
            seq.append([part["bare"], True])
        else:
            seq.append(part)
    units = [k for k, item in enumerate(seq) if isinstance(item, list)]

    def joined(a, b):
        return (seq[a][1] and seq[b][1]
                and bool(_COMMA.fullmatch("".join(seq[a + 1:b]))))

    opens = [not (n and joined(units[n - 1], k)) for n, k in enumerate(units)]
    closes = [not (n + 1 < len(units) and joined(k, units[n + 1])) for n, k in enumerate(units)]
    for n, k in enumerate(units):
        if seq[k][1]:
            seq[k][0] = ("(" if opens[n] else "") + seq[k][0] + (close if closes[n] else "")
    return "".join(item[0] if isinstance(item, list) else item for item in seq)


def _reshuffled(records: list, settings: dict, rng) -> list:
    """'[생성] 때도 다시 섞기' - the random body's records trade places among their own slots (main tags only;
    foreign text in the gaps stays; a list that must not move - Draft, category annotation - stays put). An
    associated group moves as one block. Each slot keeps its adjacency
    (`index`), so grouping follows the new order."""
    slots = [k for k, record in enumerate(records)
             if record.get("list") == "main_tags" and record.get("groupable", True)]
    members = [records[k] for k in slots]
    groups = associate([dict(r, spike=False) for r in members], settings) if settings.get("assoc_on") else []
    grouped = {i for group in groups for i in group}
    units = [[members[i] for i in group] for group in groups]
    units += [[member] for i, member in enumerate(members) if i not in grouped]
    rng.shuffle(units)
    out = list(records)
    for k, record in zip(slots, (record for unit in units for record in unit)):
        out[k] = dict(record, index=records[k]["index"])
    return out


def _edit_template(template: list, records: list, drop: set, extra: list) -> tuple[list, list]:
    """가변 프롬프트 - 템플릿에서 `drop`(레코드 번호) 자리를 이웃 쉼표 하나와 함께 빼고, `extra` 레코드를 끝에
    쉼표로 붙인다. 남의 글(가중치 없는 태그 · 주석 · 줄바꿈)은 그대로. 레코드는 템플릿 차례로 다시 번호를 매기고
    `index`(이웃 판정 - 쉼표만 사이에 있으면 +1)를 remember 와 같은 규칙으로 다시 센다."""
    out, strip_next = [], False
    for part in template:
        if isinstance(part, int) and part in drop:
            if out and isinstance(out[-1], str) and _COMMA.fullmatch(out[-1]):
                out.pop()
            else:
                strip_next = True   # 앞이 쉼표만이 아니면(맨 앞 · 남의 글 뒤) 뒤 틈의 머리 쉼표를 뺀다
            continue
        if strip_next and isinstance(part, str):
            head = _COMMA.match(part)
            part = part[head.end():] if head else part
            strip_next = False
            if not part:
                continue
        elif not isinstance(part, str):
            strip_next = False
        out.append(part)
    for record in extra:
        if out:
            out.append(", ")
        out.append(("new", record))
    new_template, new_records, between = [], [], ""
    for part in out:
        if isinstance(part, int) or isinstance(part, tuple):
            record = dict(records[part] if isinstance(part, int) else part[1])
            record["index"] = 0 if not new_records else (new_records[-1]["index"]
                                                         + (1 if _COMMA.fullmatch(between) else 2))
            new_template.append(len(new_records))
            new_records.append(record)
            between = ""
        else:
            new_template.append(part)
            between += part if isinstance(part, str) else "\0"   # 런 안 남의 태그 = 이웃이 끊긴다
    return new_template, new_records


def _variable_origin(meta: dict, template: list, ordered: list) -> dict | None:
    """[Random] 의 가변 계획 -> [생성] 때 다시 바꿀 출발점. 출발점 = 이번 랜덤 본문에서 가변이 넣은 태그를 빼고
    뺀 태그(필터를 거친 것)를 끝에 되살린 것 - [생성] 마다 여기서 새로 뽑는다(바꾼 위에 또 바꿔 흘러가지 않게)."""
    plan = meta.get("_danbooru_variable_plan")
    if not isinstance(plan, dict) or not isinstance(plan.get("records"), dict):
        return None
    if not plan.get("cut") and not plan.get("choices"):
        return None   # 뺄 것도 넣을 것도 없는 계획 - 보통 재배정 그대로
    try:
        origin = _origin_from_plan(plan, template, ordered)
        # 출발점에 기록이 하나도 없으면(본문이 Random 이 넣은 태그뿐) 다시 바꾸지 않는다 - 넣는 개수를 0 으로 두면 지역이
        # 비어 다음 [생성] 이 찾지 못한다(Codex 7차 리뷰 12-07). 가중치 재배정은 그대로 한다.
        return origin if origin["records"] else None
    except Exception as exc:   # 출발점을 못 만들면 [생성] 다시 바꾸기만 쉰다 - 가중치 재배정은 그대로
        print(f"Danbooru variable origin failed: {ascii(str(exc))}", flush=True)
        return None


def _origin_from_plan(plan: dict, template: list, ordered: list) -> dict:
    from core.danbooru_weight_variable import _bare, _clean

    pool = plan["records"]
    added = [_clean(tag) for tag in plan.get("added", [])]
    drop = set()
    for k, record in enumerate(ordered):
        name = _clean(record.get("tag"))
        if name in added:
            added.remove(name)
            drop.add(k)
    # Random 이 뺀 태그가 본문에 다시 있으면(S · 조합 추가 프롬프트 · 와일드카드) 그것은 사용자 것 - 되살리지도 않고
    # [생성] 이 빼지도 않는다. 둘 다 하면 같은 태그가 둘이 되고 둘 다 빠질 수 있었다(Codex 9차 리뷰 12-07).
    body = {_clean(record.get("tag")) for k, record in enumerate(ordered) if k not in drop}
    back = {_clean(tag) for tag in plan.get("removed", [])} & body
    revived = [dict(pool[tag]) for tag in plan.get("removed", []) if tag in pool and _clean(tag) not in back]
    origin_template, origin_records = _edit_template(template, ordered, drop, revived)
    # 기록이 없는 본문 태그(가중치 표 밖 - `antique school desk`) - [생성] 의 압축이 견줄 상대로만 쓴다(6차 리뷰)
    present = {str(tag) for tag in plan.get("present", []) if isinstance(tag, str)}
    tracked = {_bare(record.get("tag")) for record in origin_records}
    tracked |= {_bare(tag) for tag in [*plan.get("removed", []), *plan.get("added", [])]}
    return {"template": origin_template, "records": origin_records, "others": sorted(present - tracked - {""}),
            "cut": [name for tag in plan.get("cut", []) if (name := _clean(tag)) not in back],
            "choices": [tag for tag in plan.get("choices", []) if tag in pool], "pool": pool,
            "present": [str(tag) for tag in plan.get("present", []) if isinstance(tag, str)],
            "compress": bool(plan.get("compress"))}


def _compress_result(records: list, drop: set, added: list, others=()) -> tuple[set, list]:
    """함의 압축(PE 'tag_implication_compression' - 낱말이 다른 태그의 진부분집합이면 뺀다)을 [생성] 결과에 직접 건다.
    [Random] 은 본문 전체를 압축한 뒤라, 남은 기록 + 이번에 넣을 태그 조합만 다시 보면 된다(Codex 5차 리뷰 12-07:
    되살린 desk 옆의 school desk · 새로 넣은 summer festival 옆의 festival)."""
    kept = [(k, records[k].get("tag", "")) for k in range(len(records)) if k not in drop]
    names = [*kept, *((None, tag) for tag in added)]
    # 견줄 상대 = 남는 기록 + 넣을 태그 + 기록 없는 본문 태그(이것은 빼지 않는다 - 글은 템플릿에 그대로 있다)
    rivals = [set(str(tag).split()) for _k, tag in names] + [set(str(tag).split()) for tag in others]
    gone = {(k, tag) for k, tag in names
            if (mine := set(str(tag).split())) and any(mine < other for other in rivals)}
    drop = drop | {k for k, _tag in gone if k is not None}
    added = [tag for tag in added if (None, tag) not in gone]
    return drop, added


def _revary(variable: dict, settings: dict, rng) -> tuple[list, list, dict]:
    """출발점에서 다시 빼고 넣는다 - 색인을 묻지 않는다(후보는 [Random] 때 구간 · 갈래 · 필터를 거쳐 기억했다).
    빼는 비율 · 넣는 개수는 지금 설정을, 갈래 · 희소 구간은 그 [Random] 의 것을 쓴다."""
    from core.danbooru_weight_variable import _bare, _clean, cut_count, draw_additions

    records = variable["records"]
    cut = set(variable["cut"])
    eligible = [k for k, record in enumerate(records) if _clean(record.get("tag")) in cut]
    ratio = settings.get("variable_cut", DEFAULTS["variable_cut"]) / 100
    drop = set(rng.sample(eligible, cut_count(len(eligible), ratio, rng)))
    present = ({_bare(record.get("tag")) for record in records} | set(variable.get("present") or [])) - {""}
    added = draw_additions(variable["choices"], present, settings.get("variable_add", DEFAULTS["variable_add"]), rng)
    if variable.get("compress"):
        drop, added = _compress_result(records, drop, added, variable.get("others") or ())
    if drop and len(drop) == len(records) and not added:
        # 1. 지역을 비우지 않는다 - 빈 지역은 다음 [생성] 이 찾을 수 없어 다시 바꾸기가 멈춘다(Codex 리뷰 12-07)
        drop.discard(max(drop))
    template, new_records = _edit_template(variable["template"], records, drop,
                                           [dict(variable["pool"][tag]) for tag in added])
    change = {"removed": [records[k]["tag"] for k in sorted(drop)], "added": list(added)}
    return template, new_records, change


def _tokens(text):
    start = 0
    for separator in _SEPARATOR.finditer(text):
        if start < separator.start():
            yield start, separator.start(), text[start:separator.start()]
        start = separator.end()
    if start < len(text):
        yield start, len(text), text[start:]


def _paragraph(text: str, start: int, end: int) -> tuple[int, int]:
    """The blank-line paragraph holding text[start:end] - the random section as the box shows it."""
    head = text.rfind("\n\n", 0, start)
    tail = text.find("\n\n", end)
    return (0 if head < 0 else head + 2), (len(text) if tail < 0 else tail)


def _whole_paragraphs(text: str, block: str) -> list[int]:
    """Where `block` stands as one whole paragraph (bounded by blank lines or the ends)."""
    found, at = [], text.find(block)
    while at >= 0:
        stop = at + len(block)
        if (at == 0 or text[:at].endswith("\n\n")) and (stop == len(text) or text.startswith("\n\n", stop)):
            found.append(at)
        at = text.find(block, at + 1)
    return found


def install_random_prompt(context, prompt_context, final_prompt: str) -> None:
    """Put a fresh Random in the box and remember its weights - one step for the reroll's commit."""
    with PROMPT_COMMIT_LOCK:
        context.prompt_text = final_prompt
        remember(context, prompt_context, final_prompt)


def remember(context, prompt_context, final_prompt: str) -> None:
    """Replace the single snapshot, including clearing it when no safe mapping exists."""
    setattr(context, _SLOT, None)
    try:
        if prompt_context is None:
            return
        meta = prompt_context.metadata
        records = deepcopy(meta.get("_danbooru_weight_final_records", []))
        # e621 Auto-Boost 가 붙인 태그는 가중치 기록이 없는 남의 글 - 템플릿 · 단락 꼬리에 글자 그대로 남는다.
        # 예전엔 그것만으로 스냅숏을 버려 e621 을 켜면 [생성] 재배정이 영영 안 됐다(사용자 제보 2026-12-07).
        if not records:
            return
        # Only the random body is re-rolled. Weighted prefix records (PE prefix, wildcards in it)
        # stay as they are and are treated as foreign text. WC Solo has no random body - there
        # the wildcard text is the random part; anywhere else an empty body means no snapshot.
        if not prompt_context.settings.get("wildcard_standalone", False):
            records = [record for record in records if record.get("list") == "main_tags"]
            if not records:
                return
        # Final formatting can reorder categories. Discover exact, whole emitted pieces
        # in final-string order, never by a substring match inside a foreign/user token.
        main_start = find_main_block_start(final_prompt)
        pieces = list(_tokens(final_prompt))
        close = meta.get("_random_prompt_weight_wrap")
        close = close if isinstance(close, str) and close else None
        runs = meta.get("_random_prompt_weight_runs")
        wrapped = (_wrap_runs(final_prompt, [p for p in pieces if p[0] > main_start], close, runs)
                   if close and isinstance(runs, list) else {})

        def matches(record, start, token):
            section = "main_tags" if start > main_start else "prefix_tags"
            if main_start >= 0 and record["list"] != section:
                return False
            if record["emitted"] == token:
                return True
            # A plain tag at either end of a Random Prompt Weight run carries `(` or `:1.2)`.
            return (record.get("weight") == 1 and start in wrapped
                    and wrapped[start][0] == record["emitted"])

        # An identical untracked token in the same section makes provenance ambiguous.
        # Disable this snapshot instead of accidentally rerolling foreign text.
        for record in records:
            expected = sum(r["emitted"] == record["emitted"]
                           and (main_start < 0 or r["list"] == record["list"]) for r in records)
            if sum(matches(record, start, token) for start, _, token in pieces) != expected:
                return
        remaining = list(records)
        located = []
        for start, end, token in pieces:
            match = next((r for r in remaining if matches(r, start, token)), None)
            if match is not None:
                located.append((start, end, match))
                remaining.remove(match)
        if remaining:
            return
        start, end = located[0][0], located[-1][1]
        # A run of the Random Prompt Weight wrap is rewritten whole - its `(` and `:1.2)` move with the tags.
        if located[0][0] in wrapped:
            start = wrapped[located[0][0]][1]
        if located[-1][0] in wrapped:
            end = wrapped[located[-1][0]][2]
        para_start, para_end = _paragraph(final_prompt, start, end)
        template, ordered, cursor, previous = [], [], start, None
        at_record = {token_start: record for token_start, _, record in located}
        for token_start, token_end, _ in pieces:
            if token_start < start or token_end > end:
                continue
            record = at_record.get(token_start)
            if record is None and token_start not in wrapped:
                continue   # foreign text - stays verbatim inside the next gap
            gap = final_prompt[cursor:token_start]
            if gap:
                template.append(gap)
            cursor = token_end
            if record is None:   # a foreign plain tag inside a run: it keeps the run weight
                template.append({"bare": wrapped[token_start][0]})
                continue
            # Only a comma separator permits adjacency. Foreign tokens and comments
            # remain verbatim in the template and break runs, as do newline boundaries.
            between = final_prompt[previous:token_start] if previous is not None else ""
            index = 0 if not ordered else ordered[-1]["index"] + (1 if _COMMA.fullmatch(between) else 2)
            record["index"] = index
            template.append(len(ordered))
            ordered.append(record)
            previous = token_end
        if cursor < end:
            template.append(final_prompt[cursor:end])
        setattr(context, _SLOT, {
            "prompt": final_prompt, "region": final_prompt[start:end], "template": template, "records": ordered,
            "regions": [final_prompt[start:end]], "orders": [ordered], "templates": [template],
            "variable": _variable_origin(meta, template, ordered),
            # The rest of the random paragraph. A tag typed next to the weighted run (same line,
            # new line) is a hand edit too - the user decided edits stop the reroll (2026-12-07).
            "lead": final_prompt[para_start:start], "tail": final_prompt[end:para_end],
            "api_mode": prompt_context.settings.get("api_mode", "NAI"),
            "settings": deepcopy(effective_settings(meta.get("_danbooru_weight_settings", {}))),
            "weight_range": list(meta.get("_danbooru_weight_range", [0, 10])),
            "prompt_run_id": str(meta.get("prompt_run_id") or ""),
            "wrap_close": close,
        })
    except Exception as exc:
        print(f"Danbooru weight remember failed: {ascii(str(exc))}", flush=True)


def live_settings(context, saved: dict) -> dict:
    """The settings saved NOW (toggle off, classic design, a new chaos width apply at the next Generate).
    Bases and the weight range stay from the Random snapshot - they belong to that prompt."""
    try:
        from core.prompt_engineering_settings import load_danbooru_weight_settings

        root = getattr(getattr(context, "runtime_paths", None), "save_dir", None)
        if not root:   # no session save folder (bare contexts) - never guess a machine-wide one
            return effective_settings(saved["settings"])
        return effective_settings(load_danbooru_weight_settings(save_root=root))
    except Exception:
        return effective_settings(saved["settings"])


def auto_weight_on(context) -> bool:
    """Auto-Weight switched off in Prompt Engineering (this mode) stops the reroll too, not only the
    window's toggle - the box keeps the last weighted Random until the next Random."""
    if not getattr(getattr(context, "runtime_paths", None), "save_dir", None):
        return True   # bare contexts (no session) - the snapshot itself came from an Auto-Weight Random
    try:
        from core.prompt_engineering_runtime import PromptEngineeringHeadlessPostHook

        options = PromptEngineeringHeadlessPostHook(context)._current_options() or {}
    except Exception:
        return False  # cannot tell - leave the box alone
    return bool((options.get("preprocessing_options") or {}).get("danbooru_auto_weight"))


def _orders(saved: dict) -> tuple[list, list]:
    """Each lineage region with the record order it was rendered in ('[생성] 때도 다시 섞기' moves records)."""
    regions = saved.get("regions") or [saved["region"]]
    orders = saved.get("orders")
    if not isinstance(orders, list) or len(orders) != len(regions):
        orders = [saved["records"]] * len(regions)
    return regions, orders


def _template_for(saved: dict, region: str) -> list:
    """가변 프롬프트로 [생성] 마다 태그 수가 달라진다 - 지역마다 그때의 템플릿(없으면 [Random] 의 것)."""
    regions = saved.get("regions") or [saved["region"]]
    templates = saved.get("templates")
    if isinstance(templates, list) and len(templates) == len(regions):
        for k in range(len(regions) - 1, -1, -1):
            if regions[k] == region:
                return templates[k]
    return saved["template"]


def _records_for(saved: dict, region: str) -> list:
    regions, orders = _orders(saved)
    for k in range(len(regions) - 1, -1, -1):   # newest first, like _locate
        if regions[k] == region:
            return orders[k]
    return saved["records"]


def _locate(original: str, saved: dict):
    """The one known region of this Random that stands, with the untouched rest of its paragraph,
    as a whole paragraph of `original`. Newest first - a queued request may hold an older one."""
    lead, tail = saved.get("lead", ""), saved.get("tail", "")
    for region in reversed(saved.get("regions") or [saved["region"]]):
        if not region or original.count(region) != 1:
            continue
        spots = _whole_paragraphs(original, lead + region + tail)
        if len(spots) == 1:
            return region, spots[0] + len(lead)
    return None


def unweighted_prompt(context, prompt: str) -> str:
    """The prompt with the remembered Random's weights taken off (its Auto-Weight weights and the Random
    Prompt Weight wrap), so the preview weighs those tags afresh instead of reading them as hand-written.
    A random paragraph the user edited is left as it is - its weights are the user's now."""
    saved = getattr(context, _SLOT, None)
    if not saved or not isinstance(prompt, str):
        return prompt
    try:
        found = _locate(prompt, saved)
        if found is None:
            return prompt
        region, at = found
        records = _records_for(saved, region)
        plain = "".join(records[part]["display"] if isinstance(part, int)
                        else part["bare"] if isinstance(part, dict) else part for part in _template_for(saved, region))
        return prompt[:at] + plain + prompt[at + len(region):]
    except Exception:
        return prompt


def eligible(params: dict, saved: dict, settings: dict | None = None) -> bool:
    """Plain main-box t2i only; no history/derived source or past prompt-run lineage.

    is_special_request covers AUTO_GENERATE_SUPPRESSED_FLAGS. Independently check
    type (including reference-inset inpaint), image_bytes, result_upscale_request,
    _literal_input, _ext_origin/_ext_chain_depth and _remote_queue_source. Normal
    Web queue/Auto Gen requests acquire the current prompt_run_id at enqueue.
    """
    settings = effective_settings(saved["settings"] if settings is None else settings)
    if not settings.get("reroll_on_generate", False):
        return False
    if params.get("api_mode", "NAI") != saved["api_mode"] or is_special_request(params):
        return False
    if str(params.get("type") or "").lower() not in ("", "generate", "txt2img", "text2img"):
        return False
    if (params.get("_literal_input") or params.get("result_upscale_request")
            or params.get("image_bytes") is not None or params.get("_ext_origin")
            or params.get("_ext_chain_depth")):
        return False
    if str(params.get("_remote_queue_source") or "Web") not in _SOURCES:
        return False
    run_id = str(params.get("prompt_run_id") or params.get("promptRunId") or "")
    return (not run_id or run_id == saved["prompt_run_id"]
            or run_id == params.get("_danbooru_weight_direct_run"))


def reroll(context, params: dict, rng=None) -> bool:
    """Rewrite the request copy; commit the box/snapshot only after an exact CAS.

    Errors restore both the original request and session state. The server event
    bridge schedules prompt_sync on its asyncio loop from this worker thread.
    """
    original = params.get("input")
    saved = getattr(context, _SLOT, None)
    box_before = getattr(context, "prompt_text", None)
    committed = False
    try:
        if not saved or not isinstance(original, str):
            return False
        settings = live_settings(context, saved)
        if not eligible(params, saved, settings) or not auto_weight_on(context):
            return False
        found = _locate(original, saved)
        if found is None:
            return False
        region, at = found
        rng = rng or random.Random()
        base = _records_for(saved, region)
        template = _template_for(saved, region)
        change = None
        variable = saved.get("variable")
        if variable and settings.get("variable_on") and settings.get("variable_on_generate"):
            # 가변 프롬프트를 [생성] 때도(사용자 요청 12-07) - 그 [Random] 의 출발점에서 다시 빼고 넣는다
            template, base, change = _revary(variable, settings, rng)
        if settings.get("shuffle_on") and settings.get("shuffle_on_generate"):
            base = _reshuffled(base, settings, rng)
        records = assign_weights(base, settings, rng, saved["weight_range"], load_pools())
        tokens = render_tokens(records, saved["api_mode"],
                               bool(settings.get("step", 0) and settings.get("group_equal", True)))
        new_region = _render_region(template, tokens, records, saved.get("wrap_close"))
        output = original[:at] + new_region + original[at + len(region):]
        params["input"] = output
        with PROMPT_COMMIT_LOCK:
            box = context.prompt_text
            # The box shows this request, or the last re-roll of this Random and differs from the
            # request only in that region (a queued request carrying an older region of it).
            shows = box == original or (box == saved["prompt"]
                                        and original[:at] + saved["region"] + original[at + len(region):] == box)
            if shows and getattr(context, _SLOT, None) is saved:
                context.prompt_text = output
                regions, orders = _orders(saved)
                templates = saved.get("templates")
                if not isinstance(templates, list) or len(templates) != len(regions):
                    templates = [saved["template"]] * len(regions)
                lineage, kept, shapes = [*regions, new_region], [*orders, base], [*templates, template]
                if len(lineage) > _LINEAGE:   # keep the Random's own region - Auto Gen re-sends it every time
                    lineage = [lineage[0], *lineage[-(_LINEAGE - 1):]]
                    kept = [kept[0], *kept[-(_LINEAGE - 1):]]
                    shapes = [shapes[0], *shapes[-(_LINEAGE - 1):]]
                setattr(context, _SLOT, {**saved, "prompt": output, "region": new_region, "regions": lineage,
                                         "orders": kept, "records": base, "templates": shapes})
                committed = True
        # 이 요청은 그 Random 의 단락 그대로(가중치만 다르다) - 런 기록을 읽는 기능(눈 구도 동기화)이 그 Random 을 따른다
        params["_reroll_source_run"] = saved.get("prompt_run_id") or ""
        if committed:
            # Weights only - no negative fields: a late delivery must not overwrite a newer negative.
            # `reroll_base` = the box this re-roll replaced: a client whose box is still exactly that text
            # takes it even while the field has focus (Ctrl+Enter is pressed inside the field).
            payload = {"type": "prompt_sync", "prompt": output, "reroll_base": box}
            if change is not None:   # 화면의 '가변 프롬프트' 판이 무엇을 빼고 넣었는지 보여 준다
                payload["variable"] = change
            context.publish("danbooru_weight_prompt_sync", payload)
        return True
    except Exception as exc:
        params["input"] = original
        if committed:
            context.prompt_text = box_before
            setattr(context, _SLOT, saved)
        print(f"Danbooru weight reroll failed: {ascii(str(exc))}", flush=True)
        return False
