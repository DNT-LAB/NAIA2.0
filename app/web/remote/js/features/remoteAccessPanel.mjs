// API 설정 > '다른 기기에서 접속' · '접속 코드 사용' 두 스위치.
// 이 PC 화면에서만 보인다 - 다른 기기에서는 서버가 403 을 주고 칸이 숨은 채로 남는다(core/remote_access.py).
export function createRemoteAccessPanel({document, fetch, navigator, location, showToast, confirmDialog, openSettings}) {
  const byId = id => document.getElementById(id);
  const section = byId('setupRemoteAccess');
  const enabledBox = byId('setupRemoteEnabled');
  const codeBox = byId('setupRemoteRequireCode');
  let state = null;
  let busy = false;
  let version = 0;   // 바꾼 뒤에 늦게 도착한 옛 조회가 화면을 되돌리지 않게
  let noticeShown = false;

  async function request(body) {
    const response = await fetch('/api/remote-access', body
      ? {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)}
      : {cache: 'no-store'});
    if (response.status === 403) return null;
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    return response.json();
  }

  function copyButton(text) {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'setup-btn-ghost setup-btn-cloudflared';
    button.textContent = '복사';
    button.addEventListener('click', () => {
      navigator.clipboard.writeText(text)
        .then(() => showToast('클립보드에 복사했습니다.', 'success'))
        .catch(() => showToast('복사에 실패했습니다.', 'error'));
    });
    return button;
  }

  function render() {
    if (!section) return;
    section.classList.toggle('hidden', !state);
    if (!state) return;
    enabledBox.checked = state.enabled;
    codeBox.checked = state.require_code;
    enabledBox.disabled = codeBox.disabled = busy;
    byId('setupRemoteNewCode').disabled = busy;
    byId('setupRemoteEnabledHint').textContent = state.enabled
      ? '휴대폰과 다른 PC에서 아래 주소로 접속할 수 있습니다.'
      : '이 PC에서만 NAIA를 열 수 있습니다.';
    byId('setupRemoteDetails').classList.toggle('hidden', !state.enabled);
    byId('setupRemoteRestart').classList.toggle('hidden', !state.restart_required);
    byId('setupRemoteCodeRow').classList.toggle('hidden', !state.require_code);
    byId('setupRemoteCode').textContent = state.code;
    const codeHint = byId('setupRemoteCodeHint');
    codeHint.textContent = state.require_code
      ? '새 기기는 처음 한 번 코드를 입력합니다.'
      : '주소를 아는 사람은 누구나 NAIA를 조작할 수 있습니다.';
    codeHint.classList.toggle('setup-remote-warn', !state.require_code);
    const links = byId('setupRemoteLinks');
    links.textContent = '';
    (state.urls || []).forEach(url => {
      const row = document.createElement('div');
      row.className = 'setup-cloudflared-linkrow';
      const address = document.createElement('span');
      address.className = 'setup-remote-address';
      address.textContent = url;
      row.append(address, copyButton(url));
      links.appendChild(row);
    });
    if (!links.childElementCount) links.textContent = '연결된 네트워크를 찾지 못했습니다.';
  }

  async function refresh() {
    const asked = ++version;
    try {
      const next = await request();
      if (asked !== version) return;
      state = next;
    } catch (error) {
      console.warn('Failed to load remote access settings', error);
    }
    render();
    if (state?.notice) showNotice();
  }

  async function change(body, message) {
    if (busy) return;
    busy = true;
    version += 1;
    render();
    try {
      const next = await request(body);
      if (next) {
        state = next;
        if (next.saved === false) showToast('설정을 저장하지 못했습니다. 다시 켜면 이전 값으로 돌아갑니다.', 'error');
        else if (message) showToast(message, 'success');
      }
    } catch (error) {
      showToast('설정을 바꾸지 못했습니다.', 'error');
    } finally {
      busy = false;
      render();
      void refresh();   // 바꾸는 동안 다른 창이 바꾼 것까지
    }
  }

  // 업데이트로 휴대폰 접속이 끊긴 기존 사용자에게 한 번만 알린다. 떠 있는 다른 확인창을 밀어내지 않는다.
  async function showNotice() {
    if (noticeShown || document.querySelector('.app-confirm-overlay')) return;
    noticeShown = true;
    const open = await confirmDialog(
      '안전을 위해 다른 기기의 접속을 기본으로 꺼 두었습니다. 휴대폰이나 다른 PC에서 NAIA를 쓰신다면 API 설정에서 켜 주세요.',
      {title: '다른 기기에서 접속', okText: '설정 열기', cancelText: '닫기'},
    );
    try { await request({dismiss_notice: true}); } catch (_) { /* 다음 실행에 다시 알린다 */ }
    if (state) state.notice = false;
    if (open) {
      openSettings();
      section?.scrollIntoView({block: 'center'});
    }
  }

  async function restart() {
    const shell = globalThis.naiaShell;
    if (!shell || typeof shell.restartBackend !== 'function') {
      showToast('NAIA를 종료한 뒤 다시 실행해 주세요.', 'info');
      return;
    }
    try {
      await shell.restartBackend();
    } catch (error) {
      showToast('재시작하지 못했습니다. NAIA를 종료한 뒤 다시 실행해 주세요.', 'error');
    }
  }

  // 소켓이 끊겼을 때: 접속이 꺼졌거나 코드가 바뀐 것이면 다시 그려 코드 화면을 보인다(서버가 꺼진 것이면 그대로 재연결).
  async function checkSession() {
    if (/^(localhost|127\.\d+\.\d+\.\d+|\[::1\])$/.test(location.hostname)) return;
    try {
      const response = await fetch('/api/remote-access/session', {cache: 'no-store'});
      if (response.status === 401 || response.status === 403) location.reload();
    } catch (_) { /* 서버가 아직 꺼져 있다 */ }
  }

  enabledBox?.addEventListener('change', () => change(
    {enabled: enabledBox.checked}, enabledBox.checked ? '' : '다른 기기의 접속을 끊었습니다.'));
  codeBox?.addEventListener('change', () => change({require_code: codeBox.checked}));
  byId('setupRemoteNewCode')?.addEventListener('click', () => change(
    {new_code: true}, '새 코드를 만들었습니다. 접속했던 기기는 다시 입력해야 합니다.'));
  byId('setupRemoteCopyCode')?.addEventListener('click', () => {
    navigator.clipboard.writeText(state?.code || '')
      .then(() => showToast('클립보드에 복사했습니다.', 'success'))
      .catch(() => showToast('복사에 실패했습니다.', 'error'));
  });
  byId('setupRemoteRestartBtn')?.addEventListener('click', restart);

  return {refresh, checkSession};
}
