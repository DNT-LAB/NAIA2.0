const ENABLE_PREVIEW = true;
const SUPPORTED_MODES = new Set(['NAI', 'WEBUI', 'COMFYUI']);
const EMPTY_SET = new Set();
const NAMESPACE_RE = /^(artist|character|copyright|general|meta):(.+)$/i;
const NAI_WEIGHT_PREFIX_RE = /^[+-]?(?:\d+(?:\.\d*)?|\.\d+)::\s*/;
const NAI_WEIGHT_SUFFIX_RE = /\s*::\s*$/;
const PRESET_TOKEN_STYLES = [
  {prefix: 'preset:events', className: 'prompt-token-preset-events'},
  {prefix: 'preset:clothes', className: 'prompt-token-preset-clothes'},
  {prefix: 'preset:expressions', className: 'prompt-token-preset-expressions'},
];

// 같은 색인을 받은 하이라이터들은 지은 Set 을 함께 쓴다(읽기만 한다). 색인은 22만 개가 넘어 한 번 짓는 데
// 100~200ms 다 - PE 창은 상태가 올 때마다 Prefix · Postfix 하이라이터를 새로 붙이므로, 나눠 쓰지 않으면
// Random 한 번에 여섯 번을 다시 지어 1초 넘게 멈췄다(실측 2026-10-17).
const lookupSetCache = new WeakMap();

function makeLookupSet(values) {
  if (!values || typeof values !== 'object') return EMPTY_SET;
  const cached = lookupSetCache.get(values);
  if (cached) return cached;
  let built;
  if (values instanceof Set) built = new Set([...values].map(normalizeTagLookup).filter(Boolean));
  else if (Array.isArray(values)) built = new Set(values.map(normalizeTagLookup).filter(Boolean));
  else built = new Set(Object.keys(values).map(normalizeTagLookup).filter(Boolean));
  lookupSetCache.set(values, built);
  return built;
}

function normalizeTagLookup(value) {
  return String(value || '')
    .replace(/\\([()])/g, '$1')
    .replace(/_/g, ' ')
    .replace(/\s+/g, ' ')
    .trim()
    .toLowerCase();
}

export function normalizePromptTagToken(raw) {
  let text = String(raw || '').trim();
  if (!text) return null;
  if (text.startsWith('#')) {
    return {tag: text, namespace: 'comment', isComment: true};
  }

  while (NAI_WEIGHT_PREFIX_RE.test(text)) {
    text = text.replace(NAI_WEIGHT_PREFIX_RE, '').trim();
  }
  text = text.replace(NAI_WEIGHT_SUFFIX_RE, '').trim();

  if (!text || text.startsWith('$') || text.startsWith('__')) return null;

  let namespace = '';
  if (text.startsWith('@')) {
    namespace = 'artist';
    text = text.slice(1).trim();
  } else {
    const namespaceMatch = text.match(NAMESPACE_RE);
    if (namespaceMatch) {
      namespace = namespaceMatch[1].toLowerCase();
      text = namespaceMatch[2].trim();
    }
  }

  const tag = normalizeTagLookup(text);
  return tag ? {tag, namespace, isComment: false} : null;
}

export function createPromptTagClassifier(index = {}) {
  let highValueTags = makeLookupSet(index.highValueTags);
  let midValueTags = makeLookupSet(index.midValueTags);
  let knownTags = makeLookupSet(index.knownTags);
  let artistTags = makeLookupSet(index.artistTags);
  let characterTags = makeLookupSet(index.characterTags);
  let copyrightTags = makeLookupSet(index.copyrightTags);
  let e621Tags = makeLookupSet(index.e621Tags);

  function setIndex(nextIndex = {}) {
    highValueTags = makeLookupSet(nextIndex.highValueTags);
    midValueTags = makeLookupSet(nextIndex.midValueTags);
    knownTags = makeLookupSet(nextIndex.knownTags);
    artistTags = makeLookupSet(nextIndex.artistTags);
    characterTags = makeLookupSet(nextIndex.characterTags);
    copyrightTags = makeLookupSet(nextIndex.copyrightTags);
    e621Tags = makeLookupSet(nextIndex.e621Tags);
  }

  function classify(raw) {
    const parsed = normalizePromptTagToken(raw);
    if (!parsed) return {kind: 'plain', className: ''};
    if (parsed.isComment) return {kind: 'comment', className: 'prompt-token-comment'};

    const {tag, namespace} = parsed;
    if (namespace === 'artist' || artistTags.has(tag)) {
      return {kind: 'artist', className: 'prompt-token-artist', tag};
    }
    if (namespace === 'character' || characterTags.has(tag)) {
      return {kind: 'character', className: 'prompt-token-character', tag};
    }
    if (namespace === 'copyright' || copyrightTags.has(tag)) {
      return {kind: 'copyright', className: 'prompt-token-copyright', tag};
    }
    if (highValueTags.has(tag)) {
      return {kind: 'high', className: 'prompt-token-high', tag};
    }
    if (midValueTags.has(tag)) {
      return {kind: 'mid', className: 'prompt-token-mid', tag};
    }
    if (/^year \d{4}$/.test(tag)) {
      return {kind: 'low', className: 'prompt-token-low', tag};
    }
    if (knownTags.has(tag)) {
      return {kind: 'low', className: 'prompt-token-low', tag};
    }
    // e621 은 색인에 따로 온다(2026-10-17). 메인 프롬프트에서는 예전처럼 '아는 태그' 단계다 - `e621` 표식은 PE 색 규칙만 읽는다.
    if (e621Tags.has(tag)) {
      return {kind: 'low', className: 'prompt-token-low', tag, e621: true};
    }
    return {kind: 'unknown', className: 'prompt-token-unknown', tag};
  }

  function summarize(text) {
    const counts = {plain: 0, comment: 0, artist: 0, character: 0, copyright: 0, high: 0, mid: 0, low: 0, unknown: 0};
    splitPromptTextForClassification(text).forEach(token => {
      const result = classify(token);
      counts[result.kind] = (counts[result.kind] || 0) + 1;
    });
    return counts;
  }

  return {
    classify,
    setIndex,
    summarize,
  };
}

export function splitPromptTextForClassification(text) {
  return String(text || '')
    .split(/[,\n]/)
    .map(part => part.trim())
    .filter(Boolean);
}

function presetTokenStyle(core) {
  const text = String(core || '');
  const lower = text.toLowerCase();
  return PRESET_TOKEN_STYLES.find(style => {
    if (!lower.startsWith(style.prefix)) return false;
    const next = lower[style.prefix.length] || '';
    return !next || next === '/' || next === '(' || next === '&';
  }) || null;
}

function matchPresetPromptToken(text, index) {
  const previous = index > 0 ? text[index - 1] : '';
  if (previous && !/[\s,([{]/.test(previous)) return null;
  if (!presetTokenStyle(String(text || '').slice(index))) return null;
  let end = text.length;
  for (let cursor = index; cursor < text.length; cursor += 1) {
    if (text[cursor] === ',' || text[cursor] === '\n') {
      end = cursor;
      break;
    }
  }
  return text.substring(index, end);
}

// PE 색 규칙에서 '일반 태그' 로 모으는 분류(메인의 밝기 단계). 작가 · 캐릭터 · 작품 · 주석은 제 색을 지킨다.
const PE_FLAT_KINDS = new Set(['high', 'mid', 'low', 'unknown']);

export function createPromptHighlighter({
  document, promptEdit, escHtml, getTagFilterState = null,
  // 오버레이를 직접 줄 수 있다. 안 주면 예전대로 메인 프롬프트의 것을 찾는다.
  highlight: highlightEl = null,
  // ⚠️ 인스턴스를 둘 이상 띄울 때는 **반드시** 달리 준다. `CSS.highlights` 의 이름은
  //    문서 전역이라, 같은 이름을 쓰면 나중에 칠한 쪽이 앞의 것을 통째로 덮어
  //    먼저 만든 칸의 색이 조용히 사라진다.
  namePrefix = 'naia-ph',
  // 색 규칙. 'main' = 메인 프롬프트(밝기 단계 · Quick Filter 강조). 'pe' = PE 의 Prefix · Postfix(사용자 지시 2026-10-17):
  //   일반 태그는 단계 없이 흰색 한 밝기(`prompt-token-flat`) · e621 은 자동완성의 겨자색(`prompt-token-e621`) ·
  //   마이너스 가중치 구간은 회색조 흰색(`prompt-token-negw`) · Quick Filter 강조는 붙이지 않는다.
  palette = 'main',
}) {
  const pe = palette === 'pe';
  const highlight = highlightEl || document.getElementById('promptHighlight');
  // ⚠️ 덧칠 판은 접근성 트리에서 뺀다. 글은 같은 내용의 <textarea> 가 이미 가지고 있다(겹쳐 읽힘).
  //    안 빼면 크롬이 이 글 노드에 걸린 하이라이트 범위 수백 개를 접근성 표식으로 붙들고, 접근성이
  //    켜진 창(Windows UIA 클라이언트가 붙은 기계)에서 창을 끌 때마다 그것을 다시 맞추느라 0.25초마다
  //    100~600ms 씩 멈췄다 - 가중치 많은 긴 프롬프트일수록 심했다(사용자 제보 2026-11-02 · 실측).
  highlight?.setAttribute?.('aria-hidden', 'true');
  const wrap = highlight ? highlight.parentElement : null;
  const tagClassifier = createPromptTagClassifier();
  let mode = '';
  let state = 'disabled';

  // The overlay used to render the highlighted prompt as inline <span> tokens.
  // Problem: `word-break: break-all` breaks across inline-box boundaries
  // differently than across the <textarea>'s continuous plain text, so the span
  // overlay wrapped into MORE visual lines than the textarea — every line below
  // the divergence shifted, and clicks (which land on the transparent textarea)
  // hit a different character than the glyph the user saw. Verified: the SAME text
  // as a plain text node wraps identically to the textarea.
  // Fix: keep the existing tokenizer, but project its span markup onto PLAIN text
  // in the overlay and paint colours via the CSS Custom Highlight API (ranges add
  // zero layout). Falls back to the old span markup when the API is unavailable.
  const HIGHLIGHT_API = typeof Highlight !== 'undefined'
    && typeof CSS !== 'undefined' && CSS && !!CSS.highlights;
  let scratch = null;            // off-screen element; reuses format() to tokenize
  let dynamicStyle = null;       // holds the generated ::highlight() rules
  const registeredHighlightNames = [];
  // 치는 동안의 가벼운 길(update 위 설명) - 다 칠했을 때의 글자 마디 · 그 글 · 미룬 다 칠하기
  let paintedNode = null;
  let paintedText = '';
  let fullTimer = null;
  let firstDeferredAt = 0;

  function supports(nextMode = mode) {
    return SUPPORTED_MODES.has(nextMode);
  }

  function formatTaggedText(text) {
    if (!text) return '';
    let html = '';
    let start = 0;
    const re = /[,\n]/g;
    let match;
    while ((match = re.exec(text)) !== null) {
      html += formatTagTokenSegment(text.substring(start, match.index));
      html += escHtml(match[0]);
      start = match.index + match[0].length;
    }
    html += formatTagTokenSegment(text.substring(start));
    return html;
  }

  // Tag Filter 에 든 태그를 프롬프트에서 알아볼 수 있게 한다(사용자 사양 2026-08-31).
  //
  // 색과 밑줄은 CSS 가 정하고, 이 오버레이는 **계산된 스타일을 그대로 범위로 옮긴다**
  // (`paintWithHighlights`). 그래서 클래스만 붙이면 Custom Highlight API 경로와
  // span 폴백 경로가 함께 따라온다 - 두 곳을 따로 손댈 필요가 없다.
  function tagFilterClassFor(core) {
    if (pe || typeof getTagFilterState !== 'function') return '';
    let found = null;
    try { found = getTagFilterState(core); } catch (_error) { return ''; }
    // ⚠️ **Exclude 목록은 칠하지 않는다**(사용자 지시 2026-10-17). 처음(08-31)엔 포함 · 제외를 대칭으로 칠했는데, 제외 태그는
    //    원래 Search 가 걸러 메인 프롬프트에 나타날 일이 없었다 - 이벤트 맵 조합이 그 태그를 프롬프트에 넣을 수 있게 되며
    //    '제외한 태그가 강조되는' 화면이 생겼다. 우클릭 메뉴(chunkPanel)는 같은 조회로 두 목록을 다 본다 - 거기는 그대로다.
    if (!found || found.list === 'exclude') return '';
    return found.exact
      ? 'prompt-token-tagfilter prompt-token-tagfilter-exact'
      : 'prompt-token-tagfilter';
  }

  /** PE 색 규칙이면 밝기 단계(high · mid · low · unknown)를 한 밝기로 모으고 e621 을 가른다. 메인은 분류색 그대로. */
  function peClassName(classification) {
    if (!pe) return classification.className;
    if (classification.e621) return 'prompt-token-e621';
    return PE_FLAT_KINDS.has(classification.kind) ? 'prompt-token-flat' : classification.className;
  }

  // 시퀀스 구문(:begin / :seqN / :end)의 **앞머리만** 칠한다 - Dev0714 `PromptHighlighter` 와 같은
  // 규칙·같은 색. 내용(`:seq1 smile` 의 smile)은 뒤따르는 태그 분류색이 그대로 맡는다.
  // ⚠️ 다른 규칙보다 **먼저** 본다(Dev0714 순서). 뒤집으면 `:seq1 smile` 전체가 다른 규칙에 먹힌다.
  const SEQUENCE_HEAD_RE = /^:(begin|end|seq[a-z0-9]*)\b/i;
  function sequenceHeadClass(head) {
    const word = head.slice(1).toLowerCase();
    if (word === 'begin') return 'prompt-token-seq-begin';
    if (word === 'end') return 'prompt-token-seq-end';
    return 'prompt-token-seq-step';
  }

  function formatTagTokenSegment(segment) {
    if (!segment) return '';
    const leading = segment.match(/^\s*/)?.[0] || '';
    const trailing = segment.match(/\s*$/)?.[0] || '';
    const core = segment.substring(leading.length, segment.length - trailing.length);
    if (!core) return escHtml(segment);
    // 회수 안 된 슬래시 명령(`/seq` 를 치고 고르지 않은 채 둔 것). 태그가 아니라 명령이라는 것을
    // 색으로 알린다 - 백엔드는 생성 직전에 이 토큰을 무시한다(`_strip_slash_commands`).
    if (core.length > 1 && core.startsWith('/') && !/\s/.test(core[1])) {
      return escHtml(leading) +
        `<span class="prompt-token-slash">${escHtml(core)}</span>` +
        escHtml(trailing);
    }
    // `ref:분류:이름` · `ref:분류:__폴더__` = REFERENCE 보관함 호출 - 링크처럼 보인다(마우스를 올리면 refHoverCard 가 그림 · 넣는 글을 띄운다).
    if (/^ref:\S/i.test(core)) {
      return escHtml(leading) +
        `<span class="prompt-token-ref">${escHtml(core)}</span>` +
        escHtml(trailing);
    }
    const seqHead = core.match(SEQUENCE_HEAD_RE);
    if (seqHead) {
      const head = seqHead[0];
      const rest = core.substring(head.length);
      return escHtml(leading) +
        `<span class="${sequenceHeadClass(head)}">${escHtml(head)}</span>` +
        (rest ? formatTagTokenSegment(rest) : '') +
        escHtml(trailing);
    }
    // `-태그` 는 생성 직전에 **네거티브로 옮겨진다**
    // (headless_generation_service._expand_input_wildcards). 여기서 알려 주지 않으면
    // 사용자는 그 태그가 포지티브에 남아 있는 줄 안다(사용자 지적).
    // ⚠️ `::` 가 있으면 NAI 음수 가중치이지 이동이 아니다 - 백엔드와 같은 판정.
    if (core.length > 1 && core.startsWith('-') && !core.includes('::')) {
      return escHtml(leading) +
        `<span class="prompt-token-minus">${escHtml(core)}</span>` +
        escHtml(trailing);
    }
    const presetStyle = presetTokenStyle(core);
    if (presetStyle) {
      return escHtml(leading) +
        formatPresetPromptToken(core, presetStyle) +
        escHtml(trailing);
    }
    const classification = tagClassifier.classify(core);
    const filterClass = tagFilterClassFor(core);
    const className = [peClassName(classification), filterClass].filter(Boolean).join(' ');
    if (!className) return escHtml(segment);
    return escHtml(leading) +
      `<span class="${className}">${escHtml(core)}</span>` +
      escHtml(trailing);
  }

  function formatPresetPromptToken(core, presetStyle) {
    const splitIndex = (() => {
      const slash = core.indexOf('/');
      const amp = core.indexOf('&');
      if (slash < 0) return amp < 0 ? core.length : amp;
      if (amp < 0) return slash;
      return Math.min(slash, amp);
    })();
    const head = core.substring(0, splitIndex);
    const tail = core.substring(splitIndex);
    const contextIndex = head.indexOf('(');
    const axis = contextIndex >= 0 ? head.substring(0, contextIndex) : head;
    const context = contextIndex >= 0 ? head.substring(contextIndex) : '';
    return `<span class="${presetStyle.className} prompt-token-preset-axis">${escHtml(axis)}</span>` +
      (context ? `<span class="prompt-token-preset-context">${escHtml(context)}</span>` : '') +
      formatPresetTail(tail, presetStyle.className);
  }

  function formatPresetTail(tail, axisClassName) {
    if (!tail) return '';
    let html = '';
    let start = 0;
    for (let index = 0; index < tail.length; index += 1) {
      const ch = tail[index];
      if (ch !== '/' && ch !== '&') continue;
      if (index > start) {
        html += `<span class="${axisClassName} prompt-token-preset-part">${escHtml(tail.substring(start, index))}</span>`;
      }
      html += `<span class="prompt-token-preset-separator">${escHtml(ch)}</span>`;
      start = index + 1;
    }
    if (start < tail.length) {
      html += `<span class="${axisClassName} prompt-token-preset-part">${escHtml(tail.substring(start))}</span>`;
    }
    return html;
  }

  function formatNai(text) {
    if (!text) return '<br>';
    let html = '';
    let pos = 0;
    const re = /([+-]?(?:\d+(?:\.\d*)?|\.\d+))(::)([\s\S]*?)(::)/g;
    let match;
    while ((match = re.exec(text)) !== null) {
      html += formatTaggedText(text.substring(pos, match.index));
      const weight = parseFloat(match[1]);
      const cls = weight < 1.0 ? 'nai-wt-blue' : weight > 1.0 ? 'nai-wt-red' : '';
      const mark = '<span class="nai-wt-mark">::</span>';
      // PE 색 규칙: 마이너스 가중치 구간은 태그마다 분류하지 않고 통째로 회색조 흰색 - '빼는 태그' 로 읽히게(작가여도 같다).
      const inner = pe && weight < 0 && match[3]
        ? `<span class="prompt-token-negw">${escHtml(match[3])}</span>`
        : formatTaggedText(match[3]);
      if (cls) {
        html += `<span class="${cls}"><span class="nai-wt-open">${escHtml(match[1])}</span>${mark}${inner}${mark}</span>`;
      } else {
        html += escHtml(match[1]) + mark + inner + mark;
      }
      pos = match.index + match[0].length;
    }
    html += formatTaggedText(text.substring(pos));
    return html + '<br>';
  }

  function matchWebAngleToken(text, index) {
    if (text[index] !== '<') return null;
    const end = text.indexOf('>', index + 1);
    if (end === -1) return null;
    const token = text.substring(index, end + 1);
    return /^<(?:lora|lyco|hypernet|embedding):[^>\n]+>$/.test(token) ? token : null;
  }

  function formatWebSegment(text, index = 0, closingChar = '', depth = 0) {
    let html = '';
    let cursor = index;
    let explicitWeight = null;
    let textBuffer = '';

    function flushTextBuffer() {
      if (!textBuffer) return;
      html += formatTaggedText(textBuffer);
      textBuffer = '';
    }

    while (cursor < text.length) {
      const ch = text[cursor];

      if (closingChar && ch === closingChar) {
        flushTextBuffer();
        return {html, index: cursor + 1, closed: true, explicitWeight};
      }

      if (ch === '\\' && cursor + 1 < text.length) {
        flushTextBuffer();
        html += `<span class="webui-escape">${escHtml(text.substring(cursor, cursor + 2))}</span>`;
        cursor += 2;
        continue;
      }

      const angleToken = matchWebAngleToken(text, cursor);
      if (angleToken) {
        flushTextBuffer();
        html += `<span class="webui-angle">${escHtml(angleToken)}</span>`;
        cursor += angleToken.length;
        continue;
      }

      const presetToken = matchPresetPromptToken(text, cursor);
      if (presetToken) {
        flushTextBuffer();
        html += formatTagTokenSegment(presetToken);
        cursor += presetToken.length;
        continue;
      }

      if (ch === '(' || ch === '[') {
        flushTextBuffer();
        const close = ch === '(' ? ')' : ']';
        let tone = ch === '(' ? 'webui-up' : 'webui-down';
        const depthClass = `webui-depth-${(depth % 3) + 1}`;
        const inner = formatWebSegment(text, cursor + 1, close, depth + 1);
        if (ch === '(' && inner.explicitWeight != null) {
          tone = inner.explicitWeight < 1 ? 'webui-down' : inner.explicitWeight > 1 ? 'webui-up' : 'webui-neutral';
        }
        const openBracket = `<span class="webui-bracket ${tone}-bracket">${escHtml(ch)}</span>`;
        if (inner.closed) {
          const closeBracket = `<span class="webui-bracket ${tone}-bracket">${escHtml(close)}</span>`;
          html += `<span class="webui-group ${tone} ${depthClass}">${openBracket}${inner.html}${closeBracket}</span>`;
        } else {
          html += `${openBracket}${inner.html}`;
        }
        cursor = inner.index;
        continue;
      }

      if (closingChar === ')' && ch === ':') {
        const weightMatch = text.slice(cursor).match(/^:\s*-?(?:\d+(?:\.\d+)?|\.\d+)(?=\))/);
        if (weightMatch) {
          flushTextBuffer();
          const weightText = weightMatch[0];
          const weightValue = parseFloat(weightText.slice(1));
          explicitWeight = weightValue;
          const tone = weightValue < 1 ? 'webui-weight-down' : weightValue > 1 ? 'webui-weight-up' : 'webui-weight-neutral';
          html += `<span class="webui-weight ${tone}">${escHtml(weightText)}</span>`;
          cursor += weightText.length;
          continue;
        }
      }

      if (!closingChar && (ch === ')' || ch === ']')) {
        flushTextBuffer();
        const tone = ch === ')' ? 'webui-up-bracket' : 'webui-down-bracket';
        html += `<span class="webui-bracket ${tone}">${escHtml(ch)}</span>`;
        cursor += 1;
        continue;
      }

      textBuffer += ch;
      cursor += 1;
    }

    flushTextBuffer();
    return {html, index: cursor, closed: false, explicitWeight};
  }

  function formatWeb(text) {
    if (!text) return '<br>';
    return formatWebSegment(text).html + '<br>';
  }

  function format(text, nextMode = mode) {
    if (nextMode === 'NAI') return formatNai(text);
    if (nextMode === 'WEBUI' || nextMode === 'COMFYUI') return formatWeb(text);
    return escHtml(text || '') + '<br>';
  }

  function syncScroll() {
    if (highlight && state !== 'disabled') {
      highlight.scrollTop = promptEdit.scrollTop;
      highlight.scrollLeft = promptEdit.scrollLeft;
    }
  }

  function ensureScratch() {
    if (!scratch) {
      scratch = document.createElement('div');
      scratch.setAttribute('aria-hidden', 'true');
      // Off-screen but IN the document so getComputedStyle resolves token colours
      // from the cascade (.prompt-token-* / .nai-wt-* / .webui-* in style.css).
      scratch.style.cssText = 'position:absolute;left:-99999px;top:0;width:1px;'
        + 'height:1px;overflow:hidden;visibility:hidden;pointer-events:none;';
    }
    if (!scratch.isConnected && document.body) document.body.appendChild(scratch);
    if (!dynamicStyle) {
      dynamicStyle = document.createElement('style');
      dynamicStyle.setAttribute('data-prompt-highlight', 'dynamic');
      document.head.appendChild(dynamicStyle);
    }
  }

  function clearCustomHighlights() {
    if (!HIGHLIGHT_API) return;
    for (const name of registeredHighlightNames) CSS.highlights.delete(name);
    registeredHighlightNames.length = 0;
    if (dynamicStyle) dynamicStyle.textContent = '';
  }

  // Reuse the existing span tokenizer, then re-express it as plain text + painted
  // ranges so the overlay wraps exactly like the textarea (see note above).
  function paintWithHighlights(value) {
    ensureScratch();
    scratch.innerHTML = format(value);
    const walker = document.createTreeWalker(scratch, NodeFilter.SHOW_TEXT);
    let plain = '';
    const colorRanges = new Map();   // computed color   -> [[start,end], ...]
    const bgRanges = new Map();      // computed bgColor  -> {depth, spans:[...]}
    // `-태그`(네거티브로 빠지는 것)는 **취소선**으로 알린다. 색상(hue)은 이미 artist/
    // character/preset 이 나눠 갖고 있어 하나 더 끼면 서로 흐려진다 - 아무도 안 쓰는
    // 채널을 쓴다(사용자 지적: "아티스트 태그가 이미 붉은색을 점유").
    // ⚠️ `::highlight()` 가 `text-decoration` 을 받는지 이 런타임에서 실측 확인했다
    //    (Chrome 151: `text-decoration: line-through rgb(...)` 로 보존됨).
    const decoRanges = new Map();    // "line|color|thickness" -> [[start,end], ...]
    const styleCache = new Map();
    const computed = (el) => {
      let cs = styleCache.get(el);
      if (!cs) { cs = getComputedStyle(el); styleCache.set(el, cs); }
      return cs;
    };
    let node;
    while ((node = walker.nextNode())) {
      const start = plain.length;
      plain += node.nodeValue;
      const end = plain.length;
      if (end === start) continue;
      const parent = node.parentElement;
      if (parent && parent !== scratch) {
        const color = computed(parent).color;
        if (color) {
          let arr = colorRanges.get(color);
          if (!arr) { arr = []; colorRanges.set(color, arr); }
          arr.push([start, end]);
        }
        const line = computed(parent).textDecorationLine;
        if (line && line !== 'none') {
          const deco = {
            line,
            color: computed(parent).textDecorationColor || 'currentcolor',
            thickness: computed(parent).textDecorationThickness || 'auto',
          };
          // 값을 키에 이어 붙여 인코딩하지 않는다 - 구분자가 없으면 서로 다른 조합이
          // 같은 키가 될 수 있다. 키는 식별용이고 값은 레코드에 담는다.
          const key = `${deco.line}|${deco.color}|${deco.thickness}`;
          let rec = decoRanges.get(key);
          if (!rec) { rec = {...deco, spans: []}; decoRanges.set(key, rec); }
          rec.spans.push([start, end]);
        }
        let el = parent;
        let depth = 0;
        while (el && el !== scratch) {
          const bg = computed(el).backgroundColor;
          if (bg && bg !== 'rgba(0, 0, 0, 0)' && bg !== 'transparent') {
            let rec = bgRanges.get(bg);
            if (!rec) { rec = {depth, spans: []}; bgRanges.set(bg, rec); }
            rec.spans.push([start, end]);
          }
          el = el.parentElement;
          depth += 1;
        }
      }
    }
    clearCustomHighlights();
    // Plain text MUST equal the textarea value so wrapping (and the caret) match.
    // If the tokenizer ever altered the text, fall back to span markup rather than
    // desync the caret.
    if (plain !== value) {
      highlight.innerHTML = format(value);
      paintedNode = null;
      paintedText = '';
      return;
    }
    highlight.textContent = plain;
    const textNode = highlight.firstChild;
    paintedNode = textNode;
    paintedText = textNode ? plain : '';
    if (!textNode) return;
    const makeRange = (s, e) => {
      const r = document.createRange();
      r.setStart(textNode, s);
      r.setEnd(textNode, e);
      return r;
    };
    let css = '';
    let ci = 0;
    for (const [color, spans] of colorRanges) {
      const name = `${namePrefix}c-${ci}`;
      ci += 1;
      const h = new Highlight();
      for (const [s, e] of spans) h.add(makeRange(s, e));
      h.priority = 100;
      CSS.highlights.set(name, h);
      registeredHighlightNames.push(name);
      css += `::highlight(${name}){color:${color};}`;
    }
    let bi = 0;
    for (const [bg, rec] of bgRanges) {
      const name = `${namePrefix}b-${bi}`;
      bi += 1;
      const h = new Highlight();
      for (const [s, e] of rec.spans) h.add(makeRange(s, e));
      h.priority = rec.depth;   // nested group backgrounds composite by depth
      CSS.highlights.set(name, h);
      registeredHighlightNames.push(name);
      css += `::highlight(${name}){background-color:${bg};}`;
    }
    let di = 0;
    for (const rec of decoRanges.values()) {
      const name = `${namePrefix}d-${di}`;
      di += 1;
      const h = new Highlight();
      for (const [s, e] of rec.spans) h.add(makeRange(s, e));
      // 색·배경보다 위에 얹는다 - 선은 글자를 덮는 것이 아니라 함께 보여야 한다.
      h.priority = 200;
      CSS.highlights.set(name, h);
      registeredHighlightNames.push(name);
      css += `::highlight(${name}){text-decoration:${rec.line};`
        + `text-decoration-color:${rec.color};text-decoration-thickness:${rec.thickness};}`;
    }
    if (dynamicStyle) dynamicStyle.textContent = css;
  }

  // ── 치는 동안의 가벼운 길(사용자 제보 2026-11-30 - 긴 Prefix/Postfix 에서 입력 렉) ──────────────────────
  // 다 칠하기는 글 전체를 HTML 로 만들어 숨은 칸에 넣고 스타일을 계산한다 - 6000자에서 한 글자에 28ms(실측).
  // 색 범위(Range)를 붙이는 일은 0.4ms 뿐이다. 그래서 긴 글에서 몇 글자만 바뀌면 오버레이의 글자 마디만
  // `replaceData` 로 고친다 - 살아 있는 Range 는 DOM 이 알아서 밀어 주므로 색이 그대로 따라간다(새로 친 글자만
  // 잠깐 기본색). 다 칠하기는 손을 멈추면(FULL_IDLE_MS) · 계속 쳐도 FULL_MAX_WAIT_MS 마다 한 번.
  const QUICK_MIN_LENGTH = 1200;    // 짧은 글은 바로 다 칠해도 가볍다
  const QUICK_MAX_EDIT = 64;        // 붙여넣기 · 통째 바꾸기는 바로 다 칠한다
  const FULL_IDLE_MS = 120;
  const FULL_MAX_WAIT_MS = 400;

  function quickPatch(value) {
    const node = paintedNode;
    if (!node || node.parentNode !== highlight || node.nodeValue !== paintedText) return false;
    if (value.length < QUICK_MIN_LENGTH) return false;
    const old = paintedText;
    const max = Math.min(old.length, value.length);
    let start = 0;
    while (start < max && old.charCodeAt(start) === value.charCodeAt(start)) start += 1;
    let endOld = old.length;
    let endNew = value.length;
    while (endOld > start && endNew > start && old.charCodeAt(endOld - 1) === value.charCodeAt(endNew - 1)) {
      endOld -= 1;
      endNew -= 1;
    }
    if (endOld - start > QUICK_MAX_EDIT || endNew - start > QUICK_MAX_EDIT) return false;
    node.replaceData(start, endOld - start, value.slice(start, endNew));
    paintedText = value;
    return true;
  }

  function cancelDeferredFull() {
    if (fullTimer) clearTimeout(fullTimer);
    fullTimer = null;
  }

  function fullUpdate() {
    cancelDeferredFull();
    if (!highlight || !supports()) return;
    if (HIGHLIGHT_API) paintWithHighlights(promptEdit.value);
    else highlight.innerHTML = format(promptEdit.value);
    if (state !== 'disabled') syncScroll();
  }

  function update() {
    if (!highlight || !supports()) return;
    const value = promptEdit.value;
    // 같은 글로 또 불렸고 다 칠하기가 미뤄져 있다(한 입력에 손이 둘) - 미룬 것이 곧 칠한다.
    if (fullTimer && value === paintedText) return;
    if (HIGHLIGHT_API && value !== paintedText && quickPatch(value)) {
      if (state !== 'disabled') syncScroll();
      const now = Date.now();
      if (!fullTimer) firstDeferredAt = now;
      cancelDeferredFull();
      const wait = Math.max(0, Math.min(FULL_IDLE_MS, firstDeferredAt + FULL_MAX_WAIT_MS - now));
      fullTimer = setTimeout(fullUpdate, wait);
      return;
    }
    fullUpdate();
  }

  function desiredState() {
    if (!ENABLE_PREVIEW || !wrap || !supports()) return 'disabled';
    return document.activeElement === promptEdit ? 'editing' : 'preview';
  }

  function applyState() {
    if (!wrap) return;
    state = desiredState();
    wrap.classList.toggle('nai-preview', state === 'preview');
    wrap.classList.toggle('is-editing', state === 'editing');
    if (state === 'preview') update();
  }

  function setMode(nextMode) {
    mode = nextMode;
    applyState();
  }

  function setTagClassificationIndex(index) {
    tagClassifier.setIndex(index);
    update();
  }

  /** 이 인스턴스가 문서에 남긴 것을 거둔다 - 전역 `CSS.highlights` 와 <style>,
   *  그리고 몸통 밖에 붙여 둔 계산용 요소. 한 판에 하나씩 띄우는 칸이라 필요하다. */
  function destroy() {
    cancelDeferredFull();
    paintedNode = null;
    clearCustomHighlights();
    if (dynamicStyle?.parentNode) dynamicStyle.parentNode.removeChild(dynamicStyle);
    dynamicStyle = null;
    if (scratch?.parentNode) scratch.parentNode.removeChild(scratch);
    scratch = null;
  }

  return {
    setMode,
    destroy,
    setTagClassificationIndex,
    classifyPromptTag: tagClassifier.classify,
    summarizeTagClasses: tagClassifier.summarize,
    update,
    syncScroll,
    applyState,
    format,
  };
}
