// [자동화 / 고급 기능] > [T] LoRA 학습. 처음 한 번 학습기를 설치하고(또는 서버에 연결하고), 그림 → 캡션 → 학습 순서로 나아간다.
// 학습은 NAIA 와 따로 도는 학습 서버(lora_training/trainer.py)가 한다 - 이 창을 닫거나 NAIA 를 꺼도 이어진다.
// 그림 고르기와 캡션(복사 · TXT · ZIP)은 학습기 없이도 된다. 고른 그림은 이 브라우저(IndexedDB)에 남는다.
import {createDraggablePanel} from './draggablePanel.mjs?v=20260926-childalign';

const API = '/api/lora-train/';
/** [트레이너로 보내기] 를 늘 띄워 둘지. app.js 도 읽는다 - 켜 두었으면 창을 열지 않아도 단추가 있어야 한다. */
export const SEND_KEY = 'naia-lora-train-send';
const NEED_MB = 9500;                                      // 절약 설정이 쓰는 GPU 메모리(trainer.py 의 NEED_MB 와 같다)
const STAGE_TEXT = {check: '이 PC 점검', scripts: '학습 프로그램 받기', packages: '학습 패키지 설치', models: '모델 받기', verify: '학습 프로그램이 켜지는지 확인'};
const PROBLEM_TEXT = {no_gpu: 'NVIDIA GPU를 찾지 못했습니다. 이 PC에서는 학습할 수 없습니다.', small_gpu: 'GPU 메모리가 모자랍니다. 학습에는 약 9.3GB가 필요합니다.',
  disk: '디스크 공간이 모자랍니다. 비운 뒤 다시 확인해 주세요.', python: '이 ComfyUI를 켜는 파이썬을 찾지 못했습니다. 설치 안내를 보고 직접 설치해 주세요.'};
const JOB_TEXT = {finished: '완성', stopped: '중지', failed: '실패', lost: '끊김'};
const TYPES = {png: 'image/png', jpg: 'image/jpeg', jpeg: 'image/jpeg', webp: 'image/webp'};
const MAX_ROWS = 500, MAX_IMAGE = 32 * 1024 * 1024;
// 학습 설정. 기본값은 학습기(trainer.py)의 DEFAULTS 와 같다. 프리셋은 반복만 다르다 - 그림이 적을수록 더 되풀이한다
const DEFAULTS = {epochs: 12, repeats: 5, batch: 2, learning_rate: 5e-5, dim: 16, alpha: 8, save_every: 1, seed: 42, memory: 'auto'};
const PRESETS = {few: {label: '소량', until: 15, repeats: 8}, normal: {label: '보통', until: 60, repeats: 5}, many: {label: '대량', until: Infinity, repeats: 3}};
const CHIPS = 40;                                         // 겹치는 태그를 한 번에 보여 주는 수
const PERSON = /^(\d\+?(boy|girl|other)s?|solo)$/;         // [모든 그림에 있는 태그 빼기] 가 건드리지 않는 것
const NAME = /^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$/;
const STYLE = `
.dragpanel.ltr-win {max-width:calc(100vw - 16px);max-height:calc(100vh - 16px)}
.ltr-win .dragpanel-body {padding:0;gap:0;font-size:12px;color:var(--text-primary);overflow:hidden}
.ltr-win .ltr-scroll {flex:1 1 0;min-height:0;overflow:auto;padding:12px 14px;display:flex;flex-direction:column;gap:10px}
.ltr-win .ltr-scroll > * {flex-shrink:0}
.ltr-win .ltr-steps {display:flex;border-bottom:1px solid var(--border-dim)}
.ltr-win .ltr-step {flex:1;min-width:0;height:38px;border:0;border-bottom:3px solid transparent;border-radius:0;background:none;color:var(--text-muted);font:inherit;cursor:pointer;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.ltr-win .ltr-step[aria-current=step] {color:var(--text-primary);font-weight:650;border-bottom-color:var(--accent-blue,#819dff)}
.ltr-win .ltr-step:focus-visible {outline:1px solid var(--accent-blue,#819dff);outline-offset:-2px}
.ltr-win .ltr-foot {padding:9px 22px 9px 14px;border-top:1px solid var(--border-dim)}
.ltr-win .ltr-foot .ltr-note {flex:1 1 180px;min-width:0}
.ltr-win .ltr-box {border:1px solid rgba(255,255,255,.13);border-radius:8px;padding:11px 13px;display:flex;flex-direction:column;gap:6px;min-width:0}
.ltr-win .ltr-title {font-size:14px;font-weight:650}
.ltr-win .ltr-ok {color:#8fdcaa}.ltr-win .ltr-warn {color:#f0c274}
.ltr-win .ltr-link {border:0;background:none;padding:2px 0;font:inherit;color:#a9b9ff;text-decoration:underline;cursor:pointer}
.ltr-win .ltr-thumbs {display:grid;grid-template-columns:repeat(auto-fill,minmax(84px,1fr));gap:8px;min-height:150px;align-content:start}
.ltr-win .ltr-thumbs.is-over {outline:2px dashed var(--accent-blue,#819dff)}
.ltr-win .ltr-thumb {position:relative;height:112px;border-radius:6px;overflow:hidden;background:var(--bg-panel,#202432);content-visibility:auto;contain-intrinsic-size:84px 112px}
.ltr-win .ltr-thumb img {display:block;width:100%;height:100%;object-fit:cover}
.ltr-win .ltr-thumb button {position:absolute;right:3px;top:3px;width:24px;height:24px;border:0;border-radius:5px;background:rgba(12,12,20,.78);color:#fff;font:inherit;line-height:1;cursor:pointer}
.ltr-win .ltr-samples {display:grid;grid-template-columns:repeat(auto-fill,minmax(92px,1fr));gap:8px}
.ltr-win .ltr-samples figure {margin:0;text-align:center;color:var(--text-muted)}
.ltr-win .ltr-samples img {display:block;width:100%;aspect-ratio:832/1216;object-fit:cover;border-radius:6px;background:var(--bg-panel,#202432)}
.ltr-win .ltr-steps,.ltr-win .ltr-foot,.ltr-win .ltr-top {flex-shrink:0}
.ltr-win .ltr-top {padding:7px 14px;border-bottom:1px solid var(--border-dim)}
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
.ltr-win .ltr-pics {min-height:150px;display:grid;align-content:start;grid-auto-rows:max-content;
  grid-template-columns:repeat(auto-fill,minmax(150px,1fr));gap:8px;padding:8px;border:1px dashed var(--border-dim);border-radius:8px}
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
.ltr-win .ltr-bar {flex:none;width:100%;height:6px;border-radius:3px;background:var(--bg-panel,#202432);overflow:hidden}
.ltr-win .ltr-bar div {height:100%;width:0;background:var(--accent-blue,#819dff)}
.ltr-send {position:absolute;right:12px;bottom:calc(12px + var(--inpaint-dock-lift,0px));z-index:6;display:flex;height:28px;box-sizing:border-box;border-radius:6px;overflow:hidden;
  border:1px solid var(--accent-blue,#819dff);background:rgba(12,12,20,.82)}
.ltr-send button {height:100%;margin:0;padding:0 9px;border:0;border-radius:0;background:none;color:var(--text-primary);font:inherit;font-size:12px;font-weight:600;line-height:1;white-space:nowrap;cursor:pointer}
.ltr-send button + button {padding:0 8px;border-left:1px solid var(--accent-blue,#819dff)}
.ltr-send button:hover {background:rgba(60,70,130,.92)}
.ltr-send button:focus-visible {outline:1px solid var(--text-primary);outline-offset:-3px}
.ltr-send button:disabled {opacity:.5;cursor:default}
.ltr-send[hidden],.viewer:not(:has(> img.show)) > .ltr-send {display:none}
@media (max-width:767px) {.ltr-send {right:52px}}
`;

export function createLoraTrainPanel({document, window: win, showToast = () => {}, onStateChange = () => {}, openUrl = () => false,
  openEngine = null, pickHistory = null, viewer = null, shownPicture = () => null, paired = false, createPanel = options => createDraggablePanel({document, window: win, ...options})}) {
  const style = document.createElement('style');
  style.textContent = STYLE;
  document.head.appendChild(style);

  let rows = [], seq = 0, captioning = null, sending = null, busy = false, link = null, job = null, timer = 0;
  let place = '', step = 'pics';                            // place: '' = 세 단계 · setup = 어디서 학습할지 · install = 설치 중
  let plan = null, install = null, installTimer = 0, past = [], auto = true, trouble = '';
  const keep_ = createKeep(win, () => showToast('고른 그림과 설정을 이 브라우저에 저장하지 못했습니다. 새로고침하면 사라질 수 있습니다.', 'error'));
  const shell = createPanel({
    title: '[T] LoRA 학습', variant: 'ltr-win', storageKey: 'lora-train',
    width: Math.min(760, win.innerWidth - 16), minWidth: 320, maxWidth: 1400,
    height: Math.min(680, win.innerHeight - 36), minHeight: 340, resizable: true,
    onClose() { win.removeEventListener('resize', shell.bringIntoView); win.clearTimeout(timer); win.clearTimeout(installTimer); drawSend(); onStateChange(); },
  });
  // 결과 화면 오른쪽 아래에 뜬다 - 지금 보이는 그림을 학습 그림에 넣는다. [버튼 활성화] 체크를 그대로 따르고(사용자 지적 2026-12-30),
  // 한 번도 정하지 않았으면 학습기에 연결돼 있는 동안 켜진 것으로 본다
  const sendShown = document.createElement('div'), sendOne = document.createElement('button'), sendOpen = document.createElement('button');
  sendShown.className = 'ltr-send'; sendShown.hidden = true;
  sendOne.type = sendOpen.type = 'button';
  sendOne.title = '지금 보이는 그림을 LoRA 학습 창에 넣습니다. 괄호 안은 지금까지 넣은 그림 수입니다';
  sendOne.onclick = async () => {
    const shown = shownPicture();
    if (!shown) { showToast('그림이 완성된 뒤에 보내 주세요.', 'error'); return; }
    sendOne.disabled = true;
    try { await addFromHistory([shown]); } finally { sendOne.disabled = false; }
  };
  sendOpen.textContent = '↗';
  sendOpen.title = 'LoRA 학습 창을 엽니다';
  sendOpen.setAttribute('aria-label', 'LoRA 학습 창 열기');
  sendOpen.onclick = () => open();
  sendShown.append(sendOne, sendOpen);
  viewer?.append(sendShown);
  let sendChoice = null;                                   // '1' 켬 · '0' 끔 · null 아직 정하지 않음
  try { sendChoice = win.localStorage.getItem(SEND_KEY); } catch { /* 저장소가 막힌 브라우저 - 정하지 않은 것으로 본다 */ }
  const sendOn = () => (sendChoice === '1' || sendChoice === '0' ? sendChoice === '1' : Boolean(link ? link.linked : paired));
  function drawSend() {
    const on = sendOn(), box = shell.body.querySelector('[data-sendon]');
    sendShown.hidden = !on;
    if (box) box.checked = on;
    sendOne.textContent = '트레이너로 보내기 (' + images().length + ')';
  }
  shell.body.innerHTML = `
    <div class="ltr-row ltr-top" data-top><span class="ltr-dot" data-dot></span><span data-where></span><span class="ltr-note" data-gpu></span>
      <span class="ltr-grow"></span><button type="button" class="ltr-link" data-relink></button><button type="button" class="ltr-link" data-unlink title="학습기와 진행 중인 학습은 그대로 둡니다" hidden>연결 종료</button></div>
    <div class="ltr-steps" data-steps><button type="button" class="ltr-step" data-topics></button>
      <button type="button" class="ltr-step" data-tocaps>2 캡션</button><button type="button" class="ltr-step" data-totrain>3 학습</button></div>
    <div class="ltr-scroll" data-scroll>

    <div class="ltr-title" data-in="setup">어디에서 학습할까요?</div>
    <div class="ltr-note" data-in="setup">처음 한 번만 정합니다. 나중에 바꿀 수 있습니다.</div>
    <div class="ltr-box" data-in="setup"><strong>이 PC</strong>
      <div data-plan></div>
      <div data-installform><label class="ltr-check"><input type="checkbox" data-license>Anima 모델이 비상업 라이선스임을 확인했습니다</label></div>
      <div class="ltr-note" data-installnote role="status"></div>
      <div class="ltr-row"><button type="button" class="tagsearch-act is-main" data-install>이 PC에 설치</button>
        <button type="button" class="tagsearch-act is-main" data-local hidden>이 PC에 연결</button>
        <button type="button" class="tagsearch-act is-main" data-engine hidden>ANIMA 엔진 설치 화면 열기</button>
        <button type="button" class="tagsearch-act" data-replan>다시 확인</button></div>
      <details data-other><summary>쓰던 ComfyUI로 설치하기</summary><div class="ltr-row" style="margin-top:6px;flex-wrap:nowrap"><input class="tagsearch-input ltr-grow" data-comfy spellcheck="false" autocomplete="off" aria-label="ComfyUI 폴더" placeholder="ComfyUI 폴더의 경로">
        <button type="button" class="tagsearch-act" data-comfycheck>확인</button></div></details></div>
    <div class="ltr-box" data-in="setup"><strong>다른 컴퓨터</strong>
      <div class="ltr-note">이미 학습기를 설치한 서버에 연결합니다. SSH 주소를 적으면 연결 키는 알아서 받아 옵니다.</div>
      <div class="ltr-row" style="flex-wrap:nowrap"><input class="tagsearch-input ltr-grow" data-address spellcheck="false" autocomplete="off" aria-label="서버 주소" placeholder="user@server 또는 http://주소:7299">
        <button type="button" class="tagsearch-act" data-link>연결</button></div>
      <label class="ltr-wide" data-keybox hidden>연결 키<input class="tagsearch-input" data-key type="password" autocomplete="off"></label></div>
    <div class="ltr-note" data-in="setup" data-linkstatus role="status"></div>
    <div class="ltr-row" data-in="setup"><button type="button" class="ltr-link" data-later>설치는 나중에 하고 그림부터 고르기</button><span class="ltr-grow"></span>
      <button type="button" class="ltr-link" data-manual>직접 설치 안내</button></div>
    <details data-in="setup"><summary>에이전트에게 맡기기</summary><div class="ltr-box" style="margin-top:6px">
      <div class="ltr-note">Claude Code나 Codex처럼 파일을 다루는 에이전트에게 아래 문장을 보내면, 설치하고 연결까지 해 줍니다.</div>
      <div class="ltr-row"><label class="ltr-check"><input type="radio" name="ltr-where" value="here" checked>이 PC에서 학습</label>
        <label class="ltr-check"><input type="radio" name="ltr-where" value="ssh">원격 서버에서 학습</label></div>
      <div class="ltr-say" data-say></div>
      <div class="ltr-row"><button type="button" class="tagsearch-act" data-copysay>문장 복사</button>
        <button type="button" class="tagsearch-act" data-again>설치가 끝났습니다</button></div></div></details>

    <div class="ltr-title" data-in="install" data-insttitle role="status"></div>
    <div class="ltr-box" data-in="install" data-stages></div>
    <div class="ltr-note" data-in="install" data-insttext></div>
    <div class="ltr-row" data-in="install"><button type="button" class="tagsearch-act is-main" data-instgo></button>
      <button type="button" class="tagsearch-act" data-test hidden>짧게 시험하기</button>
      <button type="button" class="tagsearch-act" data-instpics>그림 고르기</button>
      <button type="button" class="tagsearch-act" data-cancel>설치 중단</button></div>

    <input type="file" accept=".png,.webp,.jpg,.jpeg,.txt" multiple data-files hidden>
    <div class="ltr-row" data-in="pics"><button type="button" class="tagsearch-act is-main" data-history hidden>히스토리에서 고르기</button>
      <button type="button" class="tagsearch-act" data-pick>파일 추가</button>
      <span class="ltr-note" data-count role="status"></span><span class="ltr-grow"></span>
      <button type="button" class="tagsearch-act" data-clear>모두 빼기</button></div>
    <div class="ltr-thumbs" data-in="pics" data-thumbs></div>
    <div class="ltr-box" data-in="pics"><strong>새로 만드는 그림도 넣으려면</strong>
      <div class="ltr-note">버튼을 켜 두면 결과 그림 오른쪽 아래에 [트레이너로 보내기]가 나옵니다. 이 창을 닫거나 학습기 연결을 종료해도 그대로 남습니다.</div>
      <label class="ltr-check"><input type="checkbox" data-sendon>트레이너로 보내기 버튼 활성화</label>
      <label class="ltr-check"><input type="checkbox" data-autotag disabled>자동 태깅 활성화 - 저장할 때 캡션 파일(TXT)도 함께 저장합니다</label></div>

    <label class="ltr-wide" data-in="caps">공통 프롬프트 (모든 캡션의 맨 앞에 붙습니다. 트리거 단어도 여기에 적습니다)<input class="tagsearch-input" data-common maxlength="2000" spellcheck="false" placeholder="없어도 됩니다"></label>
    <div class="ltr-box" data-in="caps" data-missedbox><div><span class="ltr-warn">!</span> 사전에 없어 빠진 태그</div><div class="ltr-note">누르면 그 태그가 있던 그림에 되살립니다.</div><div class="ltr-chips" data-missed></div></div>
    <div class="ltr-tags" data-in="caps" data-tagbox>
      <div class="ltr-row" data-keptbox><span>유지된 태그 중 겹치는 것</span><span class="ltr-note">누르면 모든 그림에서 뺍니다.</span><span class="ltr-grow"></span>
        <button type="button" class="ltr-mini" data-cutall>모든 그림에 있는 태그 빼기</button></div>
      <div class="ltr-chips" data-kept></div>
      <div class="ltr-row" data-removedbox><span>제거된 태그 중 겹치는 것</span><span class="ltr-note">누르면 그 태그가 있던 그림에 되살립니다.</span></div>
      <div class="ltr-chips" data-removed></div>
      <div class="ltr-row" data-pinbox><span class="ltr-note" data-pins role="status"></span><span class="ltr-grow"></span><button type="button" class="ltr-mini" data-unpin>핀 모두 풀기</button></div>
    </div>
    <div class="ltr-note" data-in="caps" data-unknown hidden></div>
    <div class="ltr-pics" data-in="caps" data-pics></div>
    <div class="ltr-row" data-in="caps"><span class="ltr-grow"></span><button type="button" class="tagsearch-act" data-save>캡션 받기</button></div>
    <details data-in="caps"><summary>프롬프트를 붙여 넣어 캡션만 만들기</summary>
      <textarea class="tagsearch-input" data-input spellcheck="false" maxlength="65536" aria-label="긍정 프롬프트" placeholder="쉼표로 구분한 태그를 붙여 넣으세요."></textarea>
      <div class="ltr-row"><button type="button" class="tagsearch-act" data-refine>태그 정제</button>
        <button type="button" class="tagsearch-act" data-latest>최근 생성 결과</button></div></details>

    <div class="ltr-box" data-in="train" data-needlink><strong data-needtitle></strong><div class="ltr-note" data-needtext></div>
      <div class="ltr-row"><button type="button" class="tagsearch-act is-main" data-needgo></button></div></div>
    <div class="ltr-box" data-in="train" data-running hidden><div class="ltr-title" data-jobname></div><div data-jobtext role="status"></div><div class="ltr-bar" data-jobbar><div></div></div>
      <div class="ltr-note" data-jobhint></div></div>
    <div class="ltr-samples" data-in="train" data-samples hidden></div>
    <div class="ltr-row" data-in="train" data-runact hidden><button type="button" class="tagsearch-act is-main" data-result hidden></button>
      <button type="button" class="tagsearch-act" data-monitor>진행 화면 크게 열기</button><button type="button" class="tagsearch-act" data-stop>학습 중지</button>
      <button type="button" class="tagsearch-act" data-fresh>새 학습 준비</button></div>
    <label class="ltr-wide" data-in="train" data-form>LoRA 이름<input class="tagsearch-input" data-name maxlength="64" spellcheck="false" placeholder="my_style_v1"></label>
    <div class="ltr-tags" data-in="train" data-form>
      <div class="ltr-row"><span>학습량</span>
        <button type="button" class="tagsearch-act" data-few>소량 · 15장까지</button>
        <button type="button" class="tagsearch-act" data-normal>보통 · 16~60장</button>
        <button type="button" class="tagsearch-act" data-many>대량 · 61장부터</button>
        <span class="ltr-grow"></span><button type="button" class="ltr-link" data-reset title="모든 값을 기본으로 되돌리고, 학습량은 그림 수에 맞춰 고릅니다">그림 수에 맞추기</button></div>
      <div class="ltr-note" data-fit role="status"></div>
      <details><summary data-more>자세한 값 바꾸기</summary><div class="ltr-form">
        <label title="모든 그림을 한 바퀴 도는 횟수입니다. 16부터는 과하게 배우기 쉽습니다">에폭<input class="tagsearch-input" data-epochs type="number" min="1" max="30" value="12"></label>
        <label title="한 에폭에 그림 한 장을 되풀이하는 횟수입니다">반복<input class="tagsearch-input" data-repeats type="number" min="1" max="20" value="5"></label>
        <label title="한 번에 함께 배우는 그림 수입니다. 올리면 스텝이 줄고 GPU 메모리를 더 씁니다">배치<input class="tagsearch-input" data-batch type="number" min="1" max="8" value="2"></label>
        <label title="한 스텝에 얼마나 크게 배우는지입니다. 0.000001 ~ 0.001">학습률<input class="tagsearch-input" data-learning_rate min="0.000001" max="0.001" value="5e-5" spellcheck="false" autocomplete="off"></label>
        <label title="LoRA의 크기입니다. 올리면 더 많이 담지만 파일이 커집니다">랭크 (dim)<input class="tagsearch-input" data-dim type="number" min="1" max="128" value="16"></label>
        <label title="LoRA가 걸리는 세기를 정합니다. 보통 랭크의 절반이나 같은 값을 씁니다">알파<input class="tagsearch-input" data-alpha type="number" min="1" max="128" value="8"></label>
        <label title="몇 에폭마다 LoRA 파일을 남길지입니다. 마지막 에폭은 늘 남깁니다">저장 간격 (에폭)<input class="tagsearch-input" data-save_every type="number" min="1" max="30" value="1"></label>
        <label>시드<input class="tagsearch-input" data-seed type="number" min="0" max="4294967295" value="42"></label>
        <label title="빠름은 GPU 메모리가 약 23GB 비어 있어야 합니다">메모리<select class="tagsearch-input" data-memory data-native-select><option value="auto">자동</option><option value="save">절약</option><option value="fast">빠름</option></select></label></div></details>
    </div>
    <div class="ltr-box" data-in="train" data-form><label class="ltr-check"><input type="checkbox" data-sampleon checked>에폭마다 예시 그림을 1장씩 뽑습니다</label>
      <label class="ltr-wide" data-samplebox>예시 그림 프롬프트<input class="tagsearch-input" data-sample maxlength="4000" spellcheck="false"></label>
      <label class="ltr-check" data-openbox><input type="checkbox" data-openfolder checked>완성되면 결과 폴더를 엽니다</label></div>
    <div class="ltr-box" data-in="train" data-form><div class="ltr-row"><span data-memcheck role="status"></span><span class="ltr-grow"></span><button type="button" class="ltr-mini" data-recheck>다시 확인</button></div>
      <div data-piccheck></div><div class="ltr-note" data-steps2></div></div>
    <div data-in="train" data-past hidden><div class="ltr-row"><span class="ltr-note">지난 학습</span><span class="ltr-grow"></span><button type="button" class="ltr-link" data-pastview>진행 화면에서 보기</button></div><div data-pastlist></div></div>
    </div>
    <div class="ltr-row ltr-foot" data-foot><span class="ltr-note" data-status role="status"></span>
      <button type="button" class="tagsearch-act" data-prev>이전</button><button type="button" class="tagsearch-act is-main" data-next></button>
      <button type="button" class="tagsearch-act is-main" data-start>학습 시작</button></div>`;

  const get = key => shell.body.querySelector('[data-' + key + ']');
  const pics = get('pics'), thumbs = get('thumbs'), files = get('files');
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
    const on = linked(), here = place || step, running = step === 'train' && !!job, known = !!(link?.local || link?.last);
    drawSend();
    const form = here === 'train' && on && !running;
    for (const node of shell.body.querySelectorAll('[data-in]')) node.hidden = node.dataset.in !== here;
    for (const node of shell.body.querySelectorAll('[data-form]')) node.hidden = !form;
    for (const key of ['top', 'steps', 'foot']) get(key).hidden = !!place;
    get('dot').classList.toggle('is-on', on);
    const status = link?.status;
    get('where').textContent = busy ? '학습기를 깨우는 중입니다.' : on ? (link.kind === 'local' ? '이 PC' : link.host || link.url) : link?.linked ? '학습기에 연결하지 못했습니다.'
      : isInstalling() ? '학습기를 설치하고 있습니다.' : (known ? '학습기에 연결하지 않았습니다.' : '학습기가 아직 없습니다.') + ' 그림과 캡션은 먼저 준비할 수 있습니다.';
    get('gpu').textContent = on && status.gpu ? status.gpu.name.replace('NVIDIA GeForce ', '') + ' · 빈 메모리 ' + gb(status.gpu.free_mb) : '';
    get('relink').textContent = link?.linked ? '연결 바꾸기' : isInstalling() ? '진행 보기' : known ? '연결하기' : '설치하기';
    get('unlink').hidden = !link?.linked;
    get('needlink').hidden = here !== 'train' || on;
    get('needtitle').textContent = busy ? '학습기를 깨우는 중입니다.' : link?.linked ? '학습기에 연결하지 못했습니다.' : isInstalling() ? '학습기를 설치하고 있습니다.' : known ? '학습기에 연결하면 시작할 수 있습니다.' : '학습기를 설치하면 시작할 수 있습니다.';
    get('needtext').textContent = busy ? '' : link?.linked ? trouble : isInstalling() ? '설치가 끝나면 여기서 학습을 시작합니다.' : '고른 그림과 캡션은 그대로 남아 있습니다.';
    get('needgo').textContent = link?.linked ? '다시 연결' : isInstalling() ? '진행 보기' : known ? '연결하기' : '설치하기';
    get('needgo').hidden = busy;
    for (const key of ['running', 'runact']) get(key).hidden = here !== 'train' || !running;
    get('samples').hidden = here !== 'train' || !running || !job.samples?.length;
    if (running) drawRun(on);
    get('past').hidden = !form || !past.some(item => !item.name.startsWith('selftest_'));
    for (const key of ['link', 'again', 'local', 'relink', 'unlink', 'needgo', 'recheck']) get(key).disabled = busy || !!sending;

    const all = images(), wait = rows.filter(row => row.wait).length, bad = all.filter(lacks).length;
    const alone = rows.length - all.length;
    say('count', !rows.length ? '' : ['그림 ' + all.length + '장', alone && '캡션만 ' + alone + '개', wait && '캡션 만드는 중 ' + wait + '장', bad && '캡션이 없는 그림 ' + bad + '장'].filter(Boolean).join(' · '), bad > 0);
    get('topics').textContent = '1 그림' + (all.length ? ' · ' + all.length + '장' : '');
    for (const [key, name] of [['topics', 'pics'], ['tocaps', 'caps'], ['totrain', 'train']]) {
      if (step === name) get(key).setAttribute('aria-current', 'step'); else get(key).removeAttribute?.('aria-current');
    }
    get('save').disabled = !!sending || !!wait || !rows.some(row => finalCaption(row) && !lacks(row));
    get('clear').disabled = !!sending || !rows.length;
    get('pick').disabled = get('history').disabled = !!sending;
    get('refine').disabled = !get('input').value.trim();
    get('tagbox').hidden = here !== 'caps' || !rows.length;
    drawTags(all);
    if (auto) show('repeats', PRESETS[fitting(all.length)].repeats);
    drawSettings(all.length);
    const steps = Math.ceil(all.length * setting('repeats') / setting('batch')) * setting('epochs');
    get('steps2').textContent = all.length ? '약 ' + steps.toLocaleString() + ' 스텝 · ' + guess(steps) : '';
    say('piccheck', !all.length ? '그림을 먼저 골라 주세요.' : wait ? '캡션을 만드는 중입니다. ' + wait + '장 남았습니다.' : bad ? '캡션이 없는 그림이 ' + bad + '장 있습니다. 캡션 단계에서 적거나 빼 주세요.' : '✓ 그림 ' + all.length + '장 · 캡션이 모두 있습니다.', !all.length || bad > 0);
    const short = lowMemory();
    say('memcheck', !on || !status.gpu ? 'GPU 메모리를 확인하지 못했습니다.' : (short ? '! ' : '✓ ') + 'GPU 메모리 · ' + gb(status.gpu.free_mb) + ' 비어 있음 · 약 ' + gb(NEED_MB) + ' 필요'
      + (short ? '. ANIMA 엔진이나 ComfyUI처럼 GPU를 쓰는 프로그램을 꺼 주세요.' : ''), short);
    get('prev').hidden = step === 'pics';
    get('next').hidden = step === 'train';
    get('next').textContent = step === 'pics' ? '다음: 캡션' : '다음: 학습';
    get('prev').disabled = get('next').disabled = !!sending;
    get('start').hidden = !form;
    get('start').textContent = sending ? '보내기 중단' : '학습 시작';
    get('start').disabled = sending ? sending.starting : (!all.length || !!wait || bad > 0 || !!job?.active);
    get('samplebox').hidden = !get('sampleon').checked;
    get('sample').disabled = !get('sampleon').checked;
    get('sample').placeholder = '비워 두면 첫 그림의 캡션을 씁니다';
    const where = shell.body.querySelector('[name=ltr-where]:checked').value;
    say('say', (link?.guide || 'lora_training/GUIDE.txt') + ' 파일을 읽고, '
      + (where === 'here' ? '이 PC에 Anima LoRA 학습 환경을 설치해서 NAIA와 연결해 주세요.' : 'SSH로 접속하는 내 서버(user@server)에 Anima LoRA 학습 환경을 설치해서 이 PC의 NAIA와 연결해 주세요.'));
    remember();
  }
  const gb = mb => (mb / 1024).toFixed(1) + 'GB';
  const fitting = count => !count ? 'normal' : Object.keys(PRESETS).find(name => count <= PRESETS[name].until);
  // ComfyUI 의 메모리를 비우도록 설정한 학습기(frees)는 시작할 때 비우므로 지금 모자라 보여도 된다. 예전 학습기는 그 값을 모른다
  const lowMemory = () => linked() && !!link.status.gpu && link.status.frees === false && link.status.gpu.free_mb < NEED_MB;
  /** 이 학습기에서 같은 배치로 끝까지 간 학습의 속도로 어림한다. 다른 GPU 의 값을 끌어오지 않는다. */
  function guess(steps) {
    const done = past.find(item => item.state === 'finished' && item.seconds && item.steps && !item.name.startsWith('selftest_') && (item.settings?.batch || 2) === setting('batch'));
    if (!done) return '예상 시간은 이 학습기에서 한 번 학습한 뒤부터 보여 드립니다.';
    return '지난 학습의 속도로 약 ' + Math.max(1, Math.round(steps * done.seconds / done.steps / 60)) + '분';
  }
  function go(name) {
    place = ''; step = name;
    refresh();
    get('scroll').scrollTop = 0;
    if (name === 'train' && linked() && !job?.active) recheck();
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
    auto = !name;
    for (const key in DEFAULTS) show(key, key === 'repeats' && name ? PRESETS[name].repeats : DEFAULTS[key]);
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
    const fit = fitting(count);
    get('more').textContent = '자세한 값 바꾸기' + (edited.length ? ' · 바꾼 값 ' + edited.length + '개' : '');
    get('openbox').hidden = link?.kind !== 'local' || !knows('batch');
    get('fit').textContent = [
      !count ? '그림을 넣으면 장수에 맞춰 고릅니다.' : auto ? '그림 ' + count + '장에 맞춰 ' + PRESETS[fit].label + '으로 골랐습니다.' : '그림이 ' + count + '장이면 ' + PRESETS[fit].label + '이 알맞습니다.',
      !now && '지금은 직접 고친 값입니다.',
      setting('batch') > 2 && '배치를 3 이상으로 하면 GPU 메모리를 더 씁니다. 모자라면 학습이 도중에 멈춥니다.',
      !knows('batch') && '연결된 학습기가 이전 판이라 배치와 학습률, 랭크 같은 나머지 값은 기본값으로 학습합니다. ' + (link.kind === 'local' ? '학습 서버가 꺼진 뒤(쓰지 않으면 10분) 다시 연결하면 새 판으로 바뀝니다.' : '그 컴퓨터의 학습기를 새 판으로 다시 설치하면 조정할 수 있습니다.'),
      linked() && link.status.publishes === false && '이 학습기에는 ComfyUI의 LoRA 폴더가 지정되어 있지 않아 결과가 학습기 폴더에만 남습니다.',
    ].filter(Boolean).join(' ');
  }

  // ── 겹치는 태그 ──
  let more = {kept: false, removed: false, missed: false};
  function drawTags(all) {
    const count = pick => {
      const found = new Map();
      for (const row of all) if (row.typed == null) for (const tag of new Set(row[pick] || [])) {
        const key = low(tag);
        found.set(key, {tag, n: (found.get(key)?.n || 0) + 1});
      }
      return found;
    };
    const lost = new Set(all.flatMap(row => row.typed == null ? (row.missed || []).map(low) : []));      // 이것은 한 장뿐이어도 따로 보여 준다
    const lists = [['kept', 'tags', cut, 'is-cut'], ['removed', 'removed', keep, 'is-keep'], ['missed', 'missed', keep, 'is-keep']];
    for (const [box, pick, pins, on] of lists) {
      const found = count(pick), rest = [...found].filter(([key, {n}]) => box === 'missed' || !lost.has(key) && (n > 1 || pins.has(key))).sort((a, b) => b[1].n - a[1].n);
      // 지금 그림에 없는 핀도 보여 준다 - 나중에 넣는 그림에도 걸리므로 풀 수 있어야 한다
      for (const key of pins) if (!found.has(key) && box !== 'missed') rest.push([key, {tag: key, n: 0}]);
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
      get(box).hidden = !rest.length;
      get(box + 'box').hidden = !rest.length || !!place || step !== 'caps';
    }
    get('cutall').hidden = !everywhere(all).length;
    get('pinbox').hidden = !cut.size && !keep.size;
    get('pins').textContent = '뺀 태그 ' + cut.size + '개, 되살린 태그 ' + keep.size + '개. 나중에 넣는 그림에도 똑같이 적용합니다.';
    const unknown = all.filter(row => row.basis === 'final' && row.typed == null).length;
    get('unknown').hidden = place || step !== 'caps' || !unknown;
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
    row.text.oninput = () => { row.typed = row.text.value; drawCaption(row, true); keep_.row(row); refresh(); };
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
    row.undo = button('되돌리기', '직접 고친 내용을 버리고 자동 캡션으로 돌아갑니다', () => { if (sending) return; row.typed = null; keep_.row(row); drawCaption(row); refresh(); });
    foot.append(name, row.undo, button('복사', '캡션을 복사합니다', () => copy(finalCaption(row), row.text)), button('빼기', '목록에서 뺍니다. 원본은 그대로입니다', () => remove(row)));
    card.append(top, row.common, row.text, foot);
    pics.appendChild(card);
    if (row.file) {
      row.thumb = document.createElement('div');
      row.thumb.className = 'ltr-thumb'; row.thumb.title = row.name;
      const small = document.createElement('img'), off = document.createElement('button');
      small.loading = 'lazy'; small.alt = row.name; small.src = row.url;
      off.type = 'button'; off.textContent = '×'; off.title = '목록에서 뺍니다. 원본은 그대로입니다'; off.setAttribute('aria-label', row.name + ' 빼기');
      off.onclick = () => remove(row);
      row.thumb.append(small, off);
      thumbs.appendChild(row.thumb);
    }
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
    thumbs.querySelector('.ltr-empty')?.remove();
    pics.querySelector('.ltr-empty')?.remove();
    if (!rows.length) {
      const none = document.createElement('div');
      none.className = 'ltr-empty'; none.textContent = '그림을 고르면 캡션이 여기에 나옵니다.';
      pics.appendChild(none);
    }
    if (images().length) return;
    const empty = document.createElement('button');
    empty.type = 'button'; empty.className = 'ltr-empty';
    empty.textContent = '그림을 여기에 놓거나 눌러서 고르세요.\nPNG · WebP · JPEG, 최대 500장입니다. 같은 이름의 TXT가 있으면 캡션으로 씁니다.';
    empty.style.whiteSpace = 'pre-line';
    empty.onclick = () => files.click();
    thumbs.appendChild(empty);
  }
  function remove(row) {
    if (sending) return;
    rows = rows.filter(item => item !== row);
    row.gone = true;
    row.card.remove();
    row.thumb?.remove();
    keep_.drop(row);
    if (row.url) win.URL.revokeObjectURL(row.url);
    drawEmpty(); refresh();
  }
  async function copy(text, field) {
    try { await win.navigator.clipboard.writeText(text); showToast('복사했습니다.', 'success'); }
    catch { field?.select?.(); showToast('복사가 차단되었습니다. 글을 직접 선택해 복사해 주세요.', 'error'); }
  }

  // ── 그림과 캡션 ──
  function put(item) {
    const row = {id: Date.now().toString(36) + '-' + Math.random().toString(36).slice(2, 10), at: Date.now() * 1000 + ++seq % 1000, raw: '', tags: [], removed: [], missed: [], typed: null, basis: '', error: '', wait: true, ...item};
    rows.push(row);
    for (const box of row.file ? [pics, thumbs] : [pics]) box.querySelector('.ltr-empty')?.remove();
    drawRow(row);
    keep_.row(row, true);
    return row;
  }
  /** 넣은 그림 수를 돌려준다. */
  async function add(items) {
    await restored;                                   // 전에 고른 그림을 먼저 되살려야 같은 그림을 두 번 넣지 않는다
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
      else if (mate) Object.assign(mate, {given: text.trim().split(/\s+/).join(' '), typed: null, wait: true}), keep_.row(mate);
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
      if (!row.gone) { keep_.row(row); drawCaption(row); refresh(); }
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
    row.missed = (made.missed || []).filter(tag => !have.has(low(tag)));
  }
  const fromFiles = list => add(Array.from(list, file => ({name: file.name, file, key: [file.name, file.size, file.lastModified].join('|')})));
  /** History 창이 고른 그림 [{name, url}] 을 넘긴다. */
  async function addFromHistory(list) {
    if (sending) { showToast('학습할 그림을 보내는 중에는 넣을 수 없습니다.', 'error'); return; }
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
    const added = await add(items), had = items.length - added;
    if (added) {
      if (place === 'setup') place = '';
      if (!place && step === 'train' && !job?.active) step = 'pics';
      refresh();
    }
    showToast([added ? '학습 그림에 ' + added + '장을 넣었습니다. 모두 ' + images().length + '장입니다.' : '새로 넣은 그림이 없습니다.', had && !sending && had + '장은 이미 있거나 자리가 없습니다.',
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
    if (busy) return false;
    busy = true;
    say(show, body.address ? '연결하는 중입니다.' : '학습기를 깨우는 중입니다.');
    refresh();
    let ok = false;
    try {
      const result = await ask('link', {method: 'POST', body});
      if (link?.id !== result.id) past = [];
      link = {...link, linked: true, ...result};
      // 창을 닫아 둔 사이 끝난 학습이면 한 번 더 물어 결과를 보여 준다. 다른 학습기로 바꿨으면 버린다
      job = result.status.active || (job?.link === result.id ? job : null);
      if (job) job.link = result.id;
      place = ''; ok = true; trouble = ''; misses = 0;
      say(show, '');
    } catch (error) {
      if (link) link.status = null;
      trouble = error.message;
      say(show, error.message, true);
    }
    get('key').value = '';
    busy = false;
    refresh();
    if (ok) await loadPast();
    if (job?.active) watch();
    return ok;
  }
  /** [연결 종료] - 고른 그림과 캡션은 그대로 둔다. */
  async function unlink() {
    if (busy || sending) return;
    busy = true;
    refresh();
    const going = !!job?.active;
    try {
      link = await ask('link' + (link.id ? '?link=' + link.id : ''), {method: 'DELETE'});
      job = null; past = []; trouble = '';
      win.clearTimeout(timer);
      drawPast();
      say('status', '');
      showToast('학습기와 연결을 종료했습니다.' + (going ? ' 진행 중인 학습은 학습기에서 계속됩니다.' : ''), 'success');
    } catch (error) { say('status', error.message, true); }
    busy = false;
    refresh();
    if (!link.linked && step === 'train') go('train');
  }
  /** 빈 GPU 메모리를 다시 읽는다. */
  async function recheck() {
    if (busy || sending || !linked()) return;
    const id = link.id;
    get('recheck').disabled = true;
    try {
      const result = await ask('link', {method: 'POST', body: {}});
      if (link.id !== id) { refresh(); return; }
      if (result.id !== id) { await connect({}, 'status'); return; }
      link = {...link, ...result};
      if (result.status.active && !job?.active) { job = result.status.active; job.link = id; watch(); }
      say('status', '');
    } catch (error) {
      if (error.code === 'not_linked') { await look(); return; }
      say('status', error.message, true);
    }
    refresh();
  }
  async function loadPast() {
    const id = link.id;
    try { const answer = await ask('jobs?link=' + id); if (link.id === id) past = answer.jobs || []; } catch { return; }      // 없어도 학습은 된다
    drawPast();
    refresh();
  }
  function drawPast() {
    get('pastlist').replaceChildren(...past.filter(item => !item.active && !item.name.startsWith('selftest_')).slice(0, 5).map(item => {
      const line = document.createElement('div'), name = document.createElement('span'), info = document.createElement('span');
      line.className = 'ltr-row'; info.className = 'ltr-note';
      name.textContent = item.name;
      info.textContent = new Date(item.created * 1000).toLocaleDateString('ko-KR', {month: 'long', day: 'numeric'}) + ' · ' + (JOB_TEXT[item.state] || item.state);
      line.append(name, info);
      if (item.files?.length) {
        const take = document.createElement('button');
        take.type = 'button'; take.className = 'ltr-link';
        take.textContent = link.kind === 'local' ? '결과 폴더 열기' : '이 PC로 받기';
        take.onclick = () => takeResult(item, take);
        line.append(take);
      }
      return line;
    }));
    past = past.filter(item => !item.active);
  }
  async function look() {
    if (sending) { pollInstall(); return; }
    await restored;
    try {
      const [now, going] = await Promise.all([ask('link'), ask('install/status').catch(() => ({}))]);
      link = {...link, ...now}; install = going.install || install;
    } catch (error) { say('linkstatus', error.message, true); refresh(); return; }
    if (isInstalling()) { place = 'install'; refresh(); drawInstall(); pollInstall(); if (job?.active) watch(); }
    else if (!link.linked && ['failed', 'lost'].includes(install?.state)) { place = 'install'; refresh(); drawInstall(); }      // 창을 닫아 둔 사이 실패했다
    else if (link.linked) { place = ''; refresh(); await connect({}, 'status'); }
    else if (rows.length && !place) refresh();
    else openSetup();
  }

  // ── 설치 ── 이 PC 에 한 번. 실제 설치는 별도 프로세스가 하고, 여기서는 묻고 보여 주기만 한다
  const isInstalling = () => install?.state === 'running';
  function openSetup() {
    if (isInstalling()) { place = 'install'; refresh(); drawInstall(); pollInstall(); return; }
    place = 'setup';
    say('linkstatus', '');
    if (link?.last && !get('address').value) { get('address').value = link.last; get('address').oninput(); }      // 종료한 곳에 다시 잇기 쉽게
    refresh();
    get('scroll').scrollTop = 0;
    loadPlan();
  }
  let planned = 0;
  async function loadPlan() {
    const turn = ++planned, comfy = get('comfy').value.trim();
    plan = null;
    drawPlan('이 PC를 확인하는 중입니다.');
    try {
      const answer = await ask('install?' + new URLSearchParams({comfy}));
      if (turn !== planned) return;
      plan = answer.plan; plan.asked = comfy; install = answer.install;
      drawPlan();
    } catch (error) { if (turn === planned) drawPlan(error.message, true); }
  }
  function mark(parent, sign, text, note = '') {
    const line = document.createElement('div'), head = document.createElement('span'), tail = document.createElement('span');
    head.textContent = sign + ' '; head.className = sign === '✓' ? 'ltr-ok' : sign === '○' ? 'ltr-note' : 'ltr-warn';
    tail.className = 'ltr-note'; tail.textContent = note && ' · ' + note;
    line.append(head, text, tail);
    parent.append(line);
  }
  function drawPlan(note = '', error = false) {
    const box = get('plan'), blocked = plan?.problems.length > 0;
    box.replaceChildren();
    if (plan) {
      if (plan.gpu) mark(box, plan.problems.includes('small_gpu') ? '!' : '✓', plan.gpu.name.replace('NVIDIA GeForce ', ''), '전체 ' + Math.round(plan.gpu.total_mb / 1024) + 'GB');
      if (plan.source === 'engine') mark(box, '✓', 'NAIA의 ANIMA 엔진', '학습에 함께 씁니다');
      if (plan.source === 'comfy') mark(box, '✓', 'ComfyUI', plan.comfy);
      if (!plan.source) mark(box, '!', 'ANIMA 엔진이 없습니다', '먼저 설치해 주세요. 쓰던 ComfyUI가 있으면 아래에서 고를 수 있습니다');
      if (plan.source && !plan.ready) {
        mark(box, plan.problems.includes('disk') ? '!' : '✓', '디스크', '약 ' + plan.need_gb + 'GB를 씁니다 · ' + plan.free_gb + 'GB 비어 있음');
        for (const model of plan.missing) mark(box, '↓', model.name, model.gb.toFixed(1) + 'GB를 받습니다');
      }
      if (plan.ready) mark(box, '✓', '학습기가 설치되어 있습니다');
      note ||= blocked ? plan.problems.map(key => PROBLEM_TEXT[key]).join(' ') : plan.ready || !plan.source ? '' : '엔진과 ComfyUI의 패키지는 바꾸지 않습니다.';
    }
    say('installnote', note, error || blocked);
    const can = !!plan?.source && !plan.ready && !blocked;
    get('install').hidden = !can;
    get('installform').hidden = !can || !plan.missing.length;
    get('local').hidden = !plan?.ready;
    get('engine').hidden = !plan || !!plan.source || plan.ready || !openEngine;
    get('replan').hidden = !plan && !error;
    get('other').hidden = !!plan?.ready;
  }
  async function startInstall() {
    if (plan.missing.length && !get('license').checked) { say('installnote', '모델의 라이선스를 확인해 주세요.', true); get('license').focus(); return; }
    get('install').disabled = true;
    try {
      install = (await ask('install', {method: 'POST', body: {comfy: plan.asked, license: get('license').checked}})).install;
      place = 'install';
      refresh(); drawInstall(); pollInstall();
    } catch (error) { say('installnote', error.message, true); }
    get('install').disabled = false;
  }
  function drawInstall() {
    const box = get('stages'), now = STAGES().indexOf(install.stage), state = install.state, whole = state === 'done';
    box.replaceChildren();
    STAGES().forEach((key, index) => {
      if (key === 'models' && whole && !plan?.missing.length) return;
      const count = key === 'models' && index === now && install.total ? (install.done / 1024 ** 3).toFixed(1) + ' / ' + (install.total / 1024 ** 3).toFixed(1) + 'GB' : '';
      mark(box, whole || index < now ? '✓' : index > now ? '○' : state === 'running' ? '…' : '!', STAGE_TEXT[key], count);
      if (!count) return;
      const bar = document.createElement('div'), fill = document.createElement('div');
      bar.className = 'ltr-bar'; fill.style.width = install.done / install.total * 100 + '%';
      bar.append(fill); box.append(bar);
    });
    say('insttitle', {running: '이 PC에 설치하고 있습니다', done: '설치가 끝났습니다', canceled: '설치를 중단했습니다', lost: '설치가 중간에 끊겼습니다'}[state] || '설치하지 못했습니다', state === 'failed');
    say('insttext', state === 'running' ? '이 창을 닫아도 설치는 계속됩니다. 기다리는 동안 그림을 골라 두셔도 됩니다.'
      : whole ? (trouble || '이제 그림을 고르면 됩니다. 짧게 시험하면 이 PC에서 학습이 되는지 먼저 확인할 수 있습니다. GPU를 쓰므로 ComfyUI는 잠시 꺼 두세요.')
        : (state === 'failed' ? install.error + '\n자세한 기록: ' + install.log + '\n' : '') + '받은 모델은 남아 있어 다시 설치하면 이어서 받습니다.', state === 'failed' || whole && !!trouble);
    get('insttext').style.whiteSpace = 'pre-line';
    get('instgo').hidden = state === 'running';
    get('instgo').textContent = !whole ? '다시 설치' : linked() ? '그림 고르기' : '이 PC에 연결';
    get('test').hidden = !whole || !linked();
    get('instpics').hidden = whole;
    get('cancel').hidden = state !== 'running';
    refresh();
  }
  const STAGES = () => install?.stages || Object.keys(STAGE_TEXT);
  function pollInstall(held = false) {
    win.clearTimeout(installTimer);
    if (!isInstalling() && !held || !shell.isOpen()) return;
    installTimer = win.setTimeout(async () => {
      try { install = (await ask('install/status')).install; } catch { /* 다음 번에 다시 묻는다 */ }
      if (isInstalling() || sending) { drawInstall(); pollInstall(true); return; }      // 그림을 보내는 중에 연결을 바꾸면 보내던 것이 끊긴다
      if (install.state === 'done') await useLocal();
      else if (!place) { place = 'install'; }
      drawInstall();
    }, 1000);
  }
  /** 설치가 끝났다 - 이 PC 의 학습기로 연결하고, 그림을 고르던 중이면 그 자리에 둔다. */
  async function useLocal() {
    const was = place;
    trouble = '';
    const ok = await connect({address: ''}, 'status');
    if (was || !ok) place = 'install';
    else showToast('학습기 설치가 끝났습니다.', 'success');
  }
  async function selftest() {
    get('test').disabled = true;
    say('insttext', '시험을 시작하는 중입니다.');
    try {
      job = (await ask('selftest?link=' + link.id, {method: 'POST', body: {}})).job;
      job.link = link.id;
      go('train');
      watch();
    } catch (error) { say('insttext', error.message, true); }
    get('test').disabled = false;
  }

  // ── 학습 ──
  async function start() {
    if (sending) { sending.abort(); return; }
    if (lowMemory()) await recheck();                 // 방금 끈 프로그램이 있을 수 있다. 그래도 모자라면 그림을 보내지 않는다
    if (lowMemory()) { say('status', 'GPU 메모리가 모자랍니다. GPU를 쓰는 프로그램을 끄고 다시 눌러 주세요.', true); return; }
    if (sending || !linked() || get('start').disabled) return;      // 다시 확인하는 사이 그림을 빼거나 연결이 바뀌었을 수 있다 - 보낼 것은 여기서부터 읽는다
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
      say('status', '');
      get('scroll').scrollTop = 0;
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
  async function takeResult(item = job, button = get('result')) {
    const at = new URLSearchParams({name: item.name, link: link.id});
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
  // 되돌릴 수 없으므로 한 번 더 누르게 한다
  let sure = '', sureTimer = 0;                          // 확인을 받고 있는 학습(link|name) - 다른 학습으로 넘어가지 않는다
  const jobKey = () => job ? job.link + '|' + job.name : '';
  async function stop() {
    const button = get('stop'), asked = job;
    win.clearTimeout(sureTimer);
    if (sure !== jobKey()) {
      sure = jobKey();
      sureTimer = win.setTimeout(() => { sure = ''; refresh(); }, 4000);
      refresh();
      return;
    }
    sure = '';
    button.disabled = true;
    refresh();
    try {
      const now = (await ask('stop?' + new URLSearchParams({name: asked.name, link: asked.link}), {method: 'POST', body: {}})).job;
      if (job === asked) job = {...now, link: asked.link};
    } catch (error) { say('status', error.message, true); }
    button.disabled = false;
    watch();
  }
  // 학습 중일 때만 묻는다 - 끝난 뒤에도 물으면 학습 서버가 스스로 꺼지지 못한다
  let misses = 0;
  async function watch() {
    win.clearTimeout(timer);
    refresh();
    if (job && !job.active && link?.id === job.link && !past.some(item => item.name === job.name)) { past = [job, ...past]; drawPast(); }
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
        if (['link_changed', 'not_linked', 'not_found'].includes(error.code)) {             // 더 물으면 새 학습기가 꺼지지 못한다
          job = null;
          if (error.code !== 'not_found' && shell.isOpen()) { look(); return; }              // 다른 탭에서 연결을 바꿨다 - 지금 연결을 다시 읽는다
        }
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
  let drawn = '';
  function drawRun(on) {
    const test = job.name.startsWith('selftest_'), got = !job.active && job.files?.length > 0 && on && job.link === link.id;
    get('jobname').textContent = test ? '짧은 시험' : job.name;
    const percent = job.steps ? job.step / job.steps * 100 : 0;
    const left = job.eta_sec != null && job.step ? ' · 약 ' + Math.max(1, Math.round(job.eta_sec / 60)) + '분 남음' : '';
    get('jobtext').textContent = (misses > 1 ? '학습기와 연결이 끊겨 다시 연결하는 중입니다. 학습은 계속되고 있을 수 있습니다.' : {
      preparing: preparing(job.prep), stopping: '멈추고 저장하는 중입니다.',
      training: job.epoch + ' / ' + job.epochs + ' 에폭 · ' + Math.floor(percent) + '%' + left,
      finished: test ? '시험이 끝났습니다. 이 학습기로 학습할 수 있습니다.' : '학습이 끝났습니다.' + (job.error ? ' ' + job.error + ' 결과는 학습기 폴더의 runs/' + job.name + '/output에 있습니다.' : job.published ? ' ' + (link?.kind === 'local' ? 'LoRA 목록에서 바로 쓸 수 있습니다.' : '서버의 ComfyUI loras/' + job.name + ' 폴더에 넣었습니다. 이 PC에서 쓰려면 받아 주세요.') : ' 결과는 학습기 폴더의 runs/' + job.name + '/output에 있습니다.'),
      stopped: '중지했습니다.' + (job.published ? ' 지금까지의 LoRA를 ComfyUI의 loras/' + job.name + ' 폴더에 넣었습니다.' : ''),
    }[job.state] || '학습에 실패했습니다. ' + (job.error || ''));
    get('jobtext').toggleAttribute('data-error', !!job.error || misses > 1);
    get('jobbar').hidden = !job.active;
    get('jobbar').firstElementChild.style.width = percent + '%';
    get('jobhint').textContent = job.active ? '창을 닫거나 NAIA를 꺼도 학습은 계속됩니다. 중지하면 지금까지의 LoRA가 남습니다.'
      : job.state === 'finished' && !test ? '강도 0.6 · 0.8 · 1.0을 비교해 보고 고르세요.' : '';
    get('monitor').hidden = !on;
    get('stop').hidden = !on || !job.active || job.state === 'stopping';
    get('stop').textContent = sure && sure === jobKey() ? '한 번 더 누르면 중지합니다' : '학습 중지';
    get('fresh').hidden = job.active;
    get('result').hidden = !got || test;
    get('result').textContent = link?.kind === 'local' ? '결과 폴더 열기' : '이 PC로 받기';
    const list = job.samples || [], key = job.link + '|' + job.name + '|' + list.map(item => item.name).join('|');
    if (key === drawn || !on) return;                 // 같은 그림을 다시 부르면 꺼지려는 학습기를 붙잡는다
    drawn = key;
    get('samples').replaceChildren(...list.map(item => {
      const box = document.createElement('figure'), picture = document.createElement('img'), text = document.createElement('figcaption');
      picture.alt = text.textContent = item.epoch ? item.epoch + ' 에폭' : '학습 전';
      picture.src = API + 'sample?' + new URLSearchParams({name: job.name, file: item.name, link: job.link});
      box.append(picture, text);
      return box;
    }));
  }

  files.onchange = () => { fromFiles(files.files); files.value = ''; };
  get('pick').onclick = () => files.click();
  get('history').hidden = !pickHistory;
  get('history').onclick = () => pickHistory?.();
  for (const box of [pics, thumbs]) {
    box.ondragover = event => { event.preventDefault(); event.stopPropagation(); box.classList.add('is-over'); };
    box.ondragleave = () => box.classList.remove('is-over');
    box.ondrop = event => {
      event.preventDefault(); event.stopPropagation();
      box.classList.remove('is-over');
      fromFiles(event.dataTransfer.files);
    };
  }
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
    get(key).oninput = () => { auto = false; refresh(); };
    get(key).onchange = () => { auto = false; show(key, setting(key)); refresh(); };      // 범위를 벗어난 값은 실제로 쓸 값으로 바꿔 보여 준다
  }
  for (const name in PRESETS) get(name).onclick = () => preset(name);
  get('reset').onclick = () => preset('');
  get('result').onclick = () => takeResult();
  get('stop').onclick = stop;
  get('fresh').onclick = () => { job = null; drawn = ''; get('name').value = ''; go('pics'); };
  get('recheck').onclick = recheck;
  get('topics').onclick = () => go('pics');
  get('tocaps').onclick = () => go('caps');
  get('totrain').onclick = () => go('train');
  get('prev').onclick = () => go(step === 'train' ? 'caps' : 'pics');
  get('next').onclick = () => go(step === 'pics' ? 'caps' : 'train');
  get('install').onclick = startInstall;
  // 살펴본 폴더와 적힌 폴더가 다르면 설치하지 못하게 한다
  get('comfy').oninput = () => { planned += 1; plan = null; drawPlan('폴더를 적은 뒤 [확인]을 눌러 주세요. 비워 두면 ANIMA 엔진으로 설치합니다.'); };
  get('license').onchange = () => drawPlan();
  get('replan').onclick = get('comfycheck').onclick = loadPlan;
  get('engine').onclick = () => { shell.collapse(); openEngine(); };
  get('later').onclick = get('instpics').onclick = () => go('pics');
  get('needgo').onclick = () => link?.linked ? connect({}, 'status') : openSetup();
  get('instgo').onclick = async () => {
    if (install.state !== 'done') { install = null; openSetup(); }
    else if (linked()) go('pics');
    else { await useLocal(); drawInstall(); }
  };
  get('test').onclick = selftest;
  get('cancel').onclick = async () => {
    get('cancel').disabled = true;
    try { install = (await ask('install/cancel', {method: 'POST', body: {}})).install; say('insttext', '중단하는 중입니다.'); } catch (error) { say('insttext', error.message, true); }
    get('cancel').disabled = false;
  };
  get('name').oninput = get('openfolder').onchange = () => remember();
  get('sampleon').onchange = get('sample').oninput = refresh;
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
  get('relink').onclick = openSetup;
  get('unlink').onclick = unlink;
  get('sendon').onchange = event => {
    sendChoice = event.target.checked ? '1' : '0';
    try { win.localStorage.setItem(SEND_KEY, sendChoice); } catch { showToast('이 브라우저에 설정을 저장하지 못했습니다. 새로고침하면 처음 상태로 돌아갑니다.', 'error'); }
    drawSend();
  };
  get('monitor').onclick = get('pastview').onclick = () => openMonitor();
  get('start').onclick = start;
  shell.el.addEventListener('keydown', event => {
    if (event.key === 'Escape') { event.preventDefault(); shell.close(); }
  });

  // ── 고른 것을 남긴다 ──
  let remembered = 0, kept = '';
  function remember() {
    if (remembered || !ready) return;
    remembered = win.setTimeout(saveForm, 400) || 0;
  }
  function saveForm() {
    win.clearTimeout(remembered);
    remembered = 0;
    const now = formNow(), text = JSON.stringify(now);
    if (text === kept) return;                        // 진행률을 다시 그린 것뿐이다 - 다른 탭이 고친 값을 덮지 않는다
    kept = text;
    keep_.form(now);
  }
  win.addEventListener('pagehide', () => { if (remembered) saveForm(); });
  const formNow = () => ({step, auto, cut: [...cut], keep: [...keep], fields: Object.fromEntries(['name', 'common', 'sample', ...Object.keys(DEFAULTS)].map(key => [key, get(key).value])),
        checks: Object.fromEntries(['sampleon', 'openfolder'].map(key => [key, get(key).checked]))});
  let ready = false;
  shell.body.inert = true;                            // 되살리는 동안(보통 눈에 띄지 않는다) 적은 것이 옛 값으로 덮이지 않게
  const restored = Promise.race([keep_.load(), new Promise((_, late) => { win.setTimeout(late, 4000); })]).then(({rows: saved, form}) => {
    if (form) {
      for (const [key, value] of Object.entries(form.fields || {})) get(key).value = value;
      for (const [key, value] of Object.entries(form.checks || {})) get(key).checked = value;
      for (const tag of form.cut || []) cut.add(tag);
      for (const tag of form.keep || []) keep.add(tag);
      auto = form.auto !== false;
      step = ['pics', 'caps', 'train'].includes(form.step) ? form.step : 'pics';
    }
    for (const row of saved) { rows.push(row); drawRow(row); }
    ready = true; kept = JSON.stringify(formNow());
    if (!saved.length && !form) return;
    drawEmpty(); refresh();
    if (rows.some(row => row.wait)) work();
  }).catch(() => { ready = true; }).finally(() => { shell.body.inert = false; });

  function open() {
    const already = shell.isOpen();
    shell.open();
    shell.expand();
    shell.bringIntoView();
    win.addEventListener('resize', shell.bringIntoView);
    drawSend();
    onStateChange();
    autotag();
    if (!already) look();
  }
  drawEmpty();
  refresh();
  return {open, addFromHistory, close: shell.close, isOpen: shell.isOpen,
    toggle: () => shell.isOpen() && !shell.isCollapsed() ? shell.close() : open()};
}

/** 고른 그림과 설정을 이 브라우저에 남긴다. 못 남겨도(비공개 창 · 공간 부족) 창은 그대로 쓸 수 있다. */
function createKeep(win, failed) {
  const nothing = {row() {}, drop() {}, form() {}, load: async () => ({rows: [], form: null})};
  if (!win.indexedDB) return nothing;
  const opened = new Promise((resolve, reject) => {
    const request = win.indexedDB.open('naia-lora-train', 1);
    request.onupgradeneeded = () => { request.result.createObjectStore('rows', {keyPath: 'id'}); request.result.createObjectStore('form'); };
    request.onsuccess = () => { request.result.onversionchange = () => request.result.close(); resolve(request.result); };
    request.onerror = request.onblocked = () => reject(request.error);
  });
  opened.catch(() => {});
  const FIELDS = ['id', 'at', 'name', 'key', 'source', 'file', 'data', 'given', 'raw', 'tags', 'removed', 'missed', 'typed', 'basis', 'error', 'wait'];
  let told = false;
  const lost = error => { console.warn('LoRA picks not kept', error); if (!told) { told = true; failed(); } };
  const write = async (store, act) => {
    try {
      const change = (await opened).transaction(store, 'readwrite');
      change.onabort = () => lost(change.error);      // 공간 부족은 여기로 온다
      act(change.objectStore(store));
    } catch (error) { lost(error); }
  };
  const all = async (store, act) => { const base = await opened; return new Promise((resolve, reject) => { const request = act(base.transaction(store).objectStore(store)); request.onsuccess = () => resolve(request.result); request.onerror = () => reject(request.error); }); };
  return {
    // 새로 넣은 것이 아니면 아직 있을 때만 고친다 - 다른 탭에서 뺀 그림이 되살아나지 않게
    row: (row, fresh = false) => {
      if (row.gone) return;
      write('rows', box => {
        const put = () => box.put(Object.fromEntries(FIELDS.filter(key => row[key] !== undefined).map(key => [key, row[key]])));
        if (fresh) { put(); return; }
        const had = box.getKey(row.id);
        had.onsuccess = () => { if (had.result !== undefined) put(); };
      });
    },
    drop: row => write('rows', box => box.delete(row.id)),
    form: value => write('form', box => box.put(value, 'form')),
    async load() {
      const [rows, form] = await Promise.all([all('rows', box => box.getAll()), all('form', box => box.get('form'))]);
      return {rows: rows.sort((a, b) => a.at - b.at), form};
    },
  };
}
