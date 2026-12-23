// [어시스턴트 도구] > [LoRA 학습]. 그림과 캡션을 준비해 학습 서버(lora_training/trainer.py)로 보낸다.
// 진행 화면은 학습 서버가 직접 띄우는 별도 페이지다 - 이 창을 닫거나 NAIA 를 꺼도 학습은 이어진다.
// 캡션만 쓸 때(복사 · TXT · ZIP)는 연결이 필요 없다.
import {createDraggablePanel} from './draggablePanel.mjs?v=20260926-childalign';

const API = '/api/lora-train/';
const TYPES = {png: 'image/png', jpg: 'image/jpeg', jpeg: 'image/jpeg', webp: 'image/webp'};
const MAX_ROWS = 500, MAX_IMAGE = 32 * 1024 * 1024;
// 학습 설정. 기본값은 학습기(trainer.py)의 DEFAULTS 와 같다. 프리셋은 반복만 다르다 - 그림이 적을수록 더 되풀이한다
const DEFAULTS = {epochs: 12, repeats: 5, batch: 2, learning_rate: 5e-5, dim: 16, alpha: 8, save_every: 1, seed: 42, memory: 'auto'};
const ADVANCED = ['dim', 'alpha', 'save_every', 'seed', 'memory'];
const PRESETS = {few: {label: '소량', until: 15, repeats: 8}, normal: {label: '보통', until: 60, repeats: 5}, many: {label: '대량', until: Infinity, repeats: 3}};
const CHIPS = 40;                                         // 겹치는 태그를 한 번에 보여 주는 수
const PERSON = /^(\d\+?(boy|girl|other)s?|solo)$/;         // [모든 그림에 있는 태그 빼기] 가 건드리지 않는 것
const NAME = /^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$/;
const STYLE = `
.dragpanel.ltr-win {max-width:calc(100vw - 16px);max-height:calc(100vh - 16px)}
.ltr-win .dragpanel-body {padding:12px 14px;gap:10px;font-size:12px;color:var(--text-primary);overflow:auto}
.ltr-win .dragpanel-body > * {flex-shrink:0}
.ltr-win .dragpanel-body [hidden] {display:none!important}
.ltr-win .tagsearch-act {font:inherit;height:29px;padding:0 10px;white-space:nowrap}
.ltr-win .tagsearch-act:disabled {opacity:.45;cursor:default}
.ltr-win .tagsearch-act.is-main {font-weight:650;border-color:var(--accent-blue,#819dff)}
.ltr-win .tagsearch-input {box-sizing:border-box;font:inherit;padding:6px 8px;height:29px;min-width:0}
.ltr-win .ltr-row {display:flex;flex-wrap:wrap;gap:6px;align-items:center}
.ltr-win .ltr-grow {flex:1}
.ltr-win .ltr-note {color:var(--text-muted);line-height:1.5;overflow-wrap:anywhere}
.ltr-win [data-error] {color:#ffb5a9}
.ltr-win .ltr-cards {display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:10px}
.ltr-win .ltr-card {display:flex;flex-direction:column;gap:8px;padding:12px;border:1px solid var(--border-dim);border-radius:8px}
.ltr-win .ltr-card strong {font-size:13px}
.ltr-win .ltr-say {padding:8px 10px;border-radius:6px;background:var(--bg-panel,#202432);line-height:1.5;overflow-wrap:anywhere;user-select:text}
.ltr-win .ltr-strip {padding:8px 10px;border:1px solid var(--border-dim);border-radius:8px}
.ltr-win .ltr-dot {width:8px;height:8px;border-radius:50%;background:var(--text-muted)}
.ltr-win .ltr-dot.is-on {background:var(--success,#5cb87a)}
.ltr-win .dragpanel-body > .ltr-pics {flex:1 1 180px;min-height:150px;overflow:auto;display:grid;align-content:start;grid-auto-rows:max-content;
  grid-template-columns:repeat(auto-fill,minmax(150px,1fr));gap:8px;padding:8px;border:1px dashed var(--border-dim);border-radius:8px}
.ltr-win .dragpanel-body > .ltr-pics:has(.ltr-pic) {min-height:270px}
.ltr-win .ltr-pics.is-over {background:rgba(96,120,255,.2)}
.ltr-win .ltr-empty {grid-column:1/-1;align-self:center;text-align:center;padding:36px 8px;background:none;border:0;font:inherit;color:var(--text-muted);cursor:pointer;line-height:1.7}
.ltr-win .ltr-pic {position:relative;display:flex;flex-direction:column;border:1px solid var(--border-dim);border-radius:6px;overflow:hidden;
  content-visibility:auto;contain-intrinsic-size:150px 232px}
.ltr-win .ltr-pic.is-bad {border-color:#d9705f}
.ltr-win .ltr-pic img,.ltr-win .ltr-pic .ltr-none {display:block;width:100%;height:130px;object-fit:cover;background:var(--bg-panel,#202432)}
.ltr-win .ltr-pic .ltr-none {display:flex;align-items:center;justify-content:center;color:var(--text-muted)}
.ltr-win .ltr-pic textarea {height:72px;border:0;border-radius:0;resize:none;font-size:11px;line-height:1.45}
.ltr-win .ltr-pic .ltr-row {padding:3px 6px;font-size:11px;flex-wrap:nowrap}
.ltr-win .ltr-pic .ltr-row span {flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.ltr-win .ltr-mini {border:0;background:transparent;color:var(--text-muted);font:inherit;font-size:11px;cursor:pointer;padding:2px 4px}
.ltr-win .ltr-mini:hover {color:var(--text-primary)}
.ltr-win .ltr-form {display:grid;grid-template-columns:repeat(auto-fit,minmax(120px,1fr));gap:8px}
.ltr-win .ltr-form label,.ltr-win .ltr-card label,.ltr-win .ltr-wide {display:flex;flex-direction:column;gap:3px;color:var(--text-muted)}
.ltr-win label.ltr-check {display:flex;flex-direction:row;align-items:center;gap:6px;color:var(--text-primary)}
.ltr-win .ltr-form select.tagsearch-input {padding:0 6px}
.ltr-win .tagsearch-act[aria-pressed=true] {border-color:var(--accent-blue,#819dff);background:rgba(96,120,255,.2)}
.ltr-win .ltr-form :disabled {opacity:.5}
.ltr-win .ltr-form .is-edited {outline:1px solid var(--accent-blue,#819dff)}
.ltr-win .ltr-tags details .ltr-form {margin-top:8px}
.ltr-win summary {cursor:pointer;color:var(--text-muted)}
.ltr-win details textarea.tagsearch-input {width:100%;height:64px;resize:none;margin:6px 0}
.ltr-win .ltr-tags {display:flex;flex-direction:column;gap:8px;padding:10px 12px;border:1px solid var(--border-dim);border-radius:8px}
.ltr-win .ltr-chips {display:flex;flex-wrap:wrap;gap:5px;max-height:88px;overflow:auto}
.ltr-win .ltr-chip {font:inherit;font-size:12px;padding:3px 8px;border:1px solid var(--border-dim);border-radius:6px;background:var(--bg-panel,#202432);color:var(--text-primary);cursor:pointer}
.ltr-win .ltr-chip:hover {border-color:var(--accent-blue,#819dff)}
.ltr-win .ltr-chip small {margin-left:6px;color:var(--text-muted);font-size:11px}
.ltr-win .ltr-chip.is-cut {color:#ffb5a9;border-color:#7a4a48}
.ltr-win .ltr-chip.is-cut span {text-decoration:line-through}
.ltr-win .ltr-chip.is-keep {color:#8fdcaa;border-color:#3f7a58}
.ltr-win .ltr-common {color:var(--accent-blue,#819dff);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.ltr-win .ltr-bar {flex-basis:100%;height:6px;border-radius:3px;background:var(--bg-panel,#202432);overflow:hidden}
.ltr-win .ltr-bar div {height:100%;width:0;background:var(--accent-blue,#819dff)}
.ltr-send {position:absolute;right:12px;bottom:calc(12px + var(--inpaint-dock-lift,0px));z-index:6;height:34px;padding:0 14px;border-radius:6px;
  border:1px solid var(--accent-blue,#819dff);background:rgba(12,12,20,.82);color:var(--text-primary);font:inherit;font-size:13px;font-weight:650;white-space:nowrap;cursor:pointer}
.ltr-send:hover {background:rgba(60,70,130,.92)}
.ltr-send:disabled {opacity:.5;cursor:default}
.ltr-send[hidden],.viewer:not(:has(> img.show)) > .ltr-send {display:none}
@media (max-width:767px) {.ltr-send {right:52px}}
`;

export function createLoraTrainPanel({document, window: win, showToast = () => {}, onStateChange = () => {}, openUrl = () => false,
  pickHistory = null, viewer = null, shownPicture = () => null, createPanel = options => createDraggablePanel({document, window: win, ...options})}) {
  const style = document.createElement('style');
  style.textContent = STYLE;
  document.head.appendChild(style);

  let rows = [], seq = 0, captioning = null, sending = null, busy = false, link = null, view = 'connect', job = null, timer = 0;
  const shell = createPanel({
    title: '[T] LoRA 학습', variant: 'ltr-win', storageKey: 'lora-train',
    width: Math.min(760, win.innerWidth - 16), minWidth: 320, maxWidth: 1400,
    height: Math.min(680, win.innerHeight - 36), minHeight: 340, resizable: true,
    onClose() { win.removeEventListener('resize', shell.bringIntoView); win.clearTimeout(timer); sendShown.hidden = true; onStateChange(); },
  });
  // 이 창이 떠 있는 동안 결과 화면 오른쪽 아래에 뜬다(사용자 지정 2026-12-23) - 지금 보이는 그림을 학습 그림에 넣는다
  const sendShown = document.createElement('button');
  sendShown.type = 'button'; sendShown.className = 'ltr-send'; sendShown.hidden = true;
  sendShown.textContent = '트레이너로 보내기';
  sendShown.title = '지금 보이는 그림을 LoRA 학습 창에 넣습니다';
  sendShown.onclick = async () => {
    const shown = shownPicture();
    if (!shown) { showToast('그림이 완성된 뒤에 보내 주세요.', 'error'); return; }
    sendShown.disabled = true;
    try { await addFromHistory([shown]); } finally { sendShown.disabled = false; }
  };
  viewer?.append(sendShown);
  shell.body.innerHTML = `
    <div class="ltr-row ltr-strip"><label class="ltr-check"><input type="checkbox" data-autotag disabled>자동 태깅 활성화</label>
      <span class="ltr-note">켜 두면 그림을 저장할 때 같은 이름의 캡션 파일(TXT)을 함께 저장합니다.</span></div>
    <div class="ltr-cards" data-connect>
      <div class="ltr-card"><strong>에이전트에게 맡기기</strong>
        <div class="ltr-note">Claude Code나 Codex처럼 파일을 다루는 에이전트에게 아래 문장을 보내면, 설치하고 연결까지 해 줍니다.</div>
        <div class="ltr-row"><label class="ltr-check"><input type="radio" name="ltr-where" value="here" checked>이 PC에서 학습</label>
          <label class="ltr-check"><input type="radio" name="ltr-where" value="ssh">원격 서버에서 학습</label></div>
        <div class="ltr-say" data-say></div>
        <div class="ltr-row"><button type="button" class="tagsearch-act is-main" data-copysay>문장 복사</button>
          <button type="button" class="tagsearch-act" data-again>설치가 끝났습니다</button></div></div>
      <div class="ltr-card"><strong>직접 연결하기</strong>
        <div class="ltr-note">직접 설치했거나 이미 설치된 서버가 있을 때 씁니다. SSH 주소를 적으면 연결 키는 알아서 받아 옵니다.</div>
        <div class="ltr-row"><button type="button" class="tagsearch-act" data-manual>설치 안내 열기</button>
          <button type="button" class="tagsearch-act" data-local hidden>이 PC에 연결</button></div>
        <label>주소<input class="tagsearch-input" data-address spellcheck="false" autocomplete="off" placeholder="user@server 또는 http://주소:7299"></label>
        <label data-keybox hidden>연결 키<input class="tagsearch-input" data-key type="password" autocomplete="off"></label>
        <div class="ltr-row"><button type="button" class="tagsearch-act" data-link>연결</button></div></div>
      <div class="ltr-note" data-linkstatus role="status" style="grid-column:1/-1"></div>
      <div class="ltr-row" style="grid-column:1/-1"><button type="button" class="tagsearch-act" data-pictures>연결하지 않고 캡션만 만들기</button></div>
    </div>
    <div class="ltr-row ltr-strip" data-prep><span class="ltr-dot" data-dot></span><span data-where></span><span class="ltr-note" data-gpu></span>
      <span class="ltr-grow"></span><button type="button" class="tagsearch-act" data-monitor>진행 화면 열기</button>
      <button type="button" class="tagsearch-act" data-relink>연결 바꾸기</button></div>
    <div class="ltr-row ltr-strip" data-prep data-running hidden><span data-jobtext role="status"></span><span class="ltr-grow"></span><button type="button" class="tagsearch-act" data-result hidden></button><div class="ltr-bar" data-jobbar><div></div></div></div>
    <input type="file" accept=".png,.webp,.jpg,.jpeg,.txt" multiple data-files hidden>
    <div class="ltr-row" data-prep><button type="button" class="tagsearch-act" data-pick>그림 추가</button>
      <button type="button" class="tagsearch-act" data-history hidden>히스토리에서 고르기</button>
      <span class="ltr-note" data-count role="status"></span><span class="ltr-grow"></span>
      <button type="button" class="tagsearch-act" data-save>캡션 받기</button>
      <button type="button" class="tagsearch-act" data-clear>모두 빼기</button></div>
    <div class="ltr-tags" data-prep>
      <label class="ltr-wide">공통 프롬프트 (모든 캡션의 맨 앞에 붙습니다. 트리거 단어도 여기에 적습니다)<input class="tagsearch-input" data-common maxlength="2000" spellcheck="false" placeholder="없어도 됩니다"></label>
      <div class="ltr-row" data-keptbox><span>유지된 태그 중 겹치는 것</span><span class="ltr-note">누르면 모든 그림에서 뺍니다.</span><span class="ltr-grow"></span>
        <button type="button" class="ltr-mini" data-cutall>모든 그림에 있는 태그 빼기</button></div>
      <div class="ltr-chips" data-kept></div>
      <div class="ltr-row" data-removedbox><span>제거된 태그 중 겹치는 것</span><span class="ltr-note">누르면 그 태그가 있던 그림에 되살립니다.</span></div>
      <div class="ltr-chips" data-removed></div>
      <div class="ltr-row" data-pinbox><span class="ltr-note" data-pins role="status"></span><span class="ltr-grow"></span><button type="button" class="ltr-mini" data-unpin>핀 모두 풀기</button></div>
    </div>
    <div class="ltr-note" data-prep data-unknown hidden></div>
    <div class="ltr-pics" data-prep data-pics></div>
    <details data-prep><summary>프롬프트를 붙여 넣어 캡션만 만들기</summary>
      <textarea class="tagsearch-input" data-input spellcheck="false" maxlength="65536" aria-label="긍정 프롬프트" placeholder="쉼표로 구분한 태그를 붙여 넣으세요."></textarea>
      <div class="ltr-row"><button type="button" class="tagsearch-act" data-refine>태그 정제</button>
        <button type="button" class="tagsearch-act" data-latest>최근 생성 결과</button></div></details>
    <label class="ltr-wide" data-prep data-form>LoRA 이름<input class="tagsearch-input" data-name maxlength="64" spellcheck="false" placeholder="my_style_v1"></label>
    <div class="ltr-tags" data-prep data-form>
      <div class="ltr-row"><span>학습 설정</span>
        <button type="button" class="tagsearch-act" data-few>소량 · 15장까지</button>
        <button type="button" class="tagsearch-act" data-normal>보통 · 16~60장</button>
        <button type="button" class="tagsearch-act" data-many>대량 · 61장부터</button>
        <span class="ltr-grow"></span><button type="button" class="tagsearch-act" data-reset title="모든 칸을 보통 프리셋의 값으로 되돌립니다">기본값으로</button></div>
      <div class="ltr-note" data-fit role="status"></div>
      <div class="ltr-form">
        <label title="모든 그림을 한 바퀴 도는 횟수입니다. 16부터는 과하게 배우기 쉽습니다">에폭<input class="tagsearch-input" data-epochs type="number" min="1" max="30" value="12"></label>
        <label title="한 에폭에 그림 한 장을 되풀이하는 횟수입니다">반복<input class="tagsearch-input" data-repeats type="number" min="1" max="20" value="5"></label>
        <label title="한 번에 함께 배우는 그림 수입니다. 올리면 스텝이 줄고 GPU 메모리를 더 씁니다">배치<input class="tagsearch-input" data-batch type="number" min="1" max="8" value="2"></label>
        <label title="한 스텝에 얼마나 크게 배우는지입니다. 0.000001 ~ 0.001">학습률<input class="tagsearch-input" data-learning_rate min="0.000001" max="0.001" value="5e-5" spellcheck="false" autocomplete="off"></label></div>
      <details><summary data-more>고급 설정</summary><div class="ltr-form">
        <label title="LoRA의 크기입니다. 올리면 더 많이 담지만 파일이 커집니다">랭크 (dim)<input class="tagsearch-input" data-dim type="number" min="1" max="128" value="16"></label>
        <label title="LoRA가 걸리는 세기를 정합니다. 보통 랭크의 절반이나 같은 값을 씁니다">알파<input class="tagsearch-input" data-alpha type="number" min="1" max="128" value="8"></label>
        <label title="몇 에폭마다 LoRA 파일을 남길지입니다. 마지막 에폭은 늘 남깁니다">저장 간격 (에폭)<input class="tagsearch-input" data-save_every type="number" min="1" max="30" value="1"></label>
        <label>시드<input class="tagsearch-input" data-seed type="number" min="0" max="4294967295" value="42"></label>
        <label title="빠름은 GPU 메모리가 약 23GB 비어 있어야 합니다">메모리<select class="tagsearch-input" data-memory data-native-select><option value="auto">자동</option><option value="save">절약</option><option value="fast">빠름</option></select></label></div></details>
    </div>
    <label class="ltr-wide" data-prep data-form>중간 그림 프롬프트<input class="tagsearch-input" data-sample maxlength="4000" spellcheck="false"></label>
    <div class="ltr-row" data-prep data-form><label class="ltr-check"><input type="checkbox" data-sampleon checked>에폭마다 그림을 1장씩 뽑습니다</label>
      <label class="ltr-check" data-openbox><input type="checkbox" data-openfolder checked>완성되면 결과 폴더를 엽니다</label>
      <span class="ltr-grow"></span><span class="ltr-note" data-steps></span>
      <button type="button" class="tagsearch-act is-main" data-start>학습 시작</button></div>
    <div class="ltr-note" data-prep data-status role="status"></div>`;

  const get = key => shell.body.querySelector('[data-' + key + ']');
  const pics = get('pics'), files = get('files');
  const linked = () => Boolean(link?.linked && link.status);
  const images = () => rows.filter(row => row.file);
  // ── 캡션 ── 그림마다 유지된 태그(tags) · 제거된 태그(removed) 를 두고, 핀(cut · keep)은 모든 그림에 똑같이 건다.
  // 사람이 직접 고친 캡션(typed)은 핀이 건드리지 않는다
  const cut = new Set(), keep = new Set();
  const low = tag => tag.toLowerCase();
  const split = text => [...new Map(text.split(',').map(tag => tag.trim()).filter(Boolean).map(tag => [low(tag), tag])).values()];
  function body(row) {
    if (row.typed != null) return row.typed.trim().split(/\s+/).join(' ');
    const kept = row.tags.filter(tag => !cut.has(low(tag))), have = new Set(row.tags.map(low));
    const back = row.removed.filter(tag => keep.has(low(tag)) && !have.has(low(tag)));
    return kept.length === row.tags.length && !back.length ? row.raw : [...kept, ...back].join(', ');
  }
  const common = () => get('common').value.trim().split(/\s+/).join(' ').replace(/^[,\s]+|[,\s]+$/g, '');
  const lacks = row => !row.wait && !body(row) && (!!row.error || !common());
  const stem = name => name.replace(/\.[^.]+$/, '');
  const finalCaption = row => [common(), body(row)].filter(Boolean).join(', ');

  function say(key, text, error = false) {
    get(key).textContent = text;
    get(key).toggleAttribute('data-error', error);
  }
  async function call(path, {method = 'GET', body, type, signal} = {}) {
    const response = await win.fetch(API + path, {method, signal, cache: 'no-store',
      headers: body === undefined ? {} : {'Content-Type': type || 'application/json'},
      body: body === undefined ? undefined : type ? body : JSON.stringify(body)});
    if (!response.ok) {
      const info = await response.json().catch(() => ({}));
      throw Object.assign(new Error(info.error || '요청 실패 (' + response.status + ')'), {code: info.code});
    }
    return response;
  }
  const ask = async (path, options) => (await call(path, options)).json();

  // ── 그리기 ──
  function refresh() {
    for (const node of shell.body.querySelectorAll('[data-prep]')) node.hidden = view !== 'pictures';
    get('connect').hidden = view !== 'connect';
    const on = linked();
    for (const node of shell.body.querySelectorAll('[data-form]')) node.hidden = view !== 'pictures' || !on;
    get('running').hidden = view !== 'pictures' || !job;
    get('dot').classList.toggle('is-on', on);
    const status = link?.status;
    get('where').textContent = on ? (link.kind === 'local' ? '이 PC' : link.host || link.url) : link?.linked ? '학습기에 연결하지 못했습니다.' : '연결된 학습기가 없습니다. 캡션은 만들 수 있습니다.';
    get('gpu').textContent = on && status.gpu ? status.gpu.name.replace('NVIDIA GeForce ', '') + ' · 빈 메모리 ' + (status.gpu.free_mb / 1024).toFixed(1) + 'GB' : '';
    get('monitor').hidden = !on;
    get('relink').textContent = link?.linked ? '연결 바꾸기' : '연결하기';
    get('local').hidden = !link?.local;
    get('result').hidden = !job || job.active || !job.files?.length || !on || job.link !== link.id;
    get('result').textContent = link?.kind === 'local' ? '결과 폴더 열기' : '이 PC로 받기';
    for (const key of ['link', 'again', 'local', 'relink']) get(key).disabled = busy || !!sending;

    const all = images(), wait = rows.filter(row => row.wait).length, bad = all.filter(lacks).length;
    const alone = rows.length - all.length;
    say('count', !rows.length ? '' : ['그림 ' + all.length + '장', alone && '캡션만 ' + alone + '개', wait && '캡션 만드는 중 ' + wait + '장', bad && '캡션이 없는 그림 ' + bad + '장'].filter(Boolean).join(' · '), bad > 0);
    get('save').disabled = !!sending || !!wait || !rows.some(row => finalCaption(row) && !lacks(row));
    get('clear').disabled = !!sending || !rows.length;
    get('pick').disabled = get('history').disabled = !!sending;
    get('refine').disabled = !get('input').value.trim();
    drawTags(all);
    drawSettings(all.length);
    const steps = Math.ceil(all.length * setting('repeats') / setting('batch')) * setting('epochs');
    get('steps').textContent = all.length ? '약 ' + steps.toLocaleString() + ' 스텝' : '';
    get('start').textContent = sending ? '보내기 중단' : '학습 시작';
    get('start').disabled = sending ? sending.starting : (!all.length || !!wait || bad > 0 || !!job?.active);
    get('sample').disabled = !get('sampleon').checked;
    get('sample').placeholder = '비워 두면 첫 그림의 캡션을 씁니다';
    const where = shell.body.querySelector('[name=ltr-where]:checked').value;
    say('say', (link?.guide || 'lora_training/GUIDE.txt') + ' 파일을 읽고, '
      + (where === 'here' ? '이 PC에 Anima LoRA 학습 환경을 설치해서 NAIA와 연결해 주세요.' : 'SSH로 접속하는 내 서버(user@server)에 Anima LoRA 학습 환경을 설치해서 이 PC의 NAIA와 연결해 주세요.'));
  }
  // ── 학습 설정 ──
  // 예전 학습기는 새 항목을 모르고 거절한다 - 그때는 보내지 않고, 칸도 그 학습기가 쓰는 기본값으로 둔다
  const knows = key => !linked() || Object.hasOwn(link.status.defaults || {}, key);
  function setting(key) {
    const node = get(key), text = String(node.value).trim(), value = Number(text);
    if (!knows(key)) return DEFAULTS[key];
    if (key === 'memory') return text || DEFAULTS.memory;
    if (!text || !Number.isFinite(value)) return DEFAULTS[key];
    return Math.min(Number(node.max), Math.max(Number(node.min), key === 'learning_rate' ? value : Math.round(value)));
  }
  const show = (key, value) => { get(key).value = key === 'learning_rate' ? value.toExponential() : value; };
  function preset(name) {
    for (const key in DEFAULTS) show(key, key === 'repeats' ? PRESETS[name].repeats : DEFAULTS[key]);
    refresh();
  }
  function drawSettings(count) {
    const names = Object.keys(PRESETS), is = (key, name) => setting(key) === (key === 'repeats' ? PRESETS[name].repeats : DEFAULTS[key]);
    const now = names.find(name => Object.keys(DEFAULTS).every(key => is(key, name)));
    const edited = Object.keys(DEFAULTS).filter(key => key === 'repeats' ? !names.some(name => is(key, name)) : !is(key, 'normal'));
    for (const name of names) get(name).setAttribute('aria-pressed', name === now);
    for (const key in DEFAULTS) {
      get(key).classList.toggle('is-edited', edited.includes(key));
      get(key).disabled = !knows(key);
      if (!knows(key)) show(key, DEFAULTS[key]);
    }
    const hidden = edited.filter(key => ADVANCED.includes(key)).length, fit = names.find(name => count <= PRESETS[name].until);
    get('more').textContent = '고급 설정' + (hidden ? ' · 바꾼 값 ' + hidden + '개' : '');
    get('openbox').hidden = link?.kind !== 'local' || !knows('batch');
    get('fit').textContent = [
      !count ? '그림을 넣으면 장수에 맞는 프리셋을 알려 드립니다.' : '그림이 ' + count + '장이면 ' + PRESETS[fit].label + ' 프리셋이 알맞습니다.',
      !now && '지금은 직접 고친 값입니다.',
      setting('batch') > 2 && '배치를 3 이상으로 하면 GPU 메모리를 더 씁니다. 모자라면 학습이 도중에 멈춥니다.',
      !knows('batch') && '연결된 학습기가 이전 판이라 배치와 학습률, 고급 설정은 기본값으로 학습합니다. ' + (link.kind === 'local' ? '학습 서버가 꺼진 뒤(쓰지 않으면 10분) 다시 연결하면 새 판으로 바뀝니다.' : '그 컴퓨터의 학습기를 새 판으로 다시 설치하면 조정할 수 있습니다.'),
      linked() && link.status.publishes === false && '이 학습기에는 ComfyUI의 LoRA 폴더가 지정되어 있지 않아 결과가 학습기 폴더에만 남습니다.',
    ].filter(Boolean).join(' ');
  }

  // ── 겹치는 태그 ──
  let more = {kept: false, removed: false};
  function drawTags(all) {
    const count = pick => {
      const found = new Map();
      for (const row of all) if (row.typed == null) for (const tag of new Set(row[pick])) {
        const key = low(tag);
        found.set(key, {tag, n: (found.get(key)?.n || 0) + 1});
      }
      return found;
    };
    const lists = [['kept', 'tags', cut, 'is-cut'], ['removed', 'removed', keep, 'is-keep']];
    for (const [box, pick, pins, on] of lists) {
      const found = count(pick), rest = [...found].filter(([key, {n}]) => n > 1 || pins.has(key)).sort((a, b) => b[1].n - a[1].n);
      // 지금 그림에 없는 핀도 보여 준다 - 나중에 넣는 그림에도 걸리므로 풀 수 있어야 한다
      for (const key of pins) if (!found.has(key)) rest.push([key, {tag: key, n: 0}]);
      const shown = more[box] ? rest : rest.filter(([key], index) => index < CHIPS || pins.has(key));
      const focused = get(box).contains(document.activeElement) ? document.activeElement.dataset.tag : null;
      get(box).replaceChildren(...shown.map(([key, {tag, n}]) => {
        const chip = document.createElement('button'), text = document.createElement('span'), number = document.createElement('small');
        chip.type = 'button'; chip.className = 'ltr-chip' + (pins.has(key) ? ' ' + on : ''); chip.dataset.tag = key;
        chip.setAttribute('aria-pressed', pins.has(key));
        text.textContent = tag; number.textContent = n + '/' + all.length;
        chip.append(text, number);
        chip.onclick = () => pin(key, pins);
        return chip;
      }));
      if (shown.length < rest.length) {
        const chip = document.createElement('button');
        chip.type = 'button'; chip.className = 'ltr-chip'; chip.textContent = (rest.length - shown.length) + '개 더 보기';
        chip.onclick = () => { more[box] = true; refresh(); };
        get(box).append(chip);
      }
      if (focused != null) [...get(box).children].find(chip => chip.dataset.tag === focused)?.focus();
      get(box).hidden = get(box + 'box').hidden = !rest.length;
    }
    get('cutall').hidden = !everywhere(all).length;
    get('pinbox').hidden = !cut.size && !keep.size;
    get('pins').textContent = '뺀 태그 ' + cut.size + '개, 되살린 태그 ' + keep.size + '개. 나중에 넣는 그림에도 똑같이 적용합니다.';
    const unknown = all.filter(row => row.basis === 'final' && row.typed == null).length;
    get('unknown').hidden = view !== 'pictures' || !unknown;
    get('unknown').textContent = '그림 ' + unknown + '장은 어디까지가 랜덤 프롬프트인지 기록이 없어 최종 프롬프트에서 읽었습니다. 프리셋이 붙인 태그가 남아 있으면 위에서 빼 주세요.';
  }
  function everywhere(all) {
    const auto = all.filter(row => row.typed == null);
    if (auto.length < 2 || auto.some(row => row.wait)) return [];      // 다 읽기 전에는 '모든 그림' 을 알 수 없다
    const [first, ...rest] = auto.map(row => new Set(split(body(row)).map(low)));
    return [...first].filter(key => !PERSON.test(key) && rest.every(tags => tags.has(key)));
  }
  function pin(key, pins) {
    if (sending) return;
    if (!pins.delete(key)) { pins.add(key); (pins === cut ? keep : cut).delete(key); }
    redraw();
  }
  function redraw() {
    for (const row of rows) drawCaption(row);
    refresh();
  }

  function drawRow(row) {
    const card = row.card = document.createElement('div');
    card.className = 'ltr-pic';
    let top;
    if (row.file) {
      top = document.createElement('img');
      top.loading = 'lazy'; top.alt = ''; top.src = row.url = win.URL.createObjectURL(row.file);
    } else {
      top = document.createElement('div');
      top.className = 'ltr-none'; top.textContent = '그림 없음';
    }
    row.text = document.createElement('textarea');
    row.text.className = 'tagsearch-input'; row.text.spellcheck = false;
    row.text.setAttribute('aria-label', row.name + ' 캡션');
    row.text.oninput = () => { row.typed = row.text.value; drawCaption(row, true); refresh(); };
    row.common = document.createElement('div');
    row.common.className = 'ltr-common';
    const foot = document.createElement('div');
    foot.className = 'ltr-row';
    const name = document.createElement('span');
    name.textContent = name.title = row.name;
    const button = (label, title, run) => {
      const node = document.createElement('button');
      node.type = 'button'; node.className = 'ltr-mini'; node.textContent = label; node.title = title; node.onclick = run;
      return node;
    };
    row.undo = button('되돌리기', '직접 고친 내용을 버리고 자동 캡션으로 돌아갑니다', () => { if (sending) return; row.typed = null; drawCaption(row); refresh(); });
    foot.append(name, row.undo, button('복사', '캡션을 복사합니다', () => copy(finalCaption(row), row.text)), button('빼기', '목록에서 뺍니다. 원본은 그대로입니다', () => remove(row)));
    card.append(top, row.common, row.text, foot);
    pics.appendChild(card);
    drawCaption(row);
  }
  function drawCaption(row, typed = false) {
    if (!typed) row.text.value = row.typed ?? body(row);
    row.text.disabled = row.wait || !!sending;
    row.common.textContent = row.common.title = common();
    row.common.hidden = !common();
    row.undo.hidden = row.typed == null;
    const bad = lacks(row);
    row.card.classList.toggle('is-bad', bad);
    row.text.placeholder = row.wait ? '캡션을 만드는 중입니다.' : (row.error || '캡션이 없습니다.') + ' 직접 적거나 빼 주세요.';
  }
  function drawEmpty() {
    pics.querySelector('.ltr-empty')?.remove();
    if (rows.length) return;
    const empty = document.createElement('button');
    empty.type = 'button'; empty.className = 'ltr-empty';
    empty.textContent = '그림을 여기에 놓거나 눌러서 고르세요.\nPNG · WebP · JPEG, 최대 500장입니다. 같은 이름의 TXT가 있으면 캡션으로 씁니다.';
    empty.style.whiteSpace = 'pre-line';
    empty.onclick = () => files.click();
    pics.appendChild(empty);
  }
  function remove(row) {
    if (sending) return;
    rows = rows.filter(item => item !== row);
    row.gone = true;
    row.card.remove();
    if (row.url) win.URL.revokeObjectURL(row.url);
    drawEmpty(); refresh();
  }
  async function copy(text, field) {
    try { await win.navigator.clipboard.writeText(text); showToast('복사했습니다.', 'success'); }
    catch { field?.select?.(); showToast('복사가 차단되었습니다. 글을 직접 선택해 복사해 주세요.', 'error'); }
  }

  // ── 그림과 캡션 ──
  function put(item) {
    const row = {id: ++seq, raw: '', tags: [], removed: [], typed: null, basis: '', error: '', wait: true, ...item};
    rows.push(row);
    pics.querySelector('.ltr-empty')?.remove();
    drawRow(row);
    return row;
  }
  /** 넣은 그림 수를 돌려준다. */
  async function add(items) {
    const ext = item => item.name.split('.').pop().toLowerCase();
    // TXT 를 먼저 다 읽는다 - 그림을 넣은 뒤에 읽으면 그 사이 고친 캡션이 지워지거나, 캡션 없이 학습이 시작될 수 있다
    const texts = [], broken = [], before = new Map(rows.map(row => [row, row.typed]));
    for (const item of items.filter(item => ext(item) === 'txt')) {
      try {
        if (item.file.size > 262144) throw new Error();
        texts.push({...item, text: new TextDecoder('utf-8', {fatal: true}).decode(await item.file.arrayBuffer())});
      } catch { broken.push(item.name); }
    }
    if (sending) { say('status', '그림을 보내는 중에는 넣을 수 없습니다.', true); return 0; }
    const skipped = items.filter(item => ext(item) !== 'txt' && !Object.hasOwn(TYPES, ext(item))).length;
    const have = new Set(rows.map(row => row.key).filter(Boolean));
    const fresh = items.filter(item => Object.hasOwn(TYPES, ext(item)) && !have.has(item.key));
    const room = MAX_ROWS - rows.length;
    const notes = [skipped && '읽을 수 없는 파일 ' + skipped + '개는 뺐습니다.', broken.length && broken.join(', ') + ' 파일을 읽지 못했습니다.',
      fresh.length > room && '한 번에 500장까지 학습할 수 있어 나머지는 넣지 않았습니다.'];
    const added = fresh.slice(0, Math.max(0, room)).map(put);
    for (const {text, ...item} of texts) {
      // 이름이 같은 그림이 여러 폴더에 있을 수 있다 - 함께 넣은 것부터 짝을 찾고, 하나로 정해지지 않으면 넣지 않는다
      const same = list => list.filter(row => row.file && stem(row.name) === stem(item.name));
      const mates = same(added).length ? same(added) : same(rows), mate = mates[0];
      if (mates.length > 1) notes.push(item.name + '과 이름이 같은 그림이 여러 장이라 캡션을 넣지 못했습니다.');
      else if (before.has(mate) && before.get(mate) !== mate.typed) notes.push(mate.name + '은 방금 직접 고친 캡션을 그대로 두었습니다.');
      else if (mate) Object.assign(mate, {given: text.trim().split(/\s+/).join(' '), typed: null, wait: true});
      else if (rows.length < MAX_ROWS) put({name: item.name, data: {prompt: text}});
    }
    say('status', notes.filter(Boolean).join(' '), notes.some(Boolean));
    drawEmpty();
    work();
    return added.length;
  }
  // 한 장씩 읽는다 - 큰 그림 본문이 한꺼번에 떠 있지 않게
  async function work() {
    refresh();
    if (captioning) return;
    captioning = true;
    for (let row; (row = rows.find(item => item.wait));) {
      try {
        if (row.file && row.file.size > MAX_IMAGE) throw new Error('그림은 한 장에 32 MiB까지 쓸 수 있습니다.');
        // NAIA 가 만든 그림이면 생성 기록(또는 자동 태깅이 남긴 파일)에서 랜덤 프롬프트만 읽는다. 없으면 그림 파일의 최종 프롬프트에서 읽는다
        let made = row.source && !row.given ? await ask('caption', {method: 'POST', body: {source: row.source}}).catch(() => null) : null;
        made ??= await ask('caption', {method: 'POST', body: row.file || row.data, type: row.file ? TYPES[row.name.split('.').pop().toLowerCase()] : undefined});
        read(row, made);
      } catch (error) { if (row.given) read(row, {caption: '', removed: []}); else row.error = error.message; }
      row.wait = false;
      if (!row.gone) { drawCaption(row); refresh(); }
    }
    captioning = null;
    refresh();
  }
  function read(row, made) {
    row.raw = row.given || made.caption;
    row.tags = split(row.raw);
    row.basis = row.given ? 'saved' : made.basis;
    const have = new Set(row.tags.map(low));          // 함께 넣은 TXT 가 있으면 그것이 캡션이고, 그림에만 있는 태그는 제거된 것이다
    row.removed = [...(row.given ? split(made.caption) : []), ...(made.removed || [])].filter(tag => !have.has(low(tag)));
  }
  const fromFiles = list => add(Array.from(list, file => ({name: file.name, file, key: [file.name, file.size, file.lastModified].join('|')})));
  /** History 창이 고른 그림 [{name, url}] 을 넘긴다. */
  async function addFromHistory(list) {
    const items = [];
    let lost = 0;
    for (const {name, url} of list) {
      try {
        const response = await win.fetch(url, {cache: 'no-store'});
        if (!response.ok) throw new Error();
        const blob = await response.blob();
        const kind = {'image/png': 'png', 'image/webp': 'webp', 'image/jpeg': 'jpg'}[blob.type] || 'png';
        const label = Object.hasOwn(TYPES, String(name).split('.').pop().toLowerCase()) ? name : (name || 'history') + '.' + kind;
        items.push({name: label, file: blob, key: url, source: url});
      } catch { lost += 1; }
    }
    view = 'pictures';
    const added = await add(items), had = items.length - added;
    showToast([added ? '학습 그림에 ' + added + '장을 넣었습니다.' : '새로 넣은 그림이 없습니다.', had && !sending && had + '장은 이미 있거나 자리가 없습니다.',
      lost && lost + '장은 읽지 못했습니다.'].filter(Boolean).join(' '), lost || !added ? 'error' : 'success');
  }
  function download(blob, name) {
    const node = document.createElement('a');
    node.href = win.URL.createObjectURL(blob);
    node.download = name;
    node.click();
    win.setTimeout(() => win.URL.revokeObjectURL(node.href), 30000);
  }
  async function save() {
    const ready = rows.filter(row => finalCaption(row) && !lacks(row));
    if (ready.length === 1) return download(new Blob([finalCaption(ready[0])], {type: 'text/plain;charset=utf-8'}), stem(ready[0].name) + '.txt');
    try {
      const items = ready.map(row => ({name: row.name, caption: finalCaption(row), edited: true}));
      download(await (await call('captions.zip', {method: 'POST', body: {items}})).blob(), 'captions.zip');
    } catch (error) { say('status', error.message, true); }
  }

  // ── 자동 태깅 ── 켜고 끄는 값은 NAIA 가 갖는다 - 이 창을 닫아도 저장할 때마다 돈다
  async function autotag(on) {
    const box = get('autotag');
    box.disabled = true;                            // 답이 엇갈려 오면 표시가 실제와 달라진다
    try { box.checked = (await ask('autotag', on === undefined ? {} : {method: 'POST', body: {on}})).on; box.disabled = false; }
    catch (error) { if (on !== undefined) { box.checked = !on; box.disabled = false; showToast(error.message, 'error'); } }
  }

  // ── 연결 ──
  async function connect(body, show = 'linkstatus') {
    if (busy) return;
    busy = true;
    say(show, body.address ? '연결하는 중입니다.' : '학습기를 깨우는 중입니다.');
    refresh();
    try {
      const result = await ask('link', {method: 'POST', body});
      link = {...link, linked: true, ...result};
      // 창을 닫아 둔 사이 끝난 학습이면 한 번 더 물어 결과를 보여 준다. 다른 학습기로 바꿨으면 버린다
      job = result.status.active || (job?.link === result.id ? job : null);
      if (job) job.link = result.id;
      view = 'pictures';
      say(show, '');
    } catch (error) {
      if (link) link.status = null;
      say(show, error.message, true);
    }
    get('key').value = '';
    busy = false;
    refresh();
    if (job?.active) watch();
  }
  async function look() {
    if (sending) return;
    try { link = {...link, ...await ask('link')}; }
    catch (error) { say('linkstatus', error.message, true); refresh(); return; }
    if (link.linked) { view = 'pictures'; refresh(); await connect({}, 'status'); }
    else refresh();
  }

  // ── 학습 ──
  async function start() {
    if (sending) { sending.abort(); return; }
    const name = get('name').value.trim(), picked = images();
    if (!NAME.test(name)) { say('status', 'LoRA 이름은 영문 · 숫자 · _ - 로 적어 주세요.', true); get('name').focus(); return; }
    const params = {name, dataset: name.slice(0, 40) + '-' + Date.now().toString(36), ...Object.fromEntries(Object.keys(DEFAULTS).filter(knows).map(key => [key, setting(key)]))};
    if (!get('openbox').hidden) params.open_folder = get('openfolder').checked;
    if (!get('sampleon').checked) params.sample = '';
    else if (get('sample').value.trim()) params.sample = get('sample').value.trim();
    const controller = sending = new AbortController(), to = link.id;
    // 보내는 동안 칸을 고쳐도 한 데이터셋 안의 캡션이 갈리지 않게 먼저 굳힌다
    const captions = picked.map(finalCaption);
    const at = (path, extra = {}) => path + '?' + new URLSearchParams({...extra, link: to});
    let sent = 0, next = 0;
    const put1 = (file, body) => ask(at('dataset', {dataset: params.dataset, name: file}), {method: 'PUT', body, type: 'application/octet-stream', signal: controller.signal});
    async function lane() {
      while (next < picked.length && !controller.signal.aborted) {
        const index = next++, row = picked[index], key = String(index + 1).padStart(4, '0');
        await put1(key + '.' + row.name.split('.').pop().toLowerCase(), row.file);
        await put1(key + '.txt', new Blob([captions[index]]));
        say('status', '그림을 보내는 중입니다. ' + (++sent) + ' / ' + picked.length);
      }
    }
    say('status', '그림을 보내는 중입니다. 0 / ' + picked.length);
    refresh();
    for (const row of rows) row.text.disabled = true;
    const lanes = [lane(), lane(), lane()];
    try {
      await Promise.all(lanes);
      controller.signal.throwIfAborted();
      controller.starting = true;                   // 여기서부터는 무를 수 없다 - 멈추려면 진행 화면에서 중지한다
      refresh();
      say('status', '학습을 시작하는 중입니다.');
      try { job = (await ask(at('start'), {method: 'POST', body: {...params, images: picked.length}})).job; }
      catch (error) {
        // 답만 못 받고 시작됐을 수 있다. 이 데이터셋으로 도는 학습이 있으면 시작된 것이다
        job = await ask(at('job', {name})).then(made => made.job, () => null);
        if (job?.dataset !== params.dataset) { job = null; throw error; }
      }
      job.link = to;
      say('status', '학습을 시작했습니다. NAIA를 꺼도 학습은 계속됩니다.');
      openMonitor('학습을 시작했습니다. [진행 화면 열기]를 누르면 중간 그림과 진행도를 볼 수 있습니다.');
      watch();
    } catch (error) {
      const stopped = controller.signal.aborted;
      controller.abort();
      say('status', stopped ? '보내기를 중단했습니다.' : error.message, !stopped);
      await Promise.allSettled(lanes);
      ask(at('dataset', {dataset: params.dataset}), {method: 'DELETE'}).catch(() => {});      // 보내다 만 그림을 치운다
    }
    sending = null;
    for (const row of rows) row.text.disabled = row.wait;
    refresh();
  }
  // 그림을 보내는 데 오래 걸리면 브라우저가 새 탭을 막는다 - 그때는 단추를 누르게 안내한다(blocked)
  async function openMonitor(blocked = '') {
    try {
      const {url} = await ask('monitor?link=' + (link?.id || ''), {method: 'POST', body: {}});
      if (!openUrl(url)) say('status', blocked || '브라우저를 열지 못했습니다. 팝업 차단을 확인해 주세요.', !blocked);
    } catch (error) { say('status', error.message, true); }
  }
  async function takeResult() {
    const at = new URLSearchParams({name: job.name, link: job.link}), button = get('result');
    button.disabled = true;
    try {
      if (link.kind === 'local') await ask('open-folder?' + at, {method: 'POST', body: {}});
      else {
        await ask('job?' + at);                      // 학습기를 깨워 닿는지 먼저 본다 - 내려받기가 시작된 뒤에는 까닭을 보여 줄 수 없다
        const node = document.createElement('a');
        node.href = API + 'file?' + at; node.download = '';
        node.click();
        showToast('LoRA를 받습니다. NAIA 앱은 user-data의 downloads 폴더에, 브라우저는 다운로드 폴더에 저장합니다.', 'success');
      }
    } catch (error) { say('status', error.message, true); }
    button.disabled = false;
  }
  // 학습 중일 때만 묻는다 - 끝난 뒤에도 물으면 학습 서버가 스스로 꺼지지 못한다
  let misses = 0;
  async function watch() {
    win.clearTimeout(timer);
    drawJob();
    if (!job?.active || !shell.isOpen()) return;
    timer = win.setTimeout(async () => {
      const asked = job;
      try {
        const now = (await ask('job?' + new URLSearchParams({name: asked.name, link: asked.link}))).job;
        if (job !== asked) return;
        job = {...now, link: asked.link};
        misses = 0;
      } catch (error) {
        if (job !== asked) return;
        if (['link_changed', 'not_linked', 'not_found'].includes(error.code)) job = null;      // 더 물으면 새 학습기가 꺼지지 못한다
        else misses += 1;
      }
      watch();
    }, misses > 3 ? 30000 : 5000);
  }
  function preparing(prep) {
    const stage = prep?.stages[prep.now];
    if (!stage) return '준비하는 중입니다.';
    const count = stage.total && stage.key !== 'model' ? ' ' + stage.done + ' / ' + stage.total : '';
    return '준비 중 · ' + stage.label + count + ' · ' + (prep.sec >= 60 ? Math.floor(prep.sec / 60) + '분 ' : '') + prep.sec % 60 + '초 지남';
  }
  function drawJob() {
    refresh();
    if (!job) return;
    const percent = job.steps ? job.step / job.steps * 100 : 0;
    const left = job.eta_sec != null && job.step ? ' · 약 ' + Math.max(1, Math.round(job.eta_sec / 60)) + '분 남음' : '';
    get('jobtext').textContent = job.name + ' · ' + (misses > 1 ? '학습기와 연결이 끊겨 다시 연결하는 중입니다. 학습은 계속되고 있을 수 있습니다.' : {
      preparing: preparing(job.prep), stopping: '멈추고 저장하는 중입니다.',
      training: job.epoch + ' / ' + job.epochs + ' 에폭 · ' + Math.floor(percent) + '%' + left,
      finished: '학습이 끝났습니다.' + (job.error ? ' ' + job.error + ' 결과는 학습기 폴더의 runs/' + job.name + '/output에 있습니다.' : job.published ? ' ComfyUI의 loras/' + job.name + ' 폴더에 넣었습니다. LoRA 목록에서 바로 쓸 수 있습니다.' : ' 결과는 학습기 폴더의 runs/' + job.name + '/output에 있습니다.'),
      stopped: '중지했습니다.' + (job.published ? ' 지금까지의 LoRA를 ComfyUI의 loras/' + job.name + ' 폴더에 넣었습니다.' : ''),
    }[job.state] || '학습에 실패했습니다. ' + (job.error || ''));
    get('jobtext').toggleAttribute('data-error', !!job.error || misses > 1);
    get('jobbar').hidden = !job.active;
    get('jobbar').firstElementChild.style.width = percent + '%';
  }

  files.onchange = () => { fromFiles(files.files); files.value = ''; };
  get('pick').onclick = () => files.click();
  get('history').hidden = !pickHistory;
  get('history').onclick = () => pickHistory?.();
  pics.ondragover = event => { event.preventDefault(); event.stopPropagation(); pics.classList.add('is-over'); };
  pics.ondragleave = () => pics.classList.remove('is-over');
  pics.ondrop = event => {
    event.preventDefault(); event.stopPropagation();
    pics.classList.remove('is-over');
    fromFiles(event.dataTransfer.files);
  };
  get('save').onclick = save;
  get('autotag').onchange = event => autotag(event.target.checked);
  get('common').oninput = redraw;
  get('cutall').onclick = () => { if (sending) return; const all = images(); for (const key of everywhere(all)) { keep.delete(key); if (all.some(row => row.tags.some(tag => low(tag) === key))) cut.add(key); } redraw(); };
  get('unpin').onclick = () => { if (sending) return; cut.clear(); keep.clear(); redraw(); };
  get('clear').onclick = () => { for (const row of [...rows]) remove(row); say('status', ''); };
  get('refine').onclick = () => { drawEmpty(); put({name: '직접 입력.txt', data: {prompt: get('input').value}}); work(); };
  get('latest').onclick = () => { put({name: '최근 생성 결과.txt', data: {latest: true}}); work(); };
  get('input').oninput = refresh;
  for (const key in DEFAULTS) {
    get(key).oninput = refresh;
    get(key).onchange = () => { show(key, setting(key)); refresh(); };      // 범위를 벗어난 값은 실제로 쓸 값으로 바꿔 보여 준다
  }
  for (const name in PRESETS) get(name).onclick = () => preset(name);
  get('reset').onclick = () => preset('normal');
  get('result').onclick = takeResult;
  get('sampleon').onchange = refresh;
  for (const node of shell.body.querySelectorAll('[name=ltr-where]')) node.onchange = refresh;
  get('address').oninput = () => { get('keybox').hidden = !/^https?:/i.test(get('address').value.trim()); };
  get('copysay').onclick = () => copy(get('say').textContent);
  get('again').onclick = async () => {
    await look();
    if (!link?.linked) say('linkstatus', '아직 연결 정보가 없습니다. 에이전트가 설치와 연결을 마쳤는지 확인해 주세요.', true);
  };
  get('manual').onclick = () => openUrl(API + 'manual');
  get('local').onclick = () => connect({address: ''});
  get('link').onclick = () => {
    const address = get('address').value.trim();
    if (!address) { say('linkstatus', '주소를 적어 주세요.', true); return; }
    connect({address, key: get('key').value.trim()});
  };
  get('pictures').onclick = () => { view = 'pictures'; refresh(); };
  get('relink').onclick = () => { view = 'connect'; say('linkstatus', ''); refresh(); };
  get('monitor').onclick = () => openMonitor();
  get('start').onclick = start;
  shell.el.addEventListener('keydown', event => {
    if (event.key === 'Escape') { event.preventDefault(); shell.close(); }
  });

  function open() {
    const already = shell.isOpen();
    shell.open();
    shell.expand();
    shell.bringIntoView();
    win.addEventListener('resize', shell.bringIntoView);
    sendShown.hidden = false;
    onStateChange();
    autotag();
    if (!already) look();
  }
  drawEmpty();
  refresh();
  return {open, addFromHistory, close: shell.close, isOpen: shell.isOpen,
    toggle: () => shell.isOpen() && !shell.isCollapsed() ? shell.close() : open()};
}
