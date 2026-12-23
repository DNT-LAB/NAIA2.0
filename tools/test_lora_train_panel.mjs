// LoRA 학습 창의 캡션 다루기 - 브라우저 없이. test_lora_autotag.py 가 node 로 돌린다
import assert from 'node:assert/strict';
import {createLoraTrainPanel} from '../app/web/remote/js/features/loraTrainPanel.mjs';
import {createResultHistoryController} from '../app/web/remote/js/features/resultHistory.mjs';

class Element {
  children = []; value = ''; max = '20'; style = {}; dataset = {}; attributes = {};
  classList = {toggle() {}, contains: name => name === 'show'};
  get firstElementChild() { return this.children[0] ??= new Element(); }
  addEventListener() {} contains() { return false; } setAttribute() {} toggleAttribute() {}
  remove() { this.parent?.children.splice(this.parent.children.indexOf(this), 1); }
  append(...items) { this.children.push(...items); for (const item of items) item.parent = this; }
  appendChild(item) { this.append(item); }
  replaceChildren(...items) { this.children = []; this.append(...items); }
  querySelectorAll() { return []; }
  querySelector(selector) { return this.children.find(item => '.' + item.className === selector) ?? null; }
}
const document = {createElement: () => new Element(), getElementById: () => null, head: new Element()};
const tick = () => new Promise(resolve => setTimeout(resolve, 5));
const made = (caption, removed = []) => ({caption, removed, basis: 'random'});
function open(answer) {
  const fields = {}, field = key => fields[key] ??= new Element(), body = new Element();
  body.querySelector = selector => field(selector.slice(6, -1));
  const window = {innerWidth: 1400, innerHeight: 900, URL, addEventListener() {}, setTimeout() {}, clearTimeout() {},
    fetch: async (url, options) => { const data = await answer(url, options); return {ok: true, json: async () => data, blob: async () => new Blob(['x'])}; }};
  const panel = createLoraTrainPanel({document, window, createPanel: () => ({el: new Element(), body, isOpen: () => false, open() {}, expand() {}, bringIntoView() {}})});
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
  assert.match(field('fit').textContent, /3장이면 소량/);
  field('few').onclick();
  assert.equal(field('repeats').value, 8);
  assert.equal(field('steps').textContent, '약 144 스텝');
  field('batch').value = '99'; field('batch').onchange();
  assert.equal(field('batch').value, modern ? 8 : 2);
  field('learning_rate').value = '1e-4'; field('learning_rate').onchange();
  field('openfolder').checked = true;
  await field('start').onclick();
  const {name, dataset, images, sample, ...rest} = sent;
  assert.deepEqual(rest, modern ? {...defaults, repeats: 8, batch: 8, learning_rate: 1e-4, open_folder: true} : {...defaults, repeats: 8});
  assert.equal(field('result').hidden, false);
  assert.equal(field('result').textContent, '결과 폴더 열기');
  field('reset').onclick();
  assert.deepEqual([field('repeats').value, field('batch').value, field('learning_rate').value], [5, 2, '5e-5']);
}
console.log('ok');
process.exit(0);
