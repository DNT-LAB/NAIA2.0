// [자동화 / 고급 기능] > [LoRA 학습 준비](사용자 결정 2026-12-05 = 최소 진입로)
// NAIA 는 학습을 직접 돌리지 않는다. sd-scripts 를 띄울 최소 요구사항을 보여 주고, 사용자가 자기 ComfyUI 에
// 학습 노드를 설치한 뒤 그 주소를 넣으면 요구사항을 하나씩 점검만 한다(백엔드 = lora_trainer_routes.py).
// ⚠️ 점검 결과의 value · hint 에는 남의 ComfyUI 가 보낸 글(GPU 이름 · 모델 이름 · 노드 사유)이 섞인다 - 늘 이스케이프.
// 떠 있는 창(draggablePanel) - 다른 창과 같은 URL(?v=)로 불러온다(다르면 창끼리 겹침 순서가 깨진다).
import {createDraggablePanel} from './draggablePanel.mjs?v=20260926-childalign';

const API = '/api/lora-train';
const NODE_FOLDER = 'naia_lora_trainer';
const INSTALL_CMD = `python custom_nodes/${NODE_FOLDER}/install.py`;
const PORTABLE_CMD = `python_embeded\\python.exe ComfyUI\\custom_nodes\\${NODE_FOLDER}\\install.py`;
const ICONS = {pass: '✓', warn: '!', fail: '✕', skip: '–', pending: '·'};

const STYLE = `
.dragpanel.ltc-win .dragpanel-body {padding:0;gap:0;overflow:hidden}
.dragpanel.ltc-win .dragpanel-slot {justify-content:flex-end;gap:4px}
.ltc-status {margin-right:auto;color:var(--text-dim);font-size:11px}
.ltc {flex:1 1 auto;min-height:0;display:flex;flex-direction:column;overflow:auto;padding:10px 12px;gap:8px;font-size:12px}
.ltc [hidden] {display:none!important}
.ltc-urlrow {display:flex;gap:6px}
.ltc-urlrow .tagsearch-input {flex:1;min-width:0;height:28px;font:12px var(--font-mono)}
.ltc-urlrow .tagsearch-act {height:28px;padding:0 14px;font-size:12px}
.ltc-saved {color:var(--text-dim);font-size:11px;display:flex;align-items:center;gap:6px;min-width:0}
.ltc-saved code {overflow:hidden;text-overflow:ellipsis;white-space:nowrap;color:var(--text-muted)}
.ltc-link {border:0;background:none;padding:0;color:var(--accent-blue,#7f9cff);font-size:11px;cursor:pointer}
.ltc-banner {padding:7px 10px;border-radius:6px;background:rgba(255,255,255,.05);color:var(--text-muted);line-height:1.45}
.ltc-banner b {color:var(--text-primary)}
.ltc-banner[data-state=ready] {background:rgba(80,200,120,.14);color:#bfeccc}
.ltc-banner[data-state=blocked],.ltc-banner[data-state=error] {background:rgba(255,110,110,.12);color:#ffc9c9}
.ltc-banner code {font:11px var(--font-mono);overflow-wrap:anywhere}
.ltc-group {margin:6px 0 2px;color:var(--text-dim);font-size:10.5px;letter-spacing:.04em}
.ltc-row {display:grid;grid-template-columns:18px minmax(90px,auto) 1fr;column-gap:8px;row-gap:1px;
  padding:5px 2px;border-bottom:1px solid var(--border-dim);align-items:baseline}
.ltc-ico {font-weight:700;text-align:center;color:var(--text-dim)}
.ltc-row[data-status=pass] .ltc-ico {color:#6fd08c}
.ltc-row[data-status=warn] .ltc-ico {color:#f5c26e}
.ltc-row[data-status=fail] .ltc-ico {color:#ff7a7a}
.ltc-label {color:var(--text-primary);white-space:nowrap}
.ltc-value {color:var(--text-muted);font:11px var(--font-mono);overflow-wrap:anywhere;text-align:right}
.ltc-need,.ltc-hint {grid-column:2 / 4;font-size:10.5px;color:var(--text-dim)}
.ltc-hint {color:#f0d9a0}
.ltc-row[data-status=fail] .ltc-hint {color:#ffb3b3}
.ltc-guide {margin-top:4px;padding:8px 10px;border:1px solid var(--border-dim);border-radius:6px;display:grid;gap:6px}
.ltc-guide h4 {margin:0;font-size:12px;color:var(--text-primary)}
.ltc-guide ol {margin:0;padding-left:18px;display:grid;gap:6px;color:var(--text-muted)}
.ltc-guide .ltc-acts {display:flex;gap:6px;margin-top:4px}
.ltc-guide .tagsearch-act {height:24px;padding:0 10px;font-size:11px;text-decoration:none;display:inline-flex;align-items:center}
.ltc-cmd {display:flex;gap:6px;align-items:center;margin-top:4px}
.ltc-cmd code {flex:1;min-width:0;padding:4px 7px;border-radius:4px;background:rgba(0,0,0,.3);color:var(--text-primary);
  font:11px var(--font-mono);overflow-wrap:anywhere}
.ltc-note {font-size:10.5px;color:var(--text-dim)}
`;

function esc(value) {
  return String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'})[c]);
}

// 요구사항 줄을 묶음별로 - 묶음 순서는 서버가 준 순서(계약 순서) 그대로. status 가 없으면 아직 점검 전(pending).
export function renderRows(rows) {
  const groups = new Map();
  for (const row of rows || []) {
    if (!groups.has(row.group)) groups.set(row.group, []);
    groups.get(row.group).push(row);
  }
  let html = '';
  for (const [group, items] of groups) {
    html += `<div class="ltc-group">${esc(group)}</div>`;
    for (const row of items) {
      const status = ICONS[row.status] ? row.status : 'pending';
      const hint = status !== 'pass' && status !== 'pending' && row.hint
        ? `<div class="ltc-hint">${esc(row.hint)}</div>` : '';
      html += `<div class="ltc-row" data-status="${status}" data-id="${esc(row.id)}">`
        + `<span class="ltc-ico" aria-label="${status}">${ICONS[status]}</span>`
        + `<span class="ltc-label">${esc(row.label)}</span>`
        + `<span class="ltc-value">${esc(row.value || '')}</span>`
        + `<div class="ltc-need">${esc(row.need)}</div>${hint}</div>`;
    }
  }
  return html;
}

function renderGuide(node = {}) {
  const commit = String(node.sd_scripts_commit || '').slice(0, 7);
  return `<h4>학습 노드 설치</h4>
    <ol>
      <li>노드 폴더 <code>${esc(NODE_FOLDER)}</code> 를 ComfyUI 의 <code>custom_nodes</code> 안에 넣습니다.
        <div class="ltc-acts">
          <button type="button" class="tagsearch-act" data-ltc-act="open-folder" title="이 PC 의 ComfyUI 라면 폴더째 복사">폴더 열기</button>
          <a class="tagsearch-act" href="${API}/node.zip" download="${NODE_FOLDER}.zip" title="다른 PC · 서버의 ComfyUI 라면 압축본을 옮겨 풉니다">zip 받기</a>
        </div></li>
      <li>ComfyUI 를 띄우는 Python 으로 설치 스크립트를 한 번 돌립니다(ComfyUI 폴더에서).
        <div class="ltc-cmd"><code>${esc(INSTALL_CMD)}</code>
          <button type="button" class="tagsearch-act" data-ltc-act="copy-cmd">복사</button></div>
        <div class="ltc-note">윈도 포터블 ComfyUI: <code>${esc(PORTABLE_CMD)}</code></div>
        <div class="ltc-note">sd-scripts${commit ? ` (커밋 ${esc(commit)})` : ''} · 학습 패키지를 노드 폴더 안에 따로 받습니다 - ComfyUI 의 패키지는 건드리지 않습니다.</div></li>
      <li>ComfyUI 를 다시 켜고 여기서 다시 [점검] 합니다.</li>
    </ol>`;
}

export function createLoraTrainCheckPanel({document, window: win, showToast, onStateChange = () => {},
  createPanel = options => createDraggablePanel({document, window: win, ...options})}) {
  let shell = null, requirements = [], savedUrl = '', node = {}, result = null, running = false;
  const style = document.createElement('style');
  style.textContent = STYLE;
  document.head.appendChild(style);
  const find = selector => shell.el.querySelector(selector);
  const isOpen = () => Boolean(shell?.isOpen());

  async function request(path, body) {
    const options = {method: body ? 'POST' : 'GET', cache: 'no-store'};
    if (body) {
      options.headers = {'Content-Type': 'application/json'};
      options.body = JSON.stringify(body);
    }
    const response = await win.fetch(API + path, options);
    let data = {};
    try { data = await response.json(); } catch (_) { /* 본문 없음 */ }
    if (!response.ok || data.ok === false) {
      const error = new Error(data.error || (typeof data.detail === 'string' && data.detail) || `요청 실패 (${response.status})`);
      error.data = data;
      throw error;
    }
    return data;
  }

  function banner(state, html) {
    const el = find('[data-ltc-banner]');
    el.dataset.state = state;
    el.innerHTML = html;
  }

  function paint() {
    find('[data-ltc-rows]').innerHTML = renderRows(result ? result.rows : requirements);
    const saved = find('[data-ltc-saved]');
    saved.hidden = !savedUrl;
    saved.innerHTML = savedUrl ? `저장된 ComfyUI 주소 <code>${esc(savedUrl)}</code>`
      + `<button type="button" class="ltc-link" data-ltc-act="use-saved">넣기</button>` : '';
    find('[data-ltc-guide]').innerHTML = renderGuide(node);
    find('.ltc-status').textContent = requirements.length ? `요구사항 ${requirements.length}개` : '';
  }

  async function loadRequirements() {
    try {
      const data = await request('/requirements');
      requirements = data.rows || [];
      savedUrl = data.saved_comfyui_url || '';
      node = data.node || {};
      const input = find('[data-ltc-url]');
      if (!input.value.trim() && savedUrl) input.value = savedUrl;
      paint();
      if (!result) {
        banner('idle', `ComfyUI 주소를 넣고 <b>[점검]</b> 을 누르면 아래 ${requirements.length}가지를 확인합니다.`);
      }
    } catch (error) {
      banner('error', esc(error.message));
    }
  }

  async function runCheck() {
    if (running) return;
    const url = find('[data-ltc-url]').value.trim();
    running = true;
    const button = find('[data-ltc-act=run]');
    button.disabled = true;
    banner('running', '점검 중…');
    try {
      // 비워 두면 서버가 저장된 ComfyUI 주소로 점검한다
      result = await request('/check', url ? {url} : {});
      paint();
      const s = result.summary || {};
      if (result.overall === 'ready') {
        banner('ready', `<b>준비됨</b> - <code>${esc(result.url)}</code> 은 학습 요구사항을 모두 갖췄습니다.`
          + (s.warn ? ` (주의 ${s.warn})` : ''));
      } else {
        const parts = [s.fail && `실패 ${s.fail}`, s.skip && `확인 못 함 ${s.skip}`, s.warn && `주의 ${s.warn}`]
          .filter(Boolean).join(' · ');
        banner('blocked', `<b>아직 준비 안 됨</b> - ${esc(parts)}<br><code>${esc(result.url)}</code>`);
      }
    } catch (error) {
      banner('error', esc(error.message));
    } finally {
      running = false;
      button.disabled = false;
    }
  }

  async function openFolder() {
    try {
      const data = await request('/open-node-folder', {});
      showToast(`노드 폴더를 열었습니다 - ComfyUI/custom_nodes 로 복사하세요`, 'info');
      return data;
    } catch (error) {
      const path = error.data?.path;
      showToast(path ? `${error.message} - ${path}` : error.message, 'error');
    }
  }

  async function copyCommand() {
    try {
      await win.navigator.clipboard.writeText(INSTALL_CMD);
      showToast('설치 명령을 복사했습니다', 'info');
    } catch (_) {
      showToast(`복사하지 못했습니다 - ${INSTALL_CMD}`, 'error');
    }
  }

  function click(e) {
    const button = e.target?.closest?.('[data-ltc-act]');
    if (!button) return;
    const act = button.dataset.ltcAct;
    if (act === 'run') return runCheck();
    if (act === 'use-saved') {
      find('[data-ltc-url]').value = savedUrl;
      return;
    }
    if (act === 'open-folder') return openFolder();
    if (act === 'copy-cmd') return copyCommand();
  }

  function build() {
    const vw = win.innerWidth || 1280, vh = win.innerHeight || 800;
    shell = createPanel({
      title: 'LoRA 학습 준비',
      variant: 'ltc-win',
      storageKey: 'lora-train-check',
      width: Math.max(360, Math.min(480, vw - 16)),
      minWidth: 340,
      maxWidth: 760,
      height: Math.max(260, Math.min(640, vh - 70)),
      minHeight: 240,
      resizable: true,
      escHtml: esc,
      onClose: () => onStateChange(),
    });
    shell.slot.innerHTML = '<span class="ltc-status"></span>';
    const body = document.createElement('section');
    body.className = 'ltc';
    body.innerHTML = `<div class="ltc-urlrow">
        <input type="text" class="tagsearch-input" data-ltc-url spellcheck="false" autocomplete="off"
          placeholder="ComfyUI 주소 - 예: http://127.0.0.1:8188" aria-label="ComfyUI 주소">
        <button type="button" class="tagsearch-act" data-ltc-act="run">점검</button></div>
      <div class="ltc-saved" data-ltc-saved hidden></div>
      <div class="ltc-banner" data-ltc-banner data-state="idle" role="status">요구사항을 불러오는 중…</div>
      <div class="ltc-rows" data-ltc-rows></div>
      <div class="ltc-guide" data-ltc-guide></div>`;
    shell.body.appendChild(body);
    shell.el.addEventListener('click', click);
    shell.el.addEventListener('keydown', e => {
      if (e.key === 'Escape') { e.preventDefault(); close(); }
    });
    // 이 창의 DOM 이 붙은 뒤에 찾는다(가짜 DOM 시험에서도 같은 칸을 집도록 find 로)
    find('[data-ltc-url]').addEventListener('keydown', e => {
      if (e.key === 'Enter') { e.preventDefault(); return runCheck(); }
    });
    find('[data-ltc-guide]').innerHTML = renderGuide(node);
  }

  async function open() {
    if (!shell) build();
    if (isOpen()) {
      if (shell.isCollapsed?.()) shell.expand?.();
      shell.raise?.();
      return;
    }
    shell.open();
    shell.bringIntoView?.();
    onStateChange();
    await loadRequirements();
  }

  function close() {
    if (isOpen()) shell.close();
  }

  // 런처 단추: 떠 있고 펴져 있으면 닫고, 접혀 있으면 편다.
  const toggle = () => isOpen() && !shell.isCollapsed?.() ? close() : open();
  return {open, close, toggle, isOpen};
}
