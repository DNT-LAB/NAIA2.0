// [자동화 / 고급 기능] > [LoRA 학습 태그 정제]. 캡션은 이 창과 브라우저 다운로드에만 남는다.
import {createDraggablePanel} from './draggablePanel.mjs?v=20260926-childalign';

const API = '/api/lora-train/';
const TYPES = {png: 'image/png', jpg: 'image/jpeg', jpeg: 'image/jpeg', webp: 'image/webp'};
const STYLE = `
.dragpanel.ltc-win {max-width:calc(100vw - 16px);max-height:calc(100vh - 16px)}
.ltc-win .dragpanel-body {padding:12px 14px;gap:10px;font-size:12px;color:var(--text-primary)}
.ltc-win .dragpanel-body > * {flex-shrink:0}
.ltc-win .dragpanel-body [hidden] {display:none!important}
.ltc-win .tagsearch-act {font:inherit;height:29px;padding:0 10px}
.ltc-win .tagsearch-act:disabled {opacity:.45;cursor:default}
.ltc-win .ltc-row {display:flex;flex-wrap:wrap;gap:6px;align-items:center}
.ltc-win .ltc-row strong {margin-right:auto;font-size:12px}
.ltc-win .ltc-note {color:var(--text-muted);line-height:1.5;overflow-wrap:anywhere}
.ltc-win button.ltc-drop {height:auto;padding:12px 6px;border-style:dashed;font-size:13px;font-weight:600}
.ltc-win .ltc-drop span {display:block;font-size:11px;font-weight:400;margin-top:4px}
.ltc-win .ltc-drop.is-over {background:rgba(96,120,255,.4)}
.ltc-win textarea.tagsearch-input {resize:none;box-sizing:border-box;font-size:13px;line-height:1.5;padding:8px 10px;height:78px}
.ltc-win textarea[data-output] {flex:1 0 85px;background:rgba(96,120,255,.06)}
.ltc-win select.tagsearch-input {min-width:0;max-width:100%;background:var(--bg-panel,#202432);color:var(--text-primary)}
.ltc-win [data-status][data-error] {color:#ffb5a9}
.ltc-win [data-run] {font-weight:650;border-color:var(--accent-blue,#819dff)}
`;

export function createLoraTrainCheckPanel({document, window: win, showToast, onStateChange = () => {},
  createPanel = options => createDraggablePanel({document, window: win, ...options})}) {
  const style = document.createElement('style');
  style.textContent = STYLE;
  document.head.appendChild(style);
  let rows = [], job = null;
  const shell = createPanel({
    title: '[T] LoRA 학습 태그 정제', variant: 'ltc-win', storageKey: 'lora-captions',
    width: Math.min(490, win.innerWidth - 16), minWidth: 300, maxWidth: 850,
    height: Math.min(556, win.innerHeight - 36), minHeight: 295, resizable: true,
    onClose() { win.removeEventListener('resize', shell.bringIntoView); cancel(); onStateChange(); },
  });
  shell.body.innerHTML = `
    <div class="ltc-note">그림에 기록된 긍정 프롬프트에서 Danbooru general 태그만 남깁니다. 작가·캐릭터·작품 이름과 가중치는 뺍니다.</div>
    <input type="file" accept=".png,.webp,.jpg,.jpeg,.txt" multiple data-files hidden>
    <button type="button" class="tagsearch-act ltc-drop" data-pick>파일 선택 또는 여기에 놓기
      <span class="ltc-note">PNG · WebP · JPEG · TXT　최대 500개</span></button>
    <div class="ltc-row"><strong>직접 입력</strong>
      <button type="button" class="tagsearch-act" data-latest>최근 생성 결과</button>
      <button type="button" class="tagsearch-act" data-run>태그 정제</button></div>
    <textarea class="tagsearch-input" data-input spellcheck="false" maxlength="65536"
      aria-label="긍정 프롬프트" placeholder="쉼표로 구분한 태그를 붙여 넣으세요."></textarea>
    <div class="ltc-note" role="status" data-status></div>
    <select class="tagsearch-input" data-list aria-label="파일별 정제 결과" hidden></select>
    <div class="ltc-row"><strong data-count>학습용 캡션</strong>
      <button type="button" class="tagsearch-act" data-copy>복사</button>
      <button type="button" class="tagsearch-act" data-save>TXT 저장</button>
      <button type="button" class="tagsearch-act" data-zip hidden>전체 ZIP</button></div>
    <textarea class="tagsearch-input" data-output spellcheck="false" readonly
      aria-label="학습용 캡션" placeholder="정제한 태그가 여기에 표시됩니다."></textarea>
    <div class="ltc-note">원본은 바꾸지 않습니다. 그림과 같은 이름의 TXT 파일을 그림 옆에 두세요.</div>`;

  const get = key => shell.body.querySelector('[data-' + key + ']');
  const input = get('input'), output = get('output'), list = get('list'), files = get('files');
  const valid = () => rows.filter(row => row.caption);
  const selected = () => rows[list.selectedIndex] || rows[0];
  function status(text, error = false) {
    get('status').textContent = text;
    get('status').toggleAttribute('data-error', error);
  }
  function refresh() {
    const row = selected();
    output.value = row?.caption || '';
    get('count').textContent = '학습용 캡션' + (row?.count ? ' · ' + row.count + '개' : '');
    get('copy').disabled = get('save').disabled = !row?.caption || !!job;
    get('zip').hidden = rows.length < 2 || !valid().length;
    get('zip').disabled = list.disabled = input.disabled = get('latest').disabled = get('pick').disabled = !!job;
    get('run').textContent = job ? '중단' : '태그 정제';
    get('run').disabled = !job && !input.value.trim();
    if (!job) {
      const ok = valid();
      const duplicates = new Set(ok.map(item => stem(item.name).normalize('NFC').toLowerCase())).size < ok.length;
      const summary = rows.length > 1 ? '성공 ' + ok.length + '개 · 제외 ' + (rows.length - ok.length) + '개' : '';
      status(row?.error || (summary || row?.name || '그림을 선택하거나 직접 입력하세요.')
        + (duplicates ? ' · 동명 캡션은 ZIP의 별도 폴더로 나눕니다.' : ''), !!row?.error);
    }
  }
  function reset() {
    rows = [];
    list.replaceChildren();
    list.hidden = true;
    refresh();
  }
  function cancel() {
    job?.abort();
    job = null;
    refresh();
  }
  function stem(name) {
    return name.replace(/\.[^.]+$/, '');
  }
  function download(blob, name) {
    const link = document.createElement('a');
    link.href = win.URL.createObjectURL(blob);
    link.download = name;
    link.click();
    win.setTimeout(() => win.URL.revokeObjectURL(link.href), 30000);
  }
  async function post(path, data, signal, type = 'application/json') {
    const response = await win.fetch(API + path, {method: 'POST', signal, cache: 'no-store',
      headers: {'Content-Type': type}, body: type === 'application/json' ? JSON.stringify(data) : data});
    if (!response.ok) {
      const info = await response.json().catch(() => ({}));
      throw new Error(info.error || '요청 실패 (' + response.status + ')');
    }
    return response;
  }
  async function processOne(item, signal) {
    if (!item.file) return (await post('caption', item.data, signal)).json();
    const file = item.file;
    const ext = file.name.split('.').pop().toLowerCase();
    if (ext === 'txt') {
      if (file.size > 262144) throw new Error('텍스트는 256 KiB까지 읽을 수 있습니다.');
      const prompt = new TextDecoder('utf-8', {fatal: true}).decode(await file.arrayBuffer());
      return (await post('caption', {prompt}, signal)).json();
    }
    if (!Object.hasOwn(TYPES, ext)) throw new Error('PNG, WebP, JPEG 또는 TXT 파일을 선택해 주세요.');
    if (file.size > 32 * 1024 * 1024) throw new Error('그림은 한 장에 32 MiB까지 읽을 수 있습니다.');
    return (await post('caption', file, signal, TYPES[ext])).json();
  }
  async function run(items) {
    if (job || !items.length) return;
    reset();
    if (items.length > 500) return status('한 번에 500개까지 선택해 주세요.', true);
    const controller = job = new AbortController();
    refresh();
    const results = [];
    // Sequential uploads keep only one image body in flight. A closed panel must ignore late responses.
    for (const item of items) {
      status('태그 정제 중　' + (results.length + 1) + ' / ' + items.length);
      try {
        const result = await processOne(item, controller.signal);
        results.push({name: item.name, ...result});
      } catch (error) {
        results.push({name: item.name, error: error.message});
      }
      if (job !== controller) return;
    }
    job = null;
    rows = results;
    for (const row of rows) {
      const option = document.createElement('option');
      option.textContent = row.name + (row.error ? ' · 제외' : ' · ' + row.count + '개');
      list.appendChild(option);
    }
    list.hidden = rows.length < 2;
    list.selectedIndex = Math.max(0, rows.findIndex(row => row.caption));
    refresh();
  }
  const runFiles = selection => run(Array.from(selection, file => ({name: file.name, file})));
  files.onchange = () => { runFiles(files.files); files.value = ''; };
  get('pick').onclick = () => files.click();
  get('pick').ondragover = event => {
    event.preventDefault();
    event.stopPropagation();
    get('pick').classList.add('is-over');
  };
  get('pick').ondragleave = () => get('pick').classList.remove('is-over');
  get('pick').ondrop = event => {
    event.preventDefault();
    event.stopPropagation();
    get('pick').classList.remove('is-over');
    runFiles(event.dataTransfer.files);
  };
  get('run').onclick = () => job ? cancel() : run([{name: 'caption.txt', data: {prompt: input.value}}]);
  get('latest').onclick = () => run([{name: 'caption.txt', data: {latest: true}}]);
  input.oninput = reset;
  list.onchange = refresh;
  get('copy').onclick = async () => {
    try { await win.navigator.clipboard.writeText(output.value); showToast?.('캡션을 복사했습니다.', 'success'); }
    catch { output.select(); status('복사가 차단되었습니다. 선택된 텍스트를 직접 복사해 주세요.', true); }
  };
  get('save').onclick = () => download(new Blob([output.value], {type: 'text/plain;charset=utf-8'}),
    stem(selected().name) + '.txt');
  get('zip').onclick = async () => {
    const controller = job = new AbortController();
    refresh();
    status('캡션을 묶는 중…');
    try {
      const items = valid().map(({name, caption}) => ({name, caption}));
      const blob = await (await post('captions.zip', {items}, controller.signal)).blob();
      if (job === controller) { job = null; refresh(); download(blob, 'captions.zip'); }
    } catch (error) {
      if (job === controller) { job = null; refresh(); status(error.message, true); }
    }
  };
  shell.el.addEventListener('keydown', event => {
    if (event.key === 'Escape') { event.preventDefault(); shell.close(); }
  });
  function open() {
    shell.open();
    shell.expand();
    shell.bringIntoView();
    win.addEventListener('resize', shell.bringIntoView);
    onStateChange();
  }
  refresh();
  return {open, close: shell.close, isOpen: shell.isOpen,
    toggle: () => shell.isOpen() && !shell.isCollapsed() ? shell.close() : open()};
}
