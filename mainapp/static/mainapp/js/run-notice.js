(() => {
  const banner = document.createElement('div');
  banner.id = 'run-notice';
  banner.className = 'run-notice';
  banner.setAttribute('role', 'group');
  banner.hidden = true;

  const announcer = document.createElement('p');
  announcer.className = 'visually-hidden';
  announcer.setAttribute('role', 'status');
  announcer.setAttribute('aria-live', 'polite');

  const title = document.createElement('p');
  title.className = 'run-notice-title';
  title.textContent = 'The model is still running...';

  const detail = document.createElement('p');
  detail.className = 'run-notice-detail';
  detail.textContent = 'Closing or refreshing this tab will stop the run.';

  const actions = document.createElement('div');
  actions.className = 'run-notice-actions';

  const stay = document.createElement('button');
  stay.type = 'button';
  stay.className = 'run-notice-stay';
  stay.textContent = 'Stay';
  stay.addEventListener('click', () => {
    banner.hidden = true;
  });

  actions.append(stay);
  banner.append(announcer, title, detail, actions);
  document.body.appendChild(banner);

  let active = false;
  let startedAt = 0;
  let timer = null;
  let guard = null;

  function formatElapsed(ms) {
    const total = Math.max(0, Math.floor(ms / 1000));
    const minutes = Math.floor(total / 60);
    const seconds = total % 60;
    return `${minutes}:${String(seconds).padStart(2, '0')}`;
  }

  function updateDetail(label) {
    const elapsed = active ? formatElapsed(Date.now() - startedAt) : '0:00';
    detail.textContent =
      `${label}. Closing or refreshing this tab will stop the run. Time elapsed: ${elapsed}.`;
  }

  function guardLeave(event) {
    if (!active) {
      return;
    }
    event.preventDefault();
    event.returnValue = '';
    return '';
  }

  function startRunNotice({ label = 'The model is still working.' } = {}) {
    if (!active) {
      active = true;
      startedAt = Date.now();
      guard = guardLeave;
      window.addEventListener('beforeunload', guard);
      timer = window.setInterval(() => updateDetail(label), 1000);
    }
    banner.hidden = false;
    announcer.textContent = `The model is still running. ${label}`;
    updateDetail(label);
  }

  function endRunNotice() {
    if (!active) {
      return;
    }
    active = false;
    if (timer !== null) {
      window.clearInterval(timer);
      timer = null;
    }
    if (guard !== null) {
      window.removeEventListener('beforeunload', guard);
      guard = null;
    }
    banner.hidden = true;
  }

  async function withRunNotice(label, task) {
    startRunNotice({ label });
    try {
      return await task();
    } finally {
      endRunNotice();
    }
  }

  window.startRunNotice = startRunNotice;
  window.endRunNotice = endRunNotice;
  window.withRunNotice = withRunNotice;
})();
