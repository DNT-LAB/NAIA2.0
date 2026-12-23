// [어시스턴트 도구] > [LoRA 학습]. 그림과 캡션을 준비해 학습 서버(lora_training/trainer.py)로 보낸다.
// 진행 화면은 학습 서버가 직접 띄우는 별도 페이지다 - 이 창을 닫거나 NAIA 를 꺼도 학습은 이어진다.
// 캡션만 쓸 때(복사 · TXT · ZIP)는 연결이 필요 없다.
import {createDraggablePanel} from './draggablePanel.mjs?v=20260926-childalign';

const API = '/api/lora-train/';
const TYPES = {png: 'image/png', jpg: 'image/jpeg', jpeg: 'image/jpeg', webp: 'image/webp'};
const MAX_ROWS = 500, MAX_IMAGE = 32 * 1024 * 1024, BATCH = 2;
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
.ltr-win summary {cursor:pointer;color:var(--text-muted)}
.ltr-win details textarea.tagsearch-input {width:100%;height:64px;resize:none;margin:6px 0}
.ltr-win .ltr-bar {flex-basis:100%;height:6px;border-radius:3px;background:var(--bg-panel,#202432);overflow:hidden}
.ltr-win .ltr-bar div {height:100%;width:0;background:var(--accent-blue,#819dff)}
`;

export function createLoraTrainPanel({document, window: win, showToast = () => {}, onStateChange = () => {}, openUrl = () => false,
  pickHistory = null, createPanel = options => createDraggablePanel({document, window: win, ...options})}) {
  const style = document.createElement('style');
  style.textContent = STYLE;
  document.head.appendChild(style);

  let rows = [], seq = 0, captioning = null, sending = null, busy = false, link = null, view = 'connect', job = null, timer = 0;
  const shell = createPanel({
    title: '[T] LoRA 학습', variant: 'ltr-win', storageKey: 'lora-train',
    width: Math.min(760, win.innerWidth - 16), minWidth: 320, maxWidth: 1400,
    height: Math.min(680, win.innerHeight - 36), minHeight: 340, resizable: true,
    onClose() { win.removeEventListener('resize', shell.bringIntoView); win.clearTimeout(timer); onStateChange(); },
  });
  shell.body.innerHTML = `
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
    <div class="ltr-row ltr-strip" data-prep data-running hidden><span data-jobtext role="status"></span><div class="ltr-bar" data-jobbar><div></div></div></div>
    <input type="file" accept=".png,.webp,.jpg,.jpeg,.txt" multiple data-files hidden>
    <div class="ltr-row" data-prep><button type="button" class="tagsearch-act" data-pick>그림 추가</button>
      <button type="button" class="tagsearch-act" data-history hidden>히스토리에서 고르기</button>
      <span class="ltr-note" data-count role="status"></span><span class="ltr-grow"></span>
      <button type="button" class="tagsearch-act" data-save>캡션 받기</button>
      <button type="button" class="tagsearch-act" data-clear>모두 빼기</button></div>
    <div class="ltr-pics" data-prep data-pics></div>
    <details data-prep><summary>프롬프트를 붙여 넣어 캡션만 만들기</summary>
      <textarea class="tagsearch-input" data-input spellcheck="false" maxlength="65536" aria-label="긍정 프롬프트" placeholder="쉼표로 구분한 태그를 붙여 넣으세요."></textarea>
      <div class="ltr-row"><button type="button" class="tagsearch-act" data-refine>태그 정제</button>
        <button type="button" class="tagsearch-act" data-latest>최근 생성 결과</button></div></details>
    <div class="ltr-form" data-prep data-form>
      <label>LoRA 이름<input class="tagsearch-input" data-name maxlength="64" spellcheck="false" placeholder="my_style_v1"></label>
      <label>트리거 단어<input class="tagsearch-input" data-trigger maxlength="200" spellcheck="false" placeholder="없어도 됩니다"></label>
      <label>에폭<input class="tagsearch-input" data-epochs type="number" min="1" max="30" value="12"></label>
      <label>반복<input class="tagsearch-input" data-repeats type="number" min="1" max="20" value="5"></label>
    </div>
    <label class="ltr-wide" data-prep data-form>중간 그림 프롬프트<input class="tagsearch-input" data-sample maxlength="4000" spellcheck="false"></label>
    <div class="ltr-row" data-prep data-form><label class="ltr-check"><input type="checkbox" data-sampleon checked>에폭마다 그림을 1장씩 뽑습니다</label>
      <span class="ltr-grow"></span><span class="ltr-note" data-steps></span>
      <button type="button" class="tagsearch-act is-main" data-start>학습 시작</button></div>
    <div class="ltr-note" data-prep data-status role="status"></div>`;

  const get = key => shell.body.querySelector('[data-' + key + ']');
  const pics = get('pics'), files = get('files');
  const linked = () => Boolean(link?.linked && link.status);
  const images = () => rows.filter(row => row.file);
  const caption = row => row.caption.trim().split(/\s+/).join(' ');
  const stem = name => name.replace(/\.[^.]+$/, '');
  const finalCaption = row => [get('trigger').value.trim(), caption(row)].filter(Boolean).join(', ');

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
    for (const key of ['link', 'again', 'local', 'relink']) get(key).disabled = busy || !!sending;

    const all = images(), wait = rows.filter(row => row.wait).length, bad = all.filter(row => !row.wait && !caption(row)).length;
    const alone = rows.length - all.length;
    say('count', !rows.length ? '' : ['그림 ' + all.length + '장', alone && '캡션만 ' + alone + '개', wait && '캡션 만드는 중 ' + wait + '장', bad && '캡션이 없는 그림 ' + bad + '장'].filter(Boolean).join(' · '), bad > 0);
    get('save').disabled = !!sending || !!wait || !rows.some(caption);
    get('clear').disabled = !!sending || !rows.length;
    get('pick').disabled = get('history').disabled = !!sending;
    get('refine').disabled = !get('input').value.trim();
    const steps = Math.ceil(all.length * number('repeats') / BATCH) * number('epochs');
    get('steps').textContent = all.length ? '약 ' + steps.toLocaleString() + ' 스텝' : '';
    get('start').textContent = sending ? '보내기 중단' : '학습 시작';
    get('start').disabled = sending ? sending.starting : (!all.length || !!wait || bad > 0 || !!job?.active);
    get('sample').disabled = !get('sampleon').checked;
    get('sample').placeholder = '비워 두면 첫 그림의 캡션을 씁니다';
    const where = shell.body.querySelector('[name=ltr-where]:checked').value;
    say('say', (link?.guide || 'lora_training/GUIDE.txt') + ' 파일을 읽고, '
      + (where === 'here' ? '이 PC에 Anima LoRA 학습 환경을 설치해서 NAIA와 연결해 주세요.' : 'SSH로 접속하는 내 서버(user@server)에 Anima LoRA 학습 환경을 설치해서 이 PC의 NAIA와 연결해 주세요.'));
  }
  const number = key => Math.min(Number(get(key).max), Math.max(1, Math.round(Number(get(key).value)) || 1));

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
    row.text.oninput = () => { row.caption = row.text.value; row.edited = true; drawCaption(row, true); refresh(); };
    const foot = document.createElement('div');
    foot.className = 'ltr-row';
    const name = document.createElement('span');
    name.textContent = name.title = row.name;
    const button = (label, title, run) => {
      const node = document.createElement('button');
      node.type = 'button'; node.className = 'ltr-mini'; node.textContent = label; node.title = title; node.onclick = run;
      return node;
    };
    foot.append(name, button('복사', '캡션을 복사합니다', () => copy(caption(row), row.text)), button('빼기', '목록에서 뺍니다. 원본은 그대로입니다', () => remove(row)));
    card.append(top, row.text, foot);
    pics.appendChild(card);
    drawCaption(row);
  }
  function drawCaption(row, typed = false) {
    if (!typed) row.text.value = row.caption;
    row.text.disabled = row.wait;
    const bad = !row.wait && !caption(row);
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
    const row = {id: ++seq, caption: '', error: '', edited: false, wait: true, ...item};
    rows.push(row);
    pics.querySelector('.ltr-empty')?.remove();
    drawRow(row);
    return row;
  }
  /** 넣은 그림 수를 돌려준다. */
  async function add(items) {
    if (sending) { say('status', '그림을 보내는 중에는 넣을 수 없습니다.', true); return 0; }
    const ext = item => item.name.split('.').pop().toLowerCase();
    const texts = items.filter(item => ext(item) === 'txt'), skipped = items.filter(item => ext(item) !== 'txt' && !Object.hasOwn(TYPES, ext(item))).length;
    const have = new Set(rows.map(row => row.key).filter(Boolean));
    const fresh = items.filter(item => Object.hasOwn(TYPES, ext(item)) && !have.has(item.key));
    const room = MAX_ROWS - rows.length;
    const notes = [skipped && '읽을 수 없는 파일 ' + skipped + '개는 뺐습니다.', fresh.length > room && '한 번에 500장까지 학습할 수 있어 나머지는 넣지 않았습니다.'];
    say('status', notes.filter(Boolean).join(' '), notes.some(Boolean));
    const added = fresh.slice(0, Math.max(0, room)).map(put);
    for (const item of texts) {
      let text;
      try {
        if (item.file.size > 262144) throw new Error();
        text = new TextDecoder('utf-8', {fatal: true}).decode(await item.file.arrayBuffer());
      } catch { say('status', item.name + ' 파일을 읽지 못했습니다.', true); continue; }
      // 이름이 같은 그림이 여러 폴더에 있을 수 있다 - 함께 넣은 것부터 짝을 찾고, 하나로 정해지지 않으면 넣지 않는다
      const same = list => list.filter(row => row.file && stem(row.name) === stem(item.name));
      const mates = same(added).length ? same(added) : same(rows), mate = mates[0];
      if (mates.length > 1) say('status', item.name + '과 이름이 같은 그림이 여러 장이라 캡션을 넣지 못했습니다.', true);
      else if (mate) { Object.assign(mate, {caption: text.trim(), edited: true, wait: false}); drawCaption(mate); }
      else if (rows.length < MAX_ROWS) put({name: item.name, data: {prompt: text}});
    }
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
        const made = await ask('caption', {method: 'POST', body: row.file || row.data, type: row.file ? TYPES[row.name.split('.').pop().toLowerCase()] : undefined});
        if (row.wait) row.caption = made.caption;
      } catch (error) { row.error = error.message; }
      row.wait = false;
      if (!row.gone) { drawCaption(row); refresh(); }
    }
    captioning = null;
    refresh();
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
        items.push({name: label, file: blob, key: url});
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
    const ready = rows.filter(caption);
    if (ready.length === 1) return download(new Blob([finalCaption(ready[0])], {type: 'text/plain;charset=utf-8'}), stem(ready[0].name) + '.txt');
    try {
      const items = ready.map(row => ({name: row.name, caption: finalCaption(row), edited: true}));
      download(await (await call('captions.zip', {method: 'POST', body: {items}})).blob(), 'captions.zip');
    } catch (error) { say('status', error.message, true); }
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
    const params = {name, dataset: name.slice(0, 40) + '-' + Date.now().toString(36), epochs: number('epochs'), repeats: number('repeats')};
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
  function drawJob() {
    refresh();
    if (!job) return;
    const percent = job.steps ? job.step / job.steps * 100 : 0;
    const left = job.eta_sec != null && job.step ? ' · 약 ' + Math.max(1, Math.round(job.eta_sec / 60)) + '분 남음' : '';
    get('jobtext').textContent = job.name + ' · ' + (misses > 1 ? '학습기와 연결이 끊겨 다시 연결하는 중입니다. 학습은 계속되고 있을 수 있습니다.' : {
      preparing: '준비하는 중입니다.', stopping: '멈추고 저장하는 중입니다.',
      training: job.epoch + ' / ' + job.epochs + ' 에폭 · ' + Math.floor(percent) + '%' + left,
      finished: '학습이 끝났습니다.' + (job.error ? ' ' + job.error + ' 결과는 학습기 폴더의 runs/' + job.name + '/output에 있습니다.' : job.published ? ' ComfyUI의 loras/' + job.name + ' 폴더에 넣었습니다.' : ''),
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
  get('clear').onclick = () => { for (const row of [...rows]) remove(row); say('status', ''); };
  get('refine').onclick = () => { drawEmpty(); put({name: '직접 입력.txt', data: {prompt: get('input').value}}); work(); };
  get('latest').onclick = () => { put({name: '최근 생성 결과.txt', data: {latest: true}}); work(); };
  for (const key of ['input', 'epochs', 'repeats']) get(key).oninput = refresh;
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
    onStateChange();
    if (!already) look();
  }
  drawEmpty();
  refresh();
  return {open, addFromHistory, close: shell.close, isOpen: shell.isOpen,
    toggle: () => shell.isOpen() && !shell.isCollapsed() ? shell.close() : open()};
}
