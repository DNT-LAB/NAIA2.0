// Import a previous NAIA install's user data into the current data folder.
// Picks a folder (Electron native dialog when available, else a path prompt),
// previews per-bucket counts via /api/data-migration/preview, then copies via
// /api/data-migration/import. Non-destructive: the backend only ever copies.

export function createDataMigrationPanel({document, showToast, onImported = () => {}, onImportStarted = () => {}}) {
  const toast = (msg, kind) => {
    if (typeof showToast === 'function') showToast(msg, kind);
    else if (typeof globalThis.showToast === 'function') globalThis.showToast(msg, kind);
  };
  const byId = id => document.getElementById(id);
  // 화면에 그려진(성공한) 미리보기 묶음 {seq, source, tagsMissing}. 가져오기 · 토큰 가져오기는
  // 이 묶음의 경로로만 실행한다 - 화면에 보이는 것 = 실행되는 것.
  let shownPreview = null;
  // 마지막으로 고른 폴더의 미리보기 번호. 늦게 도착한 옛 응답은 그리지 않는다.
  let previewSeq = 0;
  let previewPending = false;
  let busy = false;
  // 미리보기에서 소스에 data/tags가 없었는지 — import 완료 메시지에 "재시작 시
  // 자동 다운로드" 안내를 덧붙이는 데 쓴다.
  let tagsMissingInSource = false;

  function esc(value) {
    return String(value == null ? '' : value)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  }

  function fmtBytes(n) {
    const bytes = Number(n) || 0;
    if (bytes < 1024) return `${bytes} B`;
    if (bytes < 1048576) return `${(bytes / 1024).toFixed(1)} KB`;
    if (bytes < 1073741824) return `${(bytes / 1048576).toFixed(1)} MB`;
    return `${(bytes / 1073741824).toFixed(2)} GB`;
  }

  async function pickFolder() {
    const shell = globalThis.naiaShell;
    if (shell && typeof shell.pickDirectory === 'function') {
      try {
        return await shell.pickDirectory();
      } catch {
        return null;
      }
    }
    // Browser fallback: ask for an absolute path.
    const entered = globalThis.prompt?.('이전 NAIA2.0 설치 폴더의 전체 경로를 입력하세요 (구버전 앱의 user-data 폴더 또는 소스 체크아웃)');
    return entered ? String(entered).trim() : null;
  }

  function setResult(message, kind) {
    const el = byId('setupMigrationResult');
    if (!el) return;
    el.textContent = message || '';
    el.className = 'setup-result' + (kind ? ` ${kind}` : '');
  }

  // 새 미리보기를 조회하는 동안 옛 미리보기는 실행 대상이 아니다 - 실행 단추를 잠근다.
  function lockShownPreview() {
    shownPreview = null;
    for (const id of ['setupMigrationRun', 'setupMigrationToken']) {
      const btn = byId(id);
      if (btn) btn.disabled = true;
    }
  }

  // 조회가 실패하면 옛 미리보기를 치운다(서버가 오류를 답할 때 renderPreview 가 하는 것과 같다).
  function clearPreview() {
    shownPreview = null;
    tagsMissingInSource = false;
    const body = byId('setupMigrationBody');
    if (!body) return;
    body.classList.add('hidden');
    body.innerHTML = '';
  }

  function renderPreview(preview, target) {
    shownPreview = null;
    const body = byId('setupMigrationBody');
    if (!body) return;
    tagsMissingInSource = false;
    if (!preview || preview.error) {
      body.classList.add('hidden');
      body.innerHTML = '';
      setResult(preview?.error || '미리보기에 실패했습니다.', 'error');
      return;
    }
    const buckets = Array.isArray(preview.buckets) ? preview.buckets : [];
    const present = buckets.filter(b => b.present && b.file_count > 0);
    if (!preview.plausible || present.length === 0) {
      body.classList.add('hidden');
      body.innerHTML = '';
      setResult('선택한 폴더에서 가져올 NAIA 데이터를 찾지 못했습니다.', 'error');
      return;
    }
    // 태그 코퍼스(data/tags)는 첫 실행 게이트의 필수 데이터 — 소스에 있으면
    // 강제 포함(checked+disabled; disabled여도 .checked 수집에는 포함된다).
    // 소스에 없으면 재시작 시 자동 다운로드가 이어진다는 안내를 띄운다.
    const TAG_BUCKET = 'data/tags';
    const rows = present.map(b => {
      const mandatory = b.bucket === TAG_BUCKET;
      return `
      <label class="setup-meta-line" style="cursor:pointer;gap:8px">
        <span style="display:flex;align-items:center;gap:6px">
          <input type="checkbox" class="cond-mig-bucket" data-bucket="${esc(b.bucket)}" checked${mandatory ? ' disabled' : ''}>
          ${esc(b.label)}${mandatory ? ' <span class="setup-meta-val">(필수)</span>' : ''} <span class="setup-meta-val">(${b.file_count}개 · ${fmtBytes(b.total_bytes)})</span>
        </span>
        <span class="setup-meta-val">${b.conflict_count > 0 ? `중복 ${b.conflict_count}` : '신규'}</span>
      </label>`;
    }).join('');
    tagsMissingInSource = !present.some(b => b.bucket === TAG_BUCKET);
    const tagNote = tagsMissingInSource
      ? `<p class="setup-sub" style="color:var(--text-dim)">ⓘ 이전 설치에 태그 데이터가 없습니다 — 가져오기 후 "NAIA 재시작" 시 태그 데이터 다운로드(~1.4 GB)가 자동으로 진행됩니다.</p>`
      : '';
    const credNote = preview.credentials?.present
      ? `<p class="setup-sub" style="color:var(--text-dim)">⚠ ${esc(preview.credentials.note)}</p>`
      : '';
    const tokenInfo = preview.nai_token || {};
    // The button is always shown when the source is plausible, even if the
    // backend could not auto-detect a legacy token: a non-standard layout
    // (e.g. a legacy source checkout with the runtime token under
    // <source>/user-data/config) may still hold a token, and the runTokenImport
    // handler surfaces a friendly "no token found" message otherwise. Hiding
    // the button when the warning above already says "아래 전용 버튼으로" left
    // users with no way to act on that instruction.
    const tokenLabelSuffix = tokenInfo.current_present ? ' (현재 토큰 덮어쓰기)' : '';
    const tokenHint = tokenInfo.legacy_present
      ? '이전 설치의 NAI 토큰을 현재 설정으로 가져옵니다 (일반 가져오기에는 포함되지 않습니다).'
      : '이전 설치의 NAI 토큰을 가져옵니다. 자동 감지에 실패하면 알림과 함께 설정에서 직접 입력하는 방법이 안내됩니다.';
    const tokenSection = `
      <div class="setup-cloudflared-actions" style="margin-top:6px">
        <button class="setup-btn-primary" id="setupMigrationToken" type="button">NAI 토큰 가져오기${tokenLabelSuffix}</button>
      </div>
      <p class="setup-sub" style="color:var(--text-dim)">${tokenHint}</p>`;
    body.innerHTML = `
      <div class="setup-meta-line"><span>가져올 위치</span><span class="setup-meta-val" title="${esc(preview.source)}">${esc(preview.source)}</span></div>
      <div class="setup-meta-line"><span>대상</span><span class="setup-meta-val" title="${esc(preview.user_root)}">${esc(preview.user_root)}</span></div>
      ${rows}
      ${tagNote}
      ${credNote}
      <label class="setup-meta-line" style="gap:8px"><span>중복 파일</span>
        <select id="setupMigrationConflict" class="setup-meta-val">
          <option value="skip" selected>기존 유지 (건너뛰기)</option>
          <option value="overwrite">덮어쓰기</option>
        </select>
      </label>
      <div class="setup-cloudflared-actions">
        <button class="setup-btn-primary" id="setupMigrationRun" type="button">가져오기 실행</button>
      </div>
      ${tokenSection}`;
    body.classList.remove('hidden');
    setResult('가져올 항목을 확인하고 "가져오기 실행"을 누르세요.', '');
    target.tagsMissing = tagsMissingInSource;
    shownPreview = target;
    // 단추는 자기를 그린 미리보기 묶음을 쥔다 - 그 묶음이 지금 화면의 것일 때만 실행된다.
    const runBtn = byId('setupMigrationRun');
    if (runBtn) runBtn.addEventListener('click', () => runImport(target));
    const tokenBtn = byId('setupMigrationToken');
    if (tokenBtn) tokenBtn.addEventListener('click', () => runTokenImport(target));
  }

  async function runTokenImport(target) {
    if (busy || !target || target !== shownPreview) return;
    const source = target.source;
    busy = true;
    const tokenBtn = byId('setupMigrationToken');
    if (tokenBtn) { tokenBtn.disabled = true; }
    setResult('NAI 토큰을 가져오는 중…', '');
    try {
      const post = (overwrite) => fetch('/api/data-migration/nai-token', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({source, overwrite}),
      }).then(r => r.json());
      let data = await post(false);
      if (data.needs_confirm) {
        const ok = (globalThis.confirm
          ? globalThis.confirm(data.error || '현재 설치에 이미 NAI 토큰이 있습니다. 덮어쓰시겠습니까?')
          : true);
        if (!ok) {
          setResult('NAI 토큰 가져오기를 취소했습니다.', '');
          return;
        }
        data = await post(true);
      }
      if (!data.ok) {
        setResult(data.error || 'NAI 토큰을 가져오지 못했습니다.', 'error');
        toast(data.error || 'NAI 토큰 가져오기 실패', 'error');
        return;
      }
      const msg = data.overwritten
        ? 'NAI 토큰을 덮어썼습니다. 재시작 후 적용됩니다.'
        : 'NAI 토큰을 가져왔습니다. 재시작 후 적용됩니다.';
      setResult(msg, 'success');
      toast(msg, 'success');
    } catch (err) {
      setResult(`NAI 토큰 가져오기 실패: ${err}`, 'error');
      toast(`NAI 토큰 가져오기 실패: ${err}`, 'error');
    } finally {
      busy = false;
      if (tokenBtn) { tokenBtn.disabled = false; }
    }
  }

  async function open() {
    if (busy) return;
    const folder = await pickFolder();
    if (!folder) return;
    // 폴더를 고르는 사이 가져오기 · 토큰 가져오기가 시작됐으면 이 선택은 버린다.
    // 다른 미리보기를 조회하는 중이면 마지막으로 고른 것이 이긴다.
    if (busy && !previewPending) return;
    const seq = ++previewSeq;
    const target = {seq, source: folder};
    previewPending = true;
    busy = true;
    lockShownPreview();
    setResult('미리보기 중…', '');
    try {
      const res = await fetch('/api/data-migration/preview', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({source: folder}),
      });
      const data = await res.json();
      if (seq !== previewSeq) return;
      renderPreview(data, target);
    } catch (err) {
      if (seq !== previewSeq) return;
      // 가져오기를 이미 마쳐 'NAIA 재시작' 단추가 떠 있으면 그 단추는 남긴다(남은 실행 단추는
      // lockShownPreview 가 이미 잠갔고 유효 대상도 없다). 아니면 옛 미리보기를 치운다.
      if (!byId('setupMigrationRestart')) clearPreview();
      setResult(`미리보기 실패: ${err}`, 'error');
    } finally {
      if (seq === previewSeq) {
        previewPending = false;
        busy = false;
      }
    }
  }

  async function runImport(target) {
    if (busy || !target || target !== shownPreview) return;
    const include = Array.from(document.querySelectorAll('.cond-mig-bucket'))
      .filter(el => el.checked)
      .map(el => el.dataset.bucket);
    if (include.length === 0) {
      setResult('가져올 항목을 하나 이상 선택하세요.', 'error');
      return;
    }
    const conflict = byId('setupMigrationConflict')?.value || 'skip';
    busy = true;
    // Notify the host the moment a copy is committed (before the request), so a
    // standalone bootstrap page can retire its "download instead" escape hatch
    // up front — once files start landing on disk the only safe path forward is
    // a clean restart, even if the import later fails partway.
    try { onImportStarted(); } catch (_e) { /* host callback must not block import */ }
    const runBtn = byId('setupMigrationRun');
    if (runBtn) { runBtn.disabled = true; runBtn.textContent = '가져오는 중…'; }
    setResult('데이터를 가져오는 중…', '');
    try {
      const res = await fetch('/api/data-migration/import', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({source: target.source, conflict, include}),
      });
      const data = await res.json();
      if (!data.ok) {
        setResult(data.error || '가져오기에 실패했습니다.', 'error');
        toast(data.error || '가져오기 실패', 'error');
        return;
      }
      const parts = [`${data.total_files}개 파일 복사`];
      if (data.skipped_existing) parts.push(`${data.skipped_existing}개 건너뜀`);
      if (data.overwritten) parts.push(`${data.overwritten}개 덮어씀`);
      const failed = Number(data.failed_files) || (Array.isArray(data.errors) ? data.errors.length : 0);
      if (failed > 0) {
        parts.push(`${failed}개 실패`);
        const reason = Array.isArray(data.errors) && data.errors.length ? ` — ${data.errors[0]}` : '';
        const msg = `일부만 가져왔습니다 (${parts.join(' · ')})${reason}. 권한/잠금/경로를 확인 후 다시 시도하세요. 변경 사항은 재시작 후 적용됩니다.`;
        setResult(msg, 'warning');
        toast(`일부 파일을 가져오지 못했습니다 (${failed}개 실패)`, 'error');
      } else {
        const tagSuffix = target.tagsMissing
          ? ' 태그 데이터가 없어 재시작 시 다운로드가 자동으로 진행됩니다.'
          : '';
        const msg = `가져오기 완료 — ${parts.join(' · ')}. 변경 사항은 재시작 후 적용됩니다.${tagSuffix}`;
        setResult(msg, 'success');
        toast(msg, 'success');
      }
      // Copied data needs a backend restart to take effect; swap the run
      // button (both on success and partial — files were copied either way)
      // so the next obvious action is exactly the restart, in the same spot.
      swapRunButtonToRestart();
      // Notify the host (e.g. the standalone bootstrap page) that an import
      // completed. The bootstrap page uses this to retire its "download
      // instead" escape hatch so the user cannot bypass the clean restart
      // after having already copied data in.
      try { onImported(); } catch (_e) { /* host callback must not break import */ }
    } catch (err) {
      setResult(`가져오기 실패: ${err}`, 'error');
      toast(`가져오기 실패: ${err}`, 'error');
      if (runBtn) { runBtn.disabled = false; runBtn.textContent = '가져오기 실행'; }
    } finally {
      busy = false;
    }
  }

  function openDataFolder() {
    const shell = globalThis.naiaShell;
    if (shell && typeof shell.openDataFolder === 'function') {
      shell.openDataFolder();
    } else {
      toast('데이터 폴더 열기는 데스크톱 앱에서만 지원됩니다.', 'info');
    }
  }

  // Replace the "가져오기 실행" button in place with a red "NAIA 재시작" button.
  // Copied data only becomes visible to the running app after the backend
  // re-reads user-data, so the natural next step after import is a restart;
  // shell.restartBackend stops the python backend, waits, ensures it's ready
  // again, and reloads the renderer. In a browser-only context we fall back
  // to an info toast since there is no shell IPC available.
  function swapRunButtonToRestart() {
    const old = byId('setupMigrationRun');
    if (!old || !old.parentNode) return;
    const next = document.createElement('button');
    next.type = 'button';
    next.className = 'setup-btn-restart';
    next.id = 'setupMigrationRestart';
    next.textContent = 'NAIA 재시작';
    next.addEventListener('click', attemptRestart);
    old.parentNode.replaceChild(next, old);
  }

  async function attemptRestart() {
    const shell = globalThis.naiaShell;
    const btn = byId('setupMigrationRestart');
    if (btn) { btn.disabled = true; btn.textContent = '재시작 중…'; }
    if (shell && typeof shell.restartBackend === 'function') {
      try {
        await shell.restartBackend();
      } catch (err) {
        if (btn) { btn.disabled = false; btn.textContent = 'NAIA 재시작'; }
        toast(`재시작 실패: ${err?.message || err}`, 'error');
      }
      return;
    }
    if (btn) { btn.disabled = false; btn.textContent = 'NAIA 재시작'; }
    toast('재시작은 데스크톱 앱에서만 지원됩니다. 앱을 직접 종료 후 다시 실행하세요.', 'info');
  }

  return {open, openDataFolder};
}
