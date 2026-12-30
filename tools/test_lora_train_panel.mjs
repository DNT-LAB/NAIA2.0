// LoRA 학습 창의 캡션 다루기 - 브라우저 없이. test_lora_autotag.py 가 node 로 돌린다
import assert from 'node:assert/strict';
import {createLoraTrainPanel} from '../app/web/remote/js/features/loraTrainPanel.mjs';
import {createResultHistoryController} from '../app/web/remote/js/features/resultHistory.mjs';

class Element {
  children = []; value = ''; max = '20'; style = {}; dataset = {}; attributes = {};
  classList = {toggle() {}, contains: name => name === 'show'};
  get firstElementChild() { return this.children[0] ??= new Element(); }
  addEventListener() {} focus() {} contains() { return false; } setAttribute() {} toggleAttribute() {}
  remove() { this.parent?.children.splice(this.parent.children.indexOf(this), 1); }
  append(...items) { this.children.push(...items); for (const item of items) if (item instanceof Element) item.parent = this; }
  appendChild(item) { this.append(item); }
  replaceChildren(...items) { this.children = []; this.append(...items); }
  querySelectorAll() { return []; }
  querySelector(selector) { return this.children.find(item => '.' + item.className === selector) ?? null; }
}
const document = {createElement: () => new Element(), getElementById: () => null, head: new Element()};
const tick = () => new Promise(resolve => setTimeout(resolve, 5));
const made = (caption, removed = []) => ({caption, removed, basis: 'random'});
function open(answer, {viewer = null, paired = false, localStorage = null} = {}) {
  const fields = {}, field = key => fields[key] ??= new Element(), body = new Element();
  body.querySelector = selector => field(selector.slice(6, -1));
  const window = {innerWidth: 1400, innerHeight: 900, URL, localStorage, addEventListener() {}, setTimeout() {}, clearTimeout() {},
    fetch: async (url, options) => { const data = await answer(url, options); return {ok: true, json: async () => data, blob: async () => new Blob(['x'])}; }};
  const panel = createLoraTrainPanel({document, window, viewer, paired, createPanel: () => ({el: new Element(), body, isOpen: () => false, open() {}, expand() {}, bringIntoView() {}})});
  field('name').value = 'test';
  return {panel, field,
    add: (...items) => { field('files').files = items.map(item => typeof item === 'string' ? new File(['x'], item) : item); field('files').onchange(); },
    texts: () => field('pics').children.filter(item => item.className === 'ltr-pic').map(item => item.children[2])};
}
const slowText = () => { const wait = Promise.withResolvers(); return {file: {name: 'b.txt', size: 7, arrayBuffer: () => wait.promise}, done: text => wait.resolve(new TextEncoder().encode(text))}; };

{ // 방금 온 그림의 주소를 아직 모르면 이전 그림을 보내지 않는다
  const preview = new Element();
  const history = createResultHistoryController({document, window: {}, preview, fetch() { throw Error(); }});
  history.onNewImage({rel_path: '__history_item__/A'});
  preview.dataset = {source: 'current', path: ''};
  assert.equal(history.shownPicture, null);
  preview.dataset.path = '__history_item__/B';
  assert.equal(history.shownPicture.url, '/api/history/image/B');
}
{ // [모든 그림에 있는 태그 빼기] - 다 읽은 뒤에만, 되살린 태그도 센다, 인물 태그는 남긴다
  const wait = Promise.withResolvers();
  const {field, add, texts} = open((_url, options) => options.body?.name === 'c.png' ? wait.promise : made('1girl, smile, hat', ['sky']));
  add('a.png', 'b.png', 'c.png'); await tick();
  assert.equal(field('cutall').hidden, true);
  wait.resolve(made('1girl, hat', ['sky'])); await tick();
  field('removed').children[0].onclick();
  assert.match(texts()[2].value, /sky/);
  field('cutall').onclick();
  assert.deepEqual(texts().map(text => text.value), ['1girl, smile', '1girl, smile', '1girl']);
}
{ // 직접 고친 캡션은 핀이 건드리지 않는다
  const {field, add, texts} = open(() => made('1girl, smile'));
  add('a.png', 'b.png'); await tick();
  texts()[0].value = 'smile, mine'; texts()[0].oninput();
  field('cutall').onclick(); field('kept').children.find(chip => chip.dataset.tag === 'smile')?.onclick();
  assert.equal(texts()[0].value, 'smile, mine');
}
{ // TXT 를 다 읽기 전에는 그 그림이 목록에 없다 - 캡션 없이 학습에 들어가지 않는다
  const text = slowText(), sent = [];
  const {panel, field, add, texts} = open(async (url, options) => {
    if (url.includes('dataset')) { sent.push(url.match(/name=([^&]+)/)?.[1] + ':' + await options.body.text?.()); return {}; }
    if (url.includes('start')) return new Promise(() => {});
    return url.includes('/link') ? {linked: true, status: {}, id: 'x'} : made('hat');
  });
  panel.open(); await tick();
  add('a.png'); await tick();
  add('b.png', text.file); await tick();
  assert.equal(texts().length, 1);
  field('start').onclick(); await tick();
  assert.deepEqual(sent.filter(row => row.includes('.txt')), ['0001.txt:hat']);
  text.done('waiting'); await tick();
  assert.equal(texts().length, 1);                          // 보내는 중에는 넣지 않는다
}
{ // 함께 넣은 TXT 가 캡션이 된다
  const text = slowText();
  const {add, texts} = open(() => made('hat'));
  add('b.png', text.file); text.done('my words\n'); await tick();
  assert.equal(texts()[0].value, 'my words');
}
{ // TXT 를 읽는 사이 직접 고친 캡션은 그대로 둔다
  const text = slowText();
  const {add, texts} = open(() => made('hat'));
  add('b.png'); await tick();
  add(text.file); await tick();
  texts()[0].value = 'newer'; texts()[0].oninput();
  text.done('older'); await tick();
  assert.equal(texts()[0].value, 'newer');
}
{ // 어떤 그림에는 원래 있고 어떤 그림에는 되살린 태그도 한 번에 빠진다
  const {field, add, texts} = open((_url, options) => options.body?.name === 'a.png' ? made('1girl, sky') : made('1girl, hat', ['sky']));
  add('a.png', 'b.png', 'c.png'); await tick();
  field('removed').children.find(chip => chip.dataset.tag === 'sky').onclick();
  field('cutall').onclick();
  assert.deepEqual(texts().map(text => text.value), ['1girl', '1girl, hat', '1girl, hat']);
}
{ // 읽지 못한 그림은 공통 프롬프트만으로 캡션을 만들지 않는다
  let zip;
  const {field, add} = open((url, options) => {
    if (url.endsWith('.zip')) { zip = JSON.parse(options.body); return {}; }
    if (options.body?.name === 'bad.png') throw Error('no metadata');
    return made('hat');
  });
  add('a.png', 'c.png', 'bad.png'); await tick();
  field('common').value = 'trigger'; field('common').oninput();
  assert.equal(field('start').disabled, true);
  await field('save').onclick().catch(() => {});
  assert.deepEqual(zip.items.map(item => item.caption), ['trigger, hat', 'trigger, hat']);
}
{ // 자동 태깅 - 답을 기다리는 동안 다시 누를 수 없다
  const wait = Promise.withResolvers();
  const {panel, field} = open((url, options) => !url.endsWith('/autotag') ? {linked: false} : options.method === 'POST' ? wait.promise : {on: false});
  panel.open(); await tick();
  const box = field('autotag');
  assert.equal(box.disabled, false);
  box.checked = true; box.onchange({target: box});
  assert.equal(box.disabled, true);
  wait.resolve({on: true}); await tick();
  assert.deepEqual([box.checked, box.disabled], [true, false]);
}
for (const defaults of [{epochs: 12, repeats: 5, memory: 'auto'}, {epochs: 12, repeats: 5, batch: 2, learning_rate: 5e-5, dim: 16, alpha: 8, save_every: 1, seed: 42, memory: 'auto'}]) {
  // 프리셋 · 고친 값 · 기본값으로. 예전 학습기에는 모르는 항목을 보내지 않는다
  let sent;
  const modern = 'batch' in defaults;
  const {panel, field, add} = open((url, options) => {
    if (url.includes('start')) { sent = JSON.parse(options.body); return {job: {name: 'test', state: 'finished', active: false, files: [{name: 'test.safetensors'}], published: true, epochs: 1}}; }
    return url.includes('/link') ? {linked: true, kind: 'local', status: {defaults}, id: 'x'} : url.includes('monitor') ? {url: ''} : made('hat');
  });
  for (const [key, min, max] of [['epochs', 1, 30], ['repeats', 1, 20], ['batch', 1, 8], ['learning_rate', 1e-6, 1e-3], ['dim', 1, 128], ['alpha', 1, 128], ['save_every', 1, 30], ['seed', 0, 4294967295]]) Object.assign(field(key), {min: String(min), max: String(max)});
  panel.open(); await tick();
  add('a.png', 'b.png', 'c.png'); await tick();
  assert.match(field('fit').textContent, /그림 3장에 맞춰 소량/);
  assert.equal(field('repeats').value, 8);
  assert.match(field('steps2').textContent, /^약 144 스텝/);
  field('many').onclick();
  assert.equal(field('repeats').value, 3);
  field('few').onclick();
  assert.equal(field('repeats').value, 8);
  field('batch').value = '99'; field('batch').onchange();
  assert.equal(field('batch').value, modern ? 8 : 2);
  field('learning_rate').value = '1e-4'; field('learning_rate').onchange();
  field('openfolder').checked = true;
  field('totrain').onclick(); await tick();
  await field('start').onclick();
  const {name, dataset, images, sample, ...rest} = sent;
  assert.deepEqual(rest, modern ? {...defaults, repeats: 8, batch: 8, learning_rate: 1e-4, open_folder: true} : {...defaults, repeats: 8});
  assert.equal(field('result').hidden, false);
  assert.equal(field('result').textContent, '결과 폴더 열기');
  field('reset').onclick();
  assert.deepEqual([field('repeats').value, field('batch').value, field('learning_rate').value], [8, 2, '5e-5']);           // 그림 3장에 맞춘 값
}
{ // 사전에 없어 빠진 태그는 한 장에만 있어도 보여 주고, 누르면 되살린다
  const {field, add, texts} = open((_url, options) => options.body?.name === 'a.png' ? {...made('1girl', ['silver hair', 'best quality']), missed: ['silver hair']} : made('1girl', ['best quality']));
  add('a.png', 'b.png'); await tick();
  assert.deepEqual(field('missed').children.map(chip => chip.dataset.tag), ['silver hair']);
  assert.deepEqual(field('removed').children.map(chip => chip.dataset.tag), ['best quality']);
  field('missed').children[0].onclick();
  assert.deepEqual(texts().map(text => text.value), ['1girl, silver hair', '1girl']);
}
{ // GPU 메모리가 모자라면 그림을 보내지 않는다. ComfyUI 의 메모리를 비우는 학습기(frees)는 막지 않는다
  for (const [frees, free_mb, goes] of [[false, 5000, false], [false, 12000, true], [true, 5000, true], [undefined, 5000, true]]) {
    let sent = 0;
    const {panel, field, add} = open(url => {
      if (url.includes('/dataset')) { sent += 1; return {}; }
      if (url.includes('/start')) return {job: {name: 'test', state: 'finished', active: false}};
      return url.includes('/link') ? {linked: true, kind: 'local', id: 'x', status: {frees, gpu: {name: 'GPU', free_mb, total_mb: 24000}}} : made('hat');
    });
    panel.open(); await tick();
    add('a.png'); await tick();
    await field('start').onclick();
    assert.equal(sent > 0, goes, JSON.stringify({frees, free_mb}));
    if (!goes) assert.match(field('status').textContent, /GPU 메모리가 모자랍니다/);
  }
}
const PLAN = {source: 'engine', comfy: 'C:/engine', gpu: {name: 'GPU', free_mb: 20000, total_mb: 24000}, missing: [{name: 'anima.safetensors', gb: 3.9}], problems: [], need_gb: 8, free_gb: 100, ready: false};
{ // 처음 열면 설치 화면이 나오고, 라이선스를 확인해야 설치가 시작된다
  const posted = [];
  const {panel, field} = open((url, options) => {
    if (options.method === 'POST' && url.endsWith('/install')) { posted.push(options.body); return {install: {state: 'running', stage: 'check', done: 0, total: 0}}; }
    if (url.includes('/install/status')) return {install: {state: 'none'}};
    return url.includes('/install?') ? {plan: {...PLAN}, install: {state: 'none'}} : {linked: false};
  });
  panel.open(); await tick();
  assert.deepEqual([field('install').hidden, field('engine').hidden, field('local').hidden], [false, true, true]);
  await field('install').onclick();
  assert.deepEqual(posted, []);
  assert.match(field('installnote').textContent, /라이선스를 확인해 주세요/);
  field('license').checked = true;
  await field('install').onclick();
  assert.deepEqual(posted.map(body => JSON.parse(body)), [{comfy: '', license: true}]);
  assert.equal(field('cancel').hidden, false);
}
{ // 엔진이 없거나 이 PC 로 학습할 수 없으면 설치 단추를 보이지 않는다
  for (const change of [{source: '', comfy: ''}, {problems: ['small_gpu']}, {problems: ['disk']}, {ready: true}]) {
    const {panel, field} = open(url => url.includes('/install/status') ? {install: {state: 'none'}} : url.includes('/install?') ? {plan: {...PLAN, ...change}, install: {state: 'none'}} : {linked: false});
    panel.open(); await tick();
    assert.equal(field('install').hidden, true, JSON.stringify(change));
    assert.equal(field('local').hidden, !change.ready);
  }
}
{ // 설치가 끝나지 않아도 그림과 캡션은 준비할 수 있고, 학습 단계는 까닭을 말한다
  const {panel, field, add, texts} = open(url => url.includes('/install/status') ? {install: {state: 'running', stage: 'models', done: 1, total: 4}} : url.includes('caption') ? made('hat') : {linked: false});
  panel.open(); await tick();
  field('instpics').onclick();
  add('a.png'); await tick();
  assert.equal(texts()[0].value, 'hat');
  field('totrain').onclick();
  assert.equal(field('start').hidden, true);
  assert.match(field('needtitle').textContent, /설치하고 있습니다/);
}
{ // 짧은 시험은 지난 학습에 넣지 않는다
  for (const [name, hidden] of [['selftest_1229_140000', true], ['mine', false]]) {
    const {panel, field} = open(url => url.includes('/jobs') ? {jobs: [{name, state: 'finished', active: false, created: 1}]} : url.includes('/link') ? {linked: true, kind: 'local', id: 'x', status: {}} : {});
    panel.open(); await tick();
    field('totrain').onclick(); await tick();
    assert.equal(field('past').hidden, hidden, name);
  }
}
{ // [트레이너로 보내기] - [버튼 활성화] 체크를 그대로 따른다. 정한 적이 없으면 연결돼 있는 동안 켜진 것으로 본다
  const stored = {};
  const make = async (linked, paired) => {
    const viewer = new Element(), sent = [];
    const it = open((url, options) => {
      if (options.method === 'DELETE') { sent.push(url); return {linked: false, local: false, last: 'me@server'}; }
      if (url.includes('/install/status')) return {install: {state: 'none'}};
      if (url.includes('/install?')) return {plan: {...PLAN}, install: {state: 'none'}};
      if (url.endsWith('/caption')) return made('hat');
      return url.includes('/link') ? {linked, kind: 'ssh', host: 'me@server', id: 'x', status: {}} : {};
    }, {viewer, paired, localStorage: {getItem: key => stored[key] ?? null, setItem: (key, value) => { stored[key] = value; }}});
    await tick();
    return {...it, sent, shown: () => !viewer.children[0].hidden, label: () => viewer.children[0].children[0].textContent};
  };
  assert.equal((await make(false, false)).shown(), false);
  const {panel, field, add, sent, shown, label} = await make(true, true);
  assert.deepEqual([shown(), field('sendon').checked], [true, true]);      // 창을 연 적이 없어도
  add('a.png', 'b.png'); await tick();
  assert.equal(label(), '트레이너로 보내기 (2)');
  field('clear').onclick();
  assert.equal(label(), '트레이너로 보내기 (0)');
  panel.open(); await tick();
  assert.deepEqual([field('unlink').hidden, shown()], [false, true]);
  await field('unlink').onclick();
  assert.deepEqual([sent.length, shown(), field('unlink').hidden, field('relink').textContent], [1, false, true, '연결하기']);
  assert.equal(field('sendon').checked, false);
  assert.match(sent[0], /link=x$/);
  field('relink').onclick();
  assert.equal(field('address').value, 'me@server');
  field('sendon').onchange({target: {checked: true}});
  assert.equal(shown(), true);
  assert.equal((await make(false, false)).shown(), true);   // 새로고침한 뒤에도
  field('sendon').onchange({target: {checked: false}});
  assert.equal(shown(), false);
  const off = await make(true, true);                       // 연결돼 있고 창을 열어도 꺼 둔 것이 이긴다
  off.panel.open(); await tick();
  assert.deepEqual([off.field('unlink').hidden, off.shown(), off.field('sendon').checked], [false, false, false]);
}
{ // 메모리를 다시 확인하는 사이 뺀 그림은 보내지 않는다. 모두 뺐으면 시작하지 않는다
  for (const off of [1, 2]) {
    const wait = Promise.withResolvers(), sent = [];
    let asked = 0;
    const status = free_mb => ({linked: true, kind: 'local', id: 'x', status: {frees: false, gpu: {name: 'GPU', free_mb, total_mb: 24000}}});
    const {panel, field, add} = open((url, options) => {
      if (url.includes('/dataset')) { sent.push(url); return {}; }
      if (url.includes('/start')) { sent.push(JSON.parse(options.body).images); return {job: {name: 'test', state: 'finished', active: false}}; }
      if (url.endsWith('/link') && options.method === 'POST') return ++asked === 1 ? status(4000) : wait.promise;
      return url.includes('/link') ? {linked: true} : made('hat');
    });
    panel.open(); await tick();
    add('a.png', 'b.png'); await tick();
    const going = field('start').onclick(); await tick();
    for (let i = 0; i < off; i++) field('thumbs').children.find(item => item.className === 'ltr-thumb').children[1].onclick();
    wait.resolve(status(20000)); await going;
    assert.equal(sent.filter(row => String(row).includes('.png')).length, 2 - off);
    assert.equal(sent.at(-1), off === 1 ? 1 : undefined);
  }
}
{ // 중지 확인은 그 학습에만 걸린다. 연결을 바꾸면 처음부터 다시 묻는다
  let id = 'A';
  const stopped = [];
  const {panel, field} = open(url => {
    if (url.includes('/stop')) { stopped.push(url); return {job: {name: 'job' + id, state: 'stopping', active: true}}; }
    return url.includes('/link') ? {linked: true, kind: 'url', id, status: {active: {name: 'job' + id, state: 'training', active: true}}} : {};
  });
  panel.open(); await tick();
  field('totrain').onclick();
  await field('stop').onclick();
  assert.match(field('stop').textContent, /한 번 더/);
  id = 'B';
  field('address').value = 'http://b:1'; await field('link').onclick(); await tick();
  assert.equal(field('stop').textContent, '학습 중지');
  await field('stop').onclick();
  assert.equal(stopped.length, 0);
  await field('stop').onclick();
  assert.equal(stopped.length, 1);
}
{ // 살펴본 폴더와 다른 폴더로 설치하지 않는다
  const {panel, field} = open(url => url.includes('/install/status') ? {install: {state: 'none'}} : url.includes('/install?') ? {plan: {...PLAN, missing: []}, install: {state: 'none'}} : {linked: false});
  panel.open(); await tick();
  assert.equal(field('install').hidden, false);
  field('comfy').value = 'D:/ComfyUI'; field('comfy').oninput();
  assert.equal(field('install').hidden, true);
  field('comfycheck').onclick(); await tick();
  assert.equal(field('install').hidden, false);
}
{ // 창을 닫아 둔 사이 설치가 실패했으면 까닭을 보여 준다
  const {panel, field} = open(url => url.includes('/install/status') ? {install: {state: 'failed', stage: 'packages', error: 'pip 실패', log: 'C:/x/install.log'}} : {linked: false});
  panel.open(); await tick();
  assert.match(field('insttext').textContent, /pip 실패[\s\S]*install\.log/);
}
console.log('ok');
process.exit(0);
