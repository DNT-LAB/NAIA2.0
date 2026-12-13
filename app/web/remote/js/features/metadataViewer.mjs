import {imageGenerationMode, loadBlockReason, shortBlockReason} from './generationModeGate.mjs?v=20261123-loadgate';

// Rescale 값의 키는 그림의 모드가 정한다: 내장 ANIMA 는 `rescale_cfg`(RescaleCFG 노드의 multiplier), 나머지는 `cfg_rescale`.
// ANIMA 그림에는 두 키가 함께 들어 있고 `cfg_rescale` 은 공통 기본값 0 이다 - 그쪽을 읽으면 0.5 가 0 으로 보인다(감사 2026-12-13).
export const metadataRescaleKey = data => imageGenerationMode(data) === 'ANIMA' ? 'rescale_cfg' : 'cfg_rescale';

// 저장된 ANIMA 파일을 읽은 응답에는 `rescale_cfg` 가 값 목록에 없다(실제 파일로 확인 2026-12-13).
// 그 파일이 남긴 기록(`naia_profile`), 그다음 그래프의 RescaleCFG 노드(추출기가 `parameters.cfg_rescale` 로 읽는다)에서 찾는다.
// 요청 파라미터(`generation_params`)의 `cfg_rescale` 은 공통 기본값 0 이라 여기서 보지 않는다.
export function metadataRescaleValue(data, key, found) {
  const present = value => value !== undefined && value !== null && value !== '';
  if (key !== 'rescale_cfg' || present(found)) return found;
  const raw = data && typeof data === 'object' && Object.prototype.hasOwnProperty.call(data, 'raw') ? data.raw : data;
  const extracted = raw?.extracted_metadata;
  const candidates = [extracted?.naia_profile?.rescale_cfg, raw?.metadata?.naia_profile?.rescale_cfg,
    extracted?.parameters?.cfg_rescale];
  const value = candidates.find(present);
  return value === undefined ? found : value;
}

export function createMetadataViewer({
  document,
  fetch,
  escHtml,
  showToast,
  onApplyPrompt = null,
  onApplySettings = null,
  onApplyCharacterSettings = null,
  // 캐릭터만 얹는다(설정값은 안 건드린다). 기존 슬롯 처리 방식은 호스트가 묻는다.
  onApplyCharacters = null,
  onSendImg2Img = null,
  onRestoreVibeTransfer = null,
  canUseDesktopImg2Img = () => true,
  getCurrentImageUrl = () => '',
  // 지금 생성 모드(NAI · WEBUI · COMFYUI · ANIMA). 주면 다른 모드 · 모드 불명 그림의 불러오기 단추를 막는다(11-23).
  getGenerationMode = null,
}) {
  const statusEl = document.getElementById('metadataStatus');
  const titleEl = document.getElementById('metadataTitle');
  const previewEl = document.getElementById('metadataPreview');
  const previewEmptyEl = document.getElementById('metadataPreviewEmpty');
  const imageInfoEl = document.getElementById('metadataImageInfo');
  const modelInfoEl = document.getElementById('metadataModelInfo');
  const promptEl = document.getElementById('metadataPrompt');
  const negativeEl = document.getElementById('metadataNegative');
  const charactersTitleEl = document.getElementById('metadataCharactersTitle');
  const charactersEl = document.getElementById('metadataCharacters');
  const charRefTitleEl = document.getElementById('metadataCharacterRefTitle');
  const charRefEl = document.getElementById('metadataCharacterRef');
  const paramsEl = document.getElementById('metadataParams');
  const rawEl = document.getElementById('metadataRaw');
  const refreshBtn = document.getElementById('metadataRefreshBtn');
  const applyPromptBtn = document.getElementById('metadataApplyPromptBtn');
  const applySettingsBtn = document.getElementById('metadataApplySettingsBtn');
  const applyCharacterSettingsBtn = document.getElementById('metadataApplyCharacterSettingsBtn');
  const applyCharactersBtn = document.getElementById('metadataApplyCharactersBtn');
  const restoreVibeBtn = document.getElementById('metadataRestoreVibeBtn');
  const sendImg2ImgBtn = document.getElementById('metadataSendImg2ImgBtn');
  if (sendImg2ImgBtn) sendImg2ImgBtn.style.display = 'none';

  const EMPTY_SOURCE = {kind: 'empty', path: ''};
  let currentSource = EMPTY_SOURCE;
  let currentActionPayload = null;
  let activeImageCleanup = null;
  let loading = false;
  let requestSerial = 0;

  function setStatus(text, tone = '') {
    if (!statusEl) return;
    statusEl.textContent = text || '';
    statusEl.dataset.tone = tone;
  }

  function safeText(value) {
    if (value == null || value === '') return '';
    if (typeof value === 'string') return value;
    return JSON.stringify(value, null, 2);
  }

  function tryParseJson(value) {
    if (typeof value !== 'string') return value;
    const trimmed = value.trim();
    if (!trimmed || !/^[{[]/.test(trimmed)) return value;
    try {
      return JSON.parse(trimmed);
    } catch (_) {
      return value;
    }
  }

  function isObject(value) {
    return !!value && typeof value === 'object' && !Array.isArray(value);
  }

  function isPresent(value) {
    return value !== undefined && value !== null && value !== '';
  }

  function normalizeArray(value) {
    if (!isPresent(value)) return [];
    if (Array.isArray(value)) return value.filter(isPresent);
    return [value];
  }

  function normalizeStringList(value) {
    const parsed = tryParseJson(value);
    if (!isPresent(parsed)) return [];
    const items = Array.isArray(parsed) ? parsed : [parsed];
    return items
      .map(item => String(item ?? '').trim())
      .filter(Boolean);
  }

  function normalizeNumberList(value) {
    const parsed = tryParseJson(value);
    if (!isPresent(parsed)) return [];
    const items = Array.isArray(parsed) ? parsed : [parsed];
    return items
      .map(item => Number(item))
      .filter(item => Number.isFinite(item));
  }

  function normalizeBoolean(value) {
    if (typeof value === 'boolean') return value;
    if (typeof value === 'number') return value !== 0;
    const text = String(value ?? '').trim().toLowerCase();
    return !['', '0', 'false', 'none', 'null', 'undefined'].includes(text);
  }

  function modelFromSource(source) {
    const text = String(source || '');
    const modelMap = [
      ['NovelAI Diffusion V4.5 4BDE2A90', 'NAID4.5F'],
      ['NovelAI Diffusion V4.5 C02D4F98', 'NAID4.5C'],
      ['NovelAI Diffusion V4 7ABFFA2A', 'NAID4.0C'],
      ['NovelAI Diffusion V4 37442FCA', 'NAID4.0F'],
    ];
    const matched = modelMap.find(([needle]) => text.includes(needle));
    return matched ? matched[1] : '';
  }

  // Freshly-generated in-memory history items carry no `Source` hash (NAI only
  // writes that into the saved PNG), so fall back to the NAI `model` field. Handles
  // both the short code the UI stores ("NAID4.5F") and the wire string
  // ("nai-diffusion-4-5-full"); returns '' for non-NAI models (no vibe there).
  function naiModelCode(data) {
    const raw = String(findValue(data, ['model', 'Model', 'model_name']) || '').trim();
    if (/^NAID/i.test(raw)) return raw;
    const source = String(findValue(data, ['Source', 'source']) || '');
    const text = `${source} ${raw}`.toLowerCase();
    // ⚠️ V4 는 Full/Curated 의 **표시 라벨이 같아** 해시로만 갈린다. 해시를 먼저 본다.
    const hashes = [
      // V5 Full Medium 은 표시 라벨이 Full 과 같다('NovelAI Diffusion V5') - 해시로만 갈린다.
      ['70ab5786', 'NAID5FM'], ['93f4bd30', 'NAID5FM'],
      ['4bde2a90', 'NAID4.5F'], ['c02d4f98', 'NAID4.5C'],
      ['7abffa2a', 'NAID4.0C'], ['37442fca', 'NAID4.0F'],
    ];
    const byHash = hashes.find(([needle]) => text.includes(needle));
    if (byHash) return byHash[1];
    // 와이어 이름 -> 표시 라벨 순. **긴 것부터** 봐야 한다 -
    // 'novelai diffusion v4' 는 'novelai diffusion v4.5 full' 의 접두사라
    // 짧은 것을 먼저 대면 4.5 가 4 로 떨어진다.
    // V5 가 이 목록에서 빠져 있어 메타데이터를 읽으면 라벨이 그대로 모델 키로
    // 흘러갔다(사용자 제보 2026-08-22).
    const map = [
      ['nai-diffusion-5-full-medium', 'NAID5FM'],     // Full 보다 **앞** - 긴 것부터
      ['nai-diffusion-5-full', 'NAID5F'],
      ['nai-diffusion-5-curated', 'NAID5C'],
      ['nai-diffusion-4-5-full', 'NAID4.5F'],
      ['nai-diffusion-4-5-curated', 'NAID4.5C'],
      ['nai-diffusion-4-full', 'NAID4.0F'],
      ['nai-diffusion-4-curated', 'NAID4.0C'],
      ['nai-diffusion-3', 'NAID3'],
      ['novelai diffusion v5 full', 'NAID5F'],
      ['novelai diffusion v5 curated', 'NAID5C'],
      ['novelai diffusion v5', 'NAID5F'],
      ['novelai diffusion v4.5 full', 'NAID4.5F'],
      ['novelai diffusion v4.5 curated', 'NAID4.5C'],
      ['novelai diffusion v4.5', 'NAID4.5F'],
      ['novelai diffusion v3', 'NAID3'],
    ];
    const matched = map.find(([needle]) => text.includes(needle));
    return matched ? matched[1] : '';
  }

  function alignNumberList(values, count, fallback) {
    return Array.from({length: count}, (_, index) => (
      Number.isFinite(values[index]) ? values[index] : fallback
    ));
  }

  function releaseOwnedImage() {
    if (typeof activeImageCleanup === 'function') activeImageCleanup();
    activeImageCleanup = null;
  }

  function getRaw(data) {
    if (!data || typeof data !== 'object') return data;
    return Object.prototype.hasOwnProperty.call(data, 'raw') ? data.raw : data;
  }

  function metadataSources(data) {
    const summary = isObject(data?.summary) ? data.summary : {};
    const raw = getRaw(data);
    const extracted = isObject(raw?.extracted_metadata) ? raw.extracted_metadata : {};
    const generationParams = isObject(raw?.generation_params) ? raw.generation_params : {};
    const promptContext = isObject(raw?.prompt_context) ? raw.prompt_context : {};
    const apiMetadata = isObject(raw?.api_metadata) ? raw.api_metadata : {};
    const rawAsMetadata = isObject(raw) && !raw.extracted_metadata ? raw : {};
    const comment = tryParseJson(extracted.Comment || extracted.comment || rawAsMetadata.Comment || rawAsMetadata.comment);
    const extractedParams = isObject(extracted.parameters) ? extracted.parameters : {};
    const rawParams = isObject(rawAsMetadata.parameters) ? rawAsMetadata.parameters : {};
    return [
      summary,
      extracted,
      rawAsMetadata,
      isObject(comment) ? comment : {},
      extractedParams,
      rawParams,
      generationParams,
      apiMetadata,
      promptContext,
      isObject(raw?.image) ? raw.image : {},
    ].filter(source => isObject(source) && Object.keys(source).length > 0);
  }

  function findValue(data, aliases) {
    const sources = metadataSources(data);
    for (const source of sources) {
      for (const alias of aliases) {
        if (isPresent(source[alias])) return source[alias];
      }
    }
    return '';
  }

  function getPrompt(data) {
    const summaryPrompt = data?.summary?.prompt;
    return isPresent(summaryPrompt)
      ? summaryPrompt
      : findValue(data, ['prompt', 'input', '_raw_input', 'Description', 'description']);
  }

  function getNegative(data) {
    const summaryNegative = data?.summary?.negative;
    return isPresent(summaryNegative)
      ? summaryNegative
      : findValue(data, ['uc', 'negative', 'negative_prompt']);
  }

  function extractCharCaptions(promptData) {
    const parsed = tryParseJson(promptData);
    const captions = parsed?.caption?.char_captions;
    if (!Array.isArray(captions)) return [];
    return captions.map(item => {
      if (typeof item === 'string') return item;
      if (isObject(item)) return item.char_caption || '';
      return '';
    }).filter(isPresent);
  }

  function getCharacters(data) {
    // _executed_characters: NAI 캐릭터는 페이로드 빌드 시점 늦은 바인딩이라 요청
    // params에 없다 — api_service가 기록한 실행본 키(인앱 생성 결과/히스토리용).
    const direct = normalizeArray(findValue(data, ['characters', 'char_captions', '_executed_characters']));
    if (direct.length) return direct;
    return extractCharCaptions(findValue(data, ['v4_prompt']));
  }

  function getCharacterNegatives(data) {
    const direct = findValue(data, ['characters_uc', 'char_captions_uc', '_executed_characters_uc']);
    // 배열은 빈 항목을 걸러내지 않는다 — C1 uc가 비어 있을 때 인덱스가 밀려
    // C2의 네거티브가 C1로 표시되는 정렬 붕괴 방지.
    if (Array.isArray(direct) && direct.length) return direct.map(value => (value == null ? '' : value));
    if (!Array.isArray(direct) && isPresent(direct)) return [direct];
    return extractCharCaptions(findValue(data, ['v4_negative_prompt']));
  }

  function formatCharacterPrompts(data) {
    const characters = getCharacters(data);
    const negatives = getCharacterNegatives(data);
    return characters.map((character, index) => {
      const lines = [`C${index + 1} Prompt: ${safeText(character)}`];
      if (isPresent(negatives[index])) lines.push(`C${index + 1} Negative: ${safeText(negatives[index])}`);
      return lines.join('\n');
    }).join('\n\n');
  }

  function getDimensions(data) {
    const width = findValue(data, ['width']);
    const height = findValue(data, ['height']);
    return {width, height};
  }

  function getModelInfo(data) {
    const software = findValue(data, ['Software', 'software']);
    const source = findValue(data, ['Source', 'source']);
    if (software === 'NovelAI' && source) return source;
    return source || findValue(data, ['model', 'Model', 'model_name', 'checkpoint']) || software || '';
  }

  function getVibeTransferData(data) {
    const referenceImages = normalizeStringList(findValue(data, ['reference_image_multiple']));
    if (!referenceImages.length) return null;

    const source = findValue(data, ['Source', 'source']);
    // Saved PNGs resolve via the NAI `Source` hash; in-memory history items have no
    // Source, so fall back to the `model` field (that was the bug — vibe hidden on
    // freshly generated results even though the reference images are present).
    const sourceModel = modelFromSource(source) || naiModelCode(data);
    if (!sourceModel) return null;

    const strengths = alignNumberList(
      normalizeNumberList(findValue(data, ['reference_strength_multiple'])),
      referenceImages.length,
      0.6
    );
    const informationExtracted = normalizeNumberList(
      findValue(data, ['reference_information_extracted_multiple'])
    );
    const normalizeValue = findValue(data, ['normalize_reference_strength_multiple']);

    return {
      source,
      source_model: sourceModel,
      reference_image_multiple: referenceImages,
      reference_strength_multiple: strengths,
      reference_information_extracted_multiple: informationExtracted,
      normalize_reference_strength_multiple: isPresent(normalizeValue) ? normalizeBoolean(normalizeValue) : false,
    };
  }

  function formatParamValue(value) {
    if (typeof value === 'boolean') return value ? 'true' : 'false';
    if (Array.isArray(value)) return value.map(item => safeText(item)).join(', ');
    return safeText(value);
  }

  function buildParams(data, vibeTransfer = null) {
    const rescaleKey = metadataRescaleKey(data);
    const {width, height} = getDimensions(data);
    const resolution = width && height ? `${width} x ${height}` : findValue(data, ['resolution']);
    const fields = [
      {key: 'resolution', label: 'Resolution', value: resolution},
      {key: 'steps', label: 'Steps', value: findValue(data, ['steps'])},
      {key: 'cfg_scale', label: 'CFG Scale', value: findValue(data, ['cfg_scale', 'scale', 'cfg'])},
      {key: 'uncond_scale', label: 'UC Strength', value: findValue(data, ['uncond_scale', 'uc_strength'])},
      {key: rescaleKey, label: 'CFG Rescale',
        value: metadataRescaleValue(data, rescaleKey, findValue(data, [rescaleKey]))},
      {key: 'seed', label: 'Seed', value: findValue(data, ['seed'])},
      {key: 'sampler', label: 'Sampler', value: findValue(data, ['sampler', 'sampler_name'])},
      {key: 'scheduler', label: 'Scheduler', value: findValue(data, ['noise_schedule', 'scheduler'])},
      {key: 'sm', label: 'SMEA', value: findValue(data, ['sm'])},
      {key: 'sm_dyn', label: 'SMEA+DYN', value: findValue(data, ['sm_dyn'])},
      {key: 'VAR+', label: 'VAR+', value: findValue(data, ['VAR+', 'skip_cfg_above_sigma'])},
      {key: 'model', label: 'Model', value: findValue(data, ['model', 'Model', 'model_name', 'checkpoint'])},
      {key: 'Software', label: 'Software', value: findValue(data, ['Software', 'software'])},
      {key: 'Source', label: 'Source', value: findValue(data, ['Source', 'source'])},
      {key: 'Title', label: 'Title', value: findValue(data, ['Title', 'title'])},
      {key: 'Description', label: 'Description', value: findValue(data, ['Description', 'description'])},
      {
        key: 'vibe_transfer',
        label: 'Vibe Transfer',
        value: vibeTransfer
          ? `${vibeTransfer.reference_image_multiple.length} (${vibeTransfer.source_model})`
          : '',
      },
    ];
    const rows = fields.filter(field => isPresent(field.value));
    const canonical = {};
    rows.forEach(field => {
      canonical[field.key] = field.value;
    });
    return {rows, canonical};
  }

  function renderEmpty(message) {
    releaseOwnedImage();
    currentActionPayload = null;
    if (titleEl) titleEl.textContent = 'Metadata Viewer';
    if (previewEl) {
      previewEl.removeAttribute('src');
      previewEl.classList.remove('show');
    }
    if (previewEmptyEl) previewEmptyEl.textContent = 'No image selected';
    if (imageInfoEl) imageInfoEl.textContent = '';
    if (modelInfoEl) modelInfoEl.textContent = '';
    if (promptEl) promptEl.innerHTML = `<span class="metadata-empty">${escHtml(message)}</span>`;
    if (negativeEl) negativeEl.innerHTML = '';
    if (charactersTitleEl) charactersTitleEl.style.display = 'none';
    if (charactersEl) {
      charactersEl.style.display = 'none';
      charactersEl.innerHTML = '';
    }
    if (charRefTitleEl) charRefTitleEl.style.display = 'none';
    if (charRefEl) {
      charRefEl.style.display = 'none';
      charRefEl.innerHTML = '';
    }
    if (paramsEl) paramsEl.innerHTML = '';
    if (rawEl) rawEl.textContent = '';
    updateActionButtons();
  }

  function imageUrlForSource(source) {
    if (source.kind === 'current') {
      return getCurrentImageUrl() || source.imageUrl || '/api/latest-image';
    }
    if (source.imageUrl) return source.imageUrl;
    if (source.kind === 'saved' && source.path) return '/api/viewer/image/' + encodeURI(source.path);
    if ((source.kind === 'input' || source.kind === 'payload')
        && source.blob
        && typeof URL !== 'undefined'
        && typeof URL.createObjectURL === 'function') {
      const url = URL.createObjectURL(source.blob);
      source.imageUrl = url;
      const previousCleanup = source.revokeImageUrl;
      source.revokeImageUrl = () => {
        try { URL.revokeObjectURL(url); } catch (_) { /* noop */ }
        if (typeof previousCleanup === 'function') {
          try { previousCleanup(); } catch (_) { /* noop */ }
        }
      };
      return url;
    }
    return '';
  }

  function renderPreview(data, source) {
    const imageUrl = imageUrlForSource(source);
    const nextImageCleanup = source.revokeImageUrl || null;
    if (activeImageCleanup && activeImageCleanup !== nextImageCleanup) releaseOwnedImage();
    if (previewEl && imageUrl) {
      previewEl.src = imageUrl;
      previewEl.classList.add('show');
      activeImageCleanup = nextImageCleanup;
    } else if (previewEl) {
      previewEl.removeAttribute('src');
      previewEl.classList.remove('show');
      if (nextImageCleanup) releaseOwnedImage();
    }
    if (previewEmptyEl) previewEmptyEl.textContent = imageUrl ? '' : 'No image selected';

    const {width, height} = getDimensions(data);
    if (imageInfoEl) {
      if (width && height) {
        const ratio = Number(height) ? (Number(width) / Number(height)).toFixed(2) : '';
        imageInfoEl.textContent = `크기: ${width} x ${height}${ratio ? ` | 비율: ${ratio}` : ''}`;
      } else {
        imageInfoEl.textContent = '';
      }
    }

    if (modelInfoEl) {
      const modelInfo = getModelInfo(data);
      modelInfoEl.textContent = modelInfo ? `🤖 모델: ${modelInfo}` : '';
    }
    return imageUrl;
  }

  function renderPromptBlock(el, value, emptyText) {
    if (!el) return;
    const text = safeText(value);
    el.innerHTML = text
      ? escHtml(text)
      : `<span class="metadata-empty">${escHtml(emptyText)}</span>`;
  }

  function renderCharacters(data) {
    const text = formatCharacterPrompts(data);
    const hasCharacters = Boolean(text);
    if (charactersTitleEl) charactersTitleEl.style.display = hasCharacters ? '' : 'none';
    if (charactersEl) {
      charactersEl.style.display = hasCharacters ? '' : 'none';
      charactersEl.textContent = text;
    }
    return getCharacters(data);
  }

  // NAI v4 Character Reference (director_reference_*) — like vibe transfer, the data
  // is stored in generation_params but had no render path, so it never showed.
  function formatCharacterReference(data) {
    const images = normalizeArray(tryParseJson(findValue(data, ['director_reference_images'])));
    if (!images.length) return '';
    const descriptions = normalizeArray(tryParseJson(findValue(data, ['director_reference_descriptions'])));
    const strengths = normalizeNumberList(findValue(data, ['director_reference_strength_values']));
    return images.map((_, index) => {
      const desc = descriptions[index];
      let type = '';
      if (isObject(desc)) type = desc?.caption?.base_caption || '';
      else if (typeof desc === 'string') type = desc;
      const parts = [`Ref ${index + 1}`];
      if (isPresent(type)) parts.push(safeText(type));
      if (Number.isFinite(strengths[index])) parts.push(`strength ${strengths[index]}`);
      return parts.join(' · ');
    }).join('\n');
  }

  function renderCharacterReference(data) {
    const text = formatCharacterReference(data);
    const has = Boolean(text);
    if (charRefTitleEl) charRefTitleEl.style.display = has ? '' : 'none';
    if (charRefEl) {
      charRefEl.style.display = has ? '' : 'none';
      charRefEl.textContent = text;
    }
  }

  function renderParams(paramRows) {
    if (!paramsEl) return;
    if (!paramRows.length) {
      paramsEl.innerHTML = '<span class="metadata-empty">No generation parameters</span>';
      return;
    }
    paramsEl.innerHTML = paramRows.map(field => {
      const valueText = formatParamValue(field.value);
      const classes = ['metadata-param-value'];
      if (typeof field.value === 'boolean') classes.push('boolean');
      if (valueText.length > 80 || valueText.includes('\n')) classes.push('long');
      return `
        <div class="metadata-param-key">${escHtml(field.label)}</div>
        <div class="${classes.join(' ')}">${escHtml(valueText)}</div>
      `;
    }).join('');
  }

  function renderRaw(data) {
    if (!rawEl) return;
    const raw = getRaw(data);
    const hasRaw = raw && (typeof raw !== 'object' || Object.keys(raw).length > 0);
    rawEl.textContent = hasRaw
      ? (typeof raw === 'string' ? raw : JSON.stringify(raw, null, 2))
      : 'No raw metadata';
  }

  // 불러오기 단추(프롬프트 · 설정 · 캐릭터 · Vibe)를 막을 까닭. img2img 보내기는 그림만 쓰므로 막지 않는다.
  function gateReason(payload = currentActionPayload) {
    if (!payload || typeof getGenerationMode !== 'function') return '';
    return loadBlockReason(payload.generationMode, getGenerationMode());
  }

  // 화면을 그리지 않고 불러오기 묶음만 만든다 - 우클릭 '불러오기' 도 이 단추들과 같은 값을 쓴다.
  function buildActionPayload(data, source = {}, extra = {}) {
    const payload = data && typeof data === 'object' ? data : {};
    const vibeTransfer = getVibeTransferData(payload);
    return {
      data: payload,
      source,
      label: extra.label ?? (payload.label || source.label || source.path || 'Input Image'),
      blob: source.blob || null,
      imageUrl: extra.imageUrl ?? (source.imageUrl || ''),
      prompt: getPrompt(payload),
      negative: getNegative(payload),
      params: buildParams(payload, vibeTransfer).canonical,
      characters: getCharacters(payload),
      charactersUc: getCharacterNegatives(payload),
      vibeTransfer,
      generationMode: imageGenerationMode(payload),
    };
  }

  // 상태 줄: 불러오기가 막혔으면 그 까닭을 짧게 보인다(단추는 꺼져 있다). 긴 까닭은 상태 줄 툴팁에.
  function paintStatus() {
    const data = currentActionPayload?.data;
    if (!data) return;
    const short = typeof getGenerationMode === 'function'
      ? shortBlockReason(currentActionPayload.generationMode, getGenerationMode())
      : '';
    if (statusEl) statusEl.title = short ? gateReason() : '';
    if (short) {
      setStatus(short, 'error');
      return;
    }
    setStatus(data.has_metadata === false ? 'No metadata' : 'Loaded', data.has_metadata === false ? 'muted' : 'ok');
  }

  // 모드가 바뀌었다 - 단추와 상태 줄을 다시 본다(불러오는 중이면 끝날 때 render 가 본다).
  function refreshGate() {
    updateActionButtons();
    if (!loading) paintStatus();
  }

  function updateActionButtons() {
    const hasPayload = Boolean(currentActionPayload);
    const blocked = Boolean(gateReason());
    const hasPrompt = hasPayload && (currentActionPayload.prompt || currentActionPayload.negative);
    const hasParams = hasPayload && Object.keys(currentActionPayload.params || {}).length > 0;
    const hasCharacters = hasPayload && (currentActionPayload.characters || []).length > 0;
    const hasVibeTransfer = hasPayload && Boolean(currentActionPayload.vibeTransfer);
    const hasImageActionSource = hasPayload && (currentActionPayload.blob || currentActionPayload.imageUrl);
    const desktopImg2ImgAvailable = typeof canUseDesktopImg2Img === 'function' && canUseDesktopImg2Img();
    if (applyCharacterSettingsBtn) applyCharacterSettingsBtn.style.display = hasCharacters ? '' : 'none';
    // 캐릭터만 얹는 버튼도 캐릭터가 있을 때만 자리를 차지한다.
    if (applyCharactersBtn) applyCharactersBtn.style.display = hasCharacters ? '' : 'none';
    if (sendImg2ImgBtn) sendImg2ImgBtn.style.display = desktopImg2ImgAvailable ? '' : 'none';
    if (restoreVibeBtn) {
      restoreVibeBtn.style.display = hasVibeTransfer ? '' : 'none';
      restoreVibeBtn.textContent = hasVibeTransfer
        ? `📦 Vibe Transfer 복원 (${currentActionPayload.vibeTransfer.source_model})`
        : '📦 Vibe Transfer 복원';
    }
    [
      [applyPromptBtn, typeof onApplyPrompt === 'function' && hasPrompt && !blocked],
      [applySettingsBtn, typeof onApplySettings === 'function' && hasParams && !blocked],
      [applyCharacterSettingsBtn, typeof onApplyCharacterSettings === 'function' && hasParams && hasCharacters && !blocked],
      // ⚠️ 설정값(hasParams)을 요구하지 않는다 - 캐릭터만 있는 메타데이터에서도 써야 한다.
      [applyCharactersBtn, typeof onApplyCharacters === 'function' && hasCharacters && !blocked],
      [restoreVibeBtn, typeof onRestoreVibeTransfer === 'function' && hasVibeTransfer && !blocked],
      [sendImg2ImgBtn, desktopImg2ImgAvailable && typeof onSendImg2Img === 'function' && hasImageActionSource],
    ].forEach(([button, enabled]) => {
      if (!button) return;
      button.disabled = !enabled;
      // ⚠️ 예전에는 꺼진 버튼에 `Not connected yet` 을 달았다. 뜻이 없는 자리표시였고
      //    (연결과 아무 상관이 없다 - 이 이미지에 그 정보가 없다는 뜻이었다),
      //    툴팁 상자가 버튼을 통째로 덮어 무엇을 누르는지 가렸다(사용자 제보).
      //    꺼진 버튼은 이미 꺼져 보인다 - 말을 더 얹지 않는다.
      button.title = '';
    });
  }

  function render(data, source = currentSource) {
    const payload = data && typeof data === 'object' ? data : {};
    const label = payload.label || source.label || source.path || 'Input Image';
    const prompt = getPrompt(payload);
    const negative = getNegative(payload);
    renderCharacters(payload);
    renderCharacterReference(payload);
    const vibeTransfer = getVibeTransferData(payload);
    const {rows} = buildParams(payload, vibeTransfer);
    if (titleEl) titleEl.textContent = label;
    const imageUrl = renderPreview(payload, source);
    renderPromptBlock(promptEl, prompt, 'No prompt metadata');
    renderPromptBlock(negativeEl, negative, 'No negative metadata');
    renderParams(rows);
    renderRaw(payload);
    currentActionPayload = buildActionPayload(payload, source, {label, imageUrl});
    updateActionButtons();
    paintStatus();
  }

  function buildRequest(source) {
    if (source.kind === 'payload' && source.payload) {
      return {
        payload: source.payload,
      };
    }
    if (source.kind === 'saved' && source.path) {
      return {
        url: '/api/viewer/meta/' + encodeURI(source.path) + '?full=1',
        init: {},
      };
    }
    if (source.kind === 'current') {
      return {
        url: '/api/result/metadata',
        init: {},
      };
    }
    // 메타 주소를 그대로 받는 자리(History 창의 전체 범위 그림 = /api/output-index/metadata?row=).
    if (source.kind === 'url' && source.url) {
      return {
        url: source.url,
        init: {},
      };
    }
    if (source.kind === 'input' && source.blob) {
      const label = encodeURIComponent(source.label || 'Input Image');
      return {
        url: '/api/metadata/extract?label=' + label,
        init: {
          method: 'POST',
          headers: {'Content-Type': source.blob.type || 'application/octet-stream'},
          body: source.blob,
        },
      };
    }
    return null;
  }

  function unavailableMessage(source) {
    if (source.kind === 'saved' || source.kind === 'url') return 'Metadata unavailable';
    if (source.kind === 'input') return 'Input image metadata unavailable';
    return 'No image selected';
  }

  async function loadSource(source = currentSource, options = {}) {
    const requestId = ++requestSerial;
    const nextSource = source || EMPTY_SOURCE;
    loading = true;
    currentSource = nextSource;
    if (refreshBtn) refreshBtn.disabled = true;
    if (!options.silent) setStatus('Loading...', 'busy');

    try {
      const request = buildRequest(nextSource);
      if (!request) {
        renderEmpty(unavailableMessage(nextSource));
        setStatus('Idle', 'muted');
        return;
      }
      if (request.payload) {
        if (requestId !== requestSerial) return;
        render(request.payload, nextSource);
        return;
      }
      const response = await fetch(request.url, request.init);
      if (!response.ok) {
        const error = new Error(`HTTP ${response.status}`);
        error.status = response.status;
        throw error;
      }
      const data = await response.json();
      if (requestId !== requestSerial) return;
      if (nextSource.kind === 'saved' && nextSource.path && data && typeof data === 'object') {
        data.label = nextSource.path;
        data.source = 'saved';
      } else if (nextSource.kind === 'input' && data && typeof data === 'object') {
        data.label = nextSource.label || data.label || 'Input Image';
        data.source = 'input';
      } else if (nextSource.kind === 'url' && data && typeof data === 'object') {
        data.label = nextSource.label || data.label || 'Image';
      }
      render(data, nextSource);
    } catch (error) {
      if (requestId !== requestSerial) return;
      renderEmpty(unavailableMessage(nextSource));
      setStatus('Unavailable', 'error');
      if (!options.silent && showToast) showToast('Failed to load metadata', 'error');
    } finally {
      if (requestId === requestSerial) {
        loading = false;
        if (refreshBtn) refreshBtn.disabled = false;
      }
    }
  }

  function loadCurrent(options = {}) {
    return loadSource({kind: 'current', path: ''}, options);
  }

  function loadSaved(path, options = {}) {
    if (!path) return loadSource(EMPTY_SOURCE, options);
    return loadSource({kind: 'saved', path}, options);
  }

  function loadUrl(url, label = '', options = {}) {
    if (!url) return loadSource(EMPTY_SOURCE, options);
    return loadSource({kind: 'url', path: '', url, label, imageUrl: options.imageUrl || ''}, options);
  }

  function loadImageBlob(blob, label = 'Input Image', options = {}) {
    if (!blob) return Promise.resolve();
    return loadSource({
      kind: 'input',
      path: '',
      label,
      blob,
      imageUrl: options.imageUrl || '',
      revokeImageUrl: options.revokeImageUrl || null,
    }, options);
  }

  function displayPayload(data, options = {}) {
    if (!data) return Promise.resolve(false);
    const payload = {...data};
    if (options.label) payload.label = options.label;
    loadSource({
      kind: 'payload',
      path: '',
      label: payload.label || 'Input Image',
      payload,
      blob: options.blob || null,
      imageUrl: options.imageUrl || '',
      revokeImageUrl: options.revokeImageUrl || null,
    }, {silent: true});
    return Promise.resolve(true);
  }

  function refresh() {
    return loadSource(currentSource || EMPTY_SOURCE, {silent: false});
  }

  function getCurrentSource() {
    const source = currentSource || EMPTY_SOURCE;
    return {...source, blob: null, payload: null, revokeImageUrl: null};
  }

  function switchDetailTab(tabName) {
    document.querySelectorAll('[data-metadata-detail-tab]').forEach(button => {
      button.classList.toggle('active', button.dataset.metadataDetailTab === tabName);
    });
    document.querySelectorAll('[data-metadata-detail-pane]').forEach(pane => {
      pane.classList.toggle('active', pane.dataset.metadataDetailPane === tabName);
    });
  }

  function bindDetailTabs() {
    document.querySelectorAll('[data-metadata-detail-tab]').forEach(button => {
      button.addEventListener('click', () => switchDetailTab(button.dataset.metadataDetailTab || 'params'));
    });
  }

  function bindAction(button, handler, {gated = false} = {}) {
    if (!button) return;
    button.addEventListener('click', () => {
      if (button.disabled || !currentActionPayload || typeof handler !== 'function') return;
      // 단추를 그린 뒤 모드가 바뀌었을 수 있다 - 누를 때 한 번 더 본다.
      const reason = gated ? gateReason() : '';
      if (reason) {
        if (showToast) showToast(reason, 'error');
        refreshGate();
        return;
      }
      handler(currentActionPayload);
    });
  }

  bindDetailTabs();
  bindAction(applyPromptBtn, onApplyPrompt, {gated: true});
  bindAction(applySettingsBtn, onApplySettings, {gated: true});
  bindAction(applyCharacterSettingsBtn, onApplyCharacterSettings, {gated: true});
  bindAction(applyCharactersBtn, onApplyCharacters, {gated: true});
  bindAction(restoreVibeBtn, onRestoreVibeTransfer, {gated: true});
  bindAction(sendImg2ImgBtn, onSendImg2Img);
  renderEmpty('No image selected');
  setStatus('Idle', 'muted');

  return {
    loadCurrent,
    loadSaved,
    loadUrl,
    loadImageBlob,
    actionPayloadFor: (data, source = {}) => buildActionPayload(data, source),
    refreshGate,
    displayPayload,
    refresh,
    getCurrentSource,
  };
}
