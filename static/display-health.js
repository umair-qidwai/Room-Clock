/* Bounded, best-effort diagnostics. This cannot restart a frozen Chrome process. */
(() => {
  'use strict';
  const monotonic = () => performance.now();
  const MAX_AGE = 604800000;
  const age = value => Math.min(MAX_AGE, Math.max(0, Math.round(value)));
  const clientId = 'display-' + Date.now().toString(36) + '-' + Math.random().toString(36).slice(2, 10);
  let lastTick = monotonic(), lastFrame = monotonic(), lastCheck = monotonic();
  let lastRecovery = -Infinity, mismatchSince = null, framePending = false, reporting = false, errors = 0;
  let wasVisible = document.visibilityState === 'visible';
  const originalClock = typeof clock === 'function' ? clock : null;
  if (originalClock) {
    clock = function () {
      const result = originalClock.apply(this, arguments);
      lastTick = monotonic();
      return result;
    };
  }
  function expectedTime() {
    try {
      const p = timeParts(serverNow());
      return `${Number(p.hour) % 12 || 12}:${p.minute}`;
    } catch (_) { return null; }
  }
  function displayedTime() {
    return document.querySelector('#pages .page:not([aria-hidden="true"]) .time-face')?.dataset.value || null;
  }
  async function report(event, gap = 0, recoveryReason = null) {
    if (reporting) return;
    reporting = true;
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 4000);
    try {
      await fetch('/api/display-health', {
        method: 'POST', cache: 'no-store', signal: controller.signal,
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({
          client_id: clientId, event, visible: document.visibilityState === 'visible',
          tick_age_ms: age(monotonic() - lastTick), frame_age_ms: age(monotonic() - lastFrame),
          timer_gap_ms: age(gap), secure_context: !!window.isSecureContext,
          wake_lock_supported: 'wakeLock' in navigator,
          wake_lock_held: typeof wakeLock !== 'undefined' && !!wakeLock,
          displayed_time: displayedTime(), expected_time: expectedTime(), errors, recovery_reason: recoveryReason
        })
      });
    } catch (_) {
      // Diagnostic failures must not interfere with the clock or retry controls.
    } finally { clearTimeout(timeout); reporting = false; }
  }
  function checkDisplay() {
    const now = monotonic(), gap = now - lastCheck;
    lastCheck = now;
    if (document.visibilityState !== 'visible') { wasVisible = false; mismatchSince = null; return; }
    if (!wasVisible) { lastFrame = now; wasVisible = true; }
    const expected = expectedTime(), shown = displayedTime();
    // Allow the aligned clock callback to win normal minute-boundary races.
    if (expected !== null && shown !== expected) { if (mismatchSince === null) mismatchSince = now; }
    else mismatchSince = null;
    const stale = now - lastTick > 10000 || (mismatchSince !== null && now - mismatchSince >= 5000);
    const delayed = gap > 15000 || now - lastFrame > 20000;
    if ((stale || delayed) && now - lastRecovery >= 60000) {
      lastRecovery = now;
      const reason = now - lastTick > 10000 ? 'stale-tick' : stale ? 'stale-digits' : gap > 15000 ? 'timer-gap' : 'frame-gap';
      try {
        if (typeof recoverDashboard !== 'function') throw Error('Recovery unavailable');
        recoverDashboard();
        if (lastTick < now || displayedTime() !== expectedTime()) throw Error('Display still stale');
        void report('recovered', gap, reason);
      } catch (_) { errors = Math.min(1000000, errors + 1); void report('recovery-failed', gap, reason); }
    }
    if (!framePending) {
      framePending = true;
      requestAnimationFrame(() => { lastFrame = monotonic(); framePending = false; });
    }
  }
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'visible') {
      lastFrame = monotonic(); lastCheck = monotonic(); wasVisible = true;
    } else { wasVisible = false; }
    void report(document.visibilityState === 'visible' ? 'visible' : 'hidden');
  });
  document.addEventListener('freeze', () => { void report('freeze'); });
  document.addEventListener('resume', () => { void report('resume'); });
  window.addEventListener('error', () => { errors = Math.min(1000000, errors + 1); void report('error'); });
  window.addEventListener('unhandledrejection', () => { errors = Math.min(1000000, errors + 1); void report('error'); });
  setInterval(checkDisplay, 5000);
  setInterval(() => { void report('heartbeat'); }, 30000);
  void report('boot');
})();
