const sessionKey = 'xiaozhi-random-session';
const sessionId = localStorage.getItem(sessionKey) || crypto.randomUUID().replaceAll('-', '');
localStorage.setItem(sessionKey, sessionId);

const $ = (id) => document.getElementById(id);
const minInput = $('min-input');
const maxInput = $('max-input');

function formatTime(iso) {
  if (!iso) return '';
  return new Intl.DateTimeFormat('zh-CN', { hour: '2-digit', minute: '2-digit', second: '2-digit' }).format(new Date(iso));
}

function render(state) {
  const current = state.current_range;
  $('hero-total').textContent = state.total_generated || 0;
  $('history-count').textContent = `${state.history.length} 条`;
  if (current) {
    const total = current.max - current.min + 1;
    const used = current.used.length;
    $('memory-range').textContent = `${current.min} — ${current.max}`;
    $('used-count').textContent = used;
    $('remaining-count').textContent = state.remaining;
    $('cycle-badge').textContent = `第 ${current.cycle} 周期`;
    $('progress-bar').style.width = `${Math.min(100, (used / total) * 100)}%`;
    $('range-hint').textContent = state.remaining === 0 ? '本周期已用完，下次生成将开始新周期' : `已记住 ${used} 个数字 · 还剩 ${state.remaining} 个可用`;
  } else {
    $('memory-range').textContent = '尚未设定';
    $('used-count').textContent = '0'; $('remaining-count').textContent = '—';
    $('cycle-badge').textContent = '第 1 周期'; $('progress-bar').style.width = '0%';
    $('range-hint').textContent = '首次使用这个范围';
  }
  const list = $('history-list');
  if (!state.history.length) {
    list.innerHTML = '<div class="empty-state"><span>◷</span><p>还没有生成记录</p><small>设定范围后点击“生成随机数”</small></div>';
    return;
  }
  list.innerHTML = state.history.map((item) => `<div class="history-item"><div class="history-value">${item.value}</div><div class="history-detail"><strong>${item.min} 到 ${item.max}</strong><span>${formatTime(item.created_at)}</span></div><div class="history-cycle">第 ${item.cycle} 周期</div></div>`).join('');
}

async function request(url, options = {}) {
  const response = await fetch(url, { ...options, headers: { 'Content-Type': 'application/json', ...(options.headers || {}) } });
  const payload = await response.json();
  if (!response.ok || !payload.ok) throw new Error(payload.error || '请求失败');
  return payload.data;
}

async function loadState() {
  try { render(await request(`/api/state?session_id=${encodeURIComponent(sessionId)}`)); }
  catch (error) { $('memory-note').textContent = error.message; }
}

async function generate() {
  const minimum = Number(minInput.value); const maximum = Number(maxInput.value);
  if (!Number.isInteger(minimum) || !Number.isInteger(maximum)) { $('range-hint').textContent = '请输入整数范围'; return; }
  if (minimum > maximum) { $('range-hint').textContent = '最小值不能大于最大值'; return; }
  const button = $('generate-button'); button.disabled = true;
  try {
    const state = await request('/api/generate', { method: 'POST', body: JSON.stringify({ session_id: sessionId, min: minimum, max: maximum }) });
    $('result-value').textContent = state.latest.value;
    $('result-meta').textContent = `范围 ${state.latest.min} 到 ${state.latest.max} · 第 ${state.latest.cycle} 周期 · ${formatTime(state.latest.created_at)}`;
    render(state);
  } catch (error) { $('range-hint').textContent = error.message; }
  finally { button.disabled = false; }
}

$('generate-button').addEventListener('click', generate);
[minInput, maxInput].forEach((input) => input.addEventListener('keydown', (event) => { if (event.key === 'Enter') generate(); }));
$('reset-button').addEventListener('click', async () => {
  if (!confirm('确定清空本会话的所有记忆和历史记录吗？')) return;
  try { $('result-value').textContent = '—'; $('result-meta').textContent = '等待生成'; render(await request('/api/reset', { method: 'POST', body: JSON.stringify({ session_id: sessionId }) })); }
  catch (error) { $('memory-note').textContent = error.message; }
});
loadState();
